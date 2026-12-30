"""Writes the owner's words into a fixed set of apps, and plays or pauses Spotify.

Guarantees:
- Only `PLACES` can receive text. Terminals, Run boxes and password fields never do.
- The right window and the right text box must be in front immediately before and during typing.
  If anything else comes to the front, typing stops at once and the result says so.
- Text goes after what is already there. Nothing is selected, replaced or saved.
- Writing never sends. Only `send_prompt` presses Enter, once, in an AI app's prompt box, and
  only if the box still holds what it held when it was checked.
- Screen text is read in memory only to check the result (never logged or returned).
"""

from __future__ import annotations

import ctypes
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from typing import Any, Protocol
from urllib.parse import quote

from jarvis.automation.catalog import app_name
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import WindowIdentity

_UIA_EDIT, _UIA_DOCUMENT, _UIA_BUTTON, _UIA_COMBO = 50004, 50030, 50000, 50003
_UIA_GRID, _UIA_LIST, _UIA_DATA_ITEM, _UIA_LIST_ITEM = 50028, 50008, 50029, 50007
_UIA_LINK = 50005
_UIA_CONTROL_TYPE = 30003
_SUBTREE = 4

# How each AI app's prompt box introduces itself, and boxes that must never be used.
_PROMPT_HINT_RE = re.compile(
    r"prompt|ask|message|reply|chat|type|enter|describe|how can i help|anything|plan|build",
    re.IGNORECASE,
)
_NEVER_RE = re.compile(
    r"terminal|console|shell|password|passcode|address and search|search tabs|find in|"
    r"editor content",
    re.IGNORECASE,
)
_ADDRESS_BAR_CLASS = "OmniboxViewViews"


def squeeze(text: str) -> str:
    """Compare text without spacing, quotes style or case, which apps may change."""
    return re.sub(r"[\W_]+", "", text).lower()


class TextWriterProtocol(Protocol):
    """Interface enabling pure offline fakes in pytest."""

    def write(self, place: str, app_id: str, text: str) -> ExecutionResult: ...
    def send_prompt(self, app_id: str, only: str = "", having: str = "") -> ExecutionResult: ...
    def search_spotify(self, app_id: str, words: str) -> ExecutionResult: ...
    def play_song(self, app_id: str, song: str) -> ExecutionResult: ...
    def set_playing(self, app_id: str, playing: bool) -> ExecutionResult: ...


# --- Keyboard ------------------------------------------------------------------------------


class _KeyInput(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MouseInput(ctypes.Structure):  # Gives the union the size Windows expects.
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
    ]


class _InputUnion(ctypes.Union):
    _fields_ = [("ki", _KeyInput), ("mi", _MouseInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _InputUnion)]


_KEY_UP, _UNICODE = 0x0002, 0x0004
VK_RETURN, VK_ESCAPE, VK_CONTROL, VK_END, VK_PLAY_PAUSE = 0x0D, 0x1B, 0x11, 0x23, 0xB3
VK_SHIFT = 0x10


def _send(keys: list[tuple[int, int, int]]) -> bool:
    """Send (virtual key, scan code, flags) events. True when Windows accepted all of them."""
    events = (_Input * len(keys))()
    for slot, (vk, scan, flags) in zip(events, keys, strict=True):
        slot.type = 1
        slot.u.ki = _KeyInput(vk, scan, flags, 0, 0)
    sent = ctypes.windll.user32.SendInput(len(keys), events, ctypes.sizeof(_Input))
    return int(sent) == len(keys)


def text_keys(text: str) -> list[tuple[int, int, int]]:
    """Key events for literal characters. They carry the character itself, never a shortcut."""
    out: list[tuple[int, int, int]] = []
    for ch in text:
        if ch == "\n":
            out += [(VK_RETURN, 0, 0), (VK_RETURN, 0, _KEY_UP)]
            continue
        raw = ch.encode("utf-16-le")
        for i in range(0, len(raw), 2):
            unit = int.from_bytes(raw[i:i + 2], "little")
            out += [(0, unit, _UNICODE), (0, unit, _UNICODE | _KEY_UP)]
    return out


def press(*vks: int) -> bool:
    return _send([(vk, 0, 0) for vk in vks] + [(vk, 0, _KEY_UP) for vk in reversed(vks)])


def _held_modifier(*also: int) -> bool:
    get = ctypes.windll.user32.GetAsyncKeyState
    return any(get(vk) & 0x8000 for vk in (0x11, 0x12, 0x5B, 0x5C, *also))  # Ctrl, Alt, Windows.


def clean_text(text: str, *, keep_lines: bool) -> str:
    """Drop control characters. A new line would send a chat message, so it becomes a space."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not keep_lines:
        text = re.sub(r"\s*\n\s*", " ", text)
    return "".join(ch for ch in text if ch == "\n" or ord(ch) >= 32).replace("\x7f", "")


# --- Reading controls ----------------------------------------------------------------------


_com_ready = threading.local()


def _uia() -> Any:
    from pywinauto.uia_defines import IUIA

    if not getattr(_com_ready, "done", False):  # Needed once in every thread that reads controls.
        import comtypes

        try:
            comtypes.CoInitializeEx()
        except OSError:
            pass  # This thread already started it in the other mode, which works too.
        _com_ready.done = True
    return IUIA().iuia


def wake_controls(hwnd: int) -> None:
    """Ask an app built on Chromium to describe its page, as a screen reader would.

    ChatGPT, Antigravity and similar apps show no text boxes until they are asked once.
    """
    for page in (hwnd, *child_windows(hwnd, "Chrome_RenderWidgetHostHWND")):
        ctypes.windll.user32.SendMessageTimeoutW(page, 0x003D, 0, 1, 0x0002, 500, None)


def press_control(element: Any) -> bool:
    """Press a button, link or menu button without the mouse. False when it accepts none."""
    from pywinauto.uia_defines import get_elem_interface

    for name, press_it in (
        ("Invoke", lambda p: p.Invoke()), ("ExpandCollapse", lambda p: p.Expand()),
        ("Toggle", lambda p: p.Toggle()), ("LegacyIAccessible", lambda p: p.DoDefaultAction()),
    ):
        try:
            pattern = get_elem_interface(element, name)
        except Exception:
            continue  # It is not that kind of control.
        try:
            press_it(pattern)
            return True
        except Exception:
            return False  # It may have been pressed, so nothing else is tried.
    return False


def element_text(element: Any) -> str:
    from pywinauto.uia_defines import get_elem_interface

    for name, read in (
        ("Value", lambda p: p.CurrentValue),
        ("Text", lambda p: p.DocumentRange.GetText(200_000)),
    ):
        try:
            got = read(get_elem_interface(element, name))
            if got:
                return str(got)
        except Exception:
            continue
    return ""


def _message(hwnd: int, msg: int, wparam: int, lparam: Any) -> int:
    send = ctypes.windll.user32.SendMessageW
    send.restype = ctypes.c_ssize_t
    if isinstance(lparam, str):
        lparam = ctypes.cast(ctypes.create_unicode_buffer(lparam), ctypes.c_void_p).value
    return int(send(
        wintypes.HWND(hwnd), wintypes.UINT(msg), ctypes.c_size_t(wparam), ctypes.c_ssize_t(lparam)
    ))


def child_windows(hwnd: int, class_name: str) -> list[int]:
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _child(child: int, _l: int) -> bool:
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(child, name, 64)
        if name.value == class_name:
            found.append(int(child))
        return True

    user32.EnumChildWindows(hwnd, _child, 0)
    return found


def _editable(element: Any) -> bool:
    from pywinauto.uia_defines import get_elem_interface

    try:
        if element.CurrentIsPassword or not element.CurrentIsEnabled:
            return False
        if element.CurrentControlType == _UIA_COMBO:
            get_elem_interface(element, "Text")  # A plain drop-down list has no text to edit.
        if element.CurrentControlType in {_UIA_EDIT, _UIA_COMBO}:
            try:
                return not get_elem_interface(element, "Value").CurrentIsReadOnly
            except Exception:
                return True
        if element.CurrentControlType == _UIA_DOCUMENT:  # Notepad's page, not a web page.
            return "RichEdit" in str(element.CurrentClassName or "")
    except Exception:
        return False
    return False


def _describe(element: Any) -> str:
    try:
        return " ".join(
            str(v or "") for v in (
                element.CurrentName, element.CurrentAutomationId, element.CurrentClassName,
                element.CurrentHelpText,
            )
        )
    except Exception:
        return ""


def _is_empty(box: Any, text: str) -> bool:
    """Nothing typed yet. Some boxes report their own hint, such as "Ask Gemini", as text."""
    return squeeze(text) in squeeze(_describe(box)) if squeeze(text) else not text.strip()


def choose_prompt_box(boxes: list[tuple[str, int, int]]) -> int | None:
    """Pick the prompt box from (description, width, bottom edge). None when it is unclear."""
    usable = [(i, b) for i, b in enumerate(boxes) if not _NEVER_RE.search(b[0]) and b[1] >= 120]
    hinted = [(i, b) for i, b in usable if _PROMPT_HINT_RE.search(b[0])]
    pool = hinted or (usable if len(usable) == 1 else [])
    if not pool:
        return None
    return max(pool, key=lambda p: (p[1][2], p[1][1]))[0]  # The lowest, then the widest.


class RealTextWriter:
    """Types into, and checks, the real apps. Every action is tried once."""

    def __init__(
        self,
        windows: Any,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        popen: Callable[..., Any] = subprocess.Popen,
        stopped: Callable[[], bool] = lambda: False,
    ) -> None:
        self._windows = windows
        self._clock = clock
        self._sleep = sleeper
        self._popen = popen
        self.stopped = stopped

    # --- Shared steps ----------------------------------------------------------------------

    def _until(self, check: Callable[[], Any], seconds: float, pause: float = 0.15) -> Any:
        end = self._clock() + seconds
        while True:
            got = check()
            if got or self._clock() >= end or self.stopped():
                return got
            self._sleep(pause)

    def _bring_up(self, app_id: str, action: str) -> tuple[WindowIdentity | None, Any]:
        """Open the app if needed and put its front-most window in front."""
        name = app_name(app_id)
        fresh = False
        wins = self._windows.list_windows(app_id=app_id)
        if not wins:
            res = self._windows.open_app(app_id)
            fresh = True
            wins = self._windows.list_windows(app_id=app_id)
            if not wins:
                if res.status in {ActionStatus.VERIFIED, ActionStatus.UNVERIFIED}:
                    msg = f"{name} did not show a window in time. Nothing was written."
                    return None, ExecutionResult(ActionStatus.FAILED, action, msg)
                return None, ExecutionResult(res.status, action, res.message)
        win = wins[0]
        res = self._windows.focus_window(win)
        if res.status not in {ActionStatus.VERIFIED, ActionStatus.ALREADY_SATISFIED}:
            return None, ExecutionResult(
                ActionStatus.FAILED, action,
                f"Windows did not let me bring {name} to the front, so I did nothing. "
                "Click it once and ask again.", error_code="wrong_foreground",
            )
        return win, fresh

    def _type(self, hwnd: int, text: str) -> tuple[bool, str]:
        """Type in small pieces, checking before each that the same window is still in front."""
        if self._until(lambda: not _held_modifier(), 2.0) is False:
            return False, "a Ctrl, Alt or Windows key is being held down"
        done = 0
        while done < len(text):
            if self.stopped():
                return False, "you stopped me"
            if self._windows.get_foreground() != hwnd:
                return False, "another window came to the front"
            piece = text[done:done + 40]
            if not _send(text_keys(piece)):
                return False, "Windows did not accept the typing"
            done += len(piece)
            self._sleep(0.02)
        return True, ""

    @staticmethod
    def _insert(box: Any, text: str) -> tuple[bool, str]:
        """Add text at the end of a Windows text control. Ctrl+Z in the app takes it back."""
        hwnd = int(box.CurrentNativeWindowHandle or 0)
        if not hwnd:
            return False, "its text area could not be reached"
        _message(hwnd, 0x00B1, 0x7FFFFFFF, 0x7FFFFFFF)  # EM_SETSEL: the end, nothing selected.
        _message(hwnd, 0x00C2, 1, text.replace("\n", "\r\n"))  # EM_REPLACESEL, can be undone.
        return True, ""

    def _finish(
        self, name: str, where: str, typed: bool, why: str, seen: bool, extra: str = ""
    ) -> ExecutionResult:
        if not typed:
            return ExecutionResult(
                ActionStatus.FAILED, "write_text",
                f"I stopped writing in {name} because {why}. Part of the text may be there.",
                dispatched=True, error_code="typing_stopped",
            )
        if seen:
            return ExecutionResult(
                ActionStatus.VERIFIED, "write_text", f"Written in {where}.{extra}",
                dispatched=True,
            )
        return ExecutionResult(
            ActionStatus.UNVERIFIED, "write_text",
            f"I typed it in {where}, but could not read it back to check.{extra}",
            dispatched=True,
        )

    def _no(self, message: str, code: str = "no_text_box") -> ExecutionResult:
        return ExecutionResult(ActionStatus.FAILED, "write_text", message, error_code=code)

    # --- Writing ---------------------------------------------------------------------------

    def write(self, place: str, app_id: str, text: str) -> ExecutionResult:
        if sys.platform != "win32":
            return ExecutionResult(
                ActionStatus.UNSUPPORTED, "write_text", "Writing in apps needs Windows."
            )
        text = clean_text(text, keep_lines=place in {"notepad", "word"})
        if not text.strip():
            return self._no("There was nothing to write.", "empty_text")
        if place == "word":
            return self._write_word(app_id, text)
        win, info = self._bring_up(app_id, "write_text")
        if win is None:
            return info
        name = app_name(app_id)
        finder = {"notepad": self._notepad_box, "chrome": self._page_box, "edge": self._page_box}
        find = finder.get(place, self._prompt_box)
        box = self._until(lambda: find(win.hwnd), 15.0 if info else 8.0, 0.4)
        if box is None:
            if place in {"chrome", "edge"}:
                return self._no(
                    f"Click the box in {name} where you want the text, then ask again."
                )
            return self._no(f"I could not find the box to write in {name}. Nothing was written.")
        where = name if place in {"notepad", "chrome", "edge"} else f"{name}'s prompt box"
        try:
            box.SetFocus()
        except Exception:
            return self._no(f"I could not select the text box in {name}. Nothing was written.")
        if not self._until(lambda: self._focused_on(box, win.hwnd), 2.0):
            return self._no(f"I could not select the text box in {name}. Nothing was written.")
        before = element_text(box)
        press(VK_CONTROL, VK_END)  # Also drops any selection, so nothing can be replaced.
        self._sleep(0.05)
        lead = "\n" if place == "notepad" else " "
        if _is_empty(box, before) or before[-1:].isspace():
            lead = ""
        if place == "notepad":  # Notepad garbles fast typing, so it gets the text in one piece.
            typed, why = self._insert(box, lead + text)
        else:
            typed, why = self._type(win.hwnd, lead + text)
        want = squeeze(text)
        already = squeeze(before).count(want)

        def _shown() -> bool:
            if squeeze(element_text(box)).count(want) > already:
                return True
            fresh = find(win.hwnd)  # Some pages replace the box once it holds text.
            return fresh is not None and squeeze(element_text(fresh)).count(want) > already

        seen = typed and bool(self._until(_shown, 3.0, 0.4))
        extra = "" if place in {"notepad", "chrome", "edge"} else " Not sent yet."
        return self._finish(name, where, typed, why, seen, extra)

    def send_prompt(self, app_id: str, only: str = "", having: str = "") -> ExecutionResult:
        """Press Enter once in an AI app's prompt box, as the owner asked.

        `only`: the box must hold exactly these words, so an older draft is never sent along.
        `having`: the box must contain these words, for an app the owner is not looking at.
        """
        if sys.platform != "win32":
            return ExecutionResult(
                ActionStatus.UNSUPPORTED, "send_prompt", "Sending in apps needs Windows."
            )
        name = app_name(app_id)

        def _not_sent(why: str, code: str) -> ExecutionResult:
            return ExecutionResult(
                ActionStatus.FAILED, "send_prompt", f"{why} Nothing was sent.", error_code=code
            )

        if not self._windows.list_windows(app_id=app_id):
            return _not_sent(f"{name} is not open.", "not_open")
        win, info = self._bring_up(app_id, "send_prompt")
        if win is None:
            return info
        box = self._until(lambda: self._prompt_box(win.hwnd), 8.0, 0.4)
        if not box:
            return _not_sent(f"I could not find the prompt box in {name}.", "no_text_box")
        text = element_text(box)
        if _is_empty(box, text):
            return _not_sent(f"The prompt box in {name} is empty.", "empty_text")
        if only and squeeze(text) != squeeze(only):
            return _not_sent(
                f"There is other text in the prompt box in {name} too. Please check it first.",
                "other_text",
            )
        if having and squeeze(having) not in squeeze(text):
            return _not_sent(
                f"The text in {name} is not what I wrote. Please check it first.", "other_text"
            )
        if text.lstrip().startswith("/") or text.split()[-1].startswith(("@", "/")):
            return _not_sent(  # Enter would pick from the app's menu instead of sending.
                f"This looks like a command for {name}. Please press Enter yourself.", "app_command"
            )
        try:
            box.SetFocus()
        except Exception:
            return _not_sent(f"I could not select the prompt box in {name}.", "no_text_box")
        if not self._until(lambda: self._focused_on(box, win.hwnd), 2.0):
            return _not_sent(f"I could not select the prompt box in {name}.", "no_text_box")
        if not self._until(lambda: not _held_modifier(VK_SHIFT), 2.0):
            return _not_sent("A Shift, Ctrl, Alt or Windows key is being held down.", "key_held")
        # The last look, immediately before the key.
        if self.stopped():
            return _not_sent("You stopped me.", "stopped")
        if element_text(box) != text or not self._focused_on(box, win.hwnd):
            return _not_sent(f"Something changed in {name} just now.", "changed")
        if not press(VK_RETURN):
            return _not_sent("Windows did not accept the Enter key.", "key_refused")

        def _gone() -> bool:
            fresh = self._prompt_box(win.hwnd)  # Read again: some apps replace the box.
            if fresh is None:
                return False
            now = element_text(fresh)
            return _is_empty(fresh, now) or squeeze(text) not in squeeze(now)

        if self._until(_gone, 5.0, 0.3):
            return ExecutionResult(
                ActionStatus.VERIFIED, "send_prompt", f"Sent in {name}.", dispatched=True
            )
        return ExecutionResult(
            ActionStatus.UNVERIFIED, "send_prompt",
            f"I pressed Enter in {name} once, but could not check that it was sent. "
            "It may still be busy with an answer. Please look before you ask again.",
            dispatched=True,
        )

    def _focused_on(self, box: Any, hwnd: int) -> bool:
        if self._windows.get_foreground() != hwnd:
            return False
        try:
            uia = _uia()
            focused = uia.GetFocusedElement()
            if focused.CurrentIsPassword:
                return False
            return bool(uia.CompareElements(focused, box)) or bool(box.CurrentHasKeyboardFocus)
        except Exception:
            return False

    def _boxes(self, hwnd: int, kinds: tuple[int, ...] = (_UIA_EDIT,)) -> list[Any]:
        try:
            found = [e for kind in kinds for e in self._controls(hwnd, kind)]
            return [e for e in found if _editable(e) and not e.CurrentIsOffscreen]
        except Exception:
            return []

    @staticmethod
    def _controls(hwnd: int, kind: int) -> list[Any]:
        uia = _uia()
        wake_controls(hwnd)
        hits = uia.ElementFromHandle(hwnd).FindAll(
            _SUBTREE, uia.CreatePropertyCondition(_UIA_CONTROL_TYPE, kind)
        )
        found: dict[Any, Any] = {}
        for i in range(hits.Length):  # WhatsApp lists the same control many times over.
            element = hits.GetElement(i)
            try:
                key: Any = tuple(element.GetRuntimeId())
            except Exception:
                key = i
            found.setdefault(key, element)
        return list(found.values())

    def _notepad_box(self, hwnd: int) -> Any | None:
        boxes = self._boxes(hwnd, (_UIA_DOCUMENT, _UIA_EDIT))
        return max(boxes, key=self._area, default=None)

    @staticmethod
    def _area(element: Any) -> int:
        r = element.CurrentBoundingRectangle
        return max(0, r.right - r.left) * max(0, r.bottom - r.top)

    def _prompt_box(self, hwnd: int) -> Any | None:
        boxes = self._boxes(hwnd, (_UIA_EDIT, _UIA_COMBO))  # Antigravity uses the second kind.
        rows = []
        for box in boxes:
            r = box.CurrentBoundingRectangle
            rows.append((_describe(box), r.right - r.left, r.bottom))
        pick = choose_prompt_box(rows)
        return None if pick is None else boxes[pick]

    def _page_box(self, hwnd: int) -> Any | None:
        """The box the owner clicked, or the page's only big text box, or the address bar."""
        try:
            focused = _uia().GetFocusedElement()
            if _editable(focused) and not _NEVER_RE.search(_describe(focused)):
                return focused
        except Exception:
            pass
        boxes = self._boxes(hwnd, (_UIA_EDIT, _UIA_COMBO))
        page = [
            b for b in boxes
            if str(b.CurrentClassName or "") != _ADDRESS_BAR_CLASS
            and not _NEVER_RE.search(_describe(b))
        ]
        if len(page) == 1:
            return page[0]
        return next(
            (b for b in boxes if str(b.CurrentClassName or "") == _ADDRESS_BAR_CLASS), None
        )

    def _write_word(self, app_id: str, text: str) -> ExecutionResult:
        win, info = self._bring_up(app_id, "write_text")
        if win is None:
            return info
        try:
            word = self._until(lambda: self._word_object(win.hwnd), 6.0 if info else 1.0, 0.4)
            if not word and self._windows.get_foreground() == win.hwnd:
                press(VK_ESCAPE)  # Word's start page: Escape opens a blank document.
                word = self._until(lambda: self._word_object(win.hwnd), 6.0, 0.4)
            if not word:
                return self._no("Word is open but not ready yet. Ask again in a moment.")
            doc = word.ActiveDocument if word.Documents.Count else word.Documents.Add()
            if doc.ReadOnly or doc.ProtectionType != -1:
                return self._no("This Word document cannot be edited. Nothing was written.")
            chosen = word.Selection
            chosen.Collapse(0)  # After any selected text, so it cannot be replaced.
            start = chosen.Start
            gap = start > 0 and str(doc.Range(start - 1, start).Text or "").strip() != ""
            written = (" " if gap else "") + text.replace("\n", "\r")
            chosen.InsertAfter(written)
            chosen.Collapse(0)
            seen = squeeze(text) in squeeze(str(doc.Range(start, chosen.End).Text or ""))
        except Exception as exc:
            return self._no(
                "Word did not accept the text. Close any open Word dialog and ask again. "
                f"({type(exc).__name__})", "word_busy",
            )
        return self._finish("Word", "Word", True, "", seen)

    @staticmethod
    def _word_object(hwnd: int) -> Any | None:
        """Word's own interface for the document shown in this window."""
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        for page in child_windows(hwnd, "_WwG"):
            handle = _message(page, 0x003D, 0, -16)  # WM_GETOBJECT, OBJID_NATIVEOM.
            if handle:
                view = pythoncom.ObjectFromLresult(handle, pythoncom.IID_IDispatch, 0)
                return win32com.client.Dispatch(view).Application
        return None

    # --- Spotify ---------------------------------------------------------------------------

    def _title(self, hwnd: int) -> str:
        length = int(ctypes.windll.user32.GetWindowTextLengthW(hwnd))
        buf = ctypes.create_unicode_buffer(length + 1)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value

    def _playing(self, hwnd: int) -> str:
        """Spotify shows 'Artist - Song' as its window title only while it plays."""
        title = self._title(hwnd)
        return title if " - " in title else ""

    def search_spotify(self, app_id: str, words: str) -> ExecutionResult:
        win, res = self._open_search(app_id, words, "navigate_search")
        if win is None:
            return res
        return ExecutionResult(
            ActionStatus.VERIFIED if res else ActionStatus.UNVERIFIED, "navigate_search",
            f"Searched Spotify for {words}." if res
            else f"I asked Spotify to search for {words}, but could not check the page.",
            dispatched=True,
        )

    def _open_search(self, app_id: str, words: str, action: str) -> tuple[Any, Any]:
        win, info = self._bring_up(app_id, action)
        if win is None:
            return None, info
        if info:
            self._sleep(3.0)  # A Spotify that has just started ignores a search at first.
        address = "spotify:search:" + quote(" ".join(words.split())[:200], safe="")
        try:
            self._popen(
                ["explorer.exe", address], shell=False, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            return None, ExecutionResult(ActionStatus.FAILED, action, f"Spotify failed: {exc}")
        want = squeeze(words)

        def _shown() -> bool:
            try:
                boxes = self._controls(win.hwnd, _UIA_COMBO)
                return any(want == squeeze(element_text(b)) for b in boxes)
            except Exception:
                return False

        shown = self._until(_shown, 10.0, 0.4)
        return win, bool(shown)

    def play_song(self, app_id: str, song: str) -> ExecutionResult:
        action = "play_music"
        win, shown = self._open_search(app_id, song, action)
        if win is None:
            return shown
        before = self._playing(win.hwnd)
        button = self._until(lambda: self._play_button(win.hwnd, song), 10.0, 0.5)
        if not button:
            return ExecutionResult(
                ActionStatus.PARTIAL, action,
                f"I searched Spotify for {song}, but could not find its play button. "
                "Click the song you want.", dispatched=True,
            )
        try:
            from pywinauto.uia_defines import get_elem_interface

            get_elem_interface(button, "Invoke").Invoke()
        except Exception as exc:
            return ExecutionResult(
                ActionStatus.FAILED, action, f"Spotify did not accept Play ({type(exc).__name__}).",
                dispatched=True,
            )
        now = self._until(
            lambda: (t := self._playing(win.hwnd)) and (t != before) and t, 12.0, 0.3
        )
        if now:
            return ExecutionResult(
                ActionStatus.VERIFIED, action, f"Playing {now} on Spotify.", dispatched=True
            )
        return ExecutionResult(
            ActionStatus.UNVERIFIED, action,
            f"I pressed play for {song}, but could not check that the music started.",
            dispatched=True,
        )

    def _play_button(self, hwnd: int, song: str) -> Any | None:
        try:
            found = [
                (b, name) for b in self._controls(hwnd, _UIA_BUTTON)
                if song_score(name := str(b.CurrentName or ""), "", song)[0]
            ][:25]
            rows = [(name, self._row_text(b)) for b, name in found]
        except Exception:
            return None
        pick = choose_song(rows, song)
        return None if pick is None else found[pick][0]

    @staticmethod
    def _row_text(button: Any) -> str:
        """The song and artist names in the search result row that holds this button."""
        uia = _uia()
        walker, row, node = uia.ControlViewWalker, None, button
        for _ in range(8):
            node = walker.GetParentElement(node)
            if not node or node.CurrentControlType in {_UIA_GRID, _UIA_LIST}:
                break
            if node.CurrentControlType in {_UIA_DATA_ITEM, _UIA_LIST_ITEM}:
                row = node
        if row is None:
            return ""
        parts = row.FindAll(_SUBTREE, uia.CreatePropertyCondition(_UIA_CONTROL_TYPE, _UIA_LINK))
        return " ".join(str(parts.GetElement(i).CurrentName or "") for i in range(parts.Length))

    def set_playing(self, app_id: str, playing: bool) -> ExecutionResult:
        action = "play_music"
        wins = self._windows.list_windows(app_id=app_id)
        if not wins:
            return ExecutionResult(ActionStatus.DENIED, action, "Spotify is not open.")
        hwnd = wins[0].hwnd
        if bool(self._playing(hwnd)) == playing:
            word = "already playing" if playing else "not playing"
            return ExecutionResult(ActionStatus.ALREADY_SATISFIED, action, f"Spotify is {word}.")
        press(VK_PLAY_PAUSE)
        ok = self._until(lambda: bool(self._playing(hwnd)) == playing, 3.0)
        return ExecutionResult(
            ActionStatus.VERIFIED if ok else ActionStatus.UNVERIFIED, action,
            ("Playing again." if playing else "Paused.") if ok
            else "I pressed the play/pause key, but Spotify did not change.", dispatched=True,
        )


def song_score(button: str, row: str, song: str) -> tuple[int, bool, int]:
    """(asked words found, title is exactly what was asked, minus words nobody asked for)."""
    if not button.lower().startswith("play "):
        return 0, False, 0
    skip = {"by", "the", "a", "from", "song"}
    want = {w for w in re.findall(r"\w+", song.lower()) if w not in skip}
    title = re.sub(r"\(.*?\)|\[.*?\]", " ", button[5:].lower())
    words = {w for w in re.findall(r"\w+", title) if w not in skip}
    everything = set(re.findall(r"\w+", f"{button[5:]} {row}".lower()))
    return len(want & everything), bool(words) and words <= want, -len(words - want)


def choose_song(rows: list[tuple[str, str]], song: str) -> int | None:
    """Best 'Play <title>' button from (button name, song and artist names in its row)."""
    scored = [(song_score(name, row, song), -i) for i, (name, row) in enumerate(rows)]
    best = max(scored, default=((0, False, 0), 0))
    return -best[1] if best[0][0] else None
