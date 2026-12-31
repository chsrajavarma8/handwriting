"""Work out which character an image file holds from its name and folders.

Windows treats ``a.png`` and ``A.png`` as the same file, so letter case is
never taken from the file name alone. Case comes from an explicit word
(``upper_A.png``, ``lower_a.png``, ``A_upper.png``, ``cap_a.png``) or from a
folder called ``upper``/``lower`` (or ``capital``/``small``). A bare letter
such as ``a.png`` becomes a *suggestion* that the user confirms on the
"Label this character" screen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePath

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

SYMBOL_NAMES: dict[str, str] = {
    "period": ".",
    "dot": ".",
    "fullstop": ".",
    "full_stop": ".",
    "stop": ".",
    "point": ".",
    "comma": ",",
    "colon": ":",
    "semicolon": ";",
    "semi": ";",
    "exclamation": "!",
    "exclaim": "!",
    "exclamation_mark": "!",
    "bang": "!",
    "question": "?",
    "question_mark": "?",
    "qmark": "?",
    "apostrophe": "'",
    "single_quote": "'",
    "squote": "'",
    "quote": "'",
    "double_quote": '"',
    "dquote": '"',
    "quotes": '"',
    "quotation": '"',
    "hyphen": "-",
    "dash": "-",
    "minus": "-",
    "plus": "+",
    "equals": "=",
    "equal": "=",
    "slash": "/",
    "forward_slash": "/",
    "backslash": "\\",
    "lparen": "(",
    "left_paren": "(",
    "open_paren": "(",
    "paren_open": "(",
    "open_bracket": "(",
    "left_bracket": "(",
    "rparen": ")",
    "right_paren": ")",
    "close_paren": ")",
    "paren_close": ")",
    "close_bracket": ")",
    "right_bracket": ")",
    "lsquare": "[",
    "rsquare": "]",
    "lbrace": "{",
    "rbrace": "}",
    "at": "@",
    "hash": "#",
    "number_sign": "#",
    "pound": "#",
    "dollar": "$",
    "percent": "%",
    "ampersand": "&",
    "and": "&",
    "asterisk": "*",
    "star": "*",
    "underscore": "_",
    "less": "<",
    "less_than": "<",
    "greater": ">",
    "greater_than": ">",
    "tilde": "~",
    "caret": "^",
    "pipe": "|",
    "bar": "|",
    "backtick": "`",
    "grave": "`",
    "rupee": "₹",
    "euro": "€",
}
DIGIT_WORDS = {
    "zero": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
}
UPPER_WORDS = {"upper", "uppercase", "cap", "caps", "capital", "capitals", "big", "majuscule"}
LOWER_WORDS = {"lower", "lowercase", "small", "minuscule"}
DIGIT_FOLDERS = {"digits", "digit", "numbers", "number", "numerals"}
SYMBOL_FOLDERS = {"symbols", "symbol", "punctuation", "punct"}
# Filename-safe single characters accepted as they are.
SAFE_SINGLE = set("0123456789!#$%&'()+,-.;=@[]^_`{}~")


@dataclass(frozen=True)
class NameMatch:
    char: str | None  # the character, when known for sure
    suggestion: str | None  # a likely character that needs the user's confirmation
    sample: int  # sample number from the name (A_2.png -> 2), 1 if none
    reason: str


def _folder_hint(parts: list[str]) -> str | None:
    for p in reversed(parts):
        k = p.lower()
        if k in UPPER_WORDS or k in {"uppercase_letters", "capital_letters"}:
            return "upper"
        if k in LOWER_WORDS or k in {"lowercase_letters", "small_letters"}:
            return "lower"
        if k in DIGIT_FOLDERS:
            return "digit"
        if k in SYMBOL_FOLDERS:
            return "symbol"
    return None


def parse_name(path: str | PurePath, root: str | PurePath | None = None) -> NameMatch:
    """Map a file path to a character. See module docstring for the rules."""
    p = PurePath(path)
    rel_parts = list(PurePath(p).relative_to(root).parts[:-1]) if root else list(p.parts[:-1])
    folder = _folder_hint(rel_parts)
    stem = p.stem.strip()

    # Trailing sample number: A_2, a-3, comma (2), a 2
    sample = 1
    m = re.match(r"^(.+?)[ _\-]*\(?(\d{1,3})\)?$", stem)
    if m:
        head = m.group(1).strip(" _-")
        # "digit_5" names the digit 5; it is not sample 5 of "digit".
        if head and head.lower() not in {"digit", "num", "number", "d"}:
            stem, sample = head, int(m.group(2))
    if len(stem) > 1:
        stem = stem.strip(" _-") or stem
    words = [w for w in re.split(r"[ _\-]+", stem) if w]
    low = [w.lower() for w in words]

    # digit_5, num_5, 5
    if len(words) >= 2 and low[0] in {"digit", "num", "number", "d"} and len(words[1]) == 1 and words[1].isdigit():
        return NameMatch(words[1], None, sample, "digit name")
    if len(stem) == 1 and stem.isdigit():
        return NameMatch(stem, None, sample, "digit file name")
    if len(words) == 1 and low[0] in DIGIT_WORDS:
        return NameMatch(DIGIT_WORDS[low[0]], None, sample, "digit word")

    # Symbol words: comma.png, question_mark.png, symbol_comma.png
    joined = "_".join(low)
    for cand in (joined, "_".join(low[1:]) if len(low) > 1 else None):
        if cand and cand in SYMBOL_NAMES:
            return NameMatch(SYMBOL_NAMES[cand], None, sample, "symbol name")

    # Explicit case words: upper_A, A_upper, cap_a, lower_a, small_a, uc_a, lc_a
    if len(words) == 2:
        a, b = low
        letter = words[1] if len(words[1]) == 1 else words[0] if len(words[0]) == 1 else None
        word = a if letter == words[1] else b
        if letter and letter.isalpha():
            if word in UPPER_WORDS or word in {"uc", "u"}:
                return NameMatch(letter.upper(), None, sample, "case word in name")
            if word in LOWER_WORDS or word in {"lc", "l"}:
                return NameMatch(letter.lower(), None, sample, "case word in name")

    # Single character
    if len(stem) == 1:
        ch = stem
        if ch.isalpha():
            if folder == "upper":
                return NameMatch(ch.upper(), None, sample, "upper-case folder")
            if folder == "lower":
                return NameMatch(ch.lower(), None, sample, "lower-case folder")
            # Never trust file-name case on Windows: ask the user.
            return NameMatch(None, ch, sample, "letter case must be confirmed")
        if ch in SAFE_SINGLE:
            return NameMatch(ch, None, sample, "symbol file name")
    return NameMatch(None, None, sample, "name does not say which character")


def is_image(path: str | PurePath) -> bool:
    return PurePath(path).suffix.lower() in IMAGE_EXTS


# Character classes used for metrics and layout.
X_HEIGHT_CHARS = set("acemnorsuvwxz")
ASCENDER_CHARS = set("bdfhklt")
DESCENDER_CHARS = set("gjpqy")
CAPITALS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
DIGITS = set("0123456789")
# Marks that do not sit on the baseline: placement is relative to x-height.
HIGH_MARKS = set("'\"`^~*°")
MID_MARKS = set("-–—=+~")
BASE_MARKS = set(".,:;_")
