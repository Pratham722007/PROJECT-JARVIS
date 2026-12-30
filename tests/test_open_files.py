"""Opening files, folders and drives by name (offline, in a temporary folder)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from jarvis.automation import launcher as launcher_module
from jarvis.automation.apps import window_belongs_to
from jarvis.automation.catalog import AppSpec
from jarvis.automation.launcher import RealLauncher
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.files.finder import CONTAINS, EXACT, NEAR, STARTS, FileFinder, fit_of, name_words
from jarvis.planning.file_requests import choice_number
from jarvis.planning.open_files import OpenFiles
from test_requests import Bench

FILES = (
    "Downloads/Budget 2026.xlsx", "Downloads/Pratham_Resume.pdf", "Downloads/setup.exe",
    "Documents/Physics/Lecture3.pptx", "Documents/Physics/Lecture 4.pptx",
    "Documents/Biology Notes.docx", "Documents/Biology Notes.pdf", "Desktop/Report.docx",
    "Documents/Report.docx", "Pictures/Beach.jpg", "Documents/Amazon invoice.pdf",
    "Documents/clean.bat", "AppData/secret plan.txt", ".ssh/hidden plan.txt",
    "Documents/.env", "Documents/node_modules/plan.txt",
)


class _Launcher:
    def __init__(self) -> None:
        self.opened: list[tuple[str, Path]] = []

    def _done(self, what: str, path: Path, label: str) -> ExecutionResult:
        self.opened.append((what, path))
        return ExecutionResult(ActionStatus.VERIFIED, what, f"Opened {label}.", dispatched=True)

    def open_file(self, path: Path, label: str) -> ExecutionResult:
        return self._done("file", path, label)

    def open_folder(self, path: Path, label: str) -> ExecutionResult:
        return self._done("folder", path, label)


class Desk:
    def __init__(self, tmp: Path, *, armed: bool = True, auto: bool = True) -> None:
        self.root = tmp / "disk"
        for i, name in enumerate(FILES):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")
            os.utime(path, (1_000_000 + i, 1_000_000 + i))
        self.bench = Bench(tmp, armed=armed, auto=auto)
        self.launcher = _Launcher()
        self.finder = FileFinder(
            drives=lambda: [self.root], clock=self.bench.clock,
            known=lambda: {n.lower(): self.root / n for n in ("Downloads", "Documents", "Desktop")},
        )
        self.bench.requests.files = OpenFiles(
            self.bench.session, clock=self.bench.clock, finder=self.finder,
            launcher=self.launcher,  # type: ignore[arg-type]
        )

    def ask(self, text: str, **kw: Any) -> str:
        return self.bench.ask(text, **kw)

    @property
    def opened(self) -> list[str]:
        return [p.relative_to(self.root).as_posix() for _, p in self.launcher.opened]


@pytest.fixture
def desk(tmp_path: Path) -> Any:
    made = Desk(tmp_path)
    yield made
    made.finder.clear()


@pytest.mark.parametrize(("text", "path"), [
    ("Hey Jarvis, can you please open the file budget 2026", "Downloads/Budget 2026.xlsx"),
    ("open budget from downloads", "Downloads/Budget 2026.xlsx"),
    ("open my resume", "Downloads/Pratham_Resume.pdf"),
    ("open my resume pdf please", "Downloads/Pratham_Resume.pdf"),
    ("in file explorer open the photo beach", "Pictures/Beach.jpg"),
    ("open lecture three in the physics folder", "Documents/Physics/Lecture3.pptx"),
    ("open the presentation lecture 4", "Documents/Physics/Lecture 4.pptx"),
    ("open biology notes dot pdf", "Documents/Biology Notes.pdf"),
    ("open biology notes in word", "Documents/Biology Notes.docx"),
    ("open the word file biology notes", "Documents/Biology Notes.docx"),
    ("go to desktop folder and open the report", "Desktop/Report.docx"),
    ("open the physics folder", "Documents/Physics"),
    ("open downloads", "Downloads"),
    ("open documents in file explorer", "Documents"),
    ("budget 2026 file kholo", "Downloads/Budget 2026.xlsx"),
])
def test_files_and_folders_open_by_name(desk: Desk, text: str, path: str) -> None:
    assert "Opened" in desk.ask(text)
    assert desk.opened == [path]


@pytest.mark.parametrize("text", [
    "don't open the file budget 2026", "how do I open the file budget 2026",
    "is the file budget 2026 good", "he told me to open my resume", "open the file budget 2026?",
    "delete the file budget 2026", "open the file secret plan", "open the file hidden plan",
    "open a new file", "open this file", "open the file ..", "open the file plan",
])
def test_nothing_opens_without_a_clear_request_or_for_private_folders(
    desk: Desk, text: str
) -> None:
    desk.ask(text)
    assert desk.opened == []


def test_apps_and_websites_keep_their_meaning(desk: Desk) -> None:
    (desk.root / "Documents/WhatsApp.txt").write_text("x")
    desk.ask("open whatsapp")
    desk.ask("open youtube")
    desk.ask("open amazon in chrome")
    assert desk.opened == [] and len(desk.bench.rig.windows.log) == 2


@pytest.mark.parametrize(("answer", "path"), [
    ("the second one", "Desktop/Report.docx"), ("number 1", "Documents/Report.docx"),
    ("the one in desktop", "Desktop/Report.docx"), ("the newest", "Documents/Report.docx"),
])
def test_several_matches_are_asked_about(desk: Desk, answer: str, path: str) -> None:
    said = desk.ask("open the file report")
    assert "I found 2" in said and "Which number?" in said and desk.opened == []
    assert "Opened" in desk.ask(answer, source="voice")
    assert desk.opened == [path]
    desk.ask("number 1")
    assert len(desk.opened) == 1  # The question was answered; it does not open twice.


def test_an_open_question_ends_with_no_a_new_request_stop_or_time(desk: Desk) -> None:
    for other in ("no", "set volume to 30", "cancel"):
        desk.ask("open the file report")
        desk.ask(other)
        desk.ask("number 1")
    desk.ask("open the file report")
    desk.bench.clock.now += 61
    desk.ask("number 1")
    assert desk.opened == []


def test_an_uncertain_name_is_confirmed_first(desk: Desk) -> None:
    assert "Do you mean Amazon invoice.pdf in Documents?" in desk.ask("open amazon")
    assert desk.opened == []
    desk.ask("yes")
    assert "Do you mean Biology Notes" in desk.ask("open the file bilogy notes dot pdf")
    desk.ask("no")
    assert desk.opened == ["Documents/Amazon invoice.pdf"]


def test_unknown_names_are_told_apart(desk: Desk) -> None:
    assert "could not find a file called zebra" in desk.ask("open the file zebra")
    assert "could not find a folder called zebra" in desk.ask("open the zebra folder")
    assert "app or a file called zebra" in desk.ask("open zebra")
    (desk.root / "Documents/Zebra.pdf").write_text("x")
    desk.bench.clock.now += 11
    assert "Opened" in desk.ask("open the file zebra")  # Made a moment ago.


def test_drives(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desk.finder, "_read_drives", lambda: [Path("C:\\"), Path("D:\\")])
    assert "Opened D drive" in desk.ask("Open D drive.")
    said = desk.ask('Open "B" drive in file explorer.')  # From the owner's log.
    assert "no B drive" in said and "Opened D drive" in said
    assert "Which drive" in desk.ask("open the drive")
    assert "You have C and D" in desk.ask("open x drive")
    assert [p for _, p in desk.launcher.opened] == [Path("D:\\"), Path("D:\\")]


@pytest.fixture
def physics(desk: Desk) -> Desk:
    """The Physics folder is open; the same names exist in other places too."""
    for name in ("Physics/DS/a.txt", "Physics/DS_RESEARCH/a.txt", "Old/DS/a.txt", "Old/DS.txt"):
        path = desk.root / "Documents" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    desk.ask("open the physics folder")
    desk.launcher.opened.clear()
    return desk


@pytest.mark.parametrize("text", [
    "open DS in it", "Open DS in it.", "now open DS", "open DS", "open the DS folder in it",
    "open DS there", "open DS here", "in it open DS", "open DS inside this folder",
    "open DS from that folder", "open D S in it", "open DS in the same folder",
    "can you open the folder DS in this drive please",
])
def test_in_it_means_the_folder_that_is_open(physics: Desk, text: str) -> None:
    assert "Opened DS" in physics.ask(text)
    assert physics.opened == ["Documents/Physics/DS"]


def test_each_opened_folder_becomes_the_next_it(physics: Desk) -> None:
    physics.ask("open DS in it")
    physics.ask("open a in it")
    physics.ask("open the file a dot txt in it")
    assert physics.opened[0] == "Documents/Physics/DS"
    assert physics.opened[-1] == "Documents/Physics/DS/a.txt"
    said = physics.ask("open zebra in it")
    assert "could not find a file called zebra in DS" in said
    before = len(physics.opened)
    physics.ask("open whatsapp here")
    assert len(physics.opened) == before  # An app is not looked for among the files.


def test_both_steps_in_one_sentence(desk: Desk) -> None:
    desk.ask("open the documents folder and open physics in it")
    assert desk.opened == ["Documents/Physics"]


def test_it_is_forgotten_and_asked_about(physics: Desk) -> None:
    physics.bench.clock.now += 901
    assert "Which folder do you mean" in physics.ask("open DS in it")
    assert "Which number" in physics.ask("open DS")  # Several, and none is nearer now.
    assert physics.opened == []


@pytest.mark.parametrize(("shown", "front", "title", "last", "want"), [
    ([], 0, "", "c:\\x", "c:\\x"),
    ([("d:\\", 5)], 5, "New Volume (D:) - File Explorer", "c:\\x", "d:\\"),
    ([("d:\\", 5), ("d:\\ds", 6)], 6, "DS - File Explorer", "d:\\", "d:\\ds"),
    ([("d:\\", 5), ("d:\\ds", 5)], 5, "DS and 1 more tab - File Explorer", "d:\\", "d:\\ds"),
    ([("d:\\", 5), ("d:\\ds", 6)], 9, "Terminal", "d:\\", "d:\\"),
    ([("d:\\ds", 5)], 9, "Terminal", "d:\\", "d:\\ds"),  # The owner went on in that window.
    ([("d:\\a", 5), ("d:\\b", 6)], 9, "Terminal", None, None),
])
def test_the_folder_on_the_screen_counts(
    monkeypatch: pytest.MonkeyPatch, shown: Any, front: int, title: str, last: str | None,
    want: str | None,
) -> None:
    import win32gui

    monkeypatch.setattr(launcher_module, "_explorer_windows", lambda: shown)
    monkeypatch.setattr(win32gui, "GetForegroundWindow", lambda: front)
    monkeypatch.setattr(win32gui, "GetWindowText", lambda _h: title)
    got = launcher_module.open_folder_now(Path(last) if last else None)
    assert (str(got).lower() if got else None) == want


def test_control_off_only_previews_and_the_owners_setting_is_respected(tmp_path: Path) -> None:
    off = Desk(tmp_path / "a", armed=False)
    assert "[SIMULATION]" in off.ask("open the file budget 2026") and off.opened == []
    asks = Desk(tmp_path / "b", auto=False)
    assert "/confirm" in asks.ask("open the file budget 2026") and asks.opened == []
    on = Desk(tmp_path / "c")
    assert "[SIMULATION]" in on.ask("open the file budget 2026", force_simulate=True)
    assert on.opened == []
    for d in (off, asks, on):
        d.finder.clear()


def test_a_locked_laptop_opens_nothing(desk: Desk) -> None:
    desk.bench.session.quiet = True
    desk.ask("open the file budget 2026")
    assert desk.opened == []


@pytest.mark.parametrize(("spoken", "name", "fit"), [
    ("biology notes", "Biology_Notes", EXACT), ("unit two", "Unit2", EXACT),
    ("lecture", "Lecture 3", STARTS), ("resume", "Pratham_Resume", CONTAINS),
    ("my biology notes", "Class biology notes", CONTAINS), ("bilogy notes", "BiologyNotes", NEAR),
    ("resume", "Presume", NEAR), ("cat", "category", 0), ("", "x", 0), ("notes", "", 0),
])
def test_how_well_a_name_fits(spoken: str, name: str, fit: int) -> None:
    assert fit_of(name_words(spoken), name) == fit


def test_the_names_are_forgotten_after_a_while(desk: Desk) -> None:
    desk.finder.find("budget")
    assert desk.finder.ready and desk.finder._names
    desk.finder.clear()
    assert not desk.finder.ready and desk.finder._names == []


def test_choices_are_read_from_speech() -> None:
    assert [choice_number(s, 3) for s in (
        "two", "Number 3.", "the first one", "last one", "newest", "7", "open spotify",
    )] == [2, 3, 1, 3, -1, 0, 0]


# --- The launcher ------------------------------------------------------------------------


def _launcher(monkeypatch: pytest.MonkeyPatch, shown: list[dict[int, str]]) -> tuple[Any, ...]:
    ran: list[Any] = []
    opened: list[str] = []
    raised: list[int] = []
    now = [0.0]
    monkeypatch.setattr(
        launcher_module, "_windows_showing", lambda _p: shown.pop(0) if len(shown) > 1 else shown[0]
    )
    monkeypatch.setattr(launcher_module, "_explorer_windows", lambda: [])
    monkeypatch.setattr(
        launcher_module, "resolve_trusted_executable", lambda _a: Path("notepad.exe")
    )
    made = RealLauncher(
        popen=lambda argv, **_k: ran.append(argv), opener=opened.append, raiser=raised.append,
        clock=lambda: now[0], sleeper=lambda s: now.__setitem__(0, now[0] + s),
    )
    return made, ran, opened, raised


def test_a_file_opens_once_and_is_checked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "Report.pdf"
    path.write_text("x")
    made, ran, opened, raised = _launcher(monkeypatch, [{}, {}, {7: "Report.pdf - Edge"}])
    assert made.open_file(path, "Report.pdf").status is ActionStatus.VERIFIED
    assert (ran, opened, raised) == ([], [str(path)], [7])
    made, _, opened, raised = _launcher(monkeypatch, [{}])
    assert made.open_file(path, "Report.pdf").status is ActionStatus.UNVERIFIED
    assert opened == [str(path)] and raised == []
    made, _, opened, raised = _launcher(monkeypatch, [{7: "Report.pdf - Edge"}])  # Already open.
    assert made.open_file(path, "Report.pdf").status is ActionStatus.VERIFIED and raised == [7]
    path.unlink()
    assert made.open_file(path, "Report.pdf").status is ActionStatus.FAILED
    assert opened == [str(path)]


@pytest.mark.parametrize("name", [
    "a.exe", "a.msi", "a.lnk", "a.scr", "a.hta", "a.jar", "a.EXE", "a.url", "a.pdf.exe",
    "a.py", "a.bat", "a.ps1", "a.vbs", "a.js", "a.reg", "a.cmd",
])
def test_programs_and_scripts_are_never_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str
) -> None:
    path = tmp_path / name
    path.write_text("x")
    monkeypatch.setattr(launcher_module, "enumerate_approved_windows", lambda **_k: [])
    made, ran, opened, _ = _launcher(monkeypatch, [{}])
    said = made.open_file(path, name).message
    assert opened == [] and len(ran) == 1
    assert Path(ran[0][0]).name in {"explorer.exe", "notepad.exe"}
    assert "did not start it" in said or "never run them" in said


def test_file_explorer_windows_are_recognized() -> None:
    spec = AppSpec(
        app_id="start:Microsoft.Windows.Explorer", display_name="File Explorer", is_browser=False,
        process_names=frozenset(), aliases=frozenset(), candidate_executables=(),
        app_user_id="Microsoft.Windows.Explorer", program="::{52205fd8-5dfb-447d-801a}",
    )
    known: dict[str, Any] = {"window_id": "", "process_id": "", "title": "downloads",
                             "exe": r"C:\Windows\explorer.exe"}
    assert window_belongs_to(spec, window_class="CabinetWClass", **known)
    assert not window_belongs_to(spec, window_class="Progman", **known)
    assert not window_belongs_to(
        spec, window_class="CabinetWClass", **{**known, "exe": r"C:\x\other.exe"}
    )
