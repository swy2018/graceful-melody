"""Wave 3 regression tests: safe workspace_runs pruning, lifespan isolation, temp XML cleanup, and 1280px TitleBar."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient

import symscore.web.app as web
from symscore.web.app import app, prune_workspace_runs


def _set_mtime(path: Path, ts: float) -> None:
    os.utime(path, (ts, ts))


def test_prune_workspace_runs_protects_exports_recent_transitive_percent_urls_and_active_jobs(tmp_path: Path) -> None:
    data_root = tmp_path / "UserData"
    runs_dir = data_root / "workspace_runs"
    exports_dir = data_root / "exports"
    runs_dir.mkdir(parents=True)
    exports_dir.mkdir(parents=True)

    now = 1_800_000_000.0
    old_ts = now - 30 * 86400.0
    recent_ts = now - 2 * 3600.0

    # 1. Protected via exports/omr_omr_deadbeef_piece.musicxml
    export_run = runs_dir / "omr_deadbeef"
    export_run.mkdir()
    (export_run / "page_001.png").write_bytes(b"PNG")
    _set_mtime(export_run, old_ts)
    (exports_dir / "omr_omr_deadbeef_piece.musicxml").write_text("<score-partwise/>", encoding="utf-8")

    # 2. Protected via recent_scores.json -> reviewed_score_Copy1 (mixed case!) -> transitive review.json
    #    with a malformed URL BEFORE a valid file:// URL containing literal '%20' (encoded as '%2520') + CJK!
    orig_scan_run = runs_dir / "omr_11223344"
    orig_scan_run.mkdir()
    orig_page = orig_scan_run / "100%20 测试_page.png"
    orig_page.write_bytes(b"PNG")
    _set_mtime(orig_scan_run, old_ts)

    copy_review_run = runs_dir / "reviewed_score_Copy1"
    copy_review_run.mkdir()
    page_url = "file:///" + quote(orig_page.resolve().as_posix().lstrip("/"), safe="/:")
    (copy_review_run / "review.json").write_text(
        json.dumps({
            "score": "reviewed_score_Copy1.musicxml",
            "pages": ["file:///C:/bad:colon/broken.png", page_url],
        }),
        encoding="utf-8",
    )
    _set_mtime(copy_review_run, old_ts)

    # 3. Direct workspace_runs path in recent_scores.json (not inside exports/)
    direct_recent_run = runs_dir / "split_direct99"
    direct_recent_run.mkdir()
    direct_xml = direct_recent_run / "part_vln1.musicxml"
    direct_xml.write_text("<score-partwise/>", encoding="utf-8")
    _set_mtime(direct_xml, old_ts)
    _set_mtime(direct_recent_run, old_ts)

    recent_copy_name = "reviewed_score_copy1.musicxml" if sys.platform == "win32" else "reviewed_score_Copy1.musicxml"
    (data_root / "recent_scores.json").write_text(
        json.dumps([
            {"path": str(exports_dir / recent_copy_name)},
            {"path": str(direct_xml)},
        ]),
        encoding="utf-8",
    )

    # 4. Protected via active_job_ids
    active_run = runs_dir / "omr_aaaa0000"
    active_run.mkdir()
    _set_mtime(active_run, old_ts)

    # 5. Protected via session grace (< 24h)
    fresh_run = runs_dir / "split_fresh01"
    fresh_run.mkdir()
    _set_mtime(fresh_run, recent_ts)

    # 6. Nested _history write keeps dir fresh even if top dir mtime is stale
    nested_fresh = runs_dir / "split_nested_fresh"
    hist_dir = nested_fresh / "_history"
    hist_dir.mkdir(parents=True)
    hist_rev = hist_dir / "rev_1.musicxml"
    hist_rev.write_text("<score-partwise/>", encoding="utf-8")
    _set_mtime(hist_rev, recent_ts)
    _set_mtime(hist_dir, old_ts)
    _set_mtime(nested_fresh, old_ts)

    # 7. Stale unprotected runs (30 days old) -> MUST be pruned!
    stale_1 = runs_dir / "split_stale01"
    stale_2 = runs_dir / "jpview_stale02"
    for d in (stale_1, stale_2):
        d.mkdir()
        (d / "artifact.pdf").write_bytes(b"%PDF-1.4")
        _set_mtime(d / "artifact.pdf", old_ts)
        _set_mtime(d, old_ts)

    removed = prune_workspace_runs(
        runs_dir=runs_dir,
        data_root=data_root,
        max_keep=2,
        max_age_seconds=14 * 86400.0,
        session_grace_seconds=86400.0,
        session_max_keep=10,
        active_job_ids={"omr_aaaa0000"},
        now=now,
    )
    assert removed == 2
    assert export_run.is_dir()
    assert copy_review_run.is_dir()
    assert orig_scan_run.is_dir(), "Transitive review.json page with literal %20/CJK or preceding bad URL was pruned!"
    assert direct_recent_run.is_dir(), "Direct workspace_runs recent_scores.json target was pruned!"
    assert active_run.is_dir()
    assert fresh_run.is_dir()
    assert nested_fresh.is_dir(), "Nested _history fresh write was not detected!"
    assert not stale_1.exists()
    assert not stale_2.exists()


def test_prune_workspace_runs_enforces_max_keep_between_24h_and_14d_and_session_burst(tmp_path: Path) -> None:
    data_root = tmp_path / "UserData"
    runs_dir = data_root / "workspace_runs"
    runs_dir.mkdir(parents=True)
    (data_root / "recent_scores.json").write_text("{not valid json", encoding="utf-8")

    now = 1_800_000_000.0
    # 5 unprotected dirs aged 2..6 days (>24h, <14d) -> max_keep=2 keeps newest 2, prunes oldest 3
    for i in range(5):
        d = runs_dir / f"mid_age_{i:02d}"
        d.mkdir()
        _set_mtime(d, now - (6 - i) * 86400.0)

    removed_mid = prune_workspace_runs(
        runs_dir=runs_dir,
        data_root=data_root,
        max_keep=2,
        max_age_seconds=14 * 86400.0,
        session_grace_seconds=86400.0,
        session_max_keep=10,
        active_job_ids=set(),
        now=now,
    )
    assert removed_mid == 3
    assert sorted(p.name for p in runs_dir.iterdir()) == ["mid_age_03", "mid_age_04"]

    # Burst of 6 dirs inside 24h -> session_max_keep=3 prunes oldest 3 (plus the 2 mid-age dirs now rank >= 6)
    for i in range(6):
        d = runs_dir / f"split_burst_{i:02d}"
        d.mkdir()
        _set_mtime(d, now - (6 - i) * 60.0)

    removed_burst = prune_workspace_runs(
        runs_dir=runs_dir,
        data_root=data_root,
        max_keep=2,
        max_age_seconds=14 * 86400.0,
        session_grace_seconds=86400.0,
        session_max_keep=3,
        active_job_ids=set(),
        now=now,
    )
    assert removed_burst == 5
    assert sorted(p.name for p in runs_dir.iterdir()) == ["split_burst_03", "split_burst_04", "split_burst_05"]


def test_prune_workspace_runs_never_deletes_windows_junction_or_target(tmp_path: Path, monkeypatch) -> None:
    if sys.platform != "win32":
        return
    data_root = tmp_path / "UserData"
    runs_dir = data_root / "workspace_runs"
    runs_dir.mkdir(parents=True)
    outside = tmp_path / "outside_scores"
    outside.mkdir()
    precious = outside / "mahler.musicxml"
    precious.write_text("<score-partwise/>", encoding="utf-8")

    # Case A: child directory inside workspace_runs is a junction -> never deleted or traversed
    junc = runs_dir / "split_junction_trap"
    cp = subprocess.run(["cmd", "/c", "mklink", "/J", str(junc), str(outside)], capture_output=True, text=True)
    assert cp.returncode == 0 and junc.exists(), cp.stderr
    try:
        now = time.time() + 40 * 86400.0
        removed = prune_workspace_runs(
            runs_dir=runs_dir,
            data_root=data_root,
            max_keep=0,
            max_age_seconds=1.0,
            session_grace_seconds=1.0,
            session_max_keep=0,
            active_job_ids=set(),
            now=now,
        )
        assert removed == 0
        assert precious.is_file() and junc.exists()
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(junc)], check=True)

    # Case B (R2-01): workspace_runs ITSELF is a junction -> both prune_workspace_runs() and lifespan MUST skip!
    junc_root = tmp_path / "UserDataJuncRoot"
    junc_root.mkdir()
    outside_runs = tmp_path / "outside_runs_target"
    outside_old = outside_runs / "split_stale_outside"
    outside_old.mkdir(parents=True)
    old_ts = time.time() - 30 * 86400.0
    _set_mtime(outside_old, old_ts)
    junc_runs = junc_root / "workspace_runs"
    cp2 = subprocess.run(["cmd", "/c", "mklink", "/J", str(junc_runs), str(outside_runs)], capture_output=True, text=True)
    assert cp2.returncode == 0 and junc_runs.exists(), cp2.stderr
    try:
        assert prune_workspace_runs(runs_dir=junc_runs, data_root=junc_root, max_keep=0, max_age_seconds=1.0, session_grace_seconds=1.0, session_max_keep=0) == 0
        monkeypatch.setattr(web, "DATA_ROOT", junc_root)
        monkeypatch.setattr(web, "RUNS_DIR", junc_runs)
        with TestClient(app) as client:
            assert client.get("/api/health").status_code == 200
        assert outside_old.is_dir(), "R2-01 regression: junctioned workspace_runs target was pruned!"
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(junc_runs)], check=True)


def test_app_lifespan_isolates_redirected_runs_dir_and_prunes_canonical_dir(tmp_path: Path, monkeypatch) -> None:
    # 1. Redirected RUNS_DIR != DATA_ROOT/workspace_runs -> lifespan MUST NOT touch it!
    alt_runs = tmp_path / "redirected_runs"
    alt_runs.mkdir()
    old_alt = alt_runs / "split_old_alt"
    old_alt.mkdir()
    old_ts = time.time() - 30 * 86400.0
    _set_mtime(old_alt, old_ts)

    monkeypatch.setattr(web, "RUNS_DIR", alt_runs)
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
    assert old_alt.is_dir(), "Lifespan auto-pruned a monkeypatched non-canonical RUNS_DIR!"

    # 2. Canonical DATA_ROOT/workspace_runs -> lifespan runs prune and joins cleanly on exit!
    canon_root = tmp_path / "canon_data"
    canon_runs = canon_root / "workspace_runs"
    canon_runs.mkdir(parents=True)
    old_canon = canon_runs / "split_old_canon"
    old_canon.mkdir()
    _set_mtime(old_canon, old_ts)

    monkeypatch.setattr(web, "DATA_ROOT", canon_root)
    monkeypatch.setattr(web, "RUNS_DIR", canon_runs)
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        deadline = time.monotonic() + 2.0
        while old_canon.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
    assert not old_canon.exists(), "Canonical DATA_ROOT/workspace_runs stale dir was not pruned by lifespan!"


def test_wave3_titlebar_and_cpp_temp_cleanup_anchored_contracts() -> None:
    repo = Path(__file__).resolve().parents[1]
    titlebar = (repo / "native_studio" / "qml" / "GracefulMelodyTitleBar.qml").read_text(encoding="utf-8")

    # Anchor exact visibility expressions to each specific control's block (non-vacuous!)
    m_cmp = re.search(
        r"Rectangle\s*\{\s*visible:\s*([^\n]+)\n\s*implicitWidth:\s*cmpTxt\.implicitWidth.*?objectName:\s*\"toggleComparison\"",
        titlebar,
        flags=re.S,
    )
    assert m_cmp is not None
    assert "gm.omrComparePages.length > 0 && root.width >= (root.cjk ? 1200 : 1260)" in m_cmp.group(1)

    m_menu_cmp = re.search(
        r"objectName:\s*\"menuCompare\"\s*\n\s*visible:\s*([^\n]+)",
        titlebar,
    )
    assert m_menu_cmp is not None
    assert "gm.omrComparePages.length > 0 && root.width < (root.cjk ? 1200 : 1260)" in m_menu_cmp.group(1)

    m_exp = re.search(
        r"Rectangle\s*\{\s*visible:\s*([^\n]+)\n\s*implicitWidth:\s*expTxt\.implicitWidth.*?objectName:\s*\"exportScore\"",
        titlebar,
        flags=re.S,
    )
    assert m_exp is not None
    assert "root.width >= (root.cjk ? 1260 : 1440)" in m_exp.group(1)

    cpp = (repo / "native_studio" / "cpp" / "gracefulmelodycontroller.cpp").read_text(encoding="utf-8")
    m_clean = re.search(
        r"checkPendingCrashRecovery\(\);(?P<body>.*?)m_autosaveDebounce\s*=",
        cpp,
        flags=re.S,
    )
    assert m_clean is not None
    clean_body = m_clean.group("body")
    for token in (
        "!liveDirInfo.isSymLink() && !liveDirInfo.isJunction()",
        "liveCanon == expectedCanon",
        "addSecs(-86400)",
        '"live_*.musicxml"',
        '"master_*.musicxml"',
        '"inplace_*.musicxml"',
        "fi.isSymLink() || fi.isJunction()",
        "fi.canonicalPath() != liveCanon",
        "mod.isValid() && mod < cutoff",
    ):
        assert token in clean_body, f"Missing temp-cleanup guard {token!r}"
