# Meridian Design Document

## 1. Goals & Non-Goals

Meridian provides a single OpenAI-compatible LLM gateway and control plane separating hot-path traffic execution from asynchronous analytics, evaluation, and governance.

## 2. Failure Modes & Graceful Degradation

| Dependency | Failure Mode | Meridian Behavior |
| --- | --- | --- |
| Primary LLM Provider | HTTP 5xx / 429 / timeout | Retry with jitter -> trip shared circuit breaker -> fall back to secondary target |
| Redis | Connection loss / timeout | Per-tenant `fail_mode` (`open` admits with local fallback; `closed` returns 503) |
| Redpanda / ClickHouse | Bus down or slow | Gateway buffers in bounded `asyncio.Queue`, spills to disk, drops oldest with metric; hot path unaffected |
| Guardrail Plugin | Slow callback / exception | `asyncio.timeout(timeout_ms)` isolates failure; applies `skip` or `block` policy |
| Client Disconnect | Client drops SSE connection | Gateway detects cancellation and closes upstream `httpx` stream within 200 ms, settling actual tokens |

## 3. Security Architecture

- API keys are stored only as SHA-256 digests (`prefix` indexed for O(1) lookup, `hmac.compare_digest` verification).
- Provider keys use AES-256-GCM envelope encryption (master key wraps per-org DEKs) and are decrypted only briefly in memory inside the gateway.
- Admin mutations write to an append-only `audit_log` table.
- Webhook/Slack alert URLs pass SSRF validation rejecting loopback, link-local, and RFC1918 addresses.
