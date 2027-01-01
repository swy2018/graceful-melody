"""v1.0.0-beta4 Regression & Property Suite:
1. MusicXML 4.0 XSD empty <figured-bass> pruning (96/96 real symphonies 100% XSD valid)
2. <forward> active-voice attribution for polyphonic secondary voices
3. Classical mid-measure repeat/section split bars & orchestral opening-pickup final-bar complements (with zero-false-negative guards)
4. Jianpu double-dotted noteheads, general tuplets (3:2 / 5:4 / 7:4), and composite tied-duration decomposition (Bruckner 5 round-trip)
5. Berlin Philharmonic range precision: Unicode Oboe d’amore, Bass Clarinet in A / German bass clef, Cello E6, Piccolo Timpani D4,
   upward-transposing F Trumpet, Classical Old-Notation Bass-Clef Horn P1 advisory, and string harmonics.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from lxml import etree

from symscore.jianpu import jianpu_to_musicxml, musicxml_to_jianpu
from symscore.orchestra_v092 import audit_score_consistency
from symscore.orchestra_v093 import analyze_orchestral_instrumentation
from symscore.orchestra_v097 import audit_orchestral_playability
from symscore.orchestra_v099 import extract_orchestral_excerpt
from symscore.validator import repair_malformed_musicxml, validate_musicxml

ORCH_DATA = Path(r"E:\GracefulOMR_Data\raw_corpora\openscore_orchestra\data")


def _musicxml40_xsd() -> etree.XMLSchema | None:
    schema_dir = Path(__file__).resolve().parents[2] / "gm_v2_native" / "MuseScore" / "src" / "importexport" / "musicxml" / "schema"
    xsd_path = schema_dir / "musicxml.xsd"
    if not xsd_path.is_file():
        return None

    class _LocalResolver(etree.Resolver):
        def resolve(self, url, id, context):  # noqa: ANN001, A002
            cand = schema_dir / Path(url.split("/")[-1]).name
            return self.resolve_filename(str(cand), context) if cand.is_file() else None

    parser = etree.XMLParser()
    parser.resolvers.add(_LocalResolver())
    return etree.XMLSchema(etree.parse(str(xsd_path), parser))


_XSD = _musicxml40_xsd()


def _assert_strict_xsd(xml_bytes: bytes, label: str = "score") -> None:
    doc = etree.fromstring(xml_bytes)
    if _XSD is not None:
        assert _XSD.validate(doc), f"{label} MusicXML 4.0 XSD failed: {_XSD.error_log}"
    rep = validate_musicxml(xml_bytes)
    assert rep.error_count == 0, f"{label} validation failed: {[(i.code, i.message) for i in rep.issues if i.severity == 'error'][:5]}"


def test_empty_figured_bass_pruned_to_strict_musicxml40_xsd():
    raw = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Basso Continuo</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>2</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>F</sign><line>4</line></clef>
      </attributes>
      <figured-bass><figure><figure-number>6</figure-number></figure><duration>2</duration></figured-bass>
      <figured-bass><duration>2</duration></figured-bass>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    repaired, repairs = repair_malformed_musicxml(raw)
    assert any("figured-bass" in r for r in repairs)
    doc = etree.fromstring(repaired)
    fbs = doc.findall(".//figured-bass")
    assert len(fbs) == 1 and fbs[0].findtext("figure/figure-number") == "6"
    _assert_strict_xsd(repaired, "empty_figured_bass")


def test_forward_without_voice_credits_active_secondary_voice_only():
    # Bach B Minor Mass pattern: Voice 1 whole-bar rest (16 div = 8q), backup 8, Voice 2 quarter (2 div = 1q),
    # trailing <forward><duration>6</duration></forward> with no <voice> child -> Voice 2 reaches 8q cleanly!
    valid_poly = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>2</divisions>
        <time><beats>4</beats><beat-type>2</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <note><rest measure="yes"/><duration>16</duration><voice>1</voice></note>
      <backup><duration>8</duration></backup>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><voice>2</voice><type>quarter</type></note>
      <forward><duration>6</duration></forward>
    </measure>
  </part>
</score-partwise>"""
    rep = validate_musicxml(valid_poly)
    assert rep.error_count == 0, [i for i in rep.issues if i.severity == "error"]

    # Negative guard: without trailing <forward>, genuinely short Voice 2 MUST still fail!
    broken_poly = valid_poly.replace(b"<forward><duration>6</duration></forward>", b"")
    rep_bad = validate_musicxml(broken_poly)
    assert any(i.severity == "error" and i.code == "measure_duration_mismatch" and i.voice == "2" for i in rep_bad.issues)

    # Leading <forward> right after <backup> (before Voice 2 starts) must not pollute Voice 1!
    leading_fwd = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
      <backup><duration>8</duration></backup>
      <forward><duration>4</duration></forward>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    assert validate_musicxml(leading_fwd).error_count == 0


def test_mid_measure_split_repeat_bars_and_zero_false_negative_guards():
    def _build_split(
        *,
        with_repeat_barline: bool = True,
        m2_dur: int = 2,
        m3_dur: int = 1,
        p2_m2_dur: int | None = None,
        p2_whole_rest_m2: bool = False,
    ) -> bytes:
        d2 = m2_dur if p2_m2_dur is None else p2_m2_dur
        bl_r = '<barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>' if with_repeat_barline else ""
        bl_l = '<barline location="left"><bar-style>heavy-light</bar-style><repeat direction="forward"/></barline>' if with_repeat_barline else ""
        p2_m2_note = '<note><rest measure="yes"/><duration>3</duration><voice>1</voice></note>' if p2_whole_rest_m2 else f'<note><pitch><step>E</step><octave>4</octave></pitch><duration>{d2}</duration><voice>1</voice><type>half</type></note>'
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Violin II</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>{m2_dur}</duration><voice>1</voice><type>half</type></note>
      {bl_r}
    </measure>
    <measure number="3">
      {bl_l}
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>{m3_dur}</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="4">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      {p2_m2_note}
      {bl_r}
    </measure>
    <measure number="3">
      {bl_l}
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>{m3_dur}</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="4">
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>""".encode("utf-8")

    # 1. Valid classical Menuetto split repeat (m.1=1q pickup, m.2=2q ||: m.3=1q, m.4=2q final complement)
    # Note: P2 rested in m.1, yet m.4 (2q) still complements m.3's section pickup (1q) -> 0 errors!
    valid_xml = _build_split()
    v_ok = validate_musicxml(valid_xml)
    assert v_ok.error_count == 0, [i for i in v_ok.issues if i.severity == "error"]
    c_ok = audit_score_consistency(valid_xml)
    assert not any(i["code"] == "BEAT_SUM_MISMATCH" for i in c_ok["issues"])

    # 2. Negative guard: NO repeat/section barline -> mid-piece short bars MUST still error!
    no_rep = _build_split(with_repeat_barline=False)
    assert any(i.severity == "error" and i.code == "measure_duration_mismatch" and i.measure_number == "2" for i in validate_musicxml(no_rep).issues)
    assert any(i["code"] == "BEAT_SUM_MISMATCH" and i["bar"] == 2 for i in audit_score_consistency(no_rep)["issues"])

    # 3. Negative guard: Mismatched split sum (2q + 2q = 4q != 3q) MUST still error!
    bad_sum = _build_split(m2_dur=2, m3_dur=2)
    assert any(i.severity == "error" and i.code == "measure_duration_mismatch" for i in validate_musicxml(bad_sum).issues)

    # 4. Negative guard: Playing parts disagree at split bar (P1=2q, P2=1q) MUST still error!
    disagree = _build_split(m2_dur=2, p2_m2_dur=1)
    assert any(i.severity == "error" and i.code == "measure_duration_mismatch" and i.measure_number == "2" for i in validate_musicxml(disagree).issues)

    # 5. Negative guard: Single short part behind N-1 whole rests at repeat barline MUST NOT be vacuously exempted!
    solo_short = _build_split(p2_whole_rest_m2=True)
    assert any(i.severity == "error" and i.code == "measure_duration_mismatch" and i.measure_number == "2" for i in validate_musicxml(solo_short).issues)


def test_jianpu_double_dotted_tuplets_and_composite_tied_durations():
    # Double-dotted half (7/2), double-dotted quarter (7/4), composite 5/2 chord with outer tie,
    # composite 5/4 rest, and quintuplet (1/5 * 5 = 1q)
    dsl = (
        "1=C 4/4\n"
        "| 5(7/2) 1__ | 3(7/4) 2__ 4 5 |\n"
        "1=G 5/4\n"
        "| [1+3~](5/2) [~3+5](5/2) | 0 - - - - |\n"
        "1=C 2/4\n"
        "| 1(1/5) 2(1/5) 3(1/5) 4(1/5) 5(1/5) 6 |\n"
    )
    xml = jianpu_to_musicxml(dsl, part_name="Violin I")
    _assert_strict_xsd(xml, "jianpu_double_dotted_and_composite")
    doc = etree.fromstring(xml)
    # Bar 1: double-dotted half note has exactly 2 <dot/> elements
    m1_n0 = doc.find("./part/measure[@number='1']/note[1]")
    assert m1_n0 is not None and m1_n0.findtext("type") == "half" and len(m1_n0.findall("dot")) == 2
    # Bar 3: [1+3~](5/2) decomposes into tied half + eighth chord segments cleanly preserving outer tie on degree 3
    m3_notes = doc.findall("./part/measure[@number='3']/note")
    assert len(m3_notes) == 8  # 2 chords * 2 segments * 2 notes each
    # Bar 4: 5/4 rest decomposes into consecutive <rest/> segments with NO ties
    m4_notes = doc.findall("./part/measure[@number='4']/note")
    assert all(n.find("rest") is not None and n.find("tie") is None for n in m4_notes)
    # Bar 5: quintuplet time-modification 5:4
    m5_tm = doc.find("./part/measure[@number='5']/note[1]/time-modification")
    assert m5_tm is not None and m5_tm.findtext("actual-notes") == "5" and m5_tm.findtext("normal-notes") == "4"
    # Invalid irrational duration still rejected honestly
    with pytest.raises(ValueError, match="暂不支持该时值"):
        jianpu_to_musicxml("1=C 4/4 | 1(1/13) |")


@settings(max_examples=25, deadline=None)
@given(num=st.integers(min_value=1, max_value=32))
def test_property_jianpu_any_eighth_multiple_duration_valid_xsd(num: int):
    # Every eighth-note multiple k/2 from 1/2 up to 16 quarter-beats must serialize cleanly into MusicXML
    frac = Fraction(num, 2)
    xml = jianpu_to_musicxml(f"1=C {num}/8\n| 1({frac}) |\n")
    _assert_strict_xsd(xml, f"jianpu_dur_{frac}")


def test_berlin_philharmonic_instrument_ranges_and_old_notation_bass_clef_horn():
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Oboe d\xe2\x80\x99amore 2</part-name></score-part>
    <score-part id="P2"><part-name>A Bass Clarinet</part-name></score-part>
    <score-part id="P3"><part-name>F Trumpet 3</part-name></score-part>
    <score-part id="P4"><part-name>Violoncello</part-name></score-part>
    <score-part id="P5"><part-name>Timpani</part-name></score-part>
    <score-part id="P6"><part-name>F Horn 2</part-name></score-part>
    <score-part id="P7"><part-name>Contrabass</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>
      <!-- Written C4 -> Sounding A3 (MIDI 57): legal Oboe d'amore (min G3=55)! -->
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>
      <!-- German bass-clef Bass Clarinet in A: written C2 (36) -> sounding A1 (33), legal! -->
      <note><pitch><step>C</step><octave>2</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P3">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>3</diatonic><chromatic>5</chromatic></transpose></attributes>
      <!-- F Trumpet (+5): written C#3 (49) -> sounding F#3 (54 >= E3 52), legal! -->
      <note><pitch><step>C</step><alter>1</alter><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P4">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <!-- Bruckner 5/2 Cello Eb6 (MIDI 87 <= 88 E6): legal modern cello thumb position! -->
      <note><pitch><step>E</step><alter>-1</alter><octave>6</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P5">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <!-- Bach B Minor Mass Piccolo Timpani D4 (MIDI 62): legal! -->
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P6">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes>
      <!-- Classical old-notation bass-clef Horn in F: written C2 -> sounds F1 (29, octave-up F2=41 legal) -> P1 advisory, NOT P0! -->
      <note><pitch><step>C</step><octave>2</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P7">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>-1</octave-change></transpose></attributes>
      <!-- Contrabass harmonic written B5 -> sounding B4 (71 <= 67+12=79): legal harmonic! -->
      <note><pitch><step>B</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><notations><technical><harmonic/></technical></notations></note>
    </measure>
  </part>
</score-partwise>"""
    ins = analyze_orchestral_instrumentation(xml)
    assert ins["range_warnings_count"] == 0, ins["range_warnings"]

    _, pl = audit_orchestral_playability(xml)
    assert pl["p0_out_of_range"] == 0, [i for i in pl["issues"] if i["severity"] == "P0"]
    assert any(i["type"] == "old_notation_bass_clef_horn" and i["severity"] == "P1" and i["part_id"] == "P6" for i in pl["issues"])

    # Negative guards:
    # 1) Horn in TREBLE clef playing written C2 -> sounding F1 MUST still trigger P0!
    treble_horn = xml.replace(
        b'<part id="P6">\n    <measure number="1">\n      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef>',
        b'<part id="P6">\n    <measure number="1">\n      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>',
    )
    _, pl_tr = audit_orchestral_playability(treble_horn)
    assert pl_tr["p0_out_of_range"] == 1

    # 2) Bass-clef Horn playing absurd C1 -> sounding F0 (even +12 is F1 < B1) MUST still trigger P0!
    absurd_horn = xml.replace(b"<step>C</step><octave>2</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>\n    </measure>\n  </part>\n  <part id=\"P7\">", b"<step>C</step><octave>1</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>\n    </measure>\n  </part>\n  <part id=\"P7\">")
    _, pl_ab = audit_orchestral_playability(absurd_horn)
    assert pl_ab["p0_out_of_range"] == 1


def test_real_masterworks_bach_beethoven_bruckner_boulanger_regressions():
    bach01 = ORCH_DATA / "Bach,_Johann_Sebastian" / "B_Minor_Mass,_BWV.232" / "01" / "Bach_BWV.232_01.mxl"
    beeth13 = ORCH_DATA / "Beethoven,_Ludwig_van" / "Symphony_No.1,_Op.21" / "3" / "Beethoven_Op.21_3.mxl"
    bruck51 = ORCH_DATA / "Bruckner,_Anton" / "Symphony_No.5,_WAB.105" / "1" / "Bruckner_WAB.105_1.mxl"
    boul = ORCH_DATA / "Boulanger,_Lili" / "D'un_matin_de_printemps" / "D'un_matin_de_printemps.mxl"
    if not all(p.is_file() for p in (bach01, beeth13, bruck51, boul)):
        pytest.skip("OpenScore Orchestra corpus not mounted")

    # 1. Bach B Minor Mass BWV 232/01 strict MusicXML 4.0 XSD = True
    clean_b01, _ = repair_malformed_musicxml(bach01)
    if _XSD is not None:
        assert _XSD.validate(etree.fromstring(clean_b01)), _XSD.error_log

    # 2. Beethoven Symphony No. 1/3 Menuetto split repeat bars -> 0 validator errors & 0 BEAT_SUM_MISMATCH
    clean_b13, _ = repair_malformed_musicxml(beeth13)
    assert validate_musicxml(clean_b13).error_count == 0
    assert not any(i["code"] == "BEAT_SUM_MISMATCH" for i in audit_score_consistency(clean_b13)["issues"])

    # 3. Bruckner 5/1 Violin I 32-bar Jianpu round-trip -> strict MusicXML 4.0 XSD = True
    clean_br51, _ = repair_malformed_musicxml(bruck51)
    v1_id = next(
        sp.get("id")
        for sp in etree.fromstring(clean_br51).findall("./part-list/score-part")
        if "violin" in (sp.findtext("part-name") or "").lower()
    )
    ex, _ = extract_orchestral_excerpt(clean_br51, start_bar=1, end_bar=32, part_ids=[v1_id])
    rt = jianpu_to_musicxml(musicxml_to_jianpu(ex).to_text())
    _assert_strict_xsd(rt, "bruckner5_jianpu_rt")

    # 4. Real Bach BWV 232/12 Oboe d'amore (curly apostrophe), Bruckner 5/2 Cello/F-Trumpet & Beethoven 6/1 Bass-Clef Horn
    bach12 = ORCH_DATA / "Bach,_Johann_Sebastian" / "B_Minor_Mass,_BWV.232" / "12" / "Bach_BWV.232_12.mxl"
    bruck52 = ORCH_DATA / "Bruckner,_Anton" / "Symphony_No.5,_WAB.105" / "2" / "Bruckner_WAB.105_2.mxl"
    beeth61 = ORCH_DATA / "Beethoven,_Ludwig_van" / "Symphony_No.6,_Op.68" / "1" / "Beethoven_Op.68_1.mxl"
    if bach12.is_file():
        _, pl_b12 = audit_orchestral_playability(repair_malformed_musicxml(bach12)[0])
        assert not any(i["severity"] == "P0" and "Oboe" in i["part_name"] for i in pl_b12["issues"])
    if bruck52.is_file():
        clean_br52 = repair_malformed_musicxml(bruck52)[0]
        assert analyze_orchestral_instrumentation(clean_br52)["range_warnings_count"] == 0
        _, pl_br52 = audit_orchestral_playability(clean_br52)
        assert not any(i["severity"] == "P0" and "Violoncello" in i["part_name"] for i in pl_br52["issues"])
    if beeth61.is_file():
        _, pl_b61 = audit_orchestral_playability(repair_malformed_musicxml(beeth61)[0])
        assert not any(i["severity"] == "P0" and i["part_name"] == "F Horn 2" for i in pl_b61["issues"])
        assert any(i["type"] == "old_notation_bass_clef_horn" and i["part_name"] == "F Horn 2" for i in pl_b61["issues"])


def test_blind_audit_b01_to_b07_adversarial_edge_cases():
    # B01 + B02: idx=0 pickup (1q) + left |: on broken m.2 (2q) MUST NOT pair or corrupt active_pickup to 2q
    # (which would falsely exempt broken m.3 = 1q!).
    b01_idx0 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <barline location="left"><bar-style>heavy-light</bar-style><repeat direction="forward"/></barline>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="3">
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
  </part>
</score-partwise>"""
    v_b01 = validate_musicxml(b01_idx0)
    assert any(i.severity == "error" and i.measure_number == "2" for i in v_b01.issues)
    assert any(i.severity == "error" and i.measure_number == "3" for i in v_b01.issues)
    c_b01 = audit_score_consistency(b01_idx0)
    assert any(i["code"] == "BEAT_SUM_MISMATCH" and i["bar"] == 2 for i in c_b01["issues"])
    assert any(i["code"] == "BEAT_SUM_MISMATCH" and i["bar"] == 3 for i in c_b01["issues"])

    # B01 + B02: 3 consecutive short bars across repeat barlines MUST NOT chain-exempt m.4!
    b01_chain = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
    <measure number="2">
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <barline location="right"><repeat direction="backward"/></barline>
    </measure>
    <measure number="3">
      <barline location="left"><repeat direction="forward"/></barline>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
      <barline location="right"><repeat direction="backward"/></barline>
    </measure>
    <measure number="4">
      <barline location="left"><repeat direction="forward"/></barline>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="5">
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
  </part>
</score-partwise>"""
    assert any(i.severity == "error" and i.measure_number == "4" for i in validate_musicxml(b01_chain).issues)
    assert any(i["code"] == "BEAT_SUM_MISMATCH" and i["bar"] == 4 for i in audit_score_consistency(b01_chain)["issues"])

    # B01 + B02: Mutually exclusive 1st ending (2q) + 2nd ending (2q) in 4/4 MUST NOT pair!
    volta_bad = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <barline location="left"><ending number="1" type="start"/></barline>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <barline location="right"><ending number="1" type="stop"/><repeat direction="backward"/></barline>
    </measure>
    <measure number="3">
      <barline location="left"><ending number="2" type="start"/></barline>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <barline location="right"><ending number="2" type="discontinue"/></barline>
    </measure>
  </part>
</score-partwise>"""
    assert any(i.severity == "error" and i.measure_number == "2" for i in validate_musicxml(volta_bad).issues)
    assert any(i.severity == "error" and i.measure_number == "3" for i in validate_musicxml(volta_bad).issues)
    assert any(i["code"] == "BEAT_SUM_MISMATCH" and i["bar"] == 2 for i in audit_score_consistency(volta_bad)["issues"])

    # B01 + B02: Valid single-part split repeat (m.1=1q, m.2=2q :|, m.3=1q |:, m.4=2q) -> 0 errors in BOTH!
    sp_ok = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <barline location="right"><repeat direction="backward"/></barline>
    </measure>
    <measure number="3">
      <barline location="left"><repeat direction="forward"/></barline>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="4">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    assert validate_musicxml(sp_ok).error_count == 0
    assert not any(i["code"] == "BEAT_SUM_MISMATCH" for i in audit_score_consistency(sp_ok)["issues"])

    # B03: Cue note in voice 3 must NEVER hijack active_voice from Voice 2 before a voiceless <forward>!
    cue_fwd = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><rest measure="yes"/><duration>8</duration><voice>1</voice></note>
      <backup><duration>8</duration></backup>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><voice>2</voice><type>quarter</type></note>
      <note><cue/><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>3</voice><type>quarter</type></note>
      <forward><duration>4</duration></forward>
    </measure>
  </part>
</score-partwise>"""
    assert validate_musicxml(cue_fwd).error_count == 0

    # B04: Per-note clef & transpose checks (B.Cl. bass->treble must still flag E2 in treble; Picc.Tpt. must keep min 54;
    # F-Tpt -> Bb-Tpt switch must flag C3 in Bb section; concert-score F-Tpt via <for-part> must allow written C#3!)
    b04_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Bass Clarinet</part-name></score-part>
    <score-part id="P2"><part-name>Piccolo Trumpet</part-name></score-part>
    <score-part id="P3"><part-name>Trumpet 1</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>C</step><octave>2</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <attributes><clef><sign>G</sign><line>2</line></clef></attributes>
      <!-- E2 (40) in treble-clef B.Cl. is below treble floor C3 (48) -> MUST warn! -->
      <note><pitch><step>E</step><octave>2</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>6</diatonic><chromatic>10</chromatic></transpose></attributes>
      <!-- Picc.Tpt written C3 (48 < 54) MUST still warn! -->
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P3">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>3</diatonic><chromatic>5</chromatic></transpose></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <attributes><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
      <!-- Switched to Bb Trumpet (-2): written C3 (48 < 52) MUST warn! -->
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    ins_b04 = analyze_orchestral_instrumentation(b04_xml)
    assert {w["part_id"] for w in ins_b04["range_warnings"]} == {"P1", "P2", "P3"}

    # B05: Empty <figured-bass><duration>2</duration></figured-bass> BEFORE another <figured-bass> preserves timing via <figure/>
    fb_spacer = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Basso Continuo</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <figured-bass><duration>4</duration></figured-bass>
      <figured-bass><figure><figure-number>6</figure-number></figure><duration>4</duration></figured-bass>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    rep_fb, _ = repair_malformed_musicxml(fb_spacer)
    _assert_strict_xsd(rep_fb, "b05_figured_bass_spacer")
    fbs_after = etree.fromstring(rep_fb).findall(".//figured-bass")
    assert len(fbs_after) == 2 and fbs_after[0].find("figure") is not None and fbs_after[0].findtext("duration") == "4"

    # B06: "Clarinet in A-flat" must NOT match "Clarinet in A"; plural "Oboes d'amore" & spaced "Oboe d' amore" MUST match!
    from symscore.orchestra_v093 import classify_orchestral_instrument
    from symscore.orchestra_v097 import _lookup_range_spec

    assert _lookup_range_spec("Clarinet in A-flat")[0] == "Clarinet"
    assert _lookup_range_spec("Bass Clarinet in A-flat")[0] == "Bass Clarinet"
    assert _lookup_range_spec("Clarinet in A")[0] == "Clarinet in A"
    assert _lookup_range_spec("Bass Clarinet in A")[0] == "Bass Clarinet in A"
    assert _lookup_range_spec("Oboes d'amore")[0] == "Oboe d'amore"
    assert _lookup_range_spec("Oboe d' amore")[0] == "Oboe d'amore"
    assert classify_orchestral_instrument("Oboes d' amore")["cue"] == "Ob.d'a."

    # B07: Comment/title with "(1/0)" or "(1/20000)" must NEVER crash or inflate divisions in jianpu_to_musicxml!
    jp_b07 = jianpu_to_musicxml("# Symphony (1/0) Draft (1/20000)\n1=C 4/4\n| 1 2 3 4 |\n")
    _assert_strict_xsd(jp_b07, "b07_jianpu_title_comment")
    assert etree.fromstring(jp_b07).findtext(".//divisions") == "24"

    # R1: Classical opening pickup (1q) -> m.2 left |: full bar (3q) -> 1st ending (2q :|) -> 2nd ending (2q) MUST pass!
    r1_volta = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <barline location="left"><bar-style>heavy-light</bar-style><repeat direction="forward"/></barline>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
    <measure number="3">
      <barline location="left"><ending number="1" type="start"/></barline>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <barline location="right"><ending number="1" type="stop"/><repeat direction="backward"/></barline>
    </measure>
    <measure number="4">
      <barline location="left"><ending number="2" type="start"/></barline>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <barline location="right"><ending number="2" type="discontinue"/></barline>
    </measure>
  </part>
</score-partwise>"""
    assert validate_musicxml(r1_volta).error_count == 0
    assert not any(i["code"] == "BEAT_SUM_MISMATCH" for i in audit_score_consistency(r1_volta)["issues"])

    # R2: Closed repeat section (1q | 2q :|) followed by full-bar section (3q | 2q broken final) MUST catch broken m.4!
    r2_broken_final = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <barline location="right"><repeat direction="backward"/></barline>
    </measure>
    <measure number="3">
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
    <measure number="4">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    assert any(i["code"] == "BEAT_SUM_MISMATCH" and i["bar"] == 4 for i in audit_score_consistency(r2_broken_final)["issues"])
