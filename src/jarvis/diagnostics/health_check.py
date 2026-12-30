"""Comprehensive health check / doctor report for JARVIS."""

from __future__ import annotations

from typing import Any

from jarvis import __version__
from jarvis.ai.base import AIProvider
from jarvis.ai.ollama_client import OllamaClient
from jarvis.core.config import JarvisConfig
from jarvis.core.exceptions import OllamaError
from jarvis.core.types import DiagnosticCheck, DiagnosticStatus, MemoryStatus
from jarvis.diagnostics.system_info import collect_system_info


def run_diagnostics(
    config: JarvisConfig,
    *,
    ai_provider: AIProvider | None = None,
) -> list[DiagnosticCheck]:
    """Run non-destructive diagnostics without downloading or loading any model."""
    info = collect_system_info(config.project_root, config.performance)
    checks: list[DiagnosticCheck] = []

    checks.append(
        DiagnosticCheck(
            name="JARVIS version",
            status=DiagnosticStatus.OK,
            value=f"{config.application.name} v{__version__}",
            detail=f"Environment: {config.application.environment}",
        )
    )

    checks.append(
        DiagnosticCheck(
            name="Operating system",
            status=DiagnosticStatus.OK,
            value=str(info["os"]),
            detail=f"Architecture: {info['architecture']}",
        )
    )

    py_status = DiagnosticStatus.OK if info["in_venv"] else DiagnosticStatus.WARNING
    py_detail = (
        f"Executable: {info['python_executable']}"
        if info["in_venv"]
        else f"Not running inside a virtual environment ({info['python_executable']})"
    )
    checks.append(
        DiagnosticCheck(
            name="Python runtime",
            status=py_status,
            value=f"Python {info['python_version']}",
            detail=py_detail,
        )
    )

    phys = info["cpu_physical_cores"]
    logi = info["cpu_logical_processors"]
    cpu_val = f"{phys} physical / {logi} logical cores" if phys else f"{logi} logical processors"
    checks.append(
        DiagnosticCheck(
            name="CPU",
            status=DiagnosticStatus.OK,
            value=cpu_val,
            detail="CPU-only inference mode (no CUDA required)",
        )
    )

    mem = info["memory"]
    mem_state = mem["status"]
    if mem_state == MemoryStatus.NORMAL.value:
        mem_diag_status = DiagnosticStatus.OK
    elif mem_state in {MemoryStatus.MONITOR.value, MemoryStatus.WARNING.value}:
        mem_diag_status = DiagnosticStatus.WARNING
    elif mem_state == MemoryStatus.CRITICAL.value:
        mem_diag_status = DiagnosticStatus.WARNING
    else:
        mem_diag_status = DiagnosticStatus.UNAVAILABLE

    mem_detail = f"Policy state: {mem_state}"
    if mem_state == MemoryStatus.CRITICAL.value:
        mem_detail += " (cold model loading paused to avoid heavy paging)"
    elif mem_state == MemoryStatus.WARNING.value:
        mem_detail += " (low free RAM; cold model loading paused)"

    checks.append(
        DiagnosticCheck(
            name="System memory (RAM)",
            status=mem_diag_status,
            value=(
                f"{mem['available_gib']:.2f} GiB free / {mem['total_gib']:.2f} GiB total "
                f"({mem['used_percent']:.1f}% used)"
            ),
            detail=mem_detail,
        )
    )

    disk = info["project_disk"]
    disk_status = DiagnosticStatus.OK if disk["free_gib"] >= 5.0 else DiagnosticStatus.WARNING
    checks.append(
        DiagnosticCheck(
            name="Project disk space",
            status=disk_status,
            value=f"{disk['free_gib']:.2f} GiB free / {disk['total_gib']:.2f} GiB total",
            detail="Drive hosting the PROJECT-JARVIS workspace",
        )
    )

    checks.append(
        DiagnosticCheck(
            name="Ollama installation",
            status=DiagnosticStatus.OK if info["ollama_installed"] else DiagnosticStatus.ERROR,
            value="Installed" if info["ollama_installed"] else "Not found",
            detail=str(info["ollama_path"] or "Install from https://ollama.com/"),
        )
    )

    client = ai_provider if ai_provider is not None else OllamaClient(config.ollama)
    ollama_online = False
    try:
        version = client.get_version()
        ollama_online = True
        checks.append(
            DiagnosticCheck(
                name="Ollama server",
                status=DiagnosticStatus.OK,
                value=f"Reachable (v{version})",
                detail=f"Endpoint: {config.ollama.base_url} (loopback only)",
            )
        )
    except OllamaError as exc:
        checks.append(
            DiagnosticCheck(
                name="Ollama server",
                status=DiagnosticStatus.UNAVAILABLE,
                value="Offline / unreachable",
                detail=str(exc),
            )
        )

    if ollama_online:
        try:
            models = client.list_models()
            model_names = [m.name for m in models]
            exists = any(
                m.name.lower() == config.ollama.model.lower()
                for m in models
            )
            checks.append(
                DiagnosticCheck(
                    name="Selected model",
                    status=DiagnosticStatus.OK if exists else DiagnosticStatus.ERROR,
                    value=config.ollama.model,
                    detail=(
                        f"Installed locally (total installed: {len(model_names)})"
                        if exists
                        else f"Missing locally. Installed: {', '.join(model_names) or 'none'}"
                    ),
                )
            )
            running = client.list_running_models()
            loaded = any(r.name.lower() == config.ollama.model.lower() for r in running)
            checks.append(
                DiagnosticCheck(
                    name="Model load state",
                    status=DiagnosticStatus.OK,
                    value="Loaded in memory" if loaded else "Not currently loaded",
                    detail=(
                        "Warm requests available without cold load"
                        if loaded
                        else "On-demand only (preload_model = false)"
                    ),
                )
            )
        except OllamaError as exc:
            checks.append(
                DiagnosticCheck(
                    name="Selected model",
                    status=DiagnosticStatus.WARNING,
                    value=config.ollama.model,
                    detail=f"Could not query installed models: {exc}",
                )
            )
    else:
        checks.append(
            DiagnosticCheck(
                name="Selected model",
                status=DiagnosticStatus.UNAVAILABLE,
                value=config.ollama.model,
                detail="Cannot verify while Ollama server is offline (no auto-download performed).",
            )
        )

    checks.append(
        DiagnosticCheck(
            name="Inference settings",
            status=DiagnosticStatus.OK,
            value=(
                f"ctx={config.ollama.context_length}, temp={config.ollama.temperature}, "
                f"max_tokens={config.ollama.max_tokens}, thinking={config.ollama.thinking}, "
                f"stream={config.ollama.stream}"
            ),
            detail=f"keep_alive={config.ollama.keep_alive}, local-only=True",
        )
    )

    checks.append(
        DiagnosticCheck(
            name="Desktop automation",
            status=DiagnosticStatus.DISABLED,
            value="Disabled (simulation only)" if config.automation.dry_run else "Error",
            detail=(
                f"enabled={config.automation.enabled}, "
                f"allow_shell={config.automation.allow_shell}"
            ),
        )
    )

    from jarvis.speech.microphone import is_sounddevice_available
    from jarvis.speech.whisper_engine import WhisperCppEngine

    sd_ok = is_sounddevice_available()
    whisper_status = WhisperCppEngine(config.speech, config.project_root).get_status()
    english_ok = WhisperCppEngine(config.speech, config.project_root)._model_for("en")[1]
    voice_state_label = (
        "Ready (local STT installed; text mode default)"
        if whisper_status.ready and sd_ok
        else "Disabled / setup pending (text mode fully usable)"
    )
    voice_diag_status = (
        DiagnosticStatus.OK
        if whisper_status.ready and sd_ok
        else DiagnosticStatus.DISABLED
    )
    checks.append(
        DiagnosticCheck(
            name="Voice I/O (Phase 2 STT / Phase 4 TTS)",
            status=voice_diag_status,
            value=voice_state_label,
            detail=(
                f"sounddevice={'yes' if sd_ok else 'no'}, "
                f"whisper-cli={'yes' if whisper_status.executable_found else 'no'}, "
                f"model={'yes' if whisper_status.model_found else 'no'}, "
                f"lang={config.speech.language}, english_model="
                f"{'yes' if english_ok else 'no'}"
            ),
        )
    )

    from jarvis.speech.tts.piper import PiperTTSBackend

    tts_model_p = config.project_root / config.tts.model_path
    tts_cfg_p = config.project_root / config.tts.config_path
    tts_status = PiperTTSBackend(model_path=tts_model_p, config_path=tts_cfg_p).get_status()
    checks.append(
        DiagnosticCheck(
            name="Voice output (Phase 4 Piper TTS)",
            status=DiagnosticStatus.OK if tts_status.ready else DiagnosticStatus.DISABLED,
            value=(
                f"Ready ({tts_status.profile_id}, {tts_status.sample_rate_hz} Hz)"
                if tts_status.ready
                else f"Pending setup ({tts_status.profile_id}; text-only fallback)"
            ),
            detail=(
                f"piper={'yes' if tts_status.runtime_installed else 'no'}, "
                f"onnx={'yes' if tts_status.model_present else 'no'}, "
                f"json={'yes' if tts_status.config_present else 'no'}, "
                f"hash_verified={'yes' if tts_status.hash_verified else 'no'}, "
                f"enabled={config.tts.enabled}, heard=not_verified_by_doctor"
            ),
        )
    )

    checks.extend(_hands_free_checks(config))
    checks.append(
        DiagnosticCheck(
            name="Privacy / cloud mode",
            status=DiagnosticStatus.OK,
            value="Local-only (no cloud inference, no telemetry)",
            detail=(
                f"store_audio={config.privacy.store_audio}, "
                f"store_conversations={config.privacy.store_conversations}"
            ),
        )
    )

    return checks


def _hands_free_checks(config: JarvisConfig) -> list[DiagnosticCheck]:
    """Phase 7 readiness from files and settings only: no microphone, sound or window."""
    from jarvis.runtime.lifecycle import StartWithWindows, already_listening
    from jarvis.speech.vad import SileroVoiceActivity
    from jarvis.speech.wake import OpenWakeWordProvider

    model_dir = config.project_root / config.wake_word.model_dir
    wake = OpenWakeWordProvider(model_dir).status()
    silero = SileroVoiceActivity(model_dir / "silero_vad.onnx").available()
    try:
        running = already_listening()
        startup = StartWithWindows(config.project_root)
        autostart = startup.is_ours()
        when = ", right after sign-in" if startup.at_once() else ", after other programs"
    except Exception:
        running = autostart = False
    cut_in = config.interruption.voice_interrupt_enabled
    return [
        DiagnosticCheck(
            name="Wake phrase (Phase 7)",
            status=DiagnosticStatus.OK if wake.ready else DiagnosticStatus.DISABLED,
            value=(
                f'"{wake.keyword}" ready' if wake.ready
                else "Not available (typed and push-to-talk still work)"
            ),
            detail=(
                f"{wake.detail}; on at start={config.wake_word.enabled}, "
                f"threshold={config.wake_word.threshold}, loaded here=no"
            ),
        ),
        DiagnosticCheck(
            name="Speech start/end detection",
            status=DiagnosticStatus.OK if silero else DiagnosticStatus.WARNING,
            value="Silero VAD" if silero and config.listening.vad == "silero" else "Loudness only",
            detail=(
                f"pause to finish={config.listening.end_silence_ms} ms, "
                f"longest request={config.listening.max_command_seconds:.0f} s"
            ),
        ),
        DiagnosticCheck(
            name="Background mode",
            status=DiagnosticStatus.OK,
            value="Listening in another JARVIS now" if running else "Not running",
            detail=(
                f"starts with Windows={f'yes{when}' if autostart else 'no'}, "
                f"cut in by voice while speaking={'on (experimental)' if cut_in else 'off'}, "
                f"stop key={'Ctrl+Alt+J' if config.interruption.stop_hotkey_enabled else 'off'}"
            ),
        ),
    ]


def report_to_dict(checks: list[DiagnosticCheck]) -> dict[str, Any]:
    """Convert diagnostic checks into a JSON-serializable summary dictionary."""
    has_error = any(c.status == DiagnosticStatus.ERROR for c in checks)
    return {
        "healthy": not has_error,
        "checks": [c.to_dict() for c in checks],
    }


def format_report_text(checks: list[DiagnosticCheck]) -> str:
    """Format diagnostic checks for clean terminal display."""
    lines = ["JARVIS System Diagnostics", "=" * 25]
    for check in checks:
        tag = f"[{check.status.value}]"
        lines.append(f"{tag:<13} {check.name}: {check.value}")
        if check.detail:
            lines.append(f"{'':<13}   {check.detail}")
    return "\n".join(lines)
