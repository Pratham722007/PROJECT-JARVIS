"""Time reading, lookups, tab names, pictures, Hindi and the small model (offline)."""

from __future__ import annotations

import json
import zlib
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from jarvis.ai.base import ChatMessage
from jarvis.automation import desktop, writer
from jarvis.automation.results import ActionStatus
from jarvis.automation.whatsapp import RealWhatsApp, is_chat_with
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import load_config
from jarvis.core.exceptions import InsufficientMemoryError
from jarvis.core.types import ChatResponse
from jarvis.diagnostics.resources import MemorySnapshot, MemoryStatus
from jarvis.online import calendar, fetch, news, weather
from jarvis.personal.when import take_when
from jarvis.planning.hindi import to_english
from jarvis.skills.quiz import Quiz, parse_quiz

NOW = datetime(2026, 12, 29, 14, 30)


@pytest.mark.parametrize(("text", "due", "left"), [
    ("at 6 pm to call mom", "2026-12-29 18:00", "to call mom"),
    ("to call mom at 6", "2026-12-29 18:00", "to call mom"),
    ("at 2 to rest", "2026-12-30 14:00", "to rest"),
    ("tomorrow at 9 to pay", "2026-12-30 09:00", "to pay"),
    ("in 10 minutes to stretch", "2026-12-29 14:40", "to stretch"),
])
def test_times(text: str, due: str, left: str) -> None:
    when, rest = take_when(text, NOW)
    assert when is not None and f"{when.due:%Y-%m-%d %H:%M}" == due and rest.strip() == left


# --- Internet ------------------------------


def test_only_listed_https_addresses_are_ever_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(fetch, "_open", lambda url, hosts: opened.append(url) or b"ok")
    for bad in ("http://news.google.com/rss", "https://evil.example/rss", "file:///c:/x",
                "https://news.google.com.evil.example/", "https://a@news.google.com/",
                "https://news.google.com:8443/"):
        with pytest.raises(fetch.LookupFailed):
            fetch.fetch(bad, fetch.NEWS_HOSTS)
    assert opened == [] and fetch.fetch("https://news.google.com/rss", fetch.NEWS_HOSTS) == "ok"


def test_a_failed_lookup_never_shows_the_address(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail(url: str, hosts: object) -> bytes:
        raise OSError(url)

    monkeypatch.setattr(fetch, "_open", _fail)
    with pytest.raises(fetch.LookupFailed) as err:
        fetch.fetch("https://calendar.google.com/private-abc", fetch.CALENDAR_HOSTS)
    assert "private" not in str(err.value)


def test_weather_words() -> None:
    def _get(url: str, hosts: object) -> str:
        if "geocoding" in url:
            return json.dumps({"results": [{"name": "Delhi", "latitude": 1, "longitude": 2}]})
        return json.dumps({
            "current": {"temperature_2m": 15.6, "weather_code": 0},
            "daily": {"weather_code": [0, 61], "temperature_2m_max": [20, 18],
                      "temperature_2m_min": [8, 7], "precipitation_probability_max": [0, 80]},
        })

    assert weather.weather("delhi", get=_get).startswith("It is 16 degrees and clear in Delhi.")
    assert "light rain, 7 to 18 degrees" in weather.weather("delhi", tomorrow=True, get=_get)
    with pytest.raises(fetch.LookupFailed):
        weather.weather("zzz", get=lambda u, h: "{}")


def test_news_titles_only_and_no_xml_tricks() -> None:
    feed = "<rss><item><title>Rain in Delhi - Some Paper</title></item></rss>"
    assert news.headlines(get=lambda u, h: feed) == ["Rain in Delhi"]
    with pytest.raises(fetch.LookupFailed):
        news.headlines(get=lambda u, h: '<!DOCTYPE x [<!ENTITY a "b">]>' + feed)


def _event(*lines: str) -> str:
    return "\n".join(["BEGIN:VEVENT", *lines, "END:VEVENT"])


def test_calendar_repeats_exceptions_and_whole_days() -> None:
    events = calendar.parse_events("\n".join([
        _event("UID:a", "DTSTART:20261228T090000", "RRULE:FREQ=DAILY;COUNT=3", "SUMMARY:Run",
               "EXDATE:20261229T090000", "BEGIN:VALARM", "SUMMARY:wrong", "END:VALARM"),
        _event("UID:b", "DTSTART;VALUE=DATE:20261229", "DTEND;VALUE=DATE:20261231",
               "SUMMARY:Trip"),
        _event("UID:c", "DTSTART:20261229T100000", "SUMMARY:Off", "STATUS:CANCELLED"),
        _event("UID:d", "DTSTART:nonsense", "SUMMARY:Broken"),
    ]))
    assert calendar.events_on(events, date(2026, 12, 29)) == [(None, "Trip")]
    assert calendar.events_on(events, date(2026, 12, 30)) == [
        (None, "Trip"), (datetime(2026, 12, 30, 9), "Run")]
    assert calendar.events_on(events, date(2026, 12, 31)) == []


# --- Desktop helpers ------------------------------


def test_tabs_are_found_by_name() -> None:
    titles = ["Inbox (4) - me - Gmail", "YouTube", "Gmail help", "Docs - Memory usage - 90 MB"]
    assert desktop.tab_matches(titles, "YouTube") == [1]
    assert desktop.tab_matches(titles, "gmail") == [0, 2]
    assert desktop.tab_matches(titles, "memory") == desktop.tab_matches(titles, "") == []


def test_a_picture_is_a_valid_png() -> None:
    data = desktop.png_bytes(2, 1, bytes([1, 2, 3, 0, 4, 5, 6, 0]))
    assert data.startswith(b"\x89PNG") and data.endswith(b"IEND\xaeB`\x82")
    body = data[data.index(b"IDAT") + 4:]
    assert zlib.decompress(body[:-16]) == bytes([0, 3, 2, 1, 6, 5, 4])


def test_an_app_that_lost_the_front_gets_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    pressed: list[object] = []
    monkeypatch.setattr(writer, "_send", lambda k: pressed.append(k) or True)
    win = SimpleNamespace(hwnd=7, app_id="chrome")
    windows = SimpleNamespace(get_foreground=lambda: 9, verify_identity=lambda w: (True, ""))
    real = desktop.RealDesktop(windows, sleeper=lambda _s: None)
    assert real.edit(win, "copy").status == ActionStatus.FAILED
    assert real.close_tab(win).status == ActionStatus.FAILED
    assert pressed == []


def test_the_chat_must_show_exactly_the_spoken_name() -> None:
    def _is(contact: str, *labels: tuple[str, int, int]) -> bool:
        return is_chat_with(contact, list(labels), column=500, top=0)

    assert _is("Mom", ("Mom", 560, 60))
    assert not _is("Mom", ("Mom", 80, 60))  # Only in the list of chats on the left.
    assert not _is("Mom", ("Mom", 560, 400))  # A word inside a message.
    assert not _is("Rahul", ("Rahul Sharma", 560, 60))
    assert not _is("", ("", 560, 60))


def test_whatsapp_presses_nothing_when_the_text_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    pressed: list[object] = []
    monkeypatch.setattr(writer, "_send", lambda k: pressed.append(k) or True)
    monkeypatch.setattr(writer, "element_text", lambda box: "something else")
    chat = RealWhatsApp(SimpleNamespace(list_windows=lambda app_id: [1]), sleeper=lambda _s: None)
    monkeypatch.setattr(chat._writer, "_bring_up", lambda a, b: (SimpleNamespace(hwnd=7), None))
    monkeypatch.setattr(chat, "_open_chat", lambda hwnd, contact: object())
    assert "not what I wrote" in chat.send("app", "Mom", "hello").message
    assert pressed == []


# --- Hindi ------------------------------


@pytest.mark.parametrize(("said", "english"), [
    ("Chrome kholo", "open Chrome"), ("gaana bajao", "play some music"),
    ("क्रोम खोलो", "open Chrome"), ("गाना बजाओ", "play some music"),
    ("Kesariya bajao", "play Kesariya"), ("awaaz kam karo", "volume down"),
    ("kal subah 7 baje uthana", "wake me at 7 in the morning tomorrow"),
    ("YouTube par lofi music search karo", "search lofi music on YouTube"),
    ("Chrome mat kholo", ""), ("laptop band karo", ""), ("open Chrome", ""),
    ("Chrome kaise kholo", ""), ("I will come kal", ""),
])
def test_hindi(said: str, english: str) -> None:
    assert to_english(said) == english


# --- Quiz text ------------------------------


def test_quiz_text_from_the_model() -> None:
    raw = "Q: What is H2O?\nA: Water\n\n2. **Q:** Who wrote Hamlet?\n**A:** Shakespeare\nbye"
    assert parse_quiz(raw, 5) == [("What is H2O?", "Water"),
                                  ("Who wrote Hamlet?", "Shakespeare")]
    quiz = Quiz([("What is H2O?", "Water")])
    assert "1 of 1" in quiz.answer("it is water")


# --- Small model when memory is short ------------------------------


class _AI:
    def __init__(self, *installed: str) -> None:
        self.installed, self.used = installed, []

    def is_available(self) -> bool:
        return True

    def model_exists(self, name: str) -> bool:
        return name in self.installed

    def list_running_models(self) -> list[object]:
        return []

    def cancel_generation(self) -> None: ...

    def chat(self, messages: list[ChatMessage], **kw: object) -> ChatResponse:
        self.used.append(kw.get("model", "usual"))
        return ChatResponse(model="m", content="Paris.")


@pytest.mark.parametrize(("small", "installed", "free_gib", "used"), [
    ("tiny", True, 3.5, "tiny"), ("tiny", True, 6.0, "usual"), ("tiny", True, 2.5, None),
    ("tiny", False, 3.5, None), ("", False, 3.5, None), ("", False, 6.0, "usual"),
])
def test_the_small_model_answers_only_when_the_usual_one_does_not_fit(
    small: str, installed: bool, free_gib: float, used: str | None
) -> None:
    base = load_config()
    cfg = replace(base, ollama=replace(base.ollama, small_model=small, stream=False))
    ai = _AI(cfg.ollama.model, *(["tiny"] if installed else []))
    free = int(free_gib * 1024**3)
    helper = JarvisAssistant(cfg, ai_provider=ai, memory_reader=lambda: MemorySnapshot(
        16 * 1024**3, free, 50.0, MemoryStatus.NORMAL))
    if used is None:
        with pytest.raises(InsufficientMemoryError):
            helper._ask_once("s", "p", 20)
        assert helper.handle_input("What is the capital of France?").error == "resource_guard"
    else:
        helper._ask_once("s", "p", 20)
        assert helper.handle_input("What is the capital of France?").text == "Paris."
    assert ai.used == ([] if used is None else [used, used])


def test_the_small_model_is_the_backup_and_never_goes_below_the_critical_limit() -> None:
    cfg = load_config()
    assert cfg.ollama.model == "qwen3.5:4b"  # Still the usual one.
    assert cfg.ollama.small_model == "qwen3.5:2b-q4_K_M"
    # Room for what it used when measured, and for Windows.
    assert cfg.performance.small_model_min_free_mb >= 2220 + cfg.performance.min_warm_headroom_mb
    assert cfg.performance.small_model_min_free_mb >= cfg.performance.memory_critical_mb
