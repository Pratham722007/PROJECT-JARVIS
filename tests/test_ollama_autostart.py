"""Starting Ollama only when an AI question needs it, and closing only that copy."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import psutil
import pytest

from jarvis.ai import ollama_client
from jarvis.ai.ollama_client import OllamaServerManager, server_manager_for
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import load_config
from jarvis.core.exceptions import OllamaCancelledError, OllamaUnavailableError
from jarvis.core.types import ChatResponse, MemorySnapshot, MemoryStatus
from test_cli import _OfflineAI

GIB = 1024**3


class _AI(_OfflineAI):
    online = False

    def is_available(self) -> bool:
        return self.online

    def model_exists(self, model_name: str) -> bool:
        return True

    def stream_chat(self, messages: Any, *, on_token: Any = None, **_: Any) -> ChatResponse:
        on_token("It pulls.")
        return ChatResponse(content="It pulls.", model="test")


class _Server:
    """Stands in for the manager; `effect` runs instead of starting anything."""

    def __init__(self, effect: Callable[[], None]) -> None:
        self.effect, self.starts, self.stops = effect, 0, 0

    def start_temporary(self, **_: Any) -> bool:
        self.starts += 1
        self.effect()
        return True

    def stop_temporary(self) -> None:
        self.stops += 1


def _assistant(ai: _AI, server: _Server | None, free_gib: float = 8.0) -> JarvisAssistant:
    return JarvisAssistant(
        load_config(env={}), ai_provider=ai, server=server,  # type: ignore[arg-type]
        memory_reader=lambda: MemorySnapshot(
            total_bytes=16 * GIB, available_bytes=int(free_gib * GIB), used_percent=50.0,
            status=MemoryStatus.NORMAL,
        ),
    )


def test_ollama_starts_only_for_an_ai_question_and_says_so() -> None:
    ai = _AI()
    server = _Server(lambda: setattr(ai, "online", True))
    assistant, notes = _assistant(ai, server), []
    assistant.notify = notes.append
    for local in ("Hey Jarvis.", "What is 17 times 23?", "What time is it?", "Open Calculator"):
        assistant.handle_input(local)
    assert server.starts == 0 and notes == []
    assert assistant.handle_input("What is gravity?").text == "It pulls."
    assistant.handle_input("What is friction?")
    assert server.starts == 1 and len(notes) == 1
    assistant.close()
    assert server.stops == 1


@pytest.mark.parametrize(("small", "free_gib"), [("", 3.9), ("tiny", 2.9)])
def test_ollama_is_not_started_when_memory_is_too_low_for_any_model(
    small: str, free_gib: float
) -> None:
    server = _Server(lambda: None)
    assistant = _assistant(_AI(), server, free_gib=free_gib)
    assistant.config = replace(
        assistant.config, ollama=replace(assistant.config.ollama, small_model=small)
    )
    reply = assistant.handle_input("What is gravity?")
    assert reply.error == "resource_guard" and server.starts == 0


def test_a_failed_start_gives_the_normal_explanation() -> None:
    def _fail() -> None:
        raise OllamaUnavailableError("not installed")

    reply = _assistant(_AI(), _Server(_fail)).handle_input("What is gravity?")
    assert reply.error == "ollama_unavailable" and "Start menu" in reply.text


def test_cancel_while_ollama_is_starting_gives_no_answer() -> None:
    ai = _AI()

    def _cancelled() -> None:
        assistant.cancel_active()
        raise OllamaCancelledError("cancelled")

    assistant = _assistant(ai, _Server(_cancelled))
    assert assistant.handle_input("What is gravity?").error == "cancelled"


def test_setting_turns_it_off_and_only_this_computer_is_used() -> None:
    config = load_config(env={}).ollama
    manager = server_manager_for(config)
    assert manager is not None and manager.host == "127.0.0.1:11434"
    assert server_manager_for(replace(config, auto_start=False)) is None


def test_an_ollama_that_was_already_running_is_never_started_or_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ollama_client.OllamaClient, "is_available", lambda self: True)
    manager = OllamaServerManager()
    assert manager.start_temporary() is False  # `_launch` would fail this test.
    manager.stop_temporary()
    assert not manager.owns_process


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process handling")
def test_closing_also_ends_the_model_process(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([False, True])
    monkeypatch.setattr(ollama_client.OllamaClient, "is_available", lambda self: next(answers))
    # The .venv launcher starts its real Python before it can be tied to this process.
    python = getattr(sys, "_base_executable", sys.executable)
    child = "import time; time.sleep(60)"
    parent = (
        "import subprocess, sys, time;"
        f"subprocess.Popen([sys.executable, '-c', '{child}']); time.sleep(60)"
    )

    def _launch(self: OllamaServerManager) -> None:
        self._process = subprocess.Popen([python, "-c", parent])
        self._job = ollama_client._tie_to_this_process(self._process)

    monkeypatch.setattr(OllamaServerManager, "_launch", _launch)
    manager = OllamaServerManager()
    assert manager.start_temporary() and manager.owns_process
    assert manager._job is not None and manager._process is not None
    root = psutil.Process(manager._process.pid)
    deadline = time.monotonic() + 10
    while len(family := root.children(recursive=True)) < 1 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert family
    manager.stop_temporary()
    _, alive = psutil.wait_procs(family, timeout=5)
    assert alive == [] and not manager.owns_process
