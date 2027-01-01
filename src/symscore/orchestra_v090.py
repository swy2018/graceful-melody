"""v0.9.0 Symphony Orchestra Power Tools (MusicXML 4.0 XSD-Compliant + PyMuPDF Booklet Imposition).

Implements four high-value professional orchestra librarian & engraving capabilities:
  1. `condense_wind_parts` / `explode_condensed_part`: Woodwind & brass condensing (`a 2`,
     `1.`, `2.`, dual-voice stems up/down) and clean two-player extraction.
  2. `apply_concert_page_layout` + `impose_duplex_booklet_pdf`: Authentic concert-hall paper
     presets (`A4`, `B4`, `Concert 9x12"`, `Symphony 10x13"`) with inner binding margins,
     automatic multi-measure rest consolidation, and true 2-up duplex saddle-stitch booklet PDFs.
  3. `substitute_transposing_instrument`: One-click concert-hall instrument substitution
     (e.g. Clarinet in A <-> Bb, Horn in F <-> Eb/Bb/C, Trumpet in C <-> Bb/D/Eb,
     Cor Anglais <-> Oboe) preserving exact sounding pitch while updating written notation,
     enharmonic key signature, `<transpose>`, and `<part-name>`.
  4. `attach_scan_measure_bboxes`: Normalized `[x0, y0, x1, y1]` per-measure scan bounding-box
     mapper for side-by-side original-manuscript vermilion highlight linkage.
"""

from __future__ import annotations

import copy
import io
import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Literal

import fitz
from lxml import etree
from PIL import Image

from symscore.ops import _clear_multimeasure_rest_hints, _get_part_name, serialize_musicxml
from symscore.orchestra_librarian import _ATTR_ORDER, _insert_ordered
from symscore.orchestra_pro import _read_transpose_tuple, _set_clean_text
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml

# ---------------------------------------------------------------------------
# 1. Concert Paper Presets & Saddle-Stitch Booklet Imposition
# ---------------------------------------------------------------------------

CONCERT_PAPER_PRESETS: dict[str, dict] = {
    "a4": {
        "code": "a4",
        "label_zh": "标准 A4（210 × 297 mm）",
        "label_en": "Standard A4 (210 × 297 mm)",
        "width_mm": 210.0,
        "height_mm": 297.0,
        "staff_mm": 7.0,
        "binding_mm": 18.0,
        "outer_mm": 14.0,
        "top_mm": 15.0,
        "bottom_mm": 16.0,
    },
    "b4": {
        "code": "b4",
        "label_zh": "交响乐团 B4（250 × 353 mm · 推荐）",
        "label_en": "Orchestral B4 (250 × 353 mm · Standard)",
        "width_mm": 250.0,
        "height_mm": 353.0,
        "staff_mm": 7.4,
        "binding_mm": 22.0,
        "outer_mm": 16.0,
        "top_mm": 18.0,
        "bottom_mm": 18.0,
    },
    "concert_9x12": {
        "code": "concert_9x12",
        "label_zh": "欧美乐团 9×12 英寸（229 × 305 mm）",
        "label_en": "Concert 9×12 in (228.6 × 304.8 mm)",
        "width_mm": 228.6,
        "height_mm": 304.8,
        "staff_mm": 7.2,
        "binding_mm": 20.0,
        "outer_mm": 15.0,
        "top_mm": 16.0,
        "bottom_mm": 16.0,
    },
    "symphony_10x13": {
        "code": "symphony_10x13",
        "label_zh": "指挥大开本 10×13 英寸（254 × 330 mm）",
        "label_en": "Symphony 10×13 in (254 × 330.2 mm)",
        "width_mm": 254.0,
        "height_mm": 330.2,
        "staff_mm": 7.6,
        "binding_mm": 22.0,
        "outer_mm": 16.0,
        "top_mm": 18.0,
        "bottom_mm": 18.0,
    },
}


def _find_part(root: etree._Element, part_id: str) -> etree._Element | None:
    return next((p for p in root.findall("./part") if p.get("id") == part_id), None)


def _find_score_part(root: etree._Element, part_id: str) -> etree._Element | None:
    pl = root.find("./part-list")
    if pl is None:
        return None
    return next((sp for sp in pl.findall("./score-part") if sp.get("id") == part_id), None)


def _read_transpose_el(tr_el: etree._Element | None) -> tuple[int, int]:
    if tr_el is None:
        return 0, 0
    chrom, diat_opt, _oct = _read_transpose_tuple(tr_el)
    if diat_opt is not None:
        return diat_opt, chrom
    _chrom_to_diat = {0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 3, 7: 4, 8: 5, 9: 5, 10: 6, 11: 6}
    sign = -1 if chrom < 0 else 1
    octs, rem = divmod(abs(chrom), 12)
    return sign * (octs * 7 + _chrom_to_diat[rem]), chrom


def _read_part_transpose(part: etree._Element) -> tuple[int, int]:
    """Return `(diatonic, chromatic)` from the part's opening `<transpose>`, or `(0, 0)`."""
    return _read_transpose_el(part.find(".//attributes/transpose"))


def _apply_concert_page_layout_tree(
    root: etree._Element,
    preset: str = "b4",
    *,
    consolidate_multirests: bool = True,
    binding_margin_mm: float | None = None,
    start_page_number: int = 1,
) -> dict:
    """In-place tree implementation of `apply_concert_page_layout`."""
    key = (preset or "b4").strip().lower()
    if key not in CONCERT_PAPER_PRESETS:
        raise ValueError(f"Unsupported paper preset {preset!r}; expected one of {sorted(CONCERT_PAPER_PRESETS)}")
    spec = CONCERT_PAPER_PRESETS[key]

    staff_mm = float(spec["staff_mm"])
    tenths_per_mm = 40.0 / staff_mm
    page_w = round(float(spec["width_mm"]) * tenths_per_mm, 2)
    page_h = round(float(spec["height_mm"]) * tenths_per_mm, 2)
    if binding_margin_mm is not None:
        bm = float(binding_margin_mm)
        if not math.isfinite(bm) or bm < 5.0 or bm >= float(spec["width_mm"]) * 0.4:
            raise ValueError(f"Invalid binding_margin_mm {binding_margin_mm!r} for preset {key}")
        inner_mm = bm
    else:
        inner_mm = float(spec["binding_mm"])
    outer_mm = float(spec["outer_mm"])
    top_mm = float(spec["top_mm"])
    bottom_mm = float(spec["bottom_mm"])

    defaults = root.find("./defaults")
    if defaults is None:
        defaults = etree.Element("defaults")
        insert_at = 0
        for idx, ch in enumerate(root):
            if ch.tag in ("work", "movement-number", "movement-title", "identification"):
                insert_at = idx + 1
        root.insert(insert_at, defaults)

    scaling = defaults.find("./scaling")
    if scaling is None:
        scaling = etree.Element("scaling")
        defaults.insert(0, scaling)
    else:
        scaling.clear()
    etree.SubElement(scaling, "millimeters").text = f"{staff_mm:.2f}"
    etree.SubElement(scaling, "tenths").text = "40"

    layout = defaults.find("./page-layout")
    if layout is None:
        layout = etree.Element("page-layout")
        pos = 0
        for idx_d, ch_d in enumerate(defaults):
            if ch_d.tag in ("scaling", "concert-score"):
                pos = idx_d + 1
        defaults.insert(pos, layout)
    else:
        layout.clear()
    etree.SubElement(layout, "page-height").text = f"{page_h:.2f}"
    etree.SubElement(layout, "page-width").text = f"{page_w:.2f}"

    # Physical odd (recto) pages put binding margin on left; physical even (verso) pages put binding margin on right.
    # When a standalone movement begins on an even physical page (e.g. page 4 after attacca), XML page 1 ("odd") is
    # physical verso so inner/outer margins swap to preserve true facing-spread binding symmetry (B15).
    start_is_even = (max(1, int(start_page_number)) % 2 == 0)
    margin_pairs = (
        (("odd", outer_mm, inner_mm), ("even", inner_mm, outer_mm))
        if start_is_even
        else (("odd", inner_mm, outer_mm), ("even", outer_mm, inner_mm))
    )
    for ptype, left_mm, right_mm in margin_pairs:
        pm = etree.SubElement(layout, "page-margins", type=ptype)
        etree.SubElement(pm, "left-margin").text = f"{round(left_mm * tenths_per_mm, 2):.2f}"
        etree.SubElement(pm, "right-margin").text = f"{round(right_mm * tenths_per_mm, 2):.2f}"
        etree.SubElement(pm, "top-margin").text = f"{round(top_mm * tenths_per_mm, 2):.2f}"
        etree.SubElement(pm, "bottom-margin").text = f"{round(bottom_mm * tenths_per_mm, 2):.2f}"

    # B9-13b: Also update any local `<measure><print><page-layout>` overrides (dimensions even if margins absent,
    # AND margins whenever local `<page-margins>` exist so stale recto/verso parity never shadows defaults!).
    for local_pl in root.findall("./part/measure/print/page-layout"):
        ph_el = local_pl.find("./page-height")
        if ph_el is not None:
            _set_clean_text(ph_el, f"{page_h:.2f}")
        pw_el = local_pl.find("./page-width")
        if pw_el is not None:
            _set_clean_text(pw_el, f"{page_w:.2f}")
        if local_pl.find("./page-margins") is None:
            continue
        for old_pm in list(local_pl.findall("./page-margins")):
            local_pl.remove(old_pm)
        for ptype, left_mm, right_mm in margin_pairs:
            pm = etree.SubElement(local_pl, "page-margins", type=ptype)
            etree.SubElement(pm, "left-margin").text = f"{round(left_mm * tenths_per_mm, 2):.2f}"
            etree.SubElement(pm, "right-margin").text = f"{round(right_mm * tenths_per_mm, 2):.2f}"
            etree.SubElement(pm, "top-margin").text = f"{round(top_mm * tenths_per_mm, 2):.2f}"
            etree.SubElement(pm, "bottom-margin").text = f"{round(bottom_mm * tenths_per_mm, 2):.2f}"

    multirest_runs = 0
    if consolidate_multirests:
        _clear_multimeasure_rest_hints(root)
        parts = root.findall("./part")
        if len(parts) == 1:
            part = parts[0]
            measures = part.findall("./measure")
            i = 0
            while i < len(measures):
                if _can_join_multirest(measures[i]):
                    j = i + 1
                    while j < len(measures) and _can_join_multirest(measures[j]):
                        if _breaks_multirest(measures[j]) or _prev_breaks_multirest(measures[j - 1]):
                            break
                        j += 1
                    run_len = j - i
                    if run_len >= 2:
                        attr = _find_opening_attr(measures[i])
                        if attr is None:
                            attr = etree.Element("attributes")
                            measures[i].insert(0, attr)
                        ms = etree.Element("measure-style")
                        etree.SubElement(ms, "multiple-rest").text = str(run_len)
                        _insert_ordered(attr, ms, _ATTR_ORDER)
                        multirest_runs += 1
                    i = j
                else:
                    i += 1

    return {
        "preset": key,
        "label_zh": spec["label_zh"],
        "width_mm": spec["width_mm"],
        "height_mm": spec["height_mm"],
        "binding_margin_mm": inner_mm,
        "multirest_runs": multirest_runs,
    }


def apply_concert_page_layout(
    xml_bytes: bytes,
    preset: str = "b4",
    *,
    consolidate_multirests: bool = True,
    binding_margin_mm: float | None = None,
    start_page_number: int = 1,
) -> tuple[bytes, dict]:
    """Inject concert-hall `<scaling>`, `<page-layout>` with binding margins, and optional multi-measure rests."""
    key = (preset or "b4").strip().lower()
    if key not in CONCERT_PAPER_PRESETS:
        raise ValueError(f"Unsupported paper preset {preset!r}; expected one of {sorted(CONCERT_PAPER_PRESETS)}")
    start_pg = int(start_page_number)
    if start_pg < 1 or start_pg > 9999:
        raise ValueError(f"start_page_number must be between 1 and 9999, got {start_page_number!r}")
    root = parse_musicxml(xml_bytes)
    meta = _apply_concert_page_layout_tree(
        root,
        preset=key,
        consolidate_multirests=consolidate_multirests,
        binding_margin_mm=binding_margin_mm,
        start_page_number=start_pg,
    )
    meta["start_page_number"] = start_pg
    return serialize_musicxml(root), meta


def _is_whole_rest_measure(measure: etree._Element) -> bool:
    notes = measure.findall("./note")
    if not notes:
        return False
    for n in notes:
        if n.find("./rest") is None:
            return False
    return True


def _can_join_multirest(measure: etree._Element) -> bool:
    """Return True iff `measure` is a normal whole-rest bar safe to consolidate into `<multiple-rest>`."""
    if not _is_whole_rest_measure(measure):
        return False
    if (measure.get("implicit") or "").strip().lower() == "yes":
        return False
    if (measure.get("non-controlling") or "").strip().lower() == "yes":
        return False
    if measure.find(".//fermata") is not None:
        return False
    if measure.find("./note/cue") is not None:
        return False
    if measure.find("./barline/ending") is not None:
        return False
    return True


def _find_opening_attr(measure: etree._Element) -> etree._Element | None:
    for ch in measure:
        if ch.tag == "attributes":
            return ch
        if ch.tag in ("note", "backup", "forward"):
            return None
    return None


def _breaks_multirest(measure: etree._Element) -> bool:
    if measure.find(".//rehearsal") is not None or measure.find(".//fermata") is not None or measure.find("./direction") is not None:
        return True
    attr = measure.find("./attributes")
    if attr is not None and (attr.find("./key") is not None or attr.find("./time") is not None or attr.find("./clef") is not None):
        return True
    for bl in measure.findall("./barline"):
        loc = bl.get("location", "right")
        if loc == "left":
            bs = (bl.findtext("./bar-style") or "").strip().lower()
            if bl.find("./repeat") is not None or bl.find("./ending") is not None or bs in ("light-light", "light-heavy", "heavy-light", "heavy-heavy"):
                return True
    return False


def _prev_breaks_multirest(measure: etree._Element) -> bool:
    if measure.find(".//fermata") is not None:
        return True
    for bl in measure.findall("./barline"):
        loc = bl.get("location", "right")
        if loc != "left":
            bs = (bl.findtext("./bar-style") or "").strip().lower()
            if bl.find("./repeat") is not None or bl.find("./ending") is not None or bs in ("light-light", "light-heavy", "heavy-light", "heavy-heavy"):
                return True
    return False


def impose_duplex_booklet_pdf(
    pdf_bytes: bytes,
    *,
    preset: str = "b4",
    add_fold_marks: bool = True,
) -> tuple[bytes, dict]:
    """Impose a single-page score PDF into a true 2-up saddle-stitch duplex booklet PDF.

    Pads page count `P` up to `N = ceil(P / 4) * 4`, then pairs spreads in authentic booklet
    printing order:
      Sheet 1 front: [N, 1], Sheet 1 back: [2, N-1]
      Sheet 2 front: [N-2, 3], Sheet 2 back: [4, N-3]
      ...
    Ready to print double-sided (short-edge flip) and fold down the spine for orchestral stands.
    """
    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
        raise ValueError("Input must be a valid PDF document")
    key = (preset or "b4").strip().lower()
    if key not in CONCERT_PAPER_PRESETS:
        raise ValueError(f"Unknown paper preset {preset!r}; expected one of {sorted(CONCERT_PAPER_PRESETS)}")
    spec = CONCERT_PAPER_PRESETS[key]

    try:
        src = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted PDF document: {exc}") from exc
    try:
        orig_pages = len(src)
        if orig_pages == 0:
            raise ValueError("Input PDF has zero pages")
        padded = int(math.ceil(orig_pages / 4.0) * 4)

        # Single-page dimensions in PDF points (1 inch = 72 pt = 25.4 mm)
        pt_per_mm = 72.0 / 25.4
        single_w = float(spec["width_mm"]) * pt_per_mm
        single_h = float(spec["height_mm"]) * pt_per_mm
        spread_w = single_w * 2.0
        spread_h = single_h

        # Compute exact saddle-stitch spread pairs (1-indexed page numbers; > orig_pages = blank)
        spreads: list[tuple[int, int]] = []
        lo, hi = 1, padded
        front = True
        while lo < hi:
            if front:
                spreads.append((hi, lo))
            else:
                spreads.append((lo, hi))
            lo += 1
            hi -= 1
            front = not front

        out = fitz.open()
        try:
            for left_no, right_no in spreads:
                page = out.new_page(width=spread_w, height=spread_h)
                if 1 <= left_no <= orig_pages:
                    page.show_pdf_page(fitz.Rect(0, 0, single_w, single_h), src, left_no - 1, keep_proportion=True)
                if 1 <= right_no <= orig_pages:
                    page.show_pdf_page(
                        fitz.Rect(single_w, 0, spread_w, single_h), src, right_no - 1, keep_proportion=True
                    )
                if add_fold_marks:
                    cx = single_w
                    col = (0.62, 0.58, 0.52)
                    page.draw_line(fitz.Point(cx, 6), fitz.Point(cx, 20), color=col, width=0.6)
                    page.draw_line(fitz.Point(cx, spread_h - 20), fitz.Point(cx, spread_h - 6), color=col, width=0.6)

            out_bytes = out.tobytes(garbage=3, deflate=True)
        finally:
            out.close()

        return out_bytes, {
            "preset": key,
            "source_pages": orig_pages,
            "padded_pages": padded,
            "duplex_sheets": padded // 4,
            "spread_pages": len(spreads),
            "spread_order": spreads,
        }
    finally:
        src.close()


# ---------------------------------------------------------------------------
# 2. One-Click Orchestral Transposing-Instrument Substitution
# ---------------------------------------------------------------------------

# Sounding pitch = written pitch + chromatic_semitones (e.g. Clarinet in Bb: written C4 sounds Bb3 => -2)
INSTRUMENT_SPECS: dict[str, dict] = {
    "clarinet_bb": {"name": "Clarinet in Bb", "abbr": "Cl. in Bb", "name_zh": "B♭ 调单簧管", "chromatic": -2, "diatonic": -1, "clef": ("G", "2")},
    "clarinet_a": {"name": "Clarinet in A", "abbr": "Cl. in A", "name_zh": "A 调单簧管", "chromatic": -3, "diatonic": -2, "clef": ("G", "2")},
    "clarinet_c": {"name": "Clarinet in C", "abbr": "Cl. in C", "name_zh": "C 调单簧管", "chromatic": 0, "diatonic": 0, "clef": ("G", "2")},
    "clarinet_eb": {"name": "Clarinet in Eb", "abbr": "Cl. in Eb", "name_zh": "E♭ 调高音单簧管", "chromatic": 3, "diatonic": 2, "clef": ("G", "2")},
    "bass_clarinet_bb": {"name": "Bass Clarinet in Bb", "abbr": "B. Cl.", "name_zh": "B♭ 调低音单簧管", "chromatic": -14, "diatonic": -8, "clef": ("G", "2")},
    "horn_f": {"name": "Horn in F", "abbr": "Hn. in F", "name_zh": "F 调圆号", "chromatic": -7, "diatonic": -4, "clef": ("G", "2"), "keyless_brass": True},
    "horn_eb": {"name": "Horn in Eb", "abbr": "Hn. in Eb", "name_zh": "E♭ 调圆号", "chromatic": -9, "diatonic": -5, "clef": ("G", "2"), "keyless_brass": True},
    "horn_e": {"name": "Horn in E", "abbr": "Hn. in E", "name_zh": "E 调圆号", "chromatic": -8, "diatonic": -5, "clef": ("G", "2"), "keyless_brass": True},
    "horn_d": {"name": "Horn in D", "abbr": "Hn. in D", "name_zh": "D 调圆号", "chromatic": -10, "diatonic": -6, "clef": ("G", "2"), "keyless_brass": True},
    "horn_g": {"name": "Horn in G", "abbr": "Hn. in G", "name_zh": "G 调圆号", "chromatic": -5, "diatonic": -3, "clef": ("G", "2"), "keyless_brass": True},
    "horn_bb_alto": {"name": "Horn in Bb Alto", "abbr": "Hn. Bb alto", "name_zh": "B♭ 高音圆号", "chromatic": -2, "diatonic": -1, "clef": ("G", "2"), "keyless_brass": True},
    "horn_bb_basso": {"name": "Horn in Bb Basso", "abbr": "Hn. Bb basso", "name_zh": "B♭ 低音圆号", "chromatic": -14, "diatonic": -8, "clef": ("G", "2"), "keyless_brass": True},
    "horn_c": {"name": "Horn in C (alto)", "abbr": "Hn. C alto", "name_zh": "C 调圆号（实音）", "chromatic": 0, "diatonic": 0, "clef": ("G", "2"), "keyless_brass": True},
    "trumpet_bb": {"name": "Trumpet in Bb", "abbr": "Tpt. in Bb", "name_zh": "B♭ 调小号", "chromatic": -2, "diatonic": -1, "clef": ("G", "2")},
    "trumpet_c": {"name": "Trumpet in C", "abbr": "Tpt. in C", "name_zh": "C 调小号", "chromatic": 0, "diatonic": 0, "clef": ("G", "2")},
    "trumpet_d": {"name": "Trumpet in D", "abbr": "Tpt. in D", "name_zh": "D 调小号", "chromatic": 2, "diatonic": 1, "clef": ("G", "2")},
    "trumpet_eb": {"name": "Trumpet in Eb", "abbr": "Tpt. in Eb", "name_zh": "E♭ 调小号", "chromatic": 3, "diatonic": 2, "clef": ("G", "2")},
    "trumpet_e": {"name": "Trumpet in E", "abbr": "Tpt. in E", "name_zh": "E 调小号", "chromatic": 4, "diatonic": 2, "clef": ("G", "2")},
    "trumpet_f": {"name": "Trumpet in F", "abbr": "Tpt. in F", "name_zh": "F 调小号", "chromatic": 5, "diatonic": 3, "clef": ("G", "2")},
    "trumpet_a": {"name": "Trumpet in A", "abbr": "Tpt. in A", "name_zh": "A 调小号", "chromatic": -3, "diatonic": -2, "clef": ("G", "2")},
    "cor_anglais": {"name": "Cor Anglais", "abbr": "C.A.", "name_zh": "英国管（F 调）", "chromatic": -7, "diatonic": -4, "clef": ("G", "2")},
    "oboe": {"name": "Oboe", "abbr": "Ob.", "name_zh": "双簧管（C 调）", "chromatic": 0, "diatonic": 0, "clef": ("G", "2")},
}

_STEPS = ["C", "D", "E", "F", "G", "A", "B"]
_STEP_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_ALTER_TO_ACC = {-2: "flat-flat", -1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp"}


def _fifth_delta_for_interval(diatonic_delta: int, chromatic_delta: int) -> int:
    """Exact circle-of-fifths shift for a diatonic/chromatic interval (e.g. +m2 (1,1) -> -5; +M2 (1,2) -> +2)."""
    # In exact diatonic/chromatic math: (d, c) = k * (4, 7) + o * (7, 12) => k = 7*c - 12*d
    return 7 * chromatic_delta - 12 * diatonic_delta


def _transpose_written_pitch(
    step: str, alter: int, octave: int, diatonic_delta: int, chromatic_delta: int
) -> tuple[str, int, int]:
    """Exact enharmonic transposition preserving sounding pitch across instrument substitution."""
    old_idx = _STEPS.index(step)
    old_midi = (octave + 1) * 12 + _STEP_PC[step] + alter
    new_abs_diatonic = octave * 7 + old_idx + diatonic_delta
    new_octave, new_step_idx = divmod(new_abs_diatonic, 7)
    new_step = _STEPS[new_step_idx]
    target_midi = old_midi + chromatic_delta
    natural_midi = (new_octave + 1) * 12 + _STEP_PC[new_step]
    new_alter = target_midi - natural_midi
    # Keep enharmonic spelling clean if double-sharp/flat exceeds +-2
    if new_alter > 2:
        new_abs_diatonic += 1
        new_octave, new_step_idx = divmod(new_abs_diatonic, 7)
        new_step = _STEPS[new_step_idx]
        new_alter = target_midi - ((new_octave + 1) * 12 + _STEP_PC[new_step])
    elif new_alter < -2:
        new_abs_diatonic -= 1
        new_octave, new_step_idx = divmod(new_abs_diatonic, 7)
        new_step = _STEPS[new_step_idx]
        new_alter = target_midi - ((new_octave + 1) * 12 + _STEP_PC[new_step])
    return new_step, new_alter, new_octave


def _elem_full_text(el: etree._Element | None) -> str:
    """Extract full text across child comments/PIs (B9-03c/B9-09)."""
    if el is None:
        return ""
    return "".join(el.itertext()).strip()


def _normalize_part_label(text: str) -> str:
    """Normalize part names/abbreviations folding Unicode accidentals (B♭->bb, F♯->f#, ♮->'') & whitespace (B9-03b)."""
    s = (text or "").replace("\u266d", "b").replace("\u266f", "#").replace("\u266e", "")
    return " ".join(s.lower().split())


def _get_part_identity(root: etree._Element, part_id: str) -> tuple[str, str]:
    """Return raw `(part_name, part_abbreviation)` extracted via full `itertext()` (B9-02/B9-03c)."""
    sp = _find_score_part(root, part_id)
    if sp is None:
        return "", ""
    return _elem_full_text(sp.find("part-name")), _elem_full_text(sp.find("part-abbreviation"))


def _parse_int_text(el: etree._Element | None) -> int | None:
    """Parse XSD-valid integer text (`0`, `+0`, `00`, `0<!--c-->0`) via full `itertext()` (B9-08d)."""
    txt = _elem_full_text(el)
    if not txt:
        return None
    try:
        return int(txt)
    except ValueError:
        return None


def _resolve_single_part(root: etree._Element, part_selector: str) -> tuple[etree._Element, str]:
    """Resolve a single `<part>` by explicit `id:` (with optional `;name=<expected>` guard) / `name:` prefix,
    else exact `id` then unique normalized `<part-name>`/`<part-abbreviation>` (B9-03/B9-03a.1/B9-03a.2)."""
    sel = (part_selector or "").strip()
    parts = root.findall("./part")
    if not sel:
        if len(parts) == 1:
            return parts[0], parts[0].get("id", "P1")
        raise ValueError("Part selector is empty and score contains multiple parts")
    low_sel = sel.lower()
    if low_sel.startswith("id:"):
        rest = sel[3:]
        has_name_guard = ";name=" in rest
        expected_nm = ""
        if has_name_guard:
            raw_id_part, expected_nm = rest.split(";name=", 1)
            raw_id = raw_id_part.strip()
            expected_nm = expected_nm.strip()
        else:
            raw_id = rest.strip()
        if not raw_id:
            raise ValueError(f"Empty part ID in selector {part_selector!r}")
        exact = _find_part(root, raw_id)
        if exact is None:
            raise ValueError(f"Part ID {raw_id!r} not found in score")
        resolved_id = exact.get("id", raw_id)
        if has_name_guard:
            exp_norm = _normalize_part_label(expected_nm)
            if not exp_norm or not any(ch.isalnum() for ch in expected_nm):
                raise ValueError(
                    f"Empty or non-alphanumeric expected name guard {expected_nm!r} in selector {part_selector!r}; "
                    "provide a valid expected part name or omit `;name=`"
                )
            act_nm, act_ab = _get_part_identity(root, resolved_id)
            act_norms = [x for x in (_normalize_part_label(act_nm), _normalize_part_label(act_ab)) if x]
            if exp_norm not in act_norms:
                raise ValueError(
                    f"Part ID {resolved_id!r} resolved to ({act_nm!r}/{act_ab!r}), not expected {expected_nm!r}; "
                    "specify the target file's real part ID manually"
                )
        return exact, resolved_id
    force_name_only = low_sel.startswith("name:")
    name_query = sel[5:].strip() if force_name_only else sel
    if force_name_only and not name_query:
        raise ValueError(f"Empty part name in selector {part_selector!r}")
    if not force_name_only:
        exact = _find_part(root, sel)
        if exact is not None:
            return exact, exact.get("id", sel)

    norm_sel = _normalize_part_label(name_query)
    matched: list[tuple[etree._Element, str]] = []
    pl = root.find("./part-list")
    if pl is not None:
        for sp in pl.findall("./score-part"):
            pid = (sp.get("id") or "").strip()
            if not pid:
                continue
            names = [
                _normalize_part_label(_elem_full_text(sp.find("part-name"))),
                _normalize_part_label(_elem_full_text(sp.find("part-abbreviation"))),
            ]
            if norm_sel in [n for n in names if n]:
                p_el = _find_part(root, pid)
                if p_el is not None:
                    matched.append((p_el, pid))
    if len(matched) == 1:
        return matched[0]
    if len(matched) > 1:
        ids = [pid for _, pid in matched]
        raise ValueError(f"Ambiguous part name {part_selector!r}: matched multiple parts {ids}; specify exact part ID")
    raise ValueError(f"Part {part_selector!r} not found in score")


def _collect_measure_key_events_with_onsets(
    meas: etree._Element,
    start_div: Fraction,
) -> tuple[list[tuple[Fraction, etree._Element]], list[tuple[Fraction, etree._Element]]]:
    """Split all `<key>` elements in `meas` into `(onset_0_keys, mid_bar_keys)` with exact Fraction onsets sorted chronologically across `<backup>`/`<forward>` (B9-05b.2/B9-08a.2b/B9-08b.2g)."""
    from symscore.orchestra_pro import _parse_pos_fraction

    cur_div = start_div if start_div > 0 else Fraction(1)
    cur_t = Fraction(0)
    events: list[tuple[Fraction, int, etree._Element]] = []
    seq = 0
    for ch in meas:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_pos_fraction(_elem_full_text(ch.find("divisions")))
            if dv is not None:
                cur_div = dv
            for k in ch.findall("./key"):
                events.append((cur_t, seq, k))
                seq += 1
        elif ch.tag == "backup":
            df = _parse_pos_fraction(_elem_full_text(ch.find("duration")))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - df / cur_div)
        elif ch.tag == "forward":
            df = _parse_pos_fraction(_elem_full_text(ch.find("duration")))
            if df is not None:
                cur_t += df / cur_div
        elif ch.tag == "note":
            if ch.find("grace") is None and ch.find("chord") is None:
                df = _parse_pos_fraction(_elem_full_text(ch.find("duration")))
                if df is not None:
                    cur_t += df / cur_div
    events.sort(key=lambda it: (it[0], it[1]))
    opening = [(onset, k) for onset, _, k in events if onset == 0]
    mid = [(onset, k) for onset, _, k in events if onset > 0]
    return opening, mid


def _collect_measure_key_events(
    meas: etree._Element,
    start_div: Fraction,
) -> tuple[list[etree._Element], list[etree._Element]]:
    opening, mid = _collect_measure_key_events_with_onsets(meas, start_div)
    return [k for _, k in opening], [k for _, k in mid]


def _build_ref_concert_timeline(
    root: etree._Element,
    target_part: etree._Element,
    *,
    is_concert_score: bool,
    theory,
    n_measures: int,
) -> list[list[tuple[Fraction, int]]]:
    """Derive per-measure onset-keyed concert reference fifths `[(onset, fifths), ...]` across ALL other pitched parts (B9-08b.2a-g).

    Tracks BOTH `<transpose>` and `<key>` on the SAME chronological `<backup>`/`<forward>` timeline so `<backup>`-to-beat-1
    transpositions and mid-measure reference key changes are exact!
    """
    from symscore.orchestra_pro import (
        _norm_staff_num,
        _parse_pos_fraction,
        _part_divisions_per_measure,
        _part_has_mixed_keyless_and_plain_zero,
        _part_is_pitched,
    )

    if n_measures <= 0:
        return []

    # Per-measure, per-onset candidates: per_bar_onset_cands[m_idx][onset] -> list[(rank, cf)]
    per_bar_onset_cands: list[dict[Fraction, list[tuple[int, int]]]] = [{} for _ in range(n_measures)]

    for rp in root.findall("./part"):
        if rp is target_part:
            continue
        rpid = rp.get("id", "P1")
        rinst = theory.resolve_instrument(_get_part_name(root, rpid))
        if not _part_is_pitched(rp, rinst):
            continue
        r_measures = rp.findall("./measure")
        if not r_measures:
            continue

        r_iid = (getattr(rinst, "id", "") or "").lower()
        r_is_brass = r_iid.startswith(("horn", "trumpet"))
        r_all_keys = rp.findall("./measure/attributes/key")
        if not r_all_keys:
            continue
        r_has_explicit_tonal_or_nonzero = any(
            (k.find("./key-step") is None)
            and (
                (_parse_int_text(k.find("./fifths")) not in (None, 0))
                or (_elem_full_text(k.find("./mode")).lower() not in ("", "none"))
            )
            for k in r_all_keys
        )
        r_has_mixed_kl = _part_has_mixed_keyless_and_plain_zero(rp)
        r_open_divs, _ = _part_divisions_per_measure(rp)

        cur_rd, cur_rc = (
            (int(rinst.transposition_diatonic or 0), int(rinst.transposition_semitones or 0))
            if rinst is not None
            else (0, 0)
        )
        cur_tr_valid = True
        cur_valid = False
        cur_f = 0
        cur_tonal = False

        def _make_entry() -> tuple[int, int] | None:
            if not (cur_valid and cur_tr_valid):
                return None
            is_c_like = is_concert_score or (cur_rc % 12 == 0)
            skip_ambig_brass = (
                r_is_brass
                and not r_has_explicit_tonal_or_nonzero
                and not r_has_mixed_kl
                and cur_f == 0
                and not cur_tonal
            )
            if skip_ambig_brass:
                return None
            if is_c_like:
                cf = cur_f
                rank = 0 if (cf != 0 or cur_tonal) else 1
            else:
                r_fd = _fifth_delta_for_interval(cur_rd, cur_rc)
                cf = _wrap_fifths_and_diat(cur_f + r_fd)[0]
                rank = 2 if (cf != 0 or cur_f != 0 or cur_tonal) else 3
            return (rank, cf)

        for r_idx, rm in enumerate(r_measures):
            if r_idx >= n_measures:
                break
            cur_div = r_open_divs[r_idx] if r_open_divs[r_idx] > 0 else Fraction(1)
            cur_t = Fraction(0)
            evs: list[tuple[Fraction, int, int, str, etree._Element]] = []
            seq = 0
            for ch in rm:
                if not isinstance(ch.tag, str):
                    continue
                if ch.tag == "attributes":
                    dv = _parse_pos_fraction(_elem_full_text(ch.find("divisions")))
                    if dv is not None:
                        cur_div = dv
                    if not is_concert_score:
                        for cand in ch.findall("./transpose"):
                            tnum = cand.get("number")
                            if tnum is None or _norm_staff_num(tnum) == "1":
                                evs.append((cur_t, 0, seq, "tr", cand))
                                seq += 1
                    for k in ch.findall("./key"):
                        knum = k.get("number")
                        if knum is None or _norm_staff_num(knum) == "1":
                            evs.append((cur_t, 1, seq, "key", k))
                            seq += 1
                elif ch.tag == "backup":
                    df = _parse_pos_fraction(_elem_full_text(ch.find("duration")))
                    if df is not None:
                        cur_t = max(Fraction(0), cur_t - df / cur_div)
                elif ch.tag == "forward":
                    df = _parse_pos_fraction(_elem_full_text(ch.find("duration")))
                    if df is not None:
                        cur_t += df / cur_div
                elif ch.tag == "note":
                    if ch.find("grace") is None and ch.find("chord") is None:
                        df = _parse_pos_fraction(_elem_full_text(ch.find("duration")))
                        if df is not None:
                            cur_t += df / cur_div
            evs.sort(key=lambda it: (it[0], it[1], it[2]))

            def _apply_ev(kind: str, el: etree._Element) -> None:
                nonlocal cur_rd, cur_rc, cur_tr_valid, cur_valid, cur_f, cur_tonal
                if kind == "tr":
                    try:
                        cur_rd, cur_rc = _read_transpose_el(el)
                        cur_tr_valid = True
                    except ValueError:
                        cur_tr_valid = False
                    return
                if el.find("./key-step") is not None:
                    cur_valid = False
                    return
                fv = _parse_int_text(el.find("./fifths"))
                if fv is None:
                    return
                m_txt = _elem_full_text(el.find("./mode")).lower()
                if fv == 0 and m_txt == "none":
                    cur_valid = False
                    return
                cur_f = fv
                cur_tonal = m_txt not in ("", "none")
                cur_valid = True

            # Apply all onset-0 events first, then record onset-0 snapshot
            i_ev = 0
            while i_ev < len(evs) and evs[i_ev][0] == 0:
                _apply_ev(evs[i_ev][3], evs[i_ev][4])
                i_ev += 1
            ent0 = _make_entry()
            if ent0 is not None:
                per_bar_onset_cands[r_idx].setdefault(Fraction(0), []).append(ent0)

            # Group mid-measure events by onset so mid-bar reference key changes (B9-08b.2g) are captured accurately!
            while i_ev < len(evs):
                cur_on = evs[i_ev][0]
                while i_ev < len(evs) and evs[i_ev][0] == cur_on:
                    _apply_ev(evs[i_ev][3], evs[i_ev][4])
                    i_ev += 1
                ent_m = _make_entry()
                if ent_m is not None:
                    per_bar_onset_cands[r_idx].setdefault(cur_on, []).append(ent_m)

    out_tl: list[list[tuple[Fraction, int]]] = []
    for idx_m in range(n_measures):
        on_map = per_bar_onset_cands[idx_m]
        bar_pts: list[tuple[Fraction, int]] = []
        for on_q in sorted(on_map.keys()):
            cands = on_map[on_q]
            if cands:
                _, best_cf = min(cands, key=lambda x: x[0])
                bar_pts.append((on_q, best_cf))
        out_tl.append(bar_pts)
    return out_tl


def _sync_display_override_el(parent: etree._Element, tag: str, new_text: str) -> None:
    """Update `<part-name-display>` / `<part-abbreviation-display>` preserving explicit `print-object="no"` and `print-object="yes"` (B9-03d.1/B9-03d.2)."""
    for stale_el in list(parent.findall(f"./{tag}")):
        po = (stale_el.get("print-object") or "").strip().lower()
        if po == "no":
            for ch_s in list(stale_el):
                stale_el.remove(ch_s)
            stale_el.text = None
        elif po == "yes":
            first_dt = stale_el.find("./display-text")
            dt_attrib = dict(first_dt.attrib) if first_dt is not None else {}
            el_attrib = dict(stale_el.attrib)
            stale_el.clear()
            stale_el.attrib.update(el_attrib)
            dt = etree.SubElement(stale_el, "display-text")
            dt.attrib.update(dt_attrib)
            dt.text = new_text
        else:
            parent.remove(stale_el)


def _wrap_fifths_and_diat(raw_f: int) -> tuple[int, int]:
    if raw_f > 6:
        return raw_f - 12, 1
    if raw_f < -6:
        return raw_f + 12, -1
    return raw_f, 0


def substitute_transposing_instrument(
    xml_bytes: bytes,
    part_id: str,
    target_instrument: str,
    *,
    preserve_keyless_brass: bool = False,
) -> tuple[bytes, dict]:
    """Rewrite a part for a substitute transposing instrument with invariant sounding pitch,
    strict `<for-part>` concert-score compliance, and target-key written accidental recomputation."""
    from symscore.orchestra_pro import (
        _ensure_opening_attributes,
        _leading_opening_attributes,
        _norm_staff_num,
        _parse_pos_fraction,
        _part_all_fifths,
        _part_divisions_per_measure,
        _part_fifths_per_measure,
        _part_has_keyless_mode_marker,
        _part_staves_count,
        _sync_measure_accidentals_for_key,
        _validate_part_transpositions_and_spans,
        _zero_measure_keys,
    )
    from symscore.theory import load_theory

    tgt_key = (target_instrument or "").strip().lower()
    if tgt_key not in INSTRUMENT_SPECS:
        raise ValueError(f"Unsupported target instrument {target_instrument!r}; expected {sorted(INSTRUMENT_SPECS)}")
    tgt = INSTRUMENT_SPECS[tgt_key]

    root = parse_musicxml(xml_bytes)
    part, part_id = _resolve_single_part(root, part_id)

    is_concert_score = root.find("./defaults/concert-score") is not None
    old_name = _get_part_name(root, part_id)
    measures = part.findall("./measure")
    if measures:
        # B23-STAFF: Reject divergent multi-staff transpositions / <double> cleanly instead of silently corrupting pitches!
        _validate_part_transpositions_and_spans(part, measures, old_name)
        # B9-09: Reject ANY non-integer/microtonal <alter> using full itertext() + exact Decimal (catches comments & 1e-7)!
        for _m in measures:
            for _alt in _m.findall("./note/pitch/alter"):
                alt_txt = _elem_full_text(_alt)
                if alt_txt:
                    try:
                        dec_alt = Decimal(alt_txt)
                    except InvalidOperation as exc:
                        raise ValueError(f"Invalid <alter>{alt_txt}</alter> in part {part_id!r}") from exc
                    if not dec_alt.is_finite() or dec_alt != dec_alt.to_integral_value():
                        raise ValueError(
                            f"Microtonal <alter>{alt_txt}</alter> in part {part_id!r} is not supported "
                            f"for chromatic instrument substitution to '{tgt['name']}'"
                        )
    first_lead = _leading_opening_attributes(measures[0]) if measures else []
    first_fp_el = None
    first_tr_el = None
    for la in first_lead:
        for cand_fp in la.findall("./for-part/part-transpose"):
            first_fp_el = cand_fp
        for cand_tr in la.findall("./transpose"):
            first_tr_el = cand_tr
    first_tr_eff = first_fp_el if first_fp_el is not None else first_tr_el
    old_diat, old_chrom = _read_transpose_el(first_tr_eff)
    new_diat, new_chrom = int(tgt["diatonic"]), int(tgt["chromatic"])

    all_part_keys = part.findall("./measure/attributes/key")
    has_nontrad_key = any(k.find("./key-step") is not None for k in all_part_keys)
    part_has_nonzero_key = has_nontrad_key or any(
        (_parse_int_text(k.find("./fifths")) not in (None, 0)) for k in all_part_keys
    )
    part_has_explicit_tonal_mode = any(
        _elem_full_text(k.find("mode")).lower() not in ("", "none") for k in all_part_keys
    )
    part_has_explicit_keyless = any(
        (k.find("./key-step") is None)
        and (_parse_int_text(k.find("./fifths")) == 0)
        and (_elem_full_text(k.find("./mode")).lower() == "none")
        for k in all_part_keys
    )
    part_has_plain_zero = any(
        (k.find("./key-step") is None)
        and (_parse_int_text(k.find("./fifths")) == 0)
        and (_elem_full_text(k.find("./mode")).lower() == "")
        for k in all_part_keys
    )
    part_has_mixed_keyless_and_plain_zero = part_has_explicit_keyless and part_has_plain_zero

    theory = load_theory()
    ref_concert_tl = _build_ref_concert_timeline(
        root, part, is_concert_score=is_concert_score, theory=theory, n_measures=len(measures)
    )
    has_any_ref = any(bool(pts) for pts in ref_concert_tl)
    ref_concert_fifths: int | None = (
        ref_concert_tl[0][0][1] if (ref_concert_tl and ref_concert_tl[0]) else None
    )

    def _ref_concert_at(idx: int, onset: Fraction = Fraction(0)) -> int:
        if not ref_concert_tl:
            return 0
        pts = ref_concert_tl[min(idx, len(ref_concert_tl) - 1)]
        if not pts:
            return 0
        chosen = pts[0][1]
        for pt_on, pt_cf in pts:
            if pt_on <= onset:
                chosen = pt_cf
            else:
                break
        return chosen

    old_tr_fdelta = _fifth_delta_for_interval(old_diat, old_chrom) if (old_chrom % 12 != 0) else 0
    new_tr_fdelta = _fifth_delta_for_interval(new_diat, new_chrom) if (new_chrom % 12 != 0) else 0
    src_had_mode_none = _part_has_keyless_mode_marker(part)
    src_inst = theory.resolve_instrument(old_name)
    src_is_brass = src_inst is not None and (
        src_inst.id.lower().startswith("horn") or src_inst.id.lower().startswith("trumpet")
    )
    # B9-05a, B9-08a.1, B9-08c.1 & B9-08c.2: Infer whole-part keyless ONLY on unambiguous brass (no non-zero key,
    # no explicit tonal mode, no mixed 0/none + plain-0 exit, and solo brass inferred keyless only when targeting keyless brass!).
    if is_concert_score:
        src_implied_keyless = (
            src_is_brass
            and not part_has_nonzero_key
            and not part_has_explicit_tonal_mode
            and not part_has_mixed_keyless_and_plain_zero
            and ref_concert_fifths is not None
            and ref_concert_fifths != 0
        )
    else:
        src_implied_keyless = (
            src_is_brass
            and not part_has_nonzero_key
            and not part_has_explicit_tonal_mode
            and not part_has_mixed_keyless_and_plain_zero
            and (
                (ref_concert_fifths is not None and (ref_concert_fifths - old_tr_fdelta) != 0)
                or (ref_concert_fifths is None and old_tr_fdelta != 0 and bool(tgt.get("keyless_brass")))
            )
        )
    src_is_keyless = bool(src_had_mode_none or src_implied_keyless)
    inferred_keyless = bool(tgt.get("keyless_brass")) and src_is_keyless
    use_keyless_brass = bool(
        (preserve_keyless_brass or inferred_keyless)
        and (tgt.get("keyless_brass") or tgt_key.startswith(("horn_", "trumpet_")))
    )
    part_staves = _part_staves_count(part)
    staff_ids = [str(s) for s in range(1, max(1, part_staves) + 1)]

    open_divs, _ = _part_divisions_per_measure(part)
    bar0_open_keys = _collect_measure_key_events(measures[0], open_divs[0])[0] if measures else []
    bar0_staff1_keys = [k for k in bar0_open_keys if k.get("number") is None or _norm_staff_num(k.get("number")) == "1"]
    first_key_el = bar0_staff1_keys[-1] if bar0_staff1_keys else None

    if is_concert_score:
        base_diat_delta = 0
        base_chrom_delta = 0
        base_fifths_delta = 0
        key_enharmonic_wrap = 0
    else:
        base_diat_delta = old_diat - new_diat
        base_chrom_delta = old_chrom - new_chrom
        base_fifths_delta = 0 if use_keyless_brass else _fifth_delta_for_interval(base_diat_delta, base_chrom_delta)
        open_fifths = _parse_int_text(first_key_el.find("./fifths")) if first_key_el is not None else 0
        if open_fifths is None:
            open_fifths = 0
        first_mode_txt = _elem_full_text(first_key_el.find("./mode")).lower() if first_key_el is not None else ""
        bar0_is_keyless = bool(
            src_implied_keyless
            or (
                first_key_el is not None
                and first_key_el.find("./key-step") is None
                and open_fifths == 0
                and first_mode_txt == "none"
            )
        )
        if use_keyless_brass:
            # B9-06.1: Forced keyless brass zeroes all key signatures -> zero initial enharmonic wrap!
            open_wrap_diat = 0
        else:
            if bar0_is_keyless:
                open_proj = _ref_concert_at(0) - new_tr_fdelta
            else:
                open_proj = open_fifths + base_fifths_delta
            _, open_wrap_diat = _wrap_fifths_and_diat(open_proj)
        key_enharmonic_wrap = -12 if open_wrap_diat == 1 else (12 if open_wrap_diat == -1 else 0)

    first_bar_fifths_delta = base_fifths_delta + key_enharmonic_wrap
    # B9-06: Use LAST effective onset-0 key on staff 1 for original bar-1 fifths!
    orig_first_fifths = (_parse_int_text(first_key_el.find("./fifths")) or 0) if first_key_el is not None else 0
    actual_first_fifths: int | None = None

    notes_updated = 0
    keys_updated = 0
    # Per-staff canonical key-state machine (eliminates B9-05b.1/2, B9-08a.1/2, B9-08b.1, B9-06 by construction!)
    src_nontrad_by_staff: dict[str, bool] = {s: False for s in staff_ids}
    src_fifths_by_staff: dict[str, int] = {s: 0 for s in staff_ids}
    src_keyless_by_staff: dict[str, bool] = {s: bool(src_implied_keyless) for s in staff_ids}
    out_fifths_by_staff: dict[str, int] = {s: 0 for s in staff_ids}
    init_wrap = 1 if key_enharmonic_wrap == -12 else (-1 if key_enharmonic_wrap == 12 else 0)
    wrap_diat_by_staff: dict[str, int] = {s: init_wrap for s in staff_ids}
    key_wrap_by_id: dict[int, int] = {}

    cur_written_diat_delta = base_diat_delta + init_wrap
    cur_written_chrom_delta = base_chrom_delta
    cur_concert_live_tr: tuple[int, int] = (0, 0)
    oct_ch = int(new_chrom / 12) if abs(new_chrom) >= 12 else 0
    rem_chrom = new_chrom - oct_ch * 12
    rem_diat = new_diat - oct_ch * 7

    def _key_target_staves(k_el: etree._Element) -> list[str]:
        raw_kn = k_el.get("number")
        if raw_kn is None:
            return list(staff_ids)
        kn = _norm_staff_num(raw_kn)
        # B9-05b.1a: Normalize positive integer staff numbers (e.g. "02" -> "2") and NEVER broadcast unknown numbers!
        return [kn] if (kn is not None and kn in src_fifths_by_staff) else []

    def _sync_key_cancel_and_octaves(key_el: etree._Element, prev_out_f: int | None, new_f: int) -> None:
        """Sync `<cancel>` against previous actual output fifths & prune stale `<key-octave>` (B9-05c.1)."""
        for ko in list(key_el.findall("./key-octave")):
            key_el.remove(ko)
        c_el = key_el.find("./cancel")
        if c_el is not None:
            if prev_out_f is None or prev_out_f == 0 or prev_out_f == new_f:
                key_el.remove(c_el)
            else:
                _set_clean_text(c_el, str(prev_out_f))

    def _apply_key_element(key_el: etree._Element, m_idx_cur: int, *, is_opening: bool, onset_q: Fraction = Fraction(0)) -> bool:
        """Process a single `<key>` element updating per-staff source & output state. Returns True if concert key restored."""
        nonlocal keys_updated, actual_first_fifths, cur_written_diat_delta
        k_staves = _key_target_staves(key_el)
        if key_el.find("./key-step") is not None:
            for s in k_staves:
                src_nontrad_by_staff[s] = True
                src_keyless_by_staff[s] = False
                wrap_diat_by_staff[s] = 0
            key_wrap_by_id[id(key_el)] = 0
            return False

        f_el = key_el.find("./fifths")
        mode_el = key_el.find("./mode")
        f_parsed = _parse_int_text(f_el)
        mode_txt = _elem_full_text(mode_el).lower()
        orig_f = f_parsed if f_parsed is not None else 0
        key_is_open_none = (orig_f == 0 and mode_txt == "none")
        prev_out_f = out_fifths_by_staff.get(k_staves[0], 0) if (k_staves and (m_idx_cur > 0 or not is_opening)) else None
        for s in k_staves:
            src_nontrad_by_staff[s] = False
            src_fifths_by_staff[s] = orig_f

        if is_concert_score:
            if src_implied_keyless or key_is_open_none:
                ref_cf = _ref_concert_at(m_idx_cur, onset_q)
                changed = False
                if f_el is not None:
                    if orig_f != ref_cf or f_parsed is None:
                        _set_clean_text(f_el, str(ref_cf))
                        changed = True
                else:
                    f_el = etree.Element("fifths")
                    f_el.text = str(ref_cf)
                    key_el.insert(0, f_el)
                    changed = True
                if mode_el is not None and mode_txt == "none":
                    key_el.remove(mode_el)
                    changed = True
                if changed:
                    _sync_key_cancel_and_octaves(key_el, prev_out_f, ref_cf)
                    keys_updated += 1
                for s in k_staves:
                    src_keyless_by_staff[s] = True
                    out_fifths_by_staff[s] = ref_cf
                if m_idx_cur == 0 and is_opening and "1" in k_staves:
                    actual_first_fifths = ref_cf
                return True
            for s in k_staves:
                src_keyless_by_staff[s] = False
                out_fifths_by_staff[s] = orig_f
            if m_idx_cur == 0 and is_opening and "1" in k_staves:
                actual_first_fifths = orig_f
            return False

        # Transposed score (non-keyless target)
        if f_el is None or f_parsed is None:
            return False
        removed_mode = False
        if src_implied_keyless or key_is_open_none:
            for s in k_staves:
                src_keyless_by_staff[s] = True
            raw_f = _ref_concert_at(m_idx_cur, onset_q) - new_tr_fdelta
            if mode_el is not None and mode_txt == "none":
                key_el.remove(mode_el)
                removed_mode = True
        else:
            for s in k_staves:
                src_keyless_by_staff[s] = False
            raw_f = orig_f + base_fifths_delta
        f_val, wrap_diat = _wrap_fifths_and_diat(raw_f)
        if f_val == 0 and mode_el is not None and mode_txt == "none" and not removed_mode:
            key_el.remove(mode_el)
            removed_mode = True
        changed = (f_val != orig_f) or removed_mode
        if f_val != orig_f:
            _set_clean_text(f_el, str(f_val))
            _sync_key_cancel_and_octaves(key_el, prev_out_f, f_val)
        if changed:
            keys_updated += 1
        for s in k_staves:
            out_fifths_by_staff[s] = f_val
            wrap_diat_by_staff[s] = wrap_diat
        key_wrap_by_id[id(key_el)] = wrap_diat
        if m_idx_cur == 0 and is_opening and "1" in k_staves:
            actual_first_fifths = f_val
        cur_written_diat_delta = base_diat_delta + wrap_diat
        return False

    for m_idx, meas in enumerate(measures):
        m_leading = _leading_opening_attributes(meas)
        # B9-01b: On m_idx == 0 ALWAYS ensure a true opening <attributes> BEFORE any grace notes!
        if m_idx == 0:
            attr = _ensure_opening_attributes(meas)
            if attr not in m_leading:
                m_leading = [attr] + m_leading
        else:
            attr = m_leading[0] if m_leading else meas.find("./attributes")
        all_attrs = list(meas.findall("./attributes"))
        # B9-05b.2 & B9-08a.2b & B9-08b.2g: Split keys strictly by actual musical onset with exact onset_q!
        opening_key_evs, mid_key_evs = _collect_measure_key_events_with_onsets(meas, open_divs[m_idx])
        opening_keys = [k for _, k in opening_key_evs]

        # B23-SPLIT + B04-SUB: Scan ALL leading <attributes> for effective measure transposition BEFORE stripping!
        lead_tr = None
        lead_fp = None
        for la in m_leading:
            for cand_tr in la.findall("./transpose"):
                lead_tr = cand_tr
            for cand_fp in la.findall("./for-part/part-transpose"):
                lead_fp = cand_fp
        tr_switched = False
        if is_concert_score:
            if lead_tr is not None:
                cur_concert_live_tr = _read_transpose_el(lead_tr)
            elif lead_fp is not None:
                cur_concert_live_tr = (0, 0)
        elif m_idx > 0 and lead_tr is not None:
            cur_old_diat, cur_old_chrom = _read_transpose_el(lead_tr)
            new_b_diat = cur_old_diat - new_diat
            new_b_chrom = cur_old_chrom - new_chrom
            tr_switched = (new_b_diat != base_diat_delta) or (new_b_chrom != base_chrom_delta)
            base_diat_delta = new_b_diat
            base_chrom_delta = new_b_chrom
            base_fifths_delta = 0 if use_keyless_brass else _fifth_delta_for_interval(base_diat_delta, base_chrom_delta)
            cur_written_diat_delta = base_diat_delta
            cur_written_chrom_delta = base_chrom_delta
            if tr_switched:
                for s in staff_ids:
                    wrap_diat_by_staff[s] = 0

        # Phase 1: Apply OPENING <key> resets FIRST so a bar-2 return to traditional <key> unlocks Bb->A switch (B9-05b.2)!
        concert_restored_key = False
        opening_touched_staves: set[str] = set()
        if use_keyless_brass:
            keys_updated += _zero_measure_keys(meas, mark_mode_none=True, ensure_on_first=(m_idx == 0))
            for s in staff_ids:
                src_nontrad_by_staff[s] = False
                src_keyless_by_staff[s] = False
                out_fifths_by_staff[s] = 0
                wrap_diat_by_staff[s] = 0
            if m_idx == 0:
                actual_first_fifths = 0
            bar_open_out_fifths = dict(out_fifths_by_staff)
            bar_open_wrap_diat = dict(wrap_diat_by_staff)
            bar_open_nontrad_staves: set[str] = set()
            staves_nontrad_in_bar: set[str] = set()
        else:
            for ok_el in opening_keys:
                opening_touched_staves.update(_key_target_staves(ok_el))
                if _apply_key_element(ok_el, m_idx, is_opening=True):
                    concert_restored_key = True

            # Phase 1b: For staves WITHOUT an opening <key>, synthesize opening <key> when needed (keyless reference
            # key change even before a beat-3 mid-bar key — B9-08a.2 — OR mid-piece transposition switch — B9-08b.1)!
            pending_open_inserts: dict[str, int] = {}
            for s in staff_ids:
                if s in opening_touched_staves or src_nontrad_by_staff[s]:
                    continue
                if is_concert_score:
                    if src_keyless_by_staff[s]:
                        ref_cf = _ref_concert_at(m_idx)
                        if (m_idx == 0 and ref_cf != 0) or (m_idx > 0 and ref_cf != out_fifths_by_staff[s]):
                            pending_open_inserts[s] = ref_cf
                        out_fifths_by_staff[s] = ref_cf
                        if m_idx == 0 and s == "1" and actual_first_fifths is None:
                            actual_first_fifths = ref_cf
                        concert_restored_key = True
                    elif m_idx == 0 and s == "1" and actual_first_fifths is None:
                        actual_first_fifths = out_fifths_by_staff[s]
                else:
                    if src_keyless_by_staff[s]:
                        if m_idx == 0 or has_any_ref:
                            raw_f = _ref_concert_at(m_idx) - new_tr_fdelta
                            f_val, wrap_diat = _wrap_fifths_and_diat(raw_f)
                            if (m_idx == 0 and f_val != 0) or (m_idx > 0 and f_val != out_fifths_by_staff[s]):
                                pending_open_inserts[s] = f_val
                            out_fifths_by_staff[s] = f_val
                            wrap_diat_by_staff[s] = wrap_diat
                            cur_written_diat_delta = base_diat_delta + wrap_diat
                            if m_idx == 0 and s == "1" and actual_first_fifths is None:
                                actual_first_fifths = f_val
                    else:
                        if m_idx == 0 or tr_switched:
                            raw_f = src_fifths_by_staff[s] + base_fifths_delta
                            f_val, wrap_diat = _wrap_fifths_and_diat(raw_f)
                            if (m_idx == 0 and f_val != 0) or (m_idx > 0 and f_val != out_fifths_by_staff[s]):
                                pending_open_inserts[s] = f_val
                            out_fifths_by_staff[s] = f_val
                            wrap_diat_by_staff[s] = wrap_diat
                            cur_written_diat_delta = base_diat_delta + wrap_diat
                            if m_idx == 0 and s == "1" and actual_first_fifths is None:
                                actual_first_fifths = f_val

            if pending_open_inserts:
                open_a = attr if (m_idx == 0 and attr is not None) else _ensure_opening_attributes(meas)
                if len(pending_open_inserts) == len(staff_ids) and len(set(pending_open_inserts.values())) == 1:
                    k_el = etree.Element("key")
                    etree.SubElement(k_el, "fifths").text = str(next(iter(pending_open_inserts.values())))
                    _insert_ordered(open_a, k_el, _ATTR_ORDER)
                    keys_updated += 1
                else:
                    for s_k, f_v in sorted(pending_open_inserts.items(), key=lambda kv: int(kv[0])):
                        k_el = etree.Element("key")
                        if part_staves > 1:
                            k_el.set("number", s_k)
                        etree.SubElement(k_el, "fifths").text = str(f_v)
                        _insert_ordered(open_a, k_el, _ATTR_ORDER)
                        keys_updated += 1

            # Capture exact bar-opening output fifths, enharmonic wrap & nontrad state BEFORE mid-measure keys (B9-08a.2a!)
            bar_open_out_fifths = dict(out_fifths_by_staff)
            bar_open_wrap_diat = dict(wrap_diat_by_staff)
            bar_open_nontrad_staves = {s for s in staff_ids if src_nontrad_by_staff[s]}
            staves_nontrad_in_bar = set(bar_open_nontrad_staves)

            # Phase 2: Process mid-measure <key> changes in strict chronological `(onset, seq)` order (B9-08a.2b/B9-08b.2g!)
            for mk_onset, mk_el in mid_key_evs:
                if mk_el.find("./key-step") is not None:
                    staves_nontrad_in_bar.update(_key_target_staves(mk_el))
                if _apply_key_element(mk_el, m_idx, is_opening=False, onset_q=mk_onset):
                    concert_restored_key = True

            # Phase 3: Validate non-traditional <key-step> strictly against its OWN transposition delta (B9-05b.1b/B9-05b.2)!
            # (Never polluted by another staff's traditional key enharmonic wrap!)
            if (
                not is_concert_score
                and staves_nontrad_in_bar
                and (base_fifths_delta != 0 or base_chrom_delta != 0 or base_diat_delta != 0)
            ):
                raise ValueError(
                    f"Part {part_id!r} uses a non-traditional <key-step> key signature in measure {m_idx + 1} that cannot be "
                    f"chromatically re-keyed for '{tgt['name']}'; enable preserve_keyless_brass or convert to a standard key signature first"
                )

        # B23 / B23-CLEF: Preserve <part-clef> IN-PLACE on each owning <attributes> element, and strip stale <transpose>/<for-part> everywhere!
        emitted_opening_fp = False
        for any_a in all_attrs:
            local_preserved_fps = [
                (old_fp.get("number"), copy.deepcopy(pc))
                for old_fp in any_a.findall("./for-part")
                for pc in old_fp.findall("./part-clef")
            ]
            for old_tr in list(any_a.findall("./transpose")):
                any_a.remove(old_tr)
            for old_fp in list(any_a.findall("./for-part")):
                any_a.remove(old_fp)
            if is_concert_score and local_preserved_fps:
                numbered_map = {
                    _norm_staff_num(fp_num): pc
                    for fp_num, pc in local_preserved_fps
                    if fp_num is not None and _norm_staff_num(fp_num) is not None
                }
                unnumbered_pc = next((pc for fp_num, pc in local_preserved_fps if fp_num is None), None)
                if part_staves > 1 and numbered_map and unnumbered_pc is None:
                    emit_specs: list[tuple[str | None, etree._Element | None]] = [
                        (str(s), numbered_map.get(str(s))) for s in range(1, part_staves + 1)
                    ]
                else:
                    emit_specs = [(fp_num, pc) for fp_num, pc in local_preserved_fps]
                for fp_num, pc in emit_specs:
                    fp = etree.Element("for-part")
                    if fp_num:
                        fp.set("number", fp_num)
                    if pc is not None:
                        fp.append(pc)
                    pt = etree.SubElement(fp, "part-transpose")
                    etree.SubElement(pt, "diatonic").text = str(rem_diat)
                    etree.SubElement(pt, "chromatic").text = str(rem_chrom)
                    if oct_ch:
                        etree.SubElement(pt, "octave-change").text = str(oct_ch)
                    _insert_ordered(any_a, fp, _ATTR_ORDER)
                if any_a in m_leading:
                    emitted_opening_fp = True
            elif any_a is not attr and len(any_a) == 0 and any_a.getparent() is meas:
                meas.remove(any_a)

        # B9-01: Emit opening <transpose>/<for-part> whenever target transposes OR is horn_c (explicit 0/0),
        # while omitting redundant <for-part> on standard C instruments like clarinet_c/oboe (beta7 B23 contract)!
        if attr is not None and m_idx == 0 and (new_chrom != 0 or tgt_key == "horn_c"):
            if is_concert_score and not emitted_opening_fp:
                fp = etree.Element("for-part")
                if tgt_key == "bass_clarinet_bb":
                    st_clef = attr.find("./clef")
                    if st_clef is not None and (_elem_full_text(st_clef.find("sign")) or "").upper() == "F":
                        pc = etree.SubElement(fp, "part-clef")
                        etree.SubElement(pc, "sign").text = "G"
                        etree.SubElement(pc, "line").text = "2"
                pt = etree.SubElement(fp, "part-transpose")
                etree.SubElement(pt, "diatonic").text = str(rem_diat)
                etree.SubElement(pt, "chromatic").text = str(rem_chrom)
                if oct_ch:
                    etree.SubElement(pt, "octave-change").text = str(oct_ch)
                _insert_ordered(attr, fp, _ATTR_ORDER)
            elif not is_concert_score:
                tr = etree.Element("transpose")
                etree.SubElement(tr, "diatonic").text = str(rem_diat)
                etree.SubElement(tr, "chromatic").text = str(rem_chrom)
                if oct_ch:
                    etree.SubElement(tr, "octave-change").text = str(oct_ch)
                _insert_ordered(attr, tr, _ATTR_ORDER)

        # B04-SUB: In concert scores, materialize any stripped active live <transpose> (e.g. Piccolo +12) onto notes!
        if is_concert_score:
            if cur_concert_live_tr != (0, 0):
                live_diat, live_chrom = cur_concert_live_tr
                for note in meas.findall("./note"):
                    pitch = note.find("./pitch")
                    if pitch is None:
                        continue
                    step_el = pitch.find("./step")
                    oct_el = pitch.find("./octave")
                    if step_el is None or oct_el is None or not _elem_full_text(step_el) or not _elem_full_text(oct_el):
                        continue
                    alt_el = pitch.find("./alter")
                    alt_raw = _elem_full_text(alt_el)
                    old_alt = int(Decimal(alt_raw)) if alt_raw else 0
                    ns, na, no = _transpose_written_pitch(
                        _elem_full_text(step_el).upper(), old_alt, int(_elem_full_text(oct_el)), live_diat, live_chrom
                    )
                    if not (0 <= no <= 9):
                        raise ValueError(
                            f"Materialized concert pitch {ns}{no} for '{tgt['name']}' exceeds MusicXML 4.0 octave range 0-9"
                        )
                    step_el.clear()
                    step_el.text = ns
                    oct_el.clear()
                    oct_el.text = str(no)
                    if na != 0:
                        if alt_el is None:
                            alt_el = etree.Element("alter")
                            step_el.addnext(alt_el)
                        alt_el.clear()
                        alt_el.text = str(na)
                    elif alt_el is not None:
                        pitch.remove(alt_el)
                    notes_updated += 1
            if use_keyless_brass:
                _sync_measure_accidentals_for_key(meas, 0, start_div=open_divs[m_idx])
            elif concert_restored_key:
                _sync_measure_accidentals_for_key(
                    meas,
                    bar_open_out_fifths.get("1", 0),
                    start_div=open_divs[m_idx],
                    staff_fifths=bar_open_out_fifths,
                    initial_nontrad_staves=bar_open_nontrad_staves or None,
                )
        elif not is_concert_score:
            # Chronological onset sweep ensures mid-bar <key> wraps & nontrad segments apply ONLY from their exact onset per staff!
            cur_div_t = open_divs[m_idx] if open_divs[m_idx] > 0 else Fraction(1)
            cur_t = Fraction(0)
            last_onset = Fraction(0)
            tr_timeline: list[tuple[Fraction, int, int, tuple]] = []
            seq_t = 0
            for ch_m in meas:
                if not isinstance(ch_m.tag, str):
                    continue
                if ch_m.tag == "attributes":
                    dv_m = _parse_pos_fraction(_elem_full_text(ch_m.find("divisions")))
                    if dv_m is not None:
                        cur_div_t = dv_m
                    for k_m in ch_m.findall("./key"):
                        if id(k_m) in key_wrap_by_id:
                            tr_timeline.append(
                                (cur_t, 0, seq_t, ("key", _key_target_staves(k_m), key_wrap_by_id[id(k_m)], k_m.find("./key-step") is not None))
                            )
                            seq_t += 1
                elif ch_m.tag == "backup":
                    df_m = _parse_pos_fraction(_elem_full_text(ch_m.find("duration")))
                    if df_m is not None:
                        cur_t = max(Fraction(0), cur_t - df_m / cur_div_t)
                elif ch_m.tag == "forward":
                    df_m = _parse_pos_fraction(_elem_full_text(ch_m.find("duration")))
                    if df_m is not None:
                        cur_t += df_m / cur_div_t
                elif ch_m.tag == "note":
                    is_chord_m = ch_m.find("chord") is not None
                    onset_m = last_onset if is_chord_m else cur_t
                    if not is_chord_m:
                        last_onset = cur_t
                        if ch_m.find("grace") is None:
                            df_m = _parse_pos_fraction(_elem_full_text(ch_m.find("duration")))
                            if df_m is not None:
                                cur_t += df_m / cur_div_t
                    tr_timeline.append((onset_m, 1, seq_t, ("note", ch_m)))
                    seq_t += 1

            tr_timeline.sort(key=lambda item: (item[0], item[1], item[2]))
            cur_staff_wrap = dict(bar_open_wrap_diat)
            cur_staff_nontrad = {s: (s in bar_open_nontrad_staves) for s in staff_ids}
            for _, _, _, payload_t in tr_timeline:
                if payload_t[0] == "key":
                    for s_k in payload_t[1]:
                        cur_staff_wrap[s_k] = payload_t[2]
                        cur_staff_nontrad[s_k] = payload_t[3]
                    continue
                note = payload_t[1]
                pitch = note.find("./pitch")
                if pitch is None:
                    continue
                step_el = pitch.find("./step")
                oct_el = pitch.find("./octave")
                if step_el is None or oct_el is None or not _elem_full_text(step_el) or not _elem_full_text(oct_el):
                    continue
                # B9-05b.3: Normalize staff number (e.g. "<staff>+1</staff>" -> "1")!
                n_staff = _norm_staff_num(_elem_full_text(note.find("./staff"))) or "1"
                eff_diat = base_diat_delta + cur_staff_wrap.get(n_staff, 0)
                eff_chrom = base_chrom_delta
                # B9-05b.3: Under identity transposition (0/0) with active non-traditional key, keep exact original spelling (e.g. B###4)!
                if eff_diat == 0 and eff_chrom == 0 and cur_staff_nontrad.get(n_staff, False):
                    notes_updated += 1
                    continue
                alt_el = pitch.find("./alter")
                alt_raw = _elem_full_text(alt_el)
                old_alt = int(Decimal(alt_raw)) if alt_raw else 0
                ns, na, no = _transpose_written_pitch(
                    _elem_full_text(step_el).upper(), old_alt, int(_elem_full_text(oct_el)), eff_diat, eff_chrom
                )
                if not (0 <= no <= 9):
                    raise ValueError(
                        f"Transposed pitch {ns}{no} for '{tgt['name']}' exceeds MusicXML 4.0 octave range 0-9"
                    )
                step_el.clear()
                step_el.text = ns
                oct_el.clear()
                oct_el.text = str(no)
                if na == 0:
                    if alt_el is not None:
                        pitch.remove(alt_el)
                else:
                    if alt_el is None:
                        alt_el = etree.Element("alter")
                        step_el.addnext(alt_el)
                    alt_el.clear()
                    alt_el.text = str(na)
                notes_updated += 1
            if use_keyless_brass:
                _sync_measure_accidentals_for_key(meas, 0, start_div=open_divs[m_idx])
            else:
                _sync_measure_accidentals_for_key(
                    meas,
                    bar_open_out_fifths.get("1", 0),
                    start_div=open_divs[m_idx],
                    staff_fifths=bar_open_out_fifths,
                    initial_nontrad_staves=bar_open_nontrad_staves or None,
                )

    # B9-03d.1 & B9-03d.2: Update <part-name>/<part-abbreviation> preserving display attrs (e.g. print-object="no"),
    # and sync stale display overrides on BOTH <score-part> AND per-measure <print> (preserving print-object="yes"/"no" & page breaks)!
    sp = _find_score_part(root, part_id)
    new_abbr = tgt.get("abbr", tgt["name"])
    if sp is not None:
        pn = sp.find("./part-name")
        if pn is None:
            pn = etree.SubElement(sp, "part-name")
        _set_clean_text(pn, tgt["name"])
        pa = sp.find("./part-abbreviation")
        if pa is not None:
            _set_clean_text(pa, new_abbr)
        _sync_display_override_el(sp, "part-name-display", tgt["name"])
        _sync_display_override_el(sp, "part-abbreviation-display", new_abbr)
    for pr_el in part.findall("./measure/print"):
        _sync_display_override_el(pr_el, "part-name-display", tgt["name"])
        _sync_display_override_el(pr_el, "part-abbreviation-display", new_abbr)

    reported_fifths_delta = (
        (actual_first_fifths - orig_first_fifths)
        if actual_first_fifths is not None
        else first_bar_fifths_delta
    )
    _sanitize_musicxml40_xsd_quirks(part)
    return serialize_musicxml(root, sanitize_xsd=False), {
        "part_id": part_id,
        "old_name": old_name,
        "new_name": tgt["name"],
        "target_instrument": tgt_key,
        "written_chromatic_delta": cur_written_chrom_delta,
        "written_diatonic_delta": cur_written_diat_delta,
        "fifths_delta": reported_fifths_delta,
        "key_enharmonic_wrap": key_enharmonic_wrap,
        "notes_updated": notes_updated,
        "keys_updated": keys_updated,
    }


# ---------------------------------------------------------------------------
# 3. Woodwind & Brass Condensing (a 2 / 1. / 2.) & Exploding
# ---------------------------------------------------------------------------

def _measure_signature(measure: etree._Element) -> list[tuple[str, str, int, str]]:
    """Canonical note/rest signature for exact unison detection between two wind/brass players."""
    sig: list[tuple[str, str, int, str]] = []
    for n in measure.findall("./note"):
        if n.find("./grace") is not None:
            continue
        dur = (n.findtext("./duration") or "").strip()
        is_chord = n.find("./chord") is not None
        if n.find("./rest") is not None:
            sig.append(("R", "", 0, f"{dur}:{'c' if is_chord else 'n'}"))
        else:
            step = (n.findtext("./pitch/step") or "").strip().upper()
            alt = int(round(float((n.findtext("./pitch/alter") or "0").strip() or "0")))
            octv = int((n.findtext("./pitch/octave") or "4").strip() or "4")
            sig.append((step, str(alt), octv, f"{dur}:{'c' if is_chord else 'n'}"))
    return sig


def _measure_total_duration(measure: etree._Element) -> int:
    total = 0
    for n in measure.findall("./note"):
        if n.find("./chord") is not None or n.find("./grace") is not None:
            continue
        if (n.findtext("./voice") or "1").strip() != "1":
            continue
        try:
            total += int((n.findtext("./duration") or "0").strip())
        except ValueError:
            pass
    return total


def _make_words_direction(text: str, placement: str = "above") -> etree._Element:
    d = etree.Element("direction", placement=placement)
    dt = etree.SubElement(d, "direction-type")
    w = etree.SubElement(dt, "words")
    w.set("font-weight", "bold")
    w.text = text
    return d


def _clone_voice_notes(
    measure: etree._Element, voice_id: str, stem_dir: str | None, *, dur_scale: int = 1
) -> list[etree._Element]:
    _BEFORE_VOICE = {"grace", "cue", "chord", "pitch", "unpitched", "rest", "duration", "tie", "instrument", "footnote", "level"}
    out: list[etree._Element] = []
    for n in measure.findall("./note"):
        nc = copy.deepcopy(n)
        if dur_scale != 1:
            d_el = nc.find("./duration")
            if d_el is not None and d_el.text and d_el.text.strip().isdigit():
                d_el.text = str(int(d_el.text.strip()) * dur_scale)
        v_el = nc.find("./voice")
        if v_el is None:
            v_el = etree.Element("voice")
            idx = 0
            for idx_c, ch in enumerate(nc):
                if ch.tag in _BEFORE_VOICE:
                    idx = idx_c + 1
            nc.insert(idx, v_el)
        v_el.text = voice_id
        if stem_dir and nc.find("./rest") is None:
            st = nc.find("./stem")
            if st is None:
                st = etree.Element("stem")
                pos = len(nc)
                for idx_c, ch in enumerate(nc):
                    if ch.tag in ("notehead", "staff", "beam", "notations", "lyric"):
                        pos = idx_c
                        break
                nc.insert(pos, st)
            st.text = stem_dir
        out.append(nc)
    return out


def _single_voice_duration(notes: list[etree._Element]) -> int:
    total = 0
    for n in notes:
        if n.find("./grace") is not None or n.find("./chord") is not None:
            continue
        d = (n.findtext("./duration") or "").strip()
        if d.isdigit():
            total += int(d)
    return total


def condense_wind_parts(
    xml_bytes: bytes,
    part_id_1: str,
    part_id_2: str,
    *,
    combined_name: str = "",
) -> tuple[bytes, dict]:
    """Condense two same-transposition single-voice wind/brass parts onto a shared orchestral staff."""
    if not part_id_1 or not part_id_2 or part_id_1 == part_id_2:
        raise ValueError("Two distinct part IDs are required for wind/brass condensing")
    root = parse_musicxml(xml_bytes)
    p1 = _find_part(root, part_id_1)
    p2 = _find_part(root, part_id_2)
    if p1 is None or p2 is None:
        raise ValueError(f"Parts {part_id_1!r} and {part_id_2!r} must both exist in the score")

    tr1_all = [_read_transpose_el(t) for t in p1.findall(".//attributes/transpose")] or [(0, 0)]
    tr2_all = [_read_transpose_el(t) for t in p2.findall(".//attributes/transpose")] or [(0, 0)]
    if len(set(tr1_all)) > 1 or len(set(tr2_all)) > 1 or tr1_all[0] != tr2_all[0]:
        raise ValueError(f"Cannot condense parts with different or changing transpositions: {tr1_all[0]} vs {tr2_all[0]}")

    m1_list = p1.findall("./measure")
    m2_list = p2.findall("./measure")
    if len(m1_list) != len(m2_list):
        raise ValueError(f"Measure count mismatch between {part_id_1} ({len(m1_list)}) and {part_id_2} ({len(m2_list)})")

    for idx_m, (m1, m2) in enumerate(zip(m1_list, m2_list), start=1):
        v1s = {(n.findtext("./voice") or "1").strip() for n in m1.findall("./note")}
        v2s = {(n.findtext("./voice") or "1").strip() for n in m2.findall("./note")}
        if len(v1s) > 1 or len(v2s) > 1 or m1.find("./backup") is not None or m2.find("./backup") is not None:
            raise ValueError(f"Measure {idx_m} already has multiple voices; split or simplify before condensing")

    name1 = _get_part_name(root, part_id_1)
    name2 = _get_part_name(root, part_id_2)
    final_name = combined_name.strip() or f"{name1} & {name2}"

    a2_bars = solo1_bars = solo2_bars = div_bars = 0
    last_label = ""
    div1 = 1
    div2 = 1
    emitted_div: int | None = None
    for m1, m2 in zip(m1_list, m2_list):
        d1_txt = m1.findtext("./attributes/divisions")
        if d1_txt and d1_txt.strip().isdigit():
            div1 = max(1, int(d1_txt.strip()))
        d2_txt = m2.findtext("./attributes/divisions")
        if d2_txt and d2_txt.strip().isdigit():
            div2 = max(1, int(d2_txt.strip()))
        common_div = math.lcm(div1, div2)
        scale1 = common_div // div1
        scale2 = common_div // div2

        orig_attrib = dict(m1.attrib)
        r1 = _is_whole_rest_measure(m1)
        r2 = _is_whole_rest_measure(m2)
        s1 = _measure_signature(m1)
        s2 = _measure_signature(m2)
        left_barlines = [
            copy.deepcopy(ch) for ch in m1
            if ch.tag == "barline" and (ch.get("location") or "").strip().lower() == "left"
        ]
        kept_head = left_barlines + [copy.deepcopy(ch) for ch in m1 if ch.tag in ("print", "attributes")]
        raw_div_els = [
            d for el in kept_head if el.tag == "attributes" for d in el.findall("./divisions")
        ]
        raw_div_mismatch = any((d.text or "").strip() != str(common_div) for d in raw_div_els)
        if emitted_div is None or common_div != emitted_div or raw_div_mismatch:
            if raw_div_els:
                for dv_el in raw_div_els:
                    dv_el.text = str(common_div)
            else:
                attr_head = next((el for el in kept_head if el.tag == "attributes"), None)
                if attr_head is None:
                    attr_head = etree.Element("attributes")
                    kept_head.append(attr_head)
                dv_el = etree.Element("divisions")
                _insert_ordered(attr_head, dv_el, _ATTR_ORDER)
                dv_el.text = str(common_div)
            emitted_div = common_div
        kept_dirs1 = [copy.deepcopy(ch) for ch in m1 if ch.tag == "direction"]
        kept_dirs2 = [copy.deepcopy(ch) for ch in m2 if ch.tag == "direction"]
        kept_tail = [
            copy.deepcopy(ch) for ch in m1
            if ch.tag == "barline" and (ch.get("location") or "").strip().lower() != "left"
        ]
        v1_notes = _clone_voice_notes(m1, "1", None, dur_scale=scale1)
        v1_up = _clone_voice_notes(m1, "1", "up", dur_scale=scale1)
        v2_dn = _clone_voice_notes(m2, "2", "down", dur_scale=scale2)
        dur1 = _single_voice_duration(v1_up)

        m1.clear()
        for k, v in orig_attrib.items():
            m1.set(k, v)
        for el in kept_head:
            m1.append(el)

        if r1 and r2:
            for el in kept_dirs1:
                m1.append(el)
            for n in v1_notes:
                m1.append(n)
        elif not r1 and not r2 and s1 == s2 and scale1 == scale2:
            if last_label != "a 2":
                m1.append(_make_words_direction("a 2"))
                last_label = "a 2"
            for el in kept_dirs1:
                m1.append(el)
            for n in v1_notes:
                m1.append(n)
            a2_bars += 1
        elif not r1 and r2:
            if last_label != "1.":
                m1.append(_make_words_direction("1."))
                last_label = "1."
            for el in kept_dirs1:
                m1.append(el)
            for n in v1_notes:
                m1.append(n)
            solo1_bars += 1
        elif r1 and not r2:
            if last_label != "2.":
                m1.append(_make_words_direction("2."))
                last_label = "2."
            for el in kept_dirs2 or kept_dirs1:
                m1.append(el)
            for n in _clone_voice_notes(m2, "1", None, dur_scale=scale2):
                m1.append(n)
            solo2_bars += 1
        else:
            last_label = "div"
            for el in kept_dirs1:
                m1.append(el)
            for n in v1_up:
                m1.append(n)
            if dur1 > 0:
                bk = etree.Element("backup")
                etree.SubElement(bk, "duration").text = str(dur1)
                m1.append(bk)
            for n in v2_dn:
                m1.append(n)
            div_bars += 1

        for el in kept_tail:
            m1.append(el)

    pl = root.find("./part-list")
    if pl is not None:
        sp1 = _find_score_part(root, part_id_1)
        if sp1 is not None:
            pn = sp1.find("./part-name")
            if pn is None:
                pn = etree.SubElement(sp1, "part-name")
            pn.text = final_name
        sp2 = _find_score_part(root, part_id_2)
        if sp2 is not None:
            pl.remove(sp2)
    root.remove(p2)

    _sanitize_musicxml40_xsd_quirks(p1)
    return serialize_musicxml(root, sanitize_xsd=False), {
        "kept_part_id": part_id_1,
        "removed_part_id": part_id_2,
        "combined_name": final_name,
        "a2_bars": a2_bars,
        "solo1_bars": solo1_bars,
        "solo2_bars": solo2_bars,
        "two_voice_bars": div_bars,
    }


def _make_whole_measure_rest(duration_val: int) -> etree._Element:
    n = etree.Element("note")
    etree.SubElement(n, "rest", measure="yes")
    etree.SubElement(n, "duration").text = str(max(1, duration_val))
    etree.SubElement(n, "voice").text = "1"
    return n


def explode_condensed_part(
    xml_bytes: bytes,
    part_id: str,
    *,
    name_1: str = "",
    name_2: str = "",
) -> tuple[bytes, dict]:
    """Explode a shared condensed wind/brass staff (`a 2`, `1.`, `2.`, dual voices, or dyads) into 2 separate player parts."""
    root = parse_musicxml(xml_bytes)
    part = _find_part(root, part_id)
    if part is None:
        raise ValueError(f"Part {part_id!r} not found")

    orig_name = _get_part_name(root, part_id)
    base_clean = orig_name.split("&")[0].strip() if "&" in orig_name else orig_name
    label1 = name_1.strip() or f"{base_clean} 1"
    label2 = name_2.strip() or f"{base_clean} 2"

    # Allocate unique new part ID
    existing_ids = {p.get("id", "") for p in root.findall("./part")}
    new_pid = f"{part_id}_2"
    suffix = 2
    while new_pid in existing_ids:
        suffix += 1
        new_pid = f"{part_id}_{suffix}"

    part2 = copy.deepcopy(part)
    part2.set("id", new_pid)

    mode = "a 2"  # Running player state across measures ("a 2" | "1." | "2.")
    split_two_voice = 0
    split_a2 = 0
    split_solo = 0
    cur_div = 1
    cur_beats = 4
    cur_beat_type = 4

    for m1, m2 in zip(part.findall("./measure"), part2.findall("./measure")):
        d_txt = m1.findtext("./attributes/divisions")
        if d_txt and d_txt.strip().isdigit():
            cur_div = max(1, int(d_txt.strip()))
        b_txt = m1.findtext("./attributes/time/beats")
        bt_txt = m1.findtext("./attributes/time/beat-type")
        if b_txt and b_txt.strip().isdigit() and bt_txt and bt_txt.strip().isdigit():
            cur_beats = max(1, int(b_txt.strip()))
            cur_beat_type = max(1, int(bt_txt.strip()))
        meter_dur = max(1, int(round(cur_div * cur_beats * 4 / cur_beat_type)))

        for w in m1.findall(".//direction-type/words"):
            txt = (w.text or "").strip().lower()
            if txt in ("a 2", "a2", "unis.", "unison"):
                mode = "a 2"
            elif txt in ("1.", "1", "i.", "solo 1"):
                mode = "1."
            elif txt in ("2.", "2", "ii.", "solo 2"):
                mode = "2."

        notes = m1.findall("./note")
        voices = sorted(
            {(n.findtext("./voice") or "1").strip() for n in notes},
            key=lambda v: (0, int(v)) if v.isdigit() else (1, v),
        )
        dur_m = _measure_total_duration(m1) or meter_dur

        for target_m in (m1, m2):
            for d in list(target_m.findall("./direction")):
                w = d.find("./direction-type/words")
                if w is not None and (w.text or "").strip().lower() in ("a 2", "a2", "1.", "2."):
                    target_m.remove(d)

        if len(voices) >= 2:
            v1_id, v2_id = voices[0], voices[1]
            for target_m, keep_v in ((m1, v1_id), (m2, v2_id)):
                for ch in list(target_m):
                    if ch.tag == "note":
                        if (ch.findtext("./voice") or "1").strip() == keep_v:
                            vel = ch.find("./voice")
                            if vel is not None:
                                vel.text = "1"
                            st = ch.find("./stem")
                            if st is not None:
                                ch.remove(st)
                        else:
                            target_m.remove(ch)
                    elif ch.tag == "forward":
                        fv = (ch.findtext("./voice") or "").strip()
                        fd = (ch.findtext("./duration") or "").strip()
                        if fv == keep_v and fd.isdigit() and int(fd) > 0:
                            rn = etree.Element("note")
                            etree.SubElement(rn, "rest")
                            etree.SubElement(rn, "duration").text = fd
                            etree.SubElement(rn, "voice").text = "1"
                            target_m.replace(ch, rn)
                        else:
                            target_m.remove(ch)
                    elif ch.tag == "backup":
                        target_m.remove(ch)
            split_two_voice += 1
            mode = "a 2"
        elif mode == "1.":
            for ch in list(m2):
                if ch.tag in ("note", "backup", "forward"):
                    m2.remove(ch)
            insert_pos = len(m2)
            for idx_c, ch in enumerate(m2):
                if ch.tag == "barline":
                    insert_pos = idx_c
                    break
            m2.insert(insert_pos, _make_whole_measure_rest(dur_m))
            split_solo += 1
        elif mode == "2.":
            for ch in list(m1):
                if ch.tag in ("note", "backup", "forward"):
                    m1.remove(ch)
            insert_pos = len(m1)
            for idx_c, ch in enumerate(m1):
                if ch.tag == "barline":
                    insert_pos = idx_c
                    break
            m1.insert(insert_pos, _make_whole_measure_rest(dur_m))
            split_solo += 1
        else:
            # Unison / `a 2`: both players receive the music identically
            split_a2 += 1

    # Insert part2 into <part-list> and score body right after part_id (remapping XML IDs!)
    pl = root.find("./part-list")
    if pl is not None:
        sp1 = _find_score_part(root, part_id)
        if sp1 is not None:
            pn1 = sp1.find("./part-name")
            if pn1 is None:
                pn1 = etree.SubElement(sp1, "part-name")
            pn1.text = label1
            sp2 = copy.deepcopy(sp1)
            sp2.set("id", new_pid)
            id_map: dict[str, str] = {}
            for idx_i, si in enumerate(sp2.findall("./score-instrument"), start=1):
                old_id = si.get("id")
                new_id = f"{new_pid}-I{idx_i}"
                if old_id:
                    id_map[old_id] = new_id
                si.set("id", new_id)
            for tag_name in ("midi-device", "midi-instrument"):
                for el in sp2.findall(f"./{tag_name}"):
                    old_id = el.get("id")
                    if old_id and old_id in id_map:
                        el.set("id", id_map[old_id])
            if id_map:
                for inst_ref in part2.findall(".//instrument"):
                    old_ref = inst_ref.get("id")
                    if old_ref in id_map:
                        inst_ref.set("id", id_map[old_ref])
            pn2 = sp2.find("./part-name")
            if pn2 is not None:
                pn2.text = label2
            pl.insert(list(pl).index(sp1) + 1, sp2)
    root.insert(list(root).index(part) + 1, part2)

    _sanitize_musicxml40_xsd_quirks(part)
    _sanitize_musicxml40_xsd_quirks(part2)
    return serialize_musicxml(root, sanitize_xsd=False), {
        "part1_id": part_id,
        "part2_id": new_pid,
        "part1_name": label1,
        "part2_name": label2,
        "two_voice_bars": split_two_voice,
        "a2_bars": split_a2,
        "solo_bars": split_solo,
    }


# ---------------------------------------------------------------------------
# 4. OMR Scan Measure Bounding-Box Mapper (Red-Box Linkage)
# ---------------------------------------------------------------------------

def detect_staff_bands_normalized(image_path: Path | str) -> list[tuple[float, float]]:
    """Fast horizontal ink-projection detector returning normalized `(y0, y1)` staff bands in `0.0..1.0`."""
    with Image.open(image_path) as raw_im:
        im = raw_im.convert("L")
        w, h = im.size
        if w < 16 or h < 16:
            return [(0.08, 0.92)]
        dw = min(320, w)
        dh = min(640, h)
        small = im.resize((dw, dh), Image.Resampling.BILINEAR)
    px = small.load()
    row_dark = []
    for y in range(dh):
        dark = 0
        for x in range(dw):
            if px[x, y] < 195:
                dark += 1
        row_dark.append(dark / dw)

    thresh = max(0.03, (sum(row_dark) / dh) * 0.65)
    bands: list[tuple[int, int]] = []
    in_band = False
    start = 0
    for y, val in enumerate(row_dark):
        if val >= thresh and not in_band:
            in_band = True
            start = y
        elif val < thresh and in_band:
            if y - start >= max(4, int(dh * 0.015)):
                bands.append((start, y))
            in_band = False
    if in_band and dh - start >= max(4, int(dh * 0.015)):
        bands.append((start, dh - 1))

    # Merge tiny vertical gaps (< 2.5% page height) inside the same staff/system
    merged: list[tuple[int, int]] = []
    gap_lim = max(4, int(dh * 0.025))
    for y0, y1 in bands:
        if merged and y0 - merged[-1][1] <= gap_lim:
            merged[-1] = (merged[-1][0], y1)
        else:
            merged.append((y0, y1))

    if not merged:
        return [(0.08, 0.92)]
    pad = max(2, int(dh * 0.015))
    return [(max(0.0, (y0 - pad) / dh), min(1.0, (y1 + pad) / dh)) for y0, y1 in merged]


def attach_scan_measure_bboxes(
    measure_confidence: list[dict],
    page_images: list[Path | str],
    *,
    page_starts: list[int] | None = None,
) -> list[dict]:
    """Attach normalized `page` (0-based) and `bbox` (`[x0, y0, x1, y1]` in `0..1`) to every measure entry."""
    if not measure_confidence or not page_images:
        return measure_confidence

    bands_per_page: list[list[tuple[float, float]]] = []
    for p in page_images:
        try:
            bands_per_page.append(detect_staff_bands_normalized(p))
        except Exception:
            bands_per_page.append([(0.08, 0.92)])

    n_pages = len(bands_per_page)
    starts = page_starts if (page_starts and len(page_starts) == n_pages) else None

    # Group items by `(page_idx, staff_index)` so measures distribute horizontally across each staff line
    enriched: list[dict] = [dict(item) for item in measure_confidence]
    groups: dict[tuple[int, int], list[dict]] = {}
    for idx, item in enumerate(enriched):
        if isinstance(item.get("bbox"), list) and len(item["bbox"]) == 4:
            continue
        raw_bp = item.get("bar_position")
        if raw_bp is not None:
            try:
                bar_pos = int(raw_bp)
            except (TypeError, ValueError):
                bar_pos = idx + 1
        else:
            bar_pos = idx + 1
        if item.get("page") is not None:
            p_idx = max(0, min(n_pages - 1, int(item["page"])))
        elif starts:
            p_idx = 0
            for pi, st_bar in enumerate(starts):
                if bar_pos >= int(st_bar):
                    p_idx = pi
        else:
            p_idx = min(n_pages - 1, int(idx * n_pages / max(1, len(enriched))))
        item["page"] = p_idx
        s_idx = int(item.get("staff_index") or 0)
        groups.setdefault((p_idx, s_idx), []).append(item)

    page_staff_ranks: dict[int, dict[int, int]] = {}
    for p_idx in range(n_pages):
        s_keys = sorted({k[1] for k in groups if k[0] == p_idx})
        page_staff_ranks[p_idx] = {s_val: rank for rank, s_val in enumerate(s_keys)}

    for (p_idx, s_idx), items in groups.items():
        bands = bands_per_page[p_idx]
        local_s = page_staff_ranks[p_idx].get(s_idx, 0)
        if local_s < len(bands):
            y0, y1 = bands[local_s]
        else:
            n_staves = max(1, len(page_staff_ranks[p_idx]))
            band_h = 0.84 / n_staves
            y0 = 0.08 + local_s * band_h
            y1 = min(0.96, y0 + band_h * 0.85)
        n_m = max(1, len(items))
        x_left, x_right = 0.06, 0.95
        span = (x_right - x_left) / n_m
        for mi, it in enumerate(items):
            bx0 = round(x_left + mi * span, 4)
            bx1 = round(min(0.98, bx0 + span), 4)
            it["bbox"] = [bx0, round(y0, 4), bx1, round(y1, 4)]

    return enriched


# ---------------------------------------------------------------------------
# 5. Smart Page-Turn Optimizer (v0.9.1 — Recto Odd-Page Rest Alignment + V.S.)
# ---------------------------------------------------------------------------

_PAGE_SLOTS_BY_PRESET: dict[str, int] = {
    "a4": 36,
    "b4": 44,
    "concert_9x12": 40,
    "symphony_10x13": 48,
}


def _bar_visual_slots(measure: etree._Element, in_multirest_tail: bool) -> float:
    """Estimate horizontal visual slots occupied by one measure (accounting for multi-rest compression)."""
    if in_multirest_tail:
        return 0.0
    mr_txt = measure.findtext("./attributes/measure-style/multiple-rest")
    if mr_txt and mr_txt.strip().isdigit() and int(mr_txt.strip()) >= 2:
        return 1.6
    notes = [n for n in measure.findall("./note") if n.find("./chord") is None and n.find("./grace") is None]
    if len(notes) >= 12:
        return 1.45
    if len(notes) >= 8:
        return 1.2
    return 1.0


def _trailing_rest_beats(measure: etree._Element, divisions: int) -> float:
    """Compute consecutive trailing silence (in quarter-note beats) across ALL voices and staves."""
    if divisions <= 0:
        divisions = 1
    cursor = 0
    max_tick = 0
    last_sound_end = 0
    last_note_dur = 0
    has_any_item = False
    for ch in measure:
        tag = ch.tag
        if tag == "note":
            if ch.find("./grace") is not None:
                continue
            has_any_item = True
            d_txt = (ch.findtext("./duration") or "").strip()
            dur = int(d_txt) if d_txt.isdigit() else 0
            if ch.find("./chord") is not None:
                start = max(0, cursor - last_note_dur)
                end = start + dur
            else:
                start = cursor
                end = cursor + dur
                cursor = end
                last_note_dur = dur
            if end > max_tick:
                max_tick = end
            if ch.find("./rest") is None and ch.find("./cue") is None:
                if end > last_sound_end:
                    last_sound_end = end
        elif tag == "backup":
            d_txt = (ch.findtext("./duration") or "").strip()
            dur = int(d_txt) if d_txt.isdigit() else 0
            cursor = max(0, cursor - dur)
            last_note_dur = 0
        elif tag == "forward":
            d_txt = (ch.findtext("./duration") or "").strip()
            dur = int(d_txt) if d_txt.isdigit() else 0
            cursor += dur
            if cursor > max_tick:
                max_tick = cursor
            last_note_dur = 0
    if not has_any_item or max_tick <= 0:
        return 0.0
    return max(0, max_tick - last_sound_end) / float(divisions)


def _is_vs_direction(el: etree._Element) -> bool:
    if el.tag != "direction":
        return False
    words = [((w.text or "").strip().upper()) for w in el.findall(".//words")]
    return words == ["V.S."] or words == ["V. S."]


def _make_vs_direction() -> etree._Element:
    d = etree.Element("direction", placement="below")
    dt = etree.SubElement(d, "direction-type")
    w = etree.SubElement(dt, "words")
    w.set("font-style", "italic")
    w.set("font-weight", "bold")
    w.set("halign", "right")
    w.text = "V.S."
    return d


def _set_measure_new_page(measure: etree._Element) -> None:
    p_el = measure.find("./print")
    if p_el is not None:
        p_el.set("new-page", "yes")
        return
    p_el = etree.Element("print")
    p_el.set("new-page", "yes")
    insert_idx = 0
    for idx, ch in enumerate(measure):
        if ch.tag == "barline" and (ch.get("location") or "").strip().lower() == "left":
            insert_idx = idx + 1
        else:
            break
    measure.insert(insert_idx, p_el)


def _insert_vs_before_right_barline(measure: etree._Element) -> None:
    vs_el = _make_vs_direction()
    insert_idx = len(measure)
    for idx in range(len(measure) - 1, -1, -1):
        ch = measure[idx]
        if ch.tag == "barline" and (ch.get("location") or "").strip().lower() != "left":
            insert_idx = idx
        else:
            break
    measure.insert(insert_idx, vs_el)


def _optimize_page_turns_tree(
    root: etree._Element,
    *,
    preset: str = "b4",
    target_bars_per_page: int | None = None,
    turn_window_bars: int = 8,
    insert_vs_warnings: bool = True,
    consolidate_multirests: bool = True,
    start_page_number: int = 1,
) -> dict:
    """In-place tree implementation of `optimize_page_turns` (eliminates redundant serialize/re-parse)."""
    key = (preset or "b4").strip().lower()
    if key not in CONCERT_PAPER_PRESETS:
        raise ValueError(f"Unsupported paper preset {preset!r}; expected one of {sorted(CONCERT_PAPER_PRESETS)}")
    win = max(2, min(20, int(turn_window_bars)))
    start_pg = max(1, int(start_page_number))

    layout_meta = _apply_concert_page_layout_tree(
        root, preset=key, consolidate_multirests=consolidate_multirests, start_page_number=start_pg
    )
    parts = root.findall("./part")
    if not parts:
        raise ValueError("Score contains no parts")

    part_measures = [p.findall("./measure") for p in parts]
    n_bars = min(len(ms) for ms in part_measures)
    if n_bars == 0:
        raise ValueError("Score contains no measures")

    # Clear prior page breaks (including blank-page / page-number) and V.S. directions for strict idempotency
    for ms in part_measures:
        for m in ms:
            for p_el in list(m.findall("./print")):
                for attr_name in ("new-page", "blank-page", "page-number"):
                    if attr_name in p_el.attrib:
                        del p_el.attrib[attr_name]
                if not p_el.attrib and len(p_el) == 0:
                    m.remove(p_el)
            for d_el in list(m.findall("./direction")):
                if _is_vs_direction(d_el):
                    m.remove(d_el)

    ref_ms = part_measures[0][:n_bars]
    # Map consolidated multi-measure rest spans across ALL parts so no part's multi-rest is ever split!
    forbidden_interior: set[int] = set()
    multirest_end_spans: dict[int, int] = {}
    in_tail: list[bool] = [False] * n_bars
    for p_idx, ms in enumerate(part_measures):
        for i in range(n_bars):
            mr_txt = ms[i].findtext("./attributes/measure-style/multiple-rest")
            if mr_txt and mr_txt.strip().isdigit():
                span = int(mr_txt.strip())
                if span >= 2:
                    end_i = min(n_bars - 1, i + span - 1)
                    for k in range(i, end_i):
                        forbidden_interior.add(k)
                    multirest_end_spans[end_i] = max(multirest_end_spans.get(end_i, 0), span)
                    if p_idx == 0 and len(parts) == 1:
                        for k in range(i + 1, end_i + 1):
                            in_tail[k] = True

    # Compute per-bar visual slots and page-turn suitability score across all parts
    slots: list[float] = [_bar_visual_slots(ref_ms[i], in_tail[i]) for i in range(n_bars)]
    divs_per_part = [1] * len(parts)
    bar_turn_score: list[int] = [0] * n_bars
    bar_turn_reason: list[str] = ["none"] * n_bars

    for i in range(n_bars):
        all_whole_rest = True
        min_trailing = 999.0
        has_double_bar = False
        next_has_rehearsal = False
        for p_idx, ms in enumerate(part_measures):
            m = ms[i]
            d_txt = m.findtext("./attributes/divisions")
            if d_txt and d_txt.strip().isdigit():
                divs_per_part[p_idx] = max(1, int(d_txt.strip()))
            if not _is_whole_rest_measure(m):
                all_whole_rest = False
            tr = _trailing_rest_beats(m, divs_per_part[p_idx])
            if tr < min_trailing:
                min_trailing = tr
            for bl in m.findall("./barline"):
                if (bl.get("location") or "right").strip().lower() != "left":
                    bs = (bl.findtext("./bar-style") or "").strip().lower()
                    if bs in ("light-light", "light-heavy", "heavy-light"):
                        has_double_bar = True
            if i + 1 < n_bars and ms[i + 1].find(".//rehearsal") is not None:
                next_has_rehearsal = True

        # Never break strictly inside ANY part's consolidated multi-rest span
        if i in forbidden_interior:
            bar_turn_score[i] = -1
            bar_turn_reason[i] = "inside_multirest"
        elif i in multirest_end_spans and all_whole_rest:
            bar_turn_score[i] = 100
            bar_turn_reason[i] = f"multirest_{multirest_end_spans[i]}"
        elif all_whole_rest:
            bar_turn_score[i] = 95 if (i > 0 and bar_turn_score[i - 1] >= 85) else 85
            bar_turn_reason[i] = "whole_rest"
        elif min_trailing >= 2.0:
            bar_turn_score[i] = 60
            bar_turn_reason[i] = "trailing_rest_2b"
        elif min_trailing >= 1.0:
            bar_turn_score[i] = 40
            bar_turn_reason[i] = "trailing_rest_1b"
        elif has_double_bar or next_has_rehearsal:
            bar_turn_score[i] = 20
            bar_turn_reason[i] = "section_boundary"
        else:
            bar_turn_score[i] = 0
            bar_turn_reason[i] = "active_music"

    if target_bars_per_page is not None:
        if int(target_bars_per_page) < 4:
            raise ValueError("target_bars_per_page must be >= 4")
        page_capacity = float(int(target_bars_per_page))
    else:
        base_cap = float(_PAGE_SLOTS_BY_PRESET.get(key, 44))
        if len(parts) == 1:
            page_capacity = base_cap
        else:
            staves_per_page = max(8.0, base_cap / 4.0)
            sys_per_page = max(1, int(round(staves_per_page / len(parts))))
            page_capacity = max(4.0, float(sys_per_page * 5))

    # Cap search window relative to page capacity so dense full scores never overflow a page
    eff_win = min(win, max(1, int(page_capacity * 0.4)))

    turn_events: list[dict] = []
    odd_turns_total = 0
    rest_aligned_turns = 0
    vs_warnings_added = 0

    cur_start = 0
    page_num = start_pg
    while cur_start < n_bars:
        # Advance across visual slots to find natural page end
        acc = 0.0
        nat_end = cur_start
        while nat_end < n_bars and (acc < page_capacity or nat_end == cur_start):
            acc += slots[nat_end]
            nat_end += 1
        nat_last = nat_end - 1
        if nat_last >= n_bars - 1:
            break  # Remaining bars fit on this final page

        # Snap out of any part's consolidated multi-rest interior
        while nat_last < n_bars - 1 and nat_last in forbidden_interior:
            nat_last += 1
        if nat_last >= n_bars - 1:
            break

        if page_num % 2 == 1:
            # Odd (Recto) page: physical page turn REQUIRED -> search [nat_last - eff_win, nat_last + eff_win]
            odd_turns_total += 1
            lo = max(cur_start + 1, nat_last - eff_win)
            hi = min(n_bars - 2, nat_last + eff_win)
            best_idx = nat_last
            best_rank: tuple[int, int] = (-999, -999)
            for cand in range(lo, hi + 1):
                sc = bar_turn_score[cand]
                if sc < 0:
                    continue
                dist_pen = -abs(cand - nat_last)
                rank = (sc, dist_pen)
                if rank > best_rank:
                    best_rank = rank
                    best_idx = cand

            # Apply synchronized `<print new-page="yes"/>` on `best_idx + 1` across ALL parts
            for ms in part_measures:
                _set_measure_new_page(ms[best_idx + 1])

            vs_added = False
            if bar_turn_score[best_idx] >= 40:
                rest_aligned_turns += 1
            elif bar_turn_score[best_idx] == 0 and insert_vs_warnings:
                for ms in part_measures:
                    _insert_vs_before_right_barline(ms[best_idx])
                vs_warnings_added += 1
                vs_added = True

            bar_lbl = (ref_ms[best_idx].get("number") or str(best_idx + 1)).strip()
            turn_events.append({
                "page": page_num,
                "after_measure": bar_lbl,
                "after_bar_position": best_idx + 1,
                "score": bar_turn_score[best_idx],
                "reason": bar_turn_reason[best_idx],
                "vs_added": vs_added,
            })
            cur_start = best_idx + 1
        else:
            # Even (Verso) page: faces odd page openly -> natural break (avoid splitting multi-rest)
            for ms in part_measures:
                _set_measure_new_page(ms[nat_last + 1])
            cur_start = nat_last + 1

        page_num += 1

    return {
        **layout_meta,
        "start_page_number": start_pg,
        "pages_estimated": page_num - start_pg + 1,
        "odd_turns_total": odd_turns_total,
        "rest_aligned_turns": rest_aligned_turns,
        "vs_warnings_added": vs_warnings_added,
        "turn_events": turn_events,
    }


def optimize_page_turns(
    xml_bytes: bytes,
    *,
    preset: str = "b4",
    target_bars_per_page: int | None = None,
    turn_window_bars: int = 8,
    insert_vs_warnings: bool = True,
    consolidate_multirests: bool = True,
    start_page_number: int = 1,
) -> tuple[bytes, dict]:
    """Optimize orchestral odd-page (recto) page turns by aligning `<print new-page="yes"/>`
    to multi-measure rests, whole-bar rests, or trailing rests, adding `V.S.` only when no rest
    window exists on an odd page. Idempotent across repeated invocations.
    """
    key = (preset or "b4").strip().lower()
    if key not in CONCERT_PAPER_PRESETS:
        raise ValueError(f"Unsupported paper preset {preset!r}; expected one of {sorted(CONCERT_PAPER_PRESETS)}")
    root = parse_musicxml(xml_bytes)
    meta = _optimize_page_turns_tree(
        root,
        preset=key,
        target_bars_per_page=target_bars_per_page,
        turn_window_bars=turn_window_bars,
        insert_vs_warnings=insert_vs_warnings,
        consolidate_multirests=consolidate_multirests,
        start_page_number=start_page_number,
    )
    return serialize_musicxml(root), meta
