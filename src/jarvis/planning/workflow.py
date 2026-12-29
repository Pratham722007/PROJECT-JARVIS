"""Connects previewed plans, routines and file changes to the typed `/confirm <id>` gate.

One state-changing step is proposed at a time. A step runs only after its own confirmation,
its result is recorded, and the next step is proposed only if that result was a success.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from jarvis.automation.catalog import APPROVED_APP_SPECS, SUPPORTED_BROWSER_IDS
from jarvis.automation.launcher import LauncherProtocol, RealLauncher, default_browser_id
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.browser.registry import APPROVED_DESTINATIONS
from jarvis.files.sandbox import FileScope
from jarvis.files.service import FileOpResult, MovePlanItem, ScopedFileService
from jarvis.planning.planner import ExecutionPlan, PlanStep, PlanStepStatus
from jarvis.planning.runner import FocusTimer, MultiStepRunner, PlanRunSummary

_ROOT_ACTIONS = frozenset({"create_folder", "create_note", "open_note_notepad"})
MAX_CONFIRMED_MOVES = 10  # Every move must fit on screen before it can be approved.


@dataclass(frozen=True)
class WorkflowReply:
    text: str
    spoken: str = ""

    @property
    def speech_text(self) -> str:
        return self.spoken or self.text


def _to_step_status(status: ActionStatus) -> PlanStepStatus:
    return PlanStepStatus(status.value) if status.value in PlanStepStatus.__members__ else (
        PlanStepStatus.DENIED
    )


def _note_leaf(filename: str) -> str:
    return filename if filename.lower().endswith(".txt") else f"{filename}.txt"


def _join(parent: str, leaf: str) -> str:
    return f"{parent}\\{leaf}" if parent else leaf


class WorkflowCoordinator:
    """Session-scoped bridge from validated plans to supervised execution."""

    def __init__(
        self,
        *,
        controller: Any,
        files: ScopedFileService,
        timer: FocusTimer,
        runner: MultiStepRunner,
        ram_text_fn: Callable[[], str],
        launcher: LauncherProtocol | None = None,
    ) -> None:
        self._ctrl = controller
        self._files = files
        self._timer = timer
        self._runner = runner
        self._ram_text_fn = ram_text_fn
        self._launcher = launcher or RealLauncher()
        self._awaiting_id: int | None = None

    @property
    def launcher(self) -> LauncherProtocol:
        return self._launcher

    # --- Plans -------------------------------------------------------------------------

    def _bind_root(self, plan: ExecutionPlan) -> ExecutionPlan | str:
        """Fill in the write-approved folder for file steps, or explain what is missing."""
        if not any(s.action in _ROOT_ACTIONS and "alias" not in s.args for s in plan.steps):
            return plan
        writable = [
            g.alias for g in self._files.sandbox.list_grants() if g.scope == FileScope.WRITE
        ]
        if not writable:
            return (
                "This needs a folder you have approved for writing. Example:\n"
                "  /grant study C:\\Users\\you\\Documents\\Study write"
            )
        if len(writable) > 1:
            return (
                f"Several folders are approved for writing ({', '.join(sorted(writable))}). "
                f"Name one, for example: create folder Test in {sorted(writable)[0]}"
            )
        steps = tuple(
            replace(s, args={"alias": writable[0], **s.args}) if s.action in _ROOT_ACTIONS else s
            for s in plan.steps
        )
        return replace(plan, steps=steps)

    def _missing_root(self, plan: ExecutionPlan) -> str:
        for step in plan.steps:
            alias = step.args.get("alias")
            if not alias:
                continue
            grant = self._files.sandbox.get_grant(alias)
            needs_write = step.action in {"create_folder", "create_note"}
            if grant is None or (needs_write and grant.scope != FileScope.WRITE):
                scope = "write" if needs_write else "list_only"
                return (
                    f"No folder named '{alias}' is approved for this. "
                    f"Approve one first: /grant {alias} <full folder path> {scope}"
                )
        return ""

    def start(
        self, plan: ExecutionPlan, *, source: str = "typed", force_simulate: bool = False,
        preview_only: bool = False,
    ) -> WorkflowReply:
        """Show a plan and, when control is on, propose its first step for `/confirm`."""
        if plan.is_denied:
            return WorkflowReply(plan.format_preview(), plan.denied_reason)
        bound = self._bind_root(plan)
        missing = bound if isinstance(bound, str) else self._missing_root(bound)
        if isinstance(bound, str) or missing:
            text = missing or str(bound)
            if preview_only:
                text = f"{plan.format_preview()}\nSetup needed first: {text}"
            return WorkflowReply(text, "This needs an approved folder first.")
        plan = bound
        preview = plan.format_preview()
        if force_simulate:
            return WorkflowReply(
                f"[SIMULATION] {preview}\nNothing was changed.", "Simulation only."
            )
        self.cancel()
        self._runner.set_pending(plan)
        if preview_only:
            return WorkflowReply(f"{preview}\nNothing has run yet. Type /plan run to start.")
        if not self._ctrl.armed and any(s.requires_confirmation for s in plan.steps):
            return WorkflowReply(
                f"[SIMULATION] {preview}\nNothing was changed. "
                "To do it for real, type /control on and then /plan run.",
                "Simulation only. I showed the plan and changed nothing.",
            )
        nxt = self._advance(source)
        return WorkflowReply(f"{preview}\n\n{nxt.text}", nxt.speech_text)

    def run_or_resume(self, source: str = "typed") -> WorkflowReply:
        """`/plan run`: propose the current unfinished step (never repeats a finished one)."""
        step = self._runner.current_step()
        if step is None:
            return WorkflowReply("No plan is waiting. Preview one first with /plan <request>.")
        if step.requires_confirmation and not self._ctrl.armed:
            return WorkflowReply("Live control is off. Type /control on, then /plan run.")
        return self._advance(source)

    def cancel(self) -> bool:
        """Drop the active plan and its waiting approval. Finished steps stay finished."""
        had_plan = self._runner.active_plan is not None
        if self._awaiting_id is not None:
            pending = self._ctrl.pending_plan
            if pending is not None and pending.request_id == self._awaiting_id:
                self._ctrl.cancel_pending()
            self._awaiting_id = None
        if had_plan:
            self._runner.cancel()
        return had_plan

    def after_confirm(self, result: ExecutionResult) -> WorkflowReply | None:
        """Record a confirmed step and propose the next one. None if no plan is involved."""
        if self._runner.active_plan is None:
            self._awaiting_id = None
            return None
        if self._awaiting_id is None or result.request_id != self._awaiting_id:
            return WorkflowReply("(A plan is still waiting. /plan run continues it.)")
        self._awaiting_id = None
        if result.status == ActionStatus.EXPIRED:
            return WorkflowReply(
                "That step did not run. Type /plan run for a fresh approval, or /cancel."
            )
        return self._record(result, "typed")

    def _record(self, result: ExecutionResult, source: str) -> WorkflowReply:
        summary = self._runner.record_step(_to_step_status(result.status), result.message)
        return self._format_summary(summary) if summary is not None else self._advance(source)

    def _advance(self, source: str) -> WorkflowReply:
        step = self._runner.current_step()
        plan = self._runner.active_plan
        if step is None or plan is None:
            return WorkflowReply("The plan is no longer active.")
        result = self._propose_step(step, plan, source)
        if result.status == ActionStatus.AWAITING_CONFIRMATION:
            self._awaiting_id = result.request_id
            return WorkflowReply(
                f"Step {step.step_id} of {len(plan.steps)}:\n{result.message}",
                f"Step {step.step_id} is ready. Confirm in the terminal.",
            )
        nxt = self._record(result, source)
        return WorkflowReply(f"Step {step.step_id}: {result.message}\n{nxt.text}", nxt.speech_text)

    @staticmethod
    def _format_summary(summary: PlanRunSummary) -> WorkflowReply:
        head = {
            PlanStepStatus.VERIFIED: "finished: every step was verified",
            PlanStepStatus.PARTIAL: "stopped partway: finished steps were kept",
        }.get(summary.overall_status, f"stopped ({summary.overall_status.value})")
        lines = [f"Plan P{summary.plan_id} {head}."]
        lines.extend(
            f"  {o.step_id}. {o.status.value}: {o.message.splitlines()[0]}"
            for o in summary.outcomes
        )
        return WorkflowReply("\n".join(lines), lines[0].replace(f" P{summary.plan_id}", ""))

    # --- One step ----------------------------------------------------------------------

    def _propose_step(
        self, step: PlanStep, plan: ExecutionPlan, source: str
    ) -> ExecutionResult:
        act, args = step.action, step.args
        if act == "check_ram":
            return ExecutionResult(ActionStatus.VERIFIED, act, self._ram_text_fn())
        if act == "start_focus_timer":
            ok, msg = self._timer.start(int(args["minutes"]))
            return ExecutionResult(ActionStatus.VERIFIED if ok else ActionStatus.DENIED, act, msg)
        if act == "open_application":
            app_id = str(args["app_id"])
            later_nav = any(
                s.action.startswith("navigate") for s in plan.steps if s.step_id > step.step_id
            )
            # An open browser is enough here: the next step opens its own new tab.
            if app_id in SUPPORTED_BROWSER_IDS and later_nav and self._ctrl.armed:
                if self._ctrl.windows.list_windows(app_id=app_id):
                    name = APPROVED_APP_SPECS[app_id].display_name
                    return ExecutionResult(
                        ActionStatus.ALREADY_SATISFIED, act, f"{name} is already open."
                    )
            return self._ctrl.propose(act, target_app=app_id, source=source)
        if act in {"navigate_search", "navigate_destination", "open_destination"}:
            url = str(args.get("url") or APPROVED_DESTINATIONS[args["destination"]].base_url)
            app_id = str(args.get("app_id") or default_browser_id() or "chrome")
            return self._ctrl.propose_task(
                act,
                preview=f"Open {url} in a new {APPROVED_APP_SPECS[app_id].display_name} tab",
                side_effects=("Sends this address to the internet from your normal browser.",),
                execute=lambda: self._launcher.open_url(app_id, url),
                source=source,
            )
        if act == "create_folder":
            return self.propose_file_change(
                f"Create folder '{args['folder_name']}' in '{args['alias']}'",
                lambda: self._files.create_folder(args["alias"], "", args["folder_name"]),
                source=source,
            )
        if act == "create_note":
            leaf = _join(str(args.get("parent") or ""), _note_leaf(args["filename"]))
            return self.propose_file_change(
                f"Create note '{leaf}' in '{args['alias']}' ({len(args['content'])} characters)",
                lambda: self._files.create_note_file(
                    args["alias"], str(args.get("parent") or ""), args["filename"],
                    args["content"],
                ),
                source=source,
            )
        if act == "open_note_notepad":
            rel = _join(str(args.get("parent") or ""), _note_leaf(args["filename"]))
            return self._propose_path(step, rel, f"Open '{rel}' in Notepad", source)
        if act == "open_folder":
            return self._propose_path(
                step, "", f"Open folder '{args['alias']}' in File Explorer", source
            )
        if act == "open_workspace":
            return self._propose_path(
                step, "", f"Open workspace '{args['alias']}' in your editor", source
            )
        return ExecutionResult(ActionStatus.UNSUPPORTED, act, f"Step {act!r} is not supported.")

    def _propose_path(
        self, step: PlanStep, rel: str, preview: str, source: str
    ) -> ExecutionResult:
        return self.propose_open(step.action, str(step.args["alias"]), rel, preview, source)

    def propose_open(
        self, action: str, alias: str, rel: str, preview: str = "", source: str = "typed"
    ) -> ExecutionResult:
        """Open a granted folder, workspace or text file (path is re-checked at run time)."""
        path, _, err = self._files.sandbox.resolve_scoped(alias, rel)
        if path is None:
            return ExecutionResult(ActionStatus.DENIED, action, err)
        label = _join(alias, rel) if rel else alias
        opener = {
            "open_folder": self._launcher.open_folder,
            "open_workspace": self._launcher.open_workspace,
            "open_note_notepad": self._launcher.open_text_file,
        }[action]

        def _run() -> ExecutionResult:
            now, _, why = self._files.sandbox.resolve_scoped(alias, rel)
            if now is None or now != path:
                return ExecutionResult(ActionStatus.DENIED, action, why or "The path changed.")
            if action == "open_note_notepad" and now.suffix.lower() != ".txt":
                return ExecutionResult(
                    ActionStatus.DENIED, action, "Only .txt files are opened in Notepad."
                )
            if action != "open_note_notepad" and not now.is_dir():
                return ExecutionResult(ActionStatus.DENIED, action, "That is not a folder.")
            return opener(now, label)

        return self._ctrl.propose_task(
            action, preview=preview or f"Open '{label}'", execute=_run, source=source,
            side_effects=("Opens a window on your desktop.",),
        )

    # --- File changes ------------------------------------------------------------------

    def propose_file_change(
        self, preview: str, run: Callable[[], FileOpResult], *, source: str = "typed"
    ) -> ExecutionResult:
        def _run() -> ExecutionResult:
            res = run()
            status = (
                ActionStatus(res.status) if res.status in ActionStatus.__members__
                else ActionStatus.FAILED
            )
            undo = ""
            entry = self._files.journal.get(res.journal_id) if res.journal_id else None
            if entry is not None and entry.kind in {"rename", "move"}:
                undo = f" Undo with: /files undo {res.journal_id}"
            return ExecutionResult(status, "file_change", res.message + undo, dispatched=res.ok)

        return self._ctrl.propose_task(
            "file_change", preview=preview, execute=_run, source=source,
            side_effects=("Never overwrites or deletes a file.",),
        )

    def propose_organize(self, alias: str, moves: tuple[MovePlanItem, ...]) -> ExecutionResult:
        """Approve exactly the listed moves as one batch; stops at the first problem."""
        batch = tuple(m for m in moves if not m.conflict)[:MAX_CONFIRMED_MOVES]
        if not batch:
            return ExecutionResult(
                ActionStatus.ALREADY_SATISFIED, "file_change", "There is nothing to move."
            )

        def _run() -> FileOpResult:
            ids: list[int] = []
            for item in batch:
                res = self._files.apply_move(alias, item.src_rel, item.dst_rel)
                if not res.ok:
                    return FileOpResult(
                        False, "PARTIAL" if ids else res.status,
                        f"Moved {len(ids)} of {len(batch)} file(s), then stopped: {res.message}",
                    )
                ids.append(res.journal_id or 0)
            return FileOpResult(
                True, "VERIFIED",
                f"Moved {len(ids)} file(s). Undo each with /files undo "
                f"{ids[-1]} down to {ids[0]}." if len(ids) > 1
                else f"Moved 1 file. Undo with /files undo {ids[0]}.",
            )

        listing = "\n".join(f"    {m.src_rel} -> {m.dst_rel}" for m in batch)
        return self.propose_file_change(
            f"Move these {len(batch)} file(s) in '{alias}':\n{listing}", _run
        )
