"""Durable single-command QA self-verification script for Symphony Score Studio."""

from __future__ import annotations

import json
import os
import socket
import tempfile
import uuid
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def check_workbench(python: list[str]) -> None:
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        port = candidate.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    session = uuid.uuid4().hex
    root = tempfile.mkdtemp(prefix="scratch_smoke_", dir=ROOT)
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    env = dict(os.environ, SYMSCORE_DATA_DIR=root, GM_DESKTOP_SESSION=session, PYTHONPATH=str(ROOT / "src"))
    with subprocess.Popen(
        [*python, "-m", "symscore.web.desktop", "--port", str(port)],
        cwd=ROOT, env=env, stdin=subprocess.PIPE,
    ) as server:
        try:
            deadline = time.monotonic() + 30
            while True:
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Local QA server failed to start")
                try:
                    with local.open(url + "/api/health", timeout=1) as response:
                        health = json.load(response)
                except OSError:
                    time.sleep(.15)
                    continue
                if health.get("desktop_session") != session or health.get("ok") is not True:
                    raise RuntimeError("Unexpected service on the QA port")
                break
            with local.open(url + "/api/status", timeout=10) as response:
                status = json.load(response)
            if status.get("offline_verovio") is not True or status.get("jianpu_omr_available") is not True:
                raise RuntimeError("Missing local workbench capability")
            with local.open(url + "/", timeout=5) as response:
                html = response.read().decode("utf-8")
            if "Symphony Score Studio" not in html or 'id="btnRunOmr"' not in html:
                raise RuntimeError("Missing workbench UI")
            print(f"Verified owned loopback service at {url} and {len(html)} HTML characters")
        finally:
            server.stdin.close()
            try:
                code = server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
                raise
        if code != 0:
            raise RuntimeError(f"QA server exit {code}")
    try:
        with local.open(url + "/api/health", timeout=1) as response:
            if json.load(response).get("desktop_session") == session:
                raise RuntimeError("QA worker remained alive")
    except OSError:
        pass
    print("Verified QA worker exit")


def main() -> int:
    python = [sys.executable] if Path(sys.prefix).resolve() == (ROOT / ".venv").resolve() else [
        "uv", "run", "--locked", "python"
    ]
    print("1/3 Checking local engine status", flush=True)
    subprocess.run([*python, "-m", "symscore.cli", "doctor"], cwd=ROOT, check=True)
    print("2/3 Running tests in an isolated profile", flush=True)
    tests = subprocess.run([*python, "-m", "pytest", "tests", "-q", "-ra"], cwd=ROOT, check=False)
    if tests.returncode:
        return tests.returncode
    print("3/3 Checking the local server and workbench page", flush=True)
    check_workbench(python)
    print("Selected QA checks passed. Review any skipped tests above.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
