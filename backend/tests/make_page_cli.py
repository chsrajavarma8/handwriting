"""Write a synthetic written page and its transcript (text drawn in code, no real handwriting).

Usage: python tests/make_page_cli.py <out.png>   (also writes <out>.txt)
"""

import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).parent))

from synth_pages import page  # noqa: E402

LINES = ["the quick brown fox jumps", "over the lazy dog again", "pack my box with five dozen"]

if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    rgba, _ = page(LINES, joined=True)
    ok, buf = cv2.imencode(".png", cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA))
    out.write_bytes(buf.tobytes())
    out.with_suffix(".txt").write_text("\n".join(LINES), encoding="utf-8")
    print(out)
