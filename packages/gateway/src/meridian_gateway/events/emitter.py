from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from meridian_common.events import RequestEvent, SpanEvent
from meridian_common.telemetry import EVENTS_DROPPED_TOTAL

BatchSink = Callable[[str, list[dict[str, Any]]], Awaitable[None]]


class EventEmitter:
    """Non-blocking bounded event queue with background batching and spill-to-disk fallback."""

    def __init__(
        self,
        *,
        max_queue_size: int = 10_000,
        batch_size: int = 100,
        flush_interval_s: float = 0.25,
        spill_dir: str | None = None,
        sink: BatchSink | None = None,
        kafka_bootstrap: str | None = None,
        kafka_enabled: bool = False,
        ingest_http_url: str = "",
    ) -> None:
        self._queue: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(
            maxsize=max_queue_size
        )
        self._batch_size = batch_size
        self._flush_interval_s = flush_interval_s
        self._spill_dir = Path(spill_dir) if spill_dir else None
        self._sink = sink
        self._kafka_bootstrap = kafka_bootstrap
        self._kafka_enabled = kafka_enabled
        self._ingest_http_url = ingest_http_url.strip()
        self._http_client: Any = None
        self._producer: Any = None
        self._task: asyncio.Task[None] | None = None
        self.recent_events: list[tuple[str, dict[str, Any]]] = []

    async def start(self) -> None:
        if self._kafka_enabled and self._kafka_bootstrap:
            try:
                from aiokafka import AIOKafkaProducer

                self._producer = AIOKafkaProducer(
                    bootstrap_servers=self._kafka_bootstrap,
                    linger_ms=20,
                    compression_type="gzip",
                )
                await self._producer.start()
            except Exception:
                self._producer = None
        if self._ingest_http_url:
            import httpx

            self._http_client = httpx.AsyncClient(timeout=1.5)
        if self._task is None:
            self._task = asyncio.create_task(self._drain_loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self.flush_now()
        if self._producer is not None:
            with contextlib.suppress(Exception):
                await self._producer.stop()
            self._producer = None
        if self._http_client is not None:
            with contextlib.suppress(Exception):
                await self._http_client.aclose()
            self._http_client = None

    def emit(self, topic: str, event: RequestEvent | SpanEvent | dict[str, Any]) -> None:
        payload = event.model_dump(mode="json") if hasattr(event, "model_dump") else dict(event)
        if self._queue.full():
            try:
                dropped_topic, dropped_payload = self._queue.get_nowait()
                EVENTS_DROPPED_TOTAL.labels(dropped_topic).inc()
                self._spill(dropped_topic, dropped_payload)
            except asyncio.QueueEmpty:
                pass
        try:
            self._queue.put_nowait((topic, payload))
        except asyncio.QueueFull:
            EVENTS_DROPPED_TOTAL.labels(topic).inc()
            self._spill(topic, payload)

    def _spill(self, topic: str, payload: dict[str, Any]) -> None:
        if self._spill_dir is None:
            return
        try:
            self._spill_dir.mkdir(parents=True, exist_ok=True)
            path = self._spill_dir / f"{topic}.jsonl"
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload) + "\n")
        except Exception:
            return

    async def flush_now(self) -> int:
        grouped: dict[str, list[dict[str, Any]]] = {}
        count = 0
        while not self._queue.empty() and count < self._batch_size * 4:
            try:
                topic, payload = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            grouped.setdefault(topic, []).append(payload)
            count += 1

        for topic, batch in grouped.items():
            await self._deliver_batch(topic, batch)
        return count

    async def _deliver_batch(self, topic: str, batch: list[dict[str, Any]]) -> None:
        for item in batch:
            self.recent_events.append((topic, item))
        if len(self.recent_events) > 1000:
            self.recent_events = self.recent_events[-1000:]

        if self._producer is not None:
            try:
                for item in batch:
                    key = str(item.get("request_id") or item.get("trace_id") or "").encode("utf-8")
                    await self._producer.send(
                        topic,
                        value=json.dumps(item).encode("utf-8"),
                        key=key or None,
                    )
            except Exception:
                EVENTS_DROPPED_TOTAL.labels(topic).inc(len(batch))
                for item in batch:
                    self._spill(topic, item)

        if self._sink is not None:
            try:
                await self._sink(topic, batch)
            except Exception:
                EVENTS_DROPPED_TOTAL.labels(topic).inc(len(batch))

        if self._http_client is not None and self._ingest_http_url:
            try:
                await self._http_client.post(
                    self._ingest_http_url, json={"topic": topic, "events": batch}
                )
            except Exception:
                EVENTS_DROPPED_TOTAL.labels(topic).inc(len(batch))

    async def _drain_loop(self) -> None:
        while True:
            await asyncio.sleep(self._flush_interval_s)
            await self.flush_now()
