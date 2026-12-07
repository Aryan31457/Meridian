# Changelog

## v0.1.0 (2026-12-07)

- **Gateway (`meridian-gateway`)**: OpenAI-compatible `/v1/chat/completions` (streaming & non-streaming), `/v1/embeddings`, `/v1/models`, client-disconnect cancellation, and staged request pipeline.
- **Resilience & Limits**: Redis Lua RPM/TPM token buckets, atomic reserve-settle spend budgets, shared circuit breakers, capability routing, retries with jitter, and hedging.
- **Plugins (`meridian-plugins`)**: Entry-point discovery, contract test suites, OpenAI, Anthropic, Gemini, Ollama, Fake providers, 5 guardrails, 5 evaluators, 4 router strategies, and notifiers.
- **Intelligence**: Tenant-isolated exact + 384-dim semantic cache, idempotency keys, and versioned prompt registry with sticky A/B traffic splits.
- **Control Plane, Ingest & Alerts**: Multi-tenant RBAC admin API, envelope-encrypted provider credentials, append-only audit log, Redpanda-to-ClickHouse ingest worker, and alert rule engine.
- **Evals & SDK**: Dataset CSV/JSONL import, LLM-judge calibration, A/B confidence intervals, CI gate CLI, and `meridian-sdk`.
- **Dashboard & Infra**: Next.js TypeScript UI, Docker Compose stack, Helm chart, Terraform, Locust load tests, and GitHub Actions CI.
