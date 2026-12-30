"""The JARVIS screen: a small bar above the taskbar, or the big round display.

- "Maximize yourself" shows the big one, "minimize yourself" the bar, "close yourself" neither.
  JARVIS keeps listening in the background, and "Hey JARVIS" brings the bar back.
- It never takes the keyboard from the program in front, so commands about "this window" still
  mean that program. It shows no words that were said, and it cannot approve anything.
- It moves only while something happens; the resting bar costs nothing.
"""

from __future__ import annotations

import ctypes
import math
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from ctypes import byref
from typing import Any

from jarvis.core.logging_config import get_logger
from jarvis.interfaces.screen_art import AMBER, GREY, MARGIN, RED, TEAL, Artist, View
from jarvis.interfaces.tray import MenuItem, show_menu
from jarvis.runtime.state import RuntimeState

logger = get_logger("interfaces.screen")

S = RuntimeState
HIDDEN, SMALL, BIG = "hidden", "small", "big"
_AFTER = {"big": BIG, "small": SMALL, "hide": HIDDEN, "show": SMALL}

LABELS: dict[RuntimeState, tuple[str, int]] = {
    S.STOPPED: ("Off", GREY), S.STARTING: ("Starting", GREY), S.STANDBY: ("Standby", TEAL),
    S.WAKE_DETECTED: ("Listening", TEAL), S.LISTENING: ("Listening", TEAL),
    S.FOLLOW_UP: ("Listening", TEAL), S.TRANSCRIBING: ("Thinking", TEAL),
    S.ROUTING: ("Thinking", TEAL), S.THINKING: ("Thinking", TEAL),
    S.AWAITING_CONFIRMATION: ("Confirm?", AMBER), S.EXECUTING: ("Working", TEAL),
    S.SPEAKING: ("Speaking", TEAL), S.PAUSED: ("Paused", GREY), S.MUTED: ("Muted", GREY),
    S.ERROR: ("Problem", RED), S.SHUTTING_DOWN: ("Closing", GREY),
}
_HEARING = {S.WAKE_DETECTED, S.LISTENING, S.FOLLOW_UP, S.AWAITING_CONFIRMATION}
_BUSY = {S.TRANSCRIBING, S.ROUTING, S.THINKING, S.EXECUTING}
_MOVING = {*_HEARING, *_BUSY, S.SPEAKING}
_FRAME_S = 0.04
_REST_FRAME_S = 0.1  # The big display turns slowly while waiting.
_METER_S = 2.0
_WM_WAKE = 0x0400 + 40


class ScreenModel:
    """Which shape is wanted and what it shows. No drawing, so it can be tested."""

    def __init__(self, runtime: Callable[[], Any]) -> None:
        self._runtime = runtime
        self.shape = SMALL
        self.cpu = self.ram = 0.0
        self.cpu_line: deque[float] = deque([0.0] * 14, maxlen=14)

    def change(self, wish: str) -> bool:
        """wish: big, small, hide or show ("show" keeps the size it has)."""
        new = self.shape if wish == "show" and self.shape != HIDDEN else _AFTER[wish]
        changed, self.shape = new != self.shape, new
        return changed

    @property
    def state(self) -> RuntimeState:
        runtime = self._runtime()
        if runtime is None:
            return S.STARTING
        # A weak match is still being checked: nothing is shown until it really was a call.
        return S.STANDBY if runtime.checking and runtime.state in _MOVING else runtime.state

    def frame_s(self) -> float | None:
        """Seconds between pictures, or None when nothing moves."""
        if self.shape == HIDDEN:
            return None
        if self.state in _MOVING:
            return _FRAME_S
        return _REST_FRAME_S if self.shape == BIG and self.state is S.STANDBY else None

    def measure(self) -> None:
        import psutil

        self.cpu = psutil.cpu_percent()
        self.ram = psutil.virtual_memory().percent
        self.cpu_line.append(min(1.0, self.cpu / 60.0))

    def view(self, phase: float, hover: str = "") -> View:
        state = self.state
        label, colour = LABELS[state]
        runtime = self._runtime()
        if state is S.STANDBY and self.shape == BIG:
            label = "Say “Hey JARVIS”"
        elif state is S.AWAITING_CONFIRMATION and self.shape == BIG:
            label = "Type your confirmation"
        levels: tuple[float, ...] = ()
        if state in _HEARING and runtime is not None:
            levels = tuple(min(1.0, math.sqrt(v * 4.0)) for v in runtime.recent_levels(10))
        elif state is S.SPEAKING:
            levels = tuple(
                0.25 + 0.7 * abs(math.sin(phase * 5.1 + i * 0.9) * math.sin(phase * 2.3 + i * 0.4))
                for i in range(10)
            )
        elif state in _BUSY:
            levels = tuple(0.12 + 0.2 * (1 + math.sin(phase * 6 + i * 0.7)) / 2 for i in range(10))
        elif state is S.STANDBY:
            levels = tuple(0.02 + 0.016 * i for i in range(10))
        return View(
            label=label, colour=colour, levels=levels,
            energy=levels[-1] if levels and state in _MOVING else 0.0,
            phase=phase, cpu=self.cpu, ram=self.ram, cpu_line=tuple(self.cpu_line),
            paused=state is S.PAUSED, mic_off=state in {S.MUTED, S.PAUSED}, hover=hover,
        )


class Screen:
    """The window itself. It has its own thread, like the tray icon."""

    def __init__(
        self,
        runtime: Callable[[], Any],
        *,
        menu: Callable[[], Sequence[MenuItem | None]],
        on_type: Callable[[], None],
        on_close: Callable[[], None] | None = None,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.model = ScreenModel(runtime)
        self._runtime, self._menu, self._on_type = runtime, menu, on_type
        self._on_close, self._on_change = on_close, on_change
        self._thread = threading.Thread(target=self._run, name="jarvis-screen", daemon=True)
        self._ready = threading.Event()
        self._hwnd = 0
        self._stop = False
        self._art: Artist | None = None
        self._shown = HIDDEN
        self._moved = (0, 0)  # How far the owner dragged it from its usual place.
        self._drag: tuple[int, int, int, int] | None = None
        self._hover = ""
        self._pressed = ""
        self._opacity = 255

    # --- Called from any thread --------------------------------------------------------------

    def start(self) -> bool:
        self._thread.start()
        return self._ready.wait(5.0) and bool(self._hwnd)

    def change(self, wish: str) -> None:
        changed = self.model.change(wish)
        self.refresh(come_up=True)
        if changed and self._on_change is not None:
            self._on_change()

    def called(self) -> None:
        """"Hey JARVIS" was heard: come back if closed, and keep the size otherwise."""
        self.change("show")

    def refresh(self, *, come_up: bool = False) -> None:
        """Draw again now. `come_up` also brings a covered big display to the front."""
        if self._hwnd:
            ctypes.windll.user32.PostMessageW(self._hwnd, _WM_WAKE, int(come_up), 0)

    def stop(self) -> None:
        self._stop = True
        self.refresh()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=3.0)

    # --- Window thread -----------------------------------------------------------------------

    def _run(self) -> None:
        import win32con
        import win32gui

        try:
            # Sharp on scaled displays. This setting is for this thread only.
            ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            wc = win32gui.WNDCLASS()
            wc.lpszClassName = f"JarvisScreen{id(self)}"
            wc.lpfnWndProc = self._on_message
            wc.hCursor = win32gui.LoadCursor(0, win32con.IDC_ARROW)
            atom = win32gui.RegisterClass(wc)
            style = win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW | 0x08000000  # No focus.
            self._hwnd = win32gui.CreateWindowEx(
                style, atom, "JARVIS screen", win32con.WS_POPUP, 0, 0, 10, 10, 0, 0, 0, None
            )
        except Exception as exc:
            logger.warning("The JARVIS screen could not start: %s", exc)
            self._ready.set()
            return
        self._ready.set()
        try:
            self._loop()
        except Exception:
            logger.exception("The JARVIS screen stopped.")  # Listening goes on without it.
        finally:
            hwnd, self._hwnd = self._hwnd, 0
            if self._art is not None:
                self._art.close()
                self._art = None
            win32gui.DestroyWindow(hwnd)
            win32gui.UnregisterClass(atom, None)

    def _loop(self) -> None:
        import win32con
        import win32event
        import win32gui

        before, measured, phase = time.monotonic(), 0.0, 0.0
        self.model.measure()
        while not self._stop:
            now = time.monotonic()
            # Slower while waiting, so ten pictures a second still look smooth.
            phase += min(now - before, 0.2) * (1.0 if self.model.state in _MOVING else 0.3)
            before = now
            if self.model.shape == BIG and now - measured >= _METER_S:
                self.model.measure()
                measured = now
            self._show(phase)
            wait = self.model.frame_s()
            if self._opacity < 255:
                wait = 0.02
            elif wait is None and self.model.shape == BIG:
                wait = _METER_S
            left = win32event.INFINITE if wait is None else max(
                1, int((wait - (time.monotonic() - now)) * 1000)
            )
            win32event.MsgWaitForMultipleObjects([], False, left, win32con.QS_ALLINPUT)
            if win32gui.PumpWaitingMessages():
                return

    def _show(self, phase: float) -> None:
        import win32gui

        shape = self.model.shape
        if shape == HIDDEN:
            if self._shown != HIDDEN:
                win32gui.ShowWindow(self._hwnd, 0)
                self._drop_art()
            self._shown = shape
            return
        if self._art is None or self._art.big is not (shape == BIG):
            self._drop_art()
            scale = ctypes.windll.user32.GetDpiForWindow(self._hwnd) / 96.0
            self._art = Artist(shape == BIG, _fit(scale, shape == BIG))
            self._opacity, self._hover = 40, ""
        self._opacity = min(255, self._opacity + 45)
        view = self.model.view(phase, self._hover)
        self._put(self._art, view)
        if self._shown != shape:
            self._raise(shape)
            self._shown = shape

    def _drop_art(self) -> None:
        if self._art is not None:
            self._art.close()
            self._art = None

    def _put(self, art: Artist, view: View) -> None:
        canvas = art.draw(view)
        x, y = self._place(art)
        point, size, zero = _Point(x, y), _Point(*art.size), _Point(0, 0)
        blend = _Blend(0, 0, self._opacity, 1)
        ctypes.windll.user32.UpdateLayeredWindow(
            ctypes.c_void_p(self._hwnd), None, byref(point), byref(size), canvas.dc, byref(zero),
            0, byref(blend), 2,
        )

    def _place(self, art: Artist) -> tuple[int, int]:
        """In the middle, just above the taskbar, plus what the owner dragged it."""
        left, top, right, bottom = _work_area()
        w, h = art.size
        x = (left + right - w) // 2 + self._moved[0]
        y = bottom - h - round(8 * art.scale) + self._moved[1]
        edge = round(MARGIN * art.scale)
        return (
            max(left - edge, min(x, right - w + edge)), max(top - edge, min(y, bottom - h + edge))
        )

    def _raise(self, shape: str) -> None:
        """The bar stays above other windows. The big one comes up once and may be covered."""
        user32 = ctypes.windll.user32
        flags = 0x0001 | 0x0002 | 0x0010 | 0x0040  # Keep size and place, no focus, show.
        user32.SetWindowPos(ctypes.c_void_p(self._hwnd), ctypes.c_void_p(-1), 0, 0, 0, 0, flags)
        if shape == BIG:
            user32.SetWindowPos(
                ctypes.c_void_p(self._hwnd), ctypes.c_void_p(-2), 0, 0, 0, 0, flags
            )

    def _on_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        import win32con
        import win32gui

        try:
            if msg == _WM_WAKE:
                if wparam and self._shown == BIG:
                    self._raise(BIG)
                return 0
            if msg == win32con.WM_MOUSEACTIVATE:
                return int(win32con.MA_NOACTIVATE)
            if msg in {win32con.WM_LBUTTONDOWN, win32con.WM_LBUTTONUP, win32con.WM_MOUSEMOVE}:
                self._mouse(hwnd, msg, lparam)
                return 0
            if msg == 0x02A3:  # The mouse left.
                self._hover = ""
                return 0
            if msg in {win32con.WM_DISPLAYCHANGE, 0x02E0}:  # Other screen, size or scale.
                self._moved = (0, 0)
                self._drop_art()
                return 0
            if msg == 0x001A and wparam == 0x002F:  # The taskbar came or moved: draw again.
                self._drop_art()
                return 0
        except Exception:
            logger.exception("A click on the JARVIS screen failed.")
            return 0
        return int(win32gui.DefWindowProc(hwnd, msg, wparam, lparam))

    def _mouse(self, hwnd: int, msg: int, lparam: int) -> None:
        import win32api
        import win32con
        import win32gui

        if self._art is None:
            return
        px, py = ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short(lparam >> 16).value
        under = self._art.button_at(px, py)
        if msg == win32con.WM_LBUTTONDOWN:
            self._pressed = under
            if self._shown == BIG:
                self._raise(BIG)
            if not under:
                self._drag = (*win32api.GetCursorPos(), *self._moved)
            win32gui.SetCapture(hwnd)
        elif msg == win32con.WM_LBUTTONUP:
            pressed, self._pressed = self._pressed, ""
            self._drag = None
            win32gui.ReleaseCapture()
            if pressed and pressed == under:
                self.press(pressed)
        elif self._drag is not None:
            x, y = win32api.GetCursorPos()
            x0, y0, dx, dy = self._drag
            self._moved = (dx + x - x0, dy + y - y0)
        else:
            self._hover = under
            track = _Track(ctypes.sizeof(_Track), 2, hwnd, 0)
            ctypes.windll.user32.TrackMouseEvent(byref(track))

    def press(self, name: str) -> None:
        """A click on a button."""
        runtime = self._runtime()
        if name == "bigger":
            self.change("big")
        elif name == "smaller":
            self.change("small")
        elif name == "close":
            self.change("hide")  # First, so it is gone at once.
            if self._on_close is not None:
                _later(self._on_close)
        elif name == "keyboard":
            self._on_type()
        elif name == "settings":
            show_menu(self._hwnd, self._menu(), give_back=True)
        elif runtime is None:
            return
        elif name == "pause":
            # Off the window's thread: opening a microphone can take a moment.
            _later(runtime.resume if runtime.state is S.PAUSED else runtime.pause)
        elif name in {"mic", "orb"}:
            _later(runtime.resume if runtime.state is S.MUTED else runtime.listen_now)


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _Blend(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ubyte) for n in ("op", "flags", "alpha", "format")]


class _Track(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("hwnd", ctypes.c_void_p),
        ("hover", ctypes.c_uint32),
    ]


def _later(action: Callable[[], Any]) -> None:
    threading.Thread(target=action, daemon=True).start()


def _work_area() -> tuple[int, int, int, int]:
    """The main screen without the taskbar."""
    from ctypes import wintypes

    area = wintypes.RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, byref(area), 0)
    return area.left, area.top, area.right, area.bottom


def _fit(scale: float, big: bool) -> float:
    """The Windows display scale, or less if the big screen would not fit."""
    from jarvis.interfaces.screen_art import BIG as SIZE

    left, top, right, bottom = _work_area()
    w, h = SIZE[0] + 2 * MARGIN, SIZE[1] + 2 * MARGIN + 8
    return min(scale, (right - left) / w, (bottom - top) / h) if big else scale
