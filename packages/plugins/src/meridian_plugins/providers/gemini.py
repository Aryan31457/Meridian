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
    EmbeddingData,
    EmbedRequest,
    EmbedResponse,
    Usage,
)
from meridian_plugins.providers.base import BaseHTTPProvider


class GeminiProvider(BaseHTTPProvider):
    """Google Gemini API provider translating OpenAI chat & embeddings contracts."""

    manifest = PluginManifest(
        name="gemini",
        version="0.1.0",
        kind="provider",
        compatible_with=">=0.1,<0.3",
        description="Google Gemini Generative Language API provider",
    )
    default_base_url = "https://generativelanguage.googleapis.com/v1beta"

    def to_gemini_payload(self, req: ChatRequest) -> dict[str, Any]:
        contents: list[dict[str, Any]] = []
        system_parts: list[str] = []
        for msg in req.messages:
            if msg.role in ("system", "developer"):
                txt = msg.text_content()
                if txt:
                    system_parts.append(txt)
                continue
            role = "model" if msg.role == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": msg.text_content()}]})

        gen_cfg: dict[str, Any] = {}
        if req.temperature is not None:
            gen_cfg["temperature"] = req.temperature
        if req.top_p is not None:
            gen_cfg["topP"] = req.top_p
        if req.max_tokens is not None:
            gen_cfg["maxOutputTokens"] = req.max_tokens
        if req.response_format and req.response_format.get("type") == "json_object":
            gen_cfg["responseMimeType"] = "application/json"

        payload: dict[str, Any] = {"contents": contents}
        if gen_cfg:
            payload["generationConfig"] = gen_cfg
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        return payload

    def _parse_text(self, data: dict[str, Any]) -> str:
        candidates = data.get("candidates", [])
        if not candidates:
            return ""
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(str(p.get("text", "")) for p in parts)

    async def chat(self, req: ChatRequest, creds: Credentials) -> ChatResponse:
        client = self._get_client()
        base = (creds.base_url or self.default_base_url).rstrip("/")
        url = f"{base}/models/{req.model}:generateContent"
        params = {"key": creds.api_key} if creds.api_key else {}
        resp = await client.post(
            url,
            params=params,
            json=self.to_gemini_payload(req),
            headers={"Content-Type": "application/json", **creds.extra_headers},
        )
        resp.raise_for_status()
        data = resp.json()
        meta = data.get("usageMetadata", {})
        in_tok = int(meta.get("promptTokenCount", 0))
        out_tok = int(meta.get("candidatesTokenCount", 0))
        return ChatResponse(
            id=f"chatcmpl-{uuid.uuid4().hex[:20]}",
            model=req.model,
            choices=[
                Choice(
                    index=0,
                    message=ChatMessage(role="assistant", content=self._parse_text(data)),
                    finish_reason="stop",
                )
            ],
            usage=Usage(
                prompt_tokens=in_tok,
                completion_tokens=out_tok,
                total_tokens=in_tok + out_tok,
            ),
        )

    async def chat_stream(self, req: ChatRequest, creds: Credentials) -> AsyncIterator[Chunk]:
        client = self._get_client()
        base = (creds.base_url or self.default_base_url).rstrip("/")
        url = f"{base}/models/{req.model}:streamGenerateContent"
        params = {"alt": "sse"}
        if creds.api_key:
            params["key"] = creds.api_key
        stream_id = f"chatcmpl-{uuid.uuid4().hex[:20]}"
        first = True

        async with client.stream(
            "POST",
            url,
            params=params,
            json=self.to_gemini_payload(req),
            headers={"Content-Type": "application/json", **creds.extra_headers},
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if not raw or raw == "[DONE]":
                    continue
                data = json.loads(raw)
                text = self._parse_text(data)
                if first:
                    first = False
                    yield Chunk(
                        id=stream_id,
                        model=req.model,
                        choices=[
                            ChunkChoice(
                                index=0, delta=DeltaMessage(role="assistant"), finish_reason=None
                            )
                        ],
                    )
                if text:
                    yield Chunk(
                        id=stream_id,
                        model=req.model,
                        choices=[
                            ChunkChoice(
                                index=0, delta=DeltaMessage(content=text), finish_reason=None
                            )
                        ],
                    )
        yield Chunk(
            id=stream_id,
            model=req.model,
            choices=[ChunkChoice(index=0, delta=DeltaMessage(), finish_reason="stop")],
        )

    async def embed(self, req: EmbedRequest, creds: Credentials) -> EmbedResponse:
        client = self._get_client()
        base = (creds.base_url or self.default_base_url).rstrip("/")
        inputs = [req.input] if isinstance(req.input, str) else req.input
        params = {"key": creds.api_key} if creds.api_key else {}
        results: list[EmbeddingData] = []
        for idx, text in enumerate(inputs):
            resp = await client.post(
                f"{base}/models/{req.model}:embedContent",
                params=params,
                json={"content": {"parts": [{"text": text}]}},
            )
            resp.raise_for_status()
            vec = resp.json().get("embedding", {}).get("values", [])
            results.append(EmbeddingData(index=idx, embedding=[float(x) for x in vec]))
        return EmbedResponse(data=results, model=req.model, usage=Usage())
