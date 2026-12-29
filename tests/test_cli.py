"""Tests for JARVIS CLI flags, slash commands, simulation mode, and offline fallback."""

from __future__ import annotations

import json

import pytest

from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import load_config
from jarvis.interfaces.cli import (
    _CliSessionState,
    _handle_slash_command,
    _route_through_automation,
    main,
)
from jarvis.runtime.phrases import strip_address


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

    assistant.memory.commit_exchange(assistant.memory.generation, "hi", "hello")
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


@pytest.mark.parametrize(
    ("said", "rest"),
    [
        ("Hey Jarvis.", ""),
        ("Hello JARVIS!", ""),
        ("Jarvis", ""),
        ("Hey Jarvis, what time is it?", "what time is it?"),
        ("Jarvis, open Calculator", "open Calculator"),
        ("Hey Jarvis, don't open Chrome", "don't open Chrome"),
        ("Jarvis is an AI assistant", "Jarvis is an AI assistant"),
        ("Hey Jarvis's icon is missing", "Hey Jarvis's icon is missing"),
        ("What does hey Jarvis mean?", "What does hey Jarvis mean?"),
        ("Hey Travis", "Hey Travis"),
    ],
)
def test_calling_jarvis_by_name_is_not_part_of_the_request(said: str, rest: str) -> None:
    assert strip_address(said) == rest


def test_hey_jarvis_without_hands_free_never_needs_the_language_model() -> None:
    assistant = JarvisAssistant(load_config(env={}), ai_provider=_OfflineAI())  # type: ignore[arg-type]
    assert assistant.handle_input("Hey Jarvis.").text.startswith("Yes, sir?")
    assert "391" in assistant.handle_input("Hey Jarvis, what is 17 times 23?").text
    assert assistant.handle_input("Hey Jarvis, what time is it?").mode == "utility"
    refused = assistant.handle_input("Hey Jarvis, don't open Chrome")
    assert refused.execution_allowed is False and "[SIMULATION]" not in refused.text


def test_hey_jarvis_before_a_plan_or_battery_question_is_understood() -> None:
    config = load_config(env={})
    session = _CliSessionState(
        config, JarvisAssistant(config, ai_provider=_OfflineAI())  # type: ignore[arg-type]
    )
    for request in ("open Chrome and search YouTube for Python tutorials", "start a 10s timer"):
        plain = _route_through_automation(request, session, source="voice", force_simulate=True)
        named = _route_through_automation(
            f"Hey Jarvis, {request}", session, source="voice", force_simulate=True
        )
        assert named[0] == plain[0]
    session.close()
