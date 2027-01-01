"""v0.9.2 Berlin-Philharmonic Deep Librarian & Stage Publishing Engine.

Implements three mission-critical orchestral library workflows (MusicXML 4.0 XSD-compliant):
  1. String Divisi Split / Condense & Smart Auto-Ledger Clef Optimizer:
     - `split_string_divisi` / `condense_string_divisi`: Clean outside/inside desk part extraction
       (`div. 1` / `div. 2`, `div.` / `unis.` labels, chord & dual-voice decomposition, IDREF-safe
       `<score-instrument>` / `<midi-device>` / `<midi-instrument>` / `<instrument>` remapping,
       and `lcm` divisions reconciliation).
     - `convert_part_clef`: Mid-piece or auto-ledger clef switching (Treble / Alto / Tenor / Bass)
       eliminating excessive ledger lines for Viola, Cello, Bassoon, and Trombone without altering pitch
       or dropping `clef-octave-change` (e.g. Contrabass `F/4/-1`).
  2. Industrial Rehearsal Mark Engine & Full-Orchestra Consistency Auditor:
     - `renumber_rehearsal_marks`: Re-letter (`A..H, J..Z` skipping `I` per Elaine Gould),
       boxed measure-number rehearsal marks (`[17]`, `[33]`), or sequential numbers synced across all parts
       while hoisting sibling `<sound>` tags so MusicXML 4.0 XSD is strictly preserved.
     - `audit_score_consistency` & `sync_structural_marks`: Full-orchestra structural verification
       (measure count, additive & simple time signatures, rehearsal marks, repeats/endings, fermatas,
       tempo texts/sounds, and per-bar beat integrity) + bidirectional master-to-parts sync.
  3. Stage-Ready Desk Distribution PDF Kit (`build_stage_desk_kit_zip`):
     - Concert-hall seating presets (`romantic_16_14_12_10_8`, `classical_12_10_8_8_6`, `chamber_single`),
       CJK-capable Urtext cover + paginated desk roster TOC + full Rehearsal Index PDF, and desk-stamped
       part PDFs (`Violin I · Desk 1 / 8 (Concertmaster)` ...) packaged into a print-ready ZIP.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import re
import zipfile
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Callable, Literal

import fitz
from lxml import etree

from symscore.ops import _clear_multimeasure_rest_hints, _get_part_name, serialize_musicxml
from symscore.orchestra_librarian import _ATTR_ORDER, _NOTATIONS_ORDER, _insert_ordered
from symscore.orchestra_v090 import CONCERT_PAPER_PRESETS, _find_part, _find_score_part
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml, read_meter

# ---------------------------------------------------------------------------
# Shared MusicXML 4.0 XSD Pitch, Note, Direction & Clef Helpers
# ---------------------------------------------------------------------------

_STEP_TO_SEMITONE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_AFTER_VOICE_TAGS = frozenset(
    ("type", "dot", "accidental", "time-modification", "stem", "notehead", "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen")
)
_AFTER_STEM_TAGS = frozenset(("notehead", "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen"))
_AFTER_NOTATIONS_TAGS = frozenset(("lyric", "play", "listen"))

CLEF_SPECS: dict[str, tuple[str, str, int]] = {
    "treble": ("G", "2", 0),
    "alto": ("C", "3", 0),
    "tenor": ("C", "4", 0),
    "bass": ("F", "4", 0),
    "treble_8vb": ("G", "2", -1),
    "bass_8vb": ("F", "4", -1),
}

DESK_ROSTER_PRESETS: dict[str, dict] = {
    "romantic_16_14_12_10_8": {
        "code": "romantic_16_14_12_10_8",
        "label_zh": "大型交响编制 16-14-12-10-8（马勒/理查·施特劳斯）",
        "label_en": "Full Romantic 16-14-12-10-8 (Mahler / Strauss)",
        "string_desks": {"violin_1": 8, "violin_2": 7, "viola": 6, "cello": 5, "bass": 4},
    },
    "classical_12_10_8_8_6": {
        "code": "classical_12_10_8_8_6",
        "label_zh": "古典/常规乐团 12-10-8-8-6（贝多芬/勃拉姆斯）",
        "label_en": "Standard Symphony 12-10-8-8-6 (Beethoven / Brahms)",
        "string_desks": {"violin_1": 6, "violin_2": 5, "viola": 4, "cello": 4, "bass": 3},
    },
    "chamber_single": {
        "code": "chamber_single",
        "label_zh": "室内乐/单谱台（每声部 1 份）",
        "label_en": "Chamber / Single Desk (1 copy per part)",
        "string_desks": {"violin_1": 1, "violin_2": 1, "viola": 1, "cello": 1, "bass": 1},
    },
}


def _note_midi(note_el: etree._Element) -> int | None:
    p = note_el.find("pitch")
    if p is None:
        return None
    step = (p.findtext("step") or "").strip().upper()
    if step not in _STEP_TO_SEMITONE:
        return None
    try:
        octave = int((p.findtext("octave") or "4").strip())
    except ValueError:
        return None
    alter_txt = (p.findtext("alter") or "0").strip()
    try:
        alter = int(round(float(alter_txt)))
    except ValueError:
        alter = 0
    return (octave + 1) * 12 + _STEP_TO_SEMITONE[step] + alter


def _make_words_direction(text: str, *, italic: bool = True, placement: str = "above") -> etree._Element:
    d = etree.Element("direction", placement=placement)
    dt = etree.SubElement(d, "direction-type")
    w = etree.SubElement(dt, "words")
    if italic:
        w.set("font-style", "italic")
    w.text = text
    return d


def _make_rehearsal_direction(label: str, *, enclosure: str = "square") -> etree._Element:
    d = etree.Element("direction", placement="above")
    dt = etree.SubElement(d, "direction-type")
    reh = etree.SubElement(dt, "rehearsal", enclosure=enclosure)
    reh.set("font-weight", "bold")
    reh.text = label
    return d


def _insert_direction_after_header(measure: etree._Element, direction_el: etree._Element) -> None:
    """Insert a `<direction>` cleanly after leading `<print>`/`<attributes>`/`<barline location='left'>`."""
    idx = 0
    for i, ch in enumerate(list(measure)):
        if ch.tag in ("print", "attributes") or (ch.tag == "barline" and ch.get("location") == "left"):
            idx = i + 1
        else:
            break
    measure.insert(idx, direction_el)


def _strip_rehearsal_directions(measure: etree._Element) -> bool:
    """Remove all `<rehearsal>` marks cleanly; hoist surviving `<sound>`/`<listening>` with XSD-legal `sound='yes'` offset before pruning empty `<direction>` (D01/B14c)."""
    changed = False
    for d in list(measure.findall("./direction")):
        removed_any = False
        for dt in list(d.findall("./direction-type")):
            for reh in list(dt.findall("./rehearsal")):
                dt.remove(reh)
                removed_any = True
                changed = True
            if not any(isinstance(c.tag, str) for c in dt):
                d.remove(dt)
        if removed_any and len(d.findall("./direction-type")) == 0:
            d_idx = list(measure).index(d)
            dir_off = d.find("./offset")
            keep_off = (
                dir_off is not None
                and (dir_off.text or "").strip() != ""
                and (dir_off.get("sound") or "").strip().lower() == "yes"
            )
            hoisted: list[etree._Element] = []
            for snd in list(d.findall("./sound")):
                d.remove(snd)
                if keep_off and snd.find("./offset") is None:
                    off_cp = etree.Element("offset")
                    off_cp.text = (dir_off.text or "").strip()
                    snd.append(off_cp)
                hoisted.append(snd)
            for lst in list(d.findall("./listening")):
                d.remove(lst)
                if keep_off and lst.find("./offset") is None:
                    off_cp = etree.Element("offset")
                    off_cp.text = (dir_off.text or "").strip()
                    lst.append(off_cp)
                hoisted.append(lst)
            for offset_i, item in enumerate(hoisted):
                measure.insert(d_idx + offset_i, item)
            measure.remove(d)
    return changed


def _add_fermata_ordered(note_el: etree._Element) -> None:
    """Insert `<fermata type='upright'/>` inside XSD-ordered `<notations>` before `<lyric>`/`<play>`/`<listen>` (D02)."""
    notations = note_el.find("notations")
    if notations is None:
        notations = etree.Element("notations")
        inserted = False
        for i, ch in enumerate(list(note_el)):
            if ch.tag in _AFTER_NOTATIONS_TAGS:
                note_el.insert(i, notations)
                inserted = True
                break
        if not inserted:
            note_el.append(notations)
    ferm = etree.Element("fermata", type="upright")
    _insert_ordered(notations, ferm, _NOTATIONS_ORDER)


def _ensure_single_staff_part(part: etree._Element, part_id: str, op_name: str) -> None:
    for st_el in part.findall(".//attributes/staves"):
        try:
            if int((st_el.text or "1").strip()) > 1:
                raise ValueError(
                    f"Part {part_id!r} is a multi-staff part (e.g. Piano/Harp); {op_name} applies to single-staff parts"
                )
        except ValueError as exc:
            if "multi-staff" in str(exc):
                raise


def _measure_div_duration(measure: etree._Element, cur_div: int) -> int:
    d = measure.findtext("./attributes/divisions")
    if d:
        try:
            v = int(float(d.strip()))
            if v > 0:
                return v
        except ValueError:
            pass
    return cur_div


def _measure_time_label(measure: etree._Element, cur_label: str) -> str:
    t = measure.find("./attributes/time")
    if t is None:
        return cur_label
    if t.find("senza-misura") is not None:
        return "senza-misura"
    try:
        lbl, _ = read_meter(t)
        return lbl
    except ValueError:
        return cur_label


def _measure_clef_tuple(measure: etree._Element, cur_clef: tuple[str, str, int]) -> tuple[str, str, int]:
    c = measure.find("./attributes/clef")
    if c is not None:
        sign = (c.findtext("sign") or "G").strip().upper()
        line = (c.findtext("line") or ("2" if sign == "G" else ("4" if sign == "F" else "3"))).strip()
        oct_txt = (c.findtext("clef-octave-change") or "0").strip()
        try:
            oct_ch = int(oct_txt)
        except ValueError:
            oct_ch = 0
        return (sign, line, oct_ch)
    return cur_clef


def _extract_measure_events_by_voice(measure: etree._Element) -> dict[str, list[list[etree._Element]]]:
    """Group notes into simultaneous chord clusters per voice, keeping grace/non-grace boundaries intact (D03)."""
    by_voice: dict[str, list[list[etree._Element]]] = {}
    for ch in measure:
        if ch.tag != "note":
            continue
        voice = (ch.findtext("voice") or "1").strip()
        is_chord = ch.find("chord") is not None
        is_grace = ch.find("grace") is not None
        clusters = by_voice.setdefault(voice, [])
        if is_chord and clusters and (clusters[-1][0].find("grace") is not None) == is_grace:
            clusters[-1].append(ch)
        else:
            clusters.append([ch])
    return by_voice


def _set_voice_and_stem_xsd(
    note_el: etree._Element,
    *,
    voice: str = "1",
    stem: str | None = None,
    strip_chord: bool = True,
) -> etree._Element:
    """Clone `<note>` with strictly XSD-ordered `<voice>` and `<stem>` (never putting `<stem>` on `<rest/>`) (D03/D06)."""
    c = copy.deepcopy(note_el)
    if strip_chord:
        ch_el = c.find("chord")
        if ch_el is not None:
            c.remove(ch_el)
    v_el = c.find("voice")
    if v_el is None:
        v_el = etree.Element("voice")
        inserted = False
        for i, child in enumerate(list(c)):
            if child.tag in _AFTER_VOICE_TAGS:
                c.insert(i, v_el)
                inserted = True
                break
        if not inserted:
            c.append(v_el)
    v_el.text = voice

    if stem in ("up", "down") and c.find("rest") is None:
        st_el = c.find("stem")
        if st_el is None:
            st_el = etree.Element("stem")
            inserted = False
            for i, child in enumerate(list(c)):
                if child.tag in _AFTER_STEM_TAGS:
                    c.insert(i, st_el)
                    inserted = True
                    break
            if not inserted:
                c.append(st_el)
        st_el.text = stem
    return c


def _ensure_chord_tag(note_el: etree._Element) -> None:
    """Insert `<chord/>` immediately after `<grace/>`/`<cue/>` (never before `<grace/>`) (D03)."""
    if note_el.find("chord") is not None:
        return
    idx = 0
    for i, ch in enumerate(list(note_el)):
        if ch.tag in ("grace", "cue"):
            idx = i + 1
        else:
            break
    note_el.insert(idx, etree.Element("chord"))


def _note_signature(note_el: etree._Element) -> tuple:
    midi = _note_midi(note_el)
    dur = (note_el.findtext("duration") or "").strip()
    is_rest = note_el.find("rest") is not None
    is_grace = note_el.find("grace") is not None
    return (is_rest, is_grace, midi, dur)


def _scale_measure_durations(measure: etree._Element, factor: int) -> None:
    if factor <= 1:
        return
    for d_el in measure.findall("./attributes/divisions"):
        try:
            d_el.text = str(int(float((d_el.text or "1").strip())) * factor)
        except ValueError:
            pass
    for tag in ("note", "backup", "forward"):
        for ch in measure.findall(f"./{tag}"):
            dur_el = ch.find("duration")
            if dur_el is not None and (dur_el.text or "").strip():
                try:
                    dur_el.text = str(int(float(dur_el.text.strip())) * factor)
                except ValueError:
                    pass


def _canonical_barline_sig(barlines: list[etree._Element]) -> list[str]:
    out: list[str] = []
    for b in barlines:
        bc = copy.deepcopy(b)
        _strip_ids_deep(bc)
        bc.tail = None
        for el in bc.iter():
            if el.text is not None:
                el.text = el.text.strip() or None
            if el.tail is not None:
                el.tail = None
        out.append(etree.tostring(bc, encoding="unicode"))
    return out


# ---------------------------------------------------------------------------
# 1. String Divisi Split / Condense & Smart Auto-Ledger Clef Optimizer
# ---------------------------------------------------------------------------


def split_string_divisi(
    xml_bytes: bytes,
    *,
    part_id: str,
    start_bar: int | None = None,
    end_bar: int | None = None,
    upper_suffix: str = " (div. 1 / 外席)",
    lower_suffix: str = " (div. 2 / 内席)",
) -> tuple[bytes, dict]:
    """Split a single-staff string part containing chords or dual voices into two printable desk parts.

    - Dual-voice bars (`voice 1` + `voice 2`): voice 1 -> upper desk, voice 2 -> lower desk.
    - Single-voice chord bars (`<chord/>`): highest note -> upper desk, lowest note -> lower desk
      (preserving mid-measure directions/attributes/forwards in stream order and XSD `<chord/>` order).
    - Unison bars: copied identically in exact stream order with clean `unis.` transitions after `div.`.
    """
    root = parse_musicxml(xml_bytes)
    part = _find_part(root, part_id)
    sp = _find_score_part(root, part_id)
    if part is None or sp is None:
        raise ValueError(f"Part {part_id!r} not found in score")

    measures = part.findall("./measure")
    if not measures:
        raise ValueError(f"Part {part_id!r} has no measures")
    _ensure_single_staff_part(part, part_id, "String Divisi split")

    lo_bar = 1 if start_bar is None else max(1, int(start_bar))
    hi_bar = len(measures) if end_bar is None else min(len(measures), int(end_bar))
    if lo_bar > hi_bar:
        raise ValueError(f"Invalid bar range {lo_bar}..{hi_bar}")

    existing_ids = {p.get("id") or "" for p in root.findall("./part")}
    up_id = f"{part_id}_div1"
    lo_id = f"{part_id}_div2"
    n = 1
    while up_id in existing_ids or lo_id in existing_ids:
        n += 1
        up_id = f"{part_id}_div1_{n}"
        lo_id = f"{part_id}_div2_{n}"

    orig_name = _get_part_name(root, part_id) or part_id
    part_up = etree.Element("part", id=up_id)
    part_lo = etree.Element("part", id=lo_id)

    divisi_bars = 0
    unison_bars = 0
    in_divisi = False

    for idx, m in enumerate(measures, start=1):
        m_up = etree.Element("measure", **dict(m.attrib))
        m_lo = etree.Element("measure", **dict(m.attrib))

        in_range = lo_bar <= idx <= hi_bar
        voices = _extract_measure_events_by_voice(m)
        voice_keys = sorted(voices.keys())
        has_dual_voice = in_range and len(voice_keys) >= 2
        has_chords = in_range and any(len(cl) >= 2 for cls in voices.values() for cl in cls)
        is_div = has_dual_voice or has_chords

        if not is_div:
            # Unison bar: preserve EXACT original stream order (including mid-bar directions/attributes/barlines!)
            unison_bars += 1
            for ch in m:
                m_up.append(copy.deepcopy(ch))
                m_lo.append(copy.deepcopy(ch))
            if in_divisi:
                _insert_direction_after_header(m_up, _make_words_direction("unis."))
                _insert_direction_after_header(m_lo, _make_words_direction("unis."))
                in_divisi = False
        else:
            divisi_bars += 1
            if has_dual_voice:
                # Dual-voice bar: offset-tracked stream routing preserving partial/full backups,
                # out-of-order voices, <forward> voice ownership, and distinct voices 3+ on m_lo (R04).
                v_hi = voice_keys[0]
                v_lo = voice_keys[1]
                lo_voice_map = {v_lo: "1"}
                for extra_idx, vk in enumerate(voice_keys[2:], start=2):
                    lo_voice_map[vk] = str(extra_idx)

                children = list(m)
                # Pre-split into segments around <backup> so each <forward> resolves its true voice owner
                seg_voice_for_idx: dict[int, str] = {}
                seg_start = 0
                while seg_start < len(children):
                    seg_end = seg_start
                    while seg_end < len(children) and children[seg_end].tag != "backup":
                        seg_end += 1
                    seg_note_indices = [
                        (k, (children[k].findtext("voice") or "1").strip())
                        for k in range(seg_start, seg_end)
                        if children[k].tag == "note"
                    ]
                    for k in range(seg_start, seg_end):
                        if children[k].tag == "forward":
                            # Prefer nearest following note in same segment, else nearest preceding note, else v_hi
                            nxt = next((vv for nk, vv in seg_note_indices if nk > k), None)
                            prv = next((vv for nk, vv in reversed(seg_note_indices) if nk < k), None)
                            seg_voice_for_idx[k] = nxt or prv or v_hi
                    seg_start = seg_end + 1

                def _el_dur(el: etree._Element) -> int:
                    try:
                        return max(0, int(float((el.findtext("duration") or "0").strip())))
                    except ValueError:
                        return 0

                def _sync_desk_pos(target_m: etree._Element, cur_pos: int, target_pos: int) -> int:
                    if cur_pos > target_pos:
                        bk = etree.Element("backup")
                        etree.SubElement(bk, "duration").text = str(cur_pos - target_pos)
                        target_m.append(bk)
                        return target_pos
                    if cur_pos < target_pos:
                        fw = etree.Element("forward")
                        etree.SubElement(fw, "duration").text = str(target_pos - cur_pos)
                        target_m.append(fw)
                        return target_pos
                    return cur_pos

                orig_pos = 0
                up_pos = 0
                lo_pos = 0
                for idx_ch, ch in enumerate(children):
                    if ch.tag == "backup":
                        orig_pos = max(0, orig_pos - _el_dur(ch))
                        continue
                    if ch.tag == "forward":
                        dur = _el_dur(ch)
                        fw_v = seg_voice_for_idx.get(idx_ch, v_hi)
                        if fw_v == v_hi:
                            up_pos = _sync_desk_pos(m_up, up_pos, orig_pos)
                            m_up.append(copy.deepcopy(ch))
                            up_pos += dur
                        else:
                            lo_pos = _sync_desk_pos(m_lo, lo_pos, orig_pos)
                            m_lo.append(copy.deepcopy(ch))
                            lo_pos += dur
                        orig_pos += dur
                        continue
                    if ch.tag == "note":
                        v = (ch.findtext("voice") or "1").strip()
                        is_chord = ch.find("chord") is not None
                        is_grace = ch.find("grace") is not None
                        dur = 0 if (is_chord or is_grace) else _el_dur(ch)
                        if v == v_hi:
                            if not is_chord:
                                up_pos = _sync_desk_pos(m_up, up_pos, orig_pos)
                            nc = _set_voice_and_stem_xsd(ch, voice="1", strip_chord=(not is_chord))
                            m_up.append(nc)
                            up_pos += dur
                        else:
                            if not is_chord:
                                lo_pos = _sync_desk_pos(m_lo, lo_pos, orig_pos)
                            mapped_v = lo_voice_map.get(v, "2")
                            nc = _set_voice_and_stem_xsd(ch, voice=mapped_v, strip_chord=(not is_chord))
                            m_lo.append(nc)
                            lo_pos += dur
                        orig_pos += dur
                        continue
                    # Structural elements (attributes, print, direction, harmony, barline, sound) stay in stream order
                    m_up.append(copy.deepcopy(ch))
                    m_lo.append(copy.deepcopy(ch))
            else:
                # Single-voice chord bar: walk children in stream order, decomposing each chord cluster cleanly
                children = list(m)
                i_ch = 0
                while i_ch < len(children):
                    ch = children[i_ch]
                    if ch.tag != "note":
                        m_up.append(copy.deepcopy(ch))
                        m_lo.append(copy.deepcopy(ch))
                        i_ch += 1
                        continue
                    # Gather simultaneous chord cluster starting at i_ch
                    is_gr = ch.find("grace") is not None
                    cluster = [ch]
                    j_ch = i_ch + 1
                    while (
                        j_ch < len(children)
                        and children[j_ch].tag == "note"
                        and children[j_ch].find("chord") is not None
                        and (children[j_ch].find("grace") is not None) == is_gr
                    ):
                        cluster.append(children[j_ch])
                        j_ch += 1
                    i_ch = j_ch

                    if len(cluster) == 1:
                        m_up.append(_set_voice_and_stem_xsd(cluster[0], voice="1", strip_chord=True))
                        m_lo.append(_set_voice_and_stem_xsd(cluster[0], voice="1", strip_chord=True))
                    else:
                        ranked = sorted(
                            cluster,
                            key=lambda ne: (-1 if _note_midi(ne) is None else _note_midi(ne)),
                            reverse=True,
                        )
                        # Primary note (cluster[0]) may hold chord-level <beam>; inherit on both desk primaries
                        orig_beams = [copy.deepcopy(b) for b in cluster[0].findall("./beam")]
                        hi_out = _set_voice_and_stem_xsd(ranked[0], voice="1", strip_chord=True)
                        lo_out = _set_voice_and_stem_xsd(ranked[-1], voice="1", strip_chord=True)
                        for desk_n in (hi_out, lo_out):
                            if orig_beams and not desk_n.findall("./beam") and desk_n.find("rest") is None:
                                for b_el in orig_beams:
                                    b_copy = copy.deepcopy(b_el)
                                    inserted = False
                                    for pos, child in enumerate(list(desk_n)):
                                        if child.tag in ("notations", "lyric", "play", "listen"):
                                            desk_n.insert(pos, b_copy)
                                            inserted = True
                                            break
                                    if not inserted:
                                        desk_n.append(b_copy)
                        m_up.append(hi_out)
                        for mid_n in ranked[1:-1]:
                            mc = _set_voice_and_stem_xsd(mid_n, voice="1", strip_chord=False)
                            _ensure_chord_tag(mc)
                            m_up.append(mc)
                        m_lo.append(lo_out)

            if not in_divisi:
                _insert_direction_after_header(m_up, _make_words_direction("div."))
                _insert_direction_after_header(m_lo, _make_words_direction("div."))
                in_divisi = True

        # Clear stale multi-measure rest hints AFTER copying <attributes> (D05!)
        _clear_multimeasure_rest_hints(m_up)
        _clear_multimeasure_rest_hints(m_lo)
        part_up.append(m_up)
        part_lo.append(m_lo)

    # Replace score-part in <part-list> with two desk score-parts & remap ALL IDREFs cleanly (D04!)
    pl = root.find("./part-list")
    sp_idx = list(pl).index(sp)
    sp_up = copy.deepcopy(sp)
    sp_lo = copy.deepcopy(sp)
    sp_up.set("id", up_id)
    sp_lo.set("id", lo_id)
    for sp_el, target_part, suf in ((sp_up, part_up, upper_suffix), (sp_lo, part_lo, lower_suffix)):
        pn = sp_el.find("part-name")
        if pn is None:
            pn = etree.SubElement(sp_el, "part-name")
        pn.text = f"{orig_name}{suf}"
        pa = sp_el.find("part-abbreviation")
        if pa is not None and pa.text:
            pa.text = f"{pa.text.strip()} {('I' if sp_el is sp_up else 'II')}"
        id_map: dict[str, str] = {}
        for k_i, sid in enumerate(sp_el.findall("./score-instrument"), start=1):
            old_sid = sid.get("id") or ""
            if old_sid:
                new_sid = f"{sp_el.get('id')}-I{k_i}"
                id_map[old_sid] = new_sid
                sid.set("id", new_sid)
        for tag_ref in ("midi-device", "midi-instrument"):
            for k_m, el_m in enumerate(sp_el.findall(f"./{tag_ref}"), start=1):
                old_id = el_m.get("id") or ""
                if old_id:
                    el_m.set("id", id_map.get(old_id, f"{sp_el.get('id')}-M{k_m}"))
        if id_map:
            for inst_ref in target_part.findall(".//instrument"):
                old_ref = inst_ref.get("id") or ""
                if old_ref in id_map:
                    inst_ref.set("id", id_map[old_ref])

    pl.remove(sp)
    pl.insert(sp_idx, sp_up)
    pl.insert(sp_idx + 1, sp_lo)

    p_idx = list(root).index(part)
    root.remove(part)
    root.insert(p_idx, part_up)
    root.insert(p_idx + 1, part_lo)

    _sanitize_musicxml40_xsd_quirks(part_up)
    _sanitize_musicxml40_xsd_quirks(part_lo)
    out_bytes = serialize_musicxml(root, sanitize_xsd=False)
    return out_bytes, {
        "source_part_id": part_id,
        "source_part_name": orig_name,
        "upper_part_id": up_id,
        "lower_part_id": lo_id,
        "total_bars": len(measures),
        "divisi_bars": divisi_bars,
        "unison_bars": unison_bars,
        "parts_after": len(root.findall("./part")),
    }


def condense_string_divisi(
    xml_bytes: bytes,
    *,
    upper_part_id: str,
    lower_part_id: str,
    combined_name: str | None = None,
) -> tuple[bytes, dict]:
    """Condense two split string desk parts back into a single unified string part (`div.` / `unis.`)."""
    if upper_part_id == lower_part_id:
        raise ValueError("upper_part_id and lower_part_id must be distinct")
    root = parse_musicxml(xml_bytes)
    p1 = _find_part(root, upper_part_id)
    p2 = _find_part(root, lower_part_id)
    sp1 = _find_score_part(root, upper_part_id)
    sp2 = _find_score_part(root, lower_part_id)
    if p1 is None or p2 is None or sp1 is None or sp2 is None:
        raise ValueError(f"Parts {upper_part_id!r} and {lower_part_id!r} must both exist")
    _ensure_single_staff_part(p1, upper_part_id, "String Divisi condense")
    _ensure_single_staff_part(p2, lower_part_id, "String Divisi condense")

    m1s = p1.findall("./measure")
    m2s = p2.findall("./measure")
    if len(m1s) != len(m2s):
        raise ValueError(f"Cannot condense parts with mismatched measure counts ({len(m1s)} vs {len(m2s)})")

    # Instrument ID map from sp2 -> sp1 primary <score-instrument> (D04!)
    sp1_insts = [si.get("id") for si in sp1.findall("./score-instrument") if si.get("id")]
    sp1_primary_inst = sp1_insts[0] if sp1_insts else None
    sp2_inst_set = {si.get("id") for si in sp2.findall("./score-instrument") if si.get("id")}

    n1 = _get_part_name(root, upper_part_id) or upper_part_id
    base_name = combined_name or re.sub(r"\s*\(div\.\s*\d[^)]*\)\s*$", "", n1).strip() or n1

    merged = etree.Element("part", id=upper_part_id)
    divisi_bars = 0
    unison_bars = 0
    in_divisi = False
    # Track input divisions separately from emitted output divisions so bar 2..N
    # inheriting differing input divisions are ALWAYS rescaled accurately (R01).
    in_div1 = 1
    in_div2 = 1
    out_div: int | None = None

    for orig_m1, orig_m2 in zip(m1s, m2s):
        m1 = copy.deepcopy(orig_m1)
        m2 = copy.deepcopy(orig_m2)
        in_div1 = _measure_div_duration(m1, in_div1)
        in_div2 = _measure_div_duration(m2, in_div2)
        if in_div1 > 0 and in_div2 > 0:
            common_div = math.lcm(in_div1, in_div2)
        else:
            common_div = max(in_div1, in_div2, 1)
        if in_div1 > 0 and common_div != in_div1:
            _scale_measure_durations(m1, common_div // in_div1)
        if in_div2 > 0 and common_div != in_div2:
            _scale_measure_durations(m2, common_div // in_div2)
        existing_div_el = m1.find("./attributes/divisions")
        if out_div != common_div or (
            existing_div_el is not None and (existing_div_el.text or "").strip() != str(common_div)
        ):
            attrs1 = m1.find("./attributes")
            if attrs1 is None:
                attrs1 = etree.Element("attributes")
                m1.insert(0, attrs1)
            div_el = attrs1.find("./divisions")
            if div_el is None:
                div_el = etree.Element("divisions")
                _insert_ordered(attrs1, div_el, _ATTR_ORDER)
            div_el.text = str(common_div)
        out_div = common_div

        m_out = etree.Element("measure", **dict(m1.attrib))
        n1_list = [ch for ch in m1 if ch.tag == "note"]
        n2_list = [ch for ch in m2 if ch.tag == "note"]
        sig1 = [_note_signature(n) for n in n1_list]
        sig2 = [_note_signature(n) for n in n2_list]
        is_unison = sig1 == sig2

        if is_unison:
            unison_bars += 1
            for ch in m1:
                if ch.tag == "direction":
                    wtxt = (ch.findtext("./direction-type/words") or "").strip().lower()
                    if wtxt in ("div.", "unis."):
                        continue
                m_out.append(copy.deepcopy(ch))
            if in_divisi:
                _insert_direction_after_header(m_out, _make_words_direction("unis."))
                in_divisi = False
        else:
            divisi_bars += 1
            right_barlines: list[etree._Element] = []
            # Walk m1 in stream order for voice 1 (keeping leading & mid-measure structural items intact!)
            v1_total = 0
            for ch in m1:
                if ch.tag == "barline" and ch.get("location", "right") == "right":
                    right_barlines.append(copy.deepcopy(ch))
                    continue
                if ch.tag == "direction":
                    wtxt = (ch.findtext("./direction-type/words") or "").strip().lower()
                    if wtxt in ("div.", "unis."):
                        continue
                    m_out.append(copy.deepcopy(ch))
                    continue
                if ch.tag == "note":
                    is_ch = ch.find("chord") is not None
                    nc = _set_voice_and_stem_xsd(ch, voice="1", stem="up", strip_chord=False)
                    if not is_ch and nc.find("grace") is None:
                        try:
                            v1_total += int(float((nc.findtext("duration") or "0").strip()))
                        except ValueError:
                            pass
                    m_out.append(nc)
                    continue
                if ch.tag == "forward":
                    try:
                        v1_total += int(float((ch.findtext("duration") or "0").strip()))
                    except ValueError:
                        pass
                    m_out.append(copy.deepcopy(ch))
                    continue
                if ch.tag == "backup":
                    try:
                        v1_total = max(0, v1_total - int(float((ch.findtext("duration") or "0").strip())))
                    except ValueError:
                        pass
                    m_out.append(copy.deepcopy(ch))
                    continue
                m_out.append(copy.deepcopy(ch))

            if v1_total > 0 and n2_list:
                bk = etree.SubElement(m_out, "backup")
                etree.SubElement(bk, "duration").text = str(v1_total)
                for ch2 in m2:
                    if ch2.tag == "forward":
                        m_out.append(copy.deepcopy(ch2))
                        continue
                    if ch2.tag != "note":
                        continue
                    nc2 = _set_voice_and_stem_xsd(ch2, voice="2", stem="down", strip_chord=False)
                    # Remap sp2 instrument IDREF to sp1 so zero dangling IDREFs remain (D04!)
                    for iref in list(nc2.findall("./instrument")):
                        if iref.get("id") in sp2_inst_set:
                            if sp1_primary_inst:
                                iref.set("id", sp1_primary_inst)
                            else:
                                nc2.remove(iref)
                    m_out.append(nc2)

            for bl in right_barlines:
                m_out.append(bl)
            if not in_divisi:
                _insert_direction_after_header(m_out, _make_words_direction("div."))
                in_divisi = True

        # Clear stale multi-measure rest hints AFTER copying <attributes> (D05!)
        _clear_multimeasure_rest_hints(m_out)
        merged.append(m_out)

    # Update part-list & root
    pl = root.find("./part-list")
    pn = sp1.find("part-name")
    if pn is None:
        pn = etree.SubElement(sp1, "part-name")
    pn.text = base_name
    pl.remove(sp2)

    p1_idx = list(root).index(p1)
    root.remove(p1)
    root.remove(p2)
    root.insert(p1_idx, merged)

    _sanitize_musicxml40_xsd_quirks(merged)
    return serialize_musicxml(root, sanitize_xsd=False), {
        "combined_part_id": upper_part_id,
        "combined_name": base_name,
        "total_bars": len(m1s),
        "divisi_bars": divisi_bars,
        "unison_bars": unison_bars,
        "parts_after": len(root.findall("./part")),
    }


def _set_measure_clef(measure: etree._Element, sign: str, line: str, octave_change: int = 0) -> None:
    attrs = measure.find("./attributes")
    if attrs is None:
        attrs = etree.Element("attributes")
        idx = 1 if (len(measure) > 0 and measure[0].tag == "print") else 0
        measure.insert(idx, attrs)
    for old in list(attrs.findall("./clef")):
        attrs.remove(old)
    clef = etree.Element("clef")
    etree.SubElement(clef, "sign").text = sign
    etree.SubElement(clef, "line").text = line
    if octave_change != 0:
        etree.SubElement(clef, "clef-octave-change").text = str(octave_change)
    _insert_ordered(attrs, clef, _ATTR_ORDER)


def _remove_measure_clefs(measure: etree._Element) -> None:
    attrs = measure.find("./attributes")
    if attrs is None:
        return
    for old in list(attrs.findall("./clef")):
        attrs.remove(old)
    if len(attrs) == 0:
        measure.remove(attrs)


def convert_part_clef(
    xml_bytes: bytes,
    *,
    part_id: str,
    target_clef: Literal["treble", "alto", "tenor", "bass", "treble_8vb", "bass_8vb", "auto_ledger"] = "auto_ledger",
    start_bar: int = 1,
    end_bar: int | None = None,
    min_run_bars: int = 3,
) -> tuple[bytes, dict]:
    """Switch clef cleanly for a bar range or automatically optimize excessive ledger lines (`auto_ledger`).

    Never shifts sounding/written `<pitch>`, preserves `clef-octave-change` (e.g. Contrabass `F/4/-1`),
    and clears stale mid-range clefs cleanly (D07).
    """
    root = parse_musicxml(xml_bytes)
    part = _find_part(root, part_id)
    if part is None:
        raise ValueError(f"Part {part_id!r} not found")
    measures = part.findall("./measure")
    if not measures:
        raise ValueError(f"Part {part_id!r} has no measures")
    _ensure_single_staff_part(part, part_id, "Part clef optimization")

    pname = _get_part_name(root, part_id) or part_id
    switches: list[dict] = []

    if target_clef != "auto_ledger":
        if target_clef not in CLEF_SPECS:
            raise ValueError(f"Unsupported target_clef: {target_clef!r}")
        lo = max(1, int(start_bar))
        hi = len(measures) if end_bar is None else min(len(measures), int(end_bar))
        if lo > hi:
            raise ValueError(f"Invalid bar range {lo}..{hi}")
        # Track active clef through ALL bars up to `hi` so restoration at `hi + 1` restores the true post-range clef (D07)
        restore_clef = ("G", "2", 0)
        for i in range(hi):
            restore_clef = _measure_clef_tuple(measures[i], restore_clef)
        # Strip any pre-existing mid-range clefs inside `(lo + 1)..hi` so target_clef governs the whole range
        for i in range(lo, hi):
            _remove_measure_clefs(measures[i])
        sign, line, oct_ch = CLEF_SPECS[target_clef]
        _set_measure_clef(measures[lo - 1], sign, line, oct_ch)
        switches.append({"bar": lo, "clef": target_clef, "sign": sign, "line": line})
        if end_bar is not None and hi < len(measures):
            if measures[hi].find("./attributes/clef") is None:
                _set_measure_clef(measures[hi], restore_clef[0], restore_clef[1], restore_clef[2])
                switches.append({"bar": hi + 1, "clef": "restore", "sign": restore_clef[0], "line": restore_clef[1]})
        _sanitize_musicxml40_xsd_quirks(part)
        return serialize_musicxml(root, sanitize_xsd=False), {
            "part_id": part_id,
            "part_name": pname,
            "mode": target_clef,
            "switches_applied": len(switches),
            "switches": switches,
        }

    # Auto-ledger mode: preserve exact home_clef tuple including clef-octave-change (e.g. Contrabass F/4/-1!) (D07)
    home_clef = _measure_clef_tuple(measures[0], ("G", "2", 0))
    home_code = (
        "bass"
        if home_clef[0] == "F"
        else ("alto" if (home_clef[0] == "C" and home_clef[1] == "3") else ("tenor" if home_clef[0] == "C" else "treble"))
    )
    desired: list[str] = []

    for m in measures:
        midis = [v for n in m.findall("./note") if (v := _note_midi(n)) is not None]
        if not midis:
            desired.append(desired[-1] if desired else home_code)
            continue
        mean_m = sum(midis) / len(midis)
        max_m = max(midis)
        if home_code == "bass":
            if mean_m >= 68 and max_m >= 72:
                desired.append("treble")
            elif mean_m >= 57 and max_m >= 60:
                desired.append("tenor")
            else:
                desired.append("bass")
        elif home_code == "alto":
            if mean_m >= 68 and max_m >= 72:
                desired.append("treble")
            else:
                desired.append("alto")
        elif home_code == "treble":
            if mean_m <= 53 and max_m <= 60:
                desired.append("bass")
            else:
                desired.append("treble")
        else:
            desired.append(home_code)

    # Smooth short blips (< min_run_bars) to avoid distracting 1-bar clef ping-pong
    smoothed = list(desired)
    n_bars = len(smoothed)
    run_min = max(2, int(min_run_bars))
    i = 0
    while i < n_bars:
        j = i + 1
        while j < n_bars and smoothed[j] == smoothed[i]:
            j += 1
        if smoothed[i] != home_code and (j - i) < run_min:
            prev_c = smoothed[i - 1] if i > 0 else home_code
            for k in range(i, j):
                smoothed[k] = prev_c
        i = j

    # Clear stale mid-piece clefs (bars 2..N) so auto-ledger emits clean, non-conflicting transitions (D07)
    for m in measures[1:]:
        _remove_measure_clefs(m)

    cur_code = home_code
    for idx, code in enumerate(smoothed, start=1):
        if code != cur_code:
            if code == home_code:
                sign, line, oct_ch = home_clef
            else:
                sign, line, oct_ch = CLEF_SPECS[code]
            _set_measure_clef(measures[idx - 1], sign, line, oct_ch)
            switches.append({"bar": idx, "clef": code, "sign": sign, "line": line})
            cur_code = code

    _sanitize_musicxml40_xsd_quirks(part)
    return serialize_musicxml(root, sanitize_xsd=False), {
        "part_id": part_id,
        "part_name": pname,
        "mode": "auto_ledger",
        "home_clef": home_code,
        "switches_applied": len(switches),
        "switches": switches,
    }


# ---------------------------------------------------------------------------
# 2. Industrial Rehearsal Mark Engine & Full-Orchestra Consistency Auditor
# ---------------------------------------------------------------------------

_GOULD_LETTERS = [ch for ch in "ABCDEFGHJKLMNOPQRSTUVWXYZ"]  # Skips 'I' per Elaine Gould / European orchestras
_ALL_LETTERS = [ch for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"]


def _format_rehearsal_label(
    index_zero: int,
    *,
    style: Literal["letters_skip_i", "letters_all", "measure_numbers", "numbers_seq"],
    measure_num_str: str,
    start_offset: int = 0,
) -> str:
    if style == "measure_numbers":
        return measure_num_str
    if style == "numbers_seq":
        return str(index_zero + 1 + start_offset)
    alphabet = _GOULD_LETTERS if style == "letters_skip_i" else _ALL_LETTERS
    n = index_zero + start_offset
    base = len(alphabet)
    if n < base:
        return alphabet[n]
    reps = (n // base) + 1
    return alphabet[n % base] * reps


def renumber_rehearsal_marks(
    xml_bytes: bytes,
    *,
    style: Literal["letters_skip_i", "letters_all", "measure_numbers", "numbers_seq"] = "letters_skip_i",
    start_letter: str = "A",
    interval_bars: int = 0,
    sync_all_parts: bool = True,
) -> tuple[bytes, dict]:
    """Re-letter or generate orchestral rehearsal marks across the full score (syncing all parts)."""
    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("Score contains no parts")

    master_measures = parts[0].findall("./measure")
    n_bars = len(master_measures)
    if n_bars == 0:
        raise ValueError("Score contains no measures")

    start_offset = 0
    st = (start_letter or "A").strip().upper()
    if style in ("letters_skip_i", "letters_all"):
        alpha = _GOULD_LETTERS if style == "letters_skip_i" else _ALL_LETTERS
        if st and st[0] in alpha:
            start_offset = alpha.index(st[0])
    elif style == "numbers_seq" and st.isdigit():
        start_offset = max(0, int(st) - 1)

    target_indices: list[int] = []
    if interval_bars > 0:
        step = max(2, int(interval_bars))
        target_indices = list(range(step, n_bars, step))
    else:
        seen_idx: set[int] = set()
        scan_parts = parts if sync_all_parts else [parts[0]]
        for p in scan_parts:
            for idx, m in enumerate(p.findall("./measure")):
                if m.find(".//rehearsal") is not None:
                    seen_idx.add(idx)
        target_indices = sorted(i for i in seen_idx if i < n_bars)

    index_to_label: dict[int, str] = {}
    for seq_i, m_idx in enumerate(target_indices):
        m_num = (master_measures[m_idx].get("number") or str(m_idx + 1)).strip()
        index_to_label[m_idx] = _format_rehearsal_label(
            seq_i, style=style, measure_num_str=m_num, start_offset=start_offset
        )

    apply_parts = parts if sync_all_parts else [parts[0]]
    for p in apply_parts:
        for idx, m in enumerate(p.findall("./measure")):
            _strip_rehearsal_directions(m)
            if idx in index_to_label:
                _insert_direction_after_header(m, _make_rehearsal_direction(index_to_label[idx]))

    if not sync_all_parts:
        for p in apply_parts:
            _sanitize_musicxml40_xsd_quirks(p)
    return serialize_musicxml(root, sanitize_xsd=bool(sync_all_parts)), {
        "style": style,
        "marks_count": len(index_to_label),
        "labels": [index_to_label[i] for i in target_indices],
        "bars": [i + 1 for i in target_indices],
        "parts_synced": len(apply_parts),
    }


_ATTACCA_RE = re.compile(r"\battacca\b", re.I)
_DACAPO_RE = re.compile(r"\b(?:da\s+capo|d\.?\s*c\.)(?![a-z])", re.I)
_CADENZA_WORDS_RE = re.compile(r"\b(?:cadenza|cadence|kadenz|ad\s+lib\.?|senza\s+misura|a\s+piacere)\b", re.I)
_SECTION_BAR_STYLES = frozenset(("light-light", "light-heavy", "heavy-light", "heavy-heavy"))
_END_BAR_STYLES = frozenset(("light-heavy", "heavy-light", "heavy-heavy"))


def _extract_structural_snapshot(part: etree._Element) -> dict:
    """Extract per-measure structural invariants for score-vs-parts consistency auditing (single-pass child walk)."""
    measures = part.findall("./measure")
    cur_div = 1
    cur_time_label = "4/4"
    cur_expected_q = Fraction(4, 1)
    free_time = False
    per_bar: list[dict] = []

    for idx, m in enumerate(measures):
        seen_div_in_bar = False
        has_time = False
        rehearsals: list[str] = []
        has_fermata = False
        repeats_set: set[str] = set()
        endings_set: set[str] = set()
        bar_styles_set: set[str] = set()
        has_right_split = False
        has_left_split = False
        has_right_backward_repeat = False
        has_right_section_end = False
        has_right_light_light = False
        has_attacca_words = False
        has_dacapo = False
        has_ending_stop = False
        has_ending_start = False
        has_cadenza_words = False
        tempos_set: set[str] = set()

        note_count = 0
        all_whole_rests = True
        tick = 0
        max_tick = 0

        for ch in m:
            tag = ch.tag
            if tag == "note":
                note_count += 1
                is_grace = False
                is_chord = False
                is_whole_rest = False
                dur_txt: str | None = None
                for nc in ch:
                    ntag = nc.tag
                    if ntag == "grace":
                        is_grace = True
                    elif ntag == "chord":
                        is_chord = True
                    elif ntag == "rest":
                        if nc.get("measure") == "yes":
                            is_whole_rest = True
                    elif ntag == "duration":
                        dur_txt = nc.text
                    elif ntag == "notations" and not has_fermata:
                        if nc.find("fermata") is not None:
                            has_fermata = True
                if not is_whole_rest:
                    all_whole_rests = False
                if not is_grace and not is_chord and dur_txt:
                    try:
                        dur = int(float(dur_txt.strip()))
                    except ValueError:
                        dur = 0
                    if dur > 0:
                        tick += dur
                        if tick > max_tick:
                            max_tick = tick
            elif tag == "backup":
                d_txt = ch.findtext("duration")
                if d_txt:
                    try:
                        tick = max(0, tick - int(float(d_txt.strip())))
                    except ValueError:
                        pass
            elif tag == "forward":
                d_txt = ch.findtext("duration")
                if d_txt:
                    try:
                        tick += max(0, int(float(d_txt.strip())))
                    except ValueError:
                        pass
                    if tick > max_tick:
                        max_tick = tick
            elif tag == "attributes":
                for ac in ch:
                    atag = ac.tag
                    if atag == "divisions" and not seen_div_in_bar:
                        d_txt = ac.text
                        if d_txt:
                            try:
                                v = int(float(d_txt.strip()))
                                if v > 0:
                                    cur_div = v
                                    seen_div_in_bar = True
                            except ValueError:
                                pass
                    elif atag == "time":
                        has_time = True
                        if ac.find("senza-misura") is not None:
                            cur_time_label = "senza-misura"
                            free_time = True
                            continue
                        try:
                            cur_time_label, cur_expected_q = read_meter(ac)
                            free_time = False
                        except ValueError:
                            pass
            elif tag == "direction":
                for dc in ch:
                    dtag = dc.tag
                    if dtag == "direction-type":
                        for dtc in dc:
                            dttag = dtc.tag
                            if dttag == "rehearsal":
                                rt = (dtc.text or "").strip()
                                if rt:
                                    rehearsals.append(rt)
                            elif dttag == "words":
                                wt = dtc.text or ""
                                if wt:
                                    if not has_attacca_words and _ATTACCA_RE.search(wt):
                                        has_attacca_words = True
                                    if not has_dacapo and _DACAPO_RE.search(wt):
                                        has_dacapo = True
                                    if not has_cadenza_words and _CADENZA_WORDS_RE.search(wt):
                                        has_cadenza_words = True
                            elif dttag == "metronome":
                                bu = (dtc.findtext("beat-unit") or "").strip()
                                pm = (dtc.findtext("per-minute") or "").strip()
                                if bu or pm:
                                    tempos_set.add(f"met:{bu}={pm}")
                    elif dtag == "sound":
                        t_attr = dc.get("tempo")
                        if t_attr:
                            tempos_set.add(f"bpm:{t_attr}")
                        if not has_dacapo and (dc.get("dacapo") or "").strip().lower() == "yes":
                            has_dacapo = True
            elif tag == "barline":
                raw_loc = ch.get("location", "right")
                loc = (raw_loc or "right").strip().lower()
                b_has_rep = False
                b_has_bwd_rep = False
                b_has_end = False
                b_has_end_stop = False
                b_has_end_start = False
                b_is_sec_style = False
                b_is_end_style = False
                b_is_ll = False
                for bc in ch:
                    btag = bc.tag
                    if btag == "fermata":
                        has_fermata = True
                    elif btag == "repeat":
                        b_has_rep = True
                        rdir = bc.get("direction", "")
                        repeats_set.add(f"{raw_loc}:{rdir}")
                        if (rdir or "").strip().lower() == "backward":
                            b_has_bwd_rep = True
                    elif btag == "ending":
                        b_has_end = True
                        et_raw = bc.get("type", "")
                        endings_set.add(f"{bc.get('number', '')}:{et_raw}")
                        et_l = (et_raw or "").strip().lower()
                        if et_l in ("stop", "discontinue"):
                            b_has_end_stop = True
                        elif et_l == "start":
                            b_has_end_start = True
                    elif btag == "bar-style":
                        bs = (bc.text or "").strip().lower()
                        if bs in _SECTION_BAR_STYLES:
                            bar_styles_set.add(bs)
                            b_is_sec_style = True
                        if bs in _END_BAR_STYLES:
                            b_is_end_style = True
                        if bs == "light-light":
                            b_is_ll = True
                if loc == "right":
                    if b_has_rep or b_has_end or b_is_sec_style:
                        has_right_split = True
                    if b_has_bwd_rep:
                        has_right_backward_repeat = True
                    if b_has_rep or b_has_end_stop or b_is_end_style:
                        has_right_section_end = True
                    if b_is_ll:
                        has_right_light_light = True
                    if b_has_end_stop:
                        has_ending_stop = True
                elif loc == "left":
                    if b_has_rep or b_has_end or b_is_sec_style:
                        has_left_split = True
                    if b_has_end_start:
                        has_ending_start = True
            elif tag == "sound":
                t_attr = ch.get("tempo")
                if t_attr:
                    tempos_set.add(f"bpm:{t_attr}")
                if not has_dacapo and (ch.get("dacapo") or "").strip().lower() == "yes":
                    has_dacapo = True

        # Beat duration integrity (skip free-time, implicit/bar-0 pickups, non-controlling bars & all-whole-bar-rest measures — D08)
        beat_mismatch = False
        is_implicit = (m.get("implicit") or "").lower() == "yes" or (m.get("number") or "").strip() == "0"
        is_non_ctrl = (m.get("non-controlling") or "").lower() == "yes"
        expected_quarters = cur_expected_q
        all_whole_rests = (note_count > 0) and all_whole_rests
        has_cadenza_cue = has_fermata or has_cadenza_words
        actual_quarters: Fraction | None = None
        if cur_div > 0 and note_count > 0 and not all_whole_rests and max_tick > 0:
            actual_quarters = Fraction(max_tick, cur_div)
            if not free_time and not is_implicit and not is_non_ctrl and abs(actual_quarters - expected_quarters) > Fraction(1, 16):
                beat_mismatch = True

        per_bar.append(
            {
                "bar": idx + 1,
                "number": (m.get("number") or str(idx + 1)).strip(),
                "time": cur_time_label,
                "free_time": free_time,
                "has_time": has_time,
                "rehearsals": rehearsals,
                "has_fermata": has_fermata,
                "has_cadenza_cue": has_cadenza_cue,
                "has_cadenza_words": has_cadenza_words,
                "repeats": sorted(repeats_set),
                "endings": sorted(endings_set),
                "bar_styles": sorted(bar_styles_set),
                "has_right_split": has_right_split,
                "has_right_backward_repeat": has_right_backward_repeat,
                "has_right_section_end": has_right_section_end,
                "has_left_split": has_left_split or is_implicit,
                "has_ending_stop": has_ending_stop,
                "has_ending_start": has_ending_start,
                "has_right_light_light": has_right_light_light,
                "has_attacca_words": has_attacca_words,
                "has_dacapo": has_dacapo,
                "tempos": sorted(tempos_set),
                "beat_mismatch": beat_mismatch,
                "actual_quarters": actual_quarters,
                "expected_quarters": expected_quarters,
                "all_whole_rests": all_whole_rests,
                "is_implicit": is_implicit,
            }
        )
    return {"measure_count": len(measures), "bars": per_bar}


def audit_score_consistency(xml_bytes: bytes, *, _root: etree._Element | None = None) -> dict:
    """Full-orchestra structural consistency audit across ALL parts in a score."""
    root = _root if _root is not None else parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("Score contains no parts")

    all_snaps = [_extract_structural_snapshot(p) for p in parts]
    master_id = parts[0].get("id") or "P1"
    master_name = _get_part_name(root, master_id) or master_id
    master_snap = all_snaps[0]
    issues: list[dict] = []

    # Recognize unanimous orchestral opening anacrusis (even without implicit="yes"),
    # complementary closing bar, mid-measure split repeat bars, and unanimous cadenza/fermata bars.
    # Multi-part scores strictly require >=2 non-whole-rest parts agreeing (preserving B06);
    # single-part scores use min_agree=1 for parity with validator.py (B02).
    exempt_beat_bars: set[int] = set()
    if master_snap["measure_count"] > 0:
        min_agree_row = 2 if len(all_snaps) >= 2 else 1
        n_master = master_snap["measure_count"]
        opening_pickup_q: Fraction | None = None
        bar0_entries = [sn["bars"][0] for sn in all_snaps if sn["bars"]]
        bar0_exp_set = {b["expected_quarters"] for b in bar0_entries}
        bar0_qs = [b["actual_quarters"] for b in bar0_entries if not b["all_whole_rests"] and b["actual_quarters"] is not None]
        if len(bar0_exp_set) == 1:
            exp0 = next(iter(bar0_exp_set))
            if (
                len(bar0_qs) >= min_agree_row
                and all(Fraction(0) < q < exp0 - Fraction(1, 16) for q in bar0_qs)
                and all(abs(q - bar0_qs[0]) <= Fraction(1, 16) for q in bar0_qs)
            ):
                exempt_beat_bars.add(0)
                opening_pickup_q = bar0_qs[0]
            elif (
                bar0_entries
                and all(b["is_implicit"] for b in bar0_entries)
                and bar0_qs
                and all(Fraction(0) < q < exp0 - Fraction(1, 16) for q in bar0_qs)
                and all(abs(q - bar0_qs[0]) <= Fraction(1, 16) for q in bar0_qs)
            ):
                opening_pickup_q = bar0_qs[0]

        for i in range(n_master):
            row = [sn["bars"][i] for sn in all_snaps if len(sn["bars"]) > i]
            row_exp_set = {b["expected_quarters"] for b in row}
            if len(row_exp_set) != 1:
                continue
            exp_i = next(iter(row_exp_set))
            has_any_ferm_or_cad = any(b["has_cadenza_cue"] for b in row)
            has_explicit_cad = any(b["has_cadenza_words"] for b in row)
            if not has_any_ferm_or_cad:
                continue
            non_rest_qs = [b["actual_quarters"] for b in row if not b["all_whole_rests"] and b["actual_quarters"] is not None]
            min_agree = 1 if has_explicit_cad else min_agree_row
            if (
                len(non_rest_qs) >= min_agree
                and all(q > exp_i + Fraction(1, 16) for q in non_rest_qs)
                and all(abs(q - non_rest_qs[0]) <= Fraction(1, 16) for q in non_rest_qs)
            ):
                exempt_beat_bars.add(i)

        # Classical mid-measure repeat/section split bars & section-pickup complementary closing bars (B02)
        def _row_unanimous_short(idx: int) -> tuple[Fraction, Fraction] | None:
            if idx < 0 or idx >= n_master:
                return None
            r_entries = [sn["bars"][idx] for sn in all_snaps if len(sn["bars"]) > idx]
            r_exp = {b["expected_quarters"] for b in r_entries}
            if len(r_exp) != 1:
                return None
            exp_q = next(iter(r_exp))
            r_qs = [b["actual_quarters"] for b in r_entries if not b["all_whole_rests"] and b["actual_quarters"] is not None]
            if (
                len(r_qs) >= min_agree_row
                and all(Fraction(0) < q < exp_q - Fraction(1, 16) for q in r_qs)
                and all(abs(q - r_qs[0]) <= Fraction(1, 16) for q in r_qs)
            ):
                return r_qs[0], exp_q
            return None

        def _row_unanimous_time(idx: int) -> str | None:
            if idx < 0 or idx >= n_master:
                return None
            row_bars = [sn["bars"][idx] for sn in all_snaps if len(sn["bars"]) > idx]
            if not row_bars or any(b["free_time"] for b in row_bars):
                return None
            ts = {b["time"] for b in row_bars}
            return next(iter(ts)) if len(ts) == 1 else None

        open_t = _row_unanimous_time(0)
        opening_pickup_pair: tuple[Fraction, Fraction, str] | None = (
            (opening_pickup_q, next(iter(bar0_exp_set)), open_t)
            if (opening_pickup_q is not None and len(bar0_exp_set) == 1 and open_t is not None)
            else None
        )
        active_sec_pickup: tuple[Fraction, Fraction, str] | None = opening_pickup_pair
        consumed_bars: set[int] = set()

        for i in range(n_master):
            cur_s = _row_unanimous_short(i)
            nxt_s = _row_unanimous_short(i + 1) if i + 1 < n_master else None
            r_right = any(sn["bars"][i]["has_right_split"] for sn in all_snaps if len(sn["bars"]) > i)
            r_right_bwd_rep = any(sn["bars"][i]["has_right_backward_repeat"] for sn in all_snaps if len(sn["bars"]) > i)
            r_right_sec_end = any(sn["bars"][i]["has_right_section_end"] for sn in all_snaps if len(sn["bars"]) > i)
            r_left_next = any(sn["bars"][i + 1]["has_left_split"] for sn in all_snaps if len(sn["bars"]) > i + 1) if i + 1 < n_master else False
            r_next_ending_start = any(sn["bars"][i + 1]["has_ending_start"] for sn in all_snaps if len(sn["bars"]) > i + 1) if i + 1 < n_master else False
            volta_pair = (
                any(sn["bars"][i]["has_ending_stop"] for sn in all_snaps if len(sn["bars"]) > i)
                and r_next_ending_start
            )
            cur_t_i = _row_unanimous_time(i)
            prev_t_i = _row_unanimous_time(i - 1) if i >= 1 else None
            next_t_i = _row_unanimous_time(i + 1) if i + 1 < n_master else None
            r_has_time_i = any(sn["bars"][i]["has_time"] for sn in all_snaps if len(sn["bars"]) > i)
            r_has_time_next = any(sn["bars"][i + 1]["has_time"] for sn in all_snaps if len(sn["bars"]) > i + 1) if i + 1 < n_master else False
            meter_changes_here = (
                i >= 1
                and r_has_time_i
                and cur_t_i is not None
                and prev_t_i is not None
                and cur_t_i != prev_t_i
            )
            meter_changes_next = (
                i + 1 < n_master
                and r_has_time_next
                and cur_t_i is not None
                and next_t_i is not None
                and next_t_i != cur_t_i
            )
            if i in consumed_bars:
                if (
                    meter_changes_next
                    or (i > 0 and r_right_sec_end and not volta_pair)
                    or (i > 0 and r_left_next and not r_next_ending_start)
                ):
                    active_sec_pickup = None
                continue
            # Rule B1: New-section meter-change anacrusis after a right double/repeat section barline (incl. 3/2->6/4!)
            if (
                i >= 1
                and i + 1 < n_master
                and not r_right_sec_end
                and cur_s is not None
                and cur_t_i is not None
                and any(sn["bars"][i - 1]["has_right_split"] for sn in all_snaps if len(sn["bars"]) > i - 1)
                and meter_changes_here
            ):
                exempt_beat_bars.add(i)
                consumed_bars.add(i)
                active_sec_pickup = (
                    None
                    if (meter_changes_next or (r_left_next and not r_next_ending_start))
                    else (cur_s[0], cur_s[1], cur_t_i)
                )
                continue
            # Rule B2: Unanimous orchestral fermata + backward-repeat ending right before a new-meter section
            if (
                i >= 1
                and cur_s is not None
                and r_right_bwd_rep
                and any(sn["bars"][i]["has_fermata"] for sn in all_snaps if len(sn["bars"]) > i)
                and meter_changes_next
            ):
                exempt_beat_bars.add(i)
                consumed_bars.add(i)
                active_sec_pickup = None
                continue
            # Rule C: Unanimous attacca final-measure split handoff
            if (
                i == n_master - 1
                and cur_s is not None
                and any(sn["bars"][i]["has_right_light_light"] for sn in all_snaps if len(sn["bars"]) > i)
                and any(sn["bars"][i]["has_attacca_words"] for sn in all_snaps if len(sn["bars"]) > i)
            ):
                exempt_beat_bars.add(i)
                consumed_bars.add(i)
                continue
            # Rule D: Da Capo final-measure returning directly into m.1's opening pickup (e.g. Beethoven 8/3 m.83)
            if (
                i == n_master - 1
                and cur_s is not None
                and any(sn["bars"][i]["has_dacapo"] for sn in all_snaps if len(sn["bars"]) > i)
                and opening_pickup_pair is not None
                and cur_t_i == opening_pickup_pair[2]
                and cur_s[1] == opening_pickup_pair[1]
                and abs((cur_s[0] + opening_pickup_pair[0]) - cur_s[1]) <= Fraction(1, 16)
            ):
                exempt_beat_bars.add(i)
                consumed_bars.add(i)
                continue
            if (
                i >= 1
                and (r_right or r_left_next)
                and not volta_pair
                and not meter_changes_next
                and cur_t_i is not None
                and next_t_i == cur_t_i
                and cur_s is not None
                and nxt_s is not None
                and cur_s[1] == nxt_s[1]
                and abs((cur_s[0] + nxt_s[0]) - cur_s[1]) <= Fraction(1, 16)
            ):
                exempt_beat_bars.add(i)
                exempt_beat_bars.add(i + 1)
                consumed_bars.add(i)
                consumed_bars.add(i + 1)
                active_sec_pickup = (nxt_s[0], nxt_s[1], next_t_i)
                continue
            if (
                i >= 1
                and active_sec_pickup is not None
                and cur_s is not None
                and (i == n_master - 1 or r_right)
                and cur_t_i == active_sec_pickup[2]
                and cur_s[1] == active_sec_pickup[1]
                and abs((cur_s[0] + active_sec_pickup[0]) - cur_s[1]) <= Fraction(1, 16)
            ):
                exempt_beat_bars.add(i)
                consumed_bars.add(i)
                if meter_changes_next or (i < n_master - 1 and not volta_pair):
                    active_sec_pickup = None
                continue
            if meter_changes_next:
                active_sec_pickup = None
            elif i > 0 and r_right_sec_end and not volta_pair:
                active_sec_pickup = None
            elif i > 0 and r_left_next and not r_next_ending_start:
                active_sec_pickup = None

    for i, b in enumerate(master_snap["bars"]):
        if b["beat_mismatch"] and i not in exempt_beat_bars:
            issues.append(
                {
                    "severity": "P1",
                    "code": "BEAT_SUM_MISMATCH",
                    "part_id": master_id,
                    "part_name": master_name,
                    "bar": b["bar"],
                    "detail": f"m.{b['number']} 拍数与拍号 {b['time']} 不符",
                }
            )

    for p, snap in zip(parts[1:], all_snaps[1:]):
        pid = p.get("id") or "?"
        pname = _get_part_name(root, pid) or pid
        if snap["measure_count"] != master_snap["measure_count"]:
            issues.append(
                {
                    "severity": "P0",
                    "code": "MEASURE_COUNT_MISMATCH",
                    "part_id": pid,
                    "part_name": pname,
                    "bar": min(snap["measure_count"], master_snap["measure_count"]) + 1,
                    "detail": f"总小节数不一致：{pname} 为 {snap['measure_count']} 小节，总谱参考声部 {master_name} 为 {master_snap['measure_count']} 小节",
                }
            )

        n_cmp = min(snap["measure_count"], master_snap["measure_count"])
        for i in range(n_cmp):
            mb = master_snap["bars"][i]
            pb = snap["bars"][i]
            if pb["time"] != mb["time"]:
                issues.append(
                    {
                        "severity": "P0",
                        "code": "TIME_SIG_MISMATCH",
                        "part_id": pid,
                        "part_name": pname,
                        "bar": mb["bar"],
                        "detail": f"m.{mb['number']} 拍号不一致：{pname} 为 {pb['time']}，参考声部为 {mb['time']}",
                    }
                )
            if pb["rehearsals"] != mb["rehearsals"]:
                issues.append(
                    {
                        "severity": "P0",
                        "code": "REHEARSAL_MARK_MISMATCH",
                        "part_id": pid,
                        "part_name": pname,
                        "bar": mb["bar"],
                        "detail": f"m.{mb['number']} 排练号不一致：{pname}={pb['rehearsals'] or '无'} vs 参考={mb['rehearsals'] or '无'}",
                    }
                )
            if pb["repeats"] != mb["repeats"] or pb["endings"] != mb["endings"]:
                issues.append(
                    {
                        "severity": "P0",
                        "code": "REPEAT_OR_ENDING_MISMATCH",
                        "part_id": pid,
                        "part_name": pname,
                        "bar": mb["bar"],
                        "detail": f"m.{mb['number']} 反复记号/跳房子不一致",
                    }
                )
            if mb["has_fermata"] and not pb["has_fermata"]:
                issues.append(
                    {
                        "severity": "P1",
                        "code": "MISSING_FERMATA",
                        "part_id": pid,
                        "part_name": pname,
                        "bar": mb["bar"],
                        "detail": f"m.{mb['number']} 缺少延长记号（Fermata），排练易抢拍",
                    }
                )
            if mb["tempos"] and not pb["tempos"]:
                issues.append(
                    {
                        "severity": "P1",
                        "code": "MISSING_TEMPO",
                        "part_id": pid,
                        "part_name": pname,
                        "bar": mb["bar"],
                        "detail": f"m.{mb['number']} 缺少速度标记 ({', '.join(mb['tempos'])})",
                    }
                )
            if pb["beat_mismatch"] and i not in exempt_beat_bars:
                issues.append(
                    {
                        "severity": "P1",
                        "code": "BEAT_SUM_MISMATCH",
                        "part_id": pid,
                        "part_name": pname,
                        "bar": mb["bar"],
                        "detail": f"m.{mb['number']} 拍数与拍号 {pb['time']} 不符",
                    }
                )
            if mb["bar_styles"] != pb["bar_styles"]:
                issues.append(
                    {
                        "severity": "P2",
                        "code": "DOUBLE_BARLINE_MISMATCH",
                        "part_id": pid,
                        "part_name": pname,
                        "bar": mb["bar"],
                        "detail": f"m.{mb['number']} 双纵线/终止线样式不一致",
                    }
                )

    p0 = sum(1 for x in issues if x["severity"] == "P0")
    p1 = sum(1 for x in issues if x["severity"] == "P1")
    p2 = sum(1 for x in issues if x["severity"] == "P2")
    clean = len(issues) == 0
    return {
        "status": "clean" if clean else "issues_found",
        "parts_audited": len(parts),
        "measures_audited": master_snap["measure_count"],
        "p0_count": p0,
        "p1_count": p1,
        "p2_count": p2,
        "total_issues": len(issues),
        "issues": issues[:200],
        "summary_zh": (
            f"全乐团 {len(parts)} 声部 × {master_snap['measure_count']} 小节结构完全一致，0 处风险。"
            if clean
            else f"已检出 {len(issues)} 处全团结构不一致（P0 致命 {p0} · P1 重要 {p1} · P2 提示 {p2}）。"
        ),
        "summary_en": (
            f"All {len(parts)} parts x {master_snap['measure_count']} bars are structurally consistent (0 issues)."
            if clean
            else f"Found {len(issues)} structural discrepancies (P0: {p0}, P1: {p1}, P2: {p2})."
        ),
    }


def _strip_ids_deep(el: etree._Element) -> None:
    for node in el.iter():
        if isinstance(node.tag, str) and "id" in node.attrib:
            del node.attrib["id"]


def _parse_div_fraction(text: str | None) -> Fraction | None:
    if not text or not text.strip():
        return None
    try:
        val = Fraction(Decimal(text.strip()))
    except (InvalidOperation, ValueError):
        return None
    return val if val > 0 else None


def _parse_signed_fraction(text: str | None) -> Fraction | None:
    if not text or not text.strip():
        return None
    try:
        return Fraction(Decimal(text.strip()))
    except (InvalidOperation, ValueError):
        return None


def _measure_open_and_exit_div(measure: etree._Element, carry_div: Fraction) -> tuple[Fraction, Fraction]:
    """Return `(opening_div, exit_div)` as exact positive Fractions (B12)."""
    cur = carry_div if carry_div > 0 else Fraction(1)
    saw_event = False
    open_div = cur
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_div_fraction(ch.findtext("divisions"))
            if dv is not None:
                cur = dv
                if not saw_event:
                    open_div = cur
        elif ch.tag in ("note", "backup", "forward"):
            if not saw_event:
                open_div = cur
                saw_event = True
    return open_div, cur


def _format_offset_ticks(onset_q: Fraction, target_div: Fraction | int) -> str:
    """Format MusicXML `<offset>` ticks as exact non-scientific decimal (B25)."""
    from symscore.ops import _format_num_frac

    return _format_num_frac(onset_q * Fraction(target_div))


_TEMPO_WORDS_RE = re.compile(
    r"(?<!\w)(?:allegro|allegretto|adagio|adagietto|andante|andantino|presto|prestissimo|vivace|vivo|"
    r"largo|larghetto|lento|moderato|grave|maestoso|scherzo|scherzando|menuetto|"
    r"rit\.?|ritard\.?|ritardando|rall\.?|rallentando|accel\.?|accelerando|"
    r"a\s+tempo|tempo\s+(?:i|1|primo)|pi[uù]\s+mosso|meno\s+mosso|stringendo|allargando|"
    r"doppio\s+movimento|l['’]istesso|attacca(?:\s+subito)?|segue\s+subito|"
    r"subito\s+(?:pi[uù]\s+mosso|meno\s+mosso|allegro|allegretto|adagio|andante|presto|vivo|vivace|lento|largo|moderato|mosso)|"
    r"lebhaft|langsam|schnell|ruhig|bewegt|m[aä][sß]ig|feurig|rasch|breit|pesante|animato|tranquillo|rubato|cadenza|"
    r"tr[èe]s\s+vif|vif|lent|mod[ée]r[ée])(?!\w)"
    r"|快板|小快板|慢板|行板|广板|急板|庄板|中板|渐慢|渐快|回原速|原速",
    re.IGNORECASE,
)
_NEG_ATTACCA_DIR_RE = re.compile(r"\b(?:non|not|no|senza|without)\s+(?:attacca|segue)\b", re.IGNORECASE)


def _is_tempo_words_text(text: str | None) -> bool:
    txt = (text or "").strip()
    if not txt or txt.startswith("GSCORE_UNCERTAIN:") or _NEG_ATTACCA_DIR_RE.search(txt):
        return False
    return bool(_TEMPO_WORDS_RE.search(txt))


def _is_tempo_direction(ch: etree._Element) -> bool:
    """Return True if a `<direction>` conveys tempo/metronome/agogic change (B10c/B27 safe)."""
    if ch.find(".//metronome") is not None or any((s.get("tempo") or "").strip() for s in ch.findall("./sound")):
        return True
    words_list = [(w.text or "").strip() for w in ch.findall("./direction-type/words") if (w.text or "").strip()]
    if not words_list:
        return False
    joined = " ".join(words_list)
    if _NEG_ATTACCA_DIR_RE.search(joined):
        return False
    return _is_tempo_words_text(joined) or any(_is_tempo_words_text(w) for w in words_list)


def _quantize_onset_for_div(onset_q: Fraction, target_div: Fraction) -> Fraction:
    """Quantize an onset to the exact decimal representable at `target_div` for idempotent sync comparisons (B12/B25)."""
    if onset_q <= 0:
        return Fraction(0)
    txt = _format_offset_ticks(onset_q, target_div)
    parsed = _parse_signed_fraction(txt)
    if parsed is None:
        return onset_q
    return parsed / target_div


def _collect_note_fermata_onsets(
    measure: etree._Element, start_div: Fraction | int, *, include_grace: bool = False
) -> tuple[list[Fraction], Fraction]:
    """Return `(onsets, exit_div)` for non-cue notes carrying `<fermata>` (advancing clock across cue notes, mapping chord notes — B12/B24)."""
    cur_div = Fraction(start_div) if Fraction(start_div) > 0 else Fraction(1)
    cur_t = Fraction(0)
    last_primary_onset = Fraction(0)
    onsets: list[Fraction] = []
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_div_fraction(ch.findtext("divisions"))
            if dv is not None:
                cur_div = dv
        elif ch.tag == "backup":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - df / cur_div)
        elif ch.tag == "forward":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t += df / cur_div
        elif ch.tag == "note":
            is_ch = ch.find("chord") is not None
            is_gr = ch.find("grace") is not None
            is_cue = ch.find("cue") is not None
            note_onset = last_primary_onset if is_ch else cur_t
            if not is_cue and (include_grace or not is_gr) and ch.find("./notations/fermata") is not None:
                if note_onset not in onsets:
                    onsets.append(note_onset)
            if not is_gr and not is_ch:
                last_primary_onset = cur_t
                df = _parse_div_fraction(ch.findtext("duration"))
                if df is not None:
                    cur_t += df / cur_div
    return onsets, cur_div


def _collect_primary_note_onsets(
    measure: etree._Element, start_div: Fraction | int
) -> tuple[list[tuple[Fraction, etree._Element]], Fraction]:
    """Return `([(onset_q, note_el)], exit_div)` for primary notes/rests, always advancing clock on inline cue notes (B12/B24)."""
    cur_div = Fraction(start_div) if Fraction(start_div) > 0 else Fraction(1)
    cur_t = Fraction(0)
    out: list[tuple[Fraction, etree._Element]] = []
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_div_fraction(ch.findtext("divisions"))
            if dv is not None:
                cur_div = dv
        elif ch.tag == "backup":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - df / cur_div)
        elif ch.tag == "forward":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t += df / cur_div
        elif ch.tag == "note":
            is_ch = ch.find("chord") is not None
            is_gr = ch.find("grace") is not None
            is_cue = ch.find("cue") is not None
            if not is_cue and not is_ch and not is_gr:
                out.append((cur_t, ch))
            if not is_ch and not is_gr:
                df = _parse_div_fraction(ch.findtext("duration"))
                if df is not None:
                    cur_t += df / cur_div
    return out, cur_div


def _collect_measure_time_events(
    measure: etree._Element, start_div: Fraction | int
) -> tuple[list[tuple[Fraction, str, str, etree._Element]], Fraction]:
    """Collect `(onset_q, staff_num_or_empty, meter_label, time_el)` for every `<attributes><time>` in `measure` (B13a)."""
    cur_div = Fraction(start_div) if Fraction(start_div) > 0 else Fraction(1)
    cur_t = Fraction(0)
    events: list[tuple[Fraction, str, str, etree._Element]] = []
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_div_fraction(ch.findtext("divisions"))
            if dv is not None:
                cur_div = dv
            for t_el in ch.findall("./time"):
                if t_el.find("senza-misura") is not None:
                    lbl = "senza-misura"
                else:
                    try:
                        lbl, _ = read_meter(t_el)
                    except ValueError:
                        lbl = etree.tostring(t_el, encoding="unicode")
                events.append((cur_t, (t_el.get("number") or "").strip(), lbl, t_el))
        elif ch.tag == "backup":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - df / cur_div)
        elif ch.tag == "forward":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t += df / cur_div
        elif ch.tag == "note":
            if ch.find("grace") is None and ch.find("chord") is None:
                df = _parse_div_fraction(ch.findtext("duration"))
                if df is not None:
                    cur_t += df / cur_div
    return events, cur_div


def _collect_measure_rehearsal_events(
    measure: etree._Element, start_div: Fraction | int
) -> tuple[list[tuple[Fraction, str]], Fraction]:
    """Scan a measure in chronological stream order for `<rehearsal>` marks with exact quarter-beat onset (B14)."""
    cur_div = Fraction(start_div) if Fraction(start_div) > 0 else Fraction(1)
    cur_t = Fraction(0)
    events: list[tuple[Fraction, str]] = []
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_div_fraction(ch.findtext("divisions"))
            if dv is not None:
                cur_div = dv
        elif ch.tag == "backup":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - df / cur_div)
        elif ch.tag == "forward":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t += df / cur_div
        elif ch.tag == "note":
            if ch.find("grace") is None and ch.find("chord") is None:
                df = _parse_div_fraction(ch.findtext("duration"))
                if df is not None:
                    cur_t += df / cur_div
        elif ch.tag == "direction":
            rehs = [(r.text or "").strip() for r in ch.findall("./direction-type/rehearsal") if (r.text or "").strip()]
            if rehs:
                onset = cur_t
                off_f = _parse_signed_fraction(ch.findtext("./offset"))
                if off_f is not None:
                    onset = max(Fraction(0), cur_t + off_f / cur_div)
                for lbl in rehs:
                    events.append((onset, lbl))
    return events, cur_div


def _collect_measure_tempo_events(
    measure: etree._Element, start_div: Fraction | int
) -> tuple[list[tuple[Fraction, str, etree._Element, Fraction, Fraction]], Fraction]:
    """Scan a measure in chronological stream order for tempo `<direction>`s and `<sound tempo>`s, returning
    `(visual_onset, kind, el, base_stream_cur_t, event_div)` so mid-bar divisions changes stay exact (B10a/B12)."""
    cur_div = Fraction(start_div) if Fraction(start_div) > 0 else Fraction(1)
    cur_t = Fraction(0)
    events: list[tuple[Fraction, str, etree._Element, Fraction, Fraction]] = []
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_div_fraction(ch.findtext("divisions"))
            if dv is not None:
                cur_div = dv
        elif ch.tag == "backup":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - df / cur_div)
        elif ch.tag == "forward":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t += df / cur_div
        elif ch.tag == "note":
            if ch.find("grace") is None and ch.find("chord") is None:
                df = _parse_div_fraction(ch.findtext("duration"))
                if df is not None:
                    cur_t += df / cur_div
        elif ch.tag == "direction":
            if _is_tempo_direction(ch):
                vis_onset = cur_t
                off_f = _parse_signed_fraction(ch.findtext("./offset"))
                if off_f is not None:
                    vis_onset = max(Fraction(0), cur_t + off_f / cur_div)
                events.append((vis_onset, "direction", ch, cur_t, cur_div))
        elif ch.tag == "sound" and (ch.get("tempo") or "").strip():
            snd_onset = cur_t
            off_f = _parse_signed_fraction(ch.findtext("./offset"))
            if off_f is not None:
                snd_onset = max(Fraction(0), cur_t + off_f / cur_div)
            events.append((snd_onset, "sound", ch, cur_t, cur_div))
    return events, cur_div


def _sound_effective_onset(
    snd_el: etree._Element,
    parent_dir: etree._Element | None,
    base_cur_t: Fraction,
    src_div: Fraction,
) -> Fraction:
    """Resolve exact playback onset of `<sound>`, prioritizing `<sound><offset>` over `<direction><offset sound='yes'>` (B10a)."""
    snd_off_f = _parse_signed_fraction(snd_el.findtext("./offset"))
    if snd_off_f is not None:
        return max(Fraction(0), base_cur_t + snd_off_f / src_div)
    if parent_dir is not None:
        dir_off_el = parent_dir.find("./offset")
        if dir_off_el is not None and (dir_off_el.get("sound") or "").strip().lower() == "yes":
            dir_off_f = _parse_signed_fraction(dir_off_el.text)
            if dir_off_f is not None:
                return max(Fraction(0), base_cur_t + dir_off_f / src_div)
    return base_cur_t


def _make_clean_tempo_sound(
    tempo_val: str,
    onset_q: Fraction,
    target_open_div: Fraction,
    *,
    time_only: str = "",
) -> etree._Element:
    """Create an XSD-safe standalone `<sound tempo=...>` preserving `time-only` without part IDREFs (B09/B10b)."""
    sc = etree.Element("sound")
    sc.set("tempo", tempo_val)
    if time_only:
        sc.set("time-only", time_only)
    if onset_q > 0:
        off_el = etree.SubElement(sc, "offset")
        off_el.text = _format_offset_ticks(onset_q, target_open_div)
    return sc


def _build_safe_tempo_clone(
    src_el: etree._Element,
    vis_onset_q: Fraction,
    base_cur_t: Fraction,
    src_div: Fraction,
    target_open_div: Fraction,
    *,
    need_metronome: bool,
    existing_sound_keys: set[tuple[Fraction, str]],
    existing_words_norm: set[str],
) -> tuple[etree._Element | None, list[etree._Element], bool, list[tuple[Fraction, str]], list[str]]:
    """Clone ONLY tempo-relevant children, honoring separate visual vs sound offsets & `time-only` (B09/B10a/B10b/B17)."""
    dc = etree.Element("direction")
    for attr_k in ("placement", "directive"):
        if attr_k in src_el.attrib:
            dc.set(attr_k, src_el.attrib[attr_k])

    added_metro = False
    added_words: list[str] = []
    raw_words = [
        (w.text or "").strip()
        for w in src_el.findall("./direction-type/words")
        if (w.text or "").strip() and not (w.text or "").strip().startswith("GSCORE_UNCERTAIN:")
    ]
    joined_words = " ".join(raw_words)
    norm_joined = re.sub(r"\s+", " ", joined_words.lower()).strip()
    is_tempo_phrase = bool(joined_words) and not _NEG_ATTACCA_DIR_RE.search(joined_words) and _is_tempo_words_text(joined_words)
    copy_phrase_words = is_tempo_phrase and norm_joined not in existing_words_norm

    for dt in src_el.findall("./direction-type"):
        new_dt = etree.Element("direction-type")
        for sub in dt:
            if not isinstance(sub.tag, str):
                continue
            if sub.tag == "metronome" and need_metronome:
                mc = copy.deepcopy(sub)
                _strip_ids_deep(mc)
                new_dt.append(mc)
                added_metro = True
            elif sub.tag == "words" and copy_phrase_words and not (sub.text or "").strip().startswith("GSCORE_UNCERTAIN:"):
                # B10c/B27: Copy ALL <words> of a multi-segment tempo phrase together (e.g. "non troppo" + "allegro", "segue" + "subito")!
                wc = copy.deepcopy(sub)
                _strip_ids_deep(wc)
                new_dt.append(wc)
        if len(new_dt) > 0:
            dc.append(new_dt)
    if copy_phrase_words and bool(dc.findall("./direction-type/words")):
        added_words.append(norm_joined)

    # Resolve each <sound tempo=...> with its true playback onset & time-only attribute (B10a/B10b)
    inline_sounds: list[tuple[str, str]] = []
    standalone_sounds: list[etree._Element] = []
    added_sound_keys: list[tuple[Fraction, str]] = []
    vis_q = _quantize_onset_for_div(vis_onset_q, target_open_div)
    src_off = src_el.find("./offset")
    explicit_no = src_off is not None and (src_off.get("sound") or "").strip().lower() == "no"

    for snd in src_el.findall("./sound"):
        tv = (snd.get("tempo") or "").strip()
        if not tv:
            continue
        to_val = (snd.get("time-only") or "").strip()
        snd_onset = _sound_effective_onset(snd, src_el, base_cur_t, src_div)
        snd_q = _quantize_onset_for_div(snd_onset, target_open_div)
        skey = (snd_q, to_val)
        if skey in existing_sound_keys or skey in added_sound_keys:
            continue
        added_sound_keys.append(skey)
        # Attach inside <direction> ONLY when direction has visual <direction-type>, playback onset matches visual onset, and no second sound
        if len(dc) > 0 and not inline_sounds and snd_q == vis_q and (vis_q == 0 or not explicit_no):
            inline_sounds.append((tv, to_val))
        else:
            standalone_sounds.append(_make_clean_tempo_sound(tv, snd_onset, target_open_div, time_only=to_val))

    if len(dc) > 0:
        if vis_onset_q > 0:
            off_el = etree.SubElement(dc, "offset")
            off_el.text = _format_offset_ticks(vis_onset_q, target_open_div)
            if inline_sounds and not explicit_no:
                off_el.set("sound", "yes")
        if src_el.find("./staff") is not None:
            st_el = etree.SubElement(dc, "staff")
            st_el.text = "1"
        for tv, to_val in inline_sounds:
            snd_el = etree.SubElement(dc, "sound")
            snd_el.set("tempo", tv)
            if to_val:
                snd_el.set("time-only", to_val)
        return dc, standalone_sounds, added_metro, added_sound_keys, added_words

    if standalone_sounds:
        return None, standalone_sounds, False, added_sound_keys, []
    return None, [], False, [], []


_BARLINE_ORDER = (
    "bar-style",
    "footnote",
    "level",
    "wavy-line",
    "segno",
    "coda",
    "fermata",
    "ending",
    "repeat",
)


def _header_insert_index(measure: etree._Element) -> int:
    """Return cursor==0 insertion index strictly AFTER ALL onset-0 `<print>`/`<attributes>`/left `<barline>` (B10a/B12)."""
    idx = 0
    for i, ch in enumerate(list(measure)):
        if ch.tag in ("note", "backup", "forward"):
            break
        if ch.tag in ("print", "attributes") or (
            ch.tag == "barline" and (ch.get("location") or "").strip().lower() == "left"
        ):
            idx = i + 1
    return idx


def _first_opening_attributes(measure: etree._Element) -> etree._Element | None:
    """Return the first `<attributes>` strictly BEFORE the first `<note>/<backup>/<forward>`, or None (B13a-OPEN)."""
    for ch in measure:
        if ch.tag in ("note", "backup", "forward"):
            return None
        if ch.tag == "attributes":
            return ch
    return None


def _find_exact_stream_onset_index(measure: etree._Element, in_div: Fraction, target_onset: Fraction) -> int | None:
    """Return the XML child index in `measure` whose musical cursor equals `target_onset`, or None if no exact boundary exists (B13a/B26-MID)."""
    if target_onset <= 0:
        return _header_insert_index(measure)
    children = list(measure)

    def _skip_chord_siblings(pos: int) -> int:
        while pos < len(children) and children[pos].tag == "note" and children[pos].find("chord") is not None:
            pos += 1
        return pos

    cur_div = in_div if in_div > 0 else Fraction(1)
    cur_t = Fraction(0)
    for idx, ch in enumerate(children):
        if not isinstance(ch.tag, str):
            continue
        if ch.tag in ("note", "backup", "forward", "barline", "attributes") and not (
            ch.tag == "note" and ch.find("chord") is not None
        ):
            if cur_t == target_onset:
                return idx
        if ch.tag == "attributes":
            dv = _parse_div_fraction(ch.findtext("divisions"))
            if dv is not None:
                cur_div = dv
        elif ch.tag == "backup":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - df / cur_div)
                if cur_t == target_onset:
                    return _skip_chord_siblings(idx + 1)
        elif ch.tag == "forward":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t += df / cur_div
                if cur_t == target_onset:
                    return _skip_chord_siblings(idx + 1)
        elif ch.tag == "note":
            if ch.find("grace") is None and ch.find("chord") is None:
                df = _parse_div_fraction(ch.findtext("duration"))
                if df is not None:
                    cur_t += df / cur_div
                    if cur_t == target_onset:
                        return _skip_chord_siblings(idx + 1)
    return None


def _insert_element_at_exact_onset(
    measure: etree._Element,
    in_div: Fraction,
    open_div: Fraction,
    target_onset: Fraction,
    el: etree._Element,
) -> None:
    """Insert `el` at EXACT `target_onset`; if no stream boundary matches, anchor with zero-voice `<forward>/<backup>` at cursor 0 (B13a/B26-MID)."""
    exact = _find_exact_stream_onset_index(measure, in_div, target_onset)
    if exact is not None:
        measure.insert(exact, el)
        return
    # No existing boundary at `target_onset` (e.g. single whole note 0..4 with mid-bar mark at beat 2):
    # Insert `<forward>ticks</forward><el/><backup>ticks</backup>` at cursor==0 (active_voice=None -> XSD & validator clean & idempotent!)
    ins_h = _header_insert_index(measure)
    ticks_str = _format_offset_ticks(target_onset, open_div)
    fwd = etree.Element("forward")
    etree.SubElement(fwd, "duration").text = ticks_str
    bkp = etree.Element("backup")
    etree.SubElement(bkp, "duration").text = ticks_str
    measure.insert(ins_h, fwd)
    measure.insert(ins_h + 1, el)
    measure.insert(ins_h + 2, bkp)


def _collect_measure_barline_events(measure: etree._Element, start_div: Fraction) -> list[tuple[Fraction, str, etree._Element]]:
    """Collect `(onset_q, location, barline_el)` tracking musical cursor for `location='middle'` barlines (B26-MID)."""
    cur_div = start_div if start_div > 0 else Fraction(1)
    cur_t = Fraction(0)
    events: list[tuple[Fraction, str, etree._Element]] = []
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_div_fraction(ch.findtext("divisions"))
            if dv is not None:
                cur_div = dv
        elif ch.tag == "backup":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t = max(Fraction(0), cur_t - df / cur_div)
        elif ch.tag == "forward":
            df = _parse_div_fraction(ch.findtext("duration"))
            if df is not None:
                cur_t += df / cur_div
        elif ch.tag == "note":
            if ch.find("grace") is None and ch.find("chord") is None:
                df = _parse_div_fraction(ch.findtext("duration"))
                if df is not None:
                    cur_t += df / cur_div
        elif ch.tag == "barline":
            loc = (ch.get("location") or "right").strip().lower()
            events.append((cur_t if loc == "middle" else Fraction(0), loc, ch))
    return events


def _barline_child_norm_sig(el: etree._Element) -> str:
    cp = copy.deepcopy(el)
    _strip_ids_deep(cp)
    cp.tail = None
    for sub in cp.iter():
        if sub.text is not None:
            sub.text = sub.text.strip() or None
        if sub.tail is not None:
            sub.tail = None
    return etree.tostring(cp, encoding="unicode")


def _merge_single_barline_xsd_safe(existing: etree._Element, mb: etree._Element) -> bool:
    """Merge missing barline children & navigation attrs from `mb` into `existing` honoring MusicXML 4.0 XSD order & maxOccurs (B26/B26-NAV)."""
    changed = False
    for nav_attr in ("segno", "coda", "divisions"):
        mv = (mb.get(nav_attr) or "").strip()
        if mv and not (existing.get(nav_attr) or "").strip():
            existing.set(nav_attr, mv)
            changed = True
    m_bs = mb.find("./bar-style")
    if m_bs is not None and existing.find("./bar-style") is None:
        bs_cp = copy.deepcopy(m_bs)
        _strip_ids_deep(bs_cp)
        bs_cp.tail = None
        _insert_ordered(existing, bs_cp, _BARLINE_ORDER)
        changed = True
    for tag, max_cap in (("wavy-line", 1), ("segno", 1), ("coda", 1), ("fermata", 2), ("ending", 1), ("repeat", 1)):
        ex_list = list(existing.findall(f"./{tag}"))
        ex_sigs = {_barline_child_norm_sig(e) for e in ex_list}
        for m_sub in mb.findall(f"./{tag}"):
            if len(ex_list) >= max_cap:
                break
            msig = _barline_child_norm_sig(m_sub)
            if msig not in ex_sigs:
                sc = copy.deepcopy(m_sub)
                _strip_ids_deep(sc)
                sc.tail = None
                _insert_ordered(existing, sc, _BARLINE_ORDER)
                ex_list.append(sc)
                ex_sigs.add(msig)
                changed = True
    return changed


def _merge_barlines_preserving_part_only(
    pm: etree._Element,
    m_bl_events: list[tuple[Fraction, str, etree._Element]],
    p_in_div: Fraction,
    p_open_div: Fraction,
) -> bool:
    """Merge master barlines into `pm` by location & onset, preserving part-only barlines & XSD 4.0 compliance (B26/B26-MID/B26-NAV)."""
    changed = False
    p_events = _collect_measure_barline_events(pm, p_in_div)
    p_by_loc: dict[str, etree._Element] = {}
    p_mid_by_onset: dict[Fraction, etree._Element] = {}
    for poq, ploc, pb in p_events:
        if ploc == "middle":
            p_mid_by_onset.setdefault(poq, pb)
        else:
            p_by_loc.setdefault(ploc, pb)
    for moq, loc, mb in m_bl_events:
        existing = p_mid_by_onset.get(moq) if loc == "middle" else p_by_loc.get(loc)
        if existing is None:
            bc = copy.deepcopy(mb)
            _strip_ids_deep(bc)
            bc.tail = None
            if loc == "left":
                pm.insert(0, bc)
                p_by_loc["left"] = bc
            elif loc == "middle":
                _insert_element_at_exact_onset(pm, p_in_div, p_open_div, moq, bc)
                p_mid_by_onset[moq] = bc
            else:
                pm.append(bc)
                p_by_loc[loc] = bc
            changed = True
        else:
            if _merge_single_barline_xsd_safe(existing, mb):
                changed = True
    return changed


def _sync_structural_marks_tree(
    root: etree._Element,
    *,
    preserve_part_only_rehearsals: bool = False,
) -> dict:
    """In-place tree implementation of `sync_structural_marks`."""
    from collections import Counter

    parts = root.findall("./part")
    if len(parts) < 2:
        return {"parts_synced": 0, "fixes_applied": 0}

    master_m = parts[0].findall("./measure")
    master_tempo_bars: list[list[tuple[Fraction, str, etree._Element, Fraction, Fraction]]] = []
    master_ferm_onsets: list[list[Fraction]] = []
    master_reh_bars: list[list[tuple[Fraction, str]]] = []
    master_time_bars: list[list[tuple[Fraction, str, str, etree._Element]]] = []
    master_barline_bars: list[list[tuple[Fraction, str, etree._Element]]] = []
    m_div = Fraction(1)
    for mm in master_m:
        ev, m_exit_d = _collect_measure_tempo_events(mm, m_div)
        master_tempo_bars.append(ev)
        ferms, _ = _collect_note_fermata_onsets(mm, m_div)
        master_ferm_onsets.append(ferms)
        rehs, _ = _collect_measure_rehearsal_events(mm, m_div)
        master_reh_bars.append(rehs)
        times_m, _ = _collect_measure_time_events(mm, m_div)
        master_time_bars.append(times_m)
        master_barline_bars.append(_collect_measure_barline_events(mm, m_div))
        m_div = m_exit_d
    fixes = 0

    for p in parts[1:]:
        p_m = p.findall("./measure")
        n_cmp = min(len(master_m), len(p_m))
        m_cur_time: str | None = None
        p_carry_div = Fraction(1)
        for i in range(n_cmp):
            mm = master_m[i]
            pm = p_m[i]
            p_in_div = p_carry_div
            p_open_div, p_exit_div = _measure_open_and_exit_div(pm, p_in_div)
            p_carry_div = p_exit_div

            # 1. Rehearsal marks in chronological onset order with rescaled <offset> ALWAYS at cursor=0 header (B14a/B14b/B14c/D01)
            m_rehs = master_reh_bars[i]
            p_rehs, _ = _collect_measure_rehearsal_events(pm, p_in_div)
            if preserve_part_only_rehearsals:
                if m_rehs:
                    p_reh_q_counts = Counter((_quantize_onset_for_div(oq, p_open_div), lbl) for oq, lbl in p_rehs)
                    missing_rehs: list[tuple[Fraction, str]] = []
                    for oq, lbl in m_rehs:
                        k = (_quantize_onset_for_div(oq, p_open_div), lbl)
                        if p_reh_q_counts[k] > 0:
                            p_reh_q_counts[k] -= 1
                        else:
                            missing_rehs.append((oq, lbl))
                    if missing_rehs:
                        # B14b: ONLY insert strictly BEFORE the first <note>/<backup>/<forward> (cursor==0) so <offset> stays exact!
                        first_ev_idx = next(
                            (idx_c for idx_c, ch_c in enumerate(list(pm)) if ch_c.tag in ("note", "backup", "forward")),
                            len(pm),
                        )
                        base_ins = _header_insert_index(pm)
                        header_reh_dirs: list[tuple[Fraction, etree._Element]] = []
                        for idx_c in range(base_ins, first_ev_idx):
                            ch_c = pm[idx_c]
                            if ch_c.tag == "direction" and ch_c.find("./direction-type/rehearsal") is not None:
                                off_f = _parse_signed_fraction(ch_c.findtext("./offset"))
                                d_oq = max(Fraction(0), off_f / p_open_div) if off_f is not None else Fraction(0)
                                header_reh_dirs.append((d_oq, ch_c))
                        for oq, lbl in sorted(missing_rehs, key=lambda x: x[0]):
                            r_dir = _make_rehearsal_direction(lbl)
                            if oq > 0:
                                off_el = etree.SubElement(r_dir, "offset")
                                off_el.text = _format_offset_ticks(oq, p_open_div)
                            ins_idx = base_ins
                            for ex_oq, ex_el in header_reh_dirs:
                                if ex_oq <= oq and ex_el.getparent() is pm:
                                    ins_idx = max(ins_idx, list(pm).index(ex_el) + 1)
                            pm.insert(ins_idx, r_dir)
                            header_reh_dirs.append((oq, r_dir))
                            fixes += 1
            elif m_rehs != p_rehs:
                _strip_rehearsal_directions(pm)
                ins_r = _header_insert_index(pm)
                for oq, lbl in m_rehs:
                    r_dir = _make_rehearsal_direction(lbl)
                    if oq > 0:
                        off_el = etree.SubElement(r_dir, "offset")
                        off_el.text = _format_offset_ticks(oq, p_open_div)
                    pm.insert(ins_r, r_dir)
                    ins_r += 1
                fixes += 1

            # 2. Time signatures per exact (onset, staff, label) multiset inserted at true stream onset (B13a/B13b/B13a-OPEN/D08)
            m_time_ev = master_time_bars[i]
            p_time_ev, _ = _collect_measure_time_events(pm, p_in_div)
            if m_time_ev:
                m_cur_time = m_time_ev[-1][2]
                m_counter = Counter((oq, stf, lbl) for oq, stf, lbl, _ in m_time_ev)
                p_counter = Counter((oq, stf, lbl) for oq, stf, lbl, _ in p_time_ev)
                if m_counter != p_counter:
                    # Keep up to m_counter[key] existing matching <time> elements, remove surplus/conflicting ones
                    keep_budget = Counter(m_counter)
                    kept_counts: Counter[tuple[Fraction, str, str]] = Counter()
                    for poq, pstf, plbl, ptel in p_time_ev:
                        k = (poq, pstf, plbl)
                        if keep_budget[k] > 0:
                            keep_budget[k] -= 1
                            kept_counts[k] += 1
                        else:
                            pt_parent = ptel.getparent()
                            if pt_parent is not None:
                                pt_parent.remove(ptel)
                                if len(pt_parent) == 0 and pt_parent.getparent() is not None:
                                    pt_parent.getparent().remove(pt_parent)
                    # Insert missing master <time> elements at their exact musical onset (B13a + B13b!)
                    need_budget = m_counter - kept_counts
                    for moq, mstf, mlbl, mtel in m_time_ev:
                        k = (moq, mstf, mlbl)
                        if need_budget[k] <= 0:
                            continue
                        need_budget[k] -= 1
                        tc = copy.deepcopy(mtel)
                        _strip_ids_deep(tc)
                        if moq == 0:
                            attrs = _first_opening_attributes(pm)
                            if attrs is None:
                                attrs = etree.Element("attributes")
                                idx = 0
                                for c_i, ch_o in enumerate(list(pm)):
                                    if ch_o.tag == "print" or (
                                        ch_o.tag == "barline" and (ch_o.get("location") or "").strip().lower() == "left"
                                    ):
                                        idx = c_i + 1
                                    else:
                                        break
                                pm.insert(idx, attrs)
                            _insert_ordered(attrs, tc, _ATTR_ORDER)
                        else:
                            mid_a = etree.Element("attributes")
                            mid_a.append(tc)
                            _insert_element_at_exact_onset(pm, p_in_div, p_open_div, moq, mid_a)
                    fixes += 1
            elif p_time_ev and m_cur_time is not None:
                removed_any_t = False
                for _poq, _pstf, plbl, ptel in p_time_ev:
                    if plbl != m_cur_time:
                        pt_parent = ptel.getparent()
                        if pt_parent is not None:
                            pt_parent.remove(ptel)
                            if len(pt_parent) == 0 and pt_parent.getparent() is not None:
                                pt_parent.getparent().remove(pt_parent)
                        removed_any_t = True
                if removed_any_t:
                    fixes += 1

            # 3. Missing note fermata (idempotent per-onset matching checking chord-inclusive `p_existing_set` — B11/B12/B24)
            m_ferms = master_ferm_onsets[i]
            if m_ferms:
                p_existing_ferms, _ = _collect_note_fermata_onsets(pm, p_in_div, include_grace=False)
                p_existing_set = set(p_existing_ferms)
                missing_ferms = [fo for fo in m_ferms if fo not in p_existing_set]
                if missing_ferms:
                    p_prim, _ = _collect_primary_note_onsets(pm, p_in_div)
                    if p_prim:
                        for f_onset in missing_ferms:
                            best_idx = min(range(len(p_prim)), key=lambda idx: (abs(p_prim[idx][0] - f_onset), idx))
                            best_onset, best_note = p_prim[best_idx]
                            if best_onset not in p_existing_set and best_note.find("./notations/fermata") is None:
                                _add_fermata_ordered(best_note)
                                p_existing_set.add(best_onset)
                                fixes += 1

            # 4. Missing tempo / metronome / text-only orchestral tempo / direct <sound tempo=...> (B09/B10a/B10b/B10c/B12/B17/B25)
            m_tempo_ev = master_tempo_bars[i]
            if m_tempo_ev:
                p_tempo_ev, _ = _collect_measure_tempo_events(pm, p_in_div)
                p_sound_keys: set[tuple[Fraction, str]] = set()
                p_metro_onsets: set[Fraction] = set()
                p_words_by_onset: dict[Fraction, set[str]] = {}
                for poq, pkind, pel, p_base_t, p_ev_div in p_tempo_ev:
                    pq = _quantize_onset_for_div(poq, p_open_div)
                    if pkind == "sound":
                        p_sound_keys.add((pq, (pel.get("time-only") or "").strip()))
                    else:
                        for s_el in pel.findall("./sound"):
                            if (s_el.get("tempo") or "").strip():
                                s_eff = _sound_effective_onset(s_el, pel, p_base_t, p_ev_div)
                                p_sound_keys.add((_quantize_onset_for_div(s_eff, p_open_div), (s_el.get("time-only") or "").strip()))
                        if pel.find("./direction-type/metronome") is not None:
                            p_metro_onsets.add(pq)
                        p_raw_ws = [
                            (pw.text or "").strip()
                            for pw in pel.findall("./direction-type/words")
                            if (pw.text or "").strip() and not (pw.text or "").strip().startswith("GSCORE_UNCERTAIN:")
                        ]
                        if p_raw_ws:
                            p_joined = " ".join(p_raw_ws)
                            if _is_tempo_words_text(p_joined):
                                p_words_by_onset.setdefault(pq, set()).add(re.sub(r"\s+", " ", p_joined.lower()).strip())

                ins_pos = _header_insert_index(pm)
                for onset_q, ev_kind, src_el, m_base_t, m_ev_div in m_tempo_ev:
                    mq = _quantize_onset_for_div(onset_q, p_open_div)
                    if ev_kind == "direction":
                        dc, standalones, added_m, added_skeys, added_ws = _build_safe_tempo_clone(
                            src_el,
                            onset_q,
                            m_base_t,
                            m_ev_div,
                            p_open_div,
                            need_metronome=(mq not in p_metro_onsets),
                            existing_sound_keys=p_sound_keys,
                            existing_words_norm=p_words_by_onset.get(mq, set()),
                        )
                        if dc is not None:
                            pm.insert(ins_pos, dc)
                            ins_pos += 1
                            fixes += 1
                        for sc in standalones:
                            pm.insert(ins_pos, sc)
                            ins_pos += 1
                            fixes += 1
                        if added_m:
                            p_metro_onsets.add(mq)
                        for sk in added_skeys:
                            p_sound_keys.add(sk)
                        if added_ws:
                            p_words_by_onset.setdefault(mq, set()).update(added_ws)
                    else:
                        to_val = (src_el.get("time-only") or "").strip()
                        skey = (mq, to_val)
                        if skey not in p_sound_keys:
                            tv = (src_el.get("tempo") or "").strip()
                            if tv:
                                sc = _make_clean_tempo_sound(tv, onset_q, p_open_div, time_only=to_val)
                                pm.insert(ins_pos, sc)
                                ins_pos += 1
                                p_sound_keys.add(skey)
                                fixes += 1

            # 5. Repeats / endings / structural barlines (onset-exact middle barlines + XSD-safe merge — B26/B26-MID/B26-NAV/D08)
            m_bl_ev = master_barline_bars[i]
            p_bl_ev = _collect_measure_barline_events(pm, p_in_div)
            m_bl_sig = [(oq, loc, _barline_child_norm_sig(el)) for oq, loc, el in m_bl_ev]
            p_bl_sig = [(oq, loc, _barline_child_norm_sig(el)) for oq, loc, el in p_bl_ev]
            if m_bl_sig != p_bl_sig:
                if preserve_part_only_rehearsals:
                    if m_bl_ev and _merge_barlines_preserving_part_only(pm, m_bl_ev, p_in_div, p_open_div):
                        fixes += 1
                else:
                    for _poq, _ploc, pb in p_bl_ev:
                        if pb.getparent() is pm:
                            pm.remove(pb)
                    for moq, loc, mb in m_bl_ev:
                        bc = copy.deepcopy(mb)
                        _strip_ids_deep(bc)
                        bc.tail = None
                        if loc == "left":
                            pm.insert(0, bc)
                        elif loc == "middle":
                            _insert_element_at_exact_onset(pm, p_in_div, p_open_div, moq, bc)
                        else:
                            pm.append(bc)
                    fixes += 1

    return {"parts_synced": len(parts) - 1, "fixes_applied": fixes}


def sync_structural_marks(xml_bytes: bytes) -> tuple[bytes, dict]:
    """Bidirectional master-part (`P1`) -> all-parts structural synchronizer (XSD-safe D01/D02/D08/B02)."""
    root = parse_musicxml(xml_bytes)
    meta = _sync_structural_marks_tree(root)
    return serialize_musicxml(root), meta


# ---------------------------------------------------------------------------
# 3. Orchestra Stage-Ready Desk Distribution PDF Kit
# ---------------------------------------------------------------------------


def _classify_string_section(part_name: str) -> str | None:
    low = (part_name or "").strip().lower()
    if any(k in low for k in ("violin i", "violin 1", "vln. i", "vln 1", "第一小提琴", "小提琴1", "小提琴 i")):
        if "ii" not in low and "2" not in low and "二" not in low:
            return "violin_1"
    if any(k in low for k in ("violin ii", "violin 2", "vln. ii", "vln 2", "第二小提琴", "小提琴2", "小提琴 ii")):
        return "violin_2"
    if any(k in low for k in ("viola", "vla", "中提琴")):
        return "viola"
    if any(k in low for k in ("cello", "violoncello", "vlc", "vc.", "大提琴")):
        return "cello"
    if any(k in low for k in ("contrabass", "double bass", "string bass", "cb.", "低音提琴", "倍大提琴")):
        return "bass"
    if "violin" in low or "小提琴" in low:
        return "violin_1"
    return None


def _desk_count_for_part(part_name: str, roster_preset: str, custom_desks: dict[str, int] | None = None) -> int:
    if custom_desks:
        for k, v in custom_desks.items():
            if k.lower() == part_name.lower():
                return max(1, min(16, int(v)))
    spec = DESK_ROSTER_PRESETS.get(roster_preset) or DESK_ROSTER_PRESETS["classical_12_10_8_8_6"]
    sec = _classify_string_section(part_name)
    if sec and sec in spec["string_desks"]:
        return max(1, int(spec["string_desks"][sec]))
    return 1


def _pdf_font(text: str) -> str:
    """Use PyMuPDF's built-in CJK font when text contains non-ASCII glyphs (Chinese titles/parts) (D09)."""
    return "china-s" if any(ord(ch) > 127 for ch in (text or "")) else "helv"


def _stamp_desk_pdf(
    src_pdf_bytes: bytes,
    *,
    work_title: str,
    part_name: str,
    desk_idx: int,
    desk_total: int,
) -> tuple[bytes, int]:
    """Stamp concert-hall desk header (`Violin I · Desk 1 / 8 (Concertmaster)`) and page footer on a part PDF."""
    doc = fitz.open(stream=src_pdf_bytes, filetype="pdf")
    try:
        total_pages = len(doc)
        role_tag = ""
        if desk_total > 1 and desk_idx == 1:
            sec = _classify_string_section(part_name)
            role_tag = " (Concertmaster)" if sec == "violin_1" else " (Principal)"
        stamp_text = (
            f"{part_name}  ·  Desk {desk_idx} / {desk_total}{role_tag}"
            if desk_total > 1
            else f"{part_name}  ·  Principal / Solo"
        )
        hdr_font = _pdf_font(stamp_text)
        for pno, page in enumerate(doc, start=1):
            rect = page.rect
            hdr_rect = fitz.Rect(rect.width * 0.30, 10, rect.width - 20, 34)
            page.insert_textbox(
                hdr_rect,
                stamp_text,
                fontsize=9.0,
                fontname=hdr_font,
                color=(0.55, 0.14, 0.12),
                align=fitz.TEXT_ALIGN_RIGHT,
            )
            ftr_text = f"{work_title}  —  {part_name} (Desk {desk_idx}/{desk_total})  ·  Page {pno} / {total_pages}"
            ftr_rect = fitz.Rect(24, rect.height - 26, rect.width - 24, rect.height - 6)
            page.insert_textbox(
                ftr_rect,
                ftr_text,
                fontsize=7.5,
                fontname=_pdf_font(ftr_text),
                color=(0.35, 0.35, 0.38),
                align=fitz.TEXT_ALIGN_CENTER,
            )
        return doc.tobytes(deflate=True), total_pages
    finally:
        doc.close()


def _make_cover_and_toc_pdf(
    *,
    work_title: str,
    composer: str,
    roster_label: str,
    paper_label: str,
    roster_rows: list[dict],
    rehearsal_index: list[tuple[str, str]],
    paper_preset: str = "b4",
) -> bytes:
    """Render an Urtext conductor cover page + desk distribution manifest + paginated full rehearsal index PDF (D09)."""
    preset = CONCERT_PAPER_PRESETS.get(paper_preset) or CONCERT_PAPER_PRESETS["b4"]
    w_pt = preset["width_mm"] * 72.0 / 25.4
    h_pt = preset["height_mm"] * 72.0 / 25.4

    doc = fitz.open()
    try:
        page = doc.new_page(width=w_pt, height=h_pt)
        page.draw_rect(fitz.Rect(36, 36, w_pt - 36, h_pt - 36), color=(0.76, 0.72, 0.65), width=0.8)
        page.draw_line(fitz.Point(54, 166), fitz.Point(w_pt - 54, 166), color=(0.58, 0.16, 0.14), width=1.4)

        page.insert_textbox(
            fitz.Rect(54, 52, w_pt - 54, 74),
            "GRACEFUL MELODY ORCHESTRA LIBRARY  ·  STAGE DISTRIBUTION KIT",
            fontsize=9.5,
            fontname="helv",
            color=(0.58, 0.16, 0.14),
            align=fitz.TEXT_ALIGN_LEFT,
        )
        title_txt = work_title or "Untitled Orchestral Score"
        page.insert_textbox(
            fitz.Rect(54, 76, w_pt - 54, 120),
            title_txt,
            fontsize=21.0,
            fontname=_pdf_font(title_txt),
            color=(0.12, 0.12, 0.14),
            align=fitz.TEXT_ALIGN_LEFT,
        )
        subtitle = f"{composer + '  ·  ' if composer else ''}{roster_label}  ·  {paper_label}"
        page.insert_textbox(
            fitz.Rect(54, 122, w_pt - 54, 162),
            subtitle,
            fontsize=9.5,
            fontname=_pdf_font(subtitle),
            color=(0.35, 0.34, 0.32),
            align=fitz.TEXT_ALIGN_LEFT,
        )

        # Desk roster table
        y = 186.0
        page.insert_text(fitz.Point(54, y), "DESK DISTRIBUTION MANIFEST", fontsize=11.0, fontname="helv", color=(0.12, 0.12, 0.14))
        y += 18.0
        col_x = [54, w_pt * 0.48, w_pt * 0.62, w_pt * 0.76]
        headers = ["Part / Instrument", "Desks", "Pages/Part", "Total Pages"]
        for hx, htxt in zip(col_x, headers):
            page.insert_text(fitz.Point(hx, y), htxt, fontsize=9.0, fontname="helv", color=(0.45, 0.42, 0.38))
        y += 6.0
        page.draw_line(fitz.Point(54, y), fitz.Point(w_pt - 54, y), color=(0.80, 0.77, 0.72), width=0.6)
        y += 15.0

        grand_desks = 0
        grand_pages = 0
        for row in roster_rows:
            if y > h_pt - 90:
                page = doc.new_page(width=w_pt, height=h_pt)
                y = 64.0
            desks = int(row["desks"])
            pp = int(row["pages_per_part"])
            tot = desks * pp
            grand_desks += desks
            grand_pages += tot
            vals = [row["part_name"][:42], str(desks), str(pp), str(tot)]
            for cx, val in zip(col_x, vals):
                page.insert_text(fitz.Point(cx, y), val, fontsize=9.5, fontname=_pdf_font(val), color=(0.15, 0.15, 0.17))
            y += 16.0

        y += 6.0
        page.draw_line(fitz.Point(54, y), fitz.Point(w_pt - 54, y), color=(0.58, 0.16, 0.14), width=0.9)
        y += 16.0
        page.insert_text(
            fitz.Point(54, y),
            f"TOTAL: {len(roster_rows)} parts  |  {grand_desks} stage desk copies  |  {grand_pages} printed pages",
            fontsize=10.0,
            fontname="helv",
            color=(0.58, 0.16, 0.14),
        )

        # Full paginated Rehearsal Mark Index (zero truncation — D09!)
        if rehearsal_index:
            y += 28.0
            if y > h_pt - 90:
                page = doc.new_page(width=w_pt, height=h_pt)
                y = 64.0
            page.insert_text(fitz.Point(54, y), "REHEARSAL MARK INDEX", fontsize=11.0, fontname="helv", color=(0.12, 0.12, 0.14))
            y += 16.0
            items_per_line = 5
            for start_i in range(0, len(rehearsal_index), items_per_line):
                if y > h_pt - 56:
                    page = doc.new_page(width=w_pt, height=h_pt)
                    y = 64.0
                chunk = rehearsal_index[start_i : start_i + items_per_line]
                line_txt = "   ·   ".join(f"[{lbl}] m.{mnum}" for lbl, mnum in chunk)
                page.insert_text(
                    fitz.Point(54, y),
                    line_txt,
                    fontsize=9.0,
                    fontname=_pdf_font(line_txt),
                    color=(0.24, 0.24, 0.26),
                )
                y += 15.0
        return doc.tobytes(deflate=True)
    finally:
        doc.close()


def _render_fallback_part_pdf(part_name: str, work_title: str, measure_count: int, paper_preset: str) -> bytes:
    """Lightweight deterministic PyMuPDF part stub used only when an external PDF renderer is not supplied."""
    preset = CONCERT_PAPER_PRESETS.get(paper_preset) or CONCERT_PAPER_PRESETS["b4"]
    w_pt = preset["width_mm"] * 72.0 / 25.4
    h_pt = preset["height_mm"] * 72.0 / 25.4
    doc = fitz.open()
    try:
        pages = max(1, (measure_count + 31) // 32)
        for pno in range(1, pages + 1):
            page = doc.new_page(width=w_pt, height=h_pt)
            if pno == 1:
                hdr_t = f"{work_title}\n{part_name}"
                page.insert_textbox(
                    fitz.Rect(48, 48, w_pt - 48, 96),
                    hdr_t,
                    fontsize=15.0,
                    fontname=_pdf_font(hdr_t),
                    color=(0.12, 0.12, 0.14),
                    align=fitz.TEXT_ALIGN_CENTER,
                )
            y0 = 124.0 if pno == 1 else 68.0
            for st in range(8):
                sy = y0 + st * 76.0
                if sy + 28 > h_pt - 48:
                    break
                for ln in range(5):
                    ly = sy + ln * 5.0
                    page.draw_line(fitz.Point(52, ly), fitz.Point(w_pt - 52, ly), color=(0.2, 0.2, 0.2), width=0.5)
        return doc.tobytes(deflate=True)
    finally:
        doc.close()


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_\u4e00-\u9fff-]+", "_", (name or "Part").strip()).strip("_")
    return cleaned[:48] or "Part"


def build_stage_desk_kit_zip(
    xml_bytes: bytes,
    *,
    roster_preset: str = "classical_12_10_8_8_6",
    paper_preset: str = "b4",
    custom_desks: dict[str, int] | None = None,
    part_pdf_renderer: Callable[[str, bytes], bytes] | None = None,
) -> tuple[bytes, dict]:
    """Build a complete Orchestra Stage-Ready Desk Distribution Print Kit (ZIP)."""
    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("Score contains no parts")

    paper_key = (paper_preset or "b4").strip().lower()
    if paper_key not in CONCERT_PAPER_PRESETS:
        raise ValueError(f"Unsupported paper_preset: {paper_preset!r}")
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise ValueError(f"Unsupported roster_preset: {roster_preset!r}")

    work_title = (
        (root.findtext("./work/work-title") or "").strip()
        or (root.findtext("./movement-title") or "").strip()
        or "Symphony Score"
    )
    composer = ""
    for cr in root.findall("./identification/creator"):
        if (cr.get("type") or "").lower() == "composer" and (cr.text or "").strip():
            composer = cr.text.strip()
            break

    # v1.0.0-beta7: Sync master structural marks (rehearsal letters, tempos, fermatas, meters, repeats)
    # onto ALL orchestral parts BEFORE slicing individual desk PDFs (preserving part-only rehearsal marks — B14)!
    if len(parts) >= 2:
        _sync_structural_marks_tree(root, preserve_part_only_rehearsals=True)

    rehearsal_index: list[tuple[str, str]] = []
    for idx, m in enumerate(parts[0].findall("./measure"), start=1):
        mnum = (m.get("number") or str(idx)).strip()
        for r in m.findall(".//rehearsal"):
            lbl = (r.text or "").strip()
            if lbl:
                rehearsal_index.append((lbl, mnum))

    roster_rows: list[dict] = []
    stamped_files: list[tuple[str, bytes]] = []
    manifest_entries: list[dict] = []
    fallback_parts: list[str] = []

    for p_idx, part in enumerate(parts, start=1):
        pid = part.get("id") or f"P{p_idx}"
        pname = _get_part_name(root, pid) or pid
        desks = _desk_count_for_part(pname, roster_key, custom_desks=custom_desks)
        m_count = len(part.findall("./measure"))

        # Build clean isolated single-part MusicXML (stripping full-score <part-group> brackets — D09!)
        single_root = copy.deepcopy(root)
        spl = single_root.find("./part-list")
        if spl is not None:
            for ch_pl in list(spl):
                if ch_pl.tag == "part-group":
                    spl.remove(ch_pl)
                elif ch_pl.tag == "score-part" and ch_pl.get("id") != pid:
                    spl.remove(ch_pl)
        for op in list(single_root.findall("./part")):
            if op.get("id") != pid:
                single_root.remove(op)
        if len(parts) >= 2:
            from symscore.ops import _release_full_score_breaks

            kept_p = single_root.find("./part")
            if kept_p is not None:
                _release_full_score_breaks(kept_p)
        single_xml = serialize_musicxml(single_root)

        base_pdf: bytes | None = None
        used_fallback = False
        if part_pdf_renderer is not None:
            try:
                base_pdf = part_pdf_renderer(pid, single_xml)
            except Exception:
                base_pdf = None
                used_fallback = True
        if not base_pdf:
            base_pdf = _render_fallback_part_pdf(pname, work_title, m_count, paper_key)
            if part_pdf_renderer is not None:
                used_fallback = True
        if used_fallback:
            fallback_parts.append(pname)

        safe_p = _safe_filename(pname)
        pages_per_part = 0
        for d_idx in range(1, desks + 1):
            stamped_bytes, n_pages = _stamp_desk_pdf(
                base_pdf,
                work_title=work_title,
                part_name=pname,
                desk_idx=d_idx,
                desk_total=desks,
            )
            pages_per_part = n_pages
            arc_name = (
                f"01_Parts_Stamped/{p_idx:02d}_{safe_p}_Desk{d_idx:02d}_of_{desks:02d}.pdf"
                if desks > 1
                else f"01_Parts_Stamped/{p_idx:02d}_{safe_p}.pdf"
            )
            stamped_files.append((arc_name, stamped_bytes))
            manifest_entries.append(
                {
                    "file": arc_name,
                    "part_id": pid,
                    "part_name": pname,
                    "desk": d_idx,
                    "desks_total": desks,
                    "pages": n_pages,
                    "fallback_stub": used_fallback,
                    "sha256": hashlib.sha256(stamped_bytes).hexdigest(),
                }
            )

        roster_rows.append(
            {
                "part_id": pid,
                "part_name": pname,
                "desks": desks,
                "pages_per_part": pages_per_part,
                "total_pages": desks * pages_per_part,
                "fallback_stub": used_fallback,
            }
        )

    cover_pdf = _make_cover_and_toc_pdf(
        work_title=work_title,
        composer=composer,
        roster_label=DESK_ROSTER_PRESETS[roster_key]["label_en"],
        paper_label=CONCERT_PAPER_PRESETS[paper_key]["label_en"],
        roster_rows=roster_rows,
        rehearsal_index=rehearsal_index,
        paper_preset=paper_key,
    )

    total_copies = sum(r["desks"] for r in roster_rows)
    total_pages = sum(r["total_pages"] for r in roster_rows)
    manifest_obj = {
        "work_title": work_title,
        "composer": composer,
        "roster_preset": roster_key,
        "paper_preset": paper_key,
        "parts_count": len(roster_rows),
        "total_desk_copies": total_copies,
        "total_printed_pages": total_pages,
        "fallback_parts": fallback_parts,
        "rehearsal_marks": [{"label": l, "measure": m} for l, m in rehearsal_index],
        "roster": roster_rows,
        "files": manifest_entries,
    }

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("00_Conductor_Desk_Roster_and_TOC.pdf", cover_pdf)
        for arc_name, data in stamped_files:
            zf.writestr(arc_name, data)
        zf.writestr("manifest.json", json.dumps(manifest_obj, indent=2, ensure_ascii=False).encode("utf-8"))

    return zbuf.getvalue(), {
        "work_title": work_title,
        "roster_preset": roster_key,
        "paper_preset": paper_key,
        "parts_count": len(roster_rows),
        "total_desk_copies": total_copies,
        "total_printed_pages": total_pages,
        "rehearsal_marks_count": len(rehearsal_index),
        "fallback_parts": fallback_parts,
        "zip_bytes": zbuf.tell(),
    }
