"""v1.0.0-beta7 Berlin Philharmonic Librarian & Conductor Hardening Regression Suite."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pymupdf as fitz
import pytest
from lxml import etree

from symscore.orchestra_pro import convert_score_pitch_mode, generate_cue_notes, strip_cue_notes
from symscore.orchestra_v090 import INSTRUMENT_SPECS, optimize_page_turns, substitute_transposing_instrument
from symscore.orchestra_v092 import build_stage_desk_kit_zip, sync_structural_marks
from symscore.orchestra_v094 import audit_preconcert_readiness, auto_prepare_orchestral_score, strip_omr_uncertain_markers
from symscore.orchestra_v099 import build_tour_archive_zip
from symscore.orchestra_v100 import build_multimovement_partbooks_zip
from symscore.ops import parse_musicxml


_XSD_CACHE: etree.XMLSchema | None = None


def _assert_xsd(xml_bytes: bytes, label: str = "") -> None:
    """Validate against the repo-local official MusicXML 4.0 XSD (T04 — zero external checkout dependency)."""
    global _XSD_CACHE
    if _XSD_CACHE is None:
        schema_dir = Path(__file__).resolve().parents[1] / "src" / "symscore" / "schema"
        xsd_path = schema_dir / "musicxml.xsd"
        assert xsd_path.is_file(), f"Missing repo-local MusicXML 4.0 XSD: {xsd_path}"

        class _LocalResolver(etree.Resolver):
            def resolve(self, url, id, context):  # noqa: ANN001, A002
                cand = schema_dir / Path(url.split("/")[-1]).name
                return self.resolve_filename(str(cand), context) if cand.is_file() else None

        parser = etree.XMLParser()
        parser.resolvers.add(_LocalResolver())
        _XSD_CACHE = etree.XMLSchema(etree.parse(str(xsd_path), parser))
    doc = etree.fromstring(xml_bytes)
    assert _XSD_CACHE.validate(doc), f"{label} XSD 4.0 errors: {list(_XSD_CACHE.error_log)[:5]}"


def _make_two_part_score(
    *,
    p1_bar1_extra: str = "",
    p1_bar2_extra: str = "",
    p2_name: str = "Oboe",
    p2_bar1_notes: str = '<note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note><note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>',
    p2_bar2_extra: str = "",
) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Symphony Test</work-title></work>
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>{p2_name}</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      {p1_bar1_extra}
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><notations><fermata/></notations></note>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <print new-page="yes"/>
      {p1_bar2_extra}
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      {p2_bar1_notes}
    </measure>
    <measure number="2">
      <print new-page="yes"/>
      {p2_bar2_extra}
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>""".encode("utf-8")


def test_sync_structural_text_only_tempo_and_onset_matched_fermata() -> None:
    xml = _make_two_part_score(
        p1_bar1_extra='<direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type></direction><direction placement="above"><direction-type><words>Allegro con brio</words></direction-type></direction>',
        p1_bar2_extra='<direction placement="above"><direction-type><words>rit. poco a poco</words></direction-type></direction>',
    )
    out, meta = sync_structural_marks(xml)
    _assert_xsd(out, "sync_text_tempo_fermata")
    assert meta["fixes_applied"] >= 3
    root = parse_musicxml(out)
    p2_m1 = root.find("./part[@id='P2']/measure[@number='1']")
    p2_m2 = root.find("./part[@id='P2']/measure[@number='2']")
    assert p2_m1.findtext(".//rehearsal") == "A"
    assert any("Allegro" in (w.text or "") for w in p2_m1.findall(".//words"))
    assert any("rit." in (w.text or "") for w in p2_m2.findall(".//words"))
    p2_notes = p2_m1.findall("./note")
    assert p2_notes[0].find("./notations/fermata") is not None
    assert p2_notes[1].find("./notations/fermata") is None


def test_sync_structural_edge_cases_b09_to_b14_b17_b24_b25() -> None:
    # Covers B09 (midi-instrument IDREF), B10 (rit. + sound tempo), B11 (dual beat-1 & beat-3 fermatas),
    # B12 (fractional duration=0.5 + mid-bar divisions carry 1->2), B13 (second <attributes> conflicting <time>),
    # B14 (A@0 & B@2 rehearsal order + offset + P2-only rehearsal preserved on export),
    # B17 (GSCORE_UNCERTAIN co-located with Allegro NOT copied to P2), B24 (target grace + master chord fermata),
    # B25 (offset=0.00001 non-scientific decimal).
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1">
      <part-name>Flute 1</part-name>
      <score-instrument id="P1-I1"><instrument-name>Flute</instrument-name></score-instrument>
      <midi-instrument id="P1-I1"><midi-channel>1</midi-channel></midi-instrument>
    </score-part>
    <score-part id="P2"><part-name>Oboe 1</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction placement="above">
        <direction-type><words>Allegro</words></direction-type>
        <direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:bar1</other-direction></direction-type>
        <offset>0.00001</offset>
        <sound tempo="108"><midi-instrument id="P1-I1"><midi-program>74</midi-program></midi-instrument></sound>
      </direction>
      <direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>0.5</duration><voice>1</voice><type>eighth</type></note>
      <note><chord/><pitch><step>E</step><octave>5</octave></pitch><duration>0.5</duration><voice>1</voice><type>eighth</type><notations><fermata/></notations></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>0.5</duration><voice>1</voice><type>eighth</type></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>0.5</duration><voice>1</voice><type>eighth</type></note>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>0.5</duration><voice>1</voice><type>eighth</type></note>
      <direction><direction-type><rehearsal>B</rehearsal></direction-type></direction>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><notations><fermata/></notations></note>
    </measure>
    <measure number="2">
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><notations><fermata/></notations></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><words>rit.</words></direction-type></direction>
      <note><grace/><pitch><step>B</step><octave>4</octave></pitch><voice>1</voice><type>eighth</type></note>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><notations><fermata/></notations></note>
      <attributes><divisions>2</divisions><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <direction><direction-type><rehearsal>P2ONLY</rehearsal></direction-type></direction>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    synced, _ = sync_structural_marks(xml)
    _assert_xsd(synced, "sync_edge_cases")
    root = parse_musicxml(synced)
    p2_m1 = root.find("./part[@id='P2']/measure[@number='1']")
    p2_m2 = root.find("./part[@id='P2']/measure[@number='2']")
    # B09: No dangling P1-I1 midi-instrument in P2; B17: No copied GSCORE_UNCERTAIN in P2!
    assert p2_m1.find(".//midi-instrument") is None
    assert not any("GSCORE_UNCERTAIN:" in (od.text or "") for od in p2_m1.findall(".//other-direction"))
    # B10: sound tempo=108 synced onto P2 even though P2 already had "rit."!
    assert any(s.get("tempo") == "108" for s in p2_m1.findall(".//sound"))
    # B25: offset must be non-scientific decimal ("0.00001", NOT "1e-05")!
    offs = [(o.text or "").strip() for o in p2_m1.findall("./direction/offset")]
    assert any("e-" not in o.lower() and o == "0.00001" for o in offs), offs
    # B14: Rehearsal order A@0 then B@2 (NOT reversed!) with preserved offset!
    p2_rehs = [(r.text or "").strip() for r in p2_m1.findall(".//rehearsal")]
    assert p2_rehs == ["A", "B"], p2_rehs
    b_dir = next(d for d in p2_m1.findall("./direction") if d.findtext(".//rehearsal") == "B")
    assert b_dir.findtext("./offset") == "2"
    # B11 + B12 + B24: Beat-3 fermata added on P2 m.1's 2nd primary note (NOT grace note!),
    # and m.2 inherits exit divisions=2 so beat-3 fermata lands on P2 m.2's 2nd note!
    p2_m1_notes = p2_m1.findall("./note")
    assert p2_m1_notes[0].find("grace") is not None and p2_m1_notes[0].find("./notations/fermata") is None
    assert p2_m1_notes[1].find("./notations/fermata") is not None
    assert p2_m1_notes[2].find("./notations/fermata") is not None
    p2_m2_notes = p2_m2.findall("./note")
    assert p2_m2_notes[0].find("./notations/fermata") is None
    assert p2_m2_notes[1].find("./notations/fermata") is not None

    # B13: Conflicting second <time> in P2 m.1 MUST be removed so only 4/4 remains!
    p2_m1_times = [(t.findtext("beats"), t.findtext("beat-type")) for t in p2_m1.findall("./attributes/time")]
    assert p2_m1_times == [("4", "4")], p2_m1_times
    # B14 export preservation: Tour Archive / Part-Books / Stage Desk Kit MUST keep P2ONLY rehearsal!
    tz, _ = build_tour_archive_zip(xml)
    with zipfile.ZipFile(io.BytesIO(tz)) as zf:
        ob_tour = parse_musicxml(zf.read("parts/02_Oboe_1.musicxml"))
        assert ob_tour.findtext("./part/measure[@number='2']//rehearsal") == "P2ONLY"

    # Round-2 regressions (B10a/b/c, B11/B12 idempotency, B13a/b, B14c, B24 chord fermata & cue clock):
    r2_sync_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Oboe 1</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>3</divisions><time id="t-m1"><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><words>subito pp</words></direction-type></direction>
      <direction><direction-type><words>Allegro</words></direction-type><offset>0</offset><sound tempo="88" time-only="1"><offset>9</offset></sound></direction>
      <direction><direction-type><words>Piu mosso</words></direction-type><offset>1</offset><sound tempo="102" time-only="2"><offset>9</offset></sound></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type></note>
      <note><chord/><pitch><step>E</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><notations><fermata/></notations></note>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>3</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><!-- keep --><rehearsal>OLD</rehearsal></direction-type><offset sound="yes">1</offset><sound tempo="80"/></direction>
      <note><cue/><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    s1, _ = sync_structural_marks(r2_sync_xml)
    _assert_xsd(s1, "r2_sync_pass1")
    # Strict idempotency on 2nd sync (B11 + B12/B25): fermata count & tempo count MUST NOT grow!
    s2, _ = sync_structural_marks(s1)
    _assert_xsd(s2, "r2_sync_pass2")
    p2_s1 = parse_musicxml(s1).find("./part[@id='P2']/measure[@number='1']")
    p2_s2 = parse_musicxml(s2).find("./part[@id='P2']/measure[@number='1']")
    # B10c: "subito pp" MUST NOT be copied as a tempo word!
    assert not any("subito pp" in (w.text or "") for w in p2_s1.findall(".//words"))
    # B10a + B10b: Both time-only="1" (88) and time-only="2" (102) preserved at beat 4 (offset="3" in div=1)!
    s_map = {(s.get("tempo"), s.get("time-only")): s.findtext("offset") for s in p2_s1.findall(".//sound")}
    assert s_map[("88", "1")] == "3" and s_map[("102", "2")] == "3", s_map
    assert len(p2_s1.findall(".//sound")) == len(p2_s2.findall(".//sound"))
    assert len(p2_s1.findall(".//fermata")) == len(p2_s2.findall(".//fermata")) == 1


def test_partbooks_sync_attacca_parity_multirest_order_and_warnings() -> None:
    # Covers B14, B15 (even-page parity V.S. at bar 88 not 44/132 + swapped odd/even margins),
    # B17 (raw uncertain count = 1, not multiplied across parts), B26 (Rasch breaks multirest),
    # B27 (non attacca / GSCORE_UNCERTAIN:attacca do NOT trigger attacca), B30 (prep_warnings in summary).
    m1 = _make_two_part_score(
        p1_bar1_extra='<direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type></direction><direction placement="above"><direction-type><words>Allegro</words></direction-type><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:bar1</other-direction></direction-type></direction>',
        p1_bar2_extra='<direction placement="above"><direction-type><words>attacca subito</words></direction-type></direction>',
    )
    # Movement 2: 150 active bars in P1/P2 (attacca starts Mvt 2 on physical page 4 = even -> V.S. at bar 88!)
    bars_150_p1 = []
    bars_150_p2 = []
    for i in range(1, 151):
        a = '<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else ""
        r = '<direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>' if i == 1 else ""
        bars_150_p1.append(f'<measure number="{i}">{a}{r}<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>')
        bars_150_p2.append(f'<measure number="{i}">{a}<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>')
    m2 = (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        '<work><work-title>Symphony Test</work-title></work>'
        '<part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part>'
        '<score-part id="P2"><part-name>Oboe</part-name></score-part></part-list>'
        f'<part id="P1">{"".join(bars_150_p1)}</part><part id="P2">{"".join(bars_150_p2)}</part></score-partwise>'
    ).encode("utf-8")

    # Mvt 3: 5 bars checking B26 (P1 bar 3 "Rasch" synced BEFORE multirest consolidation breaks P2 bar 2..4 rest)
    # AND B27 (false-positive "non attacca" + GSCORE_UNCERTAIN:attacca do NOT trigger attacca!)
    bars_m3_p1 = []
    bars_m3_p2 = []
    for i in range(1, 6):
        a = '<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else ""
        extra = ""
        if i == 3:
            extra = '<direction><direction-type><words>Rasch</words></direction-type></direction>'
        elif i == 5:
            extra = '<direction><direction-type><words>non attacca</words></direction-type><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:5:attacca</other-direction></direction-type></direction>'
        bars_m3_p1.append(f'<measure number="{i}">{a}{extra}<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>')
        if i in (2, 3, 4):
            bars_m3_p2.append(f'<measure number="{i}"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>')
        else:
            bars_m3_p2.append(f'<measure number="{i}">{a}<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>')
    m3 = (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        '<work><work-title>Symphony Test</work-title></work>'
        '<part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part>'
        '<score-part id="P2"><part-name>Oboe</part-name></score-part></part-list>'
        f'<part id="P1">{"".join(bars_m3_p1)}</part><part id="P2">{"".join(bars_m3_p2)}</part></score-partwise>'
    ).encode("utf-8")

    z_bytes, rep = build_multimovement_partbooks_zip(
        [("01_Allegro.musicxml", m1), ("02_Finale.musicxml", m2), ("03_Coda.musicxml", m3)],
        continuous_rehearsals=True,
        impose_booklets=False,
    )
    assert rep["attacca_movements"] == [1], rep["attacca_movements"]  # B27: Mvt 3 NOT attacca!
    assert rep["unresolved_omr_uncertain_count"] == 2  # B17: 1 in m1 + 1 in m3 (NOT 4!)
    assert "存疑" in rep["summary_zh"] and "uncertain" in rep["summary_en"].lower()  # B30!

    with zipfile.ZipFile(io.BytesIO(z_bytes)) as zf:
        ob_m1 = parse_musicxml(zf.read("musicxml/02_Oboe_mvt01.musicxml"))
        ob_m2 = parse_musicxml(zf.read("musicxml/02_Oboe_mvt02.musicxml"))
        ob_m3 = parse_musicxml(zf.read("musicxml/02_Oboe_mvt03.musicxml"))
        assert ob_m1.findtext(".//rehearsal") == "A"
        assert ob_m2.findtext(".//rehearsal") == "B"
        # B26: P2 m.2..4 in Mvt 3 must NOT be consolidated into a 3-bar multiple-rest across synced "Rasch" in bar 3!
        assert ob_m3.find("./part/measure[@number='2']/attributes/measure-style/multiple-rest") is None
        assert any("Rasch" in (w.text or "") for w in ob_m3.findall("./part/measure[@number='3']//words"))
        # B15: Mvt 2 starts on physical page 4 (even): XML odd-page margin has left < right (binding on right!),
        # and V.S. lands on physical page 5 (bar 88), NOT page 4 (bar 44) or page 6 (bar 132)!
        odd_m = ob_m2.find("./defaults/page-layout/page-margins[@type='odd']")
        assert float(odd_m.findtext("right-margin")) > float(odd_m.findtext("left-margin"))
        vs_bars = [
            m.get("number")
            for m in ob_m2.findall("./part/measure")
            if any((w.text or "").strip().upper() == "V.S." for w in m.findall(".//words"))
        ]
        assert vs_bars == ["88"], vs_bars

    # B30: Single-part movement with add_cue_notes=True produces explicit prep_warnings visible in summary!
    single_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part></score-partwise>"""
    _, rep_single = build_multimovement_partbooks_zip([("01_Solo.musicxml", single_xml)], add_cue_notes=True, impose_booklets=False)
    assert len(rep_single["prep_warnings"]) == 1
    assert "警告" in rep_single["summary_zh"] and "Warnings" in rep_single["summary_en"]

    # Stage Desk Kit smoke check
    captured_xml: dict[str, bytes] = {}
    build_stage_desk_kit_zip(m1, part_pdf_renderer=lambda pid, xb: captured_xml.__setitem__(pid, xb) or None)
    assert parse_musicxml(captured_xml["P2"]).findtext(".//rehearsal") == "A"


def test_segment_aware_pitch_mode_and_keyless_brass_edge_cases() -> None:
    # Covers B02 (Bb->A->mid-bar Bb rejected), B03 (Concert D major Cl Bb->A without bar-2 <key> emits -1),
    # B04 (Picc +12 -> Fl 0 terminates <transpose>), B05 (keyless_brass=True zeroes +1 key before accidentals),
    # B06/B08 (backup voice accidental order + comment before pitch), B22 (chromatic=-7 in Concert F major NOT keyless;
    # auto-detected keyless Horn in Concert C major roundtrips 0->0->0), B29 (chromatic=0.5 same-mode idempotent).

    # 1. B02: Bb -> A -> mid-measure Bb MUST be rejected!
    mid_bar_back = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><attributes><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note><attributes><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note></measure>
  </part>
</score-partwise>"""
    with pytest.raises(ValueError, match="mid-score"):
        convert_score_pitch_mode(mid_bar_back, "concert")

    # 2. B03: Concert D major (+2) Clarinet Bb -> A where bar 2 has NO <key> emits written fifths=-1!
    concert_cl_switch = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><for-part><part-transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></part-transpose></for-part></attributes><note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><attributes><for-part><part-transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></part-transpose></for-part></attributes><note><pitch><step>F</step><alter>1</alter><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    tr_cl, _ = convert_score_pitch_mode(concert_cl_switch, "transposed")
    _assert_xsd(tr_cl, "b03_cl_switch_transposed")
    tr_rt = parse_musicxml(tr_cl)
    assert tr_rt.findtext("./part/measure[@number='1']/attributes/key/fifths") == "4"
    assert tr_rt.findtext("./part/measure[@number='2']/attributes/key/fifths") == "-1"

    # 3. B04: Piccolo (+12) -> Flute (0) terminates <transpose>, AND Piccolo (+12) -> Cl Bb (-2) uses uniform <for-part> (XSD valid!)
    picc_to_fl = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piccolo</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>1</octave-change></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><attributes><transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    picc_c, _ = convert_score_pitch_mode(picc_to_fl, "concert", preserve_octave_transposers=True)
    _assert_xsd(picc_c, "b04_picc_to_fl")
    m2_tr = parse_musicxml(picc_c).find("./part/measure[@number='2']/attributes/transpose")
    assert m2_tr is not None and m2_tr.findtext("chromatic") == "0" and m2_tr.find("octave-change") is None

    picc_to_clbb = picc_to_fl.replace(
        b"<transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose>",
        b"<transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>",
    )
    picc_cl_c, _ = convert_score_pitch_mode(picc_to_clbb, "concert", preserve_octave_transposers=True)
    _assert_xsd(picc_cl_c, "b04_picc_to_clbb_xsd")
    picc_cl_rt, _ = convert_score_pitch_mode(picc_cl_c, "transposed")
    _assert_xsd(picc_cl_rt, "b04_picc_to_clbb_rt")
    assert parse_musicxml(picc_cl_rt).findtext("./part/measure[@number='1']/note/pitch/octave") == "5"

    # B05b: C Trumpet (chrom==0) with keyless_brass=True zeroes key & emits sharp accidental!
    c_tpt = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Trumpet in C</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths><key-octave number="1">5</key-octave></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
<note><pitch><step>F</step><alter>1</alter><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part></score-partwise>"""
    c_tpt_c, _ = convert_score_pitch_mode(c_tpt, "concert", keyless_brass=True)
    _assert_xsd(c_tpt_c, "b05a_b05b_c_tpt")
    assert parse_musicxml(c_tpt_c).findtext("./part/measure[1]/attributes/key/fifths") == "0"
    assert parse_musicxml(c_tpt_c).findtext("./part/measure[1]/note/accidental") == "sharp"

    # 4. B05 + B06 + B08: keyless_brass=True zeroes existing +1 key on F Horn, computes natural on F4,
    # handles multi-voice <backup> accidental chronology (V2 G#4@beat1 before V1 G4@beat2), and skips XML comments!
    kl_backup_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Horn in F</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes>
      <note><!-- comment before pitch --><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>D</step><alter>1</alter><octave>5</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    kl_c, _ = convert_score_pitch_mode(kl_backup_xml, "concert", keyless_brass=True)
    _assert_xsd(kl_c, "b05_b06_b08_kl_backup")
    kl_rt = parse_musicxml(kl_c)
    assert kl_rt.findtext("./part/measure[1]/attributes/key/fifths") == "0"
    # V2 beat-1 written D#5 -> concert G#4 gets sharp; V1 beat-2 written D5 -> concert G4 gets natural (cancelling V2 beat-1 G#4)!
    notes_kl = kl_rt.findall("./part/measure[1]/note")
    assert notes_kl[2].findtext("accidental") == "sharp"
    assert notes_kl[1].findtext("accidental") == "natural"

    # 5. B22: Concert F major (-1), F Horn with chromatic=-7 (omitted diatonic) is NOT keyless -> concert key=-1!
    f_maj_horn = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part><score-part id="P2"><part-name>Horn in F</part-name></score-part></part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>-1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    f_c, _ = convert_score_pitch_mode(f_maj_horn, "concert")
    assert parse_musicxml(f_c).findtext("./part[@id='P2']/measure[1]/attributes/key/fifths") == "-1"

    # B22 roundtrip: Auto-detected keyless Horn in Concert C major (0 -> 0 -> 0 with default keyless_brass=False!)
    c_maj_kl = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part><score-part id="P2"><part-name>Horn in F</part-name></score-part></part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    c_kl_conc, _ = convert_score_pitch_mode(c_maj_kl, "concert")
    _assert_xsd(c_kl_conc, "b22_c_maj_kl_conc")
    assert parse_musicxml(c_kl_conc).findtext("./part[@id='P2']/measure[1]/attributes/key/fifths") == "0"
    c_kl_rt, _ = convert_score_pitch_mode(c_kl_conc, "transposed")
    _assert_xsd(c_kl_rt, "b22_c_maj_kl_rt")
    assert parse_musicxml(c_kl_rt).findtext("./part[@id='P2']/measure[1]/attributes/key/fifths") == "0"

    # 6. B29: Legal chromatic=0.5 requesting same mode MUST return idempotently without raising!
    micro_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><chromatic>0.5</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part></score-partwise>"""
    _, m_meta = convert_score_pitch_mode(micro_xml, "transposed")
    assert m_meta["already_in_mode"] is True


def test_substitute_instrument_crooks_accidentals_octave_guard_and_part_clef() -> None:
    for k in ("horn_d", "horn_e", "horn_g", "horn_bb_basso", "trumpet_f", "trumpet_e", "trumpet_a", "clarinet_c", "bass_clarinet_bb"):
        assert k in INSTRUMENT_SPECS

    # T03: Keyless Horn in F written C5 (sounds F4) -> Horn in D written Eb5 with explicit <accidental>flat</accidental>!
    horn_f_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Horn in F</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>
        <transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose>
      </attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    horn_d_b, _ = substitute_transposing_instrument(horn_f_xml, "P1", "horn_d")
    _assert_xsd(horn_d_b, "horn_f_to_d_flat")
    hd_root = parse_musicxml(horn_d_b)
    assert hd_root.findtext("./part/measure[1]/attributes/key/fifths") == "0"
    assert hd_root.findtext("./part/measure[1]/note/pitch/step") == "E"
    assert hd_root.findtext("./part/measure[1]/note/pitch/alter") == "-1"
    assert hd_root.findtext("./part/measure[1]/note/pitch/octave") == "5"  # T03: exact octave guard!
    assert hd_root.findtext("./part/measure[1]/note/accidental") == "flat"

    # B19: Octave overflow (B8 -> Bass Clarinet C#10) MUST raise ValueError rather than emit invalid octave 10!
    hi_b8_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
<note><pitch><step>B</step><octave>8</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part></score-partwise>"""
    with pytest.raises(ValueError, match="octave"):
        substitute_transposing_instrument(hi_b8_xml, "P1", "bass_clarinet_bb")

    # B23: Concert-score Bass Clarinet F4 with <for-part><part-clef>G2</part-clef> preserves part-clef!
    bcl_conc = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Bass Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef>
    <for-part><part-clef><sign>G</sign><line>2</line></part-clef><part-transpose><diatonic>-1</diatonic><chromatic>-2</chromatic><octave-change>-1</octave-change></part-transpose></for-part>
  </attributes><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    sub_bcl, _ = substitute_transposing_instrument(bcl_conc, "P1", "bass_clarinet_bb")
    _assert_xsd(sub_bcl, "b23_bcl_part_clef")
    assert parse_musicxml(sub_bcl).findtext("./part/measure[1]/attributes/for-part/part-clef/sign") == "G"
    tr_bcl, _ = convert_score_pitch_mode(sub_bcl, "transposed")
    _assert_xsd(tr_bcl, "b23_bcl_transposed")
    assert parse_musicxml(tr_bcl).findtext("./part/measure[1]/attributes/clef/sign") == "G"


def test_percussion_cue_notes_clef_order_line3_restore_strip_and_target_key() -> None:
    # Covers B07 (clef before <staff-details>), B20 (cue bar already has percussion line-3 clef -> G2 ->
    # entrance restores line-3 -> strip_cue_notes restores line-3 and removes generated restore clef),
    # B21 (percussion target has +1 key signature -> donor F4 natural gets <accidental>natural</accidental>!).
    bars_p1 = []
    bars_p2 = []
    for i in range(1, 6):
        a1 = '<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else ""
        if i == 1:
            a2 = '<attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>percussion</sign><line>3</line></clef></attributes>'
        elif i == 4:
            a2 = '<attributes><clef><sign>percussion</sign><line>3</line></clef><staff-details><staff-lines>5</staff-lines></staff-details></attributes>'
        elif i == 5:
            a2 = '<attributes><staff-details><staff-lines>5</staff-lines></staff-details></attributes>'
        else:
            a2 = ""
        bars_p1.append(
            f'<measure number="{i}">{a1}<note><pitch><step>F</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>'
        )
        if i < 5:
            bars_p2.append(f'<measure number="{i}">{a2}<note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>')
        else:
            bars_p2.append(f'<measure number="{i}">{a2}<note><unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched><duration>4</duration><voice>1</voice><type>whole</type></note></measure>')
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Violin I</part-name></score-part>'
        '<score-part id="P2"><part-name>Cymbals</part-name></score-part></part-list>'
        f'<part id="P1">{"".join(bars_p1)}</part><part id="P2">{"".join(bars_p2)}</part></score-partwise>'
    ).encode("utf-8")
    out, meta = generate_cue_notes(xml, min_rest_bars=4, cue_bars=1, include_unpitched_targets=True)
    _assert_xsd(out, "percussion_cue_b07_b20_b21")
    assert meta["cues_inserted_count"] == 1
    root = parse_musicxml(out)
    m4 = root.find("./part[@id='P2']/measure[@number='4']")
    m5 = root.find("./part[@id='P2']/measure[@number='5']")
    assert m4.findtext("./attributes/clef/sign") == "G"
    assert m4.findtext("./note[cue]/accidental") == "natural"  # B21: F natural in +1 key!
    assert m5.findtext("./attributes/clef/sign") == "percussion"
    assert m5.findtext("./attributes/clef/line") == "3"  # B20: exact line 3 restored!

    # Strip cues -> m4 restores percussion line-3 clef and m5 removes generated restore clef!
    stripped, _ = strip_cue_notes(out)
    _assert_xsd(stripped, "percussion_cue_stripped")
    sroot = parse_musicxml(stripped)
    assert sroot.findtext("./part[@id='P2']/measure[@number='4']/attributes/clef/sign") == "percussion"
    assert sroot.findtext("./part[@id='P2']/measure[@number='4']/attributes/clef/line") == "3"
    assert sroot.find("./part[@id='P2']/measure[@number='5']/attributes/clef") is None


def test_omr_uncertain_gate_stage_ready_baseline_strip_sound_and_native_checks() -> None:
    # T01: Start from a verified STAGE_READY score (NOT a WARNING score!), then verify 1 marker -> WARNING, 3 -> BLOCKED!
    base_raw = _make_two_part_score()
    stage_ready_xml, _ = auto_prepare_orchestral_score(base_raw, add_cues=False)
    rep0 = audit_preconcert_readiness(stage_ready_xml)
    assert rep0["grade"] == "STAGE_READY", rep0

    # Inject 1 uncertain marker WITH explicit offset sound="yes" + sound tempo=101 + listening + XML comment (B16)
    rt1 = parse_musicxml(stage_ready_xml)
    m1 = rt1.find("./part[@id='P1']/measure[@number='1']")
    m1_p2 = rt1.find("./part[@id='P2']/measure[@number='1']")
    d1 = etree.fromstring(
        '<direction><direction-type><!-- keep clean --><other-direction>GSCORE_UNCERTAIN:V=1:1:smudge</other-direction></direction-type><offset sound="yes">1</offset><sound tempo="101"/><listening><sync type="tempo"/></listening></direction>'
    )
    m1.insert(1, d1)
    m1_p2.insert(1, etree.fromstring('<sound tempo="101"><offset>1</offset></sound>'))
    xml_1 = etree.tostring(rt1, xml_declaration=True, encoding="UTF-8")
    rep1 = audit_preconcert_readiness(xml_1)
    assert rep1["unresolved_omr_uncertain_count"] == 1
    assert rep1["grade"] == "WARNING"
    assert any(p["key"] == "omr_uncertain_review" and p["status"] == "WARN" for p in rep1["pillars"])

    # B16: Stripping preserves sound tempo=101 + offset=1 + <listening>, and default offset@sound="no" is NOT attached to <sound>!
    cleaned, sm = strip_omr_uncertain_markers(xml_1)
    _assert_xsd(cleaned, "b16_strip_preserve_sound")
    assert sm["removed_uncertain_markers"] == 1
    cl_rt = parse_musicxml(cleaned)
    hoisted_snd = cl_rt.find("./part[@id='P1']/measure[@number='1']/sound[@tempo='101']")
    assert hoisted_snd is not None and hoisted_snd.findtext("offset") == "1"
    assert cl_rt.find("./part[@id='P1']/measure[@number='1']/listening") is not None
    assert audit_preconcert_readiness(cleaned)["grade"] == "STAGE_READY"

    # Inject 3 uncertain markers -> MUST escalate to BLOCKED!
    for idx in range(2, 4):
        m1.insert(1, etree.fromstring(f'<direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:{idx}:blur</other-direction></direction-type></direction>'))
    xml_3 = etree.tostring(rt1, xml_declaration=True, encoding="UTF-8")
    rep3 = audit_preconcert_readiness(xml_3)
    assert rep3["unresolved_omr_uncertain_count"] == 3
    assert rep3["grade"] == "BLOCKED"

    # B18a/b/c: 3 distinct native checks on the SAME bar count as 3 (BLOCKED), auto-prepare preserves them,
    # and malformed omr_uncertain_json / part_index=null returns HTTP 400 (never 500 or silent STAGE_READY)!
    same_bar_checks = [
        {"part_index": 0, "bar": 1, "voice": "1", "kind": "pitch", "detail": "a"},
        {"part_index": 0, "bar": 1, "voice": "1", "kind": "rhythm", "detail": "b"},
        {"part_index": 0, "bar": 1, "voice": "2", "kind": "accidental", "detail": "c"},
    ]
    rep_native = audit_preconcert_readiness(stage_ready_xml, extra_omr_uncertain=same_bar_checks)
    assert rep_native["unresolved_omr_uncertain_count"] == 3 and rep_native["grade"] == "BLOCKED"
    _, prep_meta = auto_prepare_orchestral_score(stage_ready_xml, add_cues=False, extra_omr_uncertain=same_bar_checks)
    assert prep_meta["after_grade"] == "BLOCKED" and prep_meta["readiness_after"]["unresolved_omr_uncertain_count"] == 3

    from fastapi.testclient import TestClient
    from symscore.web.app import app

    client = TestClient(app)
    r_api = client.post(
        "/api/score/preconcert-readiness",
        files={"file": ("live.musicxml", stage_ready_xml, "application/xml")},
        data={
            "roster_preset": "classical_12_10_8_8_6",
            "order_preset": "philharmonic_full",
            "paper_preset": "b4",
            "omr_uncertain_json": json.dumps(same_bar_checks),
        },
    )
    assert r_api.status_code == 200, r_api.text
    assert r_api.json()["unresolved_omr_uncertain_count"] == 3 and r_api.json()["grade"] == "BLOCKED"
    r_bad_obj = client.post(
        "/api/score/preconcert-readiness",
        files={"file": ("live.musicxml", stage_ready_xml, "application/xml")},
        data={"omr_uncertain_json": '{"not": "a_list"}'},
    )
    assert r_bad_obj.status_code == 400
    r_bad_pi = client.post(
        "/api/score/preconcert-readiness",
        files={"file": ("live.musicxml", stage_ready_xml, "application/xml")},
        data={"omr_uncertain_json": '[{"part_index": null, "bar": 1}]'},
    )
    assert r_bad_pi.status_code == 400


def test_qml_and_cpp_beta7_wiring_b01_b18_b28_b30() -> None:
    import re
    import shutil
    import subprocess

    repo = Path(__file__).resolve().parents[1]
    qml_dir = repo / "native_studio" / "qml"
    cpp_dir = repo / "native_studio" / "cpp"

    lib_qml = (qml_dir / "GracefulMelodyMode2LibrarianPanel.qml").read_text(encoding="utf-8")
    omr_qml = (qml_dir / "GracefulMelodyOmrComparePane.qml").read_text(encoding="utf-8")
    cpp_lib = (cpp_dir / "gracefulmelodycontroller_librarian.cpp").read_text(encoding="utf-8")
    host_qml = (qml_dir / "GracefulMelodyCentralHost.qml").read_text(encoding="utf-8")

    def _extract_braced_block(src: str, anchor_pos: int) -> str:
        open_i = src.index("{", anchor_pos)
        depth = 0
        for idx in range(open_i, len(src)):
            if src[idx] == "{":
                depth += 1
            elif src[idx] == "}":
                depth -= 1
                if depth == 0:
                    return src[open_i : idx + 1]
        raise AssertionError("Unbalanced braces in QML source")

    # B01 + T02 + B9-18b: Extract & execute the REAL runBatchQueueBtn onClicked JS + production helper functions!
    btn_pos = lib_qml.index('objectName: "runBatchQueueBtn"')
    on_click_pos = lib_qml.index("onClicked:", btn_pos)
    handler_js = _extract_braced_block(lib_qml, on_click_pos)[1:-1]

    def _extract_js_fn(src: str, name: str) -> str:
        p = src.index(f"function {name}(")
        return src[p : src.index("{", p)] + _extract_braced_block(src, p)

    is_brass_js = _extract_js_fn(lib_qml, "isBrassCrook")
    norm_lbl_js = _extract_js_fn(lib_qml, "normPartLabel")
    quick_sel_js = _extract_js_fn(lib_qml, "quickPartSelector")
    entry_bar_pos_js = _extract_js_fn(omr_qml, "entryBarPos")

    node_exe = shutil.which("node")
    assert node_exe is not None, "T02: Node.js runtime required to execute QML JS wiring tests (never silently skip!)"
    js_harness = f"""
{is_brass_js}
{norm_lbl_js}
{quick_sel_js}
function runCase(partsList, subPartIndex) {{
  let captured = null;
  globalThis.mode2Root = {{
    isBrassCrook,
    normPartLabel,
    quickPartSelector,
    studio: {{
      batchFiles: ["01.musicxml"],
      batchTask: "substitute_instrument",
      scoreOrderPreset: "philharmonic_full",
      layoutPreset: "b4",
      subTargetInst: "horn_d",
      subPartIndex: subPartIndex,
      batchPartId: "",
      batchReferencePath: "",
      pitchModeKeylessBrass: false,
      subPreserveKeylessBrass: false,
      pageTurnStartOnVerso: false,
      controller: {{
        partsList: partsList,
        runBatchProcessQueue: function(files, task, preset, inst, pid, ref, kb, subKb, startPage) {{
          captured = {{ files, task, preset, inst, pid, ref, kb, subKb, startPage }};
        }}
      }}
    }}
  }};
  (function() {{
  {handler_js}
  }})();
  return captured;
}}
const capturedUnique = runCase([
  {{ partId: "P1", name: "Violin I" }},
  {{ partId: "P2", name: "Horn in F" }},
], 1);
const capturedDup = runCase([
  {{ partId: "P1", name: "Horn in F" }},
  {{ partId: "P2", name: "Horn in F" }},
], 1);
const capturedCollide = runCase([
  {{ partId: "P1", name: "P2" }},
  {{ partId: "P2", name: "Horn in F" }},
], 0);
const omrComparePane = {{ studio: {{ controller: {{ measureCount: 4 }} }} }};
{entry_bar_pos_js}
const legacyPickup = [{{ measure: "0" }}, {{ measure: "1" }}, {{ measure: "2" }}];
const mapped = legacyPickup.map((e, i) => entryBarPos(e, i, legacyPickup));
const legacyRepeated = [{{ measure: "1" }}, {{ measure: "2" }}, {{ measure: "1" }}, {{ measure: "2" }}];
const mappedRep = legacyRepeated.map((e, i) => entryBarPos(e, i, legacyRepeated));
const modern = [{{ measure: "0", bar_position: 1 }}, {{ measure: "1", bar_position: 2 }}];
const mappedModern = modern.map((e, i) => entryBarPos(e, i, modern));
console.log(JSON.stringify({{ capturedUnique, capturedDup, capturedCollide, mapped, mappedRep, mappedModern }}));
"""
    res = subprocess.run([node_exe, "-e", js_harness], capture_output=True, text=True, check=True)
    out = json.loads(res.stdout)
    # B01 + T02 + B9-03a/B9-18b: Explicit name:/id:;name= selector prevents cross-file ID-vs-name hijacking!
    assert out["capturedUnique"]["pid"] == "name:Horn in F", out
    assert out["capturedDup"]["pid"] == "id:P2;name=Horn in F", out
    assert out["capturedCollide"]["pid"] == "id:P1;name=P2", out
    # B28: Legacy pickup [0, 1, 2] -> [1, 2, 3], AND full legacy repeated [1, 2, 1, 2] -> [1, 2, 3, 4]!
    assert out["mapped"] == [1, 2, 3], out
    assert out["mappedRep"] == [1, 2, 3, 4], out
    assert out["mappedModern"] == [1, 2], out

    # B30: Part-Book UI banner surfaces prep_warnings and unresolved_omr_uncertain_count!
    assert "pbRep.prep_warnings" in lib_qml
    assert "pbRep.unresolved_omr_uncertain_count" in lib_qml

    # B28: Heatmap detailEntry matches activePos via entryBarPos rather than raw array index!
    assert "entryBarPos(list[i], i, list) === activePos" in omr_qml

    # B18: C++ readiness calls forward m_scanChecks as omr_uncertain_json!
    assert "omr_uncertain_json" in cpp_lib and "m_scanChecks" in cpp_lib

    assert "property bool partbookEngravePdf: true" in host_qml


def test_round3_structural_invariants_b02_to_b27() -> None:
    """Round-3 structural regressions across pitch-mode, substitution, sync, cues, rehearsals, and OMR checks."""
    # 1. B02 + B03: 2nd leading <attributes> at onset 0 accepted AND 2-staff switch emits per-staff <key number="s">!
    two_staff_switch = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key number="1"><fifths>2</fifths></key><key number="2"><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
      <attributes><for-part number="1"><part-transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></part-transpose></for-part><for-part number="2"><part-transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></part-transpose></for-part></attributes>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
    </measure>
    <measure number="2">
      <attributes><for-part number="1"><part-transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></part-transpose></for-part><for-part number="2"><part-transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></part-transpose></for-part></attributes>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
    </measure>
  </part>
</score-partwise>"""
    ts_tr, _ = convert_score_pitch_mode(two_staff_switch, "transposed")
    _assert_xsd(ts_tr, "r3_b02_b03_two_staff_switch")
    m2_keys = {k.get("number"): k.findtext("fifths") for k in parse_musicxml(ts_tr).findall("./part/measure[@number='2']/attributes/key")}
    assert m2_keys == {"1": "-1", "2": "-3"}, m2_keys

    # 2. B04 (0 -> -2 roundtrip) + B05b (explicit <transpose>0</transpose> keyless C Trumpet) + B06 (mid-bar key + backup)
    fl_to_cl = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><attributes><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    fl_c, _ = convert_score_pitch_mode(fl_to_cl, "concert")
    _assert_xsd(fl_c, "r3_b04_0_to_m2_conc")
    assert parse_musicxml(fl_c).findtext("./part/measure[@number='1']/attributes/for-part/part-transpose/chromatic") == "0"
    fl_rt, _ = convert_score_pitch_mode(fl_c, "transposed")
    _assert_xsd(fl_rt, "r3_b04_0_to_m2_rt")
    assert parse_musicxml(fl_rt).findtext("./part/measure[@number='1']/note/pitch/step") == "C"
    assert parse_musicxml(fl_rt).findtext("./part/measure[@number='2']/note/pitch/step") == "D"

    c_tpt_expl = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Trumpet in C</part-name></score-part></part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose></attributes>
    <note><pitch><step>F</step><alter>1</alter><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    <attributes><key><fifths>2</fifths></key></attributes>
    <note><pitch><step>C</step><alter>1</alter><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    <backup><duration>4</duration></backup>
    <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    ct_c, _ = convert_score_pitch_mode(c_tpt_expl, "concert", keyless_brass=True)
    _assert_xsd(ct_c, "r3_b05b_b06_c_tpt_explicit_zero")
    ct_rt = parse_musicxml(ct_c)
    assert all(k.findtext("fifths") == "0" for k in ct_rt.findall(".//key"))
    ct_notes = ct_rt.findall("./part/measure[1]/note")
    assert ct_notes[0].findtext("accidental") == "sharp"
    assert ct_notes[1].findtext("accidental") == "sharp"
    assert ct_notes[2].findtext("accidental") is None  # V2 onset 0 C5 precedes V1 onset 2 C#5!

    # 3. B22-SUB (Concert F major Horn in F -> Horn in Eb gets fifths=+2) + B23 (2-staff partial <part-clef>)
    f_maj_sub = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part><score-part id="P2"><part-name>Horn in F</part-name></score-part></part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>-1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    sub_eb, _ = substitute_transposing_instrument(f_maj_sub, "P2", "horn_eb")
    _assert_xsd(sub_eb, "r3_b22_sub_horn_eb")
    assert parse_musicxml(sub_eb).findtext("./part[@id='P2']/measure[1]/attributes/key/fifths") == "2"

    b23_2staff = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Bass Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves><clef number="1"><sign>F</sign><line>4</line></clef><clef number="2"><sign>F</sign><line>4</line></clef>
    <for-part number="1"><part-clef><sign>G</sign><line>2</line></part-clef><part-transpose><diatonic>-1</diatonic><chromatic>-2</chromatic><octave-change>-1</octave-change></part-transpose></for-part>
    <for-part number="2"><part-transpose><diatonic>-1</diatonic><chromatic>-2</chromatic><octave-change>-1</octave-change></part-transpose></for-part>
  </attributes>
  <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
  <backup><duration>4</duration></backup>
  <note><pitch><step>G</step><octave>2</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
  </measure></part>
</score-partwise>"""
    sub_2st, _ = substitute_transposing_instrument(b23_2staff, "P1", "clarinet_a")
    _assert_xsd(sub_2st, "r3_b23_2staff_partial_part_clef")
    fps = {fp.get("number"): fp for fp in parse_musicxml(sub_2st).findall("./part/measure[1]/attributes/for-part")}
    assert set(fps.keys()) == {"1", "2"} and fps["1"].findtext("part-clef/sign") == "G" and fps["2"].find("part-clef") is None

    # 4. B10a/B12 (mid-bar div 1->2 sound offset) + B10c/B26/B27 (split <words> "non troppo"+"allegro" & "segue"+"subito")
    #    + B11/B24 (chord fermata idempotency) + B13a (mid-bar 3/4@2 idempotency) + B14b (header-only rehearsal insert)
    #    + B14c/B16 (<listening> inherits offset) + B26 (part-only barline repeat preserved on export)
    r3_sync = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Oboe 1</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><words>non troppo </words><words>allegro</words></direction-type></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <note><chord/><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><notations><fermata/></notations></note>
      <attributes><divisions>2</divisions><time><beats>2</beats><beat-type>2</beat-type></time></attributes>
      <direction><direction-type><words>segue </words><words>subito</words></direction-type><offset sound="yes">2</offset><sound tempo="120"/><listening><sync type="tempo"/></listening></direction>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <direction><direction-type><rehearsal>X</rehearsal></direction-type></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <direction><direction-type><rehearsal>X</rehearsal></direction-type></direction>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <note><chord/><pitch><step>G</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><notations><fermata/></notations></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>
    </measure>
    <measure number="2">
      <direction><direction-type><rehearsal>P2HDR</rehearsal></direction-type></direction>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    r3_s1, _ = sync_structural_marks(r3_sync)
    _assert_xsd(r3_s1, "r3_sync_pass1")
    r3_s2, _ = sync_structural_marks(r3_s1)
    _assert_xsd(r3_s2, "r3_sync_pass2")
    p2m1_1 = parse_musicxml(r3_s1).find("./part[@id='P2']/measure[@number='1']")
    p2m1_2 = parse_musicxml(r3_s2).find("./part[@id='P2']/measure[@number='1']")
    # B10c/B27: Whole split phrases copied intact!
    w_joined = [" ".join((w.text or "").strip() for w in d.findall("./direction-type/words")) for d in p2m1_1.findall("./direction")]
    assert any("non troppo" in s and "allegro" in s for s in w_joined), w_joined
    assert any("segue" in s and "subito" in s for s in w_joined), w_joined
    # B10a/B12: tempo=120 at onset 2 + 2/2 = 3 quarter beats -> offset=3 in P2 div=1!
    snd120 = next(s for s in p2m1_1.findall(".//sound") if s.get("tempo") == "120")
    assert snd120.findtext("offset") == "3" or (snd120.getparent().tag == "direction" and snd120.getparent().findtext("offset") == "3")
    # B11/B24 + B13a idempotency: fermata count == 1 (chord fermata already present!), <time> count == 2 (4/4 + 3/4@2)!
    assert len(p2m1_1.findall(".//fermata")) == len(p2m1_2.findall(".//fermata")) == 1
    assert len(p2m1_1.findall("./attributes/time")) == len(p2m1_2.findall("./attributes/time")) == 2
    assert len(p2m1_1.findall("./direction")) == len(p2m1_2.findall("./direction"))
    # B14a + B26: Continuous rehearsals remaps duplicate X@0 and X@2 cleanly (A, B) AND preserves P2 repeat barline!
    tz3, _ = build_tour_archive_zip(r3_sync)
    with zipfile.ZipFile(io.BytesIO(tz3)) as zf:
        ob_t3 = parse_musicxml(zf.read("parts/02_Oboe_1.musicxml"))
        assert ob_t3.find("./part/measure[@number='1']/barline[@location='right']/repeat[@direction='backward']") is not None
        assert any((r.text or "") == "P2HDR" for r in ob_t3.findall("./part/measure[@number='2']//rehearsal"))
    pb3, _ = build_multimovement_partbooks_zip([("01_M1.musicxml", r3_sync)], continuous_rehearsals=True, impose_booklets=False)
    with zipfile.ZipFile(io.BytesIO(pb3)) as zf:
        fl_pb = parse_musicxml(zf.read("musicxml/01_Flute_1_mvt01.musicxml"))
        assert [r.text for r in fl_pb.findall("./part/measure[@number='2']//rehearsal")] == ["A", "B"]

    # 5. B14c/B16: strip_omr_uncertain_markers hoists <listening> WITH inherited <offset> when offset@sound="yes"!
    lst_xml = _make_two_part_score(
        p1_bar1_extra='<direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:blur</other-direction></direction-type><offset sound="yes">2</offset><listening><sync type="tempo"/></listening></direction>'
    )
    lst_cl, _ = strip_omr_uncertain_markers(lst_xml)
    _assert_xsd(lst_cl, "r3_b16_listening_offset")
    assert parse_musicxml(lst_cl).findtext("./part[@id='P1']/measure[@number='1']/listening/offset") == "2"

    # 6. B18a: Pickup measure="0" with 2 XML markers + matching 2 native checks deduplicates to 2 (NOT 4)!
    pickup_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1"><measure number="0">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:0:a</other-direction></direction-type></direction>
    <direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:0:b</other-direction></direction-type></direction>
    <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    rep_pk = audit_preconcert_readiness(
        pickup_xml,
        extra_omr_uncertain=[
            {"part_index": 0, "bar": 1, "voice": "1", "detail": "a"},
            {"part_index": 0, "bar": 1, "voice": "1", "detail": "b"},
        ],
    )
    assert rep_pk["unresolved_omr_uncertain_count"] == 2, rep_pk

    # 7. B20b/c: 2-bar percussion cue where 2nd cue bar is empty donor rest STILL restores percussion clef on entrance & cleans up on strip!
    bars1, bars2 = [], []
    for i in range(1, 7):
        a1 = '<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else ""
        a2 = '<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>percussion</sign><line>3</line></clef></attributes>' if i == 1 else ""
        if i == 5:
            bars1.append(f'<measure number="{i}"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>')
        else:
            bars1.append(f'<measure number="{i}">{a1}<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>')
        if i < 6:
            bars2.append(f'<measure number="{i}">{a2}<note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>')
        else:
            bars2.append(f'<measure number="{i}"><note><unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched><duration>4</duration><voice>1</voice><type>whole</type></note></measure>')
    cue_empty_tail = (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Violin I</part-name></score-part>'
        '<score-part id="P2"><part-name>Snare Drum</part-name></score-part></part-list>'
        f'<part id="P1">{"".join(bars1)}</part><part id="P2">{"".join(bars2)}</part></score-partwise>'
    ).encode("utf-8")
    c_out, _ = generate_cue_notes(cue_empty_tail, min_rest_bars=4, cue_bars=2, include_unpitched_targets=True)
    _assert_xsd(c_out, "r3_b20bc_empty_tail_cue")
    c_rt = parse_musicxml(c_out)
    assert c_rt.findtext("./part[@id='P2']/measure[@number='4']/attributes/clef/sign") == "G"
    assert c_rt.findtext("./part[@id='P2']/measure[@number='6']/attributes/clef/sign") == "percussion"
    assert c_rt.findtext("./part[@id='P2']/measure[@number='6']/attributes/clef/line") == "3"
    c_str, _ = strip_cue_notes(c_out)
    _assert_xsd(c_str, "r3_b20bc_empty_tail_strip")
    cs_rt = parse_musicxml(c_str)
    assert cs_rt.find("./part[@id='P2']/measure[@number='4']/attributes/clef") is None
    assert cs_rt.find("./part[@id='P2']/measure[@number='6']/attributes/clef") is None


def test_round4_codex_counterexamples_b02_to_b26() -> None:
    """Exact counterexample regression tests for all 14 Codex Round-4 P1 findings."""
    # 1. B02: Single-segment 2nd leading <attributes> holding <for-part> MUST transpose D5->E5 and strip <for-part>!
    single_2nd_attr = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <attributes><for-part><part-transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></part-transpose></for-part></attributes>
    <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    s2_tr, _ = convert_score_pitch_mode(single_2nd_attr, "transposed")
    _assert_xsd(s2_tr, "r4_b02_single_2nd_attr")
    s2_rt = parse_musicxml(s2_tr)
    assert s2_rt.findtext("./part/measure[1]/note/pitch/step") == "E"
    assert s2_rt.findtext("./part/measure[1]/attributes/transpose/chromatic") == "-2"
    assert s2_rt.find(".//for-part") is None

    # 2. B03: Mid-bar key change followed by <backup> + Voice-2 onset-0 key MUST inherit later-beat key into bar 2!
    backup_key_switch = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><for-part><part-transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></part-transpose></for-part></attributes>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <attributes><key><fifths>2</fifths></key></attributes>
      <note><pitch><step>A</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <backup><duration>4</duration></backup>
      <attributes><key><fifths>1</fifths></key></attributes>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <attributes><for-part><part-transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></part-transpose></for-part></attributes>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    bk_tr, _ = convert_score_pitch_mode(backup_key_switch, "transposed")
    _assert_xsd(bk_tr, "r4_b03_backup_key_switch")
    assert parse_musicxml(bk_tr).findtext("./part/measure[@number='2']/attributes/key/fifths") == "-1"

    # 3. B04: Piccolo part 0 -> +12 MUST preserve explicit bar-1 zero <transpose> so roundtrip keeps bar-1 C5 at octave 5!
    picc_0_12 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piccolo</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><attributes><transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>1</octave-change></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    p012_c, _ = convert_score_pitch_mode(picc_0_12, "concert", preserve_octave_transposers=True)
    _assert_xsd(p012_c, "r4_b04_0_to_12_conc")
    assert parse_musicxml(p012_c).findtext("./part/measure[@number='1']/attributes/transpose/chromatic") == "0"
    p012_rt, _ = convert_score_pitch_mode(p012_c, "transposed")
    _assert_xsd(p012_rt, "r4_b04_0_to_12_rt")
    assert parse_musicxml(p012_rt).findtext("./part/measure[@number='1']/note/pitch/octave") == "5"

    # 4. B22: Non-traditional <key><key-step>/<key-alter> on Horn MUST NOT be wiped by empty all_f auto-detection!
    nontrad_horn = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part><score-part id="P2"><part-name>Horn in F</part-name></score-part></part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><key><key-step>F</key-step><key-alter>1</key-alter></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    nt_c, _ = convert_score_pitch_mode(nontrad_horn, "concert")
    _assert_xsd(nt_c, "r4_b22_nontrad_horn")
    assert parse_musicxml(nt_c).findtext("./part[@id='P2']/measure[1]/attributes/key/key-step") == "F"

    # 5. B22-SUB (transposing-only reference Clarinet in Bb -> Concert F major -> Horn F to Eb gets fifths=+2)
    #    + B23 (2nd leading <attributes> old <for-part> stripped when substituting Bass Clarinet -> C Clarinet!)
    tr_only_ref = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part><score-part id="P2"><part-name>Horn in F</part-name></score-part></part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    sub_tr_ref, _ = substitute_transposing_instrument(tr_only_ref, "P2", "horn_eb")
    _assert_xsd(sub_tr_ref, "r4_b22_sub_tr_ref")
    assert parse_musicxml(sub_tr_ref).findtext("./part[@id='P2']/measure[1]/attributes/key/fifths") == "2"

    b23_2nd = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Bass Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
    <attributes><for-part><part-transpose><diatonic>-1</diatonic><chromatic>-2</chromatic><octave-change>-1</octave-change></part-transpose></for-part></attributes>
    <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    sub_ccl, _ = substitute_transposing_instrument(b23_2nd, "P1", "clarinet_c")
    _assert_xsd(sub_ccl, "r4_b23_strip_2nd_for_part")
    assert parse_musicxml(sub_ccl).find(".//for-part") is None

    # 6. B10a/B12 (split opening divisions separated by direction) + B13a (V1 whole note + V2 backup@beat2)
    #    + B13a-OPEN (target has only mid-bar clef <attributes>) + B26 (repeat + fermata XSD order & id-insensitive)
    #    + B26-MID (location="middle" barline inserted at beat 2, NOT end of bar!)
    r4_sync = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Oboe 1</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><words>Allegro</words></direction-type><offset>2</offset></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <attributes><time><beats>2</beats><beat-type>2</beat-type></time></attributes>
      <barline location="middle"><bar-style>dashed</bar-style></barline>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <barline location="right"><bar-style>light-heavy</bar-style><fermata id="f1"/><repeat direction="backward"/></barline>
    </measure>
    <measure number="2">
      <attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <direction><direction-type><rehearsal>V1_B2</rehearsal></direction-type></direction>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <backup><duration>4</duration></backup>
      <direction><direction-type><rehearsal>V2_B0</rehearsal></direction-type></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><dynamics><p/></dynamics></direction-type></direction>
      <attributes><divisions>2</divisions></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
      <backup><duration>8</duration></backup>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>half</type></note>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>half</type></note>
      <barline location="right"><repeat direction="backward" times="3"/></barline>
    </measure>
    <measure number="2">
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <attributes><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    s1, m1 = sync_structural_marks(r4_sync)
    _assert_xsd(s1, "r4_sync_p1")
    s2, m2 = sync_structural_marks(s1)
    _assert_xsd(s2, "r4_sync_p2")
    assert m2["fixes_applied"] == 0, m2  # Strict 2nd-pass idempotency (B10a/B12 + B13a-OPEN + B26)!
    p2_m1 = parse_musicxml(s1).find("./part[@id='P2']/measure[@number='1']")
    # B10a/B12: Allegro inserted AFTER 2nd <attributes><divisions>2</divisions> with offset=4 (beat 2)!
    ch_tags = [c.tag for c in p2_m1]
    all_dir = next(d for d in p2_m1.findall("./direction") if "Allegro" in (d.findtext(".//words") or ""))
    assert all_dir.findtext("./offset") == "4"
    assert list(p2_m1).index(all_dir) > max(i for i, c in enumerate(p2_m1) if c.tag == "attributes" and c.find("divisions") is not None)
    # B13a + B26-MID: Mid-bar 2/2 and middle barline inserted at exact beat 2 (after V2 first half note, NOT at end)!
    mid_bl = next(b for b in p2_m1.findall("./barline") if b.get("location") == "middle")
    assert list(p2_m1).index(mid_bl) < list(p2_m1).index(p2_m1.findall("./note")[-1])
    # B26 + B14a: Tour archive & partbooks XSD-valid with fermata BEFORE repeat & V2_B0 numbered A before V1_B2 numbered B!
    pb4, _ = build_multimovement_partbooks_zip([("01_R4.musicxml", r4_sync)], continuous_rehearsals=True, impose_booklets=False)
    with zipfile.ZipFile(io.BytesIO(pb4)) as zf:
        fl_pb4 = parse_musicxml(zf.read("musicxml/01_Flute_1_mvt01.musicxml"))
        ob_pb4 = parse_musicxml(zf.read("musicxml/02_Oboe_1_mvt01.musicxml"))
        _assert_xsd(zf.read("musicxml/02_Oboe_1_mvt01.musicxml"), "r4_b26_partbook_oboe")
        # V1_B2 (at beat 2) MUST be "B", V2_B0 (at beat 0 after <backup>) MUST be "A"!
        rehs_fl = [r.text for r in fl_pb4.findall("./part/measure[@number='2']//rehearsal")]
        assert rehs_fl == ["B", "A"], rehs_fl  # XML doc order has V1@2 ("B") then V2@0 ("A")!
        rb_tags = [c.tag for c in ob_pb4.find("./part/measure[@number='1']/barline[@location='right']")]
        assert rb_tags.index("fermata") < rb_tags.index("repeat"), rb_tags

    # 7. B18a (non-P1 part ID "Flute1") + B18a-DUP (order-invariant exact vs voiceless loose matching)!
    non_p1_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="Flute1"><part-name>Flute 1</part-name></score-part></part-list>
  <part id="Flute1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:blur</other-direction></direction-type></direction>
    <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    c_voiced = {"part_index": 0, "bar": 1, "voice": "1", "detail": "blur"}
    c_voiceless = {"part_index": 0, "bar": 1, "voice": "", "detail": "blur"}
    rep_a = audit_preconcert_readiness(non_p1_xml, extra_omr_uncertain=[c_voiced, c_voiceless])
    rep_b = audit_preconcert_readiness(non_p1_xml, extra_omr_uncertain=[c_voiceless, c_voiced])
    assert rep_a["unresolved_omr_uncertain_count"] == rep_b["unresolved_omr_uncertain_count"] == 2
    rep_exact = audit_preconcert_readiness(non_p1_xml, extra_omr_uncertain=[c_voiced])
    assert rep_exact["unresolved_omr_uncertain_count"] == 1


def test_round5_structural_closure_all16() -> None:
    """Regression proofs for all 16 Codex Round-5 findings (incl. scan_review_checks %20 unquote, reorder binding, whole-note mid-bar anchors, keyless/microtonal refs)."""
    from symscore.omr import scan_review_checks

    # 1. B18a-ENC + B18a-DUP-MARKER + B18a-ORDER:
    # Real scan_review_checks (%20 decoded) + marker-only order invariance + auto-prepare reordering parts!
    enc_reorder_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="Vln1"><part-name>Violin I</part-name></score-part>
    <score-part id="Fl1"><part-name>Flute 1</part-name></score-part>
  </part-list>
  <part id="Vln1"><measure number="1">
    <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=2:1:ink%20smudge</other-direction></direction-type></direction>
    <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure><measure number="2">
    <direction><direction-type><other-direction>GSCORE_UNCERTAIN:torn%20corner</other-direction></direction-type></direction>
    <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
  <part id="Fl1"><measure number="1">
    <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure><measure number="2">
    <note><pitch><step>A</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    ex_checks = scan_review_checks(enc_reorder_xml, {"issues": []}, None)
    rep_enc = audit_preconcert_readiness(enc_reorder_xml, extra_omr_uncertain=ex_checks)
    assert rep_enc["unresolved_omr_uncertain_count"] == 2 and rep_enc["grade"] == "WARNING", rep_enc
    # Reorder parts (Violin I -> after Flute 1) during auto_prepare: original part_index=0 MUST stay bound to Vln1!
    _, ap_meta = auto_prepare_orchestral_score(enc_reorder_xml, add_cues=False, extra_omr_uncertain=ex_checks)
    assert ap_meta["readiness_after"]["unresolved_omr_uncertain_count"] == 2, ap_meta["readiness_after"]
    # Marker-only items swapped order MUST produce identical count!
    mk_a = [{"part_id": "Vln1", "marker": "GSCORE_UNCERTAIN:V=2:1:ink%20smudge"}, {"part_id": "Vln1", "marker": "GSCORE_UNCERTAIN:torn%20corner"}]
    mk_b = list(reversed(mk_a))
    assert audit_preconcert_readiness(enc_reorder_xml, extra_omr_uncertain=mk_a)["unresolved_omr_uncertain_count"] == 2
    assert audit_preconcert_readiness(enc_reorder_xml, extra_omr_uncertain=mk_b)["unresolved_omr_uncertain_count"] == 2

    # 2. B13a-OPEN (master omits <time> -> P2's 3/4 preserved!) + B13a/B26-MID (whole-note target bar gets exact beat-2 anchor!)
    #    + B26-NAV (<segno/> + segno attr merged XSD-safely!) + B10a/B12-CARRY (inherited div=1 before opening div=2!)
    r5_sync = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Oboe 1</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><words>Andante</words></direction-type><offset sound="yes">1</offset><sound tempo="90"/></direction>
      <direction><direction-type><words>Allegro</words></direction-type><offset sound="yes">2</offset><sound tempo="112"/></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <barline location="middle"><bar-style>dashed</bar-style></barline>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
      <barline location="right" segno="S1"><bar-style>light-heavy</bar-style><segno/><repeat direction="backward"/></barline>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><time><beats>3</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><words>Allegro</words></direction-type><offset sound="yes">2</offset><sound tempo="112"/></direction>
      <attributes><divisions>2</divisions></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><dot/></note>
      <barline location="right"><bar-style>regular</bar-style></barline>
    </measure>
  </part>
</score-partwise>"""
    r5_1, _ = sync_structural_marks(r5_sync)
    _assert_xsd(r5_1, "r5_sync_p1")
    r5_2, m5_2 = sync_structural_marks(r5_1)
    _assert_xsd(r5_2, "r5_sync_p2")
    assert m5_2["fixes_applied"] == 0, m5_2
    p2_r5 = parse_musicxml(r5_1).find("./part[@id='P2']/measure[@number='1']")
    # B13a-OPEN: P2 keeps 3/4!
    assert p2_r5.findtext("./attributes/time/beats") == "3"
    # B10a/B12-CARRY: Tempo 90 added at beat 1 (not dropped!) and tempo 112 NOT duplicated!
    tempos_p2 = [s.get("tempo") for s in p2_r5.findall(".//sound") if s.get("tempo")]
    assert sorted(tempos_p2) == ["112", "90"], tempos_p2
    # B13a/B26-MID: Middle barline anchored at exact beat 2 (via forward/backup) & idempotent on partbooks export!
    pb5, _ = build_multimovement_partbooks_zip([("01_R5.musicxml", r5_sync)], impose_booklets=False)
    with zipfile.ZipFile(io.BytesIO(pb5)) as zf:
        ob5_bytes = zf.read("musicxml/02_Oboe_1_mvt01.musicxml")
        _assert_xsd(ob5_bytes, "r5_partbook_oboe_nav")
        ob5 = parse_musicxml(ob5_bytes)
        assert ob5.findtext("./part/measure[1]/attributes/time/beats") == "3"
        rb5 = ob5.find("./part/measure[1]/barline[@location='right']")
        assert rb5.get("segno") == "S1" and rb5.find("segno") is not None and rb5.find("repeat") is not None

    # 3. B22-SUB-MICRO (unrelated 0.5 chromatic part doesn't crash) + B22-SUB-REF (keyless Violin doesn't hide transposing ref)
    micro_and_kl_ref = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Clarinet in Bb</part-name></score-part>
    <score-part id="P3"><part-name>Horn in F</part-name></score-part>
    <score-part id="P4"><part-name>Synth</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P3"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P4"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><chromatic>0.5</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    sub_p3, _ = substitute_transposing_instrument(micro_and_kl_ref, "P3", "horn_eb")
    _assert_xsd(sub_p3, "r5_b22_sub_ref_micro")
    assert parse_musicxml(sub_p3).findtext("./part[@id='P3']/measure[1]/attributes/key/fifths") == "2"

    # 4. B04-SUB (concert score with live Piccolo +12 -> Oboe materializes C6!) + B23-CLEF (mid-bar part-clef stays mid-bar!)
    picc_conc_sub = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Piccolo</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><attributes><transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>1</octave-change></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    sub_ob, _ = substitute_transposing_instrument(picc_conc_sub, "P1", "oboe")
    _assert_xsd(sub_ob, "r5_b04_sub_oboe")
    ob_rt = parse_musicxml(sub_ob)
    assert ob_rt.findtext("./part/measure[@number='1']/note/pitch/octave") == "5"
    assert ob_rt.findtext("./part/measure[@number='2']/note/pitch/octave") == "6"

    # 5. B14a-FRAC: div=3 1/3-beat rehearsal synced to div=1 remaps cleanly without duplicate X + A!
    frac_reh = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Oboe 1</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>3</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <direction><direction-type><rehearsal>X</rehearsal></direction-type><offset>1</offset></direction>
    <note><pitch><step>C</step><octave>5</octave></pitch><duration>12</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
  <part id="P2"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    synced_frac, _ = sync_structural_marks(frac_reh)
    pb_frac, _ = build_multimovement_partbooks_zip([("01_Frac.musicxml", synced_frac)], continuous_rehearsals=True, impose_booklets=False)
    with zipfile.ZipFile(io.BytesIO(pb_frac)) as zf:
        ob_f = parse_musicxml(zf.read("musicxml/02_Oboe_1_mvt01.musicxml"))
        assert [r.text for r in ob_f.findall(".//rehearsal")] == ["A"]
