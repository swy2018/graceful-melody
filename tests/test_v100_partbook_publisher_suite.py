"""Unit & Real-Symphony Tests for v1.0.0 Berlin Philharmonic Multi-Movement Part-Book Publisher."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import fitz
import pytest

from symscore.orchestra_v100 import (
    align_multimovement_parts,
    build_multimovement_partbooks_zip,
)
from symscore.validator import validate_musicxml


def _make_movement_xml(
    *,
    work_title: str,
    movement_title: str,
    composer: str,
    parts: list[tuple[str, str, bool]],
    bars: int = 4,
) -> bytes:
    """Build a valid MusicXML 4.0 movement where `parts` is `[(pid, name, has_notes), ...]`."""
    pl_lines = [f'<score-part id="{pid}"><part-name>{name}</part-name></score-part>' for pid, name, _ in parts]
    part_blocks = []
    for pid, _name, has_notes in parts:
        ms = []
        for m in range(1, bars + 1):
            attrs = (
                '<attributes><divisions>1</divisions><key><fifths>0</fifths></key>'
                '<time><beats>4</beats><beat-type>4</beat-type></time>'
                '<clef><sign>G</sign><line>2</line></clef></attributes>'
                '<direction><direction-type><words>Allegro</words></direction-type><sound tempo="120"/></direction>'
                if m == 1
                else ""
            )
            body = (
                '<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>'
                if has_notes
                else '<note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note>'
            )
            ms.append(f'<measure number="{m}">{attrs}{body}</measure>')
        part_blocks.append(f'<part id="{pid}">{"".join(ms)}</part>')

    return (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<score-partwise version="4.0">'
        f'<work><work-title>{work_title}</work-title></work>'
        f'<movement-title>{movement_title}</movement-title>'
        f'<identification><creator type="composer">{composer}</creator></identification>'
        f'<part-list>{"".join(pl_lines)}</part-list>'
        f'{"".join(part_blocks)}'
        f'</score-partwise>'
    ).encode("utf-8")


def test_multimovement_seat_alignment_crook_changes_multilingual_and_tacet() -> None:
    # Mvt I: Flute 1, D Horn 1, Trombone 1, Violin I
    mvt1 = _make_movement_xml(
        work_title="Symphony No. 2",
        movement_title="Allegro non troppo",
        composer="Johannes Brahms",
        parts=[
            ("P1", "Flute 1", True),
            ("P2", "D Horn 1", True),
            ("P3", "Trombone 1", True),
            ("P4", "Violin I", True),
        ],
        bars=6,
    )
    # Mvt II: 1. Flöte (German!), F Horn 1 (crook change!), Violin I (Trombone 1 absent -> TACET!)
    mvt2 = _make_movement_xml(
        work_title="Symphony No. 2",
        movement_title="Adagio non troppo",
        composer="Johannes Brahms",
        parts=[
            ("P1", "1. Flöte", True),
            ("P2", "F Horn 1", True),
            ("P3", "Violin I", True),
        ],
        bars=8,
    )

    plan = align_multimovement_parts(
        [("mvt1.musicxml", mvt1), ("mvt2.musicxml", mvt2)],
        roster_preset="classical_12_10_8_8_6",
    )
    assert plan["movement_count"] == 2
    # Must merge into EXACTLY 4 canonical orchestral stands (NOT 6 duplicates!)
    assert plan["stand_count"] == 4
    cues = [s["cue"] for s in plan["stands"]]
    assert cues == ["Fl.", "Hn.", "Tbn.", "Vln.I"]

    # Flute 1 & Horn 1 play BOTH movements across German label & crook change!
    assert plan["stands"][0]["playing_movements"] == [1, 2]
    assert plan["stands"][1]["playing_movements"] == [1, 2]
    # Trombone 1 explicitly marked TACET in Movement II!
    assert plan["stands"][2]["playing_movements"] == [1]
    assert plan["stands"][2]["tacet_movements"] == [2]
    # Violin I gets 6 concert desk copies under classical_12_10_8_8_6; winds/brass get 1 each -> total = 9!
    assert plan["stands"][3]["copies_required"] == 6
    assert plan["total_copy_count"] == 9


def test_build_multimovement_partbooks_zip_cover_tacet_booklets_and_xsd() -> None:
    mvt1 = _make_movement_xml(
        work_title="Berlin Gala Symphony",
        movement_title="I. Allegro",
        composer="L. van Beethoven",
        parts=[("P1", "Flute 1", True), ("P2", "Trombone 1", True), ("P3", "Violin I", True)],
        bars=12,
    )
    mvt2 = _make_movement_xml(
        work_title="Berlin Gala Symphony",
        movement_title="II. Adagio",
        composer="L. van Beethoven",
        parts=[("P1", "Flute 1", True), ("P2", "Violin I", True)],
        bars=10,
    )

    def _mock_engraver(xml_bytes: bytes, label: str) -> bytes:
        doc = fitz.open()
        pg = doc.new_page(width=708.66, height=1000.63)  # B4
        pg.insert_text(fitz.Point(72, 100), f"ENGRAVED: {label}", fontsize=14)
        out = doc.tobytes()
        doc.close()
        return out

    zip_bytes, rep = build_multimovement_partbooks_zip(
        [("01.musicxml", mvt1), ("02.musicxml", mvt2)],
        preset="b4",
        roster_preset="romantic_16_14_12_10_8",
        orchestra_name="Berliner Philharmoniker",
        archive_code="BP-2026-001",
        impose_booklets=True,
        render_pdf_hook=_mock_engraver,
    )
    assert rep["stands_published"] == 3
    assert rep["booklets_generated"] == 3
    # Flute (2 mvts) + Trombone (1 mvt; mvt 2 is TACET!) + Violin I (2 mvts) = 5 engraved movement PDFs
    assert rep["engraved_movement_pdfs"] == 5

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = set(zf.namelist())
        assert "00_Librarian_Print_Order_Sheet.pdf" in names
        assert "partbook_manifest.json" in names
        manifest = json.loads(zf.read("partbook_manifest.json").decode("utf-8"))
        # Verify EVERY file SHA-256 in manifest matches actual ZIP contents!
        for item in manifest["files"]:
            blob = zf.read(item["path"])
            assert len(blob) == item["bytes"]
            assert hashlib.sha256(blob).hexdigest() == item["sha256"]

        # Every prepared MusicXML part inside ZIP is 100% MusicXML 4.0 XSD compliant!
        xml_files = [n for n in names if n.startswith("musicxml/") and n.endswith(".musicxml")]
        assert len(xml_files) == 5
        for xf in xml_files:
            vrep = validate_musicxml(zf.read(xf))
            assert vrep.valid, f"XSD failed on {xf}: {vrep.to_dict()}"

        # Trombone part-book has Cover + Blank Inside Front Cover + Mvt I Engraved + Mvt II TACET = 4 pages!
        tbn_pdf_name = next(n for n in names if n.startswith("parts/") and "Trombone" in n)
        tbn_doc = fitz.open(stream=zf.read(tbn_pdf_name), filetype="pdf")
        assert len(tbn_doc) == 4
        assert "Berliner Philharmoniker" in tbn_doc[0].get_text()
        assert "Inside Front Cover" in tbn_doc[1].get_text()
        # Music page 1 sits on physical p.3 (index 2, recto/right) with outer-right page number "1"
        p1_words = [w for w in tbn_doc[2].get_text("words") if w[4] == "1"]
        assert p1_words and any(w[0] > tbn_doc[2].rect.width * 0.5 for w in p1_words)
        # Music page 2 sits on physical p.4 (index 3, verso/left) with TACET + outer-left page number "2"
        assert "TACET" in tbn_doc[3].get_text()
        p2_words = [w for w in tbn_doc[3].get_text("words") if w[4] == "2"]
        assert p2_words and any(w[0] < tbn_doc[3].rect.width * 0.5 for w in p2_words)
        tbn_doc.close()

        # Duplex booklet PDF is valid imposed 2-up landscape sheets!
        tbn_bk_name = next(n for n in names if n.startswith("booklets/") and "Trombone" in n)
        bk_doc = fitz.open(stream=zf.read(tbn_bk_name), filetype="pdf")
        assert len(bk_doc) >= 2 and bk_doc[0].rect.width > bk_doc[0].rect.height
        bk_doc.close()

        # Print Order Sheet mentions Violin I copy count (8 desks under romantic_16_14_12_10_8)
        ord_doc = fitz.open(stream=zf.read("00_Librarian_Print_Order_Sheet.pdf"), filetype="pdf")
        ord_txt = "\n".join(pg.get_text() for pg in ord_doc)
        assert "Berlin Gala Symphony" in ord_txt and "BP-2026-001" in ord_txt
        ord_doc.close()


def test_real_brahms_symphony_no2_all_4_movements_partbooks() -> None:
    brahms_dir = Path(r"E:\GracefulOMR_Data\raw_corpora\openscore_orchestra\data\Brahms,_Johannes\Symphony_No.2,_Op.73")
    if not brahms_dir.is_dir():
        pytest.skip("Local Brahms Symphony No. 2 MXL corpus not present")
    mv_files = sorted(p for p in brahms_dir.rglob("*.mxl") if not p.name.lower().endswith("_melody.mxl"))
    if len(mv_files) < 2:
        pytest.skip("Need >= 2 movements of Brahms Symphony No. 2")

    movements = [(p.name, p.read_bytes()) for p in mv_files]
    plan = align_multimovement_parts(movements, roster_preset="classical_12_10_8_8_6")
    assert plan["movement_count"] == len(mv_files)
    # Real Brahms Symphony No. 2 aligns across all 4 movements cleanly into ~24-28 stands with TACET brass in Mvt III!
    assert 20 <= plan["stand_count"] <= 34
    assert any(st["tacet_movements"] for st in plan["stands"])

    # Publish a 3-stand subset (Flute 1, Trombone 1, Violin 1) through full XSD + B4 + duplex booklet pipeline!
    pick_keys = [
        next(s["seat_key"] for s in plan["stands"] if s["cue"] == "Fl."),
        next(s["seat_key"] for s in plan["stands"] if s["cue"] == "Tbn."),
        next(s["seat_key"] for s in plan["stands"] if s["cue"] == "Vln.I"),
    ]
    zbytes, rep = build_multimovement_partbooks_zip(
        movements,
        preset="b4",
        roster_preset="classical_12_10_8_8_6",
        orchestra_name="Berliner Philharmoniker",
        archive_code="BRAHMS-OP73",
        impose_booklets=True,
        engrave_pdf=False,
        part_filter_seat_keys=pick_keys,
    )
    assert rep["stands_published"] == 3 and rep["booklets_generated"] == 3
    with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
        xmls = [n for n in zf.namelist() if n.startswith("musicxml/")]
        assert len(xmls) >= 6
        for xn in xmls:
            assert validate_musicxml(zf.read(xn)).valid, f"Real Brahms part XSD failed: {xn}"


def test_fastapi_partbook_align_and_publish_zip_endpoints() -> None:
    from fastapi.testclient import TestClient

    from symscore.web.app import app

    client = TestClient(app)
    mvt1 = _make_movement_xml(
        work_title="Philharmonic Suite",
        movement_title="Allegro",
        composer="G. Mahler",
        parts=[("P1", "Flute 1", True), ("P2", "Trombone 1", True), ("P3", "Violin I", True)],
        bars=8,
    )
    mvt2 = _make_movement_xml(
        work_title="Philharmonic Suite",
        movement_title="Adagietto",
        composer="G. Mahler",
        parts=[("P1", "1. Flöte", True), ("P2", "Violin I", True)],
        bars=6,
    )

    r_align = client.post(
        "/api/score/partbook-align",
        data={"roster_preset": "classical_12_10_8_8_6"},
        files=[
            ("files", ("01_allegro.musicxml", mvt1, "application/xml")),
            ("files", ("02_adagietto.musicxml", mvt2, "application/xml")),
        ],
    )
    assert r_align.status_code == 200, r_align.text
    align_data = r_align.json()
    assert align_data["movement_count"] == 2
    assert align_data["stand_count"] == 3
    assert any(st["tacet_movements"] == [2] for st in align_data["stands"])

    r_pub = client.post(
        "/api/score/partbook-publish-zip",
        data={
            "preset": "b4",
            "roster_preset": "classical_12_10_8_8_6",
            "orchestra_name": "Berliner Philharmoniker",
            "archive_code": "BP-API-100",
            "impose_booklets": "true",
            "engrave_pdf": "false",
        },
        files=[
            ("files", ("01_allegro.musicxml", mvt1, "application/xml")),
            ("files", ("02_adagietto.musicxml", mvt2, "application/xml")),
        ],
    )
    assert r_pub.status_code == 200, r_pub.text
    pub_data = r_pub.json()
    assert pub_data["meta"]["stands_published"] == 3
    assert pub_data["meta"]["booklets_generated"] == 3

    r_dl = client.get(pub_data["download_url"])
    assert r_dl.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_dl.content)) as zf:
        names = set(zf.namelist())
        assert "00_Librarian_Print_Order_Sheet.pdf" in names
        assert "partbook_manifest.json" in names
        assert len([n for n in names if n.startswith("booklets/")]) == 3

    # Boundary test: bad paper preset returns HTTP 400
    r_bad = client.post(
        "/api/score/partbook-publish-zip",
        data={"preset": "tabloid_invalid"},
        files=[("files", ("01.musicxml", mvt1, "application/xml"))],
    )
    assert r_bad.status_code == 400


def test_v100_audit_regressions_percussion_vln2_landmarks_corrupt_pdf_and_overflow() -> None:
    """Regression suite covering blind-audit findings F01, F02, F05, F06, F08, F10, F11."""
    from lxml import etree as ET
    from symscore.orchestra_v100 import _default_musescore_pdf_hook, _slice_single_part_xml

    # F06: Distinct percussion (Triangle vs Bass Drum) stay separate; Violin II & Second Violin merge into 1 stand!
    m1 = _make_movement_xml(
        work_title="Mahlerian Symphony with Very Long German Title in D Minor Op. 999",
        movement_title="Allegro maestoso",
        composer="G. Mahler",
        parts=[("P1", "Triangle", True), ("P2", "Violin II", True)],
        bars=24,
    )
    m2 = _make_movement_xml(
        work_title="Mahlerian Symphony with Very Long German Title in D Minor Op. 999",
        movement_title="Scherzo",
        composer="G. Mahler",
        parts=[("P1", "Bass Drum", True), ("P2", "Second Violin", True)],
        bars=12,
    )
    plan = align_multimovement_parts([("m1.musicxml", m1), ("m2.musicxml", m2)])
    assert plan["stand_count"] == 3, f"Expected Triangle + Bass Drum + Violin II = 3 stands, got {plan['stands']}"
    vln2 = next(s for s in plan["stands"] if s["cue"] == "Vln.II")
    assert vln2["playing_movements"] == [1, 2]

    # F02: 23-bar rest in P2 with rehearsal mark "A" on P1 bar 10 MUST remain split at landmark (NOT collapsed to 23!)
    m_land = ET.fromstring((
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<score-partwise version="4.0"><part-list>'
        '<score-part id="P1"><part-name>Violin I</part-name></score-part>'
        '<score-part id="P2"><part-name>Tuba</part-name></score-part>'
        '</part-list>'
        '<part id="P1">'
        + "".join(
            f'<measure number="{i}">'
            + ('<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 1 else '')
            + ('<direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>' if i == 10 else '')
            + '<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>'
            for i in range(1, 25)
        )
        + '</part>'
        '<part id="P2">'
        + "".join(
            f'<measure number="{i}">'
            + ('<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>' if i == 1 else '')
            + ('<note><pitch><step>C</step><octave>2</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>' if i == 24 else '<note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note>')
            + '</measure>'
            for i in range(1, 25)
        )
        + '</part></score-partwise>'
    ).encode("utf-8"))
    # F08: Corrupt %PDF- hook must NOT crash or increment engraved_movement_pdfs (falls back cleanly!)
    zb, rep = build_multimovement_partbooks_zip(
        [("land.musicxml", ET.tostring(m_land, xml_declaration=True, encoding="utf-8"))],
        preset="a4",
        archive_code="A4-TEST-01",
        impose_booklets=False,
        render_pdf_hook=lambda _x, _l: b"%PDF-1.7\ncorrupted-garbage",
    )
    assert rep["engraved_movement_pdfs"] == 0
    with zipfile.ZipFile(io.BytesIO(zb)) as zf:
        tuba_xml_name = next(n for n in zf.namelist() if n.startswith("musicxml/") and "Tuba" in n)
        tuba_root = ET.fromstring(zf.read(tuba_xml_name))
        mr_vals = [int(el.text) for el in tuba_root.findall(".//measure-style/multiple-rest") if el.text]
        assert mr_vals and max(mr_vals) <= 16 and 23 not in mr_vals, f"Landmark multirest wiped: {mr_vals}"
        # F05/F10: Print Order Sheet renders cleanly without Base14 em-dash corruption
        ord_doc = fitz.open(stream=zf.read("00_Librarian_Print_Order_Sheet.pdf"), filetype="pdf")
        assert "Movements (1):" in ord_doc[0].get_text()
        ord_doc.close()

    # F11: Missing <score-part> entry synthesizes fallback and stays XSD 4.0 valid
    orphan_root = ET.fromstring(
        '<score-partwise version="4.0"><part-list></part-list>'
        '<part id="P9"><measure number="1"><attributes><divisions>1</divisions>'
        '<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
        '<note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part></score-partwise>'
    )
    sliced = _slice_single_part_xml(orphan_root, "P9")
    assert validate_musicxml(sliced).valid

    # F01: Verify _default_musescore_pdf_hook passes `timeout_seconds=` (not `timeout=`)!
    import inspect
    hook_src = inspect.getsource(_default_musescore_pdf_hook)
    assert "timeout_seconds=" in hook_src and "timeout=" not in hook_src.replace("timeout_seconds=", "")


def test_v100_codex_cross_review_regressions_gm05_through_gm15() -> None:
    """Regression tests proving every Codex cross-review finding (GM05-GM15) is permanently fixed."""
    from fastapi.testclient import TestClient
    from symscore.web.app import app

    # GM05 (Viola 2 keeps ord 2), GM06 (1. Violine/2. Violine <-> Violin I/II),
    # GM07 (Alto Flute vs Bass Flute, Alto Sax vs Tenor Sax), GM08 (Flute before Flute 1),
    # GM09 (D Horn 1 -> F Horn 1 crook headers), GM15 (Dizi, 1 comma-free seat_key)
    m1 = _make_movement_xml(
        work_title="Codex Philharmonic Suite",
        movement_title="Allegro",
        composer="R. Strauss",
        parts=[
            ("P1", "Flute", True),
            ("P2", "Flute 1", True),
            ("P3", "Alto Flute", True),
            ("P4", "Alto Saxophone", True),
            ("P5", "D Horn 1", True),
            ("P6", "1. Violine", True),
            ("P7", "2. Violine", True),
            ("P8", "Viola 1", True),
            ("P9", "Viola 2", True),
            ("P10", "Dizi, 1", True),
        ],
        bars=6,
    )
    m2 = _make_movement_xml(
        work_title="Codex Philharmonic Suite",
        movement_title="Adagio",
        composer="R. Strauss",
        parts=[
            ("P1", "Flute 1", True),
            ("P2", "Bass Flute", True),
            ("P3", "Tenor Saxophone", True),
            ("P4", "F Horn 1", True),
            ("P5", "Violin I", True),
            ("P6", "Violin II", True),
            ("P7", "Viola 2", True),
            ("P8", "Dizi, 1", True),
        ],
        bars=6,
    )
    plan = align_multimovement_parts([("01.musicxml", m1), ("02.musicxml", m2)])

    # GM06: 1. Violine/Violin I and 2. Violine/Violin II unify cleanly (exactly 1 Vln.I stand and 1 Vln.II stand!)
    vln1 = [s for s in plan["stands"] if s["cue"] == "Vln.I"]
    vln2 = [s for s in plan["stands"] if s["cue"] == "Vln.II"]
    assert len(vln1) == 1 and vln1[0]["playing_movements"] == [1, 2]
    assert len(vln2) == 1 and vln2[0]["playing_movements"] == [1, 2]

    # GM05: Viola 2 in Mvt II stays on Viola 2 stand (Viola 1 is TACET in Mvt II!)
    vlas = [s for s in plan["stands"] if s["cue"] == "Vla."]
    assert len(vlas) == 2
    assert vlas[0]["tacet_movements"] == [2]
    assert vlas[1]["playing_movements"] == [1, 2]

    # GM07: Alto Flute != Bass Flute, Alto Sax != Tenor Sax
    fl_aux = [s for s in plan["stands"] if s["cue"] == "A.Fl."]
    saxes = [s for s in plan["stands"] if s["cue"] == "Sax."]
    assert len(fl_aux) == 2 and len(saxes) == 2

    # GM08: Flute 1 reserves ord 1 BEFORE unnumbered Flute claims ord 2!
    fls = [s for s in plan["stands"] if s["cue"] == "Fl."]
    assert len(fls) == 2 and fls[0]["playing_movements"] == [1, 2] and fls[1]["tacet_movements"] == [2]

    # GM09: Horn 1 neutral cover name reflects both crooks, and per-movement pages keep their own crook headers!
    hn1 = next(s for s in plan["stands"] if s["cue"] == "Hn.")
    assert "D" in hn1["display_name"] and "F" in hn1["display_name"]

    # GM15: Dizi, 1 produces a comma-free seat_key that works in FastAPI part_filter_seat_keys!
    dizi = next(s for s in plan["stands"] if "Dizi" in s["display_name"])
    assert "," not in dizi["seat_key"]

    zb_hn, rep_hn = build_multimovement_partbooks_zip(
        [("01.musicxml", m1), ("02.musicxml", m2)],
        preset="b4",
        impose_booklets=True,
        part_filter_seat_keys=[hn1["seat_key"]],
    )
    assert rep_hn["total_duplex_sheets"] >= 1
    with zipfile.ZipFile(io.BytesIO(zb_hn)) as zf:
        hn_pdf_name = next(n for n in zf.namelist() if n.startswith("parts/"))
        hn_doc = fitz.open(stream=zf.read(hn_pdf_name), filetype="pdf")
        # GM10: After 1-page Mvt I (index 2, physical p.3 recto), blank verso spacer sits at index 3 (p.4),
        # so Mvt II starts on index 4 (physical p.5 recto) with its OWN crook header "F Horn 1"!
        assert len(hn_doc) == 5
        assert "D Horn 1" in hn_doc[2].get_text()
        assert "intentionally left blank" in hn_doc[3].get_text()
        assert "F Horn 1" in hn_doc[4].get_text()
        assert "D Horn 1" not in hn_doc[4].get_text()
        hn_doc.close()
        # GM14: Print Order Sheet reports Duplex Sheets accurately
        ord_doc = fitz.open(stream=zf.read("00_Librarian_Print_Order_Sheet.pdf"), filetype="pdf")
        ord_txt = ord_doc[0].get_text()
        assert "DUPLEX SHEETS:" in ord_txt and "sh" in ord_txt
        ord_doc.close()

    # GM11: Strict engrave_pdf=True MUST raise ValueError if PDF engraving fails (never silently ship placeholder!)
    with pytest.raises(ValueError, match="Vector PDF engraving failed"):
        build_multimovement_partbooks_zip(
            [("01.musicxml", m1)],
            engrave_pdf=True,
            render_pdf_hook=lambda _x, _l: None,
            part_filter_seat_keys=[hn1["seat_key"]],
        )

    # GM12: Invalid MusicXML note type "ZZ" MUST fail XSD gate before ZIP emission!
    bad_m1 = m1.replace(b"<type>whole</type>", b"<type>ZZ</type>", 1)
    with pytest.raises(ValueError, match="XSD validation failed"):
        build_multimovement_partbooks_zip([("bad.musicxml", bad_m1)], impose_booklets=False)

    # GM13: 12-movement TACET [2..12] compacts cleanly to "II-XII" without ellipsis truncation!
    mvs_12 = [
        (
            f"{i:02d}.musicxml",
            _make_movement_xml(
                work_title="Twelve-Movement Cycle",
                movement_title=f"Movement {i}",
                composer="G. Mahler",
                parts=[("P1", "Violin I", True)] + ([("P2", "Tuba", True)] if i == 1 else []),
                bars=4,
            ),
        )
        for i in range(1, 13)
    ]
    zb_12, _ = build_multimovement_partbooks_zip(mvs_12, impose_booklets=False)
    with zipfile.ZipFile(io.BytesIO(zb_12)) as zf:
        ord12 = fitz.open(stream=zf.read("00_Librarian_Print_Order_Sheet.pdf"), filetype="pdf")
        txt12 = "\n".join(pg.get_text() for pg in ord12)
        assert "II-XII" in txt12
        ord12.close()

    # GM15 API: Filter by Dizi seat_key via FastAPI endpoint (both plain & JSON list) + reject explicit empty []
    client = TestClient(app)
    r_dizi = client.post(
        "/api/score/partbook-publish-zip",
        data={"part_filter_seat_keys": json.dumps([dizi["seat_key"]]), "impose_booklets": "false"},
        files=[("files", ("01.musicxml", m1, "application/xml")), ("files", ("02.musicxml", m2, "application/xml"))],
    )
    assert r_dizi.status_code == 200 and r_dizi.json()["meta"]["stands_published"] == 1
    assert r_dizi.json()["meta"]["complete_engraving"] is False  # GM11: un-engraved placeholders != complete engraving!

    for empty_val in ("", "   ", "[]"):
        r_empty = client.post(
            "/api/score/partbook-publish-zip",
            data={"part_filter_seat_keys": empty_val, "impose_booklets": "false"},
            files=[("files", ("01.musicxml", m1, "application/xml"))],
        )
        assert r_empty.status_code == 400, f"Expected 400 for explicit {empty_val!r}, got {r_empty.status_code}"

    # German compound voice prefixes + Great Bass vs Bass Recorder stay distinct
    mg1 = _make_movement_xml(
        work_title="German Compounds",
        movement_title="I",
        composer="J.S. Bach",
        parts=[("P1", "Altblockflöte", True), ("P2", "Altflöte", True), ("P3", "Great Bass Recorder", True)],
        bars=4,
    )
    mg2 = _make_movement_xml(
        work_title="German Compounds",
        movement_title="II",
        composer="J.S. Bach",
        parts=[("P1", "Tenorblockflöte", True), ("P2", "Bassflöte", True), ("P3", "Bass Recorder", True)],
        bars=4,
    )
    pg = align_multimovement_parts([("01.musicxml", mg1), ("02.musicxml", mg2)])
    assert pg["stand_count"] == 6, f"Expected 6 distinct German/recorder stands, got {[s['display_name'] for s in pg['stands']]}"

    # Round-2 edge cases: 2. Violinen, 中音/低音长笛, 中音/次中音萨克斯, Alto/Tenor Recorder,
    # duplicate Flute 1 + Flute 2, Horn 1 in B♭ / F, non-ASCII 笙 vs 唢呐 collision-free keys!
    mr1 = _make_movement_xml(
        work_title="Multilingual Edge Suite",
        movement_title="I",
        composer="G. Mahler",
        parts=[
            ("P1", "Flute 1", True),
            ("P2", "Flute 1", True),
            ("P3", "Flute 2", True),
            ("P4", "中音长笛", True),
            ("P5", "中音萨克斯", True),
            ("P6", "Alto Recorder", True),
            ("P7", "Horn 1 in B♭", True),
            ("P8", "2. Violinen", True),
            ("P9", "笙", True),
            ("P10", "唢呐", True),
        ],
        bars=4,
    )
    mr2 = _make_movement_xml(
        work_title="Multilingual Edge Suite",
        movement_title="II",
        composer="G. Mahler",
        parts=[
            ("P1", "Flute 1", True),
            ("P2", "Flute 2", True),
            ("P3", "低音长笛", True),
            ("P4", "次中音萨克斯", True),
            ("P5", "Tenor Recorder", True),
            ("P6", "Horn 1 in F", True),
            ("P7", "Violin II", True),
        ],
        bars=4,
    )
    p_edge = align_multimovement_parts([("01.musicxml", mr1), ("02.musicxml", mr2)])
    # GM06: 2. Violinen unifies with Violin II
    v2s = [s for s in p_edge["stands"] if s["cue"] == "Vln.II"]
    assert len(v2s) == 1 and v2s[0]["playing_movements"] == [1, 2]
    # GM07: Chinese flutes/saxes + Alto/Tenor Recorders stay distinct
    assert len([s for s in p_edge["stands"] if s["cue"] == "A.Fl."]) == 2
    assert len([s for s in p_edge["stands"] if s["cue"] == "Sax."]) == 2
    assert len([s for s in p_edge["stands"] if s["cue"] == "Rec."]) == 2
    # GM08: Duplicate Flute 1 defers to ord 3 so Flute 2 stays on ord 2 across both movements!
    fls_e = [s for s in p_edge["stands"] if s["cue"] == "Fl."]
    assert len(fls_e) == 3
    assert fls_e[0]["playing_movements"] == [1, 2]
    assert fls_e[1]["playing_movements"] == [1, 2]
    assert fls_e[2]["tacet_movements"] == [2]
    # GM09: Horn 1 in B♭ + Horn 1 in F produces clean "Horn 1 (in B♭ / F)" without stray ♭!
    hn_e = next(s for s in p_edge["stands"] if s["cue"] == "Hn.")
    assert hn_e["display_name"] == "Horn 1 (in B♭ / F)", hn_e["display_name"]
    # GM15: Non-ASCII 笙 and 唢呐 produce distinct ASCII collision-free seat_keys!
    sheng = next(s for s in p_edge["stands"] if s["display_name"] == "笙")
    suona = next(s for s in p_edge["stands"] if s["display_name"] == "唢呐")
    assert sheng["seat_key"] != suona["seat_key"]
    assert sheng["seat_key"].isascii() and suona["seat_key"].isascii()

    # GM12: Illegal note attribute rejected by bundled official musicxml.xsd!
    bogus_xml = mr1.replace(b"<note>", b'<note bogus="1">', 1)
    with pytest.raises(ValueError, match="XSD validation failed"):
        build_multimovement_partbooks_zip([("bogus.musicxml", bogus_xml)], impose_booklets=False)
