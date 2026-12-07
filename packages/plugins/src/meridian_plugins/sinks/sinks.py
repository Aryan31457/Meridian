from __future__ import annotations

from typing import Any

from meridian_common.plugins import PluginManifest


class ClickHouseSink:
    manifest = PluginManifest(
        name="clickhouse",
        version="0.1.0",
        kind="sink",
        compatible_with=">=0.1,<0.3",
        description="Batched ClickHouse event exporter",
    )

    def __init__(self) -> None:
        self.buffer: list[tuple[str, dict[str, Any]]] = []

    async def setup(self, config: dict[str, Any]) -> None:
        return None

    async def health_check(self) -> bool:
        return True

    async def teardown(self) -> None:
        return None

    async def write_batch(self, topic: str, events: list[dict[str, Any]]) -> None:
        for ev in events:
            self.buffer.append((topic, ev))


class OTelSink:
    manifest = PluginManifest(
        name="otel",
        version="0.1.0",
        kind="sink",
        compatible_with=">=0.1,<0.3",
        description="OpenTelemetry span exporter sink",
    )

    def __init__(self) -> None:
        self.exported: list[dict[str, Any]] = []

    async def setup(self, config: dict[str, Any]) -> None:
        return None

    async def health_check(self) -> bool:
        return True

    async def teardown(self) -> None:
        return None

    async def write_batch(self, topic: str, events: list[dict[str, Any]]) -> None:
        self.exported.extend(events)
