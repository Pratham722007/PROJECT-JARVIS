"""Presses named buttons in Spotify and in the AI apps, and checks what happened.

Guarantees:
- Only the buttons named here are pressed, by their exact name, never by position on the screen.
- Nothing is sent to an AI app: a new chat or project is only opened or created, with the name
  the owner said.
- Names of playlists and chats are read in memory only (never logged).
"""

from __future__ import annotations

import difflib
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from jarvis.automation import writer as keys
from jarvis.automation.catalog import app_name, app_spec
from jarvis.automation.results import ActionStatus, ExecutionResult

_BUTTON, _LINK, _CHECK, _EDIT, _GROUP, _WINDOW = 50000, 50005, 50002, 50004, 50026, 50032
_TEXT, _LIST_ITEM = 50020, 50007
_ROW_RE = re.compile(r"^(?P<name>.+?)\s+(?:Pinned\s+)?Playlist\s+•\s", re.IGNORECASE)
_MINE = ("myplaylists", "myplaylist")
# What each app calls its "new chat" button. The first name that is there is pressed.
_NEW_CHAT: dict[str, tuple[str, ...]] = {
    "chatgpt": ("New chat outside a project", "New chat"),
    "claude": ("New", "New chat"),
    "gemini": ("New chat", "Gemini - new chat"),
    "antigravity": ("New Conversation",),
}
_NEW_PROJECT: dict[str, tuple[str, ...]] = {
    "chatgpt": ("Add new project", "New project"),
    "claude": ("Create project", "New project"),
    "gemini": ("New notebook",),
}
# Pressed once when the button above is hidden.
_SHOW_MENU: dict[str, tuple[str, ...]] = {
    "chatgpt": ("Show sidebar", "Open sidebar"), "claude": ("Show sidebar", "Open sidebar"),
    "gemini": ("Open sidebar", "Main menu", "Expand menu"),
    "antigravity": ("Toggle Agent (Ctrl+Alt+B)", "Toggle Agent"),
}
# Buttons that stand under an answer. A new chat has none.
_UNDER_ANSWER_RE = re.compile(
    r"copy(?: message| response)?|good response|bad response|regenerate|redo|retry", re.IGNORECASE
)
_NAME_BOX_RE = re.compile(r"\bname\b|\btitle\b", re.IGNORECASE)
_CREATE_RE = re.compile(r"create(?: (?:project|notebook))?", re.IGNORECASE)


def choose_playlist(names: list[str], words: str) -> int | None:
    """The playlist meant by the spoken words. None when none, or more than one, fits."""
    known = [keys.squeeze(n) for n in names]
    want = keys.squeeze(words)
    if not want:
        return next((known.index(m) for m in _MINE if m in known), None)
    if want in known:
        return known.index(want)
    inside = [i for i, k in enumerate(known) if len(want) > 2 and want in k]
    if len(inside) == 1:
        return inside[0]
    scored = sorted(
        ((difflib.SequenceMatcher(None, want, k).ratio(), i) for i, k in enumerate(known) if k),
        reverse=True,
    )
    if not scored or scored[0][0] < 0.72:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.05:
        return None
    return scored[0][1]


def bar_button(controls: list[tuple[str, int, Any]], pattern: str) -> Any | None:
    """The lowest button with this name, which is the one in the player bar.

    `controls`: (name, top edge, element). Song lists above hold buttons with the same names.
    """
    rx = re.compile(pattern, re.IGNORECASE)
    hits = [c for c in controls if rx.fullmatch(c[0].strip())]
    return max(hits, key=lambda c: c[1])[2] if hits else None


class RemoteProtocol(Protocol):
    """Interface enabling pure offline fakes in pytest."""

    def playlist(self, words: str, play: bool) -> ExecutionResult: ...
    def shuffle(self, on: bool) -> ExecutionResult: ...
    def repeat(self, mode: str) -> ExecutionResult: ...
    def like(self) -> ExecutionResult: ...
    def new_chat(self, place: str, app_id: str) -> ExecutionResult: ...
    def new_project(self, place: str, app_id: str, name: str) -> ExecutionResult: ...


class RealAppRemote:
    def __init__(
        self,
        windows: Any,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        popen: Callable[..., Any] = subprocess.Popen,
        stopped: Callable[[], bool] = lambda: False,
    ) -> None:
        self._writer = keys.RealTextWriter(windows, clock=clock, sleeper=sleeper, stopped=stopped)
        self._windows = windows
        self._sleep, self._popen = sleeper, popen

    # --- Shared steps ----------------------------------------------------------------------

    @staticmethod
    def _res(status: ActionStatus, action: str, message: str, code: str = "") -> ExecutionResult:
        tried = status in {ActionStatus.VERIFIED, ActionStatus.UNVERIFIED, ActionStatus.PARTIAL}
        return ExecutionResult(status, action, message, dispatched=tried, error_code=code)

    def _named(self, hwnd: int, *kinds: int) -> list[tuple[str, int, Any]]:
        """(name, top edge, element) of the controls of these kinds."""
        out = []
        try:
            for kind in kinds:
                for element in self._writer._controls(hwnd, kind):
                    try:
                        name = str(element.CurrentName or "").strip()
                        if name:
                            out.append((name, element.CurrentBoundingRectangle.top, element))
                    except Exception:
                        continue
        except Exception:
            return []
        return out

    def _exact(self, hwnd: int, names: tuple[str, ...]) -> Any | None:
        found = {n.lower(): e for n, _, e in reversed(self._named(hwnd, _BUTTON, _LINK, _CHECK))}
        return next((found[n.lower()] for n in names if n.lower() in found), None)

    # --- Spotify ---------------------------------------------------------------------------

    def now_playing(self, hwnd: int) -> str:
        """'Kesariya by Pritam', also while it is paused, or ""."""
        return next((n[13:] for n, _, _ in self._named(hwnd, _GROUP)
                     if n.startswith("Now playing: ")), "")

    def player_button(self, hwnd: int, name: str) -> Any | None:
        return bar_button(self._named(hwnd, _BUTTON), re.escape(name))

    def _spotify(self, action: str) -> tuple[Any | None, ExecutionResult | None]:
        wins = self._windows.list_windows(app_id="spotify")
        if wins:
            return wins[0], None
        return None, self._res(ActionStatus.DENIED, action, "Spotify is not open.")

    def _rows(self, hwnd: int) -> list[tuple[str, Any]]:
        """(playlist name, its row) from the library at the left."""
        out: list[tuple[str, Any]] = []
        for name, _, element in self._named(hwnd, _BUTTON):
            if (m := _ROW_RE.match(name)) and m["name"] not in {n for n, _ in out}:
                out.append((m["name"], element))
        return out

    def playlist(self, words: str, play: bool) -> ExecutionResult:
        """Open or play one of the owner's playlists. No words: "my playlist"."""
        action = "media_control"
        win, info = self._writer._bring_up("spotify", action)
        if win is None:
            return info
        rows = self._writer._until(lambda: self._rows(win.hwnd), 20.0 if info else 6.0, 0.5)
        if not rows and (wide := self._exact(win.hwnd, ("Open Your Library",))):
            keys.press_control(wide)  # The library was folded away.
            rows = self._writer._until(lambda: self._rows(win.hwnd), 4.0, 0.4)
        if not rows:
            return self._res(ActionStatus.FAILED, action, "I could not find your Spotify library.",
                             "no_library")
        names = [n for n, _ in rows]
        pick = choose_playlist(names, words)
        if pick is None:
            some = ", ".join(names[:6])
            if not words:
                return self._res(ActionStatus.DENIED, action, f"Which playlist: {some}?")
            return self._res(ActionStatus.DENIED, action,
                             f"I found no playlist called {words}. You have {some}.", "not_found")
        name, row = rows[pick]
        if play:
            return self._play_list(win.hwnd, name)
        if not keys.press_control(row):
            return self._res(ActionStatus.FAILED, action, f"Spotify did not open {name}.",
                             "refused")
        edge = row.CurrentBoundingRectangle.right

        def _shown() -> bool:
            wanted = {f"play {name}".lower(), f"pause {name}".lower()}
            return any(
                n.lower() in wanted and e.CurrentBoundingRectangle.left >= edge
                for n, _, e in self._named(win.hwnd, _BUTTON)
            )

        if self._writer._until(_shown, 6.0, 0.4):
            return self._res(ActionStatus.VERIFIED, action, f"This is your playlist {name}.")
        return self._res(ActionStatus.UNVERIFIED, action,
                         f"I pressed {name}, but could not check the page.")

    def _play_list(self, hwnd: int, name: str) -> ExecutionResult:
        action = "media_control"
        playing = bool(self._writer._playing(hwnd))
        if playing and self._exact(hwnd, (f"Pause {name}",)):
            return self._res(ActionStatus.ALREADY_SATISFIED, action, f"{name} is already playing.")
        before = self._writer._playing(hwnd)
        button = self._exact(hwnd, (f"Play {name}",))
        if button is None or not keys.press_control(button):
            return self._res(ActionStatus.FAILED, action, f"I could not find play for {name}.",
                             "no_button")
        if self._writer._until(
            lambda: self._writer._playing(hwnd)
            and (self._writer._playing(hwnd) != before or self._exact(hwnd, (f"Pause {name}",))),
            10.0, 0.4,
        ):
            return self._res(ActionStatus.VERIFIED, action, f"Playing your playlist {name}.")
        return self._res(ActionStatus.UNVERIFIED, action,
                         f"I pressed play for {name}, but could not check that it started.")

    def _turn(self, pattern: str, wanted: Callable[[str], bool], done: str) -> ExecutionResult:
        """Press a button that steps through its states until it shows the wanted one."""
        action = "media_control"
        win, why = self._spotify(action)
        if win is None or why:
            return why or self._res(ActionStatus.FAILED, action, "Spotify is not open.")

        def _look() -> Any | None:
            return bar_button(self._named(win.hwnd, _BUTTON, _CHECK), pattern)

        for tries in range(4):
            button = self._writer._until(_look, 3.0, 0.3)
            if button is None:
                return self._res(ActionStatus.FAILED, action, "I could not find that button in "
                                 "Spotify. It may not be possible for this song.", "no_button")
            now = keys.squeeze(str(button.CurrentName))
            if wanted(now):
                status = ActionStatus.VERIFIED if tries else ActionStatus.ALREADY_SATISFIED
                return self._res(status, action, done)
            if tries == 3 or not keys.press_control(button):
                break
            self._writer._until(
                lambda was=now: (b := _look()) is not None
                and keys.squeeze(str(b.CurrentName)) != was, 2.0, 0.2,
            )
        return self._res(ActionStatus.UNVERIFIED, action, "Spotify did not change it.")

    def shuffle(self, on: bool) -> ExecutionResult:
        off = "enableshuffle"  # The button offers what is not on yet.
        return self._turn(
            r"(?:enable|disable) (?:smart )?shuffle.*",
            lambda now: (not now.startswith(off)) if on else now.startswith(off),
            f"Shuffle is {'on' if on else 'off'}.",
        )

    def repeat(self, mode: str) -> ExecutionResult:
        """mode: "on" (the list), "one" (this song) or "off"."""
        shows = {"off": "enablerepeat", "on": "enablerepeatone", "one": "disablerepeat"}[mode]
        said = {"off": "Repeat is off.", "on": "Repeat is on.", "one": "This song will repeat."}
        return self._turn(r"(?:enable|disable) repeat(?: one)?", lambda now: now == shows,
                          said[mode])

    def like(self) -> ExecutionResult:
        action = "media_control"
        win, why = self._spotify(action)
        if win is None or why:
            return why or self._res(ActionStatus.FAILED, action, "Spotify is not open.")

        def _bar() -> list[tuple[str, int, Any]]:
            controls = self._named(win.hwnd, _BUTTON)
            low = max((t for n, t, _ in controls if n.lower() in {"next", "previous"}), default=0)
            return [c for c in controls if low and c[1] >= low - 40]

        def _add() -> Any | None:
            return bar_button(_bar(), r"add to liked songs")

        if not _bar():
            return self._res(ActionStatus.FAILED, action, "I could not find the player in Spotify.",
                             "no_button")
        button = _add()
        if button is None:
            return self._res(ActionStatus.ALREADY_SATISFIED, action,
                             "This song is already in your liked songs.")
        if keys.press_control(button) and self._writer._until(lambda: _add() is None, 3.0, 0.3):
            return self._res(ActionStatus.VERIFIED, action, "Added it to your liked songs.")
        return self._res(ActionStatus.UNVERIFIED, action,
                         "I pressed the button, but could not check that the song was added.")

    # --- AI apps ---------------------------------------------------------------------------

    def _find_button(self, hwnd: int, place: str, names: tuple[str, ...], slow: bool) -> Any | None:
        button = self._writer._until(lambda: self._exact(hwnd, names), 15.0 if slow else 5.0, 0.5)
        if button is None and (menu := self._exact(hwnd, _SHOW_MENU[place])) is not None:
            keys.press_control(menu)
            button = self._writer._until(lambda: self._exact(hwnd, names), 4.0, 0.4)
        return button

    def _has_answers(self, hwnd: int) -> bool:
        return any(_UNDER_ANSWER_RE.fullmatch(n) for n, _, _ in self._named(hwnd, _BUTTON))

    def new_chat(self, place: str, app_id: str) -> ExecutionResult:
        action = "new_chat"
        win, info = self._writer._bring_up(app_id, action)
        if win is None:
            return info
        name = app_name(app_id)
        button = self._find_button(win.hwnd, place, _NEW_CHAT[place], bool(info))
        if button is None or not keys.press_control(button):
            return self._res(ActionStatus.FAILED, action,
                             f"I could not find the new chat button in {name}.", "no_button")
        self._sleep(0.8)
        if self._writer._until(
            lambda: not self._has_answers(win.hwnd)
            and (box := self._writer._prompt_box(win.hwnd)) is not None
            and keys._is_empty(box, keys.element_text(box)), 8.0, 0.5,
        ):
            return self._res(ActionStatus.VERIFIED, action, f"A new chat is open in {name}.")
        return self._res(ActionStatus.UNVERIFIED, action,
                         f"I pressed new chat in {name}, but could not check it. Please look.")

    def new_project(self, place: str, app_id: str, name: str) -> ExecutionResult:
        if place == "antigravity":
            return self._new_window(app_id)
        action = "new_project"
        name = keys.clean_text(name, keep_lines=False).strip()
        win, info = self._writer._bring_up(app_id, action)
        if win is None:
            return info
        app, what = app_name(app_id), "notebook" if place == "gemini" else "project"
        button = self._find_button(win.hwnd, place, _NEW_PROJECT[place], bool(info))
        if button is None or not keys.press_control(button):
            return self._res(ActionStatus.FAILED, action,
                             f"I could not find the new {what} button in {app}.", "no_button")
        box = self._writer._until(lambda: self._name_box(win.hwnd), 6.0, 0.4)
        if not box:
            return self._res(
                ActionStatus.UNVERIFIED, action,
                f"I asked {app} for a new {what}, but found no box for its name. Please name it "
                "there.",
            )
        try:
            box.SetFocus()
        except Exception:
            return self._res(ActionStatus.FAILED, action, "I could not select the name box.",
                             "no_text_box")
        if not self._writer._until(lambda: self._writer._focused_on(box, win.hwnd), 2.0):
            return self._res(ActionStatus.FAILED, action, "I could not select the name box.",
                             "no_text_box")
        typed, why = self._writer._type(win.hwnd, name)
        if not typed or not self._writer._until(
            lambda: keys.squeeze(keys.element_text(box)) == keys.squeeze(name), 3.0
        ):
            return self._res(
                ActionStatus.FAILED, action,
                f"I did not create it, because {why or 'the name box shows something else'}.",
                "typing_stopped",
            )
        create = self._writer._until(lambda: self._create_button(win.hwnd), 3.0, 0.3)
        if not create or not keys.press_control(create):
            return self._res(ActionStatus.PARTIAL, action,
                             f"The name is in, but I could not press create in {app}. Please do.")
        if self._writer._until(
            lambda: self._name_box(win.hwnd) is None and any(
                keys.squeeze(n) == keys.squeeze(name)
                for n, _, _ in self._named(win.hwnd, _BUTTON, _LINK, _LIST_ITEM, _TEXT)
            ), 10.0, 0.5,
        ):
            return self._res(ActionStatus.VERIFIED, action,
                             f"Created the {what} {name} in {app}.")
        return self._res(ActionStatus.UNVERIFIED, action,
                         f"I created {name} in {app}, but could not check it. Please look.")

    def _dialog(self, hwnd: int) -> Any | None:
        """The form that is open inside the app's window."""
        return next(
            (e for n, _, e in self._named(hwnd, _WINDOW)
             if re.fullmatch(r"(?:create|new) (?:project|notebook)", n, re.IGNORECASE)), None,
        )

    def _inside(self, hwnd: int, kind: int) -> list[Any]:
        """Controls of this kind in the open form only, never from the page behind it."""
        form = self._dialog(hwnd)
        if form is None:
            return []
        r = form.CurrentBoundingRectangle
        out = []
        for _, _, element in self._named(hwnd, kind):
            b = element.CurrentBoundingRectangle
            if r.left <= b.left and b.right <= r.right and r.top <= b.top and b.bottom <= r.bottom:
                out.append(element)
        return out

    def _name_box(self, hwnd: int) -> Any | None:
        return next((e for e in self._inside(hwnd, _EDIT)
                     if _NAME_BOX_RE.search(str(e.CurrentName or ""))), None)

    def _create_button(self, hwnd: int) -> Any | None:
        return next(
            (e for e in self._inside(hwnd, _BUTTON)
             if _CREATE_RE.fullmatch(str(e.CurrentName or "")) and e.CurrentIsEnabled), None,
        )

    def _new_window(self, app_id: str) -> ExecutionResult:
        """In the Antigravity IDE a project is a folder, chosen by the owner in a new window."""
        action, spec = "new_project", app_spec(app_id)
        exe = Path(spec.program) if spec is not None and spec.program else None
        if exe is None or not exe.is_file():
            return self._res(ActionStatus.FAILED, action, "I could not find the Antigravity IDE.",
                             "not_found")
        before = {w.hwnd for w in self._windows.list_windows(app_id=app_id)}
        try:
            self._popen([str(exe), "--new-window"], shell=False, stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            return self._res(ActionStatus.FAILED, action,
                             f"It could not start: {type(exc).__name__}.", "launch_failed")
        fresh = self._writer._until(
            lambda: [w for w in self._windows.list_windows(app_id=app_id) if w.hwnd not in before],
            15.0, 0.5,
        )
        if not fresh:
            return self._res(ActionStatus.UNVERIFIED, action,
                             "I asked the Antigravity IDE for a new window. Please look.")
        self._windows.focus_window(fresh[0])
        return self._res(ActionStatus.VERIFIED, action,
                         "A new Antigravity window is open. Choose the folder for your project.")
