"""v1.0.0-beta11 Stage 3.9 Pixel-Grounded `GSCORE_UNCERTAIN` Pin Bridge Tests (Codex P01-P11 + R2-01 Hardened)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from symscore.omr import scan_review_checks
from symscore.orchestra_v094 import (
    audit_preconcert_readiness,
    parse_gscore_uncertain_marker_ex,
    strip_omr_uncertain_markers,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _find_pyside6_python() -> str | None:
    override = os.environ.get("GRACEFUL_QT_PYTHON", "").strip()
    candidates: list[str | None] = (
        [override]
        if override
        else [
            sys.executable,
            shutil.which("python"),
            shutil.which("python3"),
            r"C:\Python313\python.exe",
            r"C:\Python312\python.exe",
        ]
    )
    seen: set[str] = set()
    for cand in candidates:
        if not cand or not Path(cand).is_file():
            continue
        norm = str(Path(cand).resolve()).lower()
        if norm in seen:
            continue
        seen.add(norm)
        p = subprocess.run(
            [cand, "-c", "import PySide6.QtQml, PySide6.QtQuick; print('OK')"],
            capture_output=True,
            text=True,
            check=False,
        )
        if p.returncode == 0 and "OK" in p.stdout:
            return cand
    return None


def test_parse_gscore_uncertain_marker_ex_stage39_pin_and_codex_edge_cases() -> None:
    # 1. Valid Stage 3.9 pixel-grounded pin preserving full coordinate precision (Codex P07)
    v, b, d, pin = parse_gscore_uncertain_marker_ex(
        "GSCORE_UNCERTAIN:V=1:3:STEP_MISMATCH@p=0,x=0.12341,y=0.23859|E2=p+2,VLM=p+3"
    )
    assert v == "1"
    assert b == "3"
    assert d == "STEP_MISMATCH · E2=p+2,VLM=p+3"
    assert pin == {"page": 0, "x": 0.12341, "y": 0.23859}

    _, _, _, pin_close = parse_gscore_uncertain_marker_ex(
        "GSCORE_UNCERTAIN:V=1:3:STEP_MISMATCH@p=0,x=0.12342,y=0.23859|E2=p+2,VLM=p+3"
    )
    assert pin_close == {"page": 0, "x": 0.12342, "y": 0.23859}
    assert pin != pin_close

    # 2. Legacy Stage 3.7 format without @p/x/y stays 100% compatible
    v2, b2, d2, pin2 = parse_gscore_uncertain_marker_ex("GSCORE_UNCERTAIN:V=2:5:smudged%20head")
    assert v2 == "2" and b2 == "5" and d2 == "smudged head" and pin2 is None

    # 3. Codex P10: Stage 3.7 URL-encoded `@p=0,x=0.5,y=0.5` inside description MUST NOT be stripped as a pin!
    _, _, d_enc, pin_enc = parse_gscore_uncertain_marker_ex("GSCORE_UNCERTAIN:V=1:1:note%40p%3D0%2Cx%3D0.5%2Cy%3D0.5")
    assert pin_enc is None and d_enc == "note@p=0,x=0.5,y=0.5"

    # 4. Codex P02: Huge 4301-digit page number MUST safely degrade to plain text without raising ValueError!
    huge_p = "9" * 4301
    _, _, d_huge, pin_huge = parse_gscore_uncertain_marker_ex(f"GSCORE_UNCERTAIN:V=1:1:BAD@p={huge_p},x=0.5,y=0.5")
    assert pin_huge is None and "BAD" in d_huge

    # 5. Malformed out-of-range coordinate is safely ignored (no invalid pin)
    _, _, d3, pin3 = parse_gscore_uncertain_marker_ex("GSCORE_UNCERTAIN:V=1:1:BAD@p=0,x=1.4,y=0.2|x")
    assert pin3 is None and "BAD" in d3


def test_scan_review_checks_pin_dedup_and_strip_roundtrip_codex_p01_p11a_r201() -> None:
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <score-partwise version="4.0">
      <part-list><score-part id="P1"><part-name>Viola</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1">
          <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>C</sign><line>3</line></clef></attributes>
          <direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:STEP_MISMATCH@p=1,x=0.12341,y=0.61|E2=p+2,VLM=p+3</other-direction></direction-type></direction>
          <direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:illegible</other-direction></direction-type></direction>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type><voice>1</voice></note>
        </measure>
      </part>
    </score-partwise>"""

    checks = scan_review_checks(xml, {"issues": []}, {})
    unc = [c for c in checks if c["kind"] == "uncertain"]
    assert len(unc) == 2
    assert unc[0]["pin"] == {"page": 1, "x": 0.12341, "y": 0.61}
    assert "E2=p+2" in unc[0]["detail"]
    assert "pin" not in unc[1] and unc[1]["detail"] == "illegible"

    audit_before = audit_preconcert_readiness(xml)
    assert audit_before["unresolved_omr_uncertain_count"] == 2
    assert audit_before["unresolved_omr_uncertain"][0]["pin"] == {"page": 1, "x": 0.12341, "y": 0.61}
    assert "pin" not in audit_before["unresolved_omr_uncertain"][1]

    # Exact replay deduplicates 1:1 -> stays 2
    audit_same = audit_preconcert_readiness(xml, extra_omr_uncertain=checks)
    assert audit_same["unresolved_omr_uncertain_count"] == 2

    # Codex P01 + P11a (Pass 1 exact-match mutation proof):
    # Pass ONLY the different-pin extra (WITHOUT checks pre-consuming the XML slot!).
    # If Pass 1 ignored `pin`, it would erroneously match xml_keys[0] and return count=2!
    extra_diff_pin_pass1 = {
        "part_id": "P1",
        "bar_position": "1",
        "voice": "1",
        "detail": unc[0]["detail"],
        "pin": {"page": 1, "x": 0.12342, "y": 0.61},
    }
    audit_diff_p1 = audit_preconcert_readiness(xml, extra_omr_uncertain=[extra_diff_pin_pass1])
    assert audit_diff_p1["unresolved_omr_uncertain_count"] == 3
    pins_p1 = [it.get("pin") for it in audit_diff_p1["unresolved_omr_uncertain"] if it.get("pin")]
    assert {"page": 1, "x": 0.12341, "y": 0.61} in pins_p1
    assert {"page": 1, "x": 0.12342, "y": 0.61} in pins_p1

    # Codex P01 + P11a (Pass 2 loose-match mutation proof):
    # Missing voice ("") enters Pass 2; passing ALONE with a DIFFERENT pin MUST NOT match xml_keys[0]!
    extra_diff_pin_pass2 = {
        "part_id": "P1",
        "bar_position": "1",
        "voice": "",
        "detail": unc[0]["detail"],
        "pin": {"page": 1, "x": 0.12342, "y": 0.61},
    }
    audit_diff_p2 = audit_preconcert_readiness(xml, extra_omr_uncertain=[extra_diff_pin_pass2])
    assert audit_diff_p2["unresolved_omr_uncertain_count"] == 3
    pins_p2 = [it.get("pin") for it in audit_diff_p2["unresolved_omr_uncertain"] if it.get("pin")]
    assert {"page": 1, "x": 0.12341, "y": 0.61} in pins_p2
    assert {"page": 1, "x": 0.12342, "y": 0.61} in pins_p2

    # Pass 2 positive check: missing voice with IDENTICAL pin DOES deduplicate (count stays 2)
    extra_same_pin_pass2 = {
        "part_id": "P1",
        "bar_position": "1",
        "voice": "",
        "detail": unc[0]["detail"],
        "pin": {"page": 1, "x": 0.12341, "y": 0.61},
    }
    audit_same_p2 = audit_preconcert_readiness(xml, extra_omr_uncertain=[extra_same_pin_pass2])
    assert audit_same_p2["unresolved_omr_uncertain_count"] == 2

    # Codex R2-01: Huge integer `10**400` in extra.pin.x or y MUST NOT raise OverflowError (degrades safely to no pin)
    audit_ovf = audit_preconcert_readiness(
        xml,
        extra_omr_uncertain=[
            {"part_id": "P1", "bar_position": "1", "voice": "1", "detail": "ovf_x", "pin": {"page": 0, "x": 10**400, "y": 0.5}},
            {"part_id": "P1", "bar_position": "1", "voice": "1", "detail": "ovf_y", "pin": {"page": 0, "x": 0.5, "y": 10**400}},
        ],
    )
    assert audit_ovf["unresolved_omr_uncertain_count"] == 4
    ovf_items = [it for it in audit_ovf["unresolved_omr_uncertain"] if it["detail"] in ("ovf_x", "ovf_y")]
    assert len(ovf_items) == 2 and all("pin" not in it for it in ovf_items)

    cleaned_xml, strip_info = strip_omr_uncertain_markers(xml)
    assert strip_info["removed_uncertain_markers"] == 2
    audit_after = audit_preconcert_readiness(cleaned_xml)
    assert audit_after["unresolved_omr_uncertain_count"] == 0


def test_beta11_cpp_pin_page_strict_integer_and_real_qt6_qml_pins() -> None:
    """Codex P03, P04, P05, P06, P08, P09, P11b: C++ strict int page contract + real offscreen Qt6 QML execution."""
    cpp = (REPO_ROOT / "native_studio" / "cpp" / "gracefulmelodycontroller.cpp").read_text(encoding="utf-8")
    m = re.search(
        r"bool\s+GracefulMelodyController::locateScanCheck\b.*?\nbool\s+GracefulMelodyController::dismissScanCheck\b",
        cpp,
        flags=re.S,
    )
    assert m is not None, "Could not locate locateScanCheck body in gracefulmelodycontroller.cpp"
    locate_body = m.group(0)

    # P03: Strict 64-bit integer types ONLY (no Double/Float branch!) + safe ULongLong bounds check
    assert "tid == QMetaType::Int || tid == QMetaType::LongLong || tid == QMetaType::UInt || tid == QMetaType::ULongLong" in locate_body
    assert "QMetaType::Double" not in locate_body and "QMetaType::Float" not in locate_body
    assert "u < static_cast<quint64>(m_omrComparePages.size())" in locate_body
    assert "page64 >= 0 && page64 < static_cast<qint64>(m_omrComparePages.size())" in locate_body

    # P04: Valid pin.page bypasses m_omrPageStarts requirement — EVERY non-comment m_omrPageStarts check MUST be strictly inside `if (!hasPinPage) { ... }`!
    locate_code = re.sub(r"//[^\n]*|/\*.*?\*/", "", locate_body, flags=re.S)
    m_guard = re.search(r"if\s*\(\s*!hasPinPage\s*\)\s*\{(?P<body>.*?\n    )\}", locate_code, flags=re.S)
    assert m_guard is not None, "Missing `if (!hasPinPage) { ... }` guard block in locateScanCheck"
    guard_body = m_guard.group("body")
    before_guard = locate_code[: m_guard.start()]
    after_guard = locate_code[m_guard.end() :]
    assert "m_omrPageStarts.isEmpty()" in guard_body
    assert "m_omrPageStarts" not in before_guard, "P04 regression: m_omrPageStarts checked BEFORE `if (!hasPinPage)`!"
    assert "m_omrPageStarts" not in after_guard, "P04 regression: m_omrPageStarts checked AFTER `if (!hasPinPage)`!"

    # Real offscreen Qt6/PySide6 QML test on PRODUCTION GracefulMelodyOmrComparePane.qml (P05, P06, P08, P09)
    py_qt = _find_pyside6_python()
    require_qt = os.environ.get("GRACEFUL_REQUIRE_QT_TESTS", "").strip().lower() in ("1", "true", "yes")
    if py_qt is None:
        msg = "PySide6 Qt6 runtime not found (install optional extra `pip install -e .[qt-test]` or set GRACEFUL_QT_PYTHON)"
        if require_qt:
            pytest.fail(f"GRACEFUL_REQUIRE_QT_TESTS=1: {msg}")
        pytest.skip(msg)

    qml_dir = (REPO_ROOT / "native_studio" / "qml").resolve()
    harness = r"""
import os, sys, tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, QPointF
from PySide6.QtGui import QGuiApplication, QImage, QColor
from PySide6.QtQml import QQmlEngine, QQmlComponent
from PySide6.QtQuick import QQuickItem

qml_dir = Path(sys.argv[1])
app = QGuiApplication(sys.argv)

with tempfile.TemporaryDirectory() as td:
    img_path = Path(td) / "scan_page0.png"
    qimg = QImage(400, 600, QImage.Format_RGB32)
    qimg.fill(QColor("#ffffff"))
    assert qimg.save(str(img_path))
    img_url = QUrl.fromLocalFile(str(img_path)).toString()

    class StubCtrl(QObject):
        sidecarStateChanged = Signal()
        scoreStateChanged = Signal()
        scanCheckLocated = Signal(float, float, float, float)

        def __init__(self):
            super().__init__()
            self._showOmrCompare = True
            self._omrPreviewImagePath = img_url
            self._omrComparePages = [img_url, img_url]
            self._omrComparePageIndex = 0
            self._omrMeasureConfidence = []
            self._omrOverallConfidence = 0.91
            self._hasScore = True
            self._originalBars = 8
            self._measureCount = 8
            self._isNoteInput = False
            self._lastOmrOutputPath = "C:/scores/test_omr.musicxml"
            self._notationViewToken = 1
            self._activeScanHighlight = {"valid": True, "page": 0, "measure": 8, "x": 0.1, "y": 0.90, "width": 0.2, "height": 0.08}
            self._scanChecks = [
                {
                    "bar": 2, "number": "2", "kind": "uncertain", "part_index": 0, "part_name": "Violin I",
                    "voice": "1", "detail": "<b><img src=x></b>|STEP:1,2;3",
                    "pin": {"page": 0, "x": 0.22341, "y": 0.18456},
                },
                {
                    "bar": 2, "number": "2", "kind": "uncertain", "part_index": 0, "part_name": "Violin I",
                    "voice": "1", "detail": "<b><img src=x></b>|STEP:1,2;3",
                    "pin": {"page": 0, "x": 0.22342, "y": 0.18456},
                },
            ]
            self.located_calls = []

        @Property(bool, notify=sidecarStateChanged)
        def showOmrCompare(self): return self._showOmrCompare
        @showOmrCompare.setter
        def showOmrCompare(self, v): self._showOmrCompare = bool(v); self.sidecarStateChanged.emit()
        @Property(str, notify=sidecarStateChanged)
        def omrPreviewImagePath(self): return self._omrPreviewImagePath
        @Property("QVariantList", notify=sidecarStateChanged)
        def omrComparePages(self): return self._omrComparePages
        @Property(int, notify=sidecarStateChanged)
        def omrComparePageIndex(self): return self._omrComparePageIndex
        @Property("QVariantList", notify=sidecarStateChanged)
        def omrMeasureConfidence(self): return self._omrMeasureConfidence
        @Property(float, notify=sidecarStateChanged)
        def omrOverallConfidence(self): return self._omrOverallConfidence
        @Property(bool, notify=scoreStateChanged)
        def hasScore(self): return self._hasScore
        @Property(int, notify=sidecarStateChanged)
        def originalBars(self): return self._originalBars
        @Property(int, notify=scoreStateChanged)
        def measureCount(self): return self._measureCount
        @Property(bool, notify=scoreStateChanged)
        def isNoteInput(self): return self._isNoteInput
        @Property(str, notify=sidecarStateChanged)
        def lastOmrOutputPath(self): return self._lastOmrOutputPath
        @Property(int, notify=scoreStateChanged)
        def notationViewToken(self): return self._notationViewToken
        @Property("QVariantMap", notify=scoreStateChanged)
        def activeScanHighlight(self): return self._activeScanHighlight
        @Property("QVariantList", notify=sidecarStateChanged)
        def scanChecks(self): return self._scanChecks
        @Property(bool, notify=sidecarStateChanged)
        def sidecarBusy(self): return False

        @Slot(int, float, float, result=bool)
        def locateScanCheck(self, idx, vw, vh):
            self.located_calls.append((int(idx), float(vw), float(vh)))
            pin = self._scanChecks[idx].get("pin")
            if pin is not None:
                self._omrComparePageIndex = int(pin["page"])
                self.sidecarStateChanged.emit()
            return True

        @Slot(int)
        def setOmrComparePageIndex(self, idx):
            self._omrComparePageIndex = int(idx)
            self.sidecarStateChanged.emit()

        @Slot(int, int, bool)
        def jumpToMeasure(self, bar, part, sel): pass
        @Slot(int)
        def dismissScanCheck(self, idx): pass
        @Slot(bool)
        def runStripOmrUncertainOnCurrent(self, in_place): pass

    engine = QQmlEngine()
    imp = Path(td) / "imports"
    for mod in ("Muse/Ui", "Muse/UiComponents", "MuseScore/AppShell", "MuseScore/NotationScene"):
        d = imp / mod
        d.mkdir(parents=True, exist_ok=True)
        (d / "Dummy.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
        (d / "qmldir").write_text(f"module {mod.replace('/', '.')}\nDummy 1.0 Dummy.qml\n", encoding="utf-8")
    engine.addImportPath(str(imp))
    engine.addImportPath(str(qml_dir))
    ctrl = StubCtrl()
    wrapper_qml = '''
import QtQuick
Item {
    id: host
    width: 440; height: 320
    property var controller: testCtrl
    property bool zh: true
    function tr(z, e) { return zh ? z : e }
    function trFmt(z, e, args) { var s = zh ? z : e; if (args) { for (var i = 0; i < args.length; ++i) s = s.replace("%" + (i + 1), String(args[i])); } return s }
    property string uiFont: "Sans"
    property color panelBg: "#fff"
    property color cardBg: "#fff"
    property color fieldBg: "#fff"
    property color lineCol: "#ccc"
    property color chipBg: "#eee"
    property color chipHover: "#ddd"
    property color textPrimary: "#111"
    property color textSecondary: "#555"
    property color accentCol: "#a00"
    property color okBg: "#efe"
    property color okBorder: "#0a0"
    property color okText: "#060"
    property color warnBg: "#ffe"
    property color warnBorder: "#aa0"
    property color warnText: "#660"
    property color errBg: "#fee"
    property color errBorder: "#a00"
    property color errText: "#600"
    property real scanZoom: 2.0
    property int scanRotation: 0
    property var paintView: ({ width: 800, height: 600 })
    function releaseEditorFocus() {}
    function clickMa(obj) { obj.clicked(null) }
    function isPlainText(txt) { return txt.textFormat === Text.PlainText }

    GracefulMelodyOmrComparePane {
        id: pane
        objectName: "omrPane"
        studio: host
        anchors.fill: parent
    }
}
'''
    engine.rootContext().setContextProperty("testCtrl", ctrl)
    comp = QQmlComponent(engine)
    comp.setData(wrapper_qml.encode("utf-8"), QUrl.fromLocalFile(str(qml_dir / "_beta11_harness.qml")))
    if comp.isError():
        print("QML_ERRORS:", [e.toString() for e in comp.errors()], file=sys.stderr)
        sys.exit(2)
    root = comp.create()
    assert root is not None
    app.processEvents()

    def find(name):
        obj = root.findChild(QObject, name)
        assert obj is not None, f"Missing QML child: {name}"
        return obj

    def walk_items(it):
        out = [it]
        if hasattr(it, "childItems"):
            for ch in it.childItems():
                out.extend(walk_items(ch))
        return out

    prev_btn = find("previousCheck")
    proofreader = prev_btn.parent()
    bbox = find("scanMeasureBbox")
    scan_img = bbox.parent()
    scan_box = scan_img.parent()
    # Select the REAL scanFlick viewport via visual ancestor chain (not the hidden 0x0 heatmap Flickable!)
    scan_flick = scan_box.parentItem().parentItem()
    assert "Flickable" in scan_flick.metaObject().className(), scan_flick.metaObject().className()
    assert float(scan_flick.property("width")) >= 400.0 and float(scan_flick.property("height")) >= 200.0, (
        scan_flick.property("width"), scan_flick.property("height")
    )
    assert scan_img.property("width") > 400 and scan_img.property("height") > 600, (scan_img.property("width"), scan_img.property("height"))

    # 1. P08: checksSignature preserves full precision AND avoids delimiter collision!
    sig_a = proofreader.checksSignature([ctrl._scanChecks[0]])
    sig_b = proofreader.checksSignature([ctrl._scanChecks[1]])
    assert sig_a != sig_b, f"P08 regression: 0.22341 vs 0.22342 collided in checksSignature! {sig_a}"
    sig_d1 = proofreader.checksSignature([{"bar": 1, "kind": "uncertain", "part_index": 0, "voice": "1|2", "detail": "3"}])
    sig_d2 = proofreader.checksSignature([{"bar": 1, "kind": "uncertain", "part_index": 0, "voice": "1", "detail": "2|3"}])
    assert sig_d1 != sig_d2, f"P08 regression: delimiter collision in checksSignature! {sig_d1}"

    # 2. Click rendered pin 0 -> locates check 0 & centers viewport
    pin0_ma = next((it for it in walk_items(scan_img) if it.objectName() == "omrUncertainPin_0"), None)
    assert pin0_ma is not None, f"Missing omrUncertainPin_0 under scanImg; found {[it.objectName() for it in walk_items(scan_img) if it.objectName()]}"
    root.clickMa(pin0_ma)
    app.processEvents()
    assert ctrl.located_calls == [(0, 800.0, 600.0)], ctrl.located_calls
    assert proofreader.property("position") == 0

    # 3. P05: Verify exact pin centering across ALL 4 rotations (0/90/180/270) and zoom (2.0 -> 2.5)!
    pin = ctrl._scanChecks[0]["pin"]
    for rot in (0, 90, 180, 270):
        for zm in (2.0, 2.5):
            root.setProperty("scanRotation", rot)
            root.setProperty("scanZoom", zm)
            app.processEvents()
            app.processEvents()
            pt = scan_img.mapToItem(scan_box, QPointF(pin["x"] * scan_img.property("width"), pin["y"] * scan_img.property("height")))
            max_x = max(0.0, float(scan_flick.property("contentWidth")) - float(scan_flick.property("width")))
            max_y = max(0.0, float(scan_flick.property("contentHeight")) - float(scan_flick.property("height")))
            assert max_x > 200.0 and max_y > 200.0, f"Degenerate Flickable scroll range: max_x={max_x}, max_y={max_y}"
            exp_x = max(0.0, min(max_x, float(scan_box.property("x")) + pt.x() - float(scan_flick.property("width")) / 2.0))
            exp_y = max(0.0, min(max_y, float(scan_box.property("y")) + pt.y() - float(scan_flick.property("height")) / 2.0))
            got_x = float(scan_flick.property("contentX"))
            got_y = float(scan_flick.property("contentY"))
            assert abs(got_x - exp_x) <= 1.5 and abs(got_y - exp_y) <= 1.5, (
                f"P05 rotation/zoom mismatch rot={rot} zoom={zm}: got=({got_x:.2f},{got_y:.2f}) exp=({exp_x:.2f},{exp_y:.2f})"
            )

    # 4. P06: Active located pin takes precedence over activeScanHighlight when scoreStateChanged fires!
    root.setProperty("scanRotation", 0)
    root.setProperty("scanZoom", 2.0)
    app.processEvents()
    app.processEvents()
    pinned_y = float(scan_flick.property("contentY"))
    assert pinned_y > 50.0, f"Expected real non-zero pinned_y on scanFlick, got {pinned_y}"
    ctrl.scoreStateChanged.emit()
    app.processEvents()
    after_y = float(scan_flick.property("contentY"))
    assert abs(after_y - pinned_y) <= 1.5, f"P06 regression: activeScanHighlight overwrote pin scroll ({pinned_y} -> {after_y})!"
    # Negative control: once locatedCheck is cleared, scoreStateChanged DOES scroll to bottom activeScanHighlight (y=0.90)!
    proofreader.setProperty("locatedCheck", None)
    ctrl.scoreStateChanged.emit()
    app.processEvents()
    hl_y = float(scan_flick.property("contentY"))
    assert hl_y - pinned_y > 300.0, f"Negative control failed: highlight did not move viewport ({pinned_y} -> {hl_y})"

    # 5. P09: Pin ToolTip contentItem MUST enforce Text.PlainText (0) so HTML in detail is never rendered as rich text!
    unc_pin_item = pin0_ma.parent()
    tooltips = [ch for ch in unc_pin_item.children() if "ToolTip" in ch.metaObject().className()]
    assert len(tooltips) >= 1, f"Missing ToolTip child on uncPin: {[c.metaObject().className() for c in unc_pin_item.children()]}"
    tt_content = tooltips[0].property("contentItem")
    assert tt_content is not None
    # QtQuick Text.PlainText verified directly inside the QML engine!
    assert bool(root.isPlainText(tt_content)) is True, "P09 regression: ToolTip contentItem is NOT Text.PlainText!"
    assert "<b><img src=x></b>" in str(tt_content.property("text"))

    print("QT6_REAL_QML_BETA11_OK")
"""
    proc = subprocess.run([py_qt, "-c", harness, str(qml_dir)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0 and "QT6_REAL_QML_BETA11_OK" in proc.stdout, (proc.stdout, proc.stderr)
