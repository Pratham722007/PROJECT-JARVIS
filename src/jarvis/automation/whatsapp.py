"""Writes a WhatsApp message for the owner, and sends it only when the owner says so.

Guarantees:
- Text goes only into a chat whose shown name is exactly the name the owner said. Anything else,
  such as "Rahul Sharma" for "Rahul", stops before a single letter of the message is typed.
- `open_chat` only searches a name and opens the first chat it finds. It writes nothing there.
- Writing never sends. `send` presses Enter once, and only if the chat still has that name and
  the box still holds exactly the text that was written.
- Chat names and messages are read in memory only to check this. They are never logged.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable
from typing import Any, Protocol

from jarvis.automation import writer as keys
from jarvis.automation.results import ActionStatus, ExecutionResult

_EDIT, _TEXT, _BUTTON = 50004, 50020, 50000
_SEARCH_RE = re.compile(r"search", re.IGNORECASE)
_MESSAGE_RE = re.compile(r"type|message", re.IGNORECASE)
_GRID, _ROW = 50028, 50029
_INFO_RE = re.compile(r"(?:group|contact|business|community|channel) info (.+)", re.IGNORECASE)
_TO_RE = re.compile(r"type a message to (?:group )?(.+)", re.IGNORECASE)
_LIST_RE = re.compile(r"(?:search results|chat list)\.?", re.IGNORECASE)
_PICTURES = {"So", "Sk", "Cn", "Cf", "Co", "Cs"}
_HEADER_PX = 150  # The chat's name stands within this distance below the top of the window.


class MessengerProtocol(Protocol):
    """Interface enabling pure offline fakes in pytest."""

    def write(self, app_id: str, contact: str, text: str) -> ExecutionResult: ...
    def open_chat(self, app_id: str, name: str) -> ExecutionResult: ...
    def send(self, app_id: str, contact: str, text: str) -> ExecutionResult: ...


def is_chat_with(
    contact: str, labels: list[tuple[str, int, int]], *, column: int, top: int,
    part: bool = False,
) -> bool:
    """Does the open chat's header show exactly this name? `labels`: (text, left, top edge).

    `part`: a longer name that contains it is enough."""
    want = keys.squeeze(contact)
    shown = [
        keys.squeeze(text) for text, left, y in labels
        if left >= column and top <= y <= top + _HEADER_PX
    ]
    return bool(want) and any(s == want or part and want in s for s in shown)


def _sayable(name: str) -> str:
    """A chat's name without pictures, which speech and some terminals cannot show."""
    return " ".join("".join(c for c in name if unicodedata.category(c) not in _PICTURES).split())


class RealWhatsApp:
    def __init__(
        self,
        windows: Any,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        stopped: Callable[[], bool] = lambda: False,
    ) -> None:
        self._writer = keys.RealTextWriter(windows, clock=clock, sleeper=sleeper, stopped=stopped)
        self._windows = windows
        self._sleep = sleeper

    @staticmethod
    def _no(action: str, message: str, code: str) -> ExecutionResult:
        return ExecutionResult(ActionStatus.FAILED, action, message, error_code=code)

    def _box(self, hwnd: int, *, search: bool) -> Any | None:
        found = []
        for box in self._writer._boxes(hwnd):
            words = keys._describe(box)
            is_search = bool(_SEARCH_RE.search(words))
            if is_search == search and (search or _MESSAGE_RE.search(words)):
                found.append(box)
        if search:
            return found[0] if len(found) == 1 else self._box_above_list(hwnd)
        return max(found, key=lambda b: b.CurrentBoundingRectangle.bottom, default=None)

    def _box_above_list(self, hwnd: int) -> Any | None:
        """While it holds text, WhatsApp's search box has no name. It stands above the results."""
        lists = [
            g.CurrentBoundingRectangle for g in self._writer._controls(hwnd, _GRID)
            if _LIST_RE.fullmatch(str(g.CurrentName or "").strip())
        ]
        found = []
        for box in self._writer._boxes(hwnd):
            r = box.CurrentBoundingRectangle
            if str(box.CurrentName or "").strip():
                continue
            if any(x.left <= r.left and r.right <= x.right and r.bottom <= x.top for x in lists):
                found.append(box)
        return found[0] if len(found) == 1 else None

    def open_chat(self, app_id: str, name: str) -> ExecutionResult:
        """Search the name and open the chat that comes first, whatever its full name is."""
        action = "open_chat"
        name = keys.clean_text(name, keep_lines=False).strip()
        win, info = self._writer._bring_up(app_id, action)
        if win is None:
            return info
        hwnd = win.hwnd
        if not info and self._open_chat(hwnd, name) is not None:
            return ExecutionResult(ActionStatus.ALREADY_SATISFIED, action, f"{name} is open.")
        first, why = self._search(hwnd, name, slow=bool(info))
        if why:
            return self._no(action, why, "no_search")
        if not first:
            return self._no(action, f"WhatsApp found no chat for {name}.", "not_found")
        if not keys.press(keys.VK_RETURN):  # In the search box this only opens a chat.
            return self._no(action, "Windows did not accept the Enter key.", "key_refused")
        want = keys.squeeze(first)

        def _opened() -> str:
            shown = self._shown_chat(hwnd)
            key = keys.squeeze(shown)
            return shown if key and want.startswith(key) else ""

        if shown := self._writer._until(_opened, 6.0, 0.4):
            return ExecutionResult(
                ActionStatus.VERIFIED, action, f"Opened {_sayable(shown) or name} in WhatsApp.",
                dispatched=True,
            )
        return ExecutionResult(
            ActionStatus.UNVERIFIED, action,
            f"I searched {name} in WhatsApp and asked for the first chat, but could not check "
            "it. Please look.", dispatched=True,
        )

    def _search(self, hwnd: int, name: str, *, slow: bool) -> tuple[str, str]:
        """Type a name in the search box. Gives (first result, why it could not be done)."""
        # WhatsApp needs a while after it starts, until its messages are loaded.
        box = self._writer._until(lambda: self._box(hwnd, search=True), 40.0 if slow else 8.0, 0.5)
        if not box:
            return "", "I could not find WhatsApp's search box."
        if not self._focus(box, hwnd):
            return "", "I could not select WhatsApp's search box."
        before = self._first_result(hwnd)
        if not keys._is_empty(box, keys.element_text(box)):
            keys.press(keys.VK_CONTROL, 0x41)  # An old search is replaced by the new one.
            self._sleep(0.1)
            if not self._writer._focused_on(box, hwnd):
                return "", "Something changed in WhatsApp just now."
        typed, why = self._writer._type(hwnd, name)
        if not typed:
            return "", f"I stopped because {why}."
        # Until the new results are there, Enter would open the first chat of the old list.
        first, same = before, 0
        for _ in range(16):
            self._sleep(0.3)
            now = self._first_result(hwnd)
            same = same + 1 if now == first else 0
            first = now
            if same >= 2 and first != before:
                break
        if not self._writer._focused_on(box, hwnd) or (
            keys.squeeze(keys.element_text(box)) != keys.squeeze(name)
        ):
            return "", "Something changed in WhatsApp just now."
        return first, ""

    def _first_result(self, hwnd: int) -> str:
        """The uppermost chat in the list: its name, then the time. Compared in memory only."""
        lists = [
            g.CurrentBoundingRectangle for g in self._writer._controls(hwnd, _GRID)
            if _LIST_RE.fullmatch(str(g.CurrentName or "").strip())
        ]
        if not lists:
            return ""
        rows = []
        for row in self._writer._controls(hwnd, _ROW):
            r = row.CurrentBoundingRectangle
            # The name stands right of the picture. Headings such as "Chats" start at the edge.
            if lists[0].left + 60 < r.left < lists[0].right and r.top >= lists[0].top:
                rows.append((r.top, str(row.CurrentName or "").strip()))
        return min(rows)[1] if rows else ""

    def _shown_chat(self, hwnd: int) -> str:
        """The name of the open chat, from its header button or its message box."""
        for button in self._writer._controls(hwnd, _BUTTON):
            if m := _INFO_RE.fullmatch(str(button.CurrentName or "").strip()):
                return m[1]
        box = self._box(hwnd, search=False)
        m = _TO_RE.search(str(box.CurrentName or "")) if box is not None else None
        return m[1].strip() if m else ""

    def _open_chat(self, hwnd: int, contact: str, *, part: bool = False) -> Any | None:
        """The message box, if the chat on screen is the one with this contact.

        `part`: the shown name may be longer, which is enough for opening but never for writing.
        """
        box = self._box(hwnd, search=False)
        if box is None:
            return None
        labels = []
        for kind in (_TEXT, _BUTTON):
            for label in self._writer._controls(hwnd, kind):
                try:
                    r = label.CurrentBoundingRectangle
                    labels.append((str(label.CurrentName or ""), r.left, r.top))
                except Exception:
                    continue
        from jarvis.automation.desktop import _visible_frame

        column = box.CurrentBoundingRectangle.left - 160  # Buttons stand left of the box.
        top = _visible_frame(hwnd)[1]
        return box if is_chat_with(contact, labels, column=column, top=top, part=part) else None

    def _focus(self, box: Any, hwnd: int) -> bool:
        try:
            box.SetFocus()
        except Exception:
            return False
        return bool(self._writer._until(lambda: self._writer._focused_on(box, hwnd), 2.0))

    def write(self, app_id: str, contact: str, text: str) -> ExecutionResult:
        action = "write_message"
        text = keys.clean_text(text, keep_lines=False).strip()
        win, info = self._writer._bring_up(app_id, action)
        if win is None:
            return info
        hwnd = win.hwnd
        chat = self._writer._until(lambda: self._open_chat(hwnd, contact), 3.0, 0.5)
        if not chat:
            chat, why = self._find_chat(hwnd, contact, slow=bool(info))
            if not chat:
                return self._no(action, f"{why} Nothing was written.", "no_chat")
        if not keys._is_empty(chat, keys.element_text(chat)):
            return self._no(
                action, f"There is already text in the chat with {contact}. Please check it first.",
                "other_text",
            )
        if not self._focus(chat, hwnd):
            return self._no(action, "I could not select the message box.", "no_text_box")
        typed, why = self._writer._type(hwnd, text)
        if not typed:
            return self._no(
                action, f"I stopped writing because {why}. Part of the text may be there.",
                "typing_stopped",
            )
        want = keys.squeeze(text)
        if self._writer._until(
            lambda: (b := self._open_chat(hwnd, contact)) is not None
            and keys.squeeze(keys.element_text(b)) == want, 3.0, 0.4,
        ):
            return ExecutionResult(
                ActionStatus.VERIFIED, action,
                f"Written to {contact} on WhatsApp: {text} Say send it to send.", dispatched=True,
            )
        return ExecutionResult(
            ActionStatus.UNVERIFIED, action,
            f"I typed it for {contact}, but could not read it back. Please look before sending it.",
            dispatched=True,
        )

    def _find_chat(self, hwnd: int, contact: str, *, slow: bool) -> tuple[Any | None, str]:
        """Search the name and open the first result, which is then checked by its shown name."""
        first, why = self._search(hwnd, contact, slow=slow)
        if why:
            return None, why
        if not first:
            return None, f"WhatsApp found no chat for {contact}."
        if not keys.press(keys.VK_RETURN):  # In the search box this only opens a chat.
            return None, "Windows did not accept the Enter key."
        chat = self._writer._until(lambda: self._open_chat(hwnd, contact), 4.0, 0.4)
        return chat, f"I found no chat called exactly {contact}. Say the name as WhatsApp shows it."

    def send(self, app_id: str, contact: str, text: str) -> ExecutionResult:
        action = "send_message"
        text = keys.clean_text(text, keep_lines=False).strip()
        if not self._windows.list_windows(app_id=app_id):
            return self._no(action, "WhatsApp is not open. Nothing was sent.", "not_open")
        win, info = self._writer._bring_up(app_id, action)
        if win is None:
            return info
        hwnd, want = win.hwnd, keys.squeeze(text)
        box = self._writer._until(lambda: self._open_chat(hwnd, contact), 4.0, 0.4)
        if not box:
            return self._no(
                action, f"The chat with {contact} is not open any more. Nothing was sent.",
                "no_chat",
            )
        if keys.squeeze(keys.element_text(box)) != want:
            return self._no(
                action, f"The text for {contact} is not what I wrote. Nothing was sent.",
                "other_text",
            )
        if not self._focus(box, hwnd):
            return self._no(action, "I could not select the message box. Nothing was sent.",
                            "no_text_box")
        if not self._writer._until(lambda: not keys._held_modifier(keys.VK_SHIFT), 2.0):
            return self._no(action, "A key is being held down. Nothing was sent.", "key_held")
        # The last look, immediately before the key.
        last = self._open_chat(hwnd, contact)
        if (
            self._writer.stopped() or last is None
            or keys.squeeze(keys.element_text(last)) != want
            or not self._writer._focused_on(last, hwnd)
        ):
            return self._no(action, "Something changed just now. Nothing was sent.", "changed")
        if not keys.press(keys.VK_RETURN):
            return self._no(action, "Windows did not accept the Enter key. Nothing was sent.",
                            "key_refused")

        def _gone() -> bool:
            fresh = self._open_chat(hwnd, contact)
            return fresh is not None and keys._is_empty(fresh, keys.element_text(fresh))

        if self._writer._until(_gone, 5.0, 0.3):
            return ExecutionResult(
                ActionStatus.VERIFIED, action, f"Sent to {contact} on WhatsApp.", dispatched=True
            )
        return ExecutionResult(
            ActionStatus.UNVERIFIED, action,
            f"I pressed Enter once, but could not check that {contact}'s message was sent. "
            "Please look before you ask again.", dispatched=True,
        )
