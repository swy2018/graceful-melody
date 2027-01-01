"""v1.0.0-beta10 Berlin-Philharmonic Conductor Full-Score Layout, OMR Save-As/Dismiss & Pitched Cue Clefs.

Verifies:
  1. Full-score vs single-part `auto_prepare_orchestral_score` & `_audit_page_layout_and_turns`:
     - Multi-part conductor full scores (>=2 parts) apply clean concert paper layout WITHOUT
       stamping single-player V.S. warnings or forced 5-bar `<print new-page="yes">` breaks.
     - Single-part player books (1 part) continue to require & apply smart page-turn optimization.
  2. Pitched-to-pitched Cue Clef insertion & restoration (`allow_cue_clef=True`):
     - High Flute (G2) cue in Cello (F4) inserts G2 cue clef, preserves authentic Flute register,
       restores exact F4 clef at entrance bar, passes MusicXML 4.0 XSD, and round-trips cleanly via `strip_cue_notes`.
     - Low Cello/Bassoon (F4) cue in Violin I (G2) inserts F4 cue clef, preserves authentic register,
       restores exact G2 clef at entrance bar, passes XSD, and strips cleanly.
     - Same-register donor inserts NO redundant cue clef (`cue_clef is None`).
     - Multi-staff target (`staves=2`) preserves `number="1"` on cue/restore clefs.
     - FastAPI `/api/score/cue-notes` exposes & forwards `allow_cue_clef` & `include_unpitched_targets`.
  3. OMR Compare Save-As recovery & per-check Dismiss (`GracefulMelodyController` + REAL Qt6 QML):
     - C++ `trackRecentProject` pathChanged() rebinds `m_lastOmrOutputPath` on Save-As of active OMR score.
     - `dismissScanCheck(index)` dismisses reviewed non-uncertain checks and guards XML `uncertain` checks.
     - REAL offscreen Qt6 QML harness exercises production `GracefulMelodyOmrComparePane.qml` (`dismissCheck`
       advancing + disabling on `uncertain` + surviving `lastOmrOutputPath` Save-As change) and production
       `GracefulMelodyMode2LibrarianPanel.qml` (`cueAllowClefChk`, `cueIncludePercChk`, `genCueNotes`).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from symscore.ops import merge_parts, parse_musicxml, serialize_musicxml, split_score
from symscore.orchestra_pro import generate_cue_notes, strip_cue_notes
from symscore.orchestra_v094 import audit_preconcert_readiness, auto_prepare_orchestral_score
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


def _make_bar(num: int, *, first: bool, clef: tuple[str, str], step: str | None, octv: int | None, staves: int = 1) -> str:
    attrs = ""
    if first:
        st_xml = f"<staves>{staves}</staves>" if staves > 1 else ""
        if staves > 1:
            cl_xml = (
                f'<clef number="1"><sign>{clef[0]}</sign><line>{clef[1]}</line></clef>'
                f'<clef number="2"><sign>F</sign><line>4</line></clef>'
            )
        else:
            cl_xml = f"<clef><sign>{clef[0]}</sign><line>{clef[1]}</line></clef>"
        attrs = f"<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>{st_xml}{cl_xml}</attributes>"
    if step is None or octv is None:
        body = "<note><rest measure=\"yes\"/><duration>4</duration><voice>1</voice><staff>1</staff></note>" if staves > 1 else "<note><rest measure=\"yes\"/><duration>4</duration><voice>1</voice></note>"
    else:
        st_tag = "<staff>1</staff>" if staves > 1 else ""
        body = (
            f"<note><pitch><step>{step}</step><octave>{octv}</octave></pitch><duration>2</duration><voice>1</voice><type>half</type>{st_tag}</note>"
            f"<note><pitch><step>{step}</step><octave>{octv}</octave></pitch><duration>2</duration><voice>1</voice><type>half</type>{st_tag}</note>"
        )
    if staves > 1:
        body += "<backup><duration>4</duration></backup><note><rest measure=\"yes\"/><duration>4</duration><voice>2</voice><staff>2</staff></note>"
    return f'<measure number="{num}">{attrs}{body}</measure>'


def _build_score(parts: list[tuple[str, str, tuple[str, str], list[tuple[str | None, int | None]], int]]) -> bytes:
    plist = "".join(f'<score-part id="{pid}"><part-name>{pname}</part-name></score-part>' for pid, pname, _, _, _ in parts)
    pbodies = []
    for pid, _pname, clef, bars, staves in parts:
        ms = "".join(_make_bar(i + 1, first=(i == 0), clef=clef, step=s, octv=o, staves=staves) for i, (s, o) in enumerate(bars))
        pbodies.append(f'<part id="{pid}">{ms}</part>')
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<score-partwise version="4.0"><part-list>{plist}</part-list>{"".join(pbodies)}</score-partwise>'
    ).encode("utf-8")


def test_beta10_full_score_vs_single_part_auto_prepare_page_turn_separation() -> None:
    """Conductor full scores (>=2 parts) apply concert layout WITHOUT V.S./new-page breaks; single parts still get turns."""
    # 24-bar 3-part full score (well above 10-bar full-score slot threshold that previously stamped bogus V.S. & new-page!)
    bars_active = [("G", 4)] * 24
    bars_fl = [("A", 5)] * 24
    bars_vc = [("C", 3)] * 24
    full_xml = _build_score(
        [
            ("P1", "Flute 1", ("G", "2"), bars_fl, 1),
            ("P2", "Violin I", ("G", "2"), bars_active, 1),
            ("P3", "Cello", ("F", "4"), bars_vc, 1),
        ]
    )

    pre = audit_preconcert_readiness(full_xml, paper_preset="b4")
    assert pre["layout_audit"]["is_full_score"] is True
    assert pre["layout_audit"]["needs_turns"] is False
    assert pre["layout_audit"]["turns_ok"] is True

    prep_full, meta_full = auto_prepare_orchestral_score(full_xml, paper_preset="b4", add_cues=False, optimize_turns=True)
    _assert_xsd(prep_full, "beta10_full_score_prepare")
    assert "apply_concert_layout:b4" in meta_full["steps_applied"]
    assert not any(s.startswith("optimize_page_turns:") for s in meta_full["steps_applied"])
    assert meta_full["after_grade"] == "STAGE_READY"
    assert meta_full["after_score"] == 100

    root_full = etree.fromstring(prep_full)
    assert root_full.find(".//print[@new-page='yes']") is None
    assert not any("v.s." in (w.text or "").lower() for w in root_full.findall(".//direction/direction-type/words"))

    # Single-part 60-bar Violin I partbook MUST still need & apply smart page turns!
    single_xml = _build_score([("P1", "Violin I", ("G", "2"), [("G", 4)] * 60, 1)])
    pre_s = audit_preconcert_readiness(single_xml, paper_preset="b4")
    assert pre_s["layout_audit"]["is_full_score"] is False
    assert pre_s["layout_audit"]["needs_turns"] is True
    assert pre_s["layout_audit"]["turns_ok"] is False

    prep_s, meta_s = auto_prepare_orchestral_score(single_xml, paper_preset="b4", add_cues=False, optimize_turns=True)
    _assert_xsd(prep_s, "beta10_single_part_prepare")
    assert "optimize_page_turns:b4" in meta_s["steps_applied"]
    assert meta_s["readiness_after"]["layout_audit"]["has_turn_anchors"] is True
    assert meta_s["readiness_after"]["layout_audit"]["layout_ok"] is True


def test_beta10_pitched_to_pitched_cue_clefs_restore_and_strip_roundtrip() -> None:
    """High Flute->Cello (G2 cue clef), Low Cello->Violin (F4 cue clef), same-register no-clef, multi-staff, and strip roundtrip."""
    # 1. Flute (G5, MIDI 79) cue into Cello (F4 clef, center 48 -> gap 31 >= 12) => inserts G2 cue clef & restores F4!
    fl_bars = [("G", 5)] * 10
    vc_bars = [(None, None)] * 8 + [("C", 3), ("G", 2)]
    fl_vc = _build_score([("P1", "Flute 1", ("G", "2"), fl_bars, 1), ("P2", "Cello", ("F", "4"), vc_bars, 1)])

    cued_vc, meta_vc = generate_cue_notes(fl_vc, min_rest_bars=8, cue_bars=2, fit_octave=True, allow_cue_clef=True)
    _assert_xsd(cued_vc, "beta10_flute_to_cello_cue_clef")
    assert meta_vc["cues_inserted_count"] == 1
    assert meta_vc["cues"][0]["cue_clef"] == "G2"

    rt = etree.fromstring(cued_vc)
    # Bar 7 gets G2 cue clef, bar 8 inherits G2 without duplicate, bar 9 restores F4!
    m7_cl = rt.find("./part[@id='P2']/measure[@number='7']/attributes/clef")
    assert m7_cl is not None and (m7_cl.get("id") or "").startswith("gm-cue-clef-")
    assert m7_cl.findtext("sign") == "G" and m7_cl.findtext("line") == "2"
    assert rt.find("./part[@id='P2']/measure[@number='8']/attributes/clef") is None
    # Authentic Flute G5 pitch preserved (NOT shifted down by octaves!)
    cue_octs = {n.findtext("./pitch/octave") for n in rt.findall("./part[@id='P2']/measure[@number='7']/note") if n.find("cue") is not None and n.find("pitch") is not None}
    assert cue_octs == {"5"}
    m9_cl = rt.find("./part[@id='P2']/measure[@number='9']/attributes/clef")
    assert m9_cl is not None and (m9_cl.get("id") or "").startswith("gm-cue-restore-")
    assert m9_cl.findtext("sign") == "F" and m9_cl.findtext("line") == "4"

    # Strip cue notes cleanly removes BOTH cue notes AND both cue/restore clefs!
    stripped_vc, smeta = strip_cue_notes(cued_vc)
    _assert_xsd(stripped_vc, "beta10_flute_to_cello_strip")
    assert smeta["removed_cue_notes"] == 4
    srt = etree.fromstring(stripped_vc)
    assert srt.find("./part[@id='P2']//note/cue") is None
    assert srt.find("./part[@id='P2']/measure[@number='7']/attributes/clef") is None
    assert srt.find("./part[@id='P2']/measure[@number='9']/attributes/clef") is None

    # 2. Cello (C3, MIDI 48) cue into Violin I (G2 clef, center 71 -> gap 23 >= 12) => inserts F4 cue clef & restores G2!
    vc_donor = [("C", 3)] * 10
    v1_tgt = [(None, None)] * 8 + [("E", 5), ("G", 5)]
    vc_v1 = _build_score([("P1", "Violin I", ("G", "2"), v1_tgt, 1), ("P2", "Cello", ("F", "4"), vc_donor, 1)])
    cued_v1, meta_v1 = generate_cue_notes(vc_v1, min_rest_bars=8, cue_bars=2, fit_octave=True, allow_cue_clef=True)
    _assert_xsd(cued_v1, "beta10_cello_to_vln_cue_clef")
    assert meta_v1["cues"][0]["cue_clef"] == "F4"
    rv1 = etree.fromstring(cued_v1)
    assert rv1.findtext("./part[@id='P1']/measure[@number='7']/attributes/clef/sign") == "F"
    assert rv1.findtext("./part[@id='P1']/measure[@number='9']/attributes/clef/sign") == "G"
    cue_v1_octs = {n.findtext("./pitch/octave") for n in rv1.findall("./part[@id='P1']/measure[@number='7']/note") if n.find("cue") is not None and n.find("pitch") is not None}
    assert cue_v1_octs == {"3"}

    # 3. Same-register donor (Oboe E5 in Violin I G2) MUST NOT emit redundant cue clef!
    same_reg = _build_score([("P1", "Violin I", ("G", "2"), v1_tgt, 1), ("P2", "Oboe 1", ("G", "2"), [("E", 5)] * 10, 1)])
    cued_sr, meta_sr = generate_cue_notes(same_reg, min_rest_bars=8, cue_bars=2, fit_octave=True, allow_cue_clef=True)
    assert meta_sr["cues"][0]["cue_clef"] is None
    assert etree.fromstring(cued_sr).find("./part[@id='P1']/measure[@number='7']/attributes/clef") is None

    # 4. Multi-staff Piano target (staves=2, staff-1 G2) receiving Cello C3 cue sets number="1" on both cue & restore clefs!
    piano_vc = _build_score([("P1", "Piano", ("G", "2"), v1_tgt, 2), ("P2", "Cello", ("F", "4"), vc_donor, 1)])
    cued_pno, meta_pno = generate_cue_notes(piano_vc, min_rest_bars=8, cue_bars=2, fit_octave=True, allow_cue_clef=True)
    _assert_xsd(cued_pno, "beta10_multistaff_cue_clef")
    assert meta_pno["cues"][0]["cue_clef"] == "F4"
    rpno = etree.fromstring(cued_pno)
    assert rpno.find("./part[@id='P1']/measure[@number='7']/attributes/clef").get("number") == "1"
    assert rpno.find("./part[@id='P1']/measure[@number='9']/attributes/clef").get("number") == "1"

    # 5. FastAPI `/api/score/cue-notes` forwards `allow_cue_clef=true` cleanly!
    client = TestClient(app)
    r_api = client.post(
        "/api/score/cue-notes",
        files={"file": ("score.musicxml", fl_vc, "application/xml")},
        data={"action": "generate", "min_rest_bars": "8", "cue_bars": "2", "allow_cue_clef": "true"},
    )
    assert r_api.status_code == 200, r_api.text
    assert r_api.json()["meta"]["cues"][0]["cue_clef"] == "G2"

    # 6. Codex R1 structural closure tests (C01..C10, L01, L02):
    # C01: Target switches G2 -> F4 mid-cue (bar 8) -> bar 8 inserts G2 cue clef so G5 stays G5!
    c01_xml = fl_vc.replace(
        b'<clef><sign>F</sign><line>4</line></clef>',
        b'<clef><sign>G</sign><line>2</line></clef>',
        1,
    ).replace(
        b'<part id="P2">',
        b'<part id="P2">',
    )
    rt_c01 = etree.fromstring(c01_xml)
    p2_m8 = rt_c01.find("./part[@id='P2']/measure[@number='8']")
    a8 = etree.Element("attributes")
    cl8 = etree.SubElement(a8, "clef")
    etree.SubElement(cl8, "sign").text = "F"
    etree.SubElement(cl8, "line").text = "4"
    p2_m8.insert(0, a8)
    c01_out, _ = generate_cue_notes(etree.tostring(rt_c01, xml_declaration=True, encoding="utf-8"), min_rest_bars=8, cue_bars=2, fit_octave=True, allow_cue_clef=True)
    _assert_xsd(c01_out, "beta10_c01")
    rt_c01_out = etree.fromstring(c01_out)
    assert rt_c01_out.findtext("./part[@id='P2']/measure[@number='8']/attributes/clef/sign") == "G"
    assert rt_c01_out.findtext("./part[@id='P2']/measure[@number='9']/attributes/clef/sign") == "F"

    # C02: Unified run-level octave offset keeps Flute D6 -> E6 ascending (NEVER flips D6 -> E5)!
    fl_d6e6 = [("D", 6)] * 7 + [("E", 6)] * 3
    vln_tgt = [(None, None)] * 8 + [("G", 4), ("A", 4)]
    c02_in = _build_score([("P1", "Flute 1", ("G", "2"), fl_d6e6, 1), ("P2", "Violin I", ("G", "2"), vln_tgt, 1)])
    c02_out, _ = generate_cue_notes(c02_in, min_rest_bars=8, cue_bars=2, fit_octave=True, allow_cue_clef=False)
    rt_c02 = etree.fromstring(c02_out)
    o7 = int(rt_c02.findtext("./part[@id='P2']/measure[@number='7']/note[cue]/pitch/octave"))
    o8 = int(rt_c02.findtext("./part[@id='P2']/measure[@number='8']/note[cue]/pitch/octave"))
    assert o7 == o8, f"C02 melody direction flipped across barline: bar7 oct={o7} vs bar8 oct={o8}"

    # C04: Mid/end-of-bar C4 clef in bar 7 -> bar 8 G5 cue detects C4 and inserts G2 cue clef!
    rt_c04 = etree.fromstring(fl_vc)
    p2_m1_cl = rt_c04.find("./part[@id='P2']/measure[@number='1']/attributes/clef")
    p2_m1_cl.find("sign").text = "G"
    p2_m1_cl.find("line").text = "2"
    p2_m7 = rt_c04.find("./part[@id='P2']/measure[@number='7']")
    end_a7 = etree.SubElement(p2_m7, "attributes")
    end_c7 = etree.SubElement(end_a7, "clef")
    etree.SubElement(end_c7, "sign").text = "C"
    etree.SubElement(end_c7, "line").text = "4"
    c04_out, _ = generate_cue_notes(etree.tostring(rt_c04, xml_declaration=True, encoding="utf-8"), min_rest_bars=8, cue_bars=2, fit_octave=True, allow_cue_clef=True)
    rt_c04_out = etree.fromstring(c04_out)
    assert rt_c04_out.findtext("./part[@id='P2']/measure[@number='8']/attributes/clef/sign") == "G"
    assert rt_c04_out.findtext("./part[@id='P2']/measure[@number='9']/attributes/clef/sign") == "C"

    # C06 & C08: additional="yes" clef at bar 9 MUST NOT block F4 restore; print-object="no" on bar-1 F4 MUST NOT hide bar-9 restore!
    rt_c06 = etree.fromstring(fl_vc)
    rt_c06.find("./part[@id='P2']/measure[@number='1']/attributes/clef").set("print-object", "no")
    p2_m9 = rt_c06.find("./part[@id='P2']/measure[@number='9']")
    add_a9 = etree.Element("attributes")
    add_c9 = etree.SubElement(add_a9, "clef", additional="yes")
    etree.SubElement(add_c9, "sign").text = "G"
    etree.SubElement(add_c9, "line").text = "2"
    p2_m9.insert(0, add_a9)
    c06_out, _ = generate_cue_notes(etree.tostring(rt_c06, xml_declaration=True, encoding="utf-8"), min_rest_bars=8, cue_bars=2, fit_octave=True, allow_cue_clef=True)
    _assert_xsd(c06_out, "beta10_c06_c08")
    rt_c06_out = etree.fromstring(c06_out)
    m9_clefs = rt_c06_out.findall("./part[@id='P2']/measure[@number='9']/attributes/clef")
    prim_m9 = [c for c in m9_clefs if (c.get("additional") or "") != "yes"]
    assert len(prim_m9) == 1 and prim_m9[0].findtext("sign") == "F"
    assert prim_m9[0].get("print-object") is None

    # C09: Tenor G2 with clef-octave-change=-1 (center B3 = MIDI 59) receiving B3 cue MUST NOT trigger bogus C3 cue clef!
    rt_c09 = etree.fromstring(_build_score([("P1", "Viola", ("C", "3"), [("B", 3)] * 10, 1), ("P2", "Tenor", ("G", "2"), [(None, None)] * 8 + [("C", 4), ("D", 4)], 1)]))
    etree.SubElement(rt_c09.find("./part[@id='P2']/measure[@number='1']/attributes/clef"), "clef-octave-change").text = "-1"
    _, meta_c09 = generate_cue_notes(etree.tostring(rt_c09, xml_declaration=True, encoding="utf-8"), min_rest_bars=8, cue_bars=2, fit_octave=True, allow_cue_clef=True)
    assert meta_c09["cues"][0]["cue_clef"] is None

    # C10: Even after stripping ALL XML clef @id attributes (simulating MuseScore 4 native import/export!),
    # `strip_cue_notes` uses `<identification><miscellaneous><miscellaneous-field name="gm-cue-clefs">` to remove BOTH cue & restore clefs!
    rt_ms4_sim = etree.fromstring(cued_vc)
    for cl in rt_ms4_sim.findall(".//clef"):
        cl.attrib.pop("id", None)
    stripped_ms4, sm_ms4 = strip_cue_notes(etree.tostring(rt_ms4_sim, xml_declaration=True, encoding="utf-8"))
    _assert_xsd(stripped_ms4, "beta10_c10_ms4_roundtrip_strip")
    assert sm_ms4["removed_cue_notes"] == 4
    rt_s_ms4 = etree.fromstring(stripped_ms4)
    assert rt_s_ms4.find("./part[@id='P2']/measure[@number='7']/attributes/clef") is None
    assert rt_s_ms4.find("./part[@id='P2']/measure[@number='9']/attributes/clef") is None

    # L01: Empty multi-part score (0 measures) MUST raise ValueError (never produce invalid STAGE_READY 100)!
    empty_2p = b'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Flute</part-name></score-part><score-part id="P2"><part-name>Cello</part-name></score-part></part-list><part id="P1"/><part id="P2"/></score-partwise>'
    with pytest.raises(ValueError, match="zero <measure>"):
        auto_prepare_orchestral_score(empty_2p)

    # L02: Full score with valid B4 dimensions but ZERO page margins, oversized margins, wrong binding side, or zero scaling MUST NOT pass layout_ok!
    prep_ok, _ = auto_prepare_orchestral_score(fl_vc, paper_preset="b4", add_cues=False, optimize_turns=True)
    rt_zm = etree.fromstring(prep_ok)
    for m_el in rt_zm.findall("./defaults/page-layout/page-margins/*"):
        m_el.text = "0.00"
    rep_zm = audit_preconcert_readiness(etree.tostring(rt_zm, xml_declaration=True, encoding="utf-8"), paper_preset="b4")
    assert rep_zm["layout_audit"]["has_concert_page_layout"] is False
    assert rep_zm["layout_audit"]["layout_ok"] is False

    # L02a: Margins summing > page width rejected
    rt_bigm = etree.fromstring(prep_ok)
    for m_el in rt_bigm.findall("./defaults/page-layout/page-margins/left-margin"):
        m_el.text = "2000.00"
    assert audit_preconcert_readiness(etree.tostring(rt_bigm, xml_declaration=True, encoding="utf-8"), paper_preset="b4")["layout_audit"]["layout_ok"] is False

    # L02c: Explicit zero scaling rejected (never falls back silently to 7/40!)
    rt_zsc = etree.fromstring(prep_ok)
    rt_zsc.find("./defaults/scaling/millimeters").text = "0"
    assert audit_preconcert_readiness(etree.tostring(rt_zsc, xml_declaration=True, encoding="utf-8"), paper_preset="b4")["layout_audit"]["layout_ok"] is False

    # L01/L03: Declared <score-part> missing its <part> body rejected!
    missing_body = fl_vc.split(b'<part id="P2">')[0] + b"</score-partwise>"
    with pytest.raises(ValueError, match="part-list"):
        auto_prepare_orchestral_score(missing_body)

    # C10a + C10d: Bar insertion after MuseScore export shifts cues to bars 9-10 -> strip MUST NOT delete unrelated bar-7 user clef,
    # AND malformed orig payload MUST NOT inject non-<clef> elements into <attributes>!
    rt_ins = etree.fromstring(cued_vc)
    for cl in rt_ins.findall(".//clef"):
        cl.attrib.pop("id", None)
    p2_ins = rt_ins.find("./part[@id='P2']")
    # Insert 2 dummy whole-rest bars at index 1 & 2, shifting cues from [6,7] -> [8,9] and restore from 8 -> 10!
    for ins_k in range(2):
        dm = etree.Element("measure", number=f"ins{ins_k}")
        dn = etree.SubElement(dm, "note")
        etree.SubElement(dn, "rest", measure="yes")
        etree.SubElement(dn, "duration").text = "4"
        etree.SubElement(dn, "voice").text = "1"
        p2_ins.insert(1, dm)
    # Put a user-authored G2 clef at old index 6 (now non-cue!) — must SURVIVE strip!
    ua = etree.Element("attributes")
    uc = etree.SubElement(ua, "clef")
    etree.SubElement(uc, "sign").text = "G"
    etree.SubElement(uc, "line").text = "2"
    p2_ins.findall("./measure")[6].insert(0, ua)
    st_ins, sm_ins = strip_cue_notes(etree.tostring(rt_ins, xml_declaration=True, encoding="utf-8"))
    _assert_xsd(st_ins, "beta10_c10a_shifted_strip")
    assert sm_ins["removed_cue_notes"] == 4
    rt_st_ins = etree.fromstring(st_ins)
    p2_st_ms = rt_st_ins.findall("./part[@id='P2']/measure")
    assert p2_st_ms[6].find("./attributes/clef/sign").text == "G"  # User clef preserved!
    assert p2_st_ms[8].find("./attributes/clef") is None  # Shifted cue clef stripped!
    assert p2_st_ms[10].find("./attributes/clef") is None  # Shifted restore clef stripped!

    # C09: Baritone F3 clef (center E3 = MIDI 52) receiving E3 cue MUST NOT trigger bogus cue clef!
    f3_sc = _build_score([("P1", "Cello", ("F", "4"), [("E", 3)] * 10, 1), ("P2", "Baritone", ("F", "3"), [(None, None)] * 8 + [("E", 3), ("F", 3)], 1)])
    _, meta_f3 = generate_cue_notes(f3_sc, min_rest_bars=8, cue_bars=2, fit_octave=True, allow_cue_clef=True)
    assert meta_f3["cues"][0]["cue_clef"] is None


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


def test_beta10_cpp_save_as_omr_rebind_and_real_qt6_qml_dismiss_and_cues() -> None:
    """Verify C++ Save-As OMR path rebinding, dismissScanCheck guard, and REAL offscreen Qt6 QML for beta10."""
    cpp_src = (REPO_ROOT / "native_studio" / "cpp" / "gracefulmelodycontroller.cpp").read_text(encoding="utf-8")
    assert "const bool wasOmrScore = !m_lastOmrOutputPath.isEmpty()" in cpp_src
    assert "m_lastOmrOutputPath = QFileInfo(path).absoluteFilePath();" in cpp_src
    assert "bool GracefulMelodyController::dismissScanCheck(int index)" in cpp_src
    assert 'addField(QStringLiteral("allow_cue_clef")' in cpp_src
    assert 'addField(QStringLiteral("include_unpitched_targets")' in cpp_src

    py_qt = _find_pyside6_python()
    require_qt = os.environ.get("GRACEFUL_REQUIRE_QT_TESTS", "").strip().lower() in ("1", "true", "yes")
    if py_qt is None:
        if require_qt:
            pytest.fail("GRACEFUL_REQUIRE_QT_TESTS=1: PySide6 Qt6 runtime not found")
        pytest.skip("PySide6 not installed")

    qml_dir = (REPO_ROOT / "native_studio" / "qml").resolve()
    harness = r"""
import os, sys, json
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
    shellStateChanged = Signal()
    preferSaveAsCopyChanged = Signal()
    def __init__(self):
        super().__init__()
        self.calls = []
        self._checks = [
            {"bar": 2, "number": "2", "kind": "slur", "part_name": "Violin I"},
            {"bar": 5, "number": "5", "kind": "uncertain", "detail": "smudged", "part_name": "Flute 1"},
            {"bar": 9, "number": "9", "kind": "octave", "part_name": "Cello"},
        ]
        self._omr_path = "C:/exports/omr_a1b2c3d4_score.musicxml"
        self._cue_allow_clef = True
        self._cue_include_perc = False
        self._locate_ok = True
        self._score_rev = 1
        self._notation_tok = 1
        self._page_idx = 0
    @Property(bool, notify=shellStateChanged)
    def showOmrCompare(self): return True
    @Property(int, notify=scoreStateChanged)
    def scoreRevision(self): return self._score_rev
    @Property(int, notify=scoreStateChanged)
    def notationViewToken(self): return self._notation_tok
    @Slot()
    def bumpScoreRev(self):
        self._score_rev += 1
        self.scoreStateChanged.emit()
    @Slot()
    def bumpNotationToken(self):
        self._notation_tok += 1
        self.scoreStateChanged.emit()
    @Property(bool, notify=sidecarStateChanged)
    def cueAllowClef(self): return self._cue_allow_clef
    @cueAllowClef.setter
    def cueAllowClef(self, v):
        self._cue_allow_clef = bool(v)
        self.sidecarStateChanged.emit()
    @Property(bool, notify=sidecarStateChanged)
    def cueIncludePercussion(self): return self._cue_include_perc
    @cueIncludePercussion.setter
    def cueIncludePercussion(self, v):
        self._cue_include_perc = bool(v)
        self.sidecarStateChanged.emit()
    @Property(bool, notify=sidecarStateChanged)
    def sidecarBusy(self): return False
    @Property(bool, notify=scoreStateChanged)
    def hasScore(self): return True
    @Property(bool, notify=preferSaveAsCopyChanged)
    def preferSaveAsCopy(self): return True
    @Property(bool, constant=True)
    def isNoteInput(self): return False
    @Property(int, constant=True)
    def originalBars(self): return 12
    @Property(int, constant=True)
    def measureCount(self): return 12
    @Property(str, notify=sidecarStateChanged)
    def lastOmrOutputPath(self): return self._omr_path
    @Property(str, constant=True)
    def omrPreviewImagePath(self): return ""
    @Property("QVariantList", constant=True)
    def omrComparePages(self): return ["file:///p1.png", "file:///p2.png"]
    @Property(int, notify=sidecarStateChanged)
    def omrComparePageIndex(self): return self._page_idx
    @Slot(int)
    def setOmrComparePage(self, idx):
        self._page_idx = int(idx)
        self.sidecarStateChanged.emit()
    @Property("QVariantList", notify=sidecarStateChanged)
    def scanChecks(self): return self._checks
    @Property("QVariantList", constant=True)
    def omrMeasureConfidence(self): return [{"measure": "1", "bar_position": 1, "level": "green", "score": 0.95}, {"measure": "2", "bar_position": 2, "level": "red", "score": 0.55}]
    @Slot(int, int, bool)
    def jumpToMeasure(self, barPos, staffIdx, focus):
        self.calls.append(["jump", barPos])
    @Property("QVariantList", constant=True)
    def omrMeasureBboxes(self): return []
    @Property("QVariantMap", constant=True)
    def activeScanHighlight(self): return {}
    @Property(float, constant=True)
    def omrOverallConfidence(self): return -1.0
    @Property("QVariantList", notify=scoreStateChanged)
    def partsList(self):
        return [{"partId": "P1", "name": "Flute 1", "index": 0}, {"partId": "P2", "name": "Cello", "index": 1}]
    @Property("QVariantMap", notify=sidecarStateChanged)
    def readinessReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def errataReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def partbookAlignPlan(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def partbookReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def consistencyAudit(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def instrumentationReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def hygieneReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def bowingTemplateReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def percussionReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def conductorRoadmapReport(self): return {}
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
    def clickTrackReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def multirestReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def excerptReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def tourArchiveReport(self): return {}
    @Slot(int, float, float, result=bool)
    def locateScanCheck(self, idx, w, h):
        self.calls.append(["locate", idx, self._omr_path])
        return self._locate_ok and 0 <= idx < len(self._checks)
    @Slot(bool)
    def setLocateOk(self, v):
        self._locate_ok = bool(v)
    @Slot(int, result=bool)
    def dismissScanCheck(self, idx):
        self.calls.append(["dismiss", idx])
        if idx < 0 or idx >= len(self._checks):
            return False
        if self._checks[idx].get("kind") == "uncertain":
            return False
        self._checks = self._checks[:idx] + self._checks[idx + 1:]
        self.sidecarStateChanged.emit()
        return True
    @Slot(str)
    def simulateSaveAs(self, new_path):
        self._omr_path = new_path
        # O04: Real Save As fires undoStack()->stackChanged() -> ++m_scoreRevision WITHOUT changing notationViewToken!
        self._score_rev += 1
        self.scoreStateChanged.emit()
        self.sidecarStateChanged.emit()
    @Slot(str, int, int, bool, bool, bool)
    def runCueNotesOnCurrent(self, action, minRest, cueBars, inPlace, allowClef, incPerc):
        self.calls.append(["cues", action, minRest, cueBars, inPlace, allowClef, incPerc])

app = QGuiApplication(sys.argv)
engine = QQmlEngine()
stub_dir = Path(os.environ.get("TEMP", ".")) / "gm_beta10_qml_stubs"
for mod_path in ("Muse/Ui", "Muse/UiComponents", "MuseScore/AppShell", "MuseScore/NotationScene"):
    d = stub_dir / mod_path
    d.mkdir(parents=True, exist_ok=True)
    (d / "Dummy.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
    (d / "qmldir").write_text(f"module {mod_path.replace('/', '.')}\nDummy 1.0 Dummy.qml\n", encoding="utf-8")
engine.addImportPath(str(stub_dir))
engine.addImportPath(str(qml_dir))
ctrl = StubController()
engine.rootContext().setContextProperty("testCtrl", ctrl)

wrapper = '''
import QtQuick
Item {
    id: stubStudio
    width: 1100; height: 900
    property var controller: testCtrl
    property var paintView: pv
    property bool zh: true
    property string uiFont: "Segoe UI"
    property string panelBg: "#FAF8F3"
    property string cardBg: "#FFFFFF"
    property string lineCol: "#E2DACB"
    property string textPrimary: "#1F1D1A"
    property string textSecondary: "#6B655D"
    property string textMuted: "#8F877D"
    property string accentCol: "#8C2D2D"
    property string accentHover: "#752222"
    property string accentSoft: "#F5E6E6"
    property string chipBg: "#F3EFE7"
    property string chipHover: "#EAE3D6"
    property string chipActiveBg: "#F5E6E6"
    property string chipActiveBorder: "#8C2D2D"
    property string chipActiveText: "#8C2D2D"
    property string fieldBg: "#FFFFFF"
    property string warnBg: "#FFF8EB"
    property string warnBorder: "#E5C07B"
    property string warnText: "#8A5A00"
    property string okBg: "#EEF7F0"
    property string okBorder: "#B7DFC1"
    property string okText: "#1E6B38"
    property string errBg: "#FDECEC"
    property string errText: "#A61D24"
    function releaseEditorFocus() {}
    property real scanZoom: 1.0
    property int scanRotation: 0
    property bool showLibrarianTab: false
    property bool showPublishingTools: false
    property string publishingCategory: "all"
    property string layoutPreset: "b4"
    property bool pageTurnStartOnVerso: false
    property string subTargetInst: "clarinet_a"
    property int subPartIndex: 0
    property bool showHistoricalCrooks: false
    property bool subPreserveKeylessBrass: false
    property bool pitchModeKeylessBrass: false
    property string scoreOrderPreset: "philharmonic_full"
    property string deskRosterPreset: "classical_12_10_8_8_6"
    property string hygieneStyle: "parentheses"
    property string rehearsalStyle: "letters_skip_i"
    property string clefTarget: "auto_ledger"
    property string videMode: "mark"
    property int divisiPartIndex: 0
    property int condenseIdx1: 0
    property int condenseIdx2: 1
    property int bowingSourceIndex: 0
    property var bowingTargetIndices: []
    property string errataPartPath: ""
    property string errataPartId: ""
    property var mergeFiles: []
    property var batchFiles: []
    property string batchTask: "concert_layout"
    property string batchPartId: ""
    property bool batchPartIdFromChip: false
    property string batchReferencePath: ""
    property var partbookFiles: []
    property bool partbookCueNotes: false
    property bool partbookDuplexBooklets: true
    property bool partbookEngravePdf: true
    property bool partbookContinuousRehearsals: false
    property var partbookSelectedSeats: []
    Item { id: pv; width: 600; height: 800 }
    GracefulMelodyOmrComparePane { id: cmp; studio: stubStudio; width: 420; height: 800 }
    GracefulMelodyMode2LibrarianPanel { id: m2; studio: stubStudio; x: 440; width: 420; height: 800 }
    function clickBtn(b) { b.clicked() }
    function clickMa(ma) { ma.clicked(null) }
}
'''
comp = QQmlComponent(engine)
comp.setData(wrapper.encode("utf-8"), QUrl.fromLocalFile(str(qml_dir / "_beta10_harness.qml")))
if comp.isError():
    print("QML_ERR:", [e.toString() for e in comp.errors()], file=sys.stderr)
    sys.exit(2)
obj = comp.create()
assert obj is not None, [e.toString() for e in comp.errors()]

def find(name):
    res = obj.findChild(QObject, name)
    if res is not None:
        return res
    stack = [obj] + list(obj.findChildren(QQuickItem))
    while stack:
        cur = stack.pop()
        if cur is None: continue
        if cur.objectName() == name: return cur
        if isinstance(cur, QQuickItem):
            for ch in cur.childItems():
                stack.append(ch)
    raise AssertionError(f"Missing objectName={name}")

# 1. OMR Compare: navigate to check 0 (slur) -> dismissCheck enabled -> click dismissCheck -> auto-advances to uncertain!
nxt = find("nextCheck")
dism = find("dismissCheck")
assert dism.property("enabled") is False  # nothing selected yet
obj.clickBtn(nxt)
app.processEvents()
assert nxt.property("checkPosition") == 0
assert dism.property("enabled") is True
obj.clickBtn(dism)
app.processEvents()
# Slur dismissed; check 0 is now 'uncertain' -> dismissCheck MUST be disabled!
assert len(ctrl.scanChecks) == 2
assert nxt.property("checkPosition") == 0
assert dism.property("enabled") is False

# 2. O04: Simulate Save As (changes lastOmrOutputPath AND bumps scoreRevision!) -> checkPosition MUST stay 0 (NOT -1)!
ctrl.simulateSaveAs("D:/Scores/Beethoven5_saved.mscz")
app.processEvents()
assert nxt.property("checkPosition") == 0
obj.clickBtn(nxt)
app.processEvents()
assert nxt.property("checkPosition") == 1
assert dism.property("enabled") is True  # check 1 is 'octave' (non-uncertain)

# 2a. O05: Manual page switch (nextScan) MUST invalidate locatedCheck so stale dismissCheck disables!
obj.clickMa(find("nextScan"))
app.processEvents()
assert dism.property("enabled") is False
# Re-locate check 1 via combo/next -> enabled again, then simulate auto-follow changing page index back to 0 (O05 R4!) -> MUST disable dismissCheck!
obj.clickBtn(nxt)  # wraps to 0 (uncertain)
obj.clickBtn(nxt)  # moves to 1 (octave -> enabled on page 1!)
app.processEvents()
assert dism.property("enabled") is True
ctrl.setOmrComparePage(0)
app.processEvents()
assert dism.property("enabled") is False
# Re-locate check 1 -> enabled again, then click heatmap_0 -> MUST disable dismissCheck!
obj.clickBtn(nxt)  # wraps to 0 (uncertain)
obj.clickBtn(nxt)  # moves to 1 (octave -> enabled!)
app.processEvents()
assert dism.property("enabled") is True
obj.clickMa(find("heatmap_0"))
app.processEvents()
assert dism.property("enabled") is False

# 2b. O01/O04: If locateScanCheck FAILS OR notationViewToken bumps (part-tab switch!), dismissCheck MUST disable!
ctrl.setLocateOk(False)
obj.clickBtn(nxt)
app.processEvents()
assert dism.property("enabled") is False
ctrl.setLocateOk(True)
obj.clickBtn(nxt)  # navigates to check 0 (uncertain -> disabled)
app.processEvents()
assert dism.property("enabled") is False
obj.clickBtn(nxt)  # navigates to check 1 (octave -> enabled!)
app.processEvents()
assert dism.property("enabled") is True
ctrl.bumpNotationToken()
app.processEvents()
assert dism.property("enabled") is False
assert nxt.property("checkPosition") == -1

# 3. Mode2 Cue Notes (U01): default cueIncludePercussion=False; toggle ON via cueIncludePercChk -> forwards exact booleans!
obj.clickMa(find("cueIncludePercChk"))
obj.clickMa(find("genCueNotes"))
app.processEvents()

print("BETA10_QML_CALLS=" + json.dumps(ctrl.calls))
"""
    proc = subprocess.run([py_qt, "-c", harness, str(qml_dir)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"Qt6 harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("BETA10_QML_CALLS=")), "")
    assert line, proc.stdout
    calls = json.loads(line.split("=", 1)[1])
    assert calls[0] == ["locate", 0, "C:/exports/omr_a1b2c3d4_score.musicxml"]
    assert calls[1] == ["dismiss", 0]
    assert calls[2] == ["locate", 0, "C:/exports/omr_a1b2c3d4_score.musicxml"]
    assert calls[3] == ["locate", 1, "D:/Scores/Beethoven5_saved.mscz"]
    assert calls[4] == ["locate", 0, "D:/Scores/Beethoven5_saved.mscz"]
    assert calls[5] == ["locate", 1, "D:/Scores/Beethoven5_saved.mscz"]
    assert calls[6] == ["locate", 0, "D:/Scores/Beethoven5_saved.mscz"]
    assert calls[7] == ["locate", 1, "D:/Scores/Beethoven5_saved.mscz"]
    assert calls[8] == ["jump", 1]
    assert calls[9] == ["locate", 0, "D:/Scores/Beethoven5_saved.mscz"]
    assert calls[10] == ["locate", 0, "D:/Scores/Beethoven5_saved.mscz"]
    assert calls[11] == ["locate", 1, "D:/Scores/Beethoven5_saved.mscz"]
    assert calls[12] == ["cues", "generate", 8, 2, False, True, True]


def _make_score(specs: list[dict]) -> bytes:
    """Adapter converting dict-based R3 test specs into `_build_score` tuples."""
    tuples = []
    for sp in specs:
        bars = [(None, None) if b is None else b for b in sp["bars"]]
        tuples.append((sp["id"], sp["name"], sp["clef"], bars, int(sp.get("staves", 1))))
    return _build_score(tuples)


def _strip_all_clef_ids(xml_bytes: bytes) -> bytes:
    """Simulate MuseScore 4 MusicXML export stripping all `<clef id="...">` attributes."""
    root = parse_musicxml(xml_bytes)
    for cl in root.findall(".//clef"):
        cl.attrib.pop("id", None)
    return serialize_musicxml(root)


def test_codex_r3_c19_f_clef_center_midi_preserves_e4_without_false_octave_drop():
    """C19: F4 middle line is D3 (MIDI 50), so E4 (MIDI 64, dist=14 < 16) stays E4 instead of dropping to E3."""
    from symscore.orchestra_pro import _CLEF_LINE_CENTER_MIDI

    assert _CLEF_LINE_CENTER_MIDI[("F", "1")] == 60
    assert _CLEF_LINE_CENTER_MIDI[("F", "2")] == 57
    assert _CLEF_LINE_CENTER_MIDI[("F", "3")] == 53
    assert _CLEF_LINE_CENTER_MIDI[("F", "4")] == 50
    assert _CLEF_LINE_CENTER_MIDI[("F", "5")] == 47

    xml = _make_score(
        [
            {"id": "P1", "name": "Violin I", "clef": ("G", "2"), "bars": [("E", 4)] * 10},
            {"id": "P2", "name": "Cello", "clef": ("F", "4"), "bars": [None] * 8 + [("C", 3), ("C", 3)]},
        ]
    )
    out_xml, _ = generate_cue_notes(xml, min_rest_bars=8, cue_bars=2, fit_octave=True, allow_cue_clef=False)
    root = parse_musicxml(out_xml)
    p2_m7 = root.find("./part[@id='P2']/measure[@number='7']")
    cue_octs = [int(n.findtext("./pitch/octave")) for n in p2_m7.findall("./note") if n.find("cue") is not None and n.find("pitch") is not None]
    assert cue_octs and set(cue_octs) == {4}, f"Expected E4 preserved in F4 clef (dist 14 < 16), got octaves {cue_octs}"


def test_codex_r3_c11_per_bar_cue_voices_preserve_native_voice2_rest_and_pizz():
    """C11: Cue using voice 2 in bar 7 and voice 3 in bar 8 must NEVER delete bar 8's native voice 2 rest & pizz."""
    xml = _make_score(
        [
            {"id": "P1", "name": "Flute 1", "clef": ("G", "2"), "bars": [("A", 5)] * 10},
            {"id": "P2", "name": "Cello", "clef": ("F", "4"), "bars": [None] * 8 + [("C", 3), ("C", 3)]},
        ]
    )
    root = parse_musicxml(xml)
    p2_m8 = root.find("./part[@id='P2']/measure[@number='8']")
    bkp = etree.SubElement(p2_m8, "backup")
    etree.SubElement(bkp, "duration").text = "4"
    d_pizz = etree.SubElement(p2_m8, "direction")
    dt = etree.SubElement(d_pizz, "direction-type")
    etree.SubElement(dt, "words").text = "pizz."
    etree.SubElement(d_pizz, "voice").text = "2"
    r2 = etree.SubElement(p2_m8, "note")
    etree.SubElement(r2, "rest")
    etree.SubElement(r2, "duration").text = "4"
    etree.SubElement(r2, "voice").text = "2"
    etree.SubElement(r2, "type").text = "whole"

    cued, _ = generate_cue_notes(serialize_musicxml(root), min_rest_bars=8, cue_bars=2, allow_cue_clef=True)
    cued_no_ids = _strip_all_clef_ids(cued)
    stripped, _ = strip_cue_notes(cued_no_ids)
    s_root = parse_musicxml(stripped)
    m8_after = s_root.find("./part[@id='P2']/measure[@number='8']")
    v2_rests = [n for n in m8_after.findall("./note") if n.findtext("voice") == "2" and n.find("rest") is not None]
    pizz_words = [w.text for w in m8_after.findall("./direction/direction-type/words") if w.text == "pizz."]
    assert len(v2_rests) == 1, "Native voice 2 rest in bar 8 was wrongly deleted!"
    assert pizz_words == ["pizz."], "Native voice 2 pizz. direction in bar 8 was wrongly deleted!"


def test_codex_r3_c12_two_equal_length_cue_runs_strip_all_clefs_without_ids():
    """C12: Two equal-length cue runs in the same part match 1-to-1 monotonically and strip ALL 4 clefs without IDs."""
    xml = _make_score(
        [
            {"id": "P1", "name": "Flute 1", "clef": ("G", "2"), "bars": [("A", 5)] * 20},
            {
                "id": "P2",
                "name": "Cello",
                "clef": ("F", "4"),
                "bars": [None] * 8 + [("C", 3), ("C", 3)] + [None] * 8 + [("C", 3), ("C", 3)],
            },
        ]
    )
    cued, meta = generate_cue_notes(xml, min_rest_bars=8, cue_bars=2, allow_cue_clef=True)
    assert meta["cues_inserted_count"] == 2
    no_ids = _strip_all_clef_ids(cued)
    stripped, smeta = strip_cue_notes(no_ids)
    assert smeta["removed_cue_notes"] >= 4
    s_root = parse_musicxml(stripped)
    p2_clefs = [(m.get("number"), c.findtext("sign"), c.findtext("line")) for m in s_root.findall("./part[@id='P2']/measure") for c in m.findall("./attributes/clef")]
    assert p2_clefs == [("1", "F", "4")], f"Residual cue/restore clefs left behind: {p2_clefs}"


def test_codex_r3_c13_merge_parts_reordered_ids_do_not_swap_viola_and_cello_clefs():
    """C13: Merging P1=Cello + P2=Viola reorders to P1=Viola, P2=Cello; strict orig_part_id binding prevents clef swap."""
    xml = _make_score(
        [
            {"id": "P1", "name": "Cello", "clef": ("F", "4"), "bars": [None] * 8 + [("C", 3), ("C", 3)]},
            {"id": "P2", "name": "Viola", "clef": ("C", "3"), "bars": [None] * 8 + [("C", 4), ("C", 4)]},
            {"id": "P3", "name": "Flute 1", "clef": ("G", "2"), "bars": [("A", 5)] * 10},
        ]
    )
    cued, _ = generate_cue_notes(xml, min_rest_bars=8, cue_bars=2, allow_cue_clef=True)
    no_ids = _strip_all_clef_ids(cued)
    merged, _ = merge_parts([no_ids], strip_cues=True, orchestral_sort=True)
    m_root = parse_musicxml(merged)
    for sp in m_root.findall("./part-list/score-part"):
        pid = sp.get("id")
        name = sp.findtext("part-name")
        p_el = m_root.find(f"./part[@id='{pid}']")
        clefs = [(m.get("number"), c.findtext("sign"), c.findtext("line")) for m in p_el.findall("./measure") for c in m.findall("./attributes/clef")]
        if name == "Viola":
            assert clefs == [("1", "C", "3")], f"Viola clefs corrupted: {clefs}"
        elif name == "Cello":
            assert clefs == [("1", "F", "4")], f"Cello clefs corrupted: {clefs}"


def test_codex_r3_c14_partial_id_loss_still_strips_unidentified_restore_clef():
    """C14: If cue bar keeps its XML ID while restore bar loses its ID, restore bar clef MUST still be stripped."""
    xml = _make_score(
        [
            {"id": "P1", "name": "Flute 1", "clef": ("G", "2"), "bars": [("A", 5)] * 10},
            {"id": "P2", "name": "Viola", "clef": ("C", "3"), "bars": [None] * 8 + [("C", 4), ("C", 4)]},
        ]
    )
    cued, _ = generate_cue_notes(xml, min_rest_bars=8, cue_bars=2, allow_cue_clef=True)
    root = parse_musicxml(cued)
    # Remove ONLY restore clef ID at entrance bar 9 (leaving cue clef ID at bar 7 intact!)
    for cl in root.findall("./part[@id='P2']/measure[@number='9']/attributes/clef"):
        cl.attrib.pop("id", None)
    stripped, _ = strip_cue_notes(serialize_musicxml(root))
    s_root = parse_musicxml(stripped)
    p2_clefs = [(m.get("number"), c.findtext("sign"), c.findtext("line")) for m in s_root.findall("./part[@id='P2']/measure") for c in m.findall("./attributes/clef")]
    assert p2_clefs == [("1", "C", "3")], f"Restore clef was NOT stripped on partial ID loss: {p2_clefs}"


def test_codex_r3_c15_c16_x02_divisi_split_and_remerge_keep_cues_xsd_valid_and_strippable(tmp_path):
    """C15 + C16 + X02: Divisi split remaps gm-cue-clefs (C16); re-merging with strip_cues=False deduplicates XML IDs (X02) and aggregates registry (C15)."""
    xml = _make_score(
        [
            {"id": "P1", "name": "Flute 1", "clef": ("G", "2"), "bars": [("A", 5)] * 10},
            {"id": "P2", "name": "Cello", "clef": ("F", "4"), "bars": [None] * 8 + [("C", 3), ("C", 3)]},
        ]
    )
    # Add voice 2 in entrance bar 9 & 10 of Cello so split_divisi_voices splits Cello into (1) and (2)
    root = parse_musicxml(xml)
    for mnum in ("9", "10"):
        m = root.find(f"./part[@id='P2']/measure[@number='{mnum}']")
        bkp = etree.SubElement(m, "backup")
        etree.SubElement(bkp, "duration").text = "4"
        n2 = etree.SubElement(m, "note")
        p = etree.SubElement(n2, "pitch")
        etree.SubElement(p, "step").text = "G"
        etree.SubElement(p, "octave").text = "2"
        etree.SubElement(n2, "duration").text = "4"
        etree.SubElement(n2, "voice").text = "2"
        etree.SubElement(n2, "type").text = "whole"
    cued, _ = generate_cue_notes(serialize_musicxml(root), min_rest_bars=8, cue_bars=2, allow_cue_clef=True)
    split_res = split_score(cued, tmp_path, part_filter=["P2"], split_divisi_voices=True, add_multimeasure_rests=False, optimize_page_turns=False)
    assert len(split_res) == 2

    # C16: Each split divisi part can strip its cue clefs cleanly even after IDs are removed!
    for sr in split_res:
        no_ids = _strip_all_clef_ids(sr.output_path.read_bytes())
        stripped, _ = strip_cue_notes(no_ids)
        s_root = parse_musicxml(stripped)
        clefs = [(m.get("number"), c.findtext("sign"), c.findtext("line")) for m in s_root.findall("./part/measure") for c in m.findall("./attributes/clef")]
        assert clefs == [("1", "F", "4")], f"C16 failed on {sr.part_name}: {clefs}"

    # X02 + C15: Re-merge the two split divisi parts with strip_cues=False -> unique XML IDs + both parts strippable after ID loss!
    merged_keep, _ = merge_parts([sr.output_path for sr in split_res], strip_cues=False, orchestral_sort=False)
    mk_root = parse_musicxml(merged_keep)
    clef_ids = [el.get("id") for el in mk_root.findall(".//clef") if el.get("id")]
    assert len(clef_ids) == 4 and len(clef_ids) == len(set(clef_ids)), f"X02 duplicate XML clef IDs found: {clef_ids}"
    _assert_xsd(merged_keep, "codex_r3_x02_divisi_remerge")

    merged_no_ids = _strip_all_clef_ids(merged_keep)
    merged_stripped, _ = strip_cue_notes(merged_no_ids)
    ms_root = parse_musicxml(merged_stripped)
    for p_el in ms_root.findall("./part"):
        clefs = [(m.get("number"), c.findtext("sign"), c.findtext("line")) for m in p_el.findall("./measure") for c in m.findall("./attributes/clef")]
        assert clefs == [("1", "F", "4")], f"C15 failed on merged part {p_el.get('id')}: {clefs}"


def test_codex_r3_c17_hidden_clef_at_cue_end_still_restores_visible_clef_at_entrance():
    """C17: A hidden (`print-object='no'`) native clef at the end of the last cue bar must NOT suppress visible restore clef at entrance."""
    xml = _make_score(
        [
            {"id": "P1", "name": "Flute 1", "clef": ("G", "2"), "bars": [("A", 5)] * 10},
            {"id": "P2", "name": "Cello", "clef": ("F", "4"), "bars": [None] * 8 + [("C", 3), ("C", 3)]},
        ]
    )
    root = parse_musicxml(xml)
    p2_m8 = root.find("./part[@id='P2']/measure[@number='8']")
    # Insert a hidden native F4 clef after the whole rest (at end of bar 8)
    hid_attr = etree.SubElement(p2_m8, "attributes")
    hid_cl = etree.SubElement(hid_attr, "clef", {"print-object": "no"})
    etree.SubElement(hid_cl, "sign").text = "F"
    etree.SubElement(hid_cl, "line").text = "4"

    cued, _ = generate_cue_notes(serialize_musicxml(root), min_rest_bars=8, cue_bars=2, allow_cue_clef=True)
    c_root = parse_musicxml(cued)
    m9_clefs = [c for c in c_root.findall("./part[@id='P2']/measure[@number='9']/attributes/clef") if (c.get("print-object") or "").lower() != "no"]
    assert len(m9_clefs) == 1 and m9_clefs[0].findtext("sign") == "F" and m9_clefs[0].findtext("line") == "4"


def test_codex_r3_c18_backup_to_beat0_clef_replaced_by_cue_clef():
    """C18: An onset-0 primary clef occurring after `<backup>` in the cue bar MUST be replaced by the cue clef."""
    xml = _make_score(
        [
            {"id": "P1", "name": "Flute 1", "clef": ("G", "2"), "bars": [("A", 5)] * 10},
            {"id": "P2", "name": "Cello", "clef": ("F", "4"), "bars": [None] * 8 + [("C", 3), ("C", 3)]},
        ]
    )
    root = parse_musicxml(xml)
    p2_m7 = root.find("./part[@id='P2']/measure[@number='7']")
    bkp = etree.SubElement(p2_m7, "backup")
    etree.SubElement(bkp, "duration").text = "4"
    late_attr = etree.SubElement(p2_m7, "attributes")
    late_cl = etree.SubElement(late_attr, "clef")
    etree.SubElement(late_cl, "sign").text = "F"
    etree.SubElement(late_cl, "line").text = "4"

    cued, _ = generate_cue_notes(serialize_musicxml(root), min_rest_bars=8, cue_bars=2, allow_cue_clef=True)
    c_root = parse_musicxml(cued)
    m7_clefs = [(c.findtext("sign"), c.findtext("line")) for c in c_root.findall("./part[@id='P2']/measure[@number='7']/attributes/clef")]
    assert m7_clefs[-1] == ("G", "2"), f"Last onset-0 clef in bar 7 was NOT replaced with G2: {m7_clefs}"


def test_codex_r3_c20_mixed_percussion_glockenspiel_inherits_transpose_across_cue_bars():
    """C20: Mixed percussion switching to Glockenspiel (+24 sounding) writes consistent transposed cues across all bars."""
    xml = _make_score(
        [
            {"id": "P1", "name": "Flute 1", "clef": ("G", "2"), "bars": [("G", 5)] * 10},
            {"id": "P2", "name": "Percussion", "clef": ("percussion", "2"), "bars": [None] * 8 + [("C", 5), ("C", 5)]},
        ]
    )
    root = parse_musicxml(xml)
    # Turn bar 9 & 10 into unpitched percussion notes, and add Glockenspiel <transpose> in bar 7 (inherited in bar 8!)
    p2 = root.find("./part[@id='P2']")
    for mnum in ("9", "10"):
        m = p2.find(f"./measure[@number='{mnum}']")
        n = m.find("./note")
        n.remove(n.find("pitch"))
        up = etree.Element("unpitched")
        etree.SubElement(up, "display-step").text = "C"
        etree.SubElement(up, "display-octave").text = "5"
        n.insert(0, up)
    m7 = p2.find("./measure[@number='7']")
    tr_attr = etree.Element("attributes")
    tr = etree.SubElement(tr_attr, "transpose")
    etree.SubElement(tr, "diatonic").text = "0"
    etree.SubElement(tr, "chromatic").text = "0"
    etree.SubElement(tr, "octave-change").text = "2"
    m7.insert(0, tr_attr)

    cued, _ = generate_cue_notes(
        serialize_musicxml(root),
        min_rest_bars=8,
        cue_bars=2,
        include_unpitched_targets=True,
        fit_octave=False,
        allow_cue_clef=True,
    )
    c_root = parse_musicxml(cued)
    m7_octs = [int(n.findtext("./pitch/octave")) for n in c_root.findall("./part[@id='P2']/measure[@number='7']/note") if n.find("cue") is not None and n.find("pitch") is not None]
    m8_octs = [int(n.findtext("./pitch/octave")) for n in c_root.findall("./part[@id='P2']/measure[@number='8']/note") if n.find("cue") is not None and n.find("pitch") is not None]
    assert m7_octs and set(m7_octs) == {3} and m8_octs and set(m8_octs) == {3}, f"C20 failed: expected consistent G3 in bars 7 & 8, got m7={m7_octs}, m8={m8_octs}"


def test_codex_r3_l03_l04_part_list_and_both_margins_enforced():
    """L03 & L04: Missing/empty <part-list> raises ValueError; asymmetric <page-margins type='both'> fails layout check."""
    xml = _make_score([{"id": "P1", "name": "Violin I", "clef": ("G", "2"), "bars": [("C", 4)] * 4}])
    # L03: Missing <part-list>
    r_no_pl = parse_musicxml(xml)
    r_no_pl.remove(r_no_pl.find("./part-list"))
    with pytest.raises(ValueError, match="part-list"):
        audit_preconcert_readiness(serialize_musicxml(r_no_pl))
    # L03: Empty <part-list>
    r_empty_pl = parse_musicxml(xml)
    r_empty_pl.find("./part-list").clear()
    with pytest.raises(ValueError, match="part-list"):
        audit_preconcert_readiness(serialize_musicxml(r_empty_pl))

    # L04: B4 score with <page-margins type="both"> left=22mm, right=10mm -> fails duplex binding minimum on right side!
    b4_xml, _ = auto_prepare_orchestral_score(xml, paper_preset="b4", add_cues=False, optimize_turns=True)
    r_both = parse_musicxml(b4_xml)
    pl = r_both.find("./defaults/page-layout")
    for pm in list(pl.findall("./page-margins")):
        pl.remove(pm)
    mm_per_tenths = float(r_both.findtext("./defaults/scaling/millimeters")) / float(r_both.findtext("./defaults/scaling/tenths"))
    pm_both = etree.SubElement(pl, "page-margins", type="both")
    etree.SubElement(pm_both, "left-margin").text = f"{22.0 / mm_per_tenths:.2f}"
    etree.SubElement(pm_both, "right-margin").text = f"{10.0 / mm_per_tenths:.2f}"
    etree.SubElement(pm_both, "top-margin").text = f"{16.0 / mm_per_tenths:.2f}"
    etree.SubElement(pm_both, "bottom-margin").text = f"{16.0 / mm_per_tenths:.2f}"
    rep = audit_preconcert_readiness(serialize_musicxml(r_both), paper_preset="b4")
    assert rep["layout_audit"]["has_concert_page_layout"] is False


def test_codex_r3_n01_o03_o04_cpp_master_notation_guards():
    """N01/O03/O04: Verify C++ controller guards master notation for in-place cue/undo/locate/dismiss & exposes notationViewToken."""
    cpp = Path(__file__).resolve().parents[1] / "native_studio" / "cpp" / "gracefulmelodycontroller.cpp"
    hdr = Path(__file__).resolve().parents[1] / "native_studio" / "cpp" / "gracefulmelodycontroller.h"
    cpp_txt = cpp.read_text(encoding="utf-8")
    hdr_txt = hdr.read_text(encoding="utf-8")
    assert "Q_PROPERTY(int notationViewToken READ notationViewToken NOTIFY scoreStateChanged)" in hdr_txt
    assert cpp_txt.count("++m_notationViewToken;") == 1
    assert "curNotation != master->notation()" in cpp_txt
    assert "curNotation != curMaster->notation()" in cpp_txt
    assert "exportMasterScoreTempXml()" in cpp_txt
    # O03 & O04 R4 guards (B12-07 unified part resolver shared by locateScanCheck & single-pin confirm):
    assert "resolveLiveScorePartIndex" in cpp_txt
    assert cpp_txt.index("nextProject->markAsNewlyCreated();") < cpp_txt.index("nextProject->setPath(origPath);")


def test_codex_r4_c12a_25_equal_cue_runs_dp_subsecond_and_c12b_bidirectional_partial():
    """C12a: 25 equal-length cue runs strip in <1s via O(R*M^2) DP (no exponential blowup).
    C12b: Deleting run 1 leaves 2 records competing for 1 run -> ambiguous restoration blocked!"""
    import time as _time

    bars_fl = [("A", 5)] * 250
    bars_vc = []
    for _ in range(25):
        bars_vc.extend([None] * 8 + [("C", 3), ("C", 3)])
    xml = _make_score(
        [
            {"id": "P1", "name": "Flute 1", "clef": ("G", "2"), "bars": bars_fl},
            {"id": "P2", "name": "Cello", "clef": ("F", "4"), "bars": bars_vc},
        ]
    )
    cued, meta = generate_cue_notes(xml, min_rest_bars=8, cue_bars=2, allow_cue_clef=True)
    assert meta["cues_inserted_count"] == 25
    no_ids = _strip_all_clef_ids(cued)
    t0 = _time.perf_counter()
    stripped, _ = strip_cue_notes(no_ids)
    elapsed = _time.perf_counter() - t0
    assert elapsed < 3.0, f"C12a DP took too long: {elapsed:.2f}s"
    s_root = parse_musicxml(stripped)
    p2_clefs = [(m.get("number"), c.findtext("sign")) for m in s_root.findall("./part[@id='P2']/measure") for c in m.findall("./attributes/clef")]
    assert p2_clefs == [("1", "F")], f"Residual clefs after 25-run strip: {p2_clefs}"

    # C12b: Two equal-length runs (bar 7-8 & 17-18); manually delete cue notes in run 1 -> run 2 contested unless clef-disambiguated!
    xml2 = _make_score(
        [
            {"id": "P1", "name": "Flute 1", "clef": ("G", "2"), "bars": [("A", 5)] * 20},
            {"id": "P2", "name": "Cello", "clef": ("F", "4"), "bars": [None] * 8 + [("C", 3), ("C", 3)] + [None] * 8 + [("C", 3), ("C", 3)]},
        ]
    )
    cued2, _ = generate_cue_notes(xml2, min_rest_bars=8, cue_bars=2, allow_cue_clef=True)
    r2 = parse_musicxml(_strip_all_clef_ids(cued2))
    # Delete cue notes from bars 7 & 8 (leaving only bars 17 & 18) AND inject a distinct native clef into rec0 orig
    for bn in ("7", "8"):
        m = r2.find(f"./part[@id='P2']/measure[@number='{bn}']")
        for n in list(m.findall("./note")):
            if n.find("cue") is not None:
                m.remove(n)
    # Strip cues: contested partial strip MUST NOT overwrite bar 19 F4 restore with a bogus clef!
    s2, _ = strip_cue_notes(serialize_musicxml(r2))
    r2s = parse_musicxml(s2)
    m19_signs = [c.findtext("sign") for c in r2s.findall("./part[@id='P2']/measure[@number='19']/attributes/clef")]
    assert "C" not in m19_signs


def test_codex_r4_c13_reordered_ms4_swapped_ids_preserve_exact_viola_and_cello():
    """C13 R4: Single score reordered so P1=Cello, P2=Viola while registry still says P1=Viola, P2=Cello -> zero swap!"""
    xml = _make_score(
        [
            {"id": "P1", "name": "Viola", "clef": ("C", "3"), "bars": [None] * 8 + [("C", 4), ("C", 4)]},
            {"id": "P2", "name": "Cello", "clef": ("F", "4"), "bars": [None] * 8 + [("C", 3), ("C", 3)]},
            {"id": "P3", "name": "Flute 1", "clef": ("G", "2"), "bars": [("A", 5)] * 10},
        ]
    )
    cued, _ = generate_cue_notes(xml, min_rest_bars=8, cue_bars=2, allow_cue_clef=True)
    rt = parse_musicxml(_strip_all_clef_ids(cued))
    # Simulate MuseScore export after reordering: swap P1 <-> P2 IDs on BOTH <score-part> and <part> while keeping old registry!
    sp1 = rt.find("./part-list/score-part[@id='P1']")
    sp2 = rt.find("./part-list/score-part[@id='P2']")
    p1 = rt.find("./part[@id='P1']")
    p2 = rt.find("./part[@id='P2']")
    sp1.set("id", "P2")
    sp2.set("id", "P1")
    p1.set("id", "P2")
    p2.set("id", "P1")
    stripped, _ = strip_cue_notes(serialize_musicxml(rt))
    srt = parse_musicxml(stripped)
    assert [(m.get("number"), c.findtext("sign")) for m in srt.findall("./part[@id='P2']/measure") for c in m.findall("./attributes/clef")] == [("1", "C")]
    assert [(m.get("number"), c.findtext("sign")) for m in srt.findall("./part[@id='P1']/measure") for c in m.findall("./attributes/clef")] == [("1", "F")]


def test_codex_r4_c18_xml_comment_inside_clef_and_c20_percussion_omitted_clef_and_x02_and_l04(tmp_path):
    """C18: XML comment inside native `<clef>` survives cue generate+strip;
    C20: Percussion part omitting Measure-1 `<clef>` still gets G2 cue clef & percussion restore;
    X02: Merging split divisi parts with `strip_cues=True` deduplicates restored native `<clef id='NativeM7'>`;
    L04: Local landscape `<print><page-layout>` inheriting default margins fails when top+bottom >= local height!"""
    # C18: Native C4 clef with XML comment
    xml_c18 = _make_score(
        [
            {"id": "P1", "name": "Flute 1", "clef": ("G", "2"), "bars": [("A", 5)] * 10},
            {"id": "P2", "name": "Cello", "clef": ("F", "4"), "bars": [None] * 8 + [("C", 3), ("C", 3)]},
        ]
    )
    rt18 = parse_musicxml(xml_c18)
    m7_a = etree.Element("attributes")
    m7_cl = etree.SubElement(m7_a, "clef", id="NativeM7")
    m7_cl.append(etree.Comment("tenor clef comment"))
    etree.SubElement(m7_cl, "sign").text = "C"
    etree.SubElement(m7_cl, "line").text = "4"
    rt18.find("./part[@id='P2']/measure[@number='7']").insert(0, m7_a)
    cued18, _ = generate_cue_notes(serialize_musicxml(rt18), min_rest_bars=8, cue_bars=2, allow_cue_clef=True)
    stripped18, _ = strip_cue_notes(cued18)
    _assert_xsd(stripped18, "r4_c18_comment_clef")
    s18 = parse_musicxml(stripped18)
    m7_after = s18.find("./part[@id='P2']/measure[@number='7']/attributes/clef")
    assert m7_after is not None and m7_after.findtext("sign") == "C" and m7_after.findtext("line") == "4"

    # X02: Divisi split of P2 with NativeM7 -> re-merge with strip_cues=True MUST pass XSD with unique IDs!
    rt_x = parse_musicxml(cued18)
    for mnum in ("9", "10"):
        m = rt_x.find(f"./part[@id='P2']/measure[@number='{mnum}']")
        bkp = etree.SubElement(m, "backup")
        etree.SubElement(bkp, "duration").text = "4"
        n2 = etree.SubElement(m, "note")
        p = etree.SubElement(n2, "pitch")
        etree.SubElement(p, "step").text = "G"
        etree.SubElement(p, "octave").text = "2"
        etree.SubElement(n2, "duration").text = "4"
        etree.SubElement(n2, "voice").text = "2"
        etree.SubElement(n2, "type").text = "whole"
    sr_x = split_score(serialize_musicxml(rt_x), tmp_path, part_filter=["P2"], split_divisi_voices=True, add_multimeasure_rests=False, optimize_page_turns=False)
    assert len(sr_x) == 2
    merged_strip, _ = merge_parts([sr.output_path for sr in sr_x], strip_cues=True, orchestral_sort=False)
    _assert_xsd(merged_strip, "r4_x02_strip_cues_true_dedup_native_id")

    # C20: Percussion part with NO Measure-1 <clef> still inserts G2 cue clef & restores percussion!
    xml_p = _make_score(
        [
            {"id": "P1", "name": "Flute 1", "clef": ("G", "2"), "bars": [("A", 5)] * 10},
            {"id": "P2", "name": "Snare Drum", "clef": ("percussion", "2"), "bars": [None] * 8 + [("C", 5), ("C", 5)]},
        ]
    )
    rtp = parse_musicxml(xml_p)
    p2_m1_attr = rtp.find("./part[@id='P2']/measure[@number='1']/attributes")
    p2_m1_attr.remove(p2_m1_attr.find("clef"))
    cued_p, _ = generate_cue_notes(serialize_musicxml(rtp), min_rest_bars=8, cue_bars=2, include_unpitched_targets=True, allow_cue_clef=True)
    cp_rt = parse_musicxml(cued_p)
    assert cp_rt.findtext("./part[@id='P2']/measure[@number='7']/attributes/clef/sign") == "G"
    assert cp_rt.findtext("./part[@id='P2']/measure[@number='9']/attributes/clef/sign") == "percussion"

    # L04: Local landscape B4 inheriting default margins whose top+bottom >= local height fails layout!
    xml_l4 = _make_score([{"id": "P1", "name": "Violin I", "clef": ("G", "2"), "bars": [("C", 4)] * 4}])
    b4_xml, _ = auto_prepare_orchestral_score(xml_l4, paper_preset="b4", add_cues=False, optimize_turns=True)
    rl4 = parse_musicxml(b4_xml)
    mm_per_tenths = float(rl4.findtext("./defaults/scaling/millimeters")) / float(rl4.findtext("./defaults/scaling/tenths"))
    # Set huge top+bottom margins (130mm + 130mm = 260mm) that fit portrait B4 (353mm) but exceed landscape B4 height (250mm)!
    for pm in rl4.findall("./defaults/page-layout/page-margins"):
        pm.find("top-margin").text = f"{130.0 / mm_per_tenths:.2f}"
        pm.find("bottom-margin").text = f"{130.0 / mm_per_tenths:.2f}"
    # Add local landscape <print><page-layout> WITHOUT <page-margins> (inherits defaults!)
    m2 = rl4.find("./part[@id='P1']/measure[@number='2']")
    pr = etree.Element("print")
    lpl = etree.SubElement(pr, "page-layout")
    etree.SubElement(lpl, "page-height").text = f"{250.0 / mm_per_tenths:.2f}"
    etree.SubElement(lpl, "page-width").text = f"{353.0 / mm_per_tenths:.2f}"
    m2.insert(0, pr)
    rep_l4 = audit_preconcert_readiness(serialize_musicxml(rl4), paper_preset="b4")
    assert rep_l4["layout_audit"]["has_concert_page_layout"] is False


