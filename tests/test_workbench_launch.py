"""Exercise real loopback startup without opening a browser on the user's desktop."""

import socket
import threading
import urllib.request
import webbrowser

import pytest
import uvicorn

from symscore.cli import main


def test_browser_receives_ready_loopback_endpoint(monkeypatch):
    results = []
    running = []
    run = uvicorn.Server.run

    def record(server, *args, **kw):
        running.append(server)
        watchdog = threading.Timer(15, lambda: setattr(server, "should_exit", True))
        watchdog.start()
        try:
            return run(server, *args, **kw)
        finally:
            watchdog.cancel()

    def visit(url):
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(url, timeout=5) as response:
                results.append((url, response.status, b"studioVersion" in response.read()))
        finally:
            running[0].should_exit = True

    monkeypatch.setattr(uvicorn.Server, "run", record)
    monkeypatch.setattr(webbrowser, "open", visit)
    assert main(["ui", "--open-browser", "--port", "0"]) == 0
    assert len(results) == 1
    url, status, visible = results[0]
    assert url.startswith("http://127.0.0.1:") and ":0/" not in url
    assert status == 200 and visible


def test_desktop_process_uses_its_own_health_and_exits_when_owner_closes(tmp_path):
    import json
    import os
    import subprocess
    import sys
    import time
    import uuid
    from pathlib import Path

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    session = uuid.uuid4().hex
    env = dict(os.environ, SYMSCORE_DATA_DIR=str(tmp_path), GM_DESKTOP_SESSION=session,
               PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    url = f"http://127.0.0.1:{port}/api/health"
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with subprocess.Popen([sys.executable, "-m", "symscore.web.desktop", "--port", str(port)],
                          stdin=subprocess.PIPE, env=env) as child:
        try:
            info = None
            timeout = time.monotonic() + 25
            while child.poll() is None and time.monotonic() < timeout:
                try:
                    with local.open(url, timeout=0.7) as res:
                        info = json.load(res)
                    break
                except OSError:
                    time.sleep(.12)
            assert info is not None and info["ok"] and info["desktop_session"] == session
            print("ready", child.pid, info["pid"])
        finally:
            child.stdin.close()
        assert child.wait(timeout=8) == 0
        with pytest.raises(OSError):
            local.open(url, timeout=.5)


def test_port_in_use_never_opens_an_unrelated_service(monkeypatch):
    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen(1)
        with pytest.raises(SystemExit) as failed:
            main(["ui", "--open-browser", "--port", str(other.getsockname()[1])])
        assert failed.value.code != 0
        assert opened == []


def test_cli_never_overwrites_its_own_input(tmp_path):
    import pytest

    from symscore.jianpu import jianpu_to_musicxml

    path = tmp_path / "Rehearsal.musicxml"
    original = jianpu_to_musicxml("1=C 4/4 | 1 2 3 4 |")
    path.write_bytes(original)
    for command in [
        ["transpose", str(path), "-m3", "-o", str(path)],
        ["to-jianpu", str(path), "--svg", str(path)],
        ["clef", str(path), "bass", "-o", str(path)],
        ["markings", str(path), "-o", str(path)],
    ]:
        with pytest.raises(SystemExit) as exit_info:
            main(command)
        assert exit_info.value.code == 2
        assert path.read_bytes() == original
