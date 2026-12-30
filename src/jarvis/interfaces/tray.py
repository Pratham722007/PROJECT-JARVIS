"""Notification-area icon, menu, stop shortcut key, and Windows lock/sleep notices."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from jarvis.core.logging_config import get_logger
from jarvis.runtime.state import RuntimeState

logger = get_logger("interfaces.tray")

S = RuntimeState
_GOLD, _GREEN, _BLUE = (224, 178, 72), (92, 214, 128), (96, 170, 255)
_GREY, _RED, _DARK = (130, 130, 138), (236, 84, 84), (18, 20, 26)

# state: (what the tooltip says, colour, symbol). The symbol differs too, not only the colour.
LOOKS: dict[RuntimeState, tuple[str, tuple[int, int, int], str]] = {
    S.STOPPED: ("Off", _GREY, "none"),
    S.STARTING: ("Starting", _GREY, "dots"),
    S.STANDBY: ('Microphone on - waiting for "Hey JARVIS"', _GOLD, "dot"),
    S.WAKE_DETECTED: ("Listening", _GREEN, "disc"),
    S.LISTENING: ("Listening", _GREEN, "disc"),
    S.FOLLOW_UP: ("Listening - no need to say Hey JARVIS", _GREEN, "disc"),
    S.TRANSCRIBING: ("Working", _BLUE, "dots"),
    S.ROUTING: ("Working", _BLUE, "dots"),
    S.THINKING: ("Thinking", _BLUE, "dots"),
    S.AWAITING_CONFIRMATION: ("Waiting for your typed confirmation", _GOLD, "bang"),
    S.EXECUTING: ("Doing the approved action", _BLUE, "dots"),
    S.SPEAKING: ("Speaking", _GOLD, "bars"),
    S.PAUSED: ("Paused - microphone off", _GREY, "bars2"),
    S.MUTED: ("Muted - microphone off", _GREY, "slash"),
    S.ERROR: ("Problem - open JARVIS for details", _RED, "bang"),
    S.SHUTTING_DOWN: ("Closing", _GREY, "none"),
}


def draw_icon(state: RuntimeState, size: int = 32) -> bytes:
    """Return top-down BGRA pixels: a dark disc, a ring in the state colour, and a symbol."""
    _, colour, symbol = LOOKS[state]
    out = bytearray()
    mid = (size - 1) / 2
    for y in range(size):
        for x in range(size):
            dx, dy = (x - mid) / mid, (y - mid) / mid
            r = math.hypot(dx, dy)
            alpha = max(0.0, min(1.0, (1.0 - r) * mid))
            ring = 0.72 <= r <= 0.95
            mark = {
                "dot": r < 0.24,
                "disc": r < 0.52,
                "dots": abs(dy) < 0.15 and min(abs(dx - c) for c in (-0.4, 0.0, 0.4)) < 0.13,
                "bang": abs(dx) < 0.12 and (-0.5 < dy < 0.12 or 0.28 < dy < 0.5),
                "bars": any(
                    abs(dx - c) < 0.09 and abs(dy) < h
                    for c, h in ((-0.36, 0.2), (0.0, 0.46), (0.36, 0.2))
                ),
                "bars2": min(abs(dx - c) for c in (-0.2, 0.2)) < 0.1 and abs(dy) < 0.38,
                "slash": abs(dx + dy) < 0.17 and r < 0.8,
            }.get(symbol, False)
            red, green, blue = colour if ring or mark else _DARK
            out += bytes((blue, green, red, int(alpha * 255)))
    return bytes(out)


@dataclass(frozen=True)
class MenuItem:
    text: str
    action: Callable[[], Any] | None = None  # None shows a line of text.
    checked: bool = False


class PresenceTracker:
    """Combines lock and sleep notices, so waking up behind the lock screen stays silent."""

    def __init__(self, on_away: Callable[[], None], on_back: Callable[[], None]) -> None:
        self._on_away, self._on_back = on_away, on_back
        self._locked = self._asleep = False

    def set(self, *, locked: bool | None = None, asleep: bool | None = None) -> None:
        before = self._locked or self._asleep
        self._locked = self._locked if locked is None else locked
        self._asleep = self._asleep if asleep is None else asleep
        now = self._locked or self._asleep
        if now and not before:
            self._on_away()
        elif before and not now:
            self._on_back()


_WM_TRAY = 0x0400 + 20
_WM_STATE = _WM_TRAY + 1
_WM_HOTKEY = 0x0312
_CLASS = "JarvisTray"
_SHOW_MESSAGE = "JARVIS-show-yourself"
_WM_POWER = 0x0218
_WM_SESSION = 0x02B1
_WM_ENDSESSION = 0x0016
_HOTKEY_ID = 1
_MOD_ALT, _MOD_CONTROL, _MOD_NOREPEAT = 0x1, 0x2, 0x4000


class TrayIcon:
    """Runs its own small window and message loop on one thread."""

    def __init__(
        self,
        *,
        menu: Callable[[], Sequence[MenuItem | None]],
        on_open: Callable[[], None],
        on_stop: Callable[[], None],
        on_away: Callable[[], None],
        on_back: Callable[[], None],
        on_end: Callable[[], None],
        hotkey: bool = True,
    ) -> None:
        self._menu, self._on_open, self._on_stop, self._on_end = menu, on_open, on_stop, on_end
        self._presence = PresenceTracker(on_away, on_back)
        self._want_hotkey = hotkey
        self.hotkey_ready = False
        self._state = S.STARTING
        self._visible = True
        self._added = False
        self._hwnd = 0
        self._icons: dict[RuntimeState, int] = {}
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="jarvis-tray", daemon=True)

    def start(self) -> bool:
        self._thread.start()
        return self._ready.wait(25.0) and bool(self._hwnd)

    def set_state(self, state: RuntimeState) -> None:
        self._state = state
        self._update()

    def set_visible(self, visible: bool) -> None:
        """Take the icon away or bring it back. The stop key and lock notices keep working."""
        self._visible = visible
        self._update()

    def _update(self) -> None:
        import win32gui

        if self._hwnd:
            win32gui.PostMessage(self._hwnd, _WM_STATE, 0, 0)

    def stop(self) -> None:
        import win32con
        import win32gui

        if self._hwnd:
            win32gui.PostMessage(self._hwnd, win32con.WM_CLOSE, 0, 0)
        if self._thread is not threading.current_thread() and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    # --- Tray thread -------------------------------------------------------------------------

    def _run(self) -> None:
        import win32con
        import win32gui

        try:
            self._taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")
            self._show_me = win32gui.RegisterWindowMessage(_SHOW_MESSAGE)
            wc = win32gui.WNDCLASS()
            wc.lpszClassName = f"{_CLASS}{id(self)}"
            wc.lpfnWndProc = self._on_message
            atom = win32gui.RegisterClass(wc)
            hwnd = win32gui.CreateWindow(atom, "JARVIS", 0, 0, 0, 0, 0, 0, 0, 0, None)
            _watch_session(hwnd)
            if self._want_hotkey:
                self.hotkey_ready = _register_hotkey(hwnd)
            self._hwnd = hwnd
            self._show()
        except Exception as exc:
            logger.warning("The tray icon could not start: %s", exc)
            self._ready.set()
            return
        self._ready.set()
        try:
            win32gui.PumpMessages()
        finally:
            for icon in self._icons.values():
                win32gui.DestroyIcon(icon)
            win32gui.UnregisterClass(atom, None)
            _ = win32con

    def _icon(self) -> int:
        if self._state not in self._icons:
            import ctypes

            pixels = draw_icon(self._state)
            create = ctypes.windll.user32.CreateIcon
            create.restype = ctypes.c_void_p
            self._icons[self._state] = create(None, 32, 32, 1, 32, bytes(128), pixels) or 0
        return self._icons[self._state]

    def _show(self) -> None:
        import win32gui

        if not self._visible:
            if self._added:
                self._added = False
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self._hwnd, 0))
            return
        how = win32gui.NIM_MODIFY if self._added else win32gui.NIM_ADD
        tip = f"JARVIS: {LOOKS[self._state][0]}"[:127]
        flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
        try:
            win32gui.Shell_NotifyIcon(how, (self._hwnd, 0, flags, _WM_TRAY, self._icon(), tip))
            self._added = True
        except win32gui.error as exc:
            logger.info("Tray icon update failed: %s", exc)

    def _on_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        import win32con
        import win32gui
        import win32ts

        try:
            if msg == _WM_STATE:
                self._show()
            elif msg == self._taskbar_created:  # Explorer restarted.
                self._added = False
                self._show()
            elif msg == self._show_me:  # JARVIS was started a second time.
                self._on_open()
            elif msg == _WM_TRAY and lparam == win32con.WM_LBUTTONUP:
                self._on_open()
            elif msg == _WM_TRAY and lparam == win32con.WM_RBUTTONUP:
                self._popup(hwnd)
            elif msg == _WM_HOTKEY and wparam == _HOTKEY_ID:
                self._on_stop()
            elif msg == _WM_SESSION and wparam in {7, 8}:
                self._presence.set(locked=wparam == 7)
            elif msg == _WM_POWER and wparam in {0x04, 0x12}:
                self._presence.set(asleep=wparam == 0x04)
            elif msg == _WM_ENDSESSION and wparam:
                self._on_end()
            elif msg == win32con.WM_CLOSE:
                win32ts.WTSUnRegisterSessionNotification(hwnd)
                self._visible = False
                try:
                    self._show()
                except win32gui.error:
                    logger.info("The tray icon was already gone.")
                self._hwnd = 0
                win32gui.DestroyWindow(hwnd)
            elif msg == win32con.WM_DESTROY:
                win32gui.PostQuitMessage(0)
            else:
                return int(win32gui.DefWindowProc(hwnd, msg, wparam, lparam))
        except Exception:
            logger.exception("A tray action failed.")
        return 1 if msg == _WM_POWER else 0

    def _popup(self, hwnd: int) -> None:
        show_menu(hwnd, self._menu())


def _running_copy() -> int:
    """The tray window of a JARVIS that already runs in the background, or 0."""
    import win32gui

    found: list[int] = []
    win32gui.EnumWindows(
        lambda hwnd, _: found.append(hwnd)
        if win32gui.GetClassName(hwnd).startswith(_CLASS) else None, None,
    )
    return found[0] if found else 0


def show_running_copy() -> bool:
    """Ask a JARVIS that already runs in the background to show itself."""
    import win32gui

    if hwnd := _running_copy():
        win32gui.PostMessage(hwnd, win32gui.RegisterWindowMessage(_SHOW_MESSAGE), 0, 0)
    return bool(hwnd)


def running_copy_started() -> float:
    """When the background JARVIS was started (seconds since 1970), or 0.0 if there is none."""
    import psutil
    import win32process

    try:
        if hwnd := _running_copy():
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            return float(psutil.Process(pid).create_time())
    except Exception as exc:
        logger.info("Could not look at the running JARVIS: %s", type(exc).__name__)
    return 0.0


def end_running_copy(timeout: float = 15.0) -> bool:
    """Ask the background JARVIS to exit by itself, as Windows does at sign-out. Never forced."""
    import psutil
    import win32gui
    import win32process

    hwnd = _running_copy()
    if not hwnd:
        return True
    try:
        running = psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1])
        win32gui.PostMessage(hwnd, _WM_ENDSESSION, 1, 0)
        running.wait(timeout)  # Until its microphone, stop key and icon are free again.
    except psutil.NoSuchProcess:
        return True
    except Exception as exc:
        logger.warning("The running JARVIS did not end: %s", type(exc).__name__)
        return False
    return True


def show_menu(
    hwnd: int, menu_items: Sequence[MenuItem | None], *, give_back: bool = False
) -> None:
    """Show a menu at the mouse and run the choice. `give_back` returns the keyboard after it."""
    import win32con
    import win32gui

    items = list(menu_items)
    menu = win32gui.CreatePopupMenu()
    for number, item in enumerate(items, start=1):
        if item is None:
            win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            continue
        flags = win32con.MF_STRING
        flags |= win32con.MF_GRAYED if item.action is None else 0
        flags |= win32con.MF_CHECKED if item.checked else 0
        win32gui.AppendMenu(menu, flags, number, item.text)
    x, y = win32gui.GetCursorPos()
    before = win32gui.GetForegroundWindow()
    win32gui.SetForegroundWindow(hwnd)  # Needed so the menu closes when you click away.
    chosen = win32gui.TrackPopupMenu(
        menu, win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY, x, y, 0, hwnd, None
    )
    win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
    win32gui.DestroyMenu(menu)
    if give_back and before and win32gui.GetForegroundWindow() == hwnd:
        try:
            win32gui.SetForegroundWindow(before)
        except win32gui.error:
            logger.info("The window in front before the menu could not come back.")
    item = items[chosen - 1] if chosen else None
    if item is not None and item.action is not None:
        item.action()


def _watch_session(hwnd: int, tries: int = 40) -> None:
    """Ask for lock notices. In the first moments after sign-in Windows may not be ready."""
    import win32ts

    for left in range(tries - 1, -1, -1):
        try:
            win32ts.WTSRegisterSessionNotification(hwnd, win32ts.NOTIFY_FOR_THIS_SESSION)
            return
        except Exception:
            if not left:
                raise  # Without lock notices it must not listen.
            time.sleep(0.5)


def _register_hotkey(hwnd: int) -> bool:
    """Ctrl+Alt+J, registered with Windows for this one key only (no keyboard hook)."""
    import win32gui

    try:
        win32gui.RegisterHotKey(
            hwnd, _HOTKEY_ID, _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT, ord("J")
        )
        return True
    except Exception as exc:
        logger.info("Ctrl+Alt+J is not available: %s", exc)
        return False
