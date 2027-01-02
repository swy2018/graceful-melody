"""Unit tests for Graceful Melody GitHub Releases updater (SemVer, channels, asset matching)."""

from __future__ import annotations

import sys

from symscore.updater import parse_version, select_best_release


def test_semver_ordering_stable_beats_beta() -> None:
    assert parse_version("v0.1.0") > parse_version("v0.1.0-beta.2")
    assert parse_version("v0.1.0-beta.2") > parse_version("v0.1.0-beta.1")
    assert parse_version("v0.2.0-beta.1") > parse_version("v0.1.9")
    assert parse_version("v0.1.1") > parse_version("v0.1.0")


def test_channel_never_reuses_a_different_installer_or_an_empty_release_list():
    suffix = "macOS-arm64.dmg" if sys.platform == "darwin" else "Setup-x64.exe"
    installer = f"GracefulMelody-0.6.0-{suffix}"
    release = {
        "tag_name": "v0.6.0",
        "assets": [
            {"name": installer, "browser_download_url": "official"},
            {"name": installer + ".sha256", "browser_download_url": "checksum"},
            {"name": f"GracefulMelody-0.5.0-{suffix}", "browser_download_url": "older"},
            {"name": "Other-Setup.exe", "browser_download_url": "unrelated"},
        ],
    }
    chosen = select_best_release([release], current_version="0.5.0")
    assert chosen["asset_url"] == "official" and chosen["sha256_url"] == "checksum"
    release["assets"] = release["assets"][2:]
    missing = select_best_release([release], current_version="0.5.0")
    assert missing["update_available"] and missing["asset_name"] is None
    empty = select_best_release([{"tag_name": "v0.6.0-beta.1"}], current_version="0.5.0")
    assert not empty["update_available"] and empty["latest_version"] is None
    assert select_best_release([release], current_version="0.7.0")["local_ahead"]


def test_mismatched_release_size_never_replaces_a_previous_copy(monkeypatch, tmp_path):
    import hashlib
    import io

    import pytest

    from symscore import updater

    payload = b"MZ-test-fixture"
    digest = hashlib.sha256(payload).hexdigest().encode()
    target = tmp_path / "update.exe"
    target.write_bytes(b"original")
    def read(url, timeout):
        obj = io.BytesIO(digest if url == "checksum" else payload)
        obj.headers = {"Content-Length": str(len(payload))}
        return obj

    monkeypatch.setattr(updater, "_http_open", read)
    with pytest.raises(RuntimeError, match="大小"):
        updater.download_release_installer("payload", tmp_path, target.name, sha256_url="checksum",
                                           expected_size=len(payload) + 5)
    assert target.read_bytes() == b"original"


def test_channel_filtering_and_asset_selection() -> None:
    suffix = "macOS-arm64.dmg" if sys.platform == "darwin" else "Setup-x64.exe"
    expected_stable_asset = f"GracefulMelody-0.1.1-{suffix}"
    releases = [
        {
            "tag_name": "v0.2.0-beta.1",
            "prerelease": True,
            "draft": False,
            "html_url": "https://github.com/swy2018/graceful-melody/releases/tag/v0.2.0-beta.1",
            "body": "Beta features",
            "assets": [
                {
                    "name": f"GracefulMelody-0.2.0-beta.1-{suffix}",
                    "browser_download_url": "https://example.com/beta.bin",
                    "size": 123456,
                }
            ],
        },
        {
            "tag_name": "v0.1.1",
            "prerelease": False,
            "draft": False,
            "html_url": "https://github.com/swy2018/graceful-melody/releases/tag/v0.1.1",
            "body": "Stable bugfix",
            "assets": [
                {
                    "name": expected_stable_asset,
                    "browser_download_url": "https://example.com/stable.bin",
                    "size": 223344,
                },
                {
                    "name": expected_stable_asset + ".sha256",
                    "browser_download_url": "https://example.com/stable.sha256",
                    "size": 96,
                },
            ],
        },
    ]

    stable = select_best_release(releases, current_version="0.1.0", channel="stable")
    assert stable["update_available"] is True
    assert stable["latest_version"] == "0.1.1"
    assert stable["asset_name"] == expected_stable_asset
    assert stable["sha256_url"] == "https://example.com/stable.sha256"

    beta = select_best_release(releases, current_version="0.1.0", channel="beta")
    assert beta["update_available"] is True
    assert beta["latest_version"] == "0.2.0-beta.1"
    assert beta["prerelease"] is True

    up_to_date = select_best_release(releases, current_version="0.1.1", channel="stable")
    assert up_to_date["update_available"] is False


def test_async_download_progress_and_sha256_verification(tmp_path) -> None:
    import hashlib
    import http.server
    import threading
    import time

    from symscore.updater import _UpdateDownloadManager

    payload = b"MZ" + (b"\x90" * 600_000)
    digest = hashlib.sha256(payload).hexdigest()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.endswith(".sha256"):
                body = f"{digest}  GracefulMelody-Test-Setup-x64.exe\n".encode("ascii")
            else:
                body = payload
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        mgr = _UpdateDownloadManager()
        mgr.start(
            asset_url=f"http://127.0.0.1:{port}/GracefulMelody-Test-Setup-x64.exe",
            dest_dir=tmp_path,
            asset_name="GracefulMelody-Test-Setup-x64.exe",
            sha256_url=f"http://127.0.0.1:{port}/GracefulMelody-Test-Setup-x64.exe.sha256",
            expected_size=len(payload),
            launch=False,
        )
        for _ in range(80):
            st = mgr.snapshot()
            if st["state"] in ("completed", "error"):
                break
            time.sleep(0.05)
        st = mgr.snapshot()
        assert st["state"] == "completed", st
        assert st["percent"] == 100.0
        assert st["downloaded_bytes"] == len(payload)
        assert st["total_bytes"] == len(payload)
        assert st["sha256_verified"] is True
        assert (tmp_path / "GracefulMelody-Test-Setup-x64.exe").is_file()
    finally:
        srv.shutdown()


def test_interrupted_body_transitions_out_of_downloading(tmp_path, monkeypatch):
    import http.client
    import time

    from symscore import updater

    def fail(*args, **kwargs):
        raise http.client.IncompleteRead(b"interrupted", 10)

    monkeypatch.setattr(updater, "download_release_installer", fail)
    manager = updater._UpdateDownloadManager()
    manager.start(asset_url="fixture", asset_name="sample.exe", dest_dir=tmp_path, launch=False)
    for _ in range(40):
        if manager.snapshot()["state"] == "error":
            break
        time.sleep(0.01)
    result = manager.snapshot()
    assert result["state"] == "error" and result["error"] and not result["launched"]


def test_launch_installer_detaches_via_explorer_on_windows(tmp_path, monkeypatch) -> None:
    import os
    import subprocess

    from symscore.updater import launch_installer_and_prepare_update

    fake_setup = tmp_path / "GracefulMelody-0.1.3-Setup-x64.exe"
    fake_setup.write_bytes(b"MZ" + b"\x00" * 64)

    calls: list[tuple[list[str], dict]] = []

    def fake_popen(cmd, **kwargs):
        calls.append((list(cmd), dict(kwargs)))

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    res = launch_installer_and_prepare_update(fake_setup)
    assert res["launched"] is True
    assert len(calls) == 1
    cmd, kwargs = calls[0]
    if os.name == "nt":
        assert cmd == ["explorer.exe", str(fake_setup.resolve())]
        assert kwargs.get("close_fds") is True
        assert (kwargs.get("creationflags", 0) & subprocess.DETACHED_PROCESS) != 0
        assert (kwargs.get("creationflags", 0) & subprocess.CREATE_NEW_PROCESS_GROUP) != 0


def test_cancel_during_checksum_does_not_start_the_installer_request(monkeypatch, tmp_path):
    import io
    import threading
    import pytest
    from symscore import updater

    cancel = threading.Event()
    seen = []

    def reply(url, timeout):
        seen.append(url)
        cancel.set()
        data = io.BytesIO(b"a" * 64)
        data.headers = {}
        return data

    monkeypatch.setattr(updater, "_http_open", reply)
    with pytest.raises(RuntimeError, match="__CANCELLED__"):
        updater.download_release_installer("installer", tmp_path, "test.exe", sha256_url="checksum", cancel_event=cancel)
    assert seen == ["checksum"]
    assert not list(tmp_path.iterdir())


def test_start_failure_does_not_leave_a_permanent_downloading_state(monkeypatch, tmp_path):
    import threading
    from symscore import updater

    attempted = []

    def fail(thread):
        attempted.append(thread.name)
        raise RuntimeError("worker unavailable")

    monkeypatch.setattr(threading.Thread, "start", fail)
    manager = updater._UpdateDownloadManager()
    result = manager.start(asset_url="fixture", dest_dir=tmp_path, asset_name="test.exe", launch=False)
    assert attempted == ["update-downloader"]
    assert result == manager.snapshot() and result["state"] == "error" and result["error"] == "worker unavailable"


def test_unknown_length_does_not_report_100_percent_before_end(monkeypatch, tmp_path):
    import io
    import hashlib
    from symscore import updater

    payload = b"MZ" + b"d" * 300000

    def reply(url, timeout):
        data = io.BytesIO(hashlib.sha256(payload).hexdigest().encode() if url == "checksum" else payload)
        data.headers = {}
        return data

    progress = []
    monkeypatch.setattr(updater, "_http_open", reply)
    info = updater.download_release_installer("installer", tmp_path, "test.exe", sha256_url="checksum",
                                             on_progress=lambda *args: progress.append(args))
    assert (tmp_path / "test.exe").read_bytes() == payload and info["size_bytes"] == len(payload)
    partial = [total for size, total, phase in progress if 0 < size < len(payload) and phase == "downloading"]
    assert partial == [0]
    assert progress[-1] == (len(payload), len(payload), "verifying")



def test_parallel_range_download_resume_fallback_and_tamper_guard(tmp_path, monkeypatch) -> None:
    import hashlib
    import http.server
    import re
    import threading
    import time

    import pytest

    from symscore import updater

    # Build a deterministic 384 KiB fake Windows PE payload (6 x 64 KiB chunks)
    payload = b"MZ" + bytes((i * 31) % 251 for i in range(384 * 1024 - 2))
    digest = hashlib.sha256(payload).hexdigest()
    range_re = re.compile(r"^bytes=(\d+)-(\d*)$")

    mode = {"support_range": True, "tamper": False, "delay_chunk": False}
    req_lock = threading.Lock()
    requested_ranges: list[tuple[int, int]] = []
    in_flight = 0
    peak_parallel = 0

    class RangeHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            nonlocal in_flight, peak_parallel
            if self.path.endswith(".sha256"):
                body = f"{digest}  GracefulMelody-1.0.0-Setup-x64.exe\n".encode("ascii")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            data = bytearray(payload)
            if mode["tamper"]:
                data[-1] ^= 0xFF
            data_bytes = bytes(data)
            rh = self.headers.get("Range")
            if mode["support_range"] and rh:
                m = range_re.match(rh.strip())
                if m:
                    s = int(m.group(1))
                    e = int(m.group(2)) if m.group(2) else len(data_bytes) - 1
                    e = min(e, len(data_bytes) - 1)
                    if not (s == 0 and e == 0):
                        with req_lock:
                            requested_ranges.append((s, e))
                            in_flight += 1
                            if in_flight > peak_parallel:
                                peak_parallel = in_flight
                        if mode["delay_chunk"]:
                            time.sleep(0.05)
                    chunk = data_bytes[s : e + 1]
                    self.send_response(206)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {s}-{e}/{len(data_bytes)}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    self.wfile.write(chunk)
                    if not (s == 0 and e == 0):
                        with req_lock:
                            in_flight -= 1
                    return

            self.send_response(200)
            self.send_header("Content-Length", str(len(data_bytes)))
            self.end_headers()
            self.wfile.write(data_bytes)

        def log_message(self, *args):
            pass

    monkeypatch.setattr(updater, "_PARALLEL_MIN_BYTES", 128 * 1024)
    monkeypatch.setattr(updater, "_PARALLEL_CHUNK_BYTES", 64 * 1024)
    monkeypatch.setattr(updater, "_PARALLEL_WORKERS", 4)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # 1. Full parallel Range download succeeds with >1 concurrent worker and cleans .part/.part.json
        mode["delay_chunk"] = True
        d1 = tmp_path / "full"
        info = updater.download_release_installer(
            f"{base}/GracefulMelody-1.0.0-Setup-x64.exe",
            d1,
            "GracefulMelody-1.0.0-Setup-x64.exe",
            sha256_url=f"{base}/GracefulMelody-1.0.0-Setup-x64.exe.sha256",
            expected_size=len(payload),
        )
        assert info["resumable_parallel"] is True
        assert info["sha256_verified"] is True
        assert info["sha256"] == digest
        assert peak_parallel >= 2
        assert (d1 / "GracefulMelody-1.0.0-Setup-x64.exe").read_bytes() == payload
        assert not list(d1.glob("*.part*"))

        # 2. Cancel mid-transfer preserves .part + .part.json; resume skips already-completed chunks
        d2 = tmp_path / "resume"
        requested_ranges.clear()
        cancel = threading.Event()
        mode["delay_chunk"] = True

        def _cancel_after_progress(dl: int, tot: int, phase: str) -> None:
            if phase == "downloading" and dl >= 128 * 1024:
                cancel.set()

        monkeypatch.setattr(updater, "_PARALLEL_WORKERS", 1)
        with pytest.raises(RuntimeError, match="__CANCELLED__"):
            updater.download_release_installer(
                f"{base}/GracefulMelody-1.0.0-Setup-x64.exe",
                d2,
                "GracefulMelody-1.0.0-Setup-x64.exe",
                sha256_url=f"{base}/GracefulMelody-1.0.0-Setup-x64.exe.sha256",
                expected_size=len(payload),
                on_progress=_cancel_after_progress,
                cancel_event=cancel,
            )
        part_files = list(d2.glob("*.part"))
        meta_files = list(d2.glob("*.part.json"))
        assert len(part_files) == 1 and len(meta_files) == 1
        first_leg_count = len(requested_ranges)
        assert 1 <= first_leg_count < 6

        requested_ranges.clear()
        monkeypatch.setattr(updater, "_PARALLEL_WORKERS", 4)
        mode["delay_chunk"] = False
        resumed = updater.download_release_installer(
            f"{base}/GracefulMelody-1.0.0-Setup-x64.exe",
            d2,
            "GracefulMelody-1.0.0-Setup-x64.exe",
            sha256_url=f"{base}/GracefulMelody-1.0.0-Setup-x64.exe.sha256",
            expected_size=len(payload),
        )
        assert resumed["sha256"] == digest
        assert (d2 / "GracefulMelody-1.0.0-Setup-x64.exe").read_bytes() == payload
        assert len(requested_ranges) < 6
        assert not list(d2.glob("*.part*"))

        # 3. Non-Range 200-only server seamlessly falls back to single-stream download
        d3 = tmp_path / "fallback"
        mode["support_range"] = False
        fb = updater.download_release_installer(
            f"{base}/GracefulMelody-1.0.0-Setup-x64.exe",
            d3,
            "GracefulMelody-1.0.0-Setup-x64.exe",
            sha256_url=f"{base}/GracefulMelody-1.0.0-Setup-x64.exe.sha256",
            expected_size=len(payload),
        )
        assert fb["resumable_parallel"] is False
        assert (d3 / "GracefulMelody-1.0.0-Setup-x64.exe").read_bytes() == payload

        # 4. Tampered Range response fails SHA-256 and deletes .part + .part.json cleanly
        d4 = tmp_path / "tamper"
        mode["support_range"] = True
        mode["tamper"] = True
        with pytest.raises(RuntimeError, match="SHA-256"):
            updater.download_release_installer(
                f"{base}/GracefulMelody-1.0.0-Setup-x64.exe",
                d4,
                "GracefulMelody-1.0.0-Setup-x64.exe",
                sha256_url=f"{base}/GracefulMelody-1.0.0-Setup-x64.exe.sha256",
                expected_size=len(payload),
            )
        assert not list(d4.iterdir())
    finally:
        srv.shutdown()
        srv.server_close()
