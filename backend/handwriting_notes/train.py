"""Train a handwriting style from written pages: python -m handwriting_notes.train

    python -m handwriting_notes.train "My handwriting" path/to/pages

Every picture or PDF in the folder needs a transcript next to it with the same
name and the extension .txt (for a PDF, separate pages with a line
'=== page ==='). Write the text exactly as it is written on the page, line by
line. Put ~~ in place of a word you cannot read or that is crossed out.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .library.store import Library, LibraryError
from .library.training import inputs_from_folder, train
from .paths import data_dir


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m handwriting_notes.train", description=__doc__.splitlines()[0])
    ap.add_argument("style", help="Name or number of the style to train (it is created if it does not exist)")
    ap.add_argument("folder", type=Path, help="Folder of page pictures or PDFs with .txt transcripts")
    ap.add_argument("--data-dir", type=Path, default=None, help="Library folder (default: the app's)")
    ap.add_argument("--debug", type=Path, default=None, help="Write alignment pictures to this folder")
    ap.add_argument("--max-per-char", type=int, default=16, help="New samples kept per character (default 16)")
    ap.add_argument("--forget", action="store_true", help="First remove everything learned from pages before")
    a = ap.parse_args(argv)
    lib = Library(a.data_dir or data_dir())
    try:
        styles = lib.list_styles()
        match = [s for s in styles if str(s["id"]) == a.style or s["name"].lower() == a.style.lower()]
        sid = match[0]["id"] if match else lib.create_style(a.style)
        if a.forget:
            print(f"Removed {lib.forget_pages(sid)} samples learned from pages before.")
        pages, skipped = inputs_from_folder(a.folder)
        for s in skipped:
            print(f"Skipped {s['file']}: {s['reason']}")
        if not pages:
            print("Nothing to learn from.", file=sys.stderr)
            return 1

        def progress(done: int, total: int, msg: str) -> None:
            print(f"[{done}/{total}] {msg}", flush=True)

        rep = train(lib, sid, pages, max_per_char=a.max_per_char, progress=progress, debug_dir=a.debug)
    except LibraryError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        lib.close()
    for p in rep.pages:
        print(f"{p.name}: {p.message}")
    print(f"Kept {rep.kept} of {rep.candidates} characters ({rep.dropped} dropped as unlike the rest).")
    print("Per character: " + " ".join(f"{c}={n}" for c, n in rep.per_char.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
