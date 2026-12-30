"""Confirmed Phase 6 launches: approved URL, granted folder, note file, editor workspace.

Guarantees:
- Uses trusted absolute executables with `shell=False` and a single validated argument.
- Launches at most once; an unverified result is reported and never retried.
- Window titles and address-bar text are compared in memory only (never logged or returned).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import unquote, urlparse

from jarvis.automation.catalog import APPROVED_APP_SPECS, resolve_trusted_executable
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import enumerate_approved_windows
from jarvis.browser.registry import validate_approved_url
from jarvis.files.finder import SCRIPTS, runs_when_opened

_EDITORS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "VS Code",
        (
            r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
        ),
    ),
    (
        "Antigravity IDE",
        (r"%LOCALAPPDATA%\Programs\Antigravity IDE\Antigravity IDE.exe",),
    ),
)


def resolve_editor() -> tuple[str, Path] | None:
    """Return (display name, trusted executable) for the first supported editor."""
    for name, candidates in _EDITORS:
        for raw in candidates:
            path = Path(os.path.expandvars(raw))
            if path.is_file():
                return name, path
    return None


def default_browser_id() -> str | None:
    """Prefer Chrome, then Edge (never a third-party or shell-associated handler)."""
    for app_id in ("chrome", "edge"):
        if resolve_trusted_executable(app_id) is not None:
            return app_id
    return None


def normalize_address(text: str) -> str:
    """Reduce an address-bar string to a comparable host/path without scheme or www."""
    low = text.strip()
    for prefix in ("https://", "http://"):
        if low.lower().startswith(prefix):
            low = low[len(prefix):]
    if low.lower().startswith("www."):
        low = low[4:]
    return low.rstrip("/")


def address_matches(expected_url: str, shown: str) -> bool:
    """True when the address bar shows the same approved host as the opened URL."""
    want = normalize_address(urlparse(expected_url).hostname or "").lower()
    have = normalize_address(shown).split("/", 1)[0].split("?", 1)[0].lower()
    return bool(want) and have == want


_UIA_TAB_ITEM, _UIA_EDIT, _UIA_DOCUMENT = 50019, 50004, 50030
_UIA_VALUE_PROPERTY = 30045
_ADDRESS_BAR_CLASS = "OmniboxViewViews"  # Same in every display language.


def scan_browser_frame(
    root: Any, first_child: Callable[[Any], Any], next_sibling: Callable[[Any], Any],
    *, max_nodes: int = 600,
) -> tuple[str, int]:
    """Return (address bar text, tab count) from browser controls, never from page content."""
    address, tabs, seen = "", 0, 0
    queue = [root]
    while queue and seen < max_nodes:
        node = queue.pop(0)
        seen += 1
        kind = node.CurrentControlType
        if kind == _UIA_DOCUMENT:
            continue
        if kind == _UIA_TAB_ITEM:
            tabs += 1
            continue
        if kind == _UIA_EDIT and node.CurrentClassName == _ADDRESS_BAR_CLASS:
            address = str(node.GetCurrentPropertyValue(_UIA_VALUE_PROPERTY) or "")
            continue
        child = first_child(node)
        while child:
            queue.append(child)
            child = next_sibling(child)
    return address, tabs


def _read_browser_frame(hwnd: int) -> tuple[str, int]:
    try:
        from pywinauto.uia_defines import IUIA

        uia = IUIA().iuia
        walker = uia.ControlViewWalker
        return scan_browser_frame(
            uia.ElementFromHandle(hwnd), walker.GetFirstChildElement, walker.GetNextSiblingElement
        )
    except Exception:
        return "", 0


def _window_title(hwnd: int) -> str:
    try:
        import ctypes

        user32 = ctypes.windll.user32
        length = int(user32.GetWindowTextLengthW(hwnd))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return ""


def _titles_for_process(process_name: str) -> list[str]:
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    import psutil

    user32 = ctypes.windll.user32
    titles: list[str] = []
    names: dict[int, str] = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd: int, _l: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in names:
            try:
                names[pid.value] = psutil.Process(pid.value).name().lower()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                names[pid.value] = ""
        if names[pid.value] == process_name.lower():
            title = _window_title(int(hwnd))
            if title:
                titles.append(title)
        return True

    user32.EnumWindows(_cb, 0)
    return titles


def _explorer_windows() -> list[tuple[str, int]]:
    """(folder, window) for each folder File Explorer shows now (memory only)."""
    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()  # Spoken requests are handled on another thread.
        try:
            found: list[tuple[str, int]] = []
            for win in win32com.client.Dispatch("Shell.Application").Windows():
                url = str(getattr(win, "LocationURL", "") or "")
                if url.lower().startswith("file:///"):
                    path = os.path.normcase(os.path.normpath(unquote(url[8:])))
                    found.append((path, int(getattr(win, "HWND", 0) or 0)))
            return found
        finally:
            win = None
            pythoncom.CoUninitialize()
    except Exception:
        return []


def _open_explorer_folders() -> list[str]:
    """Return folder paths currently shown by File Explorer (memory only)."""
    return [path for path, _ in _explorer_windows()]


def open_folder_now(last: Path | None) -> Path | None:
    """The folder the owner is looking at in File Explorer, else `last` (memory only).

    One Explorer window can hold several tabs. Its title names the tab that is in front.
    """
    shown = _explorer_windows()
    if not shown:
        return last
    try:
        import win32gui

        front = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(front).lower()
    except Exception:
        front, title = 0, ""
    want = os.path.normcase(os.path.normpath(str(last))) if last is not None else ""
    in_front = [p for p, h in shown if h == front]
    named = [
        p for p in in_front
        if (f"({p[:2]})" in title if len(p) <= 3 else title.startswith(os.path.basename(p)))
    ]
    for group in (named, in_front, [p for p, _ in shown]):
        if want and want in group:
            return last
        if len(set(group)) == 1:
            return Path(group[0]).resolve()
    return last


# Terminals and folder windows can carry a file's name in their title without showing it.
_NOT_A_VIEWER = frozenset({
    "ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow", "mintty",
    "CabinetWClass",
})


def _windows_showing(path: Path) -> dict[int, str]:
    """Windows whose title, or address bar in a browser, names this file (memory only)."""
    try:
        import win32gui

        found: dict[int, str] = {}
        stem = re.compile(rf"(?<!\w){re.escape(path.stem)}(?!\w)", re.IGNORECASE)

        def _look(hwnd: int, _: object) -> bool:
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) not in _NOT_A_VIEWER:
                title = win32gui.GetWindowText(hwnd)
                if stem.search(title):
                    found[hwnd] = title
            return True

        win32gui.EnumWindows(_look, None)
        if path.suffix.lower() in _BROWSER_FILES:  # A PDF's tab may show another title.
            for app_id in ("chrome", "edge"):
                for win in enumerate_approved_windows(app_id=app_id):
                    if win.window_state != "minimized" and win.hwnd not in found:
                        shown = unquote(_read_browser_frame(win.hwnd)[0])
                        if shown.lower().endswith(path.name.lower()):
                            found[win.hwnd] = shown
        return found
    except Exception:
        return {}


_BROWSER_FILES = frozenset({
    ".pdf", ".html", ".htm", ".svg", ".xml", ".json", ".webp", ".mhtml", ".txt",
})


def _start_file(path: str) -> None:
    """Open a file with the app Windows uses for it, as a double-click does."""
    os.startfile(path)


def _raise_window(hwnd: int) -> None:
    """Bring a window that was just opened to the front, without any key press."""
    from jarvis.automation.windows import RealWindowsAdapter

    try:
        RealWindowsAdapter()._issue_focus_once(hwnd)
    except OSError:
        pass


class LauncherProtocol(Protocol):
    """Interface enabling pure offline fakes in pytest."""

    def open_url(self, app_id: str, url: str) -> ExecutionResult: ...
    def open_folder(self, path: Path, label: str) -> ExecutionResult: ...
    def open_text_file(self, path: Path, label: str) -> ExecutionResult: ...
    def open_file(self, path: Path, label: str) -> ExecutionResult: ...
    def open_workspace(self, path: Path, label: str) -> ExecutionResult: ...


class RealLauncher:
    """One-shot launcher for approved Phase 6 targets with read-only verification."""

    def __init__(
        self,
        *,
        popen: Callable[..., Any] = subprocess.Popen,
        opener: Callable[[str], None] = _start_file,
        raiser: Callable[[int], None] = _raise_window,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        verify_timeout_s: float = 8.0,
    ) -> None:
        self._popen = popen
        self._opener, self._raiser = opener, raiser
        self._clock = clock
        self._sleeper = sleeper
        self._verify_timeout_s = verify_timeout_s

    def _launch(self, argv: list[str]) -> str:
        env = {
            k: v for k, v in os.environ.items()
            if k != "ELECTRON_RUN_AS_NODE" and not k.startswith("VSCODE_")
        }
        try:
            self._popen(
                argv, shell=False, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            return str(exc)
        return ""

    def _poll(self, check: Callable[[], bool]) -> tuple[bool, float]:
        start = self._clock()
        while True:
            if check():
                return True, round((self._clock() - start) * 1000.0, 2)
            if self._clock() - start >= self._verify_timeout_s:
                return False, round((self._clock() - start) * 1000.0, 2)
            self._sleeper(0.2)

    def _finish(
        self, action: str, argv: list[str], check: Callable[[], bool], done: str, unsure: str
    ) -> ExecutionResult:
        err = self._launch(argv)
        if err:
            return ExecutionResult(
                ActionStatus.FAILED, action, f"Could not start it: {err}",
                error_code="launch_failed",
            )
        ok, verify_ms = self._poll(check)
        return ExecutionResult(
            ActionStatus.VERIFIED if ok else ActionStatus.UNVERIFIED,
            action, done if ok else unsure, dispatched=True, verify_ms=verify_ms,
        )

    def open_url(self, app_id: str, url: str) -> ExecutionResult:
        action = "navigate"
        ok, err = validate_approved_url(url)
        if not ok:
            return ExecutionResult(ActionStatus.DENIED, action, err)
        exe = resolve_trusted_executable(app_id)
        spec = APPROVED_APP_SPECS.get(app_id)
        if exe is None or spec is None or not spec.is_browser:
            return ExecutionResult(
                ActionStatus.UNSUPPORTED, action, "No approved browser (Chrome or Edge) was found.",
            )
        host = urlparse(url).hostname or ""
        before = {
            w.hwnd: _read_browser_frame(w.hwnd) for w in enumerate_approved_windows(app_id=app_id)
        }

        def _shown() -> bool:
            for win in enumerate_approved_windows(app_id=app_id):
                if win.window_state == "minimized":
                    continue
                shown, tabs = _read_browser_frame(win.hwnd)
                old_shown, old_tabs = before.get(win.hwnd, ("", 0))
                # The site may already have been open, so a new tab also counts as a change.
                if address_matches(url, shown) and (shown != old_shown or tabs > old_tabs):
                    return True
            return False

        return self._finish(
            action, [str(exe), url], _shown,
            f"Opened {host} in {spec.display_name} (its address bar shows that site).",
            f"Asked {spec.display_name} to open {host}, but could not verify the address bar. "
            "Check the browser; nothing was retried.",
        )

    def open_folder(self, path: Path, label: str) -> ExecutionResult:
        exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"
        want = os.path.normcase(os.path.normpath(str(path)))
        res = self._finish(
            "open_folder", [str(exe), str(path)], lambda: want in _open_explorer_folders(),
            f"Opened folder '{label}' in File Explorer.",
            f"Asked File Explorer to open '{label}', but could not verify its window.",
        )
        if res.status is ActionStatus.VERIFIED:
            hwnd = next((h for p, h in reversed(_explorer_windows()) if p == want and h), 0)
            if hwnd:
                self._raiser(hwnd)
        return res

    def open_file(self, path: Path, label: str) -> ExecutionResult:
        """Open a file as a double-click does. Nothing that would run a program is started:
        scripts are shown as text, programs and shortcuts are shown in their folder."""
        action = "open_file"
        if not path.is_file():
            return ExecutionResult(
                ActionStatus.FAILED, action, f"{label} is not there any more.",
                error_code="not_found",
            )
        if path.suffix.lower() in SCRIPTS:
            res = self.open_text_file(path, label)
            note = " I show scripts as text and never run them."
            return replace(res, action=action, message=res.message + note)
        if runs_when_opened(path):
            exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"
            folder = os.path.normcase(os.path.normpath(str(path.parent)))
            return self._finish(
                action, [str(exe), f"/select,{path}"], lambda: folder in _open_explorer_folders(),
                f"{label} is a program or shortcut, so I did not start it. I opened its folder.",
                f"{label} is a program or shortcut, so I did not start it. I asked File Explorer "
                "to show its folder.",
            )
        before = _windows_showing(path)
        try:
            self._opener(str(path))
        except OSError as exc:
            none = getattr(exc, "winerror", 0) == 1155
            return ExecutionResult(
                ActionStatus.FAILED, action,
                f"No app on this laptop opens {path.suffix} files." if none
                else f"Windows could not open {label}.", error_code="launch_failed",
            )
        shown: dict[int, str] = {}
        start = self._clock()

        def _open_now() -> bool:
            now = _windows_showing(path)
            new = {h: t for h, t in now.items() if before.get(h) != t}
            # It may have been open already. Then no new window comes.
            shown.update(new or (now if self._clock() - start > 2.5 else {}))
            return bool(shown)

        ok, verify_ms = self._poll(_open_now)
        if ok:
            self._raiser(next(iter(shown)))
        return ExecutionResult(
            ActionStatus.VERIFIED if ok else ActionStatus.UNVERIFIED, action,
            f"Opened {label}." if ok else
            f"I asked Windows to open {label}, but I could not see its window. Please look at the "
            "screen.", dispatched=True, verify_ms=verify_ms,
        )

    def open_text_file(self, path: Path, label: str) -> ExecutionResult:
        exe = resolve_trusted_executable("notepad")
        if exe is None:
            return ExecutionResult(
                ActionStatus.UNSUPPORTED, "open_note_notepad", "Notepad was not found."
            )

        def _shown() -> bool:
            return any(
                path.stem.lower() in _window_title(w.hwnd).lower()
                for w in enumerate_approved_windows(app_id="notepad")
            )

        return self._finish(
            "open_note_notepad", [str(exe), str(path)], _shown,
            f"Opened '{label}' in Notepad.",
            f"Asked Notepad to open '{label}', but could not verify its window.",
        )

    def open_workspace(self, path: Path, label: str) -> ExecutionResult:
        editor = resolve_editor()
        if editor is None:
            return ExecutionResult(
                ActionStatus.UNSUPPORTED, "open_workspace",
                "No supported editor (VS Code or Antigravity IDE) was found.",
            )
        name, exe = editor
        return self._finish(
            "open_workspace", [str(exe), str(path)],
            lambda: any(path.name.lower() in t.lower() for t in _titles_for_process(exe.name)),
            f"Opened workspace '{label}' in {name}.",
            f"Asked {name} to open workspace '{label}', but could not verify its window.",
        )
