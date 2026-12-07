from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from meridian_common.plugins import PluginManifest
from meridian_common.schemas import (
    ChatMessage,
    ChatRequest,
    ChatResponse,
    Choice,
    Chunk,
    ChunkChoice,
    Credentials,
    DeltaMessage,
    EmbedRequest,
    EmbedResponse,
    Usage,
)
from meridian_plugins.providers.base import BaseHTTPProvider


class OpenAIProvider(BaseHTTPProvider):
    manifest = PluginManifest(
        name="openai",
        version="0.1.0",
        kind="provider",
        compatible_with=">=0.1,<0.3",
        description="OpenAI Chat Completions and Embeddings provider",
    )
    default_base_url = "https://api.openai.com/v1"

    def _build_payload(self, req: ChatRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": req.model,
            "messages": [m.model_dump(exclude_none=True) for m in req.messages],
            "stream": stream,
        }
        if req.temperature is not None:
            payload["temperature"] = req.temperature
        if req.top_p is not None:
            payload["top_p"] = req.top_p
        if req.max_tokens is not None:
            payload["max_tokens"] = req.max_tokens
        if req.stop is not None:
            payload["stop"] = req.stop
        if req.tools is not None:
            payload["tools"] = [t.model_dump(exclude_none=True) for t in req.tools]
        if req.tool_choice is not None:
            payload["tool_choice"] = req.tool_choice
        if req.response_format is not None:
            payload["response_format"] = req.response_format
        if req.user is not None:
            payload["user"] = req.user
        if req.seed is not None:
            payload["seed"] = req.seed
        if stream:
            payload["stream_options"] = {"include_usage": True}
        return payload

    def _headers(self, creds: Credentials) -> dict[str, str]:
        headers = {"Content-Type": "application/json", **creds.extra_headers}
        if creds.api_key:
            headers["Authorization"] = f"Bearer {creds.api_key}"
        return headers

    async def chat(self, req: ChatRequest, creds: Credentials) -> ChatResponse:
        client = self._get_client()
        base = (creds.base_url or self.default_base_url).rstrip("/")
        resp = await client.post(
            f"{base}/chat/completions",
            json=self._build_payload(req, stream=False),
            headers=self._headers(creds),
        )
        resp.raise_for_status()
        data = resp.json()
        choices = [
            Choice(
                index=c.get("index", 0),
                message=ChatMessage.model_validate(c["message"]),
                finish_reason=c.get("finish_reason"),
            )
            for c in data.get("choices", [])
        ]
        usage = Usage.model_validate(data["usage"]) if data.get("usage") else Usage()
        return ChatResponse(
            id=data.get("id", f"chatcmpl-{uuid.uuid4().hex[:20]}"),
            created=data.get("created", 0),
            model=data.get("model", req.model),
            choices=choices,
            usage=usage,
        )

    async def chat_stream(self, req: ChatRequest, creds: Credentials) -> AsyncIterator[Chunk]:
        client = self._get_client()
        base = (creds.base_url or self.default_base_url).rstrip("/")
        async with client.stream(
            "POST",
            f"{base}/chat/completions",
            json=self._build_payload(req, stream=True),
            headers=self._headers(creds),
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw == "[DONE]":
                    break
                payload = json.loads(raw)
                choices = [
                    ChunkChoice(
                        index=c.get("index", 0),
                        delta=DeltaMessage.model_validate(c.get("delta", {})),
                        finish_reason=c.get("finish_reason"),
                    )
                    for c in payload.get("choices", [])
                ]
                usage = Usage.model_validate(payload["usage"]) if payload.get("usage") else None
                yield Chunk(
                    id=payload.get("id", f"chatcmpl-{uuid.uuid4().hex[:20]}"),
                    created=payload.get("created", 0),
                    model=payload.get("model", req.model),
                    choices=choices,
                    usage=usage,
                )

    async def embed(self, req: EmbedRequest, creds: Credentials) -> EmbedResponse:
        client = self._get_client()
        base = (creds.base_url or self.default_base_url).rstrip("/")
        body: dict[str, Any] = {
            "model": req.model,
            "input": req.input,
            "encoding_format": req.encoding_format,
        }
        if req.dimensions is not None:
            body["dimensions"] = req.dimensions
        resp = await client.post(
            f"{base}/embeddings",
            json=body,
            headers=self._headers(creds),
        )
        resp.raise_for_status()
        return EmbedResponse.model_validate(resp.json())
