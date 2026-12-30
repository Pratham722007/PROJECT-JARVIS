"""Fixed spoken phrases: removing the wake phrase, and controlling the conversation itself."""

from __future__ import annotations

import re
from enum import StrEnum

# Speech recognition writes the name in Hindi letters while it listens for Hindi.
_NAME_HI = r"(?:ज़|ज)ा?र्?(?:वि|वी|भि|बि)[सशज]"
_NAME = rf"(?:{_NAME_HI}|jarvis|jarvi|jarvas|jarves|jarvus|javis|jervis|charvis|chavis|garvis)"
# "Here", "pay", "page" and "play" are how speech recognition often writes a soft "hey".
_HEY = r"(?:हेय|हे|है|अरे|ए|hey|hay|hei|hi|ey|eh|he|a|here|pay|page|play)"
_WAKE_RE = re.compile(rf"^\W*{_HEY}\W+{_NAME}\b(?:'s\b)?[\s,.!?;:-]*", re.IGNORECASE)


# The audio kept from before a detection can hold the end of an earlier sentence.
_LATE_WAKE_RE = re.compile(rf"^(?:\W*[\w']+){{1,4}}?\W+(?=(?:hey|hay)\W+{_NAME}\b)", re.IGNORECASE)


def strip_wake_phrase(transcript: str, *, allow_lead_in: bool = False) -> tuple[bool, str]:
    """Return (starts with the wake phrase, the rest). Only leading wake phrases are removed."""
    if allow_lead_in:
        transcript = _LATE_WAKE_RE.sub("", transcript, count=1)
    rest, count = _WAKE_RE.subn("", transcript, count=1)
    if not count:
        return False, transcript
    while True:  # "Hey JARVIS, hey JARVIS, open Calculator"
        rest, again = _WAKE_RE.subn("", rest, count=1)
        if not again:
            return True, rest.strip()


_ADDRESS_RE = re.compile(
    rf"^\W*(?:(?:hey|hay|hi|hello|ok|okay)[\s,]+{_NAME}\b(?!')|{_NAME}(?=\s*(?:,|\W*$)))[\s,.!?;:-]*",
    re.IGNORECASE,
)


def strip_address(text: str) -> str:
    """Remove "Hey JARVIS," from a typed or push-to-talk request; "" if nothing else was said."""
    return _ADDRESS_RE.sub("", text, count=1)


_OTHER_CALL_RE = re.compile(
    rf"\b{_NAME}\b|^\W*(?:hey|hi|hello|ok|okay|wake up)\W+(?!there\b)\w+", re.IGNORECASE
)


def is_other_phrase(transcript: str) -> bool:
    """True for a clearly different phrase such as "Hello JARVIS" or "Hey Travis".

    Speech recognition sometimes garbles "Hey JARVIS" ("Page of this"). That is unclear, not a
    different phrase, so the caller asks again instead of ignoring the owner.
    """
    return not strip_wake_phrase(transcript)[0] and bool(_OTHER_CALL_RE.search(transcript))


SILENT = "\0"  # A spoken answer that says nothing, for example after each dictated part.


_SELF = r"(?:your ?sel(?:f|ves)|jarvis|(?:your|the jarvis|jarvis) (?:screen|window|display))"
_SCREEN: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("big", re.compile(
        rf"(?:maximi[sz]e|enlarge|expand) {_SELF}|make {_SELF} (?:big|bigger|large|larger|full ?"
        rf"screen)|(?:open|show) {_SELF} (?:big|in full|full ?screen|fully)|"
        r"(?:become|get|go) (?:big|bigger|full ?screen)"
    )),
    ("small", re.compile(
        rf"(?:minimi[sz]e|shrink) {_SELF}|make {_SELF} (?:small|smaller)|"
        r"(?:become|get|go) (?:small|smaller)"
    )),
    # "Clothes yourself" is how speech recognition may write it.
    ("hide", re.compile(rf"(?:close|clothes|hide|dismiss) {_SELF}")),
    ("show", re.compile(rf"(?:open|show|unhide|reopen) {_SELF}|(?:come back|show up)")),
)


def parse_screen_command(text: str) -> str:
    """"big", "small", "hide" or "show" when the whole sentence is about JARVIS's own screen."""
    clean = re.sub(r"[^\w\s]", " ", strip_address(text).lower().replace("’", ""))
    clean = re.sub(r"^(?:(?:please|can|could|will|would|you|now|and|ok|okay|just)\s+)+", "",
                   " ".join(clean.split()))
    short = re.sub(r"(?: (?:please|now|sir|again|jarvis))+$", "", clean)
    return next(
        (wish for said in (clean, short) for wish, rx in _SCREEN if rx.fullmatch(said)), ""
    )


class SessionCommand(StrEnum):
    END = "end"
    STOP_SPEAKING = "stop_speaking"
    PAUSE = "pause"
    MUTE_MIC = "mute_mic"
    CLOSE_SCREEN = "close_screen"


_THANKS = r"(?:(?:ok|okay|no|thanks|thank you)[, ]+)*"
_COMMANDS: tuple[tuple[SessionCommand, re.Pattern[str]], ...] = (
    (SessionCommand.END, re.compile(
        rf"^{_THANKS}(?:that's all|that is all|that will be all|go to sleep|stand ?by|"
        r"stop listening for now|end (?:the |this )?conversation|good ?bye)"
        r"(?: for now)?(?:[, ]+(?:thanks|thank you))?$"
    )),
    (SessionCommand.STOP_SPEAKING, re.compile(
        r"^(?:stop (?:speaking|talking)|(?:that's |that is )?enough|be quiet|quiet)$"
    )),
    (SessionCommand.PAUSE, re.compile(r"^(?:pause|stop) (?:listening|the wake word)$")),
    (SessionCommand.MUTE_MIC, re.compile(r"^mute (?:the |my |your )?(?:microphone|mic)$")),
)


def parse_session_command(text: str) -> SessionCommand | None:
    """Match a whole phrase only, so a sentence that merely contains one stays a question."""
    clean = " ".join(re.sub(r"[.!]+$", "", text.strip().lower().replace("’", "'")).split())
    clean = re.sub(r"[, ]+(?:please|jarvis|sir)$", "", re.sub(r"^please[, ]+", "", clean))
    return next((cmd for cmd, rx in _COMMANDS if rx.match(clean)), None)
