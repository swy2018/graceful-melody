"""Stage a 100% self-contained Windows desktop bundle for 云律谱台 (Yunlu Score) v0.1.0:
Flutter UI + NotoSansSC static CJK fonts + Rust core + embedded Python 3.12 +
ONNX OMR + Verovio C++ + Portable Audiveris 5.11 + Embedded Portable MuseScore 4.7.8,
then compile the bilingual Inno Setup 6 installer."""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STAGE_DIR = PROJECT_ROOT / "installer" / "stage"
DIST_DIR = PROJECT_ROOT / "dist"
ISS_PATH = PROJECT_ROOT / "installer" / "GracefulMelody.iss"
ISCC_EXE = Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe")

FLUTTER_RELEASE = PROJECT_ROOT / "flutter_app" / "build" / "windows" / "x64" / "runner" / "Release"
RUST_EXE = PROJECT_ROOT / "rust_core" / "target" / "release" / "symscore_rs.exe"
AUDIVERIS_DIR = PROJECT_ROOT / "tools" / "audiveris"
MUSESCORE_DIR = PROJECT_ROOT / "tools" / "musescore4_qa" / "MuseScore 4"
VENV_SITE = PROJECT_ROOT / ".venv" / "Lib" / "site-packages"

SKIP_PY_ROOT_DIRS = {"Doc", "include", "libs", "tcl", "Tools", "__pycache__"}
SKIP_PY_LIB_DIRS = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "__pycache__"}
SKIP_MS4_ROOT_DIRS = {"autobotscripts", "include", "wallpapers", "lib"}
KEEP_MS4_LOCALE_SUBSTRS = ("zh_cn", "zh_tw", "_en", "en_us", "en_gb")
KEEP_VEROVIO_DATA_DIRS = {"leipzig", "text"}
SKIP_SITE_PREFIXES = (
    "pytest",
    "_pytest",
    "pluggy",
    "iniconfig",
    "hypothesis",
    "ruff",
    "pip",
    "setuptools",
    "wheel",
    "pkg_resources",
    "matplotlib",
    "mpl_toolkits",
    "fonttools",
    "pygments",
    "networkx",
    "tzdata",
    "joblib",
    "scipy",
    "sklearn",
    "scikit_learn",
    "seaborn",
    "contourpy",
    "cycler",
    "kiwisolver",
    "pyparsing",
    "__pycache__",
)


def _find_base_python() -> Path:
    cfg = PROJECT_ROOT / ".venv" / "pyvenv.cfg"
    for line in cfg.read_text(encoding="utf-8").splitlines():
        if line.strip().lower().startswith("home"):
            _, val = line.split("=", 1)
            p = Path(val.strip())
            if (p / "python.exe").is_file():
                return p
    raise FileNotFoundError("Could not locate standalone Python home from .venv/pyvenv.cfg")


def _rmtree_force(path: Path) -> None:
    def _on_err(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    if path.exists():
        shutil.rmtree(path, onexc=_on_err)


def _copy_tree(src: Path, dst: Path, ignore_fn=None) -> None:
    _rmtree_force(dst)
    shutil.copytree(src, dst, ignore=ignore_fn, dirs_exist_ok=False)


def _ensure_utf8_bom(path: Path) -> None:
    """Inno Setup 6 requires UTF-8 BOM on non-ASCII .isl and license text files."""
    if not path.is_file():
        return
    raw = path.read_bytes()
    if not raw.startswith(b"\xef\xbb\xbf"):
        text = raw.decode("utf-8")
        path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))


def _require_legacy_recipe() -> None:
    """Do not combine the retired Flutter staging tree with a different Inno script."""
    import re

    text = ISS_PATH.read_text(encoding="utf-8-sig")
    source = re.search(r'(?im)^Source:\s*"([^"]+)"', text)
    name = re.search(r"(?im)^OutputBaseFilename\s*=\s*([^\r\n]+)", text)
    if (not source or source.group(1).replace("\\", "/") != "stage/*" or not name
            or name.group(1).strip() != "GracefulMelody-0.1.3-Setup-x64"):
        raise RuntimeError("The current Inno script is not for the legacy Flutter build. See build_installer_v2.py.")


def verify_staged() -> None:
    rust_dst = STAGE_DIR / "runtime" / "rust"
    py_dst = STAGE_DIR / "runtime" / "python"
    app_dst = STAGE_DIR / "runtime" / "app"
    ms4_exe = STAGE_DIR / "runtime" / "musescore4" / "bin" / "MuseScore4.exe"
    demo_xml = app_dst / "assets" / "demo_canon.musicxml"

    assert (STAGE_DIR / "graceful_melody.exe").is_file(), "Missing graceful_melody.exe in staged root"
    print("[7/7] Verifying isolated self-contained runtime (Rust + Python + Verovio + HOMR + Embedded MuseScore 4)...")
    r_chk = subprocess.run(
        [str(rust_dst / "symscore_rs.exe"), "health"],
        capture_output=True,
        text=True,
        check=True,
    )
    print("  Rust health:", r_chk.stdout.strip())

    assert ms4_exe.is_file(), f"Bundled MuseScore 4 executable missing: {ms4_exe}"

    with tempfile.TemporaryDirectory(prefix="yunlu_stage_verify_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        out_mscz = tmp_path / "verify_canon.mscz"

        clean_env = {
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "TEMP": str(tmp_path),
            "TMP": str(tmp_path),
            "PATH": str(py_dst) + ";" + str(py_dst / "DLLs") + r";C:\Windows\System32",
            "PYTHONHOME": str(py_dst),
            "PYTHONPATH": str(app_dst / "src"),
            "PYTHONUTF8": "1",
            "SYMSCORE_DATA_DIR": str(tmp_path / "userdata"),
            "APPDATA": str(tmp_path / "Roaming"),
            "LOCALAPPDATA": str(tmp_path / "Local"),
            "MUSESCORE_EXE": str(ms4_exe),
        }
        aud_bin = STAGE_DIR / "runtime" / "audiveris" / "Audiveris" / "Audiveris.exe"
        if aud_bin.is_file():
            clean_env["AUDIVERIS_EXE"] = str(aud_bin)

        p_chk = subprocess.run(
            [
                str(py_dst / "python.exe"),
                "-I",
                "-c",
                (
                    "import sys, time; from pathlib import Path; sys.path.insert(0, r'" + str(app_dst / "src") + "'); "
                    "t0 = time.perf_counter(); import symscore.web.app as web_app; boot_ms = (time.perf_counter() - t0) * 1000; "
                    "st = web_app.api_status(); "
                    "eng = st['engines']; "
                    "assert eng['homr_available'] is True, 'HOMR unavailable'; "
                    "assert eng['musescore_available'] is True, 'Bundled MS4 unavailable'; "
                    "assert 'runtime' in str(eng['musescore_exe']).lower(), f'MS4 not bundled: {eng[\"musescore_exe\"]}'; "
                    "import verovio, homr, rapidocr, pymupdf, lxml, fastapi, uvicorn; "
                    "from music21 import pitch, interval, key; assert pitch.Pitch('C4').transpose(interval.Interval('P5')).name == 'G'; "
                    "from symscore.render import render_musicxml_svgs, render_svg_to_png; "
                    "res = render_musicxml_svgs(Path(r'" + str(demo_xml) + "'), max_pages=1); "
                    "png_out = Path(r'" + str(tmp_path / 'preview.png') + "'); "
                    "render_svg_to_png(res['svgs'][0], png_out, dpi=150); "
                    "assert png_out.stat().st_size > 10000, 'PNG preview too small'; "
                    "from symscore.musescore import convert_with_musescore; "
                    "mscz = convert_with_musescore(Path(r'" + str(demo_xml) + "'), Path(r'" + str(out_mscz) + "')); "
                    "assert mscz.stat().st_size > 1000, 'MSCZ conversion empty'; "
                    "print('SELF_CONTAINED_OK', f'app_import_ms={boot_ms:.0f}', 'verovio=', res['verovio_version'], 'pages=', res['total_pages'], "
                    "'homr=', eng['homr_available'], 'audiveris=', eng['audiveris_available'], "
                    "'ms4_mscz_bytes=', mscz.stat().st_size)"
                ),
            ],
            env=clean_env,
            capture_output=True,
            text=True,
        )
        if p_chk.returncode != 0:
            print(p_chk.stdout)
            print(p_chk.stderr, file=sys.stderr)
            raise RuntimeError(f"Embedded runtime verification failed (rc={p_chk.returncode})")
        print("  Runtime health:", p_chk.stdout.strip())

    total_mb = sum(f.stat().st_size for f in STAGE_DIR.rglob("*") if f.is_file()) / (1024**2)
    ms4_locale = STAGE_DIR / "runtime" / "musescore4" / "locale"
    assert (ms4_locale / "languages.json").is_file(), (
        "Missing runtime/musescore4/locale/languages.json (required for Chinese UI in MS4!)"
    )
    assert (ms4_locale / "musescore_zh_CN.qm").is_file(), (
        "Missing runtime/musescore4/locale/musescore_zh_CN.qm"
    )
    print(f"Staged bundle verified cleanly: {total_mb:.1f} MB uncompressed -> {STAGE_DIR}")


def stage_bundle() -> None:
    _require_legacy_recipe()
    assert FLUTTER_RELEASE.is_dir(), f"Missing Flutter Release build: {FLUTTER_RELEASE}"
    assert RUST_EXE.is_file(), f"Missing Rust release exe: {RUST_EXE}"
    assert VENV_SITE.is_dir(), f"Missing venv site-packages: {VENV_SITE}"
    assert MUSESCORE_DIR.is_dir(), f"Missing portable MuseScore 4 directory: {MUSESCORE_DIR}"
    base_py = _find_base_python()
    print(f"[1/7] Base standalone Python: {base_py}")

    _rmtree_force(STAGE_DIR)
    STAGE_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Flutter Windows Release app -> root of STAGE_DIR
    print("[2/7] Copying Flutter Windows Release bundle (graceful_melody.exe + NotoSansSC + Win32 MS4 host)...")
    shutil.copytree(FLUTTER_RELEASE, STAGE_DIR, dirs_exist_ok=True)

    sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    for dll in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll"):
        src_dll = sys32 / dll
        dst_dll = STAGE_DIR / dll
        if src_dll.is_file() and not dst_dll.is_file():
            shutil.copy2(src_dll, dst_dll)

    # 2. Rust native core
    print("[3/7] Copying Rust native engine (symscore_rs.exe)...")
    rust_dst = STAGE_DIR / "runtime" / "rust"
    rust_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(RUST_EXE, rust_dst / "symscore_rs.exe")

    # 3. Embedded standalone Python + trimmed site-packages
    print("[4/7] Staging self-contained Python 3.12 runtime + ML/Verovio site-packages...")
    py_dst = STAGE_DIR / "runtime" / "python"

    def ignore_base_py(directory: str, names: list[str]) -> set[str]:
        d = Path(directory)
        ignored: set[str] = set()
        if d == base_py:
            ignored.update(n for n in names if n in SKIP_PY_ROOT_DIRS)
        if d == base_py / "Lib":
            ignored.update(n for n in names if n in SKIP_PY_LIB_DIRS)
        for n in names:
            if n == "__pycache__" or n.endswith(".pyc") or n.endswith(".pdb"):
                ignored.add(n)
        return ignored

    _copy_tree(base_py, py_dst, ignore_fn=ignore_base_py)

    site_dst = py_dst / "Lib" / "site-packages"
    site_dst.mkdir(parents=True, exist_ok=True)

    def ignore_site(directory: str, names: list[str]) -> set[str]:
        d = Path(directory)
        ignored: set[str] = set()
        if d == VENV_SITE:
            for n in names:
                low = n.lower()
                if any(low.startswith(pref) for pref in SKIP_SITE_PREFIXES) or low.endswith(".pth"):
                    ignored.add(n)
        # Drop 7,100+ unused music21 corpus data subdirectories (~73 MB) while keeping .py modules
        if d == VENV_SITE / "music21" / "corpus":
            for n in names:
                if (d / n).is_dir():
                    ignored.add(n)
        # Drop 3,940 tiny 380-byte historical Scala .scl files under music21/scale/scala/scl (keep __init__.py!)
        if d == VENV_SITE / "music21" / "scale" / "scala" / "scl":
            for n in names:
                if not n.endswith(".py"):
                    ignored.add(n)
        # Drop alternate Verovio font SVG packs (~2,005 tiny files), keeping default Leipzig + text
        if d == VENV_SITE / "verovio" / "data":
            for n in names:
                if (d / n).is_dir() and n.lower() not in KEEP_VEROVIO_DATA_DIRS:
                    ignored.add(n)
        for n in names:
            low = n.lower()
            if n == "__pycache__" or low.endswith((".pyc", ".pdb", ".pyi")):
                ignored.add(n)
            elif n in ("tests", "test") and "music21" not in str(d).lower():
                ignored.add(n)
        return ignored

    _copy_tree(VENV_SITE, site_dst, ignore_fn=ignore_site)

    # Pack Python stdlib (Lib/*.py excluding site-packages) into a single python312.zip for faster install & boot!
    import zipfile

    py_ver_tag = f"python{sys.version_info.major}{sys.version_info.minor}"
    stdlib_zip = py_dst / f"{py_ver_tag}.zip"
    lib_dir = py_dst / "Lib"
    packed = 0
    with zipfile.ZipFile(stdlib_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(lib_dir.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(lib_dir)
            if rel.parts[0] == "site-packages":
                continue
            zf.write(item, rel.as_posix())
            packed += 1
    for child in list(lib_dir.iterdir()):
        if child.name == "site-packages":
            continue
        if child.is_dir():
            _rmtree_force(child)
        else:
            child.unlink()
    print(f"  Packed {packed} Python stdlib files -> {stdlib_zip.name} ({stdlib_zip.stat().st_size / (1024**2):.1f} MB)")

    # 4. Application backend source, orchestral theory DB, demo score (.musicxml + pre-built .mscz) & Audiveris
    print("[5/7] Staging symscore backend, orchestral theory DB, demo score & portable Audiveris...")
    app_dst = STAGE_DIR / "runtime" / "app"
    app_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT_ROOT / "pyproject.toml", app_dst / "pyproject.toml")
    _copy_tree(
        PROJECT_ROOT / "src",
        app_dst / "src",
        ignore_fn=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    # Pre-compile .opt-1.pyc ONLY for fast-boot core packages (huge cold-start speedup, minimal file count)
    boot_pkgs = [
        app_dst / "src",
        *[
            site_dst / pkg
            for pkg in ("fastapi", "starlette", "pydantic", "uvicorn", "anyio", "h11", "click", "sniffio", "typing_extensions", "annotated_types")
            if (site_dst / pkg).is_dir()
        ],
    ]
    subprocess.run(
        [str(py_dst / "python.exe"), "-O", "-m", "compileall", "-q", *[str(p) for p in boot_pkgs]],
        check=False,
    )
    (app_dst / "knowledge").mkdir(exist_ok=True)
    shutil.copy2(PROJECT_ROOT / "knowledge/orchestral_theory.json", app_dst / "knowledge")
    (app_dst / "models").mkdir(exist_ok=True)
    assets_dst = app_dst / "assets"
    assets_dst.mkdir(exist_ok=True)
    for demo_name in ("demo_canon.musicxml", "demo_canon.mscz"):
        demo_src = PROJECT_ROOT / "assets" / demo_name
        if demo_src.is_file():
            shutil.copy2(demo_src, assets_dst / demo_name)

    if AUDIVERIS_DIR.is_dir():
        _copy_tree(AUDIVERIS_DIR, STAGE_DIR / "runtime" / "audiveris")

    # 5. Built-in Portable MuseScore 4.7.8 (pruning unused foreign locales & 43MB static .lib!)
    print("[6/7] Staging built-in Portable MuseScore 4.7.8 (pruning unused locales & static .lib)...")

    def ignore_ms4(directory: str, names: list[str]) -> set[str]:
        d = Path(directory)
        ignored: set[str] = set()
        if d == MUSESCORE_DIR:
            ignored.update(n for n in names if n in SKIP_MS4_ROOT_DIRS)
        if d in (MUSESCORE_DIR / "locale", MUSESCORE_DIR / "translations"):
            for n in names:
                low = n.lower()
                # Always keep metadata files like languages.json so MS4 LanguagesService loads zh_CN!
                if low.endswith(".json"):
                    continue
                if not any(tok in low for tok in KEEP_MS4_LOCALE_SUBSTRS):
                    ignored.add(n)
        for n in names:
            if n.endswith((".pdb", ".lib")):
                ignored.add(n)
        return ignored

    _copy_tree(MUSESCORE_DIR, STAGE_DIR / "runtime" / "musescore4", ignore_fn=ignore_ms4)

    verify_staged()


def compile_installer() -> Path:
    _require_legacy_recipe()
    assert ISCC_EXE.is_file(), f"Inno Setup compiler not found at {ISCC_EXE}"
    assert ISS_PATH.is_file(), f"Missing .iss script at {ISS_PATH}"

    for txt in (
        PROJECT_ROOT / "installer" / "ChineseSimplified.isl",
        PROJECT_ROOT / "installer" / "LICENSE_ZH.txt",
        PROJECT_ROOT / "installer" / "LICENSE_EN.txt",
    ):
        _ensure_utf8_bom(txt)

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Compiling Graceful Melody v0.1.3 bilingual Inno Setup installer with {ISCC_EXE}...")
    res = subprocess.run([str(ISCC_EXE), str(ISS_PATH)], capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stdout)
        print(res.stderr, file=sys.stderr)
        raise RuntimeError(f"ISCC failed with code {res.returncode}")
    installer_exe = DIST_DIR / "GracefulMelody-0.1.3-Setup-x64.exe"
    assert installer_exe.is_file(), "Installer exe was not produced"
    print(f"SUCCESS: {installer_exe} ({installer_exe.stat().st_size / (1024**2):.1f} MB)")
    return installer_exe


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-stage", action="store_true")
    ns = ap.parse_args()
    _require_legacy_recipe()
    if ns.skip_stage:
        verify_staged()
    else:
        stage_bundle()
    compile_installer()
