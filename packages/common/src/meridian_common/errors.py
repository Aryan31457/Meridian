from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MeridianErrorDetail(BaseModel):
    """OpenAI-compatible error detail enriched with stable Meridian error codes."""

    message: str
    type: str
    param: str | None = None
    code: str
    request_id: str | None = None


class MeridianErrorEnvelope(BaseModel):
    """Top-level error response envelope."""

    error: MeridianErrorDetail


ErrorCode = Literal[
    "auth_invalid_key",
    "auth_forbidden_model",
    "rate_limited_rpm",
    "rate_limited_tpm",
    "budget_exceeded",
    "provider_unavailable",
    "all_providers_failed",
    "guardrail_blocked",
    "request_too_large",
    "upstream_timeout",
    "invalid_request",
    "internal_error",
]


ERROR_STATUS_MAP: dict[str, tuple[int, str]] = {
    "auth_invalid_key": (401, "authentication_error"),
    "auth_forbidden_model": (403, "permission_error"),
    "rate_limited_rpm": (429, "rate_limit_error"),
    "rate_limited_tpm": (429, "rate_limit_error"),
    "budget_exceeded": (429, "rate_limit_error"),
    "provider_unavailable": (503, "server_error"),
    "all_providers_failed": (502, "server_error"),
    "guardrail_blocked": (400, "policy_error"),
    "request_too_large": (413, "invalid_request_error"),
    "upstream_timeout": (504, "timeout_error"),
    "invalid_request": (400, "invalid_request_error"),
    "internal_error": (500, "server_error"),
}


class MeridianError(Exception):
    """Typed domain exception mapped directly to OpenAI-compatible HTTP errors."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        status_code: int | None = None,
        error_type: str | None = None,
        param: str | None = None,
        request_id: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        default_status, default_type = ERROR_STATUS_MAP.get(code, (500, "server_error"))
        self.code = code
        self.message = message
        self.status_code = status_code if status_code is not None else default_status
        self.error_type = error_type if error_type is not None else default_type
        self.param = param
        self.request_id = request_id
        self.headers = headers or {}

    def to_envelope(self, request_id: str | None = None) -> MeridianErrorEnvelope:
        return MeridianErrorEnvelope(
            error=MeridianErrorDetail(
                message=self.message,
                type=self.error_type,
                param=self.param,
                code=f"meridian_{self.code}",
                request_id=request_id or self.request_id,
            )
        )


class ErrorClass(BaseModel):
    """Normalized provider failure classification used by router and circuit breaker."""

    retryable: bool = False
    rate_limited: bool = False
    fatal: bool = False
    status_code: int = 500
    retry_after: float | None = Field(default=None, ge=0.0)
    reason: str = "unknown"
