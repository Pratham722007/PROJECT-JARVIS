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
        "Voice Output   : Disabled (Phase 4)\n"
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
        return result.reply.text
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
        active_session.disable_voice()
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
        return (
            False,
            "Session memory cleared and pending requests invalidated. "
            "(Note: terminal scrollback and OS memory pages are not securely wiped.)",
        )
    if cmd == "/context":
        return False, assistant.get_context_report().format_text()
    if cmd == "/stop":
        assistant.cancel_active()
        if active_session._pipeline is not None:
            active_session._pipeline.cancel()
        return False, "Stop signal sent; active work cancelled."
    if cmd == "/reset":
        assistant.reset_conversation()
        assistant.policy.reset_emergency_stop()
        return False, "Started a fresh session and reset emergency stop."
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
        return False, "Cancelled any pending voice or AI work."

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

        streamed_any = False

        def _on_token(token: str) -> None:
            nonlocal streamed_any
            if not streamed_any:
                sys.stdout.write("JARVIS: ")
                streamed_any = True
            sys.stdout.write(token)
            sys.stdout.flush()

        try:
            reply = assistant.handle_input(stripped, on_token=_on_token)
        except KeyboardInterrupt:
            assistant.cancel_active()
            if streamed_any:
                print()
            print("JARVIS: Operation cancelled.")
            continue

        if streamed_any:
            print()
        else:
            print(f"JARVIS: {reply.text}")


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
