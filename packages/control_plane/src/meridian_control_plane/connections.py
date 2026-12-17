from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx
import structlog
from meridian_common.db.models import ServiceConnection
from meridian_common.plugins import PluginKind
from meridian_common.settings import MeridianSettings
from meridian_ingest import AnalyticsStore, IngestWorker
from meridian_plugins.notifiers.notifiers import validate_public_url
from meridian_plugins.registry import PluginRegistry

from meridian_control_plane.repository import ControlPlaneRepository

logger = structlog.get_logger(__name__)


def _schema_field(
    key: str,
    label: str,
    field_type: str = "string",
    *,
    default: Any = None,
    placeholder: str = "",
    description: str = "",
    required: bool = False,
    secret: bool = False,
    options: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": field_type,
        "default": default,
        "placeholder": placeholder,
        "description": description,
        "required": required,
        "secret": secret,
        "options": options or [],
    }


CONNECTOR_TYPES: list[dict[str, Any]] = [
    {
        "connector_type": "kafka",
        "label": "Kafka / Redpanda Bootstrap",
        "category": "stream",
        "description": "Event bus & telemetry ingest stream via Kafka bootstrap servers.",
        "uri_field": "bootstrap_servers",
        "fields": [
            _schema_field(
                "bootstrap_servers",
                "Bootstrap Servers",
                "string",
                default="localhost:9092",
                placeholder="10.0.1.10:9092,10.0.1.11:9092",
                description="Comma-separated Kafka/Redpanda broker host:port list.",
                required=True,
            ),
            _schema_field(
                "topics",
                "Topics",
                "string",
                default="meridian.requests, meridian.spans",
                placeholder="meridian.requests, meridian.spans",
                description="Comma-separated topics consumed by this connection.",
                required=True,
            ),
            _schema_field(
                "group_id",
                "Consumer Group ID",
                "string",
                default="meridian-ingest-workers",
                placeholder="meridian-ingest-workers",
            ),
            _schema_field(
                "security_protocol",
                "Security Protocol",
                "select",
                default="PLAINTEXT",
                options=["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"],
            ),
            _schema_field(
                "sasl_username",
                "SASL Username",
                "string",
                default="",
                placeholder="Optional",
            ),
            _schema_field(
                "sasl_password",
                "SASL Password",
                "password",
                default="",
                secret=True,
            ),
            _schema_field(
                "batch_size",
                "Ingest Batch Size",
                "number",
                default=1000,
            ),
        ],
    },
    {
        "connector_type": "clickhouse",
        "label": "ClickHouse Analytics Store",
        "category": "storage",
        "description": "Columnar analytics sink for request logs, latency, and cost rollups.",
        "uri_field": "host",
        "fields": [
            _schema_field("host", "Host", "string", default="localhost", required=True),
            _schema_field("port", "HTTP Port", "number", default=8123, required=True),
            _schema_field("database", "Database", "string", default="meridian", required=True),
            _schema_field("username", "Username", "string", default="default"),
            _schema_field("password", "Password", "password", default="", secret=True),
        ],
    },
    {
        "connector_type": "redis",
        "label": "Redis Cache & Rate Limiter",
        "category": "cache",
        "description": "Distributed token buckets, budgets, circuit breakers, and exact cache.",
        "uri_field": "url",
        "fields": [
            _schema_field(
                "url",
                "Redis Connection URI",
                "string",
                default="redis://localhost:6379/0",
                placeholder="redis://:password@host:6379/0",
                required=True,
            ),
            _schema_field("timeout_ms", "Socket Timeout (ms)", "number", default=150),
            _schema_field(
                "fail_mode",
                "Fail Mode",
                "select",
                default="open",
                options=["open", "closed"],
            ),
        ],
    },
    {
        "connector_type": "otel",
        "label": "OpenTelemetry OTLP Exporter",
        "category": "telemetry",
        "description": "Exports spans and metrics to Grafana Tempo / OTel Collector.",
        "uri_field": "endpoint",
        "fields": [
            _schema_field(
                "endpoint",
                "OTLP HTTP/gRPC Endpoint",
                "string",
                default="http://localhost:4318",
                required=True,
            ),
            _schema_field("service_name", "Service Name", "string", default="meridian"),
            _schema_field("auth_token", "Bearer Token", "password", default="", secret=True),
        ],
    },
    {
        "connector_type": "webhook",
        "label": "Alert Webhook / Slack",
        "category": "notifier",
        "description": "Outbound HTTP or Slack webhook destination for budget & error alerts.",
        "uri_field": "webhook_url",
        "fields": [
            _schema_field(
                "webhook_url",
                "Webhook URL",
                "string",
                default="",
                placeholder="https://hooks.slack.com/services/...",
                required=True,
            ),
            _schema_field(
                "allow_private_urls",
                "Allow Private / Loopback URLs",
                "boolean",
                default=False,
            ),
        ],
    },
    {
        "connector_type": "provider",
        "label": "LLM Provider Endpoint",
        "category": "provider",
        "description": "Named upstream LLM endpoint (OpenAI-compatible, Anthropic, Gemini, Ollama).",
        "uri_field": "base_url",
        "fields": [
            _schema_field(
                "provider_kind",
                "Provider Plugin",
                "select",
                default="openai",
                options=["openai", "anthropic", "gemini", "ollama", "fake"],
                required=True,
            ),
            _schema_field(
                "base_url",
                "Base URL",
                "string",
                default="https://api.openai.com/v1",
                required=True,
            ),
            _schema_field("api_key", "API Key", "password", default="", secret=True),
            _schema_field("default_model", "Default Model", "string", default="gpt-4o-mini"),
        ],
    },
]

_CONNECTOR_MAP = {item["connector_type"]: item for item in CONNECTOR_TYPES}
_SECRET_HINTS = ("password", "secret", "token", "api_key")


def mask_uri(uri: str) -> str:
    """Mask embedded credentials in URIs like redis://user:pass@host."""
    if "://" not in uri or "@" not in uri:
        return uri
    try:
        parsed = urlparse(uri)
        if parsed.password:
            user_part = parsed.username or ""
            netloc = f"{user_part}:***@{parsed.hostname}"
            if parsed.port:
                netloc += f":{parsed.port}"
            return parsed._replace(netloc=netloc).geturl()
    except Exception:
        pass
    return uri


def mask_connection_config(connector_type: str, config: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of config with sensitive fields redacted."""
    schema = _CONNECTOR_MAP.get(connector_type, {})
    secret_keys = {f["key"] for f in schema.get("fields", []) if f.get("secret")}
    masked: dict[str, Any] = {}
    for key, val in config.items():
        if key in secret_keys or any(h in key.lower() for h in _SECRET_HINTS):
            if isinstance(val, str) and val:
                masked[key] = "***" if len(val) <= 6 else f"{val[:2]}***{val[-2:]}"
            else:
                masked[key] = ""
        elif key == "url" and isinstance(val, str):
            masked[key] = mask_uri(val)
        else:
            masked[key] = val
    return masked


def merge_connection_secrets(
    connector_type: str,
    existing: dict[str, Any],
    incoming: dict[str, Any],
) -> dict[str, Any]:
    """Preserve existing secret values when masked placeholders are submitted back."""
    schema = _CONNECTOR_MAP.get(connector_type, {})
    secret_keys = {f["key"] for f in schema.get("fields", []) if f.get("secret")}
    merged = dict(existing)
    for key, val in incoming.items():
        is_secret = key in secret_keys or any(h in key.lower() for h in _SECRET_HINTS)
        if is_secret and isinstance(val, str) and "***" in val and key in existing:
            continue
        if key == "url" and isinstance(val, str) and "***@" in val and key in existing:
            continue
        merged[key] = val
    return merged


def _parse_topics(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(t).strip() for t in raw if str(t).strip()]
    if isinstance(raw, str):
        return [t.strip() for t in raw.split(",") if t.strip()]
    return ["meridian.requests", "meridian.spans"]


class ConnectionManager:
    """Manages named service connections and runtime Kafka ingest workers."""

    def __init__(
        self,
        settings: MeridianSettings,
        analytics: AnalyticsStore,
        primary_worker: IngestWorker | None = None,
    ) -> None:
        self.settings = settings
        self.analytics = analytics
        self.primary_worker = primary_worker
        self._kafka_workers: dict[str, IngestWorker] = {}
        self._runtime_errors: dict[str, str | None] = {}

    async def load_plugin_configs(
        self,
        repo: ControlPlaneRepository,
        registry: PluginRegistry,
    ) -> None:
        rows = await repo.list_plugin_configs()
        for row in rows:
            try:
                kind: PluginKind = row.plugin_kind  # type: ignore[assignment]
                await registry.configure_plugin(
                    kind,
                    row.plugin_name,
                    enabled=row.enabled,
                    config=dict(row.config or {}),
                )
            except KeyError:
                logger.warning(
                    "persisted_plugin_not_found",
                    kind=row.plugin_kind,
                    name=row.plugin_name,
                )

    async def seed_defaults(self, repo: ControlPlaneRepository) -> None:
        existing = await repo.list_connections()
        if existing:
            return
        defaults: list[dict[str, Any]] = [
            {
                "name": "Primary Kafka Event Bus",
                "connector_type": "kafka",
                "category": "stream",
                "color": "#38bdf8",
                "tags": ["default", "telemetry"],
                "enabled": self.settings.kafka_enabled,
                "config": {
                    "bootstrap_servers": self.settings.kafka_bootstrap_servers,
                    "topics": "meridian.requests, meridian.spans",
                    "group_id": "meridian-ingest-workers",
                    "security_protocol": "PLAINTEXT",
                    "batch_size": 1000,
                },
                "status": "connected" if self.settings.kafka_enabled else "disabled",
            },
            {
                "name": "Primary ClickHouse Store",
                "connector_type": "clickhouse",
                "category": "storage",
                "color": "#f59e0b",
                "tags": ["default", "analytics"],
                "enabled": self.settings.clickhouse_enabled,
                "config": {
                    "host": self.settings.clickhouse_host,
                    "port": self.settings.clickhouse_port,
                    "database": self.settings.clickhouse_database,
                    "username": self.settings.clickhouse_user,
                    "password": self.settings.clickhouse_password,
                },
                "status": "connected" if self.settings.clickhouse_enabled else "disabled",
            },
            {
                "name": "Primary Redis Cache",
                "connector_type": "redis",
                "category": "cache",
                "color": "#10b981",
                "tags": ["default", "limits"],
                "enabled": bool(self.settings.redis_url),
                "config": {
                    "url": self.settings.redis_url,
                    "timeout_ms": self.settings.redis_timeout_ms,
                    "fail_mode": "open",
                },
                "status": "untested",
            },
        ]
        for item in defaults:
            try:
                await repo.create_connection(**item, actor="system")
            except ValueError:
                pass

    async def sync_all(self, repo: ControlPlaneRepository) -> None:
        rows = await repo.list_connections()
        active_ids = {r.id for r in rows}
        for conn_id in list(self._kafka_workers.keys()):
            if conn_id not in active_ids:
                await self._stop_worker(conn_id)
        for row in rows:
            await self.apply_connection(row)

    async def stop_connection(self, conn_id: str) -> None:
        await self._stop_worker(conn_id)

    async def _stop_worker(self, conn_id: str) -> None:
        worker = self._kafka_workers.pop(conn_id, None)
        if worker is not None:
            with contextlib.suppress(Exception):
                await worker.stop_kafka()
        self._runtime_errors.pop(conn_id, None)

    async def apply_connection(self, row: ServiceConnection) -> None:
        if row.connector_type != "kafka":
            return
        await self._stop_worker(row.id)
        if not row.enabled:
            return
        cfg = row.config or {}
        bootstrap = str(cfg.get("bootstrap_servers") or "").strip()
        if not bootstrap:
            self._runtime_errors[row.id] = "Missing bootstrap_servers"
            return
        topics = _parse_topics(cfg.get("topics"))
        group_id = str(cfg.get("group_id") or "meridian-ingest-workers")
        batch_size = int(cfg.get("batch_size") or 1000)
        worker = IngestWorker(
            self.analytics,
            bootstrap_servers=bootstrap,
            topics=topics,
            group_id=group_id,
            batch_size=batch_size,
            source_connection_id=row.id,
            source_cluster=bootstrap,
        )
        try:
            await worker.start_kafka()
            self._kafka_workers[row.id] = worker
            self._runtime_errors[row.id] = None
        except Exception as exc:
            self._runtime_errors[row.id] = str(exc)
            logger.warning(
                "connection_kafka_start_failed",
                connection=row.name,
                bootstrap=bootstrap,
                error=str(exc),
            )

    async def stop_all(self) -> None:
        for conn_id in list(self._kafka_workers.keys()):
            await self._stop_worker(conn_id)

    async def test_connection(
        self, connector_type: str, config: dict[str, Any]
    ) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            if connector_type == "kafka":
                details = await self._test_kafka(config)
            elif connector_type == "clickhouse":
                details = await self._test_clickhouse(config)
            elif connector_type == "redis":
                details = await self._test_redis(config)
            elif connector_type == "webhook":
                details = await self._test_webhook(config)
            elif connector_type in {"otel", "provider"}:
                details = await self._test_http_endpoint(connector_type, config)
            else:
                details = {"message": f"Validated configuration for {connector_type}"}
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            return {
                "ok": True,
                "status": "connected",
                "latency_ms": latency_ms,
                "details": details,
                "error": None,
                "tested_at": datetime.now(UTC).isoformat(),
            }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            return {
                "ok": False,
                "status": "error",
                "latency_ms": latency_ms,
                "details": {},
                "error": str(exc),
                "tested_at": datetime.now(UTC).isoformat(),
            }

    async def _test_kafka(self, config: dict[str, Any]) -> dict[str, Any]:
        from aiokafka import AIOKafkaConsumer

        bootstrap = str(config.get("bootstrap_servers") or "").strip()
        if not bootstrap:
            raise ValueError("bootstrap_servers is required")
        topics = _parse_topics(config.get("topics"))
        consumer = AIOKafkaConsumer(
            bootstrap_servers=bootstrap,
            group_id=None,
            enable_auto_commit=False,
            request_timeout_ms=4000,
        )
        try:
            await asyncio.wait_for(consumer.start(), timeout=5.0)
            md = await asyncio.wait_for(consumer._client.fetch_all_metadata(), timeout=4.0)
            brokers = [f"{b.host}:{b.port}" for b in md.brokers()]
            topic_partitions = {
                t: sorted(md.partitions_for_topic(t) or []) for t in topics
            }
            return {
                "brokers": brokers,
                "topics": topic_partitions,
            }
        finally:
            with contextlib.suppress(Exception):
                await consumer.stop()

    async def _test_clickhouse(self, config: dict[str, Any]) -> dict[str, Any]:
        host = str(config.get("host") or "localhost").strip()
        port = int(config.get("port") or 8123)
        user = str(config.get("username") or "default")
        password = str(config.get("password") or "")
        async with httpx.AsyncClient(timeout=4.0) as client:
            res = await client.get(
                f"http://{host}:{port}/ping",
                auth=(user, password) if password else None,
            )
            res.raise_for_status()
            return {"endpoint": f"http://{host}:{port}", "response": res.text.strip()}

    async def _test_redis(self, config: dict[str, Any]) -> dict[str, Any]:
        import redis.asyncio as aioredis

        url = str(config.get("url") or "").strip()
        if not url:
            raise ValueError("Redis URL is required")
        client = aioredis.from_url(url, socket_timeout=2.5)
        try:
            pong = await client.ping()
            return {"ping": bool(pong), "url": mask_uri(url)}
        finally:
            with contextlib.suppress(Exception):
                await client.aclose()

    async def _test_webhook(self, config: dict[str, Any]) -> dict[str, Any]:
        url = str(config.get("webhook_url") or "").strip()
        allow_private = bool(
            config.get("allow_private_urls", self.settings.allow_private_webhook_urls)
        )
        validate_public_url(url, allow_private=allow_private)
        return {"validated_url": url, "allow_private_urls": allow_private}

    async def _test_http_endpoint(
        self, connector_type: str, config: dict[str, Any]
    ) -> dict[str, Any]:
        field_key = "endpoint" if connector_type == "otel" else "base_url"
        url = str(config.get(field_key) or "").strip()
        if not url:
            raise ValueError(f"{field_key} is required")
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Invalid URL: {url}")
        async with httpx.AsyncClient(timeout=4.0) as client:
            try:
                res = await client.get(url)
                return {"url": url, "http_status": res.status_code}
            except httpx.HTTPError as exc:
                raise ConnectionError(f"Failed reaching {url}: {exc}") from exc

    def serialize_connection(self, row: ServiceConnection) -> dict[str, Any]:
        cfg = dict(row.config or {})
        masked = mask_connection_config(row.connector_type, cfg)
        schema = _CONNECTOR_MAP.get(row.connector_type, {})
        uri_field = schema.get("uri_field")
        summary_target = str(masked.get(uri_field, "")) if uri_field else ""

        runtime_active = False
        runtime_error = self._runtime_errors.get(row.id)
        if row.connector_type == "kafka":
            runtime_active = row.id in self._kafka_workers

        status = row.status
        if not row.enabled:
            status = "disabled"
        elif runtime_active:
            status = "connected"
        elif runtime_error:
            status = "error"

        return {
            "id": row.id,
            "name": row.name,
            "connector_type": row.connector_type,
            "category": row.category,
            "color": row.color,
            "tags": list(row.tags or []),
            "enabled": row.enabled,
            "status": status,
            "runtime_active": runtime_active,
            "summary_target": summary_target,
            "config": masked,
            "last_tested_at": row.last_tested_at.isoformat() if row.last_tested_at else None,
            "last_error": runtime_error or row.last_error,
            "created_at": row.created_at.isoformat(),
            "updated_at": row.updated_at.isoformat(),
        }
