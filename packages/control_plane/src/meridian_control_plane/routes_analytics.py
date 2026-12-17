from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from meridian_ingest import AnalyticsStore
from pydantic import BaseModel

from meridian_control_plane.rbac import ActorContext, require_permission

router = APIRouter(prefix="/analytics/v1", tags=["analytics"])


class IngestBatchReq(BaseModel):
    topic: str
    events: list[dict[str, Any]]


@router.post("/ingest")
async def analytics_ingest(body: IngestBatchReq, request: Request) -> dict[str, int]:
    worker = request.app.state.ingest_worker
    await worker.handle_batch(body.topic, body.events)
    return {"ingested": len(body.events)}


def _store(request: Request) -> AnalyticsStore:
    return request.app.state.analytics  # type: ignore[no-any-return]


@router.get("/summary")
async def analytics_summary(
    request: Request,
    project_id: str | None = Query(default=None),
    prompt_version: int | None = Query(default=None),
    connection_id: str | None = Query(default=None),
    _actor: ActorContext = Depends(require_permission("read")),
) -> dict[str, Any]:
    return _store(request).query_summary(
        project_id=project_id,
        prompt_version=prompt_version,
        connection_id=connection_id,
    )


@router.get("/requests")
async def analytics_requests(
    request: Request,
    project_id: str | None = Query(default=None),
    model: str | None = Query(default=None),
    status_code: int | None = Query(default=None),
    end_user: str | None = Query(default=None),
    request_id: str | None = Query(default=None),
    connection_id: str | None = Query(default=None),
    limit: int = Query(default=50, le=200),
    offset: int = Query(default=0, ge=0),
    _actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    return _store(request).query_requests(
        project_id=project_id,
        model=model,
        status_code=status_code,
        end_user=end_user,
        request_id=request_id,
        connection_id=connection_id,
        limit=limit,
        offset=offset,
    )


@router.get("/traces/{trace_id}")
async def analytics_trace(
    trace_id: str,
    request: Request,
    project_id: str | None = Query(default=None),
    _actor: ActorContext = Depends(require_permission("read")),
) -> dict[str, Any]:
    return _store(request).query_trace(trace_id, project_id=project_id)


@router.get("/cache")
async def analytics_cache(
    request: Request,
    _actor: ActorContext = Depends(require_permission("read")),
) -> dict[str, Any]:
    cache = getattr(request.app.state, "cache", None)
    if cache is not None:
        return cache.stats()  # type: ignore[no-any-return]
    summary = _store(request).query_summary()
    return {
        "hits": int(summary["total_requests"] * summary["cache_hit_rate"]),
        "misses": int(summary["total_requests"] * (1.0 - summary["cache_hit_rate"])),
        "hit_rate": summary["cache_hit_rate"],
        "estimated_savings_usd": 0.0,
    }
