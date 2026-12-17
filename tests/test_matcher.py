from __future__ import annotations

from pathlib import Path

import httpx
import pytest

import llmtape
from llmtape import CassetteMismatchError, Matcher, RequestData
from llmtape.matcher import body_fingerprint

_URL = "https://api.example.com/v1/chat/completions"


def _req(url: str, body: object = None) -> RequestData:
    body_type = "json" if body is not None else "text"
    return RequestData(
        method="POST",
        url=url,
        headers={},
        body_type=body_type,
        body=body if body is not None else "",
    )


def _text_req(url: str, body: str) -> RequestData:
    return RequestData(method="POST", url=url, headers={}, body_type="text", body=body)


def _tool_turn(call_id: str, question: str = "weather?") -> dict[str, object]:
    """A multi-turn request whose tool-call ids are provider generated."""
    return {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": question},
            {
                "role": "assistant",
                "tool_calls": [
                    {"id": call_id, "type": "function", "function": {"name": "lookup"}}
                ],
            },
            {"role": "tool", "tool_call_id": call_id, "content": "sunny"},
        ],
    }


def test_matches_method_and_canonical_url() -> None:
    matcher = Matcher()
    expected = _req("https://api.example.com/v1/chat?b=2&a=1")
    actual = _req("https://API.example.com/v1/chat?a=1&b=2")
    assert matcher.compare(expected, actual) is None


def test_ignores_configured_query_params() -> None:
    matcher = Matcher.create(ignore_query_params=["api-version"])
    expected = _req("https://example.com/chat?api-version=2025-01-01")
    actual = _req("https://example.com/chat?api-version=2026-01-01")
    assert matcher.compare(expected, actual) is None


def test_strict_body_mismatch_gives_reason() -> None:
    matcher = Matcher(fields=("method", "url", "body"))
    expected = _req(_URL, {"messages": ["a"]})
    actual = _req(_URL, {"messages": ["b"]})
    reason = matcher.compare(expected, actual)
    assert reason is not None
    assert "body differs" in reason


def test_body_hash_ignores_provider_generated_tool_call_ids() -> None:
    matcher = Matcher.create(("method", "url", "body_hash"))
    expected = _req(_URL, _tool_turn("call_recorded"))
    actual = _req(_URL, _tool_turn("call_replayed"))
    assert matcher.compare(expected, actual) is None


def test_body_hash_detects_changed_content() -> None:
    matcher = Matcher.create(("method", "url", "body_hash"))
    expected = _req(_URL, _tool_turn("call_same", question="weather?"))
    actual = _req(_URL, _tool_turn("call_same", question="stocks?"))
    reason = matcher.compare(expected, actual)
    assert reason is not None
    assert "body hash differs" in reason


def test_body_hash_can_be_made_strict() -> None:
    matcher = Matcher.create(("method", "url", "body_hash"), ignore_body_fields=())
    expected = _req(_URL, _tool_turn("call_recorded"))
    actual = _req(_URL, _tool_turn("call_replayed"))
    assert matcher.compare(expected, actual) is not None


def test_body_fingerprint_is_key_order_independent() -> None:
    left = _req(_URL, {"model": "m", "messages": [{"role": "user", "content": "hi"}]})
    right = _req(
        _URL,
        {"messages": [{"content": "hi", "role": "user"}], "model": "m"},
    )
    assert body_fingerprint(left) == body_fingerprint(right)


def test_body_fingerprint_does_not_mutate_the_request() -> None:
    body = _tool_turn("call_keep")
    fingerprinted = _req(_URL, body)
    body_fingerprint(fingerprinted)
    assert fingerprinted.body == _tool_turn("call_keep")


def test_body_hash_with_text_bodies() -> None:
    matcher = Matcher.create(("method", "url", "body_hash"))
    assert matcher.compare(_text_req(_URL, "data: [DONE]"), _text_req(_URL, "data: [DONE]")) is None
    assert (
        matcher.compare(_text_req(_URL, "data: [DONE]"), _text_req(_URL, "data: {}")) is not None
    )


def test_invalid_ignore_pattern_fails_at_construction() -> None:
    with pytest.raises(ValueError, match="dot-separated"):
        Matcher(ignore_body_fields=("messages..id",))


def test_body_hash_end_to_end_through_use(tmp_path: Path) -> None:
    path = tmp_path / "tools.json"
    down = httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True}))

    with llmtape.use(path, transport=down):
        httpx.post(_URL, json=_tool_turn("call_recorded"))

    matcher = Matcher.create(("method", "url", "body_hash"))

    # A different provider-generated tool-call id still replays...
    with llmtape.use(path, mode="replay", matcher=matcher):
        assert httpx.post(_URL, json=_tool_turn("call_replayed")).json() == {"ok": True}

    # ...but a genuinely different payload is rejected.
    with (
        llmtape.use(path, mode="replay", matcher=matcher),
        pytest.raises(CassetteMismatchError, match="body hash differs"),
    ):
        httpx.post(_URL, json=_tool_turn("call_replayed", question="stocks?"))
