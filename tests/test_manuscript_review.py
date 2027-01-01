"""Optical checks must be supported by actual marks, including in silent bars."""

from copy import deepcopy
from pathlib import Path
from threading import Event

import numpy as np
import pytest
from lxml import etree as ET

from symscore.manuscript_patterns import (
    _check_marks,
    _check_rest,
    _single_marks,
    verify_patterns,
)
from symscore.manuscript_review import _fit, _high_pickup, _lengths, _repair_slot
from symscore.validator import validate_musicxml


def _bar(pitch="E", dur=24):
    sound = f"<pitch><step>{pitch}</step><octave>4</octave></pitch>" if pitch else "<rest/>"
    return ET.fromstring(
        f"<measure><note>{sound}<duration>{dur}</duration><voice>1</voice><type>half</type></note></measure>"
    )


def test_review_requires_divisible_time_and_matching_pitches():
    note = _bar(dur=8)
    assert _fit(note, 4, 12) is None
    assert _fit(note, 12, 4).findtext("note/duration") == "24"
    assert note.findtext("note/duration") == "8"
    assert not _repair_slot(note, [_bar("C"), _bar("C")], 24, 12)
    assert _repair_slot(note, [_bar(), _bar()], 24, 12)
    assert _lengths(note) == {"1": 24}
    assert not _repair_slot(note, [_bar(), _bar()], 24, 12)
    tied = _bar(dur=12)
    ET.SubElement(tied.find("note"), "tie", type="start")
    assert not _repair_slot(tied, [_bar(), _bar()], 24, 12)
    two = _bar(dur=12)
    ET.SubElement(ET.SubElement(two, "backup"), "duration").text = "12"
    second = deepcopy(two.find("note"))
    second.find("voice").text = "2"
    two.append(second)
    assert not _repair_slot(two, [_bar(), _bar()], 24, 12)
    assert _lengths(two) == {"1": 12, "2": 12}


def test_rest_after_lower_note_requires_independent_ink():
    bar = _bar()
    ET.SubElement(ET.SubElement(bar, "backup"), "duration").text = "24"
    low = _bar("D", 12).find("note")
    low.find("type").text = "quarter"
    low.find("voice").text = "2"
    ET.SubElement(low, "stem").text = "down"
    bar.append(low)
    assert not _check_rest(bar, [], 120, 460, 12)
    assert not _check_rest(bar, [(150, "low")], 120, 460, 12)
    assert _lengths(bar) == {"1": 24, "2": 12}
    assert _check_rest(bar, [(329, "low")], 120, 460, 12)
    assert _lengths(bar) == {"1": 24, "2": 24}
    assert bar.find("note[voice='2']/rest") is not None
    assert not _check_rest(bar, [(329, "low")], 120, 460, 12)


def test_ledger_without_visible_grace_preserves_original():
    m = _bar("C", 36)
    m.insert(
        0,
        ET.fromstring(
            "<attributes><key><fifths>4</fifths></key><clef><sign>F</sign><line>4</line></clef></attributes>"
        ),
    )
    ET.SubElement(m.find("note"), "dot")
    raw = ET.tostring(m)
    calls = []

    def read(strip, meter):
        calls.append(strip.shape)
        root = ET.fromstring("<score-partwise><part/></score-partwise>")
        choice = _bar("E", 8)
        attr = deepcopy(m.find("attributes"))
        ET.SubElement(attr, "divisions").text = "4"
        choice.insert(0, attr)
        root.find("part").append(choice)
        return root

    blank = np.full((420, 1800), 255, np.uint8)
    assert not _high_pickup(blank, 150, 300, [m], read, ("2", "4"), 12)
    assert len(calls) == 2 and calls[0] != calls[1]
    assert ET.tostring(m) == raw


def test_blank_row_cannot_turn_rests_into_repeats():
    blank = np.full((252, 1800), 255, np.uint8)
    assert not list(_single_marks(blank))
    r = ET.fromstring("<score-partwise><part/></score-partwise>")
    part = r.find("part")
    part.extend([_bar(), _bar("D"), _bar(None), _bar(None)])
    original = ET.tostring(r)
    assert not _check_marks(list(part), blank, [400, 820, 1250, 1690], 24)
    assert ET.tostring(r) == original
    cancel = Event()
    cancel.set()
    with pytest.raises(RuntimeError, match="OMR_CANCELLED"):
        verify_patterns(r, blank, [(40, 205)], cancel)


def test_double_bass_repeat_pair_and_upper_ledger(tmp_path, monkeypatch):
    pytest.importorskip("homr")
    from symscore import handwritten_omr as hw

    source = next((Path(__file__).parents[1] / "samples").rglob("*思乡曲*.pdf"), None)
    if not source:
        pytest.skip("Manuscript sample is not installed")
    monkeypatch.setattr(hw, "find_handwritten_checkpoint", lambda: None)
    monkeypatch.setattr(hw, "find_gguf_handwritten_bundle", lambda: None)
    run = hw.run_local_handwritten_checkpoint(source, tmp_path / "bass", pages=[9, 10])
    summary = run["cross_check"]["manuscript"]
    assert summary["page_starts"] == [1, 63] and summary["measures"] == 99
    assert summary["multirests"] == [(14, 3), (80, 3)]
    assert {19, 20, 21, 22, 63, 70, 71, 72, 73}.issubset(summary["reread"])
    assert validate_musicxml(Path(run["musicxml_path"])).error_count == 0
    bars = ET.parse(run["musicxml_path"]).findall("part/measure")
    assert bars[48].findtext("attributes/key/fifths") == "4"
    assert [b.findtext("note/pitch/step") for b in bars[48:50]] == ["E", "D"]
    assert len(bars[49].findall("note")) == 2
    assert bars[49].find("note/rest") is not None and bars[49].findtext("note/pitch/alter") == "1"
    assert [b.findtext("note/pitch/step") for b in bars[16:22]] == ["C", "D"] * 3
    assert all(b.find("note/rest") is not None for b in bars[16:22])
    for b in [bars[62], *bars[68:73]]:
        assert len(b.findall("note")) == 2
        assert b.find("note/grace") is not None and b.findtext("note/pitch/alter") == "1"
        assert [p.findtext("step") for p in b.findall("note/pitch")] == ["F", "E"]
    assert [p.findtext("octave") for p in bars[62].findall("note/pitch")] == ["4", "4"]
    assert bars[62].find("note/dot") is None
    original = tmp_path / "bass" / "page_010.unverified.musicxml"
    assert validate_musicxml(original).error_count > 0
    assert ET.parse(original).find("part/measure/note/dot") is not None


def _read_pair(tmp_path, monkeypatch, page):
    pytest.importorskip("homr")
    from symscore import handwritten_omr as hw

    source = next((Path(__file__).parents[1] / "samples").rglob("*思乡曲*.pdf"), None)
    if not source:
        pytest.skip("Manuscript sample is not installed")
    monkeypatch.setattr(hw, "find_handwritten_checkpoint", lambda: None)
    monkeypatch.setattr(hw, "find_gguf_handwritten_bundle", lambda: None)
    dest = tmp_path / f"part{page}"
    out = hw.run_local_handwritten_checkpoint(source, dest, pages=[page, page + 1])
    assert out["engine"] == "handwritten-continuation-homr" and out["pages_processed"] == 2
    assert not out["skipped_pages"]
    path = Path(out["musicxml_path"])
    summary = out["cross_check"]["manuscript"]
    assert summary["review"] == list(range(1, 100))
    result = validate_musicxml(path)
    assert result.error_count == result.warning_count == 0
    raw_files = [dest / f"page_{p:03d}.unverified.musicxml" for p in [page, page + 1]]
    assert all(raw.is_file() and validate_musicxml(raw).error_count > 0 for raw in raw_files)
    bars = ET.parse(path).findall("part/measure")
    assert [m.get("number") for m in bars] == list(map(str, range(1, 100)))
    assert [i for i, m in enumerate(bars, 1) if m.find("print[@new-page='yes']") is not None] == [
        summary["page_starts"][1]
    ]
    return bars, summary


def test_second_violin_divided_voices_and_sextuplet_boundaries(tmp_path, monkeypatch):
    bars, summary = _read_pair(tmp_path, monkeypatch, 3)
    assert summary["page_starts"] == [1, 55]
    assert summary["multirests"] == [(17, 7)]
    assert [n.findtext("duration") for n in bars[4].findall("note")] == ["18", "6", "24"]
    assert len(bars[37].findall("note/time-modification[actual-notes='6']")) == 8
    assert len(bars[37].findall(".//breath-mark")) == 2
    assert [n.findtext("pitch/step") for n in bars[54].findall("note[pitch]")] == ["C", "G", "B"]
    assert bars[54].find("note/grace") is not None
    for m, kind in zip(bars[68:70], ["start", "stop"], strict=True):
        assert m.findtext("note/pitch/step") == "E" and m.findtext("note/pitch/octave") == "6"
        assert m.findtext("note/pitch/alter", "0") == "0" and m.find("note/accidental") is None
        assert m.find("note/tie").get("type") == kind
    assert bars[70].findtext("note/accidental") == "natural"
    assert all(len(b.findall("note")) == 1 and b.findtext("note/type") == "half" for b in bars[70:72])


def test_viola_triplet_stems_after_clef_change(tmp_path, monkeypatch):
    bars, summary = _read_pair(tmp_path, monkeypatch, 5)
    assert summary["page_starts"] == [1, 54]
    assert bars[47].findtext("attributes/clef/sign") == "C"
    assert bars[78].findtext("attributes/clef/line") == "3"
    assert [p.findtext("step") for p in bars[78].findall("note/pitch")] == list("ECBC")
    assert [p.findtext("step") for p in bars[80].findall("note/pitch")] == list("GGAB")
    assert bars[80].findall("note")[1].findtext("pitch/alter") == "1"
    for src, dst in [(55, 57), (56, 58)]:
        notes = bars[src - 1].findall("note")
        assert len(notes) == 8 and len(bars[dst - 1].findall("note/pitch")) == 7
        assert [ET.tostring(n, with_tail=False) for n in notes] == [
            ET.tostring(n, with_tail=False) for n in bars[dst - 1].findall("note")
        ]
    assert bars[57][-1].tag == "barline" and bars[57][-1].find("repeat[@direction='backward']") is not None
    assert bars[84].find("attributes/key") is None
    assert bars[84].findtext("note/accidental") == "sharp"
    assert bars[84].findtext("note/pitch/alter") == "1"
    assert bars[86].find("note/pitch[step='F']") is not None
    assert bars[86].find("note/pitch[step='F']/alter") is None
    assert bars[86].findtext("note/accidental") == "flat"
    assert {10, 25, 34, 43, 44, 45, 46, 53, 55, 75}.issubset(summary["reread"])
    assert [n.findtext("pitch/step") for n in bars[9].findall("note")] == list("EEDAC")
    assert bars[34].findtext("attributes/clef/sign") == "G"
    assert [p.findtext("step") for p in bars[33].findall("note/pitch")] == list("ADAD")
    for m in bars[43:45]:
        assert len(m.findall("note")) == 9
        assert m.findtext("backup/duration") == "24"
        assert [n.findtext("pitch/step") for n in m.findall("note[voice='2']")] == [None, "A", None, "F"]
        assert len(m.findall("note/time-modification[actual-notes='3']")) == 9
    assert [p.findtext("step") for p in bars[74].findall("note/pitch")] == list("ACAC")


def test_cello_divisi_survives_repeats_and_grace_notes(tmp_path, monkeypatch):
    bars, summary = _read_pair(tmp_path, monkeypatch, 7)
    assert summary["page_starts"] == [1, 54]
    assert {46, 48, 49, 50, 51, 58, 59, 67, 69, 70, 71, 72, 73, 74, 78, 89, 90}.issubset(summary["reread"])
    assert bars[45].findtext("attributes/clef/sign") == "F"
    assert bars[45].findtext("note[voice='2']/pitch/step") == "G"
    assert len(bars[45].findall("note/time-modification[actual-notes='6']")) == 3
    assert bars[48].findtext("attributes/key/fifths") == "4"
    for before, after in [(49, 51), (50, 52), (69, 70), (71, 72)]:

        def events(bar):
            return [
                (
                    n.findtext("pitch/step"),
                    n.findtext("pitch/alter"),
                    n.findtext("pitch/octave"),
                    n.findtext("voice"),
                    n.findtext("duration"),
                )
                for n in bar.findall("note")
            ]

        first = events(bars[before - 1])
        assert len(first) >= 4 and first == events(bars[after - 1])
    assert bars[65].find("attributes/clef") is None
    assert bars[65].find("note[voice='2']/grace") is not None
    assert [n.findtext("pitch/step") for n in bars[65].findall("note[voice='2']")] == list("GBCFDCB")
    assert [n.findtext("pitch/step") for n in bars[67].findall("note")] == ["F", "E"]
    assert bars[67].findtext("note/pitch/octave") == "3"
    for m in bars[68:74]:
        assert m.find("note[voice='2']/grace") is not None
        assert m.findtext("note[voice='2']/pitch/step") == "F"
        assert m.findtext("backup/duration") == "24"
    assert bars[70].findtext("note[voice='1']/accidental") == "natural"
    assert bars[85].findtext("attributes/clef/sign") == "F"
    assert [n.findtext("pitch/step") for n in bars[88].findall("note[voice='2']")] == list("EGE")
    assert [n.findtext("pitch/step") for n in bars[89].findall("note[voice='1']")] == list("CCED")


def test_no_bass_reference_on_blank_or_non_bass_staff():
    from symscore.manuscript_groups import _bass_dots, _lower_grace, _recover_bass_line

    ink = np.zeros((244, 1800), np.uint8)
    assert not _bass_dots(ink)
    assert _lower_grace(ink, 140, 480, 12, 4) is None
    row = [_bar("C", dur=8) for i in range(4)]
    initial = [ET.tostring(m) for m in row]

    def reject(*_):
        pytest.fail("no independent evidence for clef change")

    assert not _recover_bass_line(row, 255 - ink * 255, [485, 886, 1250, 1701], ink, 12, 0, reject)
    assert [ET.tostring(m) for m in row] == initial


def test_false_key_change_needs_visible_marks():
    from symscore.manuscript_keys import _sharp_run, _verticals, verify_keys

    blank = np.full((600, 1800), 255, np.uint8)
    assert not _verticals(255 - blank)
    assert not _sharp_run([(10, -51, -11), (16, -58, -14)], 4, "G2")
    root = ET.Element("score-partwise")
    pt = ET.SubElement(root, "part")
    for i, key in enumerate([4, 1, 4]):
        m = _bar("G")
        m.set("number", str(i + 1))
        pt.append(m)
        m.insert(
            0,
            ET.fromstring(
                f"<attributes><key><fifths>{key}</fifths></key><clef><sign>G</sign><line>2</line></clef></attributes>"
            ),
        )
        m.insert(0, ET.fromstring('<print new-system="yes"/>'))
    before = ET.tostring(root)
    assert verify_keys(root, blank, [(0, 200), (200, 400), (400, 600)]) == []
    assert ET.tostring(root) == before


def test_compact_alto_clef_is_not_a_double_or_repeat_bar():
    from symscore.manuscript_keys import _alto_dividers

    ink = np.zeros((220, 1800), dtype="uint8")
    for y in (76, 93, 110, 127, 144):
        ink[y : y + 2, 100:1750] = 1
    ink[82:139, 720:726] = 1
    ink[80:142, 730:733] = 1
    ink[98:104, 739:744] = 1
    ink[117:123, 739:744] = 1
    ink[76:146, 771:774] = 1
    assert not list(_alto_dividers(ink))
    ink[100:104, 731:740] = 1
    ink[117:121, 731:740] = 1
    assert len(list(_alto_dividers(ink))) == 1
    # A dark right margin must not throw and invalidate earlier corrections.
    ink[82:139, -4:] = 1
    assert len(list(_alto_dividers(ink))) == 1


def test_ledger_tie_requires_complete_ledgers_and_clear_margin():
    from symscore.manuscript_keys import _bare_high_head

    ink = np.zeros((320, 350), np.uint8)
    ink[65:160, 151:154] = 1
    for y in [70, 90, 110]:
        ink[y - 2 : y + 3, 133:168] = 1
    ink[62:78, 143:153] = 1
    assert _bare_high_head(ink, 70, 270, 3)
    assert not _bare_high_head(ink, 70, 270, 2)
    ink[46:87, 108:110] = 1
    ink[49:90, 116:118] = 1
    ink[59:63, 104:122] = 1
    ink[75:79, 104:122] = 1
    assert not _bare_high_head(ink, 70, 270, 3)
    assert not _bare_high_head(ink * 0, 70, 270, 3)
