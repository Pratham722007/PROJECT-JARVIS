"""Watches the clock for saved reminders and alarms while JARVIS is running."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from jarvis.personal.store import PersonalStore
from jarvis.personal.when import next_time, say_day, say_time

_LATE = timedelta(minutes=2)  # Later than this means JARVIS was closed or the laptop asleep.
_LONGEST_WAIT_S = 20.0  # Short enough to notice that the laptop slept in between.
RING_EVERY_S = 40.0
RINGS = 8


class ReminderClock:
    """One quiet thread. It sleeps completely while nothing is saved."""

    def __init__(
        self,
        store: PersonalStore,
        tell: Callable[[str, bool], None],
        *,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._store = store
        self._tell = tell  # (words, is an alarm)
        self._now = now
        self._wake = threading.Event()
        self._stop = False
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._ringing: tuple[str, int, datetime] | None = None
        self.last: str = ""  # The last thing it reminded about, for "remind me again".

    # --- Control ---------------------------------------------------------------------------

    def start(self) -> None:
        with self._lock:
            if self._thread is None and not self._stop:
                self._thread = threading.Thread(
                    target=self._run, name="jarvis-reminders", daemon=True
                )
                self._thread.start()
        self._wake.set()

    def close(self) -> None:
        self._stop = True
        self._wake.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    @property
    def ringing(self) -> bool:
        return self._ringing is not None

    def silence(self) -> bool:
        """Stop a ringing alarm. False when none is ringing."""
        with self._lock:
            was, self._ringing = self._ringing, None
        return was is not None

    # --- Work ------------------------------------------------------------------------------

    def _run(self) -> None:
        while not self._stop:
            try:
                wait = self.check()
            except OSError:
                wait = _LONGEST_WAIT_S  # The file was busy. Look again soon.
            self._wake.wait(wait)
            self._wake.clear()

    def check(self) -> float | None:
        """Announce everything that is due. Returns the seconds until the next look."""
        now = self._now()
        for row, late in self._take_due(now):
            self._announce(row, late, now)
        self._ring_again(now)
        dues = self._store.read(
            lambda d: [datetime.fromisoformat(r["due"]) for r in d["reminders"]]
        )
        with self._lock:
            if self._ringing is not None:
                dues.append(self._ringing[2])
        if not dues:
            return None
        return min(_LONGEST_WAIT_S, max(0.05, (min(dues) - self._now()).total_seconds()))

    def _take_due(self, now: datetime) -> list[tuple[dict[str, Any], bool]]:
        def _edit(data: dict[str, Any]) -> list[tuple[dict[str, Any], bool]]:
            due, keep = [], []
            for row in data["reminders"]:
                moment = datetime.fromisoformat(row["due"])
                if moment > now:
                    keep.append(row)
                    continue
                due.append((dict(row), now - moment > _LATE))
                again = next_time(moment, row.get("repeat", ""), now)
                if again is not None:
                    keep.append({**row, "due": again.isoformat()})
            data["reminders"] = keep
            return due

        waiting = self._store.read(
            lambda d: any(datetime.fromisoformat(r["due"]) <= now for r in d["reminders"])
        )
        return self._store.change(_edit) if waiting else []

    def _announce(self, row: dict[str, Any], late: bool, now: datetime) -> None:
        alarm = row.get("kind") == "alarm"
        text = row["text"]
        self.last = text
        if late:
            moment = datetime.fromisoformat(row["due"])
            day = "today" if moment.date() == now.date() else (
                "yesterday" if (now.date() - moment.date()).days == 1
                else say_day(moment.date(), now)
            )
            what = "an alarm" if alarm else f"this reminder: {text}"
            self._tell(f"While I was away, you had {what}. It was for {day} at {say_time(moment)}.",
                       False)
            return
        if alarm:
            words = f"It is {say_time(now)}. " + (
                "Time to wake up, sir." if text == "wake up" else f"This is your alarm: {text}."
            )
            with self._lock:
                self._ringing = (words, 1, now + timedelta(seconds=RING_EVERY_S))
            self._tell(words + " Call me and say stop to end it.", True)
            return
        self._tell(f"Reminder, sir: {text}.", False)

    def _ring_again(self, now: datetime) -> None:
        with self._lock:
            if self._ringing is None or now < self._ringing[2]:
                return
            words, count, _ = self._ringing
            self._ringing = (
                (words, count + 1, now + timedelta(seconds=RING_EVERY_S)) if count + 1 < RINGS
                else None
            )
        self._tell(words, True)
