# llmtape — Roadmap & Project Summary

> Offline record/replay cassettes for LLM API calls. Pytest-native, privacy-first, zero API spend in CI.

Status: **MVP built (v0.1.0)** · Owner: [@rakeshaipro](https://github.com/rakeshaipro) · License: MIT · Name: ✅ free on PyPI

---

## 1. Project summary

### The problem
Every serious LLM app breaks the same way:

1. **CI bills explode** — a test suite that hits OpenAI/Anthropic on every commit burns hundreds of dollars a month.
2. **Tests are flaky** — sampled outputs, rate limits, and latency make LLM-touching tests unreliable, so teams stop trusting them.
3. **Privacy leaks** — real prompts (customer data, proprietary prompts) are sent to third-party cloud eval platforms to get "recordings."

### The solution
`llmtape` records a real exchange with an LLM provider **once**, scrubs it, and stores it as a deterministic, version-controllable **cassette** (JSON). From then on, `pytest` replays it — no network, no bill, no flakes, no data leaving the machine.

```python
@pytest.mark.llmtape("chat_summary.json")
def test_summarizer():
    result = summarize(LONG_DOCUMENT)   # real OpenAI call → replayed from cassette
    assert result.startswith("TL;DR")
```

### Why now (YC Winter 2027 RFS alignment)
| Theme | How llmtape fits |
|---|---|
| **Own Your Intelligence** — evaluate/adapt models on your own data | Prompts + responses stay local; cassettes are your own eval corpus |
| **Air-gapped AI economy** — on-prem AI stacks for regulated industries | Fully offline replay; no SaaS dependency; scrubbed cassettes safe for air-gapped CI |
| Agent/eval infrastructure wave | Recording layer underneath any eval framework (promptfoo, pytest-llm, custom harnesses) |

### Landscape
| Alternative | Gap llmtape fills |
|---|---|
| `vcrpy` / `pytest-recording` | Generic HTTP replay — not LLM-aware (no token accounting, no semantic matchers, no provider quirks like SSE streams) |
| Hosted eval platforms (LangSmith, Braintrust) | Cloud-first, paid, prompts leave your infra |
| LangChain-style response caching | Cache ≠ test fixture: no scrubbing, no versioning, no deterministic asserts, not pytest-native |

Differentiators: **LLM-semantics-aware matching**, **automatic PII/secret scrubbing**, **first-class pytest UX**, **air-gap friendly (single pip install, no daemon)**.

### Qualification thesis (OpenAI "Codex for Open Source")
Program favors *usage, adoption, ecosystem importance, active maintenance*. This project is designed to accrue exactly those signals fast: a Python niche (LLM testing) with real pain, a PyPI package whose **download counter is adoption proof**, and low-friction contribution surface. Apply to the program once traction exists (~4–8 weeks) with honest "early but growing" framing — marginal-fit applicants are explicitly welcomed.

---

## 2. Roadmap

### Phase 0 — Scaffold *(week 1, current)*
- [x] Idea, name clearance (GitHub/PyPI), threat-model of differentiation
- [x] Public GitHub repo `rakeshaipro/llmtape` with MIT LICENSE + CODE_OF_CONDUCT
- [x] Packaging: `pyproject.toml` (hatchling), Python ≥3.10, typed (`py.typed`)
- [x] CI workflow: GitHub Actions matrix (3.10–3.14, uv), ruff + strict mypy + offline pytest with branch coverage
- [x] PyPI Trusted Publishing release workflow (`.github/workflows/release.yml`, triggered on `v*` tags)
- [x] Docs: README + quickstart + CONTRIBUTING + ROADMAP written; record demo GIF (`docs/demo.gif`, generated from real output by `scripts/make_demo.py`)
- [x] Seed good-first-issues (6 issues: Gemini support, requests adapter, cassette expiry warning, body-hash matching, framework recipe guides, fault injection)

### Phase 1 — MVP *(weeks 1–3)*
- [x] Core: sync/async transport interception for `openai` + `anthropic` SDKs (both `httpx` and `httpx2` backends)
- [x] Cassette format: versioned JSON v1 ([spec](docs/cassette-format.md)), structured JSON bodies, atomic writes
- [x] Scrubber: credential headers, provider key formats, env-var secrets, custom regex rules
- [x] Determinism layer: normalize top-level ids/timestamps/fingerprints + volatile headers (preserves nested tool-call IDs)
- [x] pytest plugin: `@pytest.mark.llmtape(path)` + `llmtape` fixture + `once` / `replay` / `record` / `new_episodes` modes
- [x] Streaming (SSE) record/replay for OpenAI chat completions and Anthropic messages
- [x] Self-tested coverage: 36 tests passing offline, 90%+ coverage target met

**Exit criteria:** a stranger can `pip install llmtape` and get their first recorded test green in <5 min.

### Phase 2 — Adoption push *(weeks 3–8)*
- [ ] PyPI 0.1.0 + semantic-release cadence (each release = adoption datapoint)
- [ ] Providers: Gemini (via passthrough transports), LiteLLM gateway, requests/aiohttp fallback adapters
- [ ] Matcher upgrade: per-interaction match modes (method+URL → headers → body-hash → semantic/embedding fallback), fuzz tolerance knob — `body_hash` shipped (issue #4); headers matching, per-interaction modes and semantic fallback remain
- [x] `--llmtape-expiry-days` staleness warnings ("cassette older than model version — consider re-recording") — shipped via PR #7 (external contribution)
- [ ] Guides: recipes for LangChain, LlamaIndex, CrewAI, pydantic-ai (huge SEO/discovery surface)
- [ ] MkDocs Material site + "how it works" internals post
- [ ] Distribution beats: Hacker News "Show HN", r/LocalLLaMA, Python Weekly, X thread, Awesome lists PRs

**KPIs:** ≥150 PyPI downloads/wk · ≥25 GitHub stars · ≥3 external contributors · ≥5 GitHub topics/discoverability listings.

### Phase 3 — Community & ecosystem *(months 2–4)*
- [ ] Sweep good-first-issues fast, weekly triage ritual (visible maintenance = program signal)
- [x] Cassette-format v1 spec written ([docs/cassette-format.md](docs/cassette-format.md))
- [ ] Open cassette-format RFC issue to invite ecosystem input
- [ ] Plugin integrations as separate mini-packages (keeps core lean, multiplies contributors)
- [ ] Benchmark post: "CI cost of an agent app: $X with llmtape vs $Y without"
- [ ] Consider GitHub Discussions + changelog automation

**KPIs:** ≥500 stars · ≥500 downloads/wk · ≥10 contributors · cited/adopted by ≥1 known OSS agent framework.

### Phase 4 — Advanced *(month 4+, sustainability)*
- [ ] `llmtape diff` CLI — semantic cassette diffs (drift detection across model versions)
- [ ] Codex-security-ready hygiene: secret scanning in cassettes, supply-chain pinning, SLSA-ish release attestations
- [ ] Async/streaming edge parity; fault-injection cassettes (simulate 429s/timeouts)
- [ ] Optional embedding-based "closest match" replay (local sentence-transformers only — keeps the privacy promise)

### Parallel meta-track — the application
| When | Action |
|---|---|
| Week 1 | Public repo + clean profile (bio, avatar, README pinned) |
| Weeks 4–8 | Apply to Codex for OSS: real download/star numbers + honest narrative ("early-stage, YC-RFS-aligned, growing X%/wk") |
| Ongoing | Ship a public release ≥2×/month, respond to every issue ≤48h before applying |

---

## 3. Risks & honest notes
- **A brand-new repo won't qualify on day one** — the plan deliberately trades patience for legitimacy. Fake stars/traffic = disqualification risk; we won't do that.
- vcrpy could add LLM-specific features → moat is the pytest UX + scrubber + provider awareness; move fast on the 0.x line.
- Upstream SDK churn (OpenAI/Anthropic clients evolve) → intercept at the transport layer across both `httpx` and `httpx2` (current SDK default).

## 4. Guiding principles
1. Privacy is non-negotiable: scrubbed cassettes, no telemetry, ever.
2. Five-minute first-success, or the demo is broken.
3. Every roadmap item should add a signal the OpenAI program measures (downloads, contributors, release cadence, responsiveness).
