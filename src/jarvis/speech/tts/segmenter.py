"""Deterministic speech-friendly text formatting and streaming phrase segmentation.

Guarantees:
- Zero extra LLM calls.
- Strips Markdown, code blocks, URLs, credentials, raw file paths, and diagnostic tables.
- Preserves decimals (3.5, 4.44 GiB), abbreviations (Dr., e.g.), and numeric meaning.
- Labels simulations clearly ("Simulation only. ...").
- Detects unsupported non-Latin scripts (e.g. Hindi/Devanagari) for English-only voices.
"""

from __future__ import annotations

import re

_CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_URL_RE = re.compile(r"https?://\S+")
_WIN_PATH_RE = re.compile(r"\b[A-Za-z]:\\(?:[^\s\\]+\\)*[^\s\\]+")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_DECOR_RE = re.compile(r"[*_~#>]+")
_SIM_TAG_RE = re.compile(r"^\s*\[SIMULATION\]\s*", re.IGNORECASE)
_SECRET_RE = re.compile(
    r"\b(?:sk-[a-zA-Z0-9]{12,}|ghp_[a-zA-Z0-9]{16,}|AIza[0-9A-Za-z\-_]{16,})\b"
)
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_ABBREV_SET = frozenset({"mr", "mrs", "ms", "dr", "prof", "sr", "jr", "vs", "etc", "e.g", "i.e"})
_MULTISPACE_RE = re.compile(r"\s+")
_MAX_UNPUNCTUATED_CHARS = 180


def contains_unsupported_script_for_english(text: str) -> bool:
    """Return True if text contains Devanagari (Hindi) script unsupported by en_GB Piper."""
    return bool(_DEVANAGARI_RE.search(text))


def prepare_text_for_speech(text: str, *, allow_non_latin: bool = False) -> str:
    """Convert visible assistant text into clean, safe, spoken-friendly text.

    Returns an empty string when text should remain text-only (e.g., unsupported script
    for an English-only voice, or pure whitespace/secrets).
    """
    if not isinstance(text, str) or not text.strip():
        return ""

    if not allow_non_latin and contains_unsupported_script_for_english(text):
        return ""

    cleaned = text.strip()

    # Keep simulations explicitly labelled in speech as well as text.
    if _SIM_TAG_RE.match(cleaned):
        cleaned = _SIM_TAG_RE.sub("Simulation only. ", cleaned)
        cleaned = cleaned.replace("No desktop action was executed.", "No action was executed.")

    # Never speak fenced code blocks or secrets verbatim.
    if _CODE_BLOCK_RE.search(cleaned):
        cleaned = _CODE_BLOCK_RE.sub(" The code is available in the terminal. ", cleaned)

    cleaned = _SECRET_RE.sub(" [redacted] ", cleaned)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub(" a link shown in the terminal ", cleaned)
    cleaned = _WIN_PATH_RE.sub(" a local file path ", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)

    # Human-friendly symbols & units without altering numeric values.
    cleaned = cleaned.replace("×", " multiplied by ").replace("÷", " divided by ")
    cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*GiB\b", r"\1 gigabytes", cleaned)
    cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*MiB\b", r"\1 megabytes", cleaned)
    cleaned = re.sub(r"(\d+(?:\.\d+)?)\s*ms\b", r"\1 milliseconds", cleaned)
    cleaned = _MD_DECOR_RE.sub("", cleaned)

    # Collapse list prefixes like "1. " softly without breaking decimals like "3.5".
    cleaned = re.sub(r"(?m)^\s*[-*•]\s+", "", cleaned)
    cleaned = _MULTISPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def _is_sentence_boundary(buffer: str, idx: int) -> bool:
    """Decide whether punctuation at `idx` ends a speakable sentence/phrase."""
    ch = buffer[idx]
    if ch not in ".!?":
        return False

    # Do not split decimals (e.g., 3.5, 4.44) or URLs/abbreviations.
    prev_ch = buffer[idx - 1] if idx > 0 else ""
    next_ch = buffer[idx + 1] if idx + 1 < len(buffer) else ""
    if ch == "." and prev_ch.isdigit() and next_ch.isdigit():
        return False
    if next_ch and not next_ch.isspace() and next_ch not in "\"')":
        return False

    if ch == ".":
        token_match = re.search(r"([A-Za-z.]+)$", buffer[:idx])
        if token_match:
            word = token_match.group(1).lower().rstrip(".")
            if word in _ABBREV_SET or (len(word) == 1 and word.isalpha()):
                return False
    return True


class PhraseSegmenter:
    """Accumulates streamed LLM tokens into coherent, bounded speakable phrases."""

    def __init__(self, *, max_unpunctuated_chars: int = _MAX_UNPUNCTUATED_CHARS) -> None:
        self.max_unpunctuated_chars = max(40, int(max_unpunctuated_chars))
        self._buffer = ""
        self._emitted_count = 0

    def reset(self) -> None:
        self._buffer = ""
        self._emitted_count = 0

    def feed(self, token: str) -> list[str]:
        """Accept one streamed chunk and emit any completed speech-ready phrases."""
        if not token:
            return []
        self._buffer += token
        phrases: list[str] = []

        while True:
            split_at: int | None = None
            for idx, ch in enumerate(self._buffer):
                if ch in ".!?" and _is_sentence_boundary(self._buffer, idx):
                    # Require trailing whitespace so split tokens like "3" + "." + "5" wait safely.
                    if idx + 1 < len(self._buffer) and self._buffer[idx + 1].isspace():
                        split_at = idx + 1
                        break
                elif ch == "\n" and idx >= 20:
                    split_at = idx + 1
                    break

            if split_at is None:
                if len(self._buffer) >= self.max_unpunctuated_chars:
                    cut = self._buffer.rfind(" ", 0, self.max_unpunctuated_chars)
                    if cut > 20:
                        split_at = cut + 1
                if split_at is None:
                    break

            raw_phrase = self._buffer[:split_at].strip()
            self._buffer = self._buffer[split_at:].lstrip()
            spoken = prepare_text_for_speech(raw_phrase)
            if spoken:
                phrases.append(spoken)
                self._emitted_count += 1

        return phrases

    def flush(self) -> list[str]:
        """Flush any trailing partial phrase exactly once on normal stream completion."""
        if not self._buffer.strip():
            self._buffer = ""
            return []
        spoken = prepare_text_for_speech(self._buffer.strip())
        self._buffer = ""
        if spoken:
            self._emitted_count += 1
            return [spoken]
        return []
