"""Tests for Staff <-> Jianpu bidirectional conversion and SVG rendering."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from symscore.jianpu import jianpu_to_musicxml, musicxml_to_jianpu
from symscore.validator import validate_musicxml


def test_jianpu_to_musicxml_and_back_movable_do() -> None:
    src = """
    # 思乡曲片段
    1=G 2/4
    | 5 3_ 2_ | 1 - | 6,_ 1_ 2_ 3_ | 5. 0_ |
    """
    xml = jianpu_to_musicxml(src, part_name="Violin I")
    rep = validate_musicxml(xml)
    assert rep.valid, f"Generated MusicXML invalid: {rep.issues}"

    jp = musicxml_to_jianpu(xml, mode="movable")
    assert jp.key_label == "G"
    assert jp.time_sig == "2/4"
    assert len(jp.measures) == 4
    # First measure: 5, 3_, 2_
    assert [e.degree for e in jp.measures[0].events] == [5, 3, 2]
    # SVG contains valid XML and key header
    svg = jp.to_svg()
    assert svg.startswith("<svg") and "1 = G" in svg and "</svg>" in svg


def test_jianpu_uses_the_selected_instruments_clef_without_a_pitch_shift():
    from lxml import etree

    for name, sign, line in [
        ("Violin II", "G", "2"),
        ("中提琴", "C", "3"),
        ("Viola", "C", "3"),
        ("Cello", "F", "4"),
        ("Double Bass", "F", "4"),
        ("Bassoon", "F", "4"),
    ]:
        xml = jianpu_to_musicxml("1=C 4/4\n| 1 2 3 4 |", part_name=name)
        score = etree.fromstring(xml)
        assert score.findtext("part-list/score-part/part-name") == name
        assert score.findtext("part/measure/attributes/clef/sign") == sign
        assert score.findtext("part/measure/attributes/clef/line") == line
        assert score.xpath("//note/pitch/step/text()") == list("CDEF")
        assert score.xpath("//note/pitch/octave/text()") == ["4"] * 4


def test_print_balances_rows_without_missing_or_duplicate_bars(tmp_path):
    import pymupdf

    text = "1=C 4/4 |" + " 1 2 3 4 |" * 99
    score = musicxml_to_jianpu(jianpu_to_musicxml(text))
    pdf = score.to_pdf(tmp_path / "99-bars.pdf")
    with pymupdf.open(pdf) as doc:
        assert len(doc) == 3
        cursor = 1
        for page, expected in zip(doc, (36, 32, 31), strict=True):
            rows = page.get_text().splitlines()[2:]
            assert len(rows) == 5 * expected
            assert rows[::5] == [str(i) for i in range(cursor, cursor + expected)]
            for i in range(0, len(rows), 5):
                assert rows[i+1:i+5] == list("1234")
            cursor += expected
        assert cursor == 100


def test_jianpu_ties_reach_notes_across_bar_and_line_breaks():
    from lxml import etree

    raw = jianpu_to_musicxml("1=C 2/4 | 1~ - | ~1 - |")
    jp = musicxml_to_jianpu(raw)
    assert jp.measures[0].events[0].tied_to_next and jp.measures[1].events[0].tied_from_prev
    same = etree.fromstring(jp.to_svg().encode())
    curves = same.xpath("//*[local-name()='path']/@d")
    assert len(curves) == 1
    # The end of the curve belongs in the second bar, never on the duration dash.
    assert float(curves[0].split()[-2]) > 460
    wrapped = etree.fromstring(jp.to_svg(bars_per_line=1).encode())
    assert len(wrapped.xpath("//*[local-name()='path']")) == 2
    separate = [
        etree.fromstring(jp.to_svg(measures_slice=[m]).encode())
        for m in jp.measures
    ]
    assert [len(svg.xpath("//*[local-name()='path']")) for svg in separate] == [1, 1]


def test_jianpu_chord_with_one_sustained_note():
    from lxml import etree

    doc = etree.fromstring(jianpu_to_musicxml("1=C 1/4 | [1+3] | [1+3] |"))
    for m, kind in zip(doc.findall("part/measure"), ["start", "stop"], strict=True):
        etree.SubElement(m.findall("note")[1], "tie", type=kind)
    rep = musicxml_to_jianpu(etree.tostring(doc))
    restored = etree.fromstring(jianpu_to_musicxml(rep.to_text()))
    assert restored.xpath("//note[tie]/pitch/step/text()") == ["E", "E"]
    assert restored.xpath("//note/tie/@type") == ["start", "stop"]
    assert restored.xpath("//note/notations/tied/@type") == ["start", "stop"]


def test_jianpu_fixed_do_vs_movable_do() -> None:
    # In 1=G, degree 1 is sounding G4 -> in fixed-Do (1=C), G4 must become degree 5!
    xml = jianpu_to_musicxml("1=G 4/4\n| 1 2 3 5 |", part_name="Violin I")
    mov = musicxml_to_jianpu(xml, mode="movable")
    fix = musicxml_to_jianpu(xml, mode="fixed")
    assert [e.degree for e in mov.measures[0].events] == [1, 2, 3, 5]
    assert [e.degree for e in fix.measures[0].events] == [5, 6, 7, 2]


@settings(max_examples=25, deadline=None)
@given(
    key_label=st.sampled_from(["C", "G", "D", "F", "bB", "bE"]),
    degrees=st.lists(st.integers(min_value=0, max_value=7), min_size=4, max_size=4),
)
def test_property_jianpu_roundtrip_degrees(key_label: str, degrees: list[int]) -> None:
    bar = " ".join(str(d) for d in degrees)
    xml = jianpu_to_musicxml(f"1={key_label} 4/4\n| {bar} |")
    assert validate_musicxml(xml).valid
    jp = musicxml_to_jianpu(xml, mode="movable")
    assert jp.key_label == key_label
    assert [e.degree for e in jp.measures[0].events] == degrees


def test_jianpu_respects_midbar_divisions_and_rejects_missing_pitch_data():
    import pytest

    raw = b"""<score-partwise><part id="P1">
    <measure number="1"><attributes><divisions>2</divisions><time><beats>2</beats><beat-type>4</beat-type></time></attributes>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration></note>
    <attributes><divisions>4</divisions></attributes>
    <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration></note></measure>
    <measure number="2"><note><rest/><duration>8</duration></note></measure>
    </part></score-partwise>"""
    score = musicxml_to_jianpu(raw)
    assert [[event.duration_quarters for event in m.events] for m in score.measures] == [[1, 1], [2]]
    assert validate_musicxml(jianpu_to_musicxml(score.to_text())).valid
    for broken in (raw.replace(b"<step>C</step>", b""), raw.replace(b"<octave>4</octave>", b""),
                   raw.replace(b"<divisions>2", b"<divisions>0"), raw.replace(b"<duration>2", b"<duration>0"),
                   raw.replace(b"<step>C", b"<step>Q"), raw.replace(b"<duration>2</duration>", b"")):
        with pytest.raises(ValueError):
            musicxml_to_jianpu(broken)


def test_jianpu_rejects_zero_denominator_and_nonpositive_meter():
    import pytest

    raw = b"""<score-partwise><part id="P1">
    <measure number="1"><attributes><divisions>2</divisions><key><fifths>0</fifths></key>
    <time><beats>2</beats><beat-type>4</beat-type></time></attributes>
    <note><pitch><step>C</step><alter>0</alter><octave>4</octave></pitch><duration>2</duration></note>
    </measure></part></score-partwise>"""
    assert musicxml_to_jianpu(raw).time_sig == "2/4"
    for broken in (
        raw.replace(b"<divisions>2", b"<divisions>1/0"),
        raw.replace(b"<duration>2", b"<duration>1/0"),
        raw.replace(b"<alter>0", b"<alter>1/0"),
        raw.replace(b"<beat-type>4", b"<beat-type>0"),
        raw.replace(b"<beats>2", b"<beats>0"),
        raw.replace(b"<octave>4", b"<octave>bad"),
    ):
        with pytest.raises(ValueError):
            musicxml_to_jianpu(broken)


def test_polyphonic_dual_voice_jianpu_text_svg_and_pdf(tmp_path):
    import pymupdf
    from lxml import etree

    # Two-voice polyphonic MusicXML (Voice 1: C5 D5 E5 F5; Voice 2: C4 G3 A3 F3)
    raw = b"""<?xml version="1.0" encoding="UTF-8"?>
    <score-partwise version="4.0">
      <work><work-title>Polyphonic Duo</work-title></work>
      <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1">
          <attributes>
            <divisions>2</divisions>
            <key><fifths>0</fifths></key>
            <time><beats>4</beats><beat-type>4</beat-type></time>
            <clef><sign>G</sign><line>2</line></clef>
          </attributes>
          <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
          <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
          <note><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
          <note><pitch><step>F</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
          <backup><duration>8</duration></backup>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>half</type></note>
          <note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>half</type></note>
        </measure>
        <measure number="2">
          <note><pitch><step>G</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
          <backup><duration>8</duration></backup>
          <note><pitch><step>A</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>half</type></note>
          <note><pitch><step>F</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>half</type></note>
        </measure>
      </part>
    </score-partwise>"""

    # Default single-voice mode remains unchanged
    single = musicxml_to_jianpu(raw)
    assert all(not m.secondary_events for m in single.measures)
    assert "V2:" not in single.to_text()

    # Polyphonic dual-voice mode extracts both voices, formats paired V1/V2 text, stacks SVG cleanly & exports PDF
    dual = musicxml_to_jianpu(raw, include_second_voice=True)
    assert [e.degree for e in dual.measures[0].events] == [1, 2, 3, 4]
    assert [e.degree for e in dual.measures[0].secondary_events] == [1, 5]
    assert [e.degree for e in dual.measures[1].events] == [5]
    assert [e.degree for e in dual.measures[1].secondary_events] == [6, 4]

    txt = dual.to_text()
    assert "V1:" in txt and "V2:" in txt

    svg = dual.to_svg()
    svg_root = etree.fromstring(svg.encode())
    v1_y = sorted({float(t.get("y")) for t in svg_root.xpath("//*[@data-voice='1']")})
    v2_y = sorted({float(t.get("y")) for t in svg_root.xpath("//*[@data-voice='2']")})
    assert v1_y and v2_y and (v2_y[0] - v1_y[0]) >= 40.0

    pdf_path = dual.to_pdf(tmp_path / "dual_jianpu.pdf")
    with pymupdf.open(pdf_path) as doc:
        assert len(doc) == 1
        page_txt = doc[0].get_text()
        assert "1" in page_txt and "5" in page_txt and "6" in page_txt
