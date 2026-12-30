"""Chrome profiles, Spotify, WhatsApp chats and AI apps (offline; every name is made up)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jarvis.automation import app_remote, whatsapp, writer
from jarvis.automation.app_remote import RealAppRemote, bar_button, choose_playlist
from jarvis.automation.apps import InstalledApps
from jarvis.automation.chrome_profiles import (
    RealChromeProfiles,
    folder_for,
    folder_of_window,
    site_at,
    site_called,
)
from jarvis.automation.controller import EVERYDAY_ACTIONS
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.writer import RealTextWriter
from jarvis.personal.profile import load_profile
from jarvis.planning.app_requests import nearest
from test_everyday import ROWS, _window
from test_requests import Bench

ROOT = Path(__file__).resolve().parents[1]
WORK, COLLEGE = "asha@example.com", "asha.student@example.edu"


class _Recorder:
    """Remembers what it was asked to do."""

    def __init__(self) -> None:
        self.log: list[tuple[Any, ...]] = []
        self.front = ""
        self.fails: dict[str, str] = {}

    def __getattr__(self, name: str) -> Any:
        def _call(*args: Any) -> ExecutionResult:
            self.log.append((name, *(getattr(a, "name", a) for a in args)))
            if code := self.fails.get(name):
                return ExecutionResult(ActionStatus.DENIED, name, "No.", error_code=code)
            return ExecutionResult(ActionStatus.VERIFIED, name, f"{name} done.", dispatched=True)

        return _call

    def in_front(self, _emails: list[str]) -> str:
        return self.front


class _School(_Recorder):
    shown = False
    known: dict[str, str] = {}

    def in_front(self, *_a: Any) -> bool:  # type: ignore[override]
        return self.shown

    def knows(self, words: str) -> str:
        return self.known.get(words.lower(), "") if self.shown else ""


class AppBench(Bench):
    def __init__(self, tmp: Path, *windows: Any, **kw: Any) -> None:
        super().__init__(tmp, *windows, **kw)
        self.session.assistant.profile = load_profile(ROOT / "config" / "profile.example.toml")
        self.remote = self.requests.apps.remote = _Recorder()  # type: ignore[assignment]
        self.chrome = self.requests.apps.profiles = _Recorder()  # type: ignore[assignment]
        self.chats = self.requests.apps.messenger = _Recorder()  # type: ignore[assignment]
        self.school = self.requests.apps.classroom = _School()  # type: ignore[assignment]


@pytest.fixture
def bench(tmp_path: Path) -> AppBench:
    return AppBench(tmp_path)


# --- What is understood ------------------------------


@pytest.mark.parametrize(("text", "name", "email", "site"), [
    ("switch to work profile", "WORK", WORK, None),
    ("Hey Jarvis, please switch to the college profile", "college", COLLEGE, None),
    ("change my profile to work profile", "WORK", WORK, None),
    ("in chrome switch to profile work", "WORK", WORK, None),
    ("switch to colege profile", "college", COLLEGE, None),
    ("open google classroom in college profile", "college", COLLEGE, "Google Classroom"),
    ("switch to work profile in classroom", "WORK", WORK, "Google Classroom"),
    ("switch to classroom in college profile", "college", COLLEGE, "Google Classroom"),
    ("open gmail with my work account", "WORK", WORK, "Gmail"),
    ("switch to college", "college", COLLEGE, None),
    ("switch profiles to college", "college", COLLEGE, None),
    ("change my chrome account to work", "WORK", WORK, None),
])
def test_a_profile_is_shown_by_name(
    bench: AppBench, text: str, name: str, email: str, site: str | None
) -> None:
    bench.ask(text)
    assert bench.chrome.log == [("switch", name, email, site, "")]


def test_a_search_can_run_in_a_profile(bench: AppBench) -> None:
    bench.ask("search for exam dates in college profile")
    (_, _, email, _, url), = bench.chrome.log
    assert email == COLLEGE and url == "https://www.google.com/search?q=exam+dates"


def test_an_unknown_profile_is_asked_about_and_other_profiles_are_left_alone(
    bench: AppBench,
) -> None:
    assert "WORK, college" in bench.ask("switch to gaming profile")
    assert "WORK, college" in bench.ask("switch profile")
    bench.ask("open my linkedin profile")
    assert bench.chrome.log == []


def test_a_site_stays_in_the_profile_that_is_in_front(bench: AppBench) -> None:
    bench.ask("open gmail")
    assert bench.chrome.log == []  # No such profile in front: as before.
    bench.chrome.front = WORK
    bench.ask("open gmail")
    assert bench.chrome.log == [("switch", "WORK", WORK, "Gmail", "")]


@pytest.mark.parametrize("front", ["", WORK, COLLEGE])
def test_classroom_always_opens_in_its_own_profile(bench: AppBench, front: str) -> None:
    bench.chrome.front = front
    bench.ask("open classroom")
    bench.ask("open google classroom")
    assert bench.chrome.log == [("switch", "college", COLLEGE, "Google Classroom", "")] * 2


@pytest.mark.parametrize(("text", "call"), [
    ("go to my playlist", ("playlist", "", False)),
    ("open my playlist in spotify", ("playlist", "", False)),
    ("open my workout playlist", ("playlist", "workout", False)),
    ("play playlist gym songs", ("playlist", "gym songs", True)),
    ("play my liked songs", ("playlist", "Liked Songs", True)),
    ("shuffle on", ("shuffle", True)), ("turn off shuffle", ("shuffle", False)),
    ("repeat this song", ("repeat", "one")), ("stop repeating", ("repeat", "off")),
    ("turn on repeat", ("repeat", "on")), ("like this song", ("like",)),
])
def test_spotify_requests(bench: AppBench, text: str, call: tuple[Any, ...]) -> None:
    bench.ask(text)
    assert bench.remote.log == [call]


def test_a_playlist_that_is_not_the_owners_is_searched(bench: AppBench) -> None:
    bench.remote.fails["playlist"] = "not_found"
    bench.ask("play lofi rain playlist")
    assert bench.rig.writer.log == [("play", "lofi rain playlist")]


def test_next_alone_changes_the_song_only_in_spotify(tmp_path: Path) -> None:
    elsewhere = AppBench(tmp_path, _window("notepad", 3), front=3)
    elsewhere.ask("next")
    assert elsewhere.desktop.log == []
    bench = AppBench(tmp_path, _window("spotify", 4), front=4)
    bench.ask("next")
    bench.ask("previous")
    bench.ask("play the previous one")
    assert [(n, s) for n, s, *_ in bench.desktop.log] == [
        ("change_song", 1), ("change_song", -1), ("change_song", -1),
    ]


@pytest.mark.parametrize(("text", "place"), [
    ("create a new chat in chatgpt", "chatgpt"), ("start a new claude chat", "claude"),
    ("open gemini and start a new chat", "gemini"), ("new chat in chat gpt", "chatgpt"),
    ("new conversation in antigravity ide", "antigravity"),
])
def test_a_new_chat_is_opened_in_the_named_app(bench: AppBench, text: str, place: str) -> None:
    bench.ask(text)
    assert [c[:2] for c in bench.remote.log] == [("new_chat", place)]


@pytest.mark.parametrize("text", [
    "create a new project called garden plan in claude",
    "create a new project in claude named garden plan",
    "open claude and make a new project called garden plan",
])
def test_a_new_project_gets_the_spoken_name(bench: AppBench, text: str) -> None:
    bench.ask(text)
    assert [(c[0], c[1], c[3]) for c in bench.remote.log] == [
        ("new_project", "claude", "Garden plan")
    ]


def test_a_missing_project_name_is_asked_for(bench: AppBench) -> None:
    assert "call it" in bench.ask("create a new project in chatgpt")
    assert bench.remote.log == []
    bench.ask("call it garden plan")
    assert bench.remote.log[0][3] == "Garden plan"


@pytest.mark.parametrize("instead", [
    "volume 30", "stop", "cancel", "what is the time", "open telegram", "next song",
    "close yourself", "remind me at 6 pm to call mom", "play kesariya", "why is the sky blue?",
])
def test_another_request_is_never_taken_as_the_project_name(bench: AppBench, instead: str) -> None:
    bench.ask("create a new project in chatgpt")
    bench.ask(instead)
    bench.ask("garden plan")
    assert bench.remote.log == []


def test_a_late_answer_does_not_create_a_project(bench: AppBench) -> None:
    bench.ask("create a new project in chatgpt")
    bench.clock.now += 91
    bench.ask("garden plan")
    assert bench.remote.log == []


@pytest.mark.parametrize(("text", "chat"), [
    ("open trek in whatsapp", "Trek Group"), ("in whatsapp open bro", "Ravi Example"),
    ("open whatsapp and open meera", "meera"), ("open bro", "Ravi Example"),
    ("open trek group", "Trek Group"), ("open meera on whats app", "meera"),
])
def test_a_chat_is_opened_and_nothing_else(bench: AppBench, text: str, chat: str) -> None:
    bench.ask(text)
    assert [(c[0], c[2]) for c in bench.chats.log] == [("open_chat", chat)]


def test_a_near_name_opens_a_chat_but_never_gets_a_message(bench: AppBench) -> None:
    names = bench.requests.apps
    assert names.chat_name("treck", near=True) == "Trek Group"
    assert names.chat_name("treck") == "treck"
    assert names.chat_name("trekking", near=True) == "trekking"  # Somebody else.
    assert names.chat_name("Bro") == "Ravi Example"


def test_any_name_is_a_chat_only_while_whatsapp_is_in_front(tmp_path: Path) -> None:
    away = AppBench(tmp_path)
    away.ask("open meera")
    assert away.chats.log == []
    found = InstalledApps(reader=lambda: ROWS)
    app_id = found.find("whatsapp").app_id
    bench = AppBench(tmp_path, _window(app_id, 9), front=9)
    bench.requests.apps.session.get_everyday()._front_app = lambda: SimpleNamespace(
        app_id=app_id, display_name="WhatsApp"
    )
    bench.ask("open meera")
    assert [(c[0], c[2]) for c in bench.chats.log] == [("open_chat", "meera")]
    for other in ("open telegram", "open the downloads folder", "open youtube", "open settings"):
        bench.ask(other)
    assert len(bench.chats.log) == 1


@pytest.mark.parametrize("text", [
    "do not switch to work profile", "don't open bro", "did you open bro in whatsapp?",
    "don't create a new chat in claude", "why did you like this song",
])
def test_negations_and_questions_do_nothing(bench: AppBench, text: str) -> None:
    bench.ask(text)
    assert bench.remote.log == bench.chrome.log == bench.chats.log == []


@pytest.mark.parametrize("text", [
    "switch to work profile", "go to my playlist", "open bro", "new chat in claude",
    "create a new project called garden plan in claude", "shuffle on",
])
def test_nothing_happens_with_control_off_or_simulated(tmp_path: Path, text: str) -> None:
    for bench, kw in ((AppBench(tmp_path, armed=False), {}),
                      (AppBench(tmp_path), {"force_simulate": True})):
        bench.ask(text, **kw)
        assert bench.remote.log == bench.chrome.log == bench.chats.log == []


def test_the_owner_allowed_these_without_confirm() -> None:
    assert {"switch_profile", "open_chat", "new_chat", "new_project"} <= EVERYDAY_ACTIONS


def test_near_names_and_equal_names() -> None:
    known = {"b": "1", "hod": "2", "lab": "3"}
    assert nearest("bee", known, 0.6) == "b" and nearest("h o d", known, 0.6) == "hod"
    assert nearest("L.A.B.", known, 0.6) == "lab" and nearest("xyz", known, 0.6) == ""
    assert nearest("d", known, 0.6) == "b"  # Only one letter is known, so it is that one.
    assert nearest("d", {"a": "1", "b": "2"}, 0.6) == ""
    assert nearest("cat", {"car": "1", "cab": "2"}, 0.6) == ""  # Never guessed between two.


def test_antigravity_means_the_ide_when_it_is_installed() -> None:
    assert InstalledApps(reader=lambda: ROWS).find("antigravity").display_name == "Antigravity IDE"
    rows = [r for r in ROWS if r[0] != "Antigravity IDE"]
    assert InstalledApps(reader=lambda: rows).find("antigravity").display_name == "Antigravity"


# --- Chrome profiles ------------------------------


@pytest.fixture
def chrome(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    (tmp_path / "Local State").write_text(json.dumps({"profile": {"info_cache": {
        "Profile 5": {"user_name": "someone@example.com", "account_info": [{"email": WORK}]},
        "Profile 9": {"user_name": WORK.upper()},
        "Default": {"user_name": COLLEGE},
        "..\\bad": {"user_name": "bad@example.com"},
    }}}), encoding="utf-8")
    monkeypatch.setattr(
        "jarvis.automation.chrome_profiles.resolve_trusted_executable",
        lambda _a: Path("chrome.exe"),
    )
    made = SimpleNamespace(
        ids={1: "Chrome.UserData.Profile9", 2: "Chrome"}, at={1: "x.example/", 2: ""}, ran=[],
        windows=[_window("chrome", 1), _window("chrome", 2)], front=None, focused=[], now=0.0,
    )

    def _focus(win: Any) -> ExecutionResult:
        made.focused.append(win.hwnd)
        return ExecutionResult(ActionStatus.VERIFIED, "focus", "")

    def _run(args: list[str], **kw: Any) -> None:
        assert kw["shell"] is False
        made.ran.append(args)
        if len(args) > 2:
            made.at[2 if "Default" in args[1] else 1] = args[2]

    def _sleep(seconds: float) -> None:
        made.now += seconds

    made.real = RealChromeProfiles(
        SimpleNamespace(list_windows=lambda app_id: made.windows, focus_window=_focus),
        root=tmp_path, popen=_run, window_id=lambda h: made.ids[h], address=lambda h: made.at[h],
        front=lambda: made.front, title=lambda h: "Google Classroom", clock=lambda: made.now,
        sleeper=_sleep,
    )
    return made


def test_a_profile_is_found_by_its_own_account_only(chrome: Any, tmp_path: Path) -> None:
    assert folder_for(WORK, tmp_path) == "Profile 9"  # Not the one that only added it.
    assert folder_for("bad@example.com", tmp_path) == ""
    assert folder_for(WORK, tmp_path / "missing") == ""
    assert folder_of_window("Chrome.UserData.Profile9") == "Profile 9"
    assert folder_of_window("Chrome") == "Default"
    assert folder_of_window("Chrome._crx_abc.UserData.Profile9") == ""


def test_sites_are_told_apart() -> None:
    assert site_called("google classroom").name == "Google Classroom"  # type: ignore[union-attr]
    assert site_called("telegram") is None
    sheet = site_at("docs.google.com/spreadsheets/d/1")
    assert sheet is not None and sheet.name == "Google Sheets"
    assert site_at("classroom.google.com.evil.example/") is None


def test_an_open_profile_is_brought_to_the_front(chrome: Any) -> None:
    res = chrome.real.switch("WORK", WORK, None)
    assert res.status is ActionStatus.VERIFIED and chrome.focused == [1] and chrome.ran == []


def test_a_closed_profile_is_started_by_its_folder(chrome: Any) -> None:
    chrome.windows = [_window("chrome", 2)]
    res = chrome.real.switch("WORK", WORK, None)
    assert chrome.ran == [["chrome.exe", "--profile-directory=Profile 9"]]
    assert res.status is ActionStatus.UNVERIFIED  # No window came, so no success is claimed.


def test_classroom_follows_to_the_other_profile(chrome: Any) -> None:
    chrome.front, chrome.at[1] = chrome.windows[0], "classroom.google.com/u/0/h"
    res = chrome.real.switch("college", COLLEGE, None)
    assert chrome.ran == [
        ["chrome.exe", "--profile-directory=Default", "https://classroom.google.com/"]
    ]
    assert res.status is ActionStatus.VERIFIED and chrome.focused == [2]
    assert "Google Classroom" in res.message and COLLEGE not in res.message


def test_the_classroom_app_follows_too(chrome: Any) -> None:
    chrome.ids[7] = "Chrome._crx_abc.UserData.Profile4"
    chrome.front = _window("web-app", 7)
    chrome.real.switch("college", COLLEGE, None)
    assert chrome.ran[0][2] == "https://classroom.google.com/"


def test_other_addresses_and_missing_profiles_are_refused(chrome: Any) -> None:
    bad = chrome.real.switch("WORK", WORK, None, "https://evil.example/")
    none = chrome.real.switch("old", "gone@example.com", None)
    assert bad.status is none.status is ActionStatus.FAILED and chrome.ran == []


# --- Buttons ------------------------------


def test_playlists_are_chosen_or_not_guessed() -> None:
    names = ["Liked Songs", "My playlists", "Road trip", "Road works", "Workout 2026"]
    assert choose_playlist(names, "") == 1 and choose_playlist(names[2:], "") is None
    assert choose_playlist(names, "workout") == 4 and choose_playlist(names, "road") is None
    assert choose_playlist(names, "rode trip") == 2 and choose_playlist(names, "jazz") is None


def test_the_player_bar_button_is_the_lowest_one() -> None:
    controls = [("Next", 100, "list"), ("Next", 900, "bar"), ("Next up", 950, "no")]
    assert bar_button(controls, "next") == "bar" and bar_button(controls, "mute") is None


class _Control:
    def __init__(self, name: str, box: tuple[int, int, int, int] = (0, 0, 10, 10),
                 key: int = 0) -> None:
        self.CurrentName, self.text, self.CurrentIsEnabled = name, "", True
        self.CurrentBoundingRectangle = SimpleNamespace(
            left=box[0], top=box[1], right=box[2], bottom=box[3]
        )
        self.key = key

    def SetFocus(self) -> None: ...

    def GetRuntimeId(self) -> tuple[int, ...]:
        return (42, self.key)


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Any:
    """An AI app with a new project form, on stand-in controls."""
    now = [0.0]
    remote = RealAppRemote(
        SimpleNamespace(), clock=lambda: now[0], sleeper=lambda s: now.__setitem__(0, now[0] + s),
    )
    page: dict[int, list[_Control]] = {50000: [_Control("Create project")], 50004: [], 50032: []}
    made = SimpleNamespace(remote=remote, page=page, pressed=[], created=True)
    w: Any = remote._writer
    w._bring_up = lambda _a, _b: (SimpleNamespace(hwnd=1), None)
    w._controls = lambda _h, kind: page.get(kind, [])
    w._focused_on = lambda _e, _h: True

    def _type(_h: int, text: str) -> tuple[bool, str]:
        page[50004][-1].text = text
        return True, ""

    def _press(control: _Control) -> bool:
        made.pressed.append((control.CurrentName, control.CurrentBoundingRectangle.left))
        if len(made.pressed) == 1:
            page[50032] = [_Control("New project", (100, 100, 500, 500))]
            page[50004] = [_Control("Name of something else", (0, 0, 50, 50)),
                           _Control("Name", (120, 120, 300, 150))]
            page[50000].append(_Control("Create project", (300, 400, 400, 450)))
        elif made.created:
            page[50020] = [_Control(page[50004][-1].text)]
            page[50032] = []
        return True

    w._type = _type
    monkeypatch.setattr(writer, "press_control", _press)
    monkeypatch.setattr(writer, "element_text", lambda e: e.text)
    return made


def test_a_project_is_created_with_the_button_inside_the_form(app: Any) -> None:
    res = app.remote.new_project("claude", "claude", "Garden plan")
    assert res.status is ActionStatus.VERIFIED
    assert app.pressed == [("Create project", 0), ("Create project", 300)]


def test_a_project_that_cannot_be_seen_is_not_called_created(app: Any) -> None:
    app.created = False
    res = app.remote.new_project("claude", "claude", "Garden plan")
    assert res.status is ActionStatus.UNVERIFIED and "Please look" in res.message


def test_a_wrong_name_stops_before_create(app: Any) -> None:
    app.remote._writer._type = lambda _h, _t: (True, "")
    res = app.remote.new_project("claude", "claude", "Garden plan")
    assert res.status is ActionStatus.FAILED and len(app.pressed) == 1


def test_a_missing_button_is_reported(app: Any) -> None:
    app.page[50000] = []
    assert app.remote.new_chat("claude", "claude").status is ActionStatus.FAILED
    assert app.pressed == []


def test_every_ai_app_has_its_button_names() -> None:
    assert set(app_remote._NEW_CHAT) == set(app_remote._SHOW_MENU) == {
        "chatgpt", "claude", "gemini", "antigravity",
    }


# --- WhatsApp ------------------------------


def test_controls_that_are_listed_twice_count_once(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_Control("Search", key=1)] * 80 + [_Control("Type a message", key=2)] * 80
    hits = SimpleNamespace(Length=len(rows), GetElement=lambda i: rows[i])
    root = SimpleNamespace(FindAll=lambda *_a: hits)
    monkeypatch.setattr(writer, "_uia", lambda: SimpleNamespace(
        ElementFromHandle=lambda _h: root, CreatePropertyCondition=lambda *_a: None,
    ))
    monkeypatch.setattr(writer, "wake_controls", lambda _h: None)
    found = RealTextWriter(SimpleNamespace())._controls(1, 50004)
    assert [e.CurrentName for e in found] == ["Search", "Type a message"]


@pytest.fixture
def chat_app(monkeypatch: pytest.MonkeyPatch) -> Any:
    now = [0.0]
    real = whatsapp.RealWhatsApp(
        SimpleNamespace(), clock=lambda: now[0], sleeper=lambda s: now.__setitem__(0, now[0] + s),
    )
    made = SimpleNamespace(
        real=real, box=_Control("Search"), keys=[], header="", first="Trek Group 11:20",
        old="Somebody 9:00", late=1, looks=0,
    )
    w: Any = real._writer
    w._bring_up = lambda _a, _b: (SimpleNamespace(hwnd=1), None)
    w._focused_on = lambda _e, _h: True

    def _type(_h: int, text: str) -> tuple[bool, str]:
        made.box.text = text
        return True, ""

    def _press(*codes: int) -> bool:
        made.keys.append(codes)
        if codes == (writer.VK_RETURN,):  # Opens whatever stands first at this moment.
            made.header = _first(1).rsplit(" ", 1)[0]
        return True

    def _first(_h: int) -> str:
        if made.box.text != made.wanted:
            return made.old
        made.looks += 1
        return made.first if made.looks > made.late else made.old

    def _open(_h: int, contact: str, *, part: bool = False) -> Any:
        return made.box if writer.squeeze(made.header) == writer.squeeze(contact) else None

    made.wanted = "trek"

    w._type = _type
    real._box = lambda _h, *, search: made.box if search else None  # type: ignore[assignment]
    real._focus = lambda _b, _h: True  # type: ignore[assignment]
    real._open_chat = _open  # type: ignore[assignment]
    real._first_result = _first  # type: ignore[assignment]
    real._shown_chat = lambda _h: made.header  # type: ignore[assignment]
    monkeypatch.setattr(writer, "press", _press)
    monkeypatch.setattr(writer, "element_text", lambda e: e.text)
    monkeypatch.setattr(writer, "_is_empty", lambda _e, text: not text)
    return made


def test_the_first_chat_found_is_opened(chat_app: Any) -> None:
    res = chat_app.real.open_chat("whatsapp", "trek")
    assert res.status is ActionStatus.VERIFIED and chat_app.keys == [(writer.VK_RETURN,)]


def test_an_old_search_is_replaced(chat_app: Any) -> None:
    chat_app.box.text = "someone"
    chat_app.real.open_chat("whatsapp", "trek")
    assert chat_app.keys == [(writer.VK_CONTROL, 0x41), (writer.VK_RETURN,)]
    assert chat_app.box.text == "trek"


def test_the_first_chat_is_named_as_it_is(chat_app: Any) -> None:
    chat_app.first = "Football \U0001f60e 10:00"
    res = chat_app.real.open_chat("whatsapp", "trek")
    assert res.message == "Opened Football in WhatsApp."  # The owner hears what was opened.


def test_enter_waits_for_the_new_results(chat_app: Any) -> None:
    chat_app.late = 6  # A slow WhatsApp still shows the last search for a while.
    res = chat_app.real.open_chat("whatsapp", "trek")
    assert res.status is ActionStatus.VERIFIED and chat_app.header == "Trek Group"


def test_no_result_presses_nothing(chat_app: Any) -> None:
    chat_app.first = chat_app.old = ""
    res = chat_app.real.open_chat("whatsapp", "trek")
    assert res.status is ActionStatus.FAILED and chat_app.keys == []


def test_a_chat_that_does_not_open_is_said_honestly(chat_app: Any) -> None:
    chat_app.real._shown_chat = lambda _h: "Somebody"
    res = chat_app.real.open_chat("whatsapp", "trek")
    assert res.status is ActionStatus.UNVERIFIED and "Please look" in res.message


def test_the_search_box_is_found_when_it_has_lost_its_name() -> None:
    real = whatsapp.RealWhatsApp(SimpleNamespace())
    box = _Control("", (200, 180, 500, 220))
    real._writer._boxes = lambda _h, *_a: [box, _Control("Type a message", (800, 900, 1500, 940))]
    real._writer._controls = lambda _h, kind: (
        [_Control("Search results.", (100, 300, 600, 900))] if kind == whatsapp._GRID else []
    )
    assert real._box(1, search=True) is box


def test_a_changed_search_box_stops_before_enter(chat_app: Any) -> None:
    chat_app.real._writer._type = lambda _h, _t: (True, "")
    assert chat_app.real.open_chat("whatsapp", "trek").status is ActionStatus.FAILED
    assert chat_app.keys == []


def test_writing_still_needs_the_exact_chat() -> None:
    labels = [("Trek Group", 500, 60)]
    assert not whatsapp.is_chat_with("trek", labels, column=400, top=40)
    assert whatsapp.is_chat_with("trek", labels, column=400, top=40, part=True)
