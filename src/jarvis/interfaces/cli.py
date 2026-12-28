"""Lightweight terminal CLI for JARVIS (Phase 1 + Phase 2 opt-in voice controls).

Text mode is the default. Optional audio packages (`sounddevice`, `numpy`) are NEVER
imported at startup so typed usage works cleanly even when voice dependencies are absent.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from jarvis import __app_name__, __version__
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import JarvisConfig, load_config
from jarvis.core.exceptions import JarvisError, OllamaError
from jarvis.core.logging_config import get_logger, setup_logging
from jarvis.diagnostics.health_check import format_report_text, report_to_dict, run_diagnostics
from jarvis.diagnostics.resources import get_memory_snapshot

logger = get_logger("interfaces.cli")

HELP_TEXT = """Available slash commands:
  /help              Show this help message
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
  /listen            Capture one explicit utterance (press Enter to stop, or F8 hold)
  /mic               List microphone input devices without recording
  /mic-test          Run a short, explicitly confirmed microphone level test
  /language [code]   Show or select speech language: auto, en, or hi
  /speech-status     Show STT engine, model, device, and pipeline state
  /speech-benchmark  Run offline speech-pipeline verification checks
  /cancel            Cancel pending voice or AI work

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
  /control on        Explicit typed opt-in to supervised control (this session only)
  /control off       Disarm immediately, clear pending actions, return to simulation
  /control apps      List approved locally installed app aliases
  /control target <chrome|edge|clear>  Pin or clear browser target for tab actions
  /simulate <cmd>    Guaranteed preview with zero side effects (even when armed)
  /confirm <id>      Approve the exact displayed pending action once
  /cancel            Discard pending action or voice work

Examples:
  What is artificial intelligence?
  Switch to Chrome
  Open Notepad
  Next tab please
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

    def get_automation(self) -> Any:
        if self._automation is None:
            from jarvis.automation.controller import AutomationController

            # Always starts disarmed regardless of config or CLI flags.
            self._automation = AutomationController()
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
                if note:
                    print(f"[{state.value}] {note}")

            self._pipeline = VoicePipeline(
                self.config,
                self.assistant,
                on_state_change=_on_state,
            )
            self._pipeline.language = self.language
        return self._pipeline

    def disable_voice(self) -> None:
        self.voice_enabled = False
        if self._pipeline is not None:
            self._pipeline.release()
            self._pipeline = None


def _build_banner(config: JarvisConfig) -> str:
    return (
        f"{config.application.name} v{__version__}\n"
        "Local AI Assistant\n"
        "\n"
        "AI Engine      : Ollama\n"
        f"Language Model : {config.ollama.model}\n"
        "Inference      : Local\n"
        "Automation     : Simulation only\n"
        "Voice Input    : Opt-in (/voice — text mode active)\n"
        f"Voice Output   : {'Enabled' if config.tts.enabled else 'Opt-in (/tts on)'}\n"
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
        f"(language={session.language}). Press Enter to STOP recording (Ctrl+C cancels)."
    )

    def _wait_enter() -> None:
        try:
            input()
        except (EOFError, KeyboardInterrupt):
            pipeline.cancel()
            return
        stop_event.set()

    stopper = threading.Thread(target=_wait_enter, daemon=True)
    stopper.start()

    streamed = False

    def _on_token(token: str) -> None:
        nonlocal streamed
        if not streamed:
            sys.stdout.write("JARVIS: ")
            streamed = True
        sys.stdout.write(token)
        sys.stdout.flush()

    try:
        result = pipeline.run_utterance(
            stop_event=stop_event,
            review_callback=_cli_review_callback if cfg.speech.review_transcript else None,
            on_token=_on_token,
        )
    except KeyboardInterrupt:
        pipeline.cancel()
        return "Voice request cancelled."

    if streamed:
        print()
    if result.cancelled:
        return "Voice request cancelled."
    if result.error:
        return result.error
    if result.reply is not None and not streamed:
        # Voice-originated desktop actions go through supervised preview (never auto-dispatch).
        if result.transcript:
            handled, disp, spk = _route_through_automation(
                result.transcript, session, source="voice"
            )
            if handled:
                if session._tts is not None and session._tts.enabled:
                    session._tts.speak_text(spk)
                return disp
        if session._tts is not None and session._tts.enabled:
            session._tts.speak_text(result.reply.text)
        return result.reply.text
    if streamed and session._tts is not None and session._tts.enabled and result.reply is not None:
        session._tts.speak_text(result.reply.text)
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


def _route_through_automation(
    text: str,
    session: _CliSessionState,
    *,
    source: str = "typed",
    force_simulate: bool = False,
) -> tuple[bool, str, str]:
    """Handle Phase 5 desktop intents & battery status cleanly via AutomationController.

    Returns (handled, display_text, spoken_text).
    """
    decision = session.assistant.router.route(text)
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
        if active_session._automation is not None:
            active_session._automation.forget_session()
        active_session.disable_voice()
        active_session.shutdown_tts()
        return True, "Goodbye."
    if cmd == "/help":
        return False, HELP_TEXT
    if cmd == "/version":
        return False, f"{__app_name__} v{__version__}"
    if cmd == "/status":
        return False, assistant.status_summary()
    if cmd == "/doctor":
        checks = run_diagnostics(config, ai_provider=assistant.ai)
        return False, format_report_text(checks)
    if cmd == "/models":
        return False, _format_models(assistant)
    if cmd == "/memory":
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
        assistant.cancel_active()
        if active_session._pipeline is not None:
            active_session._pipeline.cancel()
        if active_session._automation is not None:
            active_session._automation.disarm()
        if active_session._tts is not None:
            active_session._tts.stop_playback()
        return False, "Stop signal sent; active work cancelled and live control disarmed."
    if cmd == "/reset":
        assistant.reset_conversation()
        assistant.policy.reset_emergency_stop()
        if active_session._automation is not None:
            active_session._automation.forget_session()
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
    if cmd == "/mic":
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
        active_session.language = choice
        if active_session._pipeline is not None:
            active_session._pipeline.language = choice
        return False, f"Speech language set to '{choice}' for this session."
    if cmd == "/speech-status":
        return False, _format_speech_status(active_session)
    if cmd == "/speech-benchmark":
        return False, _run_offline_speech_benchmark(config)
    if cmd == "/listen":
        return False, _run_interactive_listen(active_session)
    if cmd == "/cancel":
        assistant.cancel_active()
        if active_session._pipeline is not None:
            active_session._pipeline.cancel()
        if active_session._automation is not None:
            active_session._automation.cancel_pending()
        if active_session._tts is not None:
            active_session._tts.stop_playback()
        return False, "Cancelled any pending action, voice, playback, or AI work."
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
        res = active_session.get_automation().confirm(int(args[0]))
        if active_session._tts is not None and active_session._tts.enabled:
            active_session._tts.speak_text(res.speech_text)
        return False, res.message
    if cmd == "/tts":
        return False, _handle_tts_command(args, active_session)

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
        "--config",
        type=Path,
        metavar="PATH",
        help="Optional path to an explicit TOML configuration file.",
    )
    return parser


def _run_repl(assistant: JarvisAssistant, config: JarvisConfig) -> int:
    session = _CliSessionState(config, assistant)
    print(_build_banner(config))
    while True:
        try:
            user_input = input("You: ")
        except EOFError:
            session.disable_voice()
            print("\nJARVIS: Goodbye.")
            return 0
        except KeyboardInterrupt:
            session.disable_voice()
            print("\nJARVIS: Goodbye.")
            return 0

        stripped = user_input.strip()
        if not stripped:
            continue

        if stripped.startswith("/"):
            should_exit, message = _handle_slash_command(stripped, assistant, config, session)
            if message:
                print(f"JARVIS: {message}")
            if should_exit:
                return 0
            continue

        # Check Phase 5 controlled desktop actions & read-only battery first (zero LLM).
        handled_auto, disp_auto, spk_auto = _route_through_automation(
            stripped, session, source="typed"
        )
        if handled_auto:
            print(f"JARVIS: {disp_auto}")
            if session._tts is not None and session._tts.enabled:
                session._tts.speak_text(spk_auto)
            continue

        streamed_any = False
        tts = session._tts if (session._tts is not None and session._tts.enabled) else None
        tts_gen = 0
        tts_req = 0
        if tts is not None:
            tts_gen, tts_req = tts.begin_turn()

        def _on_token(
            token: str,
            _tts: Any = tts,
            _gen: int = tts_gen,
            _req: int = tts_req,
        ) -> None:
            nonlocal streamed_any
            if not streamed_any:
                sys.stdout.write("JARVIS: ")
                streamed_any = True
            sys.stdout.write(token)
            sys.stdout.flush()
            if _tts is not None:
                _tts.feed_token(token, generation=_gen, request_id=_req)

        try:
            reply = assistant.handle_input(stripped, on_token=_on_token)
        except KeyboardInterrupt:
            assistant.cancel_active()
            if tts is not None:
                tts.stop_playback()
            if streamed_any:
                print()
            print("JARVIS: Operation cancelled.")
            continue

        if streamed_any:
            print()
            if tts is not None and reply.error is None:
                tts.flush_turn(generation=tts_gen, request_id=tts_req)
        else:
            print(f"JARVIS: {reply.text}")
            # Speak local utilities and simulations without replaying streamed replies.
            if tts is not None and reply.error is None and reply.mode in {
                "utility",
                "simulation",
                "clarification",
                "chat",
            }:
                tts.speak_text(reply.text)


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

    assistant = JarvisAssistant(config)

    try:
        if args.doctor:
            checks = run_diagnostics(config, ai_provider=assistant.ai)
            if args.json:
                print(json.dumps(report_to_dict(checks), indent=2))
            else:
                print(format_report_text(checks))
            return 0

        if args.simulate is not None:
            decision = assistant.router.route(args.simulate)
            if args.json:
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

        return _run_repl(assistant, config)
    except KeyboardInterrupt:
        assistant.cancel_active()
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except JarvisError as exc:
        if config.application.debug:
            raise
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
