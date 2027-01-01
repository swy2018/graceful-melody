"""Automated verification of strict macOS ↔ Windows parity across Python, QML, C++, Patcher, and Packaging."""

from __future__ import annotations

import hashlib
import os
import pathlib
import sys
from unittest import mock

import pytest

from symscore import external_omr, musescore, updater

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ACTIVE_QML = [
    "GracefulMelodyTitleBar.qml",
    "GracefulMelodyCentralHost.qml",
    "GracefulMelodyStudioCheckBox.qml",
    "GracefulMelodyStudioPartCombo.qml",
    "GracefulMelodyOmrComparePane.qml",
    "GracefulMelodyMode0RefinePanel.qml",
    "GracefulMelodyMode1ImportPanel.qml",
    "GracefulMelodyMode2LibrarianPanel.qml",
    "GracefulMelodyMode3JianpuPanel.qml",
    "GracefulMelodyMode4SymbolPanel.qml",
    "GracefulMelodyOverlays.qml",
    "GracefulMelodyLeftRail.qml",
    "GracefulMelodyAboutModal.qml",
    "GracefulMelodyExtensionsModal.qml",
]


def test_external_omr_user_data_path_matches_qt_on_macos(monkeypatch, tmp_path):
    monkeypatch.delenv("SYMSCORE_DATA_DIR", raising=False)
    monkeypatch.delenv("SYMSCORE_DATA_ROOT", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(external_omr.sys, "platform", "darwin")
    monkeypatch.setattr(external_omr.Path, "home", classmethod(lambda cls: tmp_path))

    cfg_path = external_omr._provider_config_path()
    expected = tmp_path / "Library" / "Application Support" / "GracefulMelody" / "UserData" / "omr_provider_config.json"
    assert cfg_path == expected


def test_updater_selects_macos_dmg_and_verifies_udif_signature(tmp_path):
    releases = [
        {
            "tag_name": "v1.0.0",
            "draft": False,
            "prerelease": False,
            "html_url": "https://github.com/swy2018/graceful-melody/releases/tag/v1.0.0",
            "assets": [
                {
                    "name": "GracefulMelody-1.0.0-Setup-x64.exe",
                    "browser_download_url": "https://example.invalid/win.exe",
                    "size": 1000,
                },
                {
                    "name": "GracefulMelody-1.0.0-Setup-x64.exe.sha256",
                    "browser_download_url": "https://example.invalid/win.exe.sha256",
                    "size": 64,
                },
                {
                    "name": "GracefulMelody-1.0.0-macOS-arm64.dmg",
                    "browser_download_url": "https://example.invalid/mac-arm64.dmg",
                    "size": 2048,
                },
                {
                    "name": "GracefulMelody-1.0.0-macOS-arm64.dmg.sha256",
                    "browser_download_url": "https://example.invalid/mac-arm64.dmg.sha256",
                    "size": 64,
                },
            ],
        }
    ]
    sel_mac = updater.select_best_release(
        releases,
        current_version="1.0.0-beta1",
        channel="stable",
        target_platform="darwin",
        target_arch="arm64",
    )
    assert sel_mac["update_available"] is True
    assert sel_mac["download_ready"] is True
    assert sel_mac["asset_name"] == "GracefulMelody-1.0.0-macOS-arm64.dmg"
    assert sel_mac["asset_url"] == "https://example.invalid/mac-arm64.dmg"

    sel_win = updater.select_best_release(
        releases,
        current_version="1.0.0-beta1",
        channel="stable",
        target_platform="win32",
    )
    assert sel_win["asset_name"] == "GracefulMelody-1.0.0-Setup-x64.exe"

    # Build a synthetic valid UDIF DMG payload (with 'koly' trailer at EOF-512)
    valid_dmg = b"\x00" * 512 + b"koly" + b"\x00" * 508
    dmg_sha = hashlib.sha256(valid_dmg).hexdigest()

    class _FakeResp:
        def __init__(self, payload: bytes):
            self._buf = payload
            self._pos = 0
            self.headers = {"Content-Length": str(len(payload))}

        def read(self, n: int = -1) -> bytes:
            if n < 0:
                out = self._buf[self._pos :]
                self._pos = len(self._buf)
                return out
            out = self._buf[self._pos : self._pos + n]
            self._pos += len(out)
            return out

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_open(url: str, timeout: int = 20):
        if url.endswith(".sha256"):
            return _FakeResp(f"{dmg_sha}  GracefulMelody-1.0.0-macOS-arm64.dmg\n".encode("utf-8"))
        return _FakeResp(valid_dmg)

    with mock.patch.object(updater, "_http_open", side_effect=_fake_open):
        res = updater.download_release_installer(
            "https://example.invalid/mac-arm64.dmg",
            tmp_path,
            "GracefulMelody-1.0.0-macOS-arm64.dmg",
            sha256_url="https://example.invalid/mac-arm64.dmg.sha256",
            expected_size=len(valid_dmg),
        )
    assert res["sha256_verified"] is True
    assert pathlib.Path(res["installer_path"]).is_file()

    # Corrupt HTML masquerading as .dmg MUST be rejected
    bad_dmg = b"<html>404 not found</html>" + b" " * 600
    bad_sha = hashlib.sha256(bad_dmg).hexdigest()

    def _fake_bad_open(url: str, timeout: int = 20):
        if url.endswith(".sha256"):
            return _FakeResp(f"{bad_sha}  GracefulMelody-1.0.0-macOS-arm64.dmg\n".encode("utf-8"))
        return _FakeResp(bad_dmg)

    with mock.patch.object(updater, "_http_open", side_effect=_fake_bad_open):
        with pytest.raises(RuntimeError, match="macOS"):
            updater.download_release_installer(
                "https://example.invalid/mac-arm64.dmg",
                tmp_path,
                "GracefulMelody-1.0.0-macOS-arm64.dmg",
                sha256_url="https://example.invalid/mac-arm64.dmg.sha256",
                expected_size=len(bad_dmg),
            )


def test_updater_launches_dmg_via_macos_open(monkeypatch, tmp_path):
    dmg = tmp_path / "GracefulMelody-1.0.0-macOS-arm64.dmg"
    dmg.write_bytes(b"koly")
    monkeypatch.setattr(updater.sys, "platform", "darwin")
    calls = []
    with mock.patch.object(updater.subprocess, "Popen", side_effect=lambda cmd, **kw: calls.append((cmd, kw))):
        updater.launch_installer_and_prepare_update(dmg)
    assert len(calls) == 1
    assert calls[0][0] == ["open", str(dmg.resolve())]


def test_musescore_urtext_config_preserves_all_10_languages(monkeypatch, tmp_path):
    monkeypatch.setenv("SYMSCORE_DATA_DIR", str(tmp_path))
    for lang in ("zh_CN", "zh_TW", "en", "ja", "ko", "fr", "de", "it", "es", "ru"):
        ini = musescore.configure_musescore_urtext(lang=lang)
        assert ini is not None and ini.is_file()
        assert f"language={lang}" in ini.read_text(encoding="utf-8")


def test_no_hardcoded_windows_font_and_safe_macos_titlebar_qml():
    qml_dir = REPO_ROOT / "native_studio" / "qml"
    for fn in ACTIVE_QML:
        txt = (qml_dir / fn).read_text(encoding="utf-8")
        # Ignore comments; no active code property may hardcode "Microsoft YaHei UI" (double or single quoted)
        code_lines = [ln for ln in txt.splitlines() if not ln.strip().startswith(("*", "//"))]
        assert all(
            '"Microsoft YaHei UI"' not in ln and "'Microsoft YaHei UI'" not in ln for ln in code_lines
        ), f"Hardcoded Windows font in {fn}"

    tb = (qml_dir / "GracefulMelodyTitleBar.qml").read_text(encoding="utf-8")
    assert 'Qt.platform.os === "osx"' in tb
    assert "active: !root.isMac" in tb
    assert "visible: !root.isMac && root.windowVisibility !== Window.FullScreen" in tb

    ch = (qml_dir / "GracefulMelodyCentralHost.qml").read_text(encoding="utf-8")
    assert "studioPanelVisible" in ch
    assert "collapseStudioPanelBtn" in ch
    assert "expandStudioPanelBtn" in ch
    assert "defaultStudioPanelWidth" in ch


def test_fusion_patcher_and_macos_packaging_have_strict_parity():
    afp = (REPO_ROOT / "native_studio" / "apply_fusion_patches.py").read_text(encoding="utf-8")
    for required in (
        'platform" / "mac" / "Main.qml',
        'PlatformMenuBar.qml',
        'gmPlatformMenu.handleStudioMenuAction',
        'set(MACOSX_BUNDLE_GUI_IDENTIFIER "com.gracefulmelody.studio")',
        '&amp; MuseScore Limited.',
        'Val(ZoomType::TwoPages)',
        'gm-toggle-studio-panel',
        'gm-zoom-two-pages',
        'MS4_AppIcon.icns',
        'PingFang SC',
        'GRACEFUL_OMR_OFFICIAL_ENDPOINT',
        'gmTranslateMenuPair',
    ):
        assert required in afp, f"Missing macOS parity patch in apply_fusion_patches.py: {required}"
    assert "(GPL-3.0) & MuseScore Limited." not in afp, "Unescaped XML ampersand in MACOSX_BUNDLE_COPYRIGHT"

    dmg_sh = (REPO_ROOT / "installer" / "macos" / "build_macos_dmg.sh").read_text(encoding="utf-8")
    assert "knowledge/i18n" in dmg_sh
    assert "demo_canon.mscz" in dmg_sh
    assert "musicxml.xsd" in dmg_sh
    assert 'plutil -lint "${APP_DST}/Contents/Info.plist"' in dmg_sh
    assert "--exclude='/*.pth'" in dmg_sh
    assert "--exclude='/_pytest*'" in dmg_sh
    assert "--exclude='_pytest*'" not in dmg_sh, "Unanchored _pytest* rsync exclude breaks numpy._pytesttester!"
    assert "--exclude='/music21/corpus/*/'" in dmg_sh
    assert "--exclude='music21/corpus'" not in dmg_sh, "Excluding music21/corpus directory breaks import music21!"
    assert "PYTHONDONTWRITEBYTECODE=1" in dmg_sh
    assert "web_app.api_health()" in dmg_sh
    assert "MACOS_SIDECAR_ISOLATED_HEALTH_OK" in dmg_sh

    ci_yml = (REPO_ROOT / ".github" / "workflows" / "build-macos-release.yml").read_text(encoding="utf-8")
    assert "macos-15" in ci_yml
    assert "apply_fusion_patches.py" in ci_yml
    assert "build_macos_dmg.sh" in ci_yml


def test_no_unbounded_long_centered_button_texts_in_active_qml():
    import re
    qml_dir = REPO_ROOT / "native_studio" / "qml"
    offenders = []
    scanned_blocks = 0
    for fn in ACTIVE_QML:
        txt = (qml_dir / fn).read_text(encoding="utf-8")
        for m in re.finditer(r"\bText\s*\{", txt):
            pos = m.end()
            depth = 1
            while pos < len(txt) and depth > 0:
                if txt[pos] == "{":
                    depth += 1
                elif txt[pos] == "}":
                    depth -= 1
                pos += 1
            blk = txt[m.end() : pos - 1]
            if "anchors.centerIn" not in blk:
                continue
            scanned_blocks += 1
            id_m = re.search(r"\bid\s*:\s*(\w+)", blk)
            if id_m and f"{id_m.group(1)}.implicitWidth" in txt:
                continue
            has_width_bound = (
                "width:" in blk
                or "Layout.fillWidth" in blk
                or "anchors.fill" in blk
                or ("anchors.left" in blk and "anchors.right" in blk)
            )
            has_fit = ("elide" in blk or "wrapMode" in blk) and has_width_bound
            if has_fit:
                continue
            for tm in re.finditer(r'tr(?:Fmt)?\(\s*"([^"]+)"\s*,\s*"([^"]+)"', blk):
                zh, en = tm.group(1), tm.group(2)
                if len(zh) >= 4 or len(en) >= 8:
                    ln = txt[: m.start()].count("\n") + 1
                    offenders.append(f"{fn}:{ln}:{zh}|{en}")
    assert scanned_blocks > 20, f"Parser scanned unexpectedly few centered Text blocks: {scanned_blocks}"
    assert not offenders, f"Unbounded centered button Text without width-bound elide/wrapMode/dynamic-width: {offenders[:10]}"


def test_no_developer_jargon_in_active_qml_ui():
    qml_dir = REPO_ROOT / "native_studio" / "qml"
    forbidden = (
        "单进程 C++20",
        "GSCORE_UNCERTAIN",
        "print manifest.json",
        "afdian.com/a/swy2026)",
        "内部免密模式",
        "内部永久密钥",
        "<transpose>",
        "柏林爱乐",
        "阶段 Ⅰ",
        "阶段 Ⅱ",
        "P0 拍号",
        "Rust 乐理实时校验",
        "(v1.0)",
        "试手",
    )
    hits = []
    for fn in ACTIVE_QML:
        txt = (qml_dir / fn).read_text(encoding="utf-8")
        code_lines = [ln for ln in txt.splitlines() if not ln.strip().startswith(("*", "//"))]
        body = "\n".join(code_lines)
        for tok in forbidden:
            if tok in body:
                hits.append(f"{fn}: {tok}")
    assert not hits, f"Developer/internal jargon leaked into active QML UI: {hits}"
