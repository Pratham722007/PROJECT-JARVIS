"""Shared safety net: automatic tests never start a real Ollama server."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis.ai.ollama_client import OllamaServerManager


@pytest.fixture(autouse=True)
def _never_start_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    def _refuse(self: OllamaServerManager) -> None:
        raise AssertionError("A test tried to start the real Ollama server.")

    monkeypatch.setattr(OllamaServerManager, "_launch", _refuse)


def _set_default(monkeypatch: pytest.MonkeyPatch, cls: type, **defaults: object) -> None:
    init = cls.__init__
    monkeypatch.setattr(init, "__kwdefaults__", {**(init.__kwdefaults__ or {}), **defaults})


@pytest.fixture(autouse=True)
def _never_touch_the_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never read the real Start menu, start a program, press a key or reach Word."""
    from jarvis.automation import (
        app_remote,
        apps,
        chrome_profiles,
        desktop,
        launcher,
        windows,
        writer,
    )
    from jarvis.files import finder

    def _refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("A test tried to act on the real desktop.")

    monkeypatch.setattr(apps.InstalledApps, "warm", lambda self: None)
    _set_default(monkeypatch, apps.InstalledApps, reader=lambda: [])
    _set_default(monkeypatch, launcher.RealLauncher, popen=_refuse, opener=_refuse, raiser=_refuse)
    monkeypatch.setattr(launcher, "_explorer_windows", lambda: [])
    _set_default(monkeypatch, finder.FileFinder, drives=lambda: [], known=lambda: {})
    _set_default(monkeypatch, writer.RealTextWriter, popen=_refuse)
    monkeypatch.setattr(
        windows, "subprocess", SimpleNamespace(Popen=_refuse, DEVNULL=subprocess.DEVNULL)
    )
    monkeypatch.setattr(windows.RealWindowsAdapter, "_issue_close", _refuse)
    monkeypatch.setattr(writer, "_send", _refuse)
    monkeypatch.setattr(writer, "press_control", _refuse)
    _set_default(monkeypatch, app_remote.RealAppRemote, popen=_refuse)
    _set_default(monkeypatch, chrome_profiles.RealChromeProfiles, popen=_refuse, front=lambda: None)
    monkeypatch.setattr(chrome_profiles, "user_data_folder", lambda: Path("no-such-folder"))
    for name in ("_lock_windows", "_apply_brightness", "_place", "_invoke"):
        monkeypatch.setattr(desktop, name, _refuse)
    monkeypatch.setattr(desktop.RealDesktop, "_grab", _refuse)
    monkeypatch.setattr(writer, "_message", _refuse)


@pytest.fixture(autouse=True)
def _never_touch_the_owners_running_jarvis(monkeypatch: pytest.MonkeyPatch) -> None:
    from jarvis.interfaces import tray

    monkeypatch.setattr(tray, "_CLASS", "JarvisTestTray")


@pytest.fixture(autouse=True)
def _never_use_the_internet_or_real_notes(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """Lookups stay offline, and the owner's saved reminders and lists are never opened."""
    from jarvis.core.config import JarvisConfig
    from jarvis.online import fetch

    def _refuse(*_a: object, **_k: object) -> bytes:
        raise AssertionError("A test tried to reach the internet.")

    folder = tmp_path_factory.mktemp("data")
    monkeypatch.setattr(fetch, "_open", _refuse)
    monkeypatch.setattr(JarvisConfig, "data_dir", property(lambda self: folder))
