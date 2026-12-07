from __future__ import annotations

from typing import Any

from meridian_common.crypto import EnvelopeCrypto
from meridian_common.db.models import (
    ApiKey,
    Budget,
    CachePolicy,
    GuardrailPolicy,
    Project,
    ProviderCredential,
    RateLimit,
    RoutingPolicy,
)
from meridian_common.db.session import DatabaseManager
from meridian_gateway.auth.verifier import KeyRecord
from sqlalchemy import select


def build_db_key_loader(db: DatabaseManager, crypto: EnvelopeCrypto):
    """Build a KeyLoader bridging Control Plane Postgres/SQLite tables into Gateway KeyRecord."""

    async def _load(prefix: str) -> list[KeyRecord]:
        async with db.session() as sess:
            rows = (
                await sess.execute(select(ApiKey).where(ApiKey.prefix == prefix))
            ).scalars().all()
            records: list[KeyRecord] = []
            for k in rows:
                proj = (
                    await sess.execute(select(Project).where(Project.id == k.project_id))
                ).scalar_one_or_none()
                if proj is None:
                    continue

                # Routing policies
                pols = (
                    await sess.execute(
                        select(RoutingPolicy).where(RoutingPolicy.project_id == proj.id)
                    )
                ).scalars().all()
                routing_map: dict[str, dict[str, Any]] = {
                    p.alias: {"strategy": p.strategy, "targets": p.targets, "retry": p.retry}
                    for p in pols
                }

                # Guardrails
                gp = (
                    await sess.execute(
                        select(GuardrailPolicy).where(GuardrailPolicy.project_id == proj.id)
                    )
                ).scalar_one_or_none()

                # Cache policy
                cps = (
                    await sess.execute(
                        select(CachePolicy).where(CachePolicy.project_id == proj.id)
                    )
                ).scalars().all()
                cache_map: dict[str, Any] = {
                    c.route: {
                        "mode": c.mode,
                        "ttl_seconds": c.ttl_seconds,
                        "similarity_threshold": c.similarity_threshold,
                    }
                    for c in cps
                }

                # Rate limits & budgets
                rl = (
                    await sess.execute(
                        select(RateLimit).where(RateLimit.scope_id == proj.id)
                    )
                ).scalar_one_or_none()
                buds = (
                    await sess.execute(select(Budget).where(Budget.scope_id == proj.id))
                ).scalars().all()
                daily_bud = next((float(b.limit_usd) for b in buds if b.window == "day"), None)
                monthly_bud = next((float(b.limit_usd) for b in buds if b.window == "month"), None)

                # Decrypted provider credentials for the org
                creds_rows = (
                    await sess.execute(
                        select(ProviderCredential).where(ProviderCredential.org_id == proj.org_id)
                    )
                ).scalars().all()
                creds_map: dict[str, dict[str, str]] = {}
                for cr in creds_rows:
                    plain = crypto.decrypt_secret(
                        cr.encrypted_secret, cr.encrypted_data_key, aad=proj.org_id
                    )
                    entry: dict[str, str] = {"api_key": plain}
                    if cr.base_url:
                        entry["base_url"] = cr.base_url
                    creds_map[cr.provider] = entry

                records.append(
                    KeyRecord(
                        key_id=k.id,
                        project_id=proj.id,
                        org_id=proj.org_id,
                        prefix=k.prefix,
                        key_hash=k.key_hash,
                        scopes=list(k.scopes),
                        model_allowlist=list(k.model_allowlist) if k.model_allowlist else None,
                        expires_at_epoch=k.expires_at.timestamp() if k.expires_at else None,
                        revoked=k.revoked_at is not None,
                        store_bodies=proj.store_bodies,
                        fail_mode=rl.fail_mode if rl else "open",
                        rpm_limit=rl.rpm if rl else None,
                        tpm_limit=rl.tpm if rl else None,
                        max_concurrency=rl.max_concurrency if rl else None,
                        daily_budget_usd=daily_bud,
                        monthly_budget_usd=monthly_bud,
                        routing_policies=routing_map,
                        guardrail_chain=list(gp.chain) if gp else [],
                        cache_policy=cache_map,
                        provider_credentials=creds_map,
                    )
                )
            return records

    return _load
