"""End-to-end check against a visual reading of the handwritten violin page.

This is a development fixture, not independent validation of model accuracy.
The application never imports it. Durations are in 32nds. Grace notes have no
performed time. Fingerings, bowings and markings need separate proofreading.
"""
from pathlib import Path
import threading

import pytest
from lxml import etree as ET

from symscore.pdf_prep import detect_individual_staves, prepare_omr_pages
from symscore.validator import validate_musicxml

REFERENCE = """D5:6 E5:2 D5:4 C5:4
C5:4 A4:12
B4:6 B4:2 G4:4 E4:2 G4:2
G4:0 A4:16
A4:4 D5:2 D5:2 C5:6 A4:2
G4:4 E4:12
G4:2 E4:2 G4:2 A4:2 E4:6 D4:2
C4:4 A3:2 C4:2 D4:8
D5:6 E5:2 D5:4 C5:4
C5:4 A4:12
B4:6 B4:2 G4:4 E4:2 G4:2
G4:0 A4:16
A4:4 D5:2 D5:2 C5:6 A4:2
G4:4 E4:12
G4:2 E4:2 G4:2 A4:2 E4:0 G4:0 E4:6 C4:2
C4:0 D4:0 C4:4 A3:2 C4:2 C4:0 D4:8
r:4 D4+G4:4 r:4 F4+C5:4
r:4 C4+F4:4 r:4 D4:4
r:4 D4+G4:4 r:4 F4+C5:4
r:4 C4+F4:4 r:4 D4:4
r:4 D4+G4:4 r:4 F4+C5:4
r:4 C4+F4:4 r:4 D4:4
r:4 D4+G4:4 r:4 F4+C5:4
r:4 D4+A4:4 r:4 E4+C5:4
r:4 D4+A4:4 r:4 E4+C5:4
D5:8 G5:6 A5:2
G5:4 C5:3 B4:1 A4:8
D5:6 D5:2 G4:4 E4:2 G4:2
A4:8 E4:0 D4:8
D5:8 G5:6 A5:2
G5:2 C5:2 C5:2 B4:2 A4:8
D5:6 D5:2 G4:0 A4:0 G4:4 E4:2 G4:2
A4:2 A4:2 A4:0 B3:2 A3:2 D4:8
A4:2 A5:2 A5:0 B4:2 A4:2 D5:8
D6:8 G6:6 A6:2
G6:4 C6:3 B5:1 A5:8
D6:6 D6:2 G5:4 E5:2 G5:2
A5:8 E5:0 D5:8
D6:8 G6:6 A6:2
G6:2 C6:2 C6:2 B5:2 A5:8
D6:6 D6:2 G5:0 A5:0 G5:4 E5:2 G5:2
A5:2 A5:2 A5:0 B4:2 A4:2 D5:8
A4:2 A5:2 A5:0 B4:2 A4:2 D5:8
A5:4 D5:4 A5:4 D5:4
A5:2 D5:2 A5:2 D6:2 C6:6 A5:2
G5:8 C5:8
C5:2 A4:4 C5:2 C#5:2 E5:4 E5:2""".splitlines()


def events(content):
    root = ET.fromstring(content)
    assert len(root.findall("part")) == 1
    divisions = None
    result = []
    for measure in root.findall("part/measure"):
        div = measure.findtext("attributes/divisions")
        if div:
            divisions = int(div)
        assert divisions and divisions > 0
        tokens = []
        for n in measure.findall("note"):
            p = n.find("pitch")
            if p is not None:
                alter = {"0": "", "1": "#", "-1": "b"}[p.findtext("alter", "0")]
                value = p.findtext("step") + alter + p.findtext("octave")
            else:
                assert n.find("rest") is not None
                value = "r"
            ticks = 0 if n.find("grace") is not None else int(n.findtext("duration")) * 8
            assert ticks % divisions == 0
            if n.find("chord") is not None:
                assert tokens and tokens[-1][1] == ticks//divisions
                tokens[-1][0].append(value)
            else:
                tokens.append(([value], ticks//divisions))
        assert sum(t for _, t in tokens) == 16
        result.append(" ".join("+".join(sorted(ps, key=lambda x: (x[-1], "CDEFGAB".find(x[0]))))
                               + ":" + str(t) for ps, t in tokens))
    return result


def test_handwritten_rhythm_conflict_and_incomplete_repeats_rejected():
    pytest.importorskip("cv2")
    from symscore.manuscript import _assemble, _combine, Event, Unsupported
    note = Event(("F5",), 8)
    with pytest.raises(Unsupported, match="rhythm"):
        _combine([note], [note], [note], 16)
    with pytest.raises(Unsupported, match="repeat"):
        _assemble([([[Event((), 0, "repeat")]], [[]], [])], (2, 4))


def test_manuscript_edge_slices_and_missing_alt_divisions_safe():
    pytest.importorskip("cv2")
    import numpy as np
    from symscore.manuscript import _crosscheck_rows, _pitch

    # Left-edge x=20 (< 70) with local staff shifted down 8px (center=118 vs global middle=110)
    # must read local staff lines instead of taking an empty negative slice!
    ink = np.zeros((240, 400), dtype=np.uint8)
    lines = np.zeros((240, 400), dtype=np.uint8)
    for k in range(-2, 3):
        lines[118 + k * 17, 0:150] = 1
    assert _pitch(ink, lines, 110, 20, 110) == "C5"

    # Missing <divisions> in an alternate reading on an interior invalid measure must be skipped cleanly, never TypeError
    xml = ET.fromstring(
        '<score-partwise><part id="P1">'
        '<measure number="1"><attributes><divisions>4</divisions><time><beats>2</beats><beat-type>4</beat-type></time></attributes>'
        '<note><pitch><step>C</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice></note></measure>'
        '<measure number="2">'
        '<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice></note>'
        '<backup><duration>4</duration></backup>'
        '<note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>2</voice></note>'
        '</measure>'
        '<measure number="3"><note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice></note></measure>'
        '</part></score-partwise>'
    )
    blank = np.full((240, 1800), 255, dtype=np.uint8)
    bad_alt = ET.fromstring(
        '<score-partwise><part id="P1"><measure number="1"/><measure number="2"/><measure number="3"/></part></score-partwise>'
    )
    called = []
    def fake_read(strip):
        called.append(strip.shape)
        return bad_alt
    assert _crosscheck_rows(xml, blank, [(20, 220)], fake_read, None) == []
    assert len(called) == 1


def test_manuscript_pdf_to_musicxml(tmp_path, monkeypatch):
    pytest.importorskip("homr")
    from symscore.manuscript import transcribe
    source = next((Path(__file__).parents[1] / "samples").rglob("*思乡曲*.pdf"), None)
    if not source:
        pytest.skip("Manuscript sample is not installed")
    prep = prepare_omr_pages(source, tmp_path, target_width=1800, clean_pencil_noise=False)
    images = [Path(page["image_path"]) for page in prep["rendered_pages"]]
    assert not prep["skipped_pages"] and len(images) == 10
    assert [len(detect_individual_staves(p)) for p in images] == [9,10,9,8,9,8,10,9,9,6]
    from symscore import handwritten_omr as hw
    monkeypatch.setattr(hw, "find_gguf_handwritten_bundle", lambda: None)
    monkeypatch.setattr(hw, "find_handwritten_checkpoint", lambda: None)
    run = hw.run_local_handwritten_checkpoint(source, tmp_path / "read", pages=[1, 2])
    assert run["engine"] == "handwritten-continuation-homr" and run["pages_processed"] == 2
    combined = Path(run["musicxml_path"]).read_bytes()
    evidence = run["cross_check"]["manuscript"]
    assert evidence["page_starts"] == [1, 48] and evidence["meter_inferred"]
    assert evidence["slur_review"] == [57, 60, 95]
    assert evidence["rhythm_review"] == [54, 62, 68, 71, 78, 82, 96]
    before = tmp_path / "read" / "page_002.unverified.musicxml"
    assert before.is_file() and validate_musicxml(before).error_count == 8
    assert validate_musicxml(combined).error_count == 0
    page = ET.fromstring(combined)
    measures = page.findall("part/measure")
    assert [m.get("number") for m in measures] == list(map(str, range(1,100)))
    assert measures[47].find("print[@new-page='yes']") is not None
    assert measures[48].findtext("attributes/key/fifths") == "4"
    assert measures[52].findtext("attributes/key/fifths") == "4"
    assert [n.findtext("voice") for n in measures[52].findall("note")] == ["1"]+["2"]*5
    assert [n.findtext("duration") for n in measures[52].findall("note")] == ["48","12","6","6","12","12"]
    assert measures[52].findtext("note/pitch/alter") == "1"
    assert measures[52].findtext("note/pitch/step") == "F"
    assert measures[75].findtext("attributes/key/fifths") == "0"
    for n in [49,54,63,65,67]:
        chord=measures[n-1].findall("note")
        assert len(chord)==(2 if n in (63,65) else 4)
        assert chord[1].find("chord") is not None
        assert sorted(p.findtext("pitch/step")+p.findtext("pitch/octave") for p in chord[:2])==["B5","G5"]
    assert [n.get("type") for n in measures[66].findall("note/notations/slur")]==["start","stop"]
    assert len(measures[70].findall("note")) == 4 and measures[70].find("backup") is not None
    assert [n.findtext("duration") for n in measures[61].findall("note")] == ["6","6","6","3","3","24"]
    assert len(page.findall("part/measure/note/pitch")) > 420
    # The two high dyads each have hollow heads on the third and fifth ledger.
    raw_second = ET.parse(before).findall("part/measure")
    assert len(raw_second)==52
    for original,corrected in zip(raw_second[-2:],measures[-2:],strict=True):
        assert original.find("note/rest") is not None
        assert corrected.find("note/rest") is None
        assert len(corrected.findall("note/chord"))==1
        assert [(p.findtext("step"),p.findtext("octave")) for p in corrected.findall("note/pitch")]==[("E","6"),("B","6")]
    assert {98,99}.issubset(evidence["reread"])
    assert {76,77,78,79,80,82,84,85}.issubset(evidence["octave_review"])
    assert measures[80].find("note/notations/ornaments/inverted-turn") is not None
    assert [p.findtext("step") for p in measures[75].findall("note/pitch")] == list("DEDC")
    assert [p.findtext("octave") for p in measures[75].findall("note/pitch")] == ["6"] * 4
    assert measures[78].find("note/grace") is not None
    assert all(m.find("note/chord") is None for m in measures[75:82])
    assert all(i in evidence["review"] for i in range(48,100))
    # Restrict the manual pitch reference to the first page.
    for measure in measures[47:]:
        page.find("part").remove(measure)
    xml = ET.tostring(page)
    assert page.findtext("part-list/score-part/part-name") == "Violin I"
    with pytest.raises(ValueError, match="不同分谱"):
        hw.run_local_handwritten_checkpoint(source, tmp_path / "mixed", pages=[2,3])
    other = hw.run_local_handwritten_checkpoint(source, tmp_path / "v2", pages=[3])
    second = ET.parse(other["musicxml_path"])
    assert second.findtext("part-list/score-part/part-name") == "Violin II"
    # A preceding rest-digit pass switches off the detector in RapidOCR.
    # The next header must explicitly re-enable it in the same process.
    assert hw._handwritten_part_name(prep["rendered_pages"][4:6]) == "Viola"
    evidence_ii = other["cross_check"]["manuscript"]
    assert evidence_ii["multirests"] == [(17,7)]
    assert second.findtext("part/measure[@number='17']/attributes/measure-style/multiple-rest") == "7"
    assert [int(m.get("number")) for m in second.findall("part/measure") if m.find("print") is not None] == [7,13,24,29,34,39,44,49]
    repeated = second.find("part/measure[@number='29']")
    assert len(repeated.findall("note")) == 8
    assert len(repeated.findall("note/time-modification[actual-notes='6']")) == 8
    assert [n.findtext("duration") for n in repeated.findall("note")] == ["4","2","2","4"] * 2
    assert 29 in evidence_ii["beat_repeats"] and 29 in evidence_ii["review"]
    assert other["validation"]["error_count"] < validate_musicxml(tmp_path/"v2"/"page_003.unverified.musicxml").error_count
    assert evidence["two_bar_repeats"] == [19,21]
    assert evidence["meter"] == [2,4] and evidence["measures"] == 99
    assert 35 in evidence["review"]
    assert validate_musicxml(xml).error_count == 0
    assert len(REFERENCE) == 47 and sum(len(b.split()) for b in REFERENCE) == 203
    assert events(xml) == REFERENCE
    root = ET.fromstring(xml)
    assert [m.get("number") for m in root.findall("part/measure")
            if m.find("print[@new-system='yes']") is not None] == ["6", "11", "16", "23", "28", "33", "38", "43"]
    from symscore.editor import get_measure_detail, update_measure_notes
    notes = get_measure_detail(xml, "P1", "16")["notes"]
    notes[0].update(bow="up-bow", fingering="3")
    updated = update_measure_notes(xml, "P1", "16", notes)
    bar = ET.fromstring(updated).find("part/measure[@number='16']")
    assert bar.find("note/notations/technical/up-bow") is not None
    assert bar.findtext("note/notations/technical/fingering") == "3"
    assert len(bar.findall(".//grace[@slash='yes']")) == 3
    assert len(bar.findall(".//slur")) == 6 and len(bar.findall(".//fermata")) == 1
    assert events(updated) == REFERENCE
    stop = threading.Event()
    def cancel(*args):
        stop.set()
    with pytest.raises(RuntimeError, match="OMR_CANCELLED"):
        transcribe(images[0], "试读", "Violin I", cancel, stop)

