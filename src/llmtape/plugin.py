"""Pytest plugin: ``@pytest.mark.llmtape``, CLI flags, and the ``llmtape`` fixture."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest
from _pytest.config import Config
from _pytest.fixtures import FixtureRequest

from llmtape.session import Mode, Tape
from llmtape.session import use as use_tape


@dataclass
class _SessionHandle:
    tape: Tape | None


def _slugify_nodeid(nodeid: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", nodeid).strip("_.")
    return slug or "cassette"


def _int_env(name: str, default: int = 0) -> int:
    """Read an integer environment variable, falling back to ``default``."""
    raw = os.environ.get(name, "")
    try:
        return int(raw) if raw.strip() else default
    except ValueError:
        return default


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
        "--llmtape-dir",
        action="store",
        default=os.environ.get("LLMTAPE_DIR", "tests/cassettes"),
        help="Directory for cassette files relative to rootdir (env: LLMTAPE_DIR).",
    )
    group.addoption(
        "--llmtape-expiry-days",
        action="store",
        type=int,
        default=_int_env("LLMTAPE_EXPIRY_DAYS", 0),
        help=(
            "Warn when a cassette is older than this many days "
            "(0 disables the check; env: LLMTAPE_EXPIRY_DAYS)."
        ),
    )


def pytest_configure(config: Config) -> None:
    config.addinivalue_line(
        "markers",
        "llmtape(cassette=None): record/replay LLM HTTP calls against a cassette file.",
    )


def _effective_mode(config: Config) -> Mode:
    if config.getoption("--llmtape-record"):
        return "record"
    return cast(Mode, config.getoption("--llmtape-mode"))


def _effective_expiry_days(config: Config) -> int | None:
    days = int(config.getoption("--llmtape-expiry-days") or 0)
    return days or None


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
    mode = _effective_mode(request.config)
    with use_tape(path, mode=mode, expiry_days=_effective_expiry_days(request.config)) as tape:
        yield _SessionHandle(tape)


@pytest.fixture
def llmtape(_llmtape_session: _SessionHandle, request: FixtureRequest) -> Iterator[Tape]:
    """Yield the active ``Tape``; also activates recording if used without the marker."""
    if _llmtape_session.tape is not None:
        yield _llmtape_session.tape
        return

    path = _cassette_path(request, None)
    mode = _effective_mode(request.config)
    with use_tape(path, mode=mode, expiry_days=_effective_expiry_days(request.config)) as tape:
        yield tape
