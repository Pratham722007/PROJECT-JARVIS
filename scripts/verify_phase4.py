"""Consolidated Phase 4 verification entry point (offline-safe by default).

Default `--mode offline` runs NO microphone capture, NO speaker playback,
NO downloads, and NO heavy model inference.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from jarvis.core.config import load_config
from jarvis.speech.tts.base import JARVIS_GB_HIGH_PROFILE
from jarvis.speech.tts.piper import PiperTTSBackend

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable

LISTENING_SET = (
    "The local voice system is ready. You can interrupt me at any time.",
    "Seventeen multiplied by twenty-three is three hundred and ninety-one.",
    "Simulation only. I would switch to the next browser tab.",
    "The report is ready. Would you like the shorter version?",
)


def _run(cmd: list[str]) -> int:
    print(f"\n>>> {' '.join(cmd)}")
    return subprocess.call(cmd, cwd=ROOT)


def _voice_check() -> int:
    cfg = load_config()
    backend = PiperTTSBackend(
        model_path=cfg.project_root / cfg.tts.model_path,
        config_path=cfg.project_root / cfg.tts.config_path,
    )
    st = backend.get_status()
    print(json.dumps(
        {
            "profile_id": JARVIS_GB_HIGH_PROFILE.profile_id,
            "publisher": JARVIS_GB_HIGH_PROFILE.publisher,
            "revision": JARVIS_GB_HIGH_PROFILE.revision,
            "published_onnx_sha256": JARVIS_GB_HIGH_PROFILE.published_onnx_sha256,
            "model_license": JARVIS_GB_HIGH_PROFILE.model_license,
            "runtime_license": JARVIS_GB_HIGH_PROFILE.runtime_license,
            "runtime_installed": st.runtime_installed,
            "model_present": st.model_present,
            "config_present": st.config_present,
            "hash_verified": st.hash_verified,
            "sample_rate_hz": st.sample_rate_hz,
            "espeak_voice": st.espeak_voice,
            "ready": st.ready,
            "detail": st.detail,
        },
        indent=2,
    ))
    return 0 if st.ready else 1


def _silent_synth_check() -> int:
    cfg = load_config()
    backend = PiperTTSBackend(
        model_path=cfg.project_root / cfg.tts.model_path,
        config_path=cfg.project_root / cfg.tts.config_path,
    )
    st = backend.get_status()
    if not st.ready:
        print(f"[BLOCKED] Target Piper voice not ready: {st.detail}")
        return 1

    import numpy as np

    metrics = []
    for idx, sentence in enumerate(LISTENING_SET, start=1):
        t0 = time.perf_counter()
        clip = backend.synthesize(sentence, speed=cfg.tts.speed)
        elapsed = round(time.perf_counter() - t0, 3)
        arr = np.frombuffer(clip.pcm16_bytes, dtype="<i2").astype(np.float32) / 32768.0
        peak = float(np.max(np.abs(arr))) if arr.size else 0.0
        rtf = round(clip.synthesis_s / clip.duration_s, 3) if clip.duration_s > 0 else None
        metrics.append({
            "id": f"T{idx}",
            "sample_rate_hz": clip.sample_rate_hz,
            "bytes": len(clip.pcm16_bytes),
            "duration_s": clip.duration_s,
            "synthesis_s": elapsed,
            "rtf": rtf,
            "peak": round(peak, 4),
            "finite": bool(np.all(np.isfinite(arr))),
        })
    out = cfg.benchmarks_dir / f"phase4_synth_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"metrics": metrics}, indent=2), encoding="utf-8")
    print(json.dumps({"metrics": metrics, "saved": str(out)}, indent=2))
    backend.release()
    return 0


def _playback_check() -> int:
    cfg = load_config()
    backend = PiperTTSBackend(
        model_path=cfg.project_root / cfg.tts.model_path,
        config_path=cfg.project_root / cfg.tts.config_path,
    )
    st = backend.get_status()
    if not st.ready:
        print(f"[BLOCKED] Target Piper voice not ready: {st.detail}")
        return 1
    ans = input(
        f"Play {len(LISTENING_SET)} short phrases in jarvis_gb_high "
        f"at {int(round(cfg.tts.gain * 100))}% app gain? [y/N]: "
    ).strip().lower()
    if ans not in {"y", "yes"}:
        print("Cancelled (nothing played).")
        return 0
    from jarvis.speech.tts.player import AudioPlayer

    player = AudioPlayer(output_device=cfg.tts.output_device)
    for sentence in LISTENING_SET:
        clip = backend.synthesize(sentence, speed=cfg.tts.speed)
        ok, _, err = player.play_clip(clip, gain=cfg.tts.gain)
        if not ok:
            print(f"[ERROR] {err}")
            backend.release()
            return 1
    backend.release()
    print("Playback complete. Please assess intelligibility, cadence, and preference.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Consolidated JARVIS Phase 4 verification runner.")
    parser.add_argument(
        "--mode",
        choices=(
            "offline",
            "voice-check",
            "synth",
            "playback",
            "controls",
            "asr",
            "conv",
            "memory",
            "end-to-end",
        ),
        default="offline",
    )
    args = parser.parse_args()
    m = args.mode
    if m == "offline":
        rc = _run([PY, "-m", "pytest", "-q"])
        rc |= _run([PY, "-m", "ruff", "check", "src", "tests", "scripts", "main.py"])
        rc |= _run([PY, "main.py", "--doctor"])
        return rc
    if m == "voice-check":
        return _voice_check()
    if m == "synth":
        return _silent_synth_check()
    if m == "playback":
        return _playback_check()
    if m == "controls":
        return _run(
            [PY, "scripts/eval_voice_live.py", "--live", "--controls-only", "--language", "en"]
        )
    if m == "asr":
        return _run([PY, "scripts/eval_voice_live.py", "--live", "--language", "en"])
    if m == "conv":
        return _run([PY, "scripts/eval_conversation_live.py", "--live"])
    if m == "memory":
        return _run([PY, "scripts/benchmark_memory_phase25.py"])
    if m == "end-to-end":
        print("Launch JARVIS interactively: .\\run_jarvis.bat")
        print("Inside JARVIS: /tts on -> /voice -> /listen -> speak 'Why does ice float?'")
        print("Try /tts stop mid-sentence, /forget, and /tts off -> /text.")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
