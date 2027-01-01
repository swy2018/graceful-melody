"""Conductor workflows: reconcile independent part layouts and instrument changes."""

from lxml import etree as ET

from symscore.ops import merge_parts


def part(name, attrs):
    xml = ET.Element("score-partwise", version="4.0")
    sp = ET.SubElement(ET.SubElement(xml, "part-list"), "score-part", id="P1")
    ET.SubElement(sp, "part-name").text = name
    body = ET.SubElement(xml, "part", id="P1")
    for i, instruction in enumerate(attrs, 1):
        measure = ET.SubElement(body, "measure", number=str(i))
        if i == 1:
            measure.append(
                ET.fromstring(
                    "<attributes><divisions>1</divisions><key><fifths>0</fifths></key>"
                    "<time><beats>1</beats><beat-type>4</beat-type></time></attributes>"
                )
            )
        if instruction:
            extra = ET.fromstring(instruction)
            if extra.tag == "transpose":
                node = measure.find("attributes")
                if node is None:
                    node = ET.SubElement(measure, "attributes")
                node.append(extra)
            else:
                measure.insert(0, extra)
        measure.append(
            ET.fromstring(
                "<note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type></note>"
            )
        )
    return ET.tostring(xml)



def voice_fixture(content):
    tree = ET.fromstring(part('Violin II', ['']))
    bar = tree.find('part/measure')
    bar.find("attributes/time/beats").text = "4"
    bar.remove(bar.find("note"))
    bar.extend(ET.fromstring(f"<notes>{content}</notes>"))
    return ET.tostring(tree)


def entry_note(step, voice, duration, cue=False):
    kind = {1: 'quarter', 2: 'half', 4: 'whole'}[duration]
    marker = "<cue/>" if cue else ""
    return (f"<note>{marker}<pitch><step>{step}</step><octave>5</octave></pitch>"
            f"<duration>{duration}</duration><voice>{voice}</voice><type>{kind}</type></note>")


def entries(bar):
    """Read sounding positions and text independently from production timing helpers."""
    from fractions import Fraction

    units = 1
    cursor = 0
    output = []
    for child in bar:
        if child.tag == "attributes":
            units = int(child.findtext("divisions", str(units)))
        if child.tag == 'direction':
            output.append((child.findtext('direction-type/words'),
                           cursor + Fraction(int(child.findtext("offset", "0")), units)))
        if child.tag == 'note' and child.find("pitch") is not None:
            output.append((child.findtext('pitch/step'), cursor))
        if child.tag in ("note", "forward", "backup") and child.find("chord") is None:
            cursor += (-1 if child.tag == "backup" else 1) * Fraction(int(child.findtext('duration')), units)
            assert cursor >= 0
    return output


def test_divisi_retains_staggered_entrances_and_directions(tmp_path):
    from symscore.ops import split_score
    from symscore.validator import validate_musicxml

    source = voice_fixture(entry_note('C', 1, 4) + "<backup><duration>2</duration></backup>"
                           + "<direction><direction-type><words>dolce</words></direction-type><voice>2</voice></direction>"
                           + entry_note('E', 2, 2))
    upper, lower = split_score(source, tmp_path, split_divisi_voices=True)
    assert entries(ET.parse(lower.output_path).find('part/measure')) == [("dolce", 2), ("E", 2)]
    assert entries(ET.parse(upper.output_path).find('part/measure')) == [("C", 0)]
    assert ET.parse(lower.output_path).findtext('.//direction/voice') == "1"
    for result in (upper, lower):
        assert not validate_musicxml(result.output_path).issues


def test_divisi_retains_simultaneous_cue_on_both_desks(tmp_path):
    from symscore.ops import split_score
    from symscore.validator import validate_musicxml

    back = '<backup><duration>4</duration></backup>'
    source = voice_fixture(back.join([entry_note('C', 1, 4), entry_note('G', 2, 4),
                                     entry_note('A', 3, 4, cue=True)]))
    parts = split_score(source, tmp_path, split_divisi_voices=True)
    for result, step in zip(parts, 'CG', strict=True):
        bar = ET.parse(result.output_path).find('part/measure')
        assert entries(bar) == [(step, 0), ("A", 0)]
        assert bar.find("note[cue]/voice").text != bar.findtext("note[pitch]/voice")
        assert not validate_musicxml(result.output_path).issues


def test_merge_removing_inline_cues_preserves_the_solo_entrance():
    from symscore.validator import validate_musicxml

    source = voice_fixture(entry_note("D", 1, 2, cue=True) + entry_note("C", 1, 2))
    raw, meta = merge_parts([source], strip_cues=True)
    bar = ET.fromstring(raw).find("part/measure")
    assert meta["cues_stripped"] == 1 and not bar.findall('note/cue')
    assert entries(bar) == [("C", 2)]
    assert not validate_musicxml(raw).issues
    kept = ET.fromstring(merge_parts([source], strip_cues=False)[0]).find("part/measure")
    assert entries(kept) == [("D", 0), ("C", 2)] and kept.find("note/cue") is not None


def test_merge_strip_overlaid_cues_with_two_main_voices_and_only_cues():
    from symscore.validator import validate_musicxml

    back = '<backup><duration>4</duration></backup>'
    cue = entry_note('A', 3, 4, cue=True)
    source = voice_fixture(back.join([entry_note('C', 1, 4), cue, entry_note('G', 2, 4)]))
    raw, meta = merge_parts([source])
    assert meta['cues_stripped'] == 1
    assert entries(ET.fromstring(raw).find('part/measure')) == [("C", 0), ("G", 0)]
    assert not validate_musicxml(raw).issues
    raw, meta = merge_parts([voice_fixture(cue)])
    assert meta['cues_stripped'] == 1
    assert ET.fromstring(raw).findtext("part/measure/note[rest]/duration") == "4"
    assert not validate_musicxml(raw).issues


def chord_parts():
    tree = ET.fromstring(part("Violin I", ["", ""]))
    for bar in tree.findall("part/measure"):
        bar.find("note").addprevious(ET.fromstring(
            "<harmony><root><root-step>C</root-step></root><kind>major</kind>"
            "<bass><bass-step>E</bass-step></bass></harmony>"))
    return ET.tostring(tree)


def test_transpose_harmony_and_bass_agree_with_notes_and_concert_version():
    from symscore.ops import transpose_score

    data = chord_parts()
    shifted = ET.fromstring(transpose_score(data, "M2", measure_range="2"))
    assert shifted.xpath("//pitch/step/text()") == ["C", "D"]
    assert shifted.xpath("//root-step/text()") == ["C", "D"]
    assert shifted.xpath("//bass-step/text()") == ["E", "F"]
    assert shifted.xpath("//bass-alter/text()") == ["1"]
    instrument = data.replace(
        b"</attributes>", b"<transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>", 1)
    concert = ET.fromstring(merge_parts([instrument], score_mode="concert")[0])
    assert concert.xpath("//pitch/step/text()") == concert.xpath("//root-step/text()") == ["B", "B"]
    assert concert.xpath("//root-alter/text()") == ["-1", "-1"]
    assert concert.xpath("//bass-step/text()") == ["D", "D"]
    back = ET.fromstring(transpose_score(transpose_score(data, "M2"), "-M2"))
    assert back.xpath("//bass-step/text()") == ["E", "E"] and not back.findall(".//bass-alter")


def test_reject_invalid_octave_and_transposition_across_a_sustained_note(tmp_path):
    import pytest
    from symscore.ops import convert_clef, transpose_score

    high = part("Flute", [""]).replace(b"<octave>5", b"<octave>9")
    destination = tmp_path / "edited.musicxml"
    destination.write_bytes(b"retained")
    for score in (high, high.replace(b"<step>C</step>", b"<step>C</step><alter>0.5</alter>")):
        with pytest.raises(ValueError, match="八度"):
            transpose_score(score, "P8", destination)
        assert destination.read_bytes() == b"retained"
    doc = ET.fromstring(part("Flute", ["", ""]))
    doc.find("part/measure/attributes").append(ET.fromstring("<clef><sign>G</sign><line>2</line></clef>"))
    for note, kind in zip(doc.findall(".//note"), ("start", "stop"), strict=True):
        note.find("duration").addnext(ET.Element("tie", type=kind))
    tied = ET.tostring(doc)
    assert ET.fromstring(transpose_score(tied, "M2")).xpath("//pitch/step/text()") == ["D", "D"]
    for num in ("1","2"):
        with pytest.raises(ValueError, match="延音"):
            transpose_score(tied, "M2", destination, measure_range=num)
        with pytest.raises(ValueError, match="延音"):
            convert_clef(tied, "bass", destination, measure_range=num, octave_shift=-1)
        assert destination.read_bytes() == b"retained"


def test_partial_clef_restored_before_notes_when_following_bar_changes_midway():
    from symscore.ops import convert_clef

    doc = ET.fromstring(part("Cello", ["", "", ""]))
    doc.find("part/measure/attributes").append(ET.fromstring("<clef><sign>F</sign><line>4</line></clef>"))
    for m in doc.findall("part/measure")[1:]:
        m.append(ET.fromstring("<attributes><clef><sign>G</sign><line>2</line></clef></attributes>"))
        m.append(ET.fromstring(entry_note("G",1,1)))
    converted = ET.fromstring(convert_clef(ET.tostring(doc), "alto", measure_range="2")[0])
    second, third = converted.findall("part/measure")[1:]
    assert second[0].findtext("clef/sign") == "C"
    assert third[0].findtext("clef/sign") == "G"
    assert third.xpath("attributes/clef/sign/text()") == ["G", "G"]


def rest_windows():
    from tests.test_v040_commercial_backend import _make_long_part_musicxml

    root = ET.fromstring(_make_long_part_musicxml(56, {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 36, 40, 41}))
    bars = root.findall("part/measure")
    bars[0].set("implicit", "yes")
    for index in (0, 3, 35):
        note = bars[index].find("note")
        note.find("rest").attrib.clear()
        note.find("duration").text = "1"
        note.find("type").text = "quarter"
    bars[6].find("note").addnext(ET.fromstring(
        "<direction><direction-type><words>rit.</words></direction-type></direction>"))
    bars[7].insert(0, ET.fromstring('<attributes><transpose><chromatic>-2</chromatic></transpose></attributes>'))
    bars[9].insert(0, ET.fromstring('<attributes><transpose><chromatic>0</chromatic></transpose></attributes>'))
    bars[39].insert(0, ET.fromstring('<direction><direction-type><rehearsal>R</rehearsal></direction-type></direction>'))
    return ET.tostring(root)


def test_complete_rest_windows_exclude_pickups_short_bars_and_midbar_directions(tmp_path):
    from symscore.ops import split_score

    made, = split_score(rest_windows(), tmp_path)
    tree = ET.parse(made.output_path)
    groups = [(int(m.get("number")), int(m.findtext("attributes/measure-style/multiple-rest")))
              for m in tree.findall("part/measure") if m.find(".//multiple-rest") is not None]
    assert groups == [(2, 2), (5, 2), (8, 2), (40, 2)]
    assert made.multimeasure_rest_groups == len(groups)
    assert made.page_turn_breaks == 1
    assert tree.xpath("//measure[print/@new-page='yes']/@number") == ["42"]
    assert tree.xpath("//measure[direction/direction-type/rehearsal]/@number") == ["40"]


def test_no_shortcut_for_turn_after_one_beat_in_a_four_beat_bar(tmp_path):
    from symscore.ops import split_score

    root = ET.fromstring(rest_windows())
    for bar in root.findall("part/measure")[39:41]:
        bar.find("note").find("rest").attrib.clear()
        bar.find("note/duration").text = "1"
    made, = split_score(ET.tostring(root), tmp_path, add_multimeasure_rests=False)
    assert made.page_turn_breaks == 0
    assert not ET.parse(made.output_path).xpath("//print[@new-page='yes']")


def test_sheet_preview_and_pdf_respect_the_rest_turn_without_compressing_systems(tmp_path):
    import pymupdf
    from symscore.ops import split_score
    from symscore.render import export_musicxml_to_pdf, render_musicxml_svgs

    root = ET.fromstring(rest_windows())
    bars = root.findall("part/measure")
    bars[41].insert(0, ET.fromstring("<direction><direction-type><words>AFTER TURN</words></direction-type></direction>"))
    out, = split_score(ET.tostring(root), tmp_path)
    preview = render_musicxml_svgs(out.output_path, max_pages=None)
    assert preview["total_pages"] == 2
    pages = [ET.fromstring(svg.encode()) for svg in preview["svgs"]]
    assert pages[1].xpath("//*[@class='measure']/@data-n")[0] == "42"
    assert len(pages[0].xpath("//*[@class='system']")) >= 3
    mark = pages[0].xpath("//*[@class='measure'][@data-n='40']//*[@class='reh']")
    assert len(mark) == 1 and "R" in "".join(mark[0].itertext())
    assert pages[0].xpath("//*[@class='measure'][@data-n='40']//*[@class='multiRest']")
    with pymupdf.open(export_musicxml_to_pdf(out.output_path, tmp_path/"turn.pdf")) as pdf:
        assert len(pdf) == 2
        assert "AFTER TURN" not in pdf[0].get_text() and "AFTER TURN" in pdf[1].get_text()
        assert "R" in pdf[0].get_text().splitlines() and "R" not in pdf[1].get_text().splitlines()


def test_score_breaks_only_when_parts_agree():
    page, system = '<print new-page="yes"/>', '<print new-system="yes"/>'
    a = part("Violin I", ["", page, "", system, page])
    b = part("Cello", ["", "", system, system, page])
    raw, _ = merge_parts([a, b])
    parts = ET.fromstring(raw).findall("part")
    assert len(parts) == 2
    for p in parts:
        assert [
            (m.get("number"), m.find("print").attrib)
            for m in p.findall("measure")
            if m.find("print") is not None
        ] == [("4", {"new-system": "yes"}), ("5", {"new-page": "yes"})]
    assert len(ET.fromstring(a).findall(".//print")) == 3


def test_split_optimized_parts_reflow_score_breaks_and_preserve_other_print_settings(tmp_path):
    from symscore.ops import split_score

    instructions = [
        "",
        '<print new-system="yes"><measure-numbering>system</measure-numbering></print>',
        '<print new-page="yes" page-number="2" blank-page="1"/>',
    ]
    a, b = part("Violin I", instructions), part("Cello", instructions)
    source, _ = merge_parts([a, b])
    keep = split_score(source, tmp_path / "keep", optimize_page_turns=False)
    reflow = split_score(source, tmp_path / "optimized", optimize_page_turns=True)
    assert len(keep) == len(reflow) == 2
    for orig, result in zip(keep, reflow, strict=True):
        before = ET.parse(orig.output_path)
        after = ET.parse(result.output_path)
        assert before.xpath("//print/@new-system | //print/@new-page") == ["yes", "yes"]
        assert not after.xpath("//print/@new-system | //print/@new-page | //print/@page-number | //print/@blank-page")
        assert after.findtext(".//measure-numbering") == "system"
        assert len(after.findall(".//note")) == len(before.findall(".//note")) == 3
    single = split_score(a, tmp_path / "single", optimize_page_turns=True)
    assert ET.parse(single[0].output_path).xpath("//print/@new-page") == ["yes"]


def test_split_filter_reports_partial_miss_before_writing(tmp_path):
    import pytest

    from symscore.ops import split_score

    score, _ = merge_parts([part("Cello", [""]), part("Viola", [""])])
    with pytest.raises(ValueError, match="ZZZMissing"):
        split_score(score, tmp_path, part_filter=["cello", "ZZZMissing"])
    assert not list(tmp_path.glob("*.musicxml"))
    result = split_score(score, tmp_path, part_filter=["  cello "])
    assert [item.part_name for item in result] == ["Cello"]


def test_split_preserves_global_beats_and_existing_local_tempo(tmp_path):
    from fractions import Fraction
    from symscore.ops import split_score

    xml, _ = merge_parts([part("Flute", ["", ""]), part("Cello", ["", ""])])
    root = ET.fromstring(xml)
    flute, cello = root.findall("part")
    first = flute.find("measure")
    first.find("attributes/divisions").text = "4"
    first.find("note/duration").text = "2"
    first.find("note/type").text = "eighth"
    first.append(ET.fromstring("<direction><direction-type><rehearsal>R</rehearsal></direction-type><offset>1</offset><staff>1</staff></direction>"))
    first.append(ET.fromstring('<direction><direction-type><words>rit.</words></direction-type><sound tempo="68"/></direction>'))
    first.append(ET.fromstring("<note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><type>eighth</type></note>"))
    flute.findall("measure")[1].find("note/duration").text = "4"
    dest = cello.find("measure")
    dest.insert(0, ET.fromstring('<print new-system="yes"/>'))
    dest.insert(2, ET.fromstring('<direction><direction-type><words>Andante</words></direction-type><sound tempo="84"/></direction>'))
    out = split_score(ET.tostring(root), tmp_path, part_filter=["Cello"], optimize_page_turns=False)
    assert len(out) == 1
    file = ET.parse(out[0].output_path)
    a,b = file.findall("part/measure")
    div = int(a.findtext("attributes/divisions"))
    assert [node.tag for node in a][:2] == ["print", "attributes"]
    assert int(a.findtext("note/duration")) == div
    restored = int(b.findtext("attributes/divisions", str(div)))
    assert restored == int(b.findtext("note/duration")) == 1
    def beat(node):
        return Fraction(int(node.findtext("offset","0")), div)
    entries = a.findall("direction")
    assert len(entries) == 3
    assert {e.find("sound").get("tempo"):beat(e) for e in entries if e.find("sound") is not None} == {
        "84":0,"68":Fraction(1,2)
    }
    assert [(e.findtext("direction-type/rehearsal"),beat(e)) for e in entries if e.find("direction-type/rehearsal") is not None] == [("R",Fraction(3,4))]


def test_split_does_not_fold_harmony_or_repeat_endings_into_a_long_rest(tmp_path):
    from symscore.ops import split_score

    root = ET.fromstring(part("Violin I", [""]*7))
    for m in root.findall("part/measure"):
        n = m.find("note")
        n.replace(n.find("pitch"),ET.Element("rest",measure="yes"))
    bars = root.findall("part/measure")
    bars[2].insert(0,ET.fromstring("<harmony><root><root-step>D</root-step></root><kind>major</kind></harmony>"))
    bars[4].append(ET.fromstring('<barline location="right"><ending number="1" type="stop"/></barline>'))
    out = split_score(ET.tostring(root),tmp_path)
    result = ET.parse(out[0].output_path)
    groups = [(int(m.get("number")), int(m.findtext(".//multiple-rest"))) for m in result.findall("./part/measure") if m.find(".//multiple-rest") is not None]
    assert groups and all(not (i <= 3 < i+n or i <= 5 < i+n) for i,n in groups)
    assert result.findtext(".//harmony/root/root-step") == "D" and result.find(".//barline/ending") is not None


def test_key_and_accidental_follow_instrument_changes():
    bb = "<transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>"
    concert = "<transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose>"
    a = part("Clarinet in Bb", [bb, "", concert, bb])
    written, _ = merge_parts([a], score_mode="written")
    assert len(ET.fromstring(written).findall(".//transpose")) == 3
    raw, meta = merge_parts([a], score_mode="concert")
    p = ET.fromstring(raw)
    assert not p.findall(".//transpose")
    assert meta["concert_transposed_parts"] == ["Clarinet in Bb"]
    assert [
        (x.findtext("step"), x.findtext("alter", "0"), x.findtext("octave")) for x in p.findall(".//pitch")
    ] == [("B", "-1", "4"), ("B", "-1", "4"), ("C", "0", "5"), ("B", "-1", "4")]
    assert [m.findtext("attributes/key/fifths") for m in p.findall("part/measure")] == [
        "-2",
        None,
        "0",
        "-2",
    ]


def test_transposition_does_not_start_before_first_explicit_change():
    a = part(
        "Flute", ["", "<transpose><chromatic>0</chromatic><octave-change>1</octave-change></transpose>"]
    )
    new, _ = merge_parts([a], score_mode="concert")
    assert [e.text for e in ET.fromstring(new).findall(".//octave")] == ["5", "6"]


def test_partial_staff_change_must_not_move_other_staff():
    import pytest

    sample = ET.fromstring(
        part(
            "Piano",
            [
                '<transpose number="2"><chromatic>-2</chromatic></transpose>',
                "",
            ],
        )
    )
    sample.find("part/measure/attributes").insert(3, ET.fromstring("<staves>2</staves>"))
    for m in sample.findall("part/measure"):
        ET.SubElement(m.find("note"), "staff").text = "1"
    raw = ET.tostring(sample)
    with pytest.raises(ValueError, match="staff"):
        merge_parts([raw], score_mode="concert")
    written, _ = merge_parts([raw], score_mode="written")
    assert ET.fromstring(written).findtext("part/measure/attributes/transpose/chromatic") == "-2"


def test_implicit_diatonic_with_octave_change_keeps_spelling():
    a = part(
        "Clarinet", ["<transpose><chromatic>-2</chromatic><octave-change>-1</octave-change></transpose>"]
    )
    raw, _ = merge_parts([a], score_mode="concert")
    r = ET.fromstring(raw)
    assert [
        (n.findtext("step"), n.findtext("octave"), n.findtext("alter")) for n in r.findall(".//pitch")
    ] == [("B", "3", "-1")]
    assert r.findtext("part/measure/attributes/key/fifths") == "-2"


def test_native_multirest_evidence_detects_disappearance_and_movement(tmp_path):
    import pytest
    from lxml import etree as ET
    from native_studio.qa_score_workflows import verify_multirest_layout

    part = tmp_path / "Bass.musicxml"
    part.write_text("<score-partwise><part><measure/><measure><attributes><measure-style>"
                    "<multiple-rest>2</multiple-rest></measure-style></attributes></measure>"
                    "<measure/></part></score-partwise>", encoding="utf8")
    project = ET.fromstring("<museScore><Score><Staff><Measure/><Measure/><Measure/></Staff></Score></museScore>")
    staff = project.find("Score/Staff")
    with pytest.raises(AssertionError):
        verify_multirest_layout(part, project, 3)
    display = ET.fromstring("<Measure><multiMeasureRest>2</multiMeasureRest></Measure>")
    staff.insert(1, display)
    with pytest.raises(AssertionError):
        verify_multirest_layout(part, project, 3)
    staff.remove(display)
    staff.insert(2, display)
    assert verify_multirest_layout(part, project, 3) == [(2, 2)]
