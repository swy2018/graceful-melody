"""v1.0.0-beta5 Regression Suite — Symphonic Form Rules, Baroque Concert Oboe d'amore & Auto-Prepare XSD Hygiene:
1. Rule A: Same-meter mid-movement light-light double barline preserves opening pickup; light-heavy & meter changes reset it.
2. Rule B1: New-section meter-change anacrusis after right split barline (incl. equal-duration 3/2 -> 6/4 Beethoven 9 Finale).
3. Rule B2: Unanimous orchestral fermata + right backward-repeat ending immediately before a new-meter section (Beethoven 6/3).
4. Rule C: Unanimous attacca + light-light final-measure split handoff (Bach B Minor Mass BWV 232/07a).
5. Rule D: Unanimous Da Capo final-measure returning directly to m.1's opening pickup (Beethoven 8/3) with strict meter parity.
6. Untransposed Baroque Oboe d'amore (concert pitch G3 = MIDI 55) vs transposed Oboe d'amore in A (written floor Bb3 = MIDI 58).
7. One-click `auto_prepare_orchestral_score` Step-5 MusicXML 4.0 XSD hygiene guarantee across real masterworks.
"""

from __future__ import annotations

from pathlib import Path
import zipfile

import pytest
from lxml import etree

from symscore.orchestra_v092 import audit_score_consistency
from symscore.orchestra_v093 import analyze_orchestral_instrumentation
from symscore.orchestra_v094 import auto_prepare_orchestral_score
from symscore.orchestra_v097 import audit_orchestral_playability
from symscore.validator import validate_musicxml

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


def _load_mxl_xml(path: Path) -> bytes:
    with zipfile.ZipFile(path, "r") as zf:
        for name in zf.namelist():
            if name.endswith((".xml", ".musicxml")) and not name.startswith("META-INF/"):
                return zf.read(name)
    raise RuntimeError(f"No MusicXML inside {path}")


def _two_part_score(p1_measures: str, p2_measures: str) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Violoncello</part-name></score-part>
  </part-list>
  <part id="P1">{p1_measures}</part>
  <part id="P2">{p2_measures}</part>
</score-partwise>""".encode("utf-8")


def _note(step: str, octave: int, dur: int, ntype: str) -> str:
    return (
        f"<note><pitch><step>{step}</step><octave>{octave}</octave></pitch>"
        f"<duration>{dur}</duration><voice>1</voice><type>{ntype}</type></note>"
    )


def _m_attrs(div: int, beats: int, btype: int, clef_sign: str = "G", clef_line: int = 2) -> str:
    return (
        f"<attributes><divisions>{div}</divisions><key><fifths>0</fifths></key>"
        f"<time><beats>{beats}</beats><beat-type>{btype}</beat-type></time>"
        f"<clef><sign>{clef_sign}</sign><line>{clef_line}</line></clef></attributes>"
    )


def _err_and_beat_counts(xml_bytes: bytes) -> tuple[int, int]:
    vr = validate_musicxml(xml_bytes)
    verr = sum(1 for i in vr.issues if i.severity == "error")
    cr = audit_score_consistency(xml_bytes)
    bs = sum(1 for i in cr["issues"] if i["code"] == "BEAT_SUM_MISMATCH")
    return verr, bs


def test_rule_a_light_light_preserves_pickup_but_light_heavy_and_meter_change_reset():
    # Positive: 1q pickup in 3/4 -> full bar with light-light double barline -> complementary 2q final bar
    def _build(mid_barline: str, change_meter_after: bool = False) -> bytes:
        bar3_time = "<attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>" if change_meter_after else ""
        bar3_dur = _note("C", 4, 2, "half") + _note("D", 4, 1, "quarter") if change_meter_after else _note("C", 4, 2, "half")
        p = (
            f'<measure number="0" implicit="yes">{_m_attrs(1, 3, 4)}{_note("C", 5, 1, "quarter")}</measure>'
            f'<measure number="1">{_note("D", 5, 2, "half")}{_note("E", 5, 1, "quarter")}{mid_barline}</measure>'
            f'<measure number="2">{bar3_time}{bar3_dur}</measure>'
        )
        return _two_part_score(p, p)

    # 1) light-light double barline in same 3/4 preserves opening pickup -> 0 errors, 0 BEAT_SUM_MISMATCH
    ok_xml = _build('<barline location="right"><bar-style>light-light</bar-style></barline>')
    assert _err_and_beat_counts(ok_xml) == (0, 0)

    # 2) light-heavy section terminator resets pickup -> short final bar MUST be flagged
    heavy_xml = _build('<barline location="right"><bar-style>light-heavy</bar-style></barline>')
    verr, bs = _err_and_beat_counts(heavy_xml)
    assert verr > 0 and bs > 0

    # 3) light-light followed by equal-duration meter change (3/4 -> 6/8) resets pickup -> short final 2q in 6/8 MUST be flagged!
    # Also assert truncated final bar directly at meter change (F03) MUST be flagged!
    meter_xml = _build('<barline location="right"><bar-style>light-light</bar-style></barline>', change_meter_after=True)
    verr_f03, bs_f03 = _err_and_beat_counts(meter_xml)
    assert verr_f03 > 0 and bs_f03 > 0

    p_reset = (
        f'<measure number="0" implicit="yes">{_m_attrs(2, 3, 4)}{_note("C", 5, 2, "quarter")}</measure>'
        f'<measure number="1">{_note("D", 5, 4, "half")}{_note("E", 5, 2, "quarter")}'
        f'<barline location="right"><bar-style>light-light</bar-style></barline></measure>'
        f'<measure number="2"><attributes><time><beats>6</beats><beat-type>8</beat-type></time></attributes>'
        f'{_note("F", 5, 6, "half")}</measure>'
        f'<measure number="3">{_note("G", 5, 4, "half")}</measure>'
    )
    verr_m, bs_m = _err_and_beat_counts(_two_part_score(p_reset, p_reset))
    assert verr_m > 0 and bs_m > 0


def test_rule_b1_equal_duration_meter_change_anacrusis_3_2_to_6_4_and_guards():
    # Positive: 3/2 (6q) -> light-light -> 6/4 (also 6q, DIFFERENT meter!) with 2q unanimous anacrusis (Beethoven 9/4 m.657)
    p_ok = (
        f'<measure number="1">{_m_attrs(1, 3, 2)}{_note("C", 5, 2, "half")}{_note("D", 5, 2, "half")}{_note("E", 5, 2, "half")}'
        f'<barline location="right"><bar-style>light-light</bar-style></barline></measure>'
        f'<measure number="2"><attributes><time><beats>6</beats><beat-type>4</beat-type></time></attributes>'
        f'{_note("F", 5, 2, "half")}</measure>'
        f'<measure number="3">{_note("G", 5, 2, "half")}{_note("A", 5, 2, "half")}{_note("B", 5, 2, "half")}</measure>'
    )
    assert _err_and_beat_counts(_two_part_score(p_ok, p_ok)) == (0, 0)

    # Guard 1: Restated SAME meter (3/2 -> 3/2) after light-light with short bar MUST still flag
    p_same = (
        f'<measure number="1">{_m_attrs(1, 3, 2)}{_note("C", 5, 2, "half")}{_note("D", 5, 2, "half")}{_note("E", 5, 2, "half")}'
        f'<barline location="right"><bar-style>light-light</bar-style></barline></measure>'
        f'<measure number="2"><attributes><time><beats>3</beats><beat-type>2</beat-type></time></attributes>'
        f'{_note("F", 5, 2, "half")}</measure>'
    )
    verr1, bs1 = _err_and_beat_counts(_two_part_score(p_same, p_same))
    assert verr1 > 0 and bs1 > 0

    # Guard 2: Meter change (3/2 -> 6/4) WITHOUT preceding right split barline MUST still flag
    p_nobar = (
        f'<measure number="1">{_m_attrs(1, 3, 2)}{_note("C", 5, 2, "half")}{_note("D", 5, 2, "half")}{_note("E", 5, 2, "half")}</measure>'
        f'<measure number="2"><attributes><time><beats>6</beats><beat-type>4</beat-type></time></attributes>'
        f'{_note("F", 5, 2, "half")}</measure>'
    )
    verr2, bs2 = _err_and_beat_counts(_two_part_score(p_nobar, p_nobar))
    assert verr2 > 0 and bs2 > 0

    # Guard 3: Non-unanimous short bar on meter change (P1 short 2q, P2 full 6q) MUST still flag
    p2_full = (
        f'<measure number="1">{_m_attrs(1, 3, 2)}{_note("C", 3, 2, "half")}{_note("D", 3, 2, "half")}{_note("E", 3, 2, "half")}'
        f'<barline location="right"><bar-style>light-light</bar-style></barline></measure>'
        f'<measure number="2"><attributes><time><beats>6</beats><beat-type>4</beat-type></time></attributes>'
        f'{_note("F", 3, 2, "half")}{_note("G", 3, 2, "half")}{_note("A", 3, 2, "half")}</measure>'
        f'<measure number="3">{_note("G", 3, 2, "half")}{_note("A", 3, 2, "half")}{_note("B", 3, 2, "half")}</measure>'
    )
    verr3, bs3 = _err_and_beat_counts(_two_part_score(p_ok, p2_full))
    assert verr3 > 0 and bs3 > 0


def test_rule_b2_fermata_backward_repeat_before_new_meter_and_guards():
    # Positive: Beethoven 6/3 m.205 (2/4 short bar with fermata + backward repeat) before m.206 (3/4 anacrusis)
    def _build(bar2_body: str, bar2_bl: str) -> bytes:
        p = (
            f'<measure number="1">{_m_attrs(1, 2, 4)}{_note("C", 5, 2, "half")}</measure>'
            f'<measure number="2">{bar2_body}{bar2_bl}</measure>'
            f'<measure number="3"><attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>'
            f'{_note("E", 5, 1, "quarter")}</measure>'
            f'<measure number="4">{_note("F", 5, 2, "half")}{_note("G", 5, 1, "quarter")}</measure>'
        )
        return _two_part_score(p, p)

    ferm_note = (
        '<note><pitch><step>D</step><octave>5</octave></pitch>'
        '<duration>1</duration><voice>1</voice><type>quarter</type>'
        '<notations><fermata type="upright"/></notations></note>'
    )
    plain_note = _note("D", 5, 1, "quarter")
    rep_bl = '<barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>'
    heavy_bl = '<barline location="right"><bar-style>light-heavy</bar-style></barline>'

    # Positive: fermata + backward repeat before meter change -> 0 errors, 0 BEAT_SUM_MISMATCH
    assert _err_and_beat_counts(_build(ferm_note, rep_bl)) == (0, 0)

    # Guard 1: fermata + light-heavy WITHOUT repeat before meter change -> MUST flag
    v1, b1 = _err_and_beat_counts(_build(ferm_note, heavy_bl))
    assert v1 > 0 and b1 > 0

    # Guard 2: backward repeat WITHOUT fermata before meter change -> MUST flag
    v2, b2 = _err_and_beat_counts(_build(plain_note, rep_bl))
    assert v2 > 0 and b2 > 0


def test_rule_c_attacca_final_bar_split_and_guards():
    # Positive: final bar short (2q in 4/4) with light-light right barline + attacca direction (words only on P1!)
    p1 = (
        f'<measure number="1">{_m_attrs(1, 4, 4)}{_note("C", 5, 4, "whole")}</measure>'
        f'<measure number="2"><direction><direction-type><words>attacca subito</words></direction-type></direction>'
        f'{_note("D", 5, 2, "half")}<barline location="right"><bar-style>light-light</bar-style></barline></measure>'
    )
    p2 = (
        f'<measure number="1">{_m_attrs(1, 4, 4, "F", 4)}{_note("C", 3, 4, "whole")}</measure>'
        f'<measure number="2">{_note("G", 2, 2, "half")}<barline location="right"><bar-style>light-light</bar-style></barline></measure>'
    )
    assert _err_and_beat_counts(_two_part_score(p1, p2)) == (0, 0)

    # Guard 1: attacca words + light-heavy (NOT light-light) -> MUST flag
    v1, b1 = _err_and_beat_counts(_two_part_score(p1.replace("light-light", "light-heavy"), p2.replace("light-light", "light-heavy")))
    assert v1 > 0 and b1 > 0

    # Guard 2: light-light WITHOUT attacca words -> MUST flag
    v2, b2 = _err_and_beat_counts(_two_part_score(p1.replace("attacca subito", "Fine"), p2))
    assert v2 > 0 and b2 > 0

    # Guard 3: mid-movement (non-final) bar with light-light + attacca -> MUST flag
    p1_mid = p1 + f'<measure number="3">{_note("E", 5, 4, "whole")}</measure>'
    p2_mid = p2 + f'<measure number="3">{_note("C", 3, 4, "whole")}</measure>'
    v3, b3 = _err_and_beat_counts(_two_part_score(p1_mid, p2_mid))
    assert v3 > 0 and b3 > 0


def test_rule_d_dacapo_final_bar_and_strict_meter_parity_guards():
    # Positive: m.0 1q pickup in 3/4 -> mid-bar repeat resets active_pickup -> m.3 2q in 3/4 with Menuetto D.C.
    def _build(open_beats: int, open_btype: int, end_beats: int, end_btype: int, end_dur_xml: str, dc_xml: str) -> bytes:
        change_xml = (
            f"<attributes><time><beats>{end_beats}</beats><beat-type>{end_btype}</beat-type></time></attributes>"
            if (end_beats, end_btype) != (open_beats, open_btype)
            else ""
        )
        p = (
            f'<measure number="0" implicit="yes">{_m_attrs(2, open_beats, open_btype)}{_note("C", 5, 2, "quarter")}</measure>'
            f'<measure number="1">{_note("D", 5, 4, "half")}{_note("E", 5, 2, "quarter")}'
            f'<barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline></measure>'
            f'<measure number="2">{change_xml}{_note("F", 5, 4, "half")}{_note("G", 5, 2, "quarter")}</measure>'
            f'<measure number="3">{dc_xml}{end_dur_xml}</measure>'
        )
        return _two_part_score(p, p)

    dc_words = "<direction><direction-type><words>Menuetto D.C.</words></direction-type></direction>"
    dc_sound = '<direction><direction-type><words>al fine</words></direction-type><sound dacapo="yes"/></direction>'

    # Positive 1: words "Menuetto D.C."
    assert _err_and_beat_counts(_build(3, 4, 3, 4, _note("A", 5, 4, "half"), dc_words)) == (0, 0)
    # Positive 2: <sound dacapo="yes"/>
    assert _err_and_beat_counts(_build(3, 4, 3, 4, _note("A", 5, 4, "half"), dc_sound)) == (0, 0)

    # Guard 1: Cross-meter 6/8 (3q) opening pickup vs 3/4 (3q) final bar with D.C. -> MUST flag!
    v1, b1 = _err_and_beat_counts(_build(6, 8, 3, 4, _note("A", 5, 4, "half"), dc_words))
    assert v1 > 0 and b1 > 0

    # Guard 2: Non-complementary beat sum (1q + 1q != 3q) even with D.C. -> MUST flag!
    v2, b2 = _err_and_beat_counts(_build(3, 4, 3, 4, _note("A", 5, 2, "quarter"), dc_words))
    assert v2 > 0 and b2 > 0

    # Guard 3: Missing D.C. after active_pickup was closed by repeat -> MUST flag!
    v3, b3 = _err_and_beat_counts(_build(3, 4, 3, 4, _note("A", 5, 4, "half"), ""))
    assert v3 > 0 and b3 > 0

    # Positive 3: Solo-instrument opening pickup (P1 plays 1q, P2 has whole rest) + full-orchestra 2q complementary closing bar
    p1_solo = (
        f'<measure number="0" implicit="yes">{_m_attrs(2, 3, 4)}{_note("C", 5, 2, "quarter")}</measure>'
        f'<measure number="1">{_note("D", 5, 4, "half")}{_note("E", 5, 2, "quarter")}</measure>'
        f'<measure number="2">{_note("F", 5, 4, "half")}</measure>'
    )
    p2_rest = (
        f'<measure number="0" implicit="yes">{_m_attrs(2, 3, 4, "F", 4)}<note><rest measure="yes"/><duration>6</duration><voice>1</voice></note></measure>'
        f'<measure number="1">{_note("C", 3, 4, "half")}{_note("G", 2, 2, "quarter")}</measure>'
        f'<measure number="2">{_note("C", 3, 4, "half")}</measure>'
    )
    assert _err_and_beat_counts(_two_part_score(p1_solo, p2_rest)) == (0, 0)


def test_baroque_untransposed_oboe_damore_vs_transposed_in_a():
    def _oboe_xml(transposed: bool) -> bytes:
        tr_xml = "<transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose>" if transposed else ""
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Oboe d’amore</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions><key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
        {tr_xml}
      </attributes>
      <note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>""".encode("utf-8")

    # Concert-pitch Baroque Oboe d'amore (tr=0) playing G3 (MIDI 55): playable, 0 range warnings & 0 P0 playability errors
    inst_c = analyze_orchestral_instrumentation(_oboe_xml(transposed=False))
    assert inst_c["range_warnings"] == []
    _, play_c = audit_orchestral_playability(_oboe_xml(transposed=False))
    assert play_c["p0_out_of_range"] == 0

    # Transposed Oboe d'amore in A (tr=-3) with written G3 (sounding E3 = MIDI 52, impossible!): MUST warn P0!
    inst_t = analyze_orchestral_instrumentation(_oboe_xml(transposed=True))
    assert len(inst_t["range_warnings"]) == 1
    _, play_t = audit_orchestral_playability(_oboe_xml(transposed=True))
    assert play_t["p0_out_of_range"] >= 1


def test_auto_prepare_step5_sanitizes_musicxml40_xsd_quirks():
    raw = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute</part-name></score-part>
    <score-part id="P2"><part-name>Violoncello</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>2</divisions><key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <direction><direction-type><words>Allegro</words></direction-type><sound tempo="120"/><staff>1</staff></direction>
      <note>
        <pitch><step>C</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type>
        <notations><ornaments><trill-mark/><accidental-mark cautionary="yes">sharp</accidental-mark></ornaments></notations>
      </note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes>
        <divisions>2</divisions><key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>F</sign><line>4</line></clef>
      </attributes>
      <figured-bass><duration>2</duration></figured-bass>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    prepared, meta = auto_prepare_orchestral_score(raw)
    assert "sanitize_musicxml40_xsd" in meta["steps_applied"]
    doc = etree.fromstring(prepared)
    assert doc.findall(".//accidental-mark[@cautionary]") == []
    assert doc.findall(".//figured-bass") == []
    # F08: Explicitly verify <direction> child order (<staff> before <sound>) even when _XSD is absent!
    dir_tags = [c.tag for c in doc.find(".//part[@id='P1']/measure[@number='1']/direction") if isinstance(c.tag, str)]
    assert "staff" in dir_tags and "sound" in dir_tags and dir_tags.index("staff") < dir_tags.index("sound")
    if _XSD is not None:
        assert _XSD.validate(doc), f"Auto-prepared score failed MusicXML 4.0 XSD: {_XSD.error_log}"


def test_blind_audit_regressions_f01_through_f07():
    # F01: Non-implicit bar 1 with 1 short part behind N-1 whole rests must NOT set active_pickup/opening_pickup_val
    p1_f01 = (
        f'<measure number="1">{_m_attrs(1, 3, 4)}{_note("C", 5, 1, "quarter")}</measure>'
        f'<measure number="2">{_note("D", 5, 2, "half")}</measure>'
    )
    p2_f01 = (
        f'<measure number="1">{_m_attrs(1, 3, 4, "F", 4)}<note><rest measure="yes"/><duration>3</duration><voice>1</voice></note></measure>'
        f'<measure number="2">{_note("G", 2, 2, "half")}</measure>'
    )
    v_f01, b_f01 = _err_and_beat_counts(_two_part_score(p1_f01, p2_f01))
    assert v_f01 > 0 and b_f01 > 0

    # F02: Half-bar bar-0 pickup (2q in 4/4) with right barline must NOT self-match at i==0 and wipe active_pickup
    p_f02 = (
        f'<measure number="0" implicit="yes">{_m_attrs(1, 4, 4)}{_note("C", 5, 2, "half")}'
        f'<barline location="right"><bar-style>light-light</bar-style></barline></measure>'
        f'<measure number="1">{_note("D", 5, 4, "whole")}</measure>'
        f'<measure number="2">{_note("E", 5, 2, "half")}</measure>'
    )
    assert _err_and_beat_counts(_two_part_score(p_f02, p_f02)) == (0, 0)

    # F03: Rule B1 must NOT excuse a bar with right section-end barline or leak active_pickup past meter change
    p_f03_leak = (
        f'<measure number="1">{_m_attrs(1, 3, 4)}{_note("C", 5, 2, "half")}{_note("D", 5, 1, "quarter")}'
        f'<barline location="right"><bar-style>light-light</bar-style></barline></measure>'
        f'<measure number="2"><attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
        f'{_note("E", 5, 1, "quarter")}<barline location="right"><bar-style>light-heavy</bar-style></barline></measure>'
        f'<measure number="3">{_note("F", 5, 4, "whole")}</measure>'
        f'<measure number="4">{_note("G", 5, 2, "half")}{_note("A", 5, 1, "quarter")}</measure>'
    )
    v_f03, b_f03 = _err_and_beat_counts(_two_part_score(p_f03_leak, p_f03_leak))
    assert v_f03 > 0 and b_f03 > 0

    # F04: Normal-barline meter change (6/8->3/4, bar0->bar1 meter change, and split-pair across 6/8->3/4) must reset/reject!
    p_f04_norm = (
        f'<measure number="0" implicit="yes">{_m_attrs(2, 6, 8)}{_note("C", 5, 2, "quarter")}</measure>'
        f'<measure number="1"><attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>'
        f'{_note("D", 5, 4, "half")}{_note("E", 5, 2, "quarter")}</measure>'
        f'<measure number="2">{_note("F", 5, 4, "half")}</measure>'
    )
    v_f04a, b_f04a = _err_and_beat_counts(_two_part_score(p_f04_norm, p_f04_norm))
    assert v_f04a > 0 and b_f04a > 0

    p_f04_pair = (
        f'<measure number="1">{_m_attrs(2, 6, 8)}{_note("C", 5, 4, "half")}{_note("D", 5, 2, "quarter")}</measure>'
        f'<measure number="2">{_note("E", 5, 2, "quarter")}'
        f'<barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline></measure>'
        f'<measure number="3"><attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>'
        f'{_note("F", 5, 4, "half")}</measure>'
        f'<measure number="4">{_note("G", 5, 4, "half")}{_note("A", 5, 2, "quarter")}</measure>'
    )
    v_f04b, b_f04b = _err_and_beat_counts(_two_part_score(p_f04_pair, p_f04_pair))
    assert v_f04b > 0 and b_f04b > 0

    # F05: Rule B2 must reject forward-repeat + fermata AND ending-discontinue + fermata (backward repeat ONLY!)
    ferm_q = '<note><pitch><step>D</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type><notations><fermata type="upright"/></notations></note>'
    for bad_bl in (
        '<barline location="right"><repeat direction="forward"/></barline>',
        '<barline location="right"><ending number="2" type="discontinue"/></barline>',
    ):
        p_f05 = (
            f'<measure number="1">{_m_attrs(1, 2, 4)}{_note("C", 5, 2, "half")}</measure>'
            f'<measure number="2">{ferm_q}{bad_bl}</measure>'
            f'<measure number="3"><attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>{_note("E", 5, 2, "half")}{_note("F", 5, 1, "quarter")}</measure>'
        )
        v_f05, b_f05 = _err_and_beat_counts(_two_part_score(p_f05, p_f05))
        assert v_f05 > 0 and b_f05 > 0

    # F06: Additive meter parity (3+2/8 -> light-light -> 2+3/8 anacrusis) matches identically in validator & v092
    p_f06 = (
        f'<measure number="1"><attributes><divisions>2</divisions><key><fifths>0</fifths></key>'
        f'<time><beats>3+2</beats><beat-type>8</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
        f'{_note("C", 5, 4, "half")}{_note("D", 5, 1, "eighth")}'
        f'<barline location="right"><bar-style>light-light</bar-style></barline></measure>'
        f'<measure number="2"><attributes><time><beats>2+3</beats><beat-type>8</beat-type></time></attributes>'
        f'{_note("E", 5, 2, "quarter")}</measure>'
        f'<measure number="3">{_note("F", 5, 4, "half")}{_note("G", 5, 1, "eighth")}</measure>'
    )
    assert _err_and_beat_counts(_two_part_score(p_f06, p_f06)) == (0, 0)

    # F07 (O10a..O10d): Oboe d'amore untransposed ceiling E6 (88), MusicXML 3.1 <concert-score/> non-octave <transpose>,
    # <for-part> -> <transpose> switch, and multi-staff @number transposition!
    o10a = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Oboe d'amore</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <note><pitch><step>F</step><octave>6</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    assert len(analyze_orchestral_instrumentation(o10a)["range_warnings"]) == 1
    assert audit_orchestral_playability(o10a)[1]["p0_out_of_range"] == 1

    o10b = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Oboe d'amore</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>
    <transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>
    <note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    assert analyze_orchestral_instrumentation(o10b)["range_warnings"] == []
    assert audit_orchestral_playability(o10b)[1]["p0_out_of_range"] == 0

    o10c = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Oboe d'amore</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>
      <for-part><part-transpose><diatonic>0</diatonic><chromatic>0</chromatic></part-transpose></for-part></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <attributes><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>
      <note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    assert len(analyze_orchestral_instrumentation(o10c)["range_warnings"]) == 1

    o10d = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Oboe d'amore</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>
    <clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>G</sign><line>2</line></clef>
    <transpose number="1"><diatonic>0</diatonic><chromatic>0</chromatic></transpose>
    <transpose number="2"><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>
    <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
    <backup><duration>4</duration></backup>
    <note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
  </measure></part>
</score-partwise>"""
    assert len(analyze_orchestral_instrumentation(o10d)["range_warnings"]) == 1

    # R2-01: <senza-misura/> on P1 vs 4/4 on P2 MUST trigger TIME_SIG_MISMATCH in audit_score_consistency
    p1_sm = '<measure number="1"><attributes><divisions>1</divisions><time><senza-misura/></time><clef><sign>G</sign><line>2</line></clef></attributes>' + _note("C", 5, 4, "whole") + "</measure>"
    p2_44 = f'<measure number="1">{_m_attrs(1, 4, 4, "F", 4)}{_note("C", 3, 4, "whole")}</measure>'
    cr_sm = audit_score_consistency(_two_part_score(p1_sm, p2_44))
    assert any(i["code"] == "TIME_SIG_MISMATCH" for i in cr_sm["issues"])

    # R2-02: Explicit zero <transpose><chromatic>0</chromatic></transpose> + <clef-octave-change>-1</clef-octave-change> on Contrabass
    r2_cb = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Contrabass</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
    <clef><sign>F</sign><line>4</line><clef-octave-change>-1</clef-octave-change></clef>
    <transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose></attributes>
    <note><pitch><step>E</step><octave>1</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    assert analyze_orchestral_instrumentation(r2_cb)["range_warnings"] == []


@pytest.mark.skipif(not ORCH_DATA.is_dir(), reason="OpenScore Orchestra corpus not mounted")
def test_real_masterworks_beta5_stage_ready_and_strict_xsd():
    targets = [
        "Bach,_Johann_Sebastian/B_Minor_Mass,_BWV.232/01/Bach_BWV.232_01.mxl",
        "Bach,_Johann_Sebastian/B_Minor_Mass,_BWV.232/07a/Bach_BWV.232_07a.mxl",
        "Bach,_Johann_Sebastian/B_Minor_Mass,_BWV.232/12/Bach_BWV.232_12.mxl",
        "Beethoven,_Ludwig_van/Symphony_No.3,_Op.55/2/Beethoven_Op.55_2.mxl",
        "Beethoven,_Ludwig_van/Symphony_No.6,_Op.68/3/Beethoven_Op.68_3.mxl",
        "Beethoven,_Ludwig_van/Symphony_No.8,_Op.93/3/Beethoven_Op.93_3.mxl",
        "Beethoven,_Ludwig_van/Symphony_No.9,_Op.125/4/Beethoven_Op.125_4.mxl",
    ]
    checked = 0
    for rel in targets:
        p = ORCH_DATA / rel
        if not p.is_file():
            continue
        checked += 1
        xb = _load_mxl_xml(p)
        verr, bs = _err_and_beat_counts(xb)
        assert verr == 0, f"{rel} expected 0 validator errors, got {verr}"
        assert bs == 0, f"{rel} expected 0 BEAT_SUM_MISMATCH, got {bs}"
        out_xml, meta = auto_prepare_orchestral_score(xb)
        assert meta["after_score"] == 100 and meta["after_grade"] == "STAGE_READY", f"{rel}: {meta['summary_en']}"
        if _XSD is not None:
            assert _XSD.validate(etree.fromstring(out_xml)), f"{rel} auto_prepare XSD failed: {_XSD.error_log}"
    assert checked == len(targets), f"Expected all {len(targets)} flagship masterworks, checked only {checked}"
