"""v1.0.0-beta12 Surgical Per-Pin OMR Uncertain Marker Confirmation Tests.

Covers:
1. Python `strip_omr_uncertain_markers` strict identity matching & zero-misdeletion regressions (B12-01/02/07/09).
2. FastAPI `/api/score/strip-omr-uncertain` fail-closed multipart contract (B12-03).
3. Real native `GracefulMelody.exe` MusicXML <-> `.mscz` lossless `GSCORE_UNCERTAIN:` round-trip + invisibility (B12-06).
4. Real native `GracefulMelody.exe` `GracefulMelodyController` dual-mode (in-place + Save-as-Copy child reopen),
   `Ctrl+Z`/`Ctrl+Y` undo/redo transaction (XML + `m_scanChecks`), live part resolution, and fault-injected
   untargeted/miss/zero-XML rejection (B12-04/05/06/07/08/10).
5. Real PySide6 Qt6 QML `GracefulMelodyOmrComparePane` interactive pin selection & confirm button verification.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import email.parser
import email.policy
from fractions import Fraction
import json
import os
import shutil
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from symscore.omr import scan_review_checks
from symscore.orchestra_v094 import audit_preconcert_readiness, strip_omr_uncertain_markers
from symscore.web.app import app

REPO_ROOT = Path(__file__).resolve().parents[1]
_XSD_CACHE: etree.XMLSchema | None = None


def _assert_xsd(xml_bytes: bytes) -> None:
    global _XSD_CACHE
    if _XSD_CACHE is None:
        schema_dir = REPO_ROOT / "src" / "symscore" / "schema"
        xsd_path = schema_dir / "musicxml.xsd"

        class _LocalResolver(etree.Resolver):
            def resolve(self, url, id, context):  # noqa: ANN001, A002
                cand = schema_dir / Path(url.split("/")[-1]).name
                return self.resolve_filename(str(cand), context) if cand.is_file() else None

        parser = etree.XMLParser()
        parser.resolvers.add(_LocalResolver())
        _XSD_CACHE = etree.XMLSchema(etree.parse(str(xsd_path), parser))
    assert _XSD_CACHE.validate(etree.fromstring(xml_bytes)), list(_XSD_CACHE.error_log)[:5]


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


def _find_native_exe() -> Path | None:
    for env_key in ("MUSESCORE_EXE", "GRACEFUL_MELODY_QA_EXE"):
        val = os.environ.get(env_key, "").strip()
        if val and Path(val).is_file():
            return Path(val)
    default = REPO_ROOT.parent / "gm_v2_native" / "install_release" / "bin" / "GracefulMelody.exe"
    return default if default.is_file() else None


_MULTI_PIN_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Viola</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction>
        <direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:STEP_MISMATCH@p=0,x=0.12341,y=0.45|E2=p+2,VLM=p+3</other-direction></direction-type>
        <offset sound="yes">2</offset>
        <sound tempo="108"/>
      </direction>
      <direction>
        <direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:STEP_MISMATCH@p=0,x=0.12342,y=0.45|E2=p+2,VLM=p+3</other-direction></direction-type>
      </direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>C</sign><line>3</line></clef></attributes>
      <direction>
        <direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:illegible</other-direction></direction-type>
      </direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""


_VOICE_EMPTY_AND_V1_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=:1:TieCheck</other-direction></direction-type></direction>
      <direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:TieCheck</other-direction></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""


_SWAPPED_PARTS_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Viola</part-name></score-part>
    <score-part id="P2"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>C</sign><line>3</line></clef></attributes>
      <direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:same_detail</other-direction></direction-type></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:same_detail</other-direction></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""


def test_strip_single_omr_uncertain_pin_preserves_siblings_sound_and_xsd() -> None:
    _assert_xsd(_MULTI_PIN_XML)
    checks = scan_review_checks(_MULTI_PIN_XML, {"issues": []}, {})
    unc = [c for c in checks if c["kind"] == "uncertain"]
    assert len(unc) == 3

    out1, meta1 = strip_omr_uncertain_markers(
        _MULTI_PIN_XML,
        target={
            "part_index": 0,
            "part_name": "Violin I",
            "bar_position": 1,
            "voice": "1",
            "detail": unc[0]["detail"],
            "pin": {"page": 0, "x": 0.12341, "y": 0.45},
        },
    )
    _assert_xsd(out1)
    assert meta1 == {"removed_uncertain_markers": 1, "remaining_uncertain_markers": 2, "targeted": True}

    root1 = etree.fromstring(out1)
    snd = root1.find("./part[@id='P1']/measure[@number='1']/sound[@tempo='108']")
    assert snd is not None and snd.findtext("./offset") == "2"

    rdy1 = audit_preconcert_readiness(out1)
    assert rdy1["unresolved_omr_uncertain_count"] == 2
    rem_pins = [it.get("pin") for it in rdy1["unresolved_omr_uncertain"]]
    assert {"page": 0, "x": 0.12342, "y": 0.45} in rem_pins
    assert {"page": 0, "x": 0.12341, "y": 0.45} not in rem_pins
    assert None in rem_pins

    # Re-stripping already-removed pin MUST NOT touch adjacent x=0.12342 pin
    out_noop, meta_noop = strip_omr_uncertain_markers(
        out1,
        target={
            "part_index": 0,
            "part_name": "Violin I",
            "bar_position": 1,
            "voice": "1",
            "detail": unc[0]["detail"],
            "pin": {"page": 0, "x": 0.12341, "y": 0.45},
        },
    )
    assert meta_noop == {"removed_uncertain_markers": 0, "remaining_uncertain_markers": 2, "targeted": True}
    assert audit_preconcert_readiness(out_noop)["unresolved_omr_uncertain_count"] == 2


def test_b12_01_02_07_09_strict_identity_and_zero_misdeletion() -> None:
    checks = scan_review_checks(_MULTI_PIN_XML, {"issues": []}, {})
    unc = [c for c in checks if c["kind"] == "uncertain"]

    # B12-01a: Contradictory marker (x=0.12341) vs pin (x=0.12342) MUST delete 0!
    out_b1a, meta_b1a = strip_omr_uncertain_markers(
        _MULTI_PIN_XML,
        target={
            "marker": "GSCORE_UNCERTAIN:V=1:1:STEP_MISMATCH@p=0,x=0.12341,y=0.45|E2=p+2,VLM=p+3",
            "pin": {"page": 0, "x": 0.12342, "y": 0.45},
        },
    )
    assert meta_b1a["removed_uncertain_markers"] == 0 and meta_b1a["remaining_uncertain_markers"] == 3
    assert audit_preconcert_readiness(out_b1a)["unresolved_omr_uncertain_count"] == 3

    # B12-01b: Stale bar-9 marker MUST NEVER downgrade to bar 1!
    for stale_t in (
        {"marker": "GSCORE_UNCERTAIN:V=1:9:STEP_MISMATCH@p=0,x=0.12341,y=0.45|E2=p+2,VLM=p+3"},
        {"bar_position": 9, "marker": "GSCORE_UNCERTAIN:V=1:9:STEP_MISMATCH@p=0,x=0.12341,y=0.45|E2=p+2,VLM=p+3"},
    ):
        out_s, meta_s = strip_omr_uncertain_markers(_MULTI_PIN_XML, target=stale_t)
        assert meta_s["removed_uncertain_markers"] == 0 and meta_s["remaining_uncertain_markers"] == 3
        assert audit_preconcert_readiness(out_s)["unresolved_omr_uncertain_count"] == 3

    # B12-02a: Explicit voice="" matches ONLY voiceless marker; repeat submit MUST NOT delete voice="1"!
    out_v0, meta_v0 = strip_omr_uncertain_markers(
        _VOICE_EMPTY_AND_V1_XML,
        target={"part_index": 0, "bar_position": 1, "voice": "", "detail": "TieCheck"},
    )
    assert meta_v0 == {"removed_uncertain_markers": 1, "remaining_uncertain_markers": 1, "targeted": True}
    out_v0_rep, meta_v0_rep = strip_omr_uncertain_markers(
        out_v0,
        target={"part_index": 0, "bar_position": 1, "voice": "", "detail": "TieCheck"},
    )
    assert meta_v0_rep == {"removed_uncertain_markers": 0, "remaining_uncertain_markers": 1, "targeted": True}
    assert audit_preconcert_readiness(out_v0_rep)["unresolved_omr_uncertain_count"] == 1

    # B12-02b: Case-sensitive detail — wrong case MUST NOT delete!
    _out_cs, meta_cs = strip_omr_uncertain_markers(
        _VOICE_EMPTY_AND_V1_XML,
        target={"part_index": 0, "bar_position": 1, "voice": "1", "detail": "tiecheck"},
    )
    assert meta_cs["removed_uncertain_markers"] == 0 and meta_cs["remaining_uncertain_markers"] == 2

    # B12-02c: Ambiguous target matching >1 distinct markers MUST raise ValueError (refuse deletion)!
    with pytest.raises(ValueError, match="Ambiguous"):
        strip_omr_uncertain_markers(
            _MULTI_PIN_XML,
            target={"part_index": 0, "bar_position": 1, "voice": "1", "detail": unc[0]["detail"]},
        )

    # B12-07: Swapped part IDs — conflicting stale part_id="P1" vs part_index=1/part_name="Violin I" MUST refuse!
    with pytest.raises(ValueError, match="Conflicting part"):
        strip_omr_uncertain_markers(
            _SWAPPED_PARTS_XML,
            target={
                "part_id": "P1",
                "part_index": 1,
                "part_name": "Violin I",
                "bar_position": 1,
                "voice": "1",
                "detail": "same_detail",
            },
        )
    # Matching live part_index=1 + part_name="Violin I" strips ONLY P2 (Violin I), preserving P1 (Viola)!
    out_sw, meta_sw = strip_omr_uncertain_markers(
        _SWAPPED_PARTS_XML,
        target={"part_index": 1, "part_name": "Violin I", "bar_position": 1, "voice": "1", "detail": "same_detail"},
    )
    assert meta_sw == {"removed_uncertain_markers": 1, "remaining_uncertain_markers": 1, "targeted": True}
    rdy_sw = audit_preconcert_readiness(out_sw)
    assert rdy_sw["unresolved_omr_uncertain_count"] == 1
    assert rdy_sw["unresolved_omr_uncertain"][0]["part_id"] == "P1"

    # B12-09: Valid minimal {bar_position, pin} without detail/voice/marker MUST match pin #2 cleanly!
    out_min, meta_min = strip_omr_uncertain_markers(
        _MULTI_PIN_XML,
        target={"bar_position": 1, "pin": {"page": 0, "x": 0.12342, "y": 0.45}},
    )
    _assert_xsd(out_min)
    assert meta_min == {"removed_uncertain_markers": 1, "remaining_uncertain_markers": 2, "targeted": True}
    rem_pins = [it.get("pin") for it in audit_preconcert_readiness(out_min)["unresolved_omr_uncertain"]]
    assert {"page": 0, "x": 0.12341, "y": 0.45} in rem_pins
    assert {"page": 0, "x": 0.12342, "y": 0.45} not in rem_pins

    # B12-11: Real scan_review_checks() MUST preserve raw `marker` on every uncertain entry,
    # and submitting a real check whose marker bar drifted (:1: -> :9:) MUST delete 0!
    assert all(c.get("marker", "").startswith("GSCORE_UNCERTAIN:") for c in unc)
    drifted_xml = _MULTI_PIN_XML.replace(b":V=1:1:STEP_MISMATCH@p=0,x=0.12341", b":V=1:9:STEP_MISMATCH@p=0,x=0.12341")
    out_drift, meta_drift = strip_omr_uncertain_markers(drifted_xml, target=dict(unc[0]))
    assert meta_drift == {"removed_uncertain_markers": 0, "remaining_uncertain_markers": 3, "targeted": True}
    assert audit_preconcert_readiness(out_drift)["unresolved_omr_uncertain_count"] == 3

    # Fail-closed validation on malformed target shapes (including B12-01 explicit blank/null marker
    # and B12-R5-03 explicit falsy/non-string/empty part identity fields!)
    for bad_target in (
        {},
        {"marker": ""},
        {"marker": "   "},
        {"marker": None, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"marker": "", "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"marker": "NOT_UNCERTAIN"},
        {"bar_position": 1, "detail": "x", "pin": {"page": 0, "x": 1.5, "y": 0.5}},
        {"bar_position": True, "detail": "x"},
        {"bar_position": 1, "bar": 2, "detail": "x"},
        {"part_id": False, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_id": [], "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_id": {}, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_id": "", "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_id": "   ", "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_id": None, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part": 0, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part": False, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part": [], "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_name": False, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_name": [], "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_name": "", "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_index": False, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_index": -1, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_index": "", "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        # B12-R6-03: Valid marker paired with explicit bar/bar_position=None or blank string MUST fail closed!
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "bar": None},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "bar": ""},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "bar": "   "},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "bar_position": None},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "bar_position": ""},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "bar_position": " \t "},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "voice": None},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "detail": None},
    ):
        with pytest.raises(ValueError):
            strip_omr_uncertain_markers(_MULTI_PIN_XML, target=bad_target)


def test_api_strip_single_omr_uncertain_and_b12_03_empty_target_400() -> None:
    client = TestClient(app)

    # B12-03: Explicit empty / whitespace target_json MUST return HTTP 400 (NEVER clear all 3!)
    for bad_json in ("", "   ", "\t\n", "{bad", "[]", "{}"):
        r_bad = client.post(
            "/api/score/strip-omr-uncertain",
            files={"file": ("sym.musicxml", _MULTI_PIN_XML, "application/xml")},
            data={"target_json": bad_json},
        )
        assert r_bad.status_code == 400, (bad_json, r_bad.status_code, r_bad.text)

    # Ambiguous target, explicit blank/null marker, B12-R5-03 invalid part identity, & conflicting part identity MUST also return HTTP 400
    for bad_obj in (
        {"marker": "", "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"marker": None, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"bar_position": 1, "detail": "STEP_MISMATCH · E2=p+2,VLM=p+3"},
        {"part_id": "P1", "part_index": 1, "part_name": "Viola", "bar_position": 1, "detail": "illegible"},
        {"part_id": False, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_id": [], "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part_id": {}, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"part": 0, "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "bar": None},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "bar_position": ""},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "bar": "   "},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "voice": None},
        {"marker": "GSCORE_UNCERTAIN:V=1:1:illegible", "detail": None},
    ):
        r_bad2 = client.post(
            "/api/score/strip-omr-uncertain",
            files={"file": ("sym.musicxml", _MULTI_PIN_XML, "application/xml")},
            data={"target_json": json.dumps(bad_obj)},
        )
        assert r_bad2.status_code == 400, (bad_obj, r_bad2.status_code, r_bad2.text)

    # Valid single-pin target -> removes ONLY 1
    resp = client.post(
        "/api/score/strip-omr-uncertain",
        files={"file": ("sym.musicxml", _MULTI_PIN_XML, "application/xml")},
        data={"target_json": json.dumps({"bar_position": 1, "pin": {"page": 0, "x": 0.12342, "y": 0.45}})},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["meta"] == {"removed_uncertain_markers": 1, "remaining_uncertain_markers": 2, "targeted": True}
    dl = client.get(body["download_url"])
    assert dl.status_code == 200
    _assert_xsd(dl.content)
    assert audit_preconcert_readiness(dl.content)["unresolved_omr_uncertain_count"] == 2

    # Omitting target_json completely -> batch Clear All removes all 3
    r_all = client.post(
        "/api/score/strip-omr-uncertain",
        files={"file": ("sym.musicxml", _MULTI_PIN_XML, "application/xml")},
    )
    assert r_all.status_code == 200, r_all.text
    assert r_all.json()["meta"]["removed_uncertain_markers"] == 3
    assert r_all.json()["meta"]["remaining_uncertain_markers"] == 0


def _tempo_matches_decimal(raw_tempo: str | None, expected: Decimal) -> bool:
    if raw_tempo is None or not raw_tempo.strip():
        return False
    try:
        return Decimal(raw_tempo.strip()) == expected
    except InvalidOperation:
        return False


def _assert_hidden_tempo_at_beat(
    xml_bytes: bytes,
    *,
    expected_tempo: str = "108",
    expected_beat_q: Fraction = Fraction(2, 1),
    label: str = "",
) -> None:
    """B12-06: Verify hidden playback <sound tempo> lands on the EXACT signed beat cursor (Decimal-equivalent uniqueness)."""
    expected_dec = Decimal(expected_tempo)
    root = etree.fromstring(xml_bytes)
    found_beats: list[Fraction] = []
    for part in root.findall("./part"):
        divisions = 1
        for m in part.findall("./measure"):
            cursor = 0
            for child in m:
                if child.tag == "attributes":
                    d_txt = child.findtext("./divisions")
                    if d_txt and d_txt.strip().isdigit():
                        divisions = max(1, int(d_txt.strip()))
                elif child.tag == "note":
                    if child.find("chord") is None and child.find("grace") is None:
                        dur_txt = child.findtext("./duration")
                        if dur_txt and dur_txt.strip().lstrip("-").isdigit():
                            cursor += int(dur_txt.strip())
                elif child.tag == "forward":
                    dur_txt = child.findtext("./duration")
                    if dur_txt and dur_txt.strip().lstrip("-").isdigit():
                        cursor += int(dur_txt.strip())
                elif child.tag == "backup":
                    dur_txt = child.findtext("./duration")
                    if dur_txt and dur_txt.strip().lstrip("-").isdigit():
                        cursor -= int(dur_txt.strip())
                elif child.tag == "direction":
                    for snd in child.findall("./sound"):
                        if not _tempo_matches_decimal(snd.get("tempo"), expected_dec):
                            continue
                        # B12-06 & B12-R6-04: Per MusicXML 4.0 XSD, nested <sound><offset> overrides parent <direction><offset>,
                        # and <offset> is xs:decimal (rational Fraction in divisions)!
                        snd_off = snd.find("./offset")
                        if snd_off is not None and (snd_off.text or "").strip():
                            off_val = Fraction((snd_off.text or "0").strip())
                        else:
                            off_el = child.find("./offset")
                            off_val = Fraction(0, 1)
                            if off_el is not None and (off_el.text or "").strip():
                                assert off_el.get("sound") == "yes", (
                                    f"{label}: direction <offset> missing sound='yes': {etree.tostring(child, encoding='unicode')}"
                                )
                                off_val = Fraction((off_el.text or "0").strip())
                        found_beats.append((Fraction(cursor, 1) + off_val) / divisions)
                elif child.tag == "sound" and _tempo_matches_decimal(child.get("tempo"), expected_dec):
                    off_el = child.find("./offset")
                    off_val = Fraction((off_el.text or "0").strip()) if (off_el is not None and (off_el.text or "").strip()) else Fraction(0, 1)
                    found_beats.append((Fraction(cursor, 1) + off_val) / divisions)
    assert len(found_beats) == 1 and found_beats[0] == expected_beat_q, (
        f"{label}: expected unique tempo={expected_tempo} at exact beat {expected_beat_q}, got {found_beats}!"
    )


def test_b12_06_tempo_assertion_rejects_decimal_duplicate() -> None:
    """B12-06: Verify _assert_hidden_tempo_at_beat catches equivalent 108 and 108.0 at different beats!"""
    dup_xml = _MULTI_PIN_XML.replace(
        b'<sound tempo="108"/>',
        b'<sound tempo="108"/></direction><direction><direction-type><words/></direction-type><sound tempo="108.0"/>',
        1,
    )
    with pytest.raises(AssertionError, match="expected unique tempo=108"):
        _assert_hidden_tempo_at_beat(dup_xml, expected_tempo="108", expected_beat_q=Fraction(2, 1), label="dup_decimal")


def test_b12_06_real_musescore_roundtrip_preserves_uncertain_markers_and_invisibility(tmp_path: Path) -> None:
    exe = _find_native_exe()
    if exe is None:
        if os.environ.get("GRACEFUL_REQUIRE_QT_TESTS", "").strip().lower() in ("1", "true", "yes"):
            pytest.fail("GracefulMelody.exe not found for B12-06 native round-trip verification")
        pytest.skip("GracefulMelody.exe not found")

    in_xml = tmp_path / "in.musicxml"
    mscz = tmp_path / "roundtrip.mscz"
    rt_xml = tmp_path / "roundtrip.musicxml"
    # B12-R3-01 & B12-R5-05: Include ASCII, NBSP (U+00A0), and ideographic space (U+3000) around ALL 3 real <other-direction> markers!
    ws_xml = _MULTI_PIN_XML
    ws_xml = ws_xml.replace(
        b"<other-direction>GSCORE_UNCERTAIN:V=1:1:STEP_MISMATCH@p=0,x=0.12341",
        "  \n  GSCORE_UNCERTAIN:V=1:1:STEP_MISMATCH@p=0,x=0.12341".encode("utf-8").join([b"<other-direction>", b""]),
        1,
    )
    ws_xml = ws_xml.replace(
        b"<other-direction>GSCORE_UNCERTAIN:V=1:1:STEP_MISMATCH@p=0,x=0.12342",
        "\u00a0GSCORE_UNCERTAIN:V=1:1:STEP_MISMATCH@p=0,x=0.12342".encode("utf-8").join([b"<other-direction>", b""]),
        1,
    )
    ws_xml = ws_xml.replace(
        b"<other-direction>GSCORE_UNCERTAIN:V=1:1:illegible",
        "\u3000GSCORE_UNCERTAIN:V=1:1:illegible".encode("utf-8").join([b"<other-direction>", b""]),
        1,
    )
    ws_xml = ws_xml.replace(b"</other-direction>", "\u00a0\u3000</other-direction>".encode("utf-8"))
    # Non-vacuous guard: all 3 Unicode whitespace prefixes MUST be injected into ws_xml!
    assert b"<other-direction>  \n  GSCORE_UNCERTAIN:" in ws_xml
    assert "<other-direction>\u00a0GSCORE_UNCERTAIN:".encode("utf-8") in ws_xml
    assert "<other-direction>\u3000GSCORE_UNCERTAIN:".encode("utf-8") in ws_xml
    in_xml.write_bytes(ws_xml)

    p1 = subprocess.run([str(exe), "-o", str(mscz), str(in_xml)], capture_output=True, text=True, timeout=60, check=False)
    assert p1.returncode == 0 and mscz.is_file(), (p1.returncode, p1.stdout, p1.stderr)

    # Verify every GSCORE_UNCERTAIN StaffText stored inside .mscz is invisible & autoplace=0 (zero visual/PDF clutter!)
    with zipfile.ZipFile(mscz) as zf:
        mscx_names = [n for n in zf.namelist() if n.endswith(".mscx")]
        assert len(mscx_names) == 1
        mscx_root = etree.fromstring(zf.read(mscx_names[0]))
    st_nodes = [
        st for st in mscx_root.findall(".//StaffText")
        if "GSCORE_UNCERTAIN:" in "".join(st.itertext())
    ]
    assert len(st_nodes) == 3, f"Expected 3 hidden GSCORE_UNCERTAIN StaffText nodes in .mscz, got {len(st_nodes)}"
    for st in st_nodes:
        assert st.findtext("./visible") == "0", etree.tostring(st, encoding="unicode")
        assert st.findtext("./autoplace") == "0", etree.tostring(st, encoding="unicode")

    p2 = subprocess.run([str(exe), "-o", str(rt_xml), str(mscz)], capture_output=True, text=True, timeout=60, check=False)
    assert p2.returncode == 0 and rt_xml.is_file(), (p2.returncode, p2.stdout, p2.stderr)

    rt_bytes = rt_xml.read_bytes()
    rdy = audit_preconcert_readiness(rt_bytes)
    assert rdy["unresolved_omr_uncertain_count"] == 3, rdy
    pins = [it.get("pin") for it in rdy["unresolved_omr_uncertain"]]
    assert {"page": 0, "x": 0.12341, "y": 0.45} in pins
    assert {"page": 0, "x": 0.12342, "y": 0.45} in pins
    assert None in pins
    # B12-06: Co-located hidden playback tempo=108 MUST survive MusicXML -> .mscz -> MusicXML at exact signed beat 3 (2 quarters) with sound="yes"!
    _assert_hidden_tempo_at_beat(rt_bytes, expected_tempo="108", expected_beat_q=Fraction(2, 1), label="rt1")

    # B12-R5-01: Nested <direction><sound tempo="108"><offset>2</offset></sound> MUST override parent <direction><offset sound="yes">1</offset>
    # on real native MusicXML -> .mscz -> MusicXML round-trip (landing at beat 3 = 2 quarters, NOT beat 2 = 1 quarter)!
    nested_xml = _MULTI_PIN_XML.replace(
        b'<offset sound="yes">2</offset>\n        <sound tempo="108"/>',
        b'<offset sound="yes">1</offset>\n        <sound tempo="108"><offset>2</offset></sound>',
        1,
    )
    assert b'<sound tempo="108"><offset>2</offset></sound>' in nested_xml
    _assert_xsd(nested_xml)
    nested_in = tmp_path / "nested_in.musicxml"
    nested_mscz = tmp_path / "nested.mscz"
    nested_rt = tmp_path / "nested_rt.musicxml"
    nested_in.write_bytes(nested_xml)
    pn1 = subprocess.run([str(exe), "-o", str(nested_mscz), str(nested_in)], capture_output=True, text=True, timeout=60, check=False)
    assert pn1.returncode == 0 and nested_mscz.is_file(), (pn1.returncode, pn1.stdout, pn1.stderr)
    pn2 = subprocess.run([str(exe), "-o", str(nested_rt), str(nested_mscz)], capture_output=True, text=True, timeout=60, check=False)
    assert pn2.returncode == 0 and nested_rt.is_file(), (pn2.returncode, pn2.stdout, pn2.stderr)
    nested_rt_bytes = nested_rt.read_bytes()
    assert audit_preconcert_readiness(nested_rt_bytes)["unresolved_omr_uncertain_count"] == 3
    _assert_hidden_tempo_at_beat(nested_rt_bytes, expected_tempo="108", expected_beat_q=Fraction(2, 1), label="nested_sound_offset_rt")

    # B12-R5-01: Hidden <metronome print-object="no"> with parent <offset sound="yes">1</offset> AND nested
    # <sound tempo="108"><offset>2</offset></sound> MUST place hidden TempoText at beat 3 (2 quarters), NOT beat 2!
    metro_xml = _MULTI_PIN_XML.replace(
        b'<direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:STEP_MISMATCH@p=0,x=0.12341,y=0.45|E2=p+2,VLM=p+3</other-direction></direction-type>\n        <offset sound="yes">2</offset>\n        <sound tempo="108"/>',
        b'<direction-type><metronome print-object="no"><beat-unit>quarter</beat-unit><per-minute>108</per-minute></metronome></direction-type>\n        <offset sound="yes">1</offset>\n        <sound tempo="108"><offset>2</offset></sound>',
        1,
    )
    assert b'print-object="no"' in metro_xml and b'<sound tempo="108"><offset>2</offset></sound>' in metro_xml
    _assert_xsd(metro_xml)
    metro_in = tmp_path / "metro_in.musicxml"
    metro_mscz = tmp_path / "metro.mscz"
    metro_rt = tmp_path / "metro_rt.musicxml"
    metro_in.write_bytes(metro_xml)
    pm1 = subprocess.run([str(exe), "-o", str(metro_mscz), str(metro_in)], capture_output=True, text=True, timeout=60, check=False)
    assert pm1.returncode == 0 and metro_mscz.is_file(), (pm1.returncode, pm1.stdout, pm1.stderr)
    pm2 = subprocess.run([str(exe), "-o", str(metro_rt), str(metro_mscz)], capture_output=True, text=True, timeout=60, check=False)
    assert pm2.returncode == 0 and metro_rt.is_file(), (pm2.returncode, pm2.stdout, pm2.stderr)
    _assert_hidden_tempo_at_beat(metro_rt.read_bytes(), expected_tempo="108", expected_beat_q=Fraction(2, 1), label="hidden_metronome_nested_rt")

    # B12-R6-04: XSD-legal fractional decimal offset (<offset sound="yes">1.5</offset> with divisions=1 -> beat 2.5 = 3/2 quarters)
    # MUST survive native MusicXML -> .mscz -> MusicXML losslessly without readInt() truncation to 0!
    frac_xml = _MULTI_PIN_XML.replace(
        b'<offset sound="yes">2</offset>\n        <sound tempo="108"/>',
        b'<offset sound="yes">1.5</offset>\n        <sound tempo="108"/>',
        1,
    )
    assert b'<offset sound="yes">1.5</offset>' in frac_xml
    _assert_xsd(frac_xml)
    frac_in = tmp_path / "frac_in.musicxml"
    frac_mscz = tmp_path / "frac.mscz"
    frac_rt = tmp_path / "frac_rt.musicxml"
    frac_in.write_bytes(frac_xml)
    pf1 = subprocess.run([str(exe), "-o", str(frac_mscz), str(frac_in)], capture_output=True, text=True, timeout=60, check=False)
    assert pf1.returncode == 0 and frac_mscz.is_file(), (pf1.returncode, pf1.stdout, pf1.stderr)
    pf2 = subprocess.run([str(exe), "-o", str(frac_rt), str(frac_mscz)], capture_output=True, text=True, timeout=60, check=False)
    assert pf2.returncode == 0 and frac_rt.is_file(), (pf2.returncode, pf2.stdout, pf2.stderr)
    frac_rt_bytes = frac_rt.read_bytes()
    assert audit_preconcert_readiness(frac_rt_bytes)["unresolved_omr_uncertain_count"] == 3
    _assert_hidden_tempo_at_beat(frac_rt_bytes, expected_tempo="108", expected_beat_q=Fraction(3, 2), label="fractional_offset_1_5_rt")

    # Strip pin #1 on the MuseScore-exported XML, then run a SECOND MuseScore round-trip -> exact 2 markers AND exact beat-3 tempo=108 survive!
    stripped, meta = strip_omr_uncertain_markers(
        rt_bytes,
        target={"part_index": 0, "part_name": "Violin I", "bar_position": 1, "pin": {"page": 0, "x": 0.12341, "y": 0.45}},
    )
    assert meta == {"removed_uncertain_markers": 1, "remaining_uncertain_markers": 2, "targeted": True}
    copy_in = tmp_path / "copy_in.musicxml"
    copy_rt = tmp_path / "copy_rt.musicxml"
    copy_in.write_bytes(stripped)
    p3 = subprocess.run([str(exe), "-o", str(copy_rt), str(copy_in)], capture_output=True, text=True, timeout=60, check=False)
    assert p3.returncode == 0 and copy_rt.is_file(), (p3.returncode, p3.stdout, p3.stderr)
    copy_rt_bytes = copy_rt.read_bytes()
    rdy2 = audit_preconcert_readiness(copy_rt_bytes)
    assert rdy2["unresolved_omr_uncertain_count"] == 2
    pins2 = [it.get("pin") for it in rdy2["unresolved_omr_uncertain"]]
    assert {"page": 0, "x": 0.12341, "y": 0.45} not in pins2
    assert {"page": 0, "x": 0.12342, "y": 0.45} in pins2
    assert None in pins2
    _assert_hidden_tempo_at_beat(copy_rt_bytes, expected_tempo="108", expected_beat_q=Fraction(2, 1), label="rt2")


def test_b12_10_real_controller_dual_mode_undo_redo_and_fault_injection(tmp_path: Path) -> None:
    exe = _find_native_exe()
    if exe is None:
        if os.environ.get("GRACEFUL_REQUIRE_QT_TESTS", "").strip().lower() in ("1", "true", "yes"):
            pytest.fail("GracefulMelody.exe not found for B12-10 real controller integration test")
        pytest.skip("GracefulMelody.exe not found")

    state: dict[str, object] = {
        "mode": "real",
        "captured_targets": [],
        "download_hits": [],
        "jobs": {
            "fault01/fault.musicxml": _MULTI_PIN_XML,
        },
        "job_seq": 0,
    }

    class _MockSidecarHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, obj: dict) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/api/health":
                self._send_json(200, {"ok": True, "desktop_session": "qa_b12", "pid": os.getpid()})
                return
            if parsed.path == "/qa/mode":
                qs = parse_qs(parsed.query)
                state["mode"] = (qs.get("m") or ["real"])[0]
                self._send_json(200, {"mode": state["mode"]})
                return
            if parsed.path.startswith("/api/jobs/"):
                key = parsed.path.split("/api/jobs/", 1)[1]
                dl_hits = state["download_hits"]
                assert isinstance(dl_hits, list)
                dl_hits.append({"mode": state["mode"], "key": key})
                jobs = state["jobs"]
                assert isinstance(jobs, dict)
                payload = jobs.get(key)
                if payload is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/xml")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_error(404)

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/api/score/strip-omr-uncertain":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            ct = self.headers.get("Content-Type", "")
            msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(
                f"Content-Type: {ct}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
            )
            xml_bytes = b""
            target_raw: str | None = None
            for part in msg.iter_parts():
                name = part.get_param("name", header="content-disposition")
                if name == "file":
                    xml_bytes = part.get_payload(decode=True) or b""
                elif name == "target_json":
                    target_raw = (part.get_payload(decode=True) or b"").decode("utf-8")
            parsed_target = json.loads(target_raw) if target_raw is not None else None
            captured = state["captured_targets"]
            assert isinstance(captured, list)
            captured.append({"mode": state["mode"], "target": parsed_target})

            mode = str(state["mode"])
            # B12-10: Every fault response points to a REAL 200 OK downloadable MusicXML artifact so we prove
            # C++ aborted BEFORE downloading (download_hits == 0 for all fault modes)!
            fault_metas: dict[str, dict] = {
                "legacy_untargeted": {"removed_uncertain_markers": 3, "remaining_uncertain_markers": 0},
                "missing_targeted_valid_count": {"removed_uncertain_markers": 1, "remaining_uncertain_markers": 2},
                "bad_count_neg": {"removed_uncertain_markers": -1, "remaining_uncertain_markers": 2, "targeted": True},
                "bad_count_float": {"removed_uncertain_markers": 1.5, "remaining_uncertain_markers": 2, "targeted": True},
                "bad_count_gt1": {"removed_uncertain_markers": 2, "remaining_uncertain_markers": 1, "targeted": True},
                "bad_remaining_neg": {"removed_uncertain_markers": 1, "remaining_uncertain_markers": -1, "targeted": True},
                "miss_remaining": {"removed_uncertain_markers": 0, "remaining_uncertain_markers": 2, "targeted": True},
                "zero_xml": {"removed_uncertain_markers": 0, "remaining_uncertain_markers": 0, "targeted": True},
            }
            if mode in fault_metas:
                self._send_json(200, {
                    "job_id": "fault01",
                    "filename": "fault.musicxml",
                    "meta": fault_metas[mode],
                    "download_url": "/api/jobs/fault01/fault.musicxml",
                })
                return
            try:
                out_bytes, meta = strip_omr_uncertain_markers(xml_bytes, target=parsed_target)
            except Exception as exc:  # noqa: BLE001
                self._send_json(400, {"detail": str(exc)})
                return
            state["job_seq"] = int(state["job_seq"]) + 1
            jid = f"b12job{state['job_seq']}"
            fname = "live_omr_reviewed.musicxml"
            jobs = state["jobs"]
            assert isinstance(jobs, dict)
            jobs[f"{jid}/{fname}"] = out_bytes
            self._send_json(200, {
                "job_id": jid,
                "filename": fname,
                "meta": meta,
                "download_url": f"/api/jobs/{jid}/{fname}",
            })

    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockSidecarHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    try:
        qa_dir = tmp_path / "qa_single_pin"
        qa_dir.mkdir(parents=True)
        (qa_dir / "Temp").mkdir()
        src_xml = qa_dir / "multi_pin.musicxml"
        # B12-07: Use real orchestral "Horn in Bb" so MuseScore's longName ("Horn in B♭") tests accidental-glyph
        # parity across in-place export/reload AND subsequent Save-as-Copy/session confirmations!
        bb_xml = _MULTI_PIN_XML.replace(b"<part-name>Violin I</part-name>", b"<part-name>Horn in Bb</part-name>")
        src_xml.write_bytes(bb_xml)
        # B12-11: Seed real scan_review_checks() output (with intentionally stale part_id="P99" on check 0 to verify B12-07)
        real_seed = scan_review_checks(bb_xml, {"issues": []}, {})
        assert len(real_seed) == 3 and all(c.get("marker", "").startswith("GSCORE_UNCERTAIN:") for c in real_seed)
        real_seed[0]["part_id"] = "P99"
        (qa_dir / "seed_checks.json").write_text(json.dumps(real_seed, ensure_ascii=False), encoding="utf-8")

        env = dict(
            os.environ,
            GRACEFUL_MELODY_SELFTEST_DIR=str(qa_dir),
            GRACEFUL_MELODY_DEV_ROOT="",
            GM_QA_SINGLE_PIN=str(port),
            TEMP=str(qa_dir / "Temp"),
            TMP=str(qa_dir / "Temp"),
            APPDATA=str(qa_dir / "Roaming"),
            LOCALAPPDATA=str(qa_dir / "Local"),
            SYMSCORE_DATA_DIR=str(qa_dir / "data"),
        )
        for k in list(env):
            if k.startswith("GM_QA_") and k != "GM_QA_SINGLE_PIN":
                env.pop(k)

        exe_log = qa_dir / "exe.log"
        with exe_log.open("wb") as logf:
            proc = subprocess.run(
                [str(exe), str(src_xml)],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=logf,
                stderr=subprocess.STDOUT,
                timeout=120,
                check=False,
            )
        log_tail = exe_log.read_text(encoding="utf-8", errors="replace")[-1500:]
        assert proc.returncode == 0, (proc.returncode, log_tail)

        qa_json = qa_dir / "single_pin_qa.json"
        assert qa_json.is_file(), f"Missing single_pin_qa.json; files={list(qa_dir.iterdir())}"
        rep = json.loads(qa_json.read_text(encoding="utf-8"))
        checks = rep["checks"]
        # B12-R6-06: Enforce required check-key set so missing/stale/empty checks can NEVER vacuously pass!
        required_keys = {
            "loaded_score",
            "seed_checks_loaded",
            "initial_export",
            "b12_01_native_reject_empty_marker",
            "b12_01_native_reject_ws_marker",
            "b12_01_native_reject_null_marker",
            "b12_r5_04_valid_locate_precheck",
            "b12_r4_02_reject_bar_conflict",
            "b12_07_reject_missing_part",
            "b12_12_reject_truncated_snap",
            "b12_04_reject_untargeted",
            "b12_04_reject_missing_targeted",
            "b12_04_reject_neg_count",
            "b12_04_reject_float_count",
            "b12_04_reject_gt1_count",
            "b12_10_reject_remaining_neg",
            "b12_05_reject_miss_inplace",
            "b12_05_reject_miss_copy",
            "b12_05_zero_xml_copy_reject",
            "inplace_ok",
            "inplace_export",
            "b12_r3_02_dismiss_normal",
            "b12_08_undo_checks",
            "b12_08_undo_export",
            "b12_08_redo_checks",
            "b12_08_redo_export",
            "restored_for_copy",
            "b12_r3_02_unrelated_no_resurrect",
            "copy_orig_preserved",
            "copy_reopened_child",
            "b12_08_native_edit_pushed",
            "b12_08_session_clear",
            "b12_r4_01_prefer_ctrl_undo_over_native",
            "b12_08_interleaved_undo1_session",
            "b12_r4_01_prefer_ctrl_redo_after_undo",
            "b12_08_interleaved_undo2_native",
            "b12_r4_01_native_redo_before_session",
            "b12_08_interleaved_redo1_native",
            "b12_r4_01_session_redo_top_after_native",
            "b12_08_interleaved_redo2_session",
            "b12_r6_01_sibling_undo_redo_sync",
            "b12_r6_02_history_jump_index_reuse",
            "b12_r6_05_history_count_truncated",
            "b12_08_branch_truncates_native_redo",
            "b12_r4_03_switch_scan_refreshes_undo",
        }
        missing_keys = required_keys - set(checks.keys())
        assert not missing_keys, f"Missing required beta12 controller checks (stale EXE?): {sorted(missing_keys)}"
        for k, v in checks.items():
            assert v is True, f"Real controller check {k!r} failed: {checks} (last_error={rep.get('last_error')!r})"

        # B12-10: Verify ALL fault modes fired HTTP POST AND triggered ZERO downloads!
        captured_modes = [c["mode"] for c in state["captured_targets"]]  # type: ignore[index]
        for expected_fault_mode in (
            "legacy_untargeted",
            "missing_targeted_valid_count",
            "bad_count_neg",
            "bad_count_float",
            "bad_count_gt1",
            "bad_remaining_neg",
            "miss_remaining",
        ):
            assert expected_fault_mode in captured_modes, f"Fault mode {expected_fault_mode!r} never fired: {captured_modes}"
        dl_hits = state["download_hits"]
        assert isinstance(dl_hits, list)
        assert [h["mode"] for h in dl_hits] == ["real", "real"], f"Unexpected download hits during fault modes: {dl_hits}"

        # B12-01 & B12-07: Verify captured target_json sent by real C++ controller resolved live part_index=0
        # WITHOUT stale part_id OR conflicting part_name (even when MuseScore longName differs!), AND blank/null markers aborted locally (only 2 real calls)!
        real_calls = [c for c in state["captured_targets"] if c["mode"] == "real"]  # type: ignore[index]
        assert len(real_calls) == 2, real_calls  # 1 in-place + 1 Save-as-Copy (bad markers & bad part "Tuba" aborted locally before HTTP!)
        for call in real_calls:
            tgt = call["target"]
            assert "part_id" not in tgt, f"Stale part_id leaked into target_json: {tgt}"
            assert "part_name" not in tgt, f"Conflicting part_name leaked into target_json: {tgt}"
            assert tgt["part_index"] == 0
            assert tgt["marker"].startswith("GSCORE_UNCERTAIN:V=1:1:STEP_MISMATCH@p=0,x=0.12341,y=0.45")
            assert tgt["pin"] == {"page": 0, "x": 0.12341, "y": 0.45}

        # Verify real MuseScore XML contents AND exact signed beat-3 hidden tempo=108 survival (B12-06) across ALL snapshots!
        for snap_name, exp_cnt in (
            ("initial_export.musicxml", 3),
            ("after_inplace.musicxml", 2),
            ("after_undo.musicxml", 3),
            ("after_redo.musicxml", 2),
            ("copy_reopened_export.musicxml", 2),
        ):
            sb = (qa_dir / snap_name).read_bytes()
            assert audit_preconcert_readiness(sb)["unresolved_omr_uncertain_count"] == exp_cnt, snap_name
            _assert_hidden_tempo_at_beat(sb, expected_tempo="108", expected_beat_q=Fraction(2, 1), label=snap_name)
        rdy_in = audit_preconcert_readiness((qa_dir / "after_inplace.musicxml").read_bytes())
        assert {"page": 0, "x": 0.12341, "y": 0.45} not in [x.get("pin") for x in rdy_in["unresolved_omr_uncertain"]]
        assert {"page": 0, "x": 0.12342, "y": 0.45} in [x.get("pin") for x in rdy_in["unresolved_omr_uncertain"]]

        # Verify Save-as-Copy child window reopened with exact 2 XML markers AND exact 2 checks from review.json!
        child_rep = json.loads((qa_dir / "copy_reopened.json").read_text(encoding="utf-8"))
        assert child_rep["scan_checks_count"] == 2, child_rep
        assert child_rep["parts_count"] == 2, child_rep
        assert child_rep["reopened_export"] is True, child_rep
        rdy_child = audit_preconcert_readiness((qa_dir / "copy_reopened_export.musicxml").read_bytes())
        child_pins = [x.get("pin") for x in rdy_child["unresolved_omr_uncertain"]]
        assert {"page": 0, "x": 0.12341, "y": 0.45} not in child_pins
        assert {"page": 0, "x": 0.12342, "y": 0.45} in child_pins
        assert None in child_pins
    finally:
        server.shutdown()
        server.server_close()


def test_beta12_real_qt6_qml_confirm_single_pin_ui() -> None:
    py_qt = _find_pyside6_python()
    require_qt = os.environ.get("GRACEFUL_REQUIRE_QT_TESTS", "").strip().lower() in ("1", "true", "yes")
    if py_qt is None:
        msg = "PySide6 Qt6 runtime not found"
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
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt

qml_dir = Path(sys.argv[1])
app = QGuiApplication(sys.argv)

with tempfile.TemporaryDirectory() as td:
    img_path = Path(td) / "scan.png"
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
            self._omrOverallConfidence = 0.9
            self._hasScore = True
            self._originalBars = 8
            self._measureCount = 8
            self._isNoteInput = False
            self._preferSaveAsCopy = False
            self._lastOmrOutputPath = "C:/scores/test.musicxml"
            self._notationViewToken = 1
            self._activeScanHighlight = {}
            self._scanChecks = [
                {"bar": 1, "number": "1", "kind": "uncertain", "part_index": 0, "part_name": "Violin I", "voice": "1", "detail": "STEP_MISMATCH", "pin": {"page": 0, "x": 0.25, "y": 0.15}},
                {"bar": 2, "number": "2", "kind": "uncertain", "part_index": 0, "part_name": "Violin I", "voice": "1", "detail": "STEP_MISMATCH", "pin": {"page": 0, "x": 0.55, "y": 0.25}},
            ]
            self.single_calls = []
            self.all_calls = []

        @Property(bool, notify=sidecarStateChanged)
        def showOmrCompare(self): return self._showOmrCompare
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
        @Property(bool, notify=sidecarStateChanged)
        def preferSaveAsCopy(self): return self._preferSaveAsCopy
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
            self._omrComparePageIndex = int(self._scanChecks[idx]["pin"]["page"])
            self.sidecarStateChanged.emit()
            return True

        @Slot(int)
        def setOmrComparePage(self, idx):
            self._omrComparePageIndex = int(idx)
            self.sidecarStateChanged.emit()

        @Slot(int, bool)
        def runStripSingleOmrUncertainOnCurrent(self, idx, in_place):
            self.single_calls.append((int(idx), bool(in_place)))
            if 0 <= int(idx) < len(self._scanChecks):
                self._scanChecks = [c for i, c in enumerate(self._scanChecks) if i != int(idx)]
                self.sidecarStateChanged.emit()

        @Slot(bool)
        def runStripOmrUncertainOnCurrent(self, in_place):
            self.all_calls.append(bool(in_place))

        @Slot(int, int, bool)
        def jumpToMeasure(self, bar, part, sel): pass
        @Slot(int, result=bool)
        def dismissScanCheck(self, idx): return False

    imp = Path(td) / "imports"
    for mod in ("Muse/Ui", "Muse/UiComponents", "MuseScore/AppShell", "MuseScore/NotationScene"):
        d = imp / mod
        d.mkdir(parents=True, exist_ok=True)
        (d / "Dummy.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
        (d / "qmldir").write_text(f"module {mod.replace('/', '.')}\nDummy 1.0 Dummy.qml\n", encoding="utf-8")

    ctrl = StubCtrl()
    wrapper_path = qml_dir / "_beta12_ui_harness.qml"
    wrapper_qml = f'''
import QtQuick
import "{qml_dir.as_uri()}"
Item {{
    id: host
    width: 720; height: 900
    property var controller: testCtrl
    property bool zh: true
    function tr(z, e) {{ return zh ? z : e }}
    function trFmt(z, e, args) {{ var s = zh ? z : e; if (args) {{ for (var i = 0; i < args.length; ++i) s = s.replace("%" + (i + 1), String(args[i])); }} return s }}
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
    property real scanZoom: 1.0
    property int scanRotation: 0
    property var paintView: ({{ width: 800, height: 600 }})
    function releaseEditorFocus() {{}}

    GracefulMelodyOmrComparePane {{
        id: pane
        objectName: "omrPane"
        studio: host
        anchors.fill: parent
    }}
}}
'''
    view = QQuickView()
    view.engine().addImportPath(str(imp))
    view.engine().addImportPath(str(qml_dir))
    view.rootContext().setContextProperty("testCtrl", ctrl)
    qml_tmp = Path(td) / "wrapper.qml"
    qml_tmp.write_text(wrapper_qml, encoding="utf-8")
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.resize(720, 900)
    view.setSource(QUrl.fromLocalFile(str(qml_tmp)))
    assert view.status() == QQuickView.Ready, [e.toString() for e in view.errors()]
    view.show()
    app.processEvents()
    root = view.rootObject()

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

    def click_item(item):
        pt = item.mapToScene(QPointF(item.width() / 2.0, item.height() / 2.0)).toPoint()
        QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, pt)
        app.processEvents()

    confirm_btn = find("confirmSingleUncertainBtn")
    strip_all_btn = find("stripOmrUncertainBtn")
    dism_btn = find("dismissCheck")

    assert confirm_btn.property("visible") is False
    assert "(2)" in str(strip_all_btn.property("text"))

    # Real mouse click on pin 1
    pin1 = next(it for it in walk_items(root) if it.objectName() == "omrUncertainPin_1")
    click_item(pin1)
    assert confirm_btn.property("visible") is True
    assert confirm_btn.property("enabled") is True
    assert dism_btn.property("enabled") is False

    # B12-13: Verify ZERO horizontal overflow across ZH & EN at narrow (260px, 350px) and standard (480px) widths!
    for lang_zh in (True, False):
        root.setProperty("zh", lang_zh)
        for test_w in (260, 350, 480):
            view.resize(test_w, 900)
            root.setProperty("width", test_w)
            app.processEvents()
            QTest.qWait(20)
            for bname, btn in (("confirm", confirm_btn), ("stripAll", strip_all_btn)):
                if btn.property("visible"):
                    right_x = btn.mapToScene(QPointF(btn.width(), 0.0)).x()
                    assert right_x <= test_w + 1.0, (lang_zh, test_w, bname, right_x)
    root.setProperty("zh", True)
    view.resize(720, 900)
    root.setProperty("width", 720)
    app.processEvents()
    QTest.qWait(20)

    # Real mouse click on confirmSingleUncertainBtn -> removes pin 1, uncertainCount drops from 2 to 1
    click_item(confirm_btn)
    assert ctrl.single_calls == [(1, True)], ctrl.single_calls
    assert ctrl.all_calls == []
    assert int(strip_all_btn.property("uncertainCount")) == 1
    assert "(2)" not in str(strip_all_btn.property("text"))

    # Locate remaining pin 0, verify bar-count mismatch disables confirmSingleUncertainBtn (and mouseClick does NOT fire!)
    pin0 = next(it for it in walk_items(root) if it.objectName() == "omrUncertainPin_0")
    click_item(pin0)
    assert confirm_btn.property("visible") is True and confirm_btn.property("enabled") is True
    ctrl._measureCount = 9
    ctrl.scoreStateChanged.emit()
    app.processEvents()
    assert confirm_btn.property("enabled") is False
    click_item(confirm_btn)
    assert len(ctrl.single_calls) == 1, "Disabled button must not fire on mouse click"
    assert strip_all_btn.property("enabled") is True

    # Restore bars, switch to page 1 -> confirmSingleUncertainBtn hides (O05 safety!)
    ctrl._measureCount = 8
    ctrl.scoreStateChanged.emit()
    app.processEvents()
    assert confirm_btn.property("enabled") is True
    click_item(find("nextScan"))
    assert confirm_btn.property("visible") is False

    view.close()

    # B12-R4-01: Verify GracefulMelodyCentralHost.qml has ZERO competing StandardKey.Undo / StandardKey.Redo
    # QML Shortcuts so MuseScore's unified ApplicationActionController::doGlobalUndo/doGlobalRedo intercepts
    # Ctrl+Z / Ctrl+Y cleanly without Qt shortcut ambiguity!
    central_qml = (qml_dir / "GracefulMelodyCentralHost.qml").read_text(encoding="utf-8")
    assert "StandardKey.Undo" not in central_qml, "Competing StandardKey.Undo QML Shortcut causes Qt ambiguity!"
    assert "StandardKey.Redo" not in central_qml, "Competing StandardKey.Redo QML Shortcut causes Qt ambiguity!"
    print("QT6_REAL_QML_BETA12_OK")
"""
    proc = subprocess.run([py_qt, "-c", harness, str(qml_dir)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0 and "QT6_REAL_QML_BETA12_OK" in proc.stdout, (proc.stdout, proc.stderr)


def test_wave1_workstation_ux_and_stability_regressions() -> None:
    """Verify Wave 1 real Qt6 QML & C++ stability/UX fixes:
    1. In-place single-pin confirm auto-advances to next check even across notationViewToken reload.
    2. 90-degree rotated scan compare still auto-scrolls to active measure highlight.
    3. Zero QML `textMuted` TypeError in Mode 2; privacy + 1-click HOMR fallback in Mode 1; empty-start card in Mode 0.
    4. All ensureSidecarRunning() callers in controller.cpp / _services.cpp carry QPointer self-guards.
    """
    qml_dir = REPO_ROOT / "native_studio" / "qml"
    cpp_dir = REPO_ROOT / "native_studio" / "cpp"

    m2_qml = (qml_dir / "GracefulMelodyMode2LibrarianPanel.qml").read_text(encoding="utf-8")
    assert "textMuted" not in m2_qml, "Undefined studio.textMuted property causes Qt runtime TypeError"
    m1_qml = (qml_dir / "GracefulMelodyMode1ImportPanel.qml").read_text(encoding="utf-8")
    assert "fallbackToHomrBtn" in m1_qml and "隐私承诺" in m1_qml and "Zero-Retention Privacy" in m1_qml
    m0_qml = (qml_dir / "GracefulMelodyMode0RefinePanel.qml").read_text(encoding="utf-8")
    assert "mode0EmptyStartCard" in m0_qml and "emptyOpenScoreBtn" in m0_qml
    ov_qml = (qml_dir / "GracefulMelodyOverlays.qml").read_text(encoding="utf-8")
    assert 'runRehearsalLayerOnCurrent("strip", "", !overlaysRoot.studio.controller.preferSaveAsCopy)' in ov_qml

    # Verify every ensureSidecarRunning(&err) site in controller.cpp and _services.cpp has BOTH QPointer declaration AND post-call guards
    for fname in ("gracefulmelodycontroller.cpp", "gracefulmelodycontroller_services.cpp"):
        lines = (cpp_dir / fname).read_text(encoding="utf-8").splitlines()
        for idx, line in enumerate(lines):
            if "ensureSidecarRunning(&err)" in line:
                before = "\n".join(lines[max(0, idx - 14) : idx + 1])
                after = "\n".join(lines[idx : min(len(lines), idx + 36)])
                assert "QPointer<GracefulMelodyController> self(this);" in before, (
                    f"Missing QPointer self(this) before ensureSidecarRunning(&err) at {fname}:{idx + 1}"
                )
                assert after.count("if (!self)") >= 2 or "|| !self)" in line, (
                    f"Missing failure & success if (!self) guards around ensureSidecarRunning(&err) at {fname}:{idx + 1}"
                )

    py_qt = _find_pyside6_python()
    require_qt = os.environ.get("GRACEFUL_REQUIRE_QT_TESTS", "").strip().lower() in ("1", "true", "yes")
    if py_qt is None:
        msg = "PySide6 Qt6 runtime not found"
        if require_qt:
            pytest.fail(f"GRACEFUL_REQUIRE_QT_TESTS=1: {msg}")
        pytest.skip(msg)

    harness = r"""
import os, sys, tempfile
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, QPointF, Qt, QUrl, Property, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickView
from PySide6.QtTest import QTest

qml_dir = Path(sys.argv[1])
app = QGuiApplication([])

class StubCtrl(QObject):
    sidecarStateChanged = Signal()
    scoreStateChanged = Signal()
    shellStateChanged = Signal()
    playbackStateChanged = Signal()
    def __init__(self):
        super().__init__()
        self._checks = [
            {"bar": 1, "number": "1", "kind": "uncertain", "part_index": 0, "part_name": "Vln",
             "voice": "1", "detail": "accidental", "marker": "GSCORE_UNCERTAIN:1:0:accidental@0:0.20,0.20",
             "pin": {"page": 0, "x": 0.20, "y": 0.20}},
            {"bar": 1, "number": "1", "kind": "uncertain", "part_index": 0, "part_name": "Vln",
             "voice": "1", "detail": "accidental", "marker": "GSCORE_UNCERTAIN:1:0:accidental@0:0.20,0.20",
             "pin": {"page": 0, "x": 0.20, "y": 0.20}},
            {"bar": 2, "number": "2", "kind": "uncertain", "part_index": 0, "part_name": "Vln",
             "voice": "1", "detail": "rhythm", "marker": "GSCORE_UNCERTAIN:1:0:rhythm@0:0.70,0.80",
             "pin": {"page": 0, "x": 0.70, "y": 0.80}},
        ]
        self._token = 1
        self._busy = False
        self._prefer_copy = False
        self._fail_next_confirm = False
        self._hl = {"valid": False}
        self.located_indices = []
    @Property(bool, notify=shellStateChanged)
    def showOmrCompare(self): return True
    @Property(bool, notify=shellStateChanged)
    def showAboutModal(self): return False
    @Property(bool, notify=shellStateChanged)
    def showExtensionsModal(self): return False
    @Property(bool, notify=shellStateChanged)
    def showOnboardingModal(self): return False
    @Property(bool, notify=scoreStateChanged)
    def hasScore(self): return True
    @Property(int, notify=scoreStateChanged)
    def originalBars(self): return 8
    @Property(int, notify=scoreStateChanged)
    def measureCount(self): return 8
    @Property(int, notify=scoreStateChanged)
    def notationViewToken(self): return self._token
    @Property(bool, notify=playbackStateChanged)
    def isNoteInput(self): return False
    @Property(bool, notify=sidecarStateChanged)
    def sidecarBusy(self): return self._busy
    @Property(bool, notify=shellStateChanged)
    def preferSaveAsCopy(self): return self._prefer_copy
    @Property(str, notify=sidecarStateChanged)
    def lastOmrOutputPath(self): return "/tmp/omr_test.musicxml"
    @Property(str, notify=sidecarStateChanged)
    def omrPreviewImagePath(self): return ""
    @Property("QVariantList", notify=sidecarStateChanged)
    def omrComparePages(self): return ["p0.png"]
    @Property(int, notify=sidecarStateChanged)
    def omrComparePageIndex(self): return 0
    @Property("QVariantList", notify=sidecarStateChanged)
    def scanChecks(self): return self._checks
    @Property("QVariantList", notify=sidecarStateChanged)
    def omrMeasureConfidence(self): return []
    @Property(float, notify=sidecarStateChanged)
    def omrOverallConfidence(self): return 0.9
    @Property("QVariantMap", notify=scoreStateChanged)
    def activeScanHighlight(self): return self._hl
    @Slot(int, float, float, result=bool)
    def locateScanCheck(self, idx, vw, vh):
        if 0 <= idx < len(self._checks):
            self.located_indices.append(idx)
            return True
        return False
    @Slot(int, bool)
    def runStripSingleOmrUncertainOnCurrent(self, idx, in_place):
        if not in_place:
            return
        if self._fail_next_confirm:
            self._fail_next_confirm = False
            self._busy = True
            self.sidecarStateChanged.emit()
            self._busy = False
            self.sidecarStateChanged.emit()
            return
        # Simulate REAL C++ applyMusicXmlBytesInPlace order:
        # 1) sidecarBusy=True -> 2) notationViewToken++ -> 3) sidecarBusy=False & scanChecks trimmed!
        self._busy = True
        self.sidecarStateChanged.emit()
        self._token += 1
        self.scoreStateChanged.emit()
        self._checks = [c for i, c in enumerate(self._checks) if i != idx]
        self._busy = False
        self.sidecarStateChanged.emit()
    @Slot(bool)
    def runStripOmrUncertainOnCurrent(self, in_place):
        self._busy = True
        self.sidecarStateChanged.emit()
        self._token += 1
        self.scoreStateChanged.emit()
        self._checks = []
        self._busy = False
        self.sidecarStateChanged.emit()
    @Slot(int)
    def setOmrComparePage(self, idx): pass

ctrl = StubCtrl()
qml_src = f'''
import QtQuick
import "{qml_dir.as_uri()}"
Item {{
    id: studio
    width: 520; height: 600
    property var controller: stubCtrl
    property bool zh: true
    function tr(z, e) {{ return zh ? z : e }}
    function trFmt(z, e, args) {{ var s = zh ? z : e; if (args) {{ for (var i = 0; i < args.length; ++i) s = s.replace("%" + (i + 1), String(args[i])); }} return s }}
    property bool dark: false
    property bool textInputFocused: false
    property bool showCommandPalette: false
    property bool showJianpuLightbox: false
    property string uiFont: "Microsoft YaHei UI"
    property color panelBg: "#FAF8F3"; property color cardBg: "#FFF"; property color fieldBg: "#F7F4EE"
    property color chipBg: "#F3F0E8"; property color chipHover: "#EAE4D8"; property color chipActiveBg: "#F7E9EB"
    property color chipActiveBorder: "#9E2A3B"; property color chipActiveText: "#8E2233"; property color lineCol: "#E6E0D5"
    property color accentCol: "#9E2A3B"; property color textPrimary: "#1C1917"; property color textSecondary: "#6B655D"
    property color warnBg: "#FDF5E6"; property color warnBorder: "#E5C98E"; property color warnText: "#7B500A"
    property color okBg: "#E6F3EC"; property color okBorder: "#B4DEC6"; property color okText: "#1B5E3F"
    property real scanZoom: 2.0
    property int scanRotation: 0
    property var paintView: ({{ width: 800, height: 600 }})
    function releaseEditorFocus() {{}}
    GracefulMelodyOmrComparePane {{ id: pane; anchors.fill: parent; studio: studio }}
}}
'''
with tempfile.TemporaryDirectory(prefix="gm_wave1_qml_") as td:
    imp = Path(td) / "imports"
    for mod in ("Muse/Ui", "Muse/UiComponents", "MuseScore/AppShell", "MuseScore/NotationScene"):
        d = imp / mod
        d.mkdir(parents=True, exist_ok=True)
        (d / "Dummy.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
        (d / "qmldir").write_text(f"module {mod.replace('/', '.')}\nDummy 1.0 Dummy.qml\n", encoding="utf-8")
    tmp_qml = Path(td) / "wave1_qa.qml"
    tmp_qml.write_text(qml_src, encoding="utf-8")
    view = QQuickView()
    view.engine().addImportPath(str(imp))
    view.engine().addImportPath(str(qml_dir))
    view.rootContext().setContextProperty("stubCtrl", ctrl)
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.resize(520, 600)
    view.setSource(QUrl.fromLocalFile(str(tmp_qml)))
    assert view.status() == QQuickView.Status.Ready, [e.toString() for e in view.errors()]
    view.show()
    app.processEvents()
    QTest.qWait(40)
    root = view.rootObject()
    def walk(it):
        yield it
        for ch in it.childItems():
            yield from walk(ch)
    find = lambda n: next(it for it in walk(root) if it.objectName() == n)
    nxt = find("nextCheck")
    conf = find("confirmSingleUncertainBtn")

    # 1a. Duplicate check auto-advance: confirming duplicate check 0 decreases match count (2->1) and advances to idx 0!
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, nxt.mapToScene(QPointF(nxt.width()/2, nxt.height()/2)).toPoint())
    app.processEvents(); QTest.qWait(30)
    assert ctrl.located_indices == [0], ctrl.located_indices
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, conf.mapToScene(QPointF(conf.width()/2, conf.height()/2)).toPoint())
    app.processEvents(); QTest.qWait(40)
    assert len(ctrl._checks) == 2
    assert ctrl.located_indices == [0, 0], f"Duplicate check should auto-advance, got {ctrl.located_indices}"

    # 1b. Failed confirm MUST clear armed state on sidecarBusy->false so a later BUSY reload trimming checks
    # (where onNotationTokenChanged does NOT clear pending advance!) cannot hijack navigation!
    ctrl._fail_next_confirm = True
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, conf.mapToScene(QPointF(conf.width()/2, conf.height()/2)).toPoint())
    app.processEvents(); QTest.qWait(30)
    assert len(ctrl.located_indices) == 2
    ctrl._busy = True
    ctrl.sidecarStateChanged.emit()
    ctrl._token += 1
    ctrl.scoreStateChanged.emit()
    ctrl._checks = ctrl._checks[1:]
    ctrl._busy = False
    ctrl.sidecarStateChanged.emit()
    app.processEvents(); QTest.qWait(30)
    assert len(ctrl.located_indices) == 2, f"Failed confirm left stale arm: {ctrl.located_indices}"

    # 1c. Save-as-Copy mode MUST NOT arm auto-advance (verify via subsequent busy reload trimming a duplicate check)!
    ctrl._checks = [
        {"bar": 1, "number": "1", "kind": "uncertain", "part_index": 0, "part_name": "Vln",
         "voice": "1", "detail": "accidental", "marker": "GSCORE_UNCERTAIN:1:0:accidental@0:0.20,0.20",
         "pin": {"page": 0, "x": 0.20, "y": 0.20}},
        {"bar": 2, "number": "2", "kind": "uncertain", "part_index": 0, "part_name": "Vln",
         "voice": "1", "detail": "rhythm", "marker": "GSCORE_UNCERTAIN:1:0:rhythm@0:0.70,0.80",
         "pin": {"page": 0, "x": 0.70, "y": 0.80}},
    ]
    ctrl.sidecarStateChanged.emit()
    app.processEvents(); QTest.qWait(20)
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, nxt.mapToScene(QPointF(nxt.width()/2, nxt.height()/2)).toPoint())
    app.processEvents(); QTest.qWait(30)
    assert len(ctrl.located_indices) == 3
    ctrl._prefer_copy = True
    ctrl.shellStateChanged.emit()
    app.processEvents()
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, conf.mapToScene(QPointF(conf.width()/2, conf.height()/2)).toPoint())
    app.processEvents(); QTest.qWait(20)
    # Trigger a busy reload removing the previously located check: if Save-as-Copy had armed advance, this would jump!
    ctrl._busy = True
    ctrl.sidecarStateChanged.emit()
    ctrl._token += 1
    ctrl.scoreStateChanged.emit()
    ctrl._checks = ctrl._checks[1:]
    ctrl._busy = False
    ctrl.sidecarStateChanged.emit()
    app.processEvents(); QTest.qWait(30)
    assert len(ctrl.located_indices) == 3, f"Save-as-Copy armed stale auto-advance: {ctrl.located_indices}"
    ctrl._prefer_copy = False
    ctrl.shellStateChanged.emit()

    # 2. Non-vacuous 90 & 270 deg rotated highlight scroll: reset contentX/contentY to 0 BEFORE emitting _hl!
    flicks = [it for it in walk(root) if it.metaObject().className().startswith("QQuickFlickable") and it.height() > 150]
    assert len(flicks) == 1, len(flicks)
    flick = flicks[0]
    # Clear located pin first so measure-box tracking takes over
    ctrl._token += 1
    ctrl.scoreStateChanged.emit()
    app.processEvents(); QTest.qWait(20)
    for deg in (90, 270):
        root.setProperty("scanRotation", deg)
        app.processEvents(); QTest.qWait(30)
        flick.setProperty("contentX", 0.0)
        flick.setProperty("contentY", 0.0)
        app.processEvents()
        assert flick.property("contentX") == 0.0 and flick.property("contentY") == 0.0
        # Highlight near bottom-right of unrotated scan -> maps to far side on BOTH 90 and 270 deg
        ctrl._hl = {"valid": True, "page": 0, "measure": 5, "bar_position": 5, "x": 0.85, "y": 0.85, "width": 0.1, "height": 0.1}
        ctrl.scoreStateChanged.emit()
        app.processEvents(); QTest.qWait(40)
        assert flick.property("contentX") > 50 or flick.property("contentY") > 50, (
            deg, flick.property("contentX"), flick.property("contentY")
        )
    view.close()
    print("WAVE1_QT6_REGRESSION_OK")
"""
    proc = subprocess.run([py_qt, "-c", harness, str(qml_dir)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0 and "WAVE1_QT6_REGRESSION_OK" in proc.stdout, (proc.stdout, proc.stderr)
