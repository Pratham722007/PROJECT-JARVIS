"""Deny-by-default Windows-safe file root grant manager and containment checker.

Safety invariants:
- Default grant set is EMPTY (zero personal roots, drives, home, repo, or Downloads).
- Component-aware containment via normalized `os.path.commonpath` (never raw prefix).
- Rejects `..` traversal, drive-relative paths, UNC/device paths (`\\\\?\\`, `\\\\.\\`),
  alternate data streams (`:`), reserved DOS device names, trailing dots/spaces,
  symlinks/junctions/reparse points, hidden/system/`.git`/`.venv`/credential files.
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

_RESERVED_WIN_NAMES: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

_EXCLUDED_DIR_NAMES: frozenset[str] = frozenset(
    {".git", ".venv", "venv", "node_modules", "__pycache__", ".ssh", ".gnupg", ".aws"}
)

_EXCLUDED_FILE_NAMES: frozenset[str] = frozenset(
    {".env", "credentials.json", "id_rsa", "id_ed25519", "cookies", "login data"}
)

_DRIVE_RELATIVE_RE = re.compile(r"^[a-zA-Z]:(?![\\/])")
_INVALID_LEAF_CHARS = frozenset('<>:"/\\|?*\x00')


class FileScope(StrEnum):
    LIST_ONLY = "list_only"
    READ_CONTENT = "read_content"
    WRITE = "write"


_SCOPE_RANK: dict[FileScope, int] = {
    FileScope.LIST_ONLY: 1,
    FileScope.READ_CONTENT: 2,
    FileScope.WRITE: 3,
}


@dataclass(frozen=True)
class RootGrant:
    alias: str
    root_path: Path
    scope: FileScope
    session_only: bool = True


def is_reserved_windows_name(name: str) -> bool:
    stem = name.split(".", 1)[0].strip().upper()
    return stem in _RESERVED_WIN_NAMES


def validate_leaf_name(name: str) -> tuple[bool, str]:
    """Validate a single file/folder leaf name under strict Windows rules."""
    if not isinstance(name, str) or not name:
        return False, "Name cannot be empty."
    if name in {".", ".."}:
        return False, "Relative traversal names are not allowed."
    if name.endswith((".", " ")):
        return False, "Trailing dots or spaces are not permitted on Windows."
    if any(ch in _INVALID_LEAF_CHARS for ch in name):
        return False, "Name contains disallowed path, separator, or stream characters."
    if is_reserved_windows_name(name):
        return False, f"Reserved Windows device name {name!r} is rejected."
    return True, ""


def is_reparse_or_symlink(path: Path) -> bool:
    """Detect symlinks, NTFS junctions, and reparse points without following links."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(file_attrs & reparse_flag)


def is_offline_placeholder(path: Path) -> bool:
    """Skip cloud online-only placeholders that could trigger unexpected downloads."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    offline_flag = getattr(stat, "FILE_ATTRIBUTE_OFFLINE", 0x1000)
    recall_flag = 0x00400000  # FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
    return bool(attrs & (offline_flag | recall_flag))


def is_excluded_name(name: str) -> bool:
    low = name.lower()
    return (
        low in _EXCLUDED_DIR_NAMES or low in _EXCLUDED_FILE_NAMES or low.startswith(".env.")
    )


def is_hidden_or_system(path: Path) -> bool:
    if is_excluded_name(path.name):
        return True
    try:
        st = os.lstat(path)
        attrs = getattr(st, "st_file_attributes", 0)
        hidden_flag = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0x2)
        system_flag = getattr(stat, "FILE_ATTRIBUTE_SYSTEM", 0x4)
        return bool(attrs & (hidden_flag | system_flag))
    except OSError:
        return False


def _has_unsafe_raw_syntax(raw: str) -> str | None:
    if not raw or not raw.strip():
        return "Path cannot be empty."
    if "\x00" in raw:
        return "Path contains NUL byte."
    if raw.startswith(("\\\\", "//")):
        return "UNC and Windows device paths are rejected."
    if _DRIVE_RELATIVE_RE.match(raw):
        return "Ambiguous drive-relative paths are rejected."
    # Check alternate data streams (colon outside drive prefix).
    rest = raw[2:] if len(raw) >= 2 and raw[1] == ":" else raw
    if ":" in rest:
        return "Alternate data streams (':') are rejected."
    parts = re.split(r"[\\/]", raw)
    if ".." in parts:
        return "Parent directory traversal ('..') is rejected."
    return None


def _is_within_root(candidate: Path, root: Path) -> bool:
    try:
        c_norm = os.path.normcase(str(candidate))
        r_norm = os.path.normcase(str(root))
        return os.path.commonpath([c_norm, r_norm]) == r_norm
    except ValueError:
        return False


class ScopedFileSandbox:
    """Session-scoped registry of explicitly granted local directory roots."""

    def __init__(self) -> None:
        self._grants: dict[str, RootGrant] = {}

    def list_grants(self) -> list[RootGrant]:
        return list(self._grants.values())

    def grant(
        self, alias: str, root_path: Path | str, scope: FileScope
    ) -> tuple[bool, str]:
        clean_alias = alias.strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{1,32}", clean_alias):
            return False, "Alias must be 1-32 lowercase letters, digits, '_' or '-'."
        raw = str(root_path)
        bad = _has_unsafe_raw_syntax(raw)
        if bad:
            return False, bad
        p = Path(raw)
        if not p.is_absolute():
            return False, "Root grant must use an absolute directory path."
        if not os.path.lexists(p):
            return False, "That folder does not exist. Create it first or check the spelling."
        if is_reparse_or_symlink(p):
            return False, "Refusing to grant a symlink or reparse-point root."
        resolved = p.resolve()
        if not resolved.is_dir():
            return False, "Granted root must be an existing directory."
        # Refuse granting an entire drive root (e.g. C:\ or D:\).
        if resolved == resolved.parent:
            return False, "Refusing to grant an entire drive root."
        if any(is_excluded_name(part) for part in resolved.parts) or is_hidden_or_system(resolved):
            return False, "Refusing to grant a hidden, system, or sensitive folder."
        self._grants[clean_alias] = RootGrant(
            alias=clean_alias, root_path=resolved, scope=scope, session_only=True
        )
        return True, (
            f"Granted session-only root '{clean_alias}' "
            f"(scope={scope.value}, path={resolved.name})."
        )

    def revoke(self, alias: str) -> tuple[bool, str]:
        key = alias.strip().lower()
        if key not in self._grants:
            return False, f"No active root grant named '{key}'."
        del self._grants[key]
        return True, f"Revoked root grant '{key}'."

    def revoke_all(self) -> None:
        self._grants.clear()

    def get_grant(self, alias: str) -> RootGrant | None:
        return self._grants.get(alias.strip().lower())

    def resolve_scoped(
        self,
        alias: str,
        relative_path: str = "",
        *,
        required_scope: FileScope = FileScope.LIST_ONLY,
        must_exist: bool = True,
    ) -> tuple[Path | None, RootGrant | None, str]:
        grant = self.get_grant(alias)
        if grant is None:
            return None, None, (
                f"Root alias '{alias}' is not granted. Approve a folder first: "
                f"/grant {alias} <full folder path> <list_only|read_content|write>"
            )
        if _SCOPE_RANK[grant.scope] < _SCOPE_RANK[required_scope]:
            return (
                None,
                grant,
                f"Root '{alias}' has scope '{grant.scope.value}', "
                f"which does not permit '{required_scope.value}'.",
            )
        if not relative_path or relative_path == ".":
            if is_reparse_or_symlink(grant.root_path):
                return None, grant, "Granted root became a symlink/reparse point."
            return grant.root_path, grant, ""

        bad = _has_unsafe_raw_syntax(relative_path)
        if bad:
            return None, grant, bad
        rel = Path(relative_path)
        if rel.is_absolute():
            return None, grant, "Target path must be relative to the granted root alias."
        for part in rel.parts:
            ok_leaf, leaf_err = validate_leaf_name(part)
            if not ok_leaf:
                return None, grant, leaf_err

        joined = grant.root_path / rel
        # Check every existing ancestor component for reparse points before resolving.
        cur = grant.root_path
        for part in rel.parts:
            cur = cur / part
            if cur.exists() or cur.is_symlink():
                if is_reparse_or_symlink(cur):
                    return None, grant, "Symlink/junction/reparse-point traversal rejected."
                if is_hidden_or_system(cur):
                    return None, grant, "Hidden, system, or sensitive files are excluded."
            elif is_excluded_name(part):
                return None, grant, "Hidden, system, or sensitive files are excluded."
        resolved = joined.resolve()
        if not _is_within_root(resolved, grant.root_path):
            return None, grant, "Path escapes the approved root directory."
        if must_exist and not resolved.exists():
            return None, grant, "Target path does not exist."
        if resolved.exists() and is_hidden_or_system(resolved):
            return None, grant, "Hidden, system, or sensitive files are excluded."
        return resolved, grant, ""
