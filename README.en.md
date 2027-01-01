<p align="center">
  <img src="assets/brand/app_logo.png" width="112" alt="Graceful Melody Logo" />
</p>

<h1 align="center">Graceful Melody · 丝竹雅韵</h1>

<p align="center">
  <strong>Orchestral Score Preparation Workstation &amp; Optical Music Recognition Engine</strong><br/>
  <em>Built for symphony orchestras, music libraries, conductors, conservatories, and music publishers</em>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-GNU%20GPL%20v3.0-1F5B37.svg" alt="License: GPL v3.0" /></a>
  <img src="https://img.shields.io/badge/Release-v1.0.0--beta2-8B1E24.svg" alt="Version 1.0.0-beta2" />
  <img src="https://img.shields.io/badge/Platform-Windows%20x64%20%7C%20macOS%20Apple%20Silicon-1C1917.svg" alt="Windows x64 & macOS arm64" />
  <img src="https://img.shields.io/badge/Locales-10%20Conservatory%20Languages-8F6227.svg" alt="10 Languages" />
  <img src="https://img.shields.io/badge/Core-C%2B%2B20%2FQt6%20%2B%20MuseScore%204.7.8%20%2B%20VST3%20%2B%20Rust-5C544B.svg" alt="Tech Stack" />
</p>

<p align="center">
  <a href="README.md">中文</a> · <strong>English</strong>
</p>

<p align="center">
  <a href="https://swy2018.github.io/graceful-melody-site/en/">Official Website</a> ·
  <a href="https://github.com/swy2018/graceful-melody/releases/tag/v1.0.0-beta2">Download v1.0.0-beta2</a> ·
  <a href="https://afdian.com/a/swy2026">GracefulOMR Pro Licensing (Afdian)</a>
</p>

<p align="center">
  <img src="assets/showcase/mozart_k155_live_omr_compare_en.webp" width="100%" alt="Fair 4-part archival quartet OMR audit: Mozart String Quartet No. 2, K. 155 — degraded scan vs. built-in offline HOMR (5 red-boxed error types, 0.00% strict F1) vs. GracefulOMR Pro (256/256 notes exact, 100.0%)" />
</p>

> **Wanyan Su Software Studio** · Author: **Wanyan Su** · The Chinese name “丝竹雅韵” (*Graceful Melody*) originates from the music performance and score collection feature in *Where Winds Meet* (`《燕云十六声》`).

---

## 1. Empirical OMR Evaluation Across Five Benchmark Suites

All scores below were measured on strictly disjoint validation sets using the same note-level evaluator. GracefulOMR Pro rows 2–5 reflect **single-pass live FP8 inference** from our Alibaba Cloud Singapore production gateway (zero manual edits) alongside built-in offline **HOMR**, **Audiveris**, **SMT**, and **OEMER**:

| # | Benchmark & Material | GracefulOMR Pro (8B) | Offline HOMR | Audiveris | SMT / OEMER | Summary |
| :---: | :--- | :--- | :---: | :---: | :---: | :--- |
| 1 | **`D3 disjoint_val`**<br/>60 pages · 20 unseen classical works | **`97.41%`**<br/>100% MusicXML compile (BF16) | `91.92%` | `78.14%` | `15.81%` / — | **`+5.49%` vs. Baseline** |
| 2 | **`stage4_5_modern_hw_val`**<br/>120 unseen modern handwritten & 2–4 staff systems | **`44.81%`**<br/>100% syntax · Onset `55.84%` · 4-staff `67.54%` | `9.80%` | — | — | **`4.57×` Baseline** |
| 3 | **Mozart String Quartet K. 155**<br/>4-part degraded archival scan (skew + coffee stain · both engines render) | **`100.0% (256/256 notes)`**<br/>13 bars, 4 staves, Alto clef, 3#, triplets · 0 syntax errors | `0.00%`<br/>Renders 1 collapsed Voice staff; missing 3#, phantom 6/8 & 6#, clef flips | — | — | **256/256 Notes Exact** |
| 4 | **`OLiMPiC dev`**<br/>30 full-page 1890s historical piano scans | **`82.52%`**<br/>100% syntax · Onset `87.58%` · Pitch set `93.94%` | `79.45%` | `33.88%` | `11.12%` / `0.33%` | **`+3.07%` vs. Baseline** |
| 5 | **`OMR-NorthStar v0.1`**<br/>125 full pages (incl. 600 DPI archival) + 4 negative controls | **`47.46%`**<br/>Archival ALS `42.11%` · HWM `4.87%` · NC-Gate `4/4` zero false notes | `46.19%`<br/>ALS `27.22%` · HWM `1.40%` | `19.74%`<br/>ALS `0.09%` | — | **Overall Lead · ALS `+14.89%` · HWM `3.48×`** |

> **Current Scope Note**: In `v1.0.0-beta2`, printed classical scores, 1890s piano scans, and degraded multi-part scores achieve high practical note accuracy. On unconstrained wild handwritten manuscripts (HWM), GracefulOMR Pro leads the offline baseline by `3.48–4.57×` on rhythm and structure, while note-level pitch still requires verification in the built-in pixel-grounded proofreader and remains a primary focus for upcoming releases.

---

## 2. Core Orchestral Workflows (Native v1.0.0-beta2 Captures)

### 1. Dual-Engine OMR & Pixel-Grounded Scan Proofreading

![Dual-engine OMR and scan comparison](assets/showcase/wf-01-omr-intake.webp)

- **Select the right engine per page**: Use free built-in offline **HOMR** for crisp modern prints, or invoke **GracefulOMR Pro** by page range for archival scans, historical prints, and complex multi-staff scores (up to 45MP / 600 DPI).
- **Pixel-linked review**: Every `GSCORE_UNCERTAIN` flag maps back to exact bounding boxes on the source scan, paired with zoom, 90° rotation, per-bar confidence heatmap, and a unified global LIFO undo/redo stack.

---

### 2. In-Rehearsal Score Editing & Millisecond Rust Validation

![In-rehearsal edits and Rust validation](assets/showcase/wf-02-rehearsal-rust.webp)

- **Three precise scopes**: Edit by canvas selection, measure range, or rehearsal mark (`11-14`, `B-D`) — applying sub-40 ms clef conversions (`Treble / Alto / Tenor / Bass / 8va / 8vb`), key-aware transpositions, and orchestral bowings/dynamics directly in memory.
- **Native Rust validator (`symscore_rs`)**: Audits durations, key consistency, and structure in ~2 ms, with automatic recovery for malformed `.mxl` / MusicXML files.

---

### 3. Concert-Grade Orchestral Librarian Suite & Part Publishing

![Orchestral part split and librarian desk](assets/showcase/wf-03-librarian-split.webp)

- **Page turns & duplex imposition**: Tempo-aware **Verso** odd-page turn optimization plus mirrored saddle-stitch duplex margins for **A4 / B4 / 9×12″ concert stock / Letter**.
- **Large-ensemble tools**: Historical crooks, keyless brass, transposed 70% cue notes with pitched cue clefs ahead of ≥8-bar multirests, `div. / a 2` round-trips, principal string bowing propagation, Vi-de cuts, score-to-part errata diff, and batch PDF / `.mscz` export.

---

### 4. Bidirectional Polyphonic Staff ↔ Vector Jianpu

![Bidirectional Staff and Jianpu conversion](assets/showcase/wf-04-jianpu-vector.webp)

- Live **Movable-Do / Fixed-Do** polyphonic rendering preserving ties, accidentals, octave dots, and dotted rhythms; round-trip editable Jianpu drafts back to standard 5-line staff; export publication-grade **A4 vector PDFs**.

---

### 5. Orchestra Pit Dark Mode & Zero-Restart 10-Language Switching

| Low-Glare Orchestra Pit Dark Theme | Native English UI (Live Switch Across 10 Locales) |
| :---: | :---: |
| ![Pit Dark Mode](assets/showcase/wf-05-dark-pit.webp) | ![Native English UI](assets/showcase/wf-06-multilang-en.webp) |

---

## 3. Cross-Platform Parity & 10 Conservatory Languages

- **Windows x64 & macOS Apple Silicon**: Built from the same C++20/Qt6/Rust/Python codebase with identical workflows, layouts, and I/O fidelity (native `Ctrl`/`Cmd` shortcuts and macOS global menu bar). Self-contained installers (`.exe` / `.dmg`) require no separate Python, Rust, Java, or MuseScore setup.
- **10 Conservatory-Proofread Languages (`1,079` entries × `10` = `10,790` strings)**:

| Language | Code | Sample Musical Terms (Full Score · Parts · Transpose · Cue Notes · Bowing) |
| :--- | :---: | :--- |
| English | `en` | Full Score · Parts · Transpose · Cue Notes · Bowing · Page Turn |
| Deutsch | `de` | Partitur · Stimmen · Transposition · Stichnoten · Strichbezeichnung |
| Français | `fr` | Partition · Parties séparées · Transposition · Petites notes · Coups d’archet |
| Italiano | `it` | Partitura · Parti staccate · Trasposizione · Note guida · Arcate |
| Español | `es` | Partitura · Particellas · Transporte · Notas guía · Arcos |
| Русский | `ru` | Партитура · Партии · Транспонирование · Реплики · Штрихи |
| 日本語 | `ja` | 総譜 · パート譜 · 移調 · キュー音符 · ボーイング · 譜めくり |
| 한국어 | `ko` | 총보 · 파트보 · 이조 · 큐 노트 · 보잉 · 악보 넘김 |
| 简体中文 | `zh_CN` | 总谱 · 分谱 · 移调 · 提示音 · 弓法 · 翻谱点 |
| 繁體中文 | `zh_TW` | 總譜 · 分譜 · 移調 · 提示音 · 弓法 · 翻頁點 |

---

## 4. Open-Source & Cloud Service Boundary

| Aspect | Graceful Melody Workstation (This Repo) | GracefulOMR Pro Cloud Service |
| :--- | :--- | :--- |
| **License & Pricing** | **[GNU GPL v3.0](LICENSE) · Free & Open Source** | Independent proprietary cloud engine · **3 free trials per device** |
| **Execution** | 100% offline capable (incl. offline HOMR baseline) | Alibaba Cloud Singapore serverless GPU (Asia & global access) |
| **Passes** | No watermarks, no ads, no feature locks | [afdian.com/a/swy2026](https://afdian.com/a/swy2026): Day ¥28 / Month ¥58 / Year ¥598 |
| **Privacy** | All editing, publishing & offline OMR stay local | Only user-selected pages are sent; purged immediately after returning MusicXML — never stored or used for training |

---

## 5. Build From Source

### Windows x64 (Visual Studio 2022/2026 + Qt 6.10.2 + Rust + uv)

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
# See .github/workflows/build-macos-release.yml & installer/macos/build_macos_dmg.sh for full .app/.dmg build
```

---

## License

Produced by **Wanyan Su** (**Wanyan Su Software Studio**). The desktop workstation is licensed under **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)**, consistent with the integrated **MuseScore Studio 4** engraving engine.
