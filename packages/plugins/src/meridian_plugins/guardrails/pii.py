from __future__ import annotations

import re
from typing import Any, Literal

from meridian_common.plugins import GuardrailAction, GuardrailContext, PluginManifest

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PHONE_RE = re.compile(r"(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b")
_CC_RE = re.compile(r"\b(?:\d[ -]*?){13,16}\b")
_IPV4_RE = re.compile(
    r"\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\b"
)


def _luhn_valid(digits: str) -> bool:
    nums = [int(c) for c in digits if c.isdigit()]
    if len(nums) < 13 or len(nums) > 16:
        return False
    checksum = 0
    reverse = nums[::-1]
    for idx, d in enumerate(reverse):
        if idx % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        checksum += d
    return checksum % 10 == 0


def scan_and_redact_pii(text: str, *, mode: str = "redact") -> tuple[str, list[str]]:
    findings: list[str] = []
    updated = text

    def _replace(pattern: re.Pattern[str], label: str, mask_token: str) -> None:
        nonlocal updated
        matches = list(pattern.finditer(updated))
        if not matches:
            return
        if label == "CREDIT_CARD":
            valid = [m for m in matches if _luhn_valid(m.group(0))]
            if not valid:
                return
            findings.append(label)
            if mode == "redact":
                for m in reversed(valid):
                    updated = updated[: m.start()] + f"[REDACTED_{label}]" + updated[m.end() :]
            elif mode == "mask":
                for m in reversed(valid):
                    val = m.group(0)
                    masked = "*" * max(0, len(val) - 4) + val[-4:]
                    updated = updated[: m.start()] + masked + updated[m.end() :]
            return

        findings.append(label)
        if mode == "redact":
            updated = pattern.sub(f"[REDACTED_{label}]", updated)
        elif mode == "mask":
            updated = pattern.sub(mask_token, updated)

    _replace(_SSN_RE, "SSN", "***-**-****")
    _replace(_CC_RE, "CREDIT_CARD", "****-****-****-****")
    _replace(_EMAIL_RE, "EMAIL", "***@***.***")
    _replace(_PHONE_RE, "PHONE", "***-***-****")
    _replace(_IPV4_RE, "IP_ADDRESS", "***.***.***.***")
    return updated, findings


class PIIRedactorGuardrail:
    """Detects and redacts, masks, or blocks PII in incoming messages."""

    manifest = PluginManifest(
        name="pii_redactor",
        version="0.1.0",
        kind="guardrail",
        compatible_with=">=0.1,<0.3",
        description="Regex + Luhn PII detector supporting redact, mask, and block modes",
    )
    stage: Literal["pre_request", "post_response"] = "pre_request"
    timeout_ms: int = 50

    def __init__(self, default_mode: str = "redact") -> None:
        self._default_mode = default_mode

    async def setup(self, config: dict[str, Any]) -> None:
        self._default_mode = str(config.get("mode", self._default_mode))

    async def health_check(self) -> bool:
        return True

    async def teardown(self) -> None:
        return None

    async def check(self, ctx: GuardrailContext) -> GuardrailAction:
        if ctx.request is None:
            return GuardrailAction(action="allow", guardrail_name=self.manifest.name)

        mode = str(ctx.policy_config.get("mode", self._default_mode))
        all_findings: list[str] = []
        changed = False

        for msg in ctx.request.messages:
            if isinstance(msg.content, str) and msg.content:
                new_text, found = scan_and_redact_pii(msg.content, mode=mode)
                if found:
                    all_findings.extend(found)
                    if mode in ("redact", "mask") and new_text != msg.content:
                        msg.content = new_text
                        changed = True

        unique = sorted(set(all_findings))
        if not unique:
            return GuardrailAction(action="allow", guardrail_name=self.manifest.name)
        if mode == "block":
            return GuardrailAction(
                action="block",
                guardrail_name=self.manifest.name,
                reason=f"PII detected: {', '.join(unique)}",
                findings=unique,
            )
        return GuardrailAction(
            action="mask" if mode == "mask" and changed else "redact",
            guardrail_name=self.manifest.name,
            reason=f"PII sanitized: {', '.join(unique)}",
            findings=unique,
        )
