"""Lightweight terminal CLI for JARVIS (Phase 1)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from jarvis import __app_name__, __version__
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import JarvisConfig, load_config
from jarvis.core.exceptions import JarvisError, OllamaError
from jarvis.core.logging_config import get_logger, setup_logging
from jarvis.diagnostics.health_check import format_report_text, report_to_dict, run_diagnostics
from jarvis.diagnostics.resources import get_memory_snapshot

logger = get_logger("interfaces.cli")

HELP_TEXT = """Available slash commands:
  /help       Show this help message
  /status     Show local AI availability, RAM status, and safety mode
  /doctor     Run full system and environment diagnostics
  /models     List locally installed and currently loaded Ollama models
  /memory     Show current RAM usage and memory policy thresholds
  /config     Display active sanitized configuration
  /clear      Clear the terminal screen
  /reset      Clear in-memory conversation history and emergency stop
  /unload     Request Ollama to unload the configured model from RAM
  /benchmark  Run the lightweight deterministic benchmark summary
  /version    Show JARVIS version
  /exit       Exit JARVIS (alias: /quit)

Examples:
  What is artificial intelligence?
  Switch to Chrome
  Open Notepad
  Next tab please
  How do I switch tabs?"""


def _build_banner(config: JarvisConfig) -> str:
    return (
        f"{config.application.name} v{__version__}\n"
        "Local AI Assistant\n"
        "\n"
        "AI Engine      : Ollama\n"
        f"Language Model : {config.ollama.model}\n"
        "Inference      : Local\n"
        "Automation     : Simulation only\n"
        "Voice Input    : Disabled\n"
        "Voice Output   : Disabled\n"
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
        state = " [LOADED]" if model.name.lower() in running_map else ""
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
    return (
        f"RAM available : {snap.available_gib:.2f} GiB / {snap.total_gib:.2f} GiB "
        f"({snap.used_percent:.1f}% used)\n"
        f"Policy status : {snap.status.value}\n"
        f"Thresholds    : monitor <= {config.performance.memory_monitor_mb / 1024:.2f} GiB, "
        f"warn < {config.performance.memory_warning_mb / 1024:.2f} GiB, "
        f"critical < {config.performance.memory_critical_mb / 1024:.2f} GiB"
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


def _handle_slash_command(
    raw_cmd: str,
    assistant: JarvisAssistant,
    config: JarvisConfig,
) -> tuple[bool, str]:
    """Handle known slash commands safely. Returns (should_exit, message)."""
    cmd = raw_cmd.strip().lower().split()[0]

    if cmd in {"/exit", "/quit"}:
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
        return False, ""
    if cmd == "/reset":
        assistant.reset_conversation()
        assistant.policy.reset_emergency_stop()
        return False, "Conversation history cleared and emergency stop reset."
    if cmd == "/unload":
        try:
            assistant.ai.unload_model(config.ollama.model)
            return False, f"Requested unload for model '{config.ollama.model}'."
        except OllamaError as exc:
            return False, f"Unable to unload model: {exc}"
    if cmd == "/benchmark":
        return False, _run_quick_benchmark(assistant)

    return False, f"Unknown command '{cmd}'. Type /help to view available commands."


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jarvis",
        description="JARVIS Phase 1 — local-first Windows AI assistant CLI (simulation only).",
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
    print(_build_banner(config))
    while True:
        try:
            user_input = input("You: ")
        except EOFError:
            print("\nJARVIS: Goodbye.")
            return 0
        except KeyboardInterrupt:
            print("\nJARVIS: Goodbye.")
            return 0

        stripped = user_input.strip()
        if not stripped:
            continue

        if stripped.startswith("/"):
            should_exit, message = _handle_slash_command(stripped, assistant, config)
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
    logger.info("Starting %s v%s (Phase 1).", config.application.name, __version__)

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
