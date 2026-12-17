from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from meridian_common.crypto import EnvelopeCrypto, generate_api_key
from meridian_common.db.models import (
    AlertRule,
    ApiKey,
    AuditLog,
    Budget,
    CachePolicy,
    GuardrailPolicy,
    Membership,
    Org,
    PluginModuleConfig,
    Project,
    Prompt,
    PromptDeployment,
    PromptVersion,
    ProviderCredential,
    RateLimit,
    RoutingPolicy,
    ServiceConnection,
    User,
)
from meridian_common.db.session import DatabaseManager
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


class ControlPlaneRepository:
    """Single tenant-isolated repository layer for all control-plane persistence."""

    def __init__(self, db: DatabaseManager, crypto: EnvelopeCrypto) -> None:
        self.db = db
        self.crypto = crypto

    async def write_audit(
        self,
        sess: AsyncSession,
        *,
        org_id: str | None,
        actor: str,
        action: str,
        target_type: str,
        target_id: str,
        diff: dict[str, Any] | None = None,
    ) -> None:
        sess.add(
            AuditLog(
                org_id=org_id,
                actor=actor,
                action=action,
                target_type=target_type,
                target_id=target_id,
                diff=diff,
            )
        )

    async def create_org(self, name: str, *, actor: str = "system") -> Org:
        async with self.db.session() as sess:
            org = Org(name=name)
            sess.add(org)
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=org.id,
                actor=actor,
                action="org.create",
                target_type="org",
                target_id=org.id,
                diff={"name": name},
            )
            return org

    async def list_orgs(self, org_id: str | None = None) -> list[Org]:
        async with self.db.session() as sess:
            stmt = select(Org)
            if org_id:
                stmt = stmt.where(Org.id == org_id)
            return list((await sess.execute(stmt)).scalars().all())

    async def create_user_membership(
        self, org_id: str, email: str, role: str, *, actor: str = "system"
    ) -> tuple[User, Membership]:
        async with self.db.session() as sess:
            user = (
                await sess.execute(select(User).where(User.email == email))
            ).scalar_one_or_none()
            if user is None:
                user = User(email=email)
                sess.add(user)
                await sess.flush()
            mem = Membership(org_id=org_id, user_id=user.id, role=role)
            sess.add(mem)
            await self.write_audit(
                sess,
                org_id=org_id,
                actor=actor,
                action="membership.create",
                target_type="membership",
                target_id=f"{org_id}:{user.id}",
                diff={"email": email, "role": role},
            )
            return user, mem

    async def create_project(
        self,
        org_id: str,
        name: str,
        *,
        retention_days: int = 30,
        store_bodies: bool = True,
        actor: str = "system",
    ) -> Project:
        async with self.db.session() as sess:
            proj = Project(
                org_id=org_id,
                name=name,
                retention_days=retention_days,
                store_bodies=store_bodies,
            )
            sess.add(proj)
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=org_id,
                actor=actor,
                action="project.create",
                target_type="project",
                target_id=proj.id,
                diff={"name": name},
            )
            return proj

    async def list_projects(self, org_id: str | None = None) -> list[Project]:
        async with self.db.session() as sess:
            stmt = select(Project)
            if org_id:
                stmt = stmt.where(Project.org_id == org_id)
            return list((await sess.execute(stmt)).scalars().all())

    async def get_project_scoped(self, project_id: str, org_id: str | None) -> Project | None:
        async with self.db.session() as sess:
            stmt = select(Project).where(Project.id == project_id)
            if org_id:
                stmt = stmt.where(Project.org_id == org_id)
            return (await sess.execute(stmt)).scalar_one_or_none()

    async def create_api_key(
        self,
        project_id: str,
        *,
        name: str = "default",
        scopes: list[str] | None = None,
        model_allowlist: list[str] | None = None,
        expires_at: datetime | None = None,
        actor: str = "system",
    ) -> tuple[ApiKey, str]:
        raw_key, prefix, key_hash = generate_api_key()
        async with self.db.session() as sess:
            proj = (
                await sess.execute(select(Project).where(Project.id == project_id))
            ).scalar_one()
            rec = ApiKey(
                project_id=project_id,
                name=name,
                prefix=prefix,
                key_hash=key_hash,
                scopes=scopes or ["chat", "embeddings"],
                model_allowlist=model_allowlist,
                expires_at=expires_at,
            )
            sess.add(rec)
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=proj.org_id,
                actor=actor,
                action="api_key.create",
                target_type="api_key",
                target_id=rec.id,
                diff={"prefix": prefix, "project_id": project_id},
            )
            return rec, raw_key

    async def list_api_keys(self, project_id: str, org_id: str | None = None) -> list[ApiKey]:
        async with self.db.session() as sess:
            stmt = select(ApiKey).join(Project, ApiKey.project_id == Project.id).where(
                ApiKey.project_id == project_id
            )
            if org_id:
                stmt = stmt.where(Project.org_id == org_id)
            return list((await sess.execute(stmt)).scalars().all())

    async def revoke_api_key(
        self, key_id: str, *, org_id: str | None = None, actor: str = "system"
    ) -> ApiKey | None:
        async with self.db.session() as sess:
            stmt = select(ApiKey).join(Project, ApiKey.project_id == Project.id).where(
                ApiKey.id == key_id
            )
            if org_id:
                stmt = stmt.where(Project.org_id == org_id)
            key = (await sess.execute(stmt)).scalar_one_or_none()
            if key is None:
                return None
            key.revoked_at = datetime.now(UTC)
            proj = (
                await sess.execute(select(Project).where(Project.id == key.project_id))
            ).scalar_one()
            await self.write_audit(
                sess,
                org_id=proj.org_id,
                actor=actor,
                action="api_key.revoke",
                target_type="api_key",
                target_id=key.id,
            )
            return key

    async def store_provider_credential(
        self,
        org_id: str,
        provider: str,
        api_key: str,
        *,
        base_url: str | None = None,
        actor: str = "system",
    ) -> ProviderCredential:
        env = self.crypto.encrypt_secret(api_key, aad=org_id)
        async with self.db.session() as sess:
            cred = ProviderCredential(
                org_id=org_id,
                provider=provider,
                base_url=base_url,
                encrypted_secret=env.ciphertext,
                encrypted_data_key=env.encrypted_data_key,
                key_version=env.key_version,
            )
            sess.add(cred)
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=org_id,
                actor=actor,
                action="credential.create",
                target_type="provider_credential",
                target_id=cred.id,
                diff={"provider": provider, "base_url": base_url},
            )
            return cred

    async def list_credentials(self, org_id: str) -> list[ProviderCredential]:
        async with self.db.session() as sess:
            stmt = select(ProviderCredential).where(ProviderCredential.org_id == org_id)
            return list((await sess.execute(stmt)).scalars().all())

    async def upsert_routing_policy(
        self,
        project_id: str,
        alias: str,
        strategy: str,
        targets: list[dict[str, Any]],
        retry: dict[str, Any] | None = None,
        *,
        actor: str = "system",
    ) -> RoutingPolicy:
        async with self.db.session() as sess:
            stmt = select(RoutingPolicy).where(
                RoutingPolicy.project_id == project_id, RoutingPolicy.alias == alias
            )
            policy = (await sess.execute(stmt)).scalar_one_or_none()
            if policy is None:
                policy = RoutingPolicy(
                    project_id=project_id,
                    alias=alias,
                    strategy=strategy,
                    targets=targets,
                    retry=retry or {},
                )
                sess.add(policy)
            else:
                policy.strategy = strategy
                policy.targets = targets
                policy.retry = retry or {}
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=None,
                actor=actor,
                action="routing_policy.upsert",
                target_type="routing_policy",
                target_id=policy.id,
                diff={"alias": alias, "strategy": strategy},
            )
            return policy

    async def list_routing_policies(self, project_id: str) -> list[RoutingPolicy]:
        async with self.db.session() as sess:
            stmt = select(RoutingPolicy).where(RoutingPolicy.project_id == project_id)
            return list((await sess.execute(stmt)).scalars().all())

    async def upsert_budget(
        self,
        scope_type: str,
        scope_id: str,
        window: str,
        limit_usd: float,
        *,
        actor: str = "system",
    ) -> Budget:
        async with self.db.session() as sess:
            bud = Budget(
                scope_type=scope_type,
                scope_id=scope_id,
                window=window,
                limit_usd=Decimal(str(limit_usd)),
            )
            sess.add(bud)
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=None,
                actor=actor,
                action="budget.create",
                target_type="budget",
                target_id=bud.id,
                diff={"scope_type": scope_type, "limit_usd": limit_usd},
            )
            return bud

    async def list_budgets(self, scope_id: str | None = None) -> list[Budget]:
        async with self.db.session() as sess:
            stmt = select(Budget)
            if scope_id:
                stmt = stmt.where(Budget.scope_id == scope_id)
            return list((await sess.execute(stmt)).scalars().all())

    async def upsert_rate_limit(
        self,
        scope_type: str,
        scope_id: str,
        *,
        rpm: int | None,
        tpm: int | None,
        max_concurrency: int | None,
        fail_mode: str = "open",
        actor: str = "system",
    ) -> RateLimit:
        async with self.db.session() as sess:
            rl = RateLimit(
                scope_type=scope_type,
                scope_id=scope_id,
                rpm=rpm,
                tpm=tpm,
                max_concurrency=max_concurrency,
                fail_mode=fail_mode,
            )
            sess.add(rl)
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=None,
                actor=actor,
                action="rate_limit.create",
                target_type="rate_limit",
                target_id=rl.id,
                diff={"rpm": rpm, "tpm": tpm, "fail_mode": fail_mode},
            )
            return rl

    async def upsert_guardrail_policy(
        self, project_id: str, chain: list[dict[str, Any]], *, actor: str = "system"
    ) -> GuardrailPolicy:
        async with self.db.session() as sess:
            gp = (
                await sess.execute(
                    select(GuardrailPolicy).where(GuardrailPolicy.project_id == project_id)
                )
            ).scalar_one_or_none()
            if gp is None:
                gp = GuardrailPolicy(project_id=project_id, chain=chain)
                sess.add(gp)
            else:
                gp.chain = chain
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=None,
                actor=actor,
                action="guardrail_policy.upsert",
                target_type="guardrail_policy",
                target_id=gp.id,
                diff={"chain_len": len(chain)},
            )
            return gp

    async def upsert_cache_policy(
        self,
        project_id: str,
        route: str,
        mode: str,
        ttl_seconds: int,
        similarity_threshold: float,
    ) -> CachePolicy:
        async with self.db.session() as sess:
            cp = (
                await sess.execute(
                    select(CachePolicy).where(
                        CachePolicy.project_id == project_id, CachePolicy.route == route
                    )
                )
            ).scalar_one_or_none()
            if cp is None:
                cp = CachePolicy(
                    project_id=project_id,
                    route=route,
                    mode=mode,
                    ttl_seconds=ttl_seconds,
                    similarity_threshold=similarity_threshold,
                )
                sess.add(cp)
            else:
                cp.mode = mode
                cp.ttl_seconds = ttl_seconds
                cp.similarity_threshold = similarity_threshold
            await sess.flush()
            return cp

    async def create_prompt_version(
        self,
        project_id: str,
        name: str,
        template: list[dict[str, Any]],
        variables_schema: dict[str, Any] | None = None,
        *,
        actor: str = "system",
    ) -> tuple[Prompt, PromptVersion]:
        async with self.db.session() as sess:
            prompt = (
                await sess.execute(
                    select(Prompt).where(Prompt.project_id == project_id, Prompt.name == name)
                )
            ).scalar_one_or_none()
            if prompt is None:
                prompt = Prompt(project_id=project_id, name=name)
                sess.add(prompt)
                await sess.flush()
            existing_vers = (
                await sess.execute(
                    select(PromptVersion).where(PromptVersion.prompt_id == prompt.id)
                )
            ).scalars().all()
            next_ver = max((v.version for v in existing_vers), default=0) + 1
            pv = PromptVersion(
                prompt_id=prompt.id,
                version=next_ver,
                template=template,
                variables_schema=variables_schema or {},
            )
            sess.add(pv)
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=None,
                actor=actor,
                action="prompt_version.create",
                target_type="prompt",
                target_id=prompt.id,
                diff={"name": name, "version": next_ver},
            )
            return prompt, pv

    async def deploy_prompt(
        self,
        prompt_id: str,
        environment: str,
        split: list[dict[str, Any]],
        *,
        actor: str = "system",
    ) -> PromptDeployment:
        async with self.db.session() as sess:
            dep = (
                await sess.execute(
                    select(PromptDeployment).where(
                        PromptDeployment.prompt_id == prompt_id,
                        PromptDeployment.environment == environment,
                    )
                )
            ).scalar_one_or_none()
            if dep is None:
                dep = PromptDeployment(prompt_id=prompt_id, environment=environment, split=split)
                sess.add(dep)
            else:
                dep.split = split
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=None,
                actor=actor,
                action="prompt.deploy",
                target_type="prompt_deployment",
                target_id=f"{prompt_id}:{environment}",
                diff={"split": split},
            )
            return dep

    async def list_prompts(self, project_id: str) -> list[dict[str, Any]]:
        async with self.db.session() as sess:
            prompts = (
                await sess.execute(select(Prompt).where(Prompt.project_id == project_id))
            ).scalars().all()
            out: list[dict[str, Any]] = []
            for p in prompts:
                vers = (
                    await sess.execute(
                        select(PromptVersion).where(PromptVersion.prompt_id == p.id)
                    )
                ).scalars().all()
                deps = (
                    await sess.execute(
                        select(PromptDeployment).where(PromptDeployment.prompt_id == p.id)
                    )
                ).scalars().all()
                out.append(
                    {
                        "id": p.id,
                        "name": p.name,
                        "versions": [
                            {
                                "version": v.version,
                                "template": v.template,
                                "variables_schema": v.variables_schema,
                            }
                            for v in vers
                        ],
                        "deployments": [
                            {"environment": d.environment, "split": d.split} for d in deps
                        ],
                    }
                )
            return out

    async def create_alert_rule(
        self,
        project_id: str,
        name: str,
        condition: dict[str, Any],
        channels: list[dict[str, Any]],
        *,
        actor: str = "system",
    ) -> AlertRule:
        async with self.db.session() as sess:
            rule = AlertRule(
                project_id=project_id,
                name=name,
                condition=condition,
                channels=channels,
                enabled=True,
            )
            sess.add(rule)
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=None,
                actor=actor,
                action="alert_rule.create",
                target_type="alert_rule",
                target_id=rule.id,
                diff={"name": name},
            )
            return rule

    async def list_alert_rules(self, project_id: str) -> list[AlertRule]:
        async with self.db.session() as sess:
            stmt = select(AlertRule).where(AlertRule.project_id == project_id)
            return list((await sess.execute(stmt)).scalars().all())

    async def list_audit_logs(self, org_id: str | None = None, limit: int = 100) -> list[AuditLog]:
        async with self.db.session() as sess:
            stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
            if org_id:
                stmt = stmt.where(AuditLog.org_id == org_id)
            return list((await sess.execute(stmt)).scalars().all())

    async def list_plugin_configs(self) -> list[PluginModuleConfig]:
        async with self.db.session() as sess:
            stmt = select(PluginModuleConfig).order_by(
                PluginModuleConfig.plugin_kind, PluginModuleConfig.plugin_name
            )
            return list((await sess.execute(stmt)).scalars().all())

    async def upsert_plugin_config(
        self,
        plugin_kind: str,
        plugin_name: str,
        *,
        enabled: bool,
        config: dict[str, Any],
        actor: str = "system",
    ) -> PluginModuleConfig:
        async with self.db.session() as sess:
            row = (
                await sess.execute(
                    select(PluginModuleConfig).where(
                        PluginModuleConfig.plugin_kind == plugin_kind,
                        PluginModuleConfig.plugin_name == plugin_name,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = PluginModuleConfig(
                    plugin_kind=plugin_kind,
                    plugin_name=plugin_name,
                    enabled=enabled,
                    config=config,
                )
                sess.add(row)
            else:
                row.enabled = enabled
                row.config = config
                row.updated_at = datetime.now(UTC)
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=None,
                actor=actor,
                action="plugin.configure",
                target_type="plugin",
                target_id=f"{plugin_kind}:{plugin_name}",
                diff={"enabled": enabled, "keys": sorted(config.keys())},
            )
            return row

    async def list_connections(self) -> list[ServiceConnection]:
        async with self.db.session() as sess:
            stmt = select(ServiceConnection).order_by(ServiceConnection.created_at.asc())
            return list((await sess.execute(stmt)).scalars().all())

    async def get_connection(self, conn_id: str) -> ServiceConnection | None:
        async with self.db.session() as sess:
            return (
                await sess.execute(select(ServiceConnection).where(ServiceConnection.id == conn_id))
            ).scalar_one_or_none()

    async def create_connection(
        self,
        *,
        name: str,
        connector_type: str,
        category: str,
        color: str,
        tags: list[str],
        enabled: bool,
        config: dict[str, Any],
        status: str = "untested",
        last_error: str | None = None,
        actor: str = "system",
    ) -> ServiceConnection:
        async with self.db.session() as sess:
            existing = (
                await sess.execute(select(ServiceConnection).where(ServiceConnection.name == name))
            ).scalar_one_or_none()
            if existing is not None:
                raise ValueError(f"Connection named '{name}' already exists")
            row = ServiceConnection(
                name=name,
                connector_type=connector_type,
                category=category,
                color=color,
                tags=tags,
                enabled=enabled,
                config=config,
                status=status,
                last_error=last_error,
            )
            sess.add(row)
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=None,
                actor=actor,
                action="connection.create",
                target_type="service_connection",
                target_id=row.id,
                diff={"name": name, "connector_type": connector_type, "enabled": enabled},
            )
            return row

    async def update_connection(
        self,
        conn_id: str,
        *,
        name: str | None = None,
        color: str | None = None,
        tags: list[str] | None = None,
        enabled: bool | None = None,
        config: dict[str, Any] | None = None,
        status: str | None = None,
        last_tested_at: datetime | None = None,
        last_error: str | None = None,
        clear_error: bool = False,
        actor: str = "system",
    ) -> ServiceConnection | None:
        async with self.db.session() as sess:
            row = (
                await sess.execute(select(ServiceConnection).where(ServiceConnection.id == conn_id))
            ).scalar_one_or_none()
            if row is None:
                return None
            if name is not None and name != row.name:
                dup = (
                    await sess.execute(
                        select(ServiceConnection).where(
                            ServiceConnection.name == name,
                            ServiceConnection.id != conn_id,
                        )
                    )
                ).scalar_one_or_none()
                if dup is not None:
                    raise ValueError(f"Connection named '{name}' already exists")
                row.name = name
            if color is not None:
                row.color = color
            if tags is not None:
                row.tags = tags
            if enabled is not None:
                row.enabled = enabled
            if config is not None:
                row.config = config
            if status is not None:
                row.status = status
            if last_tested_at is not None:
                row.last_tested_at = last_tested_at
            if clear_error:
                row.last_error = None
            elif last_error is not None:
                row.last_error = last_error
            row.updated_at = datetime.now(UTC)
            await sess.flush()
            await self.write_audit(
                sess,
                org_id=None,
                actor=actor,
                action="connection.update",
                target_type="service_connection",
                target_id=row.id,
                diff={"name": row.name, "enabled": row.enabled},
            )
            return row

    async def delete_connection(self, conn_id: str, *, actor: str = "system") -> bool:
        async with self.db.session() as sess:
            row = (
                await sess.execute(select(ServiceConnection).where(ServiceConnection.id == conn_id))
            ).scalar_one_or_none()
            if row is None:
                return False
            name = row.name
            await sess.delete(row)
            await self.write_audit(
                sess,
                org_id=None,
                actor=actor,
                action="connection.delete",
                target_type="service_connection",
                target_id=conn_id,
                diff={"name": name},
            )
            return True
