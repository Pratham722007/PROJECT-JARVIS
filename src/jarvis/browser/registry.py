"""Strict HTTPS destination registry and safe URL/search-query validation.

Rejects `file:`, `data:`, `javascript:`, `http:`, custom schemes, URL credentials,
private/loopback IPs, excessively long URLs, and unapproved hosts. Never sends
hidden preflight network requests.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from urllib.parse import quote_plus, urlparse

MAX_URL_LENGTH = 512
MAX_QUERY_LENGTH = 200


@dataclass(frozen=True)
class DestinationSpec:
    destination_id: str
    display_name: str
    base_url: str
    allowed_hosts: frozenset[str]
    search_template: str | None = None
    requires_internet: bool = True


APPROVED_DESTINATIONS: dict[str, DestinationSpec] = {
    "youtube": DestinationSpec(
        destination_id="youtube",
        display_name="YouTube",
        base_url="https://www.youtube.com/",
        allowed_hosts=frozenset({"www.youtube.com", "youtube.com"}),
        search_template="https://www.youtube.com/results?search_query={query}",
    ),
    "google": DestinationSpec(
        destination_id="google",
        display_name="Google Search",
        base_url="https://www.google.com/",
        allowed_hosts=frozenset({"www.google.com", "google.com"}),
        search_template="https://www.google.com/search?q={query}",
    ),
    "wikipedia": DestinationSpec(
        destination_id="wikipedia",
        display_name="Wikipedia",
        base_url="https://en.wikipedia.org/",
        allowed_hosts=frozenset({"en.wikipedia.org"}),
        search_template="https://en.wikipedia.org/wiki/Special:Search?search={query}",
    ),
    "github": DestinationSpec(
        destination_id="github",
        display_name="GitHub",
        base_url="https://github.com/",
        allowed_hosts=frozenset({"github.com"}),
        search_template="https://github.com/search?q={query}",
    ),
    "ollama_docs": DestinationSpec(
        destination_id="ollama_docs",
        display_name="Ollama Docs",
        base_url="https://docs.ollama.com/",
        allowed_hosts=frozenset({"docs.ollama.com"}),
    ),
}

_ALL_ALLOWED_HOSTS: frozenset[str] = frozenset(
    h for spec in APPROVED_DESTINATIONS.values() for h in spec.allowed_hosts
)


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def validate_approved_url(
    url: str,
    *,
    allowed_hosts: frozenset[str] | None = None,
) -> tuple[bool, str]:
    """Validate scheme, host, port, credentials, and length without network access."""
    if not isinstance(url, str) or not url.strip():
        return False, "URL must be a non-empty string."
    cleaned = url.strip()
    if len(cleaned) > MAX_URL_LENGTH:
        return False, f"URL exceeds maximum length ({MAX_URL_LENGTH} chars)."
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        return False, "URL contains illegal control characters."

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme != "https":
        return False, f"Disallowed URL scheme {scheme!r} (only https is permitted)."
    if parsed.username or parsed.password:
        return False, "Credentials embedded in URLs are strictly rejected."
    if parsed.port not in (None, 443):
        return False, f"Disallowed port {parsed.port!r} (only 443 is permitted)."

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False, "URL is missing a valid hostname."
    if host == "localhost" or _is_ip_literal(host):
        return False, "Local/IP-literal URLs are rejected for external browser destinations."

    scope = _ALL_ALLOWED_HOSTS if allowed_hosts is None else allowed_hosts
    if host not in scope:
        return False, f"Host {host!r} is not on the approved destination registry."
    return True, ""


def build_search_url(provider_id: str, query: str) -> tuple[str | None, str]:
    """Build a strictly encoded HTTPS search URL (never interpolates raw syntax)."""
    pid = provider_id.strip().lower()
    spec = APPROVED_DESTINATIONS.get(pid)
    if spec is None or not spec.search_template:
        return None, f"Provider {provider_id!r} does not have an approved search template."
    cleaned = " ".join(query.strip().split())
    if not cleaned:
        return None, "Search query cannot be empty."
    if len(cleaned) > MAX_QUERY_LENGTH:
        return None, f"Search query exceeds {MAX_QUERY_LENGTH} characters."
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        return None, "Search query contains illegal control characters."

    encoded = quote_plus(cleaned)
    url = spec.search_template.format(query=encoded)
    ok, err = validate_approved_url(url, allowed_hosts=spec.allowed_hosts)
    if not ok:
        return None, err
    return url, ""
