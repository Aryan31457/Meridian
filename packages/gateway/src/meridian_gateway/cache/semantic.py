from __future__ import annotations

import asyncio
import hashlib
import json
import math
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from meridian_common.schemas import ChatMessage, ChatRequest, ChatResponse
from meridian_gateway.pipeline.context import RequestContext


def normalize_prompt_text(messages: list[ChatMessage]) -> str:
    """Extract normalized user/assistant turns (excluding system) for semantic embedding."""
    turns: list[str] = []
    for msg in messages:
        if msg.role in ("system", "developer"):
            continue
        txt = " ".join(msg.text_content().strip().lower().split())
        if txt:
            turns.append(f"{msg.role}:{txt}")
    return "\n".join(turns)


def build_cache_fingerprint(req: ChatRequest, *, resolved_model: str | None = None) -> str:
    """Safe fingerprint ensuring different system prompts, tools, or high temps never collide."""
    system_parts = [
        m.text_content().strip() for m in req.messages if m.role in ("system", "developer")
    ]
    temp = 1.0 if req.temperature is None else req.temperature
    temp_bucket = "low" if temp <= 0.3 else f"high:{round(temp, 1)}"
    payload = {
        "model_family": (resolved_model or req.model).split(":")[0],
        "system_hash": hashlib.sha256("\n".join(system_parts).encode("utf-8")).hexdigest(),
        "tools_hash": hashlib.sha256(
            json.dumps([t.model_dump() for t in (req.tools or [])], sort_keys=True).encode("utf-8")
        ).hexdigest(),
        "response_format": req.response_format or {},
        "temp_bucket": temp_bucket,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def compute_text_embedding(text: str, dims: int = 384) -> list[float]:
    """Deterministic local 384-dim word+trigram semantic encoder (run in thread pool)."""
    vec = [0.0] * dims
    cleaned = " ".join(text.lower().split())
    if not cleaned:
        return vec

    tokens = cleaned.split()
    for tok in tokens:
        # Word unigram weight
        idx = int.from_bytes(
            hashlib.blake2b(f"w:{tok}".encode(), digest_size=2).digest(), "big"
        )
        vec[idx % dims] += 2.0
        # Character 3-grams capture morphological & near-paraphrase overlap
        padded = f"^{tok}$"
        for i in range(max(1, len(padded) - 2)):
            gram = padded[i : i + 3]
            gidx = int.from_bytes(
                hashlib.blake2b(f"g:{gram}".encode(), digest_size=2).digest(), "big"
            )
            vec[gidx % dims] += 0.6

    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine_sim(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    return max(-1.0, min(1.0, dot))


@dataclass
class _CachedItem:
    project_id: str
    fingerprint: str
    embedding: list[float]
    response_dict: dict[str, Any]
    expires_at: float
    estimated_cost_usd: float = 0.0


class ExactAndSemanticCache:
    """Two-tier (exact hash + tenant-isolated semantic vector) cache with idempotency support."""

    def __init__(self, *, max_entries: int = 5000, default_threshold: float = 0.90) -> None:
        self._max_entries = max_entries
        self._default_threshold = default_threshold
        self._exact: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self._semantic: list[_CachedItem] = []
        self._idempotency: dict[str, tuple[float, dict[str, Any]]] = {}
        self._embed_cache: OrderedDict[str, list[float]] = OrderedDict()
        self.hits = 0
        self.misses = 0
        self.exact_hits = 0
        self.semantic_hits = 0
        self.estimated_savings_usd = 0.0

    async def _embed(self, text: str) -> list[float]:
        if text in self._embed_cache:
            self._embed_cache.move_to_end(text)
            return self._embed_cache[text]
        vec = await asyncio.to_thread(compute_text_embedding, text)
        self._embed_cache[text] = vec
        if len(self._embed_cache) > 2000:
            self._embed_cache.popitem(last=False)
        return vec

    def _route_policy(self, ctx: RequestContext) -> tuple[str, int, float]:
        assert ctx.key_record is not None
        cp = ctx.key_record.cache_policy
        route_cfg = cp.get(ctx.alias) or cp.get("*") or cp
        mode = str(route_cfg.get("mode", "semantic"))
        ttl_s = int(route_cfg.get("ttl_seconds", 3600))
        threshold = float(route_cfg.get("similarity_threshold", self._default_threshold))
        if ctx.cache_directive in ("off", "bypass", "exact", "semantic"):
            mode = ctx.cache_directive
        return mode, ttl_s, threshold

    def _exact_key(self, project_id: str, fingerprint: str, req: ChatRequest) -> str:
        raw = json.dumps(
            {
                "project_id": project_id,
                "fp": fingerprint,
                "messages": [m.model_dump(exclude_none=True) for m in req.messages],
            },
            sort_keys=True,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def lookup(self, ctx: RequestContext) -> ChatResponse | None:
        if ctx.chat_request is None or ctx.key_record is None:
            return None

        # Check idempotency key first (G8)
        now = time.time()
        if ctx.idempotency_key:
            idem_k = f"{ctx.key_record.key_id}:{ctx.idempotency_key}"
            hit = self._idempotency.get(idem_k)
            if hit and hit[0] > now:
                return ChatResponse.model_validate(hit[1])

        mode, _, threshold = self._route_policy(ctx)
        if mode in ("off", "bypass"):
            return None

        # Only cache deterministic/low-temperature requests unless explicit exact cache requested
        temp = 1.0 if ctx.chat_request.temperature is None else ctx.chat_request.temperature
        if mode == "semantic" and temp > 0.3:
            self.misses += 1
            return None

        fp = build_cache_fingerprint(ctx.chat_request)
        exact_k = self._exact_key(ctx.key_record.project_id, fp, ctx.chat_request)
        exact_hit = self._exact.get(exact_k)
        if exact_hit is not None:
            if exact_hit[0] > now:
                self._exact.move_to_end(exact_k)
                self.hits += 1
                self.exact_hits += 1
                return ChatResponse.model_validate(exact_hit[1])
            self._exact.pop(exact_k, None)

        if mode == "exact":
            self.misses += 1
            return None

        norm_text = normalize_prompt_text(ctx.chat_request.messages)
        if not norm_text:
            self.misses += 1
            return None
        query_vec = await self._embed(norm_text)

        best_score = -1.0
        best_item: _CachedItem | None = None
        for item in self._semantic:
            if item.expires_at <= now:
                continue
            if item.project_id != ctx.key_record.project_id or item.fingerprint != fp:
                continue
            sim = cosine_sim(query_vec, item.embedding)
            if sim > best_score:
                best_score = sim
                best_item = item

        if best_item is not None and best_score >= threshold:
            self.hits += 1
            self.semantic_hits += 1
            self.estimated_savings_usd += best_item.estimated_cost_usd
            return ChatResponse.model_validate(best_item.response_dict)

        self.misses += 1
        return None

    async def store(self, ctx: RequestContext, response: ChatResponse) -> None:
        if ctx.chat_request is None or ctx.key_record is None:
            return
        now = time.time()
        resp_dict = response.model_dump()

        if ctx.idempotency_key:
            idem_k = f"{ctx.key_record.key_id}:{ctx.idempotency_key}"
            self._idempotency[idem_k] = (now + 3600, resp_dict)

        mode, ttl_s, _ = self._route_policy(ctx)
        if mode in ("off", "bypass") or ctx.guardrail_modified:
            return
        if any(c.message.tool_calls for c in response.choices):
            return

        temp = 1.0 if ctx.chat_request.temperature is None else ctx.chat_request.temperature
        fp = build_cache_fingerprint(ctx.chat_request)
        exact_k = self._exact_key(ctx.key_record.project_id, fp, ctx.chat_request)
        self._exact[exact_k] = (now + ttl_s, resp_dict)
        if len(self._exact) > self._max_entries:
            self._exact.popitem(last=False)

        if mode == "semantic" and temp <= 0.3:
            norm_text = normalize_prompt_text(ctx.chat_request.messages)
            if norm_text:
                vec = await self._embed(norm_text)
                self._semantic.append(
                    _CachedItem(
                        project_id=ctx.key_record.project_id,
                        fingerprint=fp,
                        embedding=vec,
                        response_dict=resp_dict,
                        expires_at=now + ttl_s,
                        estimated_cost_usd=float(ctx.cost_usd),
                    )
                )
                if len(self._semantic) > self._max_entries:
                    self._semantic = self._semantic[-self._max_entries :]

    def stats(self) -> dict[str, Any]:
        total = self.hits + self.misses
        return {
            "hits": self.hits,
            "misses": self.misses,
            "exact_hits": self.exact_hits,
            "semantic_hits": self.semantic_hits,
            "hit_rate": round(self.hits / total, 4) if total > 0 else 0.0,
            "estimated_savings_usd": round(self.estimated_savings_usd, 6),
            "entries": len(self._semantic),
        }
