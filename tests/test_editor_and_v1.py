"""Comprehensive v1.0 tests for inline measure editor, undo, offline Verovio SVG, PDF split & Jianpu OMR API."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from symscore.editor import (
    auto_pad_measure_rest,
    delete_part,
    get_measure_detail,
    rename_parts,
    update_measure_notes,
)
from symscore.jianpu import jianpu_to_musicxml, musicxml_to_jianpu
from symscore.pdf_prep import split_pdf_by_ranges
from symscore.render import render_musicxml_svgs, render_svg_to_png
from symscore.validator import parse_musicxml, validate_musicxml
from symscore.web.app import app
from tests.fixtures import build_orchestral_full_score

client = TestClient(app)
SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def test_offline_verovio_svg_rendering() -> None:
    xml = build_orchestral_full_score()
    res = render_musicxml_svgs(xml, max_pages=2)
    assert res["total_pages"] >= 1
    assert len(res["svgs"]) >= 1
    svg0 = res["svgs"][0]
    assert "<svg" in svg0 and "</svg>" in svg0
    # Verify clickable measure attributes are emitted for inline editor
    assert 'data-n="1"' in svg0


def test_long_pdf_includes_the_final_page_after_preview_limit(tmp_path):
    import pymupdf

    from symscore.render import export_musicxml_to_pdf

    bars = "".join(
        f'<measure number="{i}">'
        + ('<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>'
           '<clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else '')
        + ('<direction><direction-type><words>Finale END</words></direction-type></direction>'
           if i == 4817 else '')
        + '<note><rest measure="yes"/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>'
        for i in range(1, 4818)
    )
    source = ('<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Violin</part-name>'
              '</score-part></part-list><part id="P1">' + bars + '</part></score-partwise>').encode()
    result = render_musicxml_svgs(source, max_pages=1, first_page=2, page_width=2100, page_height=2970,
                                 scale=38, adjust_page_height=False)
    assert result["total_pages"] > 30 and len(result["svgs"]) == 1
    assert "– 2 –" in result["svgs"][0]
    out = export_musicxml_to_pdf(source, tmp_path / "full.pdf")
    with pymupdf.open(out) as pdf:
        assert len(pdf) == result["total_pages"]
        assert "Finale END" in pdf[-1].get_text()
        assert all(f"– {i+1} –" in pdf[i].get_text() for i in range(1, len(pdf)))
    with pytest.raises(ValueError, match="partial"):
        export_musicxml_to_pdf(source, tmp_path / "short.pdf", max_pages=1)
    assert not (tmp_path / "short.pdf").exists()


def test_inline_measure_editor_pad_rename_delete() -> None:
    xml = build_orchestral_full_score()
    detail = get_measure_detail(xml, "P4", "1")
    assert detail["time_sig"] == "4/4"
    assert len(detail["notes"]) == 2
    assert detail["notes"][0]["bow"] == "down-bow"

    # Make interior bar 3 intentionally short (1 half note = 2q out of 4q) and add bowing + fingering
    short_xml = update_measure_notes(
        xml,
        "P4",
        "3",
        [
            {
                "voice": "1",
                "is_rest": False,
                "step": "A",
                "alter": 0,
                "octave": 4,
                "type": "half",
                "dotted": False,
                "bow": "up-bow",
                "fingering": "0",
                "articulation": "tenuto",
            }
        ],
    )
    rep_short = validate_musicxml(short_xml)
    assert not rep_short.valid
    assert any(i.code == "measure_duration_mismatch" and i.measure_number == "3" for i in rep_short.issues)

    # Auto-pad short measure deterministically with exact missing half rest -> valid again!
    padded = auto_pad_measure_rest(short_xml, "P4", "3")
    rep_pad = validate_musicxml(padded)
    assert rep_pad.valid, f"Padded score still invalid: {rep_pad.issues}"
    d_after = get_measure_detail(padded, "P4", "3")
    assert len(d_after["notes"]) == 2
    assert d_after["notes"][0]["fingering"] == "0"
    assert d_after["notes"][0]["bow"] == "up-bow"
    assert d_after["notes"][1]["is_rest"] is True and d_after["notes"][1]["type"] == "half"

    # Rename & delete part
    renamed = rename_parts(padded, {"P4": "Solo Violin"})
    assert "Solo Violin" in renamed.decode("utf-8")
    deleted = delete_part(renamed, "P3")
    assert len(parse_musicxml(deleted).findall("./part")) == 4


def test_editor_undo_and_jianpu_omr_via_web_api(tmp_path: Path) -> None:
    xml = build_orchestral_full_score()
    r_ins = client.post("/api/inspect", files={"file": ("score.musicxml", xml, "application/xml")})
    assert r_ins.status_code == 200
    ins = r_ins.json()
    assert len(ins["render"]["svgs"]) >= 1

    # Read measure 1 of Violin I (P4)
    r_m = client.get(
        "/api/editor/measure",
        params={"job_id": ins["job_id"], "filename": ins["filename"], "part_id": "P4", "measure": "1"},
    )
    assert r_m.status_code == 200
    assert r_m.json()["expected_quarters"] == 4.0

    # Edit interior measure 3 -> short measure (1 quarter note) -> check validation error
    r_upd = client.post(
        "/api/editor/update-measure",
        json={
            "job_id": ins["job_id"],
            "filename": ins["filename"],
            "part_id": "P4",
            "measure": "3",
            "notes": [{"voice": "1", "is_rest": False, "step": "D", "alter": 0, "octave": 5, "type": "quarter", "dotted": False}],
        },
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["validation"]["valid"] is False

    # Auto-pad via API -> becomes valid
    r_pad = client.post(
        "/api/editor/auto-pad",
        json={"job_id": ins["job_id"], "filename": ins["filename"], "part_id": "P4", "measure": "3"},
    )
    assert r_pad.status_code == 200
    assert r_pad.json()["validation"]["valid"] is True

    # Undo back to short measure, then undo back to original!
    r_u1 = client.post("/api/editor/undo", json={"job_id": ins["job_id"], "filename": ins["filename"]})
    assert r_u1.status_code == 200
    assert r_u1.json()["validation"]["valid"] is False
    r_u2 = client.post("/api/editor/undo", json={"job_id": ins["job_id"], "filename": ins["filename"]})
    assert r_u2.status_code == 200
    assert r_u2.json()["validation"]["valid"] is True

    # Test Jianpu OMR API endpoint
    jp_xml = jianpu_to_musicxml("1=G 4/4\n| 5 3 2 1 | 2 - 5 - |\n")
    jp = musicxml_to_jianpu(jp_xml, mode="movable")
    png = tmp_path / "jp_api.png"
    render_svg_to_png(jp.to_svg(), png, dpi=220)
    r_jomr = client.post(
        "/api/omr-jianpu",
        files={"file": ("jp_api.png", png.read_bytes(), "image/png")},
        data={"pages": "1", "part_name": "Violin I"},
    )
    assert r_jomr.status_code == 200
    jd = r_jomr.json()
    assert jd["key_label"] == "G"
    assert jd["measure_count"] == 2
    assert jd["validation"]["valid"] is True
    assert len(jd["render"]["svgs"]) >= 1


def test_split_combined_pdf_real_sample(tmp_path: Path) -> None:
    sample = SAMPLES / "11.30弦乐乐谱" / "马思聪 思乡曲 分谱（弦乐队版）.pdf"
    if not sample.is_file():
        pytest.skip("Missing local fixture: sample")
    outs = split_pdf_by_ranges(sample, [("Violin I", 1, 2), ("Violin II", 3, 4)], tmp_path)
    assert len(outs) == 2
    assert outs[0]["page_count"] == 2
    assert Path(outs[0]["path"]).is_file()


def test_clef_ranged_transpose_and_pdf_export_via_api() -> None:
    xml = build_orchestral_full_score()
    r_cl = client.post(
        "/api/clef",
        files={"file": ("score.musicxml", xml, "application/xml")},
        data={"target_clef": "bass", "octave_shift": "0", "parts": "Violin I"},
    )
    assert r_cl.status_code == 200
    cl = r_cl.json()
    assert cl["meta"]["target_clef"] == "bass"
    assert cl["validation"]["valid"] is True
    assert len(cl["render"]["svgs"]) >= 1

    # Chain ranged transposition (only bar 2 up P8) using returned job_id
    r_tr = client.post(
        "/api/transpose",
        data={
            "job_id": cl["job_id"],
            "source_filename": cl["filename"],
            "interval": "P8",
            "measure_range": "2-2",
            "parts": "Violin I",
        },
    )
    assert r_tr.status_code == 200
    tr = r_tr.json()
    assert tr["measure_range"] == "2-2"
    assert tr["validation"]["valid"] is True

    # Export printable A4 PDF from the chained score
    r_pdf = client.post(
        "/api/export-pdf",
        json={"job_id": tr["job_id"], "filename": tr["filename"]},
    )
    assert r_pdf.status_code == 200
    pdf_dl = client.get(r_pdf.json()["download_url"])
    assert pdf_dl.status_code == 200
    assert pdf_dl.content[:4] == b"%PDF"
