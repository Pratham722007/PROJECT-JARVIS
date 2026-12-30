"""Google Classroom by voice (offline; every subject, file and account is made up)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jarvis.automation import classroom, writer
from jarvis.automation.chrome_profiles import RealChromeProfiles
from jarvis.automation.classroom import (
    RealClassroom,
    choose,
    choose_work,
    download_address,
    downloads_folder,
)
from jarvis.automation.controller import EVERYDAY_ACTIONS
from jarvis.automation.results import ActionStatus, ExecutionResult
from test_app_requests import COLLEGE, AppBench

SUBJECTS = [
    "Machine Learning B.Tech 2024-25", "Machine Learning Laboratory", "DS Lab 2026 (A. Teacher)",
    "Human Computer Interaction", "EC205_Signals and Systems", "AI A", "AI (1st sem-2024)",
]
ENTRIES = [("Material", "Reading list"), ("Assignment", "Lab 11,12"), ("Assignment", "DS Lab 5"),
           ("Assignment", "Lab 6")]


@pytest.fixture
def bench(tmp_path: Path) -> AppBench:
    return AppBench(tmp_path)


# --- What is understood ------------------------------


@pytest.mark.parametrize(("text", "call"), [
    ("open machine learning classroom", ("open_class", "machine learning", "")),
    ("open DS lab in classroom", ("open_class", "DS lab", "")),
    ("open classroom and open operating system", ("open_class", "operating system", "")),
    ("show me the assignments of DS lab", ("open_class", "DS lab", "classwork")),
    ("open people in DS lab", ("open_class", "DS lab", "people")),
    ("open lab 5 of DS lab", ("open_work", "lab 5", "DS lab")),
    ("open assignment 5 in DS lab class", ("open_work", "assignment 5", "DS lab")),
    ("open the latest assignment of machine learning",
     ("open_work", "latest assignment", "machine learning")),
    ("open DS lab class and open lab 6", ("open_work", "lab 6", "DS lab")),
    ("open lab 5 in classroom", ("open_work", "lab 5", "")),
    ("download lab 5 of DS lab", ("download", "lab 5", "DS lab")),
    ("show my pending assignments", ("to_do", "assigned")),
    ("what assignments are pending?", ("to_do", "assigned")),
    ("show my missing assignments", ("to_do", "missing")),
])
def test_classroom_requests(bench: AppBench, text: str, call: tuple[Any, ...]) -> None:
    bench.ask(text)
    (name, _label, email, *rest), = bench.school.log
    assert (name, *rest) == call and email == COLLEGE


def test_the_assignment_on_screen_is_downloaded(bench: AppBench) -> None:
    assert "Open the assignment" in bench.ask("download it")
    for text in ("save this", "save the file", "save it"):  # Word and Notepad.
        assert "Open the assignment" not in bench.ask(text)
    assert bench.school.log == []
    bench.school.shown = True
    for text in ("download it", "download the pdf", "download all the files", "save this file"):
        bench.school.log.clear()
        bench.ask(text)
        assert [(c[0], *c[3:]) for c in bench.school.log] == [("download", "", "")]


def test_short_names_mean_classroom_only_when_it_shows_them(bench: AppBench) -> None:
    bench.school.known = {"machine learning": "class", "lab 5": "work"}
    bench.ask("open machine learning")
    assert bench.school.log == []
    bench.school.shown = True
    bench.ask("open machine learning")
    bench.ask("open lab 5")
    bench.ask("open my resume")  # Still a file.
    assert [c[0] for c in bench.school.log] == ["open_class", "open_work"]


@pytest.mark.parametrize("text", [
    "open homework from downloads", "open experiment 5 in the documents folder", "open D drive",
    "don't download lab 5 of DS lab", "do not open machine learning class", "open last tab",
])
def test_files_tabs_and_negations_are_left_alone(bench: AppBench, text: str) -> None:
    bench.ask(text)
    assert bench.school.log == []


def test_control_off_and_simulation_do_nothing(tmp_path: Path) -> None:
    for bench, kw in ((AppBench(tmp_path, armed=False), {}),
                      (AppBench(tmp_path), {"force_simulate": True})):
        for text in ("open machine learning class", "download lab 5 of DS lab", "open classroom"):
            bench.ask(text, **kw)
        assert bench.school.log == [] and bench.chrome.log == []
    assert {"open_classroom", "download_file"} <= EVERYDAY_ACTIONS


# --- Choosing ------------------------------


@pytest.mark.parametrize(("said", "names"), [
    ("machine learning", [0]), ("ML", [0]), ("machine learning lab", [1]), ("ML lab", [1]),
    ("data science lab", [2]), ("h c i", [3]), ("signal and system", [4]), ("AI", [5, 6]),
    ("chemistry", []), ("", []),
])
def test_subjects_by_spoken_name(said: str, names: list[int]) -> None:
    assert choose(SUBJECTS, said) == names


@pytest.mark.parametrize(("said", "names"), [
    ("lab 5", [2]), ("assignment five", [2]), ("lab 6", [3]), ("practical 12", [1]),
    ("the latest assignment", [1]), ("reading list", [0]), ("lab 1", []), ("lab 20", []),
])
def test_assignments_by_spoken_name(said: str, names: list[int]) -> None:
    assert choose_work(ENTRIES, said) == names


# --- The pages ------------------------------

_C = "https://classroom.google.com/"
FILE = "https://drive.google.com/file/d/abcdefghij12345/view?usp=classroom_web"


class _Page:
    """Classroom in miniature: links and buttons lead from page to page."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp: Path) -> None:
        self.at, self.pressed, self.now, self.fetched = "h", [], 0.0, []
        self.saves: str | None = "Exp5.pdf"
        self.open_entries: set[str] = set()
        self.files = [("Attachment: PDF: Exp5.pdf", FILE, 600)]
        self.folder = tmp / "saved"
        self.folder.mkdir()
        self.front = 1
        page = self

        def _sleep(s: float) -> None:
            page.now += s

        def _fetch(_email: str, url: str) -> bool:
            page.fetched.append(url)
            if page.saves:
                (page.folder / page.saves).write_bytes(b"%PDF")
            return True

        profiles = SimpleNamespace(
            switch=lambda *_a: ExecutionResult(ActionStatus.VERIFIED, "", ""),
            address=lambda _h: f"classroom.google.com/{page.at}",
            folder_path=lambda _e: tmp / "none", fetch=_fetch,
        )
        self.real = RealClassroom(
            SimpleNamespace(get_foreground=lambda: page.front), profiles=profiles,
            clock=lambda: page.now, sleeper=_sleep,
        )
        self.real._links = lambda _h: [  # type: ignore[method-assign]
            classroom._Link(n, u, left, ("link", u)) for n, u, left in page.links()
        ]
        self.real._buttons = lambda _h: [  # type: ignore[method-assign]
            (n, ("button", n)) for n in page.buttons()
        ]
        self.real._reader._controls = lambda _h, kind: [SimpleNamespace(
            CurrentName="Your work", CurrentBoundingRectangle=SimpleNamespace(left=1600)
        )] if kind == classroom._TEXT else []
        monkeypatch.setattr(writer, "press_control", self.press)
        monkeypatch.setattr(classroom, "downloads_folder", lambda _p: page.folder)

    def links(self) -> list[tuple[str, str, int]]:
        out = [("Google Classroom", _C + "h", 0)]
        if self.at == "h":
            for i, n in enumerate(SUBJECTS):
                out += [(n + " Div A", f"{_C}c/S{i}", 0),
                        (f'Open your work for "{n}"', f"{_C}c/S{i}/sp/X/all/default", 0)]
            out.append(("View To-do", _C + "a/not-turned-in/all", 0))
        elif self.at.startswith("a/"):
            out.append(("Missing", _C + "a/missing/all", 0))
        elif "details" in self.at:
            out += self.files
        else:
            sid = self.at.split("/")[1]
            out += [("Classwork", f"{_C}w/{sid}/t/all", 0), ("People", f"{_C}r/{sid}/sort-name", 0)]
            out += [("View instructions", f"{_C}c/{sid}/a/W{n[-1]}/details", 0)
                    for n in sorted(self.open_entries)]
        return out

    def buttons(self) -> list[str]:
        if not self.at.startswith("w/"):
            return ["Mark as done", "Add or create", "Class options for Something"]
        return [t for k, n in ENTRIES for t in (n, f"{k} options for {n}")]

    def press(self, control: tuple[str, str]) -> bool:
        kind, what = control
        self.pressed.append(what)
        if kind == "link" and what.startswith(_C):
            self.at = what.removeprefix(_C)
        elif kind == "button":
            self.open_entries.add(what)
        return True


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Page:
    return _Page(monkeypatch, tmp_path)


def test_a_subject_and_its_parts_are_opened(page: _Page) -> None:
    res = page.real.open_class("College", COLLEGE, "ml lab", "")
    assert res.status is ActionStatus.VERIFIED and page.at == "c/S1"
    page.real.open_class("College", COLLEGE, "human computer interaction", "classwork")
    assert page.at == "w/S3/t/all"
    page.real.open_class("College", COLLEGE, "ds lab", "people")
    assert page.at == "r/S2/sort-name"


def test_unclear_and_unknown_subjects_are_asked_about(page: _Page) -> None:
    assert "Which one" in page.real.open_class("College", COLLEGE, "ai", "").message
    res = page.real.open_class("College", COLLEGE, "chemistry", "")
    assert res.status is ActionStatus.DENIED and "no subject called chemistry" in res.message
    assert page.at == "h" and page.pressed == []


def test_an_assignment_is_opened_from_any_page(page: _Page) -> None:
    res = page.real.open_work("College", COLLEGE, "lab 5", "ds lab")
    assert res.message == "This is DS Lab 5." and page.at == "c/S2/a/W5/details"
    assert page.real.open_work("College", COLLEGE, "lab 6", "").status is ActionStatus.VERIFIED
    assert page.at == "c/S2/a/W6/details"  # The same subject, without naming it again.
    page.at = "h"
    assert "which subject" in page.real.open_work("College", COLLEGE, "lab 6", "").message.lower()


def test_only_links_and_entries_are_ever_pressed(page: _Page) -> None:
    page.real.download("College", COLLEGE, "lab 5", "ds lab")
    page.real.to_do("College", COLLEGE, "missing")
    names = {n for _, n in ENTRIES}
    assert page.at == "a/missing/all"
    assert all(p.startswith(_C) or p in names for p in page.pressed)


def test_the_teachers_files_are_downloaded_and_named(page: _Page) -> None:
    page.files.append(("Attachment: PDF: My answer.pdf", FILE.replace("abc", "xyz"), 1650))
    res = page.real.download("College", COLLEGE, "lab 5", "ds lab")
    assert res.status is ActionStatus.VERIFIED and "Exp5.pdf" in res.message
    assert page.fetched == ["https://drive.google.com/uc?export=download&id=abcdefghij12345"]


def test_programs_and_web_pages_are_not_downloaded(page: _Page) -> None:
    page.files = [("Attachment: Unknown File: setup.exe", FILE, 600),
                  ("Attachment: Video: Lecture", "https://www.youtube.com/watch?v=x", 600)]
    res = page.real.download("College", COLLEGE, "lab 5", "ds lab")
    assert res.status is ActionStatus.FAILED and page.fetched == []


def test_a_download_that_does_not_arrive_is_not_called_done(page: _Page) -> None:
    page.saves = None
    res = page.real.download("College", COLLEGE, "lab 5", "ds lab")
    assert res.status is ActionStatus.FAILED and "could not download" in res.message
    assert page.now < 60


def test_names_on_screen_are_known(page: _Page) -> None:
    page.at = "w/S2/t/all"
    assert page.real.knows("lab 5") == "work" and page.real.knows("resume") == ""
    page.front = 0
    assert page.real.knows("lab 5") == "" and not page.real.in_front()


# --- Downloads ------------------------------


def test_download_addresses() -> None:
    doc = "https://docs.google.com/document/d/abcdefghij12345/edit?usp=x"
    assert download_address(doc).endswith("/document/d/abcdefghij12345/export?format=docx")
    for other in ("https://evil.example/file/d/abcdefghij12345/view", "https://youtu.be/x",
                  "https://drive.google.com/drive/folders/abcdefghij12345"):
        assert download_address(other) == ""


def test_the_folder_chrome_saves_to(tmp_path: Path) -> None:
    assert downloads_folder(tmp_path).name == "Downloads"
    prefs = {"download": {"default_directory": str(tmp_path / "mine")}}
    (tmp_path / "Preferences").write_text(json.dumps(prefs), encoding="utf-8")
    assert downloads_folder(tmp_path) == tmp_path / "mine"


def test_only_drive_addresses_are_fetched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "Local State").write_text(json.dumps(
        {"profile": {"info_cache": {"Profile 2": {"user_name": COLLEGE}}}}
    ), encoding="utf-8")
    monkeypatch.setattr(
        "jarvis.automation.chrome_profiles.resolve_trusted_executable", lambda _a: Path("c.exe")
    )
    ran: list[list[str]] = []
    real = RealChromeProfiles(
        SimpleNamespace(), root=tmp_path, popen=lambda args, **_k: ran.append(args)
    )
    assert not real.fetch(COLLEGE, "https://evil.example/x")
    assert not real.fetch("gone@example.com", "https://drive.google.com/uc?id=1")
    assert real.fetch(COLLEGE, "https://drive.google.com/uc?export=download&id=1")
    assert ran == [["c.exe", "--profile-directory=Profile 2",
                    "https://drive.google.com/uc?export=download&id=1"]]
