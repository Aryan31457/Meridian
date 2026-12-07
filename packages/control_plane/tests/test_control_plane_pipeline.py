from __future__ import annotations

import httpx
from meridian_alerts import AlertEngine
from meridian_common.crypto import EnvelopeCrypto
from meridian_common.db import DatabaseManager
from meridian_common.settings import MeridianSettings
from meridian_control_plane.app import create_control_plane_app
from meridian_control_plane.bridge import build_db_key_loader
from meridian_fake_provider import create_fake_provider_app
from meridian_gateway.app import create_gateway_app
from meridian_gateway.events.emitter import EventEmitter
from meridian_ingest import AnalyticsStore, IngestWorker
from meridian_plugins.providers.fake import FakeProvider
from meridian_plugins.registry import PluginRegistry


async def test_control_plane_rbac_tenant_isolation_and_audit() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_schema()
    settings = MeridianSettings(admin_token="secret-admin", allow_private_webhook_urls=True)
    cp_app = create_control_plane_app(settings=settings, db=db)

    transport = httpx.ASGITransport(app=cp_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://cp.local") as client:
        owner_hdrs = {
            "X-Meridian-Admin-Token": "secret-admin",
            "X-Meridian-Actor": "alice@acme.io",
            "X-Meridian-Role": "owner",
        }
        # Create two orgs
        o1 = (await client.post("/admin/v1/orgs", json={"name": "OrgA"}, headers=owner_hdrs)).json()
        o2 = (await client.post("/admin/v1/orgs", json={"name": "OrgB"}, headers=owner_hdrs)).json()

        p1 = (
            await client.post(
                "/admin/v1/projects",
                json={"org_id": o1["id"], "name": "proj-a"},
                headers=owner_hdrs,
            )
        ).json()
        p2 = (
            await client.post(
                "/admin/v1/projects",
                json={"org_id": o2["id"], "name": "proj-b"},
                headers=owner_hdrs,
            )
        ).json()

        # Viewer forbidden from creating keys (RBAC matrix)
        viewer_hdrs = {
            "X-Meridian-Admin-Token": "secret-admin",
            "X-Meridian-Actor": "bob@acme.io",
            "X-Meridian-Role": "viewer",
            "X-Meridian-Org-Id": o1["id"],
        }
        r_forbid = await client.post(
            "/admin/v1/keys",
            json={"project_id": p1["id"]},
            headers=viewer_hdrs,
        )
        assert r_forbid.status_code == 403

        # Tenant isolation: OrgA admin cannot create or list keys in OrgB project
        org_a_hdrs = {**owner_hdrs, "X-Meridian-Org-Id": o1["id"]}
        r_cross = await client.post(
            "/admin/v1/keys",
            json={"project_id": p2["id"]},
            headers=org_a_hdrs,
        )
        assert r_cross.status_code == 404

        # Create key in OrgA project
        k_res = (
            await client.post(
                "/admin/v1/keys",
                json={"project_id": p1["id"], "name": "prod-key"},
                headers=org_a_hdrs,
            )
        ).json()
        assert k_res["key"].startswith("mk_live_")

        # Audit log recorded orgs, projects, key creation
        audit = (await client.get("/admin/v1/audit", headers=owner_hdrs)).json()
        actions = [row["action"] for row in audit]
        assert "api_key.create" in actions
        assert "project.create" in actions

        # SSRF guard rejects loopback webhook unless allowed
        cp_app.state.settings.allow_private_webhook_urls = False
        r_ssrf = await client.post(
            "/admin/v1/alerts",
            json={
                "project_id": p1["id"],
                "name": "err-spike",
                "condition": {"metric": "error_rate", "gt": 0.1},
                "channels": [{"type": "webhook", "webhook_url": "http://127.0.0.1:9999/hook"}],
            },
            headers=owner_hdrs,
        )
        assert r_ssrf.status_code == 400
    await db.close()


async def test_gateway_to_ingest_to_analytics_and_alerts() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_schema()
    settings = MeridianSettings(admin_token="secret-admin")
    analytics = AnalyticsStore(settings)
    worker = IngestWorker(analytics)
    cp_app = create_control_plane_app(settings=settings, db=db, analytics=analytics)

    # Seed org, project, key, and routing policy via Control Plane repo
    repo = cp_app.state.repo
    org = await repo.create_org("DemoOrg")
    proj = await repo.create_project(org.id, "demo-proj")
    _, raw_key = await repo.create_api_key(proj.id, name="gw-key")
    await repo.upsert_routing_policy(
        proj.id,
        "fast",
        "priority",
        [{"provider": "fake", "model": "fake-fast", "priority": 0}],
    )

    # Wire gateway with DB key loader + FakeProvider over ASGI + IngestWorker sink
    fake_app = create_fake_provider_app()
    fake_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=fake_app), base_url="http://fake.local"
    )
    reg = PluginRegistry()
    reg.register_builtins()
    reg.register(FakeProvider(client=fake_client))

    emitter = EventEmitter(sink=worker.handle_batch, flush_interval_s=0.05)
    crypto = EnvelopeCrypto(settings.master_key)
    gw_app = create_gateway_app(
        settings=settings,
        registry=reg,
        key_loader=build_db_key_loader(db, crypto),
        emitter=emitter,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=gw_app), base_url="http://gw.local"
    ) as gw_client:
        r = await gw_client.post(
            "/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {raw_key}",
                "X-Meridian-User": "u-123",
                "X-Meridian-Trace-Id": "00000000-0000-0000-0000-000000000099",
            },
            json={"model": "fast", "messages": [{"role": "user", "content": "Hello analytics"}]},
        )
        assert r.status_code == 200
        await emitter.flush_now()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=cp_app), base_url="http://cp.local"
    ) as cp_client:
        hdrs = {"X-Meridian-Admin-Token": "secret-admin"}
        summary = (
            await cp_client.get(f"/analytics/v1/summary?project_id={proj.id}", headers=hdrs)
        ).json()
        assert summary["total_requests"] == 1
        assert summary["total_cost_usd"] >= 0

        reqs = (
            await cp_client.get(f"/analytics/v1/requests?project_id={proj.id}", headers=hdrs)
        ).json()
        assert len(reqs) == 1
        assert reqs[0]["end_user"] == "u-123"

        trace = (
            await cp_client.get(
                "/analytics/v1/traces/00000000-0000-0000-0000-000000000099", headers=hdrs
            )
        ).json()
        assert len(trace["spans"]) == 1

    # AlertEngine fires once per window when error_rate exceeds threshold
    alert_engine = AlertEngine(reg, window_seconds=300.0)
    rules = [
        {
            "id": "r-err",
            "name": "high-errors",
            "condition": {"metric": "error_rate", "gt": 0.05, "severity": "critical"},
            "channels": [{"type": "email"}],
        }
    ]
    fired1 = await alert_engine.evaluate_summary(
        project_id=proj.id, org_id=org.id, rules=rules, summary={"error_rate": 0.25}
    )
    fired2 = await alert_engine.evaluate_summary(
        project_id=proj.id, org_id=org.id, rules=rules, summary={"error_rate": 0.30}
    )
    assert len(fired1) == 1
    assert len(fired2) == 0  # Deduplicated within window

    await fake_client.aclose()
    await db.close()
