"""Post-OMR scan OCR enrichment: recover Rehearsal Marks (A-Z / Ц.), Tempo, Dynamics & DE/FR/IT/RU markings."""

from __future__ import annotations

import re
from pathlib import Path

import cv2
import numpy as np
from lxml import etree
from rapidocr import RapidOCR

from symscore.jianpu_omr import _get_ocr as _shared_get_ocr, read_local_text
from symscore.ops import serialize_musicxml
from symscore.theory import load_theory
from symscore.validator import parse_musicxml

_TEMPO_WORDS = (
    "allegro",
    "adagio",
    "andante",
    "presto",
    "largo",
    "larghetto",
    "moderato",
    "vivace",
    "lento",
    "maestoso",
    "scherzo",
    "menuetto",
    "a tempo",
    "tempo i",
    "cresc.",
    "dim.",
    "più mosso",
    "meno mosso",
    "rit.",
    "ritard",
    "rall.",
    "accel.",
    "accelerando",
    "molto",
    "cantabile",
    "espress",
)

_DYNAMIC_TOKENS = {"ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "sf", "sfz", "fp", "sffz", "rfz"}


def _get_ocr() -> RapidOCR:
    return _shared_get_ocr()


def _detect_boxed_rehearsal_marks(
    gray: np.ndarray, bgr: np.ndarray, ocr: RapidOCR
) -> list[tuple[int, int, int, int, str]]:
    """Detect square/rectangular rehearsal mark boxes (e.g. [A]..[I], [1]..[20]) via contours + direct OCR."""
    _, w = gray.shape
    _, inv = cv2.threshold(gray, 185, 255, cv2.THRESH_BINARY_INV)
    contours, _ = cv2.findContours(inv, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    hits: list[tuple[int, int, int, int, str]] = []
    min_sz = max(24, int(w * 0.015))
    max_sz = max(95, int(w * 0.055))

    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        if not (min_sz <= cw <= max_sz and min_sz <= ch <= max_sz):
            continue
        aspect = cw / max(ch, 1)
        if not (0.62 <= aspect <= 1.55):
            continue
        # Verify hollow rectangular border (box perimeter mostly dark, interior mostly light)
        roi = inv[y : y + ch, x : x + cw]
        border_w = max(2, min(cw, ch) // 9)
        top_b = roi[:border_w, :].mean() / 255.0
        bot_b = roi[-border_w:, :].mean() / 255.0
        lft_b = roi[:, :border_w].mean() / 255.0
        rgt_b = roi[:, -border_w:].mean() / 255.0
        if min(top_b, bot_b, lft_b, rgt_b) < 0.35:
            continue
        # Crop slightly inside border and run direct OCR recognition
        ins = max(3, border_w + 2)
        inner = bgr[y + ins : y + ch - ins, x + ins : x + cw - ins]
        if inner.size == 0 or inner.shape[0] < 8 or inner.shape[1] < 8:
            continue
        padded = cv2.copyMakeBorder(inner, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        r = read_local_text(ocr, padded, detect=False)
        if r and getattr(r, "txts", None):
            cand = str(r.txts[0]).strip().upper()
            if re.fullmatch(r"[A-Z]|[1-9]\d?", cand):
                hits.append((x, y, x + cw, y + ch, cand))
    return hits


def _is_boxed_region(gray: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> bool:
    """Check if a short text box (like A..Z) is surrounded by a rehearsal square/rectangle."""
    h, w = gray.shape
    pad = max(12, int((y1 - y0) * 0.65))
    rx0, ry0 = max(0, x0 - pad), max(0, y0 - pad)
    rx1, ry1 = min(w, x1 + pad), min(h, y1 + pad)
    roi = gray[ry0:ry1, rx0:rx1]
    if roi.size == 0:
        return False
    dark = roi < 185
    # Check top, bottom, left, right border strips for box edges
    th = max(3, pad // 2)
    top_edge = dark[:th, :].mean(axis=1).max() > 0.45 if dark[:th, :].size else False
    bot_edge = dark[-th:, :].mean(axis=1).max() > 0.45 if dark[-th:, :].size else False
    left_edge = dark[:, :th].mean(axis=0).max() > 0.45 if dark[:, :th].size else False
    right_edge = dark[:, -th:].mean(axis=0).max() > 0.45 if dark[:, -th:].size else False
    return sum((top_edge, bot_edge, left_edge, right_edge)) >= 3


def _estimate_page_measure_layout(
    part: etree._Element,
    num_systems: int,
    start_measure_idx: int,
    page_measure_count: int,
) -> list[tuple[int, int]]:
    """Map each detected staff system index to a (start_bar_idx, end_bar_idx) slice."""
    if num_systems <= 0 or page_measure_count <= 0:
        return []
    measures = part.findall("./measure")[start_measure_idx : start_measure_idx + page_measure_count]
    # Check if MusicXML already records explicit <print new-system="yes"/> breaks!
    breaks = [0]
    for i, m in enumerate(measures):
        if i > 0:
            pr = m.find("./print")
            if pr is not None and pr.get("new-system") == "yes":
                breaks.append(i)
    if len(breaks) == num_systems:
        breaks.append(len(measures))
        return [
            (start_measure_idx + breaks[k], start_measure_idx + breaks[k + 1]) for k in range(num_systems)
        ]

    # Fallback: proportional split across detected systems
    ranges: list[tuple[int, int]] = []
    for s in range(num_systems):
        a = start_measure_idx + round(s * page_measure_count / num_systems)
        b = start_measure_idx + round((s + 1) * page_measure_count / num_systems)
        ranges.append((a, max(a + 1, b)))
    return ranges


def _ruled_staves(gray):
    """Find actual staff edges independently of merged ink-density bands."""
    ink = cv2.morphologyEx(
        (gray < 185).astype(np.uint8), cv2.MORPH_OPEN, np.ones((1, max(40, gray.shape[1] // 28)), np.uint8)
    )
    edges = np.flatnonzero(np.diff(np.r_[False, ink.mean(axis=1) > 0.35, False])).reshape(-1, 2)
    regions = []
    i = 0
    while i + 5 <= len(edges):
        lines = edges[i : i + 5]
        gaps = np.diff(lines.mean(axis=1))
        space = np.median(gaps)
        if 3 <= space <= gray.shape[1] * 0.04 and max(abs(gaps - space)) <= max(1.5, space * 0.12):
            regions.append({"y0": int(lines[0, 0]), "y1": int(lines[-1, 1])})
            i += 5
        else:
            i += 1
    return regions


def _printed_dynamics(gray, regions):
    """Read isolated italic forte/piano glyphs often skipped by text detection.
    Require the hooked terminals and crossbar of f, or the descending
    stem and closed counter of p. Reject touching notes and nearby words.
    """
    space = np.median([r["y1"] - r["y0"] for r in regions]) / 4
    if space < 8:
        return
    _, labels, stats, _ = cv2.connectedComponentsWithStats((gray < 165).astype("uint8"))
    for i, (x, y, w, h, area) in enumerate(stats[1:], 1):
        if (
            1.4 * space <= h <= 2.1 * space
            and 0.82 <= w / h <= 1.10
            and 0.30 <= area / (w * h) <= 0.48
            and any(0.32 * space < y - r["y1"] < 5 * space for r in regions)
        ):
            tile = cv2.resize(
                (labels[y : y + h, x : x + w] == i).astype("float32"),
                (15, 16),
                interpolation=cv2.INTER_AREA,
            )
            if (
                tile[2:8, 12:14].mean() > 0.53
                and tile[2:8, 9:11].mean() < 0.2
                and tile[8:11, 6:11].mean(1).max() > 0.75
                and tile[1:3, 7:13].mean(1).max() > 0.74
                and tile[11:15, 3:5].mean() > 0.65
                and tile[15, :7].mean() > 0.55
                and tile[12:15, 8:].mean() < 0.05
                and tile[3:7, 6:8].mean() > 0.70
            ):
                neighbors = stats[
                    (stats[:, 0] + stats[:, 2] > x - w * 0.45)
                    & (stats[:, 0] < x + w * 1.5)
                    & (stats[:, 1] > y - h * 0.32)
                    & (stats[:, 1] < y + 0.6 * h)
                    & (stats[:, 4] > 0.05 * h * h)
                ]
                if len(neighbors) == 1:
                    yield "p", x, y, w, h
                elif len(neighbors) == 2 and any(
                    -0.85 < (a - x) / w < -0.52
                    and abs(b - y) <= 0.12 * h
                    and 0.73 < c / w < 1.0
                    and 0.48 < height / h < 0.68
                    for a, b, c, height, _ in neighbors
                ):
                    yield "mp", x, y, w, h
        if (
            not 1.9 * space <= h <= 3.0 * space
            or not 0.62 <= w / h <= 0.90
            or not 0.185 <= area / (w * h) <= 0.38
        ):
            continue
        if not any(0.3 * space < y - r["y1"] < 5.5 * space for r in regions):
            continue
        tile = cv2.resize(
            (labels[y : y + h, x : x + w] == i).astype("float32"), (17, 22), interpolation=cv2.INTER_AREA
        )
        if not (
            tile[1:4, 14:].mean() > 0.38
            and tile[18:21, :3].mean() > 0.38
            and tile[9:12, 7:10].mean() > 0.60
            and tile[5:9, 5:14].mean(1).max() > 0.72
            and tile[9:15, :5].mean() < 0.07
            and tile[9:15, 12:].mean() < 0.07
            and tile[4:6, 7:12].mean() > 0.35
            and tile[15:17, 5:9].mean() > 0.4
        ):
            continue
        around = stats[
            (stats[:, 0] + stats[:, 2] > x - h * 0.13)
            & (stats[:, 0] < x + w + h * 0.15)
            & (stats[:, 1] > y - h * 0.28)
            & (stats[:, 1] < y + 0.6 * h)
            & (stats[:, 4] > 0.05 * h * h)
        ]
        pre = [
            (a, b, c, d)
            for a, b, c, d, n in around
            if -0.9 < (a - x) / h < -0.1
            and 0.32 < d / h < 0.55
            and 0.48 < c / h < 0.8
            and 0.2 < (b - y) / h < 0.4
        ]
        if len(around) != 1 + len(pre):
            continue
        yield ("mf" if pre else "f"), x, y, w, h


def _system_bar_ends(gray, group, measures):
    """Prefer barlines that span the system. A note stem cannot span all parts."""
    if len(group) > 1:
        start, stop = group[0]["y0"], group[-1]["y1"]
        space = (group[0]["y1"] - start) / 4
        columns = (gray[start:stop] < 185).mean(axis=0) > 0.85
        runs = np.flatnonzero(np.diff(np.r_[False, columns, False])).reshape(-1, 2)
        bars = []
        for x0, x1 in runs:
            if not bars or x0 - bars[-1][-1] > space * 1.2:
                bars.append([x0, x1])
            else:
                bars[-1][-1] = x1
        if bars and bars[-1][1] > gray.shape[1] * 0.75:
            # Remove only a verified system-left rule, then an optional opening repeat.
            left = np.flatnonzero((gray[start : start + 3] < 185).any(axis=0))
            if len(left) and abs(bars[0][0] - left[0]) < space * 2 and len(bars) > len(measures):
                bars = bars[1:]
            if (
                len(bars) == len(measures) + 1
                and measures[0].find("barline[@location='left']/repeat[@direction='forward']") is not None
            ):
                bars = bars[1:]
            if len(bars) == len(measures):
                return [((x0 + x1 - 1) / 2, i) for i, (x0, x1) in enumerate(bars, 1)]
    return _printed_bar_ends(gray, group[0], measures)


def _printed_bar_ends(gray: np.ndarray, staff: dict, measures: list) -> list[tuple[float, int]]:
    """Map vertical barlines to the next bar index only when the counts reconcile."""

    def runs(mask):
        changes = np.flatnonzero(np.diff(np.r_[False, mask, False]))
        return changes.reshape(-1, 2)

    top = max(0, staff["y0"])
    bottom = min(gray.shape[0], staff["y1"])
    band = gray[top:bottom]
    if not measures or band.size == 0:
        return []
    dark = band < 160
    rows = runs(dark.mean(axis=1) > 0.42)
    if len(rows) != 5:
        return []
    y0, y1 = rows[0, 0], rows[-1, 1]
    space = (y1 - y0) / 4
    if space < 3:
        return []
    bars = []
    for start, end in runs(dark[y0:y1].mean(axis=0) > 0.96):
        # Stems are thinner than barlines and frequently cross a staff boundary.
        ink = 1.0 - band[y0:y1, max(0, start - 2) : end + 2] / 255.0
        if ink.sum(axis=1).min() < space * 0.135:
            continue
        center = (start + end - 1) / 2
        if not bars or center - bars[-1] > space:
            bars.append(center)
    if not bars or bars[-1] < gray.shape[1] * 0.75:
        return []
    if len(bars) == len(measures):
        return list(zip(bars, range(1, len(measures) + 1)))
    # A printed multirest can represent several MusicXML whole-rest bars.
    logical = []
    previous_rest = False
    for i, m in enumerate(measures):
        notes = m.findall("note")
        full_rest = len(notes) == 1 and notes[0].find("rest") is not None
        if not full_rest or not previous_rest:
            logical.append(i)
        previous_rest = full_rest
    if len(logical) == len(bars):
        return list(zip(bars, logical[1:] + [len(measures)]))
    return []


def _insert_direction(m, direction, staff=None):
    # Preserve leading page/layout and key, clef and meter instructions.
    if staff is not None:
        etree.SubElement(direction, "staff").text = str(staff)
    position = 0
    for child in m:
        if child.tag not in {"print", "attributes", "barline", "direction"} or (
            child.tag == "barline" and child.get("location", "right") != "left"
        ):
            break
        position += 1
    m.insert(position, direction)


def _staff_layout(parts, bar_cursor, page_count):
    layout = []
    for part in parts:
        bars = part.findall("measure")
        if len(bars) < bar_cursor + page_count:
            return []
        try:
            counts = [int((n.text or "").strip()) for m in bars[: bar_cursor + 1] for n in m.findall("attributes/staves")]
            count = counts[-1] if counts else 1
            if not 1 <= count <= 128:
                return []
            if any(
                int((n.text or "").strip()) != count
                for m in bars[bar_cursor + 1 : bar_cursor + page_count]
                for n in m.findall("attributes/staves")
            ):
                return []
        except ValueError:
            return []
        layout.extend((bars, number if count > 1 else None) for number in range(1, count + 1))
    return layout


def _tempo_expression(txt):
    # Word prefixes are intentional only for abbreviated tempo families.
    return any(
        re.search(
            r"(?<!\w)" + re.escape(kw) + (r"\w*" if kw in ("espress", "ritard") else "") + r"(?!\w)", txt
        )
        for kw in _TEMPO_WORDS
    )


def _metronome_reading(txt):
    match = re.fullmatch(r"(.*?)\s*=\s*(\d{2,3})\s*", txt)
    if not match:
        return None
    label = match.group(1).strip()
    bpm = int(match.group(2))
    if not 20 <= bpm <= 400:
        return None
    symbol = re.search(r"(♩|♪|𝅗𝅥|𝅘𝅥|𝅘𝅥𝅮|𝅘𝅥𝅯|J|√)\s*([.·𝅭]?)$", label)
    unit = "quarter"
    dotted = False
    if symbol:
        label = label[: symbol.start()].strip()
        unit = {"♪": "eighth", "𝅘𝅥𝅮": "eighth", "𝅗𝅥": "half", "𝅘𝅥𝅯": "16th"}.get(symbol.group(1), "quarter")
        dotted = bool(symbol.group(2))
    if label and not _tempo_expression(label.lower()):
        return None
    return label, unit, dotted, bpm


def _put_metronome(measure, reading, injections):
    if (
        not reading
        or measure.find(".//metronome") is not None
        or measure.find(".//sound[@tempo]") is not None
    ):
        return
    label, unit, dotted, bpm = reading
    d = etree.Element("direction", placement="above")
    if label and not any(
        (w.text or "").strip().casefold() == label.casefold()
        for w in measure.findall(".//direction-type/words")
    ):
        etree.SubElement(etree.SubElement(d, "direction-type"), "words").text = label
    met = etree.SubElement(etree.SubElement(d, "direction-type"), "metronome")
    etree.SubElement(met, "beat-unit").text = unit
    if dotted:
        etree.SubElement(met, "beat-unit-dot")
    etree.SubElement(met, "per-minute").text = str(bpm)
    tempo = bpm * {"half": 2, "quarter": 1, "eighth": 0.5, "16th": 0.25}[unit] * (1.5 if dotted else 1)
    etree.SubElement(d, "sound", tempo=f"{tempo:g}")
    _insert_direction(measure, d)
    injections.append(f"Bar {measure.get('number', '?')}: tempo = {tempo:g}")


def enrich_musicxml_from_scan_ocr(
    source: Path | str | bytes,
    rendered_pages: list[dict],
    *,
    per_page_measure_counts: list[int] | None = None,
) -> tuple[bytes, list[str]]:
    """Run fast local RapidOCR on prepared scan pages to inject missed Rehearsal Marks, Tempo & DE/FR/IT/RU markings."""
    root = parse_musicxml(source)
    parts = root.findall("./part")
    if not parts or not rendered_pages:
        return serialize_musicxml(root), []

    theory = load_theory()
    ocr = _get_ocr()
    top_part = parts[0]
    all_measures = top_part.findall("./measure")
    total_bars = len(all_measures)
    if total_bars == 0:
        return serialize_musicxml(root), []

    if per_page_measure_counts is not None and (
        len(per_page_measure_counts) != len(rendered_pages)
        or any(n < 0 for n in per_page_measure_counts)
        or sum(per_page_measure_counts) != total_bars
    ):
        raise ValueError("扫描页与乐谱小节数不一致，无法定位文字")
    # Determine how many measures belong to each page
    if per_page_measure_counts and len(per_page_measure_counts) == len(rendered_pages):
        page_counts = per_page_measure_counts
    else:
        base = total_bars // len(rendered_pages)
        rem = total_bars % len(rendered_pages)
        page_counts = [base + (1 if i < rem else 0) for i in range(len(rendered_pages))]

    injections: list[str] = []
    seen_rehearsals: set[str] = {(r.text or "").strip() for r in top_part.findall(".//rehearsal") if r.text}
    bar_cursor = 0

    for p_idx, rp in enumerate(rendered_pages):
        img_p = Path(rp["image_path"])
        p_bars = page_counts[p_idx]
        if not img_p.is_file() or p_bars <= 0:
            bar_cursor += p_bars
            continue

        data = np.fromfile(str(img_p), dtype=np.uint8)
        bgr = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if bgr is None:
            bar_cursor += p_bars
            continue
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape
        regions: list[dict[str, int]] = rp.get("staff_regions") or []
        layout = _staff_layout(parts, bar_cursor, p_bars)
        ruled = _ruled_staves(gray)
        if ruled and layout and len(ruled) % len(layout) == 0 and len(ruled) >= len(regions):
            regions = ruled
        # An incomplete staff group may contain hidden or condensed parts.
        # Never assign those instructions to an unrelated instrument.
        if not layout or not regions or len(regions) % len(layout) or len(regions) // len(layout) > p_bars:
            bar_cursor += p_bars
            continue
        groups = [regions[i : i + len(layout)] for i in range(0, len(regions), len(layout))]
        sys_blocks = [{"y0": group[0]["y0"], "y1": group[-1]["y1"]} for group in groups]
        sys_ranges = _estimate_page_measure_layout(top_part, len(sys_blocks), bar_cursor, p_bars)
        boundaries = [
            _system_bar_ends(gray, group, all_measures[a:b])
            for group, (a, b) in zip(groups, sys_ranges, strict=True)
        ]

        def target_index(system: int, x: float, sys_ranges=sys_ranges, boundaries=boundaries, w=w) -> int:
            first, last = sys_ranges[system]
            ends = boundaries[system]
            if ends:
                local = 0
                for bar_x, next_bar in ends:
                    if bar_x > x + w * 0.006:
                        break
                    local = next_bar
                return min(last - 1, first + local)
            frac = max(0.0, min(0.999, (x - w * 0.09) / max(w * 0.85, 1.0)))
            return min(total_bars - 1, first + int(frac * (last - first)))

        # 0. Dedicated square-box contour rehearsal detector (catches isolated [A]..[Z] boxes RapidOCR det skips!)
        for bx0, by0, bx1, by1, rtxt in _detect_boxed_rehearsal_marks(gray, bgr, ocr):
            if rtxt in seen_rehearsals:
                continue
            bcx, bcy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
            best_s, best_dy = -1, 10**9
            for s_idx, sb in enumerate(sys_blocks):
                # Rehearsal boxes sit directly above a staff system
                if sb["y0"] - int(h * 0.065) <= bcy <= sb["y0"] + int(h * 0.025):
                    dy = abs(bcy - sb["y0"])
                    if dy < best_dy:
                        best_dy = dy
                        best_s = s_idx
            if 0 <= best_s < len(sys_ranges):
                m_idx = target_index(best_s, bcx)
                target_m = all_measures[m_idx]
                mnum = target_m.get("number", str(m_idx + 1))
                d = etree.Element("direction", placement="above")
                reh = etree.SubElement(
                    etree.SubElement(d, "direction-type"), "rehearsal", enclosure="square"
                )
                reh.text = rtxt
                _insert_direction(target_m, d)
                seen_rehearsals.add(rtxt)
                injections.append(f"Bar {mnum}: Rehearsal [{rtxt}]")

        res = read_local_text(ocr, bgr, detect=True)
        readings = []
        if res and getattr(res, "boxes", None) is not None and getattr(res, "txts", None) is not None:
            scores = res.scores if getattr(res, "scores", None) is not None else [1.0] * len(res.txts)
            readings.extend(zip(res.boxes, res.txts, scores))
        if regions is ruled:
            for token, x, y, width, height in _printed_dynamics(gray, regions):
                readings.append(([(x, y), (x + width, y + height)], token, 1.0))
        first_sys_y0 = sys_blocks[0]["y0"]
        for box, txt_raw, conf in readings:
            txt = str(txt_raw).strip()
            if not txt or float(conf) < 0.55:
                continue
            pts = box.tolist() if hasattr(box, "tolist") else box
            xs = [pt[0] for pt in pts]
            ys = [pt[1] for pt in pts]
            x0, x1 = int(min(xs)), int(max(xs))
            y0, y1 = int(min(ys)), int(max(ys))
            cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0

            # Skip title / header far above first system (except metronome "= 92")
            if y1 < first_sys_y0 - int(h * 0.06):
                if p_idx == 0:
                    _put_metronome(all_measures[0], _metronome_reading(txt), injections)
                continue

            # Find nearest staff system
            best_s = -1
            best_dy = 10**9
            for s_idx, sb in enumerate(sys_blocks):
                if sb["y0"] - int(h * 0.06) <= cy <= sb["y1"] + int(h * 0.045):
                    dy = abs(cy - (sb["y0"] + sb["y1"]) / 2.0)
                    if dy < best_dy:
                        best_dy = dy
                        best_s = s_idx
            if best_s < 0 or best_s >= len(sys_ranges):
                continue

            m_idx = target_index(best_s, x0 if len(txt) > 3 else cx)
            target_m = all_measures[m_idx]
            mnum = target_m.get("number", str(m_idx + 1))
            group = groups[best_s]
            matched_marking = theory.normalize_marking(txt)
            # In the inter-staff gap, dynamics usually sit below the playing
            # staff while string instructions sit above it. A high note may
            # push the latter beyond the midpoint of the gap.
            anchor = 0.5
            if regions is ruled:
                if txt.lower() in _DYNAMIC_TOKENS:
                    if float(conf) < 0.9:
                        continue
                    anchor = 1.25
                elif matched_marking is not None or _tempo_expression(txt.lower()):
                    anchor = 0.0
            staff_idx = min(
                range(len(group)),
                key=lambda i, group=group, cy=cy, anchor=anchor: abs(
                    cy - (group[i]["y0"] * (1 - anchor) + group[i]["y1"] * anchor)
                ),
            )
            sb = group[staff_idx]
            is_above = cy < (sb["y0"] + sb["y1"]) / 2
            staff_bars, staff_no = layout[staff_idx]
            local = staff_bars[m_idx]

            # 1. Rehearsal mark: boxed single uppercase letter A-Z (or Russian "Ц. 1") above staff
            if (
                staff_idx == 0
                and is_above
                and re.fullmatch(r"[A-Z]|[1-9]\d?", txt)
                and txt not in seen_rehearsals
                and _is_boxed_region(gray, x0, y0, x1, y1)
            ):
                d = etree.Element("direction", placement="above")
                reh = etree.SubElement(
                    etree.SubElement(d, "direction-type"), "rehearsal", enclosure="square"
                )
                reh.text = txt
                _insert_direction(target_m, d)
                seen_rehearsals.add(txt)
                injections.append(f"Bar {mnum}: Rehearsal [{txt}]")
                continue

            # 2. Metronome "= 92" near staff
            if "=" in txt:
                if staff_idx == 0 and is_above:
                    _put_metronome(target_m, _metronome_reading(txt), injections)
                continue

            # 3. Multilingual orchestral markings from knowledge base (pizz., arco, div., am Steg, mit Dämpfer, etc.)
            if matched_marking is not None:
                existing_words = {
                    (we.text or "").strip().lower()
                    for dr in local.findall("direction")
                    if dr.findtext("staff", "1") == str(staff_no or 1)
                    for we in dr.findall("direction-type/words")
                }
                if (
                    txt.lower() not in existing_words
                    and matched_marking.canonical.lower() not in existing_words
                ):
                    d = etree.Element("direction", placement="above" if is_above else "below")
                    w_el = etree.SubElement(etree.SubElement(d, "direction-type"), "words")
                    w_el.set("font-style", "italic")
                    w_el.text = txt
                    _insert_direction(local, d, staff_no)
                    injections.append(f"Bar {mnum}: marking '{txt}' ({matched_marking.zh})")
                    continue

            # 4. Tempo / expressive words (Allegro, Adagio, rit., a tempo...)
            t_low = txt.lower()
            if len(txt) <= 32 and _tempo_expression(t_low):
                existing_words = {
                    (we.text or "").strip().lower()
                    for dr in local.findall("direction")
                    if dr.findtext("staff", "1") == str(staff_no or 1)
                    for we in dr.findall("direction-type/words")
                }
                if t_low not in existing_words:
                    d = etree.Element("direction", placement="above")
                    w_el = etree.SubElement(etree.SubElement(d, "direction-type"), "words")
                    w_el.set("font-style", "italic")
                    w_el.text = txt
                    _insert_direction(local, d, staff_no)
                    injections.append(f"Bar {mnum}: tempo/expression '{txt}'")
                    continue

            # 5. Missing dynamics (pp, p, mp, mf, f, ff, sfz)
            if not is_above and t_low in _DYNAMIC_TOKENS and (regions is not ruled or cy > sb["y1"]):
                existing_dyns = {
                    el.tag
                    for dr in local.findall("direction")
                    if dr.findtext("staff", "1") == str(staff_no or 1)
                    for el in dr.findall("direction-type/dynamics/*")
                }
                if t_low not in existing_dyns:
                    d = etree.Element("direction", placement="below")
                    dyn = etree.SubElement(etree.SubElement(d, "direction-type"), "dynamics")
                    etree.SubElement(dyn, t_low)
                    _insert_direction(local, d, staff_no)
                    injections.append(f"Bar {mnum}: dynamic '{t_low}'")

        bar_cursor += p_bars

    return serialize_musicxml(root), injections
