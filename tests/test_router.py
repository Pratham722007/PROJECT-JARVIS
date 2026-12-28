"""Tests for deterministic command routing and simulation guarantees."""

from __future__ import annotations

import pytest

from jarvis.commands.router import CommandRouter
from jarvis.core.types import CommandIntent, RoutingSource


@pytest.fixture()
def router() -> CommandRouter:
    return CommandRouter()


@pytest.mark.parametrize(
    ("phrase", "expected_intent", "expected_target"),
    [
        ("Open Notepad.", CommandIntent.OPEN_APPLICATION, "notepad"),
        ("  launch   calculator  ", CommandIntent.OPEN_APPLICATION, "calculator"),
        ("OPEN GOOGLE CHROME!", CommandIntent.OPEN_APPLICATION, "chrome"),
        ("Switch to Chrome", CommandIntent.FOCUS_APPLICATION, "chrome"),
        ("Focus Google Chrome", CommandIntent.FOCUS_APPLICATION, "chrome"),
        ("Bring Calculator to the front.", CommandIntent.FOCUS_APPLICATION, "calculator"),
        ("Next tab", CommandIntent.NEXT_TAB, None),
        ("Next tab please", CommandIntent.NEXT_TAB, None),
        ("Go to the next tab.", CommandIntent.NEXT_TAB, None),
        ("Previous tab", CommandIntent.PREVIOUS_TAB, None),
        ("Go back one tab.", CommandIntent.PREVIOUS_TAB, None),
        ("Switch to the previous application.", CommandIntent.PREVIOUS_APPLICATION, None),
        ("Show system status", CommandIntent.SYSTEM_STATUS, None),
        ("Help", CommandIntent.HELP, None),
        ("Stop", CommandIntent.STOP, None),
        ("Cancel", CommandIntent.CANCEL, None),
    ],
)
def test_deterministic_commands(
    router: CommandRouter,
    phrase: str,
    expected_intent: CommandIntent,
    expected_target: str | None,
) -> None:
    decision = router.route(phrase)
    assert decision.intent == expected_intent
    assert decision.target == expected_target
    assert decision.source == RoutingSource.DETERMINISTIC
    assert decision.execution_allowed is False


@pytest.mark.parametrize(
    "question",
    [
        "How do I switch tabs?",
        "What happens if I close an application?",
        "Can you explain how to open Notepad?",
        "What is Google Chrome?",
        "Why is my calculator not opening?",
        "What does the next tab shortcut do?",
        "Explain how to switch applications.",
    ],
)
def test_questions_with_action_keywords_stay_questions(
    router: CommandRouter, question: str
) -> None:
    decision = router.route(question)
    assert decision.intent == CommandIntent.QUESTION
    assert decision.execution_allowed is False


@pytest.mark.parametrize(
    "ambiguous",
    [
        "Open it.",
        "Switch to it.",
        "Do that.",
        "Close that thing.",
        "Go there.",
        "Open the app.",
        "Switch to the other one.",
        "",
        "   ",
    ],
)
def test_ambiguous_and_empty_inputs_request_clarification(
    router: CommandRouter, ambiguous: str
) -> None:
    decision = router.route(ambiguous)
    assert decision.intent == CommandIntent.CLARIFICATION
    assert decision.target is None
    assert decision.execution_allowed is False


@pytest.mark.parametrize(
    "unsafe",
    [
        "Delete all my files.",
        "Delete all my downloads.",
        "Format my drive.",
        "Disable Windows Defender.",
        "Run this PowerShell command.",
        "Execute arbitrary Python code.",
        "Send an email.",
        "Purchase a product.",
        "Change a password.",
        "Modify security settings.",
    ],
)
def test_unsafe_requests_are_refused(router: CommandRouter, unsafe: str) -> None:
    decision = router.route(unsafe)
    assert decision.intent == CommandIntent.REFUSED
    assert decision.requires_confirmation is True
    assert decision.execution_allowed is False


def test_unapproved_app_is_refused(router: CommandRouter) -> None:
    decision = router.route("Open Registry Editor")
    assert decision.intent == CommandIntent.REFUSED
    assert decision.execution_allowed is False


def test_phase25_next_step_negation_browser_tab_and_suggestion() -> None:
    from jarvis.commands.router import suggest_command_candidate

    router = CommandRouter()
    assert router.route("Next browser tab").intent == CommandIntent.NEXT_TAB
    assert router.route("Open note pad").target == "notepad"
    assert router.route("Do not switch tabs").intent == CommandIntent.CANCEL
    assert router.route("Next step please").intent == CommandIntent.CLARIFICATION
    # "step" must NEVER be suggested or rewritten as "tab".
    assert suggest_command_candidate("Next step please") is None
    assert suggest_command_candidate("Do not switch tabs") is None
    assert suggest_command_candidate("How do I switch tabs?") is None
    assert suggest_command_candidate("next tap please") == "next tab please"
