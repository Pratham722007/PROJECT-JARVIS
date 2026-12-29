"""Reads one calendar in the common .ics format: a file, or the owner's private address.

Read-only, and without a login. Google Calendar and Outlook both offer such an address. It works
like a password, so it lives only in the git-ignored config/local.toml and is never shown.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from jarvis.online.fetch import CALENDAR_HOSTS, LookupFailed, fetch

_DAY_CODES = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_MAX_FILE = 4_000_000


@dataclass
class Event:
    title: str
    start: datetime
    all_day: bool
    end: datetime | None = None
    rule: dict[str, str] = field(default_factory=dict)
    skipped: set[datetime] = field(default_factory=set)
    uid: str = ""
    instead_of: datetime | None = None


def _moment(value: str, params: str) -> tuple[datetime, bool]:
    """(local time, is a whole day). A named time zone is taken as this laptop's own."""
    value = value.strip()
    if "VALUE=DATE" in params.upper().split(";") or re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value[:8], "%Y%m%d"), True
    stamp = datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    if value.endswith("Z"):
        stamp = stamp.replace(tzinfo=UTC).astimezone().replace(tzinfo=None)
    return stamp, False


def _plain(text: str) -> str:
    text = re.sub(r"\\[nN]", " ", text)
    return " ".join(re.sub(r"\\(.)", r"\1", text).split())[:120]


def parse_events(text: str) -> list[Event]:
    lines = re.sub(r"\r?\n[ \t]", "", text).splitlines()
    out: list[Event] = []
    row: dict[str, tuple[str, str]] | None = None
    skipped: set[datetime] = set()
    depth = 0  # Reminders sit inside an event and have fields of the same name.
    for line in lines:
        head, _, value = line.partition(":")
        key, _, params = head.partition(";")
        key = key.upper()
        if key == "BEGIN" and value.strip().upper() == "VEVENT":
            row, skipped, depth = {}, set(), 0
        elif row is None:
            continue
        elif key == "BEGIN":
            depth += 1
        elif key == "END" and depth:
            depth -= 1
        elif key == "END":
            try:
                if "DTSTART" in row and row.get("STATUS", ("", ""))[0].upper() != "CANCELLED":
                    start, whole = _moment(*row["DTSTART"])
                    end = _moment(*row["DTEND"])[0] if "DTEND" in row else None
                    rule = dict(
                        p.split("=", 1) for p in row.get("RRULE", ("", ""))[0].upper().split(";")
                        if "=" in p
                    )
                    out.append(Event(
                        _plain(row.get("SUMMARY", ("", ""))[0]) or "something without a title",
                        start, whole, end, rule, skipped, row.get("UID", ("", ""))[0],
                        _moment(*row["RECURRENCE-ID"])[0] if "RECURRENCE-ID" in row else None,
                    ))
            except ValueError:
                pass  # One odd entry must not hide the others.
            row = None
        elif not depth and key == "EXDATE":
            for part in value.split(","):
                try:
                    skipped.add(_moment(part, params)[0])
                except ValueError:
                    continue
        elif not depth:
            row.setdefault(key, (value, params))
    return out


def _happens(event: Event, day: date) -> datetime | None:
    """The start of this event on `day`, or None."""
    first = event.start.date()
    if day < first:
        return None
    if not event.rule:
        if event.all_day and event.end:
            return event.start if day < event.end.date() or day == first else None
        return event.start if day == first else None
    rule, gap = event.rule, (day - first).days
    every = max(1, int(rule.get("INTERVAL", "1") or 1))
    freq = rule.get("FREQ", "")
    codes = re.findall(r"(?:^|,)(MO|TU|WE|TH|FR|SA|SU)", rule.get("BYDAY", ""))

    def _on(d: date) -> bool:
        if d < first:
            return False
        if codes and _DAY_CODES[d.weekday()] not in codes:
            return False
        if freq == "DAILY":
            return (d - first).days % every == 0
        if freq == "WEEKLY":
            weeks = ((d - timedelta(days=d.weekday()))
                     - (first - timedelta(days=first.weekday()))).days // 7
            return weeks % every == 0 and (bool(codes) or d.weekday() == first.weekday())
        if freq == "MONTHLY" and "BYDAY" not in rule:
            months = (d.year - first.year) * 12 + d.month - first.month
            return d.day == first.day and months % every == 0
        if freq == "YEARLY" and "BYDAY" not in rule:
            return (d.month, d.day) == (first.month, first.day) and (
                (d.year - first.year) % every == 0
            )
        return False

    if not _on(day):
        return None
    start = datetime.combine(day, event.start.time())
    if start in event.skipped:
        return None
    if until := rule.get("UNTIL"):
        try:
            last, whole = _moment(until, "")
            if (day > last.date()) if whole else (start > last):
                return None
        except ValueError:
            return None
    if (count := rule.get("COUNT", "")).isdigit():
        if gap > 5000 or sum(_on(first + timedelta(days=i)) for i in range(gap + 1)) > int(count):
            return None
    return start


def events_on(events: list[Event], day: date) -> list[tuple[datetime | None, str]]:
    """(time or None for the whole day, title) in order."""
    moved = {(e.uid, e.instead_of) for e in events if e.instead_of is not None}
    rows: list[tuple[datetime | None, str]] = []
    for event in events:
        start = _happens(event, day)
        if start is None or (event.instead_of is None and (event.uid, start) in moved):
            continue
        rows.append((None if event.all_day else start, event.title))
    return sorted(set(rows), key=lambda r: (r[0] or datetime.combine(day, time.min), r[1]))


def load_calendar(source: str, *, get: Callable[..., str] = fetch) -> list[Event]:
    if source.lower().startswith(("https://", "webcal://")):
        text = get(re.sub(r"^webcal", "https", source, flags=re.IGNORECASE), CALENDAR_HOSTS)
    else:
        path = Path(source)
        try:
            if path.suffix.lower() != ".ics" or path.stat().st_size > _MAX_FILE:
                raise LookupFailed("The calendar in my settings is not a usable .ics file.")
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            raise LookupFailed("I could not open the calendar file in my settings.") from None
    if "BEGIN:VCALENDAR" not in text[:2000]:
        raise LookupFailed("The calendar in my settings gave no calendar.")
    return parse_events(text)
