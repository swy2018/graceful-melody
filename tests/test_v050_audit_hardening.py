"""Comprehensive v0.5.0 Audit Hardening Regression Tests.
Locks down every Round 1-3 defect discovered across FastAPI, MusicXML Ops, Jianpu, and Rust Core.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from symscore.jianpu import jianpu_to_musicxml, musicxml_to_jianpu
from symscore.ops import split_score
from symscore.web.app import _job_file_url, _parse_pages, app

REPO_ROOT = Path(__file__).resolve().parents[1]
RUST_EXE = REPO_ROOT / "rust_core" / "target" / "release" / ("symscore_rs.exe" if sys.platform == "win32" else "symscore_rs")


def test_parse_pages_variants_and_rejection() -> None:
    assert _parse_pages("") is None
    assert _parse_pages("   ") is None
    assert _parse_pages(None) is None
    assert _parse_pages("1") == [1]
    assert _parse_pages("1–3") == [1, 2, 3]
    assert _parse_pages("3-1") == [1, 2, 3]
    assert _parse_pages("1，3、5~6") == [1, 3, 5, 6]
    with pytest.raises(ValueError):
        _parse_pages("0")
    with pytest.raises(ValueError):
        _parse_pages("abc")


def test_job_file_url_encodes_hash_and_unicode_and_serves_200() -> None:
    client = TestClient(app)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Violin #1</part-name></score-part></part-list>'
        '<part id="P1"><measure number="1"><attributes><divisions>1</divisions>'
        '<time><beats>4</beats><beat-type>4</beat-type></time>'
        '<clef><sign>G</sign><line>2</line></clef></attributes>'
        '<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note>'
        '</measure></part></score-partwise>'
    ).encode("utf-8")

    # Test filename containing '#' + Chinese chars (previously truncated URLs at '#')
    resp = client.post(
        "/api/repair-xml",
        files={"file": ("F#小调协奏曲.musicxml", xml, "application/xml")},
    )
    assert resp.status_code == 200, resp.text
    dl_url = resp.json()["download_url"]
    assert "#" not in dl_url  # Must be percent-encoded as %23!
    assert "%23" in dl_url
    got = client.get(dl_url)
    assert got.status_code == 200
    assert b"<score-partwise" in got.content

    # Also test URL encoding helper directly
    encoded = _job_file_url("job_1", "F#?100% 思乡曲.musicxml")
    assert "#" not in encoded and "?" not in encoded and " " not in encoded


def test_split_score_deduplicates_identical_part_names_and_breaks_multirest_on_clef(tmp_path: Path) -> None:
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Horn in F</part-name></score-part>
    <score-part id="P2"><part-name>Horn in F</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><rest measure="yes"/><duration>4</duration></note></measure>
    <measure number="2"><note><rest measure="yes"/><duration>4</duration></note></measure>
    <measure number="3"><attributes><clef><sign>F</sign><line>4</line></clef></attributes><note><rest measure="yes"/><duration>4</duration></note></measure>
    <measure number="4"><note><rest measure="yes"/><duration>4</duration></note></measure>
  </part>
  <part id="P2">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="3"><note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="4"><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    parts = split_score(xml, tmp_path / "split_out", add_multimeasure_rests=True)
    assert len(parts) == 2
    # Distinct output files on disk (never overwrite each other!)
    assert parts[0].output_path != parts[1].output_path
    assert parts[0].output_path.is_file() and parts[1].output_path.is_file()
    # P1 has 4 rest bars split by a clef change at bar 3 -> MUST be 2 separate 2-bar multirests, NOT one 4-bar multirest!
    assert parts[0].multimeasure_rest_groups == 2
    p1_text = parts[0].output_path.read_text(encoding="utf-8")
    assert "<multiple-rest>2</multiple-rest>" in p1_text
    assert "<multiple-rest>4</multiple-rest>" not in p1_text


def test_jianpu_suffix_keys_triplet_roundtrip_and_multipage_pdf(tmp_path: Path) -> None:
    # 1. Suffix key notation ("1=Bb", "1=F#") + explicit triplet duration syntax ("3(1/3)")
    dsl = "# Triplet Test\n1=Bb 4/4\n| 1(1/3) 2(1/3) 3(1/3) 5 6 7 | 1' - - - |"
    xml_bytes = jianpu_to_musicxml(dsl)
    assert b"<fifths>-2</fifths>" in xml_bytes

    jp = musicxml_to_jianpu(xml_bytes, mode="movable", part_index=0)
    assert jp.key_label == "bB"
    # Round-trip generated text back to MusicXML without crashing!
    xml_rt = jianpu_to_musicxml(jp.to_text())
    assert b"<score-partwise" in xml_rt

    # Empty input must raise clear ValueError
    with pytest.raises(ValueError):
        jianpu_to_musicxml("1=C 4/4\n")

    # Negative part index rejected cleanly
    with pytest.raises(ValueError):
        musicxml_to_jianpu(xml_bytes, part_index=-1)

    # 2. 60-bar Jianpu score MUST paginate into >= 2 A4 PDF pages (not squashed onto 1!)
    bars_60 = "1=D 4/4\n" + "\n".join("| 1 2 3 4 | 5 6 7 1' | 2' 1' 7 6 | 5 4 3 2 |" for _ in range(15))
    xml_60 = jianpu_to_musicxml(bars_60)
    jp_60 = musicxml_to_jianpu(xml_60, mode="movable")
    pdf_out = tmp_path / "jianpu_60bars.pdf"
    jp_60.to_pdf(pdf_out)
    assert pdf_out.is_file() and pdf_out.stat().st_size > 3000
    doc = pymupdf.open(pdf_out)
    try:
        assert len(doc) >= 2, f"Expected >=2 A4 pages for 60 bars, got {len(doc)}"
    finally:
        doc.close()


def test_rust_core_bom_compound_meter_forward_tremolo_and_part_name(tmp_path: Path) -> None:
    assert RUST_EXE.is_file(), f"Missing Rust binary: {RUST_EXE}"
    # UTF-8 BOM + 3+2/8 compound meter + <forward> in bar 1 + fingered tremolo in bar 2 + out-of-range violin warning
    xml_bom = "\ufeff" + """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>3+2</beats><beat-type>8</beat-type></time></attributes>
      <forward><duration>2</duration><voice>1</voice></forward>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type>
        <notations><ornaments><tremolo type="start">3</tremolo></ornaments></notations></note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type>
        <notations><ornaments><tremolo type="stop">3</tremolo></ornaments></notations></note>
    </measure>
  </part>
</score-partwise>"""
    p = tmp_path / "rust_edge.musicxml"
    p.write_text(xml_bom, encoding="utf-8")
    proc = subprocess.run([str(RUST_EXE), "validate", str(p)], capture_output=True, text=True, encoding="utf-8", check=True)
    res = json.loads(proc.stdout)
    assert res["ok"] is True, f"Expected 0 errors (compound 3+2/8 + forward + tremolo): {res}"
    assert res["error_count"] == 0
    assert res["warning_count"] == 1
    assert res["issues"][0]["code"] == "VIOLIN_RANGE"
    assert res["issues"][0]["part_name"] == "Violin I"
    assert res["issues"][0]["measure"] == "2"


def test_round4_mxl_repair_malformed_meter_xpath_safety_jianpu_key_and_updater_fail_closed(tmp_path: Path) -> None:
    import io
    import zipfile
    from symscore.editor import delete_measure, get_measure_detail
    from symscore.jianpu_omr import _extract_header_meta
    from symscore.updater import download_release_installer
    from symscore.validator import repair_malformed_musicxml, validate_musicxml

    # 1. Compressed .mxl repair MUST extract ZIP before stripping XML control bytes
    bad_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>Violin</part-name></score-part></part-list>'
        b'<part id="P1"><measure number="1"><attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
        b'<note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>\x00</measure></part></score-partwise>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container><rootfiles><rootfile full-path="score.musicxml"/></rootfiles></container>',
        )
        zf.writestr("score.musicxml", bad_xml)
    repaired_bytes, repairs = repair_malformed_musicxml(buf.getvalue())
    assert b"<divisions>" in repaired_bytes
    assert any(".mxl" in r for r in repairs)

    # 2. Malformed <beat-type>0</beat-type> and invalid <octave>/? must not crash validate_musicxml
    bad_meter = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P'1"><part-name>Violin</part-name></score-part></part-list>
  <part id="P'1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>0</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>A</step><octave>bad</octave></pitch><duration>bad</duration><type>whole</type></note></measure>
    <measure number="2"><attributes><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    rep = validate_musicxml(bad_meter)
    assert any(i.code == "unparseable_time_signature" for i in rep.issues)

    # 3. editor.py XPath-safe part_id with single quote + Bar 1 attribute preservation when Bar 2 already has <attributes>
    det = get_measure_detail(bad_meter, "P'1", "2")
    assert det["part_id"] == "P'1"
    after_del = delete_measure(bad_meter, "P'1", "1")
    assert b"<divisions>1</divisions>" in after_del and b"<sign>F</sign>" in after_del

    # 4. Jianpu OCR header parser supports suffix accidentals (1=Bb, 1=F#) as well as prefix (1=bB, 1=#F)
    assert _extract_header_meta([([[0, 0], [10, 0], [10, 10], [0, 10]], "1=Bb 3/4", 0.99)]) == ("Bb", "3/4")
    assert _extract_header_meta([([[0, 0], [10, 0], [10, 10], [0, 10]], "1=F# 2/4", 0.99)]) == ("F#", "2/4")
    assert _extract_header_meta([([[0, 0], [10, 0], [10, 10], [0, 10]], "1=bE 4/4", 0.99)]) == ("Eb", "4/4")

    # 5. updater.py fails closed if sha256_url cannot be fetched (never silently skips digest check!)
    with pytest.raises(RuntimeError, match="SHA-256"):
        download_release_installer(
            "http://127.0.0.1:1/dummy.exe",
            tmp_path,
            "dummy.exe",
            sha256_url="http://127.0.0.1:1/dummy.exe.sha256",
        )


def test_anti_ad_and_anti_brand_leak_patches_present() -> None:
    """Guard against regression of MuseHub Holiday Sale / MuseSounds promo / upstream updater popups."""
    patcher = (REPO_ROOT / "native_studio" / "apply_fusion_patches.py").read_text(encoding="utf-8")
    for required_marker in (
        "never phone home to updates.musescore.org",
        "zero MuseHub promo / MuseSounds upsell",
        "permanently disable MuseHub commercial promotions",
        "never contact updates.musescore.org for MuseHub promo feeds",
        "Graceful Melody uses its own GitHub Releases updater",
        "ToursProvider::showTour",
        "BaseApplication::appTitle",
    ):
        assert required_marker in patcher, f"Missing anti-ad fusion patch guard: {required_marker}"
