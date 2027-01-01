"""Install a verified extension into a fresh directory. Never replace an existing pack."""
from __future__ import annotations

import os
import shutil
import stat
import sys
import uuid
import zipfile
from pathlib import Path, PurePosixPath


def install(pack: str, archive: Path, destination: Path) -> None:
    if os.name == "nt":
        requirements = {
            "handwritten_tier3_gguf": "engine/llama-mtmd-cli.exe",
            "audiveris_511": "Audiveris/Audiveris.exe",
            "orchestral_soundfont": "FluidR3Mono_GM.sf3",
        }
    else:
        requirements = {
            "handwritten_tier3_gguf": "engine/llama-mtmd-cli",
            "audiveris_511": "Audiveris/bin/Audiveris",
            "orchestral_soundfont": "FluidR3Mono_GM.sf3",
        }
    required = requirements[pack]
    font = pack == "orchestral_soundfont"
    target = destination / required if font else destination
    if target.exists() or target.is_symlink() or target.is_junction():
        raise FileExistsError("Existing files must be preserved")
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = target.with_name(f".incoming-{uuid.uuid4().hex}")
    with zipfile.ZipFile(archive) as zf:
        files = {}
        seen = set()
        total = 0
        for item in zf.infolist():
            path = PurePosixPath(item.filename)
            if (path.is_absolute() or not path.parts or "\\" in item.filename or ":" in item.filename
                    or any(part.endswith((" ", ".")) for part in path.parts)
                    or stat.S_ISLNK(item.external_attr >> 16) or str(path).casefold() in seen):
                raise ValueError("Invalid extension path")
            seen.add(str(path).casefold())
            if not item.is_dir():
                files[str(path)] = item
                total += item.file_size
        if total > 6 * 1024**3 or required not in files or not files[required].file_size:
            raise ValueError("Incomplete or unexpected extension")
        if font and len(files) != 1:
            raise ValueError("Unexpected font payload")
        if pack == "handwritten_tier3_gguf":
            models = [name for name in files if "/" not in name and name.endswith(".gguf") and files[name].file_size]
            if not (any(n.startswith("mmproj") for n in models) and any(not n.startswith("mmproj") for n in models)):
                raise ValueError("Missing model or projection")
        for name, item in files.items():
            output = stage if font else stage / name
            output.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(item) as src, output.open("xb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            if output.stat().st_size != item.file_size:
                raise ValueError("Incomplete extraction")
            if os.name != "nt":
                unix_mode = (item.external_attr >> 16) & 0o755
                if unix_mode & 0o111:
                    os.chmod(output, unix_mode | 0o644)
                elif not font and name == required:
                    os.chmod(output, 0o755)
    if target.exists():
        raise FileExistsError("Destination changed during extraction")
    stage.rename(target)


if __name__ == "__main__":
    install(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
