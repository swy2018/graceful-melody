"""Stage & compile the lightweight commercial Windows installer for
丝竹雅韵 (Graceful Melody) v0.5.0 — Unified Native C++20/Qt6 Shell + MuseScore 4.7.8 Core
+ Rust Engine + Offline HOMR/Split/Jianpu + In-App Extension Center (Tier 3 GGUF / Audiveris / SF2).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NATIVE_INSTALL = Path(
    os.environ.get("GM_NATIVE_INSTALL", str(PROJECT_ROOT.parent / "gm_v2_native" / "install_release"))
)
STAGE_DIR = PROJECT_ROOT / "installer" / "stage_v2"
DIST_DIR = PROJECT_ROOT / "dist"
ISS_PATH = PROJECT_ROOT / "installer" / "GracefulMelody.iss"
ISCC_EXE = Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe")

RUST_EXE = PROJECT_ROOT / "rust_core" / "target" / "release" / "symscore_rs.exe"
AUDIVERIS_DIR = PROJECT_ROOT / "tools" / "audiveris"
MS4_LOCALE_SRC = PROJECT_ROOT / "tools" / "musescore4_qa" / "MuseScore 4"
VENV_SITE = PROJECT_ROOT / ".venv" / "Lib" / "site-packages"

SKIP_PY_ROOT_DIRS = {"Doc", "include", "libs", "tcl", "Tools", "__pycache__"}
SKIP_PY_LIB_DIRS = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "__pycache__"}
SKIP_NATIVE_ROOT_DIRS = {"autobotscripts", "include", "wallpapers", "lib"}
KEEP_LOCALE_SUBSTRS = (
    "zh_cn", "zh_tw", "_en", "en_us", "en_gb",
    "_ja", "ja_jp", "_ko", "ko_kr",
    "_fr", "fr_fr", "_de", "de_de",
    "_it", "it_it", "_es", "es_es",
    "_ru", "ru_ru",
)
KEEP_VEROVIO_DATA_DIRS = {"leipzig", "text"}
SKIP_SITE_PREFIXES = (
    "pytest", "_pytest", "pluggy", "iniconfig", "hypothesis", "ruff",
    "pip", "setuptools", "wheel", "pkg_resources", "matplotlib", "mpl_toolkits",
    "fonttools", "pygments", "networkx", "tzdata", "joblib", "scipy",
    "sklearn", "scikit_learn", "seaborn", "contourpy", "cycler", "kiwisolver",
    "pyparsing", "__pycache__",
)


FLUID_SF3_NAME = "FluidR3Mono_GM.sf3"
FLUID_SF3_SHA256 = "2aacd036d7058d40a371846ef2f5dc5f130d648ab3837fe2626591ba49a71254"
FLUID_SF3_URL = "https://github.com/musescore/MuseScore/raw/v3.6.2/share/sound/FluidR3Mono_GM.sf3"


def _ensure_bundled_fluid_soundfont() -> Path:
    """Locate or fetch verified official FluidR3Mono_GM.sf3 (~22.6 MB) for built-in bundling."""
    import urllib.request

    candidates: list[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(Path(local_app) / "GracefulMelody" / "UserData" / "soundfonts" / FLUID_SF3_NAME)
    candidates.append(PROJECT_ROOT / "dist_extensions" / FLUID_SF3_NAME)
    candidates.append(NATIVE_INSTALL / "sound" / FLUID_SF3_NAME)

    for cand in candidates:
        if cand.is_file() and hashlib.sha256(cand.read_bytes()).hexdigest() == FLUID_SF3_SHA256:
            return cand

    cache_dst = PROJECT_ROOT / "dist_extensions" / FLUID_SF3_NAME
    cache_dst.parent.mkdir(parents=True, exist_ok=True)
    print(f"  Downloading verified {FLUID_SF3_NAME} from official MuseScore v3.6.2...")
    req = urllib.request.Request(FLUID_SF3_URL, headers={"User-Agent": "GracefulMelody/1.0.0-beta3"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    got = hashlib.sha256(data).hexdigest()
    if got != FLUID_SF3_SHA256:
        raise RuntimeError(f"{FLUID_SF3_NAME} SHA-256 mismatch: expected {FLUID_SF3_SHA256}, got {got}")
    cache_dst.write_bytes(data)
    return cache_dst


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
    if not path.is_file():
        return
    raw = path.read_bytes()
    if not raw.startswith(b"\xef\xbb\xbf"):
        text = raw.decode("utf-8")
        path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))


def sync_qt_translations(stage: Path) -> None:
    (stage / "locale").mkdir(parents=True, exist_ok=True)
    # The Qt SDK locale may be a dependency-only stub. Prefer the complete catalog.
    for src in (stage / "translations").glob("qt_*.qm"):
        dest = stage / "locale" / src.name
        if not dest.exists() or (dest.stat().st_size < 1024 <= src.stat().st_size):
            shutil.copy2(src, dest)


def _check_native_engines(engines: dict) -> None:
    # Called by the outer verifier, even if Python is running with -O.
    for key in ("homr_available", "musescore_available"):
        if engines.get(key) is not True:
            raise RuntimeError(f"Required engine unavailable: {key}")


def verify_staged() -> None:
    exe = STAGE_DIR / "bin" / "GracefulMelody.exe"
    rust_exe = STAGE_DIR / "runtime" / "rust" / "symscore_rs.exe"
    py_dst = STAGE_DIR / "runtime" / "python"
    app_dst = STAGE_DIR / "runtime" / "app"
    demo_mscz = STAGE_DIR / "assets" / "demo_canon.mscz"

    source_exe = NATIVE_INSTALL.parent / "build_release" / "GracefulMelody.exe"
    if source_exe.is_file() and hashlib.sha256(source_exe.read_bytes()).digest() != hashlib.sha256(exe.read_bytes()).digest():
        raise RuntimeError("Staged native executable differs from the local build. Verify the installation tree.")
    if rust_exe.read_bytes() != RUST_EXE.read_bytes():
        raise RuntimeError("Staged Rust engine differs from the local build")
    if (app_dst / "knowledge" / "custom_symbols.json").exists():
        raise RuntimeError("Private symbol dictionary found in staging")
    # Negative leak guards: ensure no private models, training scripts, or legacy packages slip into staging
    forbidden_rel_dirs = (
        STAGE_DIR / "models",
        app_dst / "models",
        app_dst / "cloud_training",
        app_dst / "src" / "symphony_score_studio",
    )
    for bad_dir in forbidden_rel_dirs:
        if bad_dir.exists():
            raise RuntimeError(f"Forbidden private/legacy directory found in staging: {bad_dir}")
    for staged_file in STAGE_DIR.rglob("*"):
        if not staged_file.is_file():
            continue
        low = staged_file.name.lower()
        if low.endswith(".gguf") or any(tok in low for tok in ("custom_symbols.json", "tier4", "local_real", "build_local_")):
            raise RuntimeError(f"Forbidden private artifact found in staging: {staged_file}")
    for source in (PROJECT_ROOT / "src" / "symscore").rglob("*.py"):
        copy = app_dst / "src" / source.relative_to(PROJECT_ROOT / "src")
        if not copy.is_file() or source.read_bytes() != copy.read_bytes():
            raise RuntimeError(f"Missing or stale backend file: {copy}")
    if not (STAGE_DIR / "assets" / "app_logo.png").is_file():
        raise RuntimeError("Missing app logo")
    if not exe.is_file():
        raise RuntimeError(f"Missing native GracefulMelody.exe: {exe}")
    if not rust_exe.is_file():
        raise RuntimeError(f"Missing Rust engine: {rust_exe}")
    if not demo_mscz.is_file():
        raise RuntimeError(f"Missing bundled demo score: {demo_mscz}")
    if (STAGE_DIR / "locale" / "qt_zh_CN.qm").stat().st_size < 1024:
        raise RuntimeError("Missing full Chinese Qt translator")
    if not (STAGE_DIR / "locale" / "languages.json").is_file():
        raise RuntimeError("Missing locale/languages.json")
    if not (STAGE_DIR / "locale" / "musescore_zh_CN.qm").is_file():
        raise RuntimeError("Missing locale/musescore_zh_CN.qm")
    if not (app_dst / "knowledge" / "i18n" / "ui_strings.json").is_file():
        raise RuntimeError("Missing bundled knowledge/i18n/ui_strings.json")
    if not (STAGE_DIR / "sound" / "MS Basic.sf3").is_file():
        raise RuntimeError("Missing MS Basic.sf3 soundfont")

    print("[6/6] Verifying isolated self-contained runtime (Native GracefulMelody.exe + Rust + Python OMR/Split)...")
    r_chk = subprocess.run([str(rust_exe), "health"], capture_output=True, text=True, check=True)
    if json.loads(r_chk.stdout).get("status") != "ready":
        raise RuntimeError("Rust engine did not report ready")
    print("  Rust health:", r_chk.stdout.strip())

    # Test native GracefulMelody.exe CLI version / conversion without GUI
    v_chk = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=20)
    if v_chk.returncode or "1.0.0-beta3" not in (v_chk.stdout + v_chk.stderr):
        raise RuntimeError("Unexpected native version")
    print("  Native binary --version rc=", v_chk.returncode, v_chk.stdout.strip() or v_chk.stderr.strip())

    with tempfile.TemporaryDirectory(prefix="gm_v2_stage_verify_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        clean_env = {
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "TEMP": str(tmp_path),
            "TMP": str(tmp_path),
            "PATH": str(py_dst) + ";" + str(py_dst / "DLLs") + r";C:\Windows\System32",
            "PYTHONHOME": str(py_dst),
            "PYTHONPATH": str(app_dst / "src"),
            "PYTHONUTF8": "1",
            "APPDATA": str(tmp_path / "Roaming"),
            "LOCALAPPDATA": str(tmp_path / "Local"),
            "SYMSCORE_DATA_DIR": str(tmp_path / "userdata"),
            "MUSESCORE_EXE": str(exe),
        }
        aud_bin = STAGE_DIR / "runtime" / "audiveris" / "Audiveris" / "Audiveris.exe"
        if aud_bin.is_file():
            clean_env["AUDIVERIS_EXE"] = str(aud_bin)

        p_chk = subprocess.run(
            [
                str(py_dst / "python.exe"), "-I", "-O", "-c",
                (
                    "import json, sys, time; sys.path.insert(0, sys.argv[1]); "
                    "t0 = time.perf_counter(); import symscore.web.app as web_app; ms = (time.perf_counter()-t0)*1000; "
                    "st = web_app.api_status(); eng = st['engines']; "
                    "import verovio, homr, rapidocr, pymupdf, lxml, fastapi, uvicorn; "
                    "import symscore.web.desktop; "
                    "print(json.dumps({'engines': eng, 'import_ms': round(ms)}))"
                ),
                str(app_dst / "src"),
            ],
            env=clean_env,
            capture_output=True,
            text=True,
            encoding="utf8",
            errors="replace",
            timeout=90,
        )
        if p_chk.returncode != 0:
            print(p_chk.stdout)
            print(p_chk.stderr, file=sys.stderr)
            raise RuntimeError(f"Sidecar verification failed (rc={p_chk.returncode})")
        lines = p_chk.stdout.strip().splitlines()
        if not lines:
            raise RuntimeError("Missing sidecar health result")
        status = json.loads(lines[-1])
        _check_native_engines(status["engines"])
        print("  Sidecar health: V2_SIDECAR_OK", status["import_ms"], "ms")

    if not (STAGE_DIR / "sound" / FLUID_SF3_NAME).is_file():
        raise RuntimeError(f"Missing built-in {FLUID_SF3_NAME} in staged sound/ directory")
    total_mb = sum(f.stat().st_size for f in STAGE_DIR.rglob("*") if f.is_file()) / (1024**2)
    print(f"Staged lightweight v1.0.0-beta3 bundle verified cleanly: {total_mb:.1f} MB uncompressed -> {STAGE_DIR}")


def stage_bundle() -> None:
    if not (NATIVE_INSTALL / "bin" / "GracefulMelody.exe").is_file():
        raise RuntimeError(f"Missing native build install: {NATIVE_INSTALL}")
    if not RUST_EXE.is_file():
        raise RuntimeError(f"Missing Rust release exe: {RUST_EXE}")
    if not VENV_SITE.is_dir():
        raise RuntimeError(f"Missing venv site-packages: {VENV_SITE}")
    base_py = _find_base_python()
    print(f"[1/6] Staging native C++20/Qt6 GracefulMelody.exe from {NATIVE_INSTALL}...")

    _rmtree_force(STAGE_DIR)

    def ignore_native(directory: str, names: list[str]) -> set[str]:
        d = Path(directory)
        ignored: set[str] = set()
        if d == NATIVE_INSTALL:
            ignored.update(n for n in names if n in SKIP_NATIVE_ROOT_DIRS)
        # Drop unused Qt Quick Controls styles (app forces Fusion) to speed up install dramatically
        if d.name == "Controls" and d.parent.name == "Quick":
            for style_dir in ("Material", "Imagine", "Universal", "FluentWinUI3", "Windows"):
                if style_dir in names:
                    ignored.add(style_dir)
        for n in names:
            if n.endswith((".pdb", ".lib")):
                ignored.add(n)
        return ignored

    _copy_tree(NATIVE_INSTALL, STAGE_DIR, ignore_fn=ignore_native)

    # Copy MSVC CRT into bin/ if needed for clean-machine self-containment
    sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    for dll in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll"):
        src_dll = sys32 / dll
        dst_dll = STAGE_DIR / "bin" / dll
        if src_dll.is_file() and not dst_dll.is_file():
            shutil.copy2(src_dll, dst_dll)

    # Bundle verified FluidR3Mono_GM.sf3 alongside MS Basic.sf3 so both are auto-loaded in Mixer out of the box!
    fluid_src = _ensure_bundled_fluid_soundfont()
    (STAGE_DIR / "sound").mkdir(parents=True, exist_ok=True)
    shutil.copy2(fluid_src, STAGE_DIR / "sound" / FLUID_SF3_NAME)

    # Ensure verified zh_CN / zh_TW / en locales + languages.json + qt_zh_CN.qm + demo score are installed!
    print("[2/6] Staging verified Chinese & English Qt/MuseScore locales + demo score...")
    for sub in ("locale", "translations"):
        src_sub = MS4_LOCALE_SRC / sub
        dst_sub = STAGE_DIR / sub
        _rmtree_force(dst_sub)
        dst_sub.mkdir(parents=True, exist_ok=True)
        # Keep only zh_CN / zh_TW / en from native install translations first
        nat_sub = NATIVE_INSTALL / sub
        if nat_sub.is_dir():
            for f in nat_sub.iterdir():
                if not f.is_file():
                    continue
                low = f.name.lower()
                if low.endswith(".json") or any(tok in low for tok in KEEP_LOCALE_SUBSTRS):
                    shutil.copy2(f, dst_sub / f.name)
        if src_sub.is_dir():
            for f in src_sub.iterdir():
                if not f.is_file():
                    continue
                low = f.name.lower()
                if low.endswith(".json") or any(tok in low for tok in KEEP_LOCALE_SUBSTRS):
                    shutil.copy2(f, dst_sub / f.name)
    sync_qt_translations(STAGE_DIR)

    assets_root = STAGE_DIR / "assets"
    assets_root.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT_ROOT / "assets" / "brand" / "app_logo.png", assets_root / "app_logo.png")
    for demo_name in ("demo_canon.mscz", "demo_canon.musicxml"):
        src_demo = PROJECT_ROOT / "assets" / demo_name
        if src_demo.is_file():
            shutil.copy2(src_demo, assets_root / demo_name)

    # Rust native core
    print("[3/6] Copying Rust native engine (symscore_rs.exe)...")
    rust_dst = STAGE_DIR / "runtime" / "rust"
    rust_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(RUST_EXE, rust_dst / "symscore_rs.exe")

    # Self-contained Python sidecar (lazy-started ONLY for OMR / Split / Merge / Jianpu)
    print("[4/6] Staging lazy-load Python 3.12 OMR / Split-Merge / Jianpu runtime...")
    py_dst = STAGE_DIR / "runtime" / "python"

    def ignore_base_py(directory: str, names: list[str]) -> set[str]:
        d = Path(directory)
        ignored: set[str] = set()
        if d == base_py:
            ignored.update(n for n in names if n in SKIP_PY_ROOT_DIRS)
        if d == base_py / "Lib":
            ignored.update(n for n in names if n in SKIP_PY_LIB_DIRS)
        for n in names:
            if n == "__pycache__" or n.endswith((".pyc", ".pdb")):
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
        if d == VENV_SITE / "music21" / "corpus":
            for n in names:
                if (d / n).is_dir():
                    ignored.add(n)
        if d == VENV_SITE / "music21" / "scale" / "scala" / "scl":
            for n in names:
                if not n.endswith(".py"):
                    ignored.add(n)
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

    # Zip Python stdlib into python312.zip for blazing-fast install & extraction
    py_ver_tag = f"python{sys.version_info.major}{sys.version_info.minor}"
    stdlib_zip = py_dst / f"{py_ver_tag}.zip"
    lib_dir = py_dst / "Lib"
    with zipfile.ZipFile(stdlib_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(lib_dir.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(lib_dir)
            if rel.parts[0] == "site-packages":
                continue
            zf.write(item, rel.as_posix())
    for child in list(lib_dir.iterdir()):
        if child.name == "site-packages":
            continue
        if child.is_dir():
            _rmtree_force(child)
        else:
            child.unlink()

    # Backend source + knowledge DB (Heavy Audiveris 175MB & Tier 3 1.4GB GGUF live in In-App Extension Center!)
    print("[5/6] Staging lightweight symscore backend & orchestral theory DB (heavy packs served via Extension Center)...")
    app_dst = STAGE_DIR / "runtime" / "app"
    app_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT_ROOT / "pyproject.toml", app_dst / "pyproject.toml")
    _rmtree_force(app_dst / "src")
    (app_dst / "src").mkdir(parents=True, exist_ok=True)
    _copy_tree(
        PROJECT_ROOT / "src" / "symscore",
        app_dst / "src" / "symscore",
        ignore_fn=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    (app_dst / "knowledge").mkdir(exist_ok=True)
    shutil.copy2(PROJECT_ROOT / "knowledge" / "orchestral_theory.json", app_dst / "knowledge")
    i18n_src = PROJECT_ROOT / "knowledge" / "i18n"
    if i18n_src.is_dir():
        _copy_tree(i18n_src, app_dst / "knowledge" / "i18n")
    (app_dst / "assets").mkdir(exist_ok=True)
    for demo_name in ("demo_canon.musicxml", "demo_canon.mscz"):
        src_demo = PROJECT_ROOT / "assets" / demo_name
        if src_demo.is_file():
            shutil.copy2(src_demo, app_dst / "assets" / demo_name)

    verify_staged()


def compile_installer() -> Path:
    if not ISCC_EXE.is_file():
        raise RuntimeError(f"Inno Setup compiler not found at {ISCC_EXE}")
    if not ISS_PATH.is_file():
        raise RuntimeError(f"Missing .iss script at {ISS_PATH}")

    for txt in (
        PROJECT_ROOT / "installer" / "ChineseSimplified.isl",
        PROJECT_ROOT / "installer" / "LICENSE_ZH.txt",
        PROJECT_ROOT / "installer" / "LICENSE_EN.txt",
    ):
        _ensure_utf8_bom(txt)

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    print("Compiling Graceful Melody v1.0.0-beta3 lightweight commercial Inno Setup installer...")
    res = subprocess.run([str(ISCC_EXE), str(ISS_PATH)], capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stdout)
        print(res.stderr, file=sys.stderr)
        raise RuntimeError(f"ISCC failed with code {res.returncode}")

    installer_exe = DIST_DIR / "GracefulMelody-1.0.0-beta3-Setup-x64.exe"
    if not installer_exe.is_file():
        raise RuntimeError("Installer exe was not produced")

    # Optional Authenticode signing hook (uses SIGN_CERT_PFX_PATH / SIGN_CERT_THUMBPRINT if configured)
    sign_ps1 = PROJECT_ROOT / "installer" / "sign_artifact.ps1"
    if sign_ps1.is_file():
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(sign_ps1), "-TargetFile", str(installer_exe)],
            check=True,
        )
    elif os.environ.get("SIGN_CERT_PFX_PATH") or os.environ.get("SIGN_CERT_THUMBPRINT"):
        raise RuntimeError("Missing local signing helper")

    h = hashlib.sha256()
    with installer_exe.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    sha_hex = h.hexdigest()
    sha_path = DIST_DIR / f"{installer_exe.name}.sha256"
    sha_path.write_text(f"{sha_hex}  {installer_exe.name}\n", encoding="utf-8")

    print(f"SUCCESS: {installer_exe} ({installer_exe.stat().st_size / (1024**2):.1f} MB) SHA256={sha_hex}")
    return installer_exe


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-stage", action="store_true")
    ns = ap.parse_args()
    if ns.skip_stage:
        verify_staged()
    else:
        stage_bundle()
    compile_installer()
