from __future__ import annotations

from meridian_common.plugins import (
    EvalItem,
    Evaluator,
    Guardrail,
    GuardrailAction,
    GuardrailContext,
    Provider,
    ProviderHealthSnapshot,
    RouterStrategy,
    Score,
    TargetCandidate,
)
from meridian_common.schemas import ChatMessage, ChatRequest, ChatResponse, Credentials


async def assert_provider_contract(provider: Provider, creds: Credentials, model: str) -> None:
    """Shared contract test suite every Provider plugin must pass."""
    assert provider.manifest.kind == "provider"
    await provider.setup({})
    assert await provider.health_check() is True

    req = ChatRequest(
        model=model,
        messages=[ChatMessage(role="user", content="Contract test ping")],
        max_tokens=32,
    )
    tokens = provider.count_tokens(req)
    assert tokens > 0

    resp = await provider.chat(req, creds)
    assert isinstance(resp, ChatResponse)
    assert len(resp.choices) >= 1
    assert resp.usage.total_tokens >= 0

    chunks = [chunk async for chunk in provider.chat_stream(req, creds)]
    assert len(chunks) >= 1

    cls = provider.classify_error(RuntimeError("boom"))
    assert cls.status_code >= 400
    await provider.teardown()


async def assert_guardrail_contract(guardrail: Guardrail) -> None:
    """Shared contract test suite every Guardrail plugin must pass."""
    assert guardrail.manifest.kind == "guardrail"
    assert guardrail.stage in ("pre_request", "post_response")
    assert guardrail.timeout_ms > 0
    await guardrail.setup({})
    assert await guardrail.health_check() is True
    ctx = GuardrailContext(
        project_id="proj-contract",
        request_id="req-contract",
        stage=guardrail.stage,
        request=ChatRequest(
            model="fake-fast",
            messages=[ChatMessage(role="user", content="Hello world")],
        ),
    )
    result = await guardrail.check(ctx)
    assert isinstance(result, GuardrailAction)
    assert result.action in ("allow", "redact", "mask", "block")
    await guardrail.teardown()


async def assert_evaluator_contract(evaluator: Evaluator) -> None:
    """Shared contract test suite every Evaluator plugin must pass."""
    assert evaluator.manifest.kind == "evaluator"
    await evaluator.setup({})
    assert await evaluator.health_check() is True
    item = EvalItem(id="item-1", input={"q": "2+2"}, expected="4", rubric="Must be 4")
    score = await evaluator.score(item, "4")
    assert isinstance(score, Score)
    assert 0.0 <= score.score <= 1.0
    await evaluator.teardown()


async def assert_router_strategy_contract(strategy: RouterStrategy) -> None:
    """Shared contract test suite every RouterStrategy plugin must pass."""
    assert strategy.manifest.kind == "router"
    targets = [
        TargetCandidate(provider="fake", model="fake-fast", priority=1, input_cost_per_1m=0.1),
        TargetCandidate(provider="fake", model="fake-smart", priority=0, input_cost_per_1m=1.0),
    ]
    health = {
        ("fake", "fake-fast"): ProviderHealthSnapshot(
            "fake", "fake-fast", ewma_latency_ms=20.0, sample_count=5
        ),
        ("fake", "fake-smart"): ProviderHealthSnapshot(
            "fake", "fake-smart", ewma_latency_ms=150.0, sample_count=5
        ),
    }
    ordered = strategy.order(targets, health)
    assert len(ordered) == len(targets)
    assert set((t.provider, t.model) for t in ordered) == set(
        (t.provider, t.model) for t in targets
    )
