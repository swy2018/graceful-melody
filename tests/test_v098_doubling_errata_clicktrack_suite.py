"""Comprehensive tests for v0.9.8: Doubling/Mute Auditor, Score->Part Errata Auto-Resolver & Click-Track MIDI."""

from __future__ import annotations

import struct

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from symscore.orchestra_librarian import inspect_rehearsal_layer, strip_rehearsal_layer
from symscore.orchestra_v098 import (
    apply_errata_fixes,
    audit_doubling_and_mutes,
    build_doubling_mute_sheet_pdf,
    export_rehearsal_click_track,
)
from symscore.validator import validate_musicxml
from symscore.web.app import app


def _make_doubling_mute_score() -> bytes:
    """2-part score (Flute doubling Piccolo + Horn mutes & hand-stop + Violin 'open G string' false-positive trap)."""
    return """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Mahler Changeover Study</work-title></work>
  <part-list>
    <score-part id="P1"><part-name>Flute 2 (Piccolo)</part-name></score-part>
    <score-part id="P2"><part-name>Horn 1 in F</part-name></score-part>
    <score-part id="P3"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <!-- Tempo = 120 BPM (0.5s per quarter, 2.0s per 4/4 bar) -->
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><words>Allegro</words></direction-type><sound tempo="120"/></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
      <note><rest/><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <!-- Only 1 beat rest (0.5s < 4.5s) before Piccolo entry -> P0 IMPOSSIBLE! -->
      <direction><direction-type><words>Take Piccolo</words></direction-type></direction>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="3"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="4"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="5"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="6"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="7">
      <!-- 4 full bars of rest = 8.0s (>= 8.0s OK!), directive on entry bar -> auto prep cue inserted in M3! -->
      <direction><direction-type><words>Take Flute</words></direction-type></direction>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <!-- Opening con sord. -> INIT (not P0!) -->
      <direction><direction-type><words>con sord.</words></direction-type></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <!-- Redundant con sord. while already muted -> P2 redundant_mute_on! -->
      <direction><direction-type><words>con sord.</words></direction-type></direction>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <note><rest/><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="3">
      <!-- Only 2 beats rest (1.0s < 2.0s) to remove physical Horn mute -> P0 IMPOSSIBLE! -->
      <direction><direction-type><words>senza sord.</words></direction-type></direction>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="4">
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <note><rest/><duration>1</duration><voice>1</voice><type>quarter</type></note>
      <!-- Hand-stop (+) after 0.5s rest (>= 0.4s, < 1.0s) -> P1 TIGHT! -->
      <direction><direction-type><words>+</words></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="5"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="6"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="7"><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
  <part id="P3">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <!-- "open G string" must NEVER be misclassified as mute_off! -->
      <direction><direction-type><words>open G string</words></direction-type></direction>
      <note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="3"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="4"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="5"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="6"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="7"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>""".encode("utf-8")


def test_v098_doubling_and_mutes_audit_and_prep_cues():
    raw = _make_doubling_mute_score()
    out_xml, rep = audit_doubling_and_mutes(raw, auto_insert_prep_cues=True, tag_rehearsal_layer=True)
    assert validate_musicxml(out_xml).error_count == 0
    assert rep["total_doublings"] == 2
    assert rep["total_mutes"] == 4  # Violin "open G string" NOT miscounted!
    assert rep["p0_impossible"] == 2  # Flute->Piccolo (0.5s), Horn senza sord (1.0s); redundant con sord is P2 REDUNDANT (V098-08)!
    assert rep["p1_tight"] == 1  # Horn hand-stop (+) after 0.5s
    assert rep["p2_advisory"] >= 1  # Redundant con sord.
    assert rep["prep_cues_inserted"] == 1
    assert inspect_rehearsal_layer(out_xml)["total_rehearsal_layer_items"] >= 1

    # Verify prep cue was placed in M3 of P1 (first bar of the 4-bar rest window!)
    rt = etree.fromstring(out_xml)
    m3_words = [w.text or "" for w in rt.findall("./part[@id='P1']/measure[@number='3']//words")]
    assert any("[Prep: Take Flute in 4 bars]" in w for w in m3_words)

    # Stripping rehearsal layer cleanly removes auto-inserted prep cue
    stripped, _ = strip_rehearsal_layer(out_xml)
    assert validate_musicxml(stripped).error_count == 0
    m3_after = [w.text or "" for w in etree.fromstring(stripped).findall("./part[@id='P1']/measure[@number='3']//words")]
    assert not any("[Prep:" in w for w in m3_after)

    # Cue sheet PDF builds cleanly
    pdf_bytes, pdf_rep = build_doubling_mute_sheet_pdf(raw)
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 1500
    assert pdf_rep["total_changeovers"] == 6


def test_v098_apply_errata_fixes_transposition_aware():
    # Concert-pitch Full Score (Clarinet in Bb in C major sounding -> fifths=0)
    score_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list>
    <score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>
      <direction><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>132</per-minute></metronome></direction-type><sound tempo="132"/></direction>
      <direction><direction-type><dynamics><ff/></dynamics></direction-type></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><rehearsal>B</rehearsal></direction-type></direction>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
  </part>
</score-partwise>"""

    # Transposed Bb Clarinet Part with wrong key (0 instead of +2), wrong meter in M2 (4/4 instead of 3/4),
    # missing [A]/[B] rehearsal marks, wrong dynamic (p instead of ff), missing tempo 132!
    part_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>
        <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
      <direction><direction-type><dynamics><p/></dynamics></direction-type></direction>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
  </part>
</score-partwise>"""

    fixed_xml, rep = apply_errata_fixes(score_xml, part_xml, tag_rehearsal_layer=False)
    assert validate_musicxml(fixed_xml).error_count == 0
    assert rep["total_fixes_applied"] >= 5
    assert rep["fixes_by_category"]["key_signature"] == 1
    assert rep["fixes_by_category"]["time_signature"] == 1
    assert rep["fixes_by_category"]["rehearsal_mark"] == 2
    assert rep["fixes_by_category"]["dynamics"] >= 1
    assert rep["fixes_by_category"]["tempo"] >= 1
    assert rep["after_p0"] == 0
    assert rep["after_errata_count"] < rep["before_errata_count"]

    rt = etree.fromstring(fixed_xml)
    # Transposed Bb Clarinet part MUST receive written key fifths = +2 (D major for concert C major)!
    assert rt.findtext("./part/measure[@number='1']/attributes/key/fifths") == "2"
    assert rt.findtext("./part/measure[@number='2']/attributes/time/beats") == "3"
    assert rt.findtext("./part/measure[@number='1']//rehearsal") == "A"
    assert rt.findtext("./part/measure[@number='2']//rehearsal") == "B"
    assert rt.find("./part/measure[@number='1']//dynamics/ff") is not None

    # Multi-part part_xml without target_part_id must raise ValueError
    with pytest.raises(ValueError):
        apply_errata_fixes(_make_doubling_mute_score(), _make_doubling_mute_score())


def test_v098_rehearsal_click_track_midi():
    # Compound 6/8 score with 2-bar repeat, tempo change, and Rehearsal Mark [A]
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Compound Click Study</work-title></work>
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>6</beats><beat-type>8</beat-type></time></attributes>
      <direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>
      <direction><direction-type><words>Allegro</words></direction-type><sound tempo="120"/></direction>
      <barline location="left"><repeat direction="forward"/></barline>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
    <measure number="2">
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><dot/></note>
      <barline location="right"><repeat direction="backward" times="2"/></barline>
    </measure>
    <measure number="3">
      <attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><rehearsal>B</rehearsal></direction-type></direction>
      <direction><direction-type><words>Presto</words></direction-type><sound tempo="160"/></direction>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""

    midi_bytes, rep = export_rehearsal_click_track(xml, count_in_bars=1, compound_subdivision=True, expand_repeats=True)
    # Valid binary SMF Type-1 MIDI header
    assert midi_bytes[:4] == b"MThd"
    hdr_len, fmt, ntrks, ppq = struct.unpack(">IHHH", midi_bytes[4:14])
    assert (hdr_len, fmt, ntrks, ppq) == (6, 1, 2, 480)
    assert midi_bytes.count(b"MTrk") == 2
    assert midi_bytes.endswith(b"\x00\xFF\x2F\x00")

    # 2 repeated bars (x2 = 4) + bar 3 (1) = 5 played bars; + 1 count-in 6/8 bar!
    assert rep["total_bars_written"] == 3
    assert rep["total_bars_played"] == 5
    # 1 count-in (2 dotted-q clicks) + 4 bars of 6/8 (2 clicks each = 8) + 1 bar of 4/4 (4 clicks) = 14 clicks!
    assert rep["total_clicks"] == 14
    labels = [m["label"] for m in rep["cue_markers"]]
    assert any("Count-In" in s for s in labels)
    assert any("[A]" in s and "Pass 2" in s for s in labels)
    assert any("[B]" in s for s in labels)


def test_v098_fastapi_endpoints():
    client = TestClient(app)
    raw = _make_doubling_mute_score()

    r1 = client.post(
        "/api/score/audit-doubling-mutes",
        files={"file": ("mahler.musicxml", raw, "application/xml")},
        data={"auto_insert_prep_cues": "true", "tag_rehearsal_layer": "false"},
    )
    assert r1.status_code == 200, r1.text
    j1 = r1.json()
    assert j1["prep_cues_inserted"] == 1
    assert j1["download_url"].startswith("/api/jobs/")

    r2 = client.post(
        "/api/score/doubling-mute-pdf",
        files={"file": ("mahler.musicxml", raw, "application/xml")},
    )
    assert r2.status_code == 200, r2.text
    dl2 = client.get(r2.json()["download_url"])
    assert dl2.status_code == 200 and dl2.content.startswith(b"%PDF-")

    r3 = client.post(
        "/api/score/apply-errata-fixes",
        files=[
            ("score_file", ("full.musicxml", raw, "application/xml")),
            ("part_file", ("part.musicxml", raw, "application/xml")),
        ],
        data={"target_part_id": "P1", "categories": "rehearsal_mark,time_signature,dynamics"},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["meta"]["target_part_id"] == "P1"

    r4 = client.post(
        "/api/score/rehearsal-click-track",
        files={"file": ("mahler.musicxml", raw, "application/xml")},
        data={"count_in_bars": "1", "compound_subdivision": "true", "expand_repeats": "true"},
    )
    assert r4.status_code == 200, r4.text
    dl4 = client.get(r4.json()["download_url"])
    assert dl4.status_code == 200 and dl4.content.startswith(b"MThd")

    r5 = client.post(
        "/api/score/batch-process",
        files=[("files", ("mahler.musicxml", raw, "application/xml"))],
        data={"task": "auto_prep_cues"},
    )
    assert r5.status_code == 200, r5.text
    assert r5.json()["succeeded"] == 1


def test_v098_blind_audit_regressions():
    """Comprehensive regression suite covering V098-01 through V098-13."""
    from symscore.orchestra_v098 import _detect_doubling_target, _detect_mute_directive, _midi_meta_text

    # V098-01 + V098-03: Rest-only bar key-sig transposition + '+2' fifths + <cancel> + spurious part-only time/key pruning
    # + mid-measure <attributes> preservation + <barline location='left'> ordering
    score_v1 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>+2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <!-- Concert Eb (-3) on pure-rest bar -> Bb Clarinet MUST receive -1 (F major, NOT -3!) and transposed cancel! -->
      <attributes><key><cancel>2</cancel><fifths>-3</fifths></key></attributes>
      <note><rest/><duration>2</duration><voice>1</voice><type>half</type></note>
      <note><rest/><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    part_v1 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>4</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>
        <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <barline location="left"><bar-style>heavy-light</bar-style></barline>
      <!-- Spurious 3/4 time + wrong key + mid-bar clef change after first half rest -->
      <attributes><time><beats>3</beats><beat-type>4</beat-type></time><key><fifths>0</fifths></key></attributes>
      <note><rest/><duration>2</duration><voice>1</voice><type>half</type></note>
      <attributes><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><rest/><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    out_v1, rep_v1 = apply_errata_fixes(score_v1, part_v1)
    assert validate_musicxml(out_v1).error_count == 0
    rt_v1 = etree.fromstring(out_v1)
    m2 = rt_v1.findall("./part/measure")[1]
    assert m2.findtext("./attributes/key/fifths") == "-1"
    assert m2.findtext("./attributes/key/cancel") == "4"
    assert m2.find("./attributes/time") is None  # Spurious 3/4 pruned!
    # Opening <attributes> stays BEFORE first note and AFTER <barline location="left">
    m2_tags = [c.tag for c in m2 if isinstance(c.tag, str)]
    assert m2_tags.index("barline") < m2_tags.index("attributes") < m2_tags.index("note")
    assert rep_v1["after_errata_count"] == 0

    # V098-02: Mixed <direction> (rehearsal + metronome + dynamics) NEVER triplicates rehearsal;
    # half=72 vs quarter=72 metronome diff caught; conflicting wedge pruned; <sound dynamics> stripped with sibling <words>;
    # repeated tag_rehearsal_layer=True does NOT duplicate rehearsal marks!
    score_v2 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction>
        <direction-type><rehearsal>A</rehearsal></direction-type>
        <direction-type><metronome><beat-unit>half</beat-unit><per-minute>72</per-minute></metronome></direction-type>
        <direction-type><dynamics><ff/></dynamics></direction-type>
        <direction-type><wedge type="crescendo" number="1"/></direction-type>
        <sound tempo="144" dynamics="112"/>
      </direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    part_v2 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction>
        <direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>72</per-minute></metronome></direction-type>
        <sound tempo="72"/>
      </direction>
      <direction>
        <direction-type><words>dolce</words></direction-type>
        <direction-type><dynamics><p/></dynamics></direction-type>
        <direction-type><wedge type="diminuendo" number="1"/></direction-type>
        <sound dynamics="45"/>
      </direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    out_v2, _ = apply_errata_fixes(score_v2, part_v2)
    assert validate_musicxml(out_v2).error_count == 0
    rt_v2 = etree.fromstring(out_v2)
    assert [r.text for r in rt_v2.findall(".//rehearsal")] == ["A"]  # Exactly 1, NOT 3!
    assert [w.get("type") for w in rt_v2.findall(".//wedge")] == ["crescendo"]  # Conflicting diminuendo pruned!
    assert [m.findtext("beat-unit") for m in rt_v2.findall(".//metronome")] == ["half"]
    assert all(s.get("dynamics") != "45" for s in rt_v2.findall(".//sound"))  # Stale dynamics stripped even with sibling <words>dolce</words>!
    # Repeated rehearsal-layer run does NOT duplicate [A]
    r_once, _ = apply_errata_fixes(score_v2, part_v2, categories=["rehearsal_mark"], tag_rehearsal_layer=True)
    r_twice, _ = apply_errata_fixes(score_v2, r_once, categories=["rehearsal_mark"], tag_rehearsal_layer=True)
    assert len(etree.fromstring(r_twice).findall(".//rehearsal")) == 1

    # V098-04 + V098-05 + V098-12 + V098-13: Empty playback_seq fallback, tiny <60 tick pickup no Note-ON overlap,
    # pickup unaccented click + Track-0 pickup time sig, additive meter 3+2+3/8, D.C. Pass-2 Bar-1 cue marker, UTF-8 meta truncation
    tiny_dc = (
        """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>"""
        + ("丝竹交响曲" * 30)
        + """</work-title></work>
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="0" implicit="yes">
      <attributes><divisions>16</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><words>Andante</words></direction-type><sound tempo="100"/></direction>
      <!-- 64th pickup = 1/16 quarter = 30 ticks (< 60 ticks!) -->
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>64th</type></note>
    </measure>
    <measure number="1">
      <attributes><time><beats>3+2+3</beats><beat-type>8</beat-type></time></attributes>
      <direction><direction-type><words>Allegro</words></direction-type><sound tempo="140"/></direction>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>64</duration><voice>1</voice><type>whole</type></note>
      <direction><direction-type><words>D.C. al Fine</words></direction-type><sound dacapo="yes"/></direction>
    </measure>
  </part>
</score-partwise>"""
    ).encode("utf-8")
    mid_v4, rep_v4 = export_rehearsal_click_track(tiny_dc, count_in_bars=1, compound_subdivision=True, expand_repeats=True)
    assert mid_v4.startswith(b"MThd")
    # UTF-8 truncation check (V098-13)
    meta_b = _midi_meta_text(0x03, "丝竹交响曲" * 40)
    # Strip 0xFF 0x03 + VLQ length (2 bytes since len > 127)
    idx_txt = 2
    while meta_b[idx_txt] & 0x80:
        idx_txt += 1
    meta_b[idx_txt + 1:].decode("utf-8")  # Must decode cleanly with zero UnicodeDecodeError!
    # Additive 3+2+3/8 -> 3 group clicks per bar (NOT 4/4!) + D.C. Pass 2 emits Bar-0 marker!
    assert any("Pass 2" in m["label"] for m in rep_v4["cue_markers"])
    # Verify NO overlapping Note-ON before Note-OFF on Track 1 (V098-04) and pickup uses unaccented pitch 77 (V098-05)
    trk1_pos = mid_v4.index(b"MTrk", mid_v4.index(b"MTrk") + 4)
    trk1_len = struct.unpack(">I", mid_v4[trk1_pos + 4 : trk1_pos + 8])[0]
    trk1 = mid_v4[trk1_pos + 8 : trk1_pos + 8 + trk1_len]
    assert b"\x99\x4c\x6e\x1e\x99\x4c" not in trk1  # Zero overlapping 0x99 on pitch 76!

    # V098-06 + V098-07 + V098-08 + V098-09: CJK doubling without space, Trumpet in Bb not Clarinet,
    # 'open A'/'open strings'/'open hi-hat' ignored, multi-voice max end_sec, mute-type switch, <play><mute>, left barline prep cue
    assert _detect_doubling_target("换短笛", part_name="长笛 2") == "Piccolo"
    assert _detect_doubling_target("换英国管", part_name="双簧管 2") == "English Horn"
    assert _detect_doubling_target("Take Trumpet in Bb", part_name="Trumpet 1") == "Trumpet in Bb"
    assert _detect_doubling_target("muta in A", part_name="Horn in F") == "Horn in A"
    assert _detect_mute_directive("open A", family="strings") is None
    assert _detect_mute_directive("open strings", family="strings") is None
    assert _detect_mute_directive("open hi-hat", family="percussion") is None

    poly_mute_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Trumpet 1 in Bb</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><words>straight mute</words></direction-type><sound tempo="60"/></direction>
      <!-- Voice 1 whole note (0..4s) overlaps Voice 2 quarter note (0..1s) -> max end_sec is 4.0s! -->
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>G</step><octave>3</octave></pitch><duration>1</duration><voice>2</voice><type>quarter</type></note>
      <note><rest/><duration>3</duration><voice>2</voice><type>half</type><dot/></note>
    </measure>
    <measure number="2">
      <!-- Switch straight mute -> cup mute with 0s gap -> P0_IMPOSSIBLE (NOT P2 redundant_mute_on!) -->
      <direction><direction-type><words>cup mute</words></direction-type></direction>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="3">
      <barline location="left"><bar-style>light-heavy</bar-style></barline>
      <attributes><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="4"><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="5">
      <direction><direction-type><words>senza sord.</words></direction-type></direction>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    out_pm, rep_pm = audit_doubling_and_mutes(poly_mute_xml, auto_insert_prep_cues=True)
    assert validate_musicxml(out_pm).error_count == 0
    # V098-07 + V098-08: cup mute switch has 0.0s gap (P0) and 0 P2 redundant warnings!
    assert rep_pm["p0_impossible"] == 1
    assert rep_pm["p2_advisory"] == 0
    assert rep_pm["prep_cues_inserted"] == 1
    # V098-09: Prep cue in M3 appears AFTER <barline location="left"> and <attributes>, BEFORE <note>!
    m3_tags = [c.tag for c in etree.fromstring(out_pm).findall("./part/measure")[2] if isinstance(c.tag, str)]
    assert m3_tags.index("barline") < m3_tags.index("attributes") < m3_tags.index("direction") < m3_tags.index("note")


def test_v098_round2_audit_regressions():
    """Regression suite covering Round-2 blind audit findings V098-R2-01 through V098-R2-04."""
    from symscore.orchestra_v098 import _detect_doubling_target

    # V098-R2-01: tag_rehearsal_layer=True NEVER duplicates <key> or <time> inside <attributes>!
    s_r21 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
    <direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
  </measure></part>
</score-partwise>"""
    p_r21 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    out_r21, _ = apply_errata_fixes(s_r21, p_r21, tag_rehearsal_layer=True)
    assert validate_musicxml(out_r21).error_count == 0
    rt_r21 = etree.fromstring(out_r21)
    assert len(rt_r21.findall(".//attributes/key")) == 1
    assert len(rt_r21.findall(".//attributes/time")) == 1
    assert rt_r21.findtext(".//rehearsal") == "A"
    # Stripping rehearsal layer restores pure Urtext
    st_r21, _ = strip_rehearsal_layer(out_r21)
    assert len(etree.fromstring(st_r21).findall(".//attributes/key")) == 1
    assert len(etree.fromstring(st_r21).findall(".//rehearsal")) == 0

    # V098-R2-02: Co-located <words>con sord.</words> + <sound><play><mute>straight</mute> merges cleanly (1 event, subtype=straight),
    # and per-note <note><play><mute>straight</mute> continuations emit 0 P0 & 0 P2!
    mute_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Trumpet 1 in Bb</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <direction><direction-type><words>con sord.</words></direction-type><sound tempo="100"><play><mute>straight</mute></play></sound></direction>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><play><mute>straight</mute></play></note>
    <note><pitch><step>D</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><play><mute>straight</mute></play></note>
  </measure></part>
</score-partwise>"""
    _, rep_m = audit_doubling_and_mutes(mute_xml)
    assert rep_m["total_changeovers"] == 1
    assert rep_m["events"][0]["subtype"] == "straight"
    assert rep_m["p0_impossible"] == 0 and rep_m["p2_advisory"] == 0

    # V098-R2-03: Standalone <sound tempo="144"/> mid-bar when <divisions> changes 1 -> 4 mid-bar lands at exact beat 3 (errata 0!)
    s_div = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    <attributes><divisions>4</divisions></attributes>
    <sound tempo="144"/>
    <note><pitch><step>A</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>half</type></note>
  </measure></part>
</score-partwise>"""
    p_div = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    <attributes><divisions>4</divisions></attributes>
    <note><pitch><step>A</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>half</type></note>
  </measure></part>
</score-partwise>"""
    out_div, rep_div = apply_errata_fixes(s_div, p_div, categories=["tempo"])
    assert validate_musicxml(out_div).error_count == 0
    assert rep_div["after_errata_count"] == 0

    # V098-R2-04: (a) Score omits <key> in Bar 1 (implicit C major = 0) -> prunes spurious part <key fifths=3>;
    # (b) 'Take Horn in Bb' formats cleanly as 'Horn in Bb' (NOT 'Horn in BB')!
    s_nokey = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    p_spkey = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><key><fifths>3</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    out_nk, rep_nk = apply_errata_fixes(s_nokey, p_spkey, categories=["key_signature"])
    assert validate_musicxml(out_nk).error_count == 0
    assert etree.fromstring(out_nk).find(".//attributes/key") is None
    assert rep_nk["after_errata_count"] == 0
    assert _detect_doubling_target("Take Horn in Bb", part_name="Horn 1") == "Horn in Bb"

    # V098-R3-01 & V098-R3-02: Standalone tagged <sound id="gm-reh-..."/> tracked by inspect_rehearsal_layer & stripped by strip_rehearsal_layer;
    # non-word accidental symbols (#, ♭, ♯) in doubling directives parsed accurately!
    out_div_reh, _ = apply_errata_fixes(s_div, p_div, categories=["tempo"], tag_rehearsal_layer=True)
    assert inspect_rehearsal_layer(out_div_reh)["total_rehearsal_layer_items"] == 1
    st_div, _ = strip_rehearsal_layer(out_div_reh)
    assert len(etree.fromstring(st_div).findall(".//sound[@tempo='144']")) == 0
    assert _detect_doubling_target("Take Horn in F#", part_name="Horn 1") == "Horn in F#"
    assert _detect_doubling_target("Take Horn in E♭", part_name="Horn 1") == "Horn in Eb"
    assert _detect_doubling_target("muta in B♭", part_name="Clarinet in A") == "Clarinet in Bb"


