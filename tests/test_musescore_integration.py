"""End-to-end integration tests for built-in portable MuseScore 4 headless & live-sync features."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from symscore.musescore import convert_with_musescore, find_musescore
from symscore.web.app import app

ROOT = Path(__file__).resolve().parents[1]
DEMO_XML = next(
    (
        p
        for p in (
            ROOT / "assets" / "demo_canon.musicxml",
            ROOT / "outputs" / "canon_treble" / "Canon_TrebleClef_B_8va.musicxml",
        )
        if p.is_file()
    ),
    ROOT / "assets" / "demo_canon.musicxml",
)


@pytest.mark.skipif(find_musescore() is None or not DEMO_XML.is_file(), reason="Bundled MuseScore 4 or demo XML absent")
def test_builtin_musescore_headless_roundtrip_live_sync_and_audio(tmp_path: Path) -> None:
    # 1. Headless .musicxml -> .mscz conversion
    out_mscz = tmp_path / "canon_test.mscz"
    res = convert_with_musescore(DEMO_XML, out_mscz)
    assert res.is_file() and res.stat().st_size > 1500

    # 2. FastAPI /api/inspect directly accepts .mscz via built-in MS4
    client = TestClient(app)
    with out_mscz.open("rb") as f:
        r = client.post("/api/inspect", files={"file": ("canon_test.mscz", f, "application/octet-stream")})
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["filename"].endswith(".musicxml")
    assert payload["validation"]["parts"][0]["measure_count"] >= 40
    job_id = payload["job_id"]
    fname = payload["filename"]

    # 3. Live embedded MS4 prepare & sync-from-live roundtrip
    r_prep = client.post("/api/ms4/prepare-live", json={"job_id": job_id, "filename": fname, "lang": "zh"})
    assert r_prep.status_code == 200, r_prep.text
    prep_data = r_prep.json()
    assert Path(prep_data["mscz_path"]).is_file()

    r_sync = client.post(
        "/api/ms4/sync-from-live",
        json={"job_id": job_id, "filename": fname, "mscz_filename": prep_data["mscz_filename"]},
    )
    assert r_sync.status_code == 200, r_sync.text
    assert r_sync.json()["validation"]["parts"][0]["measure_count"] >= 40

    # 4. Headless /api/export-mscz produces valid .mscz download
    r_mscz = client.post("/api/export-mscz", json={"job_id": job_id, "filename": fname})
    assert r_mscz.status_code == 200, r_mscz.text
    dl = client.get(r_mscz.json()["download_url"])
    assert dl.status_code == 200 and len(dl.content) > 1500

    # The other export button must produce real, readable pages for the same score.
    import pymupdf

    r_pdf = client.post("/api/export-ms4-pdf", json={"job_id": job_id, "filename": fname})
    assert r_pdf.status_code == 200, r_pdf.text
    pdf = client.get(r_pdf.json()["download_url"])
    assert pdf.status_code == 200
    with pymupdf.open(stream=pdf.content, filetype="pdf") as pages:
        assert len(pages) > 0 and all(page.get_drawings() or page.get_text().strip() for page in pages)
        page_count = len(pages)

    # 5. Headless /api/render-audio synthesizes real WAV audio via MS4 SoundFont
    r_wav = client.post("/api/render-audio", json={"job_id": job_id, "filename": fname})
    assert r_wav.status_code == 200, r_wav.text
    wav_path = Path(r_wav.json()["local_path"])
    assert wav_path.is_file() and wav_path.stat().st_size > 20000
    with wav_path.open("rb") as audio:
        assert audio.read(4) == b"RIFF"
    print(f"Verified native export of {len(dl.content)} MSCZ bytes, {page_count} PDF pages, {wav_path.stat().st_size} WAV bytes")


def test_native_direction_offsets_survive_score_and_musicxml_roundtrip(tmp_path):
    import os
    from fractions import Fraction

    from lxml import etree as ET

    exe = find_musescore()
    if not exe or exe.name.lower() != "gracefulmelody.exe" or not os.environ.get("GRACEFUL_MELODY_SELFTEST_DIR"):
        pytest.skip("Requires the isolated Graceful Melody development build")
    score = tmp_path / "Rehearsal.musicxml"
    score.write_text("""<score-partwise version="4.0">
    <part-list><score-part id="P1"><part-name>Cello</part-name></score-part></part-list>
    <part id="P1"><measure number="1">
    <attributes><divisions>4</divisions><time><beats>1</beats><beat-type>4</beat-type></time>
    <clef><sign>F</sign><line>4</line></clef></attributes>
    <direction><direction-type><rehearsal>R</rehearsal></direction-type><offset>3</offset></direction>
    <direction><direction-type><words>rit.</words></direction-type><offset sound="yes">2</offset><sound tempo="68"/></direction>
    <direction><direction-type><words>Andante</words></direction-type><sound tempo="84"/></direction>
    <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><type>quarter</type></note>
    </measure></part></score-partwise>""", encoding="utf8")
    project = convert_with_musescore(score, tmp_path / "Rehearsal.mscz")
    xml = convert_with_musescore(project, tmp_path / "reopened.musicxml")
    measure = ET.parse(xml).find("part/measure")
    divisions = int(measure.findtext("attributes/divisions"))
    found = []
    cursor = 0
    for item in measure:
        if item.tag == "direction":
            label = item.findtext("direction-type/rehearsal") or item.findtext("direction-type/words")
            tick = cursor + int(item.findtext("offset", "0"))
            tempo = item.find("sound")
            found.append((label, Fraction(tick, divisions), int(float(tempo.get("tempo"))) if tempo is not None else None))
        elif item.tag in {"note", "backup", "forward"} and item.find("chord") is None:
            cursor += (-1 if item.tag == "backup" else 1) * int(item.findtext("duration", "0"))
    assert sorted(found) == [("Andante", 0, 84), ("R", Fraction(3, 4), None), ("rit.", Fraction(1, 2), 68)]


@pytest.mark.parametrize("change", ["editor", "live"])
def test_sync_cannot_overwrite_a_concurrent_revision(tmp_path, monkeypatch, change):
    import importlib

    web = importlib.import_module("symscore.web.app")
    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    job = tmp_path / "inspect_a0b1c2d3"
    job.mkdir()
    target = job / "score.musicxml"
    live = job / "score_live.mscz"
    initial = DEMO_XML.read_bytes()
    target.write_bytes(initial)
    live.write_bytes(b"version one")
    edited = initial.replace(b"</score-partwise>", b"<!-- new revision --></score-partwise>")
    assert edited != initial
    entered = []

    def convert(source, staged):
        assert source == live and source.read_bytes() == b"version one"
        entered.append(source)
        staged.write_bytes(initial)
        if change == "editor":
            target.write_bytes(edited)
        else:
            live.write_bytes(b"changed while converting")
        return staged

    monkeypatch.setattr(web, "convert_with_musescore", convert)
    stale = TestClient(app).post("/api/ms4/sync-from-live", json={
        "job_id": job.name, "filename": target.name, "mscz_filename": live.name,
        "revision": web._revision(edited),
    })
    assert stale.status_code == 409 and entered == []
    assert live.read_bytes() == b"version one" and target.read_bytes() == initial
    response = TestClient(app).post("/api/ms4/sync-from-live", json={
        "job_id": job.name, "filename": target.name, "mscz_filename": live.name,
    })
    assert entered == [live]
    assert response.status_code == 409, response.text[:150]
    assert target.read_bytes() == (edited if change == "editor" else initial)
    assert not list(job.glob("_history/*/rev_*.musicxml"))


@pytest.mark.skipif(find_musescore() is None, reason="Native score engine absent")
def test_breaths_after_each_tuplet_at_end_of_bar(tmp_path: Path) -> None:
    from lxml import etree as ET

    from symscore.validator import validate_musicxml

    xml = ET.fromstring("""<score-partwise version="4.0">
    <part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
    <part id="P1"><measure number="1"><attributes><divisions>12</divisions><key><fifths>0</fifths></key>
    <time><beats>2</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef>
    </attributes></measure></part></score-partwise>""")
    bar = xml.find("part/measure")
    for i, key in enumerate("CDEFGA"):
        n = ET.fromstring(f"""<note><pitch><step>{key}</step><octave>5</octave></pitch><duration>4</duration>
        <voice>1</voice><type>eighth</type><time-modification><actual-notes>3</actual-notes>
        <normal-notes>2</normal-notes></time-modification></note>""")
        if i % 3 != 1:
            a = ET.SubElement(n, "notations")
            ET.SubElement(a, "tuplet", type="start" if i % 3 == 0 else "stop", number="1")
            if i % 3 == 2:
                ET.SubElement(ET.SubElement(a, "articulations"), "breath-mark")
        bar.append(n)
    raw = ET.tostring(xml, encoding="utf-8", xml_declaration=True)
    source = tmp_path / "breath.musicxml"
    source.write_bytes(raw)
    assert validate_musicxml(source).error_count == 0
    assert len(xml.findall(".//breath-mark")) == 2
    mscz = convert_with_musescore(source, tmp_path / "imported.mscz")
    exported = convert_with_musescore(mscz, tmp_path / "imported.musicxml")
    actual = ET.parse(exported)
    notes = actual.findall("part/measure/note")
    assert [n.findtext("pitch/step") for n in notes] == list("CDEFGA")
    assert [
        n.findtext("pitch/step") for n in notes if n.find("notations/articulations/breath-mark") is not None
    ] == ["E", "A"]
    assert validate_musicxml(exported).error_count == 0


@pytest.mark.parametrize("extension,raw", [
    ("mscz", b"PK\x03\x04incomplete"),
    ("pdf", b"%PDF-1.4\nno pages\n%%EOF"),
    ("pdf", b"%PDF-1.4\ntruncated"),
    ("wav", b"RIFF\xff\xff\xff\xffWAVEfmt "),
    ("mscz", None),
])
def test_reject_truncated_headless_output(tmp_path, monkeypatch, extension, raw):
    import subprocess
    import zipfile

    import symscore.musescore as ms

    output = tmp_path / ("Orchestra." + extension)
    output.write_bytes(b"earlier export")
    invocations = []

    def fake_cli(argv, **kwargs):
        destination = Path(argv[2])
        assert argv[1] == "-o" and destination != output
        invocations.append(destination)
        if raw is not None:
            destination.write_bytes(raw)
        else:
            with zipfile.ZipFile(destination, "w") as archive:
                archive.writestr("score.mscx", "<museScore><Score>")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(ms, "find_musescore", lambda: Path("test-engine"))
    monkeypatch.setattr(ms.subprocess, "run", fake_cli)
    with pytest.raises((ValueError, RuntimeError)):
        convert_with_musescore(DEMO_XML, output)
    assert len(invocations) == 1 and output.read_bytes() == b"earlier export"


def test_headless_output_changed_during_conversion(tmp_path, monkeypatch):
    import subprocess

    import symscore.musescore as ms

    target = tmp_path / "edited.musicxml"
    target.write_bytes(b"start")
    updates = []

    def fake_cli(argv, **kwargs):
        Path(argv[2]).write_bytes(DEMO_XML.read_bytes())
        target.write_bytes(b"external change")
        updates.append(target)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(ms, "find_musescore", lambda: Path("test-engine"))
    monkeypatch.setattr(ms.subprocess, "run", fake_cli)
    with pytest.raises((ValueError, RuntimeError)):
        convert_with_musescore(DEMO_XML, target)
    assert updates == [target] and target.read_bytes() == b"external change"


@pytest.mark.parametrize("mode", ["live", "audio"])
@pytest.mark.parametrize("scenario", ["damaged", "editing", "stale"])
def test_cached_conversion_uses_only_current_complete_score(tmp_path, monkeypatch, mode, scenario):
    import importlib
    import io
    import wave

    web = importlib.import_module("symscore.web.app")
    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(web, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(web, "find_musescore", lambda: Path("test-engine"))
    job = tmp_path / "demo_01020304"
    job.mkdir()
    score = job / "Cello.musicxml"
    xml = DEMO_XML.read_bytes()
    score.write_bytes(xml)
    body = dict(job_id=job.name, filename=score.name, revision=web._revision(xml))
    client = TestClient(app)
    if mode == "live":
        url = "/api/ms4/prepare-live"
        key = "mscz_path"
        # The generated demo archive is not tracked in a fresh checkout.
        import zipfile

        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("Cello.mscx", b"<museScore><Score>" + b" " * 1024 + b"</Score></museScore>")
        project = out.getvalue()
    else:
        url = "/api/render-audio"
        key = "local_path"
        out = io.BytesIO()
        with wave.open(out, "wb") as wav:
            wav.setparams((1, 2, 44100, 0, "NONE", "none"))
            wav.writeframes(b"ab" * 1024)
        project = out.getvalue()
    edited = xml.replace(b"</score-partwise>", b"<!-- edited --></score-partwise>")
    assert xml != edited and len(project) > 1000
    calls = []

    def convert(source, destination, **kwargs):
        calls.append(destination)
        assert source.read_bytes() == xml
        destination.write_bytes(project)
        if scenario == "editing" and len(calls) == 1:
            score.write_bytes(edited)
        return destination

    monkeypatch.setattr(web, "convert_with_musescore", convert)
    if scenario == "stale":
        score.write_bytes(edited)
        assert client.post(url, json=body).status_code == 409
        assert not calls
    elif scenario == "editing":
        assert client.post(url, json=body).status_code == 409
        assert score.read_bytes() == edited and len(calls) == 1
        score.write_bytes(xml)
        again = client.post(url, json=body)
        assert again.status_code == 200 and len(calls) == 2
        assert Path(again.json()[key]).read_bytes() == project
    else:
        first = client.post(url, json=body)
        assert first.status_code == 200 and len(calls) == 1
        original = Path(first.json()[key])
        assert original.read_bytes() == project
        if mode == "live":
            original.write_bytes(b"user edits")
            cache, = (tmp_path / "_mscz_cache").glob("*.mscz")
        else:
            cache = original
        cache.write_bytes(b"incomplete" * 200)
        second = client.post(url, json=body)
        assert second.status_code == 200 and len(calls) == 2
        assert Path(second.json()[key]).read_bytes() == cache.read_bytes() == project
        third = client.post(url, json=body)
        assert third.status_code == 200 and len(calls) == 2
        assert Path(third.json()[key]).read_bytes() == project
        if mode == "live":
            assert original.read_bytes() == b"user edits"
            assert len({r.json()[key] for r in (first, second, third)}) == 3
