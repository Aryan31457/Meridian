from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from meridian_common.crypto import EnvelopeCrypto
from meridian_common.db import DatabaseManager
from meridian_common.errors import MeridianError
from meridian_common.pricing import CostCalculator
from meridian_common.settings import MeridianSettings
from meridian_common.telemetry import configure_logging, loop_lag_monitor
from meridian_plugins.registry import PluginRegistry

from meridian_gateway.api.routes import router as gateway_router
from meridian_gateway.auth.db_loader import build_db_key_loader
from meridian_gateway.auth.verifier import InMemoryKeyStore, KeyLoader, KeyVerifier
from meridian_gateway.cache.semantic import ExactAndSemanticCache
from meridian_gateway.events.emitter import EventEmitter
from meridian_gateway.limits.limiter import RateBudgetLimiter
from meridian_gateway.pipeline.runner import RequestPipeline
from meridian_gateway.prompts.resolver import InMemoryPromptStore, PromptResolver
from meridian_gateway.routing.router import CircuitBreaker, HealthTracker, Router


def create_gateway_app(
    *,
    settings: MeridianSettings | None = None,
    registry: PluginRegistry | None = None,
    key_loader: KeyLoader | None = None,
    key_store: InMemoryKeyStore | None = None,
    emitter: EventEmitter | None = None,
    redis_client: Any = None,
    cache: ExactAndSemanticCache | None = None,
    prompt_store: InMemoryPromptStore | None = None,
    extra_pipeline_kwargs: dict[str, Any] | None = None,
) -> FastAPI:
    cfg = settings or MeridianSettings()
    configure_logging(cfg.log_level)

    store = key_store or InMemoryKeyStore()
    db_mgr: DatabaseManager | None = None
    if key_loader is not None:
        loader = key_loader
    elif key_store is not None:
        loader = key_store.load_by_prefix
    else:
        db_mgr = DatabaseManager(cfg.database_url)
        loader = build_db_key_loader(db_mgr, EnvelopeCrypto(cfg.master_key))
    verifier = KeyVerifier(loader)
    reg = registry or PluginRegistry()
    if not reg.list_providers():
        reg.register_builtins()

    ev_emitter = emitter or EventEmitter(
        max_queue_size=cfg.event_queue_size,
        spill_dir=cfg.event_spill_dir,
        kafka_bootstrap=cfg.kafka_bootstrap_servers,
        kafka_enabled=cfg.kafka_enabled,
        ingest_http_url=cfg.analytics_ingest_url,
    )
    cost_calc = CostCalculator()
    limiter = RateBudgetLimiter(
        redis_client=redis_client,
        redis_timeout_ms=cfg.redis_timeout_ms,
        emitter=ev_emitter,
        cost_calc=cost_calc,
    )
    breaker = CircuitBreaker(redis_client=redis_client)
    health = HealthTracker()
    router = Router(
        registry=reg,
        breaker=breaker,
        health=health,
        hedging_enabled=cfg.hedging_enabled,
        hedging_max_pct=cfg.hedging_max_pct,
    )

    semantic_cache = cache or ExactAndSemanticCache()
    p_store = prompt_store or InMemoryPromptStore()
    prompt_resolver = PromptResolver(p_store)

    pipeline_kwargs: dict[str, Any] = {
        "rate_budget_hook": limiter,
        "prompt_hook": prompt_resolver,
        "cache_lookup_hook": semantic_cache.lookup,
        "cache_store_hook": semantic_cache.store,
        "router": router,
    }
    if extra_pipeline_kwargs:
        pipeline_kwargs.update(extra_pipeline_kwargs)

    pipeline = RequestPipeline(
        settings=cfg,
        registry=reg,
        verifier=verifier,
        emitter=ev_emitter,
        cost_calc=cost_calc,
        **pipeline_kwargs,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if db_mgr is not None:
            await db_mgr.create_schema()
        auto_redis = None
        if redis_client is None and cfg.redis_url and cfg.env != "test":
            try:
                import redis.asyncio as aioredis

                cand = aioredis.from_url(cfg.redis_url, socket_timeout=0.5)
                await cand.ping()
                auto_redis = cand
                limiter.set_redis(cand)
            except Exception:
                auto_redis = None
        await reg.setup_all()
        await ev_emitter.start()
        lag_task = asyncio.create_task(loop_lag_monitor())
        flush_task = asyncio.create_task(verifier.run_last_used_loop())
        try:
            yield
        finally:
            lag_task.cancel()
            flush_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await lag_task
            with contextlib.suppress(asyncio.CancelledError):
                await flush_task
            await ev_emitter.stop()
            await reg.teardown_all()
            if auto_redis is not None:
                await auto_redis.aclose()
            if db_mgr is not None:
                await db_mgr.close()

    app = FastAPI(title="Meridian Gateway", version="0.1.0", lifespan=lifespan)
    app.state.settings = cfg
    app.state.registry = reg
    app.state.key_store = store
    app.state.verifier = verifier
    app.state.emitter = ev_emitter
    app.state.limiter = limiter
    app.state.cache = semantic_cache
    app.state.prompt_store = p_store
    app.state.router = router
    app.state.pipeline = pipeline

    @app.exception_handler(MeridianError)
    async def meridian_error_handler(_req: Request, exc: MeridianError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_envelope().model_dump(),
            headers=exc.headers,
        )

    app.include_router(gateway_router)
    return app


app = create_gateway_app()
