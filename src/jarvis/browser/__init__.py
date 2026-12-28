"""Phase 6.1B controlled browser destination registry and page backends."""

from jarvis.browser.page_backend import (
    OfflineFixturePageBackend,
    PageActionResult,
    PageBackendProtocol,
    PageSnapshot,
    PlaywrightPageBackend,
    is_playwright_installed,
)
from jarvis.browser.registry import (
    APPROVED_DESTINATIONS,
    DestinationSpec,
    build_search_url,
    validate_approved_url,
)

__all__ = [
    "APPROVED_DESTINATIONS",
    "DestinationSpec",
    "OfflineFixturePageBackend",
    "PageActionResult",
    "PageBackendProtocol",
    "PageSnapshot",
    "PlaywrightPageBackend",
    "build_search_url",
    "is_playwright_installed",
    "validate_approved_url",
]
