from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import httpx

_TRACE_ID: ContextVar[str | None] = ContextVar("meridian_trace_id", default=None)
_SPAN_ID: ContextVar[str | None] = ContextVar("meridian_span_id", default=None)


@contextmanager
def trace_span(trace_id: str | None = None) -> Iterator[tuple[str, str]]:
    """Context manager linking nested LLM/tool calls into a single Meridian trace."""
    tid = trace_id or _TRACE_ID.get() or str(uuid.uuid4())
    sid = str(uuid.uuid4())
    tok_t = _TRACE_ID.set(tid)
    tok_s = _SPAN_ID.set(sid)
    try:
        yield tid, sid
    finally:
        _TRACE_ID.reset(tok_t)
        _SPAN_ID.reset(tok_s)


class AsyncMeridianClient:
    """Typed async Python client for Meridian Gateway & Control Plane APIs."""

    def __init__(
        self,
        *,
        api_key: str,
        gateway_url: str = "http://localhost:8000",
        control_plane_url: str = "http://localhost:8001",
        admin_token: str = "",
        timeout: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = api_key
        self.gateway_url = gateway_url.rstrip("/")
        self.control_plane_url = control_plane_url.rstrip("/")
        self.admin_token = admin_token
        self._client = client or httpx.AsyncClient(timeout=timeout)
        self._owns_client = client is None

    async def __aenter__(self) -> AsyncMeridianClient:
        return self

    async def __aexit__(self, *_args: object) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _gateway_headers(
        self,
        *,
        route: str | None = None,
        prompt: str | None = None,
        user: str | None = None,
        cache: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, str]:
        hdrs = {"Authorization": f"Bearer {self.api_key}"}
        if route:
            hdrs["X-Meridian-Route"] = route
        if prompt:
            hdrs["X-Meridian-Prompt"] = prompt
        if user:
            hdrs["X-Meridian-User"] = user
        if cache:
            hdrs["X-Meridian-Cache"] = cache
        if idempotency_key:
            hdrs["Idempotency-Key"] = idempotency_key
        if tid := _TRACE_ID.get():
            hdrs["X-Meridian-Trace-Id"] = tid
        if sid := _SPAN_ID.get():
            hdrs["X-Meridian-Parent-Span"] = sid
        return hdrs

    async def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.7,
        max_tokens: int | None = None,
        route: str | None = None,
        prompt: str | None = None,
        prompt_variables: dict[str, Any] | None = None,
        user: str | None = None,
        cache: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if prompt_variables:
            payload["prompt_variables"] = prompt_variables
        resp = await self._client.post(
            f"{self.gateway_url}/v1/chat/completions",
            headers=self._gateway_headers(
                route=route,
                prompt=prompt,
                user=user,
                cache=cache,
                idempotency_key=idempotency_key,
            ),
            json=payload,
        )
        resp.raise_for_status()
        return dict(resp.json())

    async def embed(self, *, model: str, input_text: str | list[str]) -> dict[str, Any]:
        resp = await self._client.post(
            f"{self.gateway_url}/v1/embeddings",
            headers=self._gateway_headers(),
            json={"model": model, "input": input_text},
        )
        resp.raise_for_status()
        return dict(resp.json())

    async def run_eval_gate(
        self,
        *,
        project_id: str,
        dataset_id: str,
        target: dict[str, Any],
        evaluators: list[str],
        min_score: float = 0.8,
        baseline_run_id: str | None = None,
    ) -> dict[str, Any]:
        hdrs = {"X-Meridian-Admin-Token": self.admin_token}
        run_resp = await self._client.post(
            f"{self.control_plane_url}/eval/v1/runs",
            headers=hdrs,
            json={
                "project_id": project_id,
                "dataset_id": dataset_id,
                "target": target,
                "evaluators": evaluators,
            },
        )
        run_resp.raise_for_status()
        run_id = run_resp.json()["id"]
        gate_resp = await self._client.post(
            f"{self.control_plane_url}/eval/v1/gate",
            headers=hdrs,
            json={
                "run_id": run_id,
                "min_score": min_score,
                "baseline_run_id": baseline_run_id,
            },
        )
        gate_resp.raise_for_status()
        return dict(gate_resp.json())
