from __future__ import annotations

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from meridian_common.errors import MeridianError
from meridian_common.schemas import (
    ChatRequest,
    ChatResponse,
    EmbedRequest,
    EmbedResponse,
    ModelInfo,
    ModelListResponse,
)
from meridian_gateway.pipeline.context import RequestContext
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

router = APIRouter()


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request) -> dict[str, object]:
    registry = request.app.state.registry
    report = await registry.health_report()
    return {"status": "ready", "plugins": len(report)}


@router.get("/metrics")
async def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@router.get("/v1/models", response_model=ModelListResponse)
async def list_models(request: Request) -> ModelListResponse:
    verifier = request.app.state.verifier
    key_record = await verifier.verify(request.headers.get("authorization"))

    models: list[ModelInfo] = []
    for alias in sorted(key_record.routing_policies.keys()):
        models.append(ModelInfo(id=alias, owned_by="meridian-alias"))

    defaults = [
        ("gpt-4o", "openai"),
        ("gpt-4o-mini", "openai"),
        ("claude-3-5-sonnet-20241022", "anthropic"),
        ("gemini-2.0-flash", "gemini"),
        ("llama3.2", "ollama"),
        ("fake-smart", "fake"),
        ("fake-fast", "fake"),
    ]
    allow = set(key_record.model_allowlist or [])
    for mid, owner in defaults:
        if allow and mid not in allow:
            continue
        models.append(ModelInfo(id=mid, owned_by=owner))
    return ModelListResponse(data=models)


@router.post("/v1/chat/completions", response_model=None)
async def chat_completions(body: ChatRequest, request: Request) -> Response:
    settings = request.app.state.settings
    raw_len = int(request.headers.get("content-length") or 0)
    if raw_len > settings.max_request_bytes:
        raise MeridianError(
            "request_too_large",
            f"Request payload ({raw_len} bytes) exceeds limit ({settings.max_request_bytes})",
        )

    ctx = RequestContext(
        auth_header=request.headers.get("authorization"),
        route_override=request.headers.get("x-meridian-route"),
        prompt_header=request.headers.get("x-meridian-prompt"),
        end_user=request.headers.get("x-meridian-user", ""),
        cache_directive=request.headers.get("x-meridian-cache", ""),
        idempotency_key=request.headers.get("idempotency-key"),
        parent_span_id=request.headers.get("x-meridian-parent-span"),
        chat_request=body,
    )
    if hdr_trace := request.headers.get("x-meridian-trace-id"):
        ctx.trace_id = hdr_trace

    pipeline = request.app.state.pipeline
    await pipeline.handle_chat(ctx, request)

    if ctx.stream_response is not None:
        return ctx.stream_response  # type: ignore[no-any-return]

    assert isinstance(ctx.response, ChatResponse)
    headers = {
        "X-Meridian-Request-Id": ctx.request_id,
        "X-Meridian-Trace-Id": ctx.trace_id,
        "X-Meridian-Provider": ctx.selected_provider,
        "X-Meridian-Model": ctx.selected_model,
        "X-Meridian-Cache": ctx.cache_status,
        "X-Meridian-Cost-Usd": str(ctx.cost_usd),
    }
    return JSONResponse(content=ctx.response.model_dump(), headers=headers)


@router.post("/v1/embeddings", response_model=None)
async def embeddings(body: EmbedRequest, request: Request) -> Response:
    ctx = RequestContext(
        auth_header=request.headers.get("authorization"),
        route_override=request.headers.get("x-meridian-route"),
        end_user=request.headers.get("x-meridian-user", ""),
        embed_request=body,
    )
    pipeline = request.app.state.pipeline
    await pipeline.handle_embeddings(ctx)
    assert isinstance(ctx.response, EmbedResponse)
    return JSONResponse(
        content=ctx.response.model_dump(),
        headers={
            "X-Meridian-Request-Id": ctx.request_id,
            "X-Meridian-Provider": ctx.selected_provider,
            "X-Meridian-Model": ctx.selected_model,
            "X-Meridian-Cost-Usd": str(ctx.cost_usd),
        },
    )
