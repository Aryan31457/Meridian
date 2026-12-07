from __future__ import annotations

from meridian_common.plugins import PluginManifest
from meridian_common.schemas import ChatRequest, Credentials
from meridian_plugins.providers.openai import OpenAIProvider


class OllamaProvider(OpenAIProvider):
    """Local Ollama / vLLM provider using the OpenAI-compatible /v1 API."""

    manifest = PluginManifest(
        name="ollama",
        version="0.1.0",
        kind="provider",
        compatible_with=">=0.1,<0.3",
        description="Local Ollama / vLLM OpenAI-compatible provider",
    )
    default_base_url = "http://localhost:11434/v1"

    def _build_payload(self, req: ChatRequest, *, stream: bool) -> dict[str, object]:
        payload = super()._build_payload(req, stream=stream)
        payload.pop("stream_options", None)
        return payload

    def _headers(self, creds: Credentials) -> dict[str, str]:
        return {"Content-Type": "application/json", **creds.extra_headers}
