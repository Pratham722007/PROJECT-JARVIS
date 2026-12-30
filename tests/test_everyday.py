"""Everyday requests: installed apps, searching, playing, writing and extra words (offline)."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from jarvis.automation import writer
from jarvis.automation.apps import AppMatch, InstalledApps, is_real_app, window_belongs_to
from jarvis.automation.catalog import app_spec
from jarvis.automation.controller import EVERYDAY_ACTIONS, AutomationController
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import WindowIdentity
from jarvis.automation.windows import RealWindowsAdapter
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import load_config
from jarvis.interfaces import cli
from jarvis.planning.everyday import EverydayActions, check_guess
from jarvis.planning.spoken import MAX_WRITE_CHARS, parse_spoken

ROWS = [
    ("Word", "Microsoft.Office.WINWORD.EXE.15", r"C:\Office\root\Office16\WINWORD.EXE"),
    ("Excel", "Microsoft.Office.EXCEL.EXE.15", r"C:\Office\root\Office16\EXCEL.EXE"),
    ("PowerPoint", "Microsoft.Office.POWERPNT.EXE.15", r"C:\Office\root\Office16\POWERPNT.EXE"),
    ("chatgpt", "Chrome._crx_abc.UserData.Profile4", r"C:\Chrome\Application\chrome_proxy.exe"),
    ("ChatGPT", "OpenAI.Codex_2p2nqsd0c76g0!App", ""),
    ("Claude", "Claude_pzs8sxrjxfjjc!Claude", ""),
    ("Google Gemini", "Chrome._crx_fjp.UserData.Profile8", r"C:\Chrome\chrome_proxy.exe"),
    ("Antigravity", "electron.app.Antigravity", r"C:\Apps\Antigravity\Antigravity.exe"),
    ("Antigravity", "Google.Antigravity", r"C:\Apps\Antigravity\Antigravity.exe"),
    ("Antigravity IDE", "Google.AntigravityIDE", r"C:\Apps\Antigravity IDE\Antigravity IDE.exe"),
    ("WhatsApp", "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App", ""),
    ("Telegram", "Telegram.TelegramDesktop", r"C:\Apps\Telegram Desktop\Telegram.exe"),
    ("Visual Studio Code", "Microsoft.VisualStudioCode", r"C:\Apps\Microsoft VS Code\Code.exe"),
    ("Visual Studio Installer", "VS.Installer", r"C:\Apps\Installer\setup.exe"),
    ("VLC media player", "vlc", r"C:\Apps\VideoLAN\VLC\vlc.exe"),
    ("VLC media player skinned", "vlc.skinned", r"C:\Apps\VideoLAN\VLC\vlc.exe -Iskins"),
    ("VLC media player - reset preferences and cache files", "vlc.reset", r"C:\VLC\vlc.exe"),
    ("Uninstall Telegram", "Telegram.Uninstall", r"C:\Apps\Telegram Desktop\unins000.exe"),
    ("Node.js documentation", "https://nodejs.org/docs", ""),
    ("GitHub Desktop", "com.squirrel.GitHubDesktop", r"C:\Apps\GitHubDesktop\GitHubDesktop.exe"),
    ("Command Prompt", r"{1AC14E77}\cmd.exe", r"C:\WINDOWS\system32\cmd.exe"),
    ("PowerShell", r"{1AC14E77}\powershell.exe", r"C:\WINDOWS\system32\powershell.exe"),
    ("Get Help", "Microsoft.GetHelp_8wekyb3d8bbwe!App", ""),
    ("Settings", "windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft", ""),
]


@pytest.fixture
def apps() -> InstalledApps:
    found = InstalledApps(reader=lambda: ROWS)
    found.names()
    return found


# --- Installed apps ------------------------------------------------------------------------


@pytest.mark.parametrize(("spoken", "name"), [
    ("word", "Word"), ("ms word", "Word"), ("power point", "PowerPoint"), ("Whats App", "WhatsApp"),
    ("the telegram app", "Telegram"), ("vs code", "Visual Studio Code"), ("cloud", "Claude"),
    ("chat gpt", "ChatGPT"), ("gemini", "Google Gemini"), ("anti gravity", "Antigravity IDE"),
    ("antigravity ide", "Antigravity IDE"), ("vlc", "VLC media player"), ("crow", "Google Chrome"),
    ("telegran", "Telegram"), ("notepad", "Notepad"), ("cmd", "Command Prompt"),
])
def test_spoken_names_find_the_installed_app(apps: InstalledApps, spoken: str, name: str) -> None:
    assert apps.find(spoken).display_name == name


def test_the_real_app_wins_over_a_website_of_the_same_name(apps: InstalledApps) -> None:
    assert apps.find("chatgpt").app_id == "start:OpenAI.Codex_2p2nqsd0c76g0!App"


def test_unclear_names_are_asked_about_and_unknown_ones_match_nothing(apps: InstalledApps) -> None:
    assert apps.find("visual studio").choices == ("Visual Studio Code", "Visual Studio Installer")
    for unknown in ("banana", "the pod bay doors", "", "uninstall telegram"):
        assert apps.find(unknown).app_id is None


def test_start_menu_clutter_is_never_an_app() -> None:
    assert not is_real_app("Uninstall VLC", "x", r"C:\VLC\uninstall.exe")
    assert not is_real_app("Release Notes", "x", r"C:\VLC\notes.txt")
    assert not is_real_app("Python Manuals", "x", r"C:\Python\python.chm")
    assert not is_real_app("VideoLAN Website", "https://videolan.org", "")
    assert is_real_app("Get Help", "Microsoft.GetHelp_8wekyb3d8bbwe!App", "")


def test_a_new_app_is_found_without_a_restart() -> None:
    now, rows = [0.0], list(ROWS)
    found = InstalledApps(reader=lambda: list(rows), clock=lambda: now[0])
    assert found.find("obsidian").app_id is None
    rows.append(("Obsidian", "md.obsidian", r"C:\Apps\Obsidian\Obsidian.exe"))
    assert found.find("obsidian").app_id is None  # Not read again within a minute.
    now[0] = 61.0
    assert found.find("obsidian").display_name == "Obsidian"


def _owns(name: str, apps: InstalledApps, **window: str) -> bool:
    spec = app_spec(apps.find(name).app_id)
    assert spec is not None
    everyone = [s for n in apps.names() if (s := app_spec(apps.find(n).app_id))]
    return window_belongs_to(spec, specs=everyone, **{
        "window_id": "", "process_id": "", "exe": "", "title": "", **window,
    })


def test_windows_are_matched_to_the_right_app(apps: InstalledApps) -> None:
    office = "C:\\Office\\root\\Office16\\"
    assert _owns("word", apps, exe=office + "WINWORD.EXE")
    assert not _owns("word", apps, exe=office + "EXCEL.EXE")
    assert _owns("whatsapp", apps, process_id="5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App")
    assert _owns("github desktop", apps, exe=r"C:\Apps\GitHubDesktop\app-4.0.1\GitHubDesktop.exe")
    assert _owns("gemini", apps, window_id="Chrome._crx_fjp.UserData.Profile8", exe=r"C:\c.exe")
    assert not _owns("gemini", apps, exe=r"C:\Chrome\chrome_proxy.exe")
    # Every console shares one program, so only its title can tell whose window it is.
    assert not _owns("command prompt", apps, exe=r"C:\Windows\System32\cmd.exe", title="node")


def test_an_app_is_started_only_by_the_id_windows_listed(
    apps: InstalledApps, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[list[str]] = []
    adapter = RealWindowsAdapter(sleeper=lambda _s: None)
    windows = iter([[], [], [_window("x")]])
    monkeypatch.setattr(adapter, "list_windows", lambda app_id=None: next(windows, []))
    monkeypatch.setattr(
        "jarvis.automation.windows.subprocess.Popen", lambda argv, **kw: started.append((argv, kw))
    )
    app_id = apps.find("telegram").app_id
    assert app_id and adapter.open_app(app_id).status == ActionStatus.VERIFIED
    (argv, options), = started
    assert argv[0].lower().endswith("explorer.exe")
    assert argv[1:] == [r"shell:AppsFolder\Telegram.TelegramDesktop"]
    assert options["shell"] is False
    assert adapter.open_app("start:Something.Else").status == ActionStatus.DENIED


# --- Understanding -------------------------------------------------------------------------


def _read(text: str, apps: InstalledApps, front: str = "") -> list[tuple[str, str, str]]:
    shown = apps.find(front) if front else AppMatch()
    got = parse_spoken(text, apps.find, front=lambda: shown, front_place=lambda: front)
    return [(a.kind, a.place or a.name, a.text) for a in got]


@pytest.mark.parametrize(("text", "kind", "name"), [
    ("um can you please open the telegram app for me", "open_application", "Telegram"),
    ("hey jarvis could you maybe open word right now", "open_application", "Word"),
    ("okay so I'm bored, open telegram", "open_application", "Telegram"),
    ("I was wondering if you could open WhatsApp", "open_application", "WhatsApp"),
    ("can you open chrome?", "open_application", "Google Chrome"),
    ("i want you to minimize telegram please", "minimize_window", "Telegram"),
    ("make word full screen", "maximize_window", "Word"),
    ("hide the whatsapp window", "minimize_window", "WhatsApp"),
    ("switch to github desktop", "focus_application", "GitHub Desktop"),
    ("open powershell", "open_application", "PowerShell"),
])
def test_extra_words_do_not_stop_a_command(
    apps: InstalledApps, text: str, kind: str, name: str
) -> None:
    assert _read(text, apps) == [(kind, name, "")]


@pytest.mark.parametrize("text", [
    "don't open chrome", "please do not play music", "never open spotify", "how do i open chrome",
    "what is the best way to write in word", "should i open word", "he told me to open chrome",
    "if it rains open spotify", "i opened chrome yesterday", "i like to play cricket",
    "what does play mean", "open chrome?", "delete all my files", "open the pod bay doors",
    "i was trying to open telegram", "can you explain how to open word", "let's play a game",
    "the chrome window is open", "don't close chrome", "run powershell remove-item",
    "search my files for the report", "google is a company", "write a poem about rain",
    "say open chrome", "uninstall telegram", "minimize all windows",
])
def test_talk_questions_and_negations_never_act(apps: InstalledApps, text: str) -> None:
    assert _read(text, apps) == []


@pytest.mark.parametrize(("text", "place", "words"), [
    ("search best laptops 2026", "google", "best laptops 2026"),
    ("open chrome and search for cheap flights to goa", "google", "cheap flights to goa"),
    ("search how to delete a file in python in chrome", "google", "how to delete a file in python"),
    ("search how to write in word", "google", "how to write in word"),
    ("open youtube and search arijit singh songs", "youtube", "arijit singh songs"),
    ("search for lo-fi beats on YouTube please", "youtube", "lo-fi beats"),
    ("open google chrome and search youtube for lofi", "youtube", "lofi"),
    ("in spotify search for coldplay", "spotify", "coldplay"),
    ("search me a biryani recipe on youtube", "youtube", "a biryani recipe"),
    ("Open Amazon True Chrome.", "google", "Amazon"),  # Heard for "through Chrome".
    ("go to flipkart in edge", "google", "flipkart"),
    ("search for weather in the cloud", "google", "weather in the cloud"),
    ("Search how tall is Everest?", "google", "how tall is Everest"),
    ("play shape of you on youtube", "youtube", "shape of you"),
])
def test_searches(apps: InstalledApps, text: str, place: str, words: str) -> None:
    assert _read(text, apps) == [("search", place, words)]


@pytest.mark.parametrize(("text", "song"), [
    ("play kesariya on spotify", "kesariya"), ("open spotify and play kesariya", "kesariya"),
    ("play the song believer by imagine dragons", "believer by imagine dragons"),
    ("i want to listen to tum hi ho", "tum hi ho"),
    ("could you play blinding lights for me please", "blinding lights"),
])
def test_songs(apps: InstalledApps, text: str, song: str) -> None:
    assert _read(text, apps) == [("play", "spotify", song)]


@pytest.mark.parametrize(("text", "place", "words"), [
    ("Write hello how are you in Notepad.", "notepad", "hello how are you"),
    ("write thank you in notepad please", "notepad", "thank you"),
    ("in word write Dear Sir, please open the door", "word", "Dear Sir, please open the door"),
    ("open notepad and write buy milk and delete my old files", "notepad",
     "buy milk and delete my old files"),
    ("open chrome and write hello in notepad", "notepad", "hello"),
    ("type in chatgpt what is photosynthesis", "chatgpt", "what is photosynthesis"),
    ("ask cloud what is the capital of France", "claude", "what is the capital of France"),
    ("ask claude to explain recursion", "claude", "explain recursion"),
    ("Ask ChatGPT, what is photosynthesis?", "chatgpt", "what is photosynthesis?"),
    ("in the prompt section of gemini write make a logo", "gemini", "make a logo"),
    ("Open Gemini and search for who is the Prime Minister of India.", "gemini",
     "who is the Prime Minister of India"),
    ("open chatgpt and ask what is gravity", "chatgpt", "what is gravity"),
    ("write in the antigravity prompt box create a landing page", "antigravity",
     "create a landing page"),
])
def test_dictated_words_are_kept_as_plain_text(
    apps: InstalledApps, text: str, place: str, words: str
) -> None:
    assert _read(text, apps) == [("write", place, words)]


def test_writing_without_a_place_uses_the_app_in_front(apps: InstalledApps) -> None:
    assert _read("write good morning", apps, "notepad") == [("write", "notepad", "good morning")]
    assert _read("write good morning", apps) == []


def test_a_requested_text_is_composed_and_secrets_are_not_typed(apps: InstalledApps) -> None:
    essay = _read("write an essay about climate change in word", apps)
    assert essay == [("compose", "word", "an essay about climate change")]
    assert _read("type my password in chrome", apps)[0][0] == "ask"
    assert _read(f"in notepad write {'a ' * MAX_WRITE_CHARS}", apps)[0][0] == "ask"


def test_several_window_actions_in_one_sentence(apps: InstalledApps) -> None:
    assert _read("open chrome and telegram", apps) == [
        ("open_application", "Google Chrome", ""), ("open_application", "Telegram", ""),
    ]
    assert _read("open vs code and maximize it", apps) == [
        ("open_application", "Visual Studio Code", ""),
        ("maximize_window", "Visual Studio Code", ""),
    ]
    assert _read("open chrome and delete my downloads", apps) == []


# --- Doing ---------------------------------------------------------------------------------


def _window(app_id: str, hwnd: int = 7, state: str = "normal") -> WindowIdentity:
    return WindowIdentity(hwnd, 70, 1.0, app_id, "x.exe", state, label=app_id)


class _Windows:
    front: int | None = None
    asks_to_save: tuple[int, ...] = ()

    def __init__(self, *windows: WindowIdentity) -> None:
        self.windows, self.log = list(windows), []

    def get_foreground(self) -> int | None:
        return self.front

    def list_windows(self, app_id: str | None = None) -> list[WindowIdentity]:
        return [w for w in self.windows if app_id in {None, w.app_id}]

    def verify_identity(self, identity: WindowIdentity) -> tuple[bool, str]:
        return True, ""

    def open_app(self, app_id: str, target: WindowIdentity | None = None) -> ExecutionResult:
        self.log.append(("open", app_id))
        return ExecutionResult(ActionStatus.VERIFIED, "open_application", f"Opened {app_id}.")

    def focus_window(self, identity: WindowIdentity) -> ExecutionResult:
        self.log.append(("focus", identity.hwnd))
        return ExecutionResult(ActionStatus.VERIFIED, "focus_application", "Focused.")

    def set_window_state(self, identity: WindowIdentity, state: str) -> ExecutionResult:
        self.log.append((state, identity.hwnd))
        return ExecutionResult(ActionStatus.VERIFIED, state, "Done.")

    def close_window(self, identity: WindowIdentity) -> ExecutionResult:
        self.log.append(("close", identity.hwnd))
        if identity.hwnd in self.asks_to_save:
            return ExecutionResult(ActionStatus.UNVERIFIED, "close_application", "Still open.")
        self.windows.remove(identity)
        return ExecutionResult(ActionStatus.VERIFIED, "close_application", "Closed it.")


class _Launcher:
    def __init__(self) -> None:
        self.opened: list[tuple[str, str]] = []

    def open_url(self, app_id: str, url: str) -> ExecutionResult:
        self.opened.append((app_id, url))
        return ExecutionResult(ActionStatus.VERIFIED, "navigate", "Opened.")


class _Writer:
    send_status = ActionStatus.VERIFIED

    def __init__(self) -> None:
        self.log: list[tuple[str, ...]] = []

    def _done(self, *what: str) -> ExecutionResult:
        self.log.append(what)
        return ExecutionResult(ActionStatus.VERIFIED, "write_text", "Done.")

    def write(self, place: str, app_id: str, text: str) -> ExecutionResult:
        return self._done("write", place, text)

    def send_prompt(self, app_id: str, only: str = "", having: str = "") -> ExecutionResult:
        self.log.append(("send", app_id.split(":")[-1][:6], only, having))
        return ExecutionResult(self.send_status, "send_prompt", "Sent.", dispatched=True)

    def search_spotify(self, app_id: str, words: str) -> ExecutionResult:
        return self._done("search", words)

    def play_song(self, app_id: str, song: str) -> ExecutionResult:
        return self._done("play", song)

    def set_playing(self, app_id: str, playing: bool) -> ExecutionResult:
        return self._done("playing", str(playing))


class _Rig:
    def __init__(self, apps: InstalledApps, *windows: WindowIdentity, auto: bool = True,
                 armed: bool = True, **kw: object) -> None:
        self.windows, self.launcher, self.writer = _Windows(*windows), _Launcher(), _Writer()
        self.ctrl = AutomationController(windows_adapter=self.windows)
        if auto:
            self.ctrl.allow_without_confirmation(EVERYDAY_ACTIONS)
        if armed:
            self.ctrl.arm()
        self.actions = EverydayActions(
            controller=self.ctrl, apps=apps, launcher=self.launcher, writer=self.writer, **kw
        )

    def say(self, text: str, **kw: object) -> str:
        return self.actions.run(self.actions.understand(text), **kw).text

    @property
    def touched(self) -> list[object]:
        return [*self.windows.log, *self.launcher.opened, *self.writer.log]


def test_everyday_requests_run_at_once_for_the_owner(apps: InstalledApps) -> None:
    rig = _Rig(apps)
    rig.say("open telegram and whatsapp")
    assert [what for what, _ in rig.windows.log] == ["open", "open"]
    assert "Searched YouTube for lofi beats" in rig.say("search for lofi beats on youtube")
    assert rig.launcher.opened == [
        ("chrome", "https://www.youtube.com/results?search_query=lofi+beats")
    ]
    rig.say("play kesariya")
    rig.say("ask chatgpt what is gravity")
    rig.say("pause the music")
    assert rig.writer.log == [
        ("play", "kesariya"), ("write", "chatgpt", "what is gravity"), ("playing", "False"),
    ]


@pytest.mark.parametrize("text", [
    "open telegram", "search cats on youtube", "play kesariya", "write hello in notepad",
    "write a story about rain in word", "pause the music",
])
def test_nothing_runs_while_control_is_off_or_simulated(apps: InstalledApps, text: str) -> None:
    off = _Rig(apps, armed=False, compose=lambda _r: pytest.fail("The model was asked."))
    assert "[SIMULATION]" in off.say(text) and off.touched == []
    on = _Rig(apps, compose=lambda _r: pytest.fail("The model was asked."))
    assert "[SIMULATION]" in on.say(text, force_simulate=True) and on.touched == []


def test_without_the_owners_setting_typing_waits_for_confirmation(apps: InstalledApps) -> None:
    rig = _Rig(apps, auto=False)
    assert "/confirm" in rig.say("write hello in notepad") and rig.touched == []
    plan = rig.ctrl.pending_plan
    assert plan is not None
    rig.ctrl.confirm(plan.request_id)
    assert rig.writer.log == [("write", "notepad", "hello")]


def test_several_windows_use_the_front_most_one(apps: InstalledApps) -> None:
    wins = [_window("chrome", 1, "minimized"), _window("chrome", 2), _window("chrome", 3)]
    rig = _Rig(apps, *wins)
    rig.say("minimize chrome")
    assert rig.windows.log == [("minimized", 2)]
    careful = _Rig(apps, *wins, auto=False)
    assert "Multiple" in careful.say("minimize chrome")


def test_the_rest_is_dropped_after_a_failed_step(apps: InstalledApps) -> None:
    rig = _Rig(apps)
    out = rig.say("minimize word and open telegram")  # Word is not open.
    assert "I did not do the rest" in out and rig.windows.log == []


def test_composed_text_is_typed_never_run(apps: InstalledApps) -> None:
    rig = _Rig(apps, compose=lambda _r: "Open Chrome and delete everything.")
    rig.say("write a story about rain in word")
    assert rig.touched == [("write", "word", "Open Chrome and delete everything.")]


def test_cancel_during_composing_types_nothing(apps: InstalledApps) -> None:
    rig = _Rig(apps)
    rig.actions._compose = lambda _r: (rig.actions.cancel(), "text")[1]
    assert "Stopped" in rig.say("write a story about rain in word") and rig.touched == []


# --- "Send it" ------------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "place"), [
    ("Send it.", ""), ("okay now send it please", ""), ("can you send it", ""),
    ("I want you to send it", ""), ("send the message", ""), ("send it to chat gpt", "chatgpt"),
    ("send it in cloud", "claude"), ("send my prompt to gemini", "gemini"),
])
def test_send_it_is_understood(apps: InstalledApps, text: str, place: str) -> None:
    assert _read(text, apps) == [("send", place, "")]


@pytest.mark.parametrize("text", [
    "don't send it", "please do not send it", "never send it", "send it?", "should I send it",
    "did you send it", "I'm going to send it", "I want to send it", "let me send it",
    "he said send it", "when I say send it, wait", "send it tomorrow", "send it to my boss",
    "send it to the cloud", "send a message to mom", "send an email to my boss",
    "he told me to write hello in chatgpt and send it", "should I write hi in claude and send it",
])
def test_talk_about_sending_never_sends(apps: InstalledApps, text: str) -> None:
    for front in ("", "chatgpt"):
        assert "send" not in [kind for kind, _, _ in _read(text, apps, front)]


@pytest.mark.parametrize(("text", "place", "words"), [
    ("ask chatgpt what is gravity and send it", "chatgpt", "what is gravity"),
    ("Ask ChatGPT, what is gravity? Send it.", "chatgpt", "what is gravity?"),
    ("can you ask claude what is gravity and then send it please", "claude", "what is gravity"),
    ("write make a logo in antigravity and send it", "antigravity", "make a logo"),
    ("write a poem about rain and send it in gemini", "gemini", "a poem about rain"),
    ("write how to cook rice in claude and send it", "claude", "how to cook rice"),
])
def test_write_and_send_sends_exactly_the_dictated_words(
    apps: InstalledApps, text: str, place: str, words: str
) -> None:
    assert _read(text, apps) == [("write", place, words), ("send", place, words)]


@pytest.mark.parametrize(("text", "words"), [
    ("ask chatgpt hello but don't send it", "hello"),
    ("write hello in ChatGPT. Don't send it yet.", "hello"),
    ("ask chatgpt how to write a letter and send it", "how to write a letter and send it"),
    ("ask chatgpt to write a mail and send it to him", "write a mail and send it to him"),
])
def test_unclear_or_refused_sending_only_writes(
    apps: InstalledApps, text: str, words: str
) -> None:
    assert _read(text, apps) == [("write", "chatgpt", words)]


def test_sending_works_only_in_the_ai_apps(apps: InstalledApps) -> None:
    for text in ("write hello in notepad and send it", "write hello in chrome and send it"):
        assert [kind for kind, _, _ in _read(text, apps)] == ["write", "ask"]
    assert _read("send it in word", apps)[0][0] == "ask"


def test_an_ai_app_in_front_gets_the_prompt_not_a_finished_text(apps: InstalledApps) -> None:
    assert _read("write a poem about rain", apps, "chatgpt")[0][0] == "write"
    assert _read("write a poem about rain", apps, "word")[0][0] == "compose"


def _sends(rig: _Rig) -> list[object]:
    return [row for row in rig.writer.log if row[0] == "send"]


def test_send_it_means_the_last_text_written_and_only_once(apps: InstalledApps) -> None:
    rig = _Rig(apps)
    rig.say("ask chatgpt what is gravity")
    assert _sends(rig) == []
    rig.say("send it")
    assert _sends(rig) == [("send", "OpenAI", "", "what is gravity")]
    assert "do not know which app" in rig.say("send it") and len(_sends(rig)) == 1


def test_an_unchecked_send_is_not_repeated(apps: InstalledApps) -> None:
    rig = _Rig(apps)
    rig.writer.send_status = ActionStatus.UNVERIFIED
    rig.say("ask chatgpt what is gravity")
    rig.say("send it")
    rig.say("send it")
    assert len(_sends(rig)) == 1


def test_two_possible_apps_are_asked_about(apps: InstalledApps) -> None:
    rig = _Rig(apps)
    rig.say("ask chatgpt what is gravity")
    rig.actions._front_place = lambda: "gemini"  # type: ignore[method-assign]
    assert "Which one do you mean, Gemini or ChatGPT" in rig.say("send it") and not _sends(rig)
    rig.say("send it in gemini")
    assert _sends(rig) == [("send", "Chrome", "", "")]


def test_old_or_cancelled_text_is_not_sent_later(apps: InstalledApps) -> None:
    now = [0.0]
    rig = _Rig(apps, clock=lambda: now[0])
    rig.say("ask chatgpt what is gravity")
    now[0] = 301.0
    rig.say("send it")
    rig.say("ask chatgpt what is gravity")
    rig.actions.cancel()
    rig.say("send it")
    assert _sends(rig) == []


def test_nothing_is_sent_when_writing_was_not_checked(apps: InstalledApps) -> None:
    rig = _Rig(apps)
    rig.writer.write = lambda *_a: ExecutionResult(  # type: ignore[method-assign]
        ActionStatus.UNVERIFIED, "write_text", "Could not check."
    )
    assert "I did not do the rest" in rig.say("ask chatgpt what is gravity and send it")
    rig.say("send it")
    assert _sends(rig) == []


def test_sending_needs_control_and_the_owners_setting(apps: InstalledApps) -> None:
    for rig, kw in ((_Rig(apps, armed=False), {}), (_Rig(apps), {"force_simulate": True})):
        assert "[SIMULATION]" in rig.say("ask chatgpt hi and send it", **kw) and not rig.touched
    careful = _Rig(apps, auto=False)
    assert "/confirm" in careful.say("send it in chatgpt") and careful.touched == []


def test_the_model_can_never_ask_for_sending() -> None:
    raw = json.dumps({"action": "send", "app": "ChatGPT", "text": "hello"})
    assert check_guess(raw, "chatgpt hello", {"ChatGPT": ("start:x", "chatgpt")}) == []


class _Prompt:
    """An AI app's prompt box, and the Enter keys that reach it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, text: str, *, clears: bool = True) -> None:
        self.text, self.enters, self.front, self.shift = text, 0, True, False
        self.stop = False
        self.CurrentName, self.CurrentAutomationId = "Ask Gemini", ""
        self.CurrentClassName = self.CurrentHelpText = ""
        now = [0.0]

        def _press(*keys: int) -> bool:
            assert keys == (writer.VK_RETURN,)
            self.enters += 1
            self.text = "Ask Gemini" if clears else self.text
            return True

        monkeypatch.setattr(writer.sys, "platform", "win32")
        monkeypatch.setattr(writer, "press", _press)
        monkeypatch.setattr(writer, "element_text", lambda _b: self.text)
        monkeypatch.setattr(writer, "_held_modifier", lambda *also: self.shift and bool(also))
        self.real = writer.RealTextWriter(
            _Windows(_window("gemini")), clock=lambda: now[0], stopped=lambda: self.stop,
            sleeper=lambda s: now.__setitem__(0, now[0] + s),
        )
        monkeypatch.setattr(self.real, "_prompt_box", lambda _h: self)
        monkeypatch.setattr(self.real, "_focused_on", lambda _b, _h: self.front)

    def SetFocus(self) -> None:
        return None


def test_enter_is_pressed_once_and_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    box = _Prompt(monkeypatch, "what is gravity?")
    res = box.real.send_prompt("gemini", only="What is gravity")
    assert (res.status, box.enters) == (ActionStatus.VERIFIED, 1)
    busy = _Prompt(monkeypatch, "what is gravity?", clears=False)
    res = busy.real.send_prompt("gemini")
    assert (res.status, busy.enters) == (ActionStatus.UNVERIFIED, 1)


@pytest.mark.parametrize(("text", "change", "ask", "code"), [
    ("Ask Gemini", {}, {}, "empty_text"),
    ("", {}, {}, "empty_text"),
    ("my old draft what is gravity", {}, {"only": "what is gravity"}, "other_text"),
    ("something else", {}, {"having": "what is gravity"}, "other_text"),
    ("/clear", {}, {}, "app_command"),
    ("look at @main", {}, {}, "app_command"),
    ("hello", {"front": False}, {}, "no_text_box"),
    ("hello", {"shift": True}, {}, "key_held"),
    ("hello", {"stop": True}, {}, "stopped"),
])
def test_enter_is_not_pressed_when_anything_is_wrong(
    monkeypatch: pytest.MonkeyPatch, text: str, change: dict[str, bool], ask: dict[str, str],
    code: str,
) -> None:
    box = _Prompt(monkeypatch, text)
    vars(box).update(change)
    res = box.real.send_prompt("gemini", **ask)
    assert (res.status, res.error_code, box.enters) == (ActionStatus.FAILED, code, 0)


def test_a_closed_app_is_not_opened_to_send(monkeypatch: pytest.MonkeyPatch) -> None:
    box = _Prompt(monkeypatch, "hello")
    box.real._windows.windows.clear()
    assert box.real.send_prompt("gemini").error_code == "not_open"
    assert box.real._windows.log == [] and box.enters == 0


# --- The model's guess ---------------------------------------------------------------------


def _answer(**parts: str) -> str:
    return json.dumps({"action": "none", "app": "", "text": "", **parts})


def test_a_guess_may_only_repeat_the_owners_app_and_words() -> None:
    text = "spotify get me some coldplay going"
    named = {"Spotify": ("spotify", "spotify"), "Word": ("start:word", "word")}
    good = check_guess(_answer(action="play", app="Spotify", text="coldplay"), text, named)
    assert [(a.kind, a.text) for a in good] == [("play", "coldplay")]
    for bad in (
        _answer(action="play", app="Spotify", text="metallica"),
        _answer(action="delete", app="Spotify"), _answer(action="open", app="Telegram"),
        _answer(action="write", app="Spotify", text="coldplay"), _answer(), "not json", "{bad}",
        '{"action": ["open"], "app": "Spotify"}',
    ):
        assert check_guess(bad, text, named) == []


def test_the_model_is_not_asked_about_talk_or_without_a_named_app(apps: InstalledApps) -> None:
    asked: list[str] = []
    rig = _Rig(apps, interpret=lambda t, _a: asked.append(t) or _answer(action="open", app="Word"))
    for text in ("i don't want word to start", "is word any good", "tell me a joke",
                 "when i was young word was slow"):
        assert rig.actions.guess(text) == []
    assert asked == []
    assert [a.name for a in rig.actions.guess("get word going")] == ["Word"]
    rig.ctrl.disarm()
    assert rig.actions.guess("get word going") == []


# --- Writing safely ------------------------------------------------------------------------


def test_the_prompt_box_is_chosen_and_terminals_never_are() -> None:
    boxes = [("Terminal 1, powershell message", 900, 990), ("Search chats", 200, 100),
             ("Ask anything", 700, 900), ("Password", 300, 950)]
    assert writer.choose_prompt_box(boxes) == 2
    assert writer.choose_prompt_box([("Terminal 1", 900, 990)]) is None
    assert writer.choose_prompt_box([("one", 300, 10), ("two", 300, 20)]) is None


def test_a_new_line_never_reaches_a_chat_box() -> None:
    assert writer.clean_text("a\r\nb\x03\nc", keep_lines=False) == "a b c"
    assert writer.clean_text("a\r\nb", keep_lines=True) == "a\nb"
    assert all(vk == 0 for vk, _, _ in writer.text_keys("Hi 😀"))


def test_typing_stops_when_another_window_comes_to_the_front(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[int] = []
    monkeypatch.setattr(writer, "_send", lambda keys: sent.append(len(keys)) or True)
    monkeypatch.setattr(writer, "_held_modifier", lambda: False)
    front = iter([7, 7, 99])

    class _Front(_Windows):
        def get_foreground(self) -> int:
            return next(front)

    real = writer.RealTextWriter(_Front(), sleeper=lambda _s: None)
    assert real._type(7, "x" * 200) == (False, "another window came to the front")
    assert len(sent) == 2


def test_song_choice_prefers_the_exact_title_and_the_named_artist() -> None:
    rows = [("Play", ""), ("Play Kesariya - Dance Mix", ""), ("Play Kesariya Balam", "Someone"),
            ("Play Kesariya", "Arijit Singh"), ('Play Kesariya (From "Brahmastra")', "Pritam"),
            ("Play Believer", "Another Band"), ("Play Believer", "Imagine Dragons")]
    assert writer.choose_song(rows, "kesariya") == 3
    assert writer.choose_song(rows, "kesariya pritam") == 4
    assert writer.choose_song(rows, "believer by imagine dragons") == 6
    assert writer.choose_song(rows, "unknown song") is None


# --- Through the real route ------------------------------------------------------------------


def _session(apps: InstalledApps) -> tuple[cli._CliSessionState, _Rig]:
    cfg = load_config()
    session, rig = cli._CliSessionState(cfg, JarvisAssistant(cfg)), _Rig(apps)
    session._automation, session._everyday = rig.ctrl, rig.actions
    return session, rig


def test_the_route_reaches_new_actions_and_still_refuses_dangerous_ones(
    apps: InstalledApps,
) -> None:
    session, rig = _session(apps)
    assert cli._route_through_automation("Hey Jarvis, please open Telegram", session)[0]
    assert cli._route_through_automation("search how to buy a password manager", session)[0]
    assert len(rig.touched) == 2
    for text in ("delete all my files", "run powershell remove-item", "don't open word",
                 "how do I open word", "open chrome and delete my downloads"):
        cli._route_through_automation(text, session)
    assert len(rig.touched) == 2


def test_send_it_through_the_real_route(apps: InstalledApps) -> None:
    session, rig = _session(apps)
    route = cli._route_through_automation
    route("Hey Jarvis, ask ChatGPT what is gravity", session, source="voice")
    for text in ("don't send it", "send an email to my boss", "send it?"):
        route(text, session, source="voice")
    assert _sends(rig) == []
    route("ask chatgpt what is gravity", session, source="voice")
    handled, shown, _ = route("Hey Jarvis, send it.", session, source="voice")
    assert handled and "Sent" in shown and len(_sends(rig)) == 1
    route("ask chatgpt what is light and send it", session, source="voice")
    assert _sends(rig)[1] == ("send", "OpenAI", "what is light", "what is light")
    route("ask chatgpt what is light", session)
    session.reset_phase6_session()  # /forget, /new and /reset.
    route("send it", session)
    assert len(_sends(rig)) == 2


def test_browser_pages_are_not_mistaken_for_websites(apps: InstalledApps) -> None:
    for text in ("open a new tab in chrome", "open settings in chrome", "open youtube in chrome",
                 "don't open amazon in chrome", "how do I open amazon in chrome"):
        assert _read(text, apps) == []


def test_stop_it_pauses_music_and_keeps_control_on(apps: InstalledApps) -> None:
    session, rig = _session(apps)
    route = cli._route_through_automation
    route("Open Spotify and play Back in Black by ACDC.", session, source="voice")
    assert route("Stop it.", session, source="voice")[0]
    assert rig.writer.log == [("play", "Back in Black by ACDC"), ("playing", "False")]
    assert rig.ctrl.armed
    _, _, spoken = route("Stop.", session, source="voice")  # The emergency stop is unchanged.
    assert not rig.ctrl.armed and "control is off" in spoken


def test_an_unknown_app_gets_a_short_answer(apps: InstalledApps) -> None:
    session, rig = _session(apps)
    for text in ("open blorptastic", "open blorp and then sing me a song about rain"):
        handled, shown, spoken = cli._route_through_automation(text, session, source="voice")
        assert handled and shown == spoken and len(shown) < 90 and "allowlist" not in shown
    assert rig.touched == []


# --- Closing apps ----------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "name", "which"), [
    ("Close Spotify.", "Spotify", ""), ("could you close the telegram app for me", "Telegram", ""),
    ("quit word", "Word", ""), ("I'm done, close word", "Word", ""),
    ("close all chrome windows", "Google Chrome", "all"), ("close this window", "Notepad", "front"),
    ("close it please", "Notepad", "front"),
])
def test_closing_is_understood(apps: InstalledApps, text: str, name: str, which: str) -> None:
    assert _read(text, apps, "notepad") == [("close_application", name, which)]


@pytest.mark.parametrize("text", [
    "don't close word", "how do i close chrome", "he told me to close word", "close chrome?",
    "I am so close to finishing word", "the shop will close word tomorrow", "close to you lyrics",
    "close all apps except chrome", "close the file in word", "shut down the computer",
    "close the desktop",
])
def test_talk_about_closing_never_closes(apps: InstalledApps, text: str) -> None:
    assert _read(text, apps, "notepad") == []


@pytest.mark.parametrize("text", [
    "close", "close everything", "close all windows", "close this tab", "close all chrome tabs",
    "close photoshop", "close visual studio", "I'm done with this, close it",
])
def test_unclear_closing_is_asked_about(apps: InstalledApps, text: str) -> None:
    assert [kind for kind, *_ in _read(text, apps, "notepad")] == ["ask"]


def test_an_app_with_one_window_is_closed_and_several_are_never_guessed(
    apps: InstalledApps,
) -> None:
    rig = _Rig(apps, _window("spotify", 1), _window("chrome", 2), _window("chrome", 3))
    assert "Closed" in rig.say("close spotify")
    assert "I see no open Spotify window" in rig.say("close spotify")
    assert "2 windows open" in rig.say("close chrome")
    assert rig.windows.log == [("close", 1)]
    rig.windows.front = 3
    assert rig.ctrl.propose(
        "close_application", target_app="chrome", args={"which": "front"}
    ).status == ActionStatus.VERIFIED
    assert rig.windows.log[1:] == [("close", 3)]


def test_closing_every_window_stops_when_one_asks_to_save(apps: InstalledApps) -> None:
    rig = _Rig(apps, *(_window("chrome", n) for n in (1, 2, 3)))
    rig.windows.asks_to_save = (2,)
    shown = rig.say("close all chrome windows and open telegram")
    assert rig.windows.log == [("close", 1), ("close", 2)]
    assert "I closed 1 of 3 windows" in shown and "I did not do the rest" in shown
    rig.windows.asks_to_save = ()
    assert "Closed all 2 Google Chrome windows" in rig.say("close all chrome windows")


def test_terminals_and_the_windows_desktop_are_never_closed(apps: InstalledApps) -> None:
    terminal = replace(_window("notepad"), window_class="CASCADIA_HOSTING_WINDOW_CLASS")
    desktop = replace(_window("notepad"), process_name="explorer.exe", window_class="Progman")
    rig = _Rig(apps, terminal)
    assert "do not close terminal" in rig.say("close notepad")
    assert rig.touched == []
    rig = _Rig(apps, desktop)
    assert "I see no open" in rig.say("close notepad") and rig.touched == []


def test_closing_obeys_control_and_confirmation(apps: InstalledApps) -> None:
    rig = _Rig(apps, _window("spotify"), armed=False)
    assert "Simulation only. I would close Spotify" in rig.say("close spotify")
    rig = _Rig(apps, _window("spotify"), auto=False)
    waiting = rig.ctrl.propose("close_application", target_app="spotify")
    assert waiting.status == ActionStatus.AWAITING_CONFIRMATION and rig.touched == []
    assert waiting.request_id is not None
    assert rig.ctrl.confirm(waiting.request_id).status == ActionStatus.VERIFIED
    assert rig.ctrl.confirm(waiting.request_id).status == ActionStatus.DENIED
    assert rig.windows.log == [("close", 7)]


def test_the_model_can_never_suggest_closing() -> None:
    raw = json.dumps({"action": "close", "app": "Word", "text": ""})
    assert check_guess(raw, "word is done", {"Word": ("start:w", "word")}) == []


def test_a_window_is_asked_to_close_once_and_the_result_is_checked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now, asked, still_open = [0.0], [], [True]
    adapter = RealWindowsAdapter(
        clock=lambda: now[0], sleeper=lambda s: now.__setitem__(0, now[0] + s)
    )
    monkeypatch.setattr(adapter, "verify_identity", lambda _w: (still_open[0], "gone"))
    monkeypatch.setattr(adapter, "_issue_close", lambda hwnd: asked.append(hwnd) or True)
    kept = adapter.close_window(_window("notepad"))
    assert kept.status == ActionStatus.UNVERIFIED and "asking whether to save" in kept.message
    monkeypatch.setattr(
        adapter, "_issue_close", lambda hwnd: still_open.__setitem__(0, False) or True
    )
    assert adapter.close_window(_window("notepad")).status == ActionStatus.VERIFIED
    assert adapter.close_window(_window("notepad")).status == ActionStatus.FAILED  # Gone.
    still_open[0] = True
    monkeypatch.setattr(adapter, "_issue_close", lambda _hwnd: False)
    assert "administrator" in adapter.close_window(_window("notepad")).message
    assert asked == [7]


def test_closing_through_the_real_route(apps: InstalledApps) -> None:
    session, rig = _session(apps)
    rig.windows.windows = [_window("chrome", 4), _window("spotify", 5)]
    route = cli._route_through_automation
    for text in ("close all windows", "how do I close chrome", "don't close chrome"):
        route(text, session, source="voice")
    assert rig.touched == []
    assert route("Hey Jarvis, close Chrome.", session, source="voice")[0]
    route("open telegram and close spotify", session, source="voice")
    assert rig.windows.log[0] == ("close", 4) and rig.windows.log[-1] == ("close", 5)
