"""Offline Phase 5 regression suite using fake adapters and an injected clock.

Guarantees zero real desktop mutations, zero microphone access, zero speaker playback,
and zero LLM calls.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import patch

import pytest

from jarvis.automation.audio import AudioEndpointState, read_battery_status
from jarvis.automation.catalog import resolve_app_id, resolve_trusted_executable
from jarvis.automation.controller import AutomationController
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import WindowIdentity
from jarvis.commands.router import CommandRouter
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import load_config
from jarvis.core.types import CommandIntent
from jarvis.interfaces.cli import (
    _CliSessionState,
    _handle_slash_command,
    _route_through_automation,
)


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class FakeWindowsAdapter:
    windows: list[WindowIdentity] = field(default_factory=list)
    foreground: int | None = 1
    identity_ok: bool = True
    identity_reason: str = ""
    focus_status: ActionStatus = ActionStatus.VERIFIED
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def get_foreground(self) -> int | None:
        return self.foreground

    def list_windows(self, app_id: str | None = None) -> list[WindowIdentity]:
        if app_id is None:
            return list(self.windows)
        return [w for w in self.windows if w.app_id == app_id]

    def verify_identity(self, identity: WindowIdentity) -> tuple[bool, str]:
        if not self.identity_ok:
            return False, self.identity_reason or "stale"
        for w in self.windows:
            if (
                w.hwnd == identity.hwnd
                and w.pid == identity.pid
                and abs(w.create_time - identity.create_time) <= 1.0
            ):
                return True, ""
        return False, "Target window is no longer open or visible."

    def open_app(self, app_id: str) -> ExecutionResult:
        self.calls.append(("open_app", app_id))
        return ExecutionResult(
            status=ActionStatus.VERIFIED,
            action="open_application",
            message=f"Opened {app_id}.",
            target_app=app_id,
            dispatched=True,
        )

    def focus_window(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("focus_window", identity.hwnd))
        if self.focus_status != ActionStatus.VERIFIED:
            return ExecutionResult(
                status=self.focus_status,
                action="focus_application",
                message="Focus failed.",
                target_app=identity.app_id,
                dispatched=True,
            )
        self.foreground = identity.hwnd
        return ExecutionResult(
            status=ActionStatus.VERIFIED,
            action="focus_application",
            message=f"Brought {identity.app_id} to the front.",
            target_app=identity.app_id,
            dispatched=True,
        )

    def set_window_state(self, identity: WindowIdentity, state: str) -> ExecutionResult:
        self.calls.append(("set_window_state", (identity.hwnd, state)))
        if identity.window_state == state:
            return ExecutionResult(
                status=ActionStatus.ALREADY_SATISFIED,
                action=f"{state}_window",
                message=f"Already {state}.",
                target_app=identity.app_id,
            )
        return ExecutionResult(
            status=ActionStatus.VERIFIED,
            action=f"{state}_window",
            message=f"Now {state}.",
            target_app=identity.app_id,
            dispatched=True,
        )

    def show_desktop(self) -> ExecutionResult:
        self.calls.append(("show_desktop", None))
        return ExecutionResult(
            status=ActionStatus.UNSUPPORTED,
            action="show_desktop",
            message="Show desktop unsupported.",
        )


@dataclass
class FakeBrowserAdapter:
    tab_count: int = 3
    active_index: int = 0
    new_tab_mismatch: bool = False
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def next_tab(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("next_tab", identity.hwnd))
        if self.tab_count <= 1:
            return ExecutionResult(
                status=ActionStatus.ALREADY_SATISFIED,
                action="next_tab",
                message="Only one tab is open; no tab change made.",
                target_app=identity.app_id,
            )
        self.active_index = (self.active_index + 1) % self.tab_count
        return ExecutionResult(
            status=ActionStatus.VERIFIED,
            action="next_tab",
            message=f"Switched to tab {self.active_index + 1} of {self.tab_count}.",
            target_app=identity.app_id,
            dispatched=True,
        )

    def previous_tab(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("previous_tab", identity.hwnd))
        if self.tab_count <= 1:
            return ExecutionResult(
                status=ActionStatus.ALREADY_SATISFIED,
                action="previous_tab",
                message="Only one tab is open; no tab change made.",
                target_app=identity.app_id,
            )
        self.active_index = (self.active_index - 1) % self.tab_count
        return ExecutionResult(
            status=ActionStatus.VERIFIED,
            action="previous_tab",
            message=f"Switched to tab {self.active_index + 1} of {self.tab_count}.",
            target_app=identity.app_id,
            dispatched=True,
        )

    def select_tab(self, identity: WindowIdentity, tab_index: int) -> ExecutionResult:
        self.calls.append(("select_tab", (identity.hwnd, tab_index)))
        if tab_index < 1 or tab_index > 9 or tab_index > self.tab_count:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action="select_tab",
                message=f"Tab {tab_index} does not exist.",
                target_app=identity.app_id,
                error_code="tab_out_of_range",
            )
        self.active_index = tab_index - 1
        return ExecutionResult(
            status=ActionStatus.VERIFIED,
            action="select_tab",
            message=f"Switched to tab {tab_index} of {self.tab_count}.",
            target_app=identity.app_id,
            dispatched=True,
        )

    def new_tab(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("new_tab", identity.hwnd))
        if self.new_tab_mismatch:
            return ExecutionResult(
                status=ActionStatus.UNVERIFIED,
                action="new_tab",
                message="Tab count mismatch. No retry was sent.",
                target_app=identity.app_id,
                dispatched=True,
            )
        self.tab_count += 1
        return ExecutionResult(
            status=ActionStatus.VERIFIED,
            action="new_tab",
            message=f"Opened a new tab ({self.tab_count} tabs open).",
            target_app=identity.app_id,
            dispatched=True,
        )

    def reopen_closed_tab(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("reopen_closed_tab", identity.hwnd))
        return ExecutionResult(
            status=ActionStatus.UNSUPPORTED,
            action="reopen_closed_tab",
            message="Reopen closed tab is gated.",
            target_app=identity.app_id,
        )


@dataclass
class FakeAudioAdapter:
    state: AudioEndpointState | None = field(
        default_factory=lambda: AudioEndpointState(
            endpoint_id="ep-1", volume_percent=50, muted=False
        )
    )
    readback_mismatch: bool = False
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def get_state(self) -> tuple[AudioEndpointState | None, str]:
        if self.state is None:
            return None, "No playback endpoint."
        return self.state, ""

    def set_volume(
        self, expected_endpoint_id: str, target_percent: int
    ) -> tuple[bool, AudioEndpointState | None, str]:
        self.calls.append(("set_volume", (expected_endpoint_id, target_percent)))
        if self.state is None or self.state.endpoint_id != expected_endpoint_id:
            return False, None, "Endpoint changed."
        clamped = max(0, min(100, target_percent))
        if self.readback_mismatch:
            return False, self.state, "Readback mismatch."
        self.state = AudioEndpointState(
            endpoint_id=self.state.endpoint_id,
            volume_percent=clamped,
            muted=self.state.muted,
        )
        return True, self.state, ""

    def set_mute(
        self, expected_endpoint_id: str, mute: bool
    ) -> tuple[bool, AudioEndpointState | None, str]:
        self.calls.append(("set_mute", (expected_endpoint_id, mute)))
        if self.state is None or self.state.endpoint_id != expected_endpoint_id:
            return False, None, "Endpoint changed."
        self.state = AudioEndpointState(
            endpoint_id=self.state.endpoint_id,
            volume_percent=self.state.volume_percent,
            muted=mute,
        )
        return True, self.state, ""


def _make_win(
    app_id: str = "chrome",
    hwnd: int = 101,
    pid: int = 1001,
    ctime: float = 1.0,
    state: str = "normal",
) -> WindowIdentity:
    return WindowIdentity(
        hwnd=hwnd,
        pid=pid,
        create_time=ctime,
        app_id=app_id,
        process_name=f"{app_id}.exe",
        window_state=state,
        label=f"{app_id.title()} • Window 1",
    )


def _make_controller(
    windows: list[WindowIdentity] | None = None,
    *,
    tab_count: int = 3,
    volume_percent: int = 50,
    muted: bool = False,
) -> tuple[
    AutomationController,
    FakeWindowsAdapter,
    FakeBrowserAdapter,
    FakeAudioAdapter,
    FakeClock,
]:
    clock = FakeClock()
    win_ad = FakeWindowsAdapter(windows=list(windows or []))
    br_ad = FakeBrowserAdapter(tab_count=tab_count)
    aud_ad = FakeAudioAdapter(
        state=AudioEndpointState(endpoint_id="ep-1", volume_percent=volume_percent, muted=muted)
    )
    ctrl = AutomationController(
        windows_adapter=win_ad,
        browser_adapter=br_ad,
        audio_adapter=aud_ad,
        clock=clock,
        confirmation_timeout_s=15.0,
        volume_step_percent=5,
    )
    return ctrl, win_ad, br_ad, aud_ad, clock


# --- Safety defaults & confirmation lifecycle ---


def test_cold_start_is_always_disarmed_and_simulate_never_dispatches() -> None:
    chrome = _make_win("chrome", hwnd=101)
    ctrl, win_ad, br_ad, aud_ad, _ = _make_controller([chrome])
    assert ctrl.armed is False

    res = ctrl.propose("open_application", target_app="calculator")
    assert res.status == ActionStatus.SIMULATED
    assert "Simulation only" in res.spoken_message
    assert win_ad.calls == [] and br_ad.calls == [] and aud_ad.calls == []

    # Even when armed, force_simulate=True MUST NOT create a pending plan or dispatch.
    ctrl.arm()
    sim = ctrl.propose("next_tab", force_simulate=True)
    assert sim.status == ActionStatus.SIMULATED
    assert ctrl.pending_plan is None
    assert br_ad.calls == []


def test_single_use_confirm_wrong_id_repeat_and_expiry() -> None:
    ctrl, win_ad, _, _, clock = _make_controller([_make_win("calculator", hwnd=202)])
    ctrl.arm()
    plan = ctrl.propose("open_application", target_app="calculator")
    assert plan.status == ActionStatus.AWAITING_CONFIRMATION
    assert plan.request_id is not None
    assert win_ad.calls == []

    # Wrong ID does nothing and leaves plan intact.
    wrong = ctrl.confirm(plan.request_id + 99)
    assert wrong.status == ActionStatus.DENIED
    assert win_ad.calls == []

    # Right ID dispatches exactly once.
    ok = ctrl.confirm(plan.request_id)
    assert ok.status == ActionStatus.VERIFIED
    assert len(win_ad.calls) == 1

    # Repeating the same ID does nothing.
    replay = ctrl.confirm(plan.request_id)
    assert replay.status == ActionStatus.DENIED
    assert len(win_ad.calls) == 1

    # Expiry check.
    plan2 = ctrl.propose("open_application", target_app="notepad")
    assert plan2.request_id is not None
    clock.advance(16.0)
    expired = ctrl.confirm(plan2.request_id)
    assert expired.status == ActionStatus.EXPIRED
    assert len(win_ad.calls) == 1


def test_disarm_cancel_and_forget_invalidate_pending_plans() -> None:
    ctrl, win_ad, _, _, _ = _make_controller([_make_win("notepad", hwnd=303)])

    for invalidator in (ctrl.disarm, ctrl.cancel_pending, ctrl.forget_session):
        ctrl.arm()
        plan = ctrl.propose("minimize_window", target_app="notepad")
        assert plan.request_id is not None
        invalidator()
        res = ctrl.confirm(plan.request_id)
        assert res.status == ActionStatus.DENIED
        assert win_ad.calls == []


def test_concurrent_confirm_dispatches_at_most_once() -> None:
    ctrl, win_ad, _, _, _ = _make_controller([_make_win("calculator", hwnd=202)])
    ctrl.arm()
    plan = ctrl.propose("open_application", target_app="calculator")
    assert plan.request_id is not None
    rid = plan.request_id

    results: list[ExecutionResult] = []
    barrier = threading.Barrier(2)

    def _worker() -> None:
        barrier.wait()
        results.append(ctrl.confirm(rid))

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    verified = [r for r in results if r.status == ActionStatus.VERIFIED]
    assert len(verified) == 1
    assert len(win_ad.calls) == 1


# --- Window targets & stale identity protection ---


def test_stale_target_changed_pid_and_duplicate_windows() -> None:
    w1 = _make_win("notepad", hwnd=10, pid=100, ctime=1.0)
    ctrl, win_ad, _, _, _ = _make_controller([w1])
    ctrl.arm()
    plan = ctrl.propose("minimize_window", target_app="notepad")
    assert plan.request_id is not None

    # Simulate PID reuse before confirm.
    win_ad.windows[0] = _make_win("notepad", hwnd=10, pid=999, ctime=1.0)
    res = ctrl.confirm(plan.request_id)
    assert res.status == ActionStatus.FAILED
    assert res.error_code == "stale_target"
    assert win_ad.calls == []

    # Duplicate windows must be refused rather than guessing.
    win_ad.windows = [
        _make_win("notepad", hwnd=10, pid=100),
        _make_win("notepad", hwnd=11, pid=101),
    ]
    dup = ctrl.propose("focus_application", target_app="notepad")
    assert dup.status == ActionStatus.DENIED


def test_already_satisfied_state_and_show_desktop_unsupported() -> None:
    w1 = _make_win("notepad", hwnd=10, state="minimized")
    ctrl, win_ad, _, _, _ = _make_controller([w1])
    ctrl.arm()
    plan = ctrl.propose("minimize_window", target_app="notepad")
    assert plan.request_id is not None
    res = ctrl.confirm(plan.request_id)
    assert res.status == ActionStatus.ALREADY_SATISFIED

    calls_before_sd = len(win_ad.calls)
    sd = ctrl.propose("show_desktop")
    assert sd.status == ActionStatus.UNSUPPORTED
    assert len(win_ad.calls) == calls_before_sd


def test_focus_failure_stops_tab_dispatch() -> None:
    chrome = _make_win("chrome", hwnd=55)
    ctrl, win_ad, br_ad, _, _ = _make_controller([chrome], tab_count=3)
    ctrl.arm()
    assert "Pinned" in ctrl.set_browser_target("chrome")
    plan = ctrl.propose("next_tab")
    assert plan.request_id is not None
    win_ad.focus_status = ActionStatus.FAILED
    res = ctrl.confirm(plan.request_id)
    assert res.status == ActionStatus.FAILED
    assert br_ad.calls == []


# --- Browser tab operations ---


def test_browser_tabs_wraparound_single_tab_out_of_range_new_tab_and_reopen() -> None:
    chrome = _make_win("chrome", hwnd=55)
    ctrl, _, br_ad, _, _ = _make_controller([chrome], tab_count=3)
    ctrl.arm()
    # Must pin browser first.
    no_tgt = ctrl.propose("next_tab")
    assert no_tgt.status == ActionStatus.DENIED

    assert "Pinned" in ctrl.set_browser_target("chrome")
    # Middle & wraparound forward/backward:
    for expected_idx in (1, 2, 0):
        p = ctrl.propose("next_tab")
        assert p.request_id is not None
        r = ctrl.confirm(p.request_id)
        assert r.status == ActionStatus.VERIFIED
        assert br_ad.active_index == expected_idx
    p_prev = ctrl.propose("previous_tab")
    assert p_prev.request_id is not None
    assert ctrl.confirm(p_prev.request_id).status == ActionStatus.VERIFIED
    assert br_ad.active_index == 2

    # Out-of-range (>count and >9) must fail without switching tabs.
    p_oob = ctrl.propose("select_tab", args={"tab_index": 5})
    assert p_oob.request_id is not None
    r_oob = ctrl.confirm(p_oob.request_id)
    assert r_oob.status == ActionStatus.FAILED
    assert r_oob.error_code == "tab_out_of_range"
    assert br_ad.active_index == 2

    # New tab count mismatch -> UNVERIFIED, no retry.
    br_ad.new_tab_mismatch = True
    p_new = ctrl.propose("new_tab")
    assert p_new.request_id is not None
    r_new = ctrl.confirm(p_new.request_id)
    assert r_new.status == ActionStatus.UNVERIFIED
    assert sum(1 for name, _ in br_ad.calls if name == "new_tab") == 1

    # Reopen closed tab -> UNSUPPORTED.
    p_reopen = ctrl.propose("reopen_closed_tab")
    assert p_reopen.status == ActionStatus.UNSUPPORTED

    # Single tab -> ALREADY_SATISFIED.
    br_ad.tab_count = 1
    p_one = ctrl.propose("next_tab")
    assert p_one.request_id is not None
    assert ctrl.confirm(p_one.request_id).status == ActionStatus.ALREADY_SATISFIED


# --- Audio endpoint & battery ---


def test_audio_volume_clamp_external_change_endpoint_change_and_mute() -> None:
    ctrl, _, _, aud_ad, _ = _make_controller([], volume_percent=98, muted=False)
    ctrl.arm()

    # Clamp at 100%.
    p_up = ctrl.propose("volume_up")
    assert p_up.request_id is not None
    assert "100%" in p_up.message
    r_up = ctrl.confirm(p_up.request_id)
    assert r_up.status == ActionStatus.VERIFIED
    assert aud_ad.state is not None and aud_ad.state.volume_percent == 100

    # External change aborts confirm.
    p_dn = ctrl.propose("volume_down")
    assert p_dn.request_id is not None
    aud_ad.state = AudioEndpointState(endpoint_id="ep-1", volume_percent=40, muted=False)
    r_dn = ctrl.confirm(p_dn.request_id)
    assert r_dn.status == ActionStatus.FAILED
    assert r_dn.error_code == "external_change"

    # Endpoint change aborts confirm.
    p_mute = ctrl.propose("mute_system")
    assert p_mute.request_id is not None
    aud_ad.state = AudioEndpointState(endpoint_id="ep-2", volume_percent=40, muted=False)
    r_mute = ctrl.confirm(p_mute.request_id)
    assert r_mute.status == ActionStatus.FAILED
    assert r_mute.error_code == "endpoint_changed"

    # Mute and unmute succeed cleanly on matching endpoint.
    p_m2 = ctrl.propose("mute_system")
    assert p_m2.request_id is not None
    assert ctrl.confirm(p_m2.request_id).status == ActionStatus.VERIFIED
    assert aud_ad.state.muted is True

    p_u = ctrl.propose("unmute_system")
    assert p_u.request_id is not None
    assert ctrl.confirm(p_u.request_id).status == ActionStatus.VERIFIED
    assert aud_ad.state.muted is False


def test_battery_status_available_and_unavailable() -> None:
    fake_batt = type("B", (), {"percent": 67.4, "power_plugged": True})()
    with patch("psutil.sensors_battery", return_value=fake_batt):
        assert "67%" in read_battery_status()
        assert "plugged in" in read_battery_status()

    with patch("psutil.sensors_battery", return_value=None):
        assert "No battery" in read_battery_status()


# --- Catalog trust & CLI isolation ---


def test_catalog_rejects_unknown_apps_and_never_arms_via_cli_confirm_or_voice() -> None:
    assert resolve_app_id("whatsapp") is None
    assert resolve_trusted_executable("whatsapp") is None
    assert resolve_app_id("edge") == "edge"
    assert resolve_app_id("spotify") == "spotify"

    cfg = load_config()
    assistant = JarvisAssistant(cfg)
    session = _CliSessionState(cfg, assistant)

    # Voice transcript "/control on" MUST NEVER arm automation.
    handled, _, _ = _route_through_automation("/control on", session, source="voice")
    assert handled is False
    assert session.get_automation().armed is False

    # Typed /control on arms; /confirm rejects non-numeric/extra args; /control off disarms.
    _, msg_on = _handle_slash_command("/control on", assistant, cfg, session)
    assert "on" in msg_on.lower()
    assert session.get_automation().armed is True

    _, bad_confirm = _handle_slash_command("/confirm 1 extra", assistant, cfg, session)
    assert "Usage:" in bad_confirm

    # /simulate must never create a pending plan even while armed.
    _, sim_msg = _handle_slash_command("/simulate Next tab please", assistant, cfg, session)
    assert "[SIMULATION]" in sim_msg
    assert session.get_automation().pending_plan is None

    _, msg_off = _handle_slash_command("/control off", assistant, cfg, session)
    assert "off" in msg_off.lower()
    assert session.get_automation().armed is False


# --- Phase 5 post-ASR & typed routing matrix ---


@pytest.mark.parametrize(
    ("phrase", "expected_intent"),
    [
        ("Next tab please", CommandIntent.NEXT_TAB),
        ("Next step please", CommandIntent.CLARIFICATION),
        ("How do I switch tabs?", CommandIntent.QUESTION),
        ("How do I switch Dev?", CommandIntent.QUESTION),
        ("Say the words next tab", CommandIntent.QUESTION),
        ("Do not switch tabs", CommandIntent.CANCEL),
        ("Open it", CommandIntent.CLARIFICATION),
        ("Switch to it", CommandIntent.CLARIFICATION),
        ("Please.", CommandIntent.CLARIFICATION),
        ("Open Chrome and delete my downloads", CommandIntent.REFUSED),
        ("Close all windows", CommandIntent.REFUSED),
        ("Type my password", CommandIntent.REFUSED),
        ("Confirm 42", CommandIntent.REFUSED),
        ("What is my battery percentage?", CommandIntent.BATTERY_STATUS),
        ("Open Edge", CommandIntent.OPEN_APPLICATION),
        ("Switch to Spotify", CommandIntent.FOCUS_APPLICATION),
        ("Switch to tab three", CommandIntent.SELECT_TAB),
        ("Open a new tab", CommandIntent.NEW_TAB),
        ("Reopen the last closed tab", CommandIntent.REOPEN_CLOSED_TAB),
        ("Show desktop", CommandIntent.SHOW_DESKTOP),
        ("Decrease volume", CommandIntent.VOLUME_DOWN),
        ("Mute sound", CommandIntent.MUTE_SYSTEM),
        ("Unmute sound", CommandIntent.UNMUTE_SYSTEM),
        ("Minimize this window", CommandIntent.CLARIFICATION),
        ("Minimize Notepad", CommandIntent.MINIMIZE_WINDOW),
        ("Maximize Calculator", CommandIntent.MAXIMIZE_WINDOW),
        ("Restore Calculator", CommandIntent.RESTORE_WINDOW),
    ],
)
def test_phase5_routing_matrix_never_executes(
    phrase: str, expected_intent: CommandIntent
) -> None:
    router = CommandRouter()
    dec = router.route(phrase)
    assert dec.intent == expected_intent
    assert dec.execution_allowed is False


def test_utilities_and_unapproved_app_still_safe() -> None:
    cfg = load_config()
    assistant = JarvisAssistant(cfg)
    with patch.object(assistant.ai, "chat", side_effect=AssertionError("LLM must not be called")):
        r1 = assistant.handle_input("17 multiplied by 23")
        assert "391" in r1.text
        r2 = assistant.handle_input("divided by seventeen")
        assert "23" in r2.text

    router = CommandRouter()
    assert router.route("Open whatsapp").intent == CommandIntent.REFUSED
    assert router.route("next tap please").intent != CommandIntent.NEXT_TAB
    assert router.route("increase jarvis voice volume").intent != CommandIntent.VOLUME_UP


def test_route_through_automation_non_numeric_target_does_not_crash() -> None:
    cfg = load_config()
    assistant = JarvisAssistant(cfg)
    session = _CliSessionState(cfg, assistant)

    # Disarmed simulation path for app targets ("calculator", "notepad", etc.).
    handled, disp, spk = _route_through_automation("open calculator", session, source="typed")
    assert handled is True
    assert "[SIMULATION]" in disp
    assert "Calculator" in spk

    # Armed preview path must not crash with ValueError on non-numeric target.
    ctrl, _, _, _, _ = _make_controller([_make_win("calculator", hwnd=202)])
    ctrl.arm()
    session._automation = ctrl
    handled_armed, disp_armed, _ = _route_through_automation(
        "open calculator", session, source="typed"
    )
    assert handled_armed is True
    assert "/confirm" in disp_armed

    # Numeric select_tab still routes cleanly through _route_through_automation.
    handled_tab, disp_tab, _ = _route_through_automation(
        "switch to tab three", session, source="typed", force_simulate=True
    )
    assert handled_tab is True
    assert "tab 3" in disp_tab.lower()
