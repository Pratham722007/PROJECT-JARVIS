"""Recognizes ordinary-language Phase 6 requests with fixed patterns (never uses the LLM).

Questions, negations and quoted phrases are never treated as workflow requests.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from jarvis.commands.router import is_non_command_phrase, strip_request_wrapper
from jarvis.planning.planner import matches_plan_template

_NUM_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "fifteen": 15,
    "twenty": 20, "twenty five": 25, "thirty": 30, "forty five": 45, "sixty": 60,
}
_NUM = r"(?P<num>\d{1,4}|" + "|".join(sorted(_NUM_WORDS, key=len, reverse=True)) + r")"
_UNIT = r"(?P<unit>seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)"
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600}
_TIMER_START_RES = (
    re.compile(
        rf"^(?:start|set)\s+(?:a\s+|an\s+)?{_NUM}[\s-]*{_UNIT}\s+(?:focus\s+|study\s+)?timer$"
    ),
    re.compile(
        rf"^(?:start|set)\s+(?:a\s+)?(?:focus\s+|study\s+)?timer\s+(?:(?:for|of)\s+)?{_NUM}[\s-]*"
        rf"{_UNIT}$"
    ),
)
_TIMER_NO_LENGTH_RE = re.compile(r"^(?:start|set)\s+(?:a\s+|the\s+)?(?:focus\s+|study\s+)?timer$")
_DURATION_RE = re.compile(r"^(?P<num>\d{1,5})\s*(?P<unit>[a-z]*)$")
_TIMER_CANCEL_RE = re.compile(r"^(?:cancel|stop|end)\s+(?:the\s+|my\s+)?(?:focus\s+)?timer$")
_TIMER_STATUS_RE = re.compile(
    r"^(?:(?:show\s+)?(?:the\s+|my\s+)?(?:focus\s+)?timer(?:\s+status)?|"
    r"how much time is left(?:\s+on\s+(?:the|my)\s+timer)?)$"
)
_ROUTINE_PREFIX_RE = re.compile(r"^(?:start|run|begin|activate)\s+(?:the\s+|my\s+)?")
_IN_FOLDER = r"(?:\s+(?:in|from)\s+(?:my\s+|the\s+)?(?P<alias>[a-z0-9_-]{1,32})(?:\s+folder)?)?"
_FIND_RE = re.compile(
    r"^(?:find|locate|look for)\s+(?:(?:my|the|a|any)\s+)?(?P<what>.+?)" + _IN_FOLDER + r"$",
    re.IGNORECASE,
)
_FILE_HINT_RE = re.compile(
    r"\b(?:files?|folders?|documents?|pdfs?|resume|cv|notes?|assignments?|spreadsheet|"
    r"presentation)\b|\.[a-z0-9]{2,5}$",
    re.IGNORECASE,
)
_FIND_NOISE_RE = re.compile(
    r"^(?:files?|folders?|documents?)\s+(?:(?:named|called)\s+)?|\s+(?:files?|folders?|documents?)$",
    re.IGNORECASE,
)
_SUMMARIZE_RE = re.compile(
    r"^(?:summari[sz]e|give me a summary of)\s+(?:(?:my|the)\s+)?(?:(?:file|document|pdf)\s+)?"
    r"[\"']?(?P<what>[^\"']+?\.(?:txt|md|csv|log|html?|pdf))[\"']?" + _IN_FOLDER + r"$",
    re.IGNORECASE,
)
_SUMMARIZE_VAGUE_RE = re.compile(
    r"^summari[sz]e\s+(?:this|that|my|the|it)(?:\s+(?:pdf|document|file|page))?$", re.IGNORECASE
)
_UNDO_RE = re.compile(r"^undo(?:\s+(?:that|it|(?:the\s+)?last\s+(?:file\s+)?(?:change|move)))?$")


@dataclass(frozen=True)
class WorkflowIntent:
    kind: str  # plan | timer_start | timer_cancel | timer_status | find | summarize |
    # summarize_help | timer_help | undo
    text: str = ""
    alias: str = ""
    seconds: int = 0


def parse_duration(text: str) -> int | None:
    """Read '25', '10s', '5 min' or '1h' as seconds. A bare number means minutes."""
    m = _DURATION_RE.match(text.strip().lower())
    if not m or (m["unit"] and not re.fullmatch(_UNIT, m["unit"])):
        return None
    return int(m["num"]) * _UNIT_SECONDS[(m["unit"] or "m")[0]]


def routine_key(text: str) -> str:
    """Reduce 'start study mode' to the name a routine alias can match."""
    if is_non_command_phrase(text):
        return ""
    low = strip_request_wrapper(text).lower()
    return re.sub(r"\s+routine$", "", _ROUTINE_PREFIX_RE.sub("", low)).strip()


def parse_workflow(text: str) -> WorkflowIntent | None:
    """Return a Phase 6 request, or None so the normal router and Qwen handle the input."""
    core = strip_request_wrapper(text)
    low = core.lower()
    if _TIMER_STATUS_RE.match(low):
        return WorkflowIntent("timer_status")
    if not core or is_non_command_phrase(text):
        return None
    for rx in _TIMER_START_RES:
        m = rx.match(low.replace("-", " "))
        if m:
            raw = m.group("num")
            num = int(raw) if raw.isdigit() else _NUM_WORDS[raw]
            return WorkflowIntent(
                "timer_start", seconds=num * _UNIT_SECONDS[m.group("unit")[0]]
            )
    if _TIMER_NO_LENGTH_RE.match(low):
        return WorkflowIntent("timer_help")
    if _TIMER_CANCEL_RE.match(low):
        return WorkflowIntent("timer_cancel")
    if _UNDO_RE.match(low):
        return WorkflowIntent("undo")
    if matches_plan_template(core):
        return WorkflowIntent("plan", core)
    m = _SUMMARIZE_RE.match(core)
    if m:
        return WorkflowIntent("summarize", m.group("what").strip(), (m["alias"] or "").lower())
    if _SUMMARIZE_VAGUE_RE.match(core):
        return WorkflowIntent("summarize_help")
    m = _FIND_RE.match(core)
    if m and _FILE_HINT_RE.search(m.group("what")):
        what = _FIND_NOISE_RE.sub("", m.group("what").strip()).strip(" \"'")
        if what:
            return WorkflowIntent("find", what, (m["alias"] or "").lower())
    return None
