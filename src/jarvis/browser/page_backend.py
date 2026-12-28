"""Isolated page backends: offline HTML fixture backend + optional lazy Playwright adapter.

Safety invariants:
- `OfflineFixturePageBackend` serves ONLY files strictly inside the configured fixture root
  and never makes network requests or executes scripts/embedded page instructions.
- `PlaywrightPageBackend` stays completely optional (`playwright` is NOT imported at startup),
  never attaches CDP to the user's normal browser, and never reads cookies/credentials.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

from jarvis.automation.catalog import resolve_trusted_executable
from jarvis.browser.registry import MAX_URL_LENGTH, validate_approved_url

MAX_EXTRACTED_CHARS = 8000
MAX_SCROLL_STEP_LINES = 5


def is_playwright_installed() -> bool:
    """Lazy check without importing playwright."""
    return importlib.util.find_spec("playwright") is not None


@dataclass(frozen=True)
class PageSnapshot:
    origin: str
    title: str
    text_lines: tuple[str, ...]
    scroll_offset: int
    total_lines: int
    truncated: bool = False
    is_offline_fixture: bool = False


@dataclass(frozen=True)
class PageActionResult:
    ok: bool
    status: str  # VERIFIED | ALREADY_SATISFIED | FAILED | UNSUPPORTED | DENIED
    message: str
    data: dict[str, object] = field(default_factory=dict)


class PageBackendProtocol(Protocol):
    backend_name: str

    def navigate(self, target: str) -> PageActionResult: ...
    def go_back(self) -> PageActionResult: ...
    def go_forward(self) -> PageActionResult: ...
    def refresh(self) -> PageActionResult: ...
    def scroll(self, direction: str) -> PageActionResult: ...
    def find_phrase(self, phrase: str) -> PageActionResult: ...
    def extract_text(self, *, max_chars: int = MAX_EXTRACTED_CHARS) -> PageSnapshot | None: ...


class _ReadableTextExtractor(HTMLParser):
    """Minimal stdlib HTML text extractor (ignores script/style; never executes JS)."""

    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self._in_title = False
        self.title = ""
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if low in {"script", "style"}:
            self._skip += 1
        elif low == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in {"script", "style"} and self._skip > 0:
            self._skip -= 1
        elif low == "title":
            self._in_title = False
        elif low in {"p", "h1", "h2", "h3", "li", "article", "br", "div", "a"}:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip > 0:
            return
        if self._in_title:
            self.title += data
            return
        cleaned = " ".join(data.split())
        if cleaned:
            self._chunks.append(cleaned + " ")


def parse_html_readable(html: str) -> tuple[str, tuple[str, ...]]:
    parser = _ReadableTextExtractor()
    parser.feed(html)
    lines = tuple(
        line.strip() for line in "".join(parser._chunks).splitlines() if line.strip()
    )
    return parser.title.strip(), lines


class OfflineFixturePageBackend:
    """Zero-network deterministic page backend restricted strictly to `fixture_root`."""

    backend_name = "offline_fixture"

    def __init__(self, fixture_root: Path) -> None:
        self._root = fixture_root.resolve()
        self._history: list[Path] = []
        self._hist_idx = -1
        self._title = ""
        self._lines: tuple[str, ...] = ()
        self._scroll = 0
        self._is_form_page = False

    def _resolve_fixture(self, target: str) -> tuple[Path | None, str]:
        if any(s in target.lower() for s in ("http://", "https://", "javascript:", "data:")):
            return None, "Offline fixture backend rejects remote/non-file schemes."
        rel = Path(target)
        if rel.is_absolute() or ".." in rel.parts:
            return None, "Fixture path must be relative inside the approved fixture root."
        candidate = (self._root / rel).resolve()
        try:
            candidate.relative_to(self._root)
        except ValueError:
            return None, "Fixture path escapes the approved fixture root."
        if not candidate.is_file() or candidate.suffix.lower() not in {".html", ".htm"}:
            return None, f"Offline HTML fixture not found: {rel.name}"
        return candidate, ""

    def _load(self, path: Path) -> None:
        raw = path.read_text(encoding="utf-8", errors="replace")
        title, lines = parse_html_readable(raw)
        self._title = title
        self._lines = lines
        self._scroll = 0
        self._is_form_page = "<form" in raw.lower()

    def navigate(self, target: str) -> PageActionResult:
        path, err = self._resolve_fixture(target)
        if path is None:
            return PageActionResult(False, "DENIED", err)
        self._load(path)
        self._history = self._history[: self._hist_idx + 1]
        self._history.append(path)
        self._hist_idx = len(self._history) - 1
        return PageActionResult(
            True, "VERIFIED", f"Loaded offline fixture '{path.name}'.",
            {"title": self._title, "origin": f"fixture://{path.name}"},
        )

    def go_back(self) -> PageActionResult:
        if self._hist_idx <= 0:
            return PageActionResult(False, "ALREADY_SATISFIED", "Already at start of history.")
        self._hist_idx -= 1
        self._load(self._history[self._hist_idx])
        return PageActionResult(
            True, "VERIFIED", f"Navigated back to '{self._history[self._hist_idx].name}'."
        )

    def go_forward(self) -> PageActionResult:
        if self._hist_idx < 0 or self._hist_idx >= len(self._history) - 1:
            return PageActionResult(False, "ALREADY_SATISFIED", "No forward history available.")
        self._hist_idx += 1
        self._load(self._history[self._hist_idx])
        return PageActionResult(
            True, "VERIFIED", f"Navigated forward to '{self._history[self._hist_idx].name}'."
        )

    def refresh(self) -> PageActionResult:
        if self._hist_idx < 0:
            return PageActionResult(False, "FAILED", "No page is loaded to refresh.")
        if self._is_form_page:
            return PageActionResult(
                False, "DENIED", "Refusing to refresh a page containing a form."
            )
        cur = self._history[self._hist_idx]
        self._load(cur)
        return PageActionResult(True, "VERIFIED", f"Refreshed '{cur.name}'.")

    def scroll(self, direction: str) -> PageActionResult:
        if not self._lines:
            return PageActionResult(False, "FAILED", "No page is loaded to scroll.")
        low = direction.strip().lower()
        max_off = max(0, len(self._lines) - 1)
        prev = self._scroll
        if low == "down":
            self._scroll = min(max_off, self._scroll + MAX_SCROLL_STEP_LINES)
            if self._scroll == prev:
                return PageActionResult(True, "ALREADY_SATISFIED", "Already at bottom of page.")
        elif low == "up":
            self._scroll = max(0, self._scroll - MAX_SCROLL_STEP_LINES)
            if self._scroll == prev:
                return PageActionResult(True, "ALREADY_SATISFIED", "Already at top of page.")
        else:
            return PageActionResult(False, "DENIED", f"Unsupported scroll direction: {direction!r}")
        return PageActionResult(
            True, "VERIFIED", f"Scrolled {low} to line {self._scroll + 1} of {len(self._lines)}.",
            {"scroll_offset": self._scroll, "total_lines": len(self._lines)},
        )

    def find_phrase(self, phrase: str) -> PageActionResult:
        if not phrase or not phrase.strip():
            return PageActionResult(False, "DENIED", "Search phrase cannot be empty.")
        if not self._lines:
            return PageActionResult(False, "FAILED", "No page is loaded.")
        needle = phrase.strip().lower()
        full_text = "\n".join(self._lines).lower()
        count = full_text.count(needle)
        return PageActionResult(
            True, "VERIFIED", f"Found {count} match(es) for {phrase!r} on the current page.",
            {"matches": count},
        )

    def extract_text(self, *, max_chars: int = MAX_EXTRACTED_CHARS) -> PageSnapshot | None:
        if self._hist_idx < 0:
            return None
        joined = "\n".join(self._lines)
        truncated = len(joined) > max_chars
        bounded_lines = tuple(joined[:max_chars].splitlines()) if truncated else self._lines
        return PageSnapshot(
            origin=f"fixture://{self._history[self._hist_idx].name}",
            title=self._title,
            text_lines=bounded_lines,
            scroll_offset=self._scroll,
            total_lines=len(self._lines),
            truncated=truncated,
            is_offline_fixture=True,
        )


def find_browser_channel() -> str | None:
    """Return the installed Playwright channel name (nothing is ever downloaded)."""
    if resolve_trusted_executable("chrome") is not None:
        return "chrome"
    if resolve_trusted_executable("edge") is not None:
        return "msedge"
    return None


class PlaywrightPageBackend:
    """Hidden, temporary browser session that never touches the user's normal profile.

    - Uses the already installed Chrome/Edge with a throwaway profile (no cookies or logins).
    - Only approved HTTPS sites may be the page itself; the final address is checked as well.
    - Never clicks, types, submits forms, downloads files or accepts consent screens.
    """

    backend_name = "playwright_isolated"

    def __init__(
        self,
        *,
        playwright_factory: Callable[[], Any] | None = None,
        channel_fn: Callable[[], str | None] = find_browser_channel,
        timeout_ms: int = 20000,
    ) -> None:
        self._factory = playwright_factory
        self._channel_fn = channel_fn
        self._timeout_ms = timeout_ms
        self._pw: Any = None
        self._browser: Any = None
        self._page: Any = None

    @property
    def available(self) -> bool:
        return (self._factory is not None or is_playwright_installed()) and (
            self._channel_fn() is not None
        )

    @property
    def is_open(self) -> bool:
        return self._page is not None

    def status_text(self) -> str:
        if self._factory is None and not is_playwright_installed():
            return (
                "Playwright is not installed (optional). Existing Chrome/Edge tab control "
                "via UI Automation remains available. Install only if approved."
            )
        if self._channel_fn() is None:
            return "Neither Google Chrome nor Microsoft Edge was found for the hidden page session."
        return "Hidden page session is open." if self.is_open else "Ready (no page is open)."

    def _guard_request(self, route: Any) -> None:
        req = route.request
        allowed = req.url.lower().startswith("https://")
        if allowed and req.is_navigation_request() and req.frame.parent_frame is None:
            allowed = req.method == "GET" and validate_approved_url(req.url)[0]
        if allowed:
            route.continue_()
        else:
            route.abort()

    def _ensure_page(self) -> None:
        if self._page is not None:
            return
        factory = self._factory
        if factory is None:
            from playwright.sync_api import sync_playwright

            factory = sync_playwright
        try:
            self._pw = factory().start()
            self._browser = self._pw.chromium.launch(channel=self._channel_fn(), headless=True)
            context = self._browser.new_context(accept_downloads=False, service_workers="block")
            context.set_default_timeout(self._timeout_ms)
            context.route("**/*", self._guard_request)
            page = context.new_page()
            context.on("page", lambda extra: extra.close())  # Block pop-up windows.
            self._page = page
        except Exception:
            self.close()
            raise

    def close(self) -> PageActionResult:
        """End the session and discard its temporary profile."""
        was_open = self._page is not None
        self._page = None
        for obj, method in ((self._browser, "close"), (self._pw, "stop")):
            if obj is not None:
                try:
                    getattr(obj, method)()
                except Exception:
                    pass
        self._browser = self._pw = None
        return PageActionResult(
            was_open, "VERIFIED" if was_open else "ALREADY_SATISFIED",
            "Closed the page session." if was_open else "No page session is open.",
        )

    def _check_landing(self, verb: str) -> PageActionResult:
        ok, err = validate_approved_url(self._page.url.split("#", 1)[0][:MAX_URL_LENGTH])
        if not ok:
            self.close()
            return PageActionResult(
                False, "DENIED", f"The site sent the page somewhere that is not approved: {err}"
            )
        host = urlparse(self._page.url).hostname or ""
        return PageActionResult(
            True, "VERIFIED", f"{verb} {host}: {self._page.title()[:120]!r}", {"origin": host}
        )

    def _run(self, action: Callable[[], PageActionResult]) -> PageActionResult:
        if self._page is None:
            return PageActionResult(False, "FAILED", "No page is open. Use /page open first.")
        try:
            return action()
        except Exception as exc:
            reason = str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
            return PageActionResult(False, "FAILED", f"The page action failed: {reason}")

    def navigate(self, target: str) -> PageActionResult:
        ok, err = validate_approved_url(target)
        if not ok:
            return PageActionResult(False, "DENIED", err)
        if not self.available:
            return PageActionResult(False, "UNSUPPORTED", self.status_text())
        try:
            self._ensure_page()
        except Exception as exc:
            reason = str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
            return PageActionResult(False, "FAILED", f"Could not start the page session: {reason}")

        def _go() -> PageActionResult:
            response = self._page.goto(target, wait_until="domcontentloaded")
            result = self._check_landing("Loaded")
            if result.ok and response is not None and response.status >= 400:
                return PageActionResult(False, "FAILED", f"The site answered {response.status}.")
            return result

        return self._run(_go)

    def _history(self, method: str, verb: str) -> PageActionResult:
        def _move() -> PageActionResult:
            before = self._page.url
            getattr(self._page, method)(wait_until="domcontentloaded")
            if self._page.url == before or self._page.url == "about:blank":
                if self._page.url == "about:blank":
                    self._page.go_forward(wait_until="domcontentloaded")
                return PageActionResult(False, "ALREADY_SATISFIED", "There is no such page.")
            return self._check_landing(verb)

        return self._run(_move)

    def go_back(self) -> PageActionResult:
        return self._history("go_back", "Went back to")

    def go_forward(self) -> PageActionResult:
        return self._history("go_forward", "Went forward to")

    def refresh(self) -> PageActionResult:
        def _reload() -> PageActionResult:
            self._page.reload(wait_until="domcontentloaded")
            return self._check_landing("Refreshed")

        return self._run(_reload)

    def scroll(self, direction: str) -> PageActionResult:
        low = direction.strip().lower()
        if low not in {"up", "down"}:
            return PageActionResult(False, "DENIED", f"Unsupported scroll direction: {direction!r}")

        def _scroll() -> PageActionResult:
            sign = 1 if low == "down" else -1
            before, after = self._page.evaluate(
                "(s) => { const b = window.scrollY;"
                " window.scrollBy({top: s * window.innerHeight * 0.8, behavior: 'instant'});"
                " return [Math.round(b), Math.round(window.scrollY)]; }",
                sign,
            )
            if before == after:
                edge = "bottom" if low == "down" else "top"
                return PageActionResult(True, "ALREADY_SATISFIED", f"Already at the {edge}.")
            return PageActionResult(
                True, "VERIFIED", f"Scrolled {low}.", {"scroll_offset": after}
            )

        return self._run(_scroll)

    def _lines(self) -> tuple[str, ...]:
        text = self._page.inner_text("body")
        return tuple(ln.strip() for ln in text.splitlines() if ln.strip())

    def find_phrase(self, phrase: str) -> PageActionResult:
        needle = phrase.strip().lower()
        if not needle:
            return PageActionResult(False, "DENIED", "Search phrase cannot be empty.")

        def _find() -> PageActionResult:
            count = "\n".join(self._lines()).lower().count(needle)
            return PageActionResult(
                True, "VERIFIED", f"Found {count} match(es) for {phrase!r} on the current page.",
                {"matches": count},
            )

        return self._run(_find)

    def extract_text(self, *, max_chars: int = MAX_EXTRACTED_CHARS) -> PageSnapshot | None:
        if self._page is None:
            return None
        try:
            lines = self._lines()
            joined = "\n".join(lines)
            return PageSnapshot(
                origin=urlparse(self._page.url).hostname or "",
                title=self._page.title(),
                text_lines=tuple(joined[:max_chars].splitlines()),
                scroll_offset=0,
                total_lines=len(lines),
                truncated=len(joined) > max_chars,
            )
        except Exception:
            return None
