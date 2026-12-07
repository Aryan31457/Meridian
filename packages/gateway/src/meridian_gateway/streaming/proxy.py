from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable

from fastapi import Request
from fastapi.responses import StreamingResponse
from meridian_common.plugins import TargetCandidate
from meridian_common.schemas import Chunk, Credentials
from meridian_common.telemetry import ACTIVE_STREAMS, TTFT_MS
from meridian_common.tokens import count_text_tokens
from meridian_gateway.pipeline.context import RequestContext


class StreamTokenCounter:
    def __init__(self, model: str, initial_prompt_tokens: int) -> None:
        self.model = model
        self.prompt_tokens = initial_prompt_tokens
        self.completion_tokens = 0
        self.collected_text: list[str] = []

    def observe(self, chunk: Chunk) -> None:
        for choice in chunk.choices:
            if choice.delta.content:
                self.collected_text.append(choice.delta.content)
        if chunk.usage is not None:
            if chunk.usage.prompt_tokens > 0:
                self.prompt_tokens = chunk.usage.prompt_tokens
            if chunk.usage.completion_tokens > 0:
                self.completion_tokens = chunk.usage.completion_tokens

    def finalize_completion_tokens(self) -> int:
        if self.completion_tokens > 0:
            return self.completion_tokens
        full_text = "".join(self.collected_text)
        self.completion_tokens = count_text_tokens(full_text, model=self.model) if full_text else 0
        return self.completion_tokens


def _error_frame(exc: Exception, request_id: str) -> str:
    payload = {
        "error": {
            "message": str(exc),
            "type": "server_error",
            "code": "meridian_upstream_stream_error",
            "request_id": request_id,
        }
    }
    return f"data: {json.dumps(payload)}\n\n"


async def build_streaming_response(
    ctx: RequestContext,
    *,
    http_request: Request,
    stream_factory: Callable[[TargetCandidate, Credentials], AsyncIterator[Chunk]],
    target: TargetCandidate,
    creds: Credentials,
    idle_timeout_s: float = 30.0,
    on_settle: Callable[[RequestContext], Awaitable[None]],
) -> StreamingResponse:
    """Create an SSE StreamingResponse that tracks TTFT, tokens, and cancels upstream on drop."""
    counter = StreamTokenCounter(target.model, ctx.tokens_in)
    upstream_iter = stream_factory(target, creds)

    # Probe first chunk before returning StreamingResponse so pre-first-byte errors can fall back
    first_chunk: Chunk | None = None
    try:
        async with asyncio.timeout(idle_timeout_s):
            first_chunk = await upstream_iter.__anext__()
    except StopAsyncIteration:
        first_chunk = None
    except Exception:
        with contextlib.suppress(Exception):
            await upstream_iter.aclose()  # type: ignore[attr-defined]
        raise

    ctx.ttft_ms = ctx.elapsed_ms()
    TTFT_MS.labels(target.provider, target.model).observe(ctx.ttft_ms)

    async def event_generator() -> AsyncIterator[str]:
        ACTIVE_STREAMS.labels(target.provider).inc()
        try:
            if first_chunk is not None:
                counter.observe(first_chunk)
                yield f"data: {first_chunk.model_dump_json()}\n\n"

            while True:
                if await http_request.is_disconnected():
                    ctx.error_code = "client_cancelled"
                    ctx.status_code = 499
                    return
                try:
                    async with asyncio.timeout(idle_timeout_s):
                        chunk = await upstream_iter.__anext__()
                except StopAsyncIteration:
                    break
                except TimeoutError:
                    ctx.error_code = "upstream_timeout"
                    ctx.status_code = 504
                    yield _error_frame(TimeoutError("Idle stream timeout"), ctx.request_id)
                    break

                counter.observe(chunk)
                yield f"data: {chunk.model_dump_json()}\n\n"

            yield "data: [DONE]\n\n"
        except asyncio.CancelledError:
            ctx.error_code = "client_cancelled"
            ctx.status_code = 499
            raise
        except Exception as exc:
            ctx.error_code = "upstream_stream_error"
            ctx.status_code = 502
            yield _error_frame(exc, ctx.request_id)
        finally:
            ACTIVE_STREAMS.labels(target.provider).dec()
            with contextlib.suppress(Exception):
                await upstream_iter.aclose()  # type: ignore[attr-defined]
            ctx.tokens_in = counter.prompt_tokens
            ctx.tokens_out = counter.finalize_completion_tokens()
            await on_settle(ctx)

    headers = {
        "X-Meridian-Request-Id": ctx.request_id,
        "X-Meridian-Trace-Id": ctx.trace_id,
        "X-Meridian-Provider": ctx.selected_provider,
        "X-Meridian-Model": ctx.selected_model,
        "X-Meridian-Cache": ctx.cache_status,
        "Cache-Control": "no-cache",
    }
    return StreamingResponse(event_generator(), media_type="text/event-stream", headers=headers)
