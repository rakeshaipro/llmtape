from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from _pytest.pytester import Pytester

_PLUGIN_TEST = """
import httpx
import pytest

@pytest.mark.llmtape("chat.json")
def test_chat(llmtape):
    resp = httpx.post("https://api.example.com/chat", json={"q": "hi"})
    assert resp.status_code == 200
    assert resp.json()["echo"] == "hi"
    assert llmtape.calls_made == 1
"""

_CHANGED_TEST = """
import httpx
import pytest

@pytest.mark.llmtape("chat.json")
def test_changed():
    httpx.post("https://api.example.com/chat", json={"q": "changed"})
"""

_TOOL_TURN_TEST = """
import json

import httpx
import pytest

@pytest.mark.llmtape("tools.json")
def test_tool_turn():
    body = json.loads(TOOL_TURN)
    httpx.post("https://api.example.com/chat", json=body)
"""

_CHAT_URL = "https://api.example.com/chat"


def _seed_cassette(pytester: Pytester, name: str = "chat.json") -> Path:
    """Record ``{"q": "hi"}`` → ``{"echo": "hi"}`` into the named cassette."""
    return _seed_cassette_with_body(pytester, name, {"q": "hi"}, response={"echo": "hi"})


def _seed_cassette_with_body(
    pytester: Pytester,
    name: str,
    body: Any,
    url: str = _CHAT_URL,
    response: Any | None = None,
) -> Path:
    """Record one ``POST url`` request with ``body`` into the named cassette."""
    import llmtape

    path = pytester.path / "tests" / "cassettes" / name
    payload = {"ok": True} if response is None else response
    down = httpx.MockTransport(lambda req: httpx.Response(200, json=payload))
    with llmtape.use(path, transport=down):
        httpx.post(url, json=body)
    return path


def _tool_turn(call_id: str) -> dict[str, Any]:
    return {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "weather?"},
            {
                "role": "assistant",
                "tool_calls": [
                    {"id": call_id, "type": "function", "function": {"name": "lookup"}}
                ],
            },
            {"role": "tool", "tool_call_id": call_id, "content": "sunny"},
        ],
    }


_OFFLINE_CONFTEST = """
import httpx

def fake_handle(self, request):
    import json
    return httpx.Response(200, json={"echo": json.loads(request.read())["q"]})

httpx.HTTPTransport.handle_request = fake_handle
"""


def test_marker_records_then_replays_offline(pytester: Pytester) -> None:
    pytester.makepyfile(test_chat=_PLUGIN_TEST, conftest=_OFFLINE_CONFTEST)
    record = pytester.runpytest("--llmtape-record")
    record.assert_outcomes(passed=1)

    cassette = pytester.path / "tests" / "cassettes" / "chat.json"
    assert cassette.is_file()

    replay = pytester.runpytest("--llmtape-mode=replay")
    replay.assert_outcomes(passed=1)


def test_replay_missing_cassette_fails_with_hint(pytester: Pytester) -> None:
    pytester.makepyfile(test_chat=_PLUGIN_TEST, conftest=_OFFLINE_CONFTEST)
    result = pytester.runpytest("--llmtape-mode=replay")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*Cassette not found in replay mode*", "*--llmtape-mode=record*"])


def test_unmarked_test_is_not_intercepted(pytester: Pytester) -> None:
    pytester.makepyfile(
        test_plain="""
        import httpx
        def test_unmarked():
            resp = httpx.post("https://api.example.com/chat")
            assert resp.status_code == 200
        """
    )
    # No marker and no fixture: nothing is patched, no cassette directory is created.
    pytester.makepyfile(
        conftest="""
        import httpx
        _orig = httpx.HTTPTransport.handle_request
        def fake(self, request):
            return httpx.Response(200)
        httpx.HTTPTransport.handle_request = fake
        """
    )
    result = pytester.runpytest()
    result.assert_outcomes(passed=1)
    assert not (pytester.path / "tests" / "cassettes").exists()


def test_auto_named_cassette_and_fixture_without_marker(pytester: Pytester) -> None:
    pytester.makepyfile(
        test_auto="""
        import httpx
        import llmtape

        def test_uses_fixture(llmtape):
            resp = httpx.post("https://api.example.com/auto", json={"n": 1})
            assert resp.status_code == 200
        """
    )
    # Seed the auto-named cassette for this nodeid.
    slug = "test_auto.py_test_uses_fixture"
    cassette = pytester.path / "tests" / "cassettes" / f"{slug}.json"
    _seed_cassette_with_body(
        pytester, f"{slug}.json", {"n": 1}, url="https://api.example.com/auto"
    )
    assert cassette.is_file()

    result = pytester.runpytest("--llmtape-mode=replay")
    result.assert_outcomes(passed=1)


def test_path_traversal_in_marker_is_rejected(pytester: Pytester) -> None:
    pytester.makepyfile(
        test_evil="""
        import pytest
        @pytest.mark.llmtape("../evil.json")
        def test_evil():
            pass
        """
    )
    result = pytester.runpytest()
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*must stay inside*"])
    assert not (pytester.path / "tests" / "evil.json").exists()


def test_match_flag_enables_body_hash_matching(pytester: Pytester) -> None:
    pytester.makepyfile(test_chat=_PLUGIN_TEST, test_changed=_CHANGED_TEST)
    _seed_cassette(pytester, "chat.json")
    flags = ("--llmtape-mode=replay", "--llmtape-match=method,url,body_hash")

    # The recorded payload still replays...
    pytester.runpytest(*flags, "test_chat.py").assert_outcomes(passed=1)

    # ...while a different payload to the same URL is now rejected.
    result = pytester.runpytest(*flags, "test_changed.py")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*body hash differs*"])


def test_match_fields_come_from_the_environment(
    pytester: Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytester.makepyfile(test_changed=_CHANGED_TEST)
    _seed_cassette(pytester, "chat.json")
    monkeypatch.setenv("LLMTAPE_MATCH", "method,url,body_hash")

    result = pytester.runpytest("--llmtape-mode=replay")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*body hash differs*"])


def test_body_hash_tolerates_tool_call_ids_by_default(pytester: Pytester) -> None:
    """Provider-generated tool-call ids differ between recording and replay."""
    source = _TOOL_TURN_TEST.replace("TOOL_TURN", repr(json.dumps(_tool_turn("call_replayed"))))
    pytester.makepyfile(test_tool_turn=source)
    _seed_cassette_with_body(pytester, "tools.json", _tool_turn("call_recorded"))
    flags = ("--llmtape-mode=replay", "--llmtape-match=method,url,body_hash")

    pytester.runpytest(*flags).assert_outcomes(passed=1)

    strict = pytester.runpytest(*flags, "--llmtape-ignore-body-fields=none")
    strict.assert_outcomes(failed=1)
    strict.stdout.fnmatch_lines(["*body hash differs*"])


def test_unknown_match_field_is_a_usage_error(pytester: Pytester) -> None:
    pytester.makepyfile(test_chat=_PLUGIN_TEST, conftest=_OFFLINE_CONFTEST)
    result = pytester.runpytest("--llmtape-match=method,bogus")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*--llmtape-match must be a non-empty subset*bogus*"])
