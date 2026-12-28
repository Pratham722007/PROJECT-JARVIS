"""Supervised Phase 6 live checks driven through the same code as the JARVIS prompt.

The person types START, then every `/confirm <id>` themselves. Nothing is auto-approved.
Reports hold outcomes only: no audio, transcripts, window titles, or private paths.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis.automation.controller import AutomationController
from jarvis.automation.live_suite import SuiteStatus, _map_action_status
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.core.config import JarvisConfig
from jarvis.interfaces import cli

_OK = {ActionStatus.VERIFIED, ActionStatus.ALREADY_SATISFIED}


@dataclass(frozen=True)
class LiveCase:
    case_id: str
    group: str
    name: str
    commands: tuple[str, ...]


LIVE_CASES: tuple[LiveCase, ...] = (
    LiveCase("L01", "files", "Create a folder and note, then open it in Notepad",
             ("Create folder Lab and create note Memo with 'JARVIS test note'",)),
    LiveCase("L02", "files", "Rename a file and undo it",
             ("/files rename scratch check.txt -> renamed.txt", "undo that")),
    LiveCase("L03", "files", "Open a folder in File Explorer", ("/files open scratch",)),
    LiveCase("L04", "apps", "Start Calculator when it is closed", ("Open Calculator",)),
    LiveCase("L05", "audio", "Volume down one step, then back up", ("Volume down", "Volume up")),
    LiveCase("L06", "audio", "Mute, then unmute", ("Mute", "Unmute")),
    LiveCase("L07", "browser", "Search YouTube from one sentence",
             ("Open Chrome and search YouTube for Python tutorials",)),
    LiveCase("L08", "routines", "Run study mode (folder, Wikipedia, timer)", ("study mode",)),
    LiveCase("L09", "workspace", "Open this project in your editor",
             ("Open jarvis_repo workspace",)),
    LiveCase("L10", "speech", "Hear the JARVIS voice", ("/tts test",)),
    LiveCase("L11", "voice", "Ask for Calculator by voice", ("/listen",)),
)


class _Aborted(Exception):
    """The person ended the live session."""


class LivePhase6Session:
    """Runs selected cases one at a time and records what was actually observed."""

    def __init__(
        self,
        config: JarvisConfig,
        scratch: Path,
        *,
        controller: AutomationController,
        input_fn: Callable[[str], str] = input,
        output_fn: Callable[[str], None] = print,
        session: Any = None,
    ) -> None:
        self.config = config
        self.scratch = scratch
        self._in = input_fn
        self._out = output_fn
        self.session = session or cli._CliSessionState(config, cli.JarvisAssistant(config))
        self.ctrl = controller
        self.session._automation = controller
        self._results: list[ExecutionResult] = []
        original = controller.confirm

        def _recording_confirm(request_id: int) -> ExecutionResult:
            res = original(request_id)
            self._results.append(res)
            return res

        controller.confirm = _recording_confirm  # type: ignore[method-assign]

    def _type(self, text: str) -> str:
        if text.startswith("/"):
            out = cli._handle_slash_command(
                text, self.session.assistant, self.config, self.session
            )[1]
        else:
            out = cli._route_through_automation(text, self.session)[1]
        self._out(out)
        return out

    def _ask(self, prompt: str) -> str:
        try:
            answer = self._in(prompt).strip()
        except (EOFError, KeyboardInterrupt):
            raise _Aborted from None
        if answer.lower() in {"abort", "stop", "quit", "/stop"}:
            raise _Aborted
        return answer

    def _supervise(self, command: str) -> tuple[SuiteStatus, str]:
        """Type one command and let the person approve each step it proposes."""
        self._results.clear()
        out = self._type(command)
        while True:
            plan = self.ctrl.pending_plan
            if plan is None:
                break
            rid = plan.request_id
            answer = self._ask(f"Type /confirm {rid} to allow it, or skip, or abort: ")
            if answer.lower() in {"skip", "/cancel", "cancel"}:
                self._type("/cancel")
                return SuiteStatus.SKIPPED, "Skipped by the person at the keyboard"
            if answer != f"/confirm {rid}":
                self._out(f"  Not recognised. Type exactly /confirm {rid}, skip, or abort.")
                continue
            if self.ctrl.pending_plan is None:
                self._out("  That approval ran out of time. Nothing ran.")
                if self._ask("Type retry for a new one, or skip: ").lower() != "retry":
                    self._type("/cancel")
                    return SuiteStatus.BLOCKED, "Approval expired; nothing ran"
                resume = self.session.get_planner_runner().active_plan is not None
                self._type("/plan run" if resume else command)
                continue
            self._type(answer)
        bad = next((r for r in self._results if r.status not in _OK), None)
        if bad is not None:
            return _map_action_status(bad.status), bad.message.splitlines()[0]
        if not self._results:
            return SuiteStatus.BLOCKED, f"Nothing was proposed: {out.splitlines()[0]}"
        return SuiteStatus.PASS, "; ".join(
            r.message.splitlines()[0] for r in self._results
        )

    # --- Setup and independent checks per case ---------------------------------------

    def _before(self, case: LiveCase) -> tuple[SuiteStatus, str] | None:
        cid = case.case_id
        if cid in {"L01", "L02", "L03"}:
            self._type(f'/grant scratch "{self.scratch}" write')
            if cid == "L02":
                (self.scratch / "check.txt").write_text("check", encoding="utf-8")
        elif cid == "L08":
            self._type(f'/grant study_notes "{self.scratch}" list_only')
        elif cid == "L09":
            self._type(f'/grant jarvis_repo "{self.config.project_root}" list_only')
        elif cid in {"L04", "L11"}:
            while self.ctrl.windows.list_windows(app_id="calculator"):
                if self._ask("Close Calculator yourself, then press Enter (or skip): ") == "skip":
                    return SuiteStatus.SKIPPED, "Calculator was left open"
        elif cid in {"L05", "L06"}:
            state, err = self.ctrl._audio.get_state()
            if state is None:
                return SuiteStatus.BLOCKED, err or "No playback device"
            step = self.ctrl.volume_step_percent
            if cid == "L05" and state.volume_percent < step:
                return SuiteStatus.BLOCKED, "Windows volume is already near zero"
            if cid == "L06" and state.muted:
                return SuiteStatus.BLOCKED, "Windows is already muted"
        return None

    def _after(self, case: LiveCase, start: Any) -> str:
        """Return a problem found by an independent read-only check, or an empty string."""
        cid = case.case_id
        if cid == "L01":
            note = self.scratch / "Lab" / "Memo.txt"
            if not note.is_file() or note.read_text(encoding="utf-8") != "JARVIS test note":
                return "The note file is missing or different"
        if cid == "L02" and not (self.scratch / "check.txt").is_file():
            return "The original file name was not restored"
        if cid in {"L05", "L06"}:
            now, _ = self.ctrl._audio.get_state()
            if now != start:
                return "Volume or mute did not return to its starting state"
        if cid in {"L04", "L11"} and not self.ctrl.windows.list_windows(app_id="calculator"):
            return "No Calculator window was found afterwards"
        return ""

    def _speech_case(self) -> tuple[SuiteStatus, str]:
        out = self._type("/tts test")
        if not out.startswith("Playing"):
            return SuiteStatus.BLOCKED, out.splitlines()[0]
        time.sleep(1.0)
        heard = self._ask("Did you hear the whole sentence clearly? (yes/no/skip): ").lower()
        error = self.session.get_tts().last_error
        if heard in {"y", "yes"}:
            return SuiteStatus.PASS, "Heard by the person at the keyboard"
        if heard == "skip":
            return SuiteStatus.SKIPPED, "Skipped"
        return SuiteStatus.FAIL, f"Not heard clearly. {error}".strip()

    def _voice_case(self) -> tuple[SuiteStatus, str]:
        self._out('  When it says Listening, say: "Open Calculator". Then press Enter.')
        if self._ask("Press Enter when ready (or skip): ").lower() == "skip":
            return SuiteStatus.SKIPPED, "Skipped"
        self._results.clear()
        chosen_language = self.session.language
        reasons: list[str] = []
        try:
            for attempt in range(1, 4):
                self.session.last_voice = None
                self._out(cli._run_interactive_listen(self.session))
                plan = self.ctrl.pending_plan
                wanted = ("open_application", "calculator")
                if plan is not None and (plan.action, plan.target_app) == wanted:
                    break
                self.session.cancel_all()
                plan = None
                heard = self.session.last_voice
                # Words stay on screen; the report only gets the kind of problem.
                reason = "different words were heard"
                if heard is None:
                    reason = "voice did not start"
                elif heard.cancelled:
                    reason = "recording was cancelled"
                elif heard.error:
                    reason = heard.error
                reasons.append(f"try {attempt} ({self.session.language}): {reason}")
                self._out(f"  Not recognised: {reason.rstrip('.')}.")
                if attempt == 3:
                    break
                self.session.language = "en"
                if self._ask(
                    "  Press Enter to try again in English mode, or type skip: "
                ).lower() == "skip":
                    break
        finally:
            used_language = self.session.language
            self.session.language = chosen_language
        if plan is None:
            return SuiteStatus.FAIL, "Not recognised as Open Calculator; " + "; ".join(reasons)
        tries = f"recognised on try {len(reasons) + 1} (language={used_language}); "
        tries += "; ".join(reasons) + ("; " if reasons else "")
        answer = self._ask(f"Type /confirm {plan.request_id} to allow it, or skip: ")
        if answer != f"/confirm {plan.request_id}":
            self._type("/cancel")
            return SuiteStatus.PARTIAL, "Speech was recognised; the action was not approved"
        self._type(answer)
        last = self._results[-1]
        return _map_action_status(last.status), tries + last.message.splitlines()[0]

    def run_case(self, case: LiveCase) -> tuple[SuiteStatus, str]:
        self._out(f"\n[{case.case_id}] {case.name}")
        early = self._before(case)
        if early is not None:
            return early
        start = self.ctrl._audio.get_state()[0] if case.case_id in {"L05", "L06"} else None
        if case.case_id == "L10":
            return self._speech_case()
        if case.case_id == "L11":
            status, seen = self._voice_case()
        else:
            status, seen = SuiteStatus.PASS, ""
            for command in case.commands:
                self._out(f"  Typed for you: {command}")
                status, note = self._supervise(command)
                seen = f"{seen}; {note}".strip("; ")
                if status != SuiteStatus.PASS:
                    break
        if status == SuiteStatus.PASS:
            problem = self._after(case, start)
            if problem:
                return SuiteStatus.FAIL, problem
        return status, seen

    def run(self, cases: list[LiveCase]) -> list[tuple[LiveCase, SuiteStatus, str]]:
        """Run cases after START. An abort cancels the rest and always disarms."""
        rows: list[tuple[LiveCase, SuiteStatus, str]] = []
        self.ctrl.arm()
        try:
            for case in cases:
                try:
                    rows.append((case, *self.run_case(case)))
                except _Aborted:
                    rows.append((case, SuiteStatus.CANCELLED, "Ended by the person"))
                    break
                except Exception as exc:
                    self._type("/cancel")
                    rows.append((case, SuiteStatus.FAIL, f"{type(exc).__name__}: {exc}"))
                self._out(f"  Result: {rows[-1][1].value} - {rows[-1][2]}")
        finally:
            self.session.close()
            self._out("\nLive control is off again.")
        done = {row[0].case_id for row in rows}
        rows.extend(
            (c, SuiteStatus.CANCELLED, "Not started") for c in cases if c.case_id not in done
        )
        return rows
