"""Local AI provider abstractions and Ollama client."""

from jarvis.ai.base import AIProvider
from jarvis.ai.ollama_client import OllamaClient, OllamaServerManager
from jarvis.ai.prompts import DEFAULT_SYSTEM_PROMPT, build_chat_messages

__all__ = [
    "AIProvider",
    "DEFAULT_SYSTEM_PROMPT",
    "OllamaClient",
    "OllamaServerManager",
    "build_chat_messages",
]
