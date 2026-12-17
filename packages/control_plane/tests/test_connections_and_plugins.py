from __future__ import annotations

import httpx
from meridian_common.db import DatabaseManager
from meridian_common.settings import MeridianSettings
from meridian_control_plane.app import create_control_plane_app


async def test_plugin_module_configuration_and_secret_masking() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_schema()
    settings = MeridianSettings(admin_token="secret-admin")
    cp_app = create_control_plane_app(settings=settings, db=db)
    hdrs = {"X-Meridian-Admin-Token": "secret-admin", "X-Meridian-Role": "owner"}

    transport = httpx.ASGITransport(app=cp_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://cp.local") as client:
        plugins = (await client.get("/admin/v1/plugins", headers=hdrs)).json()
        names = {(p["kind"], p["name"]) for p in plugins}
        assert ("provider", "openai") in names
        assert ("sink", "clickhouse") in names
        assert ("guardrail", "pii_redactor") in names

        slack_res = await client.put(
            "/admin/v1/plugins/notifier/slack",
            json={
                "enabled": True,
                "config": {
                    "allow_private_urls": True,
                    "default_webhook_url": "https://hooks.slack.com/services/T00/B00/SECRET1234",
                },
            },
            headers=hdrs,
        )
        assert slack_res.status_code == 200
        slack_data = slack_res.json()
        assert slack_data["enabled"] is True
        assert "***" in slack_data["config"]["default_webhook_url"]
        assert "SECRET1234" not in slack_data["config"]["default_webhook_url"]

        disable_res = await client.put(
            "/admin/v1/plugins/guardrail/pii_redactor",
            json={"enabled": False, "config": {"mode": "mask"}},
            headers=hdrs,
        )
        assert disable_res.status_code == 200
        assert disable_res.json()["enabled"] is False
        assert cp_app.state.registry.is_enabled("guardrail", "pii_redactor") is False

    await db.close()


async def test_named_service_connections_crud_and_multi_kafka() -> None:
    db = DatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_schema()
    settings = MeridianSettings(admin_token="secret-admin", kafka_enabled=False)
    cp_app = create_control_plane_app(settings=settings, db=db)
    hdrs = {"X-Meridian-Admin-Token": "secret-admin", "X-Meridian-Role": "owner"}

    async with cp_app.router.lifespan_context(cp_app):
        transport = httpx.ASGITransport(app=cp_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://cp.local") as client:
            types = (await client.get("/admin/v1/connector-types", headers=hdrs)).json()
            assert any(t["connector_type"] == "kafka" for t in types)

            # Seeded default connections exist
            seeded = (await client.get("/admin/v1/connections", headers=hdrs)).json()
            assert len(seeded) >= 3

            # Create two named Kafka bootstrap connections (MongoDB-style)
            c1 = await client.post(
                "/admin/v1/connections",
                json={
                    "name": "Prod Kafka US-East",
                    "connector_type": "kafka",
                    "color": "#10b981",
                    "tags": ["prod", "us-east"],
                    "enabled": False,
                    "config": {
                        "bootstrap_servers": "10.10.1.5:9092,10.10.1.6:9092",
                        "topics": "meridian.requests, meridian.spans",
                        "group_id": "meridian-prod",
                        "sasl_password": "super-secret-password",
                    },
                },
                headers=hdrs,
            )
            assert c1.status_code == 200
            c1_data = c1.json()
            assert c1_data["name"] == "Prod Kafka US-East"
            assert "***" in c1_data["config"]["sasl_password"]

            # Duplicate name rejected
            dup = await client.post(
                "/admin/v1/connections",
                json={
                    "name": "Prod Kafka US-East",
                    "connector_type": "kafka",
                    "enabled": False,
                    "config": {"bootstrap_servers": "10.10.1.9:9092"},
                },
                headers=hdrs,
            )
            assert dup.status_code == 409

            # Update preserves masked secret
            upd = await client.patch(
                f"/admin/v1/connections/{c1_data['id']}",
                json={
                    "name": "Prod Kafka Primary",
                    "config": {
                        "bootstrap_servers": "10.10.1.5:9092",
                        "sasl_password": c1_data["config"]["sasl_password"],
                    },
                },
                headers=hdrs,
            )
            assert upd.status_code == 200
            assert upd.json()["name"] == "Prod Kafka Primary"
            saved_row = await cp_app.state.repo.get_connection(c1_data["id"])
            assert saved_row is not None
            assert saved_row.config["sasl_password"] == "super-secret-password"

            # Webhook validation test endpoint
            test_res = await client.post(
                "/admin/v1/connections/test",
                json={
                    "connector_type": "webhook",
                    "config": {"webhook_url": "http://127.0.0.1:9999/hook", "allow_private_urls": False},
                },
                headers=hdrs,
            )
            assert test_res.status_code == 200
            assert test_res.json()["ok"] is False

            # Explore endpoint
            exp = await client.get(f"/admin/v1/connections/{c1_data['id']}/explore", headers=hdrs)
            assert exp.status_code == 200
            exp_data = exp.json()
            assert exp_data["connection"]["id"] == c1_data["id"]
            assert "requests" in exp_data and "spans" in exp_data and "summary" in exp_data

            # Delete connection
            del_res = await client.delete(
                f"/admin/v1/connections/{c1_data['id']}", headers=hdrs
            )
            assert del_res.status_code == 200
            assert del_res.json()["deleted"] is True
