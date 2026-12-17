"""Sync and async transports (``httpx`` and optional ``httpx2``) backed by a ``Tape``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, overload

import httpx

from llmtape.cassette import ResponseData, TimeoutData
from llmtape.session import Tape

if TYPE_CHECKING:
    import httpx2 as _httpx2
    from httpx2 import Headers as Httpx2Headers
    from httpx2 import Request as Httpx2Request
    from httpx2 import Response as Httpx2Response
else:
    try:
        import httpx2 as _httpx2
    except ImportError:
        _httpx2 = None

HAS_HTTPX2: bool = _httpx2 is not None

# Headers that describe the original wire encoding; the client recomputes them from bytes.
_WIRE_HEADERS = frozenset({"content-encoding", "content-length", "transfer-encoding"})


def _close_quietly(downstream: object) -> None:
    """Close a downstream transport if it supports it (duck-typed, never fatal)."""
    closer = getattr(downstream, "close", None)
    if callable(closer):
        closer()


async def _aclose_quietly(downstream: object) -> None:
    """Close an async downstream transport if it supports it."""
    closer = getattr(downstream, "aclose", None)
    if callable(closer):
        await closer()


@overload
def _rebuild_request(request: httpx.Request, body: bytes) -> httpx.Request: ...


@overload
def _rebuild_request(request: Httpx2Request, body: bytes) -> Httpx2Request: ...


def _rebuild_request(request: Any, body: bytes) -> Any:
    """Return a fresh request (same class) with a re-readable body stream."""
    return type(request)(
        method=request.method,
        url=request.url,
        headers=request.headers,
        content=body,
        extensions=request.extensions,
    )


def _is_wire_header(name: str) -> bool:
    return name.lower() in _WIRE_HEADERS


@overload
def _build_raw_response(
    request: httpx.Request, status: int, headers: httpx.Headers, body: bytes
) -> httpx.Response: ...


@overload
def _build_raw_response(
    request: Httpx2Request, status: int, headers: Httpx2Headers, body: bytes
) -> Httpx2Response: ...


def _build_raw_response(request: Any, status: int, headers: Any, body: bytes) -> Any:
    """Build a live response from already-decoded bytes without double decoding."""
    cleaned = [
        (name, value)
        for name, value in headers.multi_items()
        if not _is_wire_header(name)
    ]
    response_cls = httpx.Response if isinstance(request, httpx.Request) else _httpx2.Response
    return response_cls(status_code=status, headers=cleaned, content=body, request=request)


@overload
def response_from_data(
    data: ResponseData | TimeoutData, request: httpx.Request, *, raise_for_status: bool = False
) -> httpx.Response: ...


@overload
def response_from_data(
    data: ResponseData | TimeoutData, request: Httpx2Request, *, raise_for_status: bool = False
) -> Httpx2Response: ...


def response_from_data(
    data: ResponseData | TimeoutData, request: Any, *, raise_for_status: bool = False
) -> Any:
    """Replay a matched interaction using the calling client's exception types."""
    backend = httpx if isinstance(request, httpx.Request) else _httpx2
    if isinstance(data, TimeoutData):
        raise backend.ReadTimeout("Simulated read timeout", request=request)
    response = backend.Response(
        status_code=data.status,
        headers=data.headers,
        content=data.body_bytes(),
        request=request,
    )
    if raise_for_status:
        response.raise_for_status()
    return response


class TapeTransport(httpx.BaseTransport):
    """Synchronous ``httpx`` transport backed by a ``Tape``."""

    def __init__(self, tape: Tape, downstream: httpx.BaseTransport | None = None) -> None:
        self._tape = tape
        self._downstream = downstream or httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        rebuilt = _rebuild_request(request, body)
        req_data = self._tape.request_from_http(rebuilt)

        replay = self._tape.prepare_next(req_data)
        if replay is not None:
            return response_from_data(
                replay, request, raise_for_status=self._tape.raise_for_status
            )

        live = self._downstream.handle_request(rebuilt)
        raw_body = live.read()
        self._tape.record_exchange(
            request=req_data,
            status=live.status_code,
            headers=dict(live.headers.multi_items()),
            raw_body=raw_body,
            content_type=live.headers.get("content-type", ""),
        )
        return _build_raw_response(rebuilt, live.status_code, live.headers, raw_body)

    def close(self) -> None:
        _close_quietly(self._downstream)


class AsyncTapeTransport(httpx.AsyncBaseTransport):
    """Asynchronous ``httpx`` transport backed by a ``Tape``."""

    def __init__(self, tape: Tape, downstream: httpx.AsyncBaseTransport | None = None) -> None:
        self._tape = tape
        self._downstream = downstream or httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        rebuilt = _rebuild_request(request, body)
        req_data = self._tape.request_from_http(rebuilt)

        replay = self._tape.prepare_next(req_data)
        if replay is not None:
            return response_from_data(
                replay, request, raise_for_status=self._tape.raise_for_status
            )

        live = await self._downstream.handle_async_request(rebuilt)
        raw_body = await live.aread()
        self._tape.record_exchange(
            request=req_data,
            status=live.status_code,
            headers=dict(live.headers.multi_items()),
            raw_body=raw_body,
            content_type=live.headers.get("content-type", ""),
        )
        return _build_raw_response(rebuilt, live.status_code, live.headers, raw_body)

    async def aclose(self) -> None:
        await _aclose_quietly(self._downstream)


if _httpx2 is not None:

    class Httpx2TapeTransport(_httpx2.BaseTransport):
        """Synchronous ``httpx2`` transport (default in ``openai`` 3.x / ``anthropic`` 2.x)."""

        def __init__(
            self, tape: Tape, downstream: _httpx2.BaseTransport | None = None
        ) -> None:
            self._tape = tape
            self._downstream = downstream or _httpx2.HTTPTransport()

        def handle_request(self, request: Httpx2Request) -> Httpx2Response:
            body = request.read()
            rebuilt = _rebuild_request(request, body)
            req_data = self._tape.request_from_http(rebuilt)

            replay = self._tape.prepare_next(req_data)
            if replay is not None:
                return response_from_data(
                    replay, request, raise_for_status=self._tape.raise_for_status
                )

            live = self._downstream.handle_request(rebuilt)
            raw_body = live.read()
            self._tape.record_exchange(
                request=req_data,
                status=live.status_code,
                headers=dict(live.headers.multi_items()),
                raw_body=raw_body,
                content_type=live.headers.get("content-type", ""),
            )
            return _build_raw_response(rebuilt, live.status_code, live.headers, raw_body)

        def close(self) -> None:
            _close_quietly(self._downstream)

    class AsyncHttpx2TapeTransport(_httpx2.AsyncBaseTransport):
        """Asynchronous ``httpx2`` transport."""

        def __init__(
            self, tape: Tape, downstream: _httpx2.AsyncBaseTransport | None = None
        ) -> None:
            self._tape = tape
            self._downstream = downstream or _httpx2.AsyncHTTPTransport()

        async def handle_async_request(self, request: Httpx2Request) -> Httpx2Response:
            body = await request.aread()
            rebuilt = _rebuild_request(request, body)
            req_data = self._tape.request_from_http(rebuilt)

            replay = self._tape.prepare_next(req_data)
            if replay is not None:
                return response_from_data(
                    replay, request, raise_for_status=self._tape.raise_for_status
                )

            live = await self._downstream.handle_async_request(rebuilt)
            raw_body = await live.aread()
            self._tape.record_exchange(
                request=req_data,
                status=live.status_code,
                headers=dict(live.headers.multi_items()),
                raw_body=raw_body,
                content_type=live.headers.get("content-type", ""),
            )
            return _build_raw_response(rebuilt, live.status_code, live.headers, raw_body)

        async def aclose(self) -> None:
            await _aclose_quietly(self._downstream)
