"""Finds subjects and assignments in Google Classroom, opens them and downloads their files.

Guarantees:
- It only follows Classroom's own links and unfolds entries. It never presses "Turn in", "Mark as
  done", "Add or create" or a comment button, and writes nothing.
- Files are downloaded only when the owner asks, only from Google Drive links that stand on the
  assignment, and are never opened afterwards. Programs and scripts are refused.
- Names of subjects, assignments and files are compared in memory only (never logged).
"""

from __future__ import annotations

import difflib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from jarvis.automation import writer as keys
from jarvis.automation.chrome_profiles import RealChromeProfiles, site_called
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.files.finder import runs_when_opened

_BUTTON, _LINK, _TEXT = 50000, 50005, 50020
_GOOD = {ActionStatus.VERIFIED, ActionStatus.ALREADY_SATISFIED}
_HOST = r"https://classroom\.google\.com/(?:u/\d+/)?"
_HOME_RE = re.compile(_HOST + r"h/?$")
_CLASS_RE = re.compile(_HOST + r"c/(?P<id>\w+)/?$")
_WORK_RE = re.compile(_HOST + r"w/(?P<id>\w+)/t/all")
_PEOPLE_RE = re.compile(_HOST + r"r/(?P<id>\w+)")
_DETAILS_RE = re.compile(_HOST + r"c/(?P<id>\w+)/\w+/(?P<work>\w+)/details")
_TODO_RE = {
    "assigned": re.compile(_HOST + r"a/not-turned-in"),
    "missing": re.compile(_HOST + r"a/missing"),
    "done": re.compile(_HOST + r"a/turned-in"),
}
_NAME_RE = re.compile(r'open your work for ["“](.+)["”]', re.IGNORECASE)
_ENTRY_RE = re.compile(r"(?P<kind>.{3,24}?) options for (?P<name>.+)", re.IGNORECASE | re.DOTALL)
_FILE_RE = re.compile(r"Attachment: (?P<kind>[^:]+): (?P<name>.+)", re.IGNORECASE | re.DOTALL)
_MORE_RE = re.compile(r"(?:load|view|show) more", re.IGNORECASE)
_DRIVE_RE = re.compile(r"https://drive\.google\.com/file/(?:u/\d+/)?d/([\w-]{10,100})(?:/|\?|$)")
_DOC_RE = re.compile(
    r"https://docs\.google\.com/(document|spreadsheets|presentation)/(?:u/\d+/)?d/([\w-]{10,100})"
    r"(?:/|\?|$)"
)
_EXPORT = {"document": "export?format=docx", "spreadsheets": "export?format=xlsx",
           "presentation": "export/pptx"}
_MAX_FILES = 10

# --- Choosing by spoken name ---------------------------------------------------------------

_FILLER = frozenset(
    "a an and of the my in for to class classroom classrooms subject course sir maam section page "
    "please google".split()
)
_TIMES = frozenset(
    "sem semester year odd even div division btech b tech ipg department dept i ii iii iv st nd rd "
    "th 1st 2nd 3rd 4th h c d".split()
)
_WORK_WORDS = frozenset(
    "assignment assignments homework work practical experiment lab material quiz question task "
    "sheet number no".split()
)
_NUMBERS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split())}
_SAME = {"laboratory": "lab", "labs": "lab", "assignments": "assignment", "maths": "math",
         "mathematics": "math", "experiments": "experiment"}


def words_of(name: str) -> list[str]:
    """'EC205_Signals and Systems' -> ['ec', '205', 'signals', 'systems']."""
    out = []
    for w in re.findall(r"[^\W\d_]+|\d+", name.lower()):
        w = _NUMBERS.get(_SAME.get(w, w), _SAME.get(w, w))
        if w not in _FILLER:
            out.append(str(int(w)) if w.isdigit() else w)
    # Letters spoken one by one: "h c i" is "hci".
    joined: list[str] = []
    single = False
    for w in out:
        if len(w) == 1 and w.isalpha() and single:
            joined[-1] += w
        else:
            joined.append(w)
        single = len(w) == 1 and w.isalpha()
    return joined


def _covers(said: list[str], name: list[str]) -> bool:
    """Every spoken word stands in the name, also as initials: 'ML' and 'Machine Learning'."""
    if not said:
        return True
    first = said[0]
    for i, w in enumerate(name):
        near = len(first) > 3 and len(w) > 3 and not first.isdigit() and (
            difflib.SequenceMatcher(None, first, w).ratio() >= 0.8
        )
        if (w == first or near) and _covers(said[1:], name[:i] + name[i + 1:]):
            return True
    if first.isalpha() and 2 <= len(first) <= 5:
        n = len(first)
        for i in range(len(name) - n + 1):
            if "".join(w[0] for w in name[i:i + n]) == first and (
                _covers(said[1:], name[:i] + name[i + n:])
            ):
                return True
    for n in range(2, min(5, len(said)) + 1):
        short = "".join(w[0] for w in said[:n])
        if short in name and _covers(said[n:], [w for w in name if w != short]):
            return True
    return False


def choose(names: list[str], spoken: str) -> list[int]:
    """The names that fit best. One: found. Several: ask. None: not there."""
    said = words_of(spoken)
    if not said:
        return []
    fits: list[tuple[int, int]] = []
    for i, name in enumerate(names):
        words = words_of(name)
        if _covers(said, words) or keys.squeeze(spoken) == keys.squeeze(name):
            core = [w for w in words if w not in _TIMES and not w.isdigit()]
            # "Machine learning" is the lecture, not the laboratory, unless "lab" was said.
            other = int("lab" in core and "lab" not in said)
            exact = int(sorted(core) != sorted(w for w in said if not w.isdigit()))
            fits.append((other * 2 + exact, i))
    best = min((f for f, _ in fits), default=0)
    return [i for f, i in fits if f == best]


def choose_work(entries: list[tuple[str, str]], spoken: str) -> list[int]:
    """The same for the entries of one subject: (kind, name), the newest first."""
    if re.fullmatch(r"(?:the\s+)?(?:latest|newest|last|recent|new)(?:\s+(?:one|\w+))?",
                    spoken.strip(), re.IGNORECASE):
        work = [i for i, (kind, _) in enumerate(entries) if "assign" in kind.lower()]
        return (work or list(range(len(entries))))[:1]
    names = [n for _, n in entries]
    if found := choose(names, spoken):
        return found
    # "Assignment 5" may be called "Lab 5" there. The number must be the same.
    left = [w for w in words_of(spoken) if w not in _WORK_WORDS]
    return choose(names, " ".join(left)) if left else []


def download_address(link: str) -> str:
    """The address that saves this Drive file, or "" when it is something else."""
    if m := _DRIVE_RE.match(link):
        return f"https://drive.google.com/uc?export=download&id={m[1]}"
    if m := _DOC_RE.match(link):
        return f"https://docs.google.com/{m[1]}/d/{m[2]}/{_EXPORT[m[1]]}"
    return ""


def downloads_folder(profile: Path) -> Path:
    """Where this Chrome profile saves files."""
    try:
        prefs = json.loads((profile / "Preferences").read_text(encoding="utf-8"))
        if folder := prefs.get("download", {}).get("default_directory"):
            return Path(folder)
    except (OSError, ValueError, AttributeError):
        pass
    return Path.home() / "Downloads"


@dataclass(frozen=True)
class _Link:
    name: str
    url: str
    left: int
    element: Any


class ClassroomProtocol(Protocol):
    """Interface enabling pure offline fakes in pytest."""

    def open_class(self, label: str, email: str, words: str, part: str) -> ExecutionResult: ...
    def open_work(self, label: str, email: str, work: str, words: str) -> ExecutionResult: ...
    def download(self, label: str, email: str, work: str, words: str) -> ExecutionResult: ...
    def open_file(self, label: str, email: str) -> ExecutionResult: ...
    def to_do(self, label: str, email: str, which: str) -> ExecutionResult: ...
    def in_front(self) -> bool: ...
    def knows(self, words: str) -> str: ...


class _Stop(Exception):
    """Ends one request with something to say."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


class RealClassroom:
    def __init__(
        self,
        windows: Any,
        *,
        profiles: Any = None,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        stopped: Callable[[], bool] = lambda: False,
    ) -> None:
        self._windows = windows
        self._profiles = profiles or RealChromeProfiles(
            windows, clock=clock, sleeper=sleeper, stopped=stopped
        )
        self._reader = keys.RealTextWriter(windows, clock=clock, sleeper=sleeper, stopped=stopped)
        self._clock, self._sleep, self._stopped = clock, sleeper, stopped
        self._subjects: dict[str, str] = {}  # The last list seen: name by ID.

    # --- Reading the page ------------------------------------------------------------------

    def _links(self, hwnd: int) -> list[_Link]:
        from pywinauto.uia_defines import get_elem_interface

        out = []
        for element in self._reader._controls(hwnd, _LINK):
            try:
                url = str(get_elem_interface(element, "Value").CurrentValue or "")
                name = str(element.CurrentName or "").strip()
                out.append(_Link(name, url, element.CurrentBoundingRectangle.left, element))
            except Exception:
                continue
        return out

    def _buttons(self, hwnd: int) -> list[tuple[str, Any]]:
        out = []
        for element in self._reader._controls(hwnd, _BUTTON):
            try:
                out.append((str(element.CurrentName or "").strip(), element))
            except Exception:
                continue
        return out

    def _at(self, hwnd: int) -> str:
        return "https://" + re.sub(r"^https?://", "", self._profiles.address(hwnd))

    def _front(self) -> int:
        hwnd = self._windows.get_foreground()
        return hwnd if hwnd and "classroom.google.com/" in self._at(hwnd) else 0

    def in_front(self) -> bool:
        return bool(self._front())

    def knows(self, words: str) -> str:
        """"class" or "work" when Classroom is in front and shows something called this."""
        hwnd = self._front()
        if not hwnd:
            return ""
        names = {m["id"]: x.name for x in self._links(hwnd) if (m := _CLASS_RE.match(x.url))}
        if choose(list({**names, **self._subjects}.values()), words):
            return "class"
        return "work" if choose_work([(k, n) for k, n, _ in self._entries(hwnd)], words) else ""

    # --- Moving ----------------------------------------------------------------------------

    def _start(self, label: str, email: str) -> int:
        """Bring Classroom to the front in this profile, on whatever page it shows."""
        res = self._profiles.switch(label, email, site_called("classroom"))
        if res.status is ActionStatus.FAILED:
            raise _Stop(res.message, res.error_code or "no_profile")
        hwnd = self._reader._until(self._front, 10.0, 0.4)
        if not hwnd:
            raise _Stop("Classroom did not open. Please check that you are signed in.", "no_page")
        return int(hwnd)

    def _follow(self, hwnd: int, target: re.Pattern[str], wait: float = 8.0) -> bool:
        """Press the page's own link to this place and wait until it is there."""
        link = self._reader._until(
            lambda: next((x for x in self._links(hwnd) if target.match(x.url)), None), wait, 0.4
        )
        if not link or self._windows.get_foreground() != hwnd or not keys.press_control(
            link.element
        ):
            return False
        return bool(self._reader._until(lambda: target.match(self._at(hwnd)), 8.0, 0.3))

    def _home(self, hwnd: int) -> dict[str, str]:
        """Show the page with all subjects. Gives their names by ID."""
        at_home = re.compile(_HOST + r"h(?:/st)?/?(?:[?#]|$)")

        def _subjects() -> dict[str, str]:
            links = self._links(hwnd)
            clean = {
                m["id"]: n[1] for x in links
                if (n := _NAME_RE.fullmatch(x.name))
                and (m := re.match(_HOST + r"c/(?P<id>\w+)/", x.url))
            }
            return {
                m["id"]: clean.get(m["id"], x.name) for x in links
                if x.name and (m := _CLASS_RE.match(x.url))
            }

        if not at_home.match(self._at(hwnd)):
            link = self._reader._until(
                lambda: next((x for x in self._links(hwnd) if _HOME_RE.match(x.url)), None), 8.0
            )
            if not link or not keys.press_control(link.element):
                raise _Stop("I could not go to your list of subjects.", "no_home")
            self._reader._until(lambda: at_home.match(self._at(hwnd)), 8.0, 0.3)
        seen: dict[str, str] = {}
        for _ in range(14):  # The subjects appear one after the other.
            now = _subjects() if at_home.match(self._at(hwnd)) else {}
            if now and now == seen:
                self._subjects = now
                return now
            seen = now
            self._sleep(0.6)
        if not seen:
            raise _Stop("I could not see your subjects in Classroom.", "no_subjects")
        return seen

    def _subject(self, hwnd: int, words: str) -> tuple[str, str]:
        """Go to the subject with this spoken name: (ID, its name)."""
        subjects = self._home(hwnd)
        ids, names = list(subjects), list(subjects.values())
        found = choose(names, words)
        if len(found) > 1:
            some = "; ".join(_short(names[i]) for i in found[:4])
            raise _Stop(f"Several subjects fit: {some}. Which one?", "several")
        if not found:
            some = "; ".join(_short(n) for n in names[:5])
            raise _Stop(f"I found no subject called {words}. Your first ones are {some}.",
                        "no_subject")
        pick = ids[found[0]]
        if not self._follow(hwnd, re.compile(_HOST + rf"c/{pick}/?$")):
            raise _Stop(f"I could not open {_short(names[found[0]])}.", "refused")
        return pick, _short(names[found[0]])

    def _current(self, hwnd: int) -> str:
        """The ID of the subject whose page is open, or ""."""
        at = self._at(hwnd)
        m = re.match(_HOST + r"[cwr]/(?P<id>\w+)", at)
        return m["id"] if m else ""

    def _classwork(self, hwnd: int, subject: str) -> None:
        there = re.compile(_HOST + rf"w/{subject}/")
        if there.match(self._at(hwnd)):
            return
        if not any(there.match(x.url) for x in self._links(hwnd)) and not self._follow(
            hwnd, re.compile(_HOST + rf"c/{subject}/?$")
        ):  # An assignment page has no tabs, so the way goes through the subject.
            self._home(hwnd)
            self._follow(hwnd, re.compile(_HOST + rf"c/{subject}/?$"))
        if not self._follow(hwnd, there):
            raise _Stop("I could not open the classwork page of that subject.", "no_classwork")

    def _entries(self, hwnd: int) -> list[tuple[str, str, Any]]:
        """(kind, name, its button) for every entry of the classwork page, from the top."""
        buttons = self._buttons(hwnd)
        by_name = {n: e for n, e in reversed(buttons)}
        out = []
        for text, _ in buttons:
            m = _ENTRY_RE.fullmatch(text)
            if m and m["kind"].lower() != "class" and m["name"] in by_name:
                out.append((m["kind"], m["name"], by_name[m["name"]]))
        return out

    def _find_entry(self, hwnd: int, work: str) -> tuple[str, Any]:
        entries = self._reader._until(lambda: self._entries(hwnd), 8.0, 0.4) or []
        for _ in range(6):
            found = choose_work([(k, n) for k, n, _ in entries], work)
            if len(found) == 1:
                return entries[found[0]][1], entries[found[0]][2]
            if found:
                some = "; ".join(entries[i][1] for i in found[:4])
                raise _Stop(f"Several fit: {some}. Which one?", "several")
            more = next((e for n, e in self._buttons(hwnd) if _MORE_RE.match(n)), None)
            if more is None or not keys.press_control(more):
                break
            self._sleep(1.5)
            entries = self._entries(hwnd)
        some = "; ".join(n for _, n, _ in entries[:5]) or "nothing yet"
        raise _Stop(f"I found no {work} there. I see {some}.", "no_work")

    def _go_to_work(self, hwnd: int, work: str, words: str) -> str:
        """Open the page of one assignment. Gives its name."""
        subject = self._subject(hwnd, words)[0] if words else self._current(hwnd)
        if not subject:
            raise _Stop("In which subject? Say it like, open lab 5 of machine learning.",
                        "which_subject")
        self._classwork(hwnd, subject)
        name, button = self._find_entry(hwnd, work)
        target = re.compile(_HOST + rf"c/{subject}/\w+/\w+/details")
        old = {x.url for x in self._links(hwnd) if target.match(x.url)}
        if not keys.press_control(button):
            raise _Stop(f"I could not open {name}.", "refused")
        link = self._reader._until(lambda: next(
            (x for x in self._links(hwnd) if target.match(x.url) and x.url not in old), None
        ), 5.0, 0.3)
        if not link and len(old) == 1:  # It was unfolded before.
            link = next((x for x in self._links(hwnd) if x.url in old), None)
        if not link or not keys.press_control(link.element):
            raise _Stop(f"I unfolded {name}, but could not open its page.", "refused")
        want = _DETAILS_RE.match(link.url)
        if not want or not self._reader._until(lambda: want["work"] in self._at(hwnd), 8.0, 0.3):
            raise _Stop(f"I asked for {name}, but its page did not open.", "refused")
        return name

    def _files(self, hwnd: int) -> list[_Link]:
        """The teacher's files on an assignment page, not the owner's own work beside them."""
        edge = 10**6
        for label in self._reader._controls(hwnd, _TEXT):
            try:
                if str(label.CurrentName or "").strip() == "Your work":
                    edge = min(edge, label.CurrentBoundingRectangle.left - 5)
            except Exception:
                continue
        found: dict[str, _Link] = {}
        for x in self._links(hwnd):
            if _FILE_RE.fullmatch(x.name) and x.left < edge:
                found.setdefault(x.url, x)
        return list(found.values())

    # --- Requests --------------------------------------------------------------------------

    def _run(self, action: str, steps: Callable[[], str]) -> ExecutionResult:
        try:
            return ExecutionResult(ActionStatus.VERIFIED, action, steps(), dispatched=True)
        except _Stop as stop:
            ask = stop.code in {"several", "which_subject", "no_subject", "no_work"}
            return ExecutionResult(
                ActionStatus.DENIED if ask else ActionStatus.FAILED, action, str(stop),
                error_code=stop.code,
            )

    def open_class(self, label: str, email: str, words: str, part: str = "") -> ExecutionResult:
        """part: "" for the subject's main page, else "classwork" or "people"."""
        def _steps() -> str:
            hwnd = self._start(label, email)
            subject, name = self._subject(hwnd, words) if words else (self._current(hwnd), "")
            if not subject:
                raise _Stop("Which subject?", "which_subject")
            if part == "classwork":
                self._classwork(hwnd, subject)
            elif part == "people" and not self._follow(
                hwnd, re.compile(_HOST + rf"r/{subject}")
            ):
                raise _Stop("I could not open the people page.", "refused")
            return f"This is {name or 'your subject'}{f', {part}' if part else ''}."

        return self._run("open_classroom", _steps)

    def open_work(self, label: str, email: str, work: str, words: str = "") -> ExecutionResult:
        def _steps() -> str:
            hwnd = self._start(label, email)
            return f"This is {self._go_to_work(hwnd, work, words)}."

        return self._run("open_classroom", _steps)

    def open_file(self, label: str, email: str) -> ExecutionResult:
        """Show the first file of the assignment on screen."""
        def _steps() -> str:
            hwnd = self._start(label, email)
            if not _DETAILS_RE.match(self._at(hwnd)):
                raise _Stop("Open an assignment first.", "no_work")
            files = self._reader._until(lambda: self._files(hwnd), 5.0, 0.4)
            if not files:
                raise _Stop("This assignment has no attached file.", "no_file")
            if not keys.press_control(files[0].element):
                raise _Stop("I could not open the file.", "refused")
            return f"Opened {_file_name(files[0])}."

        return self._run("open_classroom", _steps)

    def to_do(self, label: str, email: str, which: str) -> ExecutionResult:
        """which: assigned, missing or done."""
        def _steps() -> str:
            hwnd = self._start(label, email)
            if not re.match(_HOST + r"a/", self._at(hwnd)):
                if not any(_TODO_RE["assigned"].match(x.url) for x in self._links(hwnd)):
                    self._home(hwnd)
                if not self._follow(hwnd, _TODO_RE["assigned"]):
                    raise _Stop("I could not open your to-do page.", "refused")
            if not _TODO_RE[which].match(self._at(hwnd)) and not self._follow(
                hwnd, _TODO_RE[which]
            ):
                raise _Stop("I could not open that list.", "refused")
            return {"assigned": "These are your assigned tasks.",
                    "missing": "These are your missing assignments.",
                    "done": "These are your finished assignments."}[which]

        return self._run("open_classroom", _steps)

    # --- Downloads -------------------------------------------------------------------------

    def download(self, label: str, email: str, work: str = "", words: str = "") -> ExecutionResult:
        """Save the files of one assignment, or of the one on screen when none is named."""
        action = "download_file"
        got: list[str] = []
        missed: list[str] = []

        def _steps() -> str:
            hwnd = self._start(label, email)
            if work:
                self._go_to_work(hwnd, work, words)
            elif not _DETAILS_RE.match(self._at(hwnd)):
                raise _Stop("Which assignment? Say it like, download lab 5 of machine learning.",
                            "no_work")
            files = self._reader._until(lambda: self._files(hwnd), 5.0, 0.4) or []
            if not files:
                raise _Stop("This assignment has no attached file.", "no_file")
            folder = downloads_folder(self._profiles.folder_path(email))
            for file in files[:_MAX_FILES]:
                name, url = _file_name(file), download_address(file.url)
                if not url or runs_when_opened(Path(name)):
                    missed.append(name)  # A web page, a folder, a video or a program.
                elif saved := self._save(email, url, folder):
                    got.append(saved)
                else:
                    missed.append(name)
            if not got:
                raise _Stop(
                    f"I could not download {missed[0]}. Chrome may be asking where to save it.",
                    "not_saved",
                )
            left = f" I could not download {', '.join(missed)}." if missed else ""
            what = got[0] if len(got) == 1 else f"{len(got)} files: {', '.join(got)}"
            return f"Downloaded {what} to your Downloads folder.{left}"

        res = self._run(action, _steps)
        if got and missed:
            return ExecutionResult(ActionStatus.PARTIAL, action, res.message, dispatched=True)
        return res

    def _save(self, email: str, url: str, folder: Path) -> str:
        """Let Chrome save it and wait until the file is complete. Gives its name, or ""."""
        def _look() -> dict[str, int]:
            try:
                return {f.name: f.stat().st_size for f in folder.iterdir() if f.is_file()}
            except OSError:
                return {}

        before = _look()
        if not self._profiles.fetch(email, url):
            return ""
        last: tuple[str, int] | None = None
        end = self._clock() + 60.0
        while self._clock() < end and not self._stopped():
            self._sleep(0.5)
            now = _look()
            busy = [n for n in now if n not in before and n.endswith((".crdownload", ".tmp"))]
            fresh = [(n, size) for n, size in now.items()
                     if n not in before and not n.endswith((".crdownload", ".tmp"))]
            if fresh and not busy and fresh[0] == last and last[1] > 0:
                return last[0]
            last = fresh[0] if fresh else None
            if not busy and not fresh and self._clock() > end - 40.0:
                return ""  # Nothing began within 20 seconds.
        return ""


def _short(name: str) -> str:
    """A subject's name without signs that sound odd when read aloud."""
    return " ".join(re.sub(r"[|_]+", " ", name).split())


def _file_name(link: _Link) -> str:
    m = _FILE_RE.fullmatch(link.name)
    return " ".join((m["name"] if m else link.name).split())
