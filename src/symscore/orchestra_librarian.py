"""v0.7.0 Orchestral Librarian & Concertmaster Engine (Pure-Python, MusicXML 4.0 XSD Compliant).

Implements four core professional symphony orchestra workflows:
  1. `diff_score_vs_part`: Concert-pitch normalized Score-vs-Part Errata Diff catching
     bar-count, meter, running sounding key, rehearsal-mark, pitch/rhythm, tie, dynamic,
     tempo/expression, and bowing/articulation discrepancies before rehearsal.
  2. `propagate_concertmaster_bowings`: Rhythm-onset-aligned bowing, fingering, articulation,
     and non-colliding balanced slur propagation from principal to target string sections
     without ever altering target pitches, durations, or ties.
  3. `apply_vide_cut`: Traditional orchestral `Vi–de` cut marking (`mode="mark"`) or performing
     cut excision (`mode="excise"`) that preserves original printed measure numbers across the
     splice, carries forward full mid-cut attribute state (multi-staff/for-part/key/time/clef/
     divisions/transpose), and repairs ONLY ties/slurs/wedges/tuplets crossing the cut boundary.
  4. `tag_rehearsal_layer` / `strip_rehearsal_layer` / `inspect_rehearsal_layer`: Non-destructive
     Rehearsal Pencil Layer separating conductor/principal markings (`id="gm-reh-..."`) from
     clean Urtext editions for one-click Urtext vs Performance printing.
"""

from __future__ import annotations

import copy
import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

from lxml import etree

from symscore.ops import (
    _clear_multimeasure_rest_hints,
    _get_part_name,
    _is_global_direction,
    _resolve_part_ids,
    serialize_musicxml,
)
from symscore.orchestra_pro import (
    _ensure_opening_attributes,
    _parse_pos_fraction,
    _read_transpose_tuple,
)
from symscore.theory import load_theory
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml

_BASE_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_REH_PREFIX = "gm-reh-"
_VIDE_PREFIX = "gm-vide-"
_BOWING_TAGS = ("up-bow", "down-bow")
_FINGERING_TAGS = ("fingering",)
_ARTIC_TAGS = ("staccato", "accent", "strong-accent", "tenuto", "detached-legato", "staccatissimo")

# Strict MusicXML 4.0 XSD child ordering (including editorial head elements footnote & level!)
_NOTATIONS_ORDER = [
    "footnote", "level",
    "tied", "slur", "tuplet", "glissando", "slide", "ornaments", "technical",
    "articulations", "dynamics", "fermata", "arpeggiate", "non-arpeggiate",
    "accidental-mark", "other-notation",
]
_ATTR_ORDER = [
    "footnote", "level", "divisions", "key", "time", "staves",
    "part-symbol", "instruments", "clef", "staff-details", "transpose",
    "for-part", "directive", "measure-style",
]


@dataclass(frozen=True)
class ErrataItem:
    part_id: str
    part_name: str
    measure: str
    beat: str
    severity: Literal["P0", "P1", "P2"]
    category: str
    score_value: str
    part_value: str
    message: str

    def to_dict(self) -> dict:
        return {
            "part_id": self.part_id,
            "part_name": self.part_name,
            "measure": self.measure,
            "beat": self.beat,
            "severity": self.severity,
            "category": self.category,
            "score_value": self.score_value,
            "part_value": self.part_value,
            "message": self.message,
        }


@dataclass(frozen=True)
class ErrataReport:
    part_id: str
    part_name: str
    score_measures: int
    part_measures: int
    items: tuple[ErrataItem, ...]

    @property
    def counts_by_severity(self) -> dict[str, int]:
        out = {"P0": 0, "P1": 0, "P2": 0}
        for it in self.items:
            out[it.severity] = out.get(it.severity, 0) + 1
        return out

    def to_dict(self) -> dict:
        return {
            "part_id": self.part_id,
            "part_name": self.part_name,
            "score_measures": self.score_measures,
            "part_measures": self.part_measures,
            "total_issues": len(self.items),
            "counts_by_severity": self.counts_by_severity,
            "items": [it.to_dict() for it in self.items],
        }

    def to_markdown(self) -> str:
        c = self.counts_by_severity
        lines = [
            f"# 排练勘误报告 · {self.part_name} (`{self.part_id}`)",
            "",
            f"- 总谱小节数：`{self.score_measures}` ｜ 分谱小节数：`{self.part_measures}`",
            f"- 发现差异：**{len(self.items)}** 处（`P0={c['P0']}` · `P1={c['P1']}` · `P2={c['P2']}`）",
            "",
        ]
        if not self.items:
            lines.append("总谱与分谱核对完全一致，未发现差异。")
            return "\n".join(lines)
        lines.extend(
            [
                "| 级别 | 小节 | 拍位 | 类别 | 总谱 | 分谱 | 说明 |",
                "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for it in self.items:
            lines.append(
                f"| `{it.severity}` | {it.measure} | {it.beat} | `{it.category}` | "
                f"`{it.score_value}` | `{it.part_value}` | {it.message} |"
            )
        return "\n".join(lines)


def _insert_ordered(parent: etree._Element, child: etree._Element, order: list[str]) -> None:
    """Insert `child` into `parent` respecting MusicXML 4.0 XSD sequence order (skipping XML comments/PIs)."""
    rank = {tag: idx for idx, tag in enumerate(order)}
    c_rank = rank.get(child.tag, len(order))
    pos = len(parent)
    for idx, existing in enumerate(parent):
        if not isinstance(existing.tag, str):
            continue
        if rank.get(existing.tag, len(order)) > c_rank:
            pos = idx
            break
    parent.insert(pos, child)


def _ensure_notations(note: etree._Element) -> etree._Element:
    nt = note.find("./notations")
    if nt is not None:
        return nt
    nt = etree.Element("notations")
    pos = len(note)
    for idx, ch in enumerate(note):
        if isinstance(ch.tag, str) and ch.tag in ("lyric", "play", "listen"):
            pos = idx
            break
    note.insert(pos, nt)
    return nt


_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$")


def _normalize_musicxml_color(color: str) -> str:
    """Validate and uppercase color hex per MusicXML 4.0 XSD `color` pattern `#[0-9A-F]{6}([0-9A-F]{2})?` (LIB37)."""
    cleaned = (color or "").strip()
    if not _HEX_COLOR_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid MusicXML color {color!r}; expected #RRGGBB or #AARRGGBB")
    return cleaned.upper()


def _has_element_children(node: etree._Element) -> bool:
    return any(isinstance(c.tag, str) for c in node)


def _hoist_direction_sounds(direction: etree._Element, parent: etree._Element, insert_idx: int) -> int:
    """Hoist `<sound>` children into `<measure>`, preserving parent `<offset sound='yes'>` when present (LIB36)."""
    parent_off = direction.find("./offset")
    carry_off = parent_off if (parent_off is not None and (parent_off.get("sound") or "").strip().lower() == "yes") else None
    for snd in list(direction.findall("./sound")):
        direction.remove(snd)
        if carry_off is not None and snd.find("./offset") is None:
            off_copy = etree.Element("offset")
            off_copy.text = carry_off.text
            snd.append(off_copy)
        parent.insert(insert_idx, snd)
        insert_idx += 1
    return insert_idx


def _prune_empty_directions(root: etree._Element) -> None:
    """Remove any `<direction>` left with zero valid `<direction-type>` children (ignoring XML comments — LIB33/LIB36)."""
    for d in list(root.findall(".//direction")):
        for dt in list(d.findall("./direction-type")):
            if not _has_element_children(dt):
                d.remove(dt)
        if d.find("./direction-type") is None:
            parent = d.getparent()
            if parent is not None:
                _hoist_direction_sounds(d, parent, parent.index(d))
                parent.remove(d)


def _prune_empty_wrappers(root: etree._Element, tags: tuple[str, ...]) -> None:
    for tag in tags:
        if tag == "direction":
            _prune_empty_directions(root)
            continue
        for node in list(root.findall(f".//{tag}")):
            if not _has_element_children(node) and not (node.text or "").strip():
                parent = node.getparent()
                if parent is not None:
                    parent.remove(node)


def _format_beat(offset_q: Fraction) -> str:
    beat = offset_q + 1
    if beat.denominator == 1:
        return str(beat.numerator)
    return f"{float(beat):.2f}".rstrip("0").rstrip(".")


def _pitch_to_midi(pitch_el: etree._Element) -> float:
    step = (pitch_el.findtext("step") or "C").strip().upper()
    alter_txt = (pitch_el.findtext("alter") or "0").strip()
    alter = float(alter_txt) if alter_txt else 0.0
    octv = int((pitch_el.findtext("octave") or "4").strip())
    return (octv + 1) * 12 + _BASE_PC.get(step, 0) + alter


def _pitch_key(pitch_el: etree._Element) -> tuple[str, int, float]:
    step = (pitch_el.findtext("step") or "C").strip().upper()
    octv = int((pitch_el.findtext("octave") or "4").strip())
    alt_txt = (pitch_el.findtext("alter") or "0").strip()
    try:
        alt = round(float(alt_txt), 4) if alt_txt else 0.0
    except ValueError:
        alt = 0.0
    return (step, octv, alt)


def _unpitched_identity(note_el: etree._Element) -> tuple:
    """Build normalized percussion/unpitched identity combining `<instrument>` ref and `<unpitched>` position (LIB24/LIB28)."""
    inst_ids = tuple(sorted((el.get("id") or "").strip() for el in note_el.findall("./instrument") if (el.get("id") or "").strip()))
    up = note_el.find("./unpitched")
    if up is not None:
        ds = (up.findtext("display-step") or "").strip().upper()
        do = (up.findtext("display-octave") or "").strip()
        return ("unpitched", inst_ids, ds, do)
    return ("unpitched", inst_ids, "", "")


def _parse_time_element(t_el: etree._Element) -> str | None:
    if t_el.find("senza-misura") is not None:
        return "senza-misura"
    beats = [(b.text or "").strip() for b in t_el.findall("./beats") if (b.text or "").strip()]
    btypes = [(bt.text or "").strip() for bt in t_el.findall("./beat-type") if (bt.text or "").strip()]
    if not beats or not btypes:
        return None
    pairs = [f"{b}/{bt}" for b, bt in zip(beats, btypes)]
    return "+".join(pairs)


def _metronome_label(met: etree._Element) -> str | None:
    """Serialize `<metronome>` including `<beat-unit-dot>` counts and metric modulations."""
    units: list[str] = []
    pm_val: str | None = None
    for mch in met:
        if not isinstance(mch.tag, str):
            continue
        if mch.tag == "beat-unit":
            bu = (mch.text or "").strip()
            if bu:
                units.append(bu)
        elif mch.tag == "beat-unit-dot" and units:
            units[-1] += "."
        elif mch.tag == "per-minute":
            pm = (mch.text or "").strip()
            if pm:
                pm_val = pm
    if units and pm_val:
        return f"{units[0]}={pm_val}"
    if len(units) >= 2:
        return f"{units[0]}={units[1]}"
    return None


def _extract_measure_snapshot(
    measure: etree._Element,
    *,
    cur_div: Fraction,
    chrom_shift: int,
    running_written_fifths: dict[str, int],
    running_chrom_by_staff: dict[str, int],
    running_staves: int = 1,
) -> tuple[dict, Fraction, dict[str, int], dict[str, int], int]:
    """Extract normalized musical facts from one measure (per-staff attributes, rests, unpitched, sound tempo, notations/dynamics)."""
    div = cur_div
    cur_staves = max(1, running_staves)
    seen_staff_this_bar = 0
    cur_chrom_map = dict(running_chrom_by_staff)
    if "*" not in cur_chrom_map:
        cur_chrom_map["*"] = chrom_shift
    cur_fifths_map = dict(running_written_fifths)
    time_sigs: dict[str, str] = {}
    rehearsals: list[tuple[Fraction, str]] = []
    dynamics: list[tuple[Fraction, str]] = []
    expressions: list[tuple[Fraction, str]] = []
    local_global_reh_keys: set[tuple[Fraction, str]] = set()
    local_global_tempo_beats: set[Fraction] = set()
    notes_by_key: dict[tuple[str, str, Fraction], dict] = {}
    rests: list[tuple[str, str, Fraction, Fraction]] = []

    cur_t = Fraction(0)
    last_main_key: tuple[str, str, Fraction] | None = None

    def _staff_chrom(staff_id: str) -> int:
        return cur_chrom_map.get(staff_id, cur_chrom_map.get("*", chrom_shift))

    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            d = _parse_pos_fraction(ch.findtext("divisions"))
            if d is not None:
                div = d
            st_txt = (ch.findtext("staves") or "").strip()
            if st_txt.lstrip("+").isdigit() and int(st_txt) >= 1:
                cur_staves = int(st_txt)
                # R9-01 + R10-01: Prune retired staff entries AND mid-bar seen_staff_this_bar when <staves> shrinks!
                seen_staff_this_bar = min(seen_staff_this_bar, cur_staves)
                cur_fifths_map = {k: v for k, v in cur_fifths_map.items() if k == "*" or (k.isdigit() and int(k) <= cur_staves)}
                cur_chrom_map = {k: v for k, v in cur_chrom_map.items() if k == "*" or (k.isdigit() and int(k) <= cur_staves)}
            # LIB20: Capture ALL <time>, <key>, and <transpose> across staves (global "*" vs explicit number)
            for t_el in ch.findall("./time"):
                ts = _parse_time_element(t_el)
                if ts:
                    num_tm = (t_el.get("number") or "").strip()
                    time_sigs[_norm_slur_num(num_tm) if num_tm else "*"] = ts
            for k_el in ch.findall("./key"):
                kf = k_el.findtext("./fifths")
                if kf is not None and kf.strip().lstrip("+-").isdigit():
                    num_k = k_el.get("number")
                    if not num_k:
                        cur_fifths_map.clear()
                        cur_fifths_map["*"] = int(kf.strip())
                    else:
                        nk = _norm_slur_num(num_k)
                        cur_fifths_map[nk] = int(kf.strip())
                        if nk.isdigit():
                            seen_staff_this_bar = max(seen_staff_this_bar, int(nk))
            for tr in ch.findall("./transpose"):
                # R8-02: Propagate ValueError on unsupported microtonal <transpose> instead of swallowing!
                c_val = _read_transpose_tuple(tr)[0]
                num_t = (tr.get("number") or "").strip()
                if not num_t:
                    cur_chrom_map.clear()
                    cur_chrom_map["*"] = c_val
                else:
                    nt = _norm_slur_num(num_t)
                    cur_chrom_map[nt] = c_val
                    if nt.isdigit():
                        seen_staff_this_bar = max(seen_staff_this_bar, int(nt))
        elif ch.tag == "backup":
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t = max(Fraction(0), cur_t - d / div)
        elif ch.tag == "forward":
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t += d / div
        elif ch.tag == "sound":
            # LIB22: Capture standalone <sound tempo="..."/>
            tempo_val = (ch.get("tempo") or "").strip()
            if tempo_val:
                off_txt = (ch.findtext("./offset") or "").strip()
                snd_t = cur_t
                if off_txt:
                    try:
                        snd_t = max(Fraction(0), cur_t + Fraction(off_txt) / div)
                    except ValueError:
                        pass
                try:
                    t_norm = f"{float(tempo_val):g}"
                except ValueError:
                    t_norm = tempo_val
                expressions.append((snd_t, f"tempo={t_norm}"))
        elif ch.tag == "direction":
            off_el = ch.find("./offset")
            off_txt = (off_el.text or "").strip() if off_el is not None else ""
            dir_t = cur_t
            if off_txt:
                try:
                    dir_t = max(Fraction(0), cur_t + Fraction(off_txt) / div)
                except ValueError:
                    pass
            is_glob = _is_global_direction(ch)
            dir_has_reh = False
            # LIB22: Capture <direction>/<sound tempo="..."/> honoring sound="yes" on offset
            for snd in ch.findall("./sound"):
                tempo_val = (snd.get("tempo") or "").strip()
                if tempo_val:
                    snd_t = dir_t if (off_el is not None and (off_el.get("sound") or "").strip().lower() == "yes") else cur_t
                    s_off = (snd.findtext("./offset") or "").strip()
                    if s_off:
                        try:
                            snd_t = max(Fraction(0), cur_t + Fraction(s_off) / div)
                        except ValueError:
                            pass
                    try:
                        t_norm = f"{float(tempo_val):g}"
                    except ValueError:
                        t_norm = tempo_val
                    expressions.append((snd_t, f"tempo={t_norm}"))
            for dt in ch.findall("./direction-type"):
                for reh in dt.findall("./rehearsal"):
                    txt = (reh.text or "").strip()
                    if txt:
                        rehearsals.append((dir_t, txt))
                        local_global_reh_keys.add((dir_t, txt))
                        dir_has_reh = True
                for dyn in dt.findall("./dynamics"):
                    for dch in dyn:
                        if not isinstance(dch.tag, str):
                            continue
                        if dch.tag == "other-dynamics":
                            t = (dch.text or "").strip()
                            if t:
                                dynamics.append((dir_t, t))
                        else:
                            dynamics.append((dir_t, dch.tag))
                for wdg in dt.findall("./wedge"):
                    wt = (wdg.get("type") or "").strip()
                    wn = (wdg.get("number") or "1").strip()
                    if wt in ("crescendo", "diminuendo", "stop", "continue"):
                        dynamics.append((dir_t, f"wedge:{wn}:{wt}"))
                for met in dt.findall("./metronome"):
                    ml = _metronome_label(met)
                    if ml:
                        expressions.append((dir_t, ml))
                for wd in dt.findall("./words"):
                    txt = " ".join((wd.text or "").split()).strip()
                    if txt:
                        expressions.append((dir_t, txt))
            if is_glob and not dir_has_reh:
                local_global_tempo_beats.add(dir_t)
        elif ch.tag == "note":
            if ch.find("grace") is not None:
                continue
            is_chord = ch.find("chord") is not None
            d = _parse_pos_fraction(ch.findtext("duration"))
            dur_q = (d / div) if d is not None else Fraction(0)
            # Advance timeline on non-grace non-chord cue notes BEFORE skipping them (matches validator.py)!
            if ch.find("cue") is not None:
                if not is_chord:
                    cur_t += dur_q
                continue

            voice = (ch.findtext("voice") or "1").strip()
            staff = _norm_slur_num(ch.findtext("staff"))
            if staff.isdigit():
                seen_staff_this_bar = max(seen_staff_this_bar, int(staff))
            onset = last_main_key[2] if (is_chord and last_main_key is not None) else cur_t
            key = (voice, staff, onset)
            if not is_chord:
                cur_t += dur_q
                last_main_key = key

            if ch.find("rest") is not None:
                # LIB23: Record rest intervals so pure-rest & trailing-rest rhythm errors never go undetected!
                rests.append((voice, staff, onset, dur_q))
                continue

            entry = notes_by_key.setdefault(
                key,
                {"pitches": [], "records": [], "artics": set()},
            )
            p_el = ch.find("./pitch")
            if p_el is not None:
                pitch_id: float | tuple = round(_pitch_to_midi(p_el) + _staff_chrom(staff), 2)
            else:
                # LIB24: Distinguish percussion/unpitched notes by instrument & display position
                pitch_id = _unpitched_identity(ch)
            entry["pitches"].append(pitch_id)
            play_ties = tuple(sorted({(t_el.get("type") or "").strip() for t_el in ch.findall("./tie") if (t_el.get("type") or "").strip()}))
            notated_ties_set: set[str] = set()
            # Scan ALL ./notations elements (not just the first)
            for nt in ch.findall("./notations"):
                for td_el in nt.findall("./tied"):
                    tt = (td_el.get("type") or "").strip()
                    if tt:
                        notated_ties_set.add(tt)
                # LIB25: Capture note-attached <notations>/<dynamics> at note onset!
                for ndyn in nt.findall("./dynamics"):
                    for dch in ndyn:
                        if not isinstance(dch.tag, str):
                            continue
                        if dch.tag == "other-dynamics":
                            t = (dch.text or "").strip()
                            if t:
                                dynamics.append((onset, t))
                        else:
                            dynamics.append((onset, dch.tag))
                for tech in nt.findall("./technical"):
                    for bow in _BOWING_TAGS:
                        if tech.find(bow) is not None:
                            entry["artics"].add(bow)
                for art in nt.findall("./articulations"):
                    for at in _ARTIC_TAGS:
                        if art.find(at) is not None:
                            entry["artics"].add(at)
                if nt.find("./fermata") is not None:
                    entry["artics"].add("fermata")
            entry["records"].append((pitch_id, dur_q, play_ties, tuple(sorted(notated_ties_set))))

    def _pitch_sort_key(val: float | tuple) -> tuple:
        return (0, val, ()) if isinstance(val, (int, float)) else (1, 0.0, val)

    for entry in notes_by_key.values():
        entry["pitches"].sort(key=_pitch_sort_key)
        entry["records"].sort(key=lambda r: (_pitch_sort_key(r[0]), r[1], r[2], r[3]))

    return (
        {
            "time_sigs": time_sigs,
            "key_fifths_map": dict(cur_fifths_map),
            "chrom_shift_map": dict(cur_chrom_map),
            "rehearsals": sorted(rehearsals),
            "dynamics": sorted(dynamics),
            "expressions": sorted(expressions),
            "local_global_reh_keys": local_global_reh_keys,
            "local_global_tempo_beats": local_global_tempo_beats,
            "notes": notes_by_key,
            "rests": sorted(rests),
            "active_staves": max(cur_staves, seen_staff_this_bar),
        },
        div,
        cur_chrom_map,
        cur_fifths_map,
        cur_staves,
    )


def _extract_master_global_snapshot(
    measure: etree._Element,
    cur_div: Fraction,
) -> tuple[dict, Fraction]:
    """Extract system-wide master-staff global time & global directions matching `split_score` semantics."""
    div = cur_div
    cur_t = Fraction(0)
    global_time: str | None = None
    global_dirs: list[dict] = []

    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            d = _parse_pos_fraction(ch.findtext("divisions"))
            if d is not None:
                div = d
            for t_el in ch.findall("./time"):
                if t_el.get("number") is None:
                    ts = _parse_time_element(t_el)
                    if ts:
                        global_time = ts
        elif ch.tag == "backup":
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t = max(Fraction(0), cur_t - d / div)
        elif ch.tag == "forward":
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t += d / div
        elif ch.tag == "note":
            if ch.find("grace") is not None or ch.find("chord") is not None:
                continue
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t += d / div
        elif ch.tag == "direction" and _is_global_direction(ch):
            off_el = ch.find("./offset")
            off_txt = (off_el.text or "").strip() if off_el is not None else ""
            dir_t = cur_t
            if off_txt:
                try:
                    dir_t = max(Fraction(0), cur_t + Fraction(off_txt) / div)
                except ValueError:
                    pass
            rehs: list[tuple[Fraction, str]] = []
            exprs: list[tuple[Fraction, str]] = []
            for snd in ch.findall("./sound"):
                tempo_val = (snd.get("tempo") or "").strip()
                if tempo_val:
                    # Match split_score: copied global directions set sound="yes" unless source explicitly set sound="no"
                    explicit_no = off_el is not None and (off_el.get("sound") or "").strip().lower() == "no"
                    snd_t = cur_t if explicit_no else dir_t
                    s_off = (snd.findtext("./offset") or "").strip()
                    if s_off:
                        try:
                            snd_t = max(Fraction(0), cur_t + Fraction(s_off) / div)
                        except ValueError:
                            pass
                    try:
                        t_norm = f"{float(tempo_val):g}"
                    except ValueError:
                        t_norm = tempo_val
                    exprs.append((snd_t, f"tempo={t_norm}"))
            for dt in ch.findall("./direction-type"):
                for reh in dt.findall("./rehearsal"):
                    txt = (reh.text or "").strip()
                    if txt:
                        rehs.append((dir_t, txt))
                for met in dt.findall("./metronome"):
                    ml = _metronome_label(met)
                    if ml:
                        exprs.append((dir_t, ml))
                for wd in dt.findall("./words"):
                    txt = " ".join((wd.text or "").split()).strip()
                    if txt:
                        exprs.append((dir_t, txt))
            global_dirs.append(
                {
                    "onset": dir_t,
                    "is_rehearsal": bool(rehs),
                    "rehearsals": rehs,
                    "expressions": exprs,
                }
            )

    return {"global_time": global_time, "global_dirs": global_dirs}, div


def _expected_key_shift_fifths(chrom_delta: int) -> int:
    table = {0: 0, 7: 1, 2: 2, 9: 3, 4: 4, 11: 5, 6: 6, 5: -1, 10: -2, 3: -3, 8: -4, 1: -5}
    return table[chrom_delta % 12]


def _resolve_ordered_part_ids(root: etree._Element, selectors: list[str]) -> list[str]:
    matched = _resolve_part_ids(root, selectors)
    return [p.get("id") for p in root.findall("./part") if p.get("id") in matched]


def _norm_part_name(name: str) -> str:
    """Normalize part names across MuseScore/Finale/Sibelius (accidental glyphs & whitespace)."""
    s = (name or "").replace("\u266d", "b").replace("\u266f", "#").replace("\u266e", "")
    return " ".join(s.strip().lower().split())


def _resolve_matching_part(
    score_root: etree._Element,
    part_root: etree._Element,
    part_id: str | None,
) -> tuple[etree._Element, etree._Element, str, str]:
    part_parts = part_root.findall("./part")
    if not part_parts:
        raise ValueError("Target part MusicXML contains no <part> elements")

    if part_id:
        s_ids = _resolve_ordered_part_ids(score_root, [part_id])
        if not s_ids:
            raise ValueError(f"Part {part_id!r} not found in score")
        sp = next((p for p in score_root.findall("./part") if p.get("id") == s_ids[0]), None)
        p_match = next((p for p in part_parts if p.get("id") == s_ids[0]), None)
        if sp is None:
            raise ValueError(f"Part {part_id!r} not found in score")
        if p_match is None:
            if len(part_parts) == 1:
                p_match = part_parts[0]
            else:
                raise ValueError(
                    f"Part {part_id!r} ({s_ids[0]!r}) not found in multi-part target MusicXML"
                )
        return sp, p_match, s_ids[0], _get_part_name(score_root, s_ids[0])

    p_el = part_parts[0]
    p_id = p_el.get("id") or ""
    raw_p_name = _get_part_name(part_root, p_id).strip()
    p_name = _norm_part_name(raw_p_name)
    score_parts = score_root.findall("./part")
    if not score_parts:
        raise ValueError("Score MusicXML contains no <part> elements")

    # LIB26 + B4: Prefer normalized (name + id) match; refuse silent P1 mis-match when names conflict!
    if p_name:
        name_matches = [
            sp for sp in score_parts
            if _norm_part_name(_get_part_name(score_root, sp.get("id") or "")) == p_name
        ]
        if len(name_matches) == 1:
            sid = name_matches[0].get("id") or ""
            return name_matches[0], p_el, sid, _get_part_name(score_root, sid)
        if len(name_matches) > 1:
            exact_id = next((sp for sp in name_matches if sp.get("id") == p_id), None)
            if exact_id is not None:
                return exact_id, p_el, p_id, _get_part_name(score_root, p_id)
            raise ValueError(
                f"Ambiguous part name {raw_p_name!r} matches multiple score parts "
                f"({[sp.get('id') for sp in name_matches]}); pass explicit part_id."
            )
    if len(score_parts) == 1:
        sid = score_parts[0].get("id") or "P1"
        return score_parts[0], p_el, sid, _get_part_name(score_root, sid)
    for sp in score_parts:
        if sp.get("id") == p_id:
            sp_norm = _norm_part_name(_get_part_name(score_root, p_id))
            if not p_name or not sp_norm or sp_norm == p_name:
                return sp, p_el, p_id, _get_part_name(score_root, p_id)
            break
    raise ValueError(
        f"Could not auto-match part ({p_id!r} / {raw_p_name!r}) to any part in full score; pass explicit part_id."
    )


def diff_score_vs_part(
    score_xml: bytes | str,
    part_xml: bytes | str,
    *,
    part_id: str | None = None,
) -> ErrataReport:
    """Compare a conductor's full score against an individual orchestral part at sounding concert pitch."""
    s_root = parse_musicxml(score_xml)
    p_root = parse_musicxml(part_xml)
    theory = load_theory()

    s_part, p_part, resolved_pid, resolved_name = _resolve_matching_part(s_root, p_root, part_id)
    s_is_concert = s_root.find("./defaults/concert-score") is not None
    p_is_concert = p_root.find("./defaults/concert-score") is not None
    inst = theory.resolve_instrument(resolved_name)

    # R7-01: Global fallback transposition ("*") comes ONLY from instrument default (0 for concert score)
    # or explicit unnumbered <transpose>; staff-1 <transpose number="1"> MUST NOT overwrite "*"!
    s_default_chrom = 0 if s_is_concert else (inst.transposition_semitones if inst is not None else 0)
    p_default_chrom = 0 if p_is_concert else (inst.transposition_semitones if inst is not None else 0)

    s_measures = s_part.findall("./measure")
    p_measures = p_part.findall("./measure")
    # R9-02: Validate <transpose> in ALL measures (including extra unpaired trailing bars!) so unsupported
    # microtonal transposition always raises ValueError -> HTTP 400 consistently with bfbaeee.
    for extra_m in s_measures + p_measures:
        for tr_el in extra_m.findall("./attributes/transpose"):
            _read_transpose_tuple(tr_el)
    items: list[ErrataItem] = []

    if len(s_measures) != len(p_measures):
        items.append(
            ErrataItem(
                part_id=resolved_pid,
                part_name=resolved_name,
                measure="ALL",
                beat="-",
                severity="P0",
                category="measure_count",
                score_value=str(len(s_measures)),
                part_value=str(len(p_measures)),
                message=f"小节总数不一致：总谱 {len(s_measures)} 小节，分谱 {len(p_measures)} 小节",
            )
        )

    n_cmp = min(len(s_measures), len(p_measures))
    score_parts = s_root.findall("./part")
    master_part = score_parts[0] if (len(score_parts) >= 2 and score_parts[0] is not s_part) else None
    master_measures = master_part.findall("./measure") if master_part is not None else []
    m_div = Fraction(1)
    s_div, p_div = Fraction(1), Fraction(1)
    s_run_f: dict[str, int] = {}
    p_run_f: dict[str, int] = {}
    s_run_c: dict[str, int] = {"*": s_default_chrom}
    p_run_c: dict[str, int] = {"*": p_default_chrom}
    s_staves, p_staves = 1, 1
    prev_key_mismatch: tuple | None = None

    for idx in range(n_cmp):
        sm, pm = s_measures[idx], p_measures[idx]
        m_label = (sm.get("number") or str(idx + 1)).strip()
        s_chrom = s_run_c.get("*", s_default_chrom)
        p_chrom = p_run_c.get("*", p_default_chrom)

        s_snap, s_div, s_run_c, s_run_f, s_staves = _extract_measure_snapshot(
            sm,
            cur_div=s_div,
            chrom_shift=s_chrom,
            running_written_fifths=s_run_f,
            running_chrom_by_staff=s_run_c,
            running_staves=s_staves,
        )
        # Inherit system-wide master-staff (P1) time & rehearsal/tempo directions on non-master parts
        # so standard orchestral full scores (where system text lives on the top staff) match split parts 1:1.
        if master_part is not None and idx < len(master_measures):
            m_snap, m_div = _extract_master_global_snapshot(master_measures[idx], m_div)
            if not s_snap["time_sigs"] and m_snap["global_time"]:
                s_snap["time_sigs"]["*"] = m_snap["global_time"]
            inherited_rehs = list(s_snap["rehearsals"])
            inherited_exprs = list(s_snap["expressions"])
            s_local_rehs = s_snap["local_global_reh_keys"]
            s_local_tbeats = s_snap["local_global_tempo_beats"]
            for gd in m_snap["global_dirs"]:
                if gd["is_rehearsal"]:
                    missing_rehs = [rk for rk in gd["rehearsals"] if rk not in s_local_rehs]
                    if missing_rehs:
                        inherited_rehs.extend(missing_rehs)
                        for ex in gd["expressions"]:
                            if ex not in inherited_exprs:
                                inherited_exprs.append(ex)
                elif gd["onset"] not in s_local_tbeats:
                    inherited_exprs.extend(gd["expressions"])
            s_snap["rehearsals"] = sorted(inherited_rehs)
            s_snap["expressions"] = sorted(inherited_exprs)

        p_snap, p_div, p_run_c, p_run_f, p_staves = _extract_measure_snapshot(
            pm,
            cur_div=p_div,
            chrom_shift=p_chrom,
            running_written_fifths=p_run_f,
            running_chrom_by_staff=p_run_c,
            running_staves=p_staves,
        )

        # 1. Time signatures across all staves (P0 — LIB20)
        if s_snap["time_sigs"] != p_snap["time_sigs"]:
            items.append(
                ErrataItem(
                    resolved_pid, resolved_name, m_label, "1", "P0", "time_signature",
                    str(s_snap["time_sigs"] or "none"), str(p_snap["time_sigs"] or "none"),
                    "拍号变更不一致",
                )
            )

        # 2. Rehearsal marks with beat position & multiplicity (P0 — LIB21)
        if s_snap["rehearsals"] != p_snap["rehearsals"]:
            s_r = ", ".join(f"b{_format_beat(t)}:{v}" for t, v in s_snap["rehearsals"]) or "none"
            p_r = ", ".join(f"b{_format_beat(t)}:{v}" for t, v in p_snap["rehearsals"]) or "none"
            items.append(
                ErrataItem(
                    resolved_pid, resolved_name, m_label, "1", "P0", "rehearsal_mark",
                    s_r, p_r,
                    "排练号缺失、重复或拍位不一致",
                )
            )

        # 3. Running sounding key signature across all CURRENTLY active staves (P1 — LIB20 / R8-01 / R9-01)
        # Resolve per concrete active staff (inheriting global "*" key & transposition fallbacks independently)
        # while strictly excluding retired/pre-reduction staff numbers!
        if s_run_f or p_run_f:
            n_active_staves = max(1, s_snap["active_staves"], p_snap["active_staves"])
            all_staff_keys = [str(i) for i in range(1, n_active_staves + 1)]
            s_sound_sig = tuple(
                (
                    sk,
                    ((s_run_f[sk] + _expected_key_shift_fifths(s_run_c.get(sk, s_run_c.get("*", 0)))) % 12)
                    if sk in s_run_f
                    else (
                        ((s_run_f["*"] + _expected_key_shift_fifths(s_run_c.get(sk, s_run_c.get("*", 0)))) % 12)
                        if "*" in s_run_f
                        else None
                    ),
                )
                for sk in all_staff_keys
            )
            p_sound_sig = tuple(
                (
                    sk,
                    ((p_run_f[sk] + _expected_key_shift_fifths(p_run_c.get(sk, p_run_c.get("*", 0)))) % 12)
                    if sk in p_run_f
                    else (
                        ((p_run_f["*"] + _expected_key_shift_fifths(p_run_c.get(sk, p_run_c.get("*", 0)))) % 12)
                        if "*" in p_run_f
                        else None
                    ),
                )
                for sk in all_staff_keys
            )
        else:
            s_sound_sig = ()
            p_sound_sig = ()
        if s_sound_sig != p_sound_sig:
            pair = (s_sound_sig, p_sound_sig)
            if pair != prev_key_mismatch:
                items.append(
                    ErrataItem(
                        resolved_pid, resolved_name, m_label, "1", "P1", "key_signature",
                        f"fifths={s_run_f}", f"fifths={p_run_f}",
                        "实音调号不一致",
                    )
                )
                prev_key_mismatch = pair
        else:
            prev_key_mismatch = None

        # 3b. Rest intervals (P0 — LIB23: catches pure-rest or trailing-rest duration mismatches!)
        if s_snap["rests"] != p_snap["rests"]:
            s_rest_str = ", ".join(f"v{v}@b{_format_beat(t)}:{d}" for v, _st, t, d in s_snap["rests"]) or "none"
            p_rest_str = ", ".join(f"v{v}@b{_format_beat(t)}:{d}" for v, _st, t, d in p_snap["rests"]) or "none"
            items.append(
                ErrataItem(
                    resolved_pid, resolved_name, m_label, "-", "P0", "rest_rhythm",
                    s_rest_str, p_rest_str,
                    "休止符时值或拍位不一致",
                )
            )

        # 4. Notes: sounding pitch, rhythm duration (P0), ties (P1), bowings/articulations (P2)
        all_keys = sorted(set(s_snap["notes"]) | set(p_snap["notes"]))
        for k in all_keys:
            voice, _staff, onset = k
            beat_s = _format_beat(onset)
            sn = s_snap["notes"].get(k)
            pn = p_snap["notes"].get(k)
            if sn is None:
                p_durs = [str(r[1]) for r in pn["records"]]
                items.append(
                    ErrataItem(
                        resolved_pid, resolved_name, m_label, beat_s, "P0", "extra_note",
                        "rest", f"midi={pn['pitches']} dur={','.join(p_durs)}",
                        f"分谱声部 {voice} 多出音符",
                    )
                )
                continue
            if pn is None:
                s_durs = [str(r[1]) for r in sn["records"]]
                items.append(
                    ErrataItem(
                        resolved_pid, resolved_name, m_label, beat_s, "P0", "missing_note",
                        f"midi={sn['pitches']} dur={','.join(s_durs)}", "rest",
                        f"分谱声部 {voice} 漏掉音符",
                    )
                )
                continue
            same_pitches = sn["pitches"] == pn["pitches"]
            if not same_pitches:
                items.append(
                    ErrataItem(
                        resolved_pid, resolved_name, m_label, beat_s, "P0", "pitch",
                        str(sn["pitches"]), str(pn["pitches"]),
                        f"声部 {voice} 实音音高/临时记号不一致",
                    )
                )
            # Compare per-pitch duration (and duplicate-pitch occurrences in chords)
            s_dur_sig = [(r[0], r[1]) for r in sn["records"]] if same_pitches else sorted(r[1] for r in sn["records"])
            p_dur_sig = [(r[0], r[1]) for r in pn["records"]] if same_pitches else sorted(r[1] for r in pn["records"])
            if s_dur_sig != p_dur_sig:
                items.append(
                    ErrataItem(
                        resolved_pid, resolved_name, m_label, beat_s, "P0", "rhythm",
                        str([(r[0], str(r[1])) for r in sn["records"]]),
                        str([(r[0], str(r[1])) for r in pn["records"]]),
                        f"声部 {voice} 音符时值不一致",
                    )
                )
            # Compare playback <tie> per chord tone
            s_play_ties = [(r[0], r[2]) for r in sn["records"]] if same_pitches else sorted(r[2] for r in sn["records"])
            p_play_ties = [(r[0], r[2]) for r in pn["records"]] if same_pitches else sorted(r[2] for r in pn["records"])
            if s_play_ties != p_play_ties:
                items.append(
                    ErrataItem(
                        resolved_pid, resolved_name, m_label, beat_s, "P1", "tie",
                        str([(r[0], r[2]) for r in sn["records"]]),
                        str([(r[0], r[2]) for r in pn["records"]]),
                        f"声部 {voice} 播放延音线 (<tie>) 不一致",
                    )
                )
            # Compare engraved <notations>/<tied> per chord tone
            s_not_ties = [(r[0], r[3]) for r in sn["records"]] if same_pitches else sorted(r[3] for r in sn["records"])
            p_not_ties = [(r[0], r[3]) for r in pn["records"]] if same_pitches else sorted(r[3] for r in pn["records"])
            if s_not_ties != p_not_ties:
                items.append(
                    ErrataItem(
                        resolved_pid, resolved_name, m_label, beat_s, "P1", "notated_tie",
                        str([(r[0], r[3]) for r in sn["records"]]),
                        str([(r[0], r[3]) for r in pn["records"]]),
                        f"声部 {voice} 印刷延音线 (<tied>) 不一致",
                    )
                )
            if sn["artics"] != pn["artics"]:
                items.append(
                    ErrataItem(
                        resolved_pid, resolved_name, m_label, beat_s, "P2", "articulation_bowing",
                        ",".join(sorted(sn["artics"])) or "none",
                        ",".join(sorted(pn["artics"])) or "none",
                        f"声部 {voice} 弓法或奏法记号不一致",
                    )
                )

        # 5. Dynamics (P1)
        if s_snap["dynamics"] != p_snap["dynamics"]:
            s_d = ", ".join(f"b{_format_beat(t)}:{v}" for t, v in s_snap["dynamics"]) or "none"
            p_d = ", ".join(f"b{_format_beat(t)}:{v}" for t, v in p_snap["dynamics"]) or "none"
            items.append(
                ErrataItem(
                    resolved_pid, resolved_name, m_label, "-", "P1", "dynamics",
                    s_d, p_d, "力度记号或渐强/渐弱线不一致",
                )
            )

        # 6. Tempo / Expression words (P1)
        if s_snap["expressions"] != p_snap["expressions"]:
            s_e = ", ".join(f"b{_format_beat(t)}:{v}" for t, v in s_snap["expressions"]) or "none"
            p_e = ", ".join(f"b{_format_beat(t)}:{v}" for t, v in p_snap["expressions"]) or "none"
            items.append(
                ErrataItem(
                    resolved_pid, resolved_name, m_label, "-", "P1", "expression_tempo",
                    s_e, p_e, "速度或表情术语不一致",
                )
            )

    return ErrataReport(
        part_id=resolved_pid,
        part_name=resolved_name,
        score_measures=len(s_measures),
        part_measures=len(p_measures),
        items=tuple(items),
    )


def _index_measure_main_notes(
    measure: etree._Element,
    cur_div: Fraction,
    chord_subnote_keys: dict[etree._Element, tuple[tuple[str, str, Fraction], Fraction]] | None = None,
) -> tuple[dict[tuple[str, str, Fraction], tuple[etree._Element, Fraction]], Fraction]:
    """Map `(voice, staff, onset_q) -> (note_el, dur_q)` for playable main notes (optionally indexing `<chord/>` sub-notes with their own duration)."""
    div = cur_div
    cur_t = Fraction(0)
    last_main_key: tuple[str, str, Fraction] | None = None
    index: dict[tuple[str, str, Fraction], tuple[etree._Element, Fraction]] = {}
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            d = _parse_pos_fraction(ch.findtext("divisions"))
            if d is not None:
                div = d
        elif ch.tag == "backup":
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t = max(Fraction(0), cur_t - d / div)
            last_main_key = None
        elif ch.tag == "forward":
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t += d / div
            last_main_key = None
        elif ch.tag == "note":
            if ch.find("grace") is not None:
                continue
            if ch.find("chord") is not None:
                if (
                    chord_subnote_keys is not None
                    and last_main_key is not None
                    and ch.find("cue") is None
                    and ch.find("rest") is None
                ):
                    sub_d = _parse_pos_fraction(ch.findtext("duration"))
                    sub_dur_q = (sub_d / div) if sub_d is not None else index[last_main_key][1]
                    chord_subnote_keys[ch] = (last_main_key, sub_dur_q)
                continue
            d = _parse_pos_fraction(ch.findtext("duration"))
            dur_q = (d / div) if d is not None else Fraction(0)
            if ch.find("cue") is not None:
                cur_t += dur_q
                last_main_key = None
                continue
            voice = (ch.findtext("voice") or "1").strip()
            staff = _norm_slur_num(ch.findtext("staff"))
            if ch.find("rest") is None:
                key = (voice, staff, cur_t)
                index[key] = (ch, dur_q)
                last_main_key = key
            else:
                last_main_key = None
            cur_t += dur_q
    return index, div


def _collect_existing_ids(root: etree._Element) -> set[str]:
    return {el.get("id") for el in root.iter() if isinstance(el.tag, str) and el.get("id")}


def _next_reh_id(used_ids: set[str], counter: list[int]) -> str:
    while True:
        counter[0] += 1
        cand = f"{_REH_PREFIX}{counter[0]}"
        if cand not in used_ids:
            used_ids.add(cand)
            return cand


def _index_measure_all_notes(
    measure: etree._Element,
    cur_div: Fraction,
) -> tuple[dict[tuple, etree._Element], dict[etree._Element, tuple], Fraction]:
    """Stable key mapping for ALL notated `<note>` elements (main, chord sub-notes, grace notes, rests)."""
    div = cur_div
    cur_t = Fraction(0)
    last_main_onset = Fraction(0)
    key_to_el: dict[tuple, etree._Element] = {}
    el_to_key: dict[etree._Element, tuple] = {}
    dup_counts: Counter = Counter()

    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            d = _parse_pos_fraction(ch.findtext("divisions"))
            if d is not None:
                div = d
        elif ch.tag == "backup":
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t = max(Fraction(0), cur_t - d / div)
        elif ch.tag == "forward":
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t += d / div
        elif ch.tag == "note":
            is_grace = ch.find("grace") is not None
            is_chord = ch.find("chord") is not None
            is_rest = ch.find("rest") is not None
            d = _parse_pos_fraction(ch.findtext("duration"))
            dur_q = (d / div) if (not is_grace and d is not None) else Fraction(0)
            voice = (ch.findtext("voice") or "1").strip()
            staff = _norm_slur_num(ch.findtext("staff"))

            if is_grace:
                onset = cur_t
                kind = "grace"
            elif is_chord:
                onset = last_main_onset
                kind = "chord"
            else:
                onset = cur_t
                kind = "rest" if is_rest else "note"
                last_main_onset = onset
                cur_t += dur_q

            p_el = ch.find("./pitch")
            sig: tuple | str = _pitch_key(p_el) if p_el is not None else ("rest" if is_rest else "unpitched")
            base = (voice, staff, onset, kind, sig)
            occ = dup_counts[base]
            dup_counts[base] += 1
            full_key = (*base, occ)
            key_to_el[full_key] = ch
            el_to_key[ch] = full_key

    return key_to_el, el_to_key, div


def _norm_slur_num(raw: str | None) -> str:
    s = (raw or "1").strip()
    if not s:
        return "1"
    s_no_plus = s[1:] if s.startswith("+") else s
    return str(int(s_no_plus)) if s_no_plus.isdigit() else s


@dataclass
class _SlurSpan:
    start_m: int
    stop_m: int
    start_seq: int
    stop_seq: int
    start_note: etree._Element | None
    stop_note: etree._Element | None
    start_el: etree._Element | None
    stop_el: etree._Element | None
    continue_els: list[etree._Element]
    number: str
    start_doc: int = 0
    stop_doc: int = 0
    ambiguous: bool = False


def _collect_part_slur_spans(part: etree._Element) -> tuple[list[_SlurSpan], dict[etree._Element, int]]:
    """Pair slurs across an entire `<part>` in musical timeline order with canonical numbers & voice/staff disambiguation (LIB27, R3-06..R3-08)."""
    spans: list[_SlurSpan] = []
    note_seq: dict[etree._Element, int] = {}
    # First collect every note with its exact musical position `(m_i, onset_q, doc_idx)` so <backup> never reverses stop/start!
    ordered_notes: list[tuple[int, Fraction, int, etree._Element]] = []
    div = Fraction(1)
    doc_idx = 0
    for m_i, m in enumerate(part.findall("./measure")):
        cur_t = Fraction(0)
        last_onset = Fraction(0)
        for ch in m:
            if not isinstance(ch.tag, str):
                continue
            if ch.tag == "attributes":
                d = _parse_pos_fraction(ch.findtext("divisions"))
                if d is not None:
                    div = d
            elif ch.tag == "backup":
                d = _parse_pos_fraction(ch.findtext("duration"))
                if d is not None:
                    cur_t = max(Fraction(0), cur_t - d / div)
            elif ch.tag == "forward":
                d = _parse_pos_fraction(ch.findtext("duration"))
                if d is not None:
                    cur_t += d / div
            elif ch.tag == "note":
                is_grace = ch.find("grace") is not None
                is_chord = ch.find("chord") is not None
                d = _parse_pos_fraction(ch.findtext("duration"))
                dur_q = (d / div) if (not is_grace and d is not None) else Fraction(0)
                if is_grace:
                    onset = cur_t
                elif is_chord:
                    onset = last_onset
                else:
                    onset = cur_t
                    last_onset = onset
                    cur_t += dur_q
                ordered_notes.append((m_i, onset, doc_idx, ch))
                doc_idx += 1

    ordered_notes.sort(key=lambda item: (item[0], item[1], item[2]))

    # Stack per canonical slur number: [m_i, seq, didx, voice, staff, note_el, slur_el, continue_els, ambiguous, doc_indices]
    # Monotonic ambiguity guard (R5-02): once a canonical slur number enters an ambiguous state, ALL open and
    # subsequent spans of that number remain marked ambiguous until open_by_num[num] drains completely empty!
    open_by_num: dict[str, list[list]] = {}
    ambig_until_clear: set[str] = set()
    for seq, (m_i, _onset, didx, n) in enumerate(ordered_notes):
        note_seq[n] = seq
        v = (n.findtext("voice") or "1").strip()
        st = _norm_slur_num(n.findtext("staff"))
        slurs_here = n.findall("./notations/slur")
        # 1. Process STOP before START (elided slurs)
        for sl in slurs_here:
            if (sl.get("type") or "").strip() == "stop":
                num = _norm_slur_num(sl.get("number"))
                stack = open_by_num.get(num)
                if stack:
                    exact_vs = [i for i in range(len(stack)) if stack[i][3] == v and stack[i][4] == st]
                    same_v = [i for i in range(len(stack)) if stack[i][3] == v]
                    is_ambig = num in ambig_until_clear
                    if exact_vs:
                        pick = exact_vs[-1]
                        if len(exact_vs) > 1:
                            is_ambig = True
                    elif same_v:
                        pick = same_v[-1]
                        if len(same_v) > 1:
                            is_ambig = True
                    else:
                        pick = len(stack) - 1
                        if len(stack) > 1:
                            is_ambig = True
                    if is_ambig:
                        ambig_until_clear.add(num)
                        for entry in stack:
                            entry[8] = True
                    s_mi, s_seq, _s_doc, _, _, s_note, s_el, conts, was_ambig, docs = stack.pop(pick)
                    docs.append(didx)
                    spans.append(
                        _SlurSpan(
                            s_mi, m_i, s_seq, seq, s_note, n, s_el, sl, conts, num,
                            start_doc=min(docs), stop_doc=max(docs), ambiguous=(was_ambig or is_ambig),
                        )
                    )
                    if not stack:
                        ambig_until_clear.discard(num)
                else:
                    spans.append(_SlurSpan(0, m_i, 0, seq, None, n, None, sl, [], num, start_doc=0, stop_doc=didx))
        # 2. Process CONTINUE (disambiguate by canonical voice/staff; propagate ambiguity until stack drains!)
        for sl in slurs_here:
            if (sl.get("type") or "").strip() == "continue":
                num = _norm_slur_num(sl.get("number"))
                stack = open_by_num.get(num)
                if stack:
                    exact_vs = [i for i in range(len(stack)) if stack[i][3] == v and stack[i][4] == st]
                    same_v = [i for i in range(len(stack)) if stack[i][3] == v]
                    if len(exact_vs) == 1:
                        target_entry = stack[exact_vs[0]]
                    elif len(exact_vs) > 1:
                        ambig_until_clear.add(num)
                        for entry in stack:
                            entry[8] = True
                        target_entry = stack[exact_vs[-1]]
                    elif len(same_v) == 1:
                        target_entry = stack[same_v[0]]
                    elif len(same_v) > 1:
                        ambig_until_clear.add(num)
                        for entry in stack:
                            entry[8] = True
                        target_entry = stack[same_v[-1]]
                    elif len(stack) == 1:
                        target_entry = stack[0]
                    else:
                        ambig_until_clear.add(num)
                        for entry in stack:
                            entry[8] = True
                        target_entry = stack[-1]
                    if num in ambig_until_clear:
                        target_entry[8] = True
                    target_entry[7].append(sl)
                    target_entry[9].append(didx)
                else:
                    spans.append(_SlurSpan(m_i, m_i, seq, seq, n, n, None, None, [sl], num, start_doc=didx, stop_doc=didx))
        # 3. Process START
        for sl in slurs_here:
            if (sl.get("type") or "").strip() == "start":
                num = _norm_slur_num(sl.get("number"))
                inherited_ambig = num in ambig_until_clear
                open_by_num.setdefault(num, []).append([m_i, seq, didx, v, st, n, sl, [], inherited_ambig, [didx]])

    total_seq = len(ordered_notes)
    total_doc = doc_idx
    n_measures = len(part.findall("./measure"))
    for num, stack in open_by_num.items():
        for s_mi, s_seq, s_doc, _, _, s_note, s_el, conts, was_ambig, docs in stack:
            spans.append(
                _SlurSpan(
                    s_mi, max(s_mi, n_measures - 1), s_seq, max(total_seq, s_seq), s_note, None, s_el, None, conts, num,
                    start_doc=min(docs), stop_doc=max(total_doc, max(docs)), ambiguous=was_ambig,
                )
            )

    return spans, note_seq


def _set_misc_field(root: etree._Element, name: str, value: str) -> None:
    ident = root.find("./identification")
    if ident is None:
        ident = etree.Element("identification")
        pos = 0
        for idx, ch in enumerate(root):
            if not isinstance(ch.tag, str):
                continue
            if ch.tag in ("work", "movement-number", "movement-title"):
                pos = idx + 1
            else:
                break
        root.insert(pos, ident)
    misc = ident.find("./miscellaneous")
    if misc is None:
        misc = etree.SubElement(ident, "miscellaneous")
    for mf in misc.findall("./miscellaneous-field"):
        if mf.get("name") == name:
            mf.text = value
            return
    mf = etree.SubElement(misc, "miscellaneous-field", name=name)
    mf.text = value


def propagate_concertmaster_bowings(
    xml_bytes: bytes | str,
    *,
    source_part_id: str,
    target_part_ids: list[str],
    start_bar: int = 1,
    end_bar: int | None = None,
    include_bowings: bool = True,
    include_articulations: bool = True,
    include_fingerings: bool = False,
    include_slurs: bool = True,
    require_same_duration: bool = True,
    overwrite_existing: bool = False,
    tag_as_rehearsal_layer: bool = True,
    pencil_color: str = "#1E40AF",
) -> tuple[bytes, dict]:
    """Propagate principal bowings, articulations, fingerings & non-colliding balanced slurs onto target parts."""
    if tag_as_rehearsal_layer and overwrite_existing:
        raise ValueError(
            "overwrite_existing=True cannot be combined with tag_as_rehearsal_layer=True because rehearsal layers "
            "must remain non-destructive to Urtext markings; set tag_as_rehearsal_layer=False to edit Urtext "
            "permanently, or call strip_rehearsal_layer() before re-propagating."
        )
    pencil_color = _normalize_musicxml_color(pencil_color)
    root = parse_musicxml(xml_bytes)
    used_ids = _collect_existing_ids(root)
    src_ids = _resolve_ordered_part_ids(root, [source_part_id])
    if not src_ids:
        raise ValueError(f"Source part {source_part_id!r} not found")
    src_id = src_ids[0]
    tgt_ids = [pid for pid in _resolve_ordered_part_ids(root, target_part_ids) if pid != src_id]
    if not tgt_ids:
        raise ValueError("No valid target_part_ids distinct from source_part_id")

    src_part = next((p for p in root.findall("./part") if p.get("id") == src_id), None)
    if src_part is None:
        raise ValueError(f"Source part {src_id!r} not found")
    src_measures = src_part.findall("./measure")
    if not src_measures:
        raise ValueError("Source part has no measures")

    eff_start = max(1, int(start_bar))
    eff_end = min(len(src_measures), int(end_bar) if end_bar is not None else len(src_measures))
    if eff_start > eff_end:
        raise ValueError(f"Invalid measure range [{eff_start}, {eff_end}]")

    src_div = Fraction(1)
    src_indexed: list[dict[tuple[str, str, Fraction], tuple[etree._Element, Fraction]]] = []
    src_el_to_pos: dict[etree._Element, tuple[int, str, str, Fraction, Fraction]] = {}
    for m_i, m in enumerate(src_measures):
        chord_sub_keys: dict[etree._Element, tuple[tuple[str, str, Fraction], Fraction]] = {}
        idx_map, src_div = _index_measure_main_notes(m, src_div, chord_sub_keys)
        src_indexed.append(idx_map)
        for (v, st, onset), (el, dur_q) in idx_map.items():
            src_el_to_pos[el] = (m_i, v, st, onset, dur_q)
        for sub_el, ((v, st, onset), sub_dur_q) in chord_sub_keys.items():
            src_el_to_pos[sub_el] = (m_i, v, st, onset, sub_dur_q)

    # Collect exact unambiguous paired slurs from source part within [eff_start, eff_end] (B8-07, R2-05, R3-05..R3-07)
    balanced_slurs: list[tuple[tuple[int, str, str, Fraction, Fraction], tuple[int, str, str, Fraction, Fraction], _SlurSpan, list[tuple[tuple[int, str, str, Fraction, Fraction], etree._Element]]]] = []
    if include_slurs:
        src_spans, _ = _collect_part_slur_spans(src_part)
        for sp in src_spans:
            if sp.ambiguous or sp.start_note is None or sp.stop_note is None or sp.start_note is sp.stop_note:
                continue
            if not (eff_start - 1 <= sp.start_m < eff_end and eff_start - 1 <= sp.stop_m < eff_end):
                continue
            s_pos = src_el_to_pos.get(sp.start_note)
            e_pos = src_el_to_pos.get(sp.stop_note)
            if s_pos is not None and e_pos is not None and s_pos[:4] != e_pos[:4]:
                cont_positions: list[tuple[tuple[int, str, str, Fraction, Fraction], etree._Element]] = []
                all_conts_mapped = True
                for cel in sp.continue_els:
                    c_nt = cel.getparent()
                    c_note = c_nt.getparent() if c_nt is not None else None
                    c_pos = src_el_to_pos.get(c_note) if c_note is not None else None
                    if c_pos is None:
                        all_conts_mapped = False
                        break
                    cont_positions.append((c_pos, cel))
                if all_conts_mapped:
                    balanced_slurs.append((s_pos, e_pos, sp, cont_positions))

    reh_ctr = [0]
    bowings_copied = 0
    artics_copied = 0
    fingerings_copied = 0
    slurs_copied = 0
    notes_matched = 0
    notes_skipped_rhythm = 0

    for tid in tgt_ids:
        t_part = next((p for p in root.findall("./part") if p.get("id") == tid), None)
        if t_part is None:
            continue
        t_measures = t_part.findall("./measure")
        t_div = Fraction(1)
        t_indexed: list[dict[tuple[str, str, Fraction], tuple[etree._Element, Fraction]]] = []
        for m in t_measures:
            t_map, t_div = _index_measure_main_notes(m, t_div)
            t_indexed.append(t_map)

        max_m = min(eff_end, len(t_measures))
        for m_i in range(eff_start - 1, max_m):
            s_map = src_indexed[m_i]
            t_map = t_indexed[m_i]
            for key, (s_note, s_dur) in s_map.items():
                t_pair = t_map.get(key)
                if t_pair is None:
                    continue
                t_note, t_dur = t_pair
                if require_same_duration and s_dur != t_dur:
                    notes_skipped_rhythm += 1
                    continue
                notes_matched += 1

                # Scan ALL ./notations/technical blocks on source note (including rehearsal-layer siblings!)
                tech_tags_to_copy: list[str] = []
                if include_bowings:
                    tech_tags_to_copy.extend(_BOWING_TAGS)
                if include_fingerings:
                    tech_tags_to_copy.extend(_FINGERING_TAGS)
                if tech_tags_to_copy:
                    src_marks = [
                        ch
                        for tb in s_note.findall("./notations/technical")
                        for ch in tb
                        if isinstance(ch.tag, str) and ch.tag in tech_tags_to_copy
                    ]
                    if src_marks:
                        t_nt = _ensure_notations(t_note)
                        existing_tech_blocks = t_note.findall("./notations/technical")
                        added_marks: list[etree._Element] = []
                        for sm in src_marks:
                            if sm.tag in _BOWING_TAGS:
                                existing_bows = [e for tb in existing_tech_blocks for e in tb if isinstance(e.tag, str) and e.tag in _BOWING_TAGS]
                                if existing_bows and not overwrite_existing:
                                    continue
                                for eb in existing_bows:
                                    eb.getparent().remove(eb)
                            else:
                                existing_same = [e for tb in existing_tech_blocks for e in tb.findall(sm.tag)]
                                if existing_same and not overwrite_existing:
                                    continue
                                for ex in existing_same:
                                    ex.getparent().remove(ex)
                            cl = copy.deepcopy(sm)
                            if tag_as_rehearsal_layer:
                                cl.set("color", pencil_color)
                            added_marks.append(cl)
                            if sm.tag in _BOWING_TAGS:
                                bowings_copied += 1
                            else:
                                fingerings_copied += 1
                        if added_marks:
                            if tag_as_rehearsal_layer:
                                t_tech = etree.Element("technical", id=_next_reh_id(used_ids, reh_ctr))
                                _insert_ordered(t_nt, t_tech, _NOTATIONS_ORDER)
                            else:
                                # Pick or create a non-gm-reh container so permanent marks are never stripped later!
                                t_tech = next(
                                    (tb for tb in t_nt.findall("./technical") if not (tb.get("id") or "").startswith(_REH_PREFIX)),
                                    None,
                                )
                                if t_tech is None:
                                    t_tech = etree.Element("technical")
                                    _insert_ordered(t_nt, t_tech, _NOTATIONS_ORDER)
                            for cl in added_marks:
                                t_tech.append(cl)

                # Scan ALL ./notations/articulations blocks on source note
                if include_articulations:
                    src_arts = [
                        ch
                        for ab in s_note.findall("./notations/articulations")
                        for ch in ab
                        if isinstance(ch.tag, str) and ch.tag in _ARTIC_TAGS
                    ]
                    if src_arts:
                        t_nt = _ensure_notations(t_note)
                        existing_art_blocks = t_note.findall("./notations/articulations")
                        added_arts: list[etree._Element] = []
                        for sa in src_arts:
                            existing_same = [e for ab in existing_art_blocks for e in ab.findall(sa.tag)]
                            if existing_same and not overwrite_existing:
                                continue
                            for ex in existing_same:
                                ex.getparent().remove(ex)
                            cl = copy.deepcopy(sa)
                            if tag_as_rehearsal_layer:
                                cl.set("color", pencil_color)
                            added_arts.append(cl)
                            artics_copied += 1
                        if added_arts:
                            if tag_as_rehearsal_layer:
                                t_art = etree.Element("articulations", id=_next_reh_id(used_ids, reh_ctr))
                                _insert_ordered(t_nt, t_art, _NOTATIONS_ORDER)
                            else:
                                t_art = next(
                                    (ab for ab in t_nt.findall("./articulations") if not (ab.get("id") or "").startswith(_REH_PREFIX)),
                                    None,
                                )
                                if t_art is None:
                                    t_art = etree.Element("articulations")
                                    _insert_ordered(t_nt, t_art, _NOTATIONS_ORDER)
                            for cl in added_arts:
                                t_art.append(cl)

        # Propagate strictly balanced slurs using part-wide paired spans & dual timeline+document occupancy (LIB08, LIB09, B8-07, R2-05, R3-04..R3-08)
        t_spans, t_note_seq = _collect_part_slur_spans(t_part)
        t_note_doc: dict[etree._Element, int] = {el: idx for idx, el in enumerate(t_part.findall("./measure/note"))}
        orig_target_span_ids = {id(sp) for sp in t_spans}
        for (sm_i, sv, sst, s_on, s_dur), (em_i, ev, est, e_on, e_dur), src_sp, src_conts in balanced_slurs:
            sl_num = src_sp.number
            if sm_i >= len(t_indexed) or em_i >= len(t_indexed):
                continue
            sp_pair = t_indexed[sm_i].get((sv, sst, s_on))
            ep_pair = t_indexed[em_i].get((ev, est, e_on))
            if sp_pair is None or ep_pair is None:
                continue
            if require_same_duration and (sp_pair[1] != s_dur or ep_pair[1] != e_dur):
                continue
            t_start_note, t_stop_note = sp_pair[0], ep_pair[0]
            s_seq = t_note_seq.get(t_start_note)
            e_seq = t_note_seq.get(t_stop_note)
            s_doc = t_note_doc.get(t_start_note)
            e_doc = t_note_doc.get(t_stop_note)
            if s_seq is None or e_seq is None or s_seq >= e_seq or s_doc is None or e_doc is None:
                continue

            # Pre-validate ALL intermediate continue notes BEFORE deleting/mutating any target slur (R2-05, R3-05 fail-closed!)
            resolved_conts: list[tuple[etree._Element, etree._Element]] = []
            conts_ok = True
            for (cm_i, cv, cst, c_on, c_dur), src_cel in src_conts:
                if cm_i >= len(t_indexed):
                    conts_ok = False
                    break
                cp_pair = t_indexed[cm_i].get((cv, cst, c_on))
                if cp_pair is None:
                    conts_ok = False
                    break
                if require_same_duration and cp_pair[1] != c_dur:
                    conts_ok = False
                    break
                c_seq = t_note_seq.get(cp_pair[0])
                if c_seq is None or not (s_seq < c_seq < e_seq):
                    conts_ok = False
                    break
                resolved_conts.append((cp_pair[0], src_cel))
            if not conts_ok:
                continue

            # Exact paired-span matching ONLY against original unambiguous target spans (never overwrite newly added or ambiguous spans — R3-04, R3-06!)
            exact_matches = [
                sp for sp in t_spans
                if id(sp) in orig_target_span_ids and sp.start_note is t_start_note and sp.stop_note is t_stop_note
            ]
            if exact_matches:
                if not overwrite_existing or any(sp.ambiguous for sp in exact_matches):
                    continue
            elif not overwrite_existing:
                if any(
                    id(sp) in orig_target_span_ids and (sp.start_note is t_start_note or sp.stop_note is t_stop_note)
                    for sp in t_spans
                ):
                    continue

            exact_match_ids = {id(sp) for sp in exact_matches}
            cand_docs = [s_doc, e_doc] + [t_note_doc[tn] for tn, _ in resolved_conts if tn in t_note_doc]
            lo_doc, hi_doc = min(cand_docs), max(cand_docs)
            used_during_span = {
                sp.number
                for sp in t_spans
                if id(sp) not in exact_match_ids
                and (
                    (sp.start_seq <= e_seq and s_seq <= sp.stop_seq)
                    or (min(sp.start_doc, sp.stop_doc) <= hi_doc and lo_doc <= max(sp.start_doc, sp.stop_doc))
                )
            }
            chosen_num = (
                sl_num
                if sl_num not in used_during_span
                else next((str(k) for k in range(1, 17) if str(k) not in used_during_span), None)
            )
            if chosen_num is None:
                continue

            # All validations passed — atomically replace original exact_matches and insert cloned slur + continues
            for sp in exact_matches:
                if sp.start_el is not None and sp.start_el.getparent() is not None:
                    sp.start_el.getparent().remove(sp.start_el)
                if sp.stop_el is not None and sp.stop_el.getparent() is not None:
                    sp.stop_el.getparent().remove(sp.stop_el)
                for cel in sp.continue_els:
                    if cel.getparent() is not None:
                        cel.getparent().remove(cel)
                t_spans.remove(sp)
                orig_target_span_ids.discard(id(sp))

            def _clone_slur_node(src_node: etree._Element | None, slur_type: str) -> etree._Element:
                el = copy.deepcopy(src_node) if src_node is not None else etree.Element("slur")
                el.set("type", slur_type)
                el.set("number", chosen_num)
                src_id_attr = el.get("id") or ""
                if src_id_attr:
                    el.attrib.pop("id", None)
                if tag_as_rehearsal_layer:
                    el.set("id", _next_reh_id(used_ids, reh_ctr))
                    el.set("color", pencil_color)
                elif src_id_attr.startswith(_REH_PREFIX):
                    el.attrib.pop("color", None)
                return el

            t_start_nt = _ensure_notations(t_start_note)
            t_stop_nt = _ensure_notations(t_stop_note)
            s_el = _clone_slur_node(src_sp.start_el, "start")
            e_el = _clone_slur_node(src_sp.stop_el, "stop")
            _insert_ordered(t_start_nt, s_el, _NOTATIONS_ORDER)
            _insert_ordered(t_stop_nt, e_el, _NOTATIONS_ORDER)

            new_cont_els: list[etree._Element] = []
            for t_cont_note, src_cel in resolved_conts:
                c_el = _clone_slur_node(src_cel, "continue")
                _insert_ordered(_ensure_notations(t_cont_note), c_el, _NOTATIONS_ORDER)
                new_cont_els.append(c_el)

            t_spans.append(
                _SlurSpan(
                    sm_i, em_i, s_seq, e_seq, t_start_note, t_stop_note, s_el, e_el, new_cont_els, chosen_num,
                    start_doc=lo_doc, stop_doc=hi_doc,
                )
            )
            slurs_copied += 1

    tgt_id_set = set(tgt_ids)
    for p in root.findall("./part"):
        if p.get("id") in tgt_id_set:
            _prune_empty_wrappers(p, ("technical", "articulations", "notations"))
            _sanitize_musicxml40_xsd_quirks(p)
    if tag_as_rehearsal_layer and reh_ctr[0] > 0:
        _set_misc_field(root, "gm:rehearsal-layer-count", str(len(_find_rehearsal_elements(root))))
    return serialize_musicxml(root, sanitize_xsd=False), {
        "source_part_id": src_id,
        "target_part_ids": tgt_ids,
        "range": [eff_start, eff_end],
        "notes_matched": notes_matched,
        "notes_skipped_rhythm": notes_skipped_rhythm,
        "bowings_copied": bowings_copied,
        "articulations_copied": artics_copied,
        "fingerings_copied": fingerings_copied,
        "slurs_copied": slurs_copied,
        "tagged_rehearsal_layer": tag_as_rehearsal_layer,
    }


def _vide_hash(val: str) -> str:
    return hashlib.sha1(val.encode("utf-8")).hexdigest()[:12]


def _make_vide_direction(
    text: str,
    cut_hash: str,
    part_hash: str,
    marker_kind: str,
    used_ids: set[str],
) -> etree._Element:
    base_id = f"{_VIDE_PREFIX}{cut_hash}-{part_hash}-{marker_kind}"
    cand = base_id
    suf = 1
    while cand in used_ids:
        cand = f"{base_id}-{suf}"
        suf += 1
    used_ids.add(cand)
    d = etree.Element("direction", placement="above", id=cand)
    dt = etree.SubElement(d, "direction-type")
    w = etree.SubElement(dt, "words")
    w.set("font-weight", "bold")
    w.text = text
    return d


def _measure_open_and_unmatched_ties(measure: etree._Element) -> tuple[dict[tuple, list[etree._Element]], dict[tuple, list[etree._Element]]]:
    """Return `(open_exiting_ties, unmatched_entering_stops)` keyed by `(voice, note_identity)`.

    Supports both pitched (normalized float alter) and unpitched percussion notes, and allows
    legitimate cross-staff ties within the same voice without false stripping (LIB28/LIB29)!
    """
    open_starts: dict[tuple, list[etree._Element]] = {}
    entering_stops: dict[tuple, list[etree._Element]] = {}

    for n in measure.findall("./note"):
        if n.find("rest") is not None:
            continue
        p_el = n.find("./pitch")
        ident = _pitch_key(p_el) if p_el is not None else _unpitched_identity(n)
        k = ((n.findtext("voice") or "1").strip(), ident)
        has_stop = n.find("./tie[@type='stop']") is not None or n.find("./notations/tied[@type='stop']") is not None
        has_start = n.find("./tie[@type='start']") is not None or n.find("./notations/tied[@type='start']") is not None
        if has_stop:
            if k in open_starts and open_starts[k]:
                open_starts[k].pop()
            else:
                entering_stops.setdefault(k, []).append(n)
        if has_start:
            open_starts.setdefault(k, []).append(n)

    exiting = {k: v for k, v in open_starts.items() if v}
    return exiting, entering_stops


def _strip_tie_direction_on_note(note: etree._Element, tie_type: str) -> bool:
    changed = False
    for el in list(note.findall(f"./tie[@type='{tie_type}']")):
        note.remove(el)
        changed = True
    for el in list(note.findall(f"./notations/tied[@type='{tie_type}']")):
        el.getparent().remove(el)
        changed = True
    return changed


def _clean_cross_cut_spanners(part: etree._Element, start_bar: int, end_bar: int, warnings: list[str], pid: str) -> int:
    """Strip any slur/tuplet/wedge endpoints left dangling because their partner lived inside the excised cut."""
    ms = part.findall("./measure")
    cut_indices = set(range(start_bar - 1, end_bar))
    removed = 0

    # 1. Slurs: pair across entire `<part>` in event order (handles cross-staff & cross-voice slurs — LIB10!)
    slur_spans, _ = _collect_part_slur_spans(part)
    dangling_slurs: list[etree._Element] = []
    for sp in slur_spans:
        if sp.start_el is not None and sp.stop_el is not None:
            if (sp.start_m in cut_indices) != (sp.stop_m in cut_indices):
                surviving = sp.start_el if sp.start_m not in cut_indices else sp.stop_el
                dangling_slurs.append(surviving)
                for cel in sp.continue_els:
                    # Any surviving continue element on a cut-broken slur is also stripped
                    m_anc = cel.getparent()
                    while m_anc is not None and m_anc.tag != "measure":
                        m_anc = m_anc.getparent()
                    if m_anc is not None and m_anc in ms and ms.index(m_anc) not in cut_indices:
                        dangling_slurs.append(cel)
    for el in dangling_slurs:
        if el.getparent() is not None:
            el.getparent().remove(el)
            removed += 1
    if dangling_slurs:
        warnings.append(f"声部 {pid} 清理了 {len(dangling_slurs)} 处跨删节 slur 端点")

    # 2. Tuplets: pair by (voice, number) so cross-staff tuplets match while distinct voices never collide
    open_tuplets: dict[tuple[str, str], tuple[int, etree._Element]] = {}
    dangling_tuplets: list[etree._Element] = []
    for m_i, m in enumerate(ms):
        for n in m.findall("./note"):
            v = (n.findtext("voice") or "1").strip()
            els = n.findall("./notations/tuplet")
            for el in els:
                if (el.get("type") or "").strip() == "stop":
                    k = (v, (el.get("number") or "1").strip())
                    pair = open_tuplets.pop(k, None)
                    if pair is not None:
                        s_mi, s_el = pair
                        if (s_mi in cut_indices) != (m_i in cut_indices):
                            dangling_tuplets.append(s_el if s_mi not in cut_indices else el)
            for el in els:
                if (el.get("type") or "").strip() == "start":
                    k = (v, (el.get("number") or "1").strip())
                    open_tuplets[k] = (m_i, el)
    for el in dangling_tuplets:
        if el.getparent() is not None:
            el.getparent().remove(el)
            removed += 1
    if dangling_tuplets:
        warnings.append(f"声部 {pid} 清理了 {len(dangling_tuplets)} 处跨删节 tuplet 端点")

    # 3. Wedges crossing the cut boundary (including continue elements)
    open_wedges: dict[str, tuple[int, etree._Element, list[tuple[int, etree._Element]]]] = {}
    dangling_wedges: list[etree._Element] = []
    for m_i, m in enumerate(ms):
        for d in m.findall("./direction"):
            for w in d.findall("./direction-type/wedge"):
                wt = (w.get("type") or "").strip()
                wn = (w.get("number") or "1").strip()
                if wt in ("crescendo", "diminuendo"):
                    open_wedges[wn] = (m_i, w, [])
                elif wt == "continue" and wn in open_wedges:
                    open_wedges[wn][2].append((m_i, w))
                elif wt == "stop":
                    pair = open_wedges.pop(wn, None)
                    if pair is not None:
                        s_mi, s_w, conts = pair
                        if (s_mi in cut_indices) != (m_i in cut_indices):
                            dangling_wedges.append(s_w if s_mi not in cut_indices else w)
                            for c_mi, c_w in conts:
                                if c_mi not in cut_indices:
                                    dangling_wedges.append(c_w)
    for w in dangling_wedges:
        if w.getparent() is not None:
            w.getparent().remove(w)
            removed += 1
    if dangling_wedges:
        warnings.append(f"声部 {pid} 清理了 {len(dangling_wedges)} 处跨删节渐强/渐弱线端点")
    return removed


def apply_vide_cut(
    xml_bytes: bytes | str,
    *,
    start_bar: int,
    end_bar: int,
    mode: Literal["mark", "excise"] = "mark",
    cut_id: str = "1",
    preserve_measure_numbers: bool = True,
) -> tuple[bytes, dict]:
    """Apply orchestral `Vi–de` cut marking (`mark`) or performing-copy excision (`excise`) across all parts."""
    if mode not in ("mark", "excise"):
        raise ValueError(f"Unsupported Vi-de mode: {mode!r}")
    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("Score contains no <part> elements")

    n_bars = len(parts[0].findall("./measure"))
    if any(len(p.findall("./measure")) != n_bars for p in parts):
        raise ValueError("All parts must have the same measure count to apply a synchronized Vi-de cut")
    if start_bar < 1 or end_bar < start_bar or end_bar > n_bars:
        raise ValueError(f"Cut range [{start_bar}, {end_bar}] out of bounds for {n_bars}-measure score")
    if mode == "excise" and (end_bar - start_bar + 1) >= n_bars:
        raise ValueError("Cannot excise all measures in a score")

    norm_cut_id = cut_id.strip() or "1"
    cut_hash = _vide_hash(norm_cut_id)
    warnings: list[str] = []
    cut_len = end_bar - start_bar + 1

    if mode == "mark":
        # Remove only exact previous markers belonging to this cut_id (collision-free hash prefix — LIB12 & LIB13!)
        cut_prefix = f"{_VIDE_PREFIX}{cut_hash}-"
        for d in list(root.findall(".//direction")):
            if (d.get("id") or "").startswith(cut_prefix):
                d.getparent().remove(d)
        used_ids = _collect_existing_ids(root)
        for p_idx, p in enumerate(parts):
            raw_pid = p.get("id") or f"__idx_{p_idx + 1}"
            part_hash = _vide_hash(f"{p_idx}:{raw_pid}")
            ms = p.findall("./measure")
            m_start = ms[start_bar - 1]
            m_end = ms[end_bar - 1]
            _clear_multimeasure_rest_hints(p)
            # B3: Also dedup MuseScore round-tripped Vi-/–de directions (where MS4 stripped direction@id)
            for target_m, expected_txt in ((m_start, "Vi–"), (m_end, "–de")):
                for d in list(target_m.findall("./direction")):
                    if (d.get("id") or "").startswith(_VIDE_PREFIX):
                        continue
                    dts = d.findall("./direction-type")
                    if len(dts) == 1 and d.find("./sound") is None:
                        chs = [c for c in dts[0] if isinstance(c.tag, str)]
                        if len(chs) == 1 and chs[0].tag == "words" and (chs[0].text or "").strip() == expected_txt:
                            target_m.remove(d)
            ins_pos = 0
            for ch in m_start:
                if not isinstance(ch.tag, str) or ch.tag in ("print", "attributes", "barline"):
                    ins_pos += 1
                else:
                    break
            m_start.insert(ins_pos, _make_vide_direction("Vi–", cut_hash, part_hash, "start", used_ids))
            end_pos = len(m_end)
            if end_pos > 0 and isinstance(m_end[-1].tag, str) and m_end[-1].tag == "barline":
                end_pos -= 1
            m_end.insert(end_pos, _make_vide_direction("–de", cut_hash, part_hash, "end", used_ids))
        _set_misc_field(root, f"gm:vide-cut-{cut_hash}", f"{norm_cut_id}:{start_bar}-{end_bar}:mark")
        return serialize_musicxml(root), {
            "mode": "mark",
            "cut_id": norm_cut_id,
            "cut_range": [start_bar, end_bar],
            "cut_measure_count": cut_len,
            "remaining_measures": n_bars,
            "warnings": warnings,
        }

    # mode == "excise"
    carried_attrs_count = 0
    ties_cleaned = 0
    spanners_cleaned = 0
    surviving_numbers: list[str] = []

    for p_idx, p in enumerate(parts):
        pid = p.get("id") or f"P{p_idx + 1}"
        _clear_multimeasure_rest_hints(p)
        spanners_cleaned += _clean_cross_cut_spanners(p, start_bar, end_bar, warnings, pid)

        ms = p.findall("./measure")
        cut_slice = ms[start_bar - 1 : end_bar]

        # Determine running staff count up through end_bar
        known_staves = 1
        for m_scan in ms[:end_bar]:
            for attr in m_scan.findall("./attributes"):
                st_txt = (attr.findtext("staves") or "").strip()
                if st_txt.isdigit() and int(st_txt) > 0:
                    known_staves = int(st_txt)

        # Capture effective attribute state across cut_slice:
        # - LIB14: keep global (unnumbered) vs per-staff overrides distinct for key/time/transpose!
        # - LIB15: track mutually exclusive transpose vs for-part mode!
        carry_single: dict[str, etree._Element] = {}
        carry_global: dict[str, etree._Element] = {}
        carry_per_staff: dict[str, dict[str, etree._Element]] = {"key": {}, "time": {}, "transpose": {}}
        carry_clef: dict[str, etree._Element] = {}
        carry_staff_details: dict[str, etree._Element] = {}
        carry_for_parts: dict[str, etree._Element] = {}
        carry_trans_mode: Literal["transpose", "for-part"] | None = None

        for cm in cut_slice:
            for attr in cm.findall("./attributes"):
                for stag in ("divisions", "staves", "part-symbol"):
                    el = attr.find(stag)
                    if el is not None:
                        carry_single[stag] = copy.deepcopy(el)
                for scoped_tag in ("key", "time"):
                    for el in attr.findall(scoped_tag):
                        num_attr = el.get("number")
                        if not num_attr:
                            carry_global[scoped_tag] = copy.deepcopy(el)
                            carry_per_staff[scoped_tag].clear()
                        else:
                            carry_per_staff[scoped_tag][num_attr] = copy.deepcopy(el)
                for cl in attr.findall("clef"):
                    carry_clef[cl.get("number") or "1"] = copy.deepcopy(cl)
                for sd in attr.findall("staff-details"):
                    carry_staff_details[sd.get("number") or "1"] = copy.deepcopy(sd)
                trs = attr.findall("transpose")
                fps = attr.findall("for-part")
                if trs:
                    carry_trans_mode = "transpose"
                    carry_for_parts.clear()
                    for tr in trs:
                        num_attr = tr.get("number")
                        if not num_attr:
                            carry_global["transpose"] = copy.deepcopy(tr)
                            carry_per_staff["transpose"].clear()
                        else:
                            carry_per_staff["transpose"][num_attr] = copy.deepcopy(tr)
                elif fps:
                    # LIB30: Merge for-part per staff number so single-staff updates preserve other staves!
                    carry_trans_mode = "for-part"
                    carry_global.pop("transpose", None)
                    carry_per_staff["transpose"].clear()
                    for fp in fps:
                        num_fp = fp.get("number")
                        if not num_fp:
                            carry_for_parts.clear()
                            carry_for_parts["*"] = copy.deepcopy(fp)
                        else:
                            carry_for_parts[num_fp] = copy.deepcopy(fp)

        # Clean ONLY ties actually exiting prev_m into the cut (leaving internal ties in prev_m 100% intact!)
        if start_bar > 1:
            prev_m = ms[start_bar - 2]
            exiting_prev, _ = _measure_open_and_unmatched_ties(prev_m)
            for _k, note_list in exiting_prev.items():
                for n in note_list:
                    if _strip_tie_direction_on_note(n, "start"):
                        ties_cleaned += 1
                        warnings.append(f"声部 {pid} 第 {prev_m.get('number')} 小节末尾跨删节延音线已清理")

        # Clean ONLY ties entering next_m from the cut (leaving internal ties in next_m 100% intact!)
        if end_bar < n_bars:
            next_m = ms[end_bar]
            _, entering_next = _measure_open_and_unmatched_ties(next_m)
            for _k, note_list in entering_next.items():
                for n in note_list:
                    if _strip_tie_direction_on_note(n, "stop"):
                        ties_cleaned += 1
                        warnings.append(f"声部 {pid} 第 {next_m.get('number')} 小节开头跨删节延音线已清理")

            has_any_carry = bool(
                carry_single or carry_global or any(carry_per_staff.values())
                or carry_clef or carry_staff_details or carry_for_parts
            )
            if has_any_carry:
                open_attr = _ensure_opening_attributes(next_m)
                for stag, el in carry_single.items():
                    if open_attr.find(stag) is None:
                        _insert_ordered(open_attr, el, _ATTR_ORDER)
                        carried_attrs_count += 1

                def _backfill_scoped(tag_name: str) -> None:
                    nonlocal carried_attrs_count
                    existing_els = open_attr.findall(tag_name)
                    if any(not e.get("number") for e in existing_els):
                        return  # next_m already declares a global override for all staves
                    existing_nums = {e.get("number") for e in existing_els if e.get("number")}
                    g_el = carry_global.get(tag_name)
                    per_st = carry_per_staff[tag_name]
                    if g_el is not None:
                        if not existing_nums:
                            cl_g = copy.deepcopy(g_el)
                            cl_g.attrib.pop("id", None)  # LIB31: never clone duplicate xs:ID!
                            _insert_ordered(open_attr, cl_g, _ATTR_ORDER)
                            carried_attrs_count += 1
                        else:
                            # next_m overrides specific staff(s); materialize carried global onto other staves only!
                            for s_no in range(1, known_staves + 1):
                                s_str = str(s_no)
                                if s_str not in existing_nums and s_str not in per_st:
                                    scoped_copy = copy.deepcopy(g_el)
                                    scoped_copy.attrib.pop("id", None)  # LIB31: strip optional xs:ID to avoid duplicate ID!
                                    scoped_copy.set("number", s_str)
                                    _insert_ordered(open_attr, scoped_copy, _ATTR_ORDER)
                                    carried_attrs_count += 1
                    for num_k, el in sorted(per_st.items()):
                        if num_k not in existing_nums:
                            cl_el = copy.deepcopy(el)
                            cl_el.attrib.pop("id", None)
                            _insert_ordered(open_attr, cl_el, _ATTR_ORDER)
                            carried_attrs_count += 1

                _backfill_scoped("key")
                _backfill_scoped("time")

                existing_clefs = {(e.get("number") or "1") for e in open_attr.findall("clef")}
                for num_k, el in sorted(carry_clef.items()):
                    if num_k not in existing_clefs:
                        cl_el = copy.deepcopy(el)
                        cl_el.attrib.pop("id", None)
                        _insert_ordered(open_attr, cl_el, _ATTR_ORDER)
                        carried_attrs_count += 1

                existing_sd = {(e.get("number") or "1") for e in open_attr.findall("staff-details")}
                for num_k, el in sorted(carry_staff_details.items()):
                    if num_k not in existing_sd:
                        cl_el = copy.deepcopy(el)
                        cl_el.attrib.pop("id", None)
                        _insert_ordered(open_attr, cl_el, _ATTR_ORDER)
                        carried_attrs_count += 1

                # Respect MusicXML 4.0 XSD mutual exclusion between <transpose> and <for-part> + per-staff backfill (LIB15/LIB32)
                has_open_tr = open_attr.find("transpose") is not None
                open_fps = open_attr.findall("for-part")
                has_open_fp = bool(open_fps)
                if carry_trans_mode == "transpose" and not has_open_fp:
                    _backfill_scoped("transpose")
                elif carry_trans_mode == "for-part" and not has_open_tr:
                    if not any(not fp.get("number") for fp in open_fps):
                        existing_fp_nums = {fp.get("number") for fp in open_fps if fp.get("number")}
                        g_fp = carry_for_parts.get("*")
                        if g_fp is not None:
                            if not existing_fp_nums:
                                cl_fp = copy.deepcopy(g_fp)
                                cl_fp.attrib.pop("id", None)
                                _insert_ordered(open_attr, cl_fp, _ATTR_ORDER)
                                carried_attrs_count += 1
                            else:
                                for s_no in range(1, known_staves + 1):
                                    s_str = str(s_no)
                                    if s_str not in existing_fp_nums and s_str not in carry_for_parts:
                                        cl_fp = copy.deepcopy(g_fp)
                                        cl_fp.attrib.pop("id", None)
                                        cl_fp.set("number", s_str)
                                        _insert_ordered(open_attr, cl_fp, _ATTR_ORDER)
                                        carried_attrs_count += 1
                        for num_k, fp_el in sorted((k, v) for k, v in carry_for_parts.items() if k != "*"):
                            if num_k not in existing_fp_nums:
                                cl_fp = copy.deepcopy(fp_el)
                                cl_fp.attrib.pop("id", None)
                                _insert_ordered(open_attr, cl_fp, _ATTR_ORDER)
                                carried_attrs_count += 1

        for cm in cut_slice:
            p.remove(cm)

        rem = p.findall("./measure")
        if not preserve_measure_numbers:
            for new_i, rm in enumerate(rem, start=1):
                rm.set("number", str(new_i))
        if p_idx == 0:
            surviving_numbers = [rm.get("number") or str(i + 1) for i, rm in enumerate(rem)]

    _prune_empty_wrappers(root, ("technical", "articulations", "notations", "direction-type", "direction"))
    _set_misc_field(root, f"gm:vide-cut-{cut_hash}", f"{norm_cut_id}:{start_bar}-{end_bar}:excised")
    return serialize_musicxml(root), {
        "mode": "excise",
        "cut_id": norm_cut_id,
        "cut_range": [start_bar, end_bar],
        "cut_measure_count": cut_len,
        "remaining_measures": len(surviving_numbers),
        "surviving_measure_numbers": surviving_numbers,
        "carried_attributes": carried_attrs_count,
        "dangling_ties_cleaned": ties_cleaned,
        "dangling_spanners_cleaned": spanners_cleaned,
        "warnings": warnings,
    }


# Restrict rehearsal-layer matching strictly to annotation elements in valid parent hierarchy (LIB16!)
_REH_ALLOWED_PARENT = {
    "direction": "measure",
    "sound": "measure",
    "technical": "notations",
    "articulations": "notations",
    "dynamics": "notations",
    "slur": "notations",
}


def _find_rehearsal_elements(
    root: etree._Element,
    *,
    match_pencil_color: str | None = None,
) -> list[etree._Element]:
    out: list[etree._Element] = []
    matched_set: set[etree._Element] = set()
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if not (el.get("id") or "").startswith(_REH_PREFIX):
            continue
        req_parent = _REH_ALLOWED_PARENT.get(el.tag)
        if req_parent is None:
            continue
        parent = el.getparent()
        if parent is not None and parent.tag == req_parent:
            out.append(el)
            matched_set.add(el)

    if match_pencil_color:
        norm_col = _normalize_musicxml_color(match_pencil_color)
        for el in root.iter():
            if not isinstance(el.tag, str) or el in matched_set:
                continue
            col = (el.get("color") or "").strip().upper()
            if col != norm_col:
                continue
            parent = el.getparent()
            if parent is None or not isinstance(parent.tag, str):
                continue
            # Skip descendants of an already-matched gm-reh-* container to avoid double-counting
            anc = parent
            covered = False
            while anc is not None:
                if anc in matched_set:
                    covered = True
                    break
                anc = anc.getparent()
            if covered:
                continue
            gp = parent.getparent()
            gp_tag = gp.tag if (gp is not None and isinstance(gp.tag, str)) else ""
            if (
                (el.tag in ("slur", "dynamics") and parent.tag == "notations")
                or (parent.tag in ("technical", "articulations") and gp_tag == "notations")
                or (el.tag in ("words", "dynamics", "wedge") and parent.tag == "direction-type" and gp_tag == "direction")
            ):
                out.append(el)
                matched_set.add(el)

        # B1: MuseScore 4 MusicXML export drops `color` on `<slur type="stop">` and `<wedge type="stop">`.
        # Pair every matched slur/wedge span per part so matching continue/stop tags are stripped cleanly together!
        for part in root.findall("./part"):
            spans, _ = _collect_part_slur_spans(part)
            for sp in spans:
                if sp.ambiguous:
                    continue
                span_els = [e for e in (sp.start_el, *sp.continue_els, sp.stop_el) if e is not None]
                if any(e in matched_set for e in span_els):
                    for e in span_els:
                        if e not in matched_set:
                            out.append(e)
                            matched_set.add(e)

            open_wedges: dict[tuple[str, str], list[etree._Element]] = {}
            for m in part.findall("./measure"):
                for d in m.findall("./direction"):
                    staff = (d.findtext("./staff") or "1").strip()
                    for dt in d.findall("./direction-type"):
                        for w in dt.findall("./wedge"):
                            wtype = (w.get("type") or "").strip().lower()
                            wnum = (w.get("number") or "1").strip()
                            wkey = (staff, wnum)
                            if wtype in ("crescendo", "diminuendo"):
                                open_wedges[wkey] = [w]
                            elif wtype == "continue" and wkey in open_wedges:
                                open_wedges[wkey].append(w)
                            elif wtype == "stop" and wkey in open_wedges:
                                grp = open_wedges.pop(wkey)
                                grp.append(w)
                                if any(e in matched_set for e in grp):
                                    for e in grp:
                                        if e not in matched_set:
                                            out.append(e)
                                            matched_set.add(e)
    return out


def _direction_item_fingerprint(ch: etree._Element) -> tuple:
    """Canonical fingerprint for one child element inside `<direction-type>` (enables LIB35 item-level diff!)."""
    if ch.tag == "dynamics":
        sub = tuple((s.tag, (s.text or "").strip()) for s in ch if isinstance(s.tag, str))
        return ("dynamics", sub)
    if ch.tag in ("wedge", "pedal", "octave-shift", "dashes", "bracket"):
        return (ch.tag, (ch.get("number") or "1").strip(), (ch.get("type") or "").strip())
    if ch.tag == "metronome":
        return ("metronome", _metronome_label(ch) or "")
    return (ch.tag, " ".join("".join(ch.itertext()).split()))


def _iter_measure_directions_with_pos(
    measure: etree._Element,
    cur_div: Fraction,
) -> tuple[list[tuple[etree._Element, Fraction, str, str]], Fraction]:
    """Return `[(direction_el, abs_beat_q, staff, voice), ...]` honoring timeline, offset, and cues (LIB17!)."""
    div = cur_div
    cur_t = Fraction(0)
    out: list[tuple[etree._Element, Fraction, str, str]] = []
    for ch in measure:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            d = _parse_pos_fraction(ch.findtext("divisions"))
            if d is not None:
                div = d
        elif ch.tag == "backup":
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t = max(Fraction(0), cur_t - d / div)
        elif ch.tag == "forward":
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t += d / div
        elif ch.tag == "note":
            if ch.find("grace") is not None or ch.find("chord") is not None:
                continue
            d = _parse_pos_fraction(ch.findtext("duration"))
            if d is not None:
                cur_t += d / div
        elif ch.tag == "direction":
            off_txt = (ch.findtext("./offset") or "").strip()
            abs_t = cur_t
            if off_txt:
                try:
                    abs_t = cur_t + Fraction(off_txt) / div
                except ValueError:
                    pass
            staff = (ch.findtext("./staff") or "1").strip()
            voice = (ch.findtext("./voice") or "").strip()
            out.append((ch, abs_t, staff, voice))
    return out, div


def _collect_urtext_fingerprints(
    root: etree._Element,
) -> tuple[dict[tuple[str, int], Counter], dict[str, Counter], dict[str, int]]:
    """Build per-(part_id, measure_index) multiset Counter of Urtext items, paired slurs, and part measure counts."""
    fps: dict[tuple[str, int], Counter] = {}
    slur_fps: dict[str, Counter] = {}
    part_bar_counts: dict[str, int] = {}
    for p in root.findall("./part"):
        pid = p.get("id") or "P1"
        p_measures = p.findall("./measure")
        part_bar_counts[pid] = len(p_measures)
        div_d = Fraction(1)
        div_n = Fraction(1)
        el_to_full_pos: dict[etree._Element, tuple[int, tuple]] = {}
        for m_i, m in enumerate(p_measures):
            c = fps.setdefault((pid, m_i), Counter())
            dirs_pos, div_d = _iter_measure_directions_with_pos(m, div_d)
            for d, abs_t, staff, voice in dirs_pos:
                for dt in d.findall("./direction-type"):
                    for dch in dt:
                        if isinstance(dch.tag, str):
                            c[("ditem", abs_t, staff, voice, _direction_item_fingerprint(dch))] += 1
            _, el_to_key, div_n = _index_measure_all_notes(m, div_n)
            for n_el, n_key in el_to_key.items():
                el_to_full_pos[n_el] = (m_i, n_key)
                for nt in n_el.findall("./notations"):
                    for tech in nt.findall("./technical/*"):
                        if isinstance(tech.tag, str):
                            c[("tech", n_key, tech.tag, (tech.text or "").strip())] += 1
                    for art in nt.findall("./articulations/*"):
                        if isinstance(art.tag, str):
                            c[("art", n_key, art.tag)] += 1
                    for dyn in nt.findall("./dynamics/*"):
                        if isinstance(dyn.tag, str):
                            c[("ndyn", n_key, dyn.tag, (dyn.text or "").strip())] += 1
        sc = slur_fps.setdefault(pid, Counter())
        spans, _ = _collect_part_slur_spans(p)
        for sp in spans:
            if sp.start_note is not None and sp.stop_note is not None:
                s_pos = el_to_full_pos.get(sp.start_note)
                e_pos = el_to_full_pos.get(sp.stop_note)
                if s_pos is not None and e_pos is not None:
                    sc[(s_pos, e_pos)] += 1
    return fps, slur_fps, part_bar_counts


def _color_direction_item(ch: etree._Element, pencil_color: str) -> None:
    if ch.tag in ("words", "dynamics", "wedge"):
        ch.set("color", pencil_color)


def _get_raw_part_name(root: etree._Element, part_id: str) -> str:
    """Return raw `<part-name>` text without falling back to `part_id` (B2)."""
    for sp in root.findall("./part-list/score-part"):
        if (sp.get("id") or "") == part_id:
            return (sp.findtext("./part-name") or "").strip()
    return ""


def _align_parts_to_baseline(
    edited_root: etree._Element,
    base_root: etree._Element,
    base_bar_counts: dict[str, int],
) -> dict[str, str]:
    """Map each edited part@id -> Urtext baseline part@id safely across MuseScore P1..Pn renumbering (B2)."""
    edited_parts = edited_root.findall("./part")
    base_parts = base_root.findall("./part")
    base_ids = [bp.get("id") or "P1" for bp in base_parts]
    base_norm_names = {
        (bp.get("id") or "P1"): _norm_part_name(_get_raw_part_name(base_root, bp.get("id") or "P1"))
        for bp in base_parts
    }

    mapping: dict[str, str] = {}
    claimed_base: set[str] = set()

    # Pass 1: exact part@id match ONLY when raw <part-name> does not conflict (B2!)
    for p in edited_parts:
        pid = p.get("id") or "P1"
        if pid in base_bar_counts and pid not in claimed_base:
            ename = _norm_part_name(_get_raw_part_name(edited_root, pid))
            bname = base_norm_names.get(pid, "")
            if not ename or not bname or ename == bname:
                mapping[pid] = pid
                claimed_base.add(pid)

    # Pass 2: unique normalized <part-name> match among remaining unclaimed parts
    unmapped = [p for p in edited_parts if (p.get("id") or "P1") not in mapping]
    for p in list(unmapped):
        pid = p.get("id") or "P1"
        ename = _norm_part_name(_get_raw_part_name(edited_root, pid))
        if not ename:
            continue
        cands = [bid for bid in base_ids if bid not in claimed_base and base_norm_names.get(bid) == ename]
        if len(cands) == 1:
            mapping[pid] = cands[0]
            claimed_base.add(cands[0])
            unmapped.remove(p)

    # Pass 3: 1:1 positional alignment ONLY when part counts match & all remaining align cleanly by measure count
    if unmapped and len(edited_parts) == len(base_parts):
        rem_base = [bid for bid in base_ids if bid not in claimed_base]
        if len(unmapped) == len(rem_base):
            ok_pos = True
            for p, bid in zip(unmapped, rem_base):
                ename = _norm_part_name(_get_raw_part_name(edited_root, p.get("id") or "P1"))
                bname = base_norm_names.get(bid, "")
                if len(p.findall("./measure")) != base_bar_counts[bid]:
                    ok_pos = False
                    break
                if ename and bname and ename != bname:
                    ok_pos = False
                    break
            if ok_pos:
                for p, bid in zip(unmapped, rem_base):
                    mapping[p.get("id") or "P1"] = bid
                    claimed_base.add(bid)

    for p in edited_parts:
        pid = p.get("id") or "P1"
        if pid not in mapping:
            raise ValueError(
                f"Part {pid!r} not found in Urtext baseline ({sorted(base_bar_counts)}); "
                "refusing to tag rehearsal layer against mismatched parts."
            )
        bid = mapping[pid]
        cur_len = len(p.findall("./measure"))
        if cur_len != base_bar_counts[bid]:
            raise ValueError(
                f"Measure count mismatch on part {pid!r} (baseline {bid!r}): edited={cur_len} vs urtext={base_bar_counts[bid]}; "
                "refusing to tag rehearsal layer across unaligned measures."
            )
    return mapping


def tag_rehearsal_layer(
    edited_xml: bytes | str,
    urtext_baseline_xml: bytes | str,
    *,
    pencil_color: str = "#1E40AF",
) -> tuple[bytes, dict]:
    """Tag all annotations added relative to `urtext_baseline_xml` onto the non-destructive Rehearsal Pencil Layer."""
    pencil_color = _normalize_musicxml_color(pencil_color)
    root = parse_musicxml(edited_xml)
    base_root = parse_musicxml(urtext_baseline_xml)
    base_fps, base_slurs, base_bar_counts = _collect_urtext_fingerprints(base_root)

    # LIB34 + B2: Align edited parts to Urtext baseline (handling MuseScore P1..Pn renumbering) & verify bar counts
    edited_parts = root.findall("./part")
    part_id_map = _align_parts_to_baseline(root, base_root, base_bar_counts)

    used_ids = _collect_existing_ids(root)
    reh_ctr = [len(_find_rehearsal_elements(root))]
    tagged_dirs = 0
    tagged_tech = 0
    tagged_arts = 0
    tagged_dyns = 0
    tagged_slurs = 0

    for p in edited_parts:
        pid = p.get("id") or "P1"
        base_pid = part_id_map[pid]
        div_d = Fraction(1)
        div_n = Fraction(1)
        el_to_full_pos: dict[etree._Element, tuple[int, tuple]] = {}

        for m_i, m in enumerate(p.findall("./measure")):
            remaining_urtext = Counter(base_fps.get((base_pid, m_i), Counter()))
            dirs_pos, div_d = _iter_measure_directions_with_pos(m, div_d)
            for d, abs_t, staff, voice in dirs_pos:
                if (d.get("id") or "").startswith(_REH_PREFIX):
                    continue
                # LIB35: Item-level multiset diff inside each <direction-type> so adding a <words> to an existing
                # <direction-type> splits out ONLY the newly added child, keeping original Urtext words intact!
                kept_any = False
                added_dts_for_sibling: list[etree._Element] = []
                for dt in list(d.findall("./direction-type")):
                    elem_children = [ch for ch in dt if isinstance(ch.tag, str)]
                    added_children: list[etree._Element] = []
                    kept_children: list[etree._Element] = []
                    for ch in elem_children:
                        fp = ("ditem", abs_t, staff, voice, _direction_item_fingerprint(ch))
                        if remaining_urtext[fp] > 0:
                            remaining_urtext[fp] -= 1
                            kept_children.append(ch)
                        else:
                            added_children.append(ch)
                    if kept_children:
                        kept_any = True
                    if added_children:
                        if not kept_children:
                            added_dts_for_sibling.append(dt)
                        else:
                            new_dt = etree.Element("direction-type")
                            for ch in added_children:
                                dt.remove(ch)
                                _color_direction_item(ch, pencil_color)
                                new_dt.append(ch)
                            added_dts_for_sibling.append(new_dt)
                if not added_dts_for_sibling:
                    continue
                if not kept_any:
                    # Entire direction's direction-types are new -> hoist any <sound> with parent sound='yes' offset (LIB36)
                    if d.find("./sound") is not None:
                        _hoist_direction_sounds(d, m, m.index(d))
                    d.set("id", _next_reh_id(used_ids, reh_ctr))
                    for dt in d.findall("./direction-type"):
                        for ch in dt:
                            if isinstance(ch.tag, str):
                                _color_direction_item(ch, pencil_color)
                    tagged_dirs += 1
                else:
                    reh_d = etree.Element("direction", id=_next_reh_id(used_ids, reh_ctr))
                    if d.get("placement"):
                        reh_d.set("placement", d.get("placement"))
                    for dt in added_dts_for_sibling:
                        if dt.getparent() is d:
                            d.remove(dt)
                            for ch in dt:
                                if isinstance(ch.tag, str):
                                    _color_direction_item(ch, pencil_color)
                        reh_d.append(dt)
                    for meta_tag in ("offset", "voice", "staff"):
                        m_el = d.find(f"./{meta_tag}")
                        if m_el is not None:
                            reh_d.append(copy.deepcopy(m_el))
                    m.insert(m.index(d) + 1, reh_d)
                    tagged_dirs += 1

            # Cover ALL notated notes: main notes, chord sub-notes, grace notes, rests (LIB19!)
            _, el_to_key, div_n = _index_measure_all_notes(m, div_n)
            for n_el, n_key in el_to_key.items():
                el_to_full_pos[n_el] = (m_i, n_key)
                for nt in n_el.findall("./notations"):
                    for group_tag, fp_kind in (("technical", "tech"), ("articulations", "art"), ("dynamics", "ndyn")):
                        new_children: list[etree._Element] = []
                        for grp in list(nt.findall(f"./{group_tag}")):
                            if (grp.get("id") or "").startswith(_REH_PREFIX):
                                continue
                            for ch in list(grp):
                                if not isinstance(ch.tag, str):
                                    continue
                                if fp_kind in ("tech", "ndyn"):
                                    fp = (fp_kind, n_key, ch.tag, (ch.text or "").strip())
                                else:
                                    fp = (fp_kind, n_key, ch.tag)
                                if remaining_urtext[fp] > 0:
                                    remaining_urtext[fp] -= 1
                                else:
                                    grp.remove(ch)
                                    if group_tag != "dynamics":
                                        ch.set("color", pencil_color)
                                    new_children.append(ch)
                            if len(grp) == 0:
                                nt.remove(grp)
                        if new_children:
                            reh_grp = etree.Element(group_tag, id=_next_reh_id(used_ids, reh_ctr))
                            if group_tag == "dynamics":
                                reh_grp.set("color", pencil_color)
                            for ch in new_children:
                                reh_grp.append(ch)
                            _insert_ordered(nt, reh_grp, _NOTATIONS_ORDER)
                            if group_tag == "technical":
                                tagged_tech += len(new_children)
                            elif group_tag == "articulations":
                                tagged_arts += len(new_children)
                            else:
                                tagged_dyns += len(new_children)

        # Pairwise diff slurs across the entire part (LIB19 + B2!)
        remaining_slurs = Counter(base_slurs.get(base_pid, Counter()))
        cur_spans, _ = _collect_part_slur_spans(p)
        for sp in cur_spans:
            if sp.start_note is None or sp.stop_note is None or sp.start_el is None or sp.stop_el is None:
                continue
            if (sp.start_el.get("id") or "").startswith(_REH_PREFIX) and (sp.stop_el.get("id") or "").startswith(_REH_PREFIX):
                continue
            s_pos = el_to_full_pos.get(sp.start_note)
            e_pos = el_to_full_pos.get(sp.stop_note)
            if s_pos is None or e_pos is None:
                continue
            sig = (s_pos, e_pos)
            if remaining_slurs[sig] > 0:
                remaining_slurs[sig] -= 1
            else:
                if not (sp.start_el.get("id") or "").startswith(_REH_PREFIX):
                    sp.start_el.set("id", _next_reh_id(used_ids, reh_ctr))
                sp.start_el.set("color", pencil_color)
                if not (sp.stop_el.get("id") or "").startswith(_REH_PREFIX):
                    sp.stop_el.set("id", _next_reh_id(used_ids, reh_ctr))
                sp.stop_el.set("color", pencil_color)
                for cel in sp.continue_els:
                    if not (cel.get("id") or "").startswith(_REH_PREFIX):
                        cel.set("id", _next_reh_id(used_ids, reh_ctr))
                    cel.set("color", pencil_color)
                tagged_slurs += 1

    total_on_layer = len(_find_rehearsal_elements(root))
    _set_misc_field(root, "gm:rehearsal-layer-count", str(total_on_layer))
    return serialize_musicxml(root), {
        "newly_tagged_directions": tagged_dirs,
        "newly_tagged_technical": tagged_tech,
        "newly_tagged_articulations": tagged_arts,
        "newly_tagged_dynamics": tagged_dyns,
        "newly_tagged_slurs": tagged_slurs,
        "total_rehearsal_layer_items": total_on_layer,
    }


def inspect_rehearsal_layer(
    xml_bytes: bytes | str,
    *,
    pencil_color: str | None = "#1E40AF",
) -> dict:
    """Inspect all non-destructive Rehearsal Pencil Layer markings (ID-based and MuseScore round-tripped color-based)."""
    root = parse_musicxml(xml_bytes)
    els = _find_rehearsal_elements(root, match_pencil_color=pencil_color)
    by_tag: dict[str, int] = {}
    for el in els:
        by_tag[el.tag] = by_tag.get(el.tag, 0) + 1
    return {
        "total_rehearsal_layer_items": len(els),
        "by_tag": by_tag,
    }


def strip_rehearsal_layer(
    xml_bytes: bytes | str,
    *,
    pencil_color: str | None = "#1E40AF",
) -> tuple[bytes, dict]:
    """Remove all Rehearsal Pencil Layer markings (ID or MuseScore-round-tripped pencil color) to restore Urtext."""
    root = parse_musicxml(xml_bytes)
    removed = 0
    touched_directions: list[etree._Element] = []
    for el in list(_find_rehearsal_elements(root, match_pencil_color=pencil_color)):
        parent = el.getparent()
        if parent is not None:
            if parent.tag == "direction-type":
                gp = parent.getparent()
                if gp is not None and gp.tag == "direction" and gp not in touched_directions:
                    touched_directions.append(gp)
            parent.remove(el)
            removed += 1

    # Hoist <sound> before pruning any <direction> whose last <direction-type> was emptied (LIB36 + B1!)
    for d in touched_directions:
        for dt in list(d.findall("./direction-type")):
            if not any(isinstance(ch.tag, str) for ch in dt):
                d.remove(dt)
        if not d.findall("./direction-type") and d.getparent() is not None:
            if d.find("./sound") is not None and d.getparent().tag == "measure":
                m = d.getparent()
                _hoist_direction_sounds(d, m, m.index(d))
            d.getparent().remove(d)

    _prune_empty_wrappers(root, ("technical", "articulations", "dynamics", "notations", "direction-type", "direction"))
    _set_misc_field(root, "gm:rehearsal-layer-count", "0")
    return serialize_musicxml(root), {"removed_rehearsal_layer_items": removed}
