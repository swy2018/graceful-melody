"""v0.9.5 Berlin-Philharmonic Conductor & Principal Librarian Concert Suite.

Implements three high-craft orchestral workflows (100% MusicXML 4.0 XSD-compliant):
  1. `apply_orchestral_notation_hygiene`:
     - Automatic MusicXML 4.0 courtesy / cautionary accidentals (`cautionary="yes"`,
       optional `parentheses="yes"`) for next-measure cancellations, same-measure
       cross-octave cancellations (same-onset order-independent), and post-modulation
       key-signature changes (tracking inline `<divisions>` & `<key>`, Gould *Behind Bars*
       tied-over barline exclusion, and multi-voice `<backup>` timeline ordering).
     - Automatic closure of orphaned/unclosed `<wedge type="crescendo|diminuendo">` hairpins.
     - Safe removal of redundant consecutive sustained dynamics (`f -> f`, `p -> p`)
       with accurate barline (left vs right), `<rehearsal>`, text-modifier (`cresc.`/`subito`),
       note-attached `<notations><dynamics>`, and simultaneous `<wedge>` resets.
  2. `export_bowing_template` & `import_bowing_template`:
     - Portable Concertmaster Bowing & Articulation Master Package (`.gmbow.json`)
       capturing bowings (`up-bow`, `down-bow`, `harmonic`, etc.), articulations,
       fingerings/string numbers, slur spans, and string technique directives across
       ALL `<notations>` / `<technical>` / `<articulations>` sibling blocks.
     - XSD-compliant rehearsal-layer container tagging (`id="gm-reh-*"` strictly on
       sibling `<technical>`, `<articulations>`, `<direction>`, and `<slur>` — never
       leaf elements!), exact-name-first + unambiguous-role 1-to-1 matching, onset-accurate
       directive placement, mutual exclusion of `up-bow`/`down-bow`, and strict JSON validation.
  3. `analyze_percussion_assignment` & `build_percussion_assignment_pdf`:
     - Sequential inline `<transpose>` Timpani sounding-pitch set, drum count, and
       chronological pedal retuning timeline with tight-retuning warnings (`< 2` rest bars).
     - Optimal interval-graph coloring for Percussion battery player minimization
       with tightest-gap same-instrument affinity, changeover buffer, simultaneous
       collision matrix, and overflow-proof Urtext A4 Assignment Sheet PDF.
"""

from __future__ import annotations

import datetime as _dt
import math
import re
from fractions import Fraction

import fitz
from lxml import etree

from symscore.ops import _get_part_name, serialize_musicxml
from symscore.orchestra_librarian import (
    _NOTATIONS_ORDER,
    _REH_PREFIX,
    _collect_existing_ids,
    _collect_part_slur_spans,
    _ensure_notations,
    _find_rehearsal_elements,
    _hoist_direction_sounds,
    _index_measure_main_notes,
    _insert_ordered,
    _next_reh_id,
    _normalize_musicxml_color,
    _prune_empty_directions,
    _prune_empty_wrappers,
    _set_misc_field,
)
from symscore.orchestra_v092 import _pdf_font
from symscore.orchestra_v093 import (
    _fit_text_to_width,
    _insert_fitted_textbox,
    _midi_to_label,
    _new_report_page,
    _xml_safe_text,
    classify_orchestral_instrument,
)
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml

BOWING_TEMPLATE_SCHEMA = "graceful-melody-bowing-template/v1"

_NOTE_CHILD_ORDER = [
    "grace",
    "cue",
    "chord",
    "pitch",
    "unpitched",
    "rest",
    "duration",
    "tie",
    "instrument",
    "footnote",
    "level",
    "voice",
    "type",
    "dot",
    "accidental",
    "time-modification",
    "stem",
    "notehead",
    "notehead-text",
    "staff",
    "beam",
    "notations",
    "lyric",
    "play",
    "listen",
]

_SHARP_ORDER = ("F", "C", "G", "D", "A", "E", "B")
_FLAT_ORDER = ("B", "E", "A", "D", "G", "C", "F")
_ALTER_TO_ACCIDENTAL = {
    -2: "double-flat",
    -1: "flat",
    0: "natural",
    1: "sharp",
    2: "double-sharp",
}
_SUSTAINED_DYNAMICS = frozenset(
    {
        "pppppp",
        "ppppp",
        "pppp",
        "ppp",
        "pp",
        "p",
        "mp",
        "mf",
        "f",
        "ff",
        "fff",
        "ffff",
        "fffff",
        "ffffff",
    }
)
_DYNAMIC_WORDS_RESET_RE = re.compile(
    r"(?<!\w)(?:"
    r"cresc(?:endo)?\.?|dim(?:inuendo)?\.?|decresc(?:endo)?\.?|subito|sub\.|"
    r"morendo|smorz(?:ando)?\.?|perdendosi|calando|rinforz(?:ando)?\.?|"
    r"sforz(?:ando|ato)?\.?|allarg(?:ando)?\.?|meno\s+[pf]|pi[uù]\s+[pf]|"
    r"al\s+niente|niente|sotto\s+voce|mezza\s+voce|fp|sfz|sffz|rfz"
    r")(?!\w)",
    re.IGNORECASE,
)
_BOUNDARY_BAR_STYLES = frozenset({"light-light", "light-heavy", "heavy-light", "heavy-heavy"})

_BOWING_TECH_TAGS = (
    "up-bow",
    "down-bow",
    "harmonic",
    "open-string",
    "snap-pizzicato",
    "stopped",
    "heel",
    "toe",
)
_MUTUAL_EXCL_BOWS = frozenset({"up-bow", "down-bow"})
_ARTICULATION_TAGS = (
    "staccato",
    "tenuto",
    "accent",
    "strong-accent",
    "spiccato",
    "detached-legato",
    "staccatissimo",
)
_STRING_DIRECTIVE_RE = re.compile(
    r"(?:\bget\.(?!\w)|"
    r"\bsourd\.(?!\w)|"
    r"\b(?:sordin[aeio]|sord\.?)\s+(?:via|off)\b|"
    r"\b(?:"
    r"pizz|arco|con\s+(?:la\s+|le\s+|il\s+|i\s+)?sord(?:in[aeio])?|senza\s+(?:la\s+|le\s+|il\s+|i\s+)?sord(?:in[aeio])?|"
    r"mit\s+d[äa]mpfern?|ohne\s+d[äa]mpfern?|d[äa]mpfer\s+(?:ab|weg|wegnehmen|auf|entfernen|abnehmen)|"
    r"avec\s+(?:la\s+|les\s+|l['’])?sourd(?:ines?)?|sans\s+(?:la\s+|les\s+|l['’])?sourd(?:ines?)?|"
    r"(?:[ôo]te[zr]|enleve[zr]|retire[zr]|mette[zr])(?:\s+\S+){0,4}\s+(?:la\s+|les\s+|l['’])?sourd(?:ines?)?|"
    r"(?:via|togliere|togliete)(?:\s+\S+){0,3}\s+(?:la\s+|le\s+|il\s+|i\s+)?sord(?:in[aeio])?|"
    r"sourdines?|sul\s+tasto|sul\s+pont(?:icello)?|col\s+legno|"
    r"spicc(?:ato)?|martel[ée]?|div(?:isi)?|unis|a\s+la\s+punta|"
    r"am\s+frosch|al\s+tallone|flautando|non\s+vib|molto\s+vib|"
    r"punta\s+d'arco|au\s+talon|sur\s+la\s+touche|ord|naturale"
    r")\.?(?!\w))",
    re.IGNORECASE,
)

_STEP_TO_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def _parse_pos_fraction(raw: str | None) -> Fraction | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    try:
        v = Fraction(s)
        return v if v > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def _parse_pos_int(val: object, field_name: str) -> int:
    """Strictly parse a positive integer JSON field, rejecting booleans/floats/lists/dicts (B02)."""
    if isinstance(val, bool):
        raise ValueError(f"Field '{field_name}' must be a positive integer, got bool")
    if isinstance(val, int):
        iv = val
    elif isinstance(val, str) and val.strip().isdigit():
        iv = int(val.strip())
    else:
        raise ValueError(f"Field '{field_name}' must be a positive integer, got {type(val).__name__}")
    if iv < 1:
        raise ValueError(f"Field '{field_name}' must be >= 1, got {iv}")
    return iv


def _require_list_field(obj: dict, key: str, *, default_empty: bool = True) -> list:
    val = obj.get(key)
    if val is None and default_empty:
        return []
    if not isinstance(val, list):
        raise ValueError(f"Field '{key}' must be a JSON list, got {type(val).__name__}")
    return val


def _fifths_to_key_map(fifths: int) -> dict[str, int]:
    """Return `{step: alter}` map for a MusicXML `<fifths>` key signature."""
    km = {s: 0 for s in ("C", "D", "E", "F", "G", "A", "B")}
    f = int(fifths)
    if f > 0:
        for i in range(min(f, 14)):
            km[_SHARP_ORDER[i % 7]] += 1
    elif f < 0:
        for i in range(min(-f, 14)):
            km[_FLAT_ORDER[i % 7]] -= 1
    return km


def _parse_key_element(key_el: etree._Element) -> dict[str, int] | None:
    """Parse standard `<fifths>` or non-traditional `<key-step>/<key-alter>` key signature."""
    fifths_txt = key_el.findtext("fifths")
    if fifths_txt is not None and fifths_txt.strip():
        try:
            return _fifths_to_key_map(int(float(fifths_txt.strip())))
        except ValueError:
            return None
    steps = key_el.findall("key-step")
    if steps:
        km = {s: 0 for s in ("C", "D", "E", "F", "G", "A", "B")}
        children = list(key_el)
        for idx, ch in enumerate(children):
            if ch.tag == "key-step" and (ch.text or "").strip().upper() in km:
                step = (ch.text or "").strip().upper()
                alter = 0
                if idx + 1 < len(children) and children[idx + 1].tag == "key-alter":
                    try:
                        alter = int(round(float((children[idx + 1].text or "0").strip())))
                    except ValueError:
                        alter = 0
                km[step] = alter
        return km
    return None


def _note_alter_int(pitch_el: etree._Element) -> int | None:
    """Return exact integer alteration in {-2..2}, or None for microtones."""
    alt_txt = pitch_el.findtext("alter")
    if alt_txt is None or not alt_txt.strip():
        return 0
    try:
        val = float(alt_txt.strip())
    except ValueError:
        return None
    iv = int(round(val))
    if abs(val - iv) > 1e-6 or iv not in _ALTER_TO_ACCIDENTAL:
        return None
    return iv


def _is_tied_stop_continuation(note_el: etree._Element) -> bool:
    """True when `<note>` continues a tie (`<tie type="stop"/>`) rather than starting a fresh attack."""
    has_stop = any((t.get("type") or "").strip() == "stop" for t in note_el.findall("./tie"))
    if not has_stop:
        has_stop = any((t.get("type") or "").strip() == "stop" for t in note_el.findall("./notations/tied"))
    return has_stop


def _make_wedge_stop_direction(number: str, staff: str, multi_staff: bool) -> etree._Element:
    d = etree.Element("direction")
    dt = etree.SubElement(d, "direction-type")
    w = etree.SubElement(dt, "wedge", type="stop")
    if number and number != "1":
        w.set("number", number)
    if multi_staff and staff:
        st_el = etree.SubElement(d, "staff")
        st_el.text = staff
    return d


def _direction_single_sustained_dynamic(direction_el: etree._Element) -> tuple[etree._Element, str] | None:
    """Return `(dynamics_el, tag_name)` if direction contains a single sustained dynamic (not accent/sfz)."""
    dyn_els = direction_el.findall("./direction-type/dynamics")
    if len(dyn_els) != 1:
        return None
    dyn = dyn_els[0]
    tags = [c.tag for c in dyn if isinstance(c.tag, str)]
    if len(tags) == 1 and tags[0] in _SUSTAINED_DYNAMICS:
        return dyn, tags[0]
    return None


def _barline_is_structural_boundary(bl: etree._Element) -> bool:
    if bl.find("repeat") is not None or bl.find("ending") is not None:
        return True
    bs = (bl.findtext("bar-style") or "").strip().lower()
    return bs in _BOUNDARY_BAR_STYLES


# =============================================================================
# 1. Orchestral Courtesy Accidentals & Wedge / Dynamic Hygiene
# =============================================================================

def apply_orchestral_notation_hygiene(
    xml_bytes: bytes,
    *,
    cautionary_style: str = "parentheses",
    add_courtesy_next_bar: bool = True,
    add_courtesy_cross_octave: bool = True,
    close_unclosed_wedges: bool = True,
    dedup_consecutive_dynamics: bool = True,
    part_ids: list[str] | None = None,
) -> tuple[bytes, dict]:
    """Insert orchestral courtesy/cautionary accidentals, close unclosed wedges, and strip duplicate dynamics."""
    style = (cautionary_style or "parentheses").strip().lower()
    if style not in ("parentheses", "plain"):
        raise ValueError(f"Unsupported cautionary_style: {cautionary_style!r} (expected 'parentheses' or 'plain')")

    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("MusicXML contains no <part> elements.")

    allowed_pids = {p.strip() for p in part_ids if p and p.strip()} if part_ids else None

    total_courtesy = 0
    courtesy_next_bar = 0
    courtesy_cross_oct = 0
    courtesy_post_mod = 0
    wedges_closed = 0
    dup_dyns_removed = 0
    xsd_quirk_total = 0
    per_part: list[dict] = []

    for part in parts:
        pid = part.get("id") or ""
        if allowed_pids is not None and pid not in allowed_pids:
            continue
        pname = _get_part_name(root, pid) or pid
        measures = part.findall("./measure")

        max_staves = 1
        for st_el in part.findall(".//attributes/staves"):
            txt = (st_el.text or "").strip()
            if txt.isdigit():
                max_staves = max(max_staves, int(txt))
        multi_staff = max_staves > 1

        staff_keys: dict[str, dict[str, int]] = {
            str(i): _fifths_to_key_map(0) for i in range(1, max_staves + 1)
        }
        prev_bar_altered: dict[str, dict[str, set[int]]] = {}  # staff -> step -> set(octaves)
        open_wedges: dict[tuple[str, str], bool] = {}          # (staff, number) -> open
        last_dyn: dict[tuple[str, str], tuple[str, int]] = {}  # (staff, voice) -> (dyn_tag, m_i)

        p_courtesy = 0
        p_wedges = 0
        p_dups = 0
        div = Fraction(1)

        for m_i, m in enumerate(measures):
            # Single-pass inline timeline extraction honoring mid-measure <divisions>, <key>, <backup>, <forward> (B07/B12)
            cur_t = Fraction(0)
            last_onset = Fraction(0)
            has_left_boundary = False
            has_right_boundary = False
            events: list[tuple[Fraction, int, str, etree._Element]] = []

            for idx_c, ch in enumerate(list(m)):
                if not isinstance(ch.tag, str):
                    continue
                if ch.tag == "attributes":
                    d_val = _parse_pos_fraction(ch.findtext("divisions"))
                    if d_val is not None:
                        div = d_val
                    if ch.findall("./key"):
                        events.append((cur_t, idx_c, "attr_key", ch))
                elif ch.tag == "backup":
                    d_val = _parse_pos_fraction(ch.findtext("duration"))
                    if d_val is not None:
                        cur_t = max(Fraction(0), cur_t - d_val / div)
                elif ch.tag == "forward":
                    d_val = _parse_pos_fraction(ch.findtext("duration"))
                    if d_val is not None:
                        cur_t += d_val / div
                elif ch.tag == "barline":
                    if _barline_is_structural_boundary(ch):
                        loc = (ch.get("location") or "right").strip().lower()
                        if loc == "left":
                            has_left_boundary = True
                        else:
                            has_right_boundary = True
                elif ch.tag == "direction":
                    # Honor direction <offset> for timeline placement
                    off_q = Fraction(0)
                    off_txt = (ch.findtext("offset") or "").strip()
                    if off_txt:
                        try:
                            off_q = Fraction(off_txt) / div
                        except (ValueError, ZeroDivisionError):
                            off_q = Fraction(0)
                    events.append((max(Fraction(0), cur_t + off_q), idx_c, "direction", ch))
                elif ch.tag == "note":
                    is_grace = ch.find("grace") is not None
                    is_chord = ch.find("chord") is not None
                    d_val = _parse_pos_fraction(ch.findtext("duration"))
                    dur_q = (d_val / div) if (not is_grace and d_val is not None) else Fraction(0)
                    if is_grace:
                        onset = cur_t
                    elif is_chord:
                        onset = last_onset
                    else:
                        onset = cur_t
                        last_onset = onset
                        cur_t += dur_q
                    events.append((onset, idx_c, "note", ch))

            if has_left_boundary:
                last_dyn.clear()

            # Sort measure events chronologically by musical onset (keeping kind priority: attr_key -> direction -> note)
            kind_prio = {"attr_key": 0, "direction": 1, "note": 2}
            events.sort(key=lambda item: (item[0], kind_prio.get(item[2], 9), item[1]))

            cur_bar_stated: dict[str, set[tuple[str, int]]] = {}
            cur_bar_altered: dict[str, dict[str, set[int]]] = {}
            key_changed_steps: dict[str, set[str]] = {}
            has_key_change_in_bar = False

            # Group events by identical onset so same-onset chord/voice cross-octave checks are order-independent (B12)
            pos = 0
            n_ev = len(events)
            while pos < n_ev:
                onset_now = events[pos][0]
                batch: list[tuple[Fraction, int, str, etree._Element]] = []
                while pos < n_ev and events[pos][0] == onset_now:
                    batch.append(events[pos])
                    pos += 1

                # 1. Apply any inline <attributes><key> at this onset
                for _, _, kind, el in batch:
                    if kind != "attr_key":
                        continue
                    for k_el in el.findall("./key"):
                        km = _parse_key_element(k_el)
                        if km is None:
                            continue
                        k_num = (k_el.get("number") or "").strip()
                        target_staves = [k_num] if k_num else list(staff_keys.keys())
                        for sk in target_staves:
                            old_km = staff_keys.get(sk, _fifths_to_key_map(0))
                            if m_i > 0 or onset_now > 0:
                                changed = {s for s in km if km[s] != old_km.get(s, 0)}
                                if changed:
                                    key_changed_steps.setdefault(sk, set()).update(changed)
                                    has_key_change_in_bar = True
                            staff_keys[sk] = dict(km)

                # 2. Process <direction> events at this onset (rehearsals, text modifiers, dynamics, wedges — B07)
                if close_unclosed_wedges or dedup_consecutive_dynamics:
                    for _, _, kind, ch in batch:
                        if kind != "direction":
                            continue
                        sk = (ch.findtext("staff") or "1").strip()
                        vc = (ch.findtext("voice") or "1").strip()

                        # Rehearsal marks reset consecutive-dynamic deduplication inline
                        if ch.find("./direction-type/rehearsal") is not None:
                            last_dyn.clear()

                        # Text dynamic modifiers (`cresc.`, `dim.`, `subito`, `morendo`, etc.) reset staff tracker
                        for w_el in ch.findall("./direction-type/words"):
                            wtxt = (w_el.text or "").strip()
                            if wtxt and _DYNAMIC_WORDS_RESET_RE.search(wtxt):
                                for k_dv in list(last_dyn.keys()):
                                    if k_dv[0] == sk:
                                        last_dyn.pop(k_dv, None)
                                break

                        # Process <dynamics> BEFORE clearing for a simultaneous <wedge> in the same <direction> (B07)
                        if dedup_consecutive_dynamics:
                            dyn_els = ch.findall("./direction-type/dynamics")
                            if dyn_els:
                                single = _direction_single_sustained_dynamic(ch)
                                if single is None:
                                    last_dyn.pop((sk, vc), None)
                                else:
                                    dyn_el, tag_name = single
                                    prev = last_dyn.get((sk, vc))
                                    if prev is not None and prev[0] == tag_name and (m_i - prev[1]) <= 1:
                                        dt_parent = dyn_el.getparent()
                                        if dt_parent is not None:
                                            dt_parent.remove(dyn_el)
                                            if len(dt_parent) == 0:
                                                ch.remove(dt_parent)
                                        if ch.find("./direction-type") is None and ch.getparent() is m:
                                            idx_d = list(m).index(ch)
                                            _hoist_direction_sounds(ch, m, idx_d)
                                            m.remove(ch)
                                        dup_dyns_removed += 1
                                        p_dups += 1
                                        last_dyn[(sk, vc)] = (tag_name, m_i)
                                    else:
                                        last_dyn[(sk, vc)] = (tag_name, m_i)

                        wedges = ch.findall("./direction-type/wedge")
                        if wedges:
                            for k_dv in list(last_dyn.keys()):
                                if k_dv[0] == sk:
                                    last_dyn.pop(k_dv, None)
                            if close_unclosed_wedges:
                                for w in wedges:
                                    wtype = (w.get("type") or "").strip().lower()
                                    wnum = (w.get("number") or "1").strip()
                                    wkey = (sk, wnum)
                                    if wtype in ("crescendo", "diminuendo"):
                                        if open_wedges.get(wkey) and ch.getparent() is m:
                                            stop_dir = _make_wedge_stop_direction(wnum, sk, multi_staff)
                                            idx_here = list(m).index(ch)
                                            m.insert(idx_here, stop_dir)
                                            wedges_closed += 1
                                            p_wedges += 1
                                        open_wedges[wkey] = True
                                    elif wtype == "stop":
                                        open_wedges.pop(wkey, None)

                # 3. Collect notes at this onset: pre-scan same-onset altered octaves for order-independent cross-octave (B12)
                onset_notes = [el for _, _, kind, el in batch if kind == "note"]
                if onset_notes:
                    # Note-attached <notations><dynamics> resets consecutive-dynamic tracker (B07)
                    if dedup_consecutive_dynamics:
                        for n in onset_notes:
                            if n.find("./notations/dynamics") is not None:
                                n_sk = (n.findtext("staff") or "1").strip()
                                n_vc = (n.findtext("voice") or "1").strip()
                                last_dyn.pop((n_sk, n_vc), None)

                    if add_courtesy_next_bar or add_courtesy_cross_octave:
                        onset_altered: dict[str, dict[str, set[int]]] = {}
                        parsed_notes: list[tuple[etree._Element, str, str, int, int]] = []
                        for n in onset_notes:
                            if n.find("rest") is not None or n.find("cue") is not None or n.find("unpitched") is not None:
                                continue
                            p_el = n.find("./pitch")
                            if p_el is None:
                                continue
                            step = (p_el.findtext("step") or "").strip().upper()
                            oct_txt = (p_el.findtext("octave") or "").strip()
                            if step not in _STEP_TO_PC or not oct_txt.lstrip("-").isdigit():
                                continue
                            octv = int(oct_txt)
                            alter = _note_alter_int(p_el)
                            if alter is None:
                                continue
                            sk = (n.findtext("staff") or "1").strip()
                            if sk not in staff_keys:
                                staff_keys[sk] = _fifths_to_key_map(0)
                            parsed_notes.append((n, sk, step, octv, alter))
                            if alter != staff_keys[sk].get(step, 0):
                                onset_altered.setdefault(sk, {}).setdefault(step, set()).add(octv)

                        for n, sk, step, octv, alter in parsed_notes:
                            km = staff_keys[sk]
                            key_alt = km.get(step, 0)
                            stated = cur_bar_stated.setdefault(sk, set())
                            cur_alt_map = cur_bar_altered.setdefault(sk, {})
                            prev_alt_map = prev_bar_altered.get(sk, {})
                            tied_cont = _is_tied_stop_continuation(n)
                            has_acc = n.find("./accidental") is not None

                            if not has_acc and not tied_cont and (step, octv) not in stated:
                                reason = None
                                if add_courtesy_next_bar and step in key_changed_steps.get(sk, set()) and alter == key_alt:
                                    reason = "post_mod"
                                elif add_courtesy_cross_octave and alter == key_alt:
                                    combined_octs = cur_alt_map.get(step, set()) | onset_altered.get(sk, {}).get(step, set())
                                    if any(o != octv for o in combined_octs):
                                        reason = "cross_oct"
                                if reason is None and add_courtesy_next_bar and alter == key_alt:
                                    prev_octs = prev_alt_map.get(step, set())
                                    if octv in prev_octs or (add_courtesy_cross_octave and bool(prev_octs)):
                                        reason = "next_bar"

                                if reason is not None:
                                    acc_el = etree.Element("accidental", cautionary="yes")
                                    if style == "parentheses":
                                        acc_el.set("parentheses", "yes")
                                    acc_el.text = _ALTER_TO_ACCIDENTAL[alter]
                                    _insert_ordered(n, acc_el, _NOTE_CHILD_ORDER)
                                    total_courtesy += 1
                                    p_courtesy += 1
                                    if reason == "post_mod":
                                        courtesy_post_mod += 1
                                    elif reason == "cross_oct":
                                        courtesy_cross_oct += 1
                                    else:
                                        courtesy_next_bar += 1

                            if not tied_cont or has_acc:
                                stated.add((step, octv))
                            if alter != key_alt:
                                cur_alt_map.setdefault(step, set()).add(octv)
                            else:
                                if step in cur_alt_map and octv in cur_alt_map[step] and not tied_cont:
                                    cur_alt_map[step].discard(octv)

            if add_courtesy_next_bar or add_courtesy_cross_octave:
                # If a mid-measure key change occurred, keep only alterations relative to the ending key of the bar
                prev_bar_altered = cur_bar_altered
                _ = has_key_change_in_bar

            # Right-barline repeat/ending/double barline resets dynamics AFTER bar m for bar m+1 (B07)
            if has_right_boundary:
                last_dyn.clear()

        # Close any wedges still open at the end of the part (insert strictly before right barline!)
        if close_unclosed_wedges and open_wedges and measures:
            last_m = measures[-1]
            insert_pos = len(last_m)
            for idx_b, el_b in enumerate(last_m):
                if isinstance(el_b.tag, str) and el_b.tag == "barline" and (el_b.get("location") or "right") == "right":
                    insert_pos = idx_b
                    break
            for (sk, wnum) in sorted(open_wedges.keys()):
                stop_dir = _make_wedge_stop_direction(wnum, sk, multi_staff)
                last_m.insert(insert_pos, stop_dir)
                insert_pos += 1
                wedges_closed += 1
                p_wedges += 1

        _prune_empty_directions(part)
        p_xsd_map = _sanitize_musicxml40_xsd_quirks(part)
        p_xsd = p_xsd_map["accidental_marks_sanitized"] + p_xsd_map["directions_reordered"]
        xsd_quirk_total += p_xsd

        per_part.append(
            {
                "part_id": pid,
                "part_name": pname,
                "courtesy_added": p_courtesy,
                "wedges_closed": p_wedges,
                "duplicate_dynamics_removed": p_dups,
                "xsd_quirks_sanitized": p_xsd,
            }
        )

    out_bytes = etree.tostring(root, encoding="utf-8", xml_declaration=True)
    report = {
        "cautionary_style": style,
        "courtesy_added": total_courtesy,
        "courtesy_next_bar": courtesy_next_bar,
        "courtesy_cross_octave": courtesy_cross_oct,
        "courtesy_post_modulation": courtesy_post_mod,
        "wedges_closed": wedges_closed,
        "duplicate_dynamics_removed": dup_dyns_removed,
        "xsd_quirks_sanitized": xsd_quirk_total,
        "total_fixes": total_courtesy + wedges_closed + dup_dyns_removed + xsd_quirk_total,
        "per_part": per_part,
        "summary_zh": (
            f"乐谱规范清理完成：补全 {total_courtesy} 处礼貌临时记号"
            f"（跨小节 {courtesy_next_bar} / 跨八度 {courtesy_cross_oct} / 转调后 {courtesy_post_mod}）、"
            f"闭合 {wedges_closed} 处未闭合渐强弱线、清理 {dup_dyns_removed} 处连续重复力度。"
        ),
        "summary_en": (
            f"Notation hygiene complete: added {total_courtesy} courtesy accidentals "
            f"(next-bar {courtesy_next_bar}, cross-octave {courtesy_cross_oct}, post-mod {courtesy_post_mod}), "
            f"closed {wedges_closed} unclosed wedges, removed {dup_dyns_removed} duplicate dynamics."
        ),
    }
    return out_bytes, report


# =============================================================================
# 2. Concertmaster Bowing Master Package (.gmbow.json) Export & Import
# =============================================================================

def _canonical_section_role(part_name: str, fallback_idx: int) -> str:
    """Derive a specific cross-edition orchestral section role without colliding sub-instruments (B13/GM9_11/GM9_12)."""
    cls = classify_orchestral_instrument(part_name)
    slot = cls.get("daniels_slot") or "other"
    sub = int(cls.get("sub_num") or 0)
    if slot in ("vln1", "vln2", "vla", "vc", "cb"):
        base = {
            "vln1": "violin_1",
            "vln2": "violin_2",
            "vla": "viola",
            "vc": "cello",
            "cb": "contrabass",
        }[slot]
        if slot in ("vla", "vc", "cb") and sub > 0:
            return f"{base}_{sub}"
        return base
    # GM9_11: Never collapse generic multi-instrument buckets (perc/solo/other/generic Plk.) onto a single role!
    cue_slug = re.sub(r"[^a-z0-9]+", "_", str(cls.get("cue") or "").lower()).strip("_")
    if slot not in ("other", "perc", "solo") and cue_slug and cue_slug not in ("plk", "perc", "inst", "solo"):
        return f"{cue_slug}_{sub}" if sub > 0 else cue_slug
    slug = re.sub(r"[^a-z0-9]+", "_", (part_name or "").lower()).strip("_")
    return slug or f"part_{fallback_idx + 1}"


def _norm_part_key(name: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (name or "").lower())


def _extract_work_title(root: etree._Element) -> str:
    for xp in ("./work/work-title", "./movement-title"):
        el = root.find(xp)
        if el is not None and (el.text or "").strip():
            return (el.text or "").strip()
    return "Untitled Score"


def export_bowing_template(
    xml_bytes: bytes,
    *,
    edition_name: str = "",
    conductor: str = "",
    concertmaster: str = "",
    strings_only: bool = True,
    include_articulations: bool = True,
    include_fingerings: bool = True,
    include_slurs: bool = True,
    include_text_directives: bool = True,
) -> dict:
    """Export an edition-independent Concertmaster Bowing & Articulation Master Package (`.gmbow.json`)."""
    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("MusicXML contains no <part> elements.")

    part_entries: list[tuple[int, etree._Element, str, dict]] = []
    for idx, p in enumerate(parts):
        pid = p.get("id") or f"P{idx + 1}"
        pname = _get_part_name(root, pid) or pid
        cls = classify_orchestral_instrument(pname)
        part_entries.append((idx, p, pname, cls))

    if strings_only:
        str_entries = [e for e in part_entries if e[3].get("family") == "strings"]
        selected = str_entries if str_entries else part_entries
    else:
        selected = part_entries

    sections: list[dict] = []
    total_bowings = 0
    total_arts = 0
    total_fings = 0
    total_slurs = 0
    total_dirs = 0
    max_measures = 0

    for idx, part, pname, cls in selected:
        pid = part.get("id") or f"P{idx + 1}"
        role = _canonical_section_role(pname, idx)
        measures = part.findall("./measure")
        max_measures = max(max_measures, len(measures))
        div = Fraction(1)

        note_marks: list[dict] = []
        directives: list[dict] = []
        note_el_to_pos: dict[etree._Element, tuple[int, str, str, str]] = {}

        for m_i, m in enumerate(measures):
            bar_1 = m_i + 1
            m_num = (m.get("number") or str(bar_1)).strip()
            main_idx, div = _index_measure_main_notes(m, div)
            for (voice, staff, onset_q), (note_el, _dur_q) in sorted(
                main_idx.items(), key=lambda kv: (kv[0][2], kv[0][1], kv[0][0])
            ):
                onset_str = str(onset_q)
                note_el_to_pos[note_el] = (bar_1, voice, staff, onset_str)

                # B04: Inspect ALL <notations>, ALL <technical>, and ALL <articulations> sibling containers!
                bowings: list[str] = []
                fings: list[str] = []
                strings_num: list[str] = []
                arts: list[str] = []
                for notations in note_el.findall("./notations"):
                    for tech in notations.findall("./technical"):
                        for btag in _BOWING_TECH_TAGS:
                            if tech.find(btag) is not None and btag not in bowings:
                                bowings.append(btag)
                        if include_fingerings:
                            for f_el in tech.findall("fingering"):
                                ft = _xml_safe_text((f_el.text or "").strip())
                                if ft and ft not in fings:
                                    fings.append(ft)
                            for s_el in tech.findall("string"):
                                st = (s_el.text or "").strip()
                                if st.isdigit() and int(st) >= 1 and st not in strings_num:
                                    strings_num.append(st)
                    if include_articulations:
                        for art_el in notations.findall("./articulations"):
                            for atag in _ARTICULATION_TAGS:
                                if art_el.find(atag) is not None and atag not in arts:
                                    arts.append(atag)

                if bowings or arts or fings or strings_num:
                    entry: dict = {
                        "bar": bar_1,
                        "measure_number": m_num,
                        "voice": voice,
                        "staff": staff,
                        "onset_q": onset_str,
                    }
                    if bowings:
                        entry["bowings"] = bowings
                        total_bowings += len(bowings)
                    if arts:
                        entry["articulations"] = arts
                        total_arts += len(arts)
                    if fings:
                        entry["fingerings"] = fings
                        total_fings += len(fings)
                    if strings_num:
                        entry["strings"] = strings_num
                        total_fings += len(strings_num)
                    note_marks.append(entry)

            if include_text_directives:
                cur_t = Fraction(0)
                cur_div_dir = div
                for ch in m:
                    if not isinstance(ch.tag, str):
                        continue
                    if ch.tag == "attributes":
                        dv = _parse_pos_fraction(ch.findtext("divisions"))
                        if dv is not None:
                            cur_div_dir = dv
                    elif ch.tag == "backup":
                        dv = _parse_pos_fraction(ch.findtext("duration"))
                        if dv is not None:
                            cur_t = max(Fraction(0), cur_t - dv / cur_div_dir)
                    elif ch.tag == "forward":
                        dv = _parse_pos_fraction(ch.findtext("duration"))
                        if dv is not None:
                            cur_t += dv / cur_div_dir
                    elif ch.tag == "note" and ch.find("grace") is None and ch.find("chord") is None:
                        dv = _parse_pos_fraction(ch.findtext("duration"))
                        if dv is not None:
                            cur_t += dv / cur_div_dir
                    elif ch.tag == "direction":
                        d_staff = (ch.findtext("staff") or "1").strip()
                        d_place = (ch.get("placement") or "above").strip()
                        for w_el in ch.findall("./direction-type/words"):
                            txt = _xml_safe_text((w_el.text or "").strip())
                            if txt and _STRING_DIRECTIVE_RE.search(txt):
                                directives.append(
                                    {
                                        "bar": bar_1,
                                        "measure_number": m_num,
                                        "staff": d_staff,
                                        "onset_q": str(cur_t),
                                        "placement": d_place,
                                        "text": txt,
                                    }
                                )
                                total_dirs += 1

        slurs_out: list[dict] = []
        if include_slurs:
            spans, _ = _collect_part_slur_spans(part)
            for sp in spans:
                if sp.start_note is None or sp.stop_note is None:
                    continue
                pos_s = note_el_to_pos.get(sp.start_note)
                pos_e = note_el_to_pos.get(sp.stop_note)
                if pos_s is None or pos_e is None:
                    continue
                place = (sp.start_el.get("placement") or "") if sp.start_el is not None else ""
                slurs_out.append(
                    {
                        "start_bar": pos_s[0],
                        "start_voice": pos_s[1],
                        "start_staff": pos_s[2],
                        "start_onset_q": pos_s[3],
                        "end_bar": pos_e[0],
                        "end_voice": pos_e[1],
                        "end_staff": pos_e[2],
                        "end_onset_q": pos_e[3],
                        "placement": place,
                    }
                )
                total_slurs += 1

        sections.append(
            {
                "role": role,
                "part_id": pid,
                "part_name": pname,
                "family": cls.get("family") or "other",
                "measure_count": len(measures),
                "note_marks": note_marks,
                "slurs": slurs_out,
                "directives": directives,
            }
        )

    total_marks = total_bowings + total_arts + total_fings + total_slurs + total_dirs
    work_title = _extract_work_title(root)
    return {
        "schema": BOWING_TEMPLATE_SCHEMA,
        "work_title": work_title,
        "edition_name": (edition_name or "").strip() or f"{work_title} Bowings",
        "conductor": (conductor or "").strip(),
        "concertmaster": (concertmaster or "").strip(),
        "exported_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "measure_count": max_measures,
        "section_count": len(sections),
        "counts": {
            "bowings": total_bowings,
            "articulations": total_arts,
            "fingerings": total_fings,
            "slurs": total_slurs,
            "directives": total_dirs,
            "total": total_marks,
        },
        "sections": sections,
        "summary_zh": (
            f"已导出首席弓法包（{len(sections)} 个声部，共 {total_marks} 处记号："
            f"弓法 {total_bowings} / 奏法 {total_arts} / 指法弦号 {total_fings} / 连线 {total_slurs} / 弦乐指示 {total_dirs}）。"
        ),
        "summary_en": (
            f"Exported Concertmaster bowing package ({len(sections)} parts, {total_marks} marks: "
            f"{total_bowings} bowings, {total_arts} articulations, {total_fings} fingerings, "
            f"{total_slurs} slurs, {total_dirs} directives)."
        ),
    }


def _parse_onset_frac(raw: object) -> Fraction:
    if isinstance(raw, (bool, list, dict)) or raw is None:
        raise ValueError(f"Invalid beat onset fraction: {raw!r}")
    try:
        v = Fraction(str(raw).strip())
        if v < 0:
            raise ValueError("negative onset")
        return v
    except Exception as exc:
        raise ValueError(f"Invalid beat onset fraction: {raw!r}") from exc


def _pick_free_slur_number(part: etree._Element, start_m: int, end_m: int) -> str:
    """Choose an unused MusicXML slur number in 1..6 across `[lo, hi]`."""
    ms = part.findall("./measure")
    lo, hi = (start_m, end_m) if start_m <= end_m else (end_m, start_m)
    used: set[str] = set()
    for mi in range(max(0, lo), min(len(ms), hi + 1)):
        for sl in ms[mi].findall(".//notations/slur"):
            used.add((sl.get("number") or "1").strip())
    for cand in ("1", "2", "3", "4", "5", "6"):
        if cand not in used:
            return cand
    return "1"


def _is_reh_container(el: etree._Element) -> bool:
    return (el.get("id") or "").startswith(_REH_PREFIX)


def _get_or_create_notation_container(
    notations: etree._Element,
    tag_name: str,
    *,
    tag_as_rehearsal_layer: bool,
    used_ids: set[str],
    reh_counter: list[int],
) -> etree._Element:
    """Return a dedicated `gm-reh-*` sibling container when tagging rehearsal layer, or a non-reh container otherwise (B01)."""
    if tag_as_rehearsal_layer:
        # Reuse existing gm-reh container on this notations block if already created, else create a dedicated sibling
        for existing in notations.findall(f"./{tag_name}"):
            if _is_reh_container(existing):
                return existing
        cont = etree.Element(tag_name, id=_next_reh_id(used_ids, reh_counter))
        _insert_ordered(notations, cont, _NOTATIONS_ORDER)
        return cont
    # Permanent mark: MUST pick or create a non-gm-reh container so strip_rehearsal_layer never deletes it!
    for existing in notations.findall(f"./{tag_name}"):
        if not _is_reh_container(existing):
            return existing
    cont = etree.Element(tag_name)
    _insert_ordered(notations, cont, _NOTATIONS_ORDER)
    return cont


def _count_section_marks(sec: dict) -> int:
    total = 0
    for nm in _require_list_field(sec, "note_marks"):
        if not isinstance(nm, dict):
            continue
        total += len([x for x in _require_list_field(nm, "bowings") if str(x) in _BOWING_TECH_TAGS])
        total += len([x for x in _require_list_field(nm, "articulations") if str(x) in _ARTICULATION_TAGS])
        total += len([x for x in _require_list_field(nm, "fingerings") if str(x).strip()])
        total += len([x for x in _require_list_field(nm, "strings") if str(x).strip()])
    total += sum(1 for sl in _require_list_field(sec, "slurs") if isinstance(sl, dict))
    total += sum(1 for dr in _require_list_field(sec, "directives") if isinstance(dr, dict) and str(dr.get("text") or "").strip())
    return total


def _insert_direction_at_onset(
    measure: etree._Element,
    direction_el: etree._Element,
    target_onset: Fraction,
    measure_div: Fraction,
) -> None:
    """Insert `<direction>` right before the first `<note>` at `>= target_onset`, preserving order for equal onsets (B06)."""
    cur_t = Fraction(0)
    div = measure_div
    children = list(measure)
    ins_idx = len(children)
    # Find the end of leading attributes/print/left-barline as minimum floor
    floor_idx = 0
    for i, ch in enumerate(children):
        if isinstance(ch.tag, str) and ch.tag in ("attributes", "print"):
            floor_idx = i + 1
        elif isinstance(ch.tag, str) and ch.tag == "barline" and (ch.get("location") or "") == "left":
            floor_idx = i + 1
        else:
            break

    found = False
    for i, ch in enumerate(children):
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_pos_fraction(ch.findtext("divisions"))
            if dv is not None:
                div = dv
        elif ch.tag == "backup":
            dv = _parse_pos_fraction(ch.findtext("duration"))
            if dv is not None:
                cur_t = max(Fraction(0), cur_t - dv / div)
        elif ch.tag == "forward":
            dv = _parse_pos_fraction(ch.findtext("duration"))
            if dv is not None:
                cur_t += dv / div
        elif ch.tag == "barline" and (ch.get("location") or "right") == "right":
            ins_idx = i
            found = True
            break
        elif ch.tag == "note" and ch.find("chord") is None:
            if cur_t >= target_onset:
                ins_idx = max(floor_idx, i)
                found = True
                break
            if ch.find("grace") is None:
                dv = _parse_pos_fraction(ch.findtext("duration"))
                if dv is not None:
                    cur_t += dv / div

    if not found:
        # Place before any trailing right barline
        for i, ch in enumerate(children):
            if isinstance(ch.tag, str) and ch.tag == "barline" and (ch.get("location") or "right") == "right":
                ins_idx = i
                break
        ins_idx = max(floor_idx, ins_idx)

    measure.insert(ins_idx, direction_el)


def import_bowing_template(
    xml_bytes: bytes,
    template_data: dict,
    *,
    overwrite_existing: bool = False,
    tag_as_rehearsal_layer: bool = True,
    pencil_color: str = "#1E40AF",
) -> tuple[bytes, dict]:
    """Apply a `.gmbow.json` Concertmaster Bowing Master Package onto a target MusicXML score."""
    if not isinstance(template_data, dict):
        raise ValueError("Bowing template must be a JSON object.")
    if template_data.get("schema") != BOWING_TEMPLATE_SCHEMA:
        raise ValueError(
            f"Unsupported bowing template schema: {template_data.get('schema')!r} "
            f"(expected {BOWING_TEMPLATE_SCHEMA!r})"
        )
    sections = _require_list_field(template_data, "sections", default_empty=False)

    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("Target MusicXML contains no <part> elements.")

    norm_color = _normalize_musicxml_color(pencil_color)
    used_ids = _collect_existing_ids(root)
    reh_counter = [0]

    target_meta: list[dict] = []
    for idx, p in enumerate(parts):
        pid = p.get("id") or f"P{idx + 1}"
        pname = _get_part_name(root, pid) or pid
        max_st = 1
        for st_el in p.findall(".//attributes/staves"):
            st_t = (st_el.text or "").strip()
            if st_t.isdigit():
                max_st = max(max_st, int(st_t))
        target_meta.append(
            {
                "idx": idx,
                "part": p,
                "part_id": pid,
                "part_name": pname,
                "role": _canonical_section_role(pname, idx),
                "norm_name": _norm_part_key(pname),
                "multi_staff": max_st > 1,
            }
        )

    used_target_pids: set[str] = set()
    matched_parts: list[dict] = []
    unmatched_template_parts: list[str] = []

    applied_bowings = 0
    applied_arts = 0
    applied_fings = 0
    applied_slurs = 0
    applied_dirs = 0
    skipped_existing = 0
    skipped_unmatched_beats = 0
    total_attempted = 0

    for sec in sections:
        if not isinstance(sec, dict):
            raise ValueError("Each entry in 'sections' must be a JSON object.")
        s_role = str(sec.get("role") or "").strip().lower()
        s_name = str(sec.get("part_name") or "").strip()
        s_norm = _norm_part_key(s_name)
        s_pid = str(sec.get("part_id") or "").strip()

        # B13: 1-to-1 matching: exact normalized part name FIRST -> non-synthetic canonical role -> exact part_id
        tgt = None
        if s_norm:
            for cand in target_meta:
                if cand["part_id"] not in used_target_pids and cand["norm_name"] == s_norm:
                    tgt = cand
                    break
        if tgt is None and s_role and not s_role.startswith("part_"):
            for cand in target_meta:
                if cand["part_id"] not in used_target_pids and cand["role"] == s_role:
                    tgt = cand
                    break
        if tgt is None and s_pid:
            for cand in target_meta:
                if cand["part_id"] not in used_target_pids and cand["part_id"] == s_pid:
                    tgt = cand
                    break

        if tgt is None:
            unmatched_template_parts.append(s_name or s_role or s_pid or "unknown")
            # B13: Count marks in unmatched template sections so coverage_pct reflects real coverage!
            unm_marks = _count_section_marks(sec)
            total_attempted += unm_marks
            skipped_unmatched_beats += unm_marks
            continue

        used_target_pids.add(tgt["part_id"])
        t_part: etree._Element = tgt["part"]
        t_measures = t_part.findall("./measure")
        multi_staff = bool(tgt["multi_staff"])

        bar_indices: list[dict[tuple[str, str, Fraction], tuple[etree._Element, Fraction]]] = []
        bar_start_divs: list[Fraction] = []
        div = Fraction(1)
        for m in t_measures:
            bar_start_divs.append(div)
            idx_m, div = _index_measure_main_notes(m, div)
            bar_indices.append(idx_m)

        def _find_target_note(bar_1: int, voice: str, staff: str, onset_q: Fraction) -> etree._Element | None:
            if bar_1 < 1 or bar_1 > len(bar_indices):
                return None
            bm = bar_indices[bar_1 - 1]
            hit = bm.get((voice, staff, onset_q))
            if hit is not None:
                return hit[0]
            for (v2, st2, o2), (nel, _d) in bm.items():
                if st2 == staff and o2 == onset_q:
                    return nel
            for (v2, st2, o2), (nel, _d) in bm.items():
                if o2 == onset_q:
                    return nel
            return None

        sec_applied = 0
        sec_attempted = 0

        # 1. Apply note-level bowings, articulations, fingerings (B01/B02/B04/B05)
        for nm in _require_list_field(sec, "note_marks"):
            if not isinstance(nm, dict):
                raise ValueError("Each item in 'note_marks' must be a JSON object.")
            bar_1 = _parse_pos_int(nm.get("bar"), "bar")
            voice = str(nm.get("voice") or "1").strip()
            staff = str(nm.get("staff") or "1").strip()
            onset_q = _parse_onset_frac(nm.get("onset_q", "0"))
            b_list = [str(x) for x in _require_list_field(nm, "bowings") if str(x) in _BOWING_TECH_TAGS]
            a_list = [str(x) for x in _require_list_field(nm, "articulations") if str(x) in _ARTICULATION_TAGS]
            f_list = [_xml_safe_text(str(x).strip()) for x in _require_list_field(nm, "fingerings") if str(x).strip()]
            raw_s_list = _require_list_field(nm, "strings")
            s_list: list[str] = []
            for raw_s in raw_s_list:
                s_val = str(raw_s).strip()
                if not s_val:
                    continue
                if isinstance(raw_s, bool) or not s_val.isdigit() or int(s_val) < 1:
                    raise ValueError(f"MusicXML <string> must be a positive integer, got {raw_s!r}")
                s_list.append(str(int(s_val)))

            n_items = len(b_list) + len(a_list) + len(f_list) + len(s_list)
            if n_items == 0:
                continue
            total_attempted += n_items
            sec_attempted += n_items

            note_el = _find_target_note(bar_1, voice, staff, onset_q)
            if note_el is None:
                skipped_unmatched_beats += n_items
                continue

            notations = _ensure_notations(note_el)
            all_notations = note_el.findall("./notations")
            all_techs = [t for nt in all_notations for t in nt.findall("./technical")]
            all_arts = [a for nt in all_notations for a in nt.findall("./articulations")]

            # Helper to collect & optionally overwrite existing leaf marks across ALL sibling blocks (B04/B05)
            def _existing_in_containers(containers: list[etree._Element], tags: tuple[str, ...]) -> list[tuple[etree._Element, etree._Element]]:
                found_pairs: list[tuple[etree._Element, etree._Element]] = []
                for c in containers:
                    for tg in tags:
                        for leaf in c.findall(tg):
                            found_pairs.append((c, leaf))
                return found_pairs

            def _can_clear_existing(pairs: list[tuple[etree._Element, etree._Element]]) -> bool:
                if not pairs:
                    return True
                if not overwrite_existing:
                    return False
                # B05: Never destructively delete non-reh Urtext marks when tag_as_rehearsal_layer=True!
                if tag_as_rehearsal_layer and any(not _is_reh_container(c) for c, _ in pairs):
                    return False
                for c, leaf in pairs:
                    c.remove(leaf)
                return True

            if b_list or f_list or s_list:
                tech_target: etree._Element | None = None
                for btag in b_list:
                    # B05: up-bow and down-bow are mutually exclusive!
                    conflict_tags = ("up-bow", "down-bow") if btag in _MUTUAL_EXCL_BOWS else (btag,)
                    existing_pairs = _existing_in_containers(all_techs, conflict_tags)
                    if not _can_clear_existing(existing_pairs):
                        skipped_existing += 1
                        continue
                    if tech_target is None:
                        tech_target = _get_or_create_notation_container(
                            notations, "technical", tag_as_rehearsal_layer=tag_as_rehearsal_layer,
                            used_ids=used_ids, reh_counter=reh_counter,
                        )
                        if tech_target not in all_techs:
                            all_techs.append(tech_target)
                    el = etree.SubElement(tech_target, btag)
                    if tag_as_rehearsal_layer:
                        el.set("color", norm_color)
                    applied_bowings += 1
                    sec_applied += 1

                if f_list:
                    existing_f = _existing_in_containers(all_techs, ("fingering",))
                    if not _can_clear_existing(existing_f):
                        skipped_existing += len(f_list)
                    else:
                        if tech_target is None:
                            tech_target = _get_or_create_notation_container(
                                notations, "technical", tag_as_rehearsal_layer=tag_as_rehearsal_layer,
                                used_ids=used_ids, reh_counter=reh_counter,
                            )
                            if tech_target not in all_techs:
                                all_techs.append(tech_target)
                        for ftxt in f_list:
                            el = etree.SubElement(tech_target, "fingering")
                            el.text = ftxt
                            if tag_as_rehearsal_layer:
                                el.set("color", norm_color)
                            applied_fings += 1
                            sec_applied += 1

                if s_list:
                    existing_s = _existing_in_containers(all_techs, ("string",))
                    if not _can_clear_existing(existing_s):
                        skipped_existing += len(s_list)
                    else:
                        if tech_target is None:
                            tech_target = _get_or_create_notation_container(
                                notations, "technical", tag_as_rehearsal_layer=tag_as_rehearsal_layer,
                                used_ids=used_ids, reh_counter=reh_counter,
                            )
                            if tech_target not in all_techs:
                                all_techs.append(tech_target)
                        for stxt in s_list:
                            el = etree.SubElement(tech_target, "string")
                            el.text = stxt
                            if tag_as_rehearsal_layer:
                                el.set("color", norm_color)
                            applied_fings += 1
                            sec_applied += 1

            if a_list:
                art_target: etree._Element | None = None
                for atag in a_list:
                    existing_a = _existing_in_containers(all_arts, (atag,))
                    if not _can_clear_existing(existing_a):
                        skipped_existing += 1
                        continue
                    if art_target is None:
                        art_target = _get_or_create_notation_container(
                            notations, "articulations", tag_as_rehearsal_layer=tag_as_rehearsal_layer,
                            used_ids=used_ids, reh_counter=reh_counter,
                        )
                        if art_target not in all_arts:
                            all_arts.append(art_target)
                    el = etree.SubElement(art_target, atag)
                    if tag_as_rehearsal_layer:
                        el.set("color", norm_color)
                    applied_arts += 1
                    sec_applied += 1

        # 2. Apply slurs (chronological check + overwrite removal + XSD-valid id on <slur> — B01/B05)
        ex_spans, note_seq = _collect_part_slur_spans(t_part)
        existing_slur_map: dict[tuple[etree._Element, etree._Element], list] = {}
        for esp in ex_spans:
            if esp.start_note is not None and esp.stop_note is not None:
                existing_slur_map.setdefault((esp.start_note, esp.stop_note), []).append(esp)

        for sl in _require_list_field(sec, "slurs"):
            if not isinstance(sl, dict):
                raise ValueError("Each item in 'slurs' must be a JSON object.")
            total_attempted += 1
            sec_attempted += 1
            sb = _parse_pos_int(sl.get("start_bar"), "start_bar")
            eb = _parse_pos_int(sl.get("end_bar"), "end_bar")
            sv = str(sl.get("start_voice") or "1").strip()
            ev = str(sl.get("end_voice") or "1").strip()
            sst = str(sl.get("start_staff") or "1").strip()
            est = str(sl.get("end_staff") or "1").strip()
            so = _parse_onset_frac(sl.get("start_onset_q", "0"))
            eo = _parse_onset_frac(sl.get("end_onset_q", "0"))
            n_start = _find_target_note(sb, sv, sst, so)
            n_end = _find_target_note(eb, ev, est, eo)
            if (
                n_start is None
                or n_end is None
                or n_start is n_end
                or note_seq.get(n_start, 0) >= note_seq.get(n_end, -1)
            ):
                skipped_unmatched_beats += 1
                continue
            pair_key = (n_start, n_end)
            prev_spans = existing_slur_map.get(pair_key, [])
            if prev_spans:
                if not overwrite_existing:
                    skipped_existing += 1
                    continue
                if tag_as_rehearsal_layer and any(
                    not _is_reh_container(sp.start_el) for sp in prev_spans if sp.start_el is not None
                ):
                    skipped_existing += 1
                    continue
                for sp in prev_spans:
                    for sl_el in [sp.start_el, sp.stop_el, *sp.continue_els]:
                        if sl_el is not None and sl_el.getparent() is not None:
                            sl_el.getparent().remove(sl_el)
                existing_slur_map.pop(pair_key, None)

            sl_num = _pick_free_slur_number(t_part, min(sb, eb) - 1, max(sb, eb) - 1)
            not_s = _ensure_notations(n_start)
            not_e = _ensure_notations(n_end)
            el_s = etree.Element("slur", type="start", number=sl_num)
            el_e = etree.Element("slur", type="stop", number=sl_num)
            place = str(sl.get("placement") or "").strip().lower()
            if place in ("above", "below"):
                el_s.set("placement", place)
            if tag_as_rehearsal_layer:
                el_s.set("id", _next_reh_id(used_ids, reh_counter))
                el_s.set("color", norm_color)
                el_e.set("id", _next_reh_id(used_ids, reh_counter))
                el_e.set("color", norm_color)
            _insert_ordered(not_s, el_s, _NOTATIONS_ORDER)
            _insert_ordered(not_e, el_e, _NOTATIONS_ORDER)
            existing_slur_map.setdefault(pair_key, []).append(
                type("_AddedSlur", (), {"start_el": el_s, "stop_el": el_e, "continue_els": []})()
            )
            applied_slurs += 1
            sec_applied += 1

        # 3. Apply string technique directives at exact onset_q & staff (B01/B05/B06)
        for dr in _require_list_field(sec, "directives"):
            if not isinstance(dr, dict):
                raise ValueError("Each item in 'directives' must be a JSON object.")
            txt = _xml_safe_text(str(dr.get("text") or "").strip())
            if not txt:
                continue
            total_attempted += 1
            sec_attempted += 1
            bar_1 = _parse_pos_int(dr.get("bar"), "bar")
            dr_onset = _parse_onset_frac(dr.get("onset_q", "0"))
            dr_staff = str(dr.get("staff") or "").strip()
            if bar_1 < 1 or bar_1 > len(t_measures):
                skipped_unmatched_beats += 1
                continue
            t_m = t_measures[bar_1 - 1]
            # Check matching existing directive text in this measure (honoring staff when multi-staff)
            matching_dirs: list[tuple[etree._Element, etree._Element]] = []
            for d_ex in t_m.findall("./direction"):
                ex_st = (d_ex.findtext("staff") or "1").strip()
                if multi_staff and dr_staff and ex_st != dr_staff:
                    continue
                for w_ex in d_ex.findall("./direction-type/words"):
                    if (w_ex.text or "").strip().lower() == txt.lower():
                        matching_dirs.append((d_ex, w_ex))
            if matching_dirs:
                if not overwrite_existing:
                    skipped_existing += 1
                    continue
                if tag_as_rehearsal_layer and any(not _is_reh_container(d_ex) for d_ex, _ in matching_dirs):
                    skipped_existing += 1
                    continue
                for d_ex, w_ex in matching_dirs:
                    dt_p = w_ex.getparent()
                    if dt_p is not None:
                        dt_p.remove(w_ex)
                        if len(dt_p) == 0:
                            d_ex.remove(dt_p)
                    if d_ex.find("./direction-type") is None and d_ex.getparent() is t_m:
                        _hoist_direction_sounds(d_ex, t_m, list(t_m).index(d_ex))
                        t_m.remove(d_ex)

            d_el = etree.Element("direction")
            place = str(dr.get("placement") or "above").strip().lower()
            if place in ("above", "below"):
                d_el.set("placement", place)
            if tag_as_rehearsal_layer:
                # B01: id="gm-reh-*" goes on <direction>, color on <words>!
                d_el.set("id", _next_reh_id(used_ids, reh_counter))
            dt_el = etree.SubElement(d_el, "direction-type")
            w_el = etree.SubElement(dt_el, "words")
            w_el.text = txt
            if tag_as_rehearsal_layer:
                w_el.set("color", norm_color)
            if multi_staff and dr_staff and dr_staff.isascii() and dr_staff.isdigit() and int(dr_staff) >= 1:
                st_el = etree.SubElement(d_el, "staff")
                st_el.text = str(int(dr_staff))
            _insert_direction_at_onset(t_m, d_el, dr_onset, bar_start_divs[bar_1 - 1])
            applied_dirs += 1
            sec_applied += 1

        cov = round(100.0 * sec_applied / sec_attempted, 1) if sec_attempted > 0 else 100.0
        matched_parts.append(
            {
                "template_part": s_name or s_role,
                "target_part_id": tgt["part_id"],
                "target_part_name": tgt["part_name"],
                "role": tgt["role"],
                "applied": sec_applied,
                "attempted": sec_attempted,
                "coverage_pct": cov,
            }
        )

    # GM2_04: Scope wrapper pruning & XSD quirk sanitization strictly to matched target parts!
    for p in root.findall("./part"):
        if p.get("id") in used_target_pids:
            _prune_empty_wrappers(p, ("technical", "articulations", "notations", "direction-type", "direction"))
            _sanitize_musicxml40_xsd_quirks(p)
    if tag_as_rehearsal_layer:
        _set_misc_field(root, "gm:rehearsal-layer-count", str(len(_find_rehearsal_elements(root))))

    total_applied = applied_bowings + applied_arts + applied_fings + applied_slurs + applied_dirs
    if total_attempted > 0:
        overall_cov = round(100.0 * total_applied / total_attempted, 1)
    elif unmatched_template_parts and not matched_parts:
        overall_cov = 0.0
    else:
        overall_cov = 100.0
    out_bytes = serialize_musicxml(root, sanitize_xsd=False)
    report = {
        "edition_name": str(template_data.get("edition_name") or ""),
        "conductor": str(template_data.get("conductor") or ""),
        "concertmaster": str(template_data.get("concertmaster") or ""),
        "matched_parts": matched_parts,
        "unmatched_template_parts": unmatched_template_parts,
        "applied_bowings": applied_bowings,
        "applied_articulations": applied_arts,
        "applied_fingerings": applied_fings,
        "applied_slurs": applied_slurs,
        "applied_directives": applied_dirs,
        "total_applied": total_applied,
        "total_attempted": total_attempted,
        "skipped_existing": skipped_existing,
        "skipped_unmatched_beats": skipped_unmatched_beats,
        "coverage_pct": overall_cov,
        "tagged_rehearsal_layer": bool(tag_as_rehearsal_layer),
        "summary_zh": (
            f"首席弓法包已应用至 {len(matched_parts)} 个声部（覆盖率 {overall_cov:.1f}%）："
            f"写入弓法 {applied_bowings} / 奏法 {applied_arts} / 指法 {applied_fings} / "
            f"连线 {applied_slurs} / 指示 {applied_dirs}（跳过已有 {skipped_existing}，未匹配 {skipped_unmatched_beats}）。"
        ),
        "summary_en": (
            f"Applied bowing package to {len(matched_parts)} parts ({overall_cov:.1f}% coverage): "
            f"{applied_bowings} bowings, {applied_arts} articulations, {applied_fings} fingerings, "
            f"{applied_slurs} slurs, {applied_dirs} directives "
            f"({skipped_existing} existing skipped, {skipped_unmatched_beats} unmatched)."
        ),
    }
    return out_bytes, report


# =============================================================================
# 3. Orchestral Percussion & Timpani Assignment & Tuning Planner (+ PDF)
# =============================================================================

def _part_is_percussion_like(part: etree._Element, cls: dict) -> bool:
    if cls.get("family") == "percussion":
        return True
    if cls.get("family") == "timpani":
        return False
    for cl in part.findall(".//attributes/clef/sign"):
        if (cl.text or "").strip().lower() == "percussion":
            return True
    if part.find(".//note/unpitched") is not None and part.find(".//note/pitch") is None:
        return True
    return False


def _transpose_el_semitones(tr_el: etree._Element) -> int:
    try:
        chrom = int(float((tr_el.findtext("chromatic") or "0").strip()))
    except ValueError:
        chrom = 0
    try:
        oct_ch = int(float((tr_el.findtext("octave-change") or "0").strip()))
    except ValueError:
        oct_ch = 0
    return chrom + oct_ch * 12


def _pitch_to_sounding_midi(pitch_el: etree._Element, transpose_semi: int) -> int | None:
    step = (pitch_el.findtext("step") or "").strip().upper()
    oct_txt = (pitch_el.findtext("octave") or "").strip()
    if step not in _STEP_TO_PC or not oct_txt.lstrip("-").isdigit():
        return None
    alter = 0.0
    alt_txt = pitch_el.findtext("alter")
    if alt_txt is not None and alt_txt.strip():
        try:
            alter = float(alt_txt.strip())
        except ValueError:
            alter = 0.0
    return (int(oct_txt) + 1) * 12 + _STEP_TO_PC[step] + int(round(alter)) + transpose_semi


def _extract_score_instrument_names(root: etree._Element, part_id: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for sp in root.findall("./part-list/score-part"):
        if (sp.get("id") or "") == part_id:
            for si in sp.findall("./score-instrument"):
                sid = (si.get("id") or "").strip()
                sname = (si.findtext("instrument-name") or "").strip()
                if sid and sname:
                    out[sid] = sname
            break
    return out


def analyze_percussion_assignment(
    xml_bytes: bytes,
    *,
    min_changeover_bars: int = 2,
    merge_gap_bars: int = 4,
    standard_timpani_drums: int = 4,
) -> dict:
    """Analyze Timpani tuning/retuning and compute optimal Percussion battery player assignment."""
    changeover = max(0, min(32, int(min_changeover_bars)))
    merge_gap = max(0, min(32, int(merge_gap_bars)))
    std_drums = max(2, min(6, int(standard_timpani_drums)))

    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("MusicXML contains no <part> elements.")
    title = _extract_work_title(root)

    timpani_parts: list[dict] = []
    perc_instruments: list[dict] = []

    for idx, part in enumerate(parts):
        pid = part.get("id") or f"P{idx + 1}"
        pname = _get_part_name(root, pid) or pid
        cls = classify_orchestral_instrument(pname)
        measures = part.findall("./measure")

        if cls.get("family") == "timpani":
            # B08: Sequential inline <transpose> tracking (never retroactively shifts prior bars;
            # MusicXML 4.0: <transpose> ALWAYS maps XML pitch -> sounding pitch, while <for-part> is ignored!)
            tr_semi = 0
            pitch_bars: dict[int, list[int]] = {}
            chronological: list[tuple[int, int]] = []
            active_bars: set[int] = set()
            for m_i, m in enumerate(measures):
                bar_1 = m_i + 1
                seen_bar_midis: list[int] = []
                for ch in m:
                    if not isinstance(ch.tag, str):
                        continue
                    if ch.tag == "attributes":
                        for tr_el in ch.findall("./transpose"):
                            tr_semi = _transpose_el_semitones(tr_el)
                    elif ch.tag == "note":
                        if ch.find("cue") is not None or ch.find("rest") is not None:
                            continue
                        active_bars.add(bar_1)
                        p_el = ch.find("./pitch")
                        if p_el is not None:
                            midi = _pitch_to_sounding_midi(p_el, tr_semi)
                            if midi is not None:
                                pitch_bars.setdefault(midi, []).append(bar_1)
                                if midi not in seen_bar_midis:
                                    seen_bar_midis.append(midi)
                for mm in seen_bar_midis:
                    chronological.append((bar_1, mm))

            distinct_midis = sorted(pitch_bars.keys())
            distinct_labels = [_midi_to_label(m) for m in distinct_midis]
            current_set: list[int] = []
            retuning_events: list[dict] = []
            last_active_bar = 0
            for bar_1, mm in chronological:
                if mm not in current_set:
                    if len(current_set) < std_drums:
                        current_set.append(mm)
                    else:
                        rest_gap = max(0, bar_1 - last_active_bar - 1) if last_active_bar > 0 else bar_1 - 1
                        old_m = current_set.pop(0)
                        current_set.append(mm)
                        retuning_events.append(
                            {
                                "measure": bar_1,
                                "from_pitch": _midi_to_label(old_m),
                                "to_pitch": _midi_to_label(mm),
                                "rest_bars_available": rest_gap,
                                "tight": rest_gap < 2,
                            }
                        )
                else:
                    current_set.remove(mm)
                    current_set.append(mm)
                last_active_bar = max(last_active_bar, bar_1)

            timpani_parts.append(
                {
                    "part_id": pid,
                    "part_name": pname,
                    "active_bar_count": len(active_bars),
                    "distinct_pitches": distinct_labels,
                    "distinct_pitch_count": len(distinct_labels),
                    "min_drums_required": min(std_drums, len(distinct_labels)) if distinct_labels else 0,
                    "retuning_events": retuning_events,
                    "tight_retunings": sum(1 for r in retuning_events if r["tight"]),
                }
            )
            continue

        if _part_is_percussion_like(part, cls):
            si_map = _extract_score_instrument_names(root, pid)
            by_inst: dict[str, set[int]] = {}
            for m_i, m in enumerate(measures):
                bar_1 = m_i + 1
                for n in m.findall("./note"):
                    if n.find("cue") is not None or n.find("rest") is not None:
                        continue
                    inst_el = n.find("./instrument")
                    inst_id = (inst_el.get("id") or "").strip() if inst_el is not None else ""
                    if inst_id and inst_id in si_map and len(si_map) > 1:
                        label = si_map[inst_id]
                    else:
                        label = pname
                    by_inst.setdefault(label, set()).add(bar_1)
            if not by_inst:
                perc_instruments.append({"name": pname, "part_id": pid, "active_bars": set()})
            else:
                for lbl, bars in sorted(by_inst.items()):
                    perc_instruments.append({"name": lbl, "part_id": pid, "active_bars": bars})

    collisions: list[dict] = []
    for i in range(len(perc_instruments)):
        for j in range(i + 1, len(perc_instruments)):
            a = perc_instruments[i]
            b = perc_instruments[j]
            overlap = sorted(a["active_bars"] & b["active_bars"])
            if overlap:
                collisions.append(
                    {
                        "instrument_a": a["name"],
                        "instrument_b": b["name"],
                        "first_measure": overlap[0],
                        "collision_bars": len(overlap),
                    }
                )

    passages: list[dict] = []
    for pi in perc_instruments:
        sb = sorted(pi["active_bars"])
        if not sb:
            continue
        p_start = sb[0]
        p_end = sb[0]
        for b in sb[1:]:
            if b - p_end - 1 <= merge_gap:
                p_end = b
            else:
                passages.append(
                    {"instrument": pi["name"], "part_id": pi["part_id"], "start_bar": p_start, "end_bar": p_end}
                )
                p_start = b
                p_end = b
        passages.append(
            {"instrument": pi["name"], "part_id": pi["part_id"], "start_bar": p_start, "end_bar": p_end}
        )

    passages.sort(key=lambda x: (x["start_bar"], x["end_bar"], x["instrument"]))
    players: list[dict] = []
    changeover_alerts: list[dict] = []

    for psg in passages:
        st = psg["start_bar"]
        en = psg["end_bar"]
        inst = psg["instrument"]

        # B14: Pick the compatible same-instrument player with the LARGEST last_end < st (tightest packing!)
        chosen = None
        best_same_end = -1
        for pl in players:
            if pl["last_inst"] == inst and pl["last_end"] < st and pl["last_end"] > best_same_end:
                best_same_end = pl["last_end"]
                chosen = pl
        if chosen is None:
            best_gap = None
            for pl in players:
                gap = st - pl["last_end"] - 1
                if gap >= changeover:
                    if best_gap is None or gap < best_gap:
                        best_gap = gap
                        chosen = pl
        if chosen is None:
            chosen = {
                "player_num": len(players) + 1,
                "last_end": 0,
                "last_inst": "",
                "passages": [],
            }
            players.append(chosen)

        if chosen["last_inst"] and chosen["last_inst"] != inst:
            gap = st - chosen["last_end"] - 1
            if gap <= max(3, changeover):
                changeover_alerts.append(
                    {
                        "player": f"Percussion {chosen['player_num']}",
                        "from_instrument": chosen["last_inst"],
                        "to_instrument": inst,
                        "from_bar": chosen["last_end"],
                        "to_bar": st,
                        "rest_bars": gap,
                    }
                )

        chosen["passages"].append(psg)
        chosen["last_end"] = en
        chosen["last_inst"] = inst

    player_roster: list[dict] = []
    for pl in players:
        inst_list = sorted({p["instrument"] for p in pl["passages"]})
        player_roster.append(
            {
                "player": f"Percussion {pl['player_num']}",
                "player_index": pl["player_num"],
                "instruments": inst_list,
                "passage_count": len(pl["passages"]),
                "passages": pl["passages"],
            }
        )

    timpani_players = len(timpani_parts)
    perc_players = len(player_roster)
    total_players = timpani_players + perc_players
    tight_retunings = sum(t["tight_retunings"] for t in timpani_parts)

    if timpani_players == 0 and perc_players == 0:
        sum_zh = "当前总谱未检测到定音鼓或打击乐声部。"
        sum_en = "No Timpani or Percussion parts detected in this score."
    else:
        sum_zh = (
            f"打击乐排兵方案：需定音鼓 {timpani_players} 人 + 打击乐 {perc_players} 人（共 {total_players} 人），"
            f"覆盖 {len(perc_instruments)} 件打击乐器；检测到 {len(collisions)} 处同时演奏冲突、"
            f"{len(changeover_alerts)} 处紧凑换器提醒、{tight_retunings} 处定音鼓紧凑改调。"
        )
        sum_en = (
            f"Percussion plan: {timpani_players} Timpani + {perc_players} Percussion ({total_players} players total) "
            f"covering {len(perc_instruments)} battery instruments; {len(collisions)} simultaneous collisions, "
            f"{len(changeover_alerts)} tight changeovers, {tight_retunings} tight timpani retunings."
        )

    return {
        "work_title": title,
        "min_changeover_bars": changeover,
        "merge_gap_bars": merge_gap,
        "timpani_players": timpani_players,
        "min_percussion_players": perc_players,
        "total_players_incl_timpani": total_players,
        "timpani": timpani_parts,
        "percussion_instruments": [
            {"name": p["name"], "part_id": p["part_id"], "active_bars": len(p["active_bars"])}
            for p in perc_instruments
        ],
        "player_roster": player_roster,
        "simultaneous_collisions": collisions,
        "changeover_alerts": changeover_alerts,
        "tight_retuning_count": tight_retunings,
        "summary_zh": sum_zh,
        "summary_en": sum_en,
    }


def _estimate_wrapped_box_height(text: str, *, fontname: str, fontsize: float, max_width: float) -> float:
    """Measure exact wrapped textbox height using PyMuPDF glyph metrics for both CJK and Latin text (B09)."""
    usable_w = max(40.0, max_width - 4.0)
    total_lines = 0
    for para in (text or "").split("\n"):
        if not para:
            total_lines += 1
            continue
        w_px = fitz.get_text_length(para, fontname=fontname, fontsize=fontsize)
        # Safety factor 1.18 accounts for word-wrap slack at whitespace boundaries
        total_lines += max(1, int(math.ceil((w_px * 1.18) / usable_w)))
    return max(fontsize * 1.45, total_lines * (fontsize * 1.42) + 4.0)


def build_percussion_assignment_pdf(report: dict) -> bytes:
    """Render an overflow-proof Urtext A4 Percussion & Timpani Stage Assignment Sheet PDF (B09)."""
    doc = fitz.open()
    try:
        w, h = 595.0, 842.0
        margin_x = 46.0
        col_w = w - 2 * margin_x
        safe_bottom = 790.0  # Well inside the 814pt Urtext frame border!
        page = _new_report_page(doc, w, h)
        y = 58.0

        def _ensure_space(need_h: float) -> None:
            nonlocal page, y
            if y + need_h > safe_bottom:
                page = _new_report_page(doc, w, h)
                y = 58.0

        def _draw_wrapped(text: str, *, fontsize: float, min_size: float, color: tuple[float, float, float], gap: float = 4.0) -> None:
            nonlocal y
            fn = _pdf_font(text)
            box_h = _estimate_wrapped_box_height(text, fontname=fn, fontsize=fontsize, max_width=col_w)
            # Clamp single extreme paragraph to one page height so pagination never stalls
            box_h = min(box_h, safe_bottom - 72.0)
            _ensure_space(box_h + gap)
            rect = fitz.Rect(margin_x, y, margin_x + col_w, y + box_h)
            _insert_fitted_textbox(page, rect, text, fontname=fn, start_size=fontsize, min_size=min_size, color=color)
            y += box_h + gap

        page.insert_text(
            (margin_x, y),
            "GRACEFUL MELODY  |  PERCUSSION & TIMPANI STAGE ASSIGNMENT SHEET",
            fontsize=9.5,
            fontname="helv",
            color=(0.62, 0.16, 0.23),
        )
        y += 14.0
        title = _xml_safe_text(str(report.get("work_title") or "Untitled Score"))
        _draw_wrapped(title, fontsize=16.0, min_size=10.0, color=(0.11, 0.10, 0.09), gap=6.0)

        meta_line = (
            f"Players Required: {report.get('timpani_players', 0)} Timpani + "
            f"{report.get('min_percussion_players', 0)} Percussion = "
            f"{report.get('total_players_incl_timpani', 0)} Total  |  "
            f"Changeover Buffer: {report.get('min_changeover_bars', 2)} bars"
        )
        _ensure_space(28.0)
        page.insert_text((margin_x, y), _fit_text_to_width(meta_line, fontname="helv", fontsize=10.0, max_width=col_w), fontsize=10.0, fontname="helv", color=(0.30, 0.28, 0.25))
        y += 12.0
        page.draw_line((margin_x, y), (margin_x + col_w, y), color=(0.82, 0.78, 0.72), width=0.8)
        y += 20.0

        # Section 1: Timpani Tuning & Pedal Retuning Plan
        _ensure_space(36.0)
        page.insert_text((margin_x, y), "1. TIMPANI TUNING & RETUNING TIMELINE", fontsize=11.0, fontname="helv", color=(0.62, 0.16, 0.23))
        y += 16.0
        timps = report.get("timpani") or []
        if not timps:
            _ensure_space(18.0)
            page.insert_text((margin_x, y), "No Timpani part detected in this score.", fontsize=9.5, fontname="helv", color=(0.45, 0.42, 0.39))
            y += 18.0
        else:
            for tp in timps:
                tname = _xml_safe_text(str(tp.get("part_name") or "Timpani"))
                pitches = ", ".join(tp.get("distinct_pitches") or []) or "(unpitched/rest)"
                line1 = f"{tname}: {tp.get('min_drums_required', 0)} drum(s)  |  Pitches: {pitches}"
                _draw_wrapped(line1, fontsize=9.8, min_size=7.5, color=(0.11, 0.10, 0.09), gap=3.0)
                retunes = tp.get("retuning_events") or []
                if retunes:
                    for rt in retunes[:24]:
                        _ensure_space(16.0)
                        flag = " [TIGHT!]" if rt.get("tight") else ""
                        rline = (
                            f"   - m.{rt['measure']}: {rt['from_pitch']} -> {rt['to_pitch']} "
                            f"({rt['rest_bars_available']} rest bars){flag}"
                        )
                        col = (0.72, 0.14, 0.18) if rt.get("tight") else (0.35, 0.32, 0.29)
                        page.insert_text(
                            (margin_x, y),
                            _fit_text_to_width(rline, fontname="helv", fontsize=9.0, max_width=col_w),
                            fontsize=9.0,
                            fontname="helv",
                            color=col,
                        )
                        y += 14.0
                else:
                    _ensure_space(16.0)
                    page.insert_text((margin_x + 12.0, y), "No mid-piece pedal retuning required.", fontsize=9.0, fontname="helv", color=(0.15, 0.45, 0.28))
                    y += 15.0
                y += 4.0

        # Section 2: Percussion Player Assignment Roster
        _ensure_space(40.0)
        y += 6.0
        page.insert_text((margin_x, y), "2. PERCUSSION BATTERY PLAYER ASSIGNMENT", fontsize=11.0, fontname="helv", color=(0.62, 0.16, 0.23))
        y += 16.0
        roster = report.get("player_roster") or []
        if not roster:
            _ensure_space(18.0)
            page.insert_text((margin_x, y), "No Percussion battery parts detected in this score.", fontsize=9.5, fontname="helv", color=(0.45, 0.42, 0.39))
            y += 18.0
        else:
            for pl in roster:
                insts = ", ".join(_xml_safe_text(x) for x in (pl.get("instruments") or []))
                head = f"{pl['player']}  --  {insts}"
                _draw_wrapped(head, fontsize=10.0, min_size=7.5, color=(0.11, 0.10, 0.09), gap=2.0)
                psgs = pl.get("passages") or []
                summary_segs = [f"{_xml_safe_text(p['instrument'])} [m.{p['start_bar']}-{p['end_bar']}]" for p in psgs[:40]]
                seg_txt = "   Passages: " + "  |  ".join(summary_segs)
                _draw_wrapped(seg_txt, fontsize=8.8, min_size=7.0, color=(0.35, 0.32, 0.29), gap=7.0)

        # Section 3: Collisions & Tight Changeovers
        collisions = report.get("simultaneous_collisions") or []
        alerts = report.get("changeover_alerts") or []
        if collisions or alerts:
            _ensure_space(40.0)
            y += 6.0
            page.insert_text((margin_x, y), "3. SIMULTANEOUS COLLISIONS & CHANGEOVER ALERTS", fontsize=11.0, fontname="helv", color=(0.62, 0.16, 0.23))
            y += 16.0
            for c in collisions[:24]:
                cline = (
                    f"Collision: {_xml_safe_text(c['instrument_a'])} + {_xml_safe_text(c['instrument_b'])} "
                    f"(first m.{c['first_measure']}, {c['collision_bars']} overlapping bars)"
                )
                _draw_wrapped(cline, fontsize=9.0, min_size=7.2, color=(0.55, 0.32, 0.05), gap=3.0)
            for a in alerts[:24]:
                aline = (
                    f"Changeover ({a['player']}): {_xml_safe_text(a['from_instrument'])} (m.{a['from_bar']}) -> "
                    f"{_xml_safe_text(a['to_instrument'])} (m.{a['to_bar']})  [{a['rest_bars']} rest bars]"
                )
                _draw_wrapped(aline, fontsize=9.0, min_size=7.2, color=(0.62, 0.16, 0.23), gap=3.0)

        return doc.tobytes(deflate=True)
    finally:
        doc.close()
