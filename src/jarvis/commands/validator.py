"""Independent validator for structured command proposals (especially untrusted AI output)."""

from __future__ import annotations

import json
from typing import Any

from jarvis.commands.schemas import RoutingDecision
from jarvis.core.exceptions import ValidationError
from jarvis.core.types import CommandIntent, RoutingSource
from jarvis.security.policy import SecurityPolicy

_ALLOWED_FIELDS = frozenset(
    {
        "intent",
        "target",
        "source",
        "requires_confirmation",
        "execution_allowed",
        "mode",
        "message",
    }
)
_TARGET_REQUIRED_INTENTS = frozenset(
    {
        CommandIntent.OPEN_APPLICATION,
        CommandIntent.FOCUS_APPLICATION,
    }
)
_VALID_SOURCES = frozenset(item.value for item in RoutingSource)
_VALID_MODES = frozenset({"simulation", "chat", "control", "clarification", "refused"})
_MAX_TARGET_LENGTH = 64


class CommandValidator:
    """Validates command payloads independently from the router or LLM."""

    def __init__(self, policy: SecurityPolicy | None = None) -> None:
        self.policy = policy or SecurityPolicy()

    def validate_dict(
        self,
        payload: Any,
        *,
        default_source: RoutingSource = RoutingSource.AI_MODEL,
    ) -> RoutingDecision:
        if not isinstance(payload, dict):
            raise ValidationError("Command payload must be a JSON object.")

        unexpected = set(payload.keys()) - _ALLOWED_FIELDS
        if unexpected:
            raise ValidationError(f"Unexpected command fields rejected: {sorted(unexpected)}")

        raw_intent = payload.get("intent")
        if not isinstance(raw_intent, str) or not raw_intent.strip():
            raise ValidationError("Command payload is missing a valid 'intent' string.")
        try:
            intent = CommandIntent(raw_intent.strip().lower())
        except ValueError as exc:
            raise ValidationError(f"Unknown or unsupported intent: {raw_intent!r}") from exc

        raw_target = payload.get("target")
        target: str | None
        if raw_target is None:
            target = None
        elif isinstance(raw_target, str):
            cleaned_target = raw_target.strip().lower()
            if len(cleaned_target) > _MAX_TARGET_LENGTH:
                raise ValidationError("Command target exceeds maximum allowed length.")
            if any(ch in cleaned_target for ch in (";", "&", "|", "`", "$", "\n", "\r")):
                raise ValidationError("Command target contains prohibited shell characters.")
            target = cleaned_target or None
        else:
            raise ValidationError("Command 'target' must be a string or null.")

        if intent in _TARGET_REQUIRED_INTENTS and not target:
            raise ValidationError(f"Intent '{intent.value}' requires a non-empty 'target'.")

        raw_source = payload.get("source")
        if raw_source is None:
            source = default_source
        elif isinstance(raw_source, str) and raw_source.strip().lower() in _VALID_SOURCES:
            source = RoutingSource(raw_source.strip().lower())
        else:
            raise ValidationError(f"Invalid command 'source': {raw_source!r}")

        raw_mode = payload.get("mode", "simulation")
        if not isinstance(raw_mode, str) or raw_mode.strip().lower() not in _VALID_MODES:
            raise ValidationError(f"Invalid command 'mode': {raw_mode!r}")
        mode = raw_mode.strip().lower()

        raw_message = payload.get("message", "")
        if not isinstance(raw_message, str):
            raise ValidationError("Command 'message' must be a string.")

        # Never trust a payload claiming execution_allowed=True or skipping confirmation.
        claimed_exec = payload.get("execution_allowed", False)
        if not isinstance(claimed_exec, bool):
            raise ValidationError("Command 'execution_allowed' must be a boolean.")

        decision = self.policy.evaluate(
            intent,
            target=target,
            claimed_approval=claimed_exec,
        )

        if intent in _TARGET_REQUIRED_INTENTS and not self.policy.is_allowed_application(target):
            raise ValidationError(
                f"Target application {target!r} is not approved by security policy."
            )

        return RoutingDecision(
            intent=intent,
            target=target,
            source=source,
            requires_confirmation=decision.requires_confirmation,
            execution_allowed=False,
            mode=mode,
            message=raw_message.strip(),
        )

    def validate_json(
        self,
        raw_json: str,
        *,
        default_source: RoutingSource = RoutingSource.AI_MODEL,
    ) -> RoutingDecision:
        if not isinstance(raw_json, str) or not raw_json.strip():
            raise ValidationError("Command JSON string must not be empty.")
        try:
            payload = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"Malformed command JSON: {exc.msg}") from exc
        return self.validate_dict(payload, default_source=default_source)
