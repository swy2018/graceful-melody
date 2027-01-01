"""Non-vacuous unit & API tests for all v0.9.0 Symphony Orchestra Power Tools."""

from __future__ import annotations

import io
from pathlib import Path

import fitz
from fastapi.testclient import TestClient
from lxml import etree
from PIL import Image, ImageDraw

from symscore.ops import serialize_musicxml
from symscore.orchestra_pro import _part_written_to_sounding
from symscore.orchestra_v090 import (
    apply_concert_page_layout,
    attach_scan_measure_bboxes,
    condense_wind_parts,
    explode_condensed_part,
    impose_duplex_booklet_pdf,
    substitute_transposing_instrument,
)
from symscore.validator import parse_musicxml, validate_musicxml
from symscore.web.app import app


def _make_two_flute_score() -> bytes:
    """Two flutes in C: bar 1 unison (a 2), bar 2 Flute 1 solo, bar 3 Flute 2 solo, bar 4 harmony."""
    root = etree.Element("score-partwise", version="4.0")
    pl = etree.SubElement(root, "part-list")
    for pid, name in (("P1", "Flute 1"), ("P2", "Flute 2")):
        sp = etree.SubElement(pl, "score-part", id=pid)
        etree.SubElement(sp, "part-name").text = name

    def add_note(m, step, octv, dur=4, rest=False):
        n = etree.SubElement(m, "note")
        if rest:
            etree.SubElement(n, "rest", measure="yes")
        else:
            p = etree.SubElement(n, "pitch")
            etree.SubElement(p, "step").text = step
            etree.SubElement(p, "octave").text = str(octv)
        etree.SubElement(n, "duration").text = str(dur)
        etree.SubElement(n, "voice").text = "1"
        if not rest:
            etree.SubElement(n, "type").text = "whole"

    for pid in ("P1", "P2"):
        part = etree.SubElement(root, "part", id=pid)
        for m_no in range(1, 5):
            m = etree.SubElement(part, "measure", number=str(m_no))
            if m_no == 1:
                a = etree.SubElement(m, "attributes")
                etree.SubElement(a, "divisions").text = "1"
                etree.SubElement(etree.SubElement(a, "key"), "fifths").text = "0"
                t = etree.SubElement(a, "time")
                etree.SubElement(t, "beats").text = "4"
                etree.SubElement(t, "beat-type").text = "4"
                c = etree.SubElement(a, "clef")
                etree.SubElement(c, "sign").text = "G"
                etree.SubElement(c, "line").text = "2"
            if m_no == 1:
                add_note(m, "G", 5)  # unison
            elif m_no == 2:
                add_note(m, "A", 5, rest=(pid == "P2"))  # solo 1
            elif m_no == 3:
                add_note(m, "F", 5, rest=(pid == "P1"))  # solo 2
            else:
                add_note(m, "C" if pid == "P1" else "E", 5)  # two-voice harmony
    return serialize_musicxml(root)


def _make_clarinet_bb_score() -> bytes:
    """Clarinet in Bb playing written D5 E5 F#5 G5 (key 2 sharps -> sounding C5 D5 E5 F5 in C major)."""
    root = etree.Element("score-partwise", version="4.0")
    pl = etree.SubElement(root, "part-list")
    sp = etree.SubElement(pl, "score-part", id="P1")
    etree.SubElement(sp, "part-name").text = "Clarinet in Bb"
    part = etree.SubElement(root, "part", id="P1")
    m1 = etree.SubElement(part, "measure", number="1")
    a = etree.SubElement(m1, "attributes")
    etree.SubElement(a, "divisions").text = "1"
    etree.SubElement(etree.SubElement(a, "key"), "fifths").text = "2"
    t = etree.SubElement(a, "time")
    etree.SubElement(t, "beats").text = "4"
    etree.SubElement(t, "beat-type").text = "4"
    c = etree.SubElement(a, "clef")
    etree.SubElement(c, "sign").text = "G"
    etree.SubElement(c, "line").text = "2"
    tr = etree.SubElement(a, "transpose")
    etree.SubElement(tr, "diatonic").text = "-1"
    etree.SubElement(tr, "chromatic").text = "-2"
    for st, alt in (("D", 0), ("E", 0), ("F", 1), ("G", 0)):
        n = etree.SubElement(m1, "note")
        p = etree.SubElement(n, "pitch")
        etree.SubElement(p, "step").text = st
        if alt:
            etree.SubElement(p, "alter").text = str(alt)
        etree.SubElement(p, "octave").text = "5"
        etree.SubElement(n, "duration").text = "1"
        etree.SubElement(n, "voice").text = "1"
        etree.SubElement(n, "type").text = "quarter"
    return serialize_musicxml(root)


def test_condense_and_explode_wind_parts_roundtrip() -> None:
    src = _make_two_flute_score()
    condensed, meta = condense_wind_parts(src, "P1", "P2", combined_name="Flutes 1 & 2")
    assert meta["a2_bars"] == 1
    assert meta["solo1_bars"] == 1
    assert meta["solo2_bars"] == 1
    assert meta["two_voice_bars"] == 1
    c_root = parse_musicxml(condensed)
    assert len(c_root.findall("./part")) == 1
    words = [w.text for w in c_root.findall(".//direction-type/words")]
    assert "a 2" in words and "1." in words and "2." in words
    assert validate_musicxml(condensed).error_count == 0

    exploded, emeta = explode_condensed_part(condensed, "P1", name_1="Flute 1", name_2="Flute 2")
    assert emeta["a2_bars"] == 1
    assert emeta["solo_bars"] == 2
    assert emeta["two_voice_bars"] == 1
    e_root = parse_musicxml(exploded)
    parts = e_root.findall("./part")
    assert len(parts) == 2
    # Bar 4 Player 1 has C5, Player 2 has E5
    assert parts[0].findtext("./measure[@number='4']/note/pitch/step") == "C"
    assert parts[1].findtext("./measure[@number='4']/note/pitch/step") == "E"
    # Bar 2 Player 2 rests; Bar 3 Player 1 rests
    assert parts[1].find("./measure[@number='2']/note/rest") is not None
    assert parts[0].find("./measure[@number='3']/note/rest") is not None
    assert validate_musicxml(exploded).error_count == 0


def test_substitute_clarinet_bb_to_clarinet_a_preserves_sounding_pitch() -> None:
    bb_xml = _make_clarinet_bb_score()
    a_xml, meta = substitute_transposing_instrument(bb_xml, "P1", "clarinet_a")
    assert meta["new_name"] == "Clarinet in A"
    assert meta["notes_updated"] == 4
    root = parse_musicxml(a_xml)
    # Clarinet in A sounding C5 D5 E5 F5 => written Eb5 F5 G5 Ab5 (key = -3 flats!)
    assert root.findtext(".//attributes/key/fifths") == "-3"
    assert root.findtext(".//attributes/transpose/chromatic") == "-3"
    assert root.findtext(".//attributes/transpose/diatonic") == "-2"
    pitches = [
        (n.findtext("./pitch/step"), int(n.findtext("./pitch/alter") or "0"), int(n.findtext("./pitch/octave")))
        for n in root.findall(".//measure[@number='1']/note")
    ]
    assert pitches == [("E", -1, 5), ("F", 0, 5), ("G", 0, 5), ("A", -1, 5)]
    assert validate_musicxml(a_xml).error_count == 0


def test_concert_layout_b4_and_duplex_booklet_imposition() -> None:
    xml = _make_two_flute_score()
    laid, meta = apply_concert_page_layout(xml, preset="b4", consolidate_multirests=True)
    assert meta["preset"] == "b4"
    assert meta["width_mm"] == 250.0 and meta["height_mm"] == 353.0
    r = parse_musicxml(laid)
    assert r.findtext("./defaults/page-layout/page-width") is not None
    assert len(r.findall("./defaults/page-layout/page-margins")) == 2

    # Build a 5-page test PDF -> booklet must pad to 8 pages = 4 spreads (2 duplex sheets)
    src_doc = fitz.open()
    for pno in range(1, 6):
        pg = src_doc.new_page(width=595, height=842)
        pg.insert_text((72, 120), f"Part Page {pno}")
    raw_pdf = src_doc.tobytes()
    src_doc.close()

    bk_bytes, bmeta = impose_duplex_booklet_pdf(raw_pdf, preset="b4", add_fold_marks=True)
    assert bmeta["source_pages"] == 5
    assert bmeta["padded_pages"] == 8
    assert bmeta["duplex_sheets"] == 2
    assert bmeta["spread_order"] == [(8, 1), (2, 7), (6, 3), (4, 5)]
    out_doc = fitz.open(stream=bk_bytes, filetype="pdf")
    assert len(out_doc) == 4
    assert out_doc[0].rect.width > out_doc[0].rect.height  # 2-up landscape spread
    out_doc.close()


def test_scan_measure_bbox_mapper_attaches_valid_normalized_boxes(tmp_path: Path) -> None:
    img_path = tmp_path / "scan_p1.png"
    im = Image.new("RGB", (800, 600), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    for y0 in (100, 320):
        for s in range(5):
            dr.line((40, y0 + s * 12, 760, y0 + s * 12), fill=(20, 20, 20), width=2)
    im.save(img_path)

    mc = [
        {"measure": 1, "staff_index": 0, "score": 0.95, "level": "green"},
        {"measure": 2, "staff_index": 0, "score": 0.80, "level": "yellow"},
        {"measure": 3, "staff_index": 1, "score": 0.50, "level": "red"},
        {"measure": 4, "staff_index": 1, "score": 0.92, "level": "green"},
    ]
    out = attach_scan_measure_bboxes(mc, [img_path])
    assert len(out) == 4
    for item in out:
        assert item["page"] == 0
        x0, y0, x1, y1 = item["bbox"]
        assert 0.0 <= x0 < x1 <= 1.0
        assert 0.0 <= y0 < y1 <= 1.0
    # Staff 0 sits above Staff 1; Measure 1 sits left of Measure 2
    assert out[0]["bbox"][1] < out[2]["bbox"][1]
    assert out[0]["bbox"][0] < out[1]["bbox"][0]

    # F4 regression: physical 1-based page_starts must match bar_position (not printed measure),
    # keeping pickup bars (measure=0, bar_position=1) and repeated measure numbers on their exact pages.
    img_p2 = tmp_path / "scan_p2.png"
    im.save(img_p2)
    mc_pickup = [
        {"measure": 0, "bar_position": 1, "staff_index": 0, "score": 0.9, "level": "green"},
        {"measure": 1, "bar_position": 2, "staff_index": 0, "score": 0.9, "level": "green"},
        {"measure": 2, "bar_position": 3, "staff_index": 1, "score": 0.9, "level": "green"},
        {"measure": 1, "bar_position": 4, "staff_index": 1, "score": 0.9, "level": "green"},
    ]
    out_p = attach_scan_measure_bboxes(mc_pickup, [img_path, img_p2], page_starts=[1, 3])
    assert [it["page"] for it in out_p] == [0, 0, 1, 1], [it["page"] for it in out_p]


def test_v090_fastapi_endpoints_end_to_end() -> None:
    client = TestClient(app)
    flutes = _make_two_flute_score()
    cl_bb = _make_clarinet_bb_score()

    r1 = client.post(
        "/api/score/condense-winds",
        files={"file": ("flutes.musicxml", flutes, "application/xml")},
        data={"part_id_1": "P1", "part_id_2": "P2", "combined_name": "Flutes 1-2"},
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["meta"]["a2_bars"] == 1

    r2 = client.post(
        "/api/score/substitute-instrument",
        files={"file": ("cl.musicxml", cl_bb, "application/xml")},
        data={"part_id": "P1", "target_instrument": "clarinet_a"},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["meta"]["new_name"] == "Clarinet in A"

    r3 = client.post(
        "/api/score/concert-layout",
        files={"file": ("cl.musicxml", cl_bb, "application/xml")},
        data={"preset": "concert_9x12", "consolidate_multirests": "true"},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["meta"]["preset"] == "concert_9x12"

    r4 = client.post(
        "/api/score/batch-process",
        files=[
            ("files", ("mvt1.musicxml", flutes, "application/xml")),
            ("files", ("mvt2.musicxml", cl_bb, "application/xml")),
        ],
        data={"task": "concert_layout", "preset": "b4"},
    )
    assert r4.status_code == 200, r4.text
    bjson = r4.json()
    assert bjson["total"] == 2 and bjson["succeeded"] == 2 and bjson["failed"] == 0
    assert bjson["zip_url"] and bjson["zip_url"].endswith("/batch_processed.zip")
    z_resp = client.get(bjson["zip_url"])
    assert z_resp.status_code == 200 and z_resp.content.startswith(b"PK")


def test_v090_blind_audit_regression_guards(monkeypatch) -> None:
    import pytest
    from symscore.external_omr import find_external_omr_provider

    client = TestClient(app)
    cl_bb = _make_clarinet_bb_score()

    # B02: Path traversal in preset / target_instrument / batch filename must be rejected with 400
    r_bad_bk = client.post(
        "/api/score/export-booklet",
        files={"file": ("part.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")},
        data={"preset": "/../../../../evil"},
    )
    assert r_bad_bk.status_code == 400
    r_bad_sub = client.post(
        "/api/score/substitute-instrument",
        files={"file": ("cl.musicxml", cl_bb, "application/xml")},
        data={"part_id": "P1", "target_instrument": "../evil"},
    )
    assert r_bad_sub.status_code == 400

    # B01: Batch queue supports cue_notes, strip_rehearsal, substitute_instrument + ZIP delivery
    r_bat_sub = client.post(
        "/api/score/batch-process",
        files=[("files", ("../evil.musicxml", cl_bb, "application/xml")), ("files", ("../evil.musicxml", cl_bb, "application/xml"))],
        data={"task": "substitute_instrument", "target_instrument": "clarinet_a", "part_id": "P1"},
    )
    assert r_bat_sub.status_code == 200, r_bat_sub.text
    bj = r_bat_sub.json()
    assert bj["succeeded"] == 2 and bj["zip_url"]
    assert bj["items"][0]["output"] != bj["items"][1]["output"]

    # B03 + B06: Reject condensing different transpositions (Clarinet Bb + Horn F)
    diff_tr = b"""<?xml version="1.0" encoding="UTF-8"?>
    <score-partwise version="4.0">
      <part-list>
        <score-part id="P1"><part-name>Cl Bb</part-name></score-part>
        <score-part id="P2"><part-name>Horn F</part-name></score-part>
      </part-list>
      <part id="P1"><measure number="1"><attributes><divisions>1</divisions><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
      <part id="P2"><measure number="1"><attributes><divisions>2</divisions><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><type>whole</type></note></measure></part>
    </score-partwise>"""
    with pytest.raises(ValueError, match="transposition"):
        condense_wind_parts(diff_tr, "P1", "P2")

    # B06 + B07: Differing divisions LCM + <tie> before <voice> + unique <score-instrument id> on explode
    same_tr_diff_div = b"""<?xml version="1.0" encoding="UTF-8"?>
    <score-partwise version="4.0">
      <part-list>
        <score-part id="P1"><part-name>Fl 1</part-name><score-instrument id="P1-I1"><instrument-name>Flute</instrument-name></score-instrument></score-part>
        <score-part id="P2"><part-name>Fl 2</part-name><score-instrument id="P2-I1"><instrument-name>Flute</instrument-name></score-instrument></score-part>
      </part-list>
      <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><tie type="start"/><type>whole</type></note></measure></part>
      <part id="P2"><measure number="1"><attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><type>whole</type></note></measure></part>
    </score-partwise>"""
    c_bytes, _ = condense_wind_parts(same_tr_diff_div, "P1", "P2")
    c_root = parse_musicxml(c_bytes)
    n0_tags = [ch.tag for ch in c_root.findall(".//note")[0]]
    assert n0_tags.index("tie") < n0_tags.index("voice")
    assert c_root.findtext(".//attributes/divisions") == "2"
    assert c_root.findall(".//note")[0].findtext("duration") == "8"
    e_bytes, _ = explode_condensed_part(c_bytes, "P1")
    e_root = parse_musicxml(e_bytes)
    si_ids = [el.get("id") for el in e_root.findall("./part-list/score-part/score-instrument")]
    assert len(si_ids) == 2 and len(set(si_ids)) == 2

    # B04: GRACEFUL_OMR_OFFICIAL_ENDPOINT discovered by find_external_omr_provider
    monkeypatch.delenv("SYMSCORE_EXTERNAL_OMR_URL", raising=False)
    monkeypatch.setenv("GRACEFUL_OMR_OFFICIAL_ENDPOINT", "https://omr.example.com")
    prov = find_external_omr_provider()
    assert prov is not None and prov["endpoint"] == "https://omr.example.com/v1/transcribe"

    # B09: <page-layout> placed after <concert-score/> in <defaults>
    cs_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <score-partwise version="4.0"><defaults><concert-score/></defaults>
      <part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
      <part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes><note><rest measure="yes"/><duration>4</duration></note></measure></part>
    </score-partwise>"""
    laid_cs, _ = apply_concert_page_layout(cs_xml, preset="b4")
    def_tags = [ch.tag for ch in parse_musicxml(laid_cs).find("./defaults")]
    assert def_tags.index("scaling") < def_tags.index("concert-score") < def_tags.index("page-layout")


def test_v090_round2_audit_regression_guards():
    # B1: batch-process task="strip_rehearsal" succeeds & produces ZIP
    rehearsal_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <score-partwise version="4.0">
      <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
      <part id="P1"><measure number="1">
        <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
        <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>
          <notations><technical><down-bow color="#1E40AF"/></technical></notations>
        </note>
      </measure></part>
    </score-partwise>"""
    client = TestClient(app)
    r = client.post(
        "/api/score/batch-process",
        data={"task": "strip_rehearsal"},
        files=[("files", ("mvt1.musicxml", rehearsal_xml, "application/xml"))],
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["succeeded"] == 1 and body["failed"] == 0 and body["zip_url"]

    # B4: substitute_transposing_instrument resets diatonic wrap across mid-piece key changes
    multi_key_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <score-partwise version="4.0">
      <part-list><score-part id="P1"><part-name>Clarinet in C</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1">
          <attributes><divisions>1</divisions><key><fifths>5</fifths></key></attributes>
          <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
        </measure>
        <measure number="2">
          <attributes><key><fifths>0</fifths></key></attributes>
          <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
        </measure>
        <measure number="3">
          <attributes><key><fifths>5</fifths></key></attributes>
          <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
        </measure>
      </part>
    </score-partwise>"""
    sub_bytes, _ = substitute_transposing_instrument(multi_key_xml, "P1", "clarinet_bb")
    s_root = parse_musicxml(sub_bytes)
    ms = s_root.findall("./part/measure")
    # Bar 1: B major (+5) -> Bb clarinet Db major (-5), sounding B4 = written Db5
    assert ms[0].findtext("./attributes/key/fifths") == "-5"
    assert (ms[0].findtext("./note/pitch/step"), ms[0].findtext("./note/pitch/alter")) == ("D", "-1")
    # Bar 2: C major (0) -> Bb clarinet D major (+2), sounding C5 = written D5 (NOT Ebb5!)
    assert ms[1].findtext("./attributes/key/fifths") == "2"
    assert (ms[1].findtext("./note/pitch/step"), ms[1].findtext("./note/pitch/alter")) == ("D", None)
    # Bar 3: back to B major (+5) -> Db major (-5), sounding B4 = written Db5 (no double-wrap!)
    assert ms[2].findtext("./attributes/key/fifths") == "-5"
    assert (ms[2].findtext("./note/pitch/step"), ms[2].findtext("./note/pitch/alter")) == ("D", "-1")

    # B5: condense_wind_parts re-emits <divisions> when returning to div1 and keeps left barline before notes
    cond_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <score-partwise version="4.0">
      <part-list>
        <score-part id="P1"><part-name>Oboe 1</part-name></score-part>
        <score-part id="P2"><part-name>Oboe 2</part-name></score-part>
      </part-list>
      <part id="P1">
        <measure number="1">
          <barline location="left"><repeat direction="forward"/></barline>
          <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
          <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
          <barline location="right"><bar-style>light-heavy</bar-style></barline>
        </measure>
        <measure number="2">
          <note><pitch><step>F</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
        </measure>
      </part>
      <part id="P2">
        <measure number="1">
          <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
          <note><pitch><step>C</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
        </measure>
        <measure number="2">
          <attributes><divisions>1</divisions></attributes>
          <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
        </measure>
      </part>
    </score-partwise>"""
    c2_bytes, _ = condense_wind_parts(cond_xml, "P1", "P2")
    c2_root = parse_musicxml(c2_bytes)
    cm1, cm2 = c2_root.findall("./part/measure")
    # Bar 1: left barline stays before first note, right barline stays after last note
    tags1 = [(el.tag, el.get("location")) for el in cm1]
    left_idx = tags1.index(("barline", "left"))
    first_note_idx = next(i for i, (t, _) in enumerate(tags1) if t == "note")
    right_idx = tags1.index(("barline", "right"))
    assert left_idx < first_note_idx < right_idx
    assert cm1.findtext("./attributes/divisions") == "2"
    # Bar 2: common_div drops back 2 -> 1, so <divisions>1</divisions> MUST be emitted!
    assert cm2.findtext("./attributes/divisions") == "1"
    assert cm2.findall("./note")[0].findtext("duration") == "4"

    # B5-R1: bar 1 div1=2, div2=4 -> common=4; bar 2 m1 sets raw <divisions>1</divisions> while div2 stays 4 -> common still 4!
    # Raw <divisions>1</divisions> MUST be rewritten to 4 so scaled notes match divisions!
    cond_same_lcm = b"""<?xml version="1.0" encoding="UTF-8"?>
    <score-partwise version="4.0">
      <part-list>
        <score-part id="P1"><part-name>Flute 1</part-name></score-part>
        <score-part id="P2"><part-name>Flute 2</part-name></score-part>
      </part-list>
      <part id="P1">
        <measure number="1">
          <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
          <note><pitch><step>G</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
        </measure>
        <measure number="2">
          <attributes><divisions>1</divisions></attributes>
          <note><pitch><step>A</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
        </measure>
      </part>
      <part id="P2">
        <measure number="1">
          <attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
          <note><pitch><step>E</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
        </measure>
        <measure number="2">
          <note><pitch><step>F</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
        </measure>
      </part>
    </score-partwise>"""
    c3_bytes, _ = condense_wind_parts(cond_same_lcm, "P1", "P2")
    c3_ms = parse_musicxml(c3_bytes).findall("./part/measure")
    assert c3_ms[0].findtext("./attributes/divisions") == "4"
    assert c3_ms[1].findtext("./attributes/divisions") == "4"
    assert c3_ms[1].findall("./note")[0].findtext("duration") == "16"

    # B3-R1: symscore.web.app has module-level `re` so string measure parsing never hits NameError
    import symscore.web.app as web_app_mod
    assert hasattr(web_app_mod, "re") and web_app_mod.re.match(r"(\d+)", "12a").group(1) == "12"
