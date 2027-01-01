"""v0.9.9 Orchestral Multi-Measure Rest & Tacet Optimizer, Excerpt Extractor & Library Tour Archive Packager.

Three Berlin-Philharmonic-grade library & rehearsal publishing workflows:
  1. `optimize_multirest_layout`:
     - Audits and repairs broken `<multiple-rest>` spans across all parts, strictly refusing to
       bridge conductor landmarks (rehearsal marks, tempo/meter/key/clef/transpose changes, repeats,
       double/final barlines, volta endings, fermatas/G.P., segno/coda, pickups, cue notes,
       active measure-repeat/slash/beat-repeat spans, harmony/figured-bass, post-note cautionary
       attributes, or directives).
     - Emits XSD-valid `<attributes><measure-style><multiple-rest>N</multiple-rest></measure-style></attributes>`
       chunks bounded by `[min_rest_bars, max_chunk_bars]` and optionally marks silent movements `TACET`.
  2. `extract_orchestral_excerpt`:
     - Extracts an audition / sectional rehearsal excerpt (`start_bar..end_bar`, optional `part_ids`
       and `include_lead_in_bars`) while carrying forward all running musical state (`divisions`,
       `key`, `time`, `staves`, `part-symbol`, `clef`, `staff-details`, `transpose`, `tempo`) and
       sanitizing dangling boundary ties (pitched & unpitched), slurs (part-scoped & cross-staff),
       wedges, endings (leading & trailing), and `<multiple-rest>` spans for 100% MusicXML 4.0 XSD compliance.
  3. `build_library_manifest_pdf` & `build_tour_archive_zip`:
     - Produces a self-contained Concert Tour & Library Vault Archive ZIP bundling the authoritative
       Full Score, per-part multirest-optimized individual parts (optimized on full score BEFORE
       slicing so every part preserves all score-wide landmarks), an overflow-proof A4 Library
       Inventory & Check-In/Out Manifest PDF, and SHA-256 verified `manifest.json`.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import re
import zipfile
from datetime import datetime, timezone
from fractions import Fraction

import fitz
from lxml import etree

from symscore.ops import _get_part_name, serialize_musicxml
from symscore.orchestra_librarian import (
    _insert_ordered,
    _resolve_ordered_part_ids,
)
from symscore.orchestra_v092 import DESK_ROSTER_PRESETS, _pdf_font
from symscore.orchestra_v093 import (
    _fit_text_to_width,
    _insert_fitted_textbox,
    _new_report_page,
    _xml_safe_text,
    classify_orchestral_instrument,
)
from symscore.orchestra_v092 import _TEMPO_WORDS_RE, _is_tempo_direction
from symscore.orchestra_v094 import audit_preconcert_readiness
from symscore.orchestra_v095 import _estimate_wrapped_box_height
from symscore.orchestra_v096 import (
    _DC_WORDS_RE,
    _DS_WORDS_RE,
    _FINE_WORDS_RE,
    _GP_WORDS_RE,
    _TOCODA_WORDS_RE,
    _extract_tempo_across_parts,
    _extract_work_title,
    analyze_conductor_roadmap,
)
from symscore.orchestra_v097 import _strip_ids_recursive
from symscore.orchestra_v098 import (
    _ATTRIBUTES_ORDER,
    _get_or_create_opening_attributes,
    _prune_empty_attributes,
)
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml

_DOUBLE_BAR_STYLES = frozenset({"light-light", "light-heavy", "heavy-light", "heavy-heavy"})
_WORK_CHILD_ORDER = ("work-number", "work-title", "opus")
_TACET_RE = re.compile(r"\btacet\b|全乐章休止|本乐章休止", re.I)
_REPEAT_STYLE_TAGS = ("measure-repeat", "slash", "beat-repeat")
_BARLINE_SEMANTIC_ATTRS = frozenset({"segno", "coda", "divisions"})
_DANIELS_TO_DESK_KEY = {
    "vln1": "violin_1",
    "vln2": "violin_2",
    "vla": "viola",
    "vc": "cello",
    "cb": "bass",
}


def _safe_filename_slug(name: str, fallback: str = "part") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", (name or "").strip()).strip("_")
    if cleaned:
        return cleaned[:48]
    fb_clean = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", (fallback or "").strip()).strip("_")
    return fb_clean[:48] if fb_clean else "part"


def _normalize_roster_preset(roster_preset: str) -> str:
    key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if key not in DESK_ROSTER_PRESETS:
        raise ValueError(f"Unsupported roster_preset: {roster_preset!r}")
    return key


def _normalize_alter_str(raw: str | None) -> str:
    txt = (raw or "").strip()
    if not txt:
        return "0"
    try:
        return str(Fraction(txt))
    except Exception:
        return txt


def _parse_pos_float(raw: str | None, default: float) -> float:
    try:
        v = float((raw or "").strip())
        return v if v > 0 else default
    except Exception:
        return default


# =============================================================================
# 1. Orchestral Multi-Measure Rest & Tacet Optimizer
# =============================================================================

def _measure_is_pure_rest_base(m: etree._Element) -> bool:
    """Return True iff measure contains NO sounding notes, cue/grace notes, harmony, or figured-bass."""
    if m.find("./harmony") is not None or m.find("./figured-bass") is not None:
        return False
    notes = m.findall("./note")
    if not notes:
        return True
    for n in notes:
        if n.find("cue") is not None or n.find("grace") is not None:
            return False
        if n.find("rest") is None:
            return False
    return True


def _has_post_note_structural_attributes(m: etree._Element) -> bool:
    """Return True iff measure has `<attributes>` AFTER any `<note>` containing time/key/clef/transpose."""
    seen_note = False
    for ch in m:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "note":
            seen_note = True
        elif ch.tag == "attributes" and seen_note:
            if (
                ch.find("./time") is not None
                or ch.find("./key") is not None
                or ch.find("./clef") is not None
                or ch.find("./transpose") is not None
            ):
                return True
    return False


def _measure_bar_landmarks(m: etree._Element, *, is_first_bar: bool) -> tuple[bool, bool, bool]:
    """Return `(break_before, break_after, solo_only)` structural landmark flags for one `<measure>`."""
    break_before = False
    break_after = False
    solo_only = False

    # Pickup bar never merges into a multirest
    m_num = (m.get("number") or "").strip()
    if m.get("implicit") == "yes" or m_num == "0":
        solo_only = True

    # Post-note cautionary clef/key/time/transpose MUST keep bar solo even on Bar 1
    if _has_post_note_structural_attributes(m):
        solo_only = True

    # Structural <attributes> changes (after Bar 1) break BEFORE this bar
    if not is_first_bar:
        for attr in m.findall("./attributes"):
            if (
                attr.find("./time") is not None
                or attr.find("./key") is not None
                or attr.find("./clef") is not None
                or attr.find("./transpose") is not None
            ):
                break_before = True
                break

    # Barlines: left repeat/double/segno/coda/ending-start breaks BEFORE; right repeat/double/final/segno/coda/ending-stop breaks AFTER
    for bl in m.findall("./barline"):
        loc = (bl.get("location") or "right").strip().lower()
        style = (bl.findtext("./bar-style") or "").strip().lower()
        if bl.find("./fermata") is not None:
            solo_only = True
        if bl.find("./segno") is not None or bl.find("./coda") is not None or (bl.get("segno") or "").strip() or (bl.get("coda") or "").strip():
            if loc == "left":
                break_before = True
            else:
                break_after = True
        for rep in bl.findall("./repeat"):
            rdir = (rep.get("direction") or "").strip().lower()
            if rdir == "forward":
                break_before = True
            elif rdir == "backward":
                break_after = True
        for end_el in bl.findall("./ending"):
            et = (end_el.get("type") or "").strip().lower()
            if et == "start":
                break_before = True
            elif et in ("stop", "discontinue"):
                break_after = True
        if style in _DOUBLE_BAR_STYLES:
            if loc == "left":
                break_before = True
            else:
                break_after = True

    # Directions: rehearsal, segno, coda, tempo, directives break BEFORE; G.P./fermata solo_only; Fine/D.C./D.S. break AFTER
    if m.find(".//fermata") is not None:
        solo_only = True

    for d in m.findall("./direction"):
        for dt in d.findall("./direction-type"):
            if (
                dt.find("./rehearsal") is not None
                or dt.find("./metronome") is not None
                or dt.find("./segno") is not None
                or dt.find("./coda") is not None
            ):
                break_before = True
            for w in dt.findall("./words"):
                wt = (w.text or "").strip()
                if not wt:
                    continue
                if _GP_WORDS_RE.search(wt):
                    solo_only = True
                elif _FINE_WORDS_RE.match(wt) or _DC_WORDS_RE.search(wt) or _DS_WORDS_RE.search(wt) or _TOCODA_WORDS_RE.search(wt):
                    break_after = True
                elif not _TACET_RE.search(wt):
                    break_before = True
        for snd in d.findall("./sound"):
            if (snd.get("tempo") or "").strip() or (snd.get("segno") or "").strip() or (snd.get("coda") or "").strip():
                break_before = True
            if (snd.get("fine") or "").strip() or (snd.get("dacapo") or "").strip() or (snd.get("dalsegno") or "").strip() or (snd.get("tocoda") or "").strip():
                break_after = True

    for snd in m.findall("./sound"):
        if (snd.get("tempo") or "").strip() or (snd.get("segno") or "").strip() or (snd.get("coda") or "").strip():
            break_before = True
        if (snd.get("fine") or "").strip() or (snd.get("dacapo") or "").strip() or (snd.get("dalsegno") or "").strip() or (snd.get("tocoda") or "").strip():
            break_after = True

    if solo_only:
        break_before = True
        break_after = True
    return break_before, break_after, solo_only


def _strip_multirests_from_measure(m: etree._Element) -> list[str]:
    """Remove all `<multiple-rest>` elements from `m`, returning their raw text values."""
    old_raw: list[str] = []
    for attr in list(m.findall("./attributes")):
        for ms in list(attr.findall("./measure-style")):
            for mr in list(ms.findall("./multiple-rest")):
                old_raw.append((mr.text or "").strip())
                ms.remove(mr)
            if not any(isinstance(ch.tag, str) for ch in ms):
                attr.remove(ms)
    _prune_empty_attributes(m)
    return old_raw


def _insert_multirest_in_measure(m: etree._Element, count: int) -> None:
    """Insert a fresh part-wide `<measure-style><multiple-rest>` (MusicXML 4.0 `<measure-style>` is `<xs:choice>`!)."""
    attr = _get_or_create_opening_attributes(m)
    ms = etree.Element("measure-style")
    mr = etree.SubElement(ms, "multiple-rest")
    mr.text = str(int(count))
    _insert_ordered(attr, ms, _ATTRIBUTES_ORDER)


def optimize_multirest_layout(
    xml_bytes: bytes,
    *,
    min_rest_bars: int = 2,
    max_chunk_bars: int = 16,
    mark_tacet: bool = True,
) -> tuple[bytes, dict]:
    """Rebuild conductor-landmark-safe `<multiple-rest>` chunks on every part & flag/mark TACET parts."""
    min_r = max(2, min(16, int(min_rest_bars)))
    max_c = max(min_r, min(64, int(max_chunk_bars)))

    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("MusicXML contains no <part> elements.")

    # GM07/GM2_06: Sanitize MusicXML 4.0 XSD quirks BEFORE pure-rest & landmark analysis so empty
    # <figured-bass/> etc. never fracture rest runs or hide TACET on the first pass!
    xsd_rep = _sanitize_musicxml40_xsd_quirks(root)
    xsd_fixed = sum(xsd_rep.values())

    title = _extract_work_title(root)
    part_measures = [p.findall("./measure") for p in parts]
    max_bars = max((len(pm) for pm in part_measures), default=0)
    if max_bars == 0:
        raise ValueError("Score contains no measures.")

    # Precompute global conductor landmarks across ALL parts so every part breaks multirests together
    global_before = [False] * max_bars
    global_after = [False] * max_bars
    global_solo = [False] * max_bars
    for pm in part_measures:
        for i, m in enumerate(pm):
            _, _, so = _measure_bar_landmarks(m, is_first_bar=(i == 0))
            has_global_before = (
                m.find("./direction/direction-type/rehearsal") is not None
                or m.find("./direction/direction-type/metronome") is not None
                or m.find("./direction/direction-type/segno") is not None
                or m.find("./direction/direction-type/coda") is not None
                or (i > 0 and (m.find("./attributes/time") is not None or m.find("./attributes/key") is not None))
                or any((r.get("direction") or "").lower() == "forward" for r in m.findall("./barline/repeat"))
                or any((e.get("type") or "").lower() == "start" for e in m.findall("./barline/ending"))
                or any(
                    (b.get("location") or "right").strip().lower() == "left"
                    and (
                        (b.findtext("./bar-style") or "").strip().lower() in _DOUBLE_BAR_STYLES
                        or b.find("./segno") is not None
                        or b.find("./coda") is not None
                        or bool((b.get("segno") or "").strip() or (b.get("coda") or "").strip())
                    )
                    for b in m.findall("./barline")
                )
                or any((s.get("tempo") or s.get("segno") or s.get("coda") or "").strip() for s in m.findall(".//sound"))
                or any(_is_tempo_direction(d) for d in m.findall("./direction"))
            )
            has_global_after = (
                any((r.get("direction") or "").lower() == "backward" for r in m.findall("./barline/repeat"))
                or any((e.get("type") or "").lower() in ("stop", "discontinue") for e in m.findall("./barline/ending"))
                or any(
                    (b.get("location") or "right").strip().lower() != "left"
                    and (
                        (b.findtext("./bar-style") or "").strip().lower() in _DOUBLE_BAR_STYLES
                        or b.find("./segno") is not None
                        or b.find("./coda") is not None
                        or bool((b.get("segno") or "").strip() or (b.get("coda") or "").strip())
                    )
                    for b in m.findall("./barline")
                )
                or any((s.get("fine") or s.get("dacapo") or s.get("dalsegno") or s.get("tocoda") or "").strip() for s in m.findall(".//sound"))
                or any(
                    _FINE_WORDS_RE.match((w.text or "").strip())
                    or _DC_WORDS_RE.search((w.text or "").strip())
                    or _DS_WORDS_RE.search((w.text or "").strip())
                    or _TOCODA_WORDS_RE.search((w.text or "").strip())
                    for w in m.findall("./direction/direction-type/words")
                )
            )
            if has_global_before:
                global_before[i] = True
            if has_global_after:
                global_after[i] = True
            # Note: post-note cautionary <attributes> is part-local; only global fermata/GP/pickup propagates globally!
            m_num = (m.get("number") or "").strip()
            is_global_solo = (
                m.get("implicit") == "yes"
                or m_num == "0"
                or m.find(".//fermata") is not None
                or any(_GP_WORDS_RE.search((w.text or "").strip()) for w in m.findall("./direction/direction-type/words"))
            )
            if is_global_solo:
                global_solo[i] = True
            _ = so

    multirests_created = 0
    multirests_removed = 0
    broken_multirests_fixed = 0
    tacet_marks_added = 0
    longest_rest_bars = 0
    tacet_parts: list[dict] = []
    parts_report: list[dict] = []

    for part, ms in zip(parts, part_measures):
        pid = (part.get("id") or "").strip()
        pname = _get_part_name(root, pid) or pid
        n = len(ms)
        if n == 0:
            continue

        # Compute pure-rest eligibility while tracking active measure-repeat / slash / beat-repeat spans
        pure_rest = [False] * n
        p_before = [False] * n
        p_after = [False] * n
        p_solo = [False] * n
        active_rep_styles: set[tuple[str, str]] = set()
        for i, m in enumerate(ms):
            has_stop_style = False
            has_start_style = False
            for attr in m.findall("./attributes"):
                for mst in attr.findall("./measure-style"):
                    st_num = (mst.get("number") or "*").strip()
                    for tag in _REPEAT_STYLE_TAGS:
                        for el in mst.findall(f"./{tag}"):
                            et = (el.get("type") or "").strip().lower()
                            if et == "stop":
                                active_rep_styles.discard((st_num, tag))
                                if st_num == "*":
                                    active_rep_styles = {k for k in active_rep_styles if k[1] != tag}
                                has_stop_style = True
                            elif et == "start":
                                active_rep_styles.add((st_num, tag))
                                has_start_style = True
            in_repeat_style = bool(active_rep_styles) or has_start_style
            pure_rest[i] = (not in_repeat_style) and _measure_is_pure_rest_base(m)
            bb, ba, so = _measure_bar_landmarks(m, is_first_bar=(i == 0))
            p_before[i] = bb or has_stop_style or (global_before[i] if i < max_bars else False)
            p_after[i] = ba or (global_after[i] if i < max_bars else False)
            p_solo[i] = so or (global_solo[i] if i < max_bars else False)
            if p_solo[i]:
                p_before[i] = True
                p_after[i] = True

        # Audit existing <multiple-rest> tags (incl. non-digit/<=1/out-of-bounds/overlapping/landmark-bridging) before clearing
        covered_bars: set[int] = set()
        old_spans: list[tuple[int, int]] = []
        for i, m in enumerate(ms):
            old_raw_vals = _strip_multirests_from_measure(m)
            multirests_removed += len(old_raw_vals)
            for raw_txt in old_raw_vals:
                if not raw_txt.isdigit():
                    broken_multirests_fixed += 1
                    continue
                ov = int(raw_txt)
                if ov < 2 or i + ov > n:
                    broken_multirests_fixed += 1
                    covered_bars.update(range(i, min(n, i + max(1, ov))))
                    continue
                is_broken = False
                for k in range(i, i + ov):
                    if k in covered_bars or not pure_rest[k] or p_solo[k]:
                        is_broken = True
                        break
                    if k > i and p_before[k]:
                        is_broken = True
                        break
                    if k < i + ov - 1 and p_after[k]:
                        is_broken = True
                        break
                if is_broken:
                    broken_multirests_fixed += 1
                else:
                    old_spans.append((i, ov))
                covered_bars.update(range(i, i + ov))

        is_tacet = all(pure_rest) and all(
            n_el.find("cue") is None for m in ms for n_el in m.findall("./note")
        )
        if is_tacet:
            tacet_parts.append({"part_id": pid, "part_name": pname, "bars": n})
            if mark_tacet:
                m0 = ms[0]
                already_tacet = any(_TACET_RE.search(w.text or "") for w in m0.findall("./direction/direction-type/words"))
                if not already_tacet:
                    d = etree.Element("direction", placement="above")
                    dt = etree.SubElement(d, "direction-type")
                    w = etree.SubElement(dt, "words")
                    w.set("font-weight", "bold")
                    w.text = "TACET"
                    children = list(m0)
                    ins = len(children)
                    for ci, ch in enumerate(children):
                        if isinstance(ch.tag, str) and (
                            ch.tag in ("note", "forward", "backup")
                            or (ch.tag == "barline" and (ch.get("location") or "right").strip().lower() != "left")
                        ):
                            ins = ci
                            break
                    m0.insert(ins, d)
                    tacet_marks_added += 1

        # Build clean non-bridging rest runs and split runs > max_chunk_bars into balanced chunks
        p_runs_created = 0
        p_longest = 0
        new_spans: list[tuple[int, int]] = []
        i = 0
        while i < n:
            if not pure_rest[i] or p_solo[i]:
                i += 1
                continue
            j = i
            while j < n:
                if not pure_rest[j] or p_solo[j]:
                    break
                if j > i and p_before[j]:
                    break
                j += 1
                if p_after[j - 1]:
                    break
            run_len = j - i
            if run_len > p_longest:
                p_longest = run_len
            if run_len > longest_rest_bars:
                longest_rest_bars = run_len

            if run_len >= min_r:
                pos = i
                rem = run_len
                while rem > 0:
                    if rem <= max_c:
                        chunk = rem
                    elif rem - max_c < min_r and rem >= 2 * min_r:
                        # Balance split only when both halves stay >= min_r!
                        chunk = rem // 2
                    else:
                        chunk = max_c
                    if chunk >= min_r:
                        _insert_multirest_in_measure(ms[pos], chunk)
                        new_spans.append((pos, chunk))
                        p_runs_created += 1
                        multirests_created += 1
                    pos += chunk
                    rem -= chunk
            i = j

        parts_report.append(
            {
                "part_id": pid,
                "part_name": pname,
                "total_bars": n,
                "is_tacet": is_tacet,
                "multirests_created": p_runs_created,
                "longest_rest_bars": p_longest,
                "spans_changed": (new_spans != old_spans),
            }
        )

    out_bytes = serialize_musicxml(root, sanitize_xsd=False)
    changed = (
        broken_multirests_fixed > 0
        or tacet_marks_added > 0
        or xsd_fixed > 0
        or any(pr["spans_changed"] for pr in parts_report)
    )
    summary_zh = (
        f"多小节休止符与 TACET 优化：重建 {multirests_created} 处安全多小节休止"
        f"（修复越界脏休止 {broken_multirests_fixed} 处 · 最长休止 {longest_rest_bars} 小节 · TACET 声部 {len(tacet_parts)} 个）"
    )
    summary_en = (
        f"Multi-Measure Rest & Tacet Optimizer: built {multirests_created} landmark-safe multirests "
        f"(repaired {broken_multirests_fixed} broken spans · longest rest {longest_rest_bars} bars · {len(tacet_parts)} TACET parts)"
    )
    report = {
        "title": title,
        "parts_processed": len(parts_report),
        "multirests_created": multirests_created,
        "multirests_removed": multirests_removed,
        "broken_multirests_fixed": broken_multirests_fixed,
        "tacet_marks_added": tacet_marks_added,
        "xsd_quirks_sanitized": xsd_fixed,
        "changed": changed,
        "longest_rest_bars": longest_rest_bars,
        "tacet_count": len(tacet_parts),
        "tacet_parts": tacet_parts,
        "parts": parts_report,
        "summary_zh": summary_zh,
        "summary_en": summary_en,
    }
    return out_bytes, report


# =============================================================================
# 2. State-Carrying Orchestral Audition & Sectional Excerpt Extractor
# =============================================================================

def _remove_barline_if_empty(m: etree._Element, bl: etree._Element) -> None:
    if bl.getparent() is not m:
        return
    if any(isinstance(c.tag, str) for c in bl):
        return
    if any((bl.get(a) or "").strip() for a in _BARLINE_SEMANTIC_ATTRS):
        return
    m.remove(bl)


def _sanitize_excerpt_boundaries(part: etree._Element) -> dict[str, int]:
    """Strip dangling ties (pitched & unpitched), part-scoped/cross-staff slurs, wedges, endings & overflow multirests."""
    ms = part.findall("./measure")
    if not ms:
        return {"ties_cleaned": 0, "slurs_cleaned": 0, "wedges_cleaned": 0, "endings_cleaned": 0}

    ties_cleaned = 0
    slurs_cleaned = 0
    wedges_cleaned = 0
    endings_cleaned = 0

    # 1. Ties: track active tied pitches & unpitched percussion rolls; strip unpaired stops & trailing unclosed starts
    active_ties: dict[tuple[str, str, str, str, str, str], list[tuple[etree._Element, etree._Element | None]]] = {}
    for m in ms:
        for n in m.findall("./note"):
            p_el = n.find("./pitch")
            up_el = n.find("./unpitched") if p_el is None else None
            if p_el is not None:
                key = (
                    "p",
                    (n.findtext("staff") or "1").strip(),
                    (n.findtext("voice") or "1").strip(),
                    (p_el.findtext("step") or "").strip(),
                    _normalize_alter_str(p_el.findtext("alter")),
                    (p_el.findtext("octave") or "").strip(),
                )
            elif up_el is not None:
                key = (
                    "u",
                    (n.findtext("staff") or "1").strip(),
                    (n.findtext("voice") or "1").strip(),
                    (up_el.findtext("display-step") or "").strip(),
                    "0",
                    (up_el.findtext("display-octave") or "").strip(),
                )
            else:
                continue
            has_stop = any((t.get("type") or "").strip().lower() == "stop" for t in n.findall("./tie")) or any(
                (t.get("type") or "").strip().lower() == "stop" for t in n.findall("./notations/tied")
            )
            has_start = any((t.get("type") or "").strip().lower() == "start" for t in n.findall("./tie")) or any(
                (t.get("type") or "").strip().lower() == "start" for t in n.findall("./notations/tied")
            )
            if has_stop:
                if active_ties.get(key):
                    active_ties[key].pop()
                else:
                    for t in list(n.findall("./tie")):
                        if (t.get("type") or "").strip().lower() == "stop":
                            n.remove(t)
                            ties_cleaned += 1
                    for nt in list(n.findall("./notations")):
                        for td in list(nt.findall("./tied")):
                            if (td.get("type") or "").strip().lower() == "stop":
                                nt.remove(td)
                                ties_cleaned += 1
                        if not any(isinstance(c.tag, str) for c in nt):
                            n.remove(nt)
            if has_start:
                active_ties.setdefault(key, []).append((n, n.find("./notations")))

    for pending_list in active_ties.values():
        for n, _nt in pending_list:
            for t in list(n.findall("./tie")):
                if (t.get("type") or "").strip().lower() == "start":
                    n.remove(t)
                    ties_cleaned += 1
            for nt in list(n.findall("./notations")):
                for td in list(nt.findall("./tied")):
                    if (td.get("type") or "").strip().lower() == "start":
                        nt.remove(td)
                        ties_cleaned += 1
                if not any(isinstance(c.tag, str) for c in nt):
                    n.remove(nt)

    # 2. Slurs: MusicXML 4.0 scopes slur `number` per-part (allowing cross-staff Piano/Harp slurs even across <backup>!)
    # Collect chronologically by (measure_idx, onset_q, grace_phase, grace_seq, stop_before_start, xml_seq) so BOTH
    # cross-staff same-bar slurs AND grace-note slurs (<grace/> -> principal, plus trailing steal-time-previous graces) match accurately!
    slur_events: list[tuple[int, float, int, int, int, int, str, str, str, etree._Element, etree._Element]] = []
    cur_div = 1.0
    xml_seq = 0
    for mi, m in enumerate(ms):
        cur_q = 0.0
        prev_note_q = 0.0
        grace_seq = 0
        for ch in m:
            if not isinstance(ch.tag, str):
                continue
            if ch.tag == "attributes":
                dv = ch.findtext("./divisions")
                if dv:
                    cur_div = _parse_pos_float(dv, cur_div)
            elif ch.tag == "backup":
                dur = _parse_pos_float(ch.findtext("./duration"), 0.0)
                cur_q = max(0.0, cur_q - dur / cur_div)
            elif ch.tag == "forward":
                dur = _parse_pos_float(ch.findtext("./duration"), 0.0)
                cur_q += dur / cur_div
            elif ch.tag == "note":
                is_chord = ch.find("./chord") is not None
                grace_el = ch.find("./grace")
                is_grace = grace_el is not None
                if is_grace:
                    onset_q = cur_q
                    if not is_chord:
                        grace_seq += 1
                    is_after_grace = bool((grace_el.get("steal-time-previous") or "").strip())
                    grace_phase = 2 if is_after_grace else 0
                    g_rank = grace_seq
                else:
                    onset_q = prev_note_q if is_chord else cur_q
                    grace_phase = 1
                    g_rank = 0
                sk = (ch.findtext("staff") or "1").strip()
                for nt in ch.findall("./notations"):
                    for sl in nt.findall("./slur"):
                        st = (sl.get("type") or "").strip().lower()
                        num = (sl.get("number") or "1").strip()
                        # Process stop (0) before continue (1) before start (2) at identical onset & phase
                        ord_pri = 0 if st == "stop" else (1 if st == "continue" else 2)
                        slur_events.append((mi, round(onset_q, 6), grace_phase, g_rank, ord_pri, xml_seq, sk, num, st, nt, sl))
                        xml_seq += 1
                if not is_chord and not is_grace:
                    prev_note_q = cur_q
                    dur = _parse_pos_float(ch.findtext("./duration"), 0.0)
                    cur_q += dur / cur_div

    slur_events.sort(key=lambda item: (item[0], item[1], item[2], item[3], item[4], item[5]))
    open_slurs_by_num: dict[str, list[tuple[str, etree._Element, etree._Element]]] = {}
    for _mi, _oq, _gp, _gr, _pri, _seq, sk, num, st, nt, sl in slur_events:
        if st == "start":
            open_slurs_by_num.setdefault(num, []).append((sk, nt, sl))
        elif st == "stop":
            bucket = open_slurs_by_num.get(num)
            if bucket:
                # Prefer same-staff match first, fallback to part-level (cross-staff Piano/Harp slur!)
                match_idx = -1
                for bi in range(len(bucket) - 1, -1, -1):
                    if bucket[bi][0] == sk:
                        match_idx = bi
                        break
                bucket.pop(match_idx)
            else:
                if sl.getparent() is nt:
                    nt.remove(sl)
                    slurs_cleaned += 1
                if nt.getparent() is not None and not any(isinstance(c.tag, str) for c in nt):
                    nt.getparent().remove(nt)
        elif st == "continue" and not open_slurs_by_num.get(num):
            if sl.getparent() is nt:
                nt.remove(sl)
                slurs_cleaned += 1
            if nt.getparent() is not None and not any(isinstance(c.tag, str) for c in nt):
                nt.getparent().remove(nt)

    for rem_sl in open_slurs_by_num.values():
        for _sk, nt, sl in rem_sl:
            if sl.getparent() is nt:
                nt.remove(sl)
                slurs_cleaned += 1
            if nt.getparent() is not None and not any(isinstance(c.tag, str) for c in nt):
                nt.getparent().remove(nt)

    # 3. Wedges: match (staff, number) crescendo/diminuendo <-> stop across excerpt
    open_wedges: dict[tuple[str, str], list[tuple[etree._Element, etree._Element, etree._Element]]] = {}
    for m in ms:
        for d in list(m.findall("./direction")):
            sk = (d.findtext("staff") or "1").strip()
            for dt in list(d.findall("./direction-type")):
                for wdg in list(dt.findall("./wedge")):
                    wt = (wdg.get("type") or "").strip().lower()
                    wn = (wdg.get("number") or "1").strip()
                    wkey = (sk, wn)
                    if wt in ("crescendo", "diminuendo"):
                        open_wedges.setdefault(wkey, []).append((d, dt, wdg))
                    elif wt == "stop":
                        if open_wedges.get(wkey):
                            open_wedges[wkey].pop()
                        else:
                            dt.remove(wdg)
                            wedges_cleaned += 1
                    elif wt == "continue" and not open_wedges.get(wkey):
                        dt.remove(wdg)
                        wedges_cleaned += 1
                if not any(isinstance(c.tag, str) for c in dt):
                    d.remove(dt)
            if not d.findall("./direction-type"):
                if d.find("./sound") is not None:
                    for snd in list(d.findall("./sound")):
                        d.remove(snd)
                        m.insert(m.index(d), snd)
                m.remove(d)
    for rem_w in open_wedges.values():
        for d, dt, wdg in rem_w:
            if wdg.getparent() is dt:
                dt.remove(wdg)
                wedges_cleaned += 1
            if dt.getparent() is d and not any(isinstance(c.tag, str) for c in dt):
                d.remove(dt)
            if d.getparent() is not None and not d.findall("./direction-type"):
                par = d.getparent()
                for snd in list(d.findall("./sound")):
                    d.remove(snd)
                    par.insert(par.index(d), snd)
                par.remove(d)

    # 4. Endings (both unpaired leading stops AND unclosed trailing starts!) & overflow <multiple-rest> cleanup
    open_ending: tuple[etree._Element, etree._Element, etree._Element] | None = None
    for mi, m in enumerate(ms):
        rem_bars = len(ms) - mi
        for attr in list(m.findall("./attributes")):
            for mst in list(attr.findall("./measure-style")):
                for mr in list(mst.findall("./multiple-rest")):
                    txt = (mr.text or "").strip()
                    if txt.isdigit() and int(txt) > rem_bars:
                        if rem_bars >= 2:
                            mr.text = str(rem_bars)
                        else:
                            mst.remove(mr)
                if not any(isinstance(c.tag, str) for c in mst):
                    attr.remove(mst)
        _prune_empty_attributes(m)

        for bl in list(m.findall("./barline")):
            for end_el in list(bl.findall("./ending")):
                et = (end_el.get("type") or "").strip().lower()
                if et == "start":
                    if open_ending is not None:
                        prev_m, prev_bl, prev_el = open_ending
                        if prev_el.getparent() is prev_bl:
                            prev_bl.remove(prev_el)
                            endings_cleaned += 1
                        _remove_barline_if_empty(prev_m, prev_bl)
                    open_ending = (m, bl, end_el)
                elif et in ("stop", "discontinue"):
                    if open_ending is None:
                        bl.remove(end_el)
                        endings_cleaned += 1
                    else:
                        open_ending = None
            _remove_barline_if_empty(m, bl)

    if open_ending is not None:
        prev_m, prev_bl, prev_el = open_ending
        if prev_el.getparent() is prev_bl:
            prev_bl.remove(prev_el)
            endings_cleaned += 1
        _remove_barline_if_empty(prev_m, prev_bl)

    return {
        "ties_cleaned": ties_cleaned,
        "slurs_cleaned": slurs_cleaned,
        "wedges_cleaned": wedges_cleaned,
        "endings_cleaned": endings_cleaned,
    }


def _opening_attributes_blocks(m: etree._Element) -> list[etree._Element]:
    """Return all `<attributes>` elements appearing BEFORE the first `<note>`, `<forward>`, or `<backup>`."""
    blocks: list[etree._Element] = []
    for ch in m:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag in ("note", "forward", "backup"):
            break
        if ch.tag == "attributes":
            blocks.append(ch)
    return blocks


def extract_orchestral_excerpt(
    xml_bytes: bytes,
    *,
    start_bar: int,
    end_bar: int,
    part_ids: list[str] | None = None,
    preserve_measure_numbers: bool = True,
    excerpt_title: str = "",
    include_lead_in_bars: int = 0,
) -> tuple[bytes, dict]:
    """Extract a state-carrying, boundary-sanitized orchestral audition or rehearsal excerpt."""
    root = parse_musicxml(xml_bytes)
    all_parts = root.findall("./part")
    if not all_parts:
        raise ValueError("MusicXML contains no <part> elements.")

    # Resolve target parts (preserving score order) FIRST so ragged-part bounds are checked accurately
    if part_ids:
        selected_ids = _resolve_ordered_part_ids(root, [p.strip() for p in part_ids if p and p.strip()])
        if not selected_ids:
            raise ValueError(f"None of requested part_ids {part_ids!r} matched any part in score.")
    else:
        selected_ids = [(p.get("id") or "").strip() for p in all_parts]
    selected_set = set(selected_ids)

    selected_parts_orig = [p for p in all_parts if (p.get("id") or "").strip() in selected_set]
    sel_bar_counts = [len(p.findall("./measure")) for p in selected_parts_orig]
    min_sel_bars = min(sel_bar_counts, default=0)
    max_sel_bars = max(sel_bar_counts, default=0)
    if min_sel_bars == 0:
        raise ValueError("Selected part contains no measures.")

    sb_req = int(start_bar)
    eb_req = int(end_bar)
    if sb_req < 1 or eb_req < sb_req or sb_req > max_sel_bars:
        raise ValueError(f"Invalid excerpt bar range {sb_req}..{eb_req} for score with {max_sel_bars} bars.")
    eb_clamped = min(eb_req, max_sel_bars)
    lead = max(0, min(8, int(include_lead_in_bars)))
    eff_start_1 = max(1, sb_req - lead)
    if eff_start_1 > min_sel_bars:
        raise ValueError(
            f"Excerpt start bar {eff_start_1} exceeds shortest selected part ({min_sel_bars} bars); cannot emit empty <part/>."
        )
    start_idx = eff_start_1 - 1
    end_idx = eb_clamped - 1  # inclusive

    orig_title = _extract_work_title(root)
    ref_part = max(selected_parts_orig, key=lambda p: len(p.findall("./measure")))
    master_ms = ref_part.findall("./measure")
    first_mnum = (master_ms[start_idx].get("number") or str(eff_start_1)).strip()
    last_mnum = (master_ms[min(end_idx, len(master_ms) - 1)].get("number") or str(eb_clamped)).strip()

    # Scan running master tempo across ALL parts up to start_idx (for carry-forward into excerpt bar 1)
    all_part_ms = [p.findall("./measure") for p in all_parts]
    carried_bpm: float | None = None
    carried_tempo_lbl = ""
    for bi in range(0, start_idx + 1):
        row_ms = [pm[bi] for pm in all_part_ms if bi < len(pm)]
        fb, fl = _extract_tempo_across_parts(row_ms)
        if fb is not None:
            carried_bpm = fb
            carried_tempo_lbl = fl

    # Deep copy score and rebuild clean <part-list> (preventing dangling <part-group> on part subset!)
    out_root = copy.deepcopy(root)
    part_list = out_root.find("./part-list")
    if part_list is not None and len(selected_ids) < len(all_parts):
        kept_sp = {
            (sp.get("id") or "").strip(): copy.deepcopy(sp)
            for sp in part_list.findall("./score-part")
            if (sp.get("id") or "").strip() in selected_set
        }
        part_list.clear()
        for pid in selected_ids:
            if pid in kept_sp:
                part_list.append(kept_sp[pid])

    # Set excerpt work title cleanly in strict MusicXML 4.0 <work> order: (work-number, work-title, opus)
    final_title = excerpt_title.strip() or f"{orig_title} (Excerpt m.{first_mnum}-m.{last_mnum})"
    work_el = out_root.find("./work")
    if work_el is None:
        work_el = etree.Element("work")
        out_root.insert(0, work_el)
    wt_el = work_el.find("./work-title")
    if wt_el is None:
        wt_el = etree.Element("work-title")
        _insert_ordered(work_el, wt_el, _WORK_CHILD_ORDER)
    wt_el.text = final_title

    cleanup_totals = {"ties_cleaned": 0, "slurs_cleaned": 0, "wedges_cleaned": 0, "endings_cleaned": 0}
    carried_attr_parts = 0
    kept_part_names: list[str] = []

    for part in list(out_root.findall("./part")):
        pid = (part.get("id") or "").strip()
        if pid not in selected_set:
            out_root.remove(part)
            continue
        kept_part_names.append(_get_part_name(out_root, pid) or pid)
        ms = list(part.findall("./measure"))

        # Capture running state across bars 0 .. start_idx - 1 BEFORE slicing
        run_divisions: etree._Element | None = None
        run_staves: etree._Element | None = None
        run_part_symbol: etree._Element | None = None
        run_keys: dict[str, etree._Element] = {}
        run_times: dict[str, etree._Element] = {}
        run_clefs: dict[str, etree._Element] = {}
        run_staff_details: dict[str, etree._Element] = {}
        run_transposes: dict[str, etree._Element] = {}

        for bi in range(0, min(start_idx, len(ms))):
            for attr in ms[bi].findall("./attributes"):
                dv = attr.find("./divisions")
                if dv is not None:
                    run_divisions = dv
                st = attr.find("./staves")
                if st is not None:
                    run_staves = st
                ps = attr.find("./part-symbol")
                if ps is not None:
                    run_part_symbol = ps
                for k in attr.findall("./key"):
                    kn = (k.get("number") or "*").strip()
                    if kn == "*":
                        run_keys.clear()
                    run_keys[kn] = k
                for tm in attr.findall("./time"):
                    tn = (tm.get("number") or "*").strip()
                    if tn == "*":
                        run_times.clear()
                    run_times[tn] = tm
                for cl in attr.findall("./clef"):
                    if (cl.get("additional") or "").strip().lower() == "yes":
                        continue
                    cn = (cl.get("number") or "1").strip()
                    run_clefs[cn] = cl
                for sd in attr.findall("./staff-details"):
                    sn = (sd.get("number") or "*").strip()
                    if sn == "*":
                        run_staff_details.clear()
                    run_staff_details[sn] = sd
                for tr in attr.findall("./transpose"):
                    trn = (tr.get("number") or "*").strip()
                    if trn == "*":
                        run_transposes.clear()
                    run_transposes[trn] = tr

        # Keep only measures in [start_idx .. end_idx]
        kept_ms = ms[start_idx : min(end_idx + 1, len(ms))]
        for m in ms:
            part.remove(m)
        for new_i, m in enumerate(kept_ms):
            if not preserve_measure_numbers:
                m.set("number", str(new_i + 1))
            part.append(m)

        # Inject carried running attributes missing across ALL opening <attributes> blocks of excerpt Bar 1
        m0 = kept_ms[0]
        if start_idx > 0:
            open_blocks = _opening_attributes_blocks(m0)
            opening_attr = _get_or_create_opening_attributes(m0)
            if opening_attr not in open_blocks:
                open_blocks.insert(0, opening_attr)

            has_div = any(b.find("./divisions") is not None for b in open_blocks)
            has_staves = any(b.find("./staves") is not None for b in open_blocks)
            has_part_sym = any(b.find("./part-symbol") is not None for b in open_blocks)
            existing_k = {(k.get("number") or "*").strip() for b in open_blocks for k in b.findall("./key")}
            existing_t = {(t.get("number") or "*").strip() for b in open_blocks for t in b.findall("./time")}
            existing_c = {
                (cl.get("number") or "1").strip()
                for b in open_blocks
                for cl in b.findall("./clef")
                if (cl.get("additional") or "").strip().lower() != "yes"
            }
            existing_sd = {(sd.get("number") or "*").strip() for b in open_blocks for sd in b.findall("./staff-details")}
            existing_tr = {(tr.get("number") or "*").strip() for b in open_blocks for tr in b.findall("./transpose")}

            injected_any = False
            if not has_div and run_divisions is not None:
                c = copy.deepcopy(run_divisions)
                _strip_ids_recursive(c)
                _insert_ordered(opening_attr, c, _ATTRIBUTES_ORDER)
                injected_any = True
            for kn, k_el in run_keys.items():
                if kn not in existing_k and "*" not in existing_k:
                    c = copy.deepcopy(k_el)
                    _strip_ids_recursive(c)
                    for can in list(c.findall("./cancel")):
                        c.remove(can)
                    _insert_ordered(opening_attr, c, _ATTRIBUTES_ORDER)
                    injected_any = True
            for tn, t_el in run_times.items():
                if tn not in existing_t and "*" not in existing_t:
                    c = copy.deepcopy(t_el)
                    _strip_ids_recursive(c)
                    _insert_ordered(opening_attr, c, _ATTRIBUTES_ORDER)
                    injected_any = True
            if not has_staves and run_staves is not None:
                c = copy.deepcopy(run_staves)
                _strip_ids_recursive(c)
                _insert_ordered(opening_attr, c, _ATTRIBUTES_ORDER)
                injected_any = True
            if not has_part_sym and run_part_symbol is not None:
                c = copy.deepcopy(run_part_symbol)
                _strip_ids_recursive(c)
                _insert_ordered(opening_attr, c, _ATTRIBUTES_ORDER)
                injected_any = True
            for cn, cl_el in sorted(run_clefs.items()):
                if cn not in existing_c:
                    c = copy.deepcopy(cl_el)
                    _strip_ids_recursive(c)
                    c.attrib.pop("after-barline", None)
                    _insert_ordered(opening_attr, c, _ATTRIBUTES_ORDER)
                    injected_any = True
            for sn, sd_el in sorted(run_staff_details.items()):
                if sn not in existing_sd and "*" not in existing_sd:
                    c = copy.deepcopy(sd_el)
                    _strip_ids_recursive(c)
                    _insert_ordered(opening_attr, c, _ATTRIBUTES_ORDER)
                    injected_any = True
            for trn, tr_el in run_transposes.items():
                if trn not in existing_tr and "*" not in existing_tr:
                    c = copy.deepcopy(tr_el)
                    _strip_ids_recursive(c)
                    _insert_ordered(opening_attr, c, _ATTRIBUTES_ORDER)
                    injected_any = True
            _prune_empty_attributes(m0)
            if injected_any:
                carried_attr_parts += 1

        # Carry running tempo onto first part's bar 1 right after opening header (before note/forward/backup/right barline)
        if pid == selected_ids[0] and carried_bpm is not None:
            fb0, _ = _extract_tempo_across_parts([m0])
            if fb0 is None:
                d_tmp = etree.Element("direction", placement="above")
                dt_tmp = etree.SubElement(d_tmp, "direction-type")
                w_tmp = etree.SubElement(dt_tmp, "words")
                w_tmp.set("font-weight", "bold")
                w_tmp.text = carried_tempo_lbl or f"q={carried_bpm:.0f}"
                etree.SubElement(d_tmp, "sound", tempo=f"{carried_bpm:g}")
                children = list(m0)
                ins = 0
                for ci, ch in enumerate(children):
                    if not isinstance(ch.tag, str):
                        continue
                    if ch.tag in ("print", "attributes") or (
                        ch.tag == "barline" and (ch.get("location") or "right").strip().lower() == "left"
                    ):
                        ins = ci + 1
                    else:
                        break
                m0.insert(ins, d_tmp)

        c_res = _sanitize_excerpt_boundaries(part)
        for ck, cv in c_res.items():
            cleanup_totals[ck] += cv

    out_bytes = serialize_musicxml(out_root)
    bars_extracted = end_idx - start_idx + 1
    summary_zh = (
        f"选段抽离完成：{final_title}（共 {bars_extracted} 小节 · {len(kept_part_names)} 声部 · "
        f"已无损继承调/拍/谱号/移调/速度并清理边界连线 {cleanup_totals['ties_cleaned'] + cleanup_totals['slurs_cleaned']} 处）"
    )
    summary_en = (
        f"Excerpt Extracted: {final_title} ({bars_extracted} bars · {len(kept_part_names)} parts · "
        f"carried key/time/clef/transpose/tempo & cleaned {cleanup_totals['ties_cleaned'] + cleanup_totals['slurs_cleaned']} boundary spans)"
    )
    report = {
        "excerpt_title": final_title,
        "start_bar": eff_start_1,
        "requested_start_bar": sb_req,
        "end_bar": eb_clamped,
        "bars_extracted": bars_extracted,
        "parts_extracted": len(kept_part_names),
        "part_ids": selected_ids,
        "part_names": kept_part_names,
        "preserve_measure_numbers": bool(preserve_measure_numbers),
        "carried_attr_parts": carried_attr_parts,
        "carried_bpm": carried_bpm,
        **cleanup_totals,
        "summary_zh": summary_zh,
        "summary_en": summary_en,
    }
    return out_bytes, report


# =============================================================================
# 3. Orchestra Library Archive & Tour Inventory Packager (ZIP + Manifest PDF)
# =============================================================================

def _estimate_desk_copies(part_name: str, roster_preset: str) -> int:
    preset = DESK_ROSTER_PRESETS[roster_preset]
    cls = classify_orchestral_instrument(part_name)
    slot = cls.get("daniels_slot", "")
    if slot in _DANIELS_TO_DESK_KEY:
        sdesks = preset.get("string_desks") or {}
        return max(1, int(sdesks.get(_DANIELS_TO_DESK_KEY[slot], 1)))
    return 1


def build_library_manifest_pdf(
    xml_bytes: bytes,
    *,
    roster_preset: str = "classical_12_10_8_8_6",
    archive_code: str = "",
    conductor: str = "",
    _precomputed_mr_rep: dict | None = None,
) -> tuple[bytes, dict]:
    """Build an overflow-proof A4 Orchestra Library Production Archive & Desk Check-In/Out Manifest PDF."""
    roster_key = _normalize_roster_preset(roster_preset)
    root = parse_musicxml(xml_bytes)
    title = _extract_work_title(root)
    composer = ""
    for cr in root.findall("./identification/creator"):
        if (cr.get("type") or "").strip().lower() == "composer" and (cr.text or "").strip():
            composer = _xml_safe_text(cr.text.strip())
            break

    road_rep = analyze_conductor_roadmap(xml_bytes)
    read_rep = audit_preconcert_readiness(xml_bytes, roster_preset=roster_key)
    mr_rep = _precomputed_mr_rep if _precomputed_mr_rep is not None else optimize_multirest_layout(xml_bytes, mark_tacet=False)[1]
    daniels_short = str(read_rep.get("daniels_shorthand") or "-")

    score_sha = hashlib.sha256(xml_bytes).hexdigest()
    cat_code = archive_code.strip() or f"GM-{datetime.now(timezone.utc).strftime('%Y')}-{score_sha[:8].upper()}"

    parts_inv: list[dict] = []
    total_folders = 0
    for pr in mr_rep["parts"]:
        copies = _estimate_desk_copies(pr["part_name"], roster_key)
        total_folders += copies
        parts_inv.append(
            {
                "part_id": pr["part_id"],
                "part_name": pr["part_name"],
                "desk_copies": copies,
                "total_bars": pr["total_bars"],
                "longest_rest_bars": pr["longest_rest_bars"],
                "status": "TACET" if pr["is_tacet"] else "ACTIVE",
            }
        )

    doc = fitz.open()
    try:
        ink = (0.11, 0.11, 0.13)
        muted = (0.42, 0.42, 0.46)
        crimson = (0.58, 0.11, 0.14)
        emerald = (0.09, 0.45, 0.28)
        amber = (0.68, 0.42, 0.06)
        rule_c = (0.86, 0.84, 0.80)
        margin = 36.0
        pw, ph = 595.0, 842.0
        uw = pw - 2 * margin
        y_limit = ph - 48.0

        def _new_page(page_no: int, subtitle: str) -> tuple[fitz.Page, float]:
            p = _new_report_page(doc, pw, ph)
            p.draw_rect(fitz.Rect(0, 0, pw, 6), color=crimson, fill=crimson)
            hdr_txt = f"GRACEFUL MELODY · ORCHESTRA LIBRARY ARCHIVE MANIFEST  |  CAT: {_xml_safe_text(cat_code)}"
            fn_h = _pdf_font(hdr_txt)
            p.insert_text(
                fitz.Point(margin, 30),
                _fit_text_to_width(hdr_txt, fontname=fn_h, fontsize=8.0, max_width=uw - 64.0),
                fontname=fn_h,
                fontsize=8.0,
                color=crimson,
            )
            p.insert_text(fitz.Point(pw - margin - 52, 30), f"Page {page_no}", fontname="helv", fontsize=8.0, color=muted)
            t_txt = _xml_safe_text(title)
            fn_t = _pdf_font(t_txt)
            p.insert_text(fitz.Point(margin, 52), _fit_text_to_width(t_txt, fontname=fn_t, fontsize=16.0, max_width=uw), fontname=fn_t, fontsize=16.0, color=ink)
            fn_s = _pdf_font(subtitle)
            p.insert_text(fitz.Point(margin, 68), _fit_text_to_width(subtitle, fontname=fn_s, fontsize=9.0, max_width=uw), fontname=fn_s, fontsize=9.0, color=muted)
            p.draw_line(fitz.Point(margin, 76), fitz.Point(pw - margin, 76), color=rule_c, width=0.8)
            return p, 90.0

        sub_parts = []
        if composer:
            sub_parts.append(f"Composer: {composer}")
        if conductor.strip():
            sub_parts.append(f"Conductor: {_xml_safe_text(conductor.strip())}")
        sub_parts.append(f"Daniels: {daniels_short}")
        sub_parts.append(f"Duration: {road_rep.get('estimated_duration_label', '00:00')}")

        page_no = 1
        page, y = _new_page(page_no, "  |  ".join(sub_parts))

        # KPI Cards
        grade = str(read_rep.get("grade") or "STAGE_READY")
        grade_col = emerald if grade == "STAGE_READY" else (amber if grade == "WARNING" else crimson)
        kpis = [
            ("PARTS / FOLDERS", f"{len(parts_inv)} / {total_folders}", ink),
            ("TOTAL BARS", str(road_rep.get("total_bars", 0)), ink),
            ("PLAY DURATION", str(road_rep.get("estimated_duration_label", "00:00")), ink),
            ("TACET PARTS", str(mr_rep["tacet_count"]), muted if mr_rep["tacet_count"] == 0 else amber),
            ("STAGE READINESS", f"{read_rep.get('score', 100)} ({grade})", grade_col),
        ]
        kw = (uw - 24.0) / 5.0
        for idx, (lbl, val, col) in enumerate(kpis):
            x0 = margin + idx * (kw + 6.0)
            page.draw_rect(fitz.Rect(x0, y, x0 + kw, y + 44), color=rule_c, fill=(1, 1, 1), width=0.7)
            page.insert_text(fitz.Point(x0 + 7, y + 14), lbl, fontname="helv", fontsize=6.8, color=muted)
            page.insert_text(fitz.Point(x0 + 7, y + 34), _fit_text_to_width(val, fontname="helv", fontsize=11.0, max_width=kw - 12), fontname="helv", fontsize=11.0, color=col)
        y += 58.0

        # Library Part Check-Out & Return Table
        cols = [
            ("ID", 34.0),
            ("Part / Instrument", 170.0),
            ("Desks", 44.0),
            ("Bars", 44.0),
            ("Max Rest", 58.0),
            ("Status", 58.0),
            ("Out / In Check", uw - 408.0),
        ]

        def _draw_hdr() -> None:
            nonlocal y
            page.draw_rect(fitz.Rect(margin, y, pw - margin, y + 20), color=crimson, fill=crimson)
            cx = margin + 4
            for cname, cw in cols:
                page.insert_text(fitz.Point(cx, y + 13.5), cname, fontname="helv", fontsize=7.8, color=(1, 1, 1))
                cx += cw
            y += 22.0

        _draw_hdr()
        for idx, pi in enumerate(parts_inv):
            vals = [
                pi["part_id"],
                _xml_safe_text(pi["part_name"]),
                f"{pi['desk_copies']}x",
                str(pi["total_bars"]),
                f"{pi['longest_rest_bars']}b",
                pi["status"],
                "[ ] Out   [ ] In",
            ]
            row_h = max(
                18.0,
                _estimate_wrapped_box_height(vals[1], fontname=_pdf_font(vals[1]), fontsize=8.2, max_width=cols[1][1] - 6),
            ) + 4.0
            if y + row_h > y_limit:
                page_no += 1
                page, y = _new_page(page_no, "Library Part Inventory & Desk Check-Out (continued)")
                _draw_hdr()
            if idx % 2 == 1:
                page.draw_rect(fitz.Rect(margin, y, pw - margin, y + row_h), color=None, fill=(0.955, 0.948, 0.935))
            cx = margin + 4
            for ci, ((_cn, cw), txt) in enumerate(zip(cols, vals)):
                col_c = (amber if pi["status"] == "TACET" else emerald) if ci == 5 else ink
                _insert_fitted_textbox(
                    page, fitz.Rect(cx, y + 2, cx + cw - 4, y + row_h - 2),
                    txt, fontname=_pdf_font(txt), start_size=8.2, min_size=6.2, color=col_c,
                )
                cx += cw
            page.draw_line(fitz.Point(margin, y + row_h), fitz.Point(pw - margin, y + row_h), color=rule_c, width=0.4)
            y += row_h

        # Verification footer
        if y + 28 > y_limit:
            page_no += 1
            page, y = _new_page(page_no, "Archive Integrity Verification")
        page.insert_text(
            fitz.Point(margin, y + 18),
            f"SHA-256 (Full Score): {score_sha}   |   Generated UTC: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            fontname="helv",
            fontsize=7.0,
            color=muted,
        )
        pdf_bytes = doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()

    meta = {
        "title": title,
        "composer": composer,
        "archive_code": cat_code,
        "conductor": conductor.strip(),
        "roster_preset": roster_key,
        "daniels_shorthand": daniels_short,
        "duration_label": road_rep.get("estimated_duration_label", "00:00"),
        "readiness_score": read_rep.get("score", 100),
        "readiness_grade": grade,
        "part_count": len(parts_inv),
        "total_desk_folders": total_folders,
        "tacet_count": mr_rep["tacet_count"],
        "score_sha256": score_sha,
        "parts": parts_inv,
        "summary_zh": (
            f"谱库出入库清单 PDF ({cat_code})：{len(parts_inv)} 声部 / 共 {total_folders} 谱夹 · "
            f"编制 {daniels_short} · 时长 {road_rep.get('estimated_duration_label', '00:00')} · 登台评分 {read_rep.get('score', 100)}"
        ),
        "summary_en": (
            f"Library Manifest PDF ({cat_code}): {len(parts_inv)} parts / {total_folders} desk folders · "
            f"Daniels {daniels_short} · {road_rep.get('estimated_duration_label', '00:00')} · Readiness {read_rep.get('score', 100)}"
        ),
    }
    return pdf_bytes, meta


def _build_single_part_archive_xml(
    src_root: etree._Element,
    header_nodes: list[etree._Element],
    score_part_el: etree._Element | None,
    part_el: etree._Element,
    *,
    part_title: str,
    bar1_bpm: float | None,
    bar1_tempo_lbl: str,
) -> bytes:
    """O(1)-per-part MusicXML 4.0 XSD-valid individual part builder (avoids O(P^2) full-score deepcopy!)."""
    out_root = etree.Element(src_root.tag, attrib=dict(src_root.attrib), nsmap=src_root.nsmap)
    for hnode in header_nodes:
        out_root.append(copy.deepcopy(hnode))

    # Strict MusicXML 4.0 <work> sequence: (work-number, work-title, opus)
    work_el = out_root.find("./work")
    if work_el is None:
        work_el = etree.Element("work")
        out_root.insert(0, work_el)
    wt_el = work_el.find("./work-title")
    if wt_el is None:
        wt_el = etree.Element("work-title")
        _insert_ordered(work_el, wt_el, _WORK_CHILD_ORDER)
    wt_el.text = part_title

    pl = etree.SubElement(out_root, "part-list")
    if score_part_el is not None:
        pl.append(copy.deepcopy(score_part_el))
    else:
        sp = etree.SubElement(pl, "score-part", id=(part_el.get("id") or "P1").strip())
        etree.SubElement(sp, "part-name").text = part_title

    p_copy = copy.deepcopy(part_el)
    out_root.append(p_copy)

    # Carry opening master tempo onto Bar 1 if part lacks explicit tempo
    ms = p_copy.findall("./measure")
    if ms and bar1_bpm is not None:
        m0 = ms[0]
        fb0, _ = _extract_tempo_across_parts([m0])
        if fb0 is None:
            d_tmp = etree.Element("direction", placement="above")
            dt_tmp = etree.SubElement(d_tmp, "direction-type")
            w_tmp = etree.SubElement(dt_tmp, "words")
            w_tmp.set("font-weight", "bold")
            w_tmp.text = bar1_tempo_lbl or f"q={bar1_bpm:.0f}"
            etree.SubElement(d_tmp, "sound", tempo=f"{bar1_bpm:g}")
            children = list(m0)
            ins = 0
            for ci, ch in enumerate(children):
                if not isinstance(ch.tag, str):
                    continue
                if ch.tag in ("print", "attributes") or (
                    ch.tag == "barline" and (ch.get("location") or "right").strip().lower() == "left"
                ):
                    ins = ci + 1
                else:
                    break
            m0.insert(ins, d_tmp)

    _sanitize_excerpt_boundaries(p_copy)
    return serialize_musicxml(out_root)


def build_tour_archive_zip(
    xml_bytes: bytes,
    *,
    roster_preset: str = "classical_12_10_8_8_6",
    archive_code: str = "",
    conductor: str = "",
    optimize_multirests: bool = True,
) -> tuple[bytes, dict]:
    """Package a self-contained Orchestra Tour & Library Archive ZIP (Full Score + Parts + Manifest PDF + SHA-256 manifest.json)."""
    roster_key = _normalize_roster_preset(roster_preset)
    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("MusicXML contains no <part> elements.")
    max_bars = max((len(p.findall("./measure")) for p in parts), default=0)
    if max_bars == 0:
        raise ValueError("Score contains no measures.")

    # B26: Sync master structural marks (rehearsals, tempos, fermatas) BEFORE consolidating multirests so
    # synced landmarks (e.g. Rasch, attacca, rehearsal marks) always break multi-measure rest spans cleanly!
    work_root = copy.deepcopy(root)
    if len(work_root.findall("./part")) >= 2:
        from symscore.orchestra_v092 import _sync_structural_marks_tree

        _sync_structural_marks_tree(work_root, preserve_part_only_rehearsals=True)
    synced_bytes = serialize_musicxml(work_root)

    # Optimize multirests ONCE on the synced full score BEFORE slicing individual parts so EVERY part preserves all score-wide landmarks
    # AND share mr_rep with build_library_manifest_pdf to eliminate duplicate full-score scans!
    opt_bytes, mr_rep = optimize_multirest_layout(synced_bytes, mark_tacet=bool(optimize_multirests))
    manifest_pdf, meta = build_library_manifest_pdf(
        xml_bytes,
        roster_preset=roster_key,
        archive_code=archive_code,
        conductor=conductor,
        _precomputed_mr_rep=mr_rep,
    )

    src_root = parse_musicxml(opt_bytes) if optimize_multirests else work_root
    src_parts = src_root.findall("./part")
    header_nodes = [
        ch for ch in src_root
        if isinstance(ch.tag, str) and ch.tag not in ("part-list", "part")
    ]
    sp_by_id = {
        (sp.get("id") or "").strip(): sp
        for sp in src_root.findall("./part-list/score-part")
    }
    first_bar_row = [p.find("./measure") for p in src_parts]
    bar1_bpm, bar1_tempo_lbl = _extract_tempo_across_parts([m for m in first_bar_row if m is not None])

    full_score_arc = "00_FULL_SCORE.mxl" if xml_bytes[:2] == b"PK" else "00_FULL_SCORE.musicxml"

    files_index: list[dict] = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        def _add_entry(arcname: str, data: bytes, kind: str) -> None:
            zf.writestr(arcname, data)
            files_index.append(
                {
                    "path": arcname,
                    "kind": kind,
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )

        _add_entry(full_score_arc, xml_bytes, "full_score")
        _add_entry("00_LIBRARY_MANIFEST.pdf", manifest_pdf, "manifest_pdf")

        for idx, p in enumerate(src_parts, start=1):
            pid = (p.get("id") or f"P{idx}").strip()
            if p.find("./measure") is None:
                continue
            pname = _get_part_name(src_root, pid) or pid
            part_xml = _build_single_part_archive_xml(
                src_root,
                header_nodes,
                sp_by_id.get(pid),
                p,
                part_title=f"{meta['title']} — {pname}",
                bar1_bpm=bar1_bpm,
                bar1_tempo_lbl=bar1_tempo_lbl,
            )
            arc = f"parts/{idx:02d}_{_safe_filename_slug(pname, pid)}.musicxml"
            _add_entry(arc, part_xml, "part_score")

        manifest_json = {
            **meta,
            "generated_utc": datetime.now(timezone.utc).isoformat(),
            "optimize_multirests": bool(optimize_multirests),
            "files": files_index,
        }
        zf.writestr("manifest.json", json.dumps(manifest_json, ensure_ascii=False, indent=2).encode("utf-8"))

    zip_bytes = buf.getvalue()
    meta["file_count"] = len(files_index) + 1
    meta["zip_bytes"] = len(zip_bytes)
    meta["summary_zh"] = (
        f"巡演与谱库归档包 {meta['archive_code']}：含总谱、{meta['part_count']} 份优化分谱（共 {meta['total_desk_folders']} 谱夹）、"
        f"A4 谱库出入库清单 PDF 与 SHA-256 校验清单（{len(zip_bytes) / 1024:.1f} KB）"
    )
    meta["summary_en"] = (
        f"Tour & Library Archive {meta['archive_code']}: Full Score, {meta['part_count']} optimized parts ({meta['total_desk_folders']} folders), "
        f"A4 Check-In/Out Manifest PDF & SHA-256 manifest.json ({len(zip_bytes) / 1024:.1f} KB)"
    )
    return zip_bytes, meta
