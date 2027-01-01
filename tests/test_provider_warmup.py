"""Tests for silent serverless GPU pre-warm (`trigger_provider_warmup` + `/api/omr/provider/warmup`)."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

import symscore.external_omr as ext_omr
from symscore.web.app import app


def test_trigger_provider_warmup_fires_once_and_debounces(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SYMSCORE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SYMSCORE_EXTERNAL_OMR_URL", raising=False)
    monkeypatch.delenv("SYMSCORE_EXTERNAL_OMR_KEY", raising=False)
    monkeypatch.delenv("GRACEFUL_OMR_OFFICIAL_ENDPOINT", raising=False)
    with ext_omr._WARMUP_LOCK:
        ext_omr._WARMUP_LAST_BY_ORIGIN.clear()
        ext_omr._WARMUP_INFLIGHT_ORIGINS.clear()

    hits: list[dict] = []
    done = threading.Event()
    warm_status_box = ["warming"]

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: ANN001
            return

        def do_POST(self):  # noqa: N802
            if self.path == "/v1/warmup":
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                hits.append(
                    {
                        "client_id": self.headers.get("X-Graceful-Client-Id", ""),
                        "auth": self.headers.get("Authorization", ""),
                    }
                )
                body = json.dumps({"status": warm_status_box[0], "triggered": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                done.set()
                return
            self.send_response(404)
            self.end_headers()

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        # Unconfigured -> does nothing
        assert ext_omr.trigger_provider_warmup()["triggered"] is False

        ext_omr.save_provider_config(endpoint=f"http://127.0.0.1:{port}", license_key="GM-TEST-KEY-1234")
        # D11: status="warming" must NOT engage 150s cooldown (GPU is not ready yet)
        res0 = ext_omr.trigger_provider_warmup(timeout_seconds=5)
        assert res0 == {"triggered": True, "reason": "started"}
        assert done.wait(timeout=5.0)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with ext_omr._WARMUP_LOCK:
                if not ext_omr._WARMUP_INFLIGHT_ORIGINS:
                    break
            time.sleep(0.02)
        assert len(hits) == 1

        # Next call proceeds and receives status="ready" -> engages cooldown
        done.clear()
        warm_status_box[0] = "ready"
        res1 = ext_omr.trigger_provider_warmup(timeout_seconds=5)
        assert res1 == {"triggered": True, "reason": "started"}
        assert done.wait(timeout=5.0)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with ext_omr._WARMUP_LOCK:
                if not ext_omr._WARMUP_INFLIGHT_ORIGINS:
                    break
            time.sleep(0.02)

        assert len(hits) == 2
        assert hits[1]["client_id"].startswith("gm-")
        assert hits[1]["auth"] == "Bearer GM-TEST-KEY-1234"

        # Immediate subsequent call via FastAPI endpoint is debounced by cooldown
        tc = TestClient(app)
        r_api = tc.post("/api/omr/provider/warmup")
        assert r_api.status_code == 200
        assert r_api.json() == {"triggered": False, "reason": "cooldown"}
        assert len(hits) == 2
    finally:
        httpd.shutdown()
        httpd.server_close()
