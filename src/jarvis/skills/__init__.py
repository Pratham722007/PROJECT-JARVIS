"""Phase 6.3 application capability registry and bounded local document summarizer."""

from jarvis.skills.registry import APP_CAPABILITIES, SkillCapability, list_capabilities
from jarvis.skills.summarizer import (
    DocumentExtract,
    SummaryResult,
    extract_document_text,
    is_pypdf_installed,
    summarize_document_local,
)

__all__ = [
    "APP_CAPABILITIES",
    "DocumentExtract",
    "SkillCapability",
    "SummaryResult",
    "extract_document_text",
    "is_pypdf_installed",
    "list_capabilities",
    "summarize_document_local",
]
