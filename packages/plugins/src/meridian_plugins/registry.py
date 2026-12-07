from __future__ import annotations

import asyncio
import importlib.metadata
import re
from typing import Any

from meridian_common.errors import MeridianError
from meridian_common.plugins import (
    BasePlugin,
    Evaluator,
    EventSink,
    Guardrail,
    GuardrailAction,
    GuardrailContext,
    Notifier,
    PluginKind,
    PluginManifest,
    Provider,
    RouterStrategy,
)
from meridian_common.telemetry import PLUGIN_ERRORS_TOTAL

MERIDIAN_API_VERSION = (0, 1, 0)
_SEMVER_CONSTRAINT_RE = re.compile(r"^(>=|<=|>|<|==)?(\d+)\.(\d+)(?:\.(\d+))?$")


def _parse_version(v: str) -> tuple[int, int, int]:
    parts = v.strip().split(".")
    major = int(parts[0]) if len(parts) > 0 else 0
    minor = int(parts[1]) if len(parts) > 1 else 0
    patch = int(parts[2]) if len(parts) > 2 else 0
    return (major, minor, patch)


def is_version_compatible(
    constraint: str,
    current: tuple[int, int, int] = MERIDIAN_API_VERSION,
) -> bool:
    """Validate simple comma-separated version specifiers such as '>=0.1,<0.3'."""
    if not constraint.strip():
        return True
    for clause in constraint.split(","):
        clause = clause.strip()
        m = _SEMVER_CONSTRAINT_RE.match(clause)
        if not m:
            return False
        op = m.group(1) or "=="
        target = (int(m.group(2)), int(m.group(3)), int(m.group(4) or 0))
        if op == ">=" and not (current >= target):
            return False
        if op == "<=" and not (current <= target):
            return False
        if op == ">" and not (current > target):
            return False
        if op == "<" and not (current < target):
            return False
        if op == "==" and not (current == target):
            return False
    return True


class PluginRegistry:
    """Typed registry for Meridian plugins discovered via entry points or direct registration."""

    def __init__(self) -> None:
        self._plugins: dict[tuple[PluginKind, str], BasePlugin] = {}
        self._configs: dict[str, dict[str, Any]] = {}

    def register(self, plugin: BasePlugin) -> None:
        manifest = plugin.manifest
        if not isinstance(manifest, PluginManifest):
            raise TypeError(f"Plugin {plugin!r} missing valid PluginManifest")
        if not is_version_compatible(manifest.compatible_with):
            raise ValueError(
                f"Plugin {manifest.name} ({manifest.compatible_with}) incompatible with API 0.1.0"
            )
        self._plugins[(manifest.kind, manifest.name)] = plugin

    def discover_entry_points(self, group: str = "meridian.plugins") -> list[str]:
        loaded: list[str] = []
        eps = importlib.metadata.entry_points(group=group)
        for ep in eps:
            cls_or_factory = ep.load()
            plugin = cls_or_factory() if isinstance(cls_or_factory, type) else cls_or_factory
            self.register(plugin)
            loaded.append(plugin.manifest.name)
        return loaded

    def register_builtins(self) -> None:
        from meridian_plugins.evaluators.builtin import (
            ExactMatchEvaluator,
            JsonSchemaEvaluator,
            LLMJudgeEvaluator,
            RegexEvaluator,
            SimilarityEvaluator,
        )
        from meridian_plugins.guardrails.blocklist import TopicBlocklistGuardrail
        from meridian_plugins.guardrails.injection import PromptInjectionGuardrail
        from meridian_plugins.guardrails.output_pii import OutputPIIGuardrail
        from meridian_plugins.guardrails.pii import PIIRedactorGuardrail
        from meridian_plugins.guardrails.secrets import SecretScannerGuardrail
        from meridian_plugins.notifiers.notifiers import (
            EmailNotifier,
            SlackNotifier,
            WebhookNotifier,
        )
        from meridian_plugins.providers.anthropic import AnthropicProvider
        from meridian_plugins.providers.fake import FakeProvider
        from meridian_plugins.providers.gemini import GeminiProvider
        from meridian_plugins.providers.ollama import OllamaProvider
        from meridian_plugins.providers.openai import OpenAIProvider
        from meridian_plugins.routers.strategies import (
            LowestCostStrategy,
            LowestLatencyStrategy,
            PriorityStrategy,
            WeightedStrategy,
        )

        builtins: list[BasePlugin] = [
            OpenAIProvider(),
            AnthropicProvider(),
            GeminiProvider(),
            OllamaProvider(),
            FakeProvider(),
            PIIRedactorGuardrail(),
            SecretScannerGuardrail(),
            PromptInjectionGuardrail(),
            TopicBlocklistGuardrail(),
            OutputPIIGuardrail(),
            PriorityStrategy(),
            LowestCostStrategy(),
            LowestLatencyStrategy(),
            WeightedStrategy(),
            ExactMatchEvaluator(),
            RegexEvaluator(),
            JsonSchemaEvaluator(),
            SimilarityEvaluator(),
            LLMJudgeEvaluator(),
            WebhookNotifier(),
            SlackNotifier(),
            EmailNotifier(),
        ]
        for plugin in builtins:
            self.register(plugin)

    async def setup_all(self, configs: dict[str, dict[str, Any]] | None = None) -> None:
        self._configs = configs or {}
        for (_, name), plugin in self._plugins.items():
            await plugin.setup(self._configs.get(name, {}))

    async def teardown_all(self) -> None:
        for plugin in self._plugins.values():
            await plugin.teardown()

    async def health_report(self) -> list[dict[str, Any]]:
        report: list[dict[str, Any]] = []
        for (kind, name), plugin in sorted(self._plugins.items()):
            healthy = False
            try:
                async with asyncio.timeout(2.0):
                    healthy = await plugin.health_check()
            except Exception:
                healthy = False
            report.append(
                {
                    "name": name,
                    "kind": kind,
                    "version": plugin.manifest.version,
                    "compatible_with": plugin.manifest.compatible_with,
                    "healthy": healthy,
                }
            )
        return report

    def get_provider(self, name: str) -> Provider:
        plugin = self._plugins.get(("provider", name))
        if plugin is None:
            raise MeridianError("provider_unavailable", f"Unknown provider plugin: {name}")
        return plugin  # type: ignore[return-value]

    def list_providers(self) -> list[Provider]:
        return [
            p  # type: ignore[misc]
            for (kind, _), p in self._plugins.items()
            if kind == "provider"
        ]

    def get_guardrail(self, name: str) -> Guardrail | None:
        plugin = self._plugins.get(("guardrail", name))
        return plugin  # type: ignore[return-value]

    def get_guardrails(self, stage: str) -> list[Guardrail]:
        return [
            p  # type: ignore[misc]
            for (kind, _), p in self._plugins.items()
            if kind == "guardrail" and getattr(p, "stage", None) == stage
        ]

    def get_evaluator(self, name: str) -> Evaluator:
        plugin = self._plugins.get(("evaluator", name))
        if plugin is None:
            raise KeyError(f"Unknown evaluator plugin: {name}")
        return plugin  # type: ignore[return-value]

    def get_router_strategy(self, name: str) -> RouterStrategy:
        plugin = self._plugins.get(("router", name))
        if plugin is None:
            plugin = self._plugins.get(("router", "priority"))
        if plugin is None:
            raise KeyError(f"Unknown router strategy: {name}")
        return plugin  # type: ignore[return-value]

    def get_notifier(self, name: str) -> Notifier | None:
        plugin = self._plugins.get(("notifier", name))
        return plugin  # type: ignore[return-value]

    def get_sink(self, name: str) -> EventSink | None:
        plugin = self._plugins.get(("sink", name))
        return plugin  # type: ignore[return-value]


async def run_guardrail_isolated(
    guardrail: Guardrail,
    ctx: GuardrailContext,
    *,
    failure_mode: str = "skip",
) -> GuardrailAction:
    """Execute a hot-path guardrail plugin under a strict timeout with error isolation."""
    timeout_s = max(0.005, guardrail.timeout_ms / 1000.0)
    try:
        async with asyncio.timeout(timeout_s):
            return await guardrail.check(ctx)
    except TimeoutError:
        PLUGIN_ERRORS_TOTAL.labels("guardrail", guardrail.manifest.name, "timeout").inc()
        if failure_mode == "block":
            return GuardrailAction(
                action="block",
                guardrail_name=guardrail.manifest.name,
                reason=f"Guardrail timed out after {guardrail.timeout_ms}ms (fail-closed)",
            )
        return GuardrailAction(
            action="allow",
            guardrail_name=guardrail.manifest.name,
            reason=f"Guardrail timed out after {guardrail.timeout_ms}ms (skipped)",
        )
    except Exception as exc:
        PLUGIN_ERRORS_TOTAL.labels("guardrail", guardrail.manifest.name, "exception").inc()
        if failure_mode == "block":
            return GuardrailAction(
                action="block",
                guardrail_name=guardrail.manifest.name,
                reason=f"Guardrail error: {exc}",
            )
        return GuardrailAction(
            action="allow",
            guardrail_name=guardrail.manifest.name,
            reason=f"Guardrail error skipped: {exc}",
        )
