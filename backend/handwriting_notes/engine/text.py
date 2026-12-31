"""Parse editor text into blocks.

Plain markup, easy to type::

    # Heading
    ## Subheading
    - bullet  (also * or •; indent with 2 spaces to nest)
    1. numbered item  (or 1) item)
    Ordinary lines. A single line break is kept as a line break.
    An empty line starts a new paragraph.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_TYPO = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u2032": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u2033": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u2010": "-",
        "\u2011": "-",
        "\u00a0": " ",
        "\u2009": " ",
        "\u202f": " ",
        "\t": "    ",
    }
)


def normalize(text: str) -> str:
    """Make typed text writable: straight quotes, plain dashes, no control characters."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u2026", "...")
    text = unicodedata.normalize("NFC", text).translate(_TYPO)
    return "".join(c for c in text if c == "\n" or (unicodedata.category(c)[0] != "C"))


@dataclass
class Block:
    kind: str  # para | h1 | h2 | bullet | number | blank
    lines: list[str] = field(default_factory=list)
    level: int = 0
    marker: str = ""
    blank_lines: int = 0  # for kind == blank: how many empty lines were typed


_BULLET = re.compile(r"^(\s*)[-*\u2022]\s+(.*)$")
_NUMBER = re.compile(r"^(\s*)(\d{1,4}|[a-zA-Z])([.)])\s+(.*)$")


def parse(text: str) -> list[Block]:
    blocks: list[Block] = []
    for raw in normalize(text).split("\n"):
        line = raw.rstrip()
        if not line.strip():
            if blocks and blocks[-1].kind == "blank":
                blocks[-1].blank_lines += 1
            else:
                blocks.append(Block("blank", blank_lines=1))
            continue
        if line.startswith("## ") or line.startswith("### "):
            blocks.append(Block("h2", [line.split(" ", 1)[1].strip()]))
            continue
        if line.startswith("# "):
            blocks.append(Block("h1", [line[2:].strip()]))
            continue
        m = _BULLET.match(line)
        if m and m.group(2).strip():
            blocks.append(Block("bullet", [m.group(2).strip()], level=min(4, len(m.group(1)) // 2)))
            continue
        m = _NUMBER.match(line)
        if m and m.group(4).strip() and (m.group(2).isdigit() or m.group(3) == ")"):
            blocks.append(
                Block(
                    "number", [m.group(4).strip()], level=min(4, len(m.group(1)) // 2), marker=m.group(2) + m.group(3)
                )
            )
            continue
        if blocks and blocks[-1].kind == "para":
            blocks[-1].lines.append(line.strip() if not line.startswith(" ") else line)
        else:
            blocks.append(Block("para", [line]))
    # Leading/trailing blank blocks carry no meaning.
    while blocks and blocks[0].kind == "blank":
        blocks.pop(0)
    while blocks and blocks[-1].kind == "blank":
        blocks.pop()
    return blocks


def words_of(text: str) -> list[str]:
    return [w for w in text.split(" ") if w]
