from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from meridian_common.plugins import PluginKind
from meridian_plugins.notifiers.notifiers import validate_public_url
from pydantic import BaseModel, Field

from meridian_control_plane.connections import (
    CONNECTOR_TYPES,
    ConnectionManager,
    merge_connection_secrets,
)
from meridian_control_plane.rbac import ActorContext, require_permission
from meridian_control_plane.repository import ControlPlaneRepository

router = APIRouter(prefix="/admin/v1", tags=["admin"])


class CreateOrgReq(BaseModel):
    name: str


class CreateProjectReq(BaseModel):
    org_id: str
    name: str
    retention_days: int = 30
    store_bodies: bool = True


class CreateKeyReq(BaseModel):
    project_id: str
    name: str = "default"
    scopes: list[str] = Field(default_factory=lambda: ["chat", "embeddings"])
    model_allowlist: list[str] | None = None
    expires_at: datetime | None = None


class CreateCredentialReq(BaseModel):
    org_id: str
    provider: str
    api_key: str
    base_url: str | None = None


class RoutingPolicyReq(BaseModel):
    project_id: str
    alias: str
    strategy: str = "priority"
    targets: list[dict[str, Any]]
    retry: dict[str, Any] = Field(default_factory=dict)


class LimitBudgetReq(BaseModel):
    scope_type: str = "project"
    scope_id: str
    rpm: int | None = None
    tpm: int | None = None
    max_concurrency: int | None = None
    fail_mode: str = "open"
    budget_window: str | None = None
    limit_usd: float | None = None


class GuardrailPolicyReq(BaseModel):
    project_id: str
    chain: list[dict[str, Any]]


class CachePolicyReq(BaseModel):
    project_id: str
    route: str = "*"
    mode: str = "semantic"
    ttl_seconds: int = 3600
    similarity_threshold: float = 0.92


class CreatePromptReq(BaseModel):
    project_id: str
    name: str
    template: list[dict[str, Any]]
    variables_schema: dict[str, Any] = Field(default_factory=dict)


class DeployPromptReq(BaseModel):
    environment: str
    split: list[dict[str, Any]]


class CreateAlertRuleReq(BaseModel):
    project_id: str
    name: str
    condition: dict[str, Any]
    channels: list[dict[str, Any]]


class ConfigurePluginReq(BaseModel):
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)


class CreateConnectionReq(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    connector_type: str = Field(min_length=1, max_length=64)
    category: str = Field(default="stream", max_length=32)
    color: str = Field(default="#38bdf8", max_length=32)
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)


class UpdateConnectionReq(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    color: str | None = Field(default=None, max_length=32)
    tags: list[str] | None = None
    enabled: bool | None = None
    config: dict[str, Any] | None = None


class TestConnectionReq(BaseModel):
    connector_type: str = Field(min_length=1, max_length=64)
    config: dict[str, Any] = Field(default_factory=dict)


def _repo(request: Request) -> ControlPlaneRepository:
    return request.app.state.repo  # type: ignore[no-any-return]


def _conn_mgr(request: Request) -> ConnectionManager:
    return request.app.state.connection_manager  # type: ignore[no-any-return]


@router.post("/orgs")
async def create_org(
    body: CreateOrgReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_orgs")),
) -> dict[str, Any]:
    org = await _repo(request).create_org(body.name, actor=actor.actor)
    return {"id": org.id, "name": org.name}


@router.get("/orgs")
async def list_orgs(
    request: Request,
    actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    orgs = await _repo(request).list_orgs(org_id=actor.org_id)
    return [{"id": o.id, "name": o.name, "created_at": o.created_at.isoformat()} for o in orgs]


@router.post("/projects")
async def create_project(
    body: CreateProjectReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_orgs")),
) -> dict[str, Any]:
    if actor.org_id and actor.org_id != body.org_id:
        raise HTTPException(status_code=403, detail="Cross-tenant project creation forbidden")
    proj = await _repo(request).create_project(
        body.org_id,
        body.name,
        retention_days=body.retention_days,
        store_bodies=body.store_bodies,
        actor=actor.actor,
    )
    return {"id": proj.id, "org_id": proj.org_id, "name": proj.name}


@router.get("/projects")
async def list_projects(
    request: Request,
    org_id: str | None = Query(default=None),
    actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    effective_org = actor.org_id or org_id
    projs = await _repo(request).list_projects(org_id=effective_org)
    return [
        {
            "id": p.id,
            "org_id": p.org_id,
            "name": p.name,
            "retention_days": p.retention_days,
            "store_bodies": p.store_bodies,
        }
        for p in projs
    ]


@router.post("/keys")
async def create_key(
    body: CreateKeyReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_keys")),
) -> dict[str, Any]:
    proj = await _repo(request).get_project_scoped(body.project_id, actor.org_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="Project not found in tenant scope")
    rec, raw_key = await _repo(request).create_api_key(
        body.project_id,
        name=body.name,
        scopes=body.scopes,
        model_allowlist=body.model_allowlist,
        expires_at=body.expires_at,
        actor=actor.actor,
    )
    return {
        "id": rec.id,
        "prefix": rec.prefix,
        "key": raw_key,
        "project_id": rec.project_id,
        "scopes": rec.scopes,
        "model_allowlist": rec.model_allowlist,
    }


@router.get("/keys")
async def list_keys(
    request: Request,
    project_id: str = Query(...),
    actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    keys = await _repo(request).list_api_keys(project_id, org_id=actor.org_id)
    return [
        {
            "id": k.id,
            "name": k.name,
            "prefix": k.prefix,
            "scopes": k.scopes,
            "model_allowlist": k.model_allowlist,
            "revoked": k.revoked_at is not None,
        }
        for k in keys
    ]


@router.post("/keys/{key_id}/revoke")
async def revoke_key(
    key_id: str,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_keys")),
) -> dict[str, Any]:
    key = await _repo(request).revoke_api_key(key_id, org_id=actor.org_id, actor=actor.actor)
    if key is None:
        raise HTTPException(status_code=404, detail="Key not found in tenant scope")
    return {"id": key.id, "revoked": True}


@router.post("/credentials")
async def store_credential(
    body: CreateCredentialReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_keys")),
) -> dict[str, Any]:
    if actor.org_id and actor.org_id != body.org_id:
        raise HTTPException(status_code=403, detail="Cross-tenant credential write forbidden")
    cred = await _repo(request).store_provider_credential(
        body.org_id, body.provider, body.api_key, base_url=body.base_url, actor=actor.actor
    )
    return {"id": cred.id, "provider": cred.provider, "key_version": cred.key_version}


@router.get("/credentials")
async def list_credentials(
    request: Request,
    org_id: str = Query(...),
    actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    if actor.org_id and actor.org_id != org_id:
        raise HTTPException(status_code=403, detail="Cross-tenant credential read forbidden")
    creds = await _repo(request).list_credentials(org_id)
    return [
        {"id": c.id, "provider": c.provider, "base_url": c.base_url, "key_version": c.key_version}
        for c in creds
    ]


@router.post("/policies/routing")
async def upsert_routing_policy(
    body: RoutingPolicyReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_policies")),
) -> dict[str, Any]:
    pol = await _repo(request).upsert_routing_policy(
        body.project_id, body.alias, body.strategy, body.targets, body.retry, actor=actor.actor
    )
    return {"id": pol.id, "alias": pol.alias, "strategy": pol.strategy, "targets": pol.targets}


@router.get("/policies/routing")
async def list_routing_policies(
    request: Request,
    project_id: str = Query(...),
    actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    pols = await _repo(request).list_routing_policies(project_id)
    return [
        {"id": p.id, "alias": p.alias, "strategy": p.strategy, "targets": p.targets} for p in pols
    ]


@router.post("/policies/limits")
async def upsert_limits(
    body: LimitBudgetReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_policies")),
) -> dict[str, Any]:
    rl = await _repo(request).upsert_rate_limit(
        body.scope_type,
        body.scope_id,
        rpm=body.rpm,
        tpm=body.tpm,
        max_concurrency=body.max_concurrency,
        fail_mode=body.fail_mode,
        actor=actor.actor,
    )
    bud_id: str | None = None
    if body.budget_window and body.limit_usd is not None:
        bud = await _repo(request).upsert_budget(
            body.scope_type, body.scope_id, body.budget_window, body.limit_usd, actor=actor.actor
        )
        bud_id = bud.id
    return {"rate_limit_id": rl.id, "budget_id": bud_id}


@router.post("/policies/guardrails")
async def upsert_guardrails(
    body: GuardrailPolicyReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_policies")),
) -> dict[str, Any]:
    gp = await _repo(request).upsert_guardrail_policy(
        body.project_id, body.chain, actor=actor.actor
    )
    return {"id": gp.id, "project_id": gp.project_id, "chain": gp.chain}


@router.post("/policies/cache")
async def upsert_cache_policy(
    body: CachePolicyReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_policies")),
) -> dict[str, Any]:
    cp = await _repo(request).upsert_cache_policy(
        body.project_id, body.route, body.mode, body.ttl_seconds, body.similarity_threshold
    )
    return {"id": cp.id, "route": cp.route, "mode": cp.mode, "ttl_seconds": cp.ttl_seconds}


@router.post("/prompts")
async def create_prompt(
    body: CreatePromptReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_prompts")),
) -> dict[str, Any]:
    p, pv = await _repo(request).create_prompt_version(
        body.project_id, body.name, body.template, body.variables_schema, actor=actor.actor
    )
    return {"prompt_id": p.id, "name": p.name, "version": pv.version}


@router.get("/prompts")
async def list_prompts(
    request: Request,
    project_id: str = Query(...),
    actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    return await _repo(request).list_prompts(project_id)


@router.post("/prompts/{prompt_id}/deploy")
async def deploy_prompt(
    prompt_id: str,
    body: DeployPromptReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_prompts")),
) -> dict[str, Any]:
    dep = await _repo(request).deploy_prompt(
        prompt_id, body.environment, body.split, actor=actor.actor
    )
    return {"prompt_id": dep.prompt_id, "environment": dep.environment, "split": dep.split}


@router.post("/alerts")
async def create_alert(
    body: CreateAlertRuleReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_policies")),
) -> dict[str, Any]:
    allow_private = request.app.state.settings.allow_private_webhook_urls
    for ch in body.channels:
        if ch.get("webhook_url"):
            try:
                validate_public_url(str(ch["webhook_url"]), allow_private=allow_private)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    rule = await _repo(request).create_alert_rule(
        body.project_id, body.name, body.condition, body.channels, actor=actor.actor
    )
    return {"id": rule.id, "name": rule.name, "enabled": rule.enabled}


@router.get("/alerts")
async def list_alerts(
    request: Request,
    project_id: str = Query(...),
    actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    rules = await _repo(request).list_alert_rules(project_id)
    return [
        {
            "id": r.id,
            "name": r.name,
            "condition": r.condition,
            "channels": r.channels,
            "enabled": r.enabled,
        }
        for r in rules
    ]


@router.get("/audit")
async def list_audit(
    request: Request,
    limit: int = Query(default=100, le=500),
    actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    rows = await _repo(request).list_audit_logs(org_id=actor.org_id, limit=limit)
    return [
        {
            "id": a.id,
            "at": a.at.isoformat(),
            "actor": a.actor,
            "action": a.action,
            "target_type": a.target_type,
            "target_id": a.target_id,
            "diff": a.diff,
        }
        for a in rows
    ]


@router.get("/plugins")
async def list_plugins(
    request: Request,
    actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    return await request.app.state.registry.health_report()  # type: ignore[no-any-return]


@router.put("/plugins/{kind}/{name}")
async def configure_plugin(
    kind: PluginKind,
    name: str,
    body: ConfigurePluginReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_policies")),
) -> dict[str, Any]:
    reg = request.app.state.registry
    try:
        await reg.configure_plugin(kind, name, enabled=body.enabled, config=body.config)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    full_cfg = reg.get_plugin_config(kind, name)
    await _repo(request).upsert_plugin_config(
        kind, name, enabled=body.enabled, config=full_cfg, actor=actor.actor
    )
    rows = await reg.health_report()
    for row in rows:
        if row["kind"] == kind and row["name"] == name:
            return row
    return {"kind": kind, "name": name, "enabled": body.enabled}


@router.get("/connector-types")
async def list_connector_types(
    actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    return CONNECTOR_TYPES


@router.get("/connections")
async def list_connections(
    request: Request,
    actor: ActorContext = Depends(require_permission("read")),
) -> list[dict[str, Any]]:
    mgr = _conn_mgr(request)
    rows = await _repo(request).list_connections()
    return [mgr.serialize_connection(r) for r in rows]


@router.post("/connections/test")
async def test_connection_payload(
    body: TestConnectionReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("read")),
) -> dict[str, Any]:
    return await _conn_mgr(request).test_connection(body.connector_type, body.config)


@router.post("/connections")
async def create_connection(
    body: CreateConnectionReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_policies")),
) -> dict[str, Any]:
    schema = next((c for c in CONNECTOR_TYPES if c["connector_type"] == body.connector_type), None)
    if schema is None:
        raise HTTPException(status_code=400, detail=f"Unknown connector_type: {body.connector_type}")
    try:
        row = await _repo(request).create_connection(
            name=body.name.strip(),
            connector_type=body.connector_type,
            category=schema["category"],
            color=body.color,
            tags=body.tags,
            enabled=body.enabled,
            config=body.config,
            status="untested" if body.enabled else "disabled",
            actor=actor.actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    mgr = _conn_mgr(request)
    await mgr.apply_connection(row)
    return mgr.serialize_connection(row)


@router.patch("/connections/{conn_id}")
async def update_connection(
    conn_id: str,
    body: UpdateConnectionReq,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_policies")),
) -> dict[str, Any]:
    repo = _repo(request)
    existing = await repo.get_connection(conn_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Connection not found")
    merged_cfg = (
        merge_connection_secrets(existing.connector_type, dict(existing.config or {}), body.config)
        if body.config is not None
        else None
    )
    try:
        updated = await repo.update_connection(
            conn_id,
            name=body.name.strip() if body.name else None,
            color=body.color,
            tags=body.tags,
            enabled=body.enabled,
            config=merged_cfg,
            actor=actor.actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Connection not found")
    mgr = _conn_mgr(request)
    await mgr.apply_connection(updated)
    return mgr.serialize_connection(updated)


@router.delete("/connections/{conn_id}")
async def delete_connection(
    conn_id: str,
    request: Request,
    actor: ActorContext = Depends(require_permission("write_policies")),
) -> dict[str, Any]:
    mgr = _conn_mgr(request)
    await mgr.stop_connection(conn_id)
    deleted = await _repo(request).delete_connection(conn_id, actor=actor.actor)
    if not deleted:
        raise HTTPException(status_code=404, detail="Connection not found")
    return {"id": conn_id, "deleted": True}


@router.post("/connections/{conn_id}/test")
async def test_saved_connection(
    conn_id: str,
    request: Request,
    actor: ActorContext = Depends(require_permission("read")),
) -> dict[str, Any]:
    repo = _repo(request)
    row = await repo.get_connection(conn_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Connection not found")
    mgr = _conn_mgr(request)
    result = await mgr.test_connection(row.connector_type, dict(row.config or {}))

    await repo.update_connection(
        conn_id,
        status=result["status"],
        last_tested_at=datetime.now(UTC),
        last_error=result["error"],
        clear_error=result["ok"],
        actor=actor.actor,
    )
    updated = await repo.get_connection(conn_id)
    return {
        "result": result,
        "connection": mgr.serialize_connection(updated) if updated else None,
    }


@router.get("/connections/{conn_id}/explore")
async def explore_connection(
    conn_id: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    actor: ActorContext = Depends(require_permission("read")),
) -> dict[str, Any]:
    """MongoDB-style workspace payload for a clicked Meridian connection."""
    row = await _repo(request).get_connection(conn_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Connection not found")
    mgr = _conn_mgr(request)
    analytics = request.app.state.analytics
    # Filter by connection_id if ingested through a named Kafka worker, else show global telemetry
    conn_reqs = analytics.query_requests(connection_id=row.id, limit=limit)
    conn_spans = analytics.query_spans(connection_id=row.id, limit=limit)
    summary = analytics.query_summary(connection_id=row.id)
    if not conn_reqs and row.connector_type in {"clickhouse", "redis", "otel", "provider"}:
        conn_reqs = analytics.query_requests(limit=limit)
        conn_spans = analytics.query_spans(limit=limit)
        summary = analytics.query_summary()
    return {
        "connection": mgr.serialize_connection(row),
        "summary": summary,
        "requests": conn_reqs,
        "spans": conn_spans,
    }
