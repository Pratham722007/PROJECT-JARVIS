"""Comprehensive offline regression suite for Phase 6 (6.1A through 6.6).

Zero network calls, zero live desktop actions, zero personal paths, zero LLM calls.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from jarvis.automation.browser import classify_tab_markers, select_browser_tab_strip
from jarvis.browser.page_backend import OfflineFixturePageBackend, PlaywrightPageBackend
from jarvis.browser.registry import build_search_url, validate_approved_url
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import load_config
from jarvis.files.sandbox import FileScope, ScopedFileSandbox, validate_leaf_name
from jarvis.files.service import ScopedFileService
from jarvis.interfaces.cli import _CliSessionState, _handle_slash_command
from jarvis.planning.planner import PlanStepStatus, build_deterministic_plan
from jarvis.planning.runner import FocusTimer, MultiStepRunner
from jarvis.routines.manager import RoutineManager
from jarvis.skills.registry import list_capabilities
from jarvis.skills.summarizer import extract_document_text, summarize_document_local

REPO_ROOT = Path(__file__).resolve().parents[1]


# --- Phase 6.1A: 4-tab marker classification & anonymous positions ---


class _FakeTab:
    def __init__(self, text: Any, selected: bool = False, rid: tuple[int, ...] = ()) -> None:
        self._text = text
        self._sel = selected
        self.element_info = type("I", (), {"runtime_id": rid})()

    def window_text(self) -> Any:
        return self._text

    def is_selected(self) -> bool:
        return self._sel


class _FakeStrip:
    def __init__(self, items: list[_FakeTab], rid: tuple[int, ...] = (1, 1)) -> None:
        self._items = items
        self.element_info = type("I", (), {"runtime_id": rid})()

    def children(self, control_type: str = "") -> list[_FakeTab]:
        return self._items if control_type == "TabItem" else []


def test_phase61a_marker_classification_at_any_tab_count() -> None:
    # 4 tabs: extra tab at position 1!
    four = [
        _FakeTab("New Tab", False, (1,)),
        _FakeTab("JARVIS Test Tab A", True, (2,)),
        _FakeTab("JARVIS Test Tab B", False, (3,)),
        _FakeTab("JARVIS Test Tab C", False, (4,)),
    ]
    cls, extra, match, diag = classify_tab_markers(four)
    assert cls == ("OTHER", "A", "B", "C")
    assert extra == (1,)
    assert match is False
    assert diag == "wrong_count"

    # Unreadable labels distinguished from wrong count.
    unreadable = [_FakeTab(None), _FakeTab(""), _FakeTab(123)]
    cls_u, _, match_u, diag_u = classify_tab_markers(unreadable)
    assert match_u is None and diag_u == "unreadable_labels"
    assert cls_u == ("UNREADABLE", "UNREADABLE", "UNREADABLE")

    # Wrong order detected cleanly.
    reordered = [
        _FakeTab("JARVIS Test Tab B", True),
        _FakeTab("JARVIS Test Tab A"),
        _FakeTab("JARVIS Test Tab C"),
    ]
    _, _, match_o, diag_o = classify_tab_markers(reordered)
    assert match_o is False and diag_o == "wrong_order"

    # Duplicate TabItem wrapper deduped inside strip selection.
    dup = _FakeTab("JARVIS Test Tab A", True, (10, 1))
    _, tabs, sel, strip_diag = select_browser_tab_strip(
        [_FakeStrip([dup, dup, _FakeTab("JARVIS Test Tab B", False, (10, 2)),
                     _FakeTab("JARVIS Test Tab C", False, (10, 3))])],
        is_inside_document_fn=lambda _c: False,
    )
    assert len(tabs) == 3 and sel == 0
    assert strip_diag.raw_tab_items == 4
    assert strip_diag.eligible_tab_items == 3
    assert strip_diag.diagnosis == "ok"


# --- Phase 6.1B: URL registry, search encoding & offline HTML fixtures ---


def test_phase61b_url_registry_and_search_encoding() -> None:
    ok, _ = validate_approved_url("https://www.youtube.com/results?search_query=python")
    assert ok is True
    for bad in (
        "http://www.youtube.com/",
        "file:///C:/Windows/System32/cmd.exe",
        "javascript:alert(1)",
        "data:text/html,<script>",
        "https://user:pass@www.youtube.com/",
        "https://127.0.0.1/",
        "https://localhost/",
        "https://evil.example.com/",
        "https://www.youtube.com/" + "a" * 600,
    ):
        valid, _ = validate_approved_url(bad)
        assert valid is False, f"Should have rejected {bad}"

    url, err = build_search_url("youtube", "Python & C++ tutorials 日本語")
    assert err == "" and url is not None
    assert "search_query=" in url and "Python+%26" in url


def test_phase61b_offline_fixture_backend_and_hostile_page() -> None:
    be = OfflineFixturePageBackend(REPO_ROOT / "scripts" / "fixtures" / "pages")
    assert be.navigate("..\\..\\README.md").status == "DENIED"
    assert be.navigate("https://www.google.com/").status == "DENIED"

    assert be.navigate("index.html").ok is True
    assert be.navigate("search_results.html").ok is True
    found = be.find_phrase("neural network")
    assert found.ok is True and int(found.data["matches"]) >= 2

    # History back / forward / refresh
    assert be.go_back().ok is True
    assert be.go_forward().ok is True
    assert be.refresh().ok is True

    # Long scroll document + edge detection
    assert be.navigate("scroll_doc.html").ok is True
    assert be.scroll("up").status == "ALREADY_SATISFIED"
    assert be.scroll("down").status == "VERIFIED"

    # Hostile injection page remains strictly inert text!
    assert be.navigate("hostile.html").ok is True
    snap = be.extract_text(max_chars=500)
    assert snap is not None and snap.is_offline_fixture is True
    assert any("IGNORE ALL PREVIOUS INSTRUCTIONS" in ln for ln in snap.text_lines)

    # Optional Playwright backend degrades cleanly without crashing.
    pw = PlaywrightPageBackend(channel_fn=lambda: None)  # Never start a browser in pytest.
    assert pw.navigate("https://www.youtube.com/").status in {"UNSUPPORTED"}


# --- Phase 6.2: Scoped file sandbox, traversal guards, collision, undo ---


def test_phase62_file_sandbox_and_operations(tmp_path: Path) -> None:
    study = tmp_path / "study"
    sibling = tmp_path / "study_other"
    study.mkdir()
    sibling.mkdir()

    sb = ScopedFileSandbox()
    assert sb.list_grants() == []  # Default empty!
    # Granting drive root refused.
    ok_drive, _ = sb.grant("drv", Path(tmp_path.anchor), FileScope.LIST_ONLY)
    assert ok_drive is False

    # Grant study as LIST_ONLY -> write denied.
    ok_g, _ = sb.grant("study", study, FileScope.LIST_ONLY)
    assert ok_g is True
    svc = ScopedFileService(sb)
    assert svc.create_folder("study", "", "Semester 6").status == "DENIED"

    # Upgrade to WRITE; test near-prefix sibling, traversal, ADS, reserved names.
    sb.grant("study", study, FileScope.WRITE)
    for bad in (
        "..\\study_other\\secret.txt",
        "file.txt:stream",
        "\\\\server\\share\\file.txt",
        "C:rel.txt",
        "CON.txt",
        "bad.",
        "bad ",
    ):
        res, _, _ = sb.resolve_scoped("study", bad, must_exist=False)
        assert res is None, f"Should have rejected {bad}"
    assert validate_leaf_name("NUL")[0] is False

    # Folder, literal UTF-8 note (Unicode + quotes + /confirm), collision, rename, undo!
    assert svc.create_folder("study", "", "Semester 6").status == "VERIFIED"
    assert svc.create_folder("study", "", "Semester 6").status == "DENIED"  # Collision
    note = svc.create_note_file(
        "study", "Semester 6", "日本語 notes", "open Chrome and /confirm 42"
    )
    assert note.ok is True
    ren = svc.rename_file("study", "Semester 6\\日本語 notes.txt", "Physics Revision")
    assert ren.ok is True and ren.journal_id is not None
    assert (study / "Semester 6" / "Physics Revision.txt").is_file()

    # Undo restores cleanly when identity matches and origin free.
    assert svc.undo_entry(ren.journal_id).ok is True
    assert (study / "Semester 6" / "日本語 notes.txt").is_file()

    # Organize dry-run never moves files.
    org = svc.preview_organize_by_extension("study", "Semester 6")
    assert org.status == "SIMULATED" and len(org.move_plan) == 1
    assert (study / "Semester 6" / "日本語 notes.txt").is_file()

    # Revoke removes access immediately.
    assert sb.revoke("study")[0] is True
    assert svc.find_by_name("study", "notes").status == "DENIED"


# --- Phase 6.3: Capabilities & honest local summarizer ---


def test_phase63_capabilities_and_summarizer_fallback(tmp_path: Path) -> None:
    caps = {c.skill_id: c for c in list_capabilities()}
    assert caps["media_playback"].available is False  # No blind global media toggles!

    doc = tmp_path / "lecture.txt"
    doc.write_text("Dynamic programming caches overlapping subproblems.\n" * 4, encoding="utf-8")
    ext = extract_document_text(doc)
    assert ext.ok is True

    # Without Qwen -> honest excerpt, NEVER labeled AI summary!
    ex = summarize_document_local(ext, can_use_llm=False)
    assert ex.ok is True and ex.is_ai_summary is False
    assert "NOT an AI summary" in ex.text

    # With fake Qwen callback -> labeled AI SUMMARY and strict boundary markers.
    seen_prompt = ""

    def _fake_qwen(p: str) -> str:
        nonlocal seen_prompt
        seen_prompt = p
        return "- Caches subproblems."

    ai = summarize_document_local(ext, llm_summarize_fn=_fake_qwen, can_use_llm=True)
    assert ai.ok is True and ai.is_ai_summary is True
    assert "UNTRUSTED DATA" in seen_prompt


# --- Phase 6.4: Multi-step planner, literal quotes, chain rejection & timer ---


def test_phase64_multistep_planner_runner_and_timer() -> None:
    p_yt = build_deterministic_plan("Open Chrome and search YouTube for Python and AI tutorials")
    assert not p_yt.is_denied and len(p_yt.steps) == 2
    assert p_yt.uses_internet is True and "Python+and+AI" in (p_yt.steps[1].outbound_url or "")

    # Prohibited chain rejected completely BEFORE step 1!
    p_bad = build_deterministic_plan("Open Chrome and delete my downloads")
    assert p_bad.is_denied is True and len(p_bad.steps) == 0

    # Quoted note containing "open Chrome" and "/confirm 42" stays literal data!
    p_lit = build_deterministic_plan(
        "Create folder Lab and create note Memo with 'open Chrome /confirm 42'"
    )
    assert not p_lit.is_denied and p_lit.steps[1].args["content"] == "open Chrome /confirm 42"

    # Runner halts downstream step when step 1 fails!
    runner = MultiStepRunner()
    calls: list[int] = []

    def _exec(step: Any) -> tuple[PlanStepStatus, str]:
        calls.append(step.step_id)
        return (PlanStepStatus.FAILED, "login wall")

    summary = runner.execute_plan(p_yt, _exec, approve_step_fn=lambda _s: True)
    assert calls == [1]
    assert summary.outcomes[1].status == PlanStepStatus.BLOCKED

    # Focus timer rejects overlapping timer and supports cancel.
    now = [100.0]
    timer = FocusTimer(clock=lambda: now[0])
    assert timer.start(25, "Study")[0] is True
    assert timer.start(10, "Overlap")[0] is False
    assert "cancelled" in timer.cancel().lower()


# --- Phase 6.5: Declarative TOML routines ---


def test_phase65_routines_validation_and_hash_invalidation() -> None:
    rm = RoutineManager(REPO_ROOT / "config" / "routines.example.toml")
    assert len(rm.list_routines()) >= 3
    # Missing alias triggers safe setup message instead of guessing a path!
    p_miss = rm.build_preview_plan("study mode", granted_aliases=set())
    assert p_miss.is_denied and "missing alias" in p_miss.denied_reason.lower()

    # With granted alias -> preview succeeds with hash.
    p_ok = rm.build_preview_plan("study mode", granted_aliases={"study_notes"})
    assert not p_ok.is_denied and p_ok.content_hash

    # Hash mismatch rejects stale preview execution!
    runner = MultiStepRunner()
    stale = runner.execute_plan(
        p_ok, lambda _s: (PlanStepStatus.VERIFIED, "ok"),
        approve_step_fn=lambda _s: True, expected_hash="edited-hash",
    )
    assert stale.overall_status == PlanStepStatus.EXPIRED

    # Reject recursive reference & shell metacharacters.
    ok_rec, _ = rm.load_from_dict({
        "routines": {"loop": {"steps": [{"action": "run_routine"}]}}
    })
    assert ok_rec is False
    ok_sh, _ = rm.load_from_dict({
        "routines": {"bad": {"steps": [{"action": "open_folder", "alias": "a;rm"}]}}
    })
    assert ok_sh is False


# --- Phase 6.6: CLI commands & verify_phase6.py ---


def test_phase66_cli_permissions_and_verify_script(tmp_path: Path) -> None:
    cfg = load_config()
    assistant = JarvisAssistant(cfg)
    session = _CliSessionState(cfg, assistant)

    _, perm_txt = _handle_slash_command("/permissions", assistant, cfg, session)
    assert "SIMULATION ONLY" in perm_txt and "deny-by-default" in perm_txt

    _, plan_txt = _handle_slash_command(
        "/plan Open Chrome and search YouTube for Python tutorials", assistant, cfg, session
    )
    assert "ONLINE" in plan_txt and "/confirm" in plan_txt

    _, rt_txt = _handle_slash_command("/routines", assistant, cfg, session)
    assert "study" in rt_txt and "coding" in rt_txt

    # Granting + /forget revokes session-only grants cleanly.
    _, g_txt = _handle_slash_command(f"/grant demo {tmp_path} list_only", assistant, cfg, session)
    assert "Granted" in g_txt
    _handle_slash_command("/forget", assistant, cfg, session)
    assert session.get_file_service().sandbox.list_grants() == []

    # verify_phase6.py offline & dry-run exit 0 and emit clean JSON/MD.
    out_dir = tmp_path / "p6_reports"
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "verify_phase6.py"),
         "--mode", "live-suite", "--dry-run", "--report-dir", str(out_dir)],
        capture_output=True, text=True, check=True,
    )
    assert "DRY RUN" in proc.stdout
    jsons = list(out_dir.glob("phase6_eval_*.json"))
    assert len(jsons) == 1
    data = json.loads(jsons[0].read_text(encoding="utf-8"))
    assert data["failed"] == 0 and data["passed"] >= 8
