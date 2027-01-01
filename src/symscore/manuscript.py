"""Conservative optical cross-check for single-staff, treble manuscript parts.

All distances refer to a rectified staff space of 17 pixels. Unsupported layouts
reject the entire candidate. Never rescale durations or fill missing beats.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from lxml import etree as ET

from symscore.ops import serialize_musicxml
from symscore.pdf_prep import detect_individual_staves


class Unsupported(ValueError):
    """Insufficient evidence to replace the normal transcription."""


def _spans(bits):
    return np.flatnonzero(np.diff(np.r_[False, bits, False])).reshape(-1, 2)


def _lines(image):
    ink = (image < 178).astype(np.uint8)
    kernel = np.ones((1, max(1, image.shape[1] // 32)), np.uint8)
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN, kernel)
    profile = horizontal.mean(1)
    lines = _spans(profile > .13).mean(1)
    strongest = sorted(sorted(lines, key=lambda v: -profile[int(v)])[:5])
    if len(strongest) != 5:
        raise Unsupported("staff lines")
    space = (strongest[4] - strongest[0]) / 4
    if not 10 <= space <= 32 or max(abs(np.diff(strongest) - space)) > .24 * space:
        # Sloped lines sometimes split into several short peaks.
        grouped = []
        for a, b in _spans(profile > .13):
            if grouped and a - grouped[-1][1] < 6:
                grouped[-1] = (grouped[-1][0], b)
            else:
                grouped.append((a, b))
        if len(grouped) > 5:
            grouped = [(a,b) for a,b in grouped if profile[a:b].max() > .2]
        if len(grouped) != 5:
            raise Unsupported("irregular staff")
        strongest = [(a+b)/2 for a, b in grouped]
        space = (strongest[4]-strongest[0])/4
        if not 10 <= space <= 32 or max(abs(np.diff(strongest)-space)) > .24*space:
            raise Unsupported("irregular staff")
    return ink, horizontal, round(strongest[2]), space


@dataclass
class Event:
    pitches: tuple[str, ...]
    duration: int  # 32nd notes, zero for grace notes
    kind: str = ""
    slur: str = ""
    dynamic: str = ""
    articulation: str = ""


def _pitch(ink, lines, middle, x, y):
    local = lines[:, max(0, x-70):x+70].sum(1)
    peaks = [(a+b-1)/2 for a, b in _spans(local > 70) if abs((a+b)/2-middle) < 45]
    mid, space = (peaks[2], (peaks[4]-peaks[0])/4) if len(peaks) == 5 else (middle, 17)
    estimate = round((mid-y)*2/space)
    # Ledger spacing in manuscripts drifts. Count actual strokes above/below the staff.
    if abs(estimate) >= 6:
        sign = 1 if y < mid else -1
        strokes = [(a+b-1)/2 for a, b in _spans(ink[:, max(0, x-16):x+16].sum(1) >= 19)
                   if sign*(mid-(a+b)/2) > 2.45*space and sign*(y-(a+b)/2) < .55*space]
        if strokes:
            last = min(strokes) if sign == 1 else max(strokes)
            by_lines = sign*(4+2*len(strokes)+(sign*(last-y) > space*.31))
            if abs(by_lines-estimate) <= 3:
                estimate = by_lines
    return "CDEFGAB"[(estimate+6) % 7] + str(4+(estimate+6)//7)


def _beam_count(ink, x, y, radius):
    count = 0
    for start in (x-16, x+5):
        profile = ink[max(0, y-radius):y+radius+1, max(0, start):start+11].mean(1)
        count = max(count, sum(b-a >= 5 for a, b in _spans(profile > .57)))
    return int(count)


def _grace_y(plain, x, bottom):
    # A small head often stops short of the vertical stroke or crosses a line.
    area = plain[max(0, bottom-10):bottom+11, max(0, x-13):x+1].sum(1)
    peaks = [i for i, value in enumerate(area) if value >= 6]
    if not peaks:
        raise Unsupported("no cue head")
    if np.count_nonzero(area[13:] >= 6) >= 2 and area[10:12].max() <= 3:
        peaks = [i for i in peaks if i >= 13]
    return bottom - 10 + round(np.median(peaks))


def _symbols(image, radius=22, *, partial=False, boundaries=None):
    ink, lines, m, space = _lines(image)
    if abs(space-17) > .75:
        image = cv2.resize(image, None, fx=17/space, fy=17/space)
        ink, lines, m, space = _lines(image)
    plain = ink*(1-lines)
    _, _, stats, centers = cv2.connectedComponentsWithStats(plain)
    dots = [(cx, cy) for (_, _, w, h, area), (cx, cy) in zip(stats[1:], centers[1:])
            if 3 <= w <= 9 and 3 <= h <= 10 and area >= 10]
    mask = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
                            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 10)))
    _, _, stats, centers = cv2.connectedComponentsWithStats(mask)
    heads = [(round(cx), round(cy)) for (_, _, w, h, _), (cx, cy) in zip(stats[1:], centers[1:])
             if h >= 14 and w >= 10 and m-138 <= cy <= m+87]
    stems = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((27, 1), np.uint8))
    bars, current = [], []
    marks = []
    for left, y, w, h, _ in sorted(cv2.connectedComponentsWithStats(stems)[2][1:].tolist()):
        x, end = left+w//2, y+h
        if x < image.shape[1]*.08 or h < 33 or y > m+25 or end < m-60:
            continue
        near = [(u, v) for u, v in heads if -4 <= x-u <= 14 and y-8 <= v <= end+11
                and (min(abs(v-y), abs(v-end)) <= 15 or h >= 83)]
        density = int(plain[max(0, m-34):m+35, max(0, x-18):x+20].sum())
        if not near and abs(y-m+34) < 12 and abs(end-m-34) < 14:
            if density < 440 or (density > 640 and abs(y-m+34) < 6):
                if boundaries is not None:
                    boundaries.append(x)
                if density > 640:
                    if current and partial:
                        bars.append(current)
                        current, marks = [], []
                        continue
                    if current:
                        raise Unsupported("ambiguous repeat")
                    current.append(Event((), 0, "repeat"))
                bars.append(current)
                current, marks = [], []
                continue
            if w < 2:
                continue
        if not near and (end > m+64 or (end < m-45 and y < m-90 and h < 48)):
            continue
        if any(v < m-(43 if partial else 30) for _, v in near):
            near = [(u, v) for u, v in near if v < m-24]
        if marks and 4 <= x-marks[-1][0] <= 11 and current[-1].kind == "small":
            current[-1] = Event((), 0, "sharp")
            continue
        if (marks and 14 <= x-marks[-1][0] <= 26 and abs(end-marks[-1][1]) < 30
                and current[-1].kind == "small"):
            near = []
        marks.append((x, end))
        if not near:
            try:
                pitch = _pitch(ink, lines, m, x-6, _grace_y(plain, x, end))
            except Unsupported:
                if not partial:
                    raise
                current.append(Event((), 0, "ambiguous"))
                continue
            current.append(Event((pitch,), 0, "small"))
            continue
        pitches = tuple(_pitch(ink, lines, m, u, v) for u, v in sorted(near, key=lambda pt: -pt[1]))
        if current and current[-1].kind == "sharp":
            if len(pitches) != 1 or x-marks[-2][0] > 56:
                if partial:
                    current.append(Event((), 0, "ambiguous"))
                    continue
                raise Unsupported("ambiguous accidental")
            current.pop()
            pitches = (pitches[0][0]+"#"+pitches[0][1:],)
        if (partial and current and len(marks) > 1 and x-marks[-2][0] < 11
                and set(pitches).issubset(current[-1].pitches)):
            continue
        beam_y = end if abs(near[0][1]-y) < abs(near[0][1]-end) else y
        beams = _beam_count(ink, x, beam_y, radius)
        dotted = any(11 < dx-x < 35 and abs(dy-v) < 12 for dx, dy in dots for _, v in near)
        duration = 8 >> beams
        if dotted:
            duration += duration//2
        current.append(Event(pitches, duration))
    if (current and not partial) or not bars:
        raise Unsupported("missing end barline")
    return bars


def _meter(image):
    from homr import number_recognition as nr

    _, lines, m, space = _lines(image)
    start = int(np.flatnonzero(lines.any(0))[0])
    xs = range(start+round(2*space), start+round(7*space), max(2, round(space*.3)))
    reader = nr._get_reader()
    if reader is None:
        raise Unsupported("digit model unavailable")
    staff = nr.StaffLines(m-2*space+space*.22, space)
    readings = reader.read([nr.crop_at(image, x, staff) for x in xs])
    votes = Counter((r.numerator, r.denominator) for r in readings
                    if r.probability_time_signature > .97 and r.numerator and r.denominator)
    if len(votes) != 1 or max(votes.values()) < 3:
        raise Unsupported("ambiguous time signature")
    num, den = next(iter(votes))
    if num not in range(1, 13) or den not in (2, 4, 8, 16):
        raise Unsupported("unsupported time")
    return int(num), int(den)


def _decode(tokens):
    import re

    if [t[0] for t in tokens[:2]] != ["clef_G2", "keySignature_0"]:
        raise Unsupported("clef or key")
    bars, current = [], []
    chord, dynamic = False, ""
    for rhythm, pitch, lift, articulation, slur, _ in tokens[2:]:
        if rhythm == "barline":
            bars.append(current)
            current, chord, dynamic = [], False, ""
        elif rhythm == "chord":
            chord = True
        elif rhythm.startswith("dynamic_"):
            dynamic = rhythm[8:]
        elif rhythm.startswith(("note_", "rest_")):
            match = re.fullmatch(r"(note|rest)_(1|2|4|8|16|32)(\.?)(G?)", rhythm)
            if not match:
                raise Unsupported("unknown rhythm")
            kind, base, dot, grace = match.groups()
            ticks = 32//int(base)
            if dot:
                ticks += ticks//2
            if grace:
                ticks = 0
            if lift not in ("_", ".", "#"):
                raise Unsupported("accidental")
            pitches = () if kind == "rest" else (pitch[0]+("#" if lift == "#" else "")+pitch[1:],)
            if chord and current:
                current[-1].pitches = tuple(dict.fromkeys(current[-1].pitches+pitches))
            else:
                current.append(Event(pitches, ticks, kind, slur, dynamic, articulation))
            chord, dynamic = False, ""
        elif rhythm.startswith(("keySignature_", "clef_F", "clef_C", "tuplet")):
            raise Unsupported("change of key, clef or subdivision")
    if current:
        bars.append(current)
    return bars


def _combine(narrow, wide, neural, length):
    """Only accept complete rhythms. Never extend a note to fill a gap."""
    sounding = [n for n in neural if n.pitches]
    aligned = len(sounding) == len(narrow) and all(
        set(a.pitches) == set(b.pitches) for a, b in zip(sounding, narrow))
    if not aligned and len(sounding) == len(narrow) and all(
        set(a.pitches) == set(b.pitches) or (not a.duration and b.kind == "small")
        for a, b in zip(sounding, narrow)
    ):
        for model, optical in zip(sounding, narrow):
            if not model.duration:
                model.pitches = optical.pitches
        aligned = True
    # A downstroke into an adjacent flag can move a low head half a space.
    if (not aligned and len(sounding) == len(narrow) >= 2
            and any(n.kind == "rest" for n in neural)
            and any(len(n.pitches) > 1 for n in narrow)):
        diff = [(a.pitches, b.pitches) for a, b in zip(sounding, narrow)
                if set(a.pitches) != set(b.pitches)]
        if len(diff) == 1:
            a, b = diff[0]
            aligned = (len(a) == len(b) == 1 and a[0][1:] == b[0][1:]
                       and abs(ord(a[0][0])-ord(b[0][0])) == 1)
    if aligned and sum(n.duration for n in neural) == length:
        return neural, True
    for candidate in (narrow, wide):
        if (candidate and candidate[-1].duration
                and all(n.pitches and (n.duration or n.kind == "small") for n in candidate)
                and sum(n.duration for n in candidate) == length):
            return candidate, False
    raise Unsupported("rhythm or pitch disagreement")


def _assemble(rows, meter):
    length = meter[0]*32//meter[1]
    score, uncertain, repeats = [], [], []
    confirmed = 0
    for narrow, wide, predictions in rows:
        if len(narrow) != len(wide):
            raise Unsupported("barline conflict")
        i = 0
        while i < len(narrow):
            optical = narrow[i]
            if optical and optical[0].kind == "repeat":
                if len(score) < 2 or i+1 >= len(narrow) or narrow[i+1]:
                    raise Unsupported("incomplete two-measure repeat")
                repeats.append(len(score)+1)
                score.extend(score[-2:])
                i += 2
                continue
            guess = predictions[i] if i < len(predictions) else []
            bar, exact = _combine(optical, wide[i], guess, length)
            if exact:
                confirmed += 1
            else:
                uncertain.append(len(score)+1)
            score.append(bar)
            i += 1
    if not score or confirmed*3 < len(score):
        raise Unsupported("insufficient matching measures")
    return score, uncertain, repeats


_TYPES = {1: "32nd", 2: "16th", 3: "16th", 4: "eighth", 6: "eighth",
          8: "quarter", 12: "quarter", 16: "half", 24: "half", 32: "whole", 48: "whole"}


def _xml(score, meter, title, part_name, starts):
    add = ET.SubElement
    root = ET.Element("score-partwise", version="4.0")
    add(add(root, "work"), "work-title").text = title
    entry = add(add(root, "part-list"), "score-part", id="P1")
    add(entry, "part-name").text = part_name
    part = add(root, "part", id="P1")
    for num, bar in enumerate(score, 1):
        measure = add(part, "measure", number=str(num))
        if num in starts:
            add(measure, "print", {"new-system": "yes"})
        if num == 1:
            attrs = add(measure, "attributes")
            add(attrs, "divisions").text = "8"
            add(add(attrs, "key"), "fifths").text = "0"
            time = add(attrs, "time")
            add(time, "beats").text = str(meter[0])
            add(time, "beat-type").text = str(meter[1])
            clef = add(attrs, "clef")
            add(clef, "sign").text = "G"
            add(clef, "line").text = "2"
        # Only emit unambiguous pairs. An unmatched model slur must not
        # accidentally join the next phrase after optical substitution.
        active = None
        pairs = {}
        for i, item in enumerate(bar):
            if "slurStop" in item.slur and active is not None:
                pairs.setdefault(active, []).append("start")
                pairs.setdefault(i, []).append("stop")
                active = None
            if "slurStart" in item.slur:
                active = i
        for i, item in enumerate(bar):
            if item.dynamic in {"pp", "p", "mp", "mf", "f", "ff", "sfz"}:
                kind = add(add(measure, "direction", placement="below"), "direction-type")
                add(add(kind, "dynamics"), item.dynamic)
            pitches = sorted(item.pitches, key=lambda p: (p[-1], "CDEFGAB".index(p[0])))
            for k, value in enumerate(pitches or [None]):
                note = add(measure, "note")
                if not item.duration:
                    add(note, "grace", slash="yes")
                if k:
                    add(note, "chord")
                if value is None:
                    add(note, "rest")
                else:
                    pitch = add(note, "pitch")
                    add(pitch, "step").text = value[0]
                    if "#" in value:
                        add(pitch, "alter").text = "1"
                    add(pitch, "octave").text = value[-1]
                if item.duration:
                    add(note, "duration").text = str(item.duration)
                add(note, "type").text = _TYPES[item.duration or 4]
                if item.duration in (3, 6, 12, 24, 48):
                    add(note, "dot")
                if value and "#" in value:
                    add(note, "accidental").text = "sharp"
                if k == 0 and (i in pairs or item.articulation in ("fermata", "tenuto", "staccato")):
                    notation = add(note, "notations")
                    for action in pairs.get(i, []):
                        add(notation, "slur", type=action, number="1")
                    if item.articulation == "fermata":
                        add(notation, "fermata")
                    elif item.articulation in ("tenuto", "staccato"):
                        add(add(notation, "articulations"), item.articulation)
    return serialize_musicxml(root)


def transcribe(path: Path, title, part_name, progress=None, cancel=None, *, next_page=None):
    """Try a single page with explicit meter. Never use reference material."""
    if cancel and cancel.is_set():
        raise RuntimeError("OMR_CANCELLED")
    regions = detect_individual_staves(path)
    if not regions or len(regions) < 2:
        raise Unsupported("single or missing staff")
    gray = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None or gray.shape[1] < 900:
        raise Unsupported("image resolution")
    cuts = [(r["y0"], r["y1"]) for r in regions]
    if part_name in ("Cello", "Double Bass", "Viola"):
        return _read_continuation(gray, cuts, title, part_name, progress, cancel, next_page)
    try:
        meter = _meter(gray[max(0, cuts[0][0]-45):cuts[0][1]])
    except Unsupported:
        return _read_continuation(gray, cuts, title, part_name, progress, cancel, next_page)

    try:
        return _read_with_meter(gray, cuts, title, part_name, meter, progress, cancel)
    except Unsupported:
        # Tuplet brackets and multi-measure rests need the token-based writer.
        # Require independent repeat evidence before replacing a rejected page.
        raw, info = _read_continuation(gray, cuts, title, part_name, progress, cancel, next_page)
        if not info["beat_repeats"] and not info["multirests"]:
            raise
        parsed = ET.fromstring(raw, parser=ET.XMLParser(resolve_entities=False, no_network=True))
        observed = tuple(int(parsed.findtext("part/measure/attributes/time/"+key)) for key in ("beats", "beat-type"))
        if observed != meter:
            raise Unsupported("meter disagreement")
        info["meter_inferred"] = False
        info["complex_rhythm"] = True
        return raw, info


def _cpu_reader():
    """Limit the independent ONNX pools without changing process-wide settings."""
    import os

    import onnxruntime as ort
    from homr.transformer.configs import Config
    from homr.transformer.staff2score import Staff2Score

    cfg = Config()
    cfg.use_gpu_inference = False
    # Keep compatibility with HOMR installations using different model layouts.
    try:
        from homr.transformer.decoder_inference import ScoreDecoder

        files = cfg.filepaths
        if not Path(files.rhythmtokenizer).is_file():
            raise RuntimeError("Missing staff rhythm tokenizer")
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(8, max(1, (os.cpu_count() or 4) // 2))
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")

        def session(path):
            return ort.InferenceSession(path, sess_options=options, providers=["CPUExecutionProvider"])

        class Encoder:
            fp16 = False

            def __init__(self):
                self.net = session(files.encoder_path)

            def generate(self, x):
                return self.net.run(["output"], {"input": x})[0]

        class CPUReader(Staff2Score):
            def __init__(self):
                self.config = cfg
                self.encoder = Encoder()
                self.decoder=ScoreDecoder(session(files.decoder_path),False,False,config=cfg)

        return CPUReader()
    except (ImportError, AttributeError, TypeError):
        return Staff2Score(cfg)


def _read_with_meter(gray, cuts, title, part_name, meter, progress, cancel):
    from homr.staff_parsing import add_image_into_tr_omr_canvas

    model = _cpu_reader()
    rows = []
    for i, (top, bottom) in enumerate(cuts):
        if cancel and cancel.is_set():
            raise RuntimeError("OMR_CANCELLED")
        if progress:
            progress(10+int(i*70/len(cuts)), 100, f"手写谱逐行核对音高与节奏 {i+1}/{len(cuts)}")
        if cancel and cancel.is_set():
            raise RuntimeError("OMR_CANCELLED")
        full = gray[max(0, top-45):bottom]
        narrow, wide = _symbols(full), _symbols(full, 29)
        strip = gray[top+9:bottom-11, 55:-50]
        symbols = model.predict(add_image_into_tr_omr_canvas(strip))
        predictions = _decode([(s.rhythm, s.pitch, s.lift, s.articulation, s.slur, s.position)
                               for s in symbols])
        rows.append((narrow, wide, predictions))
    score, review, repeats = _assemble(rows, meter)
    starts = set()
    first = 1
    for bars, _, _ in rows[:-1]:
        first += len(bars)
        starts.add(first)
    result = _xml(score, meter, title, part_name, starts)
    return result, {"measures": len(score), "meter": list(meter), "review": review,
                    "two_bar_repeats": repeats, "staves": len(rows)}


def _errors(check):
    return Counter((item.measure_number,item.voice,item.code)
                   for item in check.issues if item.severity=="error")


def _pending_slurs(root):
    """Keep only paired model slurs in the draft. Preserve raw XML separately."""
    active = {}
    orphan = []
    for bar in root.findall("part/measure"):
        for mark in bar.findall("note/notations/slur"):
            num = mark.get("number", "1")
            if mark.get("type") == "start":
                if num in active:
                    orphan.append(active[num])
                active[num] = (int(bar.get("number")), mark)
            elif mark.get("type") == "stop" and active.pop(num, None) is None:
                orphan.append((int(bar.get("number")), mark))
    orphan.extend(active.values())
    for _, mark in orphan:
        mark.getparent().remove(mark)
    return sorted({number for number, _ in orphan})


def _read_continuation(gray, cuts, title, part_name, progress, cancel, next_page):
    """Retain an editable reading when a continuation has no printed meter.

    Keep model time signatures, voices, ties and accidentals. Do not substitute
    rests, quantize durations, or suppress validation failures.
    """
    import xml.etree.ElementTree as xml

    from homr.music_xml_generator import XmlGeneratorArguments, generate_xml
    from homr.staff_parsing import _clean_up_voice, add_image_into_tr_omr_canvas
    from homr.transformer.vocabulary import EncodedSymbol

    model = _cpu_reader()
    stream = []
    clefs = []
    for index, (top, bottom) in enumerate(cuts, 1):
        if progress:
            progress(10+int(75*(index-1)/len(cuts)), 100,
                     f"正在逐行试读 {index}/{len(cuts)}，须核对全页")
        if cancel and cancel.is_set():
            raise RuntimeError("OMR_CANCELLED")
        # Retain the clef, key signature and ledger lines on both edges.
        strip = gray[top+2:bottom-5, 26:-38]
        symbols = model.predict(add_image_into_tr_omr_canvas(strip))
        if (not symbols or symbols[0].rhythm not in {"clef_G2", "clef_F4", "clef_C3", "clef_C4"}
                or not any(s.rhythm.startswith(("note_", "rest_")) for s in symbols)):
            raise Unsupported(f"unreadable or mixed staff {index}")
        clefs.append(symbols[0].rhythm)
        stream.extend(symbols)
        stream.append(EncodedSymbol("newline"))
    if cancel and cancel.is_set():
        raise RuntimeError("OMR_CANCELLED")
    expected = {"Cello": "clef_F4", "Double Bass": "clef_F4", "Viola": "clef_C3"}.get(part_name, "clef_G2")
    if clefs.count(expected) * 2 <= len(clefs):
        raise Unsupported("mixed or unidentified clefs")
    result = generate_xml(XmlGeneratorArguments(), [_clean_up_voice(stream)], title)
    measures = result.findall("part/measure")
    if (not measures or not result.findall(".//pitch")
            or 1 + len(result.findall("part/measure/print[@new-system='yes']")) != len(cuts)):
        raise Unsupported("incomplete page")
    entry = result.find("part-list/score-part")
    entry.find("part-name").text = part_name
    # The generic writer assigns choir playback to every single staff.
    # Do not label a string part as Voice or supply a vocal MIDI preset.
    for child in list(entry):
        if child.tag in ("score-instrument", "midi-instrument"):
            entry.remove(child)
    root = ET.fromstring(xml.tostring(result, encoding="utf-8"))
    from hashlib import sha256

    # Repeated crop requests share only immutable XML for this page. A candidate
    # can be detached from its tree, so never reuse the mutable parsed nodes.
    readings={}
    def read_again(strip, meter=None):
        if cancel and cancel.is_set():
            raise RuntimeError("OMR_CANCELLED")
        key=(meter,strip.shape,sha256(strip.tobytes()).digest())
        if key in readings:
            return ET.fromstring(readings[key])
        tokens = model.predict(add_image_into_tr_omr_canvas(strip))
        if meter is None:
            alt = generate_xml(XmlGeneratorArguments(), [_clean_up_voice(tokens)], title)
        else:
            alt = generate_xml(XmlGeneratorArguments(),
                               [_clean_up_voice(tokens + [EncodedSymbol("newline")])], title, [meter])
        readings[key]=xml.tostring(alt,encoding="utf-8")
        return ET.fromstring(readings[key])

    original = serialize_musicxml(root)
    corrected, beats, rests = [], [], []
    if set(clefs) == {"clef_G2"}:
        from symscore.manuscript_repeats import recover_abbreviations
        corrected = _crosscheck_rows(root, gray, cuts, read_again, cancel)
        beats, rests = recover_abbreviations(root, gray, cuts, cancel)
    from symscore.validator import validate_musicxml

    reread = []
    if not beats and not rests:
        baseline = validate_musicxml(serialize_musicxml(root))
        if baseline.error_count:
            from symscore.manuscript_review import next_margin, retry_failed_rows

            def notify(line):
                if progress:
                    progress(85+int(12*line/len(cuts)), 100, f"复查第 {line+1} 行节拍与小节线")

            # Keep the first reading and its evidence if an alternate cannot be verified.
            trial = deepcopy(root)
            try:
                edits, _ = retry_failed_rows(trial, gray, cuts, read_again, cancel,
                                             notify, next_margin(next_page))
                if edits and validate_musicxml(serialize_musicxml(trial)).error_count < baseline.error_count:
                    root, reread = trial, edits
            except (ValueError, IndexError, TypeError, AttributeError, cv2.error) as exc:
                import logging
                logging.getLogger(__name__).warning("Staff review skipped: %s", exc)
    measures = root.findall("part/measure")
    from symscore.manuscript_groups import inspect_groups, ledger_rests
    from symscore.manuscript_patterns import verify_patterns

    # Repeat slashes often become full-measure rests. These errors are silent
    # in a duration-only check, so inspect the original strokes on valid rows too.
    trial = deepcopy(root)
    try:
        pattern_edits = verify_patterns(trial, gray, cuts, cancel)
        pattern_edits.extend(ledger_rests(trial, gray, cuts))
        if pattern_edits:
            after = validate_musicxml(serialize_musicxml(trial))
            before = validate_musicxml(serialize_musicxml(root))
            if not _errors(after) - _errors(before):
                root = trial
                reread = sorted(set(reread).union(pattern_edits))
    except (ValueError, IndexError, TypeError, AttributeError, cv2.error) as exc:
        import logging
        logging.getLogger(__name__).warning("Abbreviation check skipped: %s", exc)
    rests = [(int(m.get("number")), int(m.findtext("attributes/measure-style/multiple-rest")))
             for m in root.findall("part/measure") if m.find("attributes/measure-style/multiple-rest") is not None]
    slur_review = _pending_slurs(root)
    # Conflicting clefs and divisi can corrupt an otherwise recoverable
    # system. Retain the first result unless the new reading is a strict
    # improvement with no new voice-level validation failures.
    before = validate_musicxml(serialize_musicxml(root))
    if before.error_count:
        if progress:
            progress(98,100,"按谱号、符干和连音分组复核各声部")
        trial=deepcopy(root)
        try:
            edits=inspect_groups(trial,gray,cuts,cancel,read_again)
            if edits:
                extra_slurs = _pending_slurs(trial)
                after = validate_musicxml(serialize_musicxml(trial))
                if after.error_count < before.error_count and not _errors(after) - _errors(before):
                    root=trial
                    slur_review=sorted(set(slur_review).union(extra_slurs))
                    reread=sorted(set(reread).union(edits))
        except (ValueError, IndexError, TypeError, AttributeError, cv2.error) as exc:
            import logging
            logging.getLogger(__name__).warning("Divisi check skipped: %s", exc)
    from symscore.manuscript_groups import check_grace_clefs, verify_ledger_thirds
    from symscore.manuscript_keys import verify_alto_returns, verify_high_ties, verify_keys
    # Each review must stand on its own. An unreadable crop or a new
    # timing error must not discard a previous, independently verified edit.
    for review, args in (
        (verify_alto_returns, ()),
        (verify_keys, ()),
        (check_grace_clefs, ()),
        (verify_ledger_thirds, ()),
        (verify_high_ties, (read_again,)),
    ):
        if cancel and cancel.is_set():
            raise RuntimeError("OMR_CANCELLED")
        trial = deepcopy(root)
        try:
            changes = review(trial, gray, cuts, *args)
            if changes:
                after = validate_musicxml(serialize_musicxml(trial))
                if not _errors(after) - _errors(validate_musicxml(serialize_musicxml(root))):
                    root = trial
                    reread = sorted(set(reread).union(changes))
        except (ValueError, IndexError, TypeError, AttributeError, cv2.error) as exc:
            import logging
            logging.getLogger(__name__).warning("%s skipped: %s", review.__name__, exc)
    return serialize_musicxml(root), {
        "beat_repeats": beats, "multirests": rests, "reread": reread,
        "source_xml": original, "rhythm_review": corrected, "slur_review": slur_review,
        "measures": len(measures), "staves": len(cuts), "meter_inferred": True,
        "review": list(range(1, len(measures)+1)), "two_bar_repeats": [],
    }


def _name(note):
    pitch = note.find("pitch")
    return "" if pitch is None else pitch.findtext("step") + pitch.findtext("octave")


def _chords(bar):
    groups = []
    for note in bar.findall("note"):
        if note.find("chord") is None or not groups:
            groups.append([])
        groups[-1].append(note)
    return groups


def _match_bar(groups, optical):
    """Match by ordered note heads, tolerating a single extra model onset."""
    if len(optical) < 2 or any(n.kind or not n.pitches or not n.duration for n in optical):
        return None
    model = [set(map(_name, group)) for group in groups]
    if len(groups) == len(optical):
        if all(set(event.pitches) & chord for event, chord in zip(optical, model)):
            return list(range(len(groups)))
    elif len(groups) == len(optical)+1:
        # A slur or a ledger can become a spurious isolated event between
        # two double stops. Never drop a boundary or a whole chord.
        for j in range(1, len(groups)-1):
            if len(model[j]) != 1 or min(len(model[j-1]), len(model[j+1])) < 2:
                continue
            if all(set(e.pitches) == c for e, c in zip(optical, model[:j]+model[j+1:])):
                return [i for i in range(len(groups)) if i != j]
            if model[j] == {""} and all(set(e.pitches) & c for e, c in zip(optical, model[:j]+model[j+1:])):
                return [i for i in range(len(groups)) if i != j]
    return None


def _recover_rhythm(bar, candidates, length, divisions, second_reading):
    """Reconcile only the failed measure. Never edit a valid neighbor."""
    if any(bar.find(path) is not None for path in (
            "backup", "forward", "note/grace", "note/unpitched", "note/lyric")):
        return False
    groups = _chords(bar)
    matches = []
    for candidate in candidates:
        if sum(event.duration for event in candidate) != length:
            continue
        indices = _match_bar(groups, candidate)
        if indices is not None:
            matches.append((candidate, indices))
    if len(matches) != 1:
        return False
    optical, indices = matches[0]
    if any(event.duration*divisions % 8 for event in optical):
        return False
    # For a rest detected between double stops, also require a second
    # crop that independently reads the same rhythm without that rest.
    omitted_rest = any(i not in indices and group[0].find("rest") is not None
                       for i, group in enumerate(groups))
    if omitted_rest:
        other, scale = second_reading()
        if other is None or scale <= 0:
            return False
        alternate = _chords(other)
        if len(alternate) != len(optical) or any(
            not set(map(_name, chord)) & set(event.pitches)
            or int(chord[0].findtext("duration", "-1")) * 8 != event.duration * scale
            for chord, event in zip(alternate, optical)
        ):
            return False
    changes = []
    for index, event in zip(indices, optical):
        notes = groups[index]
        names = set(map(_name, notes))
        if not omitted_rest and set(event.pitches) - names:
            return False
        changes.append((notes, event))
    if any(i not in indices and any(n.find("tie") is not None for n in group)
           for i, group in enumerate(groups)):
        return False
    if any(n.find("type") is None or n.find("duration") is None for notes, _ in changes for n in notes):
        return False
    for i, group in enumerate(groups):
        if i in indices:
            continue
        for note in group:
            for slur in note.findall("notations/slur"):
                target = groups[i+1][0]
                node = target.find("notations")
                if node is None:
                    node = ET.SubElement(target, "notations")
                node.append(slur)
            bar.remove(note)
    for notes, event in changes:
        for note in notes:
            for element in note.xpath("beam|time-modification|notations/tuplet|dot"):
                element.getparent().remove(element)
            note.find("duration").text = str(event.duration*divisions//8)
            kind = note.find("type")
            kind.text = _TYPES[event.duration]
            if event.duration in (3, 6, 12, 24, 48):
                kind.addnext(ET.Element("dot"))
    return True


def _recover_voices(bar, other, divisions, other_div):
    """Check if a second crop removes a duplicated leading event in divisi."""
    if (bar.find("backup") is None or other.find("backup") is None
            or other.find("attributes") is not None or bar.find("attributes") is not None):
        return False
    def sequence(measure):
        return [(_name(n), n.findtext("voice"), n.findtext("pitch/alter", "0"))
                for n in measure.findall("note")]
    original, replacement = sequence(bar), sequence(other)
    if not replacement or original[1:] != replacement or replacement[0][0] or not original[0][0]:
        return False
    if any(int(d.text)*divisions % other_div for d in other.findall("*/duration")):
        return False
    for d in other.findall("*/duration"):
        d.text = str(int(d.text)*divisions//other_div)
    for n in bar.xpath("note|backup|forward"):
        bar.remove(n)
    for n in other.xpath("note|backup|forward"):
        bar.append(n)
    return True


def _crosscheck_rows(root, gray, cuts, read_again, cancel):
    from symscore.validator import validate_musicxml

    def errors():
        return {issue.measure_number for issue in validate_musicxml(serialize_musicxml(root)).issues
                if issue.code == "measure_duration_mismatch"}

    import copy
    failed = errors()
    systems = []
    for bar in root.findall("part/measure"):
        if not systems or bar.find("print[@new-system='yes']") is not None:
            systems.append([])
        systems[-1].append(bar)
    divisions, length = 0, 0
    corrected = []
    for row, (top, bottom) in zip(systems, cuts, strict=True):
        candidates = None
        alternate = None
        for index, bar in enumerate(row):
            if cancel and cancel.is_set():
                raise RuntimeError("OMR_CANCELLED")
            if bar.find("attributes/divisions") is not None:
                divisions = int(bar.findtext("attributes/divisions"))
            if bar.find("attributes/time") is not None:
                length = int(bar.findtext("attributes/time/beats"))*32//int(bar.findtext("attributes/time/beat-type"))
            number = bar.get("number")
            if number not in failed or not length or not divisions:
                continue
            original = copy.deepcopy(bar)
            if bar.find("backup") is not None:
                if alternate is None:
                    alternate = read_again(gray[top:bottom, 58:-45])
                others = alternate.findall("part/measure")
                if len(others) != len(row):
                    continue
                other_div_txt = (alternate.findtext("part/measure/attributes/divisions") or "").strip()
                if not other_div_txt.isdigit() or int(other_div_txt) <= 0:
                    continue
                other_div = int(other_div_txt)
                changed = _recover_voices(bar, others[index], divisions, other_div)
            else:
                if candidates is None:
                    try:
                        candidates = _symbols(gray[max(0, top-45):bottom], partial=True)
                    except Unsupported:
                        candidates = []
                options = [candidates[index]] if len(candidates) == len(row) else candidates
                def second_reading(top=top, bottom=bottom, row=row, index=index):
                    extra = read_again(gray[top+9:bottom-11, 55:-50])
                    others = extra.findall("part/measure")
                    div_txt = (extra.findtext("part/measure/attributes/divisions") or "").strip()
                    if len(others) != len(row) or not div_txt.isdigit() or int(div_txt) <= 0:
                        return None, 0
                    return others[index], int(div_txt)
                changed = _recover_rhythm(bar, options, length, divisions, second_reading)
            if not changed:
                continue
            remaining = errors()
            if number in remaining or not remaining.issubset(failed):
                bar.getparent().replace(bar, original)
            else:
                corrected.append(int(number))
                failed = remaining
    return corrected


def transcribe_part(pages, title, part_name, destination, progress=None, cancel=None):
    """Join consecutive scans of one part only, with the original page breaks."""
    from symscore.validator import parse_musicxml

    summary = {"beat_repeats": [], "multirests": [], "complex_rhythm": False,
               "measures": 0, "staves": 0, "review": [], "two_bar_repeats": [],
               "meter_inferred": False, "rhythm_review": [], "slur_review": [], "reread": [], "octave_review": [], "page_starts": []}
    result = None
    for index, page in enumerate(pages):
        if index and page["page"] != pages[index-1]["page"] + 1:
            raise Unsupported("nonconsecutive pages")

        def report(done, total, message, index=index, page=page):
            if progress:
                progress(6+int(85*(index+done/total)/len(pages)), 100, f"第 {page['page']} 页 · {message}")

        next_page = None
        if index+1 < len(pages) and pages[index+1]["page"] == page["page"]+1:
            next_page = Path(pages[index+1]["image_path"])
        raw, info = transcribe(Path(page["image_path"]), title, part_name, report, cancel,
                               next_page=next_page)
        root = parse_musicxml(raw)
        part = root.find("part")
        measures = part.findall("measure")
        first = measures[0]
        offset = summary["measures"]
        meter = [int(first.findtext(f"attributes/time/{key}")) for key in ("beats", "beat-type")]
        if index == 0:
            result = root
            summary["meter"] = meter
        else:
            if not info.get("meter_inferred") or meter != summary["meter"]:
                raise Unsupported("possible part or meter change")
            if (not summary["meter_inferred"] and not summary["complex_rhythm"]
                    and meter == [2,4] and first.findtext("attributes/clef/sign")=="G"):
                from symscore.manuscript_octaves import verify_octaves
                from symscore.validator import validate_musicxml
                path=Path(page["image_path"])
                gray=cv2.imdecode(np.fromfile(path,dtype=np.uint8),cv2.IMREAD_GRAYSCALE)
                regions=detect_individual_staves(path) or []
                if gray is not None and regions:
                    cuts=[(r["y0"],r["y1"]) for r in regions]
                    trial=deepcopy(root)
                    try:
                        matched=verify_octaves(result.find("part"),trial,gray,cuts,cancel)
                        if matched and not validate_musicxml(serialize_musicxml(trial)).error_count:
                            info["reread"]=sorted(set(info.get("reread",[])).union(matched))
                            info["octave_review"]=matched
                            measures=trial.findall("part/measure")
                            first=measures[0]
                    except (ValueError,IndexError,TypeError,AttributeError,cv2.error) as exc:
                        import logging
                        logging.getLogger(__name__).warning("Octave check skipped: %s",exc)
            first.insert(0, ET.Element("print", {"new-page": "yes"}))
            for no, bar in enumerate(measures, offset+1):
                bar.set("number", str(no))
                result.find("part").append(bar)
        if info.get("source_xml"):
            (destination / f"page_{page['page']:03d}.unverified.musicxml").write_bytes(info["source_xml"])
        summary["page_starts"].append(offset + 1)
        summary["measures"] += len(measures)
        summary["staves"] += info["staves"]
        summary["meter_inferred"] |= info.get("meter_inferred", False)
        summary["complex_rhythm"] |= info.get("complex_rhythm", False)
        summary["multirests"].extend((offset + i, n) for i, n in info.get("multirests", []))
        for key in ("review", "two_bar_repeats", "rhythm_review", "slur_review", "beat_repeats", "reread", "octave_review"):
            summary[key].extend(offset + n for n in info.get(key, []))
    if result is None:
        raise Unsupported("no pages")
    return serialize_musicxml(result), summary
