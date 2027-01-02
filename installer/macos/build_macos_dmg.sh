#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Reproducible macOS (Apple Silicon arm64 / Universal2) .app & .dmg packager for
# 丝竹雅韵 · Graceful Melody (Open-Source Studio, GNU GPL v3.0).
#
# Mirrors installer/build_installer_v2.py security & cleanliness guarantees:
#   - Bundles native Qt6/MuseScore GracefulMelody.app + Rust symscore_rs + Python 3.12 runtime
#   - Bundles official W3C MusicXML 4.0 XSD schemas (src/symscore/schema/*.xsd)
#   - Enforces strict negative leak guards (ZERO private models, GGUF, cloud_training, custom_symbols)
#   - Optional Apple Developer ID codesigning + notarytool notarization + stapling
#   - Emits GracefulMelody-<VERSION>-macOS-<ARCH>.dmg + .sha256 receipt

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

VERSION="${GM_VERSION:-1.0.0-beta3}"
ARCH="${GM_ARCH:-arm64}" # arm64 | x86_64 | universal
NATIVE_APP="${GM_NATIVE_APP:-${REPO_ROOT}/../gm_v2_native/install_release/GracefulMelody.app}"
PYTHON_HOME_SRC="${GM_PYTHON_HOME:-$(python3 -c 'import sys; print(sys.base_prefix)')}"
VENV_SITE="${GM_VENV_SITE:-${REPO_ROOT}/.venv/lib/python3.12/site-packages}"
RUST_BIN="${GM_RUST_BIN:-${REPO_ROOT}/rust_core/target/release/symscore_rs}"
STAGE_ROOT="${REPO_ROOT}/installer/stage_macos"
DIST_DIR="${REPO_ROOT}/dist"
DMG_NAME="GracefulMelody-${VERSION}-macOS-${ARCH}.dmg"
DMG_PATH="${DIST_DIR}/${DMG_NAME}"

echo "==> [1/6] Preflight checks (version=${VERSION}, arch=${ARCH})..."
[[ -d "${NATIVE_APP}" ]] || { echo "ERROR: Missing native app bundle: ${NATIVE_APP}" >&2; exit 1; }
[[ -x "${RUST_BIN}" ]] || { echo "ERROR: Missing Rust release binary: ${RUST_BIN}" >&2; exit 1; }
[[ -d "${VENV_SITE}" ]] || { echo "ERROR: Missing Python site-packages: ${VENV_SITE}" >&2; exit 1; }
[[ -f "${REPO_ROOT}/src/symscore/schema/musicxml.xsd" ]] || { echo "ERROR: Missing bundled musicxml.xsd" >&2; exit 1; }

echo "==> [2/6] Staging GracefulMelody.app into ${STAGE_ROOT}..."
rm -rf "${STAGE_ROOT}"
mkdir -p "${STAGE_ROOT}" "${DIST_DIR}"
APP_DST="${STAGE_ROOT}/GracefulMelody.app"
RES_DIR="${APP_DST}/Contents/Resources"
ditto "${NATIVE_APP}" "${APP_DST}"

echo "==> [3/6] Embedding Rust symscore_rs & Python 3.12 runtime + official MusicXML 4.0 XSD..."
mkdir -p "${RES_DIR}/runtime/rust" "${RES_DIR}/runtime/python" "${RES_DIR}/runtime/app/src" "${RES_DIR}/runtime/app/knowledge" "${RES_DIR}/runtime/app/assets"
cp -f "${RUST_BIN}" "${RES_DIR}/runtime/rust/symscore_rs"
chmod +x "${RES_DIR}/runtime/rust/symscore_rs"

# Copy portable Python runtime (excluding top-level stdlib test suites, tcl/tk, caches — anchored with '/' so nested package helpers stay intact!)
rsync -a \
  --exclude='__pycache__' --exclude='*.pyc' \
  --exclude='/lib/python3.12/test' --exclude='/lib/python3.12/idlelib' \
  --exclude='/lib/python3.12/tkinter' --exclude='/lib/python3.12/turtledemo' \
  --exclude='/lib/python3.12/ensurepip' \
  "${PYTHON_HOME_SRC}/" "${RES_DIR}/runtime/python/"

SITE_DST="${RES_DIR}/runtime/python/lib/python3.12/site-packages"
mkdir -p "${SITE_DST}"
# Anchor top-level dev-tool excludes with '/' so nested runtime helpers like numpy/_pytesttester.py are NEVER stripped!
# Exclude top-level editable *.pth files (matches Windows build_installer_v2.py) so host CI paths never leak into the bundle.
# For music21/corpus, keep music21/corpus/__init__.py & .py modules while stripping heavy corpus score subdirectories.
rsync -a \
  --exclude='__pycache__' --exclude='*.pyc' \
  --exclude='/*.pth' \
  --exclude='/pytest*' --exclude='/_pytest*' \
  --exclude='/hypothesis*' --exclude='/ruff*' --exclude='/pip*' --exclude='/setuptools*' \
  --exclude='/wheel*' --exclude='/matplotlib*' --exclude='/scipy*' --exclude='/sklearn*' \
  --exclude='/music21/corpus/*/' \
  "${VENV_SITE}/" "${SITE_DST}/"

# Copy symscore backend (including src/symscore/schema/*.xsd and knowledge/i18n/*!)
rsync -a --exclude='__pycache__' --exclude='*.pyc' \
  "${REPO_ROOT}/src/symscore/" "${RES_DIR}/runtime/app/src/symscore/"
cp -f "${REPO_ROOT}/pyproject.toml" "${RES_DIR}/runtime/app/pyproject.toml"
cp -f "${REPO_ROOT}/knowledge/orchestral_theory.json" "${RES_DIR}/runtime/app/knowledge/"
if [[ -d "${REPO_ROOT}/knowledge/i18n" ]]; then
  mkdir -p "${RES_DIR}/runtime/app/knowledge/i18n"
  rsync -a "${REPO_ROOT}/knowledge/i18n/" "${RES_DIR}/runtime/app/knowledge/i18n/"
fi
mkdir -p "${RES_DIR}/assets"
[[ -f "${REPO_ROOT}/assets/brand/app_logo.png" ]] && cp -f "${REPO_ROOT}/assets/brand/app_logo.png" "${RES_DIR}/assets/"
for f in demo_canon.musicxml demo_canon.mscz; do
  if [[ -f "${REPO_ROOT}/assets/${f}" ]]; then
    cp -f "${REPO_ROOT}/assets/${f}" "${RES_DIR}/runtime/app/assets/"
    cp -f "${REPO_ROOT}/assets/${f}" "${RES_DIR}/assets/"
  fi
done

# Bundle verified FluidR3Mono_GM.sf3 alongside MS Basic.sf3 so both are auto-loaded in Mixer out of the box
FLUID_SF3_DST="${RES_DIR}/sound/FluidR3Mono_GM.sf3"
FLUID_SF3_SHA="2aacd036d7058d40a371846ef2f5dc5f130d648ab3837fe2626591ba49a71254"
mkdir -p "${RES_DIR}/sound"
if [[ ! -f "${FLUID_SF3_DST}" ]] || [[ "$(shasum -a 256 "${FLUID_SF3_DST}" | awk '{print $1}')" != "${FLUID_SF3_SHA}" ]]; then
  echo "  Downloading verified FluidR3Mono_GM.sf3 from official MuseScore v3.6.2..."
  curl -fsSL "https://github.com/musescore/MuseScore/raw/v3.6.2/share/sound/FluidR3Mono_GM.sf3" -o "${FLUID_SF3_DST}"
  GOT_SHA="$(shasum -a 256 "${FLUID_SF3_DST}" | awk '{print $1}')"
  if [[ "${GOT_SHA}" != "${FLUID_SF3_SHA}" ]]; then
    echo "ERROR: FluidR3Mono_GM.sf3 SHA-256 mismatch: expected ${FLUID_SF3_SHA}, got ${GOT_SHA}" >&2
    exit 1
  fi
fi

echo "==> [4/6] Running strict negative leak guards & isolated health checks..."
for forbidden in "${RES_DIR}/models" "${RES_DIR}/runtime/app/models" "${RES_DIR}/runtime/app/cloud_training" "${RES_DIR}/runtime/app/knowledge/custom_symbols.json"; do
  if [[ -e "${forbidden}" ]]; then
    echo "ERROR: Forbidden private artifact found in macOS staging: ${forbidden}" >&2
    exit 1
  fi
done
if find "${APP_DST}" -type f \( -iname '*.gguf' -o -iname '*tier4*' -o -iname '*local_real*' -o -iname 'custom_symbols.json' \) | grep -q .; then
  echo "ERROR: Forbidden private model/symbol file found inside staged .app!" >&2
  exit 1
fi
[[ -f "${RES_DIR}/runtime/app/src/symscore/schema/musicxml.xsd" ]] || { echo "ERROR: Missing staged musicxml.xsd" >&2; exit 1; }
[[ -f "${RES_DIR}/runtime/app/knowledge/i18n/ui_strings.json" ]] || { echo "ERROR: Missing staged knowledge/i18n/ui_strings.json" >&2; exit 1; }
[[ -d "${APP_DST}/Contents/Frameworks/QtCore.framework" ]] || { echo "ERROR: Missing QtCore.framework (did macdeployqt run?)" >&2; exit 1; }
[[ -f "${RES_DIR}/locale/musescore_zh_CN.qm" ]] || { echo "ERROR: Missing MuseScore locale/musescore_zh_CN.qm inside GracefulMelody.app" >&2; exit 1; }
[[ -f "${RES_DIR}/sound/MS Basic.sf3" ]] || { echo "ERROR: Missing built-in MS Basic.sf3 inside GracefulMelody.app/Contents/Resources/sound" >&2; exit 1; }
[[ -f "${RES_DIR}/sound/FluidR3Mono_GM.sf3" ]] || { echo "ERROR: Missing built-in FluidR3Mono_GM.sf3 inside GracefulMelody.app/Contents/Resources/sound" >&2; exit 1; }
plutil -lint "${APP_DST}/Contents/Info.plist" || { echo "ERROR: Invalid XML in GracefulMelody.app/Contents/Info.plist!" >&2; exit 1; }

"${RES_DIR}/runtime/rust/symscore_rs" health | grep -q '"ready"'

# Hard CI gate: verify isolated bundled Python sidecar imports ALL runtime deps & serves /api/health + /api/omr/provider/status!
# Uses isolated temp HOME/TMPDIR/SYMSCORE_DATA_DIR + -B/PYTHONDONTWRITEBYTECODE=1 so zero stray files/.pyc pollute staged .app before codesign!
echo "  Verifying isolated bundled Python sidecar runtime..."
VERIFY_TMP="$(mktemp -d)"
trap 'rm -rf "${VERIFY_TMP}"' EXIT
env -i \
  PATH="/usr/bin:/bin" \
  HOME="${VERIFY_TMP}" \
  TMPDIR="${VERIFY_TMP}" \
  SYMSCORE_DATA_DIR="${VERIFY_TMP}/userdata" \
  PYTHONHOME="${RES_DIR}/runtime/python" \
  PYTHONPATH="${RES_DIR}/runtime/app/src" \
  PYTHONNOUSERSITE=1 \
  PYTHONDONTWRITEBYTECODE=1 \
  PYTHONUTF8=1 \
  GRACEFUL_OMR_OFFICIAL_ENDPOINT="" \
  "${RES_DIR}/runtime/python/bin/python3" -B -c '
import asyncio, os
import numpy, PIL, fitz, lxml, music21, onnxruntime, homr, cv2, fastapi, uvicorn, pydantic, verovio
import python_multipart
import symscore.web.app as web_app
import symscore.external_omr, symscore.pdf_prep, symscore.omr, symscore.jianpu
import symscore.orchestra_librarian, symscore.orchestra_v100, symscore.updater
bundled_src = os.path.realpath(os.environ["PYTHONPATH"])
actual_app = os.path.realpath(web_app.__file__)
assert actual_app.startswith(bundled_src + os.sep), f"Leaked non-bundled symscore path: {actual_app} vs {bundled_src}"
h = web_app.api_health()
assert isinstance(h, dict) and h.get("ok") is True, h
st = asyncio.run(web_app.api_omr_provider_status())
assert isinstance(st, dict) and "mode" in st, st
print("MACOS_SIDECAR_ISOLATED_HEALTH_OK")
'
rm -rf "${VERIFY_TMP}"
trap - EXIT

sign_macho_tree() {
  local ident="$1"
  shift
  local sign_flags=("$@")
  # Sign loose Mach-O executables/libraries inside runtime/, PlugIns/, and top-level Frameworks/*.dylib
  # (never sign raw inner binaries inside *.framework bundles without signing the outer .framework bundle!)
  while IFS= read -r -d '' f; do
    if file -b "${f}" | grep -q "Mach-O"; then
      codesign --force ${sign_flags[@]+"${sign_flags[@]}"} --sign "${ident}" "${f}"
    fi
  done < <(find "${RES_DIR}/runtime" "${APP_DST}/Contents/PlugIns" -type f \( -name '*.dylib' -o -name '*.so' -o -perm -111 \) -print0 2>/dev/null)

  while IFS= read -r -d '' dylib; do
    if file -b "${dylib}" | grep -q "Mach-O"; then
      codesign --force ${sign_flags[@]+"${sign_flags[@]}"} --sign "${ident}" "${dylib}"
    fi
  done < <(find "${APP_DST}/Contents/Frameworks" -maxdepth 1 -type f -name '*.dylib' -print0 2>/dev/null)

  # Sign every .framework bundle cleanly from inside-out
  while IFS= read -r -d '' fw; do
    codesign --force ${sign_flags[@]+"${sign_flags[@]}"} --sign "${ident}" "${fw}"
  done < <(find "${APP_DST}/Contents/Frameworks" -maxdepth 1 -type d -name '*.framework' -print0 2>/dev/null)
}

APP_ENTITLEMENTS="${GM_ENTITLEMENTS:-}"
APPEX_ENTITLEMENTS="${GM_APPEX_ENTITLEMENTS:-}"
if [[ -n "${APPLE_CODESIGN_IDENTITY:-}" ]]; then
  echo "==> [5/6] Codesigning GracefulMelody.app inside-out with Hardened Runtime (${APPLE_CODESIGN_IDENTITY})..."
  sign_macho_tree "${APPLE_CODESIGN_IDENTITY}" --options runtime --timestamp
  APPEX_PATH="${APP_DST}/Contents/PlugIns/MuseScoreQuickLookPreviewExtension.appex"
  if [[ -d "${APPEX_PATH}" ]]; then
    if [[ -n "${APPEX_ENTITLEMENTS}" && -f "${APPEX_ENTITLEMENTS}" ]]; then
      codesign --force --options runtime --timestamp --entitlements "${APPEX_ENTITLEMENTS}" --sign "${APPLE_CODESIGN_IDENTITY}" "${APPEX_PATH}"
    else
      codesign --force --options runtime --timestamp --sign "${APPLE_CODESIGN_IDENTITY}" "${APPEX_PATH}"
    fi
  fi
  if [[ -n "${APP_ENTITLEMENTS}" && -f "${APP_ENTITLEMENTS}" ]]; then
    codesign --force --options runtime --timestamp --entitlements "${APP_ENTITLEMENTS}" --sign "${APPLE_CODESIGN_IDENTITY}" "${APP_DST}"
  else
    codesign --force --options runtime --timestamp --sign "${APPLE_CODESIGN_IDENTITY}" "${APP_DST}"
  fi
  codesign --verify --deep --strict --verbose=2 "${APP_DST}"
else
  echo "==> [5/6] APPLE_CODESIGN_IDENTITY not set — applying inside-out ad-hoc signature..."
  sign_macho_tree -
  APPEX_PATH="${APP_DST}/Contents/PlugIns/MuseScoreQuickLookPreviewExtension.appex"
  if [[ -d "${APPEX_PATH}" ]]; then
    codesign --force --sign - "${APPEX_PATH}"
  fi
  codesign --force --sign - "${APP_DST}"
  codesign --verify --deep --strict "${APP_DST}"
fi

echo "==> [6/6] Building compressed APFS/UDZO disk image: ${DMG_PATH}..."
DMG_SRC="${STAGE_ROOT}/dmg_root"
rm -rf "${DMG_SRC}"
mkdir -p "${DMG_SRC}"
ditto "${APP_DST}" "${DMG_SRC}/GracefulMelody.app"
ln -s /Applications "${DMG_SRC}/Applications"

rm -f "${DMG_PATH}" "${DMG_PATH}.sha256"
hdiutil create -volname "Graceful Melody ${VERSION}" -srcfolder "${DMG_SRC}" -ov -format UDZO -imagekey zlib-level=9 "${DMG_PATH}"

if [[ -n "${APPLE_CODESIGN_IDENTITY:-}" ]]; then
  codesign --force --timestamp --sign "${APPLE_CODESIGN_IDENTITY}" "${DMG_PATH}"
fi
if [[ -n "${APPLE_NOTARY_PROFILE:-}" ]]; then
  echo "==> Submitting ${DMG_NAME} for Apple notarization (profile=${APPLE_NOTARY_PROFILE})..."
  xcrun notarytool submit "${DMG_PATH}" --keychain-profile "${APPLE_NOTARY_PROFILE}" --wait
  xcrun stapler staple "${DMG_PATH}"
fi

(cd "${DIST_DIR}" && shasum -a 256 "${DMG_NAME}" > "${DMG_NAME}.sha256")
echo "DONE: ${DMG_PATH}"
cat "${DMG_PATH}.sha256"
