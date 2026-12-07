from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from meridian_common.errors import MeridianError
from meridian_common.events import AlertEvent
from meridian_common.pricing import CostCalculator
from meridian_gateway.events.emitter import EventEmitter
from meridian_gateway.pipeline.context import RequestContext

logger = structlog.get_logger(__name__)

# KEYS[1] = bucket key; ARGV = now_ms, capacity, refill_per_ms, cost
TOKEN_BUCKET_LUA = """
local b = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local cap = tonumber(ARGV[2])
local tokens = tonumber(b[1]) or cap
local ts = tonumber(b[2]) or tonumber(ARGV[1])
local elapsed = math.max(0, tonumber(ARGV[1]) - ts)
tokens = math.min(cap, tokens + elapsed * tonumber(ARGV[3]))
local cost = tonumber(ARGV[4])
local allowed = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', ARGV[1])
redis.call('PEXPIRE', KEYS[1], 120000)
return {allowed, tostring(tokens)}
"""  # noqa: S105

# KEYS[1] = bucket key; ARGV = cap, refund_amount
TOKEN_REFUND_LUA = """
local b = redis.call('HMGET', KEYS[1], 'tokens')
local cap = tonumber(ARGV[1])
local tokens = tonumber(b[1]) or cap
tokens = math.min(cap, math.max(0, tokens + tonumber(ARGV[2])))
redis.call('HSET', KEYS[1], 'tokens', tokens)
return tostring(tokens)
"""  # noqa: S105

# KEYS = [key_bud, proj_bud, org_bud, res_key]
# ARGV = reserve_micro, key_cap, proj_cap, org_cap, ttl_s, scope_meta
BUDGET_RESERVE_LUA = """
local res = tonumber(ARGV[1])
local caps = {tonumber(ARGV[2]), tonumber(ARGV[3]), tonumber(ARGV[4])}
local cur = {}
for i = 1, 3 do
  cur[i] = tonumber(redis.call('GET', KEYS[i]) or '0')
  if caps[i] > 0 and (cur[i] + res) > caps[i] then
    return {0, i, cur[i]}
  end
end
for i = 1, 3 do
  if caps[i] > 0 then
    redis.call('INCRBY', KEYS[i], res)
    redis.call('EXPIRE', KEYS[i], tonumber(ARGV[5]))
  end
end
redis.call('HSET', KEYS[4], 'reserved', res, 'meta', ARGV[6])
redis.call('EXPIRE', KEYS[4], 600)
return {1, 0, cur[1] + res}
"""

# KEYS = [key_bud, proj_bud, org_bud, res_key]
# ARGV = actual_micro
BUDGET_SETTLE_LUA = """
local reserved = tonumber(redis.call('HGET', KEYS[4], 'reserved') or '0')
local actual = tonumber(ARGV[1])
local diff = actual - reserved
for i = 1, 3 do
  if redis.call('EXISTS', KEYS[i]) == 1 then
    local val = redis.call('INCRBY', KEYS[i], diff)
    if val < 0 then redis.call('SET', KEYS[i], 0) end
  end
end
redis.call('DEL', KEYS[4])
return diff
"""


@dataclass
class _BucketState:
    tokens: float
    ts_ms: float


class _InMemoryLimitStore:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._buckets: dict[str, _BucketState] = {}
        self._spend_micro: dict[str, int] = {}
        self._reservations: dict[str, tuple[int, list[str], float]] = {}
        self._fired_thresholds: set[str] = set()

    async def consume_bucket(
        self, key: str, capacity: float, refill_per_ms: float, cost: float
    ) -> bool:
        async with self._lock:
            now_ms = time.monotonic() * 1000.0
            state = self._buckets.get(key)
            if state is None:
                state = _BucketState(tokens=capacity, ts_ms=now_ms)
            elapsed = max(0.0, now_ms - state.ts_ms)
            tokens = min(capacity, state.tokens + elapsed * refill_per_ms)
            allowed = tokens >= cost
            if allowed:
                tokens -= cost
            self._buckets[key] = _BucketState(tokens=tokens, ts_ms=now_ms)
            return allowed

    async def adjust_bucket(self, key: str, capacity: float, delta: float) -> None:
        async with self._lock:
            state = self._buckets.get(key)
            if state is not None:
                state.tokens = min(capacity, max(0.0, state.tokens + delta))

    async def reserve_budget(
        self,
        request_id: str,
        keys_and_caps: list[tuple[str, int]],
        reserve_micro: int,
    ) -> tuple[bool, int]:
        async with self._lock:
            for idx, (k, cap) in enumerate(keys_and_caps):
                cur = self._spend_micro.get(k, 0)
                if cap > 0 and cur + reserve_micro > cap:
                    return False, idx + 1
            active_keys: list[str] = []
            for k, cap in keys_and_caps:
                if cap > 0:
                    self._spend_micro[k] = self._spend_micro.get(k, 0) + reserve_micro
                    active_keys.append(k)
            self._reservations[request_id] = (reserve_micro, active_keys, time.time() + 600.0)
            return True, 0

    async def settle_budget(self, request_id: str, actual_micro: int) -> dict[str, int]:
        async with self._lock:
            entry = self._reservations.pop(request_id, None)
            reserved = entry[0] if entry else 0
            active_keys = entry[1] if entry else []
            diff = actual_micro - reserved
            totals: dict[str, int] = {}
            for k in active_keys:
                new_val = max(0, self._spend_micro.get(k, 0) + diff)
                self._spend_micro[k] = new_val
                totals[k] = new_val
            return totals

    async def reclaim_expired(self) -> int:
        async with self._lock:
            now = time.time()
            expired = [rid for rid, (_, _, exp) in self._reservations.items() if exp <= now]
            for rid in expired:
                reserved, active_keys, _ = self._reservations.pop(rid)
                for k in active_keys:
                    self._spend_micro[k] = max(0, self._spend_micro.get(k, 0) - reserved)
            return len(expired)


class RateBudgetLimiter:
    """Distributed Redis Lua (with local fallback) RPM/TPM limiter & reserve-settle budgets."""

    def __init__(
        self,
        *,
        redis_client: Any = None,
        redis_timeout_ms: int = 150,
        emitter: EventEmitter | None = None,
        cost_calc: CostCalculator | None = None,
    ) -> None:
        self._redis = redis_client
        self._redis_timeout_s = max(0.02, redis_timeout_ms / 1000.0)
        self._emitter = emitter
        self._cost_calc = cost_calc or CostCalculator()
        self._local = _InMemoryLimitStore()
        self._shas: dict[str, str] = {}
        self._fired_alerts: set[str] = set()

    def set_redis(self, redis_client: Any) -> None:
        self._redis = redis_client
        self._shas.clear()

    async def _eval_lua(self, name: str, script: str, keys: list[str], args: list[Any]) -> Any:
        assert self._redis is not None
        sha = self._shas.get(name)
        if not sha:
            sha = await self._redis.script_load(script)
            self._shas[name] = sha
        try:
            return await self._redis.evalsha(sha, len(keys), *keys, *args)
        except Exception as exc:
            if "NOSCRIPT" in str(exc):
                sha = await self._redis.script_load(script)
                self._shas[name] = sha
                return await self._redis.evalsha(sha, len(keys), *keys, *args)
            raise

    def _window_keys(self, ctx: RequestContext) -> tuple[str, str, str]:
        assert ctx.key_record is not None
        now = datetime.now(UTC)
        day = now.strftime("%Y-%m-%d")
        month = now.strftime("%Y-%m")
        return (
            f"bud:key:{ctx.key_record.key_id}:{day}",
            f"bud:project:{ctx.key_record.project_id}:{month}",
            f"bud:org:{ctx.key_record.org_id}:{month}",
        )

    async def __call__(self, ctx: RequestContext, reserve: bool) -> None:
        if reserve:
            await self.check_and_reserve(ctx)
        else:
            await self.reconcile_and_settle(ctx)

    async def check_and_reserve(self, ctx: RequestContext) -> None:
        assert ctx.key_record is not None
        rec = ctx.key_record
        now_ms = int(time.time() * 1000)

        # Estimate worst-case spend for primary target
        if ctx.targets and ctx.estimated_tokens > 0:
            primary = ctx.targets[0]
            est_out = min((ctx.chat_request.max_tokens if ctx.chat_request else None) or 512, 4096)
            ctx.reserved_micro_usd = self._cost_calc.compute_micro_usd(
                primary.provider, primary.model, ctx.tokens_in, est_out
            )
        else:
            ctx.reserved_micro_usd = 0

        if self._redis is not None:
            try:
                async with asyncio.timeout(self._redis_timeout_s):
                    await self._check_redis(ctx, now_ms)
                return
            except MeridianError:
                raise
            except Exception as exc:
                logger.warning("redis_limit_error", error=str(exc), fail_mode=rec.fail_mode)
                if rec.fail_mode == "closed":
                    raise MeridianError(
                        "provider_unavailable",
                        "Rate limit backend unavailable (fail-closed policy)",
                        request_id=ctx.request_id,
                    ) from exc
                return

        await self._check_local(ctx)

    async def _check_redis(self, ctx: RequestContext, now_ms: int) -> None:
        assert ctx.key_record is not None
        rec = ctx.key_record
        if rec.rpm_limit and rec.rpm_limit > 0:
            cap = float(rec.rpm_limit)
            res = await self._eval_lua(
                "bucket",
                TOKEN_BUCKET_LUA,
                [f"rl:project:{rec.project_id}:rpm"],
                [now_ms, cap, cap / 60_000.0, 1.0],
            )
            if int(res[0]) == 0:
                raise MeridianError(
                    "rate_limited_rpm",
                    f"Project RPM limit ({rec.rpm_limit}) exceeded",
                    request_id=ctx.request_id,
                    headers={"Retry-After": "1"},
                )

        if rec.tpm_limit and rec.tpm_limit > 0 and ctx.estimated_tokens > 0:
            cap = float(rec.tpm_limit)
            res = await self._eval_lua(
                "bucket",
                TOKEN_BUCKET_LUA,
                [f"rl:project:{rec.project_id}:tpm"],
                [now_ms, cap, cap / 60_000.0, float(ctx.estimated_tokens)],
            )
            if int(res[0]) == 0:
                raise MeridianError(
                    "rate_limited_tpm",
                    f"Project TPM limit ({rec.tpm_limit}) exceeded",
                    request_id=ctx.request_id,
                    headers={"Retry-After": "2"},
                )

        if ctx.reserved_micro_usd > 0 and (rec.daily_budget_usd or rec.monthly_budget_usd):
            k_bud, p_bud, o_bud = self._window_keys(ctx)
            k_cap = int((rec.daily_budget_usd or 0.0) * 1_000_000)
            p_cap = int((rec.monthly_budget_usd or 0.0) * 1_000_000)
            res = await self._eval_lua(
                "bud_reserve",
                BUDGET_RESERVE_LUA,
                [k_bud, p_bud, o_bud, f"bud:res:{ctx.request_id}"],
                [ctx.reserved_micro_usd, k_cap, p_cap, 0, 86400 * 32, rec.project_id],
            )
            if int(res[0]) == 0:
                raise MeridianError(
                    "budget_exceeded",
                    "Spend budget hard cap exceeded",
                    request_id=ctx.request_id,
                )

    async def _check_local(self, ctx: RequestContext) -> None:
        assert ctx.key_record is not None
        rec = ctx.key_record
        if rec.rpm_limit and rec.rpm_limit > 0:
            cap = float(rec.rpm_limit)
            ok = await self._local.consume_bucket(
                f"rl:project:{rec.project_id}:rpm", cap, cap / 60_000.0, 1.0
            )
            if not ok:
                raise MeridianError(
                    "rate_limited_rpm",
                    f"Project RPM limit ({rec.rpm_limit}) exceeded",
                    request_id=ctx.request_id,
                    headers={"Retry-After": "1"},
                )

        if rec.tpm_limit and rec.tpm_limit > 0 and ctx.estimated_tokens > 0:
            cap = float(rec.tpm_limit)
            ok = await self._local.consume_bucket(
                f"rl:project:{rec.project_id}:tpm",
                cap,
                cap / 60_000.0,
                float(ctx.estimated_tokens),
            )
            if not ok:
                raise MeridianError(
                    "rate_limited_tpm",
                    f"Project TPM limit ({rec.tpm_limit}) exceeded",
                    request_id=ctx.request_id,
                    headers={"Retry-After": "2"},
                )

        if ctx.reserved_micro_usd > 0 and (rec.daily_budget_usd or rec.monthly_budget_usd):
            k_bud, p_bud, o_bud = self._window_keys(ctx)
            k_cap = int((rec.daily_budget_usd or 0.0) * 1_000_000)
            p_cap = int((rec.monthly_budget_usd or 0.0) * 1_000_000)
            ok, _ = await self._local.reserve_budget(
                ctx.request_id,
                [(k_bud, k_cap), (p_bud, p_cap), (o_bud, 0)],
                ctx.reserved_micro_usd,
            )
            if not ok:
                raise MeridianError(
                    "budget_exceeded",
                    "Spend budget hard cap exceeded",
                    request_id=ctx.request_id,
                )

    async def reconcile_and_settle(self, ctx: RequestContext) -> None:
        if ctx.key_record is None:
            return
        rec = ctx.key_record
        actual_tokens = ctx.tokens_in + ctx.tokens_out
        token_refund = max(0, ctx.estimated_tokens - actual_tokens)
        actual_micro = int(float(ctx.cost_usd) * 1_000_000)

        if self._redis is not None:
            try:
                async with asyncio.timeout(self._redis_timeout_s):
                    if rec.tpm_limit and rec.tpm_limit > 0 and token_refund > 0:
                        await self._eval_lua(
                            "refund",
                            TOKEN_REFUND_LUA,
                            [f"rl:project:{rec.project_id}:tpm"],
                            [float(rec.tpm_limit), float(token_refund)],
                        )
                    if ctx.reserved_micro_usd > 0:
                        k_bud, p_bud, o_bud = self._window_keys(ctx)
                        await self._eval_lua(
                            "bud_settle",
                            BUDGET_SETTLE_LUA,
                            [k_bud, p_bud, o_bud, f"bud:res:{ctx.request_id}"],
                            [actual_micro],
                        )
                return
            except Exception as exc:
                logger.warning("redis_settle_failed", error=str(exc))
                return

        if rec.tpm_limit and rec.tpm_limit > 0 and token_refund > 0:
            await self._local.adjust_bucket(
                f"rl:project:{rec.project_id}:tpm", float(rec.tpm_limit), float(token_refund)
            )
        if ctx.reserved_micro_usd > 0 or actual_micro > 0:
            totals = await self._local.settle_budget(ctx.request_id, actual_micro)
            self._check_budget_thresholds(ctx, totals)

    def _check_budget_thresholds(self, ctx: RequestContext, totals: dict[str, int]) -> None:
        if self._emitter is None or ctx.key_record is None:
            return
        rec = ctx.key_record
        k_bud, p_bud, _ = self._window_keys(ctx)
        checks = [
            (k_bud, rec.daily_budget_usd),
            (p_bud, rec.monthly_budget_usd),
        ]
        for bkey, limit_usd in checks:
            if not limit_usd or limit_usd <= 0:
                continue
            spent = totals.get(bkey, 0) / 1_000_000.0
            ratio = spent / limit_usd
            for threshold in (0.5, 0.8, 1.0):
                guard_key = f"{bkey}:{threshold}"
                if ratio >= threshold and guard_key not in self._fired_alerts:
                    self._fired_alerts.add(guard_key)
                    pct = int(threshold * 100)
                    self._emitter.emit(
                        "meridian.alerts",
                        AlertEvent(
                            rule_id=f"budget_{pct}",
                            project_id=rec.project_id,
                            org_id=rec.org_id,
                            severity="critical" if threshold >= 1.0 else "warning",
                            title=f"Budget {pct}% threshold reached",
                            message=f"Spend ${spent:.4f} reached {pct}% of ${limit_usd:.2f} cap",
                            metadata={"budget_key": bkey, "threshold": threshold},
                        ),
                    )
