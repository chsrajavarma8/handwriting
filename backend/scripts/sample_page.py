# ruff: noqa: E501
"""Render a sample page from the local library for visual review.

Usage: python scripts/sample_page.py <data dir> <out.png> [paper] [preset] [seed]
"""

import sys
import time
from pathlib import Path

import cv2

from handwriting_notes.engine.glyphset import GlyphSet
from handwriting_notes.engine.layout import plan_document
from handwriting_notes.engine.render import render_page
from handwriting_notes.engine.settings import RenderSettings, apply_preset
from handwriting_notes.library.store import Library

TEXT = """# Basic Networking Commands

Aim: To study and execute basic networking commands in Windows. These notes cover the tools used every day to check a network connection and find faults quickly.

## 1. IPCONFIG

Displays the basic TCP-IP network configuration of the computer.
- ipconfig shows the address and gateway
- ipconfig -all shows every adapter in full detail
- ipconfig -release and ipconfig -renew get a new address

## 2. PING

Check whether another computer or server is reachable over a network. It sends small packets and waits for each reply.
1. ping google.com
2. ping -t google.com sends packets until you stop it
3. ping -n 5 google.com sends 5 packets
4. ping -a 8.8.8.8 resolves the IP address into a host name

## 3. TRACERT

Traces the path taken by data packets from the source to the destination. Each hop is a router on the way. A slow hop shows where the delay is. Quick brown foxes jump over the lazy dog: Jumping Zebras Quickly Vex Wiry Kangaroos 0123456789.
"""

data, out = Path(sys.argv[1]), sys.argv[2]
paper = sys.argv[3] if len(sys.argv) > 3 else "ruled"
preset = sys.argv[4] if len(sys.argv) > 4 else "natural"
seed = int(sys.argv[5]) if len(sys.argv) > 5 else 7
lib = Library(data)
gs = GlyphSet.from_library(lib, lib.list_styles()[0]["id"])
s = apply_preset(RenderSettings(paper=paper, seed=seed), preset)
t = time.time()
plan = plan_document(TEXT, gs, s)
t1 = time.time()
img = render_page(plan, 0, gs, s)
t2 = time.time()
print(f"pages={plan.page_count} missing={dict(plan.missing)} layout={t1 - t:.2f}s render={t2 - t1:.2f}s")
cv2.imwrite(out, cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
