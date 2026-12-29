"""Built-in app list, the installed Start menu apps, and the fixed Phase 5 actions."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppSpec:
    """Static definition of an approved local Windows application."""

    app_id: str
    display_name: str
    is_browser: bool
    process_names: frozenset[str]
    aliases: frozenset[str]
    candidate_executables: tuple[str, ...]
    app_user_id: str = ""  # Start menu apps only: the ID Windows starts them by.
    program: str = ""  # Start menu apps only: normalized program path, if Windows gives one.


APPROVED_APP_SPECS: dict[str, AppSpec] = {
    "notepad": AppSpec(
        app_id="notepad",
        display_name="Notepad",
        is_browser=False,
        process_names=frozenset({"notepad.exe"}),
        aliases=frozenset({"notepad", "note pad"}),
        candidate_executables=("notepad.exe",),
    ),
    "calculator": AppSpec(
        app_id="calculator",
        display_name="Calculator",
        is_browser=False,
        process_names=frozenset(
            {"calculatorapp.exe", "calculator.exe", "applicationframehost.exe"}
        ),
        aliases=frozenset({"calculator", "calc"}),
        candidate_executables=("calc.exe",),
    ),
    "chrome": AppSpec(
        app_id="chrome",
        display_name="Google Chrome",
        is_browser=True,
        process_names=frozenset({"chrome.exe"}),
        aliases=frozenset({"chrome", "google chrome"}),
        candidate_executables=(
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        ),
    ),
    "edge": AppSpec(
        app_id="edge",
        display_name="Microsoft Edge",
        is_browser=True,
        process_names=frozenset({"msedge.exe"}),
        aliases=frozenset({"edge", "microsoft edge"}),
        candidate_executables=(
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ),
    ),
    "spotify": AppSpec(
        app_id="spotify",
        display_name="Spotify",
        is_browser=False,
        process_names=frozenset({"spotify.exe"}),
        aliases=frozenset({"spotify"}),
        candidate_executables=(
            r"%APPDATA%\Spotify\Spotify.exe",
            r"%LOCALAPPDATA%\Microsoft\WindowsApps\Spotify.exe",
        ),
    ),
}

ALIAS_TO_APP_ID: dict[str, str] = {
    alias: spec.app_id
    for spec in APPROVED_APP_SPECS.values()
    for alias in spec.aliases
}

SUPPORTED_BROWSER_IDS: frozenset[str] = frozenset(
    spec.app_id for spec in APPROVED_APP_SPECS.values() if spec.is_browser
)

# Narrow finite Phase 5 action catalog (no arbitrary commands or strings).
PHASE5_ACTIONS: frozenset[str] = frozenset(
    {
        "open_application",
        "focus_application",
        "previous_application",
        "minimize_window",
        "maximize_window",
        "restore_window",
        "show_desktop",
        "next_tab",
        "previous_tab",
        "select_tab",
        "new_tab",
        "reopen_closed_tab",
        "volume_up",
        "volume_down",
        "mute_system",
        "unmute_system",
    }
)


# Start menu apps found on this computer (filled by `apps.InstalledApps`, never by speech).
_INSTALLED_SPECS: dict[str, AppSpec] = {}


def register_installed(specs: list[AppSpec]) -> None:
    global _INSTALLED_SPECS
    _INSTALLED_SPECS = {s.app_id: s for s in specs if s.app_id not in APPROVED_APP_SPECS}


def installed_specs() -> list[AppSpec]:
    return list(_INSTALLED_SPECS.values())


def app_spec(app_id: str | None) -> AppSpec | None:
    """The built-in app or the installed Start menu app with this ID."""
    if not app_id:
        return None
    return APPROVED_APP_SPECS.get(app_id) or _INSTALLED_SPECS.get(app_id)


def app_name(app_id: str | None, default: str = "application") -> str:
    spec = app_spec(app_id)
    return spec.display_name if spec else (app_id or default)


def resolve_app_id(raw_name: str | None) -> str | None:
    if not raw_name or not isinstance(raw_name, str):
        return None
    cleaned = raw_name.strip().lower()
    if cleaned.startswith("the "):
        cleaned = cleaned[4:].strip()
    return ALIAS_TO_APP_ID.get(cleaned)


def resolve_trusted_executable(app_id: str) -> Path | None:
    """Resolve an approved app to a verified absolute OS/vendor path (never CWD)."""
    spec = APPROVED_APP_SPECS.get(app_id)
    if spec is None:
        return None
    for candidate in spec.candidate_executables:
        if "%" in candidate or "\\" in candidate:
            expanded = os.path.expandvars(candidate)
            p = Path(expanded)
            if p.is_file():
                return p.resolve()
        else:
            # Resolve bare system binary names only via system PATH; reject relative CWD hits.
            found = shutil.which(candidate)
            if found:
                p = Path(found).resolve()
                cwd = Path.cwd().resolve()
                if p.parent != cwd and p.is_file():
                    return p
    return None


def discover_installed_apps() -> list[dict[str, object]]:
    """Read-only inventory of approved app aliases (no private paths exposed)."""
    items: list[dict[str, object]] = []
    for app_id, spec in APPROVED_APP_SPECS.items():
        exe = resolve_trusted_executable(app_id)
        items.append(
            {
                "app_id": app_id,
                "display_name": spec.display_name,
                "installed": exe is not None,
                "is_browser": spec.is_browser,
            }
        )
    return items
