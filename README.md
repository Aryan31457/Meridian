# Meridian: Open-Source LLM Control Plane

> Stripe-style control for LLM traffic: one OpenAI-compatible endpoint, every provider, full visibility, hard budgets, semantic caching, guardrails, and CI quality gates.

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/)
[![Next.js 15](https://img.shields.io/badge/dashboard-Next.js%2015-black.svg)](dashboard/)

## Architecture

```
Client app / OpenAI SDK / Meridian SDK
   │
   ▼
GATEWAY (FastAPI + httpx, :8000)
  ├─ Authenticate (prefix lookup + constant-time SHA-256 + revocation cache)
  ├─ Resolve Routing Policy & Versioned Prompt (sticky A/B split)
  ├─ Pre-Request Guardrails (PII redaction, secret scan, injection, blocklist; isolated timeouts)
  ├─ Rate Limit & Budget Check (Redis Lua token bucket + reserve-settle budgets)
  ├─ Exact & Semantic Cache (384-dim tenant-isolated pgvector/cosine lookup)
  ├─ Router (priority, cost, latency, weighted + circuit breaker + retries + hedging)
  ├─ Streaming SSE Proxy (TTFT, mid-stream token count, client-disconnect cancellation)
  └─ Non-blocking Event Emitter ──► Redpanda ──► Ingest Workers ──► ClickHouse
                                           ├──► Alert Engine ──► Slack / Email / Webhook
                                           └──► Eval Sampler ──► Postgres

CONTROL PLANE API (FastAPI, :8001) ──► Postgres (orgs, projects, keys, prompts, evals, audit_log)
DASHBOARD (Next.js + TypeScript, :3000) ──► Control Plane + Analytics API
```

## Quickstart (< 5 minutes)

### 1. Local Python Development

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e packages/common -e packages/plugins -e packages/fake_provider \
  -e packages/gateway -e packages/ingest -e packages/alerts \
  -e packages/evals -e packages/control_plane -e sdk

# Seed demo org, project, API key, routing policy, prompt, and eval dataset
python scripts/seed.py

# Start deterministic fake provider, gateway, and control plane
uvicorn meridian_fake_provider.app:app --port 9100 &
uvicorn meridian_gateway.app:app --port 8000 &
uvicorn meridian_control_plane.app:app --port 8001 &
```

### 2. Full Stack via Docker Compose

```bash
make up
make seed
```

Services:
- Gateway Data Plane: `http://localhost:8000`
- Control Plane & Analytics API: `http://localhost:8001`
- Next.js Dashboard: `http://localhost:3000`
- Prometheus: `http://localhost:9090` | Grafana: `http://localhost:3001`

### 3. Point Any Unmodified OpenAI SDK Client at Meridian

```python
from openai import OpenAI

client = OpenAI(api_key="<MERIDIAN_API_KEY>", base_url="http://localhost:8000/v1")
resp = client.chat.completions.create(
    model="fast",
    messages=[{"role": "user", "content": "Hello Meridian!"}],
)
print(resp.choices[0].message.content)
```

## Packages

| Package | Purpose |
| --- | --- |
| `packages/common` | OpenAI/Meridian schemas, error codes, plugin protocols, AES-GCM envelope crypto, SQLAlchemy models, cost math, telemetry |
| `packages/plugins` | Entry-point registry, contract suites, Providers (`openai`, `anthropic`, `gemini`, `ollama`, `fake`), Guardrails, Evaluators, Routers, Notifiers |
| `packages/fake_provider` | Deterministic LLM simulator with configurable latency, error rate, mid-stream failure, and cancellation counters |
| `packages/gateway` | OpenAI-compatible streaming/non-streaming gateway, Lua rate limits, reserve-settle budgets, circuit breaker, semantic cache |
| `packages/control_plane` | Multi-tenant Admin REST API, RBAC, append-only audit log, Analytics API |
| `packages/ingest` | Redpanda/Kafka consumers and ClickHouse batched ingest + DDL |
| `packages/alerts` | Rule evaluation with per-window deduplication and SSRF-safe notifiers |
| `packages/evals` | Eval datasets, LLM-judge calibration, A/B confidence intervals, live drift sampler, CI gate CLI |
| `sdk` | Thin typed `AsyncMeridianClient` and `trace_span` context manager |
| `dashboard` | Next.js + TypeScript + Tailwind + Recharts UI |

## Documentation

- [Design Document](docs/design-doc.md)
- [Architecture Decision Records](docs/adr/)
- [Plugin Author Guide](docs/plugin-guide.md)
- [Benchmarks & Methodology](docs/benchmarks.md)
- [Contributing Guide](CONTRIBUTING.md)

## Limitations & Roadmap

- v1 ships regex/Luhn PII and heuristic prompt-injection detectors; optional NER/classifier models can be plugged in via `meridian.plugins` entry points.
- Multimodal image/audio routing beyond OpenAI chat passthrough and managed SaaS billing are planned for v2.
