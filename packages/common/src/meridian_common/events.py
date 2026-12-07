from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class RequestEvent(BaseModel):
    schema_version: str = "1.0"
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))
    request_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    trace_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    span_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    parent_span_id: str | None = None
    org_id: str
    project_id: str
    key_id: str
    end_user: str = ""
    alias: str = ""
    provider: str = ""
    model: str = ""
    prompt_name: str = ""
    prompt_version: int = 0
    status_code: int = 200
    error_code: str = ""
    stream: bool = False
    cache_status: str = "miss"
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: Decimal = Decimal("0")
    latency_ms: int = 0
    ttft_ms: int = 0
    retries: int = 0
    fallback_used: bool = False
    guardrail_actions: list[str] = Field(default_factory=list)
    request_body: str = ""
    response_body: str = ""
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)


class SpanEvent(BaseModel):
    schema_version: str = "1.0"
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))
    trace_id: str
    span_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    parent_id: str | None = None
    project_id: str
    kind: str = "llm"  # llm | tool | mcp | guardrail | cache
    name: str = ""
    tool: str = ""
    duration_ms: int = 0
    cost_usd: Decimal = Decimal("0")
    attributes: dict[str, Any] = Field(default_factory=dict)


class GuardrailEvent(BaseModel):
    schema_version: str = "1.0"
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))
    request_id: str
    project_id: str
    stage: str
    guardrail_name: str
    action: str
    reason: str = ""
    findings: list[str] = Field(default_factory=list)


class AlertEvent(BaseModel):
    schema_version: str = "1.0"
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))
    rule_id: str
    project_id: str
    org_id: str
    severity: str = "warning"
    title: str
    message: str
    metadata: dict[str, Any] = Field(default_factory=dict)
