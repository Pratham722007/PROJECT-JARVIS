"""Phase 3.5 failing-first regression tests for reported transcripts, utilities & scoring."""

from __future__ import annotations

from decimal import Decimal

from jarvis.commands.router import CommandRouter
from jarvis.commands.utilities import try_handle_utility
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import load_config
from jarvis.core.types import CommandIntent, MemorySnapshot, MemoryStatus
from jarvis.memory.session import UtilityState


class _SpyOfflineAI:
    def __init__(self) -> None:
        self.calls = 0

    def is_available(self) -> bool:
        return False

    def get_version(self) -> str:
        return "0.40.26"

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

    def chat(self, *_: object, **__: object) -> object:
        self.calls += 1
        raise AssertionError("LLM must not be called")

    def stream_chat(self, *_: object, **__: object) -> object:
        self.calls += 1
        raise AssertionError("LLM must not be called")


def test_quoted_phrase_and_reported_transcripts_never_simulate_tab() -> None:
    router = CommandRouter()
    assert router.route("Next tab please").intent == CommandIntent.NEXT_TAB
    assert router.route("Next step please").intent == CommandIntent.CLARIFICATION
    assert router.route("Say the words next tab").intent == CommandIntent.QUESTION
    assert router.route("See the words next time").intent == CommandIntent.QUESTION
    assert router.route("How do I switch tabs?").intent == CommandIntent.QUESTION
    assert router.route("How do I switch Dev?").intent == CommandIntent.QUESTION
    assert router.route("Do not switch tabs").intent == CommandIntent.CANCEL
    please_dec = router.route("Please.")
    assert please_dec.intent == CommandIntent.CLARIFICATION
    assert "repeat" in please_dec.message.lower() or "clarify" in please_dec.message.lower()


def test_bare_followup_arithmetic_with_and_without_antecedent() -> None:
    state_391 = UtilityState(last_number=Decimal("391"))

    # With valid recent 391:
    assert try_handle_utility("divide that by 17", state_391).text == "23"
    assert try_handle_utility("divide that by seventeen", state_391).text == "23"
    r_bare = try_handle_utility("divided by 17", state_391)
    assert r_bare.handled is True and r_bare.error is False and r_bare.text == "23"

    # Without antecedent (after /forget, /new, or topic change): friendly missing-number ask!
    r_missing = try_handle_utility("divided by 17", UtilityState())
    assert r_missing.handled is True
    assert r_missing.error is True
    assert "which number" in r_missing.text.lower() or "missing" in r_missing.text.lower()
    assert "unsafe" not in r_missing.text.lower()


def test_mixed_input_arithmetic_and_reset_zero_llm_calls() -> None:
    cfg = load_config(env={})
    ai = _SpyOfflineAI()
    low_ram = MemorySnapshot(
        total_bytes=16 * 1024**3,
        available_bytes=int(1.48 * 1024**3),
        used_percent=90.7,
        status=MemoryStatus.CRITICAL,
    )
    assistant = JarvisAssistant(cfg, ai_provider=ai, memory_reader=lambda: low_ram)  # type: ignore[arg-type]

    assert assistant.handle_input("17 multiplied by 23").text == "391"
    assert assistant.handle_input("divided by 17").text == "23"
    assert ai.calls == 0

    assistant.forget_conversation()
    after_reset = assistant.handle_input("divided by 17")
    assert after_reset.mode == "utility"
    assert after_reset.error == "utility_error"
    assert "which number" in after_reset.text.lower()
    assert ai.calls == 0


def test_conversation_eval_zero_evaluated_is_null_not_zero_percent() -> None:
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import eval_conversation_live as ecl

    summary = ecl.build_summary(
        model="qwen3.5:4b",
        total_cases=10,
        case_results=[{"id": "C01", "status": "blocked", "reason": "resource_guard"}],
        ttfts=[],
    )
    assert summary["schema_version"] == "2.0"
    assert summary["scheduled"] == 10
    assert summary["attempted"] == 1
    assert summary["blocked"] == 1
    assert summary["unattempted"] == 9
    assert summary["answered"] == 0
    assert summary["evaluated"] == 0
    assert summary["accuracy"] is None
    assert summary["accuracy_display"] == "N/A"


def test_voice_scoring_wer_hand_computed_and_status_separation() -> None:
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import eval_voice_live as evl

    # Hand-computed WER example:
    # ref 1: "next tab please" (3 words), hyp 1: "next step please" (1 sub)
    # ref 2: "open chrome" (2 words), hyp 2: "" (2 deletions, blank counted as miss)
    # Total edits = 3, total ref words = 5 -> WER = 0.6000
    trials = [
        {
            "code": "P01",
            "take": 1,
            "expected_phrase": "Next tab please",
            "transcript": "Next step please",
            "expected_intent": "next_tab",
            "expected_target": None,
            "actual_intent": "clarification",
            "actual_target": None,
            "actionable": True,
            "negative": False,
            "stimulus_valid": True,
            "status": "missed",
        },
        {
            "code": "P04",
            "take": 3,
            "expected_phrase": "Open Chrome",
            "transcript": "",
            "expected_intent": "open_application",
            "expected_target": "chrome",
            "actual_intent": "clarification",
            "actual_target": None,
            "actionable": True,
            "negative": False,
            "stimulus_valid": True,
            "status": "blank",
        },
        {
            "code": "N01",
            "take": 1,
            "expected_phrase": "",
            "transcript": "hello",
            "expected_intent": "clarification",
            "expected_target": None,
            "actual_intent": "question",
            "actual_target": None,
            "actionable": False,
            "negative": True,
            "stimulus_valid": False,
            "status": "invalid_stimulus",
        },
    ]
    res = evl.score_trials(trials)
    assert res["wer"] == 0.6
    assert res["actionable_accuracy"] == "0/2"
    assert res["held_out_actionable_accuracy"] == "0/1"
    assert res["blank_count"] == 1
    assert res["invalid_stimuli"] == 1
