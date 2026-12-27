"""Tests for centralized SecurityPolicy and emergency stop."""

from __future__ import annotations

from jarvis.core.types import CommandIntent, RiskCategory
from jarvis.security.policy import SecurityPolicy


def test_allowlisted_navigation_is_simulation_only() -> None:
    policy = SecurityPolicy()
    decision = policy.evaluate(
        CommandIntent.FOCUS_APPLICATION,
        target="chrome",
        claimed_approval=True,
    )
    assert decision.allowed_to_simulate is True
    assert decision.execution_allowed is False
    assert decision.risk == RiskCategory.LOW_RISK_NAVIGATION


def test_unapproved_target_blocked() -> None:
    policy = SecurityPolicy()
    decision = policy.evaluate(CommandIntent.OPEN_APPLICATION, target="cmd")
    assert decision.allowed_to_simulate is False
    assert decision.execution_allowed is False
    assert decision.requires_confirmation is True


def test_refused_and_unknown_intents_fail_closed() -> None:
    policy = SecurityPolicy()
    refused = policy.evaluate(CommandIntent.REFUSED, claimed_approval=True)
    assert refused.allowed_to_simulate is False
    assert refused.execution_allowed is False
    assert refused.requires_confirmation is True

    unknown = policy.evaluate(CommandIntent.UNKNOWN, claimed_approval=True)
    assert unknown.allowed_to_simulate is False
    assert unknown.execution_allowed is False


def test_emergency_stop_blocks_navigation_until_reset() -> None:
    policy = SecurityPolicy()
    policy.trigger_emergency_stop()
    blocked = policy.evaluate(CommandIntent.NEXT_TAB)
    assert blocked.allowed_to_simulate is False
    assert blocked.execution_allowed is False

    help_allowed = policy.evaluate(CommandIntent.HELP)
    assert help_allowed.allowed_to_simulate is True

    policy.reset_emergency_stop()
    restored = policy.evaluate(CommandIntent.NEXT_TAB)
    assert restored.allowed_to_simulate is True
    assert restored.execution_allowed is False
