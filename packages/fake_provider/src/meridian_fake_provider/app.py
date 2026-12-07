from __future__ import annotations

import asyncio
import hashlib
import math
import random
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from meridian_common.schemas import (
    ChatMessage,
    ChatRequest,
    ChatResponse,
    Choice,
    Chunk,
    ChunkChoice,
    DeltaMessage,
    EmbeddingData,
    EmbedRequest,
    EmbedResponse,
    Usage,
)
from pydantic import BaseModel


@dataclass
class FakeProviderConfig:
    latency_ms: float = 5.0
    error_rate: float = 0.0
    error_status: int = 503
    retry_after: str | None = None
    tokens_per_sec: float = 200.0
    fail_mid_stream: bool = False
    fixed_response: str | None = None
    down: bool = False


@dataclass
class FakeProviderStats:
    total_requests: int = 0
    chat_requests: int = 0
    embed_requests: int = 0
    active_streams: int = 0
    completed_streams: int = 0
    cancelled_streams: int = 0
    failed_requests: int = 0


class ConfigUpdate(BaseModel):
    latency_ms: float | None = None
    error_rate: float | None = None
    error_status: int | None = None
    retry_after: str | None = None
    tokens_per_sec: float | None = None
    fail_mid_stream: bool | None = None
    fixed_response: str | None = None
    down: bool | None = None


def deterministic_embedding(text: str, dims: int = 384) -> list[float]:
    """Generate a deterministic unit-norm 384-dim pseudo-embedding for tests."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    raw: list[float] = []
    for i in range(dims):
        byte = digest[i % len(digest)]
        val = ((byte ^ (i * 31 & 0xFF)) - 127.5) / 127.5
        raw.append(val)
    norm = math.sqrt(sum(v * v for v in raw)) or 1.0
    return [v / norm for v in raw]


def create_fake_provider_app(initial_config: FakeProviderConfig | None = None) -> FastAPI:
    app = FastAPI(title="Meridian Fake Provider", version="0.1.0")
    cfg = initial_config or FakeProviderConfig()
    stats = FakeProviderStats()
    app.state.config = cfg
    app.state.stats = stats
    rng = random.Random(42)  # noqa: S311

    @app.get("/health")
    async def health() -> dict[str, str]:
        if cfg.down:
            raise HTTPException(status_code=503, detail="fake provider marked down")
        return {"status": "ok"}

    @app.get("/_fake/stats")
    async def get_stats() -> dict[str, int]:
        return {
            "total_requests": stats.total_requests,
            "chat_requests": stats.chat_requests,
            "embed_requests": stats.embed_requests,
            "active_streams": stats.active_streams,
            "completed_streams": stats.completed_streams,
            "cancelled_streams": stats.cancelled_streams,
            "failed_requests": stats.failed_requests,
        }

    @app.post("/_fake/reset")
    async def reset_stats() -> dict[str, str]:
        stats.total_requests = 0
        stats.chat_requests = 0
        stats.embed_requests = 0
        stats.active_streams = 0
        stats.completed_streams = 0
        stats.cancelled_streams = 0
        stats.failed_requests = 0
        return {"status": "reset"}

    @app.post("/_fake/config")
    async def update_config(body: ConfigUpdate) -> dict[str, object]:
        for key, value in body.model_dump(exclude_none=True).items():
            setattr(cfg, key, value)
        return {
            "latency_ms": cfg.latency_ms,
            "error_rate": cfg.error_rate,
            "error_status": cfg.error_status,
            "tokens_per_sec": cfg.tokens_per_sec,
            "fail_mid_stream": cfg.fail_mid_stream,
            "down": cfg.down,
        }

    def _maybe_fail() -> Response | None:
        if cfg.down or (cfg.error_rate > 0 and rng.random() < cfg.error_rate):
            stats.failed_requests += 1
            headers = {"Retry-After": cfg.retry_after} if cfg.retry_after else {}
            return JSONResponse(
                status_code=cfg.error_status,
                content={
                    "error": {
                        "message": "Simulated fake provider failure",
                        "type": "server_error",
                        "code": "simulated_error",
                    }
                },
                headers=headers,
            )
        return None

    @app.post("/v1/chat/completions", response_model=None)
    async def chat_completions(req: ChatRequest, request: Request) -> Response:
        stats.total_requests += 1
        stats.chat_requests += 1

        if cfg.latency_ms > 0:
            await asyncio.sleep(cfg.latency_ms / 1000.0)

        err_resp = _maybe_fail()
        if err_resp is not None:
            return err_resp

        last_user = ""
        for m in reversed(req.messages):
            if m.role == "user":
                last_user = m.text_content()
                break

        reply_text = cfg.fixed_response or f"[fake:{req.model}] Echo: {last_user}"
        prompt_tokens = max(1, sum(len(m.text_content().split()) for m in req.messages))
        completion_tokens = max(1, len(reply_text.split()))
        if req.max_tokens is not None:
            words = reply_text.split()[: req.max_tokens]
            reply_text = " ".join(words)
            completion_tokens = max(1, len(words))

        if not req.stream:
            resp = ChatResponse(
                model=req.model,
                choices=[
                    Choice(
                        index=0,
                        message=ChatMessage(role="assistant", content=reply_text),
                        finish_reason="stop",
                    )
                ],
                usage=Usage(
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=prompt_tokens + completion_tokens,
                ),
            )
            return JSONResponse(content=resp.model_dump())

        chunk_id = f"chatcmpl-{uuid.uuid4().hex[:20]}"
        tokens = reply_text.split(" ")
        delay = 1.0 / max(1.0, cfg.tokens_per_sec)

        async def event_gen() -> AsyncIterator[str]:
            stats.active_streams += 1
            completed = False
            try:
                first_chunk = Chunk(
                    id=chunk_id,
                    model=req.model,
                    choices=[
                        ChunkChoice(
                            index=0, delta=DeltaMessage(role="assistant"), finish_reason=None
                        )
                    ],
                )
                yield f"data: {first_chunk.model_dump_json()}\n\n"

                for idx, tok in enumerate(tokens):
                    if await request.is_disconnected():
                        stats.cancelled_streams += 1
                        return
                    if cfg.fail_mid_stream and idx == max(1, len(tokens) // 2):
                        raise RuntimeError("Simulated mid-stream upstream failure")
                    await asyncio.sleep(delay)
                    piece = tok if idx == 0 else f" {tok}"
                    chunk = Chunk(
                        id=chunk_id,
                        model=req.model,
                        choices=[
                            ChunkChoice(
                                index=0,
                                delta=DeltaMessage(content=piece),
                                finish_reason=None,
                            )
                        ],
                    )
                    yield f"data: {chunk.model_dump_json()}\n\n"

                final_chunk = Chunk(
                    id=chunk_id,
                    model=req.model,
                    choices=[ChunkChoice(index=0, delta=DeltaMessage(), finish_reason="stop")],
                    usage=Usage(
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=prompt_tokens + completion_tokens,
                    ),
                )
                yield f"data: {final_chunk.model_dump_json()}\n\n"
                yield "data: [DONE]\n\n"
                completed = True
                stats.completed_streams += 1
            except asyncio.CancelledError:
                stats.cancelled_streams += 1
                raise
            finally:
                stats.active_streams = max(0, stats.active_streams - 1)
                if not completed and stats.cancelled_streams == 0:
                    stats.cancelled_streams += 1

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    @app.post("/v1/embeddings", response_model=None)
    async def embeddings(req: EmbedRequest) -> Response:
        stats.total_requests += 1
        stats.embed_requests += 1
        if cfg.latency_ms > 0:
            await asyncio.sleep(cfg.latency_ms / 1000.0)
        err_resp = _maybe_fail()
        if err_resp is not None:
            return err_resp

        inputs = [req.input] if isinstance(req.input, str) else req.input
        dims = req.dimensions or 384
        data = [
            EmbeddingData(index=i, embedding=deterministic_embedding(text, dims=dims))
            for i, text in enumerate(inputs)
        ]
        prompt_tokens = sum(max(1, len(t.split())) for t in inputs)
        resp = EmbedResponse(
            data=data,
            model=req.model,
            usage=Usage(
                prompt_tokens=prompt_tokens,
                completion_tokens=0,
                total_tokens=prompt_tokens,
            ),
        )
        return JSONResponse(content=resp.model_dump())

    @app.get("/healthz")
    async def healthz() -> dict[str, int]:
        return {"ts": int(time.time())}

    return app


app = create_fake_provider_app()
