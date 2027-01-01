"""Lossless measure-level, structural & part-level MusicXML editor for inline workbench fine-tuning."""

from __future__ import annotations

import copy
import math
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

from lxml import etree

from symscore.ops import _format_num_frac, measure_extent, serialize_musicxml
from symscore.validator import TYPE_TO_QUARTERS as _TYPE_TO_QUARTERS
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml, read_meter


def _renumber_measures(part: etree._Element) -> None:
    """Keep 1-based sequential measure numbers clean after insert/delete/merge."""
    has_pickup = False
    measures = part.findall("./measure")
    if measures and (measures[0].get("number") == "0" or measures[0].get("implicit") == "yes"):
        has_pickup = True
    start = 0 if has_pickup else 1
    for idx, m in enumerate(measures):
        m.set("number", str(start + idx))


def _running_measure_context(
    part: etree._Element, target_measure_num: str, *, at_end: bool = False
) -> tuple[int, str, Fraction | None, etree._Element]:
    divisions = 1
    time_sig = "4/4"
    expected_q = Fraction(4)
    bars = part.findall("./measure")
    if sum(m.get("number") == str(target_measure_num) for m in bars) > 1:
        raise ValueError(f"小节号 {target_measure_num} 重复，请在画布中选择要编辑的小节")
    for m in bars:
        is_target = m.get("number") == str(target_measure_num)
        seen_timed_event = False
        for attr in m:
            if attr.tag in ("note", "backup", "forward"):
                seen_timed_event = True
            if attr.tag != "attributes" or (is_target and seen_timed_event and not at_end):
                continue
            d_txt = attr.findtext("divisions")
            if d_txt:
                try:
                    d_val = int(d_txt.strip())
                    if d_val > 0:
                        divisions = d_val
                except ValueError:
                    pass
            t = attr.find("time")
            if t is not None:
                try:
                    if t.find("senza-misura") is not None:
                        time_sig, expected_q = "senza misura", None
                    else:
                        time_sig, expected_q = read_meter(t)
                except ValueError:
                    pass
        if is_target:
            return divisions, time_sig, expected_q, m
    raise ValueError(f"Measure '{target_measure_num}' not found in part '{part.get('id')}'")


def _find_part(root: etree._Element, part_id: str) -> etree._Element | None:
    for p in root.findall("./part"):
        if p.get("id") == part_id:
            return p
    return None


def _find_score_part(root: etree._Element, part_id: str) -> etree._Element | None:
    for sp in root.findall("./part-list/score-part"):
        if sp.get("id") == part_id:
            return sp
    return None


def get_measure_detail(source: Path | str | bytes, part_id: str, measure_number: str) -> dict[str, Any]:
    """Read editable note/chord/tie/slur/bowing/fingering/cue & direction markings for one measure."""
    root = parse_musicxml(source)
    part = _find_part(root, part_id)
    if part is None:
        raise ValueError(f"Part '{part_id}' not found")
    divisions, time_sig, expected_q, measure = _running_measure_context(part, measure_number)

    notes_out: list[dict[str, Any]] = []
    rhythm = []
    current_units = divisions
    for n in measure:
        if n.tag == "attributes" and n.find("divisions") is not None:
            current_units = int(n.findtext("divisions") or "0")
        if n.tag != "note":
            continue
        idx = len(notes_out)
        is_rest = n.find("rest") is not None
        unpitched = n.find("unpitched")
        is_cue = n.find("cue") is not None
        is_chord = n.find("chord") is not None
        is_grace = n.find("grace") is not None
        voice = (n.findtext("voice") or "1").strip()
        try:
            dur_divs = int((n.findtext("duration") or "0").strip()) if not is_grace else 0
        except ValueError:
            dur_divs = 0
        dur_q = float(Fraction(dur_divs, current_units)) if current_units > 0 else 0.0
        ntype = (n.findtext("type") or "").strip()
        dotted = n.find("dot") is not None
        rhythm.append({
            "whole_rest": n.find("rest[@measure='yes']") is not None,
            "dots": len(n.findall("dot")),
            "tuplet": n.find("time-modification") is not None,
        })

        step = None
        alter = 0
        octave = 4
        if not is_rest and n.find("pitch") is not None:
            p = n.find("pitch")
            step = (p.findtext("step") or "C").strip()
            try:
                alter = float(p.findtext("alter") or "0")
                if not math.isfinite(alter):
                    raise ValueError("Invalid alteration")
                if alter.is_integer():
                    alter = int(alter)
            except ValueError:
                alter = 0
            try:
                octave = int((p.findtext("octave") or "4").strip())
            except ValueError:
                octave = 4

        bow = None
        fingering = ""
        if n.find(".//notations/technical/down-bow") is not None:
            bow = "down-bow"
        elif n.find(".//notations/technical/up-bow") is not None:
            bow = "up-bow"
        fing_el = n.find(".//notations/technical/fingering")
        if fing_el is not None and fing_el.text:
            fingering = fing_el.text.strip()

        articulation = None
        for art in ("staccato", "accent", "tenuto", "strong-accent"):
            if n.find(f".//notations/articulations/{art}") is not None:
                articulation = art
                break

        tie_types = [t.get("type") for t in n.findall("tie") if t.get("type")]
        tie = "both" if ("start" in tie_types and "stop" in tie_types) else (tie_types[0] if tie_types else None)

        slur_types = [s.get("type") for s in n.findall(".//notations/slur") if s.get("type")]
        slur = slur_types[0] if slur_types else None

        notehead = (n.findtext("notehead") or "").strip()

        notes_out.append(
            {
                "index": idx,
                "voice": voice,
                "is_rest": is_rest,
                **({
                    "is_unpitched": True,
                    "display_step": unpitched.findtext("display-step"),
                    "display_octave": int(unpitched.findtext("display-octave"))
                    if (unpitched.findtext("display-octave") or "").isdecimal() else None,
                } if unpitched is not None else {}),
                "is_cue": is_cue,
                "is_chord": is_chord,
                "is_grace": is_grace,
                "step": step,
                "alter": alter,
                "octave": octave,
                "type": ntype,
                "dotted": dotted,
                "duration_quarters": dur_q,
                "bow": bow,
                "fingering": fingering,
                "articulation": articulation,
                "tie": tie,
                "slur": slur,
                "notehead": notehead,
            }
        )

    rehearsal = measure.findtext(".//direction-type/rehearsal") or ""
    words = [(w.text or "").strip() for w in measure.findall(".//direction-type/words") if (w.text or "").strip()]
    dynamics = [d.tag for d in measure.findall(".//direction-type/dynamics/*")]

    movements = []
    try:
        actual = float(measure_extent(measure, divisions, movements=movements)[0])
    except (ValueError, ZeroDivisionError):
        actual = None
    return {
        "part_id": part_id,
        "actual_quarters": actual,
        "movements": movements if actual is not None else [],
        "measure_number": str(measure_number),
        "divisions": divisions,
        "time_sig": time_sig,
        "expected_quarters": float(expected_q) if expected_q is not None else None,
        "rehearsal": rehearsal.strip(),
        "words": words,
        "dynamics": dynamics,
        "notes": notes_out,
        "rhythm": rhythm,
    }


def _edit_markings(note, ev, previous):
    """Change only the explicitly edited marks. Keep all unrelated engraving."""
    def container(tag):
        parent = note.find("notations")
        if parent is None:
            parent = etree.Element("notations")
            pos = next((i for i, n in enumerate(note) if n.tag in ("lyric", "play", "listen")), len(note))
            note.insert(pos, parent)
        if not tag:
            return parent
        sub = parent.find(tag)
        return sub if sub is not None else etree.SubElement(parent, tag)

    for field, group, allowed in (
        ("bow", "technical", ("down-bow", "up-bow")),
        ("fingering", "technical", ()),
        ("articulation", "articulations", ("staccato", "accent", "tenuto", "strong-accent")),
    ):
        value = ev.get(field)
        if previous[field] == value:
            continue
        if allowed and value and value not in allowed:
            raise ValueError(f"Unsupported {field}")
        old = "fingering" if field == "fingering" else previous[field]
        target = note.find(f"notations/{group}/{old}") if old else None
        if target is not None and not value:
            target.getparent().remove(target)
        elif value:
            tag = "fingering" if field == "fingering" else value
            if target is None:
                target = etree.SubElement(container(group), tag)
            else:
                target.tag = tag
            if field == "fingering":
                target.text = str(value).strip()
    for field in ("slur", "tie"):
        value = ev.get(field)
        if previous[field] == value:
            continue
        if value and value not in ("start", "stop", "both"):
            raise ValueError(f"Unsupported {field}")
        tag = "tied" if field == "tie" else "slur"
        existing = note.findall(f"notations/{tag}")
        if field == "slur" and len(existing) > 1:
            raise ValueError("同一个音上有多条连线，请在画布中选择要修改的连线")
        number = existing[0].get("number", "1") if existing else "1"
        for mark in existing:
            mark.getparent().remove(mark)
        if field == "tie":
            for mark in note.findall("tie"):
                note.remove(mark)
        for action in (["stop", "start"] if value == "both" else [value] if value else []):
            if field == "tie":
                index = next((i for i, n in enumerate(note)
                              if n.tag not in ("grace", "cue", "chord", "pitch", "rest", "unpitched", "duration", "tie")), len(note))
                note.insert(index, etree.Element("tie", type=action))
                etree.SubElement(container(None), tag, type=action)
            else:
                etree.SubElement(container(None), tag, type=action, number=number)


def _alter_text(value):
    """Keep finite decimal alterations in semitones, including quarter tones."""
    number = float(value or 0)
    if not math.isfinite(number):
        raise ValueError("Invalid alteration")
    return str(int(number)) if number.is_integer() else format(Decimal(str(number)), "f")


def _initial_attributes(measure):
    for child in measure:
        if child.tag in ("note", "backup", "forward"):
            break
        if child.tag == "attributes":
            yield child


def _opening_attributes(measure):
    attr = next(_initial_attributes(measure), None)
    if attr is None:
        attr = etree.Element("attributes")
        position = 0
        for node in measure:
            if node.tag != "print" and not (node.tag == "barline" and node.get("location") == "left"):
                break
            position += 1
        measure.insert(position, attr)
    return attr


def _has_opening_units(measure):
    return any(attr.find("divisions") is not None for attr in _initial_attributes(measure))


def _insert_divisions_ordered(attr, field):
    """Insert <divisions> strictly after the last <footnote>/<level> child, even across XML comments/PIs (GM8_01/GM9_01)."""
    last_fl = None
    for child in attr:
        if child.tag in ("footnote", "level"):
            last_fl = child
    if last_fl is not None:
        last_fl.addnext(field)
    else:
        attr.insert(0, field)


def _set_divisions(measure, units):
    init_attrs = _initial_attributes(measure)
    attr = next((a for a in init_attrs if a.find("divisions") is not None), None)
    if attr is None:
        attr = _opening_attributes(measure)
    field = attr.find("divisions")
    if field is None:
        field = etree.Element("divisions")
        _insert_divisions_ordered(attr, field)
    for child in list(field):
        field.remove(child)
    field.text = str(units)
    # GM9_03: Remove any extra opening <divisions> so duplicate opening attributes cannot leave stale units!
    for other in list(init_attrs):
        if other is attr:
            continue
        for extra_d in list(other.findall("divisions")):
            other.remove(extra_d)
        if len(other) == 0:
            measure.remove(other)


def _increase_precision(part, measure, divisions, required):
    div_f = Fraction(divisions)
    req_f = Fraction(required)
    if div_f == req_f:
        return
    ratio = req_f / div_f
    if ratio.denominator != 1 or measure.xpath(
        "attributes[preceding-sibling::note or preceding-sibling::forward or preceding-sibling::backup]/divisions"
    ):
        raise ValueError("小节内时值单位变化，请在原生画布核对")
    factor = ratio.numerator
    for node in measure.xpath(
        "note/duration|backup/duration|forward/duration|direction/offset|harmony/offset|"
        "sound/offset|direction/sound/offset|listening/offset|direction/listening/offset|figured-bass/duration"
    ):
        raw_txt = "".join(node.itertext()).strip()
        if raw_txt:
            for child in list(node):
                node.remove(child)
            node.text = _format_num_frac(Fraction(Decimal(raw_txt)) * factor)
    for node in measure.xpath(
        "note[@attack or @release]|note/grace[@make-time]|note/notations/technical/bend/release[@offset]|"
        "note/notations/slur[@bezier-offset or @bezier-offset2]|note/notations/tied[@bezier-offset or @bezier-offset2]"
    ):
        for name in ("attack", "release", "make-time", "offset", "bezier-offset", "bezier-offset2"):
            if node.get(name) is not None:
                node.set(name, _format_num_frac(Fraction(Decimal(node.get(name).strip())) * factor))
    # GM9_09: Keep existing <sound divisions="..."> and <barline divisions="..."> synchronized with bar units!
    for node in measure.xpath("sound[@divisions]|direction/sound[@divisions]|barline[@divisions]"):
        raw_d = (node.get("divisions") or "").strip()
        if raw_d:
            node.set("divisions", _format_num_frac(Fraction(Decimal(raw_d)) * factor))
    _set_divisions(measure, _format_num_frac(req_f))
    bars = part.findall("measure")
    index = bars.index(measure)
    if index + 1 < len(bars) and not _has_opening_units(bars[index + 1]):
        _set_divisions(bars[index + 1], _format_num_frac(div_f))


def _retime_notes(part, measure, divisions, events, old):
    """Keep note objects and interleaved markings when editing written durations."""
    updates = {}
    required = divisions
    for n, ev, prior in zip(measure.findall("note"), events, old, strict=True):
        if (ev["type"],ev["dotted"]) == (prior["type"],prior["dotted"]):
            continue
        if n.xpath("time-modification|dot[2]|grace") or ev["type"] not in _TYPE_TO_QUARTERS:
            raise ValueError("此节奏含连音或特殊时值，请在原生画布修改")
        length = _TYPE_TO_QUARTERS[ev["type"]] * (Fraction(3,2) if ev["dotted"] else 1)
        required = math.lcm(required, length.denominator)
        updates[n] = (length,ev)
    if not updates:
        return
    if measure.xpath("attributes[preceding-sibling::note]/divisions"):
        raise ValueError("小节内时值单位变化，请在原生画布修改")
    _increase_precision(part, measure, divisions, required)
    cursor = new_cursor = 0
    for item in measure:
        if item.tag not in ("note","forward","backup") or item.find("grace") is not None:
            continue
        duration = item.find("duration")
        if duration is None:
            raise ValueError("缺少音符时值，请先核对原稿")
        prior = int(duration.text)
        if item.tag == "backup":
            cursor -= prior
            if cursor < 0 or new_cursor <= cursor:
                raise ValueError("时值修改后无法保留声部起点")
            duration.text = str(new_cursor - cursor)
            new_cursor = cursor
            continue
        if item in updates:
            length, ev = updates[item]
            duration.text = str(int(length * required))
            kind = item.find("type")
            if kind is None:
                kind = etree.Element("type")
                at = next((item.index(child) for child in item if child.tag in
                           {"dot","accidental","stem","staff","notehead","notations","beam","lyric"}),len(item))
                item.insert(at,kind)
            kind.text = ev["type"]
            dot = item.find("dot")
            if ev["dotted"] and dot is None:
                kind.addnext(etree.Element("dot"))
            elif not ev["dotted"] and dot is not None:
                item.remove(dot)
            rest = item.find("rest")
            if rest is not None:
                rest.attrib.pop("measure",None)
        if item.find("chord") is None:
            cursor += prior
            new_cursor += int(duration.text)


def _edit_note(note, ev, prev):
    if prev.get("is_unpitched") and any(ev.get(k, prev[k]) != prev[k] for k in ("step", "alter", "octave", "bow")):
        raise ValueError("无固定音高记谱不能设置发声音高或弓法，请在画布修改谱表位置")
    _edit_markings(note, ev, prev)
    pitch = note.find("pitch")
    if pitch is None or all(ev.get(k) == prev[k] for k in ("step", "alter", "octave")):
        return
    if ev.get("step") not in tuple("ABCDEFG") or str(ev.get("octave")) not in tuple("0123456789"):
        raise ValueError("Invalid pitch")
    pitch.find("step").text = ev["step"]
    pitch.find("octave").text = str(int(ev["octave"]))
    if ev.get("alter") != prev["alter"]:
        alter = pitch.find("alter")
        if alter is None:
            alter = etree.Element("alter")
            pitch.find("step").addnext(alter)
        alter.text = _alter_text(ev["alter"])
    for acc in note.findall("accidental"):
        note.remove(acc)


def _reuse_note(note, event, prior, voice):
    """Keep original engraving, lyrics and playback data when restructuring voices."""
    rest = bool(event.get("is_rest"))
    if rest != prior["is_rest"]:
        old = note.find("pitch" if rest else "rest")
        if old is None:
            raise ValueError("无法在此处切换休止符")
        new = etree.Element("rest" if rest else "pitch")
        if not rest:
            etree.SubElement(new, "step").text = "C"
            etree.SubElement(new, "octave").text = "4"
            event = {**event, "step": event.get("step") or "C"}
            prior = {**prior, "step": None, "alter": 0, "octave": None}
        else:
            for detail in note.xpath("accidental|stem|notehead|notehead-text"):
                note.remove(detail)
            event = {**event, "tie": None, "fingering": "", "bow": None}
        note.replace(old, new)
    for field, tag in (("is_cue", "cue"), ("is_chord", "chord")):
        if bool(event.get(field)) == prior[field]:
            continue
        if event.get(field):
            at = sum(item.tag == "grace" or (tag == "chord" and item.tag == "cue") for item in note)
            note.insert(at, etree.Element(tag))
        else:
            note.remove(note.find(tag))
    if prior["voice"] != voice:
        current = note.find("voice")
        if current is None:
            current = etree.Element("voice")
            pos = next((i for i, n in enumerate(note) if n.tag not in
                        ("grace", "cue", "chord", "pitch", "rest", "duration", "tie", "instrument")), len(note))
            note.insert(pos, current)
        current.text = voice
    _edit_note(note, event, prior)


def update_measure_notes(
    source: Path | str | bytes,
    part_id: str,
    measure_number: str,
    notes: list[dict[str, Any]],
) -> bytes:
    """Replace the note list of one measure cleanly (preserving chords, ties, slurs, bowings, fingerings & directions)."""
    root = parse_musicxml(source)
    part = _find_part(root, part_id)
    if part is None:
        raise ValueError(f"Part '{part_id}' not found")
    divisions, _, _, measure = _running_measure_context(part, measure_number)

    # Keep notation not represented by the inline editor on the original note.
    existing = measure.findall("note")
    if existing and not notes:
        raise ValueError("请保留休止符或使用删除小节，不能保存空小节")
    indexed = {}
    for event in notes:
        index = event.get("index")
        if index is None:
            continue
        if type(index) is not int or not 0 <= index < len(existing) or index in indexed:
            raise ValueError("音符索引已失效或重复，请重新载入该小节")
        indexed[index] = event
    old = get_measure_detail(source, part_id, measure_number)["notes"] if indexed else []
    if isinstance(source, bytes) and notes == old and len(existing) == len(notes):
        return source
    editable = {"step", "alter", "octave", "bow", "fingering", "articulation", "tie", "slur", "type", "dotted"}
    if (existing and len(notes) == len(existing) == len(indexed)
            and all(all(ev.get(k) == value for k, value in prev.items() if k not in editable)
                    and "type" in ev and "dotted" in ev for ev, prev in zip(notes, old, strict=True))):
        _retime_notes(part, measure, divisions, notes, old)
        for note, ev, prev in zip(existing, notes, old, strict=True):
            _edit_note(note, ev, prev)
        _sanitize_musicxml40_xsd_quirks(part)
        return serialize_musicxml(root, sanitize_xsd=False)
    if any(measure.find(path) is not None for path in
           ("note/time-modification", "note/unpitched", "note/staff", "forward", "note/dot[2]")):
        raise ValueError("复杂节奏或跨谱表编辑请使用原生乐谱画布，原小节已保留")
    if measure.find("backup") is not None:
        moves = []
        measure_extent(measure, divisions, movements=moves)
        if any(move.get("resume", 0) != 0 for move in moves):
            raise ValueError("声部起点错开，请在原生画布调整音符顺序或声部")
    if measure.xpath("attributes[preceding-sibling::note]"):
        raise ValueError("小节中途有属性变化，请在画布中编辑")
    retained = {i: {**old[i], **event} for i, event in indexed.items()}
    if any(bool(event["is_grace"]) != old[i]["is_grace"] for i, event in retained.items()):
        raise ValueError("请在画布中转换倚音")
    needed_div = divisions
    for event in notes:
        if event.get("is_grace"):
            continue
        duration = _TYPE_TO_QUARTERS.get(event.get("type") or "quarter")
        if duration:
            if event.get("dotted"):
                duration *= Fraction(3, 2)
            needed_div = math.lcm(needed_div, duration.denominator)
    _increase_precision(part, measure, divisions, needed_div)
    divisions = needed_div

    if retained:
        _retime_notes(part, measure, divisions, [retained.get(i, prev) for i, prev in enumerate(old)], old)
    # Keep mid-bar directions next to their preceding surviving note.
    by_node = {note: i for i, note in enumerate(existing)}
    following = {}
    trailing_barlines = []
    anchor = None
    for child in list(measure):
        if child.tag == "note":
            if by_node[child] in retained:
                anchor = by_node[child]
            measure.remove(child)
        elif child.tag == "backup":
            anchor = None
            measure.remove(child)
        elif child.tag == "barline" and child.get("location", "right") == "right":
            trailing_barlines.append(child)
            measure.remove(child)
        elif anchor is not None:
            following.setdefault(anchor, []).append(child)
            measure.remove(child)

    voices_order: list[str] = []
    by_voice: dict[str, list[dict[str, Any]]] = {}
    for ev in notes:
        v = str(ev.get("voice") or "1").strip()
        if v not in by_voice:
            voices_order.append(v)
            by_voice[v] = []
        by_voice[v].append(ev)

    prev_voice_divs = 0
    for v_idx, v in enumerate(voices_order):
        if v_idx > 0 and prev_voice_divs > 0:
            bkp = etree.SubElement(measure, "backup")
            etree.SubElement(bkp, "duration").text = str(prev_voice_divs)
        voice_divs = 0
        previous = None
        for ev in by_voice[v]:
            if ev.get("is_chord") and (
                previous is None or previous.get("is_rest") or ev.get("is_rest")
                or bool(previous.get("is_grace")) != bool(ev.get("is_grace"))
            ):
                raise ValueError("和弦需要同一声部的前一个音符，不能附加到休止符")
            previous = ev
            index = ev.get("index")
            if index is not None:
                original = existing[index]
                _reuse_note(original, retained[index], old[index], v)
                if not ev.get("is_grace") and not ev.get("is_chord"):
                    voice_divs += int(original.findtext("duration", "0"))
                measure.append(original)
                measure.extend(following.get(index, []))
                continue
            n_el = etree.SubElement(measure, "note")
            if ev.get("is_cue"):
                etree.SubElement(n_el, "cue")
            if ev.get("is_grace"):
                etree.SubElement(n_el, "grace")
            if ev.get("is_chord"):
                etree.SubElement(n_el, "chord")

            is_rest = bool(ev.get("is_rest"))
            if is_rest:
                etree.SubElement(n_el, "rest")
            else:
                p_el = etree.SubElement(n_el, "pitch")
                step = str(ev.get("step") or "C").upper()
                octave = ev.get("octave") if ev.get("octave") is not None else 4
                if step not in tuple("ABCDEFG") or str(octave) not in tuple("0123456789"):
                    raise ValueError("无效音名或八度")
                etree.SubElement(p_el, "step").text = step
                alt = _alter_text(ev.get("alter"))
                if alt != "0":
                    etree.SubElement(p_el, "alter").text = alt
                etree.SubElement(p_el, "octave").text = str(octave)

            ntype = str(ev.get("type") or "quarter")
            dotted = bool(ev.get("dotted"))
            if ntype not in _TYPE_TO_QUARTERS:
                raise ValueError(f"不支持的时值 {ntype}")
            base_q = _TYPE_TO_QUARTERS[ntype]
            if dotted:
                base_q = base_q * Fraction(3, 2)
            ticks = base_q * divisions
            if ticks.denominator != 1:
                raise ValueError("当前精度不能精确保存该音符")
            dur_divs = ticks.numerator
            if not ev.get("is_grace"):
                etree.SubElement(n_el, "duration").text = str(dur_divs)
                if not ev.get("is_chord"):
                    voice_divs += dur_divs

            tie = ev.get("tie")
            if tie == "both":
                etree.SubElement(n_el, "tie", type="stop")
                etree.SubElement(n_el, "tie", type="start")
            elif tie in ("start", "stop"):
                etree.SubElement(n_el, "tie", type=tie)

            etree.SubElement(n_el, "voice").text = v
            etree.SubElement(n_el, "type").text = ntype
            if dotted:
                etree.SubElement(n_el, "dot")
            if ev.get("notehead"):
                etree.SubElement(n_el, "notehead").text = str(ev["notehead"])

            bow = ev.get("bow")
            fingering = str(ev.get("fingering") or "").strip()
            art = ev.get("articulation")
            slur = ev.get("slur")
            if bow or fingering or art or tie or slur:
                notations = etree.SubElement(n_el, "notations")
                if tie == "both":
                    etree.SubElement(notations, "tied", type="stop")
                    etree.SubElement(notations, "tied", type="start")
                elif tie in ("start", "stop"):
                    etree.SubElement(notations, "tied", type=tie)
                if slur in ("start", "stop"):
                    etree.SubElement(notations, "slur", type=slur, number="1")
                if bow or fingering:
                    tech = etree.SubElement(notations, "technical")
                    if bow in ("down-bow", "up-bow"):
                        etree.SubElement(tech, bow)
                    if fingering:
                        etree.SubElement(tech, "fingering").text = fingering
                if art in ("staccato", "accent", "tenuto", "strong-accent"):
                    arts = etree.SubElement(notations, "articulations")
                    etree.SubElement(arts, art)
        prev_voice_divs = voice_divs

    for bl in trailing_barlines:
        measure.append(bl)

    _sanitize_musicxml40_xsd_quirks(part)
    return serialize_musicxml(root, sanitize_xsd=False)


def add_measure_marking(
    source: Path | str | bytes,
    part_id: str,
    measure_number: str,
    *,
    rehearsal: str | None = None,
    expression_text: str | None = None,
    dynamic: str | None = None,
) -> bytes:
    """Attach Rehearsal mark, expression/technique words (pizz./arco/rit./div.), or dynamic to a measure."""
    root = parse_musicxml(source)
    part = _find_part(root, part_id)
    if part is None:
        raise ValueError(f"Part '{part_id}' not found")
    _, _, _, measure = _running_measure_context(part, measure_number)
    insert_pos = 0
    for child in measure:
        if child.tag not in ("print", "attributes") and not (
            child.tag == "barline" and child.get("location") == "left"
        ):
            break
        insert_pos += 1

    if rehearsal and rehearsal.strip():
        reh = measure.find("direction/direction-type/rehearsal")
        if reh is None:
            d = etree.Element("direction", placement="above")
            reh = etree.SubElement(etree.SubElement(d, "direction-type"), "rehearsal", enclosure="square")
            measure.insert(insert_pos, d)
            insert_pos += 1
        reh.text = rehearsal.strip()

    if expression_text and expression_text.strip():
        d = etree.Element("direction", placement="above")
        w = etree.SubElement(etree.SubElement(d, "direction-type"), "words")
        w.set("font-style", "italic")
        w.text = expression_text.strip()
        measure.insert(insert_pos, d)
        insert_pos += 1

    if dynamic and dynamic.strip():
        dyn_tag = dynamic.strip().lower()
        allowed = {"ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "sf", "sfz", "fp", "rfz"}
        if dyn_tag not in allowed:
            raise ValueError(f"Unsupported dynamic '{dynamic}'; choose from {sorted(allowed)}")
        d = etree.Element("direction", placement="below")
        dyn = etree.SubElement(etree.SubElement(d, "direction-type"), "dynamics")
        etree.SubElement(dyn, dyn_tag)
        measure.insert(insert_pos, d)

    _sanitize_musicxml40_xsd_quirks(part)
    return serialize_musicxml(root, sanitize_xsd=False)


def _running_context_at_index(
    part: etree._Element, target_idx: int, *, at_end: bool = False
) -> tuple[int, str, Fraction | None, int, etree._Element]:
    divisions = 1
    time_sig = "4/4"
    expected_q: Fraction | None = Fraction(4)
    staves = 1
    bars = part.findall("./measure")
    if not (0 <= target_idx < len(bars)):
        raise ValueError(f"Measure index {target_idx} out of range in part '{part.get('id')}'")
    for idx, m in enumerate(bars):
        is_target = idx == target_idx
        seen_timed_event = False
        for attr in m:
            if attr.tag in ("note", "backup", "forward"):
                seen_timed_event = True
            if attr.tag != "attributes" or (is_target and seen_timed_event and not at_end):
                continue
            d_txt = attr.findtext("divisions")
            if d_txt:
                try:
                    d_val = int(d_txt.strip())
                    if d_val > 0:
                        divisions = d_val
                except ValueError:
                    pass
            st_txt = attr.findtext("staves")
            if st_txt:
                try:
                    st_val = int(st_txt.strip())
                    if st_val > 0:
                        staves = st_val
                except ValueError:
                    pass
            t = attr.find("time")
            if t is not None:
                try:
                    if t.find("senza-misura") is not None:
                        time_sig, expected_q = "senza misura", None
                    else:
                        time_sig, expected_q = read_meter(t)
                except ValueError:
                    pass
        if is_target:
            return divisions, time_sig, expected_q, staves, m
    raise ValueError(f"Measure index {target_idx} not found in part '{part.get('id')}'")


def _insert_measure_in_part(part: etree._Element, idx: int, *, position: str) -> None:
    measures = part.findall("./measure")
    anchor = measures[idx]
    if position == "before" and idx > 0:
        divisions, _, expected_q, staves, _ = _running_context_at_index(part, idx - 1, at_end=True)
    else:
        divisions, _, expected_q, staves, _ = _running_context_at_index(
            part, idx, at_end=(position == "after")
        )
    if expected_q is None:
        raise ValueError("自由节拍没有固定小节长度，请在原生画布指定休止时值")

    new_m = etree.Element("measure", number="1")
    units = math.lcm(divisions, expected_q.denominator)
    dur_ticks = str(int(expected_q * units))
    for staff_no in range(1, staves + 1):
        if staff_no > 1:
            bkp = etree.SubElement(new_m, "backup")
            etree.SubElement(bkp, "duration").text = dur_ticks
        n_el = etree.SubElement(new_m, "note")
        r_el = etree.SubElement(n_el, "rest")
        r_el.set("measure", "yes")
        etree.SubElement(n_el, "duration").text = dur_ticks
        etree.SubElement(n_el, "voice").text = "1" if staff_no == 1 else str(staff_no * 4 - 3)
        etree.SubElement(n_el, "type").text = "whole"
        if staves > 1:
            etree.SubElement(n_el, "staff").text = str(staff_no)

    # If inserting before bar 1, move Bar 1's initial <attributes> onto the new bar 1,
    # keeping non-multiple-rest <measure-style> (e.g. slash / beat-repeat) on the original bar
    if position == "before" and idx == 0:
        ins_at = 0
        for old_attr in list(_initial_attributes(anchor)):
            kept_styles: list[etree._Element] = []
            for ms in list(old_attr.findall("measure-style")):
                for mr in list(ms.findall("multiple-rest")):
                    ms.remove(mr)
                old_attr.remove(ms)
                if len(ms) > 0:
                    kept_styles.append(ms)
            if len(old_attr) > 0:
                anchor.remove(old_attr)
                new_m.insert(ins_at, old_attr)
                ins_at += 1
            else:
                anchor.remove(old_attr)
            if kept_styles:
                restored_attr = etree.Element("attributes")
                for ms in kept_styles:
                    restored_attr.append(ms)
                anchor.insert(0, restored_attr)

    part_children = list(part)
    child_idx = part_children.index(anchor)
    part.insert(child_idx if position == "before" else child_idx + 1, new_m)
    if units != divisions:
        _set_divisions(new_m, units)
        following = new_m.getnext()
        while following is not None and following.tag != "measure":
            following = following.getnext()
        if following is not None and not _has_opening_units(following):
            _set_divisions(following, divisions)
    _clear_multimeasure_rest_hints_editor(part)
    _renumber_measures(part)


def _clear_multimeasure_rest_hints_editor(part: etree._Element) -> None:
    """Clear stale <multiple-rest> hints on a part after measure insert/delete."""
    for attr in list(part.findall("./measure/attributes")):
        for ms in list(attr.findall("measure-style")):
            for mr in list(ms.findall("multiple-rest")):
                ms.remove(mr)
            if len(ms) == 0:
                attr.remove(ms)
        if len(attr) == 0:
            parent = attr.getparent()
            if parent is not None:
                parent.remove(attr)


def _attr_identity_key(field: etree._Element, *, multi_staff: bool) -> tuple[str, str | None]:
    num = field.get("number")
    # On single-staff parts, unnumbered clef/key/time/transpose equals number="1".
    # On multi-staff parts, keep unnumbered global key/time/transpose distinct from staff-specific overrides.
    if not multi_staff and field.tag in ("clef", "key", "time", "staff-details", "transpose"):
        return (field.tag, (num or "1").strip())
    if multi_staff and field.tag == "clef":
        return (field.tag, (num or "1").strip())
    return (field.tag, num.strip() if num is not None else None)


def _delete_measure_in_part(part: etree._Element, idx: int) -> None:
    measures = part.findall("./measure")
    if len(measures) <= 1:
        raise ValueError("Cannot delete the only remaining measure in a part")
    multi_staff = any(int((s.text or "1").strip()) > 1 for s in part.findall("./measure/attributes/staves") if (s.text or "").strip().isdigit())
    target = measures[idx]
    # Inherit the state at the end of the removed bar. Later changes in the
    # following bar must not suppress its opening units or overwrite the clef.
    if idx + 1 < len(measures):
        nxt = measures[idx + 1]
        order = ("divisions", "key", "time", "staves", "part-symbol", "instruments",
                 "clef", "staff-details", "transpose", "measure-style")
        state = {_attr_identity_key(field, multi_staff=multi_staff): field for old in target.findall("attributes")
                 for field in old if field.tag in order and field.tag != "measure-style"}
        explicit = {_attr_identity_key(field, multi_staff=multi_staff) for node in _initial_attributes(nxt) for field in node}
        for key, field in state.items():
            if key in explicit:
                continue
            attr = _opening_attributes(nxt)
            pos = next((i for i, x in enumerate(attr)
                        if x.tag in order and order.index(x.tag) > order.index(field.tag)), len(attr))
            attr.insert(pos, copy.deepcopy(field))
    part.remove(target)
    _clear_multimeasure_rest_hints_editor(part)
    _renumber_measures(part)


def insert_measure(
    source: Path | str | bytes,
    part_id: str,
    anchor_measure: str,
    *,
    position: str = "after",  # "before" | "after"
    all_parts: bool = False,
) -> bytes:
    """Insert a clean whole-rest measure before or after `anchor_measure` and renumber bars.
    When `all_parts=True`, inserts synchronously at the matching bar index across every part."""
    if position not in ("before", "after"):
        raise ValueError("Invalid insertion position")
    root = parse_musicxml(source)
    part = _find_part(root, part_id)
    if part is None:
        raise ValueError(f"Part '{part_id}' not found")
    _, _, _, anchor = _running_measure_context(part, anchor_measure, at_end=position == "after")
    measures = part.findall("./measure")
    idx = measures.index(anchor)

    target_parts = root.findall("./part") if all_parts else [part]
    if all_parts and len(target_parts) > 1:
        expected_len = len(measures)
        if any(len(tp.findall("./measure")) != expected_len for tp in target_parts):
            raise ValueError("各声部小节数不一致，无法全总谱同步插入小节")
    for tp in target_parts:
        _insert_measure_in_part(tp, idx, position=position)
        if not all_parts:
            _sanitize_musicxml40_xsd_quirks(tp)
    return serialize_musicxml(root, sanitize_xsd=bool(all_parts))


def delete_measure(
    source: Path | str | bytes,
    part_id: str,
    measure_number: str,
    *,
    all_parts: bool = False,
) -> bytes:
    """Delete a bogus/extra measure safely (preserving Bar 1 attributes if Bar 1 is deleted) and renumber.
    When `all_parts=True`, deletes synchronously at the matching bar index across every part."""
    root = parse_musicxml(source)
    part = _find_part(root, part_id)
    if part is None:
        raise ValueError(f"Part '{part_id}' not found")
    measures = part.findall("./measure")
    if len(measures) <= 1:
        raise ValueError("Cannot delete the only remaining measure in a part")
    _, _, _, target = _running_measure_context(part, measure_number)
    idx = measures.index(target)

    target_parts = root.findall("./part") if all_parts else [part]
    if all_parts and len(target_parts) > 1:
        expected_len = len(measures)
        if any(len(tp.findall("./measure")) != expected_len for tp in target_parts):
            raise ValueError("各声部小节数不一致，无法全总谱同步删除小节")
    for tp in target_parts:
        _delete_measure_in_part(tp, idx)
        if not all_parts:
            _sanitize_musicxml40_xsd_quirks(tp)
    return serialize_musicxml(root, sanitize_xsd=bool(all_parts))


def merge_with_next_measure(source: Path | str | bytes, part_id: str, measure_number: str) -> bytes:
    """Merge measure M and M+1 into one measure (fixes OMR falsely inserting a mid-bar barline)."""
    root = parse_musicxml(source)
    part = _find_part(root, part_id)
    if part is None:
        raise ValueError(f"Part '{part_id}' not found")
    _, _, _, m_cur = _running_measure_context(part, measure_number)
    measures = part.findall("./measure")
    idx = measures.index(m_cur)
    if idx + 1 >= len(measures):
        raise ValueError(f"Measure {measure_number} is the last measure; nothing to merge with")
    m_nxt = measures[idx + 1]
    current_div, meter, expected, _ = _running_measure_context(part, measure_number)
    if expected is None:
        raise ValueError("自由节拍无法自动判定小节边界，请在原生画布修改")
    if any(m.xpath("attributes[preceding-sibling::note]/divisions") for m in (m_cur, m_nxt)):
        raise ValueError("小节内时值单位变化，无法直接合并")
    next_div, next_meter, _, _ = _running_measure_context(part, m_nxt.get("number"))
    if current_div != next_div or meter != next_meter or any(
        m_nxt.find(f"attributes/{tag}") is not None for tag in ("key", "clef", "transpose")
    ):
        raise ValueError("Cannot merge across changes of divisions, meter, key, clef or transposition")

    # Do not erase a repeat, ending, fermata or change of playing instructions.
    boundary = [b for b in m_cur.findall("barline") if b.get("location", "right") == "right"]
    boundary += m_nxt.findall("barline[@location='left']")
    if any(b.findtext("bar-style", "regular") != "regular" or b.xpath("*[not(self::bar-style)]")
           for b in boundary):
        raise ValueError("交界处含反复、房子或特殊小节线，请先核对原谱")
    if (m_nxt.xpath("attributes/*[not(self::time or self::divisions)]")
            or any(m.xpath("note/rest[@measure='yes']|attributes/measure-style") for m in (m_cur,m_nxt))):
        raise ValueError("整小节休止或特殊记谱不能直接合并")
    left, cursor = measure_extent(m_cur)
    right, _ = measure_extent(m_nxt)
    if left + right > expected * current_div:
        raise ValueError(f"合并后时值超出 {meter} 拍，请仅合并被识谱错误拆开的片段")
    for b in boundary:
        b.getparent().remove(b)
    if cursor < left:
        from symscore.ops import _format_num_frac

        move = etree.SubElement(m_cur, "forward")
        etree.SubElement(move, "duration").text = _format_num_frac(Fraction(left - cursor))
    for child in list(m_nxt):
        if child.tag not in ("attributes", "print"):
            m_cur.append(child)
    part.remove(m_nxt)
    _renumber_measures(part)
    _sanitize_musicxml40_xsd_quirks(part)
    return serialize_musicxml(root, sanitize_xsd=False)


def rename_parts(source: Path | str | bytes, name_map: dict[str, str]) -> bytes:
    """Rename parts cleanly in <part-list>."""
    root = parse_musicxml(source)
    changed = False
    for pid, new_name in name_map.items():
        sp = _find_score_part(root, pid)
        if sp is None or _find_part(root, pid) is None:
            raise ValueError(f"找不到声部 {pid}，请重新核对乐谱")
        if not new_name.strip():
            raise ValueError(f"声部 {pid} 的名称不能为空")
        pn = sp.find("part-name")
        if pn is not None and (pn.text or "").strip() == new_name.strip():
            continue
        if pn is None:
            pn = etree.Element("part-name")
            sp.insert(1 if sp.find("identification") is not None else 0, pn)
        pn.text = new_name.strip()
        changed = True
    return source if not changed and isinstance(source, bytes) else serialize_musicxml(root, sanitize_xsd=False)


def delete_part(source: Path | str | bytes, part_id: str) -> bytes:
    """Remove an unwanted/bogus part (e.g. OMR artifact staff) cleanly."""
    root = parse_musicxml(source)
    parts = root.findall("./part")
    if len(parts) <= 1:
        raise ValueError("Cannot delete the only remaining part in the score")
    target_p = _find_part(root, part_id)
    if target_p is None:
        raise ValueError(f"Part '{part_id}' not found")
    root.remove(target_p)
    sp = _find_score_part(root, part_id)
    if sp is not None:
        sp.getparent().remove(sp)
    return serialize_musicxml(root, sanitize_xsd=False)


def auto_pad_measure_rest(source: Path | str | bytes, part_id: str, measure_number: str) -> bytes:
    """Deterministically fill a short measure's missing beats with exact rest(s) (never invents pitches)."""
    root = parse_musicxml(source)
    part = _find_part(root, part_id)
    if part is None:
        raise ValueError(f"Part '{part_id}' not found")
    divisions, _, expected, bar = _running_measure_context(part, measure_number)
    if expected is None:
        raise ValueError("自由节拍没有固定小节长度，不能自动补休止")
    if bar.xpath("attributes[preceding-sibling::note]/divisions|attributes/measure-style"):
        raise ValueError("小节内时值单位或特殊记谱发生变化，无法精确补休止")
    # Preserve original notes, auxiliary voices and notation. Move the next
    # backup by exactly the inserted time instead of rebuilding every voice.
    voice = [n for n in bar.findall("note") if n.findtext("voice", "1") == "1"]
    if not voice or any(n.find("cue") is not None for n in voice):
        raise ValueError("没有可安全补休止的主声部")
    last = voice[-1]
    if any(n.tag == "backup" or (n.tag == "note" and n.findtext("voice", "1") != "1")
           for n in list(bar)[:bar.index(last)]):
        raise ValueError("声部交错，请在原生画布核对休止位置")
    tail = [n for n in list(bar)[bar.index(last) + 1:] if n.tag in ("backup", "note", "forward")]
    if tail and (tail[0].tag != "backup" or last.getnext() is not tail[0]):
        raise ValueError("无法在不移动后续事件的情况下补休止")
    if not tail and any(n.tag in ("direction", "harmony", "sound", "attributes")
                        for n in list(bar)[bar.index(last) + 1:]):
        raise ValueError("请先核对小节末的演奏记号位置")
    prefix = etree.Element("measure")
    prefix.extend(copy.deepcopy(list(bar)[:bar.index(last) + 1]))
    peak, cursor = measure_extent(prefix)
    if cursor != peak:
        raise ValueError("和弦内声部时值不同，无法精确确定休止位置")
    missing = expected*divisions - cursor
    if missing <= 0:
        raise ValueError(f"Measure {measure_number} is not short")
    if missing.denominator != 1 or missing > divisions*128:
        raise ValueError("当前谱面精度不能精确补休止")
    remainder = missing.numerator
    choices = sorted(((q * divisions * ratio, kind, dotted)
                      for kind, q in _TYPE_TO_QUARTERS.items()
                      for ratio, dotted in ((Fraction(1), False), (Fraction(3, 2), True))
                      if q * divisions * ratio <= 4*divisions), reverse=True)
    insert_at = bar.index(last)+1
    for span, kind, dotted in choices:
        if span.denominator != 1:
            continue
        while remainder >= span:
            rest = etree.Element("note")
            etree.SubElement(rest,"rest")
            etree.SubElement(rest,"duration").text = str(span.numerator)
            etree.SubElement(rest,"voice").text = "1"
            etree.SubElement(rest,"type").text = kind
            if dotted:
                etree.SubElement(rest, "dot")
            if last.find("staff") is not None:
                rest.append(copy.deepcopy(last.find("staff")))
            bar.insert(insert_at,rest)
            insert_at += 1
            remainder -= span.numerator
    if remainder:
        raise ValueError("剩余时值无法用普通或附点休止符精确表示")
    if tail:
        duration = tail[0].find("duration")
        duration.text = str(int(duration.text) + missing.numerator)
    _sanitize_musicxml40_xsd_quirks(part)
    return serialize_musicxml(root, sanitize_xsd=False)
