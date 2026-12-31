import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from handwriting_notes.__main__ import StartupError, bind_socket, check_data_dir, main

BACKEND = Path(__file__).resolve().parents[1]


def test_bind_socket_picks_free_local_port():
    a, b = bind_socket(0), bind_socket(0)
    try:
        assert a.getsockname()[0] == "127.0.0.1" and b.getsockname()[0] == "127.0.0.1"
        assert a.getsockname()[1] > 0 and a.getsockname()[1] != b.getsockname()[1]
        # The port is ours from the moment it is chosen: nobody else can bind it.
        with pytest.raises(StartupError):
            bind_socket(a.getsockname()[1])
    finally:
        a.close()
        b.close()


def test_port_released_after_close():
    s = bind_socket(0)
    port = s.getsockname()[1]
    s.close()
    again = bind_socket(port)
    again.close()


def test_data_dir_that_is_a_file(tmp_path):
    f = tmp_path / "file.txt"
    f.write_text("x")
    with pytest.raises(StartupError, match="cannot be used"):
        check_data_dir(f)


def test_main_reports_startup_failure(tmp_path, capsys):
    f = tmp_path / "not-a-folder"
    f.write_text("x")
    assert main(["--data-dir", str(f), "--no-browser"]) == 1
    assert "could not start" in capsys.readouterr().err


def test_main_port_in_use(tmp_path, capsys):
    s = bind_socket(0)
    try:
        assert main(["--data-dir", str(tmp_path / "d"), "--no-browser", "--port", str(s.getsockname()[1])]) == 1
    finally:
        s.close()
    assert "not available" in capsys.readouterr().err


def test_shutdown_cancels_jobs_and_removes_temp(data_dir):
    """Closing the app (lifespan shutdown) stops running jobs and deletes temporary files."""
    from synth import make_sheet
    from test_api import BASE, ORDER, png_bytes, wait

    from handwriting_notes.api import create_app

    app = create_app(data_dir)
    with TestClient(app, base_url=BASE) as c:
        sid = c.post("/api/styles", json={"name": "S"}).json()["id"]
        sheet = png_bytes(make_sheet(ORDER, samples=2))
        wait(c, c.post(f"/api/styles/{sid}/sheets", files={"file": ("s.png", sheet, "image/png")}).json()["id"])
        tmp = app.state.hwn.tmp
        job = c.post("/api/render", json={"style_id": sid, "text": "hello world " * 20000}).json()
        time.sleep(0.5)
        assert tmp.exists()
    j = app.state.hwn.jobs.get(job["id"])
    assert j.state == "cancelled"
    assert not tmp.exists()


def _start(tmp_path: Path, name: str) -> tuple[subprocess.Popen, int, Path]:
    temp = tmp_path / f"temp-{name}"
    temp.mkdir()
    env = {**os.environ, "TEMP": str(temp), "TMP": str(temp), "PYTHONUNBUFFERED": "1"}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    proc = subprocess.Popen(
        [sys.executable, "-m", "handwriting_notes", "--no-browser", "--data-dir", str(tmp_path / "data")],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=flags,
    )
    end = time.time() + 60
    lines = []
    while time.time() < end:
        line = proc.stdout.readline()
        if not line:
            break
        lines.append(line)
        m = re.search(r"running at http://127\.0\.0\.1:(\d+)/", line)
        if m:
            return proc, int(m.group(1)), temp
    proc.kill()
    raise AssertionError("server did not start:\n" + "".join(lines))


def _ctrl_c(proc: subprocess.Popen) -> None:
    if sys.platform == "win32":
        proc.send_signal(signal.CTRL_BREAK_EVENT)  # Ctrl+C cannot be sent to another console group
    else:
        proc.send_signal(signal.SIGINT)


def test_two_copies_and_clean_exit(tmp_path):
    a, port_a, temp_a = _start(tmp_path, "a")
    b, port_b, temp_b = _start(tmp_path, "b")
    try:
        assert port_a != port_b
        for port in (port_a, port_b):
            r = httpx.get(f"http://127.0.0.1:{port}/api/health", trust_env=False)
            assert r.status_code == 200
        # The server refuses requests made through another host name.
        r = httpx.get(f"http://127.0.0.1:{port_a}/api/health", headers={"Host": "evil.example"}, trust_env=False)
        assert r.status_code == 403
        assert any(temp_a.iterdir())  # the running app keeps its temp folder here
    finally:
        for p in (a, b):
            _ctrl_c(p)
        codes = [p.wait(timeout=30) for p in (a, b)]
        out = a.stdout.read() + b.stdout.read()
    assert codes == [0, 0], out
    assert "has stopped" in out
    assert list(temp_a.iterdir()) == [] and list(temp_b.iterdir()) == []
    for port in (port_a, port_b):
        with pytest.raises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1).close()


def test_idle_exit(tmp_path):
    """With --idle-exit, the app closes itself when no page has called in."""
    temp = tmp_path / "t"
    temp.mkdir()
    env = {**os.environ, "TEMP": str(temp), "TMP": str(temp), "PYTHONUNBUFFERED": "1"}
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "handwriting_notes",
            "--no-browser",
            "--idle-exit",
            "0.05",
            "--data-dir",
            str(tmp_path / "d"),
        ],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        code = proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise
    out = proc.stdout.read()
    assert code == 0, out
    assert "No page open" in out and "has stopped" in out
    assert list(temp.iterdir()) == []
