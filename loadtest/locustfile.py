from __future__ import annotations

import os

from locust import HttpUser, between, task


class MeridianGatewayUser(HttpUser):
    wait_time = between(0.1, 0.5)

    def on_start(self) -> None:
        self.api_key = os.getenv("MERIDIAN_API_KEY", "mk_live_demo")
        self.headers = {"Authorization": f"Bearer {self.api_key}"}

    @task(6)
    def chat_non_streaming(self) -> None:
        self.client.post(
            "/v1/chat/completions",
            headers=self.headers,
            json={
                "model": "fast",
                "temperature": 0.1,
                "messages": [{"role": "user", "content": "Explain consistent hashing briefly"}],
            },
            name="/v1/chat/completions [non-stream]",
        )

    @task(3)
    def chat_streaming(self) -> None:
        with self.client.post(
            "/v1/chat/completions",
            headers=self.headers,
            json={
                "model": "fast",
                "stream": True,
                "messages": [{"role": "user", "content": "Stream a short poem"}],
            },
            stream=True,
            catch_response=True,
            name="/v1/chat/completions [stream]",
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"HTTP {resp.status_code}")
                return
            for _ in resp.iter_lines():
                pass
            resp.success()

    @task(1)
    def embeddings(self) -> None:
        self.client.post(
            "/v1/embeddings",
            headers=self.headers,
            json={"model": "fake-fast", "input": "semantic cache benchmark"},
            name="/v1/embeddings",
        )
