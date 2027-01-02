"""End-to-end & adversarial security tests for External OMR Provider Protocol (v1)."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from symscore.external_omr import _resolve_cli_command, find_external_omr_provider, run_external_omr_provider
from symscore.omr import _run_cancellable_cmd
from symscore.web.app import app

MINIMAL_MUSICXML = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note>
    </measure>
  </part>
</score-partwise>
"""


def _make_scan_png(path: Path) -> Path:
    im = Image.new("RGB", (600, 200), (255, 255, 255))
    im.save(path)
    return path


def _make_two_page_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    for i in range(1, 3):
        p = doc.new_page(width=400, height=200)
        p.insert_text((30, 80), f"PAGE_{i}_MARKER")
    doc.save(path)
    doc.close()
    return path


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        r = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            encoding="mbcs",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return str(pid) in (r.stdout or "")
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def test_http_external_omr_provider_security_and_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[dict] = []
    slow_received = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            events.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})

            if self.path == "/v1/redirect":
                self.send_response(302)
                self.send_header("Location", "/v1/transcribe")
                self.end_headers()
                return
            if self.path == "/v1/slow":
                slow_received.set()
                time.sleep(5.0)
                return
            if self.path == "/v1/badxml":
                payload = json.dumps({"engine": "bad", "musicxml": "PK\x03\x04not-xml"}).encode("utf-8")
            elif self.path == "/v1/string_repairs":
                payload = json.dumps(
                    {"engine": "str-rep", "musicxml": MINIMAL_MUSICXML, "repairs_applied": "single-string"}
                ).encode("utf-8")
            else:
                payload = json.dumps(
                    {
                        "engine": "graceful-omr-pro-test",
                        "musicxml": MINIMAL_MUSICXML,
                        "confidence": [{"measure": 1, "score": 0.99}],
                    }
                ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    # Bind to 127.0.0.2 to verify genuine non-127.0.0.1 loopback proxy bypass (F27);
    # fall back to 127.0.0.1 on macOS where lo0 lacks secondary loopback aliases by default.
    bind_host = "127.0.0.2"
    try:
        server = ThreadingHTTPServer((bind_host, 0), Handler)
    except OSError:
        bind_host = "127.0.0.1"
        server = ThreadingHTTPServer((bind_host, 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        endpoint_with_secret_query = f"http://{bind_host}:{port}/v1/transcribe?api_key=leakme"
        endpoint = f"http://{bind_host}:{port}/v1/transcribe"
        monkeypatch.setenv("SYMSCORE_EXTERNAL_OMR_URL", endpoint_with_secret_query)
        monkeypatch.setenv("SYMSCORE_EXTERNAL_OMR_KEY", "secret-token-123")
        monkeypatch.delenv("SYMSCORE_EXTERNAL_OMR_CMD", raising=False)
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
        monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")

        # 1. /api/status redacts query credentials (F03) & roundtrip works across 127.0.0.2 bypassing dead proxy (F27)
        client = TestClient(app)
        status = client.get("/api/status").json()
        assert status["external_omr_available"] is True
        assert status["external_omr_provider"] == {"transport": "http", "endpoint": endpoint}
        assert "leakme" not in json.dumps(status)

        scan = _make_scan_png(tmp_path / "scan_p1.png")
        res = run_external_omr_provider(scan, tmp_path / "out", pages=[1], part_name="Violin I")
        assert res["engine"] == "graceful-omr-pro-test"
        assert res["validation"]["error_count"] == 0
        assert events[-1]["auth"] == "Bearer secret-token-123"
        assert base64.b64decode(events[-1]["body"]["content_base64"]) == scan.read_bytes()

        # 2. Page-restricted PDF uploads ONLY requested page, never unselected pages (F01)
        pdf2 = _make_two_page_pdf(tmp_path / "two_pages.pdf")
        run_external_omr_provider(pdf2, tmp_path / "out_pdf_p2", pages=[2])
        sent_pdf = base64.b64decode(events[-1]["body"]["content_base64"])
        uploaded_doc = pymupdf.open(stream=sent_pdf, filetype="pdf")
        try:
            assert len(uploaded_doc) == 1
            assert "PAGE_2_MARKER" in uploaded_doc[0].get_text()
            assert "PAGE_1_MARKER" not in uploaded_doc[0].get_text()
        finally:
            uploaded_doc.close()

        # 3. Auth token MUST NOT leak on override origin
        monkeypatch.setenv("SYMSCORE_EXTERNAL_OMR_URL", "http://127.0.0.1:9/v1/transcribe")
        run_external_omr_provider(scan, tmp_path / "out_override", endpoint=endpoint, pages=[1])
        assert events[-1]["auth"] is None

        # 4. Non-loopback HTTP MUST be rejected (require HTTPS) and error must NOT echo secrets (F02, F04)
        with pytest.raises(ValueError) as exc_info:
            run_external_omr_provider(scan, tmp_path / "out_plain", endpoint="http://example.com/v1?secret=XYZ")
        assert "HTTPS" in str(exc_info.value) and "XYZ" not in str(exc_info.value)

        for bad_url in ("file:///etc/passwd", "http://:80/v1", "http://user:pass@127.0.0.1:80/v1"):
            with pytest.raises(ValueError) as exc_bad:
                run_external_omr_provider(scan, tmp_path / "out_badurl", endpoint=bad_url)
            assert "pass" not in str(exc_bad.value)

        # 5. Redirects blocked & corrupt/ZIP payload rejected atomically before disk write
        with pytest.raises(RuntimeError, match="redirect blocked"):
            run_external_omr_provider(scan, tmp_path / "out_redir", endpoint=f"http://{bind_host}:{port}/v1/redirect")
        bad_dir = tmp_path / "out_badxml"
        with pytest.raises(RuntimeError, match="non-XML"):
            run_external_omr_provider(scan, bad_dir, endpoint=f"http://{bind_host}:{port}/v1/badxml")
        assert not (bad_dir / f"{scan.stem}.musicxml").exists()

        # 6. Synchronized in-flight HTTP cancellation (fires ONLY after server receives request) (F28)
        ev = threading.Event()

        def _trigger_after_receive() -> None:
            if slow_received.wait(timeout=4.0):
                ev.set()

        t_cancel = threading.Thread(target=_trigger_after_receive, daemon=True)
        t_cancel.start()
        t0 = time.perf_counter()
        with pytest.raises(RuntimeError, match="OMR_CANCELLED"):
            run_external_omr_provider(
                scan,
                tmp_path / "out_cancel_http",
                endpoint=f"http://{bind_host}:{port}/v1/slow",
                cancel_event=ev,
            )
        t_cancel.join(timeout=1.0)
        assert slow_received.is_set()
        assert time.perf_counter() - t0 < 2.5
    finally:
        server.shutdown()
        server.server_close()


def test_cli_external_omr_guards_and_process_tree_kill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Uploading file literally named external_input.png into output_dir must NOT raise SameFileError (F05/F06)
    same_dir = tmp_path / "same_dir"
    same_dir.mkdir()
    scan = _make_scan_png(same_dir / "external_input.png")

    if os.name == "nt":
        bad_cmd = tmp_path / "evil.cmd"
        bad_cmd.write_text("@echo off\r\necho pwned\r\n", encoding="utf-8")
        with pytest.raises(ValueError, match="Shell wrapper scripts"):
            _resolve_cli_command(str(bad_cmd))

    captured_cmd: list[str] = []

    def _fake_run(cmd: list[str], **kwargs: object) -> tuple[int, str]:
        captured_cmd.extend(cmd)
        out_arg = next(a.split("=", 1)[1] for a in cmd if a.startswith("--output="))
        Path(out_arg).write_text(MINIMAL_MUSICXML, encoding="utf-8")
        return 0, ""

    monkeypatch.setattr("symscore.external_omr._run_cancellable_cmd", _fake_run)
    res = run_external_omr_provider(scan, same_dir, command=sys.executable, pages=[1], part_name="--leading-dash")
    assert res["validation"]["error_count"] == 0
    assert scan.is_file()  # Original input in same_dir must NOT be deleted!
    assert "--part-name=--leading-dash" in captured_cmd

    # Real parent + child process tree termination verification (F08, F29)
    pid_file = tmp_path / "pids.json"
    spawner = (
        "import json, os, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"open({str(pid_file)!r}, 'w').write(json.dumps([os.getpid(), child.pid]))\n"
        "time.sleep(30)\n"
    )
    ev = threading.Event()

    def _cancel_once_spawned() -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not pid_file.is_file():
            time.sleep(0.05)
        time.sleep(0.1)
        ev.set()

    watcher = threading.Thread(target=_cancel_once_spawned, daemon=True)
    watcher.start()
    with pytest.raises(RuntimeError, match="OMR_CANCELLED"):
        _run_cancellable_cmd([sys.executable, "-c", spawner], cancel_event=ev)
    watcher.join(timeout=2.0)
    assert pid_file.is_file()
    parent_pid, child_pid = json.loads(pid_file.read_text(encoding="utf-8"))
    time.sleep(0.3)
    assert not _pid_alive(parent_pid), f"Parent PID {parent_pid} still alive"
    assert not _pid_alive(child_pid), f"Child PID {child_pid} leaked alive"


def test_http_external_omr_serverless_cold_start_retry_and_clean_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify transient 503 cold-start retry (numeric & HTTP-date Retry-After), non-retryable 504/402/offline/timeout,
    overall deadline cap, and instant cancel during retry backoff."""
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime
    from symscore.external_omr import ExternalOmrApiError

    attempts: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            attempts.append(self.path)
            if self.path == "/v1/coldstart" and attempts.count("/v1/coldstart") == 1:
                self.send_response(503)
                self.send_header("Content-Type", "text/html")
                self.send_header("Retry-After", "0.2")
                self.end_headers()
                self.wfile.write(b"<html>503 Cold Starting</html>")
                return
            if self.path == "/v1/coldstart_date" and attempts.count("/v1/coldstart_date") == 1:
                self.send_response(429)
                self.send_header("Content-Type", "text/plain")
                self.send_header(
                    "Retry-After",
                    format_datetime(datetime.now(timezone.utc) + timedelta(seconds=1), usegmt=True),
                )
                self.end_headers()
                self.wfile.write(b"Too Many Requests")
                return
            if self.path == "/v1/always503":
                self.send_response(503)
                self.send_header("Content-Type", "text/html")
                self.send_header("Retry-After", "0.2")
                self.end_headers()
                self.wfile.write(b"<html>Gateway Unavailable</html>")
                return
            if self.path == "/v1/backoff_cancel":
                self.send_response(503)
                self.send_header("Content-Type", "text/html")
                self.send_header("Retry-After", "5")
                self.end_headers()
                self.wfile.write(b"<html>Backoff</html>")
                return
            if self.path == "/v1/gateway504":
                self.send_response(504)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html>Gateway Timeout</html>")
                return
            if self.path == "/v1/exhausted402":
                self.send_response(402)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"Payment Required")
                return
            if self.path == "/v1/timeout_slow":
                time.sleep(2.2)
                return
            payload = json.dumps({"engine": "graceful-omr-pro-serverless", "musicxml": MINIMAL_MUSICXML}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        scan = _make_scan_png(tmp_path / "cold.png")
        progress_msgs: list[str] = []

        # 1. Transient 503 cold-start recovers cleanly on retry #1 and formats sub-second wait (never "0 秒")
        res = run_external_omr_provider(
            scan,
            tmp_path / "out_cold",
            endpoint=f"http://127.0.0.1:{port}/v1/coldstart",
            progress_cb=lambda _c, _t, m: progress_msgs.append(m),
        )
        assert res["engine"] == "graceful-omr-pro-serverless"
        assert attempts.count("/v1/coldstart") == 2
        assert any("0.2 秒后自动重试" in m for m in progress_msgs), progress_msgs
        assert not any("，0 秒后" in m for m in progress_msgs), progress_msgs

        # 2. HTTP-date Retry-After on 429 recovers cleanly
        res_dt = run_external_omr_provider(
            scan,
            tmp_path / "out_cold_date",
            endpoint=f"http://127.0.0.1:{port}/v1/coldstart_date",
        )
        assert res_dt["engine"] == "graceful-omr-pro-serverless"
        assert attempts.count("/v1/coldstart_date") == 2

        # 3. Persistent non-JSON 503 stops after 2 retries and surfaces clean structured SERVICE_UNAVAILABLE
        with pytest.raises(ExternalOmrApiError) as e503:
            run_external_omr_provider(scan, tmp_path / "out_503", endpoint=f"http://127.0.0.1:{port}/v1/always503")
        assert e503.value.status_code == 503 and e503.value.retryable is True
        assert e503.value.error_code == "SERVICE_UNAVAILABLE"
        assert "<html>" not in e503.value.detail and attempts.count("/v1/always503") == 3

        # 4. Non-idempotent 504 Gateway Timeout MUST NOT retry (prevents duplicate paid/trial billing)
        with pytest.raises(ExternalOmrApiError) as e504:
            run_external_omr_provider(scan, tmp_path / "out_504", endpoint=f"http://127.0.0.1:{port}/v1/gateway504")
        assert e504.value.status_code == 504 and e504.value.retryable is False
        assert attempts.count("/v1/gateway504") == 1

        # 5. Non-JSON 402 surfaces user-friendly trial/license guidance without retry
        with pytest.raises(ExternalOmrApiError) as e402:
            run_external_omr_provider(scan, tmp_path / "out_402", endpoint=f"http://127.0.0.1:{port}/v1/exhausted402")
        assert e402.value.status_code == 402 and e402.value.retryable is False
        assert e402.value.error_code == "PAYMENT_REQUIRED"
        assert "免费试用" in e402.value.detail and attempts.count("/v1/exhausted402") == 1

        # 6. Client timeout MUST NOT retry and finishes near timeout_seconds (no 3x wall-clock multiplication)
        t_to = time.perf_counter()
        with pytest.raises(ExternalOmrApiError) as e_to:
            run_external_omr_provider(
                scan,
                tmp_path / "out_to",
                endpoint=f"http://127.0.0.1:{port}/v1/timeout_slow",
                timeout_seconds=1,
            )
        assert e_to.value.error_code == "TIMEOUT" and e_to.value.retryable is False
        assert attempts.count("/v1/timeout_slow") == 1
        assert time.perf_counter() - t_to < 2.2

        # 7. Unreachable port maps to non-retryable NETWORK_OFFLINE fast (single attempt, no 7s retry sleep)
        t_off = time.perf_counter()
        with pytest.raises(ExternalOmrApiError) as e_off:
            run_external_omr_provider(scan, tmp_path / "out_off", endpoint="http://127.0.0.1:1/v1/transcribe")
        assert e_off.value.error_code == "NETWORK_OFFLINE" and e_off.value.retryable is False
        assert "urlopen" not in e_off.value.detail.lower()
        assert time.perf_counter() - t_off < 4.0

        # 8. Cancel during retry backoff aborts immediately (< 1.0s) instead of waiting 5s
        ev_bo = threading.Event()

        def _cancel_on_backoff(_c: int, _t: int, msg: str) -> None:
            if "唤醒中" in msg:
                ev_bo.set()

        t_bo = time.perf_counter()
        with pytest.raises(RuntimeError, match="OMR_CANCELLED"):
            run_external_omr_provider(
                scan,
                tmp_path / "out_bo",
                endpoint=f"http://127.0.0.1:{port}/v1/backoff_cancel",
                progress_cb=_cancel_on_backoff,
                cancel_event=ev_bo,
            )
        assert time.perf_counter() - t_bo < 1.5
        assert attempts.count("/v1/backoff_cancel") == 1
        assert any("正在唤醒云端识别引擎，首次约需 20–40 秒" in m for m in progress_msgs), progress_msgs
    finally:
        server.shutdown()
        server.server_close()


def test_license_status_and_activate_cold_start_silent_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify cold-start read timeout and 503 silently retry once without flashing offline error."""
    from symscore.external_omr import (
        ExternalOmrApiError,
        activate_provider_license,
        get_provider_license_status,
    )

    monkeypatch.setenv("SYMSCORE_DATA_DIR", str(tmp_path / "userdata"))
    monkeypatch.delenv("SYMSCORE_EXTERNAL_OMR_KEY", raising=False)
    monkeypatch.delenv("GRACEFUL_OMR_OFFICIAL_ENDPOINT", raising=False)

    counts: dict[str, int] = {}
    mode = {"status_fail": "timeout_once", "activate_fail": "timeout_once"}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            counts[self.path] = counts.get(self.path, 0) + 1
            n = counts[self.path]
            if self.path == "/v1/license/status":
                if mode["status_fail"] == "timeout_once" and n == 1:
                    time.sleep(1.5)
                    return
                if mode["status_fail"] == "timeout_always":
                    time.sleep(1.5)
                    return
                if mode["status_fail"] == "http503_once" and n == 1:
                    self.send_response(503)
                    self.end_headers()
                    self.wfile.write(b"cold boot")
                    return
                body = json.dumps(
                    {
                        "valid": True,
                        "mode": "trial",
                        "trial_used": 0,
                        "trial_limit": 3,
                        "trial_remaining": 3,
                        "trial_max_pages": 10,
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            counts[self.path] = counts.get(self.path, 0) + 1
            n = counts[self.path]
            if self.path == "/v1/license/activate":
                if mode["activate_fail"] == "timeout_once" and n == 1:
                    time.sleep(1.5)
                    return
                if mode["activate_fail"] == "http403":
                    body = json.dumps({"detail": "激活码无效"}).encode("utf-8")
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = json.dumps({"valid": True, "mode": "licensed", "message": "激活成功"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    ep = f"http://127.0.0.1:{port}/v1/transcribe"
    monkeypatch.setenv("SYMSCORE_EXTERNAL_OMR_URL", ep)
    try:
        # 1. Status read timeout on attempt 1 silently recovers on attempt 2
        st = get_provider_license_status(timeout_seconds=1)
        assert st["reachable"] is True and st["valid"] is True and st["mode"] == "trial"
        assert counts["/v1/license/status"] == 2

        # 2. Status 503 cold-boot bounce on attempt 1 recovers on attempt 2
        counts.clear()
        mode["status_fail"] = "http503_once"
        st503 = get_provider_license_status(timeout_seconds=2)
        assert st503["reachable"] is True and st503["valid"] is True
        assert counts["/v1/license/status"] == 2

        # 3. Persistent timeout returns calm user-facing Chinese guidance (never raw 'timed out')
        counts.clear()
        mode["status_fail"] = "timeout_always"
        st_off = get_provider_license_status(timeout_seconds=1)
        assert st_off["reachable"] is False and st_off["mode"] == "offline"
        assert "timed out" not in st_off["message"].lower()
        assert "唤醒" in st_off["message"]
        assert counts["/v1/license/status"] == 2

        # 4. Activate read timeout on attempt 1 recovers on attempt 2
        counts.clear()
        mode["status_fail"] = "ok"
        mode["activate_fail"] = "timeout_once"
        act = activate_provider_license(endpoint=ep, license_key="GMPRO-TEST-KEY-1234", timeout_seconds=1)
        assert act["reachable"] is True and act["message"] == "激活成功"
        assert counts["/v1/license/activate"] == 2

        # 5. Activate 403 invalid key never retries
        counts.clear()
        mode["activate_fail"] = "http403"
        with pytest.raises(ExternalOmrApiError) as e403:
            activate_provider_license(endpoint=ep, license_key="GMPRO-BAD-KEY", timeout_seconds=2)
        assert e403.value.status_code == 403
        assert counts["/v1/license/activate"] == 1
    finally:
        server.shutdown()
        server.server_close()
