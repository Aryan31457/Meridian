from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator, TypeEngine


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(UTC)


class UUIDStr(TypeDecorator[str]):
    """Stores native UUID on PostgreSQL and String(36) on SQLite while returning str."""

    impl = String(36)
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PG_UUID(as_uuid=False))
        return dialect.type_descriptor(String(36))

    def process_bind_param(self, value: str | None, dialect: Dialect) -> str | None:
        if value is None:
            return None
        return str(value)

    def process_result_value(self, value: Any, dialect: Dialect) -> str | None:
        if value is None:
            return None
        return str(value)


class StringArray(TypeDecorator[list[str]]):
    """Stores TEXT[] on PostgreSQL and JSON array on SQLite."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(ARRAY(Text))
        return dialect.type_descriptor(JSON())


class FloatArray(TypeDecorator[list[float]]):
    """Stores NUMERIC[] on PostgreSQL and JSON array on SQLite."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(ARRAY(Numeric))
        return dialect.type_descriptor(JSON())

    def process_result_value(self, value: Any, dialect: Dialect) -> list[float] | None:
        if value is None:
            return None
        return [float(x) for x in value]


JSONVariant = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    pass


class Org(Base):
    __tablename__ = "orgs"

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Membership(Base):
    __tablename__ = "memberships"

    org_id: Mapped[str] = mapped_column(
        UUIDStr(), ForeignKey("orgs.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        UUIDStr(), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_project_org_name"),)

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    org_id: Mapped[str] = mapped_column(
        UUIDStr(), ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    retention_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    store_bodies: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ApiKey(Base):
    __tablename__ = "api_keys"
    __table_args__ = (Index("ix_api_keys_prefix", "prefix"),)

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(
        UUIDStr(), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), default="default", nullable=False)
    prefix: Mapped[str] = mapped_column(String(32), nullable=False)
    key_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    scopes: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    model_allowlist: Mapped[list[str] | None] = mapped_column(StringArray(), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ProviderCredential(Base):
    __tablename__ = "provider_credentials"

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    org_id: Mapped[str] = mapped_column(
        UUIDStr(), ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    encrypted_secret: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    encrypted_data_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    key_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class RoutingPolicy(Base):
    __tablename__ = "routing_policies"
    __table_args__ = (UniqueConstraint("project_id", "alias", name="uq_routing_proj_alias"),)

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(
        UUIDStr(), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    alias: Mapped[str] = mapped_column(String(128), nullable=False)
    strategy: Mapped[str] = mapped_column(String(32), default="priority", nullable=False)
    targets: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONVariant, default=list, nullable=False
    )
    retry: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)


class Budget(Base):
    __tablename__ = "budgets"

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)  # org | project | key
    scope_id: Mapped[str] = mapped_column(UUIDStr(), nullable=False, index=True)
    window: Mapped[str] = mapped_column(String(16), nullable=False)  # day | month
    limit_usd: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    thresholds: Mapped[list[float]] = mapped_column(
        FloatArray(), default=lambda: [0.5, 0.8, 1.0], nullable=False
    )


class RateLimit(Base):
    __tablename__ = "rate_limits"

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_id: Mapped[str] = mapped_column(UUIDStr(), nullable=False, index=True)
    rpm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tpm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_concurrency: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fail_mode: Mapped[str] = mapped_column(String(16), default="open", nullable=False)


class Prompt(Base):
    __tablename__ = "prompts"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_prompt_proj_name"),)

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(
        UUIDStr(), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class PromptVersion(Base):
    __tablename__ = "prompt_versions"
    __table_args__ = (UniqueConstraint("prompt_id", "version", name="uq_prompt_ver"),)

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    prompt_id: Mapped[str] = mapped_column(
        UUIDStr(), ForeignKey("prompts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    template: Mapped[list[dict[str, Any]]] = mapped_column(JSONVariant, nullable=False)
    variables_schema: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, default=dict, nullable=False
    )
    created_by: Mapped[str | None] = mapped_column(UUIDStr(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class PromptDeployment(Base):
    __tablename__ = "prompt_deployments"

    prompt_id: Mapped[str] = mapped_column(
        UUIDStr(), ForeignKey("prompts.id", ondelete="CASCADE"), primary_key=True
    )
    environment: Mapped[str] = mapped_column(String(32), primary_key=True)
    split: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONVariant, default=list, nullable=False
    )


class CachePolicy(Base):
    __tablename__ = "cache_policies"
    __table_args__ = (UniqueConstraint("project_id", "route", name="uq_cache_proj_route"),)

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(UUIDStr(), nullable=False, index=True)
    route: Mapped[str] = mapped_column(String(128), default="*", nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="semantic", nullable=False)
    ttl_seconds: Mapped[int] = mapped_column(Integer, default=3600, nullable=False)
    similarity_threshold: Mapped[float] = mapped_column(default=0.92, nullable=False)


class CacheEntry(Base):
    __tablename__ = "cache_entries"
    __table_args__ = (Index("ix_cache_proj_fp", "project_id", "fingerprint"),)

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(UUIDStr(), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(JSONVariant, nullable=False)
    response: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Dataset(Base):
    __tablename__ = "datasets"

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(UUIDStr(), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class DatasetItem(Base):
    __tablename__ = "dataset_items"

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    dataset_id: Mapped[str] = mapped_column(
        UUIDStr(), ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    input: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False)
    expected: Mapped[Any | None] = mapped_column(JSONVariant, nullable=True)
    rubric: Mapped[str | None] = mapped_column(Text, nullable=True)
    human_label: Mapped[float | None] = mapped_column(nullable=True)


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(UUIDStr(), nullable=False, index=True)
    dataset_id: Mapped[str] = mapped_column(UUIDStr(), nullable=False)
    target: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False)
    evaluators: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"), nullable=False)


class EvalScore(Base):
    __tablename__ = "eval_scores"

    run_id: Mapped[str] = mapped_column(
        UUIDStr(), ForeignKey("eval_runs.id", ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True)
    evaluator: Mapped[str] = mapped_column(String(64), primary_key=True)
    score: Mapped[float] = mapped_column(nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)


class GuardrailPolicy(Base):
    __tablename__ = "guardrail_policies"

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(UUIDStr(), unique=True, nullable=False)
    chain: Mapped[list[dict[str, Any]]] = mapped_column(JSONVariant, default=list, nullable=False)


class AlertRule(Base):
    __tablename__ = "alert_rules"

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(UUIDStr(), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), default="default-rule", nullable=False)
    condition: Mapped[dict[str, Any]] = mapped_column(JSONVariant, nullable=False)
    channels: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONVariant, default=list, nullable=False
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    org_id: Mapped[str | None] = mapped_column(UUIDStr(), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(200), nullable=False)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    target_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    diff: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class PluginModuleConfig(Base):
    """Persisted enablement and runtime configuration for a Meridian plugin module."""

    __tablename__ = "plugin_module_configs"
    __table_args__ = (UniqueConstraint("plugin_kind", "plugin_name", name="uq_plugin_kind_name"),)

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    plugin_kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    plugin_name: Mapped[str] = mapped_column(String(128), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class ServiceConnection(Base):
    """MongoDB-style named connection profile for Kafka, ClickHouse, Redis, providers, or sinks."""

    __tablename__ = "service_connections"
    __table_args__ = (UniqueConstraint("name", name="uq_service_connection_name"),)

    id: Mapped[str] = mapped_column(UUIDStr(), primary_key=True, default=_uuid_str)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    connector_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(32), default="stream", nullable=False)
    color: Mapped[str] = mapped_column(String(32), default="#38bdf8", nullable=False)
    tags: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="untested", nullable=False)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )
