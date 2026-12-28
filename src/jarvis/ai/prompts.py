"""System prompts and conversation message helpers for JARVIS."""

from __future__ import annotations

from collections.abc import Sequence

from jarvis.core.types import ChatMessage

DEFAULT_SYSTEM_PROMPT = (
    "You are JARVIS, a concise local assistant. Answer directly in natural language suitable "
    "for speech. Use recent conversation when relevant. Ask a brief question if the reference "
    "is unclear. State uncertainty and unavailable capabilities honestly. Do not claim a "
    "simulated action ran, or that you accessed a website or file you did not access."
)


def build_chat_messages(
    user_text: str,
    history: Sequence[ChatMessage] = (),
    *,
    system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    max_history_messages: int = 10,
) -> list[ChatMessage]:
    """Assemble a bounded chat message list for local inference."""
    messages: list[ChatMessage] = [ChatMessage(role="system", content=system_prompt)]
    if max_history_messages > 0 and history:
        messages.extend(history[-max_history_messages:])
    messages.append(ChatMessage(role="user", content=user_text))
    return messages
