"""Set up process-local scratch paths before application modules are imported."""
import os
from pathlib import Path
import tempfile

import pytest


def pytest_configure(config):
    env = pytest.MonkeyPatch()
    config.add_cleanup(env.undo)
    root = Path(tempfile.mkdtemp(prefix="scratch_pytest_", dir=Path(__file__).resolve().parents[1]))
    for key, name in {
        "SYMSCORE_DATA_DIR": "UserData", "GRACEFUL_MELODY_SELFTEST_DIR": "Native",
        "LOCALAPPDATA": "Local", "APPDATA": "Roaming", "TEMP": "Temp", "TMP": "Temp",
    }.items():
        dest = root / name
        dest.mkdir(exist_ok=True)
        env.setenv(key, str(dest))
    env.setattr(tempfile, "tempdir", str(root / "Temp"))
    if not os.environ.get("MUSESCORE_EXE") and os.environ.get("GRACEFUL_MELODY_QA_EXE"):
        env.setenv("MUSESCORE_EXE", os.environ["GRACEFUL_MELODY_QA_EXE"])
