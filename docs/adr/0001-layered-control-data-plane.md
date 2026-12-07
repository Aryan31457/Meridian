# ADR 0001: Separate Hot-Path Gateway from Async Analytics Pipeline

- **Status**: Accepted
- **Context**: Storing full prompt/response bodies synchronously in Postgres during LLM calls adds tail latency and couples availability to analytics storage.
- **Decision**: Keep the gateway hot path lean (auth, guardrails, Redis limits, cache, upstream proxy) and emit compact versioned events asynchronously via a bounded `asyncio.Queue` to Redpanda and ClickHouse.
- **Consequences**: Analytics lag is ~1-5 seconds, while gateway availability remains independent of ClickHouse or Redpanda outages.
