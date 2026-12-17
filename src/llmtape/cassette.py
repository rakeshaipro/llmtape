"""Versioned, human-readable JSON cassette schema."""

from __future__ import annotations

import base64
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from llmtape.exceptions import CassetteError, CassetteNotFoundError

CASSETTE_VERSION = 1

BodyType = Literal["json", "text", "base64"]

# Hop-by-hop, compression, and per-request tracing headers that only create diff noise.
NOISY_RESPONSE_HEADERS: frozenset[str] = frozenset(
    {
        "date",
        "content-length",
        "content-encoding",
        "transfer-encoding",
        "connection",
        "keep-alive",
        "server",
        "via",
        "alt-svc",
        "nel",
        "report-to",
        "cf-ray",
        "x-request-id",
        "request-id",
        "x-trace-id",
        "x-amzn-requestid",
        "openai-processing-ms",
    }
)
NOISY_RESPONSE_PREFIXES: tuple[str, ...] = ("x-ratelimit-", "anthropic-ratelimit-")


def decode_body(raw: bytes, content_type: str = "") -> tuple[BodyType, Any]:
    """Convert raw bytes into structured JSON, UTF-8 text, or base64."""
    if not raw:
        return "text", ""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return "base64", base64.b64encode(raw).decode("ascii")

    stripped = text.lstrip()
    if "json" in content_type.lower() or stripped.startswith(("{", "[")):
        try:
            return "json", json.loads(text)
        except json.JSONDecodeError:
            pass
    return "text", text


def encode_body(body_type: BodyType, body: Any) -> bytes:
    """Convert stored body data back into raw HTTP bytes."""
    if body_type == "json":
        return json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if body_type == "text":
        if not isinstance(body, str):
            raise CassetteError(f"Expected string for text body, got {type(body).__name__}")
        return body.encode("utf-8")
    if body_type == "base64":
        if not isinstance(body, str):
            raise CassetteError(f"Expected string for base64 body, got {type(body).__name__}")
        return base64.b64decode(body.encode("ascii"))
    raise CassetteError(f"Unknown body_type: {body_type!r}")


def should_keep_response_header(name: str) -> bool:
    """Return whether a response header is stable enough to persist in a cassette."""
    lower = name.lower()
    if lower in NOISY_RESPONSE_HEADERS:
        return False
    return not any(lower.startswith(prefix) for prefix in NOISY_RESPONSE_PREFIXES)


def parse_recorded_at(value: str) -> datetime | None:
    """Parse the ISO-8601 ``recorded_at`` stamp of a cassette interaction.

    Returns ``None`` when the value is missing or unparseable — an unknown age
    must never be reported as a stale cassette.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def age_in_days(recorded_at: str, now: datetime | None = None) -> int | None:
    """Whole days between ``recorded_at`` and ``now`` (``None`` if unknown)."""
    parsed = parse_recorded_at(recorded_at)
    if parsed is None:
        return None
    reference = now or datetime.now(timezone.utc)
    return (reference - parsed).days


@dataclass(slots=True)
class RequestData:
    """Scrubbed request representation stored in a cassette."""

    method: str
    url: str
    headers: dict[str, str]
    body_type: BodyType
    body: Any

    def body_bytes(self) -> bytes:
        return encode_body(self.body_type, self.body)

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "url": self.url,
            "headers": self.headers,
            "body_type": self.body_type,
            "body": self.body,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RequestData:
        try:
            return cls(
                method=str(data["method"]),
                url=str(data["url"]),
                headers={str(k): str(v) for k, v in data["headers"].items()},
                body_type=data["body_type"],
                body=data.get("body"),
            )
        except (KeyError, AttributeError, TypeError) as exc:
            raise CassetteError(f"Malformed request entry in cassette: {exc}") from exc


@dataclass(slots=True)
class ResponseData:
    """Recorded response representation stored in a cassette."""

    status: int
    headers: dict[str, str]
    body_type: BodyType
    body: Any

    def body_bytes(self) -> bytes:
        return encode_body(self.body_type, self.body)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "headers": self.headers,
            "body_type": self.body_type,
            "body": self.body,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ResponseData:
        try:
            return cls(
                status=int(data["status"]),
                headers={str(k): str(v) for k, v in data["headers"].items()},
                body_type=data["body_type"],
                body=data.get("body"),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise CassetteError(f"Malformed response entry in cassette: {exc}") from exc


@dataclass(slots=True)
class Interaction:
    """One recorded request/response exchange."""

    request: RequestData
    response: ResponseData
    recorded_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "recorded_at": self.recorded_at,
            "request": self.request.to_dict(),
            "response": self.response.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Interaction:
        try:
            request = data["request"]
            response = data["response"]
            if not isinstance(request, dict) or not isinstance(response, dict):
                raise TypeError("request and response must be objects")
            return cls(
                request=RequestData.from_dict(request),
                response=ResponseData.from_dict(response),
                recorded_at=str(data.get("recorded_at", "")),
            )
        except KeyError as exc:
            raise CassetteError(f"Malformed interaction in cassette: missing {exc}") from exc


@dataclass(slots=True)
class Cassette:
    """A versioned sequence of HTTP interactions."""

    version: int = CASSETTE_VERSION
    interactions: list[Interaction] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> Cassette:
        """Read and validate a cassette from disk."""
        if not path.is_file():
            raise CassetteNotFoundError(f"Cassette not found: {path}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CassetteError(f"Could not read cassette {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise CassetteError(f"Cassette {path} must contain a JSON object")
        version = data.get("version")
        if version != CASSETTE_VERSION:
            raise CassetteError(
                f"Unsupported cassette version {version!r} in {path} "
                f"(expected {CASSETTE_VERSION})"
            )
        raw_interactions = data.get("interactions")
        if not isinstance(raw_interactions, list):
            raise CassetteError(f"Cassette {path} is missing an 'interactions' list")
        return cls(
            version=version,
            interactions=[Interaction.from_dict(item) for item in raw_interactions],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "interactions": [item.to_dict() for item in self.interactions],
        }

    def save(self, path: Path) -> None:
        """Atomically write the cassette as pretty-printed UTF-8 JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n"
        tmp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_name = handle.name
                handle.write(payload)
            os.replace(tmp_name, path)
        except OSError as exc:
            raise CassetteError(f"Could not write cassette {path}: {exc}") from exc
        finally:
            if tmp_name is not None and os.path.exists(tmp_name):
                os.unlink(tmp_name)
