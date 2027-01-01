"""Real non-trivial tests for v0.4.0 P0 commercial backend features:
- Tolerant MusicXML repair (control bytes, missing divisions, dangling slurs/ties, bad duration)
- Orchestral part split page-turn rest optimization (<print new-page="yes"/>)
- Polyphonic Jianpu SVG & A4 vector PDF export
- Personal custom handwritten symbol dictionary CRUD & MusicXML application
- FastAPI /api/repair-xml, /api/symbols CRUD, /api/jianpu/from-musicxml pdf_url
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fastapi.testclient import TestClient

from symscore.jianpu import musicxml_to_jianpu
from symscore.ops import split_score
from symscore.symbol_dict import SymbolDictionary
from symscore.validator import parse_musicxml, repair_malformed_musicxml, validate_musicxml
from symscore.web.app import app

DIRTY_MUSICXML = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<score-partwise version="4.0">\x07\x0b'
    b'<part id="P1">'
    b'<measure number="1">'
    b'<attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
    b'<note><pitch><step>C</step><octave>4</octave></pitch><duration>0</duration><voice>1</voice><type>quarter</type>'
    b'<notations><slur type="start" number="1"/><tied type="start" number="1"/></notations></note>'
    b'<note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type></note>'
    b'<note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type></note>'
    b'<note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type></note>'
    b'</measure>'
    b'</part></score-partwise>'
)


def _make_long_part_musicxml(total_bars: int = 56, rest_bars: set[int] | None = None) -> bytes:
    rest_bars = rest_bars or {34, 35, 36, 37}
    bars = []
    for i in range(1, total_bars + 1):
        attr = "<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>" if i == 1 else ""
        if i in rest_bars:
            body = "<note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note>"
        else:
            body = (
                "<note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>"
                "<note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>"
            )
        bars.append(f'<measure number="{i}">{attr}{body}</measure>')
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>'
        f'<part id="P1">{"".join(bars)}</part></score-partwise>'
    ).encode("utf-8")


def test_repair_malformed_musicxml_fixes_real_defects():
    fixed, repairs = repair_malformed_musicxml(DIRTY_MUSICXML)
    assert any("control byte" in r for r in repairs)
    assert any("divisions" in r for r in repairs)
    assert any("dangling" in r.lower() for r in repairs)
    assert any("duration" in r.lower() for r in repairs)

    root = parse_musicxml(fixed)
    assert root.find("./part-list/score-part[@id='P1']") is not None
    assert root.find("./part/measure/attributes/divisions").text == "4"
    assert len(root.findall(".//notations/slur")) == 0
    assert len(root.findall(".//notations/tied")) == 0
    first_dur = int(root.find("./part/measure/note/duration").text)
    assert first_dur > 0


def test_repair_respects_divisions_dots_tuplets_and_missing_rest_duration():
    xml = b"""<score-partwise><part id="P1">
    <measure number="1"><attributes><divisions>12</divisions>
      <time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><rest/><duration>0</duration><type>quarter</type><dot/></note>
      <note><rest/><voice>1</voice><type>eighth</type></note>
      <note><rest/><duration>bad</duration><type>half</type></note>
    </measure>
    <measure number="2"><attributes><divisions>6</divisions></attributes>
      <note><rest measure="yes"/><type>whole</type></note>
    </measure>
    <measure number="3"><attributes><time><beats>1</beats><beat-type>4</beat-type></time></attributes>
    """ + b"""<note><rest/><duration/><type>eighth</type>
      <time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>
    </note>""" * 3 + b"""</measure></part></score-partwise>"""
    fixed, repairs = repair_malformed_musicxml(xml)
    root = parse_musicxml(fixed)
    assert root.xpath("//note/duration/text()") == ["18", "6", "24", "24", "2", "2", "2"]
    assert [x.tag for x in root.findall(".//note")[1]] == ["rest", "duration", "voice", "type"]
    assert any("duration" in item for item in repairs)
    assert not validate_musicxml(fixed).issues
    assert parse_musicxml(repair_malformed_musicxml(DIRTY_MUSICXML)[0]).findtext(".//duration") == "4"


def test_repair_preserves_utf16_text_and_distinguishes_chord_tie_starts():
    text = """<?xml version="1.0" encoding="UTF-16"?>
    <score-partwise><work><work-title>弦乐 • Étude</work-title></work><part id="P1">
    <measure number="1"><attributes><divisions>1</divisions></attributes>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type>
    <notations><tied type="start"/></notations></note>
    <note><chord/><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><type>whole</type>
    <notations><tied type="start"/></notations></note>
    </measure><measure number="2">
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type>
    <notations><tied type="stop"/></notations></note></measure></part></score-partwise>"""
    for source in [text.replace('UTF-16', 'UTF-8').encode(), text.encode("utf-16")]:
        fixed = parse_musicxml(repair_malformed_musicxml(source)[0])
        assert fixed.findtext("work/work-title") == "弦乐 • Étude"
        assert fixed.xpath("//note[notations/tied]/pitch/step/text()") == ["C", "C"]


def test_repair_cannot_register_anonymous_part_as_an_existing_one():
    raw = b"""<score-partwise><part><measure number="1"><note><rest/><duration>1</duration></note></measure></part>
      <part id="P1"><measure number="1"><note><rest/><duration>1</duration></note></measure></part>
    </score-partwise>"""
    root = parse_musicxml(repair_malformed_musicxml(raw)[0])
    ids = root.xpath("part/@id")
    assert len(ids) == len(set(ids)) == 2 and ids[1] == "P1"
    assert set(root.xpath("part-list/score-part/@id")) == set(ids)


def test_inspect_does_not_silently_open_a_truncated_score():
    client = TestClient(app)
    xml = _make_long_part_musicxml(5)
    cutoff = xml[:xml.index(b'<measure number="4">')]
    files = {"file": ("cut.musicxml", cutoff, "application/xml")}
    inspected = client.post("/api/inspect", files=files)
    assert inspected.status_code == 400
    repaired = client.post("/api/repair-xml", files=files)
    assert repaired.status_code == 200
    result = repaired.json()
    assert result["recovered_partial"] is True and result["validation"]["parts"][0]["measure_count"] == 3
    assert any("recover" in item.lower() for item in result["repairs"])
    assert client.post("/api/repair-xml", files={"file": ("empty.musicxml",b"<score-partwise/>")}).status_code == 400


def test_split_score_inserts_page_turn_after_rest_window(tmp_path: Path):
    xml = _make_long_part_musicxml(56, rest_bars={34, 35, 36, 37})
    res = split_score(xml, tmp_path / "parts", add_multimeasure_rests=True, optimize_page_turns=True)
    assert len(res) == 1
    assert res[0].page_turn_breaks >= 1
    root = parse_musicxml(res[0].output_path)
    breaks = [m.get("number") for m in root.findall("./part/measure") if m.find("./print[@new-page='yes']") is not None]
    assert len(breaks) >= 1
    # Page break must land immediately after a rest bar (35..38) rather than mid-playing passage
    assert int(breaks[0]) in (35, 36, 37, 38)


def test_jianpu_polyphonic_svg_and_a4_pdf_export(tmp_path: Path):
    chord_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<score-partwise version="4.0">'
        '<work><work-title>Double Stop Test</work-title></work>'
        '<part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>'
        '<part id="P1"><measure number="1">'
        '<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
        '<note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>'
        '<note><chord/><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>'
        '<note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>'
        '</measure></part></score-partwise>'
    ).encode("utf-8")
    jp = musicxml_to_jianpu(chord_xml, mode="movable")
    svg = jp.to_svg()
    assert "<svg" in svg
    assert "Double Stop Test" in svg
    pdf_path = tmp_path / "jianpu_test.pdf"
    jp.to_pdf(pdf_path)
    assert pdf_path.is_file()
    raw_pdf = pdf_path.read_bytes()
    assert raw_pdf.startswith(b"%PDF-")
    assert len(raw_pdf) > 2000


def test_custom_symbol_dict_crud_and_apply_to_musicxml(tmp_path: Path):
    sd = SymbolDictionary(base_dir=tmp_path)
    rec = sd.add_entry(raw_label="mit D.", canonical="con sord.", zh_meaning="加弱音器(德语缩写)", origin_style="German")
    assert rec["id"]
    assert len(sd.list_entries()) == 1

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>'
        '<part id="P1"><measure number="1">'
        '<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
        '<direction><direction-type><words>mit D.</words></direction-type></direction>'
        '<note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>'
        '</measure></part></score-partwise>'
    ).encode("utf-8")
    out_xml, count = sd.apply_to_musicxml(xml)
    assert count == 1
    assert b"con sord." in out_xml
    assert sd.delete_entry(rec["id"]) is True
    assert len(sd.list_entries()) == 0


def test_api_repair_xml_and_jianpu_pdf_and_symbols():
    client = TestClient(app)
    r_rep = client.post("/api/repair-xml", files={"file": ("dirty.musicxml", DIRTY_MUSICXML, "application/xml")})
    assert r_rep.status_code == 200, r_rep.text
    j_rep = r_rep.json()
    assert len(j_rep["repairs"]) >= 3

    clean_xml = _make_long_part_musicxml(4, rest_bars=set())
    r_jp = client.post("/api/jianpu/from-musicxml", files={"file": ("t.musicxml", clean_xml, "application/xml")}, data={"mode": "movable"})
    assert r_jp.status_code == 200, r_jp.text
    jp_data = r_jp.json()
    assert jp_data.get("pdf_url"), f"Expected pdf_url in response: {jp_data.keys()}"
    r_pdf = client.get(jp_data["pdf_url"])
    assert r_pdf.status_code == 200 and r_pdf.content.startswith(b"%PDF-")

    r_add = client.post("/api/symbols", json={"raw_label": "sp.test", "canonical": "sul pont.", "zh_meaning": "近琴马测试"})
    assert r_add.status_code == 200
    eid = r_add.json()["id"]
    r_list = client.get("/api/symbols?q=sp.test")
    assert r_list.status_code == 200 and any(e["id"] == eid for e in r_list.json()["entries"])
    r_del = client.delete(f"/api/symbols/{eid}")
    assert r_del.status_code == 200 and r_del.json()["deleted"] is True


def test_handwritten_abc_sanitizer_handles_glued_meter_and_repeat_loops():
    from symscore.handwritten_omr import _abc_to_musicxml_bytes

    dirty_abc = (
        '%%rokot-abc 0.1\n'
        'X:1\n'
        'M:C| "^arco"!p!A d\' g =e c\' | a f\'3/2 e\'/2 |\n'
        'L:1/84\n'
        'K:F\n'
        '"[EG,] G E2 | z3 z2 | z3 z2 | z3 z2 | z3 z2 | z3 z2 | z3 z2 |\n'
        'A2 B/60 c9/60 d2 |\n'
    )
    xml = _abc_to_musicxml_bytes(dirty_abc, title="Sixiangqu Guard", part_name="Violin Solo")
    root = parse_musicxml(xml)
    notes = root.findall(".//note/pitch")
    measures = root.findall(".//measure")
    assert len(notes) >= 8, f"Expected >=8 parsed notes, got {len(notes)}"
    assert len(measures) <= 10, f"Repetition loop not truncated: got {len(measures)} measures"


def test_repair_malformed_musicxml_prunes_orphan_score_part_and_infers_divisions():
    broken = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<score-partwise version="4.0">'
        b'<part-list>'
        b'<score-part id="P1"><part-name>Violin I</part-name></score-part>'
        b'<score-part id="P_GHOST"><part-name>Ghost</part-name></score-part>'
        b'</part-list>'
        b'<part id="P1"><measure number="1">'
        b'<attributes><!--bad-->24<time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
        b'<note><pitch><step>C</step><octave>5</octave></pitch><duration>24</duration><voice>1</voice><type>quarter</type></note>'
        b'<note><pitch><step>D</step><octave>5</octave></pitch><duration>24</duration><voice>1</voice><type>quarter</type></note>'
        b'<note><pitch><step>E</step><octave>5</octave></pitch><duration>48</duration><voice>1</voice><type>half</type></note>'
        b'</measure></part></score-partwise>'
    )
    fixed, repairs = repair_malformed_musicxml(broken)
    root = parse_musicxml(fixed)
    assert root.find("./part-list/score-part[@id='P_GHOST']") is None
    assert root.find("./part/measure/attributes/divisions").text == "24"
    rep = validate_musicxml(fixed)
    assert rep.error_count == 0


def test_detect_individual_staves_unicode_chinese_path(tmp_path: Path):
    from PIL import Image, ImageDraw
    from symscore.pdf_prep import detect_individual_staves

    zh_dir = tmp_path / "维瓦尔第RV157总谱_测试"
    zh_dir.mkdir(parents=True, exist_ok=True)
    img_p = zh_dir / "马思聪_思乡曲.png"
    im = Image.new("L", (1200, 600), 255)
    dr = ImageDraw.Draw(im)
    for y0 in (120, 360):
        for k in range(5):
            y = y0 + k * 14
            dr.line([(80, y), (1120, y)], fill=20, width=2)
    im.save(img_p)
    staves = detect_individual_staves(img_p)
    assert len(staves) == 2


def test_api_split_and_merge_accept_native_mscz():
    from symscore.musescore import find_musescore

    demo_mscz = Path(__file__).resolve().parents[1] / "assets" / "demo_canon.mscz"
    if not demo_mscz.is_file():
        pytest.skip("Missing local fixture: demo_mscz")
    if find_musescore() is None:
        pytest.skip("MuseScore 4 executable not installed in backend-only CI")
    client = TestClient(app)
    raw = demo_mscz.read_bytes()
    r_sp = client.post("/api/split", files={"file": ("demo_canon.mscz", raw, "application/octet-stream")})
    assert r_sp.status_code == 200, r_sp.text
    assert len(r_sp.json()["parts"]) >= 1

    r_mg = client.post(
        "/api/merge",
        files=[
            ("files", ("part1.mscz", raw, "application/octet-stream")),
            ("files", ("part2.mscz", raw, "application/octet-stream")),
        ],
        data={"title": "MSCZ Merge Test"},
    )
    assert r_mg.status_code == 200, r_mg.text
    assert len(r_mg.json()["validation"]["parts"]) == 2
