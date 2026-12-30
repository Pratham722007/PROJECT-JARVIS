"""Supervised Phase 5 session controller (always starts disarmed / simulation-only).

Guarantees:
- Model output and voice transcripts NEVER arm live control. Only a typed /control on or the
  owner's own [startup] settings do, and those are applied by the real app only.
- Actions the owner listed with `allow_without_confirmation` run at once through the same
  single-use, revalidated dispatch. Everything else waits for a typed /confirm <id>.
- `/simulate` is ALWAYS read-only even while armed.
- One immutable pending ActionPlan at a time with short numeric request ID & 15s expiry.
- Consumes each approval exactly once under a single execution lock (zero blind retries).
- Revalidates window identity / PID / creation time / endpoint ID before dispatch.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from jarvis.automation.audio import AudioEndpointAdapterProtocol, RealAudioEndpointAdapter
from jarvis.automation.browser import BrowserAdapterProtocol, RealBrowserAdapter
from jarvis.automation.catalog import (
    APPROVED_APP_SPECS,
    SUPPORTED_BROWSER_IDS,
    app_name,
    app_spec,
    discover_installed_apps,
)
from jarvis.automation.results import ActionPlan, ActionStatus, ExecutionResult
from jarvis.automation.targets import (
    WindowIdentity,
    is_terminal_window,
    is_windows_desktop,
)
from jarvis.automation.windows import RealWindowsAdapter, WindowsAdapterProtocol

# Easily undone actions the owner may allow without a typed /confirm (never file changes).
EVERYDAY_ACTIONS = frozenset({
    "open_application", "focus_application", "previous_application",
    "minimize_window", "maximize_window", "restore_window", "close_application",
    "next_tab", "previous_tab", "select_tab", "new_tab",
    "volume_up", "volume_down", "mute_system", "unmute_system",
    "navigate_search", "navigate_destination", "open_destination", "open_folder",
    "write_text", "play_music", "send_prompt",
    # Asked for by the owner on 2026-12-29. "erase_personal" is left out on purpose.
    "save_personal", "page_control", "close_tab", "reopen_tab", "switch_tab", "media_control",
    "set_volume", "set_brightness", "arrange_windows", "take_screenshot", "lock_computer",
    "edit_command", "write_message", "send_message", "open_file",
    # Asked for by the owner on 2026-12-30.
    "open_classroom", "download_file", "switch_profile", "open_chat", "new_chat", "new_project",
})


class AutomationController:
    """Session-scoped supervised desktop execution gate."""

    def __init__(
        self,
        *,
        windows_adapter: WindowsAdapterProtocol | None = None,
        browser_adapter: BrowserAdapterProtocol | None = None,
        audio_adapter: AudioEndpointAdapterProtocol | None = None,
        clock: Callable[[], float] = time.monotonic,
        confirmation_timeout_s: float = 15.0,
        volume_step_percent: int = 5,
    ) -> None:
        self._windows = windows_adapter or RealWindowsAdapter()
        self._browser = browser_adapter or RealBrowserAdapter()
        self._audio = audio_adapter or RealAudioEndpointAdapter()
        self._clock = clock
        self.confirmation_timeout_s = max(3.0, min(60.0, float(confirmation_timeout_s)))
        self.volume_step_percent = max(1, min(20, int(volume_step_percent)))

        self._lock = threading.Lock()
        self._exec_lock = threading.Lock()
        self._armed = False  # ALWAYS starts disarmed (simulation default)
        self._auto_actions: frozenset[str] = frozenset()
        self._generation = 0
        self._next_request_id = 1
        self._pending: ActionPlan | None = None
        self._pinned_browser: WindowIdentity | None = None
        self._pinned_apps: dict[str, WindowIdentity] = {}
        self._previous_app: WindowIdentity | None = None
        # Phase 6 file/URL/launch work bound to the single pending request ID.
        self._pending_task: Callable[[], ExecutionResult] | None = None

    @property
    def windows(self) -> WindowsAdapterProtocol:
        return self._windows

    @property
    def armed(self) -> bool:
        with self._lock:
            return self._armed

    @property
    def pending_plan(self) -> ActionPlan | None:
        with self._lock:
            if self._pending and self._clock() > self._pending.expires_at_mono:
                self._pending = None
            return self._pending

    def allow_without_confirmation(self, actions: frozenset[str]) -> None:
        """Owner's standing permission for some EVERYDAY_ACTIONS; anything else is ignored."""
        with self._lock:
            self._auto_actions = actions & EVERYDAY_ACTIONS

    def arm(self) -> str:
        """Explicit trusted interactive opt-in for this session only."""
        with self._lock:
            self._armed = True
            self._pending = None
            auto = bool(self._auto_actions)
        if auto:
            return (
                "Desktop control is on. Apps, tabs, volume, searches, music and writing run "
                "without asking. File changes still need a typed /confirm <id>. "
                "/control off stops this."
            )
        return (
            "Assisted control is on for this session. "
            "Every action still requires a typed /confirm <id> before it runs."
        )

    def disarm(self) -> str:
        """Immediately return to simulation and invalidate all pending actions."""
        with self._lock:
            self._armed = False
            self._generation += 1
            self._pending = None
        return "Live control turned off. Simulation mode is active; pending actions cleared."

    def forget_session(self) -> None:
        """Called by /forget, /new, /reset, /stop, or exit."""
        with self._lock:
            self._armed = False
            self._generation += 1
            self._pending = None
            self._pinned_browser = None
            self._pinned_apps.clear()
            self._previous_app = None

    def cancel_pending(self) -> ExecutionResult:
        with self._lock:
            plan = self._pending
            self._pending = None
        if plan is None:
            return ExecutionResult(
                status=ActionStatus.CANCELLED,
                action="cancel",
                message="No pending action to cancel.",
            )
        return ExecutionResult(
            status=ActionStatus.CANCELLED,
            action=plan.action,
            message=f"Cancelled pending action [{plan.request_id}].",
            target_app=plan.target_app,
            request_id=plan.request_id,
        )

    @property
    def pinned_browser(self) -> WindowIdentity | None:
        with self._lock:
            return self._pinned_browser

    def clear_target(self) -> str:
        with self._lock:
            self._pinned_browser = None
            self._pinned_apps.clear()
            self._pending = None
        return "Cleared pinned targets and any pending approvals."

    def pin_app_window(self, identity: WindowIdentity) -> tuple[bool, str]:
        """Bind a verified approved app window for this session only (never auto-switches)."""
        if identity.app_id not in APPROVED_APP_SPECS:
            return False, f"Unsupported application target {identity.app_id!r}."
        ok, err = self._windows.verify_identity(identity)
        if not ok:
            return False, f"Cannot pin window: {err}"
        with self._lock:
            self._pinned_apps[identity.app_id] = identity
            self._pending = None
        return True, f"Pinned target: {identity.label}."

    def clear_app_target(self, app_id: str) -> None:
        with self._lock:
            self._pinned_apps.pop(app_id, None)
            self._pending = None

    def get_pinned_app(self, app_id: str) -> WindowIdentity | None:
        with self._lock:
            return self._pinned_apps.get(app_id)

    def set_browser_target(self, browser_name: str) -> str:
        bid = browser_name.strip().lower()
        if bid not in SUPPORTED_BROWSER_IDS:
            return f"Unsupported browser target {browser_name!r}. Choose: chrome or edge."
        wins = self._windows.list_windows(app_id=bid)
        if not wins:
            return f"No open {APPROVED_APP_SPECS[bid].display_name} window found."
        if len(wins) > 1:
            choices = ", ".join(f"{w.label} (handle {w.hwnd})" for w in wins)
            return (
                f"Multiple {APPROVED_APP_SPECS[bid].display_name} windows found: {choices}. "
                "Keep one target window open and re-run /control target."
            )
        with self._lock:
            self._pinned_browser = wins[0]
            self._pending = None
        return f"Pinned browser target: {wins[0].label}."

    def pin_browser_window(self, identity: WindowIdentity) -> tuple[bool, str]:
        """Explicitly pin a verified Chrome/Edge window (used by supervised selection)."""
        if identity.app_id not in SUPPORTED_BROWSER_IDS:
            return False, f"Unsupported browser target {identity.app_id!r}."
        ok, err = self._windows.verify_identity(identity)
        if not ok:
            return False, f"Cannot pin browser window: {err}"
        with self._lock:
            self._pinned_browser = identity
            self._pending = None
        return True, f"Pinned browser target: {identity.label}."

    def list_apps_text(self) -> str:
        lines = ["Approved local apps (read-only discovery; no private paths shown):"]
        for item in discover_installed_apps():
            state = "installed" if item["installed"] else "not found"
            kind = " (browser)" if item["is_browser"] else ""
            lines.append(f"  - {item['app_id']}: {item['display_name']}{kind} [{state}]")
        return "\n".join(lines)

    def status_text(self) -> str:
        with self._lock:
            armed = self._armed
            auto = bool(self._auto_actions)
            pinned = self._pinned_browser
            pending = self._pending
        if pending and self._clock() > pending.expires_at_mono:
            with self._lock:
                self._pending = None
            pending = None
        mode = "ARMED (supervised /confirm required)" if armed else "SIMULATION ONLY"
        if armed and auto:
            mode = "ON (everyday actions run at once; file changes need /confirm)"
        tgt = pinned.label if pinned else "none"
        pend = (
            f"[{pending.request_id}] {pending.action} "
            f"(expires in {max(0.0, pending.expires_at_mono - self._clock()):.0f}s)"
            if pending
            else "none"
        )
        return (
            f"Control mode  : {mode}\n"
            f"Pinned browser: {tgt}\n"
            f"Pending plan  : {pend}\n"
            f"Volume step   : ±{self.volume_step_percent}% (confirm timeout: "
            f"{self.confirmation_timeout_s:.0f}s)"
        )

    def _simulate_text(self, action: str, target_app: str | None, args: dict[str, Any]) -> str:
        display = app_name(target_app, "the browser")
        if action == "open_application":
            return f"Simulation only. I would open {display}."
        if action == "focus_application":
            return f"Simulation only. I would bring {display} to the front."
        if action == "previous_application":
            return "Simulation only. I would switch to the previous eligible application."
        if action in {"minimize_window", "maximize_window", "restore_window"}:
            verb = action.split("_")[0]
            return f"Simulation only. I would {verb} {display}."
        if action == "close_application":
            return f"Simulation only. I would close {display}."
        if action == "show_desktop":
            return "Simulation only. Show desktop is not enabled for one-way live execution."
        if action == "next_tab":
            return f"Simulation only. I would switch to the next tab in {display}."
        if action == "previous_tab":
            return f"Simulation only. I would switch to the previous tab in {display}."
        if action == "select_tab":
            return f"Simulation only. I would switch to tab {args.get('tab_index')} in {display}."
        if action == "new_tab":
            return f"Simulation only. I would open a new tab in {display}."
        if action == "reopen_closed_tab":
            return (
                "Simulation only. Reopen closed tab is gated because browser history or a "
                "closed window may reappear."
            )
        if action == "volume_up":
            return f"Simulation only. I would raise Windows volume by {self.volume_step_percent}%."
        if action == "volume_down":
            return f"Simulation only. I would lower Windows volume by {self.volume_step_percent}%."
        if action == "mute_system":
            return "Simulation only. I would mute Windows system audio."
        if action == "unmute_system":
            return "Simulation only. I would unmute Windows system audio."
        return "Simulation only. No desktop action was executed."

    def propose(
        self,
        action: str,
        *,
        target_app: str | None = None,
        args: dict[str, Any] | None = None,
        source: str = "typed",
        force_simulate: bool = False,
    ) -> ExecutionResult:
        """Create a simulation result (default) OR one pending immutable ActionPlan if armed."""
        eff_args = dict(args or {})

        if force_simulate or not self.armed:
            sim_msg = self._simulate_text(action, target_app, eff_args)
            return ExecutionResult(
                status=ActionStatus.SIMULATED,
                action=action,
                message=f"[SIMULATION] {sim_msg}\nNo desktop action was executed.",
                spoken_message=sim_msg,
                target_app=target_app,
            )

        if action in {"show_desktop", "reopen_closed_tab"}:
            return ExecutionResult(
                status=ActionStatus.UNSUPPORTED,
                action=action,
                message=self._simulate_text(action, target_app, eff_args),
                target_app=target_app,
            )

        # Audio actions bind current default playback endpoint ID & starting values.
        if action in {"volume_up", "volume_down", "mute_system", "unmute_system"}:
            state, err = self._audio.get_state()
            if state is None:
                return ExecutionResult(
                    status=ActionStatus.UNSUPPORTED,
                    action=action,
                    message=err or "Windows audio endpoint unavailable.",
                )
            eff_args["initial_volume"] = state.volume_percent
            eff_args["initial_muted"] = state.muted
            if action == "volume_up":
                target_pct = min(100, state.volume_percent + self.volume_step_percent)
                eff_args["target_volume"] = target_pct
                preview = f"Raise Windows volume from {state.volume_percent}% to {target_pct}%"
            elif action == "volume_down":
                target_pct = max(0, state.volume_percent - self.volume_step_percent)
                eff_args["target_volume"] = target_pct
                preview = f"Lower Windows volume from {state.volume_percent}% to {target_pct}%"
            elif action == "mute_system":
                preview = f"Mute Windows system audio (currently {state.volume_percent}%)"
            else:
                preview = f"Unmute Windows system audio (currently {state.volume_percent}%)"
            return self._store_plan(
                action=action,
                target_app=None,
                target=None,
                endpoint_id=state.endpoint_id,
                args=eff_args,
                source=source,
                preview_text=preview,
                side_effects=(
                    "Changes Windows default playback endpoint (may affect headphones).",
                ),
            )

        if action == "close_application":
            return self._propose_close(target_app, eff_args.get("which", ""), source)

        # Resolve window target (never guesses or targets JARVIS itself!).
        target_win: WindowIdentity | None = None
        if action in {"next_tab", "previous_tab", "select_tab", "new_tab"}:
            with self._lock:
                pinned = self._pinned_browser
            if pinned is not None:
                ok, err = self._windows.verify_identity(pinned)
                if not ok:
                    return ExecutionResult(
                        status=ActionStatus.FAILED,
                        action=action,
                        message=(
                            f"Pinned browser changed ({err}). "
                            "Re-select with /control target chrome|edge."
                        ),
                        error_code="stale_target",
                    )
                target_win = pinned
                target_app = pinned.app_id
            elif action in self._auto_actions:
                target_win, why = self._browser_in_use()
                if target_win is None:
                    return ExecutionResult(
                        status=ActionStatus.DENIED,
                        action=action,
                        message=why,
                        error_code="no_browser_target",
                    )
                target_app = target_win.app_id
            else:
                return ExecutionResult(
                    status=ActionStatus.DENIED,
                    action=action,
                    message=(
                        "Select a browser target first with /control target chrome "
                        "or /control target edge."
                    ),
                    error_code="no_browser_target",
                )
        elif action == "previous_application":
            with self._lock:
                prev = self._previous_app
            if prev is None:
                return ExecutionResult(
                    status=ActionStatus.DENIED,
                    action=action,
                    message="No verified previous application is recorded in this session yet.",
                )
            target_win = prev
            target_app = prev.app_id
        elif action in {
            "open_application",
            "focus_application",
            "minimize_window",
            "maximize_window",
            "restore_window",
        }:
            if app_spec(target_app) is None:
                return ExecutionResult(
                    status=ActionStatus.DENIED,
                    action=action,
                    message="Specify an approved application name first.",
                )
            display = app_name(target_app)
            with self._lock:
                pinned_app = self._pinned_apps.get(target_app)
            if pinned_app is not None:
                ok_pin, reason_pin = self._windows.verify_identity(pinned_app)
                if not ok_pin:
                    with self._lock:
                        self._pinned_apps.pop(target_app, None)
                    return ExecutionResult(
                        status=ActionStatus.FAILED,
                        action=action,
                        message=(
                            f"Pinned {display} window changed ({reason_pin}). "
                            "Re-select it before running this action."
                        ),
                        target_app=target_app,
                        error_code="stale_target",
                    )
                target_win = pinned_app
            else:
                wins = self._windows.list_windows(app_id=target_app)
                if not wins:
                    if action == "open_application":
                        target_win = None
                    else:
                        return ExecutionResult(
                            status=ActionStatus.DENIED,
                            action=action,
                            message=(
                                f"{display} is not currently open. "
                                f"Say 'Open {display}' to launch it."
                            ),
                            target_app=target_app,
                        )
                elif len(wins) == 1:
                    target_win = wins[0]
                elif action in self._auto_actions:
                    target_win = self._nearest_window(wins, action)
                else:
                    return ExecutionResult(
                        status=ActionStatus.DENIED,
                        action=action,
                        message=(
                            f"Multiple eligible {display} windows found ({len(wins)}). "
                            "Select a specific target window first; no window was auto-selected."
                        ),
                        target_app=target_app,
                        error_code="ambiguous_target",
                    )

        display = app_name(target_app)
        label = target_win.label if target_win else display
        if action == "next_tab":
            preview = f"Next tab in {label}"
            effects = (f"Will bring {display} to the foreground.",)
        elif action == "previous_tab":
            preview = f"Previous tab in {label}"
            effects = (f"Will bring {display} to the foreground.",)
        elif action == "select_tab":
            preview = f"Switch to tab {eff_args.get('tab_index')} in {label}"
            effects = (f"Will bring {display} to the foreground.",)
        elif action == "new_tab":
            preview = f"Open one new tab in {label}"
            effects = (f"Will bring {display} to the foreground.",)
        else:
            preview = f"{action.replace('_', ' ').title()}: {label}"
            effects = (f"Will interact with {display} only.",)

        return self._store_plan(
            action=action,
            target_app=target_app,
            target=target_win,
            endpoint_id=None,
            args=eff_args,
            source=source,
            preview_text=preview,
            side_effects=effects,
        )

    def _propose_close(self, app_id: str | None, which: str, source: str) -> ExecutionResult:
        """`which`: "" = the app's only window, "front" = the one in front, "all" = every one."""
        def _no(message: str, code: str | None = None) -> ExecutionResult:
            return ExecutionResult(
                ActionStatus.DENIED, "close_application", message, target_app=app_id,
                error_code=code,
            )

        if app_spec(app_id) is None:
            return _no("Which app should I close? Please say its name.")
        name = app_name(app_id)
        wins = [w for w in self._windows.list_windows(app_id=app_id) if not is_windows_desktop(w)]
        if which == "front":
            front = self._windows.get_foreground()
            wins = [w for w in wins if w.hwnd == front]
        if not wins:
            return _no(f"I see no open {name} window that I can close.")
        if any(is_terminal_window(w) for w in wins):
            return _no(
                "I do not close terminal windows, because something may be running in them."
            )
        if len(wins) > 1 and which != "all":  # Tabs and work could be lost, so never pick one.
            return _no(
                f"{name} has {len(wins)} windows open. Say close all {name} windows, or click "
                "the one you mean and say close this window.",
                "ambiguous_target",
            )
        what = wins[0].label if len(wins) == 1 else f"all {len(wins)} {name} windows"
        return self._store_plan(
            action="close_application",
            target_app=app_id,
            target=wins[0],
            endpoint_id=None,
            args={"windows": tuple(wins)},
            source=source,
            preview_text=f"Close {what}",
            side_effects=("Asks the app to close, like its X button. Never forced.",),
        )

    def _close_all(self, plan: ActionPlan) -> ExecutionResult:
        """Close the windows bound to the plan, and stop at the first one that stays open."""
        windows: tuple[WindowIdentity, ...] = plan.args["windows"]
        for done, win in enumerate(windows):
            if done and not self.armed:
                return ExecutionResult(
                    ActionStatus.CANCELLED, plan.action,
                    f"Stopped. I closed {done} of {len(windows)} windows.", dispatched=True,
                )
            res = self._windows.close_window(win)
            if res.status != ActionStatus.VERIFIED:
                return replace(
                    res, message=f"I closed {done} of {len(windows)} windows. {res.message}"
                ) if done else res
            with self._lock:
                if self._pinned_browser and self._pinned_browser.hwnd == win.hwnd:
                    self._pinned_browser = None
                if (pin := self._pinned_apps.get(win.app_id)) and pin.hwnd == win.hwnd:
                    del self._pinned_apps[win.app_id]
        if len(windows) == 1:
            return res
        return replace(
            res, message=f"Closed all {len(windows)} {app_name(plan.target_app)} windows."
        )

    def propose_task(
        self,
        action: str,
        *,
        preview: str,
        execute: Callable[[], ExecutionResult],
        side_effects: tuple[str, ...] = (),
        source: str = "typed",
        force_simulate: bool = False,
    ) -> ExecutionResult:
        """Put one trusted in-process Phase 6 task behind the same `/confirm <id>` gate.

        `execute` is built only by JARVIS code from validated arguments (never from model or
        document text) and must revalidate its own target right before acting.
        """
        if force_simulate or not self.armed:
            sim = f"Simulation only. I would: {preview}"
            return ExecutionResult(
                status=ActionStatus.SIMULATED,
                action=action,
                message=f"[SIMULATION] {sim}\nNothing was changed.",
                spoken_message=sim,
            )
        return self._store_plan(
            action=action,
            target_app=None,
            target=None,
            endpoint_id=None,
            args={},
            source=source,
            preview_text=preview,
            side_effects=side_effects,
            task=execute,
        )

    @staticmethod
    def _nearest_window(wins: list[WindowIdentity], action: str) -> WindowIdentity:
        """The app's front-most window. Windows lists them front to back."""
        if action == "minimize_window":
            return next((w for w in wins if w.window_state != "minimized"), wins[0])
        return wins[0]

    def _browser_in_use(self) -> tuple[WindowIdentity | None, str]:
        """The browser window in front, or the only one open. Never a guess between several."""
        wins = [w for w in self._windows.list_windows() if w.app_id in SUPPORTED_BROWSER_IDS]
        front = self._windows.get_foreground()
        chosen = next((w for w in wins if w.hwnd == front), None)
        if chosen is None and len(wins) == 1:
            chosen = wins[0]
        if chosen is not None:
            return chosen, ""
        if not wins:
            return None, "No Chrome or Edge window is open."
        return None, "Several browser windows are open. Click the one you mean, then ask again."

    def _store_plan(
        self,
        *,
        action: str,
        target_app: str | None,
        target: WindowIdentity | None,
        endpoint_id: str | None,
        args: dict[str, Any],
        source: str,
        preview_text: str,
        side_effects: tuple[str, ...],
        task: Callable[[], ExecutionResult] | None = None,
    ) -> ExecutionResult:
        now = self._clock()
        with self._lock:
            req_id = self._next_request_id
            self._next_request_id += 1
            plan = ActionPlan(
                request_id=req_id,
                action=action,
                target_app=target_app,
                target_hwnd=target.hwnd if target else None,
                target_pid=target.pid if target else None,
                target_create_time=target.create_time if target else None,
                endpoint_id=endpoint_id,
                args=args,
                source=source,
                expected_foreground_hwnd=self._windows.get_foreground(),
                session_generation=self._generation,
                created_at_mono=now,
                expires_at_mono=now + self.confirmation_timeout_s,
                preview_text=preview_text,
                side_effects=side_effects,
            )
            self._pending = plan
            self._pending_task = task
            run_now = action in self._auto_actions

        if run_now:  # The owner's standing permission replaces only the typing.
            result = self.confirm(req_id)
            with self._lock:
                if self._pending is plan:  # Another action was running; never run this later.
                    self._pending = self._pending_task = None
            return result

        effects_line = " ".join(side_effects)
        msg = (
            f"[{req_id}] {preview_text}\n"
            f"{effects_line}\n"
            f"Type /confirm {req_id} within {self.confirmation_timeout_s:.0f} seconds, or /cancel."
        )
        return ExecutionResult(
            status=ActionStatus.AWAITING_CONFIRMATION,
            action=action,
            message=msg,
            spoken_message=f"Ready to {preview_text}. Confirm in the terminal.",
            target_app=target_app,
            request_id=req_id,
        )

    def confirm(self, raw_request_id: int) -> ExecutionResult:
        """Consume a single pending immutable plan by exact ID and dispatch at most once."""
        if not self._exec_lock.acquire(blocking=False):
            return ExecutionResult(
                status=ActionStatus.DENIED,
                action="confirm",
                message="Another desktop action is currently executing.",
            )
        try:
            with self._lock:
                plan = self._pending
                armed = self._armed
                current_gen = self._generation
                if not armed:
                    self._pending = None
                    return ExecutionResult(
                        status=ActionStatus.DENIED,
                        action="confirm",
                        message="Live control is off. Nothing was executed.",
                    )
                if plan is None:
                    return ExecutionResult(
                        status=ActionStatus.DENIED,
                        action="confirm",
                        message="No pending action is waiting for confirmation.",
                    )
                if plan.request_id != raw_request_id:
                    return ExecutionResult(
                        status=ActionStatus.DENIED,
                        action=plan.action,
                        message=(
                            f"Request ID {raw_request_id} does not match pending "
                            f"action [{plan.request_id}]. Nothing executed."
                        ),
                    )
                # Consume immediately so a second/concurrent confirm can NEVER double-dispatch.
                self._pending = None
                task, self._pending_task = self._pending_task, None
                if plan.session_generation != current_gen:
                    return ExecutionResult(
                        status=ActionStatus.CANCELLED,
                        action=plan.action,
                        message="Pending action belonged to an earlier session.",
                        request_id=plan.request_id,
                    )
                if self._clock() > plan.expires_at_mono:
                    return ExecutionResult(
                        status=ActionStatus.EXPIRED,
                        action=plan.action,
                        message=f"Pending action [{plan.request_id}] expired. Request it again.",
                        request_id=plan.request_id,
                    )

            if task is not None:
                try:
                    res = task()
                except Exception as exc:  # A failed task must never crash the session.
                    res = ExecutionResult(
                        status=ActionStatus.FAILED,
                        action=plan.action,
                        message=f"Could not complete this step: {type(exc).__name__}: {exc}",
                    )
                return replace(res, request_id=plan.request_id)
            return replace(self._dispatch_plan(plan), request_id=plan.request_id)
        finally:
            self._exec_lock.release()

    def _dispatch_plan(self, plan: ActionPlan) -> ExecutionResult:
        # Audio endpoint actions
        if plan.action in {"volume_up", "volume_down", "mute_system", "unmute_system"}:
            assert plan.endpoint_id is not None
            current, err = self._audio.get_state()
            if current is None or current.endpoint_id != plan.endpoint_id:
                return ExecutionResult(
                    status=ActionStatus.FAILED,
                    action=plan.action,
                    message=err or "Playback endpoint changed before confirmation.",
                    request_id=plan.request_id,
                    error_code="endpoint_changed",
                )
            if (
                current.volume_percent != plan.args.get("initial_volume")
                or current.muted != plan.args.get("initial_muted")
            ):
                return ExecutionResult(
                    status=ActionStatus.FAILED,
                    action=plan.action,
                    message="Windows volume changed externally before confirmation; preview again.",
                    request_id=plan.request_id,
                    error_code="external_change",
                )
            if plan.action in {"volume_up", "volume_down"}:
                tgt = int(plan.args["target_volume"])
                ok, after, a_err = self._audio.set_volume(plan.endpoint_id, tgt)
                if ok and after is not None:
                    return ExecutionResult(
                        status=ActionStatus.VERIFIED,
                        action=plan.action,
                        message=f"Windows volume is now {after.volume_percent}%.",
                        request_id=plan.request_id,
                        dispatched=True,
                    )
                return ExecutionResult(
                    status=ActionStatus.UNVERIFIED,
                    action=plan.action,
                    message=a_err or "Could not verify Windows volume change.",
                    request_id=plan.request_id,
                    dispatched=True,
                )
            want_mute = plan.action == "mute_system"
            ok, after, a_err = self._audio.set_mute(plan.endpoint_id, want_mute)
            if ok and after is not None:
                word = "muted" if want_mute else "unmuted"
                return ExecutionResult(
                    status=ActionStatus.VERIFIED,
                    action=plan.action,
                    message=f"Windows system audio is now {word}.",
                    request_id=plan.request_id,
                    dispatched=True,
                )
            return ExecutionResult(
                status=ActionStatus.UNVERIFIED,
                action=plan.action,
                message=a_err or "Could not verify Windows mute change.",
                request_id=plan.request_id,
                dispatched=True,
            )

        # Open app (trusted local executable OR exact bound existing window; never existing[0]).
        if plan.action == "open_application":
            assert plan.target_app is not None
            bound_target: WindowIdentity | None = None
            if plan.target_hwnd is not None and plan.target_pid is not None:
                bound_target = WindowIdentity(
                    hwnd=plan.target_hwnd,
                    pid=plan.target_pid,
                    create_time=plan.target_create_time or 0.0,
                    app_id=plan.target_app,
                    process_name="",
                )
                ok_open, reason_open = self._windows.verify_identity(bound_target)
                if not ok_open:
                    return ExecutionResult(
                        status=ActionStatus.FAILED,
                        action=plan.action,
                        message=(
                            f"Bound target window changed before confirmation ({reason_open}). "
                            "Re-select it before trying again."
                        ),
                        request_id=plan.request_id,
                        target_app=plan.target_app,
                        error_code="stale_target",
                    )
            try:
                res = self._windows.open_app(plan.target_app, target=bound_target)  # type: ignore[call-arg]
            except TypeError:
                # Backward compatibility for simple fake adapters implementing open_app(app_id).
                res = self._windows.open_app(plan.target_app)
            if res.status == ActionStatus.VERIFIED:
                wins = self._windows.list_windows(app_id=plan.target_app)
                if len(wins) == 1:
                    with self._lock:
                        self._previous_app = wins[0]
            return res

        if plan.action == "close_application":
            return self._close_all(plan)

        # All remaining actions require a verified bound WindowIdentity.
        if plan.target_hwnd is None or plan.target_pid is None or plan.target_app is None:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action=plan.action,
                message="Window target missing from confirmed plan.",
                request_id=plan.request_id,
            )
        identity = WindowIdentity(
            hwnd=plan.target_hwnd,
            pid=plan.target_pid,
            create_time=plan.target_create_time or 0.0,
            app_id=plan.target_app,
            process_name="",
        )
        ok, reason = self._windows.verify_identity(identity)
        if not ok:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action=plan.action,
                message=(
                    f"The window changed before confirmation ({reason}). "
                    "Please select it again."
                ),
                request_id=plan.request_id,
                target_app=plan.target_app,
                error_code="stale_target",
            )

        # Refresh live window metadata (e.g. window_state) for the verified target.
        for live_win in self._windows.list_windows(app_id=plan.target_app):
            if (
                live_win.hwnd == identity.hwnd
                and live_win.pid == identity.pid
                and abs(live_win.create_time - identity.create_time) <= 1.0
            ):
                identity = live_win
                break

        if plan.action in {"focus_application", "previous_application"}:
            prior_hwnd = plan.expected_foreground_hwnd
            prior_win: WindowIdentity | None = None
            if prior_hwnd is not None and prior_hwnd != identity.hwnd:
                for cand in self._windows.list_windows():
                    if cand.hwnd == prior_hwnd:
                        prior_win = cand
                        break
            res = self._windows.focus_window(identity)
            if res.status == ActionStatus.VERIFIED and prior_win is not None:
                with self._lock:
                    self._previous_app = prior_win
            return res
        if plan.action == "minimize_window":
            return self._windows.set_window_state(identity, "minimized")
        if plan.action == "maximize_window":
            return self._windows.set_window_state(identity, "maximized")
        if plan.action == "restore_window":
            return self._windows.set_window_state(identity, "normal")

        # Browser tab actions: bring verified browser forward first.
        focus_res = self._windows.focus_window(identity)
        if focus_res.status == ActionStatus.FAILED:
            return focus_res
        if focus_res.status == ActionStatus.UNVERIFIED:
            display = APPROVED_APP_SPECS[plan.target_app].display_name
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action=plan.action,
                message=(
                    f"Windows did not let JARVIS bring {display} to the front, "
                    "so no tab was changed."
                ),
                request_id=plan.request_id,
                target_app=plan.target_app,
                error_code="wrong_foreground",
            )

        if plan.action == "next_tab":
            return self._browser.next_tab(identity)
        if plan.action == "previous_tab":
            return self._browser.previous_tab(identity)
        if plan.action == "select_tab":
            return self._browser.select_tab(identity, int(plan.args["tab_index"]))
        if plan.action == "new_tab":
            return self._browser.new_tab(identity)

        return ExecutionResult(
            status=ActionStatus.DENIED,
            action=plan.action,
            message=f"Unsupported action: {plan.action}",
            request_id=plan.request_id,
        )
