from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from meridian_common.errors import ErrorClass
from meridian_common.schemas import (
    ChatRequest,
    ChatResponse,
    Chunk,
    Credentials,
    EmbedRequest,
    EmbedResponse,
)

PluginKind = Literal[
    "provider",
    "guardrail",
    "evaluator",
    "router",
    "sink",
    "notifier",
    "cache",
]


class PluginManifest(BaseModel):
    """Declarative metadata required for every Meridian plugin."""

    name: str
    version: str = "0.1.0"
    kind: PluginKind
    compatible_with: str = ">=0.1,<0.3"
    description: str = ""
    required_permissions: list[str] = Field(default_factory=list)
    config_schema: dict[str, Any] = Field(default_factory=dict)


class GuardrailAction(BaseModel):
    action: Literal["allow", "redact", "mask", "block"] = "allow"
    guardrail_name: str
    reason: str = ""
    findings: list[str] = Field(default_factory=list)
    modified_text: str | None = None
    confidence: float = 1.0


@dataclass
class GuardrailContext:
    project_id: str
    request_id: str
    stage: Literal["pre_request", "post_response"]
    request: ChatRequest | None = None
    response: ChatResponse | None = None
    policy_config: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


class EvalItem(BaseModel):
    id: str
    input: dict[str, Any]
    expected: Any = None
    rubric: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class Score(BaseModel):
    evaluator: str
    score: float = Field(ge=0.0, le=1.0)
    passed: bool = True
    reason: str = ""
    detail: dict[str, Any] = Field(default_factory=dict)
    cost_usd: float = 0.0


@dataclass
class TargetCandidate:
    provider: str
    model: str
    weight: float = 1.0
    priority: int = 0
    context_length: int = 128000
    supports_tools: bool = True
    supports_vision: bool = False
    supports_json_mode: bool = True
    max_concurrency: int = 100
    input_cost_per_1m: float = 0.0
    output_cost_per_1m: float = 0.0

    def supports(self, req: ChatRequest) -> bool:
        if req.tools and not self.supports_tools:
            return False
        if req.response_format and not self.supports_json_mode:
            return False
        # Check for image blocks if vision required
        for msg in req.messages:
            if isinstance(msg.content, list):
                for part in msg.content:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        if not self.supports_vision:
                            return False
        return True


@dataclass
class ProviderHealthSnapshot:
    provider: str
    model: str
    ewma_latency_ms: float = 100.0
    p95_latency_ms: float = 150.0
    error_rate: float = 0.0
    sample_count: int = 0


@runtime_checkable
class BasePlugin(Protocol):
    manifest: PluginManifest

    async def setup(self, config: dict[str, Any]) -> None: ...
    async def health_check(self) -> bool: ...
    async def teardown(self) -> None: ...


@runtime_checkable
class Provider(BasePlugin, Protocol):
    async def chat(self, req: ChatRequest, creds: Credentials) -> ChatResponse: ...
    def chat_stream(self, req: ChatRequest, creds: Credentials) -> AsyncIterator[Chunk]: ...
    async def embed(self, req: EmbedRequest, creds: Credentials) -> EmbedResponse: ...
    def count_tokens(self, req: ChatRequest) -> int: ...
    def classify_error(self, exc: Exception) -> ErrorClass: ...


@runtime_checkable
class Guardrail(BasePlugin, Protocol):
    stage: Literal["pre_request", "post_response"]
    timeout_ms: int

    async def check(self, ctx: GuardrailContext) -> GuardrailAction: ...


@runtime_checkable
class Evaluator(BasePlugin, Protocol):
    async def score(self, item: EvalItem, output: str) -> Score: ...


@runtime_checkable
class RouterStrategy(BasePlugin, Protocol):
    def order(
        self,
        targets: list[TargetCandidate],
        health: dict[tuple[str, str], ProviderHealthSnapshot],
    ) -> list[TargetCandidate]: ...


@runtime_checkable
class EventSink(BasePlugin, Protocol):
    async def write_batch(self, topic: str, events: list[dict[str, Any]]) -> None: ...


@runtime_checkable
class Notifier(BasePlugin, Protocol):
    async def notify(self, alert: dict[str, Any]) -> bool: ...


@runtime_checkable
class CacheBackend(BasePlugin, Protocol):
    async def get_exact(self, key: str) -> dict[str, Any] | None: ...
    async def set_exact(self, key: str, value: dict[str, Any], ttl_seconds: int) -> None: ...
