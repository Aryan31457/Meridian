from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from meridian_common.errors import MeridianError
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
    ToolCall,
    ToolCallFunction,
    Usage,
)
from meridian_plugins.providers.base import BaseHTTPProvider


class AnthropicProvider(BaseHTTPProvider):
    """Anthropic Messages API provider with bidirectional OpenAI message & tool translation."""

    manifest = PluginManifest(
        name="anthropic",
        version="0.1.0",
        kind="provider",
        compatible_with=">=0.1,<0.3",
        description="Anthropic Claude Messages API provider",
    )
    default_base_url = "https://api.anthropic.com"

    def _headers(self, creds: Credentials) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
            **creds.extra_headers,
        }
        if creds.api_key:
            headers["x-api-key"] = creds.api_key
        return headers

    def to_anthropic_payload(self, req: ChatRequest, *, stream: bool) -> dict[str, Any]:
        system_parts: list[str] = []
        messages: list[dict[str, Any]] = []

        for msg in req.messages:
            if msg.role in ("system", "developer"):
                txt = msg.text_content()
                if txt:
                    system_parts.append(txt)
                continue
            if msg.role == "tool":
                messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": msg.tool_call_id or "",
                                "content": msg.text_content(),
                            }
                        ],
                    }
                )
                continue
            if msg.role == "assistant" and msg.tool_calls:
                blocks: list[dict[str, Any]] = []
                txt = msg.text_content()
                if txt:
                    blocks.append({"type": "text", "text": txt})
                for tc in msg.tool_calls:
                    try:
                        parsed_input = json.loads(tc.function.arguments or "{}")
                    except json.JSONDecodeError:
                        parsed_input = {"raw": tc.function.arguments}
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": tc.id,
                            "name": tc.function.name,
                            "input": parsed_input,
                        }
                    )
                messages.append({"role": "assistant", "content": blocks})
                continue

            messages.append({"role": msg.role, "content": msg.text_content()})

        payload: dict[str, Any] = {
            "model": req.model,
            "messages": messages,
            "max_tokens": req.max_tokens or 1024,
            "stream": stream,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        if req.temperature is not None:
            payload["temperature"] = req.temperature
        if req.top_p is not None:
            payload["top_p"] = req.top_p
        if req.stop is not None:
            payload["stop_sequences"] = [req.stop] if isinstance(req.stop, str) else req.stop
        if req.tools:
            payload["tools"] = [
                {
                    "name": t.function.name,
                    "description": t.function.description or "",
                    "input_schema": t.function.parameters or {"type": "object", "properties": {}},
                }
                for t in req.tools
            ]
        return payload

    def from_anthropic_response(self, data: dict[str, Any], req_model: str) -> ChatResponse:
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []

        for block in data.get("content", []):
            btype = block.get("type")
            if btype == "text":
                text_parts.append(block.get("text", ""))
            elif btype == "tool_use":
                tool_calls.append(
                    ToolCall(
                        id=block.get("id", f"call_{uuid.uuid4().hex[:12]}"),
                        function=ToolCallFunction(
                            name=block.get("name", ""),
                            arguments=json.dumps(block.get("input", {})),
                        ),
                    )
                )

        stop_reason = data.get("stop_reason")
        finish_reason = "tool_calls" if stop_reason == "tool_use" else "stop"
        usage_raw = data.get("usage", {})
        in_tok = int(usage_raw.get("input_tokens", 0))
        out_tok = int(usage_raw.get("output_tokens", 0))

        return ChatResponse(
            id=data.get("id", f"chatcmpl-{uuid.uuid4().hex[:20]}"),
            model=data.get("model", req_model),
            choices=[
                Choice(
                    index=0,
                    message=ChatMessage(
                        role="assistant",
                        content="\n".join(text_parts) if text_parts else None,
                        tool_calls=tool_calls or None,
                    ),
                    finish_reason=finish_reason,
                )
            ],
            usage=Usage(
                prompt_tokens=in_tok,
                completion_tokens=out_tok,
                total_tokens=in_tok + out_tok,
            ),
        )

    async def chat(self, req: ChatRequest, creds: Credentials) -> ChatResponse:
        client = self._get_client()
        base = (creds.base_url or self.default_base_url).rstrip("/")
        resp = await client.post(
            f"{base}/v1/messages",
            json=self.to_anthropic_payload(req, stream=False),
            headers=self._headers(creds),
        )
        resp.raise_for_status()
        return self.from_anthropic_response(resp.json(), req.model)

    async def chat_stream(self, req: ChatRequest, creds: Credentials) -> AsyncIterator[Chunk]:
        client = self._get_client()
        base = (creds.base_url or self.default_base_url).rstrip("/")
        stream_id = f"chatcmpl-{uuid.uuid4().hex[:20]}"
        input_tokens = 0
        output_tokens = 0

        async with client.stream(
            "POST",
            f"{base}/v1/messages",
            json=self.to_anthropic_payload(req, stream=True),
            headers=self._headers(creds),
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if not raw:
                    continue
                event = json.loads(raw)
                etype = event.get("type")
                if etype == "message_start":
                    usage = event.get("message", {}).get("usage", {})
                    input_tokens = int(usage.get("input_tokens", 0))
                    yield Chunk(
                        id=stream_id,
                        model=req.model,
                        choices=[
                            ChunkChoice(
                                index=0, delta=DeltaMessage(role="assistant"), finish_reason=None
                            )
                        ],
                    )
                elif etype == "content_block_delta":
                    delta = event.get("delta", {})
                    if delta.get("type") == "text_delta":
                        yield Chunk(
                            id=stream_id,
                            model=req.model,
                            choices=[
                                ChunkChoice(
                                    index=0,
                                    delta=DeltaMessage(content=delta.get("text", "")),
                                    finish_reason=None,
                                )
                            ],
                        )
                elif etype == "message_delta":
                    usage = event.get("usage", {})
                    output_tokens = int(usage.get("output_tokens", output_tokens))
                    yield Chunk(
                        id=stream_id,
                        model=req.model,
                        choices=[
                            ChunkChoice(index=0, delta=DeltaMessage(), finish_reason="stop")
                        ],
                        usage=Usage(
                            prompt_tokens=input_tokens,
                            completion_tokens=output_tokens,
                            total_tokens=input_tokens + output_tokens,
                        ),
                    )

    async def embed(self, req: EmbedRequest, creds: Credentials) -> EmbedResponse:
        raise MeridianError(
            "invalid_request",
            "Anthropic does not natively provide an embeddings endpoint",
            status_code=400,
        )
