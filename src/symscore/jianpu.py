"""Bidirectional Staff (MusicXML) <-> Jianpu (numbered musical notation) converter + SVG renderer."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Literal

from lxml import etree

from symscore.ops import serialize_musicxml
from symscore.theory import load_theory
from symscore.validator import parse_musicxml

_MAJOR_SEMITONES = (0, 2, 4, 5, 7, 9, 11)
_FIFTHS_TO_KEY_LABEL = {
    -7: "bC",
    -6: "bG",
    -5: "bD",
    -4: "bA",
    -3: "bE",
    -2: "bB",
    -1: "F",
    0: "C",
    1: "G",
    2: "D",
    3: "A",
    4: "E",
    5: "B",
    6: "#F",
    7: "#C",
}
_KEY_LABEL_TO_FIFTHS = {v: k for k, v in _FIFTHS_TO_KEY_LABEL.items()}
_KEY_LABEL_TO_SEMITONE = {
    "C": 0, "#C": 1, "bD": 1, "D": 2, "#D": 3, "bE": 3, "E": 4, "F": 5,
    "#F": 6, "bG": 6, "G": 7, "#G": 8, "bA": 8, "A": 9, "#A": 10, "bB": 10, "B": 11, "bC": 11,
}
_SEMITONE_TO_DEGREE_ACC: dict[int, tuple[int, str]] = {
    0: (1, ""),
    1: (1, "#"),
    2: (2, ""),
    3: (3, "b"),
    4: (3, ""),
    5: (4, ""),
    6: (4, "#"),
    7: (5, ""),
    8: (5, "#"),
    9: (6, ""),
    10: (7, "b"),
    11: (7, ""),
}
_DEGREE_TO_SEMITONE = {1: 0, 2: 2, 3: 4, 4: 5, 5: 7, 6: 9, 7: 11}
_STEP_TO_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


@dataclass(frozen=True)
class JianpuEvent:
    degree: int  # 0 = rest, 1..7 = scale degree
    accidental: str = ""  # "", "#", "b"
    octave_shift: int = 0  # +1 = 1 dot above, -1 = 1 dot below
    duration_quarters: Fraction = Fraction(1)
    tied_from_prev: bool = False
    tied_to_next: bool = False
    chord_degrees: tuple[tuple[int, str, int], ...] = ()  # extra stacked notes if chord
    chord_ties: tuple[tuple[bool, bool], ...] = ()  # (stop, start) for each extra pitch

    def ties(self) -> tuple[tuple[bool, bool], ...]:
        base = (self.tied_from_prev, self.tied_to_next)
        return (base,) + (self.chord_ties or (base,) * len(self.chord_degrees))


@dataclass
class JianpuMeasure:
    number: str
    key_label: str
    time_sig: str
    events: list[JianpuEvent] = field(default_factory=list)
    secondary_events: list[JianpuEvent] = field(default_factory=list)


def _bar_width_weight(bar: JianpuMeasure) -> int:
    slots1 = _expand_svg_slots(bar.events)
    w1 = max(1, len(slots1)) * (24 if any(s["acc"] or s["dot"] for s in slots1) else 18)
    if not bar.secondary_events:
        return w1
    slots2 = _expand_svg_slots(bar.secondary_events)
    w2 = max(1, len(slots2)) * (24 if any(s["acc"] or s["dot"] for s in slots2) else 18)
    return max(w1, w2)


def _engraving_rows(measures: list[JianpuMeasure], limit: int) -> list[list[JianpuMeasure]]:
    """Leave room for accidentals, octave dots and adjacent beams on dense lines."""
    if limit < 1:
        raise ValueError("bars_per_line must be positive")
    rows: list[list[JianpuMeasure]] = []
    width = 0
    for bar in measures:
        required = 16 + _bar_width_weight(bar)
        if not rows or len(rows[-1]) == limit or width + required > 840:
            rows.append([])
            width = 0
        rows[-1].append(bar)
        width += required
    return rows


@dataclass
class JianpuScore:
    title: str
    part_name: str
    key_label: str
    time_sig: str
    mode: Literal["movable", "fixed"]
    measures: list[JianpuMeasure]

    def to_text(self) -> str:
        """Render concise human-readable & round-trippable Jianpu notation text."""
        lines = [f"# {self.title} - {self.part_name}"]
        has_v2 = any(m.secondary_events for m in self.measures)
        previous = None
        row: list[str] = []
        row_v2: list[str] = []

        def _flush() -> None:
            if not row:
                return
            if has_v2:
                lines.append("V1: | " + " | ".join(row) + " |")
                lines.append("V2: | " + " | ".join(row_v2) + " |")
            else:
                lines.append("| " + " | ".join(row) + " |")
            row.clear()
            row_v2.clear()

        for m in self.measures:
            context = (m.key_label, m.time_sig)
            if row and (context != previous or len(row) == 4):
                _flush()
            if context != previous:
                lines.append(f"1={m.key_label} {m.time_sig}")
                previous = context
            row.append(" ".join(_format_event_text(e) for e in m.events))
            if has_v2:
                row_v2.append(" ".join(_format_event_text(e) for e in m.secondary_events))
        _flush()
        return "\n".join(lines)

    def to_svg(
        self, bars_per_line: int = 4, *, measures_slice: list[JianpuMeasure] | None = None,
        page_label: str = "", page_rows: int | None = None,
    ) -> str:
        """Render clean printable Jianpu SVG (proper octave dots, underline beams & optional dual voice)."""
        active_measures = measures_slice if measures_slice is not None else self.measures
        width = 920
        margin_x = 40
        staff_rows = _engraving_rows(active_measures, bars_per_line)
        has_second_voice = any(m.secondary_events for m in self.measures)
        max_chord = max((len(e.chord_degrees) for m in self.measures for e in m.events), default=0)
        max_sec_chord = max((len(e.chord_degrees) for m in self.measures for e in m.secondary_events), default=0)
        voice_gap = (48 + 22 * max_sec_chord) if has_second_voice else 0
        top_y = 80 + 24 * max_chord
        line_h = 84 + 24 * max_chord + (voice_gap + 10 if has_second_voice else 0)
        height = top_y + max(len(staff_rows), page_rows or 1) * line_h + 40
        if page_rows:
            height = max(height, 1328)

        first = active_measures[0] if active_measures else self
        previous_context = (first.key_label, first.time_sig)
        title_suffix = f"  {page_label}" if page_label else ""
        parts: list[str] = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
            '<rect width="100%" height="100%" fill="#ffffff"/>',
            '<style>.t{font-family:"Noto Serif SC","SimSun",serif;fill:#111}.n{font-family:"Georgia",serif;font-size:20px;font-weight:600;fill:#111}.n2{font-family:"Georgia",serif;font-size:18px;font-weight:500;fill:#333}.acc{font-size:12px;fill:#111}</style>',
            f'<text x="{width // 2}" y="30" text-anchor="middle" class="t" font-size="20" font-weight="700">{html.escape(self.title)} ({html.escape(self.part_name)}){html.escape(title_suffix)}</text>',
            f'<text x="{margin_x}" y="58" class="t" font-size="14">1 = {html.escape(first.key_label)}   {html.escape(first.time_sig)}   ({"首调" if self.mode == "movable" else "固定调"}{" · 双声部" if has_second_voice else ""})</text>',
        ]

        def _draw_voice_slots(
            slots: list[dict],
            bx_pos: float,
            bar_w_val: float,
            vy: float,
            tie_start_val: float | None,
            tie_h: float,
            voice_tag: str,
            css_class: str,
        ) -> float | None:
            step_x = (bar_w_val - 16) / max(1, len(slots))
            for s_idx, slot in enumerate(slots):
                cx = bx_pos + 10 + (s_idx + 0.5) * step_x
                if slot.get("triplet"):
                    parts.append(f'<text x="{cx}" y="{tie_h - 2}" text-anchor="middle" font-size="10">3</text>')
                if slot["acc"]:
                    parts.append(f'<text x="{cx - 11}" y="{vy - 7}" class="acc">{html.escape(slot["acc"])}</text>')
                parts.append(
                    f'<text x="{cx}" y="{vy}" text-anchor="middle" class="{css_class}" data-voice="{voice_tag}">'
                    f'{html.escape(slot["glyph"])}</text>'
                )
                oct_s = slot["oct"]
                if oct_s > 0:
                    for k in range(oct_s):
                        parts.append(f'<circle cx="{cx}" cy="{vy - 18 - k * 5}" r="1.7" fill="#111"/>')
                elif oct_s < 0:
                    under_offset = slot["underlines"] * 4
                    for k in range(-oct_s):
                        parts.append(f'<circle cx="{cx}" cy="{vy + 8 + under_offset + k * 5}" r="1.7" fill="#111"/>')
                for u in range(slot["underlines"]):
                    uy = vy + 5 + u * 3.5
                    parts.append(f'<line x1="{cx - 7}" y1="{uy}" x2="{cx + 7}" y2="{uy}" stroke="#111" stroke-width="1.3"/>')
                if slot["dot"]:
                    parts.append(f'<circle cx="{cx + 10}" cy="{vy - 4}" r="1.6" fill="#111"/>')
                for c_i, (c_deg, c_acc, c_oct) in enumerate(slot.get("chords", ())):
                    cy = vy - 22 - c_i * 19
                    if c_acc:
                        parts.append(f'<text x="{cx - 10}" y="{cy - 5}" class="acc" font-size="10">{html.escape(c_acc)}</text>')
                    parts.append(f'<text x="{cx}" y="{cy}" text-anchor="middle" class="{css_class}" font-size="15">{c_deg}</text>')
                    for k in range(abs(c_oct)):
                        dot_y = cy - 13 - k * 4 if c_oct > 0 else cy + 4 + k * 4
                        parts.append(f'<circle cx="{cx}" cy="{dot_y}" r="1.4" fill="#111"/>')
                if slot["glyph"] != "-":
                    if slot.get("tie_prev"):
                        start = tie_start_val if tie_start_val is not None else margin_x - 8
                        parts.append(_tie_curve(start, cx - 4, tie_h))
                    tie_start_val = cx + 4 if slot.get("tie_next") else None
            return tie_start_val

        usable_w = width - 2 * margin_x
        for r, row_bars in enumerate(staff_rows):
            y = top_y + r * line_h + 30
            y2 = y + voice_gap
            bar_bot = (y2 + 10) if has_second_voice else (y + 10)
            groups = [_expand_svg_slots(m.events) for m in row_bars]
            groups2 = [_expand_svg_slots(m.secondary_events) if m.secondary_events else [] for m in row_bars]
            weights = [_bar_width_weight(m) for m in row_bars]
            usable = usable_w - 16 * len(row_bars)
            # Keep equal-width bars when they fit, and share extra space on dense lines.
            equal = max(weights) * len(row_bars) <= usable
            extra = max(0, usable - sum(weights)) / len(row_bars)
            bx = margin_x
            tie_start = None
            tie_start_2 = None
            tie_height = y - 27 - 24 * max_chord
            tie_height_2 = y2 - 24 - 20 * max_sec_chord
            parts.append(f'<line x1="{margin_x}" y1="{y - 18}" x2="{margin_x}" y2="{bar_bot}" stroke="#111" stroke-width="1.4"/>')
            for b_idx, bar in enumerate(row_bars):
                bar_w = usable_w / len(row_bars) if equal else min(usable_w, 16 + weights[b_idx] + extra)
                # Bar number
                parts.append(f'<text x="{bx + 4}" y="{y - 24}" font-size="10" fill="#666">{html.escape(bar.number)}</text>')
                context = (bar.key_label, bar.time_sig)
                if context != previous_context:
                    label = html.escape(f"1={bar.key_label} {bar.time_sig}")
                    parts.append(f'<text x="{bx+28}" y="{y-29-24*max_chord}" font-size="12">{label}</text>')
                    previous_context = context
                tie_start = _draw_voice_slots(groups[b_idx], bx, bar_w, y, tie_start, tie_height, "1", "n")
                if has_second_voice:
                    if groups2[b_idx]:
                        tie_start_2 = _draw_voice_slots(groups2[b_idx], bx, bar_w, y2, tie_start_2, tie_height_2, "2", "n2")
                    else:
                        tie_start_2 = None
                end_x = bx + bar_w
                bx = end_x
                parts.append(f'<line x1="{end_x}" y1="{y - 18}" x2="{end_x}" y2="{bar_bot}" stroke="#111" stroke-width="1.4"/>')
            if tie_start is not None:
                parts.append(_tie_curve(tie_start, width - margin_x + 8, tie_height))
            if has_second_voice and tie_start_2 is not None:
                parts.append(_tie_curve(tie_start_2, width - margin_x + 8, tie_height_2))
        parts.append("</svg>")
        return "\n".join(parts)

    def to_pdf(self, output_pdf: Path | str, bars_per_line: int = 4, rows_per_page: int | None = None) -> Path:
        """Export publication-grade multi-page vector Jianpu A4 PDF via MuPDF."""
        from symscore.render import export_svgs_to_a4_pdf

        has_second_voice = any(m.secondary_events for m in self.measures)
        effective_rows = (8 if has_second_voice else 12) if rows_per_page is None else rows_per_page
        if effective_rows < 1:
            raise ValueError("rows_per_page must be positive")
        rows = _engraving_rows(self.measures, bars_per_line)
        if not rows:
            raise ValueError("No measures to print")
        total_pages = (len(rows) + effective_rows - 1) // effective_rows
        base, extra = divmod(len(rows), total_pages)
        tallest = base + int(extra > 0)
        svgs = []
        start = 0
        for page in range(total_pages):
            end = start + base + int(page < extra)
            chunk = [bar for row in rows[start:end] for bar in row]
            svgs.append(
                self.to_svg(
                    bars_per_line=bars_per_line,
                    measures_slice=chunk,
                    page_label=f"[{page + 1}/{total_pages}]" if total_pages > 1 else "",
                    page_rows=tallest,
                )
            )
            start = end
        return export_svgs_to_a4_pdf(svgs, output_pdf)


def _tie_curve(start: float, end: float, y: float) -> str:
    middle = (start + end) / 2
    return (
        f'<path d="M {start:.1f} {y} Q {middle:.1f} {y-14} {end:.1f} {y}" '
        'fill="none" stroke="#111" stroke-width="1.2"/>'
    )


def _expand_svg_slots(events: list[JianpuEvent]) -> list[dict]:
    slots = []
    for event in events:
        duration = event.duration_quarters
        triplet = duration in (Fraction(1, 6), Fraction(1, 3), Fraction(2, 3), Fraction(4, 3), Fraction(8, 3))
        written = duration * Fraction(3, 2) if triplet else duration
        lines = {
            Fraction(3, 4): 1, Fraction(1, 2): 1, Fraction(3, 8): 2, Fraction(1, 4): 2,
            Fraction(3, 16): 3, Fraction(1, 8): 3, Fraction(1, 16): 4,
        }.get(written, 0)
        slots.append({
            "glyph": str(event.degree), "acc": event.accidental, "oct": event.octave_shift,
            "underlines": lines, "dot": written in (Fraction(3, 2), Fraction(3, 4), Fraction(3, 8), Fraction(3, 16)),
            "chords": event.chord_degrees, "triplet": triplet,
            "tie_prev": any(stop for stop, _ in event.ties()),
            "tie_next": any(start for _, start in event.ties()),
        })
        for _ in range(1, int(written)):
            slots.append({"glyph": "-", "acc": "", "oct": 0, "underlines": 0, "dot": False, "chords": ()})
        if written >= 2 and written % 1 == Fraction(1, 2):
            slots[-1]["dot"] = True
    return slots


def _format_event_text(e: JianpuEvent) -> str:
    oct_mark = "'" * e.octave_shift if e.octave_shift > 0 else "," * (-e.octave_shift)
    core = f"{e.accidental}{e.degree}{oct_mark}"
    if e.chord_degrees:
        pitches = [core]
        for degree, acc, octave in e.chord_degrees:
            marks = "'" * octave if octave > 0 else "," * -octave
            pitches.append(f"{acc}{degree}{marks}")
        if len(set(e.ties())) > 1:
            pitches = [
                ("~" if stop else "") + pitch + ("~" if start else "")
                for pitch, (stop, start) in zip(pitches, e.ties(), strict=True)
            ]
        core = "[" + "+".join(pitches) + "]"
    if len(set(e.ties())) == 1:
        if e.tied_from_prev:
            core = "~" + core
        if e.tied_to_next:
            core += "~"
    d = e.duration_quarters
    if d >= 2 and d.denominator == 1:
        return core + " -" * (int(d) - 1)
    if d == Fraction(3, 2):
        return f"{core}."
    if d == Fraction(1):
        return core
    if d == Fraction(3, 4):
        return f"{core}_."
    if d == Fraction(1, 2):
        return f"{core}_"
    if d == Fraction(3, 8):
        return f"{core}__."
    if d == Fraction(1, 4):
        return f"{core}__"
    if d == Fraction(1, 8):
        return f"{core}___"
    if d == Fraction(3, 16):
        return f"{core}___."
    return f"{core}({d})"


def _midi_to_jianpu(midi: int, tonic_pc: int) -> tuple[int, str, int]:
    """Convert MIDI pitch to (degree 1..7, accidental, octave_shift relative to C4=60)."""
    base_c4 = 60 + tonic_pc
    # Keep movable-Do middle octave anchored at the key tonic near C4 (C4..B4)
    if tonic_pc >= 8:
        base_c4 -= 12
    rel = midi - base_c4
    oct_shift, pc_rel = divmod(rel, 12)
    deg, acc = _SEMITONE_TO_DEGREE_ACC[pc_rel]
    return deg, acc, oct_shift


def musicxml_to_jianpu(
    source: Path | str | bytes,
    *,
    mode: Literal["movable", "fixed"] = "movable",
    key_override: str | None = None,
    part_index: int = 0,
    include_second_voice: bool = False,
) -> JianpuScore:
    """Convert a MusicXML part into structured Jianpu notation (single-voice or stacked dual-voice)."""
    root = parse_musicxml(source)
    parts = root.findall("./part")
    if not parts or part_index < 0 or part_index >= len(parts):
        raise ValueError(f"Part index {part_index} out of range (score has {len(parts)} parts)")

    title = (
        root.findtext("./work/work-title")
        or root.findtext("./movement-title")
        or "Untitled"
    ).strip()

    part = parts[part_index]
    pid = part.get("id", "P1")
    sp = next((sp for sp in root.findall("./part-list/score-part") if sp.get("id") == pid), None)
    part_name = (sp.findtext("part-name") or pid).strip() if sp is not None else pid

    divisions = Fraction(1)
    fifths = 0
    time_sig = "4/4"
    if key_override:
        key_label = _normalize_jianpu_key(key_override)
        tonic_pc = _KEY_LABEL_TO_SEMITONE[key_label]
    else:
        key_label = "C"
        tonic_pc = 0

    first_key_label: str | None = None
    first_time_sig: str | None = None
    j_measures: list[JianpuMeasure] = []
    voices = [(n.findtext("voice") or "1").strip() for n in part.findall("./measure/note")
              if n.find("cue") is None and n.find("grace") is None]
    if not voices:
        raise ValueError("该声部没有可转换的音符或休止符")
    unique_voices = sorted(set(voices), key=lambda v: (not v.isdecimal(), int(v) if v.isdecimal() else v))
    primary = "1" if "1" in unique_voices else unique_voices[0]
    secondary: str | None = None
    if include_second_voice:
        secondary = next((v for v in unique_voices if v != primary), None)

    for measure in part.findall("./measure"):
        mnum = measure.get("number", str(len(j_measures) + 1))

        def _parse_frac(raw_txt: str | None, err_msg: str) -> Fraction:
            try:
                return Fraction((raw_txt or "").strip())
            except (ValueError, ZeroDivisionError) as exc:
                raise ValueError(err_msg) from exc

        for attr in measure.findall("./attributes"):
            key_el = attr.find("key")
            if key_el is not None and not key_override:
                f_txt = key_el.findtext("fifths")
                if f_txt is not None:
                    try:
                        fifths = int(f_txt.strip())
                    except ValueError as exc:
                        raise ValueError(f"第 {mnum} 小节调号无效") from exc
                    if mode == "movable":
                        key_label = _FIFTHS_TO_KEY_LABEL.get(fifths, "C")
                        tonic_pc = _KEY_LABEL_TO_SEMITONE[key_label]
                    else:
                        key_label = "C"
                        tonic_pc = 0
            time_el = attr.find("time")
            if time_el is not None:
                b = (time_el.findtext("beats") or "4").strip()
                bt = (time_el.findtext("beat-type") or "4").strip()
                b_parts = [p.strip() for p in b.split("+")]
                if not b_parts or any(not p.isdigit() or int(p) <= 0 for p in b_parts) or not bt.isdigit() or int(bt) <= 0:
                    raise ValueError(f"第 {mnum} 小节拍号无效")
                time_sig = f"{b}/{bt}"

        if first_key_label is None:
            first_key_label = key_label
        if first_time_sig is None:
            first_time_sig = time_sig

        events: list[JianpuEvent] = []
        secondary_events: list[JianpuEvent] = []
        # Extract primary & secondary voices while tracking exact measure cursor across <forward>/<backup>
        cursor = Fraction(0)
        voice_cursors: dict[str, Fraction] = {primary: Fraction(0)}
        if secondary is not None:
            voice_cursors[secondary] = Fraction(0)
        for note_el in measure:
            if note_el.tag == "attributes":
                value = note_el.findtext("divisions")
                if value is not None:
                    divisions = _parse_frac(value, f"第 {mnum} 小节时值单位必须为正")
                    if divisions <= 0:
                        raise ValueError(f"第 {mnum} 小节时值单位必须为正")
                continue
            if note_el.tag == "backup":
                dur_txt = note_el.findtext("duration")
                if dur_txt:
                    dur_val = _parse_frac(dur_txt, f"第 {mnum} 小节时值无效")
                    cursor = max(Fraction(0), cursor - dur_val / divisions)
                continue
            if note_el.tag == "forward":
                dur_txt = note_el.findtext("duration")
                if dur_txt:
                    dur_val = _parse_frac(dur_txt, f"第 {mnum} 小节时值无效")
                    fwd_q = dur_val / divisions
                    cursor += fwd_q
                    fwd_voice = (note_el.findtext("voice") or "").strip()
                    if fwd_voice == primary and fwd_q > 0 and cursor > voice_cursors[primary]:
                        events.append(JianpuEvent(degree=0, duration_quarters=cursor - voice_cursors[primary]))
                        voice_cursors[primary] = cursor
                    elif secondary is not None and fwd_voice == secondary and fwd_q > 0 and cursor > voice_cursors[secondary]:
                        secondary_events.append(JianpuEvent(degree=0, duration_quarters=cursor - voice_cursors[secondary]))
                        voice_cursors[secondary] = cursor
                continue
            if note_el.tag != "note":
                continue
            if note_el.find("grace") is not None:
                continue
            dur_txt = note_el.findtext("duration")
            dur_val = _parse_frac(dur_txt, f"第 {mnum} 小节缺少有效时值") if dur_txt else Fraction(0)
            if dur_val <= 0:
                raise ValueError(f"第 {mnum} 小节缺少有效时值")
            dur_q = dur_val / divisions
            if dur_q > 64:
                raise ValueError(f"第 {mnum} 小节单音时值超出简谱渲染上限")
            is_chord = note_el.find("chord") is not None
            note_onset = cursor
            if not is_chord:
                cursor += dur_q
            if note_el.find("cue") is not None:
                continue

            voice = (note_el.findtext("voice") or "1").strip()
            if voice == primary:
                target_list = events
            elif secondary is not None and voice == secondary:
                target_list = secondary_events
            else:
                continue

            if not is_chord:
                gap = note_onset - voice_cursors[voice]
                if gap > 0:
                    target_list.append(JianpuEvent(degree=0, duration_quarters=gap))
                voice_cursors[voice] = max(voice_cursors[voice], note_onset + dur_q)

            if note_el.find("rest") is not None:
                target_list.append(JianpuEvent(degree=0, duration_quarters=dur_q))
                continue

            pitch_el = note_el.find("pitch")
            if pitch_el is None:
                if not is_chord:
                    target_list.append(JianpuEvent(degree=0, duration_quarters=dur_q))
                continue
            step = (pitch_el.findtext("step") or "").strip().upper()
            oct_text = (pitch_el.findtext("octave") or "").strip()
            if step not in _STEP_TO_PC or not oct_text:
                raise ValueError(f"第 {mnum} 小节缺少有效音名或八度")
            try:
                octave = int(oct_text)
            except ValueError as exc:
                raise ValueError(f"第 {mnum} 小节八度无效") from exc
            alter_txt = pitch_el.findtext("alter")
            alter_frac = _parse_frac(alter_txt, f"第 {mnum} 小节变音值无效") if alter_txt else Fraction(0)
            if alter_frac.denominator != 1:
                raise ValueError(f"第 {mnum} 小节含微分音，简谱无法准确表示")
            alter = int(alter_frac)
            midi = (octave + 1) * 12 + _STEP_TO_PC[step] + alter
            deg, acc, oct_s = _midi_to_jianpu(midi, tonic_pc)

            tie_start = any(t.get("type") == "start" for t in note_el.findall("tie"))
            tie_stop = any(t.get("type") == "stop" for t in note_el.findall("tie"))

            if is_chord and target_list:
                prev = target_list[-1]
                target_list[-1] = JianpuEvent(
                    degree=prev.degree,
                    accidental=prev.accidental,
                    octave_shift=prev.octave_shift,
                    duration_quarters=prev.duration_quarters,
                    tied_from_prev=prev.tied_from_prev,
                    tied_to_next=prev.tied_to_next,
                    chord_degrees=(*prev.chord_degrees, (deg, acc, oct_s)),
                    chord_ties=(*prev.chord_ties, (tie_stop, tie_start)),
                )
            else:
                target_list.append(
                    JianpuEvent(
                        degree=deg,
                        accidental=acc,
                        octave_shift=oct_s,
                        duration_quarters=dur_q,
                        tied_from_prev=tie_stop,
                        tied_to_next=tie_start,
                    )
                )

        if not events:
            raise ValueError(f"第 {mnum} 小节缺少主声部或仅含无固定音高记号，请先拆分声部")
        j_measures.append(
            JianpuMeasure(
                number=mnum,
                key_label=key_label,
                time_sig=time_sig,
                events=events,
                secondary_events=secondary_events,
            )
        )

    return JianpuScore(
        title=title,
        part_name=part_name,
        key_label=first_key_label or "C",
        time_sig=first_time_sig or "4/4",
        mode=mode,
        measures=j_measures,
    )


_TOKEN_RE = re.compile(r"^(#|b)?([0-7])([',]*)(_{0,3})(\.?)(?:\((\d+(?:/\d+)?)\))?$")


def _normalize_jianpu_key(raw: str) -> str:
    """Normalize both prefix ('bB', '#F') and suffix ('Bb', 'F#') Jianpu key notations."""
    s = raw.strip()
    if len(s) == 2 and s[0].upper() in "ABCDEFG" and s[1] in ("#", "b", "B"):
        acc = "#" if s[1] == "#" else "b"
        return f"{acc}{s[0].upper()}"
    if len(s) == 2 and s[0] in ("#", "b", "B"):
        acc = "#" if s[0] == "#" else "b"
        return f"{acc}{s[1].upper()}"
    return s.upper()


_STANDARD_DURATION_TABLE: tuple[tuple[Fraction, str, int], ...] = (
    (Fraction(8), "breve", 0),
    (Fraction(7), "whole", 2),
    (Fraction(6), "whole", 1),
    (Fraction(4), "whole", 0),
    (Fraction(7, 2), "half", 2),
    (Fraction(3), "half", 1),
    (Fraction(2), "half", 0),
    (Fraction(7, 4), "quarter", 2),
    (Fraction(3, 2), "quarter", 1),
    (Fraction(1), "quarter", 0),
    (Fraction(7, 8), "eighth", 2),
    (Fraction(3, 4), "eighth", 1),
    (Fraction(1, 2), "eighth", 0),
    (Fraction(7, 16), "16th", 2),
    (Fraction(3, 8), "16th", 1),
    (Fraction(1, 4), "16th", 0),
    (Fraction(7, 32), "32nd", 2),
    (Fraction(3, 16), "32nd", 1),
    (Fraction(1, 8), "32nd", 0),
    (Fraction(3, 32), "64th", 1),
    (Fraction(1, 16), "64th", 0),
    (Fraction(1, 32), "128th", 0),
)
_STANDARD_DURATION_MAP: dict[Fraction, tuple[str, int]] = {
    dur: (xml_type, dots) for dur, xml_type, dots in _STANDARD_DURATION_TABLE
}


def _decompose_duration_to_xml(
    dur_q: Fraction,
) -> list[tuple[Fraction, str, int, tuple[int, int] | None]]:
    """Map a quarter-note Fraction to 1+ MusicXML `(seg_dur_q, xml_type, dot_count, tuplet)` segments.

    Handles standard, single-dotted, and double-dotted noteheads directly; supports triplet/quintuplet/
    septuplet tuplets; and decomposes composite binary durations (e.g. `5/2`, `5`, `11/4`) into exact
    tied standard MusicXML segments instead of crashing on orchestral scores.
    """
    if dur_q <= 0 or dur_q > 64:
        raise ValueError(f"暂不支持该时值，请拆分为连音：{dur_q}")
    if dur_q in _STANDARD_DURATION_MAP:
        xml_type, dots = _STANDARD_DURATION_MAP[dur_q]
        return [(dur_q, xml_type, dots, None)]
    for actual, normal in ((3, 2), (5, 4), (7, 4)):
        scaled = dur_q * Fraction(actual, normal)
        if scaled in _STANDARD_DURATION_MAP:
            xml_type, dots = _STANDARD_DURATION_MAP[scaled]
            if dots <= 1:
                return [(dur_q, xml_type, dots, (actual, normal))]
    if 32 % dur_q.denominator == 0:
        rem = dur_q
        segments: list[tuple[Fraction, str, int, tuple[int, int] | None]] = []
        for cand_dur, xml_type, dots in _STANDARD_DURATION_TABLE:
            while rem >= cand_dur:
                segments.append((cand_dur, xml_type, dots, None))
                rem -= cand_dur
        if rem == 0 and segments:
            return segments
    raise ValueError(f"暂不支持该时值，请拆分为连音：{dur_q}")


def jianpu_to_musicxml(
    jianpu_text: str,
    *,
    key: str | None = None,
    time_sig: str | None = None,
    title: str = "Jianpu Score",
    part_name: str = "Violin I",
    output_path: Path | str | None = None,
) -> bytes:
    """Parse Jianpu DSL text into valid MusicXML 4.0 for MuseScore 4."""
    lines = [ln.strip() for ln in jianpu_text.splitlines() if ln.strip()]
    key_label = key or "C"
    ts = time_sig or "4/4"
    # Each entry: (key_label, time_sig, v1_bar_text, v2_bar_text_or_empty)
    bar_texts: list[tuple[str, str, str, str]] = []
    pending_v1_start: int | None = None
    pending_v1_count: int = 0

    for ln in lines:
        if ln.startswith("#") and not re.match(r"^#[1-7]", ln):
            if title == "Jianpu Score":
                title = ln.lstrip("#").strip()
            continue
        m_voice = re.match(r"^(V1|V2)\s*:\s*", ln, re.IGNORECASE)
        voice_tag = m_voice.group(1).upper() if m_voice else ""
        if m_voice:
            ln = ln[m_voice.end():].strip()
        m_key = re.match(r"^1\s*=\s*([#b]?[A-G][#b]?)", ln)
        if m_key:
            if not key:
                key_label = _normalize_jianpu_key(m_key.group(1))
            ln = ln[m_key.end():].strip()
        m_ts = re.match(r"^(\d+(?:\+\d+)*\s*/\s*\d+)(?=\s|\||$)", ln)
        if m_ts:
            if not time_sig:
                ts = m_ts.group(1).replace(" ", "")
            ln = ln[m_ts.end():].strip()
        if not ln:
            continue
        if voice_tag == "V2":
            if pending_v1_start is None:
                raise ValueError("V2: 行缺少对应的 V1: 主声部行")
            raw_chunks = [c.strip() for c in ln.strip().strip("|").split("|")]
            if len(raw_chunks) != pending_v1_count:
                raise ValueError(f"V2: 小节数 ({len(raw_chunks)}) 与 V1: ({pending_v1_count}) 不一致")
            for off, v2_chunk in enumerate(raw_chunks):
                k_i, ts_i, v1_i, _ = bar_texts[pending_v1_start + off]
                bar_texts[pending_v1_start + off] = (k_i, ts_i, v1_i, v2_chunk)
            pending_v1_start = None
            pending_v1_count = 0
            continue
        chunks = [c.strip() for c in ln.strip("|").split("|") if c.strip()]
        if voice_tag == "V1":
            pending_v1_start = len(bar_texts)
            pending_v1_count = len(chunks)
        else:
            pending_v1_start = None
            pending_v1_count = 0
        for chunk in chunks:
            bar_texts.append((_normalize_jianpu_key(key_label), ts, chunk, ""))

    if not bar_texts:
        raise ValueError("未检测到有效简谱小节（请使用 | 1 2 3 4 | 格式输入简谱）")

    from music21 import pitch as m21_pitch
    from math import lcm
    bar_body_chunks = " ".join(f"{v1} {v2}" for _, _, v1, v2 in bar_texts)
    divisions = 48 if "___." in bar_body_chunks else 24
    for duration in re.findall(r"\((\d+(?:/\d+)?)\)", bar_body_chunks):
        try:
            divisions = lcm(divisions, Fraction(duration).denominator)
        except ZeroDivisionError as exc:
            raise ValueError("Invalid duration") from exc
        if divisions > 16383:
            raise ValueError("Duration resolution exceeds MusicXML export limit")
    root = etree.Element("score-partwise", version="4.0")
    work = etree.SubElement(root, "work")
    etree.SubElement(work, "work-title").text = title
    pl = etree.SubElement(root, "part-list")
    sp = etree.SubElement(pl, "score-part", id="P1")
    etree.SubElement(sp, "part-name").text = part_name
    part = etree.SubElement(root, "part", id="P1")

    def _parse_bar_tokens(btxt: str, m_idx: int) -> list[tuple[list[str], Fraction, list[str]]]:
        parsed = []
        for tok in btxt.split():
            if tok == "-":
                if not parsed:
                    raise ValueError(f"Bar {m_idx}: orphan '-'")
                pitches, dur, ties = parsed[-1]
                parsed[-1] = pitches, dur + 1, ties
                continue
            match = re.fullmatch(r"(~?)(\[[^]]+\]|[#b]?[0-7][',]*)(~?)(_{0,3})(\.?)(?:\((\d+(?:/\d+)?)\))?", tok)
            if not match:
                raise ValueError(f"Bar {m_idx}: unrecognized Jianpu token '{tok}'")
            stop, core, start, under, dot, explicit = match.groups()
            pitches = core.strip("[]").split("+")
            ties = [kind for kind, flag in (("stop", stop), ("start", start)) if flag]
            dur = Fraction(explicit) if explicit else Fraction(1, 2**len(under)) * (Fraction(3, 2) if dot else 1)
            if dur <= 0:
                raise ValueError(f"Bar {m_idx}: nonpositive duration")
            parsed.append((pitches, dur, ties))
        return parsed

    def _emit_voice_notes(
        measure: etree._Element,
        parsed: list[tuple[list[str], Fraction, list[str]]],
        *,
        voice_id: str,
        base_c4: int,
        fifths: int,
        m_idx: int,
    ) -> int:
        total_ticks = 0
        for pitches, dur, group_ties in parsed:
            segments = _decompose_duration_to_xml(dur)
            parsed_members: list[tuple[str, int, str, list[str]]] = []
            for token in pitches:
                outer_ties = list(group_ties)
                if token.startswith("~"):
                    outer_ties.append("stop")
                    token = token[1:]
                if token.endswith("~"):
                    outer_ties.append("start")
                    token = token[:-1]
                if len(outer_ties) != len(set(outer_ties)):
                    raise ValueError(f"Bar {m_idx}: duplicate tie")
                m = re.fullmatch(r"([#b]?)([0-7])([',]*)", token)
                if not m:
                    raise ValueError(f"Invalid chord member: {token}")
                acc, deg_s, marks = m.groups()
                deg = int(deg_s)
                if deg == 0 and (len(pitches) != 1 or acc or marks or outer_ties):
                    raise ValueError("Invalid rest")
                parsed_members.append((acc, deg, marks, outer_ties))

            seg_count = len(segments)
            for seg_idx, (seg_dur, xml_type, dot_count, tuplet) in enumerate(segments):
                seg_ticks_frac = seg_dur * divisions
                if seg_ticks_frac.denominator != 1:
                    raise ValueError(f"Bar {m_idx}: non-integer ticks for duration {seg_dur}")
                seg_ticks = int(seg_ticks_frac)
                total_ticks += seg_ticks
                for pos, (acc, deg, marks, outer_ties) in enumerate(parsed_members):
                    note = etree.SubElement(measure, "note")
                    if pos:
                        etree.SubElement(note, "chord")
                    ties: list[str] = []
                    if deg == 0:
                        etree.SubElement(note, "rest")
                    else:
                        if seg_idx == 0 and "stop" in outer_ties:
                            ties.append("stop")
                        if seg_idx > 0:
                            ties.append("stop")
                        if seg_idx < seg_count - 1:
                            ties.append("start")
                        if seg_idx == seg_count - 1 and "start" in outer_ties:
                            ties.append("start")
                        ties.sort(key=lambda kind: kind == "start")
                        octave = marks.count("'") - marks.count(",")
                        midi = base_c4 + octave * 12 + _DEGREE_TO_SEMITONE[deg] + {"#": 1, "b": -1, "": 0}[acc]
                        if not 12 <= midi <= 127:
                            raise ValueError(f"Bar {m_idx}: pitch outside export range")
                        pitch = m21_pitch.Pitch(midi=midi)
                        if pitch.accidental and (pitch.accidental.alter > 0 and fifths < 0 or
                                                 pitch.accidental.alter < 0 and fifths >= 0 and acc != "b"):
                            pitch = pitch.getEnharmonic()
                        pe = etree.SubElement(note, "pitch")
                        etree.SubElement(pe, "step").text = pitch.step
                        if pitch.accidental and pitch.accidental.alter:
                            etree.SubElement(pe, "alter").text = str(int(pitch.accidental.alter))
                        etree.SubElement(pe, "octave").text = str(pitch.octave)
                    etree.SubElement(note, "duration").text = str(seg_ticks)
                    for kind in ties:
                        etree.SubElement(note, "tie", type=kind)
                    etree.SubElement(note, "voice").text = voice_id
                    etree.SubElement(note, "type").text = xml_type
                    for _ in range(dot_count):
                        etree.SubElement(note, "dot")
                    if tuplet is not None:
                        tm = etree.SubElement(note, "time-modification")
                        etree.SubElement(tm, "actual-notes").text = str(tuplet[0])
                        etree.SubElement(tm, "normal-notes").text = str(tuplet[1])
                    if ties:
                        notation = etree.SubElement(note, "notations")
                        for kind in ties:
                            etree.SubElement(notation, "tied", type=kind)
        return total_ticks

    previous = (None, None)
    for m_idx, (key_label, ts, btxt, v2txt) in enumerate(bar_texts, start=1):
        if key_label not in _KEY_LABEL_TO_SEMITONE:
            raise ValueError(f"Unsupported Jianpu key label: '{key_label}'")
        pc = _KEY_LABEL_TO_SEMITONE[key_label]
        base_c4 = 60 + pc - (12 if pc >= 8 else 0)
        fifths = _KEY_LABEL_TO_FIFTHS.get(key_label, {3: -3, 8: -4, 10: -2}.get(pc, 0))
        beats_s, btype_s = ts.split("/")
        if not all(int(x) > 0 for x in beats_s.split("+")) or int(btype_s) <= 0:
            raise ValueError(f"Invalid meter: {ts}")
        measure = etree.SubElement(part, "measure", number=str(m_idx))
        if previous != (key_label, ts):
            attr = etree.SubElement(measure, "attributes")
            if m_idx == 1:
                etree.SubElement(attr, "divisions").text = str(divisions)
            if previous[0] != key_label:
                etree.SubElement(etree.SubElement(attr, "key"), "fifths").text = str(fifths)
            if previous[1] != ts:
                t_el = etree.SubElement(attr, "time")
                etree.SubElement(t_el, "beats").text = beats_s
                etree.SubElement(t_el, "beat-type").text = btype_s
            if m_idx == 1:
                instrument = load_theory().resolve_instrument(part_name)
                clef = instrument.clef if instrument else "treble"
                sign, line = {"alto": ("C", "3"), "bass": ("F", "4"), "tenor": ("C", "4")}.get(
                    clef, ("G", "2")
                )
                cl = etree.SubElement(attr, "clef")
                etree.SubElement(cl, "sign").text = sign
                etree.SubElement(cl, "line").text = line
            previous = (key_label, ts)

        v1_parsed = _parse_bar_tokens(btxt, m_idx)
        v1_ticks = _emit_voice_notes(measure, v1_parsed, voice_id="1", base_c4=base_c4, fifths=fifths, m_idx=m_idx)
        if v2txt.strip():
            v2_parsed = _parse_bar_tokens(v2txt, m_idx)
            if v2_parsed:
                if v1_ticks > 0:
                    bkp = etree.SubElement(measure, "backup")
                    etree.SubElement(bkp, "duration").text = str(v1_ticks)
                _emit_voice_notes(measure, v2_parsed, voice_id="2", base_c4=base_c4, fifths=fifths, m_idx=m_idx)

    out_bytes = serialize_musicxml(root)
    if output_path is not None:
        Path(output_path).write_bytes(out_bytes)
    return out_bytes
