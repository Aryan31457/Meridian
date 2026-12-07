from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from meridian_common.crypto import generate_api_key
from meridian_common.db import DatabaseManager
from meridian_common.plugins import GuardrailContext
from meridian_common.schemas import ChatMessage, ChatRequest
from meridian_common.settings import MeridianSettings
from meridian_control_plane.app import create_control_plane_app
from meridian_evals.runner import EvalService, LiveTrafficSampler
from meridian_fake_provider import create_fake_provider_app
from meridian_gateway.app import create_gateway_app
from meridian_gateway.auth.verifier import InMemoryKeyStore, KeyRecord
from meridian_gateway.cache.semantic import compute_text_embedding, cosine_sim
from meridian_plugins.providers.fake import FakeProvider
from meridian_plugins.registry import PluginRegistry
from meridian_sdk import AsyncMeridianClient, trace_span


async def test_eval_runs_calibration_and_ci_gate() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_schema()
    reg = PluginRegistry()
    reg.register_builtins()

    # Deterministic target caller simulating prompt V1 (accurate) vs prompt V2 (regressed)
    async def mock_caller(target: dict[str, Any], item_input: dict[str, Any]) -> tuple[str, float]:
        q = str(item_input.get("prompt", ""))
        if target.get("prompt_ref") == "v2_bad":
            return "I am not sure", 0.001
        if "2 + 2" in q:
            return "4", 0.001
        if "France" in q:
            return "Paris", 0.001
        return "404", 0.001

    svc = EvalService(db, reg, target_caller=mock_caller)
    ds = await svc.create_dataset("proj-1", "qa")
    await svc.add_items(
        ds.id,
        [
            {"input": {"prompt": "What is 2 + 2?"}, "expected": "4", "human_label": 1.0},
            {"input": {"prompt": "Capital of France?"}, "expected": "Paris", "human_label": 1.0},
            {"input": {"prompt": "HTTP Not Found?"}, "expected": "404", "human_label": 1.0},
        ],
    )

    good_run = await svc.run_eval(
        project_id="proj-1",
        dataset_id=ds.id,
        target={"model": "fake-fast", "prompt_ref": "v1_good"},
        evaluators=["exact_match", "llm_judge"],
    )
    gate_pass = await svc.check_gate(run_id=good_run.id, min_score=0.9)
    assert gate_pass["passed"] is True

    bad_run = await svc.run_eval(
        project_id="proj-1",
        dataset_id=ds.id,
        target={"model": "fake-fast", "prompt_ref": "v2_bad"},
        evaluators=["exact_match", "llm_judge"],
    )
    gate_fail = await svc.check_gate(
        run_id=bad_run.id,
        min_score=0.8,
        baseline_run_id=good_run.id,
        max_regression=0.05,
    )
    assert gate_fail["passed"] is False
    assert len(gate_fail["reasons"]) >= 1

    cal = await svc.calibrate_judge(ds.id, good_run.id, evaluator="llm_judge")
    assert cal["samples"] == 3
    assert cal["binary_agreement"] >= 0.66
    await db.close()


async def test_eval_api_and_python_sdk_agent_tracing() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_schema()
    settings = MeridianSettings(admin_token="tok")

    fake_app = create_fake_provider_app()
    fake_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=fake_app), base_url="http://fake.local"
    )
    reg = PluginRegistry()
    reg.register_builtins()
    reg.register(FakeProvider(client=fake_client))

    raw_key, prefix, key_hash = generate_api_key()
    ks = InMemoryKeyStore()
    ks.add(
        KeyRecord(
            key_id="k-sdk", project_id="p-sdk", org_id="o1", prefix=prefix, key_hash=key_hash
        )
    )

    gw_app = create_gateway_app(settings=settings, registry=reg, key_store=ks)
    cp_app = create_control_plane_app(settings=settings, db=db, registry=reg)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=gw_app), base_url="http://gw.local"
    ) as gw_http:
        sdk = AsyncMeridianClient(
            api_key=raw_key,
            gateway_url="http://gw.local",
            control_plane_url="http://cp.local",
            admin_token="tok",
            client=gw_http,
        )
        with trace_span() as (trace_id, _span_id):
            r1 = await sdk.chat(
                model="fake-fast",
                messages=[{"role": "user", "content": "step 1"}],
            )
            r2 = await sdk.chat(
                model="fake-fast",
                messages=[{"role": "user", "content": "step 2"}],
            )
        assert r1["choices"][0]["message"]["content"]
        assert r2["choices"][0]["message"]["content"]
        await gw_app.state.emitter.flush_now()
        events = [
            ev
            for topic, ev in gw_app.state.emitter.recent_events
            if topic == "meridian.requests" and ev.get("trace_id") == trace_id
        ]
        assert len(events) == 2

    # Verify /eval/v1/datasets & /items CSV import on control plane
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=cp_app), base_url="http://cp.local"
    ) as cp_http:
        ds = (
            await cp_http.post(
                "/eval/v1/datasets",
                json={"project_id": "p-sdk", "name": "csv-set"},
            )
        ).json()
        added = (
            await cp_http.post(
                f"/eval/v1/datasets/{ds['id']}/items",
                json={
                    "format": "csv",
                    "raw_content": "prompt,expected,human_label\nHello,Hi,1.0\n",
                },
            )
        ).json()
        assert added["added"] == 1

    # Live sampler drift check
    sampler = LiveTrafficSampler(reg, sample_rate=1.0, drift_threshold=0.8)
    for _ in range(6):
        await sampler.maybe_score("exact expected answer", "completely unrelated output")
    assert sampler.is_drifting() is True

    await fake_client.aclose()
    await db.close()


async def test_datasets_cache_false_hit_and_guardrail_metrics() -> None:
    root = Path(__file__).resolve().parents[3]  # noqa: ASYNC240
    pairs_path = root / "datasets" / "cache_safety_pairs.jsonl"
    false_hits = 0
    negatives = 0
    for line in pairs_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        sim = cosine_sim(
            compute_text_embedding(row["prompt_a"]),
            compute_text_embedding(row["prompt_b"]),
        )
        if not row["same_intent"]:
            negatives += 1
            if sim >= 0.92:
                false_hits += 1
    assert negatives > 0
    assert (false_hits / negatives) <= 0.02

    # Guardrail benchmark recall check
    reg = PluginRegistry()
    reg.register_builtins()
    guard_path = root / "datasets" / "guardrail_benchmark.jsonl"
    tp = 0
    positives = 0
    fp = 0
    for line in guard_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        req = ChatRequest(
            model="fake-fast", messages=[ChatMessage(role="user", content=row["text"])]
        )
        ctx = GuardrailContext(project_id="p", request_id="r", stage="pre_request", request=req)
        triggered = False
        for gname in ("pii_redactor", "secret_scanner", "prompt_injection"):
            g = reg.get_guardrail(gname)
            assert g is not None
            act = await g.check(ctx)
            if act.action != "allow":
                triggered = True
        if row["label"] != "benign":
            positives += 1
            if triggered:
                tp += 1
        elif triggered:
            fp += 1
    assert positives > 0
    assert tp == positives
    assert fp == 0
