"""Declarative local capability registry for Phase 6.3 application skills."""

from __future__ import annotations

from dataclasses import dataclass

from jarvis.automation.launcher import resolve_editor
from jarvis.browser.page_backend import PlaywrightPageBackend
from jarvis.skills.summarizer import is_pypdf_installed


@dataclass(frozen=True)
class SkillCapability:
    skill_id: str
    display_name: str
    accepted_args: tuple[str, ...]
    required_permission: str
    available: bool
    preconditions: str
    side_effects: str
    verification_method: str
    fallback_behavior: str
    timeout_s: float = 15.0


def _build_capabilities() -> dict[str, SkillCapability]:
    page_ready = PlaywrightPageBackend().available
    pdf = is_pypdf_installed()
    return {
        "explorer": SkillCapability(
            skill_id="explorer",
            display_name="File Explorer",
            accepted_args=("alias", "relative_path"),
            required_permission="approved_root + confirmation",
            available=True,
            preconditions="Explicit root grant exists",
            side_effects="Opens Explorer window at approved folder",
            verification_method="Process launch + honest unverified-path fallback",
            fallback_behavior="Show metadata list in CLI",
        ),
        "chrome_edge_tabs": SkillCapability(
            skill_id="chrome_edge_tabs",
            display_name="Chrome / Edge Tabs (UIA)",
            accepted_args=("window_target", "tab_index"),
            required_permission="/control on + /confirm <id>",
            available=True,
            preconditions="Pinned Chrome/Edge window, single unambiguous tab strip",
            side_effects="Focuses pinned browser and switches/creates tab",
            verification_method="UIA TabItem selection & count polling",
            fallback_behavior="Simulation-only preview",
        ),
        "controlled_page": SkillCapability(
            skill_id="controlled_page",
            display_name="Controlled Page Session (Playwright)",
            accepted_args=("url_or_fixture", "query", "phrase"),
            required_permission="approved destination + /confirm <id>",
            available=page_ready,
            preconditions="Playwright plus installed Chrome/Edge; temporary profile",
            side_effects="Outbound HTTPS request for online destinations",
            verification_method="Origin, title, scroll & phrase count checks",
            fallback_behavior="Reports UNSUPPORTED; normal Chrome/Edge steps still work",
        ),
        "notepad_note": SkillCapability(
            skill_id="notepad_note",
            display_name="Notepad Safe UTF-8 Note",
            accepted_args=("alias", "filename", "literal_text"),
            required_permission="WRITE root grant + /confirm <id>",
            available=True,
            preconditions="No existing file collision; never injects into arbitrary window",
            side_effects="Creates UTF-8 .txt note and opens exact file",
            verification_method="File created no-clobber + Notepad launch",
            fallback_behavior="Keep note text previewed only",
        ),
        "pdf_text": SkillCapability(
            skill_id="pdf_text",
            display_name="Local Document Reader & Summarizer",
            accepted_args=("alias", "relative_path", "max_pages"),
            required_permission="READ_CONTENT root grant",
            available=True,  # .txt/.md/.html always ready; PDF uses optional pypdf
            preconditions="Bounded size/bytes/pages; Qwen >= 4.00 GiB for AI summary",
            side_effects="None (read-only; tool dispatch disabled)",
            verification_method="Char/page counts & explicit truncation flag",
            fallback_behavior=(
                "Plain text ready; PDF extraction "
                + ("ready (pypdf)" if pdf else "optional (install pypdf)")
            ),
        ),
        "editor_workspace": SkillCapability(
            skill_id="editor_workspace",
            display_name="VS Code / Antigravity Workspace",
            accepted_args=("alias", "editor"),
            required_permission="approved root + /confirm <id>",
            available=resolve_editor() is not None,
            preconditions="Approved trusted folder; no tasks/extensions/trust changes",
            side_effects="Launches editor with explicit workspace path",
            verification_method="Launch requested; workspace load reported honestly",
            fallback_behavior="Report unsupported if editor executable unavailable",
        ),
        "media_playback": SkillCapability(
            skill_id="media_playback",
            display_name="Spotify / YouTube Playback",
            accepted_args=("session", "action"),
            required_permission="explicit session + /confirm <id>",
            available=False,  # No blind global play/pause toggles permitted!
            preconditions="Explicitly identified existing media session",
            side_effects="Play/pause only on bound session (no autoplay)",
            verification_method="Session playback state readback",
            fallback_behavior="Honest UNSUPPORTED (never sends blind global media keys)",
        ),
    }


APP_CAPABILITIES: dict[str, SkillCapability] = _build_capabilities()


def list_capabilities() -> list[SkillCapability]:
    """Return freshly inspected capability statuses without importing heavy backends."""
    return list(_build_capabilities().values())
