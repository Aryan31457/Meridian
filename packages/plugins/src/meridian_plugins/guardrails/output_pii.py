from __future__ import annotations

from typing import Any, Literal

from meridian_common.plugins import GuardrailAction, GuardrailContext, PluginManifest
from meridian_plugins.guardrails.pii import scan_and_redact_pii


class OutputPIIGuardrail:
    """Post-response guardrail that scans and sanitizes PII in model outputs."""

    manifest = PluginManifest(
        name="output_pii",
        version="0.1.0",
        kind="guardrail",
        compatible_with=">=0.1,<0.3",
        description="Post-response PII scanning and redaction before returning to client",
    )
    stage: Literal["pre_request", "post_response"] = "post_response"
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
        if ctx.response is None:
            return GuardrailAction(action="allow", guardrail_name=self.manifest.name)

        mode = str(ctx.policy_config.get("mode", self._default_mode))
        findings: list[str] = []

        for choice in ctx.response.choices:
            content = choice.message.content
            if isinstance(content, str) and content:
                updated, found = scan_and_redact_pii(content, mode=mode)
                if found:
                    findings.extend(found)
                    if mode in ("redact", "mask"):
                        choice.message.content = updated

        unique = sorted(set(findings))
        if not unique:
            return GuardrailAction(action="allow", guardrail_name=self.manifest.name)
        if mode == "block":
            return GuardrailAction(
                action="block",
                guardrail_name=self.manifest.name,
                reason=f"Response contained PII: {', '.join(unique)}",
                findings=unique,
            )
        return GuardrailAction(
            action="redact",
            guardrail_name=self.manifest.name,
            reason=f"Response PII redacted: {', '.join(unique)}",
            findings=unique,
        )
