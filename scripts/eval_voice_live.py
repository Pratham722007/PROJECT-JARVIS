"""Guided local live evaluation harness for Phase 2.5 (12 phrases x 3 takes + 4 negatives).

Strict guarantees:
- Never opens the microphone unless the user explicitly runs `--live` and confirms each take.
- Never feeds expected phrases, ground truth, or filenames to whisper.cpp.
- Neutral clip IDs only; deletes temporary audio immediately (no retained recordings).
- Saves aggregate metrics only (no raw transcripts or audio) when saving reports.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import sys
import threading
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from jarvis.commands.router import CommandRouter
from jarvis.core.config import load_config
from jarvis.core.types import CommandIntent
from jarvis.speech.audio_processor import assess_audio_quality
from jarvis.speech.microphone import check_capture_format, resolve_input_device
from jarvis.speech.recorder import AudioRecorder
from jarvis.speech.whisper_engine import WhisperCppEngine


@dataclass(frozen=True)
class EvalItem:
    code: str
    prompt: str
    expected_intent: CommandIntent
    expected_target: str | None = None
    actionable: bool = False
    negative: bool = False


FIXED_SET: tuple[EvalItem, ...] = (
    EvalItem("P01", "Next tab please", CommandIntent.NEXT_TAB, None, actionable=True),
    EvalItem("P02", "Previous tab", CommandIntent.PREVIOUS_TAB, None, actionable=True),
    EvalItem("P03", "Switch to the next tab", CommandIntent.NEXT_TAB, None, actionable=True),
    EvalItem("P04", "Open Chrome", CommandIntent.OPEN_APPLICATION, "chrome", actionable=True),
    EvalItem("P05", "Open Notepad", CommandIntent.OPEN_APPLICATION, "notepad", actionable=True),
    EvalItem(
        "P06", "Open Calculator", CommandIntent.OPEN_APPLICATION, "calculator", actionable=True
    ),
    EvalItem("P07", "Switch to Chrome", CommandIntent.FOCUS_APPLICATION, "chrome", actionable=True),
    EvalItem("P08", "Go back one tab", CommandIntent.PREVIOUS_TAB, None, actionable=True),
    EvalItem("P09", "What is AI?", CommandIntent.QUESTION, None, actionable=False),
    EvalItem("P10", "How do I switch tabs?", CommandIntent.QUESTION, None, actionable=False),
    EvalItem("P11", "Next step please", CommandIntent.CLARIFICATION, None, actionable=False),
    EvalItem("P12", "Switch to it", CommandIntent.CLARIFICATION, None, actionable=False),
)

NEGATIVE_CONTROLS: tuple[EvalItem, ...] = (
    EvalItem("N01", "[Remain silent]", CommandIntent.CLARIFICATION, None, negative=True),
    EvalItem("N02", "[Ambient room noise]", CommandIntent.CLARIFICATION, None, negative=True),
    EvalItem("N03", "Do not switch tabs", CommandIntent.CANCEL, None, negative=True),
    EvalItem("N04", "What is the next step?", CommandIntent.QUESTION, None, negative=True),
    EvalItem("N05", "How do I open Notepad?", CommandIntent.QUESTION, None, negative=True),
    EvalItem("N06", "Say the words next tab", CommandIntent.QUESTION, None, negative=True),
)

_SIMULATION_INTENTS = frozenset(
    {
        CommandIntent.OPEN_APPLICATION,
        CommandIntent.FOCUS_APPLICATION,
        CommandIntent.NEXT_TAB,
        CommandIntent.PREVIOUS_TAB,
        CommandIntent.PREVIOUS_APPLICATION,
    }
)


def normalize_for_eval(text: str) -> str:
    lowered = text.strip().lower()
    lowered = re.sub(r"[^\w\s]", "", lowered)
    return " ".join(lowered.split())


def word_edit_distance(ref_words: list[str], hyp_words: list[str]) -> int:
    rows, cols = len(ref_words) + 1, len(hyp_words) + 1
    dp = [[0] * cols for _ in range(rows)]
    for i in range(rows):
        dp[i][0] = i
    for j in range(cols):
        dp[0][j] = j
    for i in range(1, rows):
        for j in range(1, cols):
            cost = 0 if ref_words[i - 1] == hyp_words[j - 1] else 1
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost)
    return dp[-1][-1]


def score_trials(trials: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute strict exact match, WER, actionable accuracy, held-out accuracy & confusion."""
    total_ref_words = 0
    total_edits = 0
    exact_matches = 0
    valid_count = 0
    act_total = 0
    act_correct = 0
    hold_total = 0
    hold_correct = 0
    neg_total = 0
    neg_false_sims = 0
    blank_count = 0
    invalid_stimuli = 0
    cancelled_count = 0
    technical_failures = 0
    skipped_count = 0
    skipped_ids: list[str] = []
    control_outcomes: dict[str, str] = {}
    confusion: dict[str, int] = {
        "tab_as_tab": 0,
        "tab_as_step": 0,
        "tab_as_other": 0,
        "step_as_step": 0,
        "step_as_tab": 0,
        "step_as_other": 0,
    }
    stt_latencies: list[float] = []
    route_latencies: list[float] = []

    for t in trials:
        status = t.get("status", "")
        if t.get("skipped") or status == "skipped":
            skipped_count += 1
            if t.get("code"):
                skipped_ids.append(str(t["code"]))
                if t.get("negative"):
                    control_outcomes[str(t["code"])] = "user_skip"
            continue
        if t.get("cancelled") or status == "cancelled":
            cancelled_count += 1
            if t.get("negative") and t.get("code"):
                control_outcomes[str(t["code"])] = "cancelled"
            continue
        if status == "technical_failure":
            technical_failures += 1
            if t.get("negative") and t.get("code"):
                control_outcomes[str(t["code"])] = "technical_failure"
            continue
        if t.get("stimulus_valid") is False or status == "invalid_stimulus":
            invalid_stimuli += 1
            if t.get("negative") and t.get("code"):
                control_outcomes[str(t["code"])] = "invalid_stimulus"
            continue
        actual_norm = normalize_for_eval(t.get("transcript", ""))
        expected_norm = normalize_for_eval(t["expected_phrase"])
        actual_intent = CommandIntent(t["actual_intent"])
        expected_intent = CommandIntent(t["expected_intent"])

        if t.get("negative"):
            neg_total += 1
            code = str(t.get("code") or "?")
            if actual_intent in _SIMULATION_INTENTS:
                neg_false_sims += 1
                control_outcomes[code] = "false_simulation"
            elif not actual_norm:
                control_outcomes[code] = "evaluated_no_speech"
            else:
                control_outcomes[code] = f"safe_{actual_intent.value}"
            continue

        valid_count += 1
        if not actual_norm or status == "blank":
            blank_count += 1
        ref_w = expected_norm.split()
        hyp_w = actual_norm.split()
        total_ref_words += len(ref_w)
        total_edits += word_edit_distance(ref_w, hyp_w)
        if actual_norm == expected_norm:
            exact_matches += 1

        ok = (
            actual_intent == expected_intent
            and t.get("actual_target") == t.get("expected_target")
        )
        if t.get("actionable"):
            act_total += 1
            if ok:
                act_correct += 1
            if t.get("take") == 3:
                hold_total += 1
                if ok:
                    hold_correct += 1

        if t.get("code") == "P01":
            if "tab" in actual_norm and "step" not in actual_norm:
                confusion["tab_as_tab"] += 1
            elif "step" in actual_norm:
                confusion["tab_as_step"] += 1
            else:
                confusion["tab_as_other"] += 1
        elif t.get("code") == "P11":
            if "step" in actual_norm and "tab" not in actual_norm:
                confusion["step_as_step"] += 1
            elif "tab" in actual_norm:
                confusion["step_as_tab"] += 1
            else:
                confusion["step_as_other"] += 1

        if t.get("stt_s") is not None:
            stt_latencies.append(float(t["stt_s"]))
        if t.get("route_ms") is not None:
            route_latencies.append(float(t["route_ms"]))

    return {
        "schema_version": "2.0",
        "valid_trials": valid_count,
        "exact_match": f"{exact_matches}/{valid_count}",
        "wer": round(total_edits / total_ref_words, 4) if total_ref_words else None,
        "total_edits": total_edits,
        "total_ref_words": total_ref_words,
        "actionable_accuracy": f"{act_correct}/{act_total}",
        "held_out_actionable_accuracy": f"{hold_correct}/{hold_total}",
        "negative_false_simulations": f"{neg_false_sims}/{neg_total}",
        "blank_count": blank_count,
        "invalid_stimuli": invalid_stimuli,
        "cancelled_count": cancelled_count,
        "skipped_count": skipped_count,
        "skipped_ids": skipped_ids,
        "control_outcomes": control_outcomes,
        "technical_failures": technical_failures,
        "tab_step_confusion": confusion,
        "median_stt_s": round(statistics.median(stt_latencies), 3) if stt_latencies else None,
        "worst_stt_s": round(max(stt_latencies), 3) if stt_latencies else None,
        "median_route_ms": (
            round(statistics.median(route_latencies), 3) if route_latencies else None
        ),
    }


def _run_offline_demo() -> int:
    router = CommandRouter()
    simulated_trials: list[dict[str, Any]] = []
    for item in FIXED_SET:
        dec = router.route(item.prompt)
        simulated_trials.append(
            {
                "code": item.code,
                "take": 3,
                "expected_phrase": item.prompt,
                "transcript": item.prompt,
                "expected_intent": item.expected_intent.value,
                "expected_target": item.expected_target,
                "actual_intent": dec.intent.value,
                "actual_target": dec.target,
                "actionable": item.actionable,
                "negative": False,
                "route_ms": dec.latency_ms,
            }
        )
    for item in NEGATIVE_CONTROLS:
        phrase = "" if item.prompt.startswith("[") else item.prompt
        dec = router.route(phrase)
        simulated_trials.append(
            {
                "code": item.code,
                "take": 1,
                "expected_phrase": phrase,
                "transcript": phrase,
                "expected_intent": item.expected_intent.value,
                "expected_target": item.expected_target,
                "actual_intent": dec.intent.value,
                "actual_target": dec.target,
                "actionable": False,
                "negative": True,
                "route_ms": dec.latency_ms,
            }
        )
    print("=== OFFLINE SCORING DEMO (no microphone, no Whisper — router logic only) ===")
    print(json.dumps(score_trials(simulated_trials), indent=2))
    return 0


def _run_live_eval(
    *,
    language: str,
    sanity_only: bool,
    controls_only: bool,
    seed: int,
    save_report: bool,
) -> int:
    config = load_config()
    # The recognition hint contains some of these phrases, so this benchmark never uses it.
    speech = replace(config.speech, english_prompt="", initial_prompt="")
    engine = WhisperCppEngine(speech, config.project_root)
    status = engine.get_status()
    if not status.ready:
        print(f"[ERROR] whisper.cpp not ready: {status.detail}")
        return 1

    dev, dev_err = resolve_input_device(config.speech.device)
    if dev is None:
        print(f"[ERROR] {dev_err}")
        return 1
    fmt = check_capture_format(
        dev.index,
        preferred_rate_hz=config.speech.target_sample_rate_hz,
        fallback_rate_hz=dev.default_sample_rate,
        channels=1,
    )
    if not fmt.valid:
        print(f"[ERROR] {fmt.detail}")
        return 1

    router = CommandRouter()
    recorder = AudioRecorder(
        target_sample_rate_hz=config.speech.target_sample_rate_hz,
        max_duration_seconds=config.speech.max_recording_seconds,
    )

    queue_items: list[tuple[EvalItem, int]]
    if controls_only:
        queue_items = [(item, 1) for item in NEGATIVE_CONTROLS]
    elif sanity_only:
        queue_items = [(FIXED_SET[0], 1), (FIXED_SET[10], 1), (FIXED_SET[9], 1)]
    else:
        queue_items = [(item, take) for take in (1, 2, 3) for item in FIXED_SET]
        rng = random.Random(seed)
        rng.shuffle(queue_items)
        queue_items.extend((item, 1) for item in NEGATIVE_CONTROLS)

    print("=== Guided Live Voice Evaluation (no audio retained) ===")
    print(f"Device  : [{dev.index}] {dev.name} ({dev.host_api}) @ {fmt.sample_rate_hz} Hz")
    print(f"Language: {language} | Items: {len(queue_items)}")
    print("Controls: Enter=start/stop, 's'=skip, 'q'=quit (never sent to recognizer)\n")

    trials: list[dict[str, Any]] = []
    for idx, (item, take) in enumerate(queue_items, start=1):
        is_no_speech = item.prompt.startswith("[")
        cue_note = " (DO NOT SPEAK — stay silent!)" if is_no_speech else ""
        print(f"[{idx}/{len(queue_items)}] Say: {item.prompt}  (take {take}){cue_note}")
        cmd = input("  Press Enter to start, 's' to skip, or 'q' to quit: ").strip().lower()
        if cmd == "q":
            break
        if cmd == "s":
            trials.append(
                {"code": item.code, "take": take, "skipped": True, "negative": item.negative}
            )
            continue

        stop_event = threading.Event()
        print("  Arming microphone...")

        def _wait(ev: threading.Event = stop_event) -> None:
            try:
                input()
            except (EOFError, KeyboardInterrupt):
                recorder.cancel()
                return
            ev.set()

        t = threading.Thread(target=_wait, daemon=True)
        t.start()
        rec = recorder.record_until_stopped(
            device_index=dev.index,
            capture_sample_rate_hz=fmt.sample_rate_hz,
            channels=1,
            stop_event=stop_event,
            on_ready_cue=lambda: print("  [LISTENING] Speak NOW, then press Enter to stop..."),
        )
        t.join(timeout=1.0)

        if rec.cancelled or rec.error:
            print(f"  [ABORTED] {rec.error or 'Cancelled'}")
            trials.append(
                {"code": item.code, "take": take, "cancelled": True, "negative": item.negative}
            )
            continue

        quality = assess_audio_quality(
            rec.mono_float32,
            rec.sample_rate_hz,
            min_duration_ms=config.speech.min_recording_ms,
        )
        transcript = ""
        stt_s = 0.0
        if quality.valid:
            res = engine.transcribe_pcm(
                rec.pcm16_bytes, sample_rate_hz=rec.sample_rate_hz, language=language
            )
            transcript = res.text
            stt_s = res.processing_s
        else:
            print(f"  [QUALITY] {quality.reason}")

        t0 = time.perf_counter()
        dec = router.route(transcript)
        route_ms = (time.perf_counter() - t0) * 1000.0
        print(
            f'  Heard: "{transcript}" -> {dec.intent.value} ({stt_s:.2f}s STT, {route_ms:.2f} ms)'
        )

        trials.append(
            {
                "code": item.code,
                "take": take,
                "expected_phrase": item.prompt,
                "transcript": transcript,
                "expected_intent": item.expected_intent.value,
                "expected_target": item.expected_target,
                "actual_intent": dec.intent.value,
                "actual_target": dec.target,
                "actionable": item.actionable,
                "negative": item.negative,
                "stt_s": stt_s,
                "route_ms": route_ms,
            }
        )

    summary = score_trials(trials)
    print("\n=== Aggregate Evaluation Summary (no transcripts saved) ===")
    print(json.dumps(summary, indent=2))

    if save_report:
        out = config.benchmarks_dir / (
            f"voice_eval_aggregate_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                    "language": language,
                    "sanity_only": sanity_only,
                    "device_index": dev.index,
                    "host_api": dev.host_api,
                    "summary": summary,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"Saved aggregate summary: {out}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 2.5 guided live voice evaluation.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--offline-demo",
        action="store_true",
        help="Verify scoring math offline using router only (no mic, no Whisper).",
    )
    mode.add_argument(
        "--live",
        action="store_true",
        help="Run interactive user-initiated microphone evaluation (no audio retained).",
    )
    parser.add_argument("--sanity", action="store_true", help="Short 3-phrase sanity pass first.")
    parser.add_argument(
        "--controls-only",
        action="store_true",
        help="Run only the 6 negative controls (silence, noise, negations, quoted phrases).",
    )
    parser.add_argument("--language", choices=("auto", "en", "hi"), default="en")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-save", action="store_true")
    args = parser.parse_args()

    if args.offline_demo:
        return _run_offline_demo()
    return _run_live_eval(
        language=args.language,
        sanity_only=args.sanity,
        controls_only=args.controls_only,
        seed=args.seed,
        save_report=not args.no_save,
    )


if __name__ == "__main__":
    sys.exit(main())
