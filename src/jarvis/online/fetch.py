"""The one door to the internet for lookups.

Guarantees: https only, a fixed list of hosts, no cookies, logins or personal details, a size and
time limit, and no redirect to any other host. What comes back is untrusted text.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from jarvis.core.exceptions import JarvisError

WEATHER_HOSTS = frozenset({"geocoding-api.open-meteo.com", "api.open-meteo.com"})
NEWS_HOSTS = frozenset({"news.google.com"})
CALENDAR_HOSTS = frozenset({
    "calendar.google.com", "outlook.live.com", "outlook.office.com", "outlook.office365.com",
})
MAX_BYTES = 4_000_000
TIMEOUT_S = 8.0


class LookupFailed(JarvisError):
    """The service could not be reached or gave no usable answer."""


def _allowed(url: str, hosts: frozenset[str]) -> bool:
    parts = urlsplit(url)
    return (
        parts.scheme == "https" and (parts.hostname or "") in hosts
        and parts.port in (None, 443) and not parts.username
    )


class _SameHosts(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts: frozenset[str]) -> None:
        self.hosts = hosts

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str):
        if not _allowed(newurl, self.hosts):
            raise LookupFailed("The service sent me to another address, so I stopped.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str, hosts: frozenset[str]) -> bytes:
    """The real request (blocked in tests)."""
    opener = urllib.request.build_opener(_SameHosts(hosts))
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with opener.open(request, timeout=TIMEOUT_S) as reply:
        return reply.read(MAX_BYTES + 1)


def fetch(url: str, hosts: frozenset[str]) -> str:
    if not _allowed(url, hosts):
        raise LookupFailed("That address is not on my list.")
    try:
        body = _open(url, hosts)
    except LookupFailed:
        raise
    except (OSError, ValueError, urllib.error.URLError):  # Never repeat the address: it can be
        raise LookupFailed(  # a private calendar link.
            "I could not reach the internet for that. Please check the connection."
        ) from None
    if len(body) > MAX_BYTES:
        raise LookupFailed("The answer was too large.")
    return body.decode("utf-8", errors="replace")
