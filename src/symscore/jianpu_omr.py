"""Jianpu (numbered musical notation) image/PDF OMR using RapidOCR + OpenCV geometry."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pymupdf
from rapidocr import RapidOCR

from symscore.jianpu import jianpu_to_musicxml
from symscore.validator import validate_musicxml

_OCR_INSTANCE: RapidOCR | None = None
_OCR_LOCK = threading.RLock()


def _get_ocr() -> RapidOCR:
    global _OCR_INSTANCE
    with _OCR_LOCK:
        if _OCR_INSTANCE is None:
            _OCR_INSTANCE = RapidOCR()
        return _OCR_INSTANCE


def read_local_text(engine, image, *, detect: bool):
    """RapidOCR mutates its detector options on every call, even on failure."""
    with _OCR_LOCK:
        return engine(image, use_det=detect, use_cls=False, use_rec=True)


@dataclass
class _Glyph:
    kind: str  # "digit" | "bar" | "dash" | "acc"
    text: str
    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    @property
    def w(self) -> int:
        return max(1, self.x1 - self.x0)

    @property
    def h(self) -> int:
        return max(1, self.y1 - self.y0)


def _load_bgr_pages(input_path: Path, pages: list[int] | None = None) -> list[np.ndarray]:
    if input_path.suffix.lower() == ".pdf":
        doc = pymupdf.open(input_path)
        imgs: list[np.ndarray] = []
        try:
            if pages and any(not 1 <= number <= len(doc) for number in pages):
                raise ValueError(f"页码超出原稿范围（1–{len(doc)}）")
            indices = [p - 1 for p in pages] if pages else range(len(doc))
            for idx in indices:
                pg = doc[idx]
                scale = 2000.0 / max(pg.rect.width, 1.0)
                pix = pg.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
                imgs.append(cv2.cvtColor(arr, cv2.COLOR_RGB2BGR))
        finally:
            doc.close()
        return imgs
    from symscore.pdf_prep import scan_image_pages

    images = []
    for _, page in scan_image_pages(input_path, pages):
        bgr = cv2.cvtColor(np.asarray(page.convert("RGB")), cv2.COLOR_RGB2BGR)
        h, w = bgr.shape[:2]
        if w < 1400 or w > 2600:
            bgr = cv2.resize(bgr, (1800, max(1, round(h * 1800 / w))), interpolation=cv2.INTER_CUBIC)
        images.append(bgr)
    return images


def _deskew_bgr(bgr: np.ndarray) -> np.ndarray:
    """Correct small phone-photo tilt (±8 deg) via horizontal projection variance maximization."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    # Downsample for fast angle sweep
    h, w = gray.shape
    scale = min(1.0, 900.0 / max(w, 1))
    small = cv2.resize(gray, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    edges = cv2.adaptiveThreshold(small, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 12)

    best_angle = 0.0
    zero_score = float(np.var(edges.sum(axis=1).astype(np.float64)))
    best_score = zero_score
    center = (small.shape[1] / 2.0, small.shape[0] / 2.0)
    for angle in np.linspace(-7.0, 7.0, 29):
        if abs(angle) < 0.4:
            continue
        M = cv2.getRotationMatrix2D(center, float(angle), 1.0)
        rot = cv2.warpAffine(edges, M, (small.shape[1], small.shape[0]), borderValue=0)
        proj = rot.sum(axis=1).astype(np.float64)
        score = float(np.var(proj))
        if score > best_score:
            best_score = score
            best_angle = float(angle)

    # Only deskew when rotation gives a clear (>=12%) horizontal alignment gain over 0 deg
    if abs(best_angle) < 0.5 or best_score < zero_score * 1.12:
        return bgr
    full_center = (w / 2.0, h / 2.0)
    M_full = cv2.getRotationMatrix2D(full_center, best_angle, 1.0)
    return cv2.warpAffine(bgr, M_full, (w, h), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255))


def _binarize_adaptive(gray: np.ndarray) -> np.ndarray:
    """Adaptive local binarization resilient to uneven phone-camera lighting & shadows."""
    # Check if image already has uniform bright white background (clean render/scan)
    bg_p90 = float(np.percentile(gray, 90))
    bg_p10 = float(np.percentile(gray, 10))
    if bg_p90 > 245 and (bg_p90 - float(np.percentile(gray, 50))) < 12 and bg_p10 > 200:
        _, bin_img = cv2.threshold(gray, 190, 255, cv2.THRESH_BINARY_INV)
        return bin_img
    # Uneven lighting / shadow -> illumination normalization + adaptive threshold
    bg = cv2.GaussianBlur(gray, (51, 51), 0)
    norm = np.clip((gray.astype(np.float32) / np.maximum(bg.astype(np.float32), 1.0)) * 255.0, 0, 255).astype(np.uint8)
    bin_img = cv2.adaptiveThreshold(
        norm, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 15
    )
    return bin_img


def _extract_header_meta(ocr_items: list[tuple[list[list[float]], str, float]]) -> tuple[str, str]:
    key_label = "C"
    time_sig = "4/4"
    top_digits: list[tuple[float, float, str]] = []
    for box, txt, _ in ocr_items:
        norm = txt.replace("♯", "#").replace("♭", "b")
        m_key = re.search(r"1\s*=\s*(?:([#b])\s*([A-G])|([A-G])([#b])?)(?![A-Za-z])", norm)
        if m_key:
            if m_key.group(1) and m_key.group(2):
                key_label = m_key.group(2) + m_key.group(1)
            else:
                key_label = m_key.group(3) + (m_key.group(4) or "")
        else:
            m_low = re.search(r"1\s*=\s*([a-g])(?![A-Za-z])", norm)
            if m_low:
                key_label = m_low.group(1).upper()
        t = norm.replace(" ", "")
        m_ts = re.search(r"(\d+)/(\d+)", t)
        if m_ts:
            b, bt = int(m_ts.group(1)), int(m_ts.group(2))
            if b in (2, 3, 4, 6, 9, 12) and bt in (2, 4, 8):
                time_sig = f"{b}/{bt}"
        if t in ("2", "3", "4", "6", "8"):
            xs = [pt[0] for pt in box]
            ys = [pt[1] for pt in box]
            top_digits.append(((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0, t))
    # Stacked time signature fallback (e.g., '2' directly above '4' in header)
    if time_sig == "4/4" and len(top_digits) >= 2:
        top_digits.sort(key=lambda item: (item[1], item[0]))
        for i, (x1, y1, t1) in enumerate(top_digits):
            for x2, y2, t2 in top_digits[i + 1 :]:
                if abs(x1 - x2) < 25 and 12 < (y2 - y1) < 75 and t1 in ("2", "3", "4", "6") and t2 in ("4", "8"):
                    time_sig = f"{t1}/{t2}"
                    break
            if time_sig != "4/4":
                break
    return key_label, time_sig


def _count_underlines(bin_img: np.ndarray, x0: int, y1: int, x1: int, dh: int) -> tuple[int, int]:
    """Count horizontal underline beams directly below a digit; return (count, lowest_beam_y)."""
    h, w = bin_img.shape
    rx0 = max(0, x0 - 2)
    rx1 = min(w, x1 + 2)
    ry0 = min(h, y1 + max(2, int(dh * 0.08)))
    ry1 = min(h, y1 + max(10, int(dh * 0.85)))
    if ry1 <= ry0 or rx1 <= rx0:
        return 0, y1

    roi = bin_img[ry0:ry1, rx0:rx1]
    row_cov = (roi > 0).mean(axis=1)
    # Underline spans at least 55% of digit width
    hits = np.where(row_cov >= 0.55)[0]
    if len(hits) == 0:
        return 0, y1

    # Group contiguous dark rows into discrete horizontal lines
    bands: list[tuple[int, int]] = []
    start = int(hits[0])
    prev = start
    for r in hits[1:]:
        ri = int(r)
        if ri > prev + 1:
            bands.append((start, prev))
            start = ri
        prev = ri
    bands.append((start, prev))

    # Filter out thick accidental blobs (underlines are thin: <= 0.28 * dh)
    thin_bands = [(a, b) for a, b in bands if (b - a + 1) <= max(6, int(dh * 0.30))]
    if not thin_bands:
        return 0, y1
    lowest_y = ry0 + thin_bands[-1][1]
    return min(3, len(thin_bands)), lowest_y


def _count_dots_in_box(bin_img: np.ndarray, x0: int, y0: int, x1: int, y1: int, dh: int) -> int:
    """Count small circular dot blobs inside a bounding box."""
    h, w = bin_img.shape
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    if x1 <= x0 + 1 or y1 <= y0 + 1:
        return 0
    roi = bin_img[y0:y1, x0:x1]
    n_labels, _, stats, _ = cv2.connectedComponentsWithStats(roi, connectivity=8)
    min_area = max(3, int((dh * 0.06) ** 2))
    max_area = max(35, int((dh * 0.34) ** 2))
    count = 0
    for i in range(1, n_labels):
        cw = int(stats[i, cv2.CC_STAT_WIDTH])
        ch = int(stats[i, cv2.CC_STAT_HEIGHT])
        area = int(stats[i, cv2.CC_STAT_AREA])
        if min_area <= area <= max_area:
            aspect = max(cw, ch) / max(1, min(cw, ch))
            if aspect <= 2.1 and max(cw, ch) <= max(12, int(dh * 0.42)):
                count += 1
    return count


def _detect_row_glyphs(
    bin_img: np.ndarray,
    bgr: np.ndarray,
    y_top: int,
    y_bot: int,
    ocr_engine: RapidOCR,
    ocr_items: list[tuple[list[list[float]], str, float]],
) -> list[_Glyph]:
    """Combine vertical-stroke/dash geometry + RapidOCR digit recognition for one Jianpu music line."""
    # First map OCR single-digit or multi-digit boxes that fall inside [y_top, y_bot]
    row_h = max(1, y_bot - y_top)
    band = bin_img[y_top:y_bot, :]
    n_labels, _, stats, _ = cv2.connectedComponentsWithStats(band, connectivity=8)

    # Collect OCR digit predictions with x-centers
    ocr_digits: list[tuple[float, float, str]] = []
    for box, txt, _ in ocr_items:
        xs = [pt[0] for pt in box]
        ys = [pt[1] for pt in box]
        bx0, bx1, by0, by1 = min(xs), max(xs), min(ys), max(ys)
        bcy = (by0 + by1) / 2.0
        if not (y_top - row_h * 0.2 <= bcy <= y_bot + row_h * 0.2):
            continue
        cleaned = txt.strip()
        if not cleaned:
            continue
        # Distribute characters evenly if OCR merged adjacent digits
        chars = [c for c in cleaned if c in "01234567-#b|"]
        if not chars:
            continue
        step = (bx1 - bx0) / len(chars)
        for ci, ch in enumerate(chars):
            cx = bx0 + (ci + 0.5) * step
            ocr_digits.append((cx, bcy, ch))

    # Estimate median digit height from medium components
    cand_heights = []
    for i in range(1, n_labels):
        cw = int(stats[i, cv2.CC_STAT_WIDTH])
        ch = int(stats[i, cv2.CC_STAT_HEIGHT])
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area > 20 and 8 <= ch <= row_h * 0.85 and 0.35 <= (cw / max(ch, 1)) <= 1.2:
            cand_heights.append(ch)
    med_h = int(np.median(cand_heights)) if cand_heights else max(16, int(row_h * 0.35))

    glyphs: list[_Glyph] = []
    # 1. Detect barlines & dashes directly from connected components (super reliable geometrically)
    for i in range(1, n_labels):
        cx0 = int(stats[i, cv2.CC_STAT_LEFT])
        cy0 = int(stats[i, cv2.CC_STAT_TOP]) + y_top
        cw = int(stats[i, cv2.CC_STAT_WIDTH])
        ch = int(stats[i, cv2.CC_STAT_HEIGHT])
        cx1, cy1 = cx0 + cw, cy0 + ch
        if ch >= med_h * 1.15 and cw <= max(7, int(med_h * 0.32)):
            glyphs.append(_Glyph("bar", "|", cx0, cy0, cx1, cy1))
        elif cw >= med_h * 0.24 and ch <= max(8, int(med_h * 0.34)) and (cw / max(ch, 1)) >= 1.8:
            # Center-row horizontal stroke (not an underline below a digit!)
            mid_y = (cy0 + cy1) / 2.0
            row_mid = y_top + row_h * 0.50
            if abs(mid_y - row_mid) <= med_h * 0.65:
                glyphs.append(_Glyph("dash", "-", cx0, cy0, cx1, cy1))

    # 2. Match medium digit-sized components to OCR or run cropped OCR fallback
    for i in range(1, n_labels):
        cx0 = int(stats[i, cv2.CC_STAT_LEFT])
        cy0 = int(stats[i, cv2.CC_STAT_TOP]) + y_top
        cw = int(stats[i, cv2.CC_STAT_WIDTH])
        ch = int(stats[i, cv2.CC_STAT_HEIGHT])
        cx1, cy1 = cx0 + cw, cy0 + ch
        # Skip tiny bar-number labels near very top of row
        if cy1 < y_top + row_h * 0.26 and ch < med_h * 0.72:
            continue
        if not (med_h * 0.62 <= ch <= med_h * 1.38 and med_h * 0.16 <= cw <= med_h * 1.15):
            continue
        # Skip already classified barlines
        if ch >= med_h * 1.15 and cw <= max(7, int(med_h * 0.32)):
            continue
        ccx = (cx0 + cx1) / 2.0
        ccy = (cy0 + cy1) / 2.0

        # Find nearest OCR digit within half a digit width
        best_ch = None
        best_dist = med_h * 0.9
        for ox, oy, och in ocr_digits:
            if och in "01234567":
                d = ((ox - ccx) ** 2 + (oy - ccy) ** 2) ** 0.5
                if d < best_dist:
                    best_dist = d
                    best_ch = och

        if best_ch is None:
            # Direct recognition mode (bypass detector) on tight isolated digit crop
            pad = max(6, med_h // 5)
            crop = bgr[max(0, cy0 - pad) : min(bgr.shape[0], cy1 + pad), max(0, cx0 - pad) : min(bgr.shape[1], cx1 + pad)]
            if crop.size > 0:
                res = read_local_text(ocr_engine, crop, detect=False)
                if res and res.txts:
                    for t in res.txts:
                        digits = [c for c in str(t) if c in "01234567"]
                        if digits:
                            best_ch = digits[0]
                            break

        if best_ch is not None and best_ch in "01234567":
            glyphs.append(_Glyph("digit", best_ch, cx0, cy0, cx1, cy1))

    # Remove dashes that sit directly underneath a detected digit (those are underlines, not '-' beats!)
    digits_only = [g for g in glyphs if g.kind == "digit"]
    cleaned_glyphs: list[_Glyph] = []
    for g in glyphs:
        if g.kind == "dash":
            is_underline = any(
                (d.x0 - 6 <= g.cx <= d.x1 + 6) and (d.y1 - 2 <= g.y0 <= d.y1 + int(d.h * 0.95))
                for d in digits_only
            )
            if is_underline:
                continue
        cleaned_glyphs.append(g)

    # Check for prefix accidentals (# / b) in OCR near upper-left of digits
    for ox, oy, och in ocr_digits:
        if och in ("#", "b"):
            cleaned_glyphs.append(_Glyph("acc", och, int(ox - 4), int(oy - 6), int(ox + 4), int(oy + 6)))

    cleaned_glyphs.sort(key=lambda g: g.x0)
    return cleaned_glyphs


def run_jianpu_omr(
    input_path: Path | str,
    output_path: Path | str | None = None,
    *,
    pages: list[int] | None = None,
    part_name: str = "Violin I",
) -> dict:
    """Recognize a Jianpu image or PDF into Jianpu DSL + validated MusicXML 4.0."""
    inp = Path(input_path)
    bgr_pages = _load_bgr_pages(inp, pages=pages)
    ocr = _get_ocr()

    key_label = "C"
    time_sig = "4/4"
    all_bars: list[str] = []

    for p_idx, bgr in enumerate(bgr_pages):
        bgr = _deskew_bgr(bgr)
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        bin_img = _binarize_adaptive(gray)

        res = read_local_text(ocr, bgr, detect=True)
        ocr_items: list[tuple[list[list[float]], str, float]] = []
        if res and getattr(res, "boxes", None) is not None and getattr(res, "txts", None) is not None:
            scores = res.scores if res.scores is not None else [1.0] * len(res.txts)
            for box, txt, sc in zip(res.boxes, res.txts, scores):
                ocr_items.append((box.tolist() if hasattr(box, "tolist") else box, str(txt), float(sc)))

        if p_idx == 0:
            key_label, time_sig = _extract_header_meta(ocr_items)

        # Find music rows via tall vertical barlines (every Jianpu staff row has >= 2 aligned barlines!)
        n_labels, _, stats, _ = cv2.connectedComponentsWithStats(bin_img, connectivity=8)
        bar_y_spans: list[tuple[int, int]] = []
        for i in range(1, n_labels):
            cw = int(stats[i, cv2.CC_STAT_WIDTH])
            ch = int(stats[i, cv2.CC_STAT_HEIGHT])
            cy0 = int(stats[i, cv2.CC_STAT_TOP])
            if 22 <= ch <= 150 and cw <= 10 and (ch / max(cw, 1)) >= 3.5:
                bar_y_spans.append((cy0, cy0 + ch))

        # Cluster barlines by vertical center and keep rows with >= 2 aligned barlines
        bar_y_spans.sort(key=lambda s: s[0])
        row_clusters: list[list[tuple[int, int]]] = []
        for y0, y1 in bar_y_spans:
            cy = (y0 + y1) / 2.0
            if row_clusters:
                last_c = sum((a + b) / 2.0 for a, b in row_clusters[-1]) / len(row_clusters[-1])
                if abs(cy - last_c) < 55:
                    row_clusters[-1].append((y0, y1))
                    continue
            row_clusters.append([(y0, y1)])
        rows: list[tuple[int, int]] = [
            (min(a for a, _ in c), max(b for _, b in c)) for c in row_clusters if len(c) >= 2
        ]

        # Fallback row discovery from OCR digit boxes if barlines were broken/faded on phone photo
        if not rows and ocr_items:
            digit_spans = []
            for box, txt, _ in ocr_items:
                if sum(c in "01234567" for c in txt) >= 2 and "1=" not in txt and "/" not in txt:
                    ys = [pt[1] for pt in box]
                    digit_spans.append((int(min(ys)), int(max(ys))))
            digit_spans.sort(key=lambda s: s[0])
            for y0, y1 in digit_spans:
                cy = (y0 + y1) / 2.0
                if rows and abs(cy - (rows[-1][0] + rows[-1][1]) / 2.0) < 55:
                    rows[-1] = (min(rows[-1][0], y0), max(rows[-1][1], y1))
                else:
                    rows.append((y0, y1))

        # Expand each row slightly above/below to capture octave dots & underlines, then merge any overlapping bands
        h_img = bin_img.shape[0]
        expanded_rows: list[tuple[int, int]] = []
        for y0, y1 in rows:
            rh = max(24, y1 - y0)
            ny0, ny1 = max(0, y0 - int(rh * 0.7)), min(h_img, y1 + int(rh * 0.9))
            if expanded_rows and ny0 < expanded_rows[-1][1] - 10:
                expanded_rows[-1] = (min(expanded_rows[-1][0], ny0), max(expanded_rows[-1][1], ny1))
            else:
                expanded_rows.append((ny0, ny1))

        for ry0, ry1 in expanded_rows:
            glyphs = _detect_row_glyphs(bin_img, bgr, ry0, ry1, ocr, ocr_items)
            if not any(g.kind == "digit" for g in glyphs):
                continue

            current_bar: list[str] = []
            pending_acc = ""
            for g in glyphs:
                if g.kind == "bar":
                    if current_bar:
                        all_bars.append(" ".join(current_bar))
                        current_bar = []
                    pending_acc = ""
                elif g.kind == "acc":
                    pending_acc = g.text
                elif g.kind == "dash":
                    if current_bar:
                        current_bar.append("-")
                elif g.kind == "digit":
                    dh = g.h
                    under_cnt, low_y = _count_underlines(bin_img, g.x0, g.y1, g.x1, dh)
                    up_dots = _count_dots_in_box(
                        bin_img,
                        g.x0 - int(g.w * 0.25),
                        g.y0 - int(dh * 0.95),
                        g.x1 + int(g.w * 0.25),
                        g.y0 - 2,
                        dh,
                    )
                    down_dots = _count_dots_in_box(
                        bin_img,
                        g.x0 - int(g.w * 0.25),
                        low_y + 2,
                        g.x1 + int(g.w * 0.25),
                        low_y + int(dh * 0.95),
                        dh,
                    )
                    aug_dots = _count_dots_in_box(
                        bin_img,
                        g.x1 + 2,
                        g.y0 + int(dh * 0.15),
                        g.x1 + int(dh * 0.95),
                        g.y1 + int(dh * 0.15),
                        dh,
                    )
                    if g.text == "0":
                        tok = f"0{'_' * under_cnt}{'.' if aug_dots > 0 else ''}"
                    else:
                        oct_str = "'" * up_dots if up_dots > 0 else "," * down_dots
                        tok = f"{pending_acc}{g.text}{oct_str}{'_' * under_cnt}{'.' if aug_dots > 0 else ''}"
                    current_bar.append(tok)
                    pending_acc = ""
            if current_bar:
                all_bars.append(" ".join(current_bar))

    if not all_bars:
        raise RuntimeError("No Jianpu measures detected in input image/PDF.")

    lines = [f"# {inp.stem}", f"1={key_label} {time_sig}"]
    for i in range(0, len(all_bars), 4):
        lines.append("| " + " | ".join(all_bars[i : i + 4]) + " |")
    dsl = "\n".join(lines)

    xml_bytes = jianpu_to_musicxml(dsl, title=inp.stem, part_name=part_name, output_path=output_path)
    report = validate_musicxml(xml_bytes)

    return {
        "engine": "jianpu-ocr",
        "key_label": key_label,
        "time_sig": time_sig,
        "measure_count": len(all_bars),
        "jianpu_text": dsl,
        "musicxml": xml_bytes.decode("utf-8"),
        "musicxml_path": str(output_path) if output_path else None,
        "validation": report.to_dict(),
    }
