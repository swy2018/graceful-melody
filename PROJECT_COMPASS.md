# Project Compass — 丝竹雅韵 · Graceful Melody (`symphony-score-studio`)

## 1. Durable Design Principles (Decision Tie-Breakers)
1. **World #1 Score Workstation (Not "MuseScore + Plugins")**: MuseScore is an embedded capability, never the ceiling. Prioritize unified workflow, visual clarity, proofreading ergonomics, I/O reliability, large-score performance, and stability above feature bloat.
2. **Ship v1.0.0 First, Evolve to v2.0 Full Power**: Release a rock-solid `v1.0.0` once `GracefulOMR Pro` (Stage 4.5) decisively beats built-in `HOMR` across printed, scanned, photographed, and handwritten scores, to validate paid conversion immediately (`￥0` extra fixed spend: no paid code-signing cert or custom domain in `v1.0.0`).
3. **GPL-3.0 Arms-Length Boundary**: Keep the open-source desktop workstation cleanly separated from closed-source `GracefulOMR Pro` over the strict `graceful-omr-v1` HTTP contract with zero code linking.
4. **Evidence-First UI & Stability Gate**: Every release requires automated test pass (`pytest`) plus real desktop E2E verification (UI flows, live cloud OMR, Afdian activation flow, installer launch) before flipping `swy2018/graceful-melody` public or publishing.
5. **Local-First & Zero-Cost Engineering**: Desktop workstation upgrades (`v2.0`) rely on disciplined software engineering (`￥0` cash), keeping startup fast, memory clean, and projects crash-recoverable.

## 2. Measurable Subsystem Goals
- **v1.0.0 Launch Gate**:
  - `pytest` unit/integration suite: `100%` passing (`491/491` baseline) + real desktop E2E verification against live Serverless `GracefulOMR Pro` + Afdian activation flow.
  - Public website (`swy2018.github.io/graceful-melody-site/`) and GitHub Release synchronized; old pre-release Betas listed for approved cleanup per release rules.
- **v2.0 World-Class Workstation Upgrade**:
  - Native Jianpu (Numbered Musical Notation) rendering & 1-click lossless Staff ↔ Jianpu conversion.
  - Pixel-locked source image ↔ score interactive proofreading with confidence-heatmap quick-jump.
  - Unified modern UI/UX flow overhaul, 100-page large-score zero-lag rendering, automatic crash recovery, and live orchestral/Chinese-traditional score ↔ part synchronization.
- **Explicit Non-Goals (v1.0.0)**:
  - No Windows EV/OV code-signing certificate or custom domain purchase in `v1.0.0`; no always-on backend servers.
