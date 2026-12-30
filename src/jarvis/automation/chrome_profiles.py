"""Switches between the owner's Chrome profiles, and opens a site in one of them.

Guarantees:
- A profile is found only by the account the owner wrote in their private profile file. Speech
  picks one of those names; it never becomes part of a command line.
- Only the sites in `SITES` are opened, by fixed address. No sign-in, password or setting is
  touched, and no profile is created: a missing one is reported.
- Account names, page addresses and titles are compared in memory only (never logged).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from jarvis.automation import launcher
from jarvis.automation.catalog import resolve_trusted_executable
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import WindowIdentity, front_app_window, get_window_app_id
from jarvis.browser.registry import validate_approved_url

_ACTION = "switch_profile"
_GOOD = {ActionStatus.VERIFIED, ActionStatus.ALREADY_SATISFIED}
_FOLDER_RE = re.compile(r"Default|Profile \d{1,4}")


@dataclass(frozen=True)
class Site:
    name: str
    url: str
    said: tuple[str, ...]  # Squashed names people say.
    follows: bool = True  # Comes along when the profile is switched while it is in front.


SITES: tuple[Site, ...] = (
    Site("Google Classroom", "https://classroom.google.com/", ("classroom", "classrooms")),
    Site("Gmail", "https://mail.google.com/", ("gmail", "mail", "email", "mails", "inbox")),
    Site("Google Drive", "https://drive.google.com/", ("drive",)),
    Site("Google Calendar", "https://calendar.google.com/", ("calendar",)),
    Site("Google Docs", "https://docs.google.com/document/", ("docs", "doc")),
    Site("Google Sheets", "https://docs.google.com/spreadsheets/", ("sheets", "sheet")),
    Site("Google Slides", "https://docs.google.com/presentation/", ("slides", "slide")),
    Site("Google Forms", "https://docs.google.com/forms/", ("forms", "form")),
    Site("Google Meet", "https://meet.google.com/", ("meet",)),
    Site("Google Keep", "https://keep.google.com/", ("keep",)),
    Site("Google Photos", "https://photos.google.com/", ("photos",)),
    Site("NotebookLM", "https://notebooklm.google.com/", ("notebooklm", "notebook")),
    Site("Gemini", "https://gemini.google.com/", ("gemini",)),
    Site("YouTube", "https://www.youtube.com/", ("youtube", "yt"), follows=False),
    Site("Google", "https://www.google.com/", ("google",), follows=False),
    Site("GitHub", "https://github.com/", ("github",), follows=False),
)
_HOSTS = frozenset(s.url.split("/")[2] for s in SITES)


def site_called(said: str) -> Site | None:
    """'google classroom' -> that site, or None."""
    key = re.sub(r"[^a-z0-9]", "", said.lower())
    short = key.removeprefix("google") or key
    return next((s for s in SITES if key in s.said or short in s.said), None)


def site_at(address: str) -> Site | None:
    """The site an address bar shows. Docs, Sheets, Slides and Forms share one host."""
    shown = launcher.normalize_address(address).lower() + "/"
    return next(
        (s for s in SITES if shown.startswith(launcher.normalize_address(s.url).lower() + "/")),
        None,
    )


def user_data_folder() -> Path:
    return Path(os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data"))


def folder_for(email: str, root: Path) -> str:
    """The profile folder that is signed in with this account, or ""."""
    try:
        state = json.loads((root / "Local State").read_text(encoding="utf-8"))
        rows = state["profile"]["info_cache"]
        for folder, row in rows.items():
            if str(row.get("user_name") or "").lower() == email.lower():
                return folder if _FOLDER_RE.fullmatch(folder) else ""
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        pass
    return ""


def folder_of_window(window_id: str) -> str:
    """Chrome names the profile in each window's ID: 'Chrome.UserData.Profile9'."""
    m = re.fullmatch(r"Chrome(?:\.UserData\.(\w+))?", window_id)
    if m is None:
        return ""  # A website installed as an app, or another browser.
    return re.sub(r"^Profile(?=\d)", "Profile ", m.group(1) or "Default")


class ProfilesProtocol(Protocol):
    """Interface enabling pure offline fakes in pytest."""

    def switch(
        self, label: str, email: str, site: Site | None, url: str = "", *, stay: bool = True
    ) -> ExecutionResult: ...
    def in_front(self, emails: list[str]) -> str: ...


class RealChromeProfiles:
    def __init__(
        self,
        windows: Any,
        *,
        root: Path | None = None,
        popen: Callable[..., Any] = subprocess.Popen,
        window_id: Callable[[int], str] = get_window_app_id,
        address: Callable[[int], str] = lambda hwnd: launcher._read_browser_frame(hwnd)[0],
        front: Callable[[], WindowIdentity | None] = front_app_window,
        title: Callable[[int], str] = launcher._window_title,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        stopped: Callable[[], bool] = lambda: False,
    ) -> None:
        self._windows = windows
        self._root = root or user_data_folder()
        self._popen, self._window_id, self._address = popen, window_id, address
        self._front, self._title = front, title
        self._clock, self._sleep, self._stopped = clock, sleeper, stopped

    @staticmethod
    def _no(message: str, code: str) -> ExecutionResult:
        return ExecutionResult(ActionStatus.FAILED, _ACTION, message, error_code=code)

    def _windows_of(self, folder: str) -> list[WindowIdentity]:
        return [
            w for w in self._windows.list_windows(app_id="chrome")
            if folder_of_window(self._window_id(w.hwnd)) == folder
        ]

    def address(self, hwnd: int) -> str:
        return self._address(hwnd)

    def folder_path(self, email: str) -> Path:
        return self._root / (folder_for(email, self._root) or "none")

    def fetch(self, email: str, url: str) -> bool:
        """Let this profile load an address that saves a file. Only Google Drive and Docs."""
        folder, exe = folder_for(email, self._root), resolve_trusted_executable("chrome")
        ok, _ = validate_approved_url(
            url, allowed_hosts=frozenset({"drive.google.com", "docs.google.com"})
        )
        if not (folder and exe and ok):
            return False
        try:
            self._popen(
                [str(exe), f"--profile-directory={folder}", url], shell=False,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError:
            return False
        return True

    def in_front(self, emails: list[str]) -> str:
        """Which of these accounts the Chrome window in front belongs to, or ""."""
        win = self._front()
        folder = folder_of_window(self._window_id(win.hwnd)) if win is not None else ""
        if not folder or win is None or win.app_id != "chrome":
            return ""
        return next((e for e in emails if folder_for(e, self._root) == folder), "")

    def _site_in_front(self) -> Site | None:
        """The Google site the owner is looking at, in a tab or as an installed web app."""
        win = self._front()
        if win is None:
            return None
        if win.app_id == "chrome":
            site = site_at(self._address(win.hwnd))
        elif "._crx_" in self._window_id(win.hwnd):
            title = self._title(win.hwnd).lower()
            site = next((s for s in SITES if s.follows and s.name.lower() in title), None)
        else:
            return None
        return site if site is not None and site.follows else None

    def switch(
        self, label: str, email: str, site: Site | None, url: str = "", *, stay: bool = True
    ) -> ExecutionResult:
        """Show this profile. With a site, or with one in front (`stay`), show it there too."""
        folder = folder_for(email, self._root)
        if not folder:
            return self._no(
                f"I found no Chrome profile signed in with your {label} account.", "no_profile"
            )
        if site is None and not url and stay:
            site = self._site_in_front()
        address = url or (site.url if site else "")
        open_now = self._windows_of(folder)
        shown_name = f"{site.name} in your {label} profile" if site else f"your {label} profile"
        if not address and open_now:
            return self._raise(open_now[0], f"This is {shown_name}.")
        if site and not url:
            for win in open_now:
                if win.window_state != "minimized" and site_at(self._address(win.hwnd)) == site:
                    return self._raise(win, f"This is {shown_name}.")
        return self._open(folder, address, open_now, shown_name)

    def _raise(self, win: WindowIdentity, message: str) -> ExecutionResult:
        res = self._windows.focus_window(win)
        if res.status in _GOOD:
            return ExecutionResult(ActionStatus.VERIFIED, _ACTION, message, dispatched=True)
        return self._no(
            "Windows did not let me bring that Chrome window to the front. Click it once.",
            "wrong_foreground",
        )

    def _open(
        self, folder: str, url: str, before: list[WindowIdentity], shown_name: str
    ) -> ExecutionResult:
        exe = resolve_trusted_executable("chrome")
        if exe is None:
            return self._no("I could not find Chrome on this laptop.", "no_chrome")
        if url:
            ok, why = validate_approved_url(url, allowed_hosts=_HOSTS)
            if not ok:
                return self._no(why, "bad_address")
        old = {w.hwnd: self._address(w.hwnd) for w in before} if url else {}
        try:
            self._popen(
                [str(exe), f"--profile-directory={folder}", *([url] if url else [])],
                shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            return self._no(f"Chrome could not start: {type(exc).__name__}.", "launch_failed")
        end = self._clock() + 10.0
        found: WindowIdentity | None = None
        while found is None and self._clock() < end and not self._stopped():
            self._sleep(0.3)
            for win in self._windows_of(folder):
                if not url or (now := self._address(win.hwnd)) and now != old.get(win.hwnd):
                    found = win
                    break
        if found is None:
            return ExecutionResult(
                ActionStatus.UNVERIFIED, _ACTION,
                f"I asked Chrome for {shown_name}, but could not check it. Please look.",
                dispatched=True,
            )
        return self._raise(found, f"This is {shown_name}.")
