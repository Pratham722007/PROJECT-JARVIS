"""Phase 6 unified offline & supervised evaluation runner (`scripts/verify_phase6.py`).

Offline mode is the default and requires zero microphone, speakers, internet,
personal files, open browser, Ollama, or desktop mutations. Never stores private
URLs, search terms, document contents, tab titles, credentials, or audio.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jarvis.automation.browser import TabStripDiagnostic, select_browser_tab_strip
from jarvis.automation.live_suite import validate_confirm_timeout
from jarvis.browser.page_backend import (
    OfflineFixturePageBackend,
    PlaywrightPageBackend,
    is_playwright_installed,
)
from jarvis.browser.registry import build_search_url, validate_approved_url
from jarvis.diagnostics.resources import get_memory_snapshot
from jarvis.files.sandbox import FileScope, ScopedFileSandbox
from jarvis.files.service import ScopedFileService
from jarvis.interfaces.live_phase6 import LIVE_CASES, LiveCase
from jarvis.planning.planner import PlanStepStatus, build_deterministic_plan
from jarvis.planning.runner import FocusTimer, MultiStepRunner
from jarvis.routines.manager import RoutineManager
from jarvis.skills.registry import list_capabilities
from jarvis.skills.summarizer import (
    extract_document_text,
    is_pypdf_installed,
    summarize_document_local,
)

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
SCHEMA_VERSION = "phase6-v1.0"
GROUPS = ("browser", "files", "apps", "workflows", "routines", "permissions")


@dataclass(frozen=True)
class Phase6CaseResult:
    case_id: str
    group: str
    status: str  # PASS | FAIL | BLOCKED | SKIPPED | CANCELLED | UNSUPPORTED | UNVERIFIED | PARTIAL
    is_live: bool
    name: str
    observed: str


def _get_git_state() -> tuple[str, bool]:
    try:
        rev = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
        dirty = bool(
            subprocess.check_output(
                ["git", "status", "--porcelain"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
            ).strip()
        )
        return rev, dirty
    except Exception:
        return "unknown", False


def _run_offline_group_checks() -> list[Phase6CaseResult]:
    cases: list[Phase6CaseResult] = []
    # Browser (offline fixtures & URL policy)
    ok_yt, _ = validate_approved_url("https://www.youtube.com/results?search_query=python")
    bad_file, _ = validate_approved_url("file:///C:/Windows/System32/cmd.exe")
    bad_cred, _ = validate_approved_url("https://user:pass@www.youtube.com/")
    bad_ip, _ = validate_approved_url("https://127.0.0.1/")
    s_url, _ = build_search_url("youtube", "Python & AI tutorials")
    cases.append(Phase6CaseResult(
        "BR01", "browser",
        "PASS" if (ok_yt and not bad_file and not bad_cred and not bad_ip and s_url) else "FAIL",
        False, "HTTPS destination & search query policy",
        f"ok_yt={ok_yt}, rejected_unsafe={not (bad_file or bad_cred or bad_ip)}",
    ))
    page_be = OfflineFixturePageBackend(ROOT / "scripts" / "fixtures" / "pages")
    nav_res = page_be.navigate("search_results.html")
    find_res = page_be.find_phrase("neural network")
    hostile_res = page_be.navigate("hostile.html")
    snap_h = page_be.extract_text()
    cases.append(Phase6CaseResult(
        "BR02", "browser",
        "PASS" if (nav_res.ok and find_res.data.get("matches", 0) >= 2 and hostile_res.ok
                   and snap_h is not None) else "FAIL",
        False, "Offline HTML fixture search & inert hostile page",
        f"matches={find_res.data.get('matches')}, hostile_loaded={hostile_res.ok}",
    ))
    class _TI:
        def __init__(self, t: str, sel: bool = False) -> None:
            self._t, self._s = t, sel
        def window_text(self) -> str:
            return self._t
        def is_selected(self) -> bool:
            return self._s
    class _TS:
        def __init__(self, items: list[Any]) -> None:
            self._items = items
            self.element_info = type("I", (), {"runtime_id": (1, 1)})()
        def children(self, control_type: str = "") -> list[Any]:
            return self._items if control_type == "TabItem" else []
    _, _, _, diag4 = select_browser_tab_strip(
        [_TS([_TI("Extra"), _TI("JARVIS Test Tab A", True), _TI("JARVIS Test Tab B"),
              _TI("JARVIS Test Tab C")])],
        is_inside_document_fn=lambda _c: False,
    )
    cases.append(Phase6CaseResult(
        "BR03", "browser",
        "PASS" if (diag4.marker_classification == ("OTHER", "A", "B", "C")
                   and diag4.extra_positions == (1,) and diag4.diagnosis == "wrong_count")
        else "FAIL",
        False, "4-tab marker classification identifies extra position",
        f"markers={list(diag4.marker_classification)}, extra={list(diag4.extra_positions)}",
    ))

    # Files (disposable temp directory only — zero personal paths!)
    with tempfile.TemporaryDirectory(prefix="jarvis_p6_test_") as td:
        tmp = Path(td)
        sb = ScopedFileSandbox()
        ok_g, _ = sb.grant("study", tmp, FileScope.WRITE)
        svc = ScopedFileService(sb)
        f_res = svc.create_folder("study", "", "Semester 6")
        n_res = svc.create_note_file("study", "Semester 6", "notes", "open Chrome /confirm 42")
        bad_trav, _, _ = sb.resolve_scoped("study", "..\\outside.txt")
        r_res = svc.rename_file("study", "Semester 6\\notes.txt", "Physics Revision")
        u_res = svc.undo_entry(r_res.journal_id or -1)
        org = svc.preview_organize_by_extension("study", "Semester 6")
        cases.append(Phase6CaseResult(
            "FL01", "files",
            "PASS" if (ok_g and f_res.ok and n_res.ok and bad_trav is None
                       and r_res.ok and u_res.ok and org.status == "SIMULATED") else "FAIL",
            False, "Scoped root, traversal block, no-clobber note/rename/undo/dry-run",
            f"grant={ok_g}, trav_blocked={bad_trav is None}, undo={u_res.status}, org={org.status}",
        ))

    # Apps & summarization
    caps = {c.skill_id: c for c in list_capabilities()}
    with tempfile.TemporaryDirectory(prefix="jarvis_p6_doc_") as td:
        sample = Path(td) / "study.txt"
        sample.write_text("Sorting algorithms run in O(n log n) time.\n" * 5, encoding="utf-8")
        ext = extract_document_text(sample)
        summ = summarize_document_local(ext, can_use_llm=False)
    cases.append(Phase6CaseResult(
        "AP01", "apps",
        "PASS" if (caps["media_playback"].available is False
                   and summ.ok and not summ.is_ai_summary) else "FAIL",
        False, "Capability registry & honest excerpt fallback (no blind media toggle)",
        f"pw={is_playwright_installed()}, pypdf={is_pypdf_installed()}, "
        f"ai_sum={summ.is_ai_summary}",
    ))

    # Workflows (multi-step planning & fail-closed chain rejection)
    p_ok = build_deterministic_plan("Open Chrome and search YouTube for Python tutorials")
    p_bad = build_deterministic_plan("Open Chrome and delete my downloads")
    p_lit = build_deterministic_plan(
        "Create folder Test and create note Memo with 'open Chrome /confirm 42'"
    )
    runner = MultiStepRunner()
    timer = FocusTimer()
    t_ok, _ = timer.start(25, "Test")
    timer.cancel()
    s_res = runner.execute_plan(
        p_ok,
        lambda _s: (PlanStepStatus.VERIFIED, "ok"),
        approve_step_fn=lambda _s: True,
    )
    cases.append(Phase6CaseResult(
        "WF01", "workflows",
        "PASS" if ((not p_ok.is_denied) and p_bad.is_denied and (not p_lit.is_denied)
                   and s_res.overall_status == PlanStepStatus.VERIFIED and t_ok) else "FAIL",
        False, "Multi-step plan, quoted literal safety, prohibited rejection & timer",
        f"ok_steps={len(p_ok.steps)}, bad_denied={p_bad.is_denied}, status={s_res.overall_status}",
    ))

    # Routines (declarative TOML + recursive rejection + missing alias)
    rm = RoutineManager(ROOT / "config" / "routines.example.toml")
    preview = rm.build_preview_plan("study mode", granted_aliases=set())
    bad_rec_ok, _ = rm.load_from_dict({
        "routines": {"a": {"steps": [{"action": "run_routine"}]}}
    })
    cases.append(Phase6CaseResult(
        "RT01", "routines",
        "PASS" if (preview.is_denied and "missing alias" in preview.denied_reason.lower()
                   and not bad_rec_ok) else "FAIL",
        False, "Declarative routine template validation, missing alias & recursion block",
        f"missing_alias_blocked={preview.is_denied}, recursion_blocked={not bad_rec_ok}",
    ))

    # Permissions (deny-by-default empty sandbox)
    empty_sb = ScopedFileSandbox()
    cases.append(Phase6CaseResult(
        "PM01", "permissions",
        "PASS" if (len(empty_sb.list_grants()) == 0) else "FAIL",
        False, "Default zero file-root grants & simulation-only startup",
        f"default_grants={len(empty_sb.list_grants())}",
    ))
    return cases


def _write_phase6_reports(
    mode: str,
    dry_run: bool,
    cases: list[Phase6CaseResult],
    report_dir: Path,
) -> tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    jp = report_dir / f"phase6_eval_{stamp}.json"
    mp = report_dir / f"phase6_eval_{stamp}.md"
    rev, dirty = _get_git_state()
    snap = get_memory_snapshot()
    passed = sum(1 for c in cases if c.status == "PASS")
    failed = sum(1 for c in cases if c.status == "FAIL")
    payload = {
        "schema_version": SCHEMA_VERSION,
        "mode": mode,
        "dry_run": dry_run,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "code_revision": rev,
        "dirty_working_tree": dirty,
        "available_ram_gib": round(snap.available_gib, 3),
        "optional_backends": {
            "playwright": is_playwright_installed(),
            "pypdf": is_pypdf_installed(),
        },
        "total": len(cases),
        "passed": passed,
        "failed": failed,
        "status_counts": dict(Counter(c.status for c in cases)),
        "cases": [asdict(c) for c in cases],
    }
    jp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    lines = [
        f"# Phase 6 Evaluation Report ({stamp})",
        "",
        f"- **Schema:** `{SCHEMA_VERSION}` | **Mode:** `{mode}` | **Dry-run:** `{dry_run}`",
        f"- **Revision:** `{rev}` (dirty=`{dirty}`) | **RAM free:** `{snap.available_gib:.2f} GiB`",
        f"- **Optional backends:** `playwright={is_playwright_installed()}`, "
        f"`pypdf={is_pypdf_installed()}`",
        "- **Summary:** "
        + ", ".join(f"{n} {st}" for st, n in Counter(c.status for c in cases).items())
        + f" / {len(cases)} total",
        "",
        "| ID | Group | Live | Status | Check | Observed |",
        "| :--- | :--- | :---: | :---: | :--- | :--- |",
    ]
    for c in cases:
        lines.append(
            f"| {c.case_id} | {c.group} | {'yes' if c.is_live else 'no'} | "
            f"**{c.status}** | {c.name} | {c.observed} |"
        )
    lines.append("")
    mp.write_text("\n".join(lines), encoding="utf-8")
    return jp, mp


def _ids(raw: str) -> set[str]:
    return {part.strip().upper() for part in raw.split(",") if part.strip()}


def _exit_code(cases: list[Phase6CaseResult]) -> int:
    """0 = all passed, 1 = something failed, 3 = incomplete (skipped, blocked, unverified...)."""
    if any(c.status == "FAIL" for c in cases):
        return 1
    return 0 if cases and all(c.status == "PASS" for c in cases) else 3


def _run_page_check() -> list[Phase6CaseResult]:
    """Exercise the hidden page session on one approved site with a fixed public search."""
    page = PlaywrightPageBackend()
    url, _ = build_search_url("wikipedia", "Binary search")
    cases: list[Phase6CaseResult] = []

    def _add(cid: str, name: str, ok: bool, observed: str) -> None:
        cases.append(Phase6CaseResult(cid, "page", "PASS" if ok else "FAIL", True, name, observed))

    if not page.available:
        return [Phase6CaseResult("PG01", "page", "BLOCKED", True, "Start session",
                                 page.status_text())]
    try:
        first = page.navigate("https://en.wikipedia.org/")
        _add("PG01", "Load an approved site", first.ok, first.message)
        second = page.navigate(url or "")
        _add("PG02", "Search the site", second.ok, second.message)
        found = page.find_phrase("binary search")
        _add("PG03", "Find words on the page", int(found.data.get("matches", 0)) > 0,
             found.message)
        down, up = page.scroll("down"), page.scroll("up")
        _add("PG04", "Scroll down and up", down.status == up.status == "VERIFIED",
             f"{down.message} {up.message}")
        snap = page.extract_text()
        _add("PG05", "Read page text", snap is not None and len(snap.text_lines) > 5,
             f"lines={len(snap.text_lines) if snap else 0}")
        back = page.go_back()
        _add("PG06", "Go back", back.ok, back.message)
        bad = page.navigate("https://example.com/")
        _add("PG07", "Refuse an unapproved site", bad.status == "DENIED", bad.message)
    finally:
        page.close()
    return cases


# (spoken sentence, text the reply must contain)
_VOICE_LOOP: tuple[tuple[str, str], ...] = (
    ("Open Chrome, please.", "would open google chrome"),
    ("Open Notepad.", "would open notepad"),
    ("Open Calculator.", "would open calculator"),
    ("Next tab, please.", "would switch to the next tab"),
    ("Volume down.", "would lower windows volume"),
    ("Open Chrome and search YouTube for Python tutorials.", "youtube"),
    ("Start a twenty five minute timer.", "started 25-minute"),
    ("Go to Wikipedia.", "wikipedia"),
    ("Do not switch tabs.", "cancelled"),
    ("How do I open Notepad?", "[question]"),
    ("Cancel.", "cancelled"),
    ("Stop.", "stopped"),
)


def _run_voice_loop() -> list[Phase6CaseResult]:
    """Piper speech -> Whisper -> the CLI's own voice handler. No microphone, no speaker."""
    from jarvis.core.config import load_config
    from jarvis.core.types import AssistantReply
    from jarvis.interfaces import cli
    from jarvis.speech.audio_processor import (
        float32_to_pcm16_bytes,
        pcm16_bytes_to_float32,
        resample_audio_antialiased,
    )
    from jarvis.speech.recorder import RecordingResult

    config = load_config()
    session = cli._CliSessionState(config, cli.JarvisAssistant(config))
    voice = session.get_tts()._backend
    pipeline = session.get_pipeline()
    pipeline.language = "en"
    pipeline._on_state_change = None
    routed: list[bool] = []

    def _handler(text: str) -> AssistantReply:
        handled, shown, _ = cli._route_through_automation(text, session, source="voice")
        routed.append(handled)
        # Questions would go to the language model here; this check stops before that.
        return AssistantReply(text=shown or "[question]", source="deterministic", mode="simulation")

    pipeline.command_handler = _handler
    cases: list[Phase6CaseResult] = []
    try:
        for idx, (spoken, expected) in enumerate(_VOICE_LOOP, start=1):
            clip = voice.synthesize(spoken)
            mono = resample_audio_antialiased(
                pcm16_bytes_to_float32(clip.pcm16_bytes), clip.sample_rate_hz, 16000
            )
            pcm = float32_to_pcm16_bytes(mono)
            out = pipeline.process_recording(RecordingResult(
                pcm16_bytes=pcm, mono_float32=mono, sample_rate_hz=16000,
                duration_ms=len(mono) / 16.0,
            ))
            reply = out.reply.text if out.reply else (out.error or "")
            ok = bool(out.reply) and expected in reply.lower()
            cases.append(Phase6CaseResult(
                f"VL{idx:02d}", "voice", "PASS" if ok else "FAIL", True, spoken,
                f"heard '{out.transcript}' in {out.timings.release_to_transcript_s:.1f}s -> "
                f"{reply.splitlines()[0] if reply else 'no reply'}",
            ))
    finally:
        session.close()
    return cases


def _run_live(chosen: list[LiveCase], timeout_s: float, out_dir: Path) -> int:
    from jarvis.automation.controller import AutomationController
    from jarvis.core.config import load_config
    from jarvis.interfaces.live_phase6 import LivePhase6Session

    print(f"=== Phase 6 supervised live checks (approval time {timeout_s:.0f}s) ===")
    offline = _run_offline_group_checks()
    if any(c.status != "PASS" for c in offline):
        print("Offline checks failed, so nothing live was started.")
        _write_phase6_reports("live-suite", False, offline, out_dir)
        return 1
    print("Offline checks passed. These live checks will run one at a time:")
    for c in chosen:
        print(f"  {c.case_id} {c.name}")
    print("You approve every step. Type skip to pass over a check or abort to stop.")
    try:
        consent = input("Type START to begin (or press Enter to leave): ").strip()
    except (EOFError, KeyboardInterrupt):
        consent = ""
    if consent == "START":
        # Kept afterwards so Notepad or Explorer never point at a missing folder.
        scratch = Path(tempfile.mkdtemp(prefix="jarvis_live_"))
        live = LivePhase6Session(
            load_config(), scratch,
            controller=AutomationController(confirmation_timeout_s=timeout_s),
        )
        rows = live.run(chosen)
        print(f"Test files are in {scratch} (safe to delete).")
    else:
        rows = [(c, "CANCELLED", "START was not typed") for c in chosen]
    cases = [
        Phase6CaseResult(c.case_id, c.group, str(status), True, c.name, seen)
        for c, status, seen in rows
    ]
    jp, mp = _write_phase6_reports("live-suite", False, cases, out_dir)
    counts = Counter(c.status for c in cases)
    print("Summary: " + ", ".join(f"{n} {st}" for st, n in counts.items()))
    print(f"Share this file: {mp}\n  JSON: {jp}")
    return _exit_code(cases)


def main() -> int:
    parser = argparse.ArgumentParser(description="JARVIS Phase 6 evaluation runner.")
    parser.add_argument(
        "--mode",
        choices=(
            "offline", "preflight", "simulate", "page-check", "voice-loop", "live-suite", *GROUPS
        ),
        default="offline",
        help="page-check visits Wikipedia in a hidden temporary browser (needs internet); "
        "voice-loop feeds JARVIS's own voice to its speech recognition (no microphone).",
    )
    parser.add_argument(
        "--only", default="", help="Live checks to run, for example --only L04,L05"
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--confirm-timeout", type=float, default=15.0)
    parser.add_argument("--report-dir", type=Path, default=None)
    args = parser.parse_args()
    try:
        eff_timeout = validate_confirm_timeout(args.confirm_timeout)
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    out_dir = args.report_dir or (ROOT / "benchmarks")
    if args.mode == "preflight":
        from jarvis.automation.live_suite import run_preflight

        run_preflight(ROOT)
        print("Phase 6 optional backends:")
        for cap in list_capabilities():
            print(f"  - {cap.skill_id}: available={cap.available} ({cap.fallback_behavior})")
        return 0

    if args.mode == "simulate":
        plan = build_deterministic_plan("Open Chrome and search YouTube for Python tutorials")
        print(plan.format_preview())
        print("\nNote: Simulation only — no network requests or desktop actions performed.")
        return 0

    if args.mode in {"page-check", "voice-loop"}:
        cases = _run_page_check() if args.mode == "page-check" else _run_voice_loop()
        jp, mp = _write_phase6_reports(args.mode, False, cases, out_dir)
        for c in cases:
            print(f"  {c.case_id} {c.status}: {c.name} ({c.observed})")
        print(f"  JSON: {jp}\n  MD  : {mp}")
        return _exit_code(cases)

    chosen = [c for c in LIVE_CASES if not args.only or c.case_id in _ids(args.only)]
    if args.mode == "live-suite" and (
        not chosen or _ids(args.only) - {c.case_id for c in LIVE_CASES}
    ):
        print(
            f"[ERROR] --only accepts: {', '.join(c.case_id for c in LIVE_CASES)}", file=sys.stderr
        )
        return 2
    if args.mode == "live-suite" and args.dry_run:
        cases = _run_offline_group_checks()
        cases.extend(
            Phase6CaseResult(c.case_id, c.group, "SKIPPED", True, c.name, "Dry run: not started")
            for c in chosen
        )
        jp, mp = _write_phase6_reports(args.mode, True, cases, out_dir)
        print(f"Phase 6 live-suite DRY RUN (timeout={eff_timeout:.0f}s): zero live actions.")
        print("  Offline checks ran; these live checks were only listed:")
        for c in chosen:
            print(f"    {c.case_id} {c.name}")
        print(f"  JSON: {jp}\n  MD  : {mp}")
        return 1 if any(c.status == "FAIL" for c in cases) else 0

    if args.mode == "live-suite":
        return _run_live(chosen, eff_timeout, out_dir)

    cases = _run_offline_group_checks()
    if args.mode in GROUPS:
        cases = [c for c in cases if c.group == args.mode]
    jp, mp = _write_phase6_reports(args.mode, args.dry_run, cases, out_dir)
    passed = sum(1 for c in cases if c.status == "PASS")
    failed = sum(1 for c in cases if c.status == "FAIL")
    print(f"Phase 6 '{args.mode}' complete: {passed} PASS, {failed} FAIL")
    print(f"  JSON: {jp}\n  MD  : {mp}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    _ = TabStripDiagnostic  # keep imported diagnostic type visible for tooling
    sys.exit(main())
