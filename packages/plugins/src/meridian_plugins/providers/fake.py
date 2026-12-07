from __future__ import annotations

from meridian_common.plugins import PluginManifest
from meridian_common.schemas import ChatRequest, Credentials
from meridian_plugins.providers.openai import OpenAIProvider


class FakeProvider(OpenAIProvider):
    """Provider adapter pointing at Meridian's deterministic fake LLM server."""

    manifest = PluginManifest(
        name="fake",
        version="0.1.0",
        kind="provider",
        compatible_with=">=0.1,<0.3",
        description="Deterministic fake provider for tests, chaos, and local demos",
    )
    default_base_url = "http://localhost:9100/v1"

    def _build_payload(self, req: ChatRequest, *, stream: bool) -> dict[str, object]:
        payload = super()._build_payload(req, stream=stream)
        payload.pop("stream_options", None)
        return payload

    def _headers(self, creds: Credentials) -> dict[str, str]:
        return {"Content-Type": "application/json", **creds.extra_headers}
