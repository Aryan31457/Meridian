from __future__ import annotations

import re
from typing import Any, Literal

from meridian_common.plugins import GuardrailAction, GuardrailContext, PluginManifest


class TopicBlocklistGuardrail:
    """Configurable per-project keyword and regex topic blocklist."""

    manifest = PluginManifest(
        name="topic_blocklist",
        version="0.1.0",
        kind="guardrail",
        compatible_with=">=0.1,<0.3",
        description="Blocks requests matching configured blocked topics or regex terms",
    )
    stage: Literal["pre_request", "post_response"] = "pre_request"
    timeout_ms: int = 30

    def __init__(self, blocked_terms: list[str] | None = None) -> None:
        self._blocked_terms = blocked_terms or []

    async def setup(self, config: dict[str, Any]) -> None:
        terms = config.get("blocked_terms")
        if isinstance(terms, list):
            self._blocked_terms = [str(t).strip() for t in terms if str(t).strip()]
        elif isinstance(terms, str):
            self._blocked_terms = [t.strip() for t in terms.split(",") if t.strip()]

    async def health_check(self) -> bool:
        return True

    async def teardown(self) -> None:
        return None

    async def check(self, ctx: GuardrailContext) -> GuardrailAction:
        if ctx.request is None:
            return GuardrailAction(action="allow", guardrail_name=self.manifest.name)

        terms = ctx.policy_config.get("blocked_terms", self._blocked_terms)
        if not terms:
            return GuardrailAction(action="allow", guardrail_name=self.manifest.name)

        findings: list[str] = []
        for msg in ctx.request.messages:
            if msg.role != "user":
                continue
            text = msg.text_content()
            for term in terms:
                if re.search(rf"\b{re.escape(str(term))}\b", text, re.IGNORECASE):
                    findings.append(str(term))

        if findings:
            return GuardrailAction(
                action="block",
                guardrail_name=self.manifest.name,
                reason=f"Blocked topic matched: {', '.join(sorted(set(findings)))}",
                findings=sorted(set(findings)),
            )
        return GuardrailAction(action="allow", guardrail_name=self.manifest.name)
