"""Cross-platform MuseScore 4 / Graceful Melody CLI auto-detection, headless conversion, and interactive launch."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path

_WINDOWS_CANDIDATES = (
    Path(r"C:\Program Files\MuseScore 4\bin\MuseScore4.exe"),
    Path(r"C:\Program Files (x86)\MuseScore 4\bin\MuseScore4.exe"),
    Path(r"D:\Program Files\MuseScore 4\bin\MuseScore4.exe"),
    Path(r"C:\Program Files\MuseScore 3\bin\MuseScore3.exe"),
)

_MACOS_SYSTEM_CANDIDATES = (
    Path("/Applications/GracefulMelody.app/Contents/MacOS/GracefulMelody"),
    Path("/Applications/MuseScore 4.app/Contents/MacOS/mscore"),
)


def _macos_candidates() -> tuple[Path, ...]:
    items = list(_MACOS_SYSTEM_CANDIDATES)
    try:
        home = Path.home()
    except RuntimeError:
        home = None
    if home is not None:
        items.extend((
            home / "Applications" / "GracefulMelody.app" / "Contents" / "MacOS" / "GracefulMelody",
            home / "Applications" / "MuseScore 4.app" / "Contents" / "MacOS" / "mscore",
        ))
    return tuple(items)

_SUPPORTED_MS4_LANGS = {"zh_CN", "zh_TW", "en", "ja", "ko", "fr", "de", "it", "es", "ru"}


def find_musescore() -> Path | None:
    """Locate MuseScore 4 (preferring bundled self-contained runtime over system installs)."""
    env_exe = os.environ.get("MUSESCORE_EXE")
    if env_exe and Path(env_exe).is_file():
        return Path(env_exe)

    # Prefer bundled self-contained runtime/musescore4, macOS .app bundle binary, or dev tools/musescore4_qa
    here = Path(__file__).resolve()
    for parent in here.parents:
        for rel in (
            Path("MacOS") / "GracefulMelody",
            Path("runtime") / "musescore4" / "bin" / "MuseScore4.exe",
            Path("musescore4") / "bin" / "MuseScore4.exe",
            Path("runtime") / "musescore4" / "MuseScore 4.app" / "Contents" / "MacOS" / "mscore",
        ):
            cand = parent / rel
            if cand.is_file():
                return cand
        qa_dir = parent / "tools" / "musescore4_qa"
        if qa_dir.is_dir():
            for exe in qa_dir.rglob("MuseScore4.exe"):
                return exe

    for cmd in ("GracefulMelody", "MuseScore4", "MuseScore4.exe", "mscore4", "mscore", "MuseScore3"):
        found = shutil.which(cmd)
        if found:
            return Path(found)

    candidates = _macos_candidates() if sys.platform == "darwin" else _WINDOWS_CANDIDATES
    for candidate in candidates:
        if candidate.is_file():
            return candidate

    # Check LocalAppData per-user installation
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        for sub in (
            Path(local_app) / "Programs" / "MuseScore 4" / "bin" / "MuseScore4.exe",
            Path(local_app) / "MuseScore 4" / "bin" / "MuseScore4.exe",
        ):
            if sub.is_file():
                return sub

    return None


def _check_test_profile(exe: Path) -> None:
    """A regular Windows installation ignores per-test APPDATA for Qt known folders."""
    if "GRACEFUL_MELODY_SELFTEST_DIR" not in os.environ or not exe.is_file():
        return
    import mmap

    profile = Path(os.environ["GRACEFUL_MELODY_SELFTEST_DIR"])
    if not profile.is_absolute() or not exe.stat().st_size:
        raise RuntimeError("An absolute QA profile and a development engine are required")
    with exe.open("rb") as program, mmap.mmap(program.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for marker_group in (
            (b"GRACEFUL_MELODY_SELFTEST_DIR",),
            (b"QSG_RHI_DISABLE_DISK_CACHE",),
            ("QtProfile/".encode("utf-16-le"), b"QtProfile/"),
            ("/Config/settings.ini".encode("utf-16-le"), b"/Config/settings.ini"),
        ):
            if not any(data.find(m) >= 0 for m in marker_group):
                raise RuntimeError("Set MUSESCORE_EXE to a Graceful Melody development build with Qt profile isolation")


def _output_snapshot(path: Path) -> tuple[int, int, int, int] | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _check_wave(path: Path) -> None:
    # MuseScore exports floating-point WAV as well as PCM. Check the RIFF
    # layout directly so both types work with older Python wave readers.
    size = path.stat().st_size
    with path.open("rb") as audio:
        header = audio.read(12)
        if header[:4] != b"RIFF" or header[8:] != b"WAVE" or int.from_bytes(header[4:8], "little") + 8 != size:
            raise ValueError("Incomplete WAV")
        fmt = data = False
        while audio.tell() + 8 <= size:
            name = audio.read(4)
            length = int.from_bytes(audio.read(4), "little")
            if audio.tell() + length > size:
                raise ValueError("Truncated WAV chunk")
            if name == b"fmt ":
                fmt = length >= 16
            if name == b"data":
                data = length > 0
            audio.seek(length + (length & 1), os.SEEK_CUR)
        if not fmt or not data or audio.tell() != size:
            raise ValueError("Incomplete WAV chunks")


def validate_conversion(staged: Path) -> None:
    ext = staged.suffix.lower()
    if ext in (".musicxml", ".xml"):
        from symscore.validator import parse_musicxml

        parse_musicxml(staged)
    elif ext == ".mscz":
        from lxml import etree as ET

        try:
            with zipfile.ZipFile(staged) as archive:
                projects = [entry for entry in archive.namelist()
                            if entry.lower().endswith(".mscx") and "/" not in entry]
                if len(projects) != 1 or archive.testzip() is not None:
                    raise ValueError("Missing or damaged MuseScore score")
                score = ET.fromstring(archive.read(projects[0]), parser=ET.XMLParser(resolve_entities=False))
                if score.tag != "museScore" or score.find("Score") is None:
                    raise ValueError("Missing MuseScore document")
        except (zipfile.BadZipFile, ET.XMLSyntaxError) as error:
            raise ValueError("Unreadable MuseScore project") from error
    elif ext == ".pdf":
        import pymupdf

        with staged.open("rb") as pdf:
            if pdf.read(5) != b"%PDF-":
                raise ValueError("Missing PDF header")
            pdf.seek(max(0, staged.stat().st_size - 1024))
            if not pdf.read().rstrip().endswith(b"%%EOF"):
                raise ValueError("Incomplete PDF")
        with pymupdf.open(staged) as doc:
            if not doc.is_pdf or doc.is_repaired or len(doc) < 1:
                raise ValueError("Empty or damaged score PDF")
    elif ext == ".wav":
        _check_wave(staged)


def convert_with_musescore(
    input_path: Path | str,
    output_path: Path | str,
    *,
    timeout_seconds: int = 120,
) -> Path:
    """Use MuseScore 4 CLI headlessly to convert .musicxml <-> .mscz / .pdf / .svg / .mid."""
    exe = find_musescore()
    if exe is None:
        raise FileNotFoundError(
            "MuseScore 4 executable not found. Install MuseScore 4 or set MUSESCORE_EXE."
        )
    _check_test_profile(exe)
    inp = Path(input_path).resolve()
    out = Path(output_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if inp == out or (inp.is_file() and out.is_file() and inp.samefile(out)):
        raise ValueError("Source and destination must differ")
    before = _output_snapshot(out)
    staged = out.with_name(f"{out.stem}.{uuid.uuid4().hex[:8]}{out.suffix}")
    proc = subprocess.run(
        [str(exe), "-o", str(staged), str(inp)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creation_flags,
        timeout=timeout_seconds,
        check=False,
    )
    if proc.returncode != 0 or not staged.is_file() or not staged.stat().st_size:
        raise RuntimeError(
            f"MuseScore CLI failed (exit {proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
        )
    validate_conversion(staged)
    if _output_snapshot(out) != before:
        raise RuntimeError("The output was changed during conversion. Choose a new destination.")
    staged.replace(out)
    return out


def configure_musescore_urtext(lang: str = "zh_CN") -> Path | None:
    """Customize MuseScore 4.7.8 appearance & startup so it blends seamlessly inside Yunlu Score:
    - Suppress splash screen, welcome dialog, and update prompts
    - Match Henle Urtext archival ivory paper (#FFFDF8) & warm canvas mat (#E5E0D4)
    - Sync UI language (zh_CN / en) with Yunlu Score's bilingual toggle
    """
    # Only an explicitly provisioned, app-owned profile may be configured.
    private_profile = os.environ.get("SYMSCORE_DATA_DIR")
    if not private_profile:
        return None
    ini_dir = Path(private_profile) / "ms4_profile"
    ini_dir.mkdir(parents=True, exist_ok=True)
    ini_path = ini_dir / "MuseScore4.ini"

    # Preserve existing unrelated sections/keys (e.g. [cloud] clientId)
    sections: dict[str, dict[str, str]] = {}
    cur_sec = ""
    if ini_path.is_file():
        for raw_line in ini_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith(";") or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                cur_sec = line[1:-1].strip()
                sections.setdefault(cur_sec, {})
            elif "=" in line:
                k, v = line.split("=", 1)
                sections.setdefault(cur_sec, {})[k.strip()] = v.strip()

    ui = sections.setdefault("ui", {})
    ui[r"application\startup\showSplashScreen"] = "false"
    ui[r"application\followSystemTheme"] = "false"
    ui[r"application\currentThemeCode"] = "light"
    ui[r"canvas\background\useColor"] = "true"
    ui[r"canvas\background\lightTheme_score_background_color"] = "#e5e0d4"
    ui[r"canvas\foreground\useColor"] = "true"
    ui[r"canvas\foreground\color"] = "#fffdf8"
    ui[r"canvas\scroll\verticalOrientation"] = "true"
    ui[r"canvas\zoomDefaultType"] = "1"
    ui[r"canvas\zoomDefaultLevel"] = "85"

    app_sec = sections.setdefault("application", {})
    app_sec["hasCompletedFirstLaunchSetup"] = "true"
    app_sec["welcomeDialogShowOnStartup"] = "false"
    app_sec["welcomeDialogLastShownVersion"] = "4.7.8"
    app_sec["checkForUpdate"] = "false"
    app_sec.pop(r"startup\modeStart", None)

    ms_sec = sections.setdefault("musesounds", {})
    ms_sec["checkForUpdate"] = "false"

    tel_sec = sections.setdefault("telemetry", {})
    tel_sec["allowUsageCollection"] = "false"

    tours_sec = sections.setdefault("tours", {})
    tours_sec["toursEnabled"] = "false"

    lang_sec = sections.setdefault("languages", {})
    cleaned_lang = (lang or "").strip()
    if cleaned_lang in _SUPPORTED_MS4_LANGS:
        lang_sec["language"] = cleaned_lang
    else:
        lang_sec["language"] = "zh_CN" if cleaned_lang.lower().startswith("zh") else "en"

    proj_sec = sections.setdefault("project", {})
    proj_sec["autoSaveEnabled"] = "true"
    proj_sec["autoSaveInterval"] = "1"

    lines: list[str] = []
    for sec, kv in sections.items():
        if sec:
            lines.append(f"[{sec}]")
        for k, v in kv.items():
            lines.append(f"{k}={v}")
        lines.append("")
    ini_path.write_text("\n".join(lines), encoding="utf-8")

    return ini_path


def open_in_musescore(file_path: Path | str) -> dict:
    """Open a .musicxml or .mscz file directly in MuseScore 4 for detailed engraving/editing."""
    exe = find_musescore()
    target = Path(file_path).resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Score file not found: {target}")
    if exe is None:
        raise FileNotFoundError(
            "MuseScore 4 executable not found on this PC. Export the .musicxml file and open it in MuseScore 4."
        )
    _check_test_profile(exe)
    subprocess.Popen([str(exe), str(target)])
    return {"launched": True, "musescore_exe": str(exe), "file": str(target)}
