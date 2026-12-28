"""Bounded, reversible local file & folder operations over ScopedFileSandbox.

Guarantees:
- Never deletes, overwrites, executes files, or crosses approved root boundaries.
- Metadata searches never read file contents.
- Traversal enforces max depth, max files scanned, max results, and elapsed time.
- Organization defaults to dry-run preview; moves require no-clobber checks.
- Bounded session-only OperationJournal supports identity-verified undo.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from jarvis.files.sandbox import (
    FileScope,
    ScopedFileSandbox,
    is_excluded_name,
    is_hidden_or_system,
    is_offline_placeholder,
    is_reparse_or_symlink,
    validate_leaf_name,
)

MAX_TRAVERSAL_DEPTH = 6
MAX_SCANNED_ENTRIES = 2000
MAX_RESULTS = 50
MAX_BATCH_MOVES = 25
MAX_SCAN_SECONDS = 5.0
MAX_JOURNAL_ENTRIES = 50


@dataclass(frozen=True)
class FileMatch:
    alias: str
    relative_path: str
    size_bytes: int
    modified_iso: str
    is_dir: bool


@dataclass(frozen=True)
class MovePlanItem:
    src_rel: str
    dst_rel: str
    reason: str
    conflict: bool = False


@dataclass(frozen=True)
class JournalEntry:
    op_id: int
    kind: str  # create_folder | rename | move | create_note
    alias: str
    src_rel: str
    dst_rel: str
    src_dev: int
    src_ino: int


@dataclass(frozen=True)
class FileOpResult:
    ok: bool
    status: str  # VERIFIED | SIMULATED | DENIED | FAILED | PARTIAL
    message: str
    matches: tuple[FileMatch, ...] = ()
    move_plan: tuple[MovePlanItem, ...] = ()
    skipped_count: int = 0
    truncated: bool = False
    journal_id: int | None = None
    data: dict[str, object] = field(default_factory=dict)


class OperationJournal:
    """Bounded volatile undo log for JARVIS-performed moves/renames only."""

    def __init__(self, max_entries: int = MAX_JOURNAL_ENTRIES) -> None:
        self._max = max(1, max_entries)
        self._next_id = 1
        self._entries: list[JournalEntry] = []

    def record(
        self, *, kind: str, alias: str, src_rel: str, dst_rel: str, target_path: Path
    ) -> int:
        st = os.lstat(target_path)
        op_id = self._next_id
        self._next_id += 1
        self._entries.append(
            JournalEntry(
                op_id=op_id, kind=kind, alias=alias, src_rel=src_rel, dst_rel=dst_rel,
                src_dev=int(st.st_dev), src_ino=int(st.st_ino),
            )
        )
        if len(self._entries) > self._max:
            self._entries.pop(0)
        return op_id

    def get(self, op_id: int) -> JournalEntry | None:
        for entry in self._entries:
            if entry.op_id == op_id:
                return entry
        return None

    def remove(self, op_id: int) -> None:
        self._entries = [e for e in self._entries if e.op_id != op_id]

    def list_entries(self) -> list[JournalEntry]:
        return list(self._entries)

    def clear(self) -> None:
        self._entries.clear()


class ScopedFileService:
    """Safe metadata search and no-clobber mutations inside explicitly granted roots."""

    def __init__(
        self,
        sandbox: ScopedFileSandbox | None = None,
        journal: OperationJournal | None = None,
    ) -> None:
        self.sandbox = sandbox or ScopedFileSandbox()
        self.journal = journal or OperationJournal()

    def _walk_bounded(
        self,
        alias: str,
        *,
        max_depth: int = MAX_TRAVERSAL_DEPTH,
        max_entries: int = MAX_SCANNED_ENTRIES,
        max_seconds: float = MAX_SCAN_SECONDS,
    ) -> tuple[list[tuple[Path, str, os.stat_result]], int, bool, str]:
        root, _, err = self.sandbox.resolve_scoped(
            alias, "", required_scope=FileScope.LIST_ONLY, must_exist=True
        )
        if root is None:
            return [], 0, False, err

        deadline = time.monotonic() + max_seconds
        collected: list[tuple[Path, str, os.stat_result]] = []
        skipped = 0
        truncated = False
        stack: list[tuple[Path, int]] = [(root, 0)]

        while stack:
            if time.monotonic() > deadline or len(collected) >= max_entries:
                truncated = True
                break
            cur_dir, depth = stack.pop()
            try:
                with os.scandir(cur_dir) as it:
                    for entry in it:
                        if time.monotonic() > deadline or len(collected) >= max_entries:
                            truncated = True
                            break
                        ep = Path(entry.path)
                        if is_hidden_or_system(ep) or is_reparse_or_symlink(ep):
                            skipped += 1
                            continue
                        if is_offline_placeholder(ep):
                            skipped += 1
                            continue
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            skipped += 1
                            continue
                        rel = str(ep.relative_to(root))
                        collected.append((ep, rel, st))
                        if entry.is_dir(follow_symlinks=False) and depth < max_depth:
                            stack.append((ep, depth + 1))
            except OSError:
                skipped += 1
        return collected, skipped, truncated, ""

    def find_by_name(
        self, alias: str, query: str, *, max_results: int = MAX_RESULTS
    ) -> FileOpResult:
        q = query.strip().lower()
        if not q:
            return FileOpResult(False, "DENIED", "Search query cannot be empty.")
        items, skipped, trunc, err = self._walk_bounded(alias)
        if err:
            return FileOpResult(False, "DENIED", err)
        matches = [
            FileMatch(
                alias=alias,
                relative_path=rel,
                size_bytes=int(st.st_size),
                modified_iso=datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(
                    timespec="seconds"
                ),
                is_dir=ep.is_dir(),
            )
            for ep, rel, st in items
            if q in ep.name.lower()
        ]
        matches.sort(key=lambda m: m.relative_path.lower())
        limited = tuple(matches[:max_results])
        trunc = trunc or len(matches) > max_results
        return FileOpResult(
            True, "PARTIAL" if (trunc or skipped) else "VERIFIED",
            f"Found {len(limited)} match(es) for {query!r} in '{alias}'"
            + (" (partial/truncated)." if (trunc or skipped) else "."),
            matches=limited, skipped_count=skipped, truncated=trunc,
        )

    def find_by_modified_window(
        self, alias: str, *, extension: str = "", days: int = 7, max_results: int = MAX_RESULTS
    ) -> FileOpResult:
        ext = extension.strip().lower()
        if ext and not ext.startswith("."):
            ext = "." + ext
        cutoff = (datetime.now().astimezone() - timedelta(days=max(1, days))).timestamp()
        items, skipped, trunc, err = self._walk_bounded(alias)
        if err:
            return FileOpResult(False, "DENIED", err)
        matches = [
            FileMatch(
                alias=alias, relative_path=rel, size_bytes=int(st.st_size),
                modified_iso=datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(
                    timespec="seconds"
                ),
                is_dir=False,
            )
            for ep, rel, st in items
            if ep.is_file()
            and st.st_mtime >= cutoff
            and (not ext or ep.suffix.lower() == ext)
        ]
        matches.sort(key=lambda m: m.modified_iso, reverse=True)
        limited = tuple(matches[:max_results])
        return FileOpResult(
            True, "PARTIAL" if (trunc or skipped) else "VERIFIED",
            f"Found {len(limited)} file(s) modified in the last {days} day(s) in '{alias}' "
            "(local modified time, not download time).",
            matches=limited, skipped_count=skipped, truncated=(trunc or len(matches) > max_results),
        )

    def largest_files(self, alias: str, *, limit: int = 5) -> FileOpResult:
        items, skipped, trunc, err = self._walk_bounded(alias)
        if err:
            return FileOpResult(False, "DENIED", err)
        files = [
            FileMatch(
                alias=alias, relative_path=rel, size_bytes=int(st.st_size),
                modified_iso=datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(
                    timespec="seconds"
                ),
                is_dir=False,
            )
            for ep, rel, st in items
            if ep.is_file()
        ]
        files.sort(key=lambda m: (-m.size_bytes, m.relative_path.lower()))
        top = tuple(files[: max(1, min(limit, MAX_RESULTS))])
        return FileOpResult(
            True, "PARTIAL" if (trunc or skipped) else "VERIFIED",
            f"Top {len(top)} largest file(s) in '{alias}'.",
            matches=top, skipped_count=skipped, truncated=trunc,
        )

    def create_folder(self, alias: str, parent_rel: str, folder_name: str) -> FileOpResult:
        ok_name, name_err = validate_leaf_name(folder_name)
        if not ok_name:
            return FileOpResult(False, "DENIED", name_err)
        if is_excluded_name(folder_name):
            return FileOpResult(False, "DENIED", "That name is reserved for sensitive files.")
        parent, _, err = self.sandbox.resolve_scoped(
            alias, parent_rel, required_scope=FileScope.WRITE, must_exist=True
        )
        if parent is None:
            return FileOpResult(False, "DENIED", err)
        dest = parent / folder_name
        if dest.exists() or dest.is_symlink():
            return FileOpResult(False, "DENIED", f"Collision: '{folder_name}' already exists.")
        try:
            dest.mkdir(exist_ok=False)
        except OSError as exc:
            return FileOpResult(False, "FAILED", f"Could not create folder: {exc}")
        rel_dst = str(Path(parent_rel) / folder_name) if parent_rel else folder_name
        jid = self.journal.record(
            kind="create_folder", alias=alias, src_rel="", dst_rel=rel_dst, target_path=dest
        )
        return FileOpResult(
            True, "VERIFIED", f"Created folder '{rel_dst}' in '{alias}'.", journal_id=jid
        )

    def create_note_file(
        self, alias: str, parent_rel: str, filename: str, content: str
    ) -> FileOpResult:
        """Create a non-overwriting UTF-8 .txt note (literal text only, never executed)."""
        leaf = filename if filename.lower().endswith(".txt") else f"{filename}.txt"
        ok_name, name_err = validate_leaf_name(leaf)
        if not ok_name:
            return FileOpResult(False, "DENIED", name_err)
        parent, _, err = self.sandbox.resolve_scoped(
            alias, parent_rel, required_scope=FileScope.WRITE, must_exist=True
        )
        if parent is None:
            return FileOpResult(False, "DENIED", err)
        dest = parent / leaf
        if dest.exists() or dest.is_symlink():
            return FileOpResult(False, "DENIED", f"Collision: '{leaf}' already exists.")
        try:
            with dest.open("x", encoding="utf-8") as fh:
                fh.write(content)
        except OSError as exc:
            return FileOpResult(False, "FAILED", f"Could not create note file: {exc}")
        rel_dst = str(Path(parent_rel) / leaf) if parent_rel else leaf
        jid = self.journal.record(
            kind="create_note", alias=alias, src_rel="", dst_rel=rel_dst, target_path=dest
        )
        return FileOpResult(
            True, "VERIFIED", f"Saved literal UTF-8 note '{rel_dst}' in '{alias}'.", journal_id=jid
        )

    def rename_file(
        self, alias: str, src_rel: str, new_name: str, *, allow_ext_change: bool = False
    ) -> FileOpResult:
        if not src_rel.strip() or src_rel.strip() == ".":
            return FileOpResult(False, "DENIED", "The granted root itself cannot be changed.")
        ok_name, name_err = validate_leaf_name(new_name)
        if not ok_name:
            return FileOpResult(False, "DENIED", name_err)
        if is_excluded_name(new_name):
            return FileOpResult(False, "DENIED", "That name is reserved for sensitive files.")
        src, _, err = self.sandbox.resolve_scoped(
            alias, src_rel, required_scope=FileScope.WRITE, must_exist=True
        )
        if src is None:
            return FileOpResult(False, "DENIED", err)
        if src.is_file() and not allow_ext_change:
            if Path(new_name).suffix.lower() == "" and src.suffix:
                new_name = new_name + src.suffix
            elif Path(new_name).suffix.lower() != src.suffix.lower():
                return FileOpResult(
                    False, "DENIED",
                    f"Extension change ({src.suffix} -> {Path(new_name).suffix}) requires "
                    "explicit approval.",
                )
        dst = src.parent / new_name
        if dst.exists() or dst.is_symlink():
            return FileOpResult(False, "DENIED", f"Collision: '{new_name}' already exists.")
        try:
            os.rename(src, dst)
        except OSError as exc:
            return FileOpResult(False, "FAILED", f"Rename failed: {exc}")
        root = self.sandbox.get_grant(alias).root_path  # type: ignore[union-attr]
        dst_rel = str(dst.relative_to(root))
        jid = self.journal.record(
            kind="rename", alias=alias, src_rel=src_rel, dst_rel=dst_rel, target_path=dst
        )
        return FileOpResult(
            True, "VERIFIED", f"Renamed '{src_rel}' -> '{dst_rel}'.", journal_id=jid
        )

    def preview_organize_by_extension(
        self, alias: str, subdir_rel: str = "", *, max_items: int = MAX_BATCH_MOVES
    ) -> FileOpResult:
        """Deterministic non-recursive organize-by-extension dry-run preview."""
        folder, grant, err = self.sandbox.resolve_scoped(
            alias, subdir_rel, required_scope=FileScope.LIST_ONLY, must_exist=True
        )
        if folder is None or grant is None:
            return FileOpResult(False, "DENIED", err)
        if not folder.is_dir():
            return FileOpResult(False, "DENIED", "Target must be a directory.")

        plan: list[MovePlanItem] = []
        skipped = 0
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
        except OSError as exc:
            return FileOpResult(False, "FAILED", f"Cannot list directory: {exc}")

        for entry in entries:
            if len(plan) >= max_items:
                break
            ep = Path(entry.path)
            if not entry.is_file(follow_symlinks=False):
                continue
            if is_hidden_or_system(ep) or is_reparse_or_symlink(ep) or is_offline_placeholder(ep):
                skipped += 1
                continue
            ext = ep.suffix.lower().lstrip(".") or "no_extension"
            bucket = f"{ext}_files"
            dst = folder / bucket / ep.name
            src_rel = str(ep.relative_to(grant.root_path))
            dst_rel = str(dst.relative_to(grant.root_path))
            plan.append(
                MovePlanItem(
                    src_rel=src_rel, dst_rel=dst_rel,
                    reason=f"Group .{ext} file into {bucket}/",
                    conflict=dst.exists(),
                )
            )
        return FileOpResult(
            True, "SIMULATED",
            f"Dry-run preview: {len(plan)} move(s) planned in '{alias}' "
            f"(no files moved; {skipped} skipped).",
            move_plan=tuple(plan), skipped_count=skipped,
        )

    def apply_move(self, alias: str, src_rel: str, dst_rel: str) -> FileOpResult:
        """Apply ONE approved no-clobber move within the same approved root."""
        if not src_rel.strip() or src_rel.strip() == ".":
            return FileOpResult(False, "DENIED", "The granted root itself cannot be changed.")
        src, _, err_s = self.sandbox.resolve_scoped(
            alias, src_rel, required_scope=FileScope.WRITE, must_exist=True
        )
        if src is None:
            return FileOpResult(False, "DENIED", err_s)
        dst, _, err_d = self.sandbox.resolve_scoped(
            alias, dst_rel, required_scope=FileScope.WRITE, must_exist=False
        )
        if dst is None:
            return FileOpResult(False, "DENIED", err_d)
        if dst.exists() or dst.is_symlink():
            return FileOpResult(False, "DENIED", f"Collision: '{dst_rel}' already exists.")
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.rename(src, dst)
        except OSError as exc:
            return FileOpResult(False, "FAILED", f"Move failed: {exc}")
        jid = self.journal.record(
            kind="move", alias=alias, src_rel=src_rel, dst_rel=dst_rel, target_path=dst
        )
        return FileOpResult(True, "VERIFIED", f"Moved '{src_rel}' -> '{dst_rel}'.", journal_id=jid)

    def undo_entry(self, op_id: int) -> FileOpResult:
        """Undo one journaled rename/move ONLY if identity matches and destination is free."""
        entry = self.journal.get(op_id)
        if entry is None:
            return FileOpResult(False, "DENIED", f"No journal entry #{op_id} in this session.")
        if entry.kind not in {"rename", "move"}:
            return FileOpResult(
                False, "DENIED",
                f"Undo for '{entry.kind}' is disabled (no file/folder deletion in Phase 6).",
            )
        cur, _, err_c = self.sandbox.resolve_scoped(
            entry.alias, entry.dst_rel, required_scope=FileScope.WRITE, must_exist=True
        )
        if cur is None:
            return FileOpResult(False, "DENIED", err_c)
        orig, _, err_o = self.sandbox.resolve_scoped(
            entry.alias, entry.src_rel, required_scope=FileScope.WRITE, must_exist=False
        )
        if orig is None:
            return FileOpResult(False, "DENIED", err_o)
        if orig.exists() or orig.is_symlink():
            return FileOpResult(False, "DENIED", f"Undo conflict: '{entry.src_rel}' exists.")
        try:
            st = os.lstat(cur)
            if int(st.st_dev) != entry.src_dev or int(st.st_ino) != entry.src_ino:
                return FileOpResult(
                    False, "FAILED", "File identity changed since operation; undo refused."
                )
            os.rename(cur, orig)
        except OSError as exc:
            return FileOpResult(False, "FAILED", f"Undo failed: {exc}")
        self.journal.remove(op_id)
        return FileOpResult(
            True, "VERIFIED", f"Undid #{op_id}: restored '{entry.src_rel}'."
        )
