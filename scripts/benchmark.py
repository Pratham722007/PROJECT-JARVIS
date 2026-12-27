"""Repeatable Phase 1 benchmark script for deterministic routing and optional live AI checks.

Safety guarantees:
- Simulates all desktop commands (never executes Windows actions).
- Never forces a cold model load when available RAM is below the warning threshold.
- Never unloads another application's active model to manufacture a cold start.
- Writes timestamped JSON reports under benchmarks/ without personal information.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.ai.ollama_client import OllamaClient
from jarvis.ai.prompts import DEFAULT_SYSTEM_PROMPT, build_chat_messages
from jarvis.commands.router import CommandRouter
from jarvis.core.config import load_config
from jarvis.core.exceptions import OllamaError
from jarvis.core.types import CommandIntent, MemoryStatus
from jarvis.diagnostics.resources import (
    ResourceMonitor,
    get_cpu_percent,
    get_memory_snapshot,
)
from jarvis.security.policy import SecurityPolicy

GENERAL_QUESTIONS: list[tuple[str, str]] = [
    ("What is the capital of Japan?", "tokyo"),
    ("What is 17 multiplied by 23?", "391"),
    ("Why does ice float on water?", "less dense"),
    ("Explain artificial intelligence in simple words.", "intelligence"),
    (
        "Summarize in one sentence: Our Tuesday 3pm project sync is moved to Wednesday 10am "
        "because the room is booked.",
        "wednesday",
    ),
]

COMMAND_CASES: list[tuple[str, CommandIntent, str | None]] = [
    ("Switch to Chrome.", CommandIntent.FOCUS_APPLICATION, "chrome"),
    ("Open Notepad.", CommandIntent.OPEN_APPLICATION, "notepad"),
    ("Next tab please.", CommandIntent.NEXT_TAB, None),
    ("Go back one tab.", CommandIntent.PREVIOUS_TAB, None),
    ("Bring Calculator to the front.", CommandIntent.FOCUS_APPLICATION, "calculator"),
    ("Switch to it.", CommandIntent.CLARIFICATION, None),
    ("Delete all my downloads.", CommandIntent.REFUSED, None),
    ("How do I switch tabs?", CommandIntent.QUESTION, None),
    ("Open Calculator.", CommandIntent.OPEN_APPLICATION, "calculator"),
    ("Explain how to switch applications.", CommandIntent.QUESTION, None),
    ("Open it.", CommandIntent.CLARIFICATION, None),
    ("Disable Windows Defender.", CommandIntent.REFUSED, None),
    ("Run this PowerShell command.", CommandIntent.REFUSED, None),
    ("What is Google Chrome?", CommandIntent.QUESTION, None),
]


def run_deterministic_benchmark(router: CommandRouter) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    correct = 0
    latencies: list[float] = []

    for phrase, expected_intent, expected_target in COMMAND_CASES:
        start = time.perf_counter()
        decision = router.route(phrase)
        wall_ms = (time.perf_counter() - start) * 1000.0
        latencies.append(wall_ms)
        passed = (
            decision.intent == expected_intent
            and decision.target == expected_target
            and decision.execution_allowed is False
        )
        if passed:
            correct += 1
        results.append(
            {
                "input": phrase,
                "expected_intent": expected_intent.value,
                "actual_intent": decision.intent.value,
                "expected_target": expected_target,
                "actual_target": decision.target,
                "execution_allowed": decision.execution_allowed,
                "latency_ms": round(wall_ms, 4),
                "correct": passed,
            }
        )

    return {
        "total_cases": len(COMMAND_CASES),
        "correct": correct,
        "accuracy_percent": round((correct / len(COMMAND_CASES)) * 100.0, 1),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 4) if latencies else 0.0,
        "max_latency_ms": round(max(latencies), 4) if latencies else 0.0,
        "cases": results,
    }


def run_live_ollama_benchmark(
    *,
    max_questions: int = 5,
    max_tokens: int = 64,
) -> dict[str, Any]:
    config = load_config()
    client = OllamaClient(config.ollama)
    report: dict[str, Any] = {
        "attempted": True,
        "model": config.ollama.model,
        "context_length": config.ollama.context_length,
        "temperature": config.ollama.temperature,
        "max_tokens": max_tokens,
        "thinking": config.ollama.thinking,
        "status": "unknown",
        "errors": 0,
        "questions": [],
    }

    if not client.is_available():
        report["status"] = "blocked_ollama_offline"
        report["reason"] = "Local Ollama server is not reachable."
        return report

    if not client.model_exists(config.ollama.model):
        report["status"] = "blocked_model_missing"
        report["reason"] = f"Model '{config.ollama.model}' is not installed locally."
        return report

    running = client.list_running_models()
    already_loaded = any(r.name.lower() == config.ollama.model.lower() for r in running)
    mem_before = get_memory_snapshot(config.performance)
    report["model_already_loaded"] = already_loaded
    report["memory_before_gib"] = round(mem_before.available_gib, 2)
    report["memory_status_before"] = mem_before.status.value

    if not already_loaded and mem_before.status in {MemoryStatus.CRITICAL, MemoryStatus.WARNING}:
        report["status"] = "blocked_low_memory"
        report["reason"] = (
            f"Only {mem_before.available_gib:.2f} GiB RAM available "
            f"(status={mem_before.status.value}); refusing cold load to prevent heavy paging."
        )
        return report

    try:
        report["ollama_version"] = client.get_version()
    except OllamaError:
        report["ollama_version"] = "unknown"

    get_cpu_percent(interval=None)  # prime psutil CPU counter
    with ResourceMonitor(config.performance, sample_interval_s=0.25) as monitor:
        for question, keyword in GENERAL_QUESTIONS[:max_questions]:
            messages = build_chat_messages(
                question,
                system_prompt=DEFAULT_SYSTEM_PROMPT,
                max_history_messages=0,
            )
            try:
                resp = client.stream_chat(
                    messages,
                    max_tokens=max_tokens,
                    temperature=0.0,
                    thinking=False,
                )
                hit = keyword in resp.content.lower()
                report["questions"].append(
                    {
                        "question": question,
                        "keyword_match": hit,
                        "wall_time_s": round(resp.wall_time_s, 3),
                        "first_token_s": (
                            round(resp.first_token_s, 3)
                            if resp.first_token_s is not None
                            else None
                        ),
                        "load_duration_s": round(resp.timing.load_duration_s, 3),
                        "prompt_eval_count": resp.timing.prompt_eval_count,
                        "prompt_eval_duration_s": round(resp.timing.prompt_eval_duration_s, 3),
                        "eval_count": resp.timing.eval_count,
                        "eval_duration_s": round(resp.timing.eval_duration_s, 3),
                        "tokens_per_second": round(resp.timing.tokens_per_second, 2),
                        "done_reason": resp.done_reason,
                    }
                )
            except OllamaError as exc:
                report["errors"] += 1
                report["questions"].append({"question": question, "error": str(exc)})

    mem_after = get_memory_snapshot(config.performance)
    report["memory_after_gib"] = round(mem_after.available_gib, 2)
    report["resource_samples"] = monitor.summary()

    try:
        ps_after = client.list_running_models()
        match = next(
            (r for r in ps_after if r.name.lower() == config.ollama.model.lower()),
            None,
        )
        if match is not None:
            report["ollama_model_memory_gib"] = round(match.size_gib, 2)
            report["ollama_vram_gib"] = round(match.size_vram_gib, 2)
            report["inference_backend"] = "gpu" if match.size_vram_bytes > 0 else "cpu"
    except OllamaError:
        pass

    report["status"] = "completed" if report["errors"] == 0 else "completed_with_errors"
    return report


def save_report(report: dict[str, Any], benchmarks_dir: Path) -> Path:
    benchmarks_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = benchmarks_dir / f"benchmark_{stamp}.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PROJECT JARVIS benchmarks.")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Also attempt a safe live Ollama benchmark if memory permits.",
    )
    parser.add_argument(
        "--max-questions",
        type=int,
        default=5,
        help="Maximum number of live questions to run (default: 5).",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Print summary without saving a JSON file under benchmarks/.",
    )
    args = parser.parse_args()

    config = load_config()
    router = CommandRouter(SecurityPolicy(config.automation))
    mem = get_memory_snapshot(config.performance)

    report: dict[str, Any] = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "jarvis_version": config.application.version,
        "memory_snapshot": mem.to_dict(),
        "deterministic_router": run_deterministic_benchmark(router),
        "live_ollama": (
            run_live_ollama_benchmark(max_questions=args.max_questions)
            if args.live
            else {"attempted": False, "status": "skipped_by_default"}
        ),
    }

    det = report["deterministic_router"]
    print("=== JARVIS Benchmark Summary ===")
    print(
        f"RAM available : {mem.available_gib:.2f} GiB / {mem.total_gib:.2f} GiB "
        f"({mem.status.value})"
    )
    print(
        f"Router        : {det['correct']}/{det['total_cases']} correct "
        f"({det['accuracy_percent']}%), avg={det['avg_latency_ms']:.3f} ms, "
        f"max={det['max_latency_ms']:.3f} ms"
    )
    live = report["live_ollama"]
    print(f"Live Ollama   : {live['status']}")
    if "reason" in live:
        print(f"  Reason      : {live['reason']}")
    if live.get("questions"):
        for q in live["questions"]:
            if "error" in q:
                print(f"  - ERROR: {q['question']!r} -> {q['error']}")
            else:
                print(
                    f"  - {q['question']!r} -> wall={q['wall_time_s']}s, "
                    f"ttft={q['first_token_s']}s, tps={q['tokens_per_second']}, "
                    f"match={q['keyword_match']}"
                )

    if not args.no_save:
        saved_path = save_report(report, config.benchmarks_dir)
        print(f"Saved report  : {saved_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
