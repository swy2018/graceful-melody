"""GitHub Releases self-update checker, SemVer comparator, and verified installer downloader
for 丝竹雅韵 (Graceful Melody)."""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import logging
import os
import platform
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

APP_VERSION = "1.0.0-beta2"
GITHUB_REPO = "swy2018/graceful-melody"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases"
RELEASES_WEB_URL = f"https://github.com/{GITHUB_REPO}/releases"
_PARALLEL_MIN_BYTES = 4 * 1024 * 1024
_PARALLEL_CHUNK_BYTES = 8 * 1024 * 1024
_PARALLEL_WORKERS = 6
_CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+)$", re.IGNORECASE)

_SEMVER_RE = re.compile(
    r"^[vV]?(\d+)\.(\d+)\.(\d+)(?:-(?:(beta|alpha|rc)\.?(\d+)?|([0-9A-Za-z.-]+)))?$"
)


def parse_version(tag: str) -> tuple[int, int, int, int, int] | None:
    """Parse SemVer tag into sortable tuple where stable > beta > alpha for the same core version.
    Format: (major, minor, patch, stability_rank, prerelease_num)
    stability_rank: 3 = stable, 2 = rc, 1 = beta, 0 = alpha/other
    """
    m = _SEMVER_RE.match((tag or "").strip())
    if not m:
        return None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre_kind = (m.group(4) or "").lower()
    pre_num = int(m.group(5)) if m.group(5) else 0
    other_pre = m.group(6)
    if not pre_kind and not other_pre:
        return (major, minor, patch, 3, 0)
    rank = {"rc": 2, "beta": 1, "alpha": 0}.get(pre_kind, 0)
    return (major, minor, patch, rank, pre_num)


def is_prerelease_tag(tag: str, github_prerelease_flag: bool = False) -> bool:
    if github_prerelease_flag:
        return True
    parsed = parse_version(tag)
    return parsed is not None and parsed[3] < 3


def expected_installer_asset_name(
    version: str,
    *,
    target_platform: str | None = None,
    target_arch: str | None = None,
) -> str:
    clean_ver = str(version or "").strip().lstrip("vV")
    plat = (target_platform or sys.platform).strip().lower()
    if plat.startswith("darwin") or plat == "macos":
        raw_arch = (target_arch or platform.machine() or "arm64").strip().lower()
        mac_arch = "x86_64" if raw_arch in ("x86_64", "amd64") else "arm64"
        return f"GracefulMelody-{clean_ver}-macOS-{mac_arch}.dmg"
    return f"GracefulMelody-{clean_ver}-Setup-x64.exe"


def select_best_release(
    releases: list[dict[str, Any]],
    *,
    current_version: str = APP_VERSION,
    channel: str = "stable",
    target_platform: str | None = None,
    target_arch: str | None = None,
) -> dict[str, Any]:
    """Select the highest eligible GitHub Release for the requested channel ('stable' or 'beta')."""
    cur_tuple = parse_version(current_version) or (0, 1, 0, 3, 0)
    allow_beta = channel.strip().lower() == "beta"

    best: tuple[tuple[int, int, int, int, int], dict[str, Any]] | None = None
    for rel in releases:
        if rel.get("draft"):
            continue
        tag = str(rel.get("tag_name") or "").strip()
        ver = parse_version(tag)
        if ver is None:
            continue
        pre = is_prerelease_tag(tag, bool(rel.get("prerelease")))
        if pre and not allow_beta:
            continue
        if best is None or ver > best[0]:
            best = (ver, rel)

    if best is None:
        return {
            "current_version": current_version,
            "channel": "beta" if allow_beta else "stable",
            "update_available": False,
            "latest_version": None,
            "local_ahead": False,
            "release_url": RELEASES_WEB_URL,
            "release_notes": "",
            "asset_name": None,
            "asset_url": None,
            "asset_size": 0,
            "sha256_url": None,
        }

    best_ver, rel = best
    assets = rel.get("assets") or []
    latest_str = str(rel.get("tag_name") or "").strip().lstrip("vV")
    expected_name = expected_installer_asset_name(
        latest_str, target_platform=target_platform, target_arch=target_arch
    )
    installer_asset = next((asset for asset in assets if asset.get("name") == expected_name), None)
    sha_asset = next(
        (asset for asset in assets if asset.get("name") == expected_name + ".sha256"), None
    ) if installer_asset else None

    return {
        "current_version": current_version,
        "channel": "beta" if allow_beta else "stable",
        "update_available": best_ver > cur_tuple,
        "download_ready": bool(installer_asset and sha_asset),
        "local_ahead": cur_tuple > best_ver,
        "latest_version": latest_str,
        "tag_name": str(rel.get("tag_name") or ""),
        "published_at": str(rel.get("published_at") or ""),
        "prerelease": is_prerelease_tag(str(rel.get("tag_name") or ""), bool(rel.get("prerelease"))),
        "release_url": str(rel.get("html_url") or RELEASES_WEB_URL),
        "release_notes": str(rel.get("body") or "").strip(),
        "asset_name": installer_asset.get("name") if installer_asset else None,
        "asset_url": installer_asset.get("browser_download_url") if installer_asset else None,
        "asset_size": int(installer_asset.get("size") or 0) if installer_asset else 0,
        "sha256_url": sha_asset.get("browser_download_url") if sha_asset else None,
    }


def _http_open(url: str, timeout: int = 20, headers: dict[str, str] | None = None):
    req_headers = {
        "User-Agent": f"GracefulMelody/{APP_VERSION} (+https://github.com/{GITHUB_REPO})",
        "Accept": "application/vnd.github+json",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    # Respect current Windows system proxy automatically (urllib reads WinReg Internet Settings)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler())
    return opener.open(req, timeout=timeout)


def _http_open_with_headers(url: str, timeout: int, headers: dict[str, str] | None = None):
    """Call _http_open without extra kwargs when headers is empty (keeps 2-arg test mocks compatible)."""
    if not headers:
        return _http_open(url, timeout)
    return _http_open(url, timeout, headers=headers)


def _probe_range_support(url: str, expected_size: int) -> tuple[bool, int, str]:
    """Return (supports_range, total_size, resolved_url) via a lightweight 1-byte Range GET."""
    try:
        with _http_open_with_headers(url, timeout=20, headers={"Range": "bytes=0-0"}) as resp:
            status = getattr(resp, "status", None)
            if status is None and hasattr(resp, "getcode"):
                status = resp.getcode()
            cr = resp.headers.get("Content-Range", "") if getattr(resp, "headers", None) else ""
            m = _CONTENT_RANGE_RE.match(cr.strip())
            resolved = resp.geturl() if hasattr(resp, "geturl") else url
            if status == 206 and m:
                total = int(m.group(3))
                if expected_size > 0 and total != expected_size:
                    raise RuntimeError("安装包大小与版本信息不符，已中止更新")
                return True, total, resolved or url
    except RuntimeError:
        raise
    except Exception:
        return False, expected_size, url
    return False, expected_size, url


def _load_resume_chunks(
    meta_path: Path, part_path: Path, *, url: str, expected_sha: str, total_size: int, chunk_size: int
) -> set[int]:
    if not meta_path.is_file() or not part_path.is_file():
        return set()
    try:
        if part_path.stat().st_size != total_size:
            return set()
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if (
            meta.get("url") != url
            or meta.get("sha256") != expected_sha
            or int(meta.get("total_size", -1)) != total_size
            or int(meta.get("chunk_size", -1)) != chunk_size
        ):
            return set()
        num_chunks = (total_size + chunk_size - 1) // chunk_size
        return {int(i) for i in meta.get("completed", []) if 0 <= int(i) < num_chunks}
    except Exception:
        return set()


def _save_resume_chunks(
    meta_path: Path, *, url: str, expected_sha: str, total_size: int, chunk_size: int, completed: set[int]
) -> None:
    tmp_meta = meta_path.with_name(f"{meta_path.name}.{uuid.uuid4().hex}.tmp")
    payload = json.dumps(
        {
            "url": url,
            "sha256": expected_sha,
            "total_size": total_size,
            "chunk_size": chunk_size,
            "completed": sorted(completed),
        }
    )
    try:
        tmp_meta.write_text(payload, encoding="utf-8")
        tmp_meta.replace(meta_path)
    except Exception:
        tmp_meta.unlink(missing_ok=True)
        raise


def _download_parallel_resumable(
    canonical_url: str,
    resolved_url: str,
    part_path: Path,
    meta_path: Path,
    *,
    expected_sha: str,
    total_size: int,
    on_progress: Callable[[int, int, str], None] | None,
    cancel_event: threading.Event | None,
) -> int:
    """Download total_size bytes in parallel chunks with atomic chunk-level resume."""
    chunk_size = _PARALLEL_CHUNK_BYTES if total_size >= 32 * 1024 * 1024 else max(64 * 1024, (total_size + 7) // 8)
    num_chunks = (total_size + chunk_size - 1) // chunk_size
    completed = _load_resume_chunks(
        meta_path, part_path, url=canonical_url, expected_sha=expected_sha, total_size=total_size, chunk_size=chunk_size
    )
    if not completed:
        with part_path.open("wb") as f:
            f.truncate(total_size)
        _save_resume_chunks(
            meta_path, url=canonical_url, expected_sha=expected_sha, total_size=total_size, chunk_size=chunk_size, completed=completed
        )

    def _chunk_bounds(idx: int) -> tuple[int, int]:
        start = idx * chunk_size
        end = min(total_size - 1, start + chunk_size - 1)
        return start, end

    completed_bytes = sum(_chunk_bounds(i)[1] - _chunk_bounds(i)[0] + 1 for i in completed)
    if on_progress:
        on_progress(completed_bytes, total_size, "downloading")

    pending = [i for i in range(num_chunks) if i not in completed]
    if not pending:
        return total_size

    state_lock = threading.Lock()
    in_flight: dict[int, int] = {}
    abort_event = threading.Event()
    active_url = [resolved_url]

    def _report() -> None:
        if not on_progress:
            return
        with state_lock:
            dl = min(total_size, completed_bytes + sum(in_flight.values()))
        on_progress(dl, total_size, "downloading")

    def _fetch_chunk(idx: int) -> None:
        nonlocal completed_bytes
        start, end = _chunk_bounds(idx)
        expected_len = end - start + 1
        last_err: Exception | None = None
        for attempt in range(3):
            if (cancel_event is not None and cancel_event.is_set()) or abort_event.is_set():
                raise RuntimeError("__CANCELLED__")
            target_url = active_url[0] if attempt == 0 else canonical_url
            buf = bytearray()
            try:
                with _http_open_with_headers(target_url, timeout=60, headers={"Range": f"bytes={start}-{end}"}) as resp:
                    status = getattr(resp, "status", None)
                    if status is None and hasattr(resp, "getcode"):
                        status = resp.getcode()
                    if status != 206:
                        raise RuntimeError(f"分片下载失败（HTTP {status}）")
                    while True:
                        if (cancel_event is not None and cancel_event.is_set()) or abort_event.is_set():
                            raise RuntimeError("__CANCELLED__")
                        piece = resp.read(256 * 1024)
                        if not piece:
                            break
                        buf.extend(piece)
                        if len(buf) > expected_len:
                            raise RuntimeError("分片数据超出预期长度")
                        with state_lock:
                            in_flight[idx] = len(buf)
                        _report()
                if len(buf) != expected_len:
                    raise RuntimeError(f"分片长度不符（预期 {expected_len}，实际 {len(buf)}）")
                with state_lock:
                    if (cancel_event is not None and cancel_event.is_set()) or abort_event.is_set():
                        raise RuntimeError("__CANCELLED__")
                    with part_path.open("r+b") as out_f:
                        out_f.seek(start)
                        out_f.write(buf)
                        out_f.flush()
                    in_flight.pop(idx, None)
                    completed.add(idx)
                    completed_bytes += expected_len
                    _save_resume_chunks(
                        meta_path,
                        url=canonical_url,
                        expected_sha=expected_sha,
                        total_size=total_size,
                        chunk_size=chunk_size,
                        completed=completed,
                    )
                _report()
                return
            except RuntimeError as exc:
                with state_lock:
                    in_flight.pop(idx, None)
                if str(exc) == "__CANCELLED__":
                    raise
                last_err = exc
            except Exception as exc:
                with state_lock:
                    in_flight.pop(idx, None)
                if isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403):
                    active_url[0] = canonical_url
                last_err = exc
            if attempt < 2:
                delay = 0.4 * (attempt + 1)
                if cancel_event is not None:
                    if cancel_event.wait(delay):
                        raise RuntimeError("__CANCELLED__")
                else:
                    time.sleep(delay)
        abort_event.set()
        raise last_err or RuntimeError("分片下载失败")

    workers = min(_PARALLEL_WORKERS, len(pending))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_fetch_chunk, idx) for idx in pending]
        first_err: BaseException | None = None
        for fut in concurrent.futures.as_completed(futs):
            try:
                fut.result()
            except BaseException as exc:
                if first_err is None:
                    first_err = exc
                abort_event.set()
        if first_err is not None:
            raise first_err
    return total_size


def check_github_updates(
    *,
    current_version: str = APP_VERSION,
    channel: str = "stable",
    timeout: int = 18,
) -> dict[str, Any]:
    """Query GitHub Releases API for swy2018/graceful-melody and evaluate update availability."""
    try:
        with _http_open(f"{RELEASES_API_URL}?per_page=15", timeout=timeout) as resp:
            releases = json.loads(resp.read().decode("utf-8"))
        if not isinstance(releases, list):
            raise TypeError("版本列表格式无效")
        return select_best_release(releases, current_version=current_version, channel=channel)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return select_best_release([], current_version=current_version, channel=channel)
        raise RuntimeError(f"GitHub API HTTP {exc.code}: {exc.reason}") from exc
    except Exception as exc:
        raise RuntimeError(f"检查更新失败：{exc}") from exc


def download_release_installer(
    asset_url: str,
    dest_dir: Path,
    asset_name: str,
    *,
    sha256_url: str | None = None,
    expected_size: int = 0,
    on_progress: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Download the verified release installer to dest_dir with parallel chunk resume and SHA-256 verification."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(asset_name).name
    target = dest_dir / safe_name

    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("__CANCELLED__")
    if not sha256_url:
        raise RuntimeError("缺少 SHA-256 校验文件，已中止更新")
    expected_sha: str | None = None
    if sha256_url:
        try:
            with _http_open_with_headers(sha256_url, timeout=15) as r:
                txt = r.read().decode("utf-8", errors="ignore").strip()
                m = re.search(r"\b([0-9a-fA-F]{64})\b", txt)
                if not m:
                    raise RuntimeError("校验文件中未找到有效的 64 位 SHA-256 摘要")
                expected_sha = m.group(1).lower()
        except Exception as exc:
            raise RuntimeError(f"无法获取安装包 SHA-256 校验文件，已中止更新：{exc}") from exc

    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("__CANCELLED__")

    part_path = dest_dir / f"{safe_name}.{expected_sha[:12]}.part"
    meta_path = dest_dir / f"{safe_name}.{expected_sha[:12]}.part.json"
    total_size = max(0, int(expected_size or 0))
    downloaded = 0
    actual_sha = ""
    used_parallel = False

    if total_size >= _PARALLEL_MIN_BYTES:
        supports_range, range_total, resolved_url = _probe_range_support(asset_url, total_size)
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("__CANCELLED__")
        if supports_range and range_total >= _PARALLEL_MIN_BYTES:
            used_parallel = True
            total_size = range_total
            downloaded = _download_parallel_resumable(
                asset_url,
                resolved_url,
                part_path,
                meta_path,
                expected_sha=expected_sha,
                total_size=total_size,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )

    if not used_parallel:
        tmp = dest_dir / f"{safe_name}.{uuid.uuid4().hex}.downloading"
        h = hashlib.sha256()
        if on_progress:
            on_progress(0, total_size, "downloading")
        try:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("__CANCELLED__")
            with _http_open_with_headers(asset_url, timeout=120) as resp, tmp.open("wb") as out:
                cl = resp.headers.get("Content-Length")
                if cl and cl.isdigit():
                    if expected_size > 0 and int(cl) != expected_size:
                        raise RuntimeError("安装包大小与版本信息不符，已中止更新")
                    total_size = int(cl)
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeError("__CANCELLED__")
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    h.update(chunk)
                    downloaded += len(chunk)
                    if on_progress:
                        on_progress(downloaded, total_size, "downloading")
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        actual_sha = h.hexdigest().lower()
        work_file = tmp
    else:
        work_file = part_path

    def _cleanup_work() -> None:
        work_file.unlink(missing_ok=True)
        if used_parallel:
            meta_path.unlink(missing_ok=True)

    if total_size > 0 and downloaded != total_size:
        _cleanup_work()
        raise RuntimeError("安装包大小不符，请重新检查更新")
    if on_progress:
        on_progress(downloaded, max(total_size, downloaded), "verifying")

    if not actual_sha:
        h = hashlib.sha256()
        with work_file.open("rb") as f:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("__CANCELLED__")
                blk = f.read(1024 * 1024)
                if not blk:
                    break
                h.update(blk)
        actual_sha = h.hexdigest().lower()

    if expected_sha and actual_sha != expected_sha:
        _cleanup_work()
        raise RuntimeError(f"安装包 SHA-256 校验失败（预期 {expected_sha[:12]}，实际 {actual_sha[:12]}）")

    # Sanity check platform installer binary signature (Windows PE MZ or macOS UDIF/DMG)
    low_name = safe_name.lower()
    if low_name.endswith(".exe"):
        with work_file.open("rb") as f:
            magic = f.read(2)
        if magic != b"MZ":
            _cleanup_work()
            raise RuntimeError("下载文件不是有效的 Windows 安装程序")
    elif low_name.endswith(".dmg"):
        fsize = work_file.stat().st_size
        with work_file.open("rb") as f:
            head = f.read(16)
            trailer = b""
            if fsize >= 512:
                f.seek(fsize - 512)
                trailer = f.read(4)
        if fsize < 512 or (trailer != b"koly" and head[:4] not in (b"xar!", b"BZh9")):
            _cleanup_work()
            raise RuntimeError("下载文件不是有效的 macOS 磁盘映像 (.dmg)")

    if cancel_event is not None and cancel_event.is_set():
        if not used_parallel:
            work_file.unlink(missing_ok=True)
        raise RuntimeError("__CANCELLED__")
    work_file.replace(target)
    if used_parallel:
        meta_path.unlink(missing_ok=True)
    return {
        "installer_path": str(target),
        "size_bytes": downloaded,
        "sha256": actual_sha,
        "sha256_verified": expected_sha is not None,
        "resumable_parallel": used_parallel,
    }


def launch_installer_and_prepare_update(installer_path: Path | str) -> dict[str, Any]:
    """Launch downloaded Inno Setup installer completely detached from the app process tree.

    On Windows, launching via explorer.exe reparents the installer under the desktop shell
    (explorer.exe) so closing the running app or Python backend during upgrade can never
    cascade-kill the installer itself.
    """
    p = Path(installer_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Installer not found: {p}")
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(p)], start_new_session=True, close_fds=True)
    elif os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        try:
            subprocess.Popen(["explorer.exe", str(p)], creationflags=flags, close_fds=True)
        except OSError:
            os.startfile(str(p))
    else:
        subprocess.Popen([str(p)], start_new_session=True, close_fds=True)
    return {"launched": True, "installer_path": str(p)}


class _UpdateDownloadManager:
    """Thread-safe background installer downloader with live MB/s, ETA, and cancel support."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._cancel = threading.Event()
        self._state: dict[str, Any] = {
            "state": "idle",
            "asset_name": None,
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "percent": 0.0,
            "speed_bps": 0.0,
            "eta_seconds": None,
            "installer_path": None,
            "sha256_verified": False,
            "launched": False,
            "error": None,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def cancel(self) -> dict[str, Any]:
        with self._lock:
            if self._state["state"] in ("downloading", "verifying"):
                self._cancel.set()
                self._state["state"] = "cancelled"
                self._state["speed_bps"] = 0.0
                self._state["eta_seconds"] = None
            return dict(self._state)

    def start(
        self,
        *,
        asset_url: str,
        dest_dir: Path,
        asset_name: str,
        sha256_url: str | None = None,
        expected_size: int = 0,
        launch: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            if self._state["state"] in ("downloading", "verifying"):
                return dict(self._state)
            self._cancel = threading.Event()
            cancel_ev = self._cancel
            t_start = time.monotonic()
            self._state = {
                "state": "downloading",
                "asset_name": Path(asset_name).name,
                "downloaded_bytes": 0,
                "total_bytes": max(0, int(expected_size or 0)),
                "percent": 0.0,
                "speed_bps": 0.0,
                "eta_seconds": None,
                "installer_path": None,
                "sha256_verified": False,
                "launched": False,
                "error": None,
            }

        base_bytes: list[int | None] = [None]

        def on_prog(dl: int, tot: int, phase: str) -> None:
            if base_bytes[0] is None:
                base_bytes[0] = dl
            dt = max(0.05, time.monotonic() - t_start)
            speed = max(0, dl - (base_bytes[0] or 0)) / dt
            pct = round(min(100.0, (dl / tot) * 100.0), 1) if tot > 0 else 0.0
            eta = int(max(0.0, (tot - dl) / speed)) if (tot > dl and speed > 1024) else None
            with self._lock:
                if self._cancel is not cancel_ev or cancel_ev.is_set():
                    return
                self._state["state"] = phase
                self._state["downloaded_bytes"] = dl
                self._state["total_bytes"] = tot
                self._state["percent"] = 100.0 if phase == "verifying" else pct
                self._state["speed_bps"] = round(speed, 1) if phase == "downloading" else 0.0
                self._state["eta_seconds"] = eta if phase == "downloading" else 0

        def worker() -> None:
            try:
                with self._io_lock:
                    if cancel_ev.is_set():
                        raise RuntimeError("__CANCELLED__")
                    info = download_release_installer(
                        asset_url,
                        dest_dir,
                        asset_name,
                        sha256_url=sha256_url,
                        expected_size=expected_size,
                        on_progress=on_prog,
                        cancel_event=cancel_ev,
                    )
                with self._lock:
                    if self._cancel is not cancel_ev or cancel_ev.is_set():
                        return
                    if not info.get("sha256_verified"):
                        raise RuntimeError("Missing SHA-256 verification")
                    if launch:
                        launch_installer_and_prepare_update(info["installer_path"])
                    launched = launch
                    self._state.update(
                        {
                            "state": "completed",
                            "downloaded_bytes": info["size_bytes"],
                            "total_bytes": info["size_bytes"],
                            "percent": 100.0,
                            "speed_bps": 0.0,
                            "eta_seconds": 0,
                            "installer_path": info["installer_path"],
                            "sha256_verified": bool(info.get("sha256_verified")),
                            "launched": launched,
                            "error": None,
                        }
                    )
            except Exception as exc:
                # No exception from the worker may leave the UI polling forever.
                logging.getLogger(__name__).debug("Update worker stopped", exc_info=True)
                msg = str(exc) or type(exc).__name__
                with self._lock:
                    if self._cancel is not cancel_ev:
                        return
                    if msg == "__CANCELLED__" or cancel_ev.is_set():
                        self._state["state"] = "cancelled"
                        self._state["error"] = None
                    else:
                        self._state["state"] = "error"
                        self._state["error"] = msg
                    self._state["speed_bps"] = 0.0
                    self._state["eta_seconds"] = None

        try:
            threading.Thread(target=worker, daemon=True, name="update-downloader").start()
        except (RuntimeError, OSError) as exc:
            with self._lock:
                if self._cancel is cancel_ev and not cancel_ev.is_set():
                    self._state.update(state="error", error=str(exc) or type(exc).__name__)
        return self.snapshot()


_DOWNLOAD_MANAGER = _UpdateDownloadManager()


def start_update_download(**kwargs: Any) -> dict[str, Any]:
    return _DOWNLOAD_MANAGER.start(**kwargs)


def get_update_download_status() -> dict[str, Any]:
    return _DOWNLOAD_MANAGER.snapshot()


def cancel_update_download() -> dict[str, Any]:
    return _DOWNLOAD_MANAGER.cancel()
