"""Background mode: "Hey JARVIS" with a tray icon and no terminal."""

from __future__ import annotations

import gc
import queue
import sys
from collections.abc import Sequence
from typing import Any

from jarvis.ai.ollama_client import server_manager_for
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import JarvisConfig
from jarvis.core.logging_config import get_logger
from jarvis.interfaces.cli import _CliSessionState
from jarvis.interfaces.control_window import ControlWindow, WindowModel
from jarvis.interfaces.screen import HIDDEN, Screen
from jarvis.interfaces.tray import (
    LOOKS,
    MenuItem,
    TrayIcon,
    end_running_copy,
    running_copy_started,
    show_running_copy,
)
from jarvis.personal.profile import Profile
from jarvis.runtime.lifecycle import StartWithWindows, already_listening, changed_since
from jarvis.runtime.state import RuntimeState

logger = get_logger("interfaces.background")

S = RuntimeState
_DEAF = {S.STOPPED, S.STARTING, S.PAUSED, S.MUTED, S.ERROR}


class BackgroundApp:
    """Joins the voice runtime, the tray icon and the typed window around one session."""

    def __init__(
        self,
        config: JarvisConfig,
        *,
        session: Any = None,
        tray_factory: Any = TrayIcon,
        window_factory: Any = ControlWindow,
        screen_factory: Any = Screen,
        startup: StartWithWindows | None = None,
        profile: Profile | None = None,
    ) -> None:
        self.config = config
        self.session = session or _CliSessionState(
            config,
            JarvisAssistant(
                config, server=server_manager_for(config.ollama), profile=profile
            ),
        )
        self.session.confirm_timeout_s = float(config.background.confirmation_timeout_seconds)
        self.events: queue.Queue[str] = queue.Queue()
        self.model = WindowModel(self.session, on_exit=self.request_exit)
        self.session.show = self._notice
        self.session.assistant.notify = lambda text: self.model.write(f"JARVIS: {text}\n")
        self.startup = startup or StartWithWindows(config.project_root)
        self._window_factory = window_factory
        self.window: Any = None
        self.screen = screen_factory(
            lambda: self.session.runtime, menu=self.menu, on_type=self.open_window,
            on_close=self.session.close_down, on_change=self._screen_changed,
        )
        self.tray = tray_factory(
            menu=self.menu, on_open=self._show_screen, on_stop=self.emergency_stop,
            on_away=self._away, on_back=self._back, on_end=self.request_exit,
            hotkey=config.interruption.stop_hotkey_enabled,
        )

    # --- Called from any thread --------------------------------------------------------------

    def open_window(self) -> None:
        self.events.put("open")

    def _show_screen(self) -> None:
        if self.session.screen is None:
            self.open_window()  # It could not start, so there is still something to use.
        else:
            self.screen.change("show")

    def request_exit(self) -> None:
        self.events.put("exit")

    def emergency_stop(self) -> None:
        self.session.stop_all()
        self.model.write("JARVIS: Stopped. Live control is off.\n")

    def _screen_changed(self) -> None:
        """"Close yourself" takes everything away: the typed window and the icon as well."""
        if self.screen.model.shape == HIDDEN:
            self.events.put("close")
        self._show_or_hide_icon()

    def _show_or_hide_icon(self) -> None:
        runtime = self.session.runtime
        # While it cannot hear "Hey JARVIS", the icon is the only way back, so it stays.
        deaf = runtime is None or runtime.state in _DEAF
        self.tray.set_visible(deaf or self.screen.model.shape != HIDDEN)

    def _notice(self, text: str) -> None:
        self.model.write(text.replace("\a", "") + "\n")
        tts = self.session._tts
        if self.screen.model.shape == HIDDEN and tts is not None and tts.enabled:
            return  # Closed: a reminder is spoken, and no window opens.
        self.open_window()

    def _away(self) -> None:
        if self.session.runtime is not None:
            self.session.runtime.on_lock()
        self.model.clear_history()
        self.events.put("close")

    def _back(self) -> None:
        if self.session.runtime is not None:
            self.session.runtime.on_unlock()

    def _state_changed(self, state: RuntimeState, detail: str) -> None:
        self.tray.set_state(state)
        self._show_or_hide_icon()
        self.screen.refresh()
        if detail:
            self.model.write(f"JARVIS: {detail}\n")
        if state is S.AWAITING_CONFIRMATION:
            self.open_window()

    def _heard(self, who: str, text: str) -> None:
        self.model.write(f"{who}: {text}\n")

    def menu(self) -> Sequence[MenuItem | None]:
        runtime = self.session.runtime
        if runtime is None:
            return [MenuItem("Exit JARVIS", self.request_exit)]
        state = runtime.state
        paused = state in {S.PAUSED, S.MUTED}
        starts = self.startup.is_ours()
        return [
            MenuItem(LOOKS[state][0]),
            MenuItem("Type to JARVIS", self.open_window),
            MenuItem("Show JARVIS", self._show_screen)
            if self.screen.model.shape == HIDDEN
            else MenuItem("Close until I say Hey JARVIS", self.session.close_down),
            None,
            MenuItem("Listen now", None if paused else runtime.listen_now),
            MenuItem("Stop speaking", runtime.stop_speaking),
            MenuItem("Cancel waiting action", self.session.cancel_all),
            MenuItem(
                "Stop everything" + ("\tCtrl+Alt+J" if self.tray.hotkey_ready else ""),
                self.emergency_stop,
            ),
            None,
            MenuItem("Resume listening", runtime.resume)
            if state is S.PAUSED else MenuItem(
                "Pause listening", None if state is S.MUTED else runtime.pause
            ),
            MenuItem(
                "Mute microphone", runtime.resume if state is S.MUTED else runtime.mute,
                checked=state is S.MUTED,
            ),
            MenuItem("Status", self._show_status),
            MenuItem("Start with Windows", self._toggle_startup, checked=starts),
            None,
            MenuItem("Exit JARVIS", self.request_exit),
        ]

    def _show_status(self) -> None:
        self.model.write(f"{self.session.runtime.status_text()}\n")
        self.open_window()

    def _toggle_startup(self) -> None:
        on = self.startup.is_ours()
        self.model.write(f"JARVIS: {self.startup.disable() if on else self.startup.enable()}\n")
        self.open_window()

    # --- Main thread -------------------------------------------------------------------------

    def run(self, *, muted: bool = False) -> int:
        muted = muted or self.config.background.start_muted
        started = running_copy_started() if already_listening() else 0.0
        if started and changed_since(started, self.config.project_root):
            # The owner started JARVIS after an update: the old version makes room for it.
            if not end_running_copy():
                return _refuse(
                    "An older JARVIS is still running and did not close. Choose Exit JARVIS in "
                    "its menu, then start it again."
                )
        if already_listening():
            if show_running_copy():
                return 0  # It was only closed, so it shows itself again.
            return _refuse("JARVIS is already listening in another window or in the background.")
        if not self.tray.start():
            return _refuse("The tray icon could not start, so background mode was not started.")
        if self.screen.start():
            self.session.screen = self.screen
        try:
            ok, message = self.session.start_hands_free(
                muted=muted, on_text=self._heard, on_state=self._state_changed,
                on_called=self.screen.called,
                confirm_hint="Type the confirmation in the JARVIS window.",
            )
            if not ok:
                return _refuse(message)
            print(f"JARVIS: {message}")
            self.model.write(f"JARVIS: {message}\n")
            if note := self.session.apply_startup():
                self.model.write(f"JARVIS: {note}\n")
            self._loop()
            return 0
        finally:
            self._close_window()
            self.session.close()
            self.screen.stop()
            self.tray.stop()

    def _loop(self) -> None:
        while True:
            try:
                # Sleep fully while no window is open.
                event = self.events.get(timeout=0.05 if self.window is not None else None)
            except queue.Empty:
                event = ""
            if event == "exit":
                return
            if event == "open" and self.window is None:
                self.window = self._window_factory(self.model)
            if event == "close":
                self._close_window()
            if self.window is not None:
                if not self.window.closed:
                    self.window.pump()
                if self.window.closed:
                    self._close_window()

    def _close_window(self) -> None:
        window, self.window = self.window, None
        if window is not None:
            window.close()
            del window
            gc.collect()  # Tk objects must be freed on this thread.


def _refuse(message: str) -> int:
    """Say why it did not start, also when there is no console to print to."""
    print(f"JARVIS: {message}")
    if sys.stdout is None:
        import win32api

        win32api.MessageBox(0, message, "JARVIS", 0x40)
    return 1


def run_background(
    config: JarvisConfig, *, muted: bool = False, profile: Profile | None = None
) -> int:
    return BackgroundApp(config, profile=profile).run(muted=muted)
