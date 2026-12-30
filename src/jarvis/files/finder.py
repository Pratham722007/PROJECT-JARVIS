"""Finds a file or folder on this laptop by the name the owner says.

Only names are read, never what is inside a file. The list of names stays in memory for a few
minutes and is never saved, logged or sent. Windows' own folders, installed programs, hidden
items and folders that hold keys or passwords are left out.
"""

from __future__ import annotations

import difflib
import os
import re
import string
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from jarvis.files.sandbox import is_excluded_name

_SKIP = frozenset({
    "appdata", "application data", "anaconda3", "miniconda3", "node_modules", "site-packages",
    "npm-cache", "windows", "windows.old", "program files", "program files (x86)", "programdata",
    "$recycle.bin", "system volume information", "perflogs", "recovery", "msocache", "$windows.~bt",
})
_HIDDEN_OR_SYSTEM = 0x2 | 0x4
_KEEP_S = 120.0  # How long the list of names is used before the disk is read again.
_STALE_S = 10.0  # A name that is not found is looked up again if the list is older than this.
_MAX_NAMES = 600_000

_DOCS = (".doc", ".docx", ".rtf", ".odt")
_SHEETS = (".xls", ".xlsx", ".xlsm", ".csv", ".ods")
_SLIDES = (".ppt", ".pptx", ".pps", ".ppsx", ".odp")
_PICTURES = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff", ".svg")
_VIDEOS = (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v")
_SOUNDS = (".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".wma")
KINDS: dict[str, tuple[str, ...]] = {
    "word": _DOCS, "excel": _SHEETS, "powerpoint": _SLIDES, "picture": _PICTURES,
    "video": _VIDEOS, "sound": _SOUNDS, "pdf": (".pdf",), "text": (".txt", ".md", ".log"),
    "document": (*_DOCS, *_SHEETS, *_SLIDES, ".pdf", ".txt", ".md"),
}
# Opening one of these would run it. Text ones are shown in Notepad, the others in their folder.
SCRIPTS = frozenset({
    ".py", ".pyw", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
    ".sh", ".rb", ".pl", ".php", ".reg", ".inf", ".ahk", ".r", ".lua", ".tcl",
})
PROGRAMS = frozenset({
    ".exe", ".msi", ".msix", ".msixbundle", ".appx", ".appxbundle", ".appinstaller", ".com",
    ".scr", ".pif", ".cpl", ".msc", ".msp", ".mst", ".hta", ".jar", ".jnlp", ".lnk", ".url",
    ".website", ".scf", ".gadget", ".application", ".appref-ms", ".chm", ".hlp", ".xll", ".dll",
    ".sys", ".iso", ".img", ".vhd", ".vhdx", ".settingcontent-ms", ".library-ms", ".search-ms",
    ".searchconnector-ms", ".theme", ".themepack", ".rdp", ".diagcab", ".pyz", ".pyzw", ".wsb",
    ".mde", ".ade", ".adp", ".slk", ".iqy",
})
_SMALL_WORDS = frozenset({"the", "my", "a", "an", "of", "for", "and", "in", "on", "to", "is"})
_NUMBERS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "ten": "10",
}

# How well a name fits. Between two groups there is a clear difference.
EXACT, STARTS, CONTAINS, NEAR = 4, 3, 2, 1


@dataclass(frozen=True)
class Found:
    path: Path
    is_folder: bool
    fit: int

    @property
    def place(self) -> str:
        """The folder it is in, as people say it: 'Downloads' or 'the D drive'."""
        parent = self.path.parent
        return f"the {parent.drive[:1].upper()} drive" if parent == parent.parent else parent.name


def runs_when_opened(path: Path) -> bool:
    """True when opening the file would start a program instead of showing something."""
    suffix = path.suffix.lower()
    if suffix in SCRIPTS or suffix in PROGRAMS:
        return True
    try:  # Windows keeps its own list too.
        import ctypes

        return bool(suffix) and bool(ctypes.windll.shlwapi.AssocIsDangerous(suffix))
    except (AttributeError, OSError):
        return False


def name_words(name: str) -> list[str]:
    """'Unit2_BiologyNotes' and 'unit two biology notes' give the same words."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", " ", name)
    return [_NUMBERS.get(w, w) for w in re.findall(r"[^\W_]+", spaced.lower())]


def _near(word: str, have: Iterable[str]) -> bool:
    return any(
        h.startswith(word) and len(word) >= 3
        or len(word) >= 4 and difflib.SequenceMatcher(None, word, h).ratio() >= 0.8
        for h in have
    )


def fit_of(wanted: list[str], name: str) -> int:
    """0 = something else. Expects the words of the request."""
    have = name_words(name)
    key, own = "".join(wanted), "".join(have)
    if not key or not own:
        return 0
    if key == own:
        return EXACT
    main = [w for w in wanted if w not in _SMALL_WORDS] or wanted
    if have[: len(wanted)] == wanted:
        return STARTS
    if all(w in have for w in main) and any(len(w) > 2 for w in main):
        return CONTAINS
    if len(key) >= 5 and (
        all(w in have or _near(w, have) for w in main)
        or difflib.SequenceMatcher(None, key, own).ratio() >= 0.85
    ):
        return NEAR
    return 0


def _request_words(spoken: str) -> list[str]:
    wanted = name_words(spoken)
    while len(wanted) > 1 and wanted[0] in {"the", "my", "a", "an"}:
        wanted = wanted[1:]
    return wanted


def _fit_of_item(wanted: list[str], name: str, is_folder: bool) -> int:
    fit = fit_of(wanted, name if is_folder else os.path.splitext(name)[0])
    if fit < EXACT and not is_folder and fit_of(wanted, name) == EXACT:
        return EXACT  # "report pdf" for report.pdf
    return fit


def _drives() -> list[Path]:
    """Built-in and plugged-in disks. Network drives and DVDs are left out."""
    try:
        import ctypes

        kind = ctypes.windll.kernel32.GetDriveTypeW
        return [Path(f"{c}:\\") for c in string.ascii_uppercase if kind(f"{c}:\\") in (2, 3)]
    except (AttributeError, OSError):
        return []


def _known_folders() -> dict[str, Path]:
    """Desktop, Documents and so on, where Windows really keeps them (often in OneDrive)."""
    home = Path.home()
    names = {
        "desktop": "Desktop", "documents": "Personal", "pictures": "My Pictures",
        "videos": "My Video", "music": "My Music",
        "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    }
    found = {name: home / name.capitalize() for name in names}
    try:
        import winreg

        with winreg.OpenKey(  # Read only.
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            for name, value in names.items():
                try:
                    found[name] = Path(os.path.expandvars(winreg.QueryValueEx(key, value)[0]))
                except OSError:
                    pass
    except (ImportError, OSError):
        pass
    return {name: path for name, path in found.items() if path.is_dir()}


class FileFinder:
    """Reads file names when asked, and answers which ones fit a spoken name."""

    def __init__(
        self,
        *,
        drives: Callable[[], list[Path]] = _drives,
        known: Callable[[], dict[str, Path]] = _known_folders,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._read_drives, self._read_known = drives, known
        self._clock = clock
        self._lock = threading.Lock()
        self._folders: list[str] = []
        self._names: list[tuple[str, int, bool]] = []  # (name, number of its folder, is folder)
        self._read_at: float | None = None
        self._forget: threading.Timer | None = None

    def drives(self) -> list[Path]:
        return self._read_drives()

    def known(self) -> dict[str, Path]:
        return self._read_known()

    @property
    def ready(self) -> bool:
        """False when the next search has to read the disks first, which takes some seconds."""
        return self._read_at is not None and self._clock() - self._read_at < _KEEP_S

    def clear(self) -> None:
        with self._lock:
            self._folders, self._names, self._read_at = [], [], None
            if self._forget is not None:
                self._forget.cancel()
                self._forget = None

    # --- Reading names ---------------------------------------------------------------------

    @staticmethod
    def _walk(root: str, *, deep: bool = True) -> list[tuple[str, list[tuple[str, bool]]]]:
        out: list[tuple[str, list[tuple[str, bool]]]] = []
        todo, count = [root], 0
        while todo and count < _MAX_NAMES:
            folder = todo.pop()
            rows: list[tuple[str, bool]] = []
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for entry in entries:
                name = entry.name
                if name.startswith((".", "~$")) or is_excluded_name(name):
                    continue
                try:
                    attributes = entry.stat(follow_symlinks=False).st_file_attributes
                    if attributes & _HIDDEN_OR_SYSTEM or entry.is_symlink() or entry.is_junction():
                        continue
                    is_folder = entry.is_dir(follow_symlinks=False)
                except (OSError, AttributeError):
                    continue
                if is_folder:
                    if name.lower() in _SKIP:
                        continue
                    todo.append(entry.path)
                rows.append((name, is_folder))
            count += len(rows)
            out.append((folder, rows))
            if not deep:
                break
        return out

    def _load(self, *, force: bool = False) -> None:
        with self._lock:
            if self.ready and not force:
                return
            roots = [str(d) for d in self.drives()]
            results: list[list[tuple[str, list[tuple[str, bool]]]]] = [[] for _ in roots]

            def _read(i: int) -> None:
                results[i] = self._walk(roots[i])

            threads = [threading.Thread(target=_read, args=(i,), daemon=True)
                       for i in range(len(roots))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            folders: list[str] = []
            names: list[tuple[str, int, bool]] = []
            for result in results:
                for folder, rows in result:
                    folders.append(folder)
                    names.extend((name, len(folders) - 1, is_dir) for name, is_dir in rows)
            self._folders, self._names, self._read_at = folders, names, self._clock()
            if self._forget is not None:
                self._forget.cancel()
            self._forget = threading.Timer(_KEEP_S + 5, self.clear)  # Gives the memory back.
            self._forget.daemon = True
            self._forget.start()

    # --- Searching -------------------------------------------------------------------------

    def find(
        self, spoken: str, *, folders: bool | None = None, endings: tuple[str, ...] = (),
        inside: Path | None = None,
    ) -> list[Found]:
        """The best fitting items, newest first. `folders`: None = files and folders."""
        self._load()
        hits = self._search(spoken, folders, endings, inside)
        if not hits and self._read_at is not None and self._clock() - self._read_at > _STALE_S:
            self._load(force=True)  # It may be new.
            hits = self._search(spoken, folders, endings, inside)
        return hits

    def children(
        self, spoken: str, place: Path, *, folders: bool | None = None,
        endings: tuple[str, ...] = (),
    ) -> list[Found]:
        """What fits directly in one folder. It is read now, so new items are seen at once."""
        rows = next((rows for _, rows in self._walk(str(place), deep=False)), [])
        wanted, found = _request_words(spoken), []
        for name, is_folder in rows:
            if folders is not None and is_folder is not folders:
                continue
            if endings and (is_folder or not name.lower().endswith(endings)):
                continue
            if fit := _fit_of_item(wanted, name, is_folder):
                found.append(Found(place / name, is_folder, fit))
        best = max((f.fit for f in found), default=0)
        return self._newest_first([f for f in found if f.fit == best])

    def _search(
        self, spoken: str, folders: bool | None, endings: tuple[str, ...], inside: Path | None
    ) -> list[Found]:
        wanted = _request_words(spoken)
        if not wanted:
            return []
        below = os.path.normcase(str(inside)).rstrip("\\") if inside is not None else ""
        # There can be hundreds of thousands of names. A quick look at the letters picks the few
        # worth reading closely, and close spellings are tried only when nothing else fits.
        main = [w for w in wanted if w not in _SMALL_WORDS] or wanted
        key = "".join(wanted)
        pairs = [key[i:i + 2] for i in range(len(key) - 1)]
        for likely in (
            lambda low: all(w in low for w in main),
            lambda low: len(key) >= 5 and sum(p in low for p in pairs) >= 0.6 * len(pairs),
        ):
            hits = self._closest(wanted, likely, folders, endings, below)
            if hits:
                return self._newest_first(hits)
        return []

    def _closest(
        self, wanted: list[str], likely: Callable[[str], bool], folders: bool | None,
        endings: tuple[str, ...], below: str,
    ) -> list[Found]:
        best, hits = 0, []
        for name, number, is_folder in self._names:
            if folders is not None and is_folder is not folders:
                continue
            low = name.lower()
            if endings and (is_folder or not low.endswith(endings)) or not likely(low):
                continue
            if below:
                where = os.path.normcase(self._folders[number]).rstrip("\\")
                if where != below and not where.startswith(below + "\\"):
                    continue
            fit = _fit_of_item(wanted, name, is_folder)
            if fit and fit >= best:
                if fit > best:
                    best, hits = fit, []
                hits.append(Found(Path(self._folders[number]) / name, is_folder, fit))
        return [h for h in hits[:2000] if h.path.exists()]

    def _newest_first(self, hits: list[Found]) -> list[Found]:
        """The owner's main folders come before other places, then the newest first."""
        main = [os.path.normcase(str(p)) for p in self.known().values()]

        def _rank(hit: Found) -> tuple[bool, float]:
            place = os.path.normcase(str(hit.path.parent))
            try:
                changed = hit.path.stat().st_mtime
            except OSError:
                changed = 0.0
            return not any(place == m or place.startswith(m + "\\") for m in main), -changed

        return sorted(hits, key=_rank)
