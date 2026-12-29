"""Unified Phase 2 voice request pipeline sharing the trusted router and LLM path.

Security invariant: speech transcripts are ALWAYS treated as untrusted natural language.
They are NEVER forwarded to the CLI administrative slash-command dispatcher.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from jarvis.commands.router import suggest_command_candidate
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import JarvisConfig
from jarvis.core.logging_config import get_logger
from jarvis.core.types import AssistantReply
from jarvis.diagnostics.resources import (
    can_capture_audio,
    can_load_speech_engine,
    get_memory_snapshot,
)
from jarvis.speech.audio_processor import assess_audio_quality
from jarvis.speech.microphone import check_capture_format, resolve_input_device
from jarvis.speech.recorder import AudioRecorder, RecordingResult
from jarvis.speech.transcriber import Transcriber, TranscriptionResult, VoiceState
from jarvis.speech.whisper_engine import WhisperCppEngine

logger = get_logger("speech.pipeline")

# Spoken equivalents that must NEVER trigger CLI admin commands.
_BLOCKED_SPOKEN_ADMIN_PREFIXES = ("/", "slash ", "backslash ")


@dataclass(frozen=True)
class VoiceTimings:
    """Separated timing breakdown (excludes human review wait from automatic latency)."""

    capture_start_s: float = 0.0
    recording_duration_ms: float = 0.0
    release_to_transcript_s: float = 0.0
    review_wait_s: float = 0.0
    routing_and_answer_s: float = 0.0
    first_token_s: float | None = None


@dataclass(frozen=True)
class VoiceRunResult:
    """Final outcome of one push-to-talk / voice utterance.

    Keeps `raw_transcript` separate from `normalized_text` and confirmation-only `suggestion`.
    """

    state: VoiceState
    transcript: str = ""
    raw_transcript: str = ""
    normalized_text: str = ""
    suggestion: str | None = None
    reply: AssistantReply | None = None
    timings: VoiceTimings = VoiceTimings()
    cancelled: bool = False
    error: str | None = None
    quality_warning: str = ""
    ignored: bool = False  # Heard, but not meant as a request (see `transcript_filter`).


class VoicePipeline:
    """Coordinates explicit state transitions for one active voice request at a time."""

    def __init__(
        self,
        config: JarvisConfig,
        assistant: JarvisAssistant,
        *,
        transcriber: Transcriber | None = None,
        recorder: AudioRecorder | None = None,
        on_state_change: Callable[[VoiceState, str], None] | None = None,
        memory_snapshot_fn: Callable[[], Any] | None = None,
        device_query_fn: Callable[[], tuple[list[dict[str, Any]], int | None]] | None = None,
    ) -> None:
        self.config = config
        self.assistant = assistant
        self.transcriber = transcriber or WhisperCppEngine(config.speech, config.project_root)
        self.recorder = recorder or AudioRecorder(
            target_sample_rate_hz=config.speech.target_sample_rate_hz,
            max_duration_seconds=config.speech.max_recording_seconds,
        )
        self._on_state_change = on_state_change
        self._memory_snapshot_fn = memory_snapshot_fn or (
            lambda: get_memory_snapshot(config.performance)
        )
        self._device_query_fn = device_query_fn
        # Optional supervised handler tried before chat (it can preview, never approve).
        self.command_handler: Callable[[str], AssistantReply | None] | None = None
        # Used after the wake phrase: returns the request without it, or "" to ignore the audio.
        self.transcript_filter: Callable[[str], str] | None = None
        self._state = VoiceState.IDLE
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._request_id = 0
        self.language = config.speech.language

    @property
    def state(self) -> VoiceState:
        with self._lock:
            return self._state

    def _set_state(self, state: VoiceState, note: str = "") -> None:
        with self._lock:
            self._state = state
        if self._on_state_change is not None:
            self._on_state_change(state, note)

    def _next_request_id(self) -> int:
        with self._lock:
            self._request_id += 1
            return self._request_id

    def _is_current(self, request_id: int) -> bool:
        with self._lock:
            return self._request_id == request_id and not self._cancel_event.is_set()

    def cancel(self) -> None:
        """Immediately cancel capture, transcription, review, or generation."""
        with self._lock:
            self._request_id += 1
            self._state = VoiceState.CANCELLING
        self._cancel_event.set()
        self.recorder.cancel()
        self.transcriber.cancel()
        self.assistant.cancel_active()
        self._set_state(VoiceState.IDLE, "Cancelled.")

    def release(self) -> None:
        """Cancel pending work and release speech engine resources."""
        self.cancel()
        self.transcriber.release()

    def process_recording(
        self,
        recording: RecordingResult,
        *,
        request_id: int | None = None,
        review_callback: Callable[[str], tuple[str, str]] | None = None,
        on_token: Callable[[str], None] | None = None,
    ) -> VoiceRunResult:
        """Run quality check -> local STT -> optional review -> trusted routing/LLM."""
        req_id = request_id if request_id is not None else self._next_request_id()
        if request_id is None:
            self._cancel_event.clear()

        if recording.cancelled or not self._is_current(req_id):
            self._set_state(VoiceState.IDLE, "Cancelled.")
            return VoiceRunResult(state=VoiceState.IDLE, cancelled=True)

        if recording.error:
            self._set_state(VoiceState.IDLE, recording.error)
            return VoiceRunResult(state=VoiceState.IDLE, error=recording.error)

        if recording.timed_out:
            msg = (
                f"Recording reached the {self.config.speech.max_recording_seconds}s limit "
                "and was stopped safely (not routed)."
            )
            self._set_state(VoiceState.IDLE, msg)
            return VoiceRunResult(
                state=VoiceState.IDLE,
                timings=VoiceTimings(recording_duration_ms=recording.duration_ms),
                error=msg,
            )

        quality = assess_audio_quality(
            recording.mono_float32,
            recording.sample_rate_hz,
            min_duration_ms=self.config.speech.min_recording_ms,
            overflow_count=recording.overflow_count,
        )
        if not quality.valid:
            self._set_state(VoiceState.IDLE, quality.reason)
            return VoiceRunResult(
                state=VoiceState.IDLE,
                timings=VoiceTimings(recording_duration_ms=quality.duration_ms),
                error=quality.reason,
            )

        # Independent speech memory gate (separate from the 4.00 GiB cold LLM guard!).
        speech_mem = can_load_speech_engine(
            self._memory_snapshot_fn(),
            performance_config=self.config.performance,
        )
        if not speech_mem.allowed:
            self._set_state(VoiceState.IDLE, speech_mem.reason)
            return VoiceRunResult(
                state=VoiceState.IDLE,
                timings=VoiceTimings(recording_duration_ms=quality.duration_ms),
                error=speech_mem.reason,
            )

        self._set_state(VoiceState.TRANSCRIBING, "Transcribing locally...")
        stt_start = time.perf_counter()
        result: TranscriptionResult = self.transcriber.transcribe_pcm(
            recording.pcm16_bytes,
            sample_rate_hz=recording.sample_rate_hz,
            language=self.language,
            cancel_event=self._cancel_event,
        )
        stt_elapsed = round(time.perf_counter() - stt_start, 3)

        if not self._is_current(req_id) or result.error == "cancelled":
            self._set_state(VoiceState.IDLE, "Cancelled.")
            return VoiceRunResult(
                state=VoiceState.IDLE,
                timings=VoiceTimings(
                    recording_duration_ms=quality.duration_ms,
                    release_to_transcript_s=stt_elapsed,
                ),
                cancelled=True,
            )

        if result.error:
            self._set_state(VoiceState.IDLE, result.error)
            return VoiceRunResult(
                state=VoiceState.IDLE,
                timings=VoiceTimings(
                    recording_duration_ms=quality.duration_ms,
                    release_to_transcript_s=stt_elapsed,
                ),
                error=result.error,
            )

        transcript = result.text.strip()
        if result.is_blank or not transcript:
            msg = "No clear speech detected in that recording. Please try again."
            self._set_state(VoiceState.IDLE, msg)
            return VoiceRunResult(
                state=VoiceState.IDLE,
                timings=VoiceTimings(
                    recording_duration_ms=quality.duration_ms,
                    release_to_transcript_s=stt_elapsed,
                ),
                error=msg,
            )

        if self.transcript_filter is not None:
            transcript = self.transcript_filter(transcript).strip()
            if not transcript:
                self._set_state(VoiceState.IDLE, "")
                return VoiceRunResult(state=VoiceState.IDLE, ignored=True)

        review_wait_s = 0.0
        if self.config.speech.review_transcript and review_callback is not None:
            self._set_state(VoiceState.REVIEW, "Review transcript.")
            rev_start = time.perf_counter()
            action, edited_text = review_callback(transcript)
            review_wait_s = round(time.perf_counter() - rev_start, 3)
            if action == "cancel" or not self._is_current(req_id):
                self._set_state(VoiceState.IDLE, "Transcript discarded.")
                return VoiceRunResult(
                    state=VoiceState.IDLE,
                    transcript=transcript,
                    timings=VoiceTimings(
                        recording_duration_ms=quality.duration_ms,
                        release_to_transcript_s=stt_elapsed,
                        review_wait_s=review_wait_s,
                    ),
                    cancelled=True,
                )
            if action == "edit":
                transcript = edited_text.strip()
                if not transcript:
                    self._set_state(VoiceState.IDLE, "Empty edited transcript discarded.")
                    return VoiceRunResult(
                        state=VoiceState.IDLE,
                        timings=VoiceTimings(
                            recording_duration_ms=quality.duration_ms,
                            release_to_transcript_s=stt_elapsed,
                            review_wait_s=review_wait_s,
                        ),
                        cancelled=True,
                    )

        return self.submit_transcript(
            transcript,
            request_id=req_id,
            timings=VoiceTimings(
                recording_duration_ms=quality.duration_ms,
                release_to_transcript_s=stt_elapsed,
                review_wait_s=review_wait_s,
            ),
            on_token=on_token,
            quality_warning=(
                quality.reason if quality.issue in {"low_level", "overflow_warning"} else ""
            ),
        )

    def submit_transcript(
        self,
        transcript: str,
        *,
        request_id: int | None = None,
        timings: VoiceTimings = VoiceTimings(),
        on_token: Callable[[str], None] | None = None,
        quality_warning: str = "",
    ) -> VoiceRunResult:
        """Route a transcript through the trusted natural-language path ONLY.

        Never forwards spoken text to CLI slash commands or administrative actions.
        """
        req_id = request_id if request_id is not None else self._next_request_id()
        if not self._is_current(req_id):
            self._set_state(VoiceState.IDLE, "Cancelled.")
            return VoiceRunResult(state=VoiceState.IDLE, cancelled=True)

        lowered = transcript.strip().lower()
        if lowered.startswith(_BLOCKED_SPOKEN_ADMIN_PREFIXES):
            reply = AssistantReply(
                text=(
                    "Refused: voice transcripts cannot run CLI administrative commands "
                    "(such as /exit, /config, /benchmark, or /unload)."
                ),
                source="policy",
                mode="refused",
                execution_allowed=False,
            )
            self._set_state(VoiceState.IDLE, "Ready.")
            return VoiceRunResult(
                state=VoiceState.IDLE,
                transcript=transcript,
                reply=reply,
                timings=timings,
                quality_warning=quality_warning,
            )

        raw_transcript = transcript
        normalized_text = " ".join(transcript.strip().lower().split())
        suggestion = suggest_command_candidate(raw_transcript)

        if suggestion is not None:
            reply = AssistantReply(
                text=(
                    f'Heard "{raw_transcript}". Did you mean "{suggestion}"? '
                    "No command was simulated — please retry, edit, or confirm."
                ),
                source="policy",
                mode="clarification",
                execution_allowed=False,
            )
            self._set_state(VoiceState.IDLE, "Ready.")
            return VoiceRunResult(
                state=VoiceState.IDLE,
                transcript=raw_transcript,
                raw_transcript=raw_transcript,
                normalized_text=normalized_text,
                suggestion=suggestion,
                reply=reply,
                timings=timings,
                quality_warning=quality_warning,
            )

        self._set_state(VoiceState.ROUTING, "Routing...")
        route_start = time.perf_counter()
        # Note: JarvisAssistant.handle_input runs deterministic routing first, then
        # applies the Phase 1.5 LLM memory policy only if the input is a QUESTION.
        self._set_state(VoiceState.ANSWERING, "Processing...")
        reply = self.command_handler(raw_transcript) if self.command_handler else None
        if reply is None:
            reply = self.assistant.handle_input(raw_transcript, on_token=on_token)
        route_elapsed = round(time.perf_counter() - route_start, 3)

        if not self._is_current(req_id):
            self._set_state(VoiceState.IDLE, "Cancelled.")
            return VoiceRunResult(
                state=VoiceState.IDLE,
                transcript=raw_transcript,
                raw_transcript=raw_transcript,
                normalized_text=normalized_text,
                cancelled=True,
                timings=VoiceTimings(
                    capture_start_s=timings.capture_start_s,
                    recording_duration_ms=timings.recording_duration_ms,
                    release_to_transcript_s=timings.release_to_transcript_s,
                    review_wait_s=timings.review_wait_s,
                    routing_and_answer_s=route_elapsed,
                    first_token_s=reply.first_token_s,
                ),
            )

        self._set_state(VoiceState.IDLE, "Ready.")
        return VoiceRunResult(
            state=VoiceState.IDLE,
            transcript=raw_transcript,
            raw_transcript=raw_transcript,
            normalized_text=normalized_text,
            reply=reply,
            timings=VoiceTimings(
                capture_start_s=timings.capture_start_s,
                recording_duration_ms=timings.recording_duration_ms,
                release_to_transcript_s=timings.release_to_transcript_s,
                review_wait_s=timings.review_wait_s,
                routing_and_answer_s=route_elapsed,
                first_token_s=reply.first_token_s,
            ),
            quality_warning=quality_warning,
        )

    def run_utterance(
        self,
        *,
        stop_event: threading.Event | None = None,
        review_callback: Callable[[str], tuple[str, str]] | None = None,
        on_token: Callable[[str], None] | None = None,
    ) -> VoiceRunResult:
        """Full explicit push-to-talk / /listen cycle from capture through response."""
        req_id = self._next_request_id()
        self._cancel_event.clear()

        cap_mem = can_capture_audio(
            self._memory_snapshot_fn(),
            performance_config=self.config.performance,
        )
        if not cap_mem.allowed:
            self._set_state(VoiceState.IDLE, cap_mem.reason)
            return VoiceRunResult(state=VoiceState.IDLE, error=cap_mem.reason)

        dev, dev_err = resolve_input_device(
            self.config.speech.device,
            query_fn=self._device_query_fn,
        )
        if dev is None:
            msg = dev_err or "No valid microphone available."
            self._set_state(VoiceState.IDLE, msg)
            return VoiceRunResult(state=VoiceState.IDLE, error=msg)

        fmt = check_capture_format(
            dev.index,
            preferred_rate_hz=self.config.speech.target_sample_rate_hz,
            fallback_rate_hz=dev.default_sample_rate,
            channels=1,
            dtype="float32",
        )
        if not fmt.valid:
            self._set_state(VoiceState.IDLE, fmt.detail)
            return VoiceRunResult(state=VoiceState.IDLE, error=fmt.detail)

        api_note = f" ({dev.host_api})" if dev.host_api else ""
        # Buffer BEFORE firing the "Listening" cue so early consonants are never clipped.
        def _ready_cue() -> None:
            self._set_state(
                VoiceState.LISTENING,
                f"Listening on [{dev.index}] {dev.name}{api_note} @ {fmt.sample_rate_hz} Hz...",
            )

        recording = self.recorder.record_until_stopped(
            device_index=dev.index,
            capture_sample_rate_hz=fmt.sample_rate_hz,
            channels=1,
            stop_event=stop_event,
            cancel_event=self._cancel_event,
            max_duration_seconds=self.config.speech.max_recording_seconds,
            on_ready_cue=_ready_cue,
        )
        cap_start_s = 0.0
        if recording.first_frame_mono is not None and recording.explicit_start_mono > 0:
            cap_start_s = round(recording.first_frame_mono - recording.explicit_start_mono, 3)
        _ = cap_start_s
        return self.process_recording(
            recording,
            request_id=req_id,
            review_callback=review_callback,
            on_token=on_token,
        )
