from __future__ import annotations

import re
from typing import Any, Literal

from meridian_common.plugins import GuardrailAction, GuardrailContext, PluginManifest

_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OPENAI_KEY", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("ANTHROPIC_KEY", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}\b")),
    ("AWS_ACCESS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GITHUB_PAT", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("PRIVATE_KEY_BLOCK", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("JWT_TOKEN", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[0-9]{8,}-[A-Za-z0-9-]{8,}\b")),
]


class SecretScannerGuardrail:
    """Scans requests for leaked API keys, tokens, and private keys."""

    manifest = PluginManifest(
        name="secret_scanner",
        version="0.1.0",
        kind="guardrail",
        compatible_with=">=0.1,<0.3",
        description="Detects and blocks or redacts API keys, JWTs, and private keys",
    )
    stage: Literal["pre_request", "post_response"] = "pre_request"
    timeout_ms: int = 50

    def __init__(self, default_mode: str = "block") -> None:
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
        findings: list[str] = []

        for msg in ctx.request.messages:
            if not isinstance(msg.content, str):
                continue
            text = msg.content
            for label, pattern in _SECRET_PATTERNS:
                if pattern.search(text):
                    findings.append(label)
                    if mode == "redact":
                        text = pattern.sub(f"[REDACTED_{label}]", text)
            if mode == "redact" and text != msg.content:
                msg.content = text

        unique = sorted(set(findings))
        if not unique:
            return GuardrailAction(action="allow", guardrail_name=self.manifest.name)
        if mode == "block":
            return GuardrailAction(
                action="block",
                guardrail_name=self.manifest.name,
                reason=f"Secret material detected: {', '.join(unique)}",
                findings=unique,
            )
        return GuardrailAction(
            action="redact",
            guardrail_name=self.manifest.name,
            reason=f"Secrets redacted: {', '.join(unique)}",
            findings=unique,
        )
