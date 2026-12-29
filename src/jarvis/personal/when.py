"""Reads spoken times such as "at 6 pm", "tomorrow morning" or "in ten minutes" (no AI)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

_ONES = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
         "fifteen sixteen seventeen eighteen nineteen").split()
_WORDS = {w: i for i, w in enumerate(_ONES, 1)}
for _i, _ten in enumerate(("twenty", "thirty", "forty", "fifty"), 2):
    _WORDS[_ten] = _i * 10
    for _j, _one in enumerate(_ONES[:9], 1):
        _WORDS[f"{_ten} {_one}"] = _WORDS[f"{_ten}-{_one}"] = _i * 10 + _j
_WORDS |= {"a": 1, "an": 1, "half an": 0}
_SPOKEN = "|".join(sorted((w for w in _WORDS if w not in {"a", "an", "half an"}), key=len,
                          reverse=True))
_N = rf"(?:\d{{1,4}}|{_SPOKEN})"
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december")
_DAY = "|".join(_DAYS)
_MONTH = "|".join(_MONTHS)
_AMPM = r"(?:a\.?\s?m\b\.?|p\.?\s?m\b\.?)"
_PART = r"(?:morning|afternoon|evening|night)"

# (name, pattern). Each is looked for only at the start or the end of what is left.
_PIECES: tuple[tuple[str, str], ...] = (
    ("delta2", rf"(?:in|after)\s+(?P<h>{_N}|an?)\s*(?:hours?|hrs?)\s+(?:and\s+)?(?P<m>{_N})\s*"
               r"(?:minutes?|mins?)(?:\s+from now)?"),
    ("delta", rf"(?:in|after)\s+(?P<n>half an|{_N}|an?)\s*(?P<u>seconds?|secs?|minutes?|mins?|"
              r"hours?|hrs?|days?|weeks?)(?P<half>\s+and a half)?(?:\s+from now)?"),
    ("every", rf"(?:every\s?day|daily|every\s+(?P<e>{_DAY}|{_PART}|week\s?day))"),
    ("after", r"(?:the\s+)?day after tomorrow"),
    ("day", r"(?P<d>today|tomorrow|tonight)"),
    ("part", rf"(?:in the|this|at)\s+(?P<p>{_PART})|(?P<p2>{_PART})"),
    ("weekday", rf"(?:(?:on|this|next|coming)\s+)?(?P<w>{_DAY})"),
    ("date", rf"(?:on\s+)?(?:the\s+)?(?P<dn>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mo>{_MONTH})"
             rf"|(?:on\s+)?(?P<mo2>{_MONTH})\s+(?P<dn2>\d{{1,2}})(?:st|nd|rd|th)?"),
    ("noon", r"(?:at\s+)?(?P<x>noon|midday|midnight)"),
    ("clock", rf"(?:at|by|for|around)\s+(?P<ch>{_N})(?:\s*[:.]\s*(?P<cm>\d{{2}})|\s+(?P<cmw>{_N}))?"
              rf"(?:\s*(?:o'?\s?clock))?\s*(?P<ap>{_AMPM})?"),
    ("clock", rf"(?P<ch>{_N})(?:\s*[:.]\s*(?P<cm>\d{{2}})|\s+(?P<cmw>{_N}))?\s*"
              rf"(?:(?P<ap>{_AMPM})|o'?\s?clock)"),
    ("clock", r"(?P<ch>\d{1,2}):(?P<cm>\d{2})"),
)
_AT_START = [
    (k, re.compile(rf"^(?:{p})(?=$|[\s,.:;])[\s,.:;]*", re.IGNORECASE)) for k, p in _PIECES
]
_AT_END = [(k, re.compile(rf"(?:^|[\s,]+)(?:{p})[\s.!?,]*$", re.IGNORECASE)) for k, p in _PIECES]


@dataclass
class _Spec:
    delta: timedelta | None = None
    day: date | None = None
    hour: int | None = None
    minute: int = 0
    ampm: str = ""
    part: str = ""
    repeat: str = ""  # "" | daily | weekdays | a weekday name


@dataclass(frozen=True)
class When:
    due: datetime
    repeat: str = ""


def number(word: str) -> int | None:
    word = re.sub(r"\s+", " ", word.strip().lower())
    return int(word) if word.isdigit() else _WORDS.get(word)


def _apply(spec: _Spec, kind: str, m: re.Match[str], now: datetime) -> bool:
    """Add one piece. False when it contradicts what is already known, so it stays as text."""
    g = m.groupdict()
    if kind in {"delta", "delta2"}:
        if spec.delta is not None or spec.hour is not None:
            return False
        if kind == "delta2":
            spec.delta = timedelta(hours=number(g["h"]) or 0, minutes=number(g["m"]) or 0)
            return True
        unit = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days", "w": "weeks"}[
            g["u"][0].lower()
        ]
        amount = float(number(g["n"]) or 0) + (0.5 if g["half"] or g["n"].lower()[:4] == "half"
                                              else 0.0)
        spec.delta = timedelta(**{unit: amount})
        return True
    if kind == "every":
        if spec.repeat:
            return False
        which = re.sub(r"\s", "", (g["e"] or "").lower())
        spec.repeat = which if which in _DAYS else "weekdays" if which == "weekday" else "daily"
        if which in {"morning", "afternoon", "evening", "night"}:
            spec.part = which
        return True
    if kind in {"after", "day", "weekday", "date"}:
        if spec.day is not None:
            return False
        spec.day = _day(kind, g, now)
        if kind == "day" and g["d"].lower() == "tonight":
            spec.part = spec.part or "night"
        return spec.day is not None
    if kind == "part":
        if spec.part:
            return False
        spec.part = (g["p"] or g["p2"]).lower()
        return True
    if spec.hour is not None or spec.delta is not None:
        return False
    if kind == "noon":
        spec.hour, spec.ampm = (0, "am") if g["x"].lower() == "midnight" else (12, "pm")
        return True
    hour = number(g["ch"])
    minute = int(g["cm"]) if g.get("cm") else number(g.get("cmw") or "0")
    ampm = re.sub(r"[^apm]", "", (g.get("ap") or "").lower())
    if hour is None and minute is None:
        return False
    if hour is None or minute is None or minute > 59 or hour > (12 if ampm else 23):
        return False
    spec.hour, spec.minute, spec.ampm = hour, minute, ampm
    return True


def _day(kind: str, g: dict[str, str | None], now: datetime) -> date | None:
    if kind == "after":
        return now.date() + timedelta(days=2)
    if kind == "day":
        return now.date() + timedelta(days=1 if (g["d"] or "").lower() == "tomorrow" else 0)
    if kind == "weekday":
        return now.date() + timedelta(
            days=(_DAYS.index((g["w"] or "").lower()) - now.weekday()) % 7
        )
    month = _MONTHS.index((g["mo"] or g["mo2"] or "").lower()) + 1
    try:
        found = date(now.year, month, int(g["dn"] or g["dn2"] or 0))
        return found if found >= now.date() else found.replace(year=now.year + 1)
    except ValueError:
        return None


def _resolve(spec: _Spec, now: datetime, *, morning: bool) -> datetime | None:
    if spec.delta is not None:
        return now + spec.delta if timedelta(0) < spec.delta <= timedelta(days=366) else None
    if spec.hour is None:
        usual = {"morning": 9, "afternoon": 15, "evening": 18, "night": 21}
        if spec.day is None and not spec.part and not spec.repeat:
            return None
        spec.hour, spec.ampm = usual.get(spec.part, 9), "24"
    hour, known = spec.hour, True
    if spec.ampm == "pm":
        hour = hour % 12 + 12
    elif spec.ampm == "am":
        hour %= 12
    elif spec.ampm != "24" and hour <= 12:
        if spec.part == "morning":
            hour %= 12
        elif spec.part in {"afternoon", "evening"} or (spec.part == "night" and hour >= 5):
            hour = hour % 12 + 12
        elif spec.part == "night":
            hour %= 12
        elif morning:
            hour = hour % 12 if hour != 12 else 12
        elif spec.day is not None and spec.day != now.date() or spec.repeat:
            hour = hour + 12 if 1 <= hour <= 6 else hour  # "tomorrow at 5" is the afternoon.
        else:
            known = False
    start = spec.day or now.date()
    due = datetime.combine(start, datetime.min.time()).replace(hour=hour, minute=spec.minute)
    if spec.part == "night" and hour < 5 and spec.day is not None:
        due += timedelta(days=1)  # "tonight at 1" is after midnight.
    if not known:  # "at 6": the next six o'clock, morning or evening.
        soon = timedelta(hours=3)  # Nobody means two at night unless it is nearly then.
        while due <= now or (due.hour < 6 and due - now > soon):
            due += timedelta(hours=12)
        return due if spec.day is None or due.date() == spec.day else None
    if spec.repeat:
        return _next_repeat(due - timedelta(days=1), spec.repeat, now)
    if due <= now:
        if spec.day is None:
            due += timedelta(days=1)
        elif spec.day == now.date() and spec.day.weekday() == now.weekday():
            return None  # "today at 9" when it is already later.
    return due


def _next_repeat(last: datetime, repeat: str, now: datetime) -> datetime:
    due = last + timedelta(days=1)
    while (
        due <= now
        or (repeat == "weekdays" and due.weekday() > 4)
        or (repeat in _DAYS and due.weekday() != _DAYS.index(repeat))
    ):
        due += timedelta(days=1)
    return due


def next_time(due: datetime, repeat: str, now: datetime) -> datetime | None:
    """When a repeating reminder is due again, or None when it happens once."""
    return _next_repeat(due, repeat, now) if repeat else None


def take_when(text: str, now: datetime, *, morning: bool = False) -> tuple[When | None, str]:
    """Split "call mom at 6 pm" into the time and "call mom".

    Only words at the very start or end count as a time, so "read chapter 5 at school" keeps its
    text. `morning`: a plain hour means the morning, as in "wake me at 7".
    """
    spec, left, found = _Spec(), text.strip(), False
    for _ in range(6):
        for rows in (_AT_START, _AT_END):
            hit = next(
                ((m, k) for k, rx in rows if (m := rx.search(left)) and _apply(spec, k, m, now)),
                None,
            )
            if hit is not None:
                m, found = hit[0], True
                left = (left[: m.start()] + left[m.end():]).strip(" ,")
                break
        else:
            break
    due = _resolve(spec, now, morning=morning) if found else None
    return (When(due.replace(microsecond=0), spec.repeat) if due else None), left


def say_time(moment: datetime) -> str:
    hour = moment.hour % 12 or 12
    minutes = f":{moment.minute:02d}" if moment.minute else ""
    return f"{hour}{minutes} {'am' if moment.hour < 12 else 'pm'}"


def say_day(day: date, now: datetime) -> str:
    gap = (day - now.date()).days
    if gap in {0, 1}:
        return "today" if gap == 0 else "tomorrow"
    if 1 < gap < 7:
        return f"on {_DAYS[day.weekday()].capitalize()}"
    return f"on {day.day} {_MONTHS[day.month - 1].capitalize()}"


def say_when(due: datetime, now: datetime, repeat: str = "") -> str:
    if repeat:
        often = {"daily": "every day", "weekdays": "every weekday"}.get(
            repeat, f"every {repeat.capitalize()}"
        )
        return f"{often} at {say_time(due)}"
    if due - now < timedelta(minutes=60):
        left = max(1, round((due - now).total_seconds()))
        if left < 90:
            return f"in {left} seconds"
        return f"in {round(left / 60)} minutes, at {say_time(due)}"
    return f"{say_day(due.date(), now)} at {say_time(due)}"
