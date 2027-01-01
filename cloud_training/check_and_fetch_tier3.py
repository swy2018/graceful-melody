"""Check Google Colab Tier 3 training progress via colab-cli, download completed LoRA weights,
install them into both dev and installed Symphony Score Studio directories, and release the VM."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

COLAB_EXE = Path(shutil.which("colab") or (Path.home() / ".local" / "bin" / "colab.exe"))
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEV_MODEL_DIR = PROJECT_ROOT / "models" / "handwritten_omr"
INSTALLED_MODEL_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "GracefulMelody" / "UserData" / "models" / "handwritten_omr"


def _run(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run([str(COLAB_EXE), *args], capture_output=True, text=True, check=check)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", "-s", default="symscore_t4_probe")
    parser.add_argument("--auto-stop", action="store_true", help="Stop Colab VM after downloading completed model")
    args = parser.parse_args()

    st = _run(["status", "-s", args.session], check=False)
    print(st.stdout.strip() or st.stderr.strip())

    with tempfile.TemporaryDirectory() as td:
        tmp_status = Path(td) / "status.json"
        dl = _run(["download", "-s", args.session, "/content/tier3_work/status.json", str(tmp_status)], check=False)
        if not tmp_status.is_file():
            print("Status file not found yet:", dl.stderr.strip())
            return
        info = json.loads(tmp_status.read_text(encoding="utf-8"))
        print(json.dumps(info, ensure_ascii=False, indent=2))

        if info.get("phase") == "completed":
            zip_local = Path(td) / "symscore_tier3_lora.zip"
            print("Training completed! Downloading LoRA bundle...")
            _run(["download", "-s", args.session, "/content/tier3_work/symscore_tier3_lora.zip", str(zip_local)])
            for target in (DEV_MODEL_DIR, INSTALLED_MODEL_DIR):
                if target.parent.parent.exists() or target == DEV_MODEL_DIR:
                    if target.exists():
                        shutil.rmtree(target)
                    target.mkdir(parents=True, exist_ok=True)
                    with zipfile.ZipFile(zip_local, "r") as zf:
                        zf.extractall(target)
                    print(f"Installed Tier 3 handwritten LoRA weights -> {target}")
            if args.auto_stop:
                print(f"Releasing Colab VM session '{args.session}' to stop CCU billing...")
                _run(["stop", "-s", args.session], check=False)


if __name__ == "__main__":
    main()
