"""Focused-terminal push-to-talk lifecycle (no global keyboard hooks or admin rights)."""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

# Windows virtual-key codes for focused console polling (zero global hooks / keyloggers).
VK_F8 = 0x77
VK_ESCAPE = 0x1B


@dataclass(frozen=True)
class KeyCapabilities:
    """Honest report of whether true hold-to-talk key-up detection is available."""

    hold_to_talk_available: bool
    mode_label: str
    detail: str


def detect_console_ptt_support() -> KeyCapabilities:
    """Detect whether the current interactive Windows terminal supports focused key-up polling."""
    if sys.platform != "win32" or not sys.stdin.isatty():
        return KeyCapabilities(
            hold_to_talk_available=False,
            mode_label="toggle (/listen + Enter to stop)",
            detail=(
                "Non-interactive or non-Windows terminal detected; "
                "use /listen (press Enter to stop) instead of F8 hold-to-talk."
            ),
        )
    return KeyCapabilities(
        hold_to_talk_available=True,
        mode_label="focused hold-to-talk (hold F8, release to stop; Esc cancels)",
        detail=(
            "Uses focused Windows console polling (no global keyboard hooks or admin rights). "
            "If your terminal intercepts F8, use /listen as a fallback."
        ),
    )


class PushToTalkController:
    """Serializes press/release/cancel transitions and ignores key auto-repeat."""

    def __init__(
        self,
        *,
        on_start: Callable[[], None] | None = None,
        on_stop: Callable[[], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self._on_start = on_start
        self._on_stop = on_stop
        self._on_cancel = on_cancel
        self._lock = threading.Lock()
        self._held = False
        self._session_count = 0

    @property
    def is_held(self) -> bool:
        with self._lock:
            return self._held

    @property
    def session_count(self) -> int:
        with self._lock:
            return self._session_count

    def handle_key_down(self) -> bool:
        """Start one recording session on initial press; ignore repeated key-down events."""
        with self._lock:
            if self._held:
                return False
            self._held = True
            self._session_count += 1
        if self._on_start is not None:
            self._on_start()
        return True

    def handle_key_up(self) -> bool:
        """Finish active session on release; ignore stray releases."""
        with self._lock:
            if not self._held:
                return False
            self._held = False
        if self._on_stop is not None:
            self._on_stop()
        return True

    def handle_cancel(self) -> bool:
        """Cancel active press/session immediately."""
        with self._lock:
            was_held = self._held
            self._held = False
        if self._on_cancel is not None:
            self._on_cancel()
        return was_held


def _is_console_focused() -> bool:
    """Return True only when this console window holds foreground focus on Windows."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        console_hwnd = kernel32.GetConsoleWindow()
        foreground_hwnd = user32.GetForegroundWindow()
        return bool(console_hwnd and foreground_hwnd and console_hwnd == foreground_hwnd)
    except Exception:
        return False


def wait_for_focused_f8_or_cancel(
    *,
    cancel_event: threading.Event,
    poll_interval_s: float = 0.02,
    on_press: Callable[[], None] | None = None,
    on_release: Callable[[], None] | None = None,
    on_cancel: Callable[[], None] | None = None,
    max_hold_seconds: float = 15.0,
) -> str:
    """Wait for a single focused F8 hold-and-release or Escape press on Windows.

    Returns 'completed', 'cancelled', 'focus_lost', or 'timeout'.
    """
    if sys.platform != "win32":
        return "cancelled"
    import ctypes

    user32 = ctypes.windll.user32
    controller = PushToTalkController(
        on_start=on_press,
        on_stop=on_release,
        on_cancel=on_cancel,
    )
    hold_started = 0.0

    while not cancel_event.is_set():
        if user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
            if _is_console_focused():
                controller.handle_cancel()
                return "cancelled"

        f8_down = bool(user32.GetAsyncKeyState(VK_F8) & 0x8000)
        focused = _is_console_focused()

        if f8_down and focused:
            if controller.handle_key_down():
                hold_started = time.monotonic()
            elif (time.monotonic() - hold_started) >= max_hold_seconds:
                controller.handle_key_up()
                return "timeout"
        elif controller.is_held:
            if not focused:
                controller.handle_cancel()
                return "focus_lost"
            controller.handle_key_up()
            return "completed"

        time.sleep(poll_interval_s)

    controller.handle_cancel()
    return "cancelled"
