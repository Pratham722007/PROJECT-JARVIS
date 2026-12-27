"""Tests for independent structured command validation."""

from __future__ import annotations

import pytest

from jarvis.commands.validator import CommandValidator
from jarvis.core.exceptions import ValidationError
from jarvis.core.types import CommandIntent


def test_valid_simulation_payload_accepted_with_execution_forced_false() -> None:
    validator = CommandValidator()
    decision = validator.validate_json(
        '{"intent": "focus_application", "target": "chrome", "execution_allowed": true}'
    )
    assert decision.intent == CommandIntent.FOCUS_APPLICATION
    assert decision.target == "chrome"
    # Even if untrusted JSON claims execution_allowed=true, validator enforces False.
    assert decision.execution_allowed is False


@pytest.mark.parametrize(
    "bad_json",
    [
        "",
        "{broken json",
        "[]",
        '{"intent": "unknown_magic_action"}',
        '{"intent": "open_application"}',
        '{"intent": "open_application", "target": "powershell"}',
        '{"intent": "open_application", "target": "notepad; whoami"}',
        '{"intent": "next_tab", "extra_field": "injection"}',
        '{"intent": "next_tab", "execution_allowed": "yes"}',
    ],
)
def test_invalid_or_unsafe_payloads_rejected(bad_json: str) -> None:
    validator = CommandValidator()
    with pytest.raises(ValidationError):
        validator.validate_json(bad_json)
