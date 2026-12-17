"""Request matching for replayed interactions."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from llmtape.cassette import RequestData

MatchField = Literal["method", "url", "body", "body_hash"]

VALID_MATCH_FIELDS: frozenset[str] = frozenset({"method", "url", "body", "body_hash"})

# Provider-generated values inside request bodies that may legitimately change
# between a recording and a later replay (``*`` matches any list index or key).
DEFAULT_IGNORED_BODY_FIELDS: tuple[str, ...] = (
    "messages.*.tool_calls.*.id",
    "messages.*.tool_call_id",
)

_Patterns = tuple[tuple[str, ...], ...]

_MAX_DIFF_CHARS = 400


def _compile_patterns(paths: Iterable[str]) -> _Patterns:
    """Turn dotted body paths such as ``messages.*.tool_calls.*.id`` into tuples."""
    compiled: list[tuple[str, ...]] = []
    for path in paths:
        parts = tuple(part.strip() for part in path.split("."))
        if not path.strip() or not all(parts):
            raise ValueError(f"Body field paths must be dot-separated and non-empty: {path!r}")
        compiled.append(parts)
    return tuple(compiled)


def _is_ignored(path: tuple[str, ...], patterns: _Patterns) -> bool:
    return any(
        len(pattern) == len(path)
        and all(part == "*" or part == segment for part, segment in zip(pattern, path, strict=True))
        for pattern in patterns
    )


def _prune(value: Any, path: tuple[str, ...], patterns: _Patterns) -> Any:
    """Copy ``value`` without mutating it, dropping fields selected by ``patterns``."""
    if isinstance(value, dict):
        return {
            str(key): _prune(item, (*path, str(key)), patterns)
            for key, item in value.items()
            if not _is_ignored((*path, str(key)), patterns)
        }
    if isinstance(value, list):
        return [_prune(item, (*path, str(index)), patterns) for index, item in enumerate(value)]
    return value


def body_fingerprint(
    data: RequestData,
    ignore_body_fields: Iterable[str] = DEFAULT_IGNORED_BODY_FIELDS,
) -> str:
    """Stable SHA-256 fingerprint of a request body.

    JSON bodies are pruned of ``ignore_body_fields`` and serialized with sorted
    keys, so key order and provider-generated ids do not affect the result.
    Other bodies are hashed as raw bytes.
    """
    if data.body_type != "json":
        return hashlib.sha256(data.body_bytes()).hexdigest()
    canonical = json.dumps(
        _prune(data.body, (), _compile_patterns(ignore_body_fields)),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _canonical_url(url: str, ignored_params: frozenset[str]) -> str:
    parts = urlsplit(url)
    query = urlencode(
        sorted(
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key not in ignored_params
        )
    )
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, query, ""))


def _snippet(value: object) -> str:
    rendered = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    if len(rendered) > _MAX_DIFF_CHARS:
        return rendered[: _MAX_DIFF_CHARS - 3] + "..."
    return rendered


def _display_body(data: RequestData) -> object:
    return data.body if data.body_type == "json" else data.body_bytes()


@dataclass(slots=True)
class Matcher:
    """Decides whether an outgoing request matches a recorded interaction.

    By default requests match on ``method`` and canonical ``url``. Add ``"body"``
    for strict payload equality, or ``"body_hash"`` for payload matching that
    tolerates provider-generated fields (see ``ignore_body_fields``).
    """

    fields: tuple[MatchField, ...] = ("method", "url")
    ignore_query_params: frozenset[str] = field(default_factory=frozenset)
    ignore_body_fields: tuple[str, ...] = DEFAULT_IGNORED_BODY_FIELDS

    def __post_init__(self) -> None:
        # Fail at construction time rather than in the middle of a replay.
        _compile_patterns(self.ignore_body_fields)

    @classmethod
    def create(
        cls,
        fields: Iterable[MatchField] = ("method", "url"),
        *,
        ignore_query_params: Iterable[str] = (),
        ignore_body_fields: Iterable[str] = DEFAULT_IGNORED_BODY_FIELDS,
    ) -> Matcher:
        """Build a matcher from iterables (convenience for callers)."""
        return cls(
            fields=tuple(fields),
            ignore_query_params=frozenset(ignore_query_params),
            ignore_body_fields=tuple(ignore_body_fields),
        )

    def compare(self, expected: RequestData, actual: RequestData) -> str | None:
        """Return ``None`` on match, or a human-readable reason on mismatch."""
        if "method" in self.fields and expected.method.upper() != actual.method.upper():
            return f"method differs: expected {expected.method}, got {actual.method}"

        if "url" in self.fields:
            left = _canonical_url(expected.url, self.ignore_query_params)
            right = _canonical_url(actual.url, self.ignore_query_params)
            if left != right:
                return f"url differs: expected {left!r}, got {right!r}"

        if "body" in self.fields:
            left_body = _display_body(expected)
            right_body = _display_body(actual)
            if left_body != right_body:
                return (
                    f"body differs: expected {_snippet(left_body)}, got {_snippet(right_body)}"
                )

        if "body_hash" in self.fields:
            left_hash = body_fingerprint(expected, self.ignore_body_fields)
            right_hash = body_fingerprint(actual, self.ignore_body_fields)
            if left_hash != right_hash:
                ignored = ", ".join(self.ignore_body_fields) or "none"
                return (
                    f"body hash differs (ignored fields: {ignored}): "
                    f"expected {_snippet(_display_body(expected))}, "
                    f"got {_snippet(_display_body(actual))}"
                )
        return None
