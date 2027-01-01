"""v0.6.0 Orchestral Librarian Pro Engine:
1. Automated Cue Notes (`generate_cue_notes`, `strip_cue_notes`) before long rest re-entries
   with exact donor->sounding->target transposition, automatic multi-rest breaking, MusicXML 4.0
   XSD compliance, and MuseScore 4 parity.
2. Bidirectional Concert Pitch <-> Transposed Pitch (`convert_score_pitch_mode`) using
   MusicXML 4.0 `<defaults><concert-score/></defaults>` + `<for-part><part-transpose>` lossless round-trip.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, ROUND_HALF_UP
from fractions import Fraction
import copy
import math
from pathlib import Path
from typing import Literal, NamedTuple

from lxml import etree

from symscore.ops import (
    _clear_multimeasure_rest_hints,
    _format_num_frac,
    _get_part_name,
    _insert_multimeasure_rest_hints,
    _measure_is_whole_rest_only,
    _resolve_part_ids,
    _scale_measure_durations,
    _set_note_voice_and_stem,
    _strip_cue_notes as _ops_strip_cue_notes,
    _transpose_part_dom,
    measure_extent,
    serialize_musicxml,
)
from symscore.theory import InstrumentSpec, load_theory
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml

# Prominent orchestral cue donor priority (higher = preferred cue source when active)
_DONOR_PRIORITY_BY_ID: dict[str, int] = {
    "violin_1": 100,
    "violin": 95,
    "flute": 92,
    "oboe": 90,
    "clarinet_bb": 88,
    "clarinet_a": 88,
    "trumpet_bb": 86,
    "trumpet_c": 86,
    "horn_f": 84,
    "cello": 82,
    "bassoon": 80,
    "viola": 78,
    "trombone": 74,
    "contrabass": 70,
    "tuba": 65,
    "timpani": 60,
}

_CLEF_CENTER_MIDI: dict[tuple[str, str], int] = {
    ("G", "2"): 71,  # B4 (treble middle line)
    ("C", "3"): 60,  # C4 (alto middle line)
    ("C", "4"): 57,  # A3 (tenor middle line)
    ("F", "4"): 50,  # D3 (bass middle line)
}

_OPENING_ATTR_BLOCKERS = {"note", "backup", "forward"}


def _find_opening_attributes(measure: etree._Element) -> etree._Element | None:
    """Return an <attributes> element occurring before any note/backup/forward, else None."""
    for ch in measure:
        if ch.tag == "attributes":
            return ch
        if ch.tag in _OPENING_ATTR_BLOCKERS:
            return None
    return None


def _ensure_opening_attributes(measure: etree._Element) -> etree._Element:
    attr = _find_opening_attributes(measure)
    if attr is not None:
        return attr
    attr = etree.Element("attributes")
    insert_pos = 0
    for ch in measure:
        if ch.tag in ("print", "barline") and ch.get("location", "left") == "left":
            insert_pos += 1
            continue
        break
    measure.insert(insert_pos, attr)
    return attr


def _elem_text(el: etree._Element | None) -> str:
    return "".join(el.itertext()).strip() if el is not None else ""


def _set_clean_text(el: etree._Element, text: str) -> None:
    """Replace full element text content, removing embedded XML comments/PIs that would concatenate (GM2_02/GM3_05)."""
    for child in list(el):
        el.remove(child)
    el.text = text


def _read_transpose_tuple(tr_el: etree._Element) -> tuple[int, int | None, int]:
    """Read (chromatic_total, diatonic_total_or_None, octave_change) from <transpose> or <part-transpose>.
    Rejects ANY non-integer microtonal chromatic shift via exact Decimal (GM3_04/B9-08b.2h)."""
    oct_ch = int(_elem_text(tr_el.find("octave-change")) or "0")
    chrom_txt = _elem_text(tr_el.find("chromatic")) or "0"
    try:
        chrom_dec = Decimal(chrom_txt)
    except Exception as exc:
        raise ValueError(f"Invalid chromatic transposition ({chrom_txt!r})") from exc
    if not chrom_dec.is_finite() or chrom_dec != chrom_dec.to_integral_value():
        raise ValueError(f"Microtonal chromatic transposition ({chrom_txt}) is not supported")
    chrom = int(chrom_dec) + 12 * oct_ch
    diat_txt = _elem_text(tr_el.find("diatonic"))
    if diat_txt:
        diat: int | None = int(diat_txt) + 7 * oct_ch
    elif chrom == 0 and oct_ch == 0:
        diat = 0
    else:
        diat = None
    return chrom, diat, oct_ch


_STEPS = ("C", "D", "E", "F", "G", "A", "B")
_STEP_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_MIDI_SIMPLIFY: dict[int, tuple[str, int]] = {
    0: ("C", 0),
    1: ("C", 1),
    2: ("D", 0),
    3: ("E", -1),
    4: ("E", 0),
    5: ("F", 0),
    6: ("F", 1),
    7: ("G", 0),
    8: ("A", -1),
    9: ("A", 0),
    10: ("B", -1),
    11: ("B", 0),
}


class _PitchInterval(NamedTuple):
    semitones: int
    diatonic: int | None


def _pitch_interval_from_semitones(chrom: int, diat: int | None = None) -> _PitchInterval:
    """Pure-Python exact diatonic/chromatic interval (zero music21 import overhead for cue notes)."""
    if chrom == 0:
        return _PitchInterval(0, 0)
    if diat is not None and diat != 0:
        # Reject contradictory/malformed (chrom, diat) pairs matching music21's chromatic fallback (B5/GM05)
        if ((chrom > 0) != (diat > 0)) or abs(chrom - diat * (12.0 / 7.0)) > 3.5:
            return _PitchInterval(chrom, None)
        return _PitchInterval(chrom, diat)
    return _PitchInterval(chrom, None)


def _interval_from_semitones(chrom: int, diat: int | None = None):
    """music21 Interval helper used by `_transpose_part_dom` in `convert_score_pitch_mode`."""
    from music21 import interval as m21_iv

    if chrom == 0:
        return m21_iv.Interval(0)
    if diat is not None and diat != 0:
        generic = m21_iv.GenericInterval(diat + (1 if diat > 0 else -1))
        try:
            return m21_iv.intervalFromGenericAndChromatic(generic, m21_iv.ChromaticInterval(chrom))
        except Exception:
            pass
    return m21_iv.Interval(chrom)


def _part_written_to_sounding(
    part: etree._Element, inst: InstrumentSpec | None, is_concert_score: bool
) -> list[tuple[int, int | None, int]]:
    """Return per-measure opening written->sounding (chrom, diat_or_None, oct_ch) for staff 1,
    carrying across bars from the latest measure-time transposition event (safe under <backup>)."""
    measures = part.findall("./measure")
    if is_concert_score:
        cur: tuple[int, int | None, int] = (0, 0, 0)
    elif inst is not None and inst.transposition_semitones != 0:
        cur = (
            inst.transposition_semitones,
            inst.transposition_diatonic,
            int(inst.transposition_semitones / 12),
        )
    else:
        cur = (0, 0, 0)

    out: list[tuple[int, int | None, int]] = []
    cur_div = Fraction(1)
    for m in measures:
        events: list[tuple[Fraction, int, tuple[int, int | None, int]]] = []
        scan_t = Fraction(0)
        seq = 0
        for ch in m:
            if not isinstance(ch.tag, str):
                continue
            if ch.tag == "attributes":
                df = _parse_pos_fraction(_elem_text(ch.find("divisions")))
                if df is not None:
                    cur_div = df
                for tr in ch.findall("transpose"):
                    if tr.get("number") is None or _norm_staff_num(tr.get("number")) == "1":
                        events.append((scan_t, seq, _read_transpose_tuple(tr)))
                        seq += 1
            elif ch.tag == "backup":
                df = _parse_pos_fraction(_elem_text(ch.find("duration")))
                if df is not None:
                    scan_t = max(Fraction(0), scan_t - df / cur_div)
            elif ch.tag == "forward":
                df = _parse_pos_fraction(_elem_text(ch.find("duration")))
                if df is not None:
                    scan_t += df / cur_div
            elif ch.tag == "note" and ch.find("grace") is None and ch.find("chord") is None:
                df = _parse_pos_fraction(_elem_text(ch.find("duration")))
                if df is not None:
                    scan_t += df / cur_div
        open_tr_evs = [e for e in events if e[0] == 0]
        bar_open_tr = max(open_tr_evs, key=lambda e: e[1])[2] if open_tr_evs else cur
        out.append(bar_open_tr)
        if events:
            cur = max(events, key=lambda e: (e[0], e[1]))[2]
    return out


_DEFAULT_CLEF_LINE = {"G": "2", "F": "4", "C": "3", "percussion": "2", "TAB": "5"}
_CLEF_LINE_CENTER_MIDI = {
    ("G", "1"): 74, ("G", "2"): 71, ("G", "3"): 67, ("G", "4"): 64, ("G", "5"): 60,
    ("C", "1"): 67, ("C", "2"): 64, ("C", "3"): 60, ("C", "4"): 57, ("C", "5"): 53,
    ("F", "1"): 60, ("F", "2"): 57, ("F", "3"): 53, ("F", "4"): 50, ("F", "5"): 47,
    ("percussion", "2"): 71,
}


def _is_primary_staff1_clef(cl: etree._Element) -> bool:
    """Return True iff `cl` is a primary (non-additional) staff-1 `<clef>` with normalized staff number (C06/C07)."""
    if (cl.get("additional") or "").strip().lower() == "yes":
        return False
    num = cl.get("number")
    return num is None or _norm_staff_num(num) == "1"


def _read_clef_spec(cl: etree._Element | None) -> tuple[str, str, int]:
    """Return `(sign, normalized_line, clef_octave_change)` for a `<clef>` element (C09)."""
    if cl is None:
        return ("G", "2", 0)
    sign = (_elem_text(cl.find("sign")) or "G").strip()
    raw_line = (_elem_text(cl.find("line")) or "").strip()
    norm_line = _norm_staff_num(raw_line) if raw_line else None
    line = norm_line or raw_line or _DEFAULT_CLEF_LINE.get(sign, "2")
    oct_txt = (_elem_text(cl.find("clef-octave-change")) or "").strip()
    try:
        oct_ch = int(oct_txt) if oct_txt else 0
    except ValueError:
        oct_ch = 0
    return (sign, line, oct_ch)


def _clef_center_midi_for_spec(spec: tuple[str, str, int]) -> float:
    """Return exact written-pitch center MIDI for any `(sign, line, clef_octave_change)` (C09)."""
    base = float(_CLEF_LINE_CENTER_MIDI.get((spec[0], spec[1]), _CLEF_CENTER_MIDI.get((spec[0], spec[1]), 71)))
    return base + 12.0 * float(spec[2])


def _measure_primary_clef_events(
    measure: etree._Element,
    start_div: Fraction = Fraction(1),
) -> tuple[list[tuple[Fraction, int, etree._Element]], Fraction]:
    """Return chronological `(onset_q, seq, clef_el)` primary staff-1 clef events in `measure` (C04)."""
    cur_div = start_div if start_div > 0 else Fraction(1)
    cur_t = Fraction(0)
    seq = 0
    evs: list[tuple[Fraction, int, etree._Element]] = []
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            df = _parse_pos_fraction(_elem_text(ch.find("divisions")))
            if df is not None:
                cur_div = df
            for cl in ch.findall("./clef"):
                if _is_primary_staff1_clef(cl):
                    evs.append((cur_t, seq, cl))
                    seq += 1
        elif ch.tag == "backup":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - (df / cur_div))
        elif ch.tag == "forward":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                cur_t += df / cur_div
        elif ch.tag == "note" and ch.find("grace") is None and ch.find("chord") is None:
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                cur_t += df / cur_div
    return evs, cur_div


def _part_clef_per_measure(part: etree._Element) -> list[tuple[str, str]]:
    """Return opening `(sign, line)` entering each measure using primary staff-1 clefs (C06/C07/C09)."""
    return [(s, l) for s, l, _ in _part_clef_spec_per_measure(part)]


def _part_clef_spec_per_measure(
    part: etree._Element,
    *,
    default_clef: tuple[str, str, int] = ("G", "2", 0),
) -> list[tuple[str, str, int]]:
    """Return opening `(sign, line, oct_change)` entering each measure using chronological primary staff-1 clefs (C01/C04/C06/C07/C09/C20)."""
    cur: tuple[str, str, int] = default_clef
    cur_div = Fraction(1)
    out: list[tuple[str, str, int]] = []
    for m in part.findall("./measure"):
        evs, cur_div = _measure_primary_clef_events(m, cur_div)
        open_evs = [e for e in evs if e[0] == 0]
        if open_evs:
            cur = _read_clef_spec(max(open_evs, key=lambda e: e[1])[2])
        out.append(cur)
        if evs:
            cur = _read_clef_spec(max(evs, key=lambda e: (e[0], e[1]))[2])
    return out


def _leading_opening_attributes(measure: etree._Element) -> list[etree._Element]:
    """Return ALL `<attributes>` elements occurring at onset 0 (before any timed `<note>`/`<backup>`/`<forward>`; zero-duration `<grace/>` notes do not advance onset — B03/B21/B9-01b)."""
    out: list[etree._Element] = []
    for ch in measure:
        if ch.tag == "attributes":
            out.append(ch)
        elif ch.tag == "note":
            if ch.find("grace") is not None:
                continue
            break
        elif ch.tag in ("backup", "forward"):
            break
    return out


def _part_full_clef_per_measure(part: etree._Element) -> list[etree._Element | None]:
    """Return a deep-copied active primary staff-1 `<clef>` element entering each measure chronologically (B20b/B20c/C04/C06/C07)."""
    cur: etree._Element | None = None
    cur_div = Fraction(1)
    out: list[etree._Element | None] = []
    for m in part.findall("./measure"):
        evs, cur_div = _measure_primary_clef_events(m, cur_div)
        open_evs = [e for e in evs if e[0] == 0]
        if open_evs:
            cur = copy.deepcopy(max(open_evs, key=lambda e: e[1])[2])
        out.append(copy.deepcopy(cur) if cur is not None else None)
        if evs:
            cur = copy.deepcopy(max(evs, key=lambda e: (e[0], e[1]))[2])
    return out


def _part_is_pitched(part: etree._Element, inst: InstrumentSpec | None) -> bool:
    if inst is not None and not inst.pitched:
        return False
    for cl in part.findall("./measure/attributes/clef"):
        # C06: Ignore additional="yes" auxiliary clefs when classifying pitched vs percussion parts!
        if (cl.get("additional") or "").strip().lower() == "yes":
            continue
        if (cl.findtext("sign") or "").strip().lower() == "percussion":
            return False
    has_unpitched = part.find("./measure/note/unpitched") is not None
    has_pitched = part.find("./measure/note/pitch") is not None
    if has_unpitched and not has_pitched:
        return False
    return True


def _parse_pos_fraction(text: str | None) -> Fraction | None:
    if not text or not text.strip():
        return None
    try:
        val = Fraction(Decimal(text.strip()))
    except (InvalidOperation, ValueError):
        return None
    return val if val > 0 else None


def _format_div_fraction(val: Fraction) -> str:
    """Format exact non-scientific MusicXML positive-divisions decimal (never '1e-05' — GM6_05)."""
    return _format_num_frac(val)


def _part_divisions_per_measure(part: etree._Element) -> tuple[list[Fraction], list[Fraction]]:
    """Return (opening_divs, exit_divs) per measure as exact Fractions (handling decimal divisions like 1.5)."""
    cur = Fraction(1)
    opening: list[Fraction] = []
    exiting: list[Fraction] = []
    for m in part.findall("./measure"):
        open_attr = _find_opening_attributes(m)
        if open_attr is not None:
            dv = _parse_pos_fraction(_elem_text(open_attr.find("divisions")))
            if dv is not None:
                cur = dv
        opening.append(cur)
        for attr in m.findall("./attributes"):
            dv = _parse_pos_fraction(_elem_text(attr.find("divisions")))
            if dv is not None:
                cur = dv
        exiting.append(cur)
    return opening, exiting


def _count_measure_playable_notes(measure: etree._Element, *, include_unpitched: bool = False) -> int:
    """Fast single-pass count of playable (pitched, or also unpitched when requested) non-cue, non-grace, non-rest staff-1 notes."""
    count = 0
    for ch in measure:
        if ch.tag != "note":
            continue
        has_notehead = False
        skip = False
        staff_ok = True
        for sub in ch:
            stag = sub.tag
            if stag == "pitch" or (include_unpitched and stag == "unpitched"):
                has_notehead = True
            elif stag in ("cue", "grace", "rest"):
                skip = True
                break
            elif stag == "staff":
                if (_norm_staff_num(_elem_text(sub) or "1") or "1") != "1":
                    staff_ok = False
                    break
        if has_notehead and not skip and staff_ok:
            count += 1
    return count


def _measure_playable_notes(measure: etree._Element) -> list[etree._Element]:
    return [
        n
        for n in measure.findall("./note")
        if n.find("cue") is None
        and n.find("grace") is None
        and n.find("rest") is None
        and n.find("pitch") is not None
        and (_norm_staff_num(_elem_text(n.find("staff")) or "1") or "1") == "1"
    ]


def _abbreviate_part_name(root: etree._Element, part_id: str) -> str:
    sp = next((s for s in root.findall("./part-list/score-part") if s.get("id") == part_id), None)
    if sp is not None:
        abbr = (sp.findtext("part-abbreviation") or "").strip()
        if abbr:
            return abbr
    name = _get_part_name(root, part_id)
    return name[:18].strip() or part_id


def _parse_alter_decimal(txt: str | None) -> Decimal:
    s = (txt or "").strip()
    if not s:
        return Decimal(0)
    try:
        d = Decimal(s)
        return d if d.is_finite() else Decimal(0)
    except InvalidOperation:
        return Decimal(0)


def _format_fixed_alter(val: Decimal | float) -> tuple[str | None, Decimal]:
    """Format MusicXML 4.0 XSD-legal fixed-point decimal alter (never scientific notation!)
    and return `(text_or_None, actual_written_Decimal)` so MIDI always matches written XML (GM04/GM2_03)."""
    dec = val if isinstance(val, Decimal) else Decimal(str(val))
    if not dec.is_finite() or abs(dec) < Decimal("1e-9"):
        return None, Decimal(0)
    dec = dec.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    if dec == 0:
        return None, Decimal(0)
    if dec == dec.to_integral_value():
        iv = int(dec)
        return str(iv), Decimal(iv)
    s = format(dec.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s, dec


def _transpose_single_pitch_el(pitch_el: etree._Element, iv: _PitchInterval) -> int:
    """Transpose a <pitch> element in-place via exact Decimal diatonic/chromatic math,
    preserving arbitrary microtones (e.g. alter=0.25 / 1.4999995), stripping comment fragments inside
    numeric children, and enharmonically respelling double accidentals & out-of-range octaves
    before clamping into [0, 9] (GM01/GM04/GM05/GM2_02/GM2_03)."""
    step_el = pitch_el.find("step")
    step = (_elem_text(step_el) or "C").upper()
    if step not in _STEP_PC:
        step = "C"
    alt_el = pitch_el.find("alter")
    alter_dec = _parse_alter_decimal(_elem_text(alt_el))
    base_alt = int(alter_dec.to_integral_value(rounding=ROUND_HALF_EVEN))
    micro_rem = alter_dec - Decimal(base_alt)
    oct_el = pitch_el.find("octave")
    octave = int(_elem_text(oct_el) or "4")

    old_midi = (octave + 1) * 12 + _STEP_PC[step] + base_alt
    target_midi = old_midi + iv.semitones

    if iv.semitones == 0:
        new_step, new_base_alt, new_oct = step, base_alt, octave
    elif iv.diatonic is not None and iv.diatonic != 0:
        new_abs_d = octave * 7 + _STEPS.index(step) + iv.diatonic
        new_oct, new_sidx = divmod(new_abs_d, 7)
        new_step = _STEPS[new_sidx]
        new_base_alt = target_midi - ((new_oct + 1) * 12 + _STEP_PC[new_step])
    else:
        new_step, new_base_alt = _MIDI_SIMPLIFY[target_midi % 12]
        new_oct = (target_midi - _STEP_PC[new_step] - new_base_alt) // 12 - 1

    # Respell unreadable double/triple accidentals AND out-of-range octaves (GM01: e.g. B#-1 -> C0, Cb10 -> B9)
    # BEFORE clamping octave into [0, 9], preserving exact microtonal remainder (B2/GM05/GM2_03)!
    if abs(new_base_alt) >= 2 or new_oct < 0 or new_oct > 9:
        new_step, new_base_alt = _MIDI_SIMPLIFY[target_midi % 12]
        new_oct = (target_midi - _STEP_PC[new_step] - new_base_alt) // 12 - 1

    clamped_oct = max(0, min(9, int(new_oct)))
    if step_el is None:
        step_el = etree.Element("step")
        pitch_el.insert(0, step_el)
    _set_clean_text(step_el, new_step)
    new_alt_dec = Decimal(new_base_alt) + micro_rem
    alt_str, written_alt_dec = _format_fixed_alter(new_alt_dec)
    if alt_str is not None:
        if alt_el is None:
            alt_el = etree.Element("alter")
            # GM9_05: Always anchor <alter> immediately after <step>, even if comments precede <step>!
            step_el.addnext(alt_el)
        _set_clean_text(alt_el, alt_str)
    elif alt_el is not None:
        pitch_el.remove(alt_el)
        alt_el = None
    if oct_el is None:
        oct_el = etree.Element("octave")
        (alt_el if alt_el is not None else step_el).addnext(oct_el)
    _set_clean_text(oct_el, str(clamped_oct))
    exact_midi_dec = Decimal((clamped_oct + 1) * 12 + _STEP_PC[new_step]) + written_alt_dec
    return int(exact_midi_dec.to_integral_value(rounding=ROUND_HALF_EVEN))


def _find_free_cue_voice(measure: etree._Element) -> str:
    used = {_elem_text(n.find("voice")) or "1" for n in measure.findall("./note")}
    for cand in ("2", "3", "4", "5", "6", "7", "8"):
        if cand not in used:
            return cand
    return "9"


_SHARP_ORDER = ("F", "C", "G", "D", "A", "E", "B")
_FLAT_ORDER = ("B", "E", "A", "D", "G", "C", "F")
_ALTER_TO_ACC_NAME = {-2: "flat-flat", -1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp"}
_NOTE_ACCIDENTAL_AFTER = frozenset({"grace", "cue", "chord", "pitch", "unpitched", "rest", "duration", "tie", "instrument", "footnote", "level", "voice", "type", "dot"})
_ATTR_CHILD_ORDER = (
    "footnote",
    "level",
    "divisions",
    "key",
    "time",
    "staves",
    "part-symbol",
    "instruments",
    "clef",
    "staff-details",
    "transpose",
    "for-part",
    "directive",
    "measure-style",
)
_CHROM_TO_DIAT = {0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 3, 7: 4, 8: 5, 9: 5, 10: 6, 11: 6}


def _insert_attr_ordered(attr: etree._Element, el: etree._Element) -> None:
    """Insert an `<attributes>` child element in strict MusicXML 4.0 XSD order."""
    if el.tag not in _ATTR_CHILD_ORDER:
        attr.append(el)
        return
    target_idx = _ATTR_CHILD_ORDER.index(el.tag)
    pos = next(
        (
            i
            for i, ch in enumerate(attr)
            if isinstance(ch.tag, str)
            and ch.tag in _ATTR_CHILD_ORDER
            and _ATTR_CHILD_ORDER.index(ch.tag) > target_idx
        ),
        len(attr),
    )
    attr.insert(pos, el)


def _default_diatonic_for_chromatic(chrom: int) -> int:
    sign = -1 if chrom < 0 else 1
    octs, rem = divmod(abs(int(chrom)), 12)
    return sign * (octs * 7 + _CHROM_TO_DIAT[rem])


def _key_default_alters(fifths: int) -> dict[str, int]:
    """Return diatonic step -> key-signature default alter (-1/0/+1) for `fifths` in [-7, +7]."""
    out = {s: 0 for s in ("C", "D", "E", "F", "G", "A", "B")}
    f = max(-7, min(7, int(fifths)))
    if f > 0:
        for s in _SHARP_ORDER[:f]:
            out[s] = 1
    elif f < 0:
        for s in _FLAT_ORDER[:-f]:
            out[s] = -1
    return out


def _insert_accidental_ordered(note_el: etree._Element, acc_el: etree._Element) -> None:
    """Insert `<accidental>` in valid MusicXML 4.0 `<note>` order, ignoring XML comments and PIs."""
    ins_at = 0
    for idx, ch in enumerate(note_el):
        if not isinstance(ch.tag, str):
            continue
        if ch.tag in _NOTE_ACCIDENTAL_AFTER:
            ins_at = idx + 1
        else:
            break
    note_el.insert(ins_at, acc_el)


def _collect_measure_key_timeline(
    measure: etree._Element,
    default_fifths: int,
    *,
    start_div: Fraction = Fraction(1),
    staff: str = "1",
) -> list[tuple[Fraction, int]]:
    """Return sorted chronological `(onset_q, fifths)` key-signature changes for `staff` in `measure` (B06/B21)."""
    cur_div = start_div if start_div > 0 else Fraction(1)
    cur_t = Fraction(0)
    changes: list[tuple[Fraction, int, int]] = [(Fraction(0), 0, int(default_fifths))]
    seq = 1
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_pos_fraction(_elem_text(ch.find("divisions")))
            if dv is not None:
                cur_div = dv
            for k in ch.findall("./key"):
                if k.get("number") in (None, staff):
                    txt = _elem_text(k.find("fifths"))
                    if txt:
                        try:
                            changes.append((cur_t, seq, int(txt)))
                            seq += 1
                        except ValueError:
                            pass
        elif ch.tag == "backup":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - df / cur_div)
        elif ch.tag == "forward":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                cur_t += df / cur_div
        elif ch.tag == "note":
            if ch.find("chord") is None and ch.find("grace") is None:
                df = _parse_pos_fraction(_elem_text(ch.find("duration")))
                if df is not None:
                    cur_t += df / cur_div
    changes.sort(key=lambda x: (x[0], x[1]))
    # Collapse to latest change at each onset
    out: list[tuple[Fraction, int]] = []
    for oq, _, fv in changes:
        if out and out[-1][0] == oq:
            out[-1] = (oq, fv)
        else:
            out.append((oq, fv))
    return out


def _sync_notes_accidentals_for_key(
    notes: list[etree._Element],
    active_fifths: int,
    *,
    note_onsets: list[Fraction] | None = None,
    key_timeline: list[tuple[Fraction, int]] | None = None,
) -> None:
    """Recompute exact MusicXML 4.0 `<accidental>` elements for a chronological list of notes (honoring mid-bar key changes — B21)."""
    state: dict[tuple[str, str, int], int] = {}
    last_f_by_staff: dict[str, int] = {}
    for idx_n, n in enumerate(notes):
        eff_f = int(active_fifths)
        if note_onsets is not None and key_timeline and idx_n < len(note_onsets):
            nq = note_onsets[idx_n]
            for koq, kfv in key_timeline:
                if koq <= nq:
                    eff_f = kfv
                else:
                    break
        staff = _elem_text(n.find("staff")) or "1"
        if last_f_by_staff.get(staff) != eff_f:
            for k in [k for k in state if k[0] == staff]:
                del state[k]
            last_f_by_staff[staff] = eff_f
        defaults = _key_default_alters(eff_f)
        p = n.find("pitch")
        if p is None:
            continue
        st = (_elem_text(p.find("step")) or "").upper()
        oc_s = _elem_text(p.find("octave"))
        if st not in defaults or not oc_s:
            continue
        try:
            oc = int(oc_s)
        except ValueError:
            continue
        alt_dec = _parse_alter_decimal(_elem_text(p.find("alter")))
        alt_int = int(round(float(alt_dec)))
        if abs(alt_dec - Decimal(alt_int)) > Decimal("1e-4") or alt_int not in _ALTER_TO_ACC_NAME:
            continue
        key = (staff, st, oc)
        expected = state.get(key, defaults[st])
        for old_acc in list(n.findall("accidental")):
            n.remove(old_acc)
        if alt_int != expected:
            acc_el = etree.Element("accidental")
            acc_el.text = _ALTER_TO_ACC_NAME[alt_int]
            _insert_accidental_ordered(n, acc_el)
            state[key] = alt_int


def _norm_staff_num(raw: str | None) -> str | None:
    """Normalize MusicXML positive-integer staff numbers (e.g. '01', '+1', '02' -> '1', '2') (B9-05b.1a/B9-05b.3)."""
    if raw is None:
        return None
    txt = raw.strip()
    if not txt:
        return None
    try:
        val = int(txt)
    except ValueError:
        return None
    return str(val) if val >= 1 else None


def _sync_measure_accidentals_for_key(
    measure: etree._Element,
    active_fifths: int,
    *,
    start_div: Fraction = Fraction(1),
    staff_fifths: dict[str, int] | None = None,
    skip_staves: set[str] | None = None,
    initial_nontrad_staves: set[str] | None = None,
) -> Fraction:
    """Recompute exact `<accidental>` elements in `measure` sorted chronologically across `<key>` (incl. `<key-step>`) & `<backup>`/`<forward>` (B06/B9-08a.2a)."""
    cur_div = start_div if start_div > 0 else Fraction(1)
    cur_t = Fraction(0)
    last_onset = Fraction(0)
    # Unified chronological event stream: (onset, prio[0=key, 1=note], seq, payload)
    timeline: list[tuple[Fraction, int, int, tuple]] = []
    seq = 0
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_pos_fraction(_elem_text(ch.find("divisions")))
            if dv is not None:
                cur_div = dv
            for k in ch.findall("./key"):
                raw_kn = k.get("number")
                knum = None if raw_kn is None else _norm_staff_num(raw_kn)
                if raw_kn is not None and knum is None:
                    continue
                if k.find("key-step") is not None:
                    timeline.append((cur_t, 0, seq, ("key_nontrad", knum)))
                    seq += 1
                    continue
                txt = _elem_text(k.find("fifths"))
                if txt:
                    try:
                        fv = int(txt)
                    except ValueError:
                        continue
                    timeline.append((cur_t, 0, seq, ("key", knum, fv)))
                    seq += 1
        elif ch.tag == "backup":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - df / cur_div)
        elif ch.tag == "forward":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                cur_t += df / cur_div
        elif ch.tag == "note":
            is_ch = ch.find("chord") is not None
            is_gr = ch.find("grace") is not None
            if not is_ch:
                last_onset = cur_t
            onset = last_onset
            if ch.find("pitch") is not None:
                staff = _norm_staff_num(_elem_text(ch.find("staff"))) or "1"
                timeline.append((onset, 1, seq, ("note", staff, ch)))
                seq += 1
            if not is_ch and not is_gr:
                df = _parse_pos_fraction(_elem_text(ch.find("duration")))
                if df is not None:
                    cur_t += df / cur_div

    timeline.sort(key=lambda item: (item[0], item[1], item[2]))
    cur_global_f = int(active_fifths)
    cur_staff_f: dict[str, int] = {_norm_staff_num(k) or k: v for k, v in (staff_fifths or {}).items()}
    norm_skip: set[str] = {_norm_staff_num(s) or s for s in (skip_staves or ())}
    cur_nontrad_global = False
    cur_nontrad_staff: dict[str, bool] = {_norm_staff_num(s) or s: True for s in (initial_nontrad_staves or ())}
    state: dict[tuple[str, str, int], int] = {}
    last_f_by_staff: dict[str, int] = {}

    for _, _, _, payload in timeline:
        if payload[0] == "key_nontrad":
            knum = payload[1]
            if knum is None:
                cur_nontrad_global = True
                cur_nontrad_staff.clear()
                state.clear()
                last_f_by_staff.clear()
            else:
                cur_nontrad_staff[knum] = True
                for sk in [sk for sk in state if sk[0] == knum]:
                    del state[sk]
                last_f_by_staff.pop(knum, None)
            continue
        if payload[0] == "key":
            knum, fv = payload[1], payload[2]
            if knum is None:
                if cur_nontrad_global or any(cur_nontrad_staff.values()):
                    state.clear()
                    last_f_by_staff.clear()
                cur_global_f = fv
                cur_staff_f.clear()
                cur_nontrad_global = False
                cur_nontrad_staff.clear()
            else:
                if cur_nontrad_staff.get(knum, cur_nontrad_global):
                    for sk in [sk for sk in state if sk[0] == knum]:
                        del state[sk]
                    last_f_by_staff.pop(knum, None)
                cur_staff_f[knum] = fv
                cur_nontrad_staff[knum] = False
            continue
        _, staff, n = payload
        if staff in norm_skip or cur_nontrad_staff.get(staff, cur_nontrad_global):
            continue
        eff_f = cur_staff_f.get(staff, cur_global_f)
        if last_f_by_staff.get(staff) != eff_f:
            for k in [k for k in state if k[0] == staff]:
                del state[k]
            last_f_by_staff[staff] = eff_f
        defaults = _key_default_alters(eff_f)
        p = n.find("pitch")
        if p is None:
            continue
        st = (_elem_text(p.find("step")) or "").upper()
        oc_s = _elem_text(p.find("octave"))
        if st not in defaults or not oc_s:
            continue
        try:
            oc = int(oc_s)
        except ValueError:
            continue
        alt_dec = _parse_alter_decimal(_elem_text(p.find("alter")))
        alt_int = int(round(float(alt_dec)))
        if abs(alt_dec - Decimal(alt_int)) > Decimal("1e-4") or alt_int not in _ALTER_TO_ACC_NAME:
            continue
        key = (staff, st, oc)
        expected = state.get(key, defaults[st])
        for old_acc in list(n.findall("accidental")):
            n.remove(old_acc)
        if alt_int != expected:
            acc_el = etree.Element("accidental")
            acc_el.text = _ALTER_TO_ACC_NAME[alt_int]
            _insert_accidental_ordered(n, acc_el)
            state[key] = alt_int
    return cur_div


def _part_all_fifths(part: etree._Element) -> list[int]:
    """Return EVERY `<key><fifths>` integer across ALL `<attributes>` (opening + mid-measure) in `part` (B22)."""
    out: list[int] = []
    for f_el in part.findall("./measure/attributes/key/fifths"):
        txt = _elem_text(f_el)
        if txt:
            try:
                out.append(int(txt))
            except ValueError:
                pass
    return out


def _part_staves_fifths_per_measure(part: etree._Element, staves_count: int) -> list[dict[str, int | None]]:
    """Return opening `{staff_str: fifths | None}` per measure using musical onset chronology (`None` = non-traditional key) (B03/B22-SW)."""
    st_keys = [str(s) for s in range(1, max(1, staves_count) + 1)]
    cur: dict[str, int | None] = {s: 0 for s in st_keys}
    cur_div = Fraction(1)
    out: list[dict[str, int | None]] = []
    for m in part.findall("./measure"):
        # Scan entire measure chronologically so onset-0 keys after <backup> count as opening AND later-beat keys win at exit!
        cur_t = Fraction(0)
        best_open: dict[str, tuple[int, int | None]] = {}
        best_exit: dict[str, tuple[Fraction, int, int | None]] = {}
        seq = 0
        for ch in m:
            if not isinstance(ch.tag, str):
                continue
            if ch.tag == "attributes":
                dv_txt = _elem_text(ch.find("divisions"))
                if dv_txt:
                    dv_v = _parse_pos_fraction(dv_txt)
                    if dv_v is not None:
                        cur_div = dv_v
                for k in ch.findall("./key"):
                    f_el = k.find("fifths")
                    if k.find("key-step") is not None or f_el is None:
                        fv: int | None = None
                    else:
                        txt = _elem_text(f_el)
                        if not txt:
                            continue
                        try:
                            fv_i = int(txt)
                        except ValueError:
                            continue
                        m_txt = (_elem_text(k.find("mode")) or "").lower()
                        # B9-08a.1b: Represent explicit keyless 0/none as None so switch-bar synthesis never emits a keyed sig during keyless segment!
                        fv = None if (fv_i == 0 and m_txt == "none") else fv_i
                    raw_kn = k.get("number")
                    kn = None if raw_kn is None else _norm_staff_num(raw_kn)
                    targets = st_keys if raw_kn is None else ([kn] if (kn is not None and kn in cur) else [])
                    for s in targets:
                        if cur_t == 0:
                            best_open[s] = (seq, fv)
                        prev = best_exit.get(s)
                        if prev is None or (cur_t, seq) >= (prev[0], prev[1]):
                            best_exit[s] = (cur_t, seq, fv)
                    seq += 1
            elif ch.tag == "backup":
                df = _parse_pos_fraction(_elem_text(ch.find("duration")))
                if df is not None:
                    cur_t = max(Fraction(0), cur_t - df / cur_div)
            elif ch.tag == "forward":
                df = _parse_pos_fraction(_elem_text(ch.find("duration")))
                if df is not None:
                    cur_t += df / cur_div
            elif ch.tag == "note":
                if ch.find("grace") is None and ch.find("chord") is None:
                    df = _parse_pos_fraction(_elem_text(ch.find("duration")))
                    if df is not None:
                        cur_t += df / cur_div
        open_map = dict(cur)
        for s, (_sq, fv) in best_open.items():
            open_map[s] = fv
        out.append(open_map)
        for s, (_oq, _sq, fv) in best_exit.items():
            cur[s] = fv
    return out


def _part_fifths_per_measure(part: etree._Element, *, staff: str = "1") -> list[int]:
    """Return active opening key-signature `<fifths>` at each measure index of `part` for `staff` (B03/B21)."""
    st_num = int(staff) if staff.isdigit() else 1
    st_list = _part_staves_fifths_per_measure(part, max(st_num, _part_staves_count(part)))
    return [int(v) if (v := row.get(staff, row.get("1", 0))) is not None else 0 for row in st_list]


def _part_has_keyless_mode_marker(part: etree._Element) -> bool:
    """Return True ONLY if EVERY `<key>` in `part` is explicitly open/keyless (`fifths==0` AND `mode=='none'`) (B22/B9-08d)."""
    keys = part.findall("./measure/attributes/key")
    if not keys:
        return False
    for k in keys:
        if k.find("key-step") is not None:
            return False
        f_txt = _elem_text(k.find("fifths"))
        try:
            f_val = int(f_txt) if f_txt else 0
        except ValueError:
            return False
        m_txt = (_elem_text(k.find("mode")) or "").lower()
        if f_val != 0 or m_txt != "none":
            return False
    return True


def _transpose_fifths_by_interval(old_fifths: int, iv) -> int:
    """Compute exact MusicXML fifths in [-7, +7] after transposing `old_fifths` by `iv`."""
    if iv.semitones % 12 == 0:
        return int(old_fifths)
    from music21 import key as m21_key

    ks = m21_key.KeySignature(int(old_fifths)).asKey("major")
    new_f = ks.transpose(iv).sharps
    if new_f > 7:
        new_f -= 12
    elif new_f < -7:
        new_f += 12
    return int(new_f)


def _zero_measure_keys(measure: etree._Element, *, mark_mode_none: bool = False, ensure_on_first: bool = False) -> int:
    """Force all `<key><fifths>` in `measure` to 0 in strict MusicXML 4.0 XSD child order (fifths, mode?) (B05a/B9-05c).

    Drops orphaned `<key-octave>` elements (incl. `cancel="yes"`) because zeroing removes all key-signature
    accidentals and `<cancel>`, preventing MusicXML 4.0 specification violations. Returns number of `<key>` elements touched.
    """
    keys = measure.findall("./attributes/key")
    # B9-07.2: Reject zeroing microtonal non-traditional key/pitch to keyless brass before stripping key signature!
    if any(k.find("key-step") is not None for k in keys):
        for k_el in keys:
            for ka in k_el.findall("./key-alter"):
                ka_d = _parse_alter_decimal(_elem_text(ka))
                if ka_d != ka_d.to_integral_value():
                    raise ValueError("Microtonal non-traditional <key-alter> cannot be zeroed to keyless brass without manual review")
        for n_alt in measure.findall("./note/pitch/alter"):
            alt_d = _parse_alter_decimal(_elem_text(n_alt))
            if alt_d != alt_d.to_integral_value():
                raise ValueError("Microtonal non-traditional key/pitch cannot be zeroed to keyless brass without manual review")
    touched = 0
    if ensure_on_first:
        lead_keys = [k for la in _leading_opening_attributes(measure) for k in la.findall("./key")]
        if not lead_keys:
            attr = _ensure_opening_attributes(measure)
            k_el = etree.Element("key")
            etree.SubElement(k_el, "fifths").text = "0"
            if mark_mode_none:
                etree.SubElement(k_el, "mode").text = "none"
            _insert_attr_ordered(attr, k_el)
            touched += 1
    for k_el in keys:
        orig_mode_el = k_el.find("mode")
        orig_mode_txt = (_elem_text(orig_mode_el) or "").lower() if orig_mode_el is not None else ""
        desired_mode = "none" if mark_mode_none else (orig_mode_txt if (orig_mode_txt and orig_mode_txt != "none") else None)
        elem_children = [ch for ch in k_el if isinstance(ch.tag, str)]
        has_non_elem = len(elem_children) != len(k_el)
        already_ok = (
            not has_non_elem
            and len(elem_children) == (2 if desired_mode is not None else 1)
            and elem_children[0].tag == "fifths"
            and _elem_text(elem_children[0]) == "0"
            and len(elem_children[0]) == 0
            and (
                desired_mode is None
                or (
                    elem_children[1].tag == "mode"
                    and _elem_text(elem_children[1]).lower() == desired_mode
                    and len(elem_children[1]) == 0
                )
            )
        )
        if already_ok:
            continue
        k_attrib = dict(k_el.attrib)
        k_el.clear()
        k_el.attrib.update(k_attrib)
        etree.SubElement(k_el, "fifths").text = "0"
        if desired_mode is not None:
            etree.SubElement(k_el, "mode").text = desired_mode
        touched += 1
    return touched


def _part_has_explicit_tonal_mode(part: etree._Element) -> bool:
    """Return True if ANY `<key>` in `part` carries an explicit tonal `<mode>` (e.g. major/minor/dorian) (B9-08c.1b)."""
    return any(
        (_elem_text(k.find("mode")) or "").lower() not in ("", "none")
        for k in part.findall("./measure/attributes/key")
    )


def _part_has_mixed_keyless_and_plain_zero(part: etree._Element) -> bool:
    """Return True when `part` mixes explicit `0/none` keyless segments with plain `0` keyed exits (B9-08a.1/B9-08b.2d)."""
    has_kl = False
    has_plain0 = False
    for k in part.findall("./measure/attributes/key"):
        if k.find("key-step") is not None:
            continue
        f_txt = _elem_text(k.find("fifths"))
        try:
            fv = int(f_txt) if f_txt else None
        except ValueError:
            fv = None
        if fv != 0:
            continue
        m_txt = (_elem_text(k.find("mode")) or "").lower()
        if m_txt == "none":
            has_kl = True
        elif m_txt == "":
            has_plain0 = True
    return has_kl and has_plain0


def _is_keyless_brass_part(part: etree._Element, inst, ref_concert_fifths: int | None, tr_fifths_delta: int) -> bool:
    """Detect Berlin-Philharmonic keyless Horn/Trumpet in Transposed scores.

    Only returns True when a Horn/Trumpet has all written fifths == 0 AND the score's concert key
    implies a non-zero keyed written signature (never misclassifies F Horn in Concert F, explicit tonal mode, or mixed 0/none+0!).
    """
    if inst is None or ref_concert_fifths is None:
        return False
    iid = (getattr(inst, "id", "") or "").lower()
    if not (iid.startswith("horn") or iid.startswith("trumpet")):
        return False
    expected_written_fifths = ref_concert_fifths - tr_fifths_delta
    if expected_written_fifths == 0:
        return False
    if part.find("./measure/attributes/key/key-step") is not None:
        return False
    # B9-08c.1b & B9-08a.1: Explicit tonal <mode> or mixed 0/none + plain-0 exit blocks whole-part keyless inference!
    if _part_has_explicit_tonal_mode(part) or _part_has_mixed_keyless_and_plain_zero(part):
        return False
    all_f = _part_all_fifths(part)
    return bool(all_f) and all(f == 0 for f in all_f)


def _build_donor_transpose_timeline(
    donor_measure: etree._Element,
    donor_div_f: Fraction,
    donor_open_tr: tuple[int, int | None, int],
) -> list[tuple[Fraction, tuple[int, int | None, int]]]:
    """Map chronological quarter-beat onset -> active staff-1 donor `<transpose>` handling `<backup>`/`<forward>` (C03)."""
    timeline: list[tuple[Fraction, tuple[int, int | None, int]]] = [(Fraction(0), donor_open_tr)]
    scan_div = donor_div_f if donor_div_f > 0 else Fraction(1)
    scan_t = Fraction(0)
    for ch in donor_measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            df = _parse_pos_fraction(_elem_text(ch.find("divisions")))
            if df is not None:
                scan_div = df
            for tr in ch.findall("transpose"):
                if tr.get("number") is None or _norm_staff_num(tr.get("number")) == "1":
                    try:
                        timeline.append((scan_t, _read_transpose_tuple(tr)))
                    except ValueError:
                        pass
        elif ch.tag == "backup":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                scan_t = max(Fraction(0), scan_t - (df / scan_div))
        elif ch.tag == "forward":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                scan_t += df / scan_div
        elif ch.tag == "note" and ch.find("grace") is None and ch.find("chord") is None:
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                scan_t += df / scan_div
    timeline.sort(key=lambda item: item[0])
    return timeline


def _lookup_transpose_timeline(
    timeline: list[tuple[Fraction, tuple[int, int | None, int]]],
    t_pos: Fraction,
    fallback: tuple[int, int | None, int],
) -> tuple[int, int | None, int]:
    active = fallback
    for ev_t, ev_tr in timeline:
        if ev_t <= t_pos:
            active = ev_tr
        else:
            break
    return active


def _estimate_donor_cue_written_midis(
    donor_measure: etree._Element,
    donor_div: Fraction,
    donor_open_tr: tuple[int, int | None, int],
    target_tr: tuple[int, int | None, int],
    target_measure: etree._Element | None = None,
    target_div: Fraction = Fraction(1),
) -> list[float]:
    """Estimate written MIDI pitches of donor staff-1 primary voice transposed into target's chronological written transposition (C03a/C03b)."""
    active_voices = sorted(
        {
            _elem_text(n.find("voice")) or "1"
            for n in donor_measure.findall("./note")
            if n.find("cue") is None
            and n.find("grace") is None
            and n.find("pitch") is not None
            and (_norm_staff_num(_elem_text(n.find("staff")) or "1") or "1") == "1"
        },
        key=lambda v: (not v.isdecimal(), int(v) if v.isdecimal() else v),
    )
    if not active_voices:
        return []
    primary_v = active_voices[0]
    d_div_f = donor_div if donor_div > 0 else Fraction(1)
    tr_timeline = _build_donor_transpose_timeline(donor_measure, d_div_f, donor_open_tr)
    tgt_timeline = (
        _build_donor_transpose_timeline(target_measure, target_div if target_div > 0 else Fraction(1), target_tr)
        if target_measure is not None
        else [(Fraction(0), target_tr)]
    )
    step_pc = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    cur_div = d_div_f
    cur_t = Fraction(0)
    last_start = Fraction(0)
    cue_t = Fraction(0)
    prev_kept = False
    out: list[float] = []
    for ch in donor_measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            df = _parse_pos_fraction(_elem_text(ch.find("divisions")))
            if df is not None:
                cur_div = df
            continue
        if ch.tag == "backup":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - (df / cur_div))
            prev_kept = False
            continue
        if ch.tag == "forward":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                cur_t += df / cur_div
            prev_kept = False
            continue
        if ch.tag != "note" or ch.find("grace") is not None:
            continue
        is_chord = ch.find("chord") is not None
        df = _parse_pos_fraction(_elem_text(ch.find("duration")))
        dur_q = (df / cur_div) if df is not None else Fraction(0)
        note_start = last_start if is_chord else cur_t
        if not is_chord:
            last_start = cur_t
            cur_t += dur_q
        if (
            ch.find("cue") is not None
            or (_elem_text(ch.find("voice")) or "1") != primary_v
            or (_norm_staff_num(_elem_text(ch.find("staff")) or "1") or "1") != "1"
        ):
            if not is_chord:
                prev_kept = False
            continue
        if is_chord and not prev_kept:
            continue
        if not is_chord:
            if note_start < cue_t:
                prev_kept = False
                continue
            cue_t = note_start + dur_q
        prev_kept = True
        p_el = ch.find("pitch")
        if p_el is None:
            continue
        st = (_elem_text(p_el.find("step")) or "").upper()
        oc_s = _elem_text(p_el.find("octave"))
        if st not in step_pc or not oc_s:
            continue
        try:
            oc = int(oc_s)
        except ValueError:
            continue
        alt = float(_parse_alter_decimal(_elem_text(p_el.find("alter"))))
        eff_d_tr = _lookup_transpose_timeline(tr_timeline, note_start, donor_open_tr)
        eff_t_tr = _lookup_transpose_timeline(tgt_timeline, note_start, target_tr)
        written_midi = (oc + 1) * 12 + step_pc[st] + alt + float(eff_d_tr[0] - eff_t_tr[0])
        out.append(written_midi)
    return out


def _choose_pitched_cue_clef(avg_written_midi: float, target_spec: tuple[str, str, int]) -> tuple[str, str] | None:
    """Choose a standard orchestral cue clef (G2/C3/F4) when donor register sits >=12 semitones outside target clef (C09)."""
    tgt_center = _clef_center_midi_for_spec(target_spec)
    tgt_dist = abs(avg_written_midi - tgt_center)
    if tgt_dist < 12.0:
        return None
    candidates = (("G", "2"), ("F", "4"), ("C", "3"))
    best = min(candidates, key=lambda c: abs(avg_written_midi - float(_CLEF_CENTER_MIDI[c])))
    if (best[0], best[1], 0) == target_spec:
        return None
    best_dist = abs(avg_written_midi - float(_CLEF_CENTER_MIDI[best]))
    if best_dist <= tgt_dist - 6.0:
        return best
    return None


def _alloc_unique_xml_id(base_id: str, used_ids: set[str] | None, *, suffix: str = "") -> str:
    """Allocate a guaranteed-unique XML xs:ID checking the FINAL complete ID including `-hex-` suffix (X01)."""
    cand = f"{base_id}{suffix}"
    if used_ids is None:
        return cand
    if cand not in used_ids:
        used_ids.add(cand)
        return cand
    n = 2
    while True:
        cand = f"{base_id}-{n}{suffix}"
        if cand not in used_ids:
            used_ids.add(cand)
            return cand
        n += 1


def _copy_donor_bar_as_cue(
    target_measure: etree._Element,
    donor_measure: etree._Element,
    *,
    target_div: Fraction,
    donor_div: Fraction,
    donor_open_tr: tuple[int, int | None, int],
    target_tr: tuple[int, int | None, int],
    donor_label: str | None,
    clef_center_midi: float,
    fit_octave: bool,
    target_fifths: int = 0,
    donor_fifths: int = 0,
    cue_clef_override: tuple[str, str] | tuple[str, str, str] | None = None,
    target_staves: int = 1,
    fixed_oct_adj: int | None = None,
    used_ids: set[str] | None = None,
) -> tuple[Fraction, int, dict | None, str | None]:
    """Overlay donor_measure's lowest active pitched voice on staff 1 onto target_measure as <cue/> notes.
    Handles mid-measure donor & target <divisions> and <transpose> changes (C03b), strips XML IDs to preserve
    XSD uniqueness (X01), and emits <note><cue/><rest/> for donor skips/gaps."""
    active_voices = sorted(
        {
            _elem_text(n.find("voice")) or "1"
            for n in donor_measure.findall("./note")
            if n.find("cue") is None
            and n.find("grace") is None
            and n.find("pitch") is not None
            and (_norm_staff_num(_elem_text(n.find("staff")) or "1") or "1") == "1"
        },
        key=lambda v: (not v.isdecimal(), int(v) if v.isdecimal() else v),
    )
    if not active_voices:
        return target_div, 0, None, None
    primary_v = active_voices[0]

    # Collect all divisions & rational durations used within target & donor measures (incl. mid-measure target divisions — GM4_09!)
    t_div_f = target_div if target_div > 0 else Fraction(1)
    d_div_f = donor_div if donor_div > 0 else Fraction(1)
    out_div = int(t_div_f.numerator) if t_div_f.denominator == 1 else max(1, int(math.ceil(float(t_div_f))))
    raw_quarts: list[Fraction] = [Fraction(1) / t_div_f, Fraction(1) / d_div_f]
    target_cur_f = t_div_f
    target_has_mid_div = False
    # GM9_10: Do NOT include finite-decimal <offset> denominators in out_div LCM (would overflow MuseScore int32 readInt!);
    # because Fraction(1)/target_cur_f is in raw_quarts, out_div / target_cur_f is an integer so finite-decimal offsets stay exact!
    for ch in target_measure:
        if ch.tag == "attributes":
            df = _parse_pos_fraction(_elem_text(ch.find("divisions")))
            if df is not None:
                if df != target_cur_f:
                    target_has_mid_div = True
                target_cur_f = df
                raw_quarts.append(Fraction(1) / target_cur_f)
        elif ch.tag in ("note", "backup", "forward"):
            if ch.tag == "note" and ch.find("grace") is not None:
                continue
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                raw_quarts.append(df / target_cur_f)
    donor_cur_f = d_div_f
    for ch in donor_measure:
        if ch.tag == "attributes":
            df = _parse_pos_fraction(_elem_text(ch.find("divisions")))
            if df is not None:
                donor_cur_f = df
        elif ch.tag in ("note", "backup", "forward"):
            if ch.tag == "note" and ch.find("grace") is not None:
                continue
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                raw_quarts.append(df / donor_cur_f)
    for q in raw_quarts:
        out_div = math.lcm(out_div, q.denominator)

    def _net_iv(d_tr: tuple[int, int | None, int], t_tr: tuple[int, int | None, int]) -> _PitchInterval:
        net_chrom = d_tr[0] - t_tr[0]
        if (d_tr[1] is not None or d_tr[0] == 0) and (t_tr[1] is not None or t_tr[0] == 0):
            net_diat: int | None = (d_tr[1] or 0) - (t_tr[1] or 0)
        else:
            net_diat = None
        return _pitch_interval_from_semitones(net_chrom, net_diat)

    # First pass: map measure-time transposition changes for BOTH donor & target using shared chronological helper (C03a/C03b)!
    tr_timeline_q = _build_donor_transpose_timeline(donor_measure, d_div_f, donor_open_tr)
    tgt_tr_timeline_q = _build_donor_transpose_timeline(target_measure, t_div_f, target_tr)

    def _net_iv_at_time(t_pos: int) -> _PitchInterval:
        t_q = Fraction(t_pos, out_div)
        return _net_iv(
            _lookup_transpose_timeline(tr_timeline_q, t_q, donor_open_tr),
            _lookup_transpose_timeline(tgt_tr_timeline_q, t_q, target_tr),
        )

    cur_donor_div = d_div_f
    cue_events: list[etree._Element] = []
    pitched_cue_entries: list[tuple[etree._Element, object]] = []
    prev_kept_note = False
    donor_t = 0
    last_note_start = 0
    cue_t = 0

    for ch in donor_measure:
        if ch.tag == "attributes":
            df = _parse_pos_fraction(_elem_text(ch.find("divisions")))
            if df is not None:
                cur_donor_div = df
            continue
        if ch.tag == "backup":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                donor_t = max(0, donor_t - int((df / cur_donor_div) * out_div))
            prev_kept_note = False
            continue
        if ch.tag == "forward":
            df = _parse_pos_fraction(_elem_text(ch.find("duration")))
            if df is not None:
                donor_t += int((df / cur_donor_div) * out_div)
            prev_kept_note = False
            continue
        if ch.tag != "note":
            continue
        if ch.find("grace") is not None:
            continue
        is_chord = ch.find("chord") is not None
        df = _parse_pos_fraction(_elem_text(ch.find("duration")))
        dur_val = int((df / cur_donor_div) * out_div) if df is not None else 0
        note_start = last_note_start if is_chord else donor_t
        if not is_chord:
            last_note_start = donor_t
            donor_t += dur_val

        if ch.find("cue") is not None:
            continue
        if (_elem_text(ch.find("voice")) or "1") != primary_v:
            continue
        if (_norm_staff_num(_elem_text(ch.find("staff")) or "1") or "1") != "1":
            if not is_chord:
                prev_kept_note = False
            continue
        if is_chord and not prev_kept_note:
            continue
        if not is_chord:
            if note_start < cue_t:
                prev_kept_note = False
                continue
            if note_start > cue_t:
                gap_rest = etree.Element("note")
                etree.SubElement(gap_rest, "cue")
                etree.SubElement(gap_rest, "rest")
                etree.SubElement(gap_rest, "duration").text = str(note_start - cue_t)
                cue_events.append(gap_rest)
                cue_t = note_start
            cue_t += dur_val

        note_iv = _net_iv_at_time(note_start)
        cn = copy.deepcopy(ch)
        for el in cn.iter():
            el.attrib.pop("id", None)
        d_sub = cn.find("duration")
        if d_sub is not None and df is not None:
            _set_clean_text(d_sub, str(dur_val))
        # GM9_04: Scale donor cue note divisions-based attributes (attack, release, bend/release/@offset) by out_div / cur_donor_div!
        from symscore.ops import _scale_note_div_attrs

        _scale_note_div_attrs(cn, Fraction(out_div) / cur_donor_div)
        for strip_tag in ("lyric", "instrument", "staff", "tie"):
            for sub in list(cn.findall(strip_tag)):
                cn.remove(sub)
        if note_iv.semitones % 12 != 0:
            for acc in list(cn.findall("accidental")):
                cn.remove(acc)
        for not_el in list(cn.findall("notations")):
            for sub_tag in ("tied", "slur"):
                for sub in list(not_el.findall(sub_tag)):
                    not_el.remove(sub)
            if len(not_el) == 0:
                cn.remove(not_el)
        cn.insert(0, etree.Element("cue"))
        cue_events.append(cn)
        prev_kept_note = True
        if cn.find("pitch") is not None:
            pitched_cue_entries.append((cn, note_iv))

    if not pitched_cue_entries:
        return target_div, 0, None, None

    # Transpose all cue pitches using each note's exact active transposition interval
    midis: list[int] = []
    any_pitch_changed = False
    for cn, note_iv in pitched_cue_entries:
        p_el = cn.find("pitch")
        if p_el is not None:
            old_step = _elem_text(p_el.find("step")).upper()
            old_alt_dec = _parse_alter_decimal(_elem_text(p_el.find("alter")))
            midis.append(_transpose_single_pitch_el(p_el, note_iv))
            new_step = _elem_text(p_el.find("step")).upper()
            new_alt_dec = _parse_alter_decimal(_elem_text(p_el.find("alter")))
            if new_step != old_step or abs(new_alt_dec - old_alt_dec) > Decimal("1e-6"):
                any_pitch_changed = True
                for acc in list(cn.findall("accidental")):
                    cn.remove(acc)

    if fit_octave and midis:
        if fixed_oct_adj is not None:
            oct_adj = int(fixed_oct_adj)
        else:
            avg_midi = sum(midis) / len(midis)
            cand_adj = int(round((clef_center_midi - avg_midi) / 12.0))
            oct_adj = cand_adj if abs(avg_midi - clef_center_midi) >= 16 else 0
        if oct_adj != 0:
            oct_iv = _pitch_interval_from_semitones(oct_adj * 12, oct_adj * 7)
            for cn, _ in pitched_cue_entries:
                p_el = cn.find("pitch")
                if p_el is not None:
                    _transpose_single_pitch_el(p_el, oct_iv)

    # v1.0.0-beta7 (B21): Recompute target-key written <accidental> honoring mid-bar target <key> changes!
    target_key_tl = _collect_measure_key_timeline(target_measure, target_fifths, start_div=t_div_f, staff="1")
    has_mid_target_key = len(target_key_tl) > 1 or target_key_tl[0][1] != target_fifths
    if any_pitch_changed or target_fifths != donor_fifths or has_mid_target_key:
        # Derive exact quarter-beat onset for each pitched cue note inside `cue_events`
        cue_t = Fraction(0)
        cue_last_t = Fraction(0)
        ev_onset_by_id: dict[int, Fraction] = {}
        for ev in cue_events:
            if ev.tag == "forward":
                df = _parse_pos_fraction(_elem_text(ev.find("duration")))
                if df is not None:
                    cue_t += df / Fraction(out_div)
            elif ev.tag == "note":
                is_ch = ev.find("chord") is not None
                is_gr = ev.find("grace") is not None
                if not is_ch:
                    cue_last_t = cue_t
                ev_onset_by_id[id(ev)] = cue_last_t
                if not is_ch and not is_gr:
                    df = _parse_pos_fraction(_elem_text(ev.find("duration")))
                    if df is not None:
                        cue_t += df / Fraction(out_div)
        cue_notes_list = [cn for cn, _ in pitched_cue_entries]
        cue_onsets_list = [ev_onset_by_id.get(id(cn), Fraction(0)) for cn in cue_notes_list]
        _sync_notes_accidentals_for_key(
            cue_notes_list,
            target_fifths,
            note_onsets=cue_onsets_list,
            key_timeline=target_key_tl,
        )

    clef_change_info: dict | None = None
    if cue_clef_override is not None:
        # C18: Locate the LAST chronological onset-0 primary staff-1 <clef> (including after <backup> returning to t=0)!
        t_clef_evs, _ = _measure_primary_clef_events(target_measure, t_div_f)
        t_open_clefs = [e for e in t_clef_evs if e[0] == 0]
        existing_cl = max(t_open_clefs, key=lambda e: e[1])[2] if t_open_clefs else None
        existing_attr = existing_cl.getparent() if existing_cl is not None else _ensure_opening_attributes(target_measure)
        cid_base = cue_clef_override[2] if len(cue_clef_override) > 2 and cue_clef_override[2] else None
        if existing_cl is not None and existing_attr is not None:
            ex_spec = _read_clef_spec(existing_cl)
            if ex_spec != (cue_clef_override[0], cue_clef_override[1], 0):
                orig_hex = etree.tostring(existing_cl, encoding="utf-8").hex()
                ex_num = existing_cl.get("number")
                existing_attr.remove(existing_cl)
                cl_el = etree.Element("clef")
                if ex_num is not None:
                    cl_el.set("number", _norm_staff_num(ex_num) or ex_num)
                elif target_staves > 1:
                    cl_el.set("number", "1")
                if cid_base:
                    cl_el.set("id", _alloc_unique_xml_id(cid_base, used_ids, suffix=f"-hex-{orig_hex}"))
                etree.SubElement(cl_el, "sign").text = cue_clef_override[0]
                etree.SubElement(cl_el, "line").text = cue_clef_override[1]
                _insert_attr_ordered(existing_attr, cl_el)
                clef_change_info = {"k": "cue", "s": cue_clef_override[0], "l": cue_clef_override[1], "o": 0, "orig": orig_hex}
        else:
            attr_c = _ensure_opening_attributes(target_measure)
            cl_el = etree.Element("clef")
            if target_staves > 1:
                cl_el.set("number", "1")
            if cid_base:
                cl_el.set("id", _alloc_unique_xml_id(cid_base, used_ids))
            etree.SubElement(cl_el, "sign").text = cue_clef_override[0]
            etree.SubElement(cl_el, "line").text = cue_clef_override[1]
            _insert_attr_ordered(attr_c, cl_el)
            clef_change_info = {"k": "cue", "s": cue_clef_override[0], "l": cue_clef_override[1], "o": 0, "orig": None}

    # Safe to mutate target_measure divisions now that we confirmed valid pitched cues exist (handles mid-bar divisions + offsets — GM4_09/GM5_07!)
    out_div_f = Fraction(out_div)
    if out_div_f != t_div_f or target_has_mid_div:
        from symscore.editor import _insert_divisions_ordered
        from symscore.ops import _scale_jump_divisions_attr, _scale_note_div_attrs

        cur_t_scale_div = t_div_f
        open_attr_t = _find_opening_attributes(target_measure)
        for ch in list(target_measure):
            if ch.tag == "attributes":
                d_sub = ch.find("divisions")
                if d_sub is not None:
                    df = _parse_pos_fraction(_elem_text(d_sub))
                    if df is not None:
                        cur_t_scale_div = df
                    if ch is not open_attr_t:
                        ch.remove(d_sub)
                        if len(ch) == 0:
                            target_measure.remove(ch)
            elif ch.tag in ("note", "backup", "forward", "figured-bass"):
                seg_fac = out_div_f / cur_t_scale_div
                dur_el = ch.find("duration")
                if dur_el is not None:
                    df = _parse_pos_fraction(_elem_text(dur_el))
                    if df is not None:
                        _set_clean_text(dur_el, _format_num_frac(df * seg_fac))
                if ch.tag == "note":
                    _scale_note_div_attrs(ch, seg_fac)
            elif ch.tag in ("direction", "harmony", "sound", "listening"):
                seg_fac = out_div_f / cur_t_scale_div
                for off_el in (*ch.findall("./offset"), *ch.findall("./sound/offset"), *ch.findall("./listening/offset")):
                    off_txt = _elem_text(off_el)
                    if off_txt:
                        try:
                            off_f = Fraction(Decimal(off_txt))
                            _set_clean_text(off_el, _format_num_frac(off_f * seg_fac))
                        except (InvalidOperation, ValueError):
                            pass
                if ch.tag == "sound":
                    _scale_jump_divisions_attr(ch, seg_fac)
                elif ch.tag == "direction":
                    for snd_el in ch.findall("./sound"):
                        _scale_jump_divisions_attr(snd_el, seg_fac)
            elif ch.tag == "barline":
                _scale_jump_divisions_attr(ch, out_div_f / cur_t_scale_div)
        attr = _ensure_opening_attributes(target_measure)
        d_el = attr.find("divisions")
        if d_el is None:
            d_el = etree.Element("divisions")
            _insert_divisions_ordered(attr, d_el)
        _set_clean_text(d_el, str(out_div))

    cue_voice = _find_free_cue_voice(target_measure)
    for ev in cue_events:
        if ev.tag == "note":
            _set_note_voice_and_stem(ev, cue_voice, "up" if ev.find("rest") is None else None)
        elif ev.tag == "forward":
            v_el = ev.find("voice")
            if v_el is None:
                v_el = etree.Element("voice")
                st_el = ev.find("staff")
                if st_el is not None:
                    st_el.addprevious(v_el)
                else:
                    ev.append(v_el)
            v_el.text = cue_voice

    trailing_barlines: list[etree._Element] = []
    for ch in list(target_measure):
        if ch.tag == "barline" and ch.get("location", "right") == "right":
            trailing_barlines.append(ch)
            target_measure.remove(ch)

    _, target_cursor = measure_extent(target_measure)
    if target_cursor > 0:
        bkp = etree.SubElement(target_measure, "backup")
        etree.SubElement(bkp, "duration").text = _format_num_frac(Fraction(target_cursor))

    if donor_label:
        d = etree.SubElement(target_measure, "direction", placement="above")
        dt = etree.SubElement(d, "direction-type")
        w = etree.SubElement(dt, "words")
        w.set("font-style", "italic")
        w.set("font-size", "8")
        w.text = donor_label
        etree.SubElement(d, "voice").text = cue_voice

    for ev in cue_events:
        target_measure.append(ev)

    for bl in trailing_barlines:
        target_measure.append(bl)

    return out_div_f, len(pitched_cue_entries), clef_change_info, cue_voice


def strip_cue_notes(
    source: Path | str | bytes,
    output_path: Path | str | None = None,
    *,
    target_parts: list[str] | None = None,
) -> tuple[bytes, dict]:
    """Remove `<note><cue/>` overlays cleanly via `ops._strip_cue_notes` (handling inline rest
    substitution, backup/forward cursor reconciliation, global-direction preservation, and
    post-MuseScore cue instrument labels)."""
    root = parse_musicxml(source)
    selected_ids = _resolve_part_ids(root, target_parts)
    removed_notes = 0
    for part in root.findall("./part"):
        if selected_ids is not None and part.get("id", "") not in selected_ids:
            continue
        removed_notes += _ops_strip_cue_notes(part)
        if selected_ids is not None:
            _sanitize_musicxml40_xsd_quirks(part)
    out_bytes = serialize_musicxml(root, sanitize_xsd=(selected_ids is None))
    if output_path is not None:
        Path(output_path).write_bytes(out_bytes)
    return out_bytes, {"removed_cue_notes": removed_notes}


def _append_cue_clef_registry(root: etree._Element, record: dict) -> None:
    """Persist cue-clef & restore records in `<identification><miscellaneous><miscellaneous-field name="gm-cue-clefs">`
    (strict MusicXML 4.0 XSD order; empirically verified to survive MuseScore 4 import/export — C10)."""
    import json as _json

    ident = root.find("./identification")
    if ident is None:
        ident = etree.Element("identification")
        pos = 0
        for idx, ch in enumerate(root):
            if isinstance(ch.tag, str) and ch.tag in ("work", "movement-number", "movement-title"):
                pos = idx + 1
        root.insert(pos, ident)
    misc = ident.find("./miscellaneous")
    if misc is None:
        misc = etree.SubElement(ident, "miscellaneous")
    mf = next((f for f in misc.findall("./miscellaneous-field") if f.get("name") == "gm-cue-clefs"), None)
    records: list = []
    if mf is not None and (mf.text or "").strip():
        try:
            loaded = _json.loads(mf.text)
            if isinstance(loaded, list):
                records = loaded
        except ValueError:
            records = []
    if mf is None:
        mf = etree.SubElement(misc, "miscellaneous-field", name="gm-cue-clefs")
    if record not in records:
        records.append(record)
    mf.text = _json.dumps(records, separators=(",", ":"))


def _generate_cue_notes_tree(
    root: etree._Element,
    *,
    min_rest_bars: int = 8,
    cue_bars: int = 2,
    target_parts: list[str] | None = None,
    fit_octave: bool = True,
    rebuild_multimeasure_rests: bool = False,
    include_unpitched_targets: bool = False,
    allow_cue_clef: bool = False,
) -> dict:
    """In-place tree implementation of `generate_cue_notes` (reused by `auto_prepare_orchestral_score`)."""
    if min_rest_bars < 2:
        raise ValueError("min_rest_bars must be at least 2")
    if cue_bars < 1 or cue_bars > min_rest_bars - 1:
        raise ValueError("cue_bars must be between 1 and min_rest_bars - 1")

    parts = root.findall("./part")
    if len(parts) < 2:
        raise ValueError("Automated Cue Notes require a multi-part score (>= 2 parts)")

    theory = load_theory()
    is_concert = root.find("./defaults/concert-score") is not None
    selected_ids = _resolve_part_ids(root, target_parts)

    part_meta: list[dict] = []
    for p in parts:
        pid = p.get("id", "P1")
        pname = _get_part_name(root, pid)
        inst = theory.resolve_instrument(pname)
        measures = p.findall("./measure")
        open_divs, exit_divs = _part_divisions_per_measure(p)
        pitched_flag = _part_is_pitched(p, inst)
        def_clef = ("G", "2", 0) if pitched_flag else ("percussion", "2", 0)
        part_meta.append(
            {
                "part": p,
                "id": pid,
                "name": pname,
                "abbr": _abbreviate_part_name(root, pid),
                "inst": inst,
                "priority": _DONOR_PRIORITY_BY_ID.get(inst.id, 50) if inst else 40,
                "pitched": pitched_flag,
                "measures": measures,
                "tr": _part_written_to_sounding(p, inst, is_concert),
                "clefs": _part_clef_per_measure(p),
                "clef_specs": _part_clef_spec_per_measure(p, default_clef=def_clef),
                "full_clefs": _part_full_clef_per_measure(p),
                "staves": _part_staves_count(p),
                "fifths": _part_fifths_per_measure(p),
                "divs": open_divs,
                "exit_divs": exit_divs,
                "is_rest": [_measure_is_whole_rest_only(m) for m in measures],
                "note_counts": [_count_measure_playable_notes(m) for m in measures],
                "entrance_counts": [_count_measure_playable_notes(m, include_unpitched=True) for m in measures],
            }
        )

    cues_inserted: list[dict] = []

    for tgt in part_meta:
        if selected_ids is not None and tgt["id"] not in selected_ids:
            continue
        if not tgt["pitched"] and not include_unpitched_targets:
            continue

        measures = tgt["measures"]
        n_bars = len(measures)
        if n_bars < min_rest_bars + 1:
            continue

        part_modified = False
        div_carry_changes: dict[int, Fraction] = {}

        i = 0
        while i < n_bars:
            if not tgt["is_rest"][i]:
                i += 1
                continue
            j = i
            while j < n_bars and tgt["is_rest"][j]:
                j += 1
            run_len = j - i
            if run_len >= min_rest_bars and j < n_bars and (tgt["entrance_counts"][j] if not tgt["pitched"] else tgt["note_counts"][j]) > 0:
                cue_start = j - cue_bars
                cue_indices = list(range(cue_start, j))

                best_donor = None
                best_score = -1.0
                for cand in part_meta:
                    if cand["id"] == tgt["id"] or not cand["pitched"]:
                        continue
                    if len(cand["measures"]) < j:
                        continue
                    counts = [cand["note_counts"][idx] for idx in cue_indices]
                    active_bars = sum(1 for c in counts if c > 0)
                    if active_bars == 0:
                        continue
                    score = float(cand["priority"]) + 40.0 * active_bars + (25.0 if counts[-1] > 0 else 0.0)
                    if max(counts) > 28:
                        score -= 15.0
                    if score > best_score:
                        best_score = score
                        best_donor = cand

                if best_donor is not None:
                    if not part_modified:
                        _clear_multimeasure_rest_hints(tgt["part"])
                        part_modified = True
                    total_cue_notes = 0
                    labeled = False
                    is_unpitched_tgt = not tgt["pitched"]
                    # C01..C10/C20: Compute run-level donor written MIDIs & unified octave adjustment across the entire
                    # cue run using exact inherited + chronological target transposition (even for mixed percussion
                    # switching to Glockenspiel/pitched instruments mid-score — C20!).
                    run_midis: list[float] = []
                    for bar_idx in cue_indices:
                        if best_donor["note_counts"][bar_idx] > 0 and measures[bar_idx].find("./note/cue") is None:
                            run_midis.extend(
                                _estimate_donor_cue_written_midis(
                                    best_donor["measures"][bar_idx],
                                    best_donor["divs"][bar_idx],
                                    best_donor["tr"][bar_idx],
                                    tgt["tr"][bar_idx],
                                    target_measure=measures[bar_idx],
                                    target_div=tgt["divs"][bar_idx],
                                )
                            )
                    avg_run_midi: float | None = (sum(run_midis) / len(run_midis)) if run_midis else None
                    # Determine unified cue register center for run-level octave fit (C02)
                    run_preferred_cue_clef: tuple[str, str] | None = ("G", "2") if is_unpitched_tgt else None
                    if not is_unpitched_tgt and allow_cue_clef and avg_run_midi is not None:
                        for bar_idx in cue_indices:
                            if best_donor["note_counts"][bar_idx] > 0 and measures[bar_idx].find("./note/cue") is None:
                                cand_cc = _choose_pitched_cue_clef(avg_run_midi, tgt["clef_specs"][bar_idx])
                                if cand_cc is not None:
                                    run_preferred_cue_clef = cand_cc
                                    break
                    if run_preferred_cue_clef is not None:
                        run_clef_center = float(_CLEF_CENTER_MIDI.get(run_preferred_cue_clef, 71))
                    else:
                        first_active_idx = next(
                            (bi for bi in cue_indices if best_donor["note_counts"][bi] > 0 and measures[bi].find("./note/cue") is None),
                            cue_start,
                        )
                        run_clef_center = _clef_center_midi_for_spec(tgt["clef_specs"][first_active_idx])
                    if fit_octave and avg_run_midi is not None and abs(avg_run_midi - run_clef_center) >= 16.0:
                        run_oct_adj = int(round((run_clef_center - avg_run_midi) / 12.0))
                    else:
                        run_oct_adj = 0

                    orig_entrance_clef = tgt["full_clefs"][j]
                    used_ids = {el.get("id") for el in root.iter() if isinstance(el.tag, str) and el.get("id")}
                    cue_uid_idx = 1
                    safe_pid = "".join(ch if ch.isalnum() else "_" for ch in tgt["id"]) or "P"
                    while (
                        any(f"gm-cue-clef-{safe_pid}-{ci}-run-{safe_pid}-{cue_start}-{cue_uid_idx}" in used_ids for ci in cue_indices)
                        or f"gm-cue-restore-{safe_pid}-{j}-run-{safe_pid}-{cue_start}-{cue_uid_idx}" in used_ids
                    ):
                        cue_uid_idx += 1
                    run_tag = f"{safe_pid}-{cue_start}-{cue_uid_idx}"
                    cue_restore_id = f"gm-cue-restore-{safe_pid}-{j}-run-{run_tag}"

                    def _clef_is_visible(cl_el: etree._Element) -> bool:
                        return (cl_el.get("print-object") or "").strip().lower() != "no"

                    cur_eff_spec: tuple[str, str, int] = tgt["clef_specs"][cue_start]
                    active_cue_clef_spec: tuple[str, str, int] | None = None
                    clef_owned_by_cue = False
                    visible_clef_owned_by_cue = False
                    run_cue_clef_records: list[dict] = []
                    cue_bars_with_notes: list[int] = []
                    used_cue_voices_by_bar: dict[str, str] = {}

                    for ci_pos, bar_idx in enumerate(cue_indices):
                        t_m = measures[bar_idx]
                        cur_t_div = div_carry_changes.get(bar_idx, tgt["divs"][bar_idx])
                        # C04/C17: Chronological clef events accounting for <backup>/<forward>,
                        # tracking effective clef AND visible clef separately so hidden (print-object="no")
                        # native clefs never suppress visible restoration at entrance bar j!
                        m_clef_evs, _ = _measure_primary_clef_events(t_m, cur_t_div)
                        open_evs = [e for e in m_clef_evs if e[0] == 0]
                        later_evs = [e for e in m_clef_evs if e[0] > 0]
                        has_native_open = bool(open_evs)
                        has_visible_open = any(_clef_is_visible(e[2]) for e in open_evs)
                        has_visible_later = any(_clef_is_visible(e[2]) for e in later_evs)
                        bar_open_spec = _read_clef_spec(max(open_evs, key=lambda e: e[1])[2]) if open_evs else cur_eff_spec
                        bar_exit_override = (
                            _read_clef_spec(max(later_evs, key=lambda e: (e[0], e[1]))[2])
                            if later_evs
                            else None
                        )

                        if t_m.find("./note/cue") is not None or best_donor["note_counts"][bar_idx] == 0:
                            if bar_exit_override is not None:
                                cur_eff_spec = bar_exit_override
                                clef_owned_by_cue = False
                                if has_visible_later:
                                    visible_clef_owned_by_cue = False
                            elif has_native_open:
                                cur_eff_spec = bar_open_spec
                                clef_owned_by_cue = False
                                if has_visible_open:
                                    visible_clef_owned_by_cue = False
                            else:
                                cur_eff_spec = bar_open_spec
                            continue

                        needed_cue_clef: tuple[str, str] | None = None
                        if is_unpitched_tgt:
                            if bar_open_spec != ("G", "2", 0):
                                needed_cue_clef = ("G", "2")
                        elif allow_cue_clef and avg_run_midi is not None:
                            if active_cue_clef_spec is not None and clef_owned_by_cue:
                                if bar_open_spec != active_cue_clef_spec:
                                    needed_cue_clef = (active_cue_clef_spec[0], active_cue_clef_spec[1])
                            else:
                                needed_cue_clef = _choose_pitched_cue_clef(avg_run_midi, bar_open_spec)

                        d_m = best_donor["measures"][bar_idx]
                        d_tr = best_donor["tr"][bar_idx]
                        t_tr = tgt["tr"][bar_idx]
                        bar_clef_override = (
                            (needed_cue_clef[0], needed_cue_clef[1], f"gm-cue-clef-{safe_pid}-{bar_idx}-run-{run_tag}")
                            if needed_cue_clef is not None
                            else None
                        )
                        new_t_div, added, clef_change, used_v = _copy_donor_bar_as_cue(
                            t_m,
                            d_m,
                            target_div=cur_t_div,
                            donor_div=best_donor["divs"][bar_idx],
                            donor_open_tr=d_tr,
                            target_tr=t_tr,
                            donor_label=best_donor["abbr"] if not labeled else None,
                            clef_center_midi=run_clef_center,
                            fit_octave=fit_octave,
                            target_fifths=tgt["fifths"][bar_idx],
                            donor_fifths=best_donor["fifths"][bar_idx],
                            cue_clef_override=bar_clef_override,
                            target_staves=tgt["staves"],
                            fixed_oct_adj=run_oct_adj,
                            used_ids=used_ids,
                        )
                        if added > 0:
                            labeled = True
                            total_cue_notes += added
                            cue_bars_with_notes.append(bar_idx)
                            if used_v:
                                used_cue_voices_by_bar[str(bar_idx)] = used_v
                            if clef_change is not None and needed_cue_clef is not None:
                                clef_change["b"] = bar_idx
                                run_cue_clef_records.append(clef_change)
                                active_cue_clef_spec = (needed_cue_clef[0], needed_cue_clef[1], 0)
                                if bar_exit_override is not None:
                                    cur_eff_spec = bar_exit_override
                                    clef_owned_by_cue = False
                                    visible_clef_owned_by_cue = not has_visible_later
                                else:
                                    cur_eff_spec = active_cue_clef_spec
                                    clef_owned_by_cue = True
                                    visible_clef_owned_by_cue = True
                            else:
                                if bar_exit_override is not None:
                                    cur_eff_spec = bar_exit_override
                                    clef_owned_by_cue = False
                                    if has_visible_later:
                                        visible_clef_owned_by_cue = False
                                elif has_native_open:
                                    cur_eff_spec = bar_open_spec
                                    clef_owned_by_cue = False
                                    if has_visible_open:
                                        visible_clef_owned_by_cue = False
                                else:
                                    cur_eff_spec = bar_open_spec
                        else:
                            if bar_exit_override is not None:
                                clef_owned_by_cue = False
                                if has_visible_later:
                                    visible_clef_owned_by_cue = False
                                cur_eff_spec = bar_exit_override
                            elif has_native_open:
                                clef_owned_by_cue = False
                                if has_visible_open:
                                    visible_clef_owned_by_cue = False
                                cur_eff_spec = bar_open_spec
                            else:
                                cur_eff_spec = bar_open_spec

                        if new_t_div != tgt["exit_divs"][bar_idx]:
                            nxt_idx = bar_idx + 1
                            if nxt_idx < n_bars:
                                nxt_open = _find_opening_attributes(measures[nxt_idx])
                                if nxt_open is None or nxt_open.find("divisions") is None:
                                    from symscore.editor import _insert_divisions_ordered

                                    nxt_attr = _ensure_opening_attributes(measures[nxt_idx])
                                    nd = etree.Element("divisions")
                                    nd.text = _format_div_fraction(tgt["exit_divs"][bar_idx])
                                    _insert_divisions_ordered(nxt_attr, nd)
                            div_carry_changes[bar_idx] = new_t_div

                    # C05/C06/C07/C08/C17/X01: Restore player's visible primary clef at entrance bar whenever
                    # a visible cue clef is still visually displayed entering bar `j` (even if a hidden native clef
                    # intervened at end of bar `j-1`!).
                    if (
                        total_cue_notes > 0
                        and run_cue_clef_records
                        and (clef_owned_by_cue or visible_clef_owned_by_cue)
                        and active_cue_clef_spec is not None
                    ):
                        ent_evs, _ = _measure_primary_clef_events(measures[j], tgt["divs"][j])
                        ent_open_evs = [e for e in ent_evs if e[0] == 0]
                        ent_s1_clef = max(ent_open_evs, key=lambda e: e[1])[2] if ent_open_evs else None
                        if ent_s1_clef is None:
                            expected_ent_spec = (
                                _read_clef_spec(orig_entrance_clef)
                                if orig_entrance_clef is not None
                                else (("percussion", "2", 0) if is_unpitched_tgt else tgt["clef_specs"][j])
                            )
                            if clef_owned_by_cue or expected_ent_spec != active_cue_clef_spec:
                                ent_attr = _ensure_opening_attributes(measures[j])
                                if orig_entrance_clef is not None:
                                    rc_el = copy.deepcopy(orig_entrance_clef)
                                    rc_el.set("id", _alloc_unique_xml_id(cue_restore_id, used_ids))
                                    rc_el.attrib.pop("print-object", None)
                                    rc_el.attrib.pop("additional", None)
                                    if rc_el.get("number") is not None:
                                        rc_el.set("number", _norm_staff_num(rc_el.get("number")) or "1")
                                else:
                                    rc_el = etree.Element("clef", id=_alloc_unique_xml_id(cue_restore_id, used_ids))
                                    fb_sign, fb_line, fb_oct = ("percussion", "2", 0) if is_unpitched_tgt else tgt["clef_specs"][j]
                                    etree.SubElement(rc_el, "sign").text = fb_sign
                                    etree.SubElement(rc_el, "line").text = fb_line
                                    if fb_oct != 0:
                                        etree.SubElement(rc_el, "clef-octave-change").text = str(fb_oct)
                                if tgt["staves"] > 1 and rc_el.get("number") is None:
                                    rc_el.set("number", "1")
                                _insert_attr_ordered(ent_attr, rc_el)
                                rs, rl, ro = _read_clef_spec(rc_el)
                                run_cue_clef_records.append({"b": j, "k": "restore", "s": rs, "l": rl, "o": ro, "orig": None})
                        elif (ent_s1_clef.get("print-object") or "").strip().lower() == "no":
                            # C08: Entrance already has an invisible primary clef — make it visible after a visible cue clef & record orig for strip!
                            orig_ent_hex = etree.tostring(ent_s1_clef, encoding="utf-8").hex()
                            ent_s1_clef.attrib.pop("print-object", None)
                            ent_s1_clef.set("id", _alloc_unique_xml_id(cue_restore_id, used_ids, suffix=f"-hex-{orig_ent_hex}"))
                            rs, rl, ro = _read_clef_spec(ent_s1_clef)
                            run_cue_clef_records.append({"b": j, "k": "restore", "s": rs, "l": rl, "o": ro, "orig": orig_ent_hex})

                    # C10/C11: Persist MuseScore-4 round-trip-safe cue-clef & per-bar cue-voice ledger in <identification><miscellaneous>!
                    if total_cue_notes > 0 and (run_cue_clef_records or used_cue_voices_by_bar):
                        _append_cue_clef_registry(
                            root,
                            {
                                "p": tgt["id"],
                                "pn": tgt["name"].strip().lower(),
                                "cb": cue_bars_with_notes,
                                "bv": used_cue_voices_by_bar,
                                "v": sorted(set(used_cue_voices_by_bar.values())),
                                "clefs": run_cue_clef_records,
                            },
                        )

                    if total_cue_notes > 0:
                        cues_inserted.append(
                            {
                                "target_part_id": tgt["id"],
                                "target_part": tgt["name"],
                                "donor_part_id": best_donor["id"],
                                "donor_part": best_donor["name"],
                                "cue_measures": [measures[idx].get("number", str(idx + 1)) for idx in cue_indices],
                                "entrance_measure": measures[j].get("number", str(j + 1)),
                                "rest_run_bars": run_len,
                                "cue_notes_added": total_cue_notes,
                                "cue_clef": f"{active_cue_clef_spec[0]}{active_cue_clef_spec[1]}" if (active_cue_clef_spec is not None and run_cue_clef_records) else None,
                            }
                        )
            i = j

        if part_modified and rebuild_multimeasure_rests:
            _insert_multimeasure_rest_hints(tgt["part"])

    return {
        "cues_inserted_count": len(cues_inserted),
        "cues": cues_inserted,
        "min_rest_bars": min_rest_bars,
        "cue_bars": cue_bars,
    }


def generate_cue_notes(
    source: Path | str | bytes,
    output_path: Path | str | None = None,
    *,
    min_rest_bars: int = 8,
    cue_bars: int = 2,
    target_parts: list[str] | None = None,
    fit_octave: bool = True,
    rebuild_multimeasure_rests: bool = False,
    include_unpitched_targets: bool = False,
    allow_cue_clef: bool = False,
) -> tuple[bytes, dict]:
    """Automatically generate sounding-accurate transposed Cue Notes before long rest re-entries
    across an orchestral full score."""
    if min_rest_bars < 2:
        raise ValueError("min_rest_bars must be at least 2")
    if cue_bars < 1 or cue_bars > min_rest_bars - 1:
        raise ValueError("cue_bars must be between 1 and min_rest_bars - 1")
    root = parse_musicxml(source)
    selected_ids = _resolve_part_ids(root, target_parts)
    # GM02/GM3_02: Sanitize strictly within the target scope BEFORE rest-run analysis so empty
    # <figured-bass/> etc. never fracture rest runs on the first call, while keeping unselected parts untouched!
    if selected_ids is not None:
        for part in root.findall("./part"):
            if part.get("id", "") in selected_ids:
                _sanitize_musicxml40_xsd_quirks(part)
    else:
        _sanitize_musicxml40_xsd_quirks(root)
    meta = _generate_cue_notes_tree(
        root,
        min_rest_bars=min_rest_bars,
        cue_bars=cue_bars,
        target_parts=target_parts,
        fit_octave=fit_octave,
        rebuild_multimeasure_rests=rebuild_multimeasure_rests,
        include_unpitched_targets=include_unpitched_targets,
        allow_cue_clef=allow_cue_clef,
    )
    # GM4_01: Re-sanitize ONLY target parts after copying cue notes from an unsanitized unselected donor!
    if selected_ids is not None:
        for part in root.findall("./part"):
            if part.get("id", "") in selected_ids:
                _sanitize_musicxml40_xsd_quirks(part)
    else:
        _sanitize_musicxml40_xsd_quirks(root)
    out_bytes = serialize_musicxml(root, sanitize_xsd=False)
    if output_path is not None:
        Path(output_path).write_bytes(out_bytes)
    return out_bytes, meta


def _set_transpose_el(attr: etree._Element, tag: str, chrom: int, diat: int | None, oct_ch: int) -> None:
    """Create `<transpose>` or `<for-part><part-transpose>` in strict MusicXML 4.0 XSD order."""
    base_chrom = chrom - 12 * oct_ch
    base_diat = (diat - 7 * oct_ch) if diat is not None else None
    if tag == "for-part":
        container = etree.Element("for-part")
        tr = etree.SubElement(container, "part-transpose")
        insert_el = container
    else:
        tr = etree.Element("transpose")
        insert_el = tr
    if base_diat is not None:
        etree.SubElement(tr, "diatonic").text = str(base_diat)
    etree.SubElement(tr, "chromatic").text = str(base_chrom)
    if oct_ch != 0:
        etree.SubElement(tr, "octave-change").text = str(oct_ch)
    order = (
        "footnote",
        "level",
        "divisions",
        "key",
        "time",
        "staves",
        "part-symbol",
        "instruments",
        "clef",
        "staff-details",
        "transpose",
        "for-part",
        "directive",
        "measure-style",
    )
    pos = next((i for i, ch in enumerate(attr) if ch.tag in order and order.index(ch.tag) > order.index(insert_el.tag)), len(attr))
    attr.insert(pos, insert_el)


def _part_staves_count(part: etree._Element) -> int:
    mx = 1
    for st in part.findall("./measure/attributes/staves"):
        n = _norm_staff_num(_elem_text(st))
        if n is not None:
            mx = max(mx, int(n))
    for st in part.findall("./measure/note/staff"):
        n = _norm_staff_num(_elem_text(st))
        if n is not None:
            mx = max(mx, int(n))
    return mx


def _restore_part_clefs_from_for_part(attr: etree._Element, fp_el: etree._Element) -> None:
    """Restore `<for-part><part-clef>` back into `<attributes><clef>` in strict XSD order before removing `<for-part>`."""
    fp_num = fp_el.get("number")
    for p_clef in fp_el.findall("part-clef"):
        sign = p_clef.findtext("sign")
        if not sign:
            continue
        target_clef = None
        for cl in attr.findall("clef"):
            if cl.get("number") == fp_num or (fp_num in (None, "1") and cl.get("number") in (None, "1")):
                target_clef = cl
                break
        if target_clef is None:
            target_clef = etree.Element("clef")
            if fp_num:
                target_clef.set("number", fp_num)
            order = (
                "footnote", "level", "divisions", "key", "time", "staves",
                "part-symbol", "instruments", "clef", "staff-details",
                "transpose", "for-part", "directive", "measure-style",
            )
            pos = next((i for i, ch in enumerate(attr) if ch.tag in order and order.index(ch.tag) > order.index("clef")), len(attr))
            attr.insert(pos, target_clef)
        else:
            for child in list(target_clef):
                target_clef.remove(child)
        etree.SubElement(target_clef, "sign").text = sign
        line = p_clef.findtext("line")
        if line is not None:
            etree.SubElement(target_clef, "line").text = line
        oct_ch = p_clef.findtext("clef-octave-change")
        if oct_ch is not None:
            etree.SubElement(target_clef, "clef-octave-change").text = oct_ch


def _validate_part_transpositions_and_spans(
    part: etree._Element,
    measures: list[etree._Element],
    pname: str,
) -> bool:
    """Validate transposition declarations on `part` and return whether measure-boundary switches occur.

    Supports clean measure-boundary instrument/crook switches (Cl Bb<->A, Fl<->Picc, Ob<->EH, Horn crooks — v1.0.0-beta7),
    while rejecting `<double>` octave doublings, divergent multi-staff transpositions, and mid-measure changes!
    """
    staves = _part_staves_count(part)

    def _check_attr_group(trs: list[etree._Element], kind: str) -> tuple[int, int | None, int] | None:
        if not trs:
            return None
        tuples = []
        numbered: set[str] = set()
        has_unnumbered = False
        for t in trs:
            if t.find("double") is not None:
                raise ValueError(f"Part '{pname}' uses octave doubling <double>; resolve before pitch-mode conversion")
            tuples.append(_read_transpose_tuple(t))
            num = t.get("number")
            if num is None and t.getparent() is not None and t.getparent().tag == "for-part":
                num = t.getparent().get("number")
            if num is not None:
                n_norm = _norm_staff_num(num)
                if n_norm is not None:
                    numbered.add(n_norm)
            else:
                has_unnumbered = True
        if len(set(tuples)) > 1:
            raise ValueError(f"Part '{pname}' has divergent multi-staff {kind} transpositions")
        if staves > 1 and numbered and not has_unnumbered:
            req_staves = {str(s) for s in range(1, staves + 1)}
            if not req_staves.issubset(numbered):
                raise ValueError(f"Part '{pname}' has staff-specific {kind} transposition on a multi-staff part")
        return tuples[0]

    # B02: Treat ALL leading onset-0 <attributes> as opening AND track ONE unified active transposition across transpose/for-part!
    cur_active: tuple[str, tuple[int, int | None, int]] | None = None
    has_boundary_switch = False

    for m_idx, m in enumerate(measures):
        m_leading = _leading_opening_attributes(m)
        m_leading_ids = {id(a) for a in m_leading}
        for attr in m.findall("./attributes"):
            tr_val = _check_attr_group(attr.findall("transpose"), "<transpose>")
            fp_val = _check_attr_group(attr.findall("for-part/part-transpose"), "<for-part>")
            is_mid_measure = id(attr) not in m_leading_ids
            for kind_tag, val in (("tr", tr_val), ("fp", fp_val)):
                if val is None:
                    continue
                new_active = (kind_tag, val)
                if cur_active is None:
                    if is_mid_measure:
                        where = "mid-measure" if m_idx == 0 else "mid-score (mid-measure)"
                        raise ValueError(f"Part '{pname}' changes transposition {where}; convert that part separately")
                    if m_idx > 0:
                        has_boundary_switch = True
                elif new_active != cur_active:
                    if is_mid_measure:
                        where = "mid-measure" if m_idx == 0 else "mid-score (mid-measure)"
                        raise ValueError(f"Part '{pname}' changes transposition {where}; convert that part separately")
                    has_boundary_switch = True
                cur_active = new_active
    return has_boundary_switch


def convert_score_pitch_mode(
    source: Path | str | bytes,
    target_mode: Literal["concert", "transposed"],
    output_path: Path | str | None = None,
    *,
    preserve_octave_transposers: bool = True,
    keyless_brass: bool = False,
) -> tuple[bytes, dict]:
    """Convert an entire orchestral MusicXML score losslessly between Concert Pitch (C Score)
    and Transposed Pitch (Written Score), supporting mid-movement instrument switches & Berlin-Phil keyless brass."""
    if target_mode not in ("concert", "transposed"):
        raise ValueError(f"Unsupported target_mode: {target_mode!r}")

    root = parse_musicxml(source)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("Score contains no <part> elements")

    theory = load_theory()
    currently_concert = root.find("./defaults/concert-score") is not None
    converted_parts: list[dict] = []

    # B29: Preserve strict idempotent early-return BEFORE scanning transpositions on other parts!
    if target_mode == "concert" and currently_concert:
        out_bytes = serialize_musicxml(root)
        if output_path is not None:
            Path(output_path).write_bytes(out_bytes)
        return out_bytes, {"target_mode": "concert", "already_in_mode": True, "converted_parts": []}

    if target_mode == "transposed" and not currently_concert:
        out_bytes = serialize_musicxml(root)
        if output_path is not None:
            Path(output_path).write_bytes(out_bytes)
        return out_bytes, {"target_mode": "transposed", "already_in_mode": True, "converted_parts": []}

    # Reference concert key signature from non-transposing pitched parts (for keyless-brass detection)
    ref_concert_fifths: int | None = None
    for rp in parts:
        rpid = rp.get("id", "P1")
        rinst = theory.resolve_instrument(_get_part_name(root, rpid))
        if rinst is not None and not rinst.pitched:
            continue
        rm0 = rp.find("./measure[1]")
        r_tr = None
        if rm0 is not None:
            for rla in _leading_opening_attributes(rm0):
                for cand in rla.findall("transpose"):
                    r_tr = cand
        try:
            r_chrom = _read_transpose_tuple(r_tr)[0] if r_tr is not None else (rinst.transposition_semitones if rinst else 0)
        except ValueError:
            continue
        if r_chrom % 12 == 0:
            rf = _part_fifths_per_measure(rp)
            if rf:
                ref_concert_fifths = rf[0]
                if rf[0] != 0:
                    break

    for part in parts:
        pid = part.get("id", "P1")
        pname = _get_part_name(root, pid)
        inst = theory.resolve_instrument(pname)
        if inst is not None and (inst.transpose_exempt or not inst.pitched):
            continue
        if not _part_is_pitched(part, inst):
            continue
        measures = part.findall("./measure")
        if not measures:
            continue

        has_boundary_switch = _validate_part_transpositions_and_spans(part, measures, pname)
        lead0 = _leading_opening_attributes(measures[0])

        def _opening_transposition_els(m_el: etree._Element) -> tuple[etree._Element | None, etree._Element | None]:
            """Return effective opening `(<transpose>, <for-part/part-transpose>)` across ALL onset-0 `<attributes>` (B02)."""
            tr_e = None
            fp_e = None
            for la in _leading_opening_attributes(m_el):
                for cand in la.findall("transpose"):
                    tr_e = cand
                for cand in la.findall("for-part/part-transpose"):
                    fp_e = cand
            return tr_e, fp_e

        open0_tr, open0_fp = _opening_transposition_els(measures[0])
        is_brass_inst = inst is not None and (inst.id.lower().startswith("horn") or inst.id.lower().startswith("trumpet"))
        had_explicit_mode_none = _part_has_keyless_mode_marker(part)
        if target_mode == "concert":
            c_chk, d_chk, _ = (
                _read_transpose_tuple(open0_tr)
                if open0_tr is not None
                else ((inst.transposition_semitones, inst.transposition_diatonic, 0) if inst is not None else (0, 0, 0))
            )
            eff_d_chk = d_chk if d_chk is not None else _default_diatonic_for_chromatic(c_chk)
            tr_fdelta = (7 * c_chk - 12 * eff_d_chk) if c_chk % 12 != 0 else 0
            is_kl_brass = bool(
                (keyless_brass and is_brass_inst)
                or had_explicit_mode_none
                or _is_keyless_brass_part(part, inst, ref_concert_fifths, tr_fdelta)
            )
        else:
            part_all_f = _part_all_fifths(part)
            is_kl_brass = bool(
                (keyless_brass and is_brass_inst)
                or (is_brass_inst and had_explicit_mode_none)
                or (
                    is_brass_inst
                    and ref_concert_fifths is not None
                    and ref_concert_fifths != 0
                    and part.find("./measure/attributes/key/key-step") is None
                    and not _part_has_explicit_tonal_mode(part)
                    and not _part_has_mixed_keyless_and_plain_zero(part)
                    and bool(part_all_f)
                    and all(f == 0 for f in part_all_f)
                )
            )

        open_divs, _ = _part_divisions_per_measure(part)
        part_staves = _part_staves_count(part)
        src_staff_fifths_per_m = _part_staves_fifths_per_measure(part, part_staves)

        def _sync_switch_opening_keys(
            m_el: etree._Element,
            m_i: int,
            m_lead: list[etree._Element],
            iv_applied,
            out_by_staff: dict[str, int | None] | None,
        ) -> dict[str, int | None]:
            """Emit missing opening per-staff (or global) `<key>` on transposition switch bars, honoring onset=0 `<backup>` keys & non-traditional keys (B03-OPEN/B22-SW)."""
            st_list = [str(s) for s in range(1, max(1, part_staves) + 1)]
            exp_by_st: dict[str, int | None] = {}
            for s in st_list:
                src_f = src_staff_fifths_per_m[m_i][s]
                if src_f is None:
                    exp_by_st[s] = None
                elif iv_applied is not None:
                    exp_by_st[s] = _transpose_fifths_by_interval(src_f, iv_applied)
                else:
                    exp_by_st[s] = src_f

            # Collect ALL keys at musical onset 0 across the whole measure (including after <backup>!)
            m_div_scan = open_divs[m_i] if open_divs[m_i] > 0 else Fraction(1)
            t_scan = Fraction(0)
            open_has_global = False
            open_has_st: set[str] = set()
            for ch_s in m_el:
                if not isinstance(ch_s.tag, str):
                    continue
                if ch_s.tag == "attributes":
                    dv_t = _elem_text(ch_s.find("divisions"))
                    if dv_t:
                        dv_f = _parse_pos_fraction(dv_t)
                        if dv_f is not None:
                            m_div_scan = dv_f
                    if t_scan == 0:
                        for k in ch_s.findall("./key"):
                            if k.find("fifths") is None and k.find("key-step") is None:
                                continue
                            kn_raw = k.get("number")
                            if kn_raw is None:
                                open_has_global = True
                            else:
                                kn_n = _norm_staff_num(kn_raw)
                                if kn_n is not None:
                                    open_has_st.add(kn_n)
                elif ch_s.tag == "backup":
                    df = _parse_pos_fraction(_elem_text(ch_s.find("duration")))
                    if df is not None:
                        t_scan = max(Fraction(0), t_scan - df / m_div_scan)
                elif ch_s.tag == "forward":
                    df = _parse_pos_fraction(_elem_text(ch_s.find("duration")))
                    if df is not None:
                        t_scan += df / m_div_scan
                elif ch_s.tag == "note":
                    if ch_s.find("grace") is None and ch_s.find("chord") is None:
                        df = _parse_pos_fraction(_elem_text(ch_s.find("duration")))
                        if df is not None:
                            t_scan += df / m_div_scan

            if m_i > 0 and out_by_staff is not None:
                need_st = [
                    s for s in st_list
                    if not open_has_global
                    and s not in open_has_st
                    and exp_by_st[s] is not None
                    and exp_by_st[s] != out_by_staff.get(s)
                ]
                if need_st:
                    k_attr = _ensure_opening_attributes(m_el)
                    if len(need_st) == len(st_list) and len({exp_by_st[s] for s in need_st}) == 1:
                        k_el = etree.Element("key")
                        etree.SubElement(k_el, "fifths").text = str(exp_by_st[st_list[0]])
                        _insert_attr_ordered(k_attr, k_el)
                    else:
                        for s in need_st:
                            k_el = etree.Element("key", number=s)
                            etree.SubElement(k_el, "fifths").text = str(exp_by_st[s])
                            _insert_attr_ordered(k_attr, k_el)
            # Track exit per-staff fifths chronologically across <backup>/<forward> in m_el (B03/B22-SW)
            res: dict[str, int | None] = dict(out_by_staff) if out_by_staff is not None else dict(exp_by_st)
            m_div_k = open_divs[m_i] if open_divs[m_i] > 0 else Fraction(1)
            m_cur_t = Fraction(0)
            best_k: dict[str, tuple[Fraction, int, int | None]] = {}
            k_seq = 0
            for ch_k in m_el:
                if not isinstance(ch_k.tag, str):
                    continue
                if ch_k.tag == "attributes":
                    dv_t = _elem_text(ch_k.find("divisions"))
                    if dv_t:
                        dv_f = _parse_pos_fraction(dv_t)
                        if dv_f is not None:
                            m_div_k = dv_f
                    for k in ch_k.findall("./key"):
                        f_el = k.find("fifths")
                        if k.find("key-step") is not None or f_el is None:
                            fv: int | None = None
                        else:
                            ftxt = _elem_text(f_el)
                            if not ftxt:
                                continue
                            try:
                                fv = int(ftxt)
                            except ValueError:
                                continue
                        kn = k.get("number")
                        t_st = st_list if kn is None else ([kn] if kn in res else [])
                        for s in t_st:
                            prev = best_k.get(s)
                            if prev is None or (m_cur_t, k_seq) >= (prev[0], prev[1]):
                                best_k[s] = (m_cur_t, k_seq, fv)
                        k_seq += 1
                elif ch_k.tag == "backup":
                    df = _parse_pos_fraction(_elem_text(ch_k.find("duration")))
                    if df is not None:
                        m_cur_t = max(Fraction(0), m_cur_t - df / m_div_k)
                elif ch_k.tag == "forward":
                    df = _parse_pos_fraction(_elem_text(ch_k.find("duration")))
                    if df is not None:
                        m_cur_t += df / m_div_k
                elif ch_k.tag == "note":
                    if ch_k.find("grace") is None and ch_k.find("chord") is None:
                        df = _parse_pos_fraction(_elem_text(ch_k.find("duration")))
                        if df is not None:
                            m_cur_t += df / m_div_k
            for s, (_oq, _sq, fv) in best_k.items():
                res[s] = fv
            return res

        if target_mode == "concert":
            if has_boundary_switch:
                # Segment-aware Concert Pitch conversion across measure-boundary instrument switches!
                # B04: MusicXML 4.0 `<attributes>` forbids <transpose> and <for-part> together (<xs:choice>);
                # if ANY span in this part is a non-octave transposer (e.g. Piccolo +12 -> Cl Bb -2),
                # use uniform `<for-part>` across the whole part so every measure is strictly XSD-valid!
                if open0_tr is not None:
                    cur_tr = _read_transpose_tuple(open0_tr)
                elif inst is not None and inst.transposition_semitones != 0:
                    c0 = inst.transposition_semitones
                    cur_tr = (c0, inst.transposition_diatonic, int(c0 / 12))
                else:
                    cur_tr = (0, 0, 0)
                scan_tr = cur_tr
                has_non_octave_span = (scan_tr[0] % 12 != 0)
                has_any_nonzero_span = (scan_tr[0] != 0)
                for sm in measures:
                    for sa in _leading_opening_attributes(sm):
                        st_el = sa.find("transpose")
                        if st_el is not None:
                            scan_tr = _read_transpose_tuple(st_el)
                            if scan_tr[0] != 0:
                                has_any_nonzero_span = True
                            if scan_tr[0] % 12 != 0:
                                has_non_octave_span = True
                eff_preserve_octave = preserve_octave_transposers and not has_non_octave_span
                has_for_part_span = has_non_octave_span or (not eff_preserve_octave and has_any_nonzero_span)

                total_shifted = 0
                live_transpose_active = False
                had_prev_for_part = False
                out_active_by_staff: dict[str, int] | None = None
                for m_idx, m in enumerate(measures):
                    m_leading = _leading_opening_attributes(m)
                    m_open = m_leading[0] if m_leading else None
                    m_tr_el = None
                    for la in m_leading:
                        cand_tr = la.find("transpose")
                        if cand_tr is not None:
                            m_tr_el = cand_tr
                    had_tr = m_tr_el is not None
                    if m_tr_el is not None:
                        cur_tr = _read_transpose_tuple(m_tr_el)
                    chrom, diat, oct_ch = cur_tr
                    is_kept_octave = chrom != 0 and eff_preserve_octave and chrom % 12 == 0
                    if chrom != 0 and not is_kept_octave:
                        iv = _interval_from_semitones(chrom, diat)
                        total_shifted += _transpose_part_dom(
                            part, iv, inst=inst, update_key_signature=not is_kl_brass, measures=[m]
                        )
                        if is_kl_brass:
                            _zero_measure_keys(m, mark_mode_none=True, ensure_on_first=(m_idx == 0))
                            _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
                            out_active_by_staff = {str(s): 0 for s in range(1, max(1, part_staves) + 1)}
                        elif not (inst and inst.key_signature_exempt):
                            out_active_by_staff = _sync_switch_opening_keys(m, m_idx, m_leading, iv, out_active_by_staff)
                        for any_a in m.findall("./attributes"):
                            for old_tr in list(any_a.findall("transpose")):
                                any_a.remove(old_tr)
                            for old_fp in list(any_a.findall("for-part")):
                                any_a.remove(old_fp)
                        target_attr = m_open if m_open is not None else (_ensure_opening_attributes(m) if m_idx == 0 else None)
                        if target_attr is not None and (m_idx == 0 or had_tr):
                            _set_transpose_el(target_attr, "for-part", chrom, diat, oct_ch)
                            had_prev_for_part = True
                    elif is_kept_octave:
                        if m_idx == 0 and m_tr_el is None:
                            attr0 = _ensure_opening_attributes(m)
                            _set_transpose_el(attr0, "transpose", chrom, diat, oct_ch)
                        for any_a in m.findall("./attributes"):
                            for old_fp in list(any_a.findall("for-part")):
                                any_a.remove(old_fp)
                        live_transpose_active = True
                        if is_kl_brass:
                            # B9-07: Pure-octave multi-span brass (e.g. Horn in C basso -12 -> 0) MUST zero keys & resync accidentals!
                            _zero_measure_keys(m, mark_mode_none=True, ensure_on_first=(m_idx == 0))
                            _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
                            out_active_by_staff = {str(s): 0 for s in range(1, max(1, part_staves) + 1)}
                        elif not (inst and inst.key_signature_exempt):
                            out_active_by_staff = _sync_switch_opening_keys(m, m_idx, m_leading, None, out_active_by_staff)
                    else:
                        if is_kl_brass:
                            _zero_measure_keys(m, mark_mode_none=True, ensure_on_first=(m_idx == 0))
                            _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
                            out_active_by_staff = {str(s): 0 for s in range(1, max(1, part_staves) + 1)}
                        elif not (inst and inst.key_signature_exempt):
                            out_active_by_staff = _sync_switch_opening_keys(m, m_idx, m_leading, None, out_active_by_staff)
                        for any_a in m.findall("./attributes"):
                            for old_fp in list(any_a.findall("for-part")):
                                any_a.remove(old_fp)
                            for old_tr in list(any_a.findall("transpose")):
                                any_a.remove(old_tr)
                        if m_open is not None and had_tr:
                            if live_transpose_active:
                                _set_transpose_el(m_open, "transpose", 0, 0, 0)
                                live_transpose_active = False
                            elif had_prev_for_part or (m_idx == 0 and has_for_part_span):
                                # B04: Preserve explicit bar-1 zero transposition (e.g. Clarinet 0 -> -2 or 0 -> +12 non-preserved) as <for-part>0</for-part>!
                                _set_transpose_el(m_open, "for-part", 0, 0, 0)
                                had_prev_for_part = True
                            elif m_idx == 0 and eff_preserve_octave:
                                # B04: Preserve explicit bar-1 zero transposition BEFORE a pure-octave switch (e.g. Piccolo 0 -> +12)!
                                _set_transpose_el(m_open, "transpose", 0, 0, 0)
                converted_parts.append(
                    {"part_id": pid, "part_name": pname, "semitones_shifted": "multi-span", "notes_shifted": total_shifted}
                )
                continue

            tr_el = open0_tr
            if tr_el is not None:
                chrom, diat, oct_ch = _read_transpose_tuple(tr_el)
            elif inst is not None and inst.transposition_semitones != 0:
                chrom = inst.transposition_semitones
                diat = inst.transposition_diatonic
                oct_ch = int(chrom / 12)
            else:
                chrom, diat, oct_ch = 0, 0, 0

            # B05b: Apply keyless_brass even on non-transposing brass (e.g. C Trumpet with chrom == 0)!
            if chrom == 0:
                if is_kl_brass:
                    for m_idx, m in enumerate(measures):
                        _zero_measure_keys(m, mark_mode_none=True, ensure_on_first=(m_idx == 0))
                        _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
                    converted_parts.append({"part_id": pid, "part_name": pname, "semitones_shifted": 0, "notes_shifted": 0})
                continue
            if preserve_octave_transposers and chrom % 12 == 0:
                if tr_el is None:
                    attr0 = _ensure_opening_attributes(measures[0])
                    _set_transpose_el(attr0, "transpose", chrom, diat, oct_ch)
                # B9-07: Pure-octave brass (e.g. Horn in C basso -12) must STILL honor explicit keyless_brass!
                if is_kl_brass:
                    for m_idx, m in enumerate(measures):
                        _zero_measure_keys(m, mark_mode_none=True, ensure_on_first=(m_idx == 0))
                        _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
                    converted_parts.append({"part_id": pid, "part_name": pname, "semitones_shifted": 0, "notes_shifted": 0})
                continue

            iv = _interval_from_semitones(chrom, diat)
            shifted = _transpose_part_dom(part, iv, inst=inst, update_key_signature=not is_kl_brass)
            if is_kl_brass:
                for m_idx, m in enumerate(measures):
                    _zero_measure_keys(m, mark_mode_none=True, ensure_on_first=(m_idx == 0))
                    _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
            elif _part_has_mixed_keyless_and_plain_zero(part):
                # B9-08a.1a: On mixed 0/none + plain-0 brass parts, resync accidentals on keyless (0/none) segments!
                st_keys_m = [str(s) for s in range(1, max(1, part_staves) + 1)]
                for m_idx, m in enumerate(measures):
                    if any(src_staff_fifths_per_m[m_idx].get(s) is None for s in st_keys_m):
                        m_st_f = {
                            s: (0 if src_staff_fifths_per_m[m_idx].get(s) is None else _transpose_fifths_by_interval(int(src_staff_fifths_per_m[m_idx][s]), iv))
                            for s in st_keys_m
                        }
                        _sync_measure_accidentals_for_key(m, m_st_f.get("1", 0), start_div=open_divs[m_idx], staff_fifths=m_st_f)

            attr0 = _ensure_opening_attributes(measures[0])
            for m_idx, m in enumerate(measures):
                for attr in list(m.findall("./attributes")):
                    had_tr = bool(attr.findall("transpose"))
                    for old_tr in list(attr.findall("transpose")):
                        attr.remove(old_tr)
                    for old_fp in list(attr.findall("for-part")):
                        attr.remove(old_fp)
                    if attr is attr0 or (m_idx > 0 and had_tr):
                        _set_transpose_el(attr, "for-part", chrom, diat, oct_ch)
                    elif len(attr) == 0 and attr.getparent() is m:
                        m.remove(attr)
            converted_parts.append(
                {"part_id": pid, "part_name": pname, "semitones_shifted": chrom, "notes_shifted": shifted}
            )
        else:
            if has_boundary_switch:
                # Segment-aware Transposed Pitch conversion across measure-boundary <for-part> switches!
                if open0_fp is not None:
                    cur_tr = _read_transpose_tuple(open0_fp)
                    cur_is_fp = True
                elif open0_tr is not None:
                    cur_tr = _read_transpose_tuple(open0_tr)
                    cur_is_fp = False
                else:
                    cur_tr = (0, 0, 0)
                    cur_is_fp = False
                total_shifted = 0
                out_active_by_staff: dict[str, int] | None = None
                for m_idx, m in enumerate(measures):
                    m_leading = _leading_opening_attributes(m)
                    m_open = m_leading[0] if m_leading else None
                    fps = [fp for la in m_leading for fp in la.findall("for-part")]
                    fp_tr_m = next((fp.find("part-transpose") for fp in fps if fp.find("part-transpose") is not None), None)
                    tr_m = next((la.find("transpose") for la in m_leading if la.find("transpose") is not None), None)
                    had_fp = bool(fps)
                    if fp_tr_m is not None:
                        cur_tr = _read_transpose_tuple(fp_tr_m)
                        cur_is_fp = True
                    elif tr_m is not None:
                        cur_tr = _read_transpose_tuple(tr_m)
                        cur_is_fp = False
                    chrom, diat, oct_ch = cur_tr
                    if cur_is_fp and chrom != 0:
                        inv_diat = -diat if diat is not None else None
                        inv_iv = _interval_from_semitones(-chrom, inv_diat)
                        total_shifted += _transpose_part_dom(
                            part, inv_iv, inst=inst, update_key_signature=not is_kl_brass, measures=[m]
                        )
                        if is_kl_brass:
                            _zero_measure_keys(m, mark_mode_none=(had_explicit_mode_none or keyless_brass), ensure_on_first=(m_idx == 0))
                            _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
                            out_active_by_staff = {str(s): 0 for s in range(1, max(1, part_staves) + 1)}
                        elif not (inst and inst.key_signature_exempt):
                            out_active_by_staff = _sync_switch_opening_keys(m, m_idx, m_leading, inv_iv, out_active_by_staff)
                    else:
                        if is_kl_brass:
                            _zero_measure_keys(m, mark_mode_none=(had_explicit_mode_none or keyless_brass), ensure_on_first=(m_idx == 0))
                            _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
                            out_active_by_staff = {str(s): 0 for s in range(1, max(1, part_staves) + 1)}
                        elif not (inst and inst.key_signature_exempt):
                            out_active_by_staff = _sync_switch_opening_keys(m, m_idx, m_leading, None, out_active_by_staff)
                    for any_a in m.findall("./attributes"):
                        any_fps = list(any_a.findall("for-part"))
                        for old_fp in any_fps:
                            _restore_part_clefs_from_for_part(any_a, old_fp)
                            any_a.remove(old_fp)
                        if any_fps and any_a is not m_open:
                            for old_tr in list(any_a.findall("transpose")):
                                any_a.remove(old_tr)
                    if m_open is not None and had_fp:
                        for old_tr in list(m_open.findall("transpose")):
                            m_open.remove(old_tr)
                        _set_transpose_el(m_open, "transpose", chrom, diat, oct_ch)
                converted_parts.append(
                    {"part_id": pid, "part_name": pname, "semitones_shifted": "multi-span", "notes_shifted": total_shifted}
                )
                continue

            has_any_for_part = any(m.find("./attributes/for-part") is not None for m in measures)
            fp_tr = open0_fp
            if fp_tr is not None:
                chrom, diat, oct_ch = _read_transpose_tuple(fp_tr)
            elif open0_tr is not None:
                if has_any_for_part:
                    for m in measures:
                        for attr in m.findall("./attributes"):
                            for old_fp in list(attr.findall("for-part")):
                                _restore_part_clefs_from_for_part(attr, old_fp)
                                attr.remove(old_fp)
                # B05b: Apply keyless_brass even on explicit <transpose>0</transpose> brass (e.g. C Trumpet) BEFORE early continue!
                if is_kl_brass:
                    for m_idx, m in enumerate(measures):
                        _zero_measure_keys(m, mark_mode_none=(had_explicit_mode_none or keyless_brass), ensure_on_first=(m_idx == 0))
                        _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
                    converted_parts.append({"part_id": pid, "part_name": pname, "semitones_shifted": 0, "notes_shifted": 0})
                continue
            elif has_any_for_part:
                chrom, diat, oct_ch = 0, 0, 0
            elif inst is not None and inst.transposition_semitones != 0:
                chrom = inst.transposition_semitones
                diat = inst.transposition_diatonic
                oct_ch = int(chrom / 12)
                if preserve_octave_transposers and chrom % 12 == 0:
                    if is_kl_brass:
                        for m_idx, m in enumerate(measures):
                            _zero_measure_keys(
                                m,
                                mark_mode_none=(had_explicit_mode_none or keyless_brass),
                                ensure_on_first=(m_idx == 0),
                            )
                            _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
                        converted_parts.append({"part_id": pid, "part_name": pname, "semitones_shifted": 0, "notes_shifted": 0})
                    continue
            else:
                if is_kl_brass:
                    for m_idx, m in enumerate(measures):
                        _zero_measure_keys(m, mark_mode_none=(had_explicit_mode_none or keyless_brass), ensure_on_first=(m_idx == 0))
                        _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
                    converted_parts.append({"part_id": pid, "part_name": pname, "semitones_shifted": 0, "notes_shifted": 0})
                continue

            shifted = 0
            if chrom != 0:
                inv_diat = -diat if diat is not None else None
                inv_iv = _interval_from_semitones(-chrom, inv_diat)
                shifted = _transpose_part_dom(part, inv_iv, inst=inst, update_key_signature=not is_kl_brass)
                if is_kl_brass:
                    for m_idx, m in enumerate(measures):
                        _zero_measure_keys(m, mark_mode_none=(had_explicit_mode_none or keyless_brass), ensure_on_first=(m_idx == 0))
                        _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])
            elif is_kl_brass:
                for m_idx, m in enumerate(measures):
                    _zero_measure_keys(m, mark_mode_none=(had_explicit_mode_none or keyless_brass), ensure_on_first=(m_idx == 0))
                    _sync_measure_accidentals_for_key(m, 0, start_div=open_divs[m_idx])

            attr0 = _ensure_opening_attributes(measures[0])
            for m_idx, m in enumerate(measures):
                for attr in list(m.findall("./attributes")):
                    fps = list(attr.findall("for-part"))
                    had_fp = bool(fps)
                    for old_fp in fps:
                        _restore_part_clefs_from_for_part(attr, old_fp)
                        attr.remove(old_fp)
                    for old_tr in list(attr.findall("transpose")):
                        attr.remove(old_tr)
                    if (attr is attr0 or (m_idx > 0 and had_fp)) and (
                        chrom != 0 or (fp_tr is not None and inst is not None and inst.transposition_semitones != 0)
                    ):
                        _set_transpose_el(attr, "transpose", chrom, diat, oct_ch)
                    elif len(attr) == 0 and attr.getparent() is m:
                        m.remove(attr)
            if chrom != 0 or has_any_for_part:
                converted_parts.append(
                    {"part_id": pid, "part_name": pname, "semitones_shifted": -chrom, "notes_shifted": shifted}
                )

    defaults = root.find("./defaults")
    if target_mode == "concert":
        if defaults is None:
            defaults = etree.Element("defaults")
            # MusicXML 4.0 XSD order: work, movement-number, movement-title, identification, defaults, credit, part-list
            insert_idx = next((i for i, ch in enumerate(root) if ch.tag in ("credit", "part-list")), 0)
            root.insert(insert_idx, defaults)
        if defaults.find("concert-score") is None:
            # MusicXML 4.0 XSD order inside <defaults>: scaling?, concert-score?, page-layout?, ...
            cs_idx = 1 if (len(defaults) > 0 and defaults[0].tag == "scaling") else 0
            defaults.insert(cs_idx, etree.Element("concert-score"))
    else:
        if defaults is not None:
            for cs in list(defaults.findall("concert-score")):
                defaults.remove(cs)
            if len(defaults) == 0:
                root.remove(defaults)

    out_bytes = serialize_musicxml(root)
    if output_path is not None:
        Path(output_path).write_bytes(out_bytes)
    return out_bytes, {
        "target_mode": target_mode,
        "already_in_mode": False,
        "converted_parts": converted_parts,
    }
