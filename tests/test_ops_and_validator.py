"""Tests for orchestral MusicXML validation, split, merge, transpose, markings, and OMR repair."""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from lxml import etree

from symscore.omr import repair_omr_musicxml
from symscore.ops import (
    ScoreAlignmentError,
    convert_clef,
    merge_parts,
    normalize_markings,
    serialize_musicxml,
    split_score,
    transpose_score,
)
from symscore.validator import parse_musicxml, validate_musicxml
from tests.fixtures import (
    build_orchestral_full_score,
    build_pickup_and_cadenza_score,
    build_violin_part_with_cues,
)


def test_validate_orchestral_full_score_passes_cleanly() -> None:
    xml = build_orchestral_full_score()
    report = validate_musicxml(xml)
    assert report.valid, f"Unexpected errors: {report.issues}"
    assert len(report.part_summaries) == 5
    v1 = next(p for p in report.part_summaries if p.part_name == "Violin I")
    assert v1.resolved_instrument == "violin_1"
    assert len(v1.normalized_markings) == 2
    v2 = next(p for p in report.part_summaries if p.part_name == "Violin II")
    assert v2.divisi_measures == ["2"]
    assert v2.multi_voice_measures == ["2"]


def test_validate_classical_exceptions_pickup_and_cadenza() -> None:
    xml = build_pickup_and_cadenza_score()
    report = validate_musicxml(xml)
    assert report.valid, f"Pickup/cadenza falsely flagged as error: {report.issues}"
    codes = {i.code for i in report.issues}
    assert "pickup_or_implicit_measure" in codes
    assert "cadenza_irregular_duration" in codes
    assert "complementary_final_measure" in codes


def test_malformed_time_values_are_not_valid_pickups_or_full_rest_exemptions():
    for body, code in [
        ("<note><rest/><duration>0</duration></note>", "invalid_duration"),
        ("<note><rest measure='yes'/></note>", "invalid_duration"),
        ("<backup><duration>1</duration></backup><note><rest/><duration>4</duration></note>", "backup_before_measure"),
        ("<forward><duration>-2</duration></forward><note><rest/><duration>4</duration></note>", "invalid_duration"),
        ("<note><chord/><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration></note>", "orphan_chord"),
        ("<attributes><divisions>0</divisions></attributes><note><rest/><duration>4</duration></note>", "invalid_divisions"),
        ("<note><duration>4</duration></note>", "invalid_pitch"),
        ("<note><rest/><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration></note>", "invalid_pitch"),
        ("<note><pitch><step>H</step><octave>4</octave></pitch><duration>4</duration></note>", "invalid_pitch"),
    ]:
        raw = f"<score-partwise><part id='P1'><measure number='0'>{body}</measure></part></score-partwise>".encode()
        result = validate_musicxml(raw)
        assert not result.valid and any(i.code == code and i.measure_number == "0" and i.severity == "error"
                                        for i in result.issues), (code, result.issues)


def test_duplicate_ids_are_not_editable_and_explicit_repair_retains_part_names():
    from symscore.editor import get_measure_detail
    from symscore.validator import repair_malformed_musicxml

    invalid = b"""<score-partwise>
      <part-list><score-part id="P1"><part-name>Flute</part-name></score-part>
      <score-part id="P1"><part-name>Cello</part-name></score-part></part-list>
      <part id="P1"><measure number="1"><note><rest/><duration>4</duration></note></measure></part>
      <part id="P1"><measure number="1"><note><unpitched><display-step>C</display-step>
      <display-octave>4</display-octave></unpitched><duration>4</duration></note></measure></part>
    </score-partwise>"""
    with pytest.raises(ValueError, match="声部"):
        get_measure_detail(invalid, "P1", "1")
    fixed, notes = repair_malformed_musicxml(invalid)
    doc = parse_musicxml(fixed)
    assert doc.xpath("part/@id") == doc.xpath("part-list/score-part/@id") == ["P1", "P2"]
    assert doc.xpath("part-list/score-part/part-name/text()") == ["Flute", "Cello"]
    assert any("P2" in line for line in notes) and validate_musicxml(fixed).valid


def test_mid_bar_divisions_and_combined_meter_follow_the_event_order():
    music = b"""<score-partwise><part id="P1"><measure number="1">
    <attributes><divisions>2</divisions><time><beats>2</beats><beat-type>4</beat-type>
    <beats>3</beats><beat-type>8</beat-type></time></attributes>
    <note><rest/><duration>4</duration></note>
    <attributes><divisions>4</divisions></attributes><note><rest/><duration>6</duration></note>
    </measure><measure number="2"><note><rest/><duration>14</duration></note></measure></part></score-partwise>"""
    result = validate_musicxml(music)
    assert result.valid and not result.issues, result.issues
    from symscore.editor import get_measure_detail

    for bar in ("1", "2"):
        detail = get_measure_detail(music, "P1", bar)
        assert detail["time_sig"] == "2/4+3/8"
        assert detail["expected_quarters"] == detail["actual_quarters"] == 3.5
        assert [n["duration_quarters"] for n in detail["notes"]] == ([2, 1.5] if bar == "1" else [3.5])


def test_staggered_first_bar_is_not_a_pickup_and_cannot_be_flattened():
    from symscore.editor import get_measure_detail, update_measure_notes

    xml = b"""<score-partwise><part id="P1"><measure number="1">
      <note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note>
      <backup><duration>2</duration></backup>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><voice>2</voice><type>half</type></note>
    </measure></part></score-partwise>"""
    detail = get_measure_detail(xml, "P1", "1")
    assert detail["actual_quarters"] == 4 and detail["movements"] == [{"before": 1, "resume": 2}]
    assert validate_musicxml(xml).valid
    notes = detail["notes"]
    notes[1]["type"] = "quarter"
    shorter = update_measure_notes(xml, "P1", "1", notes)
    issue, = validate_musicxml(shorter).issues
    assert (issue.voice, issue.severity, issue.code) == ("2", "error", "measure_duration_mismatch")
    assert get_measure_detail(shorter, "P1", "1")["movements"] == detail["movements"]
    with pytest.raises(ValueError, match="声部起点"):
        update_measure_notes(xml, "P1", "1", notes[1:])


def test_merge_preserves_combined_meter_and_handles_changed_units():
    score = b"""<score-partwise><part id="P1"><measure number="1">
    <attributes><divisions>2</divisions><time><beats>2</beats><beat-type>4</beat-type>
    <beats>3</beats><beat-type>8</beat-type></time></attributes>
    <note><rest/><duration>4</duration></note>
    <attributes><divisions>4</divisions></attributes><note><rest/><duration>6</duration></note>
    </measure></part></score-partwise>"""
    other = score.replace(b"<divisions>2", b"<divisions>4").replace(b"<duration>4", b"<duration>8")
    combined = parse_musicxml(merge_parts([score, other])[0])
    assert len(combined.findall("part")) == 2
    assert all([b.text for b in p.findall("measure/attributes/time/beats")] == ["2", "3"]
               for p in combined.findall("part"))
    rest = other[:other.index(b"<note>")] + b'<note><rest measure="yes"/><duration>14</duration></note></measure></part></score-partwise>'
    assert len(parse_musicxml(merge_parts([score, rest])[0]).findall("part")) == 2
    mismatch = other.replace(b"<beats>3</beats><beat-type>8", b"<beats>6</beats><beat-type>16")
    with pytest.raises(ScoreAlignmentError, match="Time signature timeline mismatch"):
        merge_parts([other, mismatch])


def test_validate_catches_real_duration_error_and_out_of_range_and_illegal_tie() -> None:
    xml = build_orchestral_full_score()
    root = parse_musicxml(xml)
    v1 = root.find("./part[@id='P4']")
    assert v1 is not None
    # Corrupt bar 3 duration (make whole note duration 6 instead of 8)
    m3 = v1.find("./measure[@number='3']")
    m3.find("./note/duration").text = "6"
    # Drop bar 1 first note to F3 (below Violin G3!) and add illegal tie to E5
    m1 = v1.find("./measure[@number='1']")
    notes = m1.findall("./note")
    notes[0].find("./pitch/step").text = "F"
    notes[0].find("./pitch/octave").text = "3"
    etree.SubElement(notes[0], "tie", type="start")
    etree.SubElement(notes[1], "tie", type="stop")

    corrupted = serialize_musicxml(root)
    report = validate_musicxml(corrupted)
    assert not report.valid
    codes = {i.code for i in report.issues}
    assert "measure_duration_mismatch" in codes
    assert "out_of_instrument_range" in codes
    assert "tie_pitch_mismatch" in codes

    # Verify OMR repair automatically downgrades the illegal tie into a slur!
    repaired, repairs = repair_omr_musicxml(corrupted)
    assert any("converted illegal tie" in r for r in repairs)
    rep_after = validate_musicxml(repaired)
    assert "tie_pitch_mismatch" not in {i.code for i in rep_after.issues}


def test_split_score_propagates_globals_multirests_and_divisi(tmp_path: Path) -> None:
    xml = build_orchestral_full_score()
    results = split_score(xml, tmp_path / "parts", split_divisi_voices=True)
    names = [r.part_name for r in results]
    # Violin II had 2 voices -> split into (1) and (2)
    assert "Violin I" in names
    assert "Violin II (1)" in names
    assert "Violin II (2)" in names

    # Check Violin II (1) received propagated Tempo (bar 1), Rehearsal A (bar 3), and 2-bar multi-rest (bars 3-4)
    v2_upper = next(r for r in results if r.part_name == "Violin II (1)")
    assert v2_upper.multimeasure_rest_groups == 1
    v2_root = parse_musicxml(v2_upper.output_path)
    assert v2_root.find(".//measure[@number='3']//rehearsal").text == "A"
    assert v2_root.find(".//measure[@number='3']//multiple-rest").text == "2"
    assert v2_root.find(".//measure[@number='1']//sound").get("tempo") == "120"
    # Bar 2 upper gets G4, lower gets E4
    assert v2_root.find(".//measure[@number='2']/note/pitch/step").text == "G"
    v2_lower = next(r for r in results if r.part_name == "Violin II (2)")
    v2_low_root = parse_musicxml(v2_lower.output_path)
    assert v2_low_root.find(".//measure[@number='2']/note/pitch/step").text == "E"

    # Check Horn in F multi-rest: bar 2 is rest, bar 3 has Rehearsal A -> must NOT merge bar 2 into bar 3-4!
    horn = next(r for r in results if r.part_name == "Horn in F")
    horn_root = parse_musicxml(horn.output_path)
    assert horn_root.find(".//measure[@number='2']//multiple-rest") is None
    assert horn_root.find(".//measure[@number='3']//multiple-rest").text == "2"


def test_merge_parts_sorts_strips_cues_brackets_and_concert_mode(tmp_path: Path) -> None:
    # Start by splitting Horn + Violin II, plus standalone Violin I with Flute cue notes
    split_res = split_score(build_orchestral_full_score(), tmp_path / "split")
    horn_p = next(r.output_path for r in split_res if r.part_name == "Horn in F")
    v2_p = next(r.output_path for r in split_res if r.part_name == "Violin II")
    v1_cue_p = tmp_path / "V1_cues.musicxml"
    v1_cue_p.write_bytes(build_violin_part_with_cues("Violin I"))

    # Pass intentionally scrambled order: Violin II, Violin I, Horn in F
    merged_bytes, meta = merge_parts(
        [v2_p, v1_cue_p, horn_p],
        tmp_path / "full_concert.musicxml",
        title="Merged Symphony",
        strip_cues=True,
        orchestral_sort=True,
        score_mode="concert",
        add_brackets=True,
    )
    assert meta["ordered_parts"] == ["Horn in F", "Violin I", "Violin II"]
    assert meta["cues_stripped"] == 2
    assert "Horn in F" in meta["concert_transposed_parts"]

    merged_root = parse_musicxml(merged_bytes)
    assert validate_musicxml(merged_root).valid
    # Horn in F written G4 (1 sharp) -> concert C4 (0 sharps)!
    horn_part = merged_root.find("./part[@id='P1']")
    assert horn_part.find(".//measure[@number='1']/attributes/key/fifths").text == "0"
    assert horn_part.find(".//measure[@number='1']/note/pitch/step").text == "C"
    assert horn_part.find(".//measure[@number='1']/note/pitch/octave").text == "4"
    # Violin I & II share strings family -> bracket part-group present
    assert merged_root.find("./part-list/part-group[@type='start']/group-symbol").text == "bracket"
    # Cues stripped from Violin I
    assert merged_root.find("./part[@id='P2']//cue") is None


def test_merge_parts_rejects_misaligned_measure_counts(tmp_path: Path) -> None:
    p1 = tmp_path / "a.musicxml"
    p2 = tmp_path / "b.musicxml"
    p1.write_bytes(build_violin_part_with_cues("Violin I"))
    # Remove bar 4 from p2
    r2 = parse_musicxml(build_violin_part_with_cues("Violin II"))
    part2 = r2.find("./part")
    part2.remove(part2.findall("./measure")[-1])
    p2.write_bytes(serialize_musicxml(r2))

    with pytest.raises(ScoreAlignmentError, match="mismatched measure counts"):
        merge_parts([p1, p2])


def test_transpose_preserves_percussion_bowings_and_harmonics() -> None:
    xml = build_orchestral_full_score()
    up_bytes = transpose_score(xml, "M2")
    root = parse_musicxml(up_bytes)
    assert validate_musicxml(root).valid

    # Violin I bar 1: G4 -> A4, bowing <down-bow/> intact
    v1_m1_n0 = root.find("./part[@id='P4']/measure[@number='1']/note[1]")
    assert v1_m1_n0.find("./pitch/step").text == "A"
    assert v1_m1_n0.find(".//down-bow") is not None
    # Violin I bar 4 artificial harmonic: G4+C5 -> A4+D5 (diamond notehead preserved!)
    v1_m4_notes = root.findall("./part[@id='P4']/measure[@number='4']/note")
    assert v1_m4_notes[0].find("./pitch/step").text == "A"
    assert v1_m4_notes[1].find("./pitch/step").text == "D"
    assert v1_m4_notes[1].find("notehead").text == "diamond"
    # Percussion unpitched note untouched
    perc = root.find("./part[@id='P3']/measure[@number='1']/note/unpitched/display-step")
    assert perc.text == "C"
    # Timpani key-signature-exempt stays 0 fifths while notes transpose up M2 (C3 -> D3)
    timp = root.find("./part[@id='P2']")
    assert timp.find("./measure[@number='1']/attributes/key/fifths").text == "0"
    assert timp.find("./measure[@number='1']/note[1]/pitch/step").text == "D"


def test_normalize_markings_zh_and_canonical() -> None:
    xml = build_orchestral_full_score()
    zh_bytes, changes_zh = normalize_markings(xml, mode="annotate_zh")
    assert len(changes_zh) == 3  # mit Dämpfer, am Steg, div.
    assert "mit Dämpfer (加弱音器)" in zh_bytes.decode("utf-8")
    assert "am Steg (靠近琴马奏)" in zh_bytes.decode("utf-8")

    canon_bytes, changes_c = normalize_markings(xml, mode="canonical")
    assert len(changes_c) >= 2
    assert "con sord." in canon_bytes.decode("utf-8")
    assert "sul pont." in canon_bytes.decode("utf-8")


@settings(max_examples=20, deadline=None)
@given(semitones=st.integers(min_value=-11, max_value=11))
def test_property_transpose_roundtrip_preserves_midi_and_validity(semitones: int) -> None:
    xml = build_orchestral_full_score()
    orig = parse_musicxml(xml)
    orig_v1_midis = _part_midis(orig.find("./part[@id='P4']"))

    shifted = transpose_score(xml, semitones)
    back = transpose_score(shifted, -semitones)
    back_root = parse_musicxml(back)
    assert validate_musicxml(back_root).valid
    assert _part_midis(back_root.find("./part[@id='P4']")) == orig_v1_midis


def test_convert_clef_treble_bass_alto_preserves_pitch_and_optional_octave() -> None:
    xml = build_orchestral_full_score()
    orig_root = parse_musicxml(xml)
    orig_v1_midis = _part_midis(orig_root.find("./part[@id='P4']"))

    # Treble -> Bass (exact sounding pitches unchanged!)
    bass_bytes, meta_b = convert_clef(xml, "bass", target_parts=["Violin I"])
    bass_root = parse_musicxml(bass_bytes)
    assert validate_musicxml(bass_root).valid
    assert meta_b["target_clef"] == "bass"
    assert bass_root.find("./part[@id='P4']/measure[@number='1']/attributes/clef/sign").text == "F"
    assert bass_root.find("./part[@id='P4']/measure[@number='1']/attributes/clef/line").text == "4"
    assert _part_midis(bass_root.find("./part[@id='P4']")) == orig_v1_midis

    # Bass -> Alto -> Treble round-trip
    alto_bytes, _ = convert_clef(bass_bytes, "alto", target_parts=["Violin I"])
    alto_root = parse_musicxml(alto_bytes)
    assert alto_root.find("./part[@id='P4']/measure[@number='1']/attributes/clef/sign").text == "C"
    assert alto_root.find("./part[@id='P4']/measure[@number='1']/attributes/clef/line").text == "3"
    assert _part_midis(alto_root.find("./part[@id='P4']")) == orig_v1_midis

    # Alto -> Treble +1 octave (+8va)
    tr_up_bytes, meta_up = convert_clef(alto_bytes, "treble", target_parts=["Violin I"], octave_shift=1)
    tr_up_root = parse_musicxml(tr_up_bytes)
    assert meta_up["shifted_notes"] == len(orig_v1_midis)
    assert _part_midis(tr_up_root.find("./part[@id='P4']")) == [m + 12 for m in orig_v1_midis]


def test_transpose_partial_measure_range_only() -> None:
    xml = build_orchestral_full_score()
    orig = parse_musicxml(xml)
    orig_bar1 = _part_midis(orig.find("./part[@id='P4']/measure[@number='1']"))
    orig_bar2 = _part_midis(orig.find("./part[@id='P4']/measure[@number='2']"))
    orig_bar3 = _part_midis(orig.find("./part[@id='P4']/measure[@number='3']"))

    # Shift ONLY bar 2 up by 1 octave (like shifting only Section B in Canon!)
    shifted = transpose_score(xml, "P8", target_parts=["Violin I"], measure_range="2-2")
    s_root = parse_musicxml(shifted)
    assert validate_musicxml(s_root).valid
    assert _part_midis(s_root.find("./part[@id='P4']/measure[@number='1']")) == orig_bar1
    assert _part_midis(s_root.find("./part[@id='P4']/measure[@number='2']")) == [m + 12 for m in orig_bar2]
    assert _part_midis(s_root.find("./part[@id='P4']/measure[@number='3']")) == orig_bar3
    # Global key signature stays untouched
    assert s_root.find("./part[@id='P4']/measure[@number='1']/attributes/key/fifths").text == "0"


def _part_midis(part: etree._Element) -> list[int]:
    step_pc = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    out = []
    for p in part.findall(".//note/pitch"):
        s = p.findtext("step")
        o = int(p.findtext("octave"))
        a = int(round(float(p.findtext("alter") or "0")))
        out.append((o + 1) * 12 + step_pc[s] + a)
    return out


@pytest.mark.parametrize("operation", ["transpose", "clef", "split"])
def test_exact_part_id_does_not_also_target_a_different_players_label(tmp_path, operation):
    root = parse_musicxml(build_orchestral_full_score())
    root.find("part-list/score-part[@id='P5']/part-name").text = "P4"
    source = serialize_musicxml(root)
    if operation == "split":
        extracted = split_score(source, tmp_path, part_filter=["P4"])
        assert [(p.part_id, p.part_name) for p in extracted] == [("P4", "Violin I")]
        return
    if operation == "transpose":
        out = transpose_score(source, "M2", target_parts=["P4"])
    else:
        out, _ = convert_clef(source, "bass", target_parts=["P4"])
    before, after = parse_musicxml(source), parse_musicxml(out)
    changed = []
    for pid in ("P1", "P2", "P3", "P4", "P5"):
        data = [etree.tostring(doc.find(f"part[@id='{pid}']"), with_tail=False) for doc in (before, after)]
        if data[0] != data[1]:
            changed.append(pid)
    assert changed == ["P4"]


@pytest.mark.parametrize("operation", ["transpose", "clef", "split"])
def test_duplicate_part_names_require_unambiguous_ids(tmp_path, operation):
    root = parse_musicxml(build_orchestral_full_score())
    root.find("part-list/score-part[@id='P5']/part-name").text = "Violin I"
    source = serialize_musicxml(root)
    with pytest.raises(ValueError, match="P4.*P5"):
        if operation == "split":
            split_score(source, tmp_path, part_filter=["Violin I"])
        elif operation == "transpose":
            transpose_score(source, "M2", tmp_path / "bad.musicxml", target_parts=["Violin I"])
        else:
            convert_clef(source, "bass", tmp_path / "bad.musicxml", target_parts=["Violin I"])
    assert not list(tmp_path.glob("*.musicxml"))
