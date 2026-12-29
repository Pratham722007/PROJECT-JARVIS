"""Writes a WhatsApp message for the owner, and sends it only when the owner says so.

Guarantees:
- Text goes only into a chat whose shown name is exactly the name the owner said. Anything else,
  such as "Rahul Sharma" for "Rahul", stops before a single letter of the message is typed.
- Writing never sends. `send` presses Enter once, and only if the chat still has that name and
  the box still holds exactly the text that was written.
- Chat names and messages are read in memory only to check this. They are never logged.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any, Protocol

from jarvis.automation import writer as keys
from jarvis.automation.results import ActionStatus, ExecutionResult

_EDIT, _TEXT, _BUTTON = 50004, 50020, 50000
_SEARCH_RE = re.compile(r"search", re.IGNORECASE)
_MESSAGE_RE = re.compile(r"type|message", re.IGNORECASE)
_HEADER_PX = 150  # The chat's name stands within this distance below the top of the window.


class MessengerProtocol(Protocol):
    """Interface enabling pure offline fakes in pytest."""

    def write(self, app_id: str, contact: str, text: str) -> ExecutionResult: ...
    def send(self, app_id: str, contact: str, text: str) -> ExecutionResult: ...


def is_chat_with(
    contact: str, labels: list[tuple[str, int, int]], *, column: int, top: int
) -> bool:
    """Does the open chat's header show exactly this name? `labels`: (text, left, top edge)."""
    want = keys.squeeze(contact)
    return bool(want) and any(
        keys.squeeze(text) == want and left >= column and top <= y <= top + _HEADER_PX
        for text, left, y in labels
    )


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
            return found[0] if len(found) == 1 else None
        return max(found, key=lambda b: b.CurrentBoundingRectangle.bottom, default=None)

    def _open_chat(self, hwnd: int, contact: str) -> Any | None:
        """The message box, if the chat on screen is the one with this contact."""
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
        return box if is_chat_with(contact, labels, column=column, top=top) else None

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
        box = self._writer._until(lambda: self._box(hwnd, search=True), 15.0 if slow else 5.0, 0.5)
        if not box:
            return None, "I could not find WhatsApp's search box."
        if not keys._is_empty(box, keys.element_text(box)):
            return None, "WhatsApp's search box already has text in it. Please clear it first."
        if not self._focus(box, hwnd):
            return None, "I could not select WhatsApp's search box."
        typed, why = self._writer._type(hwnd, contact)
        if not typed:
            return None, f"I stopped because {why}."
        self._sleep(1.5)  # Results appear a moment after the last letter.
        if not self._writer._focused_on(box, hwnd) or (
            keys.squeeze(keys.element_text(box)) != keys.squeeze(contact)
        ):
            return None, "Something changed in WhatsApp just now."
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
