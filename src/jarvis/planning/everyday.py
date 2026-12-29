"""Runs understood everyday requests through the one `AutomationController` gate.

Every action here is proposed with `propose` or `propose_task`. Whether it then runs at once or
waits for a typed /confirm is the controller's decision, never this module's.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from typing import Any

from jarvis.automation.apps import AppMatch, InstalledApps, squash
from jarvis.automation.catalog import APPROVED_APP_SPECS, app_name
from jarvis.automation.launcher import LauncherProtocol, RealLauncher, default_browser_id
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.writer import RealTextWriter, TextWriterProtocol
from jarvis.browser.registry import APPROVED_DESTINATIONS, build_search_url
from jarvis.core.exceptions import JarvisError
from jarvis.planning.spoken import (
    PLACE_RE,
    PROMPT_APPS,
    WINDOW_KINDS,
    WRITE_PLACES,
    SpokenAction,
    is_harmless_request,
    parse_spoken,
    place_id,
)
from jarvis.planning.workflow import WorkflowReply

_GOOD = {ActionStatus.VERIFIED, ActionStatus.ALREADY_SATISFIED, ActionStatus.SIMULATED}
_PLACE_APP_NAMES = {
    "word": "Word", "chatgpt": "ChatGPT", "claude": "Claude", "antigravity": "Antigravity",
    "gemini": "Gemini",
}
_GUESS_KINDS = {
    "open": "open_application", "switch": "focus_application", "minimize": "minimize_window",
    "maximize": "maximize_window", "search": "search", "play": "play", "write": "write",
}
_MAX_GUESS_WORDS = 30
_REMEMBER_S = 300.0  # How long "send it" may mean the last text written, wherever it is.


class EverydayActions:
    """Understands one sentence and proposes what it asks for, in order."""

    def __init__(
        self,
        *,
        controller: Any,
        apps: InstalledApps | None = None,
        launcher: LauncherProtocol | None = None,
        writer: TextWriterProtocol | None = None,
        compose: Callable[[str], str] | None = None,
        interpret: Callable[[str, list[str]], str] | None = None,
        say: Callable[[str], None] = lambda _t: None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ctrl = self.controller = controller
        self.apps = apps or InstalledApps()
        self._launcher = launcher or RealLauncher()
        self._writer = writer or RealTextWriter(controller.windows, stopped=lambda: self._stopped)
        self._compose = compose
        self._interpret = interpret
        self._say = say
        self._clock = clock
        self._stopped = False
        # (place, text, time) of the last unsent text in an AI app. In memory only.
        self._unsent: tuple[str, str, float] | None = None

    def cancel(self) -> None:
        """Stop typing and drop the remaining steps of the request that is running."""
        self._stopped = True
        self._unsent = None

    # --- Understanding ---------------------------------------------------------------------

    def understand(self, text: str) -> list[SpokenAction]:
        return parse_spoken(
            text, self.apps.find, front=self._front_app, front_place=self._front_place
        )

    def _front_app(self) -> AppMatch:
        look = getattr(self._ctrl.windows, "front_window", None)
        win = look() if look is not None else None
        return AppMatch(win.app_id, app_name(win.app_id)) if win is not None else AppMatch()

    def _front_place(self) -> str:
        app = self._front_app()
        place = app.app_id if app.app_id in APPROVED_APP_SPECS else place_id(app.display_name)
        return place if place in WRITE_PLACES and place != "youtube" else ""

    def guess(self, text: str) -> list[SpokenAction]:
        """Ask the local model about a sentence that names an app but fits no known pattern.

        The model may only pick one of the fixed actions. Its app must be one the owner named,
        and its words must be the owner's own words, so it cannot add anything.
        """
        if self._interpret is None or not self._ctrl.armed or not is_harmless_request(text):
            return []
        named = self._named_apps(text)
        if not named or len(text.split()) > _MAX_GUESS_WORDS:
            return []
        try:
            raw = self._interpret(text, sorted(named))
        except (JarvisError, OSError):
            return []
        return check_guess(raw, text, named)

    def _named_apps(self, text: str) -> dict[str, tuple[str, str]]:
        """Apps the sentence mentions: shown name -> (app ID, writing or search place)."""
        found: dict[str, tuple[str, str]] = {}
        for m in PLACE_RE.finditer(text):
            place = place_id(m.group(0))
            if place in APPROVED_DESTINATIONS:
                found[APPROVED_DESTINATIONS[place].display_name] = ("", place)
            elif place:
                app_id = self._app_for(place)
                if app_id:
                    found[app_name(app_id)] = (app_id, place)
        low = f" {re.sub(r'[^a-z0-9]+', ' ', text.lower())} "
        for name in self.apps.names():
            words = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
            if len(words) >= 5 and f" {words} " in low and name not in found:
                match = self.apps.find(name)
                if match.app_id:
                    found[name] = (match.app_id, "")
        return dict(list(found.items())[:6])

    def _app_for(self, place: str) -> str:
        if place in APPROVED_APP_SPECS:
            return place
        return self.apps.find(_PLACE_APP_NAMES.get(place, place)).app_id or ""

    # --- Doing -----------------------------------------------------------------------------

    def run(
        self, actions: list[SpokenAction], *, source: str = "typed", force_simulate: bool = False
    ) -> WorkflowReply:
        self._stopped = False
        shown: list[str] = []
        spoken: list[str] = []
        for i, action in enumerate(actions):
            if self._stopped:
                shown.append("Stopped. The remaining steps were not done.")
                spoken.append("Stopped.")
                break
            res = self._one(action, source, force_simulate)
            message, speech = res.message, res.speech_text
            if i + 1 < len(actions) and actions[i + 1].kind == "send" and res.status in _GOOD:
                message, speech = (t.replace(" Not sent yet.", "") for t in (message, speech))
            shown.append(message)
            spoken.append(speech)
            left = len(actions) - i - 1
            if res.status not in _GOOD and left:
                note = (
                    "Confirm this first, then ask for the rest."
                    if res.status == ActionStatus.AWAITING_CONFIRMATION
                    else "I did not do the rest."
                )
                shown.append(note)
                spoken.append(note)
                break
        return WorkflowReply("\n".join(shown), " ".join(spoken))

    def write_words(self, action: SpokenAction, *, source: str) -> ExecutionResult:
        """One part of a dictation, through the same gate and writer as "write ... in Word"."""
        self._stopped = False
        return self._write(action, source, False)

    def _one(self, action: SpokenAction, source: str, simulate: bool) -> ExecutionResult:
        kind = action.kind
        if kind == "ask":
            return ExecutionResult(ActionStatus.DENIED, kind, action.name)
        if kind in WINDOW_KINDS:
            args = {"which": action.text} if kind == "close_application" else None
            return self._ctrl.propose(
                kind, target_app=action.app_id, args=args, source=source, force_simulate=simulate
            )
        if kind == "search" and action.place != "spotify":
            return self._search_web(action, source, simulate)
        if kind in {"search", "play", "pause", "resume"}:
            return self._spotify(action, source, simulate)
        if kind == "send":
            return self._send(action, source, simulate)
        return self._write(action, source, simulate)

    def _send(self, action: SpokenAction, source: str, simulate: bool) -> ExecutionResult:
        """Press Enter in one AI app. Never opens an app and never guesses between two."""
        def _no(message: str) -> ExecutionResult:
            return ExecutionResult(ActionStatus.DENIED, "send_prompt", message)

        front = self._front_place()
        front = front if front in PROMPT_APPS else ""
        last = self._unsent
        if last and self._clock() - last[2] > _REMEMBER_S:
            last = self._unsent = None
        place = action.place
        if not place:
            if front and last and front != last[0]:
                names = " or ".join(_PLACE_APP_NAMES[p] for p in (front, last[0]))
                return _no(f"Which one do you mean, {names}? Nothing was sent.")
            place = front or (last[0] if last else "")
        if not place:
            return _no("I do not know which app you mean. Please say its name. Nothing was sent.")
        app_id = self._app_for(place)
        if not app_id:
            return _no(f"I could not find {_PLACE_APP_NAMES[place]} on this laptop.")
        # In an app that is not in front, only the text JARVIS wrote there may be sent.
        having = last[1] if last and last[0] == place and front != place else ""
        name = app_name(app_id)

        def _run() -> ExecutionResult:
            res = self._writer.send_prompt(app_id, action.text, having)
            if res.dispatched:
                self._unsent = None  # Also when unchecked, so it is never sent twice by mistake.
            return res

        return self._ctrl.propose_task(
            "send_prompt", preview=f"Send the text in {name}'s prompt box",
            side_effects=(f"Presses Enter once. {name} sends the text to its online service.",),
            execute=_run, source=source, force_simulate=simulate,
        )

    def _search_web(self, action: SpokenAction, source: str, simulate: bool) -> ExecutionResult:
        url, err = build_search_url(action.place, action.text)
        if url is None:
            return ExecutionResult(ActionStatus.DENIED, "navigate_search", err)
        browser = action.browser or default_browser_id() or "chrome"
        site = APPROVED_DESTINATIONS[action.place].display_name.replace(" Search", "")

        def _run() -> ExecutionResult:
            res = self._launcher.open_url(browser, url)
            if res.status != ActionStatus.VERIFIED:
                return res
            wins = self._ctrl.windows.list_windows(app_id=browser)
            if wins:  # Windows may leave a browser that was already open behind other windows.
                self._ctrl.windows.focus_window(wins[0])
            return ExecutionResult(
                ActionStatus.VERIFIED, "navigate_search",
                f"Searched {site} for {action.text}.", dispatched=True,
            )

        return self._ctrl.propose_task(
            "navigate_search", preview=f"Search {site} for '{action.text}' in {app_name(browser)}",
            side_effects=("Sends these words to the internet from your normal browser.",),
            execute=_run, source=source, force_simulate=simulate,
        )

    def _spotify(self, action: SpokenAction, source: str, simulate: bool) -> ExecutionResult:
        words = action.text
        preview, run = {
            "search": (f"Search Spotify for '{words}'",
                       lambda: self._writer.search_spotify("spotify", words)),
            "play": (f"Play '{words}' on Spotify",
                     lambda: self._writer.play_song("spotify", words)),
            "pause": ("Pause Spotify", lambda: self._writer.set_playing("spotify", False)),
            "resume": ("Play Spotify again", lambda: self._writer.set_playing("spotify", True)),
        }[action.kind]
        return self._ctrl.propose_task(
            "navigate_search" if action.kind == "search" else "play_music",
            preview=preview, side_effects=("Uses your Spotify app.",),
            execute=run, source=source, force_simulate=simulate,
        )

    def _write(self, action: SpokenAction, source: str, simulate: bool) -> ExecutionResult:
        place, text = action.place, action.text
        app_id = self._app_for(place)
        if place not in WRITE_PLACES or not app_id:
            label = _PLACE_APP_NAMES.get(place, place or "that app")
            return ExecutionResult(
                ActionStatus.UNSUPPORTED, "write_text", f"I could not find {label} on this laptop."
            )
        name = app_name(app_id)
        if action.kind == "compose" and self._ctrl.armed and not simulate:
            if self._compose is None:
                return ExecutionResult(
                    ActionStatus.UNSUPPORTED, "write_text", "The AI part of me is not available."
                )
            self._say("One moment, I am writing it.")
            try:
                text = self._compose(text)
            except (JarvisError, OSError) as exc:
                return ExecutionResult(ActionStatus.FAILED, "write_text", str(exc))
            if self._stopped:
                return ExecutionResult(ActionStatus.CANCELLED, "write_text", "Stopped.")
            if not text.strip():
                return ExecutionResult(
                    ActionStatus.FAILED, "write_text", "The AI gave no text. Please ask again."
                )
        what = f"Write {action.text}" if action.kind == "compose" else f"Write '{text[:80]}'"
        end = "Does not press Enter or send." if place in PROMPT_APPS else "Does not save."

        def _run() -> ExecutionResult:
            res = self._writer.write(place, app_id, text)
            if place in PROMPT_APPS and res.status == ActionStatus.VERIFIED:
                self._unsent = (place, text, self._clock())
            return res

        return self._ctrl.propose_task(
            "write_text", preview=f"{what} in {name}",
            side_effects=(f"Types into {name}. {end}",),
            execute=_run, source=source, force_simulate=simulate,
        )


def check_guess(
    raw: str, text: str, named: dict[str, tuple[str, str]]
) -> list[SpokenAction]:
    """Turn the model's answer into an action, or [] unless every part of it checks out."""
    m = re.search(r"\{.*?\}", raw, re.DOTALL)
    if m is None:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        return []
    kind = _GUESS_KINDS.get(data.get("action", "").strip().lower(), "")
    app = next((n for n in named if squash(n) == squash(data.get("app", ""))), "")
    words = data.get("text", "").strip()
    if not kind or not app:
        return []
    app_id, place = named[app]
    if kind in WINDOW_KINDS:
        return [SpokenAction(kind, app_id, app)] if app_id else []
    if not words or squash(words) not in squash(text):
        return []  # Only the owner's own words may be searched, played or written.
    if kind == "play":
        return [SpokenAction("play", place="spotify", text=words)] if place == "spotify" else []
    if kind == "write":
        return [SpokenAction("write", place=place, text=words)] if place in WRITE_PLACES and (
            place not in {"spotify", "youtube"}
        ) else []
    if place in {"chrome", "edge"}:
        return [SpokenAction("search", place="google", text=words, browser=place)]
    if place in APPROVED_DESTINATIONS or place == "spotify":
        return [SpokenAction("search", place=place, text=words)]
    return []
