"""Single instance, and the optional start at sign-in (off by default)."""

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


class SignInTask:
    """One task of the owner's own account that starts JARVIS at sign-in.

    Windows opens the Startup folder last, after every other start-up program, which took two to
    five minutes. A sign-in task does not wait for them. It needs no administrator rights, runs
    with the owner's normal rights, and stands in Task Scheduler as "JARVIS".
    """

    NAME = "JARVIS"

    @staticmethod
    def _folder() -> tuple[Any, Any]:
        import pythoncom
        from win32com.client import Dispatch

        pythoncom.CoInitialize()
        service = Dispatch("Schedule.Service")
        service.Connect()
        return service, service.GetFolder("\\")

    def read(self) -> tuple[str, str] | None:
        """(program, arguments) of the task with this name, or None when there is none."""
        _, folder = self._folder()
        for task in folder.GetTasks(0):
            if task.Name == self.NAME:
                actions = task.Definition.Actions
                first = actions.Item(1) if actions.Count == 1 else None
                if first is None or first.Type != 0:
                    return "", ""
                return str(first.Path), str(first.Arguments)
        return None

    def save(self, target: str, arguments: str, working_directory: str) -> None:
        import win32api

        service, folder = self._folder()
        user = win32api.GetUserNameEx(2)  # COMPUTER\\name
        task = service.NewTask(0)
        task.RegistrationInfo.Description = "Starts the JARVIS hands-free assistant at sign-in."
        task.Principal.UserId = user
        task.Principal.LogonType = 3  # Only while the owner is signed in; no password is kept.
        task.Principal.RunLevel = 0  # Normal rights, never administrator.
        settings = task.Settings
        settings.DisallowStartIfOnBatteries = False
        settings.StopIfGoingOnBatteries = False
        settings.ExecutionTimeLimit = "PT0S"  # No end after three days.
        settings.Priority = 5  # Like a program you start yourself; the default is slower.
        settings.MultipleInstances = 2
        task.Triggers.Create(9).UserId = user  # At this owner's sign-in only.
        action = task.Actions.Create(0)
        action.Path, action.Arguments = target, arguments
        action.WorkingDirectory = working_directory
        folder.RegisterTaskDefinition(self.NAME, task, 6, "", "", 3)

    def remove(self) -> None:
        self._folder()[1].DeleteTask(self.NAME, 0)


class StartWithWindows:
    """A sign-in task, or a Startup shortcut where Windows refuses the task."""

    def __init__(
        self, project_root: Path, folder: Path | None = None, task: Any = None
    ) -> None:
        self.project_root = project_root
        self._folder = folder
        # With a folder of its own (tests), the real Task Scheduler is never touched.
        self._task = task or (SignInTask() if folder is None else None)

    @property
    def path(self) -> Path:
        return (self._folder or startup_folder()) / SHORTCUT_NAME

    def _expected(self) -> tuple[str, str]:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        return str(pythonw), f'"{self.project_root / "main.py"}" --background'

    def _matches(self, target: str, arguments: str) -> bool:
        wanted, wanted_arguments = self._expected()
        same = os.path.normcase(target) == os.path.normcase(wanted)
        return same and arguments == wanted_arguments

    def _load(self) -> Any:
        import pythoncom
        from win32com.client import Dispatch

        pythoncom.CoInitialize()
        return Dispatch("WScript.Shell").CreateShortcut(str(self.path))

    def _task_state(self) -> str:
        """"" (no task), "ours", "other", or "unknown" when Windows does not say."""
        if self._task is None:
            return ""
        try:
            found = self._task.read()
        except Exception as exc:
            logger.info("Task Scheduler could not be read: %s", type(exc).__name__)
            return "unknown"
        if found is None:
            return ""
        return "ours" if self._matches(*found) else "other"

    def _shortcut_is_ours(self) -> bool:
        if not self.path.is_file():
            return False
        link = self._load()
        return self._matches(link.TargetPath, link.Arguments)

    def is_ours(self) -> bool:
        return self._task_state() == "ours" or self._shortcut_is_ours()

    def at_once(self) -> bool:
        """Does it start right at sign-in, without waiting for the other programs?"""
        return self._task_state() == "ours"

    def _save_task(self) -> bool:
        state = self._task_state()
        if self._task is None or state in {"other", "unknown"}:
            return False
        try:
            self._task.save(*self._expected(), str(self.project_root))
        except Exception as exc:
            logger.info("Windows refused the sign-in task: %s", type(exc).__name__)
        return self.at_once()

    def enable(self) -> str:
        shortcut = self._shortcut_is_ours()
        if self.path.exists() and not shortcut:
            return f"{SHORTCUT_NAME} in your Startup folder is not mine, so I left it alone."
        if self._save_task():
            if shortcut:
                self.path.unlink()  # Otherwise it would start a second time, minutes later.
            return "JARVIS will start as soon as you sign in, with your [startup] settings."
        link = self._load()
        link.TargetPath, link.Arguments = self._expected()
        link.WorkingDirectory = str(self.project_root)
        link.Description = "JARVIS hands-free assistant"
        link.Save()
        if not self._shortcut_is_ours():
            return "Windows did not save the Startup shortcut."
        return (
            "JARVIS will start when you sign in, after your other start-up programs, with your "
            "[startup] settings."
        )

    def disable(self) -> str:
        shortcut, task = self._shortcut_is_ours(), self._task_state()
        if not shortcut and task != "ours":
            if self.path.exists():
                return f"{SHORTCUT_NAME} in your Startup folder is not mine, so I left it alone."
            return "JARVIS does not start with Windows."
        if shortcut:
            self.path.unlink()
        if task == "ours":
            try:
                self._task.remove()
            except Exception as exc:
                logger.warning("The sign-in task stayed: %s", type(exc).__name__)
                return "Windows did not let me remove the JARVIS task in Task Scheduler."
        return "JARVIS will no longer start with Windows."
