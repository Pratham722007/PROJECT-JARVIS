"""Lightweight terminal CLI for JARVIS (Phase 1 + Phase 2 opt-in voice controls).

Text mode is the default. Optional audio packages (`sounddevice`, `numpy`) are NEVER
imported at startup so typed usage works cleanly even when voice dependencies are absent.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from jarvis import __app_name__, __version__
from jarvis.ai.ollama_client import server_manager_for
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import JarvisConfig, StartupConfig, load_config
from jarvis.core.exceptions import JarvisError, OllamaError
from jarvis.core.logging_config import get_logger, setup_logging
from jarvis.diagnostics.health_check import format_report_text, report_to_dict, run_diagnostics
from jarvis.diagnostics.resources import get_memory_snapshot
from jarvis.personal.profile import FILE_NAME, load_profile, with_names
from jarvis.runtime.phrases import parse_screen_command, strip_address

logger = get_logger("interfaces.cli")

HELP_TEXT = """Available slash commands:
  /help              Show this help message

Just say or type what you want (more in docs/everyday_commands.md):
  open, minimize, maximize or close any app         search lofi music on YouTube
  play Kesariya on Spotify                          write buy milk in Notepad
  ask ChatGPT what is photosynthesis                send it   (or "... and send it")

Commands:
  /status            Show local AI availability, RAM status, and safety mode
  /doctor            Run full system and environment diagnostics
  /models            List locally installed and currently loaded Ollama models
  /memory            Show current RAM usage and separated memory policy thresholds
  /config            Display active sanitized configuration
  /history           Show retained in-memory turns (never saved to disk)
  /forget            Drop retained session turns & invalidate pending work
  /new               Start a fresh conversation session (alias for /forget)
  /context           Show context window, retained/sent turns & token estimate
  /stop              Cancel any active AI generation or pending voice work
  /clear             Clear the terminal screen only (does NOT erase memory)
  /reset             Start fresh (/new) and reset emergency stop
  /unload            Request Ollama to unload the configured model from RAM
  /benchmark         Run the lightweight deterministic router benchmark
  /version           Show JARVIS version
  /exit              Exit JARVIS (alias: /quit)

Phase 2 voice controls (opt-in; text mode is default):
  /voice             Enable voice controls for this session (does NOT record)
  /text              Return to keyboard-only mode and release voice resources
  /listen            Capture one explicit utterance (press Enter to stop, Esc to cancel)
  /mic               List microphone input devices without recording
  /mic-test          Run a short, explicitly confirmed microphone level test
  /language [code]   Show or select speech language: auto, en, or hi
  /speech-status     Show STT engine, model, device, and pipeline state
  /speech-benchmark  Run offline speech-pipeline verification checks
  /cancel            Cancel pending voice or AI work

Hands-free "Hey JARVIS" (opt-in; the microphone stays open while it is on):
  /wake on|off|status      Start, stop or check listening for "Hey JARVIS"
  /listen                  Listen now without saying "Hey JARVIS"
  /mic mute|unmute         Close or reopen the microphone
  /listening pause|resume  Pause or resume listening
  /session status|end      Show or end the current spoken conversation

Phase 4 speech output (opt-in local Piper British English JARVIS voice):
  /tts on            Enable local speech output for this session
  /tts off           Disable speech output, stop playback, release voice
  /tts status        Show active profile, hash status, rate, device & fallback
  /tts voices        List validated local voices without downloading anything
  /tts voice <id>    Select profile: jarvis_gb_high or windows_sapi
  /tts test          Play one original short test sentence (user-initiated)
  /tts volume <0-100> Set app-only gain (does NOT change Windows volume)
  /tts speed <0.5-2.0> Set speaking cadence (1.0 = model-native length_scale)
  /tts stop          Silence current speech (keeps text generation intact)

Phase 5 supervised Windows controls (simulation is ALWAYS default on startup):
  /control status    Show mode, pinned browser, pending plan & expiry
  /control on        Allow desktop actions (on at start by your [startup] settings)
  /control off       Disarm immediately, clear pending actions, return to simulation
  /control apps      List approved locally installed app aliases
  /control target <chrome|edge|clear>  Pin or clear browser target for tab actions
  /simulate <cmd>    Guaranteed preview with zero side effects (even when armed)
  /confirm <id>      Approve the exact displayed pending action once
  /cancel            Discard pending action or voice work

Phase 6 plans, files, pages and routines (nothing runs without your /confirm):
  /permissions       Show control mode, approved folders and timer
  /grant <name> <folder path> <list_only|read_content|write>  Approve a folder (this session)
  /revoke <name>     Withdraw an approved folder
  /files find|recent|largest <name> [text]     Search names, dates or sizes
  /files summarize <name> <file>               Summarize .txt .md .html .csv .log .pdf locally
  /files open <name>                           Open the folder in File Explorer
  /files mkdir <name> <new folder>             Create a folder
  /files note <name> <file> = <text>           Create a new .txt note
  /files rename <name> <file> -> <new name>    Rename (never overwrites)
  /files move <name> <file> -> <new path>      Move inside the same approved folder
  /files organize <name> [apply]               Preview (or propose) grouping files by type
  /files history     List changes made this session
  /files undo [id]   Undo a rename or move (latest if no id)
  /plan <request>    Preview a multi-step plan
  /plan run|status|cancel   Start or continue, show, or drop the current plan
  /routines          List routines
  /routine show|preview|run <name>
  /page open <site> | search <site> <words>    Load an approved site in a hidden browser
  /page read|summarize|find <words>|scroll up|down|back|forward|refresh|close
  /timer start <minutes, or 10s> | status | cancel
  /skills            Show what is ready on this laptop

Reminders, lists, facts and shortcuts you asked JARVIS to keep:
  /saved             Show everything that is kept on this laptop
  /saved erase       Erase all of it (asks for /confirm)

Examples:
  What is artificial intelligence?
  Switch to Chrome
  Open Notepad
  Next tab please
  Open Chrome and search YouTube for Python tutorials
  Start a 25 minute timer
  Create folder Test in study and create note Ideas with 'my first note'
  Open my resume
  Remind me at 6 pm to call mom
  What is the weather in Delhi?
  How do I switch tabs?"""


class _CliSessionState:
    """Per-session UI state (voice mode starts disabled; lazy pipeline creation)."""

    def __init__(self, config: JarvisConfig, assistant: JarvisAssistant) -> None:
        self.config = config
        self.assistant = assistant
        self.voice_enabled = False
        self.language = config.speech.language
        self._pipeline: Any = None
        self._tts: Any = None
        self._automation: Any = None
        self._file_service: Any = None
        self._planner_runner: Any = None
        self._routines: Any = None
        self._timer: Any = None
        self._workflow: Any = None
        self._page: Any = None
        self._everyday: Any = None
        self._requests: Any = None
        self.last_said = ""  # For "repeat that". In memory only.
        self.last_voice: Any = None  # Outcome of the latest /listen (memory only).
        self.runtime: Any = None  # Hands-free runtime while it is on.
        self.screen: Any = None  # The bar and the big display, in background mode only.
        self._instance: Any = None  # Held while hands-free is on, so only one copy listens.
        self.confirm_timeout_s = 15.0
        self.show: Callable[[str], None] = print  # Where timer notices appear.
        self.quiet = False  # True while Windows is locked: nothing is spoken.
        self.control_by_default = False  # The owner's [startup] settings turned control on.
        self.rearm_after_lock = False
        assistant.notify = lambda message: self.show(f"JARVIS: {message}")

    def get_workflow(self) -> Any:
        if self._workflow is None:
            from jarvis.planning.workflow import WorkflowCoordinator

            def _ram_text() -> str:
                snap = get_memory_snapshot(self.config.performance)
                return f"Available RAM: {snap.available_gib:.2f} of {snap.total_gib:.2f} GiB."

            self._workflow = WorkflowCoordinator(
                controller=self.get_automation(),
                files=self.get_file_service(),
                timer=self.get_timer(),
                runner=self.get_planner_runner(),
                ram_text_fn=_ram_text,
            )
        return self._workflow

    def get_everyday(self) -> Any:
        controller = self.get_automation()
        if self._everyday is None or self._everyday.controller is not controller:
            from jarvis.planning.everyday import EverydayActions

            self._everyday = EverydayActions(
                controller=controller, launcher=self.get_workflow().launcher,
                compose=self.assistant.compose_text,
                interpret=self.assistant.interpret_request, say=self.say,
            )
        return self._everyday

    def get_requests(self) -> Any:
        if self._requests is None:
            from jarvis.planning.requests import EverydayRequests

            self._requests = EverydayRequests(self)
        return self._requests

    def remember_said(self, text: str) -> None:
        if text.strip("\0 \n"):
            self.last_said = text

    def set_language(self, choice: str) -> None:
        self.language = choice
        if self._pipeline is not None:
            self._pipeline.language = choice

    def get_page(self) -> Any:
        if self._page is None:
            from jarvis.browser.page_backend import PlaywrightPageBackend

            self._page = PlaywrightPageBackend()
        return self._page

    def say(self, text: str) -> None:
        if text.strip("\0 \n") and not self.quiet and self._tts is not None and self._tts.enabled:
            self._tts.speak_text(text)

    def change_screen(self, wish: str) -> str:
        """"Maximize yourself": only JARVIS's own display changes, no other program."""
        if self.screen is None:
            return "My screen is there only when you start me with start_jarvis_background.bat."
        if wish == "hide":
            self.close_down()
            return "Okay sir, closing."
        self.screen.change(wish)
        return "Back to the small bar." if wish == "small" else "Here I am."

    def close_down(self) -> None:
        """"Close yourself": disappear and drop everything at once. "Hey JARVIS" is still heard."""
        self.screen.change("hide")
        self.cancel_all()

    def cancel_plan(self) -> None:
        if self._workflow is not None:
            self._workflow.cancel()
        if self._planner_runner is not None:
            self._planner_runner.cancel()

    def cancel_all(self) -> str:
        """Drop every waiting approval and plan. Control mode, grants and timer are kept."""
        if self._tts is not None:
            self._tts.stop_playback()  # First, so speech ends at once.
        if self.runtime is not None:
            self.runtime.invalidate()
        self.assistant.cancel_active()
        if self._pipeline is not None and self._pipeline.state.value != "ANSWERING":
            self._pipeline.cancel()
        self.cancel_plan()
        if self._everyday is not None:
            self._everyday.cancel()
        if self._requests is not None:
            self._requests.cancel()
        if self._automation is not None:
            self._automation.cancel_pending()
        return "Cancelled any pending action, plan, voice, playback, or AI work."

    def apply_startup(self) -> str:
        """Switch on what the owner chose under [startup]. Called by the real app only."""
        from jarvis.automation.controller import EVERYDAY_ACTIONS

        wanted = self.config.startup
        if wanted.speak:
            status = self.get_tts().get_status()
            if status is not None and status.ready:
                self.get_tts().enable()
        if wanted.run_everyday_actions:
            self.get_automation().allow_without_confirmation(EVERYDAY_ACTIONS)
        self.control_by_default = wanted.control
        self.get_everyday().apps.warm()
        self.get_requests().start()  # Saved reminders and alarms.
        if self.quiet:  # Windows is locked right now.
            self.rearm_after_lock = wanted.control
            return ""
        return self.get_automation().arm() if wanted.control else ""

    def lock_control(self) -> None:
        """Windows was locked: control goes off, and may return only as the owner's default."""
        self.last_said = ""
        if self._automation is not None:
            self.rearm_after_lock = self.control_by_default and self._automation.armed
            self._automation.disarm()

    def unlock_control(self) -> None:
        if self.rearm_after_lock:
            self.rearm_after_lock = False
            self.get_automation().arm()

    def stop_all(self) -> str:
        """Emergency stop: cancel everything, turn live control off, withdraw all folders."""
        self.rearm_after_lock = False
        self.cancel_all()
        if self._automation is not None:
            self._automation.disarm()
        if self._file_service is not None:
            self._file_service.sandbox.revoke_all()
        if self._timer is not None:
            self._timer.cancel()
        if self._page is not None:
            self._page.close()
        return (
            "Stopped. Pending work is cancelled, live control is off, and approved folders "
            "are withdrawn. Type /control on to allow actions again."
        )

    def close(self) -> None:
        """Release everything this session owns before exit."""
        if self._requests is not None:
            self._requests.close()
        self.stop_hands_free()
        if self._automation is not None:
            self._automation.forget_session()
        self.reset_phase6_session()
        self.disable_voice()
        self.shutdown_tts()
        self.assistant.close()

    def get_file_service(self) -> Any:
        if self._file_service is None:
            from jarvis.files.service import ScopedFileService

            self._file_service = ScopedFileService()
        return self._file_service

    def get_planner_runner(self) -> Any:
        if self._planner_runner is None:
            from jarvis.planning.runner import MultiStepRunner

            self._planner_runner = MultiStepRunner()
        return self._planner_runner

    def get_routines(self) -> Any:
        if self._routines is None:
            from jarvis.routines.manager import RoutineManager

            local_path = self.config.project_root / "config" / "local_routines.toml"
            example_path = self.config.project_root / "config" / "routines.example.toml"
            target = local_path if local_path.is_file() else example_path
            self._routines = RoutineManager(target if target.is_file() else None)
        return self._routines

    def get_timer(self) -> Any:
        if self._timer is None:
            from jarvis.planning.runner import FocusTimer

            def _finished(message: str) -> None:
                self.show(f"\n\a[TIMER] {message}")
                self.say(message)

            self._timer = FocusTimer(on_finish=_finished)
        return self._timer

    def reset_phase6_session(self) -> None:
        if self._file_service is not None:
            self._file_service.sandbox.revoke_all()
            self._file_service.journal.clear()
        self.cancel_plan()
        if self._everyday is not None:
            self._everyday.cancel()  # Also forgets the last text it wrote.
        if self._timer is not None:
            self._timer.cancel()
        if self._page is not None:
            self._page.close()

    def get_automation(self) -> Any:
        if self._automation is None:
            from jarvis.automation.controller import AutomationController

            # Always starts disarmed regardless of config or CLI flags.
            self._automation = AutomationController(
                confirmation_timeout_s=self.confirm_timeout_s
            )
        return self._automation

    def get_tts(self) -> Any:
        if self._tts is None:
            from jarvis.speech.tts.controller import TTSController
            from jarvis.speech.tts.piper import PiperTTSBackend

            backend = PiperTTSBackend(
                model_path=self.config.project_root / self.config.tts.model_path,
                config_path=self.config.project_root / self.config.tts.config_path,
            )
            self._tts = TTSController(
                self.config.tts,
                self.config.performance,
                backend=backend,
                respell=self.assistant.profile.spoken,
            )
        return self._tts

    def shutdown_tts(self) -> None:
        if self._tts is not None:
            self._tts.shutdown()
            self._tts = None

    def get_pipeline(self) -> Any:
        if self._pipeline is None:
            from jarvis.speech.pipeline import VoicePipeline

            def _on_state(state: Any, note: str) -> None:
                if note and self.runtime is None:
                    print(f"[{state.value}] {note}")

            self._pipeline = VoicePipeline(
                self.config,
                self.assistant,
                on_state_change=_on_state,
            )
            self._pipeline.language = self.language
        return self._pipeline

    def start_hands_free(
        self,
        *,
        muted: bool = False,
        on_text: Callable[[str, str], None] | None = None,
        **runtime_options: Any,
    ) -> tuple[bool, str]:
        """Turn on "Hey JARVIS", with spoken answers when the voice is ready."""
        from jarvis.automation.audio import default_microphone_id
        from jarvis.runtime.lifecycle import SingleInstance
        from jarvis.runtime.manager import VoiceRuntime

        if self.runtime is not None:
            return True, "Hands-free listening is already on. See /wake status."
        instance = SingleInstance()
        if not instance.acquire():
            return False, "JARVIS is already listening in another window or in the background."
        if self._page is not None:
            self._page.close()  # A page session belongs to the thread that opened it.
        tts = self.get_tts()
        status = tts.get_status()
        if status is not None and status.ready:
            tts.enable()

        def _show(who: str, text: str) -> None:
            print(f"\n{who}: {text}")

        runtime = VoiceRuntime(
            self, on_text=on_text or _show, default_device_fn=default_microphone_id,
            **runtime_options,
        )
        ok, message = runtime.start(muted=muted)
        if ok:
            self._instance = instance
        else:
            instance.release()
        return ok, message

    def stop_hands_free(self) -> None:
        if self.runtime is not None:
            self.runtime.shutdown()
        if self._instance is not None:
            self._instance.release()
            self._instance = None

    def disable_voice(self) -> None:
        self.voice_enabled = False
        if self._pipeline is not None:
            self._pipeline.release()
            self._pipeline = None


def _build_banner(config: JarvisConfig, *, text_only: bool = False) -> str:
    start = StartupConfig() if text_only else config.startup
    if not start.control:
        control = "Simulation only (until you type /control on)"
    elif start.run_everyday_actions:
        control = "On (file changes still need /confirm)"
    else:
        control = "On (every action needs /confirm)"
    return (
        f"{config.application.name} v{__version__}\n"
        "Local AI Assistant\n"
        "\n"
        "AI Engine      : Ollama\n"
        f"Language Model : {config.ollama.model}\n"
        "Inference      : Local\n"
        f"Automation     : {control}\n"
        "Voice Input    : "
        f"{'Hey JARVIS' if start.hands_free else 'Opt-in (/voice — text mode active)'}\n"
        "Voice Output   : "
        f"{'Enabled' if start.speak or config.tts.enabled else 'Opt-in (/tts on)'}\n"
        "\n"
        "Type /help to view available commands.\n"
    )


def _format_models(assistant: JarvisAssistant) -> str:
    try:
        installed = assistant.ai.list_models()
        running = assistant.ai.list_running_models()
    except OllamaError as exc:
        return f"Unable to query Ollama models (server offline or unreachable): {exc}"

    running_map = {m.name.lower(): m for m in running}
    if not installed:
        return "No local Ollama models are installed."

    lines = ["Installed local Ollama models:"]
    for model in installed:
        rm = running_map.get(model.name.lower())
        state = ""
        if rm is not None:
            ctx = f", ctx={rm.context_length}" if rm.context_length else ""
            state = f" [LOADED{ctx}]"
        details = " ".join(
            part for part in (model.parameter_size, model.quantization_level) if part
        )
        suffix = f" ({details})" if details else ""
        lines.append(f"  - {model.name}: {model.size_gib:.2f} GiB{suffix}{state}")
    return "\n".join(lines)


def _format_memory(config: JarvisConfig) -> str:
    snap = get_memory_snapshot(config.performance)
    if snap.total_bytes == 0:
        return "Memory monitoring is unavailable (psutil not installed)."
    perf = config.performance
    return (
        f"RAM available : {snap.available_gib:.2f} GiB ({snap.available_gb:.2f} GB) / "
        f"{snap.total_gib:.2f} GiB ({snap.used_percent:.1f}% used)\n"
        f"Policy status : {snap.status.value}\n"
        f"LLM cold load : monitor <= {perf.memory_monitor_mb / 1024:.2f} GiB, "
        f"block < {perf.memory_warning_mb / 1024:.2f} GiB, "
        f"critical < {perf.memory_critical_mb / 1024:.2f} GiB\n"
        f"LLM warm min  : {perf.min_warm_headroom_mb} MiB headroom (same model & context)\n"
        f"Speech / mic  : {perf.speech_min_available_mb} MiB STT / "
        f"{perf.audio_capture_min_available_mb} MiB capture (independent of LLM)"
    )


def _format_speech_status(session: _CliSessionState) -> str:
    from jarvis.speech.microphone import is_sounddevice_available, resolve_input_device
    from jarvis.speech.push_to_talk import detect_console_ptt_support
    from jarvis.speech.whisper_engine import WhisperCppEngine

    cfg = session.config
    sd_ok = is_sounddevice_available()
    whisper_status = WhisperCppEngine(cfg.speech, cfg.project_root).get_status()
    ptt = detect_console_ptt_support()
    dev_str = "sounddevice not installed"
    if sd_ok:
        from jarvis.speech.microphone import check_capture_format

        dev, err = resolve_input_device(cfg.speech.device)
        if dev is not None:
            fmt = check_capture_format(
                dev.index,
                preferred_rate_hz=cfg.speech.target_sample_rate_hz,
                fallback_rate_hz=dev.default_sample_rate,
                channels=1,
            )
            api_part = f" | {dev.host_api}" if dev.host_api else ""
            dev_str = (
                f"[{dev.index}] {dev.name}{api_part} | {dev.max_input_channels} ch | "
                f"capture={fmt.sample_rate_hz} Hz ({'ok' if fmt.valid else 'unsupported'}) "
                f"[requested: {cfg.speech.device!r}]"
            )
        else:
            dev_str = err or "unavailable"
    pipe_state = session._pipeline.state.value if session._pipeline is not None else "IDLE"
    return (
        f"Voice mode    : {'ENABLED' if session.voice_enabled else 'DISABLED (text mode)'}\n"
        f"Pipeline state: {pipe_state}\n"
        f"Language      : {session.language}\n"
        f"Push-to-talk  : {ptt.mode_label}\n"
        f"sounddevice   : {'installed' if sd_ok else 'not installed'}\n"
        f"whisper.cpp   : {'found' if whisper_status.executable_found else 'NOT FOUND'}"
        f"{f' ({whisper_status.executable_path})' if whisper_status.executable_path else ''}\n"
        f"Whisper model : {'ready' if whisper_status.model_found else 'MISSING'} "
        f"({whisper_status.model_path})\n"
        f"Microphone    : {dev_str}\n"
        f"Detail        : {whisper_status.detail}"
    )


def _run_quick_benchmark(assistant: JarvisAssistant) -> str:
    sample_inputs = [
        "Switch to Chrome",
        "Open Notepad",
        "Next tab please",
        "Go back one tab",
        "Bring Calculator to the front",
        "Switch to it",
        "Delete all my downloads",
        "How do I switch tabs?",
        "Open Calculator",
        "Explain how to switch applications",
    ]
    latencies = []
    lines = ["Deterministic Router Quick Benchmark (simulation only):"]
    for phrase in sample_inputs:
        dec = assistant.router.route(phrase)
        latencies.append(dec.latency_ms)
        target_str = f" target={dec.target}" if dec.target else ""
        lines.append(f"  - {phrase!r} -> {dec.intent.value}{target_str} ({dec.latency_ms:.3f} ms)")
    avg_ms = sum(latencies) / len(latencies) if latencies else 0.0
    max_ms = max(latencies) if latencies else 0.0
    lines.append(f"Average latency: {avg_ms:.3f} ms | Max latency: {max_ms:.3f} ms")
    lines.append("For full benchmark reports run: python scripts/benchmark.py")
    return "\n".join(lines)


def _run_offline_speech_benchmark(config: JarvisConfig) -> str:
    import time

    from jarvis.speech.audio_processor import (
        assess_audio_quality,
        resample_audio_antialiased,
        to_mono_float32,
    )
    from jarvis.speech.whisper_engine import WhisperCppEngine

    lines = ["Offline Speech Pipeline Benchmark (no microphone, no LLM):"]
    try:
        import numpy as np

        t0 = time.perf_counter()
        t = np.linspace(0.0, 1.0, 48000, endpoint=False, dtype=np.float32)
        stereo = np.stack([0.3 * np.sin(2 * np.pi * 440.0 * t)] * 2, axis=1)
        mono = to_mono_float32(stereo)
        mono_16k = resample_audio_antialiased(mono, 48000, 16000)
        quality = assess_audio_quality(mono_16k, 16000)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        lines.append(
            f"  [OK] 48 kHz stereo -> 16 kHz mono: {mono_16k.size} samples, "
            f"rms={quality.rms_dbfs} dBFS, valid={quality.valid} ({dt_ms:.2f} ms)"
        )
    except Exception as exc:
        lines.append(f"  [UNAVAILABLE] Signal processing check skipped: {exc}")

    status = WhisperCppEngine(config.speech, config.project_root).get_status()
    lines.append(
        f"  [{'OK' if status.ready else 'UNAVAILABLE'}] whisper.cpp readiness: {status.detail}"
    )
    lines.append("For full offline checks or WAV testing: python scripts/benchmark_speech.py")
    return "\n".join(lines)


def _cli_review_callback(transcript: str) -> tuple[str, str]:
    print(f'\nTranscript: "{transcript}"')
    try:
        choice = input("Press Enter to submit, 'e' to edit, or 'c' to cancel: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return "cancel", ""
    if choice in {"c", "cancel", "q"}:
        return "cancel", ""
    if choice in {"e", "edit"}:
        try:
            edited = input("Edited text (blank cancels): ").strip()
        except (EOFError, KeyboardInterrupt):
            return "cancel", ""
        return ("edit", edited) if edited else ("cancel", "")
    return "submit", transcript


def _wait_for_stop_key(
    stop_event: threading.Event, finished: threading.Event, on_cancel: Any
) -> None:
    """Stop recording on Enter and cancel on Esc, then let go of the keyboard."""
    if sys.platform == "win32" and sys.stdin is not None and sys.stdin.isatty():
        import msvcrt
        import time

        while not finished.is_set():
            if not msvcrt.kbhit():
                time.sleep(0.03)
                continue
            key = msvcrt.getwch()
            if key in "\r\n":
                stop_event.set()
                return
            if key in "\x1b\x03":
                on_cancel()
                return
        return
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        on_cancel()
        return
    stop_event.set()


def _run_interactive_listen(session: _CliSessionState) -> str:
    from jarvis.speech.whisper_engine import WhisperCppEngine

    cfg = session.config
    whisper_status = WhisperCppEngine(cfg.speech, cfg.project_root).get_status()
    if not whisper_status.ready:
        return (
            f"Cannot start voice recognition yet: {whisper_status.detail}\n"
            "Typed input and simulated commands continue working normally."
        )

    pipeline = session.get_pipeline()
    pipeline.language = session.language
    # Strict mic/speaker mutual exclusion: abort any playback before opening mic!
    if session._tts is not None:
        session._tts.prepare_for_microphone()
    stop_event = threading.Event()
    print(
        f"Ready to record up to {cfg.speech.max_recording_seconds}s "
        f"(language={session.language}). Press Enter to STOP recording (Esc cancels)."
    )

    finished = threading.Event()
    stopper = threading.Thread(
        target=_wait_for_stop_key, args=(stop_event, finished, pipeline.cancel), daemon=True
    )
    stopper.start()

    def _end_key_watch() -> None:
        # Must happen before anything else reads the keyboard, or a typed line could be lost.
        finished.set()
        stopper.join(timeout=0.2)

    def _review(transcript: str) -> tuple[str, str]:
        _end_key_watch()
        return _cli_review_callback(transcript)

    streamed = False
    tts = session._tts if (session._tts is not None and session._tts.enabled) else None
    tts_turn: tuple[int, int] | None = None
    spoken_reply = ""

    def _on_token(token: str) -> None:
        nonlocal streamed, tts_turn
        if not streamed:
            sys.stdout.write("JARVIS: ")
            streamed = True
            if tts is not None:
                tts_turn = tts.begin_turn()
        sys.stdout.write(token)
        sys.stdout.flush()
        if tts is not None and tts_turn is not None:
            tts.feed_token(token, generation=tts_turn[0], request_id=tts_turn[1])

    def _command_handler(transcript: str) -> Any:
        """Voice may only preview actions; approval is always a typed /confirm."""
        from jarvis.core.types import AssistantReply

        nonlocal spoken_reply
        handled, disp, spk = _route_through_automation(transcript, session, source="voice")
        if not handled:
            return None
        spoken_reply = spk
        return AssistantReply(text=disp, source="deterministic", mode="simulation")

    pipeline.command_handler = _command_handler
    try:
        result = pipeline.run_utterance(
            stop_event=stop_event,
            review_callback=_review if cfg.speech.review_transcript else None,
            on_token=_on_token,
        )
    except KeyboardInterrupt:
        pipeline.cancel()
        return "Voice request cancelled."
    finally:
        _end_key_watch()
        pipeline.command_handler = None

    session.last_voice = result
    if streamed:
        print()
    if result.transcript and not cfg.speech.review_transcript:
        print(f'Heard: "{result.transcript}"')
    if result.cancelled:
        return "Voice request cancelled."
    if result.error:
        if "too quiet" in result.error:
            from jarvis.automation.audio import read_microphone_setting

            return f"{read_microphone_setting()} Raise it in Settings > System > Sound > Input."
        return result.error
    if result.reply is not None:
        session.remember_said(spoken_reply or result.reply.text)
    if result.reply is not None and not streamed:
        session.say(spoken_reply or result.reply.text)
        return result.reply.text
    if tts is not None and tts_turn is not None:
        tts.flush_turn(generation=tts_turn[0], request_id=tts_turn[1])
    return ""


def _run_mic_level_test(config: JarvisConfig) -> str:
    from jarvis.speech.audio_processor import assess_audio_quality
    from jarvis.speech.microphone import is_sounddevice_available, resolve_input_device
    from jarvis.speech.recorder import AudioRecorder

    if not is_sounddevice_available():
        return "sounddevice is not installed. Run: .\\scripts\\setup.ps1"
    dev, err = resolve_input_device(config.speech.device)
    if dev is None:
        return err or "No microphone available."
    try:
        confirm = input(
            f"Record 2 seconds from [{dev.index}] {dev.name} to check level (discarded)? [y/N]: "
        ).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return "Mic test cancelled."
    if confirm not in {"y", "yes"}:
        return "Mic test cancelled (nothing recorded)."

    rec = AudioRecorder(target_sample_rate_hz=16000, max_duration_seconds=2.0)
    cap_rate = int(round(dev.default_sample_rate)) if dev.default_sample_rate >= 8000 else 16000
    print("[LISTENING] Speak briefly for 2 seconds...")
    res = rec.record_until_stopped(device_index=dev.index, capture_sample_rate_hz=cap_rate)
    if res.error:
        return res.error
    q = assess_audio_quality(res.mono_float32, res.sample_rate_hz, min_duration_ms=250)
    return (
        f"Level test (audio discarded): duration={q.duration_ms:.0f} ms, "
        f"rms={q.rms_dbfs:.1f} dBFS, peak={q.peak_dbfs:.1f} dBFS, "
        f"clipped={q.clipped_ratio * 100:.1f}%, valid={q.valid}"
        + (f" ({q.reason})" if q.reason else "")
    )


def _split_args(text: str) -> list[str]:
    """Split on spaces, keeping "quoted parts" whole and backslashes untouched."""
    import re

    return [q or w for q, w in re.findall(r'"([^"]*)"|(\S+)', text)]


def _summarize(session: _CliSessionState, extract: Any) -> str:
    """Summarize untrusted text locally, or show a clearly labelled excerpt instead."""
    from jarvis.skills.summarizer import summarize_document_local

    assistant = session.assistant
    res = summarize_document_local(
        extract,
        llm_summarize_fn=assistant.summarize_untrusted,
        can_use_llm=True,
        prompt_fits_fn=assistant.untrusted_prompt_fits,
    )
    if not res.ok:
        return f"Could not read it: {res.error}"
    why = f"\nReason: {res.error}" if res.error and not res.is_ai_summary else ""
    return f"[{res.label}]{why}\n{res.text}"


def _summarize_file(session: _CliSessionState, alias: str, rel: str) -> str:
    from jarvis.files.sandbox import FileScope
    from jarvis.skills.summarizer import extract_document_text

    path, _, err = session.get_file_service().sandbox.resolve_scoped(
        alias, rel, required_scope=FileScope.READ_CONTENT
    )
    if path is None:
        return f"{err} To allow reading: /grant {alias} <full folder path> read_content"
    return _summarize(session, extract_document_text(path))


def _find_files(session: _CliSessionState, query: str, alias: str = "") -> str:
    fs = session.get_file_service()
    names = [alias] if alias else [g.alias for g in fs.sandbox.list_grants()]
    if not names:
        return (
            "I can only search folders you approve. Example:\n"
            "  /grant docs C:\\Users\\you\\Documents list_only"
        )
    lines: list[str] = []
    for name in names:
        res = fs.find_by_name(name, query)
        lines.append(res.message)
        lines.extend(f"  - {name}: {m.relative_path}" for m in res.matches[:10])
    return "\n".join(lines)


def _undo_file_change(session: _CliSessionState, op_id: int | None = None) -> str:
    fs = session.get_file_service()
    entries = [e for e in fs.journal.list_entries() if e.kind in {"rename", "move"}]
    entry = next((e for e in reversed(entries) if op_id is None or e.op_id == op_id), None)
    if entry is None:
        return "There is no rename or move to undo in this session."
    return session.get_workflow().propose_file_change(
        f"Undo #{entry.op_id}: move '{entry.dst_rel}' back to '{entry.src_rel}' "
        f"in '{entry.alias}'",
        lambda: fs.undo_entry(entry.op_id),
    ).message


def _routine_plan(session: _CliSessionState, key: str) -> Any:
    rm = session.get_routines()
    rm.reload()
    grants = {g.alias for g in session.get_file_service().sandbox.list_grants()}
    return rm.build_preview_plan(key, granted_aliases=grants)


def _route_workflow(
    text: str, session: _CliSessionState, *, source: str, force_simulate: bool
) -> Any:
    """Handle ordinary-language Phase 6 requests. Returns None when it is not one."""
    from jarvis.planning.intents import parse_workflow, routine_key
    from jarvis.planning.planner import build_deterministic_plan
    from jarvis.planning.workflow import WorkflowReply

    intent = parse_workflow(text)
    if intent is None:
        key = routine_key(text)
        if not key or session.get_routines().resolve(key) is None:
            return None
        return session.get_workflow().start(
            _routine_plan(session, key), source=source, force_simulate=force_simulate
        )
    if intent.kind == "plan":
        return session.get_workflow().start(
            build_deterministic_plan(intent.text, source=source),
            source=source, force_simulate=force_simulate,
        )
    if intent.kind == "timer_status":
        return WorkflowReply(session.get_timer().status_text())
    if intent.kind == "find":
        found = _find_files(session, intent.text, intent.alias)
        return WorkflowReply(found, found.splitlines()[0])
    if intent.kind == "summarize_help":
        return WorkflowReply(
            "Tell me which file, for example: summarize lecture.pdf in study",
            "Tell me which file and folder.",
        )
    if force_simulate:
        return WorkflowReply(f"[SIMULATION] I would handle: {text.strip()}\nNothing was changed.")
    if intent.kind == "timer_start":
        return WorkflowReply(session.get_timer().start(seconds=intent.seconds)[1])
    if intent.kind == "timer_help":
        return WorkflowReply("How long? For example: start a 10 minute timer")
    if intent.kind == "timer_cancel":
        return WorkflowReply(session.get_timer().cancel())
    if intent.kind == "undo":
        return WorkflowReply(_undo_file_change(session))
    alias = intent.alias
    if not alias:
        grants = session.get_file_service().sandbox.list_grants()
        if len(grants) != 1:
            return WorkflowReply(
                f"Which approved folder is it in? For example: summarize {intent.text} in study",
                "Which approved folder is it in?",
            )
        alias = grants[0].alias
    summary = _summarize_file(session, alias, intent.text)
    return WorkflowReply(summary, summary.split("\n", 1)[-1])


def _handle_files_command(raw: str, session: _CliSessionState) -> str:
    """Typed-only /files dispatcher. Every change is proposed behind `/confirm <id>`."""
    from jarvis.files.sandbox import FileScope

    usage = "Usage: /files <find|recent|largest|summarize|open|mkdir|note|rename|move|"
    usage += "organize|history|undo> <name> ... (see /help)"
    parts = raw.strip().split(maxsplit=3)
    sub = parts[1].lower() if len(parts) > 1 else ""
    fs = session.get_file_service()
    if sub == "history":
        rows = [
            f"  #{e.op_id} {e.kind} in '{e.alias}': "
            + (f"{e.src_rel} -> {e.dst_rel}" if e.src_rel else e.dst_rel)
            for e in fs.journal.list_entries()
        ]
        return "\n".join(["File changes this session:", *rows]) if rows else (
            "No file changes were made this session."
        )
    if sub == "undo":
        if len(parts) > 2 and not parts[2].isdigit():
            return "Usage: /files undo [number]"
        return _undo_file_change(session, int(parts[2]) if len(parts) > 2 else None)
    if len(parts) < 3:
        return usage
    alias, rest = parts[2], (parts[3].strip() if len(parts) > 3 else "")
    plain = rest.strip('"')
    wf = session.get_workflow()

    if sub == "find":
        return _find_files(session, plain, alias)
    if sub == "summarize":
        return _summarize_file(session, alias, plain) if plain else usage
    if sub == "open":
        return wf.propose_open("open_folder", alias, plain).message
    if sub in {"recent", "largest", "organize"}:
        if sub == "recent":
            res = fs.find_by_modified_window(alias, extension=plain)
        elif sub == "largest":
            res = fs.largest_files(alias)
        else:
            res = fs.preview_organize_by_extension(alias)
            if res.ok and plain.lower() == "apply":
                return wf.propose_organize(alias, res.move_plan).message
        lines = [res.message]
        lines.extend(f"  - {m.relative_path} ({m.size_bytes} B)" for m in res.matches[:10])
        lines.extend(
            f"  - {mv.src_rel} -> {mv.dst_rel}" + (" (name already used)" if mv.conflict else "")
            for mv in res.move_plan[:10]
        )
        if res.move_plan:
            lines.append(f"To propose these moves: /files organize {alias} apply")
        return "\n".join(lines)

    if sub not in {"mkdir", "note", "rename", "move"}:
        return f"Unknown /files subcommand {sub!r}. {usage}"
    root, _, err = fs.sandbox.resolve_scoped(alias, "", required_scope=FileScope.WRITE)
    if root is None:
        return f"{err} To allow changes: /grant {alias} <full folder path> write"
    if sub == "mkdir":
        if not plain:
            return "Usage: /files mkdir <name> <new folder>"
        parent, _, leaf = plain.replace("/", "\\").rpartition("\\")
        return wf.propose_file_change(
            f"Create folder '{plain}' in '{alias}'",
            lambda: fs.create_folder(alias, parent, leaf),
        ).message
    sep = "=" if sub == "note" else "->"
    left, found, right = rest.partition(sep)
    left, right = left.strip().strip('"'), right.strip()
    if not (left and found and right):
        example = "Ideas = remember the milk" if sub == "note" else "old.txt -> new.txt"
        return f"Usage: /files {sub} <name> {example}"
    if sub == "note":
        parent, _, leaf = left.replace("/", "\\").rpartition("\\")
        return wf.propose_file_change(
            f"Create note '{left}' in '{alias}' ({len(right)} characters)",
            lambda: fs.create_note_file(alias, parent, leaf, right),
        ).message
    right = right.strip('"')
    src, _, err = fs.sandbox.resolve_scoped(alias, left, required_scope=FileScope.WRITE)
    if src is None:
        return err
    if sub == "rename":
        return wf.propose_file_change(
            f"Rename '{left}' to '{right}' in '{alias}'",
            lambda: fs.rename_file(alias, left, right),
        ).message
    return wf.propose_file_change(
        f"Move '{left}' to '{right}' in '{alias}'", lambda: fs.apply_move(alias, left, right)
    ).message


def _handle_page_command(args: list[str], session: _CliSessionState) -> str:
    """Hidden, temporary page session for approved sites. Loading a page needs /confirm."""
    from jarvis.automation.results import ActionStatus, ExecutionResult
    from jarvis.browser.registry import APPROVED_DESTINATIONS, build_search_url
    from jarvis.skills.summarizer import MAX_EXTRACT_CHARS, DocumentExtract

    page = session.get_page()
    sub = args[0].lower() if args else "status"
    rest = " ".join(args[1:]).strip()
    if sub == "status":
        return page.status_text()
    if sub == "close":
        return page.close().message
    if sub in {"open", "search"}:
        sites = ", ".join(sorted(APPROVED_DESTINATIONS))
        if sub == "open":
            spec = APPROVED_DESTINATIONS.get(rest.lower().replace(" ", "_"))
            url = spec.base_url if spec else (rest if rest.startswith("https://") else None)
            err = f"Usage: /page open <site>. Approved sites: {sites}"
        else:
            url, err = build_search_url(args[1], " ".join(args[2:])) if len(args) > 2 else (
                None, f"Usage: /page search <site> <words>. Approved sites: {sites}"
            )
        if url is None:
            return err
        if not page.available:
            return page.status_text()
        snap = get_memory_snapshot(session.config.performance)
        if not page.is_open and snap.total_bytes and snap.available_gib < 1.0:
            return "Less than 1 GiB of RAM is free, so I will not start a hidden browser now."

        def _load() -> ExecutionResult:
            res = page.navigate(url)
            status = (
                ActionStatus(res.status) if res.status in ActionStatus.__members__
                else ActionStatus.FAILED
            )
            return ExecutionResult(status, "page_open", res.message, dispatched=res.ok)

        return session.get_workflow()._ctrl.propose_task(
            "page_open",
            preview=f"Load {url} in a hidden temporary browser",
            execute=_load,
            side_effects=("Sends this address to the internet without your logins or cookies.",),
        ).message
    if sub == "find":
        return page.find_phrase(rest).message
    if sub == "scroll":
        return page.scroll(rest or "down").message
    if sub in {"back", "forward", "refresh"}:
        return {
            "back": page.go_back, "forward": page.go_forward, "refresh": page.refresh
        }[sub]().message
    if sub in {"read", "summarize"}:
        snap_page = page.extract_text(max_chars=MAX_EXTRACT_CHARS)
        if snap_page is None:
            return "No page is open. Use /page open first."
        text = "\n".join(snap_page.text_lines)
        if sub == "read":
            more = " (shortened)" if snap_page.truncated or len(text) > 2000 else ""
            return f"Text of {snap_page.origin}{more}:\n{text[:2000]}"
        return _summarize(
            session,
            DocumentExtract(
                True, snap_page.origin, "html", text, None, None, len(text), snap_page.truncated
            ),
        )
    return f"Unknown /page subcommand {sub!r}. See /help."


_WINDOW_KINDS = frozenset({
    "open_application", "focus_application", "minimize_window", "maximize_window",
    "restore_window", "close_application",
})
# Router answers that may still be an everyday request the router itself does not know.
_MAY_BE_EVERYDAY = _WINDOW_KINDS | {"question", "refused", "clarification"}
_STOP_IT_RE = re.compile(r"^stop\s+(?:it|that|this)[.!]*$", re.IGNORECASE)


def _route_through_automation(
    text: str,
    session: _CliSessionState,
    *,
    source: str = "typed",
    force_simulate: bool = False,
) -> tuple[bool, str, str]:
    """Handle stop/cancel, Phase 6 workflows, desktop intents & battery status (zero LLM).

    Returns (handled, display_text, spoken_text).
    """
    from jarvis.commands.router import strip_request_wrapper
    from jarvis.planning.hindi import to_english
    from jarvis.planning.planner import is_allowed_plan

    text = strip_address(text) or text
    requests = session.get_requests()
    if not force_simulate and (first := requests.in_progress(text, source)) is not None:
        return True, first.text, first.speech_text
    if wish := parse_screen_command(text):
        said = "I would change my own screen." if force_simulate else session.change_screen(wish)
        return True, said, said
    text = to_english(text) or text
    decision = session.assistant.router.route(text)
    if decision.intent.value in {"stop", "cancel"}:
        if force_simulate:
            return False, "", ""
        session.assistant.handle_input(text)  # Keeps the policy's emergency-stop flag in step.
        if decision.intent.value == "cancel":
            return True, session.cancel_all(), "Cancelled."
        was_on = session._automation is not None and session._automation.armed
        off = " Desktop control is off until you type slash control on." if was_on else ""
        return True, session.stop_all(), f"Stopped.{off}"

    if _STOP_IT_RE.match(text.strip()) and not force_simulate:
        session.cancel_all()  # It may mean waiting work as well as music.
    more = requests.handle(text, source=source, force_simulate=force_simulate)
    if more is not None:
        return True, more.text, more.speech_text
    everyday = session.get_everyday()
    # Search words and dictated text are data, so they are taken out before any command rule.
    wanted = everyday.understand(text) if decision.intent.value in _MAY_BE_EVERYDAY else []
    planned = is_allowed_plan(strip_request_wrapper(text))
    if wanted and not planned and wanted[0].kind not in _WINDOW_KINDS:
        done = everyday.run(wanted, source=source, force_simulate=force_simulate)
        return True, done.text, done.speech_text

    workflow_reply = _route_workflow(text, session, source=source, force_simulate=force_simulate)
    if workflow_reply is not None:
        return True, workflow_reply.text, workflow_reply.speech_text

    if not wanted and (
        decision.intent.value == "question" or decision.message.startswith("Cannot simulate")
    ):
        opened = requests.open_by_name(text, source=source, force_simulate=force_simulate)
        if opened is not None:
            return True, opened.text, opened.speech_text
    if not wanted and decision.intent.value == "question" and not force_simulate:
        wanted = everyday.guess(text)
    if wanted:
        done = everyday.run(wanted, source=source, force_simulate=force_simulate)
        return True, done.text, done.speech_text

    if decision.intent.value == "battery_status":
        from jarvis.automation.audio import read_battery_status

        msg = read_battery_status()
        return True, msg, msg

    intent_name = decision.intent.value
    if intent_name == "select_tab":
        raw_tab = decision.target or ""
        tab_index = int(raw_tab) if raw_tab.isdigit() else 0
        mapped: tuple[str, str | None, dict[str, Any]] | None = (
            "select_tab",
            None,
            {"tab_index": tab_index},
        )
    else:
        action_map: dict[str, tuple[str, str | None, dict[str, Any]]] = {
            "open_application": ("open_application", decision.target, {}),
            "focus_application": ("focus_application", decision.target, {}),
            "previous_application": ("previous_application", None, {}),
            "minimize_window": ("minimize_window", decision.target, {}),
            "maximize_window": ("maximize_window", decision.target, {}),
            "restore_window": ("restore_window", decision.target, {}),
            "show_desktop": ("show_desktop", None, {}),
            "next_tab": ("next_tab", None, {}),
            "previous_tab": ("previous_tab", None, {}),
            "new_tab": ("new_tab", None, {}),
            "reopen_closed_tab": ("reopen_closed_tab", None, {}),
            "volume_up": ("volume_up", None, {}),
            "volume_down": ("volume_down", None, {}),
            "mute_system": ("mute_system", None, {}),
            "unmute_system": ("unmute_system", None, {}),
        }
        mapped = action_map.get(intent_name)
    if mapped is None:
        if decision.message.startswith("Cannot simulate") and session.get_automation().armed:
            msg = _not_understood(decision.target or "", decision.message)
            return True, msg, msg
        return False, "", ""

    act_name, target_app, act_args = mapped
    ctrl = session.get_automation()
    res = ctrl.propose(
        act_name,
        target_app=target_app,
        args=act_args,
        source=source,
        force_simulate=force_simulate,
    )
    return True, res.message, res.speech_text


def _not_understood(name: str, message: str) -> str:
    """One short line: JARVIS cannot hear the next request while it reads out a long one."""
    if len(name.split()) > 4 or " and " in f" {name} ":
        return "I did not understand all of that, so I did nothing. Please ask for one thing."
    hint = message.find("Did you mean")
    more = f" {message[hint:]}" if hint >= 0 else ""
    return f"I could not find an app or a file called {name}.{more}"


def _handle_control_command(args: list[str], session: _CliSessionState) -> str:
    """Trusted typed-only /control command dispatcher (never callable by speech or LLM)."""
    if not args:
        args = ["status"]
    sub = args[0].strip().lower()
    ctrl = session.get_automation()

    if sub == "status":
        return ctrl.status_text()
    if sub == "on":
        return ctrl.arm()
    if sub == "off":
        session.cancel_plan()
        return ctrl.disarm()
    if sub == "apps":
        return ctrl.list_apps_text()
    if sub == "target":
        if len(args) < 2:
            return "Usage: /control target chrome | edge | clear"
        tgt = args[1].strip().lower()
        if tgt == "clear":
            return ctrl.clear_target()
        return ctrl.set_browser_target(tgt)
    return f"Unknown /control subcommand {sub!r}. Use: status, on, off, apps, target."


def _handle_tts_command(args: list[str], session: _CliSessionState) -> str:
    """Handle /tts subcommands strictly offline without downloads or surprise playback."""
    from jarvis.speech.tts.base import JARVIS_GB_HIGH_PROFILE
    from jarvis.speech.tts.piper import PiperTTSBackend
    from jarvis.speech.tts.windows import WindowsSAPIBackend

    if not args:
        args = ["status"]
    sub = args[0].strip().lower()
    tts = session.get_tts()

    if sub == "on":
        st = tts.get_status()
        if st is not None and not st.ready:
            return (
                f"Cannot enable '{tts.profile_id}': {st.detail}\n"
                "Text mode remains active. Use /tts voices to inspect installed profiles."
            )
        tts.enable()
        return (
            f"Speech output enabled ({tts.profile_id}, gain={int(round(tts.gain * 100))}%, "
            f"speed={tts.speed:.2f}). Type /tts off to disable."
        )
    if sub == "off":
        tts.disable()
        return "Speech output disabled, playback stopped, and voice resources released."
    if sub == "stop":
        tts.stop_playback()
        return "Playback silenced (text conversation unchanged)."
    if sub == "status":
        st = tts.get_status()
        if st is None:
            return "TTS controller initialized with no backend."
        return (
            f"TTS enabled   : {'YES' if tts.enabled else 'NO (text-only mode)'}\n"
            f"Active profile: {st.profile_id} ({st.backend_name})\n"
            f"Ready         : {st.ready} (runtime={st.runtime_installed}, "
            f"onnx={st.model_present}, json={st.config_present}, hash_ok={st.hash_verified})\n"
            f"Sample rate   : {st.sample_rate_hz or 'unknown'} Hz | eSpeak={st.espeak_voice}\n"
            f"App gain/speed: {int(round(tts.gain * 100))}% / {tts.speed:.2f}x (app-only)\n"
            f"Output device : {session.config.tts.output_device}\n"
            f"Policy state  : {tts.state.value} | Detail: {st.detail}"
        )
    if sub == "voices":
        p_st = PiperTTSBackend(
            model_path=session.config.project_root / session.config.tts.model_path,
            config_path=session.config.project_root / session.config.tts.config_path,
        ).get_status()
        w_st = WindowsSAPIBackend(session.config.speech.voice).get_status()
        return (
            "Local TTS voice profiles (no downloads performed):\n"
            f"  - {JARVIS_GB_HIGH_PROFILE.profile_id}: "
            f"{'READY' if p_st.ready else 'NOT READY'} — {p_st.detail}\n"
            f"  - windows_sapi: {'AVAILABLE (fallback only)' if w_st.ready else 'UNAVAILABLE'} — "
            f"{w_st.espeak_voice}"
        )
    if sub == "voice":
        if len(args) < 2:
            return "Usage: /tts voice jarvis_gb_high | windows_sapi"
        choice = args[1].strip().lower()
        if choice == "jarvis_gb_high":
            backend = PiperTTSBackend(
                model_path=session.config.project_root / session.config.tts.model_path,
                config_path=session.config.project_root / session.config.tts.config_path,
            )
            tts.set_backend(backend, "jarvis_gb_high")
            return f"Selected target profile 'jarvis_gb_high' ({backend.get_status().detail})."
        if choice == "windows_sapi":
            backend = WindowsSAPIBackend(session.config.speech.voice)
            tts.set_backend(backend, "windows_sapi")
            return (
                f"Selected fallback 'windows_sapi' ({session.config.speech.voice}). "
                "Note: fallback does not satisfy the target Piper voice milestone."
            )
        return f"Unknown voice profile {choice!r}. Use /tts voices."
    if sub == "volume":
        if len(args) < 2:
            return f"Current app-only TTS volume: {int(round(tts.gain * 100))}%"
        try:
            pct = int(args[1])
        except ValueError:
            return "Volume must be an integer between 0 and 100."
        if not (0 <= pct <= 100):
            return "Volume must be between 0 and 100."
        tts.gain = pct / 100.0
        return f"App-only TTS volume set to {pct}% (Windows volume unchanged)."
    if sub == "speed":
        if len(args) < 2:
            return f"Current TTS speed: {tts.speed:.2f}x"
        try:
            spd = float(args[1])
        except ValueError:
            return "Speed must be a number between 0.5 and 2.0."
        if not (0.5 <= spd <= 2.0):
            return "Speed must be between 0.5 and 2.0."
        tts.speed = spd
        return f"TTS speaking speed set to {spd:.2f}x (1.0 = model-native cadence)."
    if sub == "test":
        st = tts.get_status()
        if st is None or not st.ready:
            return f"Cannot run /tts test: {st.detail if st else 'no backend'}."
        sample = "The local voice system is ready. You can interrupt me at any time."
        prev = tts.enabled
        tts.enabled = True
        tts.speak_text(sample)
        tts.enabled = prev or tts.enabled
        return f"Playing test phrase ({st.profile_id}, {int(round(tts.gain * 100))}% gain)."

    return f"Unknown /tts subcommand {sub!r}. Type /help."


def _handle_hands_free_command(cmd: str, args: list[str], session: _CliSessionState) -> str:
    """Typed controls for hands-free listening."""
    sub = args[0].lower() if args else "status"
    runtime = session.runtime
    if cmd == "/wake" and sub == "on":
        return session.start_hands_free()[1]
    if runtime is None:
        return "Hands-free listening is off. Type /wake on to start it."
    if cmd == "/wake" and sub == "off":
        session.stop_hands_free()
        return "Hands-free listening is off and the microphone is closed."
    actions: dict[tuple[str, str], Any] = {
        ("/wake", "status"): runtime.status_text,
        ("/session", "status"): runtime.status_text,
        ("/session", "end"): runtime.end_conversation,
        ("/listening", "pause"): runtime.pause,
        ("/listening", "resume"): runtime.resume,
        ("/mic", "mute"): runtime.mute,
        ("/mic", "unmute"): runtime.resume,
    }
    action = actions.get((cmd, sub))
    if action is None:
        return (
            "Usage: /wake on|off|status, /listening pause|resume, /mic mute|unmute, "
            "/session status|end"
        )
    return str(action())


def _handle_slash_command(
    raw_cmd: str,
    assistant: JarvisAssistant,
    config: JarvisConfig,
    session: _CliSessionState | None = None,
) -> tuple[bool, str]:
    """Handle known slash commands safely. Returns (should_exit, message)."""
    parts = raw_cmd.strip().split()
    cmd = parts[0].lower()
    args = parts[1:]
    active_session = session if session is not None else _CliSessionState(config, assistant)

    if cmd in {"/exit", "/quit"}:
        active_session.close()
        return True, "Goodbye."
    if cmd == "/help":
        return False, HELP_TEXT
    if cmd == "/version":
        return False, f"{__app_name__} v{__version__}"
    if cmd == "/status":
        auto = active_session._automation
        armed = auto is not None and auto.armed
        mode = "ON (/control status shows what asks first)" if armed else "off"
        return False, f"{assistant.status_summary()}\nLive control now: {mode}"
    if cmd in {"/doctor", "/diagnostics"}:
        checks = run_diagnostics(config, ai_provider=assistant.ai)
        return False, format_report_text(checks)
    if cmd == "/models":
        return False, _format_models(assistant)
    if cmd in {"/memory", "/resources"}:
        return False, _format_memory(config)
    if cmd == "/config":
        return False, json.dumps(config.to_safe_dict(), indent=2)
    if cmd == "/clear":
        os.system("cls" if os.name == "nt" else "clear")
        return False, "Screen cleared (session memory unchanged; use /forget to clear memory)."
    if cmd == "/history":
        return False, assistant.memory.format_history()
    if cmd in {"/forget", "/new"}:
        assistant.forget_conversation()
        if active_session._automation is not None:
            active_session._automation.forget_session()
        active_session.reset_phase6_session()
        if active_session._tts is not None:
            active_session._tts.forget_all()
        return (
            False,
            "Session memory cleared, live control disarmed, and pending actions cancelled. "
            "(Note: terminal scrollback and OS memory pages are not securely wiped.)",
        )
    if cmd == "/context":
        return False, assistant.get_context_report().format_text()
    if cmd == "/stop":
        return False, active_session.stop_all()
    if cmd == "/reset":
        assistant.reset_conversation()
        assistant.policy.reset_emergency_stop()
        if active_session._automation is not None:
            active_session._automation.forget_session()
        active_session.reset_phase6_session()
        if active_session._tts is not None:
            active_session._tts.forget_all()
        return False, "Started a fresh session, disarmed control, and reset emergency stop."
    if cmd == "/unload":
        try:
            assistant.ai.unload_model(config.ollama.model)
            return False, f"Requested unload for model '{config.ollama.model}'."
        except OllamaError as exc:
            return False, f"Unable to unload model: {exc}"
    if cmd == "/benchmark":
        return False, _run_quick_benchmark(assistant)
    if cmd == "/voice":
        from jarvis.speech.push_to_talk import detect_console_ptt_support

        ptt = detect_console_ptt_support()
        active_session.voice_enabled = True
        return (
            False,
            f"Voice controls enabled for this session (nothing is recording yet).\n"
            f"Mode: {ptt.mode_label}\n"
            "Use /listen to capture one utterance, /speech-status to check setup, "
            "/text to return to keyboard mode.",
        )
    if cmd == "/text":
        active_session.disable_voice()
        return False, "Switched to keyboard-only text mode. Voice resources released."
    if cmd == "/mic" and not args:
        from jarvis.speech.microphone import (
            format_device_list,
            is_sounddevice_available,
            list_input_devices,
        )

        if not is_sounddevice_available():
            return False, "sounddevice is not installed. Run: .\\scripts\\setup.ps1"
        try:
            devices = list_input_devices(selected_device=config.speech.device)
            return False, format_device_list(devices)
        except Exception as exc:
            return False, f"Unable to list microphones: {exc}"
    if cmd == "/mic-test":
        return False, _run_mic_level_test(config)
    if cmd == "/language":
        from jarvis.speech.transcriber import VALID_LANGUAGES

        if not args:
            return False, (
                f"Speech language: {active_session.language} "
                f"(supported: {', '.join(sorted(VALID_LANGUAGES))}). "
                "Change with: /language auto | en | hi"
            )
        choice = args[0].strip().lower()
        if choice not in VALID_LANGUAGES:
            return False, f"Unsupported language {choice!r}. Choose one of: auto, en, hi."
        active_session.set_language(choice)
        return False, f"Speech language set to '{choice}' for this session."
    if cmd == "/speech-status":
        return False, _format_speech_status(active_session)
    if cmd == "/speech-benchmark":
        return False, _run_offline_speech_benchmark(config)
    if cmd == "/listen":
        if active_session.runtime is not None:
            return False, active_session.runtime.listen_now()
        return False, _run_interactive_listen(active_session)
    if cmd == "/cancel":
        return False, active_session.cancel_all()
    if cmd == "/control":
        return False, _handle_control_command(args, active_session)
    if cmd == "/simulate":
        if not args:
            return False, "Usage: /simulate <command>"
        phrase = " ".join(args)
        handled, disp, spk = _route_through_automation(
            phrase, active_session, source="typed", force_simulate=True
        )
        if handled:
            if active_session._tts is not None and active_session._tts.enabled:
                active_session._tts.speak_text(spk)
            return False, disp
        dec = assistant.router.route(phrase)
        return False, dec.message or f"[SIMULATION] Intent={dec.intent.value} (no action executed)."
    if cmd == "/confirm":
        if len(args) != 1 or not args[0].isdigit():
            return False, "Usage: /confirm <numeric_id>"
        runtime = active_session.runtime
        if runtime is not None:
            runtime.confirm_started()
        try:
            res = active_session.get_automation().confirm(int(args[0]))
            follow = active_session.get_workflow().after_confirm(res)
            if follow is None:
                active_session.say(res.speech_text)
                return False, res.message
            active_session.say(follow.speech_text)
            return False, f"{res.message}\n{follow.text}"
        finally:
            if runtime is not None:
                runtime.confirm_finished()
    if cmd == "/saved":
        if args and args[0].lower() == "erase":
            return False, active_session.get_requests().erase_everything()
        return False, active_session.get_requests().saved_text()
    if cmd in {"/wake", "/listening", "/session"} or (cmd == "/mic" and args):
        return False, _handle_hands_free_command(cmd, args, active_session)
    if cmd == "/tts":
        return False, _handle_tts_command(args, active_session)
    if cmd == "/permissions":
        auto = active_session.get_automation()
        fs = active_session.get_file_service()
        grants = fs.sandbox.list_grants()
        g_txt = (
            ", ".join(f"{g.alias}({g.scope.value})" for g in grants)
            if grants
            else "none (deny-by-default)"
        )
        return False, (
            f"Automation : {'ARMED' if auto.armed else 'SIMULATION ONLY'}\n"
            f"File roots : {g_txt}\n"
            f"Timer      : {active_session.get_timer().status_text()}"
        )
    if cmd == "/grant":
        from jarvis.files.sandbox import FileScope

        # Parsed from the raw line so quotes and double spaces in a path survive.
        fields = raw_cmd.strip().split(maxsplit=2)
        path_text, _, scope_raw = fields[2].rpartition(" ") if len(fields) == 3 else ("", "", "")
        if not path_text.strip():
            return False, "Usage: /grant <name> <folder path> <list_only|read_content|write>"
        try:
            scope = FileScope(scope_raw.strip().lower())
        except ValueError:
            return False, "Scope must be: list_only, read_content, or write."
        _, msg = active_session.get_file_service().sandbox.grant(
            args[0], path_text.strip().strip('"'), scope
        )
        return False, msg
    if cmd == "/revoke":
        if len(args) != 1:
            return False, "Usage: /revoke <alias>"
        _, msg = active_session.get_file_service().sandbox.revoke(args[0])
        return False, msg
    if cmd == "/files":
        return False, _handle_files_command(raw_cmd, active_session)
    if cmd == "/page":
        return False, _handle_page_command(_split_args(raw_cmd)[1:], active_session)
    if cmd == "/plan":
        from jarvis.planning.planner import build_deterministic_plan

        sub = args[0].lower() if len(args) == 1 else ("" if args else "status")
        wf = active_session.get_workflow()
        if sub == "status":
            return False, active_session.get_planner_runner().status_text()
        if sub == "run":
            return False, wf.run_or_resume().text
        if sub == "cancel":
            return False, "Plan dropped." if wf.cancel() else "No plan is waiting."
        request = raw_cmd.strip().split(maxsplit=1)[1]
        plan = build_deterministic_plan(request, source="typed")
        return False, wf.start(plan, preview_only=True).text
    if cmd == "/routines":
        rm = active_session.get_routines()
        rm.reload()
        if rm.load_error:
            return False, f"The routines file has a problem: {rm.load_error}"
        rlist = rm.list_routines()
        if not rlist:
            return False, "No routines loaded."
        return False, "\n".join(f"  - {r.routine_id}: {r.description}" for r in rlist)
    if cmd == "/routine":
        if len(args) < 2:
            return False, "Usage: /routine <show|preview|run> <name>"
        sub, key = args[0].lower(), " ".join(args[1:])
        if sub in {"preview", "run"}:
            plan = _routine_plan(active_session, key)
            wf = active_session.get_workflow()
            return False, wf.start(plan, preview_only=(sub == "preview")).text
        if sub == "show":
            rm = active_session.get_routines()
            rm.reload()
            r = rm.resolve(key)
            if r is None:
                return False, rm.load_error or f"Unknown routine {key!r}."
            lines = [f"Routine '{r.routine_id}': {r.description} (hash={r.content_hash})"]
            lines.extend(f"  {i}. {s.description}" for i, s in enumerate(r.steps, start=1))
            return False, "\n".join(lines)
        return False, f"Unknown /routine subcommand {sub!r}."
    if cmd == "/timer":
        timer = active_session.get_timer()
        if not args or args[0].lower() == "status":
            return False, timer.status_text()
        if args[0].lower() == "cancel":
            return False, timer.cancel()
        if args[0].lower() == "start" and len(args) >= 2:
            from jarvis.planning.intents import parse_duration

            length = parse_duration(" ".join(args[1:]))
            if length is not None:
                return False, timer.start(seconds=length)[1]
        return False, "Usage: /timer [start <minutes, or 10s / 5m / 1h>|status|cancel]"
    if cmd == "/skills":
        from jarvis.skills.registry import list_capabilities

        return False, "\n".join(
            f"  - {c.skill_id}: {'READY' if c.available else 'UNAVAILABLE'} — {c.display_name}"
            for c in list_capabilities()
        )

    return False, f"Unknown command '{cmd}'. Type /help to view available commands."


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jarvis",
        description="JARVIS — local-first Windows AI assistant CLI (simulation only).",
    )
    parser.add_argument("--version", action="store_true", help="Show JARVIS version and exit.")
    parser.add_argument("--doctor", action="store_true", help="Run system diagnostics and exit.")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Format --doctor or --simulate output as JSON.",
    )
    parser.add_argument(
        "--ask",
        type=str,
        metavar="QUESTION",
        help="Send a single text question to the local AI model and exit.",
    )
    parser.add_argument(
        "--simulate",
        type=str,
        metavar="COMMAND",
        help="Classify and simulate a desktop command without executing it.",
    )
    parser.add_argument(
        "--benchmark",
        action="store_true",
        help="Run the quick deterministic router benchmark and exit.",
    )
    parser.add_argument(
        "--wake", action="store_true",
        help='Start this terminal with "Hey JARVIS" listening on.',
    )
    parser.add_argument(
        "--background", action="store_true",
        help='Run "Hey JARVIS" with a tray icon and no terminal prompt.',
    )
    parser.add_argument(
        "--wake-test", action="store_true",
        help='Short guided check of "Hey JARVIS" with your microphone (asks before starting).',
    )
    parser.add_argument(
        "--muted", action="store_true",
        help="Start with the microphone closed.",
    )
    parser.add_argument(
        "--text", action="store_true",
        help="Start with typing only: no microphone, no speech, desktop control off.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        metavar="PATH",
        help="Optional path to an explicit TOML configuration file.",
    )
    return parser


def _answer_typed(text: str, session: _CliSessionState, write: Callable[[str], None]) -> None:
    """Answer one typed request: actions and local tools first, then the language model."""
    assistant = session.assistant
    # Check Phase 5 controlled desktop actions & read-only battery first (zero LLM).
    handled, shown, spoken = _route_through_automation(text, session, source="typed")
    if handled:
        write(f"JARVIS: {shown}\n")
        session.remember_said(spoken)
        session.say(spoken)
        return

    streamed = False
    tts = session._tts if (session._tts is not None and session._tts.enabled) else None
    gen, req = tts.begin_turn() if tts is not None else (0, 0)

    def _on_token(token: str) -> None:
        nonlocal streamed
        write(token if streamed else f"JARVIS: {token}")
        streamed = True
        if tts is not None:
            tts.feed_token(token, generation=gen, request_id=req)

    try:
        reply = assistant.handle_input(text, on_token=_on_token)
    except KeyboardInterrupt:
        assistant.cancel_active()
        if tts is not None:
            tts.stop_playback()
        write("\nJARVIS: Operation cancelled.\n" if streamed else "JARVIS: Operation cancelled.\n")
        return

    session.remember_said(reply.text)
    if streamed:
        write("\n")
        if tts is not None and reply.error is None:
            tts.flush_turn(generation=gen, request_id=req)
        return
    write(f"JARVIS: {reply.text}\n")
    # Speak local utilities and simulations without replaying streamed replies.
    if tts is not None and reply.error is None and reply.mode in {
        "utility", "simulation", "clarification", "chat",
    }:
        tts.speak_text(reply.text)


_IMMEDIATE = {
    "/stop", "/cancel", "/exit", "/quit", "/mic", "/listening", "/listen", "/wake", "/session"
}


def is_immediate(text: str, session: _CliSessionState) -> bool:
    """Stop, cancel and microphone controls never wait behind other work."""
    if text.startswith("/"):
        return text.split()[0].lower() in _IMMEDIATE
    return session.assistant.router.route(text).intent.value in {"stop", "cancel"}


def handle_typed(text: str, session: _CliSessionState, write: Callable[[str], None]) -> bool:
    """Handle one typed line in the terminal or the JARVIS window. True means exit."""

    def _run() -> bool:
        if not text.startswith("/"):
            _answer_typed(text, session, write)
            return False
        try:
            leave, message = _handle_slash_command(
                text, session.assistant, session.config, session
            )
        except KeyboardInterrupt:
            leave, message = False, session.cancel_all()
        if message:
            write(f"JARVIS: {message}\n")
        return leave

    if session.runtime is None or is_immediate(text, session):
        return _run()
    # While hands-free is on, spoken and typed work take turns on one thread.
    return bool(session.runtime.run_typed(_run, urgent=text.lower().startswith("/confirm")))


def _write_terminal(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def _run_repl(
    assistant: JarvisAssistant, config: JarvisConfig, *, wake: bool = False, muted: bool = False,
    text_only: bool = False,
) -> int:
    session = _CliSessionState(config, assistant)
    print(_build_banner(config, text_only=text_only))
    if not text_only:
        wake = wake or config.startup.hands_free
        if note := session.apply_startup():
            print(f"JARVIS: {note}")
    if assistant.profile.problem:
        print(f"JARVIS: {assistant.profile.problem}")
    if config.tts.enabled:
        tts_status = session.get_tts().get_status()
        if tts_status is None or not tts_status.ready:
            session.get_tts().enabled = False
            print("JARVIS: Speech is set to on, but the voice is not ready. See /tts status.")
    if wake or config.wake_word.enabled:
        print(f"JARVIS: {session.start_hands_free(muted=muted)[1]}")
    while True:
        try:
            user_input = input("You: ")
        except (EOFError, KeyboardInterrupt):
            session.close()
            print("\nJARVIS: Goodbye.")
            return 0

        stripped = user_input.strip()
        if not stripped:
            continue

        if handle_typed(stripped, session, _write_terminal):
            return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the JARVIS CLI."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.version:
        print(f"{__app_name__} v{__version__}")
        return 0

    try:
        config = load_config(args.config)
    except JarvisError as exc:
        print(f"[ERROR] Configuration error: {exc}", file=sys.stderr)
        return 2

    setup_logging(config.logging, config.logs_dir)
    logger.info("Starting %s v%s.", config.application.name, __version__)

    profile = load_profile(config.data_dir / FILE_NAME)
    config = with_names(config, profile)
    assistant = JarvisAssistant(
        config, server=server_manager_for(config.ollama), profile=profile
    )

    try:
        if args.doctor:
            checks = run_diagnostics(config, ai_provider=assistant.ai)
            if args.json:
                print(json.dumps(report_to_dict(checks), indent=2))
            else:
                print(format_report_text(checks))
            return 0

        if args.simulate is not None:
            sim_session = _CliSessionState(config, assistant)
            wf_reply = _route_workflow(
                args.simulate, sim_session, source="typed", force_simulate=True
            )
            decision = assistant.router.route(args.simulate)
            if wf_reply is not None:
                payload = {
                    "intent": "workflow", "mode": "simulation", "execution_allowed": False,
                    "message": wf_reply.text,
                }
                print(json.dumps(payload, indent=2) if args.json else wf_reply.text)
            elif args.json:
                print(json.dumps(decision.to_dict(), indent=2))
            else:
                if decision.message:
                    print(decision.message)
                else:
                    print(json.dumps(decision.to_dict(), indent=2))
            return 0

        if args.benchmark:
            print(_run_quick_benchmark(assistant))
            return 0

        if args.ask is not None:
            streamed = False

            def _stream_out(token: str) -> None:
                nonlocal streamed
                streamed = True
                sys.stdout.write(token)
                sys.stdout.flush()

            reply = assistant.handle_input(args.ask, on_token=_stream_out)
            if streamed:
                print()
            else:
                print(reply.text)
            return 0 if reply.error is None else 1

        if args.wake_test:
            import subprocess

            script = config.project_root / "scripts" / "verify_phase7.py"
            return subprocess.run(
                [sys.executable, str(script), "--mode", "wake", "--quick"], check=False
            ).returncode
        if args.background:
            from jarvis.interfaces.background import run_background

            return run_background(config, muted=args.muted, profile=profile)
        return _run_repl(
            assistant, config, wake=args.wake, muted=args.muted, text_only=args.text
        )
    except KeyboardInterrupt:
        assistant.cancel_active()
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except JarvisError as exc:
        if config.application.debug:
            raise
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    finally:
        assistant.close()
