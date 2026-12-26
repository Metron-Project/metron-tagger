"""Searching Metron for the issue a comic file holds, by cover and by filename."""

from __future__ import annotations

__all__ = [
    "CoverMatches",
    "IssueSearcher",
    "MultipleMatch",
    "OnlineMatchResults",
    "ProcessingConfig",
    "SearchResult",
]

from dataclasses import dataclass, field
from logging import getLogger
from typing import TYPE_CHECKING

from comicfn2dict import comicfn2dict
from mokkari.utils import is_cover_hash

from metrontagger.cover_match import (
    COVER_ACCEPT_MARGIN,
    COVER_SEARCH_MAX_DISTANCE,
    COVER_YEAR_RANGE,
    COVER_YEAR_TOLERANCE,
    CoverHashMatcher,
)
from metrontagger.utils import (
    ParsedFilename,
    create_query_params,
    create_title_query_params,
    search_issue_number,
    series_words,
)

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

    from darkseid.comic import Comic
    from mokkari.schemas.issue import BaseIssue, CoverMatch

    from metrontagger.metron_client import MetronClient
    from metrontagger.ui import UIPresenter

LOGGER = getLogger(__name__)


@dataclass
class SearchResult:
    """Result of a comic search operation."""

    issue_id: int | None
    has_multiple_matches: bool
    modified: datetime | None = None


@dataclass
class ProcessingConfig:
    """Configuration for comic processing."""

    accept_only: bool = False
    skip_multiple: bool = False
    series_id: int | None = None
    ignore_existing: bool = False
    ignore_modified: bool = False


@dataclass
class CoverMatches:
    """What a cover search found: an accepted issue, or candidates for the user."""

    accepted: BaseIssue | None = None
    candidates: list[BaseIssue] = field(default_factory=list)


@dataclass
class MultipleMatch:
    """Class to store multiple matches for a filename."""

    filename: Path
    matches: list[BaseIssue]


class OnlineMatchResults:
    """Class to store online match results.

    This class stores good matches, no matches, multiple matches, and skipped matches for online search results.
    """

    def __init__(self) -> None:
        """Initialize the OnlineMatchResults class.

        This method initializes lists to store good matches, no matches, multiple matches, and skipped matches.
        """
        self._good_matches: list[Path] = []
        self._no_matches: list[Path] = []
        self._multiple_matches: list[MultipleMatch] = []
        self._skipped_matches: list[Path] = []

    @property
    def good_matches(self) -> list[Path]:
        """Get the list of good matches."""
        return self._good_matches

    @property
    def no_matches(self) -> list[Path]:
        """Get the list of no matches."""
        return self._no_matches

    @property
    def multiple_matches(self) -> list[MultipleMatch]:
        """Get the list of multiple matches."""
        return self._multiple_matches

    @property
    def skipped_matches(self) -> list[Path]:
        """Get the list of skipped matches."""
        return self._skipped_matches

    def add_good_match(self, file_name: Path) -> None:
        """Add a good match to the list."""
        self._good_matches.append(file_name)

    def add_no_match(self, file_name: Path) -> None:
        """Add a no match to the list."""
        self._no_matches.append(file_name)

    def add_multiple_match(self, multi_match: MultipleMatch) -> None:
        """Add a multiple match to the list."""
        self._multiple_matches.append(multi_match)

    def add_skipped_match(self, file_name: Path) -> None:
        """Add a skipped match to the list."""
        self._skipped_matches.append(file_name)


class IssueSearcher:
    """Finds the Metron issue for a comic, by its cover and then by its filename.

    How each search ended is recorded in the `match_results` it's given, which the
    caller also uses to report the run and to offer the matches it couldn't decide on.
    """

    def __init__(
        self, client: MetronClient, match_results: OnlineMatchResults, ui: UIPresenter
    ) -> None:
        """Initialize the searcher.

        Args:
            client: The Metron API client.
            match_results: Where to record how each search ended.
            ui: The presenter for warnings and errors.
        """
        self.client = client
        self.match_results = match_results
        self.ui = ui
        self.cover_matcher = CoverHashMatcher()

    def search(self, filename: Path, comic: Comic, config: ProcessingConfig) -> SearchResult:
        """Search Metron for a comic by its cover, then by its filename.

        If no cover match is accepted, the filename search runs, and its prompt also
        offers the cover search's candidates.
        """
        parsed: ParsedFilename = comicfn2dict(filename, verbose=0)
        cover = self._search_by_cover(filename, comic, config, parsed)
        if cover.accepted is not None:
            return self._resolve_search(filename, cover.accepted, [], config)
        if self.client.stop_processing:
            return SearchResult(issue_id=None, has_multiple_matches=False)
        return self._search_by_filename(filename, comic, config, parsed, cover.candidates)

    def _search_by_filename(
        self,
        filename: Path,
        comic: Comic,
        config: ProcessingConfig,
        parsed: ParsedFilename | None = None,
        cover_candidates: list[BaseIssue] | None = None,
    ) -> SearchResult:
        """Search for comic by filename parsing.

        Args:
            filename: The comic's path.
            comic: The comic.
            config: The processing options.
            parsed: The filename already parsed by comicfn2dict, if the caller has it.
            cover_candidates: Issues a cover search found but didn't accept. If this
                search doesn't accept a match either, they're offered first.
        """
        cover_candidates = cover_candidates or []
        metadata = dict(parsed) if parsed is not None else comicfn2dict(filename, verbose=0)
        if config.series_id is not None:
            metadata["series_id"] = str(config.series_id)

        params = create_query_params(metadata)
        if params is None:
            if cover_candidates:
                return self._resolve_search(filename, None, cover_candidates, config)
            self.ui.print_error(f"Unable to correctly parse filename: {filename.name}")
            return SearchResult(issue_id=None, has_multiple_matches=False)

        # The series and title together (see create_title_query_params) narrow the
        # search when the filename parser split the series name in two. Their results
        # are accepted only on a cover match: a story title can also match the words
        # of a different series (a Batman story titled "Superman" finding
        # Batman/Superman). Otherwise the series alone is searched as well, and both
        # searches' results are offered, the series and title ones first.
        title_issues: list[BaseIssue] = []
        title_error = False
        if (title_params := create_title_query_params(metadata, params, filename)) is not None:
            # An API error here (already reported) still leaves the series-only search,
            # unless it stopped processing.
            found = self.list_issues(title_params)
            title_error = found is None
            title_issues = found or []
            if title_issues and (accepted := self._match_cover(comic, title_issues)):
                return self._resolve_search(filename, accepted, [], config)

        i_list = None if self.client.stop_processing else self.list_issues(params)
        if self.client.stop_processing or not (i_list or title_issues):
            # Nothing found, an API error on the series-only search, or a fatal one on
            # either. After an error on either search, it may just not have been found.
            return self._resolve_no_filename_match(
                filename, cover_candidates, config, api_error=i_list is None or title_error
            )

        if i_list and (
            accepted := self._match_cover(comic, i_list, accept_only=config.accept_only)
        ):
            return self._resolve_search(filename, accepted, [], config)
        # For the prompt: the cover search's candidates (closest cover first), then
        # the series and title search's results, then the series-only search's, each
        # search's in cover-date order and each issue once.
        candidates = list(cover_candidates)
        listed = {issue.id for issue in candidates}
        for results in (title_issues, i_list or []):
            for issue in sorted(results, key=lambda m: m.cover_date):
                if issue.id not in listed:
                    listed.add(issue.id)
                    candidates.append(issue)
        return self._resolve_search(filename, None, candidates, config)

    def _resolve_no_filename_match(
        self,
        filename: Path,
        cover_candidates: list[BaseIssue],
        config: ProcessingConfig,
        *,
        api_error: bool,
    ) -> SearchResult:
        """End a filename search that found nothing, or hit an API error.

        The cover search's candidates are offered, if there are any. An API error was
        already reported by MetronClient.call, so it isn't recorded as no match.
        """
        if cover_candidates and not self.client.stop_processing:
            return self._resolve_search(filename, None, cover_candidates, config)
        if not api_error:
            self.match_results.add_no_match(filename)
        return SearchResult(issue_id=None, has_multiple_matches=False)

    def list_issues(self, params: dict[str, str | int]) -> list[BaseIssue] | None:
        """Search Metron's issues, or None after an API error (already reported)."""
        return self.client.call(
            lambda: self.client.api.issues_list(params=params), "Failed to retrieve data"
        )

    def _search_cover_hash(
        self, cover_hash: str, params: dict[str, str | int]
    ) -> list[CoverMatch] | None:
        """Search Metron's covers near cover_hash, or None after an API error (reported)."""
        return self.client.call(
            lambda: self.client.api.issues_by_cover_hash(
                cover_hash, max_distance=COVER_SEARCH_MAX_DISTANCE, params=params
            ),
            "Failed to retrieve data",
        )

    def _match_cover(
        self, comic: Comic, issues: list[BaseIssue], *, accept_only: bool = False
    ) -> BaseIssue | None:
        """Pick the issue matching the comic's cover from a filename search's results.

        A single result is picked if its cover matches, or always with `accept_only`.
        Of several, the only one whose cover matches is picked, if there's one.
        """
        if len(issues) == 1:
            match = issues[0]
            if accept_only or self.cover_matcher.is_within_hamming_distance(
                comic, match.cover_hash
            ):
                return match
            return None
        LOGGER.debug("Check Hamming for '%s'", comic)
        hamming_lst = self.cover_matcher.filter_by_hamming_distance(comic, issues)
        return hamming_lst[0] if len(hamming_lst) == 1 else None

    @staticmethod
    def _cover_search_params(
        metadata: ParsedFilename, series_id: int | None
    ) -> dict[str, str | int] | None:
        """Build the cover search filters from the filename, or None if it lacks them.

        The issue number and year do most of the narrowing: a cover hash on its own
        can't tell apart unrelated covers that are only a few bits apart. A given
        series ID narrows the search more than a year can, so the year isn't needed
        then; it's left out, since a filename year is often the series' start year.
        A filename without an issue number is searched as #1, as the filename search
        does, since that's usually a one-shot or first issue.
        """
        params: dict[str, str | int] = {
            "number": search_issue_number(metadata),
        }
        if series_id is not None:
            params["series_id"] = series_id
            return params
        year_text = metadata.get("year")
        if not isinstance(year_text, str) or not (year_text.isascii() and year_text.isdigit()):
            return None
        year = int(year_text)
        if year not in COVER_YEAR_RANGE:
            return None
        params["cover_date_range_after"] = f"{year - COVER_YEAR_TOLERANCE}-01-01"
        params["cover_date_range_before"] = f"{year + COVER_YEAR_TOLERANCE}-12-31"
        return params

    def _search_by_cover(
        self,
        filename: Path,
        comic: Comic,
        config: ProcessingConfig,
        metadata: ParsedFilename,
    ) -> CoverMatches:
        """Search Metron for the comic by its cover hash, issue number, and year.

        Each cover hash is tried in turn (see get_search_hashes) until one gives a
        match _choose_cover_match accepts. Nothing is recorded in the match results:
        the caller decides what to do with what was found.

        Returns:
            The accepted issue, if any. Otherwise the results from every hash tried
            whose series agrees with the filename, closest cover first, for the
            filename search to fall back on: empty if
            the filename lacks a usable year, the cover can't be hashed,
            or nothing matched. An API error ends the search early, keeping what
            was found so far.
        """
        base_params = self._cover_search_params(metadata, config.series_id)
        if base_params is None or self.client.stop_processing:
            # No usable year, or a fatal API error already happened for this comic
            # (for example in the existing-ID lookup).
            return CoverMatches()

        # Results from every hash tried, for the prompt if none is accepted, at each
        # issue's closest distance.
        closest: dict[int, tuple[int, BaseIssue]] = {}
        for search_hash, accept_distance in self.cover_matcher.get_search_hashes(comic):
            cover_hash = str(search_hash)
            if not is_cover_hash(cover_hash):
                # mokkari raises ValueError for a hash that isn't 16 hex digits. Skip
                # it: the other hashes, and the filename search, may still match.
                self.ui.print_warning(
                    f"Skipping cover hash {cover_hash!r}: not 16 hex digits."
                )
                continue
            matches = self._search_cover_hash(cover_hash, base_params)
            if matches is None:
                # API error, already reported by MetronClient.call.
                break

            ranked = self.cover_matcher.rank_by_distance(matches)
            LOGGER.debug(
                "Cover search for '%s': distances %s",
                filename,
                [distance for distance, _ in ranked[:3]],
            )
            accepted = self._choose_cover_match(ranked, accept_distance, config, metadata)
            if accepted is not None:
                return CoverMatches(accepted=accepted)

            for distance, issue in ranked:
                if issue.id not in closest or distance < closest[issue.id][0]:
                    closest[issue.id] = (distance, issue)

        # Only candidates whose series agrees with the filename (or all, with --id) are
        # offered: the others are mostly same-number covers from unrelated series,
        # which would turn a comic that isn't on Metron into a prompt of wrong issues.
        candidates = [
            issue
            for _, issue in sorted(closest.values(), key=lambda p: p[0])
            if config.series_id is not None or self._series_agrees(metadata, issue)
        ]
        return CoverMatches(candidates=candidates)

    def _choose_cover_match(
        self,
        ranked: list[tuple[int, BaseIssue]],
        accept_distance: int,
        config: ProcessingConfig,
        metadata: ParsedFilename,
    ) -> BaseIssue | None:
        """Return the closest cover match if it can be accepted, else None.

        It's accepted if it's within accept_distance, leads the next one by
        COVER_ACCEPT_MARGIN, and its series agrees with the filename. --accept-only
        doesn't loosen this: if the cover match isn't accepted, the filename search
        runs and applies --accept-only to its own single series and number match.

        Args:
            ranked: The results, closest cover first.
            accept_distance: The furthest the closest cover may be: see
                CoverHashMatcher.get_search_hashes.
            config: The processing options.
            metadata: The parsed filename.
        """
        if not ranked:
            return None
        best_distance, best = ranked[0]
        runner_up = ranked[1][0] if len(ranked) > 1 else None
        is_close = best_distance <= accept_distance
        is_clear = runner_up is None or runner_up - best_distance >= COVER_ACCEPT_MARGIN
        # With --id the search is already limited to the series, so the filename's
        # series name (which may not match Metron's) isn't checked.
        is_same_series = config.series_id is not None or self._series_agrees(metadata, best)
        if is_close and is_clear and is_same_series:
            return best
        return None

    @staticmethod
    def _series_agrees(metadata: ParsedFilename, issue: BaseIssue) -> bool:
        """Return True if the issue's series name shares a word with the filename's.

        Both the parsed series and title are used, since the filename parser often
        splits a name like "Star Wars - The Book of Boba Fett" into the two.
        """
        filename_text = " ".join(
            str(metadata[key])
            for key in ("series", "title")
            if isinstance(metadata.get(key), str)
        )
        return bool(series_words(filename_text) & series_words(issue.series.name))

    def _resolve_search(
        self,
        filename: Path,
        accepted: BaseIssue | None,
        candidates: list[BaseIssue],
        config: ProcessingConfig,
    ) -> SearchResult:
        """Record how a search for a comic ended, once its search has picked a match.

        The accepted issue, if any, is a good match. Otherwise the comic is skipped
        with --skip-multiple, or its candidates are kept, in the order given, for the
        user to choose from.
        """
        if accepted is not None:
            self.match_results.add_good_match(filename)
            return SearchResult(issue_id=accepted.id, has_multiple_matches=False)

        if config.skip_multiple:
            self.match_results.add_skipped_match(filename)
            return SearchResult(issue_id=None, has_multiple_matches=False)

        self.match_results.add_multiple_match(MultipleMatch(filename, candidates))
        return SearchResult(issue_id=None, has_multiple_matches=True)
