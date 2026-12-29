"""Headlines from Google News. They are read out as they are, never treated as instructions."""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import urlencode
from xml.etree import ElementTree

from jarvis.online.fetch import NEWS_HOSTS, LookupFailed, fetch

_REGION = {"hl": "en-IN", "gl": "IN", "ceid": "IN:en"}


def headlines(topic: str = "", *, count: int = 5, get: Callable[..., str] = fetch) -> list[str]:
    path = "/rss/search" if topic else "/rss"
    params = {"q": topic, **_REGION} if topic else _REGION
    text = get(f"https://news.google.com{path}?{urlencode(params)}", NEWS_HOSTS)
    if re.search(r"<!(?:DOCTYPE|ENTITY)", text, re.IGNORECASE):
        raise LookupFailed("The news service gave no clear answer.")
    try:
        items = ElementTree.fromstring(text.encode("utf-8")).iter("item")
    except ElementTree.ParseError:
        raise LookupFailed("The news service gave no clear answer.") from None
    out: list[str] = []
    for item in items:
        title = " ".join((item.findtext("title") or "").split())
        title = re.sub(r"\s+-\s+[^-]{2,60}$", "", title)[:200]  # Drops "- Name of the paper".
        if title and title not in out:
            out.append(title)
        if len(out) == count:
            break
    if not out:
        raise LookupFailed(f"I found no news{f' about {topic}' if topic else ''}.")
    return out
