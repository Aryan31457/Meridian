from __future__ import annotations

import csv
import io
import json
import math
import random
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
from meridian_common.db.models import Dataset, DatasetItem, EvalRun, EvalScore
from meridian_common.db.session import DatabaseManager
from meridian_common.plugins import EvalItem
from meridian_plugins.registry import PluginRegistry
from sqlalchemy import select

TargetCaller = Callable[[dict[str, Any], dict[str, Any]], Awaitable[tuple[str, float]]]


def pearson_correlation(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    den_x = math.sqrt(sum((x - mx) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - my) ** 2 for y in ys))
    if den_x == 0.0 or den_y == 0.0:
        return 0.0
    return round(num / (den_x * den_y), 4)


def compare_score_lists(scores_a: list[float], scores_b: list[float]) -> dict[str, Any]:
    """Compare two eval runs (A=baseline, B=candidate) with 95% confidence interval."""
    na, nb = len(scores_a), len(scores_b)
    if na == 0 or nb == 0:
        return {
            "mean_a": 0.0,
            "mean_b": 0.0,
            "delta": 0.0,
            "ci95_low": 0.0,
            "ci95_high": 0.0,
            "significant": False,
        }
    mean_a = sum(scores_a) / na
    mean_b = sum(scores_b) / nb
    var_a = sum((x - mean_a) ** 2 for x in scores_a) / max(1, na - 1)
    var_b = sum((x - mean_b) ** 2 for x in scores_b) / max(1, nb - 1)
    se = math.sqrt((var_a / na) + (var_b / nb))
    delta = mean_b - mean_a
    margin = 1.96 * se
    ci_low = delta - margin
    ci_high = delta + margin
    significant = (ci_low > 0.0) or (ci_high < 0.0)
    return {
        "mean_a": round(mean_a, 4),
        "mean_b": round(mean_b, 4),
        "delta": round(delta, 4),
        "ci95_low": round(ci_low, 4),
        "ci95_high": round(ci_high, 4),
        "significant": significant,
    }


class EvalService:
    """Executes dataset eval runs, LLM-judge calibration, CI gating, and live sampling."""

    def __init__(
        self,
        db: DatabaseManager,
        registry: PluginRegistry,
        *,
        gateway_base_url: str = "http://localhost:8000",
        gateway_api_key: str = "",
        target_caller: TargetCaller | None = None,
    ) -> None:
        self.db = db
        self.registry = registry
        self.gateway_base_url = gateway_base_url.rstrip("/")
        self.gateway_api_key = gateway_api_key
        self.target_caller = target_caller

    async def create_dataset(self, project_id: str, name: str, version: int = 1) -> Dataset:
        async with self.db.session() as sess:
            ds = Dataset(project_id=project_id, name=name, version=version)
            sess.add(ds)
            await sess.flush()
            return ds

    async def add_items(self, dataset_id: str, items: list[dict[str, Any]]) -> int:
        async with self.db.session() as sess:
            for item in items:
                sess.add(
                    DatasetItem(
                        dataset_id=dataset_id,
                        input=dict(item.get("input", {})),
                        expected=item.get("expected"),
                        rubric=item.get("rubric"),
                        human_label=item.get("human_label"),
                    )
                )
            return len(items)

    async def import_csv_or_jsonl(self, dataset_id: str, content: str, fmt: str) -> int:
        parsed: list[dict[str, Any]] = []
        if fmt == "jsonl":
            for line in content.splitlines():
                line = line.strip()
                if line:
                    parsed.append(json.loads(line))
        elif fmt == "csv":
            reader = csv.DictReader(io.StringIO(content))
            for row in reader:
                parsed.append(
                    {
                        "input": {"prompt": row.get("prompt", row.get("input", ""))},
                        "expected": row.get("expected"),
                        "rubric": row.get("rubric"),
                        "human_label": float(row["human_label"])
                        if row.get("human_label")
                        else None,
                    }
                )
        else:
            raise ValueError(f"Unsupported dataset format: {fmt}")
        return await self.add_items(dataset_id, parsed)

    async def _default_gateway_call(
        self, target: dict[str, Any], item_input: dict[str, Any]
    ) -> tuple[str, float]:
        prompt_text = str(item_input.get("prompt") or item_input.get("question") or item_input)
        headers: dict[str, str] = {}
        if self.gateway_api_key:
            headers["Authorization"] = f"Bearer {self.gateway_api_key}"
        if target.get("prompt_ref"):
            headers["X-Meridian-Prompt"] = str(target["prompt_ref"])
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{self.gateway_base_url}/v1/chat/completions",
                headers=headers,
                json={
                    "model": str(target.get("model", "fast")),
                    "messages": [{"role": "user", "content": prompt_text}],
                    "temperature": 0.0,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            text = str(data["choices"][0]["message"].get("content") or "")
            cost = float(resp.headers.get("X-Meridian-Cost-Usd", "0") or 0.0)
            return text, cost

    async def run_eval(
        self,
        *,
        project_id: str,
        dataset_id: str,
        target: dict[str, Any],
        evaluators: list[str],
    ) -> EvalRun:
        async with self.db.session() as sess:
            items = list(
                (
                    await sess.execute(
                        select(DatasetItem).where(DatasetItem.dataset_id == dataset_id)
                    )
                )
                .scalars()
                .all()
            )
            run = EvalRun(
                project_id=project_id,
                dataset_id=dataset_id,
                target=target,
                evaluators=evaluators,
                status="running",
            )
            sess.add(run)
            await sess.flush()
            run_id = run.id

        caller = self.target_caller or self._default_gateway_call
        total_cost = 0.0
        scores_by_eval: dict[str, list[float]] = {ev: [] for ev in evaluators}
        rows_to_store: list[EvalScore] = []

        for item in items:
            output, call_cost = await caller(target, item.input)
            total_cost += call_cost
            eval_item = EvalItem(
                id=item.id,
                input=item.input,
                expected=item.expected,
                rubric=item.rubric,
            )
            for ev_name in evaluators:
                ev = self.registry.get_evaluator(ev_name)
                sc = await ev.score(eval_item, output)
                total_cost += sc.cost_usd
                scores_by_eval[ev_name].append(sc.score)
                rows_to_store.append(
                    EvalScore(
                        run_id=run_id,
                        item_id=item.id,
                        evaluator=ev_name,
                        score=sc.score,
                        detail={"reason": sc.reason, "passed": sc.passed},
                    )
                )

        summary: dict[str, Any] = {
            ev: {
                "mean": round(sum(vals) / len(vals), 4) if vals else 0.0,
                "count": len(vals),
            }
            for ev, vals in scores_by_eval.items()
        }
        all_means = [v["mean"] for v in summary.values()]
        summary["overall_mean"] = round(sum(all_means) / len(all_means), 4) if all_means else 0.0

        async with self.db.session() as sess:
            run_db = (await sess.execute(select(EvalRun).where(EvalRun.id == run_id))).scalar_one()
            for r in rows_to_store:
                sess.add(r)
            run_db.status = "completed"
            run_db.finished_at = datetime.now(UTC)
            run_db.cost_usd = Decimal(str(round(total_cost, 4)))
            run_db.summary = summary
            return run_db

    async def get_run(self, run_id: str) -> tuple[EvalRun, list[EvalScore]] | None:
        async with self.db.session() as sess:
            run = (
                await sess.execute(select(EvalRun).where(EvalRun.id == run_id))
            ).scalar_one_or_none()
            if run is None:
                return None
            scores = list(
                (await sess.execute(select(EvalScore).where(EvalScore.run_id == run_id)))
                .scalars()
                .all()
            )
            return run, scores

    async def compare_runs(
        self, run_a_id: str, run_b_id: str, evaluator: str | None = None
    ) -> dict[str, Any]:
        async with self.db.session() as sess:
            q_a = select(EvalScore).where(EvalScore.run_id == run_a_id)
            q_b = select(EvalScore).where(EvalScore.run_id == run_b_id)
            if evaluator:
                q_a = q_a.where(EvalScore.evaluator == evaluator)
                q_b = q_b.where(EvalScore.evaluator == evaluator)
            sa = [float(r.score) for r in (await sess.execute(q_a)).scalars().all()]
            sb = [float(r.score) for r in (await sess.execute(q_b)).scalars().all()]
            return compare_score_lists(sa, sb)

    async def calibrate_judge(
        self, dataset_id: str, run_id: str, evaluator: str = "llm_judge"
    ) -> dict[str, Any]:
        async with self.db.session() as sess:
            items = {
                i.id: i
                for i in (
                    await sess.execute(
                        select(DatasetItem).where(DatasetItem.dataset_id == dataset_id)
                    )
                )
                .scalars()
                .all()
                if i.human_label is not None
            }
            scores = (
                await sess.execute(
                    select(EvalScore).where(
                        EvalScore.run_id == run_id, EvalScore.evaluator == evaluator
                    )
                )
            ).scalars().all()

        human_vals: list[float] = []
        judge_vals: list[float] = []
        agreements = 0
        for s in scores:
            item = items.get(s.item_id)
            if item is None or item.human_label is None:
                continue
            h = float(item.human_label)
            j = float(s.score)
            human_vals.append(h)
            judge_vals.append(j)
            if (h >= 0.7) == (j >= 0.7):
                agreements += 1

        n = len(human_vals)
        corr = pearson_correlation(human_vals, judge_vals)
        mae = (
            round(sum(abs(h - j) for h, j in zip(human_vals, judge_vals, strict=True)) / n, 4)
            if n
            else 0.0
        )
        return {
            "samples": n,
            "pearson_r": corr,
            "mae": mae,
            "binary_agreement": round(agreements / n, 4) if n else 0.0,
        }

    async def check_gate(
        self,
        *,
        run_id: str,
        min_score: float = 0.8,
        baseline_run_id: str | None = None,
        max_regression: float = 0.05,
    ) -> dict[str, Any]:
        res = await self.get_run(run_id)
        if res is None:
            return {"passed": False, "reasons": [f"Run {run_id} not found"]}
        run, _ = res
        overall = float(run.summary.get("overall_mean", 0.0))
        reasons: list[str] = []
        if overall < min_score:
            reasons.append(f"Overall score {overall:.4f} < threshold {min_score:.4f}")

        comparison: dict[str, Any] | None = None
        if baseline_run_id:
            comparison = await self.compare_runs(baseline_run_id, run_id)
            delta = float(comparison["delta"])
            if delta < -max_regression:
                reasons.append(
                    f"Regression {delta:.4f} exceeds max_regression {-max_regression:.4f}"
                )

        return {
            "passed": len(reasons) == 0,
            "overall_mean": overall,
            "reasons": reasons,
            "comparison": comparison,
        }


class LiveTrafficSampler:
    """Samples a fraction of live requests for continuous scoring and drift alerts."""

    def __init__(
        self,
        registry: PluginRegistry,
        *,
        sample_rate: float = 0.05,
        drift_threshold: float = 0.6,
    ) -> None:
        self.registry = registry
        self.sample_rate = sample_rate
        self.drift_threshold = drift_threshold
        self._rng = random.Random(7)  # noqa: S311
        self.recent_scores: list[float] = []

    async def maybe_score(
        self, prompt_text: str, output_text: str, evaluator_name: str = "similarity"
    ) -> float | None:
        if self._rng.random() > self.sample_rate:
            return None
        ev = self.registry.get_evaluator(evaluator_name)
        sc = await ev.score(
            EvalItem(id="live", input={"prompt": prompt_text}, expected=prompt_text),
            output_text,
        )
        self.recent_scores.append(sc.score)
        if len(self.recent_scores) > 200:
            self.recent_scores = self.recent_scores[-200:]
        return sc.score

    def is_drifting(self) -> bool:
        if len(self.recent_scores) < 5:
            return False
        return (sum(self.recent_scores) / len(self.recent_scores)) < self.drift_threshold
