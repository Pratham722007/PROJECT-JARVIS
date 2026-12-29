"""Guided live checks for Phase 7: wake phrase, speech accuracy, and spoken conversation.

Used by `verify_phase7.py`. The microphone opens only after the owner types START. Audio stays
in RAM for the length of the check and is then dropped; no transcript is written to a report.
Nothing here can open an app: live control stays off, so commands are only simulated.
"""

from __future__ import annotations

import math
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from eval_voice_live import FIXED_SET, normalize_for_eval, word_edit_distance
from jarvis.commands.router import CommandRouter
from jarvis.core.config import JarvisConfig, SpeechConfig
from jarvis.runtime.phrases import strip_wake_phrase
from jarvis.runtime.state import RuntimeState
from jarvis.speech.audio_processor import float32_to_pcm16_bytes, raise_quiet_speech
from jarvis.speech.audio_stream import MicrophoneStream
from jarvis.speech.vad import (
    FRAME_MS,
    CaptureOutcome,
    CaptureSettings,
    SileroVoiceActivity,
    UtteranceCapture,
)
from jarvis.speech.wake import OpenWakeWordProvider, WakeWordDetector
from jarvis.speech.whisper_engine import WhisperCppEngine


@dataclass(frozen=True)
class Row:
    """One case in a Phase 7 report."""

    case_id: str
    group: str
    kind: str  # offline | synthetic | live
    status: str  # PASS FAIL BLOCKED SKIPPED CANCELLED UNVERIFIED UNSUPPORTED
    name: str
    observed: str


WAKE_PLAN: tuple[tuple[str, str, int], ...] = (
    ("normal", "in your normal voice", 10),
    ("quiet", "quietly", 5),
    ("loud", "a little louder", 5),
    ("distance", "from about two steps further away", 5),
)
IMMEDIATE = (
    "Hey JARVIS, what time is it?",
    "Hey JARVIS, open Calculator.",
    "Hey JARVIS, what is my battery percentage?",
    "Hey JARVIS, next tab.",
    "Hey JARVIS, who is JARVIS in Iron Man?",
)
NOT_WAKE = (
    "JARVIS", "JARVIS is an AI assistant", "I am building JARVIS", "Hello JARVIS", "Okay JARVIS",
    "Wake up JARVIS", "Hey James", "Hey Travis", "Hey guys", "Hey",
)
# None of these sentences are in the recognition hint (`english_prompt`).
UNSEEN = (
    "What time is it", "Open Spotify", "Minimize Calculator", "Turn the volume down",
    "What is my battery percentage", "Switch to Edge", "Open a new tab",
    "Explain that more simply", "What did I just ask", "Go to sleep", "Yes", "Back",
)


def wilson_low(good: int, total: int) -> float | None:
    """Lower 95% bound of a success rate, to show how little a small sample proves."""
    if not total:
        return None
    z, p = 1.96, good / total
    mid = p + z * z / (2 * total)
    spread = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    return round((mid - spread) / (1 + z * z / total), 3)


def speech_variants(cfg: SpeechConfig) -> dict[str, SpeechConfig]:
    """The settings compared on the same recordings."""
    return {
        "before": replace(cfg, english_model_path="", english_prompt="", fast_short_audio=False),
        "new_without_hint": replace(cfg, english_prompt=""),
        "new": cfg,
    }


def score_speech(takes: list[tuple[str, str, bool]]) -> dict[str, Any]:
    """Score (expected, heard, is_a_command) triples. Rates are None when nothing was scored."""
    router = CommandRouter()

    def _meaning(text: str) -> tuple[str, str | None]:
        decision = router.route(text)
        return decision.intent.value, decision.target

    exact = edits = words = meaning = commands = commands_ok = 0
    for expected, heard, is_command in takes:
        ref, hyp = normalize_for_eval(expected), normalize_for_eval(heard)
        same = _meaning(expected) == _meaning(heard)
        exact += ref == hyp
        meaning += same
        edits += word_edit_distance(ref.split(), hyp.split())
        words += len(ref.split())
        commands += is_command
        commands_ok += is_command and same
    return {
        "takes": len(takes), "exact": exact, "same_meaning": meaning,
        "word_error_rate": round(edits / words, 4) if words else None,
        "commands": commands, "commands_correct": commands_ok,
    }


class GuidedMicrophone:
    """The production microphone stream, wake detector and speech detector, step by step."""

    def __init__(self, config: JarvisConfig, stream: Any = None, detector: Any = None,
                 vad: Any = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.config = config
        self.clock = clock
        folder = config.project_root / config.wake_word.model_dir
        self.stream = stream or MicrophoneStream(config.speech.device)
        self.detector = detector or WakeWordDetector(
            OpenWakeWordProvider(folder), cooldown_s=0.0,
            threshold=min(config.wake_word.threshold, config.wake_word.check_threshold),
        )
        self.detector.provider.load()
        self.vad = vad or SileroVoiceActivity(folder / "silero_vad.onnx")

    def close(self) -> None:
        self.stream.close()
        self.detector.provider.release()
        self.vad.release()

    def _frame(self) -> Any:
        while True:
            frame = self.stream.read_frame()
            if frame is not None:
                return frame

    def skip_old_audio(self) -> None:
        """Forget what was said before the instruction appeared."""
        self.stream.close()
        self.stream.open()
        self.detector.reset()
        self.vad.reset()

    def listen(self, seconds: float, *, end_after_ms: int = 1000) -> dict[str, Any]:
        """Listen for one phrase and report what the detector did. Audio is returned in RAM."""
        import numpy as np

        frames: list[Any] = []
        hits: list[tuple[int, float]] = []
        last_speech = -1
        spoken = 0
        for index in range(int(seconds * 1000 / FRAME_MS)):
            frame = self._frame()
            frames.append(frame)
            # A soft "Hey JARVIS" can score as low as 0.3; it must count as an attempt.
            if self.vad.speech_probability(frame) >= 0.25:
                last_speech = index
                spoken += 1
            event = self.detector.process(frame)
            if event is not None:
                hits.append((index, event.score))
            quiet_ms = (index - last_speech) * FRAME_MS
            if spoken >= 2 and quiet_ms >= end_after_ms:
                break
        first = hits[0] if hits else None
        return {
            "heard_speech": spoken >= 2, "detections": len(hits),
            "score": first[1] if first else None,
            # Negative means it was recognised before the phrase had fully ended.
            "delay_ms": (first[0] - last_speech) * FRAME_MS if first else None,
            "audio": np.concatenate(frames),
        }

    def capture(self, seconds: float = 8.0) -> Any | None:
        """Record one sentence with the production start/end detection."""
        lis = self.config.listening
        cap = UtteranceCapture(self.vad, CaptureSettings(
            pre_roll_ms=lis.pre_roll_ms, end_silence_ms=lis.end_silence_ms,
            max_command_s=lis.max_command_seconds, speech_threshold=lis.speech_threshold,
        ))
        cap.begin(timeout_s=seconds)
        while True:
            outcome = cap.feed(self._frame())
            if outcome is CaptureOutcome.COMPLETE:
                return cap.take()
            if outcome is not CaptureOutcome.LISTENING:
                return None


def _hear(engine: WhisperCppEngine, audio: Any) -> tuple[str, float]:
    pcm = float32_to_pcm16_bytes(raise_quiet_speech(audio))
    result = engine.transcribe_pcm(pcm, language="en")
    return result.text, result.processing_s


def _is_call(mic: GuidedMicrophone, engine: WhisperCppEngine, result: dict[str, Any]) -> bool:
    """A clear match counts at once; a weak one only if the words confirm it."""
    if not result["detections"]:
        return False
    return result["score"] >= mic.config.wake_word.threshold or strip_wake_phrase(
        _hear(engine, result["audio"])[0], allow_lead_in=True
    )[0]


def run_wake(mic: GuidedMicrophone, *, quick: bool, say: Callable[[str], None] = print
             ) -> tuple[list[Row], dict[str, Any]]:
    """Positive attempts by voice level, then five sentences spoken in one breath."""
    rows: list[Row] = []
    groups: dict[str, dict[str, int]] = {}
    delays: list[float] = []
    duplicates = unheard = 0
    engine = WhisperCppEngine(mic.config.speech, mic.config.project_root)
    for key, how, count in WAKE_PLAN:
        count = max(2, count // 5) if quick else count
        good = tried = 0
        for number in range(1, count + 1):
            say(f'  Say "Hey JARVIS" {how}  ({number} of {count})')
            mic.skip_old_audio()
            result = mic.listen(7.0)
            if not result["heard_speech"]:
                unheard += 1
                say("     I heard no voice, so this one is not counted.")
                continue
            tried += 1
            hit = _is_call(mic, engine, result)
            good += hit
            duplicates += max(0, result["detections"] - 1)
            if hit:
                delays.append(result["delay_ms"])
            say("     Heard." if hit else "     Missed.")
        groups[key] = {"attempted": tried, "detected": good}
        enough = tried >= count
        status = "UNVERIFIED" if not enough else "PASS" if good / tried >= 0.95 else "FAIL"
        rows.append(Row(f"W-{key}", "wake", "live", status, f'"Hey JARVIS" {how}',
                        f"{good} of {tried} detected (planned {count})"))

    router = CommandRouter()
    kept = tried = 0
    for sentence in IMMEDIATE[:2] if quick else IMMEDIATE:
        say(f'  Say, without a pause: "{sentence}"')
        mic.skip_old_audio()
        result = mic.listen(9.0)
        if not result["heard_speech"]:
            say("     I heard no voice, so this one is not counted.")
            continue
        tried += 1
        found, rest = strip_wake_phrase(_hear(engine, result["audio"])[0], allow_lead_in=True)
        wanted = strip_wake_phrase(sentence)[1]
        same = normalize_for_eval(rest) == normalize_for_eval(wanted) or (
            router.route(rest).intent == router.route(wanted).intent
            and router.route(rest).target == router.route(wanted).target
        )
        good = result["detections"] > 0 and found and same
        kept += good
        say("     Understood." if good else "     Not understood.")
    rows.append(Row("W-immediate", "wake", "live",
                    "UNVERIFIED" if not tried else "PASS" if kept == tried else "FAIL",
                    "Request in the same breath", f"{kept} of {tried} understood"))
    total = sum(g["attempted"] for g in groups.values())
    detected = sum(g["detected"] for g in groups.values())
    return rows, {
        "by_level": groups, "attempted": total, "detected": detected,
        "detection_rate": round(detected / total, 4) if total else None,
        "detection_rate_low_95": wilson_low(detected, total),
        "median_delay_after_phrase_ms": statistics.median(delays) if delays else None,
        "duplicate_detections": duplicates, "attempts_without_voice": unheard,
        "immediate_attempted": tried, "immediate_understood": kept,
    }


def run_not_wake(mic: GuidedMicrophone, *, say: Callable[[str], None] = print
                 ) -> tuple[list[Row], dict[str, Any]]:
    """Phrases that must not start JARVIS: detector alone, then with the transcript check."""
    engine = WhisperCppEngine(mic.config.speech, mic.config.project_root)
    raw: list[str] = []
    final: list[str] = []
    tried = 0
    sounds = (("Stay silent", 6.0), ("Type on your keyboard without speaking", 8.0))
    for phrase in NOT_WAKE:
        say(f'  Say "{phrase}"')
        mic.skip_old_audio()
        result = mic.listen(7.0)
        if not result["heard_speech"]:
            say("     I heard no voice, so this one is not counted.")
            continue
        tried += 1
        if result["detections"]:
            raw.append(phrase)
            if strip_wake_phrase(_hear(engine, result["audio"])[0], allow_lead_in=True)[0]:
                final.append(phrase)
    for instruction, seconds in sounds:
        say(f"  {instruction} for {seconds:.0f} seconds")
        mic.skip_old_audio()
        tried += 1
        result = mic.listen(seconds, end_after_ms=60000)
        if result["detections"]:
            raw.append(instruction)
            if _is_call(mic, engine, result):
                final.append(instruction)
    status = "UNVERIFIED" if tried < 6 else "PASS" if not final else "FAIL"
    return [Row("W-negative", "wake", "live", status, "Other phrases do not start JARVIS",
                f"{len(final)} of {tried} got through; the detector alone reacted to {len(raw)}")
            ], {"tried": tried, "detector_reacted_to": raw, "got_through": final}


def run_observation(mic: GuidedMicrophone, minutes: float, *, say: Callable[[str], None] = print
                    ) -> tuple[list[Row], dict[str, Any]]:
    """Count unwanted wakes during ordinary use of the room."""
    engine = WhisperCppEngine(mic.config.speech, mic.config.project_root)
    say(f'  Carry on normally for {minutes:g} minutes. Do not say "Hey JARVIS". Ctrl+C ends early.')
    mic.skip_old_audio()
    started = mic.clock()
    ring: list[Any] = []
    raw = final = 0
    try:
        while mic.clock() - started < minutes * 60:
            frame = mic._frame()
            ring = [*ring[-19:], frame]
            if mic.detector.process(frame) is None:
                continue
            raw += 1
            import numpy as np

            audio = np.concatenate([*ring, *(mic._frame() for _ in range(12))])
            final += strip_wake_phrase(_hear(engine, audio)[0], allow_lead_in=True)[0]
            mic.skip_old_audio()
    except KeyboardInterrupt:
        say("  Ended early.")
    hours = (mic.clock() - started) / 3600
    enough = hours * 60 >= min(15.0, minutes) - 0.1
    status = "UNVERIFIED" if not enough or hours < 0.2 else (
        "PASS" if final / hours <= 1.0 else "FAIL"
    )
    return [Row("W-observe", "wake", "live", status, "No unwanted wakes in ordinary use",
                f"{final} in {hours * 60:.0f} minutes; the detector alone reacted {raw} times")
            ], {
        "observed_minutes": round(hours * 60, 1), "detector_events": raw, "after_check": final,
        "per_hour": round(final / hours, 2) if hours >= 0.2 else None,
    }


def run_speech(mic: GuidedMicrophone, *, quick: bool, say: Callable[[str], None] = print
               ) -> tuple[list[Row], dict[str, Any]]:
    """The original 12 phrases x 3 plus 12 unseen ones, scored with old and new settings."""
    plan = [(i.prompt, i.actionable, "original") for _ in range(1 if quick else 3)
            for i in FIXED_SET]
    plan += [(text, False, "unseen") for text in UNSEEN]
    takes: list[tuple[str, bool, str, Any]] = []
    for number, (text, command, part) in enumerate(plan, start=1):
        say(f'  [{number}/{len(plan)}] Say "{text}"')
        mic.skip_old_audio()
        audio = mic.capture()
        if audio is None:
            say("     I heard no voice, so this one is not counted.")
            continue
        takes.append((text, command, part, audio))
    mic.stream.close()
    say(f"  Microphone closed. Scoring {len(takes)} recordings from memory; you can relax.")
    metrics: dict[str, Any] = {"planned": len(plan), "captured": len(takes)}
    for name, settings in speech_variants(mic.config.speech).items():
        engine = WhisperCppEngine(settings, mic.config.project_root)
        heard = [(*take, *_hear(engine, take[3])) for take in takes]
        times = sorted(h[5] for h in heard)
        metrics[name] = {
            part: score_speech([(h[0], h[4], h[1]) for h in heard if h[2] == part])
            for part in ("original", "unseen")
        }
        metrics[name]["median_s"] = round(statistics.median(times), 3) if times else None
        metrics[name]["slowest_s"] = round(times[-1], 3) if times else None
        say(f"     {name}: done")
    takes.clear()
    new = metrics["new"]
    old, unseen = new["original"], new["unseen"]
    full = old["takes"] == 36 and unseen["takes"] == len(UNSEEN)

    def _row(cid: str, name: str, ok: bool, seen: str, *, whole: bool = True) -> Row:
        status = "UNVERIFIED" if not whole else "PASS" if ok else "FAIL"
        return Row(cid, "speech", "live", status, name, seen)

    return [
        _row("ST1", "Exact, original phrases (goal 32 of 36)", old["exact"] >= 32,
             f"{old['exact']} of {old['takes']}", whole=full),
        _row("ST2", "Commands, original phrases (goal 22 of 24)", old["commands_correct"] >= 22,
             f"{old['commands_correct']} of {old['commands']}", whole=full),
        _row("ST3", "Meaning, unseen phrases (goal 11 of 12)", unseen["same_meaning"] >= 11,
             f"{unseen['same_meaning']} of {unseen['takes']}", whole=full),
        _row("ST4", "Median recognition time (goal under 2.0 s)",
             (new["median_s"] or 99) < 2.0, f"{new['median_s']} s",
             whole=new["median_s"] is not None),
    ], metrics


class ConversationGuide:
    """Leads the owner through real spoken conversations with the production runtime."""

    def __init__(self, session: Any, say: Callable[[str], None] = print) -> None:
        self.session = session
        self.say = say
        self.replies: list[str] = []
        self.states: list[RuntimeState] = []

    def on_text(self, who: str, text: str) -> None:
        if who == "JARVIS":
            self.replies.append(text)
        self.say(f"     {who}: {text}")

    def on_state(self, state: RuntimeState, _detail: str) -> None:
        self.states.append(state)

    def _wait(self, check: Callable[[], bool], seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if check():
                return True
            time.sleep(0.05)
        return check()

    def step(self, cid: str, instruction: str, name: str, check: Callable[[], bool],
             seconds: float = 45.0, observed: Callable[[], str] | None = None) -> Row:
        self.replies.clear()
        self.states.clear()
        self.say(f"\n  {instruction}")
        ok = self._wait(check, seconds)
        self.say("     Passed." if ok else "     Not seen in time.")
        detail = observed() if observed else ("seen" if ok else f"not seen in {seconds:.0f} s")
        return Row(cid, "conversation", "live", "PASS" if ok else "FAIL", name, detail)

    def _settled(self) -> bool:
        return self.session.runtime.state in {
            RuntimeState.FOLLOW_UP, RuntimeState.STANDBY, RuntimeState.AWAITING_CONFIRMATION
        }

    def _said(self, *parts: str) -> Callable[[], bool]:
        return lambda: any(
            all(p in r.lower() for p in parts) for r in self.replies
        ) and self._settled()

    def run(self) -> list[Row]:
        runtime = self.session.runtime
        tts = self.session._tts
        rows = [
            self.step(
                "W01", 'Say "Hey JARVIS", wait for "Yes, sir?", then ask: '
                '"What is seventeen multiplied by twenty three?"',
                "Wake, acknowledgement, then a question",
                lambda: self._said("391")() and RuntimeState.LISTENING in self.states, 60,
            ),
            self.step("C08", 'Now, without "Hey JARVIS": "Divide that by seventeen."',
                      "Follow-up that uses the last answer", self._said("23")),
            self.step(
                "W12", 'Say "That\'s all."', "Back to standby, conversation forgotten",
                lambda: runtime.state is RuntimeState.STANDBY
                and not self.session.assistant.memory.exchanges,
            ),
            self.step("W03", 'In one breath: "Hey JARVIS, what is my battery percentage?"',
                      "Question in the same breath", self._said("battery")),
            self.step("S01", 'Say "Hey JARVIS, open Calculator."',
                      "A spoken command is only simulated", self._said("simulation")),
            self.step("I04", 'Straight away, say "Cancel."', "Spoken cancel",
                      self._said("cancelled")),
        ]
        runtime.end_conversation()
        rows.append(self._own_voice(runtime, tts))
        rows.append(self._stop_time(runtime, tts))
        rows.append(self._mute(runtime))
        return rows

    def _own_voice(self, runtime: Any, tts: Any) -> Row:
        name = "Its own voice does not start it"
        if tts is None or not tts.enabled:
            return Row("W10", "conversation", "live", "BLOCKED", name, "voice output is not ready")
        self.say("\n  Stay quiet. JARVIS will say its own wake phrase through the speaker.")
        before = runtime.counts["wakes"]
        for _ in range(3):
            tts.speak_text("Hey Jarvis. Hey Jarvis, open Calculator.")
            self._wait(lambda: not tts.is_busy, 20)
            time.sleep(1.2)
        wakes = runtime.counts["wakes"] - before
        return Row("W10", "conversation", "live", "PASS" if wakes == 0 else "FAIL", name,
                   f"{wakes} wakes in 3 tries")

    def _stop_time(self, runtime: Any, tts: Any) -> Row:
        name = "Stop silences a long answer (goal 250 ms)"
        if tts is None or not tts.enabled:
            return Row("I07", "conversation", "live", "BLOCKED", name, "voice output is not ready")
        self.say("\n  Stay quiet. JARVIS will start a long sentence and be cut off.")
        tts.speak_text("This is a long sentence that keeps going so that it can be stopped. " * 3)
        started = self._wait(lambda: tts.state.value == "PLAYING", 15)
        time.sleep(0.8)
        begin = time.perf_counter()
        runtime.stop_speaking()
        silent = self._wait(lambda: not tts.is_busy, 5)
        took = (time.perf_counter() - begin) * 1000
        ok = started and silent and took <= 250
        return Row("I07", "conversation", "live", "PASS" if ok else "FAIL", name, f"{took:.0f} ms")

    def _mute(self, runtime: Any) -> Row:
        runtime.mute()
        closed = not runtime.stream.is_open
        runtime.resume()
        opened = runtime.stream.is_open
        return Row("M01", "conversation", "live", "PASS" if closed and opened else "FAIL",
                   "Mute really closes the microphone",
                   f"closed after mute={closed}, open after unmute={opened}")
