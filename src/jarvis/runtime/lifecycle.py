"""Single instance, and the optional "Start with Windows" shortcut (off by default)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from jarvis.core.logging_config import get_logger

logger = get_logger("runtime.lifecycle")

SHORTCUT_NAME = "JARVIS.lnk"
_ALREADY_EXISTS = 183


class SingleInstance:
    """A named lock that Windows frees by itself if JARVIS crashes."""

    def __init__(self, name: str = "Local\\JARVIS-hands-free") -> None:
        self._name = name
        self._handle: Any = None

    def acquire(self) -> bool:
        import win32api
        import win32event

        if self._handle is not None:
            return True
        handle = win32event.CreateMutex(None, False, self._name)
        if win32api.GetLastError() == _ALREADY_EXISTS:
            win32api.CloseHandle(handle)
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        import win32api

        handle, self._handle = self._handle, None
        if handle is not None:
            win32api.CloseHandle(handle)


def already_listening() -> bool:
    """True when another JARVIS on this account holds the lock."""
    probe = SingleInstance()
    if not probe.acquire():
        return True
    probe.release()
    return False


def changed_since(started: float, root: Path) -> bool:
    """Was JARVIS updated, or its settings edited, after this moment?"""
    files = [
        root / "main.py", *(root / "src" / "jarvis").rglob("*.py"),
        *(root / "config").glob("*.toml"), root / "data" / "profile.toml",
    ]
    for file in files:
        try:
            if file.stat().st_mtime > started:
                return True
        except OSError:
            continue
    return False


def startup_folder() -> Path:
    """The owner's own Startup folder. Its entries appear in Task Manager > Startup apps."""
    from win32com.shell import shell, shellcon

    return Path(shell.SHGetFolderPath(0, shellcon.CSIDL_STARTUP, None, 0))


class StartWithWindows:
    """One shortcut for the current user. No registry, service, task or admin rights."""

    def __init__(self, project_root: Path, folder: Path | None = None) -> None:
        self.project_root = project_root
        self._folder = folder

    @property
    def path(self) -> Path:
        return (self._folder or startup_folder()) / SHORTCUT_NAME

    def _expected(self) -> tuple[str, str]:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        return str(pythonw), f'"{self.project_root / "main.py"}" --background'

    def _load(self) -> Any:
        import pythoncom
        from win32com.client import Dispatch

        pythoncom.CoInitialize()
        return Dispatch("WScript.Shell").CreateShortcut(str(self.path))

    def is_ours(self) -> bool:
        if not self.path.is_file():
            return False
        link = self._load()
        target, arguments = self._expected()
        same = os.path.normcase(link.TargetPath) == os.path.normcase(target)
        return bool(same and link.Arguments == arguments)

    def enable(self) -> str:
        if self.path.exists() and not self.is_ours():
            return f"{SHORTCUT_NAME} in your Startup folder is not mine, so I left it alone."
        link = self._load()
        link.TargetPath, link.Arguments = self._expected()
        link.WorkingDirectory = str(self.project_root)
        link.Description = "JARVIS hands-free assistant"
        link.Save()
        if not self.is_ours():
            return "Windows did not save the Startup shortcut."
        return "JARVIS will start when you sign in, with your [startup] settings."

    def disable(self) -> str:
        if not self.path.exists():
            return "JARVIS does not start with Windows."
        if not self.is_ours():
            return f"{SHORTCUT_NAME} in your Startup folder is not mine, so I left it alone."
        self.path.unlink()
        return "JARVIS will no longer start with Windows."
