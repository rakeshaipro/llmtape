from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from llmtape import use
from llmtape.cassette import Cassette, Interaction, RequestData, ResponseData


def _seed(path: Path, *ages: int) -> None:
    now = datetime.now(timezone.utc)
    cassette = Cassette()
    for days in ages:
        cassette.interactions.append(
            Interaction(
                request=RequestData("GET", "https://example.test/", {}, "text", ""),
                response=ResponseData(200, {}, "text", "ok"),
                recorded_at=(now - timedelta(days=days, hours=1)).isoformat(),
            )
        )
    cassette.save(path)


def _seed_recorded_at(path: Path, *moments: datetime) -> None:
    """Save a cassette whose interactions were recorded at the given instants."""
    cassette = Cassette()
    for moment in moments:
        cassette.interactions.append(
            Interaction(
                request=RequestData("GET", "https://example.test/", {}, "text", ""),
                response=ResponseData(200, {}, "text", "ok"),
                recorded_at=moment.isoformat(),
            )
        )
    cassette.save(path)


def test_warn_once_for_oldest_recording(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "old.json"
    _seed(path, 1, 42, 31)
    original = path.read_bytes()
    monkeypatch.setenv("LLMTAPE_EXPIRY_DAYS", "30")
    with pytest.warns(UserWarning, match=r"old\.json.*42 days") as seen, use(path, mode="replay"):
        pass
    assert len(seen) == 1
    assert path.read_bytes() == original


def test_fresh_disabled_and_record_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLMTAPE_EXPIRY_DAYS", raising=False)
    path = tmp_path / "chat.json"
    _seed(path, 2)
    # The suite treats unexpected warnings as errors.
    with use(path, expiry_days=3):
        pass
    with use(path):
        pass
    with use(path, mode="record", expiry_days=1):
        pass


def test_window_is_a_duration_not_whole_days(tmp_path: Path) -> None:
    """30 days and 5 seconds is already past a 30-day limit.

    Truncating the age to whole days would report ``30`` and skip the warning
    until the next day, so this pins the comparison to the full elapsed time.
    """
    path = tmp_path / "edge.json"
    just_past = datetime.now(timezone.utc) - timedelta(days=30, seconds=5)
    _seed_recorded_at(path, just_past)

    with (
        pytest.warns(UserWarning, match=r"edge\.json.*30 days") as seen,
        use(path, expiry_days=30),
    ):
        pass
    assert len(seen) == 1


def test_no_warning_just_inside_the_window(tmp_path: Path) -> None:
    path = tmp_path / "inside.json"
    # A minute of headroom so the test cannot tip over the edge while it runs.
    just_inside = datetime.now(timezone.utc) - (timedelta(days=30) - timedelta(seconds=60))
    _seed_recorded_at(path, just_inside)

    # The suite treats unexpected warnings as errors.
    with use(path, expiry_days=30):
        pass


def test_missing_timestamp_does_not_hide_stale_entry(tmp_path: Path) -> None:
    path = tmp_path / "legacy.json"
    _seed(path, 1, 25)
    cassette = Cassette.load(path)
    cassette.interactions[0].recorded_at = ""
    cassette.interactions[1].recorded_at = cassette.interactions[1].recorded_at.replace(
        "+00:00", "Z"
    )
    cassette.save(path)
    with pytest.warns(UserWarning, match="25 days"), use(path, expiry_days=7):
        pass


def test_pytest_expiry(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed(pytester.path / "tests" / "cassettes" / "chat.json", 10)
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.llmtape("chat")
        def test_chat(llmtape):
            assert len(llmtape.interactions) == 1
        """
    )
    monkeypatch.setenv("LLMTAPE_EXPIRY_DAYS", "5")
    result = pytester.runpytest("--llmtape-mode=replay", "-W", "default::pytest.PytestWarning")
    result.assert_outcomes(passed=1, warnings=1)
    result.stdout.fnmatch_lines(["*PytestWarning*chat.json*10 days*"])
    pytester.runpytest("--llmtape-expiry-days=30").assert_outcomes(passed=1, warnings=0)
