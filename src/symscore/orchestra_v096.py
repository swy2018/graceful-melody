"""v0.9.6 Berlin-Philharmonic Conductor Roadmap, String Bowing Integrity & Enharmonic Simplifier.

Implements three precision orchestral workflows (100% MusicXML 4.0 XSD-compliant):
  1. `analyze_conductor_roadmap` & `build_conductor_roadmap_pdf`:
     - Builds a podium-ready Structural & Wall-Clock Timing Blueprint (`MM:SS` at every
       rehearsal mark, tempo, meter, key change, fermata, Grand Pause & repeat section,
       honoring pickups, 1st/2nd volta endings, repeat passes & D.C./D.S./Fine/Coda jumps)
       + conductor hazard alerts (asymmetric meters, abrupt tempo shifts, long unmarked
       spans, fermatas/G.P.) + overflow-proof Urtext A4 PDF.
  2. `audit_string_bowings`:
     - Audits orchestral string sections (`Violin I/II`, `Viola`, `Cello`, `Contrabass`) per
       `(part, staff)` for:
         * P0 `pizz_bow_contradiction`: explicit `<up-bow>`/`<down-bow>` (including on
           `<chord/>` notes) while in `pizz.` state (text or `<sound pizzicato="yes"/>`)
         * P1 `bow_conflict`: opposite bow directions (`down-bow` vs `up-bow`) across string
           sections at the exact same measure & beat onset
         * P1 `dangling_pizz` / `dangling_mute`: unclosed `pizz.` or `con sord.` / mute left
           dangling through end of movement
         * P2 `missing_entrance_bow`: bowed entrance at a Rehearsal Mark or after `>= 4`
           rest bars lacking explicit `up-bow`/`down-bow`
     - Optional `auto_fix_dangling_arco=True` cleanly inserts missing `arco` (with `<staff>`
       on multi-staff divisi parts, and strictly before the chord head on chords).
  3. `simplify_orchestral_enharmonics`:
     - Chronological, sounding-MIDI-invariant respelling of extreme key signatures
       (`|fifths| >= 7` -> `±12` enharmonic equivalent; optional `6# -> 6b` with diatonic Cb)
       and gratuitous double-accidentals / non-diatonic white-key enharmonics, honoring
       multi-voice `<backup>`/`<forward>`, `<tie>` + `<notations><tied>`, non-traditional
       `<key-step>` keys, `<cue/>` notes under respelled keys, and same-bar accidental
       reconciliation.
"""

from __future__ import annotations

import re
from fractions import Fraction

import fitz
from lxml import etree

from symscore.ops import _get_part_name, serialize_musicxml
from symscore.orchestra_librarian import _insert_ordered
from symscore.orchestra_v092 import _pdf_font
from symscore.orchestra_v093 import (
    _TEMPO_WORD_BPM,
    _fit_text_to_width,
    _insert_fitted_textbox,
    _measure_actual_extent_q,
    _measure_beats_fraction,
    _metronome_quarter_bpm,
    _new_report_page,
    _xml_safe_text,
    classify_orchestral_instrument,
)
from symscore.orchestra_v095 import (
    _ALTER_TO_ACCIDENTAL,
    _NOTE_CHILD_ORDER,
    _STEP_TO_PC,
    _estimate_wrapped_box_height,
    _extract_work_title,
    _fifths_to_key_map,
    _note_alter_int,
    _parse_key_element,
    _parse_pos_fraction,
)
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml

_KEY_NAMES_MAJOR = {
    -7: "Cb maj / Ab min",
    -6: "Gb maj / Eb min",
    -5: "Db maj / Bb min",
    -4: "Ab maj / F min",
    -3: "Eb maj / C min",
    -2: "Bb maj / G min",
    -1: "F maj / D min",
    0: "C maj / A min",
    1: "G maj / E min",
    2: "D maj / B min",
    3: "A maj / F# min",
    4: "E maj / C# min",
    5: "B maj / G# min",
    6: "F# maj / D# min",
    7: "C# maj / A# min",
}

_PIZZ_RE = re.compile(r"(?<!\w)(?:pizz\.?|pizzicato)(?!\w)", re.IGNORECASE)
_ARCO_RE = re.compile(r"(?<!\w)(?:arco|coll['’]?\s*arco)(?!\w)", re.IGNORECASE)
_MUTE_OFF_RE = re.compile(
    r"(?:^\s*open\.?\s*$)|(?<!\w)(?:senza\s+sord(?:ino|ini)?\.?|ohne\s+d[äa]mpfer|sans\s+sourdine|via\s+sord\.?|"
    r"remove\s+mutes?|mutes?\s+off|without\s+mutes?|unmuted)(?!\w)",
    re.IGNORECASE,
)
_MUTE_ON_RE = re.compile(
    r"(?<!\w)(?:con\s+sord(?:ino|ini)?\.?|mit\s+d[äa]mpfer|avec\s+sourdine|"
    r"put\s+on\s+mutes?|mutes?\s+on|muted|mutes?)(?!\w)",
    re.IGNORECASE,
)
_GP_WORDS_RE = re.compile(r"(?<!\w)(?:g\.?\s*p\.?|grand\s+pause|generalpause)(?!\w)", re.IGNORECASE)
_FINE_WORDS_RE = re.compile(r"^\s*fine\.?\s*$", re.IGNORECASE)
_DC_WORDS_RE = re.compile(r"(?<!\w)(?:d\.?\s*c\.?|da\s+capo)(?!\w)", re.IGNORECASE)
_DS_WORDS_RE = re.compile(r"(?<!\w)(?:d\.?\s*s\.?|dal\s+segno)(?!\w)", re.IGNORECASE)
_TOCODA_WORDS_RE = re.compile(r"(?<!\w)to\s+coda(?!\w)", re.IGNORECASE)

_SHARP_SPELLING = (
    ("C", 0), ("C", 1), ("D", 0), ("D", 1), ("E", 0), ("F", 0),
    ("F", 1), ("G", 0), ("G", 1), ("A", 0), ("A", 1), ("B", 0),
)
_FLAT_SPELLING = (
    ("C", 0), ("D", -1), ("D", 0), ("E", -1), ("E", 0), ("F", 0),
    ("G", -1), ("G", 0), ("A", -1), ("A", 0), ("B", -1), ("B", 0),
)


def _format_mmss(seconds: float) -> str:
    sec_int = max(0, int(round(seconds)))
    return f"{sec_int // 60:02d}:{sec_int % 60:02d}"


def _parse_signed_fraction(raw: str | None) -> Fraction | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    try:
        return Fraction(s)
    except (ValueError, ZeroDivisionError):
        return None


def _read_meter_label(measure: etree._Element) -> tuple[str | None, bool]:
    """Return `(meter_label, is_asymmetric)` if measure declares a `<time>` signature."""
    t_el = measure.find("./attributes/time")
    if t_el is None:
        return None, False
    if t_el.find("senza-misura") is not None:
        return "Senza misura", True
    beats_els = [((b.text or "").strip()) for b in t_el.findall("beats") if (b.text or "").strip()]
    types_els = [((b.text or "").strip()) for b in t_el.findall("beat-type") if (b.text or "").strip()]
    if not beats_els or not types_els:
        return None, False
    if len(beats_els) == 1 and len(types_els) == 1:
        b_txt, t_txt = beats_els[0], types_els[0]
        label = f"{b_txt}/{t_txt}"
        asym = ("+" in b_txt) or (b_txt.isdigit() and int(b_txt) in (5, 7, 10, 11, 13, 14, 15))
        return label, asym
    segs = [f"{b}/{t}" for b, t in zip(beats_els, types_els)]
    return "+".join(segs), True


def _extract_tempo_across_parts(row_ms: list[etree._Element]) -> tuple[float | None, str]:
    """Prefer explicit numeric `<sound tempo>` / `<metronome>` across all parts before tempo words (V096-08)."""
    label_words = ""
    for rm in row_ms:
        for w in rm.findall("./direction/direction-type/words"):
            txt = _xml_safe_text((w.text or "").strip())
            if not txt:
                continue
            low = txt.lower()
            for pat, _bpm in _TEMPO_WORD_BPM:
                if re.search(pat, low):
                    label_words = txt
                    break
            if label_words:
                break
        if label_words:
            break

    found_bpm: float | None = None
    # Pass 1: explicit <sound tempo="..."> in any part
    for rm in row_ms:
        for s in rm.findall(".//sound[@tempo]"):
            try:
                val = float((s.get("tempo") or "").strip())
                if 15.0 <= val <= 360.0:
                    found_bpm = val
                    break
            except ValueError:
                pass
        if found_bpm is not None:
            break
    # Pass 2: explicit <metronome> in any part
    if found_bpm is None:
        for rm in row_ms:
            mb = _metronome_quarter_bpm(rm)
            if mb is not None:
                found_bpm = mb
                break
    # Pass 3: tempo word fallback only if no explicit numeric tempo exists anywhere at this bar
    if found_bpm is None and label_words:
        low = label_words.lower()
        for pat, bpm_val in _TEMPO_WORD_BPM:
            if re.search(pat, low):
                found_bpm = bpm_val
                break

    if found_bpm is not None:
        lbl = f"{label_words} (q={found_bpm:.0f})" if label_words else f"q={found_bpm:.0f}"
        return found_bpm, lbl
    return None, label_words


def _fifths_label(fifths: int) -> str:
    if fifths in _KEY_NAMES_MAJOR:
        return _KEY_NAMES_MAJOR[fifths]
    return f"{fifths}#" if fifths > 0 else f"{-fifths}b"


def _parse_ending_numbers(raw: str | None) -> set[int]:
    out: set[int] = set()
    for tok in re.findall(r"\d+", raw or ""):
        iv = int(tok)
        if iv >= 1:
            out.add(iv)
    return out


# =============================================================================
# 1. Conductor's Rehearsal & Wall-Clock Timing Blueprint (+ Podium PDF)
# =============================================================================

def analyze_conductor_roadmap(
    xml_bytes: bytes,
    *,
    long_unmarked_gap: int = 24,
) -> dict:
    """Compute a conductor's structural & wall-clock timing roadmap with podium hazard alerts."""
    gap_limit = max(8, min(128, int(long_unmarked_gap)))
    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("MusicXML contains no <part> elements.")

    title = _extract_work_title(root)
    composer = ""
    for cr in root.findall("./identification/creator"):
        if (cr.get("type") or "").strip().lower() == "composer" and (cr.text or "").strip():
            composer = _xml_safe_text(cr.text.strip())
            break

    part_measures = [p.findall("./measure") for p in parts]
    master_ms = part_measures[0]
    total_bars = len(master_ms)
    if total_bars == 0:
        raise ValueError("Score contains no measures.")

    cur_beats_q = Fraction(4, 1)
    cur_div = Fraction(1, 1)
    cur_bpm = 100.0
    cur_meter = "4/4"
    cur_fifths = 0
    initial_bpm = 100.0

    # Pass 1: Extract per-bar structural metadata & playback jump/repeat annotations
    bar_nums: list[str] = []
    bar_secs: list[float] = []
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
    last_rehearsal_bar_idx = 0

    raw_milestones: list[tuple[int, dict]] = []
    raw_rehearsals: list[tuple[int, dict]] = []
    raw_hazards: list[tuple[int, dict]] = []

    for idx, m0 in enumerate(master_ms):
        bar_1 = idx + 1
        m_num = (m0.get("number") or str(bar_1)).strip()
        bar_nums.append(m_num)
        row_ms = [pm[idx] for pm in part_measures if idx < len(pm)]

        b_q = _measure_beats_fraction(m0)
        if b_q is not None and b_q > 0:
            cur_beats_q = b_q
        actual_q, cur_div = _measure_actual_extent_q(m0, cur_div)
        is_pickup = actual_q > 0 and (
            m0.get("implicit") == "yes" or m_num == "0" or actual_q < cur_beats_q
        )
        eff_q = actual_q if is_pickup else cur_beats_q

        # Meter change
        new_meter, is_asym = _read_meter_label(m0)
        meter_changed = False
        if new_meter is not None:
            if idx > 0 and new_meter != cur_meter:
                meter_changed = True
            cur_meter = new_meter
            if is_asym:
                raw_hazards.append(
                    (
                        idx,
                        {
                            "type": "asymmetric_meter",
                            "severity": "P1",
                            "measure": bar_1,
                            "measure_number": m_num,
                            "time": "00:00",
                            "detail": f"Asymmetric/mixed meter {cur_meter} at m.{m_num}",
                        },
                    )
                )

        # Key signature change
        key_changed = False
        k_el = m0.find("./attributes/key/fifths")
        if k_el is not None and (k_el.text or "").strip():
            try:
                nf = int(float(k_el.text.strip()))
                if idx > 0 and nf != cur_fifths:
                    key_changed = True
                cur_fifths = nf
            except ValueError:
                pass

        # Rehearsal mark (check all parts, master first)
        reh_text = ""
        for rm in row_ms:
            r_el = rm.find("./direction/direction-type/rehearsal")
            if r_el is not None and (r_el.text or "").strip():
                reh_text = _xml_safe_text(r_el.text.strip())
                break

        # Tempo change (numeric across all parts takes priority over words; lock initial_bpm at bar 0)
        found_bpm, tempo_lbl = _extract_tempo_across_parts(row_ms)
        tempo_changed = False
        if idx == 0:
            if found_bpm is not None:
                cur_bpm = found_bpm
            initial_bpm = cur_bpm
        elif found_bpm is not None:
            if abs(found_bpm - cur_bpm) >= 1.0:
                tempo_changed = True
                ratio = found_bpm / max(1.0, cur_bpm)
                if ratio >= 1.45 or ratio <= 0.68:
                    raw_hazards.append(
                        (
                            idx,
                            {
                                "type": "sudden_tempo_shift",
                                "severity": "P1",
                                "measure": bar_1,
                                "measure_number": m_num,
                                "time": "00:00",
                                "detail": f"Abrupt tempo shift {cur_bpm:.0f} -> {found_bpm:.0f} BPM ({tempo_lbl}) at m.{m_num}",
                            },
                        )
                    )
            cur_bpm = found_bpm

        # Fermata & Grand Pause detection
        has_fermata = any(rm.find(".//fermata") is not None for rm in row_ms)
        has_gp_word = any(
            _GP_WORDS_RE.search((w.text or ""))
            for rm in row_ms
            for w in rm.findall("./direction/direction-type/words")
        )
        all_rest = all(
            all(n.find("rest") is not None or n.find("cue") is not None for n in rm.findall("./note"))
            for rm in row_ms
        )
        is_gp = has_gp_word or (has_fermata and all_rest)
        if has_fermata or is_gp:
            raw_hazards.append(
                (
                    idx,
                    {
                        "type": "fermata_or_gp",
                        "severity": "P2",
                        "measure": bar_1,
                        "measure_number": m_num,
                        "time": "00:00",
                        "detail": ("Grand Pause (G.P.)" if is_gp else "Fermata") + f" at m.{m_num}",
                    },
                )
            )

        # Repeats, 1st/2nd Volta endings, and D.C./D.S./Fine/Coda navigation
        rep_tags: list[str] = []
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

        if has_fwd:
            rep_tags.append("Repeat Start")
        if bwd_times >= 2:
            rep_tags.append("Repeat End")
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
        if dc_here:
            rep_tags.append("D.C.")
        if ds_target is not None:
            rep_tags.append("D.S.")
        if fine_here:
            rep_tags.append("Fine")
        if tocoda_target is not None:
            rep_tags.append("To Coda")

        # Check unmarked long rehearsal span
        if reh_text:
            span_len = idx - last_rehearsal_bar_idx
            if idx > 0 and span_len >= gap_limit:
                start_mnum = bar_nums[last_rehearsal_bar_idx]
                raw_hazards.append(
                    (
                        last_rehearsal_bar_idx,
                        {
                            "type": "unmarked_long_span",
                            "severity": "P2",
                            "measure": last_rehearsal_bar_idx + 1,
                            "measure_number": start_mnum,
                            "time": "00:00",
                            "detail": f"{span_len} bars without rehearsal mark (m.{start_mnum}..m.{m_num})",
                        },
                    )
                )
            last_rehearsal_bar_idx = idx
            raw_rehearsals.append(
                (
                    idx,
                    {
                        "mark": reh_text,
                        "measure": bar_1,
                        "measure_number": m_num,
                        "time": "00:00",
                        "time_sec": 0.0,
                        "bpm": round(cur_bpm, 1),
                        "meter": cur_meter,
                        "key": _fifths_label(cur_fifths),
                    },
                )
            )

        notes: list[str] = []
        if idx == 0:
            notes.append("Start" + (" (Pickup)" if is_pickup else ""))
        if reh_text:
            notes.append(f"[{reh_text}]")
        if tempo_changed or (idx == 0 and tempo_lbl):
            notes.append(tempo_lbl or f"q={cur_bpm:.0f}")
        if meter_changed:
            notes.append(f"Meter -> {cur_meter}")
        if key_changed:
            notes.append(f"Key -> {_fifths_label(cur_fifths)}")
        if is_gp:
            notes.append("G.P.")
        elif has_fermata:
            notes.append("Fermata")
        notes.extend(rep_tags)
        if idx == total_bars - 1 and idx > 0 and not notes:
            notes.append("Fine / End")

        if notes:
            raw_milestones.append(
                (
                    idx,
                    {
                        "measure": bar_1,
                        "measure_number": m_num,
                        "time": "00:00",
                        "time_sec": 0.0,
                        "rehearsal": reh_text,
                        "bpm": round(cur_bpm, 1),
                        "meter": cur_meter,
                        "key": _fifths_label(cur_fifths),
                        "notes": " | ".join(notes),
                    },
                )
            )

        bar_secs.append(float(eff_q) * (60.0 / cur_bpm))

    # Check trailing unmarked span at end of movement
    tail_span = total_bars - last_rehearsal_bar_idx
    if total_bars >= gap_limit and tail_span >= gap_limit:
        start_mnum = bar_nums[last_rehearsal_bar_idx]
        end_mnum = bar_nums[-1]
        raw_hazards.append(
            (
                last_rehearsal_bar_idx,
                {
                    "type": "unmarked_long_span",
                    "severity": "P2",
                    "measure": last_rehearsal_bar_idx + 1,
                    "measure_number": start_mnum,
                    "time": "00:00",
                    "detail": f"{tail_span} bars without rehearsal mark (m.{start_mnum}..m.{end_mnum})",
                },
            )
        )

    # Resolve default Coda destination: explicit <sound coda> first, else LAST visual <coda/> (R2-01)
    default_coda_idx = explicit_coda_idx if explicit_coda_idx is not None else (visual_coda_idxs[-1] if visual_coda_idxs else None)

    # Identify repeating volta spans (ending brackets closed by a backward repeat) for D.C./D.S. senza ripetizione (R2-02)
    bar_is_repeating_volta = [False] * total_bars
    span_start = 0
    while span_start < total_bars:
        if bar_endings[span_start] is None:
            span_start += 1
            continue
        span_end = span_start
        while (
            span_end + 1 < total_bars
            and not bar_ending_stops[span_end]
            and bar_endings[span_end + 1] == bar_endings[span_start]
        ):
            span_end += 1
        if any(bar_rep_bwd_times[k] >= 2 for k in range(span_start, span_end + 1)):
            for k in range(span_start, span_end + 1):
                bar_is_repeating_volta[k] = True
        span_start = span_end + 1

    # Pass 2: Exact bounded playback simulation (repeats, multi-volta, D.C./D.S./Fine/Coda)
    cum_sec = 0.0
    first_visit_sec: dict[int, float] = {}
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

        if i not in first_visit_sec:
            first_visit_sec[i] = cum_sec
        cum_sec += bar_secs[i]

        if dc_ds_taken and bar_has_fine[i]:
            break
        if dc_ds_taken and not coda_taken and bar_tocoda[i] is not None:
            tc_key = bar_tocoda[i] or ""
            coda_idx = coda_map.get(tc_key, default_coda_idx)
            if coda_idx is not None and coda_idx > i:
                coda_taken = True
                i = coda_idx
                continue

        if not dc_ds_taken and bar_rep_bwd_times[i] >= 2:
            taken = rep_taken.get(i, 0)
            needed_jumps = max(len(endings), bar_rep_bwd_times[i] - 1) if endings is not None else (bar_rep_bwd_times[i] - 1)
            if taken < needed_jumps:
                rep_taken[i] = taken + 1
                cur_pass += 1
                i = rep_start
                continue
            rep_start = i + 1
            cur_pass = 1
        elif not dc_ds_taken and endings is not None and (bar_ending_stops[i] or i + 1 >= total_bars or bar_endings[i + 1] != endings):
            # Exiting the final/non-repeating volta bracket resets pass counter for subsequent sections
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
                ds_key = bar_dalsegno[i] or ""
                s_idx = segno_map.get(ds_key, default_segno_idx)
                if s_idx is not None:
                    dc_ds_taken = True
                    rep_start = s_idx
                    cur_pass = 1
                    i = s_idx
                    continue

        i += 1

    # Populate accurate post-repeat wall-clock timestamps on every output item
    def _bar_ts(b_idx: int) -> float:
        if b_idx in first_visit_sec:
            return first_visit_sec[b_idx]
        return sum(bar_secs[:b_idx])

    rehearsal_index: list[dict] = []
    for b_idx, item in raw_rehearsals:
        ts = _bar_ts(b_idx)
        item["time"] = _format_mmss(ts)
        item["time_sec"] = round(ts, 1)
        rehearsal_index.append(item)

    milestones: list[dict] = []
    for b_idx, item in raw_milestones:
        ts = _bar_ts(b_idx)
        item["time"] = _format_mmss(ts)
        item["time_sec"] = round(ts, 1)
        milestones.append(item)

    hazards: list[dict] = []
    for b_idx, item in raw_hazards:
        ts = _bar_ts(b_idx)
        item["time"] = _format_mmss(ts)
        hazards.append(item)

    est_dur_lbl = _format_mmss(cum_sec)
    return {
        "work_title": title,
        "composer": composer,
        "total_bars": total_bars,
        "initial_bpm": round(initial_bpm, 1),
        "estimated_duration_sec": round(cum_sec, 1),
        "estimated_duration_label": est_dur_lbl,
        "rehearsal_count": len(rehearsal_index),
        "rehearsal_index": rehearsal_index,
        "milestone_count": len(milestones),
        "milestones": milestones,
        "hazard_count": len(hazards),
        "hazards": hazards,
        "summary_zh": (
            f"指挥结构时序蓝图：{total_bars} 小节 · 预估总时长 {est_dur_lbl}（初速 {initial_bpm:.0f} BPM）· "
            f"{len(rehearsal_index)} 处排练号时间戳 · {len(milestones)} 处结构节点 · {len(hazards)} 处指挥要点提示。"
        ),
        "summary_en": (
            f"Conductor roadmap: {total_bars} bars, est. duration {est_dur_lbl} (@ {initial_bpm:.0f} BPM), "
            f"{len(rehearsal_index)} rehearsal timestamps, {len(milestones)} structural milestones, {len(hazards)} podium alerts."
        ),
    }


def build_conductor_roadmap_pdf(report: dict) -> bytes:
    """Render an overflow-proof Urtext A4 Conductor Structural & Wall-Clock Timing Blueprint PDF."""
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
            "GRACEFUL MELODY  |  CONDUCTOR STRUCTURAL & REHEARSAL TIMING BLUEPRINT",
            fontsize=9.5,
            fontname="helv",
            color=(0.62, 0.16, 0.23),
        )
        y += 14.0
        title = _xml_safe_text(str(report.get("work_title") or "Untitled Score"))
        _draw_wrapped(title, fontsize=16.0, min_size=10.0, color=(0.11, 0.10, 0.09), gap=5.0)

        meta = (
            f"Bars: {report.get('total_bars', 0)}  |  Est. Duration: {report.get('estimated_duration_label', '00:00')}  |  "
            f"Initial Tempo: {float(report.get('initial_bpm', 100.0)):.0f} BPM  |  "
            f"Rehearsals: {report.get('rehearsal_count', 0)}  |  Podium Alerts: {report.get('hazard_count', 0)}"
        )
        _ensure_space(26.0)
        page.insert_text((margin_x, y), _fit_text_to_width(meta, fontname="helv", fontsize=9.5, max_width=col_w), fontsize=9.5, fontname="helv", color=(0.30, 0.28, 0.25))
        y += 12.0
        page.draw_line((margin_x, y), (margin_x + col_w, y), color=(0.82, 0.78, 0.72), width=0.8)
        y += 18.0

        # Section 1: Milestones & Rehearsal Wall-Clock Table
        _ensure_space(34.0)
        page.insert_text((margin_x, y), "1. STRUCTURAL MILESTONES & CUMULATIVE TIMING", fontsize=11.0, fontname="helv", color=(0.62, 0.16, 0.23))
        y += 16.0

        for ms in (report.get("milestones") or [])[:120]:
            mark = f"[{ms['rehearsal']}] " if ms.get("rehearsal") else ""
            row_txt = (
                f"m.{ms['measure_number']}  ({ms['time']})  {mark}"
                f"{ms['meter']}  |  {ms['key']}  |  {float(ms.get('bpm', 100)):.0f} BPM  --  {ms.get('notes', '')}"
            )
            _draw_wrapped(_xml_safe_text(row_txt), fontsize=8.8, min_size=7.0, color=(0.14, 0.13, 0.12), gap=3.0)

        # Section 2: Conductor Podium Hazard Alerts
        hazards = report.get("hazards") or []
        _ensure_space(38.0)
        y += 8.0
        page.insert_text((margin_x, y), "2. PODIUM ALERTS (METERS, TEMPO SHIFTS, FERMATAS & UNMARKED SPANS)", fontsize=11.0, fontname="helv", color=(0.62, 0.16, 0.23))
        y += 16.0
        if not hazards:
            _ensure_space(18.0)
            page.insert_text((margin_x, y), "No structural podium hazards detected.", fontsize=9.2, fontname="helv", color=(0.15, 0.45, 0.28))
            y += 18.0
        else:
            for hz in hazards[:60]:
                sev = str(hz.get("severity") or "P2")
                col = (0.72, 0.14, 0.18) if sev == "P1" else (0.48, 0.30, 0.06)
                htxt = f"[{sev}] m.{hz.get('measure_number', hz.get('measure'))} ({hz.get('time', '00:00')}): {hz.get('detail', '')}"
                _draw_wrapped(_xml_safe_text(htxt), fontsize=8.8, min_size=7.0, color=col, gap=3.0)

        return doc.tobytes(deflate=True)
    finally:
        doc.close()


# =============================================================================
# 2. String Bowing Conflict & Dangling pizz./con sord. Auditor
# =============================================================================

def _note_bow_direction(note_el: etree._Element) -> str | None:
    for nt in note_el.findall("./notations"):
        for tech in nt.findall("./technical"):
            if tech.find("down-bow") is not None:
                return "down-bow"
            if tech.find("up-bow") is not None:
                return "up-bow"
    return None


def audit_string_bowings(
    xml_bytes: bytes,
    *,
    auto_fix_dangling_arco: bool = False,
    entrance_rest_threshold: int = 4,
) -> tuple[bytes, dict]:
    """Audit string sections per `(part, staff)` for pizz/bow contradictions, conflicts, dangling mutes & bare entrances."""
    rest_thresh = max(2, min(32, int(entrance_rest_threshold)))
    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("MusicXML contains no <part> elements.")

    string_parts: list[tuple[str, str, etree._Element]] = []
    for idx, p in enumerate(parts):
        pid = p.get("id") or f"P{idx + 1}"
        pname = _get_part_name(root, pid) or pid
        if classify_orchestral_instrument(pname).get("family") == "strings":
            string_parts.append((pid, pname, p))

    # Collect global rehearsal mark bars (1-based) from any part
    rehearsal_bars: set[int] = set()
    for p in parts:
        for mi, m in enumerate(p.findall("./measure")):
            if m.find("./direction/direction-type/rehearsal") is not None:
                rehearsal_bars.add(mi + 1)

    issues: list[dict] = []
    # Cross-section bowing grid: (bar_1, onset_q, dur_q) -> dict[(part_id, staff_key)] -> (display_name, bow_dir)
    bow_grid: dict[tuple[int, Fraction, Fraction], dict[tuple[str, str], tuple[str, str]]] = {}
    bar_mnum_map: dict[int, str] = {}
    arco_inserted = 0

    for pid, pname, part in string_parts:
        measures = part.findall("./measure")
        max_staves = 1
        for st_el in part.findall(".//attributes/staves"):
            st_t = (st_el.text or "").strip()
            if st_t.isdigit():
                max_staves = max(max_staves, int(st_t))
        for st_el in part.findall(".//note/staff"):
            st_t = (st_el.text or "").strip()
            if st_t.isdigit():
                max_staves = max(max_staves, int(st_t))

        all_staves = [str(s) for s in range(1, max_staves + 1)]
        is_pizz: dict[str, bool] = {sk: False for sk in all_staves}
        pizz_start_bar: dict[str, int] = {sk: 0 for sk in all_staves}
        pizz_start_mnum: dict[str, str] = {sk: "1" for sk in all_staves}
        is_muted: dict[str, bool] = {sk: False for sk in all_staves}
        mute_start_bar: dict[str, int] = {sk: 0 for sk in all_staves}
        mute_start_mnum: dict[str, str] = {sk: "1" for sk in all_staves}
        consec_rest_bars: dict[str, int] = {sk: 0 for sk in all_staves}
        div = Fraction(1)

        def _ensure_staff(sk: str) -> None:
            if sk not in is_pizz:
                all_staves.append(sk)
                is_pizz[sk] = False
                pizz_start_bar[sk] = 0
                pizz_start_mnum[sk] = "1"
                is_muted[sk] = False
                mute_start_bar[sk] = 0
                mute_start_mnum[sk] = "1"
                consec_rest_bars[sk] = 0

        for mi, m in enumerate(measures):
            bar_1 = mi + 1
            m_num = (m.get("number") or str(bar_1)).strip()
            bar_mnum_map.setdefault(bar_1, m_num)

            # Walk measure children in chronological timeline order, keeping inline dur_q & chord heads
            cur_t = Fraction(0)
            last_onset = Fraction(0)
            last_head_el: etree._Element | None = None
            last_head_dur = Fraction(0)
            # (onset, ci, kind, el, dur_q, head_el)
            ev_list: list[tuple[Fraction, int, str, etree._Element, Fraction, etree._Element | None]] = []
            chord_bow_heads: set[int] = set()

            for ci, ch in enumerate(list(m)):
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
                    last_head_el = None
                elif ch.tag == "forward":
                    dv = _parse_pos_fraction(ch.findtext("duration"))
                    if dv is not None:
                        cur_t += dv / div
                    last_head_el = None
                elif ch.tag == "direction":
                    off_frac = _parse_signed_fraction(ch.findtext("offset"))
                    dir_onset = max(Fraction(0), cur_t + (off_frac / div if off_frac is not None else Fraction(0)))
                    ev_list.append((dir_onset, ci, "direction", ch, Fraction(0), None))
                elif ch.tag == "sound":
                    ev_list.append((cur_t, ci, "sound", ch, Fraction(0), None))
                elif ch.tag == "note":
                    is_grace = ch.find("grace") is not None
                    is_chord = ch.find("chord") is not None
                    dv = _parse_pos_fraction(ch.findtext("duration"))
                    dur_q = (dv / div) if (not is_grace and dv is not None) else Fraction(0)
                    if is_grace:
                        onset = cur_t
                        head_ref = ch
                    elif is_chord:
                        onset = last_onset
                        head_ref = last_head_el if last_head_el is not None else ch
                        if dur_q == 0:
                            dur_q = last_head_dur
                    else:
                        onset = cur_t
                        last_onset = onset
                        last_head_el = ch
                        last_head_dur = dur_q
                        head_ref = ch
                        cur_t += dur_q
                    if ch.find("rest") is None and ch.find("cue") is None and _note_bow_direction(ch) is not None:
                        chord_bow_heads.add(id(head_ref))
                    ev_list.append((onset, ci, "note", ch, dur_q, head_ref))

            kind_p = {"sound": 0, "direction": 1, "note": 2}
            ev_list.sort(key=lambda x: (x[0], kind_p[x[2]], x[1]))

            bar_has_playable: dict[str, bool] = {sk: False for sk in all_staves}
            first_playable_checked: dict[str, bool] = {sk: False for sk in all_staves}

            for onset, _ci, kind, el, dur_q, head_el in ev_list:
                if kind == "sound":
                    pizz_attr = (el.get("pizzicato") or "").strip().lower()
                    if pizz_attr == "yes":
                        for sk in all_staves:
                            is_pizz[sk] = True
                            pizz_start_bar[sk] = bar_1
                            pizz_start_mnum[sk] = m_num
                    elif pizz_attr == "no":
                        for sk in all_staves:
                            is_pizz[sk] = False
                elif kind == "direction":
                    dir_sk = (el.findtext("staff") or "").strip()
                    if dir_sk:
                        _ensure_staff(dir_sk)
                        target_staves = [dir_sk]
                    else:
                        target_staves = list(all_staves)

                    snd_el = el.find("./sound")
                    if snd_el is not None:
                        pizz_attr = (snd_el.get("pizzicato") or "").strip().lower()
                        if pizz_attr == "yes":
                            for sk in target_staves:
                                is_pizz[sk] = True
                                pizz_start_bar[sk] = bar_1
                                pizz_start_mnum[sk] = m_num
                        elif pizz_attr == "no":
                            for sk in target_staves:
                                is_pizz[sk] = False

                    for w in el.findall("./direction-type/words"):
                        txt = (w.text or "").strip()
                        if not txt:
                            continue
                        if _ARCO_RE.search(txt):
                            for sk in target_staves:
                                is_pizz[sk] = False
                        elif _PIZZ_RE.search(txt):
                            for sk in target_staves:
                                is_pizz[sk] = True
                                pizz_start_bar[sk] = bar_1
                                pizz_start_mnum[sk] = m_num
                        if _MUTE_OFF_RE.search(txt):
                            for sk in target_staves:
                                is_muted[sk] = False
                        elif _MUTE_ON_RE.search(txt):
                            for sk in target_staves:
                                is_muted[sk] = True
                                mute_start_bar[sk] = bar_1
                                mute_start_mnum[sk] = m_num
                else:
                    if el.find("rest") is not None or el.find("cue") is not None:
                        continue
                    sk = (el.findtext("staff") or "1").strip()
                    _ensure_staff(sk)
                    bar_has_playable.setdefault(sk, False)
                    first_playable_checked.setdefault(sk, False)

                    is_grace = el.find("grace") is not None
                    is_chord = el.find("chord") is not None
                    bow = _note_bow_direction(el)
                    disp_name = pname if max_staves == 1 else f"{pname} (Staff {sk})"

                    if not is_grace:
                        bar_has_playable[sk] = True

                    if bow is not None:
                        if is_pizz[sk]:
                            issues.append(
                                {
                                    "type": "pizz_bow_contradiction",
                                    "severity": "P0",
                                    "part_id": pid,
                                    "part_name": disp_name,
                                    "measure": bar_1,
                                    "measure_number": m_num,
                                    "detail": f"{disp_name} has <{bow}> at m.{m_num} while still in pizz. (from m.{pizz_start_mnum[sk]}) without 'arco'",
                                }
                            )
                            insert_anchor = head_el if (is_chord and head_el is not None and head_el.getparent() is m) else el
                            if auto_fix_dangling_arco and insert_anchor.getparent() is m:
                                d_arco = etree.Element("direction", placement="above")
                                dt = etree.SubElement(d_arco, "direction-type")
                                w_el = etree.SubElement(dt, "words")
                                w_el.text = "arco"
                                if max_staves > 1:
                                    st_tag = etree.SubElement(d_arco, "staff")
                                    st_tag.text = sk
                                m.insert(list(m).index(insert_anchor), d_arco)
                                arco_inserted += 1
                            is_pizz[sk] = False
                        if not is_grace:
                            bow_grid.setdefault((bar_1, onset, dur_q), {}).setdefault((pid, sk), (disp_name, bow))
                    elif not is_grace and not is_chord and not first_playable_checked[sk] and not is_pizz[sk]:
                        if id(el) not in chord_bow_heads:
                            if consec_rest_bars[sk] >= rest_thresh or (bar_1 in rehearsal_bars and bar_1 > 1):
                                reason = f"after {consec_rest_bars[sk]} rest bars" if consec_rest_bars[sk] >= rest_thresh else "at Rehearsal Mark"
                                issues.append(
                                    {
                                        "type": "missing_entrance_bow",
                                        "severity": "P2",
                                        "part_id": pid,
                                        "part_name": disp_name,
                                        "measure": bar_1,
                                        "measure_number": m_num,
                                        "detail": f"{disp_name} enters {reason} at m.{m_num} without explicit up/down-bow",
                                    }
                                )

                    if not is_grace and not is_chord:
                        first_playable_checked[sk] = True

            for sk in all_staves:
                if bar_has_playable.get(sk, False):
                    consec_rest_bars[sk] = 0
                else:
                    consec_rest_bars[sk] += 1

        for sk in all_staves:
            disp_name = pname if max_staves == 1 else f"{pname} (Staff {sk})"
            if is_pizz[sk] and len(measures) - pizz_start_bar[sk] >= 8:
                issues.append(
                    {
                        "type": "dangling_pizz",
                        "severity": "P1",
                        "part_id": pid,
                        "part_name": disp_name,
                        "measure": pizz_start_bar[sk],
                        "measure_number": pizz_start_mnum[sk],
                        "detail": f"{disp_name} remains in pizz. from m.{pizz_start_mnum[sk]} through end of movement without 'arco'",
                    }
                )
            if is_muted[sk] and len(measures) - mute_start_bar[sk] >= 8:
                issues.append(
                    {
                        "type": "dangling_mute",
                        "severity": "P1",
                        "part_id": pid,
                        "part_name": disp_name,
                        "measure": mute_start_bar[sk],
                        "measure_number": mute_start_mnum[sk],
                        "detail": f"{disp_name} remains con sord. from m.{mute_start_mnum[sk]} through end of movement without 'senza sord.'",
                    }
                )

    # Check cross-section bowing conflicts at identical `(bar_1, onset_q, dur_q)`
    for (bar_1, onset_q, _dur_q), slot_map in sorted(bow_grid.items()):
        entries = [(pid, disp, b) for (pid, _sk), (disp, b) in slot_map.items()]
        dirs_here = {b for _, _, b in entries}
        if len(dirs_here) > 1:
            downs = [disp for _, disp, b in entries if b == "down-bow"]
            ups = [disp for _, disp, b in entries if b == "up-bow"]
            m_num_lbl = bar_mnum_map.get(bar_1, str(bar_1))
            issues.append(
                {
                    "type": "bow_conflict",
                    "severity": "P1",
                    "part_id": entries[0][0],
                    "part_name": ", ".join(downs + ups),
                    "measure": bar_1,
                    "measure_number": m_num_lbl,
                    "detail": f"Conflicting bowings at m.{m_num_lbl} beat {float(onset_q) + 1:.2g}: down-bow ({', '.join(downs)}) vs up-bow ({', '.join(ups)})",
                }
            )

    p0_cnt = sum(1 for i in issues if i["severity"] == "P0")
    p1_cnt = sum(1 for i in issues if i["severity"] == "P1")
    p2_cnt = sum(1 for i in issues if i["severity"] == "P2")
    out_bytes = serialize_musicxml(root)
    report = {
        "string_parts_audited": len(string_parts),
        "p0_contradictions": p0_cnt,
        "p1_conflicts_and_dangling": p1_cnt,
        "p2_missing_entrances": p2_cnt,
        "total_issues": len(issues),
        "arco_auto_inserted": arco_inserted,
        "issues": issues,
        "summary_zh": (
            f"弦乐弓法与拨奏闭环质检（{len(string_parts)} 个弦乐声部）："
            f"P0 拨奏/弓法冲突 {p0_cnt} · P1 声部逆弓/未闭环 {p1_cnt} · P2 入口缺弓法 {p2_cnt}"
            + (f"（已自动补入 {arco_inserted} 处 arco）" if arco_inserted else "")
            + "。"
        ),
        "summary_en": (
            f"String bowing audit ({len(string_parts)} string parts): "
            f"{p0_cnt} P0 pizz/bow contradictions, {p1_cnt} P1 conflicts/dangling states, {p2_cnt} P2 bare entrances"
            + (f" (auto-inserted {arco_inserted} arco)" if arco_inserted else "")
            + "."
        ),
    }
    return out_bytes, report


# =============================================================================
# 3. Sounding-MIDI-Invariant Extreme Key & Enharmonic Simplifier
# =============================================================================

def _pitch_to_midi_int(pitch_el: etree._Element) -> int | None:
    step = (pitch_el.findtext("step") or "").strip().upper()
    oct_txt = (pitch_el.findtext("octave") or "").strip()
    if step not in _STEP_TO_PC or not oct_txt.lstrip("-").isdigit():
        return None
    alt = _note_alter_int(pitch_el)
    if alt is None:
        return None
    return (int(oct_txt) + 1) * 12 + _STEP_TO_PC[step] + alt


def _midi_to_clean_spelling(
    midi: int,
    *,
    prefer_flats: bool,
    key_map: dict[str, int] | None = None,
) -> tuple[str, int, int]:
    """Return `(step, alter, octave)` preserving exact MIDI pitch, preferring diatonic key_map spelling first."""
    pc = midi % 12
    if key_map:
        for s in ("C", "D", "E", "F", "G", "A", "B"):
            a = int(key_map.get(s, 0))
            if abs(a) <= 1 and (_STEP_TO_PC[s] + a) % 12 == pc:
                octv = (midi - _STEP_TO_PC[s] - a) // 12 - 1
                if (octv + 1) * 12 + _STEP_TO_PC[s] + a == midi:
                    return s, a, octv
    octv = (midi // 12) - 1
    step, alt = (_FLAT_SPELLING if prefer_flats else _SHARP_SPELLING)[pc]
    return step, alt, octv


def _set_pitch_el(pitch_el: etree._Element, step: str, alter: int, octave: int) -> None:
    pitch_el.clear()
    s_el = etree.SubElement(pitch_el, "step")
    s_el.text = step
    if alter != 0:
        a_el = etree.SubElement(pitch_el, "alter")
        a_el.text = str(alter)
    o_el = etree.SubElement(pitch_el, "octave")
    o_el.text = str(octave)


def _note_tie_flags(note_el: etree._Element) -> tuple[bool, bool]:
    """Return `(has_tie_start, has_tie_stop)` inspecting both `./tie` and `./notations/tied` (V096-04)."""
    has_start = False
    has_stop = False
    for t in note_el.findall("./tie"):
        tp = (t.get("type") or "").strip().lower()
        if tp == "start":
            has_start = True
        elif tp == "stop":
            has_stop = True
    for t in note_el.findall("./notations/tied"):
        tp = (t.get("type") or "").strip().lower()
        if tp == "start":
            has_start = True
        elif tp == "stop":
            has_stop = True
    return has_start, has_stop


def _reconcile_accidental(note_el: etree._Element, new_alt: int, expected_alt: int) -> None:
    old_acc = note_el.find("./accidental")
    if new_alt != expected_alt:
        if old_acc is None:
            old_acc = etree.Element("accidental")
            _insert_ordered(note_el, old_acc, _NOTE_CHILD_ORDER)
        old_acc.text = _ALTER_TO_ACCIDENTAL[new_alt]
        old_acc.attrib.pop("cautionary", None)
        old_acc.attrib.pop("parentheses", None)
    elif old_acc is not None and old_acc.get("cautionary") != "yes":
        note_el.remove(old_acc)


def simplify_orchestral_enharmonics(
    xml_bytes: bytes,
    *,
    prefer_flats_at_six: bool = True,
    simplify_double_accidentals: bool = True,
    simplify_white_key_enharmonics: bool = True,
    part_ids: list[str] | None = None,
) -> tuple[bytes, dict]:
    """Respell extreme keys (|fifths|>=7, optional 6#->6b) & awkward enharmonics with 100% MIDI invariance."""
    root = parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("MusicXML contains no <part> elements.")
    allowed_pids = {p.strip() for p in part_ids if p and p.strip()} if part_ids else None

    keys_simplified = 0
    notes_respelled = 0
    per_part: list[dict] = []

    for part in parts:
        pid = part.get("id") or ""
        if allowed_pids is not None and pid not in allowed_pids:
            continue
        pname = _get_part_name(root, pid) or pid
        measures = part.findall("./measure")

        max_staves = 1
        for st_el in part.findall(".//attributes/staves"):
            st_t = (st_el.text or "").strip()
            if st_t.isdigit():
                max_staves = max(max_staves, int(st_t))
        for st_el in part.findall(".//note/staff"):
            st_t = (st_el.text or "").strip()
            if st_t.isdigit():
                max_staves = max(max_staves, int(st_t))

        staff_keys = [str(i) for i in range(1, max_staves + 1)]
        staff_fifths: dict[str, int | None] = {sk: 0 for sk in staff_keys}
        staff_key_map: dict[str, dict[str, int]] = {sk: _fifths_to_key_map(0) for sk in staff_keys}
        staff_key_respelled: dict[str, bool] = {sk: False for sk in staff_keys}
        # Active tie-chain target spelling: (staff, voice, midi) -> (step, alter, octave)
        active_tie_spelling: dict[tuple[str, str, int], tuple[str, int, int]] = {}
        cur_div = Fraction(1)
        p_keys = 0
        p_notes = 0

        for m in measures:
            # Sort measure <attributes>/<note> chronologically via divisions/backup/forward (V096-03)
            cur_t = Fraction(0)
            last_onset = Fraction(0)
            ev_list: list[tuple[Fraction, int, int, str, etree._Element]] = []
            for ci, ch in enumerate(list(m)):
                if not isinstance(ch.tag, str):
                    continue
                if ch.tag == "attributes":
                    dv = _parse_pos_fraction(ch.findtext("divisions"))
                    if dv is not None:
                        cur_div = dv
                    ev_list.append((cur_t, 0, ci, "attributes", ch))
                elif ch.tag == "backup":
                    dv = _parse_pos_fraction(ch.findtext("duration"))
                    if dv is not None:
                        cur_t = max(Fraction(0), cur_t - dv / cur_div)
                elif ch.tag == "forward":
                    dv = _parse_pos_fraction(ch.findtext("duration"))
                    if dv is not None:
                        cur_t += dv / cur_div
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
                    ev_list.append((onset, 1, ci, "note", ch))

            ev_list.sort(key=lambda x: (x[0], x[1], x[2]))

            bar_active: dict[str, dict[tuple[str, int], int]] = {}
            bar_respelled_slots: dict[str, set[tuple[str, int]]] = {}

            for _onset, _prio, _ci, kind, ch in ev_list:
                if kind == "attributes":
                    for k_el in ch.findall("./key"):
                        k_num = (k_el.get("number") or "").strip()
                        if k_num and k_num not in staff_key_map:
                            staff_fifths[k_num] = 0
                            staff_key_map[k_num] = _fifths_to_key_map(0)
                            staff_key_respelled[k_num] = False
                        targets = [k_num] if k_num else list(staff_key_map.keys())
                        f_el = k_el.find("fifths")
                        if f_el is not None and (f_el.text or "").strip():
                            try:
                                old_f = int(float(f_el.text.strip()))
                            except ValueError:
                                continue
                            new_f = old_f
                            if old_f >= 7:
                                new_f = old_f - 12
                            elif old_f <= -7:
                                new_f = old_f + 12
                            elif old_f == 6 and prefer_flats_at_six:
                                new_f = -6
                            changed_here = new_f != old_f
                            if changed_here:
                                f_el.text = str(new_f)
                                keys_simplified += 1
                                p_keys += 1
                            new_km = _fifths_to_key_map(new_f)
                            for sk in targets:
                                staff_fifths[sk] = new_f
                                staff_key_map[sk] = dict(new_km)
                                staff_key_respelled[sk] = changed_here
                        else:
                            parsed_km = _parse_key_element(k_el)
                            if parsed_km is not None:
                                for sk in targets:
                                    staff_fifths[sk] = None
                                    staff_key_map[sk] = dict(parsed_km)
                                    staff_key_respelled[sk] = False
                else:
                    if ch.find("rest") is not None or ch.find("unpitched") is not None:
                        continue
                    is_cue = ch.find("cue") is not None
                    sk = (ch.findtext("staff") or "1").strip()
                    if sk not in staff_key_map:
                        staff_fifths[sk] = 0
                        staff_key_map[sk] = _fifths_to_key_map(0)
                        staff_key_respelled[sk] = False

                    key_changed_for_staff = staff_key_respelled.get(sk, False)
                    if is_cue and not key_changed_for_staff:
                        continue

                    p_el = ch.find("./pitch")
                    if p_el is None:
                        continue
                    midi = _pitch_to_midi_int(p_el)
                    if midi is None:
                        continue
                    step = (p_el.findtext("step") or "").strip().upper()
                    octv = int((p_el.findtext("octave") or "4").strip())
                    alt = _note_alter_int(p_el)
                    if alt is None:
                        continue

                    vc = (ch.findtext("voice") or "1").strip()
                    km = staff_key_map[sk]
                    cur_f = staff_fifths.get(sk, 0)
                    if cur_f is not None:
                        prefer_flats = cur_f < 0
                    else:
                        prefer_flats = sum(1 for v in km.values() if v < 0) > sum(1 for v in km.values() if v > 0)

                    has_tie_start, has_tie_stop = _note_tie_flags(ch)
                    tie_key = (sk, vc, midi)

                    new_step, new_alt, new_oct = step, alt, octv
                    respelled = False

                    if not is_cue and has_tie_stop and tie_key in active_tie_spelling:
                        new_step, new_alt, new_oct = active_tie_spelling[tie_key]
                        respelled = (new_step, new_alt, new_oct) != (step, alt, octv)
                    else:
                        is_double = abs(alt) >= 2
                        is_white_enh = (
                            (step == "E" and alt == 1)
                            or (step == "B" and alt == 1)
                            or (step == "F" and alt == -1)
                            or (step == "C" and alt == -1)
                        )
                        is_key_mismatch = (alt != km.get(step, 0)) and key_changed_for_staff
                        should_respell = (
                            (simplify_double_accidentals and is_double)
                            or (simplify_white_key_enharmonics and is_white_enh and alt != km.get(step, 0))
                            or is_key_mismatch
                        )
                        if should_respell:
                            cand_s, cand_a, cand_o = _midi_to_clean_spelling(
                                midi, prefer_flats=prefer_flats, key_map=km
                            )
                            if (cand_s, cand_a, cand_o) != (step, alt, octv):
                                if is_double or is_white_enh or cand_a == km.get(cand_s, 0) or abs(cand_a) < abs(alt):
                                    new_step, new_alt, new_oct = cand_s, cand_a, cand_o
                                    respelled = True

                    if not is_cue:
                        if has_tie_start:
                            active_tie_spelling[tie_key] = (new_step, new_alt, new_oct)
                        elif has_tie_stop:
                            active_tie_spelling.pop(tie_key, None)

                    st_active = bar_active.setdefault(sk, {})
                    slots = bar_respelled_slots.setdefault(sk, set())
                    expected_alt = km.get(new_step, 0) if is_cue else st_active.get((new_step, new_oct), km.get(new_step, 0))

                    if respelled:
                        _set_pitch_el(p_el, new_step, new_alt, new_oct)
                        notes_respelled += 1
                        p_notes += 1
                        if not is_cue:
                            slots.add((step, octv))
                            slots.add((new_step, new_oct))
                        old_acc = ch.find("./accidental")
                        if has_tie_stop:
                            if old_acc is not None:
                                ch.remove(old_acc)
                        else:
                            _reconcile_accidental(ch, new_alt, expected_alt)
                    elif not has_tie_stop and (key_changed_for_staff or (new_step, new_oct) in slots):
                        _reconcile_accidental(ch, new_alt, expected_alt)

                    # Only attacked (non-tied-continuation, non-cue) notes alter bar-active accidental memory (V096-04)
                    if not has_tie_stop and not is_cue:
                        st_active[(new_step, new_oct)] = new_alt

        if allowed_pids is not None:
            _sanitize_musicxml40_xsd_quirks(part)
        per_part.append(
            {
                "part_id": pid,
                "part_name": pname,
                "keys_simplified": p_keys,
                "notes_respelled": p_notes,
            }
        )

    out_bytes = serialize_musicxml(root, sanitize_xsd=(allowed_pids is None))
    report = {
        "keys_simplified": keys_simplified,
        "notes_respelled": notes_respelled,
        "per_part": per_part,
        "summary_zh": (
            f"等音与极端调号简化完成（实音 100% 不变）：优化 {keys_simplified} 处极端调号（如 7♯→5♭ / 7♭→5♯），"
            f"等音重写 {notes_respelled} 个重升降/白键偏音音符。"
        ),
        "summary_en": (
            f"Enharmonic simplification complete (100% sounding-MIDI invariant): simplified {keys_simplified} extreme key signatures "
            f"and respelled {notes_respelled} double-accidental / awkward enharmonic notes."
        ),
    }
    return out_bytes, report
