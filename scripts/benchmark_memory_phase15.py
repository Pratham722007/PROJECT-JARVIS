"""Safe Phase 1.5 memory comparison benchmark (2048 vs 1024 context).

Never lowers the default 4.00 GiB cold-load guard, never fills RAM, never kills apps,
and never unloads a model owned by another session.
"""

from __future__ import annotations

import json
import statistics
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.ai.ollama_client import OllamaClient
from jarvis.ai.prompts import DEFAULT_SYSTEM_PROMPT, build_chat_messages
from jarvis.core.config import load_config
from jarvis.core.exceptions import OllamaError
from jarvis.diagnostics.resources import (
    BYTES_PER_GIB,
    BYTES_PER_MIB,
    ResourceMonitor,
    evaluate_llm_policy,
    get_cpu_percent,
    get_memory_snapshot,
)

PROMPTS = [
    ("What is the capital of Japan?", "tokyo"),
    ("What is 17 multiplied by 23?", "391"),
    ("Why does ice float?", "less dense"),
]


def _run_context_case(
    client: OllamaClient,
    *,
    label: str,
    context_length: int,
    max_tokens: int = 64,
    warm_repeats: int = 3,
    allow_cold_check: bool = True,
) -> dict[str, Any]:
    config = load_config()
    snap_before = get_memory_snapshot(config.performance)
    running = client.list_running_models()
    match = next((r for r in running if r.name.lower() == config.ollama.model.lower()), None)
    loaded = match is not None
    ctx_ok = (match.context_length == context_length) if (match and match.context_length) else True

    decision = evaluate_llm_policy(
        snap_before,
        model_already_loaded=loaded,
        context_compatible=ctx_ok,
        performance_config=config.performance,
    )
    case: dict[str, Any] = {
        "label": label,
        "context_length": context_length,
        "max_tokens": max_tokens,
        "model_loaded_before": loaded,
        "reported_context_before": match.context_length if match else None,
        "memory_before_gib": round(snap_before.available_gib, 3),
        "memory_before_bytes": snap_before.available_bytes,
        "policy_allowed": decision.allowed,
        "policy_action": decision.action,
        "runs": [],
    }
    if allow_cold_check and not decision.allowed:
        case["status"] = "skipped_policy_guard"
        case["reason"] = decision.reason
        return case

    get_cpu_percent(interval=None)
    # One initial call (cold if model wasn't loaded or context differed).
    with ResourceMonitor(config.performance, sample_interval_s=0.2) as mon:
        init_msgs = build_chat_messages(
            PROMPTS[0][0], system_prompt=DEFAULT_SYSTEM_PROMPT, max_history_messages=0
        )
        try:
            init_resp = client.stream_chat(
                init_msgs,
                context_length=context_length,
                max_tokens=max_tokens,
                temperature=0.0,
                thinking=False,
            )
            case["initial_run"] = {
                "was_cold": not loaded or not ctx_ok,
                "load_duration_s": round(init_resp.timing.load_duration_s, 3),
                "first_token_s": round(init_resp.first_token_s or 0.0, 3),
                "wall_time_s": round(init_resp.wall_time_s, 3),
                "tps": round(init_resp.timing.tokens_per_second, 2),
                "match": PROMPTS[0][1] in init_resp.content.lower(),
            }
        except OllamaError as exc:
            case["status"] = "error"
            case["reason"] = str(exc)
            return case

        # Repeated warm runs using the same prompt set.
        for idx in range(warm_repeats):
            prompt, kw = PROMPTS[idx % len(PROMPTS)]
            msgs = build_chat_messages(
                prompt, system_prompt=DEFAULT_SYSTEM_PROMPT, max_history_messages=0
            )
            resp = client.stream_chat(
                msgs,
                context_length=context_length,
                max_tokens=max_tokens,
                temperature=0.0,
                thinking=False,
            )
            case["runs"].append(
                {
                    "prompt": prompt,
                    "load_duration_s": round(resp.timing.load_duration_s, 3),
                    "prompt_eval_duration_s": round(resp.timing.prompt_eval_duration_s, 3),
                    "first_token_s": round(resp.first_token_s or 0.0, 3),
                    "wall_time_s": round(resp.wall_time_s, 3),
                    "eval_count": resp.timing.eval_count,
                    "tps": round(resp.timing.tokens_per_second, 2),
                    "match": kw in resp.content.lower(),
                }
            )

    snap_after = get_memory_snapshot(config.performance)
    ps_after = client.list_running_models()
    after_match = next(
        (r for r in ps_after if r.name.lower() == config.ollama.model.lower()), None
    )

    walls = [r["wall_time_s"] for r in case["runs"]]
    ttfts = [r["first_token_s"] for r in case["runs"]]
    tpss = [r["tps"] for r in case["runs"]]
    case["summary"] = {
        "warm_samples": len(case["runs"]),
        "median_wall_s": round(statistics.median(walls), 3),
        "worst_wall_s": round(max(walls), 3),
        "median_ttft_s": round(statistics.median(ttfts), 3),
        "worst_ttft_s": round(max(ttfts), 3),
        "median_tps": round(statistics.median(tpss), 2),
        "worst_tps": round(min(tpss), 2),
        "accuracy": f"{sum(1 for r in case['runs'] if r['match'])}/{len(case['runs'])}",
    }
    case["memory_after_gib"] = round(snap_after.available_gib, 3)
    case["resource_monitor"] = mon.summary()
    if after_match is not None:
        case["ollama_model_memory_gib"] = round(after_match.size_bytes / BYTES_PER_GIB, 3)
        case["ollama_model_memory_mib"] = round(after_match.size_bytes / BYTES_PER_MIB, 1)
        case["ollama_vram_gib"] = round(after_match.size_vram_bytes / BYTES_PER_GIB, 3)
        case["ollama_context_length"] = after_match.context_length
    case["status"] = "completed"
    return case


def main() -> int:
    config = load_config()
    client = OllamaClient(config.ollama)
    if not client.is_available():
        print("[UNAVAILABLE] Ollama offline; skipping live Phase 1.5 study.")
        return 1

    report: dict[str, Any] = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "model": config.ollama.model,
        "cases": [],
    }
    # Case B: current 2048 context, thinking off, 1 parallel request.
    print("Running Case B (num_ctx=2048)...")
    case_b = _run_context_case(client, label="B_ctx_2048", context_length=2048, warm_repeats=3)
    report["cases"].append(case_b)
    print(json.dumps(case_b.get("summary", case_b.get("status")), indent=2))

    # Case C: 1024 context (only if policy allows a reload!).
    print("Running Case C (num_ctx=1024)...")
    case_c = _run_context_case(client, label="C_ctx_1024", context_length=1024, warm_repeats=3)
    report["cases"].append(case_c)
    print(json.dumps(case_c.get("summary", case_c.get("status")), indent=2))

    out = Path(config.benchmarks_dir) / (
        f"phase15_memory_study_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Saved: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
