"""Orchestral MusicXML validator with real classical notation exceptions."""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
import re
from typing import Literal

from lxml import etree

from symscore.theory import InstrumentSpec, load_theory

Severity = Literal["error", "warning", "info"]

_STEP_TO_SEMITONE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


@dataclass(frozen=True)
class ValidationIssue:
    severity: Severity
    code: str
    part_id: str
    part_name: str
    measure_number: str
    message: str
    voice: str | None = None


@dataclass
class PartSummary:
    part_id: str
    part_name: str
    resolved_instrument: str | None
    measure_count: int
    cue_measures: list[str] = field(default_factory=list)
    divisi_measures: list[str] = field(default_factory=list)
    multi_voice_measures: list[str] = field(default_factory=list)
    normalized_markings: list[dict[str, str]] = field(default_factory=list)


@dataclass
class ValidationReport:
    valid: bool
    part_summaries: list[PartSummary]
    issues: list[ValidationIssue]

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "warning")

    def to_dict(self) -> dict:
        return {
            "valid": self.valid,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "parts": [
                {
                    "part_id": p.part_id,
                    "part_name": p.part_name,
                    "resolved_instrument": p.resolved_instrument,
                    "measure_count": p.measure_count,
                    "cue_measures": p.cue_measures,
                    "divisi_measures": p.divisi_measures,
                    "multi_voice_measures": p.multi_voice_measures,
                    "normalized_markings": p.normalized_markings,
                }
                for p in self.part_summaries
            ],
            "issues": [
                {
                    "severity": i.severity,
                    "code": i.code,
                    "part_id": i.part_id,
                    "part_name": i.part_name,
                    "measure": i.measure_number,
                    "voice": i.voice,
                    "message": i.message,
                }
                for i in self.issues
            ],
        }


TYPE_TO_QUARTERS: dict[str, Fraction] = {
    "maxima": Fraction(32), "long": Fraction(16), "breve": Fraction(8),
    "whole": Fraction(4), "half": Fraction(2), "quarter": Fraction(1), "eighth": Fraction(1, 2),
    "16th": Fraction(1, 4), "32nd": Fraction(1, 8), "64th": Fraction(1, 16),
    "128th": Fraction(1, 32), "256th": Fraction(1, 64), "512th": Fraction(1, 128),
    "1024th": Fraction(1, 256),
}


class MalformedMusicXML(ValueError):
    """The editor may offer recovery of a separate working copy."""


def _score_bytes(source: Path | str | bytes) -> tuple[bytes, str | None]:
    """Unpack an archive before interpreting any XML encoding or control bytes."""
    import io
    import zipfile
    import zlib

    if isinstance(source, bytes):
        data = source
    elif isinstance(source, str) and source.lstrip().startswith("<"):
        data = source.encode("utf-8")
    else:
        data = Path(source).read_bytes()

    if not data.startswith(b"PK"):
        return data, None
    _MAX_MXL_MANIFEST_BYTES = 1 * 1024 * 1024  # 1 MiB cap for META-INF/container.xml (A8)
    _MAX_MXL_SCORE_BYTES = 50 * 1024 * 1024  # 50 MiB decompressed XML cap against ZIP bombs (A8)

    def _read_member_bounded(archive: zipfile.ZipFile, member_name: str, limit: int) -> bytes:
        with archive.open(member_name, "r") as fh:
            blob = fh.read(limit + 1)
        if len(blob) > limit:
            raise MalformedMusicXML(f"压缩乐谱 (.mxl) 解压内容超过安全大小上限 ({limit // (1024 * 1024)} MiB)")
        return blob

    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as archive:
            name = None
            if "META-INF/container.xml" in archive.namelist():
                manifest = etree.fromstring(
                    _read_member_bounded(archive, "META-INF/container.xml", _MAX_MXL_MANIFEST_BYTES),
                    parser=etree.XMLParser(resolve_entities=False),
                )
                rootfile = manifest.find(".//{*}rootfile")
                if rootfile is not None:
                    name = rootfile.get("full-path")
            if not name:
                name = next((n for n in archive.namelist() if n.lower().endswith((".xml", ".musicxml"))
                             and not n.startswith("META-INF/")), None)
            if not name or name not in archive.namelist():
                raise MalformedMusicXML("No MusicXML document inside compressed .mxl archive")
            return _read_member_bounded(archive, name, _MAX_MXL_SCORE_BYTES), name
    except MalformedMusicXML:
        raise
    except (etree.XMLSyntaxError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
        raise MalformedMusicXML(f"压缩乐谱 (.mxl) 结构损坏或无法解压：{exc}") from exc


def parse_musicxml(source: Path | str | bytes) -> etree._Element:
    """Open a complete XML document. Partial recovery is a separate, explicit operation."""
    data, _ = _score_bytes(source)
    try:
        root = etree.fromstring(data, parser=etree.XMLParser(remove_blank_text=False, resolve_entities=False))
    except etree.XMLSyntaxError as exc:
        raise MalformedMusicXML(f"MusicXML 结构损坏或未写完整（第 {exc.lineno} 行），请先修复副本") from exc
    if root.tag != "score-partwise":
        raise ValueError(f"Unsupported MusicXML root tag '{root.tag}'; expected 'score-partwise'")
    for path in ("part", "part-list/score-part"):
        ids = [part.get("id", "").strip() for part in root.findall(path)]
        if "" in ids or len(set(ids)) != len(ids):
            raise MalformedMusicXML("声部编号缺失或重复，无法安全定位声部，请先修复副本")
    return root


_DIRECTION_CHILD_RANK: dict[str, int] = {
    "direction-type": 0,
    "offset": 1,
    "footnote": 2,
    "level": 3,
    "voice": 4,
    "staff": 5,
    "sound": 6,
    "listening": 7,
}
_ACCIDENTAL_MARK_FORBIDDEN_ATTRS = ("cautionary", "editorial")


def _sanitize_musicxml40_xsd_quirks(root: etree._Element) -> dict[str, int]:
    """Repair common MuseScore 3/4 / Finale legacy MusicXML 4.0 XSD quirks in-place:
    1. Strip illegal `cautionary`/`editorial` attributes from `<accidental-mark>` (legal only on `<accidental>`).
    2. Reorder `<direction>` element children into strict MusicXML 4.0 XSD order (`<staff>` before `<sound>`).
    3. Prune empty `<figured-bass>` elements that lack any required `<figure>` child (MuseScore 3/OpenScore continuo quirk).
    """
    acc_marks_fixed = 0
    for am in root.findall(".//accidental-mark"):
        for attr in _ACCIDENTAL_MARK_FORBIDDEN_ATTRS:
            if attr in am.attrib:
                del am.attrib[attr]
                acc_marks_fixed += 1

    dirs_reordered = 0
    for d in root.findall(".//direction"):
        children = list(d)
        elem_indices = [i for i, c in enumerate(children) if isinstance(c.tag, str)]
        if len(elem_indices) < 2:
            continue
        ranks = [_DIRECTION_CHILD_RANK.get(children[i].tag, 99) for i in elem_indices]
        if ranks == sorted(ranks):
            continue
        ordered_elems = [
            children[i]
            for _, i in sorted(
                enumerate(elem_indices),
                key=lambda pair: (_DIRECTION_CHILD_RANK.get(children[pair[1]].tag, 99), pair[0]),
            )
        ]
        rebuilt = list(children)
        for slot_i, new_el in zip(elem_indices, ordered_elems):
            rebuilt[slot_i] = new_el
        for c in children:
            d.remove(c)
        for c in rebuilt:
            d.append(c)
        dirs_reordered += 1

    empty_fb_pruned = 0
    for fb in list(root.findall(".//figured-bass")):
        if fb.find("figure") is None:
            parent = fb.getparent()
            if parent is None:
                continue
            # B05: If an empty <figured-bass> carries <duration> and precedes another <figured-bass>
            # before the next note/backup/forward, preserve continuo timing by inserting an empty <figure/>
            # (strictly legal in MusicXML 4.0 XSD) instead of deleting the spacer!
            has_spacer_role = False
            if fb.find("duration") is not None:
                nxt = fb.getnext()
                while nxt is not None:
                    if isinstance(nxt.tag, str):
                        if nxt.tag == "figured-bass":
                            has_spacer_role = True
                            break
                        if nxt.tag in ("note", "backup", "forward"):
                            break
                    nxt = nxt.getnext()
            if has_spacer_role:
                fb.insert(0, etree.Element("figure"))
            else:
                parent.remove(fb)
            empty_fb_pruned += 1

    return {
        "accidental_marks_sanitized": acc_marks_fixed,
        "directions_reordered": dirs_reordered,
        "empty_figured_bass_pruned": empty_fb_pruned,
    }


def repair_malformed_musicxml(source: Path | str | bytes) -> tuple[bytes, list[str]]:
    """Tolerantly repair malformed Finale/Sibelius/OMR MusicXML files:
    - Strip illegal XML 1.0 control characters & recover broken tags
    - Inject missing <divisions> in measure 1
    - Fix non-positive non-grace <duration> values
    - Prune dangling unclosed <slur>/<tied> start tags
    - Reconcile missing <part-list> score-part entries
    """
    import re as _re

    repairs: list[str] = []
    raw, inner_name = _score_bytes(source)
    if inner_name is not None:
        repairs.append(f"Extracted inner MusicXML '{inner_name}' from compressed .mxl archive")

    # XML encoded in UTF-16/32 contains zero bytes even in valid letters.
    # Strip controls only from Unicode text for such scores.
    if raw.startswith((b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff", b"<\x00", b"\x00<", b"\x00\x00\x00<")):
        if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
            codec = "utf-32"
        elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            codec = "utf-16"
        elif raw.startswith((b"<\x00\x00\x00", b"\x00\x00\x00<")):
            codec = "utf-32-le" if raw[0] else "utf-32-be"
        else:
            codec = "utf-16-le" if raw[0] else "utf-16-be"
        decoded = raw.decode(codec)
        decoded = _re.sub(r"^<\?xml[^>]*\?>", "", decoded)
        raw = decoded.encode("utf-8")
    cleaned = _re.sub(rb"[\x00-\x08\x0B\x0C\x0E-\x1F]", b"", raw)
    if len(cleaned) != len(raw):
        repairs.append(f"Stripped {len(raw) - len(cleaned)} illegal XML control byte(s)")

    strict_failed = False
    try:
        root = etree.fromstring(cleaned, parser=etree.XMLParser(resolve_entities=False))
        if root.tag != "score-partwise":
            raise ValueError("Expected score-partwise XML")
    except etree.XMLSyntaxError:
        strict_failed = True
        rec_parser = etree.XMLParser(remove_blank_text=False, resolve_entities=False, recover=True)
        root = etree.fromstring(cleaned, parser=rec_parser)
        if root is None or root.tag != "score-partwise":
            raise ValueError("Unable to recover valid MusicXML <score-partwise> structure")
        repairs.append("Recovered malformed XML tag structure via tolerant parser")

    if not root.findall("./part/measure"):
        raise ValueError("未找到可恢复的小节，请核对原始文件")
    # Reserve all existing part IDs before assigning an ID to a missing part.
    taken = {node.get("id").strip() for node in root.xpath("part|part-list/score-part") if node.get("id")}
    definitions = {}
    for entry in root.findall("part-list/score-part"):
        old_id = entry.get("id", "").strip()
        definitions.setdefault(old_id, []).append(entry)
    assigned = set()
    for idx, part in enumerate(root.findall("part"), 1):
        pid = part.get("id", "").strip()
        entries = definitions.get(pid, [])
        definition = entries.pop(0) if entries else None
        if not pid or pid in assigned:
            number = idx
            while f"P{number}" in taken:
                number += 1
            pid = f"P{number}"
            repairs.append(f"Assigned part {idx} a unique id '{pid}'")
            taken.add(pid)
        part.set("id", pid)
        if definition is not None:
            definition.set("id", pid)
        assigned.add(pid)

    # Ensure <part-list> contains all <part id="...">
    part_list = root.find("./part-list")
    if part_list is None:
        part_list = etree.Element("part-list")
        first = root.find("part")
        root.insert(root.index(first) if first is not None else len(root), part_list)
        repairs.append("Injected missing <part-list>")
    # An extra duplicate definition is also an orphan after matching by occurrence.
    orphan_sp_removed = 0
    for entries in definitions.values():
        for entry in entries:
            part_list.remove(entry)
            orphan_sp_removed += 1
    known_ids = {sp.get("id") for sp in part_list.findall("score-part")}
    if orphan_sp_removed:
        repairs.append(f"Pruned {orphan_sp_removed} orphan <score-part> entry(s) missing <part> body")

    def written_quarters(note):
        value = TYPE_TO_QUARTERS.get((note.findtext("type") or "").strip().lower())
        if value is None:
            return None
        dots = len(note.findall("dot"))
        value *= 2 - Fraction(1, 2 ** dots)
        ratio = note.find("time-modification")
        if ratio is not None:
            try:
                actual = int(ratio.findtext("actual-notes") or "0")
                normal = int(ratio.findtext("normal-notes") or "0")
            except ValueError:
                return None
            if min(actual, normal) <= 0:
                return None
            value *= Fraction(normal, actual)
        return value

    def _infer_divisions(part_el: etree._Element) -> int:
        from collections import Counter

        votes: Counter[int] = Counter()
        for m_el in part_el.findall("./measure")[:12]:
            if m_el.find("./attributes/divisions") is not None:
                break
            for n_el in m_el.findall("./note"):
                if n_el.find("grace") is not None or n_el.find("rest[@measure='yes']") is not None:
                    continue
                quarter_length = written_quarters(n_el)
                d_txt = (n_el.findtext("duration") or "").strip()
                if quarter_length and d_txt.isdigit():
                    dur_v = int(d_txt)
                    if dur_v > 0:
                        q_est = Fraction(dur_v, 1) / quarter_length
                        if q_est.denominator == 1 and 1 <= q_est.numerator <= 480:
                            votes[q_est.numerator] += 1
        return votes.most_common(1)[0][0] if votes else 4

    dangling_removed = 0
    bad_dur_fixed = 0
    for idx, part in enumerate(root.findall("./part"), start=1):
        pid = part.get("id") or f"P{idx}"
        part.set("id", pid)
        if pid not in known_ids:
            sp = etree.SubElement(part_list, "score-part", id=pid)
            etree.SubElement(sp, "part-name").text = f"Part {idx}"
            known_ids.add(pid)
            repairs.append(f"Registered missing <score-part id='{pid}'>")

        measures = part.findall("./measure")
        if measures:
            # Strip stray comments / loose text inside first <attributes>
            attr0 = measures[0].find("./attributes")
            if attr0 is not None:
                for child in list(attr0):
                    if isinstance(child, etree._Comment):
                        attr0.remove(child)
                if attr0.text and attr0.text.strip():
                    attr0.text = None
                for child in attr0:
                    if child.tail and child.tail.strip():
                        child.tail = None
            has_div = measures[0].find("./attributes/divisions") is not None
            if not has_div:
                inferred_div = _infer_divisions(part)
                attr = measures[0].find("./attributes")
                if attr is None:
                    attr = etree.Element("attributes")
                    measures[0].insert(0, attr)
                div_el = etree.Element("divisions")
                div_el.text = str(inferred_div)
                attr.insert(0, div_el)
                repairs.append(f"Inferred & injected <divisions>{inferred_div}</divisions> into part {pid}")

        open_slurs = {}
        open_ties = {}
        units = 1
        expected = None
        for m in measures:
            for note in m:
                if note.tag == "attributes":
                    if note.find("divisions") is not None:
                        try:
                            units = int(note.findtext("divisions") or "0")
                        except ValueError:
                            units = 0
                    time = note.find("time")
                    if time is not None:
                        try:
                            _, expected = read_meter(time)
                        except ValueError:
                            expected = None
                    continue
                if note.tag != "note":
                    continue
                if note.find("grace") is None:
                    dur_el = note.find("duration")
                    try:
                        positive = Fraction(note.findtext("duration") or "0") > 0
                    except (ValueError, ZeroDivisionError):
                        positive = False
                    if not positive:
                        whole_rest = note.find("rest[@measure='yes']") is not None
                        length = expected if whole_rest else written_quarters(note)
                        ticks = length * units if length is not None else Fraction(0)
                        if ticks <= 0 or ticks.denominator != 1:
                            repairs.append(f"Unresolved duration in {pid}, measure {m.get('number')}. Check original.")
                        else:
                            if dur_el is None:
                                dur_el = etree.Element("duration")
                                head = next((item for item in note if item.tag in ("rest", "pitch", "unpitched")), None)
                                if head is None:
                                    raise ValueError("不能恢复缺少音高或休止标记的音符")
                                head.addnext(dur_el)
                            dur_el.text = str(ticks.numerator)
                            bad_dur_fixed += 1

                pitch = note.find("pitch")
                midi = _pitch_to_midi(pitch) if pitch is not None else None
                for link in note.xpath("notations/slur|notations/tied"):
                    key = (link.get("number", "1"),)
                    pending = open_slurs
                    if link.tag == "tied":
                        key += (note.findtext("voice", "1"), note.findtext("staff", "1"), midi)
                        pending = open_ties
                    if link.get("type") == "start":
                        pending.setdefault(key, []).append(link)
                    elif link.get("type") == "stop" and pending.get(key):
                        pending[key].pop()

        # An extract with a truncated tail may continue ties on a missing page.
        if not strict_failed:
            for pending in (open_slurs, open_ties):
                for links in pending.values():
                    for orphan in links:
                        parent = orphan.getparent()
                        if orphan.tag == "tied":
                            for sound in parent.getparent().findall("tie[@type='start']"):
                                parent.getparent().remove(sound)
                        parent.remove(orphan)
                        dangling_removed += 1

    xsd_quirks = _sanitize_musicxml40_xsd_quirks(root)
    if xsd_quirks["accidental_marks_sanitized"]:
        repairs.append(f"Sanitized {xsd_quirks['accidental_marks_sanitized']} illegal <accidental-mark> attribute(s)")
    if xsd_quirks["directions_reordered"]:
        repairs.append(f"Reordered {xsd_quirks['directions_reordered']} <direction> element(s) to strict MusicXML 4.0 XSD order")
    if xsd_quirks["empty_figured_bass_pruned"]:
        repairs.append(f"Pruned {xsd_quirks['empty_figured_bass_pruned']} empty <figured-bass> element(s) missing <figure>")

    if bad_dur_fixed:
        repairs.append(f"Fixed {bad_dur_fixed} invalid or missing note <duration> value(s) from notation")
    if dangling_removed:
        repairs.append(f"Pruned {dangling_removed} dangling unclosed slur/tie tag(s)")

    from symscore.ops import serialize_musicxml

    out_bytes = serialize_musicxml(root, sanitize_xsd=False)
    if not repairs and not strict_failed:
        repairs.append("No automatic structural repairs applied")
    return out_bytes, repairs


def mismatched_ties(part):
    """Pair adjacent tied chords by pitch, even across measures and chord reordering."""
    previous = {}
    for index, measure in enumerate(part.findall("measure")):
        events = {}
        for note in measure.findall("note"):
            if note.find("grace") is not None:
                continue
            key = (note.findtext("staff", "1").strip(), note.findtext("voice", "1").strip())
            groups = events.setdefault(key, [])
            if not groups or note.find("chord") is None:
                groups.append([])
            pitch = note.find("pitch")
            if pitch is None or note.find("cue") is not None:
                continue
            midi = _pitch_to_midi(pitch)
            if midi is not None:
                groups[-1].append((midi, note))

        for key, groups in events.items():
            last = previous.get(key, [])
            for group in groups:
                starts = [(m, n) for m, n in last if n.find("tie[@type='start']") is not None]
                stops = [(m, n) for m, n in group if n.find("tie[@type='stop']") is not None]
                # A matching pitch always takes precedence over note order.
                unmatched = []
                for m, n in stops:
                    pair = next((i for i, (v, _) in enumerate(starts) if v == m), None)
                    if pair is None:
                        unmatched.append((m, n))
                    else:
                        starts.pop(pair)
                if len(starts) == len(unmatched) == 1:
                    yield measure.get("number", str(index + 1)), key[1], starts[0], unmatched[0]
                last = group
        previous = {key: groups[-1] for key, groups in events.items()}


def _pitch_to_midi(pitch_el: etree._Element) -> Fraction | None:
    step_el = pitch_el.find("step")
    oct_el = pitch_el.find("octave")
    if step_el is None or oct_el is None or not step_el.text or not oct_el.text:
        return None
    step = step_el.text.strip().upper()
    if step not in _STEP_TO_SEMITONE:
        return None
    alter_el = pitch_el.find("alter")
    try:
        alter = Fraction(alter_el.text) if (alter_el is not None and alter_el.text) else Fraction(0)
        octave = int(oct_el.text.strip())
    except (ValueError, ZeroDivisionError):
        return None
    return (octave + 1) * 12 + _STEP_TO_SEMITONE[step] + alter


def _measure_has_cadenza_marker(measure: etree._Element) -> bool:
    for words in measure.findall(".//direction-type/words"):
        txt = (words.text or "").lower()
        if "cadenza" in txt or "senza misura" in txt or "ad lib" in txt:
            return True
    return measure.get("non-controlling") == "yes"


def _measure_has_fingered_tremolo(measure: etree._Element) -> bool:
    for trem in measure.findall(".//notations/ornaments/tremolo"):
        if trem.get("type") in ("start", "stop"):
            return True
    return False


def read_meter(time: etree._Element) -> tuple[str, Fraction]:
    """Read all beat groups (3+2/8 and measures such as 2/4 + 3/8)."""
    numerators = time.findall("beats")
    denominators = time.findall("beat-type")
    if not numerators or len(numerators) != len(denominators):
        raise ValueError("Incomplete meter")
    labels = []
    length = Fraction(0)
    for num, den in zip(numerators, denominators, strict=True):
        numbers = [int(piece.strip()) for piece in (num.text or "").split("+")]
        unit = int(den.text or "")
        if unit <= 0 or min(numbers) <= 0:
            raise ValueError("Nonpositive meter")
        labels.append("+".join(map(str, numbers)) + f"/{unit}")
        length += Fraction(4 * sum(numbers), unit)
    return "+".join(labels), length


def validate_musicxml(source: Path | str | bytes | etree._Element) -> ValidationReport:
    """Validate an orchestral MusicXML score with classical music-theory awareness."""
    root = source if isinstance(source, etree._Element) else parse_musicxml(source)
    theory = load_theory()
    tol = Fraction(theory.validation_policy["duration_tolerance_quarters"]).limit_denominator(1000)

    # Read score-part metadata
    part_names: dict[str, str] = {}
    for sp in root.findall("./part-list/score-part"):
        pid = sp.get("id", "")
        pname_el = sp.find("part-name")
        part_names[pid] = (pname_el.text or pid).strip() if pname_el is not None else pid

    issues: list[ValidationIssue] = []
    summaries: list[PartSummary] = []

    all_parts = root.findall("./part")
    part_measure_counts: list[tuple[str, str, int]] = []
    if not all_parts:
        issues.append(ValidationIssue("error", "empty_score", "", "", "", "Score contains no parts"))

    # Track per-bar cross-part extent, fermata, and split-barline boundaries so unanimous orchestral
    # fermata cadenzas, mid-measure repeat split bars (Beethoven 1/3 m.9+10), and unanimous opening-pickup
    # closing bars (even for parts that rested in bar 1) emit info instead of false errors.
    bar_has_fermata: dict[int, bool] = {}
    bar_has_time: dict[int, bool] = {}
    bar_all_time_labels: dict[int, set[str]] = {}
    bar_has_right_light_light: dict[int, bool] = {}
    bar_has_attacca_words: dict[int, bool] = {}
    bar_has_dacapo: dict[int, bool] = {}
    bar_right_split: dict[int, bool] = {}
    bar_right_backward_repeat: dict[int, bool] = {}
    bar_right_section_end: dict[int, bool] = {}
    bar_left_split: dict[int, bool] = {}
    bar_ending_stop: dict[int, bool] = {}
    bar_ending_start: dict[int, bool] = {}
    bar_part_extents: dict[int, list[tuple[Fraction, Fraction]]] = {}
    bar_all_expected: dict[int, set[Fraction]] = {}
    duration_error_candidates: list[tuple[int, int, Fraction, Fraction, bool]] = []  # (issue_idx, m_idx, actual_q, exp_q, is_last)

    for part in all_parts:
        pid = part.get("id", "")
        pname = part_names.get(pid, pid)
        inst: InstrumentSpec | None = theory.resolve_instrument(pname)

        measures = part.findall("./measure")
        part_measure_counts.append((pid, pname, len(measures)))
        if not measures:
            issues.append(ValidationIssue("error", "empty_part", pid, pname, "", "Part contains no measures"))

        summary = PartSummary(
            part_id=pid,
            part_name=pname,
            resolved_instrument=inst.id if inst else None,
            measure_count=len(measures),
        )

        divisions = Fraction(1)
        expected_quarters = Fraction(4)
        cur_time_label = "4/4"
        free_time = False

        for number, voice, (before, _), (after, _) in mismatched_ties(part):
            issues.append(ValidationIssue(
                severity="error", code="tie_pitch_mismatch", part_id=pid, part_name=pname,
                measure_number=number, voice=voice,
                message=f"Tie connects different pitches (MIDI {before} -> {after}); likely a slur (bowing) misread as a tie",
            ))

        for m_idx, measure in enumerate(measures):
            mnum = measure.get("number", str(m_idx + 1))
            is_implicit = measure.get("implicit") == "yes"
            is_first = m_idx == 0
            is_last = m_idx == len(measures) - 1

            def flag(code: str, message: str, voice: str | None = None, severity: Severity = "error",
                     *, pid=pid, pname=pname, mnum=mnum):
                issues.append(ValidationIssue(severity, code, pid, pname, mnum, message, voice))

            for time_el in measure.findall("attributes/time"):
                bar_has_time[m_idx] = True
                if time_el.find("senza-misura") is not None:
                    free_time = True
                    continue
                try:
                    cur_time_label, expected_quarters = read_meter(time_el)
                    free_time = False
                except ValueError:
                    flag("unparseable_time_signature", "Could not parse time signature", severity="warning")

            # Inspect multilingual text directions
            for words in measure.findall(".//direction-type/words"):
                txt = (words.text or "").strip()
                if not txt:
                    continue
                matched = theory.normalize_marking(txt)
                if matched:
                    summary.normalized_markings.append(
                        {
                            "measure": mnum,
                            "raw": txt,
                            "semantic_id": matched.semantic_id,
                            "canonical": matched.canonical,
                            "zh": matched.zh,
                        }
                    )
                    if matched.semantic_id == "ensemble.divisi" and mnum not in summary.divisi_measures:
                        summary.divisi_measures.append(mnum)

            # Timeline & per-voice tracking
            cursor = Fraction(0)
            last_note_start = Fraction(0)
            voice_spans: dict[str, Fraction] = {}
            voice_main_notes: dict[str, int] = {}
            has_cue = False
            whole_rest_voices: set[str] = set()

            chord_voice = None
            active_voice: str | None = None
            for child in measure:
                tag = child.tag
                if tag == "attributes":
                    if child.find("divisions") is not None:
                        try:
                            units = Fraction(child.findtext("divisions") or "0")
                            if units <= 0:
                                raise ValueError
                            divisions = units
                        except (ValueError, ZeroDivisionError):
                            flag("invalid_divisions", "每四分音符的时值单位必须为正数")
                    continue
                if tag not in ("backup", "forward", "note"):
                    continue
                explicit_v = (child.findtext("voice") or "").strip()
                v = explicit_v or "1"
                is_grace = tag == "note" and child.find("grace") is not None
                dur = Fraction(0)
                if not is_grace:
                    try:
                        dur = Fraction(child.findtext("duration") or "0") / divisions
                        if dur <= 0:
                            raise ValueError
                    except (ValueError, ZeroDivisionError):
                        flag("invalid_duration", "时值缺失或无效", v)
                        chord_voice = None
                        continue
                if tag == "backup":
                    chord_voice = None
                    active_voice = None
                    if dur > cursor:
                        flag("backup_before_measure", "声部回退位置早于小节起点", v)
                    cursor = max(Fraction(0), cursor - dur)
                elif tag == "forward":
                    chord_voice = None
                    cursor += dur
                    target_v = explicit_v or active_voice
                    if target_v is not None:
                        active_voice = target_v
                        voice_spans[target_v] = max(voice_spans.get(target_v, Fraction(0)), cursor)
                else:
                    if sum(node.tag in ("pitch", "unpitched", "rest") for node in child) != 1:
                        flag("invalid_pitch", "音符须指定音高、无固定音高或休止符中的一种", v)
                    is_cue = child.find("cue") is not None
                    is_chord = child.find("chord") is not None
                    if is_grace:
                        chord_voice = None
                    elif is_chord:
                        if chord_voice != v or child.find("rest") is not None:
                            flag("orphan_chord", "和弦缺少同声部的起始音符", v)
                    else:
                        chord_voice = v if child.find("rest") is None else None
                    if is_cue:
                        has_cue = True
                        # Still advance cursor if not chord/grace so backup math stays accurate
                        if not is_grace and not is_chord:
                            cursor += dur
                        continue
                    active_voice = v

                    rest_el = child.find("rest")
                    if rest_el is not None and rest_el.get("measure") == "yes":
                        whole_rest_voices.add(v)

                    pitch_el = child.find("pitch")
                    midi = _pitch_to_midi(pitch_el) if pitch_el is not None else None
                    if pitch_el is not None and (midi is None or not 0 <= int(pitch_el.findtext("octave")) <= 9):
                        flag("invalid_pitch", "音名、变化音或八度无效", v)

                    # Instrument range check (non-harmonic main notes)
                    if midi is not None and inst and inst.range_midi:
                        lo, hi = inst.range_midi
                        if midi < lo or midi > hi:
                            issues.append(
                                ValidationIssue(
                                    severity="warning",
                                    code="out_of_instrument_range",
                                    part_id=pid,
                                    part_name=pname,
                                    measure_number=mnum,
                                    voice=v,
                                    message=f"MIDI pitch {midi} outside playable range [{lo}, {hi}] for {inst.name_en}",
                                )
                            )

                    if not is_grace:
                        if not is_chord:
                            last_note_start = cursor
                            cursor += dur
                            voice_spans[v] = max(voice_spans.get(v, Fraction(0)), cursor)
                        else:
                            voice_spans[v] = max(voice_spans.get(v, Fraction(0)), last_note_start + dur)

                        if not is_chord:
                            voice_main_notes[v] = voice_main_notes.get(v, 0) + 1

            if has_cue:
                summary.cue_measures.append(mnum)
            if len(voice_spans) > 1:
                summary.multi_voice_measures.append(mnum)

            # Duration validation across voices (in quarter-note units)
            if free_time:
                continue
            if measure.find(".//fermata") is not None:
                bar_has_fermata[m_idx] = True
            for bl in measure.findall("./barline"):
                loc = (bl.get("location") or "right").strip().lower()
                bstyle = (bl.findtext("bar-style") or "").strip().lower()
                has_rep = bl.find("repeat") is not None
                end_els = bl.findall("ending")
                has_end = bool(end_els)
                is_section_style = bstyle in ("light-light", "light-heavy", "heavy-light", "heavy-heavy")
                if loc == "left":
                    if has_rep or has_end or is_section_style:
                        bar_left_split[m_idx] = True
                    if any((e.get("type") or "").strip().lower() == "start" for e in end_els):
                        bar_ending_start[m_idx] = True
                elif loc == "right":
                    if has_rep or has_end or is_section_style:
                        bar_right_split[m_idx] = True
                    has_bwd_rep = any(
                        (r.get("direction") or "").strip().lower() == "backward"
                        for r in bl.findall("repeat")
                    )
                    if has_bwd_rep:
                        bar_right_backward_repeat[m_idx] = True
                    is_rep_or_end_stop = has_rep or any(
                        (e.get("type") or "").strip().lower() in ("stop", "discontinue") for e in end_els
                    )
                    if is_rep_or_end_stop or bstyle in ("light-heavy", "heavy-light", "heavy-heavy"):
                        bar_right_section_end[m_idx] = True
                    if bstyle == "light-light":
                        bar_has_right_light_light[m_idx] = True
                    if any((e.get("type") or "").strip().lower() in ("stop", "discontinue") for e in end_els):
                        bar_ending_stop[m_idx] = True
            if any(
                re.search(r"\battacca\b", (w.text or ""), re.I)
                for w in measure.findall("./direction/direction-type/words")
            ):
                bar_has_attacca_words[m_idx] = True
            if (
                any((s.get("dacapo") or "").strip().lower() == "yes" for s in measure.findall(".//sound"))
                or any(
                    re.search(r"\b(?:da\s+capo|d\.?\s*c\.)(?![a-z])", (w.text or ""), re.I)
                    for w in measure.findall("./direction/direction-type/words")
                )
            ):
                bar_has_dacapo[m_idx] = True
            if is_implicit:
                bar_left_split[m_idx] = True
            bar_all_expected.setdefault(m_idx, set()).add(expected_quarters)
            bar_all_time_labels.setdefault(m_idx, set()).add(cur_time_label)
            all_whole_rest_bar = bool(voice_spans) and all(
                v in whole_rest_voices and voice_main_notes.get(v, 0) <= 1 for v in voice_spans
            )
            if voice_spans and not all_whole_rest_bar:
                bar_part_extents.setdefault(m_idx, []).append((max(voice_spans.values()), expected_quarters))

            is_cadenza = _measure_has_cadenza_marker(measure)
            has_fingered_trem = _measure_has_fingered_tremolo(measure)

            short_bar = max(voice_spans.values(), default=0) < expected_quarters - tol
            for v, actual_quarters in voice_spans.items():
                diff = actual_quarters - expected_quarters
                if abs(diff) <= tol:
                    continue

                # Whole-measure rest convention (4 quarters in 3/4 etc.) is legal in MusicXML
                if v in whole_rest_voices and voice_main_notes.get(v, 0) <= 1:
                    continue

                # Classical exceptions
                if is_cadenza and theory.validation_policy["allow_cadenza_irregular_duration"]:
                    issues.append(
                        ValidationIssue(
                            severity="info",
                            code="cadenza_irregular_duration",
                            part_id=pid,
                            part_name=pname,
                            measure_number=mnum,
                            voice=v,
                            message=f"Cadenza/senza-misura duration {float(actual_quarters):.3g}q (nominal {float(expected_quarters):.3g}q)",
                        )
                    )
                    continue

                if (is_first or is_implicit) and short_bar and theory.validation_policy["allow_pickup_anacrusis"]:
                    issues.append(
                        ValidationIssue(
                            severity="info",
                            code="pickup_or_implicit_measure",
                            part_id=pid,
                            part_name=pname,
                            measure_number=mnum,
                            voice=v,
                            message=f"Anacrusis/split measure ({float(actual_quarters):.3g}q of {float(expected_quarters):.3g}q)",
                        )
                    )
                    continue

                if (
                    has_fingered_trem
                    and theory.validation_policy["allow_fingered_tremolo_double_notation"]
                    and abs(actual_quarters - expected_quarters * 2) <= tol
                ):
                    issues.append(
                        ValidationIssue(
                            severity="warning",
                            code="fingered_tremolo_unhalved_duration",
                            part_id=pid,
                            part_name=pname,
                            measure_number=mnum,
                            voice=v,
                            message=f"Fingered tremolo measure sums to 2x time signature ({float(actual_quarters):.3g}q); OMR likely forgot to halve <duration>",
                        )
                    )
                    continue

                duration_error_candidates.append((len(issues), m_idx, actual_quarters, expected_quarters, is_last))
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="measure_duration_mismatch",
                        part_id=pid,
                        part_name=pname,
                        measure_number=mnum,
                        voice=v,
                        message=(
                            f"Voice {v} duration {float(actual_quarters):.3g}q does not match "
                            f"time signature {float(expected_quarters):.3g}q (delta {float(diff):+.3g}q)"
                        ),
                    )
                )

        summaries.append(summary)

    # Post-pass 1: Downgrade unanimous multi-part orchestral fermata-cadenza bars (>=2 playing parts agreeing on
    # extended extent) to info without hiding single-part errors behind N-1 whole rests.
    if (
        len(all_parts) >= 2
        and duration_error_candidates
        and theory.validation_policy["allow_cadenza_irregular_duration"]
    ):
        unanimous_fermata_cadenza_q: dict[int, Fraction] = {}
        for m_idx, exts in bar_part_extents.items():
            if not bar_has_fermata.get(m_idx) or len(exts) < 2:
                continue
            if len(bar_all_expected.get(m_idx, set())) != 1:
                continue
            ref_q = exts[0][0]
            if all(eq > exp_q + tol and abs(eq - ref_q) <= tol for eq, exp_q in exts):
                unanimous_fermata_cadenza_q[m_idx] = ref_q
        for iss_idx, m_idx, actual_q, exp_q, _is_last in duration_error_candidates:
            ref_q = unanimous_fermata_cadenza_q.get(m_idx)
            if ref_q is not None and abs(actual_q - ref_q) <= tol:
                old = issues[iss_idx]
                issues[iss_idx] = ValidationIssue(
                    severity="info",
                    code="cadenza_irregular_duration",
                    part_id=old.part_id,
                    part_name=old.part_name,
                    measure_number=old.measure_number,
                    voice=old.voice,
                    message=f"Orchestral fermata cadenza duration {float(actual_q):.3g}q (nominal {float(exp_q):.3g}q)",
                )

    # Post-pass 2: Classical mid-measure repeat/section split bars (e.g. Beethoven 1/3 Menuetto m.9+m.10)
    # and unanimous orchestral opening/section pickup complementary closing bars (even for parts resting in bar 1).
    if (
        duration_error_candidates
        and theory.validation_policy["allow_pickup_anacrusis"]
        and theory.validation_policy["allow_complementary_final_measure"]
    ):
        min_agree = 2 if len(all_parts) >= 2 else 1
        max_bar_idx = max(bar_all_expected.keys(), default=-1)

        def _unanimous_short(idx: int, *, allow_solo: bool = False) -> tuple[Fraction, Fraction] | None:
            exp_set = bar_all_expected.get(idx)
            exts = bar_part_extents.get(idx)
            req = 1 if allow_solo else min_agree
            if not exp_set or len(exp_set) != 1 or not exts or len(exts) < req:
                return None
            exp_q = next(iter(exp_set))
            ref_q = exts[0][0]
            if all(Fraction(0) < eq < exp_q - tol and abs(eq - ref_q) <= tol for eq, _ in exts):
                return ref_q, exp_q
            return None

        def _bar_unanimous_tlabel(idx: int) -> str | None:
            ts = bar_all_time_labels.get(idx)
            return next(iter(ts)) if (ts and len(ts) == 1) else None

        open_tlabel = _bar_unanimous_tlabel(0)
        bar0_all_implicit = bool(all_parts) and all(
            (m0 := p.find("./measure")) is not None
            and ((m0.get("implicit") or "").lower() == "yes" or (m0.get("number") or "").strip() == "0")
            for p in all_parts
        )
        u0 = _unanimous_short(0, allow_solo=bar0_all_implicit)
        split_bar_q: dict[int, tuple[Fraction, str]] = {}  # m_idx -> (approved_q, info_code)
        opening_pickup_val: tuple[Fraction, Fraction, str] | None = (
            (u0[0], u0[1], open_tlabel) if (u0 is not None and open_tlabel is not None) else None
        )
        active_pickup: tuple[Fraction, Fraction, str] | None = opening_pickup_val
        consumed: set[int] = set()

        for idx in range(max_bar_idx + 1):
            cur_short = _unanimous_short(idx)
            nxt_short = _unanimous_short(idx + 1) if idx < max_bar_idx else None
            r_split = bar_right_split.get(idx, False)
            r_bwd_repeat = bar_right_backward_repeat.get(idx, False)
            r_section_end = bar_right_section_end.get(idx, False)
            l_split_next = bar_left_split.get(idx + 1, False) if idx < max_bar_idx else False
            next_ending_start = bar_ending_start.get(idx + 1, False) if idx < max_bar_idx else False
            has_boundary = r_split or l_split_next
            volta_boundary = bar_ending_stop.get(idx, False) and next_ending_start
            cur_tlabel = _bar_unanimous_tlabel(idx)
            prev_tlabel = _bar_unanimous_tlabel(idx - 1) if idx >= 1 else None
            next_tlabel = _bar_unanimous_tlabel(idx + 1) if idx < max_bar_idx else None
            meter_changes_here = (
                idx >= 1
                and bar_has_time.get(idx, False)
                and cur_tlabel is not None
                and prev_tlabel is not None
                and cur_tlabel != prev_tlabel
            )
            meter_changes_next = (
                idx < max_bar_idx
                and bar_has_time.get(idx + 1, False)
                and cur_tlabel is not None
                and next_tlabel is not None
                and next_tlabel != cur_tlabel
            )

            if idx in consumed:
                if (
                    meter_changes_next
                    or (idx > 0 and r_section_end and not volta_boundary)
                    or (idx > 0 and l_split_next and not next_ending_start)
                ):
                    active_pickup = None
                continue

            # Rule B1: New-section meter-change anacrusis immediately following a right double/repeat barline
            # (e.g. Beethoven 9 Finale m.596 Andante maestoso 3/2, m.657 6/4 [3/2!=6/4!]; Beethoven 6/3 m.206 3/4).
            if (
                idx >= 1
                and idx < max_bar_idx
                and not r_section_end
                and cur_short is not None
                and cur_tlabel is not None
                and bar_right_split.get(idx - 1, False)
                and meter_changes_here
            ):
                split_bar_q[idx] = (cur_short[0], "section_pickup_measure")
                consumed.add(idx)
                active_pickup = (
                    None
                    if (meter_changes_next or (l_split_next and not next_ending_start))
                    else (cur_short[0], cur_short[1], cur_tlabel)
                )
                continue

            # Rule B2: Unanimous orchestral fermata + backward-repeat ending right before a new-meter section
            # (e.g. Beethoven 6/3 m.205 2/4 fermata repeat before m.206 3/4 Tempo I).
            if (
                idx >= 1
                and cur_short is not None
                and r_bwd_repeat
                and bar_has_fermata.get(idx, False)
                and meter_changes_next
            ):
                split_bar_q[idx] = (cur_short[0], "split_repeat_measure")
                consumed.add(idx)
                active_pickup = None
                continue

            # Rule C: Unanimous attacca final-measure split handoff (e.g. Bach B Minor Mass BWV 232/07a m.95)
            if (
                idx == max_bar_idx
                and cur_short is not None
                and bar_has_right_light_light.get(idx, False)
                and bar_has_attacca_words.get(idx, False)
            ):
                split_bar_q[idx] = (cur_short[0], "attacca_split_measure")
                consumed.add(idx)
                continue

            # Rule D: Da Capo final-measure returning directly into m.1's opening pickup (e.g. Beethoven 8/3 m.83)
            if (
                idx == max_bar_idx
                and cur_short is not None
                and bar_has_dacapo.get(idx, False)
                and opening_pickup_val is not None
                and cur_tlabel == opening_pickup_val[2]
                and cur_short[1] == opening_pickup_val[1]
                and abs((cur_short[0] + opening_pickup_val[0]) - cur_short[1]) <= tol
            ):
                split_bar_q[idx] = (cur_short[0], "complementary_final_measure")
                consumed.add(idx)
                continue

            if (
                idx >= 1
                and has_boundary
                and not volta_boundary
                and not meter_changes_next
                and cur_tlabel is not None
                and next_tlabel == cur_tlabel
                and cur_short is not None
                and nxt_short is not None
                and cur_short[1] == nxt_short[1]
                and abs((cur_short[0] + nxt_short[0]) - cur_short[1]) <= tol
            ):
                split_bar_q[idx] = (cur_short[0], "split_repeat_measure")
                split_bar_q[idx + 1] = (nxt_short[0], "split_repeat_measure")
                consumed.add(idx)
                consumed.add(idx + 1)
                active_pickup = (nxt_short[0], nxt_short[1], next_tlabel)
                continue

            if (
                idx >= 1
                and active_pickup is not None
                and cur_short is not None
                and (idx == max_bar_idx or r_split)
                and cur_tlabel == active_pickup[2]
                and cur_short[1] == active_pickup[1]
                and abs((cur_short[0] + active_pickup[0]) - cur_short[1]) <= tol
            ):
                code = "complementary_final_measure" if idx == max_bar_idx else "split_repeat_measure"
                split_bar_q[idx] = (cur_short[0], code)
                consumed.add(idx)
                # Preserve active_pickup ONLY across same-meter 1st->2nd volta ending transition
                if meter_changes_next or (idx < max_bar_idx and not volta_boundary):
                    active_pickup = None
                continue

            # Rule A: Full-bar light-light double barline without meter change (e.g. mid-movement key change)
            # preserves active_pickup; ANY meter change, repeat, light-heavy/heavy section end, or left split resets it.
            if meter_changes_next:
                active_pickup = None
            elif idx > 0 and r_section_end and not volta_boundary:
                active_pickup = None
            elif idx > 0 and l_split_next and not next_ending_start:
                active_pickup = None

        for iss_idx, m_idx, actual_q, exp_q, _is_last in duration_error_candidates:
            if issues[iss_idx].severity != "error":
                continue
            approved = split_bar_q.get(m_idx)
            if approved is not None and abs(actual_q - approved[0]) <= tol:
                old = issues[iss_idx]
                issues[iss_idx] = ValidationIssue(
                    severity="info",
                    code=approved[1],
                    part_id=old.part_id,
                    part_name=old.part_name,
                    measure_number=old.measure_number,
                    voice=old.voice,
                    message=f"Split repeat/complementary measure ({float(actual_q):.3g}q of {float(exp_q):.3g}q)",
                )

    # Cross-part measure alignment check (vital for full scores)
    if len(part_measure_counts) > 1:
        counts = {c for _, _, c in part_measure_counts}
        if len(counts) > 1:
            detail = ", ".join(f"{name}={cnt}" for _, name, cnt in part_measure_counts)
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="cross_part_measure_count_mismatch",
                    part_id="*",
                    part_name="Score",
                    measure_number="*",
                    message=f"Parts have inconsistent measure counts: {detail}",
                )
            )

    valid = not any(i.severity == "error" for i in issues)
    return ValidationReport(valid=valid, part_summaries=summaries, issues=issues)
