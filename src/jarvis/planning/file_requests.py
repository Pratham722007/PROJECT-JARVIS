"""Understands "open <file, folder or drive>". Pure text work: nothing is searched or opened."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

_OPEN = (
    r"(?:open(?:\s+up)?|show(?:\s+me)?|launch|start|pull\s+up|bring\s+up|view|go\s+to|take\s+me\s+to|"
    r"find\s+and\s+open|search\s+(?:for\s+)?and\s+open)"
)
_EXPLORER = r"(?:the\s+|my\s+)?(?:file\s*s?\s*explorer|windows\s+explorer|explorer|file\s+manager)"
_LINK = r"(?:[\s,]+(?:and|then|please|now|just))*[\s,]+"
_BEFORE_RE = re.compile(  # "in File Explorer open ...", "open File Explorer and go to ..."
    rf"^(?:(?:in|from|on|using)\s+{_EXPLORER}|{_OPEN}\s+{_EXPLORER}){_LINK}(?={_OPEN}\s)",
    re.IGNORECASE,
)
_AFTER_RE = re.compile(
    rf"[\s,]+(?:in|from|on|using|with|through|inside|via)\s+{_EXPLORER}$", re.IGNORECASE
)
_OPEN_RE = re.compile(rf"^(?P<verb>{_OPEN})\s+(?P<x>.+)$", re.IGNORECASE | re.DOTALL)
_DRIVE = (
    r"(?:the\s+|my\s+)?(?:local\s+)?(?:[\"'“]?(?P<{0}>[a-z]|dee|see|sea|be|bee|ee|the)[\"'”]?\s*:?\s*"
    r"[\s-]*(?:drive|disk|disc)|(?:drive|disk|disc)\s+[\"'“]?(?P<{0}2>[a-z])[\"'”]?:?)"
)
_DRIVE_RE = re.compile(rf"^{_DRIVE.format('d')}(?:\s+folder)?$", re.IGNORECASE)
_LETTERS = {"dee": "d", "see": "c", "sea": "c", "be": "b", "bee": "b", "ee": "e", "the": ""}
_KNOWN = {
    "desktop": "desktop", "document": "documents", "documents": "documents",
    "download": "downloads", "downloads": "downloads", "picture": "pictures",
    "pictures": "pictures", "photos": "pictures", "video": "videos", "videos": "videos",
    "music": "music",
}
_KNOWN_WORD = r"(?:desktop|documents?|downloads?|pictures?|photos|videos?|music)"
_KNOWN_RE = re.compile(rf"^(?:the\s+|my\s+)?(?P<k>{_KNOWN_WORD})(?P<f>\s+folder)?$", re.IGNORECASE)
_PLACE = (
    rf"(?:(?:the\s+|my\s+)?(?P<pk>desktop|documents|downloads?|pictures|videos)(?:\s+folder)?|"
    rf"(?:the\s+|my\s+)?(?P<pk2>{_KNOWN_WORD})\s+folder|{_DRIVE.format('pd')}|"
    r"(?:the\s+|my\s+)?(?:folder\s+(?:called\s+|named\s+)?(?P<pf>\S.{0,50}?)|(?P<pf2>\S.{0,50}?)\s+"
    r"folder))"
)
_INSIDE_RE = re.compile(
    rf"^(?P<x>.+?)[\s,]+(?:in|from|inside|on|of|at)\s+(?:side\s+)?{_PLACE}$", re.IGNORECASE
)
_THEN_RE = re.compile(  # "open D drive and open physics", "go to Downloads and open the report"
    rf"^{_PLACE}[\s,]+(?:and\s+|then\s+)+(?:open(?:\s+up)?|show(?:\s+me)?|go\s+to)\s+"
    r"(?P<x>.+)$", re.IGNORECASE
)
_IN_APP_RE = re.compile(  # Chrome and Edge are left out: "open Amazon in Chrome" is a search.
    r"[\s,]+(?:in|with|using)\s+(?:the\s+|ms\s+|microsoft\s+)?(?P<a>word|excel|power\s?point|"
    r"adobe(?:\s+(?:reader|acrobat))?|acrobat|photos|vlc)$", re.IGNORECASE,
)
_APP_KINDS = {"word": "word", "excel": "excel", "powerpoint": "powerpoint", "photos": "picture",
              "vlc": "video"}
_THIS_PLACE = (
    r"(?:it|this|that|there|here|(?:this|that|the\s+same|the\s+open|the\s+current|the)\s+"
    r"(?:folder|drive|disk|directory|place|window|one))"
)
_HERE_AFTER_RE = re.compile(  # "open DS in it", "open DS there"
    rf"[\s,]+(?:(?:that\s+is\s+|which\s+is\s+)?(?:in|inside|from|within|on)\s+(?:side\s+)?(?:of\s+)?"
    rf"{_THIS_PLACE}|there|here|inside)$", re.IGNORECASE,
)
_HERE_BEFORE_RE = re.compile(  # "in it open DS"
    rf"^(?:in|inside|from|within)\s+{_THIS_PLACE}{_LINK}(?={_OPEN}\s)", re.IGNORECASE
)
_NAMED = r"(?:\s+(?:called|named|titled|with\s+the\s+name|by\s+the\s+name(?:\s+of)?))?"
_FOLDER_RE = re.compile(
    rf"^(?:the\s+|my\s+|a\s+)?(?:folder{_NAMED}\s+(?P<a>.+)|(?P<b>.+?)\s+folder)$", re.IGNORECASE
)
_KIND_WORDS: tuple[tuple[str, str], ...] = (
    ("word", r"(?:ms\s+|microsoft\s+)?word\s+(?:document|doc|file)"),
    ("excel", r"(?:(?:ms\s+|microsoft\s+)?excel(?:\s+(?:sheet|file|document|workbook))?|"
              r"spread\s?sheet)"),
    ("powerpoint", r"(?:(?:ms\s+|microsoft\s+)?power\s?point|ppt|presentation|slides)"
                   r"(?:\s+(?:file|presentation|slides))?"),
    ("pdf", r"p\.?d\.?f\.?(?:\s+(?:file|document))?"),
    ("picture", r"(?:photo|picture|image|pic)(?:\s+file)?"),
    ("video", r"(?:video|movie|clip)(?:\s+file)?"),
    ("sound", r"(?:audio|sound|recording)(?:\s+file)?"),
    ("text", r"text\s+(?:file|document)"),
    ("document", r"(?:document|doc)(?:\s+file)?"),
    ("", r"file"),
)
_ANY_KIND = "|".join(f"(?:{pattern})" for _, pattern in _KIND_WORDS)
_KIND_FIRST_RE = re.compile(
    rf"^(?:the\s+|my\s+|a\s+|an\s+|that\s+)?(?P<k>{_ANY_KIND}){_NAMED}\s+(?P<x>.+)$", re.IGNORECASE
)
_KIND_LAST_RE = re.compile(rf"^(?P<x>.+?)\s+(?P<k>{_ANY_KIND})$", re.IGNORECASE)
_ENDINGS = (
    "pdf|docx?|xlsx?|xlsm|csv|pptx?|txt|md|rtf|jpe?g|png|gif|bmp|webp|heic|svg|mp3|mp4|mkv|avi|mov|"
    "wav|m4a|webm|zip|rar|7z|html?|json|xml|py|ipynb|java|c|cpp|h|js|ts|css|sql|bat|ps1|exe|msi|"
    "log|toml|ya?ml|ini|m|r|tex|epub|pkt|apk|iso|psd|ai|dwg|odt|ods|odp"
)
_ENDING_RE = re.compile(
    rf"^(?P<x>.*?\S)\s*(?:\.\s?|\s+dot\s+)(?P<e>{_ENDINGS})(?:\s+file)?$", re.IGNORECASE
)
_POINTING_RE = re.compile(
    r"^(?:(?:it|this|that|these|those|one|something|anything|everything|all|new|a new|an?|the|my|"
    r"any|some|file|files|folder|folders|last|latest|recent|here|there|first|second|third|next|"
    r"previous|other|another)\s*)+$", re.IGNORECASE,
)
_NOT_A_FILE_RE = re.compile(
    r"\b(?:tabs?|windows?|websites?|web ?sites?|apps?|applications?|settings?|results?|links?)$|"
    r"^(?:chrome|edge|google chrome|microsoft edge|youtube|spotify)\b", re.IGNORECASE,
)


@dataclass(frozen=True)
class FileRequest:
    """What to open. `sure` is False when it could just as well be an app."""

    name: str = ""
    kind: str = ""  # A key of finder.KINDS, or "" for any file.
    ending: str = ""  # ".pdf", when the owner said it.
    drive: str | None = None  # A drive letter; "" = a drive, but the letter was not heard.
    known: str = ""  # desktop | documents | downloads | pictures | videos | music
    folder: bool = False  # Only folders are meant.
    inside: FileRequest | None = None  # The place to look in.
    sure: bool = True
    here: bool = False  # The place to look in is the folder that is open now.


def _drive_letter(said: str) -> str:
    low = said.lower()
    return _LETTERS.get(low, low)


def _place(m: re.Match[str]) -> FileRequest:
    if known := m["pk"] or m["pk2"]:
        return FileRequest(known=_KNOWN[known.lower()], folder=True)
    if letter := m["pd"] or m["pd2"]:
        return FileRequest(drive=_drive_letter(letter), folder=True)
    return FileRequest(name=(m["pf"] or m["pf2"]).strip(" \"'"), folder=True)


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" \"'“”.,!?")


def _item(said: str) -> FileRequest | None:
    said = _plain(said)
    if m := _DRIVE_RE.match(said):
        return FileRequest(drive=_drive_letter(m["d"] or m["d2"]), folder=True)
    if m := _KNOWN_RE.match(said):
        return FileRequest(name=said, known=_KNOWN[m["k"].lower()], folder=True, sure=bool(m["f"]))
    if m := _ENDING_RE.match(said):
        name = _plain(m["x"])
        first = _KIND_FIRST_RE.match(name)
        name = _plain(first["x"]) if first else name
        return FileRequest(name=name, ending=f".{m['e'].lower()}")
    if m := _FOLDER_RE.match(said):
        name = _plain(m["a"] or m["b"])
        return None if _POINTING_RE.match(name) else FileRequest(name=name, folder=True)
    m = _KIND_FIRST_RE.match(said) or _KIND_LAST_RE.match(said)
    if m:
        name = _plain(m["x"])
        if _POINTING_RE.match(name):
            return None
        kind = next(k for k, p in _KIND_WORDS if re.fullmatch(p, m["k"], re.IGNORECASE))
        # "video editor" may be an app; "the file budget" cannot.
        return FileRequest(name=name, kind=kind, sure="file" in m["k"].lower())
    if not said or _POINTING_RE.match(said):
        return None
    return FileRequest(name=said, sure=False)


def parse_file_request(core: str) -> FileRequest | None:
    """`core`: one sentence without greeting and politeness. None when nothing is to be opened."""
    core = _plain(core)
    explorer = here = False
    if m := _HERE_BEFORE_RE.match(core):
        core, here = core[m.end():], True
    if m := _BEFORE_RE.match(core):
        core, explorer = core[m.end():], True
    shorter = _AFTER_RE.sub("", core)
    explorer, core = explorer or shorter != core, shorter
    m = _OPEN_RE.match(core)
    if m is None:
        return None
    said = _plain(m["x"])
    if re.fullmatch(_EXPLORER, said, re.IGNORECASE):
        return None  # The app itself.
    inside = None
    shorter = _HERE_AFTER_RE.sub("", said)
    if shorter != said:
        said, here = shorter, True
    if then := _THEN_RE.match(said):
        inside, said = _place(then), _plain(then["x"])
    elif where := _INSIDE_RE.match(said):
        inside, said = _place(where), _plain(where["x"])
    if inside is not None and re.fullmatch(_EXPLORER, said, re.IGNORECASE):
        return inside  # "open File Explorer in Documents"
    if _NOT_A_FILE_RE.search(said) and not explorer and inside is None:
        return None
    app = _IN_APP_RE.search(said)
    item = _item(said[: app.start()] if app else said)
    if item is None:
        return None
    if app and not item.kind and not item.ending:
        named = re.sub(r"\s", "", app["a"].lower())
        item = replace(item, kind=_APP_KINDS.get(named, "pdf"), sure=True)
    verb = re.sub(r"\s+", " ", m["verb"].lower())
    if here and inside is None:
        inside = FileRequest(folder=True, here=True)
    sure = item.sure or explorer or inside is not None
    if not sure and verb not in {"open", "open up", "pull up", "bring up", "launch", "start"}:
        return None  # "show me how it works", "go to sleep"
    return replace(item, inside=inside, sure=sure)


_ORDINALS = {
    "first": 1, "1st": 1, "one": 1, "second": 2, "2nd": 2, "two": 2, "to": 2, "too": 2, "third": 3,
    "3rd": 3, "three": 3, "fourth": 4, "4th": 4, "four": 4, "for": 4,
}


def choice_number(said: str, count: int) -> int:
    """'the second one', 'number 2' or 'the last one' as a number from 1, else 0."""
    low = re.sub(r"[^\w ]", "", said.lower()).strip()
    low = re.sub(r"^(?:(?:open|yes|the|number|option|no|please)\s+)+", "", low)
    low = re.sub(r"\s+(?:one|file|folder|option|please)$", "", low).strip()
    if low in {"last"}:
        return count
    if low in {"newest", "latest", "most recent", "new"}:
        return -1
    number = int(low) if low.isdigit() else _ORDINALS.get(low, 0)
    return number if 1 <= number <= count else 0
