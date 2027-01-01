"""Quantitative ground-truth OMR accuracy evaluator (pitch & pitch+rhythm similarity)."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

from symscore.validator import parse_musicxml, validate_musicxml

_STEP_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def extract_note_tokens(source: Path | str | bytes, *, part_index: int = 0) -> list[tuple[int | None, float]]:
    """Extract ordered (midi_or_None_for_rest, rounded_quarter_duration) tokens for one part."""
    root = parse_musicxml(source)
    parts = root.findall("./part")
    if not parts or part_index >= len(parts):
        return []
    part = parts[part_index]
    divisions = Fraction(1)
    tokens: list[tuple[int | None, float]] = []
    for m in part.findall("./measure"):
        div_el = m.find("./attributes/divisions")
        if div_el is not None and div_el.text:
            val = int(div_el.text.strip())
            if val > 0:
                divisions = Fraction(val)
        for n in m.findall("./note"):
            if n.find("cue") is not None or n.find("grace") is not None:
                continue
            v = (n.findtext("voice") or "1").strip()
            if v != "1":
                continue
            dur_txt = n.findtext("duration")
            dq = round(float(Fraction(int(dur_txt), 1) / divisions), 3) if dur_txt else 1.0
            if n.find("rest") is not None:
                tokens.append((None, dq))
                continue
            p = n.find("pitch")
            if p is None:
                continue
            step = (p.findtext("step") or "C").strip().upper()
            octv = int((p.findtext("octave") or "4").strip())
            alt = int(round(float(p.findtext("alter") or "0")))
            midi = (octv + 1) * 12 + _STEP_PC[step] + alt
            tokens.append((midi, dq))
    return tokens


def _levenshtein(a: list, b: list) -> int:
    n, m = len(a), len(b)
    if n == 0:
        return m
    if m == 0:
        return n
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        curr = [i] + [0] * m
        ai = a[i - 1]
        for j in range(1, m + 1):
            cost = 0 if ai == b[j - 1] else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[m]


def evaluate_against_ground_truth(
    predicted: Path | str | bytes,
    ground_truth: Path | str | bytes,
    *,
    part_index: int = 0,
) -> dict:
    """Compute pitch-only and joint pitch+rhythm accuracy (1 - NED) against ground-truth MusicXML."""
    gt_tokens = extract_note_tokens(ground_truth, part_index=part_index)
    pr_tokens = extract_note_tokens(predicted, part_index=part_index)

    gt_pitches = [p for p, _ in gt_tokens if p is not None]
    pr_pitches = [p for p, _ in pr_tokens if p is not None]

    p_dist = _levenshtein(gt_pitches, pr_pitches)
    p_sim = 1.0 - (p_dist / max(len(gt_pitches), len(pr_pitches), 1))

    j_dist = _levenshtein(gt_tokens, pr_tokens)
    j_sim = 1.0 - (j_dist / max(len(gt_tokens), len(pr_tokens), 1))

    rep = validate_musicxml(predicted)
    gt_root = parse_musicxml(ground_truth)
    pr_root = parse_musicxml(predicted)
    gt_parts = gt_root.findall("./part")
    pr_parts = pr_root.findall("./part")

    return {
        "gt_parts": len(gt_parts),
        "pred_parts": len(pr_parts),
        "gt_measures": len(gt_parts[part_index].findall("./measure")) if part_index < len(gt_parts) else 0,
        "pred_measures": len(pr_parts[part_index].findall("./measure")) if part_index < len(pr_parts) else 0,
        "gt_notes": len(gt_pitches),
        "pred_notes": len(pr_pitches),
        "pitch_accuracy_pct": round(p_sim * 100.0, 2),
        "pitch_rhythm_accuracy_pct": round(j_sim * 100.0, 2),
        "validator_valid": rep.valid,
        "validator_errors": rep.error_count,
    }
