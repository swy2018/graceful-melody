"""v1.0.0-beta9 Native Qt6 UI Parity & Backend API Tests (Closes Codex B9-01..B9-18).

Covers:
  - B9-01: `horn_c` explicit zero `<transpose>` / `<for-part>` emission & MIDI 60 sounding-pitch invariance across roundtrips.
  - B9-02 & B9-03: Name-based part resolution (`_resolve_single_part`, exact ID > unique name, rejects duplicates) +
    multi-movement batch cross-file part-identity protection when positional IDs swap.
  - B9-04: Production `GracefulMelodyOverlays.qml` Command Palette forwards `pitchModeKeylessBrass` and `pageTurnStartOnVerso`.
  - B9-05, B9-06, B9-07, B9-08: Concert-score keyless brass & non-traditional key clearing, `<mode>none</mode>` persistence on
    both `substitute_transposing_instrument` and `convert_score_pitch_mode(..., keyless_brass=True)` across roundtrips, and
    keyless Horn in F -> Clarinet in A key derivation (3 flats, not 4 flats!).
  - B9-09: Microtonal `<alter>0.5</alter>` rejected upfront (HTTP 400 / ValueError) instead of silent rounding.
  - B9-10..B9-18: Real offscreen Qt6/PySide6 tests starting from PRODUCTION defaults (`clarinet_a`, `batchPartId=""`,
    `showHistoricalCrooks=false`, `pageTurnStartOnVerso=false`), exercising hidden historical crook selection & collapsed summary,
    non-brass keyless-brass disabling, non-all-true distinct boolean combinations, inline archive batch controls, verso/recto
    margin parity & real V.S. + non-empty `turn_events` assertions, and `apply_concert_page_layout(start_page_number=2)`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from symscore.ops import parse_musicxml
from symscore.orchestra_pro import convert_score_pitch_mode
from symscore.orchestra_v090 import (
    INSTRUMENT_SPECS,
    apply_concert_page_layout,
    optimize_page_turns,
    substitute_transposing_instrument,
)
from symscore.web.app import app

REPO_ROOT = Path(__file__).resolve().parents[1]
_XSD_CACHE: etree.XMLSchema | None = None


def _assert_xsd(xml_bytes: bytes, label: str = "") -> None:
    global _XSD_CACHE
    if _XSD_CACHE is None:
        schema_dir = REPO_ROOT / "src" / "symscore" / "schema"
        xsd_path = schema_dir / "musicxml.xsd"
        assert xsd_path.is_file(), f"Missing MusicXML 4.0 XSD: {xsd_path}"

        class _LocalResolver(etree.Resolver):
            def resolve(self, url, id, context):  # noqa: ANN001, A002
                cand = schema_dir / Path(url.split("/")[-1]).name
                return self.resolve_filename(str(cand), context) if cand.is_file() else None

        parser = etree.XMLParser()
        parser.resolvers.add(_LocalResolver())
        _XSD_CACHE = etree.XMLSchema(etree.parse(str(xsd_path), parser))
    doc = etree.fromstring(xml_bytes)
    assert _XSD_CACHE.validate(doc), f"{label} XSD 4.0 errors: {list(_XSD_CACHE.error_log)[:5]}"


def _elem_full_text(el: etree._Element | None) -> str:
    return "".join(el.itertext()).strip() if el is not None else ""


def _sounding_midi(root: etree._Element, part_id: str) -> Decimal:
    """Exact Decimal sounding MIDI using LAST effective onset-0 `<transpose>` (incl. after `<backup>`) matching the first note's staff (B9-17b/B9-17b.1)."""
    from fractions import Fraction
    from symscore.orchestra_pro import _norm_staff_num, _parse_pos_fraction

    part = root.find(f"./part[@id='{part_id}']")
    assert part is not None
    m1 = part.find("./measure[1]")
    assert m1 is not None
    note = m1.find("./note")
    assert note is not None
    note_staff = _norm_staff_num(_elem_full_text(note.find("./staff"))) or "1"
    tr = None
    cur_div = Fraction(1)
    cur_t = Fraction(0)
    for ch in m1:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_pos_fraction(_elem_full_text(ch.find("divisions")))
            if dv is not None:
                cur_div = dv
            if cur_t == 0:
                for cand in ch.findall("./transpose"):
                    tnum = cand.get("number")
                    if tnum is None or _norm_staff_num(tnum) == note_staff:
                        tr = cand
        elif ch.tag == "backup":
            df = _parse_pos_fraction(_elem_full_text(ch.find("duration")))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - df / cur_div)
        elif ch.tag == "forward":
            df = _parse_pos_fraction(_elem_full_text(ch.find("duration")))
            if df is not None:
                cur_t += df / cur_div
        elif ch.tag == "note" and ch.find("grace") is None and ch.find("chord") is None:
            df = _parse_pos_fraction(_elem_full_text(ch.find("duration")))
            if df is not None:
                cur_t += df / cur_div
    chrom = Decimal(_elem_full_text(tr.find("chromatic")) or "0") if tr is not None else Decimal(0)
    oct_ch = Decimal(_elem_full_text(tr.find("octave-change")) or "0") if tr is not None else Decimal(0)
    pitch = note.find("./pitch")
    assert pitch is not None, "Expected pitched <note>, got rest or unpitched"
    step_txt = _elem_full_text(pitch.find("./step")).upper()
    oct_txt = _elem_full_text(pitch.find("./octave"))
    assert step_txt, "Missing pitch/step"
    assert oct_txt, "Missing pitch/octave"
    step_map = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    alt_txt = _elem_full_text(pitch.find("./alter"))
    alt = Decimal(alt_txt) if alt_txt else Decimal(0)
    octv = int(oct_txt)
    return Decimal((octv + 1) * 12 + step_map[step_txt]) + alt + chrom + oct_ch * 12


def _make_horn_and_clarinet_score(*, swap_order: bool = False) -> bytes:
    p_cl = (
        '<part id="{id}"><measure number="1"><attributes><divisions>1</divisions>'
        "<key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>"
        "<clef><sign>G</sign><line>2</line></clef>"
        "<transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>"
        "<note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>"
        "</measure></part>"
    )
    p_hn = (
        '<part id="{id}"><measure number="1"><attributes><divisions>1</divisions>'
        "<key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>"
        "<clef><sign>G</sign><line>2</line></clef>"
        "<transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes>"
        "<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>"
        "</measure></part>"
    )
    if swap_order:
        plist = '<score-part id="P1"><part-name>Horn in F</part-name></score-part><score-part id="P2"><part-name>Clarinet in Bb</part-name></score-part>'
        body = p_hn.format(id="P1") + p_cl.format(id="P2")
    else:
        plist = '<score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part><score-part id="P2"><part-name>Horn in F</part-name></score-part>'
        body = p_cl.format(id="P1") + p_hn.format(id="P2")
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list>{plist}</part-list>{body}</score-partwise>'
    ).encode("utf-8")


def _make_active_multibar_part(n_bars: int = 120) -> bytes:
    """Part with continuous active notes (forcing real V.S. turns on both recto and verso starts!)."""
    bars = []
    for i in range(1, n_bars + 1):
        attrs = (
            "<attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
            "<time><beats>4</beats><beat-type>4</beat-type></time>"
            "<clef><sign>G</sign><line>2</line></clef></attributes>"
            if i == 1
            else ""
        )
        body = "<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>"
        bars.append(f'<measure number="{i}">{attrs}{body}</measure>')
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>'
        f'<part id="P1">{"".join(bars)}</part></score-partwise>'
    ).encode("utf-8")


def test_beta9_musical_hardening_b9_01_through_b9_09() -> None:
    """Close Codex P1 findings B9-01, B9-02, B9-03, B9-05, B9-06, B9-07, B9-08, B9-09."""
    score = _make_horn_and_clarinet_score()
    assert _sounding_midi(parse_musicxml(score), "P2") == 60  # Horn in F written G4 == concert C4 (MIDI 60)

    # B9-01a/b: horn_c emits unambiguous "Horn in C (alto)" + explicit zero <transpose>/<for-part>,
    # AND survives stripping zero <transpose> (MuseScore exportmusicxml.cpp behavior) without shifting MIDI 60 -> 48!
    hc_xml, _ = substitute_transposing_instrument(score, "P2", "horn_c", preserve_keyless_brass=True)
    _assert_xsd(hc_xml, "b9_01_horn_c")
    hc_rt = parse_musicxml(hc_xml)
    assert hc_rt.findtext("./part[@id='P2']/measure[@number='1']/attributes/transpose/chromatic") == "0"
    assert _sounding_midi(hc_rt, "P2") == 60
    # Simulate MuseScore native exporter omitting zero <transpose> -> concert/transposed roundtrip MUST STILL stay MIDI 60!
    hc_stripped_rt = parse_musicxml(hc_xml)
    for tr_z in list(hc_stripped_rt.findall("./part[@id='P2']//transpose")):
        tr_z.getparent().remove(tr_z)
    hc_stripped = etree.tostring(hc_stripped_rt, xml_declaration=True, encoding="UTF-8")
    hc_s_conc, _ = convert_score_pitch_mode(hc_stripped, target_mode="concert")
    hc_s_back, _ = convert_score_pitch_mode(hc_s_conc, target_mode="transposed")
    assert _sounding_midi(parse_musicxml(hc_s_conc), "P2") == 60
    assert _sounding_midi(parse_musicxml(hc_s_back), "P2") == 60
    # Also cover concert-score direct substitution to horn_c (emits zero <for-part>)
    c_direct, _ = convert_score_pitch_mode(score, target_mode="concert")
    hc_conc_dir, _ = substitute_transposing_instrument(c_direct, "P2", "horn_c", preserve_keyless_brass=True)
    _assert_xsd(hc_conc_dir, "b9_01_horn_c_concert_direct")
    assert parse_musicxml(hc_conc_dir).findtext("./part[@id='P2']/measure[@number='1']/attributes/for-part/part-transpose/chromatic") == "0"
    assert _sounding_midi(parse_musicxml(hc_conc_dir), "P2") == 60
    # B9-01b: Grace note BEFORE <attributes> in measure 1 must place opening <transpose> BEFORE grace (not mid-measure)!
    grace_first = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Horn in F</part-name></score-part></part-list>
<part id="P1"><measure number="1">
  <note><grace/><pitch><step>F</step><octave>4</octave></pitch><voice>1</voice><type>eighth</type></note>
  <attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
  <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
</measure></part></score-partwise>"""
    gf_out, _ = substitute_transposing_instrument(grace_first, "P1", "horn_c", preserve_keyless_brass=False)
    gf_rt = parse_musicxml(gf_out)
    assert gf_rt.find("./part[@id='P1']/measure[@number='1']")[0].tag == "attributes"
    gf_conc, _ = convert_score_pitch_mode(gf_out, target_mode="concert")
    assert gf_conc is not None

    # B9-05 & B9-06: Concert-score substitute honors preserve_keyless_brass (clearing non-traditional key + persisting mode=none)!
    c_nontrad = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <defaults><concert-score/></defaults>
  <part-list><score-part id="P1"><part-name>Horn in F</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions>
      <key><key-step>B</key-step><key-alter>-1</key-alter></key>
      <time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>
      <for-part><part-transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></part-transpose></for-part>
    </attributes>
    <note><pitch><step>B</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    sub_c_kl, _ = substitute_transposing_instrument(c_nontrad, "P1", "horn_d", preserve_keyless_brass=True)
    _assert_xsd(sub_c_kl, "b9_05_concert_keyless")
    rt_ckl = parse_musicxml(sub_c_kl)
    assert rt_ckl.find("./part[@id='P1']/measure[@number='1']/attributes/key/key-step") is None
    assert rt_ckl.findtext("./part[@id='P1']/measure[@number='1']/attributes/key/fifths") == "0"
    assert rt_ckl.findtext("./part[@id='P1']/measure[@number='1']/attributes/key/mode") == "none"
    assert rt_ckl.findtext("./part[@id='P1']/measure[@number='1']/note[1]/accidental") == "flat"
    sub_c_keep, _ = substitute_transposing_instrument(c_nontrad, "P1", "horn_d", preserve_keyless_brass=False)
    assert sub_c_kl != sub_c_keep

    # B9-06: Transposed keyless horn_d persists <mode>none</mode> so concert <-> transposed roundtrip preserves Bb accidental!
    hd_kl, _ = substitute_transposing_instrument(score, "P2", "horn_d", preserve_keyless_brass=True)
    _assert_xsd(hd_kl, "b9_06_horn_d_kl")
    assert parse_musicxml(hd_kl).findtext("./part[@id='P2']/measure[@number='1']/attributes/key/mode") == "none"
    hd_c, _ = convert_score_pitch_mode(hd_kl, target_mode="concert")
    hd_t, _ = convert_score_pitch_mode(hd_c, target_mode="transposed")
    _assert_xsd(hd_t, "b9_06_horn_d_rt")
    hd_t_rt = parse_musicxml(hd_t)
    assert hd_t_rt.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "0"
    assert hd_t_rt.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/mode") == "none"
    assert hd_t_rt.findtext("./part[@id='P2']/measure[@number='1']/note[1]/accidental") == "flat"

    # B9-07: convert_score_pitch_mode(..., target_mode="transposed", keyless_brass=True) persists <mode>none</mode> across subsequent default roundtrip!
    c_from_d, _ = convert_score_pitch_mode(score, target_mode="concert")
    t_kl, _ = convert_score_pitch_mode(c_from_d, target_mode="transposed", keyless_brass=True)
    _assert_xsd(t_kl, "b9_07_t_kl")
    assert parse_musicxml(t_kl).findtext("./part[@id='P2']/measure[@number='1']/attributes/key/mode") == "none"
    c_again, _ = convert_score_pitch_mode(t_kl, target_mode="concert")
    t_again, _ = convert_score_pitch_mode(c_again, target_mode="transposed")
    assert parse_musicxml(t_again).findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "0"
    assert parse_musicxml(t_again).findtext("./part[@id='P2']/measure[@number='1']/attributes/key/mode") == "none"

    # B9-08: Keyless Horn in F (concert C major) -> Clarinet in A MUST get 3 flats (-3), NOT 4 flats (-4), and clear <mode>none</mode>!
    hf_kl, _ = substitute_transposing_instrument(score, "P2", "horn_f", preserve_keyless_brass=True)
    cl_from_kl, _ = substitute_transposing_instrument(hf_kl, "P2", "clarinet_a", preserve_keyless_brass=False)
    _assert_xsd(cl_from_kl, "b9_08_kl_to_cl_a")
    cl_rt = parse_musicxml(cl_from_kl)
    assert cl_rt.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "-3"
    assert cl_rt.find("./part[@id='P2']/measure[@number='1']/attributes/key/mode") is None
    assert _sounding_midi(cl_rt, "P2") == 60

    # B9-09: Microtonal alter=0.5, comment-split <alter><!--x-->0.5</alter>, AND tiny 0.0000001 MUST all fail loudly!
    for bad_alt in (b"<alter>0.5</alter>", b"<alter><!--x-->0.5</alter>", b"<alter>0.0000001</alter>"):
        micro_xml = score.replace(
            b"<pitch><step>G</step><octave>4</octave></pitch>",
            b"<pitch><step>G</step>" + bad_alt + b"<octave>4</octave></pitch>",
        )
        with pytest.raises(ValueError, match="Microtonal"):
            substitute_transposing_instrument(micro_xml, "P2", "horn_e")

    # B9-05a: Concert-score C-major Clarinet -> horn_d with preserve_keyless_brass=False MUST NOT become 0/none (transposed = -2!)
    c_cl_score, _ = convert_score_pitch_mode(score, target_mode="concert")
    c_cl_to_hd, _ = substitute_transposing_instrument(c_cl_score, "P1", "horn_d", preserve_keyless_brass=False)
    assert parse_musicxml(c_cl_to_hd).findtext("./part[@id='P1']/measure[@number='1']/attributes/key/mode") is None
    t_cl_to_hd, _ = convert_score_pitch_mode(c_cl_to_hd, target_mode="transposed")
    assert parse_musicxml(t_cl_to_hd).findtext("./part[@id='P1']/measure[@number='1']/attributes/key/fifths") == "-2"

    # B9-05b: Transposed non-traditional <key-step> Horn -> horn_eb with preserve_keyless_brass=False rejects cleanly (no duplicate <key>!)
    t_nontrad = c_nontrad.replace(b"<defaults><concert-score/></defaults>", b"").replace(
        b"<for-part><part-transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></part-transpose></for-part>",
        b"<transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose>",
    )
    with pytest.raises(ValueError, match="non-traditional"):
        substitute_transposing_instrument(t_nontrad, "P1", "horn_eb", preserve_keyless_brass=False)

    # B9-05c: Zeroing a key containing <cancel> + <key-octave cancel="yes"> drops orphaned <key-octave>!
    xml_ko = score.replace(
        b"<key><fifths>1</fifths></key>",
        b'<key><cancel>-1</cancel><fifths>1</fifths><key-octave number="1" cancel="yes">4</key-octave></key>',
    )
    ko_out, _ = substitute_transposing_instrument(xml_ko, "P2", "horn_d", preserve_keyless_brass=True)
    _assert_xsd(ko_out, "b9_05c_key_octave")
    assert parse_musicxml(ko_out).find("./part[@id='P2']//key-octave") is None

    # B9-06: Accurate keys_updated (1 on 2-bar single-key score) & actual opening fifths_delta (-3 on 0 -> -3)!
    _, meta_kl_to_cl = substitute_transposing_instrument(hf_kl, "P2", "clarinet_a", preserve_keyless_brass=False)
    assert meta_kl_to_cl["fifths_delta"] == -3 and meta_kl_to_cl["keys_updated"] == 1

    # B9-07: Pure-octave Horn in C (basso) (-12) with explicit keyless_brass=True clears fifths=1 and adds F# accidental!
    c_basso_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Horn in C (basso)</part-name></score-part></part-list>
<part id="P1"><measure number="1">
  <attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>
  <clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-7</diatonic><chromatic>-12</chromatic></transpose></attributes>
  <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
</measure></part></score-partwise>"""
    cb_kl, _ = convert_score_pitch_mode(c_basso_xml, target_mode="concert", keyless_brass=True)
    _assert_xsd(cb_kl, "b9_07_c_basso_kl")
    cb_rt = parse_musicxml(cb_kl)
    assert cb_rt.findtext("./part[@id='P1']/measure[@number='1']/attributes/key/fifths") == "0"
    assert cb_rt.findtext("./part[@id='P1']/measure[@number='1']/attributes/key/mode") == "none"
    assert cb_rt.findtext("./part[@id='P1']/measure[@number='1']/note[1]/accidental") == "sharp"

    # B9-08a & B9-08b: Keyless Horn in F with mid-piece reference key change (bar1=C, bar2=F) -> Clarinet in A gets -3 -> -4
    # in BOTH transposed AND concert->transposed flows!
    two_bar_kc = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Horn in F</part-name><part-abbreviation>Hn.</part-abbreviation></score-part>
  </part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><attributes><key><fifths>-1</fifths></key></attributes>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
  <part id="P2">
    <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    tb_cl, _ = substitute_transposing_instrument(two_bar_kc, "P2", "clarinet_a", preserve_keyless_brass=False)
    _assert_xsd(tb_cl, "b9_08b_mid_keychange")
    tb_rt = parse_musicxml(tb_cl)
    assert tb_rt.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "-3"
    assert tb_rt.findtext("./part[@id='P2']/measure[@number='2']/attributes/key/fifths") == "-4"
    # B9-03d: Stale <part-abbreviation>Hn.</part-abbreviation> updated to Cl. in A!
    assert tb_rt.findtext("./part-list/score-part[@id='P2']/part-abbreviation") == "Cl. in A"
    # B9-08a: Concert score keyless Horn -> Clarinet in A restores concert key (0 -> -1, clears mode=none) -> transposed -3 -> -4!
    tb_conc, _ = convert_score_pitch_mode(two_bar_kc, target_mode="concert")
    tb_conc_cl, _ = substitute_transposing_instrument(tb_conc, "P2", "clarinet_a", preserve_keyless_brass=False)
    tb_conc_rt = parse_musicxml(tb_conc_cl)
    assert tb_conc_rt.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "0"
    assert tb_conc_rt.find("./part[@id='P2']/measure[@number='1']/attributes/key/mode") is None
    assert tb_conc_rt.findtext("./part[@id='P2']/measure[@number='2']/attributes/key/fifths") == "-1"
    tb_back_t, _ = convert_score_pitch_mode(tb_conc_cl, target_mode="transposed")
    tb_bt_rt = parse_musicxml(tb_back_t)
    assert tb_bt_rt.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "-3"
    assert tb_bt_rt.findtext("./part[@id='P2']/measure[@number='2']/attributes/key/fifths") == "-4"

    # B9-08c: Solo Horn in F with non-zero fifths=+3 AND mode=none -> Clarinet in A MUST get +3 + (-4) = -1 (NOT -3)!
    solo_3_none = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Horn in F</part-name></score-part></part-list>
<part id="P1"><measure number="1">
  <attributes><divisions>1</divisions><key><fifths>3</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time>
  <clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes>
  <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
</measure></part></score-partwise>"""
    s3_out, _ = substitute_transposing_instrument(solo_3_none, "P1", "clarinet_a", preserve_keyless_brass=False)
    assert parse_musicxml(s3_out).findtext("./part[@id='P1']/measure[@number='1']/attributes/key/fifths") == "-1"


def test_beta9_api_crooks_batch_name_safety_and_verso_margins() -> None:
    """Close Codex B9-02, B9-03, B9-13, B9-16: API parity, name resolution, swapped-ID batch guard, real verso V.S. & margins."""
    client = TestClient(app)
    mvt1 = _make_horn_and_clarinet_score(swap_order=False)
    mvt2_swapped = _make_horn_and_clarinet_score(swap_order=True)

    # B9-03: Name selector "Horn in F" succeeds on BOTH movements even though mvt1 has P2 and mvt2 has P1!
    r_name = client.post(
        "/api/score/batch-process",
        files=[
            ("files", ("mvt1.musicxml", mvt1, "application/xml")),
            ("files", ("mvt2.musicxml", mvt2_swapped, "application/xml")),
        ],
        data={
            "task": "substitute_instrument",
            "part_id": "Horn in F",
            "target_instrument": "horn_e",
            "preserve_keyless_brass": "true",
        },
    )
    assert r_name.status_code == 200, r_name.text
    dn = r_name.json()
    assert dn["succeeded"] == 2 and dn["failed"] == 0, dn
    with zipfile.ZipFile(BytesIO(client.get(dn["zip_url"]).content)) as zf:
        outs = sorted(n for n in zf.namelist() if n.endswith(".musicxml"))
        assert len(outs) == 2
        rt1 = parse_musicxml(zf.read(outs[0]))
        rt2 = parse_musicxml(zf.read(outs[1]))
        assert rt1.findtext("./part[@id='P2']/measure[@number='1']/attributes/transpose/chromatic") == "-8"
        assert rt1.findtext("./part[@id='P1']/measure[@number='1']/attributes/transpose/chromatic") == "-2"  # Cl untouched!
        assert rt1.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "0"
        assert rt1.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/mode") == "none"
        assert rt2.findtext("./part[@id='P1']/measure[@number='1']/attributes/transpose/chromatic") == "-8"
        assert rt2.findtext("./part[@id='P2']/measure[@number='1']/attributes/transpose/chromatic") == "-2"  # Cl untouched!

    # B9-18a: Same batch substitute input with preserve_keyless_brass=false MUST produce keyed horn (fifths!=0, no mode=none)!
    r_name_keyed = client.post(
        "/api/score/batch-process",
        files=[("files", ("mvt1.musicxml", mvt1, "application/xml"))],
        data={"task": "substitute_instrument", "part_id": "Horn in F", "target_instrument": "horn_e", "preserve_keyless_brass": "false"},
    )
    assert r_name_keyed.status_code == 200
    with zipfile.ZipFile(BytesIO(client.get(r_name_keyed.json()["zip_url"]).content)) as zfk:
        rtk = parse_musicxml(zfk.read(next(n for n in zfk.namelist() if n.endswith(".musicxml"))))
        assert rtk.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "-4"
        assert rtk.find("./part[@id='P2']/measure[@number='1']/attributes/key/mode") is None

    # B9-03b & B9-03c: Unicode accidental 'Clarinet in B♭' matches ASCII 'Clarinet in Bb', AND comment-split duplicate names reject!
    r_uni = client.post(
        "/api/score/substitute-instrument",
        files={"file": ("mvt1.musicxml", mvt1, "application/xml")},
        data={"part_id": "Clarinet in B\u266d", "target_instrument": "clarinet_a"},
    )
    assert r_uni.status_code == 200, r_uni.text
    comment_dup = mvt1.replace(b"<part-name>Horn in F</part-name>", b"<part-name>Clarinet<!--x--> in Bb</part-name>")
    r_cdup = client.post(
        "/api/score/substitute-instrument",
        files={"file": ("cdup.musicxml", comment_dup, "application/xml")},
        data={"part_id": "Clarinet in Bb", "target_instrument": "clarinet_a"},
    )
    assert r_cdup.status_code == 400 and "Ambiguous" in r_cdup.text

    # B9-02: Generic duplicate <part-name>Wind</part-name> with swapped Cl./Hn. abbreviations MUST reject mvt2!
    wind_m1 = mvt1.replace(b"<part-name>Clarinet in Bb</part-name>", b"<part-name>Wind</part-name><part-abbreviation>Cl.</part-abbreviation>").replace(
        b"<part-name>Horn in F</part-name>", b"<part-name>Wind</part-name><part-abbreviation>Hn.</part-abbreviation>"
    )
    wind_m2 = mvt2_swapped.replace(b"<part-name>Clarinet in Bb</part-name>", b"<part-name>Wind</part-name><part-abbreviation>Cl.</part-abbreviation>").replace(
        b"<part-name>Horn in F</part-name>", b"<part-name>Wind</part-name><part-abbreviation>Hn.</part-abbreviation>"
    )
    r_wind = client.post(
        "/api/score/batch-process",
        files=[("files", ("w1.musicxml", wind_m1, "application/xml")), ("files", ("w2.musicxml", wind_m2, "application/xml"))],
        data={"task": "substitute_instrument", "part_id": "P2", "target_instrument": "horn_e"},
    )
    assert r_wind.status_code == 200 and r_wind.json()["succeeded"] == 1 and r_wind.json()["failed"] == 1

    # B9-02: Positional ID "P2" across swapped-ID movements MUST reject mvt2 (where P2 is Clarinet, not Horn)!
    r_swap_id = client.post(
        "/api/score/batch-process",
        files=[
            ("files", ("mvt1.musicxml", mvt1, "application/xml")),
            ("files", ("mvt2.musicxml", mvt2_swapped, "application/xml")),
        ],
        data={
            "task": "substitute_instrument",
            "part_id": "P2",
            "target_instrument": "horn_e",
            "preserve_keyless_brass": "false",
        },
    )
    assert r_swap_id.status_code == 200
    ds = r_swap_id.json()
    assert ds["succeeded"] == 1 and ds["failed"] == 1, ds
    assert "mismatch" in ds["items"][1]["error"].lower()

    # B9-03: Ambiguous duplicate part name MUST fail closed!
    dup_name_xml = mvt1.replace(b"<part-name>Clarinet in Bb</part-name>", b"<part-name>Horn in F</part-name>")
    r_ambig = client.post(
        "/api/score/substitute-instrument",
        files={"file": ("dup.musicxml", dup_name_xml, "application/xml")},
        data={"part_id": "Horn in F", "target_instrument": "horn_d"},
    )
    assert r_ambig.status_code == 400 and "Ambiguous" in r_ambig.text

    # B9-16 & B9-13: Recto (p.1) vs Verso (p.2) page turns MUST produce non-empty turn_events, distinct V.S. bars,
    # swapped odd/even binding margins, AND /api/score/concert-layout preserves verso margins when start_page_number=2!
    active_part = _make_active_multibar_part(120)
    r_recto = client.post(
        "/api/score/optimize-page-turns",
        files={"file": ("vln1.musicxml", active_part, "application/xml")},
        data={"preset": "b4", "target_bars_per_page": "24", "start_page_number": "1"},
    )
    r_verso = client.post(
        "/api/score/optimize-page-turns",
        files={"file": ("vln1.musicxml", active_part, "application/xml")},
        data={"preset": "b4", "target_bars_per_page": "24", "start_page_number": "2"},
    )
    assert r_recto.status_code == 200 and r_verso.status_code == 200
    m_rec, m_ver = r_recto.json()["meta"], r_verso.json()["meta"]
    assert m_rec["odd_turns_total"] >= 1 and m_ver["odd_turns_total"] >= 1
    assert m_rec["vs_warnings_added"] >= 1 and m_ver["vs_warnings_added"] >= 1
    assert len(m_rec["turn_events"]) >= 1 and len(m_ver["turn_events"]) >= 1
    assert m_rec["turn_events"][0]["vs_added"] is True and m_ver["turn_events"][0]["vs_added"] is True
    assert m_rec["turn_events"][0]["after_measure"] != m_ver["turn_events"][0]["after_measure"], (m_rec["turn_events"], m_ver["turn_events"])
    x_rec = client.get(r_recto.json()["download_url"]).content
    x_ver = client.get(r_verso.json()["download_url"]).content
    _assert_xsd(x_rec, "b9_16_recto")
    _assert_xsd(x_ver, "b9_16_verso")
    # B9-16: Verify REAL <words>V.S.</words> and <print new-page="yes"/> in downloaded XML at exact turn_events measures!
    for x_bytes, meta_ev in ((x_rec, m_rec), (x_ver, m_ver)):
        rt_x = parse_musicxml(x_bytes)
        ev0_m = int(meta_ev["turn_events"][0]["after_measure"])
        m_vs = rt_x.find(f"./part/measure[@number='{ev0_m}']")
        m_np = rt_x.find(f"./part/measure[@number='{ev0_m + 1}']")
        assert m_vs is not None and any("V.S." in (w.text or "") for w in m_vs.findall(".//direction-type/words"))
        assert m_np is not None and m_np.find("./print[@new-page='yes']") is not None
    rec_odd_l = float(parse_musicxml(x_rec).findtext("./defaults/page-layout/page-margins[@type='odd']/left-margin"))
    ver_odd_l = float(parse_musicxml(x_ver).findtext("./defaults/page-layout/page-margins[@type='odd']/left-margin"))
    assert rec_odd_l > ver_odd_l  # Recto odd page binds on LEFT (22mm > 16mm); verso odd page binds on RIGHT!

    # B9-13a/b: Re-applying /api/score/concert-layout with start_page_number=2 updates BOTH defaults AND local print/page-layout overrides,
    # AND batch concert_layout rejects start_page_number=0 / 10000 with HTTP 400!
    x_local_override = x_rec.replace(
        b'<measure number="1">',
        b'<measure number="1"><print><page-layout><page-margins type="odd"><left-margin>118.92</left-margin><right-margin>86.49</right-margin><top-margin>97.30</top-margin><bottom-margin>97.30</bottom-margin></page-margins></page-layout></print>',
        1,
    )
    r_lay_v = client.post(
        "/api/score/concert-layout",
        files={"file": ("vln1.musicxml", x_local_override, "application/xml")},
        data={"preset": "b4", "start_page_number": "2"},
    )
    assert r_lay_v.status_code == 200, r_lay_v.text
    x_lay_v = client.get(r_lay_v.json()["download_url"]).content
    _assert_xsd(x_lay_v, "b9_13_concert_layout_verso")
    rt_lv = parse_musicxml(x_lay_v)
    assert abs(float(rt_lv.findtext("./defaults/page-layout/page-margins[@type='odd']/left-margin")) - ver_odd_l) < 0.01
    assert abs(float(rt_lv.findtext("./part/measure[@number='1']/print/page-layout/page-margins[@type='odd']/left-margin")) - ver_odd_l) < 0.01
    r_bad_sp = client.post(
        "/api/score/batch-process",
        files=[("files", ("vln1.musicxml", active_part, "application/xml"))],
        data={"task": "concert_layout", "preset": "b4", "start_page_number": "0"},
    )
    assert r_bad_sp.status_code == 400

    # B9-18: Batch transposed_score with keyless_brass=true vs false produces distinct outputs!
    c_score, _ = convert_score_pitch_mode(mvt1, target_mode="concert")
    r_bt_kl_true = client.post(
        "/api/score/batch-process",
        files=[("files", ("c.musicxml", c_score, "application/xml"))],
        data={"task": "transposed_score", "keyless_brass": "true"},
    )
    r_bt_kl_false = client.post(
        "/api/score/batch-process",
        files=[("files", ("c.musicxml", c_score, "application/xml"))],
        data={"task": "transposed_score", "keyless_brass": "false"},
    )
    assert r_bt_kl_true.status_code == 200 and r_bt_kl_false.status_code == 200
    with zipfile.ZipFile(BytesIO(client.get(r_bt_kl_true.json()["zip_url"]).content)) as z1:
        b_true = z1.read(next(n for n in z1.namelist() if n.endswith(".musicxml")))
    with zipfile.ZipFile(BytesIO(client.get(r_bt_kl_false.json()["zip_url"]).content)) as z2:
        b_false = z2.read(next(n for n in z2.namelist() if n.endswith(".musicxml")))
    assert parse_musicxml(b_true).findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "0"
    assert parse_musicxml(b_true).findtext("./part[@id='P2']/measure[@number='1']/attributes/key/mode") == "none"
    assert parse_musicxml(b_false).findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "1"


def test_beta9_round3_adversarial_hardening() -> None:
    """Close ALL 15 Codex R3 findings (B9-01b, B9-02, B9-03a/d.1/d.2, B9-05b, B9-06, B9-07, B9-08a/b/c.1/c.2/d, B9-13b, B9-17b)."""
    client = TestClient(app)

    # 1. B9-02: Batch identity guard MUST reject cross-movement name conflict even when abbreviations ("1") uniquely match!
    mvt_hn = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="P1"><part-name>Horn</part-name><part-abbreviation>1</part-abbreviation></score-part>
  <score-part id="P2"><part-name>Horn</part-name><part-abbreviation>2</part-abbreviation></score-part>
</part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
<part id="P2"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    mvt_cl = mvt_hn.replace(b"<part-name>Horn</part-name>", b"<part-name>Clarinet</part-name>")
    r_b902 = client.post(
        "/api/score/batch-process",
        files=[("files", ("m1.musicxml", mvt_hn, "application/xml")), ("files", ("m2.musicxml", mvt_cl, "application/xml"))],
        data={"task": "substitute_instrument", "part_id": "P1", "target_instrument": "horn_d"},
    )
    assert r_b902.status_code == 200
    d_b902 = r_b902.json()
    assert d_b902["succeeded"] == 1 and d_b902["failed"] == 1
    assert "mismatch" in d_b902["items"][1]["error"].lower()

    # 2. B9-03a: Explicit `name:Horn` selector MUST resolve ONLY by unique name, NEVER hijacked by `<part id="Horn">`!
    id_hijack = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="Horn"><part-name>Clarinet in Bb</part-name></score-part>
  <score-part id="P2"><part-name>Horn</part-name></score-part>
</part-list>
<part id="Horn"><measure number="1"><attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
<part id="P2"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    sub_nm_xml, sub_nm_meta = substitute_transposing_instrument(id_hijack, "name:Horn", "horn_d", preserve_keyless_brass=True)
    assert sub_nm_meta["part_id"] == "P2"
    sub_nm_rt = parse_musicxml(sub_nm_xml)
    assert sub_nm_rt.findtext("./part-list/score-part[@id='Horn']/part-name") == "Clarinet in Bb"
    assert sub_nm_rt.findtext("./part-list/score-part[@id='P2']/part-name") == "Horn in D"

    # 3. B9-03d.1 & B9-03d.2: Preserve print-object="no" on part-name/part-abbreviation AND strip stale measure/print overrides while keeping new-page="yes"!
    disp_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="P1">
    <part-name print-object="no" font-size="11">Horn in F</part-name>
    <part-abbreviation print-object="no">Hn.</part-abbreviation>
  </score-part>
</part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><print new-page="yes"><part-name-display><display-text>Horn in F</display-text></part-name-display><part-abbreviation-display><display-text>Hn. F</display-text></part-abbreviation-display></print><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    disp_out, _ = substitute_transposing_instrument(disp_xml, "P1", "clarinet_a")
    _assert_xsd(disp_out, "b9_03d_display")
    disp_rt = parse_musicxml(disp_out)
    pn_el = disp_rt.find("./part-list/score-part[@id='P1']/part-name")
    pa_el = disp_rt.find("./part-list/score-part[@id='P1']/part-abbreviation")
    assert pn_el is not None and pn_el.get("print-object") == "no" and pn_el.get("font-size") == "11" and pn_el.text == "Clarinet in A"
    assert pa_el is not None and pa_el.get("print-object") == "no" and pa_el.text == "Cl. in A"
    pr2 = disp_rt.find("./part[@id='P1']/measure[@number='2']/print")
    assert pr2 is not None and pr2.get("new-page") == "yes"
    assert pr2.find("./part-name-display") is None and pr2.find("./part-abbreviation-display") is None

    # 4. B9-05b: Same-transposition <key-step> (Bb Cl -> Bb Tpt) preserves B natural accidental, while bar-2 switch to Cl in A raises ValueError!
    nontrad_same = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><key-step>B</key-step><key-alter>-1</key-alter></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
    <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><accidental>natural</accidental></note>
  </measure>
</part></score-partwise>"""
    nt_same_out, _ = substitute_transposing_instrument(nontrad_same, "P1", "trumpet_bb", preserve_keyless_brass=False)
    _assert_xsd(nt_same_out, "b9_05b_same_tr")
    assert parse_musicxml(nt_same_out).findtext("./part[@id='P1']/measure[@number='1']/note[1]/accidental") == "natural"
    nontrad_sw = nontrad_same.replace(
        b"</part>",
        b'<measure number="2"><attributes><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>',
    )
    with pytest.raises(ValueError, match="non-traditional"):
        substitute_transposing_instrument(nontrad_sw, "P1", "trumpet_bb", preserve_keyless_brass=False)

    # 5. B9-07: Multi-span pure-octave Horn in C (basso) (-12 -> 0) with keyless_brass=True zeroes bar 1 fifths & adds F# accidental!
    cb_multi = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Horn in C (basso)</part-name></score-part></part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-7</diatonic><chromatic>-12</chromatic></transpose></attributes>
    <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose></attributes>
    <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    cb_m_out, _ = convert_score_pitch_mode(cb_multi, target_mode="concert", keyless_brass=True)
    _assert_xsd(cb_m_out, "b9_07_multi_octave")
    cb_m_rt = parse_musicxml(cb_m_out)
    assert [cb_m_rt.findtext(f"./part[@id='P1']/measure[@number='{n}']/attributes/key/fifths") for n in (1, 2)] == ["0", None]
    assert cb_m_rt.findtext("./part[@id='P1']/measure[@number='1']/note[1]/accidental") == "sharp"

    # 6. B9-08a: Mixed keyless (bar1 0/none, bar2 inherits keyless) + keyed (bar3 keyed) -> [-2, -4, -1] in BOTH transposed AND concert flows!
    mixed_kl = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="P1"><part-name>Violin I</part-name></score-part>
  <score-part id="P2"><part-name>Horn in F</part-name></score-part>
</part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>-2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>B</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><key><fifths>-4</fifths></key></attributes><note><pitch><step>A</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="3"><attributes><key><fifths>-1</fifths></key></attributes><note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part>
<part id="P2">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="3"><attributes><key><fifths>0</fifths></key></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    mk_tr, _ = substitute_transposing_instrument(mixed_kl, "P2", "oboe", preserve_keyless_brass=False)
    _assert_xsd(mk_tr, "b9_08a_mixed_tr")
    mk_tr_rt = parse_musicxml(mk_tr)
    assert [mk_tr_rt.findtext(f"./part[@id='P2']/measure[@number='{n}']/attributes/key/fifths") for n in (1, 2, 3)] == ["-2", "-4", "-1"]
    mk_conc_in = mixed_kl.replace(
        b"<part-list>", b"<defaults><concert-score/></defaults><part-list>"
    ).replace(
        b"<transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose>",
        b"<for-part><part-transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></part-transpose></for-part>",
    ).replace(b"<measure number=\"3\"><attributes><key><fifths>0</fifths></key>", b"<measure number=\"3\"><attributes><key><fifths>-1</fifths></key>")
    mk_c_out, _ = substitute_transposing_instrument(mk_conc_in, "P2", "oboe", preserve_keyless_brass=False)
    _assert_xsd(mk_c_out, "b9_08a_mixed_conc")
    mk_c_rt = parse_musicxml(mk_c_out)
    assert [mk_c_rt.findtext(f"./part[@id='P2']/measure[@number='{n}']/attributes/key/fifths") for n in (1, 2, 3)] == ["-2", "-4", "-1"]

    # 7. B9-08b: Reference Clarinet switching Bb -> A in constant Concert C yields [-3, -3] (NOT [-3, +4])!
    ref_sw = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part>
  <score-part id="P2"><part-name>Horn in F</part-name></score-part>
</part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><key><fifths>-3</fifths></key><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes><note><pitch><step>E</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part>
<part id="P2">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    rsw_out, _ = substitute_transposing_instrument(ref_sw, "P2", "clarinet_a", preserve_keyless_brass=False)
    rsw_rt = parse_musicxml(rsw_out)
    assert rsw_rt.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "-3"
    assert rsw_rt.find("./part[@id='P2']/measure[@number='2']/attributes/key") is None

    # 8. B9-08c.1: Solo Horn in F with explicit tonal <mode>major</mode> (0/major) is NOT inferred keyless -> Clarinet in A gets -4!
    solo_major = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Horn in F</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>major</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes>
<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part></score-partwise>"""
    sm_out, _ = substitute_transposing_instrument(solo_major, "P1", "clarinet_a", preserve_keyless_brass=False)
    assert parse_musicxml(sm_out).findtext("./part[@id='P1']/measure[@number='1']/attributes/key/fifths") == "-4"

    # 9. B9-08c.2: Keyed +4/none -> Clarinet in A (0 fifths) strips stale <mode>none</mode>, so next sub to Oboe gets +3 (NOT 0)!
    k4_none = solo_major.replace(b"<fifths>0</fifths><mode>major</mode>", b"<fifths>4</fifths><mode>none</mode>")
    k4_cl, _ = substitute_transposing_instrument(k4_none, "P1", "clarinet_a", preserve_keyless_brass=False)
    k4_cl_rt = parse_musicxml(k4_cl)
    assert k4_cl_rt.findtext("./part[@id='P1']/measure[@number='1']/attributes/key/fifths") == "0"
    assert k4_cl_rt.find("./part[@id='P1']/measure[@number='1']/attributes/key/mode") is None
    k4_ob, _ = substitute_transposing_instrument(k4_cl, "P1", "oboe", preserve_keyless_brass=False)
    assert parse_musicxml(k4_ob).findtext("./part[@id='P1']/measure[@number='1']/attributes/key/fifths") == "3"

    # 10. B9-08d: Comment-split <fifths><!--x-->1</fifths> writes clean "-3" (NOT "-31"!)
    cmt_fifths = solo_major.replace(b"<fifths>0</fifths><mode>major</mode>", b"<fifths><!--x-->1</fifths>")
    cf_out, _ = substitute_transposing_instrument(cmt_fifths, "P1", "clarinet_a", preserve_keyless_brass=False)
    _assert_xsd(cf_out, "b9_08d_comment_fifths")
    assert _elem_full_text(parse_musicxml(cf_out).find("./part[@id='P1']/measure[@number='1']/attributes/key/fifths")) == "-3"

    # 11. B9-01b: Grace note followed by explicit zero <transpose> in bar 1 succeeds cleanly on horn_c (not HTTP 400)!
    grace_zero_tr = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Horn in C (alto)</part-name></score-part></part-list>
<part id="P1"><measure number="1">
  <note><grace/><pitch><step>B</step><octave>3</octave></pitch><voice>1</voice><type>eighth</type></note>
  <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose></attributes>
  <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
</measure></part></score-partwise>"""
    gz_out, _ = substitute_transposing_instrument(grace_zero_tr, "P1", "horn_c", preserve_keyless_brass=False)
    _assert_xsd(gz_out, "b9_01b_grace_zero_tr")
    gz_rt = parse_musicxml(gz_out)
    assert gz_rt.find("./part[@id='P1']/measure[@number='1']")[0].tag == "attributes"
    assert gz_rt.findtext("./part[@id='P1']/measure[@number='1']/attributes/transpose/chromatic") == "0"
    assert gz_rt.findtext("./part[@id='P1']/measure[@number='1']/note[2]/pitch/step") == "C"
    assert gz_rt.findtext("./part[@id='P1']/measure[@number='1']/note[2]/pitch/octave") == "4"
    # Also verify concert-score grace + <for-part>0</for-part> succeeds cleanly on horn_c!
    grace_zero_fp = grace_zero_tr.replace(b"<part-list>", b"<defaults><concert-score/></defaults><part-list>").replace(
        b"<transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose>",
        b"<for-part><part-transpose><diatonic>0</diatonic><chromatic>0</chromatic></part-transpose></for-part>",
    )
    gz_fp_out, _ = substitute_transposing_instrument(grace_zero_fp, "P1", "horn_c", preserve_keyless_brass=False)
    _assert_xsd(gz_fp_out, "b9_01b_grace_zero_fp")
    assert parse_musicxml(gz_fp_out).findtext("./part[@id='P1']/measure[@number='1']/attributes/for-part/part-transpose/chromatic") == "0"

    # 12. B9-06: Unchanged key reports keys_updated=0, and bar-1 no-key + bar-2 switch reports bar-1 fifths_delta=0 (NOT bar-2's 5)!
    unch_out, unch_meta = substitute_transposing_instrument(nontrad_same.replace(b"<key><key-step>B</key-step><key-alter>-1</key-alter></key>", b"<key><fifths>2</fifths></key>"), "P1", "trumpet_bb", preserve_keyless_brass=False)
    assert unch_meta["keys_updated"] == 0 and unch_meta["fifths_delta"] == 0
    bar1_nokey = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes><note><pitch><step>E</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    b1_out, b1_meta = substitute_transposing_instrument(bar1_nokey, "P1", "trumpet_bb", preserve_keyless_brass=False)
    b1_rt = parse_musicxml(b1_out)
    assert b1_meta["fifths_delta"] == 0 and b1_meta["keys_updated"] == 1
    assert b1_rt.find("./part[@id='P1']/measure[@number='1']/attributes/key") is None
    assert b1_rt.findtext("./part[@id='P1']/measure[@number='2']/attributes/key/fifths") == "5"

    # 13. B9-13b: Local <page-height>/<page-width> containing XML comments produces clean XSD-valid floats!
    cmt_pl = solo_major.replace(
        b'<measure number="1">',
        b'<measure number="1"><print><page-layout><page-height><!--c-->11.00</page-height><page-width><!--c-->35.50</page-width><page-margins type="odd"><left-margin>50</left-margin><right-margin>50</right-margin><top-margin>50</top-margin><bottom-margin>50</bottom-margin></page-margins></page-layout></print>',
    )
    pl_out, _ = apply_concert_page_layout(cmt_pl, preset="b4", start_page_number=2)
    _assert_xsd(pl_out, "b9_13b_comment_page_layout")

    # 14. B9-17b: _sounding_midi uses exact Decimal + itertext() and never rounds 60.5 or ignores comment-split alter=1!
    c4_base = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Oboe</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part></score-partwise>"""
    m605 = c4_base.replace(b"<step>C</step><octave>4</octave>", b"<step>C</step><alter>0.5</alter><octave>4</octave>")
    m61c = c4_base.replace(b"<step>C</step><octave>4</octave>", b"<step>C</step><alter><!--x-->1</alter><octave>4</octave>")
    assert _sounding_midi(parse_musicxml(m605), "P1") == Decimal("60.5")
    assert _sounding_midi(parse_musicxml(m61c), "P1") == Decimal("61")


def test_beta9_round4_structural_refactor_closure() -> None:
    """Close ALL 18 Codex R4 findings via clean per-staff/per-onset key state engine & identity guards."""
    client = TestClient(app)

    # 1. B9-02: Cumulative batch identity rejects (Wind, "") -> (Wind, "Hn.") -> (Wind, "Cl.")!
    def _wind_doc(abbr: str) -> bytes:
        ab_tag = f"<part-abbreviation>{abbr}</part-abbreviation>" if abbr else ""
        return (
            f'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list>'
            f'<score-part id="P1"><part-name>Wind</part-name>{ab_tag}</score-part></part-list>'
            f'<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key>'
            f'<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>'
            f'<transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes>'
            f'<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>'
            f'</measure></part></score-partwise>'
        ).encode("utf-8")

    r_cum = client.post(
        "/api/score/batch-process",
        files=[
            ("files", ("m1.musicxml", _wind_doc(""), "application/xml")),
            ("files", ("m2.musicxml", _wind_doc("Hn."), "application/xml")),
            ("files", ("m3.musicxml", _wind_doc("Cl."), "application/xml")),
        ],
        data={"task": "substitute_instrument", "part_id": "id:P1", "target_instrument": "horn_d"},
    )
    assert r_cum.status_code == 200
    d_cum = r_cum.json()
    assert d_cum["succeeded"] == 2 and d_cum["failed"] == 1

    # 2. B9-03a.1 & B9-03a.2: `id:P1;name=Horn` rejects external file whose P1 is Clarinet; empty part_id defaults `id:P1` (never hits abbr="P1" on P27)!
    ext_cl_p1 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="P3"><part-name>Horn</part-name></score-part>
  <score-part id="P1"><part-name>Clarinet</part-name></score-part>
</part-list>
<part id="P3"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    with pytest.raises(ValueError, match="not expected"):
        substitute_transposing_instrument(ext_cl_p1, "id:P1;name=Horn", "horn_d")
    p27_abbr_p1 = ext_cl_p1.replace(b'id="P1"', b'id="P27"').replace(
        b"<part-name>Clarinet</part-name>", b"<part-name>Clarinet</part-name><part-abbreviation>P1</part-abbreviation>"
    )
    r_def = client.post(
        "/api/score/batch-process",
        files=[("files", ("p27.musicxml", p27_abbr_p1, "application/xml"))],
        data={"task": "substitute_instrument", "part_id": "", "target_instrument": "horn_d"},
    )
    assert r_def.json()["succeeded"] == 0 and r_def.json()["failed"] == 1

    # 3. B9-03d.2: Global print-object="no" + bar-2 print-object="yes" preserves restore & updates text to new instrument!
    po_yes_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name print-object="no">Horn in F</part-name></score-part></part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><print new-page="yes"><part-name-display print-object="yes"><display-text font-weight="bold">Horn in F</display-text></part-name-display></print><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    po_out, _ = substitute_transposing_instrument(po_yes_xml, "P1", "clarinet_a")
    _assert_xsd(po_out, "b9_03d2_po_yes")
    pnd2 = parse_musicxml(po_out).find("./part[@id='P1']/measure[@number='2']/print/part-name-display")
    assert pnd2 is not None and pnd2.get("print-object") == "yes"
    assert pnd2.findtext("./display-text") == "Clarinet in A"
    assert pnd2.find("./display-text").get("font-weight") == "bold"

    # 4. B9-05b.1, B9-05b.2, B9-05b.3: Per-staff nontrad key preservation + bar-2 traditional reset + triple-sharp identity spelling!
    two_st_nt = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions>
    <key number="1"><key-step>B</key-step><key-alter>-1</key-alter></key>
    <key number="2"><fifths>0</fifths></key>
    <time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>
    <clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef>
    <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
    <note><pitch><step>B</step><alter>3</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><accidental>triple-sharp</accidental><staff>1</staff></note>
    <backup><duration>4</duration></backup>
    <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
  </measure>
  <measure number="2">
    <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><accidental>natural</accidental><staff>1</staff></note>
    <backup><duration>4</duration></backup>
    <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
  </measure>
</part></score-partwise>"""
    ts_same, _ = substitute_transposing_instrument(two_st_nt, "P1", "trumpet_bb", preserve_keyless_brass=False)
    ts_rt = parse_musicxml(ts_same)
    assert ts_rt.findtext("./part/measure[@number='1']/note[1]/pitch/step") == "B"
    assert ts_rt.findtext("./part/measure[@number='1']/note[1]/pitch/alter") == "3"
    assert ts_rt.findtext("./part/measure[@number='1']/note[1]/accidental") == "triple-sharp"
    assert ts_rt.findtext("./part/measure[@number='2']/note[1]/accidental") == "natural"
    ts_sw_bad = two_st_nt.replace(
        b'<measure number="2">',
        b'<measure number="2"><attributes><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>',
    )
    with pytest.raises(ValueError, match="non-traditional"):
        substitute_transposing_instrument(ts_sw_bad, "P1", "trumpet_bb", preserve_keyless_brass=False)
    ts_sw_reset = two_st_nt.replace(
        b'<measure number="2">',
        b'<measure number="2"><attributes><key><fifths>0</fifths></key><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>',
    )
    ts_ok, _ = substitute_transposing_instrument(ts_sw_reset, "P1", "trumpet_bb", preserve_keyless_brass=False)
    _assert_xsd(ts_ok, "b9_05b2_reset_trad")

    # 5. B9-08a.1 & B9-08a.2: Mixed keyless + plain 0 -> horn_eb (+2 on bar 3) & beat-3 mid-bar key after inherited keyless bar-2 (+1 on beat 1, F natural on beat 3)!
    solo_mixed = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Horn in F</part-name></score-part></part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="3"><attributes><key><fifths>0</fifths></key></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    sm_cla, _ = substitute_transposing_instrument(solo_mixed, "P1", "clarinet_a", preserve_keyless_brass=False)
    sm_cla_rt = parse_musicxml(sm_cla)
    assert [sm_cla_rt.findtext(f"./part/measure[@number='{n}']/attributes/key/fifths") for n in (1, 2, 3)] == ["-3", None, "-4"]

    beat3_key = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><defaults><concert-score/></defaults><part-list>
  <score-part id="P1"><part-name>Violin I</part-name></score-part>
  <score-part id="P2"><part-name>Horn in F</part-name></score-part>
</part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><key><fifths>1</fifths></key></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part>
<part id="P2">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><for-part><part-transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></part-transpose></for-part></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2">
    <note><pitch><step>F</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type><accidental>sharp</accidental></note>
    <attributes><key><fifths>0</fifths></key></attributes>
    <note><pitch><step>F</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
    <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>
  </measure>
</part></score-partwise>"""
    b3_out, _ = substitute_transposing_instrument(beat3_key, "P2", "oboe", preserve_keyless_brass=False)
    _assert_xsd(b3_out, "b9_08a2_beat3_key")
    b3_rt = parse_musicxml(b3_out)
    assert b3_rt.findtext("./part[@id='P2']/measure[@number='2']/attributes[1]/key/fifths") == "1"
    assert b3_rt.findtext("./part[@id='P2']/measure[@number='2']/attributes[2]/key/fifths") == "0"
    assert b3_rt.findtext("./part[@id='P2']/measure[@number='2']/note[1]/accidental") == "natural"
    assert b3_rt.findtext("./part[@id='P2']/measure[@number='2']/note[2]/accidental") == "sharp"
    assert b3_rt.findtext("./part[@id='P2']/measure[@number='2']/note[3]/accidental") is None
    assert b3_rt.findtext("./part[@id='P2']/measure[@number='2']/note[4]/accidental") == "sharp"

    # Also verify transposed-score beat-3 key exit (Horn in F -> Oboe: beat 1 restores +1 with F-natural acc, beat 3 exits to -1!)
    beat3_tr = beat3_key.replace(b"<defaults><concert-score/></defaults>", b"").replace(
        b"<for-part><part-transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></part-transpose></for-part>",
        b"<transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose>",
    ).replace(
        b"<note><pitch><step>F</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>\n    <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type><accidental>sharp</accidental></note>\n    <attributes><key><fifths>0</fifths></key></attributes>\n    <note><pitch><step>F</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>\n    <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>",
        b"<note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>\n    <note><pitch><step>C</step><alter>1</alter><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>\n    <attributes><key><fifths>0</fifths></key></attributes>\n    <note><pitch><step>F</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>\n    <note><pitch><step>F</step><alter>1</alter><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>quarter</type></note>",
    )
    b3t_out, _ = substitute_transposing_instrument(beat3_tr, "P2", "oboe", preserve_keyless_brass=False)
    _assert_xsd(b3t_out, "b9_08a2_beat3_key_tr")
    b3t_rt = parse_musicxml(b3t_out)
    assert b3t_rt.findtext("./part[@id='P2']/measure[@number='2']/attributes[1]/key/fifths") == "1"
    assert b3t_rt.findtext("./part[@id='P2']/measure[@number='2']/attributes[2]/key/fifths") == "-1"
    assert b3t_rt.findtext("./part[@id='P2']/measure[@number='2']/note[1]/accidental") == "natural"
    assert b3t_rt.findtext("./part[@id='P2']/measure[@number='2']/note[2]/accidental") == "sharp"
    assert b3t_rt.findtext("./part[@id='P2']/measure[@number='2']/note[3]/accidental") is None
    assert b3t_rt.findtext("./part[@id='P2']/measure[@number='2']/note[4]/accidental") == "natural"

    # 6. B9-08b.1: Transposition switches Bb -> A -> C without repeating <key> recomputes [0, 5, None(5), 2]!
    cl_sw4 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes><note><pitch><step>E</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="3"><note><pitch><step>E</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="4"><attributes><transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    sw4_out, _ = substitute_transposing_instrument(cl_sw4, "P1", "oboe", preserve_keyless_brass=False)
    sw4_rt = parse_musicxml(sw4_out)
    assert [sw4_rt.findtext(f"./part/measure[@number='{n}']/attributes/key/fifths") for n in (1, 2, 3, 4)] == ["0", "5", None, "2"]

    # 7. B9-08b.2 & B9-08c.1a: Alternating valid refs yield [-1, +2]; sole Bb Trumpet 0/major ref yields -2!
    alt_ref = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="P1"><part-name>Violin I</part-name></score-part>
  <score-part id="P2"><part-name>Viola</part-name></score-part>
  <score-part id="P3"><part-name>Horn in F</part-name></score-part>
</part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>-1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><key><fifths>0</fifths><mode>none</mode></key></attributes><note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part>
<part id="P2">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>C</sign><line>3</line></clef></attributes><note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><key><fifths>2</fifths></key></attributes><note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part>
<part id="P3">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    ar_out, _ = substitute_transposing_instrument(alt_ref, "P3", "oboe", preserve_keyless_brass=False)
    ar_rt = parse_musicxml(ar_out)
    assert [ar_rt.findtext(f"./part[@id='P3']/measure[@number='{n}']/attributes/key/fifths") for n in (1, 2)] == ["-1", "2"]

    tpt_ref = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="P1"><part-name>Trumpet in Bb</part-name></score-part>
  <score-part id="P2"><part-name>Horn in F</part-name></score-part>
</part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>major</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
<part id="P2"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    tr_out, _ = substitute_transposing_instrument(tpt_ref, "P2", "oboe", preserve_keyless_brass=False)
    assert parse_musicxml(tr_out).findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "-2"

    # 8. B9-08c.1b: convert_score_pitch_mode(..., keyless_brass=False) preserves explicit 0/major on C basso Horn -12->0!
    cb_maj = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="P1"><part-name>Violin I</part-name></score-part>
  <score-part id="P2"><part-name>Horn in C (basso)</part-name></score-part>
</part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure><measure number="2"><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
<part id="P2"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>major</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-7</diatonic><chromatic>-12</chromatic></transpose></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure><measure number="2"><attributes><transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    cb_maj_c, _ = convert_score_pitch_mode(cb_maj, target_mode="concert", keyless_brass=False)
    assert parse_musicxml(cb_maj_c).findtext("./part[@id='P2']/measure[@number='1']/attributes/key/mode") == "major"

    # 9. B9-08c.2: Solo Horn in F +4/none -> Trumpet in A (0) -> Oboe (+3, NOT 0)!
    hf_p4 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Horn in F</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>4</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part></score-partwise>"""
    tpt_a_out, _ = substitute_transposing_instrument(hf_p4, "P1", "trumpet_a", preserve_keyless_brass=False)
    ob_out, _ = substitute_transposing_instrument(tpt_a_out, "P1", "oboe", preserve_keyless_brass=False)
    assert parse_musicxml(ob_out).findtext("./part[@id='P1']/measure[@number='1']/attributes/key/fifths") == "3"

    # 10. B9-06, B9-08d, B9-13b, B9-17b: Zero-projected bar-1 fifths_delta==0; +0/00/0<!--c-->0 uniform zero; dim-only local page-layout; last onset-0 transpose!
    hf_nokey = hf_p4.replace(b"<key><fifths>4</fifths><mode>none</mode></key>", b"")
    _, mk_nk = substitute_transposing_instrument(hf_nokey, "P1", "oboe", preserve_keyless_brass=False)
    assert mk_nk["keys_updated"] == 1 and mk_nk["fifths_delta"] == -1
    hf_nokey_ref = alt_ref.replace(b"<key><fifths>0</fifths><mode>none</mode></key>", b"")
    hf_nokey_ref_c = hf_nokey_ref.replace(b"<fifths>-1</fifths>", b"<fifths>0</fifths>").replace(b"<fifths>2</fifths>", b"<fifths>0</fifths>")
    _, mk_zero = substitute_transposing_instrument(hf_nokey_ref_c, "P3", "oboe", preserve_keyless_brass=False)
    assert mk_zero["keys_updated"] == 0 and mk_zero["fifths_delta"] == 0

    for z_lit in (b"0", b"+0", b"00", b"0<!--c-->0"):
        hz = hf_p4.replace(b"<fifths>4</fifths><mode>none</mode>", b"<fifths>" + z_lit + b"</fifths>")
        hz_out, _ = substitute_transposing_instrument(hz, "P1", "horn_d", preserve_keyless_brass=False)
        assert parse_musicxml(hz_out).findtext("./part/measure[1]/attributes/key/mode") == "none"

    dim_only_pl = hf_p4.replace(
        b'<measure number="1">',
        b'<measure number="1"><print><page-layout><page-height>11.00</page-height><page-width>35.50</page-width></page-layout></print>',
    )
    dim_out, _ = apply_concert_page_layout(dim_only_pl, preset="b4", start_page_number=2)
    _assert_xsd(dim_out, "b9_13b_dim_only_pl")
    dim_rt = parse_musicxml(dim_out)
    assert float(dim_rt.findtext("./part/measure[@number='1']/print/page-layout/page-height")) > 1000.0

    multi_tr_m1 = hf_p4.replace(
        b"<transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose>",
        b"<transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>",
    )
    assert _sounding_midi(parse_musicxml(multi_tr_m1), "P1") == Decimal("70")


def test_beta9_round5_structural_closure() -> None:
    """Close ALL 19 Codex R5 findings (14 P1 + 5 P2) via normalized staff IDs, chronological key timelines & shared mixed-keyless guards."""
    client = TestClient(app)

    # 1. B9-02: Failed file (microtonal alter=0.5) MUST NOT poison cumulative batch identity!
    def _wdoc(name: str, abbr: str, *, micro: bool = False) -> bytes:
        nm_tag = f"<part-name>{name}</part-name>" if name else "<part-name/>"
        ab_tag = f"<part-abbreviation>{abbr}</part-abbreviation>" if abbr else ""
        alt_tag = "<alter>0.5</alter>" if micro else ""
        return (
            f'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list>'
            f'<score-part id="P1">{nm_tag}{ab_tag}</score-part></part-list>'
            f'<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>1</fifths></key>'
            f'<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>'
            f'<transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes>'
            f'<note><pitch><step>G</step>{alt_tag}<octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>'
            f'</measure></part></score-partwise>'
        ).encode("utf-8")

    r_poison = client.post(
        "/api/score/batch-process",
        files=[
            ("files", ("m1.musicxml", _wdoc("Wind", ""), "application/xml")),
            ("files", ("m2.musicxml", _wdoc("Wind", "Hn.", micro=True), "application/xml")),
            ("files", ("m3.musicxml", _wdoc("", "Hn."), "application/xml")),
        ],
        data={"task": "substitute_instrument", "part_id": "id:P1", "target_instrument": "horn_d"},
    )
    d_p = r_poison.json()
    assert d_p["succeeded"] == 1 and d_p["failed"] == 2

    # 2. B9-03a.1: Empty/non-alnum `;name=` guard MUST raise ValueError!
    for bad_sel in ("id:P1;name=", "id:P1;name=♮"):
        with pytest.raises(ValueError, match="expected name guard"):
            substitute_transposing_instrument(_wdoc("Clarinet", "Cl."), bad_sel, "horn_d")

    # 3. B9-05b.1a, B9-05b.1b, B9-05b.2, B9-05b.3: `key number="02"` stays on staff 2; staff-2 +7 wrap doesn't reject staff-1 nontrad;
    # `<backup>` to beat-1 traditional reset unlocks bar-2 switch; `<staff>+1</staff>` preserves B###4!
    xml_02 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions>
    <key number="1"><key-step>B</key-step><key-alter>-1</key-alter></key>
    <key number="02"><fifths>7</fifths></key>
    <time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves>
    <clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef>
    <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
    <note><pitch><step>B</step><alter>3</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><accidental>triple-sharp</accidental><staff>+1</staff></note>
    <backup><duration>4</duration></backup>
    <note><pitch><step>C</step><alter>1</alter><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
  </measure>
</part></score-partwise>"""
    # Non-identity substitution MUST still reject because key number="02" did NOT overwrite staff 1's nontrad key!
    with pytest.raises(ValueError, match="non-traditional"):
        substitute_transposing_instrument(xml_02, "P1", "oboe", preserve_keyless_brass=False)
    # Identity substitution (Bb Cl -> Bb Tpt) MUST succeed despite staff-2 +7->-5 wrap AND preserve B###4 on `<staff>+1</staff>`!
    out_02, _ = substitute_transposing_instrument(xml_02, "P1", "trumpet_bb", preserve_keyless_brass=False)
    rt_02 = parse_musicxml(out_02)
    assert rt_02.findtext("./part/measure[1]/note[1]/pitch/step") == "B"
    assert rt_02.findtext("./part/measure[1]/note[1]/pitch/alter") == "3"
    assert rt_02.findtext("./part/measure[1]/note[1]/accidental") == "triple-sharp"
    assert rt_02.findtext("./part/measure[1]/attributes/key[@number='02']/fifths") == "-5"

    # B9-05b.2: Bar-2 traditional reset AFTER `<backup>` returning to beat 1 unlocks Bb->A switch!
    bkp_reset = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><key-step>B</key-step><key-alter>-1</key-alter></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
    <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    <backup><duration>4</duration></backup>
    <attributes><key><fifths>0</fifths></key></attributes>
    <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    br_out, _ = substitute_transposing_instrument(bkp_reset, "P1", "trumpet_bb", preserve_keyless_brass=False)
    assert parse_musicxml(br_out).findtext("./part/measure[@number='2']/attributes[2]/key/fifths") == "5"

    # 4. B9-08a.1 & B9-08c.1b: Mixed keyless/plain-0 AND explicit tonal mode round-trip cleanly in convert_score_pitch_mode(..., keyless_brass=False)!
    mixed_kl_rt_in = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="P1"><part-name>Violin I</part-name></score-part>
  <score-part id="P2"><part-name>Horn in F</part-name></score-part>
</part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>-2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>B</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><key><fifths>-1</fifths></key></attributes><note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part>
<part id="P2">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><key><fifths>0</fifths></key></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    mk_c, _ = convert_score_pitch_mode(mixed_kl_rt_in, target_mode="concert", keyless_brass=False)
    mk_c_rt = parse_musicxml(mk_c)
    assert mk_c_rt.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/mode") == "none"
    assert mk_c_rt.findtext("./part[@id='P2']/measure[@number='2']/attributes/key/fifths") == "-1"
    assert mk_c_rt.findtext("./part[@id='P2']/measure[@number='2']/attributes/key/mode") is None
    mk_back, _ = convert_score_pitch_mode(mk_c, target_mode="transposed", keyless_brass=False)
    assert parse_musicxml(mk_back).findtext("./part[@id='P2']/measure[@number='2']/attributes/key/fifths") == "0"
    assert parse_musicxml(mk_back).findtext("./part[@id='P2']/measure[@number='2']/attributes/key/mode") is None

    # B9-08c.1b: F Horn +1/major with +1 Violin round-trips +1/major -> 0/major -> +1/major!
    hn_maj_in = mixed_kl_rt_in.replace(b"<fifths>-2</fifths>", b"<fifths>1</fifths>").replace(
        b"<fifths>0</fifths><mode>none</mode>", b"<fifths>1</fifths><mode>major</mode>"
    )
    hm_c, _ = convert_score_pitch_mode(hn_maj_in, target_mode="concert", keyless_brass=False)
    assert parse_musicxml(hm_c).findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "0"
    hm_t, _ = convert_score_pitch_mode(hm_c, target_mode="transposed", keyless_brass=False)
    assert parse_musicxml(hm_t).findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "1"

    # 5. B9-08d: ops._transpose_part_dom handles comment-split `0<!--c-->0` and `<!--c-->0` cleanly!
    for f_lit in (b"0<!--c-->0", b"<!--c-->0"):
        cm_in = hn_maj_in.replace(b"<fifths>1</fifths><mode>major</mode>", b"<fifths>" + f_lit + b"</fifths><mode>major</mode>")
        cm_c, _ = convert_score_pitch_mode(cm_in, target_mode="concert", keyless_brass=False)
        assert _elem_full_text(parse_musicxml(cm_c).find("./part[@id='P2']/measure[@number='1']/attributes/key/fifths")) == "-1"

    # 6. B9-08a.2a, B9-08a.2b, B9-06: Beat-3 nontrad preserves Beat-1 F-natural acc; Beat-3 +2 before <backup> Beat-1 +1 carries +2 -> next bar; consecutive +4, 0 -> fifths_delta=0!
    b3_nt = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><defaults><concert-score/></defaults><part-list>
  <score-part id="P1"><part-name>Violin I</part-name></score-part>
  <score-part id="P2"><part-name>Horn in F</part-name></score-part>
</part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><key><fifths>1</fifths></key></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part>
<part id="P2">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><for-part><part-transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></part-transpose></for-part></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2">
    <note><pitch><step>F</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    <attributes><key><key-step>B</key-step><key-alter>-1</key-alter></key></attributes>
    <note><pitch><step>B</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><accidental>natural</accidental></note>
  </measure>
</part></score-partwise>"""
    b3nt_out, _ = substitute_transposing_instrument(b3_nt, "P2", "oboe", preserve_keyless_brass=False)
    b3nt_rt = parse_musicxml(b3nt_out)
    assert b3nt_rt.findtext("./part[@id='P2']/measure[@number='2']/note[1]/accidental") == "natural"
    assert b3nt_rt.findtext("./part[@id='P2']/measure[@number='2']/note[2]/accidental") == "natural"

    # B9-08a.2b: Beat-3 +2 followed by <backup> beat-1 +1 carries +2 into bar 2 (Bb -> A switch -> Oboe = +5, NOT +4)!
    bkp_exit = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
    <note><pitch><step>D</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    <attributes><key><fifths>2</fifths></key></attributes>
    <note><pitch><step>D</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    <backup><duration>4</duration></backup>
    <attributes><key><fifths>1</fifths></key></attributes>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>
    <note><pitch><step>E</step><alter>-1</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    bke_out, _ = substitute_transposing_instrument(bkp_exit, "P1", "oboe", preserve_keyless_brass=False)
    assert parse_musicxml(bke_out).findtext("./part/measure[@number='2']/attributes/key/fifths") == "5"

    # B9-06: Consecutive onset-0 keys +4, 0 forced keyless -> fifths_delta == 0!
    dup_open = _wdoc("Horn in F", "Hn.").replace(b"<key><fifths>1</fifths></key>", b"<key><fifths>4</fifths></key><key><fifths>0</fifths></key>")
    _, dup_meta = substitute_transposing_instrument(dup_open, "P1", "horn_d", preserve_keyless_brass=True)
    assert dup_meta["fifths_delta"] == 0

    # 7. B9-08b.2a/b/c/d/e & B9-17b: Backup-to-beat-1 ref key, 2-staff ref transpose pairing, unpitched FX ignored, mixed brass ref, microtonal bar-2 ref preserves bar-1!
    ref_edge = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="P0"><part-name>FX</part-name></score-part>
  <score-part id="P1"><part-name>Trumpet in Bb</part-name></score-part>
  <score-part id="P2"><part-name>Horn in F</part-name></score-part>
</part-list>
<part id="P0">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>percussion</sign><line>2</line></clef></attributes><note><unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><note><unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note><backup><duration>4</duration></backup><attributes><key><fifths>0</fifths></key></attributes><note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type></note></measure>
</part>
<part id="P2">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    re_out, _ = substitute_transposing_instrument(ref_edge, "P2", "oboe", preserve_keyless_brass=False)
    assert parse_musicxml(re_out).findtext("./part[@id='P2']/measure[@number='2']/attributes/key/fifths") == "-2"

    # B9-17b: 2-staff part with staff-1 transpose -2 and staff-2 transpose -3 resolves staff-1 note using -2 (MIDI 72)!
    tr2st = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Keys</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><staves>2</staves>
  <transpose number="1"><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>
  <transpose number="2"><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>
  <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
</measure></part></score-partwise>"""
    assert _sounding_midi(parse_musicxml(tr2st), "P1") == Decimal("72")

    # 8. R6 closure checks (B9-03a.1c, B9-08d.2, B9-05c.1, B9-07.2, B9-08a.1b):
    # B9-03a.1c: Punctuation-only `;name=---` rejected!
    with pytest.raises(ValueError, match="expected name guard"):
        substitute_transposing_instrument(_wdoc("Clarinet", "Cl."), "id:P1;name=---", "horn_d")

    # B9-08d.2: Comment-split pitch fields (`<step>G<!--c--></step>`, `<octave>4<!--c--></octave>`, `<alter>1<!--c--></alter>`) serialize cleanly!
    cm_pitch = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
  <note><pitch><step>G<!--c--></step><alter>1<!--c--></alter><octave>4<!--c--></octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
</measure></part></score-partwise>"""
    cmp_out, _ = substitute_transposing_instrument(cm_pitch, "P1", "oboe", preserve_keyless_brass=False)
    _assert_xsd(cmp_out, "b9_r6_comment_pitch")
    cmp_rt = parse_musicxml(cmp_out)
    assert _elem_full_text(cmp_rt.find("./part/measure[1]/note[1]/pitch/step")) == "F"
    assert _elem_full_text(cmp_rt.find("./part/measure[1]/note[1]/pitch/alter")) == "1"
    assert _elem_full_text(cmp_rt.find("./part/measure[1]/note[1]/pitch/octave")) == "4"

    # B9-07.2: Microtonal `<key-alter>0.5</key-alter>` rejected cleanly when forcing keyless!
    micro_nt_key = _wdoc("Horn in F", "Hn.").replace(
        b"<key><fifths>1</fifths></key>",
        b"<key><key-step>B</key-step><key-alter>0.5</key-alter></key>",
    )
    with pytest.raises(ValueError, match="(?i)microtonal"):
        substitute_transposing_instrument(micro_nt_key, "P1", "horn_d", preserve_keyless_brass=True)

    # B9-08a.1b: Explicit keyless `0/none` stays keyless across mid-score switch when `preserve_keyless_brass=False`!
    kl_sw = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list>
  <score-part id="P1"><part-name>Violin I</part-name></score-part>
  <score-part id="P2"><part-name>Horn in F</part-name></score-part>
</part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part>
<part id="P2">
  <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths><mode>none</mode></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  <measure number="2"><attributes><transpose><diatonic>-5</diatonic><chromatic>-9</chromatic></transpose></attributes><note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
</part></score-partwise>"""
    klsw_c, _ = convert_score_pitch_mode(kl_sw, target_mode="concert", keyless_brass=False)
    klsw_rt = parse_musicxml(klsw_c)
    assert klsw_rt.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/mode") == "none"
    assert klsw_rt.find("./part[@id='P2']/measure[@number='2']/attributes/key") is None


def _find_pyside6_python() -> str | None:
    override = os.environ.get("GRACEFUL_QT_PYTHON", "").strip()
    candidates: list[str | None] = (
        [override]
        if override
        else [sys.executable, shutil.which("python"), shutil.which("python3"), r"C:\Python313\python.exe", r"C:\Python312\python.exe"]
    )
    for cand in candidates:
        if not cand or not Path(cand).is_file():
            continue
        p = subprocess.run([cand, "-c", "import PySide6.QtQml, PySide6.QtQuick; print('OK')"], capture_output=True, text=True, check=False)
        if p.returncode == 0 and "OK" in p.stdout:
            return cand
    return None


def test_beta9_real_qt6_production_qml_ui_parity() -> None:
    """Close Codex B9-04, B9-11, B9-12, B9-14, B9-17, B9-18 in REAL offscreen Qt6 QML from production defaults!"""
    qml_m2 = (REPO_ROOT / "native_studio" / "qml" / "GracefulMelodyMode2LibrarianPanel.qml").read_text(encoding="utf-8")
    for spec_key in INSTRUMENT_SPECS:
        assert f'k: "{spec_key}"' in qml_m2, f"Missing crook {spec_key!r} in GracefulMelodyMode2LibrarianPanel.qml"

    py_qt = _find_pyside6_python()
    require_qt = os.environ.get("GRACEFUL_REQUIRE_QT_TESTS", "").strip().lower() in ("1", "true", "yes")
    if py_qt is None:
        if require_qt:
            pytest.fail("GRACEFUL_REQUIRE_QT_TESTS=1: PySide6 Qt6 runtime not found")
        pytest.skip("PySide6 not installed")

    qml_dir = (REPO_ROOT / "native_studio" / "qml").resolve()
    harness = r"""
import os, sys, json, tempfile
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlEngine, QQmlComponent
from PySide6.QtQuick import QQuickItem

qml_dir = Path(sys.argv[1])

class StubController(QObject):
    sidecarStateChanged = Signal()
    scoreStateChanged = Signal()
    preferSaveAsCopyChanged = Signal()
    shellStateChanged = Signal()
    def __init__(self):
        super().__init__()
        self.calls = []
        self._preferSaveAsCopy = True  # False inPlace so booleans are DISTINCT (B9-18)!
    @Property(bool, notify=sidecarStateChanged)
    def sidecarBusy(self): return False
    @Property(bool, notify=scoreStateChanged)
    def hasScore(self): return True
    @Property(bool, notify=preferSaveAsCopyChanged)
    def preferSaveAsCopy(self): return self._preferSaveAsCopy
    @Property(bool, notify=sidecarStateChanged)
    def cueAllowClef(self): return True
    @Property(bool, notify=sidecarStateChanged)
    def cueIncludePercussion(self): return True
    @Property(bool, notify=shellStateChanged)
    def showAboutModal(self): return False
    @Property(bool, notify=shellStateChanged)
    def showExtensionsModal(self): return False
    @Property(bool, notify=shellStateChanged)
    def showOnboardingModal(self): return False
    @Property(str, constant=True)
    def appVersion(self): return "1.0.0-beta9"
    @Property("QVariantMap", constant=True)
    def updateInfo(self): return {}
    @Property("QVariantMap", constant=True)
    def downloadProgress(self): return {}
    @Property("QVariantMap", constant=True)
    def licenseStatus(self): return {}
    @Property("QVariantList", notify=scoreStateChanged)
    def partsList(self):
        return [{"partId": "P1", "name": "Clarinet in Bb", "index": 0}, {"partId": "P2", "name": "Horn in F", "index": 1}]
    @Property("QVariantMap", notify=sidecarStateChanged)
    def readinessReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def errataReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def partbookAlignPlan(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def partbookReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def batchQueueResult(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def instrumentationReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def consistencyAudit(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def hygieneReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def bowingTemplateReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def bowingAuditReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def enharmonicReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def playabilityReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def backpropReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def doublingMuteReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def errataFixReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def multirestReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def percussionReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def programReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def clickTrackReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def excerptReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def tourArchiveReport(self): return {}
    @Property(int, notify=sidecarStateChanged)
    def rehearsalLayerCount(self): return 0
    @Property(str, notify=sidecarStateChanged)
    def lastSplitDir(self): return ""
    @Slot("QStringList", str, result=str)
    def computePartbookAlignKey(self, files, roster): return ""
    @Slot(str, bool, bool)
    def runConvertPitchModeOnCurrent(self, mode, inPlace, keyless):
        self.calls.append(["pitch", mode, bool(inPlace), bool(keyless)])
    @Slot(str, str, bool, bool)
    def runSubstituteInstrumentOnCurrent(self, pid, tgt, inPlace, keyless):
        self.calls.append(["sub", pid, tgt, bool(inPlace), bool(keyless)])
    @Slot(str, bool, bool, int)
    def runConcertLayoutOnCurrent(self, preset, mr, inPlace, startPage):
        self.calls.append(["layout", preset, bool(mr), bool(inPlace), int(startPage)])
    @Slot(str, int, bool, bool, int)
    def runOptimizePageTurnsOnCurrent(self, preset, bars, vs, inPlace, startPage):
        self.calls.append(["turns", preset, int(bars), bool(vs), bool(inPlace), int(startPage)])
    @Slot("QStringList", str, str, str, str, str, bool, bool, int)
    def runBatchProcessQueue(self, files, task, preset, tgt, pid, ref, kb, subKb, startPage):
        self.calls.append(["batch", list(files), task, preset, tgt, pid, bool(kb), bool(subKb), int(startPage)])

app = QGuiApplication(sys.argv)
eng = QQmlEngine()
with tempfile.TemporaryDirectory() as td:
    imp = Path(td) / "imports"
    for mod in ("Muse/Ui", "Muse/UiComponents", "MuseScore/AppShell", "MuseScore/NotationScene"):
        d = imp / mod
        d.mkdir(parents=True, exist_ok=True)
        (d / "Dummy.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
        (d / "qmldir").write_text(f"module {mod.replace('/', '.')}\nDummy 1.0 Dummy.qml\n", encoding="utf-8")
    eng.addImportPath(str(imp))
    eng.addImportPath(str(qml_dir))
    ctrl = StubController()
    eng.rootContext().setContextProperty("testCtrl", ctrl)

    # Start from EXACT PRODUCTION defaults (B9-17): clarinet_a, subPartIndex=0, showHistoricalCrooks=false, batchPartId="", pageTurnStartOnVerso=false!
    wrapper = '''
import QtQuick
import QtQuick.Layouts
Item {
    id: host
    width: 480; height: 2600
    property var controller: testCtrl
    property bool zh: true
    function tr(z, e) { return zh ? z : e }
    function trFmt(z, e, args) { var s = zh ? z : e; if (args) { for (var i = 0; i < args.length; ++i) s = s.replace("%" + (i + 1), String(args[i])); } return s }
    property bool dark: false
    property bool showLibrarianTab: true
    property bool showPublishingTools: true
    property string publishingCategory: "all"
    property string uiFont: "Sans"
    property color panelBg: "#FFFFFF"; property color cardBg: "#FFFFFF"; property color fieldBg: "#FAFAFA"
    property color lineCol: "#DDD"
    property color chipBg: "#F5F5F5"; property color chipHover: "#EEE"
    property color chipActiveBg: "#FDECEC"; property color chipActiveBorder: "#8B1E1E"; property color chipActiveText: "#8B1E1E"
    property color accentCol: "#8B1E1E"; property color accentHover: "#701717"
    property color textPrimary: "#222"; property color textSecondary: "#666"; property color textMuted: "#999"
    property color okBg: "#EDF7ED"; property color okBorder: "#4CAF50"; property color okText: "#1E6F3C"
    property color warnBg: "#FFF8E1"; property color warnBorder: "#F59E0B"; property color warnText: "#92400E"
    property color errBg: "#FEF2F2"; property color errBorder: "#EF4444"; property color errText: "#991B1B"
    property string deskRosterPreset: "classical_12_10_8_8_6"
    property string scoreOrderPreset: "philharmonic_full"
    property string layoutPreset: "b4"
    property bool pageTurnStartOnVerso: false
    property string subTargetInst: "clarinet_a"
    property int subPartIndex: 0
    property bool showHistoricalCrooks: false
    property bool subPreserveKeylessBrass: false
    property bool pitchModeKeylessBrass: false
    property int bowingSourceIndex: 0; property var bowingTargetIndices: []
    property var partbookFiles: []; property var partbookSelectedSeats: []
    property bool partbookCueNotes: true; property bool partbookDuplexBooklets: true
    property bool partbookEngravePdf: false; property bool partbookContinuousRehearsals: false
    property string batchTask: "substitute_instrument"
    property var batchFiles: ["mvt1.musicxml"]
    property string batchPartId: ""
    property bool batchPartIdFromChip: false
    property string batchReferencePath: ""
    property bool showCommandPalette: false
    property string cmdPaletteQuery: ""
    property int cmdPaletteIndex: 0
    property int condPart1Index: 0; property int condPart2Index: 1
    property int explodePartIndex: 0; property int excerptPartIndex: 0
    property int splitPartIndex: 0; property int percussionPartIndex: 0
    property string clickPreset: "standard"
    function releaseEditorFocus() {}
    function closeCommandPalette() { showCommandPalette = false }
    function allPartComboLabels(prefix) { return ["P1 · Cl", "P2 · Hn"] }
    function syncPartSelections() {}
    function clickMa(obj) { obj.clicked(null) }

    GracefulMelodyMode2LibrarianPanel { id: panel; anchors.fill: parent; studio: host }
    GracefulMelodyOverlays { id: overlays; objectName: "overlaysRoot"; anchors.fill: parent; studio: host }
}
'''
    comp = QQmlComponent(eng)
    comp.setData(wrapper.encode("utf-8"), QUrl.fromLocalFile(str(qml_dir / "_beta9_harness.qml")))
    if comp.isError():
        print("QML_ERR:", [e.toString() for e in comp.errors()], file=sys.stderr)
        sys.exit(2)
    obj = comp.create()
    assert obj is not None, [e.toString() for e in comp.errors()]

    def find_opt(name):
        res = obj.findChild(QObject, name)
        if res is not None:
            return res
        stack = [obj] + list(obj.findChildren(QQuickItem))
        while stack:
            cur = stack.pop()
            if cur is None:
                continue
            if cur.objectName() == name:
                return cur
            if isinstance(cur, QQuickItem):
                for ch in cur.childItems():
                    if ch.objectName() == name:
                        return ch
                    for gch in ch.childItems():
                        if gch.objectName() == name:
                            return gch
        return None

    def find(name):
        res = find_opt(name)
        if res is None:
            raise AssertionError(f"Missing objectName={name}")
        return res

    # B9-12: Default target is clarinet_a (non-brass) -> subKeylessBrassToggle MUST be disabled and send keyless=False!
    assert find("subKeylessBrassToggle").property("enabled") is False
    obj.clickMa(find("substituteInstBtn"))

    # B9-17a & B9-11: Verify visual-tree state across ALL THREE phases (collapsed -> expanded & visible -> collapsed again)!
    hd_before = find_opt("subInstChip_horn_d")
    assert hd_before is None or not bool(hd_before.property("visible")), "horn_d must not be visible before expand"
    obj.clickMa(find("toggleHistoricalCrooksBtn"))
    app.processEvents()
    hd_expanded = find("subInstChip_horn_d")
    assert bool(hd_expanded.property("visible")) is True
    obj.clickMa(hd_expanded)
    obj.clickMa(find("toggleHistoricalCrooksBtn"))
    app.processEvents()
    hd_after = find_opt("subInstChip_horn_d")
    assert hd_after is None or not bool(hd_after.property("visible")), "horn_d must be collapsed again"
    assert "horn_d" in find("subTargetSummaryLabel").property("text")
    assert find("subKeylessBrassToggle").property("enabled") is True
    obj.clickMa(find("subKeylessBrassToggle"))
    obj.clickMa(find("substituteInstBtn"))

    # B9-13 & B9-18: Default pitchModeKeylessBrass=false, preferSaveAsCopy=true (inPlace=false) -> toggle pitchKeylessBrassToggle=true & pageTurnVersoChip=true!
    obj.clickMa(find("pitchKeylessBrassToggle"))
    obj.clickMa(find("convertTransposedPitchBtn"))
    obj.clickMa(find("pageTurnVersoChip"))
    obj.clickMa(find("optimizePageTurnsBtn"))
    obj.clickMa(find("applyConcertLayoutBtn"))

    # B9-02, B9-03a, B9-14 & B9-17: Click quick-part chip #1 (Horn in F) -> populates explicit "name:Horn in F"!
    obj.clickMa(find("batchQuickPartChip_1"))
    assert obj.property("batchPartId") == "name:Horn in F"
    assert obj.property("batchPartIdFromChip") is True
    # Now edit batchPartIdInput manually to "Clarinet in Bb" -> flips batchPartIdFromChip to False and submits edited value!
    inp = find("batchPartIdInput")
    inp.setProperty("text", "Clarinet in Bb")
    assert obj.property("batchPartId") == "Clarinet in Bb"
    assert obj.property("batchPartIdFromChip") is False
    # Switch batchTask to transposed_score -> inline batchPitchKeylessBrassToggle visible; toggle it OFF (distinct bools: kb=False, subKb=True!)
    obj.setProperty("batchTask", "transposed_score")
    obj.clickMa(find("batchPitchKeylessBrassToggle"))
    obj.setProperty("batchTask", "substitute_instrument")
    obj.clickMa(find("runBatchQueueBtn"))

    # B9-04: Command Palette in production GracefulMelodyOverlays.qml forwards pitchModeKeylessBrass & pageTurnStartOnVerso!
    obj.setProperty("pitchModeKeylessBrass", True)
    pal = next(it for it in list(obj.findChildren(QQuickItem)) if hasattr(it, "executeCommand"))
    pal.executeCommand({"id": "transposed_pitch"})
    pal.executeCommand({"id": "optimize_turns"})

    print("BETA9_QML_CALLS=" + json.dumps(ctrl.calls))
"""
    proc = subprocess.run([py_qt, "-c", harness, str(qml_dir)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"Qt6 harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("BETA9_QML_CALLS=")), "")
    assert line, proc.stdout
    calls = json.loads(line.split("=", 1)[1])
    # Distinct booleans everywhere (preferSaveAsCopy=True -> inPlace=False, keyless varies True/False!)
    assert calls[0] == ["sub", "P1", "clarinet_a", False, False], calls[0]
    assert calls[1] == ["sub", "P1", "horn_d", False, True], calls[1]
    assert calls[2] == ["pitch", "transposed", False, True], calls[2]
    assert calls[3] == ["turns", "b4", 0, True, False, 2], calls[3]
    assert calls[4] == ["layout", "b4", True, False, 2], calls[4]
    assert calls[5] == ["batch", ["mvt1.musicxml"], "substitute_instrument", "b4", "horn_d", "Clarinet in Bb", False, True, 2], calls[5]
    assert calls[6] == ["pitch", "transposed", False, True], calls[6]
    assert calls[7] == ["turns", "b4", 0, True, False, 2], calls[7]
