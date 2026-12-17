# llmtape cassette format (version 1)

Cassettes are UTF-8 JSON files, designed to be reviewed in pull requests and committed alongside tests.

## Top-level object

| Field | Type | Description |
|---|---|---|
| `version` | integer | Schema version. Currently `1`. Unknown versions are rejected on load. |
| `interactions` | array | Ordered list of recorded request/response exchanges. |

## Interaction object

| Field | Type | Description |
|---|---|---|
| `recorded_at` | string | ISO-8601 UTC timestamp when the live exchange was captured. Drives the staleness warning below. |
| `request` | object | Scrubbed outgoing request. |
| `response` | object | Scrubbed (and optionally normalized) provider response or synthetic timeout (see below). |

### Request / response bodies

For HTTP exchanges, both `request` and `response` carry:

- `headers`: object mapping lowercase header names to values. Credential headers (`authorization`, `x-api-key`, `cookie`, etc.) are stored as `"<REDACTED>"`. Volatile response headers (`date`, `x-request-id`, `content-length`, rate-limit headers, etc.) are omitted.
- `body_type`: `"json"`, `"text"`, or `"base64"`.
- `body`:
  - `"json"` — parsed JSON value, serialized with 2-space indentation in the cassette and compact separators on replay.
  - `"text"` — UTF-8 string (used for SSE streams such as `text/event-stream`).
  - `"base64"` — base64-encoded bytes for non-UTF-8 payloads.

### Normalization rules

By default, only top-level response metadata is normalized:

- `id` (string) → `"<normalized-id>"`
- `created`, `created_at`, `updated_at` (numeric) → `1700000000`
- `system_fingerprint` (string) → `"<normalized-fingerprint>"`

Nested fields (including `tool_calls[].id`) are **not** rewritten, because applications may send them back in subsequent turns.

## Testing retries offline

Record a `429` or `500` like any other HTTP response. By default replay returns
that response so an SDK can apply its own retry and exception handling. To have
llmtape call `response.raise_for_status()` on replay instead, opt in per session:

```python
with llmtape.use("retry.json", mode="replay", raise_for_status=True):
    with httpx.Client() as client:
        try:
            client.get("https://example.test/chat")
        except httpx.HTTPStatusError as exc:
            assert exc.response.status_code == 429
            assert exc.response.headers["retry-after"] == "2"
```

For this example, use a matching GET interaction with this `response`:

```json
{"status": 429, "headers": {"retry-after": "2"}, "body_type": "json", "body": {"error": "busy"}}
```

The option raises for all non-2xx statuses, including redirects, before the
client can follow them. It never checks live responses while recording.

To simulate a transport timeout, replace the **entire** `response` object with
`{"error": "timeout"}`. This synthetic entry raises `httpx.ReadTimeout` immediately,
regardless of `raise_for_status`. No HTTP response exists and no sleep is needed.
Live timeouts are not recorded automatically. Both sync and async clients use
their own backend's exception types (`httpx` or `httpx2`). Each fault consumes
one matching interaction: put a successful response to the same request next
to test recovery on retry.

## Replay semantics

Interactions are consumed sequentially per session. The default matcher compares HTTP `method` and canonical `url` (scheme, host, path, sorted query string). `new_episodes` mode reuses matching recorded interactions and appends unmatched requests.

### Match fields

| Field | Meaning |
|---|---|
| `method` | HTTP method (case-insensitive) |
| `url` | Canonical URL; query parameters are sorted and configurable ones can be ignored |
| `body` | Exact request body equality |
| `body_hash` | SHA-256 of the request body after removing ignored fields |

`body_hash` is made for multi-turn agent tests: the request carries provider-generated ids
(`messages.*.tool_calls.*.id`, `messages.*.tool_call_id`) that legitimately differ between a
recording and a later replay. Those paths are ignored by default; pass
`--llmtape-ignore-body-fields=none` (or `Matcher.create(..., ignore_body_fields=())`) for strict matching,
or list your own comma-separated dotted paths — `*` matches any list index or object key.

In pytest, select fields with `--llmtape-match=method,url,body_hash` (env `LLMTAPE_MATCH`). In Python,
pass `matcher=Matcher.create(("method", "url", "body_hash"))` to `llmtape.use(...)`.

## Staleness

With `--llmtape-expiry-days=N` (or `LLMTAPE_EXPIRY_DAYS=N`), llmtape warns once per cassette when the **oldest** interaction with a readable `recorded_at` exceeds the limit — so appending a fresh interaction cannot hide older ones.

- The warning names the cassette path and the age of that oldest recording.
- A missing or malformed timestamp is skipped (unknown age is never treated as stale).
- Timestamps without a timezone are read as UTC.
- The check never triggers a live request and never rewrites the cassette.
- A malformed `LLMTAPE_EXPIRY_DAYS` disables the check rather than aborting the test session.
