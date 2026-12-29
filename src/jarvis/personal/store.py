"""One small local file with what the owner asked JARVIS to keep.

Guarantees:
- Only words the owner told JARVIS to keep are saved. Conversations and audio never are.
- The file stays in the git-ignored `data` folder, is never sent anywhere and is never logged.
- A damaged file is put aside, never overwritten.
"""

from __future__ import annotations

import json
import msvcrt
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar

MAX_ITEMS = 300
MAX_TEXT = 500
_LISTS = ("reminders", "todo", "facts")
T = TypeVar("T")


def _empty() -> dict[str, Any]:
    return {"reminders": [], "todo": [], "facts": [], "shortcuts": {}, "city": ""}


def _checked(raw: Any) -> dict[str, Any]:
    """Keep only entries of the expected shape, so a hand-edited file cannot crash JARVIS."""
    if not isinstance(raw, dict):
        raise ValueError("not a table")
    data = _empty()
    for key in _LISTS:
        rows = raw.get(key, [])
        data[key] = [
            r for r in rows if isinstance(r, dict) and isinstance(r.get("text"), str)
        ][:MAX_ITEMS] if isinstance(rows, list) else []
    data["reminders"] = [r for r in data["reminders"] if _is_time(r.get("due"))]
    shortcuts = raw.get("shortcuts", {})
    if isinstance(shortcuts, dict):
        data["shortcuts"] = {
            k: v for k, v in shortcuts.items() if isinstance(k, str) and isinstance(v, str)
        }
    data["city"] = raw["city"] if isinstance(raw.get("city"), str) else ""
    return data


def _is_time(value: Any) -> bool:
    try:
        datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return True


class PersonalStore:
    """Reads the file when it changed, and replaces it in one step when something is saved."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._data = _empty()
        self._stamp: tuple[int, int] | None = None
        self.problem = ""

    @contextmanager
    def _only_one_program(self) -> Iterator[None]:
        """The terminal and the background app may both be open, so they take turns."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a+b") as gate:
            gate.seek(0)
            msvcrt.locking(gate.fileno(), msvcrt.LK_LOCK, 1)  # Waits up to 10 s, then OSError.
            try:
                yield
            finally:
                gate.seek(0)
                msvcrt.locking(gate.fileno(), msvcrt.LK_UNLCK, 1)

    def _refresh(self) -> None:
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            self._data, self._stamp = _empty(), None
            return
        stamp = (stat.st_mtime_ns, stat.st_size)
        if stamp == self._stamp:
            return
        try:
            self._data = _checked(json.loads(self.path.read_text(encoding="utf-8")))
        except ValueError:
            aside = self.path.with_suffix(f".damaged-{datetime.now():%Y%m%d-%H%M%S}.json")
            os.replace(self.path, aside)
            self._data, self._stamp = _empty(), None
            self.problem = (
                f"I could not read your saved reminders and lists. I kept the file as {aside.name}."
            )
            return
        self._stamp = stamp

    def read(self, look: Callable[[dict[str, Any]], T]) -> T:
        with self._lock:
            self._refresh()
            return look(self._data)

    def change(self, edit: Callable[[dict[str, Any]], T]) -> T:
        """Edit a copy, save it, and only then use it."""
        with self._lock, self._only_one_program():
            self._refresh()
            data = json.loads(json.dumps(self._data))
            result = edit(data)
            if data != self._data:
                draft = self.path.with_suffix(".tmp")
                draft.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                os.replace(draft, self.path)
                stat = self.path.stat()
                self._data, self._stamp = data, (stat.st_mtime_ns, stat.st_size)
            return result

    def add(self, key: str, row: dict[str, Any]) -> bool:
        def _edit(data: dict[str, Any]) -> bool:
            if len(data[key]) >= MAX_ITEMS:
                return False
            data[key].append({**row, "text": row["text"][:MAX_TEXT]})
            return True

        return self.change(_edit)
