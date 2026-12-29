"""Reminders, lists, pages, media, screen, lookups, dictation and messages (offline)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from hands_free_fakes import SILENCE, SPEECH, FakeClock
from hands_free_fakes import Rig as VoiceRig
from jarvis.automation.apps import InstalledApps
from jarvis.automation.audio import AudioEndpointState
from jarvis.automation.controller import EVERYDAY_ACTIONS
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import CalendarConfig, OnlineConfig, load_config
from jarvis.interfaces import cli
from jarvis.online import news, weather
from jarvis.planning.requests import EverydayRequests
from test_everyday import ROWS, _Rig, _window

NOW = datetime(2026, 12, 29, 14, 30)  # A Tuesday.


class _Desktop:
    """Remembers what it was asked to do."""

    level = 50

    def __init__(self) -> None:
        self.log: list[tuple[Any, ...]] = []
        self.text = "Photosynthesis happens in the chloroplast of a plant cell."

    def __getattr__(self, name: str) -> Any:
        def _call(*args: Any) -> ExecutionResult:
            self.log.append((name, *(getattr(a, "app_id", a) for a in args)))
            return ExecutionResult(ActionStatus.VERIFIED, name, f"{name} done.", dispatched=True)

        return _call

    def brightness(self) -> int:
        return self.level

    def page_text(self, win: Any) -> str:
        return self.text

    def selected_text(self, win: Any) -> str:
        return ""

    document_text = page_text


class _Messenger:
    def __init__(self) -> None:
        self.log: list[tuple[str, ...]] = []
        self.status = ActionStatus.VERIFIED

    def _done(self, what: str, contact: str, text: str) -> ExecutionResult:
        self.log.append((what, contact, text))
        return ExecutionResult(self.status, what, f"{what} {contact}", dispatched=True)

    def write(self, app_id: str, contact: str, text: str) -> ExecutionResult:
        return self._done("write", contact, text)

    def send(self, app_id: str, contact: str, text: str) -> ExecutionResult:
        return self._done("send", contact, text)


class _Audio:
    def __init__(self) -> None:
        self.level, self.muted = 20, True

    def get_state(self) -> tuple[AudioEndpointState, str]:
        return AudioEndpointState("dev", self.level, self.muted), ""

    def set_mute(self, _id: str, muted: bool) -> tuple[bool, Any, str]:
        self.muted = muted
        return True, self.get_state()[0], ""

    def set_volume(self, _id: str, level: int) -> tuple[bool, Any, str]:
        self.level = level
        return True, self.get_state()[0], ""


class Bench:
    """A whole session with stand-ins for everything outside JARVIS."""

    def __init__(self, tmp: Path, *windows: Any, front: int | None = None, armed: bool = True,
                 auto: bool = True, **sections: Any) -> None:
        found = InstalledApps(reader=lambda: ROWS)
        found.names()
        config = replace(load_config(), **sections) if sections else load_config()
        self.session = cli._CliSessionState(config, JarvisAssistant(config))
        self.rig = _Rig(found, *windows, armed=armed, auto=auto)
        self.rig.windows.front = front
        self.rig.windows.front_window = lambda: next(
            (w for w in self.rig.windows.windows if w.hwnd == self.rig.windows.front), None
        )
        self.session._automation, self.session._everyday = self.rig.ctrl, self.rig.actions
        self.now, self.clock = [NOW], FakeClock()
        self.desktop, self.messenger = _Desktop(), _Messenger()
        self.requests = self.session._requests = EverydayRequests(
            self.session, desktop=self.desktop, messenger=self.messenger,
            now=lambda: self.now[0], clock=self.clock,
        )
        self.requests.clock.start = lambda: None  # The tests move the clock themselves.
        self.said: list[str] = []
        self.session.say = self.said.append  # type: ignore[method-assign]

    def ask(self, text: str, **kw: Any) -> str:
        handled, shown, _ = cli._route_through_automation(text, self.session, **kw)
        return shown if handled else ""

    def saved(self) -> dict[str, Any]:
        return self.requests.store.read(lambda d: json.loads(json.dumps(d)))


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    return Bench(tmp_path)


CHROME, WORD, PAD = _window("chrome", 1), None, _window("notepad", 3)


# --- Reminders and alarms ------------------------------


def test_a_reminder_is_saved_said_back_and_announced_once(bench: Bench) -> None:
    assert "6 pm" in bench.ask("Hey Jarvis, remind me at 6 pm to call my mom")
    assert "call your mom" in bench.ask("what are my reminders")
    bench.now[0] = NOW.replace(hour=18, minute=0)
    bench.requests.clock.check()
    bench.requests.clock.check()
    assert bench.said == ["Reminder, sir: call my mom."]
    assert bench.ask("what are my reminders") == "You have no reminders or alarms."


def test_a_missing_time_is_asked_for_and_other_talk_is_not_taken_as_one(bench: Bench) -> None:
    assert "When" in bench.ask("remind me to buy milk")
    assert "5 pm" in bench.ask("at 5 pm")
    assert bench.saved()["reminders"][0]["text"] == "buy milk"
    bench.ask("remind me to buy eggs")
    assert bench.ask("volume 30")  # Something else: the open question is dropped.
    bench.ask("at 5 pm")
    assert len(bench.saved()["reminders"]) == 1


def test_an_alarm_rings_until_stop_and_that_stop_does_not_switch_control_off(
    bench: Bench,
) -> None:
    bench.ask("wake me at 7")
    bench.now[0] = datetime(2026, 12, 30, 7, 0)
    bench.requests.clock.check()
    bench.now[0] += timedelta(seconds=41)
    bench.requests.clock.check()
    assert len(bench.said) == 2 and "wake up" in bench.said[0]
    assert bench.ask("stop") == "The alarm is off."
    assert bench.rig.ctrl.armed
    bench.now[0] += timedelta(minutes=5)
    bench.requests.clock.check()
    assert len(bench.said) == 2
    assert "Stopped" in bench.ask("stop") and not bench.rig.ctrl.armed


def test_missed_reminders_are_told_later_and_locked_windows_hear_nothing(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("jarvis.runtime.manager._soft_beep", lambda: None)
    bench.ask("remind me at 3 pm to call the bank")
    bench.now[0] = NOW.replace(hour=20)
    bench.session.quiet = True
    bench.requests.clock.check()
    assert bench.said == []
    bench.session.quiet = False
    bench.requests.back_from_lock()
    assert "While I was away" in bench.said[0] and "3 pm" in bench.said[0]


def test_cancelling_reminders_never_guesses(bench: Bench) -> None:
    bench.ask("remind me at 6 pm to call mom")
    bench.ask("remind me at 7 pm to call dad")
    assert "2 reminders match" in bench.ask("cancel the reminder")
    assert "no reminder like that" in bench.ask("cancel the 9 pm reminder")
    bench.ask("cancel the 6 pm reminder")
    assert [r["text"] for r in bench.saved()["reminders"]] == ["call dad"]
    bench.ask("delete all reminders")
    assert bench.saved()["reminders"] == []


# --- List, facts, shortcuts ------------------------------


def test_the_list(bench: Bench) -> None:
    bench.ask("add milk and brown bread to my shopping list")
    bench.ask("remember to buy a charger")
    assert "Which one" not in bench.ask("remove milk from my list")
    assert [r["text"] for r in bench.saved()["todo"]] == ["brown bread", "buy a charger"]
    assert "not on your list" in bench.ask("remove cheese from my list")
    assert "brown bread" in bench.ask("read my list")


@pytest.mark.parametrize("text", ["clear my list", "forget everything", "/saved"])
def test_erasing_everything_needs_a_typed_confirmation(bench: Bench, text: str) -> None:
    bench.ask("add milk to my list")
    bench.ask("remember that my exam is on Friday")
    before = bench.saved()
    shown = bench.requests.erase_everything() if text == "/saved" else bench.ask(
        text, source="voice")
    assert "/confirm" in shown and bench.saved() == before
    plan = bench.rig.ctrl.pending_plan
    assert plan.action == "erase_personal" and "erase_personal" not in EVERYDAY_ACTIONS
    bench.rig.ctrl.confirm(plan.request_id)
    assert bench.saved() != before


def test_facts_are_found_again_and_secrets_are_refused(bench: Bench) -> None:
    bench.ask("remember that my exam is on Friday")
    bench.now[0] += timedelta(days=1)
    assert bench.ask("when is my exam?") == "You told me yesterday: your exam is on Friday."
    assert bench.ask("when is my wedding?") == ""
    assert "do not keep passwords" in bench.ask("remember that my password is tiger123")
    assert len(bench.saved()["facts"]) == 1
    bench.ask("forget about my exam")
    assert bench.saved()["facts"] == []


def test_an_own_shortcut_runs_only_harmless_steps(bench: Bench) -> None:
    assert "study time" in bench.ask("when I say study time, open Word and Notepad")
    bench.ask("study time")
    assert [w[0] for w in bench.rig.windows.log] == ["open", "open"]
    for bad in ("when I say bye bye, close everything", "when I say go, send it",
                "when I say hello there, lock the laptop",
                "when I say volume up, open Word", "when I say x y, delete my files"):
        bench.ask(bad)
    assert list(bench.saved()["shortcuts"]) == ["study time"]


def test_a_shortcut_edited_in_the_file_is_checked_again(bench: Bench) -> None:
    bench.requests.store.change(lambda d: d["shortcuts"].update({"party": "close Chrome"}))
    assert "cannot do" in bench.ask("party")
    assert bench.rig.windows.log == []


def test_saved_items_survive_a_restart_and_a_damaged_file_is_kept(bench: Bench) -> None:
    from jarvis.personal.store import PersonalStore

    bench.ask("add milk to my list")
    path = bench.requests.store.path
    assert PersonalStore(path).read(lambda d: d["todo"][0]["text"]) == "milk"
    path.write_text("{ broken", encoding="utf-8")
    fresh = PersonalStore(path)
    assert fresh.read(lambda d: d["todo"]) == [] and "kept the file" in fresh.problem
    assert any("damaged" in p.name for p in path.parent.iterdir())


# --- Volume, brightness, pages, media, windows ------------------------------


def test_exact_volume_and_brightness(bench: Bench) -> None:
    audio = bench.rig.ctrl._audio = _Audio()
    assert "40%" in bench.ask("set the volume to forty percent")
    assert (audio.level, audio.muted) == (40, False)
    bench.ask("make the screen darker")
    bench.ask("set brightness to 80")
    assert bench.desktop.log == [("set_brightness", 30), ("set_brightness", 80)]


@pytest.mark.parametrize(("text", "call"), [
    ("scroll down", ("scroll", "chrome", "down")),
    ("go to the bottom of the page", ("scroll", "chrome", "bottom")),
    ("go back", ("page_button", "chrome", "back")),
    ("refresh the page", ("page_button", "chrome", "refresh")),
    ("close this tab", ("close_tab", "chrome")),
    ("reopen the closed tab", ("reopen_tab", "chrome")),
    ("play the first video", ("play_video", "chrome", 1)),
    ("pause the video", ("set_video", "chrome", False)),
    ("next song", ("change_song", 1, None)),
    ("take a screenshot", ("screenshot",)),
    ("lock the laptop", ("lock",)),
    ("neeche scroll karo", ("scroll", "chrome", "down")),
    ("agla gaana", ("change_song", 1, None)),
])
def test_a_request_reaches_the_window_in_front(
    tmp_path: Path, text: str, call: tuple[Any, ...]
) -> None:
    bench = Bench(tmp_path, _window("chrome", 1), _window("notepad", 3), front=1)
    assert bench.ask(text, source="voice")
    assert bench.desktop.log[0][: len(call)] == call


def test_the_gmail_tab_is_looked_for_but_numbers_keep_their_old_meaning(tmp_path: Path) -> None:
    bench = Bench(tmp_path, _window("chrome", 1), front=1)
    bench.ask("switch to the Gmail tab")
    assert bench.desktop.log[0][0] == "switch_tab" and bench.desktop.log[0][-1] == "Gmail"
    bench.ask("switch to the third tab")
    assert len(bench.desktop.log) == 1


def test_a_tab_is_closed_only_in_front_and_never_guessed(tmp_path: Path) -> None:
    bench = Bench(tmp_path, _window("chrome", 1), _window("notepad", 3), front=3)
    assert "to the front" in bench.ask("close this tab")
    assert bench.desktop.log == []


@pytest.mark.parametrize("text", [
    "don't lock the laptop", "never close this tab", "lock the laptop?", "how do I lock my laptop",
    "do not take a screenshot", "she said scroll down", "laptop band karo", "Chrome mat kholo",
])
def test_negations_and_questions_do_nothing(tmp_path: Path, text: str) -> None:
    bench = Bench(tmp_path, _window("chrome", 1), front=1)
    bench.ask(text, source="voice")
    assert bench.desktop.log == [] and bench.rig.touched == []


@pytest.mark.parametrize("text", [
    "lock the laptop", "close this tab", "take a screenshot", "write to Mom on WhatsApp: hello",
    "add milk to my list", "set brightness to 10", "copy that", "next song",
])
def test_nothing_happens_while_control_is_off(tmp_path: Path, text: str) -> None:
    bench = Bench(tmp_path, _window("chrome", 1), front=1, armed=False)
    bench.ask(text)
    assert bench.desktop.log == [] and bench.messenger.log == []
    assert bench.saved()["todo"] == []


def test_two_apps_side_by_side(tmp_path: Path) -> None:
    bench = Bench(tmp_path, _window("chrome", 1), _window("notepad", 3), front=1)
    bench.ask("put Chrome on the left and Notepad on the right")
    assert bench.desktop.log == [("arrange", "chrome", "left"), ("arrange", "notepad", "right")]
    assert "two different" in bench.ask("put Chrome and Chrome side by side")


def test_copy_save_and_undo_go_to_the_document_in_front(tmp_path: Path) -> None:
    bench = Bench(tmp_path, _window("chrome", 1), _window("notepad", 3), front=3)
    bench.ask("save this")
    bench.ask("undo that")
    assert bench.desktop.log == [("edit", "notepad", "save"), ("edit", "notepad", "undo")]
    bench.rig.windows.front = 1
    assert "Word or Notepad" in bench.ask("paste that")
    assert "undo in this session" in bench.ask("undo that")  # The older meaning: file changes.
    bench.ask("copy that")
    assert bench.desktop.log[2:] == [("edit", "chrome", "copy")]


# --- WhatsApp ------------------------------


def test_a_message_is_written_first_and_sent_only_on_send_it(bench: Bench) -> None:
    bench.ask("write to mom on WhatsApp: I will be late and send it")
    assert bench.messenger.log == [("write", "Mom", "I will be late")]
    bench.ask("send it")
    assert bench.messenger.log[1:] == [("send", "Mom", "I will be late")]
    bench.ask("send it")
    assert len(bench.messenger.log) == 2 and bench.rig.writer.log == []


def test_a_message_is_not_sent_late_to_someone_else_or_when_unclear(tmp_path: Path) -> None:
    bench = Bench(tmp_path)
    bench.ask("write to Mom on WhatsApp: hello")
    assert "is for Mom" in bench.ask("send the message to Rahul")
    bench.clock.now += 301
    assert "no WhatsApp message" in bench.ask("send it on WhatsApp")
    bench.ask("write to Mom on WhatsApp: hello again")
    bench.rig.actions._unsent = ("claude", "text", 0.0)
    assert "Nothing was sent" in bench.ask("send it")
    bench.ask("cancel")
    bench.ask("send it on WhatsApp")
    assert [row[0] for row in bench.messenger.log] == ["write", "write"]


def test_an_unchecked_message_cannot_be_sent(bench: Bench) -> None:
    bench.messenger.status = ActionStatus.UNVERIFIED
    bench.ask("write to Mom on WhatsApp: hello")
    bench.ask("send it on WhatsApp")
    assert len(bench.messenger.log) == 1


# --- Lookups ------------------------------


def test_weather_and_news_send_only_the_place_or_topic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = Bench(tmp_path, online=OnlineConfig(enabled=True))
    asked: list[tuple[Any, ...]] = []
    monkeypatch.setattr(weather, "weather", lambda place, *, tomorrow=False: asked.append(
        (place, tomorrow)) or "Sunny.")
    monkeypatch.setattr(news, "headlines", lambda topic: asked.append((topic,)) or ["One", "Two"])
    assert "Which city" in bench.ask("what is the weather")
    bench.ask("my city is Pune")
    bench.ask("what is the weather")
    bench.ask("will it rain in Mumbai tomorrow?")
    bench.ask("Delhi ka mausam kaisa hai")
    bench.ask("tell me the news about cricket")
    assert asked == [("Pune", False), ("mumbai", True), ("delhi", False), ("cricket",)]
    assert bench.ask("what is the temperature of the sun") == ""


def test_lookups_are_off_unless_the_settings_allow_them(tmp_path: Path) -> None:
    bench = Bench(tmp_path, online=OnlineConfig())
    assert "switched off" in bench.ask("news")


def test_my_day_joins_calendar_and_reminders(tmp_path: Path) -> None:
    ics = tmp_path / "mine.ics"
    ics.write_text(
        "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:1\r\nDTSTART:20261201T170000\r\n"
        "RRULE:FREQ=WEEKLY;BYDAY=TU\r\nSUMMARY:Physics\\, lab\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n",
        encoding="utf-8",
    )
    bench = Bench(tmp_path, calendar=CalendarConfig(source=str(ics)))
    bench.ask("remind me at 4 pm to call mom")
    shown = bench.ask("what do I have today?")
    assert shown.index("call mom") < shown.index("Physics, lab")
    assert "nothing tomorrow" in bench.ask("what do I have tomorrow")
    assert str(ics) not in json.dumps(bench.session.config.to_safe_dict())


# --- Reading, quiz, dictation, repeating ------------------------------


def test_the_open_page_is_summarized_on_this_laptop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = Bench(tmp_path, _window("chrome", 1), front=1)
    seen: list[str] = []
    monkeypatch.setattr(
        bench.session.assistant, "summarize_untrusted", lambda p: seen.append(p) or "Plants."
    )
    assert "Plants." in bench.ask("summarize this page")
    assert "chloroplast" in seen[0] and "UNTRUSTED" in seen[0]
    bench.desktop.text = ""
    assert "could not read" in bench.ask("summarize this page")


def test_a_quiz_from_the_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bench = Bench(tmp_path, _window("chrome", 1), front=1)
    monkeypatch.setattr(bench.session.assistant, "make_quiz", lambda text, n: [
        ("Where does photosynthesis happen?", "In the chloroplast"), ("What is ATP?", "Energy")])
    assert "Question 1 of 2" in bench.ask("ask me 2 questions from this page")
    assert "Good." in bench.ask("the chloroplast I think")
    done = bench.ask("I don't know")
    assert "Energy" in done and "1 of 2" in done
    assert bench.requests.quiz is None


def test_notes_for_a_quiz_must_be_in_an_approved_folder(bench: Bench) -> None:
    assert "/grant" in bench.ask("ask me 5 questions from my biology notes")


def test_dictation_writes_each_part_and_a_plain_stop_still_stops(tmp_path: Path) -> None:
    bench = Bench(tmp_path, _window("notepad", 3), front=3)
    assert "needs your voice" in bench.ask("start dictation in Notepad")
    bench.ask("start dictation in Notepad", source="voice")
    bench.ask("Open Chrome is what I said.", source="voice")
    bench.ask("Then new line it rained.", source="voice")
    assert bench.rig.writer.log == [
        ("write", "notepad", "Open Chrome is what I said."),
        ("write", "notepad", " Then\nit rained."),
    ]
    assert bench.ask("stop dictation", source="voice") == "Dictation is off."
    bench.ask("start dictation in Notepad", source="voice")
    assert "Stopped" in bench.ask("stop", source="voice")
    assert bench.requests.dictating == "" and not bench.rig.ctrl.armed


def test_repeat_and_abilities(bench: Bench) -> None:
    assert "not said anything" in bench.ask("repeat that")
    bench.session.remember_said("It is 5 pm.")
    assert bench.ask("say that again") == "It is 5 pm."
    assert "reminders" in bench.ask("what can you do?")


# --- In the hands-free runtime ------------------------------


def test_spoken_dictation_keeps_listening_and_stays_silent() -> None:
    rig = VoiceRig().start()
    parts: list[str] = []
    requests = rig.session.get_requests()
    rig.session.get_everyday().write_words = lambda a, source: parts.append(a.text) or (
        ExecutionResult(ActionStatus.VERIFIED, "write_text", "Done."))
    rig.wake_and_ask("Hey Jarvis, what time is it?")
    requests.dictating = "word"
    before = len(rig.voice.said)
    rig.ask("That's all")  # Words of the letter, not the end of the conversation.
    rig.stt.texts += ["A long first part", "and its end."]
    rig.hear((SILENCE, 500), (SPEECH, 14_000), (SILENCE, 900))
    assert parts == ["That's all", " A long first part", " and its end."]
    assert len(rig.voice.said) == before
    rig.hear((SILENCE, 31_000))
    assert not requests.dictating and "Dictation is off." in rig.voice.said


def test_hindi_words_for_the_wake_phrase_are_accepted() -> None:
    from jarvis.runtime.phrases import strip_wake_phrase

    assert strip_wake_phrase("हे जार्विस, क्रोम खोलो") == (True, "क्रोम खोलो")
    assert not strip_wake_phrase("क्रोम खोलो")[0]
