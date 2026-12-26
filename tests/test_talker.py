"""Tests for the Talker class and its helper classes."""

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import ANY, Mock, patch

import pytest
from darkseid.comic import MetadataFormat
from darkseid.metadata import InfoSources, Metadata, Series
from mokkari.exceptions import ApiError
from mokkari.rate_limit import HeaderPacedRateLimiter

from metrontagger import __version__
from metrontagger.search import (
    MultipleMatch,
    OnlineMatchResults,
    ProcessingConfig,
    SearchResult,
)
from metrontagger.talker import (
    InfoSource,
    MetadataExtractor,
    Talker,
    TalkerPresenter,
)
from tests.fakes import (
    create_mock_base_issue,
    tzinfo,
)


# Fixtures
@pytest.fixture
def talker(mock_api):
    """Create a Talker instance with mocked API."""
    with patch("metrontagger.metron_client.mokkari.api", return_value=mock_api):
        return Talker("my-token", [MetadataFormat.COMIC_INFO, MetadataFormat.METRON_INFO])


@pytest.fixture
def sample_path():
    """Create a sample Path object."""
    return Path("test_comic.cbz")


def create_mock_metadata():
    """Create a mock Metadata object."""
    md = Mock(spec=Metadata, is_empty=False)
    md.info_source = [InfoSources("Metron", 123)]
    md.notes = Mock()
    md.notes.comic_rack = "Tagged with MetronTagger [issue_id:123]"
    md.series = Mock()
    md.series.name = "Test Series"
    md.issue = "1"
    return md


# MetadataExtractor tests
@pytest.mark.parametrize(
    ("sources", "expected"),
    [
        ([InfoSources("Metron", 123)], (InfoSource.METRON, 123)),
        ([InfoSources("Comic Vine", 456)], (InfoSource.COMIC_VINE, 456)),
        ([InfoSources("Other", 1), InfoSources("Metron", 123)], (InfoSource.METRON, 123)),
        ([InfoSources("Other", 1)], None),
    ],
    ids=["metron", "comic_vine", "skips_unknown_source", "only_unknown_source"],
)
def test_metadata_extractor_get_id_from_metron_info(sources, expected):
    """The ID comes from the first source that can be searched online."""
    md = create_mock_metadata()
    md.info_source = sources
    assert MetadataExtractor.get_id_from_metron_info(md) == expected


def test_metadata_extractor_get_id_from_metron_info_no_sources():
    """Test ID extraction when no valid sources exist."""
    md = Mock(spec=Metadata)
    md.info_source = []
    result = MetadataExtractor.get_id_from_metron_info(md)
    assert result is None


def test_metadata_extractor_get_id_from_metron_info_none_sources():
    """Test ID extraction when info_source is None."""
    md = Mock(spec=Metadata)
    md.info_source = None
    result = MetadataExtractor.get_id_from_metron_info(md)
    assert result is None


def test_metadata_extractor_get_id_from_comic_info_success():
    """Test successful ID extraction from ComicInfo."""
    md = create_mock_metadata()

    with patch("metrontagger.talker.get_issue_id_from_note") as mock_get_id:
        mock_get_id.return_value = {"source": "Metron", "id": "123"}
        result = MetadataExtractor.get_id_from_comic_info(md)
        assert result == (InfoSource.METRON, 123)


def test_metadata_extractor_get_id_from_comic_info_no_notes():
    """Test ID extraction when no notes exist."""
    md = Mock(spec=Metadata)
    md.notes = None
    result = MetadataExtractor.get_id_from_comic_info(md)
    assert result is None


def test_metadata_extractor_get_id_from_comic_info_invalid_id():
    """Test ID extraction with invalid ID."""
    md = create_mock_metadata()

    with patch("metrontagger.talker.get_issue_id_from_note") as mock_get_id:
        mock_get_id.return_value = {"source": "Metron", "id": "invalid"}
        result = MetadataExtractor.get_id_from_comic_info(md)
        assert result is None


# Talker class tests
def test_talker_initialization():
    """Test Talker initialization."""
    with patch("metrontagger.metron_client.mokkari.api") as mock_api_func:
        talker = Talker("my-token", [MetadataFormat.METRON_INFO])
        assert talker.formats == (MetadataFormat.METRON_INFO,)
        assert isinstance(talker.match_results, OnlineMatchResults)
        mock_api_func.assert_called_once_with(
            user_agent=f"Metron-Tagger/{__version__}",
            api_token="my-token",  # noqa: S106
            rate_limiter=ANY,
        )
        assert isinstance(
            mock_api_func.call_args.kwargs["rate_limiter"], HeaderPacedRateLimiter
        )


def test_talker_close_closes_api_session(talker, mock_api):
    """Test close() releases the API session's pooled connections."""
    talker.close()
    mock_api.close.assert_called_once_with()


def test_talker_context_manager_closes_api_session(talker, mock_api):
    """Test using Talker as a context manager closes the API session on exit."""
    with talker as t:
        assert t is talker
        mock_api.close.assert_not_called()
    mock_api.close.assert_called_once_with()


def test_talker_context_manager_closes_api_session_on_error(talker, mock_api):
    """Test the API session is closed even when the body raises."""
    with pytest.raises(RuntimeError), talker:
        raise RuntimeError
    mock_api.close.assert_called_once_with()


def test_talker_create_choice_list():
    """Test creating choice list from matches."""
    matches = [create_mock_base_issue()]
    choices = Talker._create_choice_list(matches)
    assert len(choices) == 2  # 1 match + 1 skip option
    assert choices[-1].title == "Skip"


def test_talker_handle_existing_id_metron():
    """Test handling existing Metron ID."""
    talker = Talker("my-token", [MetadataFormat.COMIC_INFO, MetadataFormat.METRON_INFO])
    result = talker._handle_existing_id(InfoSource.METRON, 123)
    assert result == 123


def test_talker_handle_existing_id_comic_vine(talker):
    """Test handling existing Comic Vine ID."""
    talker.api.issues_list.return_value = [create_mock_base_issue()]
    result = talker._handle_existing_id(InfoSource.COMIC_VINE, 456)
    assert result == 123  # Should return the Metron ID


def test_talker_handle_existing_id_unknown():
    """Test handling unknown source ID."""
    talker = Talker("my-token", [MetadataFormat.COMIC_INFO, MetadataFormat.METRON_INFO])
    result = talker._handle_existing_id(InfoSource.UNKNOWN, 123)
    assert result is None


@patch("metrontagger.comics.Comic")
def test_talker_get_existing_metadata_id_success(mock_comic_class, talker):
    """Test successful extraction of existing metadata ID."""
    mock_comic = Mock()
    mock_comic.has_metadata.side_effect = [True, False]  # Has MetronInfo, not ComicInfo
    mock_md = create_mock_metadata()
    mock_md.modified = datetime(2023, 6, 15, tzinfo=tzinfo)
    mock_comic.read_metadata.return_value = mock_md
    mock_comic_class.return_value = mock_comic

    with patch.object(
        talker.metadata_extractor,
        "get_id_from_metron_info",
        return_value=(InfoSource.METRON, 123),
    ):
        result = talker._get_existing_metadata_id(mock_comic)
        assert result == (InfoSource.METRON, 123, datetime(2023, 6, 15, tzinfo=tzinfo))


@patch("metrontagger.comics.Comic")
def test_talker_get_existing_metadata_id_comic_vine_no_modified(mock_comic_class, talker):
    """Test that Comic Vine source returns None for modified."""
    mock_comic = Mock()
    mock_comic.has_metadata.side_effect = [True, False]
    mock_md = create_mock_metadata()
    mock_md.modified = datetime(2023, 6, 15, tzinfo=tzinfo)
    mock_comic.read_metadata.return_value = mock_md
    mock_comic_class.return_value = mock_comic

    with patch.object(
        talker.metadata_extractor,
        "get_id_from_metron_info",
        return_value=(InfoSource.COMIC_VINE, 456),
    ):
        result = talker._get_existing_metadata_id(mock_comic)
        assert result == (InfoSource.COMIC_VINE, 456, None)


@patch("metrontagger.comics.Comic")
def test_talker_get_existing_metadata_id_no_metadata(mock_comic_class, talker):
    """Test extraction when no metadata exists."""
    mock_comic = Mock()
    mock_comic.has_metadata.return_value = False
    mock_comic_class.return_value = mock_comic

    result = talker._get_existing_metadata_id(mock_comic)
    assert result is None


@patch("metrontagger.comics.Comic")
def test_talker_write_metadata_formats_success(mock_comic_class, talker):
    """Test successful metadata writing."""
    mock_comic = Mock()
    mock_comic.write_metadata.return_value = True
    mock_comic_class.return_value = mock_comic

    metadata = Metadata()
    result = talker._write_metadata_formats(mock_comic, metadata)

    assert "'ComicInfo.xml'" in result
    assert "'MetronInfo.xml'" in result
    assert len(result) == 2


@patch("metrontagger.comics.Comic")
def test_talker_write_issue_md_success(mock_comic_class, talker, sample_path):
    """Test successful issue metadata writing."""
    mock_comic = Mock()
    mock_comic.get_number_of_pages.return_value = 20
    mock_comic.write_metadata.return_value = True
    mock_comic_class.return_value = mock_comic

    with patch("metrontagger.talker.questionary.print") as mock_print:
        talker._write_issue_md(sample_path, 123)
        talker.api.issue.assert_called_once_with(123, if_modified_since=None)
        mock_print.assert_called()
        # Check that success message was printed
        success_calls = [
            call
            for call in mock_print.call_args_list
            if len(call[0]) > 0 and "Writing" in str(call[0][0])
        ]
        assert success_calls


def test_talker_write_issue_md_api_error(talker, sample_path):
    """Test issue metadata writing with API error."""
    talker.api.issue.side_effect = ApiError("API Error")

    with patch("metrontagger.talker.questionary.print") as mock_print:
        talker._write_issue_md(sample_path, 123)
        error_calls = [
            call
            for call in mock_print.call_args_list
            if len(call[0]) > 0 and "Failed to retrieve data" in str(call[0][0])
        ]
        assert error_calls


@patch("metrontagger.comics.Comic")
def test_talker_write_issue_md_with_if_modified_since(mock_comic_class, talker, sample_path):
    """Test issue metadata writing passes if_modified_since to API."""
    mock_comic = Mock()
    mock_comic.get_number_of_pages.return_value = 20
    mock_comic.write_metadata.return_value = True
    mock_comic_class.return_value = mock_comic

    modified_dt = datetime(2023, 6, 15, tzinfo=tzinfo)

    with patch("metrontagger.talker.questionary.print"):
        talker._write_issue_md(sample_path, 123, modified=modified_dt)
        talker.api.issue.assert_called_once_with(123, if_modified_since=modified_dt)


def test_talker_write_issue_md_not_modified(talker, sample_path):
    """Test issue metadata writing when API returns 304 Not Modified."""
    talker.api.issue.return_value = None
    modified_dt = datetime(2023, 6, 15, tzinfo=tzinfo)

    with patch("metrontagger.talker.questionary.print") as mock_print:
        talker._write_issue_md(sample_path, 123, modified=modified_dt)
        # Should print info message about not modified
        info_calls = [
            call
            for call in mock_print.call_args_list
            if len(call[0]) > 0 and "not been modified" in str(call[0][0])
        ]
        assert info_calls


def test_talker_write_issue_md_not_modified_no_message_without_modified(talker, sample_path):
    """Test that no info message is printed when modified is None and API returns None."""
    talker.api.issue.return_value = None

    with patch("metrontagger.talker.questionary.print") as mock_print:
        talker._write_issue_md(sample_path, 123)
        # Should NOT print the "not been modified" info message
        info_calls = [
            call
            for call in mock_print.call_args_list
            if len(call[0]) > 0 and "not been modified" in str(call[0][0])
        ]
        assert not info_calls


@patch("metrontagger.comics.Comic")
def test_talker_should_skip_existing_metadata_true(mock_comic_class, talker):
    """Test skipping file with existing metadata."""
    mock_comic = Mock()
    mock_comic.has_metadata.return_value = True
    mock_comic_class.return_value = mock_comic

    result = talker._should_skip_existing_metadata(
        mock_comic, ProcessingConfig(ignore_existing=True)
    )
    assert result is True


@patch("metrontagger.comics.Comic")
def test_talker_should_skip_existing_metadata_false(mock_comic_class, talker):
    """Test not skipping file without ignore flag."""
    mock_comic = Mock()
    mock_comic.has_metadata.return_value = True
    mock_comic_class.return_value = mock_comic

    result = talker._should_skip_existing_metadata(
        mock_comic, ProcessingConfig(ignore_existing=False)
    )
    assert result is False


@patch("metrontagger.talker.questionary.print")
@patch("metrontagger.ui.create_print_title")
def test_post_process_matches_displays_skipped(mock_create_title, mock_print, talker):
    """Test that _post_process_matches displays skipped matches."""
    # Add some skipped matches
    talker.match_results.add_skipped_match(Path("skipped1.cbz"))
    talker.match_results.add_skipped_match(Path("skipped2.cbz"))

    mock_create_title.return_value = "Skipped Multiple Matches:"

    talker._post_process_matches()

    # Verify that the title for skipped matches was created
    title_calls = [
        call
        for call in mock_create_title.call_args_list
        if "Skipped Multiple Matches:" in str(call)
    ]
    assert len(title_calls) > 0

    # Verify that skipped files were printed
    print_calls = [str(call) for call in mock_print.call_args_list]
    assert any("skipped1.cbz" in call for call in print_calls)
    assert any("skipped2.cbz" in call for call in print_calls)


@patch("metrontagger.talker.questionary.print")
@patch("metrontagger.ui.create_print_title")
def test_post_process_matches_no_skipped(mock_create_title, talker):
    """Test that _post_process_matches doesn't display skipped section when empty."""
    # Don't add any skipped matches
    talker._post_process_matches()

    # Verify that skipped matches title was not created
    title_calls = [
        call
        for call in mock_create_title.call_args_list
        if "Skipped Multiple Matches:" in str(call)
    ]
    assert len(title_calls) == 0


@patch("metrontagger.ui.create_print_title")
@patch("metrontagger.talker.questionary.print")
@patch("metrontagger.comics.Comic")
def test_identify_comics_with_skip_multiple_enabled(
    mock_comic_class,
    mock_print,  # noqa: ARG001
    mock_create_title,  # noqa: ARG001
    talker,
):
    """Test identify_comics with skip_multiple flag enabled."""
    mock_comic = Mock()
    mock_comic.is_writable.return_value = True
    mock_comic.seems_to_be_a_comic_archive.return_value = True
    mock_comic.has_metadata.return_value = False
    mock_comic_class.return_value = mock_comic

    config = ProcessingConfig(
        ignore_existing=False, accept_only=False, skip_multiple=True, series_id=None
    )

    file_list = [Path("test1.cbz"), Path("test2.cbz")]

    with (
        patch.object(
            talker,
            "_process_file",
            return_value=SearchResult(issue_id=None, has_multiple_matches=False),
        ) as mock_process,
        patch.object(talker, "_post_process_matches"),
    ):
        talker.identify_comics(file_list, config)

        # Verify _process_file was called with correct ProcessingConfig
        assert mock_process.call_count == 2
        for call in mock_process.call_args_list:
            config = call[0][1]  # ProcessingConfig is the second argument
            assert isinstance(config, ProcessingConfig)
            assert config.accept_only is False
            assert config.skip_multiple is True


@patch("metrontagger.ui.create_print_title")
@patch("metrontagger.talker.questionary.print")
@patch("metrontagger.comics.Comic")
def test_identify_comics_with_skip_multiple_disabled(
    mock_comic_class,
    mock_print,  # noqa: ARG001
    mock_create_title,  # noqa: ARG001
    talker,
):
    """Test identify_comics with skip_multiple flag disabled."""
    mock_comic = Mock()
    mock_comic.is_writable.return_value = True
    mock_comic.seems_to_be_a_comic_archive.return_value = True
    mock_comic.has_metadata.return_value = False
    mock_comic_class.return_value = mock_comic

    config = ProcessingConfig(
        ignore_existing=False, accept_only=False, skip_multiple=False, series_id=None
    )

    file_list = [Path("test.cbz")]

    with (
        patch.object(
            talker,
            "_process_file",
            return_value=SearchResult(issue_id=None, has_multiple_matches=True),
        ) as mock_process,
        patch.object(talker, "_post_process_matches"),
    ):
        talker.identify_comics(file_list, config)

        # Verify _process_file was called with correct ProcessingConfig
        mock_process.assert_called_once()
        call_args = mock_process.call_args
        config = call_args[0][1]  # ProcessingConfig is the second argument
        assert isinstance(config, ProcessingConfig)
        assert config.accept_only is False
        assert config.skip_multiple is False


@patch("metrontagger.ui.create_print_title")
@patch("metrontagger.talker.questionary.print")
@patch("metrontagger.comics.Comic")
def test_identify_comics_with_ignore_modified_enabled(
    mock_comic_class,
    mock_print,  # noqa: ARG001
    mock_create_title,  # noqa: ARG001
    talker,
):
    """Test identify_comics passes ignore_modified through to each file."""
    mock_comic = Mock()
    mock_comic.is_writable.return_value = True
    mock_comic.seems_to_be_a_comic_archive.return_value = True
    mock_comic.has_metadata.return_value = False
    mock_comic_class.return_value = mock_comic

    config = ProcessingConfig(
        ignore_existing=False,
        accept_only=False,
        skip_multiple=False,
        ignore_modified=True,
        series_id=None,
    )

    file_list = [Path("test.cbz")]

    with (
        patch.object(
            talker,
            "_process_file",
            return_value=SearchResult(issue_id=None, has_multiple_matches=True),
        ) as mock_process,
        patch.object(talker, "_post_process_matches"),
    ):
        talker.identify_comics(file_list, config)

        mock_process.assert_called_once()
        call_args = mock_process.call_args
        config = call_args[0][1]  # ProcessingConfig is the second argument
        assert isinstance(config, ProcessingConfig)
        assert config.ignore_modified is True


@patch("metrontagger.talker.questionary.print")
def test_talker_process_file_ignore_modified_drops_date(mock_print, talker):  # noqa: ARG001
    """Test that _process_file drops the modified date when ignore_modified is set."""
    mock_comic = Mock()
    mock_comic.is_writable.return_value = True
    mock_comic.seems_to_be_a_comic_archive.return_value = True

    modified = datetime(2023, 6, 15, tzinfo=tzinfo)

    with patch.object(
        talker,
        "_get_existing_metadata_id",
        return_value=(InfoSource.METRON, 123, modified),
    ):
        config = ProcessingConfig(ignore_modified=True)
        result = talker._process_file(Path("test.cbz"), config, mock_comic)

    assert result.issue_id == 123
    assert result.modified is None


@patch("metrontagger.talker.questionary.print")
def test_talker_process_file_keeps_modified_by_default(mock_print, talker):  # noqa: ARG001
    """Test that _process_file keeps the modified date when ignore_modified is unset."""
    mock_comic = Mock()
    mock_comic.is_writable.return_value = True
    mock_comic.seems_to_be_a_comic_archive.return_value = True

    modified = datetime(2023, 6, 15, tzinfo=tzinfo)

    with patch.object(
        talker,
        "_get_existing_metadata_id",
        return_value=(InfoSource.METRON, 123, modified),
    ):
        config = ProcessingConfig()
        result = talker._process_file(Path("test.cbz"), config, mock_comic)

    assert result.issue_id == 123
    assert result.modified == modified


@patch("metrontagger.ui.create_print_title")
@patch("metrontagger.talker.questionary.print")
@patch("metrontagger.comics.Comic")
def test_talker_identify_comics_success(mock_comic_class, _, mock_create_title, talker):  # noqa: PT019
    """Test successful comic identification."""
    mock_comic = Mock()
    mock_comic.is_writable.return_value = True
    mock_comic.seems_to_be_a_comic_archive.return_value = True
    mock_comic.has_metadata.return_value = False
    mock_comic.get_number_of_pages.return_value = 20
    mock_comic.write_metadata.return_value = True
    mock_comic_class.return_value = mock_comic

    config = ProcessingConfig(ignore_existing=False, accept_only=False, series_id=None)

    file_list = [Path("test.cbz")]

    with (
        patch.object(
            talker,
            "_process_file",
            return_value=SearchResult(issue_id=123, has_multiple_matches=False),
        ),
        patch.object(talker, "_write_issue_md"),
        patch.object(talker, "_post_process_matches"),
    ):
        talker.identify_comics(file_list, config)
        mock_create_title.assert_called()


def test_talker_retrieve_single_issue(talker, sample_path):
    """Test retrieving single issue."""
    with patch.object(talker, "_write_issue_md") as mock_write:
        talker.retrieve_single_issue(123, sample_path)
        mock_write.assert_called_once_with(sample_path, 123)


def test_talker_retrieve_single_issue_prints_rate_limit_status(talker, sample_path):
    """Test that retrieving a single issue also reports the rate limit status."""
    with (
        patch.object(talker, "_write_issue_md"),
        patch.object(talker, "_print_rate_limit_status") as mock_print_rate_limit,
    ):
        talker.retrieve_single_issue(123, sample_path)
        mock_print_rate_limit.assert_called_once()


def test_talker_identify_comics_prints_rate_limit_status(talker):
    """Test that identify_comics reports the rate limit status after processing."""
    config = ProcessingConfig(series_id=None)

    with (
        patch.object(talker, "_post_process_matches"),
        patch.object(talker, "_print_rate_limit_status") as mock_print_rate_limit,
    ):
        talker.identify_comics([], config)
        mock_print_rate_limit.assert_called_once()


def test_talker_print_rate_limit_status(talker):
    """Test that Talker._print_rate_limit_status reads the sustained window from the API."""
    reset = datetime(2026, 7, 21, tzinfo=UTC)
    talker.api.rate_limit_status.sustained.remaining = 4823
    talker.api.rate_limit_status.sustained.limit = 5000
    talker.api.rate_limit_status.sustained.reset = reset

    with patch.object(talker.ui, "print_rate_limit_status") as mock_print:
        talker._print_rate_limit_status()
        mock_print.assert_called_once_with(4823, 5000, reset)


def test_talker_presenter_print_rate_limit_status():
    """Test that the rate limit message is printed when limit data is known."""
    reset = datetime(2026, 7, 21, tzinfo=UTC)
    with patch("metrontagger.talker.questionary.print") as mock_print:
        TalkerPresenter.print_rate_limit_status(4823, 5000, reset)
        mock_print.assert_called_once()
        assert "4,823/5,000 daily requests remaining" in mock_print.call_args[0][0]


def test_talker_presenter_print_rate_limit_status_without_reset():
    """Test that the message omits the reset time when it isn't known."""
    with patch("metrontagger.talker.questionary.print") as mock_print:
        TalkerPresenter.print_rate_limit_status(4823, 5000, None)
        mock_print.assert_called_once()
        msg = mock_print.call_args[0][0]
        assert "4,823/5,000 daily requests remaining" in msg
        assert "resets" not in msg


@pytest.mark.parametrize(
    ("remaining", "limit"),
    [
        (None, 5000),
        (4823, None),
        (None, None),
    ],
)
def test_talker_presenter_print_rate_limit_status_unknown(remaining, limit):
    """Test that nothing is printed when the sustained limit isn't known yet."""
    with patch("metrontagger.talker.questionary.print") as mock_print:
        TalkerPresenter.print_rate_limit_status(remaining, limit, None)
        mock_print.assert_not_called()


def test_talker_process_file_not_writable(talker):
    """Test processing file that's not writable."""
    mock_comic = Mock()
    mock_comic.is_writable.return_value = False
    mock_comic.seems_to_be_a_comic_archive.return_value = False

    config = ProcessingConfig()
    search_result = talker._process_file(Path("readonly.cbz"), config, mock_comic)
    assert search_result.issue_id is None
    assert search_result.has_multiple_matches is False


def test_info_source_enum():
    """Test InfoSource enum values."""
    assert InfoSource.METRON.name == "METRON"
    assert InfoSource.COMIC_VINE.name == "COMIC_VINE"
    assert InfoSource.UNKNOWN.name == "UNKNOWN"


def make_writable_comic():
    comic = Mock()
    comic.is_writable.return_value = True
    comic.seems_to_be_a_comic_archive.return_value = True
    return comic


def test_select_choice_keeps_given_order(talker):
    """The prompt shows matches in the order given (closest cover first)."""
    later = create_mock_base_issue(1)
    later.cover_date = datetime(2026, 5, 1, tzinfo=tzinfo).date()
    earlier = create_mock_base_issue(2)
    earlier.cover_date = datetime(2025, 1, 1, tzinfo=tzinfo).date()
    with (
        patch.object(talker.ui, "print_multiple_match_prompt"),
        patch("metrontagger.talker.questionary.select") as select,
    ):
        talker._select_choice_from_matches(sample_path, [later, earlier])

    values = [choice.value for choice in select.call_args.kwargs["choices"]]
    assert values == [1, 2, ""]


@pytest.mark.parametrize(
    ("formats", "existing", "expected"),
    [
        ([MetadataFormat.METRON_INFO], {MetadataFormat.COMIC_INFO}, False),
        ([MetadataFormat.METRON_INFO], {MetadataFormat.METRON_INFO}, True),
        ([MetadataFormat.COMIC_INFO], {MetadataFormat.METRON_INFO}, False),
        (
            [MetadataFormat.COMIC_INFO, MetadataFormat.METRON_INFO],
            {MetadataFormat.COMIC_INFO},
            True,
        ),
        ([MetadataFormat.COMIC_INFO, MetadataFormat.METRON_INFO], set(), False),
    ],
    ids=[
        "mi_writer_ci_only",
        "mi_writer_has_mi",
        "ci_writer_mi_only",
        "both_has_ci",
        "untagged",
    ],
)
def test_should_skip_existing_metadata_checks_only_written_formats(
    formats, existing, expected
):
    """--ignore-existing skips a comic only if it has a format this Talker writes."""
    with patch("metrontagger.metron_client.mokkari.api"):
        talker = Talker("my-token", formats)
    comic = Mock()
    comic.has_metadata.side_effect = lambda fmt: fmt in existing

    result = talker._should_skip_existing_metadata(
        comic, ProcessingConfig(ignore_existing=True)
    )

    assert result is expected


def test_metadata_extractor_invalid_id_without_series():
    """An invalid ID on metadata with no series is logged without crashing."""
    md = create_mock_metadata()
    md.series = None

    with patch("metrontagger.talker.get_issue_id_from_note") as mock_get_id:
        mock_get_id.return_value = {"source": "Metron", "id": "invalid"}
        assert MetadataExtractor.get_id_from_comic_info(md) is None


@pytest.mark.parametrize(
    ("series_format", "expected_collection"),
    [
        ("Trade Paperback", True),
        ("Hardcover", True),
        ("Hard Cover", True),
        ("Single Issue", False),
        (None, False),
    ],
)
@patch("metrontagger.comics.Comic")
def test_write_issue_md_collection_flag(
    mock_comic_class, talker, sample_path, series_format, expected_collection
):
    """A series with no format is written as a non-collection, not a crash."""
    mock_comic_class.return_value.get_number_of_pages.return_value = 20
    mock_comic_class.return_value.write_metadata.return_value = True
    md = Metadata()
    md.series = Series("Aquaman", format=series_format)

    with (
        patch.object(talker.metadata_mapper, "map_response_to_metadata", return_value=md),
        patch.object(talker.ui, "print_metadata_write_success") as mock_success,
    ):
        talker._write_issue_md(sample_path, 123)

    assert mock_success.call_args.kwargs["is_collection"] is expected_collection


def test_post_process_matches_skips_prompts_after_stop(talker):
    """Once processing has stopped, multiple matches aren't offered for a choice."""
    talker.match_results.add_multiple_match(
        MultipleMatch(Path("a.cbz"), [create_mock_base_issue()])
    )
    talker.client.stop_processing = True

    with (
        patch.object(talker, "_select_choice_from_matches") as mock_select,
        patch.object(talker.ui, "print_match_results"),
        patch.object(talker.ui, "print_info") as mock_info,
    ):
        talker._post_process_matches()

    mock_select.assert_not_called()
    mock_info.assert_called_once_with("Skipping the remaining multiple matches.")


def test_post_process_matches_stops_after_a_choice_hits_a_fatal_error(talker):
    """A fatal error while writing one choice stops the prompts for the rest."""
    for name in ("a.cbz", "b.cbz"):
        talker.match_results.add_multiple_match(
            MultipleMatch(Path(name), [create_mock_base_issue()])
        )

    def fail_fatally(*_args):
        talker.client.stop_processing = True

    with (
        patch.object(talker, "_select_choice_from_matches", return_value=123) as mock_select,
        patch.object(talker, "_write_issue_md", side_effect=fail_fatally),
        patch.object(talker.ui, "print_match_results"),
        patch.object(talker.ui, "print_info"),
    ):
        talker._post_process_matches()

    assert mock_select.call_count == 1


def test_write_issue_md_failed_call_is_not_reported_as_not_modified(talker, sample_path):
    """An API error isn't also reported as the comic being up to date."""
    talker.api.issue.side_effect = ApiError("Server error")

    with (
        patch.object(talker.ui, "print_info") as mock_info,
        patch.object(talker.ui, "print_error"),
    ):
        talker._write_issue_md(sample_path, 123, modified=datetime(2024, 1, 1, tzinfo=UTC))

    assert not any("not been modified" in str(c.args[0]) for c in mock_info.call_args_list)


def test_identify_comics_opens_each_file_once(talker, sample_path):
    """The comic opened by identify_comics is reused for the search and the write."""
    comic = make_writable_comic()
    comic.has_metadata.return_value = False

    with (
        patch("metrontagger.talker.open_comic", return_value=comic) as mock_open,
        patch.object(
            talker,
            "_process_file",
            return_value=SearchResult(issue_id=123, has_multiple_matches=False),
        ) as mock_process,
        patch.object(talker, "_write_issue_md") as mock_write,
        patch.object(talker, "_post_process_matches"),
        patch.object(talker, "_print_rate_limit_status"),
    ):
        talker.identify_comics([sample_path], ProcessingConfig())

    mock_open.assert_called_once_with(sample_path)
    assert mock_process.call_args.args[2] is comic
    mock_write.assert_called_once_with(sample_path, 123, None, comic)


def test_write_issue_md_uses_given_comic(talker, sample_path):
    """An already-open comic is written to without opening the file again."""
    comic = Mock()
    comic.get_number_of_pages.return_value = 20
    comic.write_metadata.return_value = True

    with (
        patch.object(talker.client, "call", return_value=Mock()),
        patch.object(
            talker.metadata_mapper, "map_response_to_metadata", return_value=Metadata()
        ),
        patch.object(talker.ui, "print_metadata_write_success"),
        patch("metrontagger.talker.open_comic") as mock_open,
    ):
        talker._write_issue_md(sample_path, 123, comic=comic)

    mock_open.assert_not_called()
    comic.write_metadata.assert_called()


def test_process_file_searches_without_existing_id(talker, sample_path):
    """A comic without an ID in its metadata is searched for."""
    comic, config = make_writable_comic(), ProcessingConfig()
    with (
        patch.object(talker, "_get_existing_metadata_id", return_value=None),
        patch.object(talker.searcher, "search") as search,
    ):
        result = talker._process_file(sample_path, config, comic)

    assert result is search.return_value
    search.assert_called_once_with(sample_path, comic, config)


def test_talker_shares_state_with_searcher(talker):
    """The searcher's matches and stop flag are the ones the Talker acts on."""
    assert talker.searcher.match_results is talker.match_results
    assert talker.searcher.client is talker.client
