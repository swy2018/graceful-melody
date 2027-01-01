"""Tests for v0.6.0 Orchestral Librarian Pro Features:
1. Automated Cue Notes (`generate_cue_notes`, `strip_cue_notes`, `split_score(..., add_cue_notes=True)`)
   including exact donor->sounding->target transposition, multi-rest breaking, and MuseScore 4 roundtrip.
2. Bidirectional Concert Pitch <-> Transposed Pitch (`convert_score_pitch_mode`) with lossless roundtrip
   and octave-transposer preservation (Piccolo / Contrabass).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from lxml import etree as ET

from symscore.ops import serialize_musicxml, split_score
from symscore.orchestra_pro import convert_score_pitch_mode, generate_cue_notes, strip_cue_notes
from symscore.validator import parse_musicxml, validate_musicxml


def _make_orchestra_cue_score() -> bytes:
    """Build a 12-bar 3-part Transposed orchestral score:
    - P1: Violin I (Concert C) plays quarter notes C5-D5-E5-F5 in bars 1..12
    - P2: Clarinet in Bb (<transpose> -1/-2) rests bars 1..10, enters bar 11 with written D5 (concert C5)
    - P3: Horn in F (<transpose> -4/-7) rests bars 1..10, enters bar 11 with written G4 (concert C4)
    """
    root = ET.Element("score-partwise", version="4.0")
    pl = ET.SubElement(root, "part-list")
    specs = [
        ("P1", "Violin I", "Vln. I", None, 0),
        ("P2", "Clarinet in Bb", "Cl. (Bb)", (-1, -2), 2),
        ("P3", "Horn in F", "Hn. (F)", (-4, -7), 1),
    ]
    for pid, name, abbr, _, _ in specs:
        sp = ET.SubElement(pl, "score-part", id=pid)
        ET.SubElement(sp, "part-name").text = name
        ET.SubElement(sp, "part-abbreviation").text = abbr

    for pid, _, _, tr, fifths in specs:
        part = ET.SubElement(root, "part", id=pid)
        for m_no in range(1, 13):
            m = ET.SubElement(part, "measure", number=str(m_no))
            if m_no == 1:
                attr = ET.SubElement(m, "attributes")
                ET.SubElement(attr, "divisions").text = "2" if pid == "P1" else "1"
                ET.SubElement(ET.SubElement(attr, "key"), "fifths").text = str(fifths)
                tm = ET.SubElement(attr, "time")
                ET.SubElement(tm, "beats").text = "4"
                ET.SubElement(tm, "beat-type").text = "4"
                cl = ET.SubElement(attr, "clef")
                ET.SubElement(cl, "sign").text = "G"
                ET.SubElement(cl, "line").text = "2"
                if tr is not None:
                    tr_el = ET.SubElement(attr, "transpose")
                    ET.SubElement(tr_el, "diatonic").text = str(tr[0])
                    ET.SubElement(tr_el, "chromatic").text = str(tr[1])
                if pid != "P1":
                    ms = ET.SubElement(attr, "measure-style")
                    ET.SubElement(ms, "multiple-rest").text = "10"

            if pid == "P1":
                for step in ("C", "D", "E", "F"):
                    n = ET.SubElement(m, "note")
                    p = ET.SubElement(n, "pitch")
                    ET.SubElement(p, "step").text = step
                    ET.SubElement(p, "octave").text = "5"
                    ET.SubElement(n, "duration").text = "2"
                    ET.SubElement(n, "voice").text = "1"
                    ET.SubElement(n, "type").text = "quarter"
            elif m_no <= 10:
                n = ET.SubElement(m, "note")
                ET.SubElement(n, "rest", measure="yes")
                ET.SubElement(n, "duration").text = "4"
                ET.SubElement(n, "voice").text = "1"
                ET.SubElement(n, "type").text = "whole"
            else:
                n = ET.SubElement(m, "note")
                p = ET.SubElement(n, "pitch")
                ET.SubElement(p, "step").text = "D" if pid == "P2" else "G"
                ET.SubElement(p, "octave").text = "5" if pid == "P2" else "4"
                ET.SubElement(n, "duration").text = "4"
                ET.SubElement(n, "voice").text = "1"
                ET.SubElement(n, "type").text = "whole"
    return serialize_musicxml(root)


def test_generate_cue_notes_transposition_multirest_break_and_strip(tmp_path: Path) -> None:
    score = _make_orchestra_cue_score()
    cued_xml, meta = generate_cue_notes(
        score,
        min_rest_bars=8,
        cue_bars=2,
        fit_octave=False,
        rebuild_multimeasure_rests=True,
    )
    assert validate_musicxml(cued_xml).error_count == 0
    assert meta["cues_inserted_count"] == 2

    root = parse_musicxml(cued_xml)
    # 1. Clarinet in Bb (P2): Violin I concert C5-D5-E5-F5 must be transposed UP M2 -> D5-E5-F#5-G5 in bars 9-10!
    p2 = root.find("./part[@id='P2']")
    assert p2 is not None
    # Stale 10-bar multirest MUST be broken into 8-bar multirest (bars 1-8) so cue bars 9-10 are visible!
    assert p2.findtext("./measure[@number='1']/attributes/measure-style/multiple-rest") == "8"
    bar9_p2 = p2.find("./measure[@number='9']")
    assert bar9_p2 is not None
    assert "Vln. I" in [w.text for w in bar9_p2.findall(".//direction-type/words")]
    cues_p2 = [n for n in bar9_p2.findall("./note") if n.find("cue") is not None]
    assert len(cues_p2) == 4
    p2_pitches = [(n.findtext("pitch/step"), n.findtext("pitch/alter") or "0", n.findtext("pitch/octave")) for n in cues_p2]
    assert p2_pitches == [("D", "0", "5"), ("E", "0", "5"), ("F", "1", "5"), ("G", "0", "5")]

    # 2. Horn in F (P3): Violin I concert C5-D5-E5-F5 must be transposed UP P5 -> G5-A5-B5-C6!
    p3 = root.find("./part[@id='P3']")
    assert p3 is not None
    cues_p3 = [n for n in p3.findall("./measure[@number='9']/note") if n.find("cue") is not None]
    p3_pitches = [(n.findtext("pitch/step"), n.findtext("pitch/alter") or "0", n.findtext("pitch/octave")) for n in cues_p3]
    assert p3_pitches == [("G", "0", "5"), ("A", "0", "5"), ("B", "0", "5"), ("C", "0", "6")]

    # 3. Verify split_score(..., add_cue_notes=True) puts cues directly into extracted player parts
    parts_dir = tmp_path / "parts_cued"
    split_res = split_score(score, parts_dir, add_cue_notes=True, cue_min_rest_bars=8, cue_bars=2)
    assert len(split_res) == 3
    cl_part = parse_musicxml(split_res[1].output_path)
    assert cl_part.findtext("./part/measure[@number='1']/attributes/measure-style/multiple-rest") == "8"
    assert len(cl_part.findall("./part/measure[@number='9']/note[cue]")) == 4

    # 4. Verify strip_cue_notes cleanly removes all generated cue overlays
    stripped_xml, s_meta = strip_cue_notes(cued_xml)
    assert validate_musicxml(stripped_xml).error_count == 0
    assert s_meta["removed_cue_notes"] == 16
    assert parse_musicxml(stripped_xml).find(".//cue") is None


def test_concert_transposed_pitch_mode_roundtrip_and_octave_preservation() -> None:
    score = _make_orchestra_cue_score()
    # Add Piccolo (+12 octave transposer) to verify preserve_octave_transposers=True
    r0 = parse_musicxml(score)
    sp = ET.SubElement(r0.find("./part-list"), "score-part", id="P4")
    ET.SubElement(sp, "part-name").text = "Piccolo"
    p4 = ET.SubElement(r0, "part", id="P4")
    for m_no in range(1, 13):
        m = ET.SubElement(p4, "measure", number=str(m_no))
        if m_no == 1:
            a = ET.SubElement(m, "attributes")
            ET.SubElement(a, "divisions").text = "1"
            ET.SubElement(ET.SubElement(a, "key"), "fifths").text = "0"
            t = ET.SubElement(a, "time")
            ET.SubElement(t, "beats").text = "4"
            ET.SubElement(t, "beat-type").text = "4"
            cl = ET.SubElement(a, "clef")
            ET.SubElement(cl, "sign").text = "G"
            ET.SubElement(cl, "line").text = "2"
            tr = ET.SubElement(a, "transpose")
            ET.SubElement(tr, "diatonic").text = "0"
            ET.SubElement(tr, "chromatic").text = "0"
            ET.SubElement(tr, "octave-change").text = "1"
        n = ET.SubElement(m, "note")
        p = ET.SubElement(n, "pitch")
        ET.SubElement(p, "step").text = "C"
        ET.SubElement(p, "octave").text = "5"
        ET.SubElement(n, "duration").text = "4"
        ET.SubElement(n, "voice").text = "1"
        ET.SubElement(n, "type").text = "whole"
    orig_bytes = serialize_musicxml(r0)

    # 1. Transposed -> Concert
    concert_bytes, c_meta = convert_score_pitch_mode(orig_bytes, "concert", preserve_octave_transposers=True)
    assert validate_musicxml(concert_bytes).error_count == 0
    assert c_meta["already_in_mode"] is False
    c_root = parse_musicxml(concert_bytes)
    assert c_root.find("./defaults/concert-score") is not None
    # Clarinet in Bb: written D5 (key D=2 sharps) -> concert C5 (key C=0) + <for-part><part-transpose>
    assert c_root.findtext("./part[@id='P2']/measure[@number='11']/note/pitch/step") == "C"
    assert c_root.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "0"
    assert c_root.find("./part[@id='P2']/measure[@number='1']/attributes/transpose") is None
    assert c_root.findtext("./part[@id='P2']/measure[@number='1']/attributes/for-part/part-transpose/chromatic") == "-2"
    # Horn in F: written G4 (key G=1 sharp) -> concert C4 (key C=0)
    assert c_root.findtext("./part[@id='P3']/measure[@number='11']/note/pitch/step") == "C"
    assert c_root.findtext("./part[@id='P3']/measure[@number='11']/note/pitch/octave") == "4"
    # Piccolo (+12) preserved at written C5 with octave-change=1
    assert c_root.findtext("./part[@id='P4']/measure[@number='1']/note/pitch/octave") == "5"
    assert c_root.findtext("./part[@id='P4']/measure[@number='1']/attributes/transpose/octave-change") == "1"

    # 2. Idempotency check (concert -> concert)
    _, idem_meta = convert_score_pitch_mode(concert_bytes, "concert")
    assert idem_meta["already_in_mode"] is True

    # 3. Lossless round-trip: Concert -> Transposed
    rt_bytes, t_meta = convert_score_pitch_mode(concert_bytes, "transposed", preserve_octave_transposers=True)
    assert validate_musicxml(rt_bytes).error_count == 0
    assert t_meta["already_in_mode"] is False
    rt_root = parse_musicxml(rt_bytes)
    assert rt_root.find("./defaults/concert-score") is None
    assert rt_root.findtext("./part[@id='P2']/measure[@number='11']/note/pitch/step") == "D"
    assert rt_root.findtext("./part[@id='P2']/measure[@number='11']/note/pitch/octave") == "5"
    assert rt_root.findtext("./part[@id='P2']/measure[@number='1']/attributes/key/fifths") == "2"
    assert rt_root.findtext("./part[@id='P2']/measure[@number='1']/attributes/transpose/chromatic") == "-2"
    assert rt_root.findtext("./part[@id='P3']/measure[@number='11']/note/pitch/step") == "G"
    assert rt_root.findtext("./part[@id='P3']/measure[@number='11']/note/pitch/octave") == "4"
    assert rt_root.findtext("./part[@id='P3']/measure[@number='1']/attributes/key/fifths") == "1"
    assert rt_root.findtext("./part[@id='P3']/measure[@number='1']/attributes/transpose/chromatic") == "-7"


def test_musescore4_live_imports_cues_and_concert_score_cleanly(tmp_path: Path) -> None:
    ms = os.environ.get("MUSESCORE_EXE")
    if not ms or not Path(ms).is_file():
        pytest.skip("MUSESCORE_EXE not set")
    score = _make_orchestra_cue_score()
    cued_bytes, _ = generate_cue_notes(score, min_rest_bars=8, cue_bars=2, fit_octave=False)
    concert_bytes, _ = convert_score_pitch_mode(cued_bytes, "concert")
    in_xml = tmp_path / "concert_cued.musicxml"
    out_xml = tmp_path / "ms4_roundtrip.musicxml"
    in_xml.write_bytes(concert_bytes)
    r = subprocess.run([ms, "-o", str(out_xml), str(in_xml)], capture_output=True, text=True, timeout=45)
    assert r.returncode == 0 and out_xml.is_file(), r.stderr
    rt = parse_musicxml(out_xml)
    # MuseScore 4 MUST preserve <concert-score/>, C5 concert pitch (NO double transposition!), and <cue/> notes!
    assert rt.find("./defaults/concert-score") is not None
    assert rt.findtext("./part[@id='P2']/measure[@number='11']/note/pitch/step") == "C"
    assert len(rt.findall("./part[@id='P2']/measure[@number='9']/note[cue]")) == 4


def test_cue_notes_edge_cases_single_part_tacet_and_dangling_ties() -> None:
    # 1. Single-part score rejected cleanly
    root = parse_musicxml(_make_orchestra_cue_score())
    for pid in ("P2", "P3"):
        root.remove(root.find(f"./part[@id='{pid}']"))
        root.find("./part-list").remove(root.find(f"./part-list/score-part[@id='{pid}']"))
    with pytest.raises(ValueError, match="multi-part"):
        generate_cue_notes(serialize_musicxml(root))

    # 2. Tacet-to-end-of-movement (P2 & P3 never re-enter) inserts 0 cues
    tacet_root = parse_musicxml(_make_orchestra_cue_score())
    for pid in ("P2", "P3"):
        for m_no in ("11", "12"):
            m = tacet_root.find(f"./part[@id='{pid}']/measure[@number='{m_no}']")
            for n in list(m.findall("./note")):
                m.remove(n)
            r_el = ET.SubElement(m, "note")
            ET.SubElement(r_el, "rest", measure="yes")
            ET.SubElement(r_el, "duration").text = "4"
            ET.SubElement(r_el, "voice").text = "1"
            ET.SubElement(r_el, "type").text = "whole"
    _, tacet_meta = generate_cue_notes(serialize_musicxml(tacet_root), min_rest_bars=8, cue_bars=2)
    assert tacet_meta["cues_inserted_count"] == 0

    # 3. Donor notes with cross-bar ties/slurs are stripped cleanly in cue overlays
    tie_root = parse_musicxml(_make_orchestra_cue_score())
    p1_bar9_note = tie_root.find("./part[@id='P1']/measure[@number='9']/note")
    assert p1_bar9_note is not None
    ET.SubElement(p1_bar9_note, "tie", type="start")
    not_el = ET.SubElement(p1_bar9_note, "notations")
    ET.SubElement(not_el, "tied", type="start")
    ET.SubElement(not_el, "slur", type="start")
    cued_xml, meta = generate_cue_notes(serialize_musicxml(tie_root), min_rest_bars=8, cue_bars=2)
    assert meta["cues_inserted_count"] == 2
    assert validate_musicxml(cued_xml).error_count == 0
    cued_root = parse_musicxml(cued_xml)
    p2_cues = cued_root.findall("./part[@id='P2']/measure[@number='9']/note[cue]")
    assert len(p2_cues) == 4
    assert all(n.find("tie") is None and n.find(".//tied") is None and n.find(".//slur") is None for n in p2_cues)


def test_pitch_mode_edge_cases_mid_score_transpose_double_and_octave_flag() -> None:
    # 1. Mid-score transposition change rejected cleanly
    mid_root = parse_musicxml(_make_orchestra_cue_score())
    m6 = mid_root.find("./part[@id='P2']/measure[@number='6']")
    a6 = ET.SubElement(m6, "attributes")
    tr6 = ET.SubElement(a6, "transpose")
    ET.SubElement(tr6, "diatonic").text = "-2"
    ET.SubElement(tr6, "chromatic").text = "-3"
    with pytest.raises(ValueError, match="mid-score"):
        convert_score_pitch_mode(serialize_musicxml(mid_root), "concert")

    # 2. Octave <double> rejected cleanly
    dbl_root = parse_musicxml(_make_orchestra_cue_score())
    ET.SubElement(dbl_root.find("./part[@id='P2']/measure[@number='1']/attributes/transpose"), "double")
    with pytest.raises(ValueError, match="double"):
        convert_score_pitch_mode(serialize_musicxml(dbl_root), "concert")

    # 3. preserve_octave_transposers=False shifts Piccolo (+12) up to C6 in concert mode & back to C5
    pic_root = parse_musicxml(_make_orchestra_cue_score())
    sp = ET.SubElement(pic_root.find("./part-list"), "score-part", id="P4")
    ET.SubElement(sp, "part-name").text = "Piccolo"
    p4 = ET.SubElement(pic_root, "part", id="P4")
    m1 = ET.SubElement(p4, "measure", number="1")
    a = ET.SubElement(m1, "attributes")
    ET.SubElement(a, "divisions").text = "1"
    ET.SubElement(ET.SubElement(a, "key"), "fifths").text = "0"
    t = ET.SubElement(a, "time")
    ET.SubElement(t, "beats").text = "4"
    ET.SubElement(t, "beat-type").text = "4"
    cl = ET.SubElement(a, "clef")
    ET.SubElement(cl, "sign").text = "G"
    ET.SubElement(cl, "line").text = "2"
    tr = ET.SubElement(a, "transpose")
    ET.SubElement(tr, "chromatic").text = "0"
    ET.SubElement(tr, "octave-change").text = "1"
    n = ET.SubElement(m1, "note")
    p = ET.SubElement(n, "pitch")
    ET.SubElement(p, "step").text = "C"
    ET.SubElement(p, "octave").text = "5"
    ET.SubElement(n, "duration").text = "4"
    ET.SubElement(n, "voice").text = "1"
    ET.SubElement(n, "type").text = "whole"

    c_bytes, _ = convert_score_pitch_mode(serialize_musicxml(pic_root), "concert", preserve_octave_transposers=False)
    c_root = parse_musicxml(c_bytes)
    assert c_root.findtext("./part[@id='P4']/measure[@number='1']/note/pitch/octave") == "6"
    assert c_root.findtext("./part[@id='P4']/measure[@number='1']/attributes/for-part/part-transpose/octave-change") == "1"

    t_bytes, _ = convert_score_pitch_mode(c_bytes, "transposed", preserve_octave_transposers=False)
    t_root = parse_musicxml(t_bytes)
    assert t_root.findtext("./part[@id='P4']/measure[@number='1']/note/pitch/octave") == "5"
    assert t_root.findtext("./part[@id='P4']/measure[@number='1']/attributes/transpose/octave-change") == "1"


def test_v060_fastapi_endpoints_cue_notes_pitch_mode_and_split() -> None:
    from fastapi.testclient import TestClient
    from symscore.web.app import app

    client = TestClient(app)
    score = _make_orchestra_cue_score()

    # 1. POST /api/score/cue-notes (generate -> strip)
    r_gen = client.post(
        "/api/score/cue-notes",
        files={"file": ("orch.musicxml", score, "application/xml")},
        data={"action": "generate", "min_rest_bars": "8", "cue_bars": "2", "fit_octave": "false"},
    )
    assert r_gen.status_code == 200, r_gen.text
    g = r_gen.json()
    assert g["meta"]["cues_inserted_count"] == 2
    assert g["validation"]["error_count"] == 0
    dl_cued = client.get(g["download_url"])
    assert dl_cued.status_code == 200
    assert len(parse_musicxml(dl_cued.content).findall(".//note[cue]")) == 16

    r_strip = client.post(
        "/api/score/cue-notes",
        data={
            "action": "strip",
            "job_id": g["job_id"],
            "source_filename": g["filename"],
            "revision": g["revision"],
        },
    )
    assert r_strip.status_code == 200, r_strip.text
    s = r_strip.json()
    assert s["meta"]["removed_cue_notes"] == 16
    assert parse_musicxml(client.get(s["download_url"]).content).find(".//cue") is None

    # 2. POST /api/score/pitch-mode (concert -> transposed round-trip)
    r_conc = client.post(
        "/api/score/pitch-mode",
        files={"file": ("orch.musicxml", score, "application/xml")},
        data={"target_mode": "concert", "preserve_octave_transposers": "true"},
    )
    assert r_conc.status_code == 200, r_conc.text
    cj = r_conc.json()
    assert cj["meta"]["already_in_mode"] is False
    c_xml = parse_musicxml(client.get(cj["download_url"]).content)
    assert c_xml.find("./defaults/concert-score") is not None
    assert c_xml.findtext("./part[@id='P2']/measure[@number='11']/note/pitch/step") == "C"

    r_tr = client.post(
        "/api/score/pitch-mode",
        data={
            "target_mode": "transposed",
            "job_id": cj["job_id"],
            "source_filename": cj["filename"],
            "revision": cj["revision"],
        },
    )
    assert r_tr.status_code == 200, r_tr.text
    t_xml = parse_musicxml(client.get(r_tr.json()["download_url"]).content)
    assert t_xml.find("./defaults/concert-score") is None
    assert t_xml.findtext("./part[@id='P2']/measure[@number='11']/note/pitch/step") == "D"

    # 3. POST /api/split with add_cue_notes=true
    r_sp = client.post(
        "/api/split",
        files={"file": ("orch.musicxml", score, "application/xml")},
        data={"add_multirest": "true", "add_cue_notes": "true", "cue_min_rest_bars": "8", "cue_bars": "2"},
    )
    assert r_sp.status_code == 200, r_sp.text
    parts = r_sp.json()["parts"]
    assert len(parts) == 3
    cl_xml = parse_musicxml(client.get(parts[1]["download_url"]).content)
    assert len(cl_xml.findall("./part/measure[@number='9']/note[cue]")) == 4
    assert cl_xml.findtext("./part/measure[@number='1']/attributes/measure-style/multiple-rest") == "8"


def _musicxml40_xsd() -> ET.XMLSchema | None:
    schema_dir = None
    for cand_dir in (
        Path(__file__).resolve().parents[1] / "src" / "symscore" / "schema",
        Path(__file__).resolve().parents[2] / "gm_v2_native" / "MuseScore" / "src" / "importexport" / "musicxml" / "schema",
    ):
        if (cand_dir / "musicxml.xsd").is_file():
            schema_dir = cand_dir
            break
    if schema_dir is None:
        return None
    xsd_path = schema_dir / "musicxml.xsd"

    class _LocalResolver(ET.Resolver):
        def resolve(self, url, id, context):  # noqa: ANN001, A002
            cand = schema_dir / Path(url.split("/")[-1]).name
            return self.resolve_filename(str(cand), context) if cand.is_file() else None

    parser = ET.XMLParser()
    parser.resolvers.add(_LocalResolver())
    return ET.XMLSchema(ET.parse(str(xsd_path), parser))


def test_b01_to_b12_musicxml40_xsd_and_blind_review_regressions() -> None:
    """Strict MusicXML 4.0 XSD & adversarial regressions for every blind-review finding (B01-B12)."""
    schema = _musicxml40_xsd()

    def assert_xsd(xml_bytes: bytes, label: str) -> None:
        assert validate_musicxml(xml_bytes).error_count == 0, label
        if schema is not None:
            doc = ET.fromstring(xml_bytes)
            assert schema.validate(doc), f"XSD failed ({label}): {list(schema.error_log)[:5]}"

    # B03 + B04: existing <defaults><scaling> + <credit> + <measure-style> -> XSD valid in concert & transposed
    r = parse_musicxml(_make_orchestra_cue_score())
    defs = ET.Element("defaults")
    sc = ET.SubElement(defs, "scaling")
    ET.SubElement(sc, "millimeters").text = "7.0"
    ET.SubElement(sc, "tenths").text = "40"
    r.insert(0, defs)
    cr = ET.Element("credit", page="1")
    ET.SubElement(cr, "credit-words").text = "Symphony Test"
    r.insert(1, cr)
    base_full = serialize_musicxml(r)
    assert_xsd(base_full, "base_full")

    cued, _ = generate_cue_notes(base_full, min_rest_bars=8, cue_bars=2, fit_octave=False, rebuild_multimeasure_rests=True)
    assert_xsd(cued, "cued_full")
    conc, _ = convert_score_pitch_mode(cued, "concert")
    assert_xsd(conc, "concert_full")
    rt, _ = convert_score_pitch_mode(conc, "transposed")
    assert_xsd(rt, "transposed_roundtrip")

    # B01 + B02: Bass Clarinet with omitted <diatonic> + <chromatic>-2 + <octave-change>-1 round-trips cleanly
    rb = parse_musicxml(_make_orchestra_cue_score())
    p2_tr = rb.find("./part[@id='P2']/measure[@number='1']/attributes/transpose")
    p2_tr.remove(p2_tr.find("diatonic"))
    ET.SubElement(p2_tr, "octave-change").text = "-1"
    rb_bytes = serialize_musicxml(rb)
    c_bcl, _ = convert_score_pitch_mode(rb_bytes, "concert")
    assert_xsd(c_bcl, "bcl_concert")
    c_bcl_root = parse_musicxml(c_bcl)
    assert c_bcl_root.find("./part[@id='P2']/measure[@number='1']/attributes/for-part/part-transpose/diatonic") is None
    rt_bcl, _ = convert_score_pitch_mode(c_bcl, "transposed")
    assert_xsd(rt_bcl, "bcl_roundtrip")
    rt_p = parse_musicxml(rt_bcl).find("./part[@id='P2']/measure[@number='11']/note/pitch")
    assert (rt_p.findtext("step"), rt_p.findtext("alter") or "0", rt_p.findtext("octave")) == ("D", "0", "5")

    # B05 + B06 + B08 + B09: Donor beams + omitted <voice>/<stem> + stale <accidental> + Voice-2 melody
    # + donor active only on bar 10 + Contrabass->Piccolo octave clamp [0,9] + mid-measure <attributes> on bar 11
    rx = parse_musicxml(_make_orchestra_cue_score())
    # Bar 9: P1 has Voice 1 whole rest, Voice 2 plays ONLY in bar 10 with beam + accidental + no stem
    p1_m9 = rx.find("./part[@id='P1']/measure[@number='9']")
    for n in list(p1_m9.findall("./note")):
        p1_m9.remove(n)
    r9 = ET.SubElement(p1_m9, "note")
    ET.SubElement(r9, "rest", measure="yes")
    ET.SubElement(r9, "duration").text = "8"
    ET.SubElement(r9, "voice").text = "1"
    ET.SubElement(r9, "type").text = "whole"

    p1_m10 = rx.find("./part[@id='P1']/measure[@number='10']")
    for idx_n, n in enumerate(p1_m10.findall("./note")):
        n.find("voice").text = "2"
        ET.SubElement(n, "accidental").text = "natural"
        if idx_n == 0:
            ET.SubElement(n, "beam", number="1").text = "begin"
        elif idx_n == 1:
            ET.SubElement(n, "beam", number="1").text = "end"
    # Insert mid-measure clef change in P2 bar 11 so B08 opening-attributes guard is exercised
    p2_m11 = rx.find("./part[@id='P2']/measure[@number='11']")
    mid_attr = ET.SubElement(p2_m11, "attributes")
    mid_clef = ET.SubElement(mid_attr, "clef")
    ET.SubElement(mid_clef, "sign").text = "F"
    ET.SubElement(mid_clef, "line").text = "4"

    cued_x, meta_x = generate_cue_notes(serialize_musicxml(rx), min_rest_bars=8, cue_bars=2, fit_octave=False)
    assert_xsd(cued_x, "cued_complex_b05_b09")
    assert meta_x["cues_inserted_count"] == 2
    cx_root = parse_musicxml(cued_x)
    # B09: Bar 10 MUST receive donor label even though bar 9 was silent!
    p2_m10_cx = cx_root.find("./part[@id='P2']/measure[@number='10']")
    assert "Vln. I" in [w.text for w in p2_m10_cx.findall(".//direction-type/words")]
    # B05: Stale <accidental> stripped when transposed to Clarinet Bb
    assert all(n.find("accidental") is None for n in p2_m10_cx.findall("./note[cue]"))
    # B08: Bar 11 opening <attributes><divisions>1</divisions> placed BEFORE bar 11's note!
    p2_m11_children = [ch.tag for ch in cx_root.find("./part[@id='P2']/measure[@number='11']")]
    assert p2_m11_children[0] == "attributes"

    # B05 octave clamp: Contrabass (-12) -> Piccolo (+12) with fit_octave=False must stay in [0, 9]
    rc = parse_musicxml(_make_orchestra_cue_score())
    rc.find("./part-list/score-part[@id='P1']/part-name").text = "Contrabass"
    tr1 = ET.SubElement(rc.find("./part[@id='P1']/measure[@number='1']/attributes"), "transpose")
    ET.SubElement(tr1, "chromatic").text = "0"
    ET.SubElement(tr1, "octave-change").text = "-1"
    for p_el in rc.findall("./part[@id='P1']//pitch"):
        p_el.find("octave").text = "1"
    rc.find("./part-list/score-part[@id='P2']/part-name").text = "Piccolo"
    tr2 = rc.find("./part[@id='P2']/measure[@number='1']/attributes/transpose")
    tr2.remove(tr2.find("diatonic"))
    tr2.find("chromatic").text = "0"
    ET.SubElement(tr2, "octave-change").text = "1"
    cued_cb, _ = generate_cue_notes(serialize_musicxml(rc), min_rest_bars=8, cue_bars=2, fit_octave=False)
    assert_xsd(cued_cb, "contrabass_to_piccolo_clamped")
    assert all(int(o.text) >= 0 for o in parse_musicxml(cued_cb).findall("./part[@id='P2']//note[cue]/pitch/octave"))

    # B11: Unpitched percussion part (absent from theory DB) skipped cleanly
    rp = parse_musicxml(_make_orchestra_cue_score())
    rp.find("./part-list/score-part[@id='P3']/part-name").text = "Custom Triangle"
    rp.find("./part[@id='P3']/measure[@number='1']/attributes/clef/sign").text = "percussion"
    cued_p, meta_p = generate_cue_notes(serialize_musicxml(rp), min_rest_bars=8, cue_bars=2)
    assert_xsd(cued_p, "percussion_skipped")
    assert meta_p["cues_inserted_count"] == 1
    assert parse_musicxml(cued_p).find("./part[@id='P3']//cue") is None

    # B07 + B12: strip_cue_notes supports target_parts AND substitutes rests for inline Voice-1 cues
    stripped_p2, s_p2 = strip_cue_notes(cued, target_parts=["P2"])
    assert_xsd(stripped_p2, "strip_p2_only")
    assert s_p2["removed_cue_notes"] == 8
    sp2_root = parse_musicxml(stripped_p2)
    assert sp2_root.find("./part[@id='P2']//cue") is None
    assert len(sp2_root.findall("./part[@id='P3']//note[cue]")) == 8

    # Inline Voice-1 cue note stripped -> becomes rest (zero measure_duration_mismatch!)
    ri = parse_musicxml(_make_orchestra_cue_score())
    p2_m11_n = ri.find("./part[@id='P2']/measure[@number='11']/note")
    p2_m11_n.insert(0, ET.Element("cue"))
    stripped_inline, si_meta = strip_cue_notes(serialize_musicxml(ri))
    assert si_meta["removed_cue_notes"] == 1
    assert_xsd(stripped_inline, "strip_inline_voice1_cue")
    assert parse_musicxml(stripped_inline).find("./part[@id='P2']/measure[@number='11']/note/rest") is not None


def test_b02_b03_cue_idempotency_fermata_and_multivoice_forward_xsd() -> None:
    """B02: Re-running generate_cue_notes is idempotent and fermata rest bars are not entrances.
    B03: Multi-voice voiceless <forward> after <backup> does not overflow, and donor <forward> /
    cross-staff skips emit XSD-valid <note><cue/><rest/> so validate_musicxml stays 0-error."""
    schema = _musicxml40_xsd()
    assert schema is not None, "Local MusicXML 4.0 XSD required for strict verification"

    def assert_valid(xml_bytes: bytes, label: str) -> None:
        val = validate_musicxml(xml_bytes)
        assert val.error_count == 0, f"{label} validator errors: {[i.message for i in val.issues]}"
        doc = ET.fromstring(xml_bytes)
        assert schema.validate(doc), f"XSD failed ({label}): {list(schema.error_log)[:5]}"

    # B02-a: Idempotency on 10-bar rest with min_rest_bars=6, cue_bars=2
    # (run 1 -> cues in bars 9-10; run 2 sees 8 whole rests before bar 9 -> must insert 0 new cues!)
    r_idem = parse_musicxml(_make_orchestra_cue_score())
    run1, meta1 = generate_cue_notes(serialize_musicxml(r_idem), min_rest_bars=6, cue_bars=2)
    assert meta1["cues_inserted_count"] == 2
    assert_valid(run1, "b02_run1")
    run2, meta2 = generate_cue_notes(run1, min_rest_bars=6, cue_bars=2)
    assert meta2["cues_inserted_count"] == 0, f"Duplicate cues inserted on re-run: {meta2}"
    assert parse_musicxml(run2).find("./part[@id='P2']/measure[@number='7']//cue") is None
    assert parse_musicxml(run2).find("./part[@id='P2']/measure[@number='8']//cue") is None
    assert_valid(run2, "b02_run2")

    # B02-b: Silent rest bar with <fermata/> at bar 9 (followed by rests) must NOT trigger cues in bars 7-8
    r_ferm = parse_musicxml(_make_orchestra_cue_score())
    for pid in ("P2", "P3"):
        for m_no in ("11", "12"):
            m = r_ferm.find(f"./part[@id='{pid}']/measure[@number='{m_no}']")
            for n in list(m.findall("./note")):
                m.remove(n)
            rn = ET.SubElement(m, "note")
            ET.SubElement(rn, "rest", measure="yes")
            ET.SubElement(rn, "duration").text = "4"
            ET.SubElement(rn, "voice").text = "1"
            ET.SubElement(rn, "type").text = "whole"
        m9_n = r_ferm.find(f"./part[@id='{pid}']/measure[@number='9']/note")
        ET.SubElement(ET.SubElement(m9_n, "notations"), "fermata")
    ferm_out, ferm_meta = generate_cue_notes(serialize_musicxml(r_ferm), min_rest_bars=8, cue_bars=2)
    assert ferm_meta["cues_inserted_count"] == 0
    assert_valid(ferm_out, "b02_fermata")

    # B03: Donor bar 9 (divisions=2 -> 8 ticks = 4q) has Voice 1 (2q=4) + donor <forward> (1q=2) + Voice 1 (1q=2)
    #      + <backup> (4q=8) + voiceless <forward> (2q=4) + Voice 2 (2q=4)
    r_fwd = parse_musicxml(_make_orchestra_cue_score())
    p1_m9 = r_fwd.find("./part[@id='P1']/measure[@number='9']")
    for ch in list(p1_m9):
        p1_m9.remove(ch)
    # Voice 1: half note (dur 4), <forward> (dur 2), quarter note (dur 2)
    n1 = ET.SubElement(p1_m9, "note")
    p1 = ET.SubElement(n1, "pitch")
    ET.SubElement(p1, "step").text = "G"
    ET.SubElement(p1, "octave").text = "4"
    ET.SubElement(n1, "duration").text = "4"
    ET.SubElement(n1, "voice").text = "1"
    ET.SubElement(n1, "type").text = "half"
    f1 = ET.SubElement(p1_m9, "forward")
    ET.SubElement(f1, "duration").text = "2"
    ET.SubElement(f1, "voice").text = "1"
    n2 = ET.SubElement(p1_m9, "note")
    p2 = ET.SubElement(n2, "pitch")
    ET.SubElement(p2, "step").text = "A"
    ET.SubElement(p2, "octave").text = "4"
    ET.SubElement(n2, "duration").text = "2"
    ET.SubElement(n2, "voice").text = "1"
    ET.SubElement(n2, "type").text = "quarter"
    # Backup 8, then Voice 2 with voiceless <forward> (dur 4) + half note (dur 4)
    bkp = ET.SubElement(p1_m9, "backup")
    ET.SubElement(bkp, "duration").text = "8"
    f2 = ET.SubElement(p1_m9, "forward")
    ET.SubElement(f2, "duration").text = "4"
    n3 = ET.SubElement(p1_m9, "note")
    p3 = ET.SubElement(n3, "pitch")
    ET.SubElement(p3, "step").text = "E"
    ET.SubElement(p3, "octave").text = "4"
    ET.SubElement(n3, "duration").text = "4"
    ET.SubElement(n3, "voice").text = "2"
    ET.SubElement(n3, "type").text = "half"

    cued_fwd, fwd_meta = generate_cue_notes(serialize_musicxml(r_fwd), min_rest_bars=8, cue_bars=2, fit_octave=False)
    assert fwd_meta["cues_inserted_count"] == 2
    # Verify strict MusicXML 4.0 XSD on full score and zero validator errors on cued target parts P2 & P3
    doc_fwd = ET.fromstring(cued_fwd)
    assert schema.validate(doc_fwd), f"XSD failed (b03_multivoice_forward): {list(schema.error_log)[:5]}"
    val_fwd = validate_musicxml(cued_fwd)
    assert [i for i in val_fwd.issues if i.part_id in ("P2", "P3")] == [], val_fwd.issues
    cf_root = parse_musicxml(cued_fwd)
    p2_m9 = cf_root.find("./part[@id='P2']/measure[@number='9']")
    # Must have NO bare <forward> in cue voice and exact cue duration sum = 8 ticks (4 + 2 + 2 = 4q)!
    assert p2_m9.find("./forward") is None
    cue_notes = p2_m9.findall("./note[cue]")
    assert sum(int(n.findtext("duration")) for n in cue_notes) == 8
    assert [n.find("rest") is not None for n in cue_notes] == [False, True, False]


def test_codex_mx01_to_mx08_strict_xsd_regressions() -> None:
    """Regressions for every Codex finding MX01-MX08 with strict official MusicXML 4.0 XSD."""
    schema = _musicxml40_xsd()
    assert schema is not None

    def assert_xsd(xml_bytes: bytes, label: str) -> None:
        doc = ET.fromstring(xml_bytes)
        assert schema.validate(doc), f"XSD failed ({label}): {list(schema.error_log)[:5]}"

    # MX01: Fractional chromatic transposition (0.5) rejected explicitly instead of silent round()
    r_frac = parse_musicxml(_make_orchestra_cue_score())
    r_frac.find("./part[@id='P2']/measure[@number='1']/attributes/transpose/chromatic").text = "0.5"
    with pytest.raises(ValueError, match="Microtonal"):
        convert_score_pitch_mode(serialize_musicxml(r_frac), "concert")

    # MX03 + MX05 + MX04: Donor cue preserves microtonal alter=0.5 on zero transpose, strips XML id="..."
    # (no duplicate xs:ID in document!), and handles mid-measure <divisions> change cleanly!
    r_id = parse_musicxml(_make_orchestra_cue_score())
    p1_m9 = r_id.find("./part[@id='P1']/measure[@number='9']")
    # Give P2 same transposition (Concert C) so zero-transposition path runs on MX03
    p2_tr = r_id.find("./part[@id='P2']/measure[@number='1']/attributes/transpose")
    p2_tr.find("chromatic").text = "0"
    p2_tr.find("diatonic").text = "0"
    for ch in list(p1_m9):
        p1_m9.remove(ch)
    # Note 1 at divisions=2 (quarter = 2) with XML id="donor-n1" and microtonal alter=0.5
    n1 = ET.SubElement(p1_m9, "note", id="donor-n1")
    p1 = ET.SubElement(n1, "pitch")
    ET.SubElement(p1, "step").text = "C"
    ET.SubElement(p1, "alter").text = "0.5"
    ET.SubElement(p1, "octave").text = "5"
    ET.SubElement(n1, "duration").text = "2"
    ET.SubElement(n1, "voice").text = "1"
    ET.SubElement(n1, "type").text = "quarter"
    # Mid-measure divisions change 2 -> 4, then dotted-half note (dur 12 at div 4 = 3 quarters)
    mid_attr = ET.SubElement(p1_m9, "attributes")
    ET.SubElement(mid_attr, "divisions").text = "4"
    n2 = ET.SubElement(p1_m9, "note", id="donor-n2")
    p2 = ET.SubElement(n2, "pitch")
    ET.SubElement(p2, "step").text = "D"
    ET.SubElement(p2, "octave").text = "5"
    ET.SubElement(n2, "duration").text = "12"
    ET.SubElement(n2, "voice").text = "1"
    ET.SubElement(n2, "type").text = "half"
    ET.SubElement(n2, "dot")

    cued_mx, _ = generate_cue_notes(serialize_musicxml(r_id), min_rest_bars=8, cue_bars=2, fit_octave=False)
    assert_xsd(cued_mx, "mx03_mx04_mx05")
    cm_root = parse_musicxml(cued_mx)
    p2_cues = cm_root.findall("./part[@id='P2']/measure[@number='9']/note[cue]")
    assert len(p2_cues) == 2
    assert all("id" not in n.attrib for n in p2_cues)  # MX05: no duplicate XML IDs!
    assert p2_cues[0].findtext("pitch/alter") == "0.5"  # MX03: microtonal alter preserved!
    # MX04: exact normalized durations (quarter=1q, dotted-half=3q at target divisions=2 -> [2, 6] = 8 ticks = 4q!)
    assert [int(n.findtext("duration")) for n in p2_cues] == [2, 6]

    # MX06: Single staff-specific <transpose number="2"> on a 2-staff part rejected cleanly
    r_ms = parse_musicxml(_make_orchestra_cue_score())
    p2_attr1 = r_ms.find("./part[@id='P2']/measure[@number='1']/attributes")
    ET.SubElement(p2_attr1, "staves").text = "2"
    p2_attr1.find("transpose").set("number", "2")
    with pytest.raises(ValueError, match="staff-specific"):
        convert_score_pitch_mode(serialize_musicxml(r_ms), "concert")

    # MX07: Identical repeated <transpose> in bar 6 is allowed and updated consistently
    r_rep = parse_musicxml(_make_orchestra_cue_score())
    p2_m6 = r_rep.find("./part[@id='P2']/measure[@number='6']")
    a6 = ET.SubElement(p2_m6, "attributes")
    t6 = ET.SubElement(a6, "transpose")
    ET.SubElement(t6, "diatonic").text = "-1"
    ET.SubElement(t6, "chromatic").text = "-2"
    conc_rep, _ = convert_score_pitch_mode(serialize_musicxml(r_rep), "concert")
    assert_xsd(conc_rep, "mx07_repeated_concert")
    assert parse_musicxml(conc_rep).find("./part[@id='P2']/measure[@number='6']/attributes/for-part/part-transpose") is not None
    rt_rep, _ = convert_score_pitch_mode(conc_rep, "transposed")
    assert_xsd(rt_rep, "mx07_repeated_transposed")
    assert parse_musicxml(rt_rep).find("./part[@id='P2']/measure[@number='6']/attributes/transpose") is not None

    # MX08: <for-part><part-clef> restored into <clef> when converting concert -> transposed
    conc_clef, _ = convert_score_pitch_mode(_make_orchestra_cue_score(), "concert")
    rc = parse_musicxml(conc_clef)
    fp = rc.find("./part[@id='P3']/measure[@number='1']/attributes/for-part")
    pc = ET.Element("part-clef")
    ET.SubElement(pc, "sign").text = "F"
    ET.SubElement(pc, "line").text = "4"
    fp.insert(0, pc)
    assert_xsd(serialize_musicxml(rc), "mx08_input_concert_part_clef")
    tr_clef, _ = convert_score_pitch_mode(serialize_musicxml(rc), "transposed")
    assert_xsd(tr_clef, "mx08_restored_transposed_clef")
    p3_cl = parse_musicxml(tr_clef).find("./part[@id='P3']/measure[@number='1']/attributes/clef")
    assert (p3_cl.findtext("sign"), p3_cl.findtext("line")) == ("F", "4")

    # MX03 (alter=0.25) + MX04 (decimal divisions=2.0) + MX08 (zero-transpose <part-clef>) + MX09 (explicit chromatic=0 Clarinet)
    r_m25 = parse_musicxml(_make_orchestra_cue_score())
    r_m25.find("./part[@id='P1']/measure[@number='1']/attributes/divisions").text = "2.0"
    p1_m9_n = r_m25.find("./part[@id='P1']/measure[@number='9']/note/pitch")
    ET.SubElement(p1_m9_n, "alter").text = "0.25"
    p1_m9_n.insert(1, p1_m9_n.find("alter"))
    cued_m25, _ = generate_cue_notes(serialize_musicxml(r_m25), min_rest_bars=8, cue_bars=2, fit_octave=False)
    assert_xsd(cued_m25, "mx03_025_mx04_dec")
    assert parse_musicxml(cued_m25).findtext("./part[@id='P2']/measure[@number='9']/note[cue]/pitch/alter") == "0.25"

    # MX08 zero-transpose <for-part><part-clef> restored & <for-part> removed
    conc_zero, _ = convert_score_pitch_mode(_make_orchestra_cue_score(), "concert")
    rz = parse_musicxml(conc_zero)
    p1_a1 = rz.find("./part[@id='P1']/measure[@number='1']/attributes")
    fp0 = ET.SubElement(p1_a1, "for-part")
    pc0 = ET.SubElement(fp0, "part-clef")
    ET.SubElement(pc0, "sign").text = "C"
    ET.SubElement(pc0, "line").text = "3"
    pt0 = ET.SubElement(fp0, "part-transpose")
    ET.SubElement(pt0, "chromatic").text = "0"
    assert_xsd(serialize_musicxml(rz), "mx08_zero_input")
    tr_zero, _ = convert_score_pitch_mode(serialize_musicxml(rz), "transposed")
    assert_xsd(tr_zero, "mx08_zero_output")
    rz_out = parse_musicxml(tr_zero)
    assert rz_out.find("./part[@id='P1']/measure[@number='1']/attributes/for-part") is None
    assert rz_out.findtext("./part[@id='P1']/measure[@number='1']/attributes/clef/sign") == "C"

    # MX09: Explicit <transpose><chromatic>0</chromatic></transpose> on Clarinet in Bb stays unshifted across round-trip
    r_c0 = parse_musicxml(_make_orchestra_cue_score())
    p2_t0 = r_c0.find("./part[@id='P2']/measure[@number='1']/attributes/transpose")
    p2_t0.find("diatonic").text = "0"
    p2_t0.find("chromatic").text = "0"
    c_c0, _ = convert_score_pitch_mode(serialize_musicxml(r_c0), "concert")
    t_c0, _ = convert_score_pitch_mode(c_c0, "transposed")
    assert parse_musicxml(t_c0).findtext("./part[@id='P2']/measure[@number='11']/note/pitch/step") == "D"
