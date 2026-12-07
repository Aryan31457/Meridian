from __future__ import annotations

import asyncio
import random
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from meridian_common.errors import ErrorClass, MeridianError
from meridian_common.plugins import ProviderHealthSnapshot, TargetCandidate
from meridian_common.schemas import ChatResponse, Credentials
from meridian_common.telemetry import CIRCUIT_STATE
from meridian_gateway.pipeline.context import RequestContext
from meridian_plugins.registry import PluginRegistry


@dataclass
class _BreakerEntry:
    state: str = "closed"  # closed | open | half_open
    failures: int = 0
    window_start: float = field(default_factory=time.monotonic)
    opened_at: float = 0.0
    cooldown_s: float = 15.0
    half_open_inflight: int = 0


class CircuitBreaker:
    """Shared/local circuit breaker with closed, open, and half-open probe states."""

    def __init__(
        self,
        *,
        failure_threshold: int = 5,
        window_s: float = 30.0,
        base_cooldown_s: float = 15.0,
        half_open_max_probes: int = 2,
        redis_client: Any = None,
    ) -> None:
        self.failure_threshold = failure_threshold
        self.window_s = window_s
        self.base_cooldown_s = base_cooldown_s
        self.half_open_max_probes = half_open_max_probes
        self._redis = redis_client
        self._entries: dict[tuple[str, str], _BreakerEntry] = {}
        self._lock = asyncio.Lock()

    def _key(self, target: TargetCandidate) -> tuple[str, str]:
        return (target.provider, target.model)

    async def allow_request(self, target: TargetCandidate) -> bool:
        async with self._lock:
            k = self._key(target)
            entry = self._entries.setdefault(k, _BreakerEntry(cooldown_s=self.base_cooldown_s))
            now = time.monotonic()
            if entry.state == "closed":
                return True
            if entry.state == "open":
                if (now - entry.opened_at) >= entry.cooldown_s:
                    entry.state = "half_open"
                    entry.half_open_inflight = 1
                    CIRCUIT_STATE.labels(target.provider, target.model).set(2)
                    return True
                return False
            # half_open
            if entry.half_open_inflight < self.half_open_max_probes:
                entry.half_open_inflight += 1
                return True
            return False

    async def is_open(self, target: TargetCandidate) -> bool:
        return not await self.allow_request(target)

    async def record_success(self, target: TargetCandidate) -> None:
        async with self._lock:
            k = self._key(target)
            entry = self._entries.setdefault(k, _BreakerEntry(cooldown_s=self.base_cooldown_s))
            entry.state = "closed"
            entry.failures = 0
            entry.cooldown_s = self.base_cooldown_s
            entry.half_open_inflight = 0
            CIRCUIT_STATE.labels(target.provider, target.model).set(0)

    async def record_failure(self, target: TargetCandidate, cls: ErrorClass) -> None:
        if not cls.retryable and cls.status_code < 500:
            return
        async with self._lock:
            k = self._key(target)
            entry = self._entries.setdefault(k, _BreakerEntry(cooldown_s=self.base_cooldown_s))
            now = time.monotonic()
            if entry.state == "half_open":
                entry.state = "open"
                entry.opened_at = now
                entry.cooldown_s = min(120.0, entry.cooldown_s * 2.0)
                entry.half_open_inflight = 0
                CIRCUIT_STATE.labels(target.provider, target.model).set(1)
                return

            if (now - entry.window_start) > self.window_s:
                entry.window_start = now
                entry.failures = 0
            entry.failures += 1
            if entry.failures >= self.failure_threshold:
                entry.state = "open"
                entry.opened_at = now
                CIRCUIT_STATE.labels(target.provider, target.model).set(1)


class HealthTracker:
    """Maintains rolling EWMA latency, p95 latency, and error rate per provider/model."""

    def __init__(self, alpha: float = 0.2, window_size: int = 100) -> None:
        self._alpha = alpha
        self._window_size = window_size
        self._latencies: dict[tuple[str, str], deque[float]] = {}
        self._outcomes: dict[tuple[str, str], deque[int]] = {}
        self._snapshots: dict[tuple[str, str], ProviderHealthSnapshot] = {}

    def record(self, provider: str, model: str, latency_ms: float, success: bool) -> None:
        k = (provider, model)
        lat_q = self._latencies.setdefault(k, deque(maxlen=self._window_size))
        out_q = self._outcomes.setdefault(k, deque(maxlen=self._window_size))
        lat_q.append(latency_ms)
        out_q.append(0 if success else 1)

        snap = self._snapshots.get(k)
        if snap is None:
            snap = ProviderHealthSnapshot(
                provider=provider,
                model=model,
                ewma_latency_ms=latency_ms,
                p95_latency_ms=latency_ms,
                error_rate=0.0 if success else 1.0,
                sample_count=1,
            )
        else:
            snap.ewma_latency_ms = (
                self._alpha * latency_ms + (1.0 - self._alpha) * snap.ewma_latency_ms
            )
            sorted_lats = sorted(lat_q)
            p95_idx = min(len(sorted_lats) - 1, int(0.95 * len(sorted_lats)))
            snap.p95_latency_ms = sorted_lats[p95_idx]
            snap.error_rate = sum(out_q) / len(out_q)
            snap.sample_count += 1
        self._snapshots[k] = snap

    def snapshot(self) -> dict[tuple[str, str], ProviderHealthSnapshot]:
        return dict(self._snapshots)


class Router:
    """Capability-filtering, health-aware router with retries, circuit breaking, and hedging."""

    def __init__(
        self,
        *,
        registry: PluginRegistry,
        breaker: CircuitBreaker | None = None,
        health: HealthTracker | None = None,
        hedging_enabled: bool = False,
        hedging_max_pct: float = 0.05,
    ) -> None:
        self.registry = registry
        self.breaker = breaker or CircuitBreaker()
        self.health = health or HealthTracker()
        self.hedging_enabled = hedging_enabled
        self.hedging_max_pct = hedging_max_pct
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._rng = random.Random()  # noqa: S311

    def _semaphore_for(self, target: TargetCandidate) -> asyncio.Semaphore:
        sem = self._semaphores.get(target.provider)
        if sem is None:
            sem = asyncio.Semaphore(max(1, target.max_concurrency))
            self._semaphores[target.provider] = sem
        return sem

    async def plan(self, ctx: RequestContext) -> list[TargetCandidate]:
        req = ctx.chat_request
        candidates = list(ctx.targets)
        if req is not None:
            capable = [t for t in candidates if t.supports(req)]
            if not capable and candidates:
                raise MeridianError(
                    "invalid_request",
                    "No configured target supports the requested capabilities (tools/vision/json)",
                    request_id=ctx.request_id,
                )
            candidates = capable

        open_filtered: list[TargetCandidate] = []
        for t in candidates:
            if await self.breaker.allow_request(t):
                open_filtered.append(t)

        # If every circuit is open, allow probing the primary list rather than failing silently
        active = open_filtered or candidates
        strategy = self.registry.get_router_strategy(ctx.strategy_name)
        return strategy.order(active, self.health.snapshot())

    async def record_failure(self, target: TargetCandidate, cls: ErrorClass) -> None:
        await self.breaker.record_failure(target, cls)
        self.health.record(target.provider, target.model, 5000.0, False)

    def _backoff_s(self, attempt: int, base_ms: float, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(retry_after, 5.0)
        cap = min(2.0, (base_ms / 1000.0) * (2**attempt))
        return self._rng.uniform(0.0, cap)

    async def execute_chat(
        self,
        ctx: RequestContext,
        cred_resolver: Callable[[TargetCandidate], Credentials],
    ) -> tuple[ChatResponse, TargetCandidate]:
        assert ctx.chat_request is not None
        ordered = await self.plan(ctx)
        max_attempts = int(ctx.retry_config.get("max_attempts", 2))
        base_delay_ms = float(ctx.retry_config.get("base_delay_ms", 25.0))
        last_exc: Exception | None = None

        for target_idx, target in enumerate(ordered):
            if target_idx > 0:
                ctx.fallback_used = True
            provider = self.registry.get_provider(target.provider)
            creds = cred_resolver(target)
            req = ctx.chat_request.model_copy(update={"model": target.model})

            for attempt in range(max_attempts):
                if attempt > 0:
                    ctx.retries += 1
                t0 = time.perf_counter()
                try:
                    sem = self._semaphore_for(target)
                    async with sem:
                        if (
                            self.hedging_enabled
                            and target_idx == 0
                            and attempt == 0
                            and len(ordered) > 1
                            and self._rng.random() < self.hedging_max_pct
                        ):
                            resp, winner = await self._execute_hedged(
                                ctx, ordered[0], ordered[1], cred_resolver
                            )
                            return resp, winner
                        resp = await provider.chat(req, creds)

                    elapsed = (time.perf_counter() - t0) * 1000.0
                    await self.breaker.record_success(target)
                    self.health.record(target.provider, target.model, elapsed, True)
                    return resp, target
                except Exception as exc:
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    last_exc = exc
                    cls = provider.classify_error(exc)
                    await self.breaker.record_failure(target, cls)
                    self.health.record(target.provider, target.model, elapsed, False)
                    if not cls.retryable:
                        break
                    if attempt + 1 < max_attempts:
                        await asyncio.sleep(
                            self._backoff_s(attempt, base_delay_ms, cls.retry_after)
                        )

        raise MeridianError(
            "all_providers_failed",
            f"All provider targets failed: {last_exc}",
            request_id=ctx.request_id,
        )

    async def _execute_hedged(
        self,
        ctx: RequestContext,
        primary: TargetCandidate,
        secondary: TargetCandidate,
        cred_resolver: Callable[[TargetCandidate], Credentials],
    ) -> tuple[ChatResponse, TargetCandidate]:
        assert ctx.chat_request is not None
        snap = self.health.snapshot().get((primary.provider, primary.model))
        hedge_delay_s = ((snap.p95_latency_ms if snap else 150.0) / 1000.0)

        p1 = self.registry.get_provider(primary.provider)
        c1 = cred_resolver(primary)
        r1 = ctx.chat_request.model_copy(update={"model": primary.model})

        p2 = self.registry.get_provider(secondary.provider)
        c2 = cred_resolver(secondary)
        r2 = ctx.chat_request.model_copy(update={"model": secondary.model})

        t_primary = asyncio.create_task(p1.chat(r1, c1))
        done, _ = await asyncio.wait({t_primary}, timeout=hedge_delay_s)
        if t_primary in done and not t_primary.cancelled() and t_primary.exception() is None:
            return t_primary.result(), primary

        t_secondary = asyncio.create_task(p2.chat(r2, c2))
        tasks = {t_primary: primary, t_secondary: secondary}
        pending = set(tasks.keys())
        while pending:
            finished, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for t in finished:
                if t.exception() is None:
                    for p in pending:
                        p.cancel()
                    return t.result(), tasks[t]
        raise RuntimeError("Both hedged targets failed")
