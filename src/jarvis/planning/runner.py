"""Single-lock sequential runner for bounded ExecutionPlans + in-process FocusTimer."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from jarvis.planning.planner import ExecutionPlan, PlanStep, PlanStepStatus

PLAN_IDLE_TIMEOUT_S = 600.0
_STEP_OK = frozenset({PlanStepStatus.VERIFIED, PlanStepStatus.ALREADY_SATISFIED})


@dataclass(frozen=True)
class StepOutcome:
    step_id: int
    action: str
    status: PlanStepStatus
    message: str


@dataclass(frozen=True)
class PlanRunSummary:
    plan_id: int
    overall_status: PlanStepStatus
    outcomes: tuple[StepOutcome, ...]
    stopped_reason: str = ""


def _overall_status(outcomes: Sequence[StepOutcome]) -> PlanStepStatus:
    if not outcomes:
        return PlanStepStatus.DENIED
    if all(o.status in _STEP_OK for o in outcomes):
        return PlanStepStatus.VERIFIED
    if any(o.status in _STEP_OK for o in outcomes):
        return PlanStepStatus.PARTIAL
    return outcomes[0].status


class FocusTimer:
    """Process-local monotonic focus timer (zero background services or persistence)."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        on_finish: Callable[[str], None] | None = None,
    ) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._label: str = ""
        self._end_mono: float | None = None
        self._on_finish = on_finish
        self._alarm: threading.Timer | None = None

    def start(
        self, minutes: int = 0, label: str = "Focus session", *, seconds: int = 0
    ) -> tuple[bool, str]:
        total = minutes * 60 + seconds
        if total < 1 or total > 180 * 60:
            return False, "Timer duration must be between 1 second and 180 minutes."
        with self._lock:
            if self._end_mono is not None and self._clock() < self._end_mono:
                rem = int(self._end_mono - self._clock())
                return False, f"A focus timer is already running ({rem}s remaining). Cancel first."
            self._label = label
            self._end_mono = self._clock() + total
            if self._on_finish is not None:
                self._alarm = threading.Timer(float(total), self._announce, (self._end_mono,))
                self._alarm.daemon = True
                self._alarm.start()
        length = f"{total // 60}-minute" if total % 60 == 0 else f"{total}-second"
        return True, f"Started {length} in-process timer ('{label}')."

    def _announce(self, end_mono: float) -> None:
        with self._lock:
            if self._end_mono != end_mono:
                return  # Cancelled or replaced.
            self._end_mono = None
            label = self._label
        if self._on_finish is not None:
            self._on_finish(f"Focus timer '{label}' has finished.")

    def status_text(self) -> str:
        with self._lock:
            if self._end_mono is None:
                return "No focus timer is running."
            rem = self._end_mono - self._clock()
            if rem <= 0:
                lbl = self._label
                self._end_mono = None
                return f"Focus timer '{lbl}' has finished."
            mins, secs = divmod(int(rem), 60)
            return f"Timer '{self._label}': {mins}m {secs:02d}s remaining."

    def cancel(self) -> str:
        with self._lock:
            if self._end_mono is None:
                return "No focus timer is running."
            self._end_mono = None
            if self._alarm is not None:
                self._alarm.cancel()
                self._alarm = None
            lbl = self._label
            self._label = ""
        return f"Cancelled focus timer '{lbl}'."


class MultiStepRunner:
    """Executes one immutable plan step-by-step under a single lock.

    Halts downstream steps immediately on any non-success, cancellation, expiry,
    or changed session generation. Never silently retries uncertain mutations.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._exec_lock = threading.Lock()
        self._active_plan: ExecutionPlan | None = None
        self._cancelled = False
        self._generation = 0
        self._outcomes: list[StepOutcome] = []
        self._last_activity = 0.0

    @property
    def active_plan(self) -> ExecutionPlan | None:
        return self._active_plan

    def set_pending(self, plan: ExecutionPlan) -> None:
        self._active_plan = plan
        self._cancelled = False
        self._outcomes = []
        self._last_activity = self._clock()

    # --- Incremental execution (one typed `/confirm <id>` per step between REPL inputs) ---

    def current_step(self) -> PlanStep | None:
        """Return the next unfinished step, or None. An idle plan expires on its own."""
        plan = self._active_plan
        if plan is None:
            return None
        if self._clock() - self._last_activity > PLAN_IDLE_TIMEOUT_S:
            self.cancel()
            return None
        idx = len(self._outcomes)
        return plan.steps[idx] if idx < len(plan.steps) else None

    def record_step(self, status: PlanStepStatus, message: str) -> PlanRunSummary | None:
        """Record the current step. Returns the final summary once the plan has ended."""
        plan = self._active_plan
        step = self.current_step()
        if plan is None or step is None:
            return None
        self._last_activity = self._clock()
        self._outcomes.append(StepOutcome(step.step_id, step.action, status, message))
        reason = ""
        if status not in _STEP_OK:
            reason = f"Step {step.step_id} ended with {status.value}: {message}"
            for rest in plan.steps[len(self._outcomes):]:
                self._outcomes.append(
                    StepOutcome(rest.step_id, rest.action, PlanStepStatus.BLOCKED,
                                f"Not started: step {step.step_id} did not succeed.")
                )
        elif len(self._outcomes) < len(plan.steps):
            return None
        summary = PlanRunSummary(
            plan.plan_id, _overall_status(self._outcomes), tuple(self._outcomes), reason
        )
        self._active_plan = None
        self._outcomes = []
        return summary

    def cancel(self) -> str:
        self._cancelled = True
        self._generation += 1
        pid = self._active_plan.plan_id if self._active_plan else None
        self._active_plan = None
        self._outcomes = []
        if pid is None:
            return "No active plan to cancel."
        return f"Cancelled plan P{pid}; remaining steps invalidated."

    def status_text(self) -> str:
        step = self.current_step()
        if self._active_plan is None or step is None:
            return "No pending multi-step plan."
        lines = [self._active_plan.format_preview()]
        lines.extend(f"  Done: step {o.step_id} {o.status.value}" for o in self._outcomes)
        lines.append(f"Next: step {step.step_id}. /plan run continues; /cancel drops the plan.")
        return "\n".join(lines)

    def execute_plan(
        self,
        plan: ExecutionPlan,
        executor_fn: Callable[[PlanStep], tuple[PlanStepStatus, str]],
        *,
        approve_step_fn: Callable[[PlanStep], bool],
        expected_hash: str | None = None,
    ) -> PlanRunSummary:
        if not self._exec_lock.acquire(blocking=False):
            return PlanRunSummary(
                plan.plan_id, PlanStepStatus.DENIED, (),
                "Another plan is already executing.",
            )
        try:
            if plan.is_denied:
                return PlanRunSummary(plan.plan_id, PlanStepStatus.DENIED, (), plan.denied_reason)
            if expected_hash is not None and expected_hash != plan.content_hash:
                return PlanRunSummary(
                    plan.plan_id, PlanStepStatus.EXPIRED, (),
                    "Plan definition changed after preview; re-preview required.",
                )
            if self._clock() > plan.expires_at_mono:
                return PlanRunSummary(plan.plan_id, PlanStepStatus.EXPIRED, (), "Plan expired.")

            outcomes: list[StepOutcome] = []
            stopped_reason = ""
            start_gen = self._generation
            self._cancelled = False

            for step in plan.steps:
                if self._cancelled or self._generation != start_gen:
                    stopped_reason = "Cancelled by operator."
                    outcomes.append(
                        StepOutcome(step.step_id, step.action, PlanStepStatus.CANCELLED,
                                    stopped_reason)
                    )
                    continue
                if stopped_reason:
                    outcomes.append(
                        StepOutcome(step.step_id, step.action, PlanStepStatus.BLOCKED,
                                    f"Blocked: {stopped_reason}")
                    )
                    continue
                if self._clock() > plan.expires_at_mono:
                    stopped_reason = "Plan expired before step execution."
                    outcomes.append(
                        StepOutcome(step.step_id, step.action, PlanStepStatus.EXPIRED,
                                    stopped_reason)
                    )
                    continue
                if step.requires_confirmation and not approve_step_fn(step):
                    stopped_reason = f"Step {step.step_id} was not confirmed."
                    outcomes.append(
                        StepOutcome(step.step_id, step.action, PlanStepStatus.SKIPPED,
                                    stopped_reason)
                    )
                    continue

                status, msg = executor_fn(step)
                outcomes.append(StepOutcome(step.step_id, step.action, status, msg))
                if status not in {PlanStepStatus.VERIFIED, PlanStepStatus.ALREADY_SATISFIED}:
                    stopped_reason = f"Step {step.step_id} ended with {status.value}: {msg}"

            overall = _overall_status(outcomes)
            return PlanRunSummary(plan.plan_id, overall, tuple(outcomes), stopped_reason)
        finally:
            self._active_plan = None
            self._exec_lock.release()
