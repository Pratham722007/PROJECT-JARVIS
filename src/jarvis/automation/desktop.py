"""Page, tab, media, screen and window actions behind the one `AutomationController` gate.

Guarantees:
- A page, tab or document is acted on only in the window the owner is using. With several
  browser windows and none in front, nothing is guessed.
- Controls are used directly where Windows offers them. The few keys that are pressed go only to
  the window that was checked to be in front immediately before.
- Tab titles and page text are read in memory only, and are never logged or repeated in results.
"""

from __future__ import annotations

import ctypes
import re
import struct
import time
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from jarvis.automation import writer as keys
from jarvis.automation.catalog import SUPPORTED_BROWSER_IDS, app_name
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import WindowIdentity

_BUTTON, _DOCUMENT, _LINK, _TAB = 50000, 50030, 50005, 50019
_CONTROL_TYPE, _HAS_SCROLL, _LANDMARK = 30003, 30034, 30157
_SUBTREE = 4
_MAIN_LANDMARK = 80002
_VK_T, _VK_C, _VK_S, _VK_NEXT, _VK_PREVIOUS = 0x54, 0x43, 0x53, 0xB0, 0xB1
_FIRST_N = 60
MAX_PAGE_CHARS = 20_000
DARKEST = 5  # Percent. A fully black screen could not be used any more.

_GOOD = {ActionStatus.VERIFIED, ActionStatus.ALREADY_SATISFIED}


class DesktopProtocol(Protocol):
    """Interface enabling pure offline fakes in pytest."""

    def scroll(self, win: WindowIdentity, where: str) -> ExecutionResult: ...
    def page_button(self, win: WindowIdentity, which: str) -> ExecutionResult: ...
    def close_tab(self, win: WindowIdentity) -> ExecutionResult: ...
    def reopen_tab(self, win: WindowIdentity) -> ExecutionResult: ...
    def switch_tab(self, wins: list[WindowIdentity], words: str) -> ExecutionResult: ...
    def play_video(self, win: WindowIdentity, which: int) -> ExecutionResult: ...
    def set_video(self, win: WindowIdentity, playing: bool) -> ExecutionResult: ...
    def change_song(self, step: int, player: WindowIdentity | None) -> ExecutionResult: ...
    def brightness(self) -> int | None: ...
    def set_brightness(self, percent: int) -> ExecutionResult: ...
    def arrange(self, win: WindowIdentity, side: str) -> ExecutionResult: ...
    def screenshot(self, folder: Path) -> ExecutionResult: ...
    def lock(self) -> ExecutionResult: ...
    def edit(self, win: WindowIdentity, command: str) -> ExecutionResult: ...
    def page_text(self, win: WindowIdentity) -> str: ...
    def selected_text(self, win: WindowIdentity) -> str: ...
    def document_text(self, win: WindowIdentity) -> str: ...


# --- The only places that change something outside JARVIS (blocked in tests) ---------------


def _lock_windows() -> bool:
    return bool(ctypes.windll.user32.LockWorkStation())


def _apply_brightness(percent: int) -> None:
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    wmi = win32com.client.GetObject("winmgmts:root/WMI")
    for screen in wmi.ExecQuery("SELECT * FROM WmiMonitorBrightnessMethods WHERE Active=TRUE"):
        # Calling the method directly is refused ("Invalid parameter"): the numbers need types.
        values = screen.Methods_("WmiSetBrightness").InParameters.SpawnInstance_()
        values.Properties_("Timeout").Value = 0
        values.Properties_("Brightness").Value = percent
        screen.ExecMethod_("WmiSetBrightness", values)


def _place(hwnd: int, left: int, top: int, width: int, height: int) -> None:
    no_order_no_focus = 0x0004 | 0x0010
    ctypes.windll.user32.SetWindowPos(hwnd, 0, left, top, width, height, no_order_no_focus)


@contextmanager
def _real_pixels() -> Iterator[None]:
    """Without this, Windows gives scaled-down sizes and pictures on an enlarged display."""
    switch = ctypes.windll.user32.SetThreadDpiAwarenessContext
    switch.restype, switch.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    before = switch(ctypes.c_void_p(-4))
    try:
        yield
    finally:
        if before:
            switch(before)


def _class(element: Any) -> str:
    """A control's class. "" when it has just gone away, as a closed tab does."""
    try:
        return str(element.CurrentClassName or "")
    except Exception:
        return ""


def _name(element: Any) -> str:
    try:
        return str(element.CurrentName or "")
    except Exception:
        return ""


def _invoke(element: Any) -> None:
    from pywinauto.uia_defines import get_elem_interface

    get_elem_interface(element, "Invoke").Invoke()


# --- Helpers -------------------------------------------------------------------------------


def tab_matches(titles: list[str], words: str) -> list[int]:
    """Tabs whose title holds every spoken word. Pure, so tests need no browser."""
    want = [keys.squeeze(w) for w in words.split() if keys.squeeze(w)]
    if not want:
        return []
    whole = keys.squeeze(words)
    squeezed = [keys.squeeze(re.sub(r" - Memory usage - .*$", "", t)) for t in titles]
    exact = [i for i, t in enumerate(squeezed) if whole in t]
    return exact or [i for i, t in enumerate(squeezed) if all(w in t for w in want)]


def png_bytes(width: int, height: int, bgra: bytes) -> bytes:
    """A plain RGB PNG from Windows' own bitmap order."""
    rows = bytearray()
    for y in range(height):
        row = bgra[y * width * 4:(y + 1) * width * 4]
        rgb = bytearray(width * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        rows += b"\0" + rgb

    def _chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body
            + struct.pack(">I", zlib.crc32(kind + body))
        )

    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", head)
        + _chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + _chunk(b"IEND", b"")
    )


class RealDesktop:
    """Acts on real windows. Every action is tried once and then checked."""

    def __init__(
        self,
        windows: Any,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        stopped: Callable[[], bool] = lambda: False,
    ) -> None:
        self._windows = windows
        self._clock = clock
        self._sleep = sleeper
        self._stopped = stopped

    # --- Shared steps ----------------------------------------------------------------------

    def _until(self, check: Callable[[], Any], seconds: float, pause: float = 0.15) -> Any:
        end = self._clock() + seconds
        while True:
            got = check()
            if got or self._clock() >= end or self._stopped():
                return got
            self._sleep(pause)

    @staticmethod
    def _result(action: str, status: ActionStatus, message: str, code: str = "") -> ExecutionResult:
        tried = status in {ActionStatus.VERIFIED, ActionStatus.UNVERIFIED}
        return ExecutionResult(status, action, message, dispatched=tried, error_code=code)

    def _no(self, action: str, message: str, code: str = "not_possible") -> ExecutionResult:
        return self._result(action, ActionStatus.FAILED, message, code)

    def _bring(self, win: WindowIdentity, action: str) -> ExecutionResult | None:
        """None when the window is in front, otherwise why nothing was done."""
        ok, why = self._windows.verify_identity(win)
        if not ok:
            return self._no(action, f"That window changed. {why}", "stale_target")
        if self._windows.get_foreground() == win.hwnd:
            return None
        if self._windows.focus_window(win).status in _GOOD:
            return None
        return self._no(
            action, f"Windows did not let me bring {app_name(win.app_id)} to the front, "
            "so I did nothing.", "wrong_foreground",
        )

    @staticmethod
    def _find(hwnd: int, prop: int, value: Any, root: Any = None) -> list[Any]:
        """Controls in a window. An app that is still drawing gives an empty list."""
        try:
            uia = keys._uia()
            if root is None:
                keys.wake_controls(hwnd)
                root = uia.ElementFromHandle(hwnd)
            hits = root.FindAll(_SUBTREE, uia.CreatePropertyCondition(prop, value))
            return [hits.GetElement(i) for i in range(hits.Length)]
        except Exception:
            return []

    def _of_kind(self, hwnd: int, kind: int, root: Any = None) -> list[Any]:
        return self._find(hwnd, _CONTROL_TYPE, kind, root)

    @staticmethod
    def _pattern(element: Any, name: str) -> Any:
        from pywinauto.uia_defines import get_elem_interface

        return get_elem_interface(element, name)

    @staticmethod
    def _seen(element: Any) -> bool:
        try:
            return not element.CurrentIsOffscreen
        except Exception:
            return False

    # --- Pages -----------------------------------------------------------------------------

    def _scroller(self, hwnd: int) -> Any | None:
        """The biggest area in the window that can move up and down."""
        best, size = None, 0
        for element in self._find(hwnd, _HAS_SCROLL, True):
            try:
                pattern = self._pattern(element, "Scroll")
                area = keys.RealTextWriter._area(element)
                if pattern.CurrentVerticallyScrollable and self._seen(element) and area > size:
                    best, size = pattern, area
            except Exception:
                continue
        return best

    def scroll(self, win: WindowIdentity, where: str) -> ExecutionResult:
        action, name = "page_control", app_name(win.app_id)
        ok, why = self._windows.verify_identity(win)
        if not ok:
            return self._no(action, f"That window changed. {why}", "stale_target")
        page = self._until(lambda: self._scroller(win.hwnd), 3.0, 0.4)
        if page is None:
            return self._no(action, f"There is nothing to scroll in {name}.", "nothing_to_scroll")
        try:
            before = float(page.CurrentVerticalScrollPercent)
            at_end = before >= 99.9 if where in {"down", "bottom"} else before <= 0.1
            if at_end:
                edge = "bottom" if where in {"down", "bottom"} else "top"
                return self._result(
                    action, ActionStatus.ALREADY_SATISFIED, f"This is already the {edge}."
                )
            if where in {"top", "bottom"}:
                page.SetScrollPercent(-1, 0.0 if where == "top" else 100.0)
            else:
                page.Scroll(2, 3 if where == "down" else 0)  # One screen forward or back.
            moved = self._until(
                lambda: abs(float(page.CurrentVerticalScrollPercent) - before) > 0.01, 2.0, 0.1
            )
        except Exception:
            return self._no(action, f"{name} did not accept scrolling.", "refused")
        words = {"top": "This is the top.", "bottom": "This is the bottom."}.get(
            where, f"Scrolled {where}."
        )
        if moved:
            return self._result(action, ActionStatus.VERIFIED, words)
        return self._result(
            action, ActionStatus.UNVERIFIED, "I scrolled, but could not see the page move."
        )

    def page_button(self, win: WindowIdentity, which: str) -> ExecutionResult:
        """The browser's own Back, Forward and Reload buttons, never one inside the page."""
        action = "page_control"
        if problem := self._bring(win, action):
            return problem
        wanted = {"refresh": "ReloadButton"}.get(which, "BackForwardButton")
        found = [
            b for b in self._of_kind(win.hwnd, _BUTTON) if _class(b) == wanted
        ]
        if which != "refresh" and len(found) == 2:  # Back always comes first.
            found = [found[0 if which == "back" else 1]]
        if len(found) != 1:
            return self._no(action, f"I could not find the {which} button.", "no_button")
        button = found[0]
        if not button.CurrentIsEnabled:
            return self._no(action, f"There is no page to go {which} to.", "nothing_there")
        before = self._title(win.hwnd)
        try:
            _invoke(button)
        except Exception:
            return self._no(action, "The browser did not accept that.", "refused")
        if which == "refresh":
            return self._result(action, ActionStatus.UNVERIFIED, "I pressed refresh.")
        if self._until(lambda: self._title(win.hwnd) != before, 4.0):
            return self._result(action, ActionStatus.VERIFIED, f"Went {which}.")
        return self._result(
            action, ActionStatus.UNVERIFIED,
            f"I pressed {which}, but the page title did not change.",
        )

    @staticmethod
    def _title(hwnd: int) -> str:
        user32 = ctypes.windll.user32
        length = int(user32.GetWindowTextLengthW(hwnd))
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value

    # --- Tabs ------------------------------------------------------------------------------

    def _tabs(self, hwnd: int) -> list[Any]:
        """The browser's own tabs. A web page can hold tab controls too, which are left out."""
        return [
            t for t in self._of_kind(hwnd, _TAB)
            if _class(t) in {"Tab", "EdgeTab"}
        ]

    def _chosen(self, tabs: list[Any]) -> Any | None:
        for tab in tabs:
            try:
                if self._pattern(tab, "SelectionItem").CurrentIsSelected:
                    return tab
            except Exception:
                continue
        return None

    def close_tab(self, win: WindowIdentity) -> ExecutionResult:
        action, name = "close_tab", app_name(win.app_id)
        ok, why = self._windows.verify_identity(win)
        if not ok or self._windows.get_foreground() != win.hwnd:
            return self._no(action, why or "Click the tab you mean, then ask again.", "not_front")
        tabs = self._tabs(win.hwnd)
        tab = self._chosen(tabs)
        if tab is None:
            return self._no(action, f"I could not see which tab is open in {name}.", "no_tab")
        if len(tabs) == 1:
            return self._no(
                action, f"This is the only tab. Say close {name} to close the window.", "last_tab"
            )
        buttons = self._of_kind(win.hwnd, _BUTTON, tab)
        if len(buttons) != 1:
            return self._no(action, "This tab has no close button.", "no_button")
        try:
            _invoke(buttons[0])
        except Exception:
            return self._no(action, f"{name} did not accept that.", "refused")
        if self._until(lambda: len(self._tabs(win.hwnd)) == len(tabs) - 1, 3.0):
            return self._result(action, ActionStatus.VERIFIED, "Closed the tab.")
        return self._result(
            action, ActionStatus.UNVERIFIED,
            "The tab is still open. The page may be asking you something.",
        )

    def reopen_tab(self, win: WindowIdentity) -> ExecutionResult:
        """No browser button exists for this, so its own shortcut Ctrl+Shift+T is pressed once."""
        action = "reopen_tab"
        if problem := self._bring(win, action):
            return problem
        before = len(self._tabs(win.hwnd))
        if self._until(lambda: not keys._held_modifier(keys.VK_SHIFT), 2.0) is False:
            return self._no(action, "A Shift, Ctrl, Alt or Windows key is being held down.")
        if self._windows.get_foreground() != win.hwnd:
            return self._no(action, "Another window came to the front.", "wrong_foreground")
        if not keys.press(keys.VK_CONTROL, keys.VK_SHIFT, _VK_T):
            return self._no(action, "Windows did not accept the keys.", "refused")
        if self._until(lambda: len(self._tabs(win.hwnd)) > before, 4.0):
            return self._result(action, ActionStatus.VERIFIED, "Opened the closed tab again.")
        return self._result(
            action, ActionStatus.UNVERIFIED,
            "I asked for the closed tab, but none came back. There may be none to reopen.",
        )

    def switch_tab(self, wins: list[WindowIdentity], words: str) -> ExecutionResult:
        action = "switch_tab"
        hits: list[tuple[WindowIdentity, Any]] = []
        for win in wins:
            tabs = self._tabs(win.hwnd)
            names = [_name(t) for t in tabs]
            hits += [(win, tabs[i]) for i in tab_matches(names, words)]
        if not hits:
            return self._no(action, f"I see no open tab called {words}.", "no_tab")
        if len(hits) > 1:
            return self._no(
                action, f"{len(hits)} tabs match {words}. Say more of the name.", "ambiguous_target"
            )
        win, tab = hits[0]
        if problem := self._bring(win, action):
            return problem
        try:
            choice = self._pattern(tab, "SelectionItem")
            choice.Select()
            done = self._until(lambda: bool(choice.CurrentIsSelected), 3.0)
        except Exception:
            return self._no(action, "The browser did not accept that.", "refused")
        if done:
            return self._result(action, ActionStatus.VERIFIED, f"This is the {words} tab.")
        return self._result(
            action, ActionStatus.UNVERIFIED, "I chose the tab, but could not check that it opened."
        )

    # --- Videos and songs ------------------------------------------------------------------

    def play_video(self, win: WindowIdentity, which: int) -> ExecutionResult:
        """Open the n-th video link of the page the owner is looking at, from top to bottom."""
        action = "media_control"
        if problem := self._bring(win, action):
            return problem

        def _videos() -> list[Any]:
            rows: dict[str, tuple[int, int, Any]] = {}
            for link in self._of_kind(win.hwnd, _LINK):
                try:
                    address = str(self._pattern(link, "Value").CurrentValue or "")
                    name = str(link.CurrentName or "")
                    video = re.match(
                        r"https://www\.youtube\.com/watch\?v=([\w-]{6,})", address
                    )
                    # A picture's link has only its length as a name; the title has words.
                    if video and len(re.findall(r"[^\W\d_]{2,}", name)) >= 2:
                        box = link.CurrentBoundingRectangle
                        rows.setdefault(video[1], (box.top, box.left, link))
                except Exception:
                    continue
            return [r[2] for r in sorted(rows.values(), key=lambda r: r[:2])]

        videos = self._until(_videos, 6.0, 0.5) or []
        if len(videos) < which:
            return self._no(
                action, "I see no such video on this page. Search YouTube first.", "no_video"
            )
        before = self._title(win.hwnd)
        try:
            _invoke(videos[which - 1])
        except Exception:
            return self._no(action, "The page did not accept that.", "refused")
        if self._until(lambda: self._title(win.hwnd) != before, 8.0, 0.3):
            return self._result(action, ActionStatus.VERIFIED, "Opened the video.")
        return self._result(
            action, ActionStatus.UNVERIFIED, "I chose the video, but could not see it open."
        )

    def _player_button(self, hwnd: int) -> tuple[Any, bool] | None:
        """The video's own play/pause button and whether it is playing now."""
        for button in self._of_kind(hwnd, _BUTTON):
            name = _name(button)
            m = re.match(r"^(play|pause)(?:\s*\(k\)|\s+keyboard shortcut k| video)?$", name,
                         re.IGNORECASE)
            if m and self._seen(button):
                return button, m[1].lower() == "pause"
        return None

    def set_video(self, win: WindowIdentity, playing: bool) -> ExecutionResult:
        action = "media_control"
        ok, why = self._windows.verify_identity(win)
        if not ok:
            return self._no(action, f"That window changed. {why}", "stale_target")
        found = self._until(lambda: self._player_button(win.hwnd), 3.0, 0.4)
        if not found:
            return self._no(
                action, "I could not find a video player in the open tab.", "no_player"
            )
        word = "playing" if playing else "paused"
        if found[1] == playing:
            return self._result(action, ActionStatus.ALREADY_SATISFIED, f"It is already {word}.")
        try:
            _invoke(found[0])
        except Exception:
            return self._no(action, "The video did not accept that.", "refused")
        done = self._until(
            lambda: (now := self._player_button(win.hwnd)) is not None and now[1] == playing, 3.0
        )
        if done:
            return self._result(action, ActionStatus.VERIFIED, f"The video is {word}.")
        return self._result(
            action, ActionStatus.UNVERIFIED, "I pressed it, but could not check the video."
        )

    def change_song(self, step: int, player: WindowIdentity | None) -> ExecutionResult:
        """Spotify's own button, or the keyboard's track key when Spotify is not open."""
        action = "media_control"
        which = "next" if step > 0 else "previous"
        if player is not None and (done := self._press_in_player(which, player)) is not None:
            return done
        before = self._title(player.hwnd) if player else ""
        if not keys.press(_VK_NEXT if step > 0 else _VK_PREVIOUS):
            return self._no(action, "Windows did not accept the key.", "refused")
        if player is None:
            return self._result(
                action, ActionStatus.UNVERIFIED, f"I pressed the {which} track key."
            )

        def _new() -> str:
            title = self._title(player.hwnd)
            return title if title != before and " - " in title else ""

        now = self._until(_new, 4.0)
        if now:
            return self._result(action, ActionStatus.VERIFIED, f"Playing {now}.")
        return self._result(
            action, ActionStatus.UNVERIFIED,
            "I pressed the previous track key. Spotify may have started the same song again."
            if step < 0 else "I pressed the next track key, but the song did not change.",
        )

    def _press_in_player(self, which: str, player: WindowIdentity) -> ExecutionResult | None:
        """The button also works when a video in Chrome would take the key. None: not found."""
        from jarvis.automation.app_remote import RealAppRemote

        remote = RealAppRemote(self._windows, clock=self._clock, sleeper=self._sleep,
                               stopped=self._stopped)
        before = remote.now_playing(player.hwnd)
        button = remote.player_button(player.hwnd, which)
        if button is None or not before:
            return None

        def _new() -> str:
            now = remote.now_playing(player.hwnd)
            if not now or now == before:
                return ""
            self._sleep(0.5)  # For a moment it shows the new title with the old singer.
            return now if remote.now_playing(player.hwnd) == now else ""

        # The first press on "previous" may only start the same song again.
        for wait in (7.0,) if which == "next" else (2.5, 7.0):
            if not keys.press_control(button):
                break
            if now := self._until(_new, wait, 0.25):
                return self._result("media_control", ActionStatus.VERIFIED, f"This is {now}.")
        return self._result(
            "media_control", ActionStatus.UNVERIFIED,
            f"I pressed {which} in Spotify, but the song did not change.",
        )

    # --- Screen ----------------------------------------------------------------------------

    def brightness(self) -> int | None:
        try:
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            wmi = win32com.client.GetObject("winmgmts:root/WMI")
            rows = list(wmi.ExecQuery("SELECT * FROM WmiMonitorBrightness WHERE Active=TRUE"))
            return int(rows[0].CurrentBrightness) if rows else None
        except Exception:
            return None

    def set_brightness(self, percent: int) -> ExecutionResult:
        action, percent = "set_brightness", max(DARKEST, min(100, percent))
        if self.brightness() is None:
            return self._no(action, "This screen's brightness cannot be changed from here.")
        try:
            _apply_brightness(percent)
        except Exception:
            return self._no(action, "Windows did not accept the brightness.", "refused")
        now = self._until(lambda: abs((self.brightness() or 0) - percent) <= 2, 3.0, 0.2)
        if now:
            return self._result(
                action, ActionStatus.VERIFIED, f"The screen brightness is {self.brightness()}%."
            )
        return self._result(
            action, ActionStatus.UNVERIFIED, "I set the brightness, but could not check it."
        )

    def screenshot(self, folder: Path) -> ExecutionResult:
        action = "take_screenshot"
        try:
            with _real_pixels():
                width, height, pixels = self._grab()
            folder.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y-%m-%d %H.%M.%S")
            path = folder / f"Screenshot {stamp}.png"
            with path.open("xb") as out:  # Never replaces an earlier picture.
                out.write(png_bytes(width, height, pixels))
        except Exception as exc:
            return self._no(action, f"I could not take a screenshot ({type(exc).__name__}).")
        return self._result(
            action, ActionStatus.VERIFIED,
            "Saved a screenshot. Say open my screenshots to see it.",
        )

    @staticmethod
    def _grab() -> tuple[int, int, bytes]:
        import win32con
        import win32gui
        import win32ui

        metric = ctypes.windll.user32.GetSystemMetrics
        left, top, width, height = (metric(i) for i in (76, 77, 78, 79))  # All screens together.
        desktop = win32gui.GetDesktopWindow()
        source = win32gui.GetWindowDC(desktop)
        try:
            screen = win32ui.CreateDCFromHandle(source)
            memory, picture = screen.CreateCompatibleDC(), win32ui.CreateBitmap()
            picture.CreateCompatibleBitmap(screen, width, height)
            memory.SelectObject(picture)
            memory.BitBlt((0, 0), (width, height), screen, (left, top), win32con.SRCCOPY)
            pixels = picture.GetBitmapBits(True)
            memory.DeleteDC()
            win32gui.DeleteObject(picture.GetHandle())
        finally:
            win32gui.ReleaseDC(desktop, source)
        if len(pixels) != width * height * 4:
            raise ValueError("unexpected picture format")
        return width, height, pixels

    def lock(self) -> ExecutionResult:
        if _lock_windows():
            return self._result(
                "lock_computer", ActionStatus.UNVERIFIED, "Locking the laptop."
            )
        return self._no("lock_computer", "Windows did not accept the lock.", "refused")

    # --- Window layout ---------------------------------------------------------------------

    def arrange(self, win: WindowIdentity, side: str) -> ExecutionResult:
        """Put a window on the left or right half of its screen, visible on top."""
        with _real_pixels():
            return self._arrange(win, side)

    def _arrange(self, win: WindowIdentity, side: str) -> ExecutionResult:
        action, name = "arrange_windows", app_name(win.app_id)
        if problem := self._bring(win, action):
            return problem
        if self._windows.set_window_state(win, "normal").status == ActionStatus.FAILED:
            return self._no(action, f"{name} did not accept a new size.", "refused")
        left, top, right, bottom = _work_area(win.hwnd)
        half = (right - left) // 2
        want = (left if side == "left" else left + half, top, half, bottom - top)
        _place(win.hwnd, *want)
        self._sleep(0.25)
        shown, outer = _visible_frame(win.hwnd), _outer_frame(win.hwnd)
        # Windows adds an invisible border, so correct for it once.
        _place(
            win.hwnd, want[0] - (shown[0] - outer[0]), want[1] - (shown[1] - outer[1]),
            want[2] + (outer[2] - outer[0]) - (shown[2] - shown[0]),
            want[3] + (outer[3] - outer[1]) - (shown[3] - shown[1]),
        )
        goal = (want[0], want[1], want[0] + want[2], want[1] + want[3])

        def _fits() -> bool:
            now = _visible_frame(win.hwnd)
            return all(abs(a - b) <= 12 for a, b in zip(now, goal, strict=True))

        if self._until(_fits, 2.0):
            return self._result(action, ActionStatus.VERIFIED, f"{name} is on the {side}.")
        return self._result(
            action, ActionStatus.UNVERIFIED,
            f"I moved {name} to the {side}, but it does not get as narrow as half the screen.",
        )

    # --- Save, copy, paste, undo -------------------------------------------------------------

    def edit(self, win: WindowIdentity, command: str) -> ExecutionResult:
        action, name = "edit_command", app_name(win.app_id)
        if self._windows.get_foreground() != win.hwnd or not self._windows.verify_identity(win)[0]:
            return self._no(action, f"{name} is no longer in front.", "wrong_foreground")
        if name.lower() in {"word", "microsoft word"}:
            return self._edit_word(win, command)
        if win.app_id == "notepad":
            return self._edit_notepad(win, command)
        if win.app_id in SUPPORTED_BROWSER_IDS and command == "copy":
            return self._press_copy(win)
        return self._no(action, f"I can do that only in Word and Notepad, not in {name}.")

    def _done(self, command: str) -> ExecutionResult:
        words = {
            "save": "Saved.", "copy": "Copied.", "paste": "Pasted.", "undo": "Undone.",
            "redo": "Done again.", "select": "Selected everything.",
        }
        return self._result("edit_command", ActionStatus.VERIFIED, words[command])

    def _edit_word(self, win: WindowIdentity, command: str) -> ExecutionResult:
        action = "edit_command"
        try:
            word = keys.RealTextWriter._word_object(win.hwnd)
            if not word or not word.Documents.Count:
                return self._no(action, "No Word document is open.")
            doc, chosen = word.ActiveDocument, word.Selection
            if command == "save":
                if not str(doc.Path or ""):
                    return self._no(
                        action, "This document has no name yet. Save it once yourself, "
                        "then I can save it for you.", "no_name",
                    )
                doc.Save()
                return self._done(command) if doc.Saved else self._result(
                    action, ActionStatus.UNVERIFIED, "Word did not confirm that it was saved."
                )
            if command == "copy":
                if chosen.Start == chosen.End:
                    return self._no(action, "Select the text you want first.", "nothing_selected")
                chosen.Copy()
            elif command == "paste":
                chosen.Collapse(0)  # After selected text, so nothing is replaced.
                chosen.Paste()
            elif command == "select":
                doc.Content.Select()
            elif not (doc.Undo(1) if command == "undo" else doc.Redo(1)):
                return self._no(action, f"There is nothing to {command}.", "nothing_there")
        except Exception as exc:
            return self._no(
                action, "Word did not accept that. Close any open Word dialog and ask again. "
                f"({type(exc).__name__})", "word_busy",
            )
        return self._done(command)

    def _edit_notepad(self, win: WindowIdentity, command: str) -> ExecutionResult:
        action = "edit_command"
        if command == "redo":
            return self._no(action, "I can redo only in Word.")
        if command == "save":
            title = self._title(win.hwnd)
            if not title.startswith("*") and "Untitled" not in title:
                return self._result(
                    action, ActionStatus.ALREADY_SATISFIED, "There is nothing new to save."
                )
            if problem := self._keys_in(win, _VK_S):
                return problem
            if self._until(lambda: not self._title(win.hwnd).startswith("*"), 2.0):
                return self._done(command)
            return self._result(
                action, ActionStatus.UNVERIFIED,
                "Notepad may be asking for a file name. Please choose it yourself.",
            )
        writer = keys.RealTextWriter(self._windows)
        box = writer._notepad_box(win.hwnd)
        hwnd = int(box.CurrentNativeWindowHandle or 0) if box is not None else 0
        if not hwnd:
            return self._no(action, "I could not reach the text in Notepad.", "no_text_box")
        before, clip = keys.element_text(box), _clipboard_number()
        if command == "select":
            keys._message(hwnd, 0x00B1, 0, -1)
            return self._done(command)
        message = {"copy": 0x0301, "paste": 0x0302, "undo": 0x0304}[command]
        keys._message(hwnd, message, 0, 0)
        if command == "copy":
            changed = _clipboard_number() != clip
            return self._done(command) if changed else self._no(
                action, "Select the text you want first.", "nothing_selected"
            )
        if self._until(lambda: keys.element_text(box) != before, 1.5):
            return self._done(command)
        return self._no(action, f"There is nothing to {command}.", "nothing_there")

    def _keys_in(self, win: WindowIdentity, letter: int) -> ExecutionResult | None:
        if self._until(lambda: not keys._held_modifier(keys.VK_SHIFT), 2.0) is False:
            return self._no("edit_command", "A Shift, Ctrl, Alt or Windows key is held down.")
        if self._windows.get_foreground() != win.hwnd:
            return self._no("edit_command", "Another window came to the front.", "wrong_foreground")
        if not keys.press(keys.VK_CONTROL, letter):
            return self._no("edit_command", "Windows did not accept the keys.", "refused")
        return None

    def _press_copy(self, win: WindowIdentity) -> ExecutionResult:
        clip = _clipboard_number()
        if problem := self._keys_in(win, _VK_C):
            return problem
        if self._until(lambda: _clipboard_number() != clip, 1.5):
            return self._done("copy")
        return self._no("edit_command", "Select the text you want first.", "nothing_selected")

    # --- Reading ---------------------------------------------------------------------------

    def _documents(self, hwnd: int) -> list[Any]:
        return [d for d in self._of_kind(hwnd, _DOCUMENT) if self._seen(d)]

    def page_text(self, win: WindowIdentity) -> str:
        """The page's main part when it marks one, otherwise all of its text."""

        def _read() -> str:
            for doc in self._documents(win.hwnd):
                try:
                    pattern = self._pattern(doc, "Text")
                    mains = self._find(win.hwnd, _LANDMARK, _MAIN_LANDMARK, doc)
                    for main in mains[:1]:
                        text = str(pattern.RangeFromChild(main).GetText(MAX_PAGE_CHARS) or "")
                        if len(text.split()) >= _FIRST_N:
                            return text
                    if text := str(pattern.DocumentRange.GetText(MAX_PAGE_CHARS) or "").strip():
                        return text
                except Exception:
                    continue
            return ""

        return str(self._until(_read, 5.0, 0.5) or "")

    def selected_text(self, win: WindowIdentity) -> str:
        for doc in self._documents(win.hwnd):
            try:
                parts = self._pattern(doc, "Text").GetSelection()
                text = " ".join(
                    str(parts.GetElement(i).GetText(MAX_PAGE_CHARS) or "")
                    for i in range(parts.Length)
                ).strip()
            except Exception:
                continue
            if text:
                return text
        return ""

    def document_text(self, win: WindowIdentity) -> str:
        """The open Word document or Notepad text."""
        try:
            if win.app_id == "notepad":
                box = keys.RealTextWriter(self._windows)._notepad_box(win.hwnd)
                return keys.element_text(box)[:MAX_PAGE_CHARS] if box is not None else ""
            word = keys.RealTextWriter._word_object(win.hwnd)
            if word and word.Documents.Count:
                return str(word.ActiveDocument.Content.Text or "")[:MAX_PAGE_CHARS]
        except Exception:
            return ""
        return ""


def _clipboard_number() -> int:
    return int(ctypes.windll.user32.GetClipboardSequenceNumber())


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _corners(r: wintypes.RECT) -> tuple[int, int, int, int]:
    return r.left, r.top, r.right, r.bottom


def _work_area(hwnd: int) -> tuple[int, int, int, int]:
    user32 = ctypes.windll.user32
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    info = _MonitorInfo()
    info.cbSize = ctypes.sizeof(info)
    user32.GetMonitorInfoW(wintypes.HMONITOR(user32.MonitorFromWindow(hwnd, 2)), ctypes.byref(info))
    return _corners(info.rcWork)


def _outer_frame(hwnd: int) -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return _corners(rect)


def _visible_frame(hwnd: int) -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)):
        return _outer_frame(hwnd)
    return _corners(rect)
