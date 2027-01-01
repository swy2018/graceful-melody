"""Package modular on-demand Extension Center ZIP packs + SHA-256 checksums for
丝竹雅韵 (Graceful Melody) v0.5.0:
  1. GracefulMelody-Ext-HandwrittenTier3-GGUF-v1.zip (Tier 4/3 Orchestral Handwritten GGUF + mmproj + Vulkan llama-mtmd-cli)
  2. GracefulMelody-Ext-Audiveris511-v1.zip (Portable Audiveris 5.11 + JRE)
  3. GracefulMelody-Ext-OrchestralSF-v1.zip (FluidR3Mono GM SF3)
"""

from __future__ import annotations

import hashlib
import urllib.request
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = REPO_ROOT / "dist_extensions"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(2 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_sha(path: Path) -> Path:
    hex_digest = _sha256_file(path)
    sha_p = path.with_name(path.name + ".sha256")
    sha_p.write_text(f"{hex_digest}  {path.name}\n", encoding="utf-8")
    print(f"  [OK] {path.name} ({path.stat().st_size / (1024**2):.1f} MB) SHA256={hex_digest[:16]}...")
    return sha_p


def _zip_dir(src_dir: Path, out_zip: Path, *, compress: int = zipfile.ZIP_DEFLATED, level: int = 3) -> None:
    if out_zip.exists():
        out_zip.unlink()
    with zipfile.ZipFile(out_zip, "w", compression=compress, compresslevel=level if compress == zipfile.ZIP_DEFLATED else None) as zf:
        for item in sorted(src_dir.rglob("*")):
            if item.is_file():
                zf.write(item, item.relative_to(src_dir).as_posix())


SOUNDFONT_NAME = "FluidR3Mono_GM.sf3"
SOUNDFONT_URL = "https://github.com/musescore/MuseScore/raw/v3.6.2/share/sound/" + SOUNDFONT_NAME


def _check_font(data: bytes) -> None:
    # SF3 shares the RIFF/sfbk container. Never package an HTML reply or
    # a truncated download under the expected SoundFont filename.
    if (len(data) < 500_000 or data[:4] != b"RIFF" or data[8:12] != b"sfbk"
            or int.from_bytes(data[4:8], "little") != len(data) - 8):
        raise ValueError("Expected an intact FluidR3Mono_GM.sf3 SoundFont")


def _soundfont_source(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / SOUNDFONT_NAME
    if source.is_file():
        _check_font(source.read_bytes())
        return source
    request = urllib.request.Request(SOUNDFONT_URL, headers={"User-Agent": "GracefulMelody/0.5.0"})
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with direct.open(request, timeout=60) as response:
        data = response.read()
    _check_font(data)
    with source.open("xb") as output:
        output.write(data)
    return source


def _add_soundfont(archive: zipfile.ZipFile, source: Path) -> None:
    if source.name != SOUNDFONT_NAME:
        raise ValueError("Unsupported SoundFont for this pack")
    data = source.read_bytes()
    _check_font(data)
    archive.writestr(SOUNDFONT_NAME, data)


def build_all() -> list[Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    produced: list[Path] = []

    # 1. Tier 3 90.05% Handwritten GGUF + Vulkan Engine Pack
    gguf_src = REPO_ROOT / "models" / "handwritten_omr_gguf"
    if gguf_src.is_dir() and any(gguf_src.glob("*.gguf")):
        print("[1/3] Packing Tier 3 90.05% Handwritten GGUF + Vulkan Engine...")
        z1 = OUT_DIR / "GracefulMelody-Ext-HandwrittenTier3-GGUF-v1.zip"
        # GGUF is already quantized binary — ZIP_STORED zips 1.4GB in ~3 seconds with zero CPU waste!
        _zip_dir(gguf_src, z1, compress=zipfile.ZIP_STORED)
        produced.extend([z1, _write_sha(z1)])
    else:
        print("[1/3] SKIP Tier 3 GGUF pack (models/handwritten_omr_gguf not ready yet)")

    # 2. Audiveris 5.11 Portable Pack
    aud_src = REPO_ROOT / "tools" / "audiveris"
    if aud_src.is_dir() and any(aud_src.iterdir()):
        print("[2/3] Packing Audiveris 5.11 Dual-Engine Printed OMR Pack...")
        z2 = OUT_DIR / "GracefulMelody-Ext-Audiveris511-v1.zip"
        _zip_dir(aud_src, z2, compress=zipfile.ZIP_DEFLATED, level=4)
        produced.extend([z2, _write_sha(z2)])
    else:
        print("[2/3] SKIP Audiveris pack (tools/audiveris not found)")

    # Only the SF3 named in the installer contract is eligible. Other
    # files in the staging folder may belong to the user.
    print("[3/3] Checking the FluidR3Mono GM SoundFont...")
    sf_file = _soundfont_source(OUT_DIR / "_sf_stage")
    z3 = OUT_DIR / "GracefulMelody-Ext-OrchestralSF-v1.zip"
    with zipfile.ZipFile(z3, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=4) as archive:
        _add_soundfont(archive, sf_file)
    produced.extend([z3, _write_sha(z3)])

    print(f"=== EXTENSION PACKS READY: {len(produced)} files in {OUT_DIR} ===")
    return produced


if __name__ == "__main__":
    build_all()
