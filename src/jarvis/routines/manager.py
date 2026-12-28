"""Strict declarative TOML routine loader, validator, and preview generator.

Guarantees:
- No Python expressions, shell strings, environment expansion, or recursive references.
- Routines NEVER grant permissions or skip `/confirm <id>`.
- Content SHA-256 hash invalidates stale previews if the routine file is edited.
"""

from __future__ import annotations

import hashlib
import re
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis.automation.catalog import APPROVED_APP_SPECS
from jarvis.browser.registry import APPROVED_DESTINATIONS
from jarvis.commands.router import CommandRouter
from jarvis.core.types import CommandIntent
from jarvis.planning.planner import (
    MAX_PLAN_STEPS,
    PLAN_EXPIRY_S,
    ExecutionPlan,
    PlanStep,
    alloc_plan_id,
)

ALLOWED_ROUTINE_ACTIONS: frozenset[str] = frozenset(
    {
        "open_folder",
        "open_destination",
        "open_workspace",
        "open_application",
        "check_ram",
        "start_focus_timer",
    }
)


@dataclass(frozen=True)
class RoutineStep:
    action: str
    description: str
    params: dict[str, Any]
    requires_internet: bool = False


@dataclass(frozen=True)
class RoutineDefinition:
    routine_id: str
    description: str
    aliases: tuple[str, ...]
    steps: tuple[RoutineStep, ...]
    content_hash: str


def _validate_no_env_or_shell(value: str) -> str | None:
    if "%" in value or "$" in value or ";" in value or "|" in value or "`" in value:
        return "Routine values must not contain shell metacharacters or env expansions."
    return None


_STEP_PARAMS: dict[str, str | None] = {
    "open_folder": "alias",
    "open_workspace": "alias",
    "open_destination": "destination",
    "open_application": "app_id",
    "start_focus_timer": "minutes",
    "check_ram": None,
}


def _validate_step_params(act: str, st: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
    """Return (params, plain description of the real effect, error) for one step."""
    key = _STEP_PARAMS[act]
    extra = set(st) - {"action", "description", "requires_internet"} - ({key} if key else set())
    if extra:
        return {}, "", f"Unknown setting(s) for {act!r}: {', '.join(sorted(extra))}."
    if key is None:
        return {}, "Show available RAM", ""
    val = st.get(key)
    if act == "start_focus_timer":
        if not isinstance(val, int) or isinstance(val, bool) or not 1 <= val <= 180:
            return {}, "", "Focus timer 'minutes' must be a whole number from 1 to 180."
        return {key: val}, f"Start {val}-minute focus timer", ""
    text = str(val or "").strip().lower()
    if act == "open_application":
        if text not in APPROVED_APP_SPECS:
            return {}, "", f"Unapproved application {text!r}."
        return {key: text}, f"Open {APPROVED_APP_SPECS[text].display_name}", ""
    if act == "open_destination":
        if text not in APPROVED_DESTINATIONS:
            return {}, "", f"Unapproved destination {text!r}."
        return {key: text}, f"Open {APPROVED_DESTINATIONS[text].display_name}", ""
    if not re.fullmatch(r"[a-z0-9_-]{1,32}", text):
        return {}, "", f"Step {act!r} needs a valid folder 'alias'."
    kind = "folder" if act == "open_folder" else "workspace"
    return {key: text}, f"Open approved {kind} '{text}'", ""


class RoutineManager:
    def __init__(self, routines_path: Path | None = None) -> None:
        self.routines_path = routines_path
        self._routines: dict[str, RoutineDefinition] = {}
        self._alias_map: dict[str, str] = {}
        self.load_error = ""
        self.reload()

    def reload(self) -> None:
        """Re-read the file so an edited routine is never run from a stale copy."""
        if self.routines_path is None or not self.routines_path.is_file():
            return
        ok, msg = self.load_from_file(self.routines_path)
        self.load_error = "" if ok else msg
        if not ok:
            self._routines, self._alias_map = {}, {}

    def load_from_file(self, path: Path) -> tuple[bool, str]:
        if not path.is_file():
            return False, f"Routines file not found: {path}"
        raw_bytes = path.read_bytes()
        try:
            data = tomllib.loads(raw_bytes.decode("utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            return False, f"Invalid routine TOML: {exc}"
        return self.load_from_dict(data, source_bytes=raw_bytes)

    def load_from_dict(
        self, data: dict[str, Any], *, source_bytes: bytes | None = None
    ) -> tuple[bool, str]:
        if not isinstance(data, dict) or "routines" not in data:
            return False, "Routine TOML must contain a top-level [routines] table."
        routines_tbl = data["routines"]
        if not isinstance(routines_tbl, dict):
            return False, "[routines] must be a table."

        parsed: dict[str, RoutineDefinition] = {}
        aliases: dict[str, str] = {}
        router = CommandRouter()
        base_bytes = (
            source_bytes
            if source_bytes is not None
            else repr(sorted(routines_tbl.items())).encode()
        )
        base_hash = hashlib.sha256(base_bytes).hexdigest()

        for rid, cfg in routines_tbl.items():
            if not re.fullmatch(r"[a-z0-9_-]{1,32}", rid):
                return False, f"Invalid routine id {rid!r}."
            if not isinstance(cfg, dict):
                return False, f"Routine {rid!r} must be a table."
            desc = str(cfg.get("description") or "").strip()
            raw_aliases = cfg.get("aliases") or []
            if not isinstance(raw_aliases, list):
                return False, f"Routine {rid!r} aliases must be a list."
            raw_steps = cfg.get("steps") or []
            if not isinstance(raw_steps, list) or not raw_steps:
                return False, f"Routine {rid!r} must define at least one step."
            if len(raw_steps) > MAX_PLAN_STEPS:
                return False, f"Routine {rid!r} exceeds {MAX_PLAN_STEPS}-step limit."

            steps: list[RoutineStep] = []
            for st in raw_steps:
                if not isinstance(st, dict):
                    return False, f"Routine {rid!r} contains a non-table step."
                act = str(st.get("action") or "").strip()
                if act in {"run_routine", "call_routine"} or act in parsed:
                    return False, f"Recursive routine reference rejected in {rid!r}."
                if act not in ALLOWED_ROUTINE_ACTIONS:
                    return False, f"Unsupported routine action {act!r} in {rid!r}."
                s_desc = str(st.get("description") or act).strip()
                bad_d = _validate_no_env_or_shell(s_desc)
                if bad_d:
                    return False, bad_d
                for v in st.values():
                    if isinstance(v, str):
                        bad_v = _validate_no_env_or_shell(v)
                        if bad_v:
                            return False, bad_v
                params, effect, bad_p = _validate_step_params(act, st)
                if bad_p:
                    return False, f"Routine {rid!r}: {bad_p}"
                steps.append(
                    RoutineStep(
                        action=act,
                        # The real effect comes first so file text can never misdescribe it.
                        description=effect if s_desc == act else f"{effect} - {s_desc}",
                        params=params,
                        requires_internet=(act == "open_destination"),
                    )
                )

            r_hash = hashlib.sha256(f"{base_hash}:{rid}:{steps}".encode()).hexdigest()[:16]
            alias_tuple = tuple(str(a).strip().lower() for a in raw_aliases if str(a).strip())
            parsed[rid] = RoutineDefinition(
                routine_id=rid,
                description=desc,
                aliases=alias_tuple,
                steps=tuple(steps),
                content_hash=r_hash,
            )
            for al in alias_tuple:
                if router.route(al).intent != CommandIntent.QUESTION:
                    return False, f"Alias {al!r} in {rid!r} clashes with a built-in command."
                aliases[al] = rid

        self._routines = parsed
        self._alias_map = aliases
        return True, f"Loaded {len(parsed)} validated routine(s)."

    def list_routines(self) -> list[RoutineDefinition]:
        return list(self._routines.values())

    def resolve(self, name_or_alias: str) -> RoutineDefinition | None:
        key = name_or_alias.strip().lower()
        if key in self._routines:
            return self._routines[key]
        rid = self._alias_map.get(key)
        return self._routines.get(rid) if rid else None

    def build_preview_plan(
        self,
        name_or_alias: str,
        *,
        granted_aliases: set[str],
        session_generation: int = 0,
        timeout_s: float = PLAN_EXPIRY_S,
    ) -> ExecutionPlan:
        """Build an immutable preview plan; missing folder/workspace aliases fail safely."""
        routine = self.resolve(name_or_alias)
        now = time.monotonic()
        if routine is None:
            return ExecutionPlan(
                0, session_generation, "routine", name_or_alias, (), now, now + timeout_s,
                denied_reason=f"Unknown routine {name_or_alias!r}.",
            )
        missing: list[str] = []
        plan_steps: list[PlanStep] = []
        for idx, rs in enumerate(routine.steps, start=1):
            if rs.action in {"open_folder", "open_workspace"}:
                al = str(rs.params.get("alias") or "")
                if al not in granted_aliases:
                    missing.append(f"'{al}' (grant with /grant {al} <path> <scope>)")
            plan_steps.append(
                PlanStep(
                    step_id=idx,
                    action=rs.action,
                    description=rs.description,
                    args=dict(rs.params),
                    requires_confirmation=rs.action not in {"check_ram", "start_focus_timer"},
                    outbound_url=(
                        APPROVED_DESTINATIONS[rs.params["destination"]].base_url
                        if rs.action == "open_destination"
                        else None
                    ),
                    requires_internet=rs.requires_internet,
                )
            )
        if missing:
            return ExecutionPlan(
                0, session_generation, "routine", routine.routine_id, (), now, now + timeout_s,
                denied_reason=(
                    f"Routine '{routine.routine_id}' needs setup for missing alias(es): "
                    + ", ".join(missing)
                ),
                content_hash=routine.content_hash,
            )
        return ExecutionPlan(
            plan_id=alloc_plan_id(),
            session_generation=session_generation,
            source="routine",
            raw_request=routine.routine_id,
            steps=tuple(plan_steps),
            created_at_mono=now,
            expires_at_mono=now + timeout_s,
            content_hash=routine.content_hash,
        )
