<p align="center">
  <img src="assets/brand/app_logo.png" width="104" alt="Graceful Melody Logo" />
</p>

<h1 align="center">Graceful Melody · 丝竹雅韵</h1>

<p align="center">
  <strong>Orchestral Score Preparation Workstation &amp; Optical Music Recognition</strong><br/>
  <em>Built for symphony orchestras, music libraries, conductors, conservatories, and engravers</em>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPL%20v3.0-1F5B37.svg" alt="License: GPL v3.0" /></a>
  <a href="https://github.com/swy2018/graceful-melody/releases/tag/v1.0.0-beta2"><img src="https://img.shields.io/badge/Release-v1.0.0--beta2-8B1E24.svg" alt="Release v1.0.0-beta2" /></a>
  <img src="https://img.shields.io/badge/Platforms-Windows%20%7C%20macOS-1C1917.svg" alt="Windows and macOS" />
  <img src="https://img.shields.io/badge/Languages-10%20Locales-8F6227.svg" alt="10 Languages" />
</p>

<p align="center">
  <a href="README.md">中文</a> · <strong>English</strong>
</p>

<p align="center">
  <a href="https://swy2018.github.io/graceful-melody-site/en/">Official Website</a> ·
  <a href="https://github.com/swy2018/graceful-melody/releases/tag/v1.0.0-beta2">Download v1.0.0-beta2</a> ·
  <a href="https://afdian.com/a/swy2026">GracefulOMR Pro Passes</a>
</p>

<p align="center">
  <img src="assets/showcase/mozart_k155_live_omr_compare_en.webp" width="100%" alt="Mozart String Quartet K. 155 archival scan OMR comparison: source scan vs. offline HOMR vs. GracefulOMR Pro (256/256 notes exact)" />
</p>

> Produced by **Wanyan Su Software Studio** (**Wanyan Su**) · The Chinese title “丝竹雅韵” (*Graceful Melody*) originates from the music performance and score collection feature in *Where Winds Meet*.

---

## Why Graceful Melody

Orchestra librarians, conductors, and conservatory musicians rarely start from a blank sheet—they work from archival scans, historical editions, photocopied conductor scores, and handwritten manuscripts under rehearsal deadlines. **Graceful Melody** unites full music engraving, concert-grade orchestral part publishing, and high-accuracy optical music recognition in a single desktop workstation.

---

## Empirical OMR Evaluation

All scores below were measured on strictly unseen validation sets using the same note-level evaluator. GracefulOMR Pro results reflect single-pass live inference with zero manual edits, compared directly against built-in offline **HOMR** as well as **Audiveris**, **SMT**, and **OEMER**:

| Benchmark & Material | GracefulOMR Pro | Offline HOMR | Audiveris | SMT / OEMER | Comparison |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Classical Printed Scores (D3 · 60 pages / 20 unseen works)** | **`97.41%`** (100% MusicXML compile) | `91.92%` | `78.14%` | `15.81%` / — | **`+5.49%` lead** |
| **Unseen Modern Handwritten & 2–4 Staff Systems (120 samples)** | **`44.81%`** (4-staff `67.54%`) | `9.80%` | — | — | **`4.57×` baseline** |
| **Mozart String Quartet K. 155 (Degraded Archival Scan)** | **`100.0%`** (256/256 notes · 0 syntax errors) | `0.00%` (collapsed staff · wrong key/meter) | — | — | **All 4 parts exact** |
| **1890s Historical Piano Prints (OLiMPiC · 30 full pages)** | **`82.52%`** (Onset `87.58%`) | `79.45%` | `33.88%` | `11.12%` / `0.33%` | **`+3.07%` lead** |
| **Mixed Archival Suite (NorthStar · 125 pages + 4 non-score controls)** | **`47.46%`** (Archival `42.11%` · Controls `4/4` clean) | `46.19%` (Archival `27.22%`) | `19.74%` | — | **Archival `+14.89%`** |

> **Scope Note**: Printed classical editions, 1890s scans, and degraded multi-part scores achieve high practical note accuracy. On unconstrained handwritten manuscripts, rhythm and multi-staff structure lead the offline baseline by `3.48–4.57×`, while individual pitches still benefit from measure-by-measure proofreading in the built-in scan comparison pane before rehearsal.

---

## Core Workflows

### 1. Dual-Engine OMR & Scan-Linked Proofreading

![Dual-engine OMR and scan comparison](assets/showcase/wf-01-omr-intake.webp)

- **Choose the right engine per page**: Use built-in offline **HOMR** for clean single-staff prints, or invoke **GracefulOMR Pro** by page range for archival scans, historical prints, multi-staff scores, and manuscripts (up to 600 DPI).
- **Exact scan linkage**: Uncertain spots anchor directly to source coordinates—click any item to jump straight to the matching measure with zoom, 90° rotation, confidence overview, and full undo history.

### 2. In-Rehearsal Score Editing & Instant Theory Validation

![In-rehearsal edits and theory validation](assets/showcase/wf-02-rehearsal-rust.webp)

- **Precise scopes**: Apply clef conversions (`Treble / Alto / Tenor / Bass / 8va / 8vb`), key-aware transpositions, and orchestral bowings/dynamics by canvas selection, measure range, or rehearsal marks (`11-14`, `B-D`).
- **Real-time validation**: Audits measure durations, key consistency, and structure in milliseconds, with automatic recovery for malformed `.mxl` / MusicXML files.

### 3. Orchestral Librarian Desk & Part Publishing

![Orchestral part split and librarian desk](assets/showcase/wf-03-librarian-split.webp)

- **Page turns & duplex booklets**: Tempo-aware odd-page turn optimization aligns turns to multi-bar rests (adding *V.S.* when active), paired with **A4 / B4 / 9×12″ / 10×13″** concert formats and mirrored saddle-stitch imposition.
- **Large-ensemble toolkit**: Historical crooks, keyless brass, 70% transposed cue notes with pitched cue clefs ahead of long rests, `div. / a 2` round-trips, concertmaster bowing propagation, *Vi–de* cuts, score-to-part errata diff, and batch PDF / `.mscz` export.

### 4. Bidirectional Polyphonic Staff ↔ Vector Jianpu

![Bidirectional Staff and Jianpu conversion](assets/showcase/wf-04-jianpu-vector.webp)

- Live **Movable-Do / Fixed-Do** polyphonic rendering preserving ties, accidentals, octave dots, and rhythms; edit Jianpu text back to standard 5-line staff and export publication-grade **A4 vector PDFs**.

### 5. Orchestra Pit Dark Mode & Instant 10-Language Switching

| Low-Glare Orchestra Pit Dark Mode | Live 10-Language Switching (Synced Native Menus) |
| :---: | :---: |
| ![Pit Dark Mode](assets/showcase/wf-05-dark-pit.webp) | ![Native English UI](assets/showcase/wf-06-multilang-en.webp) |

---

## Cross-Platform Parity & 10 Conservatory Languages

- **Windows x64 & macOS Apple Silicon**: Identical workflows, layouts, orchestral tools, and file fidelity across platforms (with native `Ctrl`/`⌘` shortcuts and macOS global menu bar). Self-contained installers require no separate Python, Rust, or MuseScore setup.
- **10 Conservatory-Proofread Locales**: Simplified Chinese, Traditional Chinese, English, Japanese, Korean, French, German, Italian, Spanish, and Russian—verified against standard conservatory terminology (*Partitur / Stimmen / Stichnoten*, *Partition / Parties séparées / Petites notes*, etc.).

### First-Launch Note (Unsigned Open-Source Installers)

Current standalone open-source installers do not yet include commercial code-signing certificates. If your operating system prompts on first launch:

- **macOS**: Go to **System Settings → Privacy & Security → Open Anyway**.
- **Windows**: In Windows SmartScreen, click **More info → Run anyway**.

---

## Open-Source & Cloud Boundary

| Dimension | Graceful Melody Workstation (This Repo) | GracefulOMR Pro Cloud Service |
| :--- | :--- | :--- |
| **License & Cost** | **[GNU GPL v3.0](LICENSE) · Free & Open Source** | Independent proprietary cloud engine · **3 free trials per device (up to 10 pages each)** |
| **Execution** | Runs fully offline (incl. built-in HOMR) | Serverless GPU endpoint (Asia & global access) |
| **Passes** | No watermarks, no ads, no feature locks | [Afdian](https://afdian.com/a/swy2026): Day ¥28 / Month ¥58 / Year ¥598 (up to 2 devices) |
| **Privacy** | Editing, publishing & offline OMR stay local | Only user-selected pages are sent and deleted immediately after recognition—never stored or used for training |

---

## Build From Source (Developers)

### Windows x64 (VS 2022/2026 + Qt 6.10.2 + Rust + uv)

```powershell
uv sync --group dev
uv run pytest tests -q

cd rust_core && cargo test --release && cargo build --release && cd ..

uv run python native_studio/apply_fusion_patches.py
# Build & install with ninja under VS DevShell + Qt 6.10.2 to produce GracefulMelody.exe

uv run python installer/build_installer_v2.py
```

### macOS Apple Silicon (Xcode CLT + Qt 6.10.2 + Rust + uv)

```bash
(cd rust_core && cargo test --release && cargo build --release)
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e . --group dev
.venv/bin/pytest -q -k "not musescore_cli"
# See .github/workflows/build-macos-release.yml & installer/macos/build_macos_dmg.sh for full .app/.dmg packaging
```

---

## License

Produced by **Wanyan Su** (**Wanyan Su Software Studio**). The desktop workstation is licensed under **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)**, incorporating the **MuseScore Studio 4.7.8** engraving core.
