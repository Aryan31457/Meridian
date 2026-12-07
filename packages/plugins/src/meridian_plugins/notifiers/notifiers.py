from __future__ import annotations

import ipaddress
import socket
from typing import Any
from urllib.parse import urlparse

import httpx
from meridian_common.plugins import PluginManifest


def validate_public_url(url: str, *, allow_private: bool = False) -> None:
    """SSRF guard rejecting non-HTTP(S) schemes and private/loopback/link-local IPs."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Invalid webhook URL scheme or host: {url}")
    if allow_private:
        return
    host = parsed.hostname
    if host.lower() in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):  # noqa: S104
        raise ValueError(f"SSRF blocked loopback host: {host}")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return
    for info in infos:
        ip_str = str(info[4][0])
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
        ):
            raise ValueError(f"SSRF blocked non-public IP {ip_obj} for host {host}")


class WebhookNotifier:
    manifest = PluginManifest(
        name="webhook",
        version="0.1.0",
        kind="notifier",
        compatible_with=">=0.1,<0.3",
        description="Delivers alert payloads to HTTPS/HTTP webhooks with SSRF protection",
    )

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        allow_private_urls: bool = False,
    ) -> None:
        self._client = client
        self._allow_private_urls = allow_private_urls

    async def setup(self, config: dict[str, Any]) -> None:
        self._allow_private_urls = bool(
            config.get("allow_private_urls", self._allow_private_urls)
        )
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=5.0)

    async def health_check(self) -> bool:
        return True

    async def teardown(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    async def notify(self, alert: dict[str, Any]) -> bool:
        url = str(alert.get("webhook_url", ""))
        if not url:
            return False
        validate_public_url(url, allow_private=self._allow_private_urls)
        client = self._client or httpx.AsyncClient(timeout=5.0)
        resp = await client.post(url, json=alert)
        return resp.status_code < 400


class SlackNotifier(WebhookNotifier):
    manifest = PluginManifest(
        name="slack",
        version="0.1.0",
        kind="notifier",
        compatible_with=">=0.1,<0.3",
        description="Sends formatted alerts to Slack Incoming Webhooks",
    )

    async def notify(self, alert: dict[str, Any]) -> bool:
        url = str(alert.get("webhook_url", ""))
        if not url:
            return False
        validate_public_url(url, allow_private=self._allow_private_urls)
        client = self._client or httpx.AsyncClient(timeout=5.0)
        payload = {
            "text": f"*[{alert.get('severity', 'warning').upper()}] {alert.get('title', 'Alert')}*"
            f"\n{alert.get('message', '')}"
        }
        resp = await client.post(url, json=payload)
        return resp.status_code < 400


class EmailNotifier:
    manifest = PluginManifest(
        name="email",
        version="0.1.0",
        kind="notifier",
        compatible_with=">=0.1,<0.3",
        description="Queues email alert notifications (records deliveries for audit/SMTP)",
    )

    def __init__(self) -> None:
        self.sent_messages: list[dict[str, Any]] = []

    async def setup(self, config: dict[str, Any]) -> None:
        return None

    async def health_check(self) -> bool:
        return True

    async def teardown(self) -> None:
        return None

    async def notify(self, alert: dict[str, Any]) -> bool:
        self.sent_messages.append(alert)
        return True
