"""Pure-Python FastAPI TestClient tests for v0.7.0 Librarian routes & v0.8.0 OMR measure heatmap pass-through."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from lxml import etree as ET
from PIL import Image

from symscore.external_omr import PROTOCOL_VERSION, run_external_omr_provider
from symscore.ops import serialize_musicxml, split_score
from symscore.orchestra_pro import convert_score_pitch_mode
from symscore.validator import parse_musicxml
from symscore.web.app import app


def _make_sample_score() -> bytes:
    root = ET.Element("score-partwise", version="4.0")
    pl = ET.SubElement(root, "part-list")
    for pid, name in (("P1", "Violin I"), ("P2", "Violin II"), ("P3", "Clarinet in Bb")):
        sp = ET.SubElement(pl, "score-part", id=pid)
        ET.SubElement(sp, "part-name").text = name

    for pid in ("P1", "P2", "P3"):
        part = ET.SubElement(root, "part", id=pid)
        for m_no in range(1, 5):
            m = ET.SubElement(part, "measure", number=str(m_no))
            if m_no == 1:
                a = ET.SubElement(m, "attributes")
                ET.SubElement(a, "divisions").text = "1"
                ET.SubElement(ET.SubElement(a, "key"), "fifths").text = "2" if pid == "P3" else "0"
                tm = ET.SubElement(a, "time")
                ET.SubElement(tm, "beats").text = "4"
                ET.SubElement(tm, "beat-type").text = "4"
                cl = ET.SubElement(a, "clef")
                ET.SubElement(cl, "sign").text = "G"
                ET.SubElement(cl, "line").text = "2"
                if pid == "P3":
                    tr = ET.SubElement(a, "transpose")
                    ET.SubElement(tr, "diatonic").text = "-1"
                    ET.SubElement(tr, "chromatic").text = "-2"
            steps = ("D", "E", "F", "G") if pid == "P3" else ("C", "D", "E", "F")
            for idx, st in enumerate(steps):
                n = ET.SubElement(m, "note")
                p = ET.SubElement(n, "pitch")
                ET.SubElement(p, "step").text = st
                if pid == "P3" and st == "F":
                    ET.SubElement(p, "alter").text = "1"
                ET.SubElement(p, "octave").text = "5"
                ET.SubElement(n, "duration").text = "1"
                ET.SubElement(n, "voice").text = "1"
                ET.SubElement(n, "type").text = "quarter"
                if pid == "P1" and m_no == 1 and idx == 0:
                    ET.SubElement(ET.SubElement(ET.SubElement(n, "notations"), "technical"), "down-bow")
    return serialize_musicxml(root)


def test_v070_librarian_fastapi_endpoints_end_to_end(tmp_path: Path) -> None:
    client = TestClient(app)
    score_bytes = _make_sample_score()

    # 1. Errata diff: Concert Pitch full score vs Transposed Bb Clarinet part -> 0 issues!
    concert_bytes, _ = convert_score_pitch_mode(score_bytes, "concert")
    cl_part_bytes = split_score(score_bytes, tmp_path / "parts")[2].output_path.read_bytes()
    r_diff = client.post(
        "/api/score/errata-diff",
        files={
            "score_file": ("full_concert.musicxml", concert_bytes, "application/xml"),
            "part_file": ("clarinet_bb.musicxml", cl_part_bytes, "application/xml"),
        },
    )
    assert r_diff.status_code == 200, r_diff.text
    assert r_diff.json()["report"]["total_issues"] == 0
    assert "Clarinet in Bb" in r_diff.json()["markdown"]

    # 2. Propagate bowings P1 -> P2 with rehearsal layer tagging + invalid pencil_color rejected with 400
    r_bad_col = client.post(
        "/api/score/propagate-bowings",
        data={"source_part_id": "P1", "target_part_ids": "P2", "pencil_color": "blue"},
        files={"file": ("score.musicxml", score_bytes, "application/xml")},
    )
    assert r_bad_col.status_code == 400

    r_prop = client.post(
        "/api/score/propagate-bowings",
        data={"source_part_id": "P1", "target_part_ids": "P2", "tag_as_rehearsal_layer": "true"},
        files={"file": ("score.musicxml", score_bytes, "application/xml")},
    )
    assert r_prop.status_code == 200, r_prop.text
    prop_data = r_prop.json()
    assert prop_data["meta"]["bowings_copied"] == 1
    assert prop_data["validation"]["error_count"] == 0

    # 3. Inspect & Strip Rehearsal Layer by job_id + source_filename + revision (also test 409 on stale revision!)
    r_stale = client.post(
        "/api/score/rehearsal-layer",
        data={
            "action": "inspect",
            "job_id": prop_data["job_id"],
            "source_filename": prop_data["filename"],
            "revision": "stale_rev_mismatch",
        },
    )
    assert r_stale.status_code == 409

    r_insp = client.post(
        "/api/score/rehearsal-layer",
        data={
            "action": "inspect",
            "job_id": prop_data["job_id"],
            "source_filename": prop_data["filename"],
            "revision": prop_data["revision"],
        },
    )
    assert r_insp.status_code == 200
    assert r_insp.json()["meta"]["total_rehearsal_layer_items"] == 1

    r_strip = client.post(
        "/api/score/rehearsal-layer",
        data={
            "action": "strip",
            "job_id": prop_data["job_id"],
            "source_filename": prop_data["filename"],
            "revision": prop_data["revision"],
        },
    )
    assert r_strip.status_code == 200, r_strip.text
    assert r_strip.json()["meta"]["removed_rehearsal_layer_items"] == 1

    # 4. Vi-de cut mark & excise preserving printed measure numbers [1, 4]
    r_vide = client.post(
        "/api/score/vide-cut",
        data={"start_bar": "2", "end_bar": "3", "mode": "excise", "cut_id": "A"},
        files={"file": ("score.musicxml", score_bytes, "application/xml")},
    )
    assert r_vide.status_code == 200, r_vide.text
    assert r_vide.json()["meta"]["surviving_measure_numbers"] == ["1", "4"]

    # 5. B12: Corrupted .mxl (PK header + broken zip) must return HTTP 400 across librarian endpoints, never 500
    bad_mxl = b"PK\x03\x04corrupted_zip_payload_not_valid"
    r_bad_diff = client.post(
        "/api/score/errata-diff",
        files={
            "score_file": ("bad.mxl", bad_mxl, "application/zip"),
            "part_file": ("part.musicxml", cl_part_bytes, "application/xml"),
        },
    )
    assert r_bad_diff.status_code == 400
    r_bad_vide = client.post(
        "/api/score/vide-cut",
        data={"start_bar": "1", "end_bar": "2"},
        files={"file": ("bad.mxl", bad_mxl, "application/zip")},
    )
    assert r_bad_vide.status_code == 400

    # 6. Provider status & clear-key endpoints work cleanly without leaking secrets
    r_prov = client.get("/api/omr/provider/status")
    assert r_prov.status_code == 200
    plans = {p["code"]: p for p in r_prov.json()["plans"]}
    assert set(plans.keys()) == {"day", "month", "year"}
    assert (plans["day"]["price_cny"], plans["month"]["price_cny"], plans["year"]["price_cny"]) == (28, 58, 598)
    assert (plans["day"]["price_usd"], plans["month"]["price_usd"], plans["year"]["price_usd"]) == (4.99, 9.99, 99.99)
    r_clr = client.post("/api/omr/provider/clear-key")
    assert r_clr.status_code == 200 and r_clr.json()["has_license_key"] is False


def test_external_omr_measure_confidence_heatmap_passthrough(tmp_path: Path) -> None:
    sample_xml = _make_sample_score().decode("utf-8")
    seen_payload: dict = {}
    sample_heatmap = [
        {"measure": 1, "staff_index": 0, "voice": "1", "score": 0.96, "level": "green", "exact_meter": True, "reason": "ok"},
        {"measure": 2, "staff_index": 0, "voice": "1", "score": 0.58, "level": "red", "exact_meter": False, "reason": "meter"},
    ]

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            ln = int(self.headers.get("Content-Length", "0"))
            seen_payload.update(json.loads(self.rfile.read(ln).decode("utf-8")))
            body = json.dumps(
                {
                    "protocol": PROTOCOL_VERSION,
                    "engine": "GracefulOMR-Pro-Test",
                    "musicxml": sample_xml,
                    "confidence": 0.77,
                    "measure_confidence": sample_heatmap,
                    "repairs_applied": ["RLVR Best-of-3"],
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            pass

    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        img_p = tmp_path / "scan.png"
        Image.new("RGB", (64, 32), color=(255, 255, 255)).save(img_p)
        res = run_external_omr_provider(
            img_p,
            tmp_path / "out",
            endpoint=f"http://127.0.0.1:{port}/v1/transcribe",
        )
        assert seen_payload["return_measure_confidence"] is True
        assert res["confidence"] == 0.77
        assert res["measure_confidence"] == sample_heatmap

        # Also verify /api/omr/start passes measure_confidence through to job status!
        client = TestClient(app)
        buf = BytesIO()
        Image.new("RGB", (64, 32), color=(255, 255, 255)).save(buf, format="PNG")
        import os

        old_url = os.environ.get("SYMSCORE_EXTERNAL_OMR_URL")
        os.environ["SYMSCORE_EXTERNAL_OMR_URL"] = f"http://127.0.0.1:{port}/v1/transcribe"
        try:
            rs = client.post(
                "/api/omr/start",
                data={"engine": "external_provider", "pages": "1"},
                files={"file": ("scan.png", buf.getvalue(), "image/png")},
            )
            assert rs.status_code == 200
            jid = rs.json()["job_id"]
            st_data = None
            for _ in range(100):
                st_data = client.get(f"/api/omr/status/{jid}").json()
                if st_data["state"] != "running":
                    break
                time.sleep(0.05)
            assert st_data is not None and st_data["state"] == "done", st_data
            assert st_data["result"]["confidence"] == 0.77
            assert st_data["result"]["measure_confidence"] == sample_heatmap
        finally:
            if old_url is None:
                os.environ.pop("SYMSCORE_EXTERNAL_OMR_URL", None)
            else:
                os.environ["SYMSCORE_EXTERNAL_OMR_URL"] = old_url
    finally:
        srv.shutdown()
        srv.server_close()
