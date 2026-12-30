"""Local whisper.cpp CLI adapter (CPU-only, shell disabled, private temp cleanup)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from jarvis.core.config import SpeechConfig
from jarvis.core.logging_config import get_logger
from jarvis.speech.audio_processor import (
    TARGET_SAMPLE_RATE_HZ,
    safe_remove_files,
    write_private_temp_wav,
)
from jarvis.speech.transcriber import (
    VALID_LANGUAGES,
    EngineStatus,
    Transcriber,
    TranscriptionResult,
)

logger = get_logger("speech.whisper")

# Minimum plausible ggml model file size (1 MiB) to catch empty/truncated downloads.
_MIN_MODEL_BYTES = 1024 * 1024
_SOUND_TAGS_RE = re.compile(r"(?:\s*(?:\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|♪)[\s.]*)+")
# Whisper normally processes 30 s (1500 steps) however short the clip is. 768 steps cover 15.4 s.
_SHORT_AUDIO_S = 13.0
_SHORT_AUDIO_CONTEXT = 768
_PROMPT_CONTEXT = 128  # Room for the example words; 0 would silently discard them.
_ENGINE_BINARY_NAMES = ("whisper-cli.exe", "whisper-cli")


def find_whisper_executable(
    project_root: Path,
    configured_path: str = "",
) -> Path | None:
    """Locate whisper.cpp CLI safely (never resolves Windows system 'main.cpl')."""
    if configured_path:
        explicit = Path(configured_path)
        if not explicit.is_absolute():
            explicit = project_root / explicit
        if explicit.is_file():
            return explicit
        return None

    local_candidates = [
        project_root / "tools" / "whisper" / "whisper-cli.exe",
        project_root / "tools" / "whisper" / "Release" / "whisper-cli.exe",
        project_root / "tools" / "whisper" / "whisper-cli",
    ]
    for candidate in local_candidates:
        if candidate.is_file():
            return candidate

    for name in _ENGINE_BINARY_NAMES:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def resolve_model_path(project_root: Path, configured_path: str) -> Path:
    path = Path(configured_path)
    if path.is_absolute():
        return path
    return project_root / path


def validate_model_file(model_path: Path) -> tuple[bool, int, str]:
    """Basic existence and corruption sanity check for a GGML Whisper model file."""
    if not model_path.is_file():
        return False, 0, f"Whisper model file not found at: {model_path}"
    try:
        size = model_path.stat().st_size
    except OSError as exc:
        return False, 0, f"Unable to inspect Whisper model file: {exc}"
    if size < _MIN_MODEL_BYTES:
        return (
            False,
            size,
            f"Whisper model file appears truncated or invalid ({size} bytes): {model_path}",
        )
    try:
        with model_path.open("rb") as fh:
            magic = fh.read(4)
        # Standard ggml binary magic is 'lmgg' (little-endian 0x67676d6c) or 'ggml'.
        if magic not in (b"lmgg", b"ggml", b"GGUF"):
            return (
                False,
                size,
                f"Whisper model file header is unrecognized ({magic!r}): {model_path}",
            )
    except OSError as exc:
        return False, size, f"Unable to read Whisper model file header: {exc}"
    return True, size, "Model file present and header valid."


def _parse_whisper_json_output(json_path: Path) -> tuple[str | None, str | None]:
    """Parse transcript text from whisper.cpp `-oj` JSON output."""
    if not json_path.is_file():
        return None, "whisper.cpp did not produce expected JSON output."
    try:
        payload = json.loads(json_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"Failed to parse whisper.cpp JSON output: {exc}"

    if not isinstance(payload, dict):
        return None, "whisper.cpp returned unexpected JSON structure."

    segments = payload.get("transcription")
    if isinstance(segments, list):
        parts: list[str] = []
        for seg in segments:
            if isinstance(seg, dict) and isinstance(seg.get("text"), str):
                text = seg["text"].strip()
                if text:
                    parts.append(text)
        return " ".join(parts).strip(), None

    if isinstance(payload.get("text"), str):
        return payload["text"].strip(), None

    return None, "whisper.cpp JSON output is missing 'transcription' segments."


def _clean_whisper_text(raw: str) -> str:
    cleaned = " ".join(raw.strip().split())
    # Whisper describes sounds that are not speech in brackets, e.g. [BLANK_AUDIO], (wind blowing).
    return "" if _SOUND_TAGS_RE.fullmatch(cleaned) else cleaned


class WhisperCppEngine(Transcriber):
    """Subprocess wrapper around a verified local whisper.cpp CPU binary.

    Guarantees:
    - Fixed validated argument list, `shell=False`.
    - Unique private temporary WAV/JSON paths with closed handles before launch.
    - Deletes owned temp files in `finally`.
    - Terminates only the child process owned by this call on cancel/timeout.
    - Never logs transcript text.
    """

    def __init__(
        self,
        speech_config: SpeechConfig,
        project_root: Path,
        *,
        popen_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.speech_config = speech_config
        self.project_root = project_root
        self._popen_factory = popen_factory or subprocess.Popen
        self._proc_lock = threading.Lock()
        self._active_proc: Any = None
        self._cancelled = threading.Event()

    def get_status(self) -> EngineStatus:
        exe = find_whisper_executable(self.project_root, self.speech_config.engine_path)
        model_path = resolve_model_path(self.project_root, self.speech_config.model_path)
        model_ok, model_size, model_detail = validate_model_file(model_path)

        if exe is None and not model_ok:
            detail = (
                "whisper.cpp executable and model file are not installed yet. "
                "See docs/speech_recognition.md for approved setup."
            )
        elif exe is None:
            detail = (
                "whisper.cpp executable not found (checked tools/whisper/ and PATH). "
                "Model file is present."
            )
        elif not model_ok:
            detail = model_detail
        else:
            detail = "whisper.cpp executable and local model file are ready."

        return EngineStatus(
            engine_name="whisper.cpp",
            executable_found=exe is not None,
            executable_path=str(exe) if exe is not None else None,
            model_found=model_ok,
            model_path=str(model_path),
            model_size_bytes=model_size,
            ready=(exe is not None and model_ok),
            detail=detail,
        )

    def _model_for(self, language: str) -> tuple[Path, bool]:
        """Return (model, is the English-only one). Falls back to the main model."""
        main = resolve_model_path(self.project_root, self.speech_config.model_path)
        if language != "en" or not self.speech_config.english_model_path:
            return main, False
        english = resolve_model_path(self.project_root, self.speech_config.english_model_path)
        return (english, True) if validate_model_file(english)[0] else (main, False)

    def _build_args(
        self,
        exe_path: Path,
        model_path: Path,
        wav_path: Path,
        output_prefix: Path,
        language: str,
        duration_s: float = 0.0,
    ) -> list[str]:
        cfg = self.speech_config
        prompt = (cfg.english_prompt if language == "en" else "") or cfg.initial_prompt
        prompt = prompt.strip()
        args = [
            str(exe_path),
            "-m",
            str(model_path),
            "-f",
            str(wav_path),
            "-l",
            language,
            "-t",
            str(self.speech_config.threads),
            "-mc",
            str(_PROMPT_CONTEXT if prompt else self.speech_config.max_context),
            "-bs",
            str(self.speech_config.beam_size),
            "-bo",
            str(self.speech_config.best_of),
            "-tp",
            f"{self.speech_config.temperature:.2f}",
            "-nt",
            "-np",
            "-oj",
            "-of",
            str(output_prefix),
        ]
        if prompt:
            args.extend(["--prompt", prompt])
        if cfg.fast_short_audio and 0.0 < duration_s <= _SHORT_AUDIO_S:
            args.extend(["-ac", str(_SHORT_AUDIO_CONTEXT)])
        return args

    def _run_whisper(
        self,
        wav_path: Path,
        *,
        language: str,
        duration_s: float,
        cancel_event: threading.Event | None,
    ) -> TranscriptionResult:
        selected_lang = language.strip().lower()
        if selected_lang not in VALID_LANGUAGES:
            return TranscriptionResult(
                text="",
                language=selected_lang,
                duration_s=duration_s,
                error=f"Unsupported language code: {selected_lang!r} (use auto, en, or hi).",
            )

        status = self.get_status()
        if not status.ready or not status.executable_path or not status.model_path:
            return TranscriptionResult(
                text="",
                language=selected_lang,
                duration_s=duration_s,
                error=status.detail,
            )

        exe_path = Path(status.executable_path)
        model_path, _ = self._model_for(selected_lang)
        out_dir = Path(tempfile.mkdtemp(prefix="jarvis_wout_"))
        output_prefix = out_dir / "transcript"
        json_path = Path(f"{output_prefix}.json")
        txt_path = Path(f"{output_prefix}.txt")
        self._cancelled.clear()
        start = time.perf_counter()
        proc: Any = None

        try:
            args = self._build_args(
                exe_path, model_path, wav_path, output_prefix, selected_lang, duration_s
            )
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = self._popen_factory(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                creationflags=creationflags,
            )
            with self._proc_lock:
                self._active_proc = proc

            timeout_s = float(self.speech_config.transcription_timeout_seconds)
            deadline = time.monotonic() + timeout_s
            while proc.poll() is None:
                if self._cancelled.is_set() or (cancel_event and cancel_event.is_set()):
                    self._terminate_process(proc)
                    return TranscriptionResult(
                        text="",
                        language=selected_lang,
                        duration_s=duration_s,
                        processing_s=round(time.perf_counter() - start, 3),
                        error="cancelled",
                    )
                if time.monotonic() >= deadline:
                    self._terminate_process(proc)
                    return TranscriptionResult(
                        text="",
                        language=selected_lang,
                        duration_s=duration_s,
                        processing_s=round(time.perf_counter() - start, 3),
                        error=f"Transcription timed out after {timeout_s:.0f}s.",
                    )
                time.sleep(0.05)

            stdout_raw, stderr_raw = proc.communicate(timeout=2)
            processing_s = round(time.perf_counter() - start, 3)

            if proc.returncode != 0:
                err_tail = (stderr_raw or b"").decode("utf-8", errors="replace").strip()[-300:]
                logger.info("whisper.cpp exited with code %s.", proc.returncode)
                return TranscriptionResult(
                    text="",
                    language=selected_lang,
                    duration_s=duration_s,
                    processing_s=processing_s,
                    error=(
                        f"whisper.cpp failed (exit code {proc.returncode})."
                        + (f" Detail: {err_tail}" if err_tail else "")
                    ),
                )

            text, parse_err = _parse_whisper_json_output(json_path)
            if parse_err is not None:
                # Fallback to stdout only if JSON wasn't produced cleanly.
                fallback_out = (stdout_raw or b"").decode("utf-8", errors="replace").strip()
                if fallback_out:
                    text = fallback_out
                else:
                    return TranscriptionResult(
                        text="",
                        language=selected_lang,
                        duration_s=duration_s,
                        processing_s=processing_s,
                        error=parse_err,
                    )

            cleaned = _clean_whisper_text(text or "")
            return TranscriptionResult(
                text=cleaned,
                language=selected_lang,
                duration_s=round(duration_s, 3),
                processing_s=processing_s,
                is_blank=(cleaned == ""),
                error=None,
            )
        except OSError as exc:
            return TranscriptionResult(
                text="",
                language=selected_lang,
                duration_s=duration_s,
                processing_s=round(time.perf_counter() - start, 3),
                error=f"Unable to run whisper.cpp executable: {exc}",
            )
        finally:
            with self._proc_lock:
                if self._active_proc is proc:
                    self._active_proc = None
            safe_remove_files([json_path, txt_path])
            try:
                out_dir.rmdir()
            except OSError:
                pass

    def transcribe_pcm(
        self,
        pcm_int16_bytes: bytes,
        *,
        sample_rate_hz: int = TARGET_SAMPLE_RATE_HZ,
        language: str = "auto",
        cancel_event: threading.Event | None = None,
    ) -> TranscriptionResult:
        if not pcm_int16_bytes:
            return TranscriptionResult(text="", language=language, is_blank=True)

        duration_s = (len(pcm_int16_bytes) / 2) / max(1, sample_rate_hz)
        wav_path: Path | None = None
        try:
            wav_path = write_private_temp_wav(pcm_int16_bytes, sample_rate_hz=sample_rate_hz)
            return self._run_whisper(
                wav_path,
                language=language,
                duration_s=duration_s,
                cancel_event=cancel_event,
            )
        finally:
            if wav_path is not None:
                safe_remove_files([wav_path])

    def transcribe_wav(
        self,
        wav_path: str,
        *,
        language: str = "auto",
        cancel_event: threading.Event | None = None,
    ) -> TranscriptionResult:
        path = Path(wav_path)
        if not path.is_file():
            return TranscriptionResult(
                text="",
                language=language,
                error=f"WAV file not found: {path}",
            )
        return self._run_whisper(
            path,
            language=language,
            duration_s=0.0,
            cancel_event=cancel_event,
        )

    @staticmethod
    def _terminate_process(proc: Any) -> None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:
            pass

    def cancel(self) -> None:
        self._cancelled.set()
        with self._proc_lock:
            proc = self._active_proc
        if proc is not None:
            self._terminate_process(proc)
