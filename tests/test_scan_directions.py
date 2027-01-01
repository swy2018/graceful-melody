"""Place OCR directions on the performing staff at the correct bar."""

from types import SimpleNamespace

import numpy as np
from lxml import etree as ET
from PIL import Image, ImageDraw

from symscore import text_enrich as te


def page(tmp_path, staffs=2):
    path = tmp_path / "orchestra.png"
    img = Image.new("L", (1000, 820), 255)
    dr = ImageDraw.Draw(img)
    regions = []
    for y in (200, 400, 600)[:staffs]:
        for i in range(5):
            dr.line((40, y + i * 10, 950, y + i * 10), fill=0, width=2)
        for x in [346, 950]:
            dr.line((x, y, x, y + 41), fill=0, width=3)
        regions.append({"x0": 0, "y0": y - 10, "x1": 1000, "y1": y + 55})
    img.save(path)
    return {"image_path": str(path), "page": 1, "staff_regions": regions}


def score(staffs=(1, 1)):
    root = ET.Element("score-partwise", version="4.0")
    parts = ET.SubElement(root, "part-list")
    for i, count in enumerate(staffs, 1):
        ET.SubElement(ET.SubElement(parts, "score-part", id=f"P{i}"), "part-name").text = f"Part {i}"
        p = ET.SubElement(root, "part", id=f"P{i}")
        for j in range(1, 3):
            m = ET.SubElement(p, "measure", number=str(j))
            if j == 1:
                ET.SubElement(m, "print", **{"new-system": "yes"})
                m.append(
                    ET.fromstring(
                        f"<attributes><divisions>4</divisions><time><beats>1</beats><beat-type>4</beat-type></time><staves>{count}</staves></attributes>"
                    )
                )
            m.append(
                ET.fromstring(
                    "<note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><type>quarter</type></note>"
                )
            )
    return ET.tostring(root)


def engine(monkeypatch, reads):
    calls = []

    def run(img, **kw):
        calls.append(kw["use_det"])
        if not kw["use_det"]:
            return None
        return SimpleNamespace(
            txts=[t for t, x, y in reads],
            scores=[0.99] * len(reads),
            boxes=[
                np.array([[x - 10, y - 5], [x + 10, y - 5], [x + 10, y + 5], [x - 10, y + 5]])
                for t, x, y in reads
            ],
        )

    monkeypatch.setattr(te, "_get_ocr", lambda: run)
    return calls


def test_dynamic_and_instruction_located_by_individual_staff(tmp_path, monkeypatch):
    calls = engine(
        monkeypatch, [("ff", 410, 462), ("pizz.", 230, 380), ("rit.", 90, 180), ("= 88", 210, 80)]
    )
    raw, changes = te.enrich_musicxml_from_scan_ocr(score(), [page(tmp_path)])
    root = ET.fromstring(raw)
    assert True in calls
    upper, lower = root.findall("part")
    assert lower.find("measure[@number='2']//ff") is not None
    assert upper.find(".//ff") is None
    assert lower.findtext("measure[@number='1']//words") == "pizz."
    assert upper.findtext("measure[@number='1']//words") == "rit."
    assert upper.findtext("measure[@number='1']//per-minute") == "88"
    assert [n.tag for n in upper.find("measure")][:2] == ["print", "attributes"]
    assert len(changes) == 4


def test_grand_staff_dynamic_does_not_move_to_violin(tmp_path, monkeypatch):
    engine(monkeypatch, [("mf", 512, 665)])
    raw, changes = te.enrich_musicxml_from_scan_ocr(score((1, 2)), [page(tmp_path, 3)])
    upper, keyboard = ET.fromstring(raw).findall("part")
    assert len(changes) == 1 and upper.find(".//mf") is None
    dr = keyboard.find("measure[@number='2']/direction")
    assert dr.find(".//mf") is not None and dr.findtext("staff") == "2"


def test_tempo_boundaries_and_existing_words(tmp_path, monkeypatch):
    engine(monkeypatch, [("Preston", 140, 180), ("Allegro", 220, 182), ("Allegro", 270, 183)])
    raw, changes = te.enrich_musicxml_from_scan_ocr(score((1,)), [page(tmp_path, 1)])
    assert len(changes) == 1
    assert [n.text for n in ET.fromstring(raw).findall(".//words")] == ["Allegro"]


def test_fused_staff_regions_and_unequal_bars(tmp_path, monkeypatch):
    scan = page(tmp_path)
    scan["staff_regions"] = [{"y0": 170, "y1": 470}]
    with Image.open(scan["image_path"]) as orig:
        img = orig.copy()
    draw = ImageDraw.Draw(img)
    # Vertical bracket, system start, double bar and a stem.
    for x in (31, 40, 346, 354, 950):
        draw.line((x, 200, x, 441), fill=0, width=3)
    draw.line((208, 200, 208, 241), fill=0, width=3)
    img.save(scan["image_path"])
    engine(monkeypatch, [("a tempo J = 80", 410, 165), ("arco", 410, 368), ("ff", 410, 466)])
    raw, changes = te.enrich_musicxml_from_scan_ocr(score(), [scan])
    hi, lo = ET.fromstring(raw).findall("part")
    assert hi.findtext("measure[@number='2']//per-minute") == "80"
    assert hi.findtext("measure[@number='2']//words") == "a tempo"
    assert lo.findtext("measure[@number='2']//words") == "arco"
    assert lo.find("measure[@number='2']//ff") is not None
    assert len(changes) >= 3


def test_both_staves_have_the_same_instruction(tmp_path, monkeypatch):
    engine(monkeypatch, [("div.", 265, 180), ("div.", 265, 377)])
    raw, changes = te.enrich_musicxml_from_scan_ocr(score((2,)), [page(tmp_path)])
    assert len(changes) == 2
    assert [d.findtext("staff") for d in ET.fromstring(raw).findall(".//direction")] == ["1", "2"]
    again, changes = te.enrich_musicxml_from_scan_ocr(raw, [page(tmp_path)])
    assert not changes and again == raw


def test_stitch_refuses_swapped_physical_staves(tmp_path):
    import pytest

    from symscore.omr import _concat_single_part_pages

    first, second, output = [tmp_path / f"{s}.musicxml" for s in ("first", "second", "joined")]
    first.write_bytes(score().replace(b"Part 1", b"Viola").replace(b"Part 2", b"Cello"))
    second.write_bytes(score().replace(b"Part 1", b"Cello").replace(b"Part 2", b"Viola"))
    with pytest.raises(ValueError, match="声部"):
        _concat_single_part_pages([first, second], output)
    assert not output.exists()


def test_stitch_preserves_native_page_breaks_and_instrument_ids(tmp_path):
    from symscore.omr import _concat_single_part_pages

    first, second, output = [tmp_path / f"{s}.musicxml" for s in ("first", "second", "joined")]
    data = (
        score((1,))
        .replace(
            b"</score-part>",
            b'<score-instrument id="P1-I1"><instrument-name>Cello</instrument-name></score-instrument></score-part>',
        )
        .replace(b"<type>", b'<instrument id="P1-I1"/><type>')
    )
    first.write_bytes(data)
    second.write_bytes(data.replace(b"P1", b"P12"))
    _, counts = _concat_single_part_pages([first, second], output)
    root = ET.parse(output)
    assert counts == [2, 2]
    assert root.xpath("//instrument/@id") == ["P1-I1"] * 4
    assert root.xpath("//measure[print/@new-page='yes']/@number") == ["3"]


def test_microtonal_cross_bar_tie_and_existing_slur():
    from symscore.omr import repair_omr_musicxml
    from symscore.validator import validate_musicxml

    root = ET.fromstring(score((1,)))
    n1, n2 = root.findall(".//note")
    ET.SubElement(n2.find("pitch"), "alter").text = "0.5"
    for n, t in zip([n1, n2], ["start", "stop"], strict=True):
        ET.SubElement(n, "tie", type=t)
        nt = ET.SubElement(n, "notations")
        ET.SubElement(nt, "tied", type=t)
        ET.SubElement(nt, "slur", type=t, number="1")
    data = ET.tostring(root)
    assert [(i.code, i.measure_number) for i in validate_musicxml(data).issues] == [
        ("tie_pitch_mismatch", "2")
    ]
    fixed, log = repair_omr_musicxml(data)
    assert any("illegal tie" in x for x in log)
    assert not ET.fromstring(fixed).xpath("//tie|//tied")
    assert ET.fromstring(fixed).xpath("//slur/@number") == ["1", "1"]
    assert validate_musicxml(fixed).valid


def test_dotted_metronome_preserves_pulse_and_does_not_parse_numbers_in_a_title(tmp_path, monkeypatch):
    engine(monkeypatch, [("Opus = 75", 115, 70), ("Allegro ♩. = 75", 130, 160), ("♪ = 112", 422, 162)])
    raw, changes = te.enrich_musicxml_from_scan_ocr(score((1,)), [page(tmp_path, 1)])
    first, second = ET.fromstring(raw).findall("part/measure")
    assert len(changes) == 2
    assert first.findtext(".//words") == "Allegro"
    assert first.find(".//beat-unit-dot") is not None
    assert first.findtext(".//beat-unit") == "quarter"
    assert first.findtext(".//per-minute") == "75"
    assert first.find(".//sound").get("tempo") == "112.5"
    assert second.findtext(".//beat-unit") == "eighth"
    assert second.find(".//sound").get("tempo") == "56"


def test_omr_never_loads_previous_output_when_child_writes_nothing(tmp_path, monkeypatch):
    import sys

    import pytest

    from symscore import omr, pdf_prep

    source = tmp_path / "scan.png"
    Image.new("L", (300, 300), 255).save(source)
    monkeypatch.setattr(
        pdf_prep,
        "prepare_omr_pages",
        lambda *a, **kw: {"rendered_pages": [{"page": 1, "image_path": str(source)}], "skipped_pages": []},
    )
    monkeypatch.setattr(pdf_prep, "extract_pdf_part_names", lambda *a, **kw: [])
    command = [sys.executable, "-c", "print('no recognized output')"]
    monkeypatch.setattr(omr, "detect_engines", lambda: omr.OmrEngineStatus(command, command, None))
    for engine in ("homr", "audiveris"):
        dest = tmp_path / engine
        stale = source.with_suffix(".musicxml") if engine == "homr" else dest / "audiveris_raw" / "scan.xml"
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_bytes(score((1,)))
        with pytest.raises(RuntimeError, match="no recognized output"):
            omr.run_omr(source, dest, engine=engine, enrich_text=False)
        assert stale.read_bytes() == score((1,))
        assert not (dest / "scan.musicxml").exists()


def test_pre_cancelled_recognition_does_not_start_a_child(tmp_path):
    import sys
    import threading

    import pytest

    from symscore.omr import _run_cancellable_cmd

    cancel = threading.Event()
    cancel.set()
    with pytest.raises(RuntimeError, match="OMR_CANCELLED"):
        _run_cancellable_cmd([str(tmp_path / "not-installed.exe"), sys.executable], cancel_event=cancel)


def test_dual_can_reject_a_false_dot_only_with_matching_independent_evidence():
    from symscore.omr import _crosscheck_augmentation_dots
    from symscore.validator import validate_musicxml

    original = score((1,))
    extra = original.replace(
        b"<duration>4</duration><type>quarter</type>",
        b"<duration>6</duration><type>quarter</type><dot/>",
        1,
    )
    assert validate_musicxml(extra).error_count == 1
    other = original.replace(b"<divisions>4", b"<divisions>8").replace(b"<duration>4", b"<duration>8")
    fixed, changes = _crosscheck_augmentation_dots(extra, other)
    assert len(changes) == 1 and validate_musicxml(fixed).error_count == 0
    assert [n.text for n in ET.fromstring(fixed).findall(".//duration")] == ["4", "4"]
    assert not ET.fromstring(fixed).findall(".//dot")
    for different in (other.replace(b">E<", b">F<"), other.replace(b"<beats>1", b"<beats>2"), extra):
        assert _crosscheck_augmentation_dots(extra, different) == (extra, [])
    assert _crosscheck_augmentation_dots(original, extra) == (original, [])


def test_ledger_lines_require_real_heads_and_a_flat_needs_its_own_bowl():
    import cv2

    from symscore.printed_review import _upper_head

    image = np.full((520, 940), 255, np.uint8)
    for y in range(240, 321, 20):
        image[y - 1 : y + 2, 33:898] = 0
    for y in range(140, 240, 20):
        image[y - 1 : y + 2, 380:420] = 0
    staff = {"y0": 239, "y1": 322}
    assert not _upper_head(image, staff, 400, 5, False)
    cv2.ellipse(image, (400, 140), (11, 9), -15, 0, 360, 0, -1)
    assert _upper_head(image, staff, 400, 5, False)
    assert not _upper_head(image, staff, 400, 5, True)
    image[105:154, 363:366] = 0
    assert not _upper_head(image, staff, 400, 5, True)
    cv2.ellipse(image, (370, 142), (6, 9), 10, 0, 360, 0, 2)
    assert _upper_head(image, staff, 400, 5, True)
    assert not _upper_head(image, staff, 400, 5, False)
    image[179:182, 380:420] = 255
    assert not _upper_head(image, staff, 400, 5, True)


def test_printed_locations_keep_pickup_number_and_part_id():
    from symscore.omr import _scan_layout

    root = ET.fromstring(score())
    for pt in root.findall("part"):
        for index, m in enumerate(pt.findall("measure")):
            m.set("number", str(index))
    root.findall("part")[1].set("id", "viola-left")
    spec = root.findall("part-list/score-part")[1]
    spec.set("id", "viola-left")
    spec.find("part-name").text = "Viola"
    got = _scan_layout(ET.tostring(root), [1, 1], ["P2:1"])
    assert got["page_starts"] == [1, 2] and got["measures"] == 2
    assert got["checks"] == [
        {
            "bar": 2,
            "number": "1",
            "part_id": "viola-left",
            "part_index": 1,
            "part_name": "Viola",
            "kind": "disagreement",
        }
    ]


def test_review_queue_targets_correct_part_and_offset_after_pickup():
    from symscore.omr import scan_review_checks

    root = ET.fromstring(score())
    viola = root.findall("part")[1]
    viola.set("id", "viola-left")
    spec = root.findall("part-list/score-part")[1]
    spec.set("id", "viola-left")
    spec.find("part-name").text = "Viola"
    for part in root.findall("part"):
        for number, measure in enumerate(part.findall("measure")):
            measure.set("number", str(number))
    issue = dict(severity="error", code="measure_duration_mismatch", measure="1", part_id="viola-left")
    validation = {"issues": [dict(issue, voice="2"), dict(issue, voice="3"), dict(issue, severity="warning")]}
    checks = scan_review_checks(ET.tostring(root), validation, {})
    assert [(c["part_name"], c["part_index"], c["bar"], c["number"], c["voice"]) for c in checks] == [
        ("Viola", 1, 2, "1", "2"),
        ("Viola", 1, 2, "1", "3"),
    ]


def test_review_queue_keeps_priority_and_reachable_locations_only():
    from symscore.omr import scan_review_checks

    flags = {"review": [1, 1, 2, 0, 3], "slur_review": [2], "reread": [2]}
    checks = scan_review_checks(score((1,)), {}, {"manuscript": flags})
    assert [(c["kind"], c["bar"]) for c in checks] == [("slur", 2), ("proof", 1)]
    flags["octave_review"] = [1]
    checks = scan_review_checks(score((1,)), {}, {"manuscript": flags})
    assert [(c["kind"], c["bar"]) for c in checks] == [("slur", 2), ("octave", 1)]
    assert scan_review_checks(score(), {"issues": []}, None) == []


def test_review_queue_surfaces_stage37_gscore_uncertain_markers():
    from symscore.omr import scan_review_checks

    root = ET.fromstring(score((1,)))
    m1 = root.find("./part[1]/measure[1]")
    m2 = root.find("./part[1]/measure[2]")
    m1.append(
        ET.fromstring(
            "<direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=2:1:ink%20smudge</other-direction></direction-type></direction>"
        )
    )
    m2.append(
        ET.fromstring(
            "<direction><direction-type><other-direction>GSCORE_UNCERTAIN:torn%20corner</other-direction></direction-type></direction>"
        )
    )
    checks = scan_review_checks(ET.tostring(root), {"issues": []}, None)
    assert [(c["kind"], c["bar"], c["voice"], c["detail"]) for c in checks] == [
        ("uncertain", 1, "2", "ink smudge"),
        ("uncertain", 2, "", "torn corner"),
    ]


def test_engines_reversed_chord_order_does_not_report_false_differences(tmp_path):
    from symscore.omr import _compare_measure_pitches

    base = ET.fromstring(score((1,)))
    bar = base.find("part/measure")
    bar.append(
        ET.fromstring(
            "<note><chord/><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>quarter</type></note>"
        )
    )
    a, b = tmp_path / "a.xml", tmp_path / "b.xml"
    a.write_bytes(ET.tostring(base))
    lower, upper = bar.findall("note/pitch/step")
    lower.text, upper.text = upper.text, lower.text
    b.write_bytes(ET.tostring(base))
    assert _compare_measure_pitches(a, b) == []
    upper.text = "F"
    b.write_bytes(ET.tostring(base))
    assert _compare_measure_pitches(a, b) == ["1"]


def test_dual_engine_recovery_and_page_identity(tmp_path, monkeypatch):
    import threading
    import pytest
    from symscore import omr

    pipeline = omr.run_omr
    monkeypatch.setattr(omr, "detect_engines", lambda: omr.OmrEngineStatus(["a"], ["h"], None))
    attempted = []
    cancel = threading.Event()

    def simulate(source, folder, *, engine, **options):
        attempted.append(engine)
        if source == "cancel" and engine == "homr":
            cancel.set()
            raise RuntimeError("interrupted")
        if source == "both" or source == engine:
            raise RuntimeError(engine + " unavailable")
        file = tmp_path / (engine + ".musicxml")
        file.write_bytes(score((1,)))
        return dict(engine=engine, musicxml_path=str(file), validation={"error_count": 0, "parts": [{"measure_count": 2}]},
                    rendered_pages=[{"page": 2 if source == "pages" and engine == "audiveris" else 1}],
                    pages_processed=1, page_counts=[2], repairs_applied=[])

    monkeypatch.setattr(omr, "run_omr", simulate)
    for failed, other in (("homr", "audiveris"), ("audiveris", "homr")):
        attempted.clear()
        result = pipeline(failed, tmp_path / failed, engine="dual")
        assert attempted == ["homr", "audiveris"]
        assert result["engine"] == other and result["cross_check"][failed + "_errors"] is None
        assert result["cross_check"][other + "_errors"] == 0
        assert any("仅" in text for text in result["repairs_applied"])
        assert (tmp_path / failed / (other + ".musicxml")).read_bytes() == score((1,))
    with pytest.raises(RuntimeError, match="HOMR.*Audiveris"):
        pipeline("both", tmp_path / "both", engine="dual")
    attempted.clear()
    with pytest.raises(RuntimeError, match="OMR_CANCELLED"):
        pipeline("cancel", tmp_path / "cancel", engine="dual", cancel_event=cancel)
    assert attempted == ["homr"]
    attempted.clear()
    mixed = pipeline("pages", tmp_path / "pages", engine="auto")
    assert attempted == ["homr", "audiveris"]
    assert mixed["cross_check"]["audiveris_errors"] is None
    assert any("页码" in line for line in mixed["repairs_applied"])


def test_text_enrich_handles_malformed_staves_and_skips_background_component(tmp_path, monkeypatch):
    bad_xml = score((1,)).replace(b"<staves>1</staves>", b"<staves>bad</staves>")
    engine(monkeypatch, [("Allegro", 220, 182)])
    raw, changes = te.enrich_musicxml_from_scan_ocr(bad_xml, [page(tmp_path, 1)])
    assert changes == [] and ET.fromstring(raw).find("part/measure") is not None
    compact = np.full((60, 200), 255, dtype=np.uint8)
    assert list(te._printed_dynamics(compact, [{"y0": 5, "y1": 45}])) == []
