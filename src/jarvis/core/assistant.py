"""Main JARVIS assistant orchestrator uniting routing, security, memory, and local AI."""

from __future__ import annotations

import threading
from collections.abc import Callable

from jarvis.ai.base import AIProvider
from jarvis.ai.ollama_client import OllamaClient
from jarvis.ai.prompts import DEFAULT_SYSTEM_PROMPT, build_chat_messages
from jarvis.commands.router import CommandRouter
from jarvis.commands.validator import CommandValidator
from jarvis.core.config import JarvisConfig
from jarvis.core.exceptions import (
    ConcurrencyLimitError,
    InsufficientMemoryError,
    OllamaCancelledError,
    OllamaError,
    OllamaModelNotFoundError,
    OllamaTimeoutError,
    OllamaUnavailableError,
)
from jarvis.core.logging_config import get_logger
from jarvis.core.types import AssistantReply, ChatMessage, CommandIntent
from jarvis.diagnostics.resources import InferenceGuard, get_memory_snapshot
from jarvis.security.policy import SecurityPolicy

logger = get_logger("core.assistant")


class JarvisAssistant:
    """Coordinates deterministic command simulation, security policy, and local AI chat."""

    def __init__(
        self,
        config: JarvisConfig,
        *,
        ai_provider: AIProvider | None = None,
        policy: SecurityPolicy | None = None,
        router: CommandRouter | None = None,
        validator: CommandValidator | None = None,
        inference_guard: InferenceGuard | None = None,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    ) -> None:
        self.config = config
        self.policy = policy or SecurityPolicy(config.automation)
        self.router = router or CommandRouter(self.policy)
        self.validator = validator or CommandValidator(self.policy)
        self.ai = ai_provider if ai_provider is not None else OllamaClient(config.ollama)
        self.guard = inference_guard or InferenceGuard(config.performance)
        self.system_prompt = system_prompt
        self._history: list[ChatMessage] = []
        self._cancel_event = threading.Event()

    @property
    def history(self) -> tuple[ChatMessage, ...]:
        """Read-only snapshot of bounded in-memory conversation history."""
        return tuple(self._history)

    def reset_conversation(self) -> None:
        """Clear all temporary in-memory conversation turns."""
        self._history.clear()
        logger.info("In-memory conversation history reset.")

    def cancel_active(self) -> None:
        """Request immediate cancellation of any active streaming AI generation."""
        self._cancel_event.set()
        self.ai.cancel_generation()

    def _append_history(self, user_text: str, assistant_text: str) -> None:
        limit = self.config.performance.max_history_messages
        if limit <= 0:
            self._history.clear()
            return
        self._history.append(ChatMessage(role="user", content=user_text))
        self._history.append(ChatMessage(role="assistant", content=assistant_text))
        if len(self._history) > limit:
            self._history = self._history[-limit:]

    def _loaded_model_state(self) -> tuple[bool, bool]:
        """Return (model_loaded, context_compatible). Uncertain state is treated as cold."""
        try:
            running = self.ai.list_running_models()
            target = self.config.ollama.model.lower()
            match = next((r for r in running if r.name.lower() == target), None)
            if match is None:
                return False, False
            # If Ollama reports context_length, verify compatibility so we don't misclassify
            # a context-mismatch reload as a warm request.
            if match.context_length is None:
                return True, True
            return True, match.context_length == self.config.ollama.context_length
        except OllamaError:
            return False, False

    def _is_model_loaded_safe(self) -> bool:
        loaded, _ = self._loaded_model_state()
        return loaded

    def status_summary(self) -> str:
        """Return a concise live summary of local AI availability and RAM."""
        snapshot = get_memory_snapshot(self.config.performance)
        lines: list[str] = []
        try:
            if self.ai.is_available():
                exists = self.ai.model_exists(self.config.ollama.model)
                if exists:
                    loaded = self._is_model_loaded_safe()
                    state = "loaded" if loaded else "installed (not loaded)"
                    lines.append(f"Local model '{self.config.ollama.model}' is {state}.")
                else:
                    lines.append(
                        f"Ollama is online, but model '{self.config.ollama.model}' "
                        "is not installed."
                    )
            else:
                lines.append("Ollama server is currently offline.")
        except OllamaError:
            lines.append("Ollama server is currently offline.")

        if snapshot.total_bytes > 0:
            lines.append(
                f"Available RAM: {snapshot.available_gib:.2f} GiB / "
                f"{snapshot.total_gib:.2f} GiB ({snapshot.status.value})"
            )
        else:
            lines.append("Available RAM: unavailable (psutil missing)")

        lines.append("Automation: Simulation only (real desktop control disabled).")
        return "\n".join(lines)

    def handle_input(
        self,
        text: str,
        *,
        on_token: Callable[[str], None] | None = None,
        allow_ai: bool = True,
    ) -> AssistantReply:
        """Route user input deterministically first; call local AI only for questions."""
        decision = self.router.route(text)
        decision_dict = decision.to_dict()

        if decision.intent == CommandIntent.STOP:
            self.cancel_active()
            self.policy.trigger_emergency_stop()
            return AssistantReply(
                text=decision.message or "Stopped.",
                source=decision.source.value,
                mode="control",
                decision=decision_dict,
            )

        if decision.intent == CommandIntent.CANCEL:
            self.cancel_active()
            return AssistantReply(
                text=decision.message or "Cancelled.",
                source=decision.source.value,
                mode="control",
                decision=decision_dict,
            )

        if decision.intent == CommandIntent.SYSTEM_STATUS:
            return AssistantReply(
                text=self.status_summary(),
                source=decision.source.value,
                mode="control",
                decision=decision_dict,
            )

        if decision.intent == CommandIntent.HELP:
            return AssistantReply(
                text="Type /help to view available commands.",
                source=decision.source.value,
                mode="control",
                decision=decision_dict,
            )

        if decision.intent != CommandIntent.QUESTION:
            # Re-verify through policy (defense in depth — execution_allowed is always False).
            self.policy.evaluate(decision.intent, target=decision.target)
            return AssistantReply(
                text=decision.message,
                source=decision.source.value,
                mode=decision.mode,
                execution_allowed=False,
                decision=decision_dict,
            )

        if not allow_ai:
            return AssistantReply(
                text="AI inference is disabled for this call (simulation-only mode).",
                source="policy",
                mode="simulation",
                decision=decision_dict,
            )

        return self._ask_ai(text.strip(), on_token=on_token, decision_dict=decision_dict)

    def _ask_ai(
        self,
        question: str,
        *,
        on_token: Callable[[str], None] | None,
        decision_dict: dict[str, object],
    ) -> AssistantReply:
        if self.config.logging.log_conversation_content:
            logger.debug("Sending prompt (%d chars) to local AI.", len(question))
        else:
            logger.info("Sending question to local model '%s'.", self.config.ollama.model)

        try:
            if not self.ai.is_available():
                return AssistantReply(
                    text=(
                        "Local Ollama server is not reachable. Start it locally and try again. "
                        "Simulated commands and /doctor still work offline."
                    ),
                    source="ai_model",
                    mode="error",
                    decision=decision_dict,
                    error="ollama_unavailable",
                )
            if not self.ai.model_exists(self.config.ollama.model):
                return AssistantReply(
                    text=(
                        f"Model '{self.config.ollama.model}' is not installed locally. "
                        "JARVIS will never download models automatically."
                    ),
                    source="ai_model",
                    mode="error",
                    decision=decision_dict,
                    error="model_not_found",
                )
        except OllamaError as exc:
            return AssistantReply(
                text=f"Unable to reach local AI runtime: {exc}",
                source="ai_model",
                mode="error",
                decision=decision_dict,
                error="ollama_error",
            )

        already_loaded, context_compatible = self._loaded_model_state()
        warning_msg: str | None = None
        try:
            warning_msg = self.guard.acquire(
                model_already_loaded=already_loaded,
                context_compatible=context_compatible,
            )
        except (InsufficientMemoryError, ConcurrencyLimitError) as exc:
            # Log at INFO so stderr console handler doesn't duplicate the reply printed by CLI.
            logger.info("Blocked local AI call: %s", exc)
            return AssistantReply(
                text=str(exc),
                source="policy",
                mode="error",
                decision=decision_dict,
                error="resource_guard",
            )

        if warning_msg:
            logger.info(warning_msg)

        self._cancel_event.clear()
        messages = build_chat_messages(
            question,
            self._history,
            system_prompt=self.system_prompt,
            max_history_messages=self.config.performance.max_history_messages,
        )

        try:
            if self.config.ollama.stream:
                response = self.ai.stream_chat(
                    messages,
                    on_token=on_token,
                    cancel_event=self._cancel_event,
                )
            else:
                response = self.ai.chat(messages)
                if on_token is not None and response.content:
                    on_token(response.content)

            answer = response.content.strip()
            self._append_history(question, answer)
            return AssistantReply(
                text=answer,
                source="ai_model",
                mode="chat",
                decision=decision_dict,
                timing=response.timing,
                first_token_s=response.first_token_s,
                wall_time_s=response.wall_time_s,
            )
        except OllamaCancelledError:
            return AssistantReply(
                text="Generation cancelled.",
                source="ai_model",
                mode="cancelled",
                decision=decision_dict,
                error="cancelled",
            )
        except OllamaTimeoutError as exc:
            logger.warning("Ollama timeout: %s", exc)
            return AssistantReply(
                text=f"Local AI request timed out: {exc}",
                source="ai_model",
                mode="error",
                decision=decision_dict,
                error="timeout",
            )
        except OllamaModelNotFoundError as exc:
            return AssistantReply(
                text=str(exc),
                source="ai_model",
                mode="error",
                decision=decision_dict,
                error="model_not_found",
            )
        except OllamaUnavailableError as exc:
            return AssistantReply(
                text=f"Lost connection to local Ollama server: {exc}",
                source="ai_model",
                mode="error",
                decision=decision_dict,
                error="ollama_unavailable",
            )
        except OllamaError as exc:
            logger.warning("Ollama error: %s", exc)
            return AssistantReply(
                text=f"Local AI error: {exc}",
                source="ai_model",
                mode="error",
                decision=decision_dict,
                error="ollama_error",
            )
        finally:
            self.guard.release()
