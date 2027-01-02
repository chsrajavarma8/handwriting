"""Start the app: ``python -m handwriting_notes`` (or the packaged Handwriting Notes.exe).

The server listens on 127.0.0.1 only. The operating system picks a free port
on a socket we bind ourselves and hand to Uvicorn, so no other program can take
the port between choosing and binding. The app opens in its own window once the
server answers (or in the default browser with --browser, or without WebView2).
Ctrl+C (or "Quit" in the app) stops running jobs, removes temporary files and
releases the port.
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import signal
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

from . import APP_NAME, __version__

log = logging.getLogger("handwriting_notes")
EXIT_OK, EXIT_STARTUP = 0, 1


class StartupError(Exception):
    """Something stops the app starting; the message is for people."""


def windowed() -> bool:
    """True when there is no console (the packaged app): stdout/stderr are None."""
    return sys.stdout is None or sys.stderr is None


def setup_logging(data: Path | None) -> Path | None:
    """Log to the console, or to a file in the data folder when there is no console."""
    handlers: list[logging.Handler] = []
    log_file = None
    if windowed():
        base = data or Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "HandwritingNotes"
        (base / "logs").mkdir(parents=True, exist_ok=True)
        log_file = base / "logs" / "app.log"
        stream = open(log_file, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - lives as long as the app
        # Libraries that print (or Uvicorn's handlers) must not crash on None.
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream
        handlers.append(logging.StreamHandler(stream))
    else:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers, force=True
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return log_file


def show_error(message: str) -> None:
    log.error(message)
    if windowed() and sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x10)  # MB_ICONERROR
        except Exception:  # noqa: BLE001
            pass
    else:
        print(f"{APP_NAME} could not start: {message}", file=sys.stderr)


def bind_socket(port: int = 0) -> socket.socket:
    """A listening-ready socket on 127.0.0.1. Port 0 lets the OS choose a free one."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        # Nobody else may bind this port while we hold it.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError as exc:
        sock.close()
        raise StartupError(f"Port {port} on 127.0.0.1 is not available ({exc.strerror or exc}).") from exc
    sock.set_inheritable(True)
    return sock


def check_data_dir(path: Path) -> Path:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.write_text("ok")
        probe.unlink()
    except OSError as exc:
        raise StartupError(
            f"The data folder {path} cannot be used ({exc.strerror or exc}). "
            "Check that it is not a file and that you can write to it."
        ) from exc
    return path


def frontend_dir() -> Path | None:
    """The built frontend: bundled next to the app when packaged, else frontend/dist in the repo."""
    env = os.environ.get("HWN_STATIC_DIR")
    candidates = [Path(env)] if env else []
    if getattr(sys, "frozen", False):
        candidates.append(Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "frontend")
    candidates.append(Path(__file__).resolve().parents[2] / "frontend" / "dist")
    for c in candidates:
        if (c / "index.html").is_file():
            return c
    return None


def wait_then_open(url: str, server, open_browser: bool, timeout: float = 30.0) -> None:
    import httpx

    end = time.time() + timeout
    while time.time() < end and not server.should_exit:
        try:
            if httpx.get(url + "api/health", timeout=1.0, trust_env=False).status_code == 200:
                log.info("Ready at %s", url)
                print(f"{APP_NAME} is running at {url}  (press Ctrl+C to quit)", flush=True)
                if open_browser:
                    webbrowser.open(url)
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)


def idle_watch(app, server, seconds: float, every: float = 5.0) -> None:
    """Stop the server when no page has called in for ``seconds`` and no job is running.

    The open page sends a heartbeat every minute, so this only fires after the
    browser tab is closed.
    """
    while not server.should_exit:
        time.sleep(every)
        state = getattr(app.state, "hwn", None)
        busy = bool(state and state.jobs.active())
        if not busy and time.monotonic() - app.state.last_request > seconds:
            log.info("No page open for %.0f minutes: closing.", seconds / 60)
            server.should_exit = True


def make_server(config):
    import uvicorn

    class AppServer(uvicorn.Server):
        """Ctrl+C / Ctrl+Break / SIGTERM ask for a clean stop; the process then exits normally.

        (Uvicorn re-raises the signal after shutting down, which on Windows ends the
        process with code 3 before our clean-up messages.)
        """

        @contextlib.contextmanager
        def capture_signals(self):
            if threading.current_thread() is not threading.main_thread():
                yield
                return
            sigs = [signal.SIGINT, signal.SIGTERM] + ([signal.SIGBREAK] if sys.platform == "win32" else [])
            old = {sig: signal.signal(sig, self._on_signal) for sig in sigs}
            try:
                yield
            finally:
                for sig, handler in old.items():
                    signal.signal(sig, handler)

        def _on_signal(self, _sig, _frame):
            if self.should_exit:  # second press: stop waiting for connections
                self.force_exit = True
            self.should_exit = True

    return AppServer(config)


def run_in_window(app, server, sock: socket.socket, url: str) -> bool:
    """Serve from a thread and show the app's window until it is closed.

    Returns False, with the server not started, when windows cannot be shown.
    """
    from . import window

    try:
        import webview  # noqa: F401 - a broken install shows up here, before the server starts
    except Exception:  # noqa: BLE001
        log.exception("The app window is not available; using the browser.")
        return False
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, name="server")
    thread.start()
    try:
        while not server.started and thread.is_alive():
            time.sleep(0.02)
        if server.started:
            log.info("Ready at %s", url)
            try:
                window.show(
                    url,
                    busy=lambda: bool(app.state.hwn.jobs.active()),
                    stopped=lambda: server.should_exit or not thread.is_alive(),
                )
            except Exception:  # noqa: BLE001 - keep the app usable
                log.exception("The app window failed; using the browser.")
                webbrowser.open(url)
                idle_watch(app, server, 15 * 60)
    finally:
        server.should_exit = True
        thread.join(30)
    return True


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="handwriting_notes", description=f"{APP_NAME} {__version__}")
    p.add_argument("--port", type=int, default=0, help="port on 127.0.0.1 (default: any free port)")
    p.add_argument("--browser", action="store_true", help="open in the default browser, not in a window")
    p.add_argument("--no-browser", action="store_true", help="only run the server: no window and no browser")
    p.add_argument("--data-dir", type=Path, default=None, help="where styles are stored")
    p.add_argument(
        "--idle-exit",
        type=float,
        default=15.0 if getattr(sys, "frozen", False) else 0.0,
        metavar="MINUTES",
        help="without a window: quit after this many minutes with no open page and no running job (0 = never; "
        "default 15 for the packaged app, which has no console window)",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.data_dir is not None:
        os.environ["HWN_DATA_DIR"] = str(args.data_dir)
    try:
        setup_logging(args.data_dir)
    except OSError as exc:
        show_error(f"Cannot write the log file: {exc}")
        return EXIT_STARTUP
    sock = None
    try:
        import uvicorn

        from .api import create_app
        from .paths import data_dir

        data = check_data_dir(args.data_dir or _default_data_dir(data_dir))
        sock = bind_socket(args.port)
        port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}/"
        static = frontend_dir()
        if static is None:
            log.warning("The frontend is not built; only the API is available. Run: npm run build (in frontend/)")
        holder: dict = {}

        def quit_app():
            holder["server"].should_exit = True

        app = create_app(data, static_dir=static, on_quit=quit_app)
        config = uvicorn.Config(app, log_config=None, log_level="info", access_log=False, timeout_graceful_shutdown=5)
        server = make_server(config)
        holder["server"] = server
        log.info("%s %s starting on %s, data in %s", APP_NAME, __version__, url, data)
        from . import window

        own_window = not args.no_browser and not args.browser and window.available()
        if own_window:
            own_window = run_in_window(app, server, sock, url)
        if not own_window:
            open_browser = not args.no_browser
            threading.Thread(target=wait_then_open, args=(url, server, open_browser), daemon=True).start()
            if args.idle_exit > 0:
                threading.Thread(target=idle_watch, args=(app, server, args.idle_exit * 60), daemon=True).start()
            server.run(sockets=[sock])
        if not server.started:
            raise StartupError("The server stopped during start-up. See the log for details.")
        log.info("Stopped cleanly.")
        print(f"{APP_NAME} has stopped.", flush=True)
        return EXIT_OK
    except StartupError as exc:
        show_error(str(exc))
        return EXIT_STARTUP
    except KeyboardInterrupt:
        return EXIT_OK
    except Exception as exc:  # noqa: BLE001 - last resort: a readable message, not a trace
        log.exception("start-up failed")
        show_error(f"Unexpected problem: {exc}")
        return EXIT_STARTUP
    finally:
        if sock is not None:
            sock.close()


def _default_data_dir(fn) -> Path:
    try:
        return fn()
    except OSError as exc:
        raise StartupError(f"Cannot create the data folder: {exc}") from exc


if __name__ == "__main__":
    sys.exit(main())
