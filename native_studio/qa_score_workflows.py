"""Verify the native workspace with a pickup and optionally a five-part orchestral MusicXML file.

Set GRACEFUL_MELODY_QA_EXE to the isolated development build. The optional
--parts score must have five single-staff parts and the same bar count in each.
"""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pymupdf
from lxml import etree as ET


def run(
    exe: Path,
    tmp: Path,
    source: Path | None = None,
    *,
    support: bool = False,
    save: bool = False,
    demo_save: bool = False,
    symbols: bool = False,
    dictionary_guard: bool = False,
    scan_book: bool = False,
    result_port: int | None = None,
    jianpu: bool = False,
    update_port: int | None = None,
    extension_fixture: bool = False,
    dialogs: bool = False,
    repair: bool = False,
    create: bool = False,
    drop: bool = False,
) -> None:
    (tmp / "Temp").mkdir(exist_ok=create and source is not None)
    env = dict(
        os.environ,
        GRACEFUL_MELODY_SELFTEST_DIR=str(tmp),
        GRACEFUL_MELODY_DEV_ROOT="",
        TEMP=str(tmp / "Temp"),
        TMP=str(tmp / "Temp"),
        APPDATA=str(tmp / "Roaming"),
        LOCALAPPDATA=str(tmp / "Local"),
        SYMSCORE_DATA_DIR=str(tmp / "data"),
    )
    for key in list(env):
        if key.startswith("GM_QA_"):
            env.pop(key)
    command = [exe]
    if demo_save:
        env["GM_QA_DEMO_SAVE"] = "1"
    elif save:
        env["GM_QA_SAVE"] = "1"
        env["GM_QA_CLOSE"] = "1"
        command.append(tmp / "save_test.mscz")
    elif drop:
        env["GM_QA_DROP"] = "1"
    elif create:
        env["GM_QA_CREATE"] = "1"
        env["GRACEFUL_MELODY_SELFTEST_DIR"] = tmp.as_posix()
        if source is None:
            command.extend(["--session-type", "start-with-new"])
        else:
            command.append(str(source).replace("\\", "/"))
    elif dialogs or repair:
        env["GM_QA_DIALOGS"] = "1"
        if repair:
            env["GM_QA_REPAIR"] = "1"
    elif update_port:
        env["GM_QA_UPDATE"] = str(update_port)
        if extension_fixture:
            env["GM_QA_EXT_MOCK"] = "1"
    elif result_port:
        env["GM_QA_RESULT_PORT"] = str(result_port)
    elif scan_book:
        env.update(GM_QA_PARTS="1", GM_QA_SCAN_BOOK="1")
    elif dictionary_guard:
        env["GM_QA_DICTIONARY_GUARD"] = "1"
    elif symbols:
        env["GM_QA_DICTIONARY"] = "1"
    elif jianpu:
        env.update(GM_QA_PARTS="1", GM_QA_JP="1")
        command.append(tmp / "orchestra.mscz")
    elif support:
        env["GM_QA_SUPPORT"] = "1"
    elif source is None:
        env["GM_QA_PARTS"] = "1"
    else:
        env.update(GM_QA_ORCHESTRA="1", GM_QA_PICKUP="1")
        command.append(source)
    print(tmp, flush=True)
    with (tmp / ("reopen.log" if create and source else "console.log")).open("wb") as out:
        subprocess.run(command, env=env, cwd=exe.parent, stdout=out, stderr=out, timeout=265, check=True)


def verify_pickup(exe: Path, tmp: Path) -> None:
    r = ET.Element("score-partwise", version="4.0")
    names = ET.SubElement(r, "part-list")
    for idx, part in enumerate(["Violin I", "Violin II"], 1):
        pid = "P" + str(idx)
        ET.SubElement(ET.SubElement(names, "score-part", id=pid), "part-name").text = part
        current = ET.SubElement(r, "part", id=pid)
        for m in range(6):
            bar = ET.SubElement(current, "measure", number=str(m))
            if m == 0:
                bar.set("implicit", "yes")
                bar.append(
                    ET.fromstring(
                        "<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>"
                    )
                )
            if idx == 1 and m in (1, 3, 5):
                ET.SubElement(
                    ET.SubElement(ET.SubElement(bar, "direction"), "direction-type"), "rehearsal"
                ).text = "ABC"[m // 2]
            bar.append(
                ET.fromstring(
                    f"<note><pitch><step>{'CDEFGAB'[m]}</step><octave>{2 if idx == 2 and m == 3 else 6 - idx}</octave></pitch><duration>{4 if m else 1}</duration><voice>1</voice><type>{'whole' if m else 'quarter'}</type></note>"
                )
            )
    src = tmp / "pickup.musicxml"
    src.write_bytes(ET.tostring(r, xml_declaration=True, encoding="utf8"))
    run(exe, tmp, src)
    info = json.loads((tmp / "selftest_report.json").read_text("utf8"))
    assert info["saved_mscz"] and info["has_score"]

    def events(key):
        score = ET.parse(tmp / (key + ".musicxml"))
        return [
            [
                int(n.findtext("octave")) * 12
                + {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[n.findtext("step")]
                + int(n.findtext("alter", "0"))
                for n in pt.findall("measure/note/pitch")
            ]
            for pt in score.findall("part")
        ]

    orig = events("original")
    changed = events("selected")
    assert ET.parse(tmp / "last.musicxml").xpath(
        "//part[@id='P2']/measure[@number='4']/attributes/clef/sign/text()"
    ) == ["C"]
    assert info["measure_count"] == 6
    assert len(orig) == 2 and all(len(p) == 6 for p in orig)
    assert changed[0] == orig[0] and changed[1] == [
        v + (2 if i in (1, 2) else 0) for i, v in enumerate(orig[1])
    ]
    assert events("undo") == orig
    assert info["rehearsal_mark_count"] == 3 and info["choose_part"] and info["choose_all"]
    expected = {
        "all_second": (1, range(6), 2),
        "all_pitches": (-1, range(6), 12),
        "named_range": (1, [3, 4], 2),
        "pickup_only": (1, [0], 2),
        "first_bar": (1, [1], 2),
        "tail_range": (1, [4, 5], 2),
        "pickup_selection": (1, [0], 2),
    }
    problems = []
    for name, (idx, bars, delta) in expected.items():
        target = [
            [v + (delta if (idx < 0 or idx == pi) and mi in bars else 0) for mi, v in enumerate(part)]
            for pi, part in enumerate(orig)
        ]
        if not info[name] or events(name) != target:
            problems.append(name)
    for k in ["jump_A", "jump_C", "all_clefs", "marked_first"]:
        if not info[k]:
            problems.append(k)
    if info["marked_first"]:
        ff = ET.parse(tmp / "marked_first.musicxml").xpath("//measure[.//ff]/@number")
        if ff != ["1"]:
            problems.append(("ff", ff))
    if info["all_clefs"]:
        assert ET.parse(tmp / "all_clefs.musicxml").xpath(
            "//measure[@number='0']/attributes/clef/sign/text()"
        ) == ["C", "C"]
    assert info["validation_click"] and len(info["validation_rows"]) == 1
    issue = info["validation_rows"][0]
    assert (
        issue["part"] == "Violin II"
        and issue["code"] == "VIOLIN_RANGE"
        and issue["staffIndex"] == 1
        and issue["position"] == 4
    )
    assert info["validation_jump"] and info["marked_issue"]
    assert ET.parse(tmp / "marked_issue.musicxml").xpath("//part[measure[.//ff]]/@id") == ["P2"]
    assert ET.parse(tmp / "marked_issue.musicxml").xpath("//measure[.//ff]/@number") == ["3"]
    assert not problems, problems
    print("Pickup, part selection, marked ranges, validation targets and undo passed")


def verify_multirest_layout(part_xml: Path, project: ET._Element, measure_count: int) -> list[tuple[int, int]]:
    # MuseScore inserts a display measure after the first physical bar of
    # each group. Single-bar display rests are legitimate, but never count
    # as proof that the MusicXML multi-rest hints survived export.
    bars = ET.parse(part_xml).findall("part/measure")
    assert len(bars) == measure_count > 0
    expected = []
    for index, bar in enumerate(bars, 1):
        value = bar.findtext(".//multiple-rest")
        if value is not None:
            assert int(value) > 1 and index + int(value) - 1 <= measure_count
            expected.append((index, int(value)))
    physical = 0
    actual = []
    for bar in project.findall("Score/Staff/Measure"):
        value = bar.findtext("multiMeasureRest")
        if value is None:
            physical += 1
        else:
            assert int(value) >= 1 and physical > 0
            if int(value) > 1:
                actual.append((physical, int(value)))
    assert physical == measure_count, (part_xml, physical, measure_count)
    assert actual == expected, (part_xml, expected, actual)
    return actual


def verify_parts(exe: Path, tmp: Path, source: Path) -> None:
    parts = ET.parse(source).findall("part")
    if len(parts) != 5 or not parts[0].findall("measure"):
        raise ValueError("Provide five single-staff parts")
    count = len(parts[0].findall("measure"))
    assert all(len(part.findall("measure")) == count for part in parts)
    full = tmp / "orchestra.musicxml"
    shutil.copyfile(source, full)
    run(exe, tmp)
    assert full.read_bytes() == source.read_bytes()
    rep = json.loads((tmp / "parts.json").read_text("utf8"))

    def read_pitches(name):
        tree = ET.parse(tmp / (name + "_edit.musicxml"))
        return [
            (
                i,
                12 * int(n.findtext("octave"))
                + {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[n.findtext("step")]
                + float(n.findtext("alter", "0")),
            )
            for i, m in enumerate(tree.findall("part/measure"), 1)
            for n in m.findall("note/pitch")
        ]

    base = read_pitches("before")
    assert sum(i == 11 for i, _ in base) > 0
    assert (
        read_pitches("after") == read_pitches("during") == [(i, n + 2 if i == 11 else n) for i, n in base]
    )
    t = rep["parts_test"]
    expected = {
        "split_mode",
        "split_demo",
        "edit",
        "no_stale",
        "edited_while_busy",
        "no_late",
        "cancel_external",
        "reset_ptChk",
        "reset_dvChk",
        "reset_mrChk",
        "split_external",
        "cancel_batch",
        "batch_pdf",
        "collision",
        "batch_mscz",
        "external_edit",
        "preview",
        "choose",
        "remove",
        "clear",
        "rechoose",
        "merge",
    }
    changes = [rep[k + "_switched"] for k in ("ptChk", "dvChk", "mrChk")]
    print("Activated three option changes", changes, flush=True)
    assert changes == [True, True, True]
    assert set(t) == expected and all(v is True for v in t.values()), t
    assert len(rep["expected_queue"]) == 5 and rep["queue_first"] == rep["expected_queue"]
    assert rep["queue_after_remove"] == rep["expected_queue"][1:] and rep["queue_after_clear"] == []
    for key, n in [("preview", 1), ("merged", 5)]:
        r = json.loads((tmp / (key + ".json")).read_text("utf8"))
        print(key, r["opened"], r["parts"], r["measure_count"])
        assert r["has_score"] and r["saved"] and r["parts"] == n and r["measure_count"] == count
        with zipfile.ZipFile(tmp / (key + ".mscz")) as z:
            assert z.testzip() is None
    files = sorted((tmp / "batch").glob("*.pdf"))
    assert len(files) == 5
    for f in files:
        with pymupdf.open(f) as doc:
            print(f.name, len(doc))
            assert len(doc) > 0 and all(
                len(page.get_drawings()) or len(page.get_text().strip()) > 50 for page in doc
            )
        with zipfile.ZipFile(f.with_suffix(".mscz")) as z:
            assert z.testzip() is None
            score = ET.fromstring(
                z.read(next(n for n in z.namelist() if n.endswith(".mscx") and "/" not in n))
            )
            part_xml = Path(rep["split_folder"]) / f.with_suffix(".musicxml").name
            rests = verify_multirest_layout(part_xml, score, count)
            print("Long rests", f.stem, rests)
    merged = ET.parse(rep["merge_path"])
    assert len(merged.findall("part")) == 5
    assert all(len(part.findall("measure")) == count for part in merged.findall("part"))
    print("PASS parts", len(t))


def verify_demo_save(exe: Path, tmp: Path) -> None:
    """Exercise first-save protection on the isolated build's bundled example only."""
    repo = Path(__file__).resolve().parents[1]
    asset = exe.parent.parent / "assets/demo_canon.mscz"
    if b"GM_QA_DEMO_SAVE" not in exe.read_bytes() or not exe.resolve().is_relative_to(repo):
        raise RuntimeError("Demo test needs the isolated executable in the project workspace")
    if not asset.is_file() or asset.samefile(repo / "assets/demo_canon.mscz") or asset.is_symlink():
        raise RuntimeError("Use an independent QA copy of the bundled demo")
    seed = asset.read_bytes()
    assert seed == (repo / "assets/demo_canon.mscz").read_bytes()
    run(exe, tmp, demo_save=True)
    report = json.loads((tmp / "demo_save.json").read_text("utf8"))
    print(report, flush=True)
    expected = {"opened", "edited", "cancel_shortcut", "save_button", "resave", "intact"}
    assert set(report["steps"]) == expected and all(val is True for val in report["steps"].values())
    assert Path(report["suggested"]).resolve().is_relative_to(tmp.resolve() / "QtProfile")
    assert Path(report["picked"]).resolve() == (tmp / asset.name).resolve()
    assert asset.read_bytes() == seed
    with zipfile.ZipFile(tmp / asset.name) as project:
        assert project.testzip() is None
        score, = [name for name in project.namelist() if name.endswith(".mscx") and "/" not in name]
        assert ET.fromstring(project.read(score)).find("Score") is not None
    print("PASS example cancel, Ctrl+S, same-name user file, second save and original")


def verify_save(exe: Path, tmp: Path) -> None:
    """Save, undo past the saved revision, cancel close, redo and branch."""
    original = Path(__file__).resolve().parents[1] / "assets" / "demo_canon.mscz"
    seed = original.read_bytes()
    (tmp / "save_test.mscz").write_bytes(seed)
    run(exe, tmp, save=True)
    assert original.read_bytes() == seed
    result = json.loads((tmp / "save.json").read_text("utf8"))
    steps = result["steps"]
    assert set(steps) == {
        "clean",
        "edit",
        "button",
        "history_open",
        "history_start",
        "no_op_redo",
        "history_saved",
        "history_tools",
        "history_tab",
        "undo",
        "shortcut",
        "redo",
        "menu",
        "undo_saved",
        "cancel_close",
        "back_to_saved",
        "copy_is_not_save",
        "branch",
        "save_branch",
    } and all(v is True for v in steps.values()), result

    def pitches(path):
        with zipfile.ZipFile(path) as archive:
            assert archive.testzip() is None
            name = next(n for n in archive.namelist() if n.endswith(".mscx") and "/" not in n)
            root = ET.fromstring(archive.read(name))
            return [int(n.text) for n in root.findall("Score/Staff/Measure/voice/Chord/Note/pitch")]

    assert result["history_start_label"] and result["history_saved_label"]
    assert result["history_start_label"] != result["history_saved_label"]

    def written_pitches(name):
        tree = ET.parse(tmp / (name + ".musicxml"))
        return [
            12 * (int(p.findtext("octave")) + 1)
            + [0, 2, 4, 5, 7, 9, 11]["CDEFGAB".index(p.findtext("step"))]
            + int(p.findtext("alter", "0"))
            for p in tree.findall("part/measure/note/pitch")
        ]

    start = written_pitches("history_start")
    assert len(start) == 307 and written_pitches("history_saved") == [pitch + 2 for pitch in start]
    baseline = pitches(original)
    assert len(baseline) == 307
    for name, delta in {
        "button": 2,
        "shortcut": 0,
        "menu": 2,
        "copy": 0,
        "branch": 7,
        "save_test": 7,
    }.items():
        actual = pitches(tmp / (name + ".mscz"))
        assert actual == [n + delta for n in baseline], name
    print("Passed", len(steps), "save and close checks for", len(baseline), "notes")


def verify_support(exe: Path, tmp: Path) -> None:
    run(exe, tmp, support=True)
    report = json.loads((tmp / "support.json").read_text("utf8"))
    checks = report["support"]
    expected = {
        "extensions",
        "refresh",
        "confirm_target",
        "cancel_remove",
        "retained",
        "extensions_close",
        "extensions_x",
        "about",
        "stable",
        "beta",
        "switch_back",
        "check",
        "diagnostics",
        "snapshot",
        "summary_wrap",
        "about_close",
        "about_x",
    }
    assert set(checks) == expected and all(v is True for v in checks.values()), checks
    for channel in ("stable", "beta"):
        info = report["reply_" + channel]
        assert info.get("channel") == channel
        assert info.get("latestVersion") and not info.get("error"), info
        print(channel, info["latestVersion"], info.get("localAhead"))
    fake = tmp / "UserData/soundfonts/FluidR3Mono_GM.sf3"
    assert fake.read_bytes() == b"QA placeholder. Never installed."
    archives = list((tmp / "UserData/exports").glob("GracefulMelody_Diagnostics_*.zip"))
    assert len(archives) == 1
    with zipfile.ZipFile(archives[0]) as archive:
        assert archive.testzip() is None
        files = [i.filename for i in archive.infolist() if not i.is_dir()]
        assert len(files) == 1 and Path(files[0]).name == "diagnostics_summary.json"
        data = json.loads(archive.read(files[0]))
        assert set(data) == {
            "app_version",
            "timestamp",
            "os",
            "arch",
            "custom_symbols_count",
            "recent_scores_count",
            "extensions",
        }
        packs = data["extensions"]
        assert len(packs) == 3 and all(set(item) == {"id", "installed"} for item in packs)
        assert any(item["id"] == "orchestral_soundfont" and item["installed"] for item in packs)
    print("PASS support", len(checks))


def verify_drop(exe: Path, tmp: Path) -> None:
    """Deliver actual Qt drag events with file URLs, then verify the new score window."""
    repo = Path(__file__).resolve().parents[1]
    score = tmp / "演出 #2.mscz"
    photo = tmp / "排练 #3 & 100%.PNG"
    book = tmp / "乐团 A+B.pdf"
    shutil.copyfile(repo / "assets/demo_canon.mscz", score)
    shutil.copyfile(repo / "flutter_app/assets/brand/app_logo.png", photo)
    with pymupdf.open() as doc:
        doc.new_page().insert_text((32, 64), "Brahms - page 1")
        doc.save(book)
    (tmp / "folder.pdf").mkdir()
    (tmp / "remarks.txt").write_text("notes", encoding="utf8")
    original = {p: p.read_bytes() for p in [score, photo, book]}
    run(exe, tmp, drop=True)
    report = json.loads((tmp / "drop.json").read_text("utf8"))
    print(report, flush=True)
    checks = report["checks"]
    expected = {
        "leave",
        "leave_intact",
        "photo",
        "photo_route",
        "range",
        "many",
        "remote",
        "directory",
        "missing",
        "unknown",
        "kept",
        "busy",
        "kept_busy",
        "book",
        "book_route",
        "range_cleared",
        "score",
        "opened",
    }
    assert set(checks) == expected and all(checks.values()), [k for k in checks if not checks[k]]
    assert Path(report["input"]).samefile(book)
    child = json.loads((tmp / "opened_drop.json").read_text("utf8"))
    assert child["has_score"] and child["measure_count"] == 49 and Path(child["file"]).samefile(score)
    assert all(p.read_bytes() == before for p, before in original.items())
    print("PASS native drag and drop", len(checks))


def verify_create(exe: Path, tmp: Path) -> None:
    """Create a duet in the wizard. Reopen the file and check the actual score."""
    run(exe, tmp, create=True)
    new = json.loads((tmp / "created.json").read_text("utf8"))
    print(new, flush=True)
    checks = new["checks"]
    assert set(checks) == {
        "wizard",
        "initial",
        "flute",
        "oboe",
        "next",
        "title",
        "composer",
        "back",
        "retain",
        "finish",
        "created",
        "save",
        "xml",
    } and all(checks.values())
    source = tmp / "created.mscz"
    before = source.read_bytes()
    with zipfile.ZipFile(source) as archive:
        assert archive.testzip() is None
        file = next(f for f in archive.namelist() if f.endswith(".mscx") and "/" not in f)
        root = ET.fromstring(archive.read(file))
        assert len(root.findall("Score/Part")) == 2
        assert [len(staff.findall("Measure")) for staff in root.findall("Score/Staff")] == [32, 32]
    run(exe, tmp, source, create=True)
    opened = json.loads((tmp / "reopened.json").read_text("utf8"))
    print(opened, flush=True)
    assert opened["checks"] == {"reopen": True, "xml": True}
    assert opened["measures"] == new["measures"] == 32
    assert source.read_bytes() == before
    for name in ("created", "reopened"):
        score = ET.parse(tmp / (name + ".musicxml"))
        assert [len(part.findall("measure")) for part in score.findall("part")] == [32, 32]
        assert "排练 7 · L'été" in list(score.getroot().itertext())
        assert "Dvořák" in list(score.getroot().itertext())
        instruments = [p.findtext("part-name") for p in score.findall("part-list/score-part")]
        print(name, instruments)
        assert instruments[0] in ("Flute", "长笛") and instruments[1] in ("Oboe", "双簧管")
    print("PASS native wizard, two parts, title, composer, save and reopen")


def verify_repair(exe: Path, tmp: Path) -> None:
    """Choose a bad file then a repairable copy. Check the imported score and both originals."""
    wrong = tmp / "Wrong.xml"
    dirty = tmp / "弦乐 #2.musicxml"
    original = b"""<score-partwise version="4.0">\x07
      <part-list><score-part id="P1"><part-name>Cello</part-name></score-part></part-list>
      <part id="P1"><measure number="1"><attributes><divisions>4</divisions>
      <time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>0</duration><type>quarter</type></note>
      <note><rest/><duration>12</duration><type>half</type><dot/></note></measure>
      <measure number="2"><note><rest measure="yes"/><duration>16</duration></note></measure>
      """
    # The missing closing tags must trigger an explicit partial recovery notice.
    wrong.write_bytes(b"<invalid/>")
    dirty.write_bytes(original)
    run(exe, tmp, repair=True)
    result = json.loads((tmp / "dialogs.json").read_text("utf8"))
    print(result, flush=True)
    assert wrong.read_bytes() == b"<invalid/>" and dirty.read_bytes() == original
    assert set(result["dialogs"]) == {"repair_cancel", "reject_bad", "repair_open", "intact"}
    assert all(ok is True for ok in result["dialogs"].values())
    child = json.loads((tmp / "repair.json").read_text("utf8"))
    print("reopened repair", child, flush=True)
    assert child["has_score"] and child["parts"] == 1 and child["measure_count"] == 2
    files = list((tmp / "UserData/exports").glob("*_repaired.musicxml"))
    assert len(files) == 1 and Path(child["arguments"][-1]).samefile(files[0])
    fixed = ET.parse(files[0])
    assert fixed.xpath("//note/duration/text()") == ["4", "12", "16"]
    assert fixed.findtext(".//part-name") == "Cello"
    assert "可能缺段" in result["repair_final_message"]
    assert result["repair_displayed"] == result["repair_final_message"]
    print("PASS repair dialog, error, copy and original, native 2-bar reopen")


def verify_dialogs(exe: Path, tmp: Path) -> None:
    """Check both title-bar layouts, their dialogs and child processes."""
    seed = (Path(__file__).resolve().parents[1] / "assets/demo_canon.mscz").read_bytes()
    names = {"open": "节日 & Suite.mscz", "recent": "Rehearsal.mscz"}
    for name in names.values():
        (tmp / name).write_bytes(seed)
    run(exe, tmp, dialogs=True)
    result = json.loads((tmp / "dialogs.json").read_text("utf8"))
    checks = result["dialogs"]
    print(result, flush=True)
    assert set(checks) == {
        "open_cancel",
        "repair_cancel",
        "parts",
        "export",
        "palette",
        "mixer",
        "open_selected",
        "recent",
        "wide_parts",
        "wide_export",
        "new",
        "intact",
    }
    assert all(value is True for value in checks.values())
    assert all(result[key] for key in ("export_active", "clear_export", "select_export"))
    assert result["label_color"].lower() == "#ffffff"
    for key, name in names.items():
        opened = json.loads((tmp / (key + ".json")).read_text("utf8"))
        assert opened["has_score"] and opened["measure_count"] == 49 and opened["parts"] == 1
        assert Path(opened["file"]).samefile(tmp / name)
        assert (tmp / name).read_bytes() == seed
    new = json.loads((tmp / "new.json").read_text("utf8"))
    assert new["wizard"] and not new["has_score"]
    assert "start-with-new" in new["arguments"]
    print("PASS native dialogs", len(checks))


def verify_update(exe: Path, tmp: Path) -> None:
    """Test the UI against a loopback release server. The payload is only plain text."""
    import hashlib
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    if b"GM_QA_UPDATE" not in exe.read_bytes():
        raise RuntimeError("The development update fixture is required")
    name = "GracefulMelody-0.6.0-Setup-x64.exe"
    url = "https://github.com/swy2018/graceful-melody/releases/download/v0.6.0/" + name
    payload = b"QA text fixture only"
    checksum = hashlib.sha256(payload).hexdigest().encode("ascii")
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path.startswith("/repos/swy2018/graceful-melody/releases"):
                requests.append("metadata")
                data = json.dumps(
                    [
                        {
                            "tag_name": "v0.6.0",
                            "assets": [
                                {"name": name, "browser_download_url": url, "size": len(payload)},
                                {"name": name + ".sha256", "browser_download_url": url + ".sha256"},
                            ],
                        }
                    ]
                ).encode("utf8")
            elif self.path.endswith("/" + name):
                requests.append("download")
                attempt = requests.count("download")
                data = payload[:-1] if attempt == 3 else payload
                if attempt == 1:
                    time.sleep(1.8)
            elif self.path.endswith("/" + name + ".sha256"):
                requests.append("checksum")
                data = checksum
                if requests.count("checksum") == 1:
                    time.sleep(1.8)
            else:
                self.send_error(404)
                return
            try:
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            run(exe, tmp, update_port=server.server_port)
        finally:
            server.shutdown()
            thread.join(timeout=3)
    result = json.loads((tmp / "update.json").read_text("utf8"))
    print(requests, result["checks"], result["progress"], flush=True)
    assert requests == ["metadata", "download", "download", "checksum", "download", "download", "checksum"]
    checks = result["checks"]
    assert set(checks) == {
        "dirty",
        "open",
        "available",
        "save_first",
        "undo",
        "return",
        "busy",
        "cancel",
        "verify",
        "cancel_verify",
        "size",
        "defer",
        "verified_file",
        "window",
    }
    assert all(value is True for value in checks.values())
    assert result["progress"]["reason"] == "launcher"
    assert Path(result["progress"]["path"]).read_bytes() == payload
    print("PASS simulated native update", len(checks))


def verify_extension_fixture(exe: Path, tmp: Path) -> None:
    """Text-only local responses. No valid package or checksum is ever supplied."""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    assert b"GM_QA_EXT_MOCK" in exe.read_bytes()
    asset = "GracefulMelody-Ext-OrchestralSF-v1.zip"
    base = "https://github.com/swy2018/graceful-melody/releases/download/extensions-v1/"
    received = []
    payload = b"Test only - not a real pack"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path.endswith("/tags/extensions-v1"):
                received.append("manifest")
                if received.count("manifest") == 1:
                    time.sleep(2.1)
                data = json.dumps({"assets": [
                    {"name": asset, "browser_download_url": base + asset, "size": len(payload)},
                    {"name": asset + ".sha256", "browser_download_url": base + asset + ".sha256"},
                ]}).encode()
            elif self.path.endswith("/" + asset):
                received.append("download")
                data = payload[:-1] if received.count("download") == 1 else payload
            elif self.path.endswith("/" + asset + ".sha256"):
                received.append("checksum")
                if received.count("download") == 2:
                    time.sleep(2.2)
                data = b"0" * 64
            else:
                self.send_error(404)
                return
            try:
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            run(exe, tmp, update_port=server.server_port, extension_fixture=True)
        finally:
            server.shutdown()
            thread.join(timeout=3)
    info = json.loads((tmp / "extension.json").read_text("utf8"))
    print(received, info, flush=True)
    tests = info["checks"]
    assert set(tests) == {"open", "manifest", "locked", "cancel_manifest", "size", "verify",
                          "cancel_verify", "instant", "checksum", "not_installed", "close"}
    assert all(tests.values()), tests
    assert received == ["manifest", "manifest", "download", "manifest", "download", "checksum",
                        "manifest", "download", "checksum"]
    assert not (tmp / "UserData/soundfonts/FluidR3Mono_GM.sf3").exists()
    print("PASS simulated extension", len(tests), "cancel_ms", info["cancel_ms"])


def verify_results(exe: Path, tmp: Path) -> None:
    import io
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from PIL import Image

    content = io.BytesIO()
    Image.new("L", (320, 160), 255).save(content, "PNG")
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            name = self.path.rsplit("/", 1)[-1]
            requests.append(name)
            if name == "failed.musicxml":
                time.sleep(0.3)
                self.send_error(503)
                return
            result = content.getvalue() if name == "ok.png" else b"not an image"
            self.send_response(200)
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            self.wfile.write(result)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        task = threading.Thread(target=server.serve_forever, daemon=True)
        task.start()
        try:
            run(exe, tmp, result_port=server.server_port)
        finally:
            server.shutdown()
            task.join(timeout=5)
    checks = json.loads((tmp / "results.json").read_text("utf8"))["checks"]
    print(requests, checks, flush=True)
    assert requests == ["failed.musicxml", "broken.png", "ok.png"]
    assert (tmp / "UserData/exports/preview.png").read_bytes() == content.getvalue()
    assert set(checks) == {"missing", "pending", "failed", "invalid", "preview", "xml"} and all(checks.values())
    print("PASS result download", len(checks))


def verify_scan_book(exe: Path, tmp: Path) -> None:
    from urllib.parse import urlsplit
    from urllib.request import url2pathname

    from PIL import Image, ImageDraw

    frames = []
    for i in range(3):
        im = Image.new("L", (480, 640), 255)
        pen = ImageDraw.Draw(im)
        for line in range(5):
            y = 90 + i * 140 + 12 * line
            pen.line((30, y, 450, y), fill=0, width=4)
        frames.append(im)
    scan = tmp / "三页 #1.tiff"
    frames[0].save(scan, save_all=True, append_images=frames[1:])
    original = scan.read_bytes()
    (tmp / "broken.png").write_bytes(b"not an image")
    run(exe, tmp, scan_book=True)
    result = json.loads((tmp / "scanbook.json").read_text("utf8"))
    print(result, flush=True)
    assert scan.read_bytes() == original
    assert len(result["pages"]) == 3
    for index, uri in enumerate(result["pages"]):
        page_path = Path(url2pathname(urlsplit(uri).path))
        with Image.open(page_path) as page:
            assert page.width == 1600
            y = int((92 + index * 140) * page.height / 640)
            assert page.getpixel((800, y)) < 20
    keys = {"panel", "pick", "start", "first", "second", "third", "end", "previous",
            "hide", "restore", "zoom", "shot", "switch", "invalid"}
    assert set(result["checks"]) == keys and all(result["checks"].values()), result["checks"]
    print("PASS scan book", len(keys))


def verify_dictionary_guard(exe: Path, tmp: Path) -> None:
    from contextlib import nullcontext

    from symscore.symbol_dict import SymbolDictionary

    row = {"id": "qa_sentinel", "raw_label": "mit D.", "canonical": "con sord."}
    for case, rows in [
        ("duplicate", [row, dict(row, raw_label="D.")]),
        ("invalid", [row, {"raw_label": 29}]),
        ("locked", [row]),
    ]:
        profile = tmp / case
        store = SymbolDictionary(profile / "UserData/custom_symbols")
        original = json.dumps({"entries": rows}, ensure_ascii=False).encode("utf8")
        store.db_path.write_bytes(original)
        with (store._writer() if case == "locked" else nullcontext()):
            run(exe, profile, dictionary_guard=True)
            result = json.loads((profile / "guard.json").read_text("utf8"))
            assert result["loaded"] == (1 if case == "locked" else 0), result
            assert result["add"] is False and result["remove"] is False, result
            assert result["add_message"] and result["remove_message"], result
            assert store.db_path.read_bytes() == original
        if case == "locked":
            assert store.delete_entry("qa_sentinel")
        print("PASS dictionary", case, result["add_message"], flush=True)


def verify_symbols(exe: Path, tmp: Path) -> None:
    from collections import Counter

    db = tmp / "UserData/custom_symbols/custom_symbols.json"
    db.parent.mkdir(parents=True)
    # Additional orchestra fields must survive an add/remove cycle.
    original = {"schema_version": "1.0.0", "orchestra": {"name": "排练 B"}, "entries": []}
    db.write_text(json.dumps(original, ensure_ascii=False), encoding="utf8")
    run(exe, tmp, symbols=True)
    checks = json.loads((tmp / "symbols.json").read_text("utf8"))["checks"]
    print(checks, flush=True)
    required = [
        "before",
        "panel",
        "empty",
        "raw",
        "canon",
        "meaning",
        "add",
        "insert",
        "undo",
        "duplicate",
        "language",
        "prefix",
        "alias",
        "enter",
        "term",
        "remove",
        "restore",
    ]
    assert set(checks) == set(required) and all(checks.values())

    def markings(filename):
        return Counter(
            w.text for w in ET.parse(tmp / (filename + ".musicxml")).findall(".//direction-type/words")
        )

    before = markings("before")
    assert markings("muted") == before + Counter(["con sord."])
    assert markings("vibrate") == before + Counter(["l.v."])
    assert before == markings("afterUndo") == markings("restored")
    stored = json.loads(db.read_text("utf8"))
    assert stored == original, stored
    print("PASS symbols", len(checks))


def verify_jianpu(exe: Path, tmp: Path, source: Path) -> None:
    target = tmp / "orchestra.mscz"
    shutil.copyfile(source, target)
    run(exe, tmp, jianpu=True)
    info = json.loads((tmp / "jianpu.json").read_text("utf8"))
    checks = info["jianpu"]
    assert set(checks) == set(
        [
            "orchestra",
            "quick_cancel",
            "quick_pdf",
            "quick_wrong_suffix",
            "quick_uppercase",
            "jp_wrong_suffix",
            "jp_truncated",
            "panel",
            "select_part",
            "convert",
            "enlarge",
            "close",
            "cancel_pdf",
            "export",
            "switch",
            "restore",
            "fixed",
            "typed",
            "no_old_preview",
            "reverse",
            "prompt",
            "keep",
            "ask_again",
            "replace",
        ]
    ) and all(checks.values()), checks
    assert source.read_bytes() == target.read_bytes()
    assert "Violin II" in info["part_message"]
    assert (tmp / "jianpu.pdf").read_bytes() == Path(info["original_pdf"]).read_bytes()
    for rejected in ["not-a-pdf.musicxml", "wrong.mscz", "bad_export.pdf"]:
        assert not (tmp / rejected).exists(), rejected
    for name in ["score.pdf", "jianpu.pdf", "concert.PDF"]:
        with pymupdf.open(tmp / name) as doc:
            assert len(doc) > 0 and all(p.get_drawings() or len(p.get_text().strip()) > 30 for p in doc)
    r = json.loads((tmp / "preview.json").read_text("utf8"))
    assert r["has_score"] and r["parts"] == 1 and r["measure_count"] == 2 and r["saved"]
    score = ET.parse(r["opened"])
    assert score.findtext("part-list/score-part/part-name") == "Violin II"
    notes = score.findall("part/measure/note/pitch")
    assert [n.findtext("step") for n in notes] == list("CDEFGABC")
    assert [n.findtext("octave") for n in notes] == ["4"] * 7 + ["5"]
    with zipfile.ZipFile(tmp / "preview.mscz") as z:
        assert z.testzip() is None
    print("PASS jianpu", len(checks))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("QA assertions require normal Python mode")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parts", type=Path)
    parser.add_argument(
        "--save", action="store_true", help="Test save, undo, close and branching on a copy"
    )
    parser.add_argument(
        "--support", action="store_true", help="Also check live release metadata and the extension dialog"
    )
    parser.add_argument("--demo-save", action="store_true", help="Check local Save As on the bundled example")
    parser.add_argument("--symbols", action="store_true")
    parser.add_argument("--dictionary-guard", action="store_true")
    parser.add_argument("--scan-book", action="store_true")
    parser.add_argument("--result-fixture", action="store_true")
    parser.add_argument("--extension-fixture", action="store_true")
    parser.add_argument(
        "--jianpu", type=Path, help="99-bar, five-staff .mscz with Violin II as the second part"
    )
    parser.add_argument("--update-fixture", action="store_true", help="Use loopback and a text marker only")
    parser.add_argument("--dialogs", action="store_true")
    parser.add_argument("--repair", action="store_true")
    parser.add_argument("--create", action="store_true")
    parser.add_argument("--drop", action="store_true")
    args = parser.parse_args()
    binary = Path(os.environ["GRACEFUL_MELODY_QA_EXE"]).resolve(strict=True)
    if "GracefulMelodyQA_%1".encode("utf-16-le") not in binary.read_bytes():
        raise RuntimeError("Use an isolated development build")
    root = Path(__file__).resolve().parents[1]
    verify_pickup(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.drop:
        verify_drop(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.create:
        verify_create(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.repair:
        verify_repair(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.dialogs:
        verify_dialogs(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.update_fixture:
        verify_update(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.extension_fixture:
        verify_extension_fixture(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.result_fixture:
        verify_results(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.scan_book:
        verify_scan_book(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.dictionary_guard:
        verify_dictionary_guard(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.symbols:
        verify_symbols(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.jianpu:
        verify_jianpu(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)), args.jianpu)
    if args.demo_save:
        verify_demo_save(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.save:
        verify_save(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.support:
        verify_support(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)))
    if args.parts:
        verify_parts(binary, Path(tempfile.mkdtemp(prefix="scratch_native_", dir=root)), args.parts)
