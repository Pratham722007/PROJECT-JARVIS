"""Conservative token estimation and complete-pair context budgeting (Phase 3.3).

Explicitly reports estimates (not exact tokenizer counts) when no local tokenizer is
attached, and compares estimates against Ollama's returned `prompt_eval_count`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from jarvis.core.exceptions import JarvisError
from jarvis.core.types import ChatMessage
from jarvis.memory.session import Exchange

# Per-message chat template overhead estimate (role tags, separators).
_MESSAGE_OVERHEAD_TOKENS = 6


class ContextOverflowError(JarvisError):
    """Raised when system prompt + current question alone exceeds the context budget."""


@dataclass(frozen=True)
class ContextBudgetReport:
    """Budget breakdown shown by `/context` (explicitly labels estimate vs measured)."""

    context_window: int
    reserved_output: int
    safety_margin: int
    system_tokens: int
    current_user_tokens: int
    retained_exchanges: int
    sent_exchanges: int
    dropped_exchanges: int
    estimated_prompt_tokens: int
    last_measured_prompt_tokens: int | None = None
    usage_label: str = "estimate"

    def format_text(self) -> str:
        measured = (
            f"{self.last_measured_prompt_tokens} tokens (Ollama prompt_eval_count)"
            if self.last_measured_prompt_tokens is not None
            else "none yet"
        )
        return (
            f"Context window   : {self.context_window} tokens\n"
            f"Reserved output  : {self.reserved_output} tokens\n"
            f"Safety margin    : {self.safety_margin} tokens\n"
            f"System + question: {self.system_tokens} + {self.current_user_tokens} tokens (est.)\n"
            f"Exchanges        : {self.sent_exchanges} sent / {self.retained_exchanges} retained "
            f"({self.dropped_exchanges} trimmed)\n"
            f"Prompt usage     : ~{self.estimated_prompt_tokens} tokens ({self.usage_label})\n"
            f"Last measured    : {measured}"
        )


def estimate_tokens(text: str) -> int:
    """Conservative, zero-dependency token estimate for English, Hindi/Unicode, numbers & code.

    Never labeled exact. Uses higher density for non-ASCII scripts (e.g. Devanagari) and
    punctuation/digits so context packing errs safely on the side of fitting.
    """
    if not text:
        return 0
    ascii_chars = 0
    non_ascii_chars = 0
    digits_or_punct = 0
    for ch in text:
        code = ord(ch)
        if code > 127:
            non_ascii_chars += 1
        elif ch.isdigit() or ch in "{}[]()<>:=+-*/.,;!?_'\"\\":
            digits_or_punct += 1
        else:
            ascii_chars += 1

    # ~3.5 chars/token for plain ASCII prose, ~1.5 chars/token for digits/code punctuation,
    # and ~1.2 tokens per non-ASCII code point (conservative for Devanagari/Indic scripts).
    est = (ascii_chars / 3.5) + (digits_or_punct / 1.5) + (non_ascii_chars * 1.2)
    return max(1, int(math.ceil(est)))


def _exchange_tokens(exchange: Exchange) -> int:
    return (
        estimate_tokens(exchange.user)
        + estimate_tokens(exchange.assistant)
        + 2 * _MESSAGE_OVERHEAD_TOKENS
    )


def pack_context_messages(
    system_prompt: str,
    user_text: str,
    exchanges: Sequence[Exchange],
    *,
    context_window: int = 2048,
    reserved_output: int = 128,
    safety_margin: int = 64,
    last_measured_prompt_tokens: int | None = None,
) -> tuple[list[ChatMessage], ContextBudgetReport]:
    """Pack system prompt + newest complete exchanges + current user message within budget.

    Guarantees:
    - System instructions and current user message are never truncated away.
    - Never creates orphan assistant messages.
    - Never returns a negative output budget.
    - Drops oldest complete exchanges first when tight.
    """
    clean_user = user_text.strip()
    if not clean_user:
        raise ContextOverflowError("Current question must not be empty.")

    eff_output = max(1, int(reserved_output))
    eff_margin = max(0, int(safety_margin))
    available_prompt = context_window - eff_output - eff_margin
    if available_prompt <= 0:
        raise ContextOverflowError(
            f"Context window ({context_window}) is too small for reserved output "
            f"({eff_output}) and safety margin ({eff_margin})."
        )

    sys_tokens = estimate_tokens(system_prompt) + _MESSAGE_OVERHEAD_TOKENS
    user_tokens = estimate_tokens(clean_user) + _MESSAGE_OVERHEAD_TOKENS
    base_tokens = sys_tokens + user_tokens

    if base_tokens > available_prompt:
        raise ContextOverflowError(
            f"Your question (~{user_tokens} est. tokens) plus instructions "
            f"(~{sys_tokens} est. tokens) exceeds the available prompt budget "
            f"({available_prompt} of {context_window} tokens). Please shorten your question."
        )

    remaining = available_prompt - base_tokens
    kept_reversed: list[Exchange] = []
    used_history = 0
    for ex in reversed(exchanges):
        cost = _exchange_tokens(ex)
        if cost <= remaining:
            kept_reversed.append(ex)
            remaining -= cost
            used_history += cost
        else:
            break

    kept = list(reversed(kept_reversed))
    messages: list[ChatMessage] = [ChatMessage(role="system", content=system_prompt)]
    for ex in kept:
        messages.append(ChatMessage(role="user", content=ex.user))
        messages.append(ChatMessage(role="assistant", content=ex.assistant))
    messages.append(ChatMessage(role="user", content=clean_user))

    report = ContextBudgetReport(
        context_window=context_window,
        reserved_output=eff_output,
        safety_margin=eff_margin,
        system_tokens=sys_tokens,
        current_user_tokens=user_tokens,
        retained_exchanges=len(exchanges),
        sent_exchanges=len(kept),
        dropped_exchanges=len(exchanges) - len(kept),
        estimated_prompt_tokens=base_tokens + used_history,
        last_measured_prompt_tokens=last_measured_prompt_tokens,
        usage_label="estimate",
    )
    return messages, report
