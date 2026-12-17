"""Tape state machine and the ``use()`` context manager."""

from __future__ import annotations

import os
import sys
import warnings
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import httpx

from llmtape.cassette import (
    Cassette,
    Interaction,
    RequestData,
    ResponseData,
    TimeoutData,
    decode_body,
    should_keep_response_header,
)
from llmtape.exceptions import (
    CassetteError,
    CassetteExhaustedError,
    CassetteMismatchError,
    CassetteNotFoundError,
)
from llmtape.matcher import Matcher
from llmtape.scrubber import Scrubber

Mode = Literal["once", "replay", "record", "new_episodes"]
VALID_MODES: frozenset[str] = frozenset({"once", "replay", "record", "new_episodes"})

_active_sessions = 0


def _is_noisy_request_header(name: str) -> bool:
    return name.lower() in {"content-length", "connection", "proxy-authorization"}


class Tape:
    """Tracks recorded interactions for a single ``use()`` session."""

    def __init__(
        self,
        *,
        path: Path,
        mode: Mode,
        cassette: Cassette,
        existed_before: bool,
        scrubber: Scrubber,
        matcher: Matcher,
        raise_for_status: bool = False,
    ) -> None:
        self.path = path
        self.mode = mode
        self.cassette = cassette
        self.existed_before = existed_before
        self.scrubber = scrubber
        self.matcher = matcher
        self.raise_for_status = raise_for_status
        self.cursor = 0
        self.calls_made = 0
        self.dirty = False

    @property
    def interactions(self) -> list[Interaction]:
        """All interactions currently in the cassette."""
        return self.cassette.interactions

    def request_from_http(self, request: Any) -> RequestData:
        """Build a scrubbed ``RequestData`` from an outgoing httpx request."""
        raw_headers = {
            name: value
            for name, value in request.headers.multi_items()
            if not _is_noisy_request_header(name)
        }
        body_type, body = decode_body(
            request.read(), request.headers.get("content-type", "")
        )
        return RequestData(
            method=request.method.upper(),
            url=str(request.url),
            headers=self.scrubber.scrub_headers(raw_headers),
            body_type=body_type,
            body=self.scrubber.scrub_value(body),
        )

    def prepare_next(self, request: RequestData) -> ResponseData | TimeoutData | None:
        """Return a recorded response or fault, or ``None`` if a live call is needed."""
        self.calls_made += 1

        if self.mode in ("once", "replay", "new_episodes") and (
            self.mode != "once" or self.existed_before
        ):
            matched = self._next_match(request)
            if matched is not None:
                return matched
            if self.mode != "new_episodes":
                if self.cursor >= len(self.cassette.interactions):
                    raise CassetteExhaustedError(
                        f"[llmtape] {request.method} {request.url} exceeded the "
                        f"{len(self.cassette.interactions)} interaction(s) in {self.path}. "
                        "Re-record with --llmtape-mode=record."
                    )
                expected = self.cassette.interactions[self.cursor].request
                reason = self.matcher.compare(expected, request)
                raise CassetteMismatchError(
                    f"[llmtape] request #{self.cursor + 1} mismatch for {request.method} "
                    f"{request.url}: {reason}\nExpected {expected.method} {expected.url}\n"
                    "Re-record with --llmtape-mode=record."
                )

        return None

    def _next_match(self, request: RequestData) -> ResponseData | TimeoutData | None:
        if self.cursor < len(self.cassette.interactions):
            expected = self.cassette.interactions[self.cursor].request
            if self.matcher.compare(expected, request) is None:
                self.cursor += 1
                return self.cassette.interactions[self.cursor - 1].response
        if self.mode == "new_episodes":
            for index in range(self.cursor + 1, len(self.cassette.interactions)):
                candidate = self.cassette.interactions[index]
                if self.matcher.compare(candidate.request, request) is None:
                    self.cursor = index + 1
                    return candidate.response
        return None

    def record_exchange(
        self,
        request: RequestData,
        status: int,
        headers: dict[str, str],
        raw_body: bytes,
        content_type: str,
    ) -> None:
        """Store a scrubbed copy of a live HTTP response."""
        body_type, body = decode_body(raw_body, content_type)
        cleaned_headers = {
            name: value
            for name, value in headers.items()
            if should_keep_response_header(name)
        }
        response = ResponseData(
            status=status,
            headers=self.scrubber.scrub_headers(cleaned_headers),
            body_type=body_type,
            body=self.scrubber.normalize_response_body(self.scrubber.scrub_value(body)),
        )
        self.cassette.interactions.append(
            Interaction(request=request, response=response)
        )
        self.dirty = True

    def save_if_needed(self) -> None:
        """Persist the cassette if any new interactions were recorded."""
        if self.dirty:
            self.cassette.save(self.path)
            self.dirty = False


def _default_transport(transport_cls: type[Any], kwargs: dict[str, Any]) -> Any:
    options: dict[str, Any] = {}
    for key in ("verify", "cert", "proxy", "trust_env"):
        if key in kwargs and kwargs[key] is not None:
            options[key] = kwargs[key]
    return transport_cls(**options)


def _wrap_mounts(
    mounts: Any,
    tape: Tape,
    wrapper_cls: type[Any],
    tape_transport_types: tuple[type[Any], ...],
) -> dict[str, Any]:
    """Wrap per-host proxy mounts so SDKs that pre-build mounts stay intercepted."""
    wrapped: dict[str, Any] = {}
    for pattern, mount in dict(mounts).items():
        if mount is None or isinstance(mount, tape_transport_types):
            wrapped[pattern] = mount
        else:
            wrapped[pattern] = wrapper_cls(tape, downstream=mount)
    return wrapped


def _make_sync_init(
    original: Callable[..., Any],
    tape: Tape,
    *,
    http_transport_cls: type[Any],
    wrapper_cls: type[Any],
    shared_downstream: Any,
    tape_transport_types: tuple[type[Any], ...],
) -> Callable[..., Any]:
    def sync_init(client: Any, *args: Any, **kwargs: Any) -> None:
        supplied = kwargs.get("transport")
        if isinstance(supplied, tape_transport_types):
            original(client, *args, **kwargs)
            return
        downstream = shared_downstream or supplied or _default_transport(http_transport_cls, kwargs)
        kwargs["transport"] = wrapper_cls(tape, downstream=downstream)
        if shared_downstream is not None:
            kwargs.pop("mounts", None)
        elif kwargs.get("mounts"):
            kwargs["mounts"] = _wrap_mounts(
                kwargs["mounts"], tape, wrapper_cls, tape_transport_types
            )
        original(client, *args, **kwargs)

    return sync_init


def _make_async_init(
    original: Callable[..., Any],
    tape: Tape,
    *,
    http_transport_cls: type[Any],
    wrapper_cls: type[Any],
    shared_downstream: Any,
    tape_transport_types: tuple[type[Any], ...],
) -> Callable[..., Any]:
    def async_init(client: Any, *args: Any, **kwargs: Any) -> None:
        supplied = kwargs.get("transport")
        if isinstance(supplied, tape_transport_types):
            original(client, *args, **kwargs)
            return
        downstream = shared_downstream or supplied or _default_transport(http_transport_cls, kwargs)
        kwargs["transport"] = wrapper_cls(tape, downstream=downstream)
        if shared_downstream is not None:
            kwargs.pop("mounts", None)
        elif kwargs.get("mounts"):
            kwargs["mounts"] = _wrap_mounts(
                kwargs["mounts"], tape, wrapper_cls, tape_transport_types
            )
        original(client, *args, **kwargs)

    return async_init


def expiry_days_from_env() -> int | None:
    """Read ``LLMTAPE_EXPIRY_DAYS`` as an integer.

    A blank or malformed value disables the check instead of aborting the run —
    a typo in an environment variable must not take down a whole test session.
    """
    raw = os.environ.get("LLMTAPE_EXPIRY_DAYS", "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _warn_if_stale(
    path: Path, cassette: Cassette, days: int, category: type[Warning]
) -> None:
    now = datetime.now(timezone.utc)
    oldest = now
    for interaction in cassette.interactions:
        try:
            recorded = datetime.fromisoformat(interaction.recorded_at.replace("Z", "+00:00"))
        except ValueError:
            continue  # Older cassettes may have no usable timestamp.
        if recorded.tzinfo is None:
            recorded = recorded.replace(tzinfo=timezone.utc)
        oldest = min(oldest, recorded)
    age = now - oldest
    if age.total_seconds() > days * 86400:
        warnings.warn(
            f"[llmtape] {path} contains a recording {age.days} days old "
            f"(limit: {days} days). Consider re-recording it.",
            category,
            stacklevel=3,
        )


@contextmanager
def use(
    path: str | os.PathLike[str],
    *,
    mode: Mode = "once",
    expiry_days: int | None = None,
    expiry_warning: type[Warning] = UserWarning,
    scrubber: Scrubber | None = None,
    matcher: Matcher | None = None,
    raise_for_status: bool = False,
    transport: httpx.BaseTransport | None = None,
    async_transport: httpx.AsyncBaseTransport | None = None,
) -> Iterator[Tape]:
    """Record or replay ``httpx`` / ``httpx2`` traffic within the context.

    Set ``raise_for_status=True`` to check replayed HTTP responses only.

    Every ``httpx.Client`` / ``AsyncClient`` and ``httpx2.Client`` / ``AsyncClient``
    (including the clients built by ``openai`` and ``anthropic`` SDKs) constructed
    inside the block is routed through a cassette-aware transport.

    Set expiry_days or LLMTAPE_EXPIRY_DAYS to warn once when the oldest
    recorded interaction exceeds that age. Replay still uses the same file.
    """
    global _active_sessions
    if mode not in VALID_MODES:
        raise ValueError(f"Unknown mode {mode!r}; expected one of {sorted(VALID_MODES)}")

    cassette_path = Path(path)
    existed = cassette_path.is_file()
    if mode == "replay" and not existed:
        raise CassetteNotFoundError(
            f"Cassette not found in replay mode: {cassette_path}. "
            "Record it first with --llmtape-mode=record."
        )

    cassette = Cassette() if mode == "record" or not existed else Cassette.load(cassette_path)
    if expiry_days is None:
        expiry_days = expiry_days_from_env()
    if expiry_days is not None:
        if expiry_days < 0:
            raise ValueError("expiry_days must be non-negative")
        _warn_if_stale(cassette_path, cassette, expiry_days, expiry_warning)

    tape = Tape(
        path=cassette_path,
        mode=mode,
        cassette=cassette,
        existed_before=existed,
        scrubber=scrubber or Scrubber(),
        matcher=matcher or Matcher(),
        raise_for_status=raise_for_status,
    )

    if _active_sessions:
        raise CassetteError("Nested llmtape.use() sessions are not supported yet.")

    from llmtape import transport as _transport

    tape_transport_types = tuple(
        cls
        for cls in (
            _transport.TapeTransport,
            _transport.AsyncTapeTransport,
            getattr(_transport, "Httpx2TapeTransport", None),
            getattr(_transport, "AsyncHttpx2TapeTransport", None),
        )
        if cls is not None
    )

    backend_specs: list[tuple[Any, type[Any], type[Any]]] = [
        (httpx, _transport.TapeTransport, _transport.AsyncTapeTransport)
    ]
    if _transport.HAS_HTTPX2:
        backend_specs.append(
            (
                sys.modules["httpx2"],
                _transport.Httpx2TapeTransport,
                _transport.AsyncHttpx2TapeTransport,
            )
        )

    originals: list[tuple[Any, Callable[..., Any], Callable[..., Any]]] = []
    _active_sessions += 1
    for module, sync_wrapper, async_wrapper in backend_specs:
        orig_sync = module.Client.__init__
        orig_async = module.AsyncClient.__init__
        originals.append((module, orig_sync, orig_async))
        module.Client.__init__ = _make_sync_init(
            orig_sync,
            tape,
            http_transport_cls=module.HTTPTransport,
            wrapper_cls=sync_wrapper,
            shared_downstream=transport,
            tape_transport_types=tape_transport_types,
        )
        module.AsyncClient.__init__ = _make_async_init(
            orig_async,
            tape,
            http_transport_cls=module.AsyncHTTPTransport,
            wrapper_cls=async_wrapper,
            shared_downstream=async_transport,
            tape_transport_types=tape_transport_types,
        )
    try:
        yield tape
    finally:
        for module, orig_sync, orig_async in originals:
            module.Client.__init__ = orig_sync
            module.AsyncClient.__init__ = orig_async
        _active_sessions -= 1
        tape.save_if_needed()
