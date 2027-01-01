"""Regression tests for joining two mis-segmented measures without losing content."""

import pytest
from lxml import etree as ET

from symscore.editor import merge_with_next_measure
from symscore.validator import validate_musicxml


def score(*, beats=2):
    root = ET.fromstring(f"""<score-partwise version="4.0">
    <part-list><score-part id="P1"><part-name>Violin</part-name></score-part></part-list>
    <part id="P1">
      <measure number="1"><attributes><divisions>4</divisions>
      <time><beats>{beats}</beats><beat-type>4</beat-type></time></attributes></measure>
      <measure number="2"><harmony><root><root-step>D</root-step></root><kind>major</kind></harmony></measure>
    </part></score-partwise>""")
    for m, step in zip(root.findall("part/measure"), "CD", strict=True):
        for voice in ("1", "2"):
            if voice == "2":
                m.append(ET.fromstring("<backup><duration>4</duration></backup>"))
            m.append(
                ET.fromstring(f"""<note><pitch><step>{step}</step><octave>{3 + int(voice)}</octave></pitch>
                  <duration>4</duration><voice>{voice}</voice><type>quarter</type></note>""")
            )
    return root


def test_merge_retains_chord_symbols_and_both_voices():
    original = ET.tostring(score())
    raw = merge_with_next_measure(original, "P1", "1")
    root = ET.fromstring(raw)
    assert len(root.findall("part/measure")) == 1
    assert root.findtext("part/measure/harmony/root/root-step") == "D"
    assert [n.findtext("voice") for n in root.findall("part/measure/note")] == ["1", "2", "1", "2"]
    assert validate_musicxml(raw).error_count == 0


def test_append_and_delete_preserve_other_markings_and_voice_positions():
    from symscore.editor import get_measure_detail, update_measure_notes

    root = score()
    note = root.find("part/measure/note")
    note.set("id", "solo")
    note.append(ET.fromstring("<notations><fermata/><technical><harmonic><natural/></harmonic></technical></notations>"))
    note.append(ET.fromstring("<lyric><text>la</text></lyric>"))
    note.addnext(ET.fromstring("<direction><direction-type><words>solo</words></direction-type></direction>"))
    raw = ET.tostring(root)
    notes = get_measure_detail(raw, "P1", "1")["notes"]
    notes[0]["fingering"] = "2"
    notes.append({"voice": "1", "step": "E", "type": "quarter", "octave": 5})
    for added in (True, False):
        raw = update_measure_notes(raw, "P1", "1", notes)
        bar = ET.fromstring(raw).find("part/measure")
        keep = bar.find("note")
        assert keep.get("id") == "solo"
        assert keep.findtext("lyric/text") == "la"
        assert keep.findtext("notations/technical/fingering") == "2"
        assert keep.find("notations/technical/harmonic/natural") is not None
        assert keep.find("notations/fermata") is not None
        assert keep.getnext().tag == "direction"
        assert int(bar.findtext("backup/duration")) == int(bar.findtext("attributes/divisions")) * (2 if added else 1)
        notes = get_measure_detail(raw, "P1", "1")["notes"]
        assert [n["voice"] for n in notes] == (["1", "1", "2"] if added else ["1", "2"])
        if added:
            notes.pop(1)


def test_duplicate_bar_numbers_and_stale_indices_cannot_edit_the_wrong_note():
    from symscore.editor import get_measure_detail, update_measure_notes

    root = score()
    raw = ET.tostring(root)
    notes = get_measure_detail(raw, "P1", "1")["notes"]
    for idx in (0, 7, -1):
        notes[1]["index"] = idx
        with pytest.raises(ValueError, match="索引"):
            update_measure_notes(raw, "P1", "1", notes)
    root.findall("part/measure")[1].set("number", "1")
    with pytest.raises(ValueError, match="重复"):
        get_measure_detail(ET.tostring(root), "P1", "1")


def test_overfull_merge_rejected_before_mutation():
    original = ET.tostring(score(beats=1))
    assert validate_musicxml(original).error_count == 0
    with pytest.raises(ValueError, match="超出"):
        merge_with_next_measure(original, "P1", "1")


@pytest.mark.parametrize("side", ["left", "right"])
def test_merge_does_not_erase_or_move_repeat_boundary(side):
    root = score()
    if side == "right":
        root.find("part/measure").append(
            ET.fromstring('<barline location="right"><repeat direction="backward"/></barline>')
        )
    else:
        root.findall("part/measure")[1].insert(
            0, ET.fromstring('<barline location="left"><repeat direction="forward"/></barline>')
        )
    with pytest.raises(ValueError, match="反复"):
        merge_with_next_measure(ET.tostring(root), "P1", "1")


def test_exact_pad_preserves_tuplets_fermatas_and_other_voices():
    from symscore.editor import auto_pad_measure_rest

    root = score()
    m = root.find("part/measure")
    m.find("attributes/divisions").text = "12"
    first = m.find("note")
    first.find("type").text = "eighth"
    first.append(
        ET.fromstring(
            "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>"
        )
    )
    first.append(ET.fromstring("<notations><fermata/></notations>"))
    for _ in range(2):
        m.insert(2, ET.fromstring(ET.tostring(first)))
    m.find("backup/duration").text = "12"
    m.findall("note")[-1].find("duration").text = "24"
    before = [ET.tostring(n) for n in m.findall("note")]
    fixed = auto_pad_measure_rest(ET.tostring(root), "P1", "1")
    revised = ET.fromstring(fixed).find("part/measure")
    assert revised.findtext("backup/duration") == "24"
    assert len(revised.findall("note/rest")) == 1
    assert revised.findtext("note[rest]/duration") == "12"
    assert len(revised.findall("note/notations/fermata")) == 3
    assert [(n.findtext("voice"), n.findtext("duration")) for n in revised.findall("note[pitch]")] == [
        ("1", "4")
    ] * 3 + [("2", "24")]
    assert len(before) == 4


def test_pad_cannot_succeed_with_unrepresentable_remainder():
    from symscore.editor import auto_pad_measure_rest

    root = score()
    m = root.find("part/measure")
    m.find("attributes/divisions").text = "3"
    with pytest.raises(ValueError, match="精确"):
        auto_pad_measure_rest(ET.tostring(root), "P1", "1")


def test_editor_does_not_round_quarter_tones_to_a_semitone():
    from symscore.editor import get_measure_detail, update_measure_notes

    root = score()
    root.find(".//pitch").insert(1, ET.fromstring("<alter>-0.5</alter>"))
    raw = ET.tostring(root)
    notes = get_measure_detail(raw, "P1", "1")["notes"]
    assert notes[0]["alter"] == -0.5
    for n in notes:
        n["type"] = "half"
    saved = ET.fromstring(update_measure_notes(raw, "P1", "1", notes))
    assert saved.findtext(".//pitch/alter") == "-0.5"
    assert saved.findtext(".//note/type") == "half"


def test_time_change_preserves_both_voices_and_attachment_positions():
    from symscore.editor import get_measure_detail, update_measure_notes

    root = score()
    bar = root.find("part/measure")
    n = bar.find("note")
    n.append(
        ET.fromstring(
            "<notations><fermata/><technical><harmonic><natural/></harmonic></technical></notations>"
        )
    )
    n.append(ET.fromstring("<lyric><text>la</text></lyric>"))
    n.addnext(
        ET.fromstring(
            "<direction><direction-type><words>solo</words></direction-type><offset>-2</offset></direction>"
        )
    )
    data = ET.tostring(root)
    notes = get_measure_detail(data, "P1", "1")["notes"]
    for note in notes:
        note["type"] = "half"
    raw = update_measure_notes(data, "P1", "1", notes)
    changed = ET.fromstring(raw).find("part/measure")
    assert changed.find("note/notations/fermata") is not None
    assert changed.find("note/notations/technical/harmonic/natural") is not None
    assert changed.findtext("note/lyric/text") == "la"
    assert changed.find("direction").getprevious().tag == "note"
    div = int(changed.findtext("attributes/divisions"))
    assert int(changed.findtext("direction/offset")) * 2 == -div
    assert int(changed.findtext("backup/duration")) == 2 * div
    assert get_measure_detail(raw, "P1", "1")["actual_quarters"] == 2


def test_replacing_rehearsal_keeps_tempo_and_words():
    from symscore.editor import add_measure_marking

    root = score()
    bar = root.find("part/measure")
    bar.insert(0, ET.fromstring('<print new-page="yes"/>'))
    bar.insert(
        2,
        ET.fromstring(
            '<direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type><direction-type><words>Allegretto</words></direction-type><sound tempo="106"/></direction>'
        ),
    )
    raw = add_measure_marking(ET.tostring(root), "P1", "1", rehearsal="B", dynamic="mp")
    bar = ET.fromstring(raw).find("part/measure")
    assert bar.xpath("direction/direction-type/rehearsal/text()") == ["B"]
    assert bar.findtext("direction/direction-type/words") == "Allegretto"
    assert bar.find("direction/sound").get("tempo") == "106"
    assert [e.tag for e in bar][:2] == ["print", "attributes"]


@pytest.mark.parametrize("position", ["before", "after"])
def test_rest_insertion_in_three_eight_never_rounds_or_retimes_the_following_bar(position):
    from symscore.editor import get_measure_detail, insert_measure

    original = score(beats=3)
    attr = original.find("part/measure/attributes")
    attr.find("divisions").text = "1"
    attr.find("time/beat-type").text = "8"
    raw = insert_measure(ET.tostring(original), "P1", "1", position=position)
    new_num = "1" if position == "before" else "2"
    new = get_measure_detail(raw, "P1", new_num)
    assert new["time_sig"] == "3/8" and new["actual_quarters"] == 1.5
    assert new["notes"][0]["is_rest"]
    assert get_measure_detail(raw, "P1", str(int(new_num) + 1))["divisions"] == 1


def variable_divisions():
    return b"""<score-partwise><part id="P1">
      <measure number="1"><attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time>
      <clef><sign>G</sign><line>2</line></clef></attributes>
      <note><rest/><duration>4</duration><type>half</type></note>
      <attributes><divisions>4</divisions><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><rest/><duration>8</duration><type>half</type></note></measure>
      <measure number="2"><note><rest/><duration>8</duration><type>half</type></note>
      <attributes><divisions>8</divisions></attributes>
      <note><rest/><duration>16</duration><type>half</type></note></measure>
    </part></score-partwise>"""


def test_delete_preserves_exit_units_and_clef_before_later_unit_changes():
    from symscore.editor import delete_measure, get_measure_detail

    raw = delete_measure(variable_divisions(), "P1", "1")
    m = ET.fromstring(raw).find("part/measure")
    assert [c.tag for c in m] == ["attributes", "note", "attributes", "note"]
    assert m.findtext("attributes/clef/sign") == "F"
    assert m.xpath("attributes/divisions/text()") == ["4", "8"]
    assert [n["duration_quarters"] for n in get_measure_detail(raw, "P1", "1")["notes"]] == [2, 2]


@pytest.mark.parametrize(("number", "position"), [("1", "after"), ("2", "before")])
def test_insert_after_midbar_attribute_uses_final_units(number, position):
    from symscore.editor import get_measure_detail, insert_measure

    raw = insert_measure(variable_divisions(), "P1", number, position=position)
    inserted = get_measure_detail(raw, "P1", "2")
    assert inserted["time_sig"] == "4/4"
    assert inserted["actual_quarters"] == 4 and inserted["notes"][0]["is_rest"]
    assert get_measure_detail(raw, "P1", "3")["actual_quarters"] == 4


def test_senza_misura_inherits_and_does_not_pad_or_insert_a_four_four_rest():
    from symscore.editor import auto_pad_measure_rest, get_measure_detail, insert_measure

    music = b"""<score-partwise><part id="P1">
      <measure number="1"><attributes><time><senza-misura/></time></attributes>
      <note><rest/><duration>6</duration></note></measure>
      <measure number="2"><note><rest/><duration>1</duration></note></measure>
      <measure number="3"><attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <note><rest/><duration>2</duration></note></measure></part></score-partwise>"""
    result = validate_musicxml(music)
    assert [(i.measure_number, i.code) for i in result.issues if i.severity == "error"] == [
        ("3", "measure_duration_mismatch")]
    for m in ("1", "2"):
        detail = get_measure_detail(music, "P1", m)
        assert detail["time_sig"] == "senza misura" and detail["expected_quarters"] is None
    for fn in (auto_pad_measure_rest, insert_measure, merge_with_next_measure):
        with pytest.raises(ValueError, match="自由节拍"):
            fn(music, "P1", "2")
    assert get_measure_detail(music, "P1", "3")["expected_quarters"] == 3


def notated_lengths():
    return b"""<score-partwise><part-list><score-part id="P1"><part-name>Violin</part-name></score-part></part-list>
    <part id="P1"><measure number="1"><attributes><divisions>32</divisions>
    <time><beats>4</beats><beat-type>4</beat-type></time></attributes>
    <note><pitch><step>A</step><octave>4</octave></pitch><duration>1</duration><type>128th</type></note>
    <note><pitch><step>B</step><octave>4</octave></pitch><duration>56</duration><type>quarter</type><dot/><dot/></note>
    <note><rest/><duration>71</duration></note></measure>
    <measure number="2"><attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
    <note><rest measure="yes"/><duration>96</duration></note></measure></part></score-partwise>"""


def test_short_duration_roundtrip_uses_enough_ticks_for_a_dotted_128th():
    from symscore.editor import get_measure_detail, update_measure_notes

    raw = notated_lengths()
    details = get_measure_detail(raw, "P1", "1")
    details["notes"][0]["dotted"] = True
    result = update_measure_notes(raw, "P1", "1", details["notes"])
    note, double, rest = get_measure_detail(result, "P1", "1")["notes"]
    assert note["duration_quarters"] == 3 / 64 and note["type"] == "128th"
    assert double["duration_quarters"] == 1.75 and rest["duration_quarters"] == 71 / 32
    assert get_measure_detail(result, "P1", "2")["actual_quarters"] == 3
    assert len(ET.fromstring(result).findall("./part/measure/note[2]/dot")) == 2


def test_removing_last_note_requires_a_rest_or_explicit_bar_deletion():
    from symscore.editor import update_measure_notes

    with pytest.raises(ValueError, match="休止"):
        update_measure_notes(notated_lengths(), "P1", "2", [])


def test_unpitched_staff_positions_are_not_sounding_pitches():
    from symscore.editor import get_measure_detail, update_measure_notes
    from tests.fixtures import build_orchestral_full_score

    music = build_orchestral_full_score()
    detail = get_measure_detail(music, "P3", "1")
    note, = detail["notes"]
    assert note["is_unpitched"] and note["step"] is None and not note["is_rest"]
    assert (note["display_step"], note["display_octave"]) == ("C", 5)
    note["articulation"] = "accent"
    raw = update_measure_notes(music, "P3", "1", [note])
    changed = ET.fromstring(raw).find("part[@id='P3']/measure/note")
    assert changed.findtext("unpitched/display-octave") == "5" and changed.find("pitch") is None
    assert changed.find("notations/articulations/accent") is not None
    note.update(step="E", octave=4)
    with pytest.raises(ValueError, match="固定音高"):
        update_measure_notes(music, "P3", "1", [note])


def test_client_cannot_post_an_orphan_chord_or_unknown_duration():
    from symscore.editor import update_measure_notes

    raw = ET.tostring(score())
    for bad in [{"is_chord": True}, {"type": "quaver?"}, {"octave": 10}, {"step": "H"}]:
        with pytest.raises(ValueError):
            update_measure_notes(raw, "P1", "1", [{"voice": "1", "step": "C", "type": "quarter", **bad}])
