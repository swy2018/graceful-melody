"""Deep Hardening Regression Suite (GM01-GM13 verified):
1. Universal MusicXML 4.0 XSD hygiene across whole-score workflows + strict scoped subtree isolation
   on partial-part operations (never mutating unselected parts or empty-category no-ops).
2. Non-vacuous repair branch verification across bowing audit, enharmonic simplification,
   playability breath insertion, doubling prep cues, and multirest XSD changed-flag reporting.
3. Zero `music21` cold-start overhead in `generate_cue_notes` & `auto_prepare_orchestral_score`,
   verifying actual cue insertion + `uncued_entrances_count == 0`.
4. Pure-Python cue pitch transposition exactness: exhaustive 7,000+ pitch/interval grid (GM01),
   fixed-point XSD-legal microtone formatting + MIDI parity (GM04), contradictory single-semitone
   interval rejection (GM05), numeric alter comparison preserving cautionary accidentals (GM03),
   and C->C double-accidental simplification (B2).
5. Exact XPath 1.0 parity of single-pass `_measure_is_whole_rest_only` (incl. comment-split `<offset>`
   GM06) & `_count_measure_playable_notes`, plus order-flipping mid-measure `<divisions>` carry in
   `_part_written_to_sounding` (GM12).
6. Live Qt 6.10.2 offscreen 30-part interactive QML test loading the real `GracefulMelodyCentralHost.qml`
   (verifying 4-vs-30-part combo visibility, B1 model-replacement selection sync, popup height clamp
   & scrollability, `bowSelectStringsBtn` exact string/non-string classification, and `dvCdBtn`
   last-part disable guard) + C++ 120s timeout contract (GM08/GM13).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st
from lxml import etree

from symscore.editor import add_measure_marking, update_measure_notes
from symscore.ops import (
    _measure_is_whole_rest_only,
    convert_clef,
    merge_parts,
    serialize_musicxml,
    split_score,
    transpose_score,
)
from symscore.orchestra_librarian import apply_vide_cut, propagate_concertmaster_bowings
from symscore.orchestra_pro import (
    _count_measure_playable_notes,
    _measure_playable_notes,
    _part_written_to_sounding,
    _pitch_interval_from_semitones,
    _transpose_single_pitch_el,
    generate_cue_notes,
    strip_cue_notes,
)
from symscore.orchestra_v090 import (
    condense_wind_parts,
    explode_condensed_part,
    optimize_page_turns,
    substitute_transposing_instrument,
)
from symscore.orchestra_v092 import (
    condense_string_divisi,
    convert_part_clef,
    renumber_rehearsal_marks,
    split_string_divisi,
    sync_structural_marks,
)
from symscore.orchestra_v093 import standardize_orchestral_score_order
from symscore.orchestra_v094 import auto_prepare_orchestral_score
from symscore.orchestra_v095 import apply_orchestral_notation_hygiene
from symscore.orchestra_v096 import audit_string_bowings, simplify_orchestral_enharmonics
from symscore.orchestra_v097 import audit_orchestral_playability, backpropagate_part_to_score
from symscore.orchestra_v098 import apply_errata_fixes, audit_doubling_and_mutes
from symscore.orchestra_v099 import extract_orchestral_excerpt, optimize_multirest_layout

REPO_ROOT = Path(__file__).resolve().parents[1]


def _resolve_xsd_dir() -> Path:
    candidates: list[Path] = []
    env_dir = (os.environ.get("MUSICXML_XSD_DIR") or "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.extend(
        [
            REPO_ROOT / "src" / "symscore" / "schema",
            REPO_ROOT / "schema",
            REPO_ROOT.parent / "gm_v2_native" / "MuseScore" / "src" / "importexport" / "musicxml" / "schema",
        ]
    )
    for d in candidates:
        if (d / "musicxml.xsd").is_file():
            return d
    pytest.fail(
        "Official MusicXML 4.0 XSD (musicxml.xsd) not found in MUSICXML_XSD_DIR, repo/schema, or ../gm_v2_native! "
        "Refusing to silently skip strict XSD assertions (GM09)."
    )


def _load_xsd_schema() -> etree.XMLSchema:
    xsd_dir = _resolve_xsd_dir()
    xsd_path = xsd_dir / "musicxml.xsd"

    class _LocalRes(etree.Resolver):
        def resolve(self, url, pubid, context):
            cand = xsd_dir / Path(url).name
            if cand.exists():
                return self.resolve_filename(str(cand), context)
            return None

    parser = etree.XMLParser()
    parser.resolvers.add(_LocalRes())
    return etree.XMLSchema(etree.parse(str(xsd_path), parser))


def _resolve_qt_qmltestrunner() -> Path:
    import shutil

    candidates: list[Path] = []
    env_qt = (os.environ.get("QT_QMLTESTRUNNER") or "").strip()
    if env_qt:
        candidates.append(Path(env_qt))
    which_qt = shutil.which("qmltestrunner")
    if which_qt:
        candidates.append(Path(which_qt))
    candidates.append(
        REPO_ROOT.parent / "gm_v2_native" / "Qt" / "6.10.2" / "msvc2022_64" / "bin" / "qmltestrunner.exe"
    )
    for p in candidates:
        if p.is_file():
            return p
    pytest.fail(
        "Qt 6 qmltestrunner not found (set QT_QMLTESTRUNNER or ensure ../gm_v2_native/Qt/6.10.2 exists). "
        "Refusing to fall back to string-only QML checks (GM13)."
    )


def _legacy_quirky_orchestral_xml(*, dirty_both_parts: bool = False) -> bytes:
    """Two-part score carrying all 3 common legacy MuseScore 3 / OpenScore XSD quirks:
    1. `<accidental-mark cautionary="yes" editorial="no">sharp</accidental-mark>`
    2. Misordered `<direction>` (`<sound/>` before `<staff/>`)
    3. Empty `<figured-bass><duration>4</duration></figured-bass>` lacking `<figure/>`
    """
    bars_p1 = []
    bars_p2 = []
    for n in range(1, 15):
        attr1 = (
            "<attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
            "<time><beats>4</beats><beat-type>4</beat-type></time>"
            "<clef><sign>G</sign><line>2</line></clef></attributes>"
            if n == 1
            else ""
        )
        quirk_dir = (
            "<direction><direction-type><words>dolce</words></direction-type><sound dynamics='70'/><staff>1</staff></direction>"
            if n == 1
            else ""
        )
        quirk_fb = "<figured-bass><duration>4</duration></figured-bass>" if n == 2 else ""
        note_p1 = (
            "<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>"
            "<notations><ornaments><trill-mark/><accidental-mark cautionary='yes' editorial='no'>sharp</accidental-mark></ornaments></notations></note>"
            if n == 1
            else "<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>"
        )
        bars_p1.append(f"<measure number='{n}'>{attr1}{quirk_dir}{quirk_fb}{note_p1}</measure>")

        p2_dir = quirk_dir if dirty_both_parts else ""
        p2_fb = quirk_fb if dirty_both_parts else ""
        if n <= 12:
            note_p2 = "<note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note>"
        else:
            orn = (
                "<notations><ornaments><trill-mark/><accidental-mark cautionary='yes' editorial='no'>sharp</accidental-mark></ornaments></notations>"
                if dirty_both_parts and n == 13
                else ""
            )
            note_p2 = f"<note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>{orn}</note>"
        bars_p2.append(f"<measure number='{n}'>{attr1}{p2_dir}{p2_fb}{note_p2}</measure>")

    return (
        "<?xml version='1.0' encoding='UTF-8'?>"
        "<score-partwise version='4.0'>"
        "<part-list>"
        "<score-part id='P1'><part-name>Flute 1</part-name></score-part>"
        "<score-part id='P2'><part-name>Flute 2</part-name></score-part>"
        "</part-list>"
        f"<part id='P1'>{''.join(bars_p1)}</part>"
        f"<part id='P2'>{''.join(bars_p2)}</part>"
        "</score-partwise>"
    ).encode("utf-8")


def _inject_quirk(xml_b: bytes, *, part_id: str | None = None) -> bytes:
    rt = etree.fromstring(xml_b)
    parts = [p for p in rt.findall("./part") if part_id is None or p.get("id") == part_id]
    for p in parts:
        m1 = p.find("./measure")
        if m1 is not None:
            d = etree.Element("direction")
            dt = etree.SubElement(d, "direction-type")
            etree.SubElement(dt, "words").text = "dolce"
            etree.SubElement(d, "sound", dynamics="70")
            etree.SubElement(d, "staff").text = "1"
            m1.insert(0, d)
            fb = etree.Element("figured-bass")
            etree.SubElement(fb, "duration").text = "4"
            m1.append(fb)
    return etree.tostring(rt, encoding="utf-8", xml_declaration=True)


def _assert_part_xsd_quirks_clean(part_el: etree._Element, label: str) -> None:
    assert part_el.findall(".//accidental-mark[@cautionary]") == [], f"{label} kept illegal cautionary"
    assert part_el.findall(".//accidental-mark[@editorial]") == [], f"{label} kept illegal editorial"
    assert part_el.findall(".//figured-bass") == [], f"{label} kept empty figured-bass"
    for d in part_el.findall(".//direction"):
        tags = [c.tag for c in d if isinstance(c.tag, str)]
        if "staff" in tags and "sound" in tags:
            assert tags.index("staff") < tags.index("sound"), f"{label} misordered <direction>"


def _assert_part_quirks_untouched(part_el: etree._Element, label: str) -> None:
    assert len(part_el.findall(".//accidental-mark[@cautionary='yes']")) >= 1, f"{label} mutated unselected accidental-mark"
    assert len(part_el.findall(".//figured-bass")) >= 1, f"{label} deleted unselected figured-bass"
    d = part_el.find("./measure/direction")
    assert d is not None
    tags = [c.tag for c in d if isinstance(c.tag, str)]
    assert tags.index("sound") < tags.index("staff"), f"{label} reordered unselected <direction>"


def test_universal_strict_xsd_and_non_vacuous_repair_branches(tmp_path: Path) -> None:
    schema = _load_xsd_schema()
    raw = _legacy_quirky_orchestral_xml()
    # Non-vacuous: fixture MUST fail strict MusicXML 4.0 XSD before transformation
    assert not schema.validate(etree.fromstring(raw))

    # Whole-score workflows (must output strictly valid MusicXML 4.0 XSD)
    c_xml, c_meta = condense_wind_parts(raw, "P1", "P2")
    e_xml, _ = explode_condensed_part(_inject_quirk(c_xml), c_meta.get("kept_part_id") or "P1")
    sd_xml, sd_meta = split_string_divisi(raw, part_id="P1")
    sd_dirty = _inject_quirk(_inject_quirk(sd_xml, part_id=sd_meta.get("upper_part_id") or "P1"), part_id=sd_meta["lower_part_id"])
    cd_xml, _ = condense_string_divisi(
        sd_dirty,
        upper_part_id=sd_meta.get("upper_part_id") or "P1",
        lower_part_id=sd_meta["lower_part_id"],
    )
    sp_res = split_score(raw, tmp_path / "parts")
    dirty_parts: list[Path] = []
    for idx_sp, r in enumerate(sp_res):
        dp = tmp_path / f"dirty_part_{idx_sp}.musicxml"
        dp.write_bytes(_inject_quirk(r.output_path.read_bytes()))
        dirty_parts.append(dp)
    mg_xml, _ = merge_parts(dirty_parts)
    ap_xml, ap_meta = auto_prepare_orchestral_score(raw, paper_preset="b4")
    assert "sanitize_musicxml40_xsd" in ap_meta["steps_applied"]
    assert "generate_cues" in ap_meta["steps_applied"]

    # GM10: Dedicated fixtures that genuinely trigger each repair branch!
    # 1) String bowing audit: Violin I pizz. followed by <down-bow/> without arco -> arco_auto_inserted >= 1
    bow_raw = _inject_quirk(
        (
            "<?xml version='1.0' encoding='UTF-8'?><score-partwise version='4.0'>"
            "<part-list><score-part id='P1'><part-name>Violin I</part-name></score-part></part-list>"
            "<part id='P1'>"
            "<measure number='1'><attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
            "<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>"
            "<direction placement='above'><direction-type><words>pizz.</words></direction-type></direction>"
            "<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>"
            "</measure>"
            "<measure number='2'>"
            "<note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>"
            "<notations><technical><down-bow/></technical></notations></note>"
            "</measure></part></score-partwise>"
        ).encode("utf-8")
    )
    bow_xml, bow_rep = audit_string_bowings(bow_raw, auto_fix_dangling_arco=True)
    assert bow_rep["string_parts_audited"] >= 1, bow_rep
    assert bow_rep["arco_auto_inserted"] >= 1, bow_rep

    # 2) Enharmonic simplification: 7# (C# major) + F##4 -> keys_simplified >= 1 and notes_respelled >= 1
    enh_raw = _inject_quirk(
        (
            "<?xml version='1.0' encoding='UTF-8'?><score-partwise version='4.0'>"
            "<part-list><score-part id='P1'><part-name>Violin I</part-name></score-part></part-list>"
            "<part id='P1'><measure number='1'>"
            "<attributes><divisions>1</divisions><key><fifths>7</fifths></key>"
            "<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>"
            "<note><pitch><step>F</step><alter>2</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>"
            "<accidental>double-sharp</accidental></note>"
            "</measure></part></score-partwise>"
        ).encode("utf-8")
    )
    enh_xml, enh_rep = simplify_orchestral_enharmonics(enh_raw)
    assert enh_rep["keys_simplified"] >= 1, enh_rep
    assert enh_rep["notes_respelled"] >= 1, enh_rep

    # 3) Playability breath insertion: 14 uninterrupted bars on Flute 1 -> breaths_inserted >= 1
    play_xml, play_rep = audit_orchestral_playability(raw, auto_insert_breaths=True)
    assert play_rep["breaths_inserted"] >= 1, play_rep

    # 4) Doubling prep cues: Flute plays bar 1, rests bars 2-4, switches "to Piccolo" in bar 5 -> prep_cues_inserted >= 1
    dbl_raw = _inject_quirk(
        (
            "<?xml version='1.0' encoding='UTF-8'?><score-partwise version='4.0'>"
            "<part-list><score-part id='P1'><part-name>Flute 1</part-name></score-part></part-list>"
            "<part id='P1'>"
            "<measure number='1'><attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
            "<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>"
            "<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>"
            "<measure number='2'><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>"
            "<measure number='3'><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>"
            "<measure number='4'><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>"
            "<measure number='5'><direction placement='above'><direction-type><words>to Piccolo</words></direction-type></direction>"
            "<note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>"
            "</part></score-partwise>"
        ).encode("utf-8")
    )
    dbl_xml, dbl_rep = audit_doubling_and_mutes(dbl_raw, auto_insert_prep_cues=True)
    assert dbl_rep["prep_cues_inserted"] >= 1, dbl_rep

    outputs: dict[str, bytes] = {
        "condense_wind": c_xml,
        "explode_wind": e_xml,
        "condense_divisi": cd_xml,
        "rehearsal_renum": renumber_rehearsal_marks(raw, style="letters_skip_i", interval_bars=4)[0],
        "vide_mark": apply_vide_cut(raw, start_bar=3, end_bar=6, mode="mark")[0],
        "vide_excise": apply_vide_cut(raw, start_bar=3, end_bar=6, mode="excise")[0],
        "excerpt": extract_orchestral_excerpt(raw, start_bar=1, end_bar=6, part_ids=["P1", "P2"])[0],
        "transpose_all": transpose_score(raw, "+2"),
        "split_part0": sp_res[0].output_path.read_bytes(),
        "merge": mg_xml,
        "cues_all": generate_cue_notes(raw, min_rest_bars=8, cue_bars=2)[0],
        "page_turns": optimize_page_turns(raw, preset="b4")[0],
        "score_order": standardize_orchestral_score_order(raw)[0],
        "sync_structural": sync_structural_marks(raw)[0],
        "auto_prepare": ap_xml,
        "bowing_audit": bow_xml,
        "simplify_enharmonics": enh_xml,
        "playability_breaths": play_xml,
        "doubling_prep_cues": dbl_xml,
        "multirest_layout": optimize_multirest_layout(raw)[0],
    }

    for name, xml_bytes in outputs.items():
        doc = etree.fromstring(xml_bytes)
        _assert_part_xsd_quirks_clean(doc, name)
        assert schema.validate(doc), f"{name} XSD failed: {schema.error_log.last_error}"


def test_gm02_scoped_partial_part_ops_never_mutate_unselected_parts() -> None:
    """GM02: Partial-part operations sanitize ONLY selected subtrees and leave unselected P1 untouched."""
    dirty_both = _legacy_quirky_orchestral_xml(dirty_both_parts=True)

    # Single-part XML for backpropagate & errata (carrying dirty quirks in both P1 & P2 for multi-part test)
    p2_only = split_score(dirty_both, Path(os.environ.get("TEMP", ".")) / "_gm02_unused_check") if False else None
    del p2_only

    scoped_cases: list[tuple[str, bytes, bool]] = [
        ("convert_clef_P2", convert_clef(dirty_both, "bass", target_parts=["P2"])[0], True),
        ("transpose_P2", transpose_score(dirty_both, "+2", target_parts=["P2"]), True),
        ("generate_cues_P2", generate_cue_notes(dirty_both, min_rest_bars=8, cue_bars=2, target_parts=["P2"])[0], True),
        ("strip_cues_P2", strip_cue_notes(dirty_both, target_parts=["P2"])[0], True),
        ("convert_part_clef_P2", convert_part_clef(dirty_both, part_id="P2", target_clef="bass")[0], True),
        ("substitute_P2", substitute_transposing_instrument(dirty_both, "P2", "clarinet_a")[0], True),
        ("propagate_bowings_P2", propagate_concertmaster_bowings(dirty_both, source_part_id="P1", target_part_ids=["P2"])[0], True),
        ("simplify_enharmonics_P2", simplify_orchestral_enharmonics(dirty_both, part_ids=["P2"])[0], True),
        ("backpropagate_P2", backpropagate_part_to_score(dirty_both, dirty_both, target_part_id="P2")[0], True),
        ("notation_hygiene_P2", apply_orchestral_notation_hygiene(dirty_both, part_ids=["P2"])[0], True),
        ("editor_marking_P2", add_measure_marking(dirty_both, "P2", "13", dynamic="f"), True),
        ("editor_update_P2", update_measure_notes(dirty_both, "P2", "13", [{"step": "F", "octave": 4, "type": "whole", "voice": "1"}]), True),
        # Empty categories in apply_errata_fixes is a strict no-op: neither P1 nor P2 may be silently altered!
        ("apply_errata_empty_cats", apply_errata_fixes(dirty_both, dirty_both, target_part_id="P2", categories=[])[0], False),
    ]

    for name, out_xml, p2_should_be_sanitized in scoped_cases:
        doc = etree.fromstring(out_xml)
        p1 = doc.find("./part[@id='P1']")
        p2 = doc.find("./part[@id='P2']")
        assert p1 is not None and p2 is not None, name
        _assert_part_quirks_untouched(p1, f"{name}:P1")
        if p2_should_be_sanitized:
            _assert_part_xsd_quirks_clean(p2, f"{name}:P2")
        else:
            _assert_part_quirks_untouched(p2, f"{name}:P2")


def test_gm07_multirest_changed_flag_reflects_xsd_sanitization() -> None:
    """GM07: When no multirest spans change, XSD sanitization must still flip changed=True so controller applies it."""
    schema = _load_xsd_schema()
    clean_1bar = (
        "<?xml version='1.0' encoding='UTF-8'?><score-partwise version='4.0'>"
        "<part-list><score-part id='P1'><part-name>Flute</part-name></score-part></part-list>"
        "<part id='P1'><measure number='1'>"
        "<attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
        "<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>"
        "<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>"
        "</measure></part></score-partwise>"
    ).encode("utf-8")
    clean_out, clean_rep = optimize_multirest_layout(clean_1bar)
    assert clean_rep["changed"] is False
    assert clean_rep["xsd_quirks_sanitized"] == 0
    assert schema.validate(etree.fromstring(clean_out))

    dirty_1bar = _inject_quirk(clean_1bar)
    assert not schema.validate(etree.fromstring(dirty_1bar))
    dirty_out, dirty_rep = optimize_multirest_layout(dirty_1bar)
    assert dirty_rep["xsd_quirks_sanitized"] >= 2
    assert dirty_rep["changed"] is True
    assert schema.validate(etree.fromstring(dirty_out))


def test_cue_notes_and_auto_prepare_do_not_import_music21() -> None:
    """Guard against re-introducing the 11.7s cold-start `import music21` stall + non-vacuous cue assertions (GM11)."""
    script = (
        "import sys\n"
        "from lxml import etree\n"
        "from tests.test_v100_hardening_xsd_perf_suite import _legacy_quirky_orchestral_xml\n"
        "from symscore.orchestra_pro import generate_cue_notes\n"
        "from symscore.orchestra_v094 import auto_prepare_orchestral_score\n"
        "raw = _legacy_quirky_orchestral_xml()\n"
        "_, cm = generate_cue_notes(raw, min_rest_bars=8, cue_bars=2)\n"
        "assert cm['cues_inserted_count'] >= 1, cm\n"
        "ap_xml, am = auto_prepare_orchestral_score(raw, paper_preset='b4')\n"
        "assert 'generate_cues' in am['steps_applied'], am\n"
        "assert am['after_score'] >= 90, am\n"
        "assert am['readiness_after']['uncued_entrances_count'] == 0, am['readiness_after']\n"
        "ap_doc = etree.fromstring(ap_xml)\n"
        "p2_cues = ap_doc.xpath(\"//part[@id='P2']//note[cue and pitch]\")\n"
        "assert len(p2_cues) >= 2, f'Expected actual cue notes in P2, got {len(p2_cues)}'\n"
        "assert 'music21' not in sys.modules, 'music21 was unexpectedly imported!'\n"
        "print('NO_MUSIC21_OK')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "NO_MUSIC21_OK" in proc.stdout


_ORCH_INTERVALS = [
    (0, 0), (-2, -1), (-3, -2), (-5, -3), (-7, -4), (-9, -5), (-12, -7),
    (2, 1), (3, 2), (5, 3), (7, 4), (12, 7),
    (-2, None), (-3, None), (-7, None), (2, None), (6, None), (-6, None),
]


def test_gm01_gm04_gm05_exhaustive_cue_transpose_and_xsd_microtones() -> None:
    """Deterministic exhaustive check across all 9,800 pitch/interval cases (GM01),
    fixed-point XSD-legal microtones (GM04), and contradictory 1-semitone intervals (GM05)."""
    schema = _load_xsd_schema()
    step_pc = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}

    # GM01: Explicit 6 boundary cases + full exhaustive grid across all 7*7*10*22 = 10,780 inputs!
    all_ivs = _ORCH_INTERVALS + [(-12, -1), (5, -2), (1, -1), (-1, 1)]
    for step in ("C", "D", "E", "F", "G", "A", "B"):
        for alter in (-2.0, -1.0, 0.0, 1.0, 2.0, 0.25, -0.5):
            for octave in range(0, 10):
                for chrom, diat in all_ivs:
                    p_el = etree.Element("pitch")
                    etree.SubElement(p_el, "step").text = step
                    if abs(alter) > 1e-9:
                        etree.SubElement(p_el, "alter").text = f"{alter:f}".rstrip("0").rstrip(".")
                    etree.SubElement(p_el, "octave").text = str(octave)

                    orig_exact = (octave + 1) * 12 + step_pc[step] + alter
                    iv = _pitch_interval_from_semitones(chrom, diat)
                    ret_midi = _transpose_single_pitch_el(p_el, iv)

                    new_step = p_el.findtext("step")
                    new_oct = int(p_el.findtext("octave") or "0")
                    new_alt_txt = p_el.findtext("alter") or "0"
                    assert "e" not in new_alt_txt.lower(), f"Scientific notation leaked: {new_alt_txt}"
                    new_alt = float(new_alt_txt)
                    assert 0 <= new_oct <= 9
                    new_exact = (new_oct + 1) * 12 + step_pc[new_step] + new_alt
                    assert ret_midi == int(round(new_exact))
                    expected = orig_exact + chrom
                    if 12 <= expected <= 131:
                        assert abs(new_exact - expected) < 1e-5, (
                            f"GM01 octave/pitch drift: {step}{alter:+g}@{octave} + ({chrom},{diat}) -> "
                            f"{new_step}{new_alt:+g}@{new_oct} ({new_exact} != {expected})"
                        )
                    if abs(alter - round(alter)) < 1e-6:
                        assert abs(new_alt) < 2.0
                    assert abs(new_alt) <= 1.5 + 1e-6, f"GM05 alter too large: {new_alt}"

    # GM04: Tiny microtone (0.00001 -> "0.00001", never "1e-05") & boundary 1.499999 (never rounded to 1.5!)
    for raw_alt, expected_txt in (("0.00001", "0.00001"), ("1.499999", "1.499999")):
        doc = etree.fromstring(
            (
                "<?xml version='1.0' encoding='UTF-8'?><score-partwise version='4.0'>"
                "<part-list><score-part id='P1'><part-name>Violin</part-name></score-part></part-list>"
                "<part id='P1'><measure number='1'>"
                "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
                "<clef><sign>G</sign><line>2</line></clef></attributes>"
                f"<note><pitch><step>C</step><alter>{raw_alt}</alter><octave>4</octave></pitch>"
                "<duration>4</duration><voice>1</voice><type>whole</type></note>"
                "</measure></part></score-partwise>"
            ).encode("utf-8")
        )
        p_el = doc.find(".//pitch")
        ret_midi = _transpose_single_pitch_el(p_el, _pitch_interval_from_semitones(0, 0))
        written_txt = p_el.findtext("alter")
        assert written_txt == expected_txt, f"Expected {expected_txt}, got {written_txt}"
        assert ret_midi == int(round(60 + float(written_txt)))
        assert schema.validate(doc), f"GM04 XSD rejected alter={written_txt}: {schema.error_log.last_error}"


@settings(max_examples=100, deadline=None)
@given(
    step=st.sampled_from(["C", "D", "E", "F", "G", "A", "B"]),
    alter=st.sampled_from([-2.0, -1.0, 0.0, 1.0, 2.0, 0.25, -0.5, 0.00001, 1.499999]),
    octave=st.integers(min_value=0, max_value=9),
    iv_pair=st.sampled_from(_ORCH_INTERVALS + [(-12, -1), (5, -2), (1, -1), (-1, 1)]),
)
def test_pure_python_cue_transpose_exact_midi_and_microtone_invariance(
    step: str, alter: float, octave: int, iv_pair: tuple[int, int | None]
) -> None:
    chrom, diat = iv_pair
    step_pc = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    p_el = etree.Element("pitch")
    etree.SubElement(p_el, "step").text = step
    if abs(alter) > 1e-9:
        etree.SubElement(p_el, "alter").text = f"{alter:.6f}".rstrip("0").rstrip(".")
    etree.SubElement(p_el, "octave").text = str(octave)

    orig_exact = (octave + 1) * 12 + step_pc[step] + alter
    iv = _pitch_interval_from_semitones(chrom, diat)
    ret_midi = _transpose_single_pitch_el(p_el, iv)

    new_step = p_el.findtext("step")
    new_oct = int(p_el.findtext("octave") or "0")
    new_alt_txt = p_el.findtext("alter") or "0"
    assert "e" not in new_alt_txt.lower()
    new_alt = float(new_alt_txt)
    assert 0 <= new_oct <= 9
    new_exact = (new_oct + 1) * 12 + step_pc[new_step] + new_alt
    assert ret_midi == int(round(new_exact))
    expected = orig_exact + chrom
    if 12 <= expected <= 131:
        assert abs(new_exact - expected) < 1e-5
    if abs(alter - round(alter)) < 1e-6:
        assert abs(new_alt) < 2.0
    assert abs(new_alt) <= 1.5 + 1e-6


def test_b2_gm03_cue_double_accidental_strip_and_cautionary_preservation() -> None:
    """B2: C->C cue on F##4 simplifies to G4 AND strips stale <accidental>.
    GM03: C->C cue with <alter>1.0</alter> or <alter>0</alter> MUST preserve valid cautionary <accidental>!"""
    def _build_cue_xml(bar7_note: str, bar8_note: str) -> bytes:
        bars_p1 = [
            "<measure number='1'><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
            "<clef><sign>G</sign><line>2</line></clef></attributes>"
            "<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>"
        ]
        bars_p2 = [
            "<measure number='1'><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
            "<clef><sign>G</sign><line>2</line></clef></attributes>"
            "<note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>"
        ]
        for n in range(2, 11):
            if n == 7:
                n1 = bar7_note
            elif n == 8:
                n1 = bar8_note
            else:
                n1 = "<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>"
            bars_p1.append(f"<measure number='{n}'>{n1}</measure>")
            if n <= 8:
                bars_p2.append(
                    f"<measure number='{n}'><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure>"
                )
            else:
                bars_p2.append(
                    f"<measure number='{n}'><note><pitch><step>C</step><octave>5</octave></pitch>"
                    "<duration>4</duration><voice>1</voice><type>whole</type></note></measure>"
                )
        return (
            "<?xml version='1.0' encoding='UTF-8'?><score-partwise version='4.0'>"
            "<part-list><score-part id='P1'><part-name>Flute</part-name></score-part>"
            "<score-part id='P2'><part-name>Violin</part-name></score-part></part-list>"
            f"<part id='P1'>{''.join(bars_p1)}</part><part id='P2'>{''.join(bars_p2)}</part></score-partwise>"
        ).encode("utf-8")

    # B2: F##4 -> G4 strips double-sharp accidental
    xml_b2 = _build_cue_xml(
        "<note><pitch><step>F</step><alter>2</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><accidental>double-sharp</accidental></note>",
        "<note><pitch><step>F</step><alter>2</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><accidental>double-sharp</accidental></note>",
    )
    cued_b2, meta_b2 = generate_cue_notes(xml_b2, min_rest_bars=8, cue_bars=2)
    assert meta_b2["cues_inserted_count"] == 1
    doc_b2 = etree.fromstring(cued_b2)
    cue_notes_b2 = [n for n in doc_b2.findall("./part[@id='P2']/measure/note") if n.find("cue") is not None and n.find("pitch") is not None]
    assert len(cue_notes_b2) == 2
    for cn in cue_notes_b2:
        assert cn.findtext("pitch/step") == "G"
        assert cn.find("pitch/alter") is None
        assert cn.find("accidental") is None

    # GM03: alter=1.0 -> normalized "1", and alter=0 -> omitted: cautionary <accidental> MUST survive!
    xml_gm03 = _build_cue_xml(
        "<note><pitch><step>F</step><alter>1.0</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><accidental cautionary='yes'>sharp</accidental></note>",
        "<note><pitch><step>G</step><alter>0</alter><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><accidental cautionary='yes'>natural</accidental></note>",
    )
    cued_gm03, meta_gm03 = generate_cue_notes(xml_gm03, min_rest_bars=8, cue_bars=2)
    assert meta_gm03["cues_inserted_count"] == 1
    doc_gm03 = etree.fromstring(cued_gm03)
    cue_notes_gm03 = [n for n in doc_gm03.findall("./part[@id='P2']/measure/note") if n.find("cue") is not None and n.find("pitch") is not None]
    assert len(cue_notes_gm03) == 2
    assert cue_notes_gm03[0].findtext("pitch/alter") == "1"
    assert cue_notes_gm03[0].findtext("accidental") == "sharp"
    assert cue_notes_gm03[0].find("accidental").get("cautionary") == "yes"
    assert cue_notes_gm03[1].find("pitch/alter") is None
    assert cue_notes_gm03[1].findtext("accidental") == "natural"
    assert cue_notes_gm03[1].find("accidental").get("cautionary") == "yes"


def test_single_pass_whole_rest_gm06_and_gm12_divisions_carry() -> None:
    def _bar(inner: str) -> etree._Element:
        return etree.fromstring(f"<measure number='1'>{inner}</measure>")

    rest = "<note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note>"
    assert _measure_is_whole_rest_only(_bar(rest)) is True
    assert _measure_is_whole_rest_only(_bar("")) is False
    # Zero offset is allowed; non-zero, non-numeric, and comment-split non-zero (GM06) MUST block folding!
    assert _measure_is_whole_rest_only(_bar(f"<direction><direction-type><words>p</words></direction-type><offset>0</offset></direction>{rest}")) is True
    assert _measure_is_whole_rest_only(_bar(f"<direction><direction-type><words>p</words></direction-type><offset><!--c-->0</offset></direction>{rest}")) is True
    assert _measure_is_whole_rest_only(_bar(f"<direction><direction-type><words>p</words></direction-type><offset>0<!--x-->.5</offset></direction>{rest}")) is False
    assert _measure_is_whole_rest_only(_bar(f"<direction><direction-type><words>p</words></direction-type><offset>2</offset></direction>{rest}")) is False
    assert _measure_is_whole_rest_only(_bar(f"<direction><direction-type><words>p</words></direction-type><offset>abc</offset></direction>{rest}")) is False
    # Barline fermata, note fermata, harmony, figured-bass, slash repeat, cue, lyric MUST block folding!
    assert _measure_is_whole_rest_only(_bar(f"{rest}<barline><fermata/></barline>")) is False
    assert _measure_is_whole_rest_only(_bar("<note><rest/><duration>4</duration><notations><fermata/></notations></note>")) is False
    assert _measure_is_whole_rest_only(_bar(f"<harmony/>{rest}")) is False
    assert _measure_is_whole_rest_only(_bar(f"<figured-bass><figure/></figured-bass>{rest}")) is False
    assert _measure_is_whole_rest_only(_bar(f"<attributes><measure-style><slash type='start'/></measure-style></attributes>{rest}")) is False
    assert _measure_is_whole_rest_only(_bar("<note><cue/><rest/><duration>4</duration></note>")) is False
    assert _measure_is_whole_rest_only(_bar("<note><rest/><duration>4</duration><lyric><text>la</text></lyric></note>")) is False

    # _count_measure_playable_notes parity with _measure_playable_notes
    mixed = _bar(
        "<note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><staff>1</staff></note>"
        "<note><grace/><pitch><step>D</step><octave>4</octave></pitch><staff>1</staff></note>"
        "<note><cue/><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><staff>1</staff></note>"
        "<note><pitch><step>F</step><octave>3</octave></pitch><duration>2</duration><staff>2</staff></note>"
        "<note><rest/><duration>2</duration><staff>1</staff></note>"
    )
    assert _count_measure_playable_notes(mixed) == 1
    assert _count_measure_playable_notes(mixed) == len(_measure_playable_notes(mixed))

    # GM12: Order-flipping cross-measure <divisions> carry test!
    # m.1 sets divisions=4 (no mid-measure transpose -> hits fast path!).
    # m.2 inherits cur_div=4:
    #   note1(dur=8) -> t1 = 8/4 = 2.0 quarters -> tr1 (-3, -2) at t1=2.0
    #   backup(dur=8) -> t = 0.0
    #   mid-measure <divisions>1</divisions> -> note2(dur=4) -> t2 = 4/1 = 4.0 -> tr2 (-7, -4) at t2=4.0!
    # If fast-path cur_div carry were broken (cur_div=1), t1 would be 8.0 > t2=4.0 and m.3 would wrongly get tr1!
    part = etree.fromstring(
        "<part id='P1'>"
        "<measure number='1'>"
        "<attributes><divisions>4</divisions><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>"
        "<note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration></note>"
        "</measure>"
        "<measure number='2'>"
        "<note><pitch><step>C</step><octave>4</octave></pitch><duration>8</duration></note>"
        "<attributes><transpose><diatonic>-2</diatonic><chromatic>-3</chromatic></transpose></attributes>"
        "<backup><duration>8</duration></backup>"
        "<attributes><divisions>1</divisions></attributes>"
        "<note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration></note>"
        "<attributes><transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose></attributes>"
        "</measure>"
        "<measure number='3'>"
        "<note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration></note>"
        "</measure>"
        "</part>"
    )
    trs = _part_written_to_sounding(part, None, False)
    assert trs[0] == (-2, -1, 0)
    assert trs[1] == (-2, -1, 0)
    assert trs[2] == (-7, -4, 0)


def test_gm08_gm13_live_qt6_offscreen_30part_qml_and_cpp_timeout(tmp_path: Path) -> None:
    """GM08/GM13: Live Qt 6.10.2 offscreen test instantiating the ACTUAL `GracefulMelodyCentralHost.qml`
    with 4 parts vs 30 real symphony parts (incl. Geige, String Bass, Vlns., Db., Contrabass Recorder,
    Contrabassoon, Violoncello piccolo) + C++ 120s sidecar timeout contract."""
    runner = _resolve_qt_qmltestrunner()
    qml_src = REPO_ROOT / "native_studio" / "qml" / "GracefulMelodyCentralHost.qml"
    cpp_src = "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((REPO_ROOT / "native_studio" / "cpp").glob("gracefulmelodycontroller*.cpp"))
    )

    # C++ 120s timeout contract
    idx_post = cpp_src.index("void GracefulMelodyController::postScoreTransformInPlace(")
    assert "req.setTransferTimeout(120000);" in cpp_src[idx_post : idx_post + 3500]

    # Build minimal stub modules for Muse.Ui / Muse.UiComponents / MuseScore.AppShell / MuseScore.NotationScene
    stubs = tmp_path / "qml_stubs"
    for mod in ("Muse/Ui", "Muse/UiComponents", "MuseScore/AppShell", "MuseScore/NotationScene"):
        (stubs / mod).mkdir(parents=True, exist_ok=True)
    (stubs / "Muse/Ui/qmldir").write_text("module Muse.Ui\nMuseUiStub 1.0 MuseUiStub.qml\n", encoding="utf-8")
    (stubs / "Muse/Ui/MuseUiStub.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
    (stubs / "Muse/UiComponents/qmldir").write_text(
        "module Muse.UiComponents\nMuseUiCompStub 1.0 MuseUiCompStub.qml\n", encoding="utf-8"
    )
    (stubs / "Muse/UiComponents/MuseUiCompStub.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
    (stubs / "MuseScore/NotationScene/qmldir").write_text(
        "module MuseScore.NotationScene\nNotationView 1.0 NotationView.qml\nUndoHistoryPanel 1.0 UndoHistoryPanel.qml\n",
        encoding="utf-8",
    )
    (stubs / "MuseScore/NotationScene/NotationView.qml").write_text(
        """import QtQuick
Item {
    property string name: ""
    property bool isNavigatorVisible: false
    property bool isBraillePanelVisible: false
    property bool isMainView: false
    property Item paintView: pv
    property var defaultNavigationControl: null
    Item { id: pv; anchors.fill: parent; signal viewportChanged() }
}
""",
        encoding="utf-8",
    )
    (stubs / "MuseScore/NotationScene/UndoHistoryPanel.qml").write_text(
        "import QtQuick\nItem {}\n", encoding="utf-8"
    )
    (stubs / "MuseScore/AppShell/qmldir").write_text(
        "module MuseScore.AppShell\nGracefulMelodyController 1.0 GracefulMelodyController.qml\nUndoHistoryPanel 1.0 UndoHistoryPanel.qml\n",
        encoding="utf-8",
    )
    (stubs / "MuseScore/AppShell/UndoHistoryPanel.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")

    # Stub GracefulMelodyController exposing every property/method bound by GracefulMelodyCentralHost.qml
    (stubs / "MuseScore/AppShell/GracefulMelodyController.qml").write_text(
        """import QtQuick
QtObject {
    id: ctrl
    signal shellStateChanged()
    signal jianpuGenerated(string txt)
    signal scoreReplaced()
    signal scoreStateChanged()
    signal scanCheckLocated(real x, real y, real width, real height)
    signal extensionsStateChanged()
    signal sidecarStateChanged()
    property int activeMode: 0
    property bool hasScore: true
    property bool isZhLang: true
    property bool isDarkMode: false
    property bool isConcertPitch: false
    property bool isNoteInput: false
    property bool sidecarBusy: false
    property string sidecarError: ""
    property string sidecarMessage: ""
    property string statusBanner: ""
    property string scoreTitle: "Mahler Symphony No. 5"
    property int measureCount: 120
    property int originalBars: 120
    property string currentMeasureLabel: "m.1"
    property string selectionRangeLabel: ""
    property bool canUndo: false
    property bool canRedo: false
    property bool nativeCanUndo: false
    property bool nativeCanRedo: false
    property bool preferSaveAsCopy: false
    property bool showAboutModal: false
    property bool showExtensionsModal: false
    property bool showHistoryTab: false
    property bool showOmrCompare: false
    property bool showOnboardingModal: false
    property bool hasCrashRecovery: false
    property string crashRecoveryTitle: ""
    property bool externalOmrReady: true
    property bool rustValidating: false
    property bool validationPassed: true
    property string validationSummary: "OK"
    property var validationIssues: []
    property int lastEditLatencyMs: 2
    property int rehearsalLayerCount: 0
    property var rehearsalMarks: []
    property var customSymbols: []
    property var theoryTerms: []
    property var partsList: []
    property var splitPartItems: []
    property string splitPartsDir: ""
    property string jianpuText: ""
    property string jianpuPreviewPath: ""
    property string lastJianpuPdfPath: ""
    property string omrInputFilePath: ""
    property string omrPreviewImagePath: ""
    property string lastOmrOutputPath: ""
    property string lastOmrSummary: ""
    property string omrActiveJobId: ""
    property real omrProgress: 0
    property real omrOverallConfidence: 0
    property var omrMeasureConfidence: []
    property var omrComparePages: []
    property int omrComparePageIndex: 0
    property var activeScanHighlight: ({})
    property var scanChecks: []
    property var omrProviderStatus: ({})
    property var errataReport: ({})
    property var errataFixReport: ({})
    property var batchQueueResult: ({})
    property var consistencyAudit: ({})
    property var instrumentationReport: ({})
    property var readinessReport: ({})
    property var hygieneReport: ({})
    property var bowingTemplateReport: ({})
    property var percussionReport: ({})
    property var conductorRoadmapReport: ({})
    property var bowingAuditReport: ({})
    property var enharmonicReport: ({})
    property var playabilityReport: ({})
    property var backpropReport: ({})
    property var concertProgramReport: ({})
    property var doublingMuteReport: ({})
    property var clickTrackReport: ({})
    property var multirestReport: ({})
    property var excerptReport: ({})
    property var tourArchiveReport: ({})
    property var partbookReport: ({})
    function init() {}
    function acceptsFileDrop(u) { return true }
    function handleDroppedFile(u) {}
    function undo() {}
    function redo() {}
    function jumpToMeasure(m) {}
    function openScoreFile(p) {}
    function triggerOpenScore() {}
    function toggleConcertPitch() {}
    function dismissOnboarding() {}
    function dismissCrashRecovery() {}
    function restoreCrashRecovery() {}
    function openExternalUrl(u) {}
    function pickLocalFile(t, f) { return "" }
    function pickLocalFiles(t, f) { return [] }
    function refreshOmrProviderStatus() {}
    function runOmrScan(a, b, c) {}
    function cancelOmrScan() {}
    function activateOmrLicense(k) {}
    function clearOmrLicense() {}
    function openCompareScanFile(p) {}
    function setOmrComparePage(i) {}
    function locateScanCheck(i) {}
    function applyIntervalTranspose(a, b, c) {}
    function applyClefConversion(a, b, c) {}
    function insertQuickMarking(a, b) {}
    function addCustomSymbol(a, b) {}
    function deleteCustomSymbol(a) {}
    function runRustTheoryCheck() {}
    function runJianpuFromCurrent(a) {}
    function runJianpuToScore(a, b) {}
    function exportJianpuPdf(a) {}
    function runSplitCurrentScore() {}
    function runSplitScore(a) {}
    function invalidateSplitOptions() {}
    function openSplitPartsFolder() {}
    function batchExportSplitPartsPdf() {}
    function batchExportSplitPartsMscz() {}
    function runMergeParts(a) {}
    function exportCurrentScorePdfQuick() {}
    function runCueNotesOnCurrent(a, b) {}
    function runConvertPitchModeOnCurrent(a) {}
    function runErrataDiffOnCurrent(a, b) {}
    function exportErrataMarkdown() {}
    function runPropagateBowingsOnCurrent(a, b, c, d, e, f, g) {}
    function runRehearsalLayerOnCurrent(a) {}
    function runVideCutOnCurrent(a, b, c) {}
    function runCondenseWindsOnCurrent(a, b, c) {}
    function runExplodeWindsOnCurrent(a) {}
    function runSubstituteInstrumentOnCurrent(a, b) {}
    function runConcertLayoutOnCurrent(a) {}
    function runExportBookletPdfOnCurrent(a) {}
    function runBatchProcessQueue(a, b, c) {}
    function runOptimizePageTurnsOnCurrent(a, b) {}
    function runAuditScoreConsistencyOnCurrent() {}
    function runSyncStructuralMarksOnCurrent() {}
    function runRenumberRehearsalsOnCurrent(a, b, c) {}
    function runSplitStringDivisiOnCurrent(a) {}
    function runCondenseStringDivisiOnCurrent(a, b) {}
    function runConvertPartClefOnCurrent(a, b, c, d) {}
    function runExportStageDeskKitOnCurrent(a) {}
    function runStandardizeOrderOnCurrent(a) {}
    function runPianoReductionOnCurrent() {}
    function runAnalyzeInstrumentationOnCurrent(a) {}
    function runExportInstrumentationPdfOnCurrent(a) {}
    function runPreconcertReadinessOnCurrent(a, b, c) {}
    function runExportReadinessPdfOnCurrent(a, b, c) {}
    function runAutoPrepareStageOnCurrent(a, b, c) {}
    function runNotationHygieneOnCurrent(a) {}
    function runExportBowingTemplateOnCurrent(a, b, c) {}
    function runImportBowingTemplateOnCurrent(a, b) {}
    function runAnalyzePercussionOnCurrent(a) {}
    function runExportPercussionPdfOnCurrent(a) {}
    function runConductorRoadmapOnCurrent(a) {}
    function runExportConductorRoadmapPdfOnCurrent(a) {}
    function runAuditStringBowingsOnCurrent(a) {}
    function runSimplifyEnharmonicsOnCurrent(a) {}
    function runAuditPlayabilityOnCurrent(a) {}
    function runBackpropPartToScoreOnCurrent(a, b, c, d) {}
    function runExportConcertProgramPdf(a, b, c, d) {}
    function runAuditDoublingMutesOnCurrent(a, b) {}
    function runExportDoublingMutePdfOnCurrent(a) {}
    function runApplyErrataFixesOnCurrent(a, b, c, d) {}
    function runExportClickTrackMidiOnCurrent(a, b) {}
    function runOptimizeMultirestsOnCurrent(a, b, c) {}
    function runExtractExcerptOnCurrent(a, b, c, d) {}
    function runExportLibraryManifestPdfOnCurrent() {}
    function runExportTourArchiveZipOnCurrent(a) {}
    function runPublishPartBooks() {}
    function revealFileInExplorer(p) {}
}
""",
        encoding="utf-8",
    )

    test_qml = tmp_path / "tst_symphony_30part.qml"
    host_url = qml_src.as_uri()
    test_qml.write_text(
        f"""import QtQuick
import QtTest

TestCase {{
    id: tc
    name: "Symphony30PartHardening"
    width: 1280
    height: 820
    visible: true
    when: windowShown

    Loader {{
        id: hostLoader
        anchors.fill: parent
        source: "{host_url}"
    }}

    function findByObjectName(obj, target) {{
        if (!obj) return null
        if (obj.objectName === target) return obj
        if (obj.children) {{
            for (var i = 0; i < obj.children.length; ++i) {{
                var hit = findByObjectName(obj.children[i], target)
                if (hit) return hit
            }}
        }}
        if (obj.data) {{
            for (var j = 0; j < obj.data.length; ++j) {{
                var hit2 = findByObjectName(obj.data[j], target)
                if (hit2) return hit2
            }}
        }}
        return null
    }}

    function findController(host) {{
        for (var i = 0; i < host.data.length; ++i) {{
            var it = host.data[i]
            if (it && it.partsList !== undefined && it.activeMode !== undefined) return it
        }}
        return null
    }}

    function make30Parts(prefix) {{
        var names = [
            "Piccolo", "Flute 1", "Flute 2", "Oboe 1", "Oboe 2", "English Horn",
            "Clarinet in Bb 1", "Contrabass Clarinet", "Bassoon 1", "Contrabassoon",
            "Double Bassoon", "Contrabass Recorder", "Horn in F 1", "Trumpet in C 1",
            "Trombone 1", "Contrabass Trombone", "Tuba", "Timpani", "Double Bass Drum",
            "Harp", "Bass Guitar",
            "1. Geige", "Geige 2", "Vlns.", "Viola", "Bratsche II",
            "Violoncello piccolo", "Vcl.", "String Bass", "Db."
        ]
        var out = []
        for (var i = 0; i < names.length; ++i) {{
            out.push({{ id: "P" + (i + 1), name: (prefix ? prefix + " " : "") + names[i] }})
        }}
        return out
    }}

    function test_30part_combos_sync_popup_strings_and_divisi() {{
        var compCheck = Qt.createComponent("{host_url}")
        compare(compCheck.errorString(), "", "QML compile/load error")
        tryCompare(hostLoader, "status", Loader.Ready, 5000)
        var host = hostLoader.item
        verify(host !== null, "GracefulMelodyCentralHost failed to instantiate")
        var gm = findController(host)
        verify(gm !== null, "Mock GracefulMelodyController not found")

        var comboNames = [
            "partCombo_edit", "partCombo_errata", "partCombo_bowSrc",
            "partCombo_cond1", "partCombo_cond2", "partCombo_sub",
            "partCombo_divisi", "partCombo_jianpu"
        ]

        // 1) Small chamber score (4 parts): check EVERY combo is hidden WHILE its own parent tab IS visible!
        gm.partsList = [
            {{ id: "P1", name: "Violin I" }},
            {{ id: "P2", name: "Violin II" }},
            {{ id: "P3", name: "Viola" }},
            {{ id: "P4", name: "Cello" }}
        ]
        var cbEdit = findByObjectName(host, "partCombo_edit")
        var cbJp = findByObjectName(host, "partCombo_jianpu")
        var rehearsalCombos = ["partCombo_errata", "partCombo_bowSrc"]
        var publishingCombos = ["partCombo_cond1", "partCombo_cond2", "partCombo_sub", "partCombo_divisi"]

        gm.activeMode = 0
        gm.showHistoryTab = false
        wait(30)
        verify(cbEdit !== null && cbEdit.parent.visible, "Mode 0 edit container must be visible")
        compare(cbEdit.visible, false, "partCombo_edit should be hidden for 4 parts")

        gm.activeMode = 2
        host.showLibrarianTab = true
        host.showPublishingTools = false
        wait(40)
        for (var i = 0; i < rehearsalCombos.length; ++i) {{
            var cbRehSmall = findByObjectName(host, rehearsalCombos[i])
            verify(cbRehSmall !== null && cbRehSmall.parent.visible, rehearsalCombos[i] + " parent must be visible")
            compare(cbRehSmall.visible, false, rehearsalCombos[i] + " should be hidden for 4 parts")
        }}

        host.showPublishingTools = true
        host.publishingCategory = "all"
        wait(40)
        for (var k = 0; k < publishingCombos.length; ++k) {{
            var cbPubSmall = findByObjectName(host, publishingCombos[k])
            verify(cbPubSmall !== null, "Missing " + publishingCombos[k])
            var cardContainer = (publishingCombos[k] === "partCombo_cond1" || publishingCombos[k] === "partCombo_cond2")
                ? cbPubSmall.parent.parent : cbPubSmall.parent
            verify(cardContainer && cardContainer.visible, publishingCombos[k] + " card must be visible")
            compare(cbPubSmall.visible, false, publishingCombos[k] + " should be hidden for 4 parts")
        }}

        gm.activeMode = 3
        wait(30)
        verify(cbJp !== null && cbJp.parent.visible, "Mode 3 Jianpu container must be visible")
        compare(cbJp.visible, false, "partCombo_jianpu should be hidden for 4 parts")

        // 2) Full 30-part symphony: ALL 8 combos become visible in their respective tabs!
        gm.partsList = make30Parts("")
        wait(50)

        // Mode 0 Edit tab (partCombo_edit)
        gm.activeMode = 0
        gm.showHistoryTab = false
        wait(30)
        compare(cbEdit.visible, true, "partCombo_edit must be visible for 30 parts")
        compare(cbEdit.count, 31)

        // B1 live verification: select index 14, then replace partsList with a NEW same-length 30-part array!
        host.selectedStaffIndex = 13
        wait(20)
        compare(cbEdit.currentIndex, 14)
        gm.partsList = make30Parts("")
        wait(20)
        compare(cbEdit.currentIndex, 14, "B1 regression: currentIndex reset to 0 after same-length model replacement!")

        // Popup height clamping & scrollability (B3 / GM13) + Dark Mode indicator color contrast check
        cbEdit.popup.open()
        wait(30)
        verify(cbEdit.popup.visible, "StudioPartCombo popup failed to open")
        verify(cbEdit.popup.height <= 284, "Popup height exceeded clamp: " + cbEdit.popup.height)
        verify(cbEdit.popup.contentItem.contentHeight > cbEdit.popup.contentItem.height,
               "30-part popup ListView must be scrollable")
        gm.isDarkMode = true
        wait(20)
        verify(cbEdit.indicator !== null && cbEdit.indicator.color !== undefined)
        gm.isDarkMode = false
        cbEdit.popup.close()
        wait(20)

        // Mode 2 Librarian Rehearsal sub-tab (errata, bowSrc, bowSelectStringsBtn)
        gm.activeMode = 2
        host.showLibrarianTab = true
        host.showPublishingTools = false
        wait(40)
        for (var j = 0; j < rehearsalCombos.length; ++j) {{
            var rcb = findByObjectName(host, rehearsalCombos[j])
            compare(rcb.visible, true, rehearsalCombos[j] + " must be visible for 30 parts")
            verify(rcb.count >= 30, rehearsalCombos[j] + " count=" + rcb.count)
        }}

        // GM08 live verification: bowSelectStringsBtn selects ALL 9 strings (excl. source index 21 = 1. Geige -> 8 targets)
        // and EXCLUDES Contrabassoon, Double Bassoon, Contrabass Recorder, Contrabass Clarinet, Double Bass Drum, Bass Guitar, Piccolo, Harp, etc.!
        host.bowingSourceIndex = 21  // "1. Geige"
        var strBtn = findByObjectName(host, "bowSelectStringsBtn")
        verify(strBtn !== null && strBtn.visible)
        host.selectStringBowingTargets()
        wait(20)
        // Expected string indices (22..29): Geige 2, Vlns., Viola, Bratsche II, Violoncello piccolo, Vcl., String Bass, Db.
        compare(host.bowingTargetIndices, [22, 23, 24, 25, 26, 27, 28, 29],
                "GM08 string selection mismatch: " + JSON.stringify(host.bowingTargetIndices))

        // Mode 2 Librarian Publishing sub-tab (cond1, cond2, sub, divisi, dvCdBtn)
        host.showPublishingTools = true
        host.publishingCategory = "all"
        wait(40)
        for (var m = 0; m < publishingCombos.length; ++m) {{
            var pcb = findByObjectName(host, publishingCombos[m])
            compare(pcb.visible, true, publishingCombos[m] + " must be visible for 30 parts")
            verify(pcb.count >= 30, publishingCombos[m] + " count=" + pcb.count)
        }}

        // B7/GM13 live verification: condenseStringDivisiBtn enabled on index 0, DISABLED on last part index 29!
        var dvCd = findByObjectName(host, "condenseStringDivisiBtn")
        verify(dvCd !== null && dvCd.visible, "Missing visible condenseStringDivisiBtn")
        host.divisiPartIndex = 0
        wait(20)
        compare(dvCd.enabled, true, "condenseStringDivisiBtn should be enabled on index 0")
        compare(dvCd.parent.canCondensePair, true)
        host.divisiPartIndex = 29
        wait(20)
        compare(dvCd.enabled, false, "condenseStringDivisiBtn MUST be disabled on last part (index 29)")
        compare(dvCd.parent.canCondensePair, false)

        // Hero Card 10 ordering live verification: Readiness Audit button sits ABOVE Wind Condense combo!
        var rdBtn = findByObjectName(host, "preconcertReadinessBtn")
        var c1Cb = findByObjectName(host, "partCombo_cond1")
        verify(rdBtn !== null && c1Cb !== null, "Missing preconcertReadinessBtn or partCombo_cond1")
        var rdPos = rdBtn.mapToItem(host, 0, 0).y
        var c1Pos = c1Cb.mapToItem(host, 0, 0).y
        verify(rdPos < c1Pos, "Hero Readiness Card must appear above Wind Condensing (" + rdPos + " vs " + c1Pos + ")")

        // Mode 3 Jianpu tab (partCombo_jianpu)
        gm.activeMode = 3
        wait(30)
        compare(cbJp.visible, true, "partCombo_jianpu must be visible for 30 parts")
        compare(cbJp.count, 30)

        // GM2_09 + GM2_10 + GM3_06..GM3_10 live parity check against backend classify_orchestral_instrument
        var parityCases = [
            ["Violin I", true], ["1. Geige", true], ["Vlns.", true],
            ["Violino piccolo", true], ["Vln.Picc.", true],
            ["Violoncello piccolo", true], ["Vc.Picc.", true],
            ["Vcl.", true], ["Vlc.", true], ["String Bass", true],
            ["Violone", true], ["Contrabbasso", true], ["Db.", true], ["Cb.", true],
            ["Contrabass Recorder", false], ["Blockflöte", false], ["Flûte à bec", false],
            ["Cb. Rec.", false], ["Reed Contrabass", false], ["Contrabassoon", false],
            ["Double Bassoon", false], ["Double Bass Drum", false],
            ["Contrabass Flûte", false], ["Cb. Cl.", false],
            ["Cb. Bsn.", false], ["Cb. Tbn.", false], ["Cb. Tb.", false],
            ["Cb. Sar.", false], ["Cb. Mrm.", false], ["Cb. Oph.", false],
            ["Contrabass Bugle", false], ["Cb. Bu.", false], ["Contrabass Saxophone", false],
            ["Triple Cello Steel Pans", false], ["Four Cello Steel Pans", false],
            ["Vlas.", true], ["Vcs.", true], ["Cbs.", true],
            ["Bass Guitar", false], ["Contrabass Balalaika", false], ["Cb. Bal.", false]
        ]
        for (var pi = 0; pi < parityCases.length; ++pi) {{
            compare(
                host.isStringPartName(parityCases[pi][0]),
                parityCases[pi][1],
                "GM2_09/GM2_10 QML string classification mismatch for: " + parityCases[pi][0]
            )
        }}
    }}
}}
""",
        encoding="utf-8",
    )

    qt_root = runner.parent.parent
    out_log = tmp_path / "qmltest_out.txt"
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_QUICK_BACKEND"] = "software"
    env["QT_PLUGIN_PATH"] = str(qt_root / "plugins")
    env["QML_IMPORT_PATH"] = f"{stubs};{qt_root / 'qml'}"
    env["PATH"] = f"{runner.parent};{env.get('PATH', '')}"
    proc = subprocess.run(
        [
            str(runner),
            "-platform",
            "offscreen",
            "-import",
            str(stubs),
            "-input",
            str(test_qml),
            "-o",
            f"{out_log},txt",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=False,
    )
    log_txt = out_log.read_text(encoding="utf-8", errors="replace") if out_log.is_file() else ""
    assert proc.returncode == 0, (
        f"qmltestrunner failed (rc={proc.returncode}):\nLOG:\n{log_txt}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "0 failed" in log_txt and "test_30part_combos_sync_popup_strings_and_divisi" in log_txt, log_txt


def test_gm2_01_through_gm2_10_codex_r2_regressions() -> None:
    """Comprehensive non-vacuous regressions for all 10 official Codex R2 findings (GM2_01..GM2_10)."""
    from symscore.orchestra_librarian import propagate_concertmaster_bowings
    from symscore.orchestra_pro import _pitch_interval_from_semitones, _transpose_single_pitch_el, generate_cue_notes
    from symscore.orchestra_v093 import classify_orchestral_instrument
    from symscore.orchestra_v094 import audit_preconcert_readiness, auto_prepare_orchestral_score
    from symscore.orchestra_v095 import export_bowing_template, import_bowing_template
    from symscore.orchestra_v098 import apply_errata_fixes
    from symscore.orchestra_v099 import optimize_multirest_layout

    schema = _load_xsd_schema()

    # GM2_01: Multi-part target XML missing requested target_part_id="P2" MUST raise (never fall back to P1!)
    score_p12 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Flute 2</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><direction><direction-type><dynamics><ff/></dynamics></direction-type></direction><note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    target_p13 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P3"><part-name>Oboe 1</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><figured-bass/><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P3"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    with pytest.raises(ValueError, match="not found in multi-part target"):
        apply_errata_fixes(score_p12, target_p13, target_part_id="P2", categories=["dynamics"])

    # GM2_02: Comment-prefixed <alter><!--x-->1</alter> transposed -2 MUST become <alter>-1</alter>, NEVER -1<!--x-->1 (-11)!
    doc_cmt = etree.fromstring(
        b"""<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Vln</part-name></score-part></part-list>
        <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
        <note><pitch><step><!--s-->D</step><alter><!--x-->1</alter><octave><!--o-->4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
        </measure></part></score-partwise>"""
    )
    p_cmt = doc_cmt.find(".//pitch")
    ret_cmt = _transpose_single_pitch_el(p_cmt, _pitch_interval_from_semitones(-2, -1))
    assert "".join(p_cmt.find("step").itertext()) == "C"
    assert "".join(p_cmt.find("alter").itertext()) == "1"
    assert "".join(p_cmt.find("octave").itertext()) == "4"
    assert ret_cmt == 61
    assert schema.validate(doc_cmt)
    # Specifically test C#4 (<alter><!--x-->1</alter>) transposed -2 -> B3 (natural, alter removed!)
    # AND transposed -3 -> Bb3 (<alter>-1</alter> with zero comment children, NEVER -1<!--x-->1 = -11!)
    p_cmt2 = etree.fromstring(b"<pitch><step>C</step><alter><!--x-->1</alter><octave>4</octave></pitch>")
    ret_cmt2 = _transpose_single_pitch_el(p_cmt2, _pitch_interval_from_semitones(-2, 0))
    assert p_cmt2.findtext("step") == "B" and p_cmt2.find("alter") is None and p_cmt2.findtext("octave") == "3"
    assert ret_cmt2 == 59
    p_cmt3 = etree.fromstring(b"<pitch><step>C</step><alter><!--x-->1</alter><octave>4</octave></pitch>")
    ret_cmt3 = _transpose_single_pitch_el(p_cmt3, _pitch_interval_from_semitones(-3, 0))
    assert p_cmt3.findtext("step") == "B" and "".join(p_cmt3.find("alter").itertext()) == "-1"
    assert list(p_cmt3.find("alter")) == []
    assert ret_cmt3 == 58

    # GM2_03: Exact Decimal remainder for E3 alter=1.4999995 transposed (+2, +1) -> G3 + 0.5 (MIDI 56), NO false octave jump to G4!
    cue_dec_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part>
    <score-part id="P2"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>1</diatonic><chromatic>2</chromatic></transpose></attributes><note><pitch><step>E</step><alter>1.4999995</alter><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>E</step><alter>1.4999995</alter><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="3"><note><pitch><step>E</step><alter>1.4999995</alter><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="4"><note><pitch><step>E</step><alter>1.4999995</alter><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="5"><note><pitch><step>E</step><alter>1.4999995</alter><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
  <part id="P2">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="2"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="3"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="4"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="5"><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    cue_dec_out, _ = generate_cue_notes(cue_dec_xml, min_rest_bars=4, cue_bars=1, target_parts=["P2"], fit_octave=True)
    cue_dec_doc = etree.fromstring(cue_dec_out)
    assert schema.validate(cue_dec_doc)
    cue_pitches = cue_dec_doc.xpath("./part[@id='P2']/measure[@number='4']/note[cue]/pitch")
    assert len(cue_pitches) == 1
    assert cue_pitches[0].findtext("step") == "G"
    assert cue_pitches[0].findtext("alter") == "0.5"
    assert cue_pitches[0].findtext("octave") == "3", f"GM2_03 false octave jump: {etree.tostring(cue_pitches[0])}"

    # GM2_04 + GM2_05: import_bowing_template & propagate_bowings targeting P2 MUST leave unmatched P1 untouched
    # (preserving P1's <figured-bass/>, cautionary attr, AND id+comment <notations>)!
    src_bow_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P2"><part-name>Violin II</part-name></score-part></part-list>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><notations><technical><down-bow/></technical></notations></note>
  </measure></part>
</score-partwise>"""
    tmpl = export_bowing_template(src_bow_xml)
    two_p_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Violin II</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <figured-bass/>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>
      <notations id="keep-p1"><!--keep--><ornaments><trill-mark/><accidental-mark cautionary="yes">sharp</accidental-mark></ornaments></notations>
    </note>
  </measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    imp_out, _ = import_bowing_template(two_p_xml, tmpl)
    imp_doc = etree.fromstring(imp_out)
    assert imp_doc.xpath("./part[@id='P1']//figured-bass"), "GM2_04: unmatched P1 figured-bass stripped!"
    assert imp_doc.xpath("./part[@id='P1']//accidental-mark[@cautionary]"), "GM2_04: unmatched P1 cautionary stripped!"
    assert imp_doc.xpath("./part[@id='P2']//down-bow"), "GM2_04: P2 bowing not applied!"

    # GM2_05: propagate_bowings from P1 -> P2 preserves P1's empty id+comment <notations> wrapper!
    prop_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Violin II</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>
      <notations><technical><up-bow/></technical></notations>
      <notations id="p1-empty-keep"><!--keep-comment--></notations>
    </note>
  </measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    prop_out, _ = propagate_concertmaster_bowings(prop_xml, source_part_id="P1", target_part_ids=["P2"])
    prop_doc = etree.fromstring(prop_out)
    assert prop_doc.xpath("./part[@id='P1']//notations[@id='p1-empty-keep']"), "GM2_05: P1 notations pruned!"
    assert prop_doc.xpath("./part[@id='P2']//up-bow")

    # GM2_06: 6-bar rest with empty <figured-bass/> in bar 3 MUST yield single 6-bar multirest + TACET on PASS 1!
    six_rest_fb = (
        b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Horn in F</part-name></score-part></part-list>
<part id="P1">
  <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
  <measure number="2"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
  <measure number="3"><figured-bass/><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
  <measure number="4"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
  <measure number="5"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
  <measure number="6"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
</part></score-partwise>"""
    )
    mr1_out, mr1_rep = optimize_multirest_layout(six_rest_fb, min_rest_bars=2, mark_tacet=True)
    mr1_doc = etree.fromstring(mr1_out)
    assert schema.validate(mr1_doc)
    assert mr1_doc.xpath("string(./part/measure[1]//multiple-rest)") == "6", "GM2_06: 6-bar rest fractured on pass 1!"
    assert mr1_rep["tacet_count"] == 1 and mr1_rep["tacet_marks_added"] == 1 and mr1_rep["changed"] is True

    # GM2_07: 12-bar rest with empty <figured-bass/> in bar 7 MUST insert cues on PASS 1 of auto_prepare!
    p1_notes = "\n".join(
        f'<measure number="{i}">'
        + ('<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else "")
        + '<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>'
        for i in range(1, 14)
    )
    p2_rests = "\n".join(
        f'<measure number="{i}">'
        + ('<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else "")
        + ('<figured-bass/>' if i == 7 else "")
        + ('<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>' if i == 13 else '<note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>')
        + '</measure>'
        for i in range(1, 14)
    )
    ap_fb_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part>'
        '<score-part id="P2"><part-name>Violin I</part-name></score-part></part-list>'
        f'<part id="P1">{p1_notes}</part><part id="P2">{p2_rests}</part></score-partwise>'
    ).encode("utf-8")
    ap_out, ap_meta = auto_prepare_orchestral_score(ap_fb_xml, min_rest_bars=12)
    ap_doc = etree.fromstring(ap_out)
    assert schema.validate(ap_doc)
    assert "generate_cues" in ap_meta["steps_applied"], f"GM2_07: missed cues on pass 1: {ap_meta['steps_applied']}"
    assert len(ap_doc.xpath("./part[@id='P2']//note[cue]")) >= 2
    assert ap_meta["readiness_after"]["uncued_entrances_count"] == 0

    # GM2_08: Comment-split <offset>0<!--x-->.5</offset> in bar 7 MUST match <offset>0.5</offset> (0 uncued entrances)!
    p2_off_cmt = p2_rests.replace(
        "<figured-bass/>",
        "<direction><direction-type><words>p</words></direction-type><offset>0<!--x-->.5</offset></direction>",
    )
    p2_off_plain = p2_rests.replace(
        "<figured-bass/>",
        "<direction><direction-type><words>p</words></direction-type><offset>0.5</offset></direction>",
    )
    xml_off_cmt = (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part>'
        '<score-part id="P2"><part-name>Violin I</part-name></score-part></part-list>'
        f'<part id="P1">{p1_notes}</part><part id="P2">{p2_off_cmt}</part></score-partwise>'
    ).encode("utf-8")
    xml_off_plain = (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part>'
        '<score-part id="P2"><part-name>Violin I</part-name></score-part></part-list>'
        f'<part id="P1">{p1_notes}</part><part id="P2">{p2_off_plain}</part></score-partwise>'
    ).encode("utf-8")
    assert audit_preconcert_readiness(xml_off_plain, long_rest_threshold=12)["uncued_entrances_count"] == 0
    assert audit_preconcert_readiness(xml_off_cmt, long_rest_threshold=12)["uncued_entrances_count"] == 0

    # GM2_10: Backend classify_orchestral_instrument parity on ALL tricky compound names!
    expected_strings = {
        "Violin I": True,
        "1. Geige": True,
        "Vlns.": True,
        "Violino piccolo": True,
        "Violoncello piccolo": True,
        "Vcl.": True,
        "Vlc.": True,
        "String Bass": True,
        "Violone": True,
        "Db.": True,
        "Cb.": True,
        "Contrabass Recorder": False,
        "Contrabassoon": False,
        "Double Bassoon": False,
        "Double Bass Drum": False,
        "Contrabass Flûte": False,
        "Cb. Cl.": False,
        "Cb. Bsn.": False,
        "Cb. Tbn.": False,
        "Contrabass Saxophone": False,
        "Bass Guitar": False,
    }
    for inst_name, want_str in expected_strings.items():
        got_fam = classify_orchestral_instrument(inst_name).get("family")
        assert (got_fam == "strings") is want_str, f"GM2_10 mismatch on {inst_name!r}: got family={got_fam!r}"


def test_gm3_01_through_gm3_10_codex_r3_regressions(tmp_path: Path) -> None:
    """Comprehensive non-vacuous regressions for all 10 official Codex R3 findings (GM3_01..GM3_10)."""
    from symscore.ops import split_score
    from symscore.orchestra_pro import generate_cue_notes
    from symscore.orchestra_v093 import classify_orchestral_instrument
    from symscore.orchestra_v098 import apply_errata_fixes

    schema = _load_xsd_schema()

    # GM3_01: Comment-prefixed simple-type <step><!--x-->G</step> in unselected part MUST remain XSD-valid after serialization!
    score_gm301 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Flute 2</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step><!--x-->G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>"""
    err_out, _ = apply_errata_fixes(score_gm301, score_gm301, target_part_id="P2", categories=[])
    err_doc = etree.fromstring(err_out)
    assert schema.validate(err_doc), f"GM3_01 XSD failure on comment-mixed simple-type: {schema.error_log}"
    p1_step = err_doc.xpath("./part[@id='P1']//pitch/step")[0]
    assert "".join(p1_step.itertext()) == "G"

    # GM3_02 + GM3_03: Empty <figured-bass/> in bar 7 of 12-bar rest MUST NOT break standalone generate_cue_notes
    # OR split_score_to_parts multirest consolidation on pass 1!
    p1_bars = "\n".join(
        f'<measure number="{i}">'
        + ('<attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else "")
        + '<note><pitch><step>C</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>'
        for i in range(1, 14)
    )
    p2_bars = "\n".join(
        f'<measure number="{i}">'
        + ('<attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else "")
        + ('<figured-bass/>' if i == 7 else "")
        + ('<note><pitch><step>G</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>' if i == 13 else '<note><rest measure="yes"/><duration>16</duration><voice>1</voice></note>')
        + '</measure>'
        for i in range(1, 14)
    )
    fb_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part>'
        '<score-part id="P2"><part-name>Violin I</part-name></score-part></part-list>'
        f'<part id="P1">{p1_bars}</part><part id="P2">{p2_bars}</part></score-partwise>'
    ).encode("utf-8")
    cue1_out, cue1_meta = generate_cue_notes(fb_xml, min_rest_bars=12, cue_bars=2, target_parts=["P2"])
    cue1_doc = etree.fromstring(cue1_out)
    assert schema.validate(cue1_doc)
    assert cue1_meta["cues_inserted_count"] == 1 and len(cue1_doc.xpath("./part[@id='P2']//note[cue]")) >= 2

    split_dir = tmp_path / "split_gm303"
    split_res = split_score(fb_xml, split_dir, add_multimeasure_rests=True)
    p2_split = next(r for r in split_res if r.part_id == "P2")
    p2_sdoc = etree.fromstring(p2_split.output_path.read_bytes())
    assert schema.validate(p2_sdoc)
    assert p2_sdoc.xpath("string(./part/measure[1]//multiple-rest)") == "12", "GM3_03: 12-bar split rest fractured!"

    # GM3_04 + GM3_05: Comment-split <chromatic><!--x-->-2</chromatic> & <duration>1<!--x-->6</duration>
    # with donor divisions=4 -> target divisions=8 MUST transpose to Bb4 AND scale duration to 32 (NEVER 26)!
    cmt_cue_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part>
    <score-part id="P2"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic><!--d-->-1</diatonic><chromatic><!--x-->-2</chromatic></transpose></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>1<!--x-->6</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>C</step><octave>5</octave></pitch><duration>1<!--x-->6</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="3"><note><pitch><step>C</step><octave>5</octave></pitch><duration>1<!--x-->6</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="4"><note><pitch><step>C</step><octave>5</octave></pitch><duration>1<!--x-->6</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="5"><note><pitch><step>C</step><octave>5</octave></pitch><duration>1<!--x-->6</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
  <part id="P2">
    <measure number="1"><attributes><divisions>8</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><rest measure="yes"/><duration>32</duration><voice>1</voice></note></measure>
    <measure number="2"><note><rest measure="yes"/><duration>32</duration><voice>1</voice></note></measure>
    <measure number="3"><note><rest measure="yes"/><duration>32</duration><voice>1</voice></note></measure>
    <measure number="4"><note><rest measure="yes"/><duration>32</duration><voice>1</voice></note></measure>
    <measure number="5"><note><pitch><step>G</step><octave>4</octave></pitch><duration>32</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    cmt_cue_out, _ = generate_cue_notes(cmt_cue_xml, min_rest_bars=4, cue_bars=1, target_parts=["P2"], fit_octave=False)
    cmt_cue_doc = etree.fromstring(cmt_cue_out)
    assert schema.validate(cmt_cue_doc), f"GM3_04/05 XSD error: {schema.error_log}"
    c_note = cmt_cue_doc.xpath("./part[@id='P2']/measure[@number='4']/note[cue and pitch]")[0]
    assert "".join(c_note.find("./pitch/step").itertext()) == "B"
    assert "".join(c_note.find("./pitch/alter").itertext()) == "-1"
    assert "".join(c_note.find("./pitch/octave").itertext()) == "4"
    assert "".join(c_note.find("./duration").itertext()) == "32"
    assert list(c_note.find("./duration")) == []

    # GM3_07..GM3_10: Backend instrument classification exact family & short_cue parity!
    checks = {
        "Reed Contrabass": ("woodwinds", "Sarr."),
        "Cb. Rec.": ("woodwinds", "Rec."),
        "Blockflöte": ("woodwinds", "Rec."),
        "Flûte à bec": ("woodwinds", "Rec."),
        "Cb. Tb.": ("brass", "Tba."),
        "Contrabass Bugle": ("brass", "Tba."),
        "Cb. Sar.": ("woodwinds", "Sarr."),
        "Cb. Mrm.": ("percussion", "Perc."),
        "Cb. Oph.": ("brass", "Tba."),
        "Vln.Picc.": ("strings", "Vln.Picc."),
        "Vc.Picc.": ("strings", "Vc.Picc."),
        "Contrabbasso": ("strings", "Cb."),
    }
    for nm, (want_fam, want_cue) in checks.items():
        info = classify_orchestral_instrument(nm)
        assert info["family"] == want_fam, f"GM3_07-10 family mismatch for {nm!r}: got {info}"
        assert info["cue"] == want_cue, f"GM3_08-10 cue mismatch for {nm!r}: got {info}"


def test_gm4_01_through_gm4_11_codex_r4_regressions(tmp_path: Path) -> None:
    """Comprehensive non-vacuous regressions for all 11 official Codex R4 findings (GM4_01..GM4_11)."""
    from fractions import Fraction
    from symscore.ops import condense_divisi_parts, measure_extent, split_score
    from symscore.orchestra_pro import generate_cue_notes
    from symscore.orchestra_v093 import classify_orchestral_instrument

    schema = _load_xsd_schema()

    # GM4_01: Scoped generate_cue_notes targeting P2 MUST sanitize copied quirky accidental-mark on P2 while keeping P1 untouched!
    p1_dirty_bars = "\n".join(
        f'<measure number="{i}">'
        + ('<attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else "")
        + '<note><pitch><step>C</step><octave>5</octave></pitch><duration>16.0</duration><voice><!--x-->2</voice><type>whole</type><stem><!--s-->down</stem>'
        + '<notations><ornaments><trill-mark/><accidental-mark cautionary="yes">sharp</accidental-mark></ornaments></notations></note></measure>'
        for i in range(1, 6)
    )
    p2_rest_bars = "\n".join(
        f'<measure number="{i}">'
        + ('<attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else "")
        + ('<note><pitch><step>G</step><octave>4</octave></pitch><duration>16.0</duration><voice>1</voice><type>whole</type></note>' if i == 5 else '<note><rest measure="yes"/><duration>16.0</duration><voice>1</voice></note>')
        + '</measure>'
        for i in range(1, 6)
    )
    xml_gm401 = (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part>'
        '<score-part id="P2"><part-name>Violin I</part-name></score-part></part-list>'
        f'<part id="P1">{p1_dirty_bars}</part><part id="P2">{p2_rest_bars}</part></score-partwise>'
    ).encode("utf-8")
    # Covers GM4_01 (copied cautionary sanitized on P2, preserved on P1), GM4_06 (<!--x-->2 voice), GM4_08 (<!--s-->down stem), GM4_10 (duration 16.0)!
    c_out, c_meta = generate_cue_notes(xml_gm401, min_rest_bars=4, cue_bars=1, target_parts=["P2"], fit_octave=False)
    assert c_meta["cues_inserted_count"] == 1
    c_doc = etree.fromstring(c_out)
    assert len(c_doc.xpath("./part[@id='P1']//accidental-mark[@cautionary]")) == 5, "GM4_01: unselected P1 mutated!"
    assert c_doc.xpath("./part[@id='P2']//accidental-mark[@cautionary]") == [], "GM4_01: copied P2 cautionary not sanitized!"
    p2_cue = c_doc.xpath("./part[@id='P2']/measure[@number='4']/note[cue and pitch]")[0]
    assert "".join(p2_cue.find("voice").itertext()) == "2" and list(p2_cue.find("voice")) == []
    assert "".join(p2_cue.find("stem").itertext()) == "up" and list(p2_cue.find("stem")) == []
    # Validate P2 standalone against MusicXML 4.0 XSD (after stripping P1's intentional quirk)
    for am in c_doc.xpath("./part[@id='P1']//accidental-mark[@cautionary]"):
        del am.attrib["cautionary"]
    assert schema.validate(c_doc), f"GM4_01/06/08/10 XSD error: {schema.error_log}"

    # GM4_07: Comment-prefixed <staff><!--x-->2</staff> MUST NOT be counted as staff 1 donor!
    xml_st2 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Piano</part-name></score-part>
    <score-part id="P2"><part-name>Flute 1</part-name></score-part>
    <score-part id="P3"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves></attributes><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff><!--x-->2</staff></note></measure>
    <measure number="2"><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff><!--x-->2</staff></note></measure>
    <measure number="3"><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff><!--x-->2</staff></note></measure>
    <measure number="4"><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff><!--x-->2</staff></note></measure>
    <measure number="5"><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff><!--x-->2</staff></note></measure>
  </part>
  <part id="P2">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="3"><note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="4"><note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="5"><note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
  <part id="P3">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="2"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="3"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="4"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="5"><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    st2_out, st2_meta = generate_cue_notes(xml_st2, min_rest_bars=4, cue_bars=1, target_parts=["P3"])
    assert st2_meta["cues_inserted_count"] == 1 and st2_meta["cues"][0]["donor_part_id"] == "P2"

    # GM4_09: Target rest measure with mid-bar divisions change (1 -> 2) MUST yield uniform scaled ticks & exact backup!
    xml_mid_div = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>D</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="3"><note><pitch><step>E</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="4"><note><pitch><step>F</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="5"><note><pitch><step>G</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
  <part id="P2">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="2"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="3"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="4"><note><rest/><duration>2</duration><voice>1</voice><type>half</type></note><attributes><divisions>2</divisions></attributes><note><rest/><duration>4</duration><voice>1</voice><type>half</type></note></measure>
    <measure number="5"><note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    md_out, md_meta = generate_cue_notes(xml_mid_div, min_rest_bars=4, cue_bars=1, target_parts=["P2"])
    assert md_meta["cues_inserted_count"] == 1
    md_doc = etree.fromstring(md_out)
    assert schema.validate(md_doc), f"GM4_09 XSD failure: {schema.error_log}"
    m4 = md_doc.xpath("./part[@id='P2']/measure[@number='4']")[0]
    m5 = md_doc.xpath("./part[@id='P2']/measure[@number='5']")[0]
    assert measure_extent(m4, units=4) == (Fraction(4), Fraction(4))
    assert m4.xpath("string(./backup/duration)") == "16"
    assert m5.xpath("string(./attributes/divisions)") == "2"

    # GM4_02 + GM4_03 + GM4_04: split_score with comment-split divisions, duration (1<!--x-->6), and divisi backup!
    xml_split_cmt = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions><!--d-->4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>1<!--x-->6</duration><voice>1</voice><type>whole</type></note>
      <backup><duration>1<!--x-->6</duration></backup>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1<!--x-->6</duration><voice>2</voice><type>whole</type></note>
      <direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>
    </measure>
    <measure number="2"><note><rest measure="yes"/><duration>1<!--x-->6</duration><voice>1</voice></note></measure>
    <measure number="3"><note><rest measure="yes"/><duration>1<!--x-->6</duration><voice>1</voice></note></measure>
  </part>
  <part id="P2">
    <measure number="1"><attributes><divisions><!--d-->4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>E</step><octave>4</octave></pitch><duration>1<!--x-->6</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><note><rest measure="yes"/><duration>1<!--x-->6</duration><voice>1</voice></note></measure>
    <measure number="3"><note><rest measure="yes"/><duration>1<!--x-->6</duration><voice>1</voice></note></measure>
  </part>
</score-partwise>"""
    s_res = split_score(xml_split_cmt, tmp_path / "split_gm402", add_multimeasure_rests=True, split_divisi_voices=True)
    p2_res = next(r for r in s_res if r.part_id == "P2")
    p2_doc = etree.fromstring(p2_res.output_path.read_bytes())
    assert schema.validate(p2_doc)
    assert p2_doc.xpath("string(./part/measure[1]/direction/offset)") == "16", "GM4_03: rehearsal offset corrupted!"
    assert p2_doc.xpath("string(./part/measure[2]//multiple-rest)") == "2", "GM4_02: multirest lost!"
    p1_v2 = next(r for r in s_res if r.part_id == "P1_2")
    p1_v2_doc = etree.fromstring(p1_v2.output_path.read_bytes())
    assert p1_v2_doc.xpath("./part/measure[1]/forward") == [], "GM4_04: bogus forward inserted on divisi backup!"

    # GM4_05: condense_divisi_parts with divisions 4 vs 8 and comment-split duration 1<!--x-->6 -> exact 32 (NEVER 26)!
    xml_cond_a = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>1<!--x-->6</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>D</step><octave>5</octave></pitch><duration>1<!--x-->6</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    xml_cond_b = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Flute 2</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>8</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>E</step><octave>5</octave></pitch><duration>32</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>F</step><octave>5</octave></pitch><duration>32</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    cond_out, _ = condense_divisi_parts(xml_cond_a, xml_cond_b)
    cond_doc = etree.fromstring(cond_out)
    assert schema.validate(cond_doc), f"GM4_05 XSD error: {schema.error_log}"
    m2_durs = ["".join(d.itertext()) for d in cond_doc.xpath("./part/measure[@number='2']//duration")]
    assert m2_durs == ["32", "32", "32"], f"GM4_05 duration corrupted: {m2_durs}"

    # GM4_11: Contrabass Balalaika & Cb. Bal. excluded from bowed strings in backend too!
    assert classify_orchestral_instrument("Contrabass Balalaika")["family"] != "strings"
    assert classify_orchestral_instrument("Cb. Bal.")["family"] != "strings"


def test_gm5_01_through_gm5_09_codex_r5_regressions(tmp_path: Path) -> None:
    """Comprehensive non-vacuous regressions for all 9 official Codex R5 findings (GM5_01..GM5_09)."""
    from symscore.editor import merge_with_next_measure
    from symscore.ops import condense_divisi_parts, split_score
    from symscore.orchestra_pro import generate_cue_notes
    from symscore.orchestra_v093 import analyze_orchestral_instrumentation, classify_orchestral_instrument

    schema = _load_xsd_schema()

    # GM5_01 + GM5_02 + GM5_04: split_score with comment-prefixed divisions (<!--x-->1), decimal divisions (1.5),
    # and comment-split voice id (1<!--v-->0 vs 2)!
    xml_gm5_sp = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Oboe 1</part-name></score-part>
    <score-part id="P3"><part-name>Clarinet 1</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>eighth</type></note>
    <direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>
    <note><pitch><step>D</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>eighth</type></note>
    <direction><direction-type><rehearsal>B</rehearsal></direction-type></direction>
    <note><pitch><step>E</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>half</type><dot/></note>
  </measure></part>
  <part id="P2"><measure number="1"><attributes><divisions><!--x-->1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1<!--v-->0</voice><type>whole</type></note>
    <backup><duration>4</duration></backup>
    <note><pitch><step>E</step><octave>4</octave></pitch><duration>3.5</duration><voice>2</voice><type>half</type><dot/></note>
    <note><pitch><step>F</step><octave>4</octave></pitch><duration>0.5</duration><voice>2</voice><type>eighth</type></note>
  </measure></part>
  <part id="P3"><measure number="1"><attributes><divisions>1.5</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>6</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    sp5 = split_score(xml_gm5_sp, tmp_path / "split_gm5", split_divisi_voices=True)
    # GM5_01 + GM5_03 + GM5_04: P2 splits into 2 divisi voices cleanly, divisions=2 (NEVER 21), and no <duration>0</duration>!
    p2_parts = [r for r in sp5 if r.part_id.startswith("P2_")]
    assert len(p2_parts) == 2
    for r in p2_parts:
        d = etree.fromstring(r.output_path.read_bytes())
        assert schema.validate(d), f"GM5_01/03/04 XSD error on {r.part_id}: {schema.error_log}"
        assert "".join(d.find(".//attributes/divisions").itertext()) == "2"
    # GM5_02 + GM6_03: P3 (orig divisions=1.5) receives rehearsal A (beat 1/2) & B (beat 1) at exact beat ratios!
    from fractions import Fraction
    p3_doc = etree.fromstring(next(r for r in sp5 if r.part_id == "P3").output_path.read_bytes())
    assert schema.validate(p3_doc)
    p3_div = Fraction("".join(p3_doc.find(".//measure[1]/attributes/divisions").itertext()))
    a_offs = ["".join(o.itertext()) for o in p3_doc.xpath("./part/measure[1]/direction[direction-type/rehearsal='A']/offset")]
    b_offs = ["".join(o.itertext()) for o in p3_doc.xpath("./part/measure[1]/direction[direction-type/rehearsal='B']/offset")]
    assert len(a_offs) == 1 and Fraction(a_offs[0]) / p3_div == Fraction(1, 2), f"GM5_02 A offset mismatch: {a_offs}/{p3_div}"
    assert len(b_offs) == 1 and Fraction(b_offs[0]) / p3_div == Fraction(1, 1), f"GM5_02 B offset mismatch: {b_offs}/{p3_div}"

    # GM5_05: condense_divisi_parts with duration 0.5 produces exact decimal <backup><duration>0.5</duration> (NEVER 0)!
    xml_half_a = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part></part-list>
    <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>1</beats><beat-type>8</beat-type></time></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>0.5</duration><voice>1</voice><type>eighth</type></note></measure></part></score-partwise>"""
    xml_half_b = xml_half_a.replace(b"<step>C</step>", b"<step>E</step>").replace(b"Flute 1", b"Flute 2")
    ch_out, _ = condense_divisi_parts(xml_half_a, xml_half_b)
    ch_doc = etree.fromstring(ch_out)
    assert schema.validate(ch_doc), f"GM5_05 XSD error: {schema.error_log}"
    assert ch_doc.xpath("string(.//backup/duration)") == "0.5"

    # GM5_06: merge_with_next_measure with peak=2, cursor=1.5 emits <forward><duration>0.5</duration> (NEVER '1/2')!
    xml_m6 = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
    <part id="P1">
      <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
        <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
        <backup><duration>2</duration></backup>
        <note><pitch><step>E</step><octave>4</octave></pitch><duration>1.5</duration><voice>2</voice><type>quarter</type><dot/></note>
      </measure>
      <measure number="2"><note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note></measure>
    </part></score-partwise>"""
    m6_out = merge_with_next_measure(xml_m6, "P1", "1")
    m6_doc = etree.fromstring(m6_out)
    assert schema.validate(m6_doc), f"GM5_06 XSD error: {schema.error_log}"
    assert m6_doc.xpath("string(.//forward/duration)") == "0.5"

    # GM5_07: Target rest bar with mid-bar divisions 4->2->4 + <sound offset="2"/> scales sound offset accurately!
    xml_snd = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">
    <part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part><score-part id="P2"><part-name>Violin I</part-name></score-part></part-list>
    <part id="P1">
      <measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
      <measure number="2"><note><pitch><step>D</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
      <measure number="3"><note><pitch><step>E</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
      <measure number="4"><note><pitch><step>F</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
      <measure number="5"><note><pitch><step>G</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
    </part>
    <part id="P2">
      <measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><rest measure="yes"/><duration>16</duration><voice>1</voice></note></measure>
      <measure number="2"><note><rest measure="yes"/><duration>16</duration><voice>1</voice></note></measure>
      <measure number="3"><note><rest measure="yes"/><duration>16</duration><voice>1</voice></note></measure>
      <measure number="4"><note><rest/><duration>8</duration><voice>1</voice><type>half</type></note><attributes><divisions>2</divisions></attributes><sound tempo="120"><offset>2</offset></sound><note><rest/><duration>4</duration><voice>1</voice><type>half</type></note></measure>
      <measure number="5"><attributes><divisions>4</divisions></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
    </part></score-partwise>"""
    snd_out, _ = generate_cue_notes(xml_snd, min_rest_bars=4, cue_bars=1, target_parts=["P2"])
    snd_doc = etree.fromstring(snd_out)
    assert schema.validate(snd_doc), f"GM5_07 XSD error: {schema.error_log}"
    assert snd_doc.xpath("string(./part[@id='P2']/measure[@number='4']/sound/offset)") == "4"

    # GM5_08 + GM5_09: Guitar/Balalaika show Plk. (NEVER Pno./Kbd.), and Bugle/Soprano Bugle allow G4 (MIDI 67)!
    for plk_name in ("Guitar", "Contrabass Balalaika", "Cb. Bal."):
        p_xml = f'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>{plk_name}</part-name></score-part></part-list><part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>E</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part></score-partwise>'.encode("utf-8")
        rep_p = analyze_orchestral_instrumentation(p_xml)
        assert "Pno." not in rep_p["daniels_shorthand"] and "Kbd." not in rep_p["daniels_shorthand"]
        assert "Plk." in rep_p["daniels_shorthand"]
    for bgl_name in ("Bugle", "Soprano Bugle"):
        cls_b = classify_orchestral_instrument(bgl_name)
        assert cls_b["written_min"] <= 67 <= cls_b["written_max"], f"GM5_09 G4 out of range for {bgl_name}: {cls_b}"
    assert classify_orchestral_instrument("Contrabass Bugle")["cue"] == "Tba."


def test_gm6_01_through_gm6_06_codex_r6_regressions(tmp_path: Path):
    """Non-vacuous XSD + exact-timing regression coverage for all 6 official Codex R6 findings (GM6_01..GM6_06)."""
    from fractions import Fraction
    from lxml import etree
    from symscore.editor import merge_with_next_measure
    from symscore.ops import _format_num_frac, condense_divisi_parts, split_score
    from symscore.orchestra_pro import generate_cue_notes

    schema = _load_xsd_schema()

    # GM6_01: Exact finite decimal serialization preserves 0.0000001 and all 2^a*5^b rationals accurately!
    assert _format_num_frac(Fraction(3, 2)) == "1.5"
    assert _format_num_frac(Fraction(3, 8)) == "0.375"
    assert _format_num_frac(Fraction(1, 5)) == "0.2"
    assert _format_num_frac(Fraction(-3, 4)) == "-0.75"
    assert _format_num_frac(Fraction(1, 10_000_000)) == "0.0000001"
    assert _format_num_frac(Fraction(1, 100_000)) == "0.00001"
    xml_tiny = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
    <part id="P1">
      <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
        <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
        <backup><duration>2</duration></backup>
        <note><pitch><step>E</step><octave>4</octave></pitch><duration>1.9999999</duration><voice>2</voice><type>half</type></note>
      </measure>
      <measure number="2"><note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note></measure>
    </part></score-partwise>"""
    m_tiny = merge_with_next_measure(xml_tiny, "P1", "1")
    doc_tiny = etree.fromstring(m_tiny)
    assert schema.validate(doc_tiny), f"GM6_01 XSD error: {schema.error_log}"
    assert doc_tiny.xpath("string(.//forward/duration)") == "0.0000001"

    # GM6_02: condense_divisi_parts preserves non-integer divisions=1.5 + duration=0.75 (exact quarter ratio 0.5q, NEVER inflated!)
    part_dec_a = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part></part-list>
    <part id="P1"><measure number="1"><attributes><divisions>1.5</divisions><time><beats>1</beats><beat-type>8</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>0.75</duration><voice>1</voice><type>eighth</type></note>
    </measure></part></score-partwise>"""
    part_dec_b = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Flute 2</part-name></score-part></part-list>
    <part id="P1"><measure number="1"><attributes><divisions>1.5</divisions><time><beats>1</beats><beat-type>8</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>0.75</duration><voice>1</voice><type>eighth</type></note>
    </measure></part></score-partwise>"""
    cond_xml, _ = condense_divisi_parts(part_dec_a, part_dec_b, combined_name="Flutes 1/2")
    cond_doc = etree.fromstring(cond_xml)
    assert schema.validate(cond_doc), f"GM6_02 XSD error: {schema.error_log}"
    out_div_c = Fraction(cond_doc.xpath("string(.//attributes/divisions)"))
    for d_node in cond_doc.findall(".//note/duration"):
        assert Fraction(d_node.text.strip()) / out_div_c == Fraction(1, 2), f"GM6_02 duration inflated: {d_node.text}/{out_div_c}"

    # GM6_03 + GM6_04: split_score global direction at beat 1/3 into target divisions=2.5 AND nested sound/offset at beat 1 into divisions=1.5!
    xml_g34 = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">
    <part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part><score-part id="P2"><part-name>Violin I</part-name></score-part><score-part id="P3"><part-name>Viola</part-name></score-part></part-list>
    <part id="P1">
      <measure number="1"><attributes><divisions>6</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
        <direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type><offset>2</offset></direction>
        <direction placement="above"><direction-type><words>Allegro</words></direction-type><sound tempo="120"><offset>6</offset></sound></direction>
        <note><pitch><step>C</step><octave>5</octave></pitch><duration>24</duration><voice>1</voice><type>whole</type></note>
      </measure>
    </part>
    <part id="P2">
      <measure number="1"><attributes><divisions>2.5</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
        <note><pitch><step>G</step><octave>4</octave></pitch><duration>10</duration><voice>1</voice><type>whole</type></note>
      </measure>
    </part>
    <part id="P3">
      <measure number="1"><attributes><divisions>1.5</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>C</sign><line>3</line></clef></attributes>
        <note><pitch><step>C</step><octave>4</octave></pitch><duration>6</duration><voice>1</voice><type>whole</type></note>
      </measure>
    </part></score-partwise>"""
    split_dir = tmp_path / "gm6_split"
    res_sp = split_score(xml_g34, split_dir, add_multimeasure_rests=False, optimize_page_turns=False)
    by_name = {r.part_name: etree.fromstring(Path(r.output_path).read_bytes()) for r in res_sp}
    for pname in ("Violin I", "Viola"):
        pdoc = by_name[pname]
        assert schema.validate(pdoc), f"GM6_03/04 XSD error in {pname}: {schema.error_log}"
        pdiv = Fraction(pdoc.xpath("string(.//measure[@number='1']/attributes/divisions)"))
        reh_off = Fraction(pdoc.xpath("string(.//direction[.//rehearsal]/offset)"))
        snd_off = Fraction(pdoc.xpath("string(.//direction[.//words='Allegro']/sound/offset)"))
        assert reh_off / pdiv == Fraction(1, 3), f"GM6_03 beat drift in {pname}: {reh_off}/{pdiv}"
        assert snd_off / pdiv == Fraction(1, 1), f"GM6_04 sound beat drift in {pname}: {snd_off}/{pdiv}"

    # GM6_05 + GM6_06: Cue normalization restores tiny divisions=0.00001 (NOT '1e-05' -> XSD valid!) AND scales standalone + nested listening/offset!
    xml_g56 = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">
    <part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part><score-part id="P2"><part-name>Violin I</part-name></score-part></part-list>
    <part id="P1">
      <measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
      <measure number="2"><note><pitch><step>D</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
      <measure number="3"><note><pitch><step>E</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
      <measure number="4"><note><pitch><step>F</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
      <measure number="5"><note><pitch><step>G</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
    </part>
    <part id="P2">
      <measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><rest measure="yes"/><duration>16</duration><voice>1</voice></note></measure>
      <measure number="2"><note><rest measure="yes"/><duration>16</duration><voice>1</voice></note></measure>
      <measure number="3"><note><rest measure="yes"/><duration>16</duration><voice>1</voice></note></measure>
      <measure number="4">
        <attributes><divisions>2</divisions></attributes>
        <listening><sync type="tempo"/><offset>2</offset></listening>
        <direction><direction-type><words>listen</words></direction-type><listening><sync type="tempo"/><offset>2</offset></listening></direction>
        <note><rest/><duration>4</duration><voice>1</voice><type>half</type></note>
        <attributes><divisions>0.00001</divisions></attributes>
        <note><rest/><duration>0.00002</duration><voice>1</voice><type>half</type></note>
      </measure>
      <measure number="5"><note><pitch><step>G</step><octave>4</octave></pitch><duration>0.00004</duration><voice>1</voice><type>whole</type></note></measure>
    </part></score-partwise>"""
    g56_out, _ = generate_cue_notes(xml_g56, min_rest_bars=4, cue_bars=1, target_parts=["P2"])
    g56_doc = etree.fromstring(g56_out)
    assert schema.validate(g56_doc), f"GM6_05/06 XSD error: {schema.error_log}"
    bar5_div_txt = g56_doc.xpath("string(./part[@id='P2']/measure[@number='5']/attributes/divisions)")
    assert bar5_div_txt == "0.00001" and "e" not in bar5_div_txt.lower(), f"GM6_05 scientific notation: {bar5_div_txt}"
    bar4_div = Fraction(g56_doc.xpath("string(./part[@id='P2']/measure[@number='4']/attributes/divisions)"))
    standalone_lst_off = Fraction(g56_doc.xpath("string(./part[@id='P2']/measure[@number='4']/listening/offset)"))
    nested_lst_off = Fraction(g56_doc.xpath("string(./part[@id='P2']/measure[@number='4']/direction/listening/offset)"))
    assert standalone_lst_off / bar4_div == Fraction(1, 1), f"GM6_06 standalone listening offset: {standalone_lst_off}/{bar4_div}"
    assert nested_lst_off / bar4_div == Fraction(1, 1), f"GM6_06 nested listening offset: {nested_lst_off}/{bar4_div}"


def test_gm7_01_through_gm7_03_codex_r7_regressions(tmp_path: Path):
    """Non-vacuous XSD + exact-timing regression coverage for all 3 official Codex R7 findings (GM7_01..GM7_03)."""
    from fractions import Fraction
    from lxml import etree
    from symscore.ops import condense_divisi_parts, measure_extent, split_score

    schema = _load_xsd_schema()

    # GM7_01 + GM7_02:
    # - GM7_01: Target bar with <forward> followed by mid-bar <attributes><divisions>4</divisions> preserves 4-beat extent (NOT 10 beats!) and restores bar 2 exit_div=4!
    # - GM7_02: Source direction at cursor=1 beat with explicit <sound><offset> AND un-offset <listening> preserves listening at beat 1 (NOT beat 0!)
    xml_g7 = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">
    <part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part><score-part id="P2"><part-name>Violin I</part-name></score-part></part-list>
    <part id="P1">
      <measure number="1"><attributes><divisions>6</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
        <note><pitch><step>C</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>quarter</type></note>
        <direction placement="above"><direction-type><words>Allegro</words></direction-type><sound tempo="120"><offset>2</offset></sound><listening><sync type="tempo"/></listening></direction>
        <note><pitch><step>D</step><octave>5</octave></pitch><duration>18</duration><voice>1</voice><type>half</type><dot/></note>
      </measure>
      <measure number="2"><note><pitch><step>E</step><octave>5</octave></pitch><duration>24</duration><voice>1</voice><type>whole</type></note></measure>
    </part>
    <part id="P2">
      <measure number="1"><attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
        <forward><duration>2</duration></forward>
        <attributes><divisions>4</divisions></attributes>
        <note><rest/><duration>12</duration><voice>1</voice><type>half</type><dot/></note>
      </measure>
      <measure number="2"><note><pitch><step>G</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note></measure>
    </part></score-partwise>"""
    res_g7 = split_score(xml_g7, tmp_path / "gm7_split", add_multimeasure_rests=False, optimize_page_turns=False)
    vln_doc = etree.fromstring(next(r for r in res_g7 if r.part_id == "P2").output_path.read_bytes())
    assert schema.validate(vln_doc), f"GM7_01/02 XSD error: {schema.error_log}"
    m1 = vln_doc.find("./part/measure[@number='1']")
    m2 = vln_doc.find("./part/measure[@number='2']")
    m1_div = Fraction(m1.xpath("string(./attributes/divisions)"))
    ext1, _ = measure_extent(m1)
    assert Fraction(ext1) / m1_div == Fraction(4, 1), f"GM7_01 extent distorted: {ext1}/{m1_div}"
    assert m2.xpath("string(./attributes/divisions)") == "4", "GM7_01 failed to restore bar 2 exit_div=4!"
    snd_off = Fraction(m1.xpath("string(./direction/sound/offset)"))
    lst_off = Fraction(m1.xpath("string(./direction/listening/offset)"))
    assert snd_off / m1_div == Fraction(4, 3), f"GM7_02 sound beat mismatch: {snd_off}/{m1_div}"
    assert lst_off / m1_div == Fraction(1, 1), f"GM7_02 listening fell back to 0: {lst_off}/{m1_div}"

    # GM7_03: condense_divisi_parts normalizing divisions 1.5 -> 3 MUST scale attack, release, and grace/@make-time identically!
    part_a = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part></part-list>
    <part id="P1"><measure number="1"><attributes><divisions>1.5</divisions><time><beats>1</beats><beat-type>8</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><grace make-time="0.15"/><pitch><step>D</step><octave>5</octave></pitch><voice>1</voice><type>16th</type></note>
      <note attack="0.15" release="-0.15"><pitch><step>C</step><octave>5</octave></pitch><duration>0.75</duration><voice>1</voice><type>eighth</type></note>
    </measure></part></score-partwise>"""
    part_b = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Flute 2</part-name></score-part></part-list>
    <part id="P1"><measure number="1"><attributes><divisions>3</divisions><time><beats>1</beats><beat-type>8</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>1.5</duration><voice>1</voice><type>eighth</type></note>
    </measure></part></score-partwise>"""
    cond_g7, _ = condense_divisi_parts(part_a, part_b, combined_name="Flutes 1/2")
    c7_doc = etree.fromstring(cond_g7)
    assert schema.validate(c7_doc), f"GM7_03 XSD error: {schema.error_log}"
    c7_div = Fraction(c7_doc.xpath("string(.//attributes/divisions)"))
    assert c7_div == Fraction(3, 1)
    assert Fraction(c7_doc.xpath("string(.//note[@attack]/@attack)")) / c7_div == Fraction(1, 10)
    assert Fraction(c7_doc.xpath("string(.//note[@release]/@release)")) / c7_div == Fraction(-1, 10)
    assert Fraction(c7_doc.xpath("string(.//grace/@make-time)")) / c7_div == Fraction(1, 10)


def test_gm8_01_through_gm8_03_codex_r8_regressions(tmp_path: Path):
    """Non-vacuous XSD + exact-timing regressions for all 3 official Codex R8 findings (GM8_01..GM8_03)."""
    from fractions import Fraction
    from lxml import etree
    from symscore.ops import split_score

    schema = _load_xsd_schema()

    # GM8_01 + GM8_02 + GM8_03:
    # - GM8_01: Next measure <attributes><level>editorial</level><clef>...</clef> gets restored <divisions> AFTER <level> (XSD valid!)
    # - GM8_02: Mid-bar division normalization scales bend/release/@offset cleanly (beat 1/2 preserved across 4 -> 12!)
    # - GM8_03: Whitespace-padded xs:token sound=" yes " on <offset> shifts both <sound> and <listening> to beat 2!
    xml_g8 = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">
    <part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part><score-part id="P2"><part-name>Guitar</part-name></score-part></part-list>
    <part id="P1">
      <measure number="1"><attributes><divisions>6</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
        <note><pitch><step>C</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>quarter</type></note>
        <direction placement="above"><direction-type><words>Allegro</words></direction-type><offset sound=" yes ">6</offset><sound tempo="120"/><listening><sync type="tempo"/></listening></direction>
        <note><pitch><step>D</step><octave>5</octave></pitch><duration>18</duration><voice>1</voice><type>half</type><dot/></note>
      </measure>
      <measure number="2"><note><pitch><step>E</step><octave>5</octave></pitch><duration>24</duration><voice>1</voice><type>whole</type></note></measure>
    </part>
    <part id="P2">
      <measure number="1"><attributes><divisions>3</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
        <note><rest/><duration>3</duration><voice>1</voice><type>quarter</type></note>
        <attributes><divisions>4</divisions></attributes>
        <note><pitch><step>E</step><octave>4</octave></pitch><duration>12</duration><voice>1</voice><type>half</type><dot/><notations><technical><bend><bend-alter>-1</bend-alter><release offset="2"/></bend></technical></notations></note>
      </measure>
      <measure number="2"><attributes><level>editorial</level><clef><sign>G</sign><line>2</line></clef></attributes>
        <note><pitch><step>G</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
      </measure>
    </part></score-partwise>"""
    res_g8 = split_score(xml_g8, tmp_path / "gm8_split", add_multimeasure_rests=False, optimize_page_turns=False)
    g_doc = etree.fromstring(next(r for r in res_g8 if r.part_id == "P2").output_path.read_bytes())
    assert schema.validate(g_doc), f"GM8_01/02/03 XSD error: {schema.error_log}"
    m1 = g_doc.find("./part/measure[@number='1']")
    m2 = g_doc.find("./part/measure[@number='2']")
    m1_div = Fraction(m1.xpath("string(./attributes/divisions)"))
    # GM8_01: <level> before <divisions> in bar 2!
    m2_attr_tags = [c.tag for c in m2.find("./attributes") if isinstance(c.tag, str)]
    assert m2_attr_tags.index("level") < m2_attr_tags.index("divisions")
    assert m2.xpath("string(./attributes/divisions)") == "4"
    # GM8_02: bend/release/@offset stays exact beat 1/2!
    rel_off = Fraction(m1.xpath("string(.//bend/release/@offset)"))
    assert rel_off / m1_div == Fraction(1, 2), f"GM8_02 bend/release/@offset drift: {rel_off}/{m1_div}"
    # GM8_03: offset sound=" yes " keeps both sound & listening at beat 2!
    dir_off_el = m1.find("./direction/offset")
    assert (dir_off_el.get("sound") or "").strip() == "yes"
    assert Fraction("".join(dir_off_el.itertext()).strip()) / m1_div == Fraction(2, 1)
    assert m1.find("./direction/sound/offset") is None
    assert m1.find("./direction/listening/offset") is None


def test_gm9_01_through_gm9_13_codex_r9_regressions(tmp_path: Path):
    """Non-vacuous XSD + exact-timing + orchestral-semantics regressions for all 13 official Codex R9 findings (GM9_01..GM9_13)."""
    from fractions import Fraction
    from lxml import etree
    from symscore.ops import condense_divisi_parts, measure_extent, split_score
    from symscore.orchestra_pro import _pitch_interval_from_semitones, _transpose_single_pitch_el, generate_cue_notes
    from symscore.orchestra_v093 import classify_orchestral_instrument
    from symscore.orchestra_v095 import export_bowing_template, import_bowing_template
    from symscore.orchestra_v097 import build_concert_program_plan

    schema = _load_xsd_schema()

    # GM9_01 + GM9_03 + GM9_09:
    # - GM9_01: Comment before <level> in bar 2 <attributes> -> restored <divisions> MUST still go AFTER <level> (XSD valid)!
    # - GM9_03: Two opening <attributes><divisions>3</divisions></attributes> + mid-bar <divisions>4</divisions> -> single normalized <divisions>12</divisions> (bar extent stays 4 beats, not 16!)
    # - GM9_09: <sound segno="S" divisions="3"/> and <barline location="right" divisions="4" coda="C"/> MUST sync to divisions="12"!
    xml_g9_split = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">
    <part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part><score-part id="P2"><part-name>Guitar</part-name></score-part></part-list>
    <part id="P1">
      <measure number="1"><attributes><divisions>6</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
        <note><pitch><step>C</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice><type>quarter</type></note>
        <direction placement="above"><direction-type><words>Allegro</words></direction-type><sound tempo="120"/></direction>
        <note><pitch><step>D</step><octave>5</octave></pitch><duration>18</duration><voice>1</voice><type>half</type><dot/></note>
      </measure>
      <measure number="2"><note><pitch><step>E</step><octave>5</octave></pitch><duration>24</duration><voice>1</voice><type>whole</type></note></measure>
    </part>
    <part id="P2">
      <measure number="1">
        <attributes><divisions>3</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
        <attributes><divisions>3</divisions></attributes>
        <sound segno="S" divisions="3"/>
        <note><rest/><duration>3</duration><voice>1</voice><type>quarter</type></note>
        <attributes><divisions>4</divisions></attributes>
        <note><pitch><step>E</step><octave>4</octave></pitch><duration>12</duration><voice>1</voice><type>half</type><dot/></note>
        <barline location="right" divisions="4" coda="C"><coda/></barline>
      </measure>
      <measure number="2"><attributes><!-- comment --><level>editorial</level><clef><sign>G</sign><line>2</line></clef></attributes>
        <note><pitch><step>G</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
      </measure>
    </part></score-partwise>"""
    res_g9 = split_score(xml_g9_split, tmp_path / "gm9_split", add_multimeasure_rests=False, optimize_page_turns=False)
    g9_doc = etree.fromstring(next(r for r in res_g9 if r.part_id == "P2").output_path.read_bytes())
    assert schema.validate(g9_doc), f"GM9_01/03/09 XSD error: {schema.error_log}"
    m1 = g9_doc.find("./part/measure[@number='1']")
    m2 = g9_doc.find("./part/measure[@number='2']")
    assert m1.xpath("./attributes/divisions/text()") == ["12"], f"GM9_03 stale divisions: {m1.xpath('./attributes/divisions/text()')}"
    ext1, _ = measure_extent(m1)
    assert Fraction(ext1, 12) == Fraction(4, 1), f"GM9_03 extent drifted to {ext1}/12"
    assert m1.xpath("./sound/@divisions") == ["12"], f"GM9_09 sound/@divisions not updated: {m1.xpath('./sound/@divisions')}"
    assert m1.xpath("./barline/@divisions") == ["12"], f"GM9_09 barline/@divisions not updated: {m1.xpath('./barline/@divisions')}"
    m2_tags = [c.tag for c in m2.find("./attributes") if isinstance(c.tag, str)]
    assert m2_tags.index("level") < m2_tags.index("divisions"), f"GM9_01 comment shifted <divisions> before <level>: {m2_tags}"

    # GM9_02 + GM9_06 + GM9_07 + GM9_08:
    # - GM9_02: condense_divisi_parts with <attributes><!-- c --><level>ed</level> keeps <divisions> after <level> (XSD valid!)
    # - GM9_06: Voice 2 <forward> having <duration>+<staff> inserts <voice> BEFORE <staff> (XSD valid!)
    # - GM9_07: Same pitch/duration where only Voice 2 has <bend><release> MUST condense as divisi (never drop bend!)
    # - GM9_08: Scaling divisions 1.5 -> 3 MUST scale slur/@bezier-offset from 0.3 -> 0.6!
    pa_g9 = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Flute 1</part-name></score-part></part-list>
    <part id="P1"><measure number="1"><attributes><!-- c --><level>ed</level><divisions>1.5</divisions><time><beats>2</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>1.5</duration><voice>1</voice><type>quarter</type><notations><slur type="start" number="1" bezier-offset="0.3"/></notations></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>1.5</duration><voice>1</voice><type>quarter</type><notations><slur type="stop" number="1" bezier-offset2="-0.3"/></notations></note>
    </measure></part></score-partwise>"""
    pb_g9 = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Flute 2</part-name></score-part></part-list>
    <part id="P1"><measure number="1"><attributes><divisions>3</divisions><time><beats>2</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <forward><duration>3</duration><staff>1</staff></forward>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice><type>quarter</type><notations><technical><bend><bend-alter>1</bend-alter><release offset="1"/></bend></technical></notations></note>
    </measure></part></score-partwise>"""
    cond_b, cond_meta = condense_divisi_parts(pa_g9, pb_g9, combined_name="Flute 1/2")
    c9_doc = etree.fromstring(cond_b)
    assert schema.validate(c9_doc), f"GM9_02/06/08 XSD error: {schema.error_log}"
    assert c9_doc.xpath("string(.//slur[@type='start']/@bezier-offset)") == "0.6"
    assert c9_doc.xpath("string(.//slur[@type='stop']/@bezier-offset2)") == "-0.6"
    fwd_tags = [c.tag for c in c9_doc.find(".//forward") if isinstance(c.tag, str)]
    assert fwd_tags == ["duration", "voice", "staff"], f"GM9_06 forward child order wrong: {fwd_tags}"
    # Pure unison except for bend on Voice 2 -> MUST be divisi (not unison!) and preserve <bend>!
    pb_bend_only = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Flute 2</part-name></score-part></part-list>
    <part id="P1"><measure number="1"><attributes><divisions>1.5</divisions><time><beats>2</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>1.5</duration><voice>1</voice><type>quarter</type></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>1.5</duration><voice>1</voice><type>quarter</type><notations><technical><bend><bend-alter>1</bend-alter><release offset="0.5"/></bend></technical></notations></note>
    </measure></part></score-partwise>"""
    cond_bend, meta_bend = condense_divisi_parts(pa_g9, pb_bend_only, combined_name="Flute 1/2")
    cb_doc = etree.fromstring(cond_bend)
    assert schema.validate(cb_doc), f"GM9_07 XSD error: {schema.error_log}"
    assert meta_bend["divisi_measures"] == [1] and meta_bend["unison_measures"] == []
    assert len(cb_doc.xpath(".//bend/release")) == 1

    # GM9_04 + GM9_10:
    # - GM9_04: Donor div=2, target div=3 -> out_div=6; cue note attack/release & bend/release/@offset MUST scale by 6/2=3!
    # - GM9_10: Target sound/offset=0.333333333 with div=3 MUST NOT inflate divisions to 3000000000 (keeps exact decimal offset!)
    xml_cue_g9 = b"""<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">
    <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part><score-part id="P2"><part-name>Horn in F</part-name></score-part></part-list>
    <part id="P1">
      <measure number="1"><attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
        <note><pitch><step>F</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
      </measure>
      <measure number="2">
        <note attack="0.5" release="-0.5"><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><technical><bend><bend-alter>1</bend-alter><release offset="1"/></bend></technical></notations></note>
        <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      </measure>
      <measure number="3"><note><pitch><step>B</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note></measure>
    </part>
    <part id="P2">
      <measure number="1"><attributes><divisions>3</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
        <note><rest measure="yes"/><duration>12</duration><voice>1</voice></note>
      </measure>
      <measure number="2">
        <sound tempo="96"><offset>0.333333333</offset></sound>
        <note><rest measure="yes"/><duration>12</duration><voice>1</voice></note>
      </measure>
      <measure number="3"><note><pitch><step>C</step><octave>4</octave></pitch><duration>12</duration><voice>1</voice><type>whole</type></note></measure>
    </part></score-partwise>"""
    cue_out, _ = generate_cue_notes(xml_cue_g9, min_rest_bars=2, cue_bars=1, rebuild_multimeasure_rests=False)
    cue_doc = etree.fromstring(cue_out)
    assert schema.validate(cue_doc), f"GM9_04/10 XSD error: {schema.error_log}"
    p2_m2 = cue_doc.find("./part[@id='P2']/measure[@number='2']")
    p2_div = int(p2_m2.xpath("string(./attributes/divisions)"))
    assert p2_div == 6, f"GM9_10 blew up divisions to {p2_div}!"
    assert p2_m2.xpath("string(./sound/offset)") == "0.666666666", f"GM9_10 offset corrupted: {p2_m2.xpath('string(./sound/offset)')}"
    cue_note = p2_m2.find("./note[cue][pitch]")
    assert Fraction(cue_note.get("attack")) / p2_div == Fraction(1, 4)
    assert Fraction(cue_note.get("release")) / p2_div == Fraction(-1, 4)
    assert Fraction(cue_note.xpath("string(.//bend/release/@offset)")) / p2_div == Fraction(1, 2)

    # GM9_05: Comment before <step> in <pitch> -> _transpose_single_pitch_el inserts <alter> AFTER <step> (XSD valid)!
    pitch_with_cmt = etree.fromstring(b"<pitch><!-- c --><step>C</step><octave>4</octave></pitch>")
    _transpose_single_pitch_el(pitch_with_cmt, _pitch_interval_from_semitones(1, 0))
    assert [c.tag for c in pitch_with_cmt if isinstance(c.tag, str)] == ["step", "alter", "octave"]

    # GM9_11: Guitar template MUST NOT match Banjo (distinct roles even though both share plk Daniels bucket)!
    def _mini_score(names: list[str], mark: str = "", start: int = 1) -> bytes:
        ls = "".join(f'<score-part id="P{i}"><part-name>{nm}</part-name></score-part>' for i, nm in enumerate(names, start))
        ps = "".join(
            f'<part id="P{i}"><measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
            f'<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type>{mark}</note></measure></part>'
            for i, _ in enumerate(names, start)
        )
        return f'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><part-list>{ls}</part-list>{ps}</score-partwise>'.encode()

    gtr_tpl = export_bowing_template(
        _mini_score(["Guitar"], "<notations><technical><fingering>4</fingering></technical></notations>", start=2),
        strings_only=False,
    )
    banjo_out, banjo_rep = import_bowing_template(_mini_score(["Banjo"], start=3), gtr_tpl)
    assert etree.fromstring(banjo_out).xpath("//fingering/text()") == [], "GM9_11: Guitar fingering leaked onto Banjo!"
    assert banjo_rep["matched_parts"] == []

    # GM9_12: Under chamber_single, Violin I + Violino piccolo (and Violoncello + Violoncello piccolo) MUST be distinct seats!
    prog_vln = build_concert_program_plan(
        [("a", _mini_score(["Violin I"])), ("b", _mini_score(["Violin I", "Violino piccolo"]))],
        roster_preset="chamber_single",
    )
    assert prog_vln["peak_players"] == 2 and prog_vln["peak_stands"] == 2
    assert any("Violino piccolo" in item for ch in prog_vln["changeovers"] for item in ch.get("added", []))
    prog_vc = build_concert_program_plan(
        [("a", _mini_score(["Violoncello"])), ("b", _mini_score(["Violoncello", "Violoncello piccolo"]))],
        roster_preset="chamber_single",
    )
    assert prog_vc["peak_players"] == 2 and prog_vc["peak_stands"] == 2

    # GM9_13: Backend classify_orchestral_instrument excludes Steel Pans & Cb. Bu., includes plural Vlas./Vcs./Cbs.!
    for non_str in ("Triple Cello Steel Pans", "Four Cello Steel Pans", "Cb. Bu."):
        assert classify_orchestral_instrument(non_str)["family"] != "strings", f"GM9_13 misclassified {non_str} as strings!"
    for plural_str in ("Vlas.", "Vcs.", "Cbs."):
        assert classify_orchestral_instrument(plural_str)["family"] == "strings", f"GM9_13 missed plural string {plural_str}!"
