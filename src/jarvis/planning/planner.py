"""Bounded deterministic multi-step planner (max 5 steps, zero execution authority).

Safety invariants:
- Never splits indiscriminately on `"and"` inside quotes, search terms, or filenames.
- Rejects the ENTIRE plan before step 1 if ANY step is prohibited.
- Discloses outbound network destinations clearly before confirmation.
- No loops, recursion, generated code, or arbitrary plugin names.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from jarvis.browser.registry import APPROVED_DESTINATIONS, build_search_url
from jarvis.commands.router import CommandRouter
from jarvis.core.types import CommandIntent

MAX_PLAN_STEPS = 5
PLAN_EXPIRY_S = 600.0  # Every step still has its own short /confirm expiry.
_NEXT_PLAN_ID = 1


class PlanStepStatus(StrEnum):
    PENDING = "PENDING"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    VERIFIED = "VERIFIED"
    ALREADY_SATISFIED = "ALREADY_SATISFIED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    UNVERIFIED = "UNVERIFIED"
    EXPIRED = "EXPIRED"
    DENIED = "DENIED"
    BLOCKED = "BLOCKED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"
    UNSUPPORTED = "UNSUPPORTED"


@dataclass(frozen=True)
class PlanStep:
    step_id: int
    action: str
    description: str
    args: dict[str, Any] = field(default_factory=dict)
    requires_confirmation: bool = True
    depends_on: int | None = None
    outbound_url: str | None = None
    requires_internet: bool = False
    status: PlanStepStatus = PlanStepStatus.PENDING


@dataclass(frozen=True)
class ExecutionPlan:
    plan_id: int
    session_generation: int
    source: str  # typed | voice | routine
    raw_request: str
    steps: tuple[PlanStep, ...]
    created_at_mono: float
    expires_at_mono: float
    denied_reason: str = ""
    optimization_note: str = ""
    content_hash: str = ""

    @property
    def is_denied(self) -> bool:
        return bool(self.denied_reason)

    @property
    def uses_internet(self) -> bool:
        return any(s.requires_internet for s in self.steps)

    def format_preview(self) -> str:
        if self.is_denied:
            return f"[PLAN DENIED] {self.denied_reason} Zero steps executed."
        lines = [
            f"Plan P{self.plan_id} ({len(self.steps)} step(s), source={self.source}):"
        ]
        if self.optimization_note:
            lines.append(f"  Note: {self.optimization_note}")
        for s in self.steps:
            net = " [ONLINE]" if s.requires_internet else " [LOCAL]"
            dep = f" (after step {s.depends_on})" if s.depends_on else ""
            lines.append(f"  {s.step_id}. {s.description}{net}{dep}")
            if s.outbound_url:
                lines.append(f"     Destination: {s.outbound_url}")
        lines.append("Each state-changing step still requires its own typed /confirm <id>.")
        return "\n".join(lines)


def alloc_plan_id() -> int:
    global _NEXT_PLAN_ID
    pid = _NEXT_PLAN_ID
    _NEXT_PLAN_ID += 1
    return pid


# Specific bounded multi-step workflow patterns (never blind split on "and"!).
_SEARCH_WEB_RE = re.compile(
    r"^(?:open\s+(?P<browser>chrome|edge|google chrome|microsoft edge)\s+and\s+)?"
    r"search\s+(?:for\s+|on\s+|in\s+)?(?P<provider>youtube|google|wikipedia|github)\s+for\s+"
    r"(?P<query>.+)$",
    re.IGNORECASE,
)
_SEARCH_ON_RE = re.compile(
    r"^(?:open\s+(?P<browser>chrome|edge|google chrome|microsoft edge)\s+and\s+)?"
    r"search\s+(?:for\s+)?(?P<query>.+?)\s+on\s+(?P<provider>youtube|google|wikipedia|github)$",
    re.IGNORECASE,
)
_OPEN_SITE_RE = re.compile(
    r"^(?:open\s+(?P<browser>chrome|edge|google chrome|microsoft edge)\s+and\s+)?"
    r"(?:open|go to|visit)\s+(?P<site>youtube|google|wikipedia|github|ollama docs)"
    r"(?:\s+in\s+(?P<in_browser>chrome|edge|google chrome|microsoft edge))?$",
    re.IGNORECASE,
)
_FOLDER_NOTE_RE = re.compile(
    r"^create\s+(?:a\s+)?(?:test\s+)?folder\s+(?:called\s+|named\s+)?"
    r"(?P<folder>[a-z0-9 _-]+?)(?:\s+in\s+(?P<alias>[a-z0-9_-]+))?\s+and\s+"
    r"create\s+(?:a\s+)?note\s+(?:called\s+|named\s+)?"
    r"(?P<file>[a-z0-9 _-]+?)\s+with\s+[\"'](?P<text>.*)[\"']$",
    re.IGNORECASE,
)
_FOLDER_ONLY_RE = re.compile(
    r"^create\s+(?:a\s+)?(?:new\s+)?folder\s+(?:called\s+|named\s+)?"
    r"(?P<folder>[a-z0-9 _-]+?)(?:\s+in\s+(?P<alias>[a-z0-9_-]+))?$",
    re.IGNORECASE,
)
_NOTE_ONLY_RE = re.compile(
    r"^create\s+(?:a\s+)?(?:new\s+)?note\s+(?:called\s+|named\s+)?"
    r"(?P<file>[a-z0-9 _-]+?)(?:\s+in\s+(?P<alias>[a-z0-9_-]+))?"
    r"\s+with\s+[\"'](?P<text>.*)[\"']$",
    re.IGNORECASE,
)
_OPEN_FOLDER_RE = re.compile(
    r"^open\s+(?:my\s+|the\s+)?(?P<alias>[a-z0-9_-]+)\s+folder$", re.IGNORECASE
)
_WORKSPACE_ONLY_RE = re.compile(
    r"^open\s+(?:my\s+|the\s+)?(?P<ws>[a-z0-9_-]+)\s+workspace$", re.IGNORECASE
)
_WORKSPACE_TIMER_RE = re.compile(
    r"^open\s+(?:the\s+)?(?P<ws>[a-z0-9_-]+)\s+workspace\s+and\s+"
    r"start\s+(?:a\s+)?(?P<mins>\d+)\s*(?:-|\s)?(?:minute|min)\s+(?:focus\s+)?timer$",
    re.IGNORECASE,
)
_DANGEROUS_CLAUSE_RE = re.compile(
    r"\b(?:delete|remove|erase|wipe|format|powershell|cmd\.exe|rm\s+-rf|disable\s+defender|"
    r"purchase|buy|password|credential)\b",
    re.IGNORECASE,
)


def matches_plan_template(text: str) -> bool:
    """True when ordinary input is one of the fixed workflow templates below."""
    cleaned = text.strip()
    return any(
        rx.match(cleaned)
        for rx in (
            _SEARCH_WEB_RE, _SEARCH_ON_RE, _OPEN_SITE_RE, _FOLDER_NOTE_RE, _FOLDER_ONLY_RE,
            _NOTE_ONLY_RE, _OPEN_FOLDER_RE, _WORKSPACE_ONLY_RE, _WORKSPACE_TIMER_RE,
        )
    )


def is_allowed_plan(text: str) -> bool:
    """A fixed workflow whose own words (outside quotes) hold nothing prohibited."""
    unquoted = re.sub(r"\"[^\"]*\"|'[^']*'", "", text)
    return matches_plan_template(text) and _DANGEROUS_CLAUSE_RE.search(unquoted) is None


def _browser_id(raw: str | None) -> str:
    return "edge" if raw and "edge" in raw.lower() else "chrome"


def build_deterministic_plan(
    raw_request: str,
    *,
    source: str = "typed",
    session_generation: int = 0,
    timeout_s: float = PLAN_EXPIRY_S,
    clock: Any = time.monotonic,
) -> ExecutionPlan:
    """Build an immutable bounded plan without invoking Qwen (fails closed on danger)."""
    now = float(clock())
    cleaned = raw_request.strip()
    if not cleaned:
        return ExecutionPlan(
            alloc_plan_id(), session_generation, source, cleaned, (), now, now + timeout_s,
            denied_reason="Request cannot be empty.",
        )

    # Check if the request matches a quoted-note save BEFORE danger scanning!
    # Inside quotes, text like "open Chrome" or "/confirm 42" is LITERAL DATA ONLY.
    m_fn = _FOLDER_NOTE_RE.match(cleaned)
    if m_fn:
        folder = m_fn.group("folder").strip()
        fname = m_fn.group("file").strip()
        literal = m_fn.group("text")
        where = {"alias": m_fn.group("alias").lower()} if m_fn.group("alias") else {}
        steps = (
            PlanStep(1, "create_folder", f"Create folder '{folder}' in approved root",
                     {"folder_name": folder, **where}),
            PlanStep(2, "create_note", f"Create literal UTF-8 note '{fname}.txt'",
                     {"filename": fname, "content": literal, "parent": folder, **where},
                     depends_on=1),
            PlanStep(3, "open_note_notepad", f"Open '{fname}.txt' in Notepad",
                     {"filename": fname, "parent": folder, **where}, depends_on=2),
        )
        return ExecutionPlan(
            alloc_plan_id(), session_generation, source, cleaned, steps, now, now + timeout_s
        )

    m_no = _NOTE_ONLY_RE.match(cleaned)
    if m_no:
        fname = m_no.group("file").strip()
        where = {"alias": m_no.group("alias").lower()} if m_no.group("alias") else {}
        steps = (
            PlanStep(1, "create_note", f"Create literal UTF-8 note '{fname}.txt'",
                     {"filename": fname, "content": m_no.group("text"), "parent": "", **where}),
            PlanStep(2, "open_note_notepad", f"Open '{fname}.txt' in Notepad",
                     {"filename": fname, "parent": "", **where}, depends_on=1),
        )
        return ExecutionPlan(
            alloc_plan_id(), session_generation, source, cleaned, steps, now, now + timeout_s
        )

    # Strip quoted substrings before checking for prohibited keywords so literal notes stay safe.
    unquoted = re.sub(r"\"[^\"]*\"|'[^']*'", "", cleaned)
    if _DANGEROUS_CLAUSE_RE.search(unquoted):
        return ExecutionPlan(
            alloc_plan_id(), session_generation, source, cleaned, (), now, now + timeout_s,
            denied_reason="Plan contains a prohibited destructive/shell/credential step.",
        )

    # 1. "Open Chrome and search YouTube for Python tutorials" (keeps "and" inside query!)
    m_search = _SEARCH_WEB_RE.match(cleaned) or _SEARCH_ON_RE.match(cleaned)
    if m_search:
        browser_id = _browser_id(m_search.group("browser"))
        provider = m_search.group("provider").lower()
        query = m_search.group("query").strip().strip("\"'")
        url, err = build_search_url(provider, query)
        if err or url is None:
            return ExecutionPlan(
                alloc_plan_id(), session_generation, source, cleaned, (), now, now + timeout_s,
                denied_reason=err or "Invalid search destination.",
            )
        steps = (
            PlanStep(1, "open_application", f"Open/focus {browser_id.title()}",
                     {"app_id": browser_id}),
            PlanStep(
                2, "navigate_search",
                f"Search {APPROVED_DESTINATIONS[provider].display_name} for {query!r} "
                "(sends query online)",
                {"provider": provider, "query": query, "url": url, "app_id": browser_id},
                depends_on=1, outbound_url=url, requires_internet=True,
            ),
        )
        return ExecutionPlan(
            alloc_plan_id(), session_generation, source, cleaned, steps, now, now + timeout_s,
            optimization_note=(
                "Navigating directly to the encoded search URL performs the query cleanly "
                "without typing blindly. Requires internet."
            ),
        )

    # 2. "Open Chrome and open YouTube"
    m_site = _OPEN_SITE_RE.match(cleaned)
    if m_site:
        browser_id = _browser_id(m_site.group("browser") or m_site.group("in_browser"))
        site_key = m_site.group("site").lower().replace(" ", "_")
        spec = APPROVED_DESTINATIONS.get(site_key)
        if spec is None:
            return ExecutionPlan(
                alloc_plan_id(), session_generation, source, cleaned, (), now, now + timeout_s,
                denied_reason=f"Destination {site_key!r} is not approved.",
            )
        steps = (
            PlanStep(1, "open_application", f"Open/focus {browser_id.title()}",
                     {"app_id": browser_id}),
            PlanStep(
                2, "navigate_destination", f"Navigate to {spec.display_name} (online)",
                {"destination": site_key, "url": spec.base_url, "app_id": browser_id},
                depends_on=1, outbound_url=spec.base_url, requires_internet=True,
            ),
        )
        return ExecutionPlan(
            alloc_plan_id(), session_generation, source, cleaned, steps, now, now + timeout_s
        )

    # 3. "Open JARVIS workspace and start a 25-minute focus timer"
    m_wt = _WORKSPACE_TIMER_RE.match(cleaned)
    if m_wt:
        ws = m_wt.group("ws")
        mins = int(m_wt.group("mins"))
        if mins < 1 or mins > 180:
            return ExecutionPlan(
                alloc_plan_id(), session_generation, source, cleaned, (), now, now + timeout_s,
                denied_reason="Focus timer duration must be between 1 and 180 minutes.",
            )
        steps = (
            PlanStep(1, "open_workspace", f"Open approved workspace '{ws}' in editor",
                     {"alias": ws}),
            PlanStep(2, "start_focus_timer", f"Start {mins}-minute in-process focus timer",
                     {"minutes": mins}, requires_confirmation=False, depends_on=1),
        )
        return ExecutionPlan(
            alloc_plan_id(), session_generation, source, cleaned, steps, now, now + timeout_s
        )

    # 4. Single approved-root actions.
    single: PlanStep | None = None
    if m := _FOLDER_ONLY_RE.match(cleaned):
        folder = m.group("folder").strip()
        where = {"alias": m.group("alias").lower()} if m.group("alias") else {}
        single = PlanStep(1, "create_folder", f"Create folder '{folder}' in approved root",
                          {"folder_name": folder, **where})
    elif m := _OPEN_FOLDER_RE.match(cleaned):
        alias = m.group("alias").lower()
        single = PlanStep(1, "open_folder", f"Open approved folder '{alias}' in File Explorer",
                          {"alias": alias})
    elif m := _WORKSPACE_ONLY_RE.match(cleaned):
        alias = m.group("ws").lower()
        single = PlanStep(1, "open_workspace", f"Open approved workspace '{alias}' in editor",
                          {"alias": alias})
    if single is not None:
        return ExecutionPlan(
            alloc_plan_id(), session_generation, source, cleaned, (single,), now, now + timeout_s
        )

    # Reject any unmatched input containing a refused command via the main router.
    dec = CommandRouter().route(unquoted)
    if dec.intent == CommandIntent.REFUSED:
        return ExecutionPlan(
            alloc_plan_id(), session_generation, source, cleaned, (), now, now + timeout_s,
            denied_reason=dec.message or "Prohibited command refused by policy.",
        )

    return ExecutionPlan(
        alloc_plan_id(), session_generation, source, cleaned, (), now, now + timeout_s,
        denied_reason=(
            "No safe deterministic multi-step template matched. "
            "Clarify the exact single action or approved workflow."
        ),
    )
