"""Tests for v0.7.0 Orchestral Librarian & Concertmaster Engine (with strict MusicXML 4.0 XSD checks)."""

from __future__ import annotations

from pathlib import Path

import pytest
from lxml import etree as ET

from symscore.ops import serialize_musicxml, split_score
from symscore.orchestra_librarian import (
    apply_vide_cut,
    diff_score_vs_part,
    inspect_rehearsal_layer,
    propagate_concertmaster_bowings,
    strip_rehearsal_layer,
    tag_rehearsal_layer,
)
from symscore.orchestra_pro import convert_score_pitch_mode
from symscore.validator import parse_musicxml, validate_musicxml


def _musicxml40_xsd() -> ET.XMLSchema | None:
    schema_dir = Path(__file__).resolve().parents[2] / "gm_v2_native" / "MuseScore" / "src" / "importexport" / "musicxml" / "schema"
    xsd_path = schema_dir / "musicxml.xsd"
    if not xsd_path.is_file():
        return None

    class _LocalResolver(ET.Resolver):
        def resolve(self, url, id, context):  # noqa: ANN001, A002
            cand = schema_dir / Path(url.split("/")[-1]).name
            return self.resolve_filename(str(cand), context) if cand.is_file() else None

    parser = ET.XMLParser()
    parser.resolvers.add(_LocalResolver())
    return ET.XMLSchema(ET.parse(str(xsd_path), parser))


def _assert_xsd(xml_bytes: bytes, label: str) -> None:
    assert validate_musicxml(xml_bytes).error_count == 0, label
    schema = _musicxml40_xsd()
    if schema is not None:
        doc = ET.fromstring(xml_bytes)
        assert schema.validate(doc), f"MusicXML 4.0 XSD failed ({label}): {list(schema.error_log)[:5]}"


def _make_string_and_wind_score() -> bytes:
    """Build an 8-bar 3-part orchestral score:
    - P1: Violin I (marked with down-bow, up-bow, staccato, fingering, balanced slur across beats 2-3, rehearsal A)
    - P2: Violin II (same rhythm in bars 1-4; DIFFERENT rhythm [half+half] in bars 5-8 to test rhythm alignment guard!)
    - P3: Clarinet in Bb (transposed -1/-2, key D=2 sharps, written D5=concert C5)
    """
    root = ET.Element("score-partwise", version="4.0")
    pl = ET.SubElement(root, "part-list")
    for pid, name in (("P1", "Violin I"), ("P2", "Violin II"), ("P3", "Clarinet in Bb")):
        sp = ET.SubElement(pl, "score-part", id=pid)
        ET.SubElement(sp, "part-name").text = name

    for pid in ("P1", "P2", "P3"):
        part = ET.SubElement(root, "part", id=pid)
        for m_no in range(1, 9):
            m = ET.SubElement(part, "measure", number=str(m_no))
            if m_no == 1:
                attr = ET.SubElement(m, "attributes")
                ET.SubElement(attr, "divisions").text = "2"
                ET.SubElement(ET.SubElement(attr, "key"), "fifths").text = "2" if pid == "P3" else "0"
                tm = ET.SubElement(attr, "time")
                ET.SubElement(tm, "beats").text = "4"
                ET.SubElement(tm, "beat-type").text = "4"
                cl = ET.SubElement(attr, "clef")
                ET.SubElement(cl, "sign").text = "G"
                ET.SubElement(cl, "line").text = "2"
                if pid == "P3":
                    tr = ET.SubElement(attr, "transpose")
                    ET.SubElement(tr, "diatonic").text = "-1"
                    ET.SubElement(tr, "chromatic").text = "-2"
                # Rehearsal mark A + mf dynamic
                d_reh = ET.SubElement(m, "direction", placement="above")
                ET.SubElement(ET.SubElement(d_reh, "direction-type"), "rehearsal").text = "A"
                d_dyn = ET.SubElement(m, "direction", placement="below")
                ET.SubElement(ET.SubElement(ET.SubElement(d_dyn, "direction-type"), "dynamics"), "mf")

            # Mid-score key change in bar 4 (used to verify Vi-de excise carries key forward!)
            if m_no == 4:
                a4 = ET.SubElement(m, "attributes")
                ET.SubElement(ET.SubElement(a4, "key"), "fifths").text = "3" if pid == "P3" else "1"

            if pid == "P2" and m_no >= 5:
                # Two half notes (different rhythm from Violin I's four quarters!)
                for step in ("E", "G"):
                    n = ET.SubElement(m, "note")
                    p = ET.SubElement(n, "pitch")
                    ET.SubElement(p, "step").text = step
                    ET.SubElement(p, "octave").text = "4"
                    ET.SubElement(n, "duration").text = "4"
                    ET.SubElement(n, "voice").text = "1"
                    ET.SubElement(n, "type").text = "half"
            else:
                steps = ("D", "E", "F", "G") if pid == "P3" else ("C", "D", "E", "F")
                if pid == "P1" and m_no == 3:
                    steps = ("F", "D", "E", "F")  # Matching F5 across bar 2->3 tie!
                for b_i, step in enumerate(steps):
                    n = ET.SubElement(m, "note")
                    p = ET.SubElement(n, "pitch")
                    ET.SubElement(p, "step").text = step
                    if pid == "P3" and step == "F":
                        ET.SubElement(p, "alter").text = "1"
                    ET.SubElement(p, "octave").text = "5" if pid != "P2" else "4"
                    ET.SubElement(n, "duration").text = "2"
                    # Tie across bar 2 -> bar 3 on Violin I (XSD order: <duration> -> <tie> -> <voice> -> <type> -> <notations>)
                    if pid == "P1" and m_no == 2 and b_i == 3:
                        ET.SubElement(n, "tie", type="start")
                    if pid == "P1" and m_no == 3 and b_i == 0:
                        ET.SubElement(n, "tie", type="stop")
                    ET.SubElement(n, "voice").text = "1"
                    ET.SubElement(n, "type").text = "quarter"

                    if pid == "P1" and m_no == 2 and b_i == 3:
                        nt = ET.SubElement(n, "notations")
                        ET.SubElement(nt, "tied", type="start")
                    if pid == "P1" and m_no == 3 and b_i == 0:
                        nt = ET.SubElement(n, "notations")
                        ET.SubElement(nt, "tied", type="stop")

                    # Principal bowings/articulations/fingerings/slur on Violin I bars 1 & 5
                    if pid == "P1" and m_no in (1, 5):
                        nt = ET.SubElement(n, "notations")
                        if b_i == 0:
                            tech = ET.SubElement(nt, "technical")
                            ET.SubElement(tech, "down-bow")
                            fg = ET.SubElement(tech, "fingering")
                            fg.text = "1"
                            art = ET.SubElement(nt, "articulations")
                            ET.SubElement(art, "accent")
                        elif b_i == 1:
                            ET.SubElement(nt, "slur", type="start", number="1")
                            tech = ET.SubElement(nt, "technical")
                            ET.SubElement(tech, "up-bow")
                        elif b_i == 2:
                            ET.SubElement(nt, "slur", type="stop", number="1")
                        elif b_i == 3:
                            art = ET.SubElement(nt, "articulations")
                            ET.SubElement(art, "staccato")
    return serialize_musicxml(root)


def test_errata_diff_concert_vs_transposed_zero_false_alarms_and_real_catches(tmp_path: Path) -> None:
    transposed_score = _make_string_and_wind_score()
    _assert_xsd(transposed_score, "base_v070")

    # Convert full score to Concert Pitch while extracting Clarinet in Bb as Transposed Part!
    concert_score, _ = convert_score_pitch_mode(transposed_score, "concert")
    split_parts = split_score(transposed_score, tmp_path / "parts")
    cl_part_bytes = split_parts[2].output_path.read_bytes()

    # 1. Concert-pitch score vs Transposed Bb Clarinet part MUST report ZERO false alarms!
    clean_rep = diff_score_vs_part(concert_score, cl_part_bytes)
    assert clean_rep.part_id == "P3"
    assert len(clean_rep.items) == 0, f"Unexpected false alarms: {clean_rep.to_dict()}"

    # 2. Introduce real rehearsal-stopping errata into Clarinet part:
    #    - wrong accidental in bar 2 (P0 pitch)
    #    - missing dynamic mf in bar 1 (P1 dynamics)
    #    - missing rehearsal mark A in bar 1 (P0 rehearsal_mark)
    cl_root = parse_musicxml(cl_part_bytes)
    # Remove rehearsal mark A & dynamic mf in bar 1
    m1 = cl_root.find("./part/measure[@number='1']")
    for d in list(m1.findall("./direction")):
        m1.remove(d)
    # Corrupt note 1 pitch in bar 2 (D5 -> Eb5)
    n2 = cl_root.find("./part/measure[@number='2']/note[1]/pitch")
    n2.find("step").text = "E"
    ET.SubElement(n2, "alter").text = "-1"
    # Add extra up-bow in bar 3 (P2 articulation_bowing)
    n3 = cl_root.find("./part/measure[@number='3']/note[1]")
    ET.SubElement(ET.SubElement(ET.SubElement(n3, "notations"), "technical"), "up-bow")

    dirty_rep = diff_score_vs_part(concert_score, serialize_musicxml(cl_root))
    cats = {it.category for it in dirty_rep.items}
    assert "rehearsal_mark" in cats
    assert "dynamics" in cats
    assert "pitch" in cats
    assert "articulation_bowing" in cats
    assert dirty_rep.counts_by_severity["P0"] >= 2
    assert dirty_rep.counts_by_severity["P1"] >= 1
    assert dirty_rep.counts_by_severity["P2"] >= 1
    md = dirty_rep.to_markdown()
    assert "Clarinet in Bb" in md and "P0" in md


def test_concertmaster_bowing_propagation_respects_rhythm_alignment_and_xsd() -> None:
    score = _make_string_and_wind_score()
    propagated, meta = propagate_concertmaster_bowings(
        score,
        source_part_id="P1",
        target_part_ids=["P2"],
        include_bowings=True,
        include_articulations=True,
        include_fingerings=True,
        include_slurs=True,
        require_same_duration=True,
        tag_as_rehearsal_layer=True,
    )
    _assert_xsd(propagated, "propagated_bowings")

    # Bar 1: Violin II matches Violin I's quarter-note rhythm -> down-bow, up-bow, fingering, accent, staccato, slur ALL copied!
    root = parse_musicxml(propagated)
    p2_m1 = root.find("./part[@id='P2']/measure[@number='1']")
    assert p2_m1.find("./note[1]/notations/technical/down-bow") is not None
    assert p2_m1.find("./note[1]/notations/technical/fingering").text == "1"
    assert p2_m1.find("./note[1]/notations/articulations/accent") is not None
    assert p2_m1.find("./note[2]/notations/technical/up-bow") is not None
    assert p2_m1.find("./note[2]/notations/slur[@type='start']") is not None
    assert p2_m1.find("./note[3]/notations/slur[@type='stop']") is not None
    assert p2_m1.find("./note[4]/notations/articulations/staccato") is not None

    # Bar 5: Violin II has half notes (different duration from Violin I's quarters) -> MUST NOT blindly copy!
    p2_m5 = root.find("./part[@id='P2']/measure[@number='5']")
    assert p2_m5.find(".//down-bow") is None
    assert p2_m5.find(".//slur") is None
    assert meta["notes_skipped_rhythm"] >= 2
    assert meta["bowings_copied"] == 2
    assert meta["slurs_copied"] == 1

    # Verify non-destructive Rehearsal Layer inspection & spotless Urtext stripping!
    info = inspect_rehearsal_layer(propagated)
    assert info["total_rehearsal_layer_items"] >= 5  # technical + articulations wrappers + 2 slur endpoints
    urtext_bytes, s_meta = strip_rehearsal_layer(propagated)
    _assert_xsd(urtext_bytes, "urtext_stripped")
    assert s_meta["removed_rehearsal_layer_items"] == info["total_rehearsal_layer_items"]
    # Target Violin II is back to spotless Urtext while Violin I's original markings remain untouched!
    u_root = parse_musicxml(urtext_bytes)
    assert u_root.find("./part[@id='P2']//down-bow") is None
    assert u_root.find("./part[@id='P1']/measure[@number='1']//down-bow") is not None


def test_vide_cut_mark_and_excise_preserve_numbers_carry_key_and_clean_ties() -> None:
    score = _make_string_and_wind_score()

    # 1. Non-destructive Vi-de markings (idempotent)
    marked, m_meta = apply_vide_cut(score, start_bar=3, end_bar=5, mode="mark", cut_id="A")
    _assert_xsd(marked, "vide_mark")
    assert m_meta["remaining_measures"] == 8
    m_root = parse_musicxml(marked)
    assert len([w for w in m_root.findall(".//direction-type/words") if w.text == "Vi–"]) == 3
    assert len([w for w in m_root.findall(".//direction-type/words") if w.text == "–de"]) == 3

    # Re-running same cut_id is idempotent (still 3 Vi– and 3 –de, not 6!)
    marked2, _ = apply_vide_cut(marked, start_bar=3, end_bar=5, mode="mark", cut_id="A")
    _assert_xsd(marked2, "vide_mark_idem")
    assert len([w for w in parse_musicxml(marked2).findall(".//direction-type/words") if w.text == "Vi–"]) == 3

    # 2. Performing-copy excision of bars 3..5:
    #    - Surviving bars stay numbered [1, 2, 6, 7, 8] (bar 6 NOT renumbered to 3!)
    #    - Key change in excised bar 4 (fifths=1 for strings, fifths=3 for Bb Clarinet) carried forward onto bar 6!
    #    - Dangling tie exiting bar 2 into excised bar 3 cleanly stripped with warning!
    excised, e_meta = apply_vide_cut(score, start_bar=3, end_bar=5, mode="excise", cut_id="A")
    _assert_xsd(excised, "vide_excise")
    assert e_meta["surviving_measure_numbers"] == ["1", "2", "6", "7", "8"]
    assert e_meta["dangling_ties_cleaned"] >= 1
    assert e_meta["carried_attributes"] >= 3
    ex_root = parse_musicxml(excised)
    assert ex_root.findtext("./part[@id='P1']/measure[@number='6']/attributes/key/fifths") == "1"
    assert ex_root.findtext("./part[@id='P3']/measure[@number='6']/attributes/key/fifths") == "3"
    assert ex_root.find("./part[@id='P1']/measure[@number='2']//tie[@type='start']") is None


def test_tag_rehearsal_layer_diffs_against_urtext_baseline_and_strips_cleanly() -> None:
    urtext = _make_string_and_wind_score()
    edited_root = parse_musicxml(urtext)
    # Conductor adds a rehearsal pencil reminder "Watch stick!" + crescendo wedge + down-bow in bar 2 of Violin II
    m2 = edited_root.find("./part[@id='P2']/measure[@number='2']")
    d = ET.Element("direction", placement="above")
    ET.SubElement(ET.SubElement(d, "direction-type"), "words").text = "Watch stick!"
    m2.insert(0, d)
    n1 = m2.find("./note[1]")
    ET.SubElement(ET.SubElement(ET.SubElement(n1, "notations"), "technical"), "down-bow")

    tagged, t_meta = tag_rehearsal_layer(serialize_musicxml(edited_root), urtext)
    _assert_xsd(tagged, "rehearsal_tagged")
    assert t_meta["newly_tagged_directions"] == 1
    assert t_meta["newly_tagged_technical"] == 1
    assert t_meta["total_rehearsal_layer_items"] == 2

    # Strip rehearsal layer -> "Watch stick!" & bar-2 down-bow gone; Urtext rehearsal mark A & mf preserved!
    clean_out, s_meta = strip_rehearsal_layer(tagged)
    _assert_xsd(clean_out, "rehearsal_stripped_urtext")
    assert s_meta["removed_rehearsal_layer_items"] == 2
    c_root = parse_musicxml(clean_out)
    assert "Watch stick!" not in [w.text for w in c_root.findall(".//words")]
    assert c_root.findtext("./part[@id='P2']/measure[@number='1']//rehearsal") == "A"
    assert c_root.find("./part[@id='P2']/measure[@number='1']//dynamics/mf") is not None


def test_blind_review_regressions_internal_ties_sibling_cuts_dynamics_and_comments() -> None:
    # B02: Internal syncopation tie inside prev_m (beats 2->3) MUST survive when excising bars 3..5,
    # while cross-cut tie (beat 4 -> bar 3) IS cleaned!
    root = parse_musicxml(_make_string_and_wind_score())
    m2_notes = root.findall("./part[@id='P1']/measure[@number='2']/note")
    # Make beats 2 & 3 both D5 and tie them internally inside bar 2
    m2_notes[2].find("./pitch/step").text = "D"
    m2_notes[1].insert(2, ET.Element("tie", type="start"))
    m2_notes[2].insert(2, ET.Element("tie", type="stop"))
    ET.SubElement(ET.SubElement(m2_notes[1], "notations"), "tied", type="start")
    ET.SubElement(ET.SubElement(m2_notes[2], "notations"), "tied", type="stop")
    # Also add an XML comment at top of score to verify B01 comment-safety
    root.insert(0, ET.Comment("Urtext source"))
    excised, _ = apply_vide_cut(serialize_musicxml(root), start_bar=3, end_bar=5, mode="excise", cut_id="Cut 1")
    _assert_xsd(excised, "excised_internal_tie")
    ex_m2_notes = parse_musicxml(excised).findall("./part[@id='P1']/measure[@number='2']/note")
    assert ex_m2_notes[1].find("./tie[@type='start']") is not None
    assert ex_m2_notes[2].find("./tie[@type='stop']") is not None
    assert ex_m2_notes[3].find("./tie[@type='start']") is None

    # B04: Re-running cut_id="1" MUST NOT delete sibling cut_id="1-A"
    marked_a, _ = apply_vide_cut(_make_string_and_wind_score(), start_bar=6, end_bar=7, mode="mark", cut_id="1-A")
    marked_both, _ = apply_vide_cut(marked_a, start_bar=2, end_bar=3, mode="mark", cut_id="1")
    marked_both2, _ = apply_vide_cut(marked_both, start_bar=2, end_bar=3, mode="mark", cut_id="1")
    _assert_xsd(marked_both2, "sibling_cuts")
    vi_words = [w for w in parse_musicxml(marked_both2).findall(".//direction-type/words") if w.text == "Vi–"]
    assert len(vi_words) == 6  # 3 parts x 2 distinct cuts preserved!

    # B09: Adding `ff` dynamic in bar 1 (which already has Urtext `mf`) MUST be tagged onto rehearsal layer (no collision!)
    urtext = _make_string_and_wind_score()
    ed = parse_musicxml(urtext)
    m1 = ed.find("./part[@id='P2']/measure[@number='1']")
    d_ff = ET.Element("direction", placement="below")
    ET.SubElement(ET.SubElement(ET.SubElement(d_ff, "direction-type"), "dynamics"), "ff")
    m1.append(d_ff)
    tagged, t_meta = tag_rehearsal_layer(serialize_musicxml(ed), urtext)
    _assert_xsd(tagged, "ff_vs_mf_tagged")
    assert t_meta["newly_tagged_directions"] == 1
    stripped, _ = strip_rehearsal_layer(tagged)
    _assert_xsd(stripped, "ff_vs_mf_stripped")
    s_root = parse_musicxml(stripped)
    assert s_root.find("./part[@id='P2']/measure[@number='1']//dynamics/ff") is None
    assert s_root.find("./part[@id='P2']/measure[@number='1']//dynamics/mf") is not None


def test_codex_round1_regressions_lib01_to_lib19() -> None:
    # LIB01: <listen> child on <note> must remain AFTER newly inserted <notations> (MusicXML 4.0 XSD!)
    base = parse_musicxml(_make_string_and_wind_score())
    p2_n1 = base.find("./part[@id='P2']/measure[@number='1']/note[1]")
    lst = ET.SubElement(p2_n1, "listen")
    ET.SubElement(lst, "assess", type="yes")
    _assert_xsd(serialize_musicxml(base), "lib01_pre")
    prop_out, _ = propagate_concertmaster_bowings(
        serialize_musicxml(base), source_part_id="P1", target_part_ids=["P2"], tag_as_rehearsal_layer=True
    )
    _assert_xsd(prop_out, "lib01_post")

    # LIB02 + LIB03 + LIB04 + LIB05: chord sub-note dur/tie moved, notated <tied> only diff, wedge stop diff, beat-unit-dot diff
    s_root = parse_musicxml(_make_string_and_wind_score())
    p1_m1 = s_root.find("./part[@id='P1']/measure[@number='1']")
    # Add a chord tone on beat 1 with <tie> and <notations><tied>
    chord_n = ET.Element("note")
    ET.SubElement(chord_n, "chord")
    cp = ET.SubElement(chord_n, "pitch")
    ET.SubElement(cp, "step").text = "E"
    ET.SubElement(cp, "octave").text = "5"
    ET.SubElement(chord_n, "duration").text = "2"
    ET.SubElement(chord_n, "tie", type="start")
    ET.SubElement(chord_n, "voice").text = "1"
    ET.SubElement(chord_n, "type").text = "quarter"
    ET.SubElement(ET.SubElement(chord_n, "notations"), "tied", type="start")
    p1_m1.insert(list(p1_m1).index(p1_m1.find("./note[1]")) + 1, chord_n)
    # Add wedge start + stop and dotted-quarter metronome
    d_w1 = ET.Element("direction")
    ET.SubElement(ET.SubElement(d_w1, "direction-type"), "wedge", type="crescendo", number="1")
    p1_m1.insert(1, d_w1)
    d_w2 = ET.Element("direction")
    ET.SubElement(ET.SubElement(d_w2, "direction-type"), "wedge", type="stop", number="1")
    p1_m1.append(d_w2)
    d_met = ET.Element("direction")
    met = ET.SubElement(ET.SubElement(d_met, "direction-type"), "metronome")
    ET.SubElement(met, "beat-unit").text = "quarter"
    ET.SubElement(met, "beat-unit-dot")
    ET.SubElement(met, "per-minute").text = "120"
    p1_m1.insert(1, d_met)
    score_bytes = serialize_musicxml(s_root)
    _assert_xsd(score_bytes, "lib02_05_score")

    # Mutate part copy: (a) move <tie> from chord E5 to main C5 (LIB02), (b) drop <tied> on E5 (LIB03),
    # (c) drop wedge stop (LIB04), (d) remove beat-unit-dot from metronome (LIB05)
    p_root = parse_musicxml(score_bytes)
    pm1 = p_root.find("./part[@id='P1']/measure[@number='1']")
    pm1_notes = pm1.findall("./note")
    # Move <tie> from chord note [1] to main note [0]
    t_el = pm1_notes[1].find("./tie")
    pm1_notes[1].remove(t_el)
    pm1_notes[0].insert(2, t_el)
    # Remove notated <tied> on chord note [1]
    td_el = pm1_notes[1].find("./notations/tied")
    td_el.getparent().remove(td_el)
    # Remove wedge stop direction
    for d in list(pm1.findall("./direction")):
        if d.find("./direction-type/wedge[@type='stop']") is not None:
            pm1.remove(d)
        dot = d.find("./direction-type/metronome/beat-unit-dot")
        if dot is not None:
            dot.getparent().remove(dot)
    rep = diff_score_vs_part(score_bytes, serialize_musicxml(p_root), part_id="P1")
    cats = {it.category for it in rep.items}
    assert "tie" in cats
    assert "notated_tie" in cats
    assert "dynamics" in cats
    assert "expression_tempo" in cats

    # LIB07: forbid destructive overwrite_existing + tag_as_rehearsal_layer
    with pytest.raises(ValueError, match="overwrite_existing"):
        propagate_concertmaster_bowings(
            _make_string_and_wind_score(),
            source_part_id="P1",
            target_part_ids=["P2"],
            overwrite_existing=True,
            tag_as_rehearsal_layer=True,
        )

    # LIB08 + LIB09: two unrelated slurs reusing number="1" + chord/voice-2 slur occupancy
    s89 = parse_musicxml(_make_string_and_wind_score())
    p2_m1 = s89.find("./part[@id='P2']/measure[@number='1']")
    p2_n = p2_m1.findall("./note")
    # Slur A: beat 1 -> beat 2 (num 1), Slur B: beat 3 -> beat 4 (num 1)
    # Violin I propagates beat 2 -> beat 3! Start of B / stop of A reuse num 1 on notes [1] & [2], must NOT be confused!
    # Wait: put Slur A: note[1] -> note[1]?? No: Slur A starts at note[0] stops at note[1]; Slur B starts at note[2] stops at note[3].
    # And put an active slur num=1 on a chord sub-note spanning note[0] -> note[3] so propagated slur MUST pick num=2!
    ET.SubElement(ET.SubElement(p2_n[0], "notations"), "slur", type="start", number="1")
    ET.SubElement(ET.SubElement(p2_n[3], "notations"), "slur", type="stop", number="1")
    # Also put slur num=2 starting at note[1] stopping at note[2]? No, test LIB08 explicitly:
    # Two separate slurs: note[1]->note[2] is NOT matched if note[1] starts slur#2 (->note[3]) and note[0]->note[2] stops slur#2?
    # Better: in bar 1, note[0]->note[2] (num=2) AND note[1]->note[3] (num=3), while source wants note[1]->note[2]!
    # With overwrite_existing=True, tag_as_rehearsal_layer=False: neither num=2 nor num=3 is exact match, so BOTH survive,
    # and the newly propagated slur MUST pick number="4" (avoiding active 1, 2, 3)!
    ET.SubElement(ET.SubElement(p2_n[0], "notations"), "slur", type="start", number="2")
    ET.SubElement(ET.SubElement(p2_n[2], "notations"), "slur", type="stop", number="2")
    ET.SubElement(ET.SubElement(p2_n[1], "notations"), "slur", type="start", number="3")
    ET.SubElement(ET.SubElement(p2_n[3], "notations"), "slur", type="stop", number="3")
    out89, _ = propagate_concertmaster_bowings(
        serialize_musicxml(s89),
        source_part_id="P1",
        target_part_ids=["P2"],
        overwrite_existing=True,
        tag_as_rehearsal_layer=False,
    )
    _assert_xsd(out89, "lib08_09")
    p2_m1_after = parse_musicxml(out89).find("./part[@id='P2']/measure[@number='1']")
    nums_at_n2 = {el.get("number") for el in p2_m1_after.findall("./note[2]/notations/slur[@type='start']")}
    nums_at_n3 = {el.get("number") for el in p2_m1_after.findall("./note[3]/notations/slur[@type='stop']")}
    assert "3" in nums_at_n2 and "2" in nums_at_n3  # Unrelated slurs untouched!
    assert "4" in (nums_at_n2 & nums_at_n3)  # New slur avoided active numbers 1, 2, 3!

    # LIB10 + LIB11 + LIB14 + LIB15: cross-staff slur, direction with wedge+<sound>, multi-staff global vs per-staff key, transpose vs for-part
    s10 = parse_musicxml(_make_string_and_wind_score())
    p1 = s10.find("./part[@id='P1']")
    p1_ms = p1.findall("./measure")
    # Make P1 2-staff (insert <staves> BEFORE <clef> per MusicXML 4.0 XSD!) and add cross-staff slur
    a1 = p1_ms[0].find("./attributes")
    st_el = ET.Element("staves")
    st_el.text = "2"
    a1.insert(list(a1).index(a1.find("./clef")), st_el)
    ET.SubElement(p1_ms[1].find("./note[4]/notations"), "slur", type="start", number="5")
    n_m3 = p1_ms[2].find("./note[1]")
    ET.SubElement(n_m3, "staff").text = "2"
    ET.SubElement(n_m3.find("./notations"), "slur", type="stop", number="5")
    # Add wedge + <sound> inside one <direction> in bar 2 stopping in excised bar 3 (LIB11!)
    dw = ET.Element("direction")
    ET.SubElement(ET.SubElement(dw, "direction-type"), "wedge", type="crescendo", number="2")
    ET.SubElement(dw, "staff").text = "1"
    ET.SubElement(dw, "sound", dynamics="90")
    p1_ms[1].append(dw)
    dw_end = ET.Element("direction")
    ET.SubElement(ET.SubElement(dw_end, "direction-type"), "wedge", type="stop", number="2")
    p1_ms[2].append(dw_end)
    # In excised bar 4: global <key><fifths>1</fifths></key> already exists; in surviving bar 6 put <key number="1"><fifths>-2</fifths></key>
    # Staff 2 must still inherit fifths=1 as <key number="2"> (LIB14!)
    a6 = ET.Element("attributes")
    k6_s1 = ET.SubElement(a6, "key", number="1")
    ET.SubElement(k6_s1, "fifths").text = "-2"
    # Also on P3: put <for-part> in excised bar 4 and <transpose> in bar 6 to verify LIB15 never mixes transpose & for-part!
    p1_ms[5].insert(0, a6)
    p3_ms = s10.findall("./part[@id='P3']/measure")
    fp4 = ET.SubElement(p3_ms[3].find("./attributes"), "for-part")
    pt4 = ET.SubElement(fp4, "part-transpose")
    ET.SubElement(pt4, "diatonic").text = "-1"
    ET.SubElement(pt4, "chromatic").text = "-2"
    a6_p3 = ET.Element("attributes")
    tr6 = ET.SubElement(a6_p3, "transpose")
    ET.SubElement(tr6, "diatonic").text = "-2"
    ET.SubElement(tr6, "chromatic").text = "-3"
    p3_ms[5].insert(0, a6_p3)
    exc10, _ = apply_vide_cut(serialize_musicxml(s10), start_bar=3, end_bar=5, mode="excise", cut_id="X")
    _assert_xsd(exc10, "lib10_11_14_15")
    ex_root = parse_musicxml(exc10)
    # LIB10: cross-staff slur start in bar 2 cleaned
    assert ex_root.find("./part[@id='P1']/measure[@number='2']//slur[@number='5']") is None
    # LIB11: wedge direction removed cleanly, <sound dynamics="90"/> hoisted to bar 2!
    assert ex_root.find("./part[@id='P1']/measure[@number='2']/sound[@dynamics='90']") is not None
    # LIB14: bar 6 has key number="1" (-2) AND carried key number="2" (1)
    assert ex_root.findtext("./part[@id='P1']/measure[@number='6']/attributes/key[@number='1']/fifths") == "-2"
    assert ex_root.findtext("./part[@id='P1']/measure[@number='6']/attributes/key[@number='2']/fifths") == "1"
    # LIB15: P3 bar 6 has ONLY <transpose>, NOT <for-part>
    assert ex_root.find("./part[@id='P3']/measure[@number='6']/attributes/transpose") is not None
    assert ex_root.find("./part[@id='P3']/measure[@number='6']/attributes/for-part") is None

    # LIB12 + LIB13: part IDs with underscores and colliding special chars (P_1 vs P-1) marked twice cleanly
    s12 = parse_musicxml(_make_string_and_wind_score())
    sps = s12.findall("./part-list/score-part")
    ps = s12.findall("./part")
    for sp, p, new_id in zip(sps, ps, ("P_1", "P-1", "P.1")):
        sp.set("id", new_id)
        p.set("id", new_id)
    mk1, _ = apply_vide_cut(serialize_musicxml(s12), start_bar=2, end_bar=3, mode="mark", cut_id="Cut_A")
    mk2, _ = apply_vide_cut(mk1, start_bar=2, end_bar=3, mode="mark", cut_id="Cut_A")
    _assert_xsd(mk2, "lib12_13")
    assert len([w for w in parse_musicxml(mk2).findall(".//direction-type/words") if w.text == "Vi–"]) == 3

    # LIB16 + LIB17 + LIB18 + LIB19:
    # - LIB16: <part id="gm-reh-part"> must NEVER be deleted by strip_rehearsal_layer!
    # - LIB17: adding duplicate mf at beat 3 of bar 1 (Urtext has mf at beat 1) must tag ONLY beat 3 mf!
    # - LIB18: adding a <direction-type><words> into existing Urtext <direction> with <sound> splits cleanly!
    # - LIB19: adding articulation on a chord sub-note + a new paired slur in bar 2 must be tagged & stripped!
    urtext_r = parse_musicxml(_make_string_and_wind_score())
    urtext_r.find("./part-list/score-part[@id='P2']").set("id", "gm-reh-part")
    urtext_r.find("./part[@id='P2']").set("id", "gm-reh-part")
    # Add a chord note to bar 2 note 1 of Urtext + <sound> on bar 1 mf direction
    u_m1_dyn = urtext_r.find("./part[@id='gm-reh-part']/measure[@number='1']/direction[2]")
    ET.SubElement(u_m1_dyn, "sound", dynamics="75")
    u_m2 = urtext_r.find("./part[@id='gm-reh-part']/measure[@number='2']")
    cn = ET.Element("note")
    ET.SubElement(cn, "chord")
    cnp = ET.SubElement(cn, "pitch")
    ET.SubElement(cnp, "step").text = "G"
    ET.SubElement(cnp, "octave").text = "4"
    ET.SubElement(cn, "duration").text = "2"
    ET.SubElement(cn, "voice").text = "1"
    ET.SubElement(cn, "type").text = "quarter"
    u_m2.insert(1, cn)
    urtext_bytes = serialize_musicxml(urtext_r)
    _assert_xsd(urtext_bytes, "lib16_19_urtext")

    ed_r = parse_musicxml(urtext_bytes)
    # LIB18: add <direction-type><words> into existing mf+<sound> direction in bar 1
    ed_m1 = ed_r.find("./part[@id='gm-reh-part']/measure[@number='1']")
    ed_m1_dyn = ed_m1.find("./direction[2]")
    ET.SubElement(ET.SubElement(ed_m1_dyn, "direction-type"), "words").text = "espress."
    # LIB17: add another mf at END of bar 1 (different beat!)
    d_late_mf = ET.Element("direction", placement="below")
    ET.SubElement(ET.SubElement(ET.SubElement(d_late_mf, "direction-type"), "dynamics"), "mf")
    ed_m1.append(d_late_mf)
    # LIB19: add staccato on chord sub-note [1] AND a new paired slur from note[0] -> note[2] in bar 2
    ed_m2_notes = ed_r.findall("./part[@id='gm-reh-part']/measure[@number='2']/note")
    ET.SubElement(ET.SubElement(ET.SubElement(ed_m2_notes[1], "notations"), "articulations"), "staccato")
    ET.SubElement(ET.SubElement(ed_m2_notes[0], "notations"), "slur", type="start", number="1")
    ET.SubElement(ET.SubElement(ed_m2_notes[2], "notations"), "slur", type="stop", number="1")

    tagged_16, meta_16 = tag_rehearsal_layer(serialize_musicxml(ed_r), urtext_bytes)
    _assert_xsd(tagged_16, "lib16_19_tagged")
    assert meta_16["newly_tagged_directions"] == 2
    assert meta_16["newly_tagged_articulations"] == 1
    assert meta_16["newly_tagged_slurs"] == 1

    stripped_16, _ = strip_rehearsal_layer(tagged_16)
    _assert_xsd(stripped_16, "lib16_19_stripped")
    sr = parse_musicxml(stripped_16)
    # LIB16: part still exists!
    assert sr.find("./part[@id='gm-reh-part']") is not None
    # LIB17 + LIB18: original beat-1 mf + <sound dynamics="75"/> preserved; added espress. and late mf removed!
    m1_after = sr.find("./part[@id='gm-reh-part']/measure[@number='1']")
    assert len(m1_after.findall(".//dynamics/mf")) == 1
    assert m1_after.find(".//sound[@dynamics='75']") is not None
    assert "espress." not in [w.text for w in m1_after.findall(".//words")]
    # LIB19: chord sub-note staccato and added slur cleanly removed!
    m2_after = sr.find("./part[@id='gm-reh-part']/measure[@number='2']")
    assert m2_after.find(".//staccato") is None
    assert m2_after.find(".//slur") is None


def test_native_musescore_roundtrip_rehearsal_color_vide_dedup_and_part_matching() -> None:
    # B1: MuseScore 4 strips id="gm-reh-*" on export while preserving color="#1E40AF" on leaf markings!
    score = _make_string_and_wind_score()
    prop, _ = propagate_concertmaster_bowings(
        score, source_part_id="P1", target_part_ids=["P2"], tag_as_rehearsal_layer=True
    )
    ms_roundtrip = parse_musicxml(prop)
    # B1 (Pass B): Simulate MS4 stripping BOTH id="gm-reh-*" AND color on <slur type="stop"> and <wedge type="stop">!
    # Adding a colored rehearsal wedge to P2 bar 1 (start colored, stop uncolored) and removing color from propagated slur stops:
    p2_m1_rt = ms_roundtrip.find("./part[@id='P2']/measure[@number='1']")
    w_start = ET.Element("direction", placement="below")
    ET.SubElement(ET.SubElement(w_start, "direction-type"), "wedge", type="crescendo", number="1", color="#1E40AF")
    w_stop = ET.Element("direction", placement="below")
    ET.SubElement(ET.SubElement(w_stop, "direction-type"), "wedge", type="stop", number="1")  # MS4 drops color on stop!
    p2_m1_rt.insert(0, w_start)
    p2_m1_rt.append(w_stop)
    for sl in ms_roundtrip.findall("./part[@id='P2']//slur[@type='stop']"):
        sl.attrib.pop("color", None)  # MS4 drops color on <slur type="stop">!

    for el in ms_roundtrip.iter():
        if isinstance(el.tag, str) and (el.get("id") or "").startswith("gm-reh-"):
            del el.attrib["id"]
    ms_bytes = serialize_musicxml(ms_roundtrip)
    insp = inspect_rehearsal_layer(ms_bytes)
    assert insp["total_rehearsal_layer_items"] >= 7
    stripped, s_meta = strip_rehearsal_layer(ms_bytes)
    _assert_xsd(stripped, "b1_ms4_color_stripped")
    assert s_meta["removed_rehearsal_layer_items"] == insp["total_rehearsal_layer_items"]
    stripped_root = parse_musicxml(stripped)
    assert stripped_root.find("./part[@id='P2']//down-bow") is None
    assert stripped_root.find("./part[@id='P2']//slur") is None  # Zero orphaned <slur type="stop"/>!
    assert stripped_root.find("./part[@id='P2']//wedge") is None  # Zero orphaned <wedge type="stop"/>!
    assert stripped_root.find("./part[@id='P1']//down-bow") is not None

    # B2 (Pass B): Reordered parts with swapped P1/P2 IDs align by normalized <part-name> instead of silent wrong ID!
    swapped = parse_musicxml(score)
    sp_list = swapped.findall("./part-list/score-part")
    pt_list = swapped.findall("./part")
    # Swap P1 (Violin I) and P2 (Violin II) in both part-list and part bodies, then renumber P1/P2
    pl_node = swapped.find("./part-list")
    pl_node.remove(sp_list[1])
    pl_node.insert(0, sp_list[1])
    swapped.remove(pt_list[1])
    swapped.insert(swapped.index(pt_list[0]), pt_list[1])
    for new_i, (sp_i, pt_i) in enumerate(zip(swapped.findall("./part-list/score-part"), swapped.findall("./part")), start=1):
        sp_i.set("id", f"P{new_i}")
        pt_i.set("id", f"P{new_i}")
    # Now swapped P1 is Violin II (no bowings) and swapped P2 is Violin I (has Urtext bowings) -> 0 new tags!
    tagged_swap, meta_swap = tag_rehearsal_layer(serialize_musicxml(swapped), score)
    _assert_xsd(tagged_swap, "b2_swapped_parts")
    assert meta_swap["total_rehearsal_layer_items"] == 0

    # A8: .mxl ZIP bomb exceeding 1 MiB manifest cap rejected cleanly as MalformedMusicXML
    import io as _io
    import zipfile as _zf
    from symscore.validator import MalformedMusicXML

    bomb_buf = _io.BytesIO()
    with _zf.ZipFile(bomb_buf, "w", compression=_zf.ZIP_DEFLATED) as zf:
        zf.writestr("META-INF/container.xml", b" " * (1024 * 1024 + 64))
    try:
        parse_musicxml(bomb_buf.getvalue())
        raise AssertionError("Expected MalformedMusicXML on oversized .mxl container.xml")
    except MalformedMusicXML:
        pass

    # B2: tag_rehearsal_layer aligns MuseScore P1..Pn export against external Urtext with non-P1..Pn IDs!
    urtext_ext = parse_musicxml(score)
    for idx, (sp, pt) in enumerate(zip(urtext_ext.findall("./part-list/score-part"), urtext_ext.findall("./part"))):
        ext_id = f"Part_{idx + 10}"
        sp.set("id", ext_id)
        pt.set("id", ext_id)
    edited_p = parse_musicxml(score)
    m1 = edited_p.find("./part[@id='P2']/measure[@number='1']")
    d = ET.Element("direction", placement="above")
    ET.SubElement(ET.SubElement(d, "direction-type"), "words").text = "sul tasto"
    m1.insert(0, d)
    tagged_b2, meta_b2 = tag_rehearsal_layer(serialize_musicxml(edited_p), serialize_musicxml(urtext_ext))
    _assert_xsd(tagged_b2, "b2_nonseq_ids")
    assert meta_b2["newly_tagged_directions"] == 1

    # B3: Vi-de mark dedups cleanly even after MuseScore strips direction@id
    marked, _ = apply_vide_cut(score, start_bar=3, end_bar=5, mode="mark", cut_id="1")
    mk_r = parse_musicxml(marked)
    for el in mk_r.iter():
        if isinstance(el.tag, str) and (el.get("id") or "").startswith("gm-vide-"):
            del el.attrib["id"]
    marked_again, _ = apply_vide_cut(serialize_musicxml(mk_r), start_bar=3, end_bar=5, mode="mark", cut_id="1")
    _assert_xsd(marked_again, "b3_vide_ms4_dedup")
    assert len([w for w in parse_musicxml(marked_again).findall(".//direction-type/words") if w.text == "Vi–"]) == 3

    # B4: Auto-match normalizes ♭ -> b AND refuses silent mismatch to P1 when part name conflicts!
    cl_part = parse_musicxml(score)
    for sp in list(cl_part.findall("./part-list/score-part")):
        if sp.get("id") != "P3":
            sp.getparent().remove(sp)
    for pt in list(cl_part.findall("./part")):
        if pt.get("id") != "P3":
            pt.getparent().remove(pt)
    cl_part.find("./part-list/score-part").set("id", "P1")
    cl_part.find("./part").set("id", "P1")
    cl_part.find("./part-list/score-part/part-name").text = "Clarinet in B\u266d"
    rep_b4 = diff_score_vs_part(score, serialize_musicxml(cl_part))
    assert rep_b4.part_id == "P3" and len(rep_b4.items) == 0

    cl_part.find("./part-list/score-part/part-name").text = "Unknown Soloist"
    try:
        diff_score_vs_part(score, serialize_musicxml(cl_part))
        raise AssertionError("Expected ValueError refusing silent P1 mismatch")
    except ValueError as exc:
        assert "auto-match" in str(exc)
