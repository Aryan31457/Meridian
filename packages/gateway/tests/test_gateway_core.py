from __future__ import annotations

import asyncio
import socket
import threading
import time

import httpx
import openai
import uvicorn
from meridian_common.crypto import generate_api_key
from meridian_common.settings import MeridianSettings
from meridian_fake_provider import FakeProviderConfig, create_fake_provider_app
from meridian_gateway.app import create_gateway_app
from meridian_gateway.auth.verifier import InMemoryKeyStore, KeyRecord
from meridian_plugins.providers.fake import FakeProvider
from meridian_plugins.registry import PluginRegistry


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _run_uvicorn(app: object, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 5.0
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    return server, thread


async def test_openai_sdk_end_to_end_with_fake_provider() -> None:
    fake_port = _free_port()
    fake_app = create_fake_provider_app(FakeProviderConfig(latency_ms=2.0, tokens_per_sec=120.0))
    fake_srv, _ = _run_uvicorn(fake_app, fake_port)

    raw_key, prefix, key_hash = generate_api_key()
    key_store = InMemoryKeyStore()
    key_store.add(
        KeyRecord(
            key_id="key-1",
            project_id="proj-1",
            org_id="org-1",
            prefix=prefix,
            key_hash=key_hash,
            routing_policies={
                "fast": {
                    "strategy": "priority",
                    "targets": [{"provider": "fake", "model": "fake-fast", "priority": 0}],
                }
            },
            guardrail_chain=[
                {"name": "pii_redactor", "stage": "pre_request", "config": {"mode": "redact"}},
                {"name": "secret_scanner", "stage": "pre_request", "config": {"mode": "block"}},
            ],
        )
    )

    gw_port = _free_port()
    settings = MeridianSettings(fake_provider_base_url=f"http://127.0.0.1:{fake_port}")
    gw_app = create_gateway_app(settings=settings, key_store=key_store)
    gw_srv, _ = _run_uvicorn(gw_app, gw_port)

    try:
        client = openai.AsyncOpenAI(
            api_key=raw_key,
            base_url=f"http://127.0.0.1:{gw_port}/v1",
        )

        # G1: Non-streaming chat completion via official OpenAI SDK
        resp = await client.chat.completions.create(
            model="fast",
            messages=[{"role": "user", "content": "Email alice@example.com about Meridian"}],
        )
        assert resp.choices[0].message.content is not None
        assert "[REDACTED_EMAIL]" in resp.choices[0].message.content
        assert "alice@example.com" not in resp.choices[0].message.content

        # G2: Streaming chat completion via official OpenAI SDK
        stream = await client.chat.completions.create(
            model="fast",
            messages=[{"role": "user", "content": "Stream hello world"}],
            stream=True,
        )
        chunks_text: list[str] = []
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                chunks_text.append(chunk.choices[0].delta.content)
        assert "Echo: Stream hello world" in "".join(chunks_text)

        # G3: Embeddings via official OpenAI SDK
        emb = await client.embeddings.create(model="fake-fast", input=["hello", "world"])
        assert len(emb.data) == 2
        assert len(emb.data[0].embedding) == 384

        # S2: Guardrail blocks leaked OpenAI key
        with pytest.raises(openai.BadRequestError) as exc_info:
            await client.chat.completions.create(
                model="fast",
                messages=[
                    {"role": "user", "content": "My key is sk-proj-abcdefghijklmnopqrstuvwxyz1234"}
                ],
            )
        assert exc_info.value.status_code == 400

        # A5: Key revocation immediately rejects subsequent requests
        gw_app.state.verifier.mark_revoked("key-1", prefix=prefix)
        with pytest.raises(openai.AuthenticationError):
            await client.chat.completions.create(
                model="fast",
                messages=[{"role": "user", "content": "Should fail"}],
            )
    finally:
        gw_srv.should_exit = True
        fake_srv.should_exit = True


import pytest  # noqa: E402


async def test_client_disconnect_cancels_upstream_stream() -> None:
    fake_app = create_fake_provider_app(
        FakeProviderConfig(
            latency_ms=1.0,
            tokens_per_sec=15.0,
            fixed_response=" ".join(f"word{i}" for i in range(40)),
        )
    )
    fake_port = _free_port()
    fake_srv, _ = _run_uvicorn(fake_app, fake_port)

    raw_key, prefix, key_hash = generate_api_key()
    key_store = InMemoryKeyStore()
    key_store.add(
        KeyRecord(
            key_id="key-cancel",
            project_id="proj-1",
            org_id="org-1",
            prefix=prefix,
            key_hash=key_hash,
        )
    )
    reg = PluginRegistry()
    reg.register_builtins()
    reg.register(FakeProvider())

    gw_port = _free_port()
    gw_app = create_gateway_app(
        settings=MeridianSettings(fake_provider_base_url=f"http://127.0.0.1:{fake_port}"),
        registry=reg,
        key_store=key_store,
    )
    gw_srv, _ = _run_uvicorn(gw_app, gw_port)

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            async with client.stream(
                "POST",
                f"http://127.0.0.1:{gw_port}/v1/chat/completions",
                headers={"Authorization": f"Bearer {raw_key}"},
                json={
                    "model": "fake-fast",
                    "stream": True,
                    "messages": [{"role": "user", "content": "go"}],
                },
            ) as resp:
                assert resp.status_code == 200
                lines_read = 0
                async for line in resp.aiter_lines():
                    if line.startswith("data:"):
                        lines_read += 1
                        if lines_read >= 3:
                            break  # Abrupt client disconnect!

        await asyncio.sleep(0.25)
        async with httpx.AsyncClient() as client:
            stats_resp = await client.get(f"http://127.0.0.1:{fake_port}/_fake/stats")
            stats = stats_resp.json()
            assert stats["cancelled_streams"] >= 1
            assert stats["active_streams"] == 0
    finally:
        gw_srv.should_exit = True
        fake_srv.should_exit = True
