"""Cross-check temporary key changes against strokes on the original staff."""

from itertools import pairwise

import cv2
import numpy as np
from lxml import etree as ET

from symscore.manuscript import Unsupported, _symbols
from symscore.manuscript_groups import _clusters, _degree, _name, _set_pitch, _staves
from symscore.manuscript_review import _flatten, _systems


def _verticals(ink):
    mid = len(ink) // 2
    bars = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((27, 1), np.uint8))
    return sorted(
        (x + w // 2, y - mid, y + h - mid)
        for x, y, w, h, _ in cv2.connectedComponentsWithStats(bars)[2][1:].tolist()
        if 1 <= w <= 5 and 34 <= h <= 90 and -82 <= y - mid < 15
    )


def _sharp_pairs(verts):
    # Two nearly vertical stems. Closely written sharps at different
    # staff positions may share a single connected stroke.
    for (x, y, b), (u, v, c) in pairwise(verts):
        if not 4 <= u - x <= 11:
            continue
        if b - y > 63 and c - v <= 60:
            yield x, u, (v + c) / 2 + 3
        elif c - v > 63 and b - y <= 60:
            yield x, u, (y + b) / 2 - 3
        elif max(b - y, c - v) <= 60 and 1 <= y - v <= 17 and abs(b - c) < 20:
            yield x, u, (y + b + v + c) / 4


def _sharp_run(verts, count, clef):
    if not 1 <= count <= 5 or clef not in ("G2", "F4", "C3"):
        return None
    height = {"G2": -34, "F4": -17, "C3": -25.5}[clef]
    targets = [height + n * 8.5 for n in (0, 3, -2, 1, 4)][:count]
    pairs = list(_sharp_pairs(verts))
    groups = []
    for first in pairs:
        if abs(first[2] - height) > 8:
            continue
        group = [first]
        for y in targets[1:]:
            candidates = [s for s in pairs if 0 <= s[0] - group[-1][1] <= 16 and abs(s[2] - y) < 12]
            if len(candidates) != 1:
                break
            group.append(candidates[0])
        if len(group) == count:
            groups.append(group)
    return groups[0] if len(groups) == 1 else None


def _rewrite_key(bars, old, new):
    """Retain explicit accidentals, ties and notes altered independently of the key."""
    changed = set("FCGDAEB"[min(old, new) : max(old, new)])
    for m in bars:
        for n in m.findall("note"):
            p = n.find("pitch")
            if p is None or p.findtext("step") not in changed:
                continue
            if n.find("accidental") is not None or n.find("tie") is not None:
                continue
            current = p.findtext("alter", "0")
            if current != str(int(old > new)):
                continue
            if old > new:
                p.remove(p.find("alter"))
            else:
                p.insert(1, ET.Element("alter"))
                p.find("alter").text = "1"
    bars[0].find("attributes/key/fifths").text = str(new)


def _local_accidental(bars, ink, clef):
    """A sharp attached to a chord after a single barline can be local.
    Require a visible pair at the matching height, close to that note,
    and confirmation from the following unaltered system.
    """
    if bars[0].find("barline") is not None or len(bars) < 2:
        return False
    note = bars[0].find("note")
    if (
        note is None
        or note.findtext("pitch/step") != "F"
        or note.findtext("pitch/alter") != "1"
        or note.find("accidental") is not None
        or note.find("type") is None
        or note.find("tie") is not None
    ):
        return False
    if not any(m.find("note/pitch[step='F']") is not None for m in bars[1:]):
        return False
    pos = {"G2": 34, "F4": 22, "C3": 28}.get(clef)
    if pos is None:
        return False
    height = (pos - int(note.findtext("pitch/octave")) * 7 - 3) * 8.5
    # Work backwards from the right margin, independent of false barlines
    # in preceding chords. Require continuous vertical rules at both ends.
    mid = len(ink) // 2
    mask = cv2.dilate(ink[mid - 32 : mid + 33], np.ones((1, 4), np.uint8)).mean(0) > 0.96
    lines = np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)
    if len(lines) < len(bars) + 1:
        return False
    left = lines[-len(bars) - 1][1]
    right = lines[-len(bars)][0]
    if right - left < 100 or lines[-1, 0] < ink.shape[1] * 0.8:
        return False
    stems = [s for s in _verticals(ink) if left + 5 < s[0] < right - 5]
    if len(stems) != 3:
        return False
    pair = list(_sharp_pairs(stems[:2]))
    if not pair or abs(pair[0][2] - height) > 7 or not 12 < stems[2][0] - pair[0][1] < 46:
        return False
    if any(m.find("attributes/key") is not None for m in bars[1:]):
        return False
    kind = note.find("type")
    note.insert(note.index(kind) + 1 + len(note.findall("dot")), ET.Element("accidental"))
    note.find("accidental").text = "sharp"
    _rewrite_key(bars, 1, 0)
    attr = bars[0].find("attributes")
    attr.remove(attr.find("key"))
    if not len(attr):
        bars[0].remove(attr)
    return True


def _split_after_signature(bar, ink, end, right, events):
    """Check for a false extra voice caused by a sharp touching a long note.
    Require a hollow head with an up-stem and an independently matching
    down-stem melody, leaving no other heads after the key signature.
    """
    notes = bar.findall("note")
    if (
        len(notes) < 5
        or len(bar.findall("backup")) != 2
        or bar.xpath("note/chord|note/tie|note/lyric|note/grace|forward")
    ):
        return
    first, last = notes[0], notes[-1]
    if (
        first.findtext("type") != "half"
        or last.findtext("type") != "half"
        or first.findtext("stem") != "down"
        or last.findtext("stem") != "up"
        or last.findtext("accidental") != "natural"
        or first.find("notations") is not None
        or not _name(first)
        or not _name(last)
    ):
        return
    melody = notes[1:-1]
    if any(n.findtext("stem") != "down" or n.findtext("voice") != "2" for n in melody):
        return
    length = int(last.findtext("duration"))
    if (
        int(first.findtext("duration")) != length
        or sum(int(n.findtext("duration")) for n in melody) != length
    ):
        return
    if any(int(b.text) != length for b in bar.findall("backup/duration")):
        return
    visible = [e for e in events if not e.kind]
    if [v.pitches for v in visible] != [(_name(n),) for n in melody]:
        return
    if any(
        v.duration * length != int(n.findtext("duration")) * 16
        for v, n in zip(visible, melody, strict=True)
    ):
        return
    geo = _staves(ink)
    cols = _clusters(ink, geo, end, right)
    if len(cols) != len(melody) or any(
        len(c) != 1 or abs(c[0][1] - (34 - _degree(_name(n))) * 8.5) > 5
        for c, n in zip(cols, melody, strict=True)
    ):
        return
    # The head at the end of the upper stem must have an open interior
    # surrounded by dark ink. Reject a separate down-stem on the left.
    y = round((34 - _degree(_name(last))) * 8.5)
    stems = [x for x, a, b in geo[0] if end + 10 < x < cols[0][0][0] and abs(b - y) < 8 and a < y - 40]
    if len(stems) != 1 or any(end < x < cols[0][0][0] - 3 and b > y + 30 for x, a, b in geo[0]):
        return
    x = stems[0]
    mid = len(ink) // 2 + y
    if mid < 16 or mid + 16 >= len(ink):
        return
    field = ink[mid - 11 : mid + 12, x - 20 : x + 1]
    if field[:7, 6:16].sum() < 15 or field[6:11, 9:14].sum() > 10 or field[9:18, :7].sum() < 12:
        return
    if abs(_degree(_name(first)) - _degree(_name(last))) <= 2:
        return
    last.find("voice").text = first.findtext("voice", "1")
    last.remove(last.find("accidental"))
    _set_pitch(last, _degree(_name(last)), int(bar.findtext("attributes/key/fifths")))
    bar.remove(bar.findall("backup")[-1])
    bar.replace(first, last)


def _bass_after_signature(m, ink, geo, left, right, key):
    notes = m.findall("note")
    if (
        len(notes) not in (2, 3)
        or notes[-1].find("rest") is None
        or notes[0].findtext("type") != "quarter"
        or notes[0].find("pitch") is None
        or notes[0].xpath("accidental|tie|grace|chord")
    ):
        return
    heads = _clusters(ink, geo, left, right)
    if len(heads) != 1 or len(heads[0]) != 1:
        return
    x, y, up, down = heads[0][0]
    if not down or up or abs(y) >= 31:
        return
    pitch = 22 - round(y / 8.5)
    if len(notes) == 3:
        extra = notes[1]
        if (
            extra.find("chord") is None
            or not _name(extra)
            or extra.xpath("accidental|tie|notations|lyric|grace")
            or _degree(_name(notes[0])) != pitch
        ):
            return
        offset = round((22 - _degree(_name(extra))) * 8.5)
        if abs(offset) > 34 or abs(offset - y) < 20:
            return
        # Check that even a thin head is absent, on either side of the stem.
        mid = len(ink) // 2 + offset
        area = ink[mid - 7 : mid + 8, x - 20 : x + 20]
        clean = area * (1 - cv2.morphologyEx(area, cv2.MORPH_OPEN, np.ones((1, 23), np.uint8)))
        if clean.sum() > 80:
            return
        m.remove(extra)
    _set_pitch(notes[0], pitch, key)


def verify_keys(root, gray, cuts):
    rows = _systems(root)
    if len(rows) != len(cuts) or gray.shape[1] != 1800:
        return []
    edits = []
    clef = key = None
    for line, row in enumerate(rows):
        for i, bar in enumerate(row):
            if bar.find("attributes/clef") is not None:
                clef = bar.findtext("attributes/clef/sign") + bar.findtext("attributes/clef/line")
            if bar.find("attributes/key/fifths") is None:
                continue
            previous = key
            key = int(bar.findtext("attributes/key/fifths"))
            if line + 1 >= len(rows) or previous is None:
                continue
            following = int(rows[line + 1][0].findtext("attributes/key/fifths", "-10"))
            if not (0 <= key < following <= 5 or (key == 1 and previous == following == 0 and i)):
                continue
            if any(
                m.xpath("attributes/transpose|attributes/key/cancel|attributes/key/mode|note/unpitched")
                for m in row[i:]
            ):
                continue
            if any(m.find("attributes/key") is not None for m in row[i + 1 :]):
                continue
            a, b = cuts[line]
            flat = _flatten(gray[a:b])
            if flat is None:
                continue
            ink = (flat < 175).astype("uint8")
            if following == 0:
                if not _local_accidental(row[i:], ink, clef):
                    continue
            else:
                if not i and previous != following:
                    continue
                bounds = []
                try:
                    events = _symbols(flat, partial=True, boundaries=bounds)
                except Unsupported:
                    continue
                if len(bounds) != len(row):
                    continue
                left = bounds[i - 1] + 10 if i else 90
                right = min(bounds[i] - 12, left + 145)
                verts = [s for s in _verticals(ink) if left <= s[0] < right]
                run = _sharp_run(verts, following, clef)
                if not run or run[0][0] - left > 62:
                    continue
                _rewrite_key(row[i:], key, following)
                if clef == "F4" and i:
                    # A large signature can be mistaken for an extra stem.
                    # Check the sole quarter note against its physical head.
                    geo = _staves(ink)
                    for m, l, r in zip(row[i:], bounds[i - 1 : -1], bounds[i:], strict=True):
                        _bass_after_signature(m, ink, geo, run[-1][1] + 12 if m is bar else l, r, following)
                elif clef == "G2" and not i and len(events) == len(row):
                    _split_after_signature(bar, ink, run[-1][1], bounds[i], events[i])
            key = following
            edits.extend(int(m.get("number")) for m in row[i:])
    return edits


def _alto_dividers(ink):
    """Recognize a compact alto clef before a rule. Exclude double bars and repeats."""
    mid = len(ink) // 2
    band = ink[mid - 36 : mid + 37]
    if len(band) != 73:
        return
    mask = cv2.morphologyEx(band, cv2.MORPH_OPEN, np.ones((45, 1), np.uint8))
    rules = cv2.dilate(band[6:-6], np.ones((1, 4), np.uint8)).mean(0) > 0.96
    for x, y, w, h, _ in cv2.connectedComponentsWithStats(mask)[2][1:].tolist():
        if x < 260 or x + 30 >= band.shape[1] or w < 4 or not 45 <= h <= 65 or abs(y + h / 2 - 36) > 6:
            continue
        # Thick stroke, nearby thin stroke, and two right-facing lobes
        # touching the thin stroke, symmetrical about the middle line.
        if band[:, x + 6 : x + 15].sum(0).max() < 48:
            continue
        tips = band[:, x + 12 : x + 22]
        if tips.shape[1] != 10:
            continue
        if any(tips[u:v].mean(1).max() < 0.6 for u, v in [(23, 31), (41, 49)]):
            continue
        if tips[31:34].mean() > 0.4 or tips[39:41].mean() > 0.4:
            continue
        hits = np.flatnonzero(rules[x + 30 : x + 85])
        if len(hits) and hits[-1] - hits[0] < 9:
            yield x + 30 + round(float(hits.mean()))


def verify_alto_returns(root, gray, cuts):
    """A change at the end of a bar may have been discarded as a double bar.
    Require the following system to confirm C3, plus a one-to-one optical
    match for every sounding note up to that system.
    """
    rows = _systems(root)
    if len(rows) != len(cuts) or gray.shape[1] != 1800:
        return []
    edits = []
    clef = key = None
    for j, row in enumerate(rows[:-1]):
        for m in row:
            if m.find("attributes/clef") is not None:
                clef = m.findtext("attributes/clef/sign") + m.findtext("attributes/clef/line")
            key = m.findtext("attributes/key/fifths", key)
        next_bar = rows[j + 1][0]
        if (
            clef != "G2"
            or key != "0"
            or next_bar.findtext("attributes/clef/sign") != "C"
            or next_bar.findtext("attributes/clef/line") != "3"
        ):
            continue
        a, b = cuts[j]
        flat = _flatten(gray[max(0, a - 18) : b + 6])
        if flat is None:
            continue
        ink = (flat < 175).astype("uint8")
        dividers = list(_alto_dividers(ink))
        if len(dividers) != 1:
            continue
        start = dividers[0]
        geo = _staves(ink)
        cols = _clusters(ink, geo, start, ink.shape[1] - 30)
        if len(cols) < 3 or any(len(c) != 1 or not any(c[0][2:]) for c in cols):
            continue
        n = 0
        for index in range(len(row) - 1, -1, -1):
            n += len(row[index].findall("note/pitch"))
            if n >= len(cols):
                break
        if n != len(cols) or index == 0:
            continue
        suffix = row[index:]
        if any(
            m.xpath("attributes|note/lyric|note/chord|note/tie|note/grace|backup|forward") for m in suffix
        ):
            continue
        notes = [n for m in suffix for n in m.findall("note") if n.find("pitch") is not None]
        if any(
            abs(c[0][1] - (34 - _degree(_name(note))) * 8.5) > 5
            for note, c in zip(notes, cols, strict=True)
        ):
            continue
        attr = ET.Element("attributes")
        change = ET.SubElement(attr, "clef")
        ET.SubElement(change, "sign").text = "C"
        ET.SubElement(change, "line").text = "3"
        suffix[0].insert(0, attr)
        previous_x = start
        for note, c in zip(notes, cols, strict=True):
            x, y, _, _ = c[0]
            degree = _degree(_name(note)) - 6
            pitch = note.find("pitch")
            pitch.find("step").text = "CDEFGAB"[degree % 7]
            pitch.find("octave").text = str(degree // 7)
            if (
                note.find("accidental") is None
                and pitch.find("alter") is None
                and note.find("type") is not None
            ):
                close = [v for v in _verticals(ink) if max(previous_x + 12, x - 50) < v[0] < x - 12]
                if len(close) == 2 and any(abs(z - y) < 6 for _, _, z in _sharp_pairs(close)):
                    pitch.insert(1, ET.Element("alter"))
                    pitch.find("alter").text = "1"
                    pos = note.index(note.find("type")) + 1 + len(note.findall("dot"))
                    note.insert(pos, ET.Element("accidental"))
                    note.find("accidental").text = "sharp"
            previous_x = x
        edits.extend(int(m.get("number")) for m in suffix)
    return edits


def _bare_high_head(ink, left, right, count):
    """Require a single down-stem with the expected stack and no accidental ink."""
    from symscore.manuscript import _spans

    mid = len(ink) // 2
    if not 2 <= count <= 5 or left < 0 or right > ink.shape[1] or right - left < 110 or mid < 135:
        return False
    field = ink[:, left + 10 : right - 10]
    stems = cv2.morphologyEx(field, cv2.MORPH_OPEN, np.ones((55, 1), np.uint8))
    candidates = [
        (x + w // 2, y)
        for x, y, w, h, _ in cv2.connectedComponentsWithStats(stems)[2][1:].tolist()
        if 1 <= w <= 6 and y < mid - 60 and mid - 26 <= y + h <= mid + 30
    ]
    if len(candidates) != 1:
        return False
    x, top = candidates[0]
    if x < 26 or x + 22 >= field.shape[1] or top < 24:
        return False
    column = field[:, x - 21 : x + 21]
    strokes = [
        (a + b - 1) // 2
        for a, b in _spans(column.sum(1) >= 17)
        if top - 6 <= a < mid - 40 and 3 <= b - a <= 10
    ]
    if (
        len(strokes) != count
        or not 43 <= mid - strokes[-1] <= 61
        or abs(top - strokes[0]) > 10
        or any(not 12 <= b - a <= 26 for a, b in pairwise(strokes))
    ):
        return False
    # Check the full gap from the barline, including slanted or faint marks.
    # Ink crossing a ledger on the left rules out an automatic change.
    y = strokes[0]
    margin = ink[y - 28 : y + 28, left + 5 : left + 10 + x - 17]
    if margin.shape[0] != 56 or margin.shape[1] < 14:
        return False
    return (
        margin.sum(0).max() < 16
        and not cv2.morphologyEx(margin, cv2.MORPH_OPEN, np.ones((16, 1), np.uint8)).any()
    )


def verify_high_ties(root, gray, cuts, read):
    """Only resolve accidental disagreements on both halves of a complete tie."""
    rows = _systems(root)
    if len(rows) != len(cuts) or gray.shape[1] != 1800:
        return []
    key = clef = None
    edits = []
    for row, (top, bottom) in zip(rows, cuts, strict=True):
        enough_margin = top >= 46 and bottom + 34 <= len(gray)
        for i, m in enumerate(row):
            if m.find("attributes/clef") is not None:
                clef = m.findtext("attributes/clef/sign") + m.findtext("attributes/clef/line")
            key = m.findtext("attributes/key/fifths", key)
            if (
                not enough_margin
                or not i
                or i + 1 >= len(row)
                or clef != "G2"
                or key is None
                or not 0 <= int(key) <= 7
                or m.find("note/tie[@type='start']") is None
            ):
                continue
            pair = row[i : i + 2]
            if any(
                len(bar.findall("note")) != 1
                or bar.xpath(
                    "backup|forward|attributes|note/grace|note/cue|note/chord|note/time-modification|note/lyric"
                )
                for bar in pair
            ):
                continue
            first, second = (bar.find("note") for bar in pair)
            if (
                not _name(first)
                or _name(first) != _name(second)
                or first.findtext("pitch/step") in "FCGDAEB"[: int(key)]
                or first.findtext("accidental") != "sharp"
                or second.find("accidental") is not None
                or any(
                    n.findtext("pitch/alter") != "1" or n.findtext("type") != "half"
                    for n in (first, second)
                )
                or [t.get("type") for n in (first, second) for t in n.findall("tie")] != ["start", "stop"]
                or first.findtext("voice", "1") != second.findtext("voice", "1")
            ):
                continue
            steps = _degree(_name(first)) - 38
            if steps % 2 or not 4 <= steps <= 10:
                continue
            flat = _flatten(gray[top - 46 : bottom + 34])
            if flat is None:
                continue
            bounds = []
            try:
                _symbols(flat, partial=True, boundaries=bounds)
            except Unsupported:
                continue
            if len(bounds) != len(row):
                continue
            ink = (flat < 175).astype("uint8")
            if not all(_bare_high_head(ink, bounds[j - 1], bounds[j], steps // 2) for j in (i, i + 1)):
                continue
            alternate = read(gray[top : bottom - 3, :-12])
            alt = alternate.findall("part/measure")
            if (
                len(alt) != len(row)
                or alt[0].findtext("attributes/clef/sign") != "G"
                or alt[0].findtext("attributes/key/fifths") != key
            ):
                continue
            if not all(
                len(a.findall("note")) == 1
                and _name(a.find("note")) == _name(first)
                and a.findtext("note/type") == "half"
                and a.findtext("note/pitch/alter", "0") == "0"
                for a in alt[i : i + 2]
            ):
                continue
            first.remove(first.find("accidental"))
            for bar, n in zip(pair, (first, second), strict=True):
                pitch = n.find("pitch")
                pitch.remove(pitch.find("alter"))
                edits.append(int(bar.get("number")))
    return edits
