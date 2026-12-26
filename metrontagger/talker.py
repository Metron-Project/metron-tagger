from __future__ import annotations

__all__ = ["Talker"]

from datetime import datetime
from enum import Enum, auto, unique
from logging import getLogger
from typing import TYPE_CHECKING, Self

import questionary
from darkseid.comic import MetadataFormat
from darkseid.metadata import Metadata
from darkseid.utils import get_issue_id_from_note

from metrontagger.comics import format_list, iter_metadata, open_comic
from metrontagger.mapper import MetadataMapper
from metrontagger.metron_client import MetronClient
from metrontagger.search import (
    IssueSearcher,
    OnlineMatchResults,
    ProcessingConfig,
    SearchResult,
)
from metrontagger.ui import UIPresenter

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from darkseid.comic import Comic
    from mokkari.schemas.issue import BaseIssue
    from mokkari.session import Session

LOGGER = getLogger(__name__)

# Series formats shown as a "(Collection)" when tagged, lowercased. "hard cover" is
# Metron's old name for "Hardcover" (see FormatMapping in filerenamer.py).
COLLECTION_FORMATS = frozenset({"trade paperback", "hardcover", "hard cover"})


@unique
class InfoSource(Enum):
    """An enumeration of information sources.

    This class defines different sources of information, including Metron, Comic Vine, and Unknown.
    """

    METRON = auto()
    COMIC_VINE = auto()
    UNKNOWN = auto()


# Source messages for metadata printing
SOURCE_MESSAGES = {
    InfoSource.METRON: ("Metron ID", UIPresenter.print_info),
    InfoSource.COMIC_VINE: ("ComicVine", UIPresenter.print_info),
    InfoSource.UNKNOWN: ("Unknown Source", UIPresenter.print_warning),
}


class TalkerPresenter(UIPresenter):
    """Console output for online search and tagging."""

    @staticmethod
    def print_metadata_source_message(source: InfoSource, comic: Comic) -> None:
        """Print appropriate message based on metadata source."""
        if source not in SOURCE_MESSAGES:
            return

        message_text, print_func = SOURCE_MESSAGES[source]
        if source != InfoSource.UNKNOWN:
            print_func(
                f"Found {message_text} in '{comic}' metadata and using that to get the metadata..."
            )
        else:
            print_func(f"Found {message_text} in '{comic}' metadata. Skipping...")

    @classmethod
    def print_match_results(cls, results: OnlineMatchResults) -> None:
        """Print all match results."""
        sections = (
            ("Successful Matches:", results.good_matches, cls.print_success),
            ("No Matches:", results.no_matches, cls.print_warning),
            ("Skipped Multiple Matches:", results.skipped_matches, cls.print_warning),
        )
        for title, comics, print_func in sections:
            if comics:
                cls.print_title(title)
                for comic in comics:
                    print_func(f"{comic}")

    @classmethod
    def print_multiple_match_prompt(cls, fn: Path) -> None:
        """Print prompt for multiple matches."""
        cls.print_heading(f"\n{fn.name} - Results found:")

    @classmethod
    def print_rate_limit_status(
        cls, remaining: int | None, limit: int | None, reset: datetime | None
    ) -> None:
        """Print the sustained (daily) Metron API quota remaining, if known."""
        if not isinstance(remaining, int) or not isinstance(limit, int):
            return

        msg = f"Metron API: {remaining:,}/{limit:,} daily requests remaining"
        if isinstance(reset, datetime):
            msg += f" (resets {reset.astimezone().strftime('%H:%M %Z')})"
        cls.print_info(msg)

    @classmethod
    def print_metadata_write_success(  # noqa: PLR0913, PLR0917
        cls,
        formats: list[str],
        series_name: str,
        issue: str,
        year: int,
        filename: str,
        is_collection: bool,
    ) -> None:
        """Print success message for metadata writing."""
        collection_text = " (Collection)" if is_collection else ""
        fmt = " and ".join(formats)
        cls.print_success(
            f"Writing {fmt} metadata using "
            f"'{series_name} #{issue} ({year}){collection_text}' "
            f"for '{filename}'."
        )


class MetadataExtractor:
    """Handles extraction of metadata from comic files."""

    @staticmethod
    def get_id_from_metron_info(md: Metadata) -> tuple[InfoSource, int] | None:
        """Extract ID from MetronInfo metadata."""
        if not md.info_source:
            return None

        online_sources = {"metron", "comic vine"}

        for src in md.info_source:
            lower_name = src.name.lower()
            if lower_name in online_sources:
                return (
                    InfoSource.METRON if lower_name == "metron" else InfoSource.COMIC_VINE,
                    src.id_,
                )  # type: ignore
        return None

    @staticmethod
    def get_id_from_comic_info(md: Metadata) -> tuple[InfoSource, int] | None:
        """Extract ID from ComicInfo metadata."""
        if md.notes is None or not md.notes.comic_rack:
            return None

        res = get_issue_id_from_note(md.notes.comic_rack)
        if res is None:
            return None

        source_map = {"Metron": InfoSource.METRON, "Comic Vine": InfoSource.COMIC_VINE}
        src = source_map.get(res["source"])
        if src is None:
            return None

        try:
            id_ = int(res["id"])
        except ValueError:
            series_name = md.series.name if md.series else "Unknown series"
            LOGGER.exception("Comic has invalid id: %s #%s", series_name, md.issue)
            return None

        return src, id_


class Talker:
    """Class for handling online search and tagging of comic files.

    This class provides methods for identifying comics, retrieving single issues, and processing match results.
    """

    def __init__(
        self,
        api_token: str,
        formats: Iterable[MetadataFormat],
        *,
        username: str | None = None,
        redis_url: str | None = None,
    ) -> None:
        """Initialize the Talker with a Metron API token.

        Args:
            api_token: The Metron API token.
            formats: The metadata formats to write, in the order to write them.
            username: The Metron username; with `redis_url`, configures the shared
                rate limiter (see `MetronClient`).
            redis_url: The Redis server for the shared rate limiter, if any.
        """
        self.ui = TalkerPresenter()
        self.client = MetronClient(
            api_token, username=username, redis_url=redis_url, ui=self.ui
        )
        self.formats = tuple(formats)
        self.match_results = OnlineMatchResults()
        self.metadata_extractor = MetadataExtractor()
        self.searcher = IssueSearcher(self.client, self.match_results, self.ui)
        self.metadata_mapper = MetadataMapper()

    @property
    def api(self) -> Session:
        """The underlying mokkari API session."""
        return self.client.api

    def close(self) -> None:
        """Close the Metron API session's pooled connections and any Redis client."""
        self.client.close()

    def __enter__(self) -> Self:
        """Enter the context manager, returning this Talker."""
        return self

    def __exit__(self, *_exc_info: object) -> None:
        """Exit the context manager, closing pooled connections."""
        self.close()

    @staticmethod
    def _create_choice_list(match_set: list[BaseIssue]) -> list[questionary.Choice]:
        """Create a list of choices for selecting issues."""
        issue_lst = [
            questionary.Choice(title=f"{i.issue_name} ({i.cover_date})", value=i.id)
            for i in match_set
        ]
        issue_lst.append(questionary.Choice(title="Skip", value=""))
        return issue_lst

    def _select_choice_from_matches(self, fn: Path, match_set: list[BaseIssue]) -> int | None:
        """Select an issue from a list of matches, shown in the order given.

        Cover search matches come closest cover first; filename search matches come
        in cover-date order.
        """
        self.ui.print_multiple_match_prompt(fn)
        choices = self._create_choice_list(match_set)

        return questionary.select("Select an issue to match", choices=choices).ask()

    def _get_existing_metadata_id(
        self, comic: Comic
    ) -> tuple[InfoSource, int, datetime | None] | None:
        """Get existing metadata ID from comic if available."""
        extractors = {
            MetadataFormat.METRON_INFO: self.metadata_extractor.get_id_from_metron_info,
            MetadataFormat.COMIC_INFO: self.metadata_extractor.get_id_from_comic_info,
        }
        # A format without an ID falls through to the next one.
        for fmt, md in iter_metadata(comic):
            if result := extractors[fmt](md):
                source, id_ = result
                modified = (
                    md.modified
                    if source == InfoSource.METRON and fmt == MetadataFormat.METRON_INFO
                    else None
                )
                return source, id_, modified

        return None

    def _handle_existing_id(self, source: InfoSource, id_: int) -> int | None:
        """Handle cases where we have an existing ID from metadata."""
        if source == InfoSource.METRON:
            return id_
        if source == InfoSource.COMIC_VINE:
            issues = self.searcher.list_issues({"cv_id": id_})
            if issues is None:
                return None

            # This should always be 1 otherwise let's do a regular search.
            if len(issues) == 1:
                return issues[0].id
        return None

    def _process_file(
        self,
        fn: Path,
        config: ProcessingConfig,
        comic: Comic,
    ) -> SearchResult:
        """Find the Metron issue for an opened comic file."""
        if not comic.is_writable() or not comic.seems_to_be_a_comic_archive():
            LOGGER.warning("Comic appears not to be a comic or writable: %s", fn)
            self.ui.print_error(f"{fn.name} appears not to be a comic or writable.")
            return SearchResult(issue_id=None, has_multiple_matches=False)

        # Check if comic has existing metadata with ID
        if existing_id_info := self._get_existing_metadata_id(comic):
            source, id_, modified = existing_id_info
            self.ui.print_metadata_source_message(source, comic)

            if result_id := self._handle_existing_id(source, id_):
                self.match_results.add_good_match(fn)
                return SearchResult(
                    issue_id=result_id,
                    has_multiple_matches=False,
                    modified=None if config.ignore_modified else modified,
                )

        return self.searcher.search(fn, comic, config)

    def _print_rate_limit_status(self) -> None:
        """Show the user's remaining daily (sustained) Metron API quota, if known."""
        sustained = self.api.rate_limit_status.sustained
        self.ui.print_rate_limit_status(sustained.remaining, sustained.limit, sustained.reset)

    def _post_process_matches(self) -> None:
        """Post-process the match results."""
        # Print match results summary
        self.ui.print_match_results(self.match_results)

        # Ask about files with multiple matches, unless processing was stopped (a
        # fatal API error, or the user declining to wait out a rate limit): every
        # choice would need another API call.
        for match_set in self.match_results.multiple_matches:
            if self.client.stop_processing:
                self.ui.print_info("Skipping the remaining multiple matches.")
                break
            if issue_id := self._select_choice_from_matches(
                match_set.filename, match_set.matches
            ):
                self._write_issue_md(match_set.filename, issue_id)

    def _write_metadata_formats(self, comic: Comic, metadata: Metadata) -> list[str]:
        """Write metadata in the requested formats."""
        written_formats = []

        for meta_format in self.formats:
            file_name = format_list([meta_format])
            try:
                if comic.write_metadata(metadata, meta_format):
                    written_formats.append(file_name)
            except KeyError:
                LOGGER.warning("Failed to write metadata %s for '%s'.", file_name, comic)

        return written_formats

    def _write_issue_md(
        self,
        filename: Path,
        issue_id: int,
        modified: datetime | None = None,
        comic: Comic | None = None,
    ) -> None:
        """Write metadata for a comic issue.

        Pass `comic` if the file is already open, so it isn't opened again: opening
        is slow for formats like CBR, CB7 and PDF.
        """
        resp = self.client.call(
            lambda: self.api.issue(issue_id, if_modified_since=modified),
            "Failed to retrieve data",
        )
        if resp is None:
            # None is a 304 Not Modified only if the call didn't fail; a failure
            # has already been reported by MetronClient.call.
            if modified is not None and not self.client.last_call_failed:
                self.ui.print_info(
                    f"{filename.name} has not been modified since last tagging."
                )
            return

        if comic is None and (comic := open_comic(filename)) is None:
            return

        meta_data = Metadata()
        meta_data.set_default_page_list(comic.get_number_of_pages())

        md = self.metadata_mapper.map_response_to_metadata(resp)
        md.overlay(meta_data)

        if written_formats := self._write_metadata_formats(comic, md):
            series_format = md.series.format if md.series else None
            collection = bool(series_format) and series_format.lower() in COLLECTION_FORMATS
            self.ui.print_metadata_write_success(
                formats=written_formats,
                series_name=(md.series.name if md.series else None) or "Unknown",
                issue=md.issue or "Unknown",
                year=md.cover_date.year if md.cover_date else 0,
                filename=filename.name,
                is_collection=collection,
            )
        else:
            self.ui.print_error(
                f"There was a problem writing metadata for '{filename.name}'. Check logs for details."
            )

    def _should_skip_existing_metadata(self, comic: Comic, config: ProcessingConfig) -> bool:
        """Check if file should be skipped because it already has a format to be written."""
        if not config.ignore_existing:
            return False
        return any(comic.has_metadata(fmt) for fmt in self.formats)

    def identify_comics(
        self, file_list: list[Path], config: ProcessingConfig | None = None
    ) -> None:
        """Identify and tag comics from a list of files.

        Args:
            file_list: The comics to tag.
            config: How to search and when to skip a comic; the defaults if not given.
        """
        config = config or ProcessingConfig()
        # Reset stop flag at start of processing
        self.client.stop_processing = False

        title_suffix = (
            f" (Series ID: {config.series_id})" if config.series_id is not None else ""
        )
        self.ui.print_title(f"Starting Online Search and Tagging{title_suffix}:")

        for fn in file_list:
            # Check if processing should stop (e.g., rate limit declined)
            if self.client.stop_processing:
                self.ui.print_info("Stopping processing of remaining files.")
                break

            comic = open_comic(fn)
            if comic is None:
                continue

            if self._should_skip_existing_metadata(comic, config):
                self.ui.print_warning(f"{fn.name} has metadata. Skipping...")
                continue

            result = self._process_file(fn, config, comic)

            if result.issue_id:
                self._write_issue_md(fn, result.issue_id, result.modified, comic)
            elif not result.has_multiple_matches:
                self.ui.print_error(f"No Match for '{fn.name}'.")

        # Print match results
        self._post_process_matches()
        self._print_rate_limit_status()

    def retrieve_single_issue(self, id_: int, fn: Path) -> None:
        """Retrieve and write metadata for a single issue."""
        self._write_issue_md(fn, id_)
        self._print_rate_limit_status()
