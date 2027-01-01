"""v1.0.0-beta3 Regression Suite: Multilingual French/German/Italian Mutes, Percussion Kit Isolation & Legacy MusicXML 4.0 XSD Sanitizer."""

from __future__ import annotations

from pathlib import Path

import pytest
from lxml import etree

from symscore.orchestra_v095 import _STRING_DIRECTIVE_RE, apply_orchestral_notation_hygiene
from symscore.orchestra_v098 import _detect_mute_directive, audit_doubling_and_mutes
from symscore.orchestra_v099 import extract_orchestral_excerpt
from symscore.validator import parse_musicxml, repair_malformed_musicxml, validate_musicxml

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


def _assert_xsd(xml_bytes: bytes, label: str = "score") -> None:
    doc = etree.fromstring(xml_bytes)
    if _XSD is not None:
        assert _XSD.validate(doc), f"{label} MusicXML 4.0 XSD failed: {_XSD.error_log}"
    rep = validate_musicxml(xml_bytes)
    assert rep.error_count == 0, f"{label} validation failed: {[(i.code, i.message) for i in rep.issues if i.severity == 'error'][:5]}"


def test_multilingual_french_german_italian_mute_directives():
    # French mute ON & OFF (including abbreviated 'sourd.' / 'sans sourd.', plural 'sourdines', and 'ôtez'/'enlevez'/'retirez')
    assert _detect_mute_directive("sourd.", family="brass")[0] == "mute_on"
    assert _detect_mute_directive("2. sourdine", family="brass")[0] == "mute_on"
    assert _detect_mute_directive("sourdines", family="brass")[0] == "mute_on"
    assert _detect_mute_directive("mettez la Sourdine", family="strings")[0] == "mute_on"
    assert _detect_mute_directive("sans sourd.", family="brass")[0] == "mute_off"
    assert _detect_mute_directive("1. sans sourd.", family="brass")[0] == "mute_off"
    assert _detect_mute_directive("ôtez la sourdine", family="strings")[0] == "mute_off"
    assert _detect_mute_directive("ôtez vite la sourdine", family="strings")[0] == "mute_off"
    assert _detect_mute_directive("enlevez la Sourdine", family="strings")[0] == "mute_off"
    assert _detect_mute_directive("retirez les sourdines", family="strings")[0] == "mute_off"

    # German & Italian mute ON & OFF
    assert _detect_mute_directive("mit Dämpfern", family="strings")[0] == "mute_on"
    assert _detect_mute_directive("Dämpfer auf", family="brass")[0] == "mute_on"
    assert _detect_mute_directive("ohne Dämpfer", family="strings")[0] == "mute_off"
    assert _detect_mute_directive("Dämpfer ab", family="brass")[0] == "mute_off"
    assert _detect_mute_directive("Dämpfer weg", family="brass")[0] == "mute_off"
    assert _detect_mute_directive("con sord.", family="strings")[0] == "mute_on"
    assert _detect_mute_directive("senza sord.", family="strings")[0] == "mute_off"
    assert _detect_mute_directive("via la sordina", family="strings")[0] == "mute_off"
    assert _detect_mute_directive("togliere le sordine", family="strings")[0] == "mute_off"

    # Negative guards: unrelated expressions must NOT trigger mute detection
    assert _detect_mute_directive("open A", family="strings") is None
    assert _detect_mute_directive("open strings", family="strings") is None
    assert _detect_mute_directive("con spirito", family="strings") is None
    assert _detect_mute_directive("dolce", family="brass") is None

    # Bowing/string directive regex (orchestra_v095 & v097 backpropagation) covers French/German/Italian mutes
    for phrase in ("mettez la sourdine", "ôtez vite la sourdine", "enlevez la Sourdine", "sans sourd.", "Dämpfer ab", "via la sordina"):
        assert _STRING_DIRECTIVE_RE.search(phrase) is not None, f"Missed string directive: {phrase}"


def test_unpitched_percussion_kit_strokes_do_not_trigger_woodwind_doubling_p0():
    # Unpitched Cymbal kit switching between Crash Cymbal 2 and Suspended Cymbal strokes every 2 beats
    # MUST NOT fire 4.5s woodwind doubling P0 alerts, while pitched Flute -> Piccolo doubling MUST still fire!
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1">
      <part-name>Flute 2</part-name>
      <score-instrument id="P1-I1"><instrument-name>Flute</instrument-name></score-instrument>
      <score-instrument id="P1-I2"><instrument-name>Piccolo</instrument-name></score-instrument>
    </score-part>
    <score-part id="P2">
      <part-name>Cymbal</part-name>
      <score-instrument id="P2-I1"><instrument-name>Crash Cymbal 2</instrument-name></score-instrument>
      <score-instrument id="P2-I2"><instrument-name>Suspended Cymbal</instrument-name></score-instrument>
    </score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><words>Allegro</words></direction-type><sound tempo="120"/></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><instrument id="P1-I1"/><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <!-- 0s gap switch Flute -> Piccolo MUST trigger P0_IMPOSSIBLE! -->
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><instrument id="P1-I2"/><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>percussion</sign><line>2</line></clef></attributes>
      <note><unpitched><display-step>E</display-step><display-octave>5</display-octave></unpitched><duration>2</duration><instrument id="P2-I1"/><voice>1</voice><type>half</type></note>
      <note><unpitched><display-step>G</display-step><display-octave>5</display-octave></unpitched><duration>2</duration><instrument id="P2-I2"/><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <note><unpitched><display-step>E</display-step><display-octave>5</display-octave></unpitched><duration>4</duration><instrument id="P2-I1"/><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    _assert_xsd(xml, "perc_vs_woodwind_doubling")
    _, rep = audit_doubling_and_mutes(xml)
    assert rep["p0_impossible"] == 1
    assert len(rep["events"]) == 1
    assert rep["events"][0]["part_id"] == "P1"


def test_legacy_musescore_xsd_sanitizer_in_hygiene_repair_and_excerpt():
    # Legacy MuseScore 3 / OpenScore XML containing BOTH:
    # (1) illegal <accidental-mark cautionary="yes" editorial="no">natural</accidental-mark>
    # (2) illegal <direction> child ordering (<sound> BEFORE <staff>, with XML comment preserved!)
    legacy_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Viola</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>C</sign><line>3</line></clef></attributes>
      <direction placement="above">
        <direction-type><words>pizz.</words></direction-type>
        <!-- comment preserved -->
        <sound pizzicato="yes"/>
        <staff>1</staff>
      </direction>
      <note>
        <pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>
        <notations><ornaments><trill-mark/><accidental-mark cautionary="yes" editorial="no">natural</accidental-mark></ornaments></notations>
      </note>
    </measure>
    <measure number="2">
      <direction placement="above">
        <direction-type><words>arco</words></direction-type>
        <sound pizzicato="no"/>
        <staff>1</staff>
      </direction>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    # Confirm raw input genuinely fails strict MusicXML 4.0 XSD before sanitization!
    if _XSD is not None:
        assert not _XSD.validate(etree.fromstring(legacy_xml))

    # 1. apply_orchestral_notation_hygiene sanitizes both quirks -> XSD_OK!
    hyg_xml, hyg_rep = apply_orchestral_notation_hygiene(legacy_xml)
    _assert_xsd(hyg_xml, "hygiene_sanitized")
    assert hyg_rep["xsd_quirks_sanitized"] == 4  # 2 attrs on accidental-mark + 2 reordered directions!
    h_rt = etree.fromstring(hyg_xml)
    for d in h_rt.findall(".//direction"):
        tags = [c.tag for c in d if isinstance(c.tag, str)]
        assert tags.index("staff") < tags.index("sound")
    am = h_rt.find(".//accidental-mark")
    assert am is not None and "cautionary" not in am.attrib and "editorial" not in am.attrib

    # 2. repair_malformed_musicxml sanitizes both quirks -> XSD_OK!
    rep_xml, rep_notes = repair_malformed_musicxml(legacy_xml)
    _assert_xsd(rep_xml, "repair_sanitized")
    assert any("<accidental-mark>" in s for s in rep_notes)
    assert any("<direction>" in s for s in rep_notes)

    # 3. extract_orchestral_excerpt sanitizes legacy directions & accidental-marks -> XSD_OK!
    ex_xml, _ = extract_orchestral_excerpt(legacy_xml, start_bar=1, end_bar=2)
    _assert_xsd(ex_xml, "excerpt_sanitized")


@pytest.mark.skipif(not (ORCH_DATA / "Boulanger,_Lili").is_dir(), reason="Local CC0 symphony corpus unavailable")
def test_real_bruckner5_and_boulanger41_hygiene_excerpt_and_french_mutes():
    bk5_p = ORCH_DATA / "Bruckner,_Anton/Symphony_No.5,_WAB.105/1/Bruckner_WAB.105_1.mxl"
    bou_p = next((ORCH_DATA / "Boulanger,_Lili").rglob("*printemps.mxl"))
    bk5_xml = etree.tostring(parse_musicxml(bk5_p.read_bytes()), encoding="utf-8", xml_declaration=True)
    bou_xml = etree.tostring(parse_musicxml(bou_p.read_bytes()), encoding="utf-8", xml_declaration=True)

    # Bruckner 5 & Boulanger 41-part hygiene + Boulanger excerpt ALL pass strict MusicXML 4.0 XSD!
    bk5_hyg, bk5_hm = apply_orchestral_notation_hygiene(bk5_xml)
    assert bk5_hm["xsd_quirks_sanitized"] >= 6
    if _XSD is not None:
        assert _XSD.validate(etree.fromstring(bk5_hyg)), str(_XSD.error_log)

    bou_hyg, bou_hm = apply_orchestral_notation_hygiene(bou_xml)
    assert bou_hm["xsd_quirks_sanitized"] >= 16
    if _XSD is not None:
        assert _XSD.validate(etree.fromstring(bou_hyg)), str(_XSD.error_log)

    bou_ex, _ = extract_orchestral_excerpt(bou_xml, start_bar=10, end_bar=35)
    if _XSD is not None:
        assert _XSD.validate(etree.fromstring(bou_ex)), str(_XSD.error_log)

    # Boulanger 41-part French mutes & percussion kit isolation
    _, dm = audit_doubling_and_mutes(bou_xml)
    # Zero false Cymbal P0 doubling alerts!
    assert not any(ev["part_id"] == "P23" for ev in dm["events"])
    # Viola m.127 'ôtez vite la sourdine' and Violin P41 m.125 'enlevez la Sourdine' classified as mute_off!
    p36_127 = [ev for ev in dm["events"] if ev["part_id"] == "P36" and ev["measure_number"] == "127"]
    p41_125 = [ev for ev in dm["events"] if ev["part_id"] == "P41" and ev["measure_number"] == "125"]
    assert p36_127 and p36_127[0]["kind"] == "mute_off"
    assert p41_125 and p41_125[0]["kind"] == "mute_off"


def test_v100_beta3_blind_audit_regressions():
    """Regression suite covering Round-1 blind audit findings B01-B05."""
    # B01: part_ids=["P1"] in apply_orchestral_notation_hygiene MUST NOT mutate excluded part P2!
    two_part_legacy = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Viola</part-name></score-part>
    <score-part id="P2"><part-name>Cello</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>C</sign><line>3</line></clef></attributes>
      <direction><direction-type><words>pizz.</words></direction-type><sound pizzicato="yes"/><staff>1</staff></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <direction><direction-type><words>pizz.</words></direction-type><sound pizzicato="yes"/><staff>1</staff></direction>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>
        <notations><ornaments><trill-mark/><accidental-mark cautionary="yes">natural</accidental-mark></ornaments></notations>
      </note>
    </measure>
  </part>
</score-partwise>"""
    scoped_xml, scoped_rep = apply_orchestral_notation_hygiene(two_part_legacy, part_ids=["P1"])
    assert scoped_rep["xsd_quirks_sanitized"] == 1
    assert scoped_rep["per_part"][0]["xsd_quirks_sanitized"] == 1
    srt = etree.fromstring(scoped_xml)
    p1_tags = [c.tag for c in srt.find("./part[@id='P1']/measure/direction") if isinstance(c.tag, str)]
    p2_tags = [c.tag for c in srt.find("./part[@id='P2']/measure/direction") if isinstance(c.tag, str)]
    assert p1_tags.index("staff") < p1_tags.index("sound")
    # Excluded part P2 MUST remain untouched!
    assert p2_tags.index("sound") < p2_tags.index("staff")
    assert srt.find("./part[@id='P2']//accidental-mark").get("cautionary") == "yes"

    # B02: Pitched mallet percussion doubling (Xylophone -> Glockenspiel) STILL audited (not dropped by family=='percussion')!
    mallet_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1">
      <part-name>Percussion 1</part-name>
      <score-instrument id="P1-I1"><instrument-name>Xylophone</instrument-name></score-instrument>
      <score-instrument id="P1-I2"><instrument-name>Glockenspiel</instrument-name></score-instrument>
    </score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><words>Allegro</words></direction-type><sound tempo="120"/></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><instrument id="P1-I1"/><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><instrument id="P1-I2"/><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    _, m_rep = audit_doubling_and_mutes(mallet_xml)
    assert m_rep["p0_impossible"] == 1 and m_rep["events"][0]["kind"] == "doubling"

    # B03 + B05: Extended multilingual mute-OFF (articles, infinitives, 3-word adverbs, Italian 'il sordino',
    # German 'Dämpfer wegnehmen', English 'without mute'/'no mute') + guard 'nat. harmonic' / 'nat. harm.'!
    for off_txt in (
        "sans les sourdines", "sans la sourdine", "sans les sourd.",
        "ôter la sourdine", "enlever la sourdine", "retirer les sourdines",
        "ôtez peu à peu la sourdine", "without mute", "no mute",
        "via il sordino", "togliere il sordino", "via la sord.", "senza la sordina",
        "Dämpfer wegnehmen",
    ):
        res = _detect_mute_directive(off_txt, family="strings")
        assert res is not None and res[0] == "mute_off", f"B03 failed for {off_txt!r}: got {res}"
    assert _detect_mute_directive("nat. harmonic", family="strings") is None
    assert _detect_mute_directive("nat. harm.", family="strings") is None
    assert _detect_mute_directive("nat.", family="brass")[0] == "mute_off"

    # B04: _STRING_DIRECTIVE_RE rejects English verb 'get louder'/'get ready' while keeping 'get.' & abbreviated mutes!
    assert _STRING_DIRECTIVE_RE.search("get louder") is None
    assert _STRING_DIRECTIVE_RE.search("get ready") is None
    for ok_dir in ("get.", "sourd.", "1. sourd.", "avec sourd.", "sans les sourdines", "via il sordino", "sord. via"):
        assert _STRING_DIRECTIVE_RE.search(ok_dir) is not None, f"B04 missed {ok_dir!r}"
