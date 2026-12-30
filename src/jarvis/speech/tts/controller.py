"""Single TTS coordinator owning queueing, cancellation, generation IDs & mic exclusion."""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable
from typing import Any

from jarvis.core.config import PerformanceConfig, TTSConfig
from jarvis.core.logging_config import get_logger
from jarvis.diagnostics.resources import can_run_tts, get_memory_snapshot
from jarvis.speech.tts.base import AudioClip, TTSProvider, TTSState, TTSStatus
from jarvis.speech.tts.player import AudioPlayer
from jarvis.speech.tts.segmenter import PhraseSegmenter, prepare_text_for_speech

logger = get_logger("speech.tts.controller")


MIN_QUEUED_PHRASES = 64


class TTSController:
    """Coordinates lazy synthesis, bounded playback queue, and prompt interruption.

    Guarantees:
    - One active speech queue owned by a single background worker thread.
    - Every queued phrase is tagged with `(generation, request_id)` so stale chunks
      from cancelled or forgotten turns are silently dropped.
    - Synthesis failure never drops a valid text reply.
    - Output-only stop (`stop_playback`) is distinct from full turn cancellation.
    - Calls `player.abort()` cleanly before microphone capture begins (no self-hearing).
    """

    def __init__(
        self,
        tts_config: TTSConfig,
        performance_config: PerformanceConfig,
        *,
        backend: TTSProvider | None = None,
        player: AudioPlayer | None = None,
        memory_snapshot_fn: Callable[[], Any] | None = None,
        respell: Callable[[str], str] = lambda text: text,
    ) -> None:
        self._respell = respell  # Spells names the way the voice should say them.
        self.config = tts_config
        self.performance_config = performance_config
        self._backend = backend
        self._player = player or AudioPlayer(output_device=tts_config.output_device)
        self._memory_snapshot_fn = memory_snapshot_fn or (
            lambda: get_memory_snapshot(performance_config)
        )
        self.enabled = tts_config.enabled
        self.gain = tts_config.gain
        self.speed = tts_config.speed
        self.profile_id = tts_config.profile
        self._state = TTSState.IDLE
        self._lock = threading.Lock()
        self._generation = 0
        self._request_id = 0
        self._segmenter = PhraseSegmenter()
        self._queue: queue.Queue[tuple[int, int, str] | None] = queue.Queue(
            # Text only: one phrase is synthesized at a time, so a long queue costs no RAM.
            maxsize=max(MIN_QUEUED_PHRASES, tts_config.max_queued_segments)
        )
        self._worker: threading.Thread | None = None
        self._last_error = ""
        self._fallback_warned = False
        self._inflight = 0  # Phrases queued, being synthesized, or playing.
        self._fixed_phrases: dict[str, AudioClip] = {}  # JARVIS's own short lines, RAM only.

    @property
    def is_busy(self) -> bool:
        """True while anything is queued, being prepared, or audible."""
        with self._lock:
            return self._inflight > 0

    def prepare_phrase(self, text: str) -> bool:
        """Synthesize a fixed line such as "Yes, sir?" once so it can play without delay."""
        if self._backend is None or text in self._fixed_phrases:
            return text in self._fixed_phrases
        allowed = can_run_tts(
            self._memory_snapshot_fn(), performance_config=self.performance_config
        ).allowed
        if not allowed:
            return False
        try:
            clip = self._backend.synthesize(
                self._respell(prepare_text_for_speech(text)), speed=self.speed
            )
        except Exception as exc:
            logger.info("Could not prepare a fixed phrase: %s", exc)
            return False
        if clip.pcm16_bytes:
            self._fixed_phrases[prepare_text_for_speech(text)] = clip
        self._ensure_worker()  # Its idle timer frees the voice model again.
        return bool(clip.pcm16_bytes)

    @property
    def state(self) -> TTSState:
        with self._lock:
            return self._state

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    def _set_state(self, state: TTSState) -> None:
        with self._lock:
            self._state = state

    def get_status(self) -> TTSStatus | None:
        if self._backend is None:
            return None
        return self._backend.get_status()

    def set_backend(self, backend: TTSProvider, profile_id: str) -> None:
        self.stop_playback()
        if self._backend is not None:
            self._backend.release()
        self._backend = backend
        self._fixed_phrases.clear()
        self.profile_id = profile_id
        self._fallback_warned = False

    def enable(self) -> None:
        self.enabled = True
        self._fallback_warned = False

    def disable(self) -> None:
        self.enabled = False
        self.stop_playback()
        self.release_backend()

    def begin_turn(self) -> tuple[int, int]:
        """Start a fresh speech turn (invalidates any queued audio from prior turns)."""
        self.stop_playback()
        with self._lock:
            self._request_id += 1
            self._segmenter.reset()
            return self._generation, self._request_id

    def _is_current(self, gen: int, req_id: int) -> bool:
        with self._lock:
            return self._generation == gen and self._request_id == req_id

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(target=self._worker_loop, daemon=True)
            self._worker.start()

    def feed_token(self, token: str, *, generation: int, request_id: int) -> None:
        """Accept streamed LLM text tokens and queue completed speakable phrases."""
        if not self.enabled or not self._is_current(generation, request_id):
            return
        for phrase in self._segmenter.feed(token):
            self._enqueue(generation, request_id, phrase)

    def flush_turn(self, *, generation: int, request_id: int) -> None:
        """Flush final partial phrase exactly once on normal stream completion."""
        if not self.enabled or not self._is_current(generation, request_id):
            return
        for phrase in self._segmenter.flush():
            self._enqueue(generation, request_id, phrase)

    def speak_text(self, text: str) -> tuple[int, int]:
        """Queue a single complete local/utility/simulation message without re-streaming."""
        gen, req_id = self.begin_turn()
        if not self.enabled:
            return gen, req_id
        spoken = prepare_text_for_speech(text)
        if spoken:
            self._enqueue(gen, req_id, spoken)
        return gen, req_id

    def _enqueue(self, gen: int, req_id: int, phrase: str) -> None:
        if not phrase or not self._is_current(gen, req_id):
            return
        self._ensure_worker()
        try:
            with self._lock:
                self._inflight += 1
            self._queue.put_nowait((gen, req_id, phrase))
        except queue.Full:
            self._phrase_done()
            # Never block the terminal. Keep what is queued so speech stays in order.
            with self._lock:
                self._last_error = "Reply was too long to speak completely."
            logger.info("TTS queue full; the end of this reply will not be spoken.")

    def _phrase_done(self) -> None:
        with self._lock:
            self._inflight = max(0, self._inflight - 1)

    def _worker_loop(self) -> None:
        idle_s = float(self.config.idle_release_seconds)
        while True:
            try:
                item = self._queue.get(timeout=idle_s if idle_s > 0 else None)
            except queue.Empty:
                self.release_backend()  # Free the voice model when nothing was said for a while.
                item = self._queue.get()
            if item is None:
                return
            try:
                self._speak_phrase(*item)
            finally:
                self._phrase_done()

    def _speak_phrase(self, gen: int, req_id: int, phrase: str) -> None:
        if not self._is_current(gen, req_id):
            return
        if self._backend is None:
            self._set_state(TTSState.UNAVAILABLE)
            return

        clip = self._fixed_phrases.get(phrase)
        if clip is None:
            mem_dec = can_run_tts(
                self._memory_snapshot_fn(),
                performance_config=self.performance_config,
            )
            if not mem_dec.allowed:
                with self._lock:
                    self._last_error = mem_dec.reason
                if not self._fallback_warned:
                    self._fallback_warned = True
                    logger.info("TTS skipped due to low RAM: %s", mem_dec.reason)
                self._set_state(TTSState.IDLE)
                return

            self._set_state(TTSState.SYNTHESIZING)
            try:
                clip = self._backend.synthesize(self._respell(phrase), speed=self.speed)
            except Exception as exc:
                with self._lock:
                    self._last_error = str(exc)
                logger.info("TTS synthesis failed (text reply preserved): %s", exc)
                self._set_state(TTSState.IDLE)
                return

        if not self._is_current(gen, req_id) or not clip.pcm16_bytes:
            self._set_state(TTSState.IDLE)
            return

        self._set_state(TTSState.PLAYING)
        ok, _, err = self._player.play_clip(
            clip,
            gain=self.gain,
            should_abort=lambda: not self._is_current(gen, req_id),
        )
        if not ok and err:
            with self._lock:
                self._last_error = err
            logger.info("TTS playback error: %s", err)
        self._set_state(TTSState.IDLE)

    def stop_playback(self) -> None:
        """Silence current playback and flush queued phrases (keeps text turn intact)."""
        with self._lock:
            self._request_id += 1
            self._segmenter.reset()
            self._state = TTSState.CANCELLING
        if self._backend is not None:
            self._backend.cancel()
        self._player.abort()
        while True:
            try:
                dropped = self._queue.get_nowait()
            except queue.Empty:
                break
            if dropped is not None:
                self._phrase_done()
        self._set_state(TTSState.IDLE)

    def prepare_for_microphone(self, *, tail_guard_s: float = 0.08) -> None:
        """Ensure speaker output is fully stopped before opening the microphone."""
        self.stop_playback()
        elapsed = time.monotonic() - self._player.last_play_end_mono
        if self._player.last_play_end_mono > 0 and elapsed < tail_guard_s:
            time.sleep(max(0.0, tail_guard_s - elapsed))

    def forget_all(self) -> None:
        """Stop owned speech work and bump generation so stale items can never play."""
        with self._lock:
            self._generation += 1
        self.stop_playback()

    def release_backend(self) -> None:
        if self._backend is not None:
            self._backend.release()

    def shutdown(self) -> None:
        self.disable()
        with self._lock:
            worker = self._worker
            self._worker = None
        if worker is not None and worker.is_alive():
            try:
                self._queue.put_nowait(None)
            except queue.Full:
                pass
            worker.join(timeout=1.5)
