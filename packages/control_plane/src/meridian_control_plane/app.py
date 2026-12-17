from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from meridian_alerts import AlertEngine
from meridian_common.crypto import EnvelopeCrypto
from meridian_common.db import DatabaseManager
from meridian_common.settings import MeridianSettings
from meridian_ingest import AnalyticsStore, IngestWorker
from meridian_plugins.registry import PluginRegistry

from meridian_control_plane.connections import ConnectionManager
from meridian_control_plane.rbac import ControlPlaneRateLimiter
from meridian_control_plane.repository import ControlPlaneRepository
from meridian_control_plane.routes_admin import router as admin_router
from meridian_control_plane.routes_analytics import router as analytics_router


def create_control_plane_app(
    *,
    settings: MeridianSettings | None = None,
    db: DatabaseManager | None = None,
    analytics: AnalyticsStore | None = None,
    registry: PluginRegistry | None = None,
    extra_routers: list[APIRouter] | None = None,
) -> FastAPI:
    cfg = settings or MeridianSettings()
    db_mgr = db or DatabaseManager(cfg.database_url)
    crypto = EnvelopeCrypto(cfg.master_key)
    repo = ControlPlaneRepository(db_mgr, crypto)
    reg = registry or PluginRegistry()
    if not reg.list_providers():
        reg.register_builtins()
    analytics_store = analytics or AnalyticsStore(cfg)
    ingest_worker = IngestWorker(analytics_store, bootstrap_servers=cfg.kafka_bootstrap_servers)
    conn_mgr = ConnectionManager(cfg, analytics_store, primary_worker=ingest_worker)
    alert_engine = AlertEngine(reg)
    cp_limiter = ControlPlaneRateLimiter()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await db_mgr.create_schema()
        await reg.setup_all()
        await conn_mgr.load_plugin_configs(repo, reg)
        await conn_mgr.seed_defaults(repo)
        analytics_store.connect_clickhouse()
        await conn_mgr.sync_all(repo)
        try:
            yield
        finally:
            await conn_mgr.stop_all()
            await reg.teardown_all()
            await db_mgr.close()

    app = FastAPI(title="Meridian Control Plane", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.settings = cfg
    app.state.db = db_mgr
    app.state.crypto = crypto
    app.state.repo = repo
    app.state.registry = reg
    app.state.analytics = analytics_store
    app.state.ingest_worker = ingest_worker
    app.state.connection_manager = conn_mgr
    app.state.alert_engine = alert_engine
    app.state.cp_limiter = cp_limiter

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(admin_router)
    app.include_router(analytics_router)
    try:
        from meridian_evals import eval_router

        app.include_router(eval_router)
    except ImportError:
        pass
    for r in extra_routers or []:
        app.include_router(r)
    return app


app = create_control_plane_app()
