"""Tests for JARVIS CLI flags, slash commands, simulation mode, and offline fallback."""

from __future__ import annotations

import json

import pytest

from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import load_config
from jarvis.core.types import ChatMessage
from jarvis.interfaces.cli import _handle_slash_command, main


class _OfflineAI:
    def is_available(self) -> bool:
        return False

    def get_version(self) -> str:
        from jarvis.core.exceptions import OllamaUnavailableError

        raise OllamaUnavailableError("offline")

    def list_models(self) -> list[object]:
        return []

    def list_running_models(self) -> list[object]:
        return []

    def model_exists(self, model_name: str) -> bool:
        return False

    def cancel_generation(self) -> None:
        return None

    def unload_model(self, model_name: str | None = None) -> bool:
        return False


def test_cli_version_and_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert "JARVIS v0.1.0" in capsys.readouterr().out

    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0


def test_cli_simulate_plain_and_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--simulate", "Switch to Chrome"]) == 0
    out = capsys.readouterr().out
    assert "[SIMULATION]" in out
    assert "No desktop action was executed." in out

    assert main(["--simulate", "Switch to Chrome", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["intent"] == "focus_application"
    assert payload["target"] == "chrome"
    assert payload["execution_allowed"] is False


def test_cli_benchmark_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--benchmark"]) == 0
    out = capsys.readouterr().out
    assert "Deterministic Router Quick Benchmark" in out


def test_slash_commands_exit_reset_and_unknown_rejection() -> None:
    cfg = load_config(env={})
    assistant = JarvisAssistant(cfg, ai_provider=_OfflineAI())  # type: ignore[arg-type]

    should_exit, msg = _handle_slash_command("/help", assistant, cfg)
    assert should_exit is False
    assert "/doctor" in msg

    should_exit, msg = _handle_slash_command("/status", assistant, cfg)
    assert should_exit is False
    assert "offline" in msg.lower()

    should_exit, msg = _handle_slash_command("/definitely_not_a_shell_cmd", assistant, cfg)
    assert should_exit is False
    assert "Unknown command" in msg

    assistant._history.append(ChatMessage(role="user", content="hi"))
    assistant.policy.trigger_emergency_stop()
    should_exit, msg = _handle_slash_command("/reset", assistant, cfg)
    assert should_exit is False
    assert assistant.history == ()
    assert assistant.policy.is_emergency_stopped is False

    should_exit, msg = _handle_slash_command("/exit", assistant, cfg)
    assert should_exit is True
    assert msg == "Goodbye."


def test_assistant_handles_offline_ollama_and_simulation_without_ai() -> None:
    cfg = load_config(env={})
    assistant = JarvisAssistant(cfg, ai_provider=_OfflineAI())  # type: ignore[arg-type]

    sim = assistant.handle_input("Open Notepad")
    assert "[SIMULATION]" in sim.text
    assert sim.execution_allowed is False
    assert sim.source == "deterministic"

    q = assistant.handle_input("What is artificial intelligence?")
    assert q.error == "ollama_unavailable"
    assert "not reachable" in q.text.lower()
