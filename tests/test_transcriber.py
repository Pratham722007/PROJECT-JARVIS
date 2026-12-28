"""Offline tests for WhisperCppEngine, model checks, paths, errors, and temp cleanup."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jarvis.core.config import SpeechConfig
from jarvis.speech.whisper_engine import WhisperCppEngine, validate_model_file


def _write_fake_model(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Valid 'lmgg' magic + > 1 MiB padding so sanity check passes.
    path.write_bytes(b"lmgg" + b"\x00" * (1024 * 1024 + 16))


def test_missing_engine_and_invalid_model_reported_cleanly(tmp_path: Path) -> None:
    engine = WhisperCppEngine(
        SpeechConfig(model_path="models/whisper/ggml-base.bin"),
        project_root=tmp_path,
    )
    status = engine.get_status()
    assert status.ready is False
    assert status.executable_found is False
    assert status.model_found is False

    bad_model = tmp_path / "models" / "bad.bin"
    bad_model.parent.mkdir(parents=True, exist_ok=True)
    bad_model.write_bytes(b"not a model")
    ok, _, detail = validate_model_file(bad_model)
    assert ok is False
    assert "truncated" in detail.lower() or "unrecognized" in detail.lower()


def test_whisper_handles_spaces_non_ascii_unicode_and_temp_cleanup(tmp_path: Path) -> None:
    base = tmp_path / "folder with spaces हिंदी"
    exe = base / "tools" / "whisper" / "whisper-cli.exe"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"MZ")
    model = base / "models" / "whisper" / "ggml-base.bin"
    _write_fake_model(model)

    seen_args: list[list[str]] = []
    out_json_paths: list[Path] = []
    temp_wavs: list[Path] = []

    class _FakeProc:
        def __init__(self, args: list[str], **kwargs: Any) -> None:
            assert kwargs.get("shell") is False
            seen_args.append(args)
            of_idx = args.index("-of") + 1
            f_idx = args.index("-f") + 1
            temp_wavs.append(Path(args[f_idx]))
            json_path = Path(f"{args[of_idx]}.json")
            out_json_paths.append(json_path)
            json_path.write_text(
                json.dumps({"transcription": [{"text": "भारत की राजधानी क्या है?"}]}),
                encoding="utf-8",
            )
            self.returncode = 0

        def poll(self) -> int:
            return 0

        def communicate(self, timeout: int = 2) -> tuple[bytes, bytes]:
            _ = timeout
            return b"", b""

    engine = WhisperCppEngine(
        SpeechConfig(
            model_path="models/whisper/ggml-base.bin",
            engine_path="tools/whisper/whisper-cli.exe",
        ),
        project_root=base,
        popen_factory=_FakeProc,
    )
    res = engine.transcribe_pcm(b"\x00\x01" * 8000, sample_rate_hz=16000, language="hi")
    assert res.error is None
    assert res.text == "भारत की राजधानी क्या है?"
    assert seen_args[0][seen_args[0].index("-l") + 1] == "hi"
    # Verify private temp WAV and JSON sidecar were deleted.
    assert temp_wavs and not temp_wavs[0].exists()
    assert out_json_paths and not out_json_paths[0].exists()


def test_whisper_blank_audio_and_exit_failure(tmp_path: Path) -> None:
    exe = tmp_path / "tools" / "whisper" / "whisper-cli.exe"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"MZ")
    model = tmp_path / "models" / "whisper" / "ggml-base.bin"
    _write_fake_model(model)

    class _BlankProc:
        def __init__(self, args: list[str], **_: Any) -> None:
            json_path = Path(f"{args[args.index('-of') + 1]}.json")
            json_path.write_text(json.dumps({"transcription": [{"text": "[BLANK_AUDIO]"}]}))
            self.returncode = 0

        def poll(self) -> int:
            return 0

        def communicate(self, timeout: int = 2) -> tuple[bytes, bytes]:
            _ = timeout
            return b"", b""

    blank_engine = WhisperCppEngine(SpeechConfig(), tmp_path, popen_factory=_BlankProc)
    res_blank = blank_engine.transcribe_pcm(b"\x00\x01" * 4000)
    assert res_blank.is_blank is True
    assert res_blank.text == ""

    class _FailProc:
        def __init__(self, *_: Any, **__: Any) -> None:
            self.returncode = 2

        def poll(self) -> int:
            return 2

        def communicate(self, timeout: int = 2) -> tuple[bytes, bytes]:
            _ = timeout
            return b"", b"boom"

    fail_engine = WhisperCppEngine(SpeechConfig(), tmp_path, popen_factory=_FailProc)
    res_fail = fail_engine.transcribe_pcm(b"\x00\x01" * 4000)
    assert res_fail.error is not None and "exit code 2" in res_fail.error
