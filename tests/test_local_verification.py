"""Local component checks only. No staging, publishing, installation or network access."""
import ast
import io
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from installer import build_extensions_packs as packs
from installer import build_installer_v2 as verifier


def test_required_engines_stay_required_under_optimization():
    code = """
import runpy, sys
check = runpy.run_path(sys.argv[1])["_check_native_engines"]
for a, b in [(False, False), (False, True), (True, False), ('false', True)]:
    try:
        check(dict(homr_available=a, musescore_available=b))
    except RuntimeError:
        continue
    raise RuntimeError("accepted a missing engine")
check(dict(homr_available=True, musescore_available=True))
print('PASS verified four missing or invalid configurations and a healthy pair')
"""
    run = subprocess.run([sys.executable, "-I", "-O", "-c", code, verifier.__file__],
                         capture_output=True, text=True, check=True, timeout=15)
    assert "PASS verified four" in run.stdout
    print(run.stdout.strip())


def test_qt_sync_once_keeps_full_translation_and_fills_stubs(tmp_path):
    module = ast.parse(Path(verifier.__file__).read_text(encoding="utf8"))
    assert sum(isinstance(n, ast.FunctionDef) and n.name == "sync_qt_translations" for n in module.body) == 1
    translations = tmp_path / "translations"
    translations.mkdir()
    name = "qt_zh_CN.qm"
    complete = b"translation" * 150
    (translations / name).write_bytes(complete)
    verifier.sync_qt_translations(tmp_path)
    dest = tmp_path / "locale" / name
    assert dest.read_bytes() == complete
    dest.write_bytes(b"stub")
    verifier.sync_qt_translations(tmp_path)
    assert dest.read_bytes() == complete
    (translations / name).write_bytes(b"short")
    verifier.sync_qt_translations(tmp_path)
    assert dest.read_bytes() == complete


def test_font_payload_reuses_the_exact_cached_file(tmp_path, monkeypatch):
    def no_network(*_args, **_kw):
        pytest.fail("should not download an available font")

    monkeypatch.setattr(packs.urllib.request, "build_opener", no_network)
    data = b"sfbk" + bytes(510_000)
    valid = b"RIFF" + len(data).to_bytes(4, "little") + data
    expected = tmp_path / "FluidR3Mono_GM.sf3"
    expected.write_bytes(valid)
    extra = tmp_path / "Personal.sf2"
    extra.write_bytes(b"unrelated")
    assert packs._soundfont_source(tmp_path) == expected
    memory = io.BytesIO()
    with zipfile.ZipFile(memory, "w") as archive:
        packs._add_soundfont(archive, expected)
    with zipfile.ZipFile(memory) as archive:
        assert archive.namelist() == [expected.name] and archive.read(expected.name) == valid
    expected.write_bytes(valid[:-1])
    with pytest.raises(ValueError):
        packs._soundfont_source(tmp_path)
    assert extra.read_bytes() == b"unrelated" and expected.read_bytes() == valid[:-1]


def test_legacy_recipe_cannot_build_the_native_stage(tmp_path, monkeypatch):
    from installer import build_installer as legacy

    with pytest.raises(RuntimeError, match="build_installer_v2"):
        legacy._require_legacy_recipe()
    recipe = tmp_path / "legacy.iss"
    monkeypatch.setattr(legacy, "ISS_PATH", recipe)
    recipe.write_text('Source: "stage\\*"; DestDir: "{app}"\n'
                      'OutputBaseFilename=GracefulMelody-0.1.3-Setup-x64\n', encoding="utf8")
    legacy._require_legacy_recipe()
    recipe.write_text('Source: "stage_v2\\*"; DestDir: "{app}"\n'
                      'OutputBaseFilename=GracefulMelody-0.1.3-Setup-x64\n', encoding="utf8")
    with pytest.raises(RuntimeError, match="legacy Flutter"):
        legacy._require_legacy_recipe()


def test_qa_rejects_a_player_without_test_profile_support(tmp_path, monkeypatch):
    import os
    import symscore.musescore as ms

    paths = {k: Path(os.environ[k]) for k in ("GRACEFUL_MELODY_SELFTEST_DIR", "SYMSCORE_DATA_DIR",
                                             "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")}
    assert all(p.is_absolute() and p.is_dir() for p in paths.values())
    assert len({p.parent for p in paths.values()}) == 1
    engine = tmp_path / "MuseScore4.exe"
    engine.write_bytes(b"GRACEFUL_MELODY_SELFTEST_DIR")
    source = tmp_path / "score.musicxml"
    source.write_bytes(b"unchanged")
    monkeypatch.setattr(ms, "find_musescore", lambda: engine)
    attempts = []
    monkeypatch.setattr(ms.subprocess, "Popen", lambda *a, **k: attempts.append(a))
    with pytest.raises(RuntimeError, match="profile isolation"):
        ms.convert_with_musescore(source, tmp_path / "other.mscz")
    with pytest.raises(RuntimeError, match="profile isolation"):
        ms.open_in_musescore(source)
    assert not attempts and source.read_bytes() == b"unchanged"
    monkeypatch.delenv("GRACEFUL_MELODY_SELFTEST_DIR")
    assert ms.open_in_musescore(source)["launched"] and len(attempts) == 1


def test_smoke_check_rejects_a_different_server_even_with_python_optimization(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts/verify_all.py"
    fake = tmp_path / "other_service.py"
    fake.write_text("""
from http.server import BaseHTTPRequestHandler, HTTPServer
import sys, threading, json
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(ok=True,desktop_session="different")).encode())
server = HTTPServer(("127.0.0.1", int(sys.argv[-1])), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
sys.stdin.buffer.read()
""", encoding="utf8")
    code = "import runpy,sys; runpy.run_path(sys.argv[1])['check_workbench']([sys.executable,sys.argv[2]])"
    result = subprocess.run([sys.executable, "-I", "-O", "-c", code, str(script), str(fake)],
                            timeout=40, capture_output=True, text=True)
    assert result.returncode and "Unexpected service on the QA port" in result.stderr
    assert "GET /api/health" in result.stderr and "GET /api/status" not in result.stderr
