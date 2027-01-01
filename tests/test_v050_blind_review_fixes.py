"""Non-vacuous regression tests for every concrete defect uncovered in the v0.5.0 blind review (F08-F14)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from symscore.editor import delete_measure, insert_measure
from symscore.jianpu import jianpu_to_musicxml, musicxml_to_jianpu
from symscore.ops import (
    ScoreAlignmentError,
    _canonical_measure_signature,
    _measure_duration_seconds,
    condense_divisi_parts,
    split_score,
)
from symscore.render import export_musicxml_to_pdf, render_musicxml_svgs
from symscore.validator import parse_musicxml, validate_musicxml


def _wrap_score(measures_xml: str, part_name: str = "Flute 1") -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<score-partwise version="4.0">'
        f'<part-list><score-part id="P1"><part-name>{part_name}</part-name></score-part></part-list>'
        f'<part id="P1">{measures_xml}</part></score-partwise>'
    ).encode("utf-8")


def test_f08_f09_condense_divisi_divisions_directions_offsets_and_cues(tmp_path: Path) -> None:
    # F08: bar 1 div_a=2, div_b=4 (lcm=4); bar 2 div_a=1, div_b=4 (lcm=4 == prev_out_div!)
    part_a = _wrap_score(
        """
        <measure number="1">
          <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
          <note><pitch><step>C</step><octave>5</octave></pitch><duration>8</duration><type>whole</type><voice>1</voice></note>
        </measure>
        <measure number="2">
          <attributes><divisions>1</divisions></attributes>
          <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><type>whole</type><voice>1</voice></note>
        </measure>
        """,
        "Flute 1",
    )
    part_b = _wrap_score(
        """
        <measure number="1">
          <attributes><divisions>4</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
          <note><pitch><step>A</step><octave>4</octave></pitch><duration>16</duration><type>whole</type><voice>1</voice></note>
        </measure>
        <measure number="2">
          <direction><direction-type><dynamics><p/></dynamics></direction-type><voice>1</voice></direction>
          <note><pitch><step>B</step><octave>4</octave></pitch><duration>16</duration><type>whole</type><voice>1</voice></note>
        </measure>
        """,
        "Flute 2",
    )
    condensed, meta = condense_divisi_parts(part_a, part_b)
    rep = validate_musicxml(condensed)
    assert rep.error_count == 0, rep.to_dict()
    assert meta["divisi_measures"] == [1, 2]

    # F09: whitespace-only <alter> MUST not crash _canonical_measure_signature
    ws_root = parse_musicxml(
        _wrap_score(
            '<measure number="1"><note><pitch><step>D</step><alter>  </alter><octave>5</octave></pitch><duration>4</duration></note></measure>'
        )
    )
    sig_ws = _canonical_measure_signature(ws_root.find("./part/measure"), 1)
    assert sig_ws and sig_ws[0][3] == ("pitch", "D", 0, "5")

    # F09: Flute 2 <p/> dynamic must be tagged voice=2 and survive split_divisi_voices round-trip
    root = parse_musicxml(condensed)
    bar2_dirs = root.findall("./part/measure[@number='2']/direction")
    assert any(d.find(".//dynamics/p") is not None and d.findtext("voice") == "2" for d in bar2_dirs)
    parts_dir = tmp_path / "split_roundtrip"
    split_res = split_score(condensed, parts_dir, split_divisi_voices=True)
    assert len(split_res) == 2
    p2_root = parse_musicxml(split_res[1].output_path)
    assert p2_root.find("./part/measure[@number='2']/direction//dynamics/p") is not None

    # F09: <forward>-offset bars must NOT be treated as unison
    off_a = _wrap_score(
        '<measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
        '<note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><type>half</type></note><forward><duration>2</duration></forward></measure>'
    )
    off_b = _wrap_score(
        '<measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
        '<forward><duration>2</duration></forward><note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><type>half</type></note></measure>'
    )
    _, off_meta = condense_divisi_parts(off_a, off_b)
    assert off_meta["divisi_measures"] == [1]

    # F09: Bar 1 pickup extent mismatch must raise ScoreAlignmentError
    pk_a = _wrap_score(
        '<measure number="0" implicit="yes"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
        '<note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration><type>quarter</type></note></measure>'
    )
    pk_b = _wrap_score(
        '<measure number="0" implicit="yes"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
        '<note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><type>half</type></note></measure>'
    )
    with pytest.raises(ScoreAlignmentError, match="pickup"):
        condense_divisi_parts(pk_a, pk_b)

    # F18 & F22: multi-part inputs and mismatched <transpose> must be rejected
    mp = (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>A</part-name></score-part><score-part id="P2"><part-name>B</part-name></score-part></part-list>'
        '<part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><rest measure="yes"/><duration>4</duration></note></measure></part>'
        '<part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><rest measure="yes"/><duration>4</duration></note></measure></part>'
        '</score-partwise>'
    ).encode("utf-8")
    with pytest.raises(ValueError, match="single-part"):
        condense_divisi_parts(mp, part_b)

    tr_b = _wrap_score(
        '<measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time>'
        '<transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>'
        '<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>'
    )
    tr_a = _wrap_score(
        '<measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
        '<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>'
    )
    with pytest.raises(ScoreAlignmentError, match="transpose"):
        condense_divisi_parts(tr_a, tr_b)


def test_f10_compound_meter_duration_seconds_and_bpm_guard() -> None:
    xml = _wrap_score(
        '<measure number="1"><attributes><divisions>2</divisions>'
        '<time><beats>2</beats><beat-type>4</beat-type><beats>3</beats><beat-type>8</beat-type></time>'
        '</attributes></measure>'
    )
    root = parse_musicxml(xml)
    secs = _measure_duration_seconds(root.findall("./part/measure"), default_bpm=60.0)
    # 2/4 (2q) + 3/8 (1.5q) = 3.5 quarters -> 3.5s at 60 BPM
    assert math.isclose(secs[0], 3.5, rel_tol=1e-6)
    with pytest.raises(ValueError, match="default_bpm"):
        _measure_duration_seconds(root.findall("./part/measure"), default_bpm=0.0)


def test_f11_render_str_path_nan_gutter_and_atomic_pdf(tmp_path: Path) -> None:
    xml_bytes = _wrap_score(
        '<measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key>'
        '<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
        '<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>'
    )
    xml_file = tmp_path / "score_path_test.musicxml"
    xml_file.write_bytes(xml_bytes)
    # Passing str path (not Path) MUST load file instead of passing path string to Verovio
    res = render_musicxml_svgs(str(xml_file))
    assert res["rendered_pages"] == 1
    assert "<svg" in res["svgs"][0]

    # NaN / Inf gutter MUST raise ValueError
    for bad in (float("nan"), float("inf"), -1.0, 121.0):
        with pytest.raises(ValueError, match="duplex_gutter_pt"):
            export_musicxml_to_pdf(str(xml_file), tmp_path / "bad.pdf", duplex_gutter_pt=bad)

    pdf_out = export_musicxml_to_pdf(str(xml_file), tmp_path / "ok_b4.pdf", paper_size="b4", duplex_gutter_pt=14.0)
    assert pdf_out.is_file() and pdf_out.read_bytes().startswith(b"%PDF-")


def test_f12_editor_clears_multirest_preserves_slash_and_deduplicates_attrs() -> None:
    xml = _wrap_score(
        """
        <measure number="1">
          <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><measure-style><multiple-rest>3</multiple-rest><slash type="start"/></measure-style></attributes>
          <note><rest measure="yes"/><duration>4</duration><type>whole</type></note>
        </measure>
        <measure number="2">
          <attributes><clef number="1"><sign>F</sign><line>4</line></clef></attributes>
          <note><rest measure="yes"/><duration>4</duration><type>whole</type></note>
        </measure>
        <measure number="3">
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
        </measure>
        """
    )
    # Deleting bar 2 leaves surviving bar 1 — assert cleanup truly cleared bar 1's <multiple-rest> (F30)
    after_del2 = delete_measure(xml, "P1", "2")
    r_del2 = parse_musicxml(after_del2)
    assert r_del2.find(".//multiple-rest") is None
    assert r_del2.find("./part/measure[@number='1']/attributes/measure-style/slash") is not None

    # Deleting bar 1 must NOT duplicate <clef> (number=None vs number="1")
    after_del1 = delete_measure(xml, "P1", "1")
    r_del1 = parse_musicxml(after_del1)
    assert r_del1.find(".//multiple-rest") is None
    bar1_clefs = r_del1.findall("./part/measure[@number='1']/attributes/clef")
    assert len(bar1_clefs) == 1 and bar1_clefs[0].findtext("sign") == "F"

    # Inserting before bar 1 clears <multiple-rest> while preserving <slash/> on original bar (now bar 2) (F09)
    after_ins = insert_measure(xml, "P1", "1", position="before")
    r_ins = parse_musicxml(after_ins)
    assert r_ins.find(".//multiple-rest") is None
    assert r_ins.find("./part/measure[@number='2']/attributes/measure-style/slash") is not None


def test_f13_f14_dual_voice_jianpu_roundtrip_forward_and_empty_bar_tie() -> None:
    xml = _wrap_score(
        """
        <measure number="1">
          <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
          <note><pitch><step>E</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
          <backup><duration>8</duration></backup>
          <forward><duration>4</duration><voice>2</voice></forward>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><tie type="start"/><voice>2</voice><type>half</type></note>
        </measure>
        <measure number="2">
          <note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
        </measure>
        """
    )
    jp = musicxml_to_jianpu(xml, include_second_voice=True)
    # F14: Voice 2 bar 1 must start with 2-beat rest (from <forward>) followed by tied C4 half note
    v2_bar1 = jp.measures[0].secondary_events
    assert len(v2_bar1) == 2
    assert v2_bar1[0].degree == 0 and v2_bar1[0].duration_quarters == 2
    assert v2_bar1[1].degree == 1 and v2_bar1[1].duration_quarters == 2 and v2_bar1[1].tied_to_next is True

    # F14 + F31: Empty bar 2 produces 0 tie paths; positive control with continuing tie produces 1 tie path!
    svg_empty = jp.to_svg()
    assert svg_empty.count("<path ") == 0

    xml_tied = _wrap_score(
        """
        <measure number="1">
          <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
          <note><pitch><step>E</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
          <backup><duration>8</duration></backup>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>8</duration><tie type="start"/><voice>2</voice><type>whole</type></note>
        </measure>
        <measure number="2">
          <note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
          <backup><duration>8</duration></backup>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>8</duration><tie type="stop"/><voice>2</voice><type>whole</type></note>
        </measure>
        """
    )
    svg_tied = musicxml_to_jianpu(xml_tied, include_second_voice=True).to_svg()
    assert svg_tied.count("<path ") == 1

    # F13: to_text() -> jianpu_to_musicxml() MUST round-trip dual-voice V1:/V2: cleanly!
    text = jp.to_text()
    assert "V1:" in text and "V2:" in text
    rt_bytes = jianpu_to_musicxml(text)
    assert validate_musicxml(rt_bytes).error_count == 0
    rt_root = parse_musicxml(rt_bytes)
    rt_bar1 = rt_root.find("./part/measure[@number='1']")
    assert rt_bar1 is not None
    assert rt_bar1.find("backup") is not None
    v2_notes = [n for n in rt_bar1.findall("note") if n.findtext("voice") == "2"]
    assert len(v2_notes) == 2 and v2_notes[0].find("rest") is not None and v2_notes[1].findtext("pitch/step") == "C"
