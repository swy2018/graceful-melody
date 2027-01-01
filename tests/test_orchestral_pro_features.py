"""Tests for professional orchestral publishing & large-ensemble capabilities:
1. Tempo-aware (seconds) + Recto/Verso duplex page-turn planning
2. Orchestral paper sizes (A4 / B4 / 9x12 Concert) & mirrored duplex binding margins
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from lxml import etree as ET

from symscore.ops import serialize_musicxml, split_score
from symscore.render import export_musicxml_to_pdf


def _make_timed_score(
    n_bars: int,
    rest_bars: set[int],
    *,
    bpm: int = 100,
    beats: int = 4,
    beat_type: int = 4,
    tempo_changes: dict[int, int] | None = None,
) -> bytes:
    root = ET.Element("score-partwise", version="4.0")
    pl = ET.SubElement(root, "part-list")
    sp = ET.SubElement(pl, "score-part", id="P1")
    ET.SubElement(sp, "part-name").text = "Violin I"
    part = ET.SubElement(root, "part", id="P1")
    changes = tempo_changes or {}
    for i in range(1, n_bars + 1):
        m = ET.SubElement(part, "measure", number=str(i))
        if i == 1:
            attr = ET.SubElement(m, "attributes")
            ET.SubElement(attr, "divisions").text = "2"
            ET.SubElement(ET.SubElement(attr, "key"), "fifths").text = "0"
            tm = ET.SubElement(attr, "time")
            ET.SubElement(tm, "beats").text = str(beats)
            ET.SubElement(tm, "beat-type").text = str(beat_type)
            cl = ET.SubElement(attr, "clef")
            ET.SubElement(cl, "sign").text = "G"
            ET.SubElement(cl, "line").text = "2"
            d = ET.SubElement(m, "direction", placement="above")
            ET.SubElement(ET.SubElement(d, "direction-type"), "words").text = f"Tempo {bpm}"
            ET.SubElement(d, "sound", tempo=str(bpm))
        if i in changes:
            d = ET.SubElement(m, "direction", placement="above")
            ET.SubElement(ET.SubElement(d, "direction-type"), "words").text = f"Tempo {changes[i]}"
            ET.SubElement(d, "sound", tempo=str(changes[i]))
        dur = int(beats * 2 * (4 / beat_type))
        if i in rest_bars:
            n = ET.SubElement(m, "note")
            ET.SubElement(n, "rest", measure="yes")
            ET.SubElement(n, "duration").text = str(dur)
            ET.SubElement(n, "voice").text = "1"
            ET.SubElement(n, "type").text = "whole"
        else:
            n = ET.SubElement(m, "note")
            p = ET.SubElement(n, "pitch")
            ET.SubElement(p, "step").text = "A"
            ET.SubElement(p, "octave").text = "4"
            ET.SubElement(n, "duration").text = str(dur)
            ET.SubElement(n, "voice").text = "1"
            ET.SubElement(n, "type").text = "whole" if dur == 8 else "half"
    return serialize_musicxml(root)


def test_tempo_aware_page_turns_reject_fast_presto_short_rest_and_accept_slow_adagio(tmp_path: Path):
    # Bar 36 is a single 2/4 rest:
    # - At Presto (bpm=180): 1 bar of 2/4 = 0.67s -> TOO SHORT for a 2.5s page turn!
    # - At Adagio (bpm=40):  1 bar of 2/4 = 3.00s -> PLENTY of time (>= 2.5s) for a page turn!
    presto_xml = _make_timed_score(52, {36}, bpm=180, beats=2, beat_type=4)
    adagio_xml = _make_timed_score(52, {36}, bpm=40, beats=2, beat_type=4)

    out_presto = split_score(presto_xml, tmp_path / "presto", optimize_page_turns=True, min_turn_seconds=2.5)[0]
    out_adagio = split_score(adagio_xml, tmp_path / "adagio", optimize_page_turns=True, min_turn_seconds=2.5)[0]

    assert out_presto.page_turn_breaks == 0
    assert not ET.parse(out_presto.output_path).xpath("//print[@new-page='yes']")
    assert out_adagio.page_turn_breaks == 1
    assert ET.parse(out_adagio.output_path).xpath("//measure[print/@new-page='yes']/@number") == ["37"]


def test_duplex_recto_only_skips_even_verso_page_turn_and_breaks_at_odd_recto(tmp_path: Path):
    # 130 bars in 4/4 at 96 BPM (each bar = 2.5s):
    # Rest windows near bar 36 (end of Page 1 - Recto), bar 72 (end of Page 2 - Verso, NO turn needed!),
    # and bar 108 (end of Page 3 - Recto, TURN needed!).
    xml = _make_timed_score(130, {35, 36, 71, 72, 107, 108}, bpm=96)
    single_sided = split_score(xml, tmp_path / "single", optimize_page_turns=True, duplex_page_turns=False)[0]
    duplex = split_score(xml, tmp_path / "duplex", optimize_page_turns=True, duplex_page_turns=True)[0]

    single_breaks = ET.parse(single_sided.output_path).xpath("//measure[print/@new-page='yes']/@number")
    duplex_breaks = ET.parse(duplex.output_path).xpath("//measure[print/@new-page='yes']/@number")
    # Single-sided breaks after 36, 72, 108 (3 breaks); duplex breaks ONLY after odd Recto pages 36 & 108 (2 breaks)!
    assert single_breaks == ["37", "73", "109"]
    assert duplex_breaks == ["37", "109"]
    assert duplex.page_turn_breaks == 2


def test_orchestral_paper_sizes_and_mirrored_duplex_binding_margins(tmp_path: Path):
    xml = _make_timed_score(52, {35, 36}, bpm=96)
    part = split_score(xml, tmp_path / "part", optimize_page_turns=True)[0]

    b4_pdf = export_musicxml_to_pdf(part.output_path, tmp_path / "part_b4.pdf", paper_size="b4", duplex_gutter_pt=18.0)
    concert_pdf = export_musicxml_to_pdf(part.output_path, tmp_path / "part_9x12.pdf", paper_size="concert")

    with pymupdf.open(b4_pdf) as doc:
        assert len(doc) == 2
        assert abs(doc[0].rect.width - 708.66) < 1.0 and abs(doc[0].rect.height - 1000.63) < 1.0
        # Verify mirrored gutter shifts Page 1 (Recto) content rightward vs Page 2 (Verso) leftward
        p1_x0 = min(b[0] for b in doc[0].get_text("blocks"))
        p2_x0 = min(b[0] for b in doc[1].get_text("blocks"))
        assert p1_x0 > p2_x0 + 10.0, f"Expected Recto left gutter > Verso left margin: p1={p1_x0}, p2={p2_x0}"

    with pymupdf.open(concert_pdf) as doc:
        assert len(doc) == 2
        assert abs(doc[0].rect.width - 648.0) < 1.0 and abs(doc[0].rect.height - 864.0) < 1.0

    with pytest.raises(ValueError, match="paper_size"):
        export_musicxml_to_pdf(part.output_path, tmp_path / "bad.pdf", paper_size="tabloid_invalid")


def test_score_wide_insert_and_delete_measure_keeps_all_parts_aligned():
    from symscore.editor import delete_measure, insert_measure
    from symscore.validator import validate_musicxml
    from tests.fixtures import build_orchestral_full_score

    full = build_orchestral_full_score()  # 5 parts x 4 measures
    # Insert after bar 2 across ALL 5 parts simultaneously
    added = insert_measure(full, "P4", "2", position="after", all_parts=True)
    root_add = ET.fromstring(added)
    assert [len(p.findall("./measure")) for p in root_add.findall("./part")] == [5] * 5
    assert validate_musicxml(added).error_count == 0
    # Verify bar 3 is a clean whole-measure rest in every part
    for p in root_add.findall("./part"):
        m3 = p.find("./measure[@number='3']")
        assert m3 is not None and m3.find("./note/rest[@measure='yes']") is not None

    # Delete bar 3 across ALL 5 parts simultaneously -> back to 4 bars each, 0 errors
    removed = delete_measure(added, "P4", "3", all_parts=True)
    root_rem = ET.fromstring(removed)
    assert [len(p.findall("./measure")) for p in root_rem.findall("./part")] == [4] * 5
    assert validate_musicxml(removed).error_count == 0


def test_condense_divisi_parts_marks_unison_and_divisi_and_roundtrips(tmp_path: Path):
    from symscore.ops import condense_divisi_parts, merge_parts
    from symscore.validator import validate_musicxml

    def _make_part(name: str, steps: list[str]) -> bytes:
        root = ET.Element("score-partwise", version="4.0")
        sp = ET.SubElement(ET.SubElement(root, "part-list"), "score-part", id="P1")
        ET.SubElement(sp, "part-name").text = name
        p = ET.SubElement(root, "part", id="P1")
        for idx, st in enumerate(steps, 1):
            m = ET.SubElement(p, "measure", number=str(idx))
            if idx == 1:
                attr = ET.SubElement(m, "attributes")
                ET.SubElement(attr, "divisions").text = "2"
                ET.SubElement(ET.SubElement(attr, "key"), "fifths").text = "0"
                tm = ET.SubElement(attr, "time")
                ET.SubElement(tm, "beats").text = "4"
                ET.SubElement(tm, "beat-type").text = "4"
                cl = ET.SubElement(attr, "clef")
                ET.SubElement(cl, "sign").text = "G"
                ET.SubElement(cl, "line").text = "2"
            n = ET.SubElement(m, "note")
            pt = ET.SubElement(n, "pitch")
            ET.SubElement(pt, "step").text = st
            ET.SubElement(pt, "octave").text = "5"
            ET.SubElement(n, "duration").text = "8"
            ET.SubElement(n, "voice").text = "1"
            ET.SubElement(n, "type").text = "whole"
        return serialize_musicxml(root)

    # Bar 1: unison (C/C), Bar 2: divisi (E/C), Bar 3: unison (G/G)
    fl1 = _make_part("Flute 1", ["C", "E", "G"])
    fl2 = _make_part("Flute 2", ["C", "C", "G"])

    condensed_xml, meta = condense_divisi_parts(fl1, fl2, combined_name="Flute 1, 2")
    assert validate_musicxml(condensed_xml).error_count == 0
    assert meta["unison_measures"] == [1, 3]
    assert meta["divisi_measures"] == [2]
    doc = ET.fromstring(condensed_xml)
    m1, m2, m3 = doc.findall("./part/measure")
    # Bar 1 has 1 voice (a 2), Bar 2 has 2 voices (divisi), Bar 3 returns to 1 voice (a 2)
    assert len(m1.findall("./note")) == 1
    assert len(m2.findall("./note")) == 2 and m2.find("./backup") is not None
    assert len(m3.findall("./note")) == 1
    assert any("a 2" in (w.text or "") for w in m3.findall(".//words"))

    # Round-trip split_divisi_voices back into 2 parts and check exact notes!
    parts = split_score(condensed_xml, tmp_path / "uncondensed", split_divisi_voices=True)
    assert len(parts) == 2
    assert ET.parse(parts[0].output_path).xpath("//pitch/step/text()") == ["C", "E", "G"]
    assert ET.parse(parts[1].output_path).xpath("//pitch/step/text()") == ["C", "C", "G"]


def test_web_api_orchestral_pro_endpoints(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient

    from symscore.web import app as web_app
    from tests.fixtures import build_orchestral_full_score

    monkeypatch.setattr(web_app, "DATA_ROOT", tmp_path)
    client = TestClient(web_app.app)

    # 1. Inspect -> Score-wide insert -> Score-wide delete
    full = build_orchestral_full_score()
    insp = client.post("/api/inspect", files={"file": ("full.musicxml", full, "application/xml")})
    assert insp.status_code == 200
    d0 = insp.json()
    ins = client.post(
        "/api/editor/insert-measure",
        json={"job_id": d0["job_id"], "filename": d0["filename"], "revision": d0["revision"],
              "part_id": "P4", "measure": "2", "position": "after", "all_parts": True},
    )
    assert ins.status_code == 200
    d1 = ins.json()
    assert [p["measure_count"] for p in d1["validation"]["parts"]] == [5] * 5
    dele = client.post(
        "/api/editor/delete-measure",
        json={"job_id": d1["job_id"], "filename": d1["filename"], "revision": d1["revision"],
              "part_id": "P4", "measure": "3", "all_parts": True},
    )
    assert dele.status_code == 200
    assert [p["measure_count"] for p in dele.json()["validation"]["parts"]] == [4] * 5

    # 2. Export PDF with orchestral B4 paper & mirrored duplex gutter + reject invalid paper
    pdf_resp = client.post(
        "/api/export-pdf",
        json={"job_id": d0["job_id"], "filename": d0["filename"], "paper_size": "b4", "duplex_gutter_pt": 14.0},
    )
    assert pdf_resp.status_code == 200
    bad_pdf = client.post(
        "/api/export-pdf",
        json={"job_id": d0["job_id"], "filename": d0["filename"], "paper_size": "invalid_paper"},
    )
    assert bad_pdf.status_code == 400

    # 3. Condense endpoint on two parts
    part_a = _make_timed_score(4, set(), bpm=96)
    part_b = _make_timed_score(4, {2}, bpm=96)
    cond = client.post(
        "/api/condense",
        files=[
            ("file_a", ("fl1.musicxml", part_a, "application/xml")),
            ("file_b", ("fl2.musicxml", part_b, "application/xml")),
        ],
        data={"combined_name": "Flute 1, 2"},
    )
    assert cond.status_code == 200
    cdata = cond.json()
    assert cdata["meta"]["unison_measures"] == [1, 3, 4]
    assert cdata["meta"]["divisi_measures"] == [2]
    assert cdata["validation"]["error_count"] == 0
