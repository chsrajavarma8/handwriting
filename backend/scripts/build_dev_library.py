"""Build the developer's local library from the files in ../handwriting.

Scans the letter sheet, then takes punctuation from a page of notes by
labelling the marks by their position on that page (what the "Label this
character" screen does), and dismisses everything else on the page.
Usage: python scripts/build_dev_library.py <data dir>
"""

import sys
from pathlib import Path

from handwriting_notes.library.store import Library

root = Path(__file__).resolve().parents[2]
lib = Library(Path(sys.argv[1]))
styles = {s["name"]: s["id"] for s in lib.list_styles()}
sid = styles.get("My handwriting") or lib.create_style("My handwriting")
print(lib.scan_folder(sid, root / "handwriting").as_dict()["messages"])
page = root / "handwriting_pages" / "notes_page.jpeg"
if page.exists() and not any(s["path"].endswith("notes_page.jpeg") for s in lib.sources(sid)):
    lib.add_file(sid, page.name, page.read_bytes())
    src = [s for s in lib.sources(sid) if s["path"].endswith("notes_page.jpeg")][0]
    seq = {g["seq"]: g["id"] for g in lib.glyphs(sid, "unlabeled") if g["source_id"] == src["id"]}
    for n in (311, 342, 405, 456):
        lib.label_glyph(seq[n], ".")
    for n in (303, 314, 334, 365):
        lib.label_glyph(seq[n], "-")
    lib.merge_glyphs([seq[32], seq[33]], ":")
    print("dismissed", lib.dismiss_unlabeled(sid, src["id"]))
st = lib.stats(sid)
print("samples", st["samples"], "characters", st["characters"])
print("missing", "".join(st["missing"]))
print("metrics", st["metrics"])
