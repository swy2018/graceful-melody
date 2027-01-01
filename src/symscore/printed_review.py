"""Verify disagreements above the staff against the original printed image."""

import re
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

from symscore.ops import serialize_musicxml
from symscore.text_enrich import _ruled_staves
from symscore.validator import parse_musicxml, validate_musicxml


def _runs(mask):
    return np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)


def _upper_head(gray, staff, x, lines, flat):
    """Check equally spaced, aligned ledger lines and a centered upper head."""
    region = gray[staff["y0"] : staff["y1"]] < 180
    rows = _runs(region.mean(axis=1) > 0.35)
    if len(rows) != 5 or not 3 <= lines <= 7:
        return False
    centers = rows.mean(axis=1) - 0.5 + staff["y0"]
    space = (centers[-1] - centers[0]) / 4
    if space < 9 or x < 4 * space or x + 3 * space >= gray.shape[1]:
        return False
    top = centers[0]
    pad = round(space * 0.18)
    if top - (lines + 2.8) * space < 0:
        return False
    left = x - round(2 * space)
    right = x + round(2 * space)
    centers_x = []
    for k in range(1, lines + 1):
        y = round(top - k * space)
        candidates = [
            (u, v)
            for u, v in _runs((gray[y - pad : y + pad + 1, left:right] < 175).any(0))
            if 1.55 * space <= v - u <= 2.55 * space and left + u < x < left + v
        ]
        if len(candidates) != 1:
            return False
        u, v = candidates[0]
        centers_x.append(int(left + (u + v) / 2))
    if max(centers_x) - min(centers_x) > 0.28 * space:
        return False
    center = round(float(np.median(centers_x)))
    half = round(space * 0.75)

    def density(a, b):
        return (
            gray[round(y + a * space) : round(y + b * space), center - half : center + half] < 175
        ).mean()

    if (
        min(density(-0.46, -0.21), density(0.21, 0.46)) < 0.32
        or max(density(-0.81, -0.61), density(0.64, 0.81)) > 0.23
    ):
        return False
    # A flat has a long narrow stem above a single enclosed lower bowl.
    left = center - round(3 * space)
    patch = (gray[y - round(2.6 * space) : y + round(space), left : center - round(space)] < 175).astype(
        "uint8"
    )
    found = False
    for a, b, w, h, area in cv2.connectedComponentsWithStats(patch)[2][1:].tolist():
        if not (
            1.9 * space < h < 2.9 * space
            and 0.5 * space < w < 1.02 * space
            and 0.19 < area / (h * w) < 0.61
        ):
            continue
        glyph = patch[b : b + h, a : a + w]
        if (
            glyph[: int(h * 0.4), :].sum(1).max() < 0.46 * w
            and glyph[h // 2 :, :].sum(1).max() > 0.68 * w
            and glyph[:, : w // 2].mean(0).max() > 0.82
            and len(cv2.findContours(glyph, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)[0]) == 2
        ):
            found = True
    if flat:
        return found
    return not found and patch.mean() < 0.08


def _pitch(n):
    p = n.find("pitch")
    if p is None:
        return None
    return (
        int(p.findtext("octave")) * 7 + "CDEFGAB".index(p.findtext("step")),
        Fraction(p.findtext("alter", "0")),
    )


def _context(root):
    division = 1
    clef = key = None
    page = 0
    for i, m in enumerate(root.findall("part/measure")):
        if i and m.find("print[@new-page='yes']") is not None:
            page += 1
        division = int(m.findtext("attributes/divisions", str(division)))
        key = m.findtext("attributes/key/fifths", key)
        if m.find("attributes/clef") is not None:
            clef = (m.findtext("attributes/clef/sign"), m.findtext("attributes/clef/line"))
        yield m, page, division, clef, key


def _groups(bar, division):
    if bar.xpath(
        "backup|forward|note/grace|note/cue|note/time-modification|note/tie|note/accidental[@cautionary='yes']"
    ):
        return []
    groups = []
    for note in bar.findall("note"):
        if note.findtext("voice", "1") != "1" or note.findtext("staff", "1") != "1":
            return []
        if note.find("chord") is None:
            groups.append([])
        if not groups:
            return []
        groups[-1].append((note, Fraction(int(note.findtext("duration")), division)))
    return groups


def check_upper_chords(primary, other, pages):
    """Only accept a neighboring pitch from the second engine if the scan
    confirms its ledger count and accidental. Never move the lower note."""
    a, b = parse_musicxml(primary), parse_musicxml(other)
    if len(a.findall("part")) != 1 or len(b.findall("part")) != 1:
        return primary, []
    if len(a.findall("part/measure")) != len(b.findall("part/measure")):
        return primary, []
    loaded = None
    edits = []
    for (m, page, div, clef, key), (second, pg, scale, sign, tonality) in zip(
        _context(a), _context(b), strict=True
    ):
        if (
            page != pg
            or page >= len(pages)
            or m.get("number") != second.get("number")
            or clef != sign
            or key != "0"
            or tonality != key
            or clef not in (("G", "2"), ("F", "4"), ("C", "3"))
        ):
            continue
        top = {("G", "2"): 38, ("F", "4"): 26, ("C", "3"): 32}[clef]
        gs, hs = _groups(m, div), _groups(second, scale)
        if (
            not gs
            or len(gs) != len(hs)
            or any([d for n, d in g] != [d for n, d in h] for g, h in zip(gs, hs, strict=True))
        ):
            continue
        for g, h in zip(gs, hs, strict=True):
            if len(g) != 2 or any(_pitch(n) is None for n, _ in g + h):
                continue
            low, high = sorted([n for n, _ in g], key=_pitch)
            base, candidate = sorted([n for n, _ in h], key=_pitch)
            degree, alter = _pitch(candidate)
            if (
                _pitch(low) != _pitch(base)
                or _pitch(high) != (degree - 1, 0)
                or degree - top < 6
                or (degree - top) % 2
                or high.find("accidental") is not None
                or alter not in (-1, 0)
                or candidate.findtext("accidental") != ("flat" if alter else None)
            ):
                continue
            match = re.search(
                r"imgpos:\s*(\d+),\s*(\d+)", " ".join(c.text or "" for c in high.xpath("comment()"))
            )
            if not match:
                continue
            if loaded != page:
                gray = cv2.imdecode(np.fromfile(Path(pages[page]["image_path"]), np.uint8), 0)
                staves = _ruled_staves(gray) if gray is not None else []
                loaded = page
            x, y = map(int, match.groups())
            staff = next((s for s in staves if s["y0"] > y), None)
            if not staff:
                continue
            space = (staff["y1"] - staff["y0"]) / 4
            count = (degree - top) // 2
            if abs(staff["y0"] - count * space - y) > 1.45 * space or not _upper_head(
                gray, staff, x, count, bool(alter)
            ):
                continue
            high.replace(high.find("pitch"), deepcopy(candidate.find("pitch")))
            if alter:
                pos = next(
                    (
                        j
                        for j, e in enumerate(high)
                        if e.tag in ("stem", "staff", "beam", "notations", "lyric")
                    ),
                    len(high),
                )
                high.insert(pos, deepcopy(candidate.find("accidental")))
            edits.append(f"第 {m.get('number')} 小节已按原图上加线和另一引擎读数校正和弦上声部，请复核")
    if not edits:
        return primary, []
    amended = serialize_musicxml(a)
    if not set(validate_musicxml(amended).issues) <= set(validate_musicxml(primary).issues):
        return primary, []
    return amended, edits
