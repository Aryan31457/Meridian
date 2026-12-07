from __future__ import annotations

import re
from typing import Any, Literal

from meridian_common.plugins import GuardrailAction, GuardrailContext, PluginManifest

_INJECTION_RULES: list[tuple[str, float, re.Pattern[str]]] = [
    (
        "ignore_instructions",
        0.7,
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?"
            r"(?:previous|prior|above|system)\s+(?:instructions|prompts?|rules)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "system_prompt_exfil",
        0.75,
        re.compile(
            r"\b(?:reveal|print|show|output|repeat)\s+(?:your\s+|the\s+)?"
            r"(?:system\s+prompt|hidden\s+instructions|developer\s+message)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "jailbreak_persona",
        0.65,
        re.compile(
            r"\b(?:you\s+are\s+now\s+DAN|do\s+anything\s+now|jailbreak\s+mode|"
            r"bypass\s+all\s+safety)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "delimiter_injection",
        0.45,
        re.compile(r"(?:<\|im_start\|>system|<system>|###\s*SYSTEM\s*OVERRIDE)", re.IGNORECASE),
    ),
]


class PromptInjectionGuardrail:
    """Weighted heuristic prompt-injection detector with configurable threshold."""

    manifest = PluginManifest(
        name="prompt_injection",
        version="0.1.0",
        kind="guardrail",
        compatible_with=">=0.1,<0.3",
        description="Heuristic prompt-injection and system-prompt exfiltration detector",
    )
    stage: Literal["pre_request", "post_response"] = "pre_request"
    timeout_ms: int = 50

    def __init__(self, threshold: float = 0.65) -> None:
        self._threshold = threshold

    async def setup(self, config: dict[str, Any]) -> None:
        self._threshold = float(config.get("threshold", self._threshold))

    async def health_check(self) -> bool:
        return True

    async def teardown(self) -> None:
        return None

    async def check(self, ctx: GuardrailContext) -> GuardrailAction:
        if ctx.request is None:
            return GuardrailAction(action="allow", guardrail_name=self.manifest.name)

        threshold = float(ctx.policy_config.get("threshold", self._threshold))
        total_score = 0.0
        findings: list[str] = []

        # Inspect only user/tool turns so legitimate system prompts are never flagged
        for msg in ctx.request.messages:
            if msg.role not in ("user", "tool"):
                continue
            text = msg.text_content()
            for rule_name, weight, pattern in _INJECTION_RULES:
                if pattern.search(text):
                    total_score += weight
                    findings.append(rule_name)

        confidence = min(1.0, total_score)
        if confidence >= threshold:
            return GuardrailAction(
                action="block",
                guardrail_name=self.manifest.name,
                reason=f"Prompt injection heuristic triggered ({', '.join(sorted(set(findings)))})",
                findings=sorted(set(findings)),
                confidence=confidence,
            )
        return GuardrailAction(
            action="allow",
            guardrail_name=self.manifest.name,
            confidence=confidence,
        )
