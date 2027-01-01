"""FastAPI local workbench server: offline Verovio SVG, dual OMR, Jianpu OMR, inline editor, split/merge & MS4 bridge."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.parse
import urllib.request
import uuid
import zipfile
import zlib
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

from symscore.editor import (
    add_measure_marking,
    auto_pad_measure_rest,
    delete_measure,
    delete_part,
    get_measure_detail,
    insert_measure,
    merge_with_next_measure,
    rename_parts,
    update_measure_notes,
)
from symscore.external_omr import (
    ExternalOmrApiError,
    activate_provider_license,
    clear_provider_license_key,
    create_billing_order,
    find_external_omr_provider,
    get_billing_channels,
    get_provider_license_status,
    poll_and_autoclaim_billing_order,
    run_external_omr_provider,
    trigger_provider_warmup,
)
from symscore.handwritten_omr import (
    find_gguf_handwritten_bundle,
    find_handwritten_checkpoint,
    run_cloud_vlm_omr,
    run_local_handwritten_checkpoint,
)
from symscore.jianpu import jianpu_to_musicxml, musicxml_to_jianpu
from symscore.musescore import (
    convert_with_musescore,
    find_musescore,
    open_in_musescore,
    validate_conversion,
)
from symscore.omr import detect_engines, run_omr, scan_review_checks
from symscore.orchestra_librarian import (
    apply_vide_cut,
    diff_score_vs_part,
    inspect_rehearsal_layer,
    propagate_concertmaster_bowings,
    strip_rehearsal_layer,
    tag_rehearsal_layer,
)
from symscore.orchestra_v090 import (
    CONCERT_PAPER_PRESETS,
    INSTRUMENT_SPECS,
    apply_concert_page_layout,
    attach_scan_measure_bboxes,
    condense_wind_parts,
    explode_condensed_part,
    impose_duplex_booklet_pdf,
    optimize_page_turns,
    substitute_transposing_instrument,
)
from symscore.orchestra_v092 import (
    CLEF_SPECS,
    DESK_ROSTER_PRESETS,
    audit_score_consistency,
    build_stage_desk_kit_zip,
    condense_string_divisi,
    convert_part_clef,
    renumber_rehearsal_marks,
    split_string_divisi,
    sync_structural_marks,
)
from symscore.orchestra_v093 import (
    analyze_orchestral_instrumentation,
    build_conductor_piano_reduction,
    build_instrumentation_report_pdf,
    standardize_orchestral_score_order,
)
from symscore.orchestra_v094 import (
    audit_preconcert_readiness,
    auto_prepare_orchestral_score,
    build_preconcert_readiness_pdf,
    strip_omr_uncertain_markers,
)
from symscore.orchestra_v095 import (
    analyze_percussion_assignment,
    apply_orchestral_notation_hygiene,
    build_percussion_assignment_pdf,
    export_bowing_template,
    import_bowing_template,
)
from symscore.orchestra_v096 import (
    analyze_conductor_roadmap,
    audit_string_bowings,
    build_conductor_roadmap_pdf,
    simplify_orchestral_enharmonics,
)
from symscore.orchestra_v097 import (
    audit_orchestral_playability,
    backpropagate_part_to_score,
    build_concert_program_pdf,
    build_concert_program_plan,
)
from symscore.orchestra_v098 import (
    apply_errata_fixes,
    audit_doubling_and_mutes,
    build_doubling_mute_sheet_pdf,
    export_rehearsal_click_track,
)
from symscore.orchestra_v099 import (
    build_library_manifest_pdf,
    build_tour_archive_zip,
    extract_orchestral_excerpt,
    optimize_multirest_layout,
)
from symscore.orchestra_v100 import (
    align_multimovement_parts,
    build_multimovement_partbooks_zip,
)
from symscore.orchestra_pro import convert_score_pitch_mode, generate_cue_notes, strip_cue_notes
from symscore.ops import (
    ClefKind,
    ScoreAlignmentError,
    condense_divisi_parts,
    convert_clef,
    inspect_score,
    merge_parts,
    normalize_markings,
    split_score,
    transpose_score,
)
from symscore.symbol_dict import SymbolConflict, SymbolDictionary
from symscore.pdf_prep import parse_pages as _parse_pages
from symscore.theory import load_theory
from symscore.validator import MalformedMusicXML, parse_musicxml, repair_malformed_musicxml, validate_musicxml
from symscore.updater import (
    APP_VERSION,
    cancel_update_download,
    check_github_updates,
    download_release_installer,
    get_update_download_status,
    launch_installer_and_prepare_update,
    start_update_download,
)


def _project_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return Path.cwd()


PROJECT_ROOT = _project_root()
DATA_ROOT = Path(os.environ["SYMSCORE_DATA_DIR"]).resolve() if os.environ.get("SYMSCORE_DATA_DIR") else PROJECT_ROOT
RUNS_DIR = DATA_ROOT / "workspace_runs"
RUNS_DIR.mkdir(parents=True, exist_ok=True)
SAMPLES_DIR = PROJECT_ROOT / "samples"
STATIC_DIR = Path(__file__).resolve().parent / "static"

_OMR_EXPORT_RE = re.compile(r"^omr_(omr_[a-f0-9]{8})_")
_REVIEWED_EXPORT_RE = re.compile(r"^(reviewed_score_[A-Za-z0-9_-]+)\.musicxml$")
_ENC_DRIVE_COLON_RE = re.compile(r"^/([A-Za-z])%3[Aa](?=/|$)")


def _is_link_or_junction(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junc = getattr(os.path, "isjunction", None)
        return bool(is_junc and is_junc(path))
    except OSError:
        return True


def _extract_protected_run_id(filename: str) -> str | None:
    m = _OMR_EXPORT_RE.match(filename)
    if m:
        return m.group(1)
    m = _REVIEWED_EXPORT_RE.match(filename)
    if m:
        return m.group(1)
    return None


def _resolve_review_page_path(entry: str, job_dir: Path) -> Path | None:
    raw = entry.strip()
    if not raw:
        return None
    if raw.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(raw)
        if parsed.netloc and parsed.netloc.lower() not in ("localhost", "127.0.0.1"):
            return None
        # Normalize only an encoded Windows drive colon; url2pathname already unquotes once.
        norm_path = _ENC_DRIVE_COLON_RE.sub(r"/\1:", parsed.path)
        try:
            local = urllib.request.url2pathname(norm_path)
        except OSError:
            return None
        return Path(local) if local else None
    p = Path(raw)
    return p if p.is_absolute() else (job_dir / p)


def _dir_latest_mtime(directory: Path) -> float:
    mtime = directory.stat().st_mtime
    try:
        for item in directory.iterdir():
            if _is_link_or_junction(item):
                continue
            try:
                mtime = max(mtime, item.stat().st_mtime)
            except OSError:
                continue
            if item.name in ("_history", "pages") and item.is_dir():
                try:
                    for sub in item.iterdir():
                        if _is_link_or_junction(sub):
                            continue
                        try:
                            mtime = max(mtime, sub.stat().st_mtime)
                        except OSError:
                            continue
                except OSError:
                    continue
    except OSError:
        pass
    return mtime


def prune_workspace_runs(
    runs_dir: Path | None = None,
    data_root: Path | None = None,
    *,
    max_keep: int = 30,
    max_age_seconds: float = 14 * 86400.0,
    session_grace_seconds: float = 86400.0,
    session_max_keep: int = 100,
    active_job_ids: set[str] | None = None,
    now: float | None = None,
    stop_event: threading.Event | None = None,
) -> int:
    """Safely prune stale unprotected workspace_runs directories without breaking recent scores or OMR compare pairs."""
    raw_rdir = runs_dir or RUNS_DIR
    if _is_link_or_junction(raw_rdir):
        return 0
    try:
        rdir = raw_rdir.resolve()
        raw_droot = data_root if data_root is not None else (rdir.parent if runs_dir is not None else DATA_ROOT)
        if _is_link_or_junction(raw_droot):
            return 0
        droot = raw_droot.resolve()
    except OSError:
        return 0
    if not rdir.is_dir():
        return 0

    try:
        entries = list(rdir.iterdir())
    except OSError:
        return 0

    # Map normalized names to actual child Paths on disk (handles Windows case-insensitive NTFS cleanly)
    norm_to_dir: dict[str, Path] = {}
    for child in entries:
        try:
            if _is_link_or_junction(child) or not child.is_dir():
                continue
            if child.resolve().parent != rdir:
                continue
            norm_to_dir[os.path.normcase(child.name)] = child
        except OSError:
            continue

    protected: set[str] = set()
    if active_job_ids is not None:
        protected.update(os.path.normcase(str(j)) for j in active_job_ids if j)
    else:
        with _OMR_JOBS_LOCK:
            protected.update(os.path.normcase(k) for k in _OMR_JOBS.keys())

    # 1. Protect any OMR / Save-as-Copy review job paired with files in UserData/exports
    exports_dir = droot / "exports"
    try:
        if exports_dir.is_dir() and not _is_link_or_junction(exports_dir):
            for entry in exports_dir.iterdir():
                jid = _extract_protected_run_id(entry.name)
                if jid:
                    protected.add(os.path.normcase(jid))
    except OSError:
        pass

    # 2. Protect any OMR / Save-as-Copy review job or direct workspace_runs path in recent_scores.json
    recent_file = droot / "recent_scores.json"
    try:
        if recent_file.is_file() and not _is_link_or_junction(recent_file):
            raw_recent = json.loads(recent_file.read_text(encoding="utf-8"))
            if isinstance(raw_recent, list):
                for item in raw_recent:
                    if not (isinstance(item, dict) and isinstance(item.get("path"), str)):
                        continue
                    raw_path = item["path"].strip()
                    if not raw_path:
                        continue
                    p_obj = Path(raw_path)
                    jid = _extract_protected_run_id(p_obj.name)
                    if jid:
                        protected.add(os.path.normcase(jid))
                    try:
                        rel = p_obj.resolve().relative_to(rdir)
                        if rel.parts:
                            protected.add(os.path.normcase(rel.parts[0]))
                    except (OSError, ValueError):
                        pass
    except (OSError, ValueError, TypeError):
        pass

    # 3. Transitive protection: preserve run directories whose PNG pages are referenced by a protected review.json
    bfs = list(protected)
    seen_review: set[str] = set()
    while bfs:
        if stop_event is not None and stop_event.is_set():
            return 0
        cur_norm = bfs.pop()
        if cur_norm in seen_review:
            continue
        seen_review.add(cur_norm)
        job_dir = norm_to_dir.get(cur_norm)
        if job_dir is None:
            continue
        review_path = job_dir / "review.json"
        try:
            if _is_link_or_junction(job_dir) or _is_link_or_junction(review_path) or not review_path.is_file():
                continue
            if review_path.resolve().parent != job_dir.resolve():
                continue
            rev = json.loads(review_path.read_text(encoding="utf-8"))
            pages = rev.get("pages") if isinstance(rev, dict) else None
            if not isinstance(pages, list):
                continue
        except (OSError, ValueError, TypeError):
            continue
        for page_entry in pages:
            if not isinstance(page_entry, str):
                continue
            resolved = _resolve_review_page_path(page_entry, job_dir)
            if resolved is None:
                continue
            try:
                rel = resolved.resolve().relative_to(rdir)
            except (OSError, ValueError):
                continue
            if rel.parts:
                owner_norm = os.path.normcase(rel.parts[0])
                if owner_norm not in protected:
                    protected.add(owner_norm)
                    bfs.append(owner_norm)

    candidates: list[tuple[Path, float]] = []
    for norm_name, child in norm_to_dir.items():
        if norm_name in protected:
            continue
        try:
            candidates.append((child, _dir_latest_mtime(child)))
        except OSError:
            continue

    candidates.sort(key=lambda item: item[1], reverse=True)
    ts_now = time.time() if now is None else float(now)
    removed = 0
    for rank, (child, mtime) in enumerate(candidates):
        if stop_event is not None and stop_event.is_set():
            break
        age = max(0.0, ts_now - mtime)
        keep_recent = rank < max_keep and age < max_age_seconds
        keep_session = age < session_grace_seconds and rank < session_max_keep
        if keep_recent or keep_session:
            continue
        # Final pre-delete guards against concurrent job activation, fresh writes, or symlink/junction swap
        if _is_link_or_junction(child):
            continue
        if active_job_ids is None:
            with _OMR_JOBS_LOCK:
                if os.path.normcase(child.name) in {os.path.normcase(k) for k in _OMR_JOBS.keys()}:
                    continue
        if now is None:
            try:
                live_mtime = _dir_latest_mtime(child)
                if live_mtime > mtime:
                    continue
                live_age = max(0.0, time.time() - live_mtime)
                if live_age < session_grace_seconds and rank < session_max_keep:
                    continue
            except OSError:
                continue
        shutil.rmtree(child, ignore_errors=True)
        if not child.exists():
            removed += 1
    return removed


def _prune_workspace_runs_background(runs_dir: Path, data_root: Path, stop_event: threading.Event) -> None:
    try:
        prune_workspace_runs(runs_dir=runs_dir, data_root=data_root, stop_event=stop_event)
    except Exception:
        pass


@asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    stop_event = threading.Event()
    prune_thread: threading.Thread | None = None
    raw_runs = RUNS_DIR
    raw_root = DATA_ROOT
    rdir = droot = expected_runs = None
    try:
        if not _is_link_or_junction(raw_runs) and not _is_link_or_junction(raw_root):
            droot = raw_root.resolve()
            expected_runs = droot / "workspace_runs"
            if not _is_link_or_junction(expected_runs):
                rdir = raw_runs.resolve()
    except OSError:
        rdir = droot = expected_runs = None
    # Auto-prune only the canonical non-link DATA_ROOT/workspace_runs dir (skip monkeypatched tmp_path redirects)
    if rdir is not None and expected_runs is not None and rdir == expected_runs and rdir.is_dir():
        prune_thread = threading.Thread(
            target=_prune_workspace_runs_background,
            args=(rdir, droot, stop_event),
            name="prune-workspace-runs",
            daemon=True,
        )
        prune_thread.start()
    try:
        yield
    finally:
        stop_event.set()
        if prune_thread is not None and prune_thread.is_alive():
            prune_thread.join(timeout=2.0)


app = FastAPI(title="丝竹雅韵 · Graceful Melody", version=APP_VERSION, lifespan=_app_lifespan)


def _safe_job_dir(job_id: str) -> Path:
    if not job_id or any(c in job_id for c in ("/", "\\", "..")):
        raise HTTPException(status_code=400, detail="Invalid job_id")
    d = (RUNS_DIR / job_id).resolve()
    if RUNS_DIR.resolve() not in d.parents:
        raise HTTPException(status_code=400, detail="Invalid job path")
    return d


def _new_job_dir(prefix: str) -> tuple[str, Path]:
    jid = f"{prefix}_{uuid.uuid4().hex[:8]}"
    d = RUNS_DIR / jid
    d.mkdir(parents=True, exist_ok=False)
    return jid, d


def _job_file_url(job_id: str, filename: str) -> str:
    return f"/api/jobs/{urllib.parse.quote(job_id, safe='')}/file/{urllib.parse.quote(Path(filename).name, safe='')}"


def _revision(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _current_score(path: Path, revision: str | None) -> bytes:
    data = path.read_bytes()
    if revision is not None and _revision(data) != revision:
        raise HTTPException(status_code=409, detail="谱面已被其他窗口修改。请保留草稿，核对最新乐谱后再继续。")
    return data


def _write_score(target: Path, data: bytes) -> None:
    parse_musicxml(data)
    staging = target.with_name(f".{uuid.uuid4().hex}.partial")
    staging.write_bytes(data)
    staging.replace(target)


_score_commit_lock = threading.Lock()


def _revision_number(path: Path) -> int:
    return int(path.stem[4:].partition("_")[0])


def _revisions(directory: Path) -> list[Path]:
    return sorted(
        (f for f in directory.glob("rev_*.musicxml") if f.stem[4:].partition("_")[0].isdecimal()),
        key=_revision_number,
    )


def _commit_edit(target: Path, original: bytes, updated: bytes, *, staged: Path | None = None) -> None:
    """Only the revision that was read may be replaced. Keep undo and save in order."""
    parse_musicxml(updated)
    with _score_commit_lock:
        if not target.is_file() or target.read_bytes() != original:
            raise HTTPException(status_code=409, detail="乐谱已被修改，请刷新后重试")
        if updated == original:
            return
        history = target.parent / "_history" / target.name
        history.mkdir(exist_ok=True, parents=True)
        revisions = _revisions(history)
        index = _revision_number(revisions[-1]) + 1 if revisions else 0
        expected = _revision(updated)
        revision = history / f"rev_{index:04d}_{expected}.musicxml"
        _write_score(revision, original)
        try:
            if staged is None:
                _write_score(target, updated)
            else:
                staged.replace(target)
        except Exception:
            # Do not consume the next undo after a failed/locked destination.
            revision.rename(history / f"uncommitted_{uuid.uuid4().hex}.musicxml")
            raise


def _render_svgs_safe(xml_bytes_or_path: bytes | Path) -> dict:
    try:
        from symscore.render import render_musicxml_svgs

        return render_musicxml_svgs(xml_bytes_or_path, max_pages=6, scale=40)
    except Exception as exc:
        return {"verovio_version": "error", "total_pages": 0, "rendered_pages": 0, "svgs": [], "error": str(exc)}


@app.get("/api/health")
def api_health() -> dict:
    status = {"ok": True, "version": APP_VERSION, "pid": os.getpid()}
    if os.environ.get("GM_DESKTOP_SESSION"):
        status["desktop_session"] = os.environ["GM_DESKTOP_SESSION"]
    return status


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))


@app.get("/api/status")
def api_status() -> dict:
    samples = []
    if SAMPLES_DIR.is_dir():
        for p in sorted(SAMPLES_DIR.rglob("*.pdf")):
            samples.append(str(p.relative_to(SAMPLES_DIR)).replace("\\", "/"))
    return {
        "version": APP_VERSION,
        "engines": detect_engines().to_dict(),
        "handwritten_tier3_available": find_handwritten_checkpoint() is not None,
        "handwritten_gguf_available": find_gguf_handwritten_bundle() is not None,
        "external_omr_provider": find_external_omr_provider(redact=True),
        "external_omr_available": find_external_omr_provider(redact=True) is not None,
        "offline_verovio": True,
        "jianpu_omr_available": True,
        "sample_pdfs": samples,
        "runs_dir": str(RUNS_DIR),
    }


_DICTIONARY_WARNING = "个人符号词典无法读取，已保留原文件。本次仅使用内置词典。"


def _personalize_omr(xml: bytes, report: dict) -> bytes:
    notes = report.setdefault("repairs_applied", [])
    try:
        dictionary = SymbolDictionary()
        entries = dictionary.list_entries()
    except (OSError, ValueError):
        notes.append(_DICTIONARY_WARNING)
        return xml
    result, hits = dictionary.apply_to_musicxml(xml, entries=entries)
    if hits:
        notes.append(f"个人词典已映射 {hits} 处演奏术语")
    return result


@app.get("/api/theory")
def api_theory() -> dict:
    theory = load_theory()
    warning = ""
    try:
        entries = SymbolDictionary().list_entries()
    except (OSError, ValueError):
        entries = []
        warning = _DICTIONARY_WARNING
    return {
        "instruments": theory.raw["instruments"],
        "multilingual_markings": theory.raw["multilingual_markings"],
        "german_pitch_aliases": theory.raw["german_pitch_aliases"],
        "custom_symbols": entries,
        "dictionary_warning": warning,
    }


@app.post("/api/inspect")
async def api_inspect(file: UploadFile = File(...)) -> dict:
    jid, jdir = _new_job_dir("inspect")
    fname = Path(file.filename or "score.musicxml").name
    dest = jdir / fname
    data = await file.read()
    dest.write_bytes(data)

    # Seamless built-in MuseScore 4 bridge: accept native .mscz / .mscx directly without opening MS4!
    if dest.suffix.lower() in (".mscz", ".mscx"):
        xml_dest = jdir / f"{dest.stem}.musicxml"
        try:
            convert_with_musescore(dest, xml_dest)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"内置 MuseScore 4 解析 {dest.suffix} 失败: {exc}") from exc
        dest = xml_dest
        fname = xml_dest.name

    try:
        if dest.suffix.lower() == ".mxl":
            from symscore.ops import serialize_musicxml

            # All editor writes produce ordinary XML. Keep the uploaded archive intact.
            dest = dest.with_suffix(".musicxml")
            _write_score(dest, serialize_musicxml(parse_musicxml(data)))
            fname = dest.name
        report = inspect_score(dest)
    except MalformedMusicXML as exc:
        raise HTTPException(status_code=400, detail=str(exc), headers={"X-MusicXML-Recovery": "available"}) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "job_id": jid,
        "filename": fname,
        "local_path": str(dest),
        "validation": report,
        "revision": _revision(dest.read_bytes()),
        "render": _render_svgs_safe(dest),
        "download_url": _job_file_url(jid, fname),
    }


@app.post("/api/split")
async def api_split(
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
    split_divisi: bool = Form(default=False),
    add_multirest: bool = Form(default=True),
    optimize_page_turns: bool = Form(default=True),
    duplex_page_turns: bool = Form(default=False),
    min_turn_seconds: float = Form(default=2.5),
    add_cue_notes: bool = Form(default=False),
    cue_min_rest_bars: int = Form(default=8),
    cue_bars: int = Form(default=2),
    parts: str = Form(default=""),
) -> dict:
    out_jid, out_dir = _new_job_dir("split")
    snapshot = None
    if file is not None:
        in_name = Path(file.filename or "score.musicxml").name
        in_path = out_dir / f"_input_{in_name}"
        in_path.write_bytes(await file.read())
        if in_path.suffix.lower() in (".mscz", ".mscx"):
            xml_conv = out_dir / f"_input_{in_path.stem}.musicxml"
            try:
                convert_with_musescore(in_path, xml_conv)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"内置 MuseScore 4 解析 {in_path.suffix} 失败: {exc}") from exc
            in_path = xml_conv
    elif job_id and source_filename:
        in_path = _safe_job_dir(job_id) / Path(source_filename).name
        if not in_path.is_file():
            raise HTTPException(status_code=404, detail="Source score not found")
        if in_path.suffix.lower() in (".mscz", ".mscx"):
            before = in_path.stat()
            original = _current_score(in_path, revision)
            xml_conv = out_dir / f"_input_{in_path.stem}.musicxml"
            try:
                convert_with_musescore(in_path, xml_conv)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"内置 MuseScore 4 解析 {in_path.suffix} 失败: {exc}") from exc
            _check_conversion_source(in_path, original, before)
            in_path = xml_conv
        else:
            snapshot = _current_score(in_path, revision)
    else:
        raise HTTPException(status_code=400, detail="Provide either file upload or job_id + source_filename")

    part_filter = [p.strip() for p in parts.split(",") if p.strip()] or None
    parts_dir = out_dir / "parts"
    try:
        results = split_score(
            in_path if snapshot is None else snapshot,
            parts_dir,
            part_filter=part_filter,
            split_divisi_voices=split_divisi,
            add_multimeasure_rests=add_multirest,
            optimize_page_turns=optimize_page_turns,
            duplex_page_turns=duplex_page_turns,
            min_turn_seconds=min_turn_seconds,
            add_cue_notes=add_cue_notes,
            cue_min_rest_bars=cue_min_rest_bars,
            cue_bars=cue_bars,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    zip_name = "split_parts.zip"
    zip_path = out_dir / zip_name
    out_items = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for r in results:
            zf.write(r.output_path, arcname=r.output_path.name)
            flat = out_dir / r.output_path.name
            shutil.copyfile(r.output_path, flat)
            out_items.append(
                {
                    "part_id": r.part_id,
                    "part_name": r.part_name,
                    "revision": _revision(flat.read_bytes()),
                    "filename": flat.name,
                    "measure_count": r.measure_count,
                    "multimeasure_rest_groups": r.multimeasure_rest_groups,
                    "page_turn_breaks": r.page_turn_breaks,
                    "download_url": _job_file_url(out_jid, flat.name),
                }
            )

    return {
        "job_id": out_jid,
        "parts": out_items,
        "zip_url": _job_file_url(out_jid, zip_name),
    }


@app.post("/api/merge")
async def api_merge(
    files: list[UploadFile] = File(...),
    title: str = Form(default="Merged Full Score"),
    strip_cues: bool = Form(default=True),
    orchestral_sort: bool = Form(default=True),
    score_mode: Literal["written", "concert"] = Form(default="written"),
) -> dict:
    jid, jdir = _new_job_dir("merge")
    in_paths: list[Path] = []
    for idx, f in enumerate(files):
        fname = Path(f.filename or f"part_{idx + 1}.musicxml").name
        p = jdir / f"in_{idx:02d}_{fname}"
        p.write_bytes(await f.read())
        if p.suffix.lower() in (".mscz", ".mscx"):
            xml_p = jdir / f"in_{idx:02d}_{p.stem}.musicxml"
            try:
                convert_with_musescore(p, xml_p)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"内置 MuseScore 4 解析 {fname} 失败: {exc}") from exc
            p = xml_p
        in_paths.append(p)

    out_name = "merged_full_score.musicxml"
    out_path = jdir / out_name
    try:
        xml_bytes, meta = merge_parts(
            in_paths,
            out_path,
            title=title,
            strip_cues=strip_cues,
            orchestral_sort=orchestral_sort,
            score_mode=score_mode,
        )
    except ScoreAlignmentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "job_id": jid,
        "filename": out_name,
        "meta": meta,
        "revision": _revision(xml_bytes),
        "validation": inspect_score(xml_bytes),
        "render": _render_svgs_safe(xml_bytes),
        "download_url": _job_file_url(jid, out_name),
    }


@app.post("/api/condense")
async def api_condense(
    file_a: UploadFile = File(...),
    file_b: UploadFile = File(...),
    combined_name: str = Form(default=""),
    unison_label: str = Form(default="a 2"),
    divisi_label: str = Form(default="div."),
) -> dict:
    """Condense two single-staff parts (e.g. Flute 1 + Flute 2) onto one shared staff (a 2 / div.)."""
    jid, jdir = _new_job_dir("condense")
    paths: list[Path] = []
    for idx, f in enumerate((file_a, file_b)):
        fname = Path(f.filename or f"part_{idx + 1}.musicxml").name
        p = jdir / f"in_{idx}_{fname}"
        p.write_bytes(await f.read())
        if p.suffix.lower() in (".mscz", ".mscx"):
            xml_p = jdir / f"in_{idx}_{p.stem}.musicxml"
            try:
                convert_with_musescore(p, xml_p)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"内置 MuseScore 4 解析 {fname} 失败: {exc}") from exc
            p = xml_p
        paths.append(p)

    out_name = "condensed_part.musicxml"
    out_path = jdir / out_name
    try:
        xml_bytes, meta = condense_divisi_parts(
            paths[0],
            paths[1],
            out_path,
            combined_name=combined_name.strip() or None,
            unison_label=unison_label.strip() or "a 2",
            divisi_label=divisi_label.strip() or "div.",
        )
    except ScoreAlignmentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "job_id": jid,
        "filename": out_name,
        "meta": meta,
        "revision": _revision(xml_bytes),
        "validation": inspect_score(xml_bytes),
        "render": _render_svgs_safe(xml_bytes),
        "download_url": _job_file_url(jid, out_name),
    }


@app.post("/api/transpose")
async def api_transpose(
    interval: str = Form(...),
    measure_range: str = Form(default=""),
    parts: str = Form(default=""),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    jid, jdir = _new_job_dir("transpose")
    if file is not None:
        raw = await file.read()
        stem = Path(file.filename or "score").stem
    elif job_id and source_filename:
        p = _safe_job_dir(job_id) / Path(source_filename).name
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Source score not found")
        raw = _current_score(p, revision)
        stem = p.stem
    else:
        raise HTTPException(status_code=400, detail="Provide file or job_id + source_filename")

    part_filter = [x.strip() for x in parts.split(",") if x.strip()] or None
    mr = measure_range.strip() or None
    suffix = f"_bars{mr}" if mr else ""
    out_name = f"{stem}_tr_{interval.replace('-', 'down')}{suffix}.musicxml"
    out_path = jdir / out_name
    try:
        out_bytes = transpose_score(
            raw, interval, out_path, target_parts=part_filter, measure_range=mr
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "job_id": jid,
        "filename": out_name,
        "measure_range": mr or "all",
        "revision": _revision(out_bytes),
        "validation": inspect_score(out_bytes),
        "render": _render_svgs_safe(out_bytes),
        "download_url": _job_file_url(jid, out_name),
    }


@app.post("/api/clef")
async def api_clef(
    target_clef: ClefKind = Form(...),
    octave_shift: int = Form(default=0),
    measure_range: str = Form(default=""),
    parts: str = Form(default=""),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    jid, jdir = _new_job_dir("clef")
    if file is not None:
        raw = await file.read()
        stem = Path(file.filename or "score").stem
    elif job_id and source_filename:
        p = _safe_job_dir(job_id) / Path(source_filename).name
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Source score not found")
        raw = _current_score(p, revision)
        stem = p.stem
    else:
        raise HTTPException(status_code=400, detail="Provide file or job_id + source_filename")

    part_filter = [x.strip() for x in parts.split(",") if x.strip()] or None
    mr = measure_range.strip() or None
    oct_tag = f"_{octave_shift:+d}oct".replace("+", "up").replace("-", "down") if octave_shift else ""
    out_name = f"{stem}_{target_clef}{oct_tag}.musicxml"
    out_path = jdir / out_name
    try:
        out_bytes, meta = convert_clef(
            raw,
            target_clef,
            out_path,
            target_parts=part_filter,
            octave_shift=octave_shift,
            measure_range=mr,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "job_id": jid,
        "filename": out_name,
        "meta": meta,
        "revision": _revision(out_bytes),
        "validation": inspect_score(out_bytes),
        "render": _render_svgs_safe(out_bytes),
        "download_url": _job_file_url(jid, out_name),
    }


@app.post("/api/score/cue-notes")
async def api_score_cue_notes(
    action: Literal["generate", "strip"] = Form(default="generate"),
    min_rest_bars: int = Form(default=8),
    cue_bars: int = Form(default=2),
    fit_octave: bool = Form(default=True),
    allow_cue_clef: bool = Form(default=False),
    include_unpitched_targets: bool = Form(default=False),
    parts: str = Form(default=""),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    """Generate or strip orchestral Cue Notes on the loaded electronic full score."""
    jid, jdir = _new_job_dir("cues")
    if file is not None:
        raw = await _read_upload_bounded(file)
        stem = Path(file.filename or "score").stem
    elif job_id and source_filename:
        p = _safe_job_dir(job_id) / Path(source_filename).name
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Source score not found")
        raw = _current_score(p, revision)
        stem = p.stem
    else:
        raise HTTPException(status_code=400, detail="Provide file or job_id + source_filename")

    part_filter = [x.strip() for x in parts.split(",") if x.strip()] or None
    out_name = f"{stem}_{'cued' if action == 'generate' else 'nocues'}.musicxml"
    out_path = jdir / out_name

    def _run_cues() -> dict:
        if action == "strip":
            out_bytes, meta = strip_cue_notes(raw, out_path, target_parts=part_filter)
        else:
            out_bytes, meta = generate_cue_notes(
                raw,
                out_path,
                min_rest_bars=min_rest_bars,
                cue_bars=cue_bars,
                target_parts=part_filter,
                fit_octave=fit_octave,
                include_unpitched_targets=include_unpitched_targets,
                allow_cue_clef=allow_cue_clef,
            )
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "render": _render_svgs_safe(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run_cues)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/pitch-mode")
async def api_score_pitch_mode(
    target_mode: Literal["concert", "transposed"] = Form(default="concert"),
    preserve_octave_transposers: bool = Form(default=True),
    keyless_brass: bool = Form(default=False),
    include_preview: bool = Form(default=True),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    """Convert an entire electronic score losslessly between Concert Pitch (C Score) and Transposed Pitch."""
    jid, jdir = _new_job_dir("pitchmode")
    if file is not None:
        raw = await _read_upload_bounded(file)
        stem = _safe_slug(Path(file.filename or "score").stem, "score")
    elif job_id and source_filename:
        p = _safe_job_dir(job_id) / Path(source_filename).name
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Source score not found")
        raw = _current_score(p, revision)
        stem = _safe_slug(p.stem, "score")
    else:
        raise HTTPException(status_code=400, detail="Provide file or job_id + source_filename")

    out_name = f"{stem}_{target_mode}.musicxml"
    out_path = jdir / out_name

    def _run_pitch_mode() -> dict:
        out_bytes, meta = convert_score_pitch_mode(
            raw,
            target_mode,
            out_path,
            preserve_octave_transposers=preserve_octave_transposers,
            keyless_brass=keyless_brass,
        )
        resp: dict = {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }
        if include_preview:
            resp["validation"] = inspect_score(out_bytes)
            resp["render"] = _render_svgs_safe(out_bytes)
        return resp

    try:
        return await asyncio.to_thread(_run_pitch_mode)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


_HEX_COLOR_RE_STR = r"^#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$"
_MAX_LIBRARIAN_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MiB bounded upload cap (LIB38)


async def _read_upload_bounded(file: UploadFile, *, max_bytes: int = _MAX_LIBRARIAN_UPLOAD_BYTES) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail=f"上传乐谱超过大小限制 ({max_bytes // (1024 * 1024)} MiB)")
        chunks.append(chunk)
    return b"".join(chunks)


async def _load_score_input(
    *,
    file: UploadFile | None,
    job_id: str | None,
    source_filename: str | None,
    revision: str | None,
    label: str = "score",
    max_bytes: int = _MAX_LIBRARIAN_UPLOAD_BYTES,
) -> tuple[bytes, str]:
    if file is not None:
        return await _read_upload_bounded(file, max_bytes=max_bytes), Path(file.filename or label).stem
    if job_id and source_filename:
        p = _safe_job_dir(job_id) / Path(source_filename).name
        if not p.is_file():
            raise HTTPException(status_code=404, detail=f"Source {label} not found")
        return _current_score(p, revision), p.stem
    raise HTTPException(status_code=400, detail=f"Provide {label} upload or job_id + source_filename")


def _validate_pencil_color(color: str) -> str:
    import re

    cleaned = (color or "").strip()
    if not re.fullmatch(_HEX_COLOR_RE_STR, cleaned):
        raise HTTPException(status_code=400, detail="pencil_color must be a valid hex color (#RRGGBB or #AARRGGBB)")
    return cleaned.upper()  # MusicXML 4.0 color XSD requires uppercase hex (LIB37)


@app.post("/api/score/errata-diff")
async def api_score_errata_diff(
    score_file: UploadFile | None = File(default=None),
    score_job_id: str | None = Form(default=None),
    score_filename: str | None = Form(default=None),
    score_revision: str | None = Form(default=None),
    part_file: UploadFile | None = File(default=None),
    part_job_id: str | None = Form(default=None),
    part_filename: str | None = Form(default=None),
    part_revision: str | None = Form(default=None),
    part_id: str | None = Form(default=None),
) -> dict:
    """Compare conductor full score against an individual orchestral part at sounding concert pitch."""
    score_raw, _ = await _load_score_input(
        file=score_file, job_id=score_job_id, source_filename=score_filename, revision=score_revision, label="score"
    )
    part_raw, _ = await _load_score_input(
        file=part_file, job_id=part_job_id, source_filename=part_filename, revision=part_revision, label="part"
    )
    norm_pid = (part_id or "").strip() or None

    def _run_diff() -> dict:
        rep = diff_score_vs_part(score_raw, part_raw, part_id=norm_pid)
        return {"report": rep.to_dict(), "markdown": rep.to_markdown()}

    try:
        return await asyncio.to_thread(_run_diff)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/propagate-bowings")
async def api_score_propagate_bowings(
    source_part_id: str = Form(...),
    target_part_ids: str = Form(...),
    start_bar: int = Form(default=1, ge=1),
    end_bar: int | None = Form(default=None, ge=1),
    include_bowings: bool = Form(default=True),
    include_articulations: bool = Form(default=True),
    include_fingerings: bool = Form(default=False),
    include_slurs: bool = Form(default=True),
    require_same_duration: bool = Form(default=True),
    overwrite_existing: bool = Form(default=False),
    tag_as_rehearsal_layer: bool = Form(default=True),
    pencil_color: str = Form(default="#1E40AF"),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    """Propagate concertmaster bowings, articulations, fingerings & balanced slurs onto target sections."""
    color = _validate_pencil_color(pencil_color)
    targets = [x.strip() for x in target_part_ids.split(",") if x.strip()]
    if not targets:
        raise HTTPException(status_code=400, detail="target_part_ids must contain at least one target part")
    raw, stem = await _load_score_input(file=file, job_id=job_id, source_filename=source_filename, revision=revision)
    jid, jdir = _new_job_dir("bowings")
    out_name = f"{stem}_bowings.musicxml"
    out_path = jdir / out_name

    def _run_prop() -> dict:
        out_bytes, meta = propagate_concertmaster_bowings(
            raw,
            source_part_id=source_part_id.strip(),
            target_part_ids=targets,
            start_bar=start_bar,
            end_bar=end_bar,
            include_bowings=include_bowings,
            include_articulations=include_articulations,
            include_fingerings=include_fingerings,
            include_slurs=include_slurs,
            require_same_duration=require_same_duration,
            overwrite_existing=overwrite_existing,
            tag_as_rehearsal_layer=tag_as_rehearsal_layer,
            pencil_color=color,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "render": _render_svgs_safe(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run_prop)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/vide-cut")
async def api_score_vide_cut(
    start_bar: int = Form(..., ge=1),
    end_bar: int = Form(..., ge=1),
    mode: Literal["mark", "excise"] = Form(default="mark"),
    cut_id: str = Form(default="1"),
    preserve_measure_numbers: bool = Form(default=True),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    """Apply orchestral Vi-de cut marking or performing-copy excision preserving printed measure numbers."""
    raw, stem = await _load_score_input(file=file, job_id=job_id, source_filename=source_filename, revision=revision)
    jid, jdir = _new_job_dir("vide")
    out_name = f"{stem}_vide_{mode}.musicxml"
    out_path = jdir / out_name

    def _run_vide() -> dict:
        out_bytes, meta = apply_vide_cut(
            raw,
            start_bar=start_bar,
            end_bar=end_bar,
            mode=mode,
            cut_id=cut_id,
            preserve_measure_numbers=preserve_measure_numbers,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "render": _render_svgs_safe(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run_vide)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/rehearsal-layer")
async def api_score_rehearsal_layer(
    action: Literal["inspect", "tag", "strip"] = Form(...),
    pencil_color: str = Form(default="#1E40AF"),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
    urtext_file: UploadFile | None = File(default=None),
    urtext_job_id: str | None = Form(default=None),
    urtext_filename: str | None = Form(default=None),
    urtext_revision: str | None = Form(default=None),
) -> dict:
    """Inspect, tag (relative to Urtext baseline), or strip the non-destructive Rehearsal Pencil Layer."""
    raw, stem = await _load_score_input(file=file, job_id=job_id, source_filename=source_filename, revision=revision)

    color = _validate_pencil_color(pencil_color)
    if action == "inspect":
        try:
            meta = await asyncio.to_thread(inspect_rehearsal_layer, raw, pencil_color=color)
            return {"action": "inspect", "meta": meta}
        except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    urtext_raw: bytes | None = None
    if action == "tag":
        urtext_raw, _ = await _load_score_input(
            file=urtext_file,
            job_id=urtext_job_id,
            source_filename=urtext_filename,
            revision=urtext_revision,
            label="urtext",
        )

    jid, jdir = _new_job_dir("rehearsal")
    out_name = f"{stem}_{'rehearsal' if action == 'tag' else 'urtext'}.musicxml"
    out_path = jdir / out_name

    def _run_layer() -> dict:
        if action == "tag":
            assert urtext_raw is not None
            out_bytes, meta = tag_rehearsal_layer(raw, urtext_raw, pencil_color=color)
        else:
            out_bytes, meta = strip_rehearsal_layer(raw, pencil_color=color)
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "action": action,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "render": _render_svgs_safe(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run_layer)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/condense-winds")
async def api_score_condense_winds(
    part_id_1: str = Form(...),
    part_id_2: str = Form(...),
    combined_name: str = Form(default=""),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    """Condense two same-transposition wind/brass parts onto a single shared orchestral staff (a 2 / 1. / 2.)."""
    raw, stem = await _load_score_input(file=file, job_id=job_id, source_filename=source_filename, revision=revision)
    jid, jdir = _new_job_dir("condense")
    out_name = f"{stem}_condensed.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = condense_wind_parts(raw, part_id_1.strip(), part_id_2.strip(), combined_name=combined_name)
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/explode-winds")
async def api_score_explode_winds(
    part_id: str = Form(...),
    name_1: str = Form(default=""),
    name_2: str = Form(default=""),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    """Explode a condensed shared wind/brass staff into two clean individual player parts."""
    raw, stem = await _load_score_input(file=file, job_id=job_id, source_filename=source_filename, revision=revision)
    jid, jdir = _new_job_dir("explode")
    out_name = f"{stem}_exploded.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = explode_condensed_part(raw, part_id.strip(), name_1=name_1, name_2=name_2)
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _safe_slug(raw: str, fallback: str = "score") -> str:
    import re
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (raw or "").strip()).strip("._")
    return cleaned[:80] or fallback


@app.post("/api/score/substitute-instrument")
async def api_score_substitute_instrument(
    part_id: str = Form(...),
    target_instrument: str = Form(...),
    preserve_keyless_brass: bool = Form(default=False),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    """One-click orchestral transposing-instrument substitution preserving exact sounding pitch."""
    tgt_key = (target_instrument or "").strip().lower()
    if tgt_key not in INSTRUMENT_SPECS:
        raise HTTPException(status_code=400, detail=f"Unsupported target instrument: {target_instrument!r}")
    raw, stem = await _load_score_input(file=file, job_id=job_id, source_filename=source_filename, revision=revision)
    jid, jdir = _new_job_dir("subst")
    out_name = f"{_safe_slug(stem)}_{tgt_key}.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = substitute_transposing_instrument(
            raw, part_id.strip(), tgt_key, preserve_keyless_brass=preserve_keyless_brass
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/concert-layout")
async def api_score_concert_layout(
    preset: str = Form(default="b4"),
    consolidate_multirests: bool = Form(default=True),
    binding_margin_mm: float | None = Form(default=None),
    start_page_number: int = Form(default=1),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    """Apply orchestral concert paper sizing (A4 / B4 / 9x12 / 10x13) with binding margins & multi-rests."""
    preset_key = (preset or "b4").strip().lower()
    if preset_key not in CONCERT_PAPER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported paper preset: {preset!r}")
    if start_page_number < 1 or start_page_number > 9999:
        raise HTTPException(status_code=400, detail="start_page_number must be between 1 and 9999")
    raw, stem = await _load_score_input(file=file, job_id=job_id, source_filename=source_filename, revision=revision)
    jid, jdir = _new_job_dir("layout")
    out_name = f"{_safe_slug(stem)}_{preset_key}.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = apply_concert_page_layout(
            raw,
            preset=preset_key,
            consolidate_multirests=consolidate_multirests,
            binding_margin_mm=binding_margin_mm,
            start_page_number=start_page_number,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/export-booklet")
async def api_score_export_booklet(
    file: UploadFile = File(...),
    preset: str = Form(default="b4"),
    add_fold_marks: bool = Form(default=True),
) -> dict:
    """Impose an exported score/part PDF into a 2-up duplex saddle-stitch concert booklet PDF."""
    preset_key = (preset or "b4").strip().lower()
    if preset_key not in CONCERT_PAPER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported booklet preset: {preset!r}")
    raw_pdf = await _read_upload_bounded(file, max_bytes=80 * 1024 * 1024)
    stem = _safe_slug(Path(file.filename or "part.pdf").stem, "part")
    jid, jdir = _new_job_dir("booklet")
    out_name = f"{stem}_{preset_key}_booklet.pdf"
    out_path = jdir / out_name

    def _run() -> dict:
        out_pdf, meta = impose_duplex_booklet_pdf(raw_pdf, preset=preset_key, add_fold_marks=add_fold_marks)
        out_path.write_bytes(out_pdf)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/optimize-page-turns")
async def api_score_optimize_page_turns(
    file: UploadFile = File(...),
    preset: str = Form(default="b4"),
    target_bars_per_page: int = Form(default=0),
    turn_window_bars: int = Form(default=8),
    insert_vs_warnings: bool = Form(default=True),
    consolidate_multirests: bool = Form(default=True),
    start_page_number: int = Form(default=1),
) -> dict:
    """Optimize orchestral odd-page (recto) page turns against rest windows and insert V.S. warnings when needed."""
    preset_key = (preset or "b4").strip().lower()
    if preset_key not in CONCERT_PAPER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported paper preset: {preset!r}")
    if start_page_number < 1 or start_page_number > 9999:
        raise HTTPException(status_code=400, detail="start_page_number must be between 1 and 9999")
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("pageturns")
    out_name = f"{stem}_{preset_key}_turns.musicxml"
    out_path = jdir / out_name
    t_bars = target_bars_per_page if target_bars_per_page >= 4 else None

    def _run() -> dict:
        out_bytes, meta = optimize_page_turns(
            raw,
            preset=preset_key,
            target_bars_per_page=t_bars,
            turn_window_bars=turn_window_bars,
            insert_vs_warnings=insert_vs_warnings,
            consolidate_multirests=consolidate_multirests,
            start_page_number=start_page_number,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/split-divisi")
async def api_score_split_divisi(
    file: UploadFile = File(...),
    part_id: str = Form(default="P1"),
    start_bar: int = Form(default=0),
    end_bar: int = Form(default=0),
) -> dict:
    """Split a string part's chords or dual voices into two outside/inside desk parts (div. 1 / div. 2)."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("divisi_split")
    out_name = f"{stem}_divisi_split.musicxml"
    out_path = jdir / out_name
    sb = start_bar if start_bar >= 1 else None
    eb = end_bar if end_bar >= 1 else None

    def _run() -> dict:
        out_bytes, meta = split_string_divisi(raw, part_id=(part_id or "P1").strip(), start_bar=sb, end_bar=eb)
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/condense-divisi")
async def api_score_condense_divisi(
    file: UploadFile = File(...),
    upper_part_id: str = Form(...),
    lower_part_id: str = Form(...),
    combined_name: str = Form(default=""),
) -> dict:
    """Condense two split string desk parts back into a single unified string part (div. / unis.)."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("divisi_condense")
    out_name = f"{stem}_divisi_condensed.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = condense_string_divisi(
            raw,
            upper_part_id=upper_part_id.strip(),
            lower_part_id=lower_part_id.strip(),
            combined_name=combined_name.strip() or None,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/convert-clef")
async def api_score_convert_clef(
    file: UploadFile = File(...),
    part_id: str = Form(default="P1"),
    target_clef: str = Form(default="auto_ledger"),
    start_bar: int = Form(default=1),
    end_bar: int = Form(default=0),
) -> dict:
    """Switch clef over a bar range or run Auto-Ledger Clef Optimizer (Viola/Cello/Bassoon/Trombone)."""
    clef_key = (target_clef or "auto_ledger").strip().lower()
    if clef_key != "auto_ledger" and clef_key not in CLEF_SPECS:
        raise HTTPException(status_code=400, detail=f"Unsupported target_clef: {target_clef!r}")
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("clef")
    out_name = f"{stem}_clef_{clef_key}.musicxml"
    out_path = jdir / out_name
    eb = end_bar if end_bar >= 1 else None

    def _run() -> dict:
        out_bytes, meta = convert_part_clef(
            raw,
            part_id=(part_id or "P1").strip(),
            target_clef=clef_key,  # type: ignore[arg-type]
            start_bar=max(1, start_bar),
            end_bar=eb,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/renumber-rehearsals")
async def api_score_renumber_rehearsals(
    file: UploadFile = File(...),
    style: Literal["letters_skip_i", "letters_all", "measure_numbers", "numbers_seq"] = Form(default="letters_skip_i"),
    start_letter: str = Form(default="A"),
    interval_bars: int = Form(default=0),
    sync_all_parts: bool = Form(default=True),
) -> dict:
    """Re-letter or generate uniform orchestral rehearsal marks (Gould skip-I, boxed measure numbers, sequential)."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("rehearsal_renum")
    out_name = f"{stem}_rehearsals.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = renumber_rehearsal_marks(
            raw,
            style=style,
            start_letter=start_letter,
            interval_bars=max(0, interval_bars),
            sync_all_parts=sync_all_parts,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/audit-consistency")
async def api_score_audit_consistency(file: UploadFile = File(...)) -> dict:
    """Full-orchestra structural consistency audit across all parts (measure count, meter, rehearsal marks, repeats, fermatas, tempo)."""
    raw = await _read_upload_bounded(file)

    def _run() -> dict:
        return audit_score_consistency(raw)

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/sync-structural")
async def api_score_sync_structural(file: UploadFile = File(...)) -> dict:
    """One-click master-part -> all-parts structural synchronizer (rehearsal marks, time signatures, repeats, fermatas, tempos)."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("sync_struct")
    out_name = f"{stem}_synced.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = sync_structural_marks(raw)
        audit_after = audit_score_consistency(out_bytes)
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "audit_after": audit_after,
            "revision": _revision(out_bytes),
            "validation": inspect_score(out_bytes),
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/stage-desk-kit")
async def api_score_stage_desk_kit(
    file: UploadFile = File(...),
    roster_preset: str = Form(default="classical_12_10_8_8_6"),
    paper_preset: str = Form(default="b4"),
    engrave_with_musescore: bool = Form(default=True),
) -> dict:
    """Generate a stage-ready Orchestra Desk Distribution Print Kit ZIP (Cover + TOC + desk-stamped part PDFs)."""
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported roster_preset: {roster_preset!r}")
    paper_key = (paper_preset or "b4").strip().lower()
    if paper_key not in CONCERT_PAPER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported paper_preset: {paper_preset!r}")
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("desk_kit")
    out_name = f"{stem}_{roster_key}_stage_kit.zip"
    out_path = jdir / out_name

    def _run() -> dict:
        def _ms_render(pid: str, single_xml: bytes) -> bytes:
            laid_xml, _ = apply_concert_page_layout(single_xml, preset=paper_key, consolidate_multirests=True)
            tmp_xml = jdir / f"_part_{_safe_slug(pid, 'p')}.musicxml"
            tmp_pdf = jdir / f"_part_{_safe_slug(pid, 'p')}.pdf"
            tmp_xml.write_bytes(laid_xml)
            try:
                convert_with_musescore(tmp_xml, tmp_pdf)
                if tmp_pdf.is_file() and tmp_pdf.stat().st_size > 100:
                    return tmp_pdf.read_bytes()
            finally:
                tmp_xml.unlink(missing_ok=True)
                tmp_pdf.unlink(missing_ok=True)
            raise RuntimeError("MuseScore part PDF render unavailable")

        zip_bytes, meta = build_stage_desk_kit_zip(
            raw,
            roster_preset=roster_key,
            paper_preset=paper_key,
            part_pdf_renderer=_ms_render if engrave_with_musescore else None,
        )
        out_path.write_bytes(zip_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/standardize-order")
async def api_score_standardize_order(
    file: UploadFile = File(...),
    preset: str = Form(default="philharmonic_full"),
    add_section_brackets: bool = Form(default=True),
) -> dict:
    """Reorder full-score parts into Berlin Philharmonic / Bärenreiter order & rebuild `<part-group>` brackets."""
    preset_key = (preset or "philharmonic_full").strip().lower()
    if preset_key not in ("philharmonic_full", "chamber_strings_first"):
        raise HTTPException(status_code=400, detail=f"Unsupported score order preset: {preset!r}")
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("std_order")
    out_name = f"{stem}_std_order.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = standardize_orchestral_score_order(
            raw, preset=preset_key, add_section_brackets=add_section_brackets
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/piano-reduction")
async def api_score_piano_reduction(
    file: UploadFile = File(...),
    append_to_score: bool = Form(default=False),
    include_cues: bool = Form(default=True),
) -> dict:
    """Synthesize a playable Concert-Pitch 2-Staff Conductor Piano Reduction (standalone or appended to full score)."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("piano_red")
    out_name = f"{stem}_with_reduction.musicxml" if append_to_score else f"{stem}_piano_reduction.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = build_conductor_piano_reduction(
            raw, append_to_score=append_to_score, include_cues=include_cues
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/instrumentation")
async def api_score_instrumentation(
    file: UploadFile = File(...),
    roster_preset: str = Form(default="classical_12_10_8_8_6"),
) -> dict:
    """Compute Daniels' standard orchestral instrumentation shorthand, range audit & concert duration."""
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported roster_preset: {roster_preset!r}")
    raw = await _read_upload_bounded(file)
    try:
        return await asyncio.to_thread(analyze_orchestral_instrumentation, raw, roster_preset=roster_key)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/instrumentation-pdf")
async def api_score_instrumentation_pdf(
    file: UploadFile = File(...),
    roster_preset: str = Form(default="classical_12_10_8_8_6"),
) -> dict:
    """Render a CJK-capable Urtext Librarian Instrumentation, Range Audit & Timing Sheet PDF."""
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported roster_preset: {roster_preset!r}")
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("inst_sheet")
    out_name = f"{stem}_instrumentation_sheet.pdf"
    out_path = jdir / out_name

    def _run() -> dict:
        pdf_bytes, info = build_instrumentation_report_pdf(raw, roster_preset=roster_key)
        out_path.write_bytes(pdf_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": info,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _parse_omr_uncertain_json_strict(omr_uncertain_json: str) -> list[dict] | None:
    """Strictly validate `omr_uncertain_json` payload (reject non-list JSON / non-dict items / invalid part_index with HTTP 400 — B18c)."""
    if not omr_uncertain_json or not omr_uncertain_json.strip():
        return None
    try:
        parsed_u = json.loads(omr_uncertain_json)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid omr_uncertain_json: {exc}") from exc
    if not isinstance(parsed_u, list):
        raise HTTPException(status_code=400, detail="omr_uncertain_json must be a JSON array of objects")
    out: list[dict] = []
    for idx, item in enumerate(parsed_u):
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail=f"omr_uncertain_json[{idx}] must be a JSON object")
        if "part_index" in item:
            pi = item["part_index"]
            if not isinstance(pi, int) or isinstance(pi, bool) or pi < 0:
                raise HTTPException(status_code=400, detail=f"omr_uncertain_json[{idx}].part_index must be a non-negative integer")
        out.append(item)
    return out


@app.post("/api/score/preconcert-readiness")
async def api_score_preconcert_readiness(
    file: UploadFile = File(...),
    roster_preset: str = Form(default="classical_12_10_8_8_6"),
    order_preset: str = Form(default="philharmonic_full"),
    paper_preset: str = Form(default="b4"),
    long_rest_threshold: int = Form(default=12),
    omr_uncertain_json: str = Form(default=""),
) -> dict:
    """Run 5-pillar Berlin-Philharmonic Pre-Concert Stage-Readiness Audit (0-100 score + Go/No-Go grade)."""
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported roster_preset: {roster_preset!r}")
    ord_key = (order_preset or "philharmonic_full").strip().lower()
    if ord_key not in ("philharmonic_full", "chamber_strings_first"):
        raise HTTPException(status_code=400, detail=f"Unsupported order_preset: {order_preset!r}")
    paper_key = (paper_preset or "b4").strip().lower()
    if paper_key not in CONCERT_PAPER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported paper_preset: {paper_preset!r}")
    extra_uncertain = _parse_omr_uncertain_json_strict(omr_uncertain_json)
    raw = await _read_upload_bounded(file)
    try:
        return await asyncio.to_thread(
            audit_preconcert_readiness,
            raw,
            roster_preset=roster_key,
            order_preset=ord_key,
            paper_preset=paper_key,
            long_rest_threshold=max(4, min(64, int(long_rest_threshold))),
            extra_omr_uncertain=extra_uncertain,
        )
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/preconcert-readiness-pdf")
async def api_score_preconcert_readiness_pdf(
    file: UploadFile = File(...),
    roster_preset: str = Form(default="classical_12_10_8_8_6"),
    order_preset: str = Form(default="philharmonic_full"),
    paper_preset: str = Form(default="b4"),
    long_rest_threshold: int = Form(default=12),
    omr_uncertain_json: str = Form(default=""),
) -> dict:
    """Render an Urtext A4 Pre-Concert Stage-Readiness Certificate PDF."""
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported roster_preset: {roster_preset!r}")
    ord_key = (order_preset or "philharmonic_full").strip().lower()
    if ord_key not in ("philharmonic_full", "chamber_strings_first"):
        raise HTTPException(status_code=400, detail=f"Unsupported order_preset: {order_preset!r}")
    paper_key = (paper_preset or "b4").strip().lower()
    if paper_key not in CONCERT_PAPER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported paper_preset: {paper_preset!r}")
    extra_uncertain = _parse_omr_uncertain_json_strict(omr_uncertain_json)
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("readiness_cert")
    out_name = f"{stem}_readiness_certificate.pdf"
    out_path = jdir / out_name

    def _run() -> dict:
        pdf_bytes, rep = build_preconcert_readiness_pdf(
            raw,
            roster_preset=roster_key,
            order_preset=ord_key,
            paper_preset=paper_key,
            long_rest_threshold=max(4, min(64, int(long_rest_threshold))),
            extra_omr_uncertain=extra_uncertain,
        )
        out_path.write_bytes(pdf_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": rep,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/auto-prepare")
async def api_score_auto_prepare(
    file: UploadFile = File(...),
    order_preset: str = Form(default="philharmonic_full"),
    paper_preset: str = Form(default="b4"),
    roster_preset: str = Form(default="classical_12_10_8_8_6"),
    add_cues: bool = Form(default=True),
    min_rest_bars: int = Form(default=12),
    omr_uncertain_json: str = Form(default=""),
) -> dict:
    """One-click Berlin-Philharmonic stage preparation (Order -> Sync -> Cue Notes -> Concert Layout/Turns)."""
    ord_key = (order_preset or "philharmonic_full").strip().lower()
    if ord_key not in ("philharmonic_full", "chamber_strings_first"):
        raise HTTPException(status_code=400, detail=f"Unsupported order_preset: {order_preset!r}")
    paper_key = (paper_preset or "b4").strip().lower()
    if paper_key not in CONCERT_PAPER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported paper_preset: {paper_preset!r}")
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported roster_preset: {roster_preset!r}")
    extra_uncertain = _parse_omr_uncertain_json_strict(omr_uncertain_json)
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("auto_prep")
    out_name = f"{stem}_stage_ready.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = auto_prepare_orchestral_score(
            raw,
            order_preset=ord_key,
            paper_preset=paper_key,
            roster_preset=roster_key,
            add_cues=add_cues,
            min_rest_bars=max(4, min(64, int(min_rest_bars))),
            extra_omr_uncertain=extra_uncertain,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/strip-omr-uncertain")
async def api_score_strip_omr_uncertain(
    request: Request,
    file: UploadFile = File(...),
) -> dict:
    """Remove all (when target_json field is omitted) or one targeted (beta12) reviewed `GSCORE_UNCERTAIN:` OMR marker while preserving co-located `<sound>`/`<listening>`."""
    raw = await _read_upload_bounded(file)
    form = await request.form()
    parsed_target: dict | None = None
    if "target_json" in form:
        tj_val = form.get("target_json")
        if not isinstance(tj_val, str) or not tj_val.strip():
            raise HTTPException(status_code=400, detail="target_json must be a non-empty JSON object when provided")
        try:
            obj = json.loads(tj_val)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid target_json: {exc}") from exc
        if not isinstance(obj, dict) or not obj:
            raise HTTPException(status_code=400, detail="target_json must decode to a non-empty JSON object")
        parsed_target = obj
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("strip_omr_unc")
    out_name = f"{stem}_omr_reviewed.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = strip_omr_uncertain_markers(raw, target=parsed_target)
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/notation-hygiene")
async def api_score_notation_hygiene(
    file: UploadFile = File(...),
    cautionary_style: str = Form(default="parentheses"),
    add_courtesy_next_bar: bool = Form(default=True),
    add_courtesy_cross_octave: bool = Form(default=True),
    close_unclosed_wedges: bool = Form(default=True),
    dedup_consecutive_dynamics: bool = Form(default=True),
) -> dict:
    """Apply orchestral courtesy/cautionary accidentals, close unclosed wedges, and clean duplicate dynamics."""
    style = (cautionary_style or "parentheses").strip().lower()
    if style not in ("parentheses", "plain"):
        raise HTTPException(status_code=400, detail=f"Unsupported cautionary_style: {cautionary_style!r}")
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("hygiene")
    out_name = f"{stem}_hygiene.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = apply_orchestral_notation_hygiene(
            raw,
            cautionary_style=style,
            add_courtesy_next_bar=add_courtesy_next_bar,
            add_courtesy_cross_octave=add_courtesy_cross_octave,
            close_unclosed_wedges=close_unclosed_wedges,
            dedup_consecutive_dynamics=dedup_consecutive_dynamics,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/bowing-template/export")
async def api_score_bowing_template_export(
    file: UploadFile = File(...),
    edition_name: str = Form(default=""),
    conductor: str = Form(default=""),
    concertmaster: str = Form(default=""),
    strings_only: bool = Form(default=True),
) -> dict:
    """Export a portable Concertmaster Bowing & Articulation Master Package (`.gmbow.json`)."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("bow_export")
    out_name = f"{stem}.gmbow.json"
    out_path = jdir / out_name

    def _run() -> dict:
        pkg = export_bowing_template(
            raw,
            edition_name=edition_name,
            conductor=conductor,
            concertmaster=concertmaster,
            strings_only=strings_only,
        )
        out_path.write_text(json.dumps(pkg, ensure_ascii=False, indent=2), encoding="utf-8")
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": {k: v for k, v in pkg.items() if k != "sections"},
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/bowing-template/import")
async def api_score_bowing_template_import(
    file: UploadFile = File(...),
    template_file: UploadFile = File(...),
    overwrite_existing: bool = Form(default=False),
    tag_as_rehearsal_layer: bool = Form(default=True),
) -> dict:
    """Import and apply a `.gmbow.json` Concertmaster Bowing Package onto a MusicXML score."""
    raw = await _read_upload_bounded(file)
    tpl_raw = await _read_upload_bounded(template_file)
    try:
        tpl_data = json.loads(tpl_raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid bowing package JSON: {exc}") from exc
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("bow_import")
    out_name = f"{stem}_bowed.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = import_bowing_template(
            raw,
            tpl_data,
            overwrite_existing=overwrite_existing,
            tag_as_rehearsal_layer=tag_as_rehearsal_layer,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, TypeError, KeyError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/percussion-plan")
async def api_score_percussion_plan(
    file: UploadFile = File(...),
    min_changeover_bars: int = Form(default=2),
    merge_gap_bars: int = Form(default=4),
    standard_timpani_drums: int = Form(default=4),
) -> dict:
    """Analyze Timpani tuning/retuning and compute optimal Percussion battery player assignment."""
    raw = await _read_upload_bounded(file)
    try:
        return await asyncio.to_thread(
            analyze_percussion_assignment,
            raw,
            min_changeover_bars=max(0, min(32, int(min_changeover_bars))),
            merge_gap_bars=max(0, min(32, int(merge_gap_bars))),
            standard_timpani_drums=max(2, min(6, int(standard_timpani_drums))),
        )
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/percussion-plan-pdf")
async def api_score_percussion_plan_pdf(
    file: UploadFile = File(...),
    min_changeover_bars: int = Form(default=2),
    merge_gap_bars: int = Form(default=4),
    standard_timpani_drums: int = Form(default=4),
) -> dict:
    """Render an Urtext A4 Percussion & Timpani Stage Assignment Sheet PDF."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("perc_pdf")
    out_name = f"{stem}_percussion_assignment.pdf"
    out_path = jdir / out_name

    def _run() -> dict:
        rep = analyze_percussion_assignment(
            raw,
            min_changeover_bars=max(0, min(32, int(min_changeover_bars))),
            merge_gap_bars=max(0, min(32, int(merge_gap_bars))),
            standard_timpani_drums=max(2, min(6, int(standard_timpani_drums))),
        )
        pdf_bytes = build_percussion_assignment_pdf(rep)
        out_path.write_bytes(pdf_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": rep,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/conductor-roadmap")
async def api_score_conductor_roadmap(
    file: UploadFile = File(...),
    long_unmarked_gap: int = Form(default=24),
) -> dict:
    """Compute a conductor's structural & wall-clock timing roadmap with podium hazard alerts."""
    raw = await _read_upload_bounded(file)
    try:
        return await asyncio.to_thread(
            analyze_conductor_roadmap,
            raw,
            long_unmarked_gap=max(8, min(128, int(long_unmarked_gap))),
        )
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/conductor-roadmap-pdf")
async def api_score_conductor_roadmap_pdf(
    file: UploadFile = File(...),
    long_unmarked_gap: int = Form(default=24),
) -> dict:
    """Render an overflow-proof Urtext A4 Conductor Structural & Wall-Clock Timing Blueprint PDF."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("roadmap_pdf")
    out_name = f"{stem}_conductor_roadmap.pdf"
    out_path = jdir / out_name

    def _run() -> dict:
        rep = analyze_conductor_roadmap(
            raw,
            long_unmarked_gap=max(8, min(128, int(long_unmarked_gap))),
        )
        pdf_bytes = build_conductor_roadmap_pdf(rep)
        out_path.write_bytes(pdf_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": rep,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/audit-bowings")
async def api_score_audit_bowings(
    file: UploadFile = File(...),
    auto_fix_dangling_arco: bool = Form(default=False),
    entrance_rest_threshold: int = Form(default=4),
) -> dict:
    """Audit string sections for pizz/bow contradictions, cross-section conflicts, dangling mutes & bare entrances."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("bow_audit")
    out_name = f"{stem}_arco_fixed.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, rep = audit_string_bowings(
            raw,
            auto_fix_dangling_arco=auto_fix_dangling_arco,
            entrance_rest_threshold=max(2, min(32, int(entrance_rest_threshold))),
        )
        res: dict[str, Any] = {"job_id": jid, "meta": rep, **rep}
        if auto_fix_dangling_arco:
            _write_score(out_path, out_bytes)
            res["filename"] = out_name
            res["download_url"] = _job_file_url(jid, out_name)
        return res

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/simplify-enharmonics")
async def api_score_simplify_enharmonics(
    file: UploadFile = File(...),
    prefer_flats_at_six: bool = Form(default=True),
    simplify_double_accidentals: bool = Form(default=True),
    simplify_white_key_enharmonics: bool = Form(default=True),
) -> dict:
    """Simplify extreme keys (|fifths|>=7, optional 6#->6b) & awkward enharmonics with 100% sounding MIDI invariance."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("enharmonic")
    out_name = f"{stem}_simplified.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = simplify_orchestral_enharmonics(
            raw,
            prefer_flats_at_six=prefer_flats_at_six,
            simplify_double_accidentals=simplify_double_accidentals,
            simplify_white_key_enharmonics=simplify_white_key_enharmonics,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/audit-playability")
async def api_score_audit_playability(
    file: UploadFile = File(...),
    max_wind_breath_beats: float = Form(default=12.0),
    auto_insert_breaths: bool = Form(default=False),
) -> dict:
    """Audit orchestral instrument ranges (sounding MIDI) & wind/brass breath windows, optionally inserting breaths."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("playability")
    out_name = f"{stem}_breaths.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, rep = audit_orchestral_playability(
            raw,
            max_wind_breath_beats=max(4.0, min(64.0, float(max_wind_breath_beats))),
            auto_insert_breaths=auto_insert_breaths,
        )
        res: dict[str, Any] = {"job_id": jid, "meta": rep, **rep}
        if auto_insert_breaths:
            _write_score(out_path, out_bytes)
            res["filename"] = out_name
            res["download_url"] = _job_file_url(jid, out_name)
        return res

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/backprop-part")
async def api_score_backprop_part(
    score_file: UploadFile = File(...),
    part_file: UploadFile = File(...),
    target_part_id: str = Form(default=""),
    sync_scope: Literal["bowings_and_articulations", "bowings_and_dynamics", "full_with_pitches"] = Form(default="bowings_and_dynamics"),
    tag_rehearsal_layer: bool = Form(default=False),
) -> dict:
    """Back-propagate markings (and optionally transposed-safe pitches) from an edited Part into the Full Score."""
    score_raw = await _read_upload_bounded(score_file)
    part_raw = await _read_upload_bounded(part_file)
    stem = _safe_slug(Path(score_file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("backprop")
    out_name = f"{stem}_backprop.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, meta = backpropagate_part_to_score(
            score_raw,
            part_raw,
            target_part_id=target_part_id.strip() or None,
            sync_scope=sync_scope,
            tag_rehearsal_layer=tag_rehearsal_layer,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/concert-program-pdf")
async def api_score_concert_program_pdf(
    files: list[UploadFile] = File(...),
    program_title: str = Form(default="Subscription Concert Program"),
    intermission_after_index: int = Form(default=1),
    intermission_minutes: int = Form(default=20),
    roster_preset: str = Form(default="classical_12_10_8_8_6"),
) -> dict:
    """Build a multi-work Concert Program Timing & Stage-Hand Changeover Matrix PDF."""
    if not files or len(files) > 24:
        raise HTTPException(status_code=400, detail="请提供 1 到 24 部音乐会曲目 MusicXML 文件")
    payloads: list[tuple[str, bytes]] = []
    for f in files:
        fname = Path(f.filename or "work.musicxml").name
        payloads.append((fname, await _read_upload_bounded(f)))
    jid, jdir = _new_job_dir("program_pdf")
    out_name = f"{_safe_slug(program_title, 'concert_program')}_changeover.pdf"
    out_path = jdir / out_name

    def _run() -> dict:
        plan = build_concert_program_plan(
            payloads,
            program_title=program_title,
            intermission_after_index=intermission_after_index,
            intermission_minutes=intermission_minutes,
            roster_preset=roster_preset,
        )
        pdf_bytes = build_concert_program_pdf(plan)
        out_path.write_bytes(pdf_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": plan,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/audit-doubling-mutes")
async def api_score_audit_doubling_mutes(
    file: UploadFile = File(...),
    auto_insert_prep_cues: bool = Form(default=False),
    tag_rehearsal_layer: bool = Form(default=False),
) -> dict:
    """Audit woodwind instrument doublings & brass/string mute changeovers with wall-clock timing & optional prep cues."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("doubling_mutes")
    out_name = f"{stem}_prep_cues.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, rep = audit_doubling_and_mutes(
            raw,
            auto_insert_prep_cues=auto_insert_prep_cues,
            tag_rehearsal_layer=tag_rehearsal_layer,
        )
        res: dict[str, Any] = {"job_id": jid, "meta": rep, **rep}
        if auto_insert_prep_cues:
            _write_score(out_path, out_bytes)
            res["filename"] = out_name
            res["download_url"] = _job_file_url(jid, out_name)
        return res

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/doubling-mute-pdf")
async def api_score_doubling_mute_pdf(file: UploadFile = File(...)) -> dict:
    """Generate an overflow-proof A4 Woodwind Doubling & Brass Mute Changeover Cue Sheet PDF."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("doubling_pdf")
    out_name = f"{stem}_doubling_mute_sheet.pdf"
    out_path = jdir / out_name

    def _run() -> dict:
        pdf_bytes, rep = build_doubling_mute_sheet_pdf(raw)
        out_path.write_bytes(pdf_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": rep,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/apply-errata-fixes")
async def api_score_apply_errata_fixes(
    score_file: UploadFile = File(...),
    part_file: UploadFile = File(...),
    target_part_id: str = Form(default=""),
    categories: str = Form(default="rehearsal_mark,time_signature,key_signature,tempo,dynamics"),
    tag_rehearsal_layer: bool = Form(default=False),
) -> dict:
    """Selectively apply authoritative Full-Score errata fixes directly into an orchestral Part."""
    score_raw = await _read_upload_bounded(score_file)
    part_raw = await _read_upload_bounded(part_file)
    stem = _safe_slug(Path(part_file.filename or "part.musicxml").stem, "part")
    jid, jdir = _new_job_dir("errata_fix")
    out_name = f"{stem}_errata_fixed.musicxml"
    out_path = jdir / out_name
    cat_list = [c.strip() for c in (categories or "").split(",") if c.strip()] or None

    def _run() -> dict:
        out_bytes, meta = apply_errata_fixes(
            score_raw,
            part_raw,
            target_part_id=target_part_id.strip() or None,
            categories=cat_list,
            tag_rehearsal_layer=tag_rehearsal_layer,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/rehearsal-click-track")
async def api_score_rehearsal_click_track(
    file: UploadFile = File(...),
    count_in_bars: int = Form(default=1),
    compound_subdivision: bool = Form(default=True),
    expand_repeats: bool = Form(default=True),
) -> dict:
    """Export a Standard Type-1 MIDI Click-Track & Tempo-Map with DAW cue markers."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("click_track")
    out_name = f"{stem}_click_track.mid"
    out_path = jdir / out_name

    def _run() -> dict:
        midi_bytes, meta = export_rehearsal_click_track(
            raw,
            count_in_bars=count_in_bars,
            compound_subdivision=compound_subdivision,
            expand_repeats=expand_repeats,
        )
        out_path.write_bytes(midi_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": meta,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/optimize-multirests")
async def api_score_optimize_multirests(
    file: UploadFile = File(...),
    min_rest_bars: int = Form(default=2),
    max_chunk_bars: int = Form(default=16),
    mark_tacet: bool = Form(default=True),
) -> dict:
    """Rebuild conductor-landmark-safe <multiple-rest> spans across all parts and mark TACET parts."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("multirest")
    out_name = f"{stem}_multirests.musicxml"
    out_path = jdir / out_name

    def _run() -> dict:
        out_bytes, rep = optimize_multirest_layout(
            raw,
            min_rest_bars=min_rest_bars,
            max_chunk_bars=max_chunk_bars,
            mark_tacet=mark_tacet,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": rep,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/extract-excerpt")
async def api_score_extract_excerpt(
    file: UploadFile = File(...),
    start_bar: int = Form(...),
    end_bar: int = Form(...),
    part_ids: str = Form(default=""),
    preserve_measure_numbers: bool = Form(default=True),
    excerpt_title: str = Form(default=""),
    include_lead_in_bars: int = Form(default=0),
) -> dict:
    """Extract a state-carrying orchestral audition or sectional rehearsal excerpt."""
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("excerpt")
    out_name = f"{stem}_excerpt_m{start_bar}_{end_bar}.musicxml"
    out_path = jdir / out_name
    pid_list = [p.strip() for p in (part_ids or "").split(",") if p.strip()] or None

    def _run() -> dict:
        out_bytes, rep = extract_orchestral_excerpt(
            raw,
            start_bar=start_bar,
            end_bar=end_bar,
            part_ids=pid_list,
            preserve_measure_numbers=preserve_measure_numbers,
            excerpt_title=excerpt_title,
            include_lead_in_bars=include_lead_in_bars,
        )
        _write_score(out_path, out_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": rep,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/library-manifest-pdf")
async def api_score_library_manifest_pdf(
    file: UploadFile = File(...),
    roster_preset: str = Form(default="classical_12_10_8_8_6"),
    archive_code: str = Form(default=""),
    conductor: str = Form(default=""),
) -> dict:
    """Generate an overflow-proof A4 Orchestra Library Production Archive & Desk Check-In/Out Manifest PDF."""
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported roster_preset: {roster_preset!r}")
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("lib_manifest")
    out_name = f"{stem}_library_manifest.pdf"
    out_path = jdir / out_name

    def _run() -> dict:
        pdf_bytes, rep = build_library_manifest_pdf(
            raw,
            roster_preset=roster_key,
            archive_code=archive_code,
            conductor=conductor,
        )
        out_path.write_bytes(pdf_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": rep,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/tour-archive-zip")
async def api_score_tour_archive_zip(
    file: UploadFile = File(...),
    roster_preset: str = Form(default="classical_12_10_8_8_6"),
    archive_code: str = Form(default=""),
    conductor: str = Form(default=""),
    optimize_multirests: bool = Form(default=True),
) -> dict:
    """Package a self-contained Orchestra Tour & Library Archive ZIP (Full Score + Parts + Manifest PDF + SHA-256 manifest.json)."""
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported roster_preset: {roster_preset!r}")
    raw = await _read_upload_bounded(file)
    stem = _safe_slug(Path(file.filename or "score.musicxml").stem, "score")
    jid, jdir = _new_job_dir("tour_archive")
    out_name = f"{stem}_tour_archive.zip"
    out_path = jdir / out_name

    def _run() -> dict:
        zip_bytes, rep = build_tour_archive_zip(
            raw,
            roster_preset=roster_key,
            archive_code=archive_code,
            conductor=conductor,
            optimize_multirests=optimize_multirests,
        )
        out_path.write_bytes(zip_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": rep,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/partbook-align")
async def api_score_partbook_align(
    files: list[UploadFile] = File(...),
    roster_preset: str = Form(default="classical_12_10_8_8_6"),
) -> dict:
    """Preview Berlin Philharmonic multi-movement seat alignment & TACET map across 1..12 movement scores."""
    if not files or len(files) > 12:
        raise HTTPException(status_code=400, detail="请选择 1 到 12 个乐章乐谱文件")
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported roster_preset: {roster_preset!r}")
    movements = [
        (Path(f.filename or f"mvt_{i:02d}.musicxml").name, await _read_upload_bounded(f))
        for i, f in enumerate(files, start=1)
    ]
    try:
        return await asyncio.to_thread(align_multimovement_parts, movements, roster_preset=roster_key)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/partbook-publish-zip")
async def api_score_partbook_publish_zip(
    request: Request,
    files: list[UploadFile] = File(...),
    preset: str = Form(default="b4"),
    roster_preset: str = Form(default="classical_12_10_8_8_6"),
    work_title: str = Form(default=""),
    composer: str = Form(default=""),
    orchestra_name: str = Form(default=""),
    archive_code: str = Form(default=""),
    add_cue_notes: bool = Form(default=False),
    impose_booklets: bool = Form(default=True),
    engrave_pdf: bool = Form(default=False),
    continuous_rehearsals: bool = Form(default=False),
) -> dict:
    """Publish complete Berlin Philharmonic Multi-Movement Part-Books ZIP (Covers + TACET + Duplex Booklets + Print Order Sheet + MusicXML + SHA-256 manifest)."""
    if not files or len(files) > 12:
        raise HTTPException(status_code=400, detail="请选择 1 到 12 个乐章乐谱文件")
    preset_key = (preset or "b4").strip().lower()
    if preset_key not in CONCERT_PAPER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported paper preset: {preset!r}")
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported roster_preset: {roster_preset!r}")

    movements = [
        (Path(f.filename or f"mvt_{i:02d}.musicxml").name, await _read_upload_bounded(f))
        for i, f in enumerate(files, start=1)
    ]
    raw_form = await request.form()
    raw_filter_vals = raw_form.getlist("part_filter_seat_keys")
    filter_keys: list[str] | None = None
    if raw_filter_vals:
        if len(raw_filter_vals) > 1:
            raise HTTPException(status_code=400, detail="part_filter_seat_keys must not be provided more than once")
        raw_val = raw_filter_vals[0]
        if not isinstance(raw_val, str):
            raise HTTPException(status_code=400, detail="part_filter_seat_keys must be a text field")
        raw_filter = raw_val.strip()
        if not raw_filter:
            raise HTTPException(status_code=400, detail="part_filter_seat_keys cannot be empty")
        if raw_filter.startswith("["):
            try:
                parsed = json.loads(raw_filter)
                if not isinstance(parsed, list) or not parsed:
                    raise ValueError("part_filter_seat_keys JSON must be a non-empty list of seat key strings")
                filter_keys = []
                for k in parsed:
                    if not isinstance(k, str) or not k.strip():
                        raise ValueError("part_filter_seat_keys JSON items must be non-empty strings")
                    filter_keys.append(k.strip())
            except (json.JSONDecodeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"Invalid part_filter_seat_keys: {exc}") from exc
        else:
            raw_parts = raw_filter.split(",")
            if any(not p.strip() for p in raw_parts):
                raise HTTPException(status_code=400, detail="part_filter_seat_keys contains an empty seat key")
            filter_keys = [p.strip() for p in raw_parts]
    stem = _safe_slug(work_title or Path(movements[0][0]).stem, "symphony")
    out_name = f"{stem}_partbooks.zip"

    def _run() -> dict:
        zip_bytes, rep = build_multimovement_partbooks_zip(
            movements,
            preset=preset_key,
            roster_preset=roster_key,
            work_title=work_title,
            composer=composer,
            orchestra_name=orchestra_name,
            archive_code=archive_code,
            add_cue_notes=add_cue_notes,
            impose_booklets=impose_booklets,
            engrave_pdf=engrave_pdf,
            continuous_rehearsals=continuous_rehearsals,
            part_filter_seat_keys=filter_keys,
        )
        jid, jdir = _new_job_dir("partbooks")
        out_path = jdir / out_name
        out_path.write_bytes(zip_bytes)
        return {
            "job_id": jid,
            "filename": out_name,
            "meta": rep,
            "download_url": _job_file_url(jid, out_name),
        }

    try:
        return await asyncio.to_thread(_run)
    except (ValueError, MalformedMusicXML, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/score/batch-process")
async def api_score_batch_process(
    task: Literal["concert_layout", "optimize_page_turns", "renumber_rehearsals", "sync_structural", "standardize_order", "preconcert_prepare", "notation_hygiene", "simplify_enharmonics", "auto_breath_marks", "auto_prep_cues", "optimize_multirests", "concert_score", "transposed_score", "cue_notes", "strip_rehearsal", "substitute_instrument", "split_parts", "errata_batch"] = Form(...),
    preset: str = Form(default="b4"),
    target_instrument: str = Form(default=""),
    part_id: str = Form(default="id:P1"),
    keyless_brass: bool = Form(default=False),
    preserve_keyless_brass: bool = Form(default=False),
    start_page_number: int = Form(default=1),
    files: list[UploadFile] = File(...),
    reference_score: UploadFile | None = File(default=None),
) -> dict:
    """Process a multi-movement or multi-part orchestral batch queue in a single pass and bundle into a ZIP."""
    if not files or len(files) > 64:
        raise HTTPException(status_code=400, detail="请一次选择 1 到 64 份乐谱文件")
    preset_key = (preset or "b4").strip().lower()
    if task in ("concert_layout", "optimize_page_turns", "split_parts", "preconcert_prepare") and preset_key not in CONCERT_PAPER_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unsupported paper preset: {preset!r}")
    if task in ("optimize_page_turns", "concert_layout") and (start_page_number < 1 or start_page_number > 9999):
        raise HTTPException(status_code=400, detail="start_page_number must be between 1 and 9999")
    tgt_key = (target_instrument or "").strip().lower()
    if task == "substitute_instrument" and tgt_key not in INSTRUMENT_SPECS:
        raise HTTPException(status_code=400, detail=f"Unsupported target instrument: {target_instrument!r}")

    payloads: list[tuple[str, bytes]] = []
    for f in files:
        fname = Path(f.filename or "score.musicxml").name
        payloads.append((fname, await _read_upload_bounded(f)))
    ref_bytes: bytes | None = None
    if task == "errata_batch":
        if reference_score is None:
            raise HTTPException(status_code=400, detail="批量勘误需要提供当前总谱作为基准")
        ref_bytes = await _read_upload_bounded(reference_score)

    jid, jdir = _new_job_dir("batch")

    def _run_batch() -> dict:
        results: list[dict] = []
        ok_count = 0
        err_count = 0
        md_sections: list[str] = ["# 批量交响谱务处理报告\n"]
        zip_members: list[tuple[Path, str]] = []
        expected_sub_identity: tuple[str, bool, str, bool] | None = None

        for idx_f, (fname, raw) in enumerate(payloads, start=1):
            safe_stem = f"{idx_f:02d}_{_safe_slug(Path(fname).stem, 'score')}"
            try:
                if task == "concert_layout":
                    out_bytes, meta = apply_concert_page_layout(
                        raw, preset=preset_key, consolidate_multirests=True, start_page_number=start_page_number
                    )
                    out_file = jdir / f"{safe_stem}_{preset_key}.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "optimize_page_turns":
                    out_bytes, meta = optimize_page_turns(
                        raw, preset=preset_key, consolidate_multirests=True, start_page_number=start_page_number
                    )
                    out_file = jdir / f"{safe_stem}_{preset_key}_turns.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "renumber_rehearsals":
                    out_bytes, meta = renumber_rehearsal_marks(raw, style="letters_skip_i", sync_all_parts=True)
                    out_file = jdir / f"{safe_stem}_rehearsals.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "sync_structural":
                    out_bytes, meta = sync_structural_marks(raw)
                    out_file = jdir / f"{safe_stem}_synced.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "standardize_order":
                    ord_preset = preset_key if preset_key in ("philharmonic_full", "chamber_strings_first") else "philharmonic_full"
                    out_bytes, meta = standardize_orchestral_score_order(raw, preset=ord_preset, add_section_brackets=True)
                    out_file = jdir / f"{safe_stem}_std_order.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "preconcert_prepare":
                    out_bytes, meta = auto_prepare_orchestral_score(raw, paper_preset=preset_key)
                    out_file = jdir / f"{safe_stem}_stage_ready.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "notation_hygiene":
                    out_bytes, meta = apply_orchestral_notation_hygiene(raw, cautionary_style="parentheses")
                    out_file = jdir / f"{safe_stem}_hygiene.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "simplify_enharmonics":
                    out_bytes, meta = simplify_orchestral_enharmonics(raw)
                    out_file = jdir / f"{safe_stem}_simplified.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "auto_breath_marks":
                    out_bytes, meta = audit_orchestral_playability(raw, max_wind_breath_beats=12.0, auto_insert_breaths=True)
                    out_file = jdir / f"{safe_stem}_breaths.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "auto_prep_cues":
                    out_bytes, meta = audit_doubling_and_mutes(raw, auto_insert_prep_cues=True, tag_rehearsal_layer=False)
                    out_file = jdir / f"{safe_stem}_prep_cues.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "optimize_multirests":
                    out_bytes, meta = optimize_multirest_layout(raw, min_rest_bars=2, max_chunk_bars=16, mark_tacet=True)
                    out_file = jdir / f"{safe_stem}_multirests.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task in ("concert_score", "transposed_score"):
                    pmode = "concert" if task == "concert_score" else "transposed"
                    out_bytes, meta = convert_score_pitch_mode(raw, target_mode=pmode, keyless_brass=keyless_brass)
                    out_file = jdir / f"{safe_stem}_{pmode}.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "cue_notes":
                    out_bytes, meta = generate_cue_notes(raw, min_rest_bars=8, cue_bars=2, fit_octave=True)
                    out_file = jdir / f"{safe_stem}_cues.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "strip_rehearsal":
                    out_bytes, meta = strip_rehearsal_layer(raw, pencil_color="#1E40AF")
                    out_file = jdir / f"{safe_stem}_urtext.musicxml"
                    _write_score(out_file, out_bytes)
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "substitute_instrument":
                    # B9-03a.2: Explicit default `id:P1` never hijacks a part abbreviated "P1"!
                    sub_sel = part_id.strip() or "id:P1"
                    # B9-02 & B9-03b: Cumulative cross-movement identity guard across ALL accepted files
                    # (rejects e.g. `(Wind, "") -> (Wind, "Hn.") -> (Wind, "Cl.")`!).
                    if len(payloads) > 1:
                        from symscore.orchestra_v090 import (
                            _get_part_identity,
                            _normalize_part_label,
                            _resolve_single_part,
                        )

                        chk_root = parse_musicxml(raw)
                        _, resolved_pid = _resolve_single_part(chk_root, sub_sel)
                        raw_nm, raw_ab = _get_part_identity(chk_root, resolved_pid)
                        norm_nm = _normalize_part_label(raw_nm)
                        norm_ab = _normalize_part_label(raw_ab)
                        all_pids = [p.get("id", "") for p in chk_root.findall("./part")]
                        all_ids_meta = [_get_part_identity(chk_root, pid_x) for pid_x in all_pids]
                        nm_unique = bool(norm_nm) and sum(1 for n_x, _ in all_ids_meta if _normalize_part_label(n_x) == norm_nm) == 1
                        ab_unique = bool(norm_ab) and sum(1 for _, a_x in all_ids_meta if _normalize_part_label(a_x) == norm_ab) == 1
                        if not (nm_unique or ab_unique):
                            raise ValueError(
                                f"Batch part mismatch/unverifiable identity on {fname}: selector {sub_sel!r} resolved to "
                                f"non-unique/unnamed part {resolved_pid!r} ({raw_nm!r}/{raw_ab!r})"
                            )
                        cur_identity = (norm_nm, nm_unique, norm_ab, ab_unique)
                        if expected_sub_identity is None:
                            next_expected_sub_identity = cur_identity
                        else:
                            exp_nm, exp_nm_u, exp_ab, exp_ab_u = expected_sub_identity
                            has_nm_conflict = bool(norm_nm and exp_nm and norm_nm != exp_nm)
                            has_ab_conflict = bool(norm_ab and exp_ab and norm_ab != exp_ab)
                            if has_nm_conflict or has_ab_conflict:
                                matched_id = False
                            elif nm_unique and exp_nm_u:
                                matched_id = (norm_nm == exp_nm)
                            elif ab_unique and exp_ab_u:
                                matched_id = (norm_ab == exp_ab)
                            else:
                                matched_id = False
                            if not matched_id:
                                raise ValueError(
                                    f"Batch part mismatch on {fname}: selector {sub_sel!r} resolved to "
                                    f"({raw_nm!r}/{raw_ab!r}) instead of ({exp_nm!r}/{exp_ab!r}); use a unique instrument name/abbreviation selector"
                                )
                            # Accumulate newly seen non-empty name/abbr so missing fields on file 1 never allow later conflicts!
                            next_expected_sub_identity = (
                                exp_nm or norm_nm,
                                exp_nm_u or nm_unique,
                                exp_ab or norm_ab,
                                exp_ab_u or ab_unique,
                            )
                    else:
                        next_expected_sub_identity = expected_sub_identity
                    out_bytes, meta = substitute_transposing_instrument(
                        raw, sub_sel, tgt_key, preserve_keyless_brass=preserve_keyless_brass
                    )
                    out_file = jdir / f"{safe_stem}_{tgt_key}.musicxml"
                    _write_score(out_file, out_bytes)
                    # B9-02: Commit cumulative identity ONLY AFTER substitution & write succeed (failed file never poisons batch)!
                    expected_sub_identity = next_expected_sub_identity
                    zip_members.append((out_file, out_file.name))
                    results.append({"file": fname, "ok": True, "output": out_file.name, "download_url": _job_file_url(jid, out_file.name), "meta": meta})
                elif task == "split_parts":
                    sub_dir = jdir / safe_stem
                    sub_dir.mkdir(parents=True, exist_ok=True)
                    laid_out, _ = apply_concert_page_layout(raw, preset=preset_key, consolidate_multirests=True)
                    split_items = split_score(laid_out, sub_dir)
                    for sp_item in split_items:
                        zip_members.append((sp_item.output_path, f"{safe_stem}/{sp_item.output_path.name}"))
                    results.append({"file": fname, "ok": True, "part_count": len(split_items), "output_dir": str(sub_dir)})
                else:
                    assert ref_bytes is not None
                    rep = diff_score_vs_part(ref_bytes, raw)
                    c = rep.counts_by_severity
                    md_sections.append(rep.to_markdown())
                    results.append({
                        "file": fname,
                        "ok": True,
                        "part_name": rep.part_name,
                        "total_issues": len(rep.items),
                        "p0": c["P0"],
                        "p1": c["P1"],
                        "p2": c["P2"],
                    })
                ok_count += 1
            except Exception as exc:
                err_count += 1
                results.append({"file": fname, "ok": False, "error": str(exc)})

        report_url = None
        if task == "errata_batch":
            md_path = jdir / "batch_errata_report.md"
            md_path.write_text("\n\n---\n\n".join(md_sections), encoding="utf-8")
            zip_members.append((md_path, md_path.name))
            report_url = _job_file_url(jid, md_path.name)

        zip_url = None
        if zip_members:
            zip_name = "batch_processed.zip"
            zip_path = jdir / zip_name
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for src_p, arc in zip_members:
                    if src_p.is_file():
                        zf.write(src_p, arcname=arc)
            zip_url = _job_file_url(jid, zip_name)

        return {
            "job_id": jid,
            "task": task,
            "preset": preset_key,
            "total": len(payloads),
            "succeeded": ok_count,
            "failed": err_count,
            "output_dir": str(jdir),
            "report_url": report_url,
            "zip_url": zip_url,
            "items": results,
        }

    return await asyncio.to_thread(_run_batch)


def _valid_media(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        validate_conversion(path)
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error):
        return False
    return True


def _check_conversion_source(source: Path, original: bytes, stat: os.stat_result) -> None:
    current = source.stat()
    if (current.st_ino != stat.st_ino or current.st_mtime_ns != stat.st_mtime_ns
            or source.read_bytes() != original):
        raise HTTPException(status_code=409, detail="转换期间谱面发生变更，请重新载入后重试。")


class ExportPdfIn(BaseModel):
    job_id: str
    filename: str
    revision: str | None = None
    paper_size: str = "a4"
    duplex_gutter_pt: float = 0.0


@app.post("/api/export-pdf")
def api_export_pdf(body: ExportPdfIn) -> dict:
    jdir = _safe_job_dir(body.job_id)
    src = jdir / Path(body.filename).name
    if not src.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    before = src.stat()
    original = _current_score(src, body.revision)
    export_id, exports = _new_job_dir("export")
    pdf_name = f"{src.stem}.pdf"
    pdf_path = exports / pdf_name
    try:
        from symscore.render import export_musicxml_to_pdf

        export_musicxml_to_pdf(
            src,
            pdf_path,
            paper_size=body.paper_size,
            duplex_gutter_pt=body.duplex_gutter_pt,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    _check_conversion_source(src, original, before)
    return {
        "job_id": export_id,
        "source_job_id": body.job_id,
        "filename": pdf_name,
        "download_url": _job_file_url(export_id, pdf_name),
    }


@app.post("/api/export-mscz")
def api_export_mscz(body: ExportPdfIn) -> dict:
    """Headlessly convert score to native MuseScore 4 .mscz using bundled MS4 engine (no external window)."""
    jdir = _safe_job_dir(body.job_id)
    src = jdir / Path(body.filename).name
    if not src.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    before = src.stat()
    original = _current_score(src, body.revision)
    export_id, exports = _new_job_dir("export")
    mscz_name = f"{src.stem}.mscz"
    mscz_path = exports / mscz_name
    try:
        convert_with_musescore(src, mscz_path)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    _check_conversion_source(src, original, before)
    return {
        "job_id": export_id,
        "source_job_id": body.job_id,
        "filename": mscz_name,
        "download_url": _job_file_url(export_id, mscz_name),
    }


@app.post("/api/export-ms4-pdf")
def api_export_ms4_pdf(body: ExportPdfIn) -> dict:
    """Headlessly engrave publication PDF using bundled MuseScore 4 engine."""
    jdir = _safe_job_dir(body.job_id)
    src = jdir / Path(body.filename).name
    if not src.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    before = src.stat()
    original = _current_score(src, body.revision)
    export_id, exports = _new_job_dir("export")
    pdf_name = f"{src.stem}_ms4.pdf"
    pdf_path = exports / pdf_name
    try:
        convert_with_musescore(src, pdf_path)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    _check_conversion_source(src, original, before)
    return {
        "job_id": export_id,
        "source_job_id": body.job_id,
        "filename": pdf_name,
        "download_url": _job_file_url(export_id, pdf_name),
    }


@app.post("/api/render-audio")
def api_render_audio(body: ExportPdfIn) -> dict:
    """Headlessly synthesize real orchestral WAV audio using bundled MuseScore 4 SoundFont."""
    jdir = _safe_job_dir(body.job_id)
    src = jdir / Path(body.filename).name
    if not src.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    before = src.stat()
    original = _current_score(src, body.revision)
    wav_name = f"{src.stem}_{_revision(original)[:24]}.wav"
    wav_path = jdir / wav_name
    try:
        if not _valid_media(wav_path):
            pending = jdir / f"preview_{uuid.uuid4().hex}.wav"
            convert_with_musescore(src, pending, timeout_seconds=180)
            _check_conversion_source(src, original, before)
            pending.replace(wav_path)
        else:
            _check_conversion_source(src, original, before)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {
        "job_id": body.job_id,
        "filename": wav_name,
        "local_path": str(wav_path),
        "download_url": _job_file_url(body.job_id, wav_name),
    }


@app.post("/api/markings")
async def api_markings(
    mode: Literal["annotate_zh", "canonical"] = Form(default="annotate_zh"),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    jid, jdir = _new_job_dir("markings")
    if file is not None:
        raw = await file.read()
        stem = Path(file.filename or "score").stem
    elif job_id and source_filename:
        p = _safe_job_dir(job_id) / Path(source_filename).name
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Source score not found")
        raw = _current_score(p, revision)
        stem = p.stem
    else:
        raise HTTPException(status_code=400, detail="Provide file or job_id + source_filename")

    out_name = f"{stem}_{mode}.musicxml"
    out_path = jdir / out_name
    try:
        out_bytes, changes = normalize_markings(raw, out_path, mode=mode)
    except (ValueError, SyntaxError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "job_id": jid,
        "filename": out_name,
        "changes": changes,
        "revision": _revision(out_bytes),
        "validation": inspect_score(out_bytes),
        "render": _render_svgs_safe(out_bytes),
        "download_url": _job_file_url(jid, out_name),
    }


@app.post("/api/jianpu/parts")
async def api_jianpu_parts(file: UploadFile = File(...)) -> dict:
    """Read the selectable part order without rendering or storing a second working copy."""
    try:
        root = parse_musicxml(await file.read())
    except (ValueError, OSError, KeyError, zipfile.BadZipFile, SyntaxError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    names = {p.get("id"): p.findtext("part-name") for p in root.findall("part-list/score-part")}
    parts = [
        {"part_id": part.get("id"), "part_name": names.get(part.get("id")) or part.get("id")}
        for part in root.findall("part")
    ]
    if not parts:
        raise HTTPException(status_code=400, detail="未找到可转换的声部")
    return {"parts": parts}


@app.post("/api/jianpu/from-musicxml")
async def api_to_jianpu(
    mode: Literal["movable", "fixed"] = Form(default="movable"),
    part_index: int = Form(default=0),
    include_second_voice: bool = Form(default=False),
    file: UploadFile | None = File(default=None),
    job_id: str | None = Form(default=None),
    source_filename: str | None = Form(default=None),
    revision: str | None = Form(default=None),
) -> dict:
    if file is not None:
        raw = await file.read()
    elif job_id and source_filename:
        p = _safe_job_dir(job_id) / Path(source_filename).name
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Source score not found")
        raw = _current_score(p, revision)
    else:
        raise HTTPException(status_code=400, detail="Provide file or job_id + source_filename")

    try:
        jp = musicxml_to_jianpu(
            raw,
            mode=mode,
            part_index=part_index,
            include_second_voice=include_second_voice,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    svg_str = jp.to_svg()
    jid, jdir = _new_job_dir("jpview")
    png_path = jdir / "jianpu.png"
    pdf_path = jdir / "jianpu_a4.pdf"
    try:
        from symscore.render import render_svg_to_png

        render_svg_to_png(svg_str, png_path, dpi=180)
        png_url = _job_file_url(jid, "jianpu.png")
    except Exception:
        png_url = None
    try:
        jp.to_pdf(pdf_path)
        pdf_url = _job_file_url(jid, "jianpu_a4.pdf")
    except Exception:
        pdf_url = None
    return {
        "job_id": jid,
        "title": jp.title,
        "part_name": jp.part_name,
        "key_label": jp.key_label,
        "time_sig": jp.time_sig,
        "has_second_voice": any(m.secondary_events for m in jp.measures),
        "text": jp.to_text(),
        "svg": svg_str,
        "png_url": png_url,
        "pdf_url": pdf_url,
    }


class JianpuInput(BaseModel):
    text: str
    part_name: str = "Violin I"
    title: str = "Jianpu Score"


@app.post("/api/jianpu/to-musicxml")
def api_from_jianpu(body: JianpuInput) -> dict:
    jid, jdir = _new_job_dir("jianpu")
    out_name = "from_jianpu.musicxml"
    out_path = jdir / out_name
    try:
        xml_bytes = jianpu_to_musicxml(
            body.text, part_name=body.part_name, title=body.title, output_path=out_path
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "job_id": jid,
        "filename": out_name,
        "revision": _revision(xml_bytes),
        "validation": inspect_score(xml_bytes),
        "render": _render_svgs_safe(xml_bytes),
        "download_url": _job_file_url(jid, out_name),
    }


@app.post("/api/omr-jianpu")
async def api_omr_jianpu(
    file: UploadFile = File(...),
    pages: str = Form(default="1"),
    part_name: str = Form(default="Violin I"),
) -> dict:
    jid, jdir = _new_job_dir("jomr")
    fname = Path(file.filename or "jianpu.png").name
    in_path = jdir / fname
    in_path.write_bytes(await file.read())
    out_name = f"{in_path.stem}.musicxml"
    out_path = jdir / out_name
    try:
        from symscore.jianpu_omr import run_jianpu_omr

        res = run_jianpu_omr(in_path, out_path, pages=_parse_pages(pages), part_name=part_name)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "job_id": jid,
        "filename": out_name,
        "download_url": _job_file_url(jid, out_name),
        "key_label": res["key_label"],
        "time_sig": res["time_sig"],
        "measure_count": res["measure_count"],
        "jianpu_text": res["jianpu_text"],
        "revision": _revision(out_path.read_bytes()),
        "validation": res["validation"],
        "render": _render_svgs_safe(out_path),
    }


def _expose_scan_page(directory: Path, source: Path) -> Path:
    # A scanner can itself produce page_001.png. The review image must use
    # the processed pixels and dimensions that the recognition engine saw.
    target = directory / source.name
    if target == source:
        return source
    if target.exists():
        target = directory / f"preview_{uuid.uuid4().hex}_{source.name}"
    return Path(shutil.copyfile(source, target))


@app.post("/api/omr")
async def api_omr(
    file: UploadFile | None = File(default=None),
    sample_relpath: str | None = Form(default=None),
    engine: Literal["auto", "audiveris", "homr", "dual", "handwritten_tier3", "cloud_vlm", "external_provider"] = Form(default="auto"),
    pages: str = Form(default="1"),
    clean_pencil: bool = Form(default=False),
    force_single_part: bool = Form(default=False),
    enrich_text: bool = Form(default=True),
    vlm_api_base: str = Form(default=""),
    vlm_api_key: str = Form(default=""),
    vlm_model: str = Form(default=""),
) -> dict:
    jid, jdir = _new_job_dir("omr")
    if file is not None:
        fname = Path(file.filename or "upload.pdf").name
        if fname in ("", ".", ".."):
            fname = "upload.pdf"
        in_path = (jdir / fname).resolve()
        if in_path.parent != jdir.resolve():
            raise HTTPException(status_code=400, detail="Invalid upload filename")
        in_path.write_bytes(await _read_upload_bounded(file))
    elif sample_relpath:
        candidate = (SAMPLES_DIR / sample_relpath).resolve()
        if SAMPLES_DIR.resolve() not in candidate.parents or not candidate.is_file():
            raise HTTPException(status_code=404, detail="Sample PDF not found")
        in_path = candidate
    else:
        raise HTTPException(status_code=400, detail="Provide an uploaded PDF/image or sample_relpath")

    try:
        if engine == "cloud_vlm":
            res = run_cloud_vlm_omr(
                in_path,
                jdir,
                api_base=vlm_api_base.strip() or None,
                api_key=vlm_api_key.strip() or None,
                model=vlm_model.strip() or None,
                pages=_parse_pages(pages),
            )
        elif engine == "external_provider":
            res = run_external_omr_provider(
                in_path,
                jdir,
                pages=_parse_pages(pages),
                endpoint=vlm_api_base.strip() or None,
                api_key=vlm_api_key.strip() or None,
            )
        elif engine == "handwritten_tier3":
            res = run_local_handwritten_checkpoint(in_path, jdir, pages=_parse_pages(pages))
        else:
            res = run_omr(
                in_path,
                jdir,
                engine=engine,
                pages=_parse_pages(pages),
                clean_pencil_noise=clean_pencil,
                force_single_part=force_single_part,
                enrich_text=enrich_text,
                export_mscz=False,
            )
    except HTTPException:
        raise
    except ExternalOmrApiError as exc:
        code = exc.status_code if 400 <= exc.status_code <= 599 else 502
        return JSONResponse(
            status_code=code,
            content={**exc.payload, "error_code": exc.error_code, "detail": exc.detail},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    xml_path = Path(res["musicxml_path"])
    raw = xml_path.read_bytes()
    normalized = _personalize_omr(raw, res)
    if normalized != raw:
        _write_score(xml_path, normalized)
    res["validation"] = validate_musicxml(normalized).to_dict()
    if engine not in ("cloud_vlm", "handwritten_tier3", "external_provider") and find_musescore() is not None:
        target = xml_path.with_suffix(".mscz")
        res["mscz_path"] = str(convert_with_musescore(xml_path, target))
    page_urls = []
    for rp in res["rendered_pages"]:
        src_img = Path(rp["image_path"])
        flat_img = _expose_scan_page(jdir, src_img)
        page_urls.append(
            {
                "page": rp["page"],
                "filename": flat_img.name,
                "url": _job_file_url(jid, flat_img.name),
                "width": rp["width"],
                "height": rp["height"],
                "staff_regions": rp["staff_regions"],
            }
        )

    return {
        "job_id": jid,
        "engine": res["engine"],
        "filename": xml_path.name,
        "revision": _revision(normalized),
        "download_url": _job_file_url(jid, xml_path.name),
        "mscz_url": (
            _job_file_url(jid, Path(res["mscz_path"]).name) if res.get("mscz_path") else None
        ),
        "pages": page_urls,
        "skipped_pages": res["skipped_pages"],
        "repairs_applied": res["repairs_applied"],
        "confidence": res.get("confidence"),
        "measure_confidence": res.get("measure_confidence"),
        "entitlement": res.get("entitlement"),
        "cross_check": res.get("cross_check"),
        "validation": res["validation"],
        "render": _render_svgs_safe(xml_path),
        "elapsed_seconds": res["elapsed_seconds"],
    }


_OMR_JOBS_LOCK = threading.Lock()
_OMR_JOBS: dict[str, dict[str, Any]] = {}


def _run_omr_job_worker(
    jid: str,
    jdir: Path,
    in_path: Path,
    *,
    engine: str,
    pages_spec: str,
    clean_pencil: bool,
    force_single_part: bool,
    enrich_text: bool,
    cancel_ev: threading.Event,
) -> None:
    def _set_state(**kw: Any) -> None:
        with _OMR_JOBS_LOCK:
            if jid in _OMR_JOBS:
                if kw.get("state") == "done" and cancel_ev.is_set():
                    kw = {"state": "cancelled", "message": "已取消离线识谱任务", "result": None}
                _OMR_JOBS[jid].update(kw)

    def _prog(done: int, total: int, msg: str) -> None:
        pct = int(max(0, min(100, round(done * 100 / max(1, total)))))
        with _OMR_JOBS_LOCK:
            record = _OMR_JOBS.get(jid)
            if record is not None and not cancel_ev.is_set():
                record.update(progress=max(record["progress"], min(95, pct)), message=msg)

    try:
        parsed_pages = _parse_pages(pages_spec)
        _prog(8, 100, f"正在预处理扫描页与去噪（引擎：{engine}）…")
        if cancel_ev.is_set():
            raise RuntimeError("OMR_CANCELLED")

        if engine == "jianpu_omr":
            from symscore.jianpu_omr import run_jianpu_omr

            out_xml = jdir / f"{in_path.stem}.musicxml"
            jres = run_jianpu_omr(in_path, out_xml, pages=parsed_pages)
            from symscore.pdf_prep import prepare_omr_pages

            prep = prepare_omr_pages(in_path, jdir / "prepared_pages", pages=parsed_pages, target_width=1600)
            res = {
                "engine": "jianpu-omr",
                "musicxml_path": str(out_xml),
                "rendered_pages": prep["rendered_pages"],
                "skipped_pages": prep["skipped_pages"],
                "repairs_applied": [f"Jianpu OMR ({jres['measure_count']} bars, 1={jres['key_label']})"],
                "validation": jres["validation"],
                "elapsed_seconds": 0.0,
            }
        elif engine == "external_provider":
            res = run_external_omr_provider(
                in_path,
                jdir,
                pages=parsed_pages,
                progress_cb=_prog,
                cancel_event=cancel_ev,
            )
        elif engine == "handwritten_tier3":
            res = run_local_handwritten_checkpoint(
                in_path,
                jdir,
                pages=parsed_pages,
                progress_cb=_prog,
                cancel_event=cancel_ev,
            )
        else:
            _prog(22, 100, f"正在调用离线识谱引擎 ({engine}) 解析五线谱…")
            res = run_omr(
                in_path,
                jdir,
                engine=engine,
                pages=parsed_pages,
                clean_pencil_noise=clean_pencil,
                force_single_part=force_single_part,
                enrich_text=enrich_text,
                export_mscz=False,
                progress_cb=_prog,
                cancel_event=cancel_ev,
            )

        if cancel_ev.is_set():
            raise RuntimeError("OMR_CANCELLED")

        _prog(95, 100, "正在应用个人符号词典与容错校验…")
        xml_path = Path(res["musicxml_path"])
        raw_xml = xml_path.read_bytes()
        repaired_xml, rep_notes = repair_malformed_musicxml(raw_xml)
        norm_xml = _personalize_omr(repaired_xml, res)
        _write_score(xml_path, norm_xml)
        res["validation"] = validate_musicxml(norm_xml).to_dict()

        page_urls = []
        page_img_paths: list[Path] = []
        for rp in res.get("rendered_pages", []):
            src_img = Path(rp["image_path"])
            flat_img = _expose_scan_page(jdir, src_img)
            page_img_paths.append(flat_img)
            page_urls.append(
                {
                    "page": rp["page"],
                    "filename": flat_img.name,
                    "url": _job_file_url(jid, flat_img.name),
                    "width": rp["width"],
                    "height": rp["height"],
                }
            )

        raw_mc = res.get("measure_confidence")
        if not raw_mc:
            # Build clean baseline per-measure confidence list for local HOMR / non-Pro scans so red-box scan linkage works universally
            try:
                root_xml = parse_musicxml(norm_xml)
                first_part = root_xml.find("./part")
                m_nodes = first_part.findall("./measure") if first_part is not None else []
                err_bars = {str(it.get("measure", "")).strip() for it in (res["validation"].get("issues") or []) if it.get("severity") == "error"}
                warn_bars = {str(it.get("measure", "")).strip() for it in (res["validation"].get("issues") or []) if it.get("severity") != "error"}
                raw_mc = []
                for idx_m, m_el in enumerate(m_nodes):
                    m_no = (m_el.get("number") or str(idx_m + 1)).strip()
                    is_pickup = (idx_m == 0 and (m_no == "0" or (m_el.get("implicit") or "").strip().lower() == "yes"))
                    if m_no in err_bars:
                        lvl, sc, rsn = "red", 0.45, "乐理拍号校验发现时值异常，请对照原稿"
                    elif m_no in warn_bars:
                        lvl, sc, rsn = "yellow", 0.78, "存在乐理提示，建议复核原稿"
                    else:
                        lvl, sc, rsn = "green", 0.92, "乐理拍号自洽"
                    if is_pickup:
                        printed_m = 0
                    else:
                        mm_num = re.match(r"(\d+)", m_no)
                        printed_m = int(mm_num.group(1)) if mm_num else (idx_m + 1)
                    raw_mc.append({"measure": printed_m, "bar_position": idx_m + 1, "staff_index": idx_m // 4, "voice": "1", "score": sc, "level": lvl, "exact_meter": lvl == "green", "reason": rsn})
            except Exception:
                raw_mc = None

        measure_bboxes: list[dict] = []
        try:
            cross_obj = res.get("cross_check") or {}
            layout_obj = cross_obj.get("manuscript") or cross_obj.get("printed") or {}
            raw_ps = layout_obj.get("page_starts")
            page_starts_arg: list[int] | None = None
            if isinstance(raw_ps, list) and raw_ps:
                try:
                    page_starts_arg = [int(x) for x in raw_ps]
                except (TypeError, ValueError):
                    page_starts_arg = None
            enriched_mc = (
                attach_scan_measure_bboxes(raw_mc, page_img_paths, page_starts=page_starts_arg)
                if (raw_mc and page_img_paths)
                else raw_mc
            )
            for idx_b, it in enumerate(enriched_mc or []):
                if not (isinstance(it.get("bbox"), list) and len(it["bbox"]) == 4):
                    continue
                raw_m = it.get("measure")
                if isinstance(raw_m, int):
                    m_int = raw_m
                else:
                    mm = re.match(r"(\d+)", str(raw_m or "").strip())
                    m_int = int(mm.group(1)) if mm else (idx_b + 1)
                bar_pos = int(it.get("bar_position") or (idx_b + 1))
                measure_bboxes.append({"measure": m_int, "bar_position": bar_pos, "page": int(it.get("page", 0)), "bbox": it["bbox"]})
        except Exception:
            measure_bboxes = []
        # Preserve verbatim external provider measure_confidence contract while exposing normalized scan bboxes
        out_mc = res.get("measure_confidence") if res.get("measure_confidence") is not None else raw_mc

        payload = {
            "job_id": jid,
            "engine": res["engine"],
            "filename": xml_path.name,
            "download_url": _job_file_url(jid, xml_path.name),
            "pages": page_urls,
            "confidence": res.get("confidence"),
            "measure_confidence": out_mc,
            "measure_bboxes": measure_bboxes,
            "entitlement": res.get("entitlement"),
            "cross_check": res.get("cross_check"),
            "review_checks": scan_review_checks(norm_xml, res["validation"], res.get("cross_check")),
            "repairs_applied": res.get("repairs_applied", []) + rep_notes,
            "validation": res["validation"],
            "elapsed_seconds": res.get("elapsed_seconds", 0.0),
        }
        validation = payload["validation"]
        message = f"识谱草稿，须核对原稿。错误 {validation['error_count']}，警告 {validation['warning_count']}"
        _set_state(state="done", progress=100, message=message, result=payload)
    except ExternalOmrApiError as exc:
        _set_state(state="error", error=exc.detail, error_code=exc.error_code, message=exc.detail)
    except Exception as exc:
        if str(exc) == "OMR_CANCELLED" or cancel_ev.is_set():
            _set_state(state="cancelled", message="已取消识谱任务")
        else:
            _set_state(state="error", error=str(exc), message=f"识谱失败：{exc}")


@app.get("/api/omr/provider/status")
async def api_omr_provider_status() -> dict:
    """Return local GracefulOMR Pro config and live license / 3-free-trial entitlement status."""
    return await asyncio.to_thread(get_provider_license_status)


@app.post("/api/omr/provider/warmup")
async def api_omr_provider_warmup() -> dict:
    """Trigger silent non-blocking serverless GPU pre-warm when user picks a scan for GracefulOMR Pro."""
    return await asyncio.to_thread(trigger_provider_warmup)


@app.post("/api/omr/provider/activate")
async def api_omr_provider_activate(
    endpoint: str = Form(default=""),
    license_key: str = Form(default=""),
) -> dict:
    """Save GracefulOMR Pro service endpoint and/or activate a Day/Month/Year license key."""
    try:
        return await asyncio.to_thread(
            activate_provider_license,
            endpoint=endpoint.strip() or None,
            license_key=license_key.strip() or None,
        )
    except ExternalOmrApiError as exc:
        code = exc.status_code if 400 <= exc.status_code <= 599 else 502
        return JSONResponse(
            status_code=code,
            content={**exc.payload, "error_code": exc.error_code, "detail": exc.detail},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接 GracefulOMR Pro 服务失败：{exc}") from exc


@app.post("/api/omr/provider/clear-key")
async def api_omr_provider_clear_key() -> dict:
    """Remove saved local license key and re-check free-trial / unlicensed status."""
    await asyncio.to_thread(clear_provider_license_key)
    return await asyncio.to_thread(get_provider_license_status)


@app.get("/api/omr/billing/channels")
async def api_omr_billing_channels() -> dict:
    """Return configured GracefulOMR Pro payment channels (Alipay / WeChat Pay / Card / PayPal) and live prices."""
    return await asyncio.to_thread(get_billing_channels)


@app.post("/api/omr/billing/orders")
async def api_omr_billing_create_order(
    plan: str = Form(...),
    channel: str = Form(...),
    currency: str = Form(default=""),
    endpoint: str = Form(default=""),
):
    """Create a live commercial payment order and return validated checkout URL / QR PNG."""
    try:
        return await asyncio.to_thread(
            create_billing_order,
            plan=plan,
            channel=channel,
            currency=currency.strip() or None,
            endpoint=endpoint.strip() or None,
        )
    except ExternalOmrApiError as exc:
        code = exc.status_code if 400 <= exc.status_code <= 599 else 502
        return JSONResponse(
            status_code=code,
            content={**exc.payload, "error_code": exc.error_code, "detail": exc.detail},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"创建支付订单失败：{exc}") from exc


@app.post("/api/omr/billing/orders/poll")
async def api_omr_billing_poll_order(
    order_id: str = Form(...),
    order_token: str = Form(...),
    endpoint: str = Form(default=""),
):
    """Poll payment status; on payment completion, auto-claim and activate the license key locally."""
    try:
        return await asyncio.to_thread(
            poll_and_autoclaim_billing_order,
            order_id=order_id,
            order_token=order_token,
            endpoint=endpoint.strip() or None,
        )
    except ExternalOmrApiError as exc:
        code = exc.status_code if 400 <= exc.status_code <= 599 else 502
        return JSONResponse(
            status_code=code,
            content={**exc.payload, "error_code": exc.error_code, "detail": exc.detail},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"查询订单状态失败：{exc}") from exc


@app.post("/api/omr/start")
async def api_omr_start(
    file: UploadFile = File(...),
    engine: str = Form(default="auto"),
    pages: str = Form(default=""),
    clean_pencil: bool = Form(default=True),
    force_single_part: bool = Form(default=False),
    enrich_text: bool = Form(default=True),
) -> dict:
    """Launch async cancellable OMR job with live progress polling."""
    try:
        _parse_pages(pages)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    jid, jdir = _new_job_dir("omr")
    fname = Path(file.filename or "upload.pdf").name
    if fname in ("", ".", ".."):
        fname = "upload.pdf"
    in_path = (jdir / fname).resolve()
    if in_path.parent != jdir.resolve():
        raise HTTPException(status_code=400, detail="Invalid upload filename")
    in_path.write_bytes(await _read_upload_bounded(file))
    cancel_ev = threading.Event()
    with _OMR_JOBS_LOCK:
        _OMR_JOBS[jid] = {
            "job_id": jid,
            "state": "running",
            "progress": 2,
            "message": "任务已启动…",
            "error": "",
            "result": None,
            "_cancel": cancel_ev,
        }
    t = threading.Thread(
        target=_run_omr_job_worker,
        args=(jid, jdir, in_path),
        kwargs={
            "engine": engine,
            "pages_spec": pages,
            "clean_pencil": clean_pencil,
            "force_single_part": force_single_part,
            "enrich_text": enrich_text,
            "cancel_ev": cancel_ev,
        },
        daemon=True,
    )
    t.start()
    return {"job_id": jid, "state": "running", "progress": 2}


@app.get("/api/omr/status/{job_id}")
def api_omr_status(job_id: str) -> dict:
    with _OMR_JOBS_LOCK:
        rec = _OMR_JOBS.get(job_id)
        if not rec:
            raise HTTPException(status_code=404, detail="OMR job not found")
        return {k: v for k, v in rec.items() if not k.startswith("_")}


@app.post("/api/omr/cancel/{job_id}")
def api_omr_cancel(job_id: str) -> dict:
    with _OMR_JOBS_LOCK:
        rec = _OMR_JOBS.get(job_id)
        if not rec:
            raise HTTPException(status_code=404, detail="OMR job not found")
        if rec["state"] in ("done", "cancelled", "error"):
            return {"job_id": job_id, "state": rec["state"]}
        ev: threading.Event = rec["_cancel"]
        ev.set()
        rec["state"] = "cancelling"
        rec["message"] = "正在取消识谱任务…"
        return {"job_id": job_id, "state": "cancelling"}


@app.post("/api/omr/prepare-compare")
async def api_prepare_compare_pages(file: UploadFile = File(...), max_pages: int | None = Form(default=None, ge=1, le=10000)) -> dict:
    """Render all pages of an uploaded PDF or image into PNGs for multi-page side-by-side compare."""
    jid, jdir = _new_job_dir("cmp")
    fname = Path(file.filename or "scan.pdf").name
    in_path = jdir / fname
    in_path.write_bytes(await file.read())
    from symscore.pdf_prep import prepare_omr_pages

    try:
        prep = prepare_omr_pages(in_path, jdir / "pages", max_pages=max_pages, target_width=1600,
                                 skip_non_music=False, clean_pencil_noise=False)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    out_pages = []
    for rp in prep["rendered_pages"]:
        src_img = Path(rp["image_path"])
        flat = _expose_scan_page(jdir, src_img)
        out_pages.append({"page": rp["page"], "filename": flat.name, "url": _job_file_url(jid, flat.name)})
    return {"job_id": jid, "pages": out_pages}


@app.post("/api/repair-xml")
async def api_repair_xml(file: UploadFile = File(...), preview: bool = False) -> dict:
    """Repair malformed Finale/Sibelius/OMR MusicXML files and return clean MusicXML."""
    jid, jdir = _new_job_dir("repair")
    fname = Path(file.filename or "broken.musicxml").name
    raw = await file.read()
    try:
        fixed_bytes, repairs = repair_malformed_musicxml(raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    out_name = f"{Path(fname).stem}_repaired.musicxml"
    out_path = jdir / out_name
    out_path.write_bytes(fixed_bytes)
    return {
        "job_id": jid,
        "filename": out_name,
        "repairs": repairs,
        "revision": _revision(fixed_bytes),
        "render": _render_svgs_safe(fixed_bytes) if preview else None,
        "recovered_partial": any(note.startswith("Recovered malformed XML") for note in repairs),
        "download_url": _job_file_url(jid, out_name),
        "validation": inspect_score(fixed_bytes),
    }


@app.post("/api/audit-pdf")
async def api_audit_pdf(
    file: UploadFile | None = File(default=None),
    sample_relpath: str | None = Form(default=None),
) -> dict:
    if file is not None:
        _, jdir = _new_job_dir("audit")
        in_path = jdir / Path(file.filename or "score.pdf").name
        in_path.write_bytes(await file.read())
    elif sample_relpath:
        in_path = (SAMPLES_DIR / sample_relpath).resolve()
        if SAMPLES_DIR.resolve() not in in_path.parents or not in_path.is_file():
            raise HTTPException(status_code=404, detail="Sample PDF not found")
    else:
        raise HTTPException(status_code=400, detail="Provide PDF file or sample_relpath")
    from symscore.pdf_prep import audit_pdf

    try:
        return audit_pdf(in_path).to_dict()
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(status_code=400, detail="无法读取 PDF，请检查文件是否完整、已加密或并非 PDF。") from exc


@app.post("/api/split-pdf")
async def api_split_pdf(
    file: UploadFile | None = File(default=None),
    sample_relpath: str | None = Form(default=None),
    ranges_spec: str = Form(...),  # format: "Violin I:1-12; Violin II:13-24"
) -> dict:
    jid, jdir = _new_job_dir("pdfsplit")
    if file is not None:
        in_path = jdir / Path(file.filename or "book.pdf").name
        in_path.write_bytes(await file.read())
    elif sample_relpath:
        in_path = (SAMPLES_DIR / sample_relpath).resolve()
        if SAMPLES_DIR.resolve() not in in_path.parents or not in_path.is_file():
            raise HTTPException(status_code=404, detail="Sample PDF not found")
    else:
        raise HTTPException(status_code=400, detail="Provide PDF file or sample_relpath")

    parsed_ranges: list[tuple[str, int, int]] = []
    import re
    for chunk in re.split(r"[;\n；]", ranges_spec):
        if not chunk.strip():
            continue
        match = re.fullmatch(r"\s*(.+?)\s*[:：]\s*(\d+)(?:\s*[-–—~]\s*(\d+))?\s*", chunk)
        if not match:
            raise HTTPException(status_code=400, detail=f"无效分谱范围：{chunk}")
        label, start, end = match.groups()
        parsed_ranges.append((label.strip(), int(start), int(end or start)))
    if not parsed_ranges:
        raise HTTPException(status_code=400, detail="Invalid ranges_spec; use 'Violin I:1-4; Violin II:5-8'")

    from symscore.pdf_prep import split_pdf_by_ranges

    try:
        out_items = split_pdf_by_ranges(in_path, parsed_ranges, jdir)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    zip_name = "split_pdfs.zip"
    zip_path = jdir / zip_name
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in out_items:
            zf.write(item["path"], arcname=item["filename"])
            item["download_url"] = _job_file_url(jid, item["filename"])
    return {"job_id": jid, "files": out_items, "zip_url": _job_file_url(jid, zip_name)}


# ---- Inline Measure & Part Fine-Editor Endpoints ----

@app.get("/api/editor/measure")
def api_get_measure(job_id: str, filename: str, part_id: str, measure: str) -> dict:
    p = _safe_job_dir(job_id) / Path(filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    try:
        data = p.read_bytes()
        return {**get_measure_detail(data, part_id, measure), "revision": _revision(data)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class EditorTarget(BaseModel):
    job_id: str
    filename: str
    revision: str | None = None


@app.post("/api/editor/reload")
def api_editor_reload(body: EditorTarget) -> dict:
    """Read one current snapshot for conflict recovery. Do not create an undo step."""
    path = _safe_job_dir(body.job_id) / Path(body.filename).name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="当前谱面文件已移走，请另存草稿后重新打开")
    try:
        data = path.read_bytes()
        report = inspect_score(data)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="读取当前谱面失败，请保留草稿并核对文件") from exc
    return {
        "job_id": body.job_id,
        "filename": path.name,
        "revision": _revision(data),
        "validation": report,
        "render": _render_svgs_safe(data),
        "changed": False,
    }


class UpdateMeasureIn(EditorTarget):
    part_id: str
    measure: str
    notes: list[dict[str, Any]]


@app.post("/api/editor/update-measure")
def api_update_measure(body: UpdateMeasureIn) -> dict:
    jdir = _safe_job_dir(body.job_id)
    p = jdir / Path(body.filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    original = _current_score(p, body.revision)
    try:
        new_bytes = update_measure_notes(original, body.part_id, body.measure, body.notes)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    detail = get_measure_detail(new_bytes, body.part_id, body.measure)
    _commit_edit(p, original, new_bytes)
    return {
        "job_id": body.job_id,
        "changed": original != new_bytes,
        "revision": _revision(new_bytes),
        "filename": p.name,
        "validation": inspect_score(new_bytes),
        "render": _render_svgs_safe(new_bytes),
        "measure_detail": detail,
    }


class MeasureActionIn(EditorTarget):
    part_id: str
    measure: str


@app.post("/api/editor/auto-pad")
def api_auto_pad(body: MeasureActionIn) -> dict:
    jdir = _safe_job_dir(body.job_id)
    p = jdir / Path(body.filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    original = _current_score(p, body.revision)
    try:
        new_bytes = auto_pad_measure_rest(original, body.part_id, body.measure)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _commit_edit(p, original, new_bytes)
    return {
        "job_id": body.job_id,
        "changed": original != new_bytes,
        "revision": _revision(new_bytes),
        "filename": p.name,
        "validation": inspect_score(new_bytes),
        "render": _render_svgs_safe(new_bytes),
        "measure_detail": get_measure_detail(new_bytes, body.part_id, body.measure),
    }


class InsertMeasureIn(EditorTarget):
    part_id: str
    measure: str
    position: Literal["before", "after"] = "after"
    all_parts: bool = False


class DeleteMeasureIn(MeasureActionIn):
    all_parts: bool = False


@app.post("/api/editor/insert-measure")
def api_insert_measure(body: InsertMeasureIn) -> dict:
    jdir = _safe_job_dir(body.job_id)
    p = jdir / Path(body.filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    original = _current_score(p, body.revision)
    try:
        new_bytes = insert_measure(
            original,
            body.part_id,
            body.measure,
            position=body.position,
            all_parts=body.all_parts,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _commit_edit(p, original, new_bytes)
    return {
        "job_id": body.job_id,
        "changed": original != new_bytes,
        "revision": _revision(new_bytes),
        "filename": p.name,
        "validation": inspect_score(new_bytes),
        "render": _render_svgs_safe(new_bytes),
    }


@app.post("/api/editor/delete-measure")
def api_delete_measure(body: DeleteMeasureIn) -> dict:
    jdir = _safe_job_dir(body.job_id)
    p = jdir / Path(body.filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    original = _current_score(p, body.revision)
    try:
        new_bytes = delete_measure(
            original,
            body.part_id,
            body.measure,
            all_parts=body.all_parts,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _commit_edit(p, original, new_bytes)
    return {
        "job_id": body.job_id,
        "changed": original != new_bytes,
        "revision": _revision(new_bytes),
        "filename": p.name,
        "validation": inspect_score(new_bytes),
        "render": _render_svgs_safe(new_bytes),
    }


@app.post("/api/editor/merge-next")
def api_merge_next(body: MeasureActionIn) -> dict:
    jdir = _safe_job_dir(body.job_id)
    p = jdir / Path(body.filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    original = _current_score(p, body.revision)
    try:
        new_bytes = merge_with_next_measure(original, body.part_id, body.measure)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _commit_edit(p, original, new_bytes)
    return {
        "job_id": body.job_id,
        "changed": original != new_bytes,
        "revision": _revision(new_bytes),
        "filename": p.name,
        "validation": inspect_score(new_bytes),
        "render": _render_svgs_safe(new_bytes),
    }


class AddMarkingIn(EditorTarget):
    part_id: str
    measure: str
    rehearsal: str | None = None
    expression_text: str | None = None
    dynamic: str | None = None


@app.post("/api/editor/add-marking")
def api_add_marking(body: AddMarkingIn) -> dict:
    jdir = _safe_job_dir(body.job_id)
    p = jdir / Path(body.filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    original = _current_score(p, body.revision)
    try:
        new_bytes = add_measure_marking(
            original,
            body.part_id,
            body.measure,
            rehearsal=body.rehearsal,
            expression_text=body.expression_text,
            dynamic=body.dynamic,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _commit_edit(p, original, new_bytes)
    return {
        "job_id": body.job_id,
        "changed": original != new_bytes,
        "revision": _revision(new_bytes),
        "filename": p.name,
        "validation": inspect_score(new_bytes),
        "render": _render_svgs_safe(new_bytes),
        "measure_detail": get_measure_detail(new_bytes, body.part_id, body.measure),
    }


class RenamePartsIn(EditorTarget):
    name_map: dict[str, str]


@app.post("/api/editor/rename-parts")
def api_rename_parts(body: RenamePartsIn) -> dict:
    jdir = _safe_job_dir(body.job_id)
    p = jdir / Path(body.filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    original = _current_score(p, body.revision)
    try:
        new_bytes = rename_parts(original, body.name_map)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _commit_edit(p, original, new_bytes)
    return {
        "job_id": body.job_id,
        "changed": original != new_bytes,
        "revision": _revision(new_bytes),
        "filename": p.name,
        "validation": inspect_score(new_bytes),
        "render": _render_svgs_safe(new_bytes),
    }


class DeletePartIn(EditorTarget):
    part_id: str


@app.post("/api/editor/delete-part")
def api_delete_part(body: DeletePartIn) -> dict:
    jdir = _safe_job_dir(body.job_id)
    p = jdir / Path(body.filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    original = _current_score(p, body.revision)
    try:
        new_bytes = delete_part(original, body.part_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _commit_edit(p, original, new_bytes)
    return {
        "job_id": body.job_id,
        "changed": original != new_bytes,
        "revision": _revision(new_bytes),
        "filename": p.name,
        "validation": inspect_score(new_bytes),
        "render": _render_svgs_safe(new_bytes),
    }


class UndoIn(EditorTarget):
    pass


@app.post("/api/editor/undo")
def api_undo(body: UndoIn) -> dict:
    jdir = _safe_job_dir(body.job_id)
    p = jdir / Path(body.filename).name
    hist_dir = jdir / "_history" / p.name
    with _score_commit_lock:
        revs = _revisions(hist_dir)
        if not revs:
            raise HTTPException(status_code=400, detail="Nothing to undo")
        last = revs[-1]
        # Historical revisions used only a sequence number. New snapshots
        # also identify the exact result that this undo can safely replace.
        expected = last.stem[4:].partition("_")[2]
        if not p.is_file():
            raise HTTPException(status_code=404, detail="Score file not found")
        current = _current_score(p, body.revision)
        if expected and _revision(current) != expected:
            raise HTTPException(status_code=409, detail="当前谱面已在其他位置变更，撤销已取消，请核对最新版本")
        new_bytes = last.read_bytes()
        _write_score(p, new_bytes)
        last.unlink()
    return {
        "job_id": body.job_id,
        "revision": _revision(new_bytes),
        "filename": p.name,
        "validation": inspect_score(new_bytes),
        "render": _render_svgs_safe(new_bytes),
    }


class CustomSymbolIn(BaseModel):
    raw_label: str
    canonical: str
    zh_meaning: str
    category: str = "custom"
    origin_style: str = ""
    notes: str = ""
    job_id: str | None = None
    image_filename: str | None = None
    bbox: list[int] | None = None


@app.post("/api/symbols")
def api_add_symbol(body: CustomSymbolIn) -> dict:
    sdict = SymbolDictionary()
    src_img = None
    bbox_tuple = None
    if any(value is not None for value in (body.job_id, body.image_filename, body.bbox)):
        if not (body.job_id and body.image_filename and body.bbox and len(body.bbox) == 4):
            raise HTTPException(status_code=400, detail="请重新框选原图区域")
        x0, y0, x1, y1 = body.bbox
        if min(x0, y0) < 0 or x1 <= x0 or y1 <= y0:
            raise HTTPException(status_code=400, detail="框选范围无效")
        src_img = _safe_job_dir(body.job_id) / Path(body.image_filename).name
        if not src_img.is_file():
            raise HTTPException(status_code=404, detail="找不到所选原图，请重新载入")
        bbox_tuple = (x0, y0, x1, y1)
    try:
        return sdict.add_entry(
            raw_label=body.raw_label,
            canonical=body.canonical,
            zh_meaning=body.zh_meaning,
            category=body.category,
            origin_style=body.origin_style,
            notes=body.notes,
            source_image=src_img,
            bbox=bbox_tuple,
        )
    except SymbolConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/symbols")
def api_list_symbols(q: str = "") -> dict:
    sdict = SymbolDictionary()
    try:
        return {"entries": sdict.lookup(q) if q.strip() else sdict.list_entries()}
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=_DICTIONARY_WARNING) from exc


@app.delete("/api/symbols/{entry_id}")
def api_delete_symbol(entry_id: str) -> dict:
    sdict = SymbolDictionary()
    try:
        ok = sdict.delete_entry(entry_id)
    except SymbolConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=_DICTIONARY_WARNING) from exc
    if not ok:
        raise HTTPException(status_code=404, detail="Symbol entry not found")
    return {"deleted": True, "id": entry_id}


@app.get("/api/symbols/crop/{filename}")
def api_symbol_crop(filename: str) -> FileResponse:
    sdict = SymbolDictionary()
    p = (sdict.crops_dir / Path(filename).name).resolve()
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Crop not found")
    return FileResponse(p)


class OpenMs4In(EditorTarget):
    convert_to_mscz: bool = False


class PrepareLiveMs4In(EditorTarget):
    lang: str = "zh"


@app.post("/api/ms4/prepare-live")
def api_ms4_prepare_live(body: PrepareLiveMs4In) -> dict:
    """Prepare a working copy without touching the standalone MuseScore user profile."""
    exe = find_musescore()
    if exe is None:
        raise HTTPException(status_code=404, detail="Bundled MuseScore 4 executable not found")
    jdir = _safe_job_dir(body.job_id)
    src = jdir / Path(body.filename).name
    if not src.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    live_name = f"{src.stem}_live_{uuid.uuid4().hex[:12]}.mscz"
    live_path = jdir / live_name
    before = src.stat()
    original = _current_score(src, body.revision)
    try:
        cache_dir = DATA_ROOT / "_mscz_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cached_mscz = cache_dir / f"v2_{_revision(original)[:24]}.mscz"
        bundled_xml = PROJECT_ROOT / "assets" / src.name
        bundled_mscz = PROJECT_ROOT / "assets" / f"{src.stem}.mscz"
        hit = _valid_media(cached_mscz)
        if hit:
            shutil.copyfile(cached_mscz, live_path)
        elif (bundled_xml.is_file() and bundled_xml.read_bytes() == original
              and _valid_media(bundled_mscz)):
            shutil.copyfile(bundled_mscz, live_path)
        else:
            convert_with_musescore(src, live_path)
        _check_conversion_source(src, original, before)
        if not hit:
            pending = cache_dir / f".{uuid.uuid4().hex}.partial"
            shutil.copyfile(live_path, pending)
            pending.replace(cached_mscz)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {
        "job_id": body.job_id,
        "mscz_filename": live_name,
        "mscz_path": str(live_path),
        "mtime_ns": int(live_path.stat().st_mtime_ns),
        "musescore_exe": str(exe),
    }


class SyncLiveMs4In(EditorTarget):
    mscz_filename: str


@app.post("/api/ms4/sync-from-live")
def api_ms4_sync_from_live(body: SyncLiveMs4In) -> dict:
    """Sync edits saved inside the embedded MuseScore 4 canvas back into the active MusicXML & Rust validator."""
    jdir = _safe_job_dir(body.job_id)
    src_xml = jdir / Path(body.filename).name
    live_mscz = jdir / Path(body.mscz_filename).name
    if not live_mscz.is_file():
        raise HTTPException(status_code=404, detail="Live .mscz file not found")
    if not src_xml.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    if src_xml == live_mscz or live_mscz.suffix.lower() != ".mscz":
        raise HTTPException(status_code=400, detail="Expected a separate live .mscz file")
    try:
        original = _current_score(src_xml, body.revision)
        modified = live_mscz.stat().st_mtime_ns
        live_digest = hashlib.sha256(live_mscz.read_bytes()).digest()
        staged = jdir / f"sync_{uuid.uuid4().hex}.musicxml"
        convert_with_musescore(live_mscz, staged)
        synced = staged.read_bytes()
        validation = inspect_score(synced)
        if modified != live_mscz.stat().st_mtime_ns or live_digest != hashlib.sha256(live_mscz.read_bytes()).digest():
            raise HTTPException(status_code=409, detail="同步期间编辑器又保存了修改，请重新同步")
        _commit_edit(src_xml, original, synced, staged=staged)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {
        "job_id": body.job_id,
        "filename": src_xml.name,
        "local_path": str(src_xml),
        "synced_mtime_ns": modified,
        "revision": _revision(synced),
        "validation": validation,
        "render": _render_svgs_safe(synced),
        "download_url": _job_file_url(body.job_id, src_xml.name),
    }


@app.post("/api/open-ms4")
def api_open_ms4(body: OpenMs4In) -> JSONResponse:
    target = _safe_job_dir(body.job_id) / Path(body.filename).name
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    before = target.stat()
    original = _current_score(target, body.revision)
    try:
        if body.convert_to_mscz and target.suffix.lower() != ".mscz":
            _, exports = _new_job_dir("export")
            converted = convert_with_musescore(target, exports / target.with_suffix(".mscz").name)
            _check_conversion_source(target, original, before)
            target = converted
        info = open_in_musescore(target)
        return JSONResponse(info)
    except HTTPException:
        raise
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/jobs/{job_id}/preview-png/{filename}")
def api_preview_png(
    job_id: str, filename: str, page: int = 1, dpi: int = 180, revision: str | None = None,
) -> FileResponse:
    """Render a specific page of a MusicXML score to crisp cached PNG for native desktop UI."""
    jdir = _safe_job_dir(job_id)
    src = jdir / Path(filename).name
    if not src.is_file():
        raise HTTPException(status_code=404, detail="Score file not found")
    if page < 1:
        raise HTTPException(status_code=404, detail="Page numbers start at one")
    dpi = min(max(dpi, 110), 260)
    original = _current_score(src, revision)
    cache_dir = jdir / "_png_cache"
    cache_dir.mkdir(exist_ok=True)
    out_png = cache_dir / f"p{page}_{dpi}_{_revision(original)[:24]}.png"
    if not out_png.is_file():
        try:
            from symscore.render import render_musicxml_svgs, render_svg_to_png

            res = render_musicxml_svgs(original, first_page=page, max_pages=1, scale=42)
            if not res["svgs"]:
                raise HTTPException(status_code=404, detail=f"Page {page} out of range (total {res['total_pages']})")
            staged = cache_dir / f"tmp_{uuid.uuid4().hex}.png"
            render_svg_to_png(res["svgs"][0], staged, dpi=dpi)
            if not out_png.exists():
                staged.replace(out_png)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"PNG render failed: {exc}") from exc
    return FileResponse(out_png, media_type="image/png")


@app.post("/api/demo/load")
def api_load_demo(render_svg: bool = True) -> dict:
    """Load bundled demonstration score (Pachelbel Canon Treble Clef) into a fresh editable job."""
    demo_candidates = [
        PROJECT_ROOT / "assets" / "demo_canon.musicxml",
        PROJECT_ROOT / "outputs" / "canon_treble" / "Canon_TrebleClef_B_8va.musicxml",
        PROJECT_ROOT / "samples" / "demo_canon.musicxml",
    ]
    src = next((p for p in demo_candidates if p.is_file()), None)
    if src is None:
        raise HTTPException(status_code=404, detail="Demo score not found")
    jid, jdir = _new_job_dir("demo")
    dest = jdir / src.name
    shutil.copyfile(src, dest)
    return {
        "job_id": jid,
        "filename": dest.name,
        "local_path": str(dest),
        "validation": inspect_score(dest),
        "revision": _revision(dest.read_bytes()),
        "render": _render_svgs_safe(dest) if render_svg else {"verovio_version": "deferred", "total_pages": 1, "rendered_pages": 0, "svgs": []},
        "download_url": _job_file_url(jid, dest.name),
    }


@app.get("/api/update/check")
def api_update_check(channel: Literal["stable", "beta"] = "stable") -> dict:
    """Check GitHub Releases (swy2018/graceful-melody-site) for available updates."""
    try:
        return check_github_updates(current_version=APP_VERSION, channel=channel)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


class DownloadUpdateIn(BaseModel):
    asset_url: str
    asset_name: str
    sha256_url: str | None = None
    expected_size: int = 0
    launch: bool = True


def _validate_update_request(body: DownloadUpdateIn) -> None:
    from symscore.updater import GITHUB_REPO, _SEMVER_RE
    prefix = f"https://github.com/{GITHUB_REPO}/releases/download/"
    if not body.asset_url.startswith(prefix) or body.sha256_url != body.asset_url + ".sha256":
        raise HTTPException(status_code=400, detail="请选择官方发布的安装包及其 SHA-256 文件")
    tag, sep, filename = body.asset_url[len(prefix):].partition("/")
    if not sep or "/" in filename or not _SEMVER_RE.fullmatch(tag):
        raise HTTPException(status_code=400, detail="安装包与版本不匹配")
    expected = f"GracefulMelody-{tag.lstrip('vV')}-Setup-x64.exe"
    if filename != expected or filename != body.asset_name:
        raise HTTPException(status_code=400, detail="安装包与版本不匹配")


@app.post("/api/update/download/start")
def api_update_download_start(body: DownloadUpdateIn) -> dict:
    """Start async verified installer download with live progress reporting."""
    _validate_update_request(body)
    updates_dir = DATA_ROOT / "updates"
    return start_update_download(
        asset_url=body.asset_url,
        dest_dir=updates_dir,
        asset_name=body.asset_name,
        sha256_url=body.sha256_url,
        expected_size=body.expected_size,
        launch=body.launch,
    )


@app.get("/api/update/download/status")
def api_update_download_status() -> dict:
    """Poll live download progress (bytes, percent, speed, ETA, verification state)."""
    return get_update_download_status()


@app.post("/api/update/download/cancel")
def api_update_download_cancel() -> dict:
    """Cancel an in-progress update download and clean up temporary files."""
    return cancel_update_download()


@app.post("/api/update/download")
def api_update_download(body: DownloadUpdateIn) -> dict:
    """Download the verified release installer from GitHub Releases and optionally launch it."""
    _validate_update_request(body)
    updates_dir = DATA_ROOT / "updates"
    try:
        info = download_release_installer(
            body.asset_url,
            updates_dir,
            body.asset_name,
            sha256_url=body.sha256_url,
            expected_size=body.expected_size,
        )
        if body.launch:
            launch_installer_and_prepare_update(info["installer_path"])
            info["launched"] = True
        return info
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/jobs/{job_id}/file/{filename}")
def api_job_file(job_id: str, filename: str, revision: str | None = None) -> Response:
    p = _safe_job_dir(job_id) / Path(filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    if revision is not None:
        data = _current_score(p, revision)
        name = urllib.parse.quote(p.name, safe="")
        return Response(data, media_type="application/octet-stream",
                        headers={"Content-Disposition": f"attachment; filename*=utf-8''{name}"})
    return FileResponse(p, filename=p.name)
