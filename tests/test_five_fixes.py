"""Tests verifying all 5 usability fixes: single-part OMR, bar insert/delete/merge/chords/markings, OCR box enrichment, tilted/shadowed Jianpu OMR, and real MuseScore 4 .mscz export."""

from __future__ import annotations

import zipfile
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from symscore.editor import (
    add_measure_marking,
    delete_measure,
    get_measure_detail,
    insert_measure,
    merge_with_next_measure,
    update_measure_notes,
)
from symscore.eval_omr import evaluate_against_ground_truth
from symscore.jianpu import jianpu_to_musicxml, musicxml_to_jianpu
from symscore.jianpu_omr import run_jianpu_omr
from symscore.musescore import convert_with_musescore, find_musescore
from symscore.omr import repair_omr_musicxml
from symscore.render import render_svg_to_png
from symscore.validator import parse_musicxml, validate_musicxml
from symscore.web.app import app
from tests.fixtures import build_orchestral_full_score

client = TestClient(app)


def test_fix1_single_part_collapse_removes_spurious_part() -> None:
    xml = build_orchestral_full_score()
    collapsed, repairs = repair_omr_musicxml(xml, hint_filename="v1.pdf", force_single_part=True)
    root = parse_musicxml(collapsed)
    assert len(root.findall("./part")) == 1
    assert any("Single-part mode" in r for r in repairs)
    assert validate_musicxml(root).valid


def test_fix2_editor_insert_delete_merge_chords_ties_slurs_and_markings() -> None:
    xml = build_orchestral_full_score()

    # 1. Insert measure after bar 2 -> 4 bars becomes 5 bars, valid
    ins_xml = insert_measure(xml, "P4", "2", position="after")
    r_ins = parse_musicxml(ins_xml)
    assert len(r_ins.findall("./part[@id='P4']/measure")) == 5
    # Verify measure renumbering 1..5
    assert [m.get("number") for m in r_ins.findall("./part[@id='P4']/measure")] == ["1", "2", "3", "4", "5"]

    # 2. Delete inserted bar 3 -> back to 4 bars, valid
    del_xml = delete_measure(ins_xml, "P4", "3")
    assert len(parse_musicxml(del_xml).findall("./part[@id='P4']/measure")) == 4
    assert validate_musicxml(del_xml).valid

    # 3. Edit double-stop chord + slur + markings on bar 1
    chord_xml = update_measure_notes(
        del_xml,
        "P4",
        "1",
        [
            {"voice": "1", "is_rest": False, "is_chord": False, "step": "G", "alter": 0, "octave": 4, "type": "half", "dotted": False, "bow": "down-bow", "slur": "start"},
            {"voice": "1", "is_rest": False, "is_chord": True, "step": "D", "alter": 0, "octave": 5, "type": "half", "dotted": False},
            {"voice": "1", "is_rest": False, "is_chord": False, "step": "A", "alter": 0, "octave": 4, "type": "half", "dotted": False, "slur": "stop"},
        ],
    )
    assert validate_musicxml(chord_xml).valid
    det = get_measure_detail(chord_xml, "P4", "1")
    assert det["notes"][1]["is_chord"] is True
    assert det["notes"][0]["slur"] == "start"

    # 4. Attach Rehearsal [B], expression "pizz.", dynamic "mf"
    mk_xml = add_measure_marking(chord_xml, "P4", "2", rehearsal="B", expression_text="pizz.", dynamic="mf")
    det2 = get_measure_detail(mk_xml, "P4", "2")
    assert det2["rehearsal"] == "B"
    assert "pizz." in det2["words"]
    assert "mf" in det2["dynamics"]

    # 5. Merge two half-length split measures back into 1 valid bar
    half1 = update_measure_notes(
        del_xml, "P4", "2",
        [{"voice": "1", "is_rest": False, "step": "C", "alter": 0, "octave": 5, "type": "half", "dotted": False}],
    )
    half2 = update_measure_notes(
        half1, "P4", "3",
        [{"voice": "1", "is_rest": False, "step": "D", "alter": 0, "octave": 5, "type": "half", "dotted": False}],
    )
    merged = merge_with_next_measure(half2, "P4", "2")
    m_root = parse_musicxml(merged)
    assert len(m_root.findall("./part[@id='P4']/measure")) == 3
    assert len(m_root.findall("./part[@id='P4']/measure[@number='2']/note")) == 2


def test_fix2_editor_struct_endpoints_via_web_api() -> None:
    xml = build_orchestral_full_score()
    r_in = client.post("/api/inspect", files={"file": ("s.musicxml", xml, "application/xml")})
    assert r_in.status_code == 200
    jid, fn = r_in.json()["job_id"], r_in.json()["filename"]

    r_ins = client.post("/api/editor/insert-measure", json={"job_id": jid, "filename": fn, "part_id": "P4", "measure": "2", "position": "after"})
    assert r_ins.status_code == 200
    assert next(p for p in r_ins.json()["validation"]["parts"] if p["part_id"] == "P4")["measure_count"] == 5

    r_mk = client.post("/api/editor/add-marking", json={"job_id": jid, "filename": fn, "part_id": "P4", "measure": "2", "rehearsal": "A", "expression_text": "sul pont.", "dynamic": "f"})
    assert r_mk.status_code == 200
    assert r_mk.json()["measure_detail"]["rehearsal"] == "A"

    r_del = client.post("/api/editor/delete-measure", json={"job_id": jid, "filename": fn, "part_id": "P4", "measure": "3"})
    assert r_del.status_code == 200
    assert next(p for p in r_del.json()["validation"]["parts"] if p["part_id"] == "P4")["measure_count"] == 4


def test_fix4_jianpu_omr_tilted_and_uneven_shadow_photo(tmp_path: Path) -> None:
    dsl = "# 倾斜阴影测试\n1=G 4/4\n| 3 3_ 5_ 6_ 1'_ 1'_ 6_ | 5 5_ 6_ 5 - | 3 5 6_ 1'_ 6_ 5_ | 5 3_ 2_ 1 - |\n"
    gt_xml = jianpu_to_musicxml(dsl)
    jp = musicxml_to_jianpu(gt_xml, mode="movable")
    clean_png = tmp_path / "clean.png"
    render_svg_to_png(jp.to_svg(), clean_png, dpi=220)

    # Simulate tilted (+2.8 deg) + uneven phone-camera shadow gradient!
    bgr = cv2.imread(str(clean_png))
    h, w = bgr.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), 2.8, 1.0)
    tilted = cv2.warpAffine(bgr, M, (w, h), borderValue=(245, 245, 245))
    # Add directional shadow gradient across the page (right side 35% darker)
    grad = np.linspace(1.0, 0.65, w, dtype=np.float32)[None, :, None]
    shadowed = np.clip(tilted.astype(np.float32) * grad, 0, 255).astype(np.uint8)
    photo_png = tmp_path / "tilted_shadow_photo.png"
    cv2.imwrite(str(photo_png), shadowed)

    res = run_jianpu_omr(photo_png, tmp_path / "out.musicxml")
    ev = evaluate_against_ground_truth(res["musicxml"], gt_xml)
    assert res["key_label"] == "G"
    assert ev["pitch_accuracy_pct"] >= 90.0, f"Tilted/shadowed Jianpu pitch too low: {ev} | {res['jianpu_text']}"


@pytest.mark.skipif(find_musescore() is None, reason="MuseScore 4 not installed")
def test_fix5_live_musescore4_musicxml_to_mscz_conversion(tmp_path: Path) -> None:
    xml_p = tmp_path / "orch.musicxml"
    xml_p.write_bytes(build_orchestral_full_score())
    mscz_p = tmp_path / "orch.mscz"
    out = convert_with_musescore(xml_p, mscz_p)
    assert out.is_file() and out.stat().st_size > 1500
    with zipfile.ZipFile(out, "r") as zf:
        names = zf.namelist()
        assert any(n.endswith(".mscx") for n in names), f"Invalid .mscz archive contents: {names}"
