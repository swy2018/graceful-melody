"""Regression checks for real rehearsal, part preparation and failed edits."""

import pytest
from fastapi.testclient import TestClient
from lxml import etree as ET

from symscore.editor import delete_measure, get_measure_detail, update_measure_notes
from symscore.handwritten_omr import _sanitize_abc_line, _abc_to_musicxml_bytes
from symscore.jianpu import jianpu_to_musicxml, musicxml_to_jianpu
from symscore.ops import convert_clef, merge_parts, split_score
from symscore.web.app import app, _parse_pages
from symscore import updater


def score(bars, name="Violin"):
    return (f'<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>{name}</part-name>'
            '<score-instrument id="P1-I1"><instrument-name>Violin</instrument-name></score-instrument>'
            '<midi-instrument id="P1-I1"><midi-channel>1</midi-channel></midi-instrument>'
            '</score-part></part-list><part id="P1">' +
            ''.join(f'<measure number="{i}">{body}</measure>' for i,body in enumerate(bars,1)) +
            '</part></score-partwise>').encode()


NOTE = '<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><instrument id="P1-I1"/><voice>1</voice><type>whole</type></note>'
REST = '<note><rest measure="yes"/><duration>4</duration></note>'
ATTR = '<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'


def test_numbered_chord_preserves_all_notes_and_exact_triplets():
    original = jianpu_to_musicxml("1=C 4/4\n| 1(1/3) 2(1/3) 3(1/3) 4 5 6 |")
    doc = ET.fromstring(original)
    m = doc.find("./part/measure")
    m.insert(2, ET.fromstring('<note><chord/><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice></note>'))
    jp = musicxml_to_jianpu(ET.tostring(doc))
    assert jp.measures[0].events[0].chord_degrees
    restored = ET.fromstring(jianpu_to_musicxml(jp.to_text()))
    assert restored.xpath("//pitch/step/text()") == ["C","G","D","E","F","G","A"]
    assert len(restored.findall(".//chord")) == 1
    assert restored.xpath("//time-modification/actual-notes/text()") == ["3"] * 4
    assert restored.xpath("//note/type/text()")[:4] == ["eighth"] * 4


def test_jianpu_inline_header_and_modulation():
    doc = ET.fromstring(jianpu_to_musicxml("1=C 4/4 | 1 2 3 4 |\n1=G 3/4 | 1 2 3 |"))
    assert doc.xpath("//measure/note[1]/pitch/step/text()") == ["C", "G"]
    new = ET.fromstring(jianpu_to_musicxml(musicxml_to_jianpu(ET.tostring(doc)).to_text()))
    assert new.xpath("//measure/attributes/time/beats/text()") == ["4","3"]
    assert new.xpath("//measure/attributes/key/fifths/text()") == ["0","1"]


def test_divisi_three_voices_and_existing_folders(tmp_path):
    data = score([ATTR + "<backup><duration>4</duration></backup>".join(
        NOTE.replace(">1</voice>", f">{i}</voice>").replace(">C<", f">{step}<")
        for i,step in enumerate("CEG",1))])
    results = split_score(data, tmp_path, split_divisi_voices=True)
    assert [ET.parse(p.output_path).findtext(".//pitch/step") for p in results] == list("CEG")
    original = results[0].output_path
    original.write_bytes(b"annotated")
    split_score(data,tmp_path,split_divisi_voices=True)
    assert original.read_bytes() == b"annotated"


def test_grand_staff_is_not_divisi(tmp_path):
    xml = score([ATTR.replace("<clef>",'<staves>2</staves><clef number="1">') + NOTE +
                 '<backup><duration>4</duration></backup>' + NOTE.replace(">1</voice>",">5</voice>").replace("</note>",'<staff>2</staff></note>')], "Piano")
    parts = split_score(xml, tmp_path, split_divisi_voices=True)
    assert len(parts) == 1 and len(ET.parse(parts[0].output_path).findall(".//note")) == 2


def test_cue_fermata_and_page_turn_not_hidden(tmp_path):
    data=score([ATTR+REST, NOTE.replace('<note>', '<note><cue/>'), REST, REST.replace('</note>', '<notations><fermata/></notations></note>'),REST,NOTE] + [REST]*47)
    part = ET.parse(split_score(data,tmp_path)[0].output_path)
    bars = part.findall("./part/measure")
    assert len(bars)==53
    assert all(m.find(".//multiple-rest") is None for m in bars[:5])
    runs=[(i,int(m.findtext(".//multiple-rest"))) for i,m in enumerate(bars) if m.find(".//multiple-rest") is not None]
    assert runs
    for i,n in runs:
        assert not any(m.find('./print[@new-page="yes"]') is not None for m in bars[i+1:i+n])


def test_merge_remaps_instrument_references():
    data = score([ATTR+NOTE])
    merged = ET.fromstring(merge_parts([data,data])[0])
    ids = merged.xpath("//score-instrument/@id")
    assert len(set(ids)) == 2
    assert ids == merged.xpath("//midi-instrument/@id") == merged.xpath("//note/instrument/@id")


def test_range_restores_original_at_end_not_before_start():
    f = '<attributes><clef><sign>F</sign><line>4</line></clef></attributes>'
    data = score([ATTR+NOTE,NOTE,f+NOTE,NOTE])
    root=ET.fromstring(convert_clef(data,"alto",measure_range="1-3")[0])
    assert root.xpath("//clef/sign/text()") == ["C","F"]
    assert root.findtext('./part/measure[@number="4"]/attributes/clef/sign') == "F"


def test_editor_retains_tuplet_staff_and_hidden_details():
    note = NOTE.replace("<duration>4","<duration>1").replace("<type>whole</type>",
        '<type>eighth</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification><staff>2</staff><notations><ornaments><trill-mark/></ornaments></notations>')
    data=score([ATTR.replace("1</divisions>","3</divisions>")+note])
    detail=get_measure_detail(data,"P1","1")
    detail["notes"][0].update(step="D",octave=0)
    root=ET.fromstring(update_measure_notes(data,"P1","1",detail["notes"]))
    assert root.findtext(".//pitch/octave")=="0" and root.findtext(".//pitch/step")=="D"
    assert root.findtext(".//staff")=="2" and root.find(".//trill-mark") is not None
    assert root.findtext(".//actual-notes")=="3" and root.findtext(".//duration")=="1"


def test_deleting_meter_change_keeps_context():
    data=score([ATTR+NOTE,ATTR.replace('>4</beats>','>3</beats>')+REST,NOTE])
    root=ET.fromstring(delete_measure(data,"P1","2"))
    assert root.findtext("./part/measure[@number='2']/attributes/time/beats")=="3"


def test_undo_failure_does_not_consume_step():
    client=TestClient(app)
    ins=client.post("/api/inspect",files={"file":("分谱.musicxml",score([ATTR+NOTE]),"application/xml")}).json()
    base={k:ins[k] for k in ("job_id","filename")}
    assert client.post("/api/editor/rename-parts",json={**base,"name_map":{"P1":"Horn"}}).status_code==200
    assert client.post("/api/editor/delete-measure",json={**base,"part_id":"P1","measure":"1"}).status_code==400
    res=client.post("/api/editor/undo",json=base)
    assert res.json()["validation"]["parts"][0]["part_name"]=="Violin"


def test_musical_repetition_and_sixteenths_are_not_lost():
    assert _sanitize_abc_line("L:1/16")==["L:1/16"]
    assert _sanitize_abc_line("K:Dmaj")==["K:Dmaj"]
    assert _sanitize_abc_line("C2 | C2 | C2 | D2 |")[0].count("C2")==3
    with pytest.raises(ValueError):
        _abc_to_musicxml_bytes("X:1\nM:4/4\nK:C\n")


def test_no_hash_no_download(monkeypatch,tmp_path):
    monkeypatch.setattr(updater,"_http_open",lambda *a,**kw: pytest.fail("unexpected download"))
    with pytest.raises(RuntimeError,match="SHA-256"):
        updater.download_release_installer("unused",tmp_path,"setup.exe")


def test_invalid_pages_are_not_all_pages():
    with pytest.raises(ValueError):
        _parse_pages("，、")

def test_standalone_musescore_settings_survive(monkeypatch, tmp_path):
    from symscore.musescore import configure_musescore_urtext
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("SYMSCORE_DATA_DIR", str(tmp_path / "private"))
    ini = tmp_path / "roaming/MuseScore/MuseScore4.ini"
    session = tmp_path / "local/MuseScore/MuseScore4/session/session.json"
    ini.parent.mkdir(parents=True)
    session.parent.mkdir(parents=True)
    ini.write_bytes(b"[ui]\\ncustom=1")
    session.write_bytes(b'["pending.mscz"]')
    configured = configure_musescore_urtext()
    assert configured.is_file() and configured.is_relative_to(tmp_path / "private")
    assert ini.read_bytes() == b"[ui]\\ncustom=1"
    assert session.read_bytes() == b'["pending.mscz"]'


def test_split_pdf_never_clamps_or_overwrites(tmp_path):
    import pymupdf
    from symscore.pdf_prep import split_pdf_by_ranges
    original = tmp_path / "Horn.pdf"
    with pymupdf.open() as doc:
        for page in ("Horn I", "Horn II"):
            doc.new_page().insert_text((48,48),page)
        doc.save(original)
    before = original.read_bytes()
    outputs = split_pdf_by_ranges(original,[("Horn",1,1),("Horn",2,2)],tmp_path)
    assert original.read_bytes() == before
    assert len({o["path"] for o in outputs})==2
    for row, expected in zip(outputs, ["Horn I","Horn II"],strict=True):
        with pymupdf.open(row["path"]) as part:
            assert len(part)==1 and part[0].get_text().strip()==expected
    with pytest.raises(ValueError):
        split_pdf_by_ranges(original,[("Horn III",3,4)],tmp_path)


def test_compare_retains_cover_and_last_pages():
    import pymupdf
    with pymupdf.open() as doc:
        for index in range(25):
            doc.new_page(width=150,height=65).insert_text((20,32),str(index+1))
        raw = doc.tobytes()
    client = TestClient(app)
    r = client.post("/api/omr/prepare-compare",files={"file":("Orchestra.pdf",raw,"application/pdf")})
    assert r.status_code == 200
    assert [p["page"] for p in r.json()["pages"]] == list(range(1,26))
    assert client.get(r.json()["pages"][-1]["url"]).content.startswith(b"\x89PNG")


def test_late_cancel_preserves_terminal_state(monkeypatch):
    from threading import Event
    from symscore.web.app import _OMR_JOBS
    ev=Event()
    monkeypatch.setitem(_OMR_JOBS,"test_done",{"state":"done","_cancel":ev})
    r=TestClient(app).post("/api/omr/cancel/test_done")
    assert r.json()["state"]=="done" and not ev.is_set()


def test_empty_or_incomplete_score_is_not_valid():
    from symscore.validator import validate_musicxml
    for xml in (b"<score-partwise/>",score([])):
        result=validate_musicxml(xml)
        assert not result.valid and result.error_count==1
    xml = score([ATTR+NOTE,REST+"<backup><duration>4</duration></backup>"+
                 NOTE.replace(">1</voice>",">2</voice>").replace(">4</duration>",">2</duration>")])
    result=validate_musicxml(xml)
    assert not result.valid and result.issues[0].voice=="2"


def test_omr_stitch_no_lost_parts_or_page_end_clef(tmp_path):
    from symscore.omr import _concat_single_part_pages, _compare_measure_pitches
    a,b,c=[tmp_path/f"{k}.musicxml" for k in "abc"]
    a.write_bytes(score([ATTR+NOTE]))
    b.write_bytes(score([ATTR+NOTE,ATTR.replace(">G</sign>",">F</sign>")+NOTE]))
    c.write_bytes(score([ATTR+NOTE]))
    out=tmp_path/"stitched.musicxml"
    _concat_single_part_pages([a,b,c],out)
    assert ET.parse(out).findtext("./part/measure[@number='4']/attributes/clef/sign")=="G"
    assert _compare_measure_pitches(a,b)==["2"]
    b.write_bytes(merge_parts([a,c])[0])
    with pytest.raises(ValueError):
        _concat_single_part_pages([a,b],out)


def test_header_only_abc_does_not_emit_a_fake_rest():
    from symscore.handwritten_omr import _abc_to_musicxml_bytes
    with pytest.raises(ValueError):
        _abc_to_musicxml_bytes("X:1\nK:C\n")
    doc = ET.fromstring(_abc_to_musicxml_bytes("X:1\nM:4/4\nL:1/4\nK:C\nC D E F | G A B c ["))
    assert doc.xpath("//pitch/step/text()") == list("CDEFGABC")


def test_abc_to_musicxml_inserts_missing_headers_in_canonical_order():
    from symscore.handwritten_omr import _abc_to_musicxml_bytes

    # Missing L: in 2/4 MUST insert L:1/8 (otherwise music21 defaults 2/4 to L:1/16, halving all durations!)
    doc_24 = ET.fromstring(_abc_to_musicxml_bytes("X:1\nM:2/4\nC2 D2 | E2 F2 |"))
    assert doc_24.xpath("//pitch/step/text()") == list("CDEF")
    assert doc_24.xpath("//note/type/text()") == ["quarter"] * 4
    # Body-only ABC without any headers must receive X:, M:4/4, L:1/8, K:C in canonical order
    doc1 = ET.fromstring(_abc_to_musicxml_bytes("C2 D2 E2 F2 | G2 A2 B2 c2 |"))
    assert doc1.xpath("//pitch/step/text()") == list("CDEFGABC")
    assert doc1.xpath("//note/type/text()") == ["quarter"] * 8
    # L: appearing before M: with missing K: must place K: AFTER M:3/4 so 3/4 is preserved
    doc2 = ET.fromstring(_abc_to_musicxml_bytes("X:1\nL:1/4\nM:3/4\nC D E | F G A |"))
    assert doc2.xpath("//pitch/step/text()") == list("CDEFGA")
    assert doc2.findtext(".//attributes/time/beats") == "3"
    assert doc2.findtext(".//attributes/time/beat-type") == "4"


def test_partial_range_must_match_existing_part_and_bars():
    from symscore.ops import transpose_score
    data = score([ATTR+NOTE,NOTE])
    for func, target in [(transpose_score,"M2"),(convert_clef,"bass")]:
        with pytest.raises(ValueError):
            func(data,target,measure_range="2-99")
        with pytest.raises(ValueError):
            func(data,target,target_parts=["Missing"])


def test_different_pickups_do_not_merge():
    from symscore.ops import ScoreAlignmentError
    a,b=[score([ATTR+NOTE.replace(">4</duration>",f">{q}</duration>"), NOTE]) for q in [1,2]]
    with pytest.raises(ScoreAlignmentError):
        merge_parts([a,b])


def test_incomplete_extension_cannot_replace_personal_files(tmp_path):
    import zipfile
    from symscore.extension_install import install
    archive=tmp_path/"pack.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("unrelated.txt",b"hello")
    target=tmp_path/"fonts"
    target.mkdir()
    original=target/"personal.sf2"
    original.write_bytes(b"original")
    with pytest.raises(ValueError):
        install("orchestral_soundfont",archive,target)
    assert original.read_bytes()==b"original"


def test_cancel_at_verification_does_not_launch(monkeypatch,tmp_path):
    import threading
    manager = updater._UpdateDownloadManager()
    launched = []
    started = []
    saved_start = threading.Thread.start
    def start(thread):
        started.append(thread)
        saved_start(thread)
    def download(*args,**kwargs):
        kwargs["on_progress"](10,10,"verifying")
        manager.cancel()
        return {"installer_path":"fake.exe","size_bytes":10,"sha256_verified":True}
    monkeypatch.setattr(threading.Thread,"start",start)
    monkeypatch.setattr(updater,"download_release_installer",download)
    monkeypatch.setattr(updater,"launch_installer_and_prepare_update",launched.append)
    manager.start(asset_url="unused",asset_name="fake.exe",dest_dir=tmp_path,launch=True)
    assert started
    started[0].join(3)
    assert not started[0].is_alive()
    assert not launched and manager.snapshot()["state"]=="cancelled"


def test_single_numbered_voice_need_not_be_one():
    data = score([ATTR+NOTE.replace(">1</voice>",">5</voice>")])
    jp=musicxml_to_jianpu(data)
    assert len(jp.measures)==1 and [ev.degree for ev in jp.measures[0].events]==[1]


def test_bad_score_input_is_not_a_success_or_a_server_error():
    client=TestClient(app,raise_server_exceptions=False)
    r=client.post("/api/inspect",files={"file":("damaged.musicxml",b"not XML","application/xml")})
    assert r.status_code==400 and r.json()["detail"]


def test_compound_meter_and_chord_change_in_jianpu():
    xml=jianpu_to_musicxml("1=G 3+2/8\n| 1_ 2_ 3_ 4_ 5_ |\n1=F 3/4\n| [1+3+5] - - |")
    jp=musicxml_to_jianpu(xml)
    assert len(jp.measures)==2
    assert jp.measures[1].events[0].chord_degrees==((3,"",0),(5,"",0))
    assert "1=F 3/4" in jp.to_text() and "1=F 3/4" in jp.to_svg()


def test_repair_first_divisions_not_borrowed_from_second_bar():
    from symscore.validator import repair_malformed_musicxml
    xml=score([NOTE,ATTR.replace(">1</divisions>",">12</divisions>")+NOTE.replace(">4</duration>",">48</duration>")])
    fixed,repairs=repair_malformed_musicxml(xml)
    assert ET.fromstring(fixed).xpath("//attributes/divisions/text()")==["1","12"]
    assert any("divisions" in r for r in repairs)


def test_omr_comparison_includes_second_part_and_voice(tmp_path):
    from symscore.omr import _compare_measure_pitches
    data = score([ATTR+NOTE])
    a = tmp_path/"a.musicxml"
    b = tmp_path/"b.musicxml"
    a.write_bytes(merge_parts([data,data])[0])
    b.write_bytes(merge_parts([data,data.replace(b">C</step>",b">D</step>")])[0])
    assert _compare_measure_pitches(a,b)==["P2:1"]


def test_export_and_audit_roundtrip_and_symbol_crop(tmp_path,monkeypatch):
    import os
    monkeypatch.setenv("SYMSCORE_DATA_DIR",str(tmp_path))
    client=TestClient(app)
    assert client.get("/api/health").json()["pid"]==os.getpid()
    demo=client.post("/api/demo/load?render_svg=false")
    assert demo.status_code==200
    payload={k:demo.json()[k] for k in ("job_id","filename")}
    pdf=client.post("/api/export-pdf",json=payload)
    assert pdf.status_code==200, pdf.text
    raw=client.get(pdf.json()["download_url"]).content
    assert raw.startswith(b"%PDF-")
    files={"file":("乐团总谱.pdf",raw,"application/pdf")}
    audit=client.post("/api/audit-pdf",files=files)
    assert audit.status_code==200 and audit.json()["page_count"]>=1
    split=client.post("/api/split-pdf",files=files,data={"ranges_spec":"长笛：1；长笛：1"})
    assert split.status_code==200,split.text
    assert client.post("/api/split-pdf",files=files,data={"ranges_spec":"长笛：abc"}).status_code==400
    preview=client.post("/api/omr/prepare-compare",files=files,data={"max_pages":1}).json()
    new=client.post("/api/symbols",json={"raw_label":"xx","canonical":"ff","zh_meaning":"很强",
        "job_id":preview["job_id"],"image_filename":preview["pages"][0]["filename"],"bbox":[10,10,100,100]})
    assert new.status_code==200 and new.json()["crop_path"]
    name=new.json()["id"]+".png"
    assert client.get("/api/symbols/crop/"+name).content.startswith(b"\x89PNG")
    assert client.get("/api/symbols?q=xx").json()["entries"][0]["canonical"]=="ff"
    assert client.delete("/api/symbols/"+new.json()["id"]).json()["deleted"]
    assert client.get("/api/symbols?q=xx").json()["entries"]==[]


def test_unverified_updates_are_blocked_without_network():
    client=TestClient(app)
    for path in ("/api/update/download/start","/api/update/download"):
        response=client.post(path,json={"asset_name":"setup.exe","asset_url":"invalid","launch":False})
        assert response.status_code==400
    assert client.get("/api/update/download/status").status_code==200

def test_cli_rehearsal_workflow(tmp_path,capsys):
    from symscore.cli import main, _parse_page_spec
    import json
    def run(*args):
        assert main([str(arg) for arg in args]) == 0
        return capsys.readouterr().out
    assert _parse_page_spec("3–1，5")==[1,2,3,5]
    assert json.loads(run("doctor"))
    src = tmp_path / "简谱.txt"
    src.write_text("1=C 4/4\n| 1 2 3 4 | 5 6 7 1 |",encoding="utf8")
    xml=tmp_path / "乐团 #1.musicxml"
    run("from-jianpu",src,"-o",xml)
    assert json.loads(run("inspect",xml))["valid"]
    output=tmp_path / "down.musicxml"
    run("transpose",xml,"-m3","-o",output,"--bars","1")
    result=ET.parse(output)
    assert result.findtext(".//pitch/step")=="A"
    assert result.findtext(".//pitch/octave")=="3"
    assert result.findtext("./part/measure[@number='2']/note/pitch/step")=="G"
    converted=tmp_path / "clef.musicxml"
    run("clef",xml,"bass","-o",converted,"--bars","1")
    assert ET.parse(converted).xpath("//clef/sign/text()")==["F","G"]
    svg=tmp_path / "part.svg"
    assert "1=C" in run("to-jianpu",xml,"--svg",svg) and svg.stat().st_size>500
    marked=tmp_path / "marks.musicxml"
    run("markings",xml,"-o",marked)
    assert ET.parse(marked).find(".//note") is not None
    rows=json.loads(run("split",xml,"-o",tmp_path/"split"))
    assert len(rows)==1
    merged=tmp_path / "merged.musicxml"
    run("merge",rows[0]["output_path"],xml,"-o",merged)
    assert len(ET.parse(merged).findall("part"))==2


def test_barline_detection_maps_box_after_multirest_to_next_played_bar():
    import numpy as np
    from symscore.text_enrich import _printed_bar_ends
    image = np.full((90,450),255,dtype=np.uint8)
    for y in range(20,61,10):
        image[y,20:430]=0
    for x in (140,270,428):
        image[20:61,x:x+2]=0
    image[20:61,200]=0  # A thinner stem cannot create an extra bar.
    measures = ET.fromstring(score([REST]*6+[NOTE,NOTE])).findall("./part/measure")
    ends = _printed_bar_ends(image,{"y0":0,"y1":90},measures)
    assert [next_bar for x,next_bar in ends]==[6,7,8]
    assert _printed_bar_ends(image,{"y0":0,"y1":90},measures+[measures[-1]])==[]
