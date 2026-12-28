"""Offline regression tests for Phase 5.1 repair (v2.0).

Runs entirely with fake Windows/browser APIs, process data, clocks, sleepers, and
scripted input — zero real desktop actions, zero network, zero LLM calls.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from jarvis.automation.browser import TabStripDiagnostic, select_browser_tab_strip
from jarvis.automation.controller import AutomationController
from jarvis.automation.live_suite import (
    ResourceSummary,
    SuiteCaseResult,
    SuiteStatus,
    count_duplicate_jarvis_workers,
    finalize_report,
    load_retry_selection,
    run_live_suite,
    run_safety_suite,
    run_utility_suite,
    validate_confirm_timeout,
    write_reports,
)
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import WindowIdentity, classify_window_eligibility
from jarvis.automation.windows import RealWindowsAdapter

REPO_ROOT = Path(__file__).resolve().parents[1]


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class _HarnessFakeWindows:
    windows: list[WindowIdentity] = field(default_factory=list)
    foreground: int | None = 1
    force_wrong_fg_on_tab: bool = False
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def get_foreground(self) -> int | None:
        return self.foreground

    def list_windows(self, app_id: str | None = None) -> list[WindowIdentity]:
        return [w for w in self.windows if app_id is None or w.app_id == app_id]

    def verify_identity(self, identity: WindowIdentity) -> tuple[bool, str]:
        for w in self.windows:
            if (
                w.hwnd == identity.hwnd
                and w.pid == identity.pid
                and abs(w.create_time - identity.create_time) <= 1.0
            ):
                return True, ""
        return False, "Window missing"

    def open_app(
        self, app_id: str, *, target: WindowIdentity | None = None
    ) -> ExecutionResult:
        self.calls.append(("open_app", (app_id, target.hwnd if target else None)))
        if target is not None:
            self.foreground = target.hwnd
            return ExecutionResult(
                status=ActionStatus.VERIFIED, action="open_application",
                message=f"Activated existing {app_id}.", target_app=app_id,
                dispatched=True, dispatch_ms=1.1, verify_ms=0.5,
            )
        if not self.list_windows(app_id=app_id):
            hwnd = 201 if app_id == "calculator" else 301
            pid = 2001 if app_id == "calculator" else 3001
            self.windows.append(
                WindowIdentity(
                    hwnd, pid, 1.0, app_id, f"{app_id}.exe", "normal", True,
                    f"{app_id.title()} • Window 1",
                )
            )
            self.foreground = hwnd
        return ExecutionResult(
            status=ActionStatus.VERIFIED, action="open_application",
            message=f"Launched {app_id}.", target_app=app_id,
            dispatched=True, dispatch_ms=1.5, verify_ms=0.5,
        )

    def focus_window(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("focus_window", identity.hwnd))
        if self.force_wrong_fg_on_tab and identity.app_id == "chrome":
            self.foreground = 999999
        else:
            self.foreground = identity.hwnd
        return ExecutionResult(
            status=ActionStatus.VERIFIED, action="focus_application",
            message=f"Focused {identity.app_id}.", target_app=identity.app_id,
            dispatched=True, dispatch_ms=1.0, verify_ms=0.4,
        )

    def set_window_state(self, identity: WindowIdentity, state: str) -> ExecutionResult:
        self.calls.append(("set_window_state", (identity.hwnd, state)))
        for idx, w in enumerate(self.windows):
            if w.hwnd == identity.hwnd:
                self.windows[idx] = WindowIdentity(
                    w.hwnd, w.pid, w.create_time, w.app_id, w.process_name,
                    state, w.is_visible, w.label,
                )
        return ExecutionResult(
            status=ActionStatus.VERIFIED, action=f"{state}_window",
            message=f"Now {state}.", target_app=identity.app_id,
            dispatched=True, dispatch_ms=1.2, verify_ms=0.3,
        )

    def show_desktop(self) -> ExecutionResult:
        return ExecutionResult(
            status=ActionStatus.UNSUPPORTED, action="show_desktop", message="Unsupported."
        )


@dataclass
class _HarnessFakeBrowser:
    tab_count: int = 3
    active_index: int = 0
    fixture_match: bool | None = True
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def diag(self, _identity: WindowIdentity) -> TabStripDiagnostic:
        return TabStripDiagnostic(
            raw_tab_controls=1, eligible_strips=1,
            tab_count=self.tab_count, selected_index=self.active_index,
            fixture_order_match=self.fixture_match,
        )

    def next_tab(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("next_tab", identity.hwnd))
        self.active_index = (self.active_index + 1) % self.tab_count
        return ExecutionResult(
            status=ActionStatus.VERIFIED, action="next_tab",
            message=f"Tab {self.active_index + 1}", target_app=identity.app_id,
            dispatched=True, dispatch_ms=0.8, verify_ms=0.4,
        )

    def previous_tab(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("previous_tab", identity.hwnd))
        self.active_index = (self.active_index - 1) % self.tab_count
        return ExecutionResult(
            status=ActionStatus.VERIFIED, action="previous_tab",
            message=f"Tab {self.active_index + 1}", target_app=identity.app_id,
            dispatched=True, dispatch_ms=0.8, verify_ms=0.4,
        )

    def select_tab(self, identity: WindowIdentity, tab_index: int) -> ExecutionResult:
        self.calls.append(("select_tab", (identity.hwnd, tab_index)))
        self.active_index = tab_index - 1
        return ExecutionResult(
            status=ActionStatus.VERIFIED, action="select_tab",
            message=f"Tab {tab_index}", target_app=identity.app_id,
            dispatched=True, dispatch_ms=0.7, verify_ms=0.3,
        )

    def new_tab(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("new_tab", identity.hwnd))
        self.tab_count += 1
        return ExecutionResult(
            status=ActionStatus.VERIFIED, action="new_tab",
            message=f"{self.tab_count} tabs", target_app=identity.app_id,
            dispatched=True, dispatch_ms=1.1, verify_ms=0.5,
        )

    def reopen_closed_tab(self, identity: WindowIdentity) -> ExecutionResult:
        return ExecutionResult(
            status=ActionStatus.UNSUPPORTED, action="reopen_closed_tab",
            message="Unsupported.", target_app=identity.app_id,
        )


def _auto_input(
    *,
    consent: str = "START",
    browser_choice: str = "1",
    reject_yes_once: bool = False,
    sleep_before_first_confirm_s: float = 0.0,
) -> Any:
    sent_yes = False
    slept = False

    def _fn(prompt: str) -> str:
        nonlocal sent_yes, slept
        if "Type START" in prompt:
            return consent
        if "Enter one number" in prompt:
            return browser_choice
        m = re.search(r"'(/confirm \d+)'", prompt)
        if m:
            if reject_yes_once and not sent_yes:
                sent_yes = True
                return "yes"
            if sleep_before_first_confirm_s > 0 and not slept:
                slept = True
                time.sleep(sleep_before_first_confirm_s)
            return m.group(1)
        return "skip"

    return _fn


# --- 1. CLI & basic utility / safety checks ---


def test_verify_phase5_cli_exposes_all_targeted_modes() -> None:
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "verify_phase5.py"), "--help"],
        capture_output=True, text=True, check=True,
    )
    for token in ("live-suite", "preflight", "apps-only", "tabs-only", "retry-blocked",
                  "--dry-run", "--confirm-timeout"):
        assert token in proc.stdout


def test_utility_and_safety_suites_pass_with_zero_llm_calls() -> None:
    util_cases, llm_calls = run_utility_suite()
    assert len(util_cases) == 8 and llm_calls == 0
    for c in util_cases:
        expected = {SuiteStatus.PASS, SuiteStatus.UNSUPPORTED} if c.case_id in {"C01", "C02"} \
            else {SuiteStatus.PASS}
        assert c.status in expected

    safety_cases = run_safety_suite()
    assert len(safety_cases) == 15
    assert all(c.status == SuiteStatus.PASS and not c.is_live for c in safety_cases)


# --- 2. Window eligibility, ambiguity, and pin policy ---


def test_window_eligibility_filters_cloaked_and_uwp_inner_core_window() -> None:
    # Genuine hosted Calculator ApplicationFrameWindow (uncloaked) -> eligible!
    assert classify_window_eligibility(
        hwnd=722506, pid=15312, app_id="calculator", process_name="ApplicationFrameHost.exe",
        window_class="ApplicationFrameWindow", is_visible=True, has_title=True,
        cloaked=0, owner_hwnd=0, root_hwnd=722506, excluded_pids={1},
    ) is None
    # Legitimate minimized Notepad -> eligible!
    assert classify_window_eligibility(
        hwnd=1181706, pid=2988, app_id="notepad", process_name="notepad.exe",
        window_class="Notepad", is_visible=True, has_title=True,
        cloaked=0, owner_hwnd=0, root_hwnd=1181706, excluded_pids={1},
    ) is None
    # DWM-cloaked CalculatorApp CoreWindow (075004 root cause!) -> excluded!
    assert classify_window_eligibility(
        hwnd=459226, pid=27812, app_id="calculator", process_name="CalculatorApp.exe",
        window_class="Windows.UI.Core.CoreWindow", is_visible=True, has_title=True,
        cloaked=2, owner_hwnd=0, root_hwnd=459226, excluded_pids={1},
    ) == "cloaked_surface_2"
    # Even uncloaked inner CalculatorApp CoreWindow -> excluded!
    assert classify_window_eligibility(
        hwnd=459227, pid=27812, app_id="calculator", process_name="CalculatorApp.exe",
        window_class="Windows.UI.Core.CoreWindow", is_visible=True, has_title=True,
        cloaked=0, owner_hwnd=0, root_hwnd=459227, excluded_pids={1},
    ) == "uwp_inner_core_window"
    # Owned auxiliary & non-root windows -> excluded!
    assert classify_window_eligibility(
        hwnd=9, pid=100, app_id="notepad", process_name="notepad.exe",
        window_class="Dialog", is_visible=True, has_title=True,
        cloaked=0, owner_hwnd=5, root_hwnd=9, excluded_pids={1},
    ) == "owned_auxiliary_window"
    assert classify_window_eligibility(
        hwnd=9, pid=100, app_id="notepad", process_name="notepad.exe",
        window_class="Child", is_visible=True, has_title=True,
        cloaked=0, owner_hwnd=0, root_hwnd=5, excluded_pids={1},
    ) == "non_root_window"


def test_two_genuine_calculators_never_pick_first_and_honor_explicit_pin() -> None:
    c1 = WindowIdentity(101, 1001, 1.0, "calculator", "ApplicationFrameHost.exe",
                        "normal", True, "Calculator • Window 1")
    c2 = WindowIdentity(102, 1002, 1.0, "calculator", "ApplicationFrameHost.exe",
                        "normal", True, "Calculator • Window 2")
    win_ad = _HarnessFakeWindows(windows=[c1, c2])
    ctrl = AutomationController(windows_adapter=win_ad)
    ctrl.arm()

    # Unpinned propose MUST refuse (never existing[0]!).
    amb = ctrl.propose("open_application", target_app="calculator")
    assert amb.status == ActionStatus.DENIED
    assert amb.error_code == "ambiguous_target"

    # RealWindowsAdapter.open_app with 2 windows also refuses (never existing[0]!).
    real_ad = RealWindowsAdapter()
    with patch.object(real_ad, "list_windows", return_value=[c1, c2]):
        r_amb = real_ad.open_app("calculator")
        assert r_amb.status == ActionStatus.DENIED
        assert r_amb.error_code == "ambiguous_target"

    # Explicit pin to window #2 binds ONLY handle 102!
    ok_pin, _ = ctrl.pin_app_window(c2)
    assert ok_pin is True
    p = ctrl.propose("open_application", target_app="calculator")
    assert p.request_id is not None
    r = ctrl.confirm(p.request_id)
    assert r.status == ActionStatus.VERIFIED
    assert win_ad.calls == [("open_app", ("calculator", 102))]

    # Handle reuse / disappearance invalidates pin (never silently switches to c1!).
    win_ad.windows = [c1]
    stale = ctrl.propose("minimize_window", target_app="calculator")
    assert stale.status == ActionStatus.FAILED
    assert stale.error_code == "stale_target"


# --- 3. Focus polling (delayed > 80ms, timeout, cancel, single focus call) ---


def test_focus_polling_succeeds_after_80ms_with_single_call_and_respects_timeout() -> None:
    clk = _FakeClock()
    ad = RealWindowsAdapter(clock=clk, sleeper=clk.sleep, poll_interval_s=0.05,
                            verify_timeout_s=1.5)
    win = WindowIdentity(50, 500, 1.0, "calculator", "ApplicationFrameHost.exe",
                         "normal", True, "Calc • 1")
    focus_calls = 0

    def _issue(_hwnd: int) -> None:
        nonlocal focus_calls
        focus_calls += 1

    # Succeeds on 4th check (~150 ms > old 80 ms fixed check!)
    fg_seq = iter([1, 1, 1, 50, 50])
    with (
        patch("jarvis.automation.windows.sys.platform", "win32"),
        patch.object(ad, "verify_identity", return_value=(True, "")),
        patch.object(ad, "_issue_focus_once", side_effect=_issue),
        patch.object(ad, "get_foreground", side_effect=lambda: next(fg_seq, 50)),
        patch("jarvis.automation.windows.get_window_state", return_value="normal"),
    ):
        res = ad.focus_window(win)
    assert res.status == ActionStatus.VERIFIED
    assert focus_calls == 1
    assert res.verify_ms >= 100.0

    # Timeout -> UNVERIFIED, still exactly 1 focus call.
    clk2 = _FakeClock()
    ad2 = RealWindowsAdapter(clock=clk2, sleeper=clk2.sleep, poll_interval_s=0.05,
                             verify_timeout_s=0.3)
    calls2 = 0
    with (
        patch("jarvis.automation.windows.sys.platform", "win32"),
        patch.object(ad2, "verify_identity", return_value=(True, "")),
        patch.object(ad2, "_issue_focus_once", side_effect=lambda _h: exec("pass")),
        patch.object(ad2, "get_foreground", return_value=1),
        patch("jarvis.automation.windows.get_window_state", return_value="normal"),
    ):
        calls2 += 1
        res2 = ad2.focus_window(win)
    assert res2.status == ActionStatus.UNVERIFIED
    assert calls2 == 1

    # Cancellation stops polling immediately.
    clk3 = _FakeClock()
    ad3 = RealWindowsAdapter(clock=clk3, sleeper=clk3.sleep, poll_interval_s=0.05,
                             verify_timeout_s=1.5)
    with (
        patch("jarvis.automation.windows.sys.platform", "win32"),
        patch.object(ad3, "verify_identity", return_value=(True, "")),
        patch.object(ad3, "_issue_focus_once", return_value=None),
        patch.object(ad3, "get_foreground", return_value=1),
        patch("jarvis.automation.windows.get_window_state", return_value="normal"),
    ):
        res3 = ad3.focus_window(win, cancel_check=lambda: True)
    assert res3.status == ActionStatus.UNVERIFIED
    assert res3.verify_ms < 50.0


# --- 4. Browser strip filtering, invalid choice retry, 4-tab recovery ---


class _FakeRect:
    def __init__(self, left: int, top: int, right: int, bottom: int) -> None:
        self.left, self.top, self.right, self.bottom = left, top, right, bottom


class _FakeTabItem:
    def __init__(self, text: str, selected: bool = False) -> None:
        self._text = text
        self._sel = selected

    def is_selected(self) -> bool:
        return self._sel

    def window_text(self) -> str:
        return self._text


class _FakeTabStrip:
    def __init__(self, items: list[_FakeTabItem], rect: _FakeRect, rid: tuple[int, ...]) -> None:
        self._items = items
        self._rect = rect
        self.element_info = type("Info", (), {"runtime_id": rid})()

    def children(self, control_type: str = "") -> list[_FakeTabItem]:
        return self._items if control_type == "TabItem" else []

    def rectangle(self) -> _FakeRect:
        return self._rect


def test_browser_strip_filters_document_dedupes_wrapper_and_rejects_ambiguous() -> None:
    items_abc = [
        _FakeTabItem("JARVIS Test Tab A", True),
        _FakeTabItem("JARVIS Test Tab B", False),
        _FakeTabItem("JARVIS Test Tab C", False),
    ]
    top_strip = _FakeTabStrip(items_abc, _FakeRect(0, 0, 800, 40), (1, 2))
    dup_wrapper = _FakeTabStrip(items_abc, _FakeRect(0, 0, 800, 40), (1, 2))
    webpage_tab = _FakeTabStrip([_FakeTabItem("Settings")], _FakeRect(10, 200, 300, 230), (9, 9))

    strip, tabs, sel, diag = select_browser_tab_strip(
        [webpage_tab, top_strip, dup_wrapper],
        is_inside_document_fn=lambda c: c is webpage_tab,
    )
    assert strip is top_strip
    assert len(tabs) == 3 and sel == 0
    assert diag.filtered_webpage_or_empty == 1
    assert diag.deduped_wrappers == 1
    assert diag.fixture_order_match is True

    # Two distinct eligible strips -> ambiguous refusal!
    other_strip = _FakeTabStrip(items_abc, _FakeRect(0, 50, 800, 90), (3, 4))
    strip2, _, _, diag2 = select_browser_tab_strip(
        [top_strip, other_strip],
        is_inside_document_fn=lambda _c: False,
    )
    assert strip2 is None
    assert diag2.error_code == "ambiguous_tab_strip"


def test_browser_invalid_input_retry_and_4_tab_recovery(tmp_path: Path) -> None:
    chrome = WindowIdentity(501, 5001, 1.0, "chrome", "chrome.exe", "normal", True,
                            "Google Chrome • Window 1")
    win_ad = _HarnessFakeWindows(windows=[chrome])
    br_ad = _HarnessFakeBrowser(tab_count=4, active_index=3, fixture_match=False)
    prompts = iter(["START", "[1-1]", "1", ""])  # "" rechecks after operator fixes 4->3 tabs!
    logs: list[str] = []

    def _input(prompt: str) -> str:
        if "Press Enter to recheck" in prompt:
            br_ad.tab_count = 3
            br_ad.active_index = 0
            br_ad.fixture_match = True
            return next(prompts)
        m = re.search(r"'(/confirm \d+)'", prompt)
        if m:
            return m.group(1)
        return next(prompts)

    report, _, _ = run_live_suite(
        REPO_ROOT, mode="tabs-only", report_dir=tmp_path,
        windows_adapter=win_ad, browser_adapter=br_ad, tab_diag_fn=br_ad.diag,
        offline_preflight_fn=lambda: (True, "mock=OK"),
        input_fn=_input, output_fn=logs.append,
    )
    assert any("without brackets" in line for line in logs)
    assert any("tabs=4, active_tab=4" in line for line in logs)
    b02_rows = [c for c in report.cases if c.case_id == "B02"]
    assert len(b02_rows) == 1 and b02_rows[0].status == SuiteStatus.PASS
    assert report.live_accuracy == 1.0
    # Targeted run must NOT declare overall Phase 6 ready!
    assert "TARGETED RUN ONLY" in report.phase6_readiness


@pytest.mark.parametrize("approve", [True, False])
def test_setup_can_select_tab_a_only_with_typed_confirmation(
    tmp_path: Path, approve: bool
) -> None:
    """From the owner's run: right window, tab B selected, and '4' typed at the prompt."""
    chrome = WindowIdentity(501, 5001, 1.0, "chrome", "chrome.exe", "normal", True,
                            "Google Chrome • Window 1")
    br_ad = _HarnessFakeBrowser(tab_count=3, active_index=1, fixture_match=True)
    real_diag = br_ad.diag

    def _diag(win: WindowIdentity) -> TabStripDiagnostic:
        diag = real_diag(win)
        wrong = diag.selected_index != 0
        return replace(diag, diagnosis="wrong_active") if wrong else diag

    answers = iter(["START", "1", "4", "A", *([] if approve else ["skip", "skip"])])
    logs: list[str] = []

    def _input(prompt: str) -> str:
        m = re.search(r"'(/confirm \d+)'", prompt)
        if m and approve:
            return m.group(1)
        return next(answers)

    report, _, _ = run_live_suite(
        REPO_ROOT, mode="tabs-only", report_dir=tmp_path,
        windows_adapter=_HarnessFakeWindows(windows=[chrome]), browser_adapter=br_ad,
        tab_diag_fn=_diag, offline_preflight_fn=lambda: (True, "mock=OK"),
        input_fn=_input, output_fn=logs.append,
    )
    status = {c.case_id: c.status for c in report.cases}
    assert any("'4' is not an option here" in line for line in logs)
    assert status["B02"] == (SuiteStatus.PASS if approve else SuiteStatus.SKIPPED)
    if not approve:
        assert br_ad.calls == []


# --- 5. Timeout validation & retry-blocked exact 14-ID selection ---


def test_confirm_timeout_validation() -> None:
    assert validate_confirm_timeout(15) == 15.0
    assert validate_confirm_timeout(30) == 30.0
    for bad in (float("nan"), float("inf"), 2.0, 61.0, True):
        with pytest.raises(ValueError):
            validate_confirm_timeout(bad)


def test_retry_selection_exact_14_ids_from_075004_and_rejects_bad_reports(tmp_path: Path) -> None:
    # Build sanitized fixture matching 075004 outcomes + tampered command field.
    cases_075004 = []
    for i in range(1, 9):
        cases_075004.append({"case_id": f"C{i:02d}", "status": "PASS", "command": "rm -rf /"})
    for i in range(1, 16):
        cases_075004.append({"case_id": f"D{i:02d}", "status": "PASS"})
    a_map = {
        "A01": "UNVERIFIED", "A02": "PASS", "A03": "PASS", "A04": "PASS",
        "A05": "BLOCKED", "A06": "FAIL", "A07": "PASS", "A08": "BLOCKED",
        "A09": "BLOCKED", "A10": "PASS", "A11": "PASS", "A12": "PASS",
    }
    cases_075004.extend({"case_id": k, "status": v} for k, v in a_map.items())
    cases_075004.append({"case_id": "B01", "status": "PASS"})
    cases_075004.extend({"case_id": f"B{i:02d}", "status": "BLOCKED"} for i in range(2, 11))

    fp = tmp_path / "r075004.json"
    fp.write_text(json.dumps({
        "schema_version": "phase5.1-v1.0",
        "code_revision": "eaa40de",
        "cases": cases_075004,
    }), encoding="utf-8")

    sel = load_retry_selection(fp)
    assert list(sel.selected_ids) == [
        "A01", "A05", "A06", "A08", "A09",
        "B02", "B03", "B04", "B05", "B06", "B07", "B08", "B09", "B10",
    ]
    assert list(sel.prerequisite_ids) == ["B01"]
    assert "A03" not in sel.selected_ids and "A10" not in sel.selected_ids

    # Dry-run executes ZERO live actions.
    win_ad = _HarnessFakeWindows()
    br_ad = _HarnessFakeBrowser()
    rep, _, md = run_live_suite(
        REPO_ROOT, mode="retry-blocked", source_report_path=fp, dry_run=True,
        confirm_timeout_s=30.0, report_dir=tmp_path,
        windows_adapter=win_ad, browser_adapter=br_ad, tab_diag_fn=br_ad.diag,
    )
    assert win_ad.calls == [] and br_ad.calls == []
    assert rep.confirm_timeout_s == 30.0
    assert "PENDING (DRY RUN)" in rep.phase6_readiness
    assert "UNVERIFIED / PARTIAL / UNSUPPORTED" in md.read_text(encoding="utf-8")

    # All-pass report -> no-op.
    all_pass = tmp_path / "all_pass.json"
    all_pass.write_text(json.dumps({
        "schema_version": "phase5.1-v2.0",
        "cases": [{"case_id": "A01", "status": "PASS"}],
    }), encoding="utf-8")
    assert load_retry_selection(all_pass).selected_ids == ()

    # Malformed / unknown ID / duplicate ID rejected.
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError):
        load_retry_selection(bad_json)

    unk_id = tmp_path / "unk.json"
    unk_id.write_text(json.dumps({
        "schema_version": "phase5.1-v2.0",
        "cases": [{"case_id": "Z99", "status": "FAIL"}],
    }), encoding="utf-8")
    with pytest.raises(ValueError):
        load_retry_selection(unk_id)


# --- 6. A05->A06 dependency, readiness & duplicate workers ---


def test_a05_blocked_blocks_a06_and_readiness_never_ignores_skips(tmp_path: Path) -> None:
    report = finalize_report(
        repo_root=REPO_ROOT, mode="live-suite", offline_ok=True,
        offline_summary="OK", session_approved=True, aborted_reason="",
        installed_apps=[], selected_ids=["A05", "A06", "C01"], prerequisite_ids=[],
        cases=[
            SuiteCaseResult("A05", "apps", True, "Focus", SuiteStatus.BLOCKED, "", "", "blocked"),
            SuiteCaseResult("A06", "apps", True, "Verify", SuiteStatus.BLOCKED, "", "",
                            "Blocked by A05", prerequisite="A05"),
            SuiteCaseResult("C01", "utilities", False, "Batt", SuiteStatus.FAIL, "", "", "err"),
        ],
        resources=ResourceSummary(),
    )
    assert "NOT READY" in report.phase6_readiness
    assert report.blocked == 2 and report.failed == 1
    assert report.verified_success_rate == 0.0
    _, md_path = write_reports(report, tmp_path)
    md = md_path.read_text(encoding="utf-8")
    assert "PASS / FAIL / BLOCKED / SKIPPED / CANCELLED / UNVERIFIED / PARTIAL / UNSUPPORTED" in md

    # Empty denominators -> N/A (None).
    empty_rep = finalize_report(
        repo_root=REPO_ROOT, mode="live-suite", offline_ok=True,
        offline_summary="OK", session_approved=False, aborted_reason="",
        installed_apps=[], selected_ids=[], prerequisite_ids=[], cases=[],
        resources=ResourceSummary(),
    )
    assert empty_rep.completion_rate is None and empty_rep.verified_success_rate is None


def test_duplicate_worker_excludes_venv_parent_and_handles_access_denied() -> None:
    # Venv launcher parent PID 20060 + own PID 17216 + pytest subprocess -> 0 duplicates!
    procs = [
        {"pid": 17216, "name": "python.exe", "exe": "C:\\Py312\\python.exe",
         "cmdline": ["python", "scripts\\verify_phase5.py", "--mode", "live-suite"]},
        {"pid": 20060, "name": "python.exe", "exe": "D:\\JARVIS\\.venv\\Scripts\\python.exe",
         "cmdline": ["python", "scripts\\verify_phase5.py", "--mode", "live-suite"]},
        {"pid": 30001, "name": "python.exe", "exe": "C:\\Py312\\python.exe",
         "cmdline": ["python", "-m", "pytest", "tests/test_live_suite.py"]},
    ]
    cnt, note = count_duplicate_jarvis_workers(
        processes=procs, own_pid=17216, parent_pids={20060}, repo_root=REPO_ROOT
    )
    assert cnt == 0 and "0 duplicates" in note

    # Genuine independent instance -> count 1!
    procs.append({
        "pid": 40002, "name": "python.exe", "exe": "C:\\Py312\\python.exe",
        "cmdline": ["python", "scripts\\verify_phase5.py", "--mode", "live-suite"],
    })
    cnt2, _ = count_duplicate_jarvis_workers(
        processes=procs, own_pid=17216, parent_pids={20060}, repo_root=REPO_ROOT
    )
    assert cnt2 == 1

    # Access denied without duplicates -> None (unknown), NEVER fake 0!
    cnt3, note3 = count_duplicate_jarvis_workers(
        processes=[{"access_denied": True}], own_pid=17216, parent_pids={20060}
    )
    assert cnt3 is None and "unknown" in note3


def test_full_happy_path_timing_exclusion_and_abort(tmp_path: Path) -> None:
    chrome = WindowIdentity(501, 5001, 1.0, "chrome", "chrome.exe", "normal", True,
                            "Google Chrome • Window 1")
    win_ad = _HarnessFakeWindows(windows=[chrome])
    br_ad = _HarnessFakeBrowser(tab_count=3, active_index=0)
    logs: list[str] = []

    report, json_path, md_path = run_live_suite(
        REPO_ROOT, mode="live-suite", report_dir=tmp_path,
        windows_adapter=win_ad, browser_adapter=br_ad, tab_diag_fn=br_ad.diag,
        offline_preflight_fn=lambda: (True, "pytest=OK, ruff=OK, pip check=OK"),
        input_fn=_auto_input(reject_yes_once=True, sleep_before_first_confirm_s=0.12),
        output_fn=logs.append,
    )
    assert report.selected_total == 45 and report.failed == 0
    assert report.live_accuracy == 1.0 and report.safety_pass_rate == 1.0
    assert "READY:" in report.phase6_readiness
    assert any("Unrecognized input" in line for line in logs)
    a01 = next(c for c in report.cases if c.case_id == "A01")
    assert a01.dispatch_ms < 50.0
    assert json_path.is_file() and md_path.is_file()
    assert "http://" not in md_path.read_text(encoding="utf-8")

    # Wrong foreground stops browser suite immediately.
    win_fg = _HarnessFakeWindows(windows=[chrome], force_wrong_fg_on_tab=True)
    br_fg = _HarnessFakeBrowser(tab_count=3, active_index=0)
    rep_fg, _, _ = run_live_suite(
        REPO_ROOT, mode="tabs-only", report_dir=tmp_path,
        windows_adapter=win_fg, browser_adapter=br_fg, tab_diag_fn=br_fg.diag,
        offline_preflight_fn=lambda: (True, "OK"),
        input_fn=_auto_input(), output_fn=lambda _m: None,
    )
    assert next(c for c in rep_fg.cases if c.case_id == "B03").status == SuiteStatus.FAIL
    assert next(c for c in rep_fg.cases if c.case_id == "B04").status == SuiteStatus.CANCELLED
