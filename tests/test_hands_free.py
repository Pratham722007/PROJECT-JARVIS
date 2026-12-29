"""Offline Phase 7 tests: wake phrase, capture, conversation, interruption, and safety."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from hands_free_fakes import SILENCE, SPEECH, WAKE, WEAK, FakeClock, Rig, ScriptedWake, frame
from jarvis.automation.targets import WindowIdentity
from jarvis.core.config import load_config
from jarvis.core.exceptions import ConfigError
from jarvis.core.types import AssistantReply
from jarvis.interfaces.cli import _handle_slash_command
from jarvis.runtime.phrases import SessionCommand, parse_session_command, strip_wake_phrase
from jarvis.runtime.state import ALLOWED, RuntimeState, StateMachine
from jarvis.speech.audio_processor import assess_audio_quality, raise_quiet_speech
from jarvis.speech.audio_stream import MicrophoneError, MicrophoneStream, StreamResampler
from jarvis.speech.vad import CaptureOutcome, CaptureSettings, UtteranceCapture, VoiceActivity
from jarvis.speech.wake import (
    FRAME_SAMPLES,
    LISTENING_SPEEDS,
    WakeWordDetector,
    _Pass,
    verify_model_file,
)
from test_automation import FakeWindowsAdapter

S = RuntimeState


def _feed(cap: UtteranceCapture, *parts: tuple[float, int]) -> CaptureOutcome:
    for kind, count in parts:
        for _ in range(count):
            out = cap.feed(frame(kind))
            if out is not CaptureOutcome.LISTENING:
                return out
    return CaptureOutcome.LISTENING


def _capture(**kwargs: Any) -> UtteranceCapture:
    from hands_free_fakes import ScriptedVoiceActivity

    return UtteranceCapture(ScriptedVoiceActivity(), CaptureSettings(**kwargs))


# --- Phrases -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("heard", "wanted"),
    [
        ("Hey Jarvis, what is my battery percentage?", "what is my battery percentage?"),
        ("Hey JARVIS open Calculator", "open Calculator"),
        ("Hey Jarvis, who is JARVIS in Iron Man?", "who is JARVIS in Iron Man?"),
        ("Hey, Jarvis.", ""),
        ("Page Jarvis, stop.", "stop."),
        ("Hey Jarvis. Hey Jarvis, stop.", "stop."),
    ],
)
def test_only_the_leading_wake_phrase_is_removed(heard: str, wanted: str) -> None:
    assert strip_wake_phrase(heard) == (True, wanted)


@pytest.mark.parametrize(
    "heard",
    ["Jarvis", "Jarvis is an AI assistant", "I am building Jarvis", "Hello Jarvis", "Okay Jarvis",
     "Wake up Jarvis", "Hey James", "Hey Travis", "Hey guys", "Hey"],
)
def test_other_phrases_are_not_the_wake_phrase(heard: str) -> None:
    assert strip_wake_phrase(heard, allow_lead_in=True) == (False, heard)


def test_session_phrases_match_whole_sentences_only() -> None:
    assert parse_session_command("Thank you, that's all.") is SessionCommand.END
    assert parse_session_command("Go to sleep") is SessionCommand.END
    assert parse_session_command("Stop listening for now") is SessionCommand.END
    assert parse_session_command("Stop talking!") is SessionCommand.STOP_SPEAKING
    assert parse_session_command("Pause listening") is SessionCommand.PAUSE
    assert parse_session_command("Mute the microphone") is SessionCommand.MUTE_MIC
    for text in ("How do I go to sleep faster?", "What does stand by mean", "Stop", "Cancel"):
        assert parse_session_command(text) is None


# --- Wake detector, capture, stream, states ----------------------------------------------------


def test_detector_fires_once_per_phrase_and_respects_cooldown() -> None:
    clock = FakeClock()
    det = WakeWordDetector(ScriptedWake(), cooldown_s=2.0, clock=clock)
    assert det.process(frame(WAKE)) is not None
    assert det.process(frame(WAKE)) is None  # Same utterance.
    det.process(frame(SILENCE))
    assert det.process(frame(WAKE)) is None  # Still cooling down.
    det.process(frame(SILENCE))
    clock.now += 2.1
    assert det.process(frame(WAKE)) is not None


def test_changed_or_missing_model_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "melspectrogram.onnx"
    assert "missing" in verify_model_file(path)
    path.write_bytes(b"not the model")
    assert "checksum" in verify_model_file(path)


def test_capture_keeps_pre_roll_and_ends_on_silence() -> None:
    cap = _capture(pre_roll_ms=400, end_silence_ms=800)
    cap.begin(timeout_s=7)
    assert _feed(cap, (SILENCE, 20), (SPEECH, 10), (SILENCE, 10)) is CaptureOutcome.COMPLETE
    frames = cap.take().size // FRAME_SAMPLES
    assert frames == 5 - 2 + 10 + 10  # Pre-roll holds 5 frames, two of them already speech.


def test_one_short_word_is_captured_but_a_click_is_not() -> None:
    cap = _capture()
    cap.begin(timeout_s=3)
    assert _feed(cap, (SPEECH, 3), (SILENCE, 10)) is CaptureOutcome.COMPLETE
    cap.begin(timeout_s=3)
    assert _feed(cap, (SPEECH, 1), (SILENCE, 60)) is CaptureOutcome.NO_SPEECH
    assert cap.take().size == 0


def test_speech_detector_is_warmed_up_with_the_audio_before_the_wake() -> None:
    cap = _capture()
    seen: list[float] = []
    cap.vad.speech_probability = lambda f: seen.append(float(f[0])) or 0.0
    cap.begin(timeout_s=1, lead_in=[frame(SPEECH), frame(WAKE)])
    assert len(seen) == 2 and cap.speech_ms == 0


def test_capture_is_bounded() -> None:
    cap = _capture(max_command_s=4.0)
    cap.begin(timeout_s=3)
    assert _feed(cap, (SPEECH, 1000)) is CaptureOutcome.TOO_LONG
    assert cap.take().size == 0


def test_streaming_resampler_keeps_length_and_tone() -> None:
    t = np.arange(48000) / 48000
    tone = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    res = StreamResampler(48000)
    out = np.concatenate([res.feed(c) for c in np.array_split(tone, 97)])
    assert abs(out.size - 16000) <= 2
    spectrum = np.abs(np.fft.rfft(out[1000:9000]))
    assert abs(np.argmax(spectrum) * 16000 / 8000 - 440) <= 2
    assert np.abs(np.diff(out[200:])).max() < 0.2  # No jumps where chunks join.


def _mic(resolve: Any = None, **kwargs: Any) -> tuple[MicrophoneStream, dict[str, Any]]:
    seen: dict[str, Any] = {}

    class _Stream:
        def start(self) -> None:
            seen["started"] = True

        def stop(self) -> None:
            seen["stopped"] = True

        def close(self) -> None:
            seen["closed"] = True

    def _factory(**kw: Any) -> Any:
        seen.update(kw)
        return _Stream()

    info = SimpleNamespace(index=7, name="Desk mic", default_sample_rate=48000)
    fmt = SimpleNamespace(valid=True, sample_rate_hz=16000, channels=1, detail="")
    mic = MicrophoneStream(
        stream_factory=_factory, resolve_fn=resolve or (lambda _d: (info, "")),
        format_fn=lambda *_a, **_k: fmt, **kwargs,
    )
    return mic, seen


def test_microphone_queue_is_bounded_and_closing_releases_the_device() -> None:
    mic, seen = _mic()
    mic.open()
    for _ in range(500):
        seen["callback"](np.zeros((160, 1), dtype=np.float32), 160, None, None)
    assert mic.dropped_chunks == 300
    assert mic.read_frame().size == FRAME_SAMPLES
    mic.close()
    assert seen["stopped"] and seen["closed"] and not mic.is_open
    assert mic.read_frame() is None


def test_missing_or_stalled_microphone_is_reported() -> None:
    mic, _ = _mic(resolve=lambda _d: (None, "No microphone found."))
    with pytest.raises(MicrophoneError, match="No microphone"):
        mic.open()
    clock = FakeClock()
    mic, seen = _mic(clock=clock, stall_seconds=3.0)
    mic.open()
    clock.now += 5
    with pytest.raises(MicrophoneError, match="stopped sending"):
        mic.read_frame(timeout_s=0.01)
    assert seen["closed"]


def test_state_machine_refuses_invalid_changes() -> None:
    assert set(ALLOWED) == set(RuntimeState)
    machine = StateMachine()
    assert not machine.move(S.EXECUTING) and machine.state is S.STOPPED
    assert machine.move(S.STARTING) and machine.move(S.STANDBY)
    assert not machine.move(S.THINKING) and machine.state is S.STANDBY


# --- Conversations -----------------------------------------------------------------------------


def test_wake_phrase_alone_is_acknowledged_then_the_request_is_answered() -> None:
    rig = Rig().start()
    rig.hear((SPEECH, 500), (WAKE, 80), (SILENCE, 900))
    assert rig.voice.said == ["Yes, sir?"]
    assert rig.runtime.state is S.LISTENING and rig.stt.calls == 0
    rig.ask("What is 17 multiplied by 23?")
    assert rig.lines[-1] == ("JARVIS", "391")
    assert rig.runtime.state is S.FOLLOW_UP


def test_request_in_one_breath_is_answered_without_an_acknowledgement() -> None:
    rig = Rig().start()
    rig.wake_and_ask("Hey Jarvis, what is 17 multiplied by 23?")
    assert rig.lines == [("You", "what is 17 multiplied by 23?"), ("JARVIS", "391")]
    assert "Yes, sir?" not in rig.voice.said
    assert rig.states[-6:] == [
        "WAKE_DETECTED", "TRANSCRIBING", "ROUTING", "THINKING", "SPEAKING", "FOLLOW_UP"
    ]


def test_follow_up_uses_context_then_a_new_session_forgets_it() -> None:
    rig = Rig().start()
    rig.wake_and_ask("Hey Jarvis, what is 17 multiplied by 23?")
    rig.ask("Divide that by seventeen.")
    assert rig.lines[-1] == ("JARVIS", "23")
    rig.ask("That's all.")
    assert rig.voice.said[-1] == "Understood, sir."
    assert rig.runtime.state is S.STANDBY
    assert not rig.session.assistant.memory.exchanges
    assert rig.ai.calls == 0


def test_silence_ends_the_conversation_and_jarvis_says_so() -> None:
    """The owner thought JARVIS had stopped working: it went back to standby without a word."""
    rig = Rig().start()
    rig.wake_and_ask("Hey Jarvis, what is 17 multiplied by 23?")
    rig.hear((SILENCE, 55000))
    assert rig.runtime.state is S.FOLLOW_UP
    rig.hear((SILENCE, 6000))
    assert rig.runtime.state is S.STANDBY and rig.stt.calls == 1
    assert rig.voice.said[-1] == "Standing by, sir."
    assert rig.lines[-1] == ("JARVIS", 'Standing by. Say "Hey JARVIS" when you need me.')
    rig.wake_and_ask("Hey Jarvis, what is 2 plus 2?")
    assert rig.lines[-1] == ("JARVIS", "4")


def test_no_request_after_the_wake_phrase_is_only_shown_not_spoken() -> None:
    rig = Rig().start()
    rig.stt.texts.append("Hey Jarvis.")
    rig.hear((SPEECH, 500), (WAKE, 80), (SILENCE, 2000))
    rig.hear((SILENCE, 9000))
    assert rig.runtime.state is S.STANDBY and rig.voice.said == ["Yes, sir?"]
    assert "Standing by" in rig.lines[-1][1]


def test_a_video_that_keeps_talking_ends_the_conversation() -> None:
    rig = Rig().start()
    rig.wake_and_ask("Hey Jarvis, what is 17 multiplied by 23?")
    for _ in range(2):
        rig.hear((SPEECH, 15500), (SILENCE, 400))
    assert rig.runtime.state is S.STANDBY and rig.stt.calls == 1
    assert rig.voice.said[-2:] == ["That was too long for me, sir.", "Standing by, sir."]


def test_twenty_five_requests_in_a_row_are_all_answered() -> None:
    rig = Rig().start()
    rig.wake_and_ask("Hey Jarvis, what is 1 plus 1?")
    for n in range(2, 26):
        rig.ask(f"What is {n} plus 1?")
        assert rig.lines[-1] == ("JARVIS", str(n + 1)) and rig.runtime.state is S.FOLLOW_UP


@pytest.mark.parametrize("heard", ["Hello Jarvis, open Calculator", "I am building Jarvis"])
def test_transcript_without_the_wake_phrase_is_ignored(heard: str) -> None:
    rig = Rig().start()
    rig.wake_and_ask(heard)
    assert rig.runtime.state is S.STANDBY
    assert rig.runtime.counts["ignored"] == 1 and rig.runtime.counts["turns"] == 0
    assert rig.voice.said == []


def test_garbled_wake_phrase_asks_again_instead_of_guessing() -> None:
    rig = Rig().start()
    rig.wake_and_ask("Page of this, open calculator.")
    assert rig.voice.said == ["Yes, sir?"] and rig.runtime.state is S.LISTENING
    assert rig.runtime.counts["turns"] == 0


def test_speech_without_the_wake_phrase_is_never_transcribed() -> None:
    rig = Rig().start()
    rig.hear((SPEECH, 5000), (SILENCE, 2000))
    assert rig.stt.calls == 0 and rig.runtime.state is S.STANDBY


def test_repeated_unclear_speech_returns_to_standby() -> None:
    rig = Rig().start()
    rig.wake_and_ask("")
    assert "didn't catch" in rig.voice.said[-1]
    rig.ask("")
    assert rig.runtime.state is S.STANDBY


def test_turn_limit_ends_the_session() -> None:
    def _one_turn(cfg: Any) -> Any:
        return replace(cfg, conversation_session=replace(cfg.conversation_session, max_turns=1))

    rig = Rig(change=_one_turn).start()
    rig.wake_and_ask("Hey Jarvis, what is 17 multiplied by 23?")
    assert rig.runtime.state is S.STANDBY and rig.voice.said[-1] == "Standing by, sir."


# --- Interruption and self-hearing -------------------------------------------------------------


def test_own_speech_cannot_wake_or_ask() -> None:
    rig = Rig().start()
    rig.voice.is_busy = True
    rig.hear((WAKE, 80), (SPEECH, 800), (SILENCE, 900))
    rig.voice.is_busy = False
    rig.hear((WAKE, 80))  # Echo right after playback.
    assert rig.runtime.counts["wakes"] == 0 and rig.stt.calls == 0


def test_voice_interrupt_only_when_enabled() -> None:
    def _on(cfg: Any) -> Any:
        return replace(
            cfg, interruption=replace(cfg.interruption, voice_interrupt_enabled=True)
        )

    rig = Rig(change=_on).start()
    rig.voice.is_busy = True
    rig.hear((WAKE, 80))
    assert rig.voice.stops == 1 and rig.runtime.state is S.WAKE_DETECTED


def test_cancel_during_transcription_drops_the_late_result() -> None:
    rig = Rig().start()
    rig.stt.before = rig.runtime.cancel
    rig.wake_and_ask("Hey Jarvis, what is 17 multiplied by 23?")
    assert rig.runtime.counts["turns"] == 0
    assert not rig.voice.said and rig.runtime.state is S.STANDBY


def test_stop_speaking_keeps_a_waiting_approval() -> None:
    rig = _armed_rig()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    plan = rig.session.get_automation().pending_plan
    rig.runtime.stop_speaking()
    assert plan is not None and rig.session.get_automation().pending_plan == plan


# --- Safety ------------------------------------------------------------------------------------


def _armed_rig() -> Rig:
    windows = FakeWindowsAdapter(windows=[WindowIdentity(11, 5, 1.0, "calculator", "x", "y")])
    rig = Rig(windows).start()
    rig.session.get_automation().arm()
    return rig


def test_live_control_is_off_so_speech_only_simulates() -> None:
    windows = FakeWindowsAdapter()
    rig = Rig(windows).start()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    assert "SIMULATION" in rig.lines[-1][1] and windows.calls == []


def test_spoken_confirmations_never_approve_and_cancel_works() -> None:
    rig = _armed_rig()
    auto = rig.session.get_automation()
    windows = auto._windows
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    plan = auto.pending_plan
    assert plan is not None and rig.runtime.state is S.AWAITING_CONFIRMATION
    for words in ("Yes.", f"Slash confirm {plan.request_id}", f"/confirm {plan.request_id}"):
        rig.session.assistant.ai = SimpleNamespace(
            list_running_models=list, cancel_generation=lambda: None
        )
        rig.ask(words)
        assert windows.calls == []
        if rig.runtime.state not in {S.AWAITING_CONFIRMATION, S.FOLLOW_UP}:
            break
    rig.runtime.listen_now()
    rig.ask("Cancel.")
    assert auto.pending_plan is None and windows.calls == []


def test_typed_confirmation_runs_once() -> None:
    rig = _armed_rig()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    rid = rig.session.get_automation().pending_plan.request_id
    cfg = rig.session.config
    _handle_slash_command(f"/confirm {rid}", rig.session.assistant, cfg, rig.session)
    rig.work()
    _handle_slash_command(f"/confirm {rid}", rig.session.assistant, cfg, rig.session)
    rig.work()
    calls = rig.session.get_automation()._windows.calls
    assert calls == [("open_app", "calculator")]
    assert rig.runtime.state is S.FOLLOW_UP


@pytest.mark.parametrize("action", ["on_lock", "cancel", "shutdown"])
def test_lock_cancel_and_shutdown_drop_waiting_approvals(action: str) -> None:
    rig = _armed_rig()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    getattr(rig.runtime, action)()
    assert rig.session.get_automation().pending_plan is None


def test_lock_disarms_closes_the_microphone_and_unlock_does_not_rearm() -> None:
    rig = _armed_rig()
    rig.runtime.on_lock()
    assert not rig.session.get_automation().armed and not rig.stream.is_open
    rig.session.say("private")
    assert "private" not in rig.voice.said
    assert rig.runtime.resume() == "Unlock Windows first."
    rig.runtime.on_unlock()
    assert rig.runtime.state is S.STANDBY and rig.stream.is_open
    assert not rig.session.get_automation().armed


def test_mute_survives_lock_and_only_the_owner_unmutes() -> None:
    rig = Rig().start()
    rig.runtime.mute()
    assert rig.runtime.state is S.MUTED and not rig.stream.is_open
    rig.runtime.on_lock()
    rig.runtime.on_unlock()
    rig.runtime.step()
    assert rig.runtime.state is S.MUTED and not rig.stream.is_open
    assert "Unmute" in rig.runtime.listen_now()
    rig.runtime.resume()
    assert rig.runtime.state is S.STANDBY and rig.stream.is_open


def test_spoken_mute_closes_the_microphone() -> None:
    rig = Rig().start()
    rig.wake_and_ask("Hey Jarvis, mute the microphone.")
    assert rig.runtime.state is S.MUTED and not rig.stream.is_open
    assert "until you unmute" in rig.voice.said[-1]


# --- Life cycle --------------------------------------------------------------------------------


def test_lost_microphone_is_retried_until_it_returns() -> None:
    rig = Rig().start()
    rig.stream.problem = "The microphone stopped sending audio."
    rig.runtime.step()
    assert rig.runtime.state is S.ERROR and "stopped sending" in rig.runtime.status_text()
    rig.stream.problem = ""
    rig.clock.now += 3
    rig.runtime.step()
    assert rig.runtime.state is S.STANDBY and rig.stream.is_open


def test_missing_wake_model_leaves_typed_mode_working() -> None:
    rig = Rig(wake_ready=False)
    ok, message = rig.runtime.start(threads=False)
    assert not ok and "missing" in message
    assert rig.runtime.state is S.STOPPED and rig.session.runtime is None
    assert rig.session.assistant.handle_input("What is 2 plus 2?").text == "4"


def test_real_threads_start_and_stop_cleanly() -> None:
    rig = Rig()
    assert rig.runtime.start()[0]
    assert rig.runtime.start()[1] == "Hands-free listening is already on."
    rig.runtime.shutdown()
    rig.runtime.shutdown()
    assert rig.runtime.state is S.STOPPED and not rig.stream.is_open
    assert not [t for t in threading.enumerate() if t.name in {"jarvis-audio", "jarvis-work"}]


def test_default_settings_are_off_and_bad_values_are_refused(tmp_path: Path) -> None:
    cfg = load_config()
    assert not cfg.wake_word.enabled and not cfg.interruption.voice_interrupt_enabled
    text = (cfg.project_root / "config" / "default.toml").read_text(encoding="utf-8")
    for old, new in (
        ('keyword = "Hey JARVIS"', 'keyword = "Computer"'),
        ("end_silence_ms = 800", "end_silence_ms = 5"),
        ('acknowledgement = "spoken"', 'acknowledgement = "loud"'),
    ):
        path = tmp_path / "bad.toml"
        path.write_text(text.replace(old, new), encoding="utf-8")
        with pytest.raises(ConfigError):
            load_config(path)


# --- Cases named in the Phase 7 plan -------------------------------------------------------------


@pytest.mark.parametrize("busy", [S.LISTENING, S.THINKING, S.SPEAKING], ids=lambda s: s.value)
def test_cancel_in_every_busy_state_returns_to_standby(busy: RuntimeState) -> None:
    rig = Rig().start()
    rig.runtime.listen_now()
    turn = rig.runtime.turn
    if busy is not S.LISTENING:
        rig.runtime.machine.move(S.TRANSCRIBING)
        rig.runtime.machine.move(S.ROUTING)
        assert rig.runtime.machine.move(busy)
    rig.runtime.cancel()
    assert rig.runtime.state is S.STANDBY and rig.runtime.turn > turn


def test_no_audio_is_left_on_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import tempfile

    from jarvis.speech.whisper_engine import WhisperCppEngine

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    seen: list[int] = []

    class _Process:
        returncode = 0

        def poll(self) -> int:
            seen.append(len(list(tmp_path.glob("*"))))
            return 0

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            return b"", b""

    cfg = load_config()
    engine = WhisperCppEngine(
        cfg.speech, cfg.project_root, popen_factory=lambda *_a, **_k: _Process()
    )
    engine.transcribe_pcm(b"\x00\x01" * 16000, language="en")
    assert max(seen) > 0  # A private file existed while Whisper ran...
    assert not list(tmp_path.iterdir()) and not cfg.privacy.store_audio


def test_low_memory_is_explained_and_utilities_still_work() -> None:
    rig = Rig().start()
    rig.session.assistant.handle_input = lambda text, **_k: AssistantReply(
        text="Not enough free RAM.", source="policy", mode="chat", error="resource_guard"
    )
    rig.wake_and_ask("Hey Jarvis, explain gravity.")
    assert "enough free memory" in rig.voice.said[-1]


def test_spoken_stop_turns_live_control_off() -> None:
    rig = _armed_rig()
    rig.wake_and_ask("Hey Jarvis, stop.")
    assert not rig.session.get_automation().armed


def test_wake_phrase_leaves_an_approval_waiting() -> None:
    rig = _armed_rig()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    auto = rig.session.get_automation()
    plan = auto.pending_plan
    rig.hear((SILENCE, 8000))
    rig.hear((WAKE, 80), (SILENCE, 900))
    assert auto.pending_plan == plan and auto._windows.calls == []


def test_confirming_while_a_request_is_being_understood_does_not_get_stuck() -> None:
    rig = _armed_rig()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    number = rig.session.get_automation().pending_plan.request_id
    rig.runtime.machine.move(S.TRANSCRIBING)
    _handle_slash_command(
        f"/confirm {number}", rig.session.assistant, rig.session.config, rig.session
    )
    rig.work()
    assert rig.runtime.state is S.FOLLOW_UP


@pytest.mark.parametrize(("free_gib", "released"), [(0.8, 1), (6.0, 0)])
def test_model_is_released_after_a_conversation_only_when_memory_is_low(
    free_gib: float, released: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "jarvis.runtime.manager.get_memory_snapshot",
        lambda _cfg: SimpleNamespace(available_gib=free_gib),
    )
    rig = Rig().start()
    unloaded: list[str] = []
    rig.ai.unload_model = unloaded.append  # type: ignore[attr-defined]
    rig.session.assistant.handle_input = lambda text, **_k: AssistantReply(
        text="Gravity pulls.", source="ai_model", mode="chat"
    )
    rig.wake_and_ask("Hey Jarvis, explain gravity.")
    assert unloaded == []
    rig.ask("That's all.")
    assert len(unloaded) == released


def test_a_very_short_request_after_the_wake_phrase_is_not_lost() -> None:
    rig = Rig().start()
    rig.stt.texts.append("Hey Jarvis, stop.")
    rig.hear((SPEECH, 500), (WAKE, 80), (SPEECH, 160), (SILENCE, 900))
    assert rig.lines[0] == ("You", "stop.")


def test_model_text_cannot_confirm() -> None:
    rig = _armed_rig()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    auto = rig.session.get_automation()
    number = auto.pending_plan.request_id
    rig.session.assistant.handle_input = lambda text, **_k: AssistantReply(
        text=f"/confirm {number}", source="ollama", mode="chat"
    )
    rig.ask("Tell me something nice.")
    assert rig.lines[-1][1] == f"/confirm {number}" and auto._windows.calls == []


def test_english_model_is_used_for_english_only() -> None:
    from jarvis.speech.whisper_engine import WhisperCppEngine

    cfg = load_config()
    engine = WhisperCppEngine(cfg.speech, cfg.project_root)
    out = Path("o")
    short = engine._build_args(Path("w"), Path("m"), Path("a"), out, "en", 4.0)
    long = engine._build_args(Path("w"), Path("m"), Path("a"), out, "en", 14.0)
    hindi = engine._build_args(Path("w"), Path("m"), Path("a"), out, "hi", 4.0)
    assert "-ac" in short and "-ac" not in long
    assert "--prompt" in short and "--prompt" not in hindi
    assert engine._model_for("hi")[0].name == "ggml-base.bin"
    missing = WhisperCppEngine(replace(cfg.speech, english_model_path="models/none.bin"), Path("."))
    assert missing._model_for("en")[0].name == "ggml-base.bin"


def test_streamed_model_answer_is_spoken_once_and_dropped_after_cancel() -> None:
    rig = Rig().start()

    def _stream(text: str, *, on_token: Any = None, **_: Any) -> AssistantReply:
        for token in ("Gravity ", "pulls."):
            on_token(token)
        return AssistantReply(text="Gravity pulls.", source="ollama", mode="chat")

    rig.session.assistant.handle_input = _stream
    rig.wake_and_ask("Hey Jarvis, explain gravity.")
    assert rig.voice.said == ["Gravity ", "pulls."] and rig.runtime.state is S.FOLLOW_UP

    def _cancelled(text: str, *, on_token: Any = None, **_: Any) -> AssistantReply:
        on_token("Late ")
        rig.runtime.stop_speaking()
        on_token("words")
        return AssistantReply(text="Late words", source="ollama", mode="chat")

    rig.session.assistant.handle_input = _cancelled
    rig.ask("Explain that more simply.")
    assert rig.voice.said[-1] == "Late " and rig.runtime.state is S.FOLLOW_UP


class _Scores(VoiceActivity):
    """Returns prepared voice scores, one per frame."""

    def __init__(self, scores: list[float]) -> None:
        self.scores = scores

    def speech_probability(self, frame: Any) -> float:
        return self.scores.pop(0)

    def reset(self) -> None:
        return None


def _outcome_of(lead: list[float] | None, frames: list[tuple[float, float]]) -> CaptureOutcome:
    """Feed (voice score, loudness) frames and return the last outcome."""
    lead_in = None if lead is None else [np.full(1280, v, dtype=np.float32) for v in lead]
    scores = [0.0] * len(lead or []) + [score for score, _ in frames]
    capture = UtteranceCapture(_Scores(scores), CaptureSettings())
    capture.begin(timeout_s=0.7, lead_in=lead_in)
    outcome = CaptureOutcome.LISTENING
    for _, loudness in frames:
        outcome = capture.feed(np.full(1280, loudness, dtype=np.float32))
        if outcome is not CaptureOutcome.LISTENING:
            break
    return outcome


def test_faint_request_after_the_wake_phrase_counts_but_noise_does_not() -> None:
    quiet = [(0.02, 0.004)] * 14
    faint_voice = [(0.2, 0.012)] * 5
    typing = [(0.02, 0.03)] * 5
    steady_fan = [(0.2, 0.004)] * 5
    assert _outcome_of([0.004] * 6, faint_voice + quiet) is CaptureOutcome.COMPLETE
    assert _outcome_of([0.004] * 6, typing + quiet) is CaptureOutcome.NO_SPEECH
    assert _outcome_of([0.004] * 6, steady_fan + quiet) is CaptureOutcome.NO_SPEECH
    # Without the wake phrase just before it, a faint sound never starts a request.
    assert _outcome_of(None, faint_voice + quiet) is CaptureOutcome.NO_SPEECH


def test_an_unsure_stretch_inside_a_sentence_does_not_end_it() -> None:
    sentence = [(0.9, 0.02)] * 3 + [(0.4, 0.02)] * 12
    assert _outcome_of(None, sentence) is CaptureOutcome.LISTENING


# --- Weak matches: the owner's voice scored far below the usual limit (2026-12-29) ------------


def _weak_call(rig: Rig, transcript: str, *, more: int = 0) -> None:
    rig.stt.texts.append(transcript)
    rig.hear((SILENCE, 1000), (SPEECH, 400), (WEAK, 80), (SPEECH, 300 + more), (SILENCE, 1000))


def test_weak_match_is_answered_once_the_words_confirm_it() -> None:
    rig = Rig().start()
    _weak_call(rig, "Hey Jarvis.")
    assert rig.voice.said == ["Yes, sir?"] and rig.runtime.state is S.LISTENING
    assert rig.runtime.counts["wakes"] == 1

    rig = Rig().start()
    _weak_call(rig, "Here Jarvis, what is 2 plus 2?", more=1000)
    assert "4" in rig.voice.said[0] and rig.runtime.counts["turns"] == 1


@pytest.mark.parametrize("heard", ["Please open the window.", "Hello Jarvis.", "Page of this.", ""])
def test_weak_match_that_is_other_speech_stays_silent_and_leaves_no_trace(heard: str) -> None:
    rig = Rig().start()
    _weak_call(rig, heard)
    assert rig.stt.calls == 1 and rig.runtime.state is S.STANDBY
    assert rig.voice.said == [] and rig.lines == [] and rig.session.last_voice is None
    assert rig.runtime.counts["wakes"] == 0 and rig.runtime._unsure_audio == []
    assert not rig.runtime._held


def test_long_ordinary_speech_after_a_weak_match_is_dropped_unheard() -> None:
    rig = Rig().start()
    rig.hear((SILENCE, 500), (WEAK, 80), (SPEECH, 20000), (SILENCE, 1000))
    assert rig.stt.calls == 0 and rig.voice.said == [] and rig.runtime.state is S.STANDBY


def test_weak_match_that_becomes_clear_needs_no_check() -> None:
    rig = Rig().start()
    rig.hear((SILENCE, 400), (SPEECH, 300), (WEAK, 80), (WAKE, 80), (SILENCE, 900))
    assert rig.voice.said == ["Yes, sir?"] and rig.stt.calls == 0
    assert rig.runtime.counts["wakes"] == 1 and rig.runtime.counts["checked"] == 0


def test_clear_call_during_other_speech_starts_afresh() -> None:
    rig = Rig().start()
    rig.stt.texts.append("Hey Jarvis, what is 2 plus 2?")
    rig.hear((SILENCE, 400), (WEAK, 80), (SPEECH, 5000), (WAKE, 80), (SPEECH, 1000), (SILENCE, 900))
    assert "4" in rig.voice.said[0] and rig.stt.calls == 1


def _while_checking(rig: Rig, *parts: tuple[float, int]) -> None:
    """Sound that arrives while speech recognition is busy with the first check."""

    def _sound() -> None:
        rig.stt.before = None
        for kind, ms in parts:
            for _ in range(ms // 80):
                rig.runtime.on_frame(frame(kind))

    rig.stt.before = _sound


def test_a_call_during_a_check_is_not_lost() -> None:
    rig = Rig().start()
    _while_checking(rig, (SILENCE, 400), (SPEECH, 400), (WEAK, 80), (SPEECH, 240), (SILENCE, 1000))
    rig.stt.texts = ["Something else.", "Hey Jarvis."]
    rig.hear((SILENCE, 400), (WEAK, 80), (SPEECH, 400), (SILENCE, 1000))
    assert rig.stt.calls == 2 and rig.voice.said == ["Yes, sir?"]


@pytest.mark.parametrize("tail_ms", [80, 1000])
def test_request_after_a_pause_is_used_without_asking(tail_ms: int) -> None:
    rig = Rig().start()
    _while_checking(rig, (SILENCE, 400), (SPEECH, 800), (SILENCE, tail_ms))
    rig.stt.texts = ["Hey Jarvis.", "What is 2 plus 2?"]
    rig.hear((SILENCE, 400), (WEAK, 80), (SPEECH, 400), (SILENCE, 1000))
    rig.hear((SILENCE, 1000))
    assert len(rig.voice.said) == 1 and "4" in rig.voice.said[0]


def test_ordinary_talk_cannot_keep_speech_recognition_running() -> None:
    rig = Rig().start()
    for _ in range(12):
        _weak_call(rig, "Just talking.")
    assert rig.stt.calls == 6
    rig.stt.texts.clear()
    rig.hear((SILENCE, 60000))
    _weak_call(rig, "Hey Jarvis.")
    assert rig.voice.said == ["Yes, sir?"]


def test_weak_match_never_interrupts_an_answer_or_counts_without_the_check() -> None:
    rig = Rig().start()
    rig.runtime.machine.move(S.WAKE_DETECTED)
    rig.runtime.machine.move(S.TRANSCRIBING)
    rig.hear((WEAK, 400))
    assert rig.runtime.counts["interruptions"] == 0 and rig.runtime.state is S.TRANSCRIBING

    rig = Rig(change=lambda c: replace(c, wake_word=replace(c.wake_word, verify_phrase=False)))
    _weak_call(rig.start(), "Hey Jarvis.")
    assert rig.stt.calls == 0 and rig.runtime.state is S.STANDBY


def test_cancelling_during_a_check_erases_the_held_sound() -> None:
    rig = Rig().start()

    def _cancel() -> None:
        rig.runtime.on_frame(frame(SPEECH))
        rig.runtime.pause()

    rig.stt.before = _cancel
    _weak_call(rig, "Hey Jarvis.")
    assert not rig.runtime._held and rig.runtime._unsure_audio == [] and rig.voice.said == []


def test_status_shows_whether_the_microphone_hears_anything() -> None:
    rig = Rig().start()
    rig.hear((SILENCE, 800))
    assert "almost silent" in rig.runtime.status_text()
    rig.hear((SPEECH, 80))
    text = rig.runtime.status_text()
    assert "loudest sound 10.0%" in text and "almost silent" not in text


def test_each_listening_speed_gets_the_right_amount_of_audio() -> None:
    for speed in LISTENING_SPEEDS:
        one = _Pass(speed)
        got = sum(len(one.frames(frame(SPEECH))) for _ in range(100))
        assert abs(got - 100 / speed) <= 2


def test_quiet_speech_is_raised_but_silence_and_normal_speech_are_not() -> None:
    tone = np.sin(np.arange(16000) / 5).astype(np.float32)
    quiet = raise_quiet_speech(tone * 0.004)
    assert assess_audio_quality(quiet, 16000).valid
    assert not assess_audio_quality(tone * 0.004, 16000).valid
    assert not assess_audio_quality(raise_quiet_speech(tone * 0.0003), 16000).valid
    assert np.array_equal(raise_quiet_speech(tone * 0.3), tone * 0.3)


def test_weak_match_in_steady_room_noise_is_not_checked() -> None:
    rig = Rig().start()
    rig.hear((WEAK, 5000), (SILENCE, 1000))  # The same level all the time: a fan, not a voice.
    assert rig.runtime.counts["checked"] == 0 and rig.stt.calls == 0
