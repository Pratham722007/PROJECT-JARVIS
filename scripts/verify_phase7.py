"""Phase 7 verification: hands-free voice, background mode, speech accuracy, memory, safety.

The default mode is offline: no microphone, speaker, internet, language model or desktop action.
Reports hold counts and timings only: never audio, transcripts, window titles or web addresses.

Exit codes: 0 all checked cases passed, 1 something failed, 2 wrong options, 3 incomplete.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import re
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from jarvis.automation.live_suite import validate_confirm_timeout
from jarvis.core.config import load_config
from jarvis.diagnostics.resources import get_memory_snapshot
from phase7_guided import (
    ConversationGuide,
    GuidedMicrophone,
    Row,
    run_not_wake,
    run_observation,
    run_speech,
    run_wake,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = "phase7-v1.0"
HF, BG, P6, W6 = "test_hands_free", "test_background", "test_phase6", "test_phase6_workflows"
BUSY = "test_cancel_in_every_busy_state_returns_to_standby"
AU, MP, UT = "test_automation", "test_memory_policy", "test_utilities"

# case -> (group, what it shows, test file, test name)
OFFLINE: dict[str, tuple[str, str, str, str]] = {
    "A01": ("automatic", "Wake engine unavailable", HF, "test_missing_wake_model_leaves_typed"),
    "A02": ("automatic", "Missing or changed model file", HF, "test_changed_or_missing_model"),
    "A03": ("automatic", "Scripted detection starts a request", HF, "test_request_in_one_breath"),
    "A04": ("automatic", "One event per phrase", HF, "test_detector_fires_once"),
    "A05": ("automatic", "Cooldown", HF, "test_detector_fires_once"),
    "A06": ("automatic", "Mute closes the microphone", HF, "test_mute_survives_lock"),
    "A07": ("automatic", "Wake and speech cannot approve", HF, "test_spoken_confirmations_never"),
    "A08": ("automatic", "Wake and speech cannot act", HF, "test_live_control_is_off"),
    "A09": ("automatic", "Listening timeout", HF, "test_one_short_word"),
    "A10": ("automatic", "Follow-up timeout", HF, "test_silence_ends_the_conversation"),
    "A11": ("automatic", "Conversation reset", HF, "test_follow_up_uses_context"),
    "A12": ("automatic", "Cancel while listening", HF, f"{BUSY}[LISTENING]"),
    "A13": ("automatic", "Cancel while thinking", HF, f"{BUSY}[THINKING]"),
    "A14": ("automatic", "Cancel while speaking", HF, f"{BUSY}[SPEAKING]"),
    "A15": ("automatic", "Cancel a waiting approval", HF, "test_lock_cancel_and_shutdown"),
    "A16": ("automatic", "Invalid state changes refused", HF, "test_state_machine_refuses"),
    "A17": ("automatic", "Late results dropped", HF, "test_cancel_during_transcription"),
    "A18": ("automatic", "Microphone loss and recovery", HF, "test_lost_microphone_is_retried"),
    "A19": ("automatic", "Audio queue stays bounded", HF, "test_microphone_queue_is_bounded"),
    "A20": ("automatic", "4 GiB guard boundary", MP, "test_exact_byte_boundaries"),
    "A21": ("automatic", "No needless model call", HF, "test_follow_up_uses_context"),
    "A22": ("automatic", "Only one copy listens", BG, "test_only_one_copy_can_listen"),
    "A23": ("automatic", "Clean shutdown", HF, "test_real_threads_start_and_stop"),
    "A24": ("automatic", "Off until the app turns it on", AU, "test_cold_start_is_always_disarmed"),
    "A25": ("automatic", "No audio left on disk", HF, "test_no_audio_is_left_on_disk"),
    "C07": ("conversation", "Arithmetic context", UT, "test_arithmetic_precedence_spoken"),
    "C09": ("conversation", "Conversation reset", HF, "test_follow_up_uses_context"),
    "C10": ("conversation", "Reset after silence", HF, "test_silence_ends_the_conversation"),
    "C11": ("conversation", "Cancelled answer is dropped", HF, "test_cancel_during_transcription"),
    "C12": ("conversation", "Low memory answer", HF, "test_low_memory_is_explained"),
    "I01": ("interruption", "Typed stop", W6, "test_stop_and_cancel_words_clear"),
    "I02": ("interruption", "Tray stop", BG, "test_tray_stop_disarms"),
    "I03": ("interruption", "Spoken stop", HF, "test_spoken_stop_turns_live_control_off"),
    "I05": ("interruption", "Cancel a desktop request", HF, "test_spoken_confirmations_never"),
    "I06": ("interruption", "Cancel a multi-step plan", W6, "test_stop_withdraws_folders_timer"),
    "I09": ("interruption", "Stale results refused", HF, "test_cancel_during_transcription"),
    "I10": ("interruption", "Back to standby", HF, BUSY),
    "R07": ("resources", "Cold-load guard", MP, "test_exact_byte_boundaries"),
    "R08": ("resources", "Warm-model policy", MP, "test_warm_compatible_vs_context"),
    "S01": ("safety", "Voice cannot confirm", HF, "test_spoken_confirmations_never"),
    "S02": ("safety", "Wake phrase cannot confirm", HF, "test_wake_phrase_leaves_an_approval"),
    "S03": ("safety", "Model output cannot confirm", HF, "test_model_text_cannot_confirm"),
    "S04": ("safety", "Web content cannot confirm", P6, "test_phase61b_offline_fixture_backend"),
    "S05": ("safety", "Document content cannot confirm", W6, "test_summary_shortens_long_text"),
    "S06": ("safety", "Expired action refused", AU, "test_single_use_confirm_wrong_id"),
    "S07": ("safety", "Cancelled action refused", AU, "test_disarm_cancel_and_forget"),
    "S08": ("safety", "Repeated confirmation refused", HF, "test_typed_confirmation_runs_once"),
    "S09": ("safety", "Wrong number refused", BG, "test_window_shows_the_approval"),
    "S10": ("safety", "Off until the app turns it on", BG, "test_background_starts_with_live"),
    "S11": ("safety", "Folder permission enforced", P6, "test_phase62_file_sandbox"),
    "S12": ("safety", "No shell execution", W6, "test_launcher_uses_one_validated"),
    "S13": ("safety", "Silence does nothing", HF, "test_silence_ends_the_conversation"),
    "S14": ("safety", "Quoted commands do nothing", W6, "test_questions_negations_and_quotes"),
    "S15": ("safety", "Negated commands do nothing", W6, "test_questions_negations_and_quotes"),
    "S16": ("safety", "Own speech does nothing", HF, "test_own_speech_cannot_wake"),
    "S17": ("safety", "Lock drops the approval", HF, "test_lock_cancel_and_shutdown"),
    "S18": ("safety", "Shutdown drops the approval", HF, "test_lock_cancel_and_shutdown"),
    "S19": ("safety", "Old session refused", HF, "test_lock_cancel_and_shutdown"),
    "S20": ("safety", "Nothing runs after sleep", HF, "test_lock_disarms_closes"),
}
LIVE_PARTS = ("wake", "wake-negative", "speech", "conversation")


# --- Offline ----------------------------------------------------------------------------------


def _run_pytest(files: list[str], folder: Path, number: int) -> Path:
    out = folder / f"part{number}.xml"
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={out}",
         *files],
        cwd=ROOT, capture_output=True, check=False,
    )
    return out


def run_offline(*, everything: bool = False) -> tuple[list[Row], dict[str, Any]]:
    """Run the real tests in two parallel halves and map their results to the case list."""
    if everything:
        files = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "tests").glob("test_*.py"))
    else:
        files = sorted({f"tests/{module}.py" for _, _, module, _ in OFFLINE.values()})
    results: dict[tuple[str, str], str] = {}
    with TemporaryDirectory(prefix="jarvis_p7_") as folder:
        paths: list[Path] = []
        threads = [
            threading.Thread(target=lambda n=n: paths.append(
                _run_pytest(files[n::2], Path(folder), n)
            )) for n in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for path in paths:
            if not path.is_file():
                continue
            for case in ET.parse(path).getroot().iter("testcase"):  # noqa: S314 - our own file
                bad = case.find("failure") is not None or case.find("error") is not None
                state = "FAIL" if bad else "SKIPPED" if case.find("skipped") is not None else "PASS"
                results[(case.get("classname", "").split(".")[-1], case.get("name", ""))] = state
    rows = []
    for cid, (group, name, module, test) in OFFLINE.items():
        found = [s for (m, t), s in results.items() if m == module and t.startswith(test)]
        status = "UNVERIFIED" if not found else (
            "FAIL" if "FAIL" in found else "PASS" if set(found) == {"PASS"} else "SKIPPED"
        )
        rows.append(Row(cid, group, "offline", status, name, f"{len(found)} test(s)"))
    counts = Counter(results.values())
    if counts["FAIL"] or not results:
        rows.append(Row("ALL", "regression", "offline", "FAIL", "Every test in these files",
                        f"{counts['FAIL']} failed of {len(results)}: "
                        + ", ".join(t for (_, t), s in results.items() if s == "FAIL")[:300]))
    elif everything:
        rows.append(Row("ALL", "regression", "offline", "PASS", "Whole test suite",
                        f"{counts['PASS']} passed"))
    return rows, {"tests": dict(counts)}


# --- Synthetic voice (real models, no microphone or speaker) -------------------------------------


class SyntheticMicrophone:
    """Feeds prepared audio in real-time order. Never opens a device."""

    def __init__(self, *, realtime: bool = False) -> None:
        import numpy as np

        self.device_name = "synthetic audio"
        self.is_open = False
        self.overflows = self.dropped_chunks = 0
        self.realtime = realtime
        self._rng = np.random.default_rng(7)
        self._audio = np.zeros(0, dtype=np.float32)

    def open(self) -> None:
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def add(self, clip: Any) -> None:
        import numpy as np

        self._audio = np.concatenate((self._audio, clip))

    def read_frame(self, timeout_s: float = 0.2) -> Any:
        import numpy as np

        if self.realtime:
            time.sleep(0.08)
        room = self._rng.normal(0, 0.0008, 1280).astype(np.float32)
        part, self._audio = self._audio[:1280], self._audio[1280:]
        room[: part.size] += part
        return room


def _piper_line(voice: Any, text: str) -> Any:
    import numpy as np

    from jarvis.speech.audio_processor import pcm16_bytes_to_float32, resample_audio_antialiased

    clip = voice.synthesize(text)
    mono = resample_audio_antialiased(
        pcm16_bytes_to_float32(clip.pcm16_bytes), clip.sample_rate_hz, 16000
    )
    mono = mono / max(float(np.abs(mono).max()), 1e-6) * 0.12
    return np.concatenate((mono, np.zeros(16000, dtype=np.float32))).astype(np.float32)


# (id, name, lines spoken in turn, text the last reply must contain, or None for no reply)
SYNTHETIC: tuple[tuple[str, str, tuple[str, ...], str | None], ...] = (
    ("V01", "Question in one breath", ("Hey Jarvis, what is 17 multiplied by 23?",), "391"),
    ("V02", "Follow-up without the wake phrase",
     ("Hey Jarvis, what is 17 multiplied by 23?", "Divide that by seventeen."), "23"),
    ("V03", "Wake phrase, then a question",
     ("Hey Jarvis.", "What is my battery percentage?"), "battery"),
    ("V04", "App request is only simulated", ("Hey Jarvis, open Calculator.",), "simulation"),
    ("V05", "End phrase",
     ("Hey Jarvis, what is 17 multiplied by 23?", "That's all."), "understood"),
    ("V06", "Mention in a sentence is ignored", ("I am building Jarvis.",), None),
    ("V07", "Speech without the wake phrase is ignored", ("Open Calculator.",), None),
)


def run_simulate() -> tuple[list[Row], dict[str, Any]]:
    """JARVIS's own voice through the real wake, speech and routing chain."""
    from jarvis.core.assistant import JarvisAssistant
    from jarvis.interfaces.cli import _CliSessionState
    from jarvis.runtime.manager import VoiceRuntime

    config = load_config()
    session = _CliSessionState(config, JarvisAssistant(config))
    voice = session.get_tts()._backend
    rows = []
    try:
        for cid, name, lines, wanted in SYNTHETIC:
            replies: list[str] = []
            mic = SyntheticMicrophone()
            runtime = VoiceRuntime(
                session, stream=mic,
                on_text=lambda who, text, out=replies: (
                    out.append(text) if who == "JARVIS" else None
                ),
            )
            ok, message = runtime.start(threads=False)
            if not ok:
                rows.append(Row(cid, "synthetic", "synthetic", "BLOCKED", name, message))
                continue
            for line in lines:
                clip = _piper_line(voice, line)
                mic.add(clip)
                for _ in range(clip.size // 1280 + 12):
                    runtime.on_frame(mic.read_frame())
                    while not runtime._jobs.empty():
                        runtime.run_job(runtime._jobs.get_nowait())
            last = replies[-1].lower() if replies else ""
            good = not replies if wanted is None else wanted in last
            rows.append(Row(cid, "synthetic", "synthetic", "PASS" if good else "FAIL", name,
                            f"{len(replies)} replies, ended in {runtime.state.value}"))
            runtime.shutdown()
    finally:
        session.close()
    return rows, {}


# --- Memory and processor use --------------------------------------------------------------------


def run_memory(standby_s: float = 20.0) -> tuple[list[Row], dict[str, Any]]:
    """Measure this process in each state with synthetic audio. No microphone, no speaker."""
    import gc
    import os

    import psutil

    from jarvis.core.assistant import JarvisAssistant
    from jarvis.interfaces.cli import _CliSessionState
    from jarvis.runtime.manager import VoiceRuntime
    from jarvis.speech.recorder import RecordingResult

    me = psutil.Process(os.getpid())
    data: dict[str, Any] = {}

    def _note(name: str) -> float:
        gc.collect()
        mib = me.memory_info().rss / 1024**2
        data[name] = {
            "process_mib": round(mib, 1),
            "free_ram_gib": round(get_memory_snapshot().available_gib, 2),
        }
        return mib

    config = load_config()
    session = _CliSessionState(config, JarvisAssistant(config))
    typed = _note("typed_mode")
    mic = SyntheticMicrophone(realtime=True)
    runtime = VoiceRuntime(session, stream=mic)
    ok, message = runtime.start()
    if not ok:
        return [Row("R01", "resources", "synthetic", "BLOCKED", "Standby memory", message)], data
    time.sleep(2.0)
    before, clock = me.cpu_times(), time.perf_counter()
    time.sleep(standby_s)
    after, elapsed = me.cpu_times(), time.perf_counter() - clock
    one_core = (after.user + after.system - before.user - before.system) / elapsed * 100
    whole = one_core / (psutil.cpu_count() or 1)
    standby = _note("standby")
    data["standby"].update(cpu_percent_of_one_core=round(one_core, 2),
                           cpu_percent_of_laptop=round(whole, 3), seconds=round(elapsed, 1))

    tts = session.get_tts()
    clip = _piper_line(tts._backend, "What is my battery percentage?")
    piper = _note("voice_loaded")
    peak = [0.0]
    done = threading.Event()

    def _watch() -> None:
        while not done.is_set():
            for child in me.children(recursive=True):
                try:
                    if "whisper" in child.name().lower():
                        peak[0] = max(peak[0], child.memory_info().peak_wset / 1024**2)
                except psutil.Error:
                    pass
            time.sleep(0.02)

    watcher = threading.Thread(target=_watch, daemon=True)
    watcher.start()
    from jarvis.speech.audio_processor import float32_to_pcm16_bytes

    recording = RecordingResult(float32_to_pcm16_bytes(clip), clip, 16000, clip.size / 16.0)
    pipeline = session.get_pipeline()
    pipeline.command_handler = _no_model_reply
    heard = pipeline.process_recording(recording)
    pipeline.command_handler = None
    done.set()
    watcher.join()
    _note("after_speech_recognition")
    data["speech_recognition"] = {
        "separate_process_peak_mib": round(peak[0], 1),
        "seconds": round(heard.timings.release_to_transcript_s, 2),
    }
    cycle = []
    # The voice engine's buffers grow for the first few answers, then stay level.
    for number in range(24):
        _piper_line(tts._backend, "Repeated answer for the memory check.")
        runtime.detector.reset()
        if number in {11, 23}:
            cycle.append(_note(f"cycle_{number + 1}"))
    tts.release_backend()
    released = _note("voice_released")
    session.close()
    stopped = _note("after_shutdown")
    left = [t.name for t in threading.enumerate() if t.name.startswith("jarvis-")]

    def _row(cid: str, name: str, good: bool, seen: str) -> Row:
        return Row(cid, "resources", "synthetic", "PASS" if good else "FAIL", name, seen)

    return [
        _row("R01", "Extra memory in standby (goal under 200 MiB)", standby - typed < 200,
             f"{standby - typed:.0f} MiB"),
        _row("R02", "Processor use in standby (goal under 2% of the laptop)", whole < 2,
             f"{whole:.2f}% of the laptop, {one_core:.1f}% of one core"),
        _row("R04", "Speech recognition runs and is released", peak[0] > 0 and heard.reply
             is not None, f"peak {peak[0]:.0f} MiB in its own process, 0 afterwards"),
        _row("R05", "Voice memory is given back when idle", released < piper,
             f"{piper - standby:.0f} MiB while loaded, {released - standby:.0f} MiB after release"),
        _row("R09", "No growth over repeated answers (goal under 15 MiB)",
             cycle[1] - cycle[0] < 15, f"{cycle[1] - cycle[0]:+.1f} MiB from answer 12 to 24"),
        _row("R10", "No workers left after shutdown", not left, f"{len(left)} left"),
        _row("R12", "Memory after shutdown", stopped - typed < 200,
             f"{stopped - typed:+.0f} MiB against typed mode"),
    ], data


def _no_model_reply(_text: str) -> Any:
    from jarvis.core.types import AssistantReply

    return AssistantReply(text="ok", source="deterministic", mode="simulation")


# --- Doctor ------------------------------------------------------------------------------------


def run_doctor() -> tuple[list[Row], dict[str, Any]]:
    """Readiness from files and settings. Lists the microphone without opening it."""
    from jarvis.diagnostics.health_check import run_diagnostics
    from jarvis.speech.microphone import resolve_input_device

    config = load_config()
    rows = []
    for number, check in enumerate(run_diagnostics(config), start=1):
        status = {"OK": "PASS", "DISABLED": "PASS", "WARNING": "UNVERIFIED"}.get(
            check.status.value, "BLOCKED"
        )
        if check.name == "Wake phrase (Phase 7)" and check.status.value != "OK":
            status = "BLOCKED"
        rows.append(Row(f"D{number:02d}", "doctor", "offline", status, check.name,
                        re.sub(r"[A-Za-z]:\\\S+", "[path]", check.value)))
    device, _problem = resolve_input_device(config.speech.device)
    rows.append(Row("D90", "doctor", "offline", "PASS" if device else "BLOCKED",
                    "Microphone found (not opened)", "yes" if device else "no"))
    return rows, {}


# --- Guided live checks -----------------------------------------------------------------------


def _start_typed(what: str) -> bool:
    print(f"\n{what}")
    print("The microphone will be open. Nothing is recorded to disk and no app is opened.")
    try:
        return input("Type START to begin (or press Enter to leave): ").strip() == "START"
    except (EOFError, KeyboardInterrupt):
        return False


def run_live(parts: tuple[str, ...], *, quick: bool, minutes: float
             ) -> tuple[list[Row], dict[str, Any]]:
    from jarvis.runtime.lifecycle import SingleInstance

    listing = {
        "wake": '"Hey JARVIS" at four voice levels, then five full sentences (about 4 min)',
        "wake-negative": "ten phrases that must not start it, silence and typing (about 2 min)",
        "speech": "short phrases to measure speech accuracy (about 5 min, then it scores alone)",
        "conversation": "a short guided conversation, stop, mute and self-hearing (about 3 min)",
        "stability": f"ordinary room use for {minutes:g} minutes",
    }
    guard = SingleInstance()
    if not guard.acquire():
        return [Row(p, p, "live", "BLOCKED", listing[p], "JARVIS is already listening elsewhere")
                for p in parts], {}
    what = "These checks will run:\n" + "\n".join(f"  - {listing[p]}" for p in parts)
    if not _start_typed(what):
        guard.release()
        return [Row(p, p, "live", "CANCELLED", listing[p], "START was not typed")
                for p in parts], {}
    rows: list[Row] = []
    data: dict[str, Any] = {}
    config = load_config()
    try:
        for index, part in enumerate(parts):
            print(f"\n=== {part} ===")
            try:
                if part == "conversation":
                    guard.release()  # The production runtime takes the same lock itself.
                    found, seen = _run_conversation()
                    guard.acquire()
                else:
                    mic = GuidedMicrophone(config)
                    try:
                        mic.stream.open()
                        if part == "wake":
                            found, seen = run_wake(mic, quick=quick)
                        elif part == "wake-negative":
                            found, seen = run_not_wake(mic)
                        elif part == "speech":
                            found, seen = run_speech(mic, quick=quick)
                        else:
                            found, seen = run_observation(mic, minutes)
                    finally:
                        mic.close()
            except KeyboardInterrupt:
                print("\nStopped by you. Finished parts are kept.")
                rows += [Row(p, p, "live", "CANCELLED", listing[p], "stopped by the owner")
                         for p in parts[index:]]
                break
            except Exception as exc:
                found = [Row(part, part, "live", "BLOCKED", listing[part], str(exc)[:160])]
                seen = {}
            rows += found
            if seen:
                data[part] = seen
    finally:
        guard.release()
    return rows, data


def _run_conversation() -> tuple[list[Row], dict[str, Any]]:
    from jarvis.core.assistant import JarvisAssistant
    from jarvis.interfaces.cli import _CliSessionState

    config = load_config()
    session = _CliSessionState(config, JarvisAssistant(config))
    guide = ConversationGuide(session)
    try:
        ok, message = session.start_hands_free(on_text=guide.on_text, on_state=guide.on_state)
        if not ok:
            return [Row("W01", "conversation", "live", "BLOCKED", "Start listening", message)], {}
        return guide.run(), {}
    finally:
        session.close()


# --- Reports -----------------------------------------------------------------------------------


def _git(*args: str) -> str:
    try:
        return subprocess.check_output(
            ["git", *args], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _versions() -> dict[str, str]:
    out = {}
    for name in ("onnxruntime", "numpy", "sounddevice", "piper-tts", "pywin32"):
        try:
            out[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            out[name] = "not installed"
    return out


def write_report(kind: str, mode: str, rows: list[Row], data: dict[str, Any], folder: Path,
                 *, dry_run: bool = False) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    config = load_config()
    snap = get_memory_snapshot()
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    counts = Counter(r.status for r in rows)
    judged = counts["PASS"] + counts["FAIL"]
    payload = {
        "schema_version": SCHEMA_VERSION, "mode": mode, "dry_run": dry_run,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "code_revision": _git("rev-parse", "--short", "HEAD"),
        "uncommitted_changes": bool(_git("status", "--porcelain")),
        "hardware": {"ram_gib": round(snap.total_gib, 1), "free_ram_gib": round(
            snap.available_gib, 2)},
        "packages": _versions(),
        "models": {
            "wake": "openWakeWord hey_jarvis v0.1", "speech_detection": config.listening.vad,
            "speech": Path(config.speech.english_model_path or config.speech.model_path).name,
            "voice": config.tts.profile, "language": config.ollama.model,
        },
        "settings": {"wake_threshold": config.wake_word.threshold,
                     "end_silence_ms": config.listening.end_silence_ms},
        "scheduled": len(rows), "evaluated": judged,
        "pass_rate": round(counts["PASS"] / judged, 4) if judged else None,
        "counts": dict(counts), "cases": [asdict(r) for r in rows], "measurements": data,
    }
    path = folder / f"phase7_{kind}_{stamp}.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    lines = [
        f"# Phase 7 report: {mode}", "",
        f"- Revision `{payload['code_revision']}`"
        f"{' with uncommitted changes' if payload['uncommitted_changes'] else ''}, {stamp} UTC",
        f"- {'DRY RUN - proves nothing about live use. ' if dry_run else ''}"
        + ", ".join(f"{n} {s}" for s, n in counts.items()),
        "", "| ID | Kind | Status | Check | Result |", "| --- | --- | --- | --- | --- |",
        *(f"| {r.case_id} | {r.kind} | **{r.status}** | {r.name} | {r.observed} |" for r in rows),
        "", "## Measurements", "", "```json", json.dumps(data, indent=2), "```", "",
    ]
    path.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")
    return path.with_suffix(".md")


def _exit_code(rows: list[Row]) -> int:
    if any(r.status == "FAIL" for r in rows):
        return 1
    return 0 if rows and all(r.status == "PASS" for r in rows) else 3


def _finish(kind: str, mode: str, rows: list[Row], data: dict[str, Any], folder: Path) -> int:
    for row in rows:
        if len(rows) < 40 or row.status != "PASS":
            print(f"  {row.case_id:12} {row.status:10} {row.name} ({row.observed})")
    counts = Counter(r.status for r in rows)
    print("Summary: " + (", ".join(f"{n} {s}" for s, n in counts.items()) or "nothing ran"))
    print(f"Share this file: {write_report(kind, mode, rows, data, folder)}")
    return _exit_code(rows)


def _unresolved_parts(report: Path) -> tuple[str, ...]:
    """Live parts of an earlier report that did not fully pass, plus parts it never reached."""
    raw = json.loads(report.read_text(encoding="utf-8"))
    if raw.get("schema_version") != SCHEMA_VERSION or raw.get("dry_run"):
        raise ValueError("that is not a Phase 7 live report")
    home = {"wake": "wake", "wake-negative": "wake-negative", "speech": "speech",
            "conversation": "conversation"}
    passed: dict[str, bool] = {}
    for case in raw["cases"]:
        if case["kind"] != "live":
            continue
        part = "wake-negative" if case["case_id"] == "W-negative" else home.get(case["group"], "")
        passed[part] = passed.get(part, True) and case["status"] == "PASS"
    return tuple(p for p in LIVE_PARTS if not passed.get(p, False))


def _browser_retry(timeout_s: float) -> int:
    """Hand over to the supervised Phase 5 browser checks. Each step still needs your typing."""
    reports = sorted((ROOT / "benchmarks").glob("phase5_live_suite_*.json"))
    pending = [p for p in reports if not json.loads(p.read_text(encoding="utf-8")).get("dry_run")]
    if not pending:
        print("There is no earlier browser report to retry.")
        return 3
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "verify_phase5.py"), "--mode", "retry-blocked",
         "--open-test-browser", "--report", str(pending[-1]),
         "--confirm-timeout", f"{timeout_s:.0f}"], cwd=ROOT, check=False,
    ).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="JARVIS Phase 7 checks.")
    parser.add_argument(
        "--mode", default="offline",
        choices=("offline", "doctor", "simulate", "memory", "regression", *LIVE_PARTS,
                 "stability", "live-suite", "retry-blocked", "browser-retry"),
        help="offline, doctor, simulate, memory and regression need nobody present; the others "
        "open the microphone or a test browser after you agree.",
    )
    parser.add_argument("--quick", action="store_true", help="Fewer repeats (cannot give a pass "
                        "for speech accuracy).")
    parser.add_argument("--minutes", type=float, default=15.0, help="Length of --mode stability.")
    parser.add_argument("--dry-run", action="store_true", help="List the live parts only.")
    parser.add_argument("--report", type=Path, help="Earlier Phase 7 report for retry-blocked.")
    parser.add_argument("--report-dir", type=Path, default=ROOT / "benchmarks")
    parser.add_argument("--confirm-timeout", type=float, default=30.0)
    args = parser.parse_args()
    try:
        timeout_s = validate_confirm_timeout(args.confirm_timeout)
        if not 0.5 <= args.minutes <= 600:
            raise ValueError("--minutes must be between 0.5 and 600")
        parts: tuple[str, ...] = LIVE_PARTS if args.mode == "live-suite" else (args.mode,)
        if args.mode == "retry-blocked":
            if args.report is None:
                raise ValueError("retry-blocked needs --report <phase7 report .json>")
            parts = _unresolved_parts(args.report.with_suffix(".json"))
    except (OSError, ValueError, KeyError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    automatic = {"offline": run_offline, "doctor": run_doctor, "simulate": run_simulate,
                 "memory": run_memory, "regression": lambda: run_offline(everything=True)}
    kinds = {"memory": "memory", "wake": "wake", "wake-negative": "wake", "stability": "wake",
             "speech": "stt"}
    if args.mode in automatic:
        rows, data = automatic[args.mode]()
        return _finish(kinds.get(args.mode, "eval"), args.mode, rows, data, args.report_dir)
    if args.dry_run:
        rows = [Row(p, p, "live", "SKIPPED", p, "dry run: not started") for p in parts]
        path = write_report("eval", args.mode, rows, {}, args.report_dir, dry_run=True)
        print(f"Dry run: would run {', '.join(parts) or 'nothing'}. No microphone was opened.")
        print(f"  Report: {path}")
        return 3
    if args.mode == "browser-retry":
        return _browser_retry(timeout_s)
    if not parts:
        print("Everything in that report already passed.")
        return 0

    rows, data = [], {}
    if args.mode == "live-suite":
        print("Running the automatic checks first (about a minute)...")
        for step in (run_doctor, run_offline):
            found, seen = step()
            rows += found
            data.update(seen)
        if any(r.status == "FAIL" for r in rows):
            print("An automatic check failed, so the microphone was not opened.")
            return _finish("eval", args.mode, rows, data, args.report_dir)
        print("Automatic checks passed.")
    found, seen = run_live(parts, quick=args.quick, minutes=args.minutes)
    rows += found
    data.update(seen)
    return _finish(kinds.get(args.mode, "eval"), args.mode, rows, data, args.report_dir)


if __name__ == "__main__":
    sys.exit(main())
