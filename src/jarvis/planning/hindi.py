"""Turns common Hindi and mixed Hindi-English requests into the English ones JARVIS knows.

"Chrome kholo" becomes "open Chrome". Only whole sentences of a known shape are changed; everything
else stays as it was said. The result goes through exactly the same checks as an English request.
"""

from __future__ import annotations

import re

# Hindi script, as speech recognition writes it, to the Latin spelling used below.
_SCRIPT = {
    "खोलो": "kholo", "खोल दो": "kholo", "खोलिए": "kholo", "खोलें": "kholo", "बंद": "band",
    "करो": "karo", "कर दो": "karo", "करें": "karo", "कीजिए": "karo", "कर": "kar", "बजाओ": "bajao",
    "बजा दो": "bajao", "बजाइए": "bajao", "चलाओ": "chalao", "चला दो": "chalao", "चालू": "chalu",
    "गाना": "gaana", "गाने": "gaane", "गीत": "gaana", "अगला": "agla", "पिछला": "pichla",
    "रोको": "roko", "रोक दो": "roko", "आवाज़": "awaaz", "आवाज": "awaaz", "वॉल्यूम": "volume",
    "वॉल्युम": "volume", "बढ़ाओ": "badhao", "बढ़ा दो": "badhao", "बढाओ": "badhao", "कम": "kam",
    "ज़्यादा": "zyada", "ज्यादा": "zyada", "तेज": "tez", "तेज़": "tez", "नीचे": "neeche",
    "ऊपर": "upar", "उपर": "upar", "वापस": "wapas", "जाओ": "jao", "लो": "lo", "ले लो": "lo",
    "लॉक": "lock", "लैपटॉप": "laptop", "कंप्यूटर": "computer", "स्क्रीनशॉट": "screenshot",
    "स्क्रीन": "screen", "स्क्रॉल": "scroll", "सर्च": "search", "ढूंढो": "dhundo", "ढूँढो": "dhundo",
    "खोजो": "dhundo", "पर": "par", "में": "mein", "मौसम": "mausam", "आज": "aaj", "कल": "kal",
    "का": "ka", "की": "ki", "कैसा": "kaisa", "है": "hai", "हैं": "hain", "कितने": "kitne",
    "बजे": "baje", "समय": "samay", "टाइम": "time", "क्या": "kya", "हुआ": "hua", "मुझे": "mujhe",
    "याद": "yaad", "दिलाना": "dilana", "दिलाओ": "dilana", "दिला देना": "dilana", "कि": "ki",
    "को": "ko", "मिनट": "minute", "घंटे": "ghante", "बाद": "baad", "सुबह": "subah", "शाम": "shaam",
    "रात": "raat", "खबरें": "khabar", "खबर": "khabar", "समाचार": "khabar", "सुनाओ": "sunao",
    "बताओ": "batao", "मेरी": "meri", "लिस्ट": "list", "टैब": "tab", "यह": "yeh", "ये": "yeh",
    "इसे": "ise", "मिनिमाइज": "minimize", "मैक्सिमाइज": "maximize", "बड़ा": "bada", "छोटा": "chota",
    "वीडियो": "video", "ब्राइटनेस": "brightness", "अलार्म": "alarm", "लगाओ": "lagao",
    "लगा दो": "lagao", "उठाना": "uthana", "जगाना": "uthana", "एक": "ek", "दो": "do", "तीन": "teen",
    "चार": "chaar", "पांच": "paanch", "पाँच": "paanch", "छह": "chhe", "छः": "chhe", "छे": "chhe",
    "सात": "saat", "आठ": "aath", "नौ": "nau", "दस": "das", "ग्यारह": "gyarah", "बारह": "barah",
    # App names
    "क्रोम": "Chrome", "गूगल": "Google", "यूट्यूब": "YouTube", "यूटूब": "YouTube",
    "स्पॉटिफाई": "Spotify", "स्पोटिफाई": "Spotify", "वर्ड": "Word", "एक्सेल": "Excel",
    "नोटपैड": "Notepad", "व्हाट्सएप": "WhatsApp", "वॉट्सऐप": "WhatsApp", "व्हाट्सऐप": "WhatsApp",
    "एज": "Edge", "कैलकुलेटर": "Calculator", "जेमिनी": "Gemini", "क्लॉड": "Claude",
    "चैट जीपीटी": "ChatGPT", "चैटजीपीटी": "ChatGPT", "टेलीग्राम": "Telegram", "दिल्ली": "Delhi",
    "मुंबई": "Mumbai",
}
_SCRIPT_RE = re.compile(
    "(?<![\u0900-\u097f])(?:" + "|".join(sorted(map(re.escape, _SCRIPT), key=len, reverse=True))
    + ")(?![\u0900-\u097f])"
)
_WAKE_SCRIPT_RE = re.compile(
    r"^\W*(?:हे|है|हेय|हाय|अरे|हैलो|हेलो)\W*(?:जा|ज़ा|जै|चा)र(?:्)?(?:वि|वी|बि|भि)(?:स|श|ज)\W*"
)
_NUMBERS = {
    "ek": 1, "do": 2, "teen": 3, "chaar": 4, "char": 4, "paanch": 5, "panch": 5, "chhe": 6,
    "che": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12,
}
_NUM = r"(?P<n>\d{1,2}(?::\d{2})?|" + "|".join(_NUMBERS) + ")"
_DO = r"(?:karo|kar do|kardo|kar dijiye|kijiye|karna|kar)"
_OPEN = r"(?:kholo|khol do|kholdo|kholna|khol|kholiye|chalu karo|chalu kar do|open (?:karo|kar do))"
_PLAY = r"(?:bajao|baja do|bajana|bajaiye|chalao|chala do|play (?:karo|kar do)|lagao|laga do|sunao)"
_LEAD = r"(?:(?:hey|jarvis|zara|jara|please|yaar|bhai|sir|accha|acha|suno|arre|arey|ab)[\s,]+)*"
_TAIL = r"(?:[\s,]+(?:please|na|yaar|bhai|zara|jara|abhi|jaldi))*"
_ON = r"(?:par|pe|per|mein|me|main)"
_MORE = r"(?:badhao|badha do|badhana|zyada karo|zyada kar do|tez karo|tez kar do)"
_LESS = r"(?:kam karo|kam kar do|ghatao|ghata do|dheere karo|dheemi karo|dheema karo)"
_PART = r"(?:(?P<part>subah|shaam|sham|raat|dopahar)\s+)?"
_PARTS = {
    "subah": "in the morning", "shaam": "in the evening", "sham": "in the evening",
    "raat": "at night", "dopahar": "in the afternoon",
}
_DAY = r"(?:(?P<day>aaj|kal)\s+)?"

_SHAPES: tuple[tuple[str, str], ...] = (
    (rf"(?:yeh|ye|is|ise)\s+tab\s+(?:ko\s+)?band\s+{_DO}|tab\s+(?:ko\s+)?band\s+{_DO}",
     "close this tab"),
    (rf"(?:gaana|gana|music|spotify|song)\s+(?:ko\s+)?(?:roko|rok do|band\s+{_DO}|pause\s+{_DO})",
     "pause the music"),
    (rf"video\s+(?:ko\s+)?(?:roko|rok do|band\s+{_DO}|pause\s+{_DO})", "pause the video"),
    (rf"(?:agla|next)\s+(?:gaana|gana|song)(?:\s+{_PLAY})?", "next song"),
    (rf"(?:pichla|previous)\s+(?:gaana|gana|song)(?:\s+{_PLAY})?", "previous song"),
    (rf"(?:awaaz|awaz|aawaz|avaaz|volume|sound)\s+(?:thodi\s+|thoda\s+)?{_MORE}", "volume up"),
    (rf"(?:awaaz|awaz|aawaz|avaaz|volume|sound)\s+(?:thodi\s+|thoda\s+)?{_LESS}", "volume down"),
    (rf"(?:awaaz|awaz|aawaz|avaaz|volume|sound)\s+band\s+{_DO}", "mute"),
    (rf"(?:brightness|screen ki roshni)\s+{_MORE}", "increase the brightness"),
    (rf"(?:brightness|screen ki roshni)\s+{_LESS}", "decrease the brightness"),
    (rf"(?:neeche|niche)\s+(?:scroll\s+)?(?:{_DO}|jao)|scroll\s+(?:neeche|niche)(?:\s+{_DO})?",
     "scroll down"),
    (rf"(?:upar|uper|oopar)\s+(?:scroll\s+)?(?:{_DO}|jao)|scroll\s+(?:upar|uper)(?:\s+{_DO})?",
     "scroll up"),
    (r"(?:wapas|vapas|wapis|peeche|piche)\s+(?:jao|chalo)", "go back"),
    (rf"(?:page\s+)?(?:refresh|reload)\s+{_DO}", "refresh the page"),
    (rf"(?:ek\s+)?screenshot\s+(?:lo|le lo|lelo|lena|{_DO})", "take a screenshot"),
    (rf"(?:laptop|computer|screen|pc)\s+(?:ko\s+)?(?:lock|band)\s+{_DO}|lock\s+{_DO}", "\0lock"),
    (r"(?:kitne|kitna)\s+baj[ea]\s+(?:hain|hai|he|h)|(?:time|samay)\s+(?:kya\s+)?(?:hua|hai)"
     r"(?:\s+(?:hai|hain))?|kya\s+(?:time|samay)\s+(?:hua\s+)?hai", "what time is it"),
    (r"(?:aaj\s+)?(?:ki\s+)?(?:taaza\s+)?(?:khabar|khabre|khabrein|news|samachar)"
     r"(?:\s+(?:sunao|batao|kya hai|kya hain))?", "read the news"),
    (rf"(?:(?P<x>\w+(?:\s\w+)?)\s+(?:ka|mein|me)\s+)?{_DAY}(?:ka\s+)?(?:mausam|weather)"
     r"(?:\s+(?:kaisa|kya))?(?:\s+(?:hai|he|rahega|hoga|batao))*", "\0weather"),
    (rf"{_DAY}(?:mujhe\s+)?{_PART}{_NUM}\s+baje\s+(?:mujhe\s+)?(?:ko\s+)?yaad\s+"
     r"(?:dilana|dilao|dila dena|dila do)(?:\s+(?:ki|ke|that))?[\s,]+(?P<x>.+)", "\0remind"),
    (rf"(?:mujhe\s+)?{_DAY}{_PART}{_NUM}\s+baje\s+(?P<x>.+?)\s+(?:ka|ki|ke liye|ko)\s+yaad\s+"
     r"(?:dilana|dilao|dila dena|dila do)", "\0remind"),
    (rf"(?:mujhe\s+)?{_NUM}\s+(?P<u>minute|minat|ghante|ghanta)\s+(?:mein|me|baad)\s+"
     r"yaad\s+(?:dilana|dilao|dila dena|dila do)(?:\s+(?:ki|ke))?[\s,]+(?P<x>.+)", "\0remind_in"),
    (rf"(?:mujhe\s+)?{_DAY}{_PART}{_NUM}\s+baje\s+(?:mujhe\s+)?(?:utha(?:na|o| dena| do)|"
     r"jaga(?:na|o| dena| do)|(?:ka\s+)?alarm\s+(?:lagao|laga do|set karo|set kar do))", "\0wake"),
    (rf"meri\s+list\s+(?:mein|me)\s+(?P<x>.+?)\s+(?:daalo|dalo|add\s+{_DO}|likho|jodo)",
     "add {x} to my list"),
    (r"meri\s+list\s+(?:sunao|padho|batao|dikhao)", "read my list"),
    (rf"(?P<p>google|youtube|chrome|spotify)\s+{_ON}\s+(?P<x>.+?)\s+(?:search\s+{_DO}|dhundo|"
     r"dhoondo|khojo)", "search {x} on {p}"),
    (rf"(?P<x>.+?)\s+(?P<p>google|youtube|chrome|spotify)\s+{_ON}\s+(?:search\s+{_DO}|dhundo|"
     r"dhoondo|khojo)", "search {x} on {p}"),
    (rf"(?P<x>.+?)\s+(?:search\s+{_DO}|dhundo|dhoondo|khojo)", "search for {x}"),
    (rf"(?P<p>spotify|youtube)\s+{_ON}\s+(?P<x>.+?)\s+{_PLAY}", "play {x} on {p}"),
    (rf"(?P<x>.+?)\s+(?P<p>spotify|youtube)\s+{_ON}\s+{_PLAY}", "play {x} on {p}"),
    (rf"(?:koi\s+|ek\s+)?(?:accha\s+)?(?:gaana|gana|gaane|gane|music)\s+{_PLAY}",
     "play some music"),
    (rf"(?P<x>.+?)\s+(?:ka\s+|ke\s+|ki\s+|wala\s+)?(?:gaana|gana|gaane|gane|song)\s+{_PLAY}",
     "play {x}"),
    (rf"(?P<x>.+?)\s+(?:bajao|baja do|bajana|bajaiye|play\s+{_DO})", "play {x}"),
    (rf"(?P<x>.+?)\s+(?:ko\s+)?(?:minimi[sz]e|chota|chhota)\s+{_DO}", "minimize {x}"),
    (rf"(?P<x>.+?)\s+(?:ko\s+)?(?:maximi[sz]e|bada)\s+{_DO}", "maximize {x}"),
    (rf"(?P<x>.+?)\s+(?:ko\s+)?(?:band|close)\s+{_DO}", "close {x}"),
    (rf"(?P<x>.+?)\s+(?:ko\s+)?(?:{_OPEN}|chalao|chala do)", "open {x}"),
)
_RULES = [
    (re.compile(rf"^{_LEAD}(?:{shape}){_TAIL}$", re.IGNORECASE), english)
    for shape, english in _SHAPES
]
# "mat" means "do not": such a sentence is never turned into a request.
_NO_RE = re.compile(r"\b(?:mat|nahi|nahin|na karo|kyu|kyun|kyon|kaise)\b|मत|नहीं|क्यों|कैसे",
                    re.IGNORECASE)


def to_latin(text: str) -> str:
    """Write the known Hindi words in Latin letters. Unknown words stay as they are."""
    if not re.search(r"[\u0900-\u097f]", text):
        return text
    text = _WAKE_SCRIPT_RE.sub("Hey Jarvis, ", text.replace("।", "."))
    return _SCRIPT_RE.sub(lambda m: _SCRIPT[m.group(0)], text)


def _time(m: re.Match[str]) -> str:
    said = m["n"].lower()
    clock = f"at {_NUMBERS.get(said, said)}"
    if part := (m.groupdict().get("part") or "").lower():
        clock += f" {_PARTS[part]}"
    # "kal" is also "yesterday", but a reminder can only be for tomorrow.
    return clock + (" tomorrow" if (m.groupdict().get("day") or "").lower() == "kal" else "")


def to_english(text: str) -> str:
    """The English request, or "" when this is not one of the known Hindi ones."""
    latin = re.sub(r"\s+", " ", to_latin(text)).strip(" .!,")
    if latin.endswith("?") and not re.search(r"\b(?:hai|hain|kya|kitne)\b", latin, re.IGNORECASE):
        return ""
    latin = latin.rstrip(" ?")
    if _NO_RE.search(latin):
        return ""
    for shape, english in _RULES:
        m = shape.match(latin)
        if m is None:
            continue
        if english == "\0lock":
            # "band karo" is "switch off", which JARVIS does not do.
            return "lock the laptop" if re.search(r"\block\b", latin, re.IGNORECASE) else ""
        if english == "\0weather":
            place = f" in {m['x']}" if m["x"] and m["x"].lower() not in {"aaj", "kal"} else ""
            day = " tomorrow" if re.search(r"\bkal\b", latin, re.IGNORECASE) else ""
            return f"what is the weather{day}{place}"
        if english == "\0remind":
            return f"remind me {_time(m)} to {m['x']}"
        if english == "\0remind_in":
            unit = "minutes" if m["u"].lower().startswith("min") else "hours"
            return f"remind me in {_NUMBERS.get(m['n'].lower(), m['n'])} {unit} to {m['x']}"
        if english == "\0wake":
            return f"wake me {_time(m)}"
        named = {k: v for k, v in m.groupdict().items() if v}
        return english.format(**named)
    return ""
