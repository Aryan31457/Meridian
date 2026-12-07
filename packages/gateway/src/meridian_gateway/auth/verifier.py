from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import structlog
from meridian_common.crypto import verify_api_key_hash
from meridian_common.errors import MeridianError
from meridian_common.plugins import TargetCandidate

logger = structlog.get_logger(__name__)


@dataclass
class KeyRecord:
    key_id: str
    project_id: str
    org_id: str
    prefix: str
    key_hash: bytes
    scopes: list[str] = field(default_factory=list)
    model_allowlist: list[str] | None = None
    expires_at_epoch: float | None = None
    revoked: bool = False
    store_bodies: bool = True
    fail_mode: str = "open"  # open | closed
    rpm_limit: int | None = None
    tpm_limit: int | None = None
    max_concurrency: int | None = None
    daily_budget_usd: float | None = None
    monthly_budget_usd: float | None = None
    routing_policies: dict[str, dict[str, Any]] = field(default_factory=dict)
    guardrail_chain: list[dict[str, Any]] = field(default_factory=list)
    cache_policy: dict[str, Any] = field(default_factory=dict)
    provider_credentials: dict[str, dict[str, str]] = field(default_factory=dict)

    def resolve_targets(
        self, model_or_alias: str
    ) -> tuple[str, list[TargetCandidate], dict[str, Any]]:
        """Resolve an alias or raw model name to (strategy, targets, retry_cfg)."""
        policy = self.routing_policies.get(model_or_alias)
        if policy:
            targets = [
                TargetCandidate(
                    provider=str(t["provider"]),
                    model=str(t["model"]),
                    weight=float(t.get("weight", 1.0)),
                    priority=int(t.get("priority", idx)),
                    context_length=int(t.get("context_length", 128000)),
                    supports_tools=bool(t.get("supports_tools", True)),
                    supports_vision=bool(t.get("supports_vision", False)),
                    supports_json_mode=bool(t.get("supports_json_mode", True)),
                    max_concurrency=int(t.get("max_concurrency", 100)),
                    input_cost_per_1m=float(t.get("input_cost_per_1m", 0.5)),
                    output_cost_per_1m=float(t.get("output_cost_per_1m", 1.5)),
                )
                for idx, t in enumerate(policy.get("targets", []))
            ]
            return (
                str(policy.get("strategy", "priority")),
                targets,
                dict(policy.get("retry", {})),
            )
        # Direct provider/model or model routing: 'provider:model' or 'fake-*' or 'gpt-*'
        if ":" in model_or_alias:
            prov, model = model_or_alias.split(":", 1)
        elif model_or_alias.startswith("claude"):
            prov, model = "anthropic", model_or_alias
        elif model_or_alias.startswith("gemini"):
            prov, model = "gemini", model_or_alias
        elif model_or_alias.startswith("llama"):
            prov, model = "ollama", model_or_alias
        elif model_or_alias.startswith("fake"):
            prov, model = "fake", model_or_alias
        else:
            prov, model = "openai", model_or_alias
        return (
            "priority",
            [TargetCandidate(provider=prov, model=model, priority=0)],
            {"max_attempts": 2, "base_delay_ms": 50},
        )


KeyLoader = Callable[[str], Awaitable[list[KeyRecord]]]
LastUsedFlusher = Callable[[list[tuple[str, float]]], Awaitable[None]]


class InMemoryKeyStore:
    """Thread/async-safe key & policy store used by tests, standalone mode, and fallback."""

    def __init__(self) -> None:
        self._by_prefix: dict[str, list[KeyRecord]] = {}
        self._by_id: dict[str, KeyRecord] = {}

    def add(self, record: KeyRecord) -> None:
        self._by_id[record.key_id] = record
        lst = self._by_prefix.setdefault(record.prefix, [])
        self._by_prefix[record.prefix] = [r for r in lst if r.key_id != record.key_id] + [record]

    def revoke(self, key_id: str) -> None:
        rec = self._by_id.get(key_id)
        if rec is not None:
            rec.revoked = True

    async def load_by_prefix(self, prefix: str) -> list[KeyRecord]:
        return list(self._by_prefix.get(prefix, []))


class KeyVerifier:
    """Verifies bearer tokens using prefix lookup, constant-time hashing, and TTL policy cache."""

    def __init__(
        self,
        loader: KeyLoader,
        *,
        cache_ttl_s: float = 30.0,
        last_used_flusher: LastUsedFlusher | None = None,
    ) -> None:
        self._loader = loader
        self._cache_ttl_s = cache_ttl_s
        self._cache: dict[str, tuple[float, list[KeyRecord]]] = {}
        self._revoked_ids: set[str] = set()
        self._pending_last_used: dict[str, float] = {}
        self._last_used_flusher = last_used_flusher

    def invalidate_prefix(self, prefix: str) -> None:
        self._cache.pop(prefix, None)

    def mark_revoked(self, key_id: str, prefix: str | None = None) -> None:
        self._revoked_ids.add(key_id)
        if prefix:
            self._cache.pop(prefix, None)

    async def verify(self, auth_header: str | None) -> KeyRecord:
        if not auth_header or not auth_header.startswith("Bearer "):
            raise MeridianError("auth_invalid_key", "Missing or malformed Authorization header")
        raw_key = auth_header[7:].strip()
        if len(raw_key) < 12:
            raise MeridianError("auth_invalid_key", "Invalid API key format")
        prefix = raw_key[:12]

        now = time.time()
        cached = self._cache.get(prefix)
        if cached is not None and (now - cached[0]) < self._cache_ttl_s:
            candidates = cached[1]
        else:
            candidates = await self._loader(prefix)
            self._cache[prefix] = (now, candidates)

        matched: KeyRecord | None = None
        for cand in candidates:
            if verify_api_key_hash(raw_key, cand.key_hash):
                matched = cand
                break

        if matched is None:
            raise MeridianError("auth_invalid_key", "Invalid Meridian API key")
        if matched.revoked or matched.key_id in self._revoked_ids:
            raise MeridianError("auth_invalid_key", "API key has been revoked")
        if matched.expires_at_epoch is not None and now >= matched.expires_at_epoch:
            raise MeridianError("auth_invalid_key", "API key has expired")

        self._pending_last_used[matched.key_id] = now
        return matched

    async def flush_last_used(self) -> int:
        if not self._pending_last_used or self._last_used_flusher is None:
            count = len(self._pending_last_used)
            self._pending_last_used.clear()
            return count
        batch = list(self._pending_last_used.items())
        self._pending_last_used.clear()
        await self._last_used_flusher(batch)
        return len(batch)

    async def run_last_used_loop(self, interval_s: float = 5.0) -> None:
        while True:
            await asyncio.sleep(interval_s)
            try:
                await self.flush_last_used()
            except Exception as exc:
                logger.warning("last_used_flush_failed", error=str(exc))
