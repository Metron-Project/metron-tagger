"""Tests for searching Metron by cover and by filename."""

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from comicfn2dict import comicfn2dict
from imagehash import hex_to_hash
from mokkari.schemas.issue import CoverMatch
from mokkari.utils import hamming_distance

from metrontagger.cover_match import (
    COVER_ACCEPT_DISTANCE,
    COVER_ACCEPT_MARGIN,
    COVER_SEARCH_MAX_DISTANCE,
    HALF_COVER_HAMMING_DISTANCE,
)
from metrontagger.metron_client import MetronClient
from metrontagger.search import (
    CoverMatches,
    IssueSearcher,
    MultipleMatch,
    OnlineMatchResults,
    ProcessingConfig,
    SearchResult,
)
from metrontagger.ui import UIPresenter
from tests.fakes import SEARCH_HASH, create_mock_base_issue, hash_at_distance, tzinfo


@pytest.fixture
def searcher(mock_api):
    """Create an IssueSearcher with a mocked API."""
    ui = UIPresenter()
    with patch("metrontagger.metron_client.mokkari.api", return_value=mock_api):
        client = MetronClient("my-token", ui=ui)
    return IssueSearcher(client, OnlineMatchResults(), ui)


def test_online_match_results_initialization():
    """Test OnlineMatchResults initialization."""
    results = OnlineMatchResults()
    assert results.good_matches == []
    assert results.no_matches == []
    assert results.multiple_matches == []
    assert results.skipped_matches == []


def test_online_match_results_add_good_match():
    """Test adding a good match."""
    results = OnlineMatchResults()
    path = Path("test.cbz")
    results.add_good_match(path)
    assert path in results.good_matches


def test_online_match_results_add_no_match():
    """Test adding a no match."""
    results = OnlineMatchResults()
    path = Path("test.cbz")
    results.add_no_match(path)
    assert path in results.no_matches


def test_online_match_results_add_skipped_match():
    """Test adding a skipped match."""
    results = OnlineMatchResults()
    path = Path("test.cbz")
    results.add_skipped_match(path)
    assert path in results.skipped_matches
    assert len(results.skipped_matches) == 1


def test_online_match_results_add_multiple_skipped_matches():
    """Test adding multiple skipped matches."""
    results = OnlineMatchResults()
    paths = [Path("test1.cbz"), Path("test2.cbz"), Path("test3.cbz")]

    for path in paths:
        results.add_skipped_match(path)

    assert len(results.skipped_matches) == 3
    assert all(path in results.skipped_matches for path in paths)


def test_online_match_results_add_multiple_match():
    """Test adding a multiple match."""
    results = OnlineMatchResults()
    multi_match = MultipleMatch(Path("test.cbz"), [create_mock_base_issue()])
    results.add_multiple_match(multi_match)
    assert multi_match in results.multiple_matches


def test_multiple_match_initialization():
    """Test MultipleMatch initialization."""
    filename = Path("test.cbz")
    matches = [create_mock_base_issue()]
    multi_match = MultipleMatch(filename, matches)
    assert multi_match.filename == filename
    assert multi_match.matches == matches


@patch("metrontagger.search.comicfn2dict")
@patch("metrontagger.search.create_query_params")
@patch("metrontagger.comics.Comic")
def test_search_by_filename_multiple_matches_skip_enabled(
    mock_comic_class, mock_create_params, mock_comicfn2dict, searcher
):
    """Test search by filename with multiple matches and skip_multiple=True."""
    mock_comic = Mock()
    mock_comic_class.return_value = mock_comic
    mock_comicfn2dict.return_value = {"series": "Test", "issue": "1"}
    mock_create_params.return_value = {"series": "Test"}

    multiple_issues = [
        create_mock_base_issue(123, "hash1"),
        create_mock_base_issue(124, "hash2"),
    ]
    searcher.client.api.issues_list.return_value = multiple_issues

    with patch.object(searcher.cover_matcher, "filter_by_hamming_distance", return_value=[]):
        config = ProcessingConfig(skip_multiple=True)
        search_result = searcher._search_by_filename(Path("test.cbz"), mock_comic, config)

        assert search_result.issue_id is None
        assert search_result.has_multiple_matches is False
        assert len(searcher.match_results.skipped_matches) == 1
        assert len(searcher.match_results.multiple_matches) == 0


@patch("metrontagger.search.comicfn2dict")
@patch("metrontagger.search.create_query_params")
@patch("metrontagger.comics.Comic")
def test_search_by_filename_multiple_matches_skip_disabled(
    mock_comic_class, mock_create_params, mock_comicfn2dict, searcher
):
    """Test search by filename with multiple matches and skip_multiple=False."""
    mock_comic = Mock()
    mock_comic_class.return_value = mock_comic
    mock_comicfn2dict.return_value = {"series": "Test", "issue": "1"}
    mock_create_params.return_value = {"series": "Test"}

    multiple_issues = [
        create_mock_base_issue(123, "hash1"),
        create_mock_base_issue(124, "hash2"),
    ]
    searcher.client.api.issues_list.return_value = multiple_issues

    with patch.object(searcher.cover_matcher, "filter_by_hamming_distance", return_value=[]):
        config = ProcessingConfig(skip_multiple=False)
        search_result = searcher._search_by_filename(Path("test.cbz"), mock_comic, config)

        assert search_result.issue_id is None
        assert search_result.has_multiple_matches is True
        assert len(searcher.match_results.skipped_matches) == 0
        assert len(searcher.match_results.multiple_matches) == 1


@patch("metrontagger.search.comicfn2dict")
@patch("metrontagger.search.create_query_params")
@patch("metrontagger.comics.Comic")
def test_search_by_filename_single_match_within_hamming_skip_enabled(
    mock_comic_class, mock_create_params, mock_comicfn2dict, searcher
):
    """Test search with single match within hamming distance when skip_multiple=True."""
    mock_comic = Mock()
    mock_comic_class.return_value = mock_comic
    mock_comicfn2dict.return_value = {"series": "Test", "issue": "1"}
    mock_create_params.return_value = {"series": "Test"}

    single_issue = create_mock_base_issue()
    searcher.client.api.issues_list.return_value = [single_issue]

    with patch.object(searcher.cover_matcher, "is_within_hamming_distance", return_value=True):
        config = ProcessingConfig(skip_multiple=True)
        search_result = searcher._search_by_filename(Path("test.cbz"), mock_comic, config)

        assert search_result.issue_id == 123
        assert search_result.has_multiple_matches is False
        assert len(searcher.match_results.good_matches) == 1
        assert len(searcher.match_results.skipped_matches) == 0


@patch("metrontagger.search.comicfn2dict")
@patch("metrontagger.search.create_query_params")
@patch("metrontagger.comics.Comic")
def test_search_by_filename_single_match_outside_hamming_skip_enabled(
    mock_comic_class, mock_create_params, mock_comicfn2dict, searcher
):
    """Test search with single match outside hamming distance when skip_multiple=True."""
    mock_comic = Mock()
    mock_comic_class.return_value = mock_comic
    mock_comicfn2dict.return_value = {"series": "Test", "issue": "1"}
    mock_create_params.return_value = {"series": "Test"}

    single_issue = create_mock_base_issue()
    searcher.client.api.issues_list.return_value = [single_issue]

    with patch.object(
        searcher.cover_matcher, "is_within_hamming_distance", return_value=False
    ):
        config = ProcessingConfig(skip_multiple=True)
        search_result = searcher._search_by_filename(Path("test.cbz"), mock_comic, config)

        assert search_result.issue_id is None
        assert search_result.has_multiple_matches is False
        assert len(searcher.match_results.skipped_matches) == 1
        assert len(searcher.match_results.multiple_matches) == 0


@patch("metrontagger.search.comicfn2dict")
@patch("metrontagger.search.create_query_params")
@patch("metrontagger.comics.Comic")
def test_search_by_filename_single_match(
    mock_comic_class, mock_create_params, mock_comicfn2dict, searcher
):
    """Test search by filename with single match."""
    mock_comic = Mock()
    mock_comic_class.return_value = mock_comic
    mock_comicfn2dict.return_value = {"series": "Test", "issue": "1"}
    mock_create_params.return_value = {"series": "Test"}

    single_issue = create_mock_base_issue()
    searcher.client.api.issues_list.return_value = [single_issue]

    with patch.object(searcher.cover_matcher, "is_within_hamming_distance", return_value=True):
        config = ProcessingConfig()
        search_result = searcher._search_by_filename(Path("test.cbz"), mock_comic, config)
        assert search_result.issue_id == 123
        assert search_result.has_multiple_matches is False


@patch("metrontagger.search.comicfn2dict")
@patch("metrontagger.search.create_query_params")
@patch("metrontagger.comics.Comic")
def test_search_by_filename_no_matches(
    mock_comic_class, mock_create_params, mock_comicfn2dict, searcher
):
    """Test search by filename with no matches."""
    mock_comic = Mock()
    mock_comic_class.return_value = mock_comic
    mock_comicfn2dict.return_value = {"series": "Test", "issue": "1"}
    mock_create_params.return_value = {"series": "Test"}

    searcher.client.api.issues_list.return_value = []

    config = ProcessingConfig()
    search_result = searcher._search_by_filename(Path("test.cbz"), mock_comic, config)
    assert search_result.issue_id is None
    assert search_result.has_multiple_matches is False
    assert len(searcher.match_results.no_matches) == 1


@patch("metrontagger.search.comicfn2dict")
@patch("metrontagger.search.create_query_params")
@patch("metrontagger.comics.Comic")
def test_search_by_filename_multiple_matches(
    mock_comic_class, mock_create_params, mock_comicfn2dict, searcher
):
    """Test search by filename with multiple matches."""
    mock_comic = Mock()
    mock_comic_class.return_value = mock_comic
    mock_comicfn2dict.return_value = {"series": "Test", "issue": "1"}
    mock_create_params.return_value = {"series": "Test"}

    multiple_issues = [create_mock_base_issue(), create_mock_base_issue()]
    searcher.client.api.issues_list.return_value = multiple_issues

    with patch.object(searcher.cover_matcher, "filter_by_hamming_distance", return_value=[]):
        config = ProcessingConfig()
        search_result = searcher._search_by_filename(Path("test.cbz"), mock_comic, config)
        assert search_result.issue_id is None
        assert search_result.has_multiple_matches is True
        assert len(searcher.match_results.multiple_matches) == 1


@patch("metrontagger.search.comicfn2dict")
@patch("metrontagger.search.create_query_params")
@patch("metrontagger.comics.Comic")
def test_skip_multiple_with_accept_only_both_enabled(
    mock_comic_class, mock_create_params, mock_comicfn2dict, searcher
):
    """Test behavior when both skip_multiple and accept_only are enabled."""
    mock_comic = Mock()
    mock_comic_class.return_value = mock_comic
    mock_comicfn2dict.return_value = {"series": "Test", "issue": "1"}
    mock_create_params.return_value = {"series": "Test"}

    single_issue = create_mock_base_issue()
    searcher.client.api.issues_list.return_value = [single_issue]

    with patch.object(
        searcher.cover_matcher, "is_within_hamming_distance", return_value=False
    ):
        config = ProcessingConfig(accept_only=True, skip_multiple=True)
        search_result = searcher._search_by_filename(Path("test.cbz"), mock_comic, config)

        # accept_only should take precedence
        assert search_result.issue_id == 123
        assert search_result.has_multiple_matches is False
        assert len(searcher.match_results.good_matches) == 1
        assert len(searcher.match_results.skipped_matches) == 0


@patch("metrontagger.search.comicfn2dict")
@patch("metrontagger.search.create_query_params")
@patch("metrontagger.comics.Comic")
def test_skip_multiple_with_series_id_filter(
    mock_comic_class, mock_create_params, mock_comicfn2dict, searcher
):
    """Test skip_multiple works correctly with series_id filtering."""
    mock_comic = Mock()
    mock_comic_class.return_value = mock_comic
    mock_comicfn2dict.return_value = {"series": "Test", "issue": "1"}
    mock_create_params.return_value = {"series": "Test", "series_id": "42"}

    multiple_issues = [create_mock_base_issue(123), create_mock_base_issue(124)]
    searcher.client.api.issues_list.return_value = multiple_issues

    with patch.object(searcher.cover_matcher, "filter_by_hamming_distance", return_value=[]):
        config = ProcessingConfig(series_id=42, skip_multiple=True)
        search_result = searcher._search_by_filename(Path("test.cbz"), mock_comic, config)

        assert search_result.issue_id is None
        assert search_result.has_multiple_matches is False
        assert len(searcher.match_results.skipped_matches) == 1


@patch("metrontagger.search.comicfn2dict")
@patch("metrontagger.search.create_query_params")
@patch("metrontagger.comics.Comic")
def test_skip_multiple_with_hamming_filter_reduces_to_single(
    mock_comic_class, mock_create_params, mock_comicfn2dict, searcher
):
    """Test that hamming distance filtering can reduce multiple matches to single match."""
    mock_comic = Mock()
    mock_comic_class.return_value = mock_comic
    mock_comicfn2dict.return_value = {"series": "Test", "issue": "1"}
    mock_create_params.return_value = {"series": "Test"}

    multiple_issues = [
        create_mock_base_issue(123, "hash1"),
        create_mock_base_issue(124, "hash2"),
    ]
    searcher.client.api.issues_list.return_value = multiple_issues

    # Hamming filter returns only one match
    with patch.object(
        searcher.cover_matcher, "filter_by_hamming_distance", return_value=[multiple_issues[0]]
    ):
        config = ProcessingConfig(skip_multiple=True)
        search_result = searcher._search_by_filename(Path("test.cbz"), mock_comic, config)

        # Should accept the single hamming match even with skip_multiple=True
        assert search_result.issue_id == 123
        assert search_result.has_multiple_matches is False
        assert len(searcher.match_results.good_matches) == 1
        assert len(searcher.match_results.skipped_matches) == 0


@patch("metrontagger.search.comicfn2dict", return_value={})
@patch("metrontagger.search.create_query_params", return_value=None)
@patch("metrontagger.comics.Comic")
def test_search_by_filename_parse_error(
    mock_comic_class,
    mock_create_params,  # noqa: ARG001
    mock_comicfn2dict,  # noqa: ARG001
    searcher,
):
    """Test search by filename with parse error."""
    mock_comic = Mock()
    mock_comic_class.return_value = mock_comic

    config = ProcessingConfig()
    search_result = searcher._search_by_filename(Path("unparseable.cbz"), mock_comic, config)
    assert search_result.issue_id is None
    assert search_result.has_multiple_matches is False


BOBA_FETT = Path("Star Wars - The Book of Boba Fett 005 (2027) (Digital).cbz")
BOBA_FETT_SERIES = "Star Wars: The Book of Boba Fett"


def test_cover_search_params_defaults_issue_to_one():
    """A filename without an issue number is searched as #1, like the filename search."""
    params = IssueSearcher._cover_search_params({"year": "2026"}, None)
    assert params is not None
    assert params["number"] == "1"


def test_cover_search_params():
    """The filename's number and a year either side of its year narrow the search."""
    params = IssueSearcher._cover_search_params({"issue": "005", "year": "2027"}, None)
    assert params == {
        "number": "5",
        "cover_date_range_after": "2026-01-01",
        "cover_date_range_before": "2028-12-31",
    }


@pytest.mark.parametrize("metadata", [{"issue": "150", "year": "2016"}, {"issue": "150"}])
def test_cover_search_params_series_id(metadata):
    """A given series id replaces the year range, which may be the series' start year."""
    assert IssueSearcher._cover_search_params(metadata, 42) == {
        "number": "150",
        "series_id": 42,
    }


@pytest.mark.parametrize(
    "metadata",
    [
        pytest.param({"issue": "5"}, id="no-year"),
        pytest.param({"issue": "5", "year": "20xx"}, id="bad-year"),
        pytest.param({"issue": "5", "year": "0000"}, id="implausible-year"),
        pytest.param({"issue": "5", "year": "3020"}, id="future-year"),
        pytest.param({"issue": "5", "year": "20\u00b2\u00b2"}, id="non-ascii-digits"),
    ],
)
def test_cover_search_params_missing_fields(metadata):
    """Without a plausible four-digit year, the cover search isn't used."""
    assert IssueSearcher._cover_search_params(metadata, None) is None


def cover_issue(issue_id: int, bits: int, series_name: str = BOBA_FETT_SERIES):
    """A search result whose cover is `bits` from SEARCH_HASH, in the filename's series."""
    return create_mock_base_issue(issue_id, hash_at_distance(bits), series_name)


def search_by_cover(searcher, results, config=None, hashes=(SEARCH_HASH,), filename=BOBA_FETT):
    """Run _search_by_cover with the API returning `results` (a list per request).

    Each of `hashes` is a hash (searched as a whole cover) or a (hash, limit) pair.
    Like mokkari, each result's distance is worked out from the hash searched.
    """
    responses = iter(results)

    def issues_by_cover_hash(cover_hash, **_kwargs):
        return [
            CoverMatch.model_construct(
                issue=issue, distance=hamming_distance(cover_hash, issue.cover_hash)
            )
            for issue in next(responses)
        ]

    searcher.client.api.issues_by_cover_hash.side_effect = issues_by_cover_hash
    parsed = comicfn2dict(filename, verbose=0)
    search_hashes = tuple(
        h if isinstance(h, tuple) else (h, COVER_ACCEPT_DISTANCE) for h in hashes
    )
    with patch.object(searcher.cover_matcher, "get_search_hashes", return_value=search_hashes):
        return searcher._search_by_cover(
            filename, Mock(), config or ProcessingConfig(), parsed
        )


def test_search_by_cover_accepts_clear_closest_match(searcher):
    """The Boba Fett case: the closest issue is 16 bits off but clear of the next."""
    issue = cover_issue(185209, 16)
    other = cover_issue(171897, 16 + COVER_ACCEPT_MARGIN)
    result = search_by_cover(searcher, [[other, issue]])

    assert result == CoverMatches(accepted=issue)
    # The cover search only reports; _process_file records the outcome.
    results = searcher.match_results
    assert results.good_matches == []
    assert results.no_matches == []
    assert results.multiple_matches == []
    assert results.skipped_matches == []
    searcher.client.api.issues_by_cover_hash.assert_called_once_with(
        str(SEARCH_HASH),
        max_distance=COVER_SEARCH_MAX_DISTANCE,
        params={
            "number": "5",
            "cover_date_range_after": "2026-01-01",
            "cover_date_range_before": "2028-12-31",
        },
    )


@pytest.mark.parametrize(
    ("distances", "reason"),
    [
        ((4, 4 + COVER_ACCEPT_MARGIN - 1), "runner-up too close"),
        ((COVER_ACCEPT_DISTANCE + 1,), "too far"),
    ],
)
def test_search_by_cover_candidates_when_not_clear(searcher, distances, reason):
    """Results that are too far or too close together are candidates, closest first."""
    issues = [cover_issue(i, d) for i, d in enumerate(distances)]
    result = search_by_cover(searcher, [list(reversed(issues))])

    assert result == CoverMatches(candidates=issues), reason


def test_search_by_cover_accept_only_keeps_distance_limit(searcher):
    """--accept-only doesn't accept a lone cover result beyond COVER_ACCEPT_DISTANCE.

    The filename search applies --accept-only to its own series and number match.
    """
    issue = cover_issue(7, COVER_ACCEPT_DISTANCE + 2)
    result = search_by_cover(searcher, [[issue]], ProcessingConfig(accept_only=True))

    assert result == CoverMatches(candidates=[issue])


def test_search_by_cover_accept_only_needs_series_agreement(searcher):
    """--accept-only doesn't accept a lone result from an unrelated series."""
    wrong = cover_issue(161431, 16, "Monster High: Boomuda Triangle")
    filename = Path("Punisher - Red Band 003 (2026) (c2c).cbz")
    config = ProcessingConfig(accept_only=True)
    result = search_by_cover(searcher, [[wrong]], config, filename=filename)

    # Not accepted, and not offered either: its series disagrees.
    assert result == CoverMatches()


def test_search_by_cover_tries_left_half_of_spread(searcher):
    """For a spread, the left half is searched when the right half finds nothing."""
    left = hex_to_hash(hash_at_distance(8))
    issue = cover_issue(9, 8)
    result = search_by_cover(searcher, [[], [issue]], hashes=(SEARCH_HASH, left))

    assert result == CoverMatches(accepted=issue)
    assert searcher.client.api.issues_by_cover_hash.call_count == 2


def test_search_by_cover_skips_unsearchable_hash(searcher):
    """A hash that isn't 16 hex digits is warned about and skipped, not sent to Metron.

    The remaining hashes are still searched.
    """
    big_hash = hex_to_hash("0" * 64)  # a 16x16 hash: 64 hex digits
    issue = cover_issue(9, 2)
    with patch.object(searcher.ui, "print_warning") as mock_warning:
        result = search_by_cover(searcher, [[issue]], hashes=(big_hash, SEARCH_HASH))

    assert result == CoverMatches(accepted=issue)
    mock_warning.assert_called_once()
    searcher.client.api.issues_by_cover_hash.assert_called_once()
    assert searcher.client.api.issues_by_cover_hash.call_args.args == (str(SEARCH_HASH),)


def test_search_by_cover_no_results(searcher):
    """No cover match gives nothing to accept and no candidates."""
    assert search_by_cover(searcher, [[]]) == CoverMatches()


def test_search_by_cover_api_error_keeps_earlier_candidates(searcher):
    """An API error ends the search but keeps what earlier hashes found."""
    far = cover_issue(1, COVER_ACCEPT_DISTANCE + 2)
    left = hex_to_hash(hash_at_distance(1))
    far_match = CoverMatch.model_construct(issue=far, distance=COVER_ACCEPT_DISTANCE + 2)
    with patch.object(searcher.client, "call", side_effect=[[far_match], None]):
        result = search_by_cover(searcher, [], hashes=(SEARCH_HASH, left))
    assert result == CoverMatches(candidates=[far])


@pytest.mark.parametrize(
    ("filename", "hashes"),
    [
        pytest.param(Path("Star Wars 005.cbz"), (SEARCH_HASH,), id="no-year"),
        pytest.param(BOBA_FETT, (), id="no-cover-hash"),
    ],
)
def test_search_by_cover_skipped(searcher, filename, hashes):
    """Without a year or a cover hash, no cover search request is made."""
    assert search_by_cover(searcher, [], hashes=hashes, filename=filename) == CoverMatches()
    searcher.client.api.issues_by_cover_hash.assert_not_called()


def run_search(searcher, cover, config=None):
    """Run search with the cover search returning `cover`."""
    with (
        patch.object(searcher, "_search_by_cover", return_value=cover),
        patch.object(searcher, "_search_by_filename") as by_filename,
    ):
        result = searcher.search(BOBA_FETT, Mock(), config or ProcessingConfig())
    return result, by_filename


def test_search_uses_cover_search_first(searcher):
    """An accepted cover match is recorded without running the filename search."""
    issue = cover_issue(1, 0)
    result, by_filename = run_search(searcher, CoverMatches(accepted=issue))

    assert result == SearchResult(issue_id=1, has_multiple_matches=False)
    assert searcher.match_results.good_matches == [BOBA_FETT]
    by_filename.assert_not_called()


def test_search_falls_back_with_cover_candidates(searcher):
    """Without an accepted cover match, the filename search runs with the candidates."""
    candidate = cover_issue(1, COVER_ACCEPT_DISTANCE + 2)
    result, by_filename = run_search(searcher, CoverMatches(candidates=[candidate]))

    assert result is by_filename.return_value
    assert by_filename.call_args.args[4] == [candidate]


def test_search_stops_after_fatal_cover_error(searcher):
    """A fatal API error in the cover search doesn't go on to the filename search."""
    searcher.client.stop_processing = True
    result, by_filename = run_search(searcher, CoverMatches())

    assert result == SearchResult(issue_id=None, has_multiple_matches=False)
    by_filename.assert_not_called()


def test_search_by_cover_prompts_when_series_disagrees(searcher):
    """A close, clear cover from an unrelated series isn't accepted.

    A CGC-slab photo of Punisher: Red Band #3 was closest to Monster High #3's cover.
    """
    wrong = cover_issue(161431, 16, "Monster High: Boomuda Triangle")
    right = cover_issue(156898, 20, "Punisher: Red Band")
    filename = Path("Punisher - Red Band 003 (2026) (c2c).cbz")
    result = search_by_cover(searcher, [[right, wrong]], filename=filename)

    # Only the candidate whose series agrees is offered.
    assert result == CoverMatches(candidates=[right])


@pytest.mark.parametrize(
    ("metadata", "series_name", "expected"),
    [
        pytest.param(
            {"series": "Star Wars", "title": "The Book of Boba Fett"},
            BOBA_FETT_SERIES,
            True,
            id="series-split-from-title",
        ),
        pytest.param(
            {"series": "Ghost Rider"}, "Ghost Rider: Kushala", True, id="shared-word"
        ),
        pytest.param({"series": "Pokémon"}, "Pokemon Adventures", True, id="accents"),
        pytest.param({"series": "Punisher - Red Band"}, "Monster High", False, id="unrelated"),
        pytest.param({"series": "The Flash"}, "The Boys", False, id="stop-words-only"),
        pytest.param({}, BOBA_FETT_SERIES, False, id="no-series"),
    ],
)
def test_series_agrees(metadata, series_name, expected):
    """The issue's series must share a distinctive word with the filename's series/title."""
    issue = create_mock_base_issue(series_name=series_name)
    assert IssueSearcher._series_agrees(metadata, issue) is expected


@pytest.mark.parametrize(
    ("filename_series", "series_name"),
    [("Iron Man", "The Amazing Spider-Man"), ("X-Factor", "X-Men")],
)
def test_series_agrees_ignores_parts_of_hyphenated_names(filename_series, series_name):
    """Sharing "man" or "x" from a hyphenated name doesn't make two series agree."""
    issue = create_mock_base_issue(series_name=series_name)
    assert IssueSearcher._series_agrees({"series": filename_series}, issue) is False


def test_search_parses_filename_once(searcher):
    """The filename is parsed once and shared by the cover and filename searches."""
    parsed = {"series": "Test", "issue": "1", "year": "2026"}
    with (
        patch("metrontagger.search.comicfn2dict", return_value=parsed) as parse,
        patch.object(searcher, "_search_by_cover", return_value=CoverMatches()) as by_cover,
        patch.object(searcher, "_search_by_filename") as by_filename,
    ):
        searcher.search(BOBA_FETT, Mock(), ProcessingConfig())

    parse.assert_called_once()
    assert by_cover.call_args.args[3] is parsed
    assert by_filename.call_args.args[3] is parsed


@patch("metrontagger.search.comicfn2dict")
@patch("metrontagger.search.create_query_params")
def test_search_by_filename_multiple_matches_sorted_by_cover_date(
    mock_create_params, mock_comicfn2dict, searcher
):
    """Filename search matches are still offered in cover-date order."""
    mock_comicfn2dict.return_value = {"series": "Test", "issue": "1"}
    mock_create_params.return_value = {"series_q": "Test", "number": "1"}
    later = create_mock_base_issue(1)
    later.cover_date = datetime(2026, 5, 1, tzinfo=tzinfo).date()
    earlier = create_mock_base_issue(2)
    earlier.cover_date = datetime(2025, 1, 1, tzinfo=tzinfo).date()
    searcher.client.api.issues_list.return_value = [later, earlier]

    with patch.object(searcher.cover_matcher, "filter_by_hamming_distance", return_value=[]):
        searcher._search_by_filename(Path("test.cbz"), Mock(), ProcessingConfig())

    assert searcher.match_results.multiple_matches[0].matches == [earlier, later]


@pytest.mark.parametrize(
    ("accepted_id", "skip_multiple", "expected", "outcome"),
    [
        (2, False, SearchResult(issue_id=2, has_multiple_matches=False), "good"),
        (2, True, SearchResult(issue_id=2, has_multiple_matches=False), "good"),
        (None, True, SearchResult(issue_id=None, has_multiple_matches=False), "skipped"),
        (None, False, SearchResult(issue_id=None, has_multiple_matches=True), "multiple"),
    ],
)
def test_resolve_search(searcher, accepted_id, skip_multiple, expected, outcome):
    """An accepted issue wins; otherwise the comic is skipped or its candidates kept."""
    candidates = [create_mock_base_issue(1), create_mock_base_issue(2)]
    accepted = candidates[1] if accepted_id else None
    config = ProcessingConfig(skip_multiple=skip_multiple)

    assert searcher._resolve_search(BOBA_FETT, accepted, candidates, config) == expected
    results = searcher.match_results
    assert results.good_matches == ([BOBA_FETT] if outcome == "good" else [])
    assert results.skipped_matches == ([BOBA_FETT] if outcome == "skipped" else [])
    expected_multiple = [MultipleMatch(BOBA_FETT, candidates)] if outcome == "multiple" else []
    assert results.multiple_matches == expected_multiple


def test_search_by_cover_tries_left_half_after_unaccepted_right_half(searcher):
    """A spread's left half is still searched when the right half's results are rejected.

    For a right-to-left book, the right half is the back cover and can pull in
    unrelated covers; the left half is the front cover.
    """
    left = hex_to_hash(hash_at_distance(8))
    unrelated = cover_issue(1, 4, "Some Other Series")
    issue = cover_issue(9, 8)
    result = search_by_cover(searcher, [[unrelated], [issue]], hashes=(SEARCH_HASH, left))

    assert result == CoverMatches(accepted=issue)
    assert searcher.client.api.issues_by_cover_hash.call_count == 2


def test_search_by_cover_candidates_from_every_hash(searcher):
    """If no hash gives an accepted match, all results are candidates, closest first."""
    left = hex_to_hash(hash_at_distance(1))
    far = cover_issue(1, COVER_ACCEPT_DISTANCE + 2)
    near = cover_issue(2, COVER_ACCEPT_DISTANCE + 1)
    # The left half sees `far` again (now 1 bit closer); it's listed once.
    result = search_by_cover(searcher, [[far], [near, far]], hashes=(SEARCH_HASH, left))

    assert result == CoverMatches(candidates=[near, far])


def test_search_by_cover_series_id_skips_series_check(searcher):
    """With --id, a match isn't rejected because the filename's series name differs."""
    issue = cover_issue(300, 0, "The Amazing Spider-Man")
    config = ProcessingConfig(series_id=42)
    result = search_by_cover(searcher, [[issue]], config, filename=Path("ASM 300 (1988).cbz"))

    assert result == CoverMatches(accepted=issue)


def test_search_by_cover_only_invalid_hashes_falls_back(searcher):
    """If no result has a usable cover hash, there are no candidates to offer."""
    invalid = create_mock_base_issue(2, "abcd", BOBA_FETT_SERIES)
    assert search_by_cover(searcher, [[invalid]]) == CoverMatches()


def search_by_filename(searcher, results, cover_candidates, config=None, params=None):
    """Run _search_by_filename with the API returning `results` and cover candidates."""
    if params is None:
        params = {"series_q": "Test", "number": "1"}
    searcher.client.api.issues_list.return_value = results
    with (
        patch("metrontagger.search.create_query_params", return_value=params),
        patch.object(searcher.cover_matcher, "is_within_hamming_distance", return_value=False),
        patch.object(searcher.cover_matcher, "filter_by_hamming_distance", return_value=[]),
    ):
        return searcher._search_by_filename(
            BOBA_FETT, Mock(), config or ProcessingConfig(), {}, cover_candidates
        )


def test_search_by_filename_accept_only_after_rejected_cover(searcher):
    """--accept-only still takes a lone filename match the cover search couldn't accept.

    For example, "ASM 300" shares no words with "The Amazing Spider-Man".
    """
    cover_candidate = cover_issue(1, 2, "The Amazing Spider-Man")
    match = create_mock_base_issue(1)
    config = ProcessingConfig(accept_only=True)
    result = search_by_filename(searcher, [match], [cover_candidate], config)

    assert result == SearchResult(issue_id=1, has_multiple_matches=False)
    assert searcher.match_results.good_matches == [BOBA_FETT]


def test_search_by_filename_offers_cover_candidates_first(searcher):
    """Without a filename match, cover candidates come first, then new filename results."""
    cover_a, cover_b = cover_issue(1, 4), cover_issue(2, 6)
    later = create_mock_base_issue(3)
    later.cover_date = datetime(2026, 5, 1, tzinfo=tzinfo).date()
    earlier = create_mock_base_issue(4)
    earlier.cover_date = datetime(2025, 1, 1, tzinfo=tzinfo).date()
    # The filename search also finds cover_b; it's listed once.
    result = search_by_filename(searcher, [later, cover_b, earlier], [cover_a, cover_b])

    assert result == SearchResult(issue_id=None, has_multiple_matches=True)
    expected = [cover_a, cover_b, earlier, later]
    assert searcher.match_results.multiple_matches == [MultipleMatch(BOBA_FETT, expected)]


@pytest.mark.parametrize(
    ("results", "params"),
    [
        pytest.param([], {"series_q": "Test", "number": "1"}, id="no-filename-results"),
        pytest.param(None, None, id="unparsable-filename"),
    ],
)
def test_search_by_filename_falls_back_to_cover_candidates(searcher, results, params):
    """If the filename search finds nothing, the cover candidates are still offered."""
    candidate = cover_issue(1, COVER_ACCEPT_DISTANCE + 2)
    with patch("metrontagger.search.create_query_params", return_value=params):
        searcher.client.api.issues_list.return_value = results
        result = searcher._search_by_filename(
            BOBA_FETT, Mock(), ProcessingConfig(), {}, [candidate]
        )

    assert result == SearchResult(issue_id=None, has_multiple_matches=True)
    assert searcher.match_results.multiple_matches == [MultipleMatch(BOBA_FETT, [candidate])]
    assert not searcher.match_results.no_matches


def test_search_by_filename_api_error_offers_cover_candidates(searcher):
    """A non-fatal API error in the filename search still offers the cover candidates."""
    candidate = cover_issue(1, COVER_ACCEPT_DISTANCE + 2)
    with (
        patch("metrontagger.search.create_query_params", return_value={"number": "1"}),
        patch.object(searcher.client, "call", return_value=None),
    ):
        result = searcher._search_by_filename(
            BOBA_FETT, Mock(), ProcessingConfig(), {}, [candidate]
        )

    assert result == SearchResult(issue_id=None, has_multiple_matches=True)


def test_search_by_filename_skips_only_after_both_searches(searcher):
    """With --skip-multiple, a comic is skipped only once neither search accepts a match."""
    candidate = cover_issue(1, 4)
    config = ProcessingConfig(skip_multiple=True)
    result = search_by_filename(searcher, [create_mock_base_issue(2)], [candidate], config)

    assert result == SearchResult(issue_id=None, has_multiple_matches=False)
    assert searcher.match_results.skipped_matches == [BOBA_FETT]


def test_search_by_cover_drops_unrelated_candidates(searcher):
    """Same-number covers from unrelated series aren't offered for a comic not on Metron."""
    unrelated = [cover_issue(1, 19, "Hit Comics"), cover_issue(2, 20, "Conan & Dragonero")]
    assert search_by_cover(searcher, [unrelated]) == CoverMatches()


def test_search_by_cover_series_id_keeps_all_candidates(searcher):
    """With --id every candidate is offered, since the search is limited to that series."""
    far = cover_issue(1, COVER_ACCEPT_DISTANCE + 2, "The Amazing Spider-Man")
    config = ProcessingConfig(series_id=42)
    result = search_by_cover(searcher, [[far]], config, filename=Path("ASM 300 (1988).cbz"))
    assert result == CoverMatches(candidates=[far])


def test_search_by_cover_after_fatal_error(searcher):
    """No cover search request is made after a fatal error for this comic."""
    searcher.client.stop_processing = True
    assert search_by_cover(searcher, [[cover_issue(1, 0)]]) == CoverMatches()
    searcher.client.api.issues_by_cover_hash.assert_not_called()


@pytest.mark.parametrize(
    ("bits", "accepted"),
    [(HALF_COVER_HAMMING_DISTANCE, True), (HALF_COVER_HAMMING_DISTANCE + 2, False)],
)
def test_search_by_cover_half_cover_limit(searcher, bits, accepted):
    """A match on a spread's half is only accepted within the half-cover limit."""
    issue = cover_issue(1, bits)
    half = (SEARCH_HASH, HALF_COVER_HAMMING_DISTANCE)
    result = search_by_cover(searcher, [[issue]], hashes=(half,))

    expected = CoverMatches(accepted=issue) if accepted else CoverMatches(candidates=[issue])
    assert result == expected


KYLO_REN = Path("Star Wars - The Fall of Kylo Ren 004 (2026) (Digital) (Kileko-Empire).cbz")
SERIES_ONLY_PARAMS = {"series_q": "Star Wars", "number": "4"}
SERIES_AND_TITLE_PARAMS = {"series_q": "Star Wars The Fall of Kylo Ren", "number": "4"}


def search_kylo_ren(searcher, responses, *, cover_matches=True, config=None):
    """Run _search_by_filename on KYLO_REN, the API returning each of `responses` in turn.

    Every cover matches if `cover_matches`, otherwise none does.
    Returns the search result and the params of each API call.
    """
    searcher.client.api.issues_list.side_effect = responses
    with (
        patch.object(
            searcher.cover_matcher, "is_within_hamming_distance", return_value=cover_matches
        ),
        patch.object(
            searcher.cover_matcher,
            "filter_by_hamming_distance",
            side_effect=lambda _comic, issues: issues if cover_matches else [],
        ),
    ):
        result = searcher._search_by_filename(
            KYLO_REN,
            Mock(),
            config or ProcessingConfig(),
            comicfn2dict(KYLO_REN, verbose=0),
        )
    calls = [c.kwargs["params"] for c in searcher.client.api.issues_list.call_args_list]
    return result, calls


def test_search_by_filename_uses_series_and_title(searcher):
    """A filename split into series and title is searched on both together."""
    result, calls = search_kylo_ren(searcher, [[create_mock_base_issue(185517)]])

    assert result == SearchResult(issue_id=185517, has_multiple_matches=False)
    assert calls == [SERIES_AND_TITLE_PARAMS]


def test_search_by_filename_falls_back_to_series_only(searcher):
    """If the series and title together find nothing, the series alone is searched."""
    result, calls = search_kylo_ren(searcher, [[], [create_mock_base_issue(1)]])

    assert result == SearchResult(issue_id=1, has_multiple_matches=False)
    assert calls == [SERIES_AND_TITLE_PARAMS, SERIES_ONLY_PARAMS]


def test_search_by_filename_series_only_after_title_search_api_error(searcher):
    """An API error on the series and title search still runs the series-only search."""
    result, calls = search_kylo_ren(searcher, [None, [create_mock_base_issue(1)]])

    assert result == SearchResult(issue_id=1, has_multiple_matches=False)
    assert calls == [SERIES_AND_TITLE_PARAMS, SERIES_ONLY_PARAMS]


def test_search_by_filename_api_errors_not_no_match(searcher):
    """API errors on both searches aren't recorded as no match."""
    with patch.object(searcher.client, "call", return_value=None) as call:
        result = searcher._search_by_filename(
            KYLO_REN, Mock(), ProcessingConfig(), comicfn2dict(KYLO_REN, verbose=0)
        )

    assert result == SearchResult(issue_id=None, has_multiple_matches=False)
    assert call.call_count == 2
    assert not searcher.match_results.no_matches


def test_search_by_filename_no_series_search_after_stop(searcher):
    """A fatal API error on the series and title search stops the series-only search."""

    def stop(*_args):
        searcher.client.stop_processing = True

    with patch.object(searcher.client, "call", side_effect=stop) as call:
        result = searcher._search_by_filename(
            KYLO_REN, Mock(), ProcessingConfig(), comicfn2dict(KYLO_REN, verbose=0)
        )

    assert result == SearchResult(issue_id=None, has_multiple_matches=False)
    call.assert_called_once()
    assert not searcher.match_results.no_matches


def test_search_by_filename_offers_title_matches_after_series_api_error(searcher):
    """An API error on the series-only search still offers the series and title matches."""
    match = create_mock_base_issue(9)
    result, _ = search_kylo_ren(searcher, [[match], None], cover_matches=False)

    assert result == SearchResult(issue_id=None, has_multiple_matches=True)
    assert searcher.match_results.multiple_matches == [MultipleMatch(KYLO_REN, [match])]


def test_search_by_filename_with_series_id_ignores_title(searcher):
    """With --id the series is known, so the title isn't added to the search."""
    searcher.client.api.issues_list.return_value = [create_mock_base_issue(185517)]
    with patch.object(searcher.cover_matcher, "is_within_hamming_distance", return_value=True):
        searcher._search_by_filename(
            KYLO_REN,
            Mock(),
            ProcessingConfig(series_id=16447),
            comicfn2dict(KYLO_REN, verbose=0),
        )

    searcher.client.api.issues_list.assert_called_once_with(
        params={"series_id": "16447", "number": "4"}
    )


def test_search_by_filename_title_match_needs_cover_with_accept_only(searcher):
    """--accept-only doesn't accept a lone series and title match: the series is searched."""
    result, calls = search_kylo_ren(
        searcher,
        [[create_mock_base_issue(9)], [create_mock_base_issue(1)]],
        cover_matches=False,
        config=ProcessingConfig(accept_only=True),
    )

    assert result == SearchResult(issue_id=1, has_multiple_matches=False)
    assert calls == [SERIES_AND_TITLE_PARAMS, SERIES_ONLY_PARAMS]


def test_search_by_filename_offers_both_searches_without_cover_match(searcher):
    """Without a cover match, both searches' results are offered, each issue once.

    The series and title matches come first, then the series-only ones, each in
    cover-date order.
    """
    a, b, c, d = (create_mock_base_issue(i) for i in (1, 2, 3, 4))
    a.cover_date = datetime(2020, 1, 1, tzinfo=UTC).date()
    b.cover_date = datetime(2022, 1, 1, tzinfo=UTC).date()
    c.cover_date = datetime(2021, 1, 1, tzinfo=UTC).date()
    d.cover_date = datetime(2019, 1, 1, tzinfo=UTC).date()
    result, calls = search_kylo_ren(searcher, [[b, a], [c, b, d]], cover_matches=False)

    assert result == SearchResult(issue_id=None, has_multiple_matches=True)
    assert calls == [SERIES_AND_TITLE_PARAMS, SERIES_ONLY_PARAMS]
    assert searcher.match_results.multiple_matches == [MultipleMatch(KYLO_REN, [a, b, d, c])]


def test_search_by_filename_offers_title_matches_if_series_finds_nothing(searcher):
    """Series and title matches without a cover match are still offered."""
    match = create_mock_base_issue(9)
    result, _ = search_kylo_ren(searcher, [[match], []], cover_matches=False)

    assert result == SearchResult(issue_id=None, has_multiple_matches=True)
    assert searcher.match_results.multiple_matches == [MultipleMatch(KYLO_REN, [match])]


def test_search_by_filename_accepts_unique_title_cover_match(searcher):
    """Of several series and title matches, the only cover match is accepted."""
    match = create_mock_base_issue(7)
    searcher.client.api.issues_list.return_value = [create_mock_base_issue(6), match]
    with patch.object(
        searcher.cover_matcher, "filter_by_hamming_distance", return_value=[match]
    ):
        result = searcher._search_by_filename(
            KYLO_REN, Mock(), ProcessingConfig(), comicfn2dict(KYLO_REN, verbose=0)
        )

    assert result == SearchResult(issue_id=7, has_multiple_matches=False)
    searcher.client.api.issues_list.assert_called_once_with(params=SERIES_AND_TITLE_PARAMS)


def test_search_by_filename_story_title_searches_series_only(searcher):
    """A title after the issue number is a story title: only the series is searched."""
    filename = Path("Batman v3 050 - The Wedding.cbz")
    searcher.client.api.issues_list.return_value = [create_mock_base_issue(50)]
    with patch.object(searcher.cover_matcher, "is_within_hamming_distance", return_value=True):
        result = searcher._search_by_filename(
            filename, Mock(), ProcessingConfig(), comicfn2dict(filename, verbose=0)
        )

    assert result == SearchResult(issue_id=50, has_multiple_matches=False)
    searcher.client.api.issues_list.assert_called_once_with(
        params={"series_q": "Batman", "number": "50"}
    )


def test_search_by_filename_no_prompt_after_fatal_series_error(searcher):
    """A fatal API error on the series-only search doesn't offer the title matches."""
    responses = iter([[create_mock_base_issue(9)], None])

    def call(*_args):
        result = next(responses)
        if result is None:
            searcher.client.stop_processing = True
        return result

    with (
        patch.object(searcher.client, "call", side_effect=call),
        patch.object(searcher.cover_matcher, "is_within_hamming_distance", return_value=False),
    ):
        result = searcher._search_by_filename(
            KYLO_REN, Mock(), ProcessingConfig(), comicfn2dict(KYLO_REN, verbose=0)
        )

    assert result == SearchResult(issue_id=None, has_multiple_matches=False)
    assert not searcher.match_results.multiple_matches
    assert not searcher.match_results.no_matches


def test_search_by_filename_title_search_error_not_no_match(searcher):
    """After an API error on the series and title search, an empty series-only search
    isn't recorded as no match: the issue may just not have been found."""
    result, calls = search_kylo_ren(searcher, [None, []])

    assert result == SearchResult(issue_id=None, has_multiple_matches=False)
    assert calls == [SERIES_AND_TITLE_PARAMS, SERIES_ONLY_PARAMS]
    assert not searcher.match_results.no_matches
