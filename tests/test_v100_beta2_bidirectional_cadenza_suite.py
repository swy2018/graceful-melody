"""v1.0.0-beta2 Regression Suite: Master-Staff Bidirectional Sync, Cadenza/Anacrusis Audit & 8vb/5-String Range Precision."""

from __future__ import annotations

from pathlib import Path

import pytest
from lxml import etree

from symscore.ops import split_score
from symscore.orchestra_librarian import diff_score_vs_part
from symscore.orchestra_v092 import audit_score_consistency, sync_structural_marks
from symscore.orchestra_v093 import analyze_orchestral_instrumentation
from symscore.orchestra_v094 import auto_prepare_orchestral_score
from symscore.orchestra_v098 import apply_errata_fixes
from symscore.validator import parse_musicxml, validate_musicxml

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


def _assert_xsd(xml_bytes: bytes, label: str = "score", *, check_semantic: bool = True) -> None:
    doc = etree.fromstring(xml_bytes)
    if _XSD is not None:
        assert _XSD.validate(doc), f"{label} MusicXML 4.0 XSD failed: {_XSD.error_log}"
    if check_semantic:
        rep = validate_musicxml(xml_bytes)
        assert rep.error_count == 0, f"{label} validation failed: {[(i.severity, i.code, i.message) for i in rep.issues if i.severity == 'error'][:5]}"


def _make_orchestral_master_system_score() -> bytes:
    """Standard full score where system-wide rehearsals, tempo marks, and global meter live ONLY on P1 (top staff)."""
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Clarinet in Bb</part-name></score-part>
    <score-part id="P3"><part-name>Violin 1</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction placement="above" system="only-top">
        <direction-type><words font-weight="bold">Allegro con brio</words></direction-type>
        <direction-type><metronome><beat-unit>half</beat-unit><per-minute>108</per-minute></metronome></direction-type>
        <sound tempo="216"/>
      </direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <direction placement="above">
        <direction-type><words>rit.</words></direction-type>
      </direction>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type></direction>
      <direction placement="above" system="only-top">
        <direction-type><words>Adagio.</words></direction-type>
        <sound tempo="71"/>
      </direction>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
    <measure number="3">
      <direction placement="above"><direction-type><rehearsal>B</rehearsal></direction-type></direction>
      <direction placement="above" system="only-top">
        <direction-type><words>Bewegter</words></direction-type>
      </direction>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>
        <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <!-- Deliberately omits <time> 3/4 so master-staff global meter inheritance is exercised! -->
      <note><pitch><step>F</step><alter>1</alter><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
    <measure number="3">
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
  </part>
  <part id="P3">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction placement="above"><direction-type><words>div.</words></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
    <measure number="3">
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
  </part>
</score-partwise>"""


def test_master_staff_inheritance_split_diff_and_errata_fixes(tmp_path: Path):
    full_score = _make_orchestral_master_system_score()
    # P2 intentionally omits <time> 3/4 in m.2 to test master-staff global meter inheritance!
    _assert_xsd(full_score, "base_master_system", check_semantic=False)

    parts = split_score(full_score, tmp_path / "parts")
    assert len(parts) == 3

    # 1. Every freshly split part (including transposing Clarinet and Violin with local 'div.')
    #    MUST yield ZERO false errata diffs and ZERO destructive errata fixes!
    for sp in parts:
        p_bytes = sp.output_path.read_bytes()
        _assert_xsd(p_bytes, f"split_{sp.part_id}")
        rep = diff_score_vs_part(full_score, p_bytes, part_id=sp.part_id)
        assert len(rep.items) == 0, f"Unexpected false errata on freshly split {sp.part_id}: {rep.to_dict()}"
        fixed_xml, f_meta = apply_errata_fixes(full_score, p_bytes, target_part_id=sp.part_id)
        _assert_xsd(fixed_xml, f"noop_fix_{sp.part_id}")
        assert f_meta["total_fixes_applied"] == 0, f"Unexpected destructive fix on {sp.part_id}: {f_meta}"
        assert f_meta["after_errata_count"] == 0

    # 2. Damage Clarinet in Bb part: strip [A], [B], Adagio., Bewegter, and 3/4 time in m.2
    cl_bytes = parts[1].output_path.read_bytes()
    cl_rt = parse_musicxml(cl_bytes)
    m2 = cl_rt.find("./part/measure[@number='2']")
    for d in list(m2.findall("./direction")):
        m2.remove(d)
    for t in list(m2.findall("./attributes/time")):
        t.getparent().remove(t)
    m3 = cl_rt.find("./part/measure[@number='3']")
    for d in list(m3.findall("./direction")):
        m3.remove(d)
    damaged_cl = etree.tostring(cl_rt, encoding="utf-8", xml_declaration=True)

    dmg_rep = diff_score_vs_part(full_score, damaged_cl, part_id="P2")
    dmg_cats = {it.category for it in dmg_rep.items}
    assert "rehearsal_mark" in dmg_cats
    assert "time_signature" in dmg_cats
    assert "expression_tempo" in dmg_cats
    assert dmg_rep.counts_by_severity["P0"] >= 3

    # apply_errata_fixes MUST restore master [A]/[B], 3/4 meter, Adagio.+tempo=71, and Bewegter -> 0 residual errata!
    repaired_cl, rep_meta = apply_errata_fixes(full_score, damaged_cl, target_part_id="P2")
    _assert_xsd(repaired_cl, "repaired_cl")
    assert rep_meta["after_errata_count"] == 0, f"Residual errata after repair: {diff_score_vs_part(full_score, repaired_cl, part_id='P2').to_dict()}"
    rep_rt = etree.fromstring(repaired_cl)
    assert [r.text for r in rep_rt.findall(".//rehearsal")] == ["A", "B"]
    assert rep_rt.findtext("./part/measure[@number='2']/attributes/time/beats") == "3"
    all_words = [(w.text or "").strip() for w in rep_rt.findall(".//words")]
    assert "Adagio." in all_words and "Bewegter" in all_words

    # 3. Wrong tempo word on Violin 1 ('Lento' instead of 'Adagio.') MUST be replaced cleanly while preserving local 'div.'!
    vln_bytes = parts[2].output_path.read_bytes()
    vln_rt = parse_musicxml(vln_bytes)
    for w in vln_rt.findall("./part/measure[@number='2']//words"):
        if (w.text or "").strip() == "Adagio.":
            w.text = "Lento"
    wrong_vln = etree.tostring(vln_rt, encoding="utf-8", xml_declaration=True)
    fixed_vln, v_meta = apply_errata_fixes(full_score, wrong_vln, target_part_id="P3")
    _assert_xsd(fixed_vln, "fixed_vln")
    assert v_meta["after_errata_count"] == 0
    v_words = [(w.text or "").strip() for w in etree.fromstring(fixed_vln).findall(".//words")]
    assert "Adagio." in v_words and "Lento" not in v_words and "div." in v_words

    # 4. sync_structural_marks (B02): MUST copy ALL tempo directions + standalone <sound tempo> in EXACT chronological order
    #    (NOT reversed!), strip xs:IDs across P2..Pn, normalize staff=1/voice, and preserve rescaled beat-3 offset!
    dual_tempo = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Oboe 1</part-name></score-part>
    <score-part id="P3"><part-name>Clarinet in Bb</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction id="dir-t1"><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>120</per-minute></metronome></direction-type><voice>1</voice><staff>1</staff><sound tempo="120"/></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <direction id="dir-t2"><direction-type><words>Piu mosso</words></direction-type><sound tempo="144"/></direction>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
      <sound id="snd-t3" tempo="160"/>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P3">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    synced_xml, _ = sync_structural_marks(dual_tempo)
    _assert_xsd(synced_xml, "dual_tempo_synced")
    s_rt = etree.fromstring(synced_xml)
    # Exact chronological order ['120', '144', '160'] (NOT reversed!) AND rescaled offsets (div=4 -> 8, 12; div=1 -> 2, 3)!
    p2_m1 = s_rt.find("./part[@id='P2']/measure[@number='1']")
    assert [s.get("tempo") for s in p2_m1.findall(".//sound[@tempo]")] == ["120", "144", "160"]
    p2_dirs = p2_m1.findall("./direction")
    assert p2_dirs[0].find("./offset") is None
    assert p2_dirs[1].findtext("./offset") == "8" and p2_dirs[1].find("./offset").get("sound") == "yes"
    assert p2_m1.find("./sound[@tempo='160']/offset").text == "12"
    p3_m1 = s_rt.find("./part[@id='P3']/measure[@number='1']")
    assert [s.get("tempo") for s in p3_m1.findall(".//sound[@tempo]")] == ["120", "144", "160"]
    assert p3_m1.find("./sound[@tempo='160']/offset").text == "3"


def test_unanimous_anacrusis_complementary_final_and_cadenza_audit():
    # Positive: 3-part 2/2 score with unanimous 1-quarter pickup in m.1 (NO implicit="yes"),
    # unanimous 10-quarter cadenza bar with fermata in m.2 (P3 has whole-measure rest!),
    # and complementary 3-quarter final bar in m.3 -> MUST report 0 BEAT_SUM_MISMATCH!
    valid_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Oboe 1</part-name></score-part>
    <score-part id="P2"><part-name>Violin 1</part-name></score-part>
    <score-part id="P3"><part-name>Cello</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>2</beats><beat-type>2</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>6</duration><voice>1</voice><type>whole</type><dot/></note>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><notations><fermata type="upright"/></notations></note>
    </measure>
    <measure number="3">
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>2</beats><beat-type>2</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>6</duration><voice>1</voice><type>whole</type><dot/></note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><notations><fermata type="upright"/></notations></note>
    </measure>
    <measure number="3">
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
  </part>
  <part id="P3">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>2</beats><beat-type>2</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice><notations><fermata type="upright"/></notations></note>
    </measure>
    <measure number="3">
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
  </part>
</score-partwise>"""
    _assert_xsd(valid_xml, "valid_anacrusis_cadenza")
    aud_ok = audit_score_consistency(valid_xml)
    assert not any(i["code"] == "BEAT_SUM_MISMATCH" for i in aud_ok["issues"]), f"False beat mismatch: {aud_ok['issues']}"
    assert aud_ok["status"] == "clean"

    # Negative 1: Discordant bar 1 (P1=1q, P2=2q) MUST still trigger BEAT_SUM_MISMATCH!
    rt_disc = parse_musicxml(valid_xml)
    rt_disc.find("./part[@id='P2']/measure[@number='1']/note/duration").text = "2"
    aud_disc = audit_score_consistency(etree.tostring(rt_disc, encoding="utf-8", xml_declaration=True))
    assert any(i["code"] == "BEAT_SUM_MISMATCH" and i["bar"] == 1 for i in aud_disc["issues"])

    # Negative 2: Extended bar 2 WITHOUT any fermata or cadenza label MUST still trigger BEAT_SUM_MISMATCH!
    rt_noferm = parse_musicxml(valid_xml)
    for f_el in list(rt_noferm.findall(".//fermata")):
        nt = f_el.getparent()
        nt.remove(f_el)
        if len(nt) == 0:
            nt.getparent().remove(nt)
    aud_nf = audit_score_consistency(etree.tostring(rt_noferm, encoding="utf-8", xml_declaration=True))
    assert any(i["code"] == "BEAT_SUM_MISMATCH" and i["bar"] == 2 for i in aud_nf["issues"])

    # Negative 3: Unanimous SHORT mid-piece bar (3q in 4/4 on bar 2) MUST still trigger BEAT_SUM_MISMATCH!
    short_mid = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin 1</part-name></score-part>
    <score-part id="P2"><part-name>Violin 2</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>D</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note></measure>
    <measure number="3"><note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
  <part id="P2">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>B</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note></measure>
    <measure number="3"><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    aud_sm = audit_score_consistency(short_mid)
    assert len([i for i in aud_sm["issues"] if i["code"] == "BEAT_SUM_MISMATCH" and i["bar"] == 2]) == 2


def test_clef_octave_change_and_modern_orchestral_contrabass_horn_ranges():
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Horn 2 in F</part-name></score-part>
    <score-part id="P2"><part-name>Contrabass</part-name></score-part>
    <score-part id="P3"><part-name>Contrabass</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>
        <transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes>
      <!-- Low orchestral Horn written C2 (MIDI 36) -> playable, 0 warning! -->
      <note><pitch><step>C</step><octave>2</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <!-- Brahms-4 style Contrabass: clef-octave-change=-1, NO <transpose>, XML sounding C1 -> written C2! -->
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>F</sign><line>4</line><clef-octave-change>-1</clef-octave-change></clef></attributes>
      <note><pitch><step>C</step><octave>1</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <!-- Mid-piece switch to normal tenor clef C4 (no clef-octave-change -> resets to 0!) -->
    <measure number="2">
      <attributes><clef><sign>C</sign><line>4</line></clef></attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P3">
    <!-- Beethoven-5 style Contrabass: <transpose><octave-change>-1</octave-change></transpose>, written D2 -> sounding D1! -->
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>F</sign><line>4</line></clef><transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>-1</octave-change></transpose></attributes>
      <note><pitch><step>D</step><octave>2</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    _assert_xsd(xml, "clef_oct_ranges")
    info = analyze_orchestral_instrumentation(xml)
    assert info["range_warnings_count"] == 0, f"Unexpected range warnings: {info['range_warnings']}"
    by_id = {p["part_id"]: p for p in info["parts"]}
    assert by_id["P2"]["written_low"] == "C2" and by_id["P2"]["concert_low"] == "C1"
    assert by_id["P2"]["written_high"] == "C4" and by_id["P2"]["concert_high"] == "C4"
    assert by_id["P3"]["written_low"] == "D2" and by_id["P3"]["concert_low"] == "D1"

    # Negative: Genuinely extreme Horn G6 and sub-C2 Contrabass B1 MUST still warn!
    rt_bad = parse_musicxml(xml)
    rt_bad.find("./part[@id='P1']/measure[@number='2']/note/pitch/octave").text = "6"
    rt_bad.find("./part[@id='P3']/measure[@number='1']/note/pitch/step").text = "B"
    rt_bad.find("./part[@id='P3']/measure[@number='1']/note/pitch/octave").text = "1"
    bad_info = analyze_orchestral_instrumentation(etree.tostring(rt_bad, encoding="utf-8", xml_declaration=True))
    assert bad_info["range_warnings_count"] == 2
    warn_by_id = {w["part_id"]: w for w in bad_info["range_warnings"]}
    assert warn_by_id["P1"]["above_standard"] is True
    assert warn_by_id["P3"]["below_standard"] is True


@pytest.mark.skipif(not (ORCH_DATA / "Beethoven,_Ludwig_van/Symphony_No.5,_Op.67/1/Beethoven_Op.67_1.mxl").is_file(), reason="Local CC0 symphony corpus unavailable")
def test_real_symphonies_stage_ready_and_zero_false_errata(tmp_path: Path):
    b5_raw = (ORCH_DATA / "Beethoven,_Ludwig_van/Symphony_No.5,_Op.67/1/Beethoven_Op.67_1.mxl").read_bytes()
    b5_xml = etree.tostring(parse_musicxml(b5_raw), encoding="utf-8", xml_declaration=True)
    prep_b5, meta_b5 = auto_prepare_orchestral_score(b5_xml)
    assert meta_b5["after_score"] == 100
    assert meta_b5["after_grade"] == "STAGE_READY"
    _assert_xsd(prep_b5, "beethoven5_prepared")

    # Split original Beethoven 5 -> Clarinet (P5) & Violin 1 (P14) MUST have 0 false errata & 0 errata fixes
    b5_parts = split_score(b5_xml, tmp_path / "b5_parts", part_filter=["P5", "P14"])
    for sp in b5_parts:
        pb = sp.output_path.read_bytes()
        assert len(diff_score_vs_part(b5_xml, pb, part_id=sp.part_id).items) == 0
        _, em = apply_errata_fixes(b5_xml, pb, target_part_id=sp.part_id)
        assert em["total_fixes_applied"] == 0

    # Bruckner 5 Mvt 1 (25 parts, 511 bars, 25 master rehearsal marks!): 0 -> 100 STAGE_READY & 0 false errata on split!
    bk5_raw = (ORCH_DATA / "Bruckner,_Anton/Symphony_No.5,_WAB.105/1/Bruckner_WAB.105_1.mxl").read_bytes()
    bk5_xml = etree.tostring(parse_musicxml(bk5_raw), encoding="utf-8", xml_declaration=True)
    _, meta_bk5 = auto_prepare_orchestral_score(bk5_xml)
    assert meta_bk5["after_score"] == 100
    assert meta_bk5["after_grade"] == "STAGE_READY"
    bk5_parts = split_score(bk5_xml, tmp_path / "bk5_parts", part_filter=["P5"])
    pb_bk5 = bk5_parts[0].output_path.read_bytes()
    assert len(diff_score_vs_part(bk5_xml, pb_bk5, part_id="P5").items) == 0
    _, em_bk5 = apply_errata_fixes(bk5_xml, pb_bk5, target_part_id="P5")
    assert em_bk5["total_fixes_applied"] == 0


def test_v100_beta2_blind_audit_regressions(tmp_path: Path):
    """Comprehensive regression suite covering Round-1 blind audit findings B03-B07."""
    # B03 + B04 + B05:
    # (a) Mid-measure master tempo repaired onto a whole-rest part MUST set <offset sound="yes"> -> 0 residual errata!
    # (b) Combined <rehearsal>+<words> (without metronome/sound) restored cleanly; already-present local rehearsal NOT corrupted!
    # (c) Multi-staff Piano master with <staff>2</staff> normalized to staff=1 (idempotent, no staff=2 leak into 1-staff part!)
    # (d) Local non-tempo technique <words>con sord.</words> sharing a stale <sound tempo> is PRESERVED when tempo is pruned!
    master_edge = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Piano</part-name></score-part>
    <score-part id="P2"><part-name>Violin 1</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>
        <clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
      <direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type><direction-type><words>Allegro</words></direction-type><staff>2</staff></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><staff>1</staff></note>
      <direction placement="above"><direction-type><words>Piu mosso</words></direction-type><sound tempo="152"/></direction>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><staff>1</staff></note>
      <backup><duration>8</duration></backup>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
    </measure>
    <measure number="2">
      <direction placement="above"><direction-type><rehearsal>B</rehearsal></direction-type><direction-type><words>Adagio</words></direction-type><sound tempo="66"/></direction>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
      <backup><duration>8</duration></backup>
      <note><pitch><step>G</step><octave>2</octave></pitch><duration>8</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><rest/><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <!-- P2 already has local [B] rehearsal AND local Allegro+dynamics on beat 1! -->
      <direction placement="above"><direction-type><rehearsal>B</rehearsal></direction-type></direction>
      <direction placement="above"><direction-type><words>Allegro</words></direction-type><direction-type><dynamics><f/></dynamics></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    _assert_xsd(master_edge, "master_edge")
    # Freshly split P2 MUST yield 0 errata & 0 fixes (no corruption from local [B] or Allegro+<f/>!)
    sp_edge = split_score(master_edge, tmp_path / "edge_parts", part_filter=["P2"])[0]
    p2_clean = sp_edge.output_path.read_bytes()
    _assert_xsd(p2_clean, "p2_clean_split")
    assert len(diff_score_vs_part(master_edge, p2_clean, part_id="P2").items) == 0
    _, meta_noop = apply_errata_fixes(master_edge, p2_clean, target_part_id="P2")
    assert meta_noop["total_fixes_applied"] == 0 and meta_noop["after_errata_count"] == 0

    # Damaged P2: strip ALL m.1 directions (missing [A]+Allegro AND mid-bar Piu mosso tempo=152 on whole-rest bar!)
    # AND inject a local <words>con sord.</words> carrying a stale <sound tempo="99"/> -> con sord. MUST survive!
    p2_rt = parse_musicxml(p2_clean)
    m1 = p2_rt.find("./part/measure[@number='1']")
    for d in list(m1.findall("./direction")):
        m1.remove(d)
    cs_dir = etree.Element("direction", placement="above")
    etree.SubElement(etree.SubElement(cs_dir, "direction-type"), "words").text = "con sord."
    etree.SubElement(cs_dir, "sound", tempo="99")
    m1.insert(1, cs_dir)
    p2_dmg = etree.tostring(p2_rt, encoding="utf-8", xml_declaration=True)

    fixed_p2, rep_p2 = apply_errata_fixes(master_edge, p2_dmg, target_part_id="P2")
    _assert_xsd(fixed_p2, "fixed_p2_b03_b05")
    frt = etree.fromstring(fixed_p2)
    # No invalid <staff>2</staff> copied into 1-staff Violin 1!
    assert all((st.text or "").strip() == "1" for st in frt.findall(".//direction/staff"))
    # Mid-bar Piu mosso on whole-rest bar has <offset sound="yes">4</offset>!
    piu_dir = next(d for d in frt.findall("./part/measure[@number='1']/direction") if any((w.text or "") == "Piu mosso" for w in d.findall(".//words")))
    assert piu_dir.find("./offset") is not None and piu_dir.find("./offset").get("sound") == "yes"
    # Combined <rehearsal>A</rehearsal> + <words>Allegro</words> BOTH restored, AND local 'con sord.' preserved!
    m1_words = [(w.text or "").strip() for w in frt.findall("./part/measure[@number='1']//words")]
    assert "Allegro" in m1_words and "Piu mosso" in m1_words and "con sord." in m1_words
    assert frt.findtext("./part/measure[@number='1']//rehearsal") == "A"
    # Idempotency check under tag_rehearsal_layer=True (zero infinite loop / zero duplicate rehearsals!)
    reh_once, _ = apply_errata_fixes(master_edge, p2_dmg, target_part_id="P2", categories=["rehearsal_mark"], tag_rehearsal_layer=True)
    reh_twice, meta_twice = apply_errata_fixes(master_edge, reh_once, target_part_id="P2", categories=["rehearsal_mark"], tag_rehearsal_layer=True)
    assert meta_twice["total_fixes_applied"] == 0
    assert [r.text for r in etree.fromstring(reh_twice).findall("./part/measure[@number='1']//rehearsal")] == ["A"]

    # B06: Single broken playing part behind N-1 whole-measure rests MUST NOT be hidden!
    single_broken = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin 1</part-name></score-part>
    <score-part id="P2"><part-name>Violin 2</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <!-- Broken 3q in 4/4 while P2 has whole-measure rest -> MUST NOT be exempted as unanimous pickup! -->
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
    <measure number="2">
      <!-- Broken 5q with bare fermata while P2 has whole-measure rest -> MUST NOT be exempted as unanimous cadenza! -->
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type><notations><fermata type="upright"/></notations></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="2">
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice><notations><fermata type="upright"/></notations></note>
    </measure>
  </part>
</score-partwise>"""
    aud_sb = audit_score_consistency(single_broken)
    beat_bars = {i["bar"] for i in aud_sb["issues"] if i["code"] == "BEAT_SUM_MISMATCH"}
    assert beat_bars == {1, 2}, f"B06 failed to catch single-part beat errors behind whole rests: {aud_sb['issues']}"
    val_sb = validate_musicxml(single_broken)
    assert any(i.severity == "error" and i.code == "measure_duration_mismatch" and i.measure_number == "2" for i in val_sb.issues)

    # B07: Tenor voice (treble-8vb G/2/-1) and 2-staff Piano (RH 8va clef, LH no explicit clef) MUST NOT falsely shift!
    tenor_piano = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Tenor</part-name></score-part>
    <score-part id="P2"><part-name>Piano</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line><clef-octave-change>-1</clef-octave-change></clef></attributes>
      <!-- Sounding G4 (MIDI 67, comfortably inside Tenor B2-D5 = 47..74!) -->
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>
        <clef number="1"><sign>G</sign><line>2</line><clef-octave-change>1</clef-octave-change></clef></attributes>
      <note><pitch><step>C</step><octave>6</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
      <backup><duration>4</duration></backup>
      <!-- LH A0 (MIDI 21, lowest legal Piano key!) must NOT inherit RH +1 clef-octave-change -> A-1! -->
      <note><pitch><step>A</step><octave>0</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
    </measure>
  </part>
</score-partwise>"""
    _assert_xsd(tenor_piano, "tenor_piano_b07")
    tp_info = analyze_orchestral_instrumentation(tenor_piano)
    assert tp_info["range_warnings_count"] == 0, f"B07 false range warning on Tenor/Piano: {tp_info['range_warnings']}"


    # R2-01 & R2-02: Word-boundary tempo matcher NEVER touches 'con spirito'/'baritone';
    # combined <rehearsal>A</rehearsal><words>Lento</words> on part replaces stale 'Lento' -> 'Allegro' with 0 residual errata!
    from symscore.ops import _words_is_tempo_marking

    assert _words_is_tempo_marking("con spirito") is False
    assert _words_is_tempo_marking("spiritoso") is False
    assert _words_is_tempo_marking("baritone horn") is False
    assert _words_is_tempo_marking("rit.") is True
    assert _words_is_tempo_marking("Piu mosso") is True

    r2_score = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Violin 1</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><rehearsal>A</rehearsal></direction-type><direction-type><words>Allegro</words></direction-type><sound tempo="120"/></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><words>con spirito</words></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    r2_part = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin 1</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><rehearsal>A</rehearsal></direction-type><direction-type><words>Lento</words></direction-type><sound tempo="120"/></direction>
      <direction><direction-type><words>con spirito</words></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    r2_fixed, r2_meta = apply_errata_fixes(r2_score, r2_part, target_part_id="P2", categories=["tempo"])
    _assert_xsd(r2_fixed, "r2_combined_reh_tempo_fixed")
    assert r2_meta["after_errata_count"] == 0, f"R2-02 residual errata: {diff_score_vs_part(r2_score, r2_fixed, part_id='P2').to_dict()}"
    r2_rt = etree.fromstring(r2_fixed)
    assert [r.text for r in r2_rt.findall(".//rehearsal")] == ["A"]
    r2_words = sorted((w.text or "").strip() for w in r2_rt.findall(".//words"))
    assert r2_words == ["Allegro", "con spirito"]
