"""Shared safety net: automatic tests never start a real Ollama server."""

from __future__ import annotations

import subprocess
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
    from jarvis.automation import apps, launcher, windows, writer

    def _refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("A test tried to act on the real desktop.")

    monkeypatch.setattr(apps.InstalledApps, "warm", lambda self: None)
    _set_default(monkeypatch, apps.InstalledApps, reader=lambda: [])
    _set_default(monkeypatch, launcher.RealLauncher, popen=_refuse)
    _set_default(monkeypatch, writer.RealTextWriter, popen=_refuse)
    monkeypatch.setattr(
        windows, "subprocess", SimpleNamespace(Popen=_refuse, DEVNULL=subprocess.DEVNULL)
    )
    monkeypatch.setattr(windows.RealWindowsAdapter, "_issue_close", _refuse)
    monkeypatch.setattr(writer, "_send", _refuse)
    monkeypatch.setattr(writer, "_message", _refuse)
