from __future__ import annotations

from typing import Any, Literal

from meridian_common.plugins import GuardrailAction, GuardrailContext, PluginManifest


class ExampleGuardrail:
    manifest = PluginManifest(
        name="example_guardrail",
        version="0.1.0",
        kind="guardrail",
        compatible_with=">=0.1,<0.3",
    )
    stage: Literal["pre_request", "post_response"] = "pre_request"
    timeout_ms: int = 30

    async def setup(self, config: dict[str, Any]) -> None:
        return None

    async def health_check(self) -> bool:
        return True

    async def teardown(self) -> None:
        return None

    async def check(self, ctx: GuardrailContext) -> GuardrailAction:
        return GuardrailAction(action="allow", guardrail_name=self.manifest.name)
