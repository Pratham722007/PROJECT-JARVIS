"""Phase 5 controlled, supervised Windows desktop automation (always starts disarmed).

No live desktop actions execute on import, startup, diagnostics, or default tests.
"""

from jarvis.automation.controller import AutomationController
from jarvis.automation.results import ActionPlan, ActionStatus, ExecutionResult

__all__ = ["ActionPlan", "ActionStatus", "AutomationController", "ExecutionResult"]
