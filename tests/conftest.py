"""Shared safety net: automatic tests never start a real Ollama server."""

from __future__ import annotations

import pytest

from jarvis.ai.ollama_client import OllamaServerManager


@pytest.fixture(autouse=True)
def _never_start_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    def _refuse(self: OllamaServerManager) -> None:
        raise AssertionError("A test tried to start the real Ollama server.")

    monkeypatch.setattr(OllamaServerManager, "_launch", _refuse)
