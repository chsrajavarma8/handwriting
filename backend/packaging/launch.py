"""Entry point for the packaged app (PyInstaller runs this file)."""

import multiprocessing
import sys

from handwriting_notes.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()  # page-writing processes start here and go no further
    sys.exit(main())
