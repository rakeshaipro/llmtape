"""Pytest plugin: ``@pytest.mark.llmtape``, CLI flags, and the ``llmtape`` fixture."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest
from _pytest.config import Config
from _pytest.fixtures import FixtureRequest

from llmtape.matcher import (
    DEFAULT_IGNORED_BODY_FIELDS,
    VALID_MATCH_FIELDS,
    Matcher,
    MatchField,
)
from llmtape.session import Mode, Tape, expiry_days_from_env
from llmtape.session import use as use_tape

_NONE = "none"


@dataclass
class _SessionHandle:
    tape: Tape | None


def _slugify_nodeid(nodeid: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", nodeid).strip("_.")
    return slug or "cassette"


def _csv(value: object) -> tuple[str, ...]:
    """Split a comma-separated option value into stripped, non-empty items."""
    if not isinstance(value, str):
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("llmtape", "llmtape record/replay options")
    group.addoption(
        "--llmtape-mode",
        action="store",
        default=os.environ.get("LLMTAPE_MODE", "once"),
        choices=("once", "replay", "record", "new_episodes"),
        help="Recording mode (env: LLMTAPE_MODE).",
    )
    group.addoption(
        "--llmtape-record",
        action="store_true",
        help="Shortcut for --llmtape-mode=record.",
    )
    group.addoption(
        "--llmtape-expiry-days",
        type=int,
        default=expiry_days_from_env(),
        help="Warn when a recording is older than N days (env: LLMTAPE_EXPIRY_DAYS).",
    )
    group.addoption(
        "--llmtape-dir",
        action="store",
        default=os.environ.get("LLMTAPE_DIR", "tests/cassettes"),
        help="Directory for cassette files relative to rootdir (env: LLMTAPE_DIR).",
    )
    group.addoption(
        "--llmtape-match",
        action="store",
        default=os.environ.get("LLMTAPE_MATCH", "method,url"),
        help=(
            "Comma-separated request fields a replay must match on: "
            "method, url, body, body_hash (env: LLMTAPE_MATCH)."
        ),
    )
    group.addoption(
        "--llmtape-ignore-body-fields",
        action="store",
        default=os.environ.get(
            "LLMTAPE_IGNORE_BODY_FIELDS", ",".join(DEFAULT_IGNORED_BODY_FIELDS)
        ),
        help=(
            "Comma-separated body paths ignored by body_hash matching "
            "('*' matches any index); pass 'none' to ignore nothing "
            "(env: LLMTAPE_IGNORE_BODY_FIELDS)."
        ),
    )


def pytest_configure(config: Config) -> None:
    days = config.getoption("--llmtape-expiry-days")
    if days is not None and days < 0:
        raise pytest.UsageError("--llmtape-expiry-days must be non-negative")
    fields = _csv(config.getoption("--llmtape-match"))
    unknown = set(fields) - VALID_MATCH_FIELDS
    if not fields or unknown:
        raise pytest.UsageError(
            f"--llmtape-match must be a non-empty subset of "
            f"{', '.join(sorted(VALID_MATCH_FIELDS))}; got {sorted(fields)!r}"
            + (f" (unknown: {', '.join(sorted(unknown))})" if unknown else "")
        )
    config.addinivalue_line(
        "markers",
        "llmtape(cassette=None): record/replay LLM HTTP calls against a cassette file.",
    )


def _effective_mode(config: Config) -> Mode:
    if config.getoption("--llmtape-record"):
        return "record"
    return cast(Mode, config.getoption("--llmtape-mode"))


def _matcher(config: Config) -> Matcher:
    fields = _csv(config.getoption("--llmtape-match"))
    ignored = _csv(config.getoption("--llmtape-ignore-body-fields"))
    if ignored and all(item.lower() == _NONE for item in ignored):
        ignored = ()
    return Matcher.create(
        fields=cast(tuple[MatchField, ...], fields),
        ignore_body_fields=ignored,
    )


def _cassette_path(request: FixtureRequest, marker_name: object) -> Path:
    rootdir: Path = request.config.rootpath
    cassette_dir = str(request.config.getoption("--llmtape-dir"))
    base = (rootdir / cassette_dir).resolve()

    if marker_name is None:
        target = base / f"{_slugify_nodeid(request.node.nodeid)}.json"
    else:
        if not isinstance(marker_name, str) or not marker_name:
            raise pytest.UsageError(
                f"llmtape cassette name must be a non-empty string, got {marker_name!r}"
            )
        relative = Path(marker_name)
        if relative.is_absolute() or ".." in relative.parts:
            raise pytest.UsageError(
                f"llmtape cassette path must stay inside {cassette_dir!r}: {marker_name!r}"
            )
        if relative.suffix != ".json":
            relative = relative.with_suffix(".json")
        target = (base / relative).resolve()

    if target != base and base not in target.parents:
        raise pytest.UsageError(
            f"llmtape cassette path escapes {cassette_dir!r}: {target}"
        )
    return target


@pytest.fixture(autouse=True)
def _llmtape_session(request: FixtureRequest) -> Iterator[_SessionHandle]:
    marker = request.node.get_closest_marker("llmtape")
    if marker is None:
        yield _SessionHandle(None)
        return

    cassette_arg = marker.args[0] if marker.args else marker.kwargs.get("cassette")
    path = _cassette_path(request, cassette_arg)
    with _open_tape(path, request.config) as tape:
        yield _SessionHandle(tape)


@pytest.fixture
def llmtape(_llmtape_session: _SessionHandle, request: FixtureRequest) -> Iterator[Tape]:
    """Yield the active ``Tape``; also activates recording if used without the marker."""
    if _llmtape_session.tape is not None:
        yield _llmtape_session.tape
        return

    path = _cassette_path(request, None)
    with _open_tape(path, request.config) as tape:
        yield tape


def _open_tape(path: Path, config: Config) -> AbstractContextManager[Tape]:
    return use_tape(
        path,
        mode=_effective_mode(config),
        expiry_days=config.getoption("--llmtape-expiry-days"),
        expiry_warning=pytest.PytestWarning,
        matcher=_matcher(config),
    )
