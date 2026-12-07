from __future__ import annotations

import random
from typing import Any

from meridian_common.plugins import PluginManifest, ProviderHealthSnapshot, TargetCandidate


class _BaseStrategy:
    async def setup(self, config: dict[str, Any]) -> None:
        return None

    async def health_check(self) -> bool:
        return True

    async def teardown(self) -> None:
        return None


class PriorityStrategy(_BaseStrategy):
    manifest = PluginManifest(
        name="priority",
        version="0.1.0",
        kind="router",
        compatible_with=">=0.1,<0.3",
        description="Orders targets by explicit priority rank (lower number first)",
    )

    def order(
        self,
        targets: list[TargetCandidate],
        health: dict[tuple[str, str], ProviderHealthSnapshot],
    ) -> list[TargetCandidate]:
        return sorted(targets, key=lambda t: t.priority)


class LowestCostStrategy(_BaseStrategy):
    manifest = PluginManifest(
        name="cost",
        version="0.1.0",
        kind="router",
        compatible_with=">=0.1,<0.3",
        description="Orders capable targets by lowest blended token cost",
    )

    def order(
        self,
        targets: list[TargetCandidate],
        health: dict[tuple[str, str], ProviderHealthSnapshot],
    ) -> list[TargetCandidate]:
        return sorted(
            targets,
            key=lambda t: (t.input_cost_per_1m + 2.0 * t.output_cost_per_1m, t.priority),
        )


class LowestLatencyStrategy(_BaseStrategy):
    manifest = PluginManifest(
        name="latency",
        version="0.1.0",
        kind="router",
        compatible_with=">=0.1,<0.3",
        description="Orders targets by rolling EWMA/p95 latency penalized by error rate",
    )

    def order(
        self,
        targets: list[TargetCandidate],
        health: dict[tuple[str, str], ProviderHealthSnapshot],
    ) -> list[TargetCandidate]:
        def _score(t: TargetCandidate) -> float:
            snap = health.get((t.provider, t.model))
            if snap is None or snap.sample_count == 0:
                return 100.0 + t.priority
            return snap.ewma_latency_ms * (1.0 + 10.0 * snap.error_rate)

        return sorted(targets, key=_score)


class WeightedStrategy(_BaseStrategy):
    manifest = PluginManifest(
        name="weighted",
        version="0.1.0",
        kind="router",
        compatible_with=">=0.1,<0.3",
        description="Weighted probabilistic selection with remaining targets as fallback",
    )

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng or random.Random()  # noqa: S311

    def order(
        self,
        targets: list[TargetCandidate],
        health: dict[tuple[str, str], ProviderHealthSnapshot],
    ) -> list[TargetCandidate]:
        if len(targets) <= 1:
            return list(targets)
        remaining = list(targets)
        ordered: list[TargetCandidate] = []
        while remaining:
            weights = [max(0.001, t.weight) for t in remaining]
            chosen = self._rng.choices(remaining, weights=weights, k=1)[0]
            ordered.append(chosen)
            remaining.remove(chosen)
        return ordered
