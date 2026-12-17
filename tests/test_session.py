from __future__ import annotations

import asyncio
import gzip
import json
import warnings
from pathlib import Path

import httpx
import pytest

import llmtape
from llmtape import (
    CassetteError,
    CassetteExhaustedError,
    CassetteExpiredWarning,
    CassetteMismatchError,
    CassetteNotFoundError,
)


def _json_downstream(body: dict[str, object]) -> httpx.MockTransport:
    return httpx.MockTransport(lambda req: httpx.Response(200, json=body))


def _offline_downstream(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"Network was called during replay: {request.method} {request.url}")


def test_record_then_replay_offline(tmp_path: Path) -> None:
    path = tmp_path / "chat.json"
    live_payload = {"id": "chatcmpl-abc", "created": 1_760_000_111, "answer": "yes"}

    with llmtape.use(path, transport=_json_downstream(live_payload)) as tape:
        with httpx.Client() as client:
            live_resp = client.post("https://api.example.com/chat", json={"q": "ping"})
        # Caller gets the real, un-normalized response on the live call.
        assert live_resp.json() == live_payload
        assert tape.calls_made == 1
        assert tape.dirty is True

    saved = json.loads(path.read_text(encoding="utf-8"))
    stored_body = saved["interactions"][0]["response"]["body"]
    assert stored_body["id"] == "<normalized-id>"
    assert stored_body["created"] == 1_700_000_000
    assert "authorization" not in saved["interactions"][0]["request"]["headers"]

    with llmtape.use(path, mode="replay", transport=httpx.MockTransport(_offline_downstream)):
        with httpx.Client() as client:
            replay_resp = client.post("https://api.example.com/chat", json={"q": "ping"})
        assert replay_resp.json()["answer"] == "yes"
        assert replay_resp.json()["id"] == "<normalized-id>"


def test_async_record_and_replay(tmp_path: Path) -> None:
    path = tmp_path / "async.json"
    async_downstream = httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True}))

    async def run_record() -> dict[str, object]:
        with llmtape.use(path, async_transport=async_downstream):
            async with httpx.AsyncClient() as client:
                resp = await client.post("https://api.example.com/async", json={"x": 1})
                return resp.json()

    async def run_replay() -> dict[str, object]:
        with llmtape.use(path, mode="replay"):
            async with httpx.AsyncClient() as client:
                resp = await client.post("https://api.example.com/async", json={"x": 1})
                return resp.json()

    assert asyncio.run(run_record()) == {"ok": True}
    assert asyncio.run(run_replay()) == {"ok": True}


def test_replay_mode_missing_cassette_raises(tmp_path: Path) -> None:
    with pytest.raises(CassetteNotFoundError), llmtape.use(tmp_path / "nope.json", mode="replay"):
        pass


def test_mismatch_and_exhaustion_raise_helpful_errors(tmp_path: Path) -> None:
    path = tmp_path / "one.json"
    with llmtape.use(path, transport=_json_downstream({"ok": True})):
        httpx.post("https://api.example.com/a", json={"n": 1})

    with (
        llmtape.use(path, mode="replay"),
        pytest.raises(CassetteMismatchError, match="url differs"),
    ):
        httpx.post("https://api.example.com/b", json={"n": 1})

    with llmtape.use(path, mode="replay"), pytest.raises(CassetteExhaustedError, match="exceeded"):
        httpx.post("https://api.example.com/a", json={"n": 1})
        httpx.post("https://api.example.com/a", json={"n": 1})


def test_record_mode_overwrites_and_new_episodes_appends(tmp_path: Path) -> None:
    path = tmp_path / "episodes.json"
    down = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"path": req.url.path})
    )
    with llmtape.use(path, transport=down):
        httpx.post("https://api.example.com/one")
    assert len(llmtape.Cassette.load(path).interactions) == 1

    with llmtape.use(path, mode="new_episodes", transport=down):
        httpx.post("https://api.example.com/one")
        httpx.post("https://api.example.com/two")
    assert len(llmtape.Cassette.load(path).interactions) == 2

    with llmtape.use(path, mode="record", transport=down):
        httpx.post("https://api.example.com/three")
    loaded = llmtape.Cassette.load(path)
    assert len(loaded.interactions) == 1
    assert loaded.interactions[0].request.url.endswith("/three")


def test_gzip_response_does_not_double_decode_on_replay(tmp_path: Path) -> None:
    path = tmp_path / "gzip.json"
    payload = json.dumps({"message": "compressed"}).encode("utf-8")
    compressed = gzip.compress(payload)

    def gz_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json", "content-encoding": "gzip"},
            content=compressed,
        )

    with llmtape.use(path, transport=httpx.MockTransport(gz_handler)):
        resp = httpx.get("https://api.example.com/gz")
        assert resp.json() == {"message": "compressed"}

    with llmtape.use(path, mode="replay"):
        resp = httpx.get("https://api.example.com/gz")
        assert resp.json() == {"message": "compressed"}


class _ForbiddenTransport(httpx.BaseTransport):
    """Raises if a replay ever reaches the network."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"replay must not call the network: {request.url}")

    def close(self) -> None:
        return None


def test_replay_never_touches_the_downstream_transport(tmp_path: Path) -> None:
    path = tmp_path / "offline.json"
    with llmtape.use(path, transport=_json_downstream({"ok": True})):
        httpx.get("https://api.example.com/offline")

    with llmtape.use(path, mode="replay", transport=_ForbiddenTransport()):
        resp = httpx.get("https://api.example.com/offline")
    assert resp.json() == {"ok": True}


def test_downstream_without_close_method_is_tolerated(tmp_path: Path) -> None:
    class _NoCloseTransport:
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"ok": True})

    path = tmp_path / "noclose.json"
    with llmtape.use(path, transport=_NoCloseTransport()):  # type: ignore[arg-type]
        resp = httpx.get("https://api.example.com/noclose")
    assert resp.json() == {"ok": True}


def _rewrite_recorded_at(path: Path, value: str) -> None:
    """Rewrite every interaction timestamp of a cassette (synthetic age)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    for interaction in data["interactions"]:
        interaction["recorded_at"] = value
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _recorded_cassette(tmp_path: Path, name: str = "aged.json") -> Path:
    path = tmp_path / name
    with llmtape.use(path, transport=_json_downstream({"ok": True})):
        httpx.get("https://api.example.com/aged")
    return path


def test_stale_cassette_warns_with_path_and_age(tmp_path: Path) -> None:
    path = _recorded_cassette(tmp_path)
    _rewrite_recorded_at(path, "2026-01-01T00:00:00+00:00")

    with (
        pytest.warns(CassetteExpiredWarning) as record,
        llmtape.use(path, mode="replay", expiry_days=7),
    ):
        pass

    message = str(record[0].message)
    assert "days old" in message
    assert str(path) in message
    assert "7 days" in message


def test_fresh_cassette_does_not_warn(tmp_path: Path) -> None:
    path = _recorded_cassette(tmp_path, "fresh.json")
    with warnings.catch_warnings():
        warnings.simplefilter("error", CassetteExpiredWarning)
        with llmtape.use(path, mode="replay", expiry_days=7):
            pass


def test_unknown_timestamp_is_not_reported_as_stale(tmp_path: Path) -> None:
    path = _recorded_cassette(tmp_path, "unknown.json")
    _rewrite_recorded_at(path, "")
    with warnings.catch_warnings():
        warnings.simplefilter("error", CassetteExpiredWarning)
        with llmtape.use(path, mode="replay", expiry_days=7):
            pass


def test_expiry_check_is_disabled_by_default(tmp_path: Path) -> None:
    path = _recorded_cassette(tmp_path, "default.json")
    _rewrite_recorded_at(path, "2026-01-01T00:00:00+00:00")
    with warnings.catch_warnings():
        warnings.simplefilter("error", CassetteExpiredWarning)
        with llmtape.use(path, mode="replay"):
            pass


def test_global_patch_restored_after_exception_and_nested_rejected(tmp_path: Path) -> None:
    original_sync = httpx.Client.__init__
    with (
        pytest.raises(RuntimeError, match="boom"),
        llmtape.use(tmp_path / "err.json", transport=_json_downstream({})),
    ):
        with (
            pytest.raises(CassetteError, match="Nested"),
            llmtape.use(tmp_path / "inner.json"),
        ):
            pass
        raise RuntimeError("boom")
    assert httpx.Client.__init__ is original_sync
