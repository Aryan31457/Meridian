from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Awaitable, Callable
from typing import Any

from meridian_common.plugins import EvalItem, PluginManifest, Score


class _BaseEvaluator:
    async def setup(self, config: dict[str, Any]) -> None:
        return None

    async def health_check(self) -> bool:
        return True

    async def teardown(self) -> None:
        return None


class ExactMatchEvaluator(_BaseEvaluator):
    manifest = PluginManifest(
        name="exact_match",
        version="0.1.0",
        kind="evaluator",
        compatible_with=">=0.1,<0.3",
        description="Exact normalized string match against expected output",
    )

    async def score(self, item: EvalItem, output: str) -> Score:
        expected = "" if item.expected is None else str(item.expected)
        norm_out = output.strip().lower()
        norm_exp = expected.strip().lower()
        matched = norm_out == norm_exp
        return Score(
            evaluator=self.manifest.name,
            score=1.0 if matched else 0.0,
            passed=matched,
            reason="Exact match" if matched else f"Expected {norm_exp!r}, got {norm_out!r}",
        )


class RegexEvaluator(_BaseEvaluator):
    manifest = PluginManifest(
        name="regex",
        version="0.1.0",
        kind="evaluator",
        compatible_with=">=0.1,<0.3",
        description="Regex pattern match evaluator against item.expected or rubric",
    )

    async def score(self, item: EvalItem, output: str) -> Score:
        pattern = str(item.expected or item.rubric or "")
        if not pattern:
            return Score(evaluator=self.manifest.name, score=0.0, passed=False, reason="No pattern")
        matched = bool(re.search(pattern, output, re.IGNORECASE | re.DOTALL))
        return Score(
            evaluator=self.manifest.name,
            score=1.0 if matched else 0.0,
            passed=matched,
            reason=f"Pattern {pattern!r} {'matched' if matched else 'did not match'}",
        )


class JsonSchemaEvaluator(_BaseEvaluator):
    manifest = PluginManifest(
        name="json_schema",
        version="0.1.0",
        kind="evaluator",
        compatible_with=">=0.1,<0.3",
        description="Validates JSON output syntax and required keys/types from expected schema",
    )

    async def score(self, item: EvalItem, output: str) -> Score:
        try:
            parsed = json.loads(output)
        except json.JSONDecodeError as exc:
            return Score(
                evaluator=self.manifest.name,
                score=0.0,
                passed=False,
                reason=f"Invalid JSON: {exc}",
            )
        schema = item.expected if isinstance(item.expected, dict) else {}
        required = schema.get("required", [])
        if required and isinstance(parsed, dict):
            missing = [k for k in required if k not in parsed]
            if missing:
                return Score(
                    evaluator=self.manifest.name,
                    score=0.5,
                    passed=False,
                    reason=f"Missing required keys: {missing}",
                    detail={"missing": missing},
                )
        return Score(evaluator=self.manifest.name, score=1.0, passed=True, reason="Valid JSON")


def _char_ngram_embedding(text: str, dims: int = 128) -> list[float]:
    vec = [0.0] * dims
    normalized = " ".join(text.lower().split())
    if not normalized:
        return vec
    for i in range(max(1, len(normalized) - 2)):
        gram = normalized[i : i + 3]
        idx = int.from_bytes(hashlib.blake2b(gram.encode("utf-8"), digest_size=2).digest(), "big")
        vec[idx % dims] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


class SimilarityEvaluator(_BaseEvaluator):
    manifest = PluginManifest(
        name="similarity",
        version="0.1.0",
        kind="evaluator",
        compatible_with=">=0.1,<0.3",
        description="Cosine embedding similarity against expected reference answer",
    )

    def __init__(self, threshold: float = 0.75) -> None:
        self._threshold = threshold

    async def setup(self, config: dict[str, Any]) -> None:
        self._threshold = float(config.get("threshold", self._threshold))

    async def score(self, item: EvalItem, output: str) -> Score:
        expected = "" if item.expected is None else str(item.expected)
        sim = cosine_similarity(_char_ngram_embedding(expected), _char_ngram_embedding(output))
        return Score(
            evaluator=self.manifest.name,
            score=round(sim, 4),
            passed=sim >= self._threshold,
            reason=f"Cosine similarity={sim:.3f} (threshold={self._threshold:.2f})",
        )


JudgeCaller = Callable[[str, str, str], Awaitable[tuple[float, str, float]]]


class LLMJudgeEvaluator(_BaseEvaluator):
    """LLM-as-judge evaluator dogfooding the gateway (or injected judge callback)."""

    manifest = PluginManifest(
        name="llm_judge",
        version="0.1.0",
        kind="evaluator",
        compatible_with=">=0.1,<0.3",
        description="Rubric-based LLM judge routing judge calls through Meridian gateway",
    )

    def __init__(self, judge_fn: JudgeCaller | None = None, threshold: float = 0.7) -> None:
        self._judge_fn = judge_fn
        self._threshold = threshold

    def set_judge_fn(self, judge_fn: JudgeCaller) -> None:
        self._judge_fn = judge_fn

    async def setup(self, config: dict[str, Any]) -> None:
        self._threshold = float(config.get("threshold", self._threshold))

    async def score(self, item: EvalItem, output: str) -> Score:
        rubric = item.rubric or f"Output must accurately answer and align with: {item.expected}"
        prompt_str = json.dumps(item.input)
        if self._judge_fn is not None:
            raw_score, rationale, cost_usd = await self._judge_fn(prompt_str, output, rubric)
            clamped = max(0.0, min(1.0, float(raw_score)))
            return Score(
                evaluator=self.manifest.name,
                score=clamped,
                passed=clamped >= self._threshold,
                reason=rationale,
                cost_usd=cost_usd,
            )
        # Deterministic lexical-rubric fallback when no gateway judge is wired
        sim = cosine_similarity(
            _char_ngram_embedding(str(item.expected or rubric)),
            _char_ngram_embedding(output),
        )
        return Score(
            evaluator=self.manifest.name,
            score=round(sim, 4),
            passed=sim >= self._threshold,
            reason="Offline rubric heuristic fallback (no live judge configured)",
            cost_usd=0.0,
        )
