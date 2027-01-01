"""Cross-check high ledger lines at the octave using a phrase from the same part."""

from copy import deepcopy
from fractions import Fraction
from itertools import pairwise

from lxml import etree as ET

from symscore.manuscript import _TYPES, Unsupported, _name, _symbols
from symscore.manuscript_groups import _bass_pitch, _named, _staves
from symscore.manuscript_patterns import _replace_block
from symscore.manuscript_review import _flatten, _systems


def _notes(bar):
    return [n for n in bar.findall("note") if n.find("chord") is None]


def _regular(bar):
    return not bar.xpath(
        "backup|forward|note/rest|note/lyric|note/unpitched|note/cue|note/time-modification|note/accidental|note/pitch/alter|note/voice[.!='1']"
    )


def _phrases(part):
    phrases = []
    div = 0
    key = clef = meter = None
    for m in part.findall("measure"):
        div = int(m.findtext("attributes/divisions", str(div)))
        if m.find("attributes/key") is not None:
            key = m.findtext("attributes/key/fifths")
        if m.find("attributes/clef") is not None:
            clef = m.findtext("attributes/clef/sign") + m.findtext("attributes/clef/line")
        if m.find("attributes/time") is not None:
            meter = m.findtext("attributes/time/beats"), m.findtext("attributes/time/beat-type")
        if (
            key != "0"
            or clef != "G2"
            or meter != ("2", "4")
            or div <= 0
            or not _regular(m)
            or m.xpath("note/chord|note/tie|note/dot[2]")
            or not m.findall("note")
        ):
            phrases.append(None)
            continue
        pattern = []
        for n in _notes(m):
            if not _name(n):
                break
            duration = Fraction(int(n.findtext("duration", "0")) * 8, div)
            if duration and duration not in _TYPES:
                break
            p = n.find("pitch")
            pattern.append((p.findtext("step") + str(1 + int(p.findtext("octave"))), int(duration)))
        phrases.append(
            tuple(pattern) if len(pattern) == len(_notes(m)) and sum(d for _, d in pattern) == 16 else None
        )
    return phrases


def _compatible(m, read, pattern):
    names = [p for p, d in pattern if d]
    real, events = read
    if not real or len(real) != len(names) or len(names) < 2:
        return False
    if real != names:
        return False
    if len(pattern) != len(names):
        return False
    if not _regular(m) or m.xpath("note/grace"):
        return False
    optical = [d for p, d in events if d]
    if len(optical) != len(names) or any(not d for p, d in events):
        return False
    # Reject rhythmic variants even at identical pitches. A beam detector
    # may be out by one flag only when a second read supports this rhythm.
    durations = [d for _, d in pattern]
    if optical != durations and not (
        sum(optical) != 16 and sum(a != b for a, b in zip(optical, durations)) == 1
    ):
        return False
    decoded = {_name(n) for n in m.findall("note")}
    return len(set(names) & decoded) * 2 >= len(set(names))


def _transfer(m, read, pattern, div):
    from symscore.manuscript_groups import _note

    # Ornamented bars may establish the phrase but must never be rewritten.
    if not _regular(m) or m.xpath(
        "note/grace|note/notations/technical|note/notations/articulations|note/notations/ornaments/*[not(self::tremolo)]|note/notations/*[not(self::slur or self::tied or self::ornaments or self::fermata)]"
    ):
        return False
    src = m.findall("note")
    grouped = []
    for n in src:
        if n.find("chord") is None:
            grouped.append([])
        if not grouped:
            return False
        grouped[-1].append(n)
    if (
        len(grouped) == len(pattern)
        and not m.xpath("note/chord")
        and all(
            _name(g[0]) == p and int(g[0].findtext("duration")) * 8 == d * div
            for g, (p, d) in zip(grouped, pattern)
        )
    ):
        return False
    if any(d * div % 8 for p, d in pattern):
        return False
    skip = set()
    if m.xpath("note/tie"):
        # Only discard a spurious tie between a duplicated chord head and
        # the next onset if the two printed heads unmistakably differ.
        if len(grouped) != len(pattern):
            return False
        tied = [(j, n, t.get("type")) for j, g in enumerate(grouped) for n in g for t in n.findall("tie")]
        if any(_name(n) != pattern[j][0] for j, n, t in tied):
            if len(tied) != 2:
                return False
            (a, n, first), (b, k, second) = tied
            if (
                first != "start"
                or second != "stop"
                or a + 1 != b
                or _name(n) != _name(k)
                or _name(k) != pattern[b][0]
                or pattern[a][0] == pattern[b][0]
                or pattern[a][0] not in [_name(t) for t in grouped[a]]
                or [p for p, d in read[1]] != read[0]
            ):
                return False
            skip.update((n, k))
    new = []
    for j, (name, d) in enumerate(pattern):
        pitch = 7 * int(name[1:]) + "CDEFGAB".index(name[0])
        n = _note(pitch, _TYPES[d], div * d // 8, 0)
        if d in (3, 6, 12):
            ET.SubElement(n, "dot")
        new.append(n)
    # Slurs belong to this occurrence, not to the previous octave.
    if len(grouped) == len(pattern):
        for j, g in enumerate(grouped):
            for old in g:
                if old in skip:
                    continue
                for tie in old.findall("tie"):
                    new[j].find("duration").addnext(deepcopy(tie))
                ann = old.xpath("notations/slur|notations/tied|notations/fermata")
                if ann:
                    section = new[j].find("notations")
                    if section is None:
                        section = ET.SubElement(new[j], "notations")
                    section.extend(deepcopy(ann))
    else:
        if m.xpath("note/notations/fermata|note/tie"):
            return False
        slurs = m.findall("note/notations/slur")
        if slurs:
            if [s.get("type") for s in slurs] != ["start", "stop"]:
                return False
            for n, s in zip((new[0], new[-1]), slurs):
                ET.SubElement(n, "notations").append(deepcopy(s))
    return _replace_block(m, src, new)


def verify_octaves(previous, root, gray, cuts, cancel=None):
    """Accept only consecutive unique rhythm matches with independent note heads."""
    rows = _systems(root)
    if (
        len(rows) != len(cuts)
        or gray.shape[1] != 1800
        or len(root.findall("part")) != 1
        or root.findtext("part/measure/attributes/clef/sign") != "G"
    ):
        return []
    # Restrict this secondary check to nearby material. Never use another part.
    if len(previous.findall("measure")) > 256:
        return []
    earlier = _phrases(previous)
    observations = []
    div = 0
    key = clef = meter = None
    for row, (top, bottom) in zip(rows, cuts, strict=True):
        if cancel and cancel.is_set():
            raise RuntimeError("OMR_CANCELLED")
        flat = _flatten(gray[max(0, top - 18) : bottom + 6])
        bounds = []
        optical = []
        if flat is not None:
            try:
                optical = _symbols(flat, partial=True, boundaries=bounds)
            except Unsupported:
                pass
        if len(optical) == len(row):
            ink = (flat < 175).astype("uint8")
            _, heads = _staves(ink)
        for i, m in enumerate(row):
            div = int(m.findtext("attributes/divisions", str(div)))
            if m.find("attributes/key") is not None:
                key = m.findtext("attributes/key/fifths")
            if m.find("attributes/clef") is not None:
                clef = m.findtext("attributes/clef/sign") + m.findtext("attributes/clef/line")
            if m.find("attributes/time") is not None:
                meter = m.findtext("attributes/time/beats"), m.findtext("attributes/time/beat-type")
            read = None
            if (
                len(optical) == len(row) == len(bounds)
                and key == "0"
                and clef == "G2"
                and meter == ("2", "4")
                and div > 0
            ):
                left, right = (bounds[i - 1] if i else 150), bounds[i]
                coords = [(x, y) for x, y, h in heads if left + 7 < x < right - 7 and -112 < y < 85]
                if all(20 <= u - x for (x, y), (u, v) in pairwise(coords)) and all(
                    len(event.pitches) == 1 for event in optical[i]
                ):
                    values = [_bass_pitch(ink, x, y) for x, y in coords]
                    if None not in values:
                        read = (
                            [_named(12 + value) for value in values],
                            [(e.pitches[0], e.duration) for e in optical[i]],
                        )
            observations.append((m, div, read))
    matches = {}
    for j, (m, div, read) in enumerate(observations):
        if not read or not read[0]:
            continue
        for k, pattern in enumerate(earlier):
            if pattern and _compatible(m, read, pattern):
                matches[j, k] = pattern
    supported = {}
    for (j, k), pattern in matches.items():
        for d in (-1, 1):
            pair = matches.get((j + d, k + d))
            if pair and len(pair) + len(pattern) >= 6:
                supported.setdefault(j, set()).add(pattern)
    edits = []
    for i, options in sorted(supported.items()):
        if len(options) != 1:
            continue
        m, div, read = observations[i]
        if _transfer(m, read, next(iter(options)), div):
            edits.append(int(m.get("number")))
    for j, (m, div, read) in enumerate(observations):
        # Recover clipped grace notes only between two identified phrases.
        if not read or not _regular(m) or m.xpath("note/chord|note/tie|note/accidental"):
            continue
        notes = _notes(m)
        if not notes:
            continue
        choices = set()
        for k, pattern in enumerate(earlier):
            if not pattern or len(pattern) != len(notes) + 1:
                continue
            if (j - 1, k - 1) not in matches or (j + 1, k + 1) not in matches:
                continue
            for at, (p, d) in enumerate(pattern):
                if d:
                    continue
                if any(
                    _name(n) != pitch or int(n.findtext("duration", "0")) * 8 != duration * div
                    for n, (pitch, duration) in zip(notes, pattern[:at] + pattern[at + 1 :])
                ):
                    continue
                if not any(p == v and not dt for v, dt in read[1]):
                    continue
                if at >= len(notes) or notes[at].find("grace") is not None:
                    continue
                choices.add((at, p))
        if len(choices) == 1:
            at, p = next(iter(choices))
            from symscore.manuscript_groups import _note

            n = _note(int(p[1:]) * 7 + "CDEFGAB".index(p[0]), "eighth", 0, 0)
            for ornament in notes[at].xpath("notations/ornaments/tremolo[@type='single']"):
                ornaments = ornament.getparent()
                ornaments.remove(ornament)
                if not len(ornaments):
                    ornaments.getparent().remove(ornaments)
            notes[at].addprevious(n)
            edits.append(int(m.get("number")))
    return sorted(set(edits))
