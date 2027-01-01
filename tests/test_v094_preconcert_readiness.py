"""Tests for v0.9.4 Berlin-Philharmonic Pre-Concert Stage-Readiness Gate, Auto-Prepare & Pitch-Mode API."""

from __future__ import annotations

import fitz
from lxml import etree

from symscore.orchestra_v094 import (
    audit_preconcert_readiness,
    auto_prepare_orchestral_score,
    build_preconcert_readiness_pdf,
)


def _unprepared_symphony_xml() -> bytes:
    """Deliberately unprepared orchestral score:
    - Out-of-order parts (Cello before Flute) & missing brackets
    - Missing rehearsal mark on part 2 (structural mismatch)
    - 14-bar consecutive rest in Flute before entrance on bar 15 with NO cue note!
    - Missing concert-hall page layout
    """
    p1_bars = []
    p2_bars = []
    for i in range(1, 26):
        attrs1 = (
            "<attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
            "<time><beats>4</beats><beat-type>4</beat-type></time>"
            "<clef><sign>F</sign><line>4</line></clef></attributes>"
            if i == 1
            else ""
        )
        attrs2 = (
            "<attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
            "<time><beats>4</beats><beat-type>4</beat-type></time>"
            "<clef><sign>G</sign><line>2</line></clef></attributes>"
            if i == 1
            else ""
        )
        reh1 = (
            '<direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type><sound tempo="120"/></direction>'
            if i == 1
            else ""
        )
        # Cello plays every bar; Violin I omits rehearsal A so sync_structural MUST repair non-master parts too!
        p1_bars.append(
            f'<measure number="{i}">{attrs1}{reh1}<note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>'
        )
        # Flute rests for bars 1..14, then enters on bar 15 (14 consecutive rest bars without cue!)
        if i <= 14:
            note2 = '<note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note>'
        else:
            note2 = '<note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>'
        p2_bars.append(f'<measure number="{i}">{attrs2}{note2}</measure>')

    v1_bars = "".join(p1_bars).replace(
        '<direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type><sound tempo="120"/></direction>',
        "",
    ).replace("<step>C</step><octave>3</octave>", "<step>E</step><octave>5</octave>").replace(
        "<sign>F</sign><line>4</line>", "<sign>G</sign><line>2</line>"
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Berlin Pre-Concert Test Symphony</work-title></work>
  <identification><creator type="composer">Test Conductor</creator></identification>
  <part-list>
    <score-part id="P_VC"><part-name>Cello</part-name></score-part>
    <score-part id="P_FL"><part-name>Flute 1</part-name></score-part>
    <score-part id="P_V1"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P_VC">{"".join(p1_bars)}</part>
  <part id="P_FL">{"".join(p2_bars)}</part>
  <part id="P_V1">{v1_bars}</part>
</score-partwise>""".encode("utf-8")


def test_preconcert_readiness_audit_and_auto_prepare_lifts_score_to_stage_ready():
    raw = _unprepared_symphony_xml()
    before = audit_preconcert_readiness(raw, order_preset="philharmonic_full", paper_preset="b4")
    # Unprepared score should flag out-of-order, missing brackets, structural P0 (rehearsal A missing on P_FL),
    # 1 uncued 14-bar rest in Flute, and missing B4 concert page layout!
    assert before["grade"] == "BLOCKED"
    assert before["score"] < 70
    assert before["uncued_entrances_count"] == 1
    assert before["uncued_entrances"][0]["part_id"] == "P_FL"
    assert before["uncued_entrances"][0]["rest_bars"] == 14
    assert len(before["action_plan"]) >= 3

    # One-click Auto-Prepare for Stage
    prepared_xml, meta = auto_prepare_orchestral_score(
        raw,
        order_preset="philharmonic_full",
        paper_preset="b4",
        add_cues=True,
        min_rest_bars=12,
        sync_structural=True,
        optimize_turns=True,
    )
    assert meta["delta_score"] > 25
    assert meta["after_score"] >= 95
    assert meta["after_grade"] == "STAGE_READY"
    assert "standardize_order" in meta["steps_applied"]
    assert "sync_structural" in meta["steps_applied"]
    assert "generate_cues" in meta["steps_applied"]

    proot = etree.fromstring(prepared_xml)
    # Flute is now first (Bärenreiter order), followed by Violin I, Cello
    assert [p.get("id") for p in proot.findall("./part")] == ["P_FL", "P_V1", "P_VC"]
    # Cue notes injected before bar 15 in P_FL
    assert proot.find("./part[@id='P_FL']//note/cue") is not None


def test_preconcert_readiness_certificate_pdf_and_cjk():
    raw = _unprepared_symphony_xml()
    pdf_bytes, rep = build_preconcert_readiness_pdf(raw)
    assert pdf_bytes.startswith(b"%PDF-") and b"%%EOF" in pdf_bytes
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    txt = doc[0].get_text()
    assert "PRE-CONCERT STAGE-READINESS CERTIFICATE" in txt
    assert "BLOCKED" in txt
    assert "PRIORITIZED LIBRARIAN ACTION PLAN" in txt
    assert "[CUE]" in txt
    doc.close()

    # After Auto-Prepare -> STAGE_READY certificate
    prep_xml, _ = auto_prepare_orchestral_score(raw)
    pdf_ok, rep_ok = build_preconcert_readiness_pdf(prep_xml)
    assert rep_ok["grade"] == "STAGE_READY"
    doc2 = fitz.open(stream=pdf_ok, filetype="pdf")
    txt2 = doc2[0].get_text()
    assert "STAGE_READY" in txt2
    doc2.close()


def test_v094_fastapi_endpoints_and_pitch_mode():
    from fastapi.testclient import TestClient

    from symscore.web.app import app

    client = TestClient(app)
    raw = _unprepared_symphony_xml()

    # 1. Pre-Concert Readiness JSON
    r1 = client.post(
        "/api/score/preconcert-readiness",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"roster_preset": "classical_12_10_8_8_6", "order_preset": "philharmonic_full", "paper_preset": "b4"},
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["grade"] == "BLOCKED"

    # 2. Pre-Concert Readiness PDF
    r2 = client.post(
        "/api/score/preconcert-readiness-pdf",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"roster_preset": "classical_12_10_8_8_6", "order_preset": "philharmonic_full", "paper_preset": "b4"},
    )
    assert r2.status_code == 200, r2.text
    dl2 = client.get(r2.json()["download_url"])
    assert dl2.status_code == 200 and dl2.content.startswith(b"%PDF-")

    # 3. Auto-Prepare Stage
    r3 = client.post(
        "/api/score/auto-prepare",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"order_preset": "philharmonic_full", "paper_preset": "b4", "roster_preset": "classical_12_10_8_8_6"},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["meta"]["after_grade"] == "STAGE_READY"
    dl3 = client.get(r3.json()["download_url"])
    assert dl3.status_code == 200 and b"<score-partwise" in dl3.content

    # 4. Pitch Mode (Concert Score vs Transposed Score — A01 single canonical route, default concert, include_preview=false)
    r4 = client.post(
        "/api/score/pitch-mode",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"include_preview": "false"},
    )
    assert r4.status_code == 200, r4.text
    assert "render" not in r4.json()
    dl4 = client.get(r4.json()["download_url"])
    assert dl4.status_code == 200 and b"<concert-score" in dl4.content

    # 5. Batch Queue preconcert_prepare
    r5 = client.post(
        "/api/score/batch-process",
        files=[("files", ("mvt1.musicxml", raw, "application/xml"))],
        data={"task": "preconcert_prepare", "preset": "b4"},
    )
    assert r5.status_code == 200, r5.text
    assert r5.json()["succeeded"] == 1
    assert r5.json()["items"][0]["meta"]["after_grade"] == "STAGE_READY"

    # A01: Zero duplicate /api/score/pitch-mode routes
    pitch_routes = [r for r in app.routes if getattr(r, "path", None) == "/api/score/pitch-mode"]
    assert len(pitch_routes) == 1

    # A08: Truncated MXL returns HTTP 400 (never 500)
    r_bad = client.post(
        "/api/score/preconcert-readiness",
        files={"file": ("trunc.mxl", b"PK\x03\x04\x14\x00", "application/octet-stream")},
    )
    assert r_bad.status_code == 400


def test_a02_a03_a04_a05_a07_edge_cases():
    import pytest

    # A07: Invalid roster_preset raises ValueError
    raw = _unprepared_symphony_xml()
    with pytest.raises(ValueError, match="roster preset"):
        audit_preconcert_readiness(raw, roster_preset="invalid_roster")

    # A02: STAGE_READY PDF has pure ASCII "Barenreiter" (never corrupted "Brenreiter" from missing U+00E4!)
    prep_xml, _ = auto_prepare_orchestral_score(raw)
    pdf_ok, _ = build_preconcert_readiness_pdf(prep_xml)
    doc = fitz.open(stream=pdf_ok, filetype="pdf")
    txt = doc[0].get_text()
    doc.close()
    assert "Barenreiter order & family brackets verified" in txt
    assert "Brenreiter" not in txt

    # A03: Unpitched percussion & Grand Pause do NOT trigger false uncued-entrance warnings!
    perc_bars = "".join(
        f'<measure number="{i}">'
        + ('<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>percussion</sign><line>2</line></clef></attributes>' if i == 1 else "")
        + ('<note><rest/><duration>4</duration><type>whole</type></note>' if i <= 14 else '<note><unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched><duration>4</duration><type>whole</type></note>')
        + "</measure>"
        for i in range(1, 16)
    )
    fl_tutti_rest = "".join(
        f'<measure number="{i}">'
        + ('<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else "")
        + ('<note><rest/><duration>4</duration><type>whole</type></note>' if i <= 14 else '<note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note>')
        + "</measure>"
        for i in range(1, 16)
    )
    # A04: Partial brackets (only Woodwinds bracketed while Strings are unbracketed!) MUST fail brackets_ok!
    partial_bracket_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <part-group type="start" number="1"><group-symbol>bracket</group-symbol></part-group>
    <score-part id="P_FL"><part-name>Flute 1</part-name></score-part>
    <score-part id="P_OB"><part-name>Oboe 1</part-name></score-part>
    <part-group type="stop" number="1"/>
    <score-part id="P_PERC"><part-name>Snare Drum</part-name></score-part>
    <score-part id="P_V1"><part-name>Violin I</part-name></score-part>
    <score-part id="P_V2"><part-name>Violin II</part-name></score-part>
  </part-list>
  <part id="P_FL">{fl_tutti_rest}</part>
  <part id="P_OB">{fl_tutti_rest}</part>
  <part id="P_PERC">{perc_bars}</part>
  <part id="P_V1">{fl_tutti_rest}</part>
  <part id="P_V2">{fl_tutti_rest}</part>
</score-partwise>""".encode("utf-8")
    rep = audit_preconcert_readiness(partial_bracket_xml, paper_preset="b4")
    # A03: Zero uncued entrances because P_PERC is unpitched AND all pitched parts rest together (Grand Pause)!
    assert rep["uncued_entrances_count"] == 0
    # A04: Strings (Vln I + Vln II) lack a closed bracket -> brackets_ok MUST be False!
    assert rep["brackets_ok"] is False

    # A05: A4 layout MUST fail paper_preset="b4" and pass paper_preset="a4"!
    prep_a4, meta_a4 = auto_prepare_orchestral_score(raw, paper_preset="a4")
    assert meta_a4["after_grade"] == "STAGE_READY"
    rep_b4_on_a4 = audit_preconcert_readiness(prep_a4, paper_preset="b4")
    assert rep_b4_on_a4["layout_audit"]["has_concert_page_layout"] is False
    assert rep_b4_on_a4["grade"] == "WARNING"

