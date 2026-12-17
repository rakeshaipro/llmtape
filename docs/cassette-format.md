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
| `recorded_at` | string | ISO-8601 UTC timestamp when the live exchange was captured. |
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
