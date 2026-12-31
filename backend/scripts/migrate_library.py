"""Copy an existing library into the app's data folder. The original is left in place.

Usage: python scripts/migrate_library.py <old data folder> [target folder]

The target defaults to the app's data folder (%LOCALAPPDATA%\\HandwritingNotes on
Windows). Nothing is overwritten: if the target already has a library, the
script stops.
"""

import shutil
import sqlite3
import sys
from pathlib import Path

from handwriting_notes.paths import data_dir


def migrate(src: Path, dst: Path) -> None:
    if not (src / "library.db").is_file():
        raise SystemExit(f"No library.db in {src}")
    if (dst / "library.db").exists():
        raise SystemExit(f"{dst} already has a library; nothing was copied.")
    dst.mkdir(parents=True, exist_ok=True)
    # The SQLite backup API gives a consistent copy even with a WAL journal.
    with sqlite3.connect(src / "library.db") as a, sqlite3.connect(dst / "library.db") as b:
        a.backup(b)
    if (src / "styles").is_dir():
        shutil.copytree(src / "styles", dst / "styles", dirs_exist_ok=False)
    n = sum(1 for _ in (dst / "styles").rglob("*.png")) if (dst / "styles").exists() else 0
    print(f"Copied library from {src} to {dst} ({n} glyph files). The original is unchanged.")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    migrate(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else data_dir())
