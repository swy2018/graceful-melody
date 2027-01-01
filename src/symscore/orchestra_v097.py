"""v0.9.7 Berlin-Philharmonic Playability & Breath Auditor, Part-to-Score Back-Propagator & Concert Program Planner.

Implements three orchestra-critical workflows (100% MusicXML 4.0 XSD-compliant):
  1. `audit_orchestral_playability`:
     - Sounding-MIDI range & register audit against Berlin-Philharmonic / Adler orchestration
       standards across 30+ symphony instruments (bilingual English/German/French/Italian/Chinese
       names, honoring `<defaults><concert-score/>`, inline `<transpose>`, and `<octave-change>`):
       P0 physically unplayable out-of-range, P1 extreme register, and P2 woodwind/brass
       breath-window suffocation (`>N` consecutive beats without rest, silence gap, barline
       fermata, or breath mark).
     - Optional `auto_insert_breaths=True` inserts XSD-valid `<breath-mark/>` at musical
       phrase boundaries inside long unbroken wind/brass passages.
  2. `backpropagate_part_to_score`:
     - Propagates rehearsal bowings, articulations, balanced slurs, onset-accurate dynamics/
       wedges/directives (with rescaled `<offset>`), and optional transposed-safe pitch
       corrections (with key-map-aware spelling & accidental reconciliation) made in an
       individual Principal/Concertmaster part MusicXML back into the Conductor's Full Score.
     - Strictly XSD-valid (`xs:ID` globally unique, recursive descendant ID stripping, Urtext
       preservation when `tag_rehearsal_layer=True`, `gm:rehearsal-layer-count` synced).
  3. `build_concert_program_plan` & `build_concert_program_pdf`:
     - Aggregates multiple works/movements into a complete Concert Program Timing & Stage
       Changeover Matrix (Half 1 + Intermission + Half 2 wall-clock duration, Daniels
       orchestration shorthand per work, exact `DESK_ROSTER_PRESETS["string_desks"]` chair/
       stand/player counts, and work-to-work stagehand changeover deltas) + overflow-proof A4 PDF.
"""

from __future__ import annotations

import copy
import re
from fractions import Fraction

import fitz
from lxml import etree

from symscore.ops import _get_part_name, serialize_musicxml
from symscore.orchestra_librarian import (
    _NOTATIONS_ORDER,
    _collect_existing_ids,
    _collect_part_slur_spans,
    _hoist_direction_sounds,
    _insert_ordered,
    _next_reh_id,
    _set_misc_field,
)
from symscore.orchestra_v092 import DESK_ROSTER_PRESETS, _pdf_font
from symscore.orchestra_v093 import (
    _fit_text_to_width,
    _insert_fitted_textbox,
    _measure_actual_extent_q,
    _measure_beats_fraction,
    _new_report_page,
    _xml_safe_text,
    analyze_orchestral_instrumentation,
    classify_orchestral_instrument,
)
from symscore.orchestra_v095 import (
    _ARTICULATION_TAGS,
    _BOWING_TECH_TAGS,
    _MUTUAL_EXCL_BOWS,
    _NOTE_CHILD_ORDER,
    _STRING_DIRECTIVE_RE,
    _estimate_wrapped_box_height,
    _fifths_to_key_map,
    _get_or_create_notation_container,
    _is_reh_container,
    _note_alter_int,
    _parse_key_element,
    _parse_pos_fraction,
    _pick_free_slur_number,
)
from symscore.orchestra_v096 import (
    _format_mmss,
    _midi_to_clean_spelling,
    _note_tie_flags,
    _parse_signed_fraction,
    _pitch_to_midi_int,
    _reconcile_accidental,
    _set_pitch_el,
    analyze_conductor_roadmap,
)
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml

_NON_SYMPHONY_EXCLUDE_RE = re.compile(
    r"(?:\b(?:viola\s+da\s+gamba|electric\s+bass|bass\s+guitar|acoustic\s+guitar|guitar|"
    r"steel\s+pans?|steel\s+drums?|"
    r"recorder|soprano(?!\s+sax)|mezzo|contralto|tenor\s+voice|baritone\s+voice|bass\s+voice|"
    r"alto\s+solo|bass\s+solo|choir|chorus|vocal|voice|singer)\b|"
    r"钢鼓|合唱|人声|声乐|独唱|女高音|女中音|女低音|男高音|男中音|男低音)",
    re.I,
)

# Authoritative sounding-MIDI orchestral ranges (compound-first ordering + bilingual/CJK aliases — V097-08/R2-05/GM9_12):
# (regex, canonical_label, hard_min, comfort_min, comfort_max, hard_max, needs_breath)
_RANGE_SPECS: list[tuple[re.Pattern[str], str, int, int, int, int, bool]] = [
    (re.compile(r"\bviolino\s+piccolo\b|\bpiccolo\s+violins?\b|\bvln\.?\s*picc\.?\b", re.I), "Violino piccolo", 58, 58, 103, 108, False),
    (re.compile(r"\bvioloncello\s+piccolo\b|\bpiccolo\s+cellos?\b|\bvc\.?\s*picc\.?\b", re.I), "Violoncello piccolo", 36, 36, 86, 91, False),
    (re.compile(r"\bpicc(?:olo)?\s+clarinet\b|\be-?flat\s+clarinet\b|\beb\s+clarinet\b|\bclarinet\b[^,\n]*\bin\s+e[b♭]\b|降E调单簧管", re.I), "Eb Clarinet", 55, 55, 94, 98, True),
    (re.compile(r"\bpicc(?:olo)?\s+trumpet\b|高音小号", re.I), "Piccolo Trumpet", 62, 64, 91, 96, True),
    (re.compile(r"\bpicc(?:olo)?\b(?!.*(?:trumpet|clarinet|snare|drum))|短笛", re.I), "Piccolo", 74, 74, 105, 108, True),
    (re.compile(r"\balto\s+flute\b|中音长笛", re.I), "Alto Flute", 55, 55, 89, 91, True),
    (re.compile(r"\bbass\s+flute\b|低音长笛", re.I), "Bass Flute", 48, 48, 81, 84, True),
    (re.compile(r"\bflute\b|\bfl[öo]te\b|\bflauto\b|长笛", re.I), "Flute", 59, 60, 96, 100, True),
    (re.compile(r"\benglish\s+horn\b|\bcor\s+anglais\b|\bcorno\s+inglese\b|\benglischhorn\b|英国管", re.I), "English Horn", 52, 52, 81, 84, True),
    (re.compile(r"\boboes?\s+d['’ʼ`]?\s*amore\b|柔音双簧管", re.I), "Oboe d'amore", 55, 55, 85, 88, True),
    (re.compile(r"\boboe\b|\bhautbois\b|双簧管", re.I), "Oboe", 58, 58, 88, 91, True),
    (re.compile(r"\bbasset\s+horn\b|\bbassetthorn\b|巴塞管", re.I), "Basset Horn", 41, 41, 79, 82, True),
    (re.compile(r"\bcontrabass\s+clarinet\b|倍低音单簧管", re.I), "Contrabass Clarinet", 22, 24, 65, 70, True),
    (re.compile(r"(?:\bbass\s+clarinet\b|\bbassklarinette\b|\bclarinette\s+basse\b)[^,\n]*\bin\s+a\b(?!\s*[-–]?\s*(?:flat|sharp|♭|♯|#))|\ba\s+bass\s+clarinet\b|A\s*调?低音单簧管", re.I), "Bass Clarinet in A", 33, 34, 76, 81, True),
    (re.compile(r"\bbass\s+clarinet\b|\bbassklarinette\b|\bclarinette\s+basse\b|低音单簧管", re.I), "Bass Clarinet", 34, 36, 77, 82, True),
    (re.compile(r"(?:\bclarinet\b|\bklarinette\b|\bclarinette\b)[^,\n]*\bin\s+a\b(?!\s*[-–]?\s*(?:flat|sharp|♭|♯|#))|\ba\s+clarinet\b|A\s*调?单簧管", re.I), "Clarinet in A", 49, 49, 90, 93, True),
    (re.compile(r"\bclarinet\b|\bklarinette\b|\bclarinette\b|单簧管", re.I), "Clarinet", 50, 50, 91, 94, True),
    (re.compile(r"\bcontrabassoon\b|\bkontrafagott\b|\bcontrebasson\b|低音大管|倍低音管", re.I), "Contrabassoon", 22, 22, 58, 62, True),
    (re.compile(r"\bbassoon\b|\bfagott\b|\bbasson\b|大管|巴松", re.I), "Bassoon", 34, 34, 72, 77, True),
    (re.compile(r"\bbass\s+sax", re.I), "Bass Saxophone", 32, 34, 65, 68, True),
    (re.compile(r"\bbaritone\s+sax|上低音萨克斯", re.I), "Baritone Saxophone", 36, 37, 69, 73, True),
    (re.compile(r"\btenor\s+sax|次中音萨克斯", re.I), "Tenor Saxophone", 44, 44, 76, 80, True),
    (re.compile(r"\balto\s+sax|中音萨克斯", re.I), "Alto Saxophone", 49, 49, 81, 85, True),
    (re.compile(r"\bsoprano\s+sax|高音萨克斯", re.I), "Soprano Saxophone", 56, 56, 88, 92, True),
    (re.compile(r"\btrumpet\b|\btrompete\b|\btrompette\b|\btromba\b|\bcornet\b|小号", re.I), "Trumpet", 52, 54, 82, 86, True),
    (re.compile(r"\bhorn\b|\bwaldhorn\b|\bcorno\b|\bcor\b(?!\s+anglais)|圆号|法国号", re.I), "Horn", 35, 41, 74, 77, True),
    (re.compile(r"\bbass\s+trombone\b|\bbassposaune\b|低音长号", re.I), "Bass Trombone", 29, 34, 65, 70, True),
    (re.compile(r"\btrombone\b|\bposaune\b|长号", re.I), "Trombone", 34, 40, 70, 77, True),
    (re.compile(r"\btuba\b|大号", re.I), "Tuba", 26, 29, 58, 65, True),
    (re.compile(r"\btimpani\b|\bpauken\b|\btimbales\b|定音鼓", re.I), "Timpani", 38, 41, 57, 62, False),
    (re.compile(r"\bcelesta\b|钢片琴", re.I), "Celesta", 60, 60, 108, 108, False),
    (re.compile(r"\bharp\b|\bharfe\b|\bharpe\b|\barpa\b|竖琴", re.I), "Harp", 23, 24, 103, 104, False),
    (re.compile(r"\bpiano\b|\bklavier\b|钢琴", re.I), "Piano", 21, 21, 108, 108, False),
    (re.compile(r"\bcontrabass\b|\bdouble\s+bass\b|\bstring\s+bass\b|\bkontrabass\b|\bcontrebasse\b|\bcontrabbasso\b|低音提琴|倍大提琴", re.I), "Contrabass", 24, 28, 60, 67, False),
    (re.compile(r"\bcello\b|\bvioloncello\b|\bvioloncelle\b|大提琴", re.I), "Cello", 36, 36, 79, 88, False),
    (re.compile(r"\bviola\b|\bbratsche\b|中提琴", re.I), "Viola", 48, 48, 84, 91, False),
    (re.compile(r"\bviolin\b|\bvioline\b|\bviolon\b|\bviolino\b|小提琴", re.I), "Violin", 55, 55, 96, 103, False),
]

_MIDI_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")

_ARTICULATIONS_ORDER = [
    "accent",
    "strong-accent",
    "staccato",
    "tenuto",
    "detached-legato",
    "staccatissimo",
    "spiccato",
    "scoop",
    "plop",
    "doit",
    "falloff",
    "breath-mark",
    "caesura",
    "stress",
    "unstress",
    "soft-accent",
    "other-articulation",
]

_DANIELS_TO_DESK_KEY = {
    "vln1": "violin_1",
    "vln2": "violin_2",
    "vla": "viola",
    "vc": "cello",
    "cb": "bass",
}


def _midi_label(midi: int) -> str:
    return f"{_MIDI_NAMES[midi % 12]}{(midi // 12) - 1}"


def _lookup_range_spec(part_name: str) -> tuple[str, int, int, int, int, bool] | None:
    name = (part_name or "").strip()
    if not name or _NON_SYMPHONY_EXCLUDE_RE.search(name):
        return None
    cls = classify_orchestral_instrument(name)
    if cls.get("family") in ("voice", "voices") or cls.get("daniels_slot") == "voice":
        return None
    if cls.get("family") == "percussion" and cls.get("daniels_slot") != "timp":
        return None
    for pat, label, hmin, cmin, cmax, hmax, breath in _RANGE_SPECS:
        if pat.search(name):
            return label, hmin, cmin, cmax, hmax, breath
    return None


def _parse_transpose_parts(tr_el: etree._Element) -> tuple[int, int]:
    """Return `(chromatic, octave_change)` separately so concert-score pure octave shifts are preserved (R2-01)."""
    chrom_txt = (tr_el.findtext("chromatic") or "0").strip()
    oct_txt = (tr_el.findtext("octave-change") or "0").strip()
    try:
        chrom = int(round(float(chrom_txt)))
    except ValueError:
        chrom = 0
    try:
        oct_c = int(round(float(oct_txt)))
    except ValueError:
        oct_c = 0
    return chrom, oct_c


def _effective_transpose_semitones(tr_pair: tuple[int, int], is_concert_score: bool) -> int:
    """Per MusicXML 4.0, `<concert-score/>` preserves pure octave shifts (`chromatic == 0`, e.g. Contrabass/Piccolo/Celesta)."""
    chrom, oct_c = tr_pair
    if is_concert_score:
        return (oct_c * 12) if chrom == 0 else 0
    return chrom + oct_c * 12


def _has_breath_or_caesura(note_el: etree._Element) -> bool:
    for nt in note_el.findall("./notations"):
        if nt.find("fermata") is not None:
            return True
        for art in nt.findall("./articulations"):
            if art.find("breath-mark") is not None or art.find("caesura") is not None:
                return True
    return False


def _insert_breath_mark_xsd(note_el: etree._Element) -> bool:
    """Insert an XSD-valid `<breath-mark/>` inside `<notations><articulations>` if not already present."""
    if _has_breath_or_caesura(note_el):
        return False
    notat = None
    for nt in note_el.findall("./notations"):
        if not _is_reh_container(nt):
            notat = nt
            break
    if notat is None:
        notat = etree.Element("notations")
        _insert_ordered(note_el, notat, _NOTE_CHILD_ORDER)
    art = None
    for a in notat.findall("./articulations"):
        if not _is_reh_container(a):
            art = a
            break
    if art is None:
        art = etree.Element("articulations")
        _insert_ordered(notat, art, _NOTATIONS_ORDER)
    bm = etree.Element("breath-mark")
    _insert_ordered(art, bm, _ARTICULATIONS_ORDER)
    return True


def _strip_ids_recursive(el: etree._Element) -> None:
    """Remove all `id` attributes on `el` and its descendants to prevent MusicXML xs:ID collisions (V097-02)."""
    for sub in el.iter():
        if isinstance(sub.tag, str) and "id" in sub.attrib:
            sub.attrib.pop("id", None)


# =============================================================================
# 1. Orchestral Range, Playability & Wind/Brass Breath-Window Auditor
# =============================================================================

def _extract_score_measure_tempos(root: etree._Element) -> dict[int, float]:
    """Build 0-based measure-index -> active quarter-note BPM map from `<sound tempo>` across parts."""
    raw_by_bar: dict[int, float] = {}
    max_bars = 0
    for part in root.findall("./part"):
        ms = part.findall("./measure")
        max_bars = max(max_bars, len(ms))
        for mi, m in enumerate(ms):
            for snd in m.findall(".//sound[@tempo]"):
                try:
                    bpm = float((snd.get("tempo") or "").strip())
                except ValueError:
                    continue
                if 20.0 <= bpm <= 360.0:
                    raw_by_bar.setdefault(mi, bpm)
    if not raw_by_bar:
        return {}
    out: dict[int, float] = {}
    cur: float | None = None
    for mi in range(max_bars):
        if mi in raw_by_bar:
            cur = raw_by_bar[mi]
        if cur is not None:
            out[mi] = cur
    return out


def audit_orchestral_playability(
    xml_bytes: bytes,
    *,
    max_wind_breath_beats: float = 12.0,
    auto_insert_breaths: bool = False,
    tempo_aware_breath: bool = True,
) -> tuple[bytes, dict]:
    """Audit orchestral instrument ranges (sounding MIDI) & tempo-aware wind/brass breath windows."""
    breath_limit = Fraction(max(4.0, min(64.0, float(max_wind_breath_beats)))).limit_denominator(16)
    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("MusicXML contains no <part> elements.")

    bar_bpm_map = _extract_score_measure_tempos(root) if tempo_aware_breath else {}
    is_concert_score = root.find("./defaults/concert-score") is not None
    issues: list[dict] = []
    per_part: list[dict] = []
    breaths_inserted = 0

    for idx, part in enumerate(parts):
        pid = part.get("id") or f"P{idx + 1}"
        pname = _get_part_name(root, pid) or pid
        spec = _lookup_range_spec(pname)
        if spec is None:
            continue
        inst_label, hard_min, comfort_min, comfort_max, hard_max, needs_breath = spec

        max_staves = 1
        for st_el in part.findall(".//attributes/staves"):
            if (st_el.text or "").strip().isdigit():
                max_staves = max(max_staves, int(st_el.text.strip()))
        for st_el in part.findall(".//note/staff"):
            if (st_el.text or "").strip().isdigit():
                max_staves = max(max_staves, int(st_el.text.strip()))

        all_staves = [str(s) for s in range(1, max_staves + 1)]
        staff_transpose: dict[str, tuple[int, int]] = {sk: (0, 0) for sk in all_staves}
        staff_clef_sign: dict[str, str] = {sk: "G" for sk in all_staves}
        is_string_inst = inst_label in ("Violin", "Violino piccolo", "Viola", "Cello", "Violoncello piccolo", "Contrabass")
        cur_div = Fraction(1)
        cur_bar_beats = Fraction(4, 1)
        abs_bar_start_q = Fraction(0)

        # Wind/brass continuous breath tracker keyed by (staff, voice) with continuous timeline gap detection (V097-09)
        run_beats: dict[tuple[str, str], Fraction] = {}
        run_start_mnum: dict[tuple[str, str], str] = {}
        run_candidates: dict[tuple[str, str], list[tuple[Fraction, Fraction, int, etree._Element, str]]] = {}
        voice_last_end_q: dict[tuple[str, str], Fraction] = {}
        slur_depth: dict[tuple[str, str], int] = {}

        p_p0 = 0
        p_p1 = 0
        p_p2 = 0
        p_breaths = 0
        min_seen: int | None = None
        max_seen: int | None = None

        def _reset_all_voices() -> None:
            run_beats.clear()
            run_candidates.clear()
            run_start_mnum.clear()

        for mi, m in enumerate(part.findall("./measure")):
            bar_1 = mi + 1
            m_num = (m.get("number") or str(bar_1)).strip()

            b_q = _measure_beats_fraction(m)
            if b_q is not None and b_q > 0:
                cur_bar_beats = b_q
            actual_q, _ = _measure_actual_extent_q(m, cur_div)
            bar_extent_q = actual_q if actual_q > 0 else cur_bar_beats

            cur_t = Fraction(0)
            last_onset = Fraction(0)
            ev_list: list[tuple[Fraction, int, int, str, etree._Element, Fraction]] = []
            for ci, ch in enumerate(list(m)):
                if not isinstance(ch.tag, str):
                    continue
                if ch.tag == "attributes":
                    dv = _parse_pos_fraction(ch.findtext("divisions"))
                    if dv is not None:
                        cur_div = dv
                    ev_list.append((cur_t, 0, ci, "attributes", ch, Fraction(0)))
                elif ch.tag == "backup":
                    dv = _parse_pos_fraction(ch.findtext("duration"))
                    if dv is not None:
                        cur_t = max(Fraction(0), cur_t - dv / cur_div)
                elif ch.tag == "forward":
                    dv = _parse_pos_fraction(ch.findtext("duration"))
                    if dv is not None:
                        cur_t += dv / cur_div
                elif ch.tag == "barline":
                    if ch.find("fermata") is not None:
                        loc = (ch.get("location") or "right").strip().lower()
                        bl_t = Fraction(0) if loc == "left" else max(cur_t, bar_extent_q)
                        bl_prio = -1 if loc == "left" else 3
                        ev_list.append((bl_t, bl_prio, ci, "barline_fermata", ch, Fraction(0)))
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
                    ev_list.append((onset, 1, ci, "note", ch, dur_q))

            ev_list.sort(key=lambda x: (x[0], x[1], x[2]))

            for onset, _prio, _ci, kind, ch, dur_q in ev_list:
                if kind == "barline_fermata":
                    if needs_breath:
                        _reset_all_voices()
                    continue
                if kind == "attributes":
                    for tr in ch.findall("./transpose"):
                        t_num = (tr.get("number") or "").strip()
                        tr_pair = _parse_transpose_parts(tr)
                        targets = [t_num] if t_num else list(staff_transpose.keys())
                        for sk in targets:
                            staff_transpose[sk] = tr_pair
                    for cl in ch.findall("./clef"):
                        c_num = (cl.get("number") or "1").strip()
                        c_sign = (cl.findtext("sign") or "G").strip().upper()
                        staff_clef_sign[c_num] = c_sign
                    continue

                if ch.find("cue") is not None:
                    continue
                sk = (ch.findtext("staff") or "1").strip()
                vc = (ch.findtext("voice") or "1").strip()
                staff_transpose.setdefault(sk, (0, 0))
                sv = (sk, vc)
                is_chord = ch.find("chord") is not None
                is_grace = ch.find("grace") is not None
                abs_onset = abs_bar_start_q + onset

                if ch.find("rest") is not None:
                    if needs_breath and not is_chord:
                        run_beats[sv] = Fraction(0)
                        run_candidates[sv] = []
                        run_start_mnum.pop(sv, None)
                        voice_last_end_q[sv] = max(voice_last_end_q.get(sv, abs_onset), abs_onset + dur_q)
                    continue

                p_el = ch.find("./pitch")
                if p_el is not None:
                    w_midi = _pitch_to_midi_int(p_el)
                    if w_midi is not None:
                        eff_tr = _effective_transpose_semitones(staff_transpose.get(sk, (0, 0)), is_concert_score)
                        s_midi = w_midi + eff_tr
                        min_seen = s_midi if min_seen is None else min(min_seen, s_midi)
                        max_seen = s_midi if max_seen is None else max(max_seen, s_midi)
                        is_harmonic = is_string_inst and ch.find("./notations/technical/harmonic") is not None
                        eff_hard_max = hard_max + 12 if is_harmonic else hard_max
                        if (
                            inst_label == "Horn"
                            and staff_clef_sign.get(sk, "G") == "F"
                            and (hard_min - 12) <= s_midi < hard_min
                        ):
                            p_p1 += 1
                            issues.append(
                                {
                                    "type": "old_notation_bass_clef_horn",
                                    "severity": "P1",
                                    "part_id": pid,
                                    "part_name": pname,
                                    "instrument": inst_label,
                                    "measure": bar_1,
                                    "measure_number": m_num,
                                    "sounding_pitch": _midi_label(s_midi),
                                    "sounding_midi": s_midi,
                                    "detail": (
                                        f"{pname} (Horn) in bass clef sounds {_midi_label(s_midi)} at m.{m_num} — "
                                        f"verify whether Classical old-notation bass clef (sounding {_midi_label(s_midi + 12)})"
                                    ),
                                }
                            )
                        elif s_midi < hard_min or s_midi > eff_hard_max:
                            p_p0 += 1
                            dir_txt = f"below lowest note {_midi_label(hard_min)}" if s_midi < hard_min else f"above highest playable note {_midi_label(eff_hard_max)}"
                            issues.append(
                                {
                                    "type": "out_of_range",
                                    "severity": "P0",
                                    "part_id": pid,
                                    "part_name": pname,
                                    "instrument": inst_label,
                                    "measure": bar_1,
                                    "measure_number": m_num,
                                    "sounding_pitch": _midi_label(s_midi),
                                    "sounding_midi": s_midi,
                                    "detail": f"{pname} ({inst_label}) sounds {_midi_label(s_midi)} at m.{m_num} — {dir_txt}",
                                }
                            )
                        elif not is_harmonic and (s_midi < comfort_min or s_midi > comfort_max):
                            p_p1 += 1
                            reg_txt = f"extreme low (<{_midi_label(comfort_min)})" if s_midi < comfort_min else f"extreme high (>{_midi_label(comfort_max)})"
                            issues.append(
                                {
                                    "type": "extreme_register",
                                    "severity": "P1",
                                    "part_id": pid,
                                    "part_name": pname,
                                    "instrument": inst_label,
                                    "measure": bar_1,
                                    "measure_number": m_num,
                                    "sounding_pitch": _midi_label(s_midi),
                                    "sounding_midi": s_midi,
                                    "detail": f"{pname} ({inst_label}) sounds {_midi_label(s_midi)} at m.{m_num} — {reg_txt}",
                                }
                            )

                if needs_breath and not is_chord and not is_grace:
                    # Timeline gap detection: <forward> or omitted silent bar resets continuous wind breath (V097-09)
                    prev_end = voice_last_end_q.get(sv)
                    if prev_end is not None and abs_onset > prev_end:
                        run_beats[sv] = Fraction(0)
                        run_candidates[sv] = []
                        run_start_mnum.pop(sv, None)
                    voice_last_end_q[sv] = max(voice_last_end_q.get(sv, abs_onset), abs_onset + dur_q)

                    s_starts = sum(1 for sl in ch.findall("./notations/slur") if (sl.get("type") or "") == "start")
                    s_stops = sum(1 for sl in ch.findall("./notations/slur") if (sl.get("type") or "") == "stop")
                    cur_slur = slur_depth.get(sv, 0) + s_starts - s_stops
                    slur_depth[sv] = max(0, cur_slur)

                    prev_run = run_beats.get(sv, Fraction(0))
                    if prev_run == 0:
                        run_start_mnum[sv] = m_num
                    new_run = prev_run + dur_q
                    run_beats[sv] = new_run

                    has_tie_start, _has_tie_stop = _note_tie_flags(ch)
                    if _has_breath_or_caesura(ch):
                        run_beats[sv] = Fraction(0)
                        run_candidates[sv] = []
                        run_start_mnum.pop(sv, None)
                        continue

                    if not has_tie_start:
                        phrase_score = (2 if slur_depth[sv] == 0 else 0) + (1 if s_stops > 0 else 0)
                        run_candidates.setdefault(sv, []).append((new_run, dur_q, phrase_score, ch, m_num))

                    active_bpm = bar_bpm_map.get(mi)
                    if tempo_aware_breath and active_bpm is not None and active_bpm > 90.0:
                        eff_breath_limit = breath_limit * Fraction(min(2.5, active_bpm / 90.0)).limit_denominator(16)
                    else:
                        eff_breath_limit = breath_limit

                    if new_run > eff_breath_limit:
                        start_m = run_start_mnum.get(sv, m_num)
                        p_p2 += 1
                        est_sec = round(float(new_run) * 60.0 / active_bpm, 1) if active_bpm else None
                        tempo_note = f" (~{est_sec:.1f}s @ {int(round(active_bpm))} BPM)" if (est_sec is not None and active_bpm) else ""
                        issue_obj: dict = {
                            "type": "breath_window_needed",
                            "severity": "P2",
                            "part_id": pid,
                            "part_name": pname,
                            "instrument": inst_label,
                            "measure": bar_1,
                            "measure_number": m_num,
                            "consecutive_beats": round(float(new_run), 2),
                            "detail": f"{pname} plays {float(new_run):.1f} consecutive quarter beats{tempo_note} (m.{start_m}..m.{m_num}) without rest or breath mark",
                        }
                        if est_sec is not None:
                            issue_obj["estimated_seconds"] = est_sec
                        issues.append(issue_obj)
                        if auto_insert_breaths:
                            cands = run_candidates.get(sv, [])
                            in_window = [c for c in cands if c[0] <= eff_breath_limit and c[0] >= eff_breath_limit * Fraction(2, 5)]
                            pool = in_window or [c for c in cands if c[0] <= eff_breath_limit] or cands
                            if pool:
                                best = max(pool, key=lambda c: (c[2], c[1], c[0]))
                                if _insert_breath_mark_xsd(best[3]):
                                    breaths_inserted += 1
                                    p_breaths += 1
                                rem = max(Fraction(0), new_run - best[0])
                                run_beats[sv] = rem
                                rem_cands = [
                                    (c[0] - best[0], c[1], c[2], c[3], c[4])
                                    for c in cands
                                    if c[0] > best[0]
                                ]
                                run_candidates[sv] = rem_cands
                                if rem > 0 and rem_cands:
                                    run_start_mnum[sv] = rem_cands[0][4]
                                elif rem > 0:
                                    run_start_mnum[sv] = m_num
                                else:
                                    run_start_mnum.pop(sv, None)
                            else:
                                run_beats[sv] = Fraction(0)
                                run_candidates[sv] = []
                                run_start_mnum.pop(sv, None)
                        else:
                            run_beats[sv] = Fraction(0)
                            run_candidates[sv] = []
                            run_start_mnum.pop(sv, None)

            abs_bar_start_q += bar_extent_q

        per_part.append(
            {
                "part_id": pid,
                "part_name": pname,
                "instrument": inst_label,
                "needs_breath": needs_breath,
                "range_limit": f"{_midi_label(hard_min)}..{_midi_label(hard_max)}",
                "observed_range": f"{_midi_label(min_seen)}..{_midi_label(max_seen)}" if min_seen is not None and max_seen is not None else "n/a",
                "p0_out_of_range": p_p0,
                "p1_extreme_register": p_p1,
                "p2_breath_warnings": p_p2,
                "breaths_inserted": p_breaths,
            }
        )

    p0_tot = sum(1 for i in issues if i["severity"] == "P0")
    p1_tot = sum(1 for i in issues if i["severity"] == "P1")
    p2_tot = sum(1 for i in issues if i["severity"] == "P2")
    out_bytes = serialize_musicxml(root)
    report = {
        "parts_audited": len(per_part),
        "p0_out_of_range": p0_tot,
        "p1_extreme_register": p1_tot,
        "p2_breath_warnings": p2_tot,
        "total_issues": len(issues),
        "breaths_inserted": breaths_inserted,
        "per_part": per_part,
        "issues": issues,
        "summary_zh": (
            f"交响乐器音域与管乐呼吸质检（{len(per_part)} 个声部）："
            f"P0 超物理音域 {p0_tot} · P1 极端音区 {p1_tot} · P2 管乐缺换气口 {p2_tot}"
            + (f"（已自动插入 {breaths_inserted} 处换气记号）" if breaths_inserted else "")
            + "。"
        ),
        "summary_en": (
            f"Orchestral playability & breath audit ({len(per_part)} parts): "
            f"{p0_tot} P0 out-of-range, {p1_tot} P1 extreme register, {p2_tot} P2 wind/brass breath alerts"
            + (f" (auto-inserted {breaths_inserted} breath marks)" if breaths_inserted else "")
            + "."
        ),
    }
    return out_bytes, report


# =============================================================================
# 2. Score-to-Parts Correction Back-Propagator (Part -> Full Score)
# =============================================================================

def _norm_part_label(s: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", (s or "").lower()).strip()


def _resolve_target_part(
    score_root: etree._Element,
    part_root: etree._Element,
    target_part_id: str | None,
) -> tuple[etree._Element, etree._Element, str, str]:
    score_parts = score_root.findall("./part")
    src_parts = part_root.findall("./part")
    if not score_parts:
        raise ValueError("Full score contains no <part> elements.")
    if not src_parts:
        raise ValueError("Uploaded part file contains no <part> elements.")

    want = (target_part_id or "").strip()
    if want:
        dst_match = next((sp for sp in score_parts if (sp.get("id") or "") == want), None)
        if dst_match is None:
            raise ValueError(f"Target part_id '{want}' not found in full score.")
        dst_name = _get_part_name(score_root, want) or want
        if len(src_parts) == 1:
            return dst_match, src_parts[0], want, dst_name
        # Multi-part upload: pick matching part by id or exact normalized name (V097-11)
        src_by_id = next((p for p in src_parts if (p.get("id") or "") == want), None)
        if src_by_id is not None:
            return dst_match, src_by_id, want, dst_name
        dst_norm = _norm_part_label(dst_name)
        src_by_name = [
            p for p in src_parts
            if _norm_part_label(_get_part_name(part_root, p.get("id") or "") or "") == dst_norm and dst_norm
        ]
        if len(src_by_name) == 1:
            return dst_match, src_by_name[0], want, dst_name
        raise ValueError(
            f"Uploaded part file contains {len(src_parts)} parts and none uniquely matches target '{want}' ('{dst_name}')."
        )

    if len(src_parts) > 1:
        raise ValueError(
            f"Uploaded part file contains {len(src_parts)} parts; specify target_part_id explicitly to avoid ambiguity."
        )

    src_part = src_parts[0]
    src_pid = src_part.get("id") or "P1"
    src_name = _get_part_name(part_root, src_pid) or src_pid
    src_norm = _norm_part_label(src_name)

    # 1) Exact normalized part-name match
    for sp in score_parts:
        spid = sp.get("id") or ""
        sname = _get_part_name(score_root, spid) or spid
        if _norm_part_label(sname) == src_norm and src_norm:
            return sp, src_part, spid, sname

    # 2) Unique canonical instrument role match
    src_spec = _lookup_range_spec(src_name)
    if src_spec is not None:
        cands = []
        for sp in score_parts:
            spid = sp.get("id") or ""
            sname = _get_part_name(score_root, spid) or spid
            sp_spec = _lookup_range_spec(sname)
            if sp_spec is not None and sp_spec[0] == src_spec[0]:
                cands.append((sp, spid, sname))
        if len(cands) == 1:
            return cands[0][0], src_part, cands[0][1], cands[0][2]

    # 3) Matching part id ONLY if single-part score or compatible family
    src_fam = classify_orchestral_instrument(src_name).get("family")
    for sp in score_parts:
        spid = sp.get("id") or ""
        sname = _get_part_name(score_root, spid) or spid
        if spid == src_pid and (len(score_parts) == 1 or classify_orchestral_instrument(sname).get("family") == src_fam):
            return sp, src_part, spid, sname

    raise ValueError(
        f"Cannot uniquely match uploaded part '{src_name}' ({src_pid}) to any part in full score. "
        "Please specify target_part_id explicitly."
    )


def _prescan_part_timeline(part: etree._Element) -> list[dict]:
    """Sequentially scan ALL measures of a `<part>` to preserve running divisions, per-staff transpose & key_map (V097-06)."""
    max_staves = 1
    for st_el in part.findall(".//attributes/staves"):
        if (st_el.text or "").strip().isdigit():
            max_staves = max(max_staves, int(st_el.text.strip()))
    for st_el in part.findall(".//note/staff"):
        if (st_el.text or "").strip().isdigit():
            max_staves = max(max_staves, int(st_el.text.strip()))

    all_staves = [str(i) for i in range(1, max_staves + 1)]
    cur_div = Fraction(1)
    staff_tr: dict[str, tuple[int, int]] = {sk: (0, 0) for sk in all_staves}
    staff_fifths: dict[str, int | None] = {sk: 0 for sk in all_staves}
    staff_km: dict[str, dict[str, int]] = {sk: _fifths_to_key_map(0) for sk in all_staves}

    out: list[dict] = []
    for mi, m in enumerate(part.findall("./measure")):
        cur_t = Fraction(0)
        last_onset = Fraction(0)
        raw_events: list[tuple[Fraction, int, int, str, etree._Element, Fraction, Fraction]] = []
        for ci, ch in enumerate(list(m)):
            if not isinstance(ch.tag, str):
                continue
            if ch.tag == "attributes":
                dv = _parse_pos_fraction(ch.findtext("divisions"))
                if dv is not None:
                    cur_div = dv
                raw_events.append((cur_t, 0, ci, "attributes", ch, cur_div, Fraction(0)))
            elif ch.tag == "backup":
                dv = _parse_pos_fraction(ch.findtext("duration"))
                if dv is not None:
                    cur_t = max(Fraction(0), cur_t - dv / cur_div)
            elif ch.tag == "forward":
                dv = _parse_pos_fraction(ch.findtext("duration"))
                if dv is not None:
                    cur_t += dv / cur_div
            elif ch.tag == "direction":
                off_frac = _parse_signed_fraction(ch.findtext("offset"))
                d_onset = max(Fraction(0), cur_t + (off_frac / cur_div if off_frac is not None else Fraction(0)))
                raw_events.append((d_onset, 1, ci, "direction", ch, cur_div, Fraction(0)))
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
                raw_events.append((onset, 2, ci, "note", ch, cur_div, dur_q))

        raw_events.sort(key=lambda x: (x[0], x[1], x[2]))

        # Note clusters keyed by (staff, voice, onset_q) -> list of chronological note records
        clusters: dict[tuple[str, str, Fraction], list[dict]] = {}
        ordered_notes: list[dict] = []
        directions: list[dict] = []
        # All note heads & rests with (staff, onset_q, dur_q, el, active_div) for exact direction insertion points (R2-02)
        timeline_anchors: list[tuple[str, Fraction, Fraction, etree._Element, Fraction]] = []

        for onset, _prio, _ci, kind, ch, active_div, dur_q in raw_events:
            if kind == "attributes":
                for tr in ch.findall("./transpose"):
                    t_num = (tr.get("number") or "").strip()
                    if t_num and t_num not in staff_tr:
                        staff_tr[t_num] = (0, 0)
                        staff_fifths[t_num] = 0
                        staff_km[t_num] = _fifths_to_key_map(0)
                    tr_pair = _parse_transpose_parts(tr)
                    targets = [t_num] if t_num else list(staff_tr.keys())
                    for sk in targets:
                        staff_tr[sk] = tr_pair
                for k_el in ch.findall("./key"):
                    k_num = (k_el.get("number") or "").strip()
                    if k_num and k_num not in staff_km:
                        staff_tr[k_num] = (0, 0)
                        staff_fifths[k_num] = 0
                        staff_km[k_num] = _fifths_to_key_map(0)
                    targets = [k_num] if k_num else list(staff_km.keys())
                    f_el = k_el.find("fifths")
                    if f_el is not None and (f_el.text or "").strip():
                        try:
                            fv = int(float(f_el.text.strip()))
                            km = _fifths_to_key_map(fv)
                            for sk in targets:
                                staff_fifths[sk] = fv
                                staff_km[sk] = dict(km)
                        except ValueError:
                            pass
                    else:
                        parsed_km = _parse_key_element(k_el)
                        if parsed_km is not None:
                            for sk in targets:
                                staff_fifths[sk] = None
                                staff_km[sk] = dict(parsed_km)
            elif kind == "direction":
                sk = (ch.findtext("staff") or "1").strip()
                directions.append({"el": ch, "staff": sk, "onset": onset, "div": active_div})
            else:
                if ch.find("cue") is not None:
                    continue
                sk = (ch.findtext("staff") or "1").strip()
                if sk not in staff_tr:
                    staff_tr[sk] = (0, 0)
                    staff_fifths[sk] = 0
                    staff_km[sk] = _fifths_to_key_map(0)
                if ch.find("chord") is None and ch.find("grace") is None:
                    timeline_anchors.append((sk, onset, dur_q, ch, active_div))
                if ch.find("rest") is not None or ch.find("grace") is not None:
                    continue
                vc = (ch.findtext("voice") or "1").strip()
                rec = {
                    "el": ch,
                    "staff": sk,
                    "voice": vc,
                    "onset": onset,
                    "transpose": staff_tr[sk],
                    "fifths": staff_fifths[sk],
                    "key_map": dict(staff_km[sk]),
                    "div": active_div,
                }
                clusters.setdefault((sk, vc, onset), []).append(rec)
                ordered_notes.append(rec)

        out.append(
            {
                "mi": mi,
                "measure": m,
                "number": (m.get("number") or str(mi + 1)).strip(),
                "clusters": clusters,
                "ordered_notes": ordered_notes,
                "directions": directions,
                "anchors": timeline_anchors,
                "end_div": cur_div,
            }
        )
    return out


def _pair_chord_cluster(
    dst_recs: list[dict],
    src_recs: list[dict],
    *,
    score_is_concert: bool,
    part_is_concert: bool,
) -> list[tuple[dict, dict]]:
    """Pair chord tones by unique sounding MIDI first before falling back to XML index order (V097-11)."""
    if len(dst_recs) == 1 and len(src_recs) == 1:
        return [(dst_recs[0], src_recs[0])]

    def _s_midi(rec: dict, is_conc: bool) -> int | None:
        p = rec["el"].find("./pitch")
        if p is None:
            return None
        w = _pitch_to_midi_int(p)
        if w is None:
            return None
        return w + _effective_transpose_semitones(rec["transpose"], is_conc)

    pairs: list[tuple[dict, dict]] = []
    used_d: set[int] = set()
    used_s: set[int] = set()

    # Pass 1: exact sounding-MIDI match
    for si, sr in enumerate(src_recs):
        sm = _s_midi(sr, part_is_concert)
        if sm is None:
            continue
        for di, dr in enumerate(dst_recs):
            if di in used_d:
                continue
            if _s_midi(dr, score_is_concert) == sm:
                pairs.append((dr, sr))
                used_d.add(di)
                used_s.add(si)
                break

    # Pass 2: remaining unmatched notes by index order
    rem_d = [dst_recs[di] for di in range(len(dst_recs)) if di not in used_d]
    rem_s = [src_recs[si] for si in range(len(src_recs)) if si not in used_s]
    for dr, sr in zip(rem_d, rem_s):
        pairs.append((dr, sr))
    return pairs


def _sync_note_tech_and_art(
    dst_note: etree._Element,
    src_note: etree._Element,
    *,
    tag_rehearsal_layer: bool,
    used_ids: set[str],
    reh_ctr: list[int],
) -> int:
    """Copy bowings, technical marks, and articulations without duplicating or destroying Urtext (V097-02/03)."""
    src_techs: list[etree._Element] = []
    src_arts: list[etree._Element] = []
    for nt in src_note.findall("./notations"):
        for tech in nt.findall("./technical"):
            for child in tech:
                if isinstance(child.tag, str) and (child.tag in _BOWING_TECH_TAGS or child.tag in ("fingering", "string")):
                    src_techs.append(child)
        for art in nt.findall("./articulations"):
            for child in art:
                if isinstance(child.tag, str) and (child.tag in _ARTICULATION_TAGS or child.tag in ("breath-mark", "caesura")):
                    src_arts.append(child)

    if not src_techs and not src_arts:
        return 0

    # Collect existing marks across ALL sibling containers on dst_note (Urtext + gm-reh)
    existing_techs: set[tuple[str, str]] = set()
    existing_arts: set[str] = set()
    for nt in dst_note.findall("./notations"):
        for tech in nt.findall("./technical"):
            for c in tech:
                if isinstance(c.tag, str):
                    existing_techs.add((c.tag, (c.text or "").strip()))
        for art in nt.findall("./articulations"):
            for c in art:
                if isinstance(c.tag, str):
                    existing_arts.add(c.tag)

    incoming_techs = [item for item in src_techs if (item.tag, (item.text or "").strip()) not in existing_techs]
    incoming_arts = [item for item in src_arts if item.tag not in existing_arts]
    if not incoming_techs and not incoming_arts:
        return 0

    changed = 0
    notat = None
    for nt in dst_note.findall("./notations"):
        if not _is_reh_container(nt):
            notat = nt
            break
    if notat is None:
        notat = etree.Element("notations")
        _insert_ordered(dst_note, notat, _NOTE_CHILD_ORDER)

    if incoming_techs:
        incoming_bows = {t.tag for t in incoming_techs if t.tag in _MUTUAL_EXCL_BOWS}
        if incoming_bows:
            # When tag_rehearsal_layer=True NEVER mutate non-gm-reh Urtext containers (V097-03)!
            for nt in dst_note.findall("./notations"):
                for tech in list(nt.findall("./technical")):
                    if tag_rehearsal_layer and not _is_reh_container(tech):
                        continue
                    for b in list(tech):
                        if b.tag in _MUTUAL_EXCL_BOWS:
                            tech.remove(b)
                    if len(tech) == 0:
                        nt.remove(tech)
        tech_box = _get_or_create_notation_container(
            notat,
            "technical",
            tag_as_rehearsal_layer=tag_rehearsal_layer,
            used_ids=used_ids,
            reh_counter=reh_ctr,
        )
        for item in incoming_techs:
            sig = (item.tag, (item.text or "").strip())
            if sig in existing_techs:
                continue
            cloned = copy.deepcopy(item)
            _strip_ids_recursive(cloned)
            if tag_rehearsal_layer:
                cloned.set("color", "#1E40AF")
            tech_box.append(cloned)
            existing_techs.add(sig)
            changed += 1

    if incoming_arts:
        art_box = _get_or_create_notation_container(
            notat,
            "articulations",
            tag_as_rehearsal_layer=tag_rehearsal_layer,
            used_ids=used_ids,
            reh_counter=reh_ctr,
        )
        for item in incoming_arts:
            if item.tag in existing_arts:
                continue
            cloned = copy.deepcopy(item)
            _strip_ids_recursive(cloned)
            if tag_rehearsal_layer:
                cloned.set("color", "#1E40AF")
            _insert_ordered(art_box, cloned, _ARTICULATIONS_ORDER)
            existing_arts.add(item.tag)
            changed += 1

    return changed


def _is_dynamic_or_technique_direction(dir_el: etree._Element, *, include_dynamics: bool) -> bool:
    for dt in dir_el.findall("./direction-type"):
        if include_dynamics and (dt.find("dynamics") is not None or dt.find("wedge") is not None):
            return True
        for w in dt.findall("words"):
            if _STRING_DIRECTIVE_RE.search(w.text or ""):
                return True
    return False


def _direction_has_dynamics(dir_el: etree._Element) -> bool:
    return any(dt.find("dynamics") is not None for dt in dir_el.findall("./direction-type"))


def _direction_signature(dir_el: etree._Element) -> tuple:
    parts: list[str] = []
    for dt in dir_el.findall("./direction-type"):
        for dyn in dt.findall("./dynamics"):
            for c in dyn:
                if isinstance(c.tag, str):
                    parts.append(f"dyn:{c.tag}")
        for wg in dt.findall("./wedge"):
            parts.append(f"wedge:{wg.get('type', '')}:{wg.get('number', '1')}")
        for w in dt.findall("./words"):
            t = (w.text or "").strip().lower()
            if t:
                parts.append(f"w:{t}")
    sk = (dir_el.findtext("staff") or "1").strip()
    return (sk, tuple(parts))


def _insert_direction_at_onset(
    dm: etree._Element,
    cloned_dir: etree._Element,
    *,
    staff: str,
    target_onset: Fraction,
    anchors: list[tuple[str, Fraction, Fraction, etree._Element, Fraction]],
    fallback_div: Fraction,
) -> None:
    """Insert `cloned_dir` at exact chronological `(staff, target_onset)` in `dm` with rescaled `<offset>` (V097-04/R2-02)."""
    # Strip source <offset> first — we recompute exact delta in dst divisions only if needed
    for old_off in list(cloned_dir.findall("./offset")):
        cloned_dir.remove(old_off)

    staff_anchors = [a for a in anchors if a[0] == staff] or anchors
    children = list(dm)

    # 1) Exact onset match: insert immediately before the matching note/rest with NO <offset>
    for _sk, a_onset, _a_dur, a_el, _a_div in staff_anchors:
        if a_onset == target_onset and a_el.getparent() is dm:
            dm.insert(children.index(a_el), cloned_dir)
            return

    # 2) Mid-note onset (between anchors OR strictly inside the final anchor's duration — R2-02):
    #    insert before the preceding anchor with positive rescaled <offset>.
    prev_anchor = None
    has_later_anchor = False
    for a in staff_anchors:
        if a[1] < target_onset:
            prev_anchor = a
        elif a[1] > target_onset:
            has_later_anchor = True
            break
    if (
        prev_anchor is not None
        and prev_anchor[3].getparent() is dm
        and (has_later_anchor or target_onset < prev_anchor[1] + prev_anchor[2])
    ):
        _sk, a_onset, _a_dur, a_el, a_div = prev_anchor
        off_val = int(round(float((target_onset - a_onset) * a_div)))
        if off_val > 0:
            off_el = etree.Element("offset")
            off_el.text = str(off_val)
            if cloned_dir.find("./sound") is not None:
                off_el.set("sound", "yes")
            dt_idxs = [i for i, c in enumerate(cloned_dir) if isinstance(c.tag, str) and c.tag == "direction-type"]
            pos = (dt_idxs[-1] + 1) if dt_idxs else len(cloned_dir)
            cloned_dir.insert(pos, off_el)
        dm.insert(children.index(a_el), cloned_dir)
        return

    # 3) target_onset is at/after the end of the last anchor on this staff (e.g., end-of-bar hairpin stop):
    if staff_anchors:
        last_el = staff_anchors[-1][3]
        if last_el.getparent() is dm:
            idx = children.index(last_el) + 1
            while idx < len(children) and isinstance(children[idx].tag, str) and children[idx].tag == "note" and children[idx].find("chord") is not None:
                idx += 1
            dm.insert(idx, cloned_dir)
            return

    # Fallback: insert before trailing right <barline>
    pos = len(children)
    for i, c in enumerate(children):
        if isinstance(c.tag, str) and c.tag == "barline" and (c.get("location") or "right").lower() == "right":
            pos = i
            break
    dm.insert(pos, cloned_dir)


def backpropagate_part_to_score(
    score_xml_bytes: bytes,
    part_xml_bytes: bytes,
    *,
    target_part_id: str | None = None,
    sync_scope: str = "bowings_and_dynamics",
    tag_rehearsal_layer: bool = False,
) -> tuple[bytes, dict]:
    """Propagate markings (and optionally transposed-safe pitches) from an edited Part back into the Full Score."""
    scope = (sync_scope or "bowings_and_dynamics").strip().lower()
    if scope not in ("bowings_and_articulations", "bowings_and_dynamics", "full_with_pitches"):
        raise ValueError(f"Unsupported sync_scope: {sync_scope!r}")

    score_root = parse_musicxml(score_xml_bytes)
    part_root = parse_musicxml(part_xml_bytes)
    score_is_concert = score_root.find("./defaults/concert-score") is not None
    part_is_concert = part_root.find("./defaults/concert-score") is not None
    dst_part, src_part, resolved_pid, resolved_pname = _resolve_target_part(score_root, part_root, target_part_id)

    # Pre-scan ALL measures sequentially to preserve running divisions, per-staff transpose & key_map (V097-06)
    dst_timeline = _prescan_part_timeline(dst_part)
    src_timeline = _prescan_part_timeline(src_part)
    if not dst_timeline or not src_timeline:
        raise ValueError("Score or part contains no measures.")

    dst_by_num: dict[str, list[dict]] = {}
    for d_rec in dst_timeline:
        dst_by_num.setdefault(d_rec["number"], []).append(d_rec)

    pairs: list[tuple[dict, dict]] = []
    skipped_bars = 0
    for idx, s_rec in enumerate(src_timeline):
        cands = dst_by_num.get(s_rec["number"], [])
        if len(cands) == 1:
            pairs.append((cands[0], s_rec))
        elif idx < len(dst_timeline):
            pairs.append((dst_timeline[idx], s_rec))
        else:
            skipped_bars += 1

    used_ids = _collect_existing_ids(score_root)
    reh_ctr = [0]

    updated_bar_indices: set[int] = set()
    bowings_synced = 0
    dynamics_synced = 0
    pitches_synced = 0
    include_dyn = scope in ("bowings_and_dynamics", "full_with_pitches")
    include_pitches = scope == "full_with_pitches"

    # Track src_note -> (dst_mi, dst_note) for balanced slur span back-propagation (V097-07)
    src_to_dst_note: dict[etree._Element, tuple[int, etree._Element]] = {}

    for d_bar, s_bar in pairs:
        dm = d_bar["measure"]
        d_mi = d_bar["mi"]
        bar_changed = False

        # Build dst_note -> matched src_note map via MIDI-first chord pairing
        matched_src_for_dst: dict[etree._Element, dict] = {}
        for ckey, s_recs in s_bar["clusters"].items():
            d_recs = d_bar["clusters"].get(ckey)
            if not d_recs:
                continue
            for dr, sr in _pair_chord_cluster(
                d_recs, s_recs, score_is_concert=score_is_concert, part_is_concert=part_is_concert
            ):
                matched_src_for_dst[dr["el"]] = sr
                src_to_dst_note[sr["el"]] = (d_mi, dr["el"])

        # Walk dm's notes in chronological order for accurate bar_active accidental tracking (V097-05)
        bar_active: dict[str, dict[tuple[str, int], int]] = {}
        bar_modified_slots: dict[str, set[tuple[str, int]]] = {}

        for dr in d_bar["ordered_notes"]:
            d_note = dr["el"]
            sk = dr["staff"]
            d_km = dr["key_map"]
            d_fifths = dr["fifths"]
            st_active = bar_active.setdefault(sk, {})
            mod_slots = bar_modified_slots.setdefault(sk, set())
            _has_t_start, has_t_stop = _note_tie_flags(d_note)

            sr = matched_src_for_dst.get(d_note)
            if sr is not None:
                bc = _sync_note_tech_and_art(
                    d_note,
                    sr["el"],
                    tag_rehearsal_layer=tag_rehearsal_layer,
                    used_ids=used_ids,
                    reh_ctr=reh_ctr,
                )
                if bc > 0:
                    bowings_synced += bc
                    bar_changed = True

            dp_el = d_note.find("./pitch")
            if dp_el is None:
                continue
            old_step = (dp_el.findtext("step") or "").strip().upper()
            old_oct_txt = (dp_el.findtext("octave") or "4").strip()
            old_oct = int(old_oct_txt) if old_oct_txt.lstrip("-").isdigit() else 4
            old_alt = _note_alter_int(dp_el)
            if old_alt is None:
                continue

            cur_step, cur_alt, cur_oct = old_step, old_alt, old_oct
            pitch_changed = False

            if include_pitches and sr is not None:
                sp_el = sr["el"].find("./pitch")
                if sp_el is not None:
                    s_w_midi = _pitch_to_midi_int(sp_el)
                    d_w_midi = _pitch_to_midi_int(dp_el)
                    if s_w_midi is not None and d_w_midi is not None:
                        s_eff_tr = _effective_transpose_semitones(sr["transpose"], part_is_concert)
                        d_eff_tr = _effective_transpose_semitones(dr["transpose"], score_is_concert)
                        s_sounding = s_w_midi + s_eff_tr
                        d_sounding = d_w_midi + d_eff_tr
                        if s_sounding != d_sounding:
                            target_written_midi = s_sounding - d_eff_tr
                            if d_eff_tr == s_eff_tr:
                                st = (sp_el.findtext("step") or "C").strip().upper()
                                al = _note_alter_int(sp_el)
                                al = 0 if al is None else al
                                oc = int((sp_el.findtext("octave") or "4").strip())
                            else:
                                # Key-derived flat/sharp preference + diatonic key_map spelling (V097-05)
                                if d_fifths is not None:
                                    pref_flats = d_fifths < 0
                                else:
                                    pref_flats = sum(1 for v in d_km.values() if v < 0) > sum(1 for v in d_km.values() if v > 0)
                                st, al, oc = _midi_to_clean_spelling(
                                    target_written_midi, prefer_flats=pref_flats, key_map=d_km
                                )
                            _set_pitch_el(dp_el, st, al, oc)
                            cur_step, cur_alt, cur_oct = st, al, oc
                            pitch_changed = True
                            pitches_synced += 1
                            bar_changed = True
                            mod_slots.add((old_step, old_oct))
                            mod_slots.add((cur_step, cur_oct))

            expected_alt = st_active.get((cur_step, cur_oct), d_km.get(cur_step, 0))
            if pitch_changed:
                if has_t_stop:
                    old_acc = d_note.find("./accidental")
                    if old_acc is not None:
                        d_note.remove(old_acc)
                else:
                    _reconcile_accidental(d_note, cur_alt, expected_alt)
            elif include_pitches and not has_t_stop and (cur_step, cur_oct) in mod_slots:
                _reconcile_accidental(d_note, cur_alt, expected_alt)

            if not has_t_stop:
                st_active[(cur_step, cur_oct)] = cur_alt

        # Onset- & staff-accurate direction back-propagation with rescaled <offset> & same-onset dynamic replacement (V097-04)
        existing_dir_keys: set[tuple[str, Fraction, tuple]] = set()
        existing_dyn_at_slot: dict[tuple[str, Fraction], list[etree._Element]] = {}
        for d_dir in d_bar["directions"]:
            sig = _direction_signature(d_dir["el"])
            existing_dir_keys.add((d_dir["staff"], d_dir["onset"], sig))
            if _direction_has_dynamics(d_dir["el"]):
                existing_dyn_at_slot.setdefault((d_dir["staff"], d_dir["onset"]), []).append(d_dir["el"])

        for s_dir in s_bar["directions"]:
            sd = s_dir["el"]
            if not _is_dynamic_or_technique_direction(sd, include_dynamics=include_dyn):
                continue
            sig = _direction_signature(sd)
            if not sig[1]:
                continue
            d_key = (s_dir["staff"], s_dir["onset"], sig)
            if d_key in existing_dir_keys:
                continue

            if not tag_rehearsal_layer and _direction_has_dynamics(sd):
                for old_d in list(existing_dyn_at_slot.get((s_dir["staff"], s_dir["onset"]), [])):
                    if old_d.getparent() is dm and not _is_reh_container(old_d):
                        for old_dt in list(old_d.findall("./direction-type")):
                            if old_dt.find("dynamics") is not None:
                                old_d.remove(old_dt)
                        if not old_d.findall("./direction-type"):
                            for snd in list(old_d.findall("./sound")):
                                if "dynamics" in snd.attrib:
                                    del snd.attrib["dynamics"]
                                if not snd.attrib and len(snd) == 0:
                                    old_d.remove(snd)
                            if old_d.find("./sound") is not None:
                                _hoist_direction_sounds(old_d, dm, dm.index(old_d))
                            dm.remove(old_d)

            cloned = copy.deepcopy(sd)
            _strip_ids_recursive(cloned)
            if tag_rehearsal_layer:
                cloned.set("id", _next_reh_id(used_ids, reh_ctr))
                for dt in cloned.findall("./direction-type"):
                    for w in dt.findall("./words"):
                        w.set("color", "#1E40AF")
                    for dyn in dt.findall("./dynamics"):
                        dyn.set("color", "#1E40AF")
                    for wg in dt.findall("./wedge"):
                        wg.set("color", "#1E40AF")

            _insert_direction_at_onset(
                dm,
                cloned,
                staff=s_dir["staff"],
                target_onset=s_dir["onset"],
                anchors=d_bar["anchors"],
                fallback_div=d_bar["end_div"],
            )
            existing_dir_keys.add(d_key)
            dynamics_synced += 1
            bar_changed = True

        if bar_changed:
            updated_bar_indices.add(d_mi)

    # Balanced slur span back-propagation with free slur-number allocation (V097-07)
    src_spans, _ = _collect_part_slur_spans(src_part)
    dst_spans, _ = _collect_part_slur_spans(dst_part)
    existing_dst_slur_pairs = {
        (sp.start_note, sp.stop_note)
        for sp in dst_spans
        if sp.start_note is not None and sp.stop_note is not None
    }
    for sp in src_spans:
        if sp.start_note is None or sp.stop_note is None:
            continue
        if sp.start_note not in src_to_dst_note or sp.stop_note not in src_to_dst_note:
            continue
        d_s_mi, d_s_note = src_to_dst_note[sp.start_note]
        d_e_mi, d_e_note = src_to_dst_note[sp.stop_note]
        if d_e_mi < d_s_mi or (d_s_note, d_e_note) in existing_dst_slur_pairs:
            continue
        free_num = _pick_free_slur_number(dst_part, d_s_mi, d_e_mi)
        for tgt_note, src_sl_el, sl_type in (
            (d_s_note, sp.start_el, "start"),
            (d_e_note, sp.stop_el, "stop"),
        ):
            notat = next((nt for nt in tgt_note.findall("./notations") if not _is_reh_container(nt)), None)
            if notat is None:
                notat = etree.Element("notations")
                _insert_ordered(tgt_note, notat, _NOTE_CHILD_ORDER)
            sl_new = copy.deepcopy(src_sl_el) if src_sl_el is not None else etree.Element("slur", type=sl_type)
            _strip_ids_recursive(sl_new)
            sl_new.set("type", sl_type)
            sl_new.set("number", free_num)
            if tag_rehearsal_layer:
                sl_new.set("id", _next_reh_id(used_ids, reh_ctr))
                sl_new.set("color", "#1E40AF")
            _insert_ordered(notat, sl_new, _NOTATIONS_ORDER)
        existing_dst_slur_pairs.add((d_s_note, d_e_note))
        bowings_synced += 2
        updated_bar_indices.add(d_s_mi)
        updated_bar_indices.add(d_e_mi)

    measures_updated = len(updated_bar_indices)

    # Update gm:rehearsal-layer-count metadata when rehearsal marks were added (V097-02)
    if tag_rehearsal_layer and (bowings_synced > 0 or dynamics_synced > 0):
        reh_count = sum(1 for el in score_root.iter() if isinstance(el.tag, str) and _is_reh_container(el))
        _set_misc_field(score_root, "gm:rehearsal-layer-count", str(reh_count))

    _sanitize_musicxml40_xsd_quirks(dst_part)
    out_bytes = serialize_musicxml(score_root, sanitize_xsd=False)
    report = {
        "target_part_id": resolved_pid,
        "target_part_name": resolved_pname,
        "sync_scope": scope,
        "measures_matched": len(pairs),
        "measures_updated": measures_updated,
        "bowings_synced": bowings_synced,
        "dynamics_synced": dynamics_synced,
        "pitches_synced": pitches_synced,
        "skipped_bars": skipped_bars,
        "summary_zh": (
            f"分谱修订已反向回写至总谱「{resolved_pname}」：更新 {measures_updated}/{len(pairs)} 小节 · "
            f"同步弓法/奏法 {bowings_synced} 处 · 力度/指令 {dynamics_synced} 处"
            + (f" · 音高修订 {pitches_synced} 处" if include_pitches else "")
            + "。"
        ),
        "summary_en": (
            f"Back-propagated part edits into Full Score '{resolved_pname}': updated {measures_updated}/{len(pairs)} bars, "
            f"{bowings_synced} bowings/articulations, {dynamics_synced} dynamics/directives"
            + (f", {pitches_synced} pitches" if include_pitches else "")
            + "."
        ),
    }
    return out_bytes, report


# =============================================================================
# 3. Full-Concert Multi-Movement Program Timing & Stage Changeover Matrix PDF
# =============================================================================

def _format_hhmmss(seconds: float) -> str:
    sec_int = max(0, int(round(seconds)))
    hrs, rem = divmod(sec_int, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def build_concert_program_plan(
    works: list[tuple[str, bytes]],
    *,
    program_title: str = "Subscription Concert Program",
    intermission_after_index: int = 1,
    intermission_minutes: int = 20,
    roster_preset: str = "classical_12_10_8_8_6",
) -> dict:
    """Aggregate multiple works into a concert program timeline & stage-hand changeover matrix."""
    if not works:
        raise ValueError("Provide at least one MusicXML work for the concert program.")
    inter_min = max(0, min(60, int(intermission_minutes)))
    inter_idx = int(intermission_after_index)

    work_entries: list[dict] = []
    changeovers: list[dict] = []
    cum_sec = 0.0
    half1_sec = 0.0
    half2_sec = 0.0
    inter_inserted = False
    peak_players = 0
    peak_chairs = 0
    peak_stands = 0

    prev_counts: dict[str, int] | None = None
    prev_chairs = 0
    prev_stands = 0
    prev_title = ""

    # Use authoritative DESK_ROSTER_PRESETS["string_desks"] schema (V097-01)
    preset_cfg = DESK_ROSTER_PRESETS.get(roster_preset) or DESK_ROSTER_PRESETS["classical_12_10_8_8_6"]
    str_desks = preset_cfg.get("string_desks") or {}
    is_chamber = preset_cfg.get("code") == "chamber_single"

    for idx, (fname, raw_bytes) in enumerate(works):
        rm = analyze_conductor_roadmap(raw_bytes)
        inst = analyze_orchestral_instrumentation(raw_bytes, roster_preset=roster_preset)
        w_title = rm.get("work_title") or fname
        dur_sec = float(rm.get("estimated_duration_sec") or 0.0)

        inst_counts: dict[str, int] = {}
        players = 0
        chairs = 0
        stands = 0
        seen_str_sections: set[str] = set()
        for row in inst.get("parts") or []:
            pname = str(row.get("part_name") or "Other")
            cls = classify_orchestral_instrument(pname)
            slot = str(cls.get("daniels_slot") or "other")
            spec = _lookup_range_spec(pname)
            canon = spec[0] if spec is not None else pname
            if slot in _DANIELS_TO_DESK_KEY:
                sec_key = {"vln1": "Violin I", "vln2": "Violin II", "vla": "Viola", "vc": "Cello", "cb": "Contrabass"}[slot]
                if sec_key in seen_str_sections:
                    continue
                seen_str_sections.add(sec_key)
                desks = int(str_desks.get(_DANIELS_TO_DESK_KEY[slot], 1))
                p_cnt = desks if is_chamber else (desks * 2)
                s_cnt = desks
                c_cnt = p_cnt
                inst_counts[sec_key] = inst_counts.get(sec_key, 0) + p_cnt
            else:
                p_cnt = 1
                s_cnt = 1
                c_cnt = 0 if slot in ("timp", "perc") else 1
                inst_counts[canon] = inst_counts.get(canon, 0) + p_cnt
            players += p_cnt
            chairs += c_cnt
            stands += s_cnt

        peak_players = max(peak_players, players)
        peak_chairs = max(peak_chairs, chairs)
        peak_stands = max(peak_stands, stands)

        if idx > 0 and inter_min > 0 and idx == inter_idx:
            cum_sec += inter_min * 60.0
            inter_inserted = True

        start_lbl = _format_hhmmss(cum_sec)
        cum_sec += dur_sec
        end_lbl = _format_hhmmss(cum_sec)

        if not inter_inserted:
            half1_sec += dur_sec
        else:
            half2_sec += dur_sec

        work_entries.append(
            {
                "order": idx + 1,
                "filename": fname,
                "work_title": w_title,
                "composer": rm.get("composer") or "",
                "total_bars": rm.get("total_bars", 0),
                "duration_sec": round(dur_sec, 1),
                "duration_label": _format_mmss(dur_sec),
                "program_start": start_lbl,
                "program_end": end_lbl,
                "half": 2 if inter_inserted else 1,
                "daniels_shorthand": inst.get("daniels_shorthand") or "",
                "players": players,
                "chairs": chairs,
                "stands": stands,
                "instrument_counts": inst_counts,
            }
        )

        if prev_counts is not None:
            added: list[str] = []
            removed: list[str] = []
            for k in sorted(set(prev_counts) | set(inst_counts)):
                delta = inst_counts.get(k, 0) - prev_counts.get(k, 0)
                if delta > 0:
                    added.append(f"+{delta} {k}")
                elif delta < 0:
                    removed.append(f"{delta} {k}")
            changeovers.append(
                {
                    "from_work": prev_title,
                    "to_work": w_title,
                    "is_intermission": (inter_min > 0 and idx == inter_idx),
                    "chair_delta": chairs - prev_chairs,
                    "stand_delta": stands - prev_stands,
                    "added": added,
                    "removed": removed,
                }
            )

        prev_counts = inst_counts
        prev_chairs = chairs
        prev_stands = stands
        prev_title = w_title

    music_sec = half1_sec + half2_sec
    return {
        "program_title": _xml_safe_text(program_title.strip() or "Subscription Concert Program"),
        "work_count": len(work_entries),
        "intermission_minutes": inter_min if inter_inserted else 0,
        "half1_duration_label": _format_hhmmss(half1_sec),
        "half2_duration_label": _format_hhmmss(half2_sec),
        "music_duration_sec": round(music_sec, 1),
        "music_duration_label": _format_hhmmss(music_sec),
        "total_concert_sec": round(cum_sec, 1),
        "total_concert_label": _format_hhmmss(cum_sec),
        "peak_players": peak_players,
        "peak_chairs": peak_chairs,
        "peak_stands": peak_stands,
        "works": work_entries,
        "changeovers": changeovers,
        "summary_zh": (
            f"音乐会总节目单与换场方案（{len(work_entries)} 部作品）：纯音乐时长 {_format_hhmmss(music_sec)} · "
            f"含中场总时长 {_format_hhmmss(cum_sec)} · 舞台峰值 {peak_players} 人 / {peak_chairs} 椅 / {peak_stands} 谱架 · "
            f"{len(changeovers)} 次舞台换场清单。"
        ),
        "summary_en": (
            f"Concert program & changeover plan ({len(work_entries)} works): music {_format_hhmmss(music_sec)}, "
            f"total incl. intermission {_format_hhmmss(cum_sec)}, peak stage {peak_players} players / {peak_chairs} chairs / {peak_stands} stands, "
            f"{len(changeovers)} stage changeovers."
        ),
    }


def build_concert_program_pdf(plan: dict) -> bytes:
    """Render an overflow-proof Urtext A4 Concert Program Timing & Stage Changeover Matrix PDF."""
    doc = fitz.open()
    try:
        w, h = 595.0, 842.0
        margin_x = 46.0
        col_w = w - 2 * margin_x
        safe_bottom = 790.0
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
            box_h = min(_estimate_wrapped_box_height(text, fontname=fn, fontsize=fontsize, max_width=col_w), safe_bottom - 72.0)
            _ensure_space(box_h + gap)
            rect = fitz.Rect(margin_x, y, margin_x + col_w, y + box_h)
            _insert_fitted_textbox(page, rect, text, fontname=fn, start_size=fontsize, min_size=min_size, color=color)
            y += box_h + gap

        page.insert_text(
            (margin_x, y),
            "GRACEFUL MELODY  |  CONCERT PROGRAM TIMING & STAGE CHANGEOVER MATRIX",
            fontsize=9.5,
            fontname="helv",
            color=(0.62, 0.16, 0.23),
        )
        y += 14.0
        _draw_wrapped(_xml_safe_text(str(plan.get("program_title") or "Concert Program")), fontsize=16.0, min_size=10.0, color=(0.11, 0.10, 0.09), gap=5.0)

        meta = (
            f"Works: {plan.get('work_count', 0)}  |  Music: {plan.get('music_duration_label', '00:00')}  |  "
            f"Total (incl. Intermission): {plan.get('total_concert_label', '00:00')}  |  "
            f"Peak Stage: {plan.get('peak_players', 0)} players / {plan.get('peak_chairs', 0)} chairs / {plan.get('peak_stands', 0)} stands"
        )
        _ensure_space(26.0)
        page.insert_text((margin_x, y), _fit_text_to_width(meta, fontname="helv", fontsize=9.2, max_width=col_w), fontsize=9.2, fontname="helv", color=(0.30, 0.28, 0.25))
        y += 12.0
        page.draw_line((margin_x, y), (margin_x + col_w, y), color=(0.82, 0.78, 0.72), width=0.8)
        y += 18.0

        _ensure_space(34.0)
        page.insert_text((margin_x, y), "1. CONCERT RUNNING ORDER & ORCHESTRATION", fontsize=11.0, fontname="helv", color=(0.62, 0.16, 0.23))
        y += 16.0

        prev_half = 1
        for wk in plan.get("works") or []:
            if wk.get("half") == 2 and prev_half == 1 and plan.get("intermission_minutes", 0) > 0:
                _draw_wrapped(
                    f"--- INTERMISSION ({plan['intermission_minutes']} min) ---",
                    fontsize=9.2,
                    min_size=7.5,
                    color=(0.62, 0.16, 0.23),
                    gap=5.0,
                )
            prev_half = wk.get("half", 1)
            comp = f" ({wk['composer']})" if wk.get("composer") else ""
            row = (
                f"{wk['order']}. {wk['work_title']}{comp}  |  {wk['duration_label']} "
                f"[{wk['program_start']} - {wk['program_end']}]  |  {wk['daniels_shorthand']}  "
                f"({wk['players']}p / {wk['chairs']}c / {wk['stands']}s)"
            )
            _draw_wrapped(_xml_safe_text(row), fontsize=8.8, min_size=7.0, color=(0.14, 0.13, 0.12), gap=4.0)

        _ensure_space(38.0)
        y += 8.0
        page.insert_text((margin_x, y), "2. STAGE-HAND CHANGEOVER MATRIX", fontsize=11.0, fontname="helv", color=(0.62, 0.16, 0.23))
        y += 16.0
        chgs = plan.get("changeovers") or []
        if not chgs:
            _ensure_space(18.0)
            page.insert_text((margin_x, y), "Single-work program — no between-work stage reset required.", fontsize=9.0, fontname="helv", color=(0.15, 0.45, 0.28))
            y += 18.0
        else:
            for ch in chgs:
                tag = " [INTERMISSION RESET]" if ch.get("is_intermission") else " [QUICK CHANGE]"
                cd = int(ch.get("chair_delta") or 0)
                sd = int(ch.get("stand_delta") or 0)
                add_s = ", ".join(ch.get("added") or []) or "none"
                rem_s = ", ".join(ch.get("removed") or []) or "none"
                txt = (
                    f"{ch['from_work']}  ->  {ch['to_work']}{tag}\n"
                    f"   Chairs: {cd:+d}  |  Stands: {sd:+d}  |  Add: {add_s}  |  Strike: {rem_s}"
                )
                _draw_wrapped(_xml_safe_text(txt), fontsize=8.6, min_size=7.0, color=(0.18, 0.16, 0.14), gap=5.0)

        return doc.tobytes(deflate=True)
    finally:
        doc.close()
