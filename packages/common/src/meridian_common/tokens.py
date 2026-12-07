from __future__ import annotations

from functools import lru_cache

import tiktoken

from meridian_common.schemas import ChatMessage


@lru_cache(maxsize=8)
def _get_encoding(model: str) -> tiktoken.Encoding:
    try:
        return tiktoken.encoding_for_model(model)
    except KeyError:
        return tiktoken.get_encoding("cl100k_base")


def count_text_tokens(text: str, model: str = "gpt-4o") -> int:
    if not text:
        return 0
    try:
        enc = _get_encoding(model)
        return len(enc.encode(text))
    except Exception:
        # Offline / restricted fallback (~4 chars per token)
        return max(1, (len(text) + 3) // 4)


def count_messages_tokens(messages: list[ChatMessage], model: str = "gpt-4o") -> int:
    total = 3  # priming tokens per conversation
    for msg in messages:
        total += 4  # role + framing overhead
        total += count_text_tokens(msg.text_content(), model=model)
        if msg.name:
            total += count_text_tokens(msg.name, model=model)
        if msg.tool_calls:
            for tc in msg.tool_calls:
                total += count_text_tokens(tc.function.name, model=model)
                total += count_text_tokens(tc.function.arguments, model=model)
    return total
