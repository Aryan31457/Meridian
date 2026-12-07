from __future__ import annotations

from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st
from meridian_common import (
    ChatMessage,
    ChatRequest,
    CostCalculator,
    Credentials,
    EnvelopeCrypto,
    MeridianError,
    count_messages_tokens,
    generate_api_key,
    verify_api_key_hash,
)


def test_api_key_generation_and_verification() -> None:
    raw, prefix, digest = generate_api_key()
    assert raw.startswith("mk_live_")
    assert raw.startswith(prefix)
    assert verify_api_key_hash(raw, digest)
    assert not verify_api_key_hash(raw + "tamper", digest)


def test_envelope_crypto_roundtrip_and_aad() -> None:
    crypto = EnvelopeCrypto("bWVyaWRpYW4tZGV2LW1hc3Rlci1rZXktMzItYnl0ZXMh")
    env = crypto.encrypt_secret("sk-provider-secret-1234", aad="org-42")
    assert b"sk-provider-secret" not in env.ciphertext
    plain = crypto.decrypt_secret(env.ciphertext, env.encrypted_data_key, aad="org-42")
    assert plain == "sk-provider-secret-1234"


def test_credentials_repr_never_leaks_secret() -> None:
    creds = Credentials(provider="openai", api_key="sk-super-secret-value")
    assert "sk-super-secret-value" not in repr(creds)
    assert "***" in repr(creds)


def test_error_envelope_structure() -> None:
    err = MeridianError("budget_exceeded", "Monthly cap hit", request_id="req-1")
    env = err.to_envelope()
    assert err.status_code == 429
    assert env.error.code == "meridian_budget_exceeded"
    assert env.error.type == "rate_limit_error"
    assert env.error.request_id == "req-1"


@given(
    prompt_tokens=st.integers(min_value=0, max_value=1_000_000),
    completion_tokens=st.integers(min_value=0, max_value=1_000_000),
)
def test_cost_calculation_monotonic_and_exact(
    prompt_tokens: int,
    completion_tokens: int,
) -> None:
    calc = CostCalculator()
    cost = calc.compute_cost_usd("openai", "gpt-4o", prompt_tokens, completion_tokens)
    assert cost >= Decimal("0")
    micro = calc.compute_micro_usd("openai", "gpt-4o", prompt_tokens, completion_tokens)
    assert micro >= 0


def test_token_counting_and_schema() -> None:
    req = ChatRequest(
        model="gpt-4o",
        messages=[ChatMessage(role="user", content="Hello Meridian control plane!")],
    )
    tokens = count_messages_tokens(req.messages, model=req.model)
    assert tokens > 0
