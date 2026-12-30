"""Who the owner is, read from one private file: `data/profile.toml`.

Guarantees:
- The file is ignored by Git. JARVIS only reads it: it never changes, sends or logs it.
- Only the real app loads it. Tests, diagnostics and benchmark scripts have an empty profile.
- It is information, never permission: nothing in it can start or confirm an action.
"""

from __future__ import annotations

import difflib
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from jarvis.core.config import JarvisConfig
from jarvis.core.logging_config import get_logger
from jarvis.personal.words import content_words, to_you

logger = get_logger("personal.profile")

FILE_NAME = "profile.toml"
_ACCOUNT_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
MAX_FACTS = 60
MAX_FACT = 300
MAX_AI_NOTES = 900  # About 250 of the 2048 tokens the local AI can hold.
_ASK_RE = re.compile(
    r"^(?:(?:do you know|tell me|remind me)\s+)?(?:what|where|who|which|when|am|do|did|have|"
    r"how (?:many|much)|(?:tell me|what do you know|do you know(?: anything)?) about)(?:'s)?\b"
    r".*\b(?:my|i|me|we|our)\b", re.IGNORECASE,
)
_NOT_ASKED_RE = re.compile(r"\b(?:should|shall|can|could|would|will|if|need|must)\b", re.IGNORECASE)
_WHO_AM_I_RE = re.compile(
    r"(?:who am i|(?:what do you know|what can you tell me|tell me(?: something)?|do you know"
    r"(?: anything)?|what do you remember) about (?:me|myself)|do you know (?:me|who i am)|"
    r"introduce me)", re.IGNORECASE,
)
_NAME_RE = re.compile(
    r"(?:do you (?:know|remember) my name|(?:tell me |say )?what(?:'s| is) my name|"
    r"what do you call me|(?:tell me|say) my name)", re.IGNORECASE,
)
_HOME_RE = re.compile(
    r"(?:where(?:'s| is) my (?:home|house)|where do i live|(?:what|which)(?:'s| is)? my "
    r"(?:home ?town|home city|city)|(?:what|which) city do i live in)", re.IGNORECASE,
)
_WHO_IS_RE = re.compile(
    r"(?:who(?:'s| is)|do you know|tell me about|what do you know about)\s+(?P<who>[^\W\d]+)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Fact:
    text: str  # In the owner's words: "I study in ..."
    asks: frozenset[str]  # Words of a question that this answers.
    for_ai: bool


@dataclass(frozen=True)
class Profile:
    name: str = ""
    full_name: str = ""
    city: str = ""
    sounds_like: str = ""  # A spelling that makes the voice say the name well.
    people: tuple[str, ...] = ()
    facts: tuple[Fact, ...] = ()
    chrome: tuple[tuple[str, str], ...] = ()  # (what the owner calls it, its account)
    chats: tuple[tuple[str, str], ...] = ()  # (what the owner calls it, its name in WhatsApp)
    classroom: str = ""  # The Chrome profile in which Classroom always opens.
    problem: str = ""

    def spoken(self, text: str) -> str:
        """The same text, spelled so that the voice says the name well. Never shown."""
        if not (self.name and self.sounds_like):
            return text
        return re.sub(rf"\b{re.escape(self.name)}\b", lambda _: self.sounds_like, text)

    def answer(self, question: str) -> str:
        """Answer a question about the owner without the AI, or "" when it is not in the file."""
        said = question.strip(" .!?,").replace("’", "'")
        full = self.full_name or self.name
        if full and _NAME_RE.fullmatch(said):
            return f"You are {full}."
        if _WHO_AM_I_RE.fullmatch(said) and (full or self.facts):
            start = [f"You are {full}."] if full else []
            return " ".join(start + [_answer(f) for f in self.facts if f.for_ai])
        if self.city and _HOME_RE.fullmatch(said):
            return f"You live in {self.city}."
        if m := _WHO_IS_RE.fullmatch(said):
            who = difflib.get_close_matches(
                m["who"].lower(), [p.lower() for p in self.people], n=1, cutoff=0.75
            )
            return self._find({who[0]}, said) if who else ""
        if not _ASK_RE.match(said) or _NOT_ASKED_RE.search(said):
            return ""
        return self._find(content_words(re.sub(r"^remind me", "", said, flags=re.I)), said)

    def _find(self, want: set[str], said: str) -> str:
        for fact in self.facts:
            if want & fact.asks and want <= fact.asks | content_words(fact.text):
                if re.match(r"(?:when|how)\b", said, re.I) and not re.search(r"\d", fact.text):
                    continue  # The file does not say when.
                return _answer(fact)
        return ""

    def for_ai(self) -> str:
        """A short note for the local AI, or ""."""
        if not (self.name or self.facts):
            return ""
        out = f" The user's name is {self.full_name or self.name}."
        if self.name:
            out += f" Call the user {self.name}."
        told = ""
        for fact in self.facts:
            if fact.for_ai and len(told) + len(fact.text) < MAX_AI_NOTES:
                told += f" {fact.text}."
        if told:
            out += (
                f' The user told you about themselves: "{told.strip()}" Mention this only when '
                "it helps the answer."
            )
        return out

    def for_writing(self) -> str:
        """Only the name, for texts such as letters."""
        full = self.full_name or self.name
        return f" If the text needs the writer's name, it is {full}." if full else ""


def _answer(fact: Fact) -> str:
    said = to_you(fact.text)
    return f"{said[:1].upper()}{said[1:]}."


def _text(raw: Any, limit: int = 60) -> str:
    return re.sub(r"\s+", " ", raw).strip(" .")[:limit] if isinstance(raw, str) else ""


def _pairs(raw: Any, ok: Callable[[str], bool] = bool) -> tuple[tuple[str, str], ...]:
    rows = raw.items() if isinstance(raw, dict) else ()
    return tuple((_text(k), _text(v)) for k, v in rows if _text(k) and ok(_text(v)))[:30]


def load_profile(path: Path) -> Profile:
    """Read the file. A missing one is normal; a damaged one is reported, never fatal."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return Profile()
    except (OSError, ValueError) as exc:  # TOML and text errors are ValueErrors.
        logger.info("The profile file could not be read: %s", type(exc).__name__)
        return Profile(problem=f"I could not read {path.name}, so I am working without it.")
    rows = raw.get("about", [])
    facts = [
        Fact(
            text, frozenset(content_words(_text(row.get("asks"), 200))),
            for_ai=row.get("ai") is not False,
        )
        for row in (rows if isinstance(rows, list) else [])[:MAX_FACTS]
        if isinstance(row, dict) and (text := _text(row.get("fact"), MAX_FACT))
    ]
    people = raw.get("people", [])
    return Profile(
        name=_text(raw.get("name")), full_name=_text(raw.get("full_name")),
        city=_text(raw.get("city")), sounds_like=_text(raw.get("name_sounds_like")),
        people=tuple(filter(None, map(_text, people)))[:20] if isinstance(people, list) else (),
        facts=tuple(facts),
        chrome=_pairs(raw.get("chrome_profiles"), lambda v: bool(_ACCOUNT_RE.fullmatch(v))),
        chats=_pairs(raw.get("whatsapp_chats")),
        classroom=_text(raw.get("classroom_profile")),
    )


def with_names(config: JarvisConfig, profile: Profile) -> JarvisConfig:
    """Let speech recognition expect the owner's people, so their names are spelled right."""
    chats = [k for k, _ in profile.chats if k.lower() not in {p.lower() for p in profile.people}]
    names = [*profile.people, *chats][:12]
    accounts = [k.upper() if len(k) <= 4 else k for k, _ in profile.chrome][:6]
    if not (names or accounts) or not config.speech.english_prompt:
        return config
    hint = f"Write to {', '.join(names)}. " if names else ""
    hint += f"Switch to {' profile, '.join(accounts)} profile. " if accounts else ""
    hint += config.speech.english_prompt
    return replace(config, speech=replace(config.speech, english_prompt=hint[:400]))
