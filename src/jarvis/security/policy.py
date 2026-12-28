"""Centralized fail-closed security policy for Phase 1.

Desktop execution is ALWAYS disabled in Phase 1 regardless of model output.
"""

from __future__ import annotations

from jarvis.core.config import AutomationConfig
from jarvis.core.types import CommandIntent, RiskCategory
from jarvis.security.permissions import PermissionDecision, PermissionRule

# Explicit allowlist of canonical application names -> display names.
ALLOWED_APPLICATIONS: dict[str, str] = {
    "notepad": "Notepad",
    "calculator": "Calculator",
    "chrome": "Google Chrome",
    "edge": "Microsoft Edge",
    "spotify": "Spotify",
}

# Mapping of common user phrases / aliases to canonical allowlist keys.
APPLICATION_ALIASES: dict[str, str] = {
    "notepad": "notepad",
    "note pad": "notepad",
    "calculator": "calculator",
    "calc": "calculator",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "edge",
    "microsoft edge": "edge",
    "spotify": "spotify",
}

DEFAULT_PERMISSION_RULES: dict[CommandIntent, PermissionRule] = {
    CommandIntent.HELP: PermissionRule(
        intent=CommandIntent.HELP,
        risk=RiskCategory.READ_ONLY,
        requires_confirmation=False,
        simulation_supported=True,
        description="Display available commands and usage help.",
    ),
    CommandIntent.SYSTEM_STATUS: PermissionRule(
        intent=CommandIntent.SYSTEM_STATUS,
        risk=RiskCategory.READ_ONLY,
        requires_confirmation=False,
        simulation_supported=True,
        description="Inspect local system resources and Ollama status.",
    ),
    CommandIntent.UTILITY: PermissionRule(
        intent=CommandIntent.UTILITY,
        risk=RiskCategory.READ_ONLY,
        requires_confirmation=False,
        simulation_supported=True,
        description="Safe local arithmetic, unit conversion, clock, date, and RAM queries.",
    ),
    CommandIntent.STOP: PermissionRule(
        intent=CommandIntent.STOP,
        risk=RiskCategory.READ_ONLY,
        requires_confirmation=False,
        simulation_supported=True,
        description="Cancel any active operation.",
    ),
    CommandIntent.CANCEL: PermissionRule(
        intent=CommandIntent.CANCEL,
        risk=RiskCategory.READ_ONLY,
        requires_confirmation=False,
        simulation_supported=True,
        description="Cancel the current operation.",
    ),
    CommandIntent.OPEN_APPLICATION: PermissionRule(
        intent=CommandIntent.OPEN_APPLICATION,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=False,
        simulation_supported=True,
        description="Open an allowlisted desktop application (simulation only in Phase 1).",
    ),
    CommandIntent.FOCUS_APPLICATION: PermissionRule(
        intent=CommandIntent.FOCUS_APPLICATION,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=False,
        simulation_supported=True,
        description="Bring an allowlisted application to focus (simulation only in Phase 1).",
    ),
    CommandIntent.NEXT_TAB: PermissionRule(
        intent=CommandIntent.NEXT_TAB,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=False,
        simulation_supported=True,
        description="Switch to the next browser tab (simulation only in Phase 1).",
    ),
    CommandIntent.PREVIOUS_TAB: PermissionRule(
        intent=CommandIntent.PREVIOUS_TAB,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=False,
        simulation_supported=True,
        description="Switch to the previous browser tab (simulation only in Phase 1).",
    ),
    CommandIntent.PREVIOUS_APPLICATION: PermissionRule(
        intent=CommandIntent.PREVIOUS_APPLICATION,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=False,
        simulation_supported=True,
        description="Switch to the previous application (simulation default; /confirm in Phase 5).",
    ),
    CommandIntent.MINIMIZE_WINDOW: PermissionRule(
        intent=CommandIntent.MINIMIZE_WINDOW,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=True,
        simulation_supported=True,
        description="Minimize an approved target window.",
    ),
    CommandIntent.MAXIMIZE_WINDOW: PermissionRule(
        intent=CommandIntent.MAXIMIZE_WINDOW,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=True,
        simulation_supported=True,
        description="Maximize an approved target window.",
    ),
    CommandIntent.RESTORE_WINDOW: PermissionRule(
        intent=CommandIntent.RESTORE_WINDOW,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=True,
        simulation_supported=True,
        description="Restore an approved target window.",
    ),
    CommandIntent.SHOW_DESKTOP: PermissionRule(
        intent=CommandIntent.SHOW_DESKTOP,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=True,
        simulation_supported=True,
        description="Show desktop (simulation-only unless one-way state is verifiable).",
    ),
    CommandIntent.SELECT_TAB: PermissionRule(
        intent=CommandIntent.SELECT_TAB,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=True,
        simulation_supported=True,
        description="Select a numbered tab in the pinned browser.",
    ),
    CommandIntent.NEW_TAB: PermissionRule(
        intent=CommandIntent.NEW_TAB,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=True,
        simulation_supported=True,
        description="Open one blank tab in the pinned browser.",
    ),
    CommandIntent.REOPEN_CLOSED_TAB: PermissionRule(
        intent=CommandIntent.REOPEN_CLOSED_TAB,
        risk=RiskCategory.SENSITIVE,
        requires_confirmation=True,
        simulation_supported=True,
        description="Reopen last closed tab (gated; simulation-only by default).",
    ),
    CommandIntent.VOLUME_UP: PermissionRule(
        intent=CommandIntent.VOLUME_UP,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=True,
        simulation_supported=True,
        description="Raise default Windows playback volume by bounded step.",
    ),
    CommandIntent.VOLUME_DOWN: PermissionRule(
        intent=CommandIntent.VOLUME_DOWN,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=True,
        simulation_supported=True,
        description="Lower default Windows playback volume by bounded step.",
    ),
    CommandIntent.MUTE_SYSTEM: PermissionRule(
        intent=CommandIntent.MUTE_SYSTEM,
        risk=RiskCategory.LOW_RISK_NAVIGATION,
        requires_confirmation=True,
        simulation_supported=True,
        description="Mute default Windows playback endpoint.",
    ),
    CommandIntent.UNMUTE_SYSTEM: PermissionRule(
        intent=CommandIntent.UNMUTE_SYSTEM,
        risk=RiskCategory.SENSITIVE,
        requires_confirmation=True,
        simulation_supported=True,
        description="Unmute default Windows playback endpoint (requires confirmation).",
    ),
    CommandIntent.BATTERY_STATUS: PermissionRule(
        intent=CommandIntent.BATTERY_STATUS,
        risk=RiskCategory.READ_ONLY,
        requires_confirmation=False,
        simulation_supported=True,
        description="Read local battery percentage and charging state.",
    ),
    CommandIntent.QUESTION: PermissionRule(
        intent=CommandIntent.QUESTION,
        risk=RiskCategory.READ_ONLY,
        requires_confirmation=False,
        simulation_supported=False,
        description="General knowledge or informational question.",
    ),
    CommandIntent.CLARIFICATION: PermissionRule(
        intent=CommandIntent.CLARIFICATION,
        risk=RiskCategory.READ_ONLY,
        requires_confirmation=False,
        simulation_supported=False,
        description="Request clarification for ambiguous input.",
    ),
    CommandIntent.REFUSED: PermissionRule(
        intent=CommandIntent.REFUSED,
        risk=RiskCategory.DESTRUCTIVE,
        requires_confirmation=True,
        simulation_supported=False,
        description="Unsafe, sensitive, or prohibited request.",
    ),
    CommandIntent.UNKNOWN: PermissionRule(
        intent=CommandIntent.UNKNOWN,
        risk=RiskCategory.DESTRUCTIVE,
        requires_confirmation=True,
        simulation_supported=False,
        description="Unrecognized intent (fail closed).",
    ),
}


class SecurityPolicy:
    """Evaluates proposed commands against Phase 1 safety guarantees."""

    def __init__(self, automation_config: AutomationConfig | None = None) -> None:
        self.automation_config = automation_config or AutomationConfig()
        self.allowed_applications = dict(ALLOWED_APPLICATIONS)
        self.rules = dict(DEFAULT_PERMISSION_RULES)
        self._emergency_stopped = False

    @property
    def is_emergency_stopped(self) -> bool:
        return self._emergency_stopped

    def trigger_emergency_stop(self) -> None:
        self._emergency_stopped = True

    def reset_emergency_stop(self) -> None:
        self._emergency_stopped = False

    def is_allowed_application(self, target: str | None) -> bool:
        if not target or not isinstance(target, str):
            return False
        return target.strip().lower() in self.allowed_applications

    def display_name_for(self, target: str | None) -> str:
        if not target:
            return "unknown application"
        return self.allowed_applications.get(target.strip().lower(), target.strip())

    def evaluate(
        self,
        intent: CommandIntent,
        *,
        target: str | None = None,
        claimed_approval: bool = False,
    ) -> PermissionDecision:
        """Fail-closed evaluation. Model-supplied `claimed_approval` is ALWAYS ignored."""
        _ = claimed_approval  # Explicitly never trust self-granted approval flags.

        if self._emergency_stopped and intent not in {
            CommandIntent.HELP,
            CommandIntent.SYSTEM_STATUS,
            CommandIntent.STOP,
            CommandIntent.CANCEL,
        }:
            return PermissionDecision(
                allowed_to_simulate=False,
                execution_allowed=False,
                requires_confirmation=True,
                risk=RiskCategory.DESTRUCTIVE,
                reason="Emergency stop is active.",
            )

        rule = self.rules.get(intent)
        if rule is None:
            return PermissionDecision(
                allowed_to_simulate=False,
                execution_allowed=False,
                requires_confirmation=True,
                risk=RiskCategory.DESTRUCTIVE,
                reason=f"Unknown intent '{intent}' rejected by fail-closed policy.",
            )

        if intent in {CommandIntent.OPEN_APPLICATION, CommandIntent.FOCUS_APPLICATION}:
            if not self.is_allowed_application(target):
                return PermissionDecision(
                    allowed_to_simulate=False,
                    execution_allowed=False,
                    requires_confirmation=True,
                    risk=RiskCategory.SENSITIVE,
                    reason=f"Application target {target!r} is not on the approved allowlist.",
                )

        if rule.risk in {RiskCategory.SENSITIVE, RiskCategory.DESTRUCTIVE}:
            return PermissionDecision(
                allowed_to_simulate=False,
                execution_allowed=False,
                requires_confirmation=True,
                risk=rule.risk,
                reason="Sensitive or destructive actions are blocked in Phase 1.",
            )

        # Phase 1 hard invariant: real desktop execution is never permitted.
        return PermissionDecision(
            allowed_to_simulate=rule.simulation_supported,
            execution_allowed=False,
            requires_confirmation=rule.requires_confirmation,
            risk=rule.risk,
            reason="Simulation only — real desktop execution is disabled in Phase 1.",
        )
