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
_SECRET_FIELD_HINTS = ("key", "secret", "password", "token")


def _field(
    key: str,
    label: str,
    field_type: str = "string",
    *,
    default: Any = None,
    placeholder: str = "",
    description: str = "",
    required: bool = False,
    secret: bool = False,
    options: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": field_type,
        "default": default,
        "placeholder": placeholder,
        "description": description,
        "required": required,
        "secret": secret,
        "options": options or [],
    }


DEFAULT_PLUGIN_SCHEMAS: dict[tuple[str, str], dict[str, Any]] = {
    ("provider", "openai"): {
        "fields": [
            _field("base_url", "Base URL", "string", default="https://api.openai.com/v1"),
            _field("timeout_s", "Request Timeout (s)", "number", default=60),
        ]
    },
    ("provider", "anthropic"): {
        "fields": [
            _field("base_url", "Base URL", "string", default="https://api.anthropic.com"),
            _field("timeout_s", "Request Timeout (s)", "number", default=60),
        ]
    },
    ("provider", "gemini"): {
        "fields": [
            _field(
                "base_url",
                "Base URL",
                "string",
                default="https://generativelanguage.googleapis.com/v1beta",
            ),
            _field("timeout_s", "Request Timeout (s)", "number", default=60),
        ]
    },
    ("provider", "ollama"): {
        "fields": [
            _field("base_url", "Ollama / vLLM Endpoint", "string", default="http://localhost:11434/v1"),
            _field("timeout_s", "Request Timeout (s)", "number", default=120),
        ]
    },
    ("provider", "fake"): {
        "fields": [
            _field("base_url", "Fake Provider Endpoint", "string", default="http://localhost:9100/v1"),
        ]
    },
    ("guardrail", "pii_redactor"): {
        "fields": [
            _field("mode", "Action Mode", "select", default="redact", options=["redact", "mask", "block"]),
        ]
    },
    ("guardrail", "output_pii"): {
        "fields": [
            _field("mode", "Action Mode", "select", default="redact", options=["redact", "mask", "block"]),
        ]
    },
    ("guardrail", "secret_scanner"): {
        "fields": [
            _field("mode", "Action Mode", "select", default="block", options=["block", "redact"]),
        ]
    },
    ("guardrail", "prompt_injection"): {
        "fields": [
            _field("threshold", "Block Confidence Threshold", "number", default=0.65),
        ]
    },
    ("guardrail", "topic_blocklist"): {
        "fields": [
            _field(
                "blocked_terms",
                "Blocked Terms (comma-separated)",
                "string",
                default="",
                placeholder="competitor, internal-codename",
            ),
        ]
    },
    ("notifier", "webhook"): {
        "fields": [
            _field("allow_private_urls", "Allow Private / Loopback URLs", "boolean", default=False),
            _field("default_webhook_url", "Default Webhook URL", "string", default=""),
        ]
    },
    ("notifier", "slack"): {
        "fields": [
            _field("allow_private_urls", "Allow Private / Loopback URLs", "boolean", default=False),
            _field("default_webhook_url", "Default Slack Webhook URL", "string", default="", secret=True),
        ]
    },
    ("notifier", "email"): {
        "fields": [
            _field("smtp_host", "SMTP Host", "string", default="localhost"),
            _field("smtp_port", "SMTP Port", "number", default=587),
            _field("from_address", "From Email", "string", default="alerts@meridian.local"),
        ]
    },
    ("sink", "clickhouse"): {
        "fields": [
            _field("host", "ClickHouse Host", "string", default="localhost"),
            _field("port", "ClickHouse HTTP Port", "number", default=8123),
            _field("database", "Database", "string", default="meridian"),
        ]
    },
    ("sink", "otel"): {
        "fields": [
            _field("endpoint", "OTLP Collector Endpoint", "string", default="http://localhost:4318"),
            _field("service_name", "Service Name", "string", default="meridian"),
        ]
    },
}


def _mask_config_values(
    config: dict[str, Any], schema: dict[str, Any]
) -> dict[str, Any]:
    secret_keys = {
        f["key"] for f in schema.get("fields", []) if isinstance(f, dict) and f.get("secret")
    }
    masked: dict[str, Any] = {}
    for k, v in config.items():
        is_secret = k in secret_keys or any(h in k.lower() for h in _SECRET_FIELD_HINTS)
        if is_secret and isinstance(v, str) and v:
            masked[k] = "***" if len(v) <= 6 else f"{v[:2]}***{v[-2:]}"
        else:
            masked[k] = v
    return masked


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
        self._configs_by_key: dict[tuple[PluginKind, str], dict[str, Any]] = {}
        self._enabled: dict[tuple[PluginKind, str], bool] = {}

    def register(self, plugin: BasePlugin) -> None:
        manifest = plugin.manifest
        if not isinstance(manifest, PluginManifest):
            raise TypeError(f"Plugin {plugin!r} missing valid PluginManifest")
        if not is_version_compatible(manifest.compatible_with):
            raise ValueError(
                f"Plugin {manifest.name} ({manifest.compatible_with}) incompatible with API 0.1.0"
            )
        key = (manifest.kind, manifest.name)
        self._plugins[key] = plugin
        self._enabled.setdefault(key, True)
        self._configs_by_key.setdefault(key, {})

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
        from meridian_plugins.sinks.sinks import ClickHouseSink, OTelSink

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
            ClickHouseSink(),
            OTelSink(),
        ]
        for plugin in builtins:
            self.register(plugin)

    def get_schema(self, kind: PluginKind, name: str) -> dict[str, Any]:
        plugin = self._plugins.get((kind, name))
        if plugin is not None and plugin.manifest.config_schema:
            return dict(plugin.manifest.config_schema)
        return dict(DEFAULT_PLUGIN_SCHEMAS.get((kind, name), {"fields": []}))

    def is_enabled(self, kind: PluginKind, name: str) -> bool:
        return self._enabled.get((kind, name), True)

    def get_plugin_config(self, kind: PluginKind, name: str) -> dict[str, Any]:
        return dict(self._configs_by_key.get((kind, name), {}))

    async def configure_plugin(
        self,
        kind: PluginKind,
        name: str,
        *,
        enabled: bool | None = None,
        config: dict[str, Any] | None = None,
    ) -> BasePlugin:
        key = (kind, name)
        plugin = self._plugins.get(key)
        if plugin is None:
            raise KeyError(f"Unknown plugin: {kind}/{name}")
        if enabled is not None:
            self._enabled[key] = enabled
        if config is not None:
            existing = self._configs_by_key.get(key, {})
            schema = self.get_schema(kind, name)
            secret_keys = {
                f["key"]
                for f in schema.get("fields", [])
                if isinstance(f, dict) and f.get("secret")
            }
            merged = dict(existing)
            for k, v in config.items():
                is_secret = k in secret_keys or any(h in k.lower() for h in _SECRET_FIELD_HINTS)
                if is_secret and isinstance(v, str) and "***" in v and k in existing:
                    continue
                merged[k] = v
            self._configs_by_key[key] = merged
            self._configs[name] = merged
            await plugin.setup(merged)
        return plugin

    async def setup_all(self, configs: dict[str, dict[str, Any]] | None = None) -> None:
        self._configs = configs or {}
        for (kind, name), plugin in self._plugins.items():
            cfg = self._configs.get(name, self._configs_by_key.get((kind, name), {}))
            self._configs_by_key[(kind, name)] = dict(cfg)
            await plugin.setup(cfg)

    async def teardown_all(self) -> None:
        for plugin in self._plugins.values():
            await plugin.teardown()

    async def health_report(self) -> list[dict[str, Any]]:
        report: list[dict[str, Any]] = []
        for (kind, name), plugin in sorted(self._plugins.items()):
            enabled = self._enabled.get((kind, name), True)
            healthy = False
            if enabled:
                try:
                    async with asyncio.timeout(2.0):
                        healthy = await plugin.health_check()
                except Exception:
                    healthy = False
            schema = self.get_schema(kind, name)
            raw_cfg = self._configs_by_key.get((kind, name), {})
            report.append(
                {
                    "name": name,
                    "kind": kind,
                    "version": plugin.manifest.version,
                    "compatible_with": plugin.manifest.compatible_with,
                    "description": plugin.manifest.description,
                    "enabled": enabled,
                    "healthy": healthy,
                    "config_schema": schema,
                    "config": _mask_config_values(raw_cfg, schema),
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
            for (kind, name), p in self._plugins.items()
            if kind == "guardrail"
            and self.is_enabled("guardrail", name)
            and getattr(p, "stage", None) == stage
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
