from __future__ import annotations

import time
from typing import Any

import structlog
from meridian_common.events import AlertEvent
from meridian_plugins.registry import PluginRegistry

logger = structlog.get_logger(__name__)


class AlertEngine:
    """Evaluates metric/drift rules with once-per-window deduplication and dispatches notifiers."""

    def __init__(self, registry: PluginRegistry, *, window_seconds: float = 300.0) -> None:
        self._registry = registry
        self._window_seconds = window_seconds
        self._last_fired: dict[str, float] = {}
        self.fired_alerts: list[AlertEvent] = []

    def _should_fire(self, dedup_key: str) -> bool:
        now = time.monotonic()
        prev = self._last_fired.get(dedup_key)
        if prev is not None and (now - prev) < self._window_seconds:
            return False
        self._last_fired[dedup_key] = now
        return True

    async def evaluate_summary(
        self,
        *,
        project_id: str,
        org_id: str,
        rules: list[dict[str, Any]],
        summary: dict[str, Any],
    ) -> list[AlertEvent]:
        triggered: list[AlertEvent] = []
        for rule in rules:
            if not rule.get("enabled", True):
                continue
            rule_id = str(rule.get("id", "rule"))
            cond = rule.get("condition", {})
            metric = str(cond.get("metric", "error_rate"))
            threshold = float(cond.get("gt", 1.0))
            val = float(summary.get(metric, 0.0))

            if val > threshold and self._should_fire(f"{project_id}:{rule_id}"):
                ev = AlertEvent(
                    rule_id=rule_id,
                    project_id=project_id,
                    org_id=org_id,
                    severity=str(cond.get("severity", "warning")),
                    title=f"Alert rule '{rule.get('name', rule_id)}' triggered",
                    message=f"{metric}={val:.4f} exceeded threshold {threshold:.4f}",
                    metadata={"metric": metric, "value": val, "threshold": threshold},
                )
                triggered.append(ev)
                await self.dispatch(ev, rule.get("channels", []))
        return triggered

    async def dispatch(self, event: AlertEvent, channels: list[dict[str, Any]]) -> int:
        self.fired_alerts.append(event)
        sent = 0
        for ch in channels:
            kind = str(ch.get("type", "webhook"))
            notifier = self._registry.get_notifier(kind)
            if notifier is None:
                continue
            payload = event.model_dump(mode="json")
            payload.update(ch)
            try:
                if await notifier.notify(payload):
                    sent += 1
            except Exception as exc:
                logger.warning("alert_dispatch_failed", notifier=kind, error=str(exc))
        return sent
