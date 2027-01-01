"""Independent staff readings and structural checks for handwritten parts.

All page coordinates are in the 1800 px normalized scan. Only the failed lines
are retried. An alternative must preserve the voices and have supporting ink
or a second reading. No silent beat padding or trimming.
"""

from __future__ import annotations

import copy
import logging
from collections import Counter
from fractions import Fraction

import cv2
import numpy as np
from lxml import etree as ET

from symscore.manuscript_repeats import _number


def _flatten(image):
    """Remove local vertical drift without moving the x position of barlines."""
    h, w = image.shape
    ink = (image < 176).astype("uint8")
    lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, 39), np.uint8))
    centers = np.arange(h // 2 - 33, h // 2 + 34)[:, None]
    spaces = np.arange(15.5, 19, 0.25)[None, :]
    if h < 150 or w < 160:
        return None
    positions = [np.rint(centers + k * spaces).astype(int) for k in range(-2, 3)]
    samples = []
    for x in range(50, w - 20, 50):
        profile = lines[:, max(0, x - 85) : x + 85].mean(1)
        profile = np.convolve(profile, [0.25, 0.5, 0.25], mode="same")
        grid = sum(profile[p] for p in positions)
        i, j = np.unravel_index(grid.argmax(), grid.shape)
        if grid[i, j] >= 0.69:
            samples.append((x, centers[i, 0]))
    if len(samples) < 8:
        return None
    xs, ys = zip(*samples)
    # A four-line match can slip by one staff space. Remove isolated outliers.
    smooth = np.array([np.median(ys[max(0, j - 4) : j + 5]) for j in range(len(ys))])
    ys = np.where(np.abs(smooth - ys) > 7, smooth, ys)
    if max(ys) - min(ys) > 40:
        return None
    x = np.arange(w, dtype="float32")
    offsets = np.interp(x, xs, ys) - h // 2
    y = (np.arange(h)[:, None] + offsets).astype("float32")
    return cv2.remap(
        image, np.tile(x, (h, 1)), y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=255
    )


def margin_labels(gray, cuts):
    """Accept corroborated, increasing rehearsal numbers above the clefs."""
    labels = {}
    for i, (top, bottom) in enumerate(cuts):
        cy = (top + bottom) // 2
        votes = Counter()
        for left, right, dy in ((79, 140, 0), (64, 156, 0), (72, 155, -7), (76, 163, 6), (77, 170, -1)):
            src = gray[max(0, cy + dy - 124) : max(0, cy + dy - 49), left:right]
            if not src.size:
                continue
            num = _number(cv2.copyMakeBorder(src, 8, 8, 10, 10, cv2.BORDER_CONSTANT, value=255))
            if num:
                votes[num] += 1
        if votes:
            num, count = votes.most_common(1)[0]
            if count >= 2 or (count == 1 and len(votes) == 1):
                labels[i] = num
    return {
        i: v
        for i, v in labels.items()
        if any(1.5 <= (w - v) / (j - i) <= 12 for j, w in labels.items() if 0 < abs(i - j) <= 2)
    }


def next_margin(path):
    """Read the number above the next clef only when supported by other labels."""
    from symscore.pdf_prep import detect_individual_staves

    if path is None:
        return None
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None or image.shape[1] != 1800:
        return None
    cuts = [(r["y0"], r["y1"]) for r in detect_individual_staves(path) or ()]
    labels = margin_labels(image, cuts)
    return labels.get(0) if len(labels) >= 3 else None


def _systems(root):
    systems = []
    for m in root.findall("part/measure"):
        if not systems or m.find("print[@new-system='yes']") is not None:
            systems.append([])
        systems[-1].append(m)
    return systems


def _lengths(m):
    voices = {}
    cursor = 0
    for child in m:
        if child.tag not in ("note", "backup", "forward") or child.find("chord") is not None:
            continue
        duration = int(child.findtext("duration", "0"))
        cursor += -duration if child.tag == "backup" else duration
        if child.tag == "note" and duration:
            voices[child.findtext("voice", "1")] = cursor
    return voices


def _pitches(bar):
    return Counter(
        (p.findtext("step"), p.findtext("alter", "0"), p.findtext("octave"))
        for p in bar.findall("note/pitch")
    )


def _rhythm(bar, div):
    return tuple(
        (
            n.tag,
            n.findtext("voice", "1"),
            n.find("chord") is not None,
            n.find("rest") is not None,
            Fraction(int(n.findtext("duration", "0")), div),
        )
        for n in bar
        if n.tag in ("note", "backup", "forward")
    )


def _fit(other, divisions, unit):
    if divisions < 1 or unit < 1:
        return None
    cloned = copy.deepcopy(other)
    for field in cloned.xpath("*/duration|direction/offset"):
        value = Fraction(field.text) * divisions / unit
        if value.denominator != 1:
            return None
        field.text = str(value.numerator)
    return cloned


def _agree(a, b):
    """Require comparable notes, not just two guesses of the same duration."""
    pa, pb = _pitches(a), _pitches(b)
    if not pa or not pb:
        return False
    common = sum((pa & pb).values())
    return common * 2 >= max(sum(pa.values()), sum(pb.values()))


def _repair_slot(old, choices, target, div):
    baseline = _lengths(old)
    if not baseline or all(t == target for t in baseline.values()):
        return False
    if old.xpath("attributes/transpose|attributes/key|attributes/time|note/lyric|note/tie"):
        return False
    valid = []
    for other in choices:
        lengths = _lengths(other)
        if (
            not lengths
            or any(t != target for t in lengths.values())
            or set(baseline) - set(lengths)
            or not _agree(old, other)
        ):
            continue
        if other.xpath("note/tie|note/unpitched|note/lyric"):
            continue
        valid.append(other)
    if not valid:
        return False
    votes = Counter(_rhythm(m, div) for m in valid)
    rhythm, count = votes.most_common(1)[0]
    same = [m for m in valid if _pitches(m) == _pitches(old)]
    if count >= 2 and (len(votes) == 1 or votes.most_common(2)[1][1] < count):
        candidates = [m for m in valid if _rhythm(m, div) == rhythm]
        best = max(candidates, key=lambda m: sum((_pitches(m) & _pitches(old)).values()))
    elif same and len({_rhythm(m, div) for m in same}) == 1:
        best = same[0]
    else:
        return False
    old_notes = old.xpath("note|backup|forward")
    if any(
        n.tag not in ("note", "backup", "forward")
        for n in list(old)[old.index(old_notes[0]) : old.index(old_notes[-1]) + 1]
    ):
        return False
    pos = old.index(old_notes[0])
    for n in old_notes:
        old.remove(n)
    for j, item in enumerate(best.xpath("note|backup|forward")):
        old.insert(pos + j, copy.deepcopy(item))
    return True


def retry_failed_rows(root, gray, cuts, read, cancel=None, progress=None, following=None):
    """Use music and margin evidence in the same system. Keep page metadata."""
    rows = _systems(root)
    if len(root.findall("part")) != 1 or not rows or len(rows) != len(cuts) or gray.shape[1] != 1800:
        return [], {}
    labels = margin_labels(gray, cuts)
    if len(labels) < 3:
        return [], labels
    if following and len(rows) - 1 in labels and 1 <= following - labels[len(rows) - 1] <= 14:
        labels[len(rows)] = following
    if 0 not in labels and labels.get(1) == len(rows[0]) + 1:
        labels[0] = 1
    part = root.find("part")
    if any(int(v.text) % 3 for v in part.findall("measure/attributes/divisions")):
        for field in part.xpath("measure/attributes/divisions|measure/*/duration|measure/direction/offset"):
            field.text = str(int(field.text) * 3)
    div = 0
    clef = None
    meter = None
    edited = []
    for line, ((top, bottom), row) in enumerate(zip(cuts, rows)):
        if cancel and cancel.is_set():
            raise RuntimeError("OMR_CANCELLED")
        a, b = labels.get(line), labels.get(line + 1)
        length = b - a if a and b and 1 <= b - a <= 16 else None
        first = row[0]
        prior_meter = meter
        if first.find("attributes/clef") is not None:
            clef = first.findtext("attributes/clef/sign", "") + first.findtext("attributes/clef/line", "")
        div = int(first.findtext("attributes/divisions", str(div)))
        time = first.find("attributes/time")
        if time is not None:
            meter = (time.findtext("beats"), time.findtext("beat-type"))
        if not div or not meter or not all(m and m.isdecimal() and int(m) > 0 for m in meter):
            continue
        # Mixed divisions or meters within one line need a fresh time map.
        if any(m.xpath("attributes/divisions|attributes/time") for m in row[1:]):
            break
        target = Fraction(4 * int(meter[0]) * div, int(meter[1]))
        invalid = [i for i, m in enumerate(row) if any(t != target for t in _lengths(m).values())]
        if not invalid and (not length or length == len(row)):
            continue
        if line == 0 and 0 in invalid and _high_pickup(gray, top, bottom, row, read, meter, div):
            edited.append(first)
            invalid.remove(0)
            if not invalid and (not length or length == len(row)):
                continue
        image = gray[max(0, top - 18) : bottom + 6]
        flat = _flatten(image)
        if flat is None:
            continue
        if line == len(rows) - 1 and clef == "F4" and not length and target == 2 * div and invalid:
            end = _last_system(flat, row, div, prior_meter)
            if end is not None:
                pos = part.index(first)
                for m in row:
                    part.remove(m)
                for k, m in enumerate(end):
                    part.insert(pos + k, m)
                edited.extend(end)
                continue
        if _deduplicate_sustains(flat, row, length, target) or _split_collapsed(flat, row, length, target):
            edited.extend(row)
            continue
        crosses = _crossed_barlines(flat)
        if meter == ("2", "4") and len(invalid) >= 2:
            edited.extend(_triplets(flat, row, div, target))
            invalid = [i for i, m in enumerate(row) if any(t != target for t in _lengths(m).values())]
        restored = _restore_leading_pairs(part, row, length, crosses, target)
        edited.extend(restored)
        if restored:
            edited.extend(_triplets(flat, row, div, target, len(restored)))
            continue
        if len(crosses) == 1 and crosses[0] > flat.shape[1] // 2 and row[-1].find("barline") is None:
            # Internal pair represented by a single long held note; require
            # two matching preceding complete bars and a crossed divider.
            slots = [
                k
                for k, m in enumerate(row)
                if len(m.findall("note")) == 1
                and m.findtext("note/type") == "half"
                and not m.xpath("attributes|direction|barline")
            ]
            if len(slots) == 1 and 2 <= slots[0] < len(row) - 1 and len(row) + 1 == length:
                k = slots[0]
                if all(_lengths(m) == {"1": target} for m in row[k - 2 : k]):
                    _copy_notes(row[k], row[k - 2])
                    extra = ET.Element("measure")
                    _copy_notes(extra, row[k - 1])
                    row[k].addnext(extra)
                    row.insert(k + 1, extra)
                    edited.extend([row[k], extra])
                    continue
        # Restore a printed multirest before using the count as a constraint.
        if length and len(row) < length and row[-1].find("note/rest") is not None:
            count = _multirest_count(flat, flat.shape[1] * 0.7)
            if count:
                if len(row) + count - 1 == length:
                    edited.extend(_expand_rest(part, row, count, div))
                    continue
                if 0 < length - count + 1 < length:
                    length = length - count + 1
            else:
                count = None
        else:
            count = None
        if progress:
            progress(line)
        candidates = []
        for patch in (
            flat[20:-11, 26:-38],
            flat[28:-19, 55:-46],
            image[34:-20, 54:-38],
            flat[10:-4, 57:-42],
        ):
            if cancel and cancel.is_set():
                raise RuntimeError("OMR_CANCELLED")
            try:
                other = read(patch, meter)
                unit = int(other.findtext("part/measure/attributes/divisions"))
                alt = [_fit(m, div, unit) for m in other.findall("part/measure")]
            except (ValueError, TypeError, IndexError, AttributeError) as exc:
                logging.getLogger(__name__).info("Skipping uncertain staff candidate: %s", exc)
                continue
            if alt and all(m is not None for m in alt):
                candidates.append(alt)
        if length and length != len(row):
            matches = [s for s in candidates if len(s) == length]
            if len(matches) < 2 or any(
                m.xpath("attributes/transpose|attributes/time|note/lyric") for m in row[1:]
            ):
                continue

            def cost(system, target=target, matches=matches):
                invalids = sum(any(t != target for t in _lengths(m).values()) for m in system)
                consensus = sum(_pitches(a) == _pitches(b) for alt in matches for a, b in zip(system, alt))
                return invalids, -consensus

            best = min(matches, key=cost)

            def key_changes(system):
                return [
                    (i, m.findtext("attributes/key/fifths"))
                    for i, m in enumerate(system[1:])
                    if m.find("attributes/key") is not None
                ]

            if (
                key_changes(best) != key_changes(row)
                or cost(best)[0] > cost(row)[0]
                or {v.text for m in row for v in m.findall("note/voice")}
                - {v.text for m in best for v in m.findall("note/voice")}
            ):
                continue
            if not all(
                any(_agree(m, n) for n in row)
                or not _pitches(m)
                or sum(bool(_pitches(other[k])) and _agree(m, other[k]) for other in matches) >= 2
                for k, m in enumerate(best)
            ):
                continue
            if any(m.find("barline/repeat") is not None for m in row) and not any(
                m.find("barline/repeat") is not None for m in best
            ):
                continue
            start = part.index(first)
            for m in row:
                part.remove(m)
            row[:] = copy.deepcopy(best)
            for i, m in enumerate(row):
                for node in m.xpath("print|attributes/divisions|attributes/time"):
                    node.getparent().remove(node)
                if i == 0:
                    for node in m.findall("attributes"):
                        m.remove(node)
                    for k, node in enumerate(first.xpath("print|attributes")):
                        m.insert(k, copy.deepcopy(node))
                part.insert(start + i, m)
            edited.extend(row)
            invalid = [i for i, m in enumerate(row) if any(t != target for t in _lengths(m).values())]
            if count:
                edited.extend(_expand_rest(part, row, count, div))
        groups = _pedal_groups(flat, clef) if meter == ("2", "4") and len(invalid) >= 2 else []
        for idx in invalid:
            if (
                idx < len(groups)
                and (
                    len(groups) == len(row)
                    or (len(groups) < len(row) and row[len(groups)].find("attributes/clef") is not None)
                )
                and _write_pedal(row[idx], groups[idx], div)
            ):
                edited.append(row[idx])
                continue
            if _repair_slot(row[idx], [s[idx] for s in candidates if len(s) == len(row)], target, div):
                edited.append(row[idx])
    if edited:
        for i, m in enumerate(part.findall("measure"), 1):
            m.set("number", str(i))
    return sorted({int(m.get("number")) for m in edited}), labels


def _pedal_groups(image, clef):
    """Identify two-to-one texture with a held lower note and an upper sextuplet."""
    if clef not in ("G2", "F4"):
        return []
    from symscore.manuscript_repeats import _double_slash

    middle = len(image) // 2
    ink = (image < 175).astype(np.uint8)
    ellipse = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 10))
    _, _, stats, centers = cv2.connectedComponentsWithStats(cv2.morphologyEx(ink, cv2.MORPH_OPEN, ellipse))
    heads = sorted(
        (round(x), round(y))
        for (_, _, w, h, area), (x, y) in zip(stats[1:], centers[1:])
        if x > 165 and 10 <= w <= 23 and 13 <= h <= 27 and area >= 120 and middle - 38 <= y <= middle + 51
    )
    _, _, stats, centers = cv2.connectedComponentsWithStats((image > 155).astype(np.uint8))
    holes = sorted(
        (round(x), round(y))
        for (_, _, w, h, area), (x, y) in zip(stats[1:], centers[1:])
        if 6 <= w <= 17
        and 5 <= h <= 20
        and 25 <= area <= 160
        and middle + 24 <= y < middle + 94
        and any(abs(x - u) < 12 and y - v > 32 for u, v in heads)
    )
    if len(holes) < 2:
        return []
    # Require bracket digits on the same line, not just three adjacent notes.
    components = cv2.connectedComponentsWithStats(ink[: middle - 30])[2][1:]
    sixes = []
    for x, y, w, h, _ in components.tolist():
        if x > 170 and 8 <= w <= 25 and 19 <= h <= 38:
            label = cv2.copyMakeBorder(
                image[y : y + h, x : x + w], 6, 6, 6, 6, cv2.BORDER_CONSTANT, value=255
            )
            if _number(label) == 6:
                sixes.append(x + w // 2)
    if not sixes:
        return []

    def pitch(x, y, hollow=False):
        center = 34 if clef == "G2" else 22
        steps = round((middle - y) / 8.5)
        if not hollow and steps == -6 and ink[y - 4 : y + 9, x - 18 : x + 18].sum(1).max() < 20:
            # No ledger stroke through the head: it is in the space beneath the staff.
            steps = -5
        if hollow and steps < -5:
            # The white head lies below the last ledger line.
            profile = ink[middle + 42 : y - 8, x - 14 : x + 15].sum(1)
            strokes = np.count_nonzero(np.diff(np.r_[False, profile >= 18, False])) // 2
            if not strokes:
                return None
            steps = -5 - 2 * strokes
        absolute = center + steps
        return "CDEFGAB"[absolute % 7] + str(absolute // 7)

    results = []
    for index, (x, y) in enumerate(holes):
        edge = holes[index + 1][0] - 14 if index + 1 < len(holes) else image.shape[1] - 65
        upper = [(u, v) for u, v in heads if x - 12 <= u < edge]
        # A divisi line can return to the original clef and stop the pedal
        # part-way across the system. Require the bracket on this beat.
        if len(upper) > 3 and upper[3][0] - upper[2][0] > 185 and any(0 < sx - x < 95 for sx in sixes):
            upper = upper[:3]
        if len(upper) not in (3, 6) or not pitch(x, y, True):
            results.append(None)
            continue
        if any(not 19 <= upper[k + 1][0] - upper[k][0] <= 77 for k in range(len(upper) - 1) if k % 3 != 2):
            results.append(None)
            continue
        if len(upper) == 3:
            # For the last group a clef can follow the repeated beat.
            if not any(
                _double_slash(ink, middle + dy, x - 68, min(edge, x + 293)) for dy in (0, -12, 8, -24)
            ):
                results.append(None)
                continue
        elif not any(x < sx < edge for sx in sixes):
            results.append(None)
            continue
        if not (any(x < sx < edge for sx in sixes) or len(holes) >= 3):
            results.append(None)
            continue
        results.append((pitch(x, y, True), [pitch(u, v) for u, v in upper]))
    return results


def _write_pedal(bar, group, div):
    if group is None or div % 6 or bar.xpath("note/chord|attributes/time|attributes/key"):
        return False
    bass, upper = group
    original = [n for n in bar.findall("note") if n.findtext("voice", "1") == "1"]
    low = [n for n in bar.findall("note") if n.findtext("voice", "1") == "2"]
    if (
        len(original) < len(upper)
        or len(low) > 1
        or len(original) > len(upper) + 2
        or bar.xpath("note/voice[.!='1' and .!='2']|note/lyric|note/unpitched")
    ):
        return False

    def name(n):
        return n.findtext("pitch/step", "") + n.findtext("pitch/octave", "")

    if low and name(low[0]) != bass:
        return False
    if sum(name(n) == p for n, p in zip(original, upper)) < 2 * len(upper) // 3:
        return False
    if any(n.find("accidental") is not None and name(n) != p for n, p in zip(original, upper)):
        return False
    if any(n.find("pitch/alter") is not None for n in low):
        return False
    # Retain recognized accidental spelling, including cancellations.
    upper = list(upper)
    for k, n in enumerate(original[: len(upper)]):
        if n.find("pitch/alter") is not None and name(n) != upper[k]:
            return False
    if len(upper) == 3:
        upper *= 2
    new = []
    for k, p in enumerate(upper + [bass]):
        held = k == 6
        note = ET.Element("note")
        pitch = ET.SubElement(note, "pitch")
        ET.SubElement(pitch, "step").text = p[0]
        src = (low[0] if low else None) if held else original[k % len(group[1])]
        if src is not None and src.find("pitch/alter") is not None:
            pitch.append(copy.deepcopy(src.find("pitch/alter")))
        ET.SubElement(pitch, "octave").text = p[1]
        ET.SubElement(note, "duration").text = str(2 * div if held else (1, 1, 4)[k % 3] * div // 6)
        if src is not None and name(src) == p:
            for tie in src.findall("tie"):
                note.append(copy.deepcopy(tie))
        ET.SubElement(note, "voice").text = "2" if held else "1"
        ET.SubElement(note, "type").text = "half" if held else ("16th", "16th", "quarter")[k % 3]
        if src is not None and src.find("accidental") is not None:
            note.append(copy.deepcopy(src.find("accidental")))
        if not held:
            mod = ET.SubElement(note, "time-modification")
            ET.SubElement(mod, "actual-notes").text = "6"
            ET.SubElement(mod, "normal-notes").text = "4"
        ET.SubElement(note, "stem").text = "down" if held else "up"
        if not held and k % 3 < 2:
            for num in ("1", "2"):
                ET.SubElement(note, "beam", number=num).text = "begin" if k % 3 == 0 else "end"
        retained = []
        if src is not None and name(src) == p:
            retained = [
                copy.deepcopy(mark)
                for mark in src.xpath(
                    "notations/tied|notations/articulations|notations/technical|notations/fermata"
                )
            ]
        if retained or (not held and k % 3 != 1):
            ann = ET.SubElement(note, "notations")
            ann.extend(retained)
        if not held and k % 3 != 1:
            ET.SubElement(ann, "tuplet", type="start" if k % 3 == 0 else "stop", number="1", bracket="yes")
        if held:
            back = ET.Element("backup")
            ET.SubElement(back, "duration").text = str(2 * div)
            new.append(back)
        new.append(note)
    old = bar.xpath("note|backup|forward")
    pos = bar.index(old[0])
    for node in old:
        bar.remove(node)
    for i, n in enumerate(new):
        bar.insert(pos + i, n)
    return True


def _multirest_count(image, left):
    """Require the digit to agree in the raw image and after staff removal."""
    middle = image.shape[0] // 2
    ink = (image < 165).astype("uint8")
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, 56), np.uint8))
    clean = ink * (1 - horizontal)
    joined = cv2.morphologyEx(clean, cv2.MORPH_CLOSE, np.ones((6, 2), np.uint8))
    for x, y, w, h, _ in cv2.connectedComponentsWithStats(joined)[2][1:].tolist():
        if not (x > left and 9 < y < middle - 22 and 36 < h < 76 and 14 <= w < 100):
            continue
        count = _number(image[y - 6 : y + h + 7, x - 8 : x + w + 8])
        if (
            count
            and 2 <= count <= 99
            and _number(255 - 255 * clean[y - 7 : y + h + 8, x - 9 : x + w + 9]) == count
        ):
            return count
    return None


def _crossed_barlines(image):
    # Two-beat shorthand is not a two-bar repeat. In the latter the diagonals
    # actually cross a full-height vertical barline; the sides carry dots.
    middle = image.shape[0] // 2
    band = (image[middle - 36 : middle + 36] < 175).astype("uint8")
    kernel = np.zeros((10, 17), np.uint8)
    cv2.line(kernel, (0, 9), (16, 0), 1, 1)
    marks = cv2.morphologyEx(band[6:-6], cv2.MORPH_OPEN, kernel)
    result = []
    for x, y, w, h, area in cv2.connectedComponentsWithStats(marks)[2][1:].tolist():
        if not (x > 160 and 200 <= area and 41 <= w <= 71 and 25 <= h <= 44 and 7 <= y <= 20):
            continue
        vertical = band[:, x : x + w].sum(0)
        mid = int(vertical.argmax())
        if 0.25 * w < mid < 0.77 * w and vertical[mid] >= 51:
            result.append(x + mid)
    return sorted(result)


def _copy_notes(bar, source):
    copied = [copy.deepcopy(n) for n in source.xpath("note|backup|forward")]
    for element in bar.xpath("note|backup|forward"):
        bar.remove(element)
    for node in copied:
        right = bar.find("barline[@location='right']")
        if right is not None:
            right.addprevious(node)
        else:
            bar.append(node)


def _restore_leading_pairs(part, row, expected, crosses, target):
    """Read a run of crossed repeat signs that was decoded as empty measures."""
    if not crosses or crosses[0] > 475 or expected is None:
        return []
    slots = 2 * len(crosses)
    count = slots - (expected - len(row))
    if not (0 < count <= slots and count < len(row) and part.index(row[0]) >= 2):
        return []
    if any(
        m.find("note/rest") is None
        or m.find("note/pitch") is not None
        or m.xpath("barline|attributes|direction")
        for m in row[:count]
    ):
        return []
    start = part.index(row[0])
    prior = [part[start - 2], part[start - 1]]
    if any(not _pitches(m) or set(_lengths(m).values()) != {target} for m in prior):
        return []
    if any(n.find("tie") is not None for m in prior for n in m.findall("note")):
        return []
    for i in range(slots):
        if i >= count:
            bar = ET.Element("measure")
            row.insert(i, bar)
            part.insert(start + i, bar)
        _copy_notes(row[i], prior[i % 2])
    return row[:slots]


def _expand_rest(part, row, count, div):
    target = row[-1]
    if target.find("note/rest") is None or len(target.findall("note")) != 1:
        return []
    if (
        target.find("attributes/measure-style/multiple-rest") is not None
        or target.find("barline") is not None
    ):
        return []
    attr = target.find("attributes")
    if attr is None:
        attr = ET.Element("attributes")
        target.insert(0, attr)
    ET.SubElement(ET.SubElement(attr, "measure-style"), "multiple-rest").text = str(count)
    target.find("note/rest").set("measure", "yes")
    insert_at = part.index(target)
    for i in range(1, count):
        bar = ET.Element("measure")
        bar.append(copy.deepcopy(target.find("note")))
        row.append(bar)
        part.insert(insert_at + i, bar)
    return row[-count:]


def _triplet_digits(flat):
    ink = (flat[: len(flat) // 2 - 15] < 160).astype("uint8")
    digits = []
    for x, y, w, h, area in cv2.connectedComponentsWithStats(ink)[2][1:].tolist():
        if x > 170 and 8 <= w <= 30 and 16 <= h <= 39 and area > 35:
            patch = cv2.copyMakeBorder(
                flat[y : y + h, x : x + w], 6, 6, 6, 6, cv2.BORDER_CONSTANT, value=255
            )
            if _number(patch) == 3:
                digits.append(x + w // 2)
    return digits


def _triplets(flat, row, div, target, leading=0):
    """Recover two bracketed triplet beats, including a repeated second beat."""
    from symscore.manuscript import Unsupported, _symbols
    from symscore.manuscript_repeats import _double_slash

    if target != 2 * div or div % 3:
        return []
    digits = _triplet_digits(flat)
    if len(digits) < (1 if leading else 2):
        return []
    bounds = []
    try:
        _symbols(flat, partial=True, boundaries=bounds)
    except Unsupported:
        return []
    if leading:
        # Each crossed double slash occupies the width of two abbreviated bars.
        if len(bounds) != len(row) - leading // 2:
            return []
        row = row[leading:]
        start = bounds[leading // 2 - 1]
        bounds = bounds[leading // 2 :]
    elif len(bounds) != len(row):
        return []
    else:
        start = 135
    edits = []
    for left, right, bar in zip([start] + bounds, bounds, row):
        if not leading and not any(left < x < right for x in digits):
            continue
        groups = []
        if bar.xpath("backup|forward|note/grace|note/tie|attributes/key") or _lengths(bar) == {"1": target}:
            continue
        for note in bar.findall("note"):
            if note.find("chord") is not None and not groups:
                break
            if note.find("chord") is None:
                groups.append([])
            groups[-1].append(note)
        if len(groups) != 4 or groups[0][0].find("rest") is None:
            continue
        notes = [g[0] for g in groups]
        if any(n.find("duration") is None or n.find("type") is None for g in groups for n in g):
            continue
        if notes[2].find("rest") is not None and all(
            notes[k].findtext("type") == "quarter" for k in (1, 3)
        ):
            if [n.findtext("pitch/step") for n in groups[1]] != [
                n.findtext("pitch/step") for n in groups[3]
            ]:
                continue
            pattern = (1, 2, 1, 2)
        elif (
            notes[3].findtext("type") == "half"
            and not bar.xpath("note[2]/rest|note[3]/rest")
            and _double_slash((flat < 175).astype("uint8"), len(flat) // 2, left, right)
        ):
            groups = groups[:3] + copy.deepcopy(groups[:3])
            pattern = (1, 1, 1, 1, 1, 1)
        else:
            continue
        pos = bar.index(notes[0])
        for note in bar.findall("note"):
            bar.remove(note)
        for i, (units, chord) in enumerate(zip(pattern, groups, strict=True)):
            for k, n in enumerate(chord):
                n.find("type").text = "quarter" if units == 2 else "eighth"
                n.find("duration").text = str(units * div // 3)
                for el in n.xpath("dot|beam|time-modification|notations/tuplet"):
                    el.getparent().remove(el)
                mod = ET.Element("time-modification")
                ET.SubElement(mod, "actual-notes").text = "3"
                ET.SubElement(mod, "normal-notes").text = "2"
                n.find("type").addnext(mod)
                if not k:
                    note_idx = i % (len(groups) // 2)
                    if note_idx in (0, len(groups) // 2 - 1):
                        notation = n.find("notations")
                        if notation is None:
                            notation = ET.SubElement(n, "notations")
                        ET.SubElement(
                            notation, "tuplet", bracket="yes", type="start" if not note_idx else "stop"
                        )
                bar.insert(pos, n)
                pos += 1
        edits.append(bar)
    return edits


def _deduplicate_sustains(flat, row, expected, target):
    """Resolve a long tied-note system only if the count and ink independently agree."""
    from symscore.manuscript import _spans

    if not expected or len(row) != expected + 1 or expected < 4:
        return False
    if not _pitches(row[0]) or any(
        _pitches(m) != _pitches(row[0]) or len(m.findall("note")) != 1 or _lengths(m) != {"1": target}
        for m in row
    ):
        return False
    m = len(flat) // 2
    dark = (flat < 175).astype("uint8")
    for k in range(-2, 3):
        dark[m + k * 17 - 3 : m + k * 17 + 4] = 0
    counts = []
    for y in (-25, -8, 8, 25):
        band = dark[m + y - 5 : m + y + 5].sum(0)
        spans = cv2.morphologyEx(
            (band >= 2).astype("uint8")[None], cv2.MORPH_CLOSE, np.ones((1, 9), np.uint8)
        )
        counts.append(sum(8 <= b - a <= 23 and a > 160 for a, b in _spans(spans[0] != 0)))
    if sorted(counts) != [0, 0, 0, expected]:
        return False
    for bar in row[1:-1]:
        if (
            bar.find("note/tie[@type='start']") is not None
            and bar.find("note/tie[@type='stop']") is not None
            and not bar.xpath(
                "attributes|direction|print|barline|note/lyric|note/notations/*[not(self::tied)]"
            )
        ):
            bar.getparent().remove(bar)
            row.remove(bar)
            return True
    return False


def _split_collapsed(flat, row, expected, target):
    """Detect a lost barline before a dynamic misread as a note."""
    if len(row) + 1 != expected:
        return False
    from symscore.manuscript import Unsupported, _symbols

    bounds = []
    try:
        _symbols(flat, partial=True, boundaries=bounds)
    except Unsupported:
        return False
    bounds = [x for i, x in enumerate(bounds) if not i or x - bounds[i - 1] > 25]
    mid = len(flat) // 2
    ink = (flat < 176).astype(np.uint8)
    if len(bounds) != expected - 1:
        return False
    for i, bar in enumerate(row):
        if _lengths(bar) != {"1": target * 5 / 2} or len(bar.findall("note")) != 4 or i == 0:
            continue
        first, rest, extra, held = bar.findall("note")
        if not (
            first.find("pitch") is not None
            and rest.find("rest") is not None
            and held.find("pitch") is not None
            and extra.find("pitch") is not None
            and [n.findtext("type") for n in (first, rest, extra, held)]
            == ["quarter", "quarter", "quarter", "half"]
        ):
            continue
        direction = extra.getprevious()
        if direction is None or direction.find("direction-type/dynamics") is None:
            continue
        # A unique full height stroke between the two independently read beats.
        x = bounds[i - 1]
        if ink[mid - 30 : mid + 31, x - 3 : x + 4].sum(0).max() < 55:
            continue
        # The second half must show one sustained onset with no second filled head.
        area = ink[mid - 47 : mid + 48, x + 12 : bounds[i] - 12]
        if area.shape[1] < 70:
            continue
        heads = cv2.morphologyEx(
            area, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 10))
        )
        if heads.any() or area.sum(0).max() < 42:
            continue
        new = ET.Element("measure")
        new.extend((direction, held))
        bar.remove(extra)
        bar.addnext(new)
        row.insert(i + 1, new)
        return True
    return False


def _last_system(flat, row, div, previous_meter):
    """Detect a short monophonic ending that the decoder collapsed across a barline."""
    from symscore.manuscript import Unsupported, _symbols

    if previous_meter != ("2", "4") or div % 2 or row[-1].find("barline/bar-style") is None:
        return None
    if any(
        m.xpath("backup|forward|note/chord|note/tie|note/grace|attributes/key|barline/repeat|direction")
        for m in row
    ):
        return None
    bounds = []
    try:
        optical = _symbols(flat, partial=True, boundaries=bounds)
    except Unsupported:
        return None
    if (
        len(optical) != len(bounds)
        or len(bounds) < 4
        or len(bounds) != len(row) + 2
        or bounds[-1] - bounds[-2] > 16
    ):
        return None
    mid = len(flat) // 2
    ink = (flat < 175).astype(np.uint8)
    clean = ink.copy()
    for k in range(-2, 3):
        clean[mid + k * 17 - 3 : mid + k * 17 + 4] = 0
    mask = cv2.morphologyEx(clean, cv2.MORPH_CLOSE, np.ones((10, 4), np.uint8))
    stats = cv2.connectedComponentsWithStats(mask)[2][1:].tolist()
    heads = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 10)))
    _, _, stats_heads, centroids = cv2.connectedComponentsWithStats(heads)
    centers = [p for p, s in zip(centroids[1:], stats_heads[1:]) if s[3] >= 14 and s[2] >= 10]
    observed = Counter()
    result = []
    for left, right, events in zip([160] + bounds, bounds[:-1], optical[:-1]):
        if len(events) > 2 or any(e.kind or len(e.pitches) != 1 or e.duration != 8 for e in events):
            return None
        rests = [
            (x, w, h)
            for x, y, w, h, _ in stats
            if left + 12 < x < right - 20 and -18 <= y - mid <= -4 and 14 <= w <= 36 and 7 <= h <= 35
        ]
        onsets = sorted(x for x, y in centers if left + 12 < x < right - 12 and abs(mid - y) < 66)
        if len(rests) != 1 or len(onsets) != len(events):
            return None
        x, width, height = rests[0]
        if not events and height <= 13 and width >= 20:
            sequence = [(None, 2 * div)]
        elif len(events) == 1 and height >= 18 and width >= 19 and abs(x - onsets[0]) > 45:
            sequence = [(events[0], div), (None, div)]
            if x < onsets[0]:
                sequence.reverse()
        elif len(events) == 2 and height >= 18 and width < 19 and onsets[0] < x < onsets[1]:
            sequence = [(events[0], div), (None, div // 2), (events[1], div // 2)]
        else:
            return None
        m = ET.Element("measure")
        for event, duration in sequence:
            note = ET.SubElement(m, "note")
            if event is None:
                ET.SubElement(note, "rest")
            else:
                raw = event.pitches[0]
                if len(raw) != 2:
                    return None
                # Optical pitches use G2. This pass is for a continuing F4 clef.
                degree = int(raw[1]) * 7 + "CDEFGAB".index(raw[0]) - 12
                step, octave = "CDEFGAB"[degree % 7], str(degree // 7)
                p = ET.SubElement(note, "pitch")
                ET.SubElement(p, "step").text = step
                ET.SubElement(p, "octave").text = octave
                observed[step, octave] += 1
            ET.SubElement(note, "duration").text = str(duration)
            ET.SubElement(note, "voice").text = "1"
            ET.SubElement(note, "type").text = {div // 2: "eighth", div: "quarter", div * 2: "half"}[
                duration
            ]
        result.append(m)
    known = Counter(
        (p.findtext("step"), p.findtext("octave")) for bar in row for p in bar.findall("note/pitch")
    )
    if (
        not observed
        or sum((known & observed).values()) < 0.75 * sum(observed.values())
        or any(
            m.xpath("note/accidental|note/pitch/alter|attributes/transpose|attributes/clef") for m in row
        )
    ):
        return None
    for node in row[0].findall("print"):
        result[0].insert(0, copy.deepcopy(node))
    for node in row[-1].findall("barline"):
        result[-1].append(copy.deepcopy(node))
    return result


def _high_pickup(gray, top, bottom, row, read, meter, div):
    """A clipped upper ledger can turn a grace and a half into a dotted half."""
    first = row[0]
    notes = first.findall("note")
    if (
        meter != ("2", "4")
        or len(notes) != 1
        or notes[0].findtext("type") != "half"
        or notes[0].find("dot") is None
        or notes[0].find("pitch") is None
        or first.xpath("note/tie|note/accidental|backup|forward|direction|note/lyric")
        or first.findtext("attributes/clef/sign") != "F"
        or first.findtext("attributes/clef/line") != "4"
        or top < 110
    ):
        return False
    # Two inference windows must agree on the main note, its key and duration.
    readings = []
    for pad in (12, 58):
        candidate = read(gray[top - pad : bottom, 45:-35], meter)
        bars = candidate.findall("part/measure")
        if not bars or len(bars) != len(row):
            return False
        m = bars[0]
        unit = int(m.findtext("attributes/divisions", "0"))
        if (
            not unit
            or _lengths(m) != {"1": 2 * unit}
            or len(m.findall("note")) != 1
            or m.findtext("attributes/clef/sign") != "F"
            or m.findtext("attributes/key/fifths") != first.findtext("attributes/key/fifths")
            or m.findtext("note/type") != "half"
            or m.find("note/pitch") is None
        ):
            return False
        readings.append(m)
    if _pitches(readings[0]) != _pitches(readings[1]):
        return False
    # Check a short up-stem followed by a hollow down-stem on matching ledgers.
    img = gray[top - 110 : bottom]
    ink = (img < 175).astype("uint8")

    def strokes(h, w):
        mask = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((h, w), np.uint8))
        return cv2.connectedComponentsWithStats(mask)[2][1:].tolist()

    shafts = sorted(
        (x + w // 2, y, h) for x, y, w, h, _ in strokes(27, 1) if x > 155 and w <= 6 and h >= 41
    )
    rules = strokes(1, 13)
    for x, y, h in shafts:
        if not 40 <= h <= 62 or y + h >= 94 or y < 5:
            continue
        if ink[y + h - 6 : y + h + 3, x - 11 : x - 2].sum() < 19:
            continue
        for u, v, k in shafts:
            if not (36 <= u - x <= 76 and k >= 75 and 0 < v - y < h):
                continue

            def ledgers(cx, start, v=v):
                return sorted(
                    j + t // 2
                    for i, j, w, t, _ in rules
                    if i <= cx < i + w and 13 <= w <= 40 and 2 <= t <= 8 and start <= j < v + 46
                )

            small = ledgers(x, y + h - 3)
            big = ledgers(u, v)
            if (
                len(big) != len(small)
                or not 1 <= len(big) <= 3
                or not 5 <= small[0] - y - h <= 14
                or not 5 <= big[0] - v <= 17
                or any(abs(a - b) > 7 for a, b in zip(small, big))
            ):
                continue
            if not any(
                i <= u + 10 <= i + w and w > 90 and 10 <= j - big[-1] <= 23 for i, j, w, t, _ in rules
            ):
                continue
            degree = 22 + 4 + 2 * len(big)
            spelling = "CDEFGAB"
            main = readings[0].find("note")
            if main.findtext("pitch/step") != spelling[degree % 7] or main.findtext("pitch/octave") != str(
                degree // 7
            ):
                continue
            fifths = int(first.findtext("attributes/key/fifths", "0"))
            if abs(fifths) > 7:
                return False
            grace = ET.Element("note")
            ET.SubElement(grace, "grace", slash="yes")
            p = ET.SubElement(grace, "pitch")
            step = spelling[(degree + 1) % 7]
            ET.SubElement(p, "step").text = step
            if step in ("FCGDAEB" if fifths >= 0 else "BEADGCF")[: abs(fifths)]:
                ET.SubElement(p, "alter").text = "1" if fifths > 0 else "-1"
            ET.SubElement(p, "octave").text = str((degree + 1) // 7)
            ET.SubElement(grace, "voice").text = "1"
            ET.SubElement(grace, "type").text = "eighth"
            note = notes[0]
            note.replace(note.find("pitch"), copy.deepcopy(main.find("pitch")))
            note.find("duration").text = str(2 * div)
            note.remove(note.find("dot"))
            note.addprevious(grace)
            return True
    return False
