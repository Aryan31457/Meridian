from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

import structlog
from fastapi import Request
from meridian_common.errors import MeridianError
from meridian_common.events import GuardrailEvent, RequestEvent, SpanEvent
from meridian_common.plugins import GuardrailContext
from meridian_common.pricing import CostCalculator
from meridian_common.schemas import ChatResponse, Credentials
from meridian_common.settings import MeridianSettings
from meridian_common.telemetry import (
    COST_USD_TOTAL,
    GATEWAY_OVERHEAD_MS,
    REQUEST_LATENCY_MS,
    REQUESTS_TOTAL,
)
from meridian_common.tokens import count_messages_tokens
from meridian_gateway.auth.verifier import KeyRecord, KeyVerifier
from meridian_gateway.events.emitter import EventEmitter
from meridian_gateway.pipeline.context import RequestContext
from meridian_gateway.streaming.proxy import build_streaming_response
from meridian_plugins.registry import PluginRegistry, run_guardrail_isolated

RateBudgetHook = Callable[[RequestContext, bool], Awaitable[None]]  # (ctx, reserve)
PromptHook = Callable[[RequestContext], Awaitable[None]]
CacheLookupHook = Callable[[RequestContext], Awaitable[ChatResponse | None]]
CacheStoreHook = Callable[[RequestContext, ChatResponse], Awaitable[None]]
RouterExecutor = Any  # Typed protocol in routing module

logger = structlog.get_logger(__name__)


class RequestPipeline:
    """Ordered hot-path pipeline: auth, policy, guardrails, limits, cache, route, settle."""

    def __init__(
        self,
        *,
        settings: MeridianSettings,
        registry: PluginRegistry,
        verifier: KeyVerifier,
        emitter: EventEmitter,
        cost_calc: CostCalculator | None = None,
        rate_budget_hook: RateBudgetHook | None = None,
        prompt_hook: PromptHook | None = None,
        cache_lookup_hook: CacheLookupHook | None = None,
        cache_store_hook: CacheStoreHook | None = None,
        router: RouterExecutor | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.verifier = verifier
        self.emitter = emitter
        self.cost_calc = cost_calc or CostCalculator()
        self.rate_budget_hook = rate_budget_hook
        self.prompt_hook = prompt_hook
        self.cache_lookup_hook = cache_lookup_hook
        self.cache_store_hook = cache_store_hook
        self.router = router

    def _resolve_credentials(self, provider_name: str, rec: KeyRecord) -> Credentials:
        stored = rec.provider_credentials.get(provider_name, {})
        api_key = stored.get("api_key", "")
        base_url = stored.get("base_url")
        if not api_key:
            if provider_name == "openai":
                api_key = self.settings.openai_api_key
            elif provider_name == "anthropic":
                api_key = self.settings.anthropic_api_key
            elif provider_name == "gemini":
                api_key = self.settings.gemini_api_key
        if not base_url:
            if provider_name == "fake":
                base_url = f"{self.settings.fake_provider_base_url.rstrip('/')}/v1"
            elif provider_name == "ollama":
                base_url = f"{self.settings.ollama_base_url.rstrip('/')}/v1"
        return Credentials(provider=provider_name, api_key=api_key, base_url=base_url)

    async def handle_chat(self, ctx: RequestContext, http_request: Request) -> RequestContext:
        assert ctx.chat_request is not None
        is_streaming = ctx.chat_request.stream
        deferred_stream = False

        try:
            await self._stage_authenticate(ctx)
            await self._stage_resolve_policy(ctx)
            await self._stage_resolve_prompt(ctx)
            await self._stage_pre_guardrails(ctx)
            await self._stage_rate_and_budget(ctx)
            cached = await self._stage_cache_lookup(ctx)
            if cached is not None:
                ctx.response = cached
                if is_streaming:
                    ctx.stream_response = self._replay_cached_stream(ctx, cached)
                return ctx

            if is_streaming:
                deferred_stream = True
                await self._stage_route_stream(ctx, http_request)
                return ctx

            await self._stage_route_chat(ctx)
            await self._stage_post_guardrails(ctx)
            if self.cache_store_hook is not None and isinstance(ctx.response, ChatResponse):
                if not ctx.guardrail_modified:
                    await self.cache_store_hook(ctx, ctx.response)
            return ctx
        except MeridianError as exc:
            ctx.status_code = exc.status_code
            ctx.error_code = exc.code
            raise
        except Exception as exc:
            ctx.status_code = 500
            ctx.error_code = "internal_error"
            raise MeridianError("internal_error", str(exc), request_id=ctx.request_id) from exc
        finally:
            if not deferred_stream or ctx.stream_response is None:
                await self.settle_and_emit(ctx)

    async def handle_embeddings(self, ctx: RequestContext) -> RequestContext:
        assert ctx.embed_request is not None
        try:
            await self._stage_authenticate(ctx)
            await self._stage_resolve_policy(ctx)
            await self._stage_rate_and_budget(ctx)

            target = ctx.targets[0]
            ctx.selected_provider = target.provider
            ctx.selected_model = target.model
            provider = self.registry.get_provider(target.provider)
            creds = self._resolve_credentials(target.provider, ctx.key_record)  # type: ignore[arg-type]
            embed_req = ctx.embed_request.model_copy(update={"model": target.model})
            resp = await provider.embed(embed_req, creds)
            ctx.response = resp
            ctx.tokens_in = resp.usage.prompt_tokens
            return ctx
        except MeridianError as exc:
            ctx.status_code = exc.status_code
            ctx.error_code = exc.code
            raise
        finally:
            await self.settle_and_emit(ctx)

    async def _stage_authenticate(self, ctx: RequestContext) -> None:
        t0 = time.perf_counter()
        ctx.key_record = await self.verifier.verify(ctx.auth_header)
        ctx.record_stage_timing("authenticate", t0)
        GATEWAY_OVERHEAD_MS.labels("authenticate").observe(ctx.stage_timings_ms["authenticate"])

    async def _stage_resolve_policy(self, ctx: RequestContext) -> None:
        t0 = time.perf_counter()
        assert ctx.key_record is not None
        requested_model = (
            ctx.chat_request.model
            if ctx.chat_request is not None
            else ctx.embed_request.model  # type: ignore[union-attr]
        )
        route_key = ctx.route_override or requested_model
        ctx.alias = route_key

        allowlist = ctx.key_record.model_allowlist
        if allowlist is not None and len(allowlist) > 0:
            if requested_model not in allowlist and route_key not in allowlist:
                raise MeridianError(
                    "auth_forbidden_model",
                    f"Model '{requested_model}' is not in this key's allowlist",
                    request_id=ctx.request_id,
                )

        strategy, targets, retry_cfg = ctx.key_record.resolve_targets(route_key)
        ctx.strategy_name = strategy
        ctx.targets = targets
        ctx.retry_config = retry_cfg

        if ctx.chat_request is not None:
            tokens_in = count_messages_tokens(ctx.chat_request.messages, model=requested_model)
            if tokens_in > self.settings.max_prompt_tokens:
                raise MeridianError(
                    "request_too_large",
                    f"Prompt tokens ({tokens_in}) exceed max_prompt_tokens "
                    f"({self.settings.max_prompt_tokens})",
                    request_id=ctx.request_id,
                )
            ctx.tokens_in = tokens_in
            max_out = ctx.chat_request.max_tokens or 1024
            ctx.estimated_tokens = tokens_in + min(max_out, 4096)

        ctx.record_stage_timing("resolve_policy", t0)
        GATEWAY_OVERHEAD_MS.labels("resolve_policy").observe(ctx.stage_timings_ms["resolve_policy"])

    async def _stage_resolve_prompt(self, ctx: RequestContext) -> None:
        t0 = time.perf_counter()
        if self.prompt_hook is not None and ctx.prompt_header:
            await self.prompt_hook(ctx)
        ctx.record_stage_timing("resolve_prompt", t0)

    async def _stage_pre_guardrails(self, ctx: RequestContext) -> None:
        t0 = time.perf_counter()
        assert ctx.key_record is not None
        chain = ctx.key_record.guardrail_chain
        if chain:
            for item in chain:
                if item.get("stage", "pre_request") != "pre_request" or not item.get(
                    "enabled", True
                ):
                    continue
                g = self.registry.get_guardrail(str(item["name"]))
                if g is None:
                    continue
                g_ctx = GuardrailContext(
                    project_id=ctx.key_record.project_id,
                    request_id=ctx.request_id,
                    stage="pre_request",
                    request=ctx.chat_request,
                    policy_config=dict(item.get("config", {})),
                )
                action = await run_guardrail_isolated(
                    g, g_ctx, failure_mode=str(item.get("failure_mode", "skip"))
                )
                if action.action != "allow":
                    ctx.guardrail_actions.append(f"{g.manifest.name}:{action.action}")
                    self.emitter.emit(
                        "meridian.guardrails",
                        GuardrailEvent(
                            request_id=ctx.request_id,
                            project_id=ctx.key_record.project_id,
                            stage="pre_request",
                            guardrail_name=g.manifest.name,
                            action=action.action,
                            reason=action.reason,
                            findings=action.findings,
                        ),
                    )
                if action.action in ("redact", "mask"):
                    ctx.guardrail_modified = True
                elif action.action == "block":
                    raise MeridianError(
                        "guardrail_blocked",
                        action.reason or "Request blocked by guardrail policy",
                        request_id=ctx.request_id,
                    )
        ctx.record_stage_timing("pre_guardrails", t0)
        GATEWAY_OVERHEAD_MS.labels("pre_guardrails").observe(ctx.stage_timings_ms["pre_guardrails"])

    async def _stage_rate_and_budget(self, ctx: RequestContext) -> None:
        t0 = time.perf_counter()
        if self.rate_budget_hook is not None:
            await self.rate_budget_hook(ctx, True)
        ctx.record_stage_timing("rate_budget", t0)
        GATEWAY_OVERHEAD_MS.labels("rate_budget").observe(ctx.stage_timings_ms["rate_budget"])

    async def _stage_cache_lookup(self, ctx: RequestContext) -> ChatResponse | None:
        t0 = time.perf_counter()
        result: ChatResponse | None = None
        if self.cache_lookup_hook is not None and ctx.cache_directive != "bypass":
            result = await self.cache_lookup_hook(ctx)
            if result is not None:
                ctx.cache_status = "hit"
                ctx.selected_provider = "cache"
                ctx.selected_model = result.model
                ctx.tokens_in = result.usage.prompt_tokens
                ctx.tokens_out = result.usage.completion_tokens
        ctx.record_stage_timing("cache_lookup", t0)
        return result

    async def _stage_route_chat(self, ctx: RequestContext) -> None:
        t0 = time.perf_counter()
        assert ctx.chat_request is not None and ctx.key_record is not None

        if self.router is not None:
            resp, target = await self.router.execute_chat(
                ctx,
                lambda t: self._resolve_credentials(t.provider, ctx.key_record),  # type: ignore[arg-type]
            )
            ctx.response = resp
            ctx.selected_provider = target.provider
            ctx.selected_model = target.model
        else:
            target = ctx.targets[0]
            provider = self.registry.get_provider(target.provider)
            creds = self._resolve_credentials(target.provider, ctx.key_record)
            req = ctx.chat_request.model_copy(update={"model": target.model})
            resp = await provider.chat(req, creds)
            ctx.response = resp
            ctx.selected_provider = target.provider
            ctx.selected_model = target.model

        if isinstance(ctx.response, ChatResponse):
            if ctx.response.usage.prompt_tokens > 0:
                ctx.tokens_in = ctx.response.usage.prompt_tokens
            ctx.tokens_out = ctx.response.usage.completion_tokens
        ctx.record_stage_timing("route_and_call", t0)

    async def _stage_route_stream(self, ctx: RequestContext, http_request: Request) -> None:
        t0 = time.perf_counter()
        assert ctx.chat_request is not None and ctx.key_record is not None

        if self.router is not None:
            ordered = await self.router.plan(ctx)
        else:
            ordered = ctx.targets

        last_exc: Exception | None = None
        for idx, target in enumerate(ordered):
            provider = self.registry.get_provider(target.provider)
            creds = self._resolve_credentials(target.provider, ctx.key_record)
            req = ctx.chat_request.model_copy(update={"model": target.model})
            ctx.selected_provider = target.provider
            ctx.selected_model = target.model
            if idx > 0:
                ctx.fallback_used = True
                ctx.retries += 1
            try:
                ctx.stream_response = await build_streaming_response(
                    ctx,
                    http_request=http_request,
                    stream_factory=lambda t, c, p=provider, r=req: p.chat_stream(r, c),
                    target=target,
                    creds=creds,
                    idle_timeout_s=self.settings.idle_stream_timeout_s,
                    on_settle=self.settle_and_emit,
                )
                ctx.record_stage_timing("route_and_call", t0)
                return
            except Exception as exc:
                last_exc = exc
                if self.router is not None:
                    await self.router.record_failure(target, provider.classify_error(exc))
                continue

        raise MeridianError(
            "all_providers_failed",
            f"All provider targets failed for stream: {last_exc}",
            request_id=ctx.request_id,
        )

    async def _stage_post_guardrails(self, ctx: RequestContext) -> None:
        t0 = time.perf_counter()
        if not isinstance(ctx.response, ChatResponse) or ctx.key_record is None:
            return
        for item in ctx.key_record.guardrail_chain:
            if item.get("stage") != "post_response" or not item.get("enabled", True):
                continue
            g = self.registry.get_guardrail(str(item["name"]))
            if g is None:
                continue
            g_ctx = GuardrailContext(
                project_id=ctx.key_record.project_id,
                request_id=ctx.request_id,
                stage="post_response",
                request=ctx.chat_request,
                response=ctx.response,
                policy_config=dict(item.get("config", {})),
            )
            action = await run_guardrail_isolated(
                g, g_ctx, failure_mode=str(item.get("failure_mode", "skip"))
            )
            if action.action != "allow":
                ctx.guardrail_actions.append(f"{g.manifest.name}:{action.action}")
            if action.action == "block":
                raise MeridianError(
                    "guardrail_blocked",
                    action.reason or "Response blocked by post-response guardrail",
                    request_id=ctx.request_id,
                )
        ctx.record_stage_timing("post_guardrails", t0)

    def _replay_cached_stream(self, ctx: RequestContext, cached: ChatResponse) -> Any:
        from fastapi.responses import StreamingResponse
        from meridian_common.schemas import Chunk, ChunkChoice, DeltaMessage

        async def _gen() -> Any:
            text = ""
            if cached.choices and isinstance(cached.choices[0].message.content, str):
                text = cached.choices[0].message.content
            words = text.split(" ") if text else [""]
            yield (
                "data: "
                + Chunk(
                    id=cached.id,
                    model=cached.model,
                    choices=[
                        ChunkChoice(
                            index=0, delta=DeltaMessage(role="assistant"), finish_reason=None
                        )
                    ],
                ).model_dump_json()
                + "\n\n"
            )
            for idx, word in enumerate(words):
                piece = word if idx == 0 else f" {word}"
                yield (
                    "data: "
                    + Chunk(
                        id=cached.id,
                        model=cached.model,
                        choices=[
                            ChunkChoice(
                                index=0, delta=DeltaMessage(content=piece), finish_reason=None
                            )
                        ],
                    ).model_dump_json()
                    + "\n\n"
                )
            yield (
                "data: "
                + Chunk(
                    id=cached.id,
                    model=cached.model,
                    choices=[ChunkChoice(index=0, delta=DeltaMessage(), finish_reason="stop")],
                    usage=cached.usage,
                ).model_dump_json()
                + "\n\n"
            )
            yield "data: [DONE]\n\n"

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={
                "X-Meridian-Request-Id": ctx.request_id,
                "X-Meridian-Cache": "hit",
                "X-Meridian-Provider": "cache",
                "X-Meridian-Model": cached.model,
            },
        )

    async def settle_and_emit(self, ctx: RequestContext) -> None:
        if ctx.settled:
            return
        ctx.settled = True

        if ctx.cache_status != "hit" and ctx.selected_provider and ctx.selected_model:
            ctx.cost_usd = self.cost_calc.compute_cost_usd(
                ctx.selected_provider, ctx.selected_model, ctx.tokens_in, ctx.tokens_out
            )
        else:
            ctx.cost_usd = Decimal("0")

        if self.rate_budget_hook is not None and ctx.key_record is not None:
            try:
                await self.rate_budget_hook(ctx, False)
            except Exception as exc:
                logger.warning("rate_budget_settle_failed", error=str(exc))

        zero_uuid = "00000000-0000-0000-0000-000000000000"
        proj_id = ctx.key_record.project_id if ctx.key_record else zero_uuid
        org_id = ctx.key_record.org_id if ctx.key_record else zero_uuid
        key_id = ctx.key_record.key_id if ctx.key_record else zero_uuid

        REQUESTS_TOTAL.labels(
            proj_id,
            ctx.selected_provider or "none",
            ctx.selected_model or "none",
            str(ctx.status_code),
            ctx.cache_status,
        ).inc()
        REQUEST_LATENCY_MS.labels(
            ctx.selected_provider or "none",
            ctx.selected_model or "none",
            str(bool(ctx.chat_request and ctx.chat_request.stream)).lower(),
        ).observe(ctx.elapsed_ms())
        if ctx.cost_usd > 0:
            COST_USD_TOTAL.labels(proj_id, ctx.selected_provider, ctx.selected_model).inc(
                float(ctx.cost_usd)
            )

        store_bodies = bool(ctx.key_record and ctx.key_record.store_bodies)
        req_body = ""
        resp_body = ""
        if store_bodies and ctx.chat_request is not None:
            req_body = json.dumps(
                [m.model_dump(exclude_none=True) for m in ctx.chat_request.messages]
            )
        if store_bodies and isinstance(ctx.response, ChatResponse):
            resp_body = ctx.response.model_dump_json()

        self.emitter.emit(
            "meridian.requests",
            RequestEvent(
                request_id=ctx.request_id,
                trace_id=ctx.trace_id,
                span_id=ctx.span_id,
                parent_span_id=ctx.parent_span_id,
                org_id=org_id,
                project_id=proj_id,
                key_id=key_id,
                end_user=ctx.end_user,
                alias=ctx.alias,
                provider=ctx.selected_provider,
                model=ctx.selected_model,
                prompt_name=ctx.prompt_name,
                prompt_version=ctx.prompt_version,
                status_code=ctx.status_code,
                error_code=ctx.error_code,
                stream=bool(ctx.chat_request and ctx.chat_request.stream),
                cache_status=ctx.cache_status,
                tokens_in=ctx.tokens_in,
                tokens_out=ctx.tokens_out,
                cost_usd=ctx.cost_usd,
                latency_ms=ctx.elapsed_ms(),
                ttft_ms=ctx.ttft_ms,
                retries=ctx.retries,
                fallback_used=ctx.fallback_used,
                guardrail_actions=ctx.guardrail_actions,
                request_body=req_body,
                response_body=resp_body,
                stage_timings_ms=ctx.stage_timings_ms,
            ),
        )
        if ctx.parent_span_id or ctx.trace_id:
            self.emitter.emit(
                "meridian.spans",
                SpanEvent(
                    trace_id=ctx.trace_id,
                    span_id=ctx.span_id,
                    parent_id=ctx.parent_span_id,
                    project_id=proj_id,
                    kind="llm",
                    name=f"{ctx.selected_provider}:{ctx.selected_model}",
                    duration_ms=ctx.elapsed_ms(),
                    cost_usd=ctx.cost_usd,
                    attributes={"cache_status": ctx.cache_status, "status_code": ctx.status_code},
                ),
            )
