"""PDF score auditor and OMR image preprocessor (handles vector, 10k-px scans, blank/cover skip, system detection)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
import pymupdf
from PIL import Image, ImageFilter, ImageOps

PageKind = Literal["music", "blank", "cover_or_text"]


@dataclass(frozen=True)
class PageAudit:
    page_index: int  # 0-based
    kind: PageKind
    staff_line_score: float
    ink_ratio: float
    width_pt: float
    height_pt: float
    source_image_size: tuple[int, int] | None


@dataclass(frozen=True)
class PdfAudit:
    path: Path
    page_count: int
    pdf_type: Literal["vector", "scanned_image", "hybrid"]
    pages: list[PageAudit]

    @property
    def music_page_indices(self) -> list[int]:
        return [p.page_index for p in self.pages if p.kind == "music"]

    @property
    def skipped_page_indices(self) -> list[int]:
        return [p.page_index for p in self.pages if p.kind != "music"]

    def to_dict(self) -> dict:
        return {
            "path": str(self.path),
            "page_count": self.page_count,
            "pdf_type": self.pdf_type,
            "music_pages": [i + 1 for i in self.music_page_indices],
            "skipped_pages": [
                {"page": p.page_index + 1, "kind": p.kind}
                for p in self.pages
                if p.kind != "music"
            ],
        }


def _parallel_staff_lines(dark: np.ndarray) -> int:
    """Find long parallel strokes when a tilted scan defeats row projections."""
    import cv2

    width = dark.shape[1]
    if width < 80:
        return 0
    lines = cv2.HoughLinesP(
        dark.astype("uint8"),
        1,
        np.pi / 900,
        threshold=round(width * 0.20),
        minLineLength=width * 0.34,
        maxLineGap=width * 0.014,
    )
    if lines is None:
        return 0
    strokes = []
    for x, y, u, v in lines.reshape(-1, 4):
        if u - x < width * 0.32 or abs(v - y) > 0.065 * (u - x):
            continue
        slope = (v - y) / (u - x)
        strokes.append((slope, y + slope * (width / 2 - x)))
    if len(strokes) < 5:
        return 0
    tilt = np.median([s for s, _ in strokes])
    centers = []
    for y in sorted(y for s, y in strokes if abs(s - tilt) < 0.006):
        if not centers or y - centers[-1] > max(2, width * 0.002):
            centers.append(y)
    for i in range(len(centers) - 4):
        spaces = np.diff(centers[i : i + 5])
        gap = np.median(spaces)
        if width * 0.0035 <= gap <= width * 0.026 and np.max(abs(spaces - gap)) <= max(1.5, gap * 0.3):
            return len(centers)
    return 0


def _classify_grayscale_page(gray: np.ndarray) -> tuple[PageKind, float, float]:
    """Classify a rendered page image as music, blank, or cover_or_text via horizontal staff-line energy."""
    _, w = gray.shape
    dark = gray < 185
    ink_ratio = float(dark.mean())
    if ink_ratio < 0.0025:
        return "blank", 0.0, ink_ratio

    # Staff lines produce dense horizontal dark runs spanning over 35% of page width
    row_density = dark.mean(axis=1)

    # Count distinct horizontal bands (avoid counting a single thick border/box)
    long_run_rows = np.where(row_density > 0.35)[0]
    clusters = 0
    if len(long_run_rows) > 0:
        clusters = 1
        for i in range(1, len(long_run_rows)):
            if long_run_rows[i] - long_run_rows[i - 1] > 2:
                clusters += 1

    # Even 1 staff has 5 thin horizontal lines -> >= 5 distinct row clusters
    # Score normalized by expected minimum 5 lines
    score = float(clusters) / 5.0
    if clusters >= 5:
        return "music", round(score, 2), round(ink_ratio, 5)

    # Secondary check for slightly skewed scans: evaluate central 50% width strip
    c0, c1 = w // 4, (3 * w) // 4
    mid_density = dark[:, c0:c1].mean(axis=1)
    mid_rows = np.where(mid_density > 0.42)[0]
    mid_clusters = 0
    if len(mid_rows) > 0:
        mid_clusters = 1
        for i in range(1, len(mid_rows)):
            if mid_rows[i] - mid_rows[i - 1] > 2:
                mid_clusters += 1
    # Centered titles can also cross the shorter strip many times.
    # Require line geometry on sparse pages before accepting those peaks.
    if mid_clusters >= 8 and ink_ratio >= 0.03:
        return "music", round(mid_clusters / 5.0, 2), round(ink_ratio, 5)
    tilted = _parallel_staff_lines(dark)
    if tilted>=5:
        return "music", round(tilted/5.0,2), round(ink_ratio,5)

    return "cover_or_text", round(max(score, mid_clusters / 5.0), 2), round(ink_ratio, 5)


def audit_pdf(pdf_path: Path | str, *, max_pages: int | None = None) -> PdfAudit:
    """Inspect a score PDF for vector/scan mode and detect blank or title-only pages."""
    p = Path(pdf_path)
    doc = pymupdf.open(p)
    try:
        total = len(doc)
        limit = min(total, max_pages) if max_pages else total

        # Determine overall PDF type from first few pages
        vec_hits = 0
        img_hits = 0
        for idx in range(min(3, total)):
            pg = doc[idx]
            imgs = pg.get_images(full=True)
            draws = len(pg.get_drawings())
            if draws > 50 and not imgs:
                vec_hits += 1
            elif imgs and draws <= 50:
                img_hits += 1
        if vec_hits > 0 and img_hits == 0:
            pdf_type: Literal["vector", "scanned_image", "hybrid"] = "vector"
        elif img_hits > 0 and vec_hits == 0:
            pdf_type = "scanned_image"
        else:
            pdf_type = "hybrid"

        audits: list[PageAudit] = []
        for idx in range(limit):
            pg = doc[idx]
            imgs = pg.get_images(full=True)
            src_size = None
            if imgs:
                # get_images already provides width and height. Extracting
                # every scan would decompress multi-megapixel page payloads.
                scan = max(imgs, key=lambda entry: entry[2] * entry[3])
                src_size = (int(scan[2]), int(scan[3]))

            # Fast low-res render (~1000px wide) is plenty to detect staff lines accurately
            scale = 1000.0 / max(pg.rect.width, 1.0)
            pix = pg.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
            kind, score, ink = _classify_grayscale_page(arr)
            audits.append(
                PageAudit(
                    page_index=idx,
                    kind=kind,
                    staff_line_score=score,
                    ink_ratio=ink,
                    width_pt=round(float(pg.rect.width), 1),
                    height_pt=round(float(pg.rect.height), 1),
                    source_image_size=src_size,
                )
            )
    finally:
        doc.close()

    return PdfAudit(path=p, page_count=total, pdf_type=pdf_type, pages=audits)


def detect_individual_staves(
    image_path: Path | str, *, min_line_coverage: float | None = None
) -> list[dict[str, int]]:
    """Detect individual 5-line staves via horizontal morphological opening.
    Unlike broad ink-density bands, this cleanly separates tight handwritten staves
    even when beams, slurs, or pencil annotations bridge the vertical gap."""
    import cv2

    try:
        gray = np.asarray(Image.open(image_path).convert("L"), dtype=np.uint8)
    except Exception:
        return detect_staff_regions(image_path)
    h, w = gray.shape
    inv = (gray < 185).astype(np.uint8) * 255
    horiz_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, w // 28), 1))
    lines_img = cv2.morphologyEx(inv, cv2.MORPH_OPEN, horiz_kernel)
    row_cov = (lines_img > 0).mean(axis=1)

    def candidates(threshold: float) -> list[tuple[int, int]]:
        edges = np.flatnonzero(np.diff(np.r_[False, row_cov >= threshold, False]))
        ys = [(int(a) + int(b) - 1) // 2 for a, b in edges.reshape(-1, 2)]
        if len(ys) < 5:
            return []
        gaps = [g for g in np.diff(ys) if 4 <= g <= 45]
        split = max((float(np.median(gaps)) if gaps else 14.0) * 2.6, 36.0)
        groups = [[ys[0]]]
        for y in ys[1:]:
            if y - groups[-1][-1] > split:
                groups.append([y])
            else:
                groups[-1].append(y)
        return [(g[0], g[-1]) for g in groups if len(g) >= 4]

    # A slightly rotated photocopy can have as little as 8% of each
    # horizontal stroke on any one pixel row. Prefer the strongest complete
    # reading, keeping an explicit caller-supplied threshold authoritative.
    thresholds = (0.32, 0.21, 0.15, 0.12, 0.10, 0.08) if min_line_coverage is None else (min_line_coverage,)
    staves = max((candidates(t) for t in thresholds), key=len)
    # Blank preprinted paper after the final double bar is not music.
    # Only trim an empty suffix when earlier staves contain vertical strokes.
    if len(staves) >= 3:
        height = max(12, round(float(np.median([b-a for a, b in staves])) * 0.39))
        vertical = cv2.morphologyEx(inv, cv2.MORPH_OPEN, np.ones((height, 1), np.uint8))
        written = [i for i, (a, b) in enumerate(staves) if vertical[a:b + 1].any()]
        if len(written) >= 2:
            staves = staves[:written[-1] + 1]
    if not staves:
        return detect_staff_regions(image_path)

    # Compute midpoint vertical boundaries so ledger lines & articulations are preserved
    out: list[dict[str, int]] = []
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
        # Skip completely empty top header staff (e.g. blank pre-printed staff carrying only library stamp / tempo text below)
        if idx == 0 and len(staves) >= 6 and y1 < int(h * 0.25):
            # Measure non-staff-line ink strictly INSIDE the 5 staff lines [s0:s1] across left 72%
            band_inv = inv[s0 : s1 + 1, int(w * 0.04) : int(w * 0.72)].astype(np.int16)
            band_lin = lines_img[s0 : s1 + 1, int(w * 0.04) : int(w * 0.72)].astype(np.int16)
            non_line = np.clip(band_inv - band_lin, 0, 255)
            if (non_line > 0).mean() < 0.025:
                continue
        out.append({"y0": int(y0), "y1": int(y1), "x0": 0, "x1": int(w)})
    return out


def detect_staff_regions(image_path: Path | str) -> list[dict[str, int]]:
    """Detect vertical bounding boxes of staff/system bands on a page image (for UI scan alignment)."""
    img = Image.open(image_path).convert("L")
    arr = np.asarray(img, dtype=np.uint8)
    h, w = arr.shape
    dark = arr < 180
    # Horizontal ink density across inner 80% width
    row_ink = dark[:, int(w * 0.1) : int(w * 0.9)].mean(axis=1)
    active = row_ink > 0.04

    # Merge nearby rows into staff/system bands with padding
    regions: list[dict[str, int]] = []
    gap_tol = max(12, int(h * 0.012))
    in_band = False
    start = 0
    gap = 0
    for y in range(h):
        if active[y]:
            if not in_band:
                start = y
                in_band = True
            gap = 0
        elif in_band:
            gap += 1
            if gap > gap_tol:
                end = y - gap
                if end - start >= max(24, int(h * 0.015)):
                    # Check that band actually has horizontal staff lines (skip title text)
                    band_peak = float(row_ink[start : end + 1].max())
                    if band_peak >= 0.30:
                        pad = int(h * 0.012)
                        regions.append(
                            {
                                "y0": max(0, start - pad),
                                "y1": min(h, end + pad),
                                "x0": 0,
                                "x1": w,
                            }
                        )
                in_band = False
    if in_band:
        end = h - 1
        if end - start >= max(24, int(h * 0.015)) and float(row_ink[start : end + 1].max()) >= 0.30:
            regions.append({"y0": max(0, start - 10), "y1": h, "x0": 0, "x1": w})
    return regions


def _mask_unused_header_staff(gray: np.ndarray) -> np.ndarray:
    """Blank out an empty pre-printed top manuscript staff (e.g. blank staff carrying only a library stamp)."""
    h, w = gray.shape
    # Inspect top 24% of page only
    top_limit = int(h * 0.24)
    dark = gray[:top_limit, :] < 185
    row_cov = dark[:, int(w * 0.08) : int(w * 0.92)].mean(axis=1)
    staff_rows = np.where(row_cov > 0.30)[0]
    if len(staff_rows) < 5:
        return gray

    # Group first contiguous 5-line staff cluster (inter-line spacing is ~0.008*h; inter-staff gap is >0.03*h)
    s0 = int(staff_rows[0])
    s1 = s0
    max_line_gap = max(24, int(h * 0.011))
    for r in staff_rows[1:]:
        ri = int(r)
        if ri - s1 <= max_line_gap:
            s1 = ri
        else:
            break
    sh = s1 - s0
    if sh < 20 or sh > int(h * 0.06):
        return gray

    # Check if the left 60% of this top staff has NO clef/notes (only the 5 thin horizontal lines!)
    left_band = dark[s0 : s1 + 1, int(w * 0.04) : int(w * 0.62)]
    row_c = left_band.mean(axis=1)
    non_line_rows = left_band[row_c < 0.30]
    if non_line_rows.size > 0 and float(non_line_rows.mean()) < 0.015:
        out = gray.copy()
        pad = max(14, sh // 4)
        out[max(0, s0 - pad) : min(h, s1 + pad), :] = 255
        return out
    return gray


def parse_pages(spec: str | None) -> list[int] | None:
    if not spec or not spec.strip():
        return None
    normalized = (
        spec.replace("–", "-")
        .replace("—", "-")
        .replace("~", "-")
        .replace("，", ",")
        .replace("、", ",")
    )
    out: list[int] = []
    for chunk in normalized.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            if "-" in chunk:
                a_s, b_s = chunk.split("-", 1)
                a, b = int(a_s.strip()), int(b_s.strip())
                if a <= 0 or b <= 0:
                    raise ValueError("Page numbers must be positive")
                if a > b:
                    a, b = b, a
                if b - a + len(out) >= 10000:
                    raise ValueError("Page range too large")
                out.extend(range(a, b + 1))
            else:
                p = int(chunk)
                if p <= 0:
                    raise ValueError("Page numbers must be positive")
                out.append(p)
        except ValueError as exc:
            raise ValueError(f"页码范围格式无效：'{spec}'（示例：1 或 1-3 或 1,3,5，留空=全部页）") from exc
    if not out or len(out) > 10000:
        raise ValueError("请输入有效页码（最多 10000 页）")
    return sorted(set(out))


def scan_image_pages(
    source: Path, pages: list[int] | None = None, *, max_pages: int | None = None,
) -> Iterator[tuple[int, Image.Image]]:
    """Read selected scanner pages in order, flattening transparency onto white paper."""
    with Image.open(source) as original:
        # Animated web images are single pictures. A TIFF can be a book.
        count = original.n_frames if original.format == "TIFF" else 1
        if pages and any(not 1 <= number <= count for number in pages):
            if count == 1:
                raise ValueError("单张图片只有第 1 页，请核对页码")
            raise ValueError(f"页码超出原稿范围（1–{count}）")
        selected = pages or range(1, count + 1)
        for number in selected[:max_pages]:
            original.seek(number - 1)
            oriented = ImageOps.exif_transpose(original)
            if "A" in oriented.getbands() or "transparency" in oriented.info:
                rgba = oriented.convert("RGBA")
                paper = Image.new("RGB", rgba.size, "white")
                paper.paste(rgba, mask=rgba.getchannel("A"))
                yield number, paper
            else:
                yield number, oriented


def prepare_omr_pages(
    input_path: Path | str,
    output_dir: Path | str,
    *,
    pages: list[int] | None = None,  # 1-based page numbers
    target_width: int = 2480,
    clean_pencil_noise: bool = False,
    skip_non_music: bool = True,
    max_pages: int | None = None,
) -> dict:
    """Render PDF or normalize image into OMR-ready 300-DPI-equivalent PNGs."""
    inp = Path(input_path)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    rendered: list[dict] = []
    skipped: list[dict] = []

    if inp.suffix.lower() == ".pdf":
        doc = pymupdf.open(inp)
        try:
            if pages and any(not 1 <= page <= len(doc) for page in pages):
                raise ValueError(f"页码超出原稿范围（1–{len(doc)}）")
            indices = (
                [p - 1 for p in pages if 1 <= p <= len(doc)]
                if pages
                else list(range(len(doc)))
            )
            for idx in indices[:max_pages]:
                pg = doc[idx]
                scale = float(target_width) / max(pg.rect.width, 1.0)
                pix = pg.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
                arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()

                if skip_non_music:
                    # Quick downsample check
                    kind, score, _ = _classify_grayscale_page(arr[::2, ::2])
                    if kind != "music":
                        skipped.append({"page": idx + 1, "kind": kind, "staff_score": score})
                        continue

                img = Image.fromarray(arr, mode="L")
                # Check if underlying raster scan is low-resolution (<1800px wide) and gently sharpen upscaled lines
                src_imgs = pg.get_images(full=True)
                if src_imgs and max(src_imgs, key=lambda entry: entry[2] * entry[3])[2] < 1800:
                    img = ImageOps.autocontrast(img, cutoff=0.5)
                    img = img.filter(ImageFilter.UnsharpMask(radius=1.4, percent=140, threshold=3))
                if clean_pencil_noise:
                    # Lift light gray pencil marks/paper grain while preserving crisp black print
                    img = ImageOps.autocontrast(img, cutoff=1)
                    cleaned = np.asarray(img, dtype=np.uint8)
                    cleaned = np.where(cleaned > 195, 255, cleaned).astype(np.uint8)
                    cleaned = _mask_unused_header_staff(cleaned)
                    img = Image.fromarray(cleaned, mode="L")

                png_path = out / f"page_{idx + 1:03d}.png"
                img.save(png_path, dpi=(300, 300))
                regions = detect_staff_regions(png_path)
                rendered.append(
                    {
                        "page": idx + 1,
                        "image_path": str(png_path),
                        "width": img.width,
                        "height": img.height,
                        "staff_regions": regions,
                    }
                )
        finally:
            doc.close()
    else:
        for number, page in scan_image_pages(inp, pages, max_pages=max_pages):
            img = page.convert("L")
            # The staff and ledger detectors use the same coordinate grid for
            # camera shots and PDF pages. Near misses still change staff spacing.
            if img.width != target_width:
                new_h = max(1,round(img.height * (target_width / img.width)))
                img = img.resize((target_width, new_h), Image.Resampling.LANCZOS)
            if clean_pencil_noise:
                img = ImageOps.autocontrast(img, cutoff=1)
                cleaned = np.asarray(img, dtype=np.uint8)
                cleaned = np.where(cleaned > 195, 255, cleaned).astype(np.uint8)
                img = Image.fromarray(cleaned, mode="L")
            png_path = out / f"page_{number:03d}.png"
            img.save(png_path, dpi=(300, 300))
            regions = detect_staff_regions(png_path)
            rendered.append(
                {
                    "page": number,
                    "image_path": str(png_path),
                    "width": img.width,
                    "height": img.height,
                    "staff_regions": regions,
                }
            )

    return {"rendered_pages": rendered, "skipped_pages": skipped}


def extract_pdf_part_names(pdf_path: Path | str, page_index: int = 0) -> list[str]:
    """Extract ordered instrument names from left-margin text of a vector/hybrid PDF page."""
    from symscore.theory import load_theory

    p = Path(pdf_path)
    if p.suffix.lower() != ".pdf":
        return []
    theory = load_theory()
    doc = pymupdf.open(p)
    try:
        if page_index >= len(doc):
            return []
        pg = doc[page_index]
        left_cutoff = pg.rect.width * 0.25
        hits: list[tuple[float, str]] = []
        blocks = pg.get_text("dict").get("blocks", [])
        for blk in blocks:
            for line in blk.get("lines", []):
                x0, y0, x1, y1 = line["bbox"]
                if x0 > left_cutoff:
                    continue
                txt = "".join(sp.get("text", "") for sp in line.get("spans", [])).strip()
                if not txt:
                    continue
                inst = theory.resolve_instrument(txt)
                if inst is not None:
                    hits.append((y0, inst.name_en))
        hits.sort(key=lambda item: item[0])
        # Keep only the first system's instrument block (stop once a name repeats)
        ordered: list[str] = []
        seen: set[str] = set()
        for _, name in hits:
            if name in seen:
                break
            seen.add(name)
            ordered.append(name)
        return ordered
    finally:
        doc.close()


def split_pdf_by_ranges(
    pdf_path: Path | str,
    ranges: list[tuple[str, int, int]],
    output_dir: Path | str,
) -> list[dict]:
    """Split a combined multi-part PDF (e.g. Britten 58-page book) into per-instrument PDFs.

    `ranges` is a list of `(part_label, start_page_1based, end_page_1based)`.
    """
    inp = Path(pdf_path)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    src = pymupdf.open(inp)
    outputs: list[dict] = []
    try:
        total = len(src)
        if any(not 1 <= start <= end <= total for _, start, end in ranges):
            raise ValueError(f"分谱页码必须满足 1 ≤ 起页 ≤ 末页 ≤ {total}")
        for label, p_start, p_end in ranges:
            a, b = p_start - 1, p_end - 1
            safe = "".join(c if c.isalnum() or c in " _-." else "_" for c in label).strip() or f"part_{p_start}_{p_end}"
            dest = out / f"{safe}.pdf"
            suffix = 2
            while dest.exists():
                dest = out / f"{safe}_{suffix}.pdf"
                suffix += 1
            with pymupdf.open() as new_doc:
                new_doc.insert_pdf(src, from_page=a, to_page=b)
                new_doc.save(dest)
            outputs.append(
                {
                    "label": label,
                    "filename": dest.name,
                    "path": str(dest),
                    "pages": f"{a + 1}-{b + 1}",
                    "page_count": b - a + 1,
                }
            )
    finally:
        src.close()
    return outputs


def crop_scan_region(
    image_path: Path | str,
    bbox: tuple[int, int, int, int],
    output_path: Path | str,
) -> Path:
    """Crop (x0, y0, x1, y1) from a rendered scan page for unknown-symbol capture."""
    img = Image.open(image_path)
    x0, y0, x1, y1 = bbox
    x0 = max(0, min(x0, img.width - 1))
    y0 = max(0, min(y0, img.height - 1))
    x1 = max(x0 + 1, min(x1, img.width))
    y1 = max(y0 + 1, min(y1, img.height))
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.crop((x0, y0, x1, y1)).save(out)
    return out
