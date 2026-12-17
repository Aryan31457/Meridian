from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

import structlog
from meridian_common.events import RequestEvent, SpanEvent
from meridian_common.settings import MeridianSettings

logger = structlog.get_logger(__name__)


def _coerce_uuid(val: Any) -> str:
    try:
        return str(uuid.UUID(str(val)))
    except Exception:
        return "00000000-0000-0000-0000-000000000000"


def _coerce_nullable_uuid(val: Any) -> str | None:
    if val is None or val == "":
        return None
    try:
        return str(uuid.UUID(str(val)))
    except Exception:
        return None


class AnalyticsStore:
    """Columnar analytics store backed by ClickHouse in prod or in-memory ring buffer in dev."""

    def __init__(self, settings: MeridianSettings | None = None) -> None:
        self._settings = settings or MeridianSettings()
        self._ch_client: Any = None
        self._requests: list[dict[str, Any]] = []
        self._spans: list[dict[str, Any]] = []
        self._dlq: list[tuple[str, str, str]] = []

    def connect_clickhouse(self) -> None:
        if not self._settings.clickhouse_enabled:
            return
        import clickhouse_connect

        self._ch_client = clickhouse_connect.get_client(
            host=self._settings.clickhouse_host,
            port=self._settings.clickhouse_port,
            username=self._settings.clickhouse_user,
            password=self._settings.clickhouse_password,
            database=self._settings.clickhouse_database,
        )

    async def insert_requests(self, rows: list[dict[str, Any]]) -> None:
        for r in rows:
            self._requests.append(r)
        if len(self._requests) > 20_000:
            self._requests = self._requests[-20_000:]

        if self._ch_client is not None and rows:
            cols = [
                "ts",
                "request_id",
                "trace_id",
                "span_id",
                "parent_span_id",
                "org_id",
                "project_id",
                "key_id",
                "end_user",
                "alias",
                "provider",
                "model",
                "prompt_name",
                "prompt_version",
                "status_code",
                "error_code",
                "stream",
                "cache_status",
                "tokens_in",
                "tokens_out",
                "cost_usd",
                "latency_ms",
                "ttft_ms",
                "retries",
                "fallback_used",
                "guardrail_actions",
                "request_body",
                "response_body",
            ]
            data = [
                [
                    datetime.fromisoformat(str(r["ts"]).replace("Z", "+00:00"))
                    if isinstance(r.get("ts"), str)
                    else r.get("ts", datetime.now(UTC)),
                    _coerce_uuid(r["request_id"]),
                    _coerce_uuid(r["trace_id"]),
                    _coerce_uuid(r["span_id"]),
                    _coerce_nullable_uuid(r.get("parent_span_id")),
                    _coerce_uuid(r["org_id"]),
                    _coerce_uuid(r["project_id"]),
                    _coerce_uuid(r["key_id"]),
                    r.get("end_user", ""),
                    r.get("alias", ""),
                    r.get("provider", ""),
                    r.get("model", ""),
                    r.get("prompt_name", ""),
                    int(r.get("prompt_version", 0)),
                    int(r.get("status_code", 200)),
                    r.get("error_code", ""),
                    1 if r.get("stream") else 0,
                    r.get("cache_status", "miss"),
                    int(r.get("tokens_in", 0)),
                    int(r.get("tokens_out", 0)),
                    float(r.get("cost_usd", 0.0)),
                    int(r.get("latency_ms", 0)),
                    int(r.get("ttft_ms", 0)),
                    int(r.get("retries", 0)),
                    1 if r.get("fallback_used") else 0,
                    list(r.get("guardrail_actions", [])),
                    r.get("request_body", ""),
                    r.get("response_body", ""),
                ]
                for r in rows
            ]
            try:
                await asyncio.to_thread(
                    self._ch_client.insert, "requests", data, column_names=cols
                )
            except Exception as exc:
                logger.warning("clickhouse_insert_failed", error=str(exc), count=len(rows))

    async def insert_spans(self, rows: list[dict[str, Any]]) -> None:
        for r in rows:
            self._spans.append(r)
        if len(self._spans) > 20_000:
            self._spans = self._spans[-20_000:]

    def record_dlq(self, topic: str, raw: str, reason: str) -> None:
        self._dlq.append((topic, raw, reason))

    def query_summary(
        self,
        *,
        project_id: str | None = None,
        prompt_version: int | None = None,
        connection_id: str | None = None,
    ) -> dict[str, Any]:
        filtered = [
            r
            for r in self._requests
            if (project_id is None or r.get("project_id") == project_id)
            and (prompt_version is None or int(r.get("prompt_version", 0)) == prompt_version)
            and (connection_id is None or r.get("connection_id") == connection_id)
        ]
        total = len(filtered)
        if total == 0:
            return {
                "total_requests": 0,
                "total_cost_usd": 0.0,
                "total_tokens_in": 0,
                "total_tokens_out": 0,
                "error_rate": 0.0,
                "cache_hit_rate": 0.0,
                "latency_p50_ms": 0.0,
                "latency_p95_ms": 0.0,
                "latency_p99_ms": 0.0,
                "by_provider": [],
            }

        lats = sorted(float(r.get("latency_ms", 0)) for r in filtered)
        errors = sum(1 for r in filtered if int(r.get("status_code", 200)) >= 500)
        hits = sum(1 for r in filtered if r.get("cache_status") == "hit")
        cost = sum(float(r.get("cost_usd", 0.0)) for r in filtered)
        tok_in = sum(int(r.get("tokens_in", 0)) for r in filtered)
        tok_out = sum(int(r.get("tokens_out", 0)) for r in filtered)

        by_prov: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"provider": "", "requests": 0, "cost_usd": 0.0, "errors": 0}
        )
        for r in filtered:
            p = str(r.get("provider") or "unknown")
            entry = by_prov[p]
            entry["provider"] = p
            entry["requests"] += 1
            entry["cost_usd"] += float(r.get("cost_usd", 0.0))
            if int(r.get("status_code", 200)) >= 500:
                entry["errors"] += 1

        def _pct(p: float) -> float:
            idx = min(len(lats) - 1, int(p * (len(lats) - 1)))
            return lats[idx]

        return {
            "total_requests": total,
            "total_cost_usd": round(cost, 6),
            "total_tokens_in": tok_in,
            "total_tokens_out": tok_out,
            "error_rate": round(errors / total, 4),
            "cache_hit_rate": round(hits / total, 4),
            "latency_p50_ms": _pct(0.50),
            "latency_p95_ms": _pct(0.95),
            "latency_p99_ms": _pct(0.99),
            "by_provider": list(by_prov.values()),
        }

    def query_requests(
        self,
        *,
        project_id: str | None = None,
        model: str | None = None,
        status_code: int | None = None,
        end_user: str | None = None,
        request_id: str | None = None,
        connection_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        rows = [
            r
            for r in reversed(self._requests)
            if (project_id is None or r.get("project_id") == project_id)
            and (model is None or r.get("model") == model)
            and (status_code is None or int(r.get("status_code", 0)) == status_code)
            and (end_user is None or r.get("end_user") == end_user)
            and (request_id is None or r.get("request_id") == request_id)
            and (connection_id is None or r.get("connection_id") == connection_id)
        ]
        return rows[offset : offset + limit]

    def query_spans(
        self,
        *,
        connection_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        rows = [
            s
            for s in reversed(self._spans)
            if connection_id is None or s.get("connection_id") == connection_id
        ]
        return rows[:limit]

    def query_trace(self, trace_id: str, *, project_id: str | None = None) -> dict[str, Any]:
        spans = [
            s
            for s in self._spans
            if s.get("trace_id") == trace_id
            and (project_id is None or s.get("project_id") == project_id)
        ]
        reqs = [
            r
            for r in self._requests
            if r.get("trace_id") == trace_id
            and (project_id is None or r.get("project_id") == project_id)
        ]
        total_cost = sum(float(s.get("cost_usd", 0.0)) for s in spans)
        return {
            "trace_id": trace_id,
            "total_cost_usd": round(total_cost, 6),
            "spans": spans,
            "requests": reqs,
        }


class IngestWorker:
    """Consumes Redpanda topics (or direct batches) and writes to AnalyticsStore."""

    def __init__(
        self,
        store: AnalyticsStore,
        *,
        bootstrap_servers: str = "localhost:9092",
        topics: list[str] | None = None,
        group_id: str = "meridian-ingest-workers",
        batch_size: int = 1000,
        source_connection_id: str | None = None,
        source_cluster: str | None = None,
    ) -> None:
        self.store = store
        self.bootstrap_servers = bootstrap_servers
        self.topics = topics or ["meridian.requests", "meridian.spans"]
        self.group_id = group_id
        self.batch_size = batch_size
        self.source_connection_id = source_connection_id
        self.source_cluster = source_cluster or bootstrap_servers
        self._consumer: Any = None
        self._task: asyncio.Task[None] | None = None

    async def handle_batch(self, topic: str, events: list[dict[str, Any]]) -> None:
        valid_reqs: list[dict[str, Any]] = []
        valid_spans: list[dict[str, Any]] = []

        for ev in events:
            try:
                if topic == "meridian.requests":
                    parsed = RequestEvent.model_validate(ev)
                    dumped = parsed.model_dump(mode="json")
                    if self.source_connection_id:
                        dumped["connection_id"] = self.source_connection_id
                        dumped["source_cluster"] = self.source_cluster
                    valid_reqs.append(dumped)
                elif topic == "meridian.spans":
                    parsed_span = SpanEvent.model_validate(ev)
                    dumped_span = parsed_span.model_dump(mode="json")
                    if self.source_connection_id:
                        dumped_span["connection_id"] = self.source_connection_id
                        dumped_span["source_cluster"] = self.source_cluster
                    valid_spans.append(dumped_span)
            except Exception as exc:
                self.store.record_dlq(topic, json.dumps(ev, default=str), str(exc))

        if valid_reqs:
            await self.store.insert_requests(valid_reqs)
        if valid_spans:
            await self.store.insert_spans(valid_spans)

    async def start_kafka(self) -> None:
        from aiokafka import AIOKafkaConsumer

        self._consumer = AIOKafkaConsumer(
            *self.topics,
            bootstrap_servers=self.bootstrap_servers,
            group_id=self.group_id,
            enable_auto_commit=False,
        )
        await self._consumer.start()
        self._task = asyncio.create_task(self._consume_loop())

    async def stop_kafka(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        if self._consumer is not None:
            await self._consumer.stop()

    async def _consume_loop(self) -> None:
        assert self._consumer is not None
        while True:
            try:
                result = await self._consumer.getmany(timeout_ms=500, max_records=self.batch_size)
                for tp, records in result.items():
                    batch: list[dict[str, Any]] = []
                    for rec in records:
                        try:
                            batch.append(json.loads(rec.value.decode("utf-8")))
                        except Exception as exc:
                            self.store.record_dlq(tp.topic, repr(rec.value), str(exc))
                    if batch:
                        await self.handle_batch(tp.topic, batch)
                if result:
                    await self._consumer.commit()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("ingest_consume_loop_error", error=str(exc))
                await asyncio.sleep(1.0)
