from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from meridian_evals.runner import EvalService

router = APIRouter(prefix="/eval/v1", tags=["evals"])


class CreateDatasetReq(BaseModel):
    project_id: str
    name: str
    version: int = 1


class AddItemsReq(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)
    raw_content: str | None = None
    format: str | None = None  # csv | jsonl


class StartEvalRunReq(BaseModel):
    project_id: str
    dataset_id: str
    target: dict[str, Any]
    evaluators: list[str] = Field(default_factory=lambda: ["exact_match"])


class GateReq(BaseModel):
    run_id: str
    min_score: float = 0.8
    baseline_run_id: str | None = None
    max_regression: float = 0.05


class CalibrationReq(BaseModel):
    dataset_id: str
    run_id: str
    evaluator: str = "llm_judge"


def _svc(request: Request) -> EvalService:
    svc = getattr(request.app.state, "eval_service", None)
    if svc is None:
        svc = EvalService(request.app.state.db, request.app.state.registry)
        request.app.state.eval_service = svc
    return svc  # type: ignore[no-any-return]


@router.post("/datasets")
async def create_dataset(body: CreateDatasetReq, request: Request) -> dict[str, Any]:
    ds = await _svc(request).create_dataset(body.project_id, body.name, body.version)
    return {"id": ds.id, "name": ds.name, "version": ds.version}


@router.post("/datasets/{dataset_id}/items")
async def add_dataset_items(
    dataset_id: str, body: AddItemsReq, request: Request
) -> dict[str, int]:
    svc = _svc(request)
    if body.raw_content and body.format:
        count = await svc.import_csv_or_jsonl(dataset_id, body.raw_content, body.format)
    else:
        count = await svc.add_items(dataset_id, body.items)
    return {"added": count}


@router.post("/runs")
async def start_run(body: StartEvalRunReq, request: Request) -> dict[str, Any]:
    run = await _svc(request).run_eval(
        project_id=body.project_id,
        dataset_id=body.dataset_id,
        target=body.target,
        evaluators=body.evaluators,
    )
    return {
        "id": run.id,
        "status": run.status,
        "summary": run.summary,
        "cost_usd": float(run.cost_usd),
    }


@router.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request) -> dict[str, Any]:
    res = await _svc(request).get_run(run_id)
    if res is None:
        raise HTTPException(status_code=404, detail="Eval run not found")
    run, scores = res
    return {
        "id": run.id,
        "status": run.status,
        "summary": run.summary,
        "cost_usd": float(run.cost_usd),
        "scores": [
            {
                "item_id": s.item_id,
                "evaluator": s.evaluator,
                "score": s.score,
                "detail": s.detail,
            }
            for s in scores
        ],
    }


@router.post("/gate")
async def eval_gate(body: GateReq, request: Request) -> dict[str, Any]:
    return await _svc(request).check_gate(
        run_id=body.run_id,
        min_score=body.min_score,
        baseline_run_id=body.baseline_run_id,
        max_regression=body.max_regression,
    )


@router.post("/calibration")
async def eval_calibration(body: CalibrationReq, request: Request) -> dict[str, Any]:
    return await _svc(request).calibrate_judge(body.dataset_id, body.run_id, body.evaluator)
