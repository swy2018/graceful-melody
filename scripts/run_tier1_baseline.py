"""Prepare clean single-staff benchmark strips (Sixiangqu p1 handwritten + Beethoven V1 scan)
and summarize local HOMR / Audiveris baselines."""

from __future__ import annotations

import json
import pathlib
import zipfile

import cv2
import numpy as np

from symscore.pdf_prep import crop_scan_region, prepare_omr_pages
from symscore.validator import parse_musicxml, validate_musicxml


def detect_individual_staves(img_path: pathlib.Path, *, min_line_coverage: float = 0.35) -> list[tuple[int, int]]:
    """Detect individual 5-line staff bands via horizontal ink projection (handles close handwritten staves)."""
    gray = cv2.imread(str(img_path), cv2.IMREAD_GRAYSCALE)
    h, w = gray.shape
    # Extract horizontal staff lines using a wide horizontal morphological opening
    inv = (gray < 185).astype(np.uint8) * 255
    horiz_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, w // 28), 1))
    lines_img = cv2.morphologyEx(inv, cv2.MORPH_OPEN, horiz_kernel)
    row_cov = (lines_img > 0).mean(axis=1)

    # Find contiguous line rows above threshold
    line_ys: list[int] = []
    in_run = False
    start = 0
    for y, v in enumerate(row_cov):
        if v >= min_line_coverage and not in_run:
            in_run = True
            start = y
        elif v < min_line_coverage and in_run:
            in_run = False
            line_ys.append((start + y - 1) // 2)
    if in_run:
        line_ys.append((start + h - 1) // 2)

    if len(line_ys) < 5:
        return []

    # Group consecutive lines into 5-line staves (staffline gap is ~8-28px; inter-staff gap > 35px)
    gaps = [line_ys[i + 1] - line_ys[i] for i in range(len(line_ys) - 1)]
    small_gaps = sorted(g for g in gaps if 4 <= g <= 45)
    staff_space = float(np.median(small_gaps)) if small_gaps else 14.0
    split_thresh = max(staff_space * 2.6, 36.0)

    groups: list[list[int]] = [[line_ys[0]]]
    for y in line_ys[1:]:
        if y - groups[-1][-1] > split_thresh:
            groups.append([y])
        else:
            groups[-1].append(y)

    # Keep groups with >= 4 detected staff lines (valid 5-line staves)
    staves = [(g[0], g[-1]) for g in groups if len(g) >= 4]
    # Compute midpoint boundaries so high ledger lines & fingerings never get cut off
    crops: list[tuple[int, int]] = []
    for idx, (s0, s1) in enumerate(staves):
        sh = max(20, s1 - s0)
        if idx == 0:
            y0 = max(0, s0 - int(sh * 1.15))
        else:
            prev_s1 = staves[idx - 1][1]
            y0 = max(0, (prev_s1 + s0) // 2 - int(sh * 0.12))
        if idx == len(staves) - 1:
            y1 = min(h, s1 + int(sh * 1.15))
        else:
            next_s0 = staves[idx + 1][0]
            y1 = min(h, (s1 + next_s0) // 2 + int(sh * 0.12))
        crops.append((y0, y1))
    return crops


def main() -> None:
    root = pathlib.Path(__file__).resolve().parents[1]
    bench_dir = root / "workspace_runs" / "tier123_benchmark"
    bench_dir.mkdir(parents=True, exist_ok=True)

    sxq = next((root / "samples" / "11.30弦乐乐谱").glob("*思乡曲*"))
    sxq_img = bench_dir / "sixiangqu_p1_prep" / "page_001.png"
    if not sxq_img.is_file():
        prep_sxq = prepare_omr_pages(sxq, bench_dir / "sixiangqu_p1_prep", pages=[1], target_width=1800, clean_pencil_noise=False)
        sxq_img = pathlib.Path(prep_sxq["rendered_pages"][0]["image_path"])

    im = cv2.imread(str(sxq_img))
    h, w = im.shape[:2]
    raw_crops = detect_individual_staves(sxq_img)
    print(f"Detected {len(raw_crops)} raw staff bands on Sixiangqu p1 ({w}x{h}): {raw_crops}")

    # Filter out blank decorative top stamp staff if 10 bands detected (keep 9 real music staves)
    # A blank staff has very little non-staff-line ink in the left 60% of the band.
    strips_dir = bench_dir / "sixiangqu_p1_strips"
    if strips_dir.exists():
        for old in strips_dir.glob("*.png"):
            old.unlink()
    strips_dir.mkdir(exist_ok=True)

    strips: list[dict] = []
    idx_out = 0
    for band_i, (y0, y1) in enumerate(raw_crops):
        # Skip the blank top stamp staff (band 0 if y1 < 0.22 * h and has almost no notes in left half)
        if band_i == 0 and len(raw_crops) >= 10 and y1 < int(h * 0.23):
            print(f"  Skipping top blank stamp staff band 0 ({y0}-{y1})")
            continue
        idx_out += 1
        sp = strips_dir / f"staff_{idx_out:02d}.png"
        crop_scan_region(sxq_img, (0, y0, w, y1), sp)
        strips.append({"index": idx_out, "file": sp.name, "path": str(sp), "y0": y0, "y1": y1})

    # Beethoven V1 printed orchestral scan strips (4 staves)
    beeth_img = bench_dir / "beethoven_v1_prep" / "page_001.png"
    beeth_strips: list[dict] = []
    if beeth_img.is_file():
        bim = cv2.imread(str(beeth_img))
        bh, bw = bim.shape[:2]
        bdir = bench_dir / "beethoven_v1_strips"
        if bdir.exists():
            for old in bdir.glob("*.png"):
                old.unlink()
        bdir.mkdir(exist_ok=True)
        for idx, (y0, y1) in enumerate(detect_individual_staves(beeth_img)[:4], 1):
            sp = bdir / f"beeth_staff_{idx:02d}.png"
            crop_scan_region(beeth_img, (0, y0, bw, y1), sp)
            beeth_strips.append({"index": idx, "file": sp.name, "path": str(sp), "y0": y0, "y1": y1})

    # Summarize already-generated HOMR & Audiveris baseline MusicXML outputs on Sixiangqu p1
    baselines: dict[str, dict] = {}
    for eng in ("homr", "audiveris"):
        xmls = list((bench_dir / f"baseline_{eng}_sixiangqu").glob("*.musicxml"))
        if not xmls:
            baselines[eng] = {"ok": False, "error": "No MusicXML generated"}
            print(f"BASELINE {eng:9s}: NO OUTPUT")
            continue
        raw = xmls[0].read_bytes()
        rep = validate_musicxml(raw).to_dict()
        mroot = parse_musicxml(raw)
        notes = mroot.findall(".//note")
        pitched = [n for n in notes if n.find("pitch") is not None]
        chords = [n for n in notes if n.find("chord") is not None]
        measures = mroot.findall(".//measure")
        baselines[eng] = {
            "ok": True,
            "file": xmls[0].name,
            "valid": rep.get("valid"),
            "measures": len(measures),
            "pitched_notes": len(pitched),
            "chords": len(chords),
            "errors": rep.get("error_count"),
            "warnings": rep.get("warning_count"),
        }
        print(
            f"BASELINE {eng:9s}: valid={rep.get('valid')} measures={len(measures)} "
            f"pitched={len(pitched)} chords={len(chords)} errors={rep.get('error_count')} warnings={rep.get('warning_count')}"
        )

    bundle_zip = bench_dir / "tier1_bench_inputs.zip"
    with zipfile.ZipFile(bundle_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(sxq_img, "sixiangqu_p1.png")
        for s in strips:
            zf.write(s["path"], f"sixiangqu_strips/{s['file']}")
        for s in beeth_strips:
            zf.write(s["path"], f"beethoven_strips/{s['file']}")

    summary = {
        "sixiangqu_p1_staves": len(strips),
        "beethoven_v1_staves": len(beeth_strips),
        "baselines_sixiangqu_p1": baselines,
        "bundle_zip": str(bundle_zip),
    }
    (bench_dir / "baseline_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"BUNDLE_READY: {bundle_zip} ({bundle_zip.stat().st_size / 1024:.1f} KB) sixiangqu_staves={len(strips)} beethoven_staves={len(beeth_strips)}")


if __name__ == "__main__":
    main()
