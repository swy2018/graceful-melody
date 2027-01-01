"""Cross-check shorthand against staff geometry, independent of the bar's duration."""

from collections import Counter
from copy import deepcopy

import cv2
import numpy as np
from lxml import etree as ET

from symscore.manuscript import (
    _TYPES,
    Event,
    Unsupported,
    _name,
    _recover_rhythm,
    _symbols,
)
from symscore.manuscript_repeats import _double_slash, _sextuplet
from symscore.manuscript_review import (
    _copy_notes,
    _crossed_barlines,
    _flatten,
    _lengths,
    _systems,
)


def _single_marks(image):
    """Locate repeat signs with two separated dots and no vertical through-stroke."""
    mid = len(image) // 2
    band = (image[mid - 36 : mid + 36] < 175).astype("uint8")
    kernel = np.zeros((9, 13), np.uint8)
    cv2.line(kernel, (0, 8), (12, 0), 1, 1)
    diagonal = cv2.morphologyEx(band, cv2.MORPH_OPEN, kernel)
    for x, y, w, h, area in cv2.connectedComponentsWithStats(diagonal)[2][1:].tolist():
        if not (x > 150 and 40 <= w <= 70 and 25 <= h <= 45 and 12 <= y <= 25 and area >= 225):
            continue
        crop = band[:, x - 7 : x + w + 7]
        if crop.sum(0).max() >= 40:
            continue
        clean = crop * (1 - cv2.morphologyEx(crop, cv2.MORPH_OPEN, np.ones((1, 33), np.uint8)))
        dots = [
            (a + c / 2, b + d / 2)
            for a, b, c, d, size in cv2.connectedComponentsWithStats(clean)[2][1:].tolist()
            if 8 <= c <= 22 and 5 <= d <= 14 and 35 <= size <= 160
        ]
        if any(u < w * 0.45 and 19 < v < 35 for u, v in dots) and any(
            u > w * 0.70 and 39 < v < 56 for u, v in dots
        ):
            yield x + w // 2


def _repeatable(bar, target):
    if (
        not bar.findall("note/pitch")
        or set(_lengths(bar).values()) != {target}
        or bar.xpath("note/tie|note/lyric|note/unpitched|attributes/transpose|barline/repeat")
    ):
        return False
    slurs = Counter()
    for slur in bar.findall("note/notations/slur"):
        num = slur.get("number", "1")
        slurs[num] += 1 if slur.get("type") == "start" else -1
        if slurs[num] < 0:
            return False
    return not any(slurs.values())


def _empty_slot(bar, *, allow_end_repeat=False):
    return (
        len(bar.findall("note")) == 1
        and bar.find("note/rest") is not None
        and not bar.xpath("backup|forward|attributes|note/lyric|note/notations/fermata")
        and (
            bar.find("barline/repeat") is None
            or (
                allow_end_repeat
                and len(bar.findall("barline/repeat")) == 1
                and bar.find("barline[@location='right']/repeat[@direction='backward']") is not None
            )
        )
    )


def _check_marks(row, flat, bounds, target):
    """Require one optical divider per decoded bar. Crossed marks span a pair."""
    if len(bounds) != len(row):
        return []
    part = row[0].getparent()
    revised = []
    for x in _crossed_barlines(flat):
        hits = [i for i, right in enumerate(bounds) if abs(right - x) <= 6]
        if len(hits) != 1:
            continue
        i = hits[0]
        start = part.index(row[i])
        dest = row[i : i + 2]
        if start < 2 or len(dest) != 2:
            continue
        # A crossed slash can be parsed as a short note against a rest.
        damaged = (
            len(dest[0].findall("note")) == 2
            and dest[0].find("note/rest") is not None
            and dest[0].find("note/pitch") is not None
            and _empty_slot(dest[1])
            and not dest[0].xpath("note/tie|note/lyric|attributes|direction|barline")
            and set(_lengths(dest[0]).values()) == {target / 2}
        )
        if not damaged and not (_empty_slot(dest[0]) and _empty_slot(dest[1], allow_end_repeat=True)):
            continue
        prior = part[start - 2 : start]
        if not (
            _repeatable(prior[1], target)
            and (
                _repeatable(prior[0], target)
                or (
                    damaged
                    and len(prior[0].findall("note")) == 1
                    and prior[0].find("note/rest") is not None
                    and set(_lengths(prior[0]).values()) == {target}
                )
            )
        ):
            continue
        for bar, source in zip(dest, prior, strict=True):
            _copy_notes(bar, source)
            revised.append(bar)
    for x in sorted(_single_marks(flat)):
        slots = [i for i, (a, b) in enumerate(zip([135] + bounds, bounds)) if a + 38 < x < b - 38]
        if len(slots) != 1:
            continue
        i = slots[0]
        if not i or not _empty_slot(row[i]) or not _repeatable(row[i - 1], target):
            continue
        _copy_notes(row[i], row[i - 1])
        revised.append(row[i])
    return revised


def verify_patterns(root, gray, cuts, cancel):
    rows = _systems(root)
    if len(rows) != len(cuts) or gray.shape[1] != 1800 or len(root.findall("part")) != 1:
        return []
    clef = None
    fifths = None
    div = 0
    meter = None
    edited = []
    for row, (top, bottom) in zip(rows, cuts, strict=True):
        if cancel and cancel.is_set():
            raise RuntimeError("OMR_CANCELLED")
        div = int(row[0].findtext("attributes/divisions", str(div)))
        time = row[0].find("attributes/time")
        if time is not None:
            meter = time.findtext("beats"), time.findtext("beat-type")
        if any(m.xpath("attributes/time|attributes/divisions") for m in row[1:]):
            break
        if meter != ("2", "4") or div <= 0:
            continue
        if row[0].find("attributes/clef") is not None:
            clef = row[0].findtext("attributes/clef/sign", "") + row[0].findtext("attributes/clef/line", "")
        flat = _flatten(gray[max(0, top - 18) : bottom + 6])
        if flat is None:
            continue
        bounds = []
        try:
            events = _symbols(flat, partial=True, boundaries=bounds)
        except Unsupported:
            continue
        if not bounds or bounds[-1] > flat.shape[1]:
            continue
        if len(events) != len(bounds):
            continue
        accepted = [i for i, x in enumerate(bounds) if not i or x - bounds[i - 1] >= 20]
        bounds = [bounds[i] for i in accepted]
        events = [events[i] for i in accepted]
        if (
            len(bounds) == len(row) + 1
            and bounds[0] < 310
            and (row[0].find("barline/repeat") is not None or bounds[0] < 170)
        ):
            bounds = bounds[1:]
            events = events[1:]
        ink = (flat < 175).astype("uint8")
        glyphs = _rest_glyphs(flat)
        crossed = _crossed_barlines(flat)
        digits = None
        for i, bar in enumerate(row):
            if _grace_voice(bar, div):
                edited.append(bar)
            if bar.find("attributes/key") is not None:
                fifths = int(bar.findtext("attributes/key/fifths", "0"))
            if bar.find("attributes/clef") is not None:
                clef = bar.findtext("attributes/clef/sign", "") + bar.findtext("attributes/clef/line", "")
            if any(n.find("duration") is None or n.find("type") is None for n in bar.findall("note")):
                continue
            extra = len(bounds) - len(row)
            left = bounds[i - 1] if 0 < i <= len(bounds) else 140
            right = bounds[i + extra] if extra >= 0 else left
            if (
                clef == "G2"
                and (
                    (_check_dotted(bar, flat, div, left, right) if 0 <= extra <= 2 else False)
                    or (not fifths and _beamed_voice(bar, flat, div))
                )
                or _short_pickup(bar, row, div)
            ):
                edited.append(bar)
            elif len(bounds) == len(row):
                left, right = bounds[i - 1] if i else 140, bounds[i]
                if _single_voice(bar, events[i], clef, div, fifths, ink, left, right):
                    edited.append(bar)
                    continue
                if (
                    len(events) == len(row)
                    and set(_lengths(bar).values()) != {2 * div}
                    and bar.find("note/rest") is not None
                ):
                    if digits is None:
                        digits = list(_brackets(flat))
                    marks = [k for x, k in digits if left < x < right]
                    if _six_bar(
                        bar, div, events[i], marks, _double_slash(ink, len(flat) // 2, left, right)
                    ):
                        edited.append(bar)
                        continue
                if clef == "G2" and _recover_chord(bar, div, flat, left, right, glyphs, fifths):
                    edited.append(bar)
                    continue
                if _stemmed_whole(bar, ink, len(flat) // 2, left, right, div) or (
                    not crossed and _check_rest(bar, glyphs, left, right, div)
                ):
                    edited.append(bar)
        # Some two-bar repeats are drawn over the divider, causing the
        # optical pass to see only the final repeat barline. Restore that
        # one divider for repeat verification only, not for note decoding.
        if (
            len(bounds) + 1 == len(row)
            and len(crossed) == 1
            and len(bounds) >= 2
            and (
                bounds[-2] + 55 < crossed[0] < bounds[-1] - 55
                and row[-1].find("barline[@location='right']/repeat[@direction='backward']") is not None
            )
        ):
            bounds.insert(-1, crossed[0])
        edited.extend(_check_marks(row, flat, bounds, 2 * div))
    return sorted({int(m.get("number")) for m in edited})


def _change(note, kind, duration):
    note.find("type").text = kind
    note.find("duration").text = str(duration)


def _stemmed_whole(bar, ink, mid, left, right, div):
    """A ledger-line head with its own long stem is not a whole note."""
    notes = bar.findall("note")
    if (
        len(notes) != 1
        or notes[0].findtext("type") != "whole"
        or notes[0].find("pitch") is None
        or bar.xpath("note/dot|note/time-modification|backup|forward|note/grace")
    ):
        return False
    area = ink[:, left + 12 : right - 12]
    if area.shape[1] < 60:
        return False
    stems = cv2.morphologyEx(area, cv2.MORPH_OPEN, np.ones((35, 1), np.uint8))
    shafts = [
        (x, y)
        for x, y, w, h, size in cv2.connectedComponentsWithStats(stems)[2][1:].tolist()
        if 2 <= w <= 5 and h >= 86 and y < mid - 80 and mid - 21 <= y + h <= mid + 34
    ]
    if len(shafts) != 1:
        return False
    x, _ = shafts[0]
    if x < 20 or x + 24 >= area.shape[1]:
        return False
    ledgers = cv2.morphologyEx(
        area[: mid - 42, x - 17 : x + 19], cv2.MORPH_OPEN, np.ones((1, 18), np.uint8)
    )
    if cv2.connectedComponents(ledgers)[0] < 3:
        return False
    _change(notes[0], "half", div * 2)
    return True


def _rest_glyphs(flat):
    mid = len(flat) // 2
    ink = (flat < 170).astype("uint8")
    plain = ink * (1 - cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, 48), np.uint8)))
    for k in range(-2, 3):
        plain[mid + k * 17 - 3 : mid + k * 17 + 4] = 0
    joined = cv2.morphologyEx(plain, cv2.MORPH_CLOSE, np.ones((11, 4), np.uint8))
    glyphs = []
    for x, y, w, h, size in cv2.connectedComponentsWithStats(joined)[2][1:].tolist():
        pos = y - mid
        if 15 <= w <= 29 and 27 <= h <= 41 and 140 <= size <= 330 and -17 <= pos <= -5:
            glyphs.append((x + w // 2, "quarter"))
        elif 15 <= w <= 29 and 7 <= h <= 13 and -16 <= pos <= -7 and size >= w * h * 0.7:
            glyphs.append((x + w // 2, "bar"))
        elif 10 <= w <= 28 and 23 <= h <= 36 and 105 <= size <= 305 and -8 <= pos <= 5:
            glyphs.append((x + w // 2, "low"))
        elif 15 <= w <= 24 and 22 <= h <= 32 and 105 <= size <= 305 and 43 <= pos <= 66:
            glyphs.append((x + w // 2, "ledger"))
    return sorted(glyphs)


def _check_rest(bar, glyphs, left, right, div):
    notes = bar.findall("note")
    if not notes or bar.xpath("note/time-modification|note/lyric|note/cue|note/unpitched"):
        return False
    candidate = [(x, k) for x, k in glyphs if left + 28 < x < right - 24]
    if not candidate:
        return False
    one = [n for n in notes if n.findtext("voice", "1") == "1" and n.find("chord") is None]
    two = [n for n in notes if n.findtext("voice", "1") == "2"]
    if not one or bar.xpath("note/voice[.!='1' and .!='2']"):
        return False
    first = one[0]
    if (
        len(notes) == 1
        and first.find("rest") is not None
        and first.find("dot") is not None
        and len(candidate) == 1
        and candidate[0][1] == "bar"
        and abs(candidate[0][0] - (left + right) / 2) < (right - left) * 0.2
    ):
        _change(first, "half", 2 * div)
        first.remove(first.find("dot"))
        first.find("rest").set("measure", "yes")
        return True
    lengths = _lengths(bar)
    # A lower rest after a down-stem can be dropped, or routed to a phantom third voice.
    if (
        len(two) == 1
        and two[0].findtext("stem") == "down"
        and two[0].findtext("type") == "quarter"
        and lengths.get("1") == 2 * div
        and lengths.get("2") == div
        and bar.findtext("backup/duration") == str(2 * div)
        and not bar.xpath("note/tie|note/chord|attributes/clef")
        and two[0] is notes[-1]
        and (
            not bar.findall("forward")
            or (
                len(bar.findall("forward")) == 1
                and two[0].getnext() is bar.find("forward")
                and bar.findtext("forward/duration") == str(div)
            )
        )
        and set(lengths) == {"1", "2"}
    ):
        low = [
            x
            for x, k in candidate
            if k in ("low", "ledger", "quarter") and left + 0.38 * (right - left) < x < right - 38
        ]
        if len(low) == 1 and bar.xpath("note[voice='1']/pitch"):
            rest = ET.Element("note")
            ET.SubElement(rest, "rest")
            ET.SubElement(rest, "duration").text = str(div)
            ET.SubElement(rest, "voice").text = "2"
            ET.SubElement(rest, "type").text = "quarter"
            if bar.find("forward") is not None:
                bar.remove(bar.find("forward"))
            two[0].addnext(rest)
            return True
    starts = [x for x, k in candidate if k == "quarter" and x < left + 0.55 * (right - left)]
    if len(starts) != 1:
        return False
    if (
        not two
        and first.find("rest") is not None
        and first.findtext("type") == "eighth"
        and lengths == {"1": div * 3 // 2}
        and len(one) in (2, 3)
        and one[-1].find("pitch") is not None
        and not bar.xpath("note/dot|backup|forward")
        and (len(one) == 2 or one[1].find("rest") is not None)
    ):
        _change(first, "quarter", div)
        return True
    # Confirm a shared rest when the lower voice skips the first beat and the
    # upper reading duplicates the very next pitch at the position of this rest.
    if (
        len(one) == 3
        and len(two) == 1
        and bar.findtext("forward/duration") == str(div)
        and bar.findtext("backup/duration") == str(div * 2)
        and first.findtext("duration") == str(div)
        and one[1].findtext("type") == "16th"
        and one[2].find("dot") is not None
        and first.find("pitch") is not None
        and first.findtext("pitch/step") == one[1].findtext("pitch/step")
        and first.findtext("pitch/octave") == one[1].findtext("pitch/octave")
        and not first.xpath("tie|notations|accidental|chord")
        and len(notes) == 4
    ):
        first.replace(first.find("pitch"), ET.Element("rest"))
        for e in first.findall("stem"):
            first.remove(e)
        return True
    return False


def _dotted_voices(bar, div):
    """A dotted head read as an open note must also match a simultaneous voice."""
    if (
        len(bar.findall("backup")) != 1
        or bar.xpath("note/chord|note/grace|note/time-modification")
        or len(bar.findall("note")) < 3
    ):
        return False
    voices = [[n for n in bar.findall("note") if n.findtext("voice", "1") == v] for v in ("1", "2")]
    for i, voice in enumerate(voices):
        if len(voice) != 2 or not voices[1 - i]:
            continue
        if (
            [n.findtext("type") for n in voice] != ["half", "eighth"]
            or len(voice[0].findall("dot")) != 1
            or any(n.find("pitch") is None for n in voice)
            or [int(n.findtext("duration")) for n in voice] != [3 * div, div // 2]
            or sum(int(n.findtext("duration")) for n in voices[1 - i]) != 2 * div
            or int(bar.findtext("backup/duration"))
            != sum(int(n.findtext("duration")) for n in voices[0] + bar.findall("forward"))
        ):
            continue
        jumps = bar.findall("forward")
        if jumps and (
            len(jumps) != 1
            or not i
            or jumps[0].getprevious() not in voices[0]
            or jumps[0].getnext() not in voices[0]
            or jumps[0].getprevious().findtext("beam") != "continue"
            or jumps[0].getnext().findtext("beam") != "continue"
        ):
            continue
        # Confirm a filled dotted onset independently before making a correction.
        return i, voice[0]
    return False


def _check_dotted(bar, flat, div, left, right):
    result = _dotted_voices(bar, div)
    if not result:
        return False
    _, head = result
    flat = flat[:, left:right]
    if flat.shape[1] < 45:
        return False
    # Dotted pitches on a G clef have a filled onset immediately left of the dot.
    p = head.find("pitch")
    degree = "CDEFGAB".index(p.findtext("step")) + 7 * int(p.findtext("octave"))
    y = len(flat) // 2 + round((34 - degree) * 8.5)
    ink = (flat < 170).astype("uint8")
    filled = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (8, 10)))
    candidates = [
        (x + w // 2, v + h // 2)
        for x, v, w, h, z in cv2.connectedComponentsWithStats(filled)[2][1:].tolist()
        if 10 <= w <= 22 and 13 <= h <= 25 and abs(v + h // 2 - y) < 9
    ]
    dots = [
        (x + w // 2, v + h // 2)
        for x, v, w, h, z in cv2.connectedComponentsWithStats(ink)[2][1:].tolist()
        if 2 <= w <= 9 and 3 <= h <= 11 and z >= 9 and abs(v + h // 2 - y) < 12
    ]
    if not any(11 <= u - x <= 30 and abs(v - b) <= 9 for x, b in candidates for u, v in dots):
        return False
    _change(head, "quarter", div * 3 // 2)
    for jump in bar.findall("forward"):
        bar.remove(jump)
    bar.find("backup/duration").text = str(div * 2)
    return True


def _short_pickup(bar, row, div):
    """Seven double-beamed notes after a rest, corroborated by the adjacent figure."""
    notes = bar.findall("note")
    if (
        div % 4
        or len(notes) != 8
        or notes[0].find("rest") is None
        or notes[0].findtext("type") != "eighth"
        or bar.xpath("note/dot|backup|forward|note/chord|note/time-modification")
        or not all(n.findtext("type") == "16th" and n.find("pitch") is not None for n in notes[1:])
        or len(bar.findall("note/beam[@number='2']")) < 5
    ):
        return False
    pitches = [n.findtext("pitch/step") for n in notes]
    for other in row:
        if other is bar or _lengths(other) != {"1": div * 2}:
            continue
        shape = other.findall("note")
        if (
            len(shape) != 8
            or shape[0].find("rest") is None
            or not all(n.findtext("type") == "16th" for n in shape)
        ):
            continue
        if sum(n.findtext("pitch/step") == p for n, p in zip(shape, pitches)) >= 7:
            _change(notes[0], "16th", div // 4)
            return True
    return False


def _brackets(flat):
    from symscore.manuscript_repeats import _number

    ink = (flat[: len(flat) // 2 - 30] < 170).astype("uint8")
    for x, y, w, h, a in cv2.connectedComponentsWithStats(ink)[2][1:].tolist():
        if x > 155 and 7 < w < 27 and 15 < h <= 37 and a > 42:
            digit = _number(
                cv2.copyMakeBorder(flat[y : y + h, x : x + w], 6, 6, 6, 6, cv2.BORDER_CONSTANT, value=255)
            )
            if digit in (3, 6):
                yield x + w // 2, digit


def _six_bar(bar, div, events, marks, repeat):
    from symscore.manuscript import _name

    if div % 6 or 6 not in marks or bar.xpath("backup|forward|note/grace|note/lyric|note/unpitched"):
        return False
    notes = bar.findall("note")
    if len(notes) < 5 or notes[0].find("rest") is None or notes[0].findtext("type") != "eighth":
        return False
    if [n.findtext("type") for n in notes[1:4]] != ["16th", "16th", "eighth"]:
        return False
    optical = [s for s in events if s.duration and not s.kind]
    if (
        len(optical) < 3
        or any(len(ev.pitches) != 1 for ev in optical[:3])
        or any(n.find("chord") is not None for n in notes[:4])
        or any(n.find("tie") is not None for n in notes[:4])
    ):
        return False
    head = notes[:4]
    tail = notes[4:]
    # A false chord can attach to the last beamed note. Check the single
    # printed head and its spelling in both channels before discarding it.
    if tail[0].find("chord") is not None:
        if (
            _name(tail[0]) != optical[2].pitches[0]
            or _name(head[-1]) == _name(tail[0])
            or head[-1].xpath("tie|accidental|lyric")
            or tail[0].find("pitch") is None
        ):
            return False
        base = deepcopy(head[-1])
        base.replace(base.find("pitch"), deepcopy(tail[0].find("pitch")))
        head[-1] = base
        tail = tail[1:]
    if any(_name(n) != ev.pitches[0] for n, ev in zip(head[1:], optical[:3])):
        return False
    if not tail:
        return False
    new = _sextuplet(head, div)
    if repeat and len(tail) == 1 and tail[0].findtext("type") == "half" and len(optical) == 3:
        if tail[0].xpath("tie|accidental|notations/*[not(self::ornaments)]"):
            return False
        new += deepcopy(new)
    elif (
        len(tail) == 1
        and len(optical) == 4
        and optical[-1].duration == 8
        and tail[0].findtext("type") == "quarter"
        and _name(tail[0]) in optical[-1].pitches
    ):
        new.append(deepcopy(tail[0]))
    elif (
        len(tail) == 3
        and tail[0].find("rest") is not None
        and marks.count(6) == 2
        and tail[2].find("chord") is not None
        and tail[1].find("pitch") is not None
        and [n.findtext("type") for n in tail] == ["eighth", "quarter", "quarter"]
    ):
        chord = deepcopy(tail)
        for i, n in enumerate(chord):
            _tuplet_note(
                n, 6, div * (1 if i == 0 else 2) // 3, "start" if i == 0 else "stop" if i == 1 else ""
            )
        new += chord
    else:
        return False
    return _replace_block(bar, notes, new)


def _tuplet_note(note, number, dur, end):
    for el in note.xpath("time-modification|notations/tuplet"):
        el.getparent().remove(el)
    note.find("duration").text = str(dur)
    mod = ET.Element("time-modification")
    ET.SubElement(mod, "actual-notes").text = str(number)
    ET.SubElement(mod, "normal-notes").text = str(number * 2 // 3)
    anchor = note.find("accidental")
    if anchor is None:
        anchor = note.find("type")
    anchor.addnext(mod)
    if end:
        ann = note.find("notations")
        if ann is None:
            ann = ET.SubElement(note, "notations")
        ET.SubElement(ann, "tuplet", type=end, number="1", bracket="yes")


def _replace_block(bar, notes, new):
    pos = bar.index(notes[0])
    if list(bar)[pos : pos + len(notes)] != notes:
        return False
    for note in notes:
        bar.remove(note)
    for i, n in enumerate(new):
        bar.insert(pos + i, n)
    return True


def _beamed_voice(bar, flat, div):
    """Resolve desynchronised stems when a forward splits a continuous beam."""
    if len(bar.findall("backup")) != 1 or bar.xpath(
        "note/chord|note/dot|note/grace|note/time-modification|note/accidental|note/tie"
    ):
        return False
    upper = bar.findall("note[voice='1']")
    bass = bar.findall("note[voice='2']")
    moves = bar.findall("forward")
    if (
        len(upper) != 4
        or len(bass) != 3
        or len(moves) != 2
        or len(bar.findall("note")) != 7
        or not all(n.findtext("type") == "eighth" and n.find("pitch") is not None for n in upper)
        or [n.findtext("type") for n in bass] != ["half", "quarter", "quarter"]
        or not all(n.find("pitch") is not None for n in bass)
        or not all(
            n.getprevious() is upper[j] and n.getnext() is upper[j + 1] for j, n in enumerate(moves, 1)
        )
    ):
        return False
    mid = len(flat) // 2
    ink = (flat < 170).astype("uint8")
    filled = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (8, 10)))
    heads = sorted(
        (x + w // 2, v + h // 2 - mid)
        for x, v, w, h, z in cv2.connectedComponentsWithStats(filled)[2][1:].tolist()
        if 9 <= w <= 23 and 12 <= h <= 25 and x > 155
    )

    def degree(n):
        return "CDEFGAB".index(n.findtext("pitch/step")) + 7 * int(n.findtext("pitch/octave"))

    matches = []
    for x, y in heads:
        if abs((34 - degree(upper[0])) * 8.5 - y) > 7:
            continue
        window = [(a, b) for a, b in heads if x - 4 <= a <= x + 182]
        if len(window) != 7:
            continue
        aligned = []
        for a, b in window:
            if not aligned or a - aligned[-1][0][0] > 8:
                aligned.append([])
            aligned[-1].append((a, b))
        if [len(g) for g in aligned] != [2, 1, 2, 2]:
            continue
        if any(abs((34 - degree(u)) * 8.5 - min(b for a, b in g)) > 8 for g, u in zip(aligned, upper)):
            continue
        lows = []
        for g in aligned:
            if len(g) == 1:
                continue
            a, b = max(g, key=lambda item: item[1])
            # Count ledger lines; the distance to them is not constant on a manuscript.
            from symscore.manuscript import _spans

            profile = ink[mid + 42 : mid + b + 7, a - 17 : a + 18].sum(1)
            lines = [42 + (p + q - 1) / 2 for p, q in _spans(profile >= 20) if 2 <= q - p <= 9]
            if not lines:
                break
            lows.append(30 - 2 * len(lines) - int(b - lines[-1] > 6))
        if len(lows) != 3:
            continue
        if lows[0] != degree(bass[0]) or any(abs(low - degree(n)) > 1 for low, n in zip(lows, bass)):
            continue
        if any(n.xpath("pitch/alter|notations/technical") for n in bass):
            continue
        matches.append(lows)
    if len(matches) != 1:
        return False
    for n in moves:
        bar.remove(n)
    bar.find("backup/duration").text = str(div * 2)
    for j, n in enumerate(bass):
        _change(n, "quarter" if not j else "eighth", div if not j else div // 2)

    return True


def _recover_chord(bar, div, flat, left, right, glyphs, fifths):
    # A shared rest is often split into a phantom lower voice, or omitted
    # before a grace. Require a verified stack and horizontal ledger strokes.
    notes = bar.findall("note")
    if (
        len(notes) < 3
        or len(notes) > 4
        or notes[0].find("rest") is None
        or notes[1].find("pitch") is None
        or notes[2].find("chord") is None
        or bar.xpath("note/dot|note/tie|note/lyric|note/notations|note/accidental|note/grace")
        or fifths is None
        or abs(fifths) > 7
    ):
        return False
    area = flat[:, left + 10 : right - 10]
    if area.shape[1] < 120:
        return False
    m = len(area) // 2
    ink = (area < 170).astype("uint8")
    fill = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (8, 10)))
    heads = [
        (x + w // 2, v + h // 2 - m, w, h)
        for x, v, w, h, z in cv2.connectedComponentsWithStats(fill)[2][1:].tolist()
        if 9 <= w <= 23 and 12 <= h <= 25 and x > 24
    ]

    def ledger(x, y):
        if x < 17 or x + 18 >= area.shape[1]:
            return []
        line = ink[:, x - 17 : x + 18].sum(1)
        from symscore.manuscript import _spans

        return [
            (a + b - 1) / 2 - m
            for a, b in _spans(line >= 17)
            if 2 <= b - a <= 10 and 43 < abs((a + b - 1) / 2 - m) < abs(y) + 8 and ((a + b) / 2 - m) * y > 0
        ]

    def pitch(n):
        return 7 * int(n.findtext("pitch/octave")) + "CDEFGAB".index(n.findtext("pitch/step"))

    def matches(n, x, y):
        d = pitch(n)
        return abs((34 - d) * 8.5 - y) < 11 and (
            abs(d - 34) <= 5 or len(ledger(x, y)) >= (abs(d - 34) - 4) // 2
        )

    if len(notes) == 4:
        if (
            len(heads) != 3
            or bar.findtext("forward/duration") != str(2 * div)
            or bar.findtext("backup/duration") != str(3 * div)
            or notes[3].findtext("voice") != "2"
            or notes[3].find("pitch") is None
            or not all(n.findtext("type") == "quarter" for n in notes[1:])
            or notes[0].findtext("type") != "half"
            or len(bar.findall("backup")) != 1
            or len(bar.findall("forward")) != 1
        ):
            return False
        if max(x for x, *_ in heads) - min(x for x, *_ in heads) > 8:
            return False
        if not any(left + 25 < x < left + heads[0][0] - 30 and k in ("quarter", "low") for x, k in glyphs):
            return False
        if not all(
            matches(n, x, y)
            for n, (x, y, _, _) in zip(
                sorted(notes[1:], key=pitch, reverse=True), sorted(heads, key=lambda h: h[1])
            )
        ):
            return False
        _change(notes[0], "quarter", div)
        bar.find("backup/duration").text = str(2 * div)
        bar.find("forward/duration").text = str(div)
        return True
    if (
        not all(n.findtext("type") == "eighth" for n in notes)
        or bar.xpath("backup|forward")
        or _lengths(bar) != {"1": div}
    ):
        return False
    # Require a slashed cue with two short ledgers, then
    # one ledger under the upper note of the chord.
    group = [p for p in heads if p[3] >= 15 and p[1] < -35]
    if len(group) != 2 or abs(group[0][0] - group[1][0]) > 6:
        return False
    if not all(matches(n, x, y) for n, (x, y, w, h) in zip(notes[1:], sorted(group, key=lambda h: -h[1]))):
        return False
    chord_x = group[0][0]
    cues = [
        (x, y)
        for x, y, w, h in heads
        if 32 <= chord_x - x <= 65 and h <= 14 and -84 < y < -60 and len(ledger(x, y)) == 2
    ]
    if len(cues) != 1 or pitch(notes[2]) - pitch(notes[1]) != 2:
        return False
    x, y = cues[0]
    if (
        m + y < 53
        or not any(left + 30 < u < left + x - 45 and k == "quarter" for u, k in glyphs)
        or not 35 <= int(ink[m + y - 53 : m + y, x - 3 : x + 10].sum(axis=0).max()) <= 52
    ):
        return False
    degree = pitch(notes[2]) + 1
    if abs((34 - degree) * 8.5 - y) > 9 or degree - 34 != 2 * (2 + len(ledger(x, y))):
        return False
    small = ET.Element("note")
    ET.SubElement(small, "grace", slash="yes")
    p = ET.SubElement(small, "pitch")
    step = "CDEFGAB"[degree % 7]
    ET.SubElement(p, "step").text = step
    if step in ("FCGDAEB" if fifths >= 0 else "BEADGCF")[: abs(fifths)]:
        ET.SubElement(p, "alter").text = "1" if fifths > 0 else "-1"
    ET.SubElement(p, "octave").text = str(degree // 7)
    ET.SubElement(small, "voice").text = "1"
    ET.SubElement(small, "type").text = "eighth"
    rest = deepcopy(notes[0])
    _change(rest, "quarter", div)
    notes[0].addprevious(rest)
    notes[1].addprevious(small)
    return True


def _in_clef(p, clef):
    """Convert the G-clef coordinates of the staff reader to a diatonic pitch."""
    if len(p) != 2 or clef not in ("C3", "F4", "C4", "G2"):
        return None
    degree = "CDEFGAB".index(p[0]) + 7 * int(p[1]) + {"C3": -6, "F4": -12, "C4": -8, "G2": 0}[clef]
    return "CDEFGAB"[degree % 7] + str(degree // 7)


def _single_voice(bar, events, clef, div, key, ink, left, right):
    if (
        not events
        or div % 4
        or clef not in ("C3", "F4", "C4")
        or bar.xpath(
            "backup|forward|note/grace|note/unpitched|note/lyric|note/accidental|note/time-modification|note/chord"
        )
        or any(
            len(s.pitches) != 1 or s.duration not in _TYPES or s.kind or len(s.pitches[0]) != 2
            for s in events
        )
    ):
        return False
    optical = [Event((_in_clef(s.pitches[0], clef),), s.duration) for s in events]
    notes = bar.findall("note")
    if not notes or _lengths(bar) == {"1": div * 2}:
        return False
    if (
        len(notes) == len(events) + 2
        and notes[0].find("rest") is not None
        and notes[0].findtext("type") == "16th"
        and notes[-1].find("notations/ornaments/tremolo") is not None
        and notes[-1].findtext("type") == "half"
        and not notes[-1].xpath("tie|accidental")
        and sum(s.duration for s in optical) == 6
        and all(s.duration == 2 for s in optical)
        and [_name(n) for n in notes[1:-1]] == [e.pitches[0] for e in optical]
        and _double_slash(ink, len(ink) // 2, left, right)
        and not bar.xpath("note/tie|direction|barline|attributes")
    ):
        beat = notes[:-1]
        if sum(int(n.findtext("duration")) for n in beat) != div:
            return False
        bar.remove(notes[-1])
        bar.extend(deepcopy(beat))
        return True
    if (
        sum(s.duration for s in optical) != 16
        or len(events) < 4
        or any(n.find("pitch") is None for n in notes)
        or not all(n.find("type") is not None and n.find("duration") is not None for n in notes)
    ):
        return False
    model = [_name(n) for n in notes]
    read = [e.pitches[0] for e in optical]
    if model == read:
        return _recover_rhythm(bar, [optical], 16, div, lambda: (None, 0))
    if key != 0 or bar.xpath("note/pitch/alter|note/dot"):
        return False
    # A missing intermediate onset must be uniquely located, double beamed
    # with the surrounding heads and have no key/accidental ambiguity.
    if len(read) == len(model) + 1:
        holes = [
            i
            for i in range(1, len(read) - 1)
            if read[:i] + read[i + 1 :] == model and all(s.duration == 2 for s in optical[i - 1 : i + 2])
        ]
        if len(holes) != 1:
            return False
        i = holes[0]
        if any(
            int(n.findtext("duration")) * 8 != e.duration * div
            for n, e in zip(notes, optical[:i] + optical[i + 1 :])
        ) or any(n.find("beam[@number='2']") is None for n in notes[i - 1 : i + 1]):
            return False
        n = ET.Element("note")
        p = ET.SubElement(n, "pitch")
        ET.SubElement(p, "step").text = read[i][0]
        ET.SubElement(p, "octave").text = read[i][1]
        ET.SubElement(n, "duration").text = str(div // 4)
        ET.SubElement(n, "voice").text = "1"
        ET.SubElement(n, "type").text = "16th"
        for k in ("1", "2"):
            ET.SubElement(n, "beam", number=k).text = "continue"
        notes[i].addprevious(n)
        return True
    if len(model) == len(read) + 1 and len(model) >= 5 and not bar.xpath("note/tie"):
        # The same head can be emitted twice when the staff intersects a stem.
        holes = [
            i
            for i in range(1, len(model) - 1)
            if model[i] == model[i + 1] and model[:i] + model[i + 1 :] == read
        ]
        if len(holes) != 1 or any(s.duration != 4 for s in optical):
            return False
        extra = notes[holes[0]]
        if extra.xpath("notations/*|accidental"):
            return False
        trial = deepcopy(bar)
        trial.remove(trial.findall("note")[holes[0]])
        if _recover_rhythm(trial, [optical], 16, div, lambda: (None, 0)):
            bar[:] = list(trial)
            return True
    return False


def _grace_voice(bar, div):
    """Attach a slurred grace to the sounding voice instead of its simultaneous rest."""
    notes = bar.findall("note")
    if (
        len(notes) != 3
        or len(bar.findall("backup")) != 1
        or bar.findtext("backup/duration") != str(2 * div)
        or bar.xpath("forward|note/chord|note/tie|note/lyric")
    ):
        return False
    grace, rest, main = notes
    if (
        grace.find("grace") is None
        or rest.find("rest") is None
        or main.find("pitch") is None
        or grace.findtext("voice") != rest.findtext("voice")
        or not main.findtext("voice")
        or grace.findtext("voice") == main.findtext("voice")
        or grace.find("pitch") is None
        or rest.findtext("duration") != str(2 * div)
        or main.findtext("duration") != str(2 * div)
    ):
        return False
    start = grace.find("notations/slur[@type='start']")
    end = main.find("notations/slur[@type='stop']")
    if start is None or end is None or start.get("number", "1") != end.get("number", "1"):
        return False
    grace.find("voice").text = main.findtext("voice")
    main.addprevious(grace)
    return True
