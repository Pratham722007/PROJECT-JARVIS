"""Every app in the Windows Start menu: listing, spoken-name matching and window ownership.

Guarantees:
- An app is started only by an ID that Windows itself listed. Spoken text only picks an entry.
- Uninstallers, installers, manuals, web links and "reset" shortcuts are never listed.
- Names, paths and window titles stay in memory (never logged or written to reports).
"""

from __future__ import annotations

import difflib
import ntpath
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from jarvis.automation.catalog import (
    ALIAS_TO_APP_ID,
    APPROVED_APP_SPECS,
    AppSpec,
    register_installed,
)

_NOT_AN_APP_RE = re.compile(
    r"\b(?:un-?install\w*|remove|reset|repair|read ?me|manuals?|documentation|docs|release notes|"
    r"what'?s new|faqs?|licen[cs]e|web ?site|home ?page|changelog|help)\b|"
    r"^install\b|\bon the web\b",
    re.IGNORECASE,
)
_NOT_A_PROGRAM_EXT = (".chm", ".htm", ".html", ".url", ".txt", ".pdf", ".md", ".rtf", ".hlp",
                      ".xps")
# Programs that show many different things, so sharing one of these proves nothing.
_SHARED_HOSTS = frozenset({
    "cmd.exe", "powershell.exe", "pwsh.exe", "python.exe", "pythonw.exe", "py.exe", "mmc.exe",
    "explorer.exe", "rundll32.exe", "javaw.exe", "java.exe", "wscript.exe", "msiexec.exe",
    "chrome_proxy.exe", "msedge_proxy.exe", "applicationframehost.exe", "control.exe",
    "windowsterminal.exe", "wsl.exe", "bash.exe",
})
_VENDORS = ("google", "microsoft", "adobe", "ms", "windows")
_NAME_TAIL_RE = re.compile(
    r"\s+(?:apps?|applications?|windows?|programs?|software|desktop app)$", re.IGNORECASE
)
# What people call an app -> the name Windows shows.
_NICKNAMES: dict[str, str] = {
    "vscode": "visual studio code", "vs": "visual studio", "code": "visual studio code",
    "cmd": "command prompt", "terminal": "terminal", "files": "file explorer",
    "myfiles": "file explorer", "explorer": "file explorer", "fileexplorer": "file explorer",
    "thispc": "file explorer", "mycomputer": "file explorer", "browser": "google chrome",
    "store": "microsoft store", "ppt": "powerpoint", "yt": "youtube", "wordpad": "wordpad",
}
# What Whisper tends to write for names it does not know. Used only when nothing else matches.
_HEARD_AS: dict[str, str] = {
    "crow": "chrome", "crome": "chrome", "krome": "chrome", "chrom": "chrome", "grome": "chrome",
    "cromb": "chrome", "notepat": "notepad", "notpad": "notepad", "spotifi": "spotify",
    "spottyfi": "spotify", "spotifive": "spotify", "calculate": "calculator",
    "cloud": "claude", "claud": "claude", "clod": "claude", "clawed": "claude", "clode": "claude",
    "chatgbt": "chatgpt", "chatgp": "chatgpt", "chargpt": "chatgpt", "chatgptt": "chatgpt",
    "chadgpt": "chatgpt", "chatjpt": "chatgpt", "jatgpt": "chatgpt",
    "jiminy": "gemini", "geminy": "gemini", "jemini": "gemini", "gemani": "gemini",
    "gemany": "gemini", "antigravty": "antigravity", "aunticgravity": "antigravity",
    "whatsup": "whatsapp", "whatsab": "whatsapp", "watsapp": "whatsapp",
}


# The owner says the short name and means this app, although another one has exactly that name.
_MEANS: dict[str, str] = {"antigravity": "antigravityide", "googleantigravity": "antigravityide"}


def squash(name: str) -> str:
    """'Whats App' and 'WhatsApp' must compare equal."""
    return re.sub(r"[^a-z0-9+#]", "", name.lower())


def _words(name: str) -> list[str]:
    return re.findall(r"[a-z0-9+#]+", name.lower())


def clean_spoken_name(raw: str) -> str:
    out = re.sub(r"\s+", " ", raw.strip().strip(".,!?\"'")).lower()
    return re.sub(r"^(?:up\s+)?(?:the|my|a|an|this)\s+", "", out)


def is_real_app(name: str, app_user_id: str, target: str) -> bool:
    """False for uninstallers, manuals, links and similar Start menu clutter."""
    if not name.strip() or not app_user_id.strip():
        return False
    if re.match(r"^[a-z][a-z0-9+.-]+://", app_user_id, re.IGNORECASE):
        return False
    if target.lower().endswith(_NOT_A_PROGRAM_EXT) or app_user_id.lower().endswith(
        _NOT_A_PROGRAM_EXT
    ):
        return False
    packaged = "!" in app_user_id or "._crx_" in app_user_id
    return packaged or _NOT_AN_APP_RE.search(name) is None


def _read_start_menu() -> list[tuple[str, str, str]]:
    """(name, application ID, program path) for everything Windows lists under Start."""
    if sys.platform != "win32":
        return []
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    try:
        folder = win32com.client.Dispatch("Shell.Application").NameSpace("shell:AppsFolder")
        return [
            (
                str(item.Name or ""), str(item.Path or ""),
                str(item.ExtendedProperty("System.Link.TargetParsingPath") or ""),
            )
            for item in folder.Items()
        ]
    finally:
        pythoncom.CoUninitialize()


@dataclass(frozen=True)
class AppMatch:
    """One app, or the names to choose between, or nothing."""

    app_id: str | None = None
    display_name: str = ""
    choices: tuple[str, ...] = ()


@dataclass
class _Entry:
    spec: AppSpec
    names: frozenset[str] = field(default_factory=frozenset)


class InstalledApps:
    """Start menu catalog, read once and refreshed when an unknown name is asked for."""

    def __init__(
        self,
        *,
        reader: Callable[[], list[tuple[str, str, str]]] = _read_start_menu,
        clock: Callable[[], float] = time.monotonic,
        refresh_after_s: float = 60.0,
    ) -> None:
        self._reader = reader
        self._clock = clock
        self._refresh_after_s = refresh_after_s
        self._lock = threading.Lock()
        self._entries: list[_Entry] | None = None
        self._read_at = 0.0

    def warm(self) -> None:
        """Read the list in the background so the first command does not wait for it."""
        threading.Thread(target=self._load, name="jarvis-app-list", daemon=True).start()

    def _load(self, *, force: bool = False) -> list[_Entry]:
        with self._lock:
            if self._entries is not None and not force:
                return self._entries
            try:
                rows = self._reader()
            except Exception:  # The five built-in apps still work without the Start menu.
                rows = []
            if rows or self._entries is None:
                self._entries = self._build(rows)
            self._read_at = self._clock()
            return self._entries

    @staticmethod
    def _build(rows: Iterable[tuple[str, str, str]]) -> list[_Entry]:
        entries: list[_Entry] = []
        taken: dict[str, _Entry] = {}
        for name, app_user_id, target in sorted(
            rows, key=lambda r: ("._crx_" in r[1], r[1])  # A real app wins over a web shortcut.
        ):
            name = name.strip()
            if not is_real_app(name, app_user_id, target):
                continue
            key = squash(name)
            if not key or key in taken or name.lower() in ALIAS_TO_APP_ID:
                continue
            exe = os.path.normcase(os.path.normpath(target)) if target else ""
            words = _words(name)
            names = {key}
            if len(words) > 1 and words[0] in _VENDORS:
                names.add("".join(words[1:]))
            plain = squash(re.sub(r"\(.*?\)|\b\d+(?:\.\d+)+\b|\b20\d\d\b", "", name))
            if plain:
                names.add(plain)
            spec = AppSpec(
                app_id=f"start:{app_user_id}", display_name=name, is_browser=False,
                process_names=frozenset(), aliases=frozenset(names), candidate_executables=(),
                app_user_id=app_user_id, program=exe,
            )
            entry = _Entry(spec, frozenset(names))
            taken[key] = entry
            entries.append(entry)
        register_installed([e.spec for e in entries])
        return entries

    def names(self) -> list[str]:
        found = {e.spec.display_name for e in self._load()}
        found.update(s.display_name for s in APPROVED_APP_SPECS.values())
        return sorted(found, key=str.lower)

    def find(self, spoken: str) -> AppMatch:
        """Match a spoken name. Close spellings count only when one app is clearly nearest."""
        match = self._find_once(spoken)
        if match.app_id or match.choices or not squash(spoken):
            return match
        if self._clock() - self._read_at < self._refresh_after_s:
            return match
        self._load(force=True)  # It may have been installed since the last look.
        return self._find_once(spoken)

    def _find_once(self, spoken: str) -> AppMatch:
        name = clean_spoken_name(spoken)
        built_in = self._exact(name, [])  # Known without reading the Start menu.
        if built_in.app_id:
            return built_in
        shorter = _NAME_TAIL_RE.sub("", name)
        match = self._look_up(name)
        if match.app_id or shorter == name:
            return match
        return self._look_up(shorter)  # "the Chrome app", but "WhatsApp" was tried whole first.

    def _look_up(self, name: str) -> AppMatch:
        if not squash(name) or len(name) > 60:
            return AppMatch()
        entries = self._load()
        exact = self._exact(name, entries)
        if exact.app_id:
            return exact
        nick = _NICKNAMES.get(squash(name))
        if nick and (hit := self._exact(nick, entries)).app_id:
            return hit

        wanted = _words(name)
        if len(wanted) > 1 and wanted[0] in _VENDORS:
            hit = self._exact(" ".join(wanted[1:]), entries)
            if hit.app_id or hit.choices:
                return hit
        partial = [e for e in entries if self._contains(wanted, _words(e.spec.display_name))]
        starts = [e for e in partial if _words(e.spec.display_name)[: len(wanted)] == wanted]
        for group in (starts, partial):
            if len(group) == 1:
                return self._one(group[0].spec)
        if partial:
            ranked = sorted(starts or partial, key=lambda e: len(e.spec.display_name))
            shortest = _words(ranked[0].spec.display_name)
            if all(_words(e.spec.display_name)[: len(shortest)] == shortest for e in ranked):
                return self._one(ranked[0].spec)  # "VLC media player" over "... skinned".
            return AppMatch(choices=tuple(e.spec.display_name for e in ranked[:4]))

        heard = _HEARD_AS.get(squash(name))
        if heard and (hit := self._exact(heard, entries)).app_id:
            return hit
        if heard and (hits := [e for e in entries if heard in _words(e.spec.display_name)]):
            return self._one(hits[0].spec)
        return self._closest(squash(name), entries)

    @staticmethod
    def _one(spec: AppSpec) -> AppMatch:
        return AppMatch(spec.app_id, spec.display_name)

    @staticmethod
    def _contains(wanted: list[str], have: list[str]) -> bool:
        return bool(wanted) and all(w in have for w in wanted) and any(len(w) > 2 for w in wanted)

    def _exact(self, name: str, entries: list[_Entry]) -> AppMatch:
        key = squash(name)
        if (meant := _MEANS.get(key)) and any(meant in e.names for e in entries):
            key = meant
        for alias, app_id in ALIAS_TO_APP_ID.items():
            if squash(alias) == key:
                return self._one(APPROVED_APP_SPECS[app_id])
        for entry in entries:
            if squash(entry.spec.display_name) == key:
                return self._one(entry.spec)
        hits = [e for e in entries if key in e.names]
        if len(hits) > 1:
            return AppMatch(choices=tuple(e.spec.display_name for e in hits[:4]))
        return self._one(hits[0].spec) if hits else AppMatch()

    def _closest(self, key: str, entries: list[_Entry]) -> AppMatch:
        if len(key) < 5:
            return AppMatch()
        pool: dict[str, AppSpec] = {
            squash(a): APPROVED_APP_SPECS[i] for a, i in ALIAS_TO_APP_ID.items()
        }
        for entry in entries:
            for known in entry.names:
                pool.setdefault(known, entry.spec)
        scored = sorted(
            ((difflib.SequenceMatcher(None, key, k).ratio(), k) for k in pool), reverse=True
        )
        if not scored or scored[0][0] < 0.82:
            return AppMatch()
        best = pool[scored[0][1]]
        rival = next((s for s, k in scored[1:] if pool[k] is not best), 0.0)
        if scored[0][0] - rival < 0.05:
            return AppMatch()
        return self._one(best)


def _claimed_by_other(exe: str, spec: AppSpec, specs: Iterable[AppSpec]) -> bool:
    return any(s.program == exe and s.app_id != spec.app_id for s in specs)


def window_belongs_to(
    spec: AppSpec, *, window_id: str, process_id: str, exe: str, title: str,
    specs: Iterable[AppSpec] = (), window_class: str = "",
) -> bool:
    """Does this window belong to that Start menu app? Pure, so tests need no desktop."""
    wanted = spec.app_user_id.lower()
    if wanted == "microsoft.windows.explorer":  # Listed without a program file.
        return window_class == "CabinetWClass" and ntpath.basename(exe).lower() == "explorer.exe"
    if window_id:
        if window_id.lower() == wanted:
            return True
        if "._crx_" in window_id.lower():
            return False  # A web app window belongs to that web app only.
    if process_id:
        return process_id.lower() == wanted and not window_id
    if "._crx_" in wanted or not spec.program or not exe:
        return False
    exe = os.path.normcase(exe)
    program, leaf = spec.program, ntpath.basename(spec.program)
    if leaf in _SHARED_HOSTS:
        return squash(spec.display_name) in squash(title)
    if exe == program:
        return True
    home = ntpath.dirname(program)
    in_windows = home.startswith(os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows")))
    if in_windows or home.count("\\") < 2 or not exe.startswith(home + "\\"):
        return False
    return not _claimed_by_other(exe, spec, specs)
