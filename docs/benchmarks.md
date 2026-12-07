# Benchmarks & Methodology

All benchmarks use `meridian-fake-provider` so results measure Meridian's gateway overhead without external network variance.

## Running Benchmarks

```bash
# Start fake provider and gateway
uvicorn meridian_fake_provider.app:app --port 9100
uvicorn meridian_gateway.app:app --port 8000 --workers 2

# Run Locust headless benchmark
make bench
```

## Safety & Accuracy Benchmarks (Verified in CI)

- **Semantic Cache Safety (`datasets/cache_safety_pairs.jsonl`)**: Verified false-hit rate <= 2% across negative pairs at threshold `0.92`.
- **Guardrail Detection (`datasets/guardrail_benchmark.jsonl`)**: Verified 100% recall on labeled PII, leaked API keys, and prompt-injection samples with 0% false positives on benign prompts.
- **Outage Failover (`packages/gateway/tests/test_resilience.py`)**: Verified 25/25 (100%) request success via automatic fallback and circuit breaking when primary provider fails mid-traffic.
