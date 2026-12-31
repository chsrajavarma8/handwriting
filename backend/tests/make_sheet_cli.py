"""Write a synthetic handwriting sheet (shapes drawn in code, no real handwriting).

Usage: python tests/make_sheet_cli.py <out.png> [samples]
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from synth import make_sheet, save_png  # noqa: E402

ORDER = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890"

if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    save_png(make_sheet(ORDER, samples=int(sys.argv[2]) if len(sys.argv) > 2 else 3), out)
    print(out)
