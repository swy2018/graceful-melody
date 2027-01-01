"""End-to-end API tests for the local FastAPI workbench."""

from __future__ import annotations

from fastapi.testclient import TestClient

from symscore.web.app import app
from tests.fixtures import build_orchestral_full_score, build_violin_part_with_cues

client = TestClient(app)


def test_jianpu_part_order_from_xml_and_mxl():
    import io
    import zipfile

    xml = build_orchestral_full_score()

    def compressed(include_score):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="parts/full.xml"/></rootfiles></container>')
            z.writestr("other.xml", b"<score-partwise/>")
            if include_score:
                z.writestr("parts/full.xml", xml)
        return archive.getvalue()

    for name, raw in [("work.musicxml", xml), ("work.mxl", compressed(True))]:
        response = client.post("/api/jianpu/parts", files={"file": (name, raw)})
        assert response.status_code == 200
        assert response.json()["parts"] == [
            {"part_id": f"P{i}", "part_name": part}
            for i, part in enumerate(["Horn in F", "Timpani", "Percussion", "Violin I", "Violin II"], 1)
        ]
    for raw in [b"", b"PKbroken", b"<score-partwise/>", compressed(False)]:
        assert client.post("/api/jianpu/parts", files={"file": ("work.mxl", raw)}).status_code == 400


def test_mxl_editor_uses_plain_xml_copy_and_preserves_original(tmp_path, monkeypatch):
    import importlib
    import io
    import zipfile

    web = importlib.import_module("symscore.web.app")
    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("parts/strings.xml", build_orchestral_full_score())
    res = client.post("/api/inspect", files={"file": ("Trio.mxl", buf.getvalue())})
    assert res.status_code == 200
    score = res.json()
    assert score["filename"] == "Trio.musicxml" and score["render"]["rendered_pages"] >= 1
    change = client.post("/api/editor/add-marking", json={
        "job_id": score["job_id"], "filename": score["filename"], "part_id": "P4", "measure": "1",
        "expression_text": "espressivo",
    })
    assert change.status_code == 200 and "espressivo" in change.json()["measure_detail"]["words"]
    assert (tmp_path / score["job_id"] / "Trio.mxl").read_bytes() == buf.getvalue()
    assert b"espressivo" in client.get(score["download_url"]).content


def test_symbol_conflict_preserves_original_and_missing_crop_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("SYMSCORE_DATA_DIR", str(tmp_path))
    item = {"raw_label": "mit D.", "canonical": "con sord.", "zh_meaning": "加弱音器"}
    first = client.post("/api/symbols", json=item)
    assert first.status_code == 200
    for change, status in [
        ({"raw_label": " MIT D. ", "canonical": "arco"}, 409),
        ({"raw_label": "  "}, 400),
        ({"canonical": "\t"}, 400),
        ({"raw_label": "test", "bbox": [1, 2, 3]}, 400),
        ({"raw_label": "test", "image_filename": "missing.png", "job_id": "missing", "bbox": [0, 0, 40, 40]}, 404),
    ]:
        assert client.post("/api/symbols", json={**item, **change}).status_code == status
    assert client.get("/api/symbols").json()["entries"] == [first.json()]


def test_symbol_dictionary_matches_original_text_only(tmp_path):
    from symscore.symbol_dict import SymbolDictionary
    from symscore.validator import parse_musicxml

    sd = SymbolDictionary(tmp_path)
    for label, result in [("mit D.", "con sord."), ("sord.", "arco"), ("B", r"A\B"), ("div.", "div.")]:
        sd.add_entry(raw_label=label, canonical=result, zh_meaning="")
    xml = b"<score-partwise><direction-type><words>mit D. e sord. div.</words></direction-type></score-partwise>"
    updated, count = sd.apply_to_musicxml(xml)
    assert parse_musicxml(updated).findtext(".//words") == "con sord. e arco div."
    assert count == 2
    updated, count = sd.apply_to_musicxml(xml.replace(b"mit D. e sord. div.", b"B molto B"))
    assert count == 2 and parse_musicxml(updated).findtext(".//words") == r"A\B molto A\B"


def test_omr_methods_apply_personal_terms_before_validating_and_converting(tmp_path, monkeypatch):
    import importlib
    import time

    web = importlib.import_module("symscore.web.app")
    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    monkeypatch.setenv("SYMSCORE_DATA_DIR", str(tmp_path))
    assert client.post("/api/symbols",json={"raw_label":"mit D.","canonical":"con sord.","zh_meaning":"弱音"}).status_code==200
    exports = []

    def recognize(source, target, **opts):
        score = target/"score.musicxml"
        raw = build_orchestral_full_score().replace(b"Allegro con brio", b"mit D.")
        assert b"mit D." in raw
        score.write_bytes(raw)
        return {"musicxml_path": str(score), "engine":"homr", "rendered_pages":[], "skipped_pages":[],
                "validation":{"error_count":99}, "repairs_applied": [], "elapsed_seconds":1.2}

    def convert(source, target):
        exports.append(source.read_bytes())
        target.write_bytes(b"mocked conversion")
        return target

    monkeypatch.setattr(web, "run_omr", recognize)
    monkeypatch.setattr(web, "find_musescore", lambda: True)
    monkeypatch.setattr(web, "convert_with_musescore", convert)
    for endpoint in ["/api/omr", "/api/omr/start"]:
        response = client.post(endpoint, files={"file":("test.pdf",b"placeholder")},data={"engine":"homr"})
        assert response.status_code == 200
        result = response.json()
        if endpoint.endswith("start"):
            job = result["job_id"]
            for _ in range(100):
                status = client.get("/api/omr/status/" + job).json()
                if status["state"] in ("done", "error"):
                    break
                time.sleep(0.01)
            assert status["state"]=="done",status
            result = status["result"]
        raw = client.get(result["download_url"]).content
        assert b"con sord." in raw and b"mit D." not in raw
        assert result["validation"]["error_count"] == 0
        assert any("1" in item and "映射" in item for item in result["repairs_applied"])
    assert len(exports)==1 and b"con sord." in exports[0] and b"mit D." not in exports[0]


def test_bad_custom_dictionary_does_not_disable_builtin_terms_or_overwrite_user_data(tmp_path, monkeypatch):
    from symscore.symbol_dict import SymbolDictionary

    monkeypatch.setenv("SYMSCORE_DATA_DIR", str(tmp_path))
    database = SymbolDictionary().db_path
    safe = TestClient(app,raise_server_exceptions=False)
    for broken in [b"{broken", b'{"entries":[{"raw_label":29}]}']:
        database.write_bytes(broken)
        info=safe.get("/api/theory")
        assert info.status_code==200 and len(info.json()["multilingual_markings"])>=25
        assert info.json()["custom_symbols"]==[] and info.json()["dictionary_warning"]
        assert safe.post("/api/symbols",json={"raw_label":"D.","canonical":"con sord.","zh_meaning":""}).status_code==400
        assert database.read_bytes()==broken


def test_symbol_dictionary_preserves_extra_fields(tmp_path, monkeypatch):
    import json

    from symscore.symbol_dict import SymbolDictionary

    monkeypatch.setenv("SYMSCORE_DATA_DIR", str(tmp_path))
    db = SymbolDictionary().db_path
    original = {"schema_version": "1.0.0", "orchestra": {"name": "排练 B"}, "entries": []}
    db.write_text(json.dumps(original), encoding="utf8")
    first = client.post("/api/symbols", json={"raw_label": "pont", "canonical": "sul pont.", "zh_meaning": "近琴马"})
    assert first.status_code == 200
    saved = json.loads(db.read_text("utf8"))
    assert saved["entries"] == [first.json()]
    assert saved.get("orchestra") == original["orchestra"]
    assert client.delete("/api/symbols/" + first.json()["id"]).status_code == 200
    assert json.loads(db.read_text("utf8")) == original


def test_symbol_dictionary_duplicate_identifier_cannot_remove_two_entries(tmp_path, monkeypatch):
    import json

    from symscore.symbol_dict import SymbolDictionary

    monkeypatch.setenv("SYMSCORE_DATA_DIR", str(tmp_path))
    db = SymbolDictionary().db_path
    rows = [{"id": "same", "raw_label": s, "canonical": s} for s in ("pizz.", "arco")]
    original = json.dumps({"entries": rows}).encode()
    db.write_bytes(original)
    response = client.delete("/api/symbols/same")
    assert db.read_bytes() == original
    assert response.status_code == 400
    assert client.get("/api/theory").json()["dictionary_warning"]


def test_symbol_dictionary_respects_another_process_lock(tmp_path, monkeypatch):
    import json
    import subprocess
    import sys

    from symscore.symbol_dict import SymbolDictionary

    monkeypatch.setenv("SYMSCORE_DATA_DIR", str(tmp_path))
    db = SymbolDictionary().db_path
    original = json.dumps({"entries": []}).encode()
    db.write_bytes(original)
    lock_program = """
import os, sys
with open(sys.argv[1], "a+b") as f:
    f.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    print("locked", flush=True)
    sys.stdin.buffer.read(1)
"""
    body = {"raw_label": "S", "canonical": "sul tasto", "zh_meaning": "近指板"}
    with subprocess.Popen(
        [sys.executable, "-c", lock_program, str(db) + ".lock"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    ) as child:
        try:
            assert child.stdout.readline().strip() == b"locked"
            response = client.post("/api/symbols", json=body)
            assert db.read_bytes() == original
            assert response.status_code == 409
            assert client.delete('/api/symbols/reserved').status_code == 409
            assert child.poll() is None
        finally:
            child.stdin.close()
            child.wait(timeout=10)
    assert client.post("/api/symbols", json=body).status_code == 200
    assert len(SymbolDictionary().list_entries()) == 1


def test_late_rename_cannot_undo_a_newer_edit(tmp_path, monkeypatch):
    import importlib

    web = importlib.import_module("symscore.web.app")
    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    job = tmp_path / "inspect_13c3bfe9"
    job.mkdir()
    target = job / "score.musicxml"
    initial = build_orchestral_full_score()
    target.write_bytes(initial)
    rename = web.rename_parts
    args = {"job_id": job.name, "filename": target.name}
    pid = web.parse_musicxml(initial).find("part").get("id")
    finished = []

    def interleaved(source, names):
        edited = rename(source, names)
        if names[pid] == "Late edit":
            response = client.post("/api/editor/rename-parts", json={**args, "name_map": {pid: "Priority"}})
            finished.append(response.status_code)
        return edited

    monkeypatch.setattr(web, "rename_parts", interleaved)
    result = client.post("/api/editor/rename-parts", json={**args, "name_map": {pid: "Late edit"}})
    assert finished == [200]
    assert result.status_code == 409
    assert b"Priority" in target.read_bytes() and b"Late edit" not in target.read_bytes()
    assert len(list(job.glob("_history/*/rev_*.musicxml"))) == 1
    assert client.post("/api/editor/undo", json=args).status_code == 200
    assert target.read_bytes() == initial
    assert client.post("/api/editor/undo", json=args).status_code == 400


def test_failed_replacement_keeps_the_previous_undo_without_a_phantom_step(tmp_path, monkeypatch):
    import importlib
    web = importlib.import_module("symscore.web.app")
    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    job = tmp_path / "inspect_68f7a213"
    job.mkdir()
    target = job / "horn.musicxml"
    original = build_orchestral_full_score()
    target.write_bytes(original)
    args = {"job_id": job.name, "filename": target.name}
    name = lambda text: {**args, "name_map": {"P1": text}}
    with TestClient(app, raise_server_exceptions=False) as local:
        endpoint = "/api/editor/rename-parts"
        assert local.post(endpoint, json=name("Good edit")).status_code == 200
        good = target.read_bytes()
        assert b"Good edit" in good
        write = web._write_score
        attempted = []

        def blocked(path, data):
            if path == target:
                attempted.append(path)
                raise PermissionError("read-only test score")
            write(path, data)

        with monkeypatch.context() as patch:
            patch.setattr(web, "_write_score", blocked)
            assert local.post(endpoint, json=name("Failed edit")).status_code >= 400
        assert attempted == [target] and target.read_bytes() == good
        assert local.post("/api/editor/undo", json=args).status_code == 200
        assert target.read_bytes() == original
        assert local.post("/api/editor/undo", json=args).status_code == 400


def test_undo_refuses_to_erase_newer_content_outside_the_editor(tmp_path, monkeypatch):
    import importlib
    web = importlib.import_module("symscore.web.app")
    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    job = tmp_path / "inspect_785ebb15"
    job.mkdir()
    target = job / "strings.musicxml"
    initial = build_orchestral_full_score()
    target.write_bytes(initial)
    args = {"job_id": job.name, "filename": target.name}
    reply = client.post("/api/editor/rename-parts", json={**args, "name_map": {"P1": "Desk A"}})
    assert reply.status_code == 200
    current = target.read_bytes()
    assert b"Desk A" in current
    external = current.replace(b"Desk A", b"Desk B")
    target.write_bytes(external)
    assert client.post("/api/editor/undo", json=args).status_code == 409
    assert target.read_bytes() == external
    target.write_bytes(current)
    assert client.post("/api/editor/undo", json=args).status_code == 200
    assert target.read_bytes() == initial


def test_exports_never_replace_other_scores_or_original_scan(tmp_path, monkeypatch):
    import importlib
    web = importlib.import_module("symscore.web.app")
    render = importlib.import_module("symscore.render")
    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    job = tmp_path / "inspect_16334389"
    job.mkdir()
    target = job / "Desk.musicxml"
    target.write_bytes(build_orchestral_full_score())
    args = {"job_id": job.name, "filename": target.name}
    for name in ("Desk.mscz", "Desk.pdf", "Desk_ms4.pdf"):
        (job / name).write_bytes(b"PREVIOUS ANNOTATIONS")
    calls = []

    def convert(source, out, **kw):
        calls.append(out.suffix)
        assert source.read_bytes() == target.read_bytes()
        out.write_bytes(b"TEST EXPORT")
        return out

    monkeypatch.setattr(web, "convert_with_musescore", convert)
    monkeypatch.setattr(render, "export_musicxml_to_pdf", convert)
    paths = []
    for endpoint in ("export-mscz", "export-pdf", "export-ms4-pdf"):
        reply = client.post("/api/" + endpoint, json=args)
        assert reply.status_code == 200
        paths.append(reply.json()["download_url"])
        assert client.get(paths[-1]).content == b"TEST EXPORT"
    assert calls == [".mscz", ".pdf", ".pdf"] and len(set(paths)) == 3
    for name in ("Desk.mscz", "Desk.pdf", "Desk_ms4.pdf"):
        assert (job / name).read_bytes() == b"PREVIOUS ANNOTATIONS"


def test_stale_editor_cannot_overwrite_an_already_saved_edit_or_undo_it(tmp_path, monkeypatch):
    import importlib
    web = importlib.import_module("symscore.web.app")
    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    xml = build_orchestral_full_score()
    view = client.post("/api/inspect", files={"file": ("Brahms.musicxml", xml)}).json()
    base = {k: view[k] for k in ("job_id", "filename")}
    target = {**base, "part_id": "P1", "measure": "1"}
    old = client.get("/api/editor/measure", params=target).json()
    assert old.get("revision") and old["revision"] == view["revision"]
    original = old["revision"]
    before = {**base, "revision": original}
    newer = client.post("/api/editor/rename-parts", json={**before, "name_map": {"P1": "Solo horn"}})
    assert newer.status_code == 200 and newer.json()["revision"] != original
    for action, body in [
        ("rename-parts", {**before, "name_map": {"P1": "Stale"}}),
        ("update-measure", {**target, "revision": original, "notes": old["notes"]}),
        ("undo", before),
    ]:
        res = client.post(f"/api/editor/{action}", json=body)
        assert res.status_code == 409, res.text[:100]
    assert b"Solo horn" in client.get(view["download_url"]).content
    res = client.post("/api/editor/undo", json={**base, "revision": newer.json()["revision"]})
    assert res.status_code == 200 and res.json()["revision"] == original
    assert client.get(view["download_url"]).content == xml


def test_unchanged_name_does_not_add_an_undo_step_or_discard_invalid_draft(tmp_path, monkeypatch):
    import importlib
    web = importlib.import_module("symscore.web.app")
    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    source = build_orchestral_full_score()
    loaded = client.post("/api/inspect", files={"file": ("A.musicxml", source)}).json()
    base = {k: loaded[k] for k in ("job_id","filename")}
    for i in range(2):
        res = client.post("/api/editor/rename-parts", json={**base, "name_map": {"P1": "Solo horn"}})
        assert res.status_code == 200 and res.json()["changed"] == (i == 0)
    for fields in [{"P1": "   "}, {"Missing": "New"}]:
        res = client.post("/api/editor/rename-parts", json={**base, "name_map": fields})
        assert res.status_code == 400
    assert client.post("/api/editor/undo", json=base).status_code == 200
    assert client.get(loaded["download_url"]).content == source
    assert client.post("/api/editor/undo", json=base).status_code == 400


def test_status_and_theory_endpoints() -> None:
    r1 = client.get("/api/status")
    assert r1.status_code == 200
    d1 = r1.json()
    assert "engines" in d1
    assert isinstance(d1["sample_pdfs"], list)

    r2 = client.get("/api/theory")
    assert r2.status_code == 200
    d2 = r2.json()
    assert len(d2["instruments"]) >= 25
    assert len(d2["multilingual_markings"]) >= 25

    r3 = client.get("/")
    assert r3.status_code == 200
    assert "Symphony Score Studio" in r3.text


def test_split_then_merge_then_transpose_and_jianpu_via_api() -> None:
    full_xml = build_orchestral_full_score()

    # 1. Inspect
    r_ins = client.post(
        "/api/inspect",
        files={"file": ("sym.musicxml", full_xml, "application/xml")},
    )
    assert r_ins.status_code == 200
    ins = r_ins.json()
    assert ins["validation"]["valid"] is True
    assert len(ins["validation"]["parts"]) == 5

    # 2. Split reusing job_id with divisi split
    r_spl = client.post(
        "/api/split",
        data={
            "job_id": ins["job_id"],
            "source_filename": ins["filename"],
            "split_divisi": "true",
            "add_multirest": "true",
        },
    )
    assert r_spl.status_code == 200
    spl = r_spl.json()
    part_names = [p["part_name"] for p in spl["parts"]]
    assert "Violin I" in part_names
    assert "Violin II (1)" in part_names
    assert "Violin II (2)" in part_names

    # Download ZIP
    r_zip = client.get(spl["zip_url"])
    assert r_zip.status_code == 200
    assert len(r_zip.content) > 200

    # 3. Merge Horn + Violin I (with cues) in Concert C-score mode
    horn_item = next(p for p in spl["parts"] if p["part_name"] == "Horn in F")
    horn_xml = client.get(horn_item["download_url"]).content
    v1_cue_xml = build_violin_part_with_cues("Violin I")

    r_mrg = client.post(
        "/api/merge",
        files=[
            ("files", ("v1.musicxml", v1_cue_xml, "application/xml")),
            ("files", ("horn.musicxml", horn_xml, "application/xml")),
        ],
        data={
            "title": "API Merged Score",
            "score_mode": "concert",
            "strip_cues": "true",
            "orchestral_sort": "true",
        },
    )
    assert r_mrg.status_code == 200
    mrg = r_mrg.json()
    assert mrg["meta"]["ordered_parts"] == ["Horn in F", "Violin I"]
    assert mrg["meta"]["cues_stripped"] == 2
    assert mrg["validation"]["valid"] is True

    # 4. Transpose & Multilingual Markings
    r_tr = client.post(
        "/api/transpose",
        data={"job_id": ins["job_id"], "source_filename": ins["filename"], "interval": "M2"},
    )
    assert r_tr.status_code == 200
    assert r_tr.json()["validation"]["valid"] is True

    r_mk = client.post(
        "/api/markings",
        data={"job_id": ins["job_id"], "source_filename": ins["filename"], "mode": "annotate_zh"},
    )
    assert r_mk.status_code == 200
    assert len(r_mk.json()["changes"]) == 3

    # 5. Jianpu round-trip
    r_fjp = client.post(
        "/api/jianpu/to-musicxml",
        json={"text": "1=G 4/4\n| 5 3 2 1 | 2 - 5 - |", "part_name": "Violin I"},
    )
    assert r_fjp.status_code == 200
    fjp = r_fjp.json()
    assert fjp["validation"]["valid"] is True

    r_tjp = client.post(
        "/api/jianpu/from-musicxml",
        data={"job_id": fjp["job_id"], "source_filename": fjp["filename"], "mode": "movable"},
    )
    assert r_tjp.status_code == 200
    tjp = r_tjp.json()
    assert "<svg" in tjp["svg"]
    assert "1=G" in tjp["text"]
    assert tjp["png_url"]
    r_jpng = client.get(tjp["png_url"])
    assert r_jpng.status_code == 200
    assert r_jpng.content[:8] == b"\x89PNG\r\n\x1a\n"

    # 6. Native desktop preview-png endpoint renders crisp Verovio raster
    r_png = client.get(f"/api/jobs/{fjp['job_id']}/preview-png/{fjp['filename']}?page=1&dpi=150")
    assert r_png.status_code == 200
    assert r_png.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(r_png.content) > 5000


def test_derived_scores_reject_another_windows_revision(tmp_path, monkeypatch):
    import importlib
    web = importlib.import_module("symscore.web.app")
    renderer = importlib.import_module("symscore.render")
    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    view = client.post("/api/inspect", files={"file": ("Viola.musicxml", build_orchestral_full_score())}).json()
    old = {k: view[k] for k in ("job_id", "filename", "revision")}
    job = tmp_path / old["job_id"]
    score = job / old["filename"]
    data = score.read_bytes()
    edit = client.post("/api/editor/rename-parts", json={**old, "name_map": {"P1": "Cor solo"}})
    assert edit.status_code == 200 and edit.json()["revision"] != old["revision"]
    current = score.read_bytes()
    assert b"Cor solo" in current
    calls = []

    def convert(src, out, **kwargs):
        assert src == score
        calls.append(out)
        out.write_bytes(b"generated")
        score.write_bytes(data)
        return out

    monkeypatch.setattr(web, "convert_with_musescore", convert)
    monkeypatch.setattr(renderer, "export_musicxml_to_pdf", convert)
    statuses = {}
    for route, extra in [
        ("split", {}), ("transpose", {"interval": "M2"}), ("clef", {"target_clef": "alto"}),
        ("markings", {}), ("jianpu/from-musicxml", {"part_index": "3"}),
    ]:
        form = dict(job_id=job.name, source_filename=score.name, revision=old["revision"], **extra)
        statuses[route] = client.post("/api/" + route, data=form).status_code
    for route in ("export-pdf", "export-ms4-pdf", "export-mscz"):
        score.write_bytes(current)
        statuses[route] = client.post("/api/" + route, json=old).status_code
    score.write_bytes(current)
    statuses["file"] = client.get(view["download_url"], params={"revision": old["revision"]}).status_code
    statuses["preview"] = client.get(
        f"/api/jobs/{job.name}/preview-png/{score.name}", params={"revision": old["revision"]}
    ).status_code
    print("Stale revision responses", statuses)
    assert len(statuses) == 10 and set(statuses.values()) == {409} and not calls
    latest = {**old, "revision": edit.json()["revision"]}
    assert client.get(view["download_url"], params={"revision": latest["revision"]}).content == current
    for route in ("export-pdf", "export-ms4-pdf", "export-mscz"):
        score.write_bytes(current)
        assert client.post("/api/" + route, json=latest).status_code == 409
    assert [dest.suffix for dest in calls] == [".pdf", ".pdf", ".mscz"]


def test_pdf_audit_reports_unreadable_file():
    reply = TestClient(app, raise_server_exceptions=False).post(
        "/api/audit-pdf", files={"file": ("Suite.pdf", b"broken file")}
    )
    assert reply.status_code == 400 and "PDF" in reply.json()["detail"]
