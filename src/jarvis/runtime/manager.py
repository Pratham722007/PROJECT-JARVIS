"""Hands-free voice runtime: "Hey JARVIS" -> request -> answer -> follow-up -> standby.

One microphone stream and one work queue feed the same pipeline, router, session and approval
gate as the typed prompt. Speech can only ask or cancel. It can never confirm an action.

Every request carries a turn number. Cancelling, muting, locking or a new wake phrase raises
it, and anything still running for an older turn is dropped before it can act or speak.
"""

from __future__ import annotations

import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from jarvis.core.logging_config import get_logger
from jarvis.core.types import AssistantReply
from jarvis.diagnostics.resources import get_memory_snapshot
from jarvis.runtime.phrases import (
    SILENT,
    SessionCommand,
    is_other_phrase,
    parse_screen_command,
    parse_session_command,
    strip_wake_phrase,
)
from jarvis.runtime.state import RuntimeState, StateMachine
from jarvis.speech.audio_processor import float32_to_pcm16_bytes, raise_quiet_speech
from jarvis.speech.audio_stream import MicrophoneError, MicrophoneStream, refresh_audio_devices
from jarvis.speech.recorder import RecordingResult
from jarvis.speech.transcriber import VoiceState
from jarvis.speech.vad import (
    FRAME_MS,
    CaptureOutcome,
    CaptureSettings,
    EnergyVoiceActivity,
    SileroVoiceActivity,
    UtteranceCapture,
    VoiceActivity,
)
from jarvis.speech.wake import (
    RECENT_FRAMES,
    SAMPLE_RATE_HZ,
    OpenWakeWordProvider,
    WakeWordDetector,
)

logger = get_logger("runtime")

S = RuntimeState
_LEAD_IN_MS = 1600  # Audio kept from before the detection: "Hey JARVIS" and any early words.
_LOW_MEMORY_GIB = 2.0  # Below this, the language model is not kept loaded between conversations.
_SILENT_PERCENT = 0.3  # The owner's room is near 0.1% and quiet speech above 1%.
_FAINTEST_CALL = 0.003  # Peak level. The owner's softest recorded call was several times louder.
_REFUSED_LIMIT = 6  # Weak matches that proved to be other speech, within the window below.
_REFUSED_WINDOW_S = 60.0
_BUSY_FACTOR = 5.0
_HELD_FRAMES = 125  # At most 10 s of sound waits for a check to finish.
_OVERLAP_FRAMES = 6  # Of the checked sound, also reused: a call may begin right at its end.
_DICTATION_PART_S = 12.0  # A longer part of a dictation is written before the next one.
_DICTATION_WAIT_S = 30.0  # A pause for thought this long ends the dictation.
_ECHO_GUARD_S = 0.35  # Ignore the microphone briefly after JARVIS stops speaking.
_HEARING = {S.LISTENING, S.FOLLOW_UP, S.AWAITING_CONFIRMATION}
_WORKING = {S.TRANSCRIBING, S.ROUTING, S.THINKING}
_RETRY_SECONDS = (2.0, 5.0, 15.0, 30.0)
_DEVICE_CHECK_S = 10.0


class VoiceRuntime:
    """Owns the microphone while hands-free mode is on."""

    def __init__(
        self,
        session: Any,
        *,
        stream: Any = None,
        detector: WakeWordDetector | None = None,
        vad: VoiceActivity | None = None,
        clock: Callable[[], float] = time.monotonic,
        on_state: Callable[[RuntimeState, str], None] | None = None,
        on_text: Callable[[str, str], None] | None = None,
        on_called: Callable[[], None] | None = None,
        route_fn: Callable[..., tuple[bool, str, str]] | None = None,
        default_device_fn: Callable[[], str] | None = None,
        confirm_hint: str = "Type the confirmation to approve it.",
    ) -> None:
        cfg = session.config
        self.session = session
        self.config = cfg
        self._clock = clock
        self._on_state = on_state
        self._on_text = on_text
        self._on_called = on_called  # "Hey JARVIS" was certain.
        self._default_device = default_device_fn
        self._confirm_hint = confirm_hint
        if route_fn is None:
            from jarvis.interfaces.cli import _route_through_automation as route_fn
        self._route = route_fn
        self.stream = stream or MicrophoneStream(cfg.speech.device)
        wake = cfg.wake_word
        self.detector = detector or WakeWordDetector(
            OpenWakeWordProvider(cfg.project_root / wake.model_dir),
            threshold=wake.threshold, cooldown_s=wake.cooldown_seconds, clock=clock,
        )
        if vad is None:
            silero = SileroVoiceActivity(cfg.project_root / wake.model_dir / "silero_vad.onnx")
            use_silero = cfg.listening.vad == "silero" and silero.available()
            vad = silero if use_silero else EnergyVoiceActivity()
        lis = cfg.listening
        self.capture = UtteranceCapture(vad, CaptureSettings(
            pre_roll_ms=lis.pre_roll_ms, end_silence_ms=lis.end_silence_ms,
            max_command_s=lis.max_command_seconds, speech_threshold=lis.speech_threshold,
        ))
        self.machine = StateMachine(self._state_changed)
        self._lock = threading.RLock()
        self._ring: deque[Any] = deque(maxlen=_LEAD_IN_MS // FRAME_MS)
        self._jobs: queue.Queue[Callable[[], None] | None] = queue.Queue(maxsize=16)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._worker_ident: int | None = None
        self._turn = 0
        self._home = S.STANDBY  # Where a finished conversation returns to.
        self._deaf_until = 0.0
        self._after_wake = False
        self._unsure = False  # A weak match: nothing is said until the words confirm it.
        self._unsure_audio: list[Any] = []
        self._checking = False  # A weak match is with speech recognition; new sound is held.
        self._held: deque[Any] = deque(maxlen=_HELD_FRAMES)
        self._refused: deque[float] = deque(maxlen=_REFUSED_LIMIT)
        self._levels: deque[float] = deque(maxlen=RECENT_FRAMES)
        self._session_started: float | None = None
        self._turns_used = 0
        self._misses = 0
        self._heard_only_wake = False
        self._used_model = False
        self._locked = False
        self._home_before_lock = S.STANDBY
        self._retry_at = 0.0
        self._failures = 0
        self._device_id = ""
        self._device_check_at = 0.0
        self.last_error = ""
        self.counts = {"wakes": 0, "checked": 0, "ignored": 0, "turns": 0, "interruptions": 0}

    # --- Information -------------------------------------------------------------------------

    @property
    def state(self) -> RuntimeState:
        return self.machine.state

    @property
    def turn(self) -> int:
        return self._turn  # A plain read, so no thread can block on it while cancelling.

    @property
    def running(self) -> bool:
        return self.state not in {S.STOPPED, S.SHUTTING_DOWN}

    @property
    def locked(self) -> bool:
        return self._locked

    @property
    def checking(self) -> bool:
        """True while it is not certain that a weak match was "Hey JARVIS"."""
        return self._unsure or (self._checking and not self._dictating())

    def recent_levels(self, count: int) -> list[float]:
        """How loud the last frames were, oldest first. Numbers only, never sound."""
        with self._lock:
            return list(self._levels)[-count:]

    def _was_called(self) -> None:
        self.counts["wakes"] += 1
        if self._on_called is not None:
            self._on_called()

    def status_text(self) -> str:
        cut_in = "say Hey JARVIS" if self.config.interruption.voice_interrupt_enabled else "off"
        mic = f"open - {self.stream.device_name}" if self.stream.is_open else "closed"
        lines = [
            f"Hands-free   : {self.state.value}",
            f"Microphone   : {mic}",
            f"Conversation : {'active' if self._session_started is not None else 'none'}",
            f"Speech check : {self.capture.vad.name}",
            f"Cut in by voice while it speaks: {cut_in}",
            "Since start  : "
            + ", ".join(f"{name} {count}" for name, count in self.counts.items())
            + f", audio lost {self.stream.overflows + self.stream.dropped_chunks}",
        ]
        if self.stream.is_open and self._levels:
            loudest = max(self._levels) * 100.0
            best = max(self.detector.recent, default=0.0) * 100.0
            lines.append(
                f"Last 10 s    : loudest sound {loudest:.1f}%"
                + (" (almost silent)" if loudest < _SILENT_PERCENT else "")
                + f', best "Hey JARVIS" match {best:.0f}%'
            )
        if self.last_error:
            lines.append(f"Last problem : {self.last_error}")
        return "\n".join(lines)

    def _state_changed(self, _old: RuntimeState, new: RuntimeState) -> None:
        logger.info("State: %s", new.value)
        if self._on_state is not None:
            self._on_state(new, self.last_error if new is S.ERROR else "")

    def _tell(self, who: str, text: str) -> None:
        if text and self._on_text is not None:
            self._on_text(who, text)

    # --- Life cycle --------------------------------------------------------------------------

    def start(self, *, muted: bool = False, threads: bool = True) -> tuple[bool, str]:
        """Load the wake phrase models and begin. Returns (ok, message)."""
        if self.running:
            return True, "Hands-free listening is already on."
        self.machine.move(S.STARTING)
        status = self.detector.provider.status()
        if not status.ready:
            self.machine.move(S.STOPPED)
            return False, f"Hands-free listening cannot start: {status.detail}."
        self._stop.clear()
        try:
            self.detector.provider.load()
            if not muted:
                self.stream.open()
        except MicrophoneError as exc:
            self._fail(str(exc))
        except Exception as exc:
            self.detector.provider.release()
            self.machine.move(S.STOPPED)
            return False, f"Hands-free listening cannot start: {exc}"
        self.session.runtime = self
        self._home = S.MUTED if muted else S.STANDBY
        if self.state is S.STARTING:
            self.machine.move(self._home)
        if threads:
            for name, target in (("jarvis-audio", self._audio_loop), ("jarvis-work", self._work)):
                thread = threading.Thread(target=target, name=name, daemon=True)
                thread.start()
                self._threads.append(thread)
        self.submit(self._prepare_acknowledgement)
        if self.state is S.ERROR:
            return True, f"{self.last_error} I will keep trying."
        if muted:
            return True, "Started with the microphone muted."
        return True, 'Listening for "Hey JARVIS".'

    def shutdown(self) -> None:
        """Stop everything this runtime owns and release the microphone and models."""
        if self.state is S.STOPPED:
            return
        self._new_turn()
        self.machine.move(S.SHUTTING_DOWN)
        self._stop.set()
        self.session.cancel_all()
        try:
            self._jobs.put_nowait(None)
        except queue.Full:
            pass
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=5.0)
        self._threads.clear()
        self.stream.close()
        self.capture.cancel()
        self.capture.vad.release()
        self.detector.provider.release()
        self._ring.clear()
        if self.session.runtime is self:
            self.session.runtime = None
        self.machine.move(S.STOPPED)

    def submit(self, job: Callable[[], None]) -> bool:
        """Queue work for the single worker thread. Returns False when it is overloaded."""
        try:
            self._jobs.put_nowait(job)
            return True
        except queue.Full:
            logger.info("The work queue is full; a request was dropped.")
            return False

    def _work(self) -> None:
        self._worker_ident = threading.get_ident()
        _enter_com()
        while not self._stop.is_set():
            job = self._jobs.get()
            if job is None:
                break
            self.run_job(job)
        if self.session._page is not None:
            self.session._page.close()  # Must be closed on the thread that opened it.

    def run_typed(self, action: Callable[[], Any], *, urgent: bool = False) -> Any:
        """Run typed work in turn with spoken work and wait for it. `urgent` ends spoken work."""
        if threading.get_ident() == self._worker_ident:
            return action()
        if urgent:
            self._new_turn()
            self.session.assistant.cancel_active()
        done = threading.Event()
        box: list[Any] = []

        def _job() -> None:
            try:
                box.append(action())
            finally:
                done.set()

        if not self.submit(_job):
            return None
        while not done.wait(0.1):
            if self._stop.is_set():
                return None
        return box[0] if box else None

    def run_job(self, job: Callable[[], None]) -> None:
        try:
            job()
        except Exception as exc:
            logger.exception("A hands-free request failed.")
            self.last_error = f"A request failed ({type(exc).__name__})."
            self._rest()

    # --- Owner controls (safe from any thread, never queued behind other work) ----------------

    def _new_turn(self) -> int:
        with self._lock:
            self._turn += 1
            self.capture.cancel()
            self._unsure, self._unsure_audio = False, []
            self._checking = False
            self._held.clear()
            return self._turn

    def invalidate(self) -> None:
        """Drop the current request; called by the session's own cancel and stop."""
        if threading.get_ident() == self._worker_ident:
            return  # A spoken "cancel" is itself the current request.
        self._new_turn()
        if self.running and self.state not in {S.MUTED, S.PAUSED, S.ERROR}:
            self._rest()

    def cancel(self) -> str:
        return str(self.session.cancel_all())

    def stop_speaking(self) -> str:
        """Silence speech and any answer still being written. Waiting approvals stay."""
        self.counts["interruptions"] += 1
        self._new_turn()
        if self.session._tts is not None:
            self.session._tts.stop_playback()
        self.session.assistant.cancel_active()
        if self.state in {S.SPEAKING, *_WORKING}:
            self._listen_or_rest()
        return "Stopped speaking."

    def pause(self) -> str:
        return self._close_ears(S.PAUSED, "Listening is paused and the microphone is closed.")

    def mute(self) -> str:
        return self._close_ears(
            S.MUTED,
            "The microphone is muted. I cannot hear you until you unmute it from the JARVIS "
            "icon or with /mic unmute.",
        )

    def _close_ears(self, state: RuntimeState, message: str) -> str:
        if not self.running:
            return "Hands-free listening is off."
        self._new_turn()
        with self._lock:  # The audio thread cannot reopen the microphone in between.
            self._home = state
            self.machine.move(state)
            self.stream.close()
            self._ring.clear()
        self._forget_session()
        return message

    def resume(self) -> str:
        """Open the microphone again after a pause or mute."""
        if not self.running:
            return "Hands-free listening is off."
        if self._locked:
            return "Unlock Windows first."
        self._home = S.STANDBY
        self._failures = 0
        if self._open_stream():
            self._rest()
            return 'Listening for "Hey JARVIS".'
        return self.last_error

    def listen_now(self) -> str:
        """Start listening without the wake phrase (tray menu or typed command)."""
        if not self.running or self._locked:
            return "Hands-free listening is off."
        if self.state is S.MUTED or self._home is S.MUTED:
            return "The microphone is muted. Unmute it first."
        if not self._open_stream():
            return self.last_error
        turn = self._new_turn()
        if self.session._tts is not None:
            self.session._tts.stop_playback()
        self.session.assistant.cancel_active()
        if self.state in {*_WORKING, S.WAKE_DETECTED, S.PAUSED, S.ERROR}:
            self.machine.move(S.STANDBY)
        self._begin_listening(turn, S.LISTENING, self.config.listening.initial_timeout_seconds)
        return "Listening."

    def end_conversation(self) -> str:
        self._new_turn()
        self._rest()
        return "Conversation ended."

    def on_lock(self) -> None:
        """Windows was locked or is going to sleep: disarm, forget approvals, close the mic."""
        if self._locked:
            return
        self._home_before_lock = self._home
        self._locked = True
        self.session.quiet = True
        self.session.cancel_all()
        self.session.lock_control()
        if self.running:
            self._close_ears(S.MUTED if self._home is S.MUTED else S.PAUSED, "")

    def on_unlock(self) -> None:
        """Listen again only if it was listening before.

        Live control returns only if the owner made it the default and it was on when locking.
        """
        if not self._locked:
            return
        self._locked = False
        self.session.quiet = False
        self.session.unlock_control()
        requests = getattr(self.session, "_requests", None)
        if requests is not None:
            self.submit(requests.back_from_lock)
        if self.running and self._home_before_lock is S.STANDBY:
            self.resume()

    # --- Audio thread ------------------------------------------------------------------------

    def _audio_loop(self) -> None:
        _enter_com()
        while not self._stop.is_set():
            try:
                self.step()
            except Exception as exc:  # Never go deaf without saying so.
                logger.exception("Listening failed.")
                self.stream.close()
                self._new_turn()
                self._fail(f"Listening failed ({type(exc).__name__}).")

    def step(self) -> None:
        """Handle at most one frame, plus device recovery."""
        if self.state in {S.PAUSED, S.MUTED, S.SHUTTING_DOWN}:
            self._stop.wait(0.1)
            return
        if not self.stream.is_open:
            # Only standby may open the microphone by itself; never after a mute or pause.
            with self._lock:
                due = self._home is S.STANDBY and self._clock() >= self._retry_at
                if due and self._open_stream(refresh=True) and self.state is S.ERROR:
                    self.last_error = ""
                    self.machine.move(self._home)
            if not due:
                self._stop.wait(0.1)
            return
        try:
            frame = self.stream.read_frame()
        except MicrophoneError as exc:
            self._new_turn()
            self._fail(str(exc))
            return
        if frame is not None:
            self.on_frame(frame)
        self._follow_default_device()

    def _open_stream(self, *, refresh: bool = False) -> bool:
        if self.stream.is_open:
            return True
        try:
            if refresh and not self._speaking():
                refresh_audio_devices()
            self.stream.open()
        except MicrophoneError as exc:
            self._fail(str(exc))
            return False
        self._failures = 0
        self.detector.reset()
        self.capture.vad.reset()
        return True

    def _fail(self, reason: str) -> None:
        self.last_error = reason
        delay = _RETRY_SECONDS[min(self._failures, len(_RETRY_SECONDS) - 1)]
        self._failures += 1
        self._retry_at = self._clock() + delay
        self.machine.move(S.ERROR)

    def _follow_default_device(self) -> None:
        """Move to the new microphone when the owner changes the Windows default."""
        now = self._clock()
        if self._default_device is None or now < self._device_check_at:
            return
        if self.state is not S.STANDBY or self._speaking():
            return
        self._device_check_at = now + _DEVICE_CHECK_S
        current = self._default_device()
        if current and self._device_id and current != self._device_id:
            self.stream.close()
            self._open_stream(refresh=True)
        self._device_id = current or self._device_id

    def _speaking(self) -> bool:
        tts = self.session._tts
        return bool(tts is not None and tts.is_busy)

    def on_frame(self, frame: Any) -> None:
        """Route one 80 ms frame according to the state. Never runs heavy models."""
        with self._lock:
            state = self.state
            self._levels.append(float(abs(frame).max()))
            if self._speaking() or state is S.SPEAKING:
                self._deaf_until = self._clock() + _ECHO_GUARD_S
                if self.config.interruption.voice_interrupt_enabled:
                    limit = self.config.interruption.voice_interrupt_threshold
                    self._ring.append(frame)
                    if self.detector.process(frame, threshold=limit) is not None:
                        self._interrupt()
                return
            if self._clock() < self._deaf_until:
                self._ring.clear()
                self.detector.reset()
                return
            if state is S.STANDBY or state in _WORKING:
                self._ring.append(frame)
                if state in _WORKING:  # Only a clear call may drop an answer.
                    if self._checking:
                        self._held.append(frame)
                    if self.detector.process(frame) is not None:
                        self._interrupt()
                    return
                event = self.detector.process(frame, threshold=self._lowest_match())
                if event is not None:
                    unsure = event.score < self.config.wake_word.threshold
                    if unsure and not self._something_was_said():
                        self.detector.forget_last()  # The room itself can look like a weak match.
                        return
                    self._wake(unsure=unsure)
                return
            if state is S.WAKE_DETECTED or state in _HEARING:
                self._capture_frame(frame, state)

    def _interrupt(self) -> None:
        """ "Hey JARVIS" while busy: drop the current answer and listen to the new request."""
        self.counts["interruptions"] += 1
        self._new_turn()
        if self.session._tts is not None:
            self.session._tts.stop_playback()
        self.session.assistant.cancel_active()
        self._wake()

    def _something_was_said(self) -> bool:
        """True if a sound in the last 1.6 s stood out from the room."""
        recent = [float(abs(frame).max()) for frame in self._ring]
        return max(recent) >= _FAINTEST_CALL and max(recent) >= 2.5 * min(recent)

    def _lowest_match(self) -> float:
        """The weakest match worth checking. Without the check, only clear calls count.

        Speech recognition must not run all the time: after several refused checks in a minute
        (a phone call, a video) a stronger match is needed.
        """
        wake = self.config.wake_word
        if not wake.verify_phrase:
            return wake.threshold
        busy = (
            len(self._refused) == _REFUSED_LIMIT
            and self._clock() - self._refused[0] < _REFUSED_WINDOW_S
        )
        return min(wake.threshold, wake.check_threshold * (_BUSY_FACTOR if busy else 1.0))

    def _wake(self, *, unsure: bool = False) -> None:
        if unsure:
            self.counts["checked"] += 1
        self._new_turn()
        self._unsure = unsure
        self._unsure_audio = list(self._ring) if unsure else []
        self._after_wake = True
        self.machine.move(S.WAKE_DETECTED)
        self.capture.begin(
            timeout_s=self.config.wake_word.acknowledgement_delay_ms / 1000.0,
            lead_in=list(self._ring),
        )
        self._ring.clear()
        if not unsure:
            self._was_called()

    def _capture_frame(self, frame: Any, state: RuntimeState) -> None:
        if state is S.AWAITING_CONFIRMATION and not self._pending_approval():
            self._listen_or_rest()
            return
        if self._unsure and state is S.WAKE_DETECTED:
            self._ring.append(frame)
            self._unsure_audio.append(frame)
            score = self.detector.provider.score(frame)
            self.detector.recent.append(score)
            if score >= self.config.wake_word.threshold:
                self.counts["checked"] -= 1
                if len(self._unsure_audio) > 2 * self._ring.maxlen:
                    self._wake()  # A new, clear call during other speech.
                    return
                self._unsure, self._unsure_audio = False, []
                self._was_called()
        dictating = state is not S.WAKE_DETECTED and self._dictating()
        if dictating and self.capture.speech_ms and (
            self.capture.frames_ms >= _DICTATION_PART_S * 1000
        ):
            outcome = CaptureOutcome.COMPLETE  # Write this part, and go on with the next.
            self._held.append(frame)
        else:
            outcome = self.capture.feed(frame)
        if outcome is CaptureOutcome.LISTENING:
            return
        turn = self._turn
        unsure, self._unsure = self._unsure and state is S.WAKE_DETECTED, False
        heard, self._unsure_audio = self._unsure_audio, []
        if unsure and outcome is CaptureOutcome.TOO_LONG:
            self._rest()  # Ordinary speech that went on.
        elif outcome is CaptureOutcome.COMPLETE or unsure:
            audio = self.capture.take() if outcome is CaptureOutcome.COMPLETE else _join(heard)
            after_wake, self._after_wake = self._after_wake and state is S.WAKE_DETECTED, False
            self._checking = unsure or dictating
            self._held.extend(heard[-_OVERLAP_FRAMES:])
            self.machine.move(S.TRANSCRIBING)
            if not self.submit(lambda: self._answer(turn, audio, after_wake, unsure)):
                self._rest()
        elif outcome is CaptureOutcome.NO_SPEECH and state is S.WAKE_DETECTED:
            self._acknowledge(turn)
        elif outcome is CaptureOutcome.NO_SPEECH:
            self._stand_by(turn)
        else:
            self._misses += 1
            if self._misses > 1:  # A video or a talk in the room, not a request.
                self._stand_by(turn)
                return
            self.machine.move(S.SPEAKING)
            if not self.submit(lambda: self._say(turn, "That was too long for me, sir.")):
                self._rest()

    # --- Worker thread -----------------------------------------------------------------------

    def _prepare_acknowledgement(self) -> None:
        wake = self.config.wake_word
        tts = self.session._tts
        if wake.acknowledgement == "spoken" and tts is not None and tts.enabled:
            tts.prepare_phrase(wake.acknowledgement_text)

    def _acknowledge(self, turn: int) -> None:
        """Nothing followed "Hey JARVIS": answer briefly, then listen."""
        self._after_wake = False
        wake = self.config.wake_word
        timeout = self.config.listening.initial_timeout_seconds
        if wake.acknowledgement == "sound":
            _soft_beep()
        if wake.acknowledgement != "spoken" or self.session._tts is None:
            self._begin_listening(turn, S.LISTENING, timeout)
            return
        self.machine.move(S.SPEAKING)
        if not self.submit(
            lambda: self._speak_then_listen(turn, wake.acknowledgement_text, timeout)
        ):
            self._rest()

    def _hear_held(self, turn: int) -> bool:
        """After "Hey JARVIS", a pause and a request: use what was said during the check."""
        with self._lock:
            held = list(self._held)
            self._checking = False
            self._held.clear()
            if turn != self._turn or not held:
                return False
            self.capture.vad.reset()
            self.capture.begin(timeout_s=self.config.listening.initial_timeout_seconds)
            used = 0
            while used < len(held) and not self.capture.started:
                self.capture.feed(held[used])
                used += 1
            if not self.capture.started:
                self.capture.cancel()
                return False
            self._begin_listening(turn, S.LISTENING, 0.0, keep=True)
            for frame in held[used:]:
                if self.state is S.LISTENING:
                    self._capture_frame(frame, S.LISTENING)
                elif self._checking:
                    self._held.append(frame)
            return True

    def _speak_then_listen(self, turn: int, text: str, timeout_s: float) -> None:
        self.session.say(text)
        if self._wait_for_speech(turn):
            self._begin_listening(turn, S.LISTENING, timeout_s)

    def _begin_listening(
        self, turn: int, state: RuntimeState, timeout_s: float, *, keep: bool = False
    ) -> None:
        with self._lock:
            if turn != self._turn or not self.running:
                return
            if self._session_started is None:
                self._session_started = self._clock()
                self._turns_used = 0
            self.detector.reset()
            if not keep:
                self.capture.vad.reset()
                self.capture.begin(timeout_s=timeout_s)
            self.machine.move(state)

    def _wait_for_speech(self, turn: int) -> bool:
        """Wait until JARVIS is silent. False when the turn was cancelled meanwhile."""
        while self._speaking() and turn == self.turn and not self._stop.is_set():
            time.sleep(0.03)
        return turn == self.turn and not self._stop.is_set()

    def _filter(self, transcript: str, after_wake: bool, unsure: bool = False) -> str:
        found, rest = strip_wake_phrase(transcript, allow_lead_in=after_wake)
        if unsure and not found:
            return ""
        if found:
            self._heard_only_wake = not rest
            self._checking = self._checking and not rest
        if unsure:
            self._was_called()
        if found:
            return rest
        if after_wake and self.config.wake_word.verify_phrase:
            if is_other_phrase(transcript):
                self._tell("Note", 'I heard something like my name, but not "Hey JARVIS".')
            else:
                self._heard_only_wake = True  # Unclear: ask, rather than guess the request.
            return ""
        return transcript

    def _answer(self, turn: int, audio: Any, after_wake: bool, unsure: bool = False) -> None:
        """Transcribe, route and answer one request through the shared pipeline."""
        if turn != self.turn:
            return
        self._heard_only_wake = False
        pipeline = self.session.get_pipeline()
        tts = self.session._tts if self.session._tts and self.session._tts.enabled else None
        speech: tuple[int, int] | None = None
        spoken = ""
        ending: SessionCommand | None = None

        def _on_token(token: str) -> None:
            nonlocal speech
            if tts is None or turn != self.turn:
                return
            if speech is None:
                speech = tts.begin_turn()
            tts.feed_token(token, generation=speech[0], request_id=speech[1])

        def _handler(transcript: str) -> AssistantReply | None:
            nonlocal spoken, ending
            if turn != self.turn:
                return AssistantReply(text="", source="policy", mode="cancelled")
            self._tell("You", transcript)
            ending = None if self._dictating() else parse_session_command(transcript)
            if ending is None and not self._dictating() and self.session.screen is not None and (
                parse_screen_command(transcript) == "hide"
            ):
                ending = SessionCommand.CLOSE_SCREEN
                self.session.close_down()
            if ending is not None:
                spoken = _FAREWELLS[ending]
                return AssistantReply(text=spoken, source="deterministic", mode="control")
            self.machine.move(S.THINKING)
            handled, shown, spoken = self._route(transcript, self.session, source="voice")
            if not handled:
                return None
            if turn != self.turn:  # Cancelled while it was being prepared.
                self.session.get_automation().cancel_pending()
            return AssistantReply(text=shown, source="deterministic", mode="simulation")

        def _on_pipeline_state(state: VoiceState, _note: str) -> None:
            if turn == self.turn and state is VoiceState.ROUTING:
                self.machine.move(S.ROUTING)

        audio = raise_quiet_speech(audio)
        pcm = float32_to_pcm16_bytes(audio)
        previous = pipeline._on_state_change
        pipeline._on_state_change = _on_pipeline_state
        pipeline.command_handler = _handler
        pipeline.transcript_filter = lambda text: self._filter(text, after_wake, unsure)
        try:
            result = pipeline.process_recording(
                RecordingResult(pcm, audio, SAMPLE_RATE_HZ, audio.size * 1000 / SAMPLE_RATE_HZ),
                on_token=_on_token,
            )
        finally:
            pipeline.command_handler = None
            pipeline.transcript_filter = None
            pipeline._on_state_change = previous
        not_a_call = unsure and result.reply is None and not self._heard_only_wake
        if not not_a_call:
            self.session.last_voice = result
        if turn != self.turn:
            return
        if not_a_call:
            self._refused.append(self._clock())
            with self._lock:
                held = list(self._held)
                self._rest()
                self._new_turn()
                self.detector.forget_last()
                for frame in held:
                    self.on_frame(frame)  # Say nothing and keep nothing.
            return
        if result.ignored:
            if self._heard_only_wake and self._hear_held(turn):
                return
            if self._heard_only_wake:
                self._acknowledge(turn)
            else:
                self.counts["ignored"] += 1
                logger.info("Ignored speech that did not start with the wake phrase.")
                self._rest()
            return
        if result.cancelled:
            self._listen_or_rest()
            return
        if result.reply is None:
            self._misses += 1
            if self._misses > 1:  # Background noise must not keep the conversation open.
                self._stand_by(turn)
            elif self._turns_used == 0:
                self._say(turn, _short_problem(result.error or ""))
            else:
                self._listen_or_rest()
            return
        self._misses = 0

        self.counts["turns"] += 1
        with self._lock:
            if self._session_started is None:
                self._session_started = self._clock()
                self._turns_used = 0
            self._turns_used += 1
        reply = result.reply
        self._used_model = self._used_model or reply.source == "ai_model"
        self._tell("JARVIS", reply.text)
        self.session.remember_said(spoken or reply.text)
        if reply.error == "resource_guard":
            spoken = (
                "I don't have enough free memory for that question, sir. "
                "Battery, time, sums and commands still work."
            )
        if speech is not None and tts is not None:
            self.machine.move(S.SPEAKING)
            tts.flush_turn(generation=speech[0], request_id=speech[1])
        else:
            text = spoken or reply.text
            text = text.replace("Confirm in the terminal.", self._confirm_hint)
            if self._turns_used == 1 and ending is None and text != SILENT:
                text = polite(text)
            self.machine.move(S.SPEAKING)
            self.session.say(text)
        if ending is SessionCommand.STOP_SPEAKING:
            ending = None
        if not self._wait_for_speech(turn):
            return
        if ending is SessionCommand.PAUSE:
            self.pause()
        elif ending is SessionCommand.MUTE_MIC:
            self.mute()
        elif ending in {SessionCommand.END, SessionCommand.CLOSE_SCREEN}:
            self._rest()
        else:
            self._listen_or_rest()

    def _say(self, turn: int, text: str) -> None:
        if turn != self.turn:
            return
        self._tell("JARVIS", text)
        self.machine.move(S.SPEAKING)
        self.session.say(text)
        if self._wait_for_speech(turn):
            self._listen_or_rest()

    # --- Conversation ------------------------------------------------------------------------

    def _dictating(self) -> bool:
        requests = getattr(self.session, "_requests", None)
        return bool(requests is not None and requests.dictating)

    def _pending_approval(self) -> bool:
        auto = self.session._automation
        return bool(auto is not None and auto.pending_plan is not None)

    def _listen_or_rest(self) -> None:
        """After an answer: keep the conversation open, or go back to standby."""
        conv = self.config.conversation_session
        started = self._session_started
        waiting = self._pending_approval()
        over = started is not None and (
            self._turns_used >= conv.max_turns
            or self._clock() - started > conv.max_session_seconds
        )
        can_hear = self.stream.is_open and self._home is not S.MUTED and not self._locked
        if can_hear and self._dictating() and not waiting:
            if not self._hear_held(self.turn):  # Words from the last seconds come first.
                self._begin_listening(self.turn, S.FOLLOW_UP, _DICTATION_WAIT_S)
        elif can_hear and (waiting or (conv.follow_up_enabled and not over)):
            state = S.AWAITING_CONFIRMATION if waiting else S.FOLLOW_UP
            self._begin_listening(self.turn, state, conv.follow_up_timeout_seconds)
        elif can_hear and over:
            self._stand_by(self.turn)
        else:
            self._rest()

    def _stand_by(self, turn: int) -> None:
        """End the conversation and say so: from now on only "Hey JARVIS" is heard."""
        if self.state is S.AWAITING_CONFIRMATION:
            self._rest()
            return
        spoken = self._turns_used > 0  # Without a request, one line on the screen is enough.

        was_dictating = self._dictating() and self.session.get_requests().end_dictation()

        def _job() -> None:
            if turn != self.turn:
                return
            if was_dictating:
                self._tell("JARVIS", "Dictation is off.")
                self.session.say("Dictation is off.")
            self._tell("JARVIS", 'Standing by. Say "Hey JARVIS" when you need me.')
            if spoken:
                self.session.say("Standing by, sir.")
            if self._wait_for_speech(turn):
                self._rest()

        self.machine.move(S.SPEAKING)
        if not self.submit(_job):
            self._rest()

    def _forget_session(self) -> None:
        """End the conversation. Its context must not reach the next one."""
        with self._lock:
            had_session, self._session_started = self._session_started is not None, None
            self._turns_used = 0
            self._misses = 0
            self._after_wake = False
        if had_session and self.config.conversation_session.reset_on_end:
            self.session.assistant.forget_conversation()
        if had_session and self._used_model:
            self.submit(self._free_model_if_low)

    def _free_model_if_low(self) -> None:
        """Give the language model's memory back when a conversation leaves the laptop short."""
        if self._session_started is not None:
            return  # A new conversation has already begun.
        self._used_model = False
        free = get_memory_snapshot(self.config.performance).available_gib
        if free >= _LOW_MEMORY_GIB:
            return
        try:
            self.session.assistant.unload_models()
            logger.info("Released the language model: %.2f GiB was free.", free)
        except Exception as exc:
            logger.info("The language model could not be released: %s", type(exc).__name__)

    def _rest(self) -> None:
        self._forget_session()
        with self._lock:
            self.capture.cancel()
            self._ring.clear()
            self.detector.reset()
            if self.running:
                self.machine.move(self._home)
            if self._home is not S.STANDBY:
                self.stream.close()

    def confirm_started(self) -> None:
        """The owner typed a confirmation; show that an approved action is running."""
        self._new_turn()
        if self.state in {*_WORKING, S.WAKE_DETECTED}:
            self.machine.move(S.STANDBY)  # Its request was just dropped.
        self.machine.move(S.EXECUTING)

    def confirm_finished(self) -> None:
        self.submit(self._after_confirm)

    def _after_confirm(self) -> None:
        if self.state is not S.EXECUTING:
            return
        self.machine.move(S.SPEAKING)
        turn = self.turn
        if self._wait_for_speech(turn):
            self._listen_or_rest()


def _join(frames: list[Any]) -> Any:
    import numpy as np

    return np.concatenate(frames)


_FAREWELLS = {
    SessionCommand.END: "Understood, sir.",
    SessionCommand.STOP_SPEAKING: "",
    SessionCommand.CLOSE_SCREEN: "Okay sir, closing.",
    SessionCommand.PAUSE: "Pausing, sir. Use the JARVIS icon to resume.",
    SessionCommand.MUTE_MIC: (
        "Muting the microphone, sir. I cannot hear you until you unmute it from the JARVIS icon."
    ),
}


_BATTERY_RE = re.compile(r"^Battery is at (\d+)% \((.+)\)\.$")


def polite(text: str) -> str:
    """Address the owner once, on the first short answer of a conversation."""
    battery = _BATTERY_RE.match(text)
    if battery:
        return f"Your battery is at {battery[1]} percent, {battery[2]}, sir."
    if len(text) <= 60 and "\n" not in text and "sir" not in text and text.endswith("."):
        return f"{text[:-1]}, sir."
    return text


def _short_problem(reason: str) -> str:
    if "quiet" in reason or "silent" in reason:
        return "I could barely hear you, sir. Please speak up, or raise the microphone level."
    if "RAM" in reason:
        return "There is too little free memory to understand speech right now, sir."
    if "No clear speech" in reason or not reason:
        return "I didn't catch that, sir."
    return "I could not process that, sir."


def _soft_beep() -> None:
    try:
        import winsound

        winsound.MessageBeep(winsound.MB_OK)
    except Exception as exc:
        logger.info("Could not play the sound: %s", type(exc).__name__)


def _enter_com() -> None:
    """Windows audio and window calls need COM on each thread that uses them."""
    try:
        import ctypes

        ctypes.windll.ole32.CoInitializeEx(None, 2)
    except Exception as exc:
        logger.info("COM setup failed: %s", type(exc).__name__)
