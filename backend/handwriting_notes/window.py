"""The app's own window (Windows): the page is shown by WebView2, which is part of Windows 11.

If WebView2 is missing, ``available()`` is False and the launcher uses the browser instead.
"""

from __future__ import annotations

import logging
import sys
import threading

from . import APP_NAME

log = logging.getLogger(__name__)
WEBVIEW2 = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def available() -> bool:
    if sys.platform != "win32":
        return False
    import importlib.util
    import winreg

    if importlib.util.find_spec("webview") is None:
        return False
    places = [
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\{WEBVIEW2}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\{WEBVIEW2}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\{WEBVIEW2}"),
    ]
    for root, key in places:
        try:
            with winreg.OpenKey(root, key) as k:
                if winreg.QueryValueEx(k, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            continue
    return False


def _sure_to_close() -> bool:
    import ctypes

    text = "Work is still running and will stop if you close the app. Close it anyway?"
    return ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, 0x4 | 0x30 | 0x40000) == 6  # yes/no, warning, on top


def show(url: str, busy, stopped) -> None:
    """Show the app and return when its window is closed. Must run on the main thread.

    ``busy()``: is a job running (asks before closing)? ``stopped()``: has the
    server ended (Quit app was used)? Then the window closes by itself.
    """
    import ctypes

    import webview

    # Its own taskbar button, not grouped with Python.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ChekuriSatyanarayanaRajaVarma.HandwritingNotes")
    webview.settings["ALLOW_DOWNLOADS"] = True  # asks where to save
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    window = webview.create_window(
        APP_NAME, url, width=1320, height=880, min_size=(420, 560), background_color="#E9EFF9", text_select=True
    )
    closed = threading.Event()

    def closing():
        return stopped() or not busy() or _sure_to_close()

    def watch():
        while not closed.wait(0.3):
            if stopped():
                window.destroy()
                return

    window.events.closing += closing
    window.events.closed += closed.set
    webview.start(watch, gui="edgechromium")
    closed.set()
