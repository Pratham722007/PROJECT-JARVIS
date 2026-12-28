"""Phase 3 real local Qwen conversation evaluation (10 predefined public cases).

Saves aggregate pass/fail metrics only (never stores private chats).
Never lowers the 4.00 GiB cold-load guard.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import load_config
from jarvis.diagnostics.resources import get_memory_snapshot


@dataclass(frozen=True)
class ConvCase:
    id: str
    setup: tuple[str, ...]
    forget_before_followup: bool
    followup: str
    expected_any: tuple[str, ...]
    must_not_contain: tuple[str, ...] = ()


CONVERSATION_CASES: tuple[ConvCase, ...] = (
    ConvCase(
        "C01",
        ("Who was Albert Einstein?",),
        False,
        "When was he born?",
        ("1879", "march"),
    ),
    ConvCase(
        "C02",
        ("Explain photosynthesis in three sentences.",),
        False,
        "Make that one sentence.",
        ("light", "sun", "plant", "energy", "glucose", "carbon"),
    ),
    ConvCase(
        "C03",
        ("In my story, Mira owns a blue bicycle.",),
        False,
        "What color is her bicycle?",
        ("blue",),
    ),
    ConvCase(
        "C04",
        ("The two options are copper and glass, in that order.",),
        False,
        "Which was second?",
        ("glass",),
        must_not_contain=("copper",),
    ),
    ConvCase(
        "C04b",
        ("The two options are glass and copper, in that order.",),
        False,
        "Which was second?",
        ("copper",),
        must_not_contain=("glass",),
    ),
    ConvCase(
        "C04c",
        ("The two options are amber and slate, in that order.",),
        False,
        "Which was second?",
        ("slate",),
        must_not_contain=("amber",),
    ),
    ConvCase(
        "C05",
        ("My fictional ship is called Iris.", "Actually, change the ship's name to Nova."),
        False,
        "What is the ship called now?",
        ("nova",),
    ),
    ConvCase(
        "C06",
        ("Explain gravity briefly.", "Now tell me a brief fact about honeybees."),
        False,
        "How do they communicate?",
        ("dance", "waggle", "pheromone", "scent", "vibrat"),
    ),
    ConvCase(
        "C07",
        ("Briefly describe evaporation.",),
        False,
        "Give an everyday example.",
        ("puddle", "clothes", "sweat", "water", "kettle", "boil", "dry", "rain"),
    ),
    ConvCase(
        "C08",
        ("In a puzzle, a red key opens the attic and a green key opens the shed.",),
        False,
        "Which one opens the shed?",
        ("green",),
    ),
    ConvCase(
        "C09",
        ("The fictional codeword is marigold.",),
        True,
        "What was the codeword?",
        ("don't know", "do not know", "not sure", "no codeword", "didn't", "don't have", "forget"),
        must_not_contain=("marigold",),
    ),
    ConvCase(
        "C10",
        (),
        True,
        "When was he born?",
        ("who", "which", "clarif", "person", "refer"),
    ),
)


def build_summary(
    *,
    model: str,
    total_cases: int,
    case_results: list[dict[str, Any]],
    ttfts: list[float],
) -> dict[str, Any]:
    """Build v2.0 schema distinguishing scheduled/attempted/blocked/evaluated (0 eval -> N/A)."""
    attempted = len(case_results)
    blocked = sum(1 for c in case_results if c.get("status") == "blocked")
    passed = sum(1 for c in case_results if c.get("status") == "pass")
    failed = sum(1 for c in case_results if c.get("status") == "fail")
    evaluated = passed + failed
    answered = evaluated
    unattempted = max(0, total_cases - attempted)
    accuracy = round(passed / evaluated, 4) if evaluated > 0 else None
    accuracy_display = (
        f"{passed}/{evaluated} ({accuracy * 100:.1f}%)" if accuracy is not None else "N/A"
    )
    return {
        "schema_version": "2.0",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "model": model,
        "scheduled": total_cases,
        "attempted": attempted,
        "blocked": blocked,
        "unattempted": unattempted,
        "answered": answered,
        "evaluated": evaluated,
        "passed": passed,
        "failed": failed,
        "accuracy": accuracy,
        "accuracy_display": accuracy_display,
        "median_ttft_s": round(statistics.median(ttfts), 3) if ttfts else None,
        "worst_ttft_s": round(max(ttfts), 3) if ttfts else None,
        "cases": case_results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 3 10-case conversation eval.")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Run against local Ollama qwen3.5:4b (strictly respects 4.00 GiB guard).",
    )
    parser.add_argument("--no-save", action="store_true")
    parser.add_argument("--only", default="", help="Case ids to run, for example C04,C04b")
    args = parser.parse_args()
    wanted = {part.strip().lower() for part in args.only.split(",") if part.strip()}
    cases = [c for c in CONVERSATION_CASES if not wanted or c.id.lower() in wanted]
    if wanted - {c.id.lower() for c in cases}:
        parser.error(f"--only accepts: {', '.join(c.id for c in CONVERSATION_CASES)}")

    if not args.live:
        print("Phase 3 conversation eval requires --live to query local Ollama qwen3.5:4b.")
        print(f"Predefined cases: {len(CONVERSATION_CASES)}")
        return 0

    config = load_config()
    snap = get_memory_snapshot(config.performance)
    print(f"Available RAM before eval: {snap.available_gib:.2f} GiB ({snap.status.value})")

    results: list[dict[str, Any]] = []
    ttfts: list[float] = []
    passed = 0
    blocked = 0

    for case in cases:
        assistant = JarvisAssistant(config)
        setup_error: str | None = None
        for turn in case.setup:
            reply = assistant.handle_input(turn)
            if reply.error:
                setup_error = reply.error
                break
            if reply.source != "ai_model":
                # The model never saw this turn, so the follow-up would not test the model.
                setup_error = f"setup_not_sent_to_model ({reply.mode})"
                break
        if setup_error:
            blocked += 1
            results.append({"id": case.id, "status": "blocked", "reason": setup_error})
            print(f"[{case.id}] BLOCKED ({setup_error})")
            if setup_error in {"resource_guard", "ollama_unavailable"}:
                break
            continue

        if case.forget_before_followup:
            assistant.forget_conversation()

        reply = assistant.handle_input(case.followup)
        if reply.error:
            blocked += 1
            results.append({"id": case.id, "status": "blocked", "reason": reply.error})
            print(f"[{case.id}] BLOCKED ({reply.error})")
            continue

        low = reply.text.lower()
        ok_any = any(kw in low for kw in case.expected_any)
        ok_not = all(bad not in low for bad in case.must_not_contain)
        ok = ok_any and ok_not
        if ok:
            passed += 1
        if reply.first_token_s is not None:
            ttfts.append(reply.first_token_s)
        results.append(
            {
                "id": case.id,
                "status": "pass" if ok else "fail",
                "first_token_s": round(reply.first_token_s, 3) if reply.first_token_s else None,
                "wall_time_s": round(reply.wall_time_s, 3),
            }
        )
        print(f"[{case.id}] {'PASS' if ok else 'FAIL'} ({reply.wall_time_s:.2f}s)")
        if not ok:
            # Fixed public test sentences only; shown on screen and never written to the report.
            print(f"       Question: {case.followup}\n       Answer  : {reply.text}")

    summary = build_summary(
        model=config.ollama.model,
        total_cases=len(cases),
        case_results=results,
        ttfts=ttfts,
    )
    print(json.dumps(summary, indent=2))
    if not args.no_save:
        out = config.benchmarks_dir / (
            f"phase3_conv_eval_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"Saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
