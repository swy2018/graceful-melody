"""GitHub Releases self-update checker, SemVer comparator, and verified installer downloader
for 丝竹雅韵 (Graceful Melody)."""

from __future__ import annotations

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

APP_VERSION = "1.0.0-beta1"
GITHUB_REPO = "swy2018/graceful-melody"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases"
RELEASES_WEB_URL = f"https://github.com/{GITHUB_REPO}/releases"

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


def _http_open(url: str, timeout: int = 20):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"GracefulMelody/{APP_VERSION} (+https://github.com/{GITHUB_REPO})",
            "Accept": "application/vnd.github+json",
        },
    )
    # Respect current Windows system proxy automatically (urllib reads WinReg Internet Settings)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler())
    return opener.open(req, timeout=timeout)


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
    """Download the verified release installer to dest_dir, requiring a matching SHA-256 digest."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(asset_name).name
    target = dest_dir / safe_name
    tmp = dest_dir / f"{safe_name}.{uuid.uuid4().hex}.downloading"

    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError('__CANCELLED__')
    if not sha256_url:
        raise RuntimeError("缺少 SHA-256 校验文件，已中止更新")
    expected_sha: str | None = None
    if sha256_url:
        try:
            with _http_open(sha256_url, timeout=15) as r:
                txt = r.read().decode("utf-8", errors="ignore").strip()
                m = re.search(r"\b([0-9a-fA-F]{64})\b", txt)
                if not m:
                    raise RuntimeError("校验文件中未找到有效的 64 位 SHA-256 摘要")
                expected_sha = m.group(1).lower()
        except Exception as exc:
            raise RuntimeError(f"无法获取安装包 SHA-256 校验文件，已中止更新：{exc}") from exc

    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError('__CANCELLED__')
    h = hashlib.sha256()
    downloaded = 0
    total_size = max(0, int(expected_size or 0))
    if on_progress:
        on_progress(0, total_size, "downloading")

    try:
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError('__CANCELLED__')
        with _http_open(asset_url, timeout=120) as resp, tmp.open("wb") as out:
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

    if total_size > 0 and downloaded != total_size:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("安装包大小不符，请重新检查更新")
    if on_progress:
        on_progress(downloaded, max(total_size, downloaded), "verifying")

    actual_sha = h.hexdigest().lower()
    if expected_sha and actual_sha != expected_sha:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"安装包 SHA-256 校验失败（预期 {expected_sha[:12]}，实际 {actual_sha[:12]}）")

    # Sanity check platform installer binary signature (Windows PE MZ or macOS UDIF/DMG)
    low_name = safe_name.lower()
    if low_name.endswith(".exe"):
        with tmp.open("rb") as f:
            magic = f.read(2)
        if magic != b"MZ":
            tmp.unlink(missing_ok=True)
            raise RuntimeError("下载文件不是有效的 Windows 安装程序")
    elif low_name.endswith(".dmg"):
        fsize = tmp.stat().st_size
        with tmp.open("rb") as f:
            head = f.read(16)
            trailer = b""
            if fsize >= 512:
                f.seek(fsize - 512)
                trailer = f.read(4)
        if fsize < 512 or (trailer != b"koly" and head[:4] not in (b"xar!", b"BZh9")):
            tmp.unlink(missing_ok=True)
            raise RuntimeError("下载文件不是有效的 macOS 磁盘映像 (.dmg)")

    if cancel_event is not None and cancel_event.is_set():
        tmp.unlink(missing_ok=True)
        raise RuntimeError("__CANCELLED__")
    tmp.replace(target)
    return {
        "installer_path": str(target),
        "size_bytes": downloaded,
        "sha256": actual_sha,
        "sha256_verified": expected_sha is not None,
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

        def on_prog(dl: int, tot: int, phase: str) -> None:
            dt = max(0.05, time.monotonic() - t_start)
            speed = dl / dt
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
