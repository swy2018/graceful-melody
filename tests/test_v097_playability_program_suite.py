"""Unit & FastAPI tests for v0.9.7 Playability/Breath Auditor, Part-to-Score Back-Propagator & Concert Program Matrix."""

from __future__ import annotations

import fitz
from lxml import etree

from symscore.orchestra_v096 import _pitch_to_midi_int
from symscore.orchestra_v097 import (
    audit_orchestral_playability,
    backpropagate_part_to_score,
    build_concert_program_pdf,
    build_concert_program_plan,
)
from symscore.validator import validate_musicxml


def _playability_orch_xml() -> bytes:
    """Flute (with P0 below B3 + 16-beat unbroken phrase) + Bb Clarinet (transposed -2) + Violin I (P0 below G3)."""
    fl_bars = []
    # M1: A3 (MIDI 57 < hard_min 59 -> P0!) + 3 quarters; M2-M4: 12 more quarters = 16 unbroken quarter beats -> P2 breath!
    fl_bars.append(
        '<measure number="1">'
        '<attributes><divisions>1</divisions><key><fifths>0</fifths></key>'
        '<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
        '<note><pitch><step>A</step><octave>3</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>'
        '<note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>'
        '<note><pitch><step>D</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>'
        '<note><pitch><step>E</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>'
        "</measure>"
    )
    for m in range(2, 5):
        fl_bars.append(
            f'<measure number="{m}">'
            '<note><pitch><step>F</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>'
            '<note><pitch><step>G</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>'
            "</measure>"
        )

    cl_bars = [
        '<measure number="1">'
        '<attributes><divisions>1</divisions><key><fifths>2</fifths></key>'
        '<time><beats>4</beats><beat-type>4</beat-type></time>'
        '<transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>'
        # Written E3 with -2 chromatic = sounding D3 (MIDI 50, exact legal low E of Bb Clarinet -> NO P0!)
        '<note><pitch><step>E</step><octave>3</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>'
        # Written D3 with -2 chromatic = sounding C3 (MIDI 48 < hard_min 50 -> P0!)
        '<note><pitch><step>D</step><octave>3</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>'
        "</measure>"
    ]
    for m in range(2, 5):
        cl_bars.append(f'<measure number="{m}"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>')

    vln_bars = [
        '<measure number="1">'
        '<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
        # F3 (MIDI 53 < Violin hard_min 55 -> P0!)
        '<note><pitch><step>F</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>'
        "</measure>"
    ]
    for m in range(2, 5):
        vln_bars.append(
            f'<measure number="{m}">'
            '<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>'
            "</measure>"
        )

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Playability Study</work-title></work>
  <part-list>
    <score-part id="P1"><part-name>Flute</part-name></score-part>
    <score-part id="P2"><part-name>Clarinet in Bb</part-name></score-part>
    <score-part id="P3"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">{''.join(fl_bars)}</part>
  <part id="P2">{''.join(cl_bars)}</part>
  <part id="P3">{''.join(vln_bars)}</part>
</score-partwise>""".encode("utf-8")


def test_orchestral_playability_and_auto_breath_insertion():
    raw = _playability_orch_xml()
    _, rep = audit_orchestral_playability(raw, max_wind_breath_beats=12.0, auto_insert_breaths=False)
    assert rep["parts_audited"] == 3
    # Flute A3 (P0) + Clarinet sounding C3 (P0, NOT sounding D3!) + Violin F3 (P0) = 3 P0s!
    assert rep["p0_out_of_range"] == 3
    # Flute 16 continuous beats -> 1 P2 breath warning (Violin doesn't need breath!)
    assert rep["p2_breath_warnings"] == 1
    assert any(i["type"] == "breath_window_needed" and i["part_id"] == "P1" for i in rep["issues"])

    # Auto-insert breath marks -> valid MusicXML 4.0 XSD + 0 breath warnings on re-audit!
    fixed_xml, rep_fix = audit_orchestral_playability(raw, max_wind_breath_beats=12.0, auto_insert_breaths=True)
    assert rep_fix["breaths_inserted"] >= 1
    assert b"<breath-mark" in fixed_xml
    assert validate_musicxml(fixed_xml).error_count == 0
    _, rep_after = audit_orchestral_playability(fixed_xml, max_wind_breath_beats=12.0, auto_insert_breaths=False)
    assert rep_after["p2_breath_warnings"] == 0

    # Tempo-aware breath calibration: fast Allegro (144 BPM) 16 beats = 6.7s -> NO false breath alarm;
    # slow Adagio (60 BPM) 16 beats = 16.0s -> flags with estimated_seconds!
    fast_xml = raw.replace(
        b"<measure number=\"1\"><attributes>",
        b"<measure number=\"1\"><direction><sound tempo=\"144\"/></direction><attributes>",
        1,
    )
    _, rep_fast = audit_orchestral_playability(fast_xml, max_wind_breath_beats=12.0)
    assert rep_fast["p2_breath_warnings"] == 0
    slow_xml = raw.replace(
        b"<measure number=\"1\"><attributes>",
        b"<measure number=\"1\"><direction><sound tempo=\"60\"/></direction><attributes>",
        1,
    )
    _, rep_slow = audit_orchestral_playability(slow_xml, max_wind_breath_beats=12.0)
    assert rep_slow["p2_breath_warnings"] == 1
    slow_bw = next(i for i in rep_slow["issues"] if i["type"] == "breath_window_needed")
    assert slow_bw["estimated_seconds"] >= 12.0 and "BPM" in slow_bw["detail"]


def test_part_to_score_backpropagation_with_transposition():
    # Concert-pitch full score (Clarinet in Bb written at concert pitch, no transpose) + transposed Bb part with bow/art/dyn/pitch edits!
    score_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part>
    <score-part id="P2"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""

    # Principal Clarinetist's Bb part: <transpose chromatic="-2"/>, edited note 1 to written E4 (sounding D4 = MIDI 62!),
    # added <staccato/> and <dynamics><mf/></dynamics>!
    part_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P99"><part-name>Clarinet in Bb</part-name></score-part></part-list>
  <part id="P99">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
        <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
      <direction><direction-type><dynamics><mf/></dynamics></direction-type></direction>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type>
        <notations><articulations><staccato/></articulations></notations></note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""

    out_xml, rep = backpropagate_part_to_score(
        score_xml, part_xml, sync_scope="full_with_pitches", tag_rehearsal_layer=True
    )
    assert rep["target_part_id"] == "P1"
    assert rep["measures_updated"] == 1
    assert rep["bowings_synced"] >= 1
    assert rep["dynamics_synced"] >= 1
    assert rep["pitches_synced"] == 1
    assert validate_musicxml(out_xml).error_count == 0

    rt = etree.fromstring(out_xml)
    p1_n0 = rt.findall("./part[@id='P1']/measure/note")[0]
    # Written E4 (MIDI 64) - 2 chromatic = sounding D4 (MIDI 62) in concert-pitch Full Score!
    assert _pitch_to_midi_int(p1_n0.find("./pitch")) == 62
    assert p1_n0.find(".//staccato") is not None
    assert rt.find("./part[@id='P1']/measure/direction/direction-type/dynamics/mf") is not None


def test_concert_program_plan_and_changeover_pdf():
    # Work 1: Chamber Strings (Violin I + Cello); Work 2: Full Orchestra (+Flute, +Horn, +Timpani)
    w1 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Mozart Divertimento</work-title></work>
  <identification><creator type="composer">W.A. Mozart</creator></identification>
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Cello</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <direction><sound tempo="120"/></direction>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
</score-partwise>"""

    w2 = _playability_orch_xml()
    plan = build_concert_program_plan(
        [("mozart.musicxml", w1), ("mahler.musicxml", w2)],
        program_title="Berlin Phil Subscription Evening",
        intermission_after_index=1,
        intermission_minutes=20,
    )
    assert plan["work_count"] == 2
    assert plan["intermission_minutes"] == 20
    assert len(plan["changeovers"]) == 1
    assert plan["changeovers"][0]["is_intermission"] is True
    assert any("Flute" in a for a in plan["changeovers"][0]["added"])
    assert any("Cello" in r for r in plan["changeovers"][0]["removed"])

    pdf_bytes = build_concert_program_pdf(plan)
    assert pdf_bytes.startswith(b"%PDF-")
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        txt = "\n".join(pg.get_text("text") for pg in doc)
        assert "CONCERT PROGRAM TIMING & STAGE CHANGEOVER MATRIX" in txt
        assert "INTERMISSION (20 min)" in txt
        for pg in doc:
            for blk in pg.get_text("blocks"):
                assert blk[3] <= 812.0
    finally:
        doc.close()


def test_v097_fastapi_endpoints():
    from fastapi.testclient import TestClient
    from symscore.web.app import app

    client = TestClient(app)
    raw = _playability_orch_xml()

    r1 = client.post(
        "/api/score/audit-playability",
        files={"file": ("study.musicxml", raw, "application/xml")},
        data={"max_wind_breath_beats": "12", "auto_insert_breaths": "true"},
    )
    assert r1.status_code == 200, r1.text
    j1 = r1.json()
    assert j1["p0_out_of_range"] == 3
    assert j1["breaths_inserted"] >= 1
    assert j1["download_url"].startswith("/api/jobs/")

    r2 = client.post(
        "/api/score/concert-program-pdf",
        files=[
            ("files", ("w1.musicxml", raw, "application/xml")),
            ("files", ("w2.musicxml", raw, "application/xml")),
        ],
        data={"program_title": "Philharmonie Gala", "intermission_after_index": "1", "intermission_minutes": "20"},
    )
    assert r2.status_code == 200, r2.text
    dl2 = client.get(r2.json()["download_url"])
    assert dl2.status_code == 200 and dl2.content.startswith(b"%PDF-")

    r3_ambig = client.post(
        "/api/score/backprop-part",
        files=[
            ("score_file", ("full.musicxml", raw, "application/xml")),
            ("part_file", ("flute.musicxml", raw, "application/xml")),
        ],
        data={"sync_scope": "bowings_and_dynamics"},
    )
    assert r3_ambig.status_code == 400

    r3 = client.post(
        "/api/score/backprop-part",
        files=[
            ("score_file", ("full.musicxml", raw, "application/xml")),
            ("part_file", ("flute.musicxml", raw, "application/xml")),
        ],
        data={"sync_scope": "bowings_and_dynamics", "target_part_id": "P1"},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["meta"]["target_part_id"] == "P1"

    r4 = client.post(
        "/api/score/batch-process",
        files=[("files", ("s1.musicxml", raw, "application/xml"))],
        data={"task": "auto_breath_marks"},
    )
    assert r4.status_code == 200, r4.text
    assert r4.json()["succeeded"] == 1


def test_v097_blind_audit_regressions():
    """Comprehensive regression suite covering V097-01 through V097-11."""
    from symscore.orchestra_librarian import inspect_rehearsal_layer, strip_rehearsal_layer

    # V097-01: DESK_ROSTER_PRESETS["string_desks"] produces exact romantic 61p/61c/31s (NOT 6p/6c/6s)!
    full_str_fl = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Mahler 9</work-title></work>
  <part-list>
    <score-part id="P1"><part-name>Flute</part-name></score-part>
    <score-part id="P2"><part-name>Violin I</part-name></score-part>
    <score-part id="P3"><part-name>Violin II</part-name></score-part>
    <score-part id="P4"><part-name>Viola</part-name></score-part>
    <score-part id="P5"><part-name>Cello</part-name></score-part>
    <score-part id="P6"><part-name>Contrabass</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
  <part id="P3"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
  <part id="P4"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
  <part id="P5"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
  <part id="P6"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>E</step><octave>2</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
</score-partwise>"""
    plan_rom = build_concert_program_plan([("m9.musicxml", full_str_fl)], roster_preset="romantic_16_14_12_10_8")
    assert (plan_rom["peak_players"], plan_rom["peak_chairs"], plan_rom["peak_stands"]) == (61, 61, 31)
    plan_ch = build_concert_program_plan([("m9.musicxml", full_str_fl)], roster_preset="chamber_single")
    assert (plan_ch["peak_players"], plan_ch["peak_chairs"], plan_ch["peak_stands"]) == (6, 6, 6)

    # V097-02, V097-03, V097-04, V097-07:
    # - Descendant id="dyn1" stripped so XSD passes with 0 errors
    # - tag_rehearsal_layer=True preserves Urtext <down-bow/> & does NOT duplicate existing <staccato/>
    # - strip_rehearsal_layer restores exact Urtext
    # - Beat-1 p+crescendo and beat-3 wedge-stop+ff stay at their exact chronological onsets (NOT dumped at beat 1!)
    # - Multiple slurs (stop+start) get globally unique xs:IDs & balanced spans
    score_bp = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><dynamics id="dyn1"><p/></dynamics></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type>
        <notations><technical><down-bow/></technical><articulations><staccato/></articulations></notations></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    part_bp = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><dynamics id="dyn1"><p/></dynamics></direction-type></direction>
      <direction><direction-type><wedge type="crescendo" number="1"/></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type>
        <notations><technical><up-bow/></technical><articulations><staccato/></articulations><slur type="start" number="1"/></notations></note>
      <direction><direction-type><wedge type="stop" number="1"/></direction-type></direction>
      <direction><direction-type><dynamics id="dyn2"><ff/></dynamics></direction-type></direction>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type>
        <notations><slur type="stop" number="1"/><slur type="start" number="1"/></notations></note>
    </measure>
    <measure number="2">
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>
        <notations><slur type="stop" number="1"/></notations></note>
    </measure>
  </part>
</score-partwise>"""
    out_reh, _ = backpropagate_part_to_score(score_bp, part_bp, tag_rehearsal_layer=True)
    assert validate_musicxml(out_reh).error_count == 0
    rt_reh = etree.fromstring(out_reh)
    m1_tags = [c.tag for c in rt_reh.findall("./part/measure")[0] if isinstance(c.tag, str)]
    # Beat-3 directions MUST appear AFTER note 1 (not all dumped before note 1!)
    first_note_pos = m1_tags.index("note")
    last_note_pos = len(m1_tags) - 1 - m1_tags[::-1].index("note")
    assert "direction" in m1_tags[first_note_pos + 1 : last_note_pos]
    # Urtext staccato NOT duplicated (count == 1) and Urtext down-bow preserved!
    n0 = rt_reh.findall("./part/measure")[0].findall("./note")[0]
    assert len(n0.findall(".//staccato")) == 1
    assert len(n0.findall(".//down-bow")) == 1
    assert len(n0.findall(".//up-bow")) == 1
    assert inspect_rehearsal_layer(out_reh)["total_rehearsal_layer_items"] > 0
    # Stripping rehearsal layer restores Urtext cleanly!
    stripped, _ = strip_rehearsal_layer(out_reh)
    n0_s = etree.fromstring(stripped).findall("./part/measure")[0].findall("./note")[0]
    assert len(n0_s.findall(".//down-bow")) == 1 and len(n0_s.findall(".//up-bow")) == 0

    # V097-05 & V097-06: Leading unmatched M1 carries divisions=2 & transpose=-2 & key=D maj (+2) into M2;
    # concert-pitch part sounding E4 -> written D-major diatonic F#4 (NOT Gb4!) with reconciled <accidental>!
    score_tr = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>
        <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    part_excerpt = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1">
    <measure number="2">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <!-- Sounding E4 (MIDI 64) -> written F#4 (MIDI 66) in D major (diatonic, NO sharp accidental needed!) -->
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type>
        <notations><articulations><accent/></articulations></notations></note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    out_ex, rep_ex = backpropagate_part_to_score(score_tr, part_excerpt, sync_scope="full_with_pitches")
    assert rep_ex["bowings_synced"] == 1 and rep_ex["pitches_synced"] == 1
    m2_n0 = etree.fromstring(out_ex).findall("./part/measure")[1].findall("./note")[0]
    assert (m2_n0.findtext("./pitch/step"), m2_n0.findtext("./pitch/alter")) == ("F", "1")
    assert m2_n0.find("./accidental") is None  # F# is diatonic in written D major!

    # V097-08 & V097-09: Instrument classification accuracy + Voice 2 silent bars & barline fermata breath resets
    xml_inst = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Clarinet 1 in A</part-name></score-part>
    <score-part id="P2"><part-name>Alto Solo</part-name></score-part>
    <score-part id="P3"><part-name>Electric Bass</part-name></score-part>
    <score-part id="P4"><part-name>第一长笛</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
      <transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>
    <!-- Written E3 - 3 = sounding C#3 (MIDI 49): LEGAL on Clarinet in A! -->
    <note><pitch><step>E</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P3"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <note><pitch><step>E</step><octave>1</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P4">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type></note>
      <barline location="right"><fermata/></barline></measure>
    <measure number="2"><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="3">
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
      <backup><duration>4</duration></backup>
      <!-- Voice 2 was silent in M2 (omitted!) -> MUST reset breath so 4+4 beats != 8 beats continuous! -->
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type></note></measure>
  </part>
</score-partwise>""".encode("utf-8")
    _, rep_inst = audit_orchestral_playability(xml_inst, max_wind_breath_beats=6.0)
    # Only P1 (Clarinet in A) and P4 (第一长笛) audited — Alto Solo & Electric Bass ignored!
    assert rep_inst["parts_audited"] == 2
    assert rep_inst["p0_out_of_range"] == 0
    # Voice 1 reset by barline fermata at M1 -> M2+M3 = 8 > 6 (1 warning); Voice 2 reset by silent M2 -> 0 warnings!
    assert rep_inst["p2_breath_warnings"] == 1


def test_v097_round2_audit_regressions():
    """Regression suite covering Round-2 blind audit findings R2-01 through R2-06."""
    from symscore.orchestra_v097 import _lookup_range_spec

    # R2-01 + R2-05: Concert-score pure octave-change preserved (Contrabass/Celesta/Piccolo) & Piccolo min=D5(74)
    concert_oct = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list>
    <score-part id="P1"><part-name>Contrabass</part-name></score-part>
    <score-part id="P2"><part-name>Celesta</part-name></score-part>
    <score-part id="P3"><part-name>Piccolo</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
      <transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>-1</octave-change></transpose></attributes>
    <!-- Written A4 - 12 = sounding A3 (MIDI 57): legal Contrabass! -->
    <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
  <part id="P2"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
      <transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>1</octave-change></transpose></attributes>
    <!-- Written C3 + 12 = sounding C4 (MIDI 60): legal Celesta! -->
    <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
  <part id="P3"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
      <transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>1</octave-change></transpose></attributes>
    <!-- Written D4 + 12 = sounding D5 (74, legal); written C4 + 12 = sounding C5 (72, P0 out-of-range!) -->
    <note><pitch><step>D</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
  </measure></part>
</score-partwise>"""
    _, rep_oct = audit_orchestral_playability(concert_oct)
    # Only Piccolo C5 triggers P0; Contrabass A3 & Celesta C4 & Piccolo D5 are 100% legal!
    assert rep_oct["p0_out_of_range"] == 1
    assert rep_oct["issues"][0]["part_id"] == "P3" and rep_oct["issues"][0]["sounding_midi"] == 72

    # Unedited Contrabass part back-propagated into concert-score Contrabass -> 0 pitches_synced (no octave shift!)
    cb_part = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Contrabass</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
      <transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>-1</octave-change></transpose></attributes>
    <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    _, rep_cb = backpropagate_part_to_score(concert_oct, cb_part, target_part_id="P1", sync_scope="full_with_pitches")
    assert rep_cb["pitches_synced"] == 0

    # R2-02 + R2-03 + R2-06: Mid-final-note <direction> keeps positive <offset> before final note;
    # same-onset dynamic replacement hoists <sound tempo="120"/>; cross-bar slur counts BOTH M1 & M2!
    score_r2 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><dynamics><p/></dynamics></direction-type><sound tempo="120" dynamics="54"/></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    part_r2 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><dynamics><mf/></dynamics></direction-type></direction>
      <direction><direction-type><dynamics><ff/></dynamics></direction-type><offset>2</offset></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>
        <notations><slur type="start" number="1"/></notations></note>
    </measure>
    <measure number="2">
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>
        <notations><slur type="stop" number="1"/></notations></note>
    </measure>
  </part>
</score-partwise>"""
    out_r2, rep_r2 = backpropagate_part_to_score(score_r2, part_r2, tag_rehearsal_layer=False)
    assert validate_musicxml(out_r2).error_count == 0
    rt_r2 = etree.fromstring(out_r2)
    m1 = rt_r2.findall("./part/measure")[0]
    # R2-03: <sound tempo="120"/> survived replacement of beat-1 p -> mf (and stale dynamics attr dropped)
    tempos = [s.get("tempo") for s in m1.findall(".//sound") if s.get("tempo")]
    assert tempos == ["120"]
    assert all(s.get("dynamics") != "54" for s in m1.findall(".//sound"))
    # R2-02: beat-3 ff appears BEFORE the whole note with <offset>2</offset>
    m1_children = list(m1)
    note_idx = next(i for i, c in enumerate(m1_children) if c.tag == "note")
    ff_dirs = [i for i, c in enumerate(m1_children) if c.tag == "direction" and c.find(".//ff") is not None]
    assert len(ff_dirs) == 1 and ff_dirs[0] < note_idx
    assert m1_children[ff_dirs[0]].findtext("./offset") == "2"
    # R2-06: cross-bar slur into otherwise-unedited M2 updates BOTH measures (measures_updated == 2)!
    assert rep_r2["measures_updated"] == 2

    # R2-04: Soprano Saxophone reachable, CJK voice-prefixed names blocked by family == "voices"
    sax = _lookup_range_spec("Soprano Saxophone")
    assert sax is not None and sax[0] == "Soprano Saxophone"
    assert _lookup_range_spec("合唱小提琴") is None
    assert _lookup_range_spec("女低音长笛") is None


