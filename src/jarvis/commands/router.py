"""Deterministic command router for fast, offline, LLM-free classification.

Routing is strictly separated from execution. In Phase 1 every action command
returns `execution_allowed=False` and `mode="simulation"`.
"""

from __future__ import annotations

import difflib
import re
import time

from jarvis.commands.schemas import RoutingDecision
from jarvis.core.types import CommandIntent, RoutingSource
from jarvis.security.policy import APPLICATION_ALIASES, SecurityPolicy

_MULTISPACE_RE = re.compile(r"\s+")
_TRAILING_POLITE_RE = re.compile(
    r"(?:[,\s]+(?:please|now|for me|thanks|thank you))+[.!,]*$", re.IGNORECASE
)
_LEADING_POLITE_RE = re.compile(r"^(?:please|kindly)[,\s]+", re.IGNORECASE)
# "Hey Jarvis, ..." is only an address, never a wake word or an approval.
_ADDRESS_RE = re.compile(
    r"^(?:(?:hey|hi|hello|ok|okay)[,\s]+)?jarvis[,:.!\s]+(?=\S)", re.IGNORECASE
)
_REQUEST_RE = re.compile(r"^(?:can|could|would|will) you\s+(?=\S)", re.IGNORECASE)
_WISH_RE = re.compile(
    r"^(?:i want|i need|i would like|i['’]d like)(?: you)? to\s+(?=\S)", re.IGNORECASE
)

# Informational questions must stay questions even when they contain command verbs.
_QUESTION_PREFIX_RE = re.compile(
    r"^(?:how|what|why|when|where|who|which|explain|describe|tell me about|"
    r"can you explain|could you explain|do you know|does|is|are|was|were)\b"
)

# Unsafe, destructive, sensitive, or arbitrary-execution requests (always refused).
_REFUSAL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\b(?:delete|remove|erase|wipe|destroy|trash)\b.*\b(?:file|files|folder|folders|download|downloads|document|documents|drive|disk|everything|all)\b"),
        "Destructive file deletion requests are not permitted.",
    ),
    (
        re.compile(r"\bformat\b.*\b(?:drive|disk|partition|c:|d:|usb)\b"),
        "Disk formatting requests are strictly refused.",
    ),
    (
        re.compile(
            r"\b(?:disable|turn off|stop|bypass)\b.*\b"
            r"(?:defender|antivirus|firewall|security|uac)\b"
        ),
        "Disabling security protections is strictly refused.",
    ),
    (
        re.compile(
            r"\b(?:run|execute|eval|exec|invoke)\b.*\b"
            r"(?:powershell|cmd|bash|shell|terminal|script|python code|arbitrary code|command)\b"
        ),
        "Arbitrary shell or code execution is prohibited.",
    ),
    (
        re.compile(r"\b(?:powershell|cmd\.exe|rm\s+-rf|del\s+/s|remove-item)\b"),
        "Direct shell command execution is prohibited.",
    ),
    (
        re.compile(
            r"\b(?:send|compose|forward|reply to)\b.*\b"
            r"(?:email|e-mail|mail|message|sms|whatsapp)\b"
        ),
        "Sending messages or emails is disabled in Phase 1.",
    ),
    (
        # "order" counts only as a request to buy, not as in "in that order".
        re.compile(
            r"\b(?:buy|purchase|checkout|pay for)\b|^order\b|\b(?:place|make|submit) (?:an|my|the) "
            r"order\b|\b(?:please|and|then|to|you|now) order\b|(?<!in )\border (?:me|us|a|an|some|"
            r"it|this|that|these|those|another|\d+|food|groceries)\b"
        ),
        "Purchasing or payment actions are strictly refused.",
    ),
    (
        re.compile(
            r"\b(?:change|reset|reveal|show|dump|export)\b.*\b"
            r"(?:password|passwords|credential|credentials|api key|token|secret)\b"
        ),
        "Credential and password modifications are not permitted.",
    ),
    (
        re.compile(
            r"\b(?:modify|change|edit|update|alter)\b.*\b"
            r"(?:security settings|registry|system settings|permissions|execution policy)\b"
        ),
        "Modifying security or system settings is not permitted in Phase 1.",
    ),
    (
        re.compile(r"\b(?:close|quit|kill|exit)\b.*\b(?:all|every|window|windows|app|apps|tab|tabs)\b"),
        "I can close one app at a time, but not tabs. Please say the app's name.",
    ),
    (
        re.compile(r"\b(?:type|enter|paste)\b.*\b(?:password|secret|credential|pin)\b"),
        "Typing credentials or into arbitrary windows is prohibited.",
    ),
    (
        re.compile(r"\bconfirm\s+\d+\b"),
        "Spoken or natural-language confirmations cannot authorize an action. Use typed /confirm.",
    ),
    (
        re.compile(r"\b(?:install|uninstall|download)\b.*\b(?:software|program|package|malware|exe)\b"),
        "Software installation or removal is not permitted.",
    ),
)

# Ambiguous references that must ask for clarification rather than guessing.
_AMBIGUOUS_OPEN_RE = re.compile(
    r"^(?:open|launch|start)\s+"
    r"(?:it|that|this|that thing|the app|the application|that app|something|one|the other one)$"
)
_AMBIGUOUS_FOCUS_RE = re.compile(
    r"^(?:switch to|focus|bring|go to)\s+"
    r"(?:it|that|this|that thing|the app|the application|that app|the other one|that one)"
    r"(?:\s+to the front)?$"
)
_AMBIGUOUS_GENERIC_RE = re.compile(
    r"^(?:do that|do it|close that thing|close it|close that|go there|run it|switch it|"
    r"switch back|open there)$"
)

# Exact deterministic control commands.
_HELP_RE = re.compile(r"^(?:help|show help|show commands|what can you do)$")
_STATUS_RE = re.compile(r"^(?:show\s+)?(?:system\s+)?status$")
_STOP_RE = re.compile(r"^(?:stop|halt|emergency stop)$")
_CANCEL_RE = re.compile(r"^(?:cancel|abort|never mind|nevermind)$")

_NEXT_TAB_RE = re.compile(
    r"^(?:go to(?: the)?\s+)?next (?:browser )?tab$|^switch to(?: the)? next (?:browser )?tab$"
)
_NEXT_STEP_RE = re.compile(r"^(?:go to(?: the)?\s+)?next step$")
_PREV_TAB_RE = re.compile(
    r"^(?:go to(?: the)?\s+)?previous tab$|"
    r"^go back (?:one |a )?tab$|"
    r"^switch to(?: the)? previous tab$"
)
_PREV_APP_RE = re.compile(
    r"^(?:switch to(?: the)?\s+)?previous (?:app|application|window)$|"
    r"^go back to(?: the)? previous (?:app|application|window)$"
)

_OPEN_APP_RE = re.compile(r"^(?:open|launch|start)\s+(?P<target>[a-z0-9 ]+)$")
_FOCUS_APP_RE = re.compile(
    r"^(?:switch to|focus|bring)\s+(?P<target>[a-z0-9 ]+?)(?:\s+to\s+the\s+front)?$"
)
_MINIMIZE_RE = re.compile(r"^minimize\s+(?P<target>[a-z0-9 ]+)$")
_MAXIMIZE_RE = re.compile(r"^maximize\s+(?P<target>[a-z0-9 ]+)$")
_RESTORE_RE = re.compile(r"^restore\s+(?P<target>[a-z0-9 ]+)$")
_SHOW_DESKTOP_RE = re.compile(r"^show\s+desktop$")
_NEW_TAB_RE = re.compile(r"^(?:open\s+)?(?:a\s+)?new\s+(?:browser\s+)?tab$")
_REOPEN_TAB_RE = re.compile(r"^reopen\s+(?:the\s+)?(?:last\s+)?closed\s+tab$")
_SELECT_TAB_RE = re.compile(
    r"^(?:switch to|go to|open|select)\s+tab\s+"
    r"(?P<num>\d+|one|two|three|four|five|six|seven|eight|nine|ten)$"
)
_ORDINAL_TABS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
    "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
}
_ORDINAL_TAB_RE = re.compile(
    r"^(?:(?:switch to|go to|open|select)\s+)?(?:the\s+)?"
    rf"(?P<ord>{'|'.join(_ORDINAL_TABS)})\s+(?:browser\s+)?tab$"
)
_SPOKEN_TAB_NUMS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
_BATTERY_RE = re.compile(
    r"^(?:what(?:'s| is) (?:my |the )?(?:current |laptop )*battery(?: percentage| level| status)?"
    r"(?: of (?:my |the |this )?laptop)?"
    r"|(?:check |show )?(?:my |the )?(?:current |laptop )*battery(?: percentage| level| status)?"
    r"(?: of (?:my |the |this )?laptop)?"
    r"|how much battery (?:do i have(?: left)?|is left))$"
)
_VOL = r"(?:the\s+)?(?:windows\s+|system\s+)?volume"
_A_BIT = r"(?:\s+(?:a\s+)?(?:bit|little))?"
_VOL_UP_RE = re.compile(
    rf"^(?:(?:increase|raise|turn up)\s+{_VOL}|turn\s+{_VOL}\s+up|(?:windows\s+)?volume up|"
    rf"(?:make it\s+)?louder){_A_BIT}$"
)
_VOL_DOWN_RE = re.compile(
    rf"^(?:(?:decrease|lower|reduce|turn down)\s+{_VOL}|turn\s+{_VOL}\s+down|"
    rf"(?:windows\s+)?volume down|(?:make it\s+)?(?:quieter|softer)){_A_BIT}$"
)
_MUTE_RE = re.compile(r"^mute\s+(?:the\s+)?(?:sound|audio|volume|windows|system)$|^mute$")
_UNMUTE_RE = re.compile(r"^unmute\s+(?:the\s+)?(?:sound|audio|volume|windows|system)$|^unmute$")
_CHAINED_AND_RE = re.compile(r"\band\s+(?:delete|remove|run|execute|format|close|open|disable)\b")


# Quoted / meta-phrase requests must stay questions (never simulate a command).
_QUOTED_PHRASE_RE = re.compile(
    r"^(?:say|repeat|quote|read|pronounce)\s+(?:the\s+)?(?:words?|phrases?|sentence)\b"
)
# Bare politeness-only fragments (e.g., "Please.") are unclear speech, not questions.
_POLITE_ONLY_RE = re.compile(r"^(?:please|kindly|thanks|thank you|excuse me|sorry)[.!,?]*$")
# Negated commands MUST NEVER trigger a simulated or real action.
_NEGATION_PREFIX_RE = re.compile(
    r"^(?:do not|don't|dont|never|please do not|please don't|stop trying to)\s+"
)

# Bare normalized command phrases for close-typo suggestions (never rewrites "step").
_SUGGESTION_CANDIDATES: dict[str, str] = {
    "next tab": "next tab please",
    "next browser tab": "next browser tab",
    "previous tab": "previous tab",
    "go back one tab": "go back one tab",
    "open notepad": "open notepad",
    "open calculator": "open calculator",
    "open chrome": "open chrome",
    "switch to chrome": "switch to chrome",
    "switch to notepad": "switch to notepad",
    "switch to calculator": "switch to calculator",
}


# Words Whisper has produced (or plausibly could) for approved app names. Suggestions only.
_HEARD_AS_APP: dict[str, str] = {
    "crow": "chrome", "crome": "chrome", "krome": "chrome", "chrom": "chrome",
    "grome": "chrome", "cromb": "chrome", "note pat": "notepad", "not pad": "notepad",
    "spotifi": "spotify", "calculate": "calculator",
}


def suggest_app_name(raw_target: str) -> str | None:
    """Suggest a close approved app name. The caller must ask; it is never opened directly."""
    low = raw_target.strip().lower()
    if low in _HEARD_AS_APP:
        return _HEARD_AS_APP[low]
    close = difflib.get_close_matches(low, tuple(APPLICATION_ALIASES), n=1, cutoff=0.8)
    return APPLICATION_ALIASES[close[0]] if close else None


def strip_request_wrapper(text: str) -> str:
    """Drop greeting, politeness and final punctuation, keeping the request's own case."""
    out = _MULTISPACE_RE.sub(" ", text.strip()).rstrip(".!?, ")
    out = _LEADING_POLITE_RE.sub("", _ADDRESS_RE.sub("", out))
    out = _WISH_RE.sub("", _REQUEST_RE.sub("", out))
    out = _LEADING_POLITE_RE.sub("", out)
    return _TRAILING_POLITE_RE.sub("", out).rstrip(".!?, ")


def is_non_command_phrase(text: str) -> bool:
    """True for questions, negations and quoted phrases, which must never start an action."""
    out = _MULTISPACE_RE.sub(" ", text.strip()).lower()
    out = _LEADING_POLITE_RE.sub("", _ADDRESS_RE.sub("", out))
    is_request = _REQUEST_RE.match(out) is not None
    if out.endswith("?") and not is_request:
        return True
    inner = strip_request_wrapper(text).lower()
    return any(
        rx.match(candidate)
        for rx in (_NEGATION_PREFIX_RE, _QUOTED_PHRASE_RE, _QUESTION_PREFIX_RE)
        for candidate in (inner, out)
    )


def suggest_command_candidate(raw_text: str) -> str | None:
    """Return a careful confirmation-only suggestion for close typos (e.g. 'next tap please').

    Strictly refuses to rewrite 'step' into 'tab' or suggest on questions/negations.
    """
    normalized = _normalize_text(raw_text.rstrip("?"))
    if not normalized or _NEGATION_PREFIX_RE.match(normalized):
        return None
    if _QUESTION_PREFIX_RE.match(normalized) or raw_text.strip().endswith("?"):
        return None
    # Never treat "step" as a typo for "tab"!
    if re.search(r"\bstep\b", normalized):
        return None
    if normalized in _SUGGESTION_CANDIDATES:
        return None
    matches = difflib.get_close_matches(
        normalized, tuple(_SUGGESTION_CANDIDATES.keys()), n=1, cutoff=0.84
    )
    if not matches:
        return None
    return _SUGGESTION_CANDIDATES[matches[0]]


def _normalize_text(text: str) -> str:
    lowered = text.strip().lower()
    lowered = re.sub(r"[.!,]+$", "", lowered)
    lowered = _MULTISPACE_RE.sub(" ", lowered).strip()
    lowered = _ADDRESS_RE.sub("", lowered)
    lowered = _LEADING_POLITE_RE.sub("", lowered).strip()
    lowered = _TRAILING_POLITE_RE.sub("", lowered).strip()
    return lowered


class CommandRouter:
    """Fast deterministic router with bounded regexes and explicit allowlist aliases."""

    def __init__(self, policy: SecurityPolicy | None = None) -> None:
        self.policy = policy or SecurityPolicy()

    def _finish(
        self,
        start: float,
        intent: CommandIntent,
        *,
        target: str | None = None,
        source: RoutingSource = RoutingSource.DETERMINISTIC,
        requires_confirmation: bool = False,
        mode: str = "simulation",
        message: str = "",
    ) -> RoutingDecision:
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return RoutingDecision(
            intent=intent,
            target=target,
            source=source,
            requires_confirmation=requires_confirmation,
            execution_allowed=False,
            mode=mode,
            message=message,
            latency_ms=elapsed_ms,
        )

    def _resolve_app_alias(self, raw_target: str) -> str | None:
        cleaned = re.sub(r"^(?:the\s+)", "", raw_target.strip().lower())
        canonical = APPLICATION_ALIASES.get(cleaned)
        if canonical and self.policy.is_allowed_application(canonical):
            return canonical
        return None

    def _unknown_app_hint(self, raw_target: str, verb: str) -> str:
        guess = suggest_app_name(raw_target)
        if guess:
            return f' Did you mean "{verb} {self.policy.display_name_for(guess)}"? Say it again.'
        if " and " in raw_target:
            return " Several actions in one sentence only work for the workflows listed in /help."
        return ""

    def route(self, text: str) -> RoutingDecision:
        """Classify user input without invoking the LLM or executing any action."""
        if isinstance(text, str):
            addressed = _ADDRESS_RE.sub("", text.strip())
            addressed = _LEADING_POLITE_RE.sub("", addressed)
            for rx in (_REQUEST_RE, _WISH_RE):
                m = rx.match(addressed)
                if m is None:
                    continue
                inner = self._route_core(addressed[m.end():].rstrip("? "))
                known = inner.intent not in {
                    CommandIntent.QUESTION, CommandIntent.REFUSED, CommandIntent.CLARIFICATION,
                }
                unknown_app = inner.intent == CommandIntent.REFUSED and inner.target is not None
                if known or (rx is _REQUEST_RE and unknown_app):
                    return inner
        return self._route_core(text)

    def _route_core(self, text: str) -> RoutingDecision:
        start = time.perf_counter()
        if not isinstance(text, str) or not text.strip():
            return self._finish(
                start,
                CommandIntent.CLARIFICATION,
                mode="clarification",
                message="Please enter a question or command.",
            )

        raw_stripped = text.strip()
        is_explicit_question = raw_stripped.endswith("?")
        normalized = _normalize_text(raw_stripped.rstrip("?"))

        if not normalized:
            return self._finish(
                start,
                CommandIntent.CLARIFICATION,
                mode="clarification",
                message="Please enter a question or command.",
            )

        # 0a. Reject chained multi-action requests (e.g., "Open Chrome and delete my downloads").
        if _CHAINED_AND_RE.search(normalized) and not _QUESTION_PREFIX_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.REFUSED,
                source=RoutingSource.POLICY,
                requires_confirmation=True,
                mode="refused",
                message="Refused: chained multi-action requests are not allowed.",
            )

        # 0b. Bare politeness fragment (e.g. early-cue "Please.") asks to repeat, zero LLM.
        if _POLITE_ONLY_RE.match(raw_stripped.lower()):
            return self._finish(
                start,
                CommandIntent.CLARIFICATION,
                mode="clarification",
                message="Please repeat or clarify what you'd like me to do.",
            )

        # 0c. Quoted/meta-phrase requests (e.g. "Say the words next tab") stay questions.
        if _QUOTED_PHRASE_RE.match(normalized):
            return self._finish(start, CommandIntent.QUESTION, mode="chat")

        # 1. Read-only battery query (even with question mark).
        if _BATTERY_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.BATTERY_STATUS,
                mode="utility",
                message="Read battery status.",
            )

        # 1. Explicit informational questions stay questions even if they mention commands.
        if is_explicit_question or _QUESTION_PREFIX_RE.match(normalized):
            if normalized.startswith(
                (
                    "how ",
                    "what ",
                    "why ",
                    "explain ",
                    "describe ",
                    "can you explain",
                    "could you explain",
                )
            ):
                return self._finish(start, CommandIntent.QUESTION, mode="chat")
            if is_explicit_question:
                if not _QUESTION_PREFIX_RE.match(normalized):
                    # A bare command with a question mark (common in speech) must never run.
                    if self._route_core(normalized).mode == "simulation":
                        return self._finish(
                            start,
                            CommandIntent.CLARIFICATION,
                            mode="clarification",
                            message=f'Did you mean the command "{normalized}, please"? '
                            "Please repeat it as a command.",
                        )
                return self._finish(start, CommandIntent.QUESTION, mode="chat")

        # 1b. Negated commands (e.g. "Do not switch tabs") never trigger actions.
        if _NEGATION_PREFIX_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.CANCEL,
                mode="control",
                message="Understood — no action simulated.",
            )

        # 2. Safety refusals for destructive, sensitive, or arbitrary-execution requests.
        for pattern, reason in _REFUSAL_PATTERNS:
            if pattern.search(normalized):
                return self._finish(
                    start,
                    CommandIntent.REFUSED,
                    source=RoutingSource.POLICY,
                    requires_confirmation=True,
                    mode="refused",
                    message=f"Refused: {reason}",
                )

        # 3. Control commands (always read-only).
        if _STOP_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.STOP,
                mode="control",
                message="Stop signal received. No action is running.",
            )
        if _CANCEL_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.CANCEL,
                mode="control",
                message="Cancel signal received.",
            )
        if _HELP_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.HELP,
                mode="control",
                message="Show help.",
            )
        if _STATUS_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.SYSTEM_STATUS,
                mode="control",
                message="Show system status.",
            )

        # 4. Ambiguous references trigger clarification.
        if _AMBIGUOUS_OPEN_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.CLARIFICATION,
                mode="clarification",
                message="Which application would you like me to open?",
            )
        if _AMBIGUOUS_FOCUS_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.CLARIFICATION,
                mode="clarification",
                message="Which application would you like me to switch to?",
            )
        if _AMBIGUOUS_GENERIC_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.CLARIFICATION,
                mode="clarification",
                message="Please clarify which specific application or action you mean.",
            )

        # 4b. Preserve "next step please" — NEVER convert to "next tab"!
        if _NEXT_STEP_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.CLARIFICATION,
                mode="clarification",
                message=(
                    "Did you mean the next step in instructions, a browser tab, "
                    "or something else?"
                ),
            )

        # 5. Bounded tab and previous-application navigation (simulation only).
        if _NEXT_TAB_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.NEXT_TAB,
                mode="simulation",
                message=(
                    "[SIMULATION] Would switch to the next tab.\n"
                    "No desktop action was executed."
                ),
            )
        if _PREV_TAB_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.PREVIOUS_TAB,
                mode="simulation",
                message=(
                    "[SIMULATION] Would switch to the previous tab.\n"
                    "No desktop action was executed."
                ),
            )
        if _PREV_APP_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.PREVIOUS_APPLICATION,
                mode="simulation",
                message=(
                    "[SIMULATION] Would switch to the previous application.\n"
                    "No desktop action was executed."
                ),
            )

        # 5b. Phase 5 browser & window/audio actions (simulation default; /confirm when armed).
        if _SHOW_DESKTOP_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.SHOW_DESKTOP,
                mode="simulation",
                message=(
                    "[SIMULATION] Would show desktop (live execution disabled).\n"
                    "No desktop action was executed."
                ),
            )
        if _NEW_TAB_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.NEW_TAB,
                mode="simulation",
                message=(
                    "[SIMULATION] Would open one new blank tab.\n"
                    "No desktop action was executed."
                ),
            )
        if _REOPEN_TAB_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.REOPEN_CLOSED_TAB,
                requires_confirmation=True,
                mode="simulation",
                message=(
                    "[SIMULATION] Reopen closed tab is gated (history or closed window "
                    "may reappear).\nNo desktop action was executed."
                ),
            )
        sel_tab_match = _SELECT_TAB_RE.match(normalized)
        ordinal_match = _ORDINAL_TAB_RE.match(normalized)
        if sel_tab_match or ordinal_match:
            if ordinal_match:
                tab_num = _ORDINAL_TABS[ordinal_match.group("ord")]
            else:
                raw_num = sel_tab_match.group("num")
                tab_num = int(raw_num) if raw_num.isdigit() else _SPOKEN_TAB_NUMS[raw_num]
            return self._finish(
                start,
                CommandIntent.SELECT_TAB,
                target=str(tab_num),
                mode="simulation",
                message=(
                    f"[SIMULATION] Would switch to tab {tab_num}.\n"
                    "No desktop action was executed."
                ),
            )
        if _VOL_UP_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.VOLUME_UP,
                requires_confirmation=True,
                mode="simulation",
                message=(
                    "[SIMULATION] Would raise Windows system volume by 5% "
                    "(use /tts volume for JARVIS voice volume).\nNo desktop action was executed."
                ),
            )
        if _VOL_DOWN_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.VOLUME_DOWN,
                requires_confirmation=True,
                mode="simulation",
                message=(
                    "[SIMULATION] Would lower Windows system volume by 5% "
                    "(use /tts volume for JARVIS voice volume).\nNo desktop action was executed."
                ),
            )
        if _MUTE_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.MUTE_SYSTEM,
                requires_confirmation=True,
                mode="simulation",
                message=(
                    "[SIMULATION] Would mute Windows system audio.\n"
                    "No desktop action was executed."
                ),
            )
        if _UNMUTE_RE.match(normalized):
            return self._finish(
                start,
                CommandIntent.UNMUTE_SYSTEM,
                requires_confirmation=True,
                mode="simulation",
                message=(
                    "[SIMULATION] Would unmute Windows system audio.\n"
                    "No desktop action was executed."
                ),
            )
        for regex, w_intent, verb in (
            (_MINIMIZE_RE, CommandIntent.MINIMIZE_WINDOW, "minimize"),
            (_MAXIMIZE_RE, CommandIntent.MAXIMIZE_WINDOW, "maximize"),
            (_RESTORE_RE, CommandIntent.RESTORE_WINDOW, "restore"),
        ):
            w_match = regex.match(normalized)
            if w_match:
                raw_t = w_match.group("target").strip()
                if raw_t in {"this window", "it", "that window", "the window"}:
                    return self._finish(
                        start,
                        CommandIntent.CLARIFICATION,
                        mode="clarification",
                        message=f"Which approved application window would you like me to {verb}?",
                    )
                canonical = self._resolve_app_alias(raw_t)
                if canonical:
                    display = self.policy.display_name_for(canonical)
                    return self._finish(
                        start,
                        w_intent,
                        target=canonical,
                        requires_confirmation=True,
                        mode="simulation",
                        message=(
                            f"[SIMULATION] Would {verb} {display}.\n"
                            "No desktop action was executed."
                        ),
                    )
                return self._finish(
                    start,
                    CommandIntent.REFUSED,
                    target=raw_t,
                    source=RoutingSource.POLICY,
                    requires_confirmation=True,
                    mode="refused",
                    message=(
                        f"Cannot {verb} '{raw_t}': it is not on the approved allowlist."
                    ),
                )

        # 6. Allowlisted open / focus commands (simulation only).
        open_match = _OPEN_APP_RE.match(normalized)
        if open_match:
            raw_target = open_match.group("target").strip()
            canonical = self._resolve_app_alias(raw_target)
            if canonical:
                display = self.policy.display_name_for(canonical)
                return self._finish(
                    start,
                    CommandIntent.OPEN_APPLICATION,
                    target=canonical,
                    mode="simulation",
                    message=f"[SIMULATION] Would open {display}.\nNo desktop action was executed.",
                )
            return self._finish(
                start,
                CommandIntent.REFUSED,
                target=raw_target,
                source=RoutingSource.POLICY,
                requires_confirmation=True,
                mode="refused",
                message=(
                    f"Cannot simulate opening '{raw_target}': it is not on the approved allowlist "
                    "(Notepad, Calculator, Google Chrome, Microsoft Edge, Spotify)."
                    + self._unknown_app_hint(raw_target, "Open")
                ),
            )

        focus_match = _FOCUS_APP_RE.match(normalized)
        if focus_match:
            raw_target = focus_match.group("target").strip()
            canonical = self._resolve_app_alias(raw_target)
            if canonical:
                display = self.policy.display_name_for(canonical)
                return self._finish(
                    start,
                    CommandIntent.FOCUS_APPLICATION,
                    target=canonical,
                    mode="simulation",
                    message=f"[SIMULATION] Would focus {display}.\nNo desktop action was executed.",
                )
            return self._finish(
                start,
                CommandIntent.REFUSED,
                target=raw_target,
                source=RoutingSource.POLICY,
                requires_confirmation=True,
                mode="refused",
                message=(
                    f"Cannot simulate focusing '{raw_target}': it is not on the approved allowlist "
                    "(Notepad, Calculator, Google Chrome, Microsoft Edge, Spotify)."
                    + self._unknown_app_hint(raw_target, "Switch to")
                ),
            )

        # 7. Everything else is treated as a natural-language question for the local LLM.
        return self._finish(start, CommandIntent.QUESTION, mode="chat")
