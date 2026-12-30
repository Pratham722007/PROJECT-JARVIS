"""Opens the file, folder or drive the owner names, through the one `AutomationController` gate.

The name is looked up among file names only. If several items fit, JARVIS asks and opens nothing.
The language model has no part in this.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from jarvis.automation.launcher import LauncherProtocol, open_folder_now
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.files.finder import CONTAINS, EXACT, KINDS, NEAR, STARTS, FileFinder, Found, name_words
from jarvis.planning.file_requests import FileRequest, choice_number, parse_file_request
from jarvis.planning.workflow import WorkflowReply

_MAX_CHOICES = 4
_HERE_S = 900.0  # How long "in it" may mean the last folder JARVIS opened.
_ANSWER_S = 60.0  # How long "the second one" may answer the question.
_SOUNDS_LIKE_D = "begptvz"
_YES_RE = re.compile(r"(?:yes|yeah|yep|sure|ok(?:ay)?|right|correct|open it|yes open it|do it)")
_NO_RE = re.compile(r"(?:no|nope|none|neither|none of (?:them|these|those)|not that(?: one)?)")
_KIND_NAMES = {
    "word": "Word file", "excel": "Excel file", "powerpoint": "presentation", "picture": "picture",
    "video": "video", "sound": "recording", "pdf": "PDF", "text": "text file",
    "document": "document",
}


class OpenFiles:
    def __init__(
        self, session: Any, *, clock: Callable[[], float], finder: FileFinder | None = None,
        launcher: LauncherProtocol | None = None,
        look: Callable[[Path | None], Path | None] = open_folder_now,
    ) -> None:
        self._session = session
        self._clock = clock
        self._launcher = launcher
        self.finder = finder or FileFinder()
        self._choice: tuple[list[Found], float] | None = None
        self._look = look
        self._last: tuple[Path, float] | None = None  # The last folder opened, and when.

    def _here(self) -> Path | None:
        """The open folder: what "it", "here" and "this folder" mean."""
        last = self._last[0] if self._last and self._clock() - self._last[1] < _HERE_S else None
        return self._look(last)

    def forget(self) -> None:
        self._choice = None

    # --- Requests --------------------------------------------------------------------------

    def handle(
        self, cores: list[str], source: str, simulate: bool, *, sure: bool = True
    ) -> WorkflowReply | None:
        """`sure`: only requests that clearly mean a file. Otherwise also names that no app has."""
        want = next((r for c in cores if (r := parse_file_request(c)) is not None), None)
        if want is None or (sure and not want.sure) or self._is_approved_name(want):
            return None
        if want.drive is not None:
            return self._open_drive(want.drive, source, simulate)
        if want.known and want.inside is None:
            path = self.finder.known().get(want.known)
            if path is not None:
                return self._open(path, True, path.name, source, simulate)
        place, problem = self._look_in(want.inside)
        if problem:
            return WorkflowReply(problem)
        hits = self._in_open_folder(want, place or self._here(), close=place is not None)
        if not hits:
            if want.inside is not None and want.inside.here and self._is_app(want.name):
                return None  # "open WhatsApp here"
            hits = self._search(want, place)
        if not hits:
            if not want.sure or self._is_app(want.name):
                return None  # The usual answer about apps fits better.
            what = "folder" if want.folder else _KIND_NAMES.get(want.kind, "file")
            where = f" in {place.name or f'the {place.drive[:1]} drive'}" if place else ""
            called = f"{want.name}{want.ending}{where}"
            return WorkflowReply(f"I could not find a {what} called {called}.")
        unclear = hits[0].fit == NEAR or (
            not want.sure and hits[0].fit < EXACT and len(name_words(want.name)) == 1
        )
        if len(hits) == 1 and not unclear:
            return self._open(hits[0].path, hits[0].is_folder, "", source, simulate)
        return self._ask(hits)

    def _is_approved_name(self, want: FileRequest) -> bool:
        """A folder the owner approved with /grant is opened by that name, as before."""
        if not want.folder or want.inside is not None or not want.name:
            return False
        grants = self._session.get_file_service().sandbox.list_grants()
        said = re.sub(r"^(?:my|the)\s+|\s+folder$", "", want.name.lower())
        return any(g.alias.lower() == said for g in grants)

    def _is_app(self, name: str) -> bool:
        return bool(self._session.get_everyday().apps.find(name).app_id)

    def _in_open_folder(
        self, want: FileRequest, place: Path | None, *, close: bool
    ) -> list[Found]:
        """What lies directly in the folder comes before the same name anywhere else."""
        if place is None:
            return []
        endings, only = self._sort_of(want)
        hits = self.finder.children(want.name, place, folders=only, endings=endings)
        return hits if hits and hits[0].fit >= (CONTAINS if close else STARTS) else []

    def _search(self, want: FileRequest, place: Path | None) -> list[Found]:
        if not self.finder.ready:
            self._session.say("Let me look for it.")
        endings, only = self._sort_of(want)
        return self.finder.find(want.name, folders=only, endings=endings, inside=place)

    @staticmethod
    def _sort_of(want: FileRequest) -> tuple[tuple[str, ...], bool | None]:
        """(file endings, True = only folders, False = only files)"""
        endings = (want.ending,) if want.ending else KINDS.get(want.kind, ())
        if want.ending in {".jpg", ".jpeg"}:
            endings = (".jpg", ".jpeg")
        elif want.ending in {".doc", ".xls", ".ppt"}:
            endings = (want.ending, f"{want.ending}x")
        only = True if want.folder else False if endings or want.sure and want.kind else None
        return endings, only

    def _look_in(self, place: FileRequest | None) -> tuple[Path | None, str]:
        if place is None:
            return None, ""
        if place.here:
            here = self._here()
            return here, "" if here else "Which folder do you mean? Please say its name."
        if place.drive is not None:
            path, _, problem = self._drive(place.drive)
            return path, problem
        if place.known and (known := self.finder.known().get(place.known)):
            return known, ""
        hits = self._search(replace(place, inside=None), None)
        return (hits[0].path, "") if hits else (
            None, f"I could not find a folder called {place.name}."
        )

    # --- Drives ----------------------------------------------------------------------------

    def _drive(self, letter: str) -> tuple[Path | None, str, str]:
        """(drive, remark, problem). "B" is a usual mishearing of "D"."""
        have = {d.drive[:1].lower(): d for d in self.finder.drives()}
        if letter in have:
            return have[letter], "", ""
        if letter and letter in _SOUNDS_LIKE_D and "d" in have:
            return have["d"], f"There is no {letter.upper()} drive, so I took D. ", ""
        names = " and ".join(k.upper() for k in sorted(have))
        said = f"There is no {letter.upper()} drive. " if letter else ""
        return None, "", f"{said}Which drive do you mean? You have {names}."

    def _open_drive(self, letter: str, source: str, simulate: bool) -> WorkflowReply:
        path, remark, problem = self._drive(letter)
        if path is None:
            return WorkflowReply(problem)
        done = self._open(path, True, f"{path.drive[:1]} drive", source, simulate)
        return WorkflowReply(remark + done.text, remark + done.speech_text) if remark else done

    # --- Several matches -------------------------------------------------------------------

    def _ask(self, hits: list[Found]) -> WorkflowReply:
        some = hits[:_MAX_CHOICES]
        self._choice = (some, self._clock() + _ANSWER_S)
        if len(hits) == 1:
            return WorkflowReply(f"Do you mean {_short(some[0].path.name)} in {some[0].place}?")
        rows = [f"{i}, {_short(h.path.name)} in {h.place}" for i, h in enumerate(some, 1)]
        count = f"I found {len(hits)}" + (f". The first {len(some)} are" if len(hits) > len(some)
                                         else "")
        shown = "\n".join(f"  {row.replace(',', '.', 1)}" for row in rows)
        return WorkflowReply(
            f"{count}:\n{shown}\nWhich number?", f"{count}: {'. '.join(rows)}. Which number?"
        )

    def answer(self, said: str, source: str) -> WorkflowReply | None:
        """The reply to "Which number?". Anything else is a new request and drops the question."""
        if self._choice is None:
            return None
        options, until = self._choice
        self._choice = None
        if self._clock() > until:
            return None
        if _NO_RE.fullmatch(said):
            return WorkflowReply("Okay. Please say more of the name.")
        number = choice_number(said, len(options))
        if number == -1:
            hit = max(options, key=lambda h: h.path.stat().st_mtime if h.path.exists() else 0.0)
        elif number:
            hit = options[number - 1]
        elif _YES_RE.fullmatch(said) and len(options) == 1:
            hit = options[0]
        else:
            words = set(name_words(said)) - {
                "the", "one", "in", "from", "open", "file", "folder", "please", "my", "called", "1",
            }
            fits = [h for h in options if words
                    and words <= set(name_words(f"{h.path.name} {h.place}"))]
            if len(fits) != 1:
                return None
            hit = fits[0]
        return self._open(hit.path, hit.is_folder, "", source, False)

    # --- Opening ---------------------------------------------------------------------------

    def _open(
        self, path: Path, is_folder: bool, label: str, source: str, simulate: bool
    ) -> WorkflowReply:
        label = label or _short(path.name)
        action = "open_folder" if is_folder else "open_file"
        launcher = self._launcher or self._session.get_workflow().launcher

        def _run() -> ExecutionResult:
            if self._session.quiet:
                return ExecutionResult(ActionStatus.DENIED, action, "The laptop is locked.")
            if not is_folder:
                return launcher.open_file(path, label)
            res = launcher.open_folder(path, label)
            if res.dispatched:
                self._last = (path, self._clock())
            if res.status is ActionStatus.VERIFIED:
                return replace(res, message=f"Opened {label} in File Explorer.")
            return res

        res = self._session.get_automation().propose_task(
            action, preview=f"open {label}", execute=_run, source=source, force_simulate=simulate,
        )
        return WorkflowReply(res.message, res.speech_text)


def _short(name: str) -> str:
    return name if len(name) <= 60 else f"{name[:57]}..."
