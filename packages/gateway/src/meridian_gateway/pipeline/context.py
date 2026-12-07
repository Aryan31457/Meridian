from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from meridian_common.plugins import TargetCandidate
from meridian_common.schemas import ChatRequest, ChatResponse, EmbedRequest, EmbedResponse
from meridian_gateway.auth.verifier import KeyRecord


@dataclass
class RequestContext:
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    trace_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    span_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    parent_span_id: str | None = None

    auth_header: str | None = None
    route_override: str | None = None
    prompt_header: str | None = None
    end_user: str = ""
    cache_directive: str = ""
    idempotency_key: str | None = None

    key_record: KeyRecord | None = None
    chat_request: ChatRequest | None = None
    embed_request: EmbedRequest | None = None
    response: ChatResponse | EmbedResponse | None = None
    stream_response: Any = None

    strategy_name: str = "priority"
    targets: list[TargetCandidate] = field(default_factory=list)
    retry_config: dict[str, Any] = field(default_factory=dict)

    selected_provider: str = ""
    selected_model: str = ""
    alias: str = ""
    prompt_name: str = ""
    prompt_version: int = 0

    cache_status: str = "miss"
    tokens_in: int = 0
    tokens_out: int = 0
    estimated_tokens: int = 0
    reserved_micro_usd: int = 0
    cost_usd: Decimal = Decimal("0")
    ttft_ms: int = 0
    retries: int = 0
    fallback_used: bool = False
    status_code: int = 200
    error_code: str = ""
    guardrail_actions: list[str] = field(default_factory=list)
    guardrail_modified: bool = False
    stage_timings_ms: dict[str, float] = field(default_factory=dict)
    settled: bool = False

    start_monotonic: float = field(default_factory=time.perf_counter)

    def elapsed_ms(self) -> int:
        return int((time.perf_counter() - self.start_monotonic) * 1000)

    def record_stage_timing(self, name: str, started: float) -> None:
        self.stage_timings_ms[name] = round((time.perf_counter() - started) * 1000.0, 3)
