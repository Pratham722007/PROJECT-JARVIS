"""Phase 3 integration tests: low-RAM utilities, context flow, races, truncation, cue order."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from typing import Any

import numpy as np
import pytest

from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import load_config
from jarvis.core.types import (
    ChatMessage,
    ChatResponse,
    MemorySnapshot,
    MemoryStatus,
    OllamaTiming,
)
from jarvis.interfaces.cli import _CliSessionState, _handle_slash_command
from jarvis.speech.recorder import AudioRecorder


class _CapturingAI:
    def __init__(self, reply_text: str = "Answer.", done_reason: str = "stop") -> None:
        self.calls = 0
        self.seen_messages: list[list[ChatMessage]] = []
        self.reply_text = reply_text
        self.done_reason = done_reason
        self.online = True

    def is_available(self) -> bool:
        return self.online

    def get_version(self) -> str:
        return "0.40.26"

    def list_models(self) -> list[object]:
        return []

    def list_running_models(self) -> list[object]:
        return []

    def model_exists(self, model_name: str) -> bool:
        return True

    def cancel_generation(self) -> None:
        return None

    def unload_model(self, model_name: str | None = None) -> bool:
        return True

    def chat(self, messages: list[ChatMessage], **_: Any) -> ChatResponse:
        self.calls += 1
        self.seen_messages.append(list(messages))
        return ChatResponse(
            content=self.reply_text,
            model="qwen3.5:4b",
            done_reason=self.done_reason,
            timing=OllamaTiming(prompt_eval_count=42),
        )

    def stream_chat(
        self,
        messages: list[ChatMessage],
        on_token: Any = None,
        **_: Any,
    ) -> ChatResponse:
        self.calls += 1
        self.seen_messages.append(list(messages))
        if on_token is not None and self.reply_text:
            on_token(self.reply_text)
        return ChatResponse(
            content=self.reply_text,
            model="qwen3.5:4b",
            done_reason=self.done_reason,
            timing=OllamaTiming(prompt_eval_count=42),
        )


def _ram_gib(gib: float) -> MemorySnapshot:
    avail = int(gib * 1024**3)
    status = (
        MemoryStatus.NORMAL
        if gib >= 5.0
        else MemoryStatus.MONITOR
        if gib >= 4.0
        else MemoryStatus.WARNING
        if gib >= 2.0
        else MemoryStatus.CRITICAL
    )
    return MemorySnapshot(
        total_bytes=16 * 1024**3,
        available_bytes=avail,
        used_percent=round((1 - gib / 16.0) * 100, 1),
        status=status,
    )


@pytest.mark.parametrize(("small", "free_gib"), [("", 3.56), ("tiny", 2.9)])
def test_arithmetic_succeeds_when_memory_is_low_and_ollama_offline_zero_llm_calls(
    small: str, free_gib: float
) -> None:
    base = load_config(env={})
    cfg = replace(base, ollama=replace(base.ollama, small_model=small))
    ai = _CapturingAI()
    ai.online = False
    assistant = JarvisAssistant(
        cfg,
        ai_provider=ai,  # type: ignore[arg-type]
        memory_reader=lambda: _ram_gib(free_gib),
    )

    r1 = assistant.handle_input("What is 17 multiplied by 23?")
    assert r1.text == "391"
    assert r1.mode == "utility"
    assert ai.calls == 0

    r2 = assistant.handle_input("Divide that by 17")
    assert r2.text == "23"
    assert ai.calls == 0

    # An open question is blocked and not added to history: under 4 GiB without a small model,
    # under 3 GiB with one.
    ai.online = True
    r3 = assistant.handle_input("Who was Albert Einstein?")
    assert r3.error == "resource_guard"
    assert assistant.memory.exchanges == ()
    assert ai.calls == 0


def test_multi_turn_history_truncation_and_forget_isolation() -> None:
    cfg = load_config(env={})
    ai = _CapturingAI("Albert Einstein was born on 14 March 1879.")
    assistant = JarvisAssistant(
        cfg,
        ai_provider=ai,  # type: ignore[arg-type]
        memory_reader=lambda: _ram_gib(6.0),
    )

    assistant.handle_input("Who was Albert Einstein?")
    assistant.handle_input("When was he born?")
    assert len(ai.seen_messages) == 2
    # Second request MUST include prior user+assistant turns in order.
    second_roles = [m.role for m in ai.seen_messages[1]]
    assert second_roles == ["system", "user", "assistant", "user"]

    # Truncated response must NOT be committed to history.
    ai.done_reason = "length"
    r_trunc = assistant.handle_input("Write a long essay")
    assert r_trunc.error == "truncated"
    assert len(assistant.memory.exchanges) == 2

    # /forget clears memory so next turn sees zero previous exchanges.
    ai.done_reason = "stop"
    assistant.forget_conversation()
    assistant.handle_input("When was he born?")
    assert [m.role for m in ai.seen_messages[-1]] == ["system", "user"]


def test_cli_history_context_clear_forget_and_voice_text_preserve_session() -> None:
    cfg = load_config(env={})
    ai = _CapturingAI("Blue.")
    assistant = JarvisAssistant(
        cfg,
        ai_provider=ai,  # type: ignore[arg-type]
        memory_reader=lambda: _ram_gib(6.0),
    )
    session = _CliSessionState(cfg, assistant)
    assistant.handle_input("In my story, Mira owns a blue bicycle.")

    _, hist_msg = _handle_slash_command("/history", assistant, cfg, session)
    assert "Mira" in hist_msg

    _, ctx_msg = _handle_slash_command("/context", assistant, cfg, session)
    assert "2048" in ctx_msg and "estimate" in ctx_msg

    # Switching /voice <-> /text MUST preserve retained session memory.
    _handle_slash_command("/voice", assistant, cfg, session)
    _handle_slash_command("/text", assistant, cfg, session)
    assert len(assistant.memory.exchanges) == 1

    # /clear states memory is unchanged; /forget removes it.
    _, clr_msg = _handle_slash_command("/clear", assistant, cfg, session)
    assert "unchanged" in clr_msg.lower()
    assert len(assistant.memory.exchanges) == 1

    _handle_slash_command("/forget", assistant, cfg, session)
    assert assistant.memory.exchanges == ()


def test_ready_cue_fires_only_after_first_captured_frame() -> None:
    events: list[str] = []

    class _DelayedStream:
        def __init__(self, callback: Any, rate: int) -> None:
            self.callback = callback
            self.rate = rate
            self._thread: threading.Thread | None = None

        def start(self) -> None:
            def _push() -> None:
                time.sleep(0.06)
                events.append("first_frame_sent")
                chunk = 0.2 * np.ones((int(self.rate * 0.2), 1), dtype=np.float32)
                self.callback(chunk, chunk.shape[0], None, None)

            self._thread = threading.Thread(target=_push, daemon=True)
            self._thread.start()

        def stop(self) -> None:
            if self._thread:
                self._thread.join(timeout=1.0)

        def close(self) -> None:
            return None

    rec = AudioRecorder(
        stream_factory=lambda **kw: _DelayedStream(kw["callback"], kw["sample_rate_hz"])
    )
    stop_ev = threading.Event()
    threading.Timer(0.18, stop_ev.set).start()
    res = rec.record_until_stopped(
        capture_sample_rate_hz=16000,
        stop_event=stop_ev,
        on_ready_cue=lambda: events.append("cue_shown"),
    )
    assert events == ["first_frame_sent", "cue_shown"]
    assert res.first_frame_mono is not None and res.cue_shown_mono is not None
    assert res.cue_shown_mono >= res.first_frame_mono
