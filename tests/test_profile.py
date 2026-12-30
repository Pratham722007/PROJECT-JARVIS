"""The owner's private profile. Every name and detail here is made up."""

from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from hands_free_fakes import Rig as VoiceRig
from jarvis.core.assistant import COMPOSE_SYSTEM_PROMPT, JarvisAssistant
from jarvis.core.config import load_config
from jarvis.interfaces import cli
from jarvis.online import weather
from jarvis.personal.profile import Profile, load_profile, with_names
from jarvis.planning.requests import EverydayRequests
from jarvis.speech.tts.controller import TTSController

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def asha() -> Profile:
    return load_profile(ROOT / "config" / "profile.example.toml")


@pytest.fixture
def session(asha: Profile) -> Any:
    config = load_config()
    made = cli._CliSessionState(config, JarvisAssistant(config, profile=asha))
    made._requests = EverydayRequests(made, now=lambda: datetime(2026, 12, 29, 14, 30))
    return made


def _ask(session: Any, text: str) -> str:
    reply = session.get_requests().handle(text)
    return reply.text if reply is not None else ""


@pytest.mark.parametrize(("question", "answer"), [
    ("What is my name?", "You are Asha Example."),
    ("where do I study?", "You study physics at Example College."),
    ("JARVIS, which college do I study in?", "You study physics at Example College."),
    ("tell me about my college", "You study physics at Example College."),
    ("where do I live", "You live in Pune."),
    ("who is my best friend?", "Ravi is your best friend."),
    ("who is Ravi?", "Ravi is your best friend."),
    ("who is Ravie?", "Ravi is your best friend."),  # Heard a little wrong.
    ("what do you know about Ravi", "Ravi is your best friend."),
    ("what do you remember about Ravi", "Ravi is your best friend."),
    ("how many tournaments have I won", "You won 2 chess tournaments in 2025."),
])
def test_questions_about_the_owner_need_no_ai(session: Any, question: str, answer: str) -> None:
    assert _ask(session, question) == answer


def test_who_am_i_leaves_out_the_details(session: Any) -> None:
    for question in ("Who am I?", "what do you know about me", "what do you remember about me?"):
        said = _ask(session, question)
        assert "Asha Example" in said and "Example College" in said and "chess" not in said


@pytest.mark.parametrize("question", [
    "what should I study", "how do I study for exams", "where can I study physics",
    "when is my college", "who is Virat Kohli", "who is the best friend of Batman",
    "what is a college", "who won my chess match", "I study physics", "what is my work today",
])
def test_other_questions_are_left_alone(session: Any, question: str) -> None:
    assert _ask(session, question) == ""


def test_what_the_owner_said_later_comes_first(session: Any) -> None:
    session.get_requests().store.add("facts", {"text": "my college is closed", "on": "2026-12-29"})
    assert "closed" in _ask(session, "what about my college") or "closed" in _ask(
        session, "is my college closed")
    assert "data/profile.toml" in _ask(session, "forget about my best friend")


def test_the_city_is_used_for_the_weather(
    session: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(weather, "weather", lambda where, **_k: asked.append(where) or "Sunny.")
    _ask(session, "what is the weather?")
    _ask(session, "what is the weather in Delhi?")
    session.get_requests().store.change(lambda d: d.update(city="Goa"))
    _ask(session, "what is the weather?")
    assert [a.lower() for a in asked] == ["pune", "delhi", "goa"]


def test_the_ai_gets_a_short_note_and_letters_only_the_name(asha: Profile) -> None:
    config = load_config()
    plain, known = JarvisAssistant(config), JarvisAssistant(config, profile=asha)
    assert "Asha" not in plain.system_prompt
    assert "Call the user Asha" in known.system_prompt and "Example College" in known.system_prompt
    assert "chess" not in known.system_prompt  # ai = false
    seen: list[str] = []
    known._ask_once = lambda system, *_a: seen.append(system) or ("Text.", False)
    known.compose_text("a letter")
    known.summarize_untrusted("page")
    known.interpret_request("open it", ["Word"])
    assert seen[0].startswith(COMPOSE_SYSTEM_PROMPT) and "Asha Example" in seen[0]
    assert "College" not in seen[0]
    assert all("Asha" not in s for s in seen[1:])  # Pages and app choices never see it.


def test_long_profiles_stay_short_for_the_ai(tmp_path: Path) -> None:
    path = tmp_path / "profile.toml"
    path.write_text("\n".join(
        f'[[about]]\nfact = "I like thing number {i} {"x" * 80}"\nasks = "thing"' for i in range(80)
    ), encoding="utf-8")
    assert len(load_profile(path).for_ai()) < 1200


@pytest.mark.parametrize("text", [
    "name = ", "name = 5\npeople = 3\nabout = 7", 'about = [1, {fact = 2}, {fact = "x"}]', "\x00",
])
def test_a_damaged_file_never_stops_jarvis(tmp_path: Path, text: str) -> None:
    path = tmp_path / "profile.toml"
    path.write_text(text, encoding="utf-8")
    profile = load_profile(path)
    assert profile.name == ""
    assert profile.answer("where do I study") == ""
    assert path.read_text(encoding="utf-8") == text


def test_missing_file_is_normal(tmp_path: Path) -> None:
    assert load_profile(tmp_path / "none.toml") == Profile()


def test_names_are_expected_by_speech_recognition(asha: Profile) -> None:
    config = load_config()
    prompt = with_names(config, asha).speech.english_prompt
    assert prompt.startswith("Write to Ravi, bro, trek. Switch to WORK profile, ")
    assert config.speech.english_prompt[:40] in prompt
    assert with_names(config, Profile()) is config


def test_the_voice_uses_the_other_spelling_but_the_screen_does_not() -> None:
    owner = Profile(name="Asha", sounds_like="Ah-sha")
    said: list[str] = []

    class _Backend:
        def synthesize(self, text: str, speed: float = 1.0) -> Any:
            said.append(text)
            raise RuntimeError("no sound in tests")

    config = load_config()
    tts = TTSController(config.tts, config.performance, backend=_Backend(), respell=owner.spoken,
                        memory_snapshot_fn=lambda: __import__("types").SimpleNamespace(
                            available_bytes=8 << 30, available_gib=8.0, status=None))
    tts.prepare_phrase("You are Asha.")
    assert said == ["You are Ah-sha."]


def test_hands_free_jarvis_still_says_sir(asha: Profile) -> None:
    rig = VoiceRig()
    rig.session.assistant.profile = asha
    rig.start()
    rig.wake_and_ask("Hey Jarvis, that's all")
    assert any("sir" in s for s in rig.voice.said)
    assert not any("Asha" in s for s in rig.voice.said)


def test_git_can_never_pick_up_personal_files() -> None:
    names = ["data/profile.toml", "data/personal.json", "profile.toml", "config/profile.toml"]
    out = subprocess.run(["git", "check-ignore", *names], cwd=ROOT, capture_output=True, text=True,
                         check=False)
    if out.returncode == 128:
        pytest.skip("not a Git folder")
    assert out.stdout.split() == names
    tracked = subprocess.run(["git", "ls-files", "data"], cwd=ROOT, capture_output=True, text=True,
                             check=False)
    assert tracked.stdout.split() == ["data/.gitkeep"]
