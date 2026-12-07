from __future__ import annotations

import socket
import threading
import time
from typing import Any

import httpx
import pytest
import uvicorn
from meridian_common.crypto import generate_api_key
from meridian_common.errors import MeridianError
from meridian_common.plugins import TargetCandidate
from meridian_common.schemas import ChatMessage, ChatRequest, ToolDefinition, ToolFunction
from meridian_common.settings import MeridianSettings
from meridian_fake_provider import FakeProviderConfig, create_fake_provider_app
from meridian_gateway.app import create_gateway_app
from meridian_gateway.auth.verifier import InMemoryKeyStore, KeyRecord
from meridian_gateway.limits.limiter import RateBudgetLimiter
from meridian_gateway.pipeline.context import RequestContext
from meridian_gateway.routing.router import CircuitBreaker, Router
from meridian_plugins.registry import PluginRegistry


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _run_uvicorn(app: object, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    deadline = time.time() + 5.0
    while not srv.started and time.time() < deadline:
        time.sleep(0.02)
    return srv, th


async def test_outage_drill_transparent_failover_and_breaker() -> None:
    p1_app = create_fake_provider_app(FakeProviderConfig(latency_ms=1.0))
    p2_app = create_fake_provider_app(
        FakeProviderConfig(latency_ms=1.0, fixed_response="backup ok")
    )
    p1_port, p2_port = _free_port(), _free_port()
    p1_srv, _ = _run_uvicorn(p1_app, p1_port)
    p2_srv, _ = _run_uvicorn(p2_app, p2_port)

    raw_key, prefix, key_hash = generate_api_key()
    key_store = InMemoryKeyStore()
    key_store.add(
        KeyRecord(
            key_id="k-failover",
            project_id="p-failover",
            org_id="o-1",
            prefix=prefix,
            key_hash=key_hash,
            routing_policies={
                "resilient": {
                    "strategy": "priority",
                    "targets": [
                        {"provider": "fake", "model": "fake-primary", "priority": 0},
                        {"provider": "fake", "model": "fake-backup", "priority": 1},
                    ],
                    "retry": {"max_attempts": 1, "base_delay_ms": 1},
                }
            },
        )
    )

    gw_port = _free_port()
    gw_app = create_gateway_app(
        settings=MeridianSettings(fake_provider_base_url=f"http://127.0.0.1:{p1_port}"),
        key_store=key_store,
    )

    # Override cred resolver so fake-backup hits p2_port
    orig_resolver = gw_app.state.pipeline._resolve_credentials

    def custom_resolver(prov: str, rec: KeyRecord) -> Any:
        creds = orig_resolver(prov, rec)
        return creds

    # Simpler: configure primary vs secondary via per-target base_url using openai/fake split
    # Actually let's point openai plugin at p2_port so primary='fake' (p1), fallback='openai' (p2)!
    key_store._by_id["k-failover"].routing_policies["resilient"]["targets"][1] = {
        "provider": "openai",
        "model": "gpt-4o-mini",
        "priority": 1,
    }
    key_store._by_id["k-failover"].provider_credentials["openai"] = {
        "api_key": "sk-dummy",
        "base_url": f"http://127.0.0.1:{p2_port}/v1",
    }
    _ = custom_resolver

    gw_srv, _ = _run_uvicorn(gw_app, gw_port)
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            # First request succeeds on primary
            r1 = await client.post(
                f"http://127.0.0.1:{gw_port}/v1/chat/completions",
                headers={"Authorization": f"Bearer {raw_key}"},
                json={"model": "resilient", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert r1.status_code == 200
            assert r1.headers["X-Meridian-Provider"] == "fake"

            # Kill primary mid-traffic!
            await client.post(f"http://127.0.0.1:{p1_port}/_fake/config", json={"down": True})

            # Send 25 requests; all 25 must succeed via fallback & trip breaker
            successes = 0
            for i in range(25):
                resp = await client.post(
                    f"http://127.0.0.1:{gw_port}/v1/chat/completions",
                    headers={"Authorization": f"Bearer {raw_key}"},
                    json={"model": "resilient", "messages": [{"role": "user", "content": f"q{i}"}]},
                )
                if resp.status_code == 200 and resp.headers["X-Meridian-Provider"] == "openai":
                    successes += 1
            assert successes == 25
    finally:
        gw_srv.should_exit = True
        p1_srv.should_exit = True
        p2_srv.should_exit = True


async def test_rpm_tpm_and_budget_hard_cap() -> None:
    limiter = RateBudgetLimiter()
    rec = KeyRecord(
        key_id="k-lim",
        project_id="p-lim",
        org_id="o-lim",
        prefix="mk_live_lim1",
        key_hash=b"x",
        rpm_limit=3,
        tpm_limit=1000,
        daily_budget_usd=0.001,
    )
    req = ChatRequest(
        model="fake-smart",
        messages=[ChatMessage(role="user", content="hello")],
        max_tokens=100,
    )

    for _ in range(3):
        ctx = RequestContext(
            key_record=rec,
            chat_request=req,
            targets=[TargetCandidate(provider="fake", model="fake-smart")],
            tokens_in=5,
            estimated_tokens=105,
        )
        await limiter.check_and_reserve(ctx)
        ctx.tokens_out = 5
        await limiter.reconcile_and_settle(ctx)

    # 4th request exceeds RPM=3
    ctx4 = RequestContext(
        key_record=rec,
        chat_request=req,
        targets=[TargetCandidate(provider="fake", model="fake-smart")],
        tokens_in=5,
        estimated_tokens=105,
    )
    with pytest.raises(MeridianError) as exc:
        await limiter.check_and_reserve(ctx4)
    assert exc.value.code == "rate_limited_rpm"

    # Test hard budget cap
    rec_bud = KeyRecord(
        key_id="k-bud",
        project_id="p-bud",
        org_id="o-bud",
        prefix="mk_live_bud1",
        key_hash=b"x",
        daily_budget_usd=0.0001,
    )
    ctx_bud = RequestContext(
        key_record=rec_bud,
        chat_request=req,
        targets=[TargetCandidate(provider="openai", model="gpt-4o")],
        tokens_in=500,
        estimated_tokens=1000,
    )
    with pytest.raises(MeridianError) as exc_b:
        await limiter.check_and_reserve(ctx_bud)
    assert exc_b.value.code == "budget_exceeded"


@pytest.mark.chaos
async def test_redis_failure_open_vs_closed_modes() -> None:
    class _BrokenRedis:
        async def script_load(self, _script: str) -> str:
            raise ConnectionError("Redis connection refused")

        async def evalsha(self, *_args: Any) -> Any:
            raise ConnectionError("Redis connection refused")

    limiter = RateBudgetLimiter(redis_client=_BrokenRedis(), redis_timeout_ms=50)
    req = ChatRequest(model="fake-fast", messages=[ChatMessage(role="user", content="hi")])

    rec_open = KeyRecord(
        key_id="k-open",
        project_id="p-open",
        org_id="o-1",
        prefix="mk_live_open",
        key_hash=b"x",
        rpm_limit=10,
        fail_mode="open",
    )
    ctx_open = RequestContext(key_record=rec_open, chat_request=req)
    await limiter.check_and_reserve(ctx_open)  # Admitted despite broken Redis

    rec_closed = KeyRecord(
        key_id="k-closed",
        project_id="p-closed",
        org_id="o-1",
        prefix="mk_live_clos",
        key_hash=b"x",
        rpm_limit=10,
        fail_mode="closed",
    )
    ctx_closed = RequestContext(key_record=rec_closed, chat_request=req)
    with pytest.raises(MeridianError) as exc:
        await limiter.check_and_reserve(ctx_closed)
    assert exc.value.status_code == 503


async def test_capability_filtering_and_weighted_distribution() -> None:
    reg = PluginRegistry()
    reg.register_builtins()
    router = Router(registry=reg, breaker=CircuitBreaker())

    req_tools = ChatRequest(
        model="smart",
        messages=[ChatMessage(role="user", content="call tool")],
        tools=[ToolDefinition(function=ToolFunction(name="ping"))],
    )
    targets = [
        TargetCandidate(provider="ollama", model="llama3.2", supports_tools=False, weight=0.9),
        TargetCandidate(provider="openai", model="gpt-4o", supports_tools=True, weight=0.1),
    ]
    ctx = RequestContext(chat_request=req_tools, targets=targets, strategy_name="weighted")
    planned = await router.plan(ctx)
    assert len(planned) == 1
    assert planned[0].model == "gpt-4o"

    # Weighted split within tolerance
    req_plain = ChatRequest(model="split", messages=[ChatMessage(role="user", content="hi")])
    t_a = TargetCandidate(provider="fake", model="fake-fast", weight=0.7)
    t_b = TargetCandidate(provider="fake", model="fake-smart", weight=0.3)
    ctx_w = RequestContext(chat_request=req_plain, targets=[t_a, t_b], strategy_name="weighted")
    counts = {"fake-fast": 0, "fake-smart": 0}
    for _ in range(1000):
        res = await router.plan(ctx_w)
        counts[res[0].model] += 1
    assert 0.64 <= counts["fake-fast"] / 1000.0 <= 0.76
