"""JARVIS's own bar and big display (offline; no window is ever created here)."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

import pytest

from hands_free_fakes import SILENCE, SPEECH, WEAK, Rig
from jarvis.interfaces import cli
from jarvis.interfaces.background import BackgroundApp
from jarvis.interfaces.screen import BIG, HIDDEN, LABELS, SMALL, Screen, ScreenModel
from jarvis.interfaces.screen_art import BIG_BUTTONS, SMALL_BUTTONS, Artist, View, _bars
from jarvis.runtime.lifecycle import StartWithWindows
from jarvis.runtime.phrases import parse_screen_command
from jarvis.runtime.state import RuntimeState
from test_background import FakeTray


class Bench:
    """The background app with a screen that has no window."""

    def __init__(self, tmp: Path) -> None:
        self.rig = Rig()
        self.app = BackgroundApp(
            self.rig.session.config, session=self.rig.session, tray_factory=FakeTray,
            startup=StartWithWindows(self.rig.session.config.project_root, folder=tmp),
        )
        self.screen = self.app.screen
        self.rig.session.screen = self.screen
        self.rig.runtime._on_called = self.screen.called
        self.rig.runtime._on_state = self.app._state_changed
        self.rig.start()
        run_job = self.rig.runtime.run_job
        self.rig.runtime.run_job = lambda job: self._as_worker(run_job, job)

    def _as_worker(self, run_job: Any, job: Any) -> None:
        """Jobs run on the worker's thread in the real app; the rig has only one thread."""
        self.rig.runtime._worker_ident = threading.get_ident()
        try:
            run_job(job)
        finally:
            self.rig.runtime._worker_ident = None

    @property
    def shape(self) -> str:
        return self.screen.model.shape


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    return Bench(tmp_path)


@pytest.mark.parametrize(("text", "wish"), [
    ("Maximize yourself.", "big"), ("can you please maximise your self", "big"),
    ("maximize yourself JARVIS", "big"), ("minimize yourself", "small"),
    ("Close yourself.", "hide"), ("Clothes yourself", "hide"), ("close JARVIS", "hide"),
    ("open yourself", "show"), ("don't close yourself", ""), ("close Chrome", ""),
    ("maximize Word", ""), ("close yourself and open Word", ""), ("how do I close JARVIS", ""),
    ("close", ""), ("open jarvis folder", ""),
])
def test_only_whole_sentences_about_itself_count(text: str, wish: str) -> None:
    assert parse_screen_command(text) == wish


def test_the_owners_whole_story(bench: Bench) -> None:
    rig = bench.rig
    assert bench.shape == SMALL  # The bar is there from the start.
    rig.wake_and_ask("Hey Jarvis, maximize yourself")
    assert bench.shape == BIG
    rig.ask("minimize yourself")
    assert bench.shape == SMALL
    rig.ask("maximize yourself")
    rig.ask("close yourself")
    assert bench.shape == HIDDEN
    assert rig.runtime.state is RuntimeState.STANDBY and rig.stream.is_open  # Still listening.
    assert rig.voice.said[-1] == "Okay sir, closing."
    rig.wake_and_ask("Hey Jarvis, what time is it?")
    assert bench.shape == SMALL


def test_calling_keeps_the_big_display(bench: Bench) -> None:
    bench.screen.change("big")
    bench.rig.wake_and_ask("Hey Jarvis, what time is it?")
    assert bench.shape == BIG


def test_other_sounds_never_bring_it_back(bench: Bench) -> None:
    rig = bench.rig
    bench.screen.change("hide")
    rig.stt.texts.append("we were talking about something")
    rig.hear((SILENCE, 400), (WEAK, 80), (SPEECH, 800), (SILENCE, 1500))
    rig.work()
    assert bench.shape == HIDDEN and rig.runtime.counts["wakes"] == 0


def test_an_uncertain_call_is_not_shown_as_listening(bench: Bench) -> None:
    runtime = bench.rig.runtime
    runtime.machine.move(RuntimeState.WAKE_DETECTED)
    assert bench.screen.model.state is RuntimeState.WAKE_DETECTED
    runtime._unsure = True
    assert bench.screen.model.state is RuntimeState.STANDBY


def test_typed_and_other_ways(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    session = bench.rig.session
    assert cli._route_through_automation("maximize yourself", session, source="typed")[0]
    assert bench.shape == BIG
    cli._route_through_automation("close yourself", session, source="typed", force_simulate=True)
    assert bench.shape == BIG  # A simulation changes nothing.
    bench.screen.press("smaller")
    assert bench.shape == SMALL
    bench.screen.press("close")
    assert bench.shape == HIDDEN
    bench.app._show_screen()
    assert bench.shape == SMALL
    while not bench.app.events.empty():
        bench.app.events.get_nowait()
    bench.screen.press("keyboard")
    assert bench.app.events.get_nowait() == "open"
    session.screen = None  # In a terminal there is no display.
    assert "start_jarvis_background" in cli._route_through_automation(
        "maximize yourself", session, source="typed")[1]


def test_dictated_words_are_not_commands(bench: Bench) -> None:
    requests = bench.rig.session.get_requests()
    requests.dictating = "word"
    written: list[str] = []
    requests._dictate = lambda *a, **k: written.append("x")
    try:
        bench.rig.runtime._dictating()
        assert bench.shape == SMALL
        assert parse_screen_command("close yourself") == "hide"
        requests.in_progress = lambda *_a: cli_reply()
        assert cli._route_through_automation("close yourself", bench.rig.session)[1] == "written"
        assert bench.shape == SMALL
    finally:
        requests.dictating = ""


def cli_reply() -> Any:
    from jarvis.planning.workflow import WorkflowReply

    return WorkflowReply("written")


def test_every_state_has_a_label_and_rest_costs_nothing(bench: Bench) -> None:
    assert set(LABELS) == set(RuntimeState)
    model = bench.screen.model
    assert model.frame_s() is None  # The resting bar is not redrawn.
    model.shape = BIG
    assert model.frame_s() == 0.1
    model.shape = HIDDEN
    assert model.frame_s() is None
    assert ScreenModel(lambda: None).view(0.0).label == "Starting"


def test_confirmation_is_only_announced(bench: Bench) -> None:
    from jarvis.interfaces.screen_art import AMBER

    bench.rig.runtime.machine.move(RuntimeState.LISTENING)
    bench.rig.runtime.machine._state = RuntimeState.AWAITING_CONFIRMATION
    assert bench.screen.model.view(0.0).colour == AMBER
    names = {b.name for b in (*SMALL_BUTTONS, *BIG_BUTTONS)}
    assert names == {"orb", "bigger", "smaller", "close", "settings", "keyboard", "mic", "pause"}


def test_a_window_that_cannot_start_leaves_jarvis_usable(bench: Bench) -> None:
    bench.rig.session.screen = None
    bench.app._show_screen()
    assert bench.app.events.get_nowait() == "open"
    Screen(lambda: None, menu=list, on_type=lambda: None).refresh()  # No window yet: no error.


@pytest.mark.parametrize("big", [False, True])
def test_the_drawing_fills_its_shape_and_frees_its_memory(big: bool) -> None:
    art = Artist(big, 1.0)
    try:
        quiet = art.draw(View(label="Standby")).pixels()
        loud = art.draw(View(label="Listening", levels=(1.0,) * 10, energy=1.0)).pixels()
        assert quiet != loud and quiet[3] == 0  # The corner is see-through.
        middle = (art.size[1] // 2 * art.size[0] + art.size[0] // 2) * 4
        assert loud[middle + 3] > 200
        for b in art.buttons:
            assert art.button_at(b.x + 6, b.y + 6) == b.name  # 6 = the clear margin.
        assert art.button_at(0, 0) == ""
    finally:
        art.close()
        art.close()


def test_the_wave_is_the_same_on_both_sides() -> None:
    bars = _bars((0.2, 0.4, 0.9), 19)
    assert len(bars) == 19 and bars == bars[::-1] and max(bars) == bars[9] == 0.9


def _waiting(bench: Bench) -> Any:
    auto = bench.rig.session.get_automation()
    auto.arm()
    return auto


def test_close_yourself_takes_everything_away_at_once(bench: Bench) -> None:
    rig, app = bench.rig, bench.app
    auto = _waiting(bench)
    rig.wake_and_ask("Hey Jarvis, open Calculator")
    assert auto.pending_plan is not None and app.tray.visible
    while not app.events.empty():
        app.events.get_nowait()
    seen: list[tuple[str, bool]] = []
    say = rig.session.say
    rig.session.say = lambda text: (seen.append((bench.shape, app.tray.visible)), say(text))
    rig.ask("close yourself")
    assert seen == [(HIDDEN, False)]  # Gone before it even starts to speak.
    assert rig.voice.said[-1] == "Okay sir, closing."
    assert app.events.get_nowait() == "close"  # The typed window goes too.
    assert auto.pending_plan is None and auto.armed
    assert rig.runtime.state is RuntimeState.STANDBY and rig.stream.is_open


def test_nothing_is_answered_until_it_is_called(bench: Bench) -> None:
    rig = bench.rig
    rig.wake_and_ask("Hey Jarvis, close yourself")
    said, turns = len(rig.voice.said), rig.runtime.counts["turns"]
    rig.hear((SILENCE, 400), (SPEECH, 900), (SILENCE, 1500))
    rig.work()
    assert (len(rig.voice.said), rig.runtime.counts["turns"]) == (said, turns)
    assert bench.shape == HIDDEN and not bench.app.tray.visible
    rig.wake_and_ask("Hey Jarvis, what time is it?")
    assert bench.shape == SMALL and bench.app.tray.visible


def test_the_x_button_and_the_menu_do_the_same(bench: Bench, monkeypatch: Any) -> None:
    from jarvis.interfaces import screen as module

    monkeypatch.setattr(module, "_later", lambda action: action())
    auto = _waiting(bench)
    for close in (
        lambda: bench.screen.press("close"),
        lambda: next(m for m in bench.app.menu() if m and "Close until" in m.text).action(),
    ):
        bench.rig.wake_and_ask("Hey Jarvis, open Calculator")
        assert auto.pending_plan is not None
        close()
        assert auto.pending_plan is None and bench.shape == HIDDEN
        assert bench.rig.runtime.state is RuntimeState.STANDBY and not bench.app.tray.visible


def test_the_icon_stays_when_it_cannot_hear_its_name(bench: Bench) -> None:
    bench.screen.change("hide")
    bench.rig.runtime.mute()
    assert bench.app.tray.visible
    bench.rig.runtime.resume()
    assert not bench.app.tray.visible


def test_a_reminder_is_spoken_but_opens_nothing_while_closed(bench: Bench) -> None:
    app = bench.app
    bench.screen.change("hide")
    assert app.events.get_nowait() == "close"
    app._notice("[REMINDER] water")
    assert app.events.empty() and "water" in app.model.history[-1]
    bench.rig.session._tts.enabled = False  # Without a voice it must be seen.
    app._notice("[REMINDER] water")
    assert app.events.get_nowait() == "open"


def test_starting_it_again_brings_it_back(bench: Bench, monkeypatch: Any) -> None:
    from jarvis.interfaces import background

    monkeypatch.setattr(background, "already_listening", lambda: True)
    asked: list[bool] = []
    monkeypatch.setattr(background, "show_running_copy", lambda: asked.append(True) or True)
    assert bench.app.run() == 0 and asked == [True]


@pytest.mark.parametrize(("updated", "ends", "ended", "shown"), [
    (True, True, 1, 0),  # The old version makes room and the new one starts.
    (True, False, 1, 0),  # It does not close: say so, never force it.
    (False, True, 0, 1),  # The same version: it only shows itself.
])
def test_starting_it_after_an_update_replaces_the_old_version(
    bench: Bench, monkeypatch: Any, updated: bool, ends: bool, ended: int, shown: int
) -> None:
    from jarvis.interfaces import background

    log: list[str] = []
    running = [True]

    def _end() -> bool:
        log.append("end")
        running[0] = not ends
        return ends

    monkeypatch.setattr(background, "already_listening", lambda: running[0])
    monkeypatch.setattr(background, "running_copy_started", lambda: 100.0)
    monkeypatch.setattr(background, "changed_since", lambda started, _root: updated)
    monkeypatch.setattr(background, "end_running_copy", _end)
    monkeypatch.setattr(background, "show_running_copy", lambda: log.append("show") or True)
    monkeypatch.setattr(background, "_refuse", lambda text: log.append(text) or 1)
    monkeypatch.setattr(bench.app.tray, "start", lambda: log.append("started") or False)
    bench.app.run()
    assert log.count("end") == ended and log.count("show") == shown
    assert ("started" in log) == (updated and ends)
    if updated and not ends:
        assert "Exit JARVIS" in log[-1]


def test_an_update_is_noticed_by_the_files_time(tmp_path: Path) -> None:
    from jarvis.runtime.lifecycle import changed_since

    code = tmp_path / "src" / "jarvis" / "deep" / "x.py"
    code.parent.mkdir(parents=True)
    code.write_text("")
    os.utime(code, (1000, 1000))
    assert changed_since(999, tmp_path) and not changed_since(1001, tmp_path)
    saved = tmp_path / "data" / "personal.json"
    saved.parent.mkdir()
    saved.write_text("{}")  # A saved reminder is not an update.
    assert not changed_since(1001, tmp_path)
