"""Tests for v0.9.3 Berlin-Philharmonic Score Order Standardizer, Conductor Piano Reduction & Instrumentation Sheet."""

from __future__ import annotations

import fitz
from lxml import etree

from symscore.orchestra_v092 import audit_score_consistency
from symscore.orchestra_v093 import (
    analyze_orchestral_instrumentation,
    build_conductor_piano_reduction,
    build_instrumentation_report_pdf,
    classify_orchestral_instrument,
    standardize_orchestral_score_order,
)


def _scrambled_symphony_xml() -> bytes:
    """Deliberately scrambled multi-family orchestral score with transposing instruments (Bb Cl, F Hn, Contrabass)."""
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Symphony No. 93 (Test)</work-title></work>
  <identification><creator type="composer">Test Orchestrator</creator></identification>
  <part-list>
    <score-part id="P_CB"><part-name>Contrabass</part-name><score-instrument id="P_CB-I1"><instrument-name>Contrabass</instrument-name></score-instrument></score-part>
    <score-part id="P_V1"><part-name>Violin I</part-name><score-instrument id="P_V1-I1"><instrument-name>Violin</instrument-name></score-instrument></score-part>
    <score-part id="P_TIMP"><part-name>Timpani</part-name></score-part>
    <score-part id="P_TPT"><part-name>Trumpet in Bb</part-name></score-part>
    <score-part id="P_CL"><part-name>Clarinet in Bb</part-name></score-part>
    <score-part id="P_HN"><part-name>Horn in F 1</part-name></score-part>
    <score-part id="P_FL"><part-name>Flute 1</part-name></score-part>
    <score-part id="P_V2"><part-name>Violin II</part-name></score-part>
    <score-part id="P_OB"><part-name>Oboe 1</part-name></score-part>
    <score-part id="P_SOLO"><part-name>Solo Violin</part-name></score-part>
  </part-list>
  <part id="P_CB">
    <measure number="1">
      <attributes>
        <divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>F</sign><line>4</line><clef-octave-change>-1</clef-octave-change></clef>
        <transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>-1</octave-change></transpose>
      </attributes>
      <direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type><sound tempo="120"/></direction>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>G</step><octave>2</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P_V1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P_TIMP">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><rest/><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P_TPT">
    <measure number="1">
      <attributes>
        <divisions>2</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>
        <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>
      </attributes>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><rest/><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P_CL">
    <measure number="1">
      <attributes>
        <divisions>2</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>
        <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>
      </attributes>
      <!-- Written A4 in Bb Clarinet sounds Concert G4 (MIDI 67)! -->
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><rest/><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P_HN">
    <measure number="1">
      <attributes>
        <divisions>2</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>
        <transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose>
      </attributes>
      <!-- Written G4 in F Horn sounds Concert C4 (MIDI 60)! -->
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><rest/><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P_FL">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <!-- Below standard flute low B3 -> triggers range warning! -->
      <note><pitch><step>A</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>C</step><octave>6</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P_V2">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P_OB">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><rest/><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P_SOLO">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>6</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>B</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""


def test_instrument_classification_edge_cases_en_and_zh():
    assert classify_orchestral_instrument("Contrabass")["family"] == "strings"
    assert classify_orchestral_instrument("Double Bass")["family"] == "strings"
    assert classify_orchestral_instrument("Bass Clarinet in Bb")["family"] == "woodwinds"
    assert classify_orchestral_instrument("English Horn")["family"] == "woodwinds"
    assert classify_orchestral_instrument("Bass Trombone")["family"] == "brass"
    assert classify_orchestral_instrument("Solo Violin")["family"] == "solo"
    assert classify_orchestral_instrument("第一小提琴")["rank"] < classify_orchestral_instrument("第二小提琴")["rank"]
    assert classify_orchestral_instrument("英国管")["family"] == "woodwinds"
    assert classify_orchestral_instrument("圆号 1")["family"] == "brass"
    assert classify_orchestral_instrument("低音提琴")["family"] == "strings"


def test_standardize_orchestral_score_order_berlin_baerenreiter():
    raw = _scrambled_symphony_xml()
    out_xml, meta = standardize_orchestral_score_order(raw, preset="philharmonic_full", add_section_brackets=True)
    assert meta["reordered"] is True
    # Exact Bärenreiter order: Fl -> Ob -> Cl -> Hn -> Tpt -> Timp -> Solo Violin -> Vln I -> Vln II -> Cb
    expected = ["P_FL", "P_OB", "P_CL", "P_HN", "P_TPT", "P_TIMP", "P_SOLO", "P_V1", "P_V2", "P_CB"]
    assert meta["new_order"] == expected

    root = etree.fromstring(out_xml)
    assert [sp.get("id") for sp in root.findall("./part-list/score-part")] == expected
    assert [p.get("id") for p in root.findall("./part")] == expected
    # Section brackets created for Woodwinds (3), Brass (2), Strings (3)
    fams = [b["family"] for b in meta["brackets_created"]]
    assert fams == ["woodwinds", "brass", "strings"]
    # Balanced part-group start/stop pairs
    starts = root.findall("./part-list/part-group[@type='start']")
    stops = root.findall("./part-list/part-group[@type='stop']")
    assert len(starts) == 3 and len(stops) == 3


def test_conductor_piano_reduction_concert_pitch_and_append_mode():
    raw = _scrambled_symphony_xml()
    # 1. Standalone 2-staff Piano Reduction
    red_xml, meta = build_conductor_piano_reduction(raw, append_to_score=False, include_cues=True)
    assert meta["append_to_score"] is False
    assert meta["measures_reduced"] == 2
    assert meta["cues_added"] >= 1
    rroot = etree.fromstring(red_xml)
    assert len(rroot.findall("./part")) == 1
    assert rroot.findtext("./part/measure[@number='1']/attributes/staves") == "2"
    # Verify Bb Clarinet (written A4 -> concert G4) and F Horn (written G4 -> concert C4) and Contrabass (written C3 -> concert C2!)
    m1_pitches = []
    for n in rroot.findall("./part/measure[@number='1']/note"):
        p = n.find("pitch")
        if p is not None:
            m1_pitches.append((p.findtext("step"), p.findtext("octave")))
    assert ("C", "2") in m1_pitches  # Contrabass octave-change=-1 sounding C2 in LH!
    assert ("C", "6") in m1_pitches  # Top melody preserved in RH within playable 10th!
    # Zero beat-sum mismatch in reduction!
    aud = audit_score_consistency(red_xml)
    assert aud["status"] == "clean", aud["issues"]

    # 1b. Direct transposing woodwind/brass concert-pitch check (Bb Clarinet A4->G4, F Horn G4->C4)
    trans_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part>
    <score-part id="P2"><part-name>Horn in F</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
</score-partwise>"""
    tr_red, _ = build_conductor_piano_reduction(trans_xml)
    tr_root = etree.fromstring(tr_red)
    tr_pitches = {(n.findtext("./pitch/step"), n.findtext("./pitch/octave")) for n in tr_root.findall(".//note") if n.find("pitch") is not None}
    assert ("G", "4") in tr_pitches and ("C", "4") in tr_pitches
    assert audit_score_consistency(tr_red)["status"] == "clean"

    # 2. Append to Full Score mode
    app_xml, app_meta = build_conductor_piano_reduction(raw, append_to_score=True)
    aroot = etree.fromstring(app_xml)
    assert len(aroot.findall("./part")) == 11
    assert app_meta["reduction_part_id"] == "P_RED"
    assert aroot.find("./part[@id='P_RED']") is not None


def test_orchestral_instrumentation_daniels_shorthand_range_audit_and_cjk_pdf():
    raw = _scrambled_symphony_xml()
    info = analyze_orchestral_instrumentation(raw, roster_preset="romantic_16_14_12_10_8")
    # 1 Fl, 1 Ob, 1 Cl, 0 Bn -> 1.1.1.0; 1 Hn, 1 Tpt, 0 Tbn, 0 Tba -> 1.1.0.0; Timp.; 1 Solo; Str. (16-14-12-10-8)
    assert "1.1.1.0" in info["daniels_shorthand"]
    assert "1.1.0.0" in info["daniels_shorthand"]
    assert "Timp." in info["daniels_shorthand"]
    assert "1 Solo" in info["daniels_shorthand"]
    assert "Str. (16-14-12-10-8)" in info["daniels_shorthand"]
    # 2 bars of 4/4 at 120 BPM = 8 quarter beats * 0.5s = 4.0s
    assert abs(info["estimated_duration_sec"] - 4.0) < 0.05
    assert info["estimated_duration_label"] == "0'04\""
    # Flute A3 triggers below-standard range warning!
    assert info["range_warnings_count"] == 1
    assert info["range_warnings"][0]["part_id"] == "P_FL"
    assert info["range_warnings"][0]["below_standard"] is True

    # PDF generation (including CJK score test)
    pdf_bytes, _ = build_instrumentation_report_pdf(raw, roster_preset="romantic_16_14_12_10_8")
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    txt = doc[0].get_text()
    assert "1.1.1.0" in txt and "Symphony No. 93" in txt and "RANGE AUDIT WARNINGS" in txt
    doc.close()

    zh_xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>梁祝小提琴协奏曲</work-title></work>
  <identification><creator type="composer">何占豪 · 陈钢</creator></identification>
  <part-list>
    <score-part id="P1"><part-name>独奏小提琴</part-name></score-part>
    <score-part id="P2"><part-name>第一小提琴</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
</score-partwise>""".encode("utf-8")
    zh_pdf, zh_info = build_instrumentation_report_pdf(zh_xml)
    zdoc = fitz.open(stream=zh_pdf, filetype="pdf")
    ztxt = zdoc[0].get_text()
    assert "梁祝" in ztxt and "何占豪" in ztxt and "独奏小提琴" in ztxt
    zdoc.close()
    assert "1 Solo" in zh_info["daniels_shorthand"]


def test_v093_fastapi_endpoints_end_to_end():
    from fastapi.testclient import TestClient

    from symscore.web.app import app

    client = TestClient(app)
    raw = _scrambled_symphony_xml()

    # 1. Standardize score order
    r_ord = client.post(
        "/api/score/standardize-order",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"preset": "philharmonic_full", "add_section_brackets": "true"},
    )
    assert r_ord.status_code == 200, r_ord.text
    assert r_ord.json()["meta"]["reordered"] is True
    assert r_ord.json()["meta"]["new_order"][0] == "P_FL"

    # 2. Conductor Piano Reduction (append mode)
    r_red = client.post(
        "/api/score/piano-reduction",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"append_to_score": "true", "include_cues": "true"},
    )
    assert r_red.status_code == 200, r_red.text
    assert r_red.json()["meta"]["reduction_part_id"] == "P_RED"
    dl_red = client.get(r_red.json()["download_url"])
    assert dl_red.status_code == 200 and b"P_RED" in dl_red.content

    # 3. Instrumentation JSON + PDF
    r_ins = client.post(
        "/api/score/instrumentation",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"roster_preset": "classical_12_10_8_8_6"},
    )
    assert r_ins.status_code == 200, r_ins.text
    assert "1.1.1.0" in r_ins.json()["daniels_shorthand"]
    assert r_ins.json()["range_warnings_count"] == 1

    r_pdf = client.post(
        "/api/score/instrumentation-pdf",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"roster_preset": "classical_12_10_8_8_6"},
    )
    assert r_pdf.status_code == 200, r_pdf.text
    dl_pdf = client.get(r_pdf.json()["download_url"])
    assert dl_pdf.status_code == 200 and dl_pdf.content.startswith(b"%PDF-")

    # 4. Batch queue standardize_order (honoring chamber_strings_first preset — V14)
    r_bat = client.post(
        "/api/score/batch-process",
        files=[("files", ("mvt1.musicxml", raw, "application/xml"))],
        data={"task": "standardize_order", "preset": "chamber_strings_first"},
    )
    assert r_bat.status_code == 200, r_bat.text
    assert r_bat.json()["succeeded"] == 1
    assert r_bat.json()["items"][0]["meta"]["preset"] == "chamber_strings_first"
    assert r_bat.json()["items"][0]["meta"]["new_order"][0] == "P_V1"


def test_v01_v02_classification_edge_cases_and_master_structural_migration():
    # V01: Compound names, plurals, CJK+ASCII digits, Roman numerals, key-suffixed desks
    assert classify_orchestral_instrument("Piccolo Trumpet in Bb")["family"] == "brass"
    assert classify_orchestral_instrument("Piccolo Trumpet in Bb")["daniels_slot"] == "tpt"
    assert classify_orchestral_instrument("Piccolo Clarinet in Eb")["family"] == "woodwinds"
    assert classify_orchestral_instrument("Piccolo Clarinet in Eb")["daniels_slot"] == "cl"
    assert classify_orchestral_instrument("Baritone Horn")["daniels_slot"] == "tba"
    assert classify_orchestral_instrument("Horns 1 & 2")["family"] == "brass"
    assert classify_orchestral_instrument("Horns 1 & 2")["sub_num"] == 1
    assert classify_orchestral_instrument("Cellos")["family"] == "strings"
    assert classify_orchestral_instrument("Tubas")["family"] == "brass"
    assert classify_orchestral_instrument("小提琴1")["daniels_slot"] == "vln1"
    assert classify_orchestral_instrument("小提琴2")["daniels_slot"] == "vln2"
    assert classify_orchestral_instrument("Flute II")["sub_num"] == 2
    assert classify_orchestral_instrument("Horn III in F")["sub_num"] == 3
    assert classify_orchestral_instrument("Trumpet 2 in Bb")["sub_num"] == 2
    assert classify_orchestral_instrument("Horn 1 in F")["sub_num"] < classify_orchestral_instrument("Horn 3 in F")["sub_num"]

    # V02: When old parts[0] (P_CB) moves down and P_FL becomes parts[0], rehearsal/tempo/repeat/fermata migrate!
    raw = _scrambled_symphony_xml()
    out_xml, meta = standardize_orchestral_score_order(raw, preset="philharmonic_full")
    assert meta["migrated_master_marks"] >= 1
    root = etree.fromstring(out_xml)
    new_master = root.findall("./part")[0]
    assert new_master.get("id") == "P_FL"
    assert new_master.find("./measure[@number='1']/direction/direction-type/rehearsal").text == "A"
    assert new_master.find("./measure[@number='1']//sound[@tempo='120']") is not None
    # Downstream duration & instrumentation still read 120 BPM (4.0s, NOT fallback 100 BPM)!
    info = analyze_orchestral_instrumentation(out_xml)
    assert info["initial_bpm"] == 120.0
    assert abs(info["estimated_duration_sec"] - 4.0) < 0.05


def test_v03_v04_v05_v06_v07_v08_piano_reduction_precision():
    # Covers: V03 pickup bar (1-beat anacrusis number="0" implicit="yes"), V04 additive compound meter 3/4+3/8 (4.5q),
    # V05 mid-piece key modulation (bar 1 C -> bar 2 Bb with prefer_flats), V06 cue note skipped,
    # V07 fermata + direction offset rescaled from div=480 to _RED_DIV=24 + stripped <time number="1">,
    # V08 straight 32nd notes with zero orphan tuplets + independent LH whole-note not chopped by RH 8ths!
    complex_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Cello</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="0" implicit="yes">
      <attributes>
        <divisions>480</divisions><key><fifths>0</fifths></key>
        <time number="1"><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type><offset>240</offset></direction>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>480</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="1">
      <attributes>
        <key><fifths>-2</fifths></key>
        <time><beats>3</beats><beat-type>4</beat-type><beats>3</beats><beat-type>8</beat-type></time>
      </attributes>
      <!-- 32nd notes + 8ths + cue note that must be ignored -->
      <note><pitch><step>B</step><alter>-1</alter><octave>5</octave></pitch><duration>60</duration><voice>1</voice><type>32nd</type></note>
      <note><pitch><step>A</step><octave>5</octave></pitch><duration>60</duration><voice>1</voice><type>32nd</type></note>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>360</duration><voice>1</voice><type>eighth</type><dot/></note>
      <note><cue/><pitch><step>E</step><octave>6</octave></pitch><duration>480</duration><voice>1</voice><type>quarter</type></note>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>1200</duration><voice>1</voice><type>half</type><dot/><notations><fermata type="upright"/></notations></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="0" implicit="yes">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="1">
      <attributes><key><fifths>-2</fifths></key><time><beats>3</beats><beat-type>4</beat-type><beats>3</beats><beat-type>8</beat-type></time></attributes>
      <!-- Sustained single bass note across entire 4.5q bar (must NOT be chopped by Violin's 32nd notes!) -->
      <note><pitch><step>B</step><alter>-1</alter><octave>2</octave></pitch><duration>9</duration><voice>1</voice><type>whole</type><notations><fermata type="upright"/></notations></note>
    </measure>
  </part>
</score-partwise>"""
    red_xml, meta = build_conductor_piano_reduction(complex_xml, append_to_score=True)
    rroot = etree.fromstring(red_xml)
    pred = rroot.find("./part[@id='P_RED']")
    assert pred is not None
    m0 = pred.find("./measure[@number='0']")
    m1 = pred.find("./measure[@number='1']")
    # V03: Pickup bar backup == 24 (1 quarter beat at DIV=24), NOT 96 (4/4)!
    assert m0.findtext("./backup/duration") == "24"
    # V07: <time> stripped number="1", <offset> rescaled 240/480*24 == 12!
    assert m0.find("./attributes/time").get("number") is None
    assert m0.findtext("./direction/offset") == "12"
    # V04: Compound meter 3/4+3/8 == 4.5q == 108 units at DIV=24!
    assert m1.findtext("./backup/duration") == "108"
    # V05: Mid-piece modulation to Bb (-2 fifths) emitted in bar 1!
    assert m1.findtext("./attributes/key/fifths") == "-2"
    # V06: Cue note E6 MUST NOT appear in P_RED!
    pitches_m1 = [(n.findtext("./pitch/step"), n.findtext("./pitch/octave")) for n in m1.findall("./note") if n.find("pitch") is not None]
    assert ("E", "6") not in pitches_m1
    # V07: Fermata copied onto P_RED bar 1!
    assert m1.find(".//fermata") is not None
    # V08: Zero orphan time-modification tuplets on straight 32nd rhythms!
    assert m1.find(".//time-modification") is None
    # V08: LH staff 2 sustained bass B-flat 2 has only 1 note-group (whole+8th tie = 2 notes, NOT chopped by 32nds!)
    lh_notes_m1 = [n for n in m1.findall("./note") if n.findtext("staff") == "2"]
    assert len(lh_notes_m1) <= 2
    # Consistency audit clean!
    aud = audit_score_consistency(red_xml)
    assert not any(i["code"] == "MISSING_FERMATA" for i in aud["issues"])


def test_v09_v10_v11_concert_score_metronome_repeats_and_pdf_stress():
    # V09: Concert-score Horn in F with <for-part><part-transpose>-7</part-transpose> playing concert C4 (written G4, in-range!)
    # V10: <metronome> half=60 (= 120 quarter BPM), repeat section (2 passes), 1-beat pickup
    # V11: Empty rest-only part + very long CJK part name + long Daniels shorthand + many warnings
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>马勒第九交响曲超长标题测试 · Mahler Symphony No. 9 Concert Score</work-title></work>
  <identification><creator type="composer">古斯塔夫·马勒 Gustav Mahler</creator></identification>
  <defaults><concert-score/></defaults>
  <part-list>
    <score-part id="P1"><part-name>Horn 1 in F</part-name></score-part>
    <score-part id="P2"><part-name>第一小提琴超长中文声部名称测试用于检验列宽防碰撞</part-name></score-part>
    <score-part id="P3"><part-name>Piccolo</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="0" implicit="yes">
      <attributes>
        <divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>
        <for-part><part-transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></part-transpose></for-part>
      </attributes>
      <direction placement="above"><direction-type><metronome><beat-unit>half</beat-unit><per-minute>60</per-minute></metronome></direction-type></direction>
      <!-- Concert F3 (MIDI 53) -> Written C4 (MIDI 60), well within Horn written [F2..C6]; without concert-score fix it's still ok, let's test Concert E2 (MIDI 40) -> Written B2 (MIDI 47, in-range!) vs raw 40 < 41! -->
      <note><pitch><step>E</step><octave>2</octave></pitch><duration>1</duration><type>quarter</type></note>
    </measure>
    <measure number="1">
      <barline location="left"><repeat direction="forward"/></barline>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
      <barline location="right"><repeat direction="backward" times="2"/></barline>
    </measure>
  </part>
  <part id="P2">
    <measure number="0" implicit="yes"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><rest/><duration>1</duration><type>quarter</type></note></measure>
    <measure number="1"><note><rest/><duration>4</duration><type>whole</type></note></measure>
  </part>
  <part id="P3">
    <measure number="0" implicit="yes"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>3</octave></pitch><duration>1</duration><type>quarter</type></note></measure>
    <measure number="1"><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
</score-partwise>""".encode("utf-8")
    info = analyze_orchestral_instrumentation(xml, roster_preset="romantic_16_14_12_10_8")
    # V09: Horn concert E2 (40) -> written B2 (47) >= 41 -> NO false-positive range warning on P1! Only P3 (Piccolo C3) warns!
    assert [w["part_id"] for w in info["range_warnings"]] == ["P3"]
    p1_rep = next(p for p in info["parts"] if p["part_id"] == "P1")
    assert p1_rep["concert_low"] == "E2" and p1_rep["written_low"] == "B2"
    # V10: Metronome half=60 -> 120 quarter BPM; 1q pickup (0.5s) + 4q repeated twice (4.0s) = 4.5s!
    assert info["initial_bpm"] == 120.0
    assert abs(info["estimated_duration_sec"] - 4.5) < 0.05

    # V11: PDF renders cleanly with ASCII "--" for empty part P2 (NO corrupted "·-·" glyphs!) and non-blank Daniels banner!
    pdf_bytes, _ = build_instrumentation_report_pdf(xml, roster_preset="romantic_16_14_12_10_8")
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    txt = doc[0].get_text()
    assert "Daniels Shorthand:" in txt
    assert "--" in txt
    assert "·-·" not in txt
    assert "RANGE AUDIT WARNINGS" in txt
    doc.close()


def test_r02_r03_concert_score_octave_transposer_and_barline_repeat_merge():
    # R02: Concert-score with Contrabass octave-transposer (<transpose><octave-change>-1</octave-change> & NO <for-part>)
    # Written G5 (MIDI 79, top of Contrabass written range E2..G5) sounds Concert G4 (MIDI 67) -> MUST NOT fire false warning!
    # R03: Old master has light-heavy + backward repeat while new master already has light-heavy without repeat -> repeat MUST merge!
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list>
    <score-part id="P_CB"><part-name>Contrabass</part-name></score-part>
    <score-part id="P_FL"><part-name>Flute 1</part-name></score-part>
  </part-list>
  <part id="P_CB">
    <measure number="1">
      <attributes>
        <divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line><clef-octave-change>-1</clef-octave-change></clef>
        <transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>-1</octave-change></transpose>
      </attributes>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note>
      <barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>
    </measure>
  </part>
  <part id="P_FL">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note>
      <barline location="right"><bar-style>light-heavy</bar-style></barline>
    </measure>
  </part>
</score-partwise>"""
    # R02 instrumentation check
    info = analyze_orchestral_instrumentation(xml)
    assert info["range_warnings_count"] == 0, info["range_warnings"]
    cb_rep = next(p for p in info["parts"] if p["part_id"] == "P_CB")
    assert cb_rep["written_high"] == "G5" and cb_rep["concert_high"] == "G4"

    # R02 piano reduction check: Contrabass G5 with octave-change=-1 sounds G4 (not G5)!
    red_xml, _ = build_conductor_piano_reduction(xml)
    rroot = etree.fromstring(red_xml)
    pitches = {(n.findtext("./pitch/step"), n.findtext("./pitch/octave")) for n in rroot.findall(".//note") if n.find("pitch") is not None}
    assert ("G", "4") in pitches and ("G", "5") not in pitches

    # R03/R04 barline repeat & ending merge check (XSD: <ending> MUST precede <repeat>!)
    xml_r04 = xml.replace(
        b'<barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>',
        b'<barline location="right"><bar-style>light-heavy</bar-style><ending number="1" type="stop"/><repeat direction="backward"/></barline>',
    ).replace(
        b'<barline location="right"><bar-style>light-heavy</bar-style></barline>',
        b'<barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>',
    )
    ord_xml, _ = standardize_orchestral_score_order(xml_r04, preset="philharmonic_full")
    oroot = etree.fromstring(ord_xml)
    new_master = oroot.findall("./part")[0]
    assert new_master.get("id") == "P_FL"
    bl_right = new_master.find("./measure[@number='1']/barline[@location='right']")
    tags = [ch.tag for ch in bl_right]
    assert tags == ["bar-style", "ending", "repeat"], tags



