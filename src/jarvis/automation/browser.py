"""Target-specific Chromium browser tab inspection and operations via UI Automation.

Privacy & safety invariants:
- Inspects browser chrome (`TabItem` controls) ONLY — never reads page content,
  URLs, cookies, history, or attaches a debugging port.
- Excludes webpage `Document`-hosted tab widgets and deduplicates accessibility wrappers.
- Rejects ambiguous multiple top-level tab strips instead of blindly picking `tab_controls[0]`.
- Rechecks foreground focus before any mutation and never sends a second shortcut on delay.
- Fixture marker classification runs strictly in memory at ANY tab count and exposes
  only anonymous labels (`A`, `B`, `C`, `OTHER`, `UNREADABLE`) — never private titles.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from jarvis.automation.catalog import APPROVED_APP_SPECS, SUPPORTED_BROWSER_IDS
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import WindowIdentity, get_foreground_hwnd, verify_window_identity

_FIXTURE_LABELS: tuple[tuple[str, str], ...] = (
    ("A", "jarvis test tab a"),
    ("B", "jarvis test tab b"),
    ("C", "jarvis test tab c"),
)


class BrowserAdapterProtocol(Protocol):
    def next_tab(self, identity: WindowIdentity) -> ExecutionResult: ...
    def previous_tab(self, identity: WindowIdentity) -> ExecutionResult: ...
    def select_tab(self, identity: WindowIdentity, tab_index: int) -> ExecutionResult: ...
    def new_tab(self, identity: WindowIdentity) -> ExecutionResult: ...
    def reopen_closed_tab(self, identity: WindowIdentity) -> ExecutionResult: ...


@dataclass(frozen=True)
class TabStripDiagnostic:
    """Privacy-safe diagnostic readout of a browser window's UIA tab strip."""

    raw_tab_controls: int = 0
    filtered_webpage_or_empty: int = 0
    deduped_wrappers: int = 0
    eligible_strips: int = 0
    raw_tab_items: int = 0
    eligible_tab_items: int = 0
    tab_count: int = 0
    selected_index: int | None = None
    marker_classification: tuple[str, ...] = ()
    extra_positions: tuple[int, ...] = ()  # 1-based positions classified OTHER/UNREADABLE
    fixture_order_match: bool | None = None
    diagnosis: str = "ok"
    # ok | wrong_count | wrong_order | wrong_active | unreadable_labels
    #    | ambiguous_strip | not_found
    error: str = ""
    error_code: str = ""


def classify_tab_markers(
    items: list[Any],
) -> tuple[tuple[str, ...], tuple[int, ...], bool | None, str]:
    """Classify tab labels strictly in memory as ('A'|'B'|'C'|'OTHER'|'UNREADABLE').

    Works at ANY tab count (e.g., tabs=4 -> ('OTHER','A','B','C'), extra_positions=(1,)).
    Never returns, logs, or stores any raw tab title or URL.
    """
    classes: list[str] = []
    extra_pos: list[int] = []
    unreadable_count = 0
    for idx, item in enumerate(items, start=1):
        try:
            raw_text = item.window_text()
            if not isinstance(raw_text, str):
                classes.append("UNREADABLE")
                extra_pos.append(idx)
                unreadable_count += 1
                continue
            low = raw_text.strip().lower()
        except Exception:
            classes.append("UNREADABLE")
            extra_pos.append(idx)
            unreadable_count += 1
            continue
        if not low:
            classes.append("UNREADABLE")
            extra_pos.append(idx)
            unreadable_count += 1
            continue
        matched = "OTHER"
        for code, needle in _FIXTURE_LABELS:
            if needle in low:
                matched = code
                break
        classes.append(matched)
        if matched == "OTHER":
            extra_pos.append(idx)

    cls_tuple = tuple(classes)
    ext_tuple = tuple(extra_pos)
    if items and unreadable_count == len(items):
        return cls_tuple, ext_tuple, None, "unreadable_labels"
    if len(items) == 3 and cls_tuple == ("A", "B", "C"):
        return cls_tuple, (), True, "ok"
    if len(items) == 3 and set(cls_tuple) == {"A", "B", "C"}:
        return cls_tuple, (), False, "wrong_order"
    if len(items) != 3:
        return cls_tuple, ext_tuple, False, "wrong_count"
    return cls_tuple, ext_tuple, False, "wrong_order"


def _dedupe_tab_items(items: list[Any]) -> list[Any]:
    """Remove duplicate wrapper references pointing to the same UIA TabItem element."""
    seen: set[tuple[Any, ...]] = set()
    unique: list[Any] = []
    for item in items:
        key: tuple[Any, ...]
        try:
            rid = tuple(getattr(item.element_info, "runtime_id", ()) or ())
            if rid:
                key = ("rid", rid)
            else:
                r = item.rectangle()
                key = ("rect", int(r.left), int(r.top), int(r.right), int(r.bottom))
        except Exception:
            key = ("obj", id(item))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _is_inside_document(ctrl: Any) -> bool:
    """Return True if a UIA Tab control sits inside a webpage Document container."""
    node = ctrl
    for _ in range(10):
        try:
            parent = node.parent()
        except Exception:
            break
        if parent is None:
            break
        try:
            ctype = getattr(parent.element_info, "control_type", "")
            if str(ctype).lower() == "document":
                return True
        except Exception:
            pass
        node = parent
    return False


def _strip_signature(ctrl: Any, tab_count: int) -> tuple[Any, ...]:
    try:
        rid = tuple(getattr(ctrl.element_info, "runtime_id", ()) or ())
        if rid:
            return ("rid", rid)
    except Exception:
        pass
    try:
        r = ctrl.rectangle()
        return ("rect", int(r.left), int(r.top), int(r.right), int(r.bottom), tab_count)
    except Exception:
        return ("obj", id(ctrl), tab_count)


def select_browser_tab_strip(
    tab_controls: list[Any],
    *,
    is_inside_document_fn: Callable[[Any], bool] = _is_inside_document,
) -> tuple[Any | None, list[Any], int | None, TabStripDiagnostic]:
    """Pure strip-selection policy usable by both real UIA and offline unit tests."""
    raw_count = len(tab_controls)
    filtered = 0
    deduped = 0
    seen_sigs: set[tuple[Any, ...]] = set()
    candidates: list[tuple[Any, list[Any], int]] = []

    for ctrl in tab_controls:
        try:
            if is_inside_document_fn(ctrl):
                filtered += 1
                continue
            raw_items = list(ctrl.children(control_type="TabItem"))
        except Exception:
            filtered += 1
            continue
        if not raw_items:
            filtered += 1
            continue
        unique_items = _dedupe_tab_items(raw_items)
        sig = _strip_signature(ctrl, len(unique_items))
        if sig in seen_sigs:
            deduped += 1
            continue
        seen_sigs.add(sig)
        candidates.append((ctrl, unique_items, len(raw_items)))

    if not candidates:
        return (
            None,
            [],
            None,
            TabStripDiagnostic(
                raw_tab_controls=raw_count,
                filtered_webpage_or_empty=filtered,
                deduped_wrappers=deduped,
                eligible_strips=0,
                diagnosis="not_found",
                error="Browser tab strip could not be located via UI Automation.",
                error_code="tab_strip_not_found",
            ),
        )

    if len(candidates) > 1:
        return (
            None,
            [],
            None,
            TabStripDiagnostic(
                raw_tab_controls=raw_count,
                filtered_webpage_or_empty=filtered,
                deduped_wrappers=deduped,
                eligible_strips=len(candidates),
                diagnosis="ambiguous_strip",
                error=(
                    f"Ambiguous browser tab strip ({len(candidates)} eligible controls found); "
                    "refusing to guess."
                ),
                error_code="ambiguous_tab_strip",
            ),
        )

    strip_ctrl, tabs, raw_tab_items = candidates[0]
    selected_idx: int | None = None
    for idx, item in enumerate(tabs):
        try:
            if item.is_selected():
                selected_idx = idx
                break
        except Exception:
            continue

    marker_cls, extra_pos, fixture_match, diagnosis = classify_tab_markers(tabs)
    if diagnosis == "ok" and selected_idx != 0:
        diagnosis = "wrong_active"

    diag = TabStripDiagnostic(
        raw_tab_controls=raw_count,
        filtered_webpage_or_empty=filtered,
        deduped_wrappers=deduped,
        eligible_strips=1,
        raw_tab_items=raw_tab_items,
        eligible_tab_items=len(tabs),
        tab_count=len(tabs),
        selected_index=selected_idx,
        marker_classification=marker_cls,
        extra_positions=extra_pos,
        fixture_order_match=fixture_match,
        diagnosis=diagnosis,
    )
    return strip_ctrl, tabs, selected_idx, diag


def _inspect_browser_tabs_uia(hwnd: int) -> tuple[list[Any], int | None, str, TabStripDiagnostic]:
    """Locate the browser window's single unambiguous top-level TabItem list via UIA."""
    try:
        from pywinauto import Application
    except ImportError as exc:
        msg = f"pywinauto is not installed: {exc}"
        return [], None, msg, TabStripDiagnostic(
            diagnosis="not_found", error=msg, error_code="dependency_missing"
        )

    try:
        app = Application(backend="uia").connect(handle=hwnd)
        win = app.window(handle=hwnd)
        tab_controls = list(win.descendants(control_type="Tab"))
        _, tabs, selected_idx, diag = select_browser_tab_strip(tab_controls)
        return tabs, selected_idx, diag.error, diag
    except Exception as exc:
        msg = f"UI Automation inspection failed: {exc}"
        return [], None, msg, TabStripDiagnostic(
            diagnosis="not_found", error=msg, error_code="uia_failed"
        )


def diagnose_browser_tab_strip(identity: WindowIdentity) -> TabStripDiagnostic:
    """Return privacy-safe UIA tab-strip diagnostics for the selected browser window."""
    if identity.app_id not in SUPPORTED_BROWSER_IDS:
        return TabStripDiagnostic(
            diagnosis="not_found",
            error=f"'{identity.app_id}' is not a supported browser target.",
            error_code="unsupported_browser",
        )
    ok, err = verify_window_identity(identity)
    if not ok:
        return TabStripDiagnostic(diagnosis="not_found", error=err, error_code="stale_target")
    _, _, _, diag = _inspect_browser_tabs_uia(identity.hwnd)
    return diag


def inspect_browser_tab_state(identity: WindowIdentity) -> tuple[int, int | None, str]:
    """Return privacy-safe (tab_count, selected_index_0based, error) without titles or URLs."""
    diag = diagnose_browser_tab_strip(identity)
    if diag.error:
        return 0, None, diag.error
    return diag.tab_count, diag.selected_index, ""


class RealBrowserAdapter:
    """Supervised Chromium browser tab adapter (Chrome / Edge)."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        poll_interval_s: float = 0.05,
        verify_timeout_s: float = 4.0,  # One UIA read has taken 1.8 s on this laptop.
    ) -> None:
        self._clock = clock
        self._sleeper = sleeper
        self._poll_interval_s = max(0.01, float(poll_interval_s))
        self._verify_timeout_s = max(0.05, float(verify_timeout_s))

    def _validate_browser(self, identity: WindowIdentity) -> tuple[bool, str]:
        if identity.app_id not in SUPPORTED_BROWSER_IDS:
            return False, f"'{identity.app_id}' is not a supported browser target."
        return verify_window_identity(identity)

    def _check_foreground(self, identity: WindowIdentity) -> tuple[bool, str]:
        fg = get_foreground_hwnd()
        if fg != identity.hwnd:
            return False, "Target browser is not foreground; refusing to dispatch tab action."
        return True, ""

    def _poll_tabs(
        self,
        hwnd: int,
        predicate: Callable[[list[Any], int | None], bool],
    ) -> tuple[list[Any], int | None, bool, float]:
        t0 = self._clock()
        deadline = t0 + self._verify_timeout_s
        last_tabs: list[Any] = []
        last_sel: int | None = None
        while True:
            tabs, sel, _, _ = _inspect_browser_tabs_uia(hwnd)
            last_tabs, last_sel = tabs, sel
            if predicate(tabs, sel):
                return tabs, sel, True, round((self._clock() - t0) * 1000.0, 2)
            remaining = deadline - self._clock()
            if remaining <= 0:
                return last_tabs, last_sel, False, round((self._clock() - t0) * 1000.0, 2)
            self._sleeper(min(self._poll_interval_s, remaining))

    def _select_by_index(
        self,
        identity: WindowIdentity,
        target_idx: int,
        *,
        action: str,
        tabs: list[Any],
    ) -> ExecutionResult:
        display = APPROVED_APP_SPECS[identity.app_id].display_name
        fg_ok, fg_err = self._check_foreground(identity)
        if not fg_ok:
            return ExecutionResult(
                status=ActionStatus.FAILED, action=action, message=fg_err,
                target_app=identity.app_id, error_code="wrong_foreground",
            )
        t0 = self._clock()
        try:
            tabs[target_idx].select()
        except Exception as exc:
            return ExecutionResult(
                status=ActionStatus.FAILED, action=action,
                message=f"Could not select tab {target_idx + 1} in {display}: {exc}",
                target_app=identity.app_id, dispatched=True,
                dispatch_ms=round((self._clock() - t0) * 1000.0, 2),
            )
        dispatch_ms = round((self._clock() - t0) * 1000.0, 2)
        verify_tabs, _, matched, verify_ms = self._poll_tabs(
            identity.hwnd, lambda vt, sel: bool(vt) and sel == target_idx
        )
        if matched:
            return ExecutionResult(
                status=ActionStatus.VERIFIED, action=action,
                message=f"Switched to tab {target_idx + 1} of {len(verify_tabs)} in {display}.",
                target_app=identity.app_id, dispatched=True,
                dispatch_ms=dispatch_ms, verify_ms=verify_ms,
            )
        return ExecutionResult(
            status=ActionStatus.UNVERIFIED, action=action,
            message=(
                f"I brought {display} forward, but I couldn't verify which tab is active "
                f"within {self._verify_timeout_s:.1f}s. I didn't send another shortcut."
            ),
            target_app=identity.app_id, dispatched=True,
            dispatch_ms=dispatch_ms, verify_ms=verify_ms,
        )

    def _adjacent_tab(self, identity: WindowIdentity, delta: int, action: str) -> ExecutionResult:
        ok, err = self._validate_browser(identity)
        if not ok:
            return ExecutionResult(
                status=ActionStatus.FAILED, action=action, message=err,
                target_app=identity.app_id, error_code="stale_target",
            )
        tabs, current_idx, ui_err, diag = _inspect_browser_tabs_uia(identity.hwnd)
        if ui_err:
            return ExecutionResult(
                status=ActionStatus.UNVERIFIED, action=action,
                message=f"{ui_err} No shortcut was sent.",
                target_app=identity.app_id, error_code=diag.error_code,
            )
        if len(tabs) <= 1:
            return ExecutionResult(
                status=ActionStatus.ALREADY_SATISFIED, action=action,
                message="Only one tab is open; no tab change made.",
                target_app=identity.app_id,
            )
        if current_idx is None:
            return ExecutionResult(
                status=ActionStatus.UNVERIFIED, action=action,
                message="Could not determine the active tab; no action dispatched.",
                target_app=identity.app_id,
            )
        target_idx = (current_idx + delta) % len(tabs)
        return self._select_by_index(identity, target_idx, action=action, tabs=tabs)

    def next_tab(self, identity: WindowIdentity) -> ExecutionResult:
        return self._adjacent_tab(identity, 1, "next_tab")

    def previous_tab(self, identity: WindowIdentity) -> ExecutionResult:
        return self._adjacent_tab(identity, -1, "previous_tab")

    def select_tab(self, identity: WindowIdentity, tab_index: int) -> ExecutionResult:
        ok, err = self._validate_browser(identity)
        if not ok:
            return ExecutionResult(
                status=ActionStatus.FAILED, action="select_tab", message=err,
                target_app=identity.app_id, error_code="stale_target",
            )
        if tab_index < 1:
            return ExecutionResult(
                status=ActionStatus.DENIED, action="select_tab",
                message="Tab number must be 1 or greater.", target_app=identity.app_id,
            )
        tabs, _, ui_err, diag = _inspect_browser_tabs_uia(identity.hwnd)
        if ui_err:
            return ExecutionResult(
                status=ActionStatus.UNVERIFIED, action="select_tab",
                message=f"{ui_err} No shortcut was sent.",
                target_app=identity.app_id, error_code=diag.error_code,
            )
        if tab_index > len(tabs):
            return ExecutionResult(
                status=ActionStatus.FAILED, action="select_tab",
                message=(
                    f"Tab {tab_index} does not exist (only {len(tabs)} tabs open). "
                    "No different tab was selected."
                ),
                target_app=identity.app_id, error_code="tab_out_of_range",
            )
        return self._select_by_index(identity, tab_index - 1, action="select_tab", tabs=tabs)

    def new_tab(self, identity: WindowIdentity) -> ExecutionResult:
        ok, err = self._validate_browser(identity)
        if not ok:
            return ExecutionResult(
                status=ActionStatus.FAILED, action="new_tab", message=err,
                target_app=identity.app_id, error_code="stale_target",
            )
        fg_ok, fg_err = self._check_foreground(identity)
        if not fg_ok:
            return ExecutionResult(
                status=ActionStatus.FAILED, action="new_tab", message=fg_err,
                target_app=identity.app_id, error_code="wrong_foreground",
            )
        tabs_before, _, ui_err, diag = _inspect_browser_tabs_uia(identity.hwnd)
        if ui_err:
            return ExecutionResult(
                status=ActionStatus.UNVERIFIED, action="new_tab",
                message=f"{ui_err} No shortcut was sent.",
                target_app=identity.app_id, error_code=diag.error_code,
            )
        display = APPROVED_APP_SPECS[identity.app_id].display_name
        t0 = self._clock()
        try:
            from pywinauto import Application

            win = Application(backend="uia").connect(handle=identity.hwnd).window(
                handle=identity.hwnd
            )
            btns = [
                b for b in win.descendants(control_type="Button")
                if "new tab" in (b.window_text() or "").lower()
            ]
            if not btns:
                return ExecutionResult(
                    status=ActionStatus.UNVERIFIED, action="new_tab",
                    message=f"Could not find the New Tab button in {display}; no action sent.",
                    target_app=identity.app_id,
                )
            btns[0].invoke()
        except Exception as exc:
            return ExecutionResult(
                status=ActionStatus.FAILED, action="new_tab",
                message=f"Failed to open a new tab in {display}: {exc}",
                target_app=identity.app_id, dispatched=True,
                dispatch_ms=round((self._clock() - t0) * 1000.0, 2),
            )
        dispatch_ms = round((self._clock() - t0) * 1000.0, 2)
        tabs_after, _, matched, verify_ms = self._poll_tabs(
            identity.hwnd, lambda vt, _sel: len(vt) == len(tabs_before) + 1
        )
        if matched:
            return ExecutionResult(
                status=ActionStatus.VERIFIED, action="new_tab",
                message=f"Opened a new tab in {display} ({len(tabs_after)} tabs open).",
                target_app=identity.app_id, dispatched=True,
                dispatch_ms=dispatch_ms, verify_ms=verify_ms,
            )
        return ExecutionResult(
            status=ActionStatus.UNVERIFIED, action="new_tab",
            message=(
                f"Clicked New Tab in {display}, expected {len(tabs_before) + 1} tabs "
                f"but observed {len(tabs_after)}. No retry was sent."
            ),
            target_app=identity.app_id, dispatched=True,
            dispatch_ms=dispatch_ms, verify_ms=verify_ms,
        )

    def reopen_closed_tab(self, identity: WindowIdentity) -> ExecutionResult:
        return ExecutionResult(
            status=ActionStatus.UNSUPPORTED, action="reopen_closed_tab",
            message=(
                "Reopen closed tab is simulation-only by default because browser history "
                "or a closed window may reappear."
            ),
            target_app=identity.app_id,
        )
