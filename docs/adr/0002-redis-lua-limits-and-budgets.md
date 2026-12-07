# ADR 0002: Redis Lua Token Buckets & Reserve-Settle Budgets

- **Status**: Accepted
- **Context**: Streaming LLM calls do not reveal final token counts until completion; naive post-call checks allow concurrent bursts to overshoot hard spend caps.
- **Decision**: Pre-reserve worst-case cost and estimated tokens atomically in Redis Lua before calling the upstream provider, then settle the exact delta (refunding unused tokens/spend) on completion or client cancellation.
- **Consequences**: Overshoot is bounded to at most one in-flight request per gateway instance, and crashed instances' reservations expire via TTL.
