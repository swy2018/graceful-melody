"""Check printed rhythmic groups at clef changes and the edges of divisi lines."""

from copy import deepcopy
from itertools import pairwise

import cv2
import numpy as np
from lxml import etree as ET

from symscore.manuscript import Unsupported, _name, _symbols
from symscore.manuscript_patterns import (
    _brackets,
    _replace_block,
    _rest_glyphs,
    _tuplet_note,
)
from symscore.manuscript_repeats import _double_slash
from symscore.manuscript_review import _crossed_barlines, _flatten, _lengths, _systems


def _degree(name):
    return int(name[-1]) * 7 + "CDEFGAB".index(name[0])


def _named(d):
    return "CDEFGAB"[d % 7] + str(d // 7)


def _set_pitch(note, d, fifths, natural=False):
    pitch = ET.Element("pitch")
    name = _named(d)
    ET.SubElement(pitch, "step").text = name[0]
    if not natural and name[0] in ("FCGDAEB" if fifths >= 0 else "BEADGCF")[: abs(fifths)]:
        ET.SubElement(pitch, "alter").text = "1" if fifths > 0 else "-1"
    ET.SubElement(pitch, "octave").text = name[1]
    slot = note.find("pitch")
    if slot is None:
        slot = note.find("rest")
    if slot is None:
        note.insert(1 if note.find("grace") is not None else 0, pitch)
    else:
        note.replace(slot, pitch)


def _triplet_end(m, heads, digits, repeated, div, clef):
    # A bracket can be printed above or below the beams. Two short slashes
    # repeat just the preceding beat, even next to a courtesy clef.
    if (
        not digits
        or div % 3
        or any(n.find("type") is None or n.find("duration") is None for n in m.findall("note"))
        or m.xpath("note/grace|note/lyric|note/tie|note/dot|note/time-modification|attributes")
    ):
        return False
    seq = m.findall("note")
    if not seq or seq[0].find("rest") is None or seq[0].findtext("type") != "eighth":
        return False
    notes = deepcopy(seq)
    if (
        len(seq) == 5
        and repeated
        and len(digits) == 1
        and len(heads) >= 2
        and not m.xpath("backup|forward|note/accidental")
    ):
        # Locate the two beamed heads immediately to the right of the digit.
        pairs = [
            (x, y, u, v)
            for x, y in heads
            for u, v in heads
            if 27 <= u - x <= 64 and abs(x - digits[0]) < 27
        ]
        if len(pairs) != 1 or clef not in ("C3", "G2"):
            return False
        _, y, _, v = pairs[0]
        offset = 28 if clef == "C3" else 34
        pitches = [offset - round(t / 8.5) for t in (y, v)]
        # Above the clef a small ledger-spacing drift is common; require
        # matching spelling in the decoder and a slur over both visible heads.
        if notes[1].find("rest") is not None and notes[3].find("chord") is not None:
            if (
                not _name(notes[2])
                or abs(pitches[1] - _degree(_name(notes[2]))) > 1
                or notes[1].find("notations/slur[@type='start']") is None
                or notes[2].find("notations/slur[@type='stop']") is None
                or notes[4].find("rest") is None
                or not -52 <= y <= 35
            ):
                return False
            _set_pitch(notes[1], pitches[0], 0)
        elif [_name(n) for n in notes[1:3]] != [_named(d) for d in pitches] or not any(
            n.find("notations/ornaments/tremolo") is not None for n in notes[3:]
        ):
            return False
        for i, n in enumerate(notes[:3]):
            n.find("type").text = "eighth"
            _tuplet_note(n, 3, div // 3, ("start", "", "stop")[i])
        return _replace_block(m, seq, notes[:3] + deepcopy(notes[:3]))
    if clef != "G2" or repeated:
        return False
    # The lower stem at a unison can be returned as a second copy of
    # the same tone and a full-measure rest, despite only two triplet groups.
    if (
        len(notes) in (7, 8)
        and len(digits) == 2
        and notes[3].find("rest") is not None
        and [n.findtext("type") for n in notes[:6]] == ["eighth"] * 4 + ["quarter"] * 2
        and notes[5].find("chord") is not None
        and notes[6].findtext("voice") == "2"
        and _name(notes[1]) == _name(notes[6]) == _name(notes[5])
        and _name(notes[1])
        and all(n.findtext("voice") == "1" for n in notes[:6])
        and (len(notes) == 7 or notes[7].find("rest") is not None)
        and not any(n.xpath("notations/*|accidental") for n in notes[6:])
        and len(m.findall("backup")) == 1
        and notes[1].findtext("beam") == "begin"
        and notes[2].findtext("beam") == "end"
    ):
        # Confirm the shared onset and its following beamed note.
        if not all(
            any(abs(y - (34 - _degree(_name(n))) * 8.5) < 6 and abs(x - digits[0]) < 85 for x, y in heads)
            for n in notes[1:3]
        ):
            return False
        for i, n in enumerate(notes[:6]):
            _tuplet_note(
                n, 3, (1 if i < 4 else 2) * div // 3, ("start", "", "stop", "start", "stop", "")[i]
            )
        timed = m.xpath("note|backup|forward")
        # Preserve the second player's down-stem through the first beat.
        # On beat two the lower pitch and common rest are shared with the chord.
        lower = [deepcopy(notes[0]), notes[6], deepcopy(notes[3]), notes[4]]
        upper = notes[:4] + [notes[5]]
        upper[-1].remove(upper[-1].find("chord"))
        _tuplet_note(upper[-1], 3, div * 2 // 3, "stop")
        for j, n in enumerate(lower):
            n.find("voice").text = "2"
            if n.find("stem") is not None:
                n.find("stem").text = "down"
            _tuplet_note(n, 3, (1 + j % 2) * div // 3, "stop" if j % 2 else "start")
        return _replace_block(m, timed, [*upper, _backup(2 * div), *lower])
    if (
        len(notes) == 6
        and len(digits) == 1
        and not m.xpath("backup|forward")
        and notes[2].find("chord") is not None
        and notes[3].find("rest") is not None
        and [n.findtext("type") for n in notes]
        == ["eighth", "quarter", "quarter", "16th", "eighth", "16th"]
        and notes[-1].findtext("beam") == "end"
        and len(notes[-1].findall("beam")) == 2
    ):
        for i, n in enumerate(notes[:3]):
            _tuplet_note(n, 3, (1 if not i else 2) * div // 3, ("start", "stop", "")[i])
        return _replace_block(m, seq, notes)
    return False


def _review_line(row, flat, div, clef, key, read=None):
    bounds = []
    try:
        _symbols(flat, partial=True, boundaries=bounds)
    except Unsupported:
        return []
    mid = len(flat) // 2
    ink = (flat < 175).astype("uint8")
    if not bounds or bounds[-1] >= flat.shape[1]:
        return []
    bounds = [x for i, x in enumerate(bounds) if (not i or x - bounds[i - 1] >= 20)]
    if bounds[0] < 290 and (row[0].find("barline/repeat") is not None or bounds[0] < 170):
        bounds = bounds[1:]
    if not bounds:
        return []
    bass = _recover_bass_line(row, flat, bounds, ink, div, key, read)
    if bass:
        return bass
    crosses = _crossed_barlines(flat)
    offset = sum(all(abs(x - r) > 10 for r in bounds) for x in crosses)
    if offset and (crosses[0] > 465 or len(crosses) != offset):
        return []
    if len(bounds) + offset < len(row) and bounds[-1] < flat.shape[1] - 200:
        profile = ink[mid - 36 : mid + 37, -133:].sum(0)
        if profile.max() >= 49:
            bounds.append(flat.shape[1] - 133 + int(profile.argmax()))
    if len(bounds) > 1 and len(bounds) + offset == len(row) + 1 and bounds[-1] - bounds[-2] < 80:
        bounds.pop()
    if key == 0 and clef == "G2" and len(bounds) >= len(row) - 1:
        end = _pedal_ending(row, flat, ink, bounds, div)
        if end:
            return end
    if len(bounds) + offset != len(row):
        return []
    grace_edits = _grace_texture(row, ink, bounds, div, key, clef)
    if grace_edits:
        return grace_edits
    above = sorted(x for x, num in _brackets(flat) if num == 3)
    below = []
    from symscore.manuscript_repeats import _number

    for x, y, w, h, _ in cv2.connectedComponentsWithStats(ink[mid + 35 :])[2][1:].tolist():
        if x > 175 and 8 <= w <= 24 and 17 <= h < 36:
            y += mid + 35
            patch = cv2.copyMakeBorder(
                flat[y : y + h, x : x + w], 6, 6, 6, 6, cv2.BORDER_CONSTANT, value=255
            )
            if _number(patch) == 3:
                below.append(x + w // 2)
    fill = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (8, 10)))
    heads = sorted(
        (x + w // 2, y + h // 2 - mid)
        for x, y, w, h, area in cv2.connectedComponentsWithStats(fill)[2][1:].tolist()
        if 9 <= w <= 23 and 13 <= h <= 26 and area > 95
    )
    edits = []
    for i, m in enumerate(row):
        if m.find("attributes/clef") is not None:
            clef = m.findtext("attributes/clef/sign") + m.findtext("attributes/clef/line")
        key = int(m.findtext("attributes/key/fifths", str(key)))
        if i < 2 * offset or set(_lengths(m).values()) == {2 * div}:
            continue
        j = i - offset
        l = bounds[j - 1] if j else 140
        r = bounds[j]
        notes = [(x, y) for x, y in heads if l + 10 < x < r - 10]
        digits = sorted(x for x in above + below if l + 14 < x < r - 14)
        if (
            key == 0
            and _triplet_end(m, notes, digits, _double_slash(ink, mid, l, r), div, clef)
            or _upper_ledger(m, ink, l, r, clef, key, div)
        ):
            edits.append(m)
    return edits


def inspect_groups(root, gray, cuts, cancel, read=None):
    systems = _systems(root)
    if len(systems) != len(cuts) or gray.shape[1] != 1800 or len(root.findall("part")) != 1:
        return []
    key = div = 0
    clef = meter = None
    edits = []
    for row, (top, bottom) in zip(systems, cuts, strict=True):
        if cancel and cancel.is_set():
            raise RuntimeError("OMR_CANCELLED")
        if any(m.xpath("attributes/divisions|attributes/time") for m in row[1:]):
            break
        div = int(row[0].findtext("attributes/divisions", str(div)))
        time = row[0].find("attributes/time")
        if time is not None:
            meter = time.findtext("beats"), time.findtext("beat-type")
        if meter == ("2", "4") and div > 0 and any(set(_lengths(m).values()) != {2 * div} for m in row):
            flat = _flatten(gray[max(top - 18, 0) : bottom + 6])
            if flat is not None:
                edits.extend(_review_line(row, flat, div, clef, key, read))
        for m in row:
            if m.find("attributes/clef") is not None:
                clef = m.findtext("attributes/clef/sign") + m.findtext("attributes/clef/line")
            key = int(m.findtext("attributes/key/fifths", str(key)))
    return [int(m.get("number")) for m in edits]


def _ledger_count(ink, x, y):
    """Count the short strokes between a head and the upper staff line."""
    if y >= -39 or x < 18 or x + 19 >= ink.shape[1]:
        return 0
    from symscore.manuscript import _spans

    mid = len(ink) // 2
    start = max(0, mid + y - 7)
    band = ink[start : mid - 41, x - 18 : x + 19]
    return sum(2 <= b - a <= 10 for a, b in _spans(band.sum(1) >= 18))


def _note(degree, kind, duration, key, voice="1", *, chord=False, natural=False):
    note = ET.Element("note")
    if duration == 0:
        ET.SubElement(note, "grace", slash="yes")
    if degree is None:
        ET.SubElement(note, "rest")
    else:
        _set_pitch(note, degree, key, natural)
    if chord:
        note.insert(0, ET.Element("chord"))
    if duration:
        ET.SubElement(note, "duration").text = str(duration)
    ET.SubElement(note, "voice").text = voice
    ET.SubElement(note, "type").text = kind
    if natural:
        ET.SubElement(note, "accidental").text = "natural"
    return note


def _upper_ledger(m, ink, left, right, clef, key, div):
    """Read open spaces over ledger lines separately from heads on them."""
    if (
        clef not in ("C3", "F4", "G2")
        or div % 2
        or right - left < 140
        or m.xpath("note/lyric|note/grace|note/unpitched|note/tie|note/dot|note/time-modification|forward")
    ):
        return False
    center = {"C3": 28, "F4": 22, "G2": 34}[clef]
    mid = len(ink) // 2
    band = ink[:, left + 9 : right - 9]
    blobs = cv2.morphologyEx(band, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 8)))
    heads = sorted(
        (left + 9 + x + w // 2, y + h // 2 - mid)
        for x, y, w, h, z in cv2.connectedComponentsWithStats(blobs)[2][1:].tolist()
        if 9 <= w < 24 and 12 <= h <= 30 and z >= 100
    )
    high = [(x, y) for x, y in heads if y < -38]
    if not high:
        return False

    def dotted(x, y):
        region = ink[max(mid + y - 12, 0) : mid + y + 13, x + 11 : x + 38]
        return any(
            3 <= w <= 10 and 4 <= h <= 12 and 12 <= z <= 85
            for _, _, w, h, z in cv2.connectedComponentsWithStats(region)[2][1:].tolist()
        )

    src = m.findall("note")
    kind = [n.findtext("type") for n in src]
    # A repeated dyad, originally read as two notes and a single one.
    if (
        len(high) == 4
        and kind == ["eighth", "quarter", "quarter", "quarter"]
        and src[0].find("rest") is not None
        and src[2].find("chord") is not None
        and all(n.find("pitch") is not None for n in src[1:])
        and not m.xpath("backup|note/notations/*")
        and _name(src[2]) == _name(src[3])
        and src[2].findtext("accidental") == "natural"
    ):
        a, b = sorted(high[:2], key=lambda v: v[1])
        c, d = sorted(high[2:], key=lambda v: v[1])
        if (
            abs(a[0] - b[0]) > 6
            or abs(c[0] - d[0]) > 6
            or c[0] - a[0] < 65
            or abs(a[1] - c[1]) > 7
            or abs(b[1] - d[1]) > 7
            or not all(_ledger_count(ink, x, y) == 1 for x, y in (a, c))
            or not all(-50 <= y <= -38 for x, y in (b, d))
            or not all(-77 <= y <= -60 for x, y in (a, c))
            or _degree(_name(src[2])) != center + 7
        ):
            return False
        new = [deepcopy(src[0])]
        for k in (1, 2):
            new.append(_note(center + 5, kind[k] if k == 1 else "eighth", div // k, key))
            new.append(
                _note(
                    center + 7, "quarter" if k == 1 else "eighth", div // k, key, chord=True, natural=True
                )
            )
        new[-1].remove(new[-1].find("accidental"))
        return _replace_block(m, src, new)
    # A dotted quarter on the second ledger, followed by an eighth above
    # the first. A ledger misread as a chord cannot have a second onset.
    if (
        len(high) == len(heads) == 2
        and kind == ["quarter", "quarter", "eighth"]
        and src[1].find("chord") is not None
        and not m.xpath("backup|note/accidental|note/notations/*[not(self::slur)]")
        and all(n.find("pitch") is not None for n in src)
    ):
        (x, y), (u, v) = high
        if (
            u - x < 54
            or not dotted(x, y)
            or _ledger_count(ink, x, y) != 2
            or _ledger_count(ink, u, v) != 1
            or not -80 <= y <= -58
            or not -71 <= v <= -54
            or _degree(_name(src[2])) != center + 7
        ):
            return False
        first = deepcopy(src[1])
        first.remove(first.find("chord"))
        _set_pitch(first, center + 8, key)
        first.find("duration").text = str(3 * div // 2)
        first.find("type").addnext(ET.Element("dot"))
        return _replace_block(m, src, [first, deepcopy(src[2])])
    # A sustained lower part and a flagged upbeat with a dotted continuation.
    if (
        len(high) == 1
        and kind == ["eighth", "half"]
        and src[1].findtext("voice") == "2"
        and m.findtext("backup/duration") == str(div // 2)
        and src[0].findtext("stem") == "up"
        and src[1].findtext("duration") == str(2 * div)
        and len(heads) == 2
    ):
        x, y = high[0]
        if (
            heads[0][0] + 35 >= x
            or not dotted(x, y)
            or _ledger_count(ink, x, y) != 2
            or not -82 <= y <= -60
            or src[0].find("pitch") is None
            or abs(_degree(_name(src[0])) - center + round(heads[0][1] / 8.5)) > 1
        ):
            return False
        n = _note(center + 8, "quarter", div * 3 // 2, key)
        ET.SubElement(n, "dot")
        ET.SubElement(n, "stem").text = "up"
        src[0].addnext(n)
        m.find("backup/duration").text = str(2 * div)
        return True
    if (
        len(high) == 2
        and len(heads) == 3
        and kind == ["quarter", "quarter", "quarter", "half"]
        and src[3].find("rest") is not None
        and src[3].findtext("voice") == "3"
        and src[2].findtext("voice") == "2"
        and len(m.findall("backup")) == 2
        and not m.xpath("note/notations/*|note/chord|note/accidental")
        and all(n.find("pitch") is not None for n in src[:3])
    ):
        (x, y), (u, v) = high
        if (
            not -84 <= y <= -62
            or _ledger_count(ink, x, y) != 2
            or not -49 <= v <= -38
            or [_degree(_name(n)) for n in src[:3]] != [center + 8, center + 5, center + 1]
            or not any(abs(a - u) < 26 and t == "low" for a, t in _rest_glyphs(255 - ink * 255))
        ):
            return False
        m.remove(m.findall("backup")[1])
        src[-1].find("voice").text = "2"
        src[-1].find("duration").text = str(div)
        src[-1].find("type").text = "quarter"
        return True
    return False


def _bass_dots(ink):
    """Find the two isolated dots around the fourth line in a bass clef."""
    m = len(ink) // 2
    band = ink[m - 50 : m + 51, :195]
    plain = band * (1 - cv2.morphologyEx(band, cv2.MORPH_OPEN, np.ones((1, 35), np.uint8)))
    dots = [
        (x + w // 2, y + h // 2 - 50)
        for x, y, w, h, z in cv2.connectedComponentsWithStats(plain)[2][1:].tolist()
        if 114 < x < 175 and 2 <= w <= 8 and 4 <= h <= 12 and z > 8
    ]
    return any(
        -33 < y < -17 and -17 < v < 1 and abs(u - x) <= 7 and 9 <= v - y <= 21
        for x, y in dots
        for u, v in dots
    )


def _backup(span):
    b = ET.Element("backup")
    ET.SubElement(b, "duration").text = str(span)
    return b


def _lower_grace(ink, l, r, div, key):
    """Require a cue stem, small head, lower ledger and a separate sustained stem.
    The companion upper voice must show a rest and either a stem or a whole-bar rest.
    """
    m = len(ink) // 2
    crop = ink[:, l + 5 : r - 5]
    if crop.shape[1] < 130 or div <= 0:
        return None

    def parts(h, w):
        mask = cv2.morphologyEx(crop, cv2.MORPH_OPEN, np.ones((h, w), np.uint8))
        return [
            (x + w // 2, y - m, w, z)
            for x, y, w, z, _ in cv2.connectedComponentsWithStats(mask)[2][1:].tolist()
        ]

    stems = [(x, y, y + h) for x, y, w, h in parts(25, 1) if 2 <= w <= 5 and h >= 35]
    strokes = parts(1, 17)
    held = [
        (x, y)
        for x, y, b in stems
        if 36 <= y <= 54
        and b - y >= 53
        and any(abs(x - u) < 12 and 42 <= v <= 58 and 22 <= w <= 39 and h >= 3 for u, v, w, h in strokes)
    ]
    if len(held) != 1:
        return None
    x, y = held[0]
    cue = [(a, b) for a, t, b in stems if 24 <= x - a <= 65 and -12 <= t <= 11 and 38 <= b <= 50]
    if len(cue) != 1:
        return None
    a, b = cue[0]
    if a < 13 or crop[m + b - 7 : m + b + 5, a - 10 : a].sum() < 30:
        return None

    # Identify a natural sign by the staggered endpoints of its two strokes.
    def natural(before, level):
        return any(
            13 <= before - u <= 43
            and 4 <= w - u <= 12
            and 9 <= z - v <= 23
            and abs(v + z0 - 2 * level) < 25
            and z0 > t + 7
            and t - v >= 32
            and z0 - z >= 32
            for u, v, t in stems
            for w, z, z0 in stems
        )

    low_natural = natural(x, 60)
    main_degree = 22 - (7 if y >= 46 and low_natural else 6)
    if (
        y >= 46
        and not low_natural
        and not any(abs(j - x) < 15 and 42 < k < 58 and w > 24 for j, k, w, h in strokes)
    ):
        return None
    # A whole rest above the staff or a quarter rest directly over the held note.
    is_rest = any(x + 18 < u < x + 134 and -65 <= v <= -46 and w >= 32 and h >= 5 for u, v, w, h in strokes)
    top_stems = [(u, z) for u, v, z in stems if u > x + 36 and v <= -53 and -53 <= z <= 0 and z - v >= 41]
    if not is_rest:
        if len(top_stems) != 1:
            return None
        window = crop[m - 52 : m, max(0, x - 45) : x + 21]
        clean = window * (1 - cv2.morphologyEx(window, cv2.MORPH_OPEN, np.ones((1, 27), np.uint8)))
        if clean.sum() < 70:
            return None
        u, z = top_stems[0]
        mask = cv2.morphologyEx(crop, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
        heads = [
            (j + w // 2, k + h // 2 - m)
            for j, k, w, h, count in cv2.connectedComponentsWithStats(mask)[2][1:].tolist()
            if 10 <= w <= 21
            and 13 <= h <= 25
            and count >= 110
            and abs(j + w // 2 - u) <= 10
            and abs(k + h // 2 - m - z) <= 9
        ]
        if len(heads) != 1:
            return None
        _, h_y = heads[0]
        degree = 22 + round(-h_y / 8.5)
        if not 0 <= degree - 22 <= 6:
            return None
        upper = [
            _note(None, "quarter", div, key),
            _note(degree, "quarter", div, key, natural=natural(u, h_y)),
        ]
        ET.SubElement(upper[1], "stem").text = "up"
    else:
        if top_stems:
            return None
        upper = [_note(None, "half", 2 * div, key)]
        upper[0].find("rest").set("measure", "yes")
    grace = _note(22 - round(b / 8.5), "eighth", 0, key, "2")
    main = _note(main_degree, "half", 2 * div, key, "2", natural=low_natural)
    for n, stem, slur in ((grace, "up", "start"), (main, "down", "stop")):
        ET.SubElement(n, "stem").text = stem
        ET.SubElement(ET.SubElement(n, "notations"), "slur", type=slur, number="1")
    return [*upper, _backup(2 * div), grace, main]


def _grace_texture(row, ink, bounds, div, key, clef):
    from symscore.manuscript_patterns import _single_marks

    if len(row) != len(bounds) or abs(key) > 7 or len(row) < 3:
        return []
    if clef != "F4" and not _bass_dots(ink):
        return []
    if any(m.xpath("note/tie|note/lyric|attributes/transpose|attributes/time|barline/repeat") for m in row):
        return []
    slots = {}
    marks = list(_single_marks(255 - ink * 255))
    for i, (l, r) in enumerate(zip([140] + bounds, bounds)):
        if (
            any(l + 42 < x < r - 42 for x in marks)
            and i - 1 in slots
            and row[i].find("note/rest") is not None
        ):
            slots[i] = deepcopy(slots[i - 1])
            continue
        data = _lower_grace(ink, l, r, div, key)
        if data is not None:
            slots[i] = data
    if len(slots) < 2:
        return []
    reset_clef = (
        len(slots) == len(row) and _bass_dots(ink) and row[0].findtext("attributes/clef/sign") == "F"
    )
    # A natural on a high head inside a recurring bass-ostinato is
    # sometimes interpreted as a G clef. Require evidence across the whole line.
    if reset_clef and any(
        m.xpath("attributes/key|direction|note/chord|note/voice[.!='1' and .!='2']")
        or (set(_lengths(m).values()) == {2 * div} and m.find("note/grace") is None)
        for m in row
    ):
        return []
    # Require matching evidence on both sides of a suspected clef change.
    if len(slots) != len(row) and any(
        m.find("attributes/clef") is not None
        and (
            i + 1 not in slots
            or i - 1 not in slots
            or not any(m2.find("note/grace") is not None for m2 in row)
        )
        for i, m in enumerate(row)
        if i
    ):
        return []
    edits = []
    for i, data in slots.items():
        m = row[i]
        if m.xpath("attributes/key|direction|note/chord|note/voice[.!='1' and .!='2']") or (
            set(_lengths(m).values()) == {2 * div} and m.find("note/grace") is None
        ):
            continue
        if not _replace_block(m, m.xpath("note|backup|forward"), data):
            continue
        if i and reset_clef and m.findtext("attributes/clef/sign") == "G":
            clef_node = m.find("attributes/clef")
            attrs = clef_node.getparent()
            attrs.remove(clef_node)
            if not len(attrs):
                m.remove(attrs)
        edits.append(m)
    return edits


def _pedal_ending(row, flat, ink, bounds, div):
    """Read the last sextuplet before a mid-bar return to bass clef."""
    if len(row) < 3 or len(bounds) < 2 or div % 6:
        return []
    for i, m in enumerate(row[1:], 1):
        prior = row[i - 1]
        if (
            len(prior.findall("note/time-modification[actual-notes='6']")) != 6
            or len(prior.findall("note[voice='2']/pitch")) != 1
            or m.findtext("attributes/clef/sign") != "F"
            or m.findtext("attributes/clef/line") != "4"
            or m.xpath("note/grace|note/accidental|backup|forward|note/lyric|direction|attributes/key")
        ):
            continue
        seq = m.findall("note")
        if (
            len(seq) != 9
            or seq[2].getnext() is not m.find("attributes")
            or [n.findtext("type") for n in seq]
            != ["16th", "16th", "quarter", "16th", "eighth", "eighth", "16th", "16th", "16th"]
            or seq[3].find("rest") is None
            or _name(seq[1]) != _name(seq[2])
            or seq[1].find("tie[@type='start']") is None
            or seq[2].find("tie[@type='stop']") is None
            or not all(seq[j].find("chord") is not None for j in (5, 7, 8))
        ):
            continue
        # A parallel stem on the lower ledger distinguishes the short bass
        # continuation from the repeated beat on the previous bar.
        j = len(bounds) - len(row) + i
        if not 0 < j < len(bounds):
            continue
        l, r = bounds[j - 1 : j + 1]
        mid = len(ink) // 2
        mask = cv2.morphologyEx(
            ink[:, l:r], cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
        )
        heads = sorted(
            (l + x + w // 2, y + h // 2 - mid)
            for x, y, w, h, a in cv2.connectedComponentsWithStats(mask)[2][1:].tolist()
            if 9 <= w <= 21 and 13 <= h <= 23 and a >= 100
        )
        sixes = [x for x, num in _brackets(flat) if num == 6]
        if (
            len(heads) != 8
            or not (
                any(l < x < heads[3][0] + 16 for x in sixes)
                or (
                    i >= 2
                    and len([x for x in sixes if x < l]) >= 2
                    and len(row[i - 2].findall("note/time-modification[actual-notes='6']")) == 6
                )
            )
            or abs(heads[0][0] - heads[1][0]) > 8
            or heads[4][0] - heads[3][0] < 100
        ):
            continue
        bass = prior.find("note[voice='2']")
        low = max(heads[:2], key=lambda a: a[1])
        if abs(34 - round(low[1] / 8.5) - _degree(_name(bass))) > 1 or not all(
            abs(34 - round(y / 8.5) - _degree(_name(n))) <= 1
            for (_, y), n in zip([min(heads[:2], key=lambda a: a[1]), *heads[2:4]], seq[:3])
        ):
            continue
        dyads = [sorted(_named(22 - round(y / 8.5)) for x, y in pair) for pair in (heads[4:6], heads[6:8])]
        if (
            dyads[0] != sorted(_name(n) for n in seq[4:6])
            or dyads[1] != sorted(_name(n) for n in seq[7:])
            or _name(seq[6]) in dyads[1]
        ):
            continue
        for k, n in enumerate(seq[:3]):
            _tuplet_note(n, 6, (1, 1, 4)[k] * div // 6, ("start", "", "stop")[k])
            stem = ET.Element("stem")
            stem.text = "up"
            n.find("time-modification").addnext(stem)
        # Move beam/slur metadata from the extra head to the confirmed chord.
        _set_pitch(seq[6], _degree(_name(seq[7])), 0)
        m.remove(seq[7])
        m.append(_backup(2 * div))
        held = _note(_degree(_name(bass)), "quarter", div, 0, "2")
        ET.SubElement(held, "stem").text = "down"
        m.extend([held, _note(None, "quarter", div, 0, "2")])
        return [m]
    return []


def _staves(ink):
    m = len(ink) // 2
    stems = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((27, 1), np.uint8))
    verts = sorted(
        (x + w // 2, y - m, y - m + h)
        for x, y, w, h, z in cv2.connectedComponentsWithStats(stems)[2][1:].tolist()
        if w >= 2 and 36 <= h <= 86
    )
    fill = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    heads = sorted(
        (x + w // 2, y + h // 2 - m, h)
        for x, y, w, h, area in cv2.connectedComponentsWithStats(fill)[2][1:].tolist()
        if 9 <= w <= 23 and 13 <= h <= 36 and area > 95
    )
    return verts, heads


def _clusters(ink, geometry, l, r):
    verts, heads = geometry
    cluster = []
    for x, y, h in heads:
        if not l + 8 < x < r - 10 or abs(y) > 88:
            continue
        if not cluster or x - cluster[-1][0][0] > 13:
            cluster.append([])
        ends = [y] if h < 28 else [y - h // 4, y + h // 4]
        for v in ends:
            up = any(-5 <= a - x <= 13 and abs(b - v) < 12 and u < v - 32 for a, u, b in verts)
            down = any(-12 <= a - x <= 10 and abs(u - v) < 12 and b > v + 32 for a, u, b in verts)
            cluster[-1].append((x, v, up, down))
    return cluster


def _bass_pitch(ink, x, y):
    step = round(-y / 8.5)
    if abs(step) >= 5:
        if y > 0:
            count = _ledger_count(np.flipud(ink), x, -y)
        else:
            count = _ledger_count(ink, x, y)
        if abs(step) >= 6 and not count:
            step = 5 if y < 0 else -5
        elif count:
            band = ink if y < 0 else np.flipud(ink)
            m = len(ink) // 2
            profile = band[m - abs(y) - 7 : m - 41, x - 18 : x + 19].sum(1)
            strokes = np.flatnonzero(profile >= 18)
            if not len(strokes):
                return None
            step = (4 + count * 2 + int(strokes[0] >= 12)) * (1 if y < 0 else -1)
    return 22 + step


def _divisi_shape(cols):
    """Assign stems to parts in a homophonic or two-against-one passage.
    One unit is an eighth. The lower voice may share an onset with the upper.
    """
    lengths = [len(c) for c in cols]
    if len(cols) not in (2, 3, 4) or max(lengths) > 2:
        return None
    if any(
        len(c) == 2 and not (min(c, key=lambda a: a[1])[2] and max(c, key=lambda a: a[1])[3]) for c in cols
    ):
        return None
    if lengths == [2, 2]:
        return [(0, 2), (1, 2)], [(0, 2), (1, 2)]
    if lengths == [2, 1, 2] and cols[1][0][2]:
        return [(0, 1), (1, 1), (2, 2)], [(0, 2), (2, 2)]
    if lengths in ([2, 1, 1], [2, 1, 1, 1]) and not any(c[0][3] for c in cols[1:]):
        return [(i, 1 if i < 2 or len(cols) == 4 else 2) for i in range(len(cols))], [(0, 2), (None, 2)]
    if lengths == [1, 2, 1, 1] and cols[0][0][3] and cols[2][0][2] and cols[3][0][2]:
        return [(None, 1), (1, 1), (2, 1), (3, 1)], [(0, 1), (1, 3)]
    if lengths == [2, 1, 1, 1] and all(c[0][2] for c in cols[1:]) and all(c[0][3] for c in cols[2:]):
        return [(i, 1) for i in range(4)], [(0, 2), (2, 1), (3, 1)]
    if lengths == [2, 1, 2, 1] and not cols[1][0][2] and not cols[-1][0][2]:
        return [(0, 2), (2, 2)], [(i, 1) for i in range(4)]
    if lengths == [1, 1, 2, 2] and cols[0][0][2] and cols[1][0][2]:
        return [(i, 1) for i in range(4)], [(0, 2), (2, 1), (3, 1)]
    if lengths == [2] * 4:
        return [(i, 1) for i in range(4)], [(i, 1) for i in range(4)]
    return None


def _bass_pair(ink, cols, div, fifths, candidates):
    from collections import Counter

    shape = _divisi_shape(cols)
    if not shape:
        return None

    def voice(bar, num):
        return [
            n for n in bar.findall("note") if n.findtext("voice", "1") == num and n.find("chord") is None
        ]

    result = []
    for index, pattern in enumerate(shape):
        num = str(index + 1)
        if index:
            result.append(_backup(2 * div))
        reads = [voice(m, num) for m in candidates]
        # Dotted quarters in either part change the next onset in both.
        if (
            len(cols) == 2
            and len(pattern) == 2
            and sum(len(a) == 2 and a[0].find("dot") is not None for a in reads) >= 2
        ):
            pattern = [(0, 3), (1, 1)]
        for j, (slot, units) in enumerate(pattern):
            degree = None
            if slot is not None:
                x, y, *_ = sorted(cols[slot], key=lambda a: a[1])[0 if index == 0 else -1]
                degree = _bass_pitch(ink, x, y)
                if degree is None:
                    return None
                agreed = Counter(
                    (_name(a[j]), a[j].findtext("pitch/alter", "0"))
                    for a in reads
                    if len(a) == len(pattern) and a[j].find("pitch") is not None
                )
                if agreed:
                    (spelling, alt), count = agreed.most_common(1)[0]
                    if (
                        count >= 2
                        and abs(_degree(spelling) - degree) <= 1
                        and count * 2 > len(candidates)
                        and abs(y) >= 40
                        and _ledger_count(ink, x, y) < 2
                    ):
                        degree = _degree(spelling)
            n = _note(degree, "quarter" if units > 1 else "eighth", units * div // 2, fifths, num)
            if units == 3:
                ET.SubElement(n, "dot")
            if degree is not None:
                if (
                    fifths == 0
                    and agreed
                    and count >= 2
                    and spelling == _named(degree)
                    and alt in ("1", "-1")
                ):
                    pitch = n.find("pitch")
                    pitch.insert(1, ET.Element("alter"))
                    pitch.find("alter").text = alt
                    ET.SubElement(n, "accidental").text = "sharp" if alt == "1" else "flat"
                ET.SubElement(n, "stem").text = "up" if not index else "down"
            result.append(n)
    return result


def _recover_bass_line(row, flat, bounds, ink, div, key, read):
    """Verify a suspected clef error with independent strip readings and visible stems."""
    if (
        not read
        or div % 2
        or len(row) < 4
        or not _bass_dots(ink)
        or row[0].findtext("attributes/clef/sign") not in ("G", "C")
        or sum(any(t != 2 * div for t in _lengths(m).values()) for m in row) < 2
        or any(
            m.xpath("attributes/clef|attributes/time|attributes/key|attributes/transpose") for m in row[1:]
        )
        or any(
            m.xpath("note/lyric|note/grace|barline|note/time-modification|attributes/measure-style")
            for m in row
        )
    ):
        return []
    bounds = list(bounds)
    mid = len(ink) // 2
    if len(bounds) == len(row) - 1 and bounds[0] > 520:
        from symscore.manuscript import _spans

        lines = [
            (a + b) // 2
            for a, b in _spans(ink[mid - 34 : mid + 35].sum(0) >= 59)
            if 300 < a < bounds[0] - 134
        ]
        if len(lines) == 1:
            bounds.insert(0, lines[0])
    if len(bounds) != len(row):
        return []
    cross = _crossed_barlines(flat)
    repeat = [i for i, r in enumerate(bounds) if any(abs(x - r) <= 5 for x in cross)]
    if len(repeat) != len(cross) or any(i < 2 or i >= len(row) - 1 for i in repeat):
        return []
    results = []
    windows = [
        (28, -19, 55, -46),
        (10, -4, 57, -42),
        (22, -14, 50, -30),
        (0, -10, 54, -33),
        (10, -2, 70, -60),
    ]
    if not repeat:
        windows.extend([(0, -1, 16, -10), (20, -11, 26, -38)])
    for top, bottom, left, right in windows:
        trial = read(flat[top:bottom, left:right], ("2", "4"))
        measures = trial.findall("part/measure")
        if len(measures) + len(repeat) == len(row) and measures[0].findtext("attributes/clef/sign") == "F":
            results.append(measures)
    if len(results) < 3:
        return []
    from collections import Counter

    geometry = _staves(ink)
    new = []
    for i, (l, r) in enumerate(zip([175] + bounds, bounds)):
        cols = _clusters(ink, geometry, l, r)
        if i in repeat or i - 1 in repeat:
            if cols:
                return []
            new.append((deepcopy(new[i - 2][0]), None))
            continue
        candidates = [system[i - sum(j < i for j in repeat)] for system in results]
        votes = Counter(m.findtext("attributes/key/fifths") for m in candidates)
        value, count = votes.most_common(1)[0]
        if count * 2 <= len(candidates):
            return []
        if value is not None:
            key = int(value)
        if abs(key) > 7:
            return []
        data = _bass_pair(ink, cols, div, key, candidates)
        if not data:
            return []
        # Check the upper sequence against the independent model readings.
        match = 0
        for alt in candidates:
            known = [
                _name(n)
                for n in alt.findall("note")
                if n.findtext("voice", "1") == "1" and n.find("chord") is None
            ]
            predicted = [_name(n) for n in data if n.tag == "note" and n.findtext("voice") == "1"]
            if sum(a == b for a, b in zip(known, predicted)) >= len(predicted) * 0.66:
                match += 1
        if match < 2:
            return []
        if row[i].xpath("note/tie"):
            for voice in ("1", "2"):
                old = [n for n in row[i].findall("note") if n.findtext("voice") == voice]
                if not any(n.findall("tie") for n in old):
                    continue
                updated = [n for n in data if n.findtext("voice") == voice]
                if (
                    len(updated) != len(old)
                    or len(old) != 2
                    or _name(old[0]) != _name(old[1])
                    or _name(updated[0]) != _name(updated[1])
                    or old[0].find("tie[@type='start']") is None
                    or old[1].find("tie[@type='stop']") is None
                ):
                    return []
                for prev, note in zip(old, updated):
                    note.find("duration").addnext(deepcopy(prev.find("tie")))
                    if prev.find("notations/tied") is not None:
                        ET.SubElement(note, "notations").append(deepcopy(prev.find("notations/tied")))
        new.append((data, value))
    if not new or len(new) != len(row):
        return []
    for i, (m, (data, fifths)) in enumerate(zip(row, new, strict=True)):
        if not i:
            m.find("attributes/clef/sign").text = "F"
            m.find("attributes/clef/line").text = "4"
        elif fifths is not None:
            attr = ET.Element("attributes")
            ET.SubElement(ET.SubElement(attr, "key"), "fifths").text = fifths
            m.insert(0, attr)
        for el in m.xpath("note|backup|forward"):
            m.remove(el)
        m.extend(data)
    return row


def _stack_above_staff(ink, left, right):
    """Return the ledger numbers of open heads on a single long stem."""
    from symscore.manuscript import _spans

    mid = len(ink) // 2
    if right - left < 100 or mid < 150:
        return ()
    patch = ink[:, left + 12 : right - 12]
    stems = cv2.morphologyEx(patch, cv2.MORPH_OPEN, np.ones((60, 1), np.uint8))
    shafts = [
        (x + w // 2, y)
        for x, y, w, h, _ in cv2.connectedComponentsWithStats(stems)[2][1:].tolist()
        if 2 <= w <= 6 and y < mid - 88 and mid - 24 <= y + h <= mid + 32
    ]
    if len(shafts) != 1:
        return ()
    x, top = shafts[0]
    if x < 24 or x + 24 >= patch.shape[1] or top < 15:
        return ()
    column = patch[:, x - 24 : x + 23]
    strokes = [
        (a + b - 1) / 2
        for a, b in _spans(column.sum(1) >= 18)
        if top - 5 <= a < mid - 40 and 3 <= b - a <= 9
    ]
    if (
        not 3 <= len(strokes) <= 7
        or not 43 <= mid - strokes[-1] <= 61
        or any(not 12 <= b - a <= 26 for a, b in pairwise(strokes))
    ):
        return ()
    holes = [
        y + h / 2
        for u, y, w, h, size in cv2.connectedComponentsWithStats(1 - column)[2][1:].tolist()
        if 4 <= w <= 16
        and 4 <= h <= 14
        and 20 <= size <= 120
        and abs(u + w / 2 - 24) < 11
        and top - 12 <= y <= mid - 40
    ]
    levels = tuple(i for i, y in enumerate(reversed(strokes), 1) if any(4 <= y - v <= 12 for v in holes))
    if len(levels) < 2 or levels[-1] != len(strokes) or len(levels) != len(holes):
        return ()
    return levels


def ledger_rests(root, gray, cuts):
    """Check consecutive long rests for clipped high chords on adjacent bars.
    Require matching stacks on the same ledgers in both bars, bounded by staff lines.
    """
    rows = _systems(root)
    if len(rows) != len(cuts) or gray.shape[1] != 1800 or len(root.findall("part")) != 1:
        return []
    edits = []
    div = 0
    meter = clef = None
    fifths = None
    for row, (top, bottom) in zip(rows, cuts, strict=True):
        possible = []
        for i, m in enumerate(row):
            div = int(m.findtext("attributes/divisions", str(div)))
            if m.find("attributes/time") is not None:
                meter = m.findtext("attributes/time/beats"), m.findtext("attributes/time/beat-type")
            if m.find("attributes/clef") is not None:
                clef = m.findtext("attributes/clef/sign") + m.findtext("attributes/clef/line")
            if m.find("attributes/key") is not None:
                fifths = int(m.findtext("attributes/key/fifths", "0"))
            if (
                meter == ("2", "4")
                and div > 0
                and clef == "G2"
                and fifths == 0
                and len(m.findall("note")) == 1
                and m.findtext("note/type") == "half"
                and m.find("note/rest") is not None
                and m.findtext("note/duration") == str(2 * div)
                and not m.xpath("attributes|direction|note/notations/*|barline/repeat|backup|forward")
            ):
                possible.append(i)
        if len(possible) < 2 or top < 71 or bottom + 59 > len(gray):
            continue
        normal = _flatten(gray[top - 18 : bottom + 6])
        padded = _flatten(gray[top - 71 : bottom + 59])
        if normal is None or padded is None:
            continue
        bounds = []
        try:
            _symbols(normal, partial=True, boundaries=bounds)
        except Unsupported:
            continue
        bounds = [x for i, x in enumerate(bounds) if not i or x - bounds[i - 1] > 20]
        if len(bounds) != len(row):
            continue
        ink = (padded < 175).astype("uint8")
        stacks = {i: _stack_above_staff(ink, bounds[i - 1], bounds[i]) for i in possible if i}
        for i, levels in stacks.items():
            if not levels or levels not in (stacks.get(i - 1), stacks.get(i + 1)):
                continue
            rest = row[i].find("note")
            for j, ledger in enumerate(levels):
                note = deepcopy(rest)
                _set_pitch(note, 34 + 4 + ledger * 2, 0)
                if j:
                    note.insert(0, ET.Element("chord"))
                rest.addprevious(note)
            row[i].remove(rest)
            edits.append(int(row[i].get("number")))
    return edits


def _small_head(ink, left, right):
    """Find one small note with its own short upward stem, away from main heads."""
    mid = len(ink) // 2
    if mid < 80:
        return None
    field = ink[mid - 80 : mid + 36, left:right]
    if field.shape[1] < 20:
        return None
    stems = cv2.morphologyEx(
        cv2.dilate(field, np.ones((1, 3), np.uint8)), cv2.MORPH_OPEN, np.ones((19, 1), np.uint8)
    )
    dots = cv2.morphologyEx(field, cv2.MORPH_OPEN, np.ones((6, 5), np.uint8))
    matches = []
    for x, y, w, h, _ in cv2.connectedComponentsWithStats(dots)[2][1:].tolist():
        if not (5 <= w <= 11 and 6 <= h <= 12 and 2 <= x < len(field[0]) - w - 2):
            continue
        if any(
            0 <= u - x <= 10 and 1 <= a <= 7 and 29 <= b <= 55 and abs(y + h // 2 - v - b) <= 7
            for u, v, a, b, _ in cv2.connectedComponentsWithStats(stems)[2][1:].tolist()
        ):
            matches.append((x + left + w // 2, y - 80 + h // 2))
    return matches[0] if len(matches) == 1 else None


def _grace_as_clef(row, ink, bounds, key):
    """Reject a mid-voice clef only with paired bass figures and matching stems."""
    if len(row) != len(bounds) or len(row) < 4 or abs(key) > 7:
        return []
    geo = _staves(ink)
    for i in range(1, len(row) - 2):
        bar = row[i]
        clef = bar.find("attributes/clef")
        if clef is None or clef.findtext("sign") != "G" or clef.findtext("line") != "2":
            continue
        attrs = clef.getparent()
        before, after = attrs.getprevious(), attrs.getnext()
        if (
            len(attrs) != 1
            or before is None
            or after is None
            or before.tag != "backup"
            or after.tag != "backup"
            or bar.xpath("note/chord|note/accidental|note/lyric|note/grace|note/tie|forward")
        ):
            continue
        if any(m.xpath("attributes/clef|attributes/key|note/accidental|note/tie") for m in row[i + 1 :]):
            continue
        # Both neighboring grace figures must already agree with the bass staff.
        if not all(
            row[j].find("note[voice='2']/grace") is not None
            and row[j].findtext("note[voice='2']/pitch/octave") == "2"
            for j in (i - 1, i + 1)
        ):
            continue
        if len(row[i + 2 :]) != 1:
            continue
        tail = row[-1].findall("note")
        if len(tail) != 2 or tail[0].find("grace") is None or tail[1].findtext("type") != "half":
            continue
        small = _small_head(ink, bounds[-2] + 10, bounds[-1] - 12)
        if not small or not all(_name(n) for n in tail):
            continue
        if _degree(_name(tail[0])) != 34 - round(small[1] / 8.5):
            continue
        last_stems = [y for x, y, z in geo[0] if small[0] + 12 < x < bounds[-1] - 12 and z - y > 53]
        if len(last_stems) != 1 or abs(last_stems[0] + 8.5 * (_degree(_name(tail[1])) - 34) + 8) > 6:
            continue
        lower = bar.findall("note[voice='2']")
        cols = _clusters(ink, geo, bounds[i - 1], bounds[i])
        if not lower or len(lower) != len(cols) or any(len(c) != 1 or not c[0][3] for c in cols):
            continue
        if not all(_name(n) for n in lower):
            continue
        offset = [_degree(_name(n)) + round(c[0][1] / 8.5) for c, n in zip(cols, lower, strict=True)]
        split = next((j for j, k in enumerate(offset) if k != 22), len(offset))
        if not 1 <= split < len(offset) or any(k != 34 for k in offset[split:]):
            continue
        if sum(int(n.findtext("duration")) for n in lower[split:]) != int(before.findtext("duration")):
            continue
        grace = _small_head(ink, cols[split - 1][0][0] + 8, cols[split][0][0] - 8)
        if not grace:
            continue
        before.find("duration").text = str(
            int(before.findtext("duration")) + int(after.findtext("duration"))
        )
        bar.remove(attrs)
        bar.remove(after)
        for n in lower[split:] + tail:
            _set_pitch(n, _degree(_name(n)) - 12, key)
        lower[split].addprevious(_note(22 - round(grace[1] / 8.5), "eighth", 0, key, "2"))
        return [bar, row[-1]]
    return []


def check_grace_clefs(root, gray, cuts):
    rows = _systems(root)
    if len(rows) != len(cuts) or gray.shape[1] != 1800:
        return []
    edits = []
    key = clef = None
    for index, (row, (top, bottom)) in enumerate(zip(rows, cuts, strict=True)):
        if (
            clef == "F4"
            and key is not None
            and index + 1 < len(rows)
            and rows[index + 1][0].findtext("attributes/clef/sign") == "F"
            and not any(m.find("attributes/key") is not None for m in row)
            and sum(len(m.findall("attributes/clef")) for m in row) == 1
        ):
            flat = _flatten(gray[top:bottom])
            if flat is not None:
                bounds = []
                try:
                    _symbols(flat, partial=True, boundaries=bounds)
                except Unsupported:
                    bounds = []
                corrected = _grace_as_clef(row, (flat < 175).astype("uint8"), bounds, key)
                edits.extend(int(m.get("number")) for m in corrected)
        for m in row:
            if m.find("attributes/key/fifths") is not None:
                key = int(m.findtext("attributes/key/fifths"))
            if m.find("attributes/clef") is not None:
                clef = m.findtext("attributes/clef/sign") + m.findtext("attributes/clef/line")
    return edits


def _thirds_on_ledger(ink):
    """Distinguish paired heads in the spaces around one ledger from a
    single head through that ledger. Return the lower diatonic offset."""
    mid = len(ink) // 2
    if mid < 104:
        return []
    patch = ink[mid - 95 : mid - 37]
    strokes = cv2.morphologyEx(patch, cv2.MORPH_OPEN, np.ones((1, 23), np.uint8))
    dyads = []
    for x, y, w, h, _ in cv2.connectedComponentsWithStats(strokes)[2][1:].tolist():
        if not 27 <= w <= 45 or not 3 <= h <= 9:
            continue
        u = x + w // 2
        v = mid - 95 + y + h // 2
        if not 46 <= mid - v <= 65 or u < 30 or u + 26 >= ink.shape[1]:
            continue
        if ink[v + 12 : v + 56, u - 6 : u + 14].sum(0).max() < 39:
            continue
        band = ink[v - 35 : v + 29, u - 12 : u + 12]
        if len(band) != 64 or band[:9].sum(1).max() > 6:
            continue
        if ink[v - 32 : v - 5, u - 22 : u + 23].sum(1).max() > 23:
            continue
        # The thick horizontal line and noteheads produce very different
        # cross sections above the center of the ledger.
        above = band[12:25].sum(1)
        below = band[45:54].sum(1)
        if (above >= 7).sum() >= 8 and (below >= 7).sum() >= 6:
            dyads.append((u, 5))
        elif (
            (above >= 6).sum() <= 1
            and band[28:33].sum(1).max() >= 9
            and (band[52:61].sum(1) >= 9).sum() >= 6
        ):
            dyads.append((u, 4))
    return sorted(dyads)


def verify_ledger_thirds(root, gray, cuts):
    """Require both repeated head geometry and an independent pitch reading.
    Keep any slurs on the original chord, even when a duplicate head is removed.
    """
    from symscore.manuscript import _chords

    rows = _systems(root)
    if len(rows) != len(cuts) or gray.shape[1] != 1800:
        return []
    clef = key = None
    edits = []
    for row, (top, bottom) in zip(rows, cuts, strict=True):
        flat = _flatten(gray[max(0, top - 18) : bottom + 6])
        bounds = []
        if flat is not None:
            try:
                _symbols(flat, partial=True, boundaries=bounds)
            except Unsupported:
                bounds = []
        bounds = [x for i, x in enumerate(bounds) if i == 0 or x - bounds[i - 1] > 20]
        usable = bool(bounds) and len(bounds) == len(row) and bounds[-1] > gray.shape[1] * 0.85
        if usable:
            ink = (flat < 175).astype("uint8")
            marks = _thirds_on_ledger(ink)
        for i, m in enumerate(row):
            if m.find("attributes/clef") is not None:
                clef = m.findtext("attributes/clef/sign") + m.findtext("attributes/clef/line")
            key = m.findtext("attributes/key/fifths", key)
            if not usable or clef != "G2" or key is None or abs(int(key)) > 7:
                continue
            if m.xpath(
                "backup|forward|note/lyric|note/grace|note/rest|note/dot|note/tie|note/accidental|note/time-modification|note/notations/*[not(self::slur)]|note/voice[.!='1']"
            ):
                continue
            left = bounds[i - 1] if i else 150
            right = bounds[i]
            positions = [(x, h) for x, h in marks if left + 30 < x < right - 30]
            if not positions:
                continue
            groups = _chords(m)
            if len(groups) == 1 and len(groups[0]) == 1 and len(positions) == 1 and positions[0][1] == 5:
                n = groups[0][0]
                if n.findtext("type") != "half" or _name(n) != "A5" or n.find("notations") is not None:
                    continue
                # Do not split a lone reading unless the same line contains
                # another physical pair explicitly encoded as that dyad.
                if not any(
                    j != i
                    and [o.findtext("type") for o in bar.findall("note")] == ["half", "half"]
                    and bar.find("note/chord") is not None
                    and {_name(o) for o in bar.findall("note")} == {"G5", "B5"}
                    and any(
                        (bounds[j - 1] if j else 150) + 30 < x < bounds[j] - 30 and h == 5 for x, h in marks
                    )
                    for j, bar in enumerate(row)
                ):
                    continue
                extra = deepcopy(n)
                extra.insert(0, ET.Element("chord"))
                _set_pitch(n, 39, int(key))
                _set_pitch(extra, 41, int(key))
                n.addnext(extra)
                edits.append(int(m.get("number")))
                continue
            if (
                len(groups) != 2
                or len(positions) > 2
                or any(len(g) < 2 for g in groups)
                or not all(n.findtext("type") == "quarter" and _name(n) for g in groups for n in g)
            ):
                continue
            if len(positions) == 1 and (
                len(groups[1]) != 2 or max(_degree(_name(n)) for n in groups[1]) > 39
            ):
                continue
            if len(positions) == 1:
                # Do not assign a mark over the second beat to the first.
                # Require an independent lower dyad further to the right.
                other = _clusters(ink, _staves(ink), positions[0][0] + 36, right)
                if not any(len(col) == 2 and any(head[3] for head in col) for col in other):
                    continue
            for group, (_, base) in zip(groups, positions, strict=False):
                if len(group) < 3:
                    continue
                low = 34 + base
                actual = {_degree(_name(n)) for n in group}
                if low + 2 not in actual or not actual.issubset(set(range(low, low + 6))):
                    continue
                if len({n.findtext("duration") for n in group}) != 1:
                    continue
                retained = group[:2]
                for n in group[2:]:
                    for slur in n.findall("notations/slur"):
                        target = retained[1].find("notations")
                        if target is None:
                            target = ET.SubElement(retained[1], "notations")
                        target.append(slur)
                    m.remove(n)
                for n, pitch in zip(retained, [low, low + 2], strict=True):
                    _set_pitch(n, pitch, int(key))
                edits.append(int(m.get("number")))
    return sorted(set(edits))
