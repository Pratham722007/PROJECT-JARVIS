"""Offline tests for background mode: tray states, window, startup shortcut, one instance."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from hands_free_fakes import Rig
from jarvis.automation.targets import WindowIdentity
from jarvis.interfaces.background import BackgroundApp
from jarvis.interfaces.control_window import ControlWindow, WindowModel
from jarvis.interfaces.tray import LOOKS, PresenceTracker, draw_icon
from jarvis.runtime.lifecycle import SingleInstance, StartWithWindows
from jarvis.runtime.state import RuntimeState
from test_automation import FakeWindowsAdapter


class FakeTray:
    hotkey_ready = True

    def __init__(self, **callbacks: Any) -> None:
        self.callbacks = callbacks
        self.states: list[RuntimeState] = []
        self.visible = True

    def start(self) -> bool:
        return True

    def set_state(self, state: RuntimeState) -> None:
        self.states.append(state)

    def set_visible(self, visible: bool) -> None:
        self.visible = visible

    def stop(self) -> None:
        return None


def _app(tmp_path: Path) -> tuple[BackgroundApp, Rig]:
    target = WindowIdentity(11, 5, 1.0, "calculator", "x", label="Calculator")
    windows = FakeWindowsAdapter(windows=[target])
    rig = Rig(windows).start()
    app = BackgroundApp(
        rig.session.config, session=rig.session, tray_factory=FakeTray,
        startup=StartWithWindows(rig.session.config.project_root, folder=tmp_path),
    )
    rig.runtime._on_state = app._state_changed
    return app, rig


def _until(check: Any) -> None:
    deadline = time.monotonic() + 3
    while not check() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert check()


def test_every_state_has_its_own_words_and_a_visible_icon() -> None:
    assert set(LOOKS) == set(RuntimeState)
    for state in RuntimeState:
        assert len(draw_icon(state)) == 32 * 32 * 4
    hearing = draw_icon(RuntimeState.LISTENING)
    assert hearing != draw_icon(RuntimeState.MUTED) != draw_icon(RuntimeState.STANDBY)


def test_wake_up_behind_the_lock_screen_stays_away() -> None:
    seen: list[str] = []
    presence = PresenceTracker(lambda: seen.append("away"), lambda: seen.append("back"))
    presence.set(asleep=True)
    presence.set(locked=True)
    presence.set(asleep=False)
    assert seen == ["away"]
    presence.set(locked=False)
    assert seen == ["away", "back"]


def test_only_one_copy_can_listen() -> None:
    first, second = SingleInstance("Local\\JARVIS-test"), SingleInstance("Local\\JARVIS-test")
    assert first.acquire() and not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


def test_start_with_windows_is_reversible_and_leaves_other_files_alone(tmp_path: Path) -> None:
    startup = StartWithWindows(Path("D:/somewhere"), folder=tmp_path)
    assert not startup.is_ours()
    assert "will start" in startup.enable() and startup.is_ours()
    assert "no longer" in startup.disable() and not startup.path.exists()
    startup.path.write_bytes(b"someone else's file")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(startup, "is_ours", lambda: False)
        assert "not mine" in startup.enable() and "not mine" in startup.disable()
    assert startup.path.read_bytes() == b"someone else's file"


class FakeTask:
    """Task Scheduler in miniature."""

    def __init__(self, *, refuses: bool = False) -> None:
        self.now: tuple[str, str] | None = None
        self.refuses = refuses

    def read(self) -> tuple[str, str] | None:
        return self.now

    def save(self, target: str, arguments: str, _working_directory: str) -> None:
        if self.refuses:
            raise PermissionError
        self.now = (target, arguments)

    def remove(self) -> None:
        self.now = None


def test_sign_in_task_replaces_the_slow_shortcut(tmp_path: Path) -> None:
    old = StartWithWindows(Path("D:/somewhere"), folder=tmp_path)
    old.enable()
    task = FakeTask()
    startup = StartWithWindows(Path("D:/somewhere"), folder=tmp_path, task=task)
    assert startup.is_ours() and not startup.at_once()
    assert "as soon as you sign in" in startup.enable()
    assert startup.at_once() and startup.is_ours() and not startup.path.exists()
    assert "no longer" in startup.disable()
    assert task.now is None and not startup.is_ours()


def test_shortcut_stays_when_windows_refuses_the_task(tmp_path: Path) -> None:
    startup = StartWithWindows(Path("D:/somewhere"), folder=tmp_path, task=FakeTask(refuses=True))
    assert "after your other start-up programs" in startup.enable()
    assert startup.is_ours() and not startup.at_once() and startup.path.exists()


def test_a_foreign_task_with_the_same_name_is_left_alone(tmp_path: Path) -> None:
    task = FakeTask()
    task.now = ("C:/other.exe", "")
    startup = StartWithWindows(Path("D:/somewhere"), folder=tmp_path, task=task)
    assert not startup.is_ours() and "does not start" in startup.disable()
    startup.enable()
    assert task.now == ("C:/other.exe", "") and startup.path.exists()


def test_lock_notices_are_asked_for_until_windows_is_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import win32ts

    from jarvis.interfaces import tray

    asked: list[int] = []

    def _register(hwnd: int, _how: int) -> None:
        asked.append(hwnd)
        if len(asked) < 3:
            raise OSError("not ready")

    monkeypatch.setattr(win32ts, "WTSRegisterSessionNotification", _register)
    monkeypatch.setattr(tray.time, "sleep", lambda _s: None)
    tray._watch_session(7)
    assert asked == [7, 7, 7]
    asked.clear()
    with pytest.raises(OSError):
        tray._watch_session(7, tries=2)


def test_window_shows_the_approval_and_only_the_typed_id_runs_it(tmp_path: Path) -> None:
    app, rig = _app(tmp_path)
    auto = rig.session.get_automation()
    auto.arm()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    assert app.events.get_nowait() == "open"
    number, preview, left = app.model.approval()
    assert "alculator" in preview and 0 < left <= 30
    app.model.submit("yes")
    _until(lambda: not rig.runtime._jobs.empty())
    rig.session.assistant.ai.stream_chat = lambda *_a, **_k: iter(())
    rig.work()
    app.model.submit(f"/confirm {number + 7}")
    _until(lambda: not rig.runtime._jobs.empty())
    rig.work()
    assert auto._windows.calls == []


def test_window_confirmation_uses_the_same_gate(tmp_path: Path) -> None:
    app, rig = _app(tmp_path)
    auto = rig.session.get_automation()
    auto.arm()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    app.model.submit(f"/confirm {app.model.approval()[0]}")
    _until(lambda: not rig.runtime._jobs.empty())
    rig.work()
    assert auto._windows.calls == [("open_app", "calculator")]
    assert app.model.approval() is None


def test_lock_clears_the_window_and_the_approval(tmp_path: Path) -> None:
    app, rig = _app(tmp_path)
    rig.session.get_automation().arm()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    app.model.write("private answer\n")
    app._away()
    assert app.model.approval() is None and not app.model.history
    assert not rig.session.get_automation().armed
    app._back()
    assert not rig.session.get_automation().armed


def test_menu_matches_the_state(tmp_path: Path) -> None:
    app, rig = _app(tmp_path)

    def _items() -> dict[str, Any]:
        return {item.text: item for item in app.menu() if item is not None}

    assert _items()["Pause listening"].action is not None
    _items()["Mute microphone"].action()
    assert not rig.stream.is_open
    muted = _items()
    assert muted["Mute microphone"].checked and muted["Listen now"].action is None
    muted["Mute microphone"].action()
    assert rig.stream.is_open
    _items()["Start with Windows"].action()
    assert _items()["Start with Windows"].checked
    _items()["Start with Windows"].action()
    assert not _items()["Start with Windows"].checked


def test_hidden_window_builds_types_and_closes(tmp_path: Path) -> None:
    app, rig = _app(tmp_path)
    rig.session.get_automation().arm()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    window = ControlWindow(app.model, visible=False)
    try:
        assert "/confirm" in window.approval.cget("text") and window.entry.get() == ""
        window.entry.insert(0, "/cancel")
        window._enter(None)
        window.pump()
        assert app.model.approval() is None and window.entry.get() == ""
        assert "Cancelled" in window.log.get("1.0", "end")
    finally:
        window.close()


def test_exit_from_the_window_ends_the_loop(tmp_path: Path) -> None:
    app, _rig = _app(tmp_path)
    app.model.submit("/exit")
    app._loop()


def test_history_is_memory_only_and_bounded(tmp_path: Path) -> None:
    model = WindowModel(Rig().session, on_exit=lambda: None)
    for number in range(3000):
        model.write(f"{number}\n")
    assert len(model.history) == 400


def test_tray_stop_disarms_and_clears(tmp_path: Path) -> None:
    app, rig = _app(tmp_path)
    rig.session.get_automation().arm()
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    app.emergency_stop()
    auto = rig.session.get_automation()
    assert not auto.armed and auto.pending_plan is None and rig.voice.stops


def test_background_starts_with_live_control_off(tmp_path: Path) -> None:
    app, rig = _app(tmp_path)
    assert not rig.session.get_automation().armed
    assert rig.session.confirm_timeout_s == app.config.background.confirmation_timeout_seconds
