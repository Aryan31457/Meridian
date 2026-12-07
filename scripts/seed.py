from __future__ import annotations

import asyncio
import json
from pathlib import Path

from meridian_common.crypto import EnvelopeCrypto
from meridian_common.db import DatabaseManager
from meridian_common.settings import MeridianSettings
from meridian_control_plane.repository import ControlPlaneRepository
from meridian_evals.runner import EvalService
from meridian_plugins.registry import PluginRegistry


async def seed() -> None:
    cfg = MeridianSettings()
    db = DatabaseManager(cfg.database_url)
    await db.create_schema()
    repo = ControlPlaneRepository(db, EnvelopeCrypto(cfg.master_key))

    org = await repo.create_org("Meridian Demo Org", actor="seed")
    proj = await repo.create_project(org.id, "demo-app", actor="seed")
    key_rec, raw_key = await repo.create_api_key(proj.id, name="demo-dev-key", actor="seed")

    await repo.upsert_routing_policy(
        proj.id,
        "smart",
        "priority",
        [
            {"provider": "fake", "model": "fake-smart", "priority": 0},
            {"provider": "fake", "model": "fake-fast", "priority": 1},
        ],
        {"max_attempts": 2, "base_delay_ms": 20},
        actor="seed",
    )
    await repo.upsert_routing_policy(
        proj.id,
        "fast",
        "cost",
        [{"provider": "fake", "model": "fake-fast", "priority": 0, "input_cost_per_1m": 0.1}],
        actor="seed",
    )
    await repo.upsert_rate_limit(
        "project", proj.id, rpm=600, tpm=500_000, max_concurrency=50, fail_mode="open", actor="seed"
    )
    await repo.upsert_budget("project", proj.id, "month", 100.0, actor="seed")
    await repo.upsert_guardrail_policy(
        proj.id,
        [
            {"name": "pii_redactor", "stage": "pre_request", "config": {"mode": "redact"}},
            {"name": "secret_scanner", "stage": "pre_request", "config": {"mode": "block"}},
            {"name": "prompt_injection", "stage": "pre_request", "config": {"threshold": 0.65}},
        ],
        actor="seed",
    )
    await repo.create_prompt_version(
        proj.id,
        "support-bot",
        [{"role": "system", "content": "You are a helpful {{tier}} assistant."}],
        {"required": ["tier"], "properties": {"tier": {"type": "string"}}},
        actor="seed",
    )

    reg = PluginRegistry()
    reg.register_builtins()
    eval_svc = EvalService(db, reg)
    ds = await eval_svc.create_dataset(proj.id, "qa-baseline", version=1)
    qa_path = Path(__file__).resolve().parent.parent / "datasets" / "eval_qa.jsonl"  # noqa: ASYNC240
    if qa_path.exists():
        await eval_svc.import_csv_or_jsonl(ds.id, qa_path.read_text(encoding="utf-8"), "jsonl")

    summary = {
        "org_id": org.id,
        "project_id": proj.id,
        "api_key_id": key_rec.id,
        "api_key": raw_key,
        "dataset_id": ds.id,
    }
    print(json.dumps(summary, indent=2))
    await db.close()


if __name__ == "__main__":
    asyncio.run(seed())
