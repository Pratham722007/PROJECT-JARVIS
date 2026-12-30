"""Small helpers for sentences the owner said about themselves."""

from __future__ import annotations

import re

STOPWORDS = set(
    "a an the is are was were be do does did i me my mine we our you your what when where who "
    "which whose how much many of to in on at for from by with and or that this it about tell "
    "remember told said say know again have has had will would can could should".split()
)
_FLIP = {
    "i": "you", "me": "you", "my": "your", "mine": "yours", "myself": "yourself", "am": "are",
    "we": "you", "our": "your", "i'm": "you are", "i've": "you have", "i'll": "you will",
}


def to_you(text: str) -> str:
    """"my exam is on Friday" becomes "your exam is on Friday"."""
    out = re.sub(r"\b(i'm|i've|i'll|i|me|my|mine|myself|we|our)\b",
                 lambda m: _FLIP[m.group(0).lower()], text.strip(" ."), flags=re.IGNORECASE)
    return re.sub(r"\byou am\b", "you are", out)


def content_words(text: str) -> set[str]:
    words = re.findall(r"\w+", re.sub(r"'s\b", "", text.lower()))
    return {re.sub(r"s$", "", w) if len(w) > 3 else w for w in words if w not in STOPWORDS}
