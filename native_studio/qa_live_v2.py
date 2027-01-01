"""Run the isolated native self-test against a rebuilt development tree.
Installer and uninstaller tests require a disposable Windows VM.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def verify_controls(directory):
    """Read the actual score after each action, including undo and range boundaries."""
    from collections import Counter
    from xml.etree import ElementTree as ET

    checks = json.loads((directory/"matrix.json").read_text(encoding="utf-8"))["matrix"]
    assert len(checks)>=50 and all(value is True for value in checks.values()), checks
    def read(name):
        return ET.parse(directory/(name+".musicxml"))

    def pitches(name):
        bars = read(name).findall("part/measure")
        assert len(bars)==49
        return [(i,12*int(n.findtext("octave"))+dict(C=0,D=2,E=4,F=5,G=7,A=9,B=11)[n.findtext("step")]
                 +float(n.findtext("alter","0"))) for i,m in enumerate(bars,1) for n in m.findall("note/pitch")]

    def marks(name):
        root = read(name)
        return Counter([n.text for n in root.findall(".//direction-type/words")]
                       +[n.tag for n in root.findall(".//direction-type/dynamics/*")])

    baseline = pitches("marks_base")
    assert len(baseline)==307 and sum(11<=i<=14 for i,_ in baseline)==32
    for code,delta in {"P8":12, "-P8":-12, "M2":2, "-M2":-2, "P5":7, "-m3":-3}.items():
        assert pitches("preset_"+code)==[(i,n+delta if 11<=i<=14 else n) for i,n in baseline],code
    for label in ["pizz.","arco","div.","unis.","rit.","a tempo","con sord.","sul G","pp","p","mp","mf","f","ff"]:
        assert marks("mark_"+label)==marks("marks_base")+Counter([label]),label
    for key,kind,line,octave in [("bass","F","4","0"),("treble","G","2","0"),("tenor","C","4","0"),
                                 ("alto","C","3","0"),("treble_8va","G","2","1"),("treble_8vb","G","2","-1")]:
        current=None
        for index,measure in enumerate(read("clef_"+key).findall("part/measure"),1):
            clef=measure.find("attributes/clef")
            if clef is not None:
                current=(clef.findtext("sign"),clef.findtext("line"),clef.findtext("clef-octave-change","0"))
            assert current==((kind,line,octave) if 11<=index<=14 else ("G","2","0")), (key,index,current)
    assert pitches("matrix_end")==baseline and marks("matrix_end")==marks("marks_base")


def verify_transport(directory: Path) -> None:
    """Verify actual playback, editing mode and menu actions in the QA profile."""
    report = json.loads((directory / "transport.json").read_text(encoding="utf-8"))
    assert report["has_score"] and report["clicked"] and report["resume"]
    for phase in ("initial", "started", "advanced", "space", "paused", "resumed", "end"):
        status = report[phase]
        playing = phase in {"started", "advanced", "resumed"}
        assert status["running"] is playing, (phase, status)
        assert ("暂停" if playing else "播放") in status["label"], (phase, status)
    assert report["advanced"]["time"] > report["started"]["time"]
    assert report["resumed"]["time"] > report["paused"]["time"]
    assert report["noteInput"] and report["noteExit"]
    for panel in ("palettesPanel", "mixerPanel", "inspectorPanel"):
        initial, changed, restored = report[panel]
        assert changed != initial and restored == initial, (panel, report[panel])
    assert report["width"] == 1280
    for action in ("zoomIn", "zoomOut", "zoomReset"):
        assert report[action + "Open"] and report[action + "Hit"], action
    assert report["zoomInAfter"] > report["zoomInBefore"] > 0
    assert 0 < report["zoomOutAfter"] < report["zoomOutBefore"]
    assert report["zoomResetBefore"] != 100 and report["zoomResetAfter"] == 100
    assert report["recentCount"] == 1 and report["recentLabel"] == "QA first"
    assert report["recentOpen"] and report["recentClear"] and report["recentRemaining"] == 0
    assert report["recentEmpty"] and report["recentFilePreserved"]
    persistence = ("recentReload", "recentMerge", "recentRename", "recentLock", "recentClearLock", "recentBroken")
    observed = {field: report.get(field) for field in persistence}
    print("Recent scores", observed)
    assert all(value is True for value in observed.values()), observed
    assert (directory / "other.musicxml").read_bytes() == (directory / "recent_check.musicxml").read_bytes()
    assert json.loads((directory / "UserData/recent_scores.json").read_text(encoding="utf-8")) == []
    assert (directory / "recent_check.musicxml").stat().st_size > 0


def main() -> None:
    if not __debug__:
        raise RuntimeError("QA assertions require normal Python mode")
    exe = Path(os.environ["GRACEFUL_MELODY_QA_EXE"]).resolve(strict=True)
    if "GracefulMelodyQA_%1".encode("utf-16-le") not in exe.read_bytes():
        raise RuntimeError("Rebuild with isolated QA settings before running")
    ARTIFACT_DIR = Path(tempfile.mkdtemp(prefix="scratch_native_", dir=REPO_ROOT))
    report_path = ARTIFACT_DIR / "selftest_report.json"
    print(ARTIFACT_DIR, flush=True)
    from PIL import Image

    env = os.environ.copy()
    env["GRACEFUL_MELODY_SELFTEST_DIR"] = str(ARTIFACT_DIR)
    env["APPDATA"] = str(ARTIFACT_DIR / "Roaming")
    env["LOCALAPPDATA"] = str(ARTIFACT_DIR / "Local")
    env["SYMSCORE_DATA_DIR"] = str(ARTIFACT_DIR / "data")

    t_run = time.perf_counter()
    p = subprocess.Popen([str(exe)], cwd=str(exe.parent), env=env)
    rc = p.wait(timeout=100.0)
    total_sec = time.perf_counter() - t_run
    assert rc == 0, f"Native self-test exited non-zero: rc={rc}"
    if "GM_QA_TITLE" in env:
        result = json.loads((ARTIFACT_DIR / "title.json").read_text("utf8"))
        steps, layouts = result["steps"], result["layouts"]
        issues = [row for row in layouts if row["width"] != row["expected"] or row["grip"] < 23.5
                  or abs(row["width"] - row["edge"]) > 1
                  or row["compact"] == row["expanded"]
                  or (row["width"] <= 1280 and not row["compact"])
                  or (row["width"] == 1920 and not row["scan"] and not row["expanded"])
                  or (row["scan"] and row["width"] == 1920 and not row["compare_button"])]
        print("Title steps", steps, "layout errors", issues)
        assert len(layouts) == 40 and sum(r["zh"] for r in layouts) == 20
        assert sum(r["scan"] for r in layouts) == 20
        assert len({(r["zh"], r["width"], r["scan"]) for r in layouts}) == 40
        assert set(steps) == {"history", "leave", "return", "tools", "extensions", "about", "language",
                              "maximize", "restore", "minimize", "intact"}
        assert all(value is True for value in steps.values()) and not issues
        print("PASS title", len(steps), "layouts", len(layouts))
        return
    if "GM_QA_TRANSPORT" in env:
        verify_transport(ARTIFACT_DIR)
        print(f"Native playback, panels, zoom and recent scores passed in {total_sec:.2f}s")
        return
    if "GM_QA_MATRIX" in env:
        verify_controls(ARTIFACT_DIR)
        print(f"Native controls passed in {total_sec:.2f}s")
        return
    assert report_path.is_file(), "selftest_report.json was not written!"

    rep = json.loads(report_path.read_text(encoding="utf-8"))
    bench = rep["benchmarks"]
    rust = rep["rust_validation"]

    assert rep["rail_clicks"] == [True] * 6
    for key in ("clear_message", "split_click", "jianpu_click", "extension_click", "escape_extensions",
                "history_click", "theme_click", "english_click", "shot_min_english", "comparison_real"):
        assert rep[key], key
    for action in (
        "scope", "bass", "clear_range", "ff", "fixed", "hide_scan", "range_transpose",
        "redo", "rotate_scan", "scan_pages", "symbol_add", "symbol_remove", "undo",
        "validate", "zoom_jp", "zoom_scan",
    ):
        assert rep[f"click_{action}"] is True, action
    assert rep["jp_escape"] and rep["click_validation_result"]
    assert rep["fixed_pdf"] != rep["jianpu_pdf"] and Path(rep["fixed_pdf"]).read_bytes().startswith(b"%PDF-")
    assert rep["comparison_pages"] == 2 and rep["comparison_index"] == 1
    assert rep["split_count"] == 1 and not rep["split_error"]
    assert Path(rep["jianpu_pdf"]).read_bytes().startswith(b"%PDF-") and not rep["jianpu_error"]
    assert bench["reject_missing_bar"] and bench["reject_missing_part"]
    from xml.etree import ElementTree as ET

    def exported(name):
        return ET.parse(ARTIFACT_DIR / (name + ".musicxml"))

    def pitches(name):
        bars = exported(name).findall("./part/measure")
        assert len(bars) == 49
        return [(i, 12 * int(n.findtext("octave")) + dict(C=0,D=2,E=4,F=5,G=7,A=9,B=11)[n.findtext("step")]
                 + float(n.findtext("alter","0"))) for i, bar in enumerate(bars,1) for n in bar.findall("note/pitch")]

    initial = pitches("original")
    assert len(initial) == 307 and sum(11 <= i <= 14 for i, _ in initial) == 32
    assert pitches("ui_bass") == initial
    assert [(m.get("number"), m.findtext("attributes/clef/sign"))
            for m in exported("ui_bass").findall("./part/measure")
            if m.find("attributes/clef") is not None] == [("1", "G"), ("11", "F"), ("15", "G")]
    assert pitches("ui_transpose") == [(i, n + (2 if 11 <= i <= 14 else 0)) for i, n in initial]
    assert exported("original").find("./part/measure[@number='11']//ff") is None
    assert exported("ui_ff").find("./part/measure[@number='11']//ff") is not None
    converted = pitches("clef")
    assert converted == [(i, v + (12 if 11 <= i <= 14 else 0)) for i,v in initial]
    assert pitches("transposed") == [(i,v + 2) for i,v in converted]
    assert pitches("undo") == initial
    assert [c.findtext("sign") for c in exported("clef").findall(".//clef")] == ["F","G","F"]
    bar10 = exported("marks").find("./part/measure[@number='10']")
    assert bar10.findtext(".//words") == "pizz." and bar10.find(".//dynamics/ff") is not None
    assert rep["has_score"] is True, "Demo score did not auto-open!"
    assert rep["initial_dark_mode"] is False, "Default theme must be Light (Warm Urtext)!"
    assert rep["initial_zh_lang"] is True, "Default language must be zh_CN!"
    assert rep["measure_count"] == 49, f"Unexpected measure_count={rep['measure_count']}"
    assert rep["rehearsal_mark_count"] == 9, f"Expected 9 rehearsal marks, got {rep['rehearsal_mark_count']}"
    assert rep.get("theory_terms_count", 0) >= 25, f"Expected full orchestral_theory.json (>=25 terms), got {rep.get('theory_terms_count')}"
    assert bench["clef_bass_ok"] is True and bench["clef_bass_ms"] < 150.0
    assert bench["clef_treble_B_8va_ok"] is True and bench["clef_treble_B_8va_ms"] < 150.0
    assert bench["transpose_M2_ok"] is True and bench["transpose_M2_ms"] < 150.0
    assert bench["marking_pizz_ok"] is True and bench["marking_ff_ok"] is True
    assert bench["can_undo_after_edits"] is True and bench["can_redo_after_undo"] is True
    assert rust["passed"] is True and rust["errors"] == 0
    hdr_text = (REPO_ROOT / "native_studio" / "cpp" / "gracefulmelodycontroller_internal.h").read_text(encoding="utf-8")
    import re
    ver_m = re.search(r'CURRENT_APP_VERSION\s*=\s*"([^"]+)"', hdr_text)
    expected_ver = ver_m.group(1) if ver_m else "1.0.0-beta12"
    assert rep["app_version"] == expected_ver, f"Unexpected version {rep['app_version']} (expected {expected_ver})"
    assert rep["soundfont_dir_registered"] is True, "User SoundFont directory was not registered with MuseScore audio engine!"
    assert rep["dropped_scan_routed_ok"] is True, "Drag-and-drop scan routing failed!"
    assert rep["quick_pdf_ok"] is True and rep["quick_pdf_bytes"] > 5000, f"Quick PDF failed: {rep.get('quick_pdf_bytes')}"
    assert rep["custom_symbol_crud_ok"] is True, "Personal custom symbol CRUD failed!"
    assert rep["diagnostics_zip_ok"] is True, "Diagnostics log bundle export failed!"
    assert rep["extension_packs_count"] >= 1, f"Expected >= 1 extension pack, got {rep.get('extension_packs_count')}"
    assert rep["toggled_dark_mode"] is True
    assert rep.get("narrow_width") == 1280 and rep.get("narrow_height") == 800, (
        f"Narrow responsive test did not resize to 1280x800: {rep.get('narrow_width')}x{rep.get('narrow_height')}"
    )
    main_sz = Image.open(ARTIFACT_DIR / "verified_v050_main.png").size
    narrow_sz = Image.open(ARTIFACT_DIR / "verified_v050_narrow_1280.png").size
    assert narrow_sz[0] < main_sz[0] * 0.85 and abs((narrow_sz[0] / max(1, narrow_sz[1])) - 1.6) < 0.06, (
        f"Narrow screenshot size unexpected vs main {main_sz}: narrow={narrow_sz}"
    )
    assert (
        rep["shot_unified_light"]
        and rep["shot_narrow_1280"]
        and rep["shot_after_edits_and_rust"]
        and rep["shot_history_tab"]
        and rep["shot_omr_split"]
        and rep["shot_split_drawer"]
        and rep["shot_jianpu_panel"]
        and rep["shot_symbols_panel"]
        and rep["shot_extensions_modal"]
        and rep["shot_about_modal"]
        and rep["shot_dark_alt"]
    )
    assert rep["updater_error"] == "", f"GitHub updater error: {rep['updater_error']}"
    bounds = rep["narrow_bounds"]
    assert bounds["window"] == 1050
    for key in ("studioPanel", "closeWindowButton"):
        assert bounds["window"] - 2 <= bounds[key] <= bounds["window"], bounds
    assert rep["main_window_title"].startswith("丝竹雅韵")
    stray_popups = rep["stray_popup_windows"]
    assert len(stray_popups) == 0, f"Unexpected ad/promo/stray popup windows detected: {stray_popups}"
    assert "MuseScore" not in str(rep.get("main_window_title", "")), (
        f"Upstream MuseScore brand leaked into window title: {rep.get('main_window_title')}"
    )

    print(f"Native QA passed in {total_sec:.2f}s")


if __name__ == "__main__":
    main()
