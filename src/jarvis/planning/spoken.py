"""Understands ordinary spoken requests for everyday desktop actions.

Order of work: drop filler and politeness, look for one fixed kind of action, and resolve the
app name against the apps Windows lists. Nothing here runs anything.

Guarantees:
- Questions, negations, quotations and reported speech ("he told me to open Chrome") never
  become an action.
- Search words, song names and dictated text are plain data. They are never read as commands.
- Writing is possible only in the fixed list of places below, never in a terminal.
- Sending needs the owner's own "send it" and is possible only in the AI apps' prompt boxes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace

from jarvis.automation.apps import AppMatch, squash
from jarvis.browser.registry import APPROVED_DESTINATIONS

MAX_WRITE_CHARS = 4000
MAX_ACTIONS = 5

WINDOW_KINDS = frozenset({
    "open_application", "focus_application", "minimize_window", "maximize_window",
    "restore_window", "close_application",
})
# Where dictated text may go. The AI apps get it in their prompt box.
PROMPT_APPS = ("chatgpt", "claude", "antigravity", "gemini")
WRITE_PLACES = ("notepad", "word", "chrome", "edge", "spotify", "youtube", *PROMPT_APPS)


@dataclass(frozen=True)
class SpokenAction:
    kind: str  # a WINDOW_KINDS value | search | play | pause | resume | write |
    # compose | send | ask
    app_id: str = ""  # Window actions: the exact app.
    name: str = ""  # Name to show, or the question for kind "ask".
    place: str = ""  # search: provider. write/compose: one of WRITE_PLACES, "" = app in front.
    text: str = ""  # Search words, song, or the text to write (never interpreted). For "send":
    # the only text that may be sent, "" = whatever is in the prompt box. For closing: "" = the
    # app's only window, "front" = the window in front, "all" = every window of the app.
    browser: str = ""  # "chrome" | "edge" | "" when none was named.


FindApp = Callable[[str], AppMatch]

_FILLER = (
    r"um+|uh+|er+|hmm+|ah+|oh|so|well|okay|ok|alright|all right|right(?=[,.])|yeah|yes|yep|hey|hi|"
    r"hello|jarvis|sir|buddy|bro|man|dude|friend|listen(?!\s+to)|look(?!\s*up)|see|please|kindly|just|now|"
    r"actually|basically|quickly|then|and|also|again|first|next|hey there|you know|i mean|i think|"
    r"i guess|if you can|if possible|if you don'?t mind|for me|real quick"
)
_ASKING = (
    r"(?:can|could|would|will)\s+(?:you|we)(?:\s+(?:please|kindly|just|also|now))*"
    r"(?:\s+(?:help me|be able)\s*(?:to)?)?|"
    r"would you mind|do you mind|"
    r"(?:i|we)(?:\s+(?:really|just|also|now|actually))*\s+(?:want|need|wanna|would like|'d like|"
    r"wish|have|want you|need you|would like you|'d like you)(?:\s+you)?(?:\s+to)?|"
    r"i(?:'d| would) (?:like|love)(?:\s+you)?(?:\s+to)?|i(?:'m| am) (?:going to|gonna)|"
    r"i(?:'m| am| was)? (?:wondering|hoping|wonder)(?: if)? you (?:can|could|would)|"
    r"go ahead(?:\s+and)?|try(?:\s+(?:to|and))|help me(?:\s+to)?|let'?s|let me|"
    r"you (?:can|should|need to|have to|must)|make sure (?:to|you)|be sure to|"
    r"(?:do|give) me a favou?r(?:\s+and)?|your (?:job|task) is to|start by"
)
_LEAD_RE = re.compile(rf"^(?:(?:{_FILLER}|{_ASKING})(?:[\s,.!:;-]+|$))+", re.IGNORECASE)
_TAIL = (
    r"please|kindly|for me|for us|now|right now|right away|immediately|quickly|fast|thanks|"
    r"thank you(?: so much| very much)?|okay|ok|jarvis|sir|bro|buddy|if you can|if possible|"
    r"if you don'?t mind|at once|real quick|once|again|already|as well|too|then|will you|"
    r"would you|can you|could you|"
    r"on (?:my|the|this) (?:laptop|computer|pc|screen|system|desktop|machine|windows)|"
    r"(?:in|from) (?:my|the|this) (?:laptop|computer|pc|system)"
)
_TAIL_RE = re.compile(rf"(?:[\s,.!]+(?:{_TAIL}))+[\s.!,]*$", re.IGNORECASE)

_NEGATED_RE = re.compile(
    r"\b(?:don'?t|do not|stop|pause|quit|close|finish|never|not to|didn'?t|did not|"
    r"shouldn'?t|should not|won'?t|can'?t|cannot|no need|without|instead of|rather than|"
    r"avoid)\b", re.IGNORECASE,
)
_QUESTION_RE = re.compile(
    r"^(?:how|what|what'?s|why|when|where|who|whose|which|is|are|was|were|does|did|do (?:i|we|you|"
    r"they)|has|have you|had|am i|should i|should we|can i|can we|may i|shall|explain|describe|"
    r"define|tell me|say|repeat|quote|read|pronounce|translate|spell|remind|imagine|suppose|"
    r"if|when|after|before|unless|until)\b", re.IGNORECASE,
)
# Words that show the command belongs to a story, a condition or somebody else.
_REPORTED_RE = re.compile(
    r"\b(?:said|says|saying|told|tells|asked|asks|if|when|whenever|after|before|until|unless|"
    r"because|yesterday|tomorrow|later|he|she|they|people|someone|somebody|how|why|what|whether|"
    r"used to|tried|trying|failed|was|were|had|would have|should have|remember|"
    r"remind|(?:the|a|this) (?:phrase|word|sentence|command))\b", re.IGNORECASE,
)

_VERBS: dict[str, str] = {
    "open_application": r"open(?:\s+up)?|launch|start(?:\s+up)?|fire up|boot up|load up|bring up|"
                        r"pull up|opening|run",
    "focus_application": r"switch(?:\s+(?:over|back))?\s+to|focus(?:\s+on)?|go\s+(?:back\s+)?to|"
                         r"take me to|show(?:\s+me)?|bring|jump to",
    "minimize_window": r"minimi[sz]e|minimi[sz]ing|hide|shrink",
    "maximize_window": r"maximi[sz]e|maximi[sz]ing|enlarge|expand|make\s+(?=.+(?:full ?screen|"
                       r"bigger|big|large)$)|full ?screen",
    "restore_window": r"restore|un-?minimi[sz]e|un-?maximi[sz]e",
}
_CLOSE_VERB = r"(?:close(?:\s+(?:down|out|off))?|quit|exit|terminate|kill|shut(?!\s+(?:up|down)))"
_CLOSE_RE = re.compile(rf"^(?P<verb>{_CLOSE_VERB})\s+(?P<app>.+)$", re.IGNORECASE)
_CLOSE_ALL_RE = re.compile(
    r"^(?:all|every)(?:\s+of)?(?:\s+(?:the|my|open))*\s+(?:windows?\s+(?:of|in)\s+)?(?P<app>.+?)"
    r"(?:\s+windows?)?$", re.IGNORECASE,
)
_CLOSE_EVERYTHING_RE = re.compile(
    r"^(?:everything|(?:all|every)(?:\s+(?:of|the|my|open|other|running))*"
    r"(?:\s+(?:windows?|apps?|applications?|programs?|thing|things))?)\b", re.IGNORECASE,
)
_NOT_AN_APP_RE = re.compile(  # "close to the edge", "close the deal", "close the file in Word"
    r"^(?:to|by|enough|up|but|and)\b|\b(?:files?|documents?|folders?|dialog|pop-?ups?|menu|"
    r"computer|laptop|pc|system|except|but|other)\b|^(?:(?:the|my)\s+)?(?:desktop|screen)$",
    re.IGNORECASE,
)
_WINDOW_RES = [
    (kind, re.compile(rf"^(?:{verbs})\s*(?P<app>.+)$", re.IGNORECASE))
    for kind, verbs in _VERBS.items()
]
_AFTER_NAME_RE = re.compile(
    r"\s+(?:to the front|up|down|back|out|in|(?:to |in )?full ?screen|bigger|big|large|"
    r"window|windows|screen)$", re.IGNORECASE,
)
_THIS_WINDOW_RE = re.compile(
    r"^(?:it|this|that|(?:this|that|the|the current|current|my) (?:one|window|app|application|"
    r"screen|program))$", re.IGNORECASE,
)

_PLACE_NAMES: dict[str, str] = {
    "notepad": "notepad", "notepat": "notepad", "notpad": "notepad", "notes": "notepad",
    "word": "word", "msword": "word", "microsoftword": "word", "worddocument": "word",
    "chrome": "chrome", "googlechrome": "chrome", "crome": "chrome", "crow": "chrome",
    "chrom": "chrome", "browser": "chrome", "edge": "edge", "microsoftedge": "edge",
    "spotify": "spotify", "spotifi": "spotify", "youtube": "youtube", "yt": "youtube",
    "chatgpt": "chatgpt", "gpt": "chatgpt", "chatgbt": "chatgpt", "chatgp": "chatgpt",
    "chargpt": "chatgpt", "chadgpt": "chatgpt", "jatgpt": "chatgpt", "chatjpt": "chatgpt",
    "openai": "chatgpt", "claude": "claude", "cloud": "claude", "claud": "claude",
    "clod": "claude", "clawed": "claude", "clode": "claude", "claudeai": "claude",
    "antigravity": "antigravity", "googleantigravity": "antigravity",
    "antigravityide": "antigravity", "antigravityid": "antigravity",
    "googleantigravityide": "antigravity",
    "antigravty": "antigravity", "gemini": "gemini", "googlegemini": "gemini",
    "jemini": "gemini", "geminy": "gemini", "jiminy": "gemini", "geminiai": "gemini",
    "google": "google", "googlesearch": "google", "theweb": "google", "web": "google",
    "theinternet": "google", "internet": "google", "online": "google", "net": "google",
    "wikipedia": "wikipedia", "github": "github",
}
_PLACE = (
    r"(?:note\s?pa[dt]|not pad|notes|(?:ms |microsoft )?word(?: document)?|(?:google )?ch?rome?|"
    r"crow|browser|(?:microsoft )?edge|spotif[yi]|you\s?tube|yt|chat\s?gp?[bt]?t|chat\s?gp|gpt|"
    r"open ai|cha[rd] ?gpt|jat ?gpt|chat ?jpt|claude(?: ai)?|cloud|claud|clod|clawed|clode|"
    r"(?:google )?anti[\s-]?gravi?ty(?: (?:ide|id|i d e))?|"
    r"(?:google )?(?:gemini|jemini|geminy|jiminy)(?: ai)?|"
    r"google(?: search)?|the web|web|the internet|internet|online|wikipedia|github)"
)
PLACE_RE = re.compile(rf"\b{_PLACE}\b", re.IGNORECASE)
_BOX = (
    r"(?:'?s)?(?:\s+(?:app|application|window|website|site|prompt (?:section|box|area|bar|field)|"
    r"prompt|chat ?box|chat|text ?box|text field|input box|input|message box|"
    r"search (?:bar|box|section|field)|search|address bar|document|file|page|tab|section|browser))*"
)
_IN = r"(?:in|into|inside|on|onto|to|using|with|at|through|via)"
_INSIDE = r"(?:in|into|inside|on|onto)"  # Where to write: "a letter to Google" is only text.
_THE = r"(?:(?:the|my|a|an|new|prompt|search bar|search box|prompt (?:box|section)|of)\s+)*"
_WRITE_VERB = (
    r"(?:write|right(?!\s+(?:now|away|here|there|side|click|hand))|type|enter|dictate|"
    r"note down|jot down|put down|insert|add the text|writing|typing|draft|compose)(?:\s+down)?"
)
_LABEL = (
    r"(?:\s+(?:the (?:text|words?|following|message|prompt|sentence)|that|this|saying))?[\s:,-]+"
)
_WRITE_RES = (
    # "write hello everyone in Notepad"
    re.compile(
        rf"^{_WRITE_VERB}{_LABEL}(?P<text>.+)[\s,]+{_INSIDE}\s+{_THE}(?P<place>{_PLACE}){_BOX}[\s.!?,]*$",
        re.IGNORECASE | re.DOTALL,
    ),
    # "write in Notepad hello everyone"
    re.compile(
        rf"^{_WRITE_VERB}\s+{_IN}\s+{_THE}(?P<place>{_PLACE}){_BOX}{_LABEL}(?P<text>.+)$",
        re.IGNORECASE | re.DOTALL,
    ),
    # "in Notepad write hello everyone", "open Notepad and write hello everyone"
    re.compile(
        rf"^(?:(?:{_IN}|open(?:\s+up)?|launch|start|go to|switch to)\s+)?{_THE}(?P<place>{_PLACE})"
        rf"{_BOX}[\s,.]+(?:(?:and|then|and then|please|just)[\s,]+)*{_WRITE_VERB}{_LABEL}"
        rf"(?P<text>.+)$", re.IGNORECASE | re.DOTALL,
    ),
)
_ASK_AI_RE = re.compile(
    rf"^(?:ask|tell|prompt|message)\s+(?P<place>{_PLACE})(?:\s+(?:about|that|to))?[\s:,-]+"
    r"(?P<text>.+)$",
    re.IGNORECASE | re.DOTALL,
)
# "open Gemini and ask who is ...", "in ChatGPT ask what is ..."
_OPEN_AND_ASK_RE = re.compile(
    rf"^(?:(?:{_IN}|open(?:\s+up)?|launch|start|go to|switch to)\s+)?{_THE}(?P<place>{_PLACE})"
    rf"{_BOX}[\s,.]+(?:(?:and|then|please|just)[\s,]+)*(?:ask|tell)(?:\s+it)?"
    r"(?:\s+(?:about|that|to))?[\s:,-]+(?P<text>.+)$", re.IGNORECASE | re.DOTALL,
)
_WRITE_HERE_RE = re.compile(
    rf"^{_WRITE_VERB}(?:\s+here)?{_LABEL}(?P<text>.+)$", re.IGNORECASE | re.DOTALL
)
_COMPOSE_RE = re.compile(
    r"^(?:me\s+)?(?:an?|some|the|one)\s+(?:\w+[\s-]+){0,3}?(?:essay|paragraph|story|poem|letter|"
    r"article|speech|application|email|e-mail|report|summary|introduction|review|script|blog|"
    r"list|note|caption|program|function|code|description|lines?|points?)\b.*?\b(?:about|on|for|to|of|regarding|"
    r"explaining|describing|asking|requesting)\s+\S", re.IGNORECASE,
)

_SEARCH_VERB = r"(?:search(?:\s+up)?|look\s?up|google|find|browse|searching|query)"
_SEARCH_RES = (
    # "search for lo-fi music on YouTube"
    re.compile(
        rf"^{_SEARCH_VERB}(?:\s+(?:for|about))?\s+(?P<text>.+)\s+{_IN}\s+{_THE}(?P<place>{_PLACE})"
        rf"{_BOX}(?:\s+{_IN}\s+(?P<browser>chrome|edge))?$", re.IGNORECASE,
    ),
    # "search YouTube for lo-fi music", "search on YouTube lo-fi music"
    re.compile(
        rf"^{_SEARCH_VERB}\s+(?:{_IN}\s+)?{_THE}(?P<place>{_PLACE}){_BOX}[\s,]+(?:for|about)\s+"
        r"(?P<text>.+)$", re.IGNORECASE,
    ),
    re.compile(
        rf"^{_SEARCH_VERB}\s+{_IN}\s+{_THE}(?P<place>{_PLACE}){_BOX}[\s,]+(?P<text>.+)$",
        re.IGNORECASE,
    ),
    # "in YouTube search lo-fi music", "open Chrome and search for cheap flights"
    re.compile(
        rf"^(?:(?:{_IN}|open(?:\s+up)?|launch|start|go to|switch to)\s+)?{_THE}(?P<place>{_PLACE})"
        rf"{_BOX}[\s,.]+(?:(?:and|then|please|just)[\s,]+)*{_SEARCH_VERB}(?:\s+(?:for|about))?\s+"
        r"(?P<text>.+)$", re.IGNORECASE,
    ),
)
_SEARCH_HERE_RE = re.compile(
    r"^(?:search(?:\s+up)?(?:\s+(?:for|about))?|google(?!\s+(?:is|was|has|and)\b)|look\s?up)\s+"
    r"(?P<text>.+)$", re.IGNORECASE,
)
_WEBSITE_RE = re.compile(  # "true" is how speech recognition often writes "through".
    r"^(?:open(?:\s+up)?|launch|go to|visit)\s+(?P<text>.+?)\s+"
    r"(?:in|on|through|thru|threw|true|via|using|with|from)\s+(?:the\s+|my\s+)?"
    r"(?P<browser>(?:google\s+)?chrome|crome|(?:microsoft\s+)?edge|browser|google)$", re.IGNORECASE,
)
_NOT_A_WEBSITE_RE = re.compile(
    r"\b(?:tabs?|windows?|settings?|history|downloads?|bookmarks?|incognito|private|extensions?|"
    r"files?|folders?|links?|pages?|it|this|that|and|then|or|new|next|previous|last)\b|,",
    re.IGNORECASE,
)
_PLAY_VERB = r"(?:play(?:ing)?|put on|listen to|start playing)"
_PLAY_RES = (
    re.compile(
        rf"^{_PLAY_VERB}\s+(?P<text>.+)\s+{_IN}\s+{_THE}(?P<place>spotif[yi]|you\s?tube|yt){_BOX}$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^(?:(?:{_IN}|open(?:\s+up)?|launch|start|go to)\s+)?{_THE}(?P<place>spotif[yi]|"
        rf"you\s?tube|yt){_BOX}[\s,.]+(?:(?:and|then|please|just)[\s,]+)*{_PLAY_VERB}\s+"
        r"(?P<text>.+)$", re.IGNORECASE,
    ),
    re.compile(rf"^{_PLAY_VERB}\s+(?P<text>.+)$", re.IGNORECASE),
)
_SONG_LEAD_RE = re.compile(
    r"^(?:me\s+)?(?:(?:the|a|this|that|some)\s+)?(?:(?:song|track|music|tune|number)s?\s+)"
    r"(?:(?:called|named|titled|of|by|from)\s+)?", re.IGNORECASE,
)
_SONG_TAIL_RE = re.compile(r"\s+(?:songs?|tracks?|music)$", re.IGNORECASE)
_NO_SONG_RE = re.compile(
    r"^(?:(?:some|any|a|the|my|me|it|something|anything|good|nice)\s*)*(?:songs?|music|tracks?|"
    r"it|something|anything)?$", re.IGNORECASE,
)
_NOT_MUSIC_RE = re.compile(
    r"\b(?:games?|cricket|football|chess|cards|tennis|badminton|video)$", re.IGNORECASE
)
_PAUSE_RE = re.compile(
    r"^(?:pause|stop|halt)(?:\s+playing)?(?:\s+(?:the|this|my))?\s+(?:music|song|spotify|playback|"
    r"track|audio)(?:\s+(?:in|on)\s+spotify)?$", re.IGNORECASE,
)
# "Stop it" after a song. Plain "stop" stays the emergency stop.
_PAUSE_IT_RE = re.compile(
    r"^(?:pause|stop|halt)\s+(?:(?:it|that|this)|playing(?:\s+(?:it|that|this))?)$", re.IGNORECASE
)
_RESUME_RE = re.compile(
    r"^(?:resume|continue|unpause)(?:\s+playing)?(?:\s+(?:the|this|my))?\s+(?:music|song|spotify|"
    r"playback|track)(?:\s+(?:in|on)\s+spotify)?$", re.IGNORECASE,
)
_MY_FILES_RE = re.compile(
    r"^(?:my|the|this)\s+(?:files?|folders?|computer|laptop|pc|documents?|downloads?)\b|"
    r"\b(?:in|on)\s+my\s+(?:files?|folders?|computer|laptop|pc|documents?|downloads?)$",
    re.IGNORECASE,
)
_SHELL_NAME_RE = re.compile(r"prompt|shell|terminal|python|registry", re.IGNORECASE)
_ANY_VERB = "|".join([*_VERBS.values(), _CLOSE_VERB, _WRITE_VERB, _SEARCH_VERB, _PLAY_VERB])
_CLAUSE_RE = re.compile(rf"(?:^|[,.;!]\s*|\s)(?=(?:{_ANY_VERB})\s+\S)", re.IGNORECASE)
_LIST_RE = re.compile(
    r"\s*(?:,\s*and\s+then|,\s*and|,\s*then|\band\s+then\b|\band\b|\bthen\b|,)\s*", re.IGNORECASE
)
_SECRET_RE = re.compile(
    r"\b(?:my|the|this)\s+(?:\w+\s+)?(?:passwords?|passcode|pin(?: code)?|otp|cvv)\b", re.IGNORECASE
)

_SEND_IT = r"send\s+(?:it|this|that|(?:the|my|this|that)\s+(?:message|prompt|question|text))"
_SEND_TO = rf"(?:\s+(?:to|in|into|on)\s+(?P<place>(?!the\b){_PLACE}){_BOX})?"
_SEND_RE = re.compile(rf"^{_SEND_IT}{_SEND_TO}$", re.IGNORECASE)
# Who sends matters: "I'm going to send it" is the owner's own plan, not a request.
_ASKED_TO_SEND_RE = re.compile(
    r"\bi(?:\s+(?:want|need)|\s+would like|'d like)\s+you\s+to\b", re.IGNORECASE
)
_SOMEONE_ELSE_RE = re.compile(r"\b(?:i|we|me|us|let'?s)\b", re.IGNORECASE)
_GAP = r"(?:\s*(?P<stop>[,.;!?]+)\s*(?:(?:and|then|but|also|now|please|just)\s+)*|" \
       r"\s+(?:and|then|but)\s+(?:(?:then|also|now|please|just)\s+)*)"
_SEND_TAIL_RE = re.compile(
    rf"^(?P<body>.+?){_GAP}(?P<no>(?:do not|don'?t|never)\s+)?{_SEND_IT}{_SEND_TO}"
    rf"(?:[\s,]+(?:{_TAIL}|yet))*[\s.!]*(?P<asked>\??)\s*$", re.IGNORECASE | re.DOTALL,
)
# "ask ChatGPT how to write a letter and send it": "send it" may belong to the question.
_HOW_TO_RE = re.compile(
    r"\bhow\s+(?:to|do|does|can|could|should|would)\b|\bways?\s+to\b|\bsteps\s+to\b", re.IGNORECASE
)
_ENDS_WITH_PLACE_RE = re.compile(rf"\s{_INSIDE}\s+{_THE}{_PLACE}{_BOX}[\s.!?,]*$", re.IGNORECASE)


def tidy(text: str) -> str:
    """Drop address, filler and politeness from the start of a sentence."""
    out = re.sub(r"\s+", " ", text.strip())
    for _ in range(6):
        shorter = _LEAD_RE.sub("", out).lstrip(" ,.!:;-")
        if shorter == out or not shorter:
            break
        out = shorter
    return out


def _tidy_end(text: str) -> str:
    out = text.rstrip(" .!?,;")
    return _TAIL_RE.sub("", out).rstrip(" .!?,;")


def place_id(raw: str) -> str:
    return _PLACE_NAMES.get(squash(raw), "")


def is_not_a_request(text: str) -> bool:
    """True for questions, negations and quotations, before any command is looked for."""
    core = tidy(text)
    asked = re.match(rf"^(?:(?:{_FILLER})[\s,]+)*(?:{_ASKING})\b", text.strip(), re.IGNORECASE)
    if _QUESTION_RE.match(core):
        return True
    return core.endswith("?") and not asked


def is_harmless_request(text: str) -> bool:
    """No question, negation, condition or reported speech anywhere in the sentence."""
    core = tidy(text)
    return not (
        is_not_a_request(text) or _NEGATED_RE.search(core) or _REPORTED_RE.search(core)
    )


def _write(core: str, *, front_place: str) -> SpokenAction | None:
    trimmed = _TAIL_RE.sub("", core)
    hit = _WRITE_RES[0].match(trimmed) or next(
        (m for rx in _WRITE_RES[1:] if (m := rx.match(core))), None
    )
    place, text = "", ""
    if hit is not None:
        place, text = place_id(hit["place"]), hit["text"]
        # "open Chrome and write hello in Notepad" names the real place at the end.
        later = re.match(
            rf"^(?P<text>.+)\s+{_INSIDE}\s+{_THE}(?P<place>{_PLACE}){_BOX}[\s.!?,]*$", text,
            re.IGNORECASE | re.DOTALL,
        )
        if later and re.match(r"^(?:open|launch|start|go to|switch to)\b", core, re.IGNORECASE):
            place, text = place_id(later["place"]), later["text"]
    elif (
        (m := _ASK_AI_RE.match(core)) or (m := _OPEN_AND_ASK_RE.match(core))
    ) and place_id(m["place"]) in PROMPT_APPS:
        place, text = place_id(m["place"]), m["text"]
    elif m := _WRITE_HERE_RE.match(core):
        place, text = front_place, m["text"]
    else:
        return None
    text = text.strip().strip("\"“”").strip()
    if not text:
        return None
    if _SECRET_RE.search(text) and len(text.split()) <= 8:
        return SpokenAction("ask", name="I never type passwords or codes. Please type it yourself.")
    if len(text) > MAX_WRITE_CHARS:
        return SpokenAction("ask", name="That is too long to write in one go. Say it in parts.")
    if place in {"google", "wikipedia", "github"}:
        return SpokenAction("search", place=place, text=_tidy_end(text))
    if place in {"youtube", "spotify"}:  # The place to write there is its search box.
        return SpokenAction("search", place=place, text=_tidy_end(text))
    kind = "compose" if place in {"", "notepad", "word"} and _COMPOSE_RE.match(text) else "write"
    return SpokenAction(kind, place=place, text=text)


def _send(text: str) -> SpokenAction | None:
    """"send it", "okay now send it to ChatGPT": the owner's own request, and nothing else."""
    said = _ASKED_TO_SEND_RE.sub(" ", text)
    if is_not_a_request(text) or _NEGATED_RE.search(said) or _SOMEONE_ELSE_RE.search(said):
        return None
    m = _SEND_RE.match(_tidy_end(tidy(said)))
    if m is None:
        return None
    place = place_id(m["place"] or "")
    if place and place not in PROMPT_APPS:
        return SpokenAction("ask", name=_SEND_ONLY_IN)
    return SpokenAction("send", place=place)


_SEND_ONLY_IN = "I can press Enter only in ChatGPT, Claude, Gemini and Antigravity."


def _write_and_send(
    text: str, find: FindApp, front: Callable[[], AppMatch], front_place: Callable[[], str]
) -> list[SpokenAction]:
    """'ask ChatGPT what is gravity and send it': write first, then send exactly those words."""
    m = _SEND_TAIL_RE.match(text.strip())
    if m is None:
        return []
    body = m["body"] + ("?" if m["asked"] or "?" in (m["stop"] or "") else "")
    unclear = _HOW_TO_RE.search(body) and not m["stop"] and not _ENDS_WITH_PLACE_RE.search(body)
    if unclear and not m["no"]:
        return []  # Kept as dictated words and not sent. "send it" can still follow.
    named = place_id(m["place"] or "")
    found = parse_spoken(
        body, find, front=front, front_place=(lambda: named) if named else front_place
    )
    if len(found) != 1 or found[0].kind not in {"write", "compose"}:
        return []
    if m["no"]:
        return found
    if found[0].place not in PROMPT_APPS or (named and named != found[0].place):
        return [*found, SpokenAction("ask", name=_SEND_ONLY_IN if named in {"", found[0].place}
                                     else "I did not press Enter, because you named two apps.")]
    return [*found, SpokenAction("send", place=found[0].place, text=found[0].text)]


def _search(core: str) -> SpokenAction | None:
    core = re.sub(rf"\b({_SEARCH_VERB})\s+(?:me|us)\s+", r"\1 ", core, count=1, flags=re.IGNORECASE)
    for rx in _SEARCH_RES:
        m = rx.match(core)
        if m is None:
            continue
        place = place_id(m["place"])
        text = _tidy_end(m["text"]).strip("\"“” ")
        browser = (m.groupdict().get("browser") or "").lower()
        if place in PROMPT_APPS and not re.search(r"\bthe cloud\b", core, re.IGNORECASE):
            return _write(f"ask {m['place']} {text}", front_place="") if text else None
        if place in {"chrome", "edge"}:
            browser, place = place, "google"
        if place not in APPROVED_DESTINATIONS and place != "spotify":
            continue
        nested = next((n for r in _SEARCH_RES if (n := r.match(f"search {text}"))), None)
        if nested is not None and place == "google":  # "open Chrome and search YouTube for X"
            inner = place_id(nested["place"])
            if inner in APPROVED_DESTINATIONS:
                place, text = inner, _tidy_end(nested["text"])
        return SpokenAction("search", place=place, text=text, browser=browser) if text else None
    m = _SEARCH_HERE_RE.match(core)
    if m and (text := _tidy_end(m["text"]).strip("\"“” ")) and not _MY_FILES_RE.search(text):
        return SpokenAction("search", place="google", text=text)
    return None


def _website(core: str) -> SpokenAction | None:
    """"open Amazon in Chrome": JARVIS opens only approved sites itself, so it searches."""
    m = _WEBSITE_RE.match(core)
    if m is None or len(m["text"].split()) > 4 or _NOT_A_WEBSITE_RE.search(m["text"]):
        return None
    if place_id(m["text"]) in APPROVED_DESTINATIONS:
        return None  # "open YouTube in Chrome" is a known plan.
    browser = place_id(m["browser"])
    return SpokenAction(
        "search", place="google", text=m["text"], browser=browser if browser != "google" else ""
    )


def _play(core: str) -> SpokenAction | None:
    if _PAUSE_RE.match(core) or _PAUSE_IT_RE.match(core):
        return SpokenAction("pause", place="spotify")
    if _RESUME_RE.match(core):
        return SpokenAction("resume", place="spotify")
    for rx in _PLAY_RES:
        m = rx.match(core)
        if m is None:
            continue
        place = place_id(m.groupdict().get("place") or "") or "spotify"
        text = _tidy_end(m["text"]).strip("\"“” ")
        if _NOT_MUSIC_RE.search(text) and "place" not in m.groupdict():
            return None
        if _NO_SONG_RE.match(text):
            return SpokenAction("ask", name="Which song should I play?")
        shorter = _SONG_LEAD_RE.sub("", text)
        shorter = _SONG_TAIL_RE.sub("", shorter) if len(shorter.split()) > 2 else shorter
        text = shorter.strip("\"“” ") or text
        if place == "youtube":
            return SpokenAction("search", place="youtube", text=text)
        return SpokenAction("play", place=place, text=text)
    return None


def _close(core: str, find: FindApp, front: Callable[[], AppMatch]) -> SpokenAction | None:
    """Closing can lose work, so anything that is not clearly one app is asked about."""
    m = _CLOSE_RE.match(core)
    if m is None:
        bare = core.lower() == "close"
        return SpokenAction("ask", name="Which app should I close?") if bare else None
    name, which = m["app"].strip(), ""
    if re.search(r"\btabs?\b", name, re.IGNORECASE):
        return SpokenAction("ask", name="I can close an app or a window, but not one tab yet.")
    if re.match(r"^(?:jarvis|yourself)$", name, re.IGNORECASE):
        return SpokenAction("ask", name="To close me, type slash exit.")
    if _THIS_WINDOW_RE.match(name) or name.lower() in {"window", "app"}:
        match, which = front(), "front"
        if not match.app_id:
            return SpokenAction("ask", name="Which app should I close? Please say its name.")
        return SpokenAction("close_application", match.app_id, match.display_name, text=which)
    if _NOT_AN_APP_RE.search(name):
        return None
    if _CLOSE_EVERYTHING_RE.fullmatch(name):
        return SpokenAction("ask", name="I close one app at a time. Please say its name.")
    if every := _CLOSE_ALL_RE.match(name):
        name, which = every["app"], "all"
    match = find(name)
    if not match.app_id and not match.choices:
        match = find(_AFTER_NAME_RE.sub("", name))
    if match.app_id:
        return SpokenAction("close_application", match.app_id, match.display_name, text=which)
    if match.choices:
        return SpokenAction("ask", name=f"Which one do you mean: {_either(match.choices)}?")
    if re.match(r"close|quit", m["verb"], re.IGNORECASE) and len(name.split()) <= 3:
        return SpokenAction("ask", name=f"I could not find an app called {name}.")
    return None


def _window(core: str, find: FindApp, front: Callable[[], AppMatch]) -> SpokenAction | None:
    core = _tidy_end(core)
    if closing := _close(core, find, front):
        return closing
    for kind, rx in _WINDOW_RES:
        m = rx.match(core)
        if m is None:
            continue
        name = m["app"].strip()
        match = AppMatch()
        if _THIS_WINDOW_RE.match(name):
            if kind in {"open_application", "focus_application"}:
                return None  # The router asks which app is meant.
            match = front()
            if not match.app_id:
                return SpokenAction("ask", name="Which app do you mean? Please say its name.")
        for _ in range(4):
            if match.app_id or match.choices:
                break
            match = find(name)
            shorter = _AFTER_NAME_RE.sub("", name)
            if shorter == name:
                break
            name = shorter
        if re.match(r"run\b", core, re.IGNORECASE) and _SHELL_NAME_RE.search(match.display_name):
            return None  # "run PowerShell ..." is a request to run something, not to open it.
        if match.app_id:
            return SpokenAction(kind, match.app_id, match.display_name)
        if match.choices:
            return SpokenAction("ask", name=f"Which one do you mean: {_either(match.choices)}?")
    return None


def _either(names: tuple[str, ...]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def _one(
    core: str, find: FindApp, front: Callable[[], AppMatch], front_place: str
) -> SpokenAction | None:
    return (
        _write(core, front_place=front_place)
        or _play(_tidy_end(core))
        or _search(_tidy_end(core))
        or _website(_tidy_end(core))
        or _window(core, find, front)
    )


def _several(core: str, find: FindApp, front: Callable[[], AppMatch]) -> list[SpokenAction]:
    """'open Chrome and Spotify', 'minimize Word and open Notepad': window actions only,
    optionally ending in one search, song or dictation. Every part must be understood."""
    parts = [p for p in _LIST_RE.split(_tidy_end(core)) if p.strip()]
    if not 2 <= len(parts) <= MAX_ACTIONS:
        return []
    out: list[SpokenAction] = []
    for part in parts:
        part = tidy(part)
        last = out[-1] if out else None  # "open Word and maximize it" means Word.
        same = (lambda a=last: AppMatch(a.app_id, a.name)) if last else front
        action = _window(part, find, same)
        if action is None and out:  # "open Chrome and Spotify": the verb carries over.
            match = find(part)
            if match.app_id:
                action = replace(out[-1], app_id=match.app_id, name=match.display_name, text="")
        if action is None or action.kind == "ask":
            return []
        out.append(action)
    return out


def parse_spoken(
    text: str,
    find: FindApp,
    *,
    front: Callable[[], AppMatch] = AppMatch,
    front_place: Callable[[], str] = lambda: "",
) -> list[SpokenAction]:
    """Return the actions a sentence asks for, or [] when it is not such a request."""
    if not text.strip():
        return []
    if send := _send(text):
        return [send]
    if both := _write_and_send(text, find, front, front_place):
        return both
    if is_not_a_request(text):
        # "Ask ChatGPT, what is gravity?": the question belongs to the dictated words.
        if _QUESTION_RE.match(tidy(text)):
            return []
        found = parse_spoken(text.rstrip(" ?"), find, front=front, front_place=front_place)
        if len(found) != 1 or found[0].kind not in {"write", "search"}:
            return []
        keep = "?" if found[0].kind == "write" and not re.search(
            rf"{_INSIDE}\s+{_THE}{_PLACE}{_BOX}\s*\?$", text, re.IGNORECASE
        ) else ""
        return [replace(found[0], text=found[0].text + keep)]
    core = tidy(text)
    starts = re.match(
        rf"^(?:{_ANY_VERB}|{_IN}|pause|stop|halt|resume|continue|unpause|ask|tell|prompt|message)\b",
        core, re.IGNORECASE,
    )
    if starts or re.match(rf"^{_THE}{_PLACE}\b", core, re.IGNORECASE):
        # An app followed by its own instruction: "open Notepad and write ...".
        single = _one(core, find, front, "")
        if single is not None and single.kind not in WINDOW_KINDS and single.kind != "ask":
            if single.kind in {"write", "compose"} and not single.place:
                single = _placed(single, front_place())
                if not single.place:
                    return []  # No place to write: "write a poem" is a question for the AI.
            return [single]
        several = _several(core, find, front)
        if several:
            return several
        if single is not None:
            return [single]
    return _inside(core, find, front, front_place)


def _placed(action: SpokenAction, place: str) -> SpokenAction:
    """An AI app gets the owner's own words: "write a poem" is the prompt, not a finished poem."""
    return replace(action, place=place, kind="write" if place in PROMPT_APPS else action.kind)


def _inside(
    core: str, find: FindApp, front: Callable[[], AppMatch], front_place: Callable[[], str]
) -> list[SpokenAction]:
    """Find the command in 'I am bored, play some Arijit Singh'. The words before it must be
    harmless: no negation, question, condition or reported speech."""
    for m in _CLAUSE_RE.finditer(core):
        before, rest = core[: m.end()], core[m.end():]
        if not before.strip():
            continue
        if _NEGATED_RE.search(before) or _REPORTED_RE.search(before) or "?" in before:
            return []
        action = _one(tidy(rest), find, front, "")
        if action is None:
            continue
        # "I'm so close, Word is ..." is talk, and "it" may not be the window in front.
        clear_break = before.rstrip().endswith((",", ".", ";", "!"))
        if _CLOSE_RE.match(tidy(rest)):
            if action.kind != "close_application" or not clear_break:
                return []
            if action.text == "front":
                return [SpokenAction("ask", name="Which app should I close? Please say its name.")]
        if action.kind in {"write", "compose"} and not action.place:
            action = _placed(action, front_place())
            if not action.place:
                continue
        # "I like to play cricket" is talk, not a request, unless a pause or an app name follows.
        named = action.kind in WINDOW_KINDS or PLACE_RE.search(rest)
        if clear_break or named:
            return [action]
    return []
