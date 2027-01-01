"""Lossless MusicXML orchestral operations: inspect, split, merge, transpose, markings."""

from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Literal

from lxml import etree

from symscore.theory import InstrumentSpec, load_theory
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml, read_meter, validate_musicxml

MUSICXML_DOCTYPE = (
    '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
    '"http://www.musicxml.org/dtds/partwise.dtd">'
)


class ScoreAlignmentError(ValueError):
    """Raised when individual parts cannot be aligned into a full score."""


@dataclass(frozen=True)
class SplitResult:
    part_id: str
    part_name: str
    output_path: Path
    measure_count: int
    multimeasure_rest_groups: int
    page_turn_breaks: int = 0


def _elem_text(el: etree._Element | None) -> str:
    return "".join(el.itertext()).strip() if el is not None else ""


def _set_clean_text(el: etree._Element, text: str) -> None:
    """Replace full text content cleanly, removing embedded XML comments/PIs that would concatenate (GM4_03/05/08)."""
    for child in list(el):
        el.remove(child)
    el.text = text


def _parse_num_frac(text: str | None) -> Fraction | None:
    s = (text or "").strip()
    if not s:
        return None
    try:
        d = Decimal(s)
        if not d.is_finite():
            return None
        return Fraction(d)
    except (InvalidOperation, ValueError):
        return None


def _format_num_frac(val: Fraction) -> str:
    """Format exact non-scientific MusicXML decimal (exact for all finite decimals, never truncates small positives to '0' — GM5_03/GM6_01/GM6_05)."""
    f = Fraction(val)
    if f.denominator == 1:
        return str(f.numerator)
    q = f.denominator
    pow2 = 0
    while q % 2 == 0:
        q //= 2
        pow2 += 1
    pow5 = 0
    while q % 5 == 0:
        q //= 5
        pow5 += 1
    if q == 1:
        scale = max(pow2, pow5)
        scaled = f.numerator * (2 ** (scale - pow2)) * (5 ** (scale - pow5))
        sign = "-" if scaled < 0 else ""
        digits = str(abs(scaled)).rjust(scale + 1, "0")
        int_part, frac_part = digits[:-scale], digits[-scale:].rstrip("0")
        return f"{sign}{int_part}.{frac_part}" if frac_part else f"{sign}{int_part}"
    from decimal import localcontext

    with localcontext() as ctx:
        ctx.prec = max(28, len(str(abs(f.numerator))) + len(str(f.denominator)) + 12)
        dec = Decimal(f.numerator) / Decimal(f.denominator)
        if abs(dec) >= Decimal("1e-6"):
            dec = dec.quantize(Decimal("0.000001"))
        else:
            dec = dec.normalize()
    s = format(dec, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _indent_containers_only(elem: etree._Element, space: str = "  ", level: int = 0) -> None:
    """Indent only element containers (elements with child Element tags), never injecting whitespace
    into simple-type leaf elements that carry embedded XML comments/PIs (GM3_01)."""
    if not any(isinstance(c.tag, str) for c in elem):
        return
    pad = "\n" + space * (level + 1)
    end_pad = "\n" + space * level
    if not elem.text or not elem.text.strip():
        elem.text = pad
    children = list(elem)
    for i, ch in enumerate(children):
        if isinstance(ch.tag, str):
            _indent_containers_only(ch, space, level + 1)
        if not ch.tail or not ch.tail.strip():
            ch.tail = pad if i < len(children) - 1 else end_pad


def serialize_musicxml(root: etree._Element, *, sanitize_xsd: bool = True) -> bytes:
    """Serialize a score-partwise XML tree with standard MusicXML 4.0 DOCTYPE and strict XSD hygiene."""
    if sanitize_xsd:
        _sanitize_musicxml40_xsd_quirks(root)
    _indent_containers_only(root, space="  ")
    return etree.tostring(
        root,
        xml_declaration=True,
        encoding="UTF-8",
        doctype=MUSICXML_DOCTYPE,
        pretty_print=False,
    )


def _get_part_name(root: etree._Element, part_id: str) -> str:
    sp = next((sp for sp in root.findall("./part-list/score-part") if sp.get("id") == part_id), None)
    if sp is not None:
        pn = sp.find("part-name")
        if pn is not None:
            txt = "".join(pn.itertext()).strip()
            if txt:
                return txt
    return part_id


def _resolve_part_ids(root: etree._Element, requested: list[str] | None) -> set[str] | None:
    """Resolve once. A printed part name may coincide with a different player's ID."""
    if not requested:
        return None
    ids = [part.get("id", "") for part in root.findall("part")]
    if len(set(ids)) != len(ids) or any(not pid.strip() for pid in ids):
        raise ValueError("声部编号重复或缺失，请先修复乐谱")
    names = {pid: _get_part_name(root, pid).casefold() for pid in ids}
    selected: set[str] = set()
    for item in requested:
        label = item.strip()
        if label in names:
            selected.add(label)
            continue
        key = label.casefold()
        matches = [pid for pid in ids if key in (pid.casefold(), names[pid])]
        if not key or not matches:
            raise ValueError(f"未找到指定声部，请核对名称或编号 {label}")
        if len(matches) > 1:
            raise ValueError(f"声部 {label} 匹配多个声部，请改用编号 " + ", ".join(matches))
        selected.add(matches[0])
    return selected


def _sanitize_filename(name: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in " _-." else "_" for ch in name).strip()
    return safe or "part"


_TEMPO_WORDS_RE = re.compile(
    r"\b(?:allegro|allegretto|adagio|andante|andantino|presto|prestissimo|"
    r"largo|larghetto|moderato|vivace|vivacissimo|lento|maestoso|grave|"
    r"a\s+tempo|tempo\s+i|pi[ùu]\s+mosso|meno\s+mosso|"
    r"accelerando|ritardando|rallentando)\b"
    r"|\b(?:rit|rall|accel)\.(?!\w)",
    re.I,
)


def _words_is_tempo_marking(text: str | None) -> bool:
    """Word-boundary matcher for standard orchestral tempo words (never matches 'con spirito' or 'baritone')."""
    return bool(_TEMPO_WORDS_RE.search((text or "").strip()))


def _is_global_direction(direction_el: etree._Element) -> bool:
    """Detect system-wide directions (tempo, rehearsal marks) to propagate on part split."""
    if direction_el.find(".//rehearsal") is not None:
        return True
    if direction_el.find(".//metronome") is not None:
        return True
    if any((s.get("tempo") or "").strip() for s in direction_el.findall("./sound")):
        return True
    sys_attr = (direction_el.get("system") or "").strip().lower()
    if (
        sys_attr in ("only-top", "also-top")
        and direction_el.find("./direction-type/words") is not None
        and direction_el.find("./direction-type/dynamics") is None
        and direction_el.find("./direction-type/wedge") is None
    ):
        return True
    for w in direction_el.findall(".//words"):
        if _words_is_tempo_marking(w.text):
            return True
    return False


def _measure_is_whole_rest_only(measure: etree._Element) -> bool:
    """Only uninterrupted, playable rests can be folded or used for a page turn."""
    has_note = False
    for ch in measure:
        tag = ch.tag
        if tag == "note":
            has_note = True
            has_rest = False
            for sub in ch:
                stag = sub.tag
                if stag == "rest":
                    has_rest = True
                elif stag in ("cue", "lyric"):
                    return False
                elif stag == "notations":
                    if sub.find("fermata") is not None:
                        return False
            if not has_rest:
                return False
        elif tag in ("harmony", "figured-bass"):
            return False
        elif tag == "barline":
            for sub in ch:
                if sub.tag in ("ending", "fermata"):
                    return False
        elif tag == "attributes":
            for sub in ch:
                if sub.tag == "measure-style":
                    for ms_ch in sub:
                        if ms_ch.tag in ("measure-repeat", "beat-repeat", "slash"):
                            return False
        elif tag == "direction":
            for sub in ch:
                if sub.tag == "offset":
                    try:
                        if float("".join(sub.itertext()).strip()) != 0.0:
                            return False
                    except ValueError:
                        return False
    return has_note


def _complete_rests(measures):
    """Only full, metered rests are safe to fold or recommend for a page turn."""
    length = Fraction(4)
    units = 1
    result = set()
    for index, bar in enumerate(measures):
        opening = units
        for attr in bar.findall("attributes"):
            div_el = attr.find("divisions")
            if div_el is not None:
                df = _parse_num_frac(_elem_text(div_el))
                units = df if (df is not None and df > 0) else Fraction(0)
            meter = attr.find("time")
            if meter is not None:
                try:
                    length = read_meter(meter)[1]
                except ValueError:
                    length = None
        if (not length or units <= 0 or bar.get("implicit") == "yes" or bar.get("non-controlling") == "yes"
                or not _measure_is_whole_rest_only(bar)
                or bar.xpath("direction[preceding-sibling::note]|sound[preceding-sibling::note]|"
                             "attributes[preceding-sibling::note]|note/notations|note/grace|note/chord")):
            continue
        try:
            if measure_extent(bar, opening)[0] == length:
                result.add(index)
        except (ValueError, ZeroDivisionError):
            continue
    return result


def _measure_breaks_multirest(measure: etree._Element, is_first: bool) -> bool:
    """Determine if a measure cannot be merged with the preceding rest into one multi-measure rest."""
    if is_first:
        return True
    # Key / time / clef signature changes break multi-measure rests
    for attr in measure.findall("./attributes"):
        if any(attr.find(field) is not None for field in ("key", "time", "clef", "transpose", "staves", "staff-details")):
            return True
    # Rehearsal / tempo directions break multi-measure rests
    if measure.xpath('direction | sound | print[@new-page="yes" or @new-system="yes"]'):
        return True
    # Left barline repeat / double barline breaks multi-measure rests
    for bl in measure.findall("./barline"):
        loc = bl.get("location", "right")
        if loc == "left" and (bl.find("repeat") is not None or bl.find("bar-style") is not None):
            return True
    # Fermata on rest breaks multi-measure rests
    if measure.find(".//fermata") is not None:
        return True
    # Cue notes inside a rest measure should remain visible, breaking multi-rest compression
    return measure.find("./note/cue") is not None


def _measure_ends_multirest(measure: etree._Element) -> bool:
    """Right-side repeat/double barline closes a multi-measure rest run after this measure."""
    for bl in measure.findall("./barline"):
        loc = bl.get("location", "right")
        if loc == "right":
            if bl.find("repeat") is not None:
                return True
            bs = bl.find("bar-style")
            if bs is not None and (bs.text or "").strip() in ("light-light", "light-heavy", "heavy-light"):
                return True
    return False


def _insert_multimeasure_rest_hints(part: etree._Element) -> int:
    """Insert MusicXML <measure-style><multiple-rest>N</multiple-rest> hints for MuseScore."""
    measures = part.findall("./measure")
    # Clear existing multiple-rest hints first so operation is idempotent
    for ms in part.findall(".//measure-style"):
        mr = ms.find("multiple-rest")
        if mr is not None:
            ms.remove(mr)
            if len(ms) == 0:
                ms.getparent().remove(ms)

    groups = 0
    i = 0
    n = len(measures)
    rests = _complete_rests(measures)
    while i < n:
        if i not in rests:
            i += 1
            continue
        # Start a potential rest run at i
        run_end = i
        if not _measure_ends_multirest(measures[i]):
            j = i + 1
            while j < n:
                if j not in rests:
                    break
                if _measure_breaks_multirest(measures[j], is_first=False):
                    break
                run_end = j
                if _measure_ends_multirest(measures[j]):
                    break
                j += 1
        run_len = run_end - i + 1
        if run_len >= 2:
            first_m = measures[i]
            attr = first_m.find("./attributes")
            if attr is None:
                attr = etree.Element("attributes")
                first_m.insert(0, attr)
            ms = attr.find("measure-style")
            if ms is None:
                ms = etree.SubElement(attr, "measure-style")
            mr = etree.SubElement(ms, "multiple-rest")
            mr.text = str(run_len)
            groups += 1
        i = run_end + 1
    return groups


def _release_full_score_breaks(part: etree._Element) -> None:
    """Let the engraver paginate a standalone part without the conductor's page boundaries."""
    for setting in part.findall("./measure/print"):
        for key in ("new-page", "new-system", "page-number", "blank-page"):
            setting.attrib.pop(key, None)
        if not setting.attrib and not len(setting):
            setting.getparent().remove(setting)


_BEAT_UNIT_TO_QUARTERS = {
    "whole": 4.0,
    "half": 2.0,
    "quarter": 1.0,
    "eighth": 0.5,
    "16th": 0.25,
    "32nd": 0.125,
}


def _measure_tempo_bpm(measure: etree._Element, current_bpm: float) -> float:
    """Extract effective quarter-note BPM from <sound tempo> or <metronome> in a measure."""
    bpm = current_bpm
    for snd in measure.findall(".//sound[@tempo]"):
        raw = (snd.get("tempo") or "").strip()
        try:
            val = float(raw)
            if 10.0 <= val <= 600.0:
                bpm = val
        except ValueError:
            pass
    for met in measure.findall(".//metronome"):
        unit = (met.findtext("beat-unit") or "quarter").strip().lower()
        pm_txt = (met.findtext("per-minute") or "").strip()
        try:
            pm = float(pm_txt)
            mult = _BEAT_UNIT_TO_QUARTERS.get(unit, 1.0)
            if met.find("beat-unit-dot") is not None:
                mult *= 1.5
            q_bpm = pm * mult
            if 10.0 <= q_bpm <= 600.0:
                bpm = q_bpm
        except ValueError:
            pass
    return bpm


def _measure_duration_seconds(measures: list[etree._Element], *, default_bpm: float = 96.0) -> list[float]:
    """Compute performed wall-clock duration (seconds) of each measure using running tempo & meter."""
    if not math.isfinite(default_bpm) or default_bpm <= 0:
        raise ValueError("default_bpm must be a positive finite number")
    bpm = float(default_bpm)
    quarters = 4.0
    durations: list[float] = []
    for m in measures:
        bpm = _measure_tempo_bpm(m, bpm)
        for time_el in m.findall("./attributes/time"):
            if time_el.find("senza-misura") is not None:
                quarters = 4.0
            else:
                try:
                    _, expected_q = read_meter(time_el)
                    if expected_q > 0:
                        quarters = float(expected_q)
                except ValueError:
                    pass
        durations.append(quarters * 60.0 / bpm)
    return durations


def _insert_page_turn_breaks(
    part: etree._Element,
    target_bars_per_page: int = 36,
    *,
    duplex_recto_only: bool = False,
    min_turn_seconds: float = 2.5,
    default_bpm: float = 96.0,
) -> int:
    """Insert <print new-page="yes"/> hints right after rest windows with enough performed time
    (>= `min_turn_seconds`) to turn a page. When `duplex_recto_only=True`, skip forced breaks at
    even (left-hand Verso) pages and place page turns only at odd (right-hand Recto) page endings."""
    measures = part.findall("./measure")
    n = len(measures)
    if n <= target_bars_per_page + 6:
        return 0
    breaks_inserted = 0
    rests = _complete_rests(measures)
    bar_seconds = _measure_duration_seconds(measures, default_bpm=default_bpm)
    last_break_idx = 0
    current_page = 1  # Page 1 is always odd (Recto / right-hand page on music stand)
    # A multirest is a single printed object. Only its last bar is a turn boundary.
    hidden_boundaries = set()
    rest_lengths = {}
    for i, bar in enumerate(measures):
        length = bar.findtext("./attributes/measure-style/multiple-rest", "1").strip()
        if length.isdigit() and 1 < int(length) <= n - i:
            end = i + int(length) - 1
            hidden_boundaries.update(range(i, end))
            rest_lengths[end] = int(length)

    def _contiguous_rest_seconds(end_idx: int) -> float:
        total = 0.0
        k = end_idx
        while k >= last_break_idx and k in rests:
            total += bar_seconds[k]
            k -= 1
        return total

    while True:
        # In duplex booklet mode: Page 1 (Recto) needs a turn after ~1 page, then every
        # open 2-page spread (Page 2 Verso + Page 3 Recto, 4+5, ...) turns after ~2 pages.
        pages_step = 2 if (duplex_recto_only and current_page >= 2) else 1
        step_bars = target_bars_per_page * pages_step
        if last_break_idx + step_bars >= n - 4:
            break
        center = last_break_idx + step_bars
        win_radius = 8 * pages_step
        win_lo = max(last_break_idx + 12, center - win_radius)
        win_hi = min(n - 3, center + win_radius)
        best_after_idx: int | None = None
        best_score = -1.0
        for idx in range(win_lo, win_hi + 1):
            if idx not in hidden_boundaries and idx in rests:
                if min_turn_seconds > 0 and _contiguous_rest_seconds(idx) + 1e-6 < min_turn_seconds:
                    continue
                rest_weight = rest_lengths.get(idx, 1) * 2
                dist_penalty = abs(idx - center)
                sc = float(rest_weight * 10 - dist_penalty)
                if sc > best_score:
                    best_score = sc
                    best_after_idx = idx
        if best_after_idx is not None and best_after_idx + 1 < n:
            next_m = measures[best_after_idx + 1]
            pr = next_m.find("./print")
            if pr is None:
                pr = etree.Element("print")
                next_m.insert(0, pr)
            pr.set("new-page", "yes")
            breaks_inserted += 1
            last_break_idx = best_after_idx + 1
            current_page += pages_step
        else:
            last_break_idx = center
            current_page += pages_step
    return breaks_inserted


def _event_voice(node):
    return _elem_text(node.find("voice")) or "1"


def _omit_events(measure, discarded, *, default_voice="1"):
    """Keep retained events at their original ticks, including partial voice rewinds.

    Deleted notes, skips and rewinds can cancel one another. Only reinsert the
    net move before a surviving event. Flush at attributes before units change.
    """
    pending = Fraction(0)
    for child in list(measure):
        if child in discarded or child.tag == "backup":
            if (child.tag in ("backup", "forward", "note") and child.find("chord") is None
                    and child.find("grace") is None):
                duration = _parse_num_frac(_elem_text(child.find("duration")))
                if duration is None or duration <= 0:
                    raise ValueError(f"Invalid duration in measure {measure.get('number')}")
                pending += -duration if child.tag == "backup" else duration
            measure.remove(child)
            continue
        if not pending or (child.tag == "barline" and child.get("location", "right") == "right"):
            continue
        move = etree.Element("forward" if pending > 0 else "backup")
        etree.SubElement(move, "duration").text = _format_num_frac(abs(pending))
        if pending > 0:
            etree.SubElement(move, "voice").text = _elem_text(child.find("voice")) or default_voice
        child.addprevious(move)
        pending = Fraction(0)


def _extract_single_voice(part: etree._Element, keep_voice: str, fallback_voice: str = "1") -> etree._Element:
    """Create a deep copy of `part` keeping only `keep_voice` (falling back to unison voice 1)."""
    cloned = copy.deepcopy(part)
    for measure in cloned.findall("./measure"):
        voices_present = {
            _event_voice(n)
            for n in measure.findall("./note")
            if n.find("cue") is None
        }
        target_v = keep_voice if keep_voice in voices_present else next(iter(voices_present), fallback_voice)
        if len(voices_present) > 1 and keep_voice not in voices_present:
            raise ValueError(f"Ambiguous divisi at measure {measure.get('number')}: voice {keep_voice} is missing")
        # Cue-only voices remain simultaneous, including those originally named "1".
        cue_voices = sorted({_event_voice(n) for n in measure.findall("note[cue]")} - voices_present)
        renumber = {v: str(i) for i, v in enumerate(cue_voices, 2)}
        renumber[target_v] = "1"
        discarded = set()
        for child in measure:
            if child.tag not in ("note", "forward", "direction"):
                continue
            voice = child.find("voice")
            if child.tag == "direction" and voice is None:
                continue
            original = _event_voice(child)
            if child.tag == "direction" and _is_global_direction(child):
                child.remove(voice)
                continue
            if original not in renumber:
                discarded.add(child)
                continue
            if voice is not None:
                _set_clean_text(voice, renumber[original])
            elif renumber[original] != "1":
                # Voice in a note comes after duration/tie/editorial data.
                pos = next((i for i, el in enumerate(child) if el.tag in
                            ("type", "dot", "accidental", "time-modification", "stem", "notehead",
                             "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen")), len(child))
                voice = etree.Element("voice")
                voice.text = renumber[original]
                child.insert(pos, voice)
        _omit_events(measure, discarded)
    return cloned


def _timed_directions(measure, inherited):
    """Resolve MusicXML cursor movement before transferring markings between parts."""
    units = Fraction(inherited)
    start_units = units
    cursor = Fraction(0)
    advanced = False
    events = []
    for node in measure:
        if node.tag == "attributes" and node.find("divisions") is not None:
            df = _parse_num_frac(_elem_text(node.find("divisions")))
            if df is None or df <= 0:
                raise ValueError("Invalid divisions for direction placement")
            units = df
            if not advanced:
                start_units = units
        elif node.tag in ("note", "forward", "backup"):
            if node.find("grace") is not None or node.find("chord") is not None:
                continue
            dur_f = _parse_num_frac(_elem_text(node.find("duration"))) or Fraction(0)
            span = dur_f / units
            cursor += -span if node.tag == "backup" else span
            advanced = True
        elif node.tag == "direction" and _is_global_direction(node):
            off_f = _parse_num_frac(_elem_text(node.find("offset"))) or Fraction(0)
            beat = cursor + off_f / units
            rehearsal = node.find(".//rehearsal")
            kind = ("rehearsal", _elem_text(rehearsal)) if rehearsal is not None else ("tempo", "")
            events.append((beat, kind, node, cursor, units))
    return events, start_units, units


def _is_terminating_decimal(val: Fraction) -> bool:
    q = Fraction(val).denominator
    while q % 2 == 0:
        q //= 2
    while q % 5 == 0:
        q //= 5
    return q == 1


def _div_lcm_factor(den: int) -> int:
    """Return required integer division multiplier: preserve clean musical subdivisions (<=256),
    and strip finite-decimal 2^a*5^b factors above 256 so decimal offsets never overflow int32 divisions (GM9_10)."""
    if den <= 256:
        return den
    rem = den
    while rem % 2 == 0:
        rem //= 2
    while rem % 5 == 0:
        rem //= 5
    return rem


def _scale_note_div_attrs(note: etree._Element, factor: Fraction) -> None:
    """Scale all divisions-measured attributes on a <note> element by exact Fraction `factor` (GM7_03/GM8_02/GM9_04/GM9_08)."""
    if factor == 1:
        return
    for attr_name in ("attack", "release"):
        av = _parse_num_frac(note.get(attr_name))
        if av is not None:
            note.set(attr_name, _format_num_frac(av * factor))
    gr = note.find("grace")
    if gr is not None:
        mv = _parse_num_frac(gr.get("make-time"))
        if mv is not None:
            gr.set("make-time", _format_num_frac(mv * factor))
    for rel_el in note.findall("./notations/technical/bend/release"):
        rv = _parse_num_frac(rel_el.get("offset"))
        if rv is not None:
            rel_el.set("offset", _format_num_frac(rv * factor))
    for b_el in (*note.findall("./notations/slur"), *note.findall("./notations/tied")):
        for attr_name in ("bezier-offset", "bezier-offset2"):
            bv = _parse_num_frac(b_el.get(attr_name))
            if bv is not None:
                b_el.set(attr_name, _format_num_frac(bv * factor))


def _scale_jump_divisions_attr(el: etree._Element, factor: Fraction) -> None:
    """Scale existing `divisions` attribute on <sound> or <barline> by `factor` (GM9_09)."""
    if factor == 1:
        return
    dv = _parse_num_frac(el.get("divisions"))
    if dv is not None:
        el.set("divisions", _format_num_frac(dv * factor))


def _copy_global_directions(part, bar, events, local, units):
    """Attach directions to the same beat, retaining exact timing for direction, nested sound, and listening offsets (GM5_02/GM6_03/GM6_04/GM7_01/GM7_02)."""
    from symscore.editor import _has_opening_units, _increase_precision, _set_divisions

    existing = {(ev[0], ev[1]) for ev in local}
    missing = [(ev[0], ev[2], ev[3], ev[4]) for ev in events if (ev[0], ev[1]) not in existing]
    if not missing:
        return
    units_f = Fraction(units)
    all_beats: list[Fraction] = []
    for beat, source, src_cursor, src_units in missing:
        all_beats.append(beat)
        src_off = source.find("offset")
        # GM8_03: xs:token allows surrounding whitespace (e.g. sound=" yes ")
        src_sound_yes = src_off is not None and (src_off.get("sound") or "").strip() == "yes"
        for sub_tag in ("sound", "listening"):
            for sub in source.findall(sub_tag):
                sub_off = sub.find("offset")
                if sub_off is not None:
                    s_val = _parse_num_frac(_elem_text(sub_off)) or Fraction(0)
                    all_beats.append(src_cursor + s_val / src_units)
                else:
                    eff_b = beat if src_sound_yes else src_cursor
                    all_beats.append(eff_b)

    # GM7_01: Detect mid-bar <divisions> changes after ANY timed element (note, forward, or backup)!
    has_mid_div = bool(
        bar.xpath("attributes[preceding-sibling::note or preceding-sibling::forward or preceding-sibling::backup]/divisions")
    )
    if has_mid_div:
        # Normalize all segments of this bar onto a single exact common division & restore exit_div on next bar.
        # Because Fraction(1)/seg_cur is included for every segment, required_f / seg_cur is an integer for every segment,
        # so existing finite-decimal offsets/attrs stay exact finite decimals without inflating divisions (GM9_10).
        seg_cur = units_f
        raw_quarts: list[Fraction] = [Fraction(1) / seg_cur]
        for ch in bar:
            if ch.tag == "attributes":
                df = _parse_num_frac(_elem_text(ch.find("divisions")))
                if df is not None and df > 0:
                    seg_cur = df
                    raw_quarts.append(Fraction(1) / seg_cur)
            elif ch.tag in ("note", "backup", "forward", "figured-bass"):
                dur_el = ch.find("duration")
                df = _parse_num_frac(_elem_text(dur_el)) if dur_el is not None else None
                if df is not None:
                    raw_quarts.append(df / seg_cur)
        exit_div = seg_cur
        req_int = 1
        for q in raw_quarts:
            req_int = math.lcm(req_int, q.denominator)
        for b_val in all_beats:
            req_int = math.lcm(req_int, _div_lcm_factor(b_val.denominator))
        required_f = Fraction(req_int)
        # Rescale every segment using its own original division and remove ALL old <divisions> (GM9_03)!
        cur_scale_div = units_f
        for ch in list(bar):
            if ch.tag == "attributes":
                d_sub = ch.find("divisions")
                if d_sub is not None:
                    df = _parse_num_frac(_elem_text(d_sub))
                    if df is not None and df > 0:
                        cur_scale_div = df
                    ch.remove(d_sub)
                    if len(ch) == 0:
                        bar.remove(ch)
            elif ch.tag in ("note", "backup", "forward", "figured-bass"):
                seg_fac = required_f / cur_scale_div
                dur_el = ch.find("duration")
                if dur_el is not None:
                    df = _parse_num_frac(_elem_text(dur_el))
                    if df is not None:
                        _set_clean_text(dur_el, _format_num_frac(df * seg_fac))
                if ch.tag == "note":
                    _scale_note_div_attrs(ch, seg_fac)
            elif ch.tag in ("direction", "harmony", "sound", "listening"):
                seg_fac = required_f / cur_scale_div
                for off_el in (*ch.findall("./offset"), *ch.findall("./sound/offset"), *ch.findall("./listening/offset")):
                    ov = _parse_num_frac(_elem_text(off_el))
                    if ov is not None:
                        _set_clean_text(off_el, _format_num_frac(ov * seg_fac))
                if ch.tag == "sound":
                    _scale_jump_divisions_attr(ch, seg_fac)
                elif ch.tag == "direction":
                    for snd_el in ch.findall("./sound"):
                        _scale_jump_divisions_attr(snd_el, seg_fac)
            elif ch.tag == "barline":
                _scale_jump_divisions_attr(ch, required_f / cur_scale_div)
        _set_divisions(bar, _format_num_frac(required_f))
        bars = part.findall("measure")
        bar_i = bars.index(bar)
        if bar_i + 1 < len(bars) and not _has_opening_units(bars[bar_i + 1]) and required_f != exit_div:
            _set_divisions(bars[bar_i + 1], _format_num_frac(exit_div))
    else:
        # GM6_03/GM9_10: Compute exact integer scaling multiple without letting finite-decimal offsets overflow int32!
        factor = 1
        for b_val in all_beats:
            factor = math.lcm(factor, _div_lcm_factor((b_val * units_f).denominator))
        required_f = units_f * factor
        if required_f != units_f:
            _increase_precision(part, bar, units_f, required_f)

    position = 0
    for item in bar:
        if item.tag not in ("attributes", "print") and not (item.tag == "barline" and item.get("location") == "left"):
            break
        position += 1
    for beat, source, src_cursor, src_units in missing:
        copied = copy.deepcopy(source)
        for staff in copied.findall("staff"):
            _set_clean_text(staff, "1")
        # Part-specific voice numbers from the conductor's top staff do not apply here.
        for voice in copied.findall("voice"):
            copied.remove(voice)
        src_off = source.find("offset")
        src_sound_yes = src_off is not None and (src_off.get("sound") or "").strip() == "yes"
        offset = copied.find("offset")
        if beat or offset is not None:
            if offset is None:
                offset = etree.Element("offset")
                copied.insert(len(copied.findall("direction-type")), offset)
            _set_clean_text(offset, _format_num_frac(beat * required_f))
            if (
                any(sub.find("offset") is None for sub in (*copied.findall("sound"), *copied.findall("listening")))
                and not any(sub.find("offset") is not None for sub in (*copied.findall("sound"), *copied.findall("listening")))
                and offset.get("sound") is None
            ):
                offset.set("sound", "yes")
        # GM6_04/GM7_02/GM8_03: Independently compute exact effective beat for BOTH <sound> and <listening> children!
        inherited_beat = beat if (offset is not None and (offset.get("sound") or "").strip() == "yes") else Fraction(0)
        for sub_tag in ("sound", "listening"):
            for sub in copied.findall(sub_tag):
                sub_off = sub.find("offset")
                if sub_off is not None:
                    s_val = _parse_num_frac(_elem_text(sub_off)) or Fraction(0)
                    s_beat = src_cursor + s_val / src_units
                    _set_clean_text(sub_off, _format_num_frac(s_beat * required_f))
                else:
                    eff_beat = beat if src_sound_yes else src_cursor
                    if eff_beat != inherited_beat:
                        sub_off = etree.Element("offset")
                        _set_clean_text(sub_off, _format_num_frac(eff_beat * required_f))
                        sub.append(sub_off)
        bar.insert(position, copied)
        position += 1


def split_score(
    source: Path | str | bytes,
    output_dir: Path | str,
    *,
    part_filter: list[str] | None = None,
    split_divisi_voices: bool = False,
    add_multimeasure_rests: bool = True,
    optimize_page_turns: bool = True,
    duplex_page_turns: bool = False,
    min_turn_seconds: float = 2.5,
    add_cue_notes: bool = False,
    cue_min_rest_bars: int = 8,
    cue_bars: int = 2,
) -> list[SplitResult]:
    """Split a full orchestral MusicXML score into individual MuseScore-ready parts."""
    if add_cue_notes:
        from symscore.orchestra_pro import generate_cue_notes

        probe_root = parse_musicxml(source)
        if len(probe_root.findall("./part")) >= 2:
            source, _ = generate_cue_notes(
                source,
                min_rest_bars=cue_min_rest_bars,
                cue_bars=cue_bars,
                target_parts=part_filter,
                rebuild_multimeasure_rests=False,
            )
    root = parse_musicxml(source)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    parts = root.findall("./part")
    if not parts:
        raise ValueError("Score contains no <part> elements")

    # Collect master global directions (tempo / rehearsal marks) from top part by measure index
    master_part = parts[0]
    master_globals = {}
    master_units = 1
    meters = {}
    for idx, m in enumerate(master_part.findall("./measure")):
        meter = m.find("./attributes/time")
        if meter is not None and meter.get("number") is None:
            meters[idx] = meter
        gdirs, _, master_units = _timed_directions(m, master_units)
        if gdirs:
            master_globals[idx] = gdirs

    targets = _resolve_part_ids(root, part_filter)
    results: list[SplitResult] = []
    used_stems = {f.stem.lower() for f in out_dir.glob("*.musicxml")}

    for part in parts:
        pid = part.get("id", "P1")
        pname = _get_part_name(root, pid)
        if targets and pid not in targets:
            continue

        # Check if part has multiple voices (divisi / a 2)
        all_voices: set[str] = set()
        for n in part.findall(".//note"):
            if n.find("cue") is None:
                all_voices.add(_event_voice(n))

        sub_variants: list[tuple[str, str, etree._Element]] = []
        multi_staff = any(int(_elem_text(staves) or "1") > 1 for staves in part.findall("./measure/attributes/staves"))
        multi_staff |= any((_elem_text(st) or "1") != "1" for st in part.findall("./measure/note/staff"))
        if split_divisi_voices and len(all_voices) >= 2 and not multi_staff:
            voices = sorted(all_voices, key=lambda v: (not v.isdecimal(), int(v) if v.isdecimal() else v))
            for number, voice in enumerate(voices, 1):
                sub_variants.append((f"{pid}_{number}", f"{pname} ({number})",
                                     _extract_single_voice(part, voice, voices[0])))
        else:
            sub_variants.append((pid, pname, copy.deepcopy(part)))

        for out_pid, out_name, out_part in sub_variants:
            out_part.set("id", "P1")
            # Propagate missing global rehearsal/tempo marks from master part
            local_units = 1
            for idx, m in enumerate(out_part.findall("./measure")):
                if idx in meters and m.find("./attributes/time") is None:
                    attr = m.find("attributes")
                    if attr is None:
                        attr = etree.Element("attributes")
                        m.insert(0, attr)
                    pos = sum(el.tag in ("footnote", "level", "divisions", "key") for el in attr)
                    attr.insert(pos, copy.deepcopy(meters[idx]))
                if part is not master_part:
                    local, start_units, local_units = _timed_directions(m, local_units)
                    if idx in master_globals:
                        _copy_global_directions(out_part, m, master_globals[idx], local, start_units)

            # GM3_03: Sanitize part copy BEFORE multirest & page-turn analysis so empty <figured-bass/>
            # never fractures long rest runs on direct part splitting!
            _sanitize_musicxml40_xsd_quirks(out_part)
            if optimize_page_turns and len(parts) > 1:
                _release_full_score_breaks(out_part)
            mm_groups = _insert_multimeasure_rest_hints(out_part) if add_multimeasure_rests else 0
            pt_breaks = (
                _insert_page_turn_breaks(
                    out_part,
                    duplex_recto_only=duplex_page_turns,
                    min_turn_seconds=min_turn_seconds,
                )
                if optimize_page_turns
                else 0
            )

            # Build standalone score-partwise document preserving work/identification/defaults
            new_root = etree.Element("score-partwise", version=root.get("version", "4.0"))
            for header_tag in ("work", "movement-number", "movement-title", "identification", "defaults"):
                el = root.find(f"./{header_tag}")
                if el is not None:
                    new_root.append(copy.deepcopy(el))

            # C16/C11: Rebuild/remap `gm-cue-clefs` strictly for this split/divisi part (`p="P1"`, `pn=out_name.lower()`)
            # and sync per-bar cue voices `bv` to the actual cue voices present in `out_part`!
            src_cue_recs = _read_cue_clef_registry(root)
            if src_cue_recs:
                if out_part.find(".//note/cue") is not None:
                    matched_src = _select_registry_records_for_part(src_cue_recs, root, pid, pname)
                    out_ms = out_part.findall("./measure")
                    remapped_src: list[dict] = []
                    for r in matched_src:
                        nr = copy.deepcopy(r)
                        nr["p"] = "P1"
                        nr["pn"] = out_name.strip().lower()
                        actual_bv: dict[str, str] = {}
                        for b_idx in nr.get("cb") or []:
                            if isinstance(b_idx, int) and 0 <= b_idx < len(out_ms):
                                c_vs = [_event_voice(n) for n in out_ms[b_idx].findall("./note") if n.find("cue") is not None]
                                if c_vs:
                                    actual_bv[str(b_idx)] = c_vs[0]
                        if actual_bv:
                            nr["bv"] = actual_bv
                            nr["v"] = sorted(set(actual_bv.values()))
                        remapped_src.append(nr)
                    _write_cue_clef_registry(new_root, remapped_src)
                else:
                    _write_cue_clef_registry(new_root, [])

            part_list = etree.SubElement(new_root, "part-list")
            orig_sp = next((sp for sp in root.findall("./part-list/score-part") if sp.get("id") == pid), None)
            if orig_sp is not None:
                sp_copy = copy.deepcopy(orig_sp)
                sp_copy.set("id", "P1")
                pn_el = sp_copy.find("part-name")
                if pn_el is None:
                    pn_el = etree.SubElement(sp_copy, "part-name")
                pn_el.text = out_name
                part_list.append(sp_copy)
            else:
                sp_new = etree.SubElement(part_list, "score-part", id="P1")
                etree.SubElement(sp_new, "part-name").text = out_name

            new_root.append(out_part)

            base_stem = _sanitize_filename(out_name)
            unique_stem = base_stem
            if unique_stem.lower() in used_stems:
                unique_stem = f"{base_stem}_{_sanitize_filename(out_pid)}"
            suffix_n = 2
            while unique_stem.lower() in used_stems:
                unique_stem = f"{base_stem}_{suffix_n}"
                suffix_n += 1
            used_stems.add(unique_stem.lower())
            out_file = out_dir / f"{unique_stem}.musicxml"
            out_file.write_bytes(serialize_musicxml(new_root))
            results.append(
                SplitResult(
                    part_id=out_pid,
                    part_name=out_name,
                    output_path=out_file,
                    measure_count=len(out_part.findall("./measure")),
                    multimeasure_rest_groups=mm_groups,
                    page_turn_breaks=pt_breaks,
                )
            )

    return results


def _read_cue_clef_registry(root: etree._Element | None) -> list[dict]:
    """Read `<identification><miscellaneous><miscellaneous-field name="gm-cue-clefs">` JSON list if present."""
    if root is None:
        return []
    misc = root.find("./identification/miscellaneous")
    if misc is None:
        return []
    mf = next((f for f in misc.findall("./miscellaneous-field") if f.get("name") == "gm-cue-clefs"), None)
    if mf is None or not (mf.text or "").strip():
        return []
    import json as _json

    try:
        loaded = _json.loads(mf.text)
    except ValueError:
        return []
    return [r for r in loaded if isinstance(r, dict)] if isinstance(loaded, list) else []


def _write_cue_clef_registry(root: etree._Element, records: list[dict]) -> None:
    """Write or prune `<identification><miscellaneous><miscellaneous-field name="gm-cue-clefs">` in XSD order."""
    import json as _json

    ident = root.find("./identification")
    if not records:
        if ident is not None:
            misc = ident.find("./miscellaneous")
            if misc is not None:
                for mf in list(misc.findall("./miscellaneous-field")):
                    if mf.get("name") == "gm-cue-clefs":
                        misc.remove(mf)
                if len(misc) == 0:
                    ident.remove(misc)
            if len(ident) == 0:
                root.remove(ident)
        return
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
    if mf is None:
        mf = etree.SubElement(misc, "miscellaneous-field", name="gm-cue-clefs")
    mf.text = _json.dumps(records, separators=(",", ":"))


def _resolve_registry_part_owner(
    records: list[dict],
    root: etree._Element | None,
) -> dict[int, str]:
    """Compute global 1-to-1 owner part ID for each `gm-cue-clefs` record in `root` (C13).

    Prevents reordered + renumbered parts (e.g., MuseScore export swapping P1/P2 between Viola & Cello)
    from cross-matching stale IDs against parts with conflicting names!
    """
    owners: dict[int, str] = {}
    if root is None:
        return owners
    parts_info: list[tuple[str, str]] = []
    for p_el in root.findall("./part"):
        p_id = (p_el.get("id") or "").strip()
        p_nm = (_get_part_name(root, p_id) or "").strip().lower()
        if p_id:
            parts_info.append((p_id, p_nm))
    name_to_pids: dict[str, list[str]] = {}
    pid_to_name: dict[str, str] = {}
    for p_id, p_nm in parts_info:
        pid_to_name[p_id] = p_nm
        if p_nm:
            name_to_pids.setdefault(p_nm, []).append(p_id)

    for r_idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            continue
        rec_p = str(rec.get("p") or "").strip()
        rec_pn = str(rec.get("pn") or "").strip().lower()
        # Priority 1: Exact (id, name) agreement (or id match when rec_pn is absent)
        if rec_p and rec_p in pid_to_name and (not rec_pn or pid_to_name[rec_p] == rec_pn):
            owners[r_idx] = rec_p
            continue
        # Priority 2: Unique name match in root (handles reordered/renumbered scores cleanly!)
        if rec_pn and len(name_to_pids.get(rec_pn, ())) == 1:
            owners[r_idx] = name_to_pids[rec_pn][0]
            continue
        # Priority 3: Fallback to rec_p ONLY when rec_pn does NOT exist elsewhere in root (e.g. user renamed the part)
        if rec_p and rec_p in pid_to_name and (not rec_pn or rec_pn not in name_to_pids):
            owners[r_idx] = rec_p
    return owners


def _select_registry_records_for_part(
    records: list[dict],
    root: etree._Element | None,
    match_pid: str,
    match_pname: str,
) -> list[dict]:
    """Select `gm-cue-clefs` records bound strictly via global 1-to-1 part ownership in `root` (C13)."""
    if root is not None and match_pid:
        owners = _resolve_registry_part_owner(records, root)
        return [rec for idx, rec in enumerate(records) if owners.get(idx) == match_pid]
    norm_pn = match_pname.strip().lower()
    out: list[dict] = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        rec_p = rec.get("p")
        rec_pn = str(rec.get("pn") or "").strip().lower()
        if (isinstance(rec_p, str) and bool(match_pid) and rec_p == match_pid) or (bool(norm_pn) and rec_pn == norm_pn):
            out.append(rec)
    return out


def _dedup_part_cue_clef_ids(part: etree._Element, global_used_ids: set[str], part_prefix: str) -> None:
    """Guarantee globally unique `<clef id="...">` across merged parts while keeping `-run-` cue/restore links intact (X02)."""
    run_tag_map: dict[str, str] = {}
    clefs = list(part.findall("./measure/attributes/clef"))
    # First pass: determine unique remapped run tags if any cue/restore ID in this part collides globally
    needs_run_remap: set[str] = set()
    for cl in clefs:
        cid = (cl.get("id") or "").strip()
        if not cid:
            continue
        if (cid.startswith("gm-cue-clef-") or cid.startswith("gm-cue-restore-")) and "-run-" in cid:
            rtag = cid.split("-run-", 1)[1].split("-hex-", 1)[0].split("-was-", 1)[0]
            if cid in global_used_ids:
                needs_run_remap.add(rtag)

    for cl in clefs:
        cid = (cl.get("id") or "").strip()
        if not cid:
            continue
        new_cid = cid
        if (cid.startswith("gm-cue-clef-") or cid.startswith("gm-cue-restore-")) and "-run-" in cid:
            pre, rest = cid.split("-run-", 1)
            suffix = ""
            if "-hex-" in rest:
                rtag, tail = rest.split("-hex-", 1)
                suffix = f"-hex-{tail}"
            elif "-was-" in rest:
                rtag, tail = rest.split("-was-", 1)
                suffix = f"-was-{tail}"
            else:
                rtag = rest
            if rtag in needs_run_remap or cid in global_used_ids:
                if rtag not in run_tag_map:
                    cand_tag = f"{part_prefix}_{rtag}"
                    n = 2
                    while any(f"-run-{cand_tag}" in u for u in global_used_ids):
                        cand_tag = f"{part_prefix}_{rtag}_{n}"
                        n += 1
                    run_tag_map[rtag] = cand_tag
                new_rtag = run_tag_map[rtag]
                base_pre = pre
                cand = f"{base_pre}-run-{new_rtag}{suffix}"
                n = 2
                while cand in global_used_ids:
                    cand = f"{base_pre}-{n}-run-{new_rtag}{suffix}"
                    n += 1
                new_cid = cand
        elif cid in global_used_ids:
            base = f"{part_prefix}-{cid}"
            cand = base
            n = 2
            while cand in global_used_ids:
                cand = f"{base}-{n}"
                n += 1
            new_cid = cand
        cl.set("id", new_cid)
        global_used_ids.add(new_cid)


def _safe_parse_orig_clef(orig_hex: object, used_ids: set[str]) -> etree._Element | None:
    """Safely parse & validate an encoded `<clef>` element from hex before replacing in `<attributes>` (C10d/C18)."""
    if not isinstance(orig_hex, str) or not orig_hex or len(orig_hex) > 4096:
        return None
    try:
        raw = bytes.fromhex(orig_hex)
        parser = etree.XMLParser(
            resolve_entities=False,
            no_network=True,
            recover=False,
            remove_comments=True,
            remove_pis=True,
        )
        el = etree.fromstring(raw, parser=parser)
    except (ValueError, etree.XMLSyntaxError):
        return None
    if el.tag != "clef":
        return None
    allowed_children = {"sign", "line", "clef-octave-change"}
    if any((not isinstance(ch.tag, str)) or (ch.tag not in allowed_children) for ch in el):
        return None
    if el.find("sign") is None:
        return None
    cid = el.get("id")
    if cid and cid in used_ids:
        el.attrib.pop("id", None)
    return el


def _restore_or_prune_generated_cue_clefs(
    part: etree._Element,
    stripped_bar_indices: set[int],
    *,
    registry_root: etree._Element | None = None,
    orig_part_id: str | None = None,
    part_name: str | None = None,
) -> dict[int, set[str]]:
    """Restore or remove ONLY `<clef>` elements explicitly generated by `generate_cue_notes` (B20a/B20b/B20c/C10..C14).
    Returns per-bar recorded cue voice IDs `{bar_idx: {voice_id, ...}}` for stripped cue bars."""
    recorded_cue_voices_by_bar: dict[int, set[str]] = {}
    if not stripped_bar_indices:
        return recorded_cue_voices_by_bar
    measures = part.findall("./measure")
    root = registry_root if registry_root is not None else (part.getroottree().getroot() if hasattr(part, "getroottree") else None)
    used_ids = {el.get("id") for el in root.iter() if isinstance(el.tag, str) and el.get("id")} if root is not None else set()
    stripped_run_tags: set[str] = set()
    handled_id_bars: set[int] = set()
    for idx in sorted(stripped_bar_indices):
        m = measures[idx]
        for attr in list(m.findall("./attributes")):
            for cl in list(attr.findall("./clef")):
                cid = (cl.get("id") or "").strip()
                if cid.startswith("gm-cue-clef-"):
                    handled_id_bars.add(idx)
                    if "-run-" in cid:
                        rtag = cid.split("-run-", 1)[1].split("-hex-", 1)[0].split("-was-", 1)[0]
                        stripped_run_tags.add(rtag)
                    if "-hex-" in cid:
                        restored = _safe_parse_orig_clef(cid.split("-hex-", 1)[1], used_ids)
                        if restored is not None:
                            attr.replace(cl, restored)
                        # C18: Never silently delete a clef when orig payload fails safe validation!
                    elif "-was-" in cid:
                        spec = cid.split("-was-", 1)[1]
                        parts_spec = spec.split("-")
                        sign_val = parts_spec[0] if parts_spec else "percussion"
                        line_val = parts_spec[1] if len(parts_spec) > 1 and parts_spec[1] != "none" else None
                        oct_val = parts_spec[2] if len(parts_spec) > 2 and parts_spec[2] != "none" else None
                        cl.attrib.pop("id", None)
                        for ch in list(cl):
                            cl.remove(ch)
                        etree.SubElement(cl, "sign").text = sign_val
                        if line_val:
                            etree.SubElement(cl, "line").text = line_val
                        if oct_val:
                            etree.SubElement(cl, "clef-octave-change").text = oct_val
                    else:
                        attr.remove(cl)
            if len(attr) == 0:
                m.remove(attr)
        # Clean generated restore clef immediately after stripped bar (legacy ID format without run tag)
        nxt_idx = idx + 1
        if nxt_idx < len(measures) and nxt_idx not in stripped_bar_indices:
            nxt_m = measures[nxt_idx]
            for attr in list(nxt_m.findall("./attributes")):
                for cl in list(attr.findall("./clef")):
                    cid = (cl.get("id") or "").strip()
                    if cid.startswith("gm-cue-restore-") and "-run-" not in cid:
                        handled_id_bars.add(nxt_idx)
                        if "-hex-" in cid:
                            restored = _safe_parse_orig_clef(cid.split("-hex-", 1)[1], used_ids)
                            if restored is not None:
                                attr.replace(cl, restored)
                            continue
                        attr.remove(cl)
                if len(attr) == 0:
                    nxt_m.remove(attr)
    # Clean any generated cue/restore clefs linked to the stripped cue run(s) (handles empty middle/trailing cue bars!)
    if stripped_run_tags:
        for m_i, m in enumerate(measures):
            for attr in list(m.findall("./attributes")):
                for cl in list(attr.findall("./clef")):
                    cid = (cl.get("id") or "").strip()
                    if (cid.startswith("gm-cue-restore-") or cid.startswith("gm-cue-clef-")) and "-run-" in cid:
                        rtag = cid.split("-run-", 1)[1].split("-hex-", 1)[0].split("-was-", 1)[0]
                        if rtag in stripped_run_tags:
                            handled_id_bars.add(m_i)
                            if "-hex-" in cid:
                                restored = _safe_parse_orig_clef(cid.split("-hex-", 1)[1], used_ids)
                                if restored is not None:
                                    attr.replace(cl, restored)
                                continue
                            attr.remove(cl)
                if len(attr) == 0:
                    m.remove(attr)

    # C10..C14: Consult MuseScore-4 round-trip-safe `gm-cue-clefs` ledger with:
    # - C13: Strict binding to `orig_part_id` (and original unique name in `root`) BEFORE renumbering!
    # - C12: Global ordered 1-to-1 monotonic disjoint matching across multi-run equal-length cues!
    # - C14: Per-entry skip for `b_i in handled_id_bars` (never dropping an entire record on partial ID loss)!
    # - C11: Per-bar cue voice mapping (`bv`) so other bars' native voices are never touched!
    pid = (part.get("id") or "").strip()
    match_pid = orig_part_id.strip() if (orig_part_id and orig_part_id.strip()) else pid
    match_pn = (
        ((_get_part_name(root, match_pid) if root is not None and match_pid else "") or part_name or "")
        .strip()
        .lower()
    )
    if root is not None and (match_pid or match_pn):
        misc = root.find("./identification/miscellaneous")
        mf = next((f for f in misc.findall("./miscellaneous-field") if f.get("name") == "gm-cue-clefs"), None) if misc is not None else None
        if mf is not None and (mf.text or "").strip():
            import json as _json

            try:
                records = _json.loads(mf.text)
            except ValueError:
                records = None
            if isinstance(records, list):
                def_line = {"G": "2", "F": "4", "C": "3", "percussion": "2", "TAB": "5"}

                def _is_prim_s1(c: etree._Element) -> bool:
                    if (c.get("additional") or "").strip().lower() == "yes":
                        return False
                    n = c.get("number")
                    if n is None:
                        return True
                    try:
                        return int(n.strip()) == 1
                    except ValueError:
                        return False

                def _cl_spec(c: etree._Element) -> tuple[str, str, int]:
                    sg = "".join(c.find("sign").itertext()).strip() if c.find("sign") is not None else "G"
                    raw_l = "".join(c.find("line").itertext()).strip() if c.find("line") is not None else ""
                    if raw_l:
                        try:
                            ln = str(int(raw_l))
                        except ValueError:
                            ln = raw_l
                    else:
                        ln = def_line.get(sg, "2")
                    ot = "".join(c.find("clef-octave-change").itertext()).strip() if c.find("clef-octave-change") is not None else ""
                    try:
                        oc = int(ot) if ot else 0
                    except ValueError:
                        oc = 0
                    return (sg, ln, oc)

                def _spec_matches(actual: tuple[str, str, int], exp: tuple[str, str, int]) -> bool:
                    # C10e: MuseScore 4 omits <line> on percussion clefs -> match percussion by sign regardless of line!
                    if exp[0].lower() == "percussion" and actual[0].lower() == "percussion":
                        return actual[2] == exp[2]
                    return actual == exp

                # Chronological onset-0 primary staff-1 clefs (including after <backup> returning to t=0 — C18 parity!)
                bar_open_divs: list[Fraction] = []
                cur_d = Fraction(1)
                for tm_el in measures:
                    bar_open_divs.append(cur_d)
                    for ch_el in tm_el:
                        if ch_el.tag == "attributes":
                            d_f = _parse_num_frac(_elem_text(ch_el.find("divisions")))
                            if d_f is not None and d_f > 0:
                                cur_d = d_f

                def _onset0_prim_clefs(m_idx_loc: int) -> list[tuple[etree._Element, etree._Element]]:
                    tm_loc = measures[m_idx_loc]
                    cd = bar_open_divs[m_idx_loc] if m_idx_loc < len(bar_open_divs) else Fraction(1)
                    ct = Fraction(0)
                    out_cls: list[tuple[etree._Element, etree._Element]] = []
                    for ch_el in tm_loc:
                        if not isinstance(ch_el.tag, str):
                            continue
                        if ch_el.tag == "attributes":
                            d_f = _parse_num_frac(_elem_text(ch_el.find("divisions")))
                            if d_f is not None and d_f > 0:
                                cd = d_f
                            if ct == 0:
                                for cl_el in ch_el.findall("./clef"):
                                    if _is_prim_s1(cl_el):
                                        out_cls.append((ch_el, cl_el))
                        elif ch_el.tag == "backup":
                            d_f = _parse_num_frac(_elem_text(ch_el.find("duration")))
                            if d_f is not None and d_f > 0:
                                ct = max(Fraction(0), ct - d_f / cd)
                        elif ch_el.tag == "forward":
                            d_f = _parse_num_frac(_elem_text(ch_el.find("duration")))
                            if d_f is not None and d_f > 0:
                                ct += d_f / cd
                        elif ch_el.tag == "note" and ch_el.find("grace") is None and ch_el.find("chord") is None:
                            d_f = _parse_num_frac(_elem_text(ch_el.find("duration")))
                            if d_f is not None and d_f > 0:
                                ct += d_f / cd
                    return out_cls

                # C13: Resolve global 1-to-1 part ownership so reordered/renumbered parts never cross-match!
                rec_owners = _resolve_registry_part_owner(records, root)

                # Identify records belonging strictly to this part & compute valid candidate deltas
                part_rec_indices: list[int] = []
                cand_deltas_by_idx: dict[int, list[int]] = {}
                for r_idx, rec in enumerate(records):
                    if not isinstance(rec, dict):
                        continue
                    if rec_owners.get(r_idx) != match_pid:
                        continue
                    raw_cb = rec.get("cb")
                    raw_clefs = rec.get("clefs")
                    if not isinstance(raw_cb, list) or not raw_cb or not all(isinstance(x, int) and not isinstance(x, bool) for x in raw_cb):
                        continue
                    if not isinstance(raw_clefs, list):
                        continue
                    cb_min = min(raw_cb)
                    cands = sorted(
                        {
                            sb - cb_min
                            for sb in stripped_bar_indices
                            if all((b + (sb - cb_min)) in stripped_bar_indices for b in raw_cb)
                            and all(
                                isinstance(ent, dict)
                                and isinstance(ent.get("b"), int)
                                and not isinstance(ent.get("b"), bool)
                                and 0 <= (ent["b"] + (sb - cb_min)) < len(measures)
                                for ent in raw_clefs
                            )
                        }
                    )
                    if cands:
                        part_rec_indices.append(r_idx)
                        cand_deltas_by_idx[r_idx] = cands

                def _delta_clef_verified(rec_obj: dict, d_val: int) -> bool:
                    r_clefs = rec_obj.get("clefs") or []
                    if not r_clefs:
                        return True
                    for ent in r_clefs:
                        b_i = ent["b"] + d_val
                        if b_i in handled_id_bars:
                            return True
                        exp_sp = (str(ent.get("s") or "G"), str(ent.get("l") or "2"), int(ent.get("o") or 0))
                        if any(_spec_matches(_cl_spec(cl_el), exp_sp) for _, cl_el in _onset0_prim_clefs(b_i)):
                            return True
                    return False

                # C12a: Polynomial O(R * M^2) order-preserving DP (fixes exponential DFS timeout on 20+ equal runs!)
                # C12b: Partial-match fallback enforces strict bidirectional uniqueness (no two records competing for one run)!
                ordered_recs = sorted(part_rec_indices, key=lambda ri: (min(records[ri]["cb"]), ri))
                assigned_delta: dict[int, int] = {}

                def _dp_unique_monotonic(
                    rec_idxs: list[int],
                    cands_map: dict[int, list[int]],
                ) -> tuple[int, dict[int, int]]:
                    """Return `(capped_count in {0, 1, 2}, unique_assignment_if_1)` in O(R * M^2) time."""
                    n_r = len(rec_idxs)
                    if n_r == 0:
                        return 0, {}
                    spans: list[list[tuple[int, int, int]]] = []
                    for ri in rec_idxs:
                        rcb = records[ri]["cb"]
                        c_min, c_max = min(rcb), max(rcb)
                        spans.append([(d, c_min + d, c_max + d) for d in cands_map[ri]])
                    ways: list[list[int]] = [[1] * len(spans[0])]
                    parents: list[list[int]] = [[-1] * len(spans[0])]
                    for i in range(1, n_r):
                        cur_w: list[int] = []
                        cur_p: list[int] = []
                        prev_sp = spans[i - 1]
                        prev_w = ways[i - 1]
                        for _, s_min, _ in spans[i]:
                            tot = 0
                            last_p = -1
                            for p_idx, (_, _, p_max) in enumerate(prev_sp):
                                if prev_w[p_idx] > 0 and p_max < s_min:
                                    tot += prev_w[p_idx]
                                    last_p = p_idx
                                    if tot >= 2:
                                        tot = 2
                                        break
                            cur_w.append(tot)
                            cur_p.append(last_p)
                        ways.append(cur_w)
                        parents.append(cur_p)
                    total = 0
                    win_k = -1
                    for k, w_val in enumerate(ways[-1]):
                        if w_val > 0:
                            total += w_val
                            win_k = k
                            if total >= 2:
                                return 2, {}
                    if total != 1 or win_k < 0:
                        return 0, {}
                    sol: dict[int, int] = {}
                    k = win_k
                    for i in range(n_r - 1, -1, -1):
                        sol[rec_idxs[i]] = spans[i][k][0]
                        k = parents[i][k]
                    return 1, sol

                if ordered_recs:
                    cnt_full, sol_full = _dp_unique_monotonic(ordered_recs, cand_deltas_by_idx)
                    if cnt_full == 1:
                        assigned_delta = sol_full
                    elif cnt_full >= 2:
                        ver_map = {
                            ri: [d for d in cand_deltas_by_idx[ri] if _delta_clef_verified(records[ri], d)] or cand_deltas_by_idx[ri]
                            for ri in ordered_recs
                        }
                        cnt_v, sol_v = _dp_unique_monotonic(ordered_recs, ver_map)
                        if cnt_v == 1:
                            assigned_delta = sol_v
                    else:
                        # C12b: Partial strip -> strict bidirectional uniqueness!
                        # Narrow each record's candidates by clef-spec presence ONLY when it actually filters out bogus shifts;
                        # accept (ri, d) ONLY if ri has 1 candidate bar-set AND NO other record has ANY overlapping candidate!
                        cand_sets_by_ri: dict[int, list[tuple[int, frozenset[int]]]] = {}
                        for ri in ordered_recs:
                            cands = cand_deltas_by_idx[ri]
                            vc = [d for d in cands if _delta_clef_verified(records[ri], d)]
                            use_cands = vc if vc else cands
                            cand_sets_by_ri[ri] = [
                                (d, frozenset(b + d for b in records[ri]["cb"])) for d in use_cands
                            ]
                        for ri in ordered_recs:
                            entries_i = cand_sets_by_ri[ri]
                            if len(entries_i) != 1:
                                continue
                            d_val, bars_i = entries_i[0]
                            contested = False
                            for rj in ordered_recs:
                                if rj == ri:
                                    continue
                                if any(bars_i & bars_j for _, bars_j in cand_sets_by_ri[rj]):
                                    contested = True
                                    break
                            if not contested:
                                assigned_delta[ri] = d_val

                remaining: list = []
                changed_reg = False
                for r_idx, rec in enumerate(records):
                    if r_idx not in assigned_delta:
                        remaining.append(rec)
                        continue
                    delta = assigned_delta[r_idx]
                    raw_cb = rec["cb"]
                    raw_clefs = rec["clefs"]

                    # C11: Collect per-bar cue voices from `bv` (fallback to legacy `v` only when `bv` absent)
                    raw_bv = rec.get("bv")
                    if isinstance(raw_bv, dict) and raw_bv:
                        for b_key, v_val in raw_bv.items():
                            try:
                                b_shifted = int(b_key) + delta
                            except (TypeError, ValueError):
                                continue
                            if isinstance(v_val, str) and v_val.strip():
                                recorded_cue_voices_by_bar.setdefault(b_shifted, set()).add(v_val.strip())
                    else:
                        raw_vs = rec.get("v")
                        if isinstance(raw_vs, list):
                            for b_orig in raw_cb:
                                b_shifted = b_orig + delta
                                for rv in raw_vs:
                                    if isinstance(rv, str) and rv.strip():
                                        recorded_cue_voices_by_bar.setdefault(b_shifted, set()).add(rv.strip())

                    # C14: Skip ONLY individual entries already handled by XML IDs (never discard the entire record!)
                    unmatched_entries: list[dict] = []
                    any_matched = False
                    for entry in raw_clefs:
                        if not isinstance(entry, dict):
                            continue
                        b_i = entry["b"] + delta
                        if b_i in handled_id_bars:
                            any_matched = True
                            continue
                        tm = measures[b_i]
                        exp_spec = (str(entry.get("s") or "G"), str(entry.get("l") or "2"), int(entry.get("o") or 0))
                        matched = False
                        for attr, cl in reversed(_onset0_prim_clefs(b_i)):
                            if not _spec_matches(_cl_spec(cl), exp_spec):
                                continue
                            if entry.get("orig"):
                                restored = _safe_parse_orig_clef(entry["orig"], used_ids)
                                if restored is not None:
                                    attr.replace(cl, restored)
                                    matched = True
                                # C18: Never silently delete a clef when orig payload fails safe validation!
                                break
                            attr.remove(cl)
                            if len(attr) == 0 and attr.getparent() is tm:
                                tm.remove(attr)
                            matched = True
                            break
                        if matched:
                            any_matched = True
                        else:
                            unmatched_entries.append(entry)
                    # C10e: Keep unconsumed record if entries failed to match (never silently discard unresolved ledger!)
                    if unmatched_entries:
                        if any_matched:
                            changed_reg = True
                            remaining.append({**rec, "clefs": unmatched_entries})
                        else:
                            remaining.append(rec)
                    else:
                        changed_reg = True
                if changed_reg:
                    if remaining:
                        mf.text = _json.dumps(remaining, separators=(",", ":"))
                    else:
                        misc.remove(mf)
                        if len(misc) == 0:
                            ident = root.find("./identification")
                            if ident is not None:
                                ident.remove(misc)
                                if len(ident) == 0:
                                    root.remove(ident)
    return recorded_cue_voices_by_bar


def _strip_cue_notes(
    part: etree._Element,
    *,
    registry_root: etree._Element | None = None,
    orig_part_id: str | None = None,
    part_name: str | None = None,
) -> int:
    """Strip <cue/> notes (and clean orphaned cue voice backups, placeholder rests & generated cue clefs) from a part."""
    removed = 0
    stripped_bar_indices: set[int] = set()
    cue_note_voices_by_bar: dict[int, set[str]] = {}
    measures = part.findall("./measure")
    for m_idx, measure in enumerate(measures):
        cue_notes = [n for n in measure.findall("./note") if n.find("cue") is not None]
        if not cue_notes:
            continue
        stripped_bar_indices.add(m_idx)
        cue_note_voices_by_bar[m_idx] = {_event_voice(n) for n in cue_notes}
        main_voices = {_event_voice(n) for n in measure.findall("note") if n.find("cue") is None}
        cue_only = {_event_voice(n) for n in cue_notes} - main_voices
        discarded = set()
        for cn in cue_notes:
            removed += 1
            if ((main_voices and _event_voice(cn) in cue_only)
                    or cn.find("grace") is not None or cn.find("chord") is not None):
                discarded.add(cn)
                continue
            for field in list(cn):
                if field.tag not in ("duration", "voice", "type", "dot", "time-modification", "staff"):
                    cn.remove(field)
            for attr in ("print-object", "print-spacing"):
                cn.attrib.pop(attr, None)
            kind = cn.find("type")
            if kind is not None:
                kind.attrib.pop("size", None)
            cn.insert(0, etree.Element("rest"))
        if main_voices:
            for child in measure:
                if child.find("voice") is not None and _event_voice(child) in cue_only:
                    if child.tag == "forward":
                        discarded.add(child)
                    elif child.tag == "direction":
                        if _is_global_direction(child):
                            child.remove(child.find("voice"))
                        else:
                            discarded.add(child)
        _omit_events(measure, discarded, default_voice=min(main_voices, default="1"))
        # Remove small cue instrument cue labels (e.g. "Fl.", "Ob.", "Bsn. I.") on rest-only bars
        if _measure_is_whole_rest_only(measure):
            theory = load_theory()
            for d in list(measure.findall("./direction")):
                if _is_global_direction(d):
                    continue
                words = [((w.text or "").strip()) for w in d.findall(".//words")]
                if words and all(theory.resolve_instrument(w) is not None for w in words):
                    measure.remove(d)
    rec_voices_by_bar = _restore_or_prune_generated_cue_clefs(
        part,
        stripped_bar_indices,
        registry_root=registry_root,
        orig_part_id=orig_part_id,
        part_name=part_name,
    )
    # C10f/C11: Clean MuseScore-reexported placeholder rests & backups ONLY in each bar's recorded cue-only voice!
    if rec_voices_by_bar and stripped_bar_indices:
        for m_idx in sorted(stripped_bar_indices):
            bar_rec_voices = rec_voices_by_bar.get(m_idx)
            if not bar_rec_voices:
                continue
            measure = measures[m_idx]
            all_notes = measure.findall("note")
            other_voices = {_event_voice(n) for n in all_notes if _event_voice(n) not in bar_rec_voices}
            if not other_voices:
                continue
            extra_discard: set[etree._Element] = set()
            actual_bar_cue_voices = cue_note_voices_by_bar.get(m_idx, set())
            for rv in bar_rec_voices:
                # C11/C16: ONLY clean placeholder rests in a voice that ACTUALLY held <cue/> notes on this exact bar!
                if rv not in actual_bar_cue_voices:
                    continue
                rv_notes = [n for n in all_notes if _event_voice(n) == rv]
                if rv_notes and all(n.find("rest") is not None for n in rv_notes):
                    extra_discard.update(rv_notes)
                    for child in measure:
                        if child.find("voice") is not None and _event_voice(child) == rv:
                            if child.tag == "forward":
                                extra_discard.add(child)
                            elif child.tag == "direction" and not _is_global_direction(child):
                                extra_discard.add(child)
            if extra_discard:
                _omit_events(measure, extra_discard, default_voice=min(other_voices))
    return removed


def _clear_multimeasure_rest_hints(part: etree._Element) -> None:
    """Remove <multiple-rest> tags (full scores display every bar individually)."""
    for ms in part.findall(".//measure-style"):
        mr = ms.find("multiple-rest")
        if mr is not None:
            ms.remove(mr)
            if len(ms) == 0:
                ms.getparent().remove(ms)


def measure_extent(measure, units=None, *, movements=None):
    """Return peak and exit in ticks (or exact Fraction if decimal), or quarter beats if opening units are given (GM4_10)."""
    cursor = peak = onset = Fraction(0)
    u_frac = Fraction(units) if units is not None else None
    note_index = 0
    for item in measure:
        if item.tag == "note":
            note_index += 1
        if u_frac is not None and item.tag == "attributes":
            div_el = item.find("divisions")
            if div_el is not None:
                df = _parse_num_frac(_elem_text(div_el))
                if df is None or df <= 0:
                    raise ValueError("小节内时值单位无效")
                u_frac = df
        if item.tag not in ("note", "backup", "forward") or item.find("grace") is not None:
            continue
        dur_f = _parse_num_frac(_elem_text(item.find("duration")))
        if dur_f is None or dur_f <= 0:
            raise ValueError("存在无效时值，请先更正后再合并")
        duration = dur_f if u_frac is None else (dur_f / u_frac)
        if item.tag == "backup":
            cursor -= duration
            if cursor < 0:
                raise ValueError("声部起点早于小节起点，请先更正后再合并")
            if movements is not None:
                movements.append({"before": note_index, "resume": float(cursor)})
        elif item.find("chord") is not None:
            peak = max(peak, onset + duration)
        else:
            if movements is not None and item.tag == "forward":
                movements.append({"before": note_index, "forward": float(duration),
                                  "voice": _elem_text(item.find("voice")) or "1"})
            onset = cursor
            cursor += duration
            peak = max(peak, cursor)
    if u_frac is None:
        p_out = int(peak) if peak.denominator == 1 else peak
        c_out = int(cursor) if cursor.denominator == 1 else cursor
        return p_out, c_out
    return peak, cursor


def _extract_time_sig_timeline(part: etree._Element) -> list[tuple[int, str]]:
    timeline: list[tuple[int, str]] = []
    for idx, m in enumerate(part.findall("./measure")):
        for t in m.findall("./attributes/time"):
            try:
                label = "senza-misura" if t.find("senza-misura") is not None else read_meter(t)[0]
            except ValueError as exc:
                raise ScoreAlignmentError(f"Invalid meter in measure {idx+1}") from exc
            if not timeline or timeline[-1][1] != label:
                timeline.append((idx + 1, label))
    return timeline


def _measure_in_range(measure: etree._Element, measure_range: tuple[int, int] | None) -> bool:
    if measure_range is None:
        return True
    lo, hi = measure_range
    raw = (measure.get("number") or "").strip()
    return raw.isdecimal() and lo <= int(raw) <= hi


def _check_scope(root, targets, measure_range):
    found = set()
    for part in root.findall("part"):
        pid = part.get("id", "")
        if targets and pid not in targets:
            continue
        found.add(pid)
        if measure_range is not None:
            lo, hi = measure_range
            bars = [int(m.get("number")) for m in part.findall("measure") if _measure_in_range(m, measure_range)]
            if (lo < 0 or hi < lo or not bars or len(bars) != hi - lo + 1
                    or any(n != lo + i for i, n in enumerate(bars))):
                raise ValueError(f"Missing or ambiguous measure range {lo}-{hi} in {pid}")
    if not found or targets and targets - found:
        raise ValueError("Requested part not found")


def _check_tied_boundary(part, measure_range):
    """A partial pitch edit may not change only one end of a sustained note."""
    from symscore.validator import _pitch_to_midi

    def pitches(bar, kind):
        result = set()
        for note in bar.findall("note"):
            if not note.xpath("tie[@type=$kind]|notations/tied[@type=$kind]", kind=kind):
                continue
            pitch = note.find("pitch")
            if pitch is not None:
                result.add((_event_voice(note), _pitch_to_midi(pitch)))
        return result

    bars = part.findall("measure")
    for left, right in pairwise(bars):
        if _measure_in_range(left, measure_range) == _measure_in_range(right, measure_range):
            continue
        if pitches(left, "start") & pitches(right, "stop"):
            raise ValueError(f"选区边界跨越第 {left.get('number')} 至 {right.get('number')} 小节的延音线，请一并选择")


def _transpose_part_dom(
    part: etree._Element,
    iv,
    *,
    inst: InstrumentSpec | None = None,
    update_key_signature: bool = True,
    measure_range: tuple[int, int] | None = None,
    measures: tuple[etree._Element, ...] | None = None,
) -> int:
    """Losslessly transpose pitched notes (whole part or measure range) and key signatures."""
    from music21 import key as m21_key
    from music21 import pitch as m21_pitch

    if inst and (inst.transpose_exempt or not inst.pitched):
        return 0

    # Pure octave shift never alters the key signature; partial-bar transposition shouldn't mutate global key sig
    effective_key_update = (
        update_key_signature
        and measure_range is None
        and (iv.semitones % 12 != 0)
        and not (inst and inst.key_signature_exempt)
    )

    if measure_range is not None and iv.semitones:
        _check_tied_boundary(part, measure_range)

    def transpose_pitch(node, prefix=""):
        step_el = node.find(prefix + "step")
        octave_el = node.find("octave") if not prefix else None
        step_txt = "".join(step_el.itertext()).strip().upper() if step_el is not None else ""
        oct_txt = "".join(octave_el.itertext()).strip() if octave_el is not None else ""
        if step_el is None or step_txt not in tuple("ABCDEFG"):
            raise ValueError("移调前请核对音名")
        if not prefix and (octave_el is None or not oct_txt):
            raise ValueError("移调前请核对八度")
        octave = 4 if prefix else int(oct_txt)
        alter_el = node.find(prefix + "alter")
        alter_txt = "".join(alter_el.itertext()).strip() if alter_el is not None else ""
        alter = Fraction(alter_txt) if alter_el is not None and alter_txt else Fraction(0)
        if not iv.semitones % 12:
            new_octave = octave + int(iv.semitones // 12)
        else:
            if alter.denominator != 1:
                raise ValueError("Microtonal transposition requires manual review")
            pitch = m21_pitch.Pitch(step=step_txt, octave=octave)
            if alter:
                pitch.accidental = m21_pitch.Accidental(int(alter))
            shifted = pitch.transpose(iv)
            if shifted.accidental is not None and abs(shifted.accidental.alter) > 2:
                shifted = shifted.getEnharmonic()
            s_attrib = dict(step_el.attrib)
            step_el.clear()
            step_el.attrib.update(s_attrib)
            step_el.text = shifted.step
            if prefix and step_el.get("text"):
                # Do not leave a forced display label naming the old chord.
                step_el.attrib.pop("text")
            new_octave = shifted.octave
            new_alter = int(shifted.accidental.alter) if shifted.accidental is not None else 0
            if new_alter:
                if alter_el is None:
                    alter_el = etree.Element(prefix + "alter")
                    step_el.addnext(alter_el)
                a_attrib = dict(alter_el.attrib)
                alter_el.clear()
                alter_el.attrib.update(a_attrib)
                alter_el.text = str(new_alter)
            elif alter_el is not None:
                node.remove(alter_el)
        if octave_el is not None:
            if not 0 <= new_octave <= 9:
                raise ValueError("移调后超出 MusicXML 可表示的八度范围 0–9")
            o_attrib = dict(octave_el.attrib)
            octave_el.clear()
            octave_el.attrib.update(o_attrib)
            octave_el.text = str(new_octave)

    transposed_notes = 0
    for measure in (part.findall("./measure") if measures is None else measures):
        if not _measure_in_range(measure, measure_range):
            continue
        if effective_key_update:
            for key_el in measure.findall("./attributes/key"):
                fifths_el = key_el.find("fifths")
                fifths_txt = "".join(fifths_el.itertext()).strip() if fifths_el is not None else ""
                if fifths_el is not None and fifths_txt:
                    old_fifths = int(fifths_txt)
                    mode_el = key_el.find("mode")
                    mode_raw = "".join(mode_el.itertext()).strip() if mode_el is not None else ""
                    mode = mode_raw or "major"
                    mode_low = mode.lower()
                    if mode_low == "none" and old_fifths == 0:
                        # MusicXML 4.0 <mode>none</mode> with fifths=0 denotes open/keyless notation (e.g. percussion/atonal)
                        continue
                    try:
                        ks = m21_key.KeySignature(old_fifths).asKey(mode_low if mode_low and mode_low != "none" else "major")
                    except m21_key.KeyException:
                        ks = m21_key.KeySignature(old_fifths).asKey("major")
                    new_ks = ks.transpose(iv)
                    new_fifths = new_ks.sharps
                    # Keep key signatures within standard [-7, +7] range via enharmonic simplification
                    if new_fifths > 7:
                        new_fifths -= 12
                    elif new_fifths < -7:
                        new_fifths += 12
                    f_attrib = dict(fifths_el.attrib)
                    fifths_el.clear()
                    fifths_el.attrib.update(f_attrib)
                    fifths_el.text = str(new_fifths)
                    if mode_low == "none" and mode_el is not None:
                        # Tonal key signature with non-zero old_fifths landing on 0 must not become open/atonal
                        key_el.remove(mode_el)
                    cancel_el = key_el.find("cancel")
                    cancel_txt = "".join(cancel_el.itertext()).strip() if cancel_el is not None else ""
                    if cancel_el is not None and cancel_txt:
                        try:
                            old_cancel = int(cancel_txt)
                            c_ks = m21_key.KeySignature(old_cancel).asKey("major").transpose(iv)
                            new_cancel = c_ks.sharps
                            if new_cancel > 7:
                                new_cancel -= 12
                            elif new_cancel < -7:
                                new_cancel += 12
                            if new_cancel == 0 or new_cancel == new_fifths:
                                key_el.remove(cancel_el)
                                for ko in list(key_el.findall("key-octave")):
                                    if (ko.get("cancel") or "").strip().lower() == "yes":
                                        key_el.remove(ko)
                            else:
                                c_attrib = dict(cancel_el.attrib)
                                cancel_el.clear()
                                cancel_el.attrib.update(c_attrib)
                                cancel_el.text = str(new_cancel)
                        except (ValueError, m21_key.KeyException):
                            pass

        if iv.semitones % 12:
            for harmony in measure.findall("harmony"):
                for root in harmony.findall("root"):
                    transpose_pitch(root, "root-")
                for bass in harmony.findall("bass"):
                    transpose_pitch(bass, "bass-")
        for note_el in measure.findall("./note"):
            pitch_el = note_el.find("pitch")
            if pitch_el is None:
                continue
            transpose_pitch(pitch_el)
            if iv.semitones % 12:
                for acc_el in note_el.findall("accidental"):
                    note_el.remove(acc_el)
            transposed_notes += 1
    return transposed_notes


def _interval_from_spec(spec: str | int):
    from music21 import interval as m21_interval

    if isinstance(spec, int):
        return m21_interval.Interval(spec)
    s = spec.strip()
    try:
        return m21_interval.Interval(int(s))
    except ValueError:
        return m21_interval.Interval(s)


def parse_measure_range(spec: str | None) -> tuple[int, int] | None:
    """Parse a 1-based inclusive measure range like '11-14' or '12' into (lo, hi)."""
    if not spec or not spec.strip():
        return None
    s = spec.strip()
    if "-" in s:
        a, b = s.split("-", 1)
        lo, hi = int(a.strip()), int(b.strip())
        if lo > hi:
            lo, hi = hi, lo
        return (lo, hi)
    n = int(s)
    return (n, n)


def transpose_score(
    source: Path | str | bytes,
    interval_spec: str | int,
    output_path: Path | str | None = None,
    *,
    target_parts: list[str] | None = None,
    measure_range: tuple[int, int] | str | None = None,
) -> bytes:
    """Transpose a MusicXML score (whole score or specific bar range) with orchestral exemptions."""
    root = parse_musicxml(source)
    theory = load_theory()
    iv = _interval_from_spec(interval_spec)
    targets = _resolve_part_ids(root, target_parts)
    m_range = parse_measure_range(measure_range) if isinstance(measure_range, str) else measure_range
    _check_scope(root, targets, m_range)

    for part in root.findall("./part"):
        pid = part.get("id", "")
        pname = _get_part_name(root, pid)
        if targets and pid not in targets:
            continue
        inst = theory.resolve_instrument(pname)
        _transpose_part_dom(part, iv, inst=inst, update_key_signature=True, measure_range=m_range)
        if targets is not None:
            _sanitize_musicxml40_xsd_quirks(part)

    out_bytes = serialize_musicxml(root, sanitize_xsd=(targets is None))
    if output_path is not None:
        Path(output_path).write_bytes(out_bytes)
    return out_bytes


ClefKind = Literal["treble", "alto", "tenor", "bass", "treble_8va", "treble_8vb"]

_CLEF_SPECS: dict[str, tuple[str, str, int | None]] = {
    "treble": ("G", "2", None),
    "alto": ("C", "3", None),
    "tenor": ("C", "4", None),
    "bass": ("F", "4", None),
    "treble_8va": ("G", "2", 1),
    "treble_8vb": ("G", "2", -1),
}


def convert_clef(
    source: Path | str | bytes,
    target_clef: ClefKind,
    output_path: Path | str | None = None,
    *,
    target_parts: list[str] | None = None,
    octave_shift: int = 0,
    measure_range: tuple[int, int] | str | None = None,
) -> tuple[bytes, dict]:
    """Convert clef (Treble/Alto/Tenor/Bass/8va/8vb) preserving exact sounding pitch (plus optional octave shift)."""
    key = target_clef.strip().lower()
    if key not in _CLEF_SPECS:
        raise ValueError(f"Unsupported clef '{target_clef}'. Choose from: {', '.join(_CLEF_SPECS)}")
    sign_txt, line_txt, oct_change = _CLEF_SPECS[key]

    root = parse_musicxml(source)
    theory = load_theory()
    targets = _resolve_part_ids(root, target_parts)
    m_range = parse_measure_range(measure_range) if isinstance(measure_range, str) else measure_range
    _check_scope(root, targets, m_range)

    converted_parts: list[str] = []
    shifted_notes = 0

    for part in root.findall("./part"):
        pid = part.get("id", "")
        pname = _get_part_name(root, pid)
        if targets and pid not in targets:
            continue
        inst = theory.resolve_instrument(pname)
        if inst and not inst.pitched:
            continue

        measures = part.findall("./measure")
        if not measures:
            continue

        indices = [i for i, m in enumerate(measures) if _measure_in_range(m, m_range)]
        if not indices or indices != list(range(indices[0], indices[-1] + 1)):
            raise ValueError(f"Missing or ambiguous measure range in {pname}")
        first, last = indices[0], indices[-1]
        original = {}
        for m in measures[:last + 1]:
            for c in m.findall("./attributes/clef"):
                original[c.get("number", "1")] = copy.deepcopy(c)
        staff_count = max([1] + [int(e.text or 1) for e in part.findall("./measure/attributes/staves")])
        if last + 1 < len(measures) and not original:
            raise ValueError(f"Cannot restore unknown initial clef in {pname}")
        for i in indices:
            for attr in measures[i].findall("./attributes"):
                for c in attr.findall("clef"):
                    attr.remove(c)

        def add_clefs(m, clefs):
            from symscore.editor import _initial_attributes, _opening_attributes

            attr = _opening_attributes(m)
            existing = {c.get("number", "1") for group in _initial_attributes(m) for c in group.findall("clef")}
            pos = next((i for i, child in enumerate(attr)
                        if child.tag in ("staff-details", "transpose", "for-part", "directive", "measure-style")), len(attr))
            for num, clef in clefs.items():
                if num not in existing:
                    attr.insert(pos, clef)
                    pos += 1

        targets_by_staff = {}
        for staff in range(1, staff_count + 1):
            clef = etree.Element("clef")
            if staff_count > 1:
                clef.set("number", str(staff))
            etree.SubElement(clef, "sign").text = sign_txt
            etree.SubElement(clef, "line").text = line_txt
            if oct_change is not None:
                etree.SubElement(clef, "clef-octave-change").text = str(oct_change)
            targets_by_staff[str(staff)] = clef
        add_clefs(measures[first], targets_by_staff)
        if last + 1 < len(measures):
            add_clefs(measures[last + 1], original)

        if octave_shift != 0:
            from music21 import interval as m21_interval

            iv = m21_interval.Interval(octave_shift * 12)
            shifted_notes += _transpose_part_dom(
                part, iv, inst=inst, update_key_signature=False, measure_range=m_range
            )

        converted_parts.append(pname)
        if targets is not None:
            _sanitize_musicxml40_xsd_quirks(part)

    out_bytes = serialize_musicxml(root, sanitize_xsd=(targets is None))
    if output_path is not None:
        Path(output_path).write_bytes(out_bytes)
    return out_bytes, {
        "target_clef": key,
        "octave_shift": octave_shift,
        "measure_range": f"{m_range[0]}-{m_range[1]}" if m_range else "all",
        "converted_parts": converted_parts,
        "shifted_notes": shifted_notes,
    }


def _reconcile_print_breaks(parts):
    """Preserve common breaks, not the union of every player's page turns."""
    if len(parts) < 2:
        return
    for measures in zip(*(part.findall("measure") for part in parts), strict=True):
        prints = [measure.findall("print") for measure in measures]
        for key in ("new-page", "new-system"):
            if all(any(node.get(key) == "yes" for node in nodes) for nodes in prints):
                continue
            for nodes in prints:
                for node in nodes:
                    if node.get(key) == "yes":
                        del node.attrib[key]
                        if key == "new-page":
                            for attr in ("page-number", "blank-page"):
                                node.attrib.pop(attr, None)
        for measure, nodes in zip(measures, prints):
            for node in nodes:
                if not node.attrib and not len(node) and not (node.text or "").strip():
                    measure.remove(node)


def _concert_part(part, inst):
    """Apply written-to-sounding intervals at their actual MusicXML boundaries."""
    from music21 import interval as intervals

    if inst and (inst.transpose_exempt or not inst.pitched):
        return False
    chrom, diat = (inst.transposition_semitones, inst.transposition_diatonic) if inst else (0, 0)
    # A later transpose element does not apply to an earlier instrument.
    # Without an initial transpose the initial interval is the instrument default.
    current = (chrom, diat)
    changed = False
    written_keys = {}
    cached = {}
    staff_count = 1
    for measure in part.findall("measure"):
        staff_count = int(measure.findtext("attributes/staves", str(staff_count)))
        tr = measure.findall("attributes/transpose")
        prior = current
        if tr:
            if any(node.find("double") is not None for node in tr):
                raise ValueError("Octave doubling must be resolved before concert conversion")
            if any(node.getparent().xpath("preceding-sibling::note") for node in tr):
                raise ValueError("A mid-measure instrument change requires separate conversion")
            numbered = {int(node.get("number")) for node in tr if node.get("number") is not None}
            if (numbered and not any(node.get("number") is None for node in tr)
                    and numbered != set(range(1, staff_count + 1))):
                raise ValueError("Independent staff transpositions require separate parts")
            changes = set()
            for node in tr:
                octaves = int(node.findtext("octave-change", "0"))
                semitones = Fraction(node.findtext("chromatic", "0")) + 12 * octaves
                if semitones.denominator != 1:
                    raise ValueError("Microtonal transposition requires manual review")
                diatonic = node.findtext("diatonic")
                # An omitted diatonic component leaves spelling to the full interval.
                # Treating just the octaves as diatonic makes a ninth a double-flat octave.
                steps = int(diatonic) + 7 * octaves if diatonic is not None else 0
                changes.add((int(semitones), steps))
            if len(changes) != 1:
                raise ValueError("Independent staff transpositions require separate parts")
            current = changes.pop()
            for node in tr:
                node.getparent().remove(node)
        keys = measure.findall("attributes/key")
        present = {k.get("number", "1") for k in keys}
        # Changing instruments can change the sounding key even when the
        # written key continues unchanged. Restore the last *written* key.
        if current != prior and (current[0]-prior[0]) % 12:
            attr = measure.find("attributes")
            pos = sum(child.tag in ("footnote", "level", "divisions", "key") for child in attr)
            for number, old in written_keys.items():
                if number not in present:
                    attr.insert(pos, copy.deepcopy(old))
                    pos += 1
        for node in keys:
            written_keys[node.get("number", "1")] = copy.deepcopy(node)
        chrom, diat = current
        if not chrom:
            continue
        if current not in cached:
            if diat:
                generic = intervals.GenericInterval(diat + (1 if diat > 0 else -1))
                cached[current] = intervals.intervalFromGenericAndChromatic(
                    generic, intervals.ChromaticInterval(chrom))
            else:
                cached[current] = intervals.Interval(chrom)
        _transpose_part_dom(part, cached[current], inst=inst, measures=(measure,))
        changed = True
    return changed


def merge_parts(
    part_sources: list[Path | str | bytes],
    output_path: Path | str | None = None,
    *,
    title: str | None = None,
    strip_cues: bool = True,
    orchestral_sort: bool = True,
    score_mode: Literal["written", "concert"] = "written",
    add_brackets: bool = True,
    part_names_override: list[str] | None = None,
) -> tuple[bytes, dict]:
    """Assemble individual MusicXML parts into an aligned orchestral Full Score."""
    if not part_sources:
        raise ValueError("merge_parts requires at least one input part")

    theory = load_theory()
    loaded: list[dict] = []

    for idx, src in enumerate(part_sources):
        doc = parse_musicxml(src)
        parts = doc.findall("./part")
        if not parts:
            raise ValueError(f"Input #{idx + 1} has no <part> elements")
        for p in parts:
            orig_pid = p.get("id", "P1")
            orig_name = _get_part_name(doc, orig_pid)
            if part_names_override and idx < len(part_names_override) and part_names_override[idx]:
                pname = part_names_override[idx]
            elif isinstance(src, (Path, str)) and not str(src).lstrip().startswith("<") and orig_name in ("P1", "MusicXML Part", "Part"):
                pname = Path(src).stem
            else:
                pname = orig_name
            inst = theory.resolve_instrument(pname)
            if inst is None and isinstance(src, (Path, str)) and not str(src).lstrip().startswith("<"):
                inst = theory.resolve_instrument(Path(src).stem)
            sp_orig = next((sp for sp in doc.findall("./part-list/score-part") if sp.get("id") == orig_pid), None)
            loaded.append(
                {
                    "doc": doc,
                    "orig_pid": p.get("id", ""),
                    "orig_name": orig_name,
                    "part": copy.deepcopy(p),
                    "score_part": copy.deepcopy(sp_orig) if sp_orig is not None else None,
                    "name": pname,
                    "inst": inst,
                    "input_index": idx,
                }
            )

    # Strict alignment checks before merging
    counts = [(item["name"], len(item["part"].findall("./measure"))) for item in loaded]
    unique_counts = {c for _, c in counts}
    if 0 in unique_counts:
        raise ScoreAlignmentError("Cannot merge an empty part")
    if len(unique_counts) > 1:
        detail = ", ".join(f"{name}={c}" for name, c in counts)
        raise ScoreAlignmentError(f"Cannot merge parts with mismatched measure counts: {detail}")

    # Compare the actual extent of the pickup, independent of XML divisions.
    def first_span(part):
        first = part.find("measure")
        try:
            span, _ = measure_extent(first, 1)
            time = first.find("attributes/time")
            if (time is not None and time.find("senza-misura") is None
                    and first.find('./note/rest[@measure="yes"]') is not None
                    and len(first.findall("note")) == 1):
                return read_meter(time)[1]
            return span
        except (ValueError, ZeroDivisionError) as exc:
            raise ScoreAlignmentError(f"Invalid first measure: {exc}") from exc

    if len({first_span(item["part"]) for item in loaded}) > 1:
        raise ScoreAlignmentError("First measure durations differ. Check pickups before merging.")

    ref_timeline = _extract_time_sig_timeline(loaded[0]["part"])
    for item in loaded[1:]:
        tl = _extract_time_sig_timeline(item["part"])
        if tl != ref_timeline:
            raise ScoreAlignmentError(
                f"Time signature timeline mismatch in '{item['name']}': {tl} != {ref_timeline}"
            )

    # Sort into standard symphony orchestra score order
    _reconcile_print_breaks([item["part"] for item in loaded])
    if orchestral_sort:
        loaded.sort(
            key=lambda x: (
                x["inst"].score_order if x["inst"] else 900,
                x["input_index"],
            )
        )

    new_root = etree.Element("score-partwise", version="4.0")
    if title:
        work = etree.SubElement(new_root, "work")
        etree.SubElement(work, "work-title").text = title
    else:
        first_work = loaded[0]["doc"].find("./work")
        if first_work is not None:
            new_root.append(copy.deepcopy(first_work))

    for tag in ("identification", "defaults"):
        el = loaded[0]["doc"].find(f"./{tag}")
        if el is not None:
            new_root.append(copy.deepcopy(el))
    # C15: Never inherit stale un-remapped `gm-cue-clefs` from loaded[0]; rebuild cleanly across all inputs below!
    _write_cue_clef_registry(new_root, [])

    part_list = etree.SubElement(new_root, "part-list")
    total_cues_stripped = 0
    concert_transposed_parts: list[str] = []
    merged_cue_records: list[dict] = []
    global_used_ids: set[str] = {el.get("id") for el in new_root.iter() if isinstance(el.tag, str) and el.get("id")}

    # Group parts by orchestral family for proper bracket rendering
    bracket_families = {"woodwind", "brass", "strings"}
    active_group_family: str | None = None
    group_num = 1

    for idx, item in enumerate(loaded):
        new_pid = f"P{idx + 1}"
        inst: InstrumentSpec | None = item["inst"]
        fam = inst.family if (inst and inst.family in bracket_families) else None

        # Close previous bracket group if family changed
        if add_brackets and active_group_family is not None and fam != active_group_family:
            etree.SubElement(part_list, "part-group", type="stop", number=str(group_num))
            group_num += 1
            active_group_family = None

        # Open new bracket group when >= 2 consecutive parts share an orchestral family
        if add_brackets and fam is not None and active_group_family is None:
            next_fam = (
                loaded[idx + 1]["inst"].family
                if idx + 1 < len(loaded) and loaded[idx + 1]["inst"]
                else None
            )
            if next_fam == fam:
                pg = etree.SubElement(part_list, "part-group", type="start", number=str(group_num))
                etree.SubElement(pg, "group-symbol").text = "bracket"
                etree.SubElement(pg, "group-barline").text = "yes"
                active_group_family = fam

        sp = item["score_part"]
        if sp is None:
            sp = etree.Element("score-part", id=new_pid)
            etree.SubElement(sp, "part-name").text = item["name"]
        else:
            sp.set("id", new_pid)
            pn = sp.find("part-name")
            if pn is None:
                pn = etree.SubElement(sp, "part-name")
            pn.text = item["name"]
        part_list.append(sp)

        part_el: etree._Element = item["part"]
        part_el.set("id", new_pid)
        # Local instrument IDs in standalone parts frequently start at P1-I1.
        id_map = {node.get("id"): f"{new_pid}-I{n}" for n, node in enumerate(sp.findall("score-instrument"), 1)}
        for node in [*sp.findall("score-instrument"), *sp.findall("midi-instrument"), *sp.findall("midi-device"),
                     *part_el.findall(".//instrument"), *part_el.findall(".//midi-instrument"),
                     *part_el.findall(".//instrument-change"), *part_el.findall(".//play")]:
            old_id = node.get("id")
            if old_id and old_id in id_map:
                node.set("id", id_map[old_id])
        _clear_multimeasure_rest_hints(part_el)

        if strip_cues:
            total_cues_stripped += _strip_cue_notes(
                part_el,
                registry_root=item["doc"],
                orig_part_id=item.get("orig_pid"),
                part_name=item.get("orig_name") or item["name"],
            )
            # X02: Also deduplicate restored native <clef id="..."> attributes across merged parts!
            _dedup_part_cue_clef_ids(part_el, global_used_ids, new_pid)
        else:
            # X02: Deduplicate colliding cue/restore <clef id="..."> across merged parts (e.g., split Divisi)!
            _dedup_part_cue_clef_ids(part_el, global_used_ids, new_pid)
            # C15: Aggregate & remap `gm-cue-clefs` from every input document onto `new_pid` / `item["name"]`!
            src_recs = _read_cue_clef_registry(item["doc"])
            if src_recs and part_el.find(".//note/cue") is not None:
                matched_recs = _select_registry_records_for_part(
                    src_recs,
                    item["doc"],
                    item.get("orig_pid") or "",
                    item.get("orig_name") or item["name"],
                )
                for r in matched_recs:
                    merged_cue_records.append({**copy.deepcopy(r), "p": new_pid, "pn": item["name"].strip().lower()})

        # Handle C-score (concert pitch) conversion for transposing instruments
        if score_mode == "concert" and _concert_part(part_el, inst):
            concert_transposed_parts.append(item["name"])

        new_root.append(part_el)

    if add_brackets and active_group_family is not None:
        etree.SubElement(part_list, "part-group", type="stop", number=str(group_num))

    if not strip_cues and merged_cue_records:
        _write_cue_clef_registry(new_root, merged_cue_records)

    out_bytes = serialize_musicxml(new_root)
    if output_path is not None:
        Path(output_path).write_bytes(out_bytes)

    meta = {
        "part_count": len(loaded),
        "measure_count": counts[0][1],
        "ordered_parts": [x["name"] for x in loaded],
        "cues_stripped": total_cues_stripped,
        "score_mode": score_mode,
        "concert_transposed_parts": concert_transposed_parts,
    }
    return out_bytes, meta


def _scale_measure_durations(measure: etree._Element, factor: int | Fraction) -> None:
    fac = Fraction(factor)
    if fac == 1:
        return
    for node in measure.xpath(
        "note/duration|backup/duration|forward/duration|direction/offset|harmony/offset|"
        "sound/offset|direction/sound/offset|listening/offset|direction/listening/offset|figured-bass/duration"
    ):
        val_f = _parse_num_frac(_elem_text(node))
        if val_f is not None:
            _set_clean_text(node, _format_num_frac(val_f * fac))
    # GM7_03/GM8_02/GM9_08/GM9_09: Scale all divisions-based note attrs (attack, release, make-time, bend/release/@offset,
    # slur/tied @bezier-offset/@bezier-offset2) and existing sound/barline @divisions!
    for note_el in measure.findall("./note"):
        _scale_note_div_attrs(note_el, fac)
    for jump_el in (*measure.findall("./sound"), *measure.findall("./direction/sound"), *measure.findall("./barline")):
        _scale_jump_divisions_attr(jump_el, fac)


def _canonical_measure_signature(measure: etree._Element, divisions: int | Fraction) -> list[tuple]:
    """Build a canonical onset+pitch+rhythm fingerprint of playable events for unison vs divisi detection."""
    sig: list[tuple] = []
    cursor = Fraction(0)
    last_onset = Fraction(0)
    for ch in measure:
        if ch.tag == "forward":
            df = _parse_num_frac(_elem_text(ch.find("duration")))
            if df is not None and divisions > 0:
                cursor += df / divisions
            continue
        if ch.tag == "backup":
            df = _parse_num_frac(_elem_text(ch.find("duration")))
            if df is not None and divisions > 0:
                cursor -= df / divisions
            continue
        if ch.tag != "note":
            continue
        n = ch
        is_rest = n.find("rest") is not None
        is_chord = n.find("chord") is not None
        is_grace = n.find("grace") is not None
        df = _parse_num_frac(_elem_text(n.find("duration")))
        dur_q = (df / divisions) if (not is_grace and df is not None and divisions > 0) else Fraction(0)
        onset = last_onset if is_chord else cursor
        if not is_chord and not is_grace:
            last_onset = onset
            cursor += dur_q
        if n.find("cue") is not None:
            continue
        ntype = _elem_text(n.find("type"))
        dots = len(n.findall("dot"))
        ties = tuple(sorted(t.get("type", "") for t in n.findall("tie")))
        if is_rest:
            pitch_key: tuple = ("rest",)
        elif n.find("pitch") is not None:
            p = n.find("pitch")
            step = _elem_text(p.find("step")).upper()
            alter = _parse_num_frac(_elem_text(p.find("alter"))) or Fraction(0)
            octave = _elem_text(p.find("octave"))
            pitch_key = ("pitch", step, alter, octave)
        elif n.find("unpitched") is not None:
            up = n.find("unpitched")
            pitch_key = ("unpitched", _elem_text(up.find("display-step")), _elem_text(up.find("display-octave")))
        else:
            pitch_key = ("other",)
        tm = n.find("time-modification")
        tm_key = (
            _elem_text(tm.find("actual-notes")),
            _elem_text(tm.find("normal-notes")),
        ) if tm is not None else ()
        # GM9_07: Include normalized <bend>/<release> markings so bend differences are never discarded as unison!
        bends: list[tuple] = []
        for b_el in n.findall("./notations/technical/bend"):
            b_alt = _parse_num_frac(_elem_text(b_el.find("bend-alter")))
            pre_b = b_el.find("pre-bend") is not None
            rel = b_el.find("release")
            rel_present = rel is not None
            rel_off_q = None
            if rel is not None and rel.get("offset") is not None:
                rv = _parse_num_frac(rel.get("offset"))
                if rv is not None and divisions > 0:
                    rel_off_q = rv / divisions
            with_bar = _elem_text(b_el.find("with-bar"))
            bends.append((b_alt, pre_b, rel_present, rel_off_q, with_bar, (b_el.get("shape") or "").strip()))
        sig.append((onset, is_chord, is_grace, pitch_key, dur_q, ntype, dots, tm_key, ties, tuple(bends)))
    return sig


def _set_note_voice_and_stem(note: etree._Element, voice_num: str, stem_dir: str | None) -> None:
    v_el = note.find("voice")
    if v_el is None:
        v_el = etree.Element("voice")
        pos = next(
            (i for i, ch in enumerate(note) if ch.tag in (
                "type", "dot", "accidental", "time-modification", "stem",
                "notehead", "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen",
            )),
            len(note),
        )
        note.insert(pos, v_el)
    _set_clean_text(v_el, voice_num)

    if stem_dir and note.find("rest") is None:
        s_el = note.find("stem")
        if s_el is None:
            s_el = etree.Element("stem")
            pos = next(
                (i for i, ch in enumerate(note) if ch.tag in (
                    "notehead", "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen",
                )),
                len(note),
            )
            note.insert(pos, s_el)
        _set_clean_text(s_el, stem_dir)


def _prepend_italic_direction(measure: etree._Element, text: str) -> None:
    if not text.strip():
        return
    insert_pos = 0
    for ch in measure:
        if ch.tag not in ("print", "attributes") and not (ch.tag == "barline" and ch.get("location") == "left"):
            break
        insert_pos += 1
    d = etree.Element("direction", placement="above")
    w = etree.SubElement(etree.SubElement(d, "direction-type"), "words")
    w.set("font-style", "italic")
    w.text = text.strip()
    measure.insert(insert_pos, d)


def condense_divisi_parts(
    source_a: Path | str | bytes,
    source_b: Path | str | bytes,
    output_path: Path | str | None = None,
    *,
    combined_name: str | None = None,
    unison_label: str = "a 2",
    divisi_label: str = "div.",
) -> tuple[bytes, dict]:
    """Condense two single-staff orchestral player parts (e.g., Flute 1 + Flute 2) onto one shared staff:
    - Identical unison measures collapse into a single voice marked `a 2` on transition
    - Divergent measures combine into Voice 1 (stems up) + `<backup>` + Voice 2 (stems down) marked `div.`
    - Both-rest measures collapse cleanly into a single whole-measure rest without redundant labels
    Round-trips cleanly back into 2 parts via `split_score(..., split_divisi_voices=True)`.
    """
    doc_a = parse_musicxml(source_a)
    doc_b = parse_musicxml(source_b)
    parts_a = doc_a.findall("./part")
    parts_b = doc_b.findall("./part")
    if len(parts_a) != 1 or len(parts_b) != 1:
        raise ValueError(f"condense_divisi_parts requires single-part inputs (got {len(parts_a)} and {len(parts_b)} parts)")

    part_a = copy.deepcopy(parts_a[0])
    part_b = copy.deepcopy(parts_b[0])
    _clear_multimeasure_rest_hints(part_a)
    _clear_multimeasure_rest_hints(part_b)

    for label, part in (("source_a", part_a), ("source_b", part_b)):
        if any(int(s.text or "1") > 1 for s in part.findall("./measure/attributes/staves")):
            raise ValueError(f"Cannot condense multi-staff part ({label})")
        voices_used = {
            (n.findtext("voice") or "1").strip()
            for n in part.findall(".//note")
            if n.find("cue") is None
        }
        if len(voices_used) > 1:
            raise ValueError(f"Part '{label}' already contains multiple voices; split first before condensing")

    measures_a = part_a.findall("./measure")
    measures_b = part_b.findall("./measure")
    if not measures_a or len(measures_a) != len(measures_b):
        raise ScoreAlignmentError(
            f"Cannot condense parts with mismatched measure counts: {len(measures_a)} != {len(measures_b)}"
        )

    tl_a = _extract_time_sig_timeline(part_a)
    tl_b = _extract_time_sig_timeline(part_b)
    if tl_a != tl_b:
        raise ScoreAlignmentError(f"Time signature timeline mismatch: {tl_a} != {tl_b}")

    def _transpose_timeline(part: etree._Element) -> list[tuple[int, tuple[str, str, str, str, bool, str]]]:
        out: list[tuple[int, tuple[str, str, str, str, bool, str]]] = []
        for bi, m in enumerate(part.findall("./measure"), 1):
            seen_timed = False
            for child in m:
                if child.tag in ("note", "backup", "forward"):
                    seen_timed = True
                elif child.tag == "attributes":
                    trs = child.findall("transpose")
                    if trs and seen_timed:
                        raise ScoreAlignmentError(f"Mid-measure <transpose> change in bar {bi} is not supported")
                    for tr in trs:
                        dbl = tr.find("double")
                        out.append((
                            bi,
                            (
                                (tr.get("number") or "").strip(),
                                (tr.findtext("diatonic") or "0").strip(),
                                (tr.findtext("chromatic") or "0").strip(),
                                (tr.findtext("octave-change") or "0").strip(),
                                dbl is not None,
                                (dbl.get("above") or "").strip().lower() if dbl is not None else "",
                            ),
                        ))
        return out

    if _transpose_timeline(part_a) != _transpose_timeline(part_b):
        raise ScoreAlignmentError("Cannot condense parts with mismatched <transpose> attributes")

    name_a = _get_part_name(doc_a, part_a.get("id", "P1"))
    name_b = _get_part_name(doc_b, part_b.get("id", "P1"))
    out_name = (combined_name or f"{name_a} / {name_b}").strip()

    new_root = etree.Element("score-partwise", version="4.0")
    for header_tag in ("work", "movement-number", "movement-title", "identification", "defaults"):
        el = doc_a.find(f"./{header_tag}")
        if el is not None:
            new_root.append(copy.deepcopy(el))

    part_list = etree.SubElement(new_root, "part-list")
    sp_orig = next(
        (sp for sp in doc_a.findall("./part-list/score-part") if sp.get("id") == part_a.get("id", "P1")),
        None,
    )
    valid_inst_ids: set[str] = set()
    if sp_orig is not None:
        sp_copy = copy.deepcopy(sp_orig)
        sp_copy.set("id", "P1")
        pn = sp_copy.find("part-name")
        if pn is None:
            pn = etree.SubElement(sp_copy, "part-name")
        pn.text = out_name
        valid_inst_ids = {si.get("id", "") for si in sp_copy.findall("score-instrument") if si.get("id")}
        part_list.append(sp_copy)
    else:
        sp_new = etree.SubElement(part_list, "score-part", id="P1")
        etree.SubElement(sp_new, "part-name").text = out_name

    out_part = etree.SubElement(new_root, "part", id="P1")

    div_a: Fraction = Fraction(1)
    div_b: Fraction = Fraction(1)
    prev_out_div: Fraction | None = None
    state: Literal["init", "unison", "divisi"] = "init"
    unison_measures: list[int] = []
    divisi_measures: list[int] = []
    rest_measures: list[int] = []

    for bar_idx, (ma_raw, mb_raw) in enumerate(zip(measures_a, measures_b, strict=True), 1):
        # Reject mid-measure <divisions> changes so duration scaling stays exact
        for lbl, mraw in (("source_a", ma_raw), ("source_b", mb_raw)):
            divs_in_bar = mraw.findall("./attributes/divisions")
            if len(divs_in_bar) > 1:
                raise ValueError(f"Mid-measure <divisions> change in {lbl} bar {bar_idx} is not supported")
            seen_event = False
            for child in mraw:
                if child.tag in ("note", "backup", "forward"):
                    seen_event = True
                elif child.tag == "attributes" and child.find("divisions") is not None and seen_event:
                    raise ValueError(f"Mid-measure <divisions> change in {lbl} bar {bar_idx} is not supported")

        # GM6_02: Preserve exact rational/decimal <divisions> (e.g. 1.5) via exact Fraction LCM & scaling!
        da_f = _parse_num_frac(_elem_text(ma_raw.find("./attributes/divisions")))
        if da_f is not None and da_f > 0:
            div_a = da_f
        db_f = _parse_num_frac(_elem_text(mb_raw.find("./attributes/divisions")))
        if db_f is not None and db_f > 0:
            div_b = db_f

        out_div = Fraction(
            math.lcm(div_a.numerator, div_b.numerator),
            math.gcd(div_a.denominator, div_b.denominator),
        )
        ma = copy.deepcopy(ma_raw)
        mb = copy.deepcopy(mb_raw)
        _scale_measure_durations(ma, out_div / div_a)
        _scale_measure_durations(mb, out_div / div_b)

        # Enforce matching pickup/anacrusis extent on bar 1
        if bar_idx == 1:
            ext_a, _ = measure_extent(ma)
            ext_b, _ = measure_extent(mb)
            if ext_a != ext_b:
                raise ScoreAlignmentError(
                    f"Bar 1 pickup/duration extent mismatch: {ext_a / out_div}q != {ext_b / out_div}q"
                )

        # Remove all source <divisions> first, then emit one normalized opening <divisions> before timed events if changed
        for attr_el in list(ma.findall("./attributes")):
            for d_el in list(attr_el.findall("divisions")):
                attr_el.remove(d_el)
            if len(attr_el) == 0:
                ma.remove(attr_el)
        if prev_out_div != out_div:
            from symscore.editor import _insert_divisions_ordered

            first_timed = next((i for i, ch in enumerate(ma) if ch.tag in ("note", "backup", "forward")), len(ma))
            opening_attr = next((ch for ch in list(ma)[:first_timed] if ch.tag == "attributes"), None)
            if opening_attr is None:
                opening_attr = etree.Element("attributes")
                ma.insert(0, opening_attr)
            d_el = etree.Element("divisions")
            d_el.text = _format_num_frac(out_div)
            _insert_divisions_ordered(opening_attr, d_el)
            prev_out_div = out_div

        def _player_dir_sig(m_el: etree._Element) -> list[tuple[Fraction, bytes]]:
            items: list[tuple[Fraction, bytes]] = []
            cur = Fraction(0)
            for ch in m_el:
                if ch.tag == "forward":
                    df = _parse_num_frac(_elem_text(ch.find("duration")))
                    if df is not None and out_div > 0:
                        cur += df / out_div
                elif ch.tag == "backup":
                    df = _parse_num_frac(_elem_text(ch.find("duration")))
                    if df is not None and out_div > 0:
                        cur -= df / out_div
                elif ch.tag == "note":
                    if ch.find("chord") is None and ch.find("grace") is None:
                        df = _parse_num_frac(_elem_text(ch.find("duration")))
                        if df is not None and out_div > 0:
                            cur += df / out_div
                elif ch.tag == "direction" and not _is_global_direction(ch):
                    off_f = _parse_num_frac(_elem_text(ch.find("offset")))
                    off_q = (off_f / out_div) if (off_f is not None and out_div > 0) else Fraction(0)
                    dts = tuple(
                        etree.tostring(dt, method="c14n")
                        for dt in ch.findall("./direction-type")
                    )
                    if dts:
                        items.append((cur + off_q, b"|".join(dts)))
            return items

        both_rest = _measure_is_whole_rest_only(ma) and _measure_is_whole_rest_only(mb)
        if both_rest and _player_dir_sig(ma) == _player_dir_sig(mb):
            rest_measures.append(bar_idx)
            for n in ma.findall("./note"):
                if n.find("cue") is not None:
                    continue
                _set_note_voice_and_stem(n, "1", None)
            out_part.append(ma)
            continue

        sig_a = _canonical_measure_signature(ma, out_div)
        sig_b = _canonical_measure_signature(mb, out_div)
        if sig_a == sig_b and _player_dir_sig(ma) == _player_dir_sig(mb):
            unison_measures.append(bar_idx)
            for n in ma.findall("./note"):
                if n.find("cue") is not None:
                    continue
                _set_note_voice_and_stem(n, "1", None)
            if state != "unison":
                _prepend_italic_direction(ma, unison_label)
                state = "unison"
            out_part.append(ma)
        else:
            divisi_measures.append(bar_idx)
            trailing_barlines: list[etree._Element] = []
            for ch in list(ma):
                if ch.tag == "barline" and ch.get("location", "right") == "right":
                    trailing_barlines.append(ch)
                    ma.remove(ch)
            for n in ma.findall("./note"):
                if n.find("cue") is not None:
                    continue
                _set_note_voice_and_stem(n, "1", "up")

            _, v1_cursor = measure_extent(ma)
            if v1_cursor > 0:
                bkp = etree.SubElement(ma, "backup")
                etree.SubElement(bkp, "duration").text = _format_num_frac(Fraction(v1_cursor))

            for ch in list(mb):
                if ch.tag in ("attributes", "print", "barline"):
                    continue
                if ch.tag == "direction" and _is_global_direction(ch):
                    continue
                cloned_ch = copy.deepcopy(ch)
                if cloned_ch.tag == "note":
                    if cloned_ch.find("cue") is None:
                        _set_note_voice_and_stem(cloned_ch, "2", "down")
                    for inst_el in list(cloned_ch.findall("instrument")):
                        if inst_el.get("id", "") not in valid_inst_ids:
                            cloned_ch.remove(inst_el)
                elif cloned_ch.tag == "forward":
                    fv = cloned_ch.find("voice")
                    if fv is None:
                        fv = etree.Element("voice")
                        # GM9_06: MusicXML 4.0 <forward> order is duration, footnote?, level?, voice?, staff?
                        st_el = cloned_ch.find("staff")
                        if st_el is not None:
                            st_el.addprevious(fv)
                        else:
                            cloned_ch.append(fv)
                    _set_clean_text(fv, "2")
                elif cloned_ch.tag == "direction":
                    dv = cloned_ch.find("voice")
                    if dv is None:
                        dv = etree.Element("voice")
                        ins = next(
                            (i for i, sub in enumerate(cloned_ch) if sub.tag in ("staff", "sound", "listening")),
                            len(cloned_ch),
                        )
                        cloned_ch.insert(ins, dv)
                    _set_clean_text(dv, "2")
                ma.append(cloned_ch)

            for bl in trailing_barlines:
                ma.append(bl)

            if state != "divisi":
                _prepend_italic_direction(ma, divisi_label)
                state = "divisi"
            out_part.append(ma)

    out_bytes = serialize_musicxml(new_root)
    if output_path is not None:
        Path(output_path).write_bytes(out_bytes)

    meta = {
        "combined_name": out_name,
        "source_parts": [name_a, name_b],
        "total_measures": len(measures_a),
        "unison_measures": unison_measures,
        "divisi_measures": divisi_measures,
        "rest_measures": rest_measures,
    }
    return out_bytes, meta


def normalize_markings(
    source: Path | str | bytes,
    output_path: Path | str | None = None,
    *,
    mode: Literal["annotate_zh", "canonical"] = "annotate_zh",
) -> tuple[bytes, list[dict[str, str]]]:
    """Normalize or annotate DE/FR/IT/RU orchestral markings using the knowledge base."""
    root = parse_musicxml(source)
    theory = load_theory()
    changes: list[dict[str, str]] = []

    for part in root.findall("./part"):
        pname = _get_part_name(root, part.get("id", ""))
        for measure in part.findall("./measure"):
            mnum = measure.get("number", "")
            for words in measure.findall(".//direction-type/words"):
                raw = (words.text or "").strip()
                if not raw:
                    continue
                spec = theory.normalize_marking(raw)
                if spec is None:
                    continue
                if mode == "annotate_zh":
                    if spec.zh not in raw:
                        new_txt = f"{raw} ({spec.zh})"
                        words.text = new_txt
                        changes.append(
                            {
                                "part": pname,
                                "measure": mnum,
                                "before": raw,
                                "after": new_txt,
                                "semantic_id": spec.semantic_id,
                            }
                        )
                elif mode == "canonical" and raw != spec.canonical:
                    words.text = spec.canonical
                    changes.append(
                        {
                            "part": pname,
                            "measure": mnum,
                            "before": raw,
                            "after": spec.canonical,
                            "semantic_id": spec.semantic_id,
                        }
                    )

    out_bytes = serialize_musicxml(root)
    if output_path is not None:
        Path(output_path).write_bytes(out_bytes)
    return out_bytes, changes


def inspect_score(source: Path | str | bytes) -> dict:
    """Return concise summary + validation report for a MusicXML score."""
    report = validate_musicxml(source)
    return report.to_dict()
