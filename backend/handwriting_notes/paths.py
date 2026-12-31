"""Where the app keeps its data: %LOCALAPPDATA%\\HandwritingNotes on Windows.

Set HWN_DATA_DIR to use another folder (tests do this).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def data_dir() -> Path:
    env = os.environ.get("HWN_DATA_DIR")
    if env:
        p = Path(env)
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        p = Path(base) / "HandwritingNotes"
    else:
        p = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "HandwritingNotes"
    p.mkdir(parents=True, exist_ok=True)
    return p
