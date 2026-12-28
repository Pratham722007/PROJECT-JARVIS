"""Repeatable speech-pipeline benchmark (offline by default; WAV opt-in).

Never records from the microphone unless explicitly requested by the user.
Never saves raw transcripts or personal audio in benchmark JSON outputs.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.core.config import load_config
from jarvis.speech.audio_processor import (
    assess_audio_quality,
    float32_to_pcm16_bytes,
    read_wav_as_mono_16k_pcm,
    resample_audio_antialiased,
    to_mono_float32,
)
from jarvis.speech.whisper_engine import WhisperCppEngine


def run_offline_signal_checks() -> dict[str, Any]:
    import numpy as np

    results: dict[str, Any] = {}
    for src_rate in (44100, 48000):
        t0 = time.perf_counter()
        t = np.linspace(0.0, 1.0, src_rate, endpoint=False, dtype=np.float32)
        stereo = np.stack([0.4 * np.sin(2 * np.pi * 440.0 * t)] * 2, axis=1)
        mono = to_mono_float32(stereo)
        mono_16k = resample_audio_antialiased(mono, src_rate, 16000)
        pcm = float32_to_pcm16_bytes(mono_16k)
        quality = assess_audio_quality(mono_16k, 16000)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        results[f"resample_{src_rate}_to_16000"] = {
            "output_samples": int(mono_16k.size),
            "pcm_bytes": len(pcm),
            "duration_ms": quality.duration_ms,
            "rms_dbfs": quality.rms_dbfs,
            "valid": quality.valid,
            "elapsed_ms": round(elapsed_ms, 2),
        }
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark JARVIS Phase 2 speech pipeline.")
    parser.add_argument(
        "--wav",
        type=Path,
        metavar="PATH",
        help="Optional approved local WAV file to transcribe with whisper.cpp.",
    )
    parser.add_argument(
        "--language",
        default=None,
        choices=("auto", "en", "hi"),
        help="Override language code for --wav transcription.",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Print summary without saving JSON under benchmarks/.",
    )
    args = parser.parse_args()

    config = load_config()
    engine = WhisperCppEngine(config.speech, config.project_root)
    status = engine.get_status()

    report: dict[str, Any] = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "engine_status": {
            "executable_found": status.executable_found,
            "model_found": status.model_found,
            "model_size_bytes": status.model_size_bytes,
            "ready": status.ready,
            "detail": status.detail,
        },
        "offline_signal_checks": run_offline_signal_checks(),
        "wav_test": {"attempted": False, "status": "not_requested"},
    }

    if args.wav is not None:
        if not args.wav.is_file():
            report["wav_test"] = {"attempted": True, "status": "error", "reason": "WAV not found"}
        elif not status.ready:
            report["wav_test"] = {
                "attempted": True,
                "status": "blocked_engine_not_installed",
                "reason": status.detail,
            }
        else:
            pcm, mono, rate = read_wav_as_mono_16k_pcm(args.wav)
            quality = assess_audio_quality(
                mono, rate, min_duration_ms=config.speech.min_recording_ms
            )
            lang = args.language or config.speech.language
            res = engine.transcribe_pcm(pcm, sample_rate_hz=rate, language=lang)
            report["wav_test"] = {
                "attempted": True,
                "status": "completed" if not res.error else "error",
                "language": lang,
                "audio_duration_s": round(quality.duration_ms / 1000.0, 3),
                "processing_s": res.processing_s,
                "is_blank": res.is_blank,
                "char_count": len(res.text),
                "error": res.error,
            }
            if res.text:
                print(f'WAV transcript: "{res.text}" ({res.processing_s:.2f}s)')

    print("=== JARVIS Speech Benchmark Summary ===")
    print(f"Engine ready : {status.ready} ({status.detail})")
    for key, val in report["offline_signal_checks"].items():
        print(
            f"  - {key}: {val['output_samples']} samples, "
            f"rms={val['rms_dbfs']} dBFS, {val['elapsed_ms']} ms"
        )
    print(f"WAV test     : {report['wav_test']['status']}")

    if not args.no_save:
        out = config.benchmarks_dir / (
            f"speech_benchmark_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Saved report : {out}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
