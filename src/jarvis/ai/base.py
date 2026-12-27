"""Abstract interface for local AI inference providers."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence

from jarvis.core.types import ChatMessage, ChatResponse, ModelInfo, RunningModelInfo


class AIProvider(ABC):
    """Minimal contract so local AI backends can be swapped or mocked cleanly."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True when the local backend is reachable."""

    @abstractmethod
    def get_version(self) -> str:
        """Return the backend version string."""

    @abstractmethod
    def list_models(self) -> list[ModelInfo]:
        """Return locally installed models without downloading anything."""

    @abstractmethod
    def list_running_models(self) -> list[RunningModelInfo]:
        """Return models currently loaded in memory."""

    @abstractmethod
    def model_exists(self, model_name: str) -> bool:
        """Return True if the specified model is installed locally."""

    @abstractmethod
    def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        context_length: int | None = None,
        thinking: bool | None = None,
        keep_alive: str | None = None,
    ) -> ChatResponse:
        """Send a non-streaming chat completion request."""

    @abstractmethod
    def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        on_token: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        context_length: int | None = None,
        thinking: bool | None = None,
        keep_alive: str | None = None,
    ) -> ChatResponse:
        """Stream a chat completion request token by token."""

    @abstractmethod
    def cancel_generation(self) -> None:
        """Signal any active streaming generation to stop promptly."""

    @abstractmethod
    def unload_model(self, model_name: str | None = None) -> bool:
        """Explicitly request unloading a loaded model from memory."""
