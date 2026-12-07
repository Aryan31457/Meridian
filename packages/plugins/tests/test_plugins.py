from __future__ import annotations

import asyncio
from typing import Any, Literal

import httpx
import pytest
import respx
from meridian_common.plugins import GuardrailAction, GuardrailContext, PluginManifest
from meridian_common.schemas import (
    ChatMessage,
    ChatRequest,
    Credentials,
    ToolCall,
    ToolCallFunction,
)
from meridian_fake_provider import create_fake_provider_app
from meridian_plugins import PluginRegistry, is_version_compatible, run_guardrail_isolated
from meridian_plugins.contracts import (
    assert_evaluator_contract,
    assert_guardrail_contract,
    assert_provider_contract,
    assert_router_strategy_contract,
)
from meridian_plugins.notifiers.notifiers import validate_public_url
from meridian_plugins.providers.anthropic import AnthropicProvider
from meridian_plugins.providers.fake import FakeProvider
from meridian_plugins.providers.gemini import GeminiProvider
from meridian_plugins.providers.ollama import OllamaProvider
from meridian_plugins.providers.openai import OpenAIProvider


class _SlowGuardrail:
    manifest = PluginManifest(name="slow", version="0.1.0", kind="guardrail")
    stage: Literal["pre_request", "post_response"] = "pre_request"
    timeout_ms: int = 20

    async def setup(self, config: dict[str, Any]) -> None:
        return None

    async def health_check(self) -> bool:
        return True

    async def teardown(self) -> None:
        return None

    async def check(self, ctx: GuardrailContext) -> GuardrailAction:
        await asyncio.sleep(0.2)
        return GuardrailAction(action="allow", guardrail_name="slow")


async def test_entry_point_discovery_and_health_report() -> None:
    reg = PluginRegistry()
    loaded = reg.discover_entry_points()
    assert "openai" in loaded
    assert "anthropic" in loaded
    assert "gemini" in loaded
    assert "pii_redactor" in loaded
    await reg.setup_all()
    report = await reg.health_report()
    assert len(report) >= 15
    assert all(row["healthy"] for row in report)
    await reg.teardown_all()


async def test_version_compatibility() -> None:
    assert is_version_compatible(">=0.1,<0.3")
    assert not is_version_compatible(">=2.0")


async def test_fake_provider_contract() -> None:
    fake_app = create_fake_provider_app()
    transport = httpx.ASGITransport(app=fake_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake.local") as client:
        provider = FakeProvider(client=client)
        await assert_provider_contract(
            provider,
            Credentials(provider="fake", base_url="http://fake.local/v1"),
            "fake-fast",
        )


@respx.mock
async def test_openai_anthropic_gemini_ollama_contracts() -> None:
    # OpenAI
    respx.post("https://api.openai.com/v1/chat/completions").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "id": "chatcmpl-1",
                    "model": "gpt-4o-mini",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "hi"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
                },
            ),
            httpx.Response(
                200,
                content=(
                    b'data: {"id":"c1","model":"gpt-4o-mini","choices":[{"index":0,'
                    b'"delta":{"content":"hi"},"finish_reason":"stop"}]}\n\n'
                    b"data: [DONE]\n\n"
                ),
            ),
        ]
    )
    await assert_provider_contract(
        OpenAIProvider(), Credentials(provider="openai", api_key="sk-test"), "gpt-4o-mini"
    )

    # Anthropic
    respx.post("https://api.anthropic.com/v1/messages").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "id": "msg_1",
                    "model": "claude-3-5-sonnet-20241022",
                    "content": [{"type": "text", "text": "hello"}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 4, "output_tokens": 2},
                },
            ),
            httpx.Response(
                200,
                content=(
                    b'data: {"type":"message_start","message":{"usage":{"input_tokens":4}}}\n\n'
                    b'data: {"type":"content_block_delta","delta":'
                    b'{"type":"text_delta","text":"hi"}}\n\n'
                    b'data: {"type":"message_delta","usage":{"output_tokens":1}}\n\n'
                ),
            ),
        ]
    )
    await assert_provider_contract(
        AnthropicProvider(),
        Credentials(provider="anthropic", api_key="sk-ant-test"),
        "claude-3-5-sonnet-20241022",
    )

    # Gemini
    respx.post(
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent"
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "gemini ok"}]}}],
                "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2},
            },
        )
    )
    respx.post(
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:streamGenerateContent"
    ).mock(
        return_value=httpx.Response(
            200,
            content=b'data: {"candidates":[{"content":{"parts":[{"text":"hi"}]}}]}\n\n',
        )
    )
    await assert_provider_contract(
        GeminiProvider(),
        Credentials(provider="gemini", api_key="gem-test"),
        "gemini-2.0-flash",
    )

    # Ollama
    respx.post("http://localhost:11434/v1/chat/completions").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "id": "ol-1",
                    "model": "llama3.2",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "local ok"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
                },
            ),
            httpx.Response(
                200,
                content=(
                    b'data: {"id":"ol-2","model":"llama3.2","choices":[{"index":0,'
                    b'"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n'
                    b"data: [DONE]\n\n"
                ),
            ),
        ]
    )
    await assert_provider_contract(OllamaProvider(), Credentials(provider="ollama"), "llama3.2")


async def test_anthropic_tool_call_translation() -> None:
    provider = AnthropicProvider()
    req = ChatRequest(
        model="claude-3-5-sonnet-20241022",
        messages=[
            ChatMessage(role="system", content="Be concise"),
            ChatMessage(role="user", content="Weather in NYC?"),
            ChatMessage(
                role="assistant",
                content=None,
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        function=ToolCallFunction(name="get_weather", arguments='{"city":"NYC"}'),
                    )
                ],
            ),
            ChatMessage(role="tool", tool_call_id="call_1", content='{"temp":72}'),
        ],
    )
    payload = provider.to_anthropic_payload(req, stream=False)
    assert payload["system"] == "Be concise"
    assert payload["messages"][1]["content"][0]["type"] == "tool_use"
    assert payload["messages"][2]["content"][0]["type"] == "tool_result"


async def test_guardrail_evaluator_and_router_contracts() -> None:
    reg = PluginRegistry()
    reg.register_builtins()
    guardrail_names = (
        "pii_redactor",
        "secret_scanner",
        "prompt_injection",
        "topic_blocklist",
        "output_pii",
    )
    for name in guardrail_names:
        g = reg.get_guardrail(name)
        assert g is not None
        await assert_guardrail_contract(g)

    for name in ("exact_match", "regex", "json_schema", "similarity", "llm_judge"):
        await assert_evaluator_contract(reg.get_evaluator(name))

    for name in ("priority", "cost", "latency", "weighted"):
        await assert_router_strategy_contract(reg.get_router_strategy(name))


async def test_guardrail_timeout_isolation() -> None:
    slow = _SlowGuardrail()
    ctx = GuardrailContext(
        project_id="p1",
        request_id="r1",
        stage="pre_request",
        request=ChatRequest(model="fake-fast", messages=[ChatMessage(role="user", content="hi")]),
    )
    skip_res = await run_guardrail_isolated(slow, ctx, failure_mode="skip")
    assert skip_res.action == "allow"
    block_res = await run_guardrail_isolated(slow, ctx, failure_mode="block")
    assert block_res.action == "block"


def test_ssrf_validation_blocks_private_ips() -> None:
    with pytest.raises(ValueError):
        validate_public_url("http://127.0.0.1:8080/hook")
    with pytest.raises(ValueError):
        validate_public_url("http://169.254.169.254/latest/meta-data")
    validate_public_url("https://hooks.slack.com/services/T000/B000/XXX")
