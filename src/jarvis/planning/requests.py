"""Everyday requests beyond apps: reminders, lists, pages, media, screen, lookups and messages.

Every rule matches a whole sentence of a fixed shape, so a question, a story or a negation that
only mentions one never starts anything. The language model never reaches this module. Whatever
changes something is proposed through the one `AutomationController` gate.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis.automation.apps import squash
from jarvis.automation.catalog import SUPPORTED_BROWSER_IDS, app_name
from jarvis.automation.desktop import DesktopProtocol, RealDesktop
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.whatsapp import MessengerProtocol, RealWhatsApp
from jarvis.commands.router import strip_request_wrapper
from jarvis.commands.utilities import _replace_spoken_numbers
from jarvis.core.exceptions import JarvisError
from jarvis.online import calendar, news, weather
from jarvis.personal.reminders import ReminderClock
from jarvis.personal.store import PersonalStore
from jarvis.personal.when import say_day, say_time, say_when, take_when
from jarvis.personal.words import content_words, to_you
from jarvis.planning.app_requests import AppRequests
from jarvis.planning.hindi import to_english
from jarvis.planning.open_files import OpenFiles
from jarvis.planning.planner import is_allowed_plan
from jarvis.planning.spoken import (
    PROMPT_APPS,
    WINDOW_KINDS,
    WRITE_PLACES,
    SpokenAction,
    _tidy_end,
    is_harmless_request,
    place_id,
    tidy,
)
from jarvis.planning.workflow import WorkflowReply
from jarvis.runtime.phrases import SILENT, parse_screen_command
from jarvis.skills.quiz import MAX_QUESTIONS, Quiz

Reply = WorkflowReply | None
_WAIT_S = 90.0  # How long a question of JARVIS' own ("When?") waits for its answer.
_DRAFT_S = 300.0  # How long "send it" may mean the last WhatsApp message written.
_QUIZ_S = 600.0
_PAGE_CHARS = 12_000

_WA = r"what'?s\s?(?:app|up|ab|apps)"
_SAY = r"(?:\s*[:,-]+\s*|\s+(?:that|saying|and say)\s*[:,]?\s+|\s+)"
_LIST = r"(?:(?:to[\s-]?do|shopping|grocery|task)\s+)?list"
_BROWSER_PAGE = r"(?:web\s?)?(?:page|article|website|web\s?site|tab|site)"
_ORDER = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
_NOT_A_TAB_NAME_RE = re.compile(
    r"^(?:next|previous|last|new|other|same|right|left|closed|this|that|current|\d+|one|two|three|"
    r"four|five|six|seven|eight|nine|ten|first|second|third|fourth|fifth|sixth|seventh|eighth|"
    r"ninth|tenth)(?:\s+(?:browser|chrome|edge|closed))?$", re.IGNORECASE,
)
_SECRET_RE = re.compile(
    r"\b(?:passwords?|passcode|pin|otp|cvv|(?:card|account|aadhaar|aadhar|pan) number)\b",
    re.IGNORECASE,
)
_ASKED_RE = re.compile(r"^\W*(?:please\s+|jarvis\W+)*(?:(?:can|could|would|will)\s+(?:you|we)|"
                       r"(?:what|which)\s+(?:assignments?|home\s?works?))\b",
                       re.IGNORECASE)

# (method, asks for something to be done, pattern). The first match wins.
_RULES: tuple[tuple[str, bool, str], ...] = (
    ("repeat", False,
     r"(?:repeat(?: (?:that|it|this|yourself))?(?: again| once more)?|say (?:that|it)(?: again| "
     r"once more)?|(?:sorry,? )?what did you (?:just )?say|come again|pardon(?: me)?|once more)"),
    ("abilities", False,
     r"what (?:all |else |things )?can you do(?: for me)?|what can i (?:say|ask)(?: you)?|"
     r"what (?:are your (?:abilities|features|commands)|do you do)|how can you help(?: me)?|"
     r"(?:tell me|show me) what you can do"),
    ("alarm", True, r"wake\s+me(?:\s+up)?\b\s*(?P<x>.*)"),
    ("alarm", True, r"(?:set|start|put)(?:\s+up)?\s+(?:an?\s+|the\s+|my\s+)?alarm\b\s*(?P<x>.*)"),
    ("reminders", False,
     r"(?:what(?:'s| are| is)|show(?: me)?|read(?: me)?|tell me|list|do i have)\s+(?:any |my |the "
     r"|all |upcoming )*(?:reminders?|alarms?)(?: do i have)?"),
    ("cancel_reminder", True,
     r"(?:cancel|delete|remove|turn off|switch off|clear|forget)\s+(?P<all>all\s+)?(?:(?:of|my|the|"
     r"that|this)\s+)*(?P<x>.*?)\s*\b(?P<k>reminder|alarm)s?\b\s*(?P<y>.*)"),
    ("snooze", True, r"(?:snooze|remind me again)\b(?:\s+(?:it|the alarm))?\s*(?P<x>.*)"),
    ("remind", True, r"remind\s+me\b[\s,]*(?P<x>.*)"),
    ("remind", True, r"(?:set|create|make|add)\s+(?:an?\s+|the\s+)?reminder\b[\s,]*(?P<x>.*)"),
    # The list
    ("list_add", True, 
     rf"(?:add|put|write)\s+(?P<x>.+?)\s+(?:to|on|in|into)\s+(?:my|the)\s+{_LIST}"),
    ("list_add", True, r"remember\s+to\s+(?P<x>.+)"),
    ("list_read", False,
     rf"(?:read|show|tell|check)(?: me| out)?\s+(?:me\s+)?(?:what is on\s+)?(?:my|the)\s+{_LIST}|"
     rf"what(?:'s| is)(?: there)?\s+(?:on|in)\s+(?:my|the)\s+{_LIST}"),
    ("list_remove", True,
     rf"(?:remove|delete|take|cross|strike|tick)\s+(?P<x>.+?)\s+(?:from|off|out of)\s+(?:of\s+)?"
     rf"(?:my|the)\s+{_LIST}|mark\s+(?P<x2>.+?)\s+(?:as\s+)?(?:done|finished|complete)"),
    ("list_clear", True, 
     rf"(?:clear|empty|erase|delete|reset)\s+(?:my|the)\s+(?:whole\s+)?{_LIST}"),
    # Facts
    ("city", True, r"(?:my city is|i live in|set my city to)\s+(?P<x>[^\d]{2,40})"),
    ("remember", True,
     r"(?:please\s+)?(?:remember|note|keep in mind|do not forget|don'?t forget)\s+that\s+"
     r"(?P<x>.+)"),
    ("remember", True, r"remember\s+(?P<x>(?:my|our|i|we)\s+.+)"),
    ("facts", False,
     r"(?:what do you remember|what have i told you|what did i (?:tell|ask) you)(?: to remember)?"
     r"(?: about me)?|tell me what you remember(?: about me)?"),
    ("fact_about", False,
     r"what (?:do you remember|did i (?:tell|say to) you) about\s+(?P<x>.+)"),
    ("forget_all", True, r"forget (?:everything|all)(?: (?:that )?(?:you remember|i told you))?"),
    ("forget", True,
     r"forget\s+(?:that|about|what i (?:said|told you) about)\s+(?!(?:it|this|that)$)(?P<x>.+)"),
    # Own shortcuts
    ("shortcut_add", True,
     r"when(?:ever)?\s+i\s+say\s+[\"']?(?P<k>[^,\"']{2,40}?)[\"']?\s*,\s*(?:then\s+|please\s+|you\s+"
     r"(?:should\s+|must\s+)?)*(?P<x>.+)"),
    ("shortcut_add", True,
     r"when(?:ever)?\s+i\s+say\s+[\"']?(?P<k>[^,\"']{2,40}?)[\"']?\s+(?:then\s+|please\s+)*"
     r"(?P<x>(?:open|launch|start|play|minimi[sz]e|maximi[sz]e|set|search|put|switch to|read|make|"
     r"close|send|write|lock)"
     r"\s.+)"),
    ("shortcuts", False,
     r"(?:what|which|show(?: me)?|read|list)(?: are)?\s+(?:my |all )*shortcuts(?: do i have)?"),
    ("shortcut_forget", True,
     r"(?:forget|remove|delete|cancel)\s+(?:the |my )?(?:shortcut\s+(?P<x>.+)|(?P<x2>.+?)\s+"
     r"shortcut)"),
    # Volume and brightness
    ("volume", True,
     r"(?:(?:set|turn|change|put|make|keep|raise|increase|lower|reduce|decrease)\s+)?(?:the\s+|my\s+"
     r")?(?:windows\s+|system\s+|laptop\s+)?(?:volume|sound)(?:\s+level)?\s*(?:up\s+|down\s+)?"
     r"(?:to\s+|at\s+|on\s+|=\s*)?(?P<x>\d{1,3}|full|max(?:imum)?|half|min(?:imum)?)\s*"
     r"(?:%|per\s?cent)?"),
    ("volume", True, r"(?P<x>full|max(?:imum)?|half)\s+volume"),
    ("brightness_to", True,
     r"(?:(?:set|turn|change|put|make|keep|raise|increase|lower|reduce|decrease)\s+)?(?:the\s+|my\s+"
     r")?(?:screen\s+)?brightness(?:\s+level)?\s*(?:up\s+|down\s+)?(?:to\s+|at\s+|on\s+|=\s*)?"
     r"(?P<x>\d{1,3}|full|max(?:imum)?|half|min(?:imum)?)\s*(?:%|per\s?cent)?|"
     r"(?P<x2>full|max(?:imum)?|half)\s+brightness"),
    ("brightness_step", True,
     r"(?:make|turn)\s+(?:the |my )?(?:screen|display|laptop)\s+(?:(?:a (?:bit|little)|much)\s+)?"
     r"(?P<w>darker|dimmer|dim|brighter|lighter|bright)(?:\s+a (?:bit|little))?|"
     r"(?P<w2>increase|raise|turn up|decrease|reduce|lower|turn down|dim)\s+(?:the |my )?(?:screen "
     r"|display )?(?:brightness|screen|display)(?:\s+a (?:bit|little))?|"
     r"(?:the )?(?:screen )?brightness\s+(?P<w3>up|down)"),
    # Pages and tabs
    ("scroll", True,
     r"scroll(?:\s+(?:the |this )?(?:page|screen|it|this))?(?:\s+(?P<w>down|up|downwards|upwards))?"
     r"(?:\s+(?:to|till)\s+(?:the\s+)?(?:very\s+)?(?P<e>top|bottom|end|start|beginning))?"
     r"(?:\s+(?:a (?:bit|little)|more|further))*"),
    ("scroll", True,
     r"(?:go|jump|take me)\s+to\s+the\s+(?:very\s+)?(?P<e>top|bottom|end|beginning)(?:\s+of\s+"
     r"(?:the|this)\s+(?:page|document))?|page\s+(?P<w>down|up)"),
    ("page_move", True,
     r"(?:go|take me|navigate)\s+(?P<w>back|forward)(?:\s+(?:(?:one|a)\s+page|to\s+(?:the\s+)?"
     r"(?:previous|last|next)\s+page))?|(?:go to (?:the )?)?(?P<w2>previous)\s+page"),
    ("refresh", True,
     r"(?:refresh|reload)(?:\s+(?:the |this |my )?(?:web\s?)?(?:page|tab|website|site|it|this|"
     r"browser))?"),
    ("reopen_tab", True,
     r"(?:re-?open|open|restore|bring back)\s+(?:the\s+|my\s+|that\s+)?(?:last\s+|recently\s+)*"
     r"closed\s+tab|undo\s+(?:the\s+)?clos(?:e|ed|ing)\s+(?:the\s+)?tab"),
    ("close_tab", True, r"(?:close|shut)\s+(?:(?:this|the|that|my|current)\s+)*tab"),
    ("named_tab", True,
     r"(?:switch|go|move|jump|change|take me)\s+(?:back\s+|over\s+)?to\s+(?:the\s+|my\s+)?"
     r"(?P<x>.+?)\s+tab|(?:open|show(?: me)?|find)\s+(?:the|my)\s+(?P<x2>.+?)\s+tab"),
    # Music and videos
    ("next_song", True,
     r"(?:play\s+|skip to\s+|go to\s+)?(?:the\s+)?next\s+(?:song|track|music)|"
     r"skip(?:\s+(?:this|the|that))?\s+(?:song|track|one)|change the song"),
    ("previous_song", True,
     r"(?:play\s+|go (?:back )?to\s+)?(?:the\s+)?(?:previous|last)\s+(?:song|track|music)"),
    ("pause_video", True,
     r"(?:pause|stop|halt)\s+(?:the |this |that )?(?:youtube\s+)?(?:video|youtube|movie)"),
    ("resume_video", True,
     r"(?:resume|continue|unpause|play)\s+(?:the |this |that )?(?:youtube\s+)?video(?:\s+again)?"),
    ("play_video", True,
     r"(?:play|open|start|watch|click)\s+(?:on\s+)?(?:the\s+)?(?P<n>first|second|third|fourth|fifth)"
     r"\s+(?:video|youtube video|result)(?:\s+(?:on|from|in)\s+youtube)?"),
    # Windows
    ("side_by_side", True,
     r"(?:put|open|show|place|arrange|keep)\s+(?P<a>.+?)\s+and\s+(?P<b>.+?)\s+side\s+by\s+side"),
    ("layout", True,
     r"(?:put|place|move|snap|keep|open)\s+(?P<a>.+?)\s+(?:on|to|at|in)\s+(?:the\s+)?(?P<s>left|"
     r"right)(?:\s+(?:hand\s+)?(?:side|half))?(?:(?:\s*,\s*|\s+and\s+)+(?:(?:put|move|place)\s+)?"
     r"(?P<b>.+?)\s+(?:on|to|at|in)\s+(?:the\s+)?(?P<s2>left|right)(?:\s+(?:hand\s+)?(?:side|half))"
     r"?)?"),
    ("screenshots", True, r"(?:open|show(?: me)?)\s+(?:my\s+|the\s+)?(?:last\s+)?screen\s?shots?"
                          r"(?:\s+folder)?"),
    ("screenshot", True,
     r"(?:(?:take|capture|grab|get)\s+(?:me\s+)?(?:a\s+|the\s+)?)?(?:screen\s?shot|screen capture|"
     r"picture of (?:the|my) screen)(?:\s+of\s+(?:the|my|this)\s+screen)?"),
    ("lock", True, r"lock\s+(?:(?:the|my|this)\s+)?(?:laptop|computer|pc|system|screen|windows)"),
    ("edit", True,
     r"(?P<c>save|copy|paste|undo|redo)(?:\s+(?:this|that|it|(?:the|my|this)\s+(?:file|document|"
     r"text|work|selection)))?(?:\s+(?:in|into|to)\s+(?P<p>word|note\s?pad))?|"
     r"(?P<c2>select)\s+(?:all|everything)(?:\s+(?:the )?text)?"
     r"(?:\s+in\s+(?P<p2>word|note\s?pad))?"),
    # Reading and study
    ("summary", False,
     rf"(?:summari[sz]e|give me a summary of|sum up)\s+(?:(?P<page>(?:this|the|that|the open|the "
     rf"current|current)\s+{_BROWSER_PAGE})|(?P<sel>(?:the |this |that )?(?:selected|highlighted)?"
     r"\s*(?:text|selection|paragraph))|(?P<doc>(?:this|the|my)\s+(?:word\s+)?document)|"
     r"(?P<any>this|that|it))"),
    ("quiz", False,
     r"(?:ask|quiz|test|give)\s+me\s*(?:(?P<n>\d{1,2}|a few|some)\s+)?(?:quiz\s+)?"
     r"(?:questions?\s+)?"
     r"(?:from|on|about|using)\s+(?P<x>.+)|(?:start a )?quiz\s+(?:from|on)\s+(?P<x2>.+)"),
    ("dictation", True,
     r"(?:start|begin|take)\s+(?:a\s+|the\s+)?(?:long\s+)?dictation(?:\s+(?:in|into|on)\s+(?P<x>.+))"
     r"?"),
    ("no_dictation", False, r"(?:stop|end|finish)\s+(?:the\s+)?dictation"),
    ("no_quiz", False, r"(?:stop|end|finish|quit)\s+(?:the\s+)?quiz"),
    # Lookups
    ("news", False,
     r"(?:(?:what(?:'s| is| are)|tell(?: me)?|read(?: me| out)?|give me|show(?: me)?)\s+)?"
     r"(?:(?:the|today'?s|some|me|latest|top|new|breaking)\s+)*(?:news|headlines)(?:\s+headlines)?"
     r"(?:\s+(?:today|for today|of today))?(?:\s+(?:about|on|for|in|of)\s+(?P<x>.+))?"),
    ("weather", False,
     r"(?:(?:what(?:'s| is| will)?|how(?:'s| is| will)?|tell me|show(?: me)?|give me|check)\s+)?"
     r"(?:the\s+)?(?:(?P<d>today|tomorrow)(?:'s)?\s+)?(?:weather|temperature)"
     r"(?:\s+(?:report|forecast|update|like|be|going to be|outside|right now|now))*(?P<x>\s+.+)?"),
    ("weather", False,
     r"(?:will|is)\s+it\s+(?:going to\s+)?(?:be\s+)?"
     r"(?:rain|raining|hot|cold|sunny|snow|snowing|warm)"
     r"(?:\s+(?:outside|now|right now))?(?P<x>\s+.+)?"),
    ("weather", False,
     r"(?:how\s+(?:hot|cold|warm)\s+is\s+it|do i need an umbrella)(?:\s+(?:outside|now))?"
     r"(?P<x>\s+.+)?"),
    ("agenda", False,
     r"(?:what|which\s+(?:events|meetings|classes))\s+do\s+i\s+have(?:\s+(?:on|for|planned|"
     r"scheduled|to do))*(?P<x>\s+.+)?|what(?:'s| is)\s+(?:(?:on|in)\s+)?my\s+(?:calendar|schedule|"
     r"agenda|day)(?:\s+(?:for|on|like))*(?P<x2>\s+.+)?|(?:read|show|check|tell)(?:\s+me)?\s+my\s+"
     r"(?:calendar|schedule|agenda)(?:\s+(?:for|on))?(?P<x3>\s+.+)?|do\s+i\s+have\s+(?:anything|any\s"
     r"+(?:meetings?|events?|class(?:es)?|plans))(?:\s+(?:on|planned|for))*(?P<x4>\s+.+)?"),
    # WhatsApp
    ("message", True,
     rf"(?:write|type|draft|send|say)\s+(?:an?\s+)?(?:message\s+)?to\s+(?P<c>[^,:]{{1,40}}?)\s+"
     rf"(?:on|in|via|through|using)\s+{_WA}{_SAY}(?P<x>.+)"),
    ("message", True,
     rf"(?:message|text|tell)\s+(?P<c>[^,:]{{1,40}}?)\s+(?:on|in|via|through|using)\s+{_WA}{_SAY}"
     r"(?P<x>.+)"),
    ("message", True,
     rf"(?:send|write)\s+(?:an?\s+)?{_WA}(?:\s+message)?\s+to\s+(?P<c>[^,:]{{1,40}}?)"
     r"(?:\s*[:,-]+\s*|\s+(?:that|saying|and say)\s+)(?P<x>.+)"),
    ("message", True,
     rf"{_WA}\s+(?P<c>[^,:]{{1,40}}?)(?:\s*[:,-]+\s*|\s+(?:that|saying|and say)\s+)(?P<x>.+)"),
    ("message", True,
     rf"(?:write|type|draft|send|say)\s+(?P<x>.+?)\s+to\s+(?P<c>[^,:]{{1,40}}?)\s+(?:on|in|via|"
     rf"through|using)\s+{_WA}"),
    ("send_message", True,
     rf"send\s+(?:it|this|that|(?:the|my|this|that)\s+message)(?:\s+(?:on|in|via)\s+(?P<w>{_WA})|"
     r"\s+to\s+(?P<c>.{1,40}?))?"),
    ("language", True,
     r"(?:(?:speak|listen|talk|understand)(?:\s+(?:to me|in|for|to))*|(?:switch|change)"
     r"(?:\s+(?:the )?language)?"
     r"\s+to)\s+(?P<x>hindi|english)(?:\s+mode)?|(?P<x2>hindi|english)\s+mode"),
)
_COMPILED = [
    (name, acts, re.compile(rf"^(?:{pattern})$", re.IGNORECASE | re.DOTALL))
    for name, acts, pattern in _RULES
]
# What an own shortcut may contain. Nothing that closes, sends, writes, locks or saves.
_SHORTCUT_RULES = frozenset({
    "volume", "brightness_to", "brightness_step", "weather", "news", "agenda", "list_read",
    "reminders", "layout", "side_by_side", "next_song", "refresh",
})
_SHORTCUT_KINDS = (WINDOW_KINDS - {"close_application"}) | {"search", "play", "pause", "resume"}

ABILITIES = (
    "I can open, close and arrange apps, open your files and folders, and search the web. "
    "I can play songs and videos. "
    "I can scroll pages, switch tabs, and change volume and brightness. "
    "I can set reminders and alarms, keep your list, and remember facts. "
    "I can tell you the weather, the news and what you have today. "
    "I can write for you, take dictation, summarize the open page and quiz you. "
    "Which one would you like to try?"
)


def _core(text: str) -> list[str]:
    """The sentence without greeting and politeness, in a careful and in a stronger form."""
    plain = strip_request_wrapper(text).strip(" .!?,")
    both = [plain, _tidy_end(tidy(text))]
    return list(dict.fromkeys(re.sub(r"\s+", " ", c.replace("’", "'")) for c in both if c))


_QUESTION_START_RE = re.compile(
    r"(?:what|who|whom|whose|when|where|why|how|which|is|are|was|were|do|does|did|can|could|"
    r"would|will|should|tell me|explain)\b", re.IGNORECASE,
)


class EverydayRequests:
    """Recognizes one new request and answers it. Returns None when it is something else."""

    def __init__(
        self,
        session: Any,
        *,
        store: PersonalStore | None = None,
        desktop: DesktopProtocol | None = None,
        messenger: MessengerProtocol | None = None,
        files: OpenFiles | None = None,
        remote: Any = None,
        profiles: Any = None,
        now: Callable[[], datetime] = datetime.now,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.session = session
        self.config = session.config
        self.store = store or PersonalStore(self.config.data_dir / "personal.json")
        self._now = now
        self._clock = clock
        self._halted = False
        windows = session.get_automation().windows
        self.desktop = desktop or RealDesktop(windows, stopped=lambda: self._halted)
        self.messenger = messenger or RealWhatsApp(windows, stopped=lambda: self._halted)
        self.clock = ReminderClock(self.store, self._remind_now, now=now)
        self.files = files or OpenFiles(session, clock=clock)
        self.apps = AppRequests(
            session, self._propose, messenger=self.messenger, remote=remote, profiles=profiles,
            song=self._song, is_request=self._is_request, clock=clock,
            stopped=lambda: self._halted,
        )
        self.dictating = ""  # The place dictated text goes to, "" when dictation is off.
        self.quiz: Quiz | None = None
        self._quiz_until = 0.0
        self._question: tuple[str, str, float] | None = None  # ("remind" | "alarm", text, until)
        self._dictated_some = False  # The next part then starts after a space.
        self._draft: tuple[str, str, float] | None = None  # WhatsApp: (contact, text, time)
        self._held: list[tuple[str, bool]] = []  # Reminders that came up while Windows was locked.

    @property
    def _ctrl(self) -> Any:
        return self.session.get_automation()

    # --- Life cycle ------------------------------------------------------------------------

    def start(self) -> None:
        """Watch for saved reminders. Called by the real app, and when one is added."""
        self.store.read(lambda _d: None)
        if self.store.problem:
            self.session.show(f"JARVIS: {self.store.problem}")
            self.store.problem = ""
        self.clock.start()

    def close(self) -> None:
        self.end_modes()
        self.clock.close()

    def cancel(self) -> None:
        """Stop what is running. Saved reminders and lists stay."""
        self._halted = True
        self._draft = None
        self.end_modes()

    def end_dictation(self) -> bool:
        """The conversation ended. False when nothing was being dictated."""
        was, self.dictating = bool(self.dictating), ""
        return was

    def end_modes(self) -> None:
        self.dictating, self.quiz, self._question = "", None, None
        self.files.forget()
        self.apps.forget()

    def back_from_lock(self) -> None:
        held, self._held = self._held, []
        for words, _ in held:
            self.session.show(f"\n[REMINDER] {words}")
        if held:
            self.session.say("While the laptop was locked: " + " ".join(w for w, _ in held))

    def _remind_now(self, words: str, alarm: bool) -> None:
        from jarvis.runtime.manager import _soft_beep

        _soft_beep()
        if self.session.quiet:  # Locked: only the sound, because others could listen.
            if all(words != w for w, _ in self._held):
                self._held.append((words, alarm))
            return
        self.session.show(f"\n\a[{'ALARM' if alarm else 'REMINDER'}] {words}")
        self.session.say(words)

    # --- Entry points ----------------------------------------------------------------------

    def in_progress(self, text: str, source: str) -> Reply:
        """A ringing alarm, dictation, a quiz or an open question gets the words first."""
        said = strip_request_wrapper(text).strip(" .!?,").lower()
        if self.clock.ringing and re.fullmatch(
            r"(?:ok(?:ay)?[, ]+)?(?:stop|stop it|stop the alarm|turn (?:it|the alarm) off|"
            r"turn off the alarm|i(?:'m| am) (?:up|awake)|enough|dismiss)", said,
        ):
            self.clock.silence()
            self._ctrl.cancel_pending()
            return WorkflowReply("The alarm is off.")
        if said in {"stop", "halt", "emergency stop", "cancel", "abort", "never mind"}:
            return None  # The normal stop and cancel, which also end the modes below.
        if self.dictating and source == "voice":
            return self._dictated(text, said)
        if self.quiz is not None:
            if self._clock() > self._quiz_until:
                self.quiz = None
            else:
                return self._quiz_answer(text, said)
        if self._question is not None:
            kind, about, until = self._question
            self._question = None
            when, left = take_when(said, self._now(), morning=kind == "alarm")
            if self._clock() <= until and when is not None and not left:
                return self._save_reminder(kind, about, when, source, False)
        return self.apps.answer(text, source) or self.files.answer(said, source)

    def _is_request(self, text: str) -> bool:
        """Would JARVIS act on this, or is it only a few words, such as a name?"""
        text = to_english(text) or text
        return bool(
            _QUESTION_START_RE.match(text)
            or parse_screen_command(text)
            or self.session.assistant.router.route(text).intent.value != "question"
            or self._shortcut_for(text) is not None
            or self.match(text)
            or self.apps.match(_core(text))
            or self.session.get_everyday().understand(text)
            or is_allowed_plan(strip_request_wrapper(text))
        )

    def match(self, text: str) -> tuple[str, bool, re.Match[str]] | None:
        for core in _core(text):
            digits = _replace_spoken_numbers(core.lower())
            for name, acts, pattern in _COMPILED:
                use = digits if name in {"volume", "brightness_to", "quiz"} else core
                if m := pattern.match(use):
                    return name, acts, m
        return None

    def handle(self, text: str, *, source: str = "typed", force_simulate: bool = False) -> Reply:
        shortcut = self._shortcut_for(text)
        if shortcut is not None:
            return self._run_shortcut(shortcut, source, force_simulate)
        asked = not text.strip().endswith("?") or bool(_ASKED_RE.match(text))
        if asked:
            self._halted = False
            if done := self.apps.handle(_core(text), source, force_simulate):
                return done
        found = self.match(text)
        if found is None:
            return (
                self._open_file(text, source, force_simulate, sure=True)
                or self._recall(text) or self._from_profile(text)
            )
        name, acts, m = found
        if acts and text.strip().endswith("?") and not _ASKED_RE.match(text):
            return None  # "Lock the laptop?" is not clearly a request.
        self._halted = False
        return getattr(self, f"_do_{name}")(m, source, force_simulate)

    def _open_file(self, text: str, source: str, simulate: bool, *, sure: bool) -> Reply:
        if text.strip().endswith("?") and not _ASKED_RE.match(text):
            return None
        return self.files.handle(_core(text), source, simulate, sure=sure)

    def open_by_name(self, text: str, *, source: str, force_simulate: bool = False) -> Reply:
        """"Open my resume": no app has that name, so it may be a file or a folder."""
        if len(text.split()) > 12 or not is_harmless_request(text):
            return None
        return self._open_file(text, source, force_simulate, sure=False)

    def _propose(
        self, action: str, preview: str, run: Callable[[], ExecutionResult], source: str,
        simulate: bool, effect: str = "",
    ) -> WorkflowReply:
        res = self._ctrl.propose_task(
            action, preview=preview, execute=run, source=source, force_simulate=simulate,
            side_effects=(effect,) if effect else (),
        )
        return WorkflowReply(res.message, res.speech_text)

    def _save(
        self, preview: str, edit: Callable[[], str], source: str, simulate: bool,
        action: str = "save_personal",
    ) -> WorkflowReply:
        """Change the owner's saved items. They stay on this laptop."""

        def _run() -> ExecutionResult:
            return ExecutionResult(ActionStatus.VERIFIED, action, edit(), dispatched=True)

        return self._propose(
            action, preview, _run, source, simulate, "Changes only what I keep on this laptop."
        )

    # --- Small answers ---------------------------------------------------------------------

    def _do_repeat(self, m: Any, source: str, simulate: bool) -> Reply:
        last = self.session.last_said
        return WorkflowReply(last or "I have not said anything yet.")

    def _do_abilities(self, m: Any, source: str, simulate: bool) -> Reply:
        return WorkflowReply(f"{ABILITIES}\nMore examples: docs/everyday_commands.md", ABILITIES)

    def _do_language(self, m: Any, source: str, simulate: bool) -> Reply:
        name = (m["x"] or m["x2"]).lower()
        if simulate:
            return WorkflowReply(f"[SIMULATION] I would listen for {name.capitalize()}.")
        self.session.set_language("hi" if name == "hindi" else "en")
        if name == "hindi":
            return WorkflowReply(
                "I am listening for Hindi now. I still answer in English. "
                "Say English mode to go back."
            )
        return WorkflowReply("I am listening for English again.")

    # --- Reminders -------------------------------------------------------------------------

    def _do_remind(self, m: Any, source: str, simulate: bool) -> Reply:
        when, left = take_when(m["x"], self._now())
        about = re.sub(r"^(?:to|that|about|for|of)\s+", "", left.strip(" ,.:"), flags=re.IGNORECASE)
        if not about:
            return WorkflowReply("What should I remind you about? Please say it with the time.")
        if when is None:
            self._question = ("remind", about, self._clock() + _WAIT_S)
            return WorkflowReply("When should I remind you? For example: at 6 pm.")
        return self._save_reminder("remind", about, when, source, simulate)

    def _do_alarm(self, m: Any, source: str, simulate: bool) -> Reply:
        when, left = take_when(m["x"], self._now(), morning=True)
        about = re.sub(r"^(?:to|for|called|named)\s+", "", left.strip(" ,."), flags=re.IGNORECASE)
        if when is None:
            if about:
                return None  # "wake me up inside" is not a time.
            self._question = ("alarm", "wake up", self._clock() + _WAIT_S)
            return WorkflowReply("For what time?")
        return self._save_reminder("alarm", about or "wake up", when, source, simulate)

    def _save_reminder(
        self, kind: str, about: str, when: Any, source: str, simulate: bool
    ) -> WorkflowReply:
        at = say_when(when.due, self._now(), when.repeat)
        alarm = kind == "alarm"

        def _edit() -> str:
            ok = self.store.add("reminders", {
                "text": about, "due": when.due.isoformat(), "repeat": when.repeat,
                "kind": "alarm" if alarm else "reminder",
            })
            if not ok:
                return "You have too many reminders. Please cancel some first."
            self.start()
            if alarm:
                return f"The alarm is set {at}."
            return f"I will remind you {at}: {to_you(about)}."

        return self._save(
            f"{'set an alarm' if alarm else 'remind you'} {at}: {about}", _edit, source, simulate
        )

    def _do_reminders(self, m: Any, source: str, simulate: bool) -> Reply:
        now = self._now()
        rows = sorted(self.store.read(lambda d: list(d["reminders"])), key=lambda r: r["due"])
        if not rows:
            return WorkflowReply("You have no reminders or alarms.")
        lines = [
            f"{to_you(r['text']) if r.get('kind') != 'alarm' else 'Alarm'}, "
            f"{say_when(datetime.fromisoformat(r['due']), now, r.get('repeat', ''))}"
            for r in rows
        ]
        more = f" And {len(lines) - 5} more." if len(lines) > 5 else ""
        head = f"You have {len(lines)}. "
        return WorkflowReply("\n".join([head.strip(), *(f"  - {x}" for x in lines)]),
                             head + ". ".join(lines[:5]) + "." + more)

    def _do_cancel_reminder(self, m: Any, source: str, simulate: bool) -> Reply:
        kind = "alarm" if m["k"].lower() == "alarm" else "reminder"
        if kind == "alarm" and self.clock.silence():
            return WorkflowReply("The alarm is off.")
        about = " ".join(p for p in (m["x"], m["y"]) if p).strip(" ,.")
        about = re.sub(r"^(?:to|about|for|at|of)\s+|\s+(?:to|about|for|at|of)$", "", about,
                       flags=re.IGNORECASE)
        rows = [
            r for r in self.store.read(lambda d: list(d["reminders"]))
            if (r.get("kind") == "alarm") == (kind == "alarm")
        ]
        if not rows:
            return WorkflowReply(f"You have no {kind}s.")
        every = bool(m["all"]) or (not about and m.string.lower().rstrip().endswith("s"))
        if every and not about:
            hits = rows
        elif about:
            when, left = take_when(f"at {about}", self._now())
            if when is None or left:
                when, left = take_when(about, self._now())
            clock_time = when.due.strftime("%H:%M") if when and not left else ""
            hits = [
                r for r in rows
                if (clock_time and r["due"][11:16] == clock_time)
                or content_words(about) and content_words(about) <= content_words(r["text"])
            ]
        else:
            hits = rows
        if not hits:
            return WorkflowReply(f"I found no {kind} like that.")
        if len(hits) > 1 and not every:
            return WorkflowReply(f"{len(hits)} {kind}s match. Say its time, or say all {kind}s.")
        gone = [(r["text"], r["due"]) for r in hits]

        def _edit() -> str:
            self.store.change(lambda d: d.update(
                reminders=[r for r in d["reminders"] if (r["text"], r["due"]) not in gone]
            ))
            return f"Cancelled {len(gone)} {kind}s." if len(gone) > 1 else (
                f"Cancelled the {kind}{'' if kind == 'alarm' else ': ' + to_you(gone[0][0])}."
            )

        return self._save(f"cancel {len(gone)} {kind}(s)", _edit, source, simulate)

    def _do_snooze(self, m: Any, source: str, simulate: bool) -> Reply:
        about = self.clock.last
        if not about:
            return WorkflowReply("There is nothing to remind you about again.")
        when, _ = take_when(m["x"] if re.search(r"\b(?:in|at|after)\b", m["x"] or "")
                            else "in 10 minutes", self._now())
        if when is None:
            return WorkflowReply("When should I remind you again?")
        was_alarm = self.clock.silence() or about == "wake up"
        kind = "alarm" if was_alarm else "remind"
        return self._save_reminder(kind, about, when, source, simulate)

    # --- The list --------------------------------------------------------------------------

    def _do_list_add(self, m: Any, source: str, simulate: bool) -> Reply:
        items = [i.strip(" .") for i in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", m["x"])
                 if i.strip(" .")]
        if re.match(r"remember\b", m.group(0), re.IGNORECASE):
            items = [m["x"].strip(" .")]
        items = [re.sub(r"^(?:some|an?|the)\s+", "", i, flags=re.IGNORECASE) for i in items]
        if not items:
            return None

        def _edit() -> str:
            for item in items:
                if not self.store.add("todo", {"text": item}):
                    return "Your list is full. Please remove something first."
            return f"Added {_and(items)} to your list."

        return self._save(f"add {_and(items)} to your list", _edit, source, simulate)

    def _do_list_read(self, m: Any, source: str, simulate: bool) -> Reply:
        items = [r["text"] for r in self.store.read(lambda d: list(d["todo"]))]
        if not items:
            return WorkflowReply("Your list is empty.")
        more = f", and {len(items) - 10} more" if len(items) > 10 else ""
        return WorkflowReply(
            "\n".join(["Your list:", *(f"  - {i}" for i in items)]),
            f"Your list has {len(items)}: {', '.join(items[:10])}{more}.",
        )

    def _do_list_remove(self, m: Any, source: str, simulate: bool) -> Reply:
        want = (m["x"] or m["x2"]).strip()
        items = [r["text"] for r in self.store.read(lambda d: list(d["todo"]))]
        exact = [i for i in items if squash(i) == squash(want)]
        words = content_words(want)
        hits = exact[:1] or [i for i in items if words and words <= content_words(i)]
        if not hits:
            return WorkflowReply(f"{want} is not on your list.")
        if len(hits) > 1:
            return WorkflowReply(f"Which one: {_or(hits[:4])}?")
        item = hits[0]

        def _edit() -> str:
            def _drop(d: dict[str, Any]) -> None:
                row = next((r for r in d["todo"] if r["text"] == item), None)
                if row is not None:
                    d["todo"].remove(row)

            self.store.change(_drop)
            return f"Took {item} off your list."

        return self._save(f"take {item} off your list", _edit, source, simulate)

    def _do_list_clear(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._erase("your whole list", {"todo": []}, source, simulate)

    def _erase(
        self, what: str, empty: dict[str, Any], source: str, simulate: bool
    ) -> WorkflowReply:
        """Losing everything at once always needs the owner's typed /confirm."""

        def _edit() -> str:
            self.store.change(lambda d: d.update(empty))
            return f"Erased {what}."

        return self._save(f"erase {what}", _edit, source, simulate, "erase_personal")

    def saved_text(self) -> str:
        """Everything kept, for the typed /saved command."""
        data = self.store.read(lambda d: {**d, "facts": list(d["facts"])})
        now = self._now()
        lines = [f"Kept in {self.store.path} (only on this laptop):"]
        for title, rows in (
            ("Reminders and alarms", [
                f"{r['text']}, "
                + say_when(datetime.fromisoformat(r["due"]), now, r.get("repeat", ""))
                for r in data["reminders"]
            ]),
            ("List", [r["text"] for r in data["todo"]]),
            ("Facts", [r["text"] for r in data["facts"]]),
            ("Shortcuts", [f"{k}: {v}" for k, v in data["shortcuts"].items()]),
            ("City", [data["city"]] if data["city"] else []),
        ):
            lines += [f"{title}:", *(f"  - {r}" for r in rows or ["nothing"])]
        lines.append("To erase all of it: /saved erase")
        if self.session.assistant.profile.name:
            lines.append("Your profile is a separate file you can edit: data/profile.toml")
        return "\n".join(lines)

    def erase_everything(self) -> str:
        empty = {"reminders": [], "todo": [], "facts": [], "shortcuts": {}, "city": ""}
        return self._erase("everything I keep for you", empty, "typed", False).text

    # --- Facts -----------------------------------------------------------------------------

    def _do_remember(self, m: Any, source: str, simulate: bool) -> Reply:
        fact = m["x"].strip(" .")
        if len(fact.split()) < 3:
            return None
        if _SECRET_RE.search(fact):
            return WorkflowReply("I do not keep passwords, codes or card and account numbers.")

        def _edit() -> str:
            today = self._now().date().isoformat()
            if not self.store.add("facts", {"text": fact, "on": today}):
                return "I am keeping too many facts already. Please let me forget some."
            return f"I will remember that {to_you(fact)}."

        return self._save(f"remember: {fact}", _edit, source, simulate)

    def _facts(self) -> list[dict[str, Any]]:
        return self.store.read(lambda d: list(d["facts"]))

    def _told(self, row: dict[str, Any]) -> str:
        """Words like "Friday" depend on the day, so say when the owner told it."""
        try:
            day = datetime.fromisoformat(row["on"]).date()
            gap = (self._now().date() - day).days
            when = "today" if gap == 0 else "yesterday" if gap == 1 else say_day(day, self._now())
        except (KeyError, TypeError, ValueError):
            when = "before"
        return f"You told me {when}: {to_you(row['text'])}."

    def _do_facts(self, m: Any, source: str, simulate: bool) -> Reply:
        rows = self._facts()
        if not rows:
            if known := self._from_profile("who am I"):
                return known
            return WorkflowReply("You have not asked me to remember anything yet.")
        told = [to_you(r["text"]) for r in rows]
        return WorkflowReply(
            "\n".join(["I remember:", *(f"  - {t}" for t in told)]),
            f"I remember {len(told)}. " + ". ".join(told[-5:]) + ".",
        )

    def _do_fact_about(self, m: Any, source: str, simulate: bool) -> Reply:
        want = content_words(m["x"])
        rows = [r for r in self._facts() if want and want <= content_words(r["text"])]
        if not rows:
            if known := self._from_profile(f"tell me about {m['x']}"):
                return known
            return WorkflowReply(f"You have not told me anything about {to_you(m['x'])}.")
        return WorkflowReply(" ".join(self._told(r) for r in rows[-3:]))

    def _recall(self, text: str) -> Reply:
        """'When is my exam?': answer from what the owner told JARVIS, or leave it to others."""
        core = _core(text)[0] if _core(text) else ""
        if not re.match(r"^(?:when|what|where|who|which|how|do|did|is|am)\b.*\b(?:my|i|our)\b",
                        core, re.IGNORECASE):
            return None
        want = content_words(core)
        rows = [r for r in self._facts() if want and want <= content_words(r["text"])]
        return WorkflowReply(self._told(rows[-1])) if rows else None

    def _from_profile(self, text: str) -> Reply:
        """'Where do I study?': answer from the owner's private profile file, without the AI."""
        profile = self.session.assistant.profile
        said = next((a for core in _core(text) if (a := profile.answer(core))), "")
        return WorkflowReply(said) if said else None

    def _do_forget(self, m: Any, source: str, simulate: bool) -> Reply:
        want = content_words(m["x"])
        hits = [r for r in self._facts() if want and want <= content_words(r["text"])]
        if not hits:
            if any(want & f.asks for f in self.session.assistant.profile.facts):
                return WorkflowReply(
                    "That is in your profile. You can take it out of the file data/profile.toml."
                )
            return WorkflowReply("I am not keeping anything like that.")
        if len(hits) > 1:
            return WorkflowReply(
                f"{len(hits)} things match. Please say more, for example: forget that "
                f"{hits[0]['text']}"
            )
        fact = hits[0]["text"]

        def _edit() -> str:
            self.store.change(
                lambda d: d.update(facts=[r for r in d["facts"] if r["text"] != fact])
            )
            return "Forgotten."

        return self._save(f"forget: {fact}", _edit, source, simulate)

    def _do_forget_all(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._erase("all remembered facts", {"facts": []}, source, simulate)

    # --- Own shortcuts ---------------------------------------------------------------------

    def _shortcut_for(self, text: str) -> str | None:
        saved = self.store.read(lambda d: dict(d["shortcuts"]))
        if not saved:
            return None
        cores = {squash(c) for c in _core(text)}
        return next((v for k, v in saved.items() if squash(k) in cores), None)

    def _steps(self, text: str) -> list[str]:
        """The parts of a shortcut, or [] when one of them is not allowed."""
        parts = [p.strip(" ,.") for p in re.split(r"[\s,]+(?:and\s+)?then\s+|\s*;\s*", text)]
        out: list[str] = []
        for part in parts:
            if self._allowed(part):
                out.append(part)
                continue
            halves = re.split(r"[\s,]+and\s+", part)
            if len(halves) < 2 or not all(self._allowed(h) for h in halves):
                return []
            out += halves
        return out if 0 < len(out) <= 6 else []

    def _allowed(self, part: str) -> bool:
        found = self.match(part)
        if found is not None:
            return found[0] in _SHORTCUT_RULES
        actions = self.session.get_everyday().understand(part)
        return bool(actions) and all(a.kind in _SHORTCUT_KINDS for a in actions)

    def _do_shortcut_add(self, m: Any, source: str, simulate: bool) -> Reply:
        key, what = m["k"].strip(" .").lower(), m["x"].strip(" .")
        route = self.session.assistant.router.route(key).intent.value
        taken = (
            route != "question" or self.match(key) is not None
            or bool(self.session.get_everyday().understand(key)) or len(key.split()) > 5
        )
        if taken:
            return WorkflowReply(f"I already use the words {key}. Please choose other words.")
        if not self._steps(what):
            return WorkflowReply(
                "A shortcut can open, arrange and search things, play music, set volume or "
                "brightness, and read news or weather. I could not use that one."
            )

        def _edit() -> str:
            self.store.change(lambda d: d["shortcuts"].update({key: what}))
            return f"When you say {key}, I will {what}."

        return self._save(f"when you say {key}: {what}", _edit, source, simulate)

    def _run_shortcut(self, what: str, source: str, simulate: bool) -> WorkflowReply:
        steps = self._steps(what)  # Checked again, because the file could have been edited.
        if not steps:
            return WorkflowReply("That shortcut has something I cannot do. Please set it again.")
        shown, spoken = [], []
        self._halted = False
        for step in steps:
            if self._halted:
                shown.append("Stopped. The rest was not done.")
                spoken.append("Stopped.")
                break
            found = self.match(step)
            if found is not None:
                done = getattr(self, f"_do_{found[0]}")(found[2], source, simulate)
            else:
                everyday = self.session.get_everyday()
                done = everyday.run(
                    everyday.understand(step), source=source, force_simulate=simulate
                )
            if done is not None:
                shown.append(done.text)
                spoken.append(done.speech_text)
        return WorkflowReply("\n".join(shown), " ".join(spoken))

    def _do_shortcuts(self, m: Any, source: str, simulate: bool) -> Reply:
        saved = self.store.read(lambda d: dict(d["shortcuts"]))
        if not saved:
            return WorkflowReply(
                "You have no shortcuts yet. Say for example: when I say study time, open Word and "
                "Spotify."
            )
        lines = [f"{k}: {v}" for k, v in saved.items()]
        return WorkflowReply("\n".join(["Your shortcuts:", *(f"  - {x}" for x in lines)]),
                             f"You have {len(lines)}: {', '.join(saved)}.")

    def _do_shortcut_forget(self, m: Any, source: str, simulate: bool) -> Reply:
        want = squash(m["x"] or m["x2"] or "")
        key = next((k for k in self.store.read(lambda d: list(d["shortcuts"]))
                    if squash(k) == want), None)
        if key is None:
            return WorkflowReply("You have no shortcut with that name.")

        def _edit() -> str:
            self.store.change(lambda d: d["shortcuts"].pop(key, None))
            return f"Forgot the shortcut {key}."

        return self._save(f"forget the shortcut {key}", _edit, source, simulate)

    # --- Volume and brightness -------------------------------------------------------------

    @staticmethod
    def _percent(said: str) -> int:
        words = {"f": 100, "h": 50}
        if said.isdigit():
            return min(100, int(said))
        return 100 if said.lower().startswith("max") else words.get(said[0].lower(), 0)

    def _do_volume(self, m: Any, source: str, simulate: bool) -> Reply:
        want = self._percent(m["x"])

        def _run() -> ExecutionResult:
            audio = self._ctrl._audio
            state, why = audio.get_state()
            if state is None:
                return ExecutionResult(ActionStatus.UNSUPPORTED, "set_volume",
                                       why or "I cannot reach the sound settings.")
            if state.muted and want:
                audio.set_mute(state.endpoint_id, False)
            ok, after, why = audio.set_volume(state.endpoint_id, want)
            if ok and after is not None:
                return ExecutionResult(ActionStatus.VERIFIED, "set_volume",
                                       f"The volume is {after.volume_percent}%.", dispatched=True)
            return ExecutionResult(ActionStatus.UNVERIFIED, "set_volume",
                                   why or "I could not check the volume.", dispatched=True)

        return self._propose("set_volume", f"set the volume to {want}%", _run, source, simulate)

    def _do_brightness_to(self, m: Any, source: str, simulate: bool) -> Reply:
        want = self._percent(m["x"] or m["x2"])
        return self._propose("set_brightness", f"set the screen brightness to {want}%",
                             lambda: self.desktop.set_brightness(want), source, simulate)

    def _do_brightness_step(self, m: Any, source: str, simulate: bool) -> Reply:
        word = (m["w"] or m["w2"] or m["w3"]).lower()
        up = word in {"brighter", "lighter", "bright", "increase", "raise", "turn up", "up"}

        def _run() -> ExecutionResult:
            now = self.desktop.brightness()
            return self.desktop.set_brightness((now or 0) + (20 if up else -20))

        return self._propose("set_brightness", f"make the screen {'brighter' if up else 'darker'}",
                             _run, source, simulate)

    # --- Pages and tabs --------------------------------------------------------------------

    def _front(self) -> Any | None:
        look = getattr(self._ctrl.windows, "front_window", None)
        return look() if look is not None else None

    def _browser(self) -> tuple[Any | None, str]:
        return self._ctrl._browser_in_use()

    def _on_browser(
        self, action: str, preview: str, act: Callable[[Any], ExecutionResult], source: str,
        simulate: bool, *, look: Callable[[], tuple[Any | None, str]] | None = None,
    ) -> WorkflowReply:
        def _run() -> ExecutionResult:
            win, why = (look or self._browser)()
            if win is None:
                return ExecutionResult(ActionStatus.DENIED, action, why)
            return act(win)

        return self._propose(action, preview, _run, source, simulate)

    def _do_scroll(self, m: Any, source: str, simulate: bool) -> Reply:
        g = m.groupdict()
        end = {"top": "top", "start": "top", "beginning": "top", "bottom": "bottom",
               "end": "bottom"}.get((g.get("e") or "").lower(), "")
        where = end or ("up" if (g.get("w") or "").lower().startswith("up") else "down")

        def _look() -> tuple[Any | None, str]:
            front = self._front()
            return (front, "") if front is not None else self._browser()

        return self._on_browser(
            "page_control", f"scroll {'to the ' if end else ''}{where}",
            lambda win: self.desktop.scroll(win, where), source, simulate, look=_look,
        )

    def _do_page_move(self, m: Any, source: str, simulate: bool) -> Reply:
        which = "back" if m["w2"] else m["w"].lower()
        return self._on_browser("page_control", f"go {which} one page",
                                lambda w: self.desktop.page_button(w, which), source, simulate)

    def _do_refresh(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._on_browser("page_control", "refresh the page",
                                lambda w: self.desktop.page_button(w, "refresh"), source, simulate)

    def _do_close_tab(self, m: Any, source: str, simulate: bool) -> Reply:
        def _look() -> tuple[Any | None, str]:
            front = self._front()
            if front is not None and front.app_id in SUPPORTED_BROWSER_IDS:
                return front, ""
            return None, "Please bring the tab to the front first, so I close the right one."

        return self._on_browser("close_tab", "close the tab in front", self.desktop.close_tab,
                                source, simulate, look=_look)

    def _do_reopen_tab(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._on_browser("reopen_tab", "open the last closed tab again",
                                self.desktop.reopen_tab, source, simulate)

    def _do_named_tab(self, m: Any, source: str, simulate: bool) -> Reply:
        words = (m["x"] or m["x2"]).strip()
        if _NOT_A_TAB_NAME_RE.match(words):
            return None  # "the third tab" is a known command of its own.

        def _run() -> ExecutionResult:
            wins = [w for w in self._ctrl.windows.list_windows()
                    if w.app_id in SUPPORTED_BROWSER_IDS]
            if not wins:
                return ExecutionResult(ActionStatus.DENIED, "switch_tab",
                                       "No Chrome or Edge window is open.")
            return self.desktop.switch_tab(wins, words)

        return self._propose("switch_tab", f"switch to the {words} tab", _run, source, simulate)

    # --- Music and videos ------------------------------------------------------------------

    def _song(self, step: int, source: str, simulate: bool) -> WorkflowReply:
        def _run() -> ExecutionResult:
            player = (self._ctrl.windows.list_windows(app_id="spotify") or [None])[0]
            return self.desktop.change_song(step, player)

        return self._propose("media_control", f"play the {'next' if step > 0 else 'previous'} song",
                             _run, source, simulate)

    def _do_next_song(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._song(1, source, simulate)

    def _do_previous_song(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._song(-1, source, simulate)

    def _do_pause_video(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._on_browser("media_control", "pause the video",
                                lambda w: self.desktop.set_video(w, False), source, simulate)

    def _do_resume_video(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._on_browser("media_control", "play the video",
                                lambda w: self.desktop.set_video(w, True), source, simulate)

    def _do_play_video(self, m: Any, source: str, simulate: bool) -> Reply:
        which = m["n"].lower()
        return self._on_browser(
            "media_control", f"play the {which} video",
            lambda w: self.desktop.play_video(w, _ORDER[which]), source, simulate,
        )

    # --- Windows ---------------------------------------------------------------------------

    def _do_side_by_side(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._layout([(m["a"], "left"), (m["b"], "right")], source, simulate)

    def _do_layout(self, m: Any, source: str, simulate: bool) -> Reply:
        rows = [(m["a"], m["s"].lower())]
        if m["b"]:
            rows.append((m["b"], m["s2"].lower()))
        return self._layout(rows, source, simulate)

    def _layout(
        self, rows: list[tuple[str, str]], source: str, simulate: bool
    ) -> Reply:
        if len(rows) == 2 and rows[0][1] == rows[1][1]:
            return WorkflowReply("One goes on the left and one on the right. Please say it again.")
        chosen: list[tuple[str, str]] = []
        for said, side in rows:
            if re.fullmatch(r"(?:it|this|that|this (?:window|app|one))", said, re.IGNORECASE):
                front = self._front()
                if front is None:
                    return WorkflowReply("Which app do you mean? Please say its name.")
                chosen.append((front.app_id, side))
                continue
            match = self.session.get_everyday().apps.find(said)
            if match.choices:
                return WorkflowReply(f"Which one do you mean: {_or(list(match.choices))}?")
            if not match.app_id:
                return WorkflowReply(f"I could not find an app called {said}.")
            chosen.append((match.app_id, side))
        if len(chosen) == 2 and chosen[0][0] == chosen[1][0]:
            return WorkflowReply("Please name two different apps.")

        def _run() -> ExecutionResult:
            windows, said = self._ctrl.windows, []
            status = ActionStatus.VERIFIED
            for app_id, side in chosen:
                if not windows.list_windows(app_id=app_id):
                    windows.open_app(app_id)
                found = windows.list_windows(app_id=app_id)
                if not found:
                    return ExecutionResult(ActionStatus.FAILED, "arrange_windows",
                                           f"{app_name(app_id)} did not open in time.")
                res = self.desktop.arrange(found[0], side)
                said.append(res.message)
                if res.status != ActionStatus.VERIFIED:
                    status = res.status
                if res.status == ActionStatus.FAILED or self._halted:
                    break
            return ExecutionResult(status, "arrange_windows", " ".join(said), dispatched=True)

        what = " and ".join(f"{app_name(a)} on the {s}" for a, s in chosen)
        return self._propose("arrange_windows", f"put {what}", _run, source, simulate)

    @property
    def _pictures(self) -> Path:
        return self.config.data_dir / "screenshots"

    def _do_screenshot(self, m: Any, source: str, simulate: bool) -> Reply:
        def _run() -> ExecutionResult:
            if self.session.quiet:
                return ExecutionResult(ActionStatus.DENIED, "take_screenshot",
                                       "The laptop is locked.")
            return self.desktop.screenshot(self._pictures)

        return self._propose("take_screenshot", "take a screenshot", _run, source, simulate,
                             "Saves one picture on this laptop.")

    def _do_screenshots(self, m: Any, source: str, simulate: bool) -> Reply:
        if not self._pictures.is_dir():
            return WorkflowReply("You have no screenshots from me yet.")
        launcher = self.session.get_workflow().launcher
        return self._propose("open_folder", "open the screenshots folder",
                             lambda: launcher.open_folder(self._pictures, "screenshots"),
                             source, simulate)

    def _do_lock(self, m: Any, source: str, simulate: bool) -> Reply:
        return self._propose(
            "lock_computer", "lock the laptop", self.desktop.lock, source, simulate
        )

    def _do_edit(self, m: Any, source: str, simulate: bool) -> Reply:
        command = (m["c"] or m["c2"]).lower()
        named = place_id(m["p"] or m["p2"] or "")
        apps = self.session.get_everyday().apps
        writable = {"notepad", apps.find("word").app_id or "word"}
        front = self._front()
        if named:
            app_id = "notepad" if named == "notepad" else apps.find("word").app_id
            wins = self._ctrl.windows.list_windows(app_id=app_id) if app_id else []
            if not wins:
                return WorkflowReply(f"{named.capitalize()} is not open.")
            target = wins[0]
        elif front is not None and (
            front.app_id in writable or command == "copy" and front.app_id in SUPPORTED_BROWSER_IDS
        ):
            target = front
        elif command == "undo":
            return None  # Outside Word and Notepad this takes back a file change.
        else:
            return WorkflowReply(
                f"To {command} something, open Word or Notepad in front, then ask again."
            )

        def _run() -> ExecutionResult:
            if named and self._ctrl.windows.get_foreground() != target.hwnd:
                res = self._ctrl.windows.focus_window(target)
                if res.status not in {ActionStatus.VERIFIED, ActionStatus.ALREADY_SATISFIED}:
                    return res
            return self.desktop.edit(target, command)

        what = "select everything" if command == "select" else command
        return self._propose("edit_command", f"{what} in {app_name(target.app_id)}", _run, source,
                             simulate, "Saves over the same file." if command == "save" else "")

    # --- Reading and study -----------------------------------------------------------------

    def _reading(self, m: Any) -> tuple[str, str]:
        """(text, what it is) for "this page", "the selected text" or "this document"."""
        g = m.groupdict()
        front = self._front()
        if g.get("doc"):
            if front is None or front.app_id in SUPPORTED_BROWSER_IDS:
                word = self.session.get_everyday().apps.find("word").app_id
                front = ((word and self._ctrl.windows.list_windows(app_id=word)) or [None])[0]
            return (self.desktop.document_text(front), "document") if front else ("", "")
        win, _ = self._browser()
        if win is None:
            return "", ""
        if not g.get("page"):
            if text := self.desktop.selected_text(win):
                return text, "selected text"
            if g.get("sel"):
                return "", "selected text"
        return self.desktop.page_text(win), "page"

    def _do_summary(self, m: Any, source: str, simulate: bool) -> Reply:
        from jarvis.interfaces.cli import _summarize
        from jarvis.skills.summarizer import DocumentExtract

        if simulate:
            return WorkflowReply("[SIMULATION] I would read it and summarize it on this laptop.")
        text, what = self._reading(m)
        if not text.strip():
            if m["page"] or what:
                return WorkflowReply(
                    "Select the text first, then ask again." if what == "selected text" else
                    "I could not read a page. Open it in Chrome or Edge and ask again."
                )
            return None  # The file summary explains itself.
        self.session.say("One moment, I am reading it.")
        cut = text[:_PAGE_CHARS]
        shown = _summarize(self.session, DocumentExtract(
            True, f"this {what}", "text", cut, None, None, len(cut), len(text) > len(cut)
        ))
        if "Reason:" in shown:
            why = shown.split("Reason:", 1)[1].split("\n", 1)[0].strip()
            return WorkflowReply(shown, f"I could not summarize it. {_short(why)}")
        return WorkflowReply(shown, shown.split("\n", 1)[-1])

    def _do_quiz(self, m: Any, source: str, simulate: bool) -> Reply:
        about = (m["x"] or m["x2"]).strip(" .")
        count = m["n"] or ""
        number = max(1, min(MAX_QUESTIONS, int(count))) if count.isdigit() else 5
        if simulate:
            return WorkflowReply(f"[SIMULATION] I would ask {number} questions from {about}.")
        kind = re.fullmatch(rf"(?:this|the|my)\s+(?:open\s+)?(?:(?P<page>{_BROWSER_PAGE})|(?P<doc>"
                            r"(?:word\s+)?document))", about, re.IGNORECASE)
        if kind:
            text, _ = self._reading(kind)
            if not text.strip():
                return WorkflowReply("I could not read it. Open it in front, then ask again.")
        else:
            notes = re.fullmatch(r"(?:my\s+)?(?P<n>.*?)\s*(?:notes?|file|chapter)", about,
                                 re.IGNORECASE)
            if notes is None:
                return None  # "ask me about cricket" is a talk with the AI.
            text, why = self._notes(notes["n"])
            if not text:
                return WorkflowReply(why)
        self.session.say("One moment, I am preparing your questions.")
        try:
            questions = self.session.assistant.make_quiz(text, number)
        except (JarvisError, OSError) as exc:
            return WorkflowReply(f"I could not make a quiz: {exc}",
                                 f"I could not make a quiz. {_short(str(exc))}")
        if not questions:
            return WorkflowReply("I could not make good questions from that text.")
        self.quiz = Quiz(questions)
        self._quiz_until = self._clock() + _QUIZ_S
        return WorkflowReply(f"{self.quiz.ask()}\n(Say skip, or stop the quiz.)", self.quiz.ask())

    def _notes(self, name: str) -> tuple[str, str]:
        """Text of the one matching file in a folder the owner approved for reading."""
        from jarvis.files.sandbox import FileScope
        from jarvis.skills.summarizer import extract_document_text

        files = self.session.get_file_service()
        grants = files.sandbox.list_grants()
        if not grants:
            return "", (
                "First let me read the folder with your notes. Type: "
                "/grant notes <full folder path> read_content"
            )
        words = name.strip() or "notes"
        hits = [
            (g.alias, f.relative_path)
            for g in grants for f in files.find_by_name(g.alias, words).matches
            if Path(f.relative_path).suffix.lower() in {".txt", ".md", ".pdf", ".html", ".htm"}
        ]
        if not hits:
            return "", f"I found no notes called {words} in your approved folders."
        if len(hits) > 1:
            names = _or([Path(p).stem for _, p in hits[:4]])
            return "", f"{len(hits)} files match. Which one: {names}?"
        path, _, why = files.sandbox.resolve_scoped(*hits[0], required_scope=FileScope.READ_CONTENT)
        if path is None:
            return "", why
        got = extract_document_text(path)
        return got.text, got.error

    def _quiz_answer(self, text: str, said: str) -> WorkflowReply:
        quiz = self.quiz
        assert quiz is not None
        self._quiz_until = self._clock() + _QUIZ_S
        if re.fullmatch(r"(?:stop|end|finish|quit)(?: the)? quiz|i(?:'m| am) done", said):
            self.quiz = None
            return WorkflowReply(quiz.finish() if quiz.at else "The quiz is over.")
        if re.fullmatch(r"repeat(?: (?:that|it|the question))?|say (?:that|it) again|"
                        r"what was the question", said):
            return WorkflowReply(quiz.ask())
        skip = re.fullmatch(r"skip(?: (?:it|this|that|this one|the question))?|next(?: question)?|"
                            r"pass|i (?:do not|don't) know|no idea", said)
        reply = quiz.answer("" if skip else text)
        if quiz.over:
            self.quiz = None
        return WorkflowReply(reply)

    def _do_no_quiz(self, m: Any, source: str, simulate: bool) -> Reply:
        return WorkflowReply("There is no quiz running.")

    # --- Dictation -------------------------------------------------------------------------

    def _do_dictation(self, m: Any, source: str, simulate: bool) -> Reply:
        everyday = self.session.get_everyday()
        said = (m["x"] or "").strip()
        place = place_id(re.sub(r"^(?:the|my)\s+", "", said, flags=re.IGNORECASE)) if said else (
            everyday._front_place()
        )
        if place not in WRITE_PLACES or place in {"youtube", "spotify"}:
            return WorkflowReply(
                "Where should I write? Say for example: start dictation in Word."
            )
        name = place.capitalize() if place != "chatgpt" else "ChatGPT"
        if simulate:
            return WorkflowReply(f"[SIMULATION] I would write what you say in {name}.")
        if not self._ctrl.armed:
            return WorkflowReply("Desktop control is off, so I cannot write now.")
        if source != "voice" and self.session.runtime is None:
            return WorkflowReply("Dictation needs your voice. Type /wake on first.")
        self.dictating, self._dictated_some = place, False
        return WorkflowReply(
            f"I am writing in {name}. Speak in short parts, and say stop dictation to end."
        )

    def _do_no_dictation(self, m: Any, source: str, simulate: bool) -> Reply:
        if not self.dictating:
            return WorkflowReply("Dictation is not on.")
        self.dictating = ""
        return WorkflowReply("Dictation is off.")

    def _dictated(self, text: str, said: str) -> WorkflowReply:
        if re.fullmatch(
            r"(?:(?:please|ok|okay|jarvis)[\s,]+)*(?:stop|end|finish)\s+(?:the\s+)?dictation|"
            r"dictation (?:band|stop) kar(?:o| do)|(?:डिक्टेशन|डिक्टेशन को) (?:बंद|स्टॉप) (?:करो|कर दो)|"
            r"स्टॉप डिक्टेशन", said,
        ):
            self.dictating = ""
            return WorkflowReply("Dictation is off.")
        lines = self.dictating in {"word", "notepad"}
        words = text.strip()
        if lines:
            words = re.sub(r"[\s,.]*\bnew paragraph\b[\s,.]*", "\n\n", words, flags=re.IGNORECASE)
            words = re.sub(r"[\s,.]*\bnew line\b[\s,.]*", "\n", words, flags=re.IGNORECASE)
        gap = " " if self._dictated_some and not words.startswith("\n") else ""
        reply = self.session.get_everyday().write_words(
            SpokenAction("write", place=self.dictating, text=gap + words), source="voice"
        )
        if reply.status == ActionStatus.VERIFIED:
            self._dictated_some = True
            return WorkflowReply(f"[{self.dictating}] {words.strip()}", SILENT)
        self.dictating = ""
        return WorkflowReply(f"{reply.message} Dictation is off.")

    # --- Lookups ---------------------------------------------------------------------------

    def _online(self, simulate: bool, what: str) -> WorkflowReply | None:
        if simulate:
            return WorkflowReply(f"[SIMULATION] I would look up {what} on the internet.")
        if not self.config.online.enabled:
            return WorkflowReply(
                "Looking things up on the internet is switched off in my settings ([online])."
            )
        return None

    def _do_news(self, m: Any, source: str, simulate: bool) -> Reply:
        topic = (m["x"] or "").strip(" .")
        if re.fullmatch(r"(?:today|now|india)?", topic, re.IGNORECASE):
            topic = ""
        if no := self._online(simulate, f"news{' about ' + topic if topic else ''}"):
            return no
        try:
            rows = news.headlines(topic[:80])
        except JarvisError as exc:
            return WorkflowReply(str(exc))
        head = f"News about {topic}" if topic else "The latest headlines"
        return WorkflowReply("\n".join([f"{head}, from Google News:", *(f"  - {r}" for r in rows)]),
                             f"{head}. " + " ... ".join(r.rstrip(".") + "." for r in rows))

    def _do_weather(self, m: Any, source: str, simulate: bool) -> Reply:
        g = m.groupdict()
        rest = f" {g.get('d') or ''} {g.get('x') or ''} ".lower()
        tomorrow = "tomorrow" in rest
        rest = re.sub(
            r"\b(?:today|tomorrow|now|right now|outside|please|like|be)\b|[?.!,]", " ", rest
        )
        place = re.fullmatch(
            r"\s*(?:(?:in|at|for|of|near)\s+(?!the\b)(?P<p>[^\d]{2,40}?))?\s*", rest
        )
        if place is None:
            return None  # "the temperature of the sun" is a question for the AI.
        home = self.store.read(lambda d: d["city"]) or self.session.assistant.profile.city or (
            self.config.online.city
        )
        where = (place["p"] or "").strip() or home
        if re.fullmatch(r"(?:my|this) (?:city|place|area)|here", where):
            where = home
        if not where:
            return WorkflowReply(
                "Which city? Say for example: weather in Delhi. Or once: my city is Delhi."
            )
        if no := self._online(simulate, f"the weather in {where.title()}"):
            return no
        try:
            return WorkflowReply(weather.weather(where, tomorrow=tomorrow))
        except JarvisError as exc:
            return WorkflowReply(str(exc))

    def _do_city(self, m: Any, source: str, simulate: bool) -> Reply:
        city = m["x"].strip(" .").title()

        def _edit() -> str:
            self.store.change(lambda d: d.update(city=city))
            return f"I will use {city} for the weather."

        return self._save(f"use {city} for the weather", _edit, source, simulate)

    def _do_agenda(self, m: Any, source: str, simulate: bool) -> Reply:
        said = next((v for k, v in m.groupdict().items() if k.startswith("x") and v), "").strip()
        now = self._now()
        day = now.date()
        if said and said.lower() not in {"today", "now"}:
            when, left = take_when(f"{said} at 11:59 pm", now)
            if when is None or left:
                return None  # "what do I have to do for ..." is another question.
            day = when.due.date()
        rows: list[tuple[datetime | None, str]] = [
            (datetime.fromisoformat(r["due"]), r["text"] if r.get("kind") != "alarm" else "alarm")
            for r in self.store.read(lambda d: list(d["reminders"]))
            if datetime.fromisoformat(r["due"]).date() == day
        ]
        note = ""
        source_path = self.config.calendar.source
        if source_path and not simulate:
            is_link = source_path.lower().startswith(("https:", "webcal:"))
            try:
                if is_link and not self.config.online.enabled:
                    raise calendar.LookupFailed("The internet is switched off in my settings.")
                rows += calendar.events_on(calendar.load_calendar(source_path), day)
            except JarvisError as exc:
                note = f" {exc}"
        elif not source_path:
            note = " Your calendar is not connected, so these are only your reminders."
        rows.sort(key=lambda r: r[0] or datetime.combine(day, datetime.min.time()))
        name = say_day(day, now)
        if not rows:
            return WorkflowReply(f"I see nothing {name}.{note}")
        lines = [f"{'all day' if t is None else say_time(t)}: {what}" for t, what in rows]
        more = f" And {len(lines) - 8} more." if len(lines) > 8 else ""
        return WorkflowReply(
            "\n".join([f"You have {len(lines)} {name}:", *(f"  - {x}" for x in lines)]) + note,
            f"You have {len(lines)} {name}. " + ". ".join(lines[:8]) + "." + more + note,
        )

    # --- WhatsApp --------------------------------------------------------------------------

    def _do_message(self, m: Any, source: str, simulate: bool) -> Reply:
        contact = re.sub(r"^(?:my|the)\s+", "", m["c"].strip(" ."), flags=re.IGNORECASE)
        words = m["x"].strip()
        # Sending is a second, separate step, after the owner has heard what was written.
        words = re.sub(r"[\s,.]+(?:and|then)\s+(?:then\s+)?send (?:it|this|that)\W*$", "", words,
                       flags=re.IGNORECASE)
        if not words or len(contact.split()) > 4:
            return None
        if _SECRET_RE.search(words):
            return WorkflowReply("I do not write passwords, codes or card and account numbers.")
        contact = self.apps.chat_name(contact)  # "Mom" may have another name in WhatsApp.
        contact = contact[:1].upper() + contact[1:]
        words = words[:1].upper() + words[1:]
        app_id = self.session.get_everyday().apps.find("whatsapp").app_id
        if not app_id:
            return WorkflowReply("I could not find WhatsApp on this laptop.")

        def _run() -> ExecutionResult:
            res = self.messenger.write(app_id, contact, words)
            self._draft = (contact, words, self._clock()) if (
                res.status == ActionStatus.VERIFIED) else None
            return res

        return self._propose(
            "write_message", f"write to {contact} on WhatsApp: {words}", _run, source, simulate,
            "Types it into that chat. Does not send.",
        )

    def _do_send_message(self, m: Any, source: str, simulate: bool) -> Reply:
        draft = self._draft
        if draft and self._clock() - draft[2] > _DRAFT_S:
            draft = self._draft = None
        place = place_id(m["c"] or "")
        named = bool(m["w"])
        if draft is None:
            if named:
                return WorkflowReply("I have no WhatsApp message ready to send.")
            return None  # "send it" for the AI apps.
        if place:
            return None
        contact, words, _ = draft
        if m["c"] and squash(self.apps.chat_name(m["c"])) != squash(contact):
            return WorkflowReply(f"The message I wrote is for {contact}. Nothing was sent.")
        everyday = self.session.get_everyday()
        front = everyday._front_place()
        if not named and not m["c"] and (front in PROMPT_APPS or everyday._unsent is not None):
            return WorkflowReply(
                f"Do you mean the message to {contact}? Then say send it on WhatsApp. "
                "Nothing was sent."
            )
        app_id = everyday.apps.find("whatsapp").app_id or ""

        def _run() -> ExecutionResult:
            res = self.messenger.send(app_id, contact, words)
            if res.dispatched:
                self._draft = None  # Also when unchecked, so it is never sent twice.
            return res

        return self._propose(
            "send_message", f"send your message to {contact} on WhatsApp", _run, source, simulate,
            "Presses Enter once in that chat.",
        )


# --- Wording -----------------------------------------------------------------------------------

def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _or(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} or {items[-1]}"


def _short(reason: str) -> str:
    if "RAM" in reason or "memory" in reason.lower():
        return "There is not enough free memory for the AI right now."
    return reason.split("\n", 1)[0][:160]

