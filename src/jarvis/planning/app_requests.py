"""Requests inside apps: Chrome profiles, Spotify playlists, WhatsApp chats, AI chats and projects.

Every rule matches a whole sentence of a fixed shape. The names of profiles and chats come from
the owner's private profile file. Whatever acts is proposed through the one controller gate.
"""

from __future__ import annotations

import difflib
import re
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from jarvis.automation.app_remote import RealAppRemote, RemoteProtocol
from jarvis.automation.apps import squash
from jarvis.automation.chrome_profiles import (
    ProfilesProtocol,
    RealChromeProfiles,
    Site,
    site_called,
)
from jarvis.automation.classroom import ClassroomProtocol, RealClassroom
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.browser.registry import build_search_url
from jarvis.planning.spoken import _PLACE, PROMPT_APPS, place_id
from jarvis.planning.workflow import WorkflowReply

Reply = WorkflowReply | None
_GOOD = {ActionStatus.VERIFIED, ActionStatus.ALREADY_SATISFIED}
_WAIT_S = 90.0  # How long "What should I call it?" waits for the answer.

_WA = r"what'?s\s?(?:app|up|ab|apps)"
_GO = (r"(?:switch|change|shift|go|move|jump|take me|get)(?:\s+(?:me|it|this|over|back|my "
       r"(?:chrome\s+)?(?:profile|account)|chrome|the (?:profile|account)))*\s+(?:in)?to")
_OPEN = r"(?:open(?:\s+up)?|show(?:\s+me)?|use|launch|start|bring up)"
_IN = r"(?:in|on|with|using|from|via|through|under|as)"


def _who(n: int) -> str:
    """'profile b', 'the work profile', 'my college account'."""
    said = r"(?:(?!\b(?:in|on|with|using|to|and|from)\b)[a-z0-9. ]){1,25}?"
    return (
        rf"(?:(?:the|my)\s+)?(?:(?:google\s+)?chrome\s+)?(?:(?:profile|account)\s+(?P<p{n}>{said})|"
        rf"(?P<q{n}>{said})\s+(?:(?:google\s+)?chrome\s+)?(?:profile|account))"
    )


_ONLY_CHROME = r"(?:\s+(?:in|on|of)\s+(?:(?:google\s+)?chrome|the browser))?"
_NEW = r"(?:a\s+|an\s+|the\s+|one\s+|my\s+)?(?:brand\s+)?(?:new|fresh|another)"
_MAKE = r"(?:create|make|start|open|begin|add|set up|give me)"
_CALLED = r"(?:called|named|with the name|by the name(?: of)?|titled|as)"
_AI = rf"(?:the\s+|my\s+)?(?P<{{0}}>{_PLACE})(?:\s+(?:app|application|website))?"
_TO_AI = rf"\s+(?:in|on|with|inside|using|to|at|for)\s+{_AI}"
_ENTER_AI = rf"(?:(?:in|on|open|go to|switch to|launch)\s+)?{_AI}[\s,]+(?:(?:and|then)\s+)*"

_CR = r"(?:(?:the|my|google)\s+)*class\s?rooms?"
_OPENS = r"(?:open(?:\s+up)?|show(?:\s+me)?|go to|take me to|view|see|check)"
_KIND = (r"(?:assignments?|home\s?works?|materials?|class\s?works?|practicals?|experiments?|"
         r"quiz(?:zes)?|work\s?sheets?|lab\s?(?:sheets?|work))")
_LATEST = r"(?:the\s+|my\s+)?(?:latest|newest|last|most recent|recent)"
# One entry: "lab 5", "assignment 3", "the latest assignment", "DS lab 5 assignment".
_WORK = (rf"(?:{_LATEST}(?:\s+{_KIND})?|(?:(?!\b(?:in|of|from|for|on)\b)[\w.,&() -]){{0,60}}?"
         rf"\b(?:{_KIND}|labs?)\b(?:\s+(?:number\s+|no\s+)?[\w,]+){{0,4}}?)")
# Places that hold files, and apps, are never a subject.
_SUBJ = (r"(?P<c>(?!(?:google|the|my|it|this|that)$)(?!(?:(?:the|my|google)\s+)*class\s?rooms?\b)"
         r"(?!.*\b(?:downloads?|desktop|documents?|folders?|drives?|files?|pdf|whats\s?app|chrome|"
         r"word|notepad|spotify|you\s?tube|gmail|profile|account)\b)[\w&().+ -]{1,60}?"
         r"(?<! in)(?<! on)(?<! of)(?<! from))")
_OF = r"(?:in|of|from|for|under|inside)\s+(?:the\s+|my\s+)?"
_IS_CLASS = r"\s+(?:class\s?rooms?|class|subject|course)"
_HERE = r"(?:it|this|that|these|them|this one)"
_FILES = (r"(?:(?:the|this|that|its|all|all the|these|attached)\s+)*"
          r"(?:files?|pdfs?|attachments?|documents?)")

_CLASSROOM_RULES: tuple[tuple[str, str], ...] = (
    ("classroom", rf"(?:{_OPENS}|open|launch|start|switch to)\s+{_CR}(?:\s+(?:in|on)\s+chrome)?"),
    ("to_do", rf"(?:{_OPENS}|what are|which are|tell me|list)\s+(?:(?:all|the|my|me)\s+)*"
              r"(?P<w>pending|due|upcoming|assigned|remaining|missing|missed|late|overdue|completed|"
              r"done|finished|submitted|turned in)\s+(?:assignments?|home\s?works?|work|tasks?)"
              rf"(?:\s+(?:in|on|from)\s+{_CR})?"),
    ("to_do", r"(?:what|which)\s+(?:assignments?|home\s?works?)\s+(?:is|are|do i have|have i)\s*"
              r"(?P<w>pending|due|left|remaining|missing|missed|late|overdue|completed|done)?"
              r"(?:\s+to do)?"),
    ("to_do", rf"{_OPENS}\s+(?:the\s+|my\s+)?(?P<w>to\s?-?\s?do)(?:\s+(?:list|page))?\s+"
              rf"(?:in|on|of)\s+{_CR}"),
    ("download", rf"(?:download|(?P<s>save))\s+(?:{_HERE}|{_FILES})"
                 rf"(?:\s+(?:for me|{_OF}{_HERE}))?"),
    ("download", rf"download\s+(?:the\s+|my\s+)?(?:files?\s+(?:of|from|in)\s+)?(?:the\s+)?"
                 rf"(?P<a>{_WORK})(?:\s+(?:files?|pdfs?))?\s+{_OF}{_SUBJ}(?:{_IS_CLASS})?"
                 rf"(?:\s+(?:in|on|from)\s+{_CR})?"),
    ("download", rf"download\s+(?:the\s+|my\s+)?(?:files?\s+(?:of|from|in)\s+)?(?:the\s+)?"
                 rf"(?P<a>{_WORK})(?:\s+(?:files?|pdfs?))?(?:\s+(?:in|on|from)\s+{_CR})?"),
    ("class_file", r"(?:open|show(?:\s+me)?)\s+(?:the\s+|its\s+|this\s+)(?:attached\s+)?"
                   r"(?:file|pdf|attachment)"),
    ("class_part", rf"{_OPENS}\s+(?:the\s+|my\s+)?(?P<w>class\s?work|assignments|materials|people|"
                   rf"classmates|students|teachers?)(?:\s+(?:page|list|tab))?\s+{_OF}{_SUBJ}"
                   rf"(?:{_IS_CLASS})?(?:\s+(?:in|on)\s+{_CR})?"),
    ("class_part", rf"{_OPENS}\s+(?:all\s+)?(?:the\s+|my\s+)?{_SUBJ}\s+(?P<w>class\s?work|"
                   rf"assignments|materials)(?:\s+(?:in|on)\s+{_CR})?"),
    ("class_work", rf"{_OPENS}\s+(?:the\s+|my\s+)?(?P<a>{_WORK})\s+{_OF}{_SUBJ}(?:{_IS_CLASS})?"
                   rf"(?:\s+(?:in|on|from)\s+{_CR})?"),
    ("class_work", rf"(?:{_OPENS}|in)\s+(?:the\s+|my\s+)?{_SUBJ}{_IS_CLASS}[\s,]+(?:and\s+)?"
                   rf"(?:then\s+)?{_OPENS}\s+(?:the\s+|my\s+)?(?P<a>{_WORK})"),
    ("a_class", rf"{_OPENS}\s+(?:the\s+|my\s+)?{_SUBJ}(?:'s)?{_IS_CLASS}"
                rf"(?:\s+(?:in|on|from)\s+{_CR})?"),
    ("a_class", rf"{_OPENS}\s+{_CR}\s+(?:of|for)\s+{_SUBJ}(?:{_IS_CLASS})?"),
    ("a_class", rf"{_OPENS}\s+(?:the\s+)?(?:class|subject|course)\s+(?:of\s+)?{_SUBJ}"),
    ("in_classroom", rf"{_OPENS}\s+(?:the\s+|my\s+)?(?P<x>.{{1,80}}?)\s+(?:in|on|from)\s+{_CR}"),
    ("in_classroom", rf"(?:(?:in|on|open|go to)\s+)?{_CR}[\s,]+(?:(?:and|then)\s+)*{_OPENS}\s+"
                     r"(?:the\s+|my\s+)?(?P<x>.{1,80})"),
)

_RULES: tuple[tuple[str, str], ...] = (
    # Chrome profiles
    ("search_in", rf"(?:search|look up|google)(?:\s+for)?\s+(?P<x>.+?)\s+{_IN}\s+{_who(1)}"),
    ("profile", rf"(?:in\s+(?:google\s+)?chrome[\s,]+)?(?:{_GO}|{_OPEN})\s+{_who(1)}"
                rf"{_ONLY_CHROME}"),
    ("profile", rf"{_GO}\s+{_who(1)}\s+(?:in|on|of|for)\s+(?P<x>.+)"),
    ("profile", rf"(?:switch|change|shift|move)\s+(?P<x>.+?)\s+to\s+{_who(1)}"),
    ("profile", rf"(?:{_OPEN}|{_GO})\s+(?P<x>.+?)\s+{_IN}\s+{_who(1)}{_ONLY_CHROME}"),
    ("profile", rf"(?:{_OPEN}|{_GO})\s+{_who(1)}[\s,]+and\s+(?:then\s+)?"
                rf"(?:{_OPEN}|go to)\s+(?P<x>.+)"),
    ("profile", r"(?:switch|change|shift|move)\s+(?:(?:the|my)\s+)?(?:(?:google\s+)?chrome\s+)?"
                r"(?:profiles?|accounts?)\s+(?:in)?to\s+(?P<p1>[a-z0-9. ]{1,25})(?P<q1>)"),
    ("which_profile", r"(?:switch|change|shift)\s+(?:(?:the|my|to another|to a different)\s+)?"
                      r"(?:(?:google\s+)?chrome\s+)?(?:profiles?|accounts?)"
                      r"(?:\s+in\s+(?:google\s+)?chrome)?"),
    ("known_profile", rf"{_GO}\s+(?:my\s+|the\s+)?(?P<x>[a-z0-9. ]{{2,20}})"),
    *_CLASSROOM_RULES,
    ("site_here", rf"(?:{_OPEN}|go to)\s+(?:my\s+|the\s+)?(?P<x>(?:google\s+)?[a-z]+)"),
    # Spotify
    ("liked", r"(?P<v>open|show(?: me)?|go to|play|put on|start|shuffle)\s+(?:my\s+|the\s+)?"
              r"(?:liked|favou?rite)\s+(?:songs|music|playlist)(?:\s+(?:in|on|from)\s+spotify)?"),
    ("shuffle", r"(?:(?:turn|switch|put|set)\s+)?(?P<s>on|off)?\s*(?:the\s+)?shuffle(?:\s+mode)?"
                r"(?:\s+(?P<s2>on|off))?(?:\s+(?:in|on)\s+spotify)?|"
                r"(?P<no>stop|disable)\s+(?:the\s+)?shuffl(?:e|ing)|enable\s+(?:the\s+)?shuffle|"
                r"shuffle\s+(?:my\s+|the\s+|these\s+)?(?:songs?|music|playlist)"),
    ("repeat_song", r"(?:repeat|loop)\s+(?:this|the|that|current)\s+(?:current\s+)?"
                    r"(?P<one>song|track)|(?:put|play)\s+(?:this|the)\s+(?P<one2>song|track)\s+on\s+(?:repeat|loop)|"
                    r"(?:turn|switch|put|set)\s+(?P<s>on|off)?\s*(?:the\s+)?(?:repeat|loop)"
                    r"(?:\s+mode)?(?:\s+(?P<s2>on|off))?(?:\s+(?:in|on)\s+spotify)?|"
                    r"(?P<no>stop|disable)\s+(?:the\s+)?(?:repeat(?:ing)?|loop(?:ing)?)"
                    r"(?:\s+(?:this|the)\s+song)?|repeat\s+(?:my|the|this)\s+(?:playlist|songs)"),
    ("like", r"(?:like|love|save|favou?rite)\s+(?:this|the|that|current)\s+(?:current\s+)?"
             r"(?:song|track)(?:\s+(?:in|on)\s+spotify)?|add\s+(?:this|the|that|it)"
             r"(?:\s+(?:song|track))?\s+to\s+(?:my\s+|the\s+)?(?:liked(?:\s+songs)?|favou?rites?)"),
    ("playlist", r"(?P<v>open|show(?: me)?|go(?: back)? to|take me to|find|play|put on|start|"
                 r"switch to|shuffle)\s+(?:(?:my|the|a)\s+)?(?:spotify\s+)?(?:(?P<x>.+?)\s+)?"
                 r"play\s?lists?(?:\s+(?:called|named)\s+(?P<x2>.+?))?"
                 r"(?:\s+(?:in|on|from)\s+(?:my\s+)?spotify)?"),
    ("playlist", r"(?P<v>open|play|go to|start)\s+(?:my\s+|the\s+)?play\s?list\s+(?P<x>.+?)"
                 r"(?:\s+(?:in|on|from)\s+spotify)?"),
    ("song_step", r"(?:(?:play|go to|skip to)\s+)?(?:the\s+)?(?P<w>next|previous|last)(?:\s+(?:one|"
                  r"song|track))?\s+(?:in|on|from)\s+spotify|play\s+(?:the\s+)?(?P<w2>next|previous)"
                  r"(?:\s+one)?|(?P<w3>skip)(?:\s+(?:it|this|that))?|(?:go\s+)?(?P<w4>back)\s+(?:a|one|1)"
                  r"\s+(?:song|track)|(?P<w5>next|previous)"),
    # AI apps
    ("new_chat", rf"(?:{_MAKE}\s+)?{_NEW}\s+(?:chat|conversation|thread|session)"
                 rf"(?:{_TO_AI.format('a')})?"),
    ("new_chat", rf"{_MAKE}\s+(?:a\s+)?(?:chat|conversation){_TO_AI.format('a')}"),
    ("new_chat", rf"(?:{_MAKE}\s+)?{_NEW}\s+{_AI.format('a')}\s+(?:chat|conversation|session)"),
    ("new_chat", rf"{_ENTER_AI.format('a')}(?:{_MAKE}\s+)?{_NEW}\s+(?:chat|conversation|session)"),
    ("new_project",
     rf"(?:{_MAKE}\s+)?(?:{_NEW}\s+|an?\s+)(?:project|notebook)(?:\s+{_CALLED}\s+(?P<n>.{{1,60}}?))?"
     rf"{_TO_AI.format('a')}(?:\s+{_CALLED}\s+(?P<n2>.{{1,60}}))?"),
    ("new_project",
     rf"(?:{_MAKE}\s+)?(?:{_NEW}\s+|an?\s+){_AI.format('a')}\s+(?:project|notebook)"
     rf"(?:\s+{_CALLED}\s+(?P<n>.{{1,60}}))?"),
    ("new_project",
     rf"{_ENTER_AI.format('a')}(?:{_MAKE}\s+)?(?:{_NEW}\s+|an?\s+)(?:project|notebook)"
     rf"(?:\s+{_CALLED}\s+(?P<n>.{{1,60}}))?"),
    ("new_project",
     rf"{_MAKE}\s+{_NEW}\s+(?:project|notebook)(?:\s+{_CALLED}\s+(?P<n>.{{1,60}}))?"),
    # WhatsApp
    ("chat", rf"(?:open(?:\s+up)?|show(?: me)?|go to|find|search(?:\s+for)?|take me to)\s+"
             rf"(?P<x>[^,:]{{1,40}}?)(?:\s+(?:chat|group|conversation|dm))?\s+(?:in|on|from)\s+{_WA}"),
    ("chat", rf"(?:(?:in|on|open(?:\s+up)?|go to|launch|switch to)\s+)?{_WA}[\s,]+"
             r"(?:(?:and|then)\s+)*(?:open(?:\s+up)?|show(?: me)?|find|search(?:\s+for)?|"
             r"go to)\s+(?P<x>[^,:]{1,40}?)"
             r"(?:\s+(?:chat|group|conversation|dm))?"),
    ("chat", rf"(?:open|show(?: me)?|go to)\s+(?:the\s+|my\s+)?{_WA}\s+(?:chat|group)\s+(?:of|with|"
             r"called|named)?\s*(?P<x>[^,:]{1,40})"),
    ("chat_here", r"(?:open(?:\s+up)?|show(?: me)?|go to|search(?:\s+for)?|find)\s+"
                  r"(?:the\s+|my\s+)?(?P<x>[^,:]{1,40}?)(?P<g>\s+(?:chat|group|conversation|dm))?"),
    ("class_here", rf"{_OPENS}\s+(?:the\s+|my\s+)?(?P<x>[\w&().,+ -]{{1,60}})"),
)
_COMPILED = [(n, re.compile(rf"^(?:{p})$", re.IGNORECASE)) for n, p in _RULES]
# Words that belong to files, windows and pages, so they are not a chat in WhatsApp.
_NOT_A_CHAT_RE = re.compile(
    r"\b(?:files?|folders?|drives?|tabs?|windows?|settings?|documents?|downloads?|screens?hots?|page|"
    r"it|this|that|here|and|then|in|on|with|new|playlist|profile|website|app|yourself|jarvis)\b",
    re.IGNORECASE,
)
_WHATSAPP_PARTS = frozenset(
    {"", "new", "anew", "settings", "status", "calls", "it", "this", "that", "chats"}
)
_LETTERS = {"be": "b", "bee": "b", "bea": "b", "see": "c", "sea": "c", "dee": "d", "de": "d",
            "ay": "a", "hey": "a", "eh": "a", "ee": "e"}
_NAME_IT_RE = re.compile(
    r"^(?:(?:call|name)\s+it|(?:its|the|it's)?\s*name\s+(?:is|should be|it)|it is|it's)\s+",
    re.IGNORECASE,
)


def nearest(said: str, known: dict[str, str], cutoff: float) -> str:
    """The known name the owner meant, or "". Two equally near names are never guessed between."""
    key = squash(said)
    key = _LETTERS.get(key, key)
    by_key = {squash(k): k for k in known}
    if key in by_key:
        return by_key[key]
    letters = [n for k, n in by_key.items() if len(k) == 1]
    if len(key) == 1 and len(letters) == 1:
        return letters[0]  # Spoken letters sound alike, and only one is known.
    scored = sorted(
        ((difflib.SequenceMatcher(None, key, k).ratio(), n) for k, n in by_key.items()
         if len(k) > 2 and len(key) > 2), reverse=True,
    )
    if not scored or scored[0][0] < cutoff:
        return ""
    return "" if len(scored) > 1 and scored[0][0] == scored[1][0] else scored[0][1]


def _said_name(name: str) -> str:
    return name.upper() if len(name) <= 4 else name


class AppRequests:
    def __init__(
        self,
        session: Any,
        propose: Callable[..., WorkflowReply],
        *,
        messenger: Any,
        remote: RemoteProtocol | None = None,
        profiles: ProfilesProtocol | None = None,
        classroom: ClassroomProtocol | None = None,
        song: Callable[[int, str, bool], WorkflowReply],
        is_request: Callable[[str], bool] = lambda _text: False,
        clock: Callable[[], float] = time.monotonic,
        stopped: Callable[[], bool] = lambda: False,
    ) -> None:
        self.session, self._propose, self._song = session, propose, song
        self._is_request = is_request
        windows = session.get_automation().windows
        self.messenger = messenger
        self.remote = remote or RealAppRemote(windows, stopped=stopped)
        self.profiles = profiles or RealChromeProfiles(windows, stopped=stopped)
        self.classroom = classroom or RealClassroom(windows, stopped=stopped)
        self._clock = clock
        self._naming: tuple[str, float] | None = None  # A project that still needs its name.

    @property
    def _owner(self) -> Any:
        return self.session.assistant.profile

    def forget(self) -> None:
        self._naming = None

    def answer(self, text: str, source: str) -> Reply:
        """The name of a new project, right after JARVIS asked for it."""
        asked, self._naming = self._naming, None
        if asked is None or self._clock() > asked[1]:
            return None
        said = text.strip(" .!?,\"'")
        name = _NAME_IT_RE.sub("", said).strip(" .!?,\"'")
        if not name or len(name) > 60 or len(name.split()) > 8:
            return None
        if name == said and (text.strip().endswith("?") or self._is_request(said)):
            return None  # Another request instead of a name. "Call it ..." is always a name.
        return self._project(asked[0], name, source, False)

    def match(self, cores: list[str]) -> list[tuple[str, re.Match[str]]]:
        return [
            (name, m) for core in cores for name, rx in _COMPILED if (m := rx.match(core))
        ]

    def handle(self, cores: list[str], source: str, simulate: bool) -> Reply:
        for name, m in self.match(cores):
            if (done := getattr(self, f"_do_{name}")(m, source, simulate)) is not None:
                return done
        return None

    # --- Chrome profiles -------------------------------------------------------------------

    def _account(self, m: Any) -> tuple[str, str, Reply]:
        """(name, e-mail, what to say instead)."""
        known, said = dict(self._owner.chrome), (m["p1"] or m["q1"]).strip()
        name = nearest(said, known, 0.6)
        if name:
            return name, known[name], None
        if not re.match(r"(?:switch|change|shift|in\s)|.*\bchrome\b", m[0], re.IGNORECASE):
            return "", "", None  # "Open my LinkedIn profile" is not about Chrome.
        if not known:
            return "", "", WorkflowReply(
                "I do not know your Chrome profiles yet. Add them to data/profile.toml under "
                "chrome_profiles."
            )
        names = ", ".join(_said_name(n) for n in known)
        return "", "", WorkflowReply(f"I know these profiles: {names}. Which one do you want?")

    def _show(
        self, name: str, email: str, site: Site | None, source: str, simulate: bool,
        url: str = "", what: str = "",
    ) -> WorkflowReply:
        label = _said_name(name)
        what = what or (f"open {site.name} in" if site else "switch Chrome to")
        return self._propose(
            "switch_profile", f"{what} your {label} profile",
            lambda: self.profiles.switch(label, email, site, url), source, simulate,
        )

    def _do_profile(self, m: Any, source: str, simulate: bool) -> Reply:
        thing = (m.groupdict().get("x") or "").strip()
        thing = re.sub(r"^(?:my|the)\s+", "", thing, flags=re.IGNORECASE)
        name, email, instead = self._account(m)
        if instead is not None or not name:
            return instead
        if not thing or squash(thing) in {"chrome", "googlechrome", "browser", "it", "this"}:
            return self._show(name, email, None, source, simulate)
        if site := site_called(thing):
            return self._show(name, email, site, source, simulate)
        return self._search(name, email, thing, source, simulate)

    def _search(
        self, name: str, email: str, words: str, source: str, simulate: bool
    ) -> Reply:
        url, why = build_search_url("google", words)
        if url is None:
            return WorkflowReply(why)
        return self._show(name, email, None, source, simulate, url, f"search Google for {words} in")

    def _do_search_in(self, m: Any, source: str, simulate: bool) -> Reply:
        name, email, instead = self._account(m)
        if instead is not None or not name:
            return instead
        return self._search(name, email, m["x"].strip(), source, simulate)

    def _do_which_profile(self, _m: Any, _source: str, _simulate: bool) -> Reply:
        names = [_said_name(n) for n, _ in self._owner.chrome]
        if not names:
            return None
        return WorkflowReply(
            f"To which profile: {', '.join(names)}? Say, switch to {names[0]} profile."
        )

    def _do_known_profile(self, m: Any, source: str, simulate: bool) -> Reply:
        """"Switch to college", without the word profile: only an exact name counts."""
        known = dict(self._owner.chrome)
        name = next((k for k in known if squash(k) == squash(m["x"])), "")
        return self._show(name, known[name], None, source, simulate) if name else None

    def _do_site_here(self, m: Any, source: str, simulate: bool) -> Reply:
        """"Open Classroom" while one of the profiles is in front: stay in that profile."""
        known, site = dict(self._owner.chrome), site_called(m["x"])
        if not known or site is None or not site.follows or simulate:
            return None
        email = self.profiles.in_front(list(known.values()))
        name = next((k for k, v in known.items() if v == email), "") if email else ""
        return self._show(name, email, site, source, simulate) if name else None

    # --- Google Classroom ------------------------------------------------------------------

    def _class_account(self) -> tuple[str, str] | None:
        """(profile name, account) in which Classroom always opens, if the owner chose one."""
        known, name = dict(self._owner.chrome), self._owner.classroom
        found = next((k for k in known if squash(k) == squash(name)), "") if name else ""
        return (found, known[found]) if found else None

    def _school(
        self, preview: str, run: Callable[[str, str], ExecutionResult], source: str,
        simulate: bool, *, action: str = "open_classroom",
        note: str = "Only opens pages. Submits and writes nothing.",
    ) -> Reply:
        account = self._class_account()
        if account is None:
            return WorkflowReply(
                "I do not know which Chrome profile has your Classroom. Set classroom_profile in "
                "data/profile.toml."
            )
        name, email = account
        return self._propose(
            action, f"{preview} in Google Classroom", lambda: run(_said_name(name), email),
            source, simulate, note,
        )

    def _do_classroom(self, _m: Any, source: str, simulate: bool) -> Reply:
        account = self._class_account()
        if account is None:
            return None  # As before: like every other site.
        return self._show(*account, site_called("classroom"), source, simulate)

    def _do_to_do(self, m: Any, source: str, simulate: bool) -> Reply:
        word = (m["w"] or "").lower()
        which = ("missing" if word in {"missing", "missed", "late", "overdue"} else
                 "done" if word in {"completed", "done", "finished", "submitted", "turned in"}
                 else "assigned")
        return self._school(
            f"show your {which} work", lambda n, e: self.classroom.to_do(n, e, which), source,
            simulate,
        )

    def _do_download(self, m: Any, source: str, simulate: bool) -> Reply:
        g = m.groupdict()
        work, words = (g.get("a") or "").strip(), (g.get("c") or "").strip()
        if not work and (simulate or not self.classroom.in_front()):
            if g.get("s"):
                return None  # "Save this" belongs to Word and Notepad.
            return WorkflowReply("Open the assignment in Classroom first, or say, download lab 5 "
                                 "of machine learning.")
        return self._school(
            f"download {work or 'the files of this assignment'}{f' of {words}' if words else ''}",
            lambda n, e: self.classroom.download(n, e, work, words), source, simulate,
            action="download_file", note="Saves the attached files in your Downloads folder.",
        )

    def _do_class_file(self, _m: Any, source: str, simulate: bool) -> Reply:
        if simulate or not self.classroom.in_front():
            return None
        return self._school("open the attached file", self.classroom.open_file, source, simulate)

    def _do_class_part(self, m: Any, source: str, simulate: bool) -> Reply:
        part = "people" if re.match(r"people|classm|stud|teach", m["w"], re.I) else "classwork"
        return self._class(m["c"], source, simulate, part)

    def _class(self, words: str, source: str, simulate: bool, part: str = "") -> Reply:
        words = words.strip()
        return self._school(
            f"open {words}{f', {part},' if part else ''}",
            lambda n, e: self.classroom.open_class(n, e, words, part), source, simulate,
        )

    def _do_a_class(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._class(m["c"], source, simulate)

    def _do_class_work(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._work(m["a"].strip(), m["c"].strip(), source, simulate)

    def _work(self, work: str, words: str, source: str, simulate: bool) -> Reply:
        return self._school(
            f"open {work}{f' of {words}' if words else ''}",
            lambda n, e: self.classroom.open_work(n, e, work, words), source, simulate,
        )

    def _do_in_classroom(self, m: Any, source: str, simulate: bool) -> Reply:
        """"Open machine learning in Classroom", or "open lab 5 in Classroom"."""
        words = m["x"].strip()
        if re.fullmatch(_WORK, words, re.IGNORECASE) and re.search(r"\d|latest|newest|last|recent",
                                                                  words, re.IGNORECASE):
            return self._work(words, "", source, simulate)
        return self._class(words, source, simulate)

    def _do_class_here(self, m: Any, source: str, simulate: bool) -> Reply:
        """A bare "open machine learning" or "open lab 5" while Classroom is in front."""
        words = m["x"].strip()
        if simulate or self._class_account() is None or _NOT_A_CHAT_RE.search(words):
            return None
        if site_called(words) or place_id(words):
            return None
        meant = self.classroom.knows(words)  # Everything else is a file or an app, as always.
        everyday = self.session.get_everyday()
        if squash(everyday.apps.find(words).display_name) == squash(words):
            return None  # An app with exactly that name.
        if meant == "work":
            return self._work(words, "", source, simulate)
        return self._class(words, source, simulate) if meant else None

    # --- Spotify ---------------------------------------------------------------------------

    def _media(
        self, preview: str, run: Callable[[], ExecutionResult], source: str, simulate: bool
    ) -> WorkflowReply:
        return self._propose(
            "media_control", preview, run, source, simulate, "Uses your Spotify app."
        )

    def _do_liked(self, m: Any, source: str, simulate: bool) -> Reply:
        play = bool(re.match(r"play|put|start|shuffle", m["v"], re.IGNORECASE))
        return self._media(f"{'play' if play else 'open'} your liked songs",
                           lambda: self.remote.playlist("Liked Songs", play), source, simulate)

    def _do_playlist(self, m: Any, source: str, simulate: bool) -> Reply:
        words = (m["x"] or m.groupdict().get("x2") or "").strip()
        words = re.sub(r"^(?:my|the)\s+|\s+(?:one)$", "", words, flags=re.IGNORECASE)
        if re.search(r"\byou\s?tube\b", words, re.IGNORECASE):
            return None
        play = bool(re.match(r"play|put|start|shuffle", m["v"], re.IGNORECASE))
        named = f"the playlist {words}" if words else "your playlist"

        def _run() -> ExecutionResult:
            res = self.remote.playlist(words, play)
            if play and words and res.error_code == "not_found":  # Not the owner's own one.
                everyday = self.session.get_everyday()
                return everyday._writer.play_song("spotify", f"{words} playlist")
            return res

        return self._media(f"{'play' if play else 'open'} {named}", _run, source, simulate)

    def _do_shuffle(self, m: Any, source: str, simulate: bool) -> Reply:
        off = bool(m["no"]) or "off" in {(m["s"] or "").lower(), (m["s2"] or "").lower()}
        return self._media(f"turn shuffle {'off' if off else 'on'}",
                           lambda: self.remote.shuffle(not off), source, simulate)

    def _do_repeat_song(self, m: Any, source: str, simulate: bool) -> Reply:
        off = bool(m["no"]) or "off" in {(m["s"] or "").lower(), (m["s2"] or "").lower()}
        mode = "off" if off else "one" if m["one"] or m["one2"] else "on"
        return self._media(f"turn repeat {'off' if off else 'on'}",
                           lambda: self.remote.repeat(mode), source, simulate)

    def _do_like(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._media("add this song to your liked songs", self.remote.like, source, simulate)

    def _do_song_step(self, m: Any, source: str, simulate: bool) -> Reply:
        word = next(m[k] for k in ("w", "w2", "w3", "w4", "w5") if m[k]).lower()
        if m["w3"] or m["w5"]:  # Only "next" or "skip": clear only while Spotify is there.
            if self.session.get_everyday()._front_app().app_id != "spotify":
                return None
        return self._song(1 if word in {"next", "skip"} else -1, source, simulate)

    # --- AI apps ---------------------------------------------------------------------------

    def _ai(self, m: Any) -> tuple[str, str, Reply]:
        """(place, app ID, what to say instead). Without a name, the AI app in front is meant."""
        everyday = self.session.get_everyday()
        said = m.groupdict().get("a") or ""
        place = place_id(said) if said else everyday._front_place()
        if place not in PROMPT_APPS:
            if said:
                return "", "", WorkflowReply(
                    "I can do that in ChatGPT, Claude, Gemini and Antigravity."
                )
            return "", "", WorkflowReply(
                "In which app? Please say it again with ChatGPT, Claude, Gemini or Antigravity."
            )
        app_id = everyday._app_for(place)
        if not app_id:
            return "", "", WorkflowReply("I could not find that app on this laptop.")
        return place, app_id, None

    def _do_new_chat(self, m: Any, source: str, simulate: bool) -> Reply:
        place, app_id, instead = self._ai(m)
        return instead or self._propose(
            "new_chat", f"open a new chat in {_shown(place)}",
            lambda: self.remote.new_chat(place, app_id), source, simulate, "Sends nothing.",
        )

    def _do_new_project(self, m: Any, source: str, simulate: bool) -> Reply:
        place, _, instead = self._ai(m)
        if instead is not None:
            return instead
        g = m.groupdict()
        name = (g.get("n") or g.get("n2") or "").strip(" .\"'")
        if not name and place != "antigravity":
            if simulate:
                return WorkflowReply("[SIMULATION] I would ask for the project's name.")
            self._naming = (place, self._clock() + _WAIT_S)
            return WorkflowReply("What should I call it?")
        return self._project(place, name, source, simulate)

    def _project(self, place: str, name: str, source: str, simulate: bool) -> WorkflowReply:
        app_id = self.session.get_everyday()._app_for(place)
        name = name[:1].upper() + name[1:]
        what = ("open a new Antigravity window for a project" if place == "antigravity"
                else f"create the project {name} in {_shown(place)}")
        return self._propose(
            "new_project", what, lambda: self.remote.new_project(place, app_id, name), source,
            simulate, "Creates it in your account with that app.",
        )

    # --- WhatsApp --------------------------------------------------------------------------

    def chat_name(self, said: str, *, near: bool = False) -> str:
        """The name WhatsApp shows, when the owner calls this chat something else.

        `near` also takes a misheard name of about the same length. Only for opening a chat:
        a message must never go to somebody whose name is merely similar.
        """
        known = dict(self._owner.chats)
        key = squash(said)
        name = next((k for k in known if squash(k) == key), "")
        if near and not name:
            alike = {k: v for k, v in known.items() if abs(len(squash(k)) - len(key)) <= 1}
            name = nearest(said, alike, 0.65)
        return known[name] if name else said

    def _chat(self, name: str, source: str, simulate: bool, said: str = "") -> Reply:
        said = (said or name)[:1].upper() + (said or name)[1:]
        app_id = self.session.get_everyday().apps.find("whatsapp").app_id
        if not app_id:
            return WorkflowReply("I could not find WhatsApp on this laptop.")

        def _run() -> ExecutionResult:
            res = self.messenger.open_chat(app_id, name)
            if said.lower() == name.lower() or res.status not in _GOOD:
                return res
            return replace(res, message=f"Opened {said} in WhatsApp.")  # The owner's own word.

        return self._propose(
            "open_chat", f"open {said} in WhatsApp", _run, source, simulate,
            "Searches the name and opens the first chat. Writes nothing.",
        )

    def _do_chat(self, m: Any, source: str, simulate: bool) -> Reply:
        said = re.sub(r"^(?:my|the|chat (?:of|with))\s+", "", m["x"].strip(), flags=re.IGNORECASE)
        if squash(said) in _WHATSAPP_PARTS:
            return None
        return self._chat(self.chat_name(said, near=True), source, simulate, said)

    def _do_chat_here(self, m: Any, source: str, simulate: bool) -> Reply:
        """"Open Ravi": a chat the owner listed, or any name while WhatsApp is in front."""
        said, known = m["x"].strip(), dict(self._owner.chats)
        name = next((k for k in known if squash(k) == squash(said)), "")
        if name:
            return self._chat(known[name], source, simulate, said)
        everyday = self.session.get_everyday()
        if squash(everyday._front_app().display_name) not in {"whatsapp", "whatsappweb"}:
            return None
        if len(said.split()) > 4 or _NOT_A_CHAT_RE.search(said) or place_id(said):
            return None
        if site_called(said) or not m["g"] and everyday.apps.find(said).app_id:
            return None  # An app or a site with that name.
        return self._chat(self.chat_name(said, near=True), source, simulate, said)


def _shown(place: str) -> str:
    return {"chatgpt": "ChatGPT", "claude": "Claude", "gemini": "Gemini",
            "antigravity": "the Antigravity IDE"}[place]


