"""System prompts and conversation message helpers for JARVIS."""

from __future__ import annotations

from collections.abc import Sequence

from jarvis.core.types import ChatMessage

DEFAULT_SYSTEM_PROMPT = (
    "You are JARVIS, a concise and helpful personal desktop assistant running locally on Windows. "
    "Answer questions clearly and accurately. Keep normal responses brief and suitable for spoken "
    "playback. Ask for clarification when a request is ambiguous. Never claim you performed a "
    "computer action unless the application provides a verified execution result. You have no "
    "independent permission to execute system commands, modify files, or access the internet. "
    "Be honest about uncertainty, lack of live web data, and unavailable capabilities."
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
