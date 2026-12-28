"""Phase 2.5 independent RAM & process benchmark (no mic recording, no guard bypass).

Measures:
- Idle CLI process baseline (no recording, no preload)
- Repeated whisper-cli.exe synthetic WAV runs (peak child RSS, cleanup, zero stale workers)
- Speech profile comparison (auto vs en vs en+neutral prompt vs en+greedy) on identical SAPI WAVs
- Sequential whisper.cpp -> Qwen3.5:4b ONLY if available RAM >= 4.00 GiB (never forces cold load)
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psutil

from jarvis.ai.ollama_client import OllamaClient
from jarvis.ai.prompts import DEFAULT_SYSTEM_PROMPT, build_chat_messages
from jarvis.core.config import load_config
from jarvis.diagnostics.resources import (
    BYTES_PER_GIB,
    BYTES_PER_MIB,
    evaluate_llm_policy,
    get_memory_snapshot,
)
from jarvis.speech.audio_processor import read_wav_as_mono_16k_pcm, safe_remove_files
from jarvis.speech.whisper_engine import WhisperCppEngine

_NEUTRAL_PROMPT = "browser, tab, application, Chrome, Calculator, Notepad, instructions, step"
_SYNTH_PHRASES = (
    ("S01", "Next tab please."),
    ("S02", "Next step please."),
    ("S03", "How do I switch tabs?"),
    ("S04", "Open Chrome."),
)


def _generate_sapi_wavs(out_dir: Path) -> list[tuple[str, str, Path]]:
    """Generate identical synthetic offline test WAVs via built-in Windows SAPI (no mic)."""
    items: list[tuple[str, str, Path]] = []
    ps_lines = [
        "Add-Type -AssemblyName System.Speech",
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer",
    ]
    for code, text in _SYNTH_PHRASES:
        wav = out_dir / f"{code}.wav"
        safe_txt = text.replace("'", "''")
        ps_lines.append(f"$s.SetOutputToWaveFile('{wav}')")
        ps_lines.append(f"$s.Speak('{safe_txt}')")
        items.append((code, text, wav))
    ps_lines.append("$s.Dispose()")
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", "; ".join(ps_lines)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return items


def _measure_whisper_call(
    engine: WhisperCppEngine, pcm: bytes, rate: int, language: str
) -> dict[str, Any]:
    stop = threading.Event()
    peak_sys_drop_bytes = 0
    before = psutil.virtual_memory().available
    min_avail = before
    peak_child_rss = 0
    samples = 0

    def _sample() -> None:
        nonlocal min_avail, peak_child_rss, samples, peak_sys_drop_bytes
        while not stop.is_set():
            avail = psutil.virtual_memory().available
            if avail < min_avail:
                min_avail = avail
            drop = before - avail
            if drop > peak_sys_drop_bytes:
                peak_sys_drop_bytes = drop
            for proc in psutil.process_iter(["name", "memory_info"]):
                try:
                    if proc.info["name"] and "whisper-cli" in proc.info["name"].lower():
                        rss = proc.info["memory_info"].rss
                        if rss > peak_child_rss:
                            peak_child_rss = rss
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            samples += 1
            stop.wait(0.1)

    t = threading.Thread(target=_sample, daemon=True)
    t.start()
    res = engine.transcribe_pcm(pcm, sample_rate_hz=rate, language=language)
    stop.set()
    t.join(timeout=1.0)
    after = psutil.virtual_memory().available

    # Verify zero stale whisper-cli processes left behind.
    stale = sum(
        1
        for p in psutil.process_iter(["name"])
        if p.info["name"] and "whisper-cli" in p.info["name"].lower()
    )
    return {
        "transcript": res.text,
        "processing_s": res.processing_s,
        "error": res.error,
        "samples": samples,
        "before_gib": round(before / BYTES_PER_GIB, 3),
        "min_gib": round(min_avail / BYTES_PER_GIB, 3),
        "after_gib": round(after / BYTES_PER_GIB, 3),
        "peak_child_rss_mib": round(peak_child_rss / BYTES_PER_MIB, 1),
        "stale_whisper_procs": stale,
    }


def main() -> int:
    config = load_config()
    self_proc = psutil.Process()
    idle_rss_mib = round(self_proc.memory_info().rss / BYTES_PER_MIB, 1)
    report: dict[str, Any] = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "note": "Synthetic SAPI WAVs only — NOT real user voice accuracy!",
        "idle_python_rss_mib": idle_rss_mib,
        "profiles": {},
        "repeated_runs": [],
        "sequential_whisper_then_qwen": {},
    }

    with tempfile.TemporaryDirectory(prefix="jarvis_p25_") as tmp_str:
        tmp = Path(tmp_str)
        wavs = _generate_sapi_wavs(tmp)
        pcms = [(code, text, *read_wav_as_mono_16k_pcm(path)) for code, text, path in wavs]

        # Track C synthetic flag verification profiles (A: auto, B: en, C: en+prompt, D: en+greedy)
        profiles = [
            (
                "A_auto_default",
                "auto",
                replace(config.speech, initial_prompt="", beam_size=5, best_of=5),
            ),
            (
                "B_en_default",
                "en",
                replace(config.speech, initial_prompt="", beam_size=5, best_of=5),
            ),
            (
                "C_en_prompt",
                "en",
                replace(config.speech, initial_prompt=_NEUTRAL_PROMPT, beam_size=5, best_of=5),
            ),
            (
                "D_en_greedy",
                "en",
                replace(config.speech, initial_prompt="", beam_size=1, best_of=1),
            ),
        ]

        # Silence negative control WAV check (1.0 s zeros).
        silence_pcm = b"\x00\x00" * 16000

        for pname, lang, scfg in profiles:
            eng = WhisperCppEngine(scfg, config.project_root)
            if not eng.get_status().ready:
                print(f"[SKIP] {pname}: whisper.cpp not ready")
                continue
            rows = []
            for code, expected, pcm, _, rate in pcms:
                m = _measure_whisper_call(eng, pcm, rate, lang)
                rows.append({"code": code, "expected": expected, **m})
            sil = _measure_whisper_call(eng, silence_pcm, 16000, lang)
            report["profiles"][pname] = {"phrases": rows, "silence_check": sil}
            peak_rss = max(r["peak_child_rss_mib"] for r in rows)
            print(f"[{pname}] peak_rss={peak_rss:.1f} MiB | silence={sil['transcript']!r}")

        # Repeated runs memory-growth check (3x same clip).
        base_eng = WhisperCppEngine(config.speech, config.project_root)
        if base_eng.get_status().ready:
            _, _, pcm0, _, rate0 = pcms[0]
            for i in range(3):
                m = _measure_whisper_call(base_eng, pcm0, rate0, "en")
                report["repeated_runs"].append({"run": i + 1, **m})

            # Sequential whisper -> Qwen3.5:4b (strictly respects 4.00 GiB guard!).
            snap = get_memory_snapshot(config.performance)
            client = OllamaClient(config.ollama)
            if client.is_available():
                running = client.list_running_models()
                match = next(
                    (r for r in running if r.name.lower() == config.ollama.model.lower()), None
                )
                loaded = match is not None
                ctx_ok = (
                    (match.context_length == config.ollama.context_length)
                    if (match and match.context_length)
                    else True
                )
                dec = evaluate_llm_policy(
                    snap,
                    model_already_loaded=loaded,
                    context_compatible=ctx_ok,
                    performance_config=config.performance,
                )
                if dec.allowed:
                    msgs = build_chat_messages(
                        "What is the capital of Japan? One short sentence.",
                        system_prompt=DEFAULT_SYSTEM_PROMPT,
                        max_history_messages=0,
                    )
                    t0 = time.perf_counter()
                    resp = client.stream_chat(msgs, max_tokens=32, temperature=0.0, thinking=False)
                    after_q = get_memory_snapshot(config.performance)
                    report["sequential_whisper_then_qwen"] = {
                        "status": "completed",
                        "ram_after_whisper_gib": round(snap.available_gib, 3),
                        "was_cold": not loaded or not ctx_ok,
                        "qwen_load_s": round(resp.timing.load_duration_s, 3),
                        "qwen_wall_s": round(time.perf_counter() - t0, 3),
                        "qwen_tps": round(resp.timing.tokens_per_second, 2),
                        "ram_after_qwen_gib": round(after_q.available_gib, 3),
                    }
                else:
                    report["sequential_whisper_then_qwen"] = {
                        "status": "skipped_policy_guard",
                        "reason": dec.reason,
                    }
            else:
                report["sequential_whisper_then_qwen"] = {"status": "skipped_ollama_offline"}

        safe_remove_files([p for _, _, p in wavs])

    out = config.benchmarks_dir / (
        f"phase25_ram_study_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
