"""Faults consume one interaction, just like successful responses."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

import llmtape

URL = "https://example.test/chat"


def _offline(request: httpx.Request) -> httpx.Response:
    pytest.fail(f"unexpected live call: {request.url}")


def _record(path: Path, status: int) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers={"retry-after": "2"}, json={"error": "busy"})

    with (
        llmtape.use(path, mode="record", raise_for_status=True),
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
    ):
        assert client.get(URL).status_code == status


@pytest.mark.parametrize("status", [302, 429, 500])
def test_status_check_is_replay_only_and_opt_in(tmp_path: Path, status: int) -> None:
    path = tmp_path / "status.json"
    _record(path, status)
    with (
        llmtape.use(path, mode="replay"),
        httpx.Client(transport=httpx.MockTransport(_offline)) as client,
    ):
        assert client.get(URL).status_code == status

    with (
        llmtape.use(path, mode="replay", raise_for_status=True),
        httpx.Client(transport=httpx.MockTransport(_offline)) as client,
        pytest.raises(httpx.HTTPStatusError) as error,
    ):
        client.get(URL)
    assert error.value.request.url == URL
    response = error.value.response
    assert response.status_code == status
    assert response.headers["retry-after"] == "2"
    assert response.json() == {"error": "busy"}


@pytest.mark.parametrize("backend", ["httpx", "httpx2"])
def test_retry_after_timeout_and_rate_limit(tmp_path: Path, backend: str) -> None:
    http = pytest.importorskip(backend)
    path = tmp_path / "retry.json"
    _record(path, 429)
    data = json.loads(path.read_text())
    limited = data["interactions"][0]
    timeout = dict(limited, response={"error": "timeout"})
    success = dict(
        limited, response={"status": 200, "headers": {}, "body_type": "text", "body": "ok"}
    )
    data["interactions"] = [timeout, limited, success]
    path.write_text(json.dumps(data))
    original = path.read_bytes()

    with (
        llmtape.use(path, mode="replay"),
        http.Client(transport=http.MockTransport(_offline)) as client,
        pytest.raises(http.ReadTimeout) as error,
    ):
        client.get(URL)
    assert str(error.value.request.url) == URL

    async def retry() -> None:
        async with http.AsyncClient(transport=http.MockTransport(_offline)) as client:
            with pytest.raises(http.ReadTimeout):
                await client.get(URL)
            with pytest.raises(http.HTTPStatusError) as limited_error:
                await client.get(URL)
            assert limited_error.value.response.status_code == 429
            assert (await client.get(URL)).text == "ok"

    with llmtape.use(path, mode="replay", raise_for_status=True) as tape:
        asyncio.run(retry())
        assert tape.cursor == tape.calls_made == 3
    assert path.read_bytes() == original


def test_timeout_round_trip_and_invalid_faults(tmp_path: Path) -> None:
    path = tmp_path / "fault.json"
    _record(path, 500)
    data = json.loads(path.read_text())
    entry = data["interactions"][0]
    entry["response"] = {"error": "timeout"}
    path.write_text(json.dumps(data))
    assert llmtape.Cassette.load(path).to_dict() == data
    for fault in ({"error": "unknown"}, {"error": "timeout", "status": 200}):
        entry["response"] = fault
        path.write_text(json.dumps(data))
        with pytest.raises(llmtape.CassetteError, match="transport fault"):
            llmtape.Cassette.load(path)
