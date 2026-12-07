from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class ModelPrice:
    provider: str
    model: str
    input_per_1m_usd: Decimal
    output_per_1m_usd: Decimal
    version: str = "2026-01"


DEFAULT_PRICE_TABLE: dict[tuple[str, str], ModelPrice] = {
    ("openai", "gpt-4o"): ModelPrice("openai", "gpt-4o", Decimal("2.50"), Decimal("10.00")),
    ("openai", "gpt-4o-mini"): ModelPrice(
        "openai", "gpt-4o-mini", Decimal("0.15"), Decimal("0.60")
    ),
    ("openai", "text-embedding-3-small"): ModelPrice(
        "openai", "text-embedding-3-small", Decimal("0.02"), Decimal("0.00")
    ),
    ("anthropic", "claude-3-5-sonnet-20241022"): ModelPrice(
        "anthropic", "claude-3-5-sonnet-20241022", Decimal("3.00"), Decimal("15.00")
    ),
    ("anthropic", "claude-3-5-haiku-20241022"): ModelPrice(
        "anthropic", "claude-3-5-haiku-20241022", Decimal("0.80"), Decimal("4.00")
    ),
    ("gemini", "gemini-2.0-flash"): ModelPrice(
        "gemini", "gemini-2.0-flash", Decimal("0.10"), Decimal("0.40")
    ),
    ("gemini", "gemini-2.5-pro"): ModelPrice(
        "gemini", "gemini-2.5-pro", Decimal("1.25"), Decimal("10.00")
    ),
    ("ollama", "llama3.2"): ModelPrice("ollama", "llama3.2", Decimal("0.00"), Decimal("0.00")),
    ("fake", "fake-smart"): ModelPrice("fake", "fake-smart", Decimal("1.00"), Decimal("3.00")),
    ("fake", "fake-fast"): ModelPrice("fake", "fake-fast", Decimal("0.10"), Decimal("0.30")),
    ("fake", "fake-cheap"): ModelPrice("fake", "fake-cheap", Decimal("0.05"), Decimal("0.15")),
}


class CostCalculator:
    """Versioned token pricing table loaded from config or defaults."""

    def __init__(self, prices: dict[tuple[str, str], ModelPrice] | None = None) -> None:
        self._prices: dict[tuple[str, str], ModelPrice] = dict(DEFAULT_PRICE_TABLE)
        if prices:
            self._prices.update(prices)

    @classmethod
    def from_yaml(cls, path: Path) -> CostCalculator:
        data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        version = str(data.get("version", "2026-01"))
        loaded: dict[tuple[str, str], ModelPrice] = {}
        for row in data.get("models", []):
            provider = str(row["provider"])
            model = str(row["model"])
            loaded[(provider, model)] = ModelPrice(
                provider=provider,
                model=model,
                input_per_1m_usd=Decimal(str(row["input_per_1m_usd"])),
                output_per_1m_usd=Decimal(str(row["output_per_1m_usd"])),
                version=version,
            )
        return cls(loaded)

    def get_price(self, provider: str, model: str) -> ModelPrice:
        if (provider, model) in self._prices:
            return self._prices[(provider, model)]
        # Fallback match by model prefix or generic default
        for (p, m), price in self._prices.items():
            if p == provider and model.startswith(m):
                return price
        return ModelPrice(provider, model, Decimal("0.50"), Decimal("1.50"))

    def compute_cost_usd(
        self,
        provider: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> Decimal:
        price = self.get_price(provider, model)
        in_cost = (Decimal(max(0, prompt_tokens)) * price.input_per_1m_usd) / Decimal(1_000_000)
        out_cost = (Decimal(max(0, completion_tokens)) * price.output_per_1m_usd) / Decimal(
            1_000_000
        )
        return (in_cost + out_cost).quantize(Decimal("0.000001"))

    def compute_micro_usd(
        self,
        provider: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> int:
        usd = self.compute_cost_usd(provider, model, prompt_tokens, completion_tokens)
        return int((usd * Decimal(1_000_000)).to_integral_value())
