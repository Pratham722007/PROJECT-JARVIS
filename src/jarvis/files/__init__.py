"""Phase 6.2 explicitly-scoped local file and folder skills (deny-by-default)."""

from jarvis.files.sandbox import (
    FileScope,
    RootGrant,
    ScopedFileSandbox,
    is_reserved_windows_name,
    validate_leaf_name,
)
from jarvis.files.service import (
    FileMatch,
    FileOpResult,
    JournalEntry,
    MovePlanItem,
    OperationJournal,
    ScopedFileService,
)

__all__ = [
    "FileMatch",
    "FileOpResult",
    "FileScope",
    "JournalEntry",
    "MovePlanItem",
    "OperationJournal",
    "RootGrant",
    "ScopedFileSandbox",
    "ScopedFileService",
    "is_reserved_windows_name",
    "validate_leaf_name",
]
