"""Verify multirests and abbreviated repeated beats against the actual scan."""
from __future__ import annotations

import copy

import cv2
import numpy as np
from lxml import etree as ET


def _number(image):
    from symscore.jianpu_omr import _get_ocr, read_local_text

    if image.size == 0:
        return None
    output = read_local_text(_get_ocr(), cv2.cvtColor(image, cv2.COLOR_GRAY2BGR), detect=False)
    if (not output or not output.txts or output.scores[0] < .93
            or not output.txts[0].isdecimal() or len(output.txts[0]) > 4):
        return None
    return int(output.txts[0])


def _margin_number(gray, cut):
    center = sum(cut)//2
    # A narrow crop above the clef, in the normalized 1800 px scan.
    crop = gray[max(0, center-124):max(0, center-49), 79:140]
    return _number(cv2.copyMakeBorder(crop, 8, 8, 10, 10, cv2.BORDER_CONSTANT, value=255))


def _double_slash(ink, middle, left, right):
    start = left + max(120, (right-left)*55//100)
    if start >= right-30:
        return False
    area = ink[middle-25:middle+26, start:right-12]
    stroke = np.zeros((10, 17), np.uint8)
    cv2.line(stroke, (0, 9), (16, 0), 1, 1)
    mask = cv2.morphologyEx(area, cv2.MORPH_OPEN, stroke)
    _, _, stats, centers = cv2.connectedComponentsWithStats(mask)
    slashes = [(x, y) for (_, _, w, h, size), (x, y) in zip(stats[1:], centers[1:])
               if size >= 34 and 16 <= w <= 38 and 10 <= h <= 23 and 11 <= y <= 45]
    return any(abs(x-u) < 9 and 7 <= v-y <= 16 for x, y in slashes for u, v in slashes)


def _sextuplet(group, divisions):
    # One eighth rest, two sixteenths, one eighth under a sextuplet bracket.
    # A written 6:4 group takes exactly one quarter.
    notes = copy.deepcopy(group)
    for i, (note, kind, units) in enumerate(zip(
        notes, ("eighth", "16th", "16th", "eighth"), (2, 1, 1, 2), strict=True
    )):
        for item in note.xpath("time-modification|dot|beam|notations/tuplet"):
            item.getparent().remove(item)
        note.find("duration").text = str(units*divisions//6)
        note.find("type").text = kind
        mod = ET.Element("time-modification")
        ET.SubElement(mod, "actual-notes").text = "6"
        ET.SubElement(mod, "normal-notes").text = "4"
        note.find("type").addnext(mod)
        if i in (0, 3):
            notation = note.find("notations")
            if notation is None:
                notation = ET.SubElement(note, "notations")
            ET.SubElement(notation, "tuplet", type="start" if i == 0 else "stop", number="1")
        if i:
            for level, action in enumerate((("begin", "begin"), ("continue", "end"), ("end",))[i-1], 1):
                beam = ET.Element("beam", number=str(level))
                beam.text = action
                notation = note.find("notations")
                if notation is None:
                    note.append(beam)
                else:
                    notation.addprevious(beam)
    return notes


def _repeat_group(bar, heads, divisions, repeated):
    from symscore.manuscript import _name

    notes = bar.findall("note")
    if (divisions % 6 or not divisions or len(notes) != (5 if repeated else 8)
            or bar.xpath("backup|forward|note/chord|note/grace|note/tie|note/lyric")
            or not bar.xpath("note/time-modification[actual-notes='3' or actual-notes='6']")):
        return False
    if repeated and (notes[-1].findtext("type") != "half"
                     or notes[-1].xpath("notations/*[not(self::ornaments)]|notations/ornaments/*[not(self::tremolo)]")):
        return False
    groups = [notes[:4]] if repeated else [notes[:4], notes[4:]]
    if len(heads) != 3 * len(groups):
        return False
    for i, group in enumerate(groups):
        optical = heads[3*i:3*i+3]
        if (group[0].find("rest") is None or group[0].findtext("type") != "eighth"
                or any(n.find("type") is None or n.find("duration") is None for n in group)
                or any(len(ev.pitches) != 1 or ev.kind for ev in optical)
                or sum(n.duration == 2 for n in optical[:2]) < 1 or optical[-1].duration not in (4,8)
                or sum(_name(n) == event.pitches[0] for n, event in zip(group[1:], optical)) < 2):
            return False
        if any(n.find("pitch") is None for n in group[1:]):
            return False
    pos = bar.index(notes[0])
    replacement = []
    for group in groups:
        replacement.extend(_sextuplet(group, divisions))
    if repeated:
        replacement.extend(copy.deepcopy(replacement))
    for n in notes:
        bar.remove(n)
    for i, n in enumerate(replacement):
        bar.insert(pos+i, n)
    return True


def recover_abbreviations(root, gray, cuts, cancel):
    """Only infer missing bars when the printed count agrees with *both* margin numbers."""
    from symscore.manuscript import Unsupported, _lines, _symbols

    part = root.find("part")
    systems = []
    for bar in part.findall("measure"):
        if not systems or bar.find("print[@new-system='yes']") is not None:
            systems.append([])
        systems[-1].append(bar)
    if len(systems) != len(cuts) or gray.shape[1] != 1800:
        return [], []
    revised, expanded = [], []
    divisions, meter = 0, None
    for index, ((top, bottom), bars) in enumerate(zip(cuts, systems)):
        if cancel and cancel.is_set():
            raise RuntimeError("OMR_CANCELLED")
        row = gray[max(0, top-45):bottom]
        bounds = []
        try:
            ink, _, middle, space = _lines(row)
            optical = _symbols(row, partial=True, boundaries=bounds)
        except Unsupported:
            optical = []
        for k, bar in enumerate(bars):
            divisions = int(bar.findtext("attributes/divisions", str(divisions)))
            time = bar.find("attributes/time")
            if time is not None:
                meter = (time.findtext("beats"), time.findtext("beat-type"))
            if len(optical) != len(bars) or meter != ("2", "4") or abs(space-17) > .75:
                continue
            left, right = bounds[k-1] if k else 125, bounds[k]
            repeated = _double_slash(ink, middle, left, right)
            if (repeated or len(optical[k]) == 6) and _repeat_group(bar, optical[k], divisions, repeated):
                revised.append(bar)
            if (index+1 == len(cuts) or k != len(bars)-1 or optical[k]
                    or len(bar.findall("note")) != 1 or bar.find("note/rest") is None
                    or bar.find("barline") is not None or not divisions):
                continue
            current = _margin_number(gray, cuts[index])
            following = _margin_number(gray, cuts[index+1])
            if not current or not following:
                continue
            count = following-current-len(bars)+1
            if not 2 <= count <= 99:
                continue
            center = (left+right)//2
            y = middle-round(2*space)
            if not all(_number(row[y-45:y+24, center-33+off:center+37+off]) == count for off in (-12, 0)):
                continue
            # Expand the original run so every rehearsal measure remains addressable.
            attrs = bar.find("attributes")
            if attrs is None:
                attrs = ET.Element("attributes")
                bar.insert(0, attrs)
            style = ET.SubElement(attrs, "measure-style")
            ET.SubElement(style, "multiple-rest").text = str(count)
            bar.find("note/rest").set("measure", "yes")
            for i in range(1, count):
                extra = ET.Element("measure")
                extra.append(copy.deepcopy(bar.find("note")))
                part.insert(part.index(bar)+i, extra)
            expanded.append((bar,count))
    if expanded:
        for i, bar in enumerate(part.findall("measure"), 1):
            bar.set("number", str(i))
    return ([int(bar.get("number")) for bar in revised],
            [(int(bar.get("number")), count) for bar, count in expanded])
