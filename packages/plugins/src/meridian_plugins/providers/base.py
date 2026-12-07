from __future__ import annotations

from typing import Any

import httpx
from meridian_common.errors import ErrorClass
from meridian_common.schemas import ChatRequest
from meridian_common.tokens import count_messages_tokens


class BaseHTTPProvider:
    """Shared async HTTP pool, error classification, and token-counting helpers for providers."""

    default_base_url: str = ""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client
        self._owns_client = client is None
        self._config: dict[str, Any] = {}

    async def setup(self, config: dict[str, Any]) -> None:
        self._config = config
        if self._client is None:
            limits = httpx.Limits(max_connections=200, max_keepalive_connections=50)
            timeout = httpx.Timeout(connect=5.0, read=60.0, write=10.0, pool=5.0)
            self._client = httpx.AsyncClient(limits=limits, timeout=timeout)
            self._owns_client = True

    async def health_check(self) -> bool:
        return self._client is not None and not self._client.is_closed

    async def teardown(self) -> None:
        if self._owns_client and self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            limits = httpx.Limits(max_connections=200, max_keepalive_connections=50)
            timeout = httpx.Timeout(connect=5.0, read=60.0, write=10.0, pool=5.0)
            self._client = httpx.AsyncClient(limits=limits, timeout=timeout)
            self._owns_client = True
        return self._client

    def count_tokens(self, req: ChatRequest) -> int:
        return count_messages_tokens(req.messages, model=req.model)

    def classify_error(self, exc: Exception) -> ErrorClass:
        if isinstance(exc, httpx.TimeoutException):
            return ErrorClass(retryable=True, status_code=504, reason="upstream_timeout")
        if isinstance(exc, httpx.TransportError):
            return ErrorClass(retryable=True, status_code=503, reason="transport_error")
        if isinstance(exc, httpx.HTTPStatusError):
            status = exc.response.status_code
            retry_after_hdr = exc.response.headers.get("retry-after")
            retry_after: float | None = None
            if retry_after_hdr:
                try:
                    retry_after = float(retry_after_hdr)
                except ValueError:
                    retry_after = None
            if status == 429:
                return ErrorClass(
                    retryable=True,
                    rate_limited=True,
                    status_code=429,
                    retry_after=retry_after,
                    reason="rate_limited",
                )
            if status >= 500 or status == 408:
                return ErrorClass(
                    retryable=True,
                    status_code=status,
                    retry_after=retry_after,
                    reason=f"upstream_{status}",
                )
            return ErrorClass(
                retryable=False,
                fatal=True,
                status_code=status,
                reason=f"client_error_{status}",
            )
        return ErrorClass(retryable=False, fatal=True, status_code=500, reason=str(exc))
