# Graceful Melody (丝竹雅韵) macOS Build & `.dmg` Packaging Guide

This kit mirrors Windows `installer/build_installer_v2.py` to produce Apple Silicon (`arm64`) or Universal2 `.dmg` installers for formal `v1.0.0+` releases.

## Prerequisites (macOS 14+ / Xcode 16+ / Qt 6.10.2)
1. Clone MuseScore 4.7.8 into `../gm_v2_native/MuseScore` and apply our idempotent native shell patcher:
   ```bash
   python3 native_studio/apply_fusion_patches.py
   ```
2. Build native `GracefulMelody.app` with Qt 6.10.2 (`-DMUE_BUILD_UNIT_TESTS=OFF -DCMAKE_BUILD_TYPE=Release`) and install into `../gm_v2_native/install_release/GracefulMelody.app`.
3. Build the Rust core:
   ```bash
   (cd rust_core && cargo test --quiet && cargo build --release)
   ```
4. Sync Python 3.12 runtime dependencies:
   ```bash
   uv sync --frozen
   ```
5. Build & verify `.dmg` + `.sha256`:
   ```bash
   GM_VERSION=1.0.0 GM_ARCH=arm64 bash installer/macos/build_macos_dmg.sh
   ```
   For signed + notarized production distribution, export `APPLE_CODESIGN_IDENTITY` and `APPLE_NOTARY_PROFILE` (configured via `xcrun notarytool store-credentials`).

## Release Asset Naming Contract (Synced with `graceful-melody-site`)
- Apple Silicon: `GracefulMelody-<VERSION>-macOS-arm64.dmg` + `.sha256`
- Windows x64: `GracefulMelody-<VERSION>-Setup-x64.exe` + `.sha256`
