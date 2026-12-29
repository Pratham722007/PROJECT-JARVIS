"""The owner's start-up defaults: ready to act on speech, with file changes still confirmed."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from hands_free_fakes import Rig
from jarvis.automation.controller import EVERYDAY_ACTIONS, AutomationController
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import WindowIdentity
from jarvis.core.config import StartupConfig, load_config
from jarvis.files.sandbox import FileScope
from jarvis.interfaces import cli
from test_automation import FakeAudioAdapter, FakeBrowserAdapter, FakeWindowsAdapter

CHROME = WindowIdentity(21, 7, 1.0, "chrome", "x", label="Chrome")
EDGE = WindowIdentity(22, 8, 1.0, "edge", "x", label="Edge")


class _Launcher:
    def __init__(self) -> None:
        self.opened: list[str] = []

    def open_url(self, app_id: str, url: str) -> ExecutionResult:
        self.opened.append(url)
        return ExecutionResult(ActionStatus.VERIFIED, "open_url", "Opened the page.")


def _ready(windows: FakeWindowsAdapter, **startup: Any) -> Rig:
    """A session after `apply_startup`, on a pretend desktop."""
    chosen = StartupConfig(hands_free=True, control=True, run_everyday_actions=True)
    rig = Rig(windows, change=lambda c: replace(c, startup=replace(chosen, **startup))).start()
    ctrl = rig.session.get_automation()
    ctrl._browser, ctrl._audio = FakeBrowserAdapter(), FakeAudioAdapter()
    rig.session.get_workflow()._launcher = _Launcher()
    rig.session.apply_startup()
    return rig


def test_shipped_settings_are_the_owners_choice() -> None:
    chosen = load_config(env={}).startup
    assert chosen == StartupConfig(True, True, True, True)
    assert StartupConfig() == StartupConfig(False, False, False, False)


def test_a_session_does_nothing_until_the_real_app_applies_the_settings() -> None:
    windows = FakeWindowsAdapter()
    rig = Rig(windows).start()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    assert "SIMULATION" in rig.lines[-1][1] and windows.calls == []


def test_spoken_everyday_commands_run_at_once() -> None:
    windows = FakeWindowsAdapter(windows=[CHROME])
    rig = _ready(windows)
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    assert ("open_app", "calculator") in windows.calls
    assert "Opened calculator." in rig.lines[-1][1] and "/confirm" not in rig.lines[-1][1]
    rig.ask("Turn the volume down")
    ctrl = rig.session.get_automation()
    assert ctrl._audio.state.volume_percent == 45
    rig.ask("Next tab")
    assert ctrl._browser.calls == [("next_tab", 21)]
    assert ctrl.pending_plan is None


def test_a_whole_everyday_plan_runs_without_confirmation() -> None:
    rig = _ready(FakeWindowsAdapter(windows=[CHROME]))
    rig.wake_and_ask("Hey Jarvis, open Chrome and search YouTube for Python tutorials")
    launcher = rig.session.get_workflow()._launcher
    assert len(launcher.opened) == 1 and "youtube.com" in launcher.opened[0]
    assert "every step was verified" in rig.lines[-1][1]


def test_file_changes_still_wait_for_a_typed_confirmation(tmp_path: Path) -> None:
    rig = _ready(FakeWindowsAdapter())
    sandbox = rig.session.get_file_service().sandbox
    ok, message = sandbox.grant("study", str(tmp_path), FileScope.WRITE)[:2]
    assert ok, message
    rig.wake_and_ask("Hey Jarvis, create folder Physics in study")
    assert list(tmp_path.iterdir()) == []
    pending = rig.session.get_automation().pending_plan
    assert pending is not None and pending.action == "file_change"
    rig.ask("Yes, confirm it")
    assert list(tmp_path.iterdir()) == []


def test_only_everyday_actions_can_ever_skip_the_confirmation() -> None:
    ctrl = AutomationController(windows_adapter=FakeWindowsAdapter())
    ctrl.allow_without_confirmation(EVERYDAY_ACTIONS | {"file_change", "open_workspace"})
    ctrl.arm()
    ran: list[str] = []

    def _task(name: str) -> ExecutionResult:
        ran.append(name)
        return ExecutionResult(ActionStatus.VERIFIED, name, "done")

    for name in ("file_change", "open_workspace", "open_folder"):
        ctrl.propose_task(name, preview=name, execute=lambda name=name: _task(name))
    assert ran == ["open_folder"]


def test_an_action_is_dropped_not_queued_while_another_is_running() -> None:
    windows = FakeWindowsAdapter()
    ctrl = AutomationController(windows_adapter=windows)
    ctrl.allow_without_confirmation(EVERYDAY_ACTIONS)
    ctrl.arm()
    with ctrl._exec_lock:
        result = ctrl.propose("open_application", target_app="calculator")
    assert result.status is ActionStatus.DENIED
    assert ctrl.pending_plan is None and windows.calls == []


@pytest.mark.parametrize(
    ("front", "used"), [(21, 21), (22, 22), (99, None)], ids=["chrome", "edge", "neither"]
)
def test_tabs_use_the_browser_in_front_and_never_guess(front: int, used: int | None) -> None:
    rig = _ready(FakeWindowsAdapter(windows=[CHROME, EDGE], foreground=front))
    rig.wake_and_ask("Hey Jarvis, next tab")
    calls = rig.session.get_automation()._browser.calls
    assert calls == ([] if used is None else [("next_tab", used)])
    if used is None:
        assert "Click the one you mean" in rig.lines[-1][1]


def test_negated_and_questioned_commands_do_nothing() -> None:
    windows = FakeWindowsAdapter(windows=[CHROME])
    rig = _ready(windows)
    rig.wake_and_ask("Hey Jarvis, don't open Calculator")
    rig.ask("Please")
    rig.ask("How do I open Calculator?")
    assert windows.calls == []


def test_locking_turns_control_off_and_unlocking_restores_the_default() -> None:
    rig = _ready(FakeWindowsAdapter())
    ctrl = rig.session.get_automation()
    rig.runtime.on_lock()
    assert not ctrl.armed
    rig.runtime.on_unlock()
    assert ctrl.armed


@pytest.mark.parametrize("when", ["before", "during"])
def test_a_stop_is_never_undone_by_unlocking(when: str) -> None:
    rig = _ready(FakeWindowsAdapter())
    if when == "before":
        rig.session.stop_all()
    rig.runtime.on_lock()
    if when == "during":
        rig.session.stop_all()
    rig.runtime.on_unlock()
    assert not rig.session.get_automation().armed


def test_spoken_stop_turns_control_off() -> None:
    windows = FakeWindowsAdapter()
    rig = _ready(windows)
    rig.wake_and_ask("Hey Jarvis, stop")
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    assert windows.calls == []


def test_confirmation_can_be_kept_for_everything() -> None:
    windows = FakeWindowsAdapter()
    rig = _ready(windows, run_everyday_actions=False)
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    assert windows.calls == [] and "/confirm" in rig.lines[-1][1]


@pytest.mark.parametrize("text_only", [False, True])
def test_the_terminal_applies_the_defaults_unless_started_with_text(
    text_only: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[str] = []

    def _no_input(_prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", _no_input)
    monkeypatch.setattr(
        cli._CliSessionState, "apply_startup", lambda self: seen.append("defaults") or "Ready."
    )
    monkeypatch.setattr(
        cli._CliSessionState, "start_hands_free",
        lambda self, **_: (bool(seen.append("microphone")) or True, "Listening."),
    )
    assert cli.main(["--text"] if text_only else []) == 0
    assert seen == ([] if text_only else ["defaults", "microphone"])
    banner = capsys.readouterr().out
    assert ("Simulation only" in banner) is text_only
