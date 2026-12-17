# 📼 llmtape

**Offline record/replay cassettes for LLM API calls.**
Pytest-native · provider-agnostic · privacy-first · zero API spend in CI.

[![PyPI](https://badge.fury.io/py/llmtape.svg)](https://pypi.org/project/llmtape/)
[![CI](https://github.com/rakeshaipro/llmtape/actions/workflows/ci.yml/badge.svg)](https://github.com/rakeshaipro/llmtape/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

![llmtape demo: record once, then replay offline](docs/demo.gif)

Testing LLM features shouldn't require an API key in CI, a $200/month test bill, or sending customer prompts to a third-party dashboard.

`llmtape` records a real exchange with an LLM provider **once**, scrubs secrets, and stores it as a human-readable JSON **cassette**. From then on, your tests replay it — **no network, no bill, no flakes, no data leaving your machine**.

```python
import pytest
from openai import OpenAI


@pytest.mark.llmtape("chat.json")
def test_summarizer():
    client = OpenAI()  # constructed inside the test → intercepted automatically
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Summarize: the refund was processed."}],
    )
    assert "refund" in resp.choices[0].message.content.lower()
```

Run it once with credentials to record, then run it forever offline:

```bash
pytest --llmtape-record   # hits the real API, writes tests/cassettes/chat.json
pytest                    # replays offline — 0 network calls, 0 tokens billed
```

## Why llmtape?

| Problem | What llmtape does |
|---|---|
| 💸 **CI token bills** | Replays recorded responses; zero provider calls on replay |
| 🎲 **Flaky LLM tests** | Deterministic replay of exact provider outputs, including SSE streams |
| 🔒 **Prompt privacy** | Scrubbed cassettes stored locally in your repo — no SaaS, no telemetry |
| ✈️ **Air-gapped / regulated CI** | Pure Python + `httpx`, single `pip install`, works with zero network |

## Install

```bash
pip install llmtape
# or with uv
uv add --dev llmtape
```

Requires Python 3.10+. Ships a `py.typed` marker for full type checking.

## Quickstart (pure Python)

Works with any `httpx`-based client (`openai`, `anthropic`, `httpx` itself):

```bash
git clone https://github.com/rakeshaipro/llmtape.git && cd llmtape
uv pip install -e ".[dev]"
python examples/demo.py       # record once, then replay offline — no API key needed
```

```python
from pathlib import Path
import llmtape

with llmtape.use(Path("cassettes/example.json"), mode="once"):
    client = OpenAI()
    answer = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Hello!"}],
    )
    print(answer.choices[0].message.content)
```

### Modes

| Mode | Behavior |
|---|---|
| `once` *(default)* | Replay if the cassette exists; record (and create it) if missing |
| `replay` | Replay only — raises `CassetteNotFoundError` if missing (recommended in CI) |
| `record` | Always call the real provider and overwrite the cassette |
| `new_episodes` | Replay existing interactions, append unmatched new requests |

## Pytest integration

The plugin registers automatically on install.

- **Marker:** `@pytest.mark.llmtape("chat.json")` (or `@pytest.mark.llmtape` to name the cassette from the test's `nodeid`)
- **Fixture:** add `llmtape` as a test parameter to inspect the active tape:

```python
@pytest.mark.llmtape("chat.json")
def test_chat(llmtape):
    ...
    assert llmtape.calls_made == 1
```

| CLI flag | Default | Purpose |
|---|---|---|
| `--llmtape-mode=MODE` | `once` | Set the recording mode (also `LLMTAPE_MODE` env var) |
| `--llmtape-record` | off | Shortcut for `--llmtape-mode=record` |
| `--llmtape-dir=DIR` | `tests/cassettes` | Cassette storage directory (also `LLMTAPE_DIR`) |
| `--llmtape-expiry-days=N` | disabled | Warn if any recording is older than N days (also `LLMTAPE_EXPIRY_DAYS`) |
| `--llmtape-match=FIELDS` | `method,url` | Request fields a replay must match: `method`, `url`, `body`, `body_hash` (also `LLMTAPE_MATCH`) |
| `--llmtape-ignore-body-fields=PATHS` | tool-call ids | Body paths `body_hash` ignores; `none` for strict (also `LLMTAPE_IGNORE_BODY_FIELDS`) |

For multi-turn agent tests, `body_hash` matching verifies the payload while tolerating
provider-generated values that change between runs:

```bash
pytest --llmtape-match=method,url,body_hash
```

By default it ignores `messages.*.tool_calls.*.id` and `messages.*.tool_call_id`.

For example, `pytest --llmtape-expiry-days=30` warns once per opened cassette
using the oldest interaction with a readable timestamp. The command-line value
overrides the environment. Outside pytest, use `llmtape.use(path, expiry_days=30)`
or the same environment variable. The warning never forces a live call or a rewrite.

> Projects that run pytest with `filterwarnings = ["error"]` will see this warning
> **fail** the test — ignore the category (`ignore::pytest.PytestWarning`) or relax
> the filter for it.

> **CI tip:** set `LLMTAPE_MODE=replay` in CI so a missing cassette fails fast instead of silently calling a paid API.

## Privacy & determinism by default

When an interaction is recorded, llmtape automatically:

1. **Redacts credential headers** — `authorization`, `x-api-key`, `api-key`, `x-goog-api-key`, `cookie`, `set-cookie`, and cloud token headers become `"<REDACTED>"`.
2. **Scrubs secrets in bodies** — matches known key formats (`sk-...`, `sk-ant-...`, `AIza...`) and any environment variable named `*KEY*`, `*TOKEN*`, `*SECRET*`, or `*PASSWORD*`.
3. **Pretty-prints JSON** — request and response JSON bodies are stored as structured JSON (not escaped strings), so git diffs are readable.
4. **Normalizes volatile metadata** — generated response IDs (`chatcmpl-...`, `msg_...`) and timestamps are normalized so re-recording produces clean diffs.

Custom rules:

```python
from llmtape import Scrubber, use

scrubber = Scrubber(extra_patterns=[r"CUSTOM_[A-Z0-9]{20}"])
with llmtape.use("cassettes/custom.json", scrubber=scrubber):
    ...
```

## Compatibility

| SDK / client | Transport | Status |
|---|---|---|
| `openai` (1.x+) | `httpx` | ✅ supported (sync, async, SSE streaming) |
| `anthropic` (0.40+) | `httpx` | ✅ supported (sync, async, SSE streaming) |
| Raw `httpx.Client` / `AsyncClient` | `httpx` | ✅ supported |
| SDKs built on `requests` / `aiohttp` | other | 🗓️ planned (see [ROADMAP.md](ROADMAP.md)) |

> **Note:** construct your SDK client *inside* `with llmtape.use(...)` / the pytest test so llmtape can supply its transport. Module-level singleton clients created before the session starts won't be intercepted.

## Roadmap & contributing

See [ROADMAP.md](ROADMAP.md) for the phased plan and [CONTRIBUTING.md](CONTRIBUTING.md) to get involved. Good first issues are labeled [`good first issue`](https://github.com/rakeshaipro/llmtape/labels/good%20first%20issue).

## License

MIT — see [LICENSE](LICENSE).
