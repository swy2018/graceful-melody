"""v0.9.8 Orchestral Doubling/Mute Changeover Auditor, Errata Auto-Resolver & Rehearsal Click-Track MIDI.

Three Berlin-Philharmonic-grade workflows:
  1. `audit_doubling_and_mutes` & `build_doubling_mute_sheet_pdf`:
     - Detects woodwind instrument doublings (Piccolo, Alto Flute, English Horn, Eb/A/Bass Clarinet,
       Contrabassoon, etc. via MusicXML `<instrument-change>`, `<note>/<instrument>`, or bilingual/CJK
       directive `<words>`) and brass/string mute transitions (`con sord.` / straight / cup / harmon /
       hand-stopped `+` / `<play><mute>` <-> `senza sord.` / `open` / `offen`).
     - Computes REAL wall-clock transition windows (`first_note_after_sec - max_prev_note_end_sec`)
       using running tempo across the score, flagging P0 physically impossible swaps, P1 tight swaps,
       and P2 redundant/unused directives.
     - Optional `auto_insert_prep_cues=True` inserts librarian advance preparation cues at the start
       of preceding rest windows (supporting non-destructive `tag_rehearsal_layer`), plus A4 Cue Sheet PDF.
  2. `apply_errata_fixes`:
     - Completes true bidirectional Score <-> Part sync by selectively auto-applying authoritative
       Full-Score fixes (`rehearsal_mark`, `time_signature`, `key_signature` [transposition-aware!],
       `tempo`, `dynamics`) directly into an orchestral Part (including pruning spurious part-only
       markings when not tagging a rehearsal layer), returning before/after `diff_score_vs_part`
       errata counts with MusicXML 4.0 XSD validity.
  3. `export_rehearsal_click_track`:
     - Generates a pure standard-library SMF Type-1 MIDI (`.mid`) Click-Track & Tempo-Map with DAW
       cue markers at every rehearsal mark, tempo/meter shift, and fermata — respecting expanded
       repeats, voltas, D.C./D.S. al Fine/Coda, DAW-grid-locked pickup bars, count-in bars,
       additive meters (`3+2+3/8`, `2/4+3/8`), and compound meters (`6/8`, `9/8`, `12/8`).
"""

from __future__ import annotations

import copy
import math
import re
import struct
from fractions import Fraction

import fitz
from lxml import etree

from symscore.ops import _get_part_name, _is_global_direction, _words_is_tempo_marking, serialize_musicxml
from symscore.orchestra_librarian import (
    _collect_existing_ids,
    _expected_key_shift_fifths,
    _find_rehearsal_elements,
    _hoist_direction_sounds,
    _insert_ordered,
    _metronome_label,
    _next_reh_id,
    _parse_time_element,
    _resolve_matching_part,
    _set_misc_field,
    diff_score_vs_part,
)
from symscore.orchestra_v092 import _pdf_font
from symscore.orchestra_v093 import (
    _fit_text_to_width,
    _insert_fitted_textbox,
    _measure_actual_extent_q,
    _measure_beats_fraction,
    _new_report_page,
    _xml_safe_text,
    classify_orchestral_instrument,
)
from symscore.orchestra_v095 import (
    _estimate_wrapped_box_height,
    _is_reh_container,
    _parse_pos_fraction,
)
from symscore.orchestra_v096 import (
    _DC_WORDS_RE,
    _DS_WORDS_RE,
    _FINE_WORDS_RE,
    _GP_WORDS_RE,
    _TOCODA_WORDS_RE,
    _extract_tempo_across_parts,
    _extract_work_title,
    _format_mmss,
    _parse_ending_numbers,
    _parse_signed_fraction,
    _read_meter_label,
)
from symscore.orchestra_v097 import (
    _direction_has_dynamics,
    _direction_signature,
    _effective_transpose_semitones,
    _insert_direction_at_onset,
    _is_dynamic_or_technique_direction,
    _parse_transpose_parts,
    _prescan_part_timeline,
    _strip_ids_recursive,
)
from symscore.theory import load_theory
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml

# Strict MusicXML 4.0 <attributes> child order
_ATTRIBUTES_ORDER = [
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
]

# =============================================================================
# 1. Woodwind Doubling & Brass/String Mute Changeover Auditor + Cue Sheet PDF
# =============================================================================

# Separate ASCII prefix (with \b) vs CJK prefix (NO \b after CJK characters — V098-06!)
_DOUBLING_PREFIX_RE = re.compile(
    r"(?:^\s*(?:take|to|change\s+to|switch\s+to|muta\s+in|prendre|prenez|nimmt|nimm|wechsel\s+zu)\b"
    r"|\b(?:take|change\s+to|switch\s+to|muta\s+in)\s+"
    r"|^\s*(?:换回|改吹|改奏|改用|换用|换))",
    re.I,
)

# Canonical explicit instrument names (compound-first; Trumpet/Horn BEFORE bare key pitch — V098-06!)
_DOUBLING_EXPLICIT_SPECS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bpicc(?:olo)?\s+clarinet\b|\be[b♭]-?\s*clarinet\b|降E调单簧管", re.I), "Eb Clarinet"),
    (re.compile(r"\bpicc(?:olo)?\s+trumpet\b|高音小号", re.I), "Piccolo Trumpet"),
    (re.compile(r"\bpicc(?:olo)?\b|短笛", re.I), "Piccolo"),
    (re.compile(r"\balto\s+flute\b|中音长笛", re.I), "Alto Flute"),
    (re.compile(r"\bbass\s+flute\b|低音长笛", re.I), "Bass Flute"),
    (re.compile(r"\bflute\b|\bfl[öo]te\b|\bflauto\b|长笛", re.I), "Flute"),
    (re.compile(r"\benglish\s+horn\b|\bcor\s+anglais\b|\benglischhorn\b|\bcorno\s+inglese\b|英国管", re.I), "English Horn"),
    (re.compile(r"\boboe\s+d'?amore\b|柔音双簧管", re.I), "Oboe d'amore"),
    (re.compile(r"\boboe\b|\bhautbois\b|双簧管", re.I), "Oboe"),
    (re.compile(r"\bcontrabass\s+clarinet\b|倍低音单簧管", re.I), "Contrabass Clarinet"),
    (re.compile(r"\bbass\s+clarinet\b|\bbassklarinette\b|低音单簧管", re.I), "Bass Clarinet"),
    (re.compile(r"\bbasset\s+horn\b|\bbassetthorn\b|巴塞管", re.I), "Basset Horn"),
    (re.compile(r"(?:\bclarinet\b|\bklarinette\b|\bclarinette\b|单簧管)[^,\n]{0,12}\bin\s+a\b|\ba\s+clarinet\b|A调单簧管", re.I), "Clarinet in A"),
    (re.compile(r"(?:\bclarinet\b|\bklarinette\b|\bclarinette\b|单簧管)[^,\n]{0,12}\bin\s+(?:bb|b♭|b-flat)(?!\w)|\bb[b♭]\s+clarinet\b|降B调单簧管", re.I), "Clarinet in Bb"),
    (re.compile(r"\bclarinet\b|\bklarinette\b|\bclarinette\b|单簧管", re.I), "Clarinet"),
    (re.compile(r"\bcontrabassoon\b|\bkontrafagott\b|\bcontrebasson\b|低音大管|倍低音管", re.I), "Contrabassoon"),
    (re.compile(r"\bbassoon\b|\bfagott\b|\bbasson\b|大管|巴松", re.I), "Bassoon"),
    (re.compile(r"\bflugelhorn\b|\bfl[üu]gelhorn\b|富鲁格号", re.I), "Flugelhorn"),
    (re.compile(r"\bcornet\b|短号", re.I), "Cornet"),
    (re.compile(r"(?:\btrumpet\b|\btrompete\b|小号)[^,\n]{0,12}\bin\s+(?:bb|b♭|b-flat)(?!\w)", re.I), "Trumpet in Bb"),
    (re.compile(r"(?:\btrumpet\b|\btrompete\b|小号)[^,\n]{0,12}\bin\s+c\b", re.I), "Trumpet in C"),
    (re.compile(r"\btrumpet\b|\btrompete\b|小号", re.I), "Trumpet"),
    (re.compile(r"\bwagner\s+tuba\b|瓦格纳大号", re.I), "Wagner Tuba"),
    (re.compile(r"(?:\b(?:french\s+)?horn\b|\bwaldhorn\b|圆号)[^,\n]{0,12}\bin\s+([a-g][b#♭♯]?)(?!\w)", re.I), "Horn"),
    (re.compile(r"\b(?:french\s+)?horn\b|\bwaldhorn\b|圆号", re.I), "Horn"),
]

_BARE_KEY_MUTA_RE = re.compile(r"\b(?:muta\s+)?in\s+(eb|e♭|bb|b♭|b-flat|f#|f♯|c#|c♯|ab|a♭|db|d♭|gb|g♭|a|b|c|d|e|f|g)(?!\w)", re.I)

# Mute OFF / Hand-Stopped / Mute ON (strictly excluding "open A/G/F#", "open strings", "open hi-hat", "nat. harmonic"!
# Covers full multilingual English/Italian/French/German/Chinese orchestral mute vocabulary including abbreviations & infinitives!)
_MUTE_OFF_STRONG_RE = re.compile(
    r"(?:\bsenza\s+(?:la\s+|le\s+|il\s+|i\s+)?(?:sordin[aeio]\b|sord\.(?!\w)|sord\b)|"
    r"\b(?:via|togliere|togliete)(?:\s+\S+){0,3}\s+(?:la\s+|le\s+|il\s+|i\s+)?(?:sordin[aeio]\b|sord\.(?!\w))|"
    r"\b(?:sordin[aeio]|sord\.?)\s+(?:via|off)\b|"
    r"\bohne\s+d[äa]mpfern?\b|\bd[äa]mpfer\s+(?:ab|weg|wegnehmen|entfernen|abnehmen)\b|"
    r"\bsans\s+(?:la\s+|les\s+|l['’])?(?:sourdines?\b|sourd\.(?!\w)|sourd\b)|"
    r"\b(?:[ôo]te[zr]|enleve[zr]|retire[zr])(?:\s+\S+){0,4}\s+(?:la\s+|les\s+|l['’])?(?:sourdines?\b|sourd\.(?!\w))|"
    r"\b(?:without|no)\s+mutes?\b|\bunmuted\b|\bremove\s+mutes?\b|\btake\s+off\s+mutes?\b|\bmute\s+off\b|"
    r"\baperto\b|\boffen\b|\bouvert\b|\b(?:naturale\b|nat\.(?!\w)|nat\b(?!\.))(?!\s+harm(?:onic)?s?\.?(?!\w))|"
    r"取下弱音器|去弱音器|摘弱音器|不用弱音器|恢复原音)",
    re.I,
)
_MUTE_OFF_OPEN_RE = re.compile(
    r"(?<!\bopen\s)(?<!\bstring\s)\bopen\b"
    r"(?!\s+(?:[a-g](?:[#b♭♯])?(?!\w)|strings?\b|hi-?hat\b|cymbal\b|roll\b|position\b|harmony\b|fifth\b))",
    re.I,
)
_HAND_STOP_RE = re.compile(
    r"(?:\bgestopft\b|\bbouch[ée]\b|\bhand[- ]?stopped\b|\bstopped\b|闭塞音|手堵音|^\s*\+\s*$)",
    re.I,
)
_MUTE_ON_RE = re.compile(
    r"(?:\bcon\s+(?:la\s+|le\s+|il\s+|i\s+)?(?:sordin[aeio]\b|sord\.(?!\w)|sord\b)|"
    r"\bmit\s+d[äa]mpfern?\b|\bd[äa]mpfer\s+auf\b|"
    r"\b(?:avec|mette[zr])(?:\s+\S+){0,4}\s+(?:la\s+|les\s+|l['’])?(?:sourdines?\b|sourd\.(?!\w))|"
    r"\bsourdines?\b|\bsourd\.(?!\w)|"
    r"\bstraight\s+mute\b|\bcup\s+mute\b|\bharmon\s+mute\b|\bwah[- ]?wah(?:\s+mute)?\b|"
    r"\bbucket\s+mute\b|\bplunger(?:\s+mute)?\b|\bpractice\s+mute\b|\bmuted?\b|"
    r"(?<!取下)(?<!去)(?<!摘)(?<!不用)加?弱音器)",
    re.I,
)
_MUTE_SUBTYPE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bstraight\b|直式", re.I), "straight"),
    (re.compile(r"\bcup\b|杯式", re.I), "cup"),
    (re.compile(r"\bharmon\b|\bwah[- ]?wah\b|哈蒙", re.I), "harmon"),
    (re.compile(r"\bbucket\b|桶式", re.I), "bucket"),
    (re.compile(r"\bplunger\b|柱塞", re.I), "plunger"),
    (re.compile(r"\bpractice\b|练习", re.I), "practice"),
    (re.compile(r"\bhat\b|\bderby\b", re.I), "hat"),
]
_PREP_CUE_RE = re.compile(r"\[Prep:|prep\.|准备|in\s+\d+\s+bar", re.I)


def _canonical_mute_subtype(text: str) -> str:
    low = (text or "").strip().lower()
    for pat, sub in _MUTE_SUBTYPE_PATTERNS:
        if pat.search(low):
            return sub
    return "generic"


def _detect_doubling_target(text: str, *, part_name: str = "") -> str | None:
    """Detect an explicit instrument doubling command (V098-06: CJK + part-context bare key muta)."""
    t = (text or "").strip()
    if not t or _PREP_CUE_RE.search(t):
        return None
    if not _DOUBLING_PREFIX_RE.search(t):
        return None
    for pat, label in _DOUBLING_EXPLICIT_SPECS:
        m = pat.search(t)
        if m:
            if label == "Horn" and m.lastindex and m.group(1):
                tok = m.group(1).replace("♭", "b").replace("♯", "#")
                tok_fmt = tok[0].upper() + (tok[1:].lower() if len(tok) > 1 else "")
                return f"Horn in {tok_fmt}"
            return label
    # Bare key change (e.g., "muta in A", "in Bb") resolves using part's own base instrument!
    mk = _BARE_KEY_MUTA_RE.search(t)
    if mk:
        key_tok = mk.group(1).replace("♭", "b").replace("♯", "#").replace("-flat", "b")
        key_fmt = key_tok[0].upper() + (key_tok[1:].lower() if len(key_tok) > 1 else "")
        low_p = (part_name or "").lower()
        if "horn" in low_p or "圆号" in low_p or "corno" in low_p:
            return f"Horn in {key_fmt}"
        if "trumpet" in low_p or "小号" in low_p or "tromp" in low_p:
            return f"Trumpet in {key_fmt}"
        if "clarinet" in low_p or "单簧管" in low_p or "klarin" in low_p:
            return f"Clarinet in {key_fmt}"
        if "timp" in low_p or "定音鼓" in low_p:
            return None  # Timpani retuning is not a woodwind doubling
        return f"Instrument in {key_fmt}"
    return None


def _detect_mute_directive(text: str, *, family: str = "") -> tuple[str, str, str] | None:
    """Return `(state, subtype, label)` where state in `('mute_off', 'hand_stop', 'mute_on')`, or `None`."""
    t = (text or "").strip()
    if not t or _PREP_CUE_RE.search(t):
        return None
    if _MUTE_OFF_STRONG_RE.search(t):
        return "mute_off", "open", t
    if family in ("brass", "strings") and _MUTE_OFF_OPEN_RE.search(t):
        return "mute_off", "open", t
    if _HAND_STOP_RE.search(t):
        return "hand_stop", "stopped", t
    if _MUTE_ON_RE.search(t):
        return "mute_on", _canonical_mute_subtype(t), t
    return None


def _parse_play_mute_value(val: str) -> tuple[str, str, str] | None:
    """Parse MusicXML 4.0 `<play><mute>` values (`off`/`none`/`stopped`/`straight`/`cup`/etc. — V098-08)."""
    v = (val or "").strip().lower()
    if not v:
        return None
    if v in ("off", "none", "open"):
        return "mute_off", "open", f"<mute>{v}</mute>"
    if v in ("stopped", "hand", "palm"):
        return "hand_stop", "stopped", f"<mute>{v}</mute>"
    return "mute_on", _canonical_mute_subtype(v), f"<mute>{v}</mute>"


def _changeover_thresholds(part_name: str, kind: str) -> tuple[float, float]:
    """Return `(p0_min_sec, p1_tight_sec)` realistic physical transition thresholds."""
    low = (part_name or "").lower()
    if kind == "doubling":
        return 4.5, 8.0
    if kind == "hand_stop":
        return 0.4, 1.0
    if "tuba" in low or "大号" in low or "bass trombone" in low or "低音长号" in low:
        return 4.5, 8.0
    if "trombone" in low or "posaune" in low or "长号" in low:
        return 3.0, 5.5
    cls = classify_orchestral_instrument(part_name)
    if cls.get("family") == "strings":
        return 1.5, 3.0
    return 2.0, 4.0


def _compute_master_bar_timing(root: etree._Element) -> tuple[list[float], list[float], list[float], list[Fraction]]:
    """Compute per-bar `(bar_start_sec, bar_dur_sec, bar_bpm, bar_extent_q)` across the score."""
    parts = root.findall("./part")
    if not parts:
        return [], [], [], []
    part_ms = [p.findall("./measure") for p in parts]
    n_bars = len(part_ms[0])
    cur_div = Fraction(1)
    cur_beats_q = Fraction(4, 1)
    cur_bpm = 100.0

    bar_starts: list[float] = []
    bar_durs: list[float] = []
    bar_bpms: list[float] = []
    bar_extents: list[Fraction] = []
    cum = 0.0

    for idx in range(n_bars):
        m0 = part_ms[0][idx]
        row_ms = [pm[idx] for pm in part_ms if idx < len(pm)]
        b_q = _measure_beats_fraction(m0)
        if b_q is not None and b_q > 0:
            cur_beats_q = b_q
        actual_q, cur_div = _measure_actual_extent_q(m0, cur_div)
        m_num = (m0.get("number") or str(idx + 1)).strip()
        is_pickup = actual_q > 0 and (m0.get("implicit") == "yes" or m_num == "0" or actual_q < cur_beats_q)
        eff_q = actual_q if is_pickup else cur_beats_q
        found_bpm, _lbl = _extract_tempo_across_parts(row_ms)
        if found_bpm is not None:
            cur_bpm = found_bpm
        dur_sec = float(eff_q) * (60.0 / cur_bpm)
        bar_starts.append(cum)
        bar_durs.append(dur_sec)
        bar_bpms.append(cur_bpm)
        bar_extents.append(eff_q)
        cum += dur_sec
    return bar_starts, bar_durs, bar_bpms, bar_extents


def _insert_prep_cue_in_measure(
    m: etree._Element,
    cue_text: str,
    *,
    staff: str,
    tag_rehearsal_layer: bool,
    used_ids: set[str],
    reh_ctr: list[int],
) -> None:
    """Insert an italic librarian preparation cue `<direction>` right before the first note or right barline (V098-09)."""
    d = etree.Element("direction", placement="above")
    if tag_rehearsal_layer:
        d.set("id", _next_reh_id(used_ids, reh_ctr))
    dt = etree.SubElement(d, "direction-type")
    w = etree.SubElement(dt, "words")
    w.set("font-style", "italic")
    if tag_rehearsal_layer:
        w.set("color", "#1E40AF")
    w.text = cue_text
    if staff and staff != "1":
        st_el = etree.SubElement(d, "staff")
        st_el.text = staff

    children = list(m)
    ins_pos = len(children)
    for i, ch in enumerate(children):
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "note" or (ch.tag == "barline" and (ch.get("location") or "right").strip().lower() == "right"):
            ins_pos = i
            break
    m.insert(ins_pos, d)


def _norm_inst_key(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip().lower())


def audit_doubling_and_mutes(
    xml_bytes: bytes,
    *,
    auto_insert_prep_cues: bool = False,
    tag_rehearsal_layer: bool = False,
) -> tuple[bytes, dict]:
    """Audit woodwind instrument doublings & brass/string mute changeovers with real wall-clock gap timing."""
    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("MusicXML contains no <part> elements.")

    title = _extract_work_title(root)
    bar_starts, _bar_durs, bar_bpms, _bar_extents = _compute_master_bar_timing(root)
    n_bars = len(bar_starts)
    used_ids = _collect_existing_ids(root)
    reh_ctr = [0]

    # Map (part_id, score_instrument_id) -> instrument_name from <part-list>
    score_inst_names: dict[tuple[str, str], str] = {}
    for sp in root.findall("./part-list/score-part"):
        sp_id = (sp.get("id") or "").strip()
        for si in sp.findall("./score-instrument"):
            si_id = (si.get("id") or "").strip()
            si_nm = (si.findtext("instrument-name") or "").strip()
            if sp_id and si_id and si_nm:
                score_inst_names[(sp_id, si_id)] = si_nm

    events_out: list[dict] = []
    issues: list[dict] = []
    part_summaries: list[dict] = []
    prep_cues_inserted = 0

    for part in parts:
        pid = (part.get("id") or "").strip()
        pname = _get_part_name(root, pid) or pid
        cls = classify_orchestral_instrument(pname)
        family = cls.get("family", "other")
        ms = part.findall("./measure")
        if not ms:
            continue

        cur_div = Fraction(1)
        # Per staff: list of (start_sec, end_sec, bar_idx, m_num) for sounding notes
        staff_notes: dict[str, list[tuple[float, float, int, str]]] = {}
        # Raw transition events: (event_sec, bar_idx, m_num, staff, kind, subtype, target_label, raw_text, source)
        raw_trans: list[tuple[float, int, str, str, str, str, str, str, str]] = []
        active_inst_id: dict[str, str] = {}
        bar_has_prep_cue: set[tuple[str, int]] = set()

        for mi, m in enumerate(ms):
            b_idx = min(mi, n_bars - 1) if n_bars > 0 else 0
            b_start_sec = bar_starts[b_idx] if n_bars > 0 else 0.0
            b_bpm = bar_bpms[b_idx] if n_bars > 0 else 100.0
            m_num = (m.get("number") or str(mi + 1)).strip()

            cur_t = Fraction(0)
            last_onset = Fraction(0)
            bar_items: list[tuple[Fraction, int, int, str, etree._Element, Fraction]] = []
            for ci, ch in enumerate(list(m)):
                if not isinstance(ch.tag, str):
                    continue
                if ch.tag == "attributes":
                    dv = _parse_pos_fraction(ch.findtext("divisions"))
                    if dv is not None:
                        cur_div = dv
                elif ch.tag == "backup":
                    dv = _parse_pos_fraction(ch.findtext("duration"))
                    if dv is not None:
                        cur_t = max(Fraction(0), cur_t - dv / cur_div)
                elif ch.tag == "forward":
                    dv = _parse_pos_fraction(ch.findtext("duration"))
                    if dv is not None:
                        cur_t += dv / cur_div
                elif ch.tag == "direction":
                    off_f = _parse_signed_fraction(ch.findtext("offset"))
                    d_on = max(Fraction(0), cur_t + (off_f / cur_div if off_f is not None else Fraction(0)))
                    bar_items.append((d_on, 0, ci, "direction", ch, Fraction(0)))
                elif ch.tag == "sound":
                    bar_items.append((cur_t, 0, ci, "sound", ch, Fraction(0)))
                elif ch.tag == "note":
                    is_grace = ch.find("grace") is not None
                    is_chord = ch.find("chord") is not None
                    dv = _parse_pos_fraction(ch.findtext("duration"))
                    dur_q = (dv / cur_div) if (not is_grace and dv is not None) else Fraction(0)
                    if is_grace:
                        onset = cur_t
                    elif is_chord:
                        onset = last_onset
                    else:
                        onset = cur_t
                        last_onset = onset
                        cur_t += dur_q
                    bar_items.append((onset, 1, ci, "note", ch, dur_q))

            bar_items.sort(key=lambda x: (x[0], x[1], x[2]))

            for onset, _prio, _ci, kind, ch, dur_q in bar_items:
                ev_sec = b_start_sec + float(onset) * (60.0 / b_bpm)
                if kind == "direction":
                    sk = (ch.findtext("staff") or "1").strip()
                    for w in ch.findall("./direction-type/words"):
                        wt = (w.text or "").strip()
                        if not wt:
                            continue
                        if _PREP_CUE_RE.search(wt):
                            bar_has_prep_cue.add((sk, mi))
                            continue
                        dbl = _detect_doubling_target(wt, part_name=pname)
                        if dbl is not None:
                            raw_trans.append((ev_sec, mi, m_num, sk, "doubling", "inst", dbl, wt, "text"))
                            continue
                        mt = _detect_mute_directive(wt, family=family)
                        if mt is not None:
                            raw_trans.append((ev_sec, mi, m_num, sk, mt[0], mt[1], mt[2], wt, "text"))
                    for snd in ch.findall("./sound"):
                        for ic in snd.findall("./instrument-change"):
                            ic_id = (ic.get("id") or "").strip()
                            ic_nm = score_inst_names.get((pid, ic_id), ic_id)
                            if ic_nm:
                                raw_trans.append((ev_sec, mi, m_num, sk, "doubling", "inst", ic_nm, f"instrument-change:{ic_nm}", "xml"))
                        for pm_el in snd.findall("./play/mute"):
                            pm = _parse_play_mute_value(pm_el.text or "")
                            if pm is not None:
                                raw_trans.append((ev_sec, mi, m_num, sk, pm[0], pm[1], pm[2], pm[2], "xml"))
                elif kind == "sound":
                    for ic in ch.findall("./instrument-change"):
                        ic_id = (ic.get("id") or "").strip()
                        ic_nm = score_inst_names.get((pid, ic_id), ic_id)
                        if ic_nm:
                            raw_trans.append((ev_sec, mi, m_num, "1", "doubling", "inst", ic_nm, f"instrument-change:{ic_nm}", "xml"))
                    for pm_el in ch.findall("./play/mute"):
                        pm = _parse_play_mute_value(pm_el.text or "")
                        if pm is not None:
                            raw_trans.append((ev_sec, mi, m_num, "1", pm[0], pm[1], pm[2], pm[2], "xml"))
                else:
                    if ch.find("cue") is not None:
                        continue
                    sk = (ch.findtext("staff") or "1").strip()
                    if ch.find("rest") is not None:
                        continue
                    # Skip automatic <note><instrument> doubling alerts on unpitched percussion kit strokes ONLY
                    # (pitched mallet percussion like Xylophone -> Glockenspiel still uses <pitch> and stays audited!).
                    inst_el = ch.find("./instrument")
                    if inst_el is not None and ch.find("unpitched") is None:
                        iid = (inst_el.get("id") or "").strip()
                        if iid:
                            prev_iid = active_inst_id.get(sk)
                            if prev_iid is not None and prev_iid != iid:
                                nm_prev = score_inst_names.get((pid, prev_iid), prev_iid)
                                nm_new = score_inst_names.get((pid, iid), iid)
                                if _norm_inst_key(nm_prev) != _norm_inst_key(nm_new):
                                    raw_trans.append((ev_sec, mi, m_num, sk, "doubling", "inst", nm_new, f"{nm_prev} -> {nm_new}", "note_inst"))
                            active_inst_id[sk] = iid
                    for pm_el in ch.findall("./play/mute"):
                        pm = _parse_play_mute_value(pm_el.text or "")
                        if pm is not None:
                            raw_trans.append((ev_sec, mi, m_num, sk, pm[0], pm[1], pm[2], pm[2], "xml"))
                    if family == "brass" and ch.find("./notations/technical/stopped") is not None:
                        raw_trans.append((ev_sec, mi, m_num, sk, "hand_stop", "stopped", "Stopped (+)", "<stopped/>", "tech"))
                    if ch.find("grace") is None:
                        end_sec = ev_sec + float(dur_q) * (60.0 / b_bpm)
                        staff_notes.setdefault(sk, []).append((ev_sec, end_sec, mi, m_num))

        if not raw_trans:
            continue

        # Merge/deduplicate co-located events at the EXACT same (staff, bar, rounded_onset, kind) (V098-08 / V098-R2-02):
        # prefer specific non-generic subtype and human text label over raw XML playback tag!
        dedup_trans: list[tuple[float, int, str, str, str, str, str, str, str]] = []
        slot_idx: dict[tuple[str, int, int, str], int] = {}
        for tr in raw_trans:
            key_t = int(round(tr[0] * 1000))
            key = (tr[3], tr[1], key_t, tr[4])
            if key not in slot_idx:
                slot_idx[key] = len(dedup_trans)
                dedup_trans.append(tr)
            else:
                prev_i = slot_idx[key]
                old = dedup_trans[prev_i]
                merged_sub = old[5] if old[5] != "generic" else tr[5]
                if old[5] == "generic" and tr[5] != "generic":
                    merged_sub = tr[5]
                use_new_label = (old[8] != "text" and tr[8] == "text")
                merged_label = tr[6] if use_new_label else old[6]
                merged_raw = tr[7] if use_new_label else old[7]
                merged_src = "text" if (old[8] == "text" or tr[8] == "text") else old[8]
                dedup_trans[prev_i] = (
                    old[0], old[1], old[2], old[3], old[4],
                    merged_sub, merged_label, merged_raw, merged_src,
                )

        # Pass 2: Evaluate each changeover's real physical window + mute/instrument state machine
        mute_state: dict[str, str] = {}     # staff -> "open" | "muted" | "hand_stop"
        mute_subtype: dict[str, str] = {}   # staff -> "open" | "straight" | "cup" | "generic" | "stopped"
        cur_inst_label: dict[str, str] = {}
        p_doublings = 0
        p_mutes = 0
        p_p0 = 0
        p_p1 = 0
        p_p2 = 0

        for ev_sec, mi, m_num, sk, kind, subtype, target_label, raw_text, source in dedup_trans:
            s_notes = staff_notes.get(sk, [])
            # V098-07: Track MAX end_sec among all sounding notes starting before ev_sec (handles polyphony/unequal chords!)
            prev_note = None
            next_note = None
            for nt in s_notes:
                if nt[0] < ev_sec - 1e-6:
                    if prev_note is None or (nt[1], nt[2]) >= (prev_note[1], prev_note[2]):
                        prev_note = nt
                elif nt[0] >= ev_sec - 1e-6 and next_note is None:
                    next_note = nt

            is_doubling = kind == "doubling"
            prev_m = mute_state.get(sk, "open")
            prev_sub = mute_subtype.get(sk, "open")

            # V098-08: Suppress duplicate <note><instrument> event when rest-bar text already switched to this instrument
            if is_doubling and source == "note_inst":
                if sk in cur_inst_label and _norm_inst_key(cur_inst_label[sk]) == _norm_inst_key(target_label):
                    continue

            # V098-08: Consecutive <stopped/> / hand_stop markings while already hand-stopped are continuations, not swaps!
            if kind == "hand_stop" and prev_m == "hand_stop":
                continue

            # V098-R2-02: Per-note playback <play><mute> repeating an active mute/open state is a silent continuation!
            if source == "xml":
                if kind == "mute_on" and prev_m == "muted" and (prev_sub == subtype or prev_sub == "generic" or subtype == "generic"):
                    if prev_sub == "generic" and subtype != "generic":
                        mute_subtype[sk] = subtype
                    continue
                if kind == "mute_off" and prev_m == "open":
                    continue

            is_redundant = False
            eff_threshold_kind = kind

            if is_doubling:
                p_doublings += 1
                prev_inst = cur_inst_label.get(sk, pname)
                cur_inst_label[sk] = target_label
                ev_desc = f"{prev_inst} -> {target_label}"
            else:
                p_mutes += 1
                if kind == "mute_on":
                    if prev_m == "muted" and prev_sub == subtype:
                        is_redundant = True
                        p_p2 += 1
                        issues.append(
                            {
                                "type": "redundant_mute_on",
                                "severity": "P2",
                                "part_id": pid,
                                "part_name": pname,
                                "measure": mi + 1,
                                "measure_number": m_num,
                                "time": _format_mmss(ev_sec),
                                "detail": f"{pname} m.{m_num}: '{raw_text}' issued while already muted ({subtype})",
                            }
                        )
                    mute_state[sk] = "muted"
                    mute_subtype[sk] = subtype
                    ev_desc = (
                        f"Mute Swap ({prev_sub} -> {subtype})"
                        if (prev_m == "muted" and prev_sub != subtype)
                        else f"Mute ON ({target_label})"
                    )
                elif kind == "hand_stop":
                    mute_state[sk] = "hand_stop"
                    mute_subtype[sk] = "stopped"
                    ev_desc = f"Hand-Stop ({target_label})"
                else:
                    if prev_m == "open":
                        is_redundant = True
                        p_p2 += 1
                        issues.append(
                            {
                                "type": "redundant_mute_off",
                                "severity": "P2",
                                "part_id": pid,
                                "part_name": pname,
                                "measure": mi + 1,
                                "measure_number": m_num,
                                "time": _format_mmss(ev_sec),
                                "detail": f"{pname} m.{m_num}: '{raw_text}' issued while already open/unmuted",
                            }
                        )
                    elif prev_m == "hand_stop":
                        # Hand-stop -> open is near-instantaneous (uses hand_stop threshold, NOT physical mute!)
                        eff_threshold_kind = "hand_stop"
                    mute_state[sk] = "open"
                    mute_subtype[sk] = "open"
                    ev_desc = f"Mute OFF ({target_label})"

            p0_thr, p1_thr = _changeover_thresholds(pname, eff_threshold_kind)
            avail_sec: float | None = None
            rest_bars = 0
            status = "OK"

            if is_redundant:
                # V098-08: Cautionary/redundant same-state directives NEVER trigger false P0 or prep cues!
                status = "REDUNDANT"
            elif prev_note is None:
                status = "INIT"
            elif next_note is None:
                status = "UNUSED"
                p_p2 += 1
                issues.append(
                    {
                        "type": "unused_changeover",
                        "severity": "P2",
                        "part_id": pid,
                        "part_name": pname,
                        "measure": mi + 1,
                        "measure_number": m_num,
                        "time": _format_mmss(ev_sec),
                        "detail": f"{pname} m.{m_num}: {ev_desc} has no following notes",
                    }
                )
            else:
                avail_sec = max(0.0, next_note[0] - prev_note[1])
                rest_bars = max(0, next_note[2] - prev_note[2] - 1)
                if avail_sec < p0_thr:
                    status = "P0_IMPOSSIBLE"
                    p_p0 += 1
                    issues.append(
                        {
                            "type": "impossible_changeover",
                            "severity": "P0",
                            "part_id": pid,
                            "part_name": pname,
                            "measure": mi + 1,
                            "measure_number": m_num,
                            "time": _format_mmss(ev_sec),
                            "available_sec": round(avail_sec, 2),
                            "required_sec": p0_thr,
                            "rest_bars": rest_bars,
                            "detail": (
                                f"{pname} m.{m_num}: {ev_desc} has only {avail_sec:.1f}s "
                                f"(need >= {p0_thr:.1f}s; consider splitting to assistant player)"
                            ),
                        }
                    )
                elif avail_sec < p1_thr:
                    status = "P1_TIGHT"
                    p_p1 += 1
                    issues.append(
                        {
                            "type": "tight_changeover",
                            "severity": "P1",
                            "part_id": pid,
                            "part_name": pname,
                            "measure": mi + 1,
                            "measure_number": m_num,
                            "time": _format_mmss(ev_sec),
                            "available_sec": round(avail_sec, 2),
                            "required_sec": p1_thr,
                            "rest_bars": rest_bars,
                            "detail": (
                                f"{pname} m.{m_num}: {ev_desc} is tight ({avail_sec:.1f}s; "
                                f"recommended >= {p1_thr:.1f}s — add advance prep cue)"
                            ),
                        }
                    )

                if auto_insert_prep_cues and rest_bars >= 2 and mi >= next_note[2] - 1:
                    prep_bar_idx = prev_note[2] + 1
                    if 0 <= prep_bar_idx < mi and (sk, prep_bar_idx) not in bar_has_prep_cue:
                        bars_ahead = next_note[2] - prep_bar_idx
                        short_act = (
                            f"Take {target_label}"
                            if is_doubling
                            else ("Mute ON" if kind == "mute_on" else ("Stopped" if kind == "hand_stop" else "Remove mute"))
                        )
                        cue_txt = f"[Prep: {short_act} in {bars_ahead} bars]"
                        _insert_prep_cue_in_measure(
                            ms[prep_bar_idx],
                            cue_txt,
                            staff=sk,
                            tag_rehearsal_layer=tag_rehearsal_layer,
                            used_ids=used_ids,
                            reh_ctr=reh_ctr,
                        )
                        bar_has_prep_cue.add((sk, prep_bar_idx))
                        prep_cues_inserted += 1

            events_out.append(
                {
                    "part_id": pid,
                    "part_name": pname,
                    "staff": sk,
                    "measure": mi + 1,
                    "measure_number": m_num,
                    "time": _format_mmss(ev_sec),
                    "time_sec": round(ev_sec, 1),
                    "kind": kind,
                    "subtype": subtype,
                    "event": ev_desc,
                    "raw_text": raw_text,
                    "available_sec": round(avail_sec, 2) if avail_sec is not None else None,
                    "rest_bars": rest_bars,
                    "required_p0_sec": p0_thr,
                    "required_p1_sec": p1_thr,
                    "status": status,
                }
            )

        part_summaries.append(
            {
                "part_id": pid,
                "part_name": pname,
                "doublings": p_doublings,
                "mutes": p_mutes,
                "p0_impossible": p_p0,
                "p1_tight": p_p1,
                "p2_advisory": p_p2,
            }
        )

    if auto_insert_prep_cues and tag_rehearsal_layer and prep_cues_inserted > 0:
        reh_count = sum(1 for el in root.iter() if isinstance(el.tag, str) and _is_reh_container(el))
        _set_misc_field(root, "gm:rehearsal-layer-count", str(reh_count))

    total_p0 = sum(1 for it in issues if it["severity"] == "P0")
    total_p1 = sum(1 for it in issues if it["severity"] == "P1")
    total_p2 = sum(1 for it in issues if it["severity"] == "P2")
    n_dbl = sum(1 for e in events_out if e["kind"] == "doubling")
    n_mt = sum(1 for e in events_out if e["kind"] != "doubling")
    out_bytes = serialize_musicxml(root)
    summary_zh = (
        f"换乐器与弱音器质检：共 {len(events_out)} 处切换（换乐器 {n_dbl} / 弱音器 {n_mt}），"
        f"P0 物理不可行 {total_p0} · P1 紧凑 {total_p1} · P2 提示 {total_p2}"
        + (f" · 已插入预备提示 {prep_cues_inserted} 处" if prep_cues_inserted > 0 else "")
    )
    summary_en = (
        f"Doubling & Mute Audit: {len(events_out)} transitions ({n_dbl} doublings / {n_mt} mutes), "
        f"P0 impossible {total_p0} · P1 tight {total_p1} · P2 advisory {total_p2}"
        + (f" · Inserted {prep_cues_inserted} prep cues" if prep_cues_inserted > 0 else "")
    )
    report = {
        "title": title,
        "total_changeovers": len(events_out),
        "total_doublings": n_dbl,
        "total_mutes": n_mt,
        "p0_impossible": total_p0,
        "p1_tight": total_p1,
        "p2_advisory": total_p2,
        "prep_cues_inserted": prep_cues_inserted,
        "status": "critical" if total_p0 > 0 else ("warning" if total_p1 > 0 else "clean"),
        "summary_zh": summary_zh,
        "summary_en": summary_en,
        "parts": part_summaries,
        "events": events_out,
        "issues": issues,
    }
    return out_bytes, report


def build_doubling_mute_sheet_pdf(xml_bytes: bytes) -> tuple[bytes, dict]:
    """Generate an overflow-proof A4 Woodwind Doubling & Brass Mute Changeover Cue Sheet PDF."""
    _, rep = audit_doubling_and_mutes(xml_bytes, auto_insert_prep_cues=False)
    doc = fitz.open()
    try:
        ink = (0.11, 0.11, 0.13)
        muted = (0.42, 0.42, 0.46)
        crimson = (0.58, 0.11, 0.14)
        amber = (0.68, 0.42, 0.06)
        emerald = (0.09, 0.45, 0.28)
        rule_c = (0.86, 0.84, 0.80)
        margin = 36.0
        pw, ph = 595.0, 842.0
        uw = pw - 2 * margin
        y_limit = ph - 44.0

        def _new_page(page_num: int, subtitle: str) -> tuple[fitz.Page, float]:
            p = _new_report_page(doc, pw, ph)
            p.draw_rect(fitz.Rect(0, 0, pw, 6), color=crimson, fill=crimson)
            p.insert_text(fitz.Point(margin, 32), "GRACEFUL MELODY · ORCHESTRAL DOUBLING & MUTE CUE SHEET", fontname="helv", fontsize=8.5, color=crimson)
            p.insert_text(fitz.Point(pw - margin - 52, 32), f"Page {page_num}", fontname="helv", fontsize=8.5, color=muted)
            title_txt = _xml_safe_text(str(rep["title"]))
            fn_t = _pdf_font(title_txt)
            hdr = _fit_text_to_width(title_txt, fontname=fn_t, fontsize=16.0, max_width=uw)
            p.insert_text(fitz.Point(margin, 54), hdr, fontname=fn_t, fontsize=16.0, color=ink)
            fn_s = _pdf_font(subtitle)
            p.insert_text(fitz.Point(margin, 70), _fit_text_to_width(subtitle, fontname=fn_s, fontsize=9.2, max_width=uw), fontname=fn_s, fontsize=9.2, color=muted)
            p.draw_line(fitz.Point(margin, 78), fitz.Point(pw - margin, 78), color=rule_c, width=0.8)
            return p, 92.0

        page_no = 1
        page, y = _new_page(page_no, "Woodwind Instrument Swaps & Brass/String Mute Transitions — Wall-Clock Feasibility Audit")

        kpis = [
            ("TOTAL CUES", str(rep["total_changeovers"]), ink),
            ("DOUBLINGS", str(rep["total_doublings"]), ink),
            ("MUTES", str(rep["total_mutes"]), ink),
            ("P0 IMPOSSIBLE", str(rep["p0_impossible"]), crimson if rep["p0_impossible"] else emerald),
            ("P1 TIGHT", str(rep["p1_tight"]), amber if rep["p1_tight"] else emerald),
        ]
        kw = (uw - 24.0) / 5.0
        for idx, (lbl, val, col) in enumerate(kpis):
            x0 = margin + idx * (kw + 6.0)
            box = fitz.Rect(x0, y, x0 + kw, y + 44)
            page.draw_rect(box, color=rule_c, fill=(1, 1, 1), width=0.7)
            page.insert_text(fitz.Point(x0 + 8, y + 14), lbl, fontname="helv", fontsize=7.0, color=muted)
            page.insert_text(fitz.Point(x0 + 8, y + 34), val, fontname="helv", fontsize=14.0, color=col)
        y += 58.0

        cols = [
            ("Part", 105.0),
            ("Bar", 42.0),
            ("Time", 44.0),
            ("Changeover Event", 168.0),
            ("Gap (s / bars)", 88.0),
            ("Status", uw - 447.0),
        ]

        def _draw_hdr() -> None:
            nonlocal y
            page.draw_rect(fitz.Rect(margin, y, pw - margin, y + 20), color=crimson, fill=crimson)
            cx = margin + 4
            for cname, cw in cols:
                page.insert_text(fitz.Point(cx, y + 13.5), cname, fontname="helv", fontsize=8.0, color=(1, 1, 1))
                cx += cw
            y += 22.0

        _draw_hdr()
        events = rep["events"]
        if not events:
            _insert_fitted_textbox(
                page, fitz.Rect(margin + 4, y + 6, pw - margin - 4, y + 32),
                "No woodwind doublings or mute directives detected in this score.",
                fontname="helv", start_size=9.5, min_size=7.5, color=muted,
            )
        else:
            for idx, ev in enumerate(events):
                gap_str = (
                    f"{ev['available_sec']:.1f}s ({ev['rest_bars']}b)"
                    if ev["available_sec"] is not None
                    else ("Redundant" if ev["status"] == "REDUNDANT" else "Initial")
                )
                vals = [
                    _xml_safe_text(str(ev["part_name"])),
                    f"m.{ev['measure_number']}",
                    ev["time"],
                    _xml_safe_text(str(ev["event"])),
                    gap_str,
                    ev["status"],
                ]
                row_h = max(
                    18.0,
                    _estimate_wrapped_box_height(vals[0], fontname=_pdf_font(vals[0]), fontsize=8.2, max_width=cols[0][1] - 6),
                    _estimate_wrapped_box_height(vals[3], fontname=_pdf_font(vals[3]), fontsize=8.2, max_width=cols[3][1] - 6),
                ) + 4.0
                if y + row_h > y_limit:
                    page_no += 1
                    page, y = _new_page(page_no, "Doubling & Mute Cue Sheet (continued)")
                    _draw_hdr()
                if idx % 2 == 1:
                    page.draw_rect(fitz.Rect(margin, y, pw - margin, y + row_h), color=None, fill=(0.955, 0.948, 0.935))
                st_col = crimson if ev["status"].startswith("P0") else (amber if ev["status"].startswith("P1") else (emerald if ev["status"] in ("OK", "INIT") else muted))
                cx = margin + 4
                for ci, ((_cn, cw), txt) in enumerate(zip(cols, vals)):
                    col_c = st_col if ci == 5 else ink
                    _insert_fitted_textbox(
                        page, fitz.Rect(cx, y + 2, cx + cw - 4, y + row_h - 2),
                        txt, fontname=_pdf_font(txt), start_size=8.2, min_size=6.2, color=col_c,
                    )
                    cx += cw
                page.draw_line(fitz.Point(margin, y + row_h), fitz.Point(pw - margin, y + row_h), color=rule_c, width=0.4)
                y += row_h

        pdf_bytes = doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()
    return pdf_bytes, rep


# =============================================================================
# 2. Authoritative Score-to-Part Errata Auto-Resolver (Score -> Part Sync)
# =============================================================================

_SUPPORTED_ERRATA_CATEGORIES = ("rehearsal_mark", "time_signature", "key_signature", "tempo", "dynamics")


def _get_or_create_opening_attributes(m: etree._Element) -> etree._Element:
    """Return opening `<attributes>` BEFORE any note/backup/forward, or insert one after `<print>`/`<barline location='left'>` (V098-03)."""
    children = list(m)
    ins_pos = 0
    for i, ch in enumerate(children):
        if not isinstance(ch.tag, str):
            continue
        if ch.tag in ("note", "backup", "forward"):
            break
        if ch.tag == "attributes":
            return ch
        if ch.tag == "print" or (ch.tag == "barline" and (ch.get("location") or "right").strip().lower() == "left"):
            ins_pos = i + 1
    attr = etree.Element("attributes")
    m.insert(ins_pos, attr)
    return attr


def _opening_attributes_elements(m: etree._Element) -> list[etree._Element]:
    """Return all `<attributes>` appearing before the first note/backup/forward."""
    out: list[etree._Element] = []
    for ch in m:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag in ("note", "backup", "forward"):
            break
        if ch.tag == "attributes":
            out.append(ch)
    return out


def _norm_tempo_str(raw: str | None) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    try:
        return f"{float(s):g}"
    except ValueError:
        return s


def _direction_has_tempo_words(d: etree._Element) -> bool:
    if _direction_has_dynamics(d) or _direction_has_wedge(d):
        return False
    sys_attr = (d.get("system") or "").strip().lower()
    words_els = d.findall("./direction-type/words")
    if not words_els:
        return False
    if sys_attr in ("only-top", "also-top"):
        return True
    return any(_words_is_tempo_marking(w.text) for w in words_els)


def _is_tempo_direction(d: etree._Element) -> bool:
    for dt in d.findall("./direction-type"):
        if dt.find("metronome") is not None:
            return True
    for snd in d.findall("./sound"):
        if (snd.get("tempo") or "").strip():
            return True
    return _direction_has_tempo_words(d)


def _normalize_inherited_master_direction(cloned: etree._Element) -> None:
    """Match `split_score` master propagation: force `<staff>1</staff>` and strip `<voice>`."""
    for st in cloned.findall("./staff"):
        st.text = "1"
    for vc in list(cloned.findall("./voice")):
        cloned.remove(vc)


def _tempo_direction_signature(d: etree._Element) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Full tempo signature preserving normalized float tempo, `<metronome>`, and non-dynamic tempo `<words>`."""
    snd_tempos = tuple(
        _norm_tempo_str(snd.get("tempo"))
        for snd in d.findall("./sound")
        if _norm_tempo_str(snd.get("tempo"))
    )
    mets = tuple(
        ml
        for m_el in d.findall("./direction-type/metronome")
        for ml in (_metronome_label(m_el),)
        if ml
    )
    has_dyn = _direction_has_dynamics(d) or _direction_has_wedge(d)
    words = (
        ()
        if has_dyn
        else tuple(
            " ".join((w.text or "").split()).strip()
            for w in d.findall("./direction-type/words")
            if " ".join((w.text or "").split()).strip()
        )
    )
    return snd_tempos, mets, words


def _is_rehearsal_direction(d: etree._Element) -> bool:
    return any(dt.find("rehearsal") is not None for dt in d.findall("./direction-type"))


def _direction_rehearsal_texts(d: etree._Element) -> list[str]:
    return [
        (r.text or "").strip()
        for r in d.findall("./direction-type/rehearsal")
        if (r.text or "").strip()
    ]


def _direction_has_wedge(d: etree._Element) -> bool:
    return any(dt.find("wedge") is not None for dt in d.findall("./direction-type"))


def _dynamics_only_signature(d: etree._Element) -> tuple[str, tuple[str, ...]]:
    """Canonical signature restricted strictly to `<dynamics>`, `<wedge>`, and `<sound dynamics>` (V098-02)."""
    staff = (d.findtext("staff") or "1").strip()
    toks: list[str] = []
    for dt in d.findall("./direction-type"):
        for dyn in dt.findall("./dynamics"):
            for ch in dyn:
                if isinstance(ch.tag, str):
                    toks.append(f"dyn:{ch.tag}:{(ch.text or '').strip()}" if ch.tag == "other-dynamics" else f"dyn:{ch.tag}")
        for wdg in dt.findall("./wedge"):
            wt = (wdg.get("type") or "").strip()
            wn = (wdg.get("number") or "1").strip()
            if wt:
                toks.append(f"wedge:{wn}:{wt}")
    for snd in d.findall("./sound"):
        dv = _norm_tempo_str(snd.get("dynamics"))
        if dv:
            toks.append(f"sdyn:{dv}")
    return staff, tuple(toks)


def _filter_direction_for_category(sd: etree._Element, category: str) -> etree._Element | None:
    """Deep-copy `sd`, strip IDs, and keep ONLY children belonging to `category` (V098-02)."""
    cloned = copy.deepcopy(sd)
    _strip_ids_recursive(cloned)
    if category == "rehearsal_mark":
        for dt in list(cloned.findall("./direction-type")):
            if dt.find("rehearsal") is None:
                cloned.remove(dt)
            else:
                for ch in list(dt):
                    if isinstance(ch.tag, str) and ch.tag != "rehearsal":
                        dt.remove(ch)
        for snd in list(cloned.findall("./sound")):
            cloned.remove(snd)
    elif category == "tempo":
        has_dyn = _direction_has_dynamics(cloned) or _direction_has_wedge(cloned)
        keep_tags = ("metronome",) if has_dyn else ("metronome", "words")
        for dt in list(cloned.findall("./direction-type")):
            if not any(dt.find(tk) is not None for tk in keep_tags):
                cloned.remove(dt)
            else:
                for ch in list(dt):
                    if isinstance(ch.tag, str) and ch.tag not in keep_tags:
                        dt.remove(ch)
        for snd in list(cloned.findall("./sound")):
            tv = (snd.get("tempo") or "").strip()
            if not tv:
                cloned.remove(snd)
            else:
                for k in list(snd.attrib):
                    if k != "tempo":
                        del snd.attrib[k]
                for ch in list(snd):
                    snd.remove(ch)
        # If direction only had <sound tempo="..."/> with no <metronome>/<words>, drop empty direction (handled as standalone <sound>)
        if not cloned.findall("./direction-type"):
            return None
    elif category == "dynamics":
        for dt in list(cloned.findall("./direction-type")):
            has_dw = dt.find("dynamics") is not None or dt.find("wedge") is not None
            if not has_dw:
                cloned.remove(dt)
            else:
                for ch in list(dt):
                    if isinstance(ch.tag, str) and ch.tag not in ("dynamics", "wedge"):
                        dt.remove(ch)
        for snd in list(cloned.findall("./sound")):
            dv = (snd.get("dynamics") or "").strip()
            if not dv:
                cloned.remove(snd)
            else:
                for k in list(snd.attrib):
                    if k != "dynamics":
                        del snd.attrib[k]
                for ch in list(snd):
                    snd.remove(ch)
    if not cloned.findall("./direction-type"):
        return None
    return cloned


def _scan_standalone_sound_tempos(m: etree._Element, start_div: Fraction) -> list[tuple[Fraction, str, etree._Element]]:
    """Collect standalone `<measure>/<sound tempo="..."/>` elements with exact chronological onset (V098-02)."""
    cur_div = start_div
    cur_t = Fraction(0)
    out: list[tuple[Fraction, str, etree._Element]] = []
    for ch in m:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "attributes":
            dv = _parse_pos_fraction(ch.findtext("divisions"))
            if dv is not None:
                cur_div = dv
        elif ch.tag == "backup":
            dv = _parse_pos_fraction(ch.findtext("duration"))
            if dv is not None:
                cur_t = max(Fraction(0), cur_t - dv / cur_div)
        elif ch.tag == "forward":
            dv = _parse_pos_fraction(ch.findtext("duration"))
            if dv is not None:
                cur_t += dv / cur_div
        elif ch.tag == "note":
            if ch.find("grace") is None and ch.find("chord") is None:
                dv = _parse_pos_fraction(ch.findtext("duration"))
                if dv is not None:
                    cur_t += dv / cur_div
        elif ch.tag == "sound":
            tv = _norm_tempo_str(ch.get("tempo"))
            if tv:
                off_f = _parse_signed_fraction(ch.findtext("offset"))
                on = max(Fraction(0), cur_t + (off_f / cur_div if off_f is not None else Fraction(0)))
                out.append((on, tv, ch))
    return out


def _normalize_fifths(f: int) -> int:
    while f > 7:
        f -= 12
    while f < -7:
        f += 12
    return f


def _parse_int_signed(raw: str | None) -> int | None:
    s = (raw or "").strip()
    if not s:
        return None
    if s.lstrip("+-").isdigit() and any(c.isdigit() for c in s):
        return int(s)
    return None


def _update_transpose_map(m: etree._Element, tr_map: dict[str, tuple[int, int]]) -> None:
    for tr in m.findall("./attributes/transpose"):
        pair = _parse_transpose_parts(tr)
        tn = (tr.get("number") or "").strip()
        if not tn:
            tr_map.clear()
            tr_map["*"] = pair
        else:
            tr_map[tn] = pair


def _lookup_transpose_pair(
    tr_map: dict[str, tuple[int, int]],
    staff_key: str,
    *,
    fallback_pair: tuple[int, int],
) -> tuple[int, int]:
    if staff_key in tr_map:
        return tr_map[staff_key]
    if "*" in tr_map:
        return tr_map["*"]
    return fallback_pair


def _prune_empty_attributes(m: etree._Element) -> None:
    for attr in list(m.findall("./attributes")):
        if not any(isinstance(ch.tag, str) for ch in attr):
            m.remove(attr)


def _insert_sound_at_onset(
    pm: etree._Element,
    snd_el: etree._Element,
    *,
    target_onset: Fraction,
    anchors: list[tuple[str, Fraction, Fraction, etree._Element, Fraction]],
) -> None:
    """Insert standalone `<sound>` at exact chronological `target_onset` using anchor `active_div` (V098-R2-03)."""
    for old_off in list(snd_el.findall("./offset")):
        snd_el.remove(old_off)

    children = list(pm)
    # 1) Exact onset match: insert immediately before the matching note/rest with NO <offset>
    for _sk, a_onset, _a_dur, a_el, _a_div in anchors:
        if a_onset == target_onset and a_el.getparent() is pm:
            pm.insert(children.index(a_el), snd_el)
            return

    # 2) Mid-note onset: insert before preceding anchor with positive <offset> scaled by anchor's active_div
    prev_anchor = None
    has_later = False
    for a in anchors:
        if a[1] < target_onset:
            prev_anchor = a
        elif a[1] > target_onset:
            has_later = True
            break
    if prev_anchor is not None and prev_anchor[3].getparent() is pm and (has_later or target_onset < prev_anchor[1] + prev_anchor[2]):
        _sk, a_onset, _a_dur, a_el, a_div = prev_anchor
        off_v = int(round(float((target_onset - a_onset) * a_div)))
        if off_v > 0:
            off_el = etree.SubElement(snd_el, "offset")
            off_el.text = str(off_v)
        pm.insert(children.index(a_el), snd_el)
        return

    # 3) At/after end of last anchor or note-free measure: insert before trailing right <barline>
    pos = len(children)
    for i, ch in enumerate(children):
        if isinstance(ch.tag, str) and ch.tag == "barline" and (ch.get("location") or "right").strip().lower() == "right":
            pos = i
            break
    pm.insert(pos, snd_el)


def apply_errata_fixes(
    score_xml_bytes: bytes,
    part_xml_bytes: bytes,
    *,
    target_part_id: str | None = None,
    categories: list[str] | None = None,
    tag_rehearsal_layer: bool = False,
) -> tuple[bytes, dict]:
    """Selectively auto-sync authoritative Full-Score markings into an orchestral Part and verify residual errata."""
    cats = (
        [c.strip().lower() for c in categories if c and c.strip()]
        if categories is not None
        else list(_SUPPORTED_ERRATA_CATEGORIES)
    )
    invalid = [c for c in cats if c not in _SUPPORTED_ERRATA_CATEGORIES]
    if invalid:
        raise ValueError(f"Unsupported errata fix categories: {invalid}. Allowed: {list(_SUPPORTED_ERRATA_CATEGORIES)}")
    cat_set = set(cats)

    score_root = parse_musicxml(score_xml_bytes)
    part_root = parse_musicxml(part_xml_bytes)
    part_parts = part_root.findall("./part")
    if len(part_parts) > 1 and not (target_part_id or "").strip():
        raise ValueError("Part XML contains multiple <part> elements; pass explicit target_part_id.")

    s_part, p_part, resolved_pid, resolved_pname = _resolve_matching_part(score_root, part_root, target_part_id)

    before_rep = diff_score_vs_part(score_xml_bytes, part_xml_bytes, part_id=resolved_pid)
    s_is_concert = score_root.find("./defaults/concert-score") is not None
    p_is_concert = part_root.find("./defaults/concert-score") is not None

    # Fallback transpose from theory DB when a part/score omits <transpose> (matches diff_score_vs_part — V098-01!)
    theory = load_theory()
    inst = theory.resolve_instrument(resolved_pname)
    inst_fallback_pair = (0, 0)
    if inst is not None and inst.transposition_semitones:
        semi = int(inst.transposition_semitones)
        oct_c = int(semi / 12) if semi % 12 == 0 else (semi // 12 if abs(semi) >= 12 else 0)
        chrom = semi - oct_c * 12
        inst_fallback_pair = (chrom, oct_c)
    s_default_tr = (0, 0) if s_is_concert else (inst_fallback_pair if s_part.find(".//attributes/transpose") is None else (0, 0))
    p_default_tr = (0, 0) if p_is_concert else (inst_fallback_pair if p_part.find(".//attributes/transpose") is None else (0, 0))

    s_timeline = _prescan_part_timeline(s_part)
    p_timeline = _prescan_part_timeline(p_part)
    if not s_timeline or not p_timeline:
        raise ValueError("Score or part contains no measures.")

    score_parts = score_root.findall("./part")
    master_part = score_parts[0] if (len(score_parts) >= 2 and score_parts[0] is not s_part) else None
    master_timeline = _prescan_part_timeline(master_part) if master_part is not None else None

    n_cmp = min(len(s_timeline), len(p_timeline))
    used_ids = _collect_existing_ids(part_root)
    reh_ctr = [0]

    fixes_by_cat: dict[str, int] = {c: 0 for c in _SUPPORTED_ERRATA_CATEGORIES}
    updated_bars: set[int] = set()

    # Running per-staff state across ALL measures (including pure rest bars — V098-01 / V098-03!)
    s_tr_by_staff: dict[str, tuple[int, int]] = {}
    p_tr_by_staff: dict[str, tuple[int, int]] = {}
    s_run_time: dict[str, str] = {}
    p_run_time: dict[str, str] = {}
    s_run_fifths: dict[str, int] = {}
    p_run_fifths: dict[str, int] = {}
    s_div_start = Fraction(1)
    p_div_start = Fraction(1)

    for idx in range(n_cmp):
        sb = s_timeline[idx]
        pb = p_timeline[idx]
        mb = master_timeline[idx] if (master_timeline is not None and idx < len(master_timeline)) else None
        sm = sb["measure"]
        pm = pb["measure"]
        bar_changed = False

        _update_transpose_map(sm, s_tr_by_staff)
        _update_transpose_map(pm, p_tr_by_staff)

        # 1. Time signature authoritative sync (supports additive, <senza-misura/>, multi-staff <time number>, master inheritance & pruning — V098-03)
        s_bar_time_els: dict[str, etree._Element] = {}
        for t_el in sm.findall("./attributes/time"):
            ts = _parse_time_element(t_el)
            if ts:
                tk = (t_el.get("number") or "*").strip()
                s_bar_time_els[tk] = t_el
                s_run_time[tk] = ts
        if not s_bar_time_els and mb is not None:
            for mt_el in mb["measure"].findall("./attributes/time"):
                if mt_el.get("number") is None:
                    mts = _parse_time_element(mt_el)
                    if mts:
                        s_bar_time_els["*"] = mt_el
                        s_run_time["*"] = mts
                        break
        p_bar_time_els: dict[str, etree._Element] = {}
        for t_el in pm.findall("./attributes/time"):
            ts = _parse_time_element(t_el)
            if ts:
                tk = (t_el.get("number") or "*").strip()
                p_bar_time_els[tk] = t_el
                p_run_time[tk] = ts

        # V098-R2-01: Structural <time>/<key> cannot coexist as duplicates in <attributes>; skip under tag_rehearsal_layer=True
        if "time_signature" in cat_set and not tag_rehearsal_layer:
            s_sig_map = {k: _parse_time_element(v) for k, v in s_bar_time_els.items()}
            p_sig_map = {k: _parse_time_element(v) for k, v in p_bar_time_els.items()}
            if s_sig_map != p_sig_map:
                # Prune spurious part-only <time> not present in score bar
                for tk, old_t in list(p_bar_time_els.items()):
                    if tk not in s_bar_time_els:
                        parent_a = old_t.getparent()
                        if parent_a is not None:
                            parent_a.remove(old_t)
                        fixes_by_cat["time_signature"] += 1
                        bar_changed = True
                # Insert/replace authoritative score <time> entries into opening <attributes>
                if s_bar_time_els:
                    p_attr = _get_or_create_opening_attributes(pm)
                    for tk, s_t in s_bar_time_els.items():
                        cur_p_t = p_bar_time_els.get(tk)
                        if cur_p_t is not None and _parse_time_element(cur_p_t) == s_sig_map[tk]:
                            continue
                        for old_t in list(pm.findall("./attributes/time")):
                            if (old_t.get("number") or "*").strip() == tk:
                                pa = old_t.getparent()
                                if pa is not None:
                                    pa.remove(old_t)
                        new_t = copy.deepcopy(s_t)
                        _strip_ids_recursive(new_t)
                        _insert_ordered(p_attr, new_t, _ATTRIBUTES_ORDER)
                        p_run_time[tk] = s_sig_map[tk]
                        fixes_by_cat["time_signature"] += 1
                        bar_changed = True

        # 2. Transposition-aware key signature authoritative sync (handles rest bars, +fifths, <cancel>, & spurious pruning — V098-01/03/R2-01/R2-04)
        s_bar_keys: dict[str, tuple[int, etree._Element]] = {}
        for k_el in sm.findall("./attributes/key"):
            fv = _parse_int_signed(k_el.findtext("./fifths"))
            if fv is not None:
                kn = (k_el.get("number") or "*").strip()
                if kn == "*":
                    s_run_fifths.clear()
                s_run_fifths[kn] = fv
                s_bar_keys[kn] = (fv, k_el)
        p_bar_keys: dict[str, tuple[int, etree._Element]] = {}
        for k_el in pm.findall("./attributes/key"):
            fv = _parse_int_signed(k_el.findtext("./fifths"))
            if fv is not None:
                kn = (k_el.get("number") or "*").strip()
                if kn == "*":
                    p_run_fifths.clear()
                p_run_fifths[kn] = fv
                p_bar_keys[kn] = (fv, k_el)

        if "key_signature" in cat_set and not tag_rehearsal_layer:
            # Prune spurious part-only <key> when score has no key change here (implicit C major = 0 in Bar 1 — V098-R2-04!)
            for kn, (p_fv, old_k) in list(p_bar_keys.items()):
                if kn not in s_bar_keys:
                    s_ref_f = s_run_fifths.get(kn, s_run_fifths.get("*", 0))
                    s_eff = _effective_transpose_semitones(_lookup_transpose_pair(s_tr_by_staff, kn, fallback_pair=s_default_tr), s_is_concert)
                    p_eff = _effective_transpose_semitones(_lookup_transpose_pair(p_tr_by_staff, kn, fallback_pair=p_default_tr), p_is_concert)
                    exp_f = _normalize_fifths(s_ref_f + _expected_key_shift_fifths(s_eff - p_eff))
                    if p_fv != exp_f:
                        pa = old_k.getparent()
                        if pa is not None:
                            pa.remove(old_k)
                        p_run_fifths[kn] = exp_f
                        fixes_by_cat["key_signature"] += 1
                        bar_changed = True

            for kn, (s_f, s_k) in s_bar_keys.items():
                s_eff = _effective_transpose_semitones(_lookup_transpose_pair(s_tr_by_staff, kn, fallback_pair=s_default_tr), s_is_concert)
                p_eff = _effective_transpose_semitones(_lookup_transpose_pair(p_tr_by_staff, kn, fallback_pair=p_default_tr), p_is_concert)
                expected_p_fifths = _normalize_fifths(s_f + _expected_key_shift_fifths(s_eff - p_eff))
                cur_p_f = p_bar_keys[kn][0] if kn in p_bar_keys else p_run_fifths.get(kn, p_run_fifths.get("*"))
                if cur_p_f != expected_p_fifths:
                    p_attr = _get_or_create_opening_attributes(pm)
                    for old_k in list(pm.findall("./attributes/key")):
                        if (old_k.get("number") or "*").strip() == kn:
                            pa = old_k.getparent()
                            if pa is not None:
                                pa.remove(old_k)
                    new_k = copy.deepcopy(s_k)
                    _strip_ids_recursive(new_k)
                    # Transpose or strip <cancel> if key shifted (V098-01)
                    if expected_p_fifths != s_f:
                        for c_el in list(new_k.findall("./cancel")):
                            c_fv = _parse_int_signed(c_el.text)
                            if c_fv is not None:
                                c_el.text = str(_normalize_fifths(c_fv + _expected_key_shift_fifths(s_eff - p_eff)))
                            else:
                                new_k.remove(c_el)
                    f_el = new_k.find("./fifths")
                    if f_el is None:
                        f_el = etree.SubElement(new_k, "fifths")
                    f_el.text = str(expected_p_fifths)
                    _insert_ordered(p_attr, new_k, _ATTRIBUTES_ORDER)
                    if kn == "*":
                        p_run_fifths.clear()
                    p_run_fifths[kn] = expected_p_fifths
                    fixes_by_cat["key_signature"] += 1
                    bar_changed = True

        # Compute local global rehearsal keys & tempo beats via _is_global_direction (exact parity with split_score & diff_score_vs_part!)
        s_local_reh_keys = {
            (d["onset"], r_txt)
            for d in sb["directions"]
            for r_txt in _direction_rehearsal_texts(d["el"])
        }
        s_local_tbeats = {
            d["onset"]
            for d in sb["directions"]
            if _is_global_direction(d["el"]) and not _is_rehearsal_direction(d["el"])
        }

        # 3. Rehearsal marks authoritative sync (inherits master-staff rehearsals + dedup under tag_rehearsal_layer — V098-02)
        if "rehearsal_mark" in cat_set:
            s_rehs = [d for d in sb["directions"] if _is_rehearsal_direction(d["el"])]
            if mb is not None:
                for md in mb["directions"]:
                    if _is_rehearsal_direction(md["el"]):
                        m_rehs = _direction_rehearsal_texts(md["el"])
                        if any((md["onset"], r_txt) not in s_local_reh_keys for r_txt in m_rehs):
                            s_rehs.append({"el": md["el"], "staff": "1", "onset": md["onset"], "div": md["div"], "from_master": True})
            p_rehs = [d for d in pb["directions"] if _is_rehearsal_direction(d["el"])]
            s_reh_sigs = sorted((d["staff"], d["onset"], tuple(_direction_rehearsal_texts(d["el"]))) for d in s_rehs)
            p_reh_sigs = sorted((d["staff"], d["onset"], tuple(_direction_rehearsal_texts(d["el"]))) for d in p_rehs)
            if s_reh_sigs != p_reh_sigs:
                existing_reh_set = set(p_reh_sigs)
                if not tag_rehearsal_layer:
                    for old_d_rec in p_rehs:
                        old_d = old_d_rec["el"]
                        if old_d.getparent() is pm and not _is_reh_container(old_d):
                            for dt in list(old_d.findall("./direction-type")):
                                if dt.find("rehearsal") is not None:
                                    old_d.remove(dt)
                            if not old_d.findall("./direction-type"):
                                if old_d.find("./sound") is not None:
                                    _hoist_direction_sounds(old_d, pm, pm.index(old_d))
                                pm.remove(old_d)
                    existing_reh_set.clear()
                for s_d_rec in s_rehs:
                    r_key = (s_d_rec["staff"], s_d_rec["onset"], tuple(_direction_rehearsal_texts(s_d_rec["el"])))
                    if r_key in existing_reh_set:
                        continue
                    cloned = _filter_direction_for_category(s_d_rec["el"], "rehearsal_mark")
                    if cloned is None:
                        continue
                    if s_d_rec.get("from_master"):
                        _normalize_inherited_master_direction(cloned)
                    if tag_rehearsal_layer:
                        cloned.set("id", _next_reh_id(used_ids, reh_ctr))
                        for r_el in cloned.findall(".//rehearsal"):
                            r_el.set("color", "#1E40AF")
                    _insert_direction_at_onset(
                        pm,
                        cloned,
                        staff=s_d_rec["staff"],
                        target_onset=s_d_rec["onset"],
                        anchors=pb["anchors"],
                        fallback_div=pb["end_div"],
                    )
                    existing_reh_set.add(r_key)
                    fixes_by_cat["rehearsal_mark"] += 1
                    bar_changed = True

        # 4. Tempo authoritative sync (master-staff inheritance + tempo words/metronome + standalone <sound tempo> — V098-02/03)
        if "tempo" in cat_set:
            s_tempos = [d for d in sb["directions"] if _is_tempo_direction(d["el"])]
            if mb is not None:
                for md in mb["directions"]:
                    if not (_is_global_direction(md["el"]) and _is_tempo_direction(md["el"])):
                        continue
                    if _is_rehearsal_direction(md["el"]):
                        m_rehs = _direction_rehearsal_texts(md["el"])
                        if any((md["onset"], r_txt) not in s_local_reh_keys for r_txt in m_rehs):
                            s_tempos.append({"el": md["el"], "staff": "1", "onset": md["onset"], "div": md["div"], "from_master": True})
                    elif md["onset"] not in s_local_tbeats:
                        s_tempos.append({"el": md["el"], "staff": "1", "onset": md["onset"], "div": md["div"], "from_master": True})
            p_tempos = [d for d in pb["directions"] if _is_tempo_direction(d["el"])]
            s_dir_tsigs = {(d["staff"], d["onset"], _tempo_direction_signature(d["el"])) for d in s_tempos}
            p_dir_tsigs = {(d["staff"], d["onset"], _tempo_direction_signature(d["el"])) for d in p_tempos}

            # Prune mismatched/spurious part <direction> tempos (preserving rehearsals, non-tempo sibling words, dynamics & sounds!)
            if not tag_rehearsal_layer:
                for old_d_rec in p_tempos:
                    old_key = (old_d_rec["staff"], old_d_rec["onset"], _tempo_direction_signature(old_d_rec["el"]))
                    if old_key in s_dir_tsigs:
                        continue
                    old_d = old_d_rec["el"]
                    if old_d.getparent() is pm and not _is_reh_container(old_d):
                        is_sys_top = (old_d.get("system") or "").strip().lower() in ("only-top", "also-top")
                        has_met = old_d.find("./direction-type/metronome") is not None
                        can_prune_words = not (_direction_has_dynamics(old_d) or _direction_has_wedge(old_d))
                        for dt in list(old_d.findall("./direction-type")):
                            if dt.find("metronome") is not None:
                                old_d.remove(dt)
                            elif can_prune_words and dt.find("words") is not None:
                                for w_el in list(dt.findall("./words")):
                                    if is_sys_top or has_met or _words_is_tempo_marking(w_el.text):
                                        dt.remove(w_el)
                                if not any(isinstance(c.tag, str) for c in dt):
                                    old_d.remove(dt)
                        for snd in list(old_d.findall("./sound")):
                            if "tempo" in snd.attrib:
                                del snd.attrib["tempo"]
                            if not snd.attrib and len(snd) == 0:
                                old_d.remove(snd)
                        if not old_d.findall("./direction-type"):
                            if old_d.find("./sound") is not None:
                                _hoist_direction_sounds(old_d, pm, pm.index(old_d))
                            pm.remove(old_d)
                        p_dir_tsigs.discard(old_key)
                        fixes_by_cat["tempo"] += 1
                        bar_changed = True

            # Insert missing score tempo <direction>s (filtered strictly to <metronome> + tempo <words> + <sound tempo>)
            s_extra_sound_tempos: list[tuple[Fraction, str]] = []
            for s_d_rec in s_tempos:
                sd = s_d_rec["el"]
                t_key = (s_d_rec["staff"], s_d_rec["onset"], _tempo_direction_signature(sd))
                if t_key in p_dir_tsigs:
                    continue
                cloned = _filter_direction_for_category(sd, "tempo")
                if cloned is None:
                    # Pure <sound tempo="..."/> inside a non-metronome direction (e.g., <words>Allegro</words> + <sound tempo>)
                    for snd in sd.findall("./sound"):
                        tv = _norm_tempo_str(snd.get("tempo"))
                        if tv:
                            s_extra_sound_tempos.append((s_d_rec["onset"], tv))
                    continue
                if s_d_rec.get("from_master"):
                    _normalize_inherited_master_direction(cloned)
                if tag_rehearsal_layer:
                    cloned.set("id", _next_reh_id(used_ids, reh_ctr))
                _insert_direction_at_onset(
                    pm,
                    cloned,
                    staff=s_d_rec["staff"],
                    target_onset=s_d_rec["onset"],
                    anchors=pb["anchors"],
                    fallback_div=pb["end_div"],
                )
                p_dir_tsigs.add(t_key)
                fixes_by_cat["tempo"] += 1
                bar_changed = True

            # Sync standalone <measure>/<sound tempo="..."/> (and direction-hoisted pure <sound tempo>)
            s_standalone = _scan_standalone_sound_tempos(sm, s_div_start)
            p_standalone = _scan_standalone_sound_tempos(pm, p_div_start)
            s_snd_pairs = {(on, tv) for on, tv, _ in s_standalone} | set(s_extra_sound_tempos)
            # Also count tempos already satisfied by a <direction>/<sound tempo> in pm
            p_covered_tempos: set[tuple[Fraction, str]] = set()
            for d_rec in pb["directions"]:
                if d_rec["el"].getparent() is pm:
                    for snd in d_rec["el"].findall("./sound"):
                        tv = _norm_tempo_str(snd.get("tempo"))
                        if tv:
                            p_covered_tempos.add((d_rec["onset"], tv))
            for on, tv, snd_el in p_standalone:
                if (on, tv) not in s_snd_pairs and not tag_rehearsal_layer:
                    if "tempo" in snd_el.attrib:
                        del snd_el.attrib["tempo"]
                    if not snd_el.attrib and len(snd_el) == 0 and snd_el.getparent() is pm:
                        pm.remove(snd_el)
                    fixes_by_cat["tempo"] += 1
                    bar_changed = True
                else:
                    p_covered_tempos.add((on, tv))

            for on, tv in sorted(s_snd_pairs):
                if (on, tv) in p_covered_tempos:
                    continue
                new_snd = etree.Element("sound", tempo=tv)
                if tag_rehearsal_layer:
                    new_snd.set("id", _next_reh_id(used_ids, reh_ctr))
                _insert_sound_at_onset(pm, new_snd, target_onset=on, anchors=pb["anchors"])
                p_covered_tempos.add((on, tv))
                fixes_by_cat["tempo"] += 1
                bar_changed = True

        # 5. Dynamics & hairpins authoritative sync (strict category filtering + wedge/sound cleanup + pruning — V098-02/03)
        if "dynamics" in cat_set:
            s_dyn_recs = [
                d for d in sb["directions"]
                if _direction_has_dynamics(d["el"]) or _direction_has_wedge(d["el"])
            ]
            p_dyn_recs = [
                d for d in pb["directions"]
                if _direction_has_dynamics(d["el"]) or _direction_has_wedge(d["el"])
            ]
            s_dyn_keys = {(d["staff"], d["onset"], _dynamics_only_signature(d["el"])) for d in s_dyn_recs}
            p_dyn_keys = {(d["staff"], d["onset"], _dynamics_only_signature(d["el"])) for d in p_dyn_recs}

            # Prune conflicting/spurious part dynamics, wedges & <sound dynamics> (even when sibling <words> stays!)
            if not tag_rehearsal_layer:
                for old_d_rec in p_dyn_recs:
                    old_key = (old_d_rec["staff"], old_d_rec["onset"], _dynamics_only_signature(old_d_rec["el"]))
                    if old_key in s_dyn_keys:
                        continue
                    old_d = old_d_rec["el"]
                    if old_d.getparent() is pm and not _is_reh_container(old_d):
                        for old_dt in list(old_d.findall("./direction-type")):
                            if old_dt.find("dynamics") is not None or old_dt.find("wedge") is not None:
                                old_d.remove(old_dt)
                        # Always strip stale <sound dynamics="..."> even if sibling <words> remains (V098-02)!
                        for snd in list(old_d.findall("./sound")):
                            if "dynamics" in snd.attrib:
                                del snd.attrib["dynamics"]
                            if not snd.attrib and len(snd) == 0:
                                old_d.remove(snd)
                        if not old_d.findall("./direction-type"):
                            if old_d.find("./sound") is not None:
                                _hoist_direction_sounds(old_d, pm, pm.index(old_d))
                            pm.remove(old_d)
                        p_dyn_keys.discard(old_key)
                        fixes_by_cat["dynamics"] += 1
                        bar_changed = True

            for s_d_rec in s_dyn_recs:
                sd = s_d_rec["el"]
                sig = _dynamics_only_signature(sd)
                if not sig[1]:
                    continue
                d_key = (s_d_rec["staff"], s_d_rec["onset"], sig)
                if d_key in p_dyn_keys:
                    continue
                cloned = _filter_direction_for_category(sd, "dynamics")
                if cloned is None:
                    continue
                if tag_rehearsal_layer:
                    cloned.set("id", _next_reh_id(used_ids, reh_ctr))
                    for el in cloned.findall(".//dynamics") + cloned.findall(".//wedge"):
                        el.set("color", "#1E40AF")
                _insert_direction_at_onset(
                    pm,
                    cloned,
                    staff=s_d_rec["staff"],
                    target_onset=s_d_rec["onset"],
                    anchors=pb["anchors"],
                    fallback_div=pb["end_div"],
                )
                p_dyn_keys.add(d_key)
                fixes_by_cat["dynamics"] += 1
                bar_changed = True

        if bar_changed:
            _prune_empty_attributes(pm)
            updated_bars.add(idx)

        s_div_start = sb["end_div"]
        p_div_start = pb["end_div"]

    total_fixes = sum(fixes_by_cat.values())
    if tag_rehearsal_layer and total_fixes > 0:
        reh_count = len(_find_rehearsal_elements(part_root))
        _set_misc_field(part_root, "gm:rehearsal-layer-count", str(reh_count))

    if cat_set:
        _sanitize_musicxml40_xsd_quirks(p_part)
    out_bytes = serialize_musicxml(part_root, sanitize_xsd=False)
    after_rep = diff_score_vs_part(score_xml_bytes, out_bytes, part_id=resolved_pid)

    before_total = len(before_rep.items)
    after_total = len(after_rep.items)
    before_p0 = sum(1 for it in before_rep.items if it.severity == "P0")
    after_p0 = sum(1 for it in after_rep.items if it.severity == "P0")
    before_p1 = sum(1 for it in before_rep.items if it.severity == "P1")
    after_p1 = sum(1 for it in after_rep.items if it.severity == "P1")
    delta = max(0, before_total - after_total)
    summary_zh = (
        f"总谱→分谱勘误修复（{resolved_pname}）：应用 {total_fixes} 项修正（覆盖 {len(updated_bars)} 小节），"
        f"勘误数 {before_total} → {after_total}（已消除 {delta} 项）"
    )
    summary_en = (
        f"Score->Part Errata Auto-Fix ({resolved_pname}): applied {total_fixes} fixes across {len(updated_bars)} bars, "
        f"errata {before_total} -> {after_total} ({delta} resolved)"
    )
    report = {
        "target_part_id": resolved_pid,
        "target_part_name": resolved_pname,
        "categories_requested": sorted(cat_set),
        "measures_compared": n_cmp,
        "measures_updated": len(updated_bars),
        "total_fixes_applied": total_fixes,
        "fixes_by_category": fixes_by_cat,
        "before_errata_count": before_total,
        "after_errata_count": after_total,
        "before_p0": before_p0,
        "after_p0": after_p0,
        "before_p1": before_p1,
        "after_p1": after_p1,
        "resolved_errata_delta": delta,
        "tag_rehearsal_layer": bool(tag_rehearsal_layer),
        "summary_zh": summary_zh,
        "summary_en": summary_en,
    }
    return out_bytes, report


# =============================================================================
# 3. Conductor Rehearsal Click-Track & Tempo-Map Standard MIDI (.mid) Export
# =============================================================================

def _encode_vlq(val: int) -> bytes:
    """Encode a non-negative integer as MIDI Variable-Length Quantity (VLQ)."""
    v = max(0, int(val))
    buf = [v & 0x7F]
    v >>= 7
    while v > 0:
        buf.append((v & 0x7F) | 0x80)
        v >>= 7
    buf.reverse()
    return bytes(buf)


def _encode_midi_track(events: list[tuple[int, int, bytes]]) -> bytes:
    """Encode sorted `(abs_tick, order_prio, raw_bytes)` events into a complete `MTrk` chunk."""
    ordered = sorted(events, key=lambda x: (x[0], x[1]))
    body = bytearray()
    prev_tick = 0
    for abs_t, _prio, payload in ordered:
        delta = max(0, abs_t - prev_tick)
        body.extend(_encode_vlq(delta))
        body.extend(payload)
        prev_tick = abs_t
    body.extend(b"\x00\xFF\x2F\x00")
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def _midi_meta_text(meta_type: int, text: str) -> bytes:
    """Encode UTF-8 MIDI meta text truncated cleanly on UTF-8 character boundary (V098-13)."""
    raw = (text or "").encode("utf-8", errors="replace")
    if len(raw) > 250:
        raw = raw[:250].decode("utf-8", errors="ignore").encode("utf-8")
    return bytes([0xFF, meta_type]) + _encode_vlq(len(raw)) + raw


def _parse_meter_spec(meter_str: str) -> tuple[int, int, list[int] | None]:
    """Parse standard (`4/4`, `6/8`), additive numerator (`3+2+3/8`), and compound-sum (`2/4+3/8`) meters (V098-05).

    Returns `(num, den, additive_groups_in_den_units_or_None)`.
    """
    s = (meter_str or "").strip()
    if not s:
        return 4, 4, None
    # Case 1: Multiple fractions joined by '+' (e.g. '2/4+3/8')
    if "/" in s and "+" in s and re.search(r"/\s*\d+\s*\+", s):
        parts = [p.strip() for p in s.split("+") if p.strip()]
        fracs: list[tuple[int, int]] = []
        for pt in parts:
            m = re.match(r"^(\d+)\s*/\s*(\d+)$", pt)
            if m:
                fracs.append((max(1, int(m.group(1))), max(1, int(m.group(2)))))
        if fracs:
            common_den = 1
            for _, d in fracs:
                common_den = math.lcm(common_den, d)
            groups = [n * (common_den // d) for n, d in fracs]
            return min(64, sum(groups)), min(32, common_den), groups
    # Case 2: Additive numerator over single denominator (e.g. '3+2+3/8')
    m_add = re.match(r"^(\d+(?:\s*\+\s*\d+)+)\s*/\s*(\d+)$", s)
    if m_add:
        groups = [max(1, int(x.strip())) for x in m_add.group(1).split("+")]
        den = max(1, min(32, int(m_add.group(2))))
        return min(64, sum(groups)), den, groups
    # Case 3: Standard N/D
    m_std = re.match(r"^(\d+)\s*/\s*(\d+)$", s)
    if m_std:
        return max(1, min(64, int(m_std.group(1)))), max(1, min(32, int(m_std.group(2)))), None
    return 4, 4, None


def _pickup_time_sig(eff_q: Fraction) -> tuple[int, int]:
    """Compute an exact power-of-two MIDI time signature `(num, den)` matching a pickup bar's quarter length (V098-05)."""
    for den in (4, 8, 16, 32):
        units = eff_q * Fraction(den, 4)
        if units.denominator == 1 and 1 <= units.numerator <= 64:
            return int(units.numerator), den
    # Fallback to nearest 16th-note count
    n16 = max(1, min(64, int(round(float(eff_q) * 4))))
    return n16, 16


def _midi_time_sig_bytes(num: int, den: int) -> bytes:
    dd = int(round(math.log2(den))) if den > 0 and (den & (den - 1) == 0) else 2
    dd = max(0, min(5, dd))
    return bytes([0xFF, 0x58, 0x04, max(1, min(255, num)), dd, 24, 8])


def _midi_tempo_bytes(bpm: float) -> bytes:
    us_per_q = max(100_000, min(16_000_000, int(round(60_000_000.0 / max(20.0, min(400.0, bpm))))))
    return bytes([0xFF, 0x51, 0x03, (us_per_q >> 16) & 0xFF, (us_per_q >> 8) & 0xFF, us_per_q & 0xFF])


def _click_offsets_for_bar(
    num: int,
    den: int,
    groups: list[int] | None,
    eff_q: Fraction,
    ppq: int,
    *,
    compound_subdivision: bool,
    is_pickup: bool = False,
) -> list[int]:
    """Return beat click tick offsets within a bar, handling compound meters, additive meters & pickups (V098-05)."""
    bar_ticks = max(1, int(round(float(eff_q) * ppq)))
    unit_ticks = max(1, int(round((4.0 / den) * ppq)))

    if not is_pickup and compound_subdivision and groups and len(groups) > 1:
        offsets: list[int] = []
        acc = 0
        for g in groups:
            if acc < bar_ticks:
                offsets.append(acc)
            acc += g * unit_ticks
        return offsets or [0]

    if compound_subdivision and den == 8 and num >= 6 and num % 3 == 0:
        step_ticks = int(round(1.5 * ppq))  # dotted quarter
    else:
        step_ticks = unit_ticks

    if is_pickup and bar_ticks > step_ticks:
        # Align upbeat clicks backwards from bar end (downbeat of Bar 1) for exact fractional pickup feel!
        rev: list[int] = []
        t = bar_ticks - step_ticks
        while t >= 0:
            rev.append(t)
            t -= step_ticks
        rev.reverse()
        if rev and rev[0] > 0:
            rev.insert(0, 0)
        return rev or [0]

    offsets = []
    t = 0
    while t < bar_ticks:
        offsets.append(t)
        t += step_ticks
    return offsets or [0]


def export_rehearsal_click_track(
    xml_bytes: bytes,
    *,
    count_in_bars: int = 1,
    compound_subdivision: bool = True,
    expand_repeats: bool = True,
) -> tuple[bytes, dict]:
    """Export a Standard Type-1 MIDI Click-Track & Tempo-Map with DAW cue markers from real expanded playback."""
    ci_bars = max(0, min(4, int(count_in_bars)))
    ppq = 480
    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("MusicXML contains no <part> elements.")

    title = _extract_work_title(root)
    part_ms = [p.findall("./measure") for p in parts]
    master_ms = part_ms[0]
    total_bars = len(master_ms)
    if total_bars == 0:
        raise ValueError("Score contains no measures.")

    # Pass 1: Extract per-bar structural metadata & playback jump directives
    cur_div = Fraction(1)
    cur_beats_q = Fraction(4, 1)
    cur_bpm = 100.0
    cur_meter = "4/4"
    initial_bpm = 100.0

    bars_meta: list[dict] = []
    bar_has_rep_fwd: list[bool] = []
    bar_rep_bwd_times: list[int] = []
    bar_endings: list[set[int] | None] = []
    bar_ending_stops: list[bool] = []
    bar_has_fine: list[bool] = []
    bar_has_dacapo: list[bool] = []
    bar_dalsegno: list[str | None] = []
    bar_tocoda: list[str | None] = []
    segno_map: dict[str, int] = {}
    default_segno_idx: int | None = None
    coda_map: dict[str, int] = {}
    explicit_coda_idx: int | None = None
    visual_coda_idxs: list[int] = []
    open_endings: set[int] | None = None

    for idx, m0 in enumerate(master_ms):
        m_num = (m0.get("number") or str(idx + 1)).strip()
        row_ms = [pm[idx] for pm in part_ms if idx < len(pm)]
        b_q = _measure_beats_fraction(m0)
        if b_q is not None and b_q > 0:
            cur_beats_q = b_q
        actual_q, cur_div = _measure_actual_extent_q(m0, cur_div)
        is_pickup = actual_q > 0 and (m0.get("implicit") == "yes" or m_num == "0" or actual_q < cur_beats_q)
        eff_q = actual_q if is_pickup else cur_beats_q

        new_meter, _asym = _read_meter_label(m0)
        if new_meter is not None:
            cur_meter = new_meter

        found_bpm, tempo_lbl = _extract_tempo_across_parts(row_ms)
        if idx == 0:
            if found_bpm is not None:
                cur_bpm = found_bpm
            initial_bpm = cur_bpm
        elif found_bpm is not None:
            cur_bpm = found_bpm

        reh_text = ""
        for rm in row_ms:
            r_el = rm.find("./direction/direction-type/rehearsal")
            if r_el is not None and (r_el.text or "").strip():
                reh_text = _xml_safe_text(r_el.text.strip())
                break

        has_fermata = any(rm.find(".//fermata") is not None for rm in row_ms) or any(
            _GP_WORDS_RE.search(w.text or "") for rm in row_ms for w in rm.findall("./direction/direction-type/words")
        )

        has_fwd = False
        bwd_times = 0
        has_end_stop = False
        for rm in row_ms:
            for rep in rm.findall("./barline/repeat"):
                rdir = (rep.get("direction") or "").strip().lower()
                if rdir == "forward":
                    has_fwd = True
                elif rdir == "backward":
                    try:
                        t_val = max(2, min(8, int((rep.get("times") or "2").strip())))
                    except ValueError:
                        t_val = 2
                    bwd_times = max(bwd_times, t_val)
            for end_el in rm.findall("./barline/ending"):
                etype = (end_el.get("type") or "").strip().lower()
                if etype == "start":
                    nums = _parse_ending_numbers(end_el.get("number"))
                    if nums:
                        open_endings = nums
                elif etype in ("stop", "discontinue"):
                    has_end_stop = True

        bar_has_rep_fwd.append(has_fwd)
        bar_rep_bwd_times.append(bwd_times)
        bar_endings.append(set(open_endings) if open_endings else None)
        bar_ending_stops.append(has_end_stop)
        if has_end_stop:
            open_endings = None

        fine_here = False
        dc_here = False
        ds_target: str | None = None
        tocoda_target: str | None = None
        for rm in row_ms:
            for snd in rm.findall(".//sound"):
                if (snd.get("fine") or "").strip().lower() in ("yes", "true", "1"):
                    fine_here = True
                if (snd.get("dacapo") or "").strip().lower() in ("yes", "true", "1"):
                    dc_here = True
                sg = (snd.get("segno") or "").strip()
                if sg and sg.lower() != "no":
                    segno_map.setdefault(sg, idx)
                    if default_segno_idx is None:
                        default_segno_idx = idx
                ds = (snd.get("dalsegno") or "").strip()
                if ds and ds.lower() != "no" and ds_target is None:
                    ds_target = ds
                cd = (snd.get("coda") or "").strip()
                if cd and cd.lower() != "no":
                    coda_map.setdefault(cd, idx)
                    if explicit_coda_idx is None:
                        explicit_coda_idx = idx
                tc = (snd.get("tocoda") or "").strip()
                if tc and tc.lower() != "no" and tocoda_target is None:
                    tocoda_target = tc
            if rm.find("./direction/direction-type/segno") is not None and default_segno_idx is None:
                default_segno_idx = idx
            if rm.find("./direction/direction-type/coda") is not None:
                visual_coda_idxs.append(idx)
            for w in rm.findall("./direction/direction-type/words"):
                wt = (w.text or "").strip()
                if not wt:
                    continue
                if _FINE_WORDS_RE.match(wt):
                    fine_here = True
                is_dc_w = bool(_DC_WORDS_RE.search(wt))
                is_ds_w = bool(_DS_WORDS_RE.search(wt))
                if is_dc_w:
                    dc_here = True
                if is_ds_w and ds_target is None:
                    ds_target = "yes"
                if not is_dc_w and not is_ds_w and _TOCODA_WORDS_RE.search(wt) and tocoda_target is None:
                    tocoda_target = "yes"

        bar_has_fine.append(fine_here)
        bar_has_dacapo.append(dc_here)
        bar_dalsegno.append(ds_target)
        bar_tocoda.append(tocoda_target)

        bars_meta.append(
            {
                "idx": idx,
                "m_num": m_num,
                "eff_q": eff_q,
                "full_q": cur_beats_q,
                "is_pickup": is_pickup and eff_q < cur_beats_q,
                "meter": cur_meter,
                "bpm": cur_bpm,
                "tempo_lbl": tempo_lbl,
                "reh": reh_text,
                "has_fermata": has_fermata,
            }
        )

    # Pass 2: Build expanded playback bar sequence
    if not expand_repeats:
        playback_seq = [(idx, 1) for idx in range(total_bars)]
    else:
        default_coda_idx = explicit_coda_idx if explicit_coda_idx is not None else (visual_coda_idxs[-1] if visual_coda_idxs else None)
        bar_is_repeating_volta = [False] * total_bars
        sp_s = 0
        while sp_s < total_bars:
            if bar_endings[sp_s] is None:
                sp_s += 1
                continue
            sp_e = sp_s
            while sp_e + 1 < total_bars and not bar_ending_stops[sp_e] and bar_endings[sp_e + 1] == bar_endings[sp_s]:
                sp_e += 1
            if any(bar_rep_bwd_times[k] >= 2 for k in range(sp_s, sp_e + 1)):
                for k in range(sp_s, sp_e + 1):
                    bar_is_repeating_volta[k] = True
            sp_s = sp_e + 1

        playback_seq: list[tuple[int, int]] = []
        visit_counts: dict[int, int] = {}
        rep_start = 0
        cur_pass = 1
        rep_taken: dict[int, int] = {}
        dc_ds_taken = False
        coda_taken = False
        i = 0
        steps = 0
        max_steps = max(total_bars * 8, 4096)

        while 0 <= i < total_bars and steps < max_steps:
            steps += 1
            if bar_has_rep_fwd[i] and cur_pass == 1:
                rep_start = i
            endings = bar_endings[i]
            if dc_ds_taken:
                if bar_is_repeating_volta[i]:
                    i += 1
                    continue
            elif endings is not None and cur_pass not in endings:
                i += 1
                continue

            visit_counts[i] = visit_counts.get(i, 0) + 1
            playback_seq.append((i, visit_counts[i]))

            if dc_ds_taken and bar_has_fine[i]:
                break
            if dc_ds_taken and not coda_taken and bar_tocoda[i] is not None:
                coda_idx = coda_map.get(bar_tocoda[i] or "", default_coda_idx)
                if coda_idx is not None and coda_idx > i:
                    coda_taken = True
                    i = coda_idx
                    continue
            if not dc_ds_taken and bar_rep_bwd_times[i] >= 2:
                taken = rep_taken.get(i, 0)
                needed = max(len(endings), bar_rep_bwd_times[i] - 1) if endings is not None else (bar_rep_bwd_times[i] - 1)
                if taken < needed:
                    rep_taken[i] = taken + 1
                    cur_pass += 1
                    i = rep_start
                    continue
                rep_start = i + 1
                cur_pass = 1
            elif not dc_ds_taken and endings is not None and (bar_ending_stops[i] or i + 1 >= total_bars or bar_endings[i + 1] != endings):
                rep_start = i + 1
                cur_pass = 1
            if not dc_ds_taken:
                if bar_has_dacapo[i]:
                    dc_ds_taken = True
                    rep_start = 0
                    cur_pass = 1
                    i = 0
                    continue
                if bar_dalsegno[i] is not None:
                    s_idx = segno_map.get(bar_dalsegno[i] or "", default_segno_idx)
                    if s_idx is not None:
                        dc_ds_taken = True
                        rep_start = s_idx
                        cur_pass = 1
                        i = s_idx
                        continue
            i += 1

    # V098-04: Guard empty playback_seq (e.g., excerpt starting inside volta ending 2)
    if not playback_seq:
        playback_seq = [(idx, 1) for idx in range(total_bars)]

    # Pass 3: Synthesize SMF Type-1 tracks (Track 0 = Tempo/Meter/Markers, Track 1 = Ch.10 Clicks)
    t0_events: list[tuple[int, int, bytes]] = [(0, 0, _midi_meta_text(0x03, f"{title} Tempo & Cues"))]
    t1_events: list[tuple[int, int, bytes]] = [(0, 0, _midi_meta_text(0x03, "Conductor Click Track"))]

    cur_tick = 0
    cum_sec = 0.0
    total_clicks = 0
    cue_markers: list[dict] = []

    first_bar = bars_meta[playback_seq[0][0]]
    last_emitted_bpm: float | None = None
    last_emitted_ts: tuple[int, int] | None = None
    last_emitted_meter_str: str | None = None

    def _emit_bar_clicks(
        bar_tick0: int,
        num: int,
        den: int,
        groups: list[int] | None,
        eff_q: Fraction,
        *,
        is_pickup: bool = False,
    ) -> int:
        nonlocal total_clicks
        bar_ticks = max(1, int(round(float(eff_q) * ppq)))
        offs = _click_offsets_for_bar(
            num, den, groups, eff_q, ppq, compound_subdivision=compound_subdivision, is_pickup=is_pickup
        )
        for ci, off in enumerate(offs):
            # V098-05: Pickup bars emit unaccented upbeat clicks (pitch 77 vel 82), NEVER false downbeat accents!
            accent = (ci == 0) and (not is_pickup)
            pitch = 76 if accent else 77
            vel = 110 if accent else 82
            t_on = bar_tick0 + off
            # V098-04: Clamp Note-OFF strictly before next click AND within bar_ticks (zero overlap!)
            next_edge = offs[ci + 1] if (ci + 1 < len(offs)) else bar_ticks
            span = max(1, next_edge - off)
            gate = min(60, max(1, span - 1)) if span > 1 else 1
            t_off = min(bar_tick0 + bar_ticks, t_on + gate)
            t1_events.append((t_on, 1, bytes([0x99, pitch, vel])))
            t1_events.append((t_off, 0, bytes([0x89, pitch, 0])))
            total_clicks += 1
        return bar_ticks

    # Optional Count-In bars at initial BPM & full Meter
    if ci_bars > 0:
        f_num, f_den, f_groups = _parse_meter_spec(first_bar["meter"])
        t0_events.append((0, 1, _midi_time_sig_bytes(f_num, f_den)))
        t0_events.append((0, 2, _midi_tempo_bytes(first_bar["bpm"])))
        t0_events.append((0, 3, _midi_meta_text(0x06, f"Count-In ({ci_bars} bar{'s' if ci_bars > 1 else ''})")))
        last_emitted_bpm = first_bar["bpm"]
        last_emitted_ts = (f_num, f_den)
        last_emitted_meter_str = first_bar["meter"]
        cue_markers.append(
            {
                "bar_index": 0,
                "measure_number": "Count-In",
                "pass_num": 1,
                "tick": 0,
                "time_sec": 0.0,
                "time_mmss": "00:00",
                "bpm": round(first_bar["bpm"], 1),
                "meter": first_bar["meter"],
                "label": f"Count-In ({ci_bars} bar{'s' if ci_bars > 1 else ''})",
            }
        )
        for _ in range(ci_bars):
            bt = _emit_bar_clicks(cur_tick, f_num, f_den, f_groups, first_bar["full_q"], is_pickup=False)
            cur_tick += bt
            cum_sec += float(first_bar["full_q"]) * (60.0 / first_bar["bpm"])

    # Score playback bars
    for b_idx, pass_num in playback_seq:
        bm = bars_meta[b_idx]
        num, den, groups = _parse_meter_spec(bm["meter"])
        is_pickup = bool(bm["is_pickup"])
        # V098-05: Emit exact pickup MIDI Time Signature on Track 0 so DAW barlines stay 100% locked!
        midi_ts = _pickup_time_sig(bm["eff_q"]) if is_pickup else (num, den)
        ts_changed = midi_ts != last_emitted_ts
        musical_meter_changed = bm["meter"] != last_emitted_meter_str
        bpm_changed = last_emitted_bpm is None or abs(bm["bpm"] - last_emitted_bpm) >= 0.5

        if ts_changed:
            t0_events.append((cur_tick, 1, _midi_time_sig_bytes(midi_ts[0], midi_ts[1])))
            last_emitted_ts = midi_ts
        if musical_meter_changed:
            last_emitted_meter_str = bm["meter"]
        if bpm_changed:
            t0_events.append((cur_tick, 2, _midi_tempo_bytes(bm["bpm"])))
            last_emitted_bpm = bm["bpm"]

        labels: list[str] = []
        if bm["reh"]:
            labels.append(f"[{bm['reh']}]")
        if bm["tempo_lbl"]:
            labels.append(bm["tempo_lbl"])
        elif bpm_changed and (b_idx > 0 or pass_num > 1):
            # V098-12: Emit tempo cue marker on D.C./repeat return to Bar 1!
            labels.append(f"q={bm['bpm']:.0f}")
        if musical_meter_changed and (b_idx > 0 or pass_num > 1):
            labels.append(bm["meter"])
        if bm["has_fermata"]:
            labels.append("Fermata")
        if b_idx == 0 and pass_num == 1 and not labels:
            labels.append("Pickup" if is_pickup else "Start")

        if labels:
            pass_sfx = f" (Pass {pass_num})" if pass_num > 1 else ""
            full_lbl = f"m.{bm['m_num']}{pass_sfx} " + " · ".join(labels)
            t0_events.append((cur_tick, 3, _midi_meta_text(0x06, full_lbl)))
            cue_markers.append(
                {
                    "bar_index": b_idx + 1,
                    "measure_number": bm["m_num"],
                    "pass_num": pass_num,
                    "tick": cur_tick,
                    "time_sec": round(cum_sec, 2),
                    "time_mmss": _format_mmss(cum_sec),
                    "bpm": round(bm["bpm"], 1),
                    "meter": bm["meter"],
                    "label": full_lbl,
                }
            )

        bt = _emit_bar_clicks(cur_tick, num, den, groups, bm["eff_q"], is_pickup=is_pickup)
        cur_tick += bt
        cum_sec += float(bm["eff_q"]) * (60.0 / bm["bpm"])

    header = b"MThd" + struct.pack(">IHHH", 6, 1, 2, ppq)
    midi_bytes = header + _encode_midi_track(t0_events) + _encode_midi_track(t1_events)

    report = {
        "title": title,
        "ppq": ppq,
        "count_in_bars": ci_bars,
        "expand_repeats": bool(expand_repeats),
        "compound_subdivision": bool(compound_subdivision),
        "total_bars_written": total_bars,
        "total_bars_played": len(playback_seq),
        "total_clicks": total_clicks,
        "total_ticks": cur_tick,
        "total_duration_sec": round(cum_sec, 1),
        "total_duration_mmss": _format_mmss(cum_sec),
        "initial_bpm": round(initial_bpm, 1),
        "marker_count": len(cue_markers),
        "midi_bytes_len": len(midi_bytes),
        "summary_zh": (
            f"排练节拍轨 MIDI：{len(playback_seq)} 实演小节（预备 {ci_bars} 小节）· "
            f"{total_clicks} 拍点击 · {len(cue_markers)} 处排练/速度标记 · 总长 {_format_mmss(cum_sec)}"
        ),
        "summary_en": (
            f"Rehearsal Click-Track MIDI: {len(playback_seq)} played bars (+{ci_bars} count-in) · "
            f"{total_clicks} clicks · {len(cue_markers)} cue markers · {_format_mmss(cum_sec)}"
        ),
        "cue_markers": cue_markers,
    }
    return midi_bytes, report
