"""v0.9.9 Regression Suite (with strict MusicXML 4.0 XSD + V099-01..V099-12 adversarial coverage):
1. Orchestral Multi-Measure Rest & Tacet Optimizer (`optimize_multirest_layout`)
2. State-Carrying Orchestral Audition & Sectional Excerpt Extractor (`extract_orchestral_excerpt`)
3. Orchestra Library Archive & Tour Inventory Packager (`build_library_manifest_pdf` + `build_tour_archive_zip`)
4. FastAPI Routes (`/api/score/optimize-multirests`, `/api/score/extract-excerpt`, `/api/score/library-manifest-pdf`, `/api/score/tour-archive-zip`, batch `optimize_multirests`)
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from symscore.orchestra_v099 import (
    _safe_filename_slug,
    build_library_manifest_pdf,
    build_tour_archive_zip,
    extract_orchestral_excerpt,
    optimize_multirest_layout,
)
from symscore.validator import validate_musicxml
from symscore.web.app import app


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


def _assert_xsd(xml_bytes: bytes, label: str) -> None:
    assert validate_musicxml(xml_bytes).error_count == 0, f"validate_musicxml failed ({label})"
    if _XSD is not None:
        doc = etree.fromstring(xml_bytes)
        assert _XSD.validate(doc), f"MusicXML 4.0 XSD failed ({label}): {list(_XSD.error_log)[:5]}"


def _make_orchestral_score_v099() -> bytes:
    """3-part orchestral score (Flute I, Bb Clarinet, Timpani TACET) with landmarks, ties, slurs, wedges, broken multirests."""
    def _rest_bar(num: int, beats_dur: int = 4, extra_xml: str = "", attrs_xml: str = "") -> str:
        a = f"<attributes>{attrs_xml}</attributes>" if attrs_xml else ""
        return f"""<measure number="{num}">{a}{extra_xml}<note><rest measure="yes"/><duration>{beats_dur}</duration><voice>1</voice></note></measure>"""

    p1_bars = [
        """<measure number="1">
          <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
          <direction placement="above"><direction-type><words>Allegro</words></direction-type><sound tempo="108"/></direction>
          <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
        </measure>""",
        _rest_bar(2, 4, attrs_xml="<measure-style><multiple-rest>8</multiple-rest></measure-style>"),
        _rest_bar(3, 4),
        _rest_bar(4, 4),
        _rest_bar(5, 4, extra_xml='<direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type></direction>'),
        _rest_bar(6, 4),
        """<measure number="7">
          <attributes><key><fifths>2</fifths></key><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
          <direction placement="above"><direction-type><words>Vivace</words></direction-type><sound tempo="132"/></direction>
          <direction placement="below"><direction-type><wedge type="crescendo" number="1"/></direction-type></direction>
          <note><pitch><step>D</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/><notations><slur type="start" number="1"/></notations></note>
        </measure>""",
        """<measure number="8">
          <note><pitch><step>F</step><alter>1</alter><octave>5</octave></pitch><duration>3</duration><tie type="start"/><voice>1</voice><type>half</type><dot/><notations><tied type="start"/></notations></note>
        </measure>""",
        """<measure number="9">
          <note><pitch><step>F</step><alter>1</alter><octave>5</octave></pitch><duration>3</duration><tie type="stop"/><voice>1</voice><type>half</type><dot/><notations><tied type="stop"/><slur type="stop" number="1"/></notations></note>
          <direction placement="below"><direction-type><wedge type="stop" number="1"/></direction-type></direction>
        </measure>""",
        """<measure number="10">
          <direction placement="above"><direction-type><words>G.P.</words></direction-type></direction>
          <note><rest measure="yes"/><duration>3</duration><voice>1</voice><notations><fermata type="upright"/></notations></note>
        </measure>""",
        _rest_bar(11, 3),
        _rest_bar(12, 3),
    ]

    p2_bars = [
        """<measure number="1">
          <attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
          <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
        </measure>""",
        _rest_bar(2, 4),
        _rest_bar(3, 4),
        _rest_bar(4, 4),
        _rest_bar(5, 4),
        _rest_bar(6, 4),
        """<measure number="7">
          <attributes><key><fifths>4</fifths></key><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
          <note><pitch><step>E</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
        </measure>""",
        """<measure number="8">
          <note><pitch><step>G</step><alter>1</alter><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
        </measure>""",
        """<measure number="9">
          <note><pitch><step>A</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
        </measure>""",
        _rest_bar(10, 3),
        _rest_bar(11, 3),
        _rest_bar(12, 3),
    ]

    p3_bars = [
        """<measure number="1">
          <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
          <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
        </measure>""",
        _rest_bar(2, 4),
        _rest_bar(3, 4),
        _rest_bar(4, 4),
        _rest_bar(5, 4),
        _rest_bar(6, 4),
        _rest_bar(7, 3, attrs_xml="<time><beats>3</beats><beat-type>4</beat-type></time>"),
        _rest_bar(8, 3),
        _rest_bar(9, 3),
        _rest_bar(10, 3),
        _rest_bar(11, 3),
        _rest_bar(12, 3),
    ]

    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Symphony No. 99 Test</work-title></work>
  <identification><creator type="composer">Test Composer</creator></identification>
  <part-list>
    <part-group type="start" number="1"><group-symbol>bracket</group-symbol></part-group>
    <score-part id="P1"><part-name>Flute I</part-name></score-part>
    <score-part id="P2"><part-name>Clarinet in Bb</part-name></score-part>
    <part-group type="stop" number="1"/>
    <score-part id="P3"><part-name>Timpani</part-name></score-part>
  </part-list>
  <part id="P1">{''.join(p1_bars)}</part>
  <part id="P2">{''.join(p2_bars)}</part>
  <part id="P3">{''.join(p3_bars)}</part>
</score-partwise>"""
    return xml.encode("utf-8")


def test_optimize_multirest_layout_respects_conductor_landmarks_and_marks_tacet():
    src = _make_orchestral_score_v099()
    out_bytes, rep = optimize_multirest_layout(src, min_rest_bars=2, max_chunk_bars=16, mark_tacet=True)

    _assert_xsd(out_bytes, "optimize_multirests_main")
    assert rep["broken_multirests_fixed"] >= 1
    assert rep["changed"] is True
    assert rep["tacet_count"] == 1
    assert rep["tacet_parts"][0]["part_id"] == "P3"

    root = etree.fromstring(out_bytes)
    p1_ms = root.findall("./part[@id='P1']/measure")
    assert p1_ms[1].findtext("./attributes/measure-style/multiple-rest") == "3"
    assert p1_ms[4].findtext("./attributes/measure-style/multiple-rest") == "2"
    assert p1_ms[9].findtext("./attributes/measure-style/multiple-rest") is None
    assert p1_ms[10].findtext("./attributes/measure-style/multiple-rest") == "2"

    p2_ms = root.findall("./part[@id='P2']/measure")
    assert p2_ms[0].findtext("./attributes/measure-style/multiple-rest") == "4"
    assert p2_ms[4].findtext("./attributes/measure-style/multiple-rest") == "2"
    assert p2_ms[9].findtext("./attributes/measure-style/multiple-rest") is None
    assert p2_ms[10].findtext("./attributes/measure-style/multiple-rest") == "2"

    p3_words = [w.text or "" for w in root.findall("./part[@id='P3']/measure[1]/direction/direction-type/words")]
    assert any("TACET" in w for w in p3_words)


def test_optimize_multirest_balanced_and_edge_chunk_splitting():
    """Verify both 17->8+9 balanced split AND V099-07 edge case (min_r=5, max_c=6, run=7 -> 6, NOT 0!)."""
    def _make_rest_score(n: int) -> bytes:
        bars = [
            '<measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>'
        ] + [
            f'<measure number="{i}"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>'
            for i in range(2, n + 1)
        ]
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Triangle</part-name></score-part></part-list>
  <part id="P1">{''.join(bars)}</part>
</score-partwise>""".encode("utf-8")

    out17, rep17 = optimize_multirest_layout(_make_rest_score(17), min_rest_bars=2, max_chunk_bars=16, mark_tacet=False)
    _assert_xsd(out17, "balanced_17")
    mrs17 = [
        (i + 1, int(m.findtext("./attributes/measure-style/multiple-rest")))
        for i, m in enumerate(etree.fromstring(out17).findall("./part/measure"))
        if m.findtext("./attributes/measure-style/multiple-rest") is not None
    ]
    assert mrs17 == [(1, 8), (9, 9)]
    assert rep17["multirests_created"] == 2

    # V099-07: min_r=5, max_c=6, run=7 MUST create [(1, 6)] (never drop to 0!)
    out7, rep7 = optimize_multirest_layout(_make_rest_score(7), min_rest_bars=5, max_chunk_bars=6, mark_tacet=False)
    _assert_xsd(out7, "edge_5_6_7")
    mrs7 = [
        (i + 1, int(m.findtext("./attributes/measure-style/multiple-rest")))
        for i, m in enumerate(etree.fromstring(out7).findall("./part/measure"))
        if m.findtext("./attributes/measure-style/multiple-rest") is not None
    ]
    assert mrs7 == [(1, 6)]
    assert rep7["multirests_created"] == 1


def test_v099_01_08_measure_style_choice_repeat_harmony_cautionary_and_global_landmarks():
    """V099-01 + V099-08: <measure-style><slash>, <harmony>, post-note cautionary clef, left double barline, global key, tempo words, overlapping/invalid multirests."""
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Piano</part-name></score-part>
    <score-part id="P2"><part-name>Flute</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><measure-style><slash type="start"/></measure-style></attributes>
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="2">
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="3">
      <attributes><measure-style><slash type="stop"/></measure-style></attributes>
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="4">
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
      <attributes><clef><sign>F</sign><line>4</line></clef></attributes>
    </measure>
    <measure number="5">
      <harmony><root><root-step>C</root-step></root><kind>major</kind></harmony>
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="6">
      <barline location="left"><bar-style>light-light</bar-style></barline>
      <attributes><key><fifths>3</fifths></key></attributes>
      <direction><direction-type><words>Andante</words></direction-type></direction>
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="7">
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><measure-style><multiple-rest>3</multiple-rest></measure-style></attributes>
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="2">
      <attributes><measure-style><multiple-rest>2</multiple-rest></measure-style></attributes>
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="3"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="4"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="5"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="6"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="7"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
  </part>
</score-partwise>""".encode("utf-8")

    out_bytes, rep = optimize_multirest_layout(xml, min_rest_bars=2, max_chunk_bars=16, mark_tacet=False)
    _assert_xsd(out_bytes, "v099_01_08_complex")
    # Overlapping multirest on P2 m.2 (inside m.1..3) MUST be counted as broken!
    assert rep["broken_multirests_fixed"] >= 1
    root = etree.fromstring(out_bytes)
    p1_ms = root.findall("./part[@id='P1']/measure")
    # m.1..2 are active slash -> NO multirest; m.3 stops slash & m.4 has post-note cautionary clef (solo!) -> NO multirest at m.3 or m.4; m.5 has harmony -> NO multirest; m.6..7 -> multirest 2!
    for idx in (0, 1, 2, 3, 4):
        assert p1_ms[idx].findtext("./attributes/measure-style/multiple-rest") is None
    assert p1_ms[5].findtext("./attributes/measure-style/multiple-rest") == "2"

    # P2 MUST break before m.6 (left double barline + global key + Andante on P1): m.1..5 = 5, m.6..7 = 2!
    p2_ms = root.findall("./part[@id='P2']/measure")
    assert p2_ms[0].findtext("./attributes/measure-style/multiple-rest") == "5"
    assert p2_ms[5].findtext("./attributes/measure-style/multiple-rest") == "2"


def test_extract_orchestral_excerpt_carries_running_state_and_sanitizes_boundaries():
    """Extract bars 8..8 and 9..9 plus V099-02/05/06/09 (<work><opus>, cross-staff slur, unpitched tie, trailing ending, ragged part)."""
    src = _make_orchestral_score_v099()
    out_bytes, rep = extract_orchestral_excerpt(
        src,
        start_bar=8,
        end_bar=8,
        part_ids=["P2", "P1"],
        preserve_measure_numbers=True,
    )
    _assert_xsd(out_bytes, "excerpt_m8")
    assert rep["part_ids"] == ["P1", "P2"]
    assert rep["bars_extracted"] == 1
    assert rep["carried_bpm"] == 132.0
    assert rep["ties_cleaned"] >= 1

    root = etree.fromstring(out_bytes)
    assert [sp.get("id") for sp in root.findall("./part-list/score-part")] == ["P1", "P2"]
    assert root.find("./part-list/part-group") is None
    p1_m0 = root.find("./part[@id='P1']/measure")
    assert p1_m0.get("number") == "8"
    assert p1_m0.findtext("./attributes/divisions") == "1"
    assert p1_m0.findtext("./attributes/key/fifths") == "2"
    assert p1_m0.findtext("./attributes/time/beats") == "3"
    assert p1_m0.findtext("./attributes/clef/sign") == "G"
    assert p1_m0.find("./direction/sound").get("tempo") == "132"
    assert p1_m0.find(".//tie") is None
    assert p1_m0.find(".//tied") is None

    p2_m0 = root.find("./part[@id='P2']/measure")
    assert p2_m0.findtext("./attributes/key/fifths") == "4"
    assert p2_m0.findtext("./attributes/transpose/chromatic") == "-2"

    # Leading dangling tie-stop, slur-stop, wedge-stop stripped at m.9
    out9, rep9 = extract_orchestral_excerpt(src, start_bar=9, end_bar=9, part_ids=["P1"])
    _assert_xsd(out9, "excerpt_m9")
    assert rep9["ties_cleaned"] >= 1
    assert rep9["slurs_cleaned"] >= 1
    assert rep9["wedges_cleaned"] >= 1

    # V099-02 + V099-05 + V099-06 + V099-09: <work><opus/>, cross-staff Piano slur (staff 2 -> staff 1 with <backup>), unpitched percussion tie, trailing unclosed <ending>, <staff-details>, <part-symbol>
    complex_xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><opus xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="op1.xml"/></work>
  <part-list>
    <score-part id="P1"><part-name>Piano</part-name></score-part>
    <score-part id="P2"><part-name>Snare Drum</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>
        <staves>2</staves><part-symbol>brace</part-symbol>
        <clef number="1"><sign>G</sign><line>2</line></clef>
        <clef number="2"><sign>F</sign><line>4</line></clef>
      </attributes>
      <direction><direction-type><words>Allegro</words></direction-type><sound tempo="120"/></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
    </measure>
    <measure number="2">
      <barline location="left"><ending number="1" type="start"/></barline>
      <!-- Staff 1 has slur STOP at beat 3 (appears FIRST in XML), Staff 2 has slur START at beat 1 (appears AFTER <backup>)! -->
      <note><rest/><duration>2</duration><voice>1</voice><type>half</type><staff>1</staff></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><staff>1</staff><notations><slur type="stop" number="1"/></notations></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>G</step><octave>3</octave></pitch><duration>2</duration><voice>2</voice><type>half</type><staff>2</staff><notations><slur type="start" number="1"/></notations></note>
      <note><rest/><duration>2</duration><voice>2</voice><type>half</type><staff>2</staff></note>
    </measure>
    <measure number="3">
      <note><rest/><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
      <backup><duration>4</duration></backup>
      <note><rest/><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
      <barline location="right"><ending number="1" type="stop"/></barline>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes>
        <divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>percussion</sign><line>2</line></clef>
        <staff-details><staff-lines>1</staff-lines></staff-details>
      </attributes>
      <note><unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched><duration>4</duration><tie type="start"/><voice>1</voice><type>whole</type><notations><tied type="start"/></notations></note>
    </measure>
    <measure number="2">
      <note><unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched><duration>4</duration><tie type="stop"/><voice>1</voice><type>whole</type><notations><tied type="stop"/></notations></note>
    </measure>
    <measure number="3">
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
  </part>
</score-partwise>""".encode("utf-8")

    out_cx, rep_cx = extract_orchestral_excerpt(complex_xml, start_bar=2, end_bar=2)
    _assert_xsd(out_cx, "v099_02_05_06_09_complex")
    # Cross-staff slur on Piano m.2 MUST be preserved (slurs_cleaned == 0)!
    assert rep_cx["slurs_cleaned"] == 0
    # Unclosed trailing <ending type="start"> at m.2 MUST be stripped AND empty <barline location="left"/> removed!
    assert rep_cx["endings_cleaned"] == 1
    # Dangling unpitched percussion tie-stop on Snare Drum m.2 MUST be stripped!
    assert rep_cx["ties_cleaned"] >= 1
    rcx = etree.fromstring(out_cx)
    assert len(rcx.findall("./part[@id='P1']/measure/note/notations/slur")) == 2
    assert rcx.find("./part[@id='P1']/measure/barline") is None
    assert rcx.findtext("./part[@id='P1']/measure/attributes/part-symbol") == "brace"
    assert rcx.findtext("./part[@id='P2']/measure/attributes/staff-details/staff-lines") == "1"
    assert rcx.find("./part[@id='P2']//tie") is None

    # V099-09 ragged score: requesting start_bar beyond shortest selected part raises ValueError (never empty <part/>)
    ragged = complex_xml.replace(b'<measure number="3">\n      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>\n    </measure>', b"")
    with pytest.raises(ValueError):
        extract_orchestral_excerpt(ragged, start_bar=3, end_bar=3)

    # V099-R2-01: Grace-note slur (<grace/> -> principal note, plus <grace/><chord/>) MUST be preserved intact!
    grace_xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><grace slash="yes"/><pitch><step>D</step><octave>5</octave></pitch><voice>1</voice><type>eighth</type><notations><slur type="start" number="1"/></notations></note>
      <note><grace slash="yes"/><chord/><pitch><step>F</step><octave>5</octave></pitch><voice>1</voice><type>eighth</type></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><notations><slur type="stop" number="1"/></notations></note>
    </measure>
  </part>
</score-partwise>""".encode("utf-8")
    out_gr, rep_gr = extract_orchestral_excerpt(grace_xml, start_bar=2, end_bar=2)
    _assert_xsd(out_gr, "v099_r2_01_grace_slur")
    assert rep_gr["slurs_cleaned"] == 0
    assert len(etree.fromstring(out_gr).findall(".//slur")) == 2


def test_library_manifest_pdf_and_tour_archive_zip_integrity():
    src = _make_orchestral_score_v099()
    # CJK archive_code + conductor test (V099-10)
    pdf_bytes, pdf_meta = build_library_manifest_pdf(src, archive_code="柏林爱乐-2026-099", conductor="Kirill Petrenko")
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 800
    assert pdf_meta["archive_code"] == "柏林爱乐-2026-099"
    assert pdf_meta["part_count"] == 3
    assert pdf_meta["tacet_count"] == 1

    # V099-10 Zip-Slip fallback sanitization
    assert ".." not in _safe_filename_slug("???", "../../evil")
    assert "/" not in _safe_filename_slug("???", "../../evil")

    # V099-10 invalid roster_preset raises ValueError
    with pytest.raises(ValueError):
        build_library_manifest_pdf(src, roster_preset="invalid_roster")

    zip_bytes, zmeta = build_tour_archive_zip(
        src,
        archive_code="BPO-2026-099",
        conductor="Kirill Petrenko",
        optimize_multirests=True,
    )
    assert zmeta["part_count"] == 3
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "00_FULL_SCORE.musicxml" in names
        assert "00_LIBRARY_MANIFEST.pdf" in names
        assert "manifest.json" in names
        part_files = sorted(n for n in names if n.startswith("parts/"))
        assert len(part_files) == 3

        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["archive_code"] == "BPO-2026-099"
        for entry in manifest["files"]:
            actual_bytes = zf.read(entry["path"])
            assert len(actual_bytes) == entry["bytes"]
            assert hashlib.sha256(actual_bytes).hexdigest() == entry["sha256"]
            if entry["kind"] == "part_score":
                _assert_xsd(actual_bytes, f"tour_zip_{entry['path']}")

        # V099-03: Clarinet part inside tour ZIP MUST preserve score-wide Rehearsal A (m.5) & G.P. (m.10) breaks!
        cl_bytes = zf.read("parts/02_Clarinet_in_Bb.musicxml")
        cl_ms = etree.fromstring(cl_bytes).findall("./part/measure")
        cl_mrs = [(i + 1, int(m.findtext("./attributes/measure-style/multiple-rest"))) for i, m in enumerate(cl_ms) if m.findtext("./attributes/measure-style/multiple-rest") is not None]
        assert cl_mrs == [(1, 4), (5, 2), (11, 2)]

        # V099-03: Timpani part inside tour ZIP MUST also respect score-wide landmarks & carry TACET!
        timp_bytes = zf.read("parts/03_Timpani.musicxml")
        timp_ms = etree.fromstring(timp_bytes).findall("./part/measure")
        timp_mrs = [(i + 1, int(m.findtext("./attributes/measure-style/multiple-rest"))) for i, m in enumerate(timp_ms) if m.findtext("./attributes/measure-style/multiple-rest") is not None]
        assert timp_mrs == [(1, 4), (5, 2), (7, 3), (11, 2)]

    # V099-10: compressed .mxl input stores 00_FULL_SCORE.mxl (NOT .musicxml with binary ZIP header!)
    mxl_buf = io.BytesIO()
    with zipfile.ZipFile(mxl_buf, "w") as mzf:
        mzf.writestr("META-INF/container.xml", '<?xml version="1.0"?><container><rootfiles><rootfile full-path="score.musicxml"/></rootfiles></container>')
        mzf.writestr("score.musicxml", src)
    z_mxl, _ = build_tour_archive_zip(mxl_buf.getvalue(), optimize_multirests=True)
    with zipfile.ZipFile(io.BytesIO(z_mxl), "r") as zf2:
        assert "00_FULL_SCORE.mxl" in zf2.namelist()
        assert "00_FULL_SCORE.musicxml" not in zf2.namelist()


def test_v099_fastapi_endpoints_and_batch():
    client = TestClient(app)
    src = _make_orchestral_score_v099()

    r1 = client.post(
        "/api/score/optimize-multirests",
        files={"file": ("sym99.musicxml", src, "application/xml")},
        data={"min_rest_bars": "2", "max_chunk_bars": "16", "mark_tacet": "true"},
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["meta"]["tacet_count"] == 1
    assert d1["meta"]["changed"] is True
    _assert_xsd(client.get(d1["download_url"]).content, "api_multirests")

    r2 = client.post(
        "/api/score/extract-excerpt",
        files={"file": ("sym99.musicxml", src, "application/xml")},
        data={"start_bar": "7", "end_bar": "9", "part_ids": "P1", "preserve_measure_numbers": "true"},
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["meta"]["bars_extracted"] == 3
    _assert_xsd(client.get(d2["download_url"]).content, "api_excerpt")

    r3 = client.post(
        "/api/score/library-manifest-pdf",
        files={"file": ("sym99.musicxml", src, "application/xml")},
        data={"roster_preset": "classical_12_10_8_8_6", "archive_code": "API-099"},
    )
    assert r3.status_code == 200, r3.text
    assert client.get(r3.json()["download_url"]).content.startswith(b"%PDF-")

    # V099-10: invalid roster_preset MUST return HTTP 400!
    r3_bad = client.post(
        "/api/score/library-manifest-pdf",
        files={"file": ("sym99.musicxml", src, "application/xml")},
        data={"roster_preset": "bogus_preset"},
    )
    assert r3_bad.status_code == 400

    r4 = client.post(
        "/api/score/tour-archive-zip",
        files={"file": ("sym99.musicxml", src, "application/xml")},
        data={"roster_preset": "classical_12_10_8_8_6", "archive_code": "ZIP-099", "optimize_multirests": "true"},
    )
    assert r4.status_code == 200, r4.text
    zdata = client.get(r4.json()["download_url"]).content
    with zipfile.ZipFile(io.BytesIO(zdata), "r") as zf:
        assert "manifest.json" in zf.namelist()

    r4_bad = client.post(
        "/api/score/tour-archive-zip",
        files={"file": ("sym99.musicxml", src, "application/xml")},
        data={"roster_preset": "bogus_preset"},
    )
    assert r4_bad.status_code == 400

    r5 = client.post(
        "/api/score/batch-process",
        files=[("files", ("mvt1.musicxml", src, "application/xml"))],
        data={"task": "optimize_multirests"},
    )
    assert r5.status_code == 200, r5.text
    assert r5.json()["succeeded"] == 1
