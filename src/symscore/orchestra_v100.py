"""v1.0.0 Berlin Philharmonic Multi-Movement Full-Set Part-Book Publisher.

Automates the core concert-week orchestral library publishing workflow:
  1. `align_multimovement_parts`:
     - Reads 1..12 movement MusicXML / MXL scores of a symphony or concerto.
     - Classifies every part into Philharmonic score order (`classify_orchestral_instrument`) and
       aligns stands across movements by canonical seat `(rank, cue, seat_ordinal)` — seamlessly
       matching multilingual labels (`Flute 1` <-> `1. Flöte`) and crook changes across movements
       (`D Horn 1` <-> `E Horn 1` <-> `F Horn 1`), while marking absent movements explicitly `TACET`.
  2. `build_multimovement_partbooks_zip`:
     - Prepares each stand's movement MusicXML with landmark-safe multirests (`optimize_multirest_layout`),
       concert paper sizing (`CONCERT_PAPER_PRESETS`: B4 / 9x12" / 10x13" / A4), and recto odd-page
       turn optimization (`optimize_page_turns`), optionally injecting transposed entrance cues.
     - Renders an Urtext Concert Cover Page per stand (Work, Composer, Stand/Desk copies from
       `DESK_ROSTER_PRESETS`, full Movement & TACET index, Archive Code & Library Stamp), stitches
       all movements (engraved via native MuseScore PDF or fast layout summary fallback) with
       mirror-margin outer page numbers & running headers, and optionally imposes print-shop-ready
       2-up duplex saddle-stitch booklet PDFs (`impose_duplex_booklet_pdf`).
     - Bundles a master `00_Librarian_Print_Order_Sheet.pdf` (exact copy counts & total sheets for
       every stand), per-stand part-book PDFs, optional duplex booklets, prepared MusicXML parts,
       and SHA-256 verified `partbook_manifest.json` into a single production ZIP.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import io
import json
import os
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import fitz
from lxml import etree

from symscore.ops import _get_part_name, serialize_musicxml
from symscore.orchestra_pro import generate_cue_notes
from symscore.orchestra_v090 import (
    CONCERT_PAPER_PRESETS,
    impose_duplex_booklet_pdf,
    optimize_page_turns,
)
from symscore.orchestra_v092 import DESK_ROSTER_PRESETS, _pdf_font
from symscore.orchestra_v093 import (
    _fit_text_to_width,
    classify_orchestral_instrument,
)
from symscore.orchestra_v096 import _extract_work_title
from symscore.orchestra_v099 import (
    _DANIELS_TO_DESK_KEY,
    _normalize_roster_preset,
    _safe_filename_slug,
    optimize_multirest_layout,
)
from symscore.validator import (
    _sanitize_musicxml40_xsd_quirks,
    _score_bytes,
    parse_musicxml,
    validate_musicxml,
)

_MM_TO_PT = 72.0 / 25.4
_LEADING_ORD_RE = re.compile(r"^\s*(\d+)\s*[\.\)\-]\s*")
_ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII")
# Only Violin I / Violin II encode their section number directly inside `cue` ('Vln.I' / 'Vln.II').
# Viola / Cello / Contrabass preserve explicit seat ordinals (e.g. 'Viola 2' stays ord 2, never forced to 1!).
_SECTION_ENCODED_CUES = frozenset({"Vln.I", "Vln.II"})
_GENERIC_BUCKET_CUES = frozenset({"Perc.", "Solo", "Choir", "Inst.", "Keyb.", "Other"})
_SUBTYPE_SENSITIVE_CUES = frozenset({"A.Fl.", "Fl.", "Rec.", "Sax.", "Cl.", "Ob.", "Bsn.", "Tpt.", "Tbn."})
_VOICE_SUBTYPE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:\bsubcontrabass\b|subkontrabass|超倍低音)", re.IGNORECASE), "subcontrabass"),
    (re.compile(r"(?:\bcontrabass\b|\bdouble\s+bass\b|\bkontrabass|倍低音)", re.IGNORECASE), "contrabass"),
    (re.compile(r"(?:\bgreat\s*bass\b|\bgro(?:ß|ss)bass|\bsub\s*bass\b|大低音)", re.IGNORECASE), "great_bass"),
    (re.compile(r"(?:\bbaritone\b|\bbariton(?=\b|sax|horn|oboe)|上低音|次低音)", re.IGNORECASE), "baritone"),
    (re.compile(r"(?:\btenor(?=\b|fl[öo]t|block|sax|klar|pos|horn|tuba)|次中音)", re.IGNORECASE), "tenor"),
    (re.compile(r"(?:\balto\b|\balt(?=\b|fl[öo]t|block|sax|klar|pos|horn)|中音)", re.IGNORECASE), "alto"),
    (re.compile(r"(?:\bsopranino(?=\b|fl[öo]t|block|sax)|超高音)", re.IGNORECASE), "sopranino"),
    (re.compile(r"(?:\bsoprano\b|\bsopran(?=\b|fl[öo]t|block|sax|klar)|高音)", re.IGNORECASE), "soprano"),
    (re.compile(r"(?:\bbasset(?=\b|horn|klar)|巴塞)", re.IGNORECASE), "basset"),
    (re.compile(r"(?:\bbass(?=\b|fl[öo]t|block|sax|klar|pos|horn|tuba|fagott)|低音)", re.IGNORECASE), "bass"),
    (re.compile(r"(?:\bpiccolo(?=\b|fl[öo]t)|短笛|高音短)", re.IGNORECASE), "piccolo"),
    (re.compile(r"(?:\bcor\s+anglais\b|\benglish\s+horn\b|\benglischhorn\b|英国管)", re.IGNORECASE), "english_horn"),
    (re.compile(r"(?:\bheckelphone\b|\bd['’]amore\b)", re.IGNORECASE), "damore"),
    (re.compile(r"(?:\bflugelhorn\b|\bfl[üu]gelhorn\b|\bcornet\b|\bcimbasso\b|\beuphonium\b|\bwagner\b)", re.IGNORECASE), "special_brass"),
)
_MULTILINGUAL_VLN_RE = re.compile(
    r"^\s*(?:(?P<lead>[12])\s*(?:\.|er|e|°|st|nd)?\s*(?:violinen|violine|violons|violon|violini|violino|geigen|geige|violins|violin)"
    r"|(?P<zh>第[一二])小提琴)\b",
    re.IGNORECASE,
)
_LEADING_CROOK_RE = re.compile(
    r"^\s*(?P<key>[A-G](?:b|#|♭|♯|-flat|-sharp|es|is)?)(?=\s+)(?:\s+)(?P<rest>(?:horn|cor|corno|trumpet|trompet|tromba|clarinet|klarinett|clarinette)\b.*)$",
    re.IGNORECASE,
)
_IN_CROOK_RE = re.compile(
    r"^(?P<head>.*?)\s+\bin\s+(?P<key>[A-G](?:b|#|♭|♯|-flat|-sharp|es|is)?)(?=$|[\s\)\],;:/])(?P<tail>.*)$",
    re.IGNORECASE,
)

_VALID_NOTE_TYPES = frozenset({
    "1024th", "512th", "256th", "128th", "64th", "32nd", "16th",
    "eighth", "quarter", "half", "whole", "breve", "long", "maxima",
})


@functools.lru_cache(maxsize=1)
def _get_musicxml40_xsd() -> etree.XMLSchema | None:
    """Load and cache the official W3C MusicXML 4.0 XMLSchema bundled inside symscore/schema."""
    pkg_dir = Path(__file__).resolve().parent
    repo_root = pkg_dir.parents[1]
    candidates: list[Path] = []
    env_dir = (os.environ.get("MUSICXML_XSD_DIR") or "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.extend([
        pkg_dir / "schema",
        repo_root / "schema",
        repo_root.parent / "gm_v2_native" / "MuseScore" / "src" / "importexport" / "musicxml" / "schema",
    ])
    for xsd_dir in candidates:
        xsd_path = xsd_dir / "musicxml.xsd"
        if not xsd_path.is_file():
            continue

        class _LocalRes(etree.Resolver):
            def resolve(self, url, pubid, context):  # noqa: ANN001
                cand = xsd_dir / Path(url).name
                if cand.exists():
                    return self.resolve_filename(str(cand), context)
                return None

        try:
            parser = etree.XMLParser()
            parser.resolvers.add(_LocalRes())
            return etree.XMLSchema(etree.parse(str(xsd_path), parser))
        except Exception:
            continue
    return None


def _validate_part_musicxml40_strict(part_xml: bytes, label: str) -> None:
    """Validate final part MusicXML against official MusicXML 4.0 XSD (fail-closed if XSD is missing)."""
    doc = etree.fromstring(part_xml)
    for t_el in doc.findall(".//note/type"):
        val = (t_el.text or "").strip()
        if val and val not in _VALID_NOTE_TYPES:
            raise ValueError(f"MusicXML 4.0 XSD validation failed for {label}: invalid <note><type> {val!r}")
    schema = _get_musicxml40_xsd()
    if schema is None:
        raise RuntimeError(
            f"MusicXML 4.0 XSD validation unavailable for {label}: official musicxml.xsd could not be loaded"
        )
    if not schema.validate(doc):
        err = schema.error_log.last_error
        raise ValueError(f"MusicXML 4.0 XSD validation failed for {label}: {err}")
    vrep = validate_musicxml(doc)
    if not vrep.valid:
        errs = [i.message for i in vrep.issues if getattr(i.severity, "value", str(i.severity)) == "error"]
        first_err = errs[0] if errs else "structural validation error"
        raise ValueError(f"MusicXML 4.0 XSD validation failed for {label}: {first_err}")


PdfRenderHook = Callable[[bytes, str], bytes | None]


def _unpack_score_bytes(raw: bytes) -> bytes:
    """Safely unpack plain MusicXML or compressed `.mxl` using validator._score_bytes (50 MiB cap + container.xml)."""
    xml_bytes, _ = _score_bytes(raw)
    return xml_bytes


def _normalize_generic_instrument_token(part_name: str) -> str:
    """Normalize distinct percussion/generic instrument names (e.g. 'Triangle' vs 'Bass Drum') without splitting ordinals."""
    low = (part_name or "").strip().lower()
    low = re.sub(r"^\s*\d+\s*[\.\)\-]\s*", "", low)
    low = re.sub(r"\s+\d+\s*$", "", low)
    low = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", low).strip("_")
    return low or "generic"


def _normalize_name_for_classification(part_name: str) -> str:
    """Normalize multilingual leading-ordinal violins (e.g. '1. Violine', '2. Geige', '第一小提琴')
    before orchestral classification so they unify with 'Violin I' / 'Violin II'."""
    s = (part_name or "").strip()
    m = _MULTILINGUAL_VLN_RE.match(s)
    if m:
        lead = m.group("lead")
        zh = m.group("zh")
        if lead == "1" or zh == "第一":
            return "Violin I"
        if lead == "2" or zh == "第二":
            return "Violin II"
    return s


def _extract_subtype_token(part_name: str, cue: str, family: str, slot: str) -> str:
    """Disambiguate distinct instruments sharing a classifier cue (e.g. Alto/Bass Flute,
    Alto/Tenor Sax, Alto/Tenor Recorder, Triangle/Bass Drum, 中音长笛/低音长笛) without splitting crook changes."""
    if cue in _GENERIC_BUCKET_CUES or (family in ("other", "solo") and not slot):
        return _normalize_generic_instrument_token(part_name)
    if cue in _SUBTYPE_SENSITIVE_CUES:
        raw = part_name or ""
        for pat, canon in _VOICE_SUBTYPE_PATTERNS:
            if pat.search(raw):
                return canon
    return ""


def _safe_seat_key(*parts: object) -> str:
    """Build a collision-free, delimiter-free ASCII seat key ([A-Za-z0-9_.-]) preserving non-ASCII identity."""
    raw_strs = [str(p or "").strip() for p in parts if str(p or "").strip()]
    toks: list[str] = []
    lost_chars = False
    for s in raw_strs:
        cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", s).strip("_")
        if cleaned != s:
            lost_chars = True
        if cleaned:
            toks.append(cleaned)
    base = "_".join(toks) or "stand"
    if lost_chars:
        h = hashlib.sha1("\x1f".join(raw_strs).encode("utf-8")).hexdigest()[:8]
        return f"{base}_{h}"
    return base


def _strip_crook_info(part_name: str) -> tuple[str, str]:
    """Extract `(neutral_base_name, crook_key)` if a brass/wind name specifies a transposition crook."""
    s = (part_name or "").strip()
    m1 = _LEADING_CROOK_RE.match(s)
    if m1:
        return m1.group("rest").strip(), m1.group("key").strip()
    m2 = _IN_CROOK_RE.match(s)
    if m2:
        base = f"{m2.group('head').strip()} {m2.group('tail').strip()}".strip()
        return base, m2.group("key").strip()
    return s, ""


def _derive_neutral_stand_name(observed_names: list[str]) -> str:
    """Derive a clean cover name for a stand; if crooks change across movements (e.g. D Horn 1 -> F Horn 1),
    produce a neutral crook-spanning label like 'Horn 1 (in D / F)' instead of overwriting later movements."""
    uniq = [n.strip() for n in dict.fromkeys(observed_names) if n and n.strip() and not re.match(r"^P\d+$", n.strip())]
    if not uniq:
        return (observed_names[0] if observed_names else "Part").strip() or "Part"
    if len(uniq) == 1:
        return uniq[0]
    crooks: list[str] = []
    bases: list[str] = []
    for nm in uniq:
        b, ck = _strip_crook_info(nm)
        if ck:
            if ck not in crooks:
                crooks.append(ck)
            if b and b not in bases:
                bases.append(b)
    if len(crooks) >= 2 and bases:
        return f"{bases[0]} (in {' / '.join(crooks)})"
    return max(uniq, key=len)


def _format_compact_tacet_ranges(mvs: list[int]) -> str:
    """Format movement numbers into compact Roman ranges (e.g. [2..12] -> 'II-XII', [1,2,4,6,7,8] -> 'I-II, IV, VI-VIII')."""
    if not mvs:
        return "-"
    nums = sorted(set(int(x) for x in mvs))

    def _r(n: int) -> str:
        return _ROMAN[n - 1] if 1 <= n <= len(_ROMAN) else str(n)

    out: list[str] = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
        else:
            out.append(f"{_r(start)}-{_r(prev)}" if prev > start else _r(start))
            start = prev = n
    out.append(f"{_r(start)}-{_r(prev)}" if prev > start else _r(start))
    return ", ".join(out)


def _extract_composer(root: etree._Element) -> str:
    for cr in root.findall("./identification/creator"):
        if (cr.get("type") or "").strip().lower() == "composer" and (cr.text or "").strip():
            return (cr.text or "").strip()
    for cr in root.findall("./identification/creator"):
        if (cr.text or "").strip():
            return (cr.text or "").strip()
    return ""


def _extract_movement_label(root: etree._Element, filename: str, index_1: int) -> str:
    mv_title = (root.findtext("./movement-title") or "").strip()
    mv_num = (root.findtext("./movement-number") or "").strip()
    roman = _ROMAN[index_1 - 1] if 1 <= index_1 <= len(_ROMAN) else str(index_1)
    if mv_title:
        if re.match(r"^(?:[IVXLC]+|\d+)[\.\s:\-]", mv_title):
            return mv_title
        return f"{roman}. {mv_title}"
    if mv_num:
        return f"{roman}. Movement {mv_num}"
    stem = Path(filename).stem.replace("_", " ").strip()
    return f"{roman}. {stem}" if stem else f"{roman}. Movement {index_1}"


def _extract_first_tempo_and_meter(part: etree._Element) -> tuple[str, str, int]:
    ms = part.findall("./measure")
    bar_count = len(ms)
    meter = ""
    tempo = ""
    if ms:
        tm = ms[0].find("./attributes/time")
        if tm is not None:
            b = (tm.findtext("beats") or "").strip()
            bt = (tm.findtext("beat-type") or "").strip()
            if b and bt:
                meter = f"{b}/{bt}"
        for d in ms[0].findall("./direction"):
            for w in d.findall("./direction-type/words"):
                txt = (w.text or "").strip()
                if txt and len(txt) <= 42 and not tempo:
                    tempo = txt
                    break
            if not tempo:
                snd = d.find("./sound[@tempo]")
                if snd is not None and (snd.get("tempo") or "").strip():
                    tempo = f"q={snd.get('tempo').strip()}"
    return meter or "—", tempo or "—", bar_count


def _extract_seat_ordinal(part_name: str, cls_info: dict) -> int:
    sub = int(cls_info.get("sub_num") or 0)
    if sub > 0:
        return sub
    m = _LEADING_ORD_RE.match(part_name or "")
    if m:
        try:
            v = int(m.group(1))
            if 1 <= v <= 12:
                return v
        except ValueError:
            pass
    return 0


def _part_has_sounding_notes(part: etree._Element) -> bool:
    for n in part.findall("./measure/note"):
        if n.find("rest") is None and n.find("cue") is None:
            return True
    return False


_ATTACCA_NEG_RE = re.compile(r"\b(?:non|not|no|senza|without)\s+(?:attacca|segue)\b", re.IGNORECASE)
_ATTACCA_POS_RE = re.compile(r"\b(?:attacca|segue\s+subito)\b", re.IGNORECASE)


def _movement_ends_with_attacca(root: etree._Element) -> bool:
    """Detect whether a movement concludes with an `attacca` / `segue subito` directive in its last 2 bars (B27)."""
    for p in root.findall("./part"):
        ms = p.findall("./measure")
        for m in ms[-2:]:
            for d in m.findall("./direction"):
                texts = [
                    (el.text or "").strip()
                    for el in (*d.findall("./direction-type/words"), *d.findall("./direction-type/other-direction"))
                    if (el.text or "").strip() and not (el.text or "").strip().startswith("GSCORE_UNCERTAIN:")
                ]
                if not texts:
                    continue
                joined = " ".join(texts)
                if _ATTACCA_NEG_RE.search(joined):
                    continue
                if _ATTACCA_POS_RE.search(joined):
                    return True
    return False


def _count_omr_uncertain_markers(root: etree._Element) -> int:
    """Count unresolved Stage 3.7 `GSCORE_UNCERTAIN:` markers anywhere in a MusicXML score."""
    return sum(
        1
        for od in root.findall(".//direction-type/other-direction")
        if (od.text or "").strip().startswith("GSCORE_UNCERTAIN:")
    )


def _slice_single_part_xml(root: etree._Element, part_id: str) -> bytes:
    """Slice one `<part>` from an already-parsed score preserving work/credits/defaults and XSD 4.0 validity."""
    from symscore.ops import _release_full_score_breaks

    src_part_count = len(root.findall("./part"))
    new_root = etree.Element(root.tag, attrib=dict(root.attrib), nsmap=root.nsmap)
    saw_part_list = False
    for ch in root:
        if not isinstance(ch.tag, str):
            continue
        if ch.tag == "part-list":
            saw_part_list = True
            pl = etree.SubElement(new_root, "part-list")
            for sp in ch.findall("./score-part"):
                if sp.get("id") == part_id:
                    pl.append(copy.deepcopy(sp))
                    break
            if len(pl) == 0:
                sp_fb = etree.SubElement(pl, "score-part", id=part_id)
                etree.SubElement(sp_fb, "part-name").text = part_id
        elif ch.tag == "part":
            if ch.get("id") == part_id:
                p_cp = copy.deepcopy(ch)
                if src_part_count >= 2:
                    _release_full_score_breaks(p_cp)
                new_root.append(p_cp)
        else:
            new_root.append(copy.deepcopy(ch))
    if not saw_part_list:
        pl = etree.Element("part-list")
        sp_fb = etree.SubElement(pl, "score-part", id=part_id)
        etree.SubElement(sp_fb, "part-name").text = part_id
        new_root.insert(0, pl)
    _sanitize_musicxml40_xsd_quirks(new_root)
    return serialize_musicxml(new_root)


def align_multimovement_parts(
    movements: list[tuple[str, bytes]],
    *,
    roster_preset: str = "classical_12_10_8_8_6",
) -> dict:
    """Align orchestral seats across 1..12 movements in Philharmonic full-score order with TACET detection."""
    if not movements:
        raise ValueError("At least one movement MusicXML/MXL file is required")
    if len(movements) > 12:
        raise ValueError("Maximum 12 movements per part-book publication")
    roster_key = _normalize_roster_preset(roster_preset)
    roster_cfg = DESK_ROSTER_PRESETS[roster_key]
    string_desks: dict[str, int] = dict(roster_cfg.get("string_desks") or {})

    mv_summaries: list[dict] = []
    # seat_key = (rank, cue, bucket_token, ord_val) -> stand metadata
    stands_map: dict[tuple[int, str, str, int], dict] = {}
    work_title = ""
    composer = ""

    for mv_idx, (fname, raw_bytes) in enumerate(movements, start=1):
        xml_bytes = _unpack_score_bytes(raw_bytes)
        root = parse_musicxml(xml_bytes)
        parts = root.findall("./part")
        if not parts:
            raise ValueError(f"Movement {mv_idx} ({fname}) contains no <part> elements")

        if not work_title:
            work_title = _extract_work_title(root) or Path(fname).stem.replace("_", " ")
        if not composer:
            composer = _extract_composer(root)

        mv_label = _extract_movement_label(root, fname, mv_idx)
        meter0, tempo0, bars0 = _extract_first_tempo_and_meter(parts[0])
        mv_summaries.append(
            {
                "index": mv_idx,
                "filename": Path(fname).name,
                "label": mv_label,
                "bars": bars0,
                "meter": meter0,
                "tempo": tempo0,
                "part_count": len(parts),
            }
        )

        # Two-pass seat assignment per movement:
        # Pass 1 reserves ALL explicit seat ordinals (so 'Flute' before 'Flute 1' never steals ord 1!)
        # Pass 2 assigns unnumbered parts to the first free positive ordinal.
        parsed_parts: list[dict] = []
        for p_idx, part in enumerate(parts):
            pid = part.get("id") or f"P{p_idx + 1}"
            pname = (_get_part_name(root, pid) or pid).strip()
            norm_name = _normalize_name_for_classification(pname)
            cls = classify_orchestral_instrument(norm_name)
            rank = int(cls["rank"])
            cue = str(cls["cue"])
            family = str(cls["family"])
            slot = str(cls.get("daniels_slot") or "")
            bucket_token = _extract_subtype_token(pname, cue, family, slot)
            explicit_ord = 0 if cue in _SECTION_ENCODED_CUES else _extract_seat_ordinal(pname, cls)
            parsed_parts.append(
                {
                    "part": part,
                    "pid": pid,
                    "pname": pname,
                    "rank": rank,
                    "cue": cue,
                    "family": family,
                    "slot": slot,
                    "bucket_token": bucket_token,
                    "explicit_ord": explicit_ord,
                    "ord_val": 0,
                }
            )

        used_keys_this_mv: set[tuple[int, str, str, int]] = set()
        # Pass 1: reserve ALL unique explicit ordinals first (duplicate explicit ordinals defer to Pass 2
        # so a duplicate 'Flute 1' NEVER steals a later explicit 'Flute 2' seat!)
        for item in parsed_parts:
            if item["explicit_ord"] > 0:
                ord_val = int(item["explicit_ord"])
                cand = (item["rank"], item["cue"], item["bucket_token"], ord_val)
                if cand not in used_keys_this_mv:
                    item["ord_val"] = ord_val
                    used_keys_this_mv.add(cand)

        # Pass 2: assign unnumbered parts & duplicate explicit parts to first available ordinal
        for item in parsed_parts:
            if item["ord_val"] == 0:
                ord_val = max(1, int(item["explicit_ord"]) or 1)
                while (item["rank"], item["cue"], item["bucket_token"], ord_val) in used_keys_this_mv:
                    ord_val += 1
                item["ord_val"] = ord_val
                used_keys_this_mv.add((item["rank"], item["cue"], item["bucket_token"], ord_val))

        for item in parsed_parts:
            part = item["part"]
            pid = item["pid"]
            pname = item["pname"]
            rank = item["rank"]
            cue = item["cue"]
            family = item["family"]
            slot = item["slot"]
            bucket_token = item["bucket_token"]
            ord_val = item["ord_val"]

            seat_key = (rank, cue, bucket_token, ord_val)
            seat_key_str = (
                _safe_seat_key(rank, cue, bucket_token, ord_val)
                if bucket_token
                else _safe_seat_key(rank, cue, ord_val)
            )
            playing = _part_has_sounding_notes(part)
            desk_key = _DANIELS_TO_DESK_KEY.get(slot)
            copies = int(string_desks.get(desk_key, 1)) if desk_key else 1

            st = stands_map.get(seat_key)
            if st is None:
                st = {
                    "seat_key": seat_key_str,
                    "rank": rank,
                    "seat_ordinal": ord_val,
                    "family": family,
                    "cue": cue,
                    "daniels_slot": slot,
                    "display_name": pname,
                    "observed_names": [pname],
                    "copies_required": copies,
                    "movements": {},
                }
                stands_map[seat_key] = st
            else:
                st["observed_names"].append(pname)
                st["display_name"] = _derive_neutral_stand_name(st["observed_names"])

            st["movements"][mv_idx] = {
                "part_id": pid,
                "part_name": pname,
                "tacet": not playing,
                "bars": len(part.findall("./measure")),
            }

    ordered_stands: list[dict] = []
    for stand_no, seat_key in enumerate(sorted(stands_map.keys()), start=1):
        st = stands_map[seat_key]
        mv_entries: list[dict] = []
        tacet_mvs: list[int] = []
        for mv in mv_summaries:
            m_idx = mv["index"]
            hit = st["movements"].get(m_idx)
            if hit is None:
                mv_entries.append(
                    {
                        "movement_index": m_idx,
                        "movement_label": mv["label"],
                        "part_id": None,
                        "part_name": "",
                        "tacet": True,
                        "absent_from_score": True,
                        "bars": mv["bars"],
                    }
                )
                tacet_mvs.append(m_idx)
            else:
                if hit["tacet"]:
                    tacet_mvs.append(m_idx)
                mv_entries.append(
                    {
                        "movement_index": m_idx,
                        "movement_label": mv["label"],
                        "part_id": hit["part_id"],
                        "part_name": hit["part_name"],
                        "tacet": hit["tacet"],
                        "absent_from_score": False,
                        "bars": hit["bars"],
                    }
                )
        ordered_stands.append(
            {
                "stand_number": stand_no,
                "seat_key": st["seat_key"],
                "display_name": st["display_name"],
                "family": st["family"],
                "cue": st["cue"],
                "copies_required": st["copies_required"],
                "tacet_movements": tacet_mvs,
                "playing_movements": [mv["index"] for mv in mv_summaries if mv["index"] not in tacet_mvs],
                "movements": mv_entries,
            }
        )

    return {
        "work_title": work_title or "Symphony",
        "composer": composer,
        "roster_preset": roster_key,
        "roster_label_zh": roster_cfg["label_zh"],
        "roster_label_en": roster_cfg["label_en"],
        "movement_count": len(mv_summaries),
        "movements": mv_summaries,
        "stand_count": len(ordered_stands),
        "total_tacet_entries": sum(len(s["tacet_movements"]) for s in ordered_stands),
        "total_copy_count": sum(int(s["copies_required"]) for s in ordered_stands),
        "stands": ordered_stands,
    }


def _page_size_pt(preset_key: str) -> tuple[float, float]:
    cfg = CONCERT_PAPER_PRESETS[preset_key]
    return float(cfg["width_mm"]) * _MM_TO_PT, float(cfg["height_mm"]) * _MM_TO_PT


def _draw_fitted_box(
    page: fitz.Page,
    rect: fitz.Rect,
    text: str,
    *,
    fontsize: float,
    color: tuple[float, float, float],
    align: int = fitz.TEXT_ALIGN_LEFT,
    min_size: float = 6.5,
) -> None:
    """Insert CJK/Latin text into `rect`, shrinking font size automatically and never silently dropping overflow."""
    fname = _pdf_font(text)
    fs = float(fontsize)
    while fs > min_size:
        rc = page.insert_textbox(rect, text, fontname=fname, fontsize=fs, color=color, align=align)
        if rc >= 0:
            return
        fs = max(min_size, fs - 0.8)
    rc = page.insert_textbox(rect, text, fontname=fname, fontsize=min_size, color=color, align=align)
    if rc < 0:
        # Fallback: single-line elided text via _fit_text_to_width so headers/labels never disappear silently
        one_line = re.sub(r"\s+", " ", text or "").strip()
        fitted = _fit_text_to_width(one_line, fontname=fname, fontsize=min_size, max_width=max(12.0, rect.width - 2.0))
        tw = fitz.get_text_length(fitted, fontname=fname, fontsize=min_size)
        if align == fitz.TEXT_ALIGN_CENTER:
            x = rect.x0 + max(0.0, (rect.width - tw) / 2.0)
        elif align == fitz.TEXT_ALIGN_RIGHT:
            x = max(rect.x0, rect.x1 - tw)
        else:
            x = rect.x0
        y_base = min(rect.y1 - 1.0, rect.y0 + min_size + 1.5)
        page.insert_text(fitz.Point(x, y_base), fitted, fontname=fname, fontsize=min_size, color=color)


def _append_inside_front_cover_blank(doc: fitz.Document, *, preset_key: str) -> None:
    """Append an intentional blank inside-front-cover page (physical page 2 / verso) so Music Page 1
    always opens on physical page 3 (right-hand recto), preserving MusicXML odd/even margins & page turns."""
    pw, ph = _page_size_pt(preset_key)
    page = doc.new_page(width=pw, height=ph)
    _draw_fitted_box(
        page,
        fitz.Rect(48.0, ph - 52.0, pw - 48.0, ph - 32.0),
        "Inside Front Cover (left blank so Music Page 1 opens on right-hand recto page)",
        fontsize=7.5,
        color=(0.68, 0.66, 0.63),
        align=fitz.TEXT_ALIGN_CENTER,
    )


def _append_urtext_cover_page(
    doc: fitz.Document,
    *,
    preset_key: str,
    work_title: str,
    composer: str,
    orchestra_name: str,
    archive_code: str,
    stand: dict,
    movements_meta: list[dict],
) -> None:
    """Append an authentic Berlin-Philharmonic Urtext concert part-book cover page."""
    pw, ph = _page_size_pt(preset_key)
    page = doc.new_page(width=pw, height=ph)
    margin = 48.0

    # Subtle Urtext ivory border frame
    page.draw_rect(fitz.Rect(24, 24, pw - 24, ph - 24), color=(0.76, 0.72, 0.65), width=1.1)
    page.draw_rect(fitz.Rect(28, 28, pw - 28, ph - 28), color=(0.86, 0.83, 0.77), width=0.5)

    # Archive code on dedicated top-right strip above top_hdr so it never collides on A4
    if archive_code:
        _draw_fitted_box(
            page,
            fitz.Rect(margin, 29, pw - margin, 43),
            f"CAT: {archive_code}",
            fontsize=8.5,
            color=(0.62, 0.16, 0.23),
            align=fitz.TEXT_ALIGN_RIGHT,
        )

    # Top orchestra & archive header
    top_hdr = f"{orchestra_name or 'SYMPHONY ORCHESTRA LIBRARY'}   ·   {CONCERT_PAPER_PRESETS[preset_key]['label_en']}"
    _draw_fitted_box(
        page,
        fitz.Rect(margin, 46, pw - margin, 68),
        top_hdr,
        fontsize=9.5,
        color=(0.42, 0.39, 0.36),
        align=fitz.TEXT_ALIGN_CENTER,
    )

    # Composer & Work Title
    y = ph * 0.17
    if composer:
        _draw_fitted_box(
            page,
            fitz.Rect(margin, y, pw - margin, y + 28),
            composer.upper(),
            fontsize=13.0,
            color=(0.35, 0.33, 0.31),
            align=fitz.TEXT_ALIGN_CENTER,
        )
        y += 32

    _draw_fitted_box(
        page,
        fitz.Rect(margin, y, pw - margin, y + 66),
        work_title,
        fontsize=24.0,
        color=(0.11, 0.10, 0.09),
        align=fitz.TEXT_ALIGN_CENTER,
    )
    y += 80

    # Vermilion rule + Bold Stand / Part Name Box
    page.draw_line(fitz.Point(pw * 0.25, y), fitz.Point(pw * 0.75, y), color=(0.62, 0.16, 0.23), width=1.6)
    y += 22
    box_h = 68.0
    page.draw_rect(
        fitz.Rect(margin + 24, y, pw - margin - 24, y + box_h),
        color=(0.62, 0.16, 0.23),
        fill=(0.98, 0.96, 0.94),
        width=1.4,
    )
    _draw_fitted_box(
        page,
        fitz.Rect(margin + 32, y + 10, pw - margin - 32, y + 42),
        stand["display_name"],
        fontsize=20.0,
        color=(0.55, 0.13, 0.19),
        align=fitz.TEXT_ALIGN_CENTER,
    )
    copies = int(stand.get("copies_required") or 1)
    copy_txt = f"Part #{stand['stand_number']:02d}  ·  Print {copies} {'Copies (Desks 1-' + str(copies) + ')' if copies > 1 else 'Copy'}"
    _draw_fitted_box(
        page,
        fitz.Rect(margin + 32, y + 44, pw - margin - 32, y + 62),
        copy_txt,
        fontsize=10.0,
        color=(0.35, 0.33, 0.31),
        align=fitz.TEXT_ALIGN_CENTER,
    )

    # Movement Index & TACET Schedule Table
    y += box_h + 34
    _draw_fitted_box(
        page,
        fitz.Rect(margin, y, pw - margin, y + 20),
        "MOVEMENT SCHEDULE  /  乐章演奏与休止一览",
        fontsize=10.5,
        color=(0.18, 0.16, 0.15),
    )
    y += 22
    page.draw_line(fitz.Point(margin, y), fitz.Point(pw - margin, y), color=(0.75, 0.72, 0.67), width=0.8)
    y += 8

    mv_by_idx = {m["index"]: m for m in movements_meta}
    for entry in stand["movements"]:
        if y > ph - 115:
            break
        m_meta = mv_by_idx.get(entry["movement_index"], {})
        is_tacet = bool(entry.get("tacet"))
        status_str = "TACET" if is_tacet else f"{entry['bars']} bars  ({m_meta.get('meter', '—')})"
        row_col = (0.62, 0.16, 0.23) if is_tacet else (0.14, 0.13, 0.12)
        f_lbl = _pdf_font(entry["movement_label"])
        lbl = _fit_text_to_width(entry["movement_label"], fontname=f_lbl, fontsize=10.5, max_width=pw - 2 * margin - 145)
        page.insert_text(fitz.Point(margin + 4, y + 12), lbl, fontname=f_lbl, fontsize=10.5, color=row_col)
        _draw_fitted_box(
            page,
            fitz.Rect(pw - margin - 145, y, pw - margin - 4, y + 18),
            status_str,
            fontsize=10.0,
            color=row_col,
            align=fitz.TEXT_ALIGN_RIGHT,
        )
        y += 21

    # Footer library check-out box
    foot_y = ph - 78
    page.draw_line(fitz.Point(margin, foot_y), fitz.Point(pw - margin, foot_y), color=(0.82, 0.79, 0.74), width=0.6)
    _draw_fitted_box(
        page,
        fitz.Rect(margin, foot_y + 8, pw - margin, foot_y + 42),
        f"Prepared by Graceful Melody (丝竹雅韵) Orchestral Library Suite  ·  "
        f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d')}  ·  Return to Orchestra Library after concert.",
        fontsize=8.5,
        color=(0.48, 0.45, 0.42),
        align=fitz.TEXT_ALIGN_CENTER,
    )


def _append_tacet_or_engraving_fallback_page(
    doc: fitz.Document,
    *,
    preset_key: str,
    part_name: str,
    movement_label: str,
    bars: int,
    meter: str,
    tempo: str,
    is_tacet: bool,
) -> None:
    pw, ph = _page_size_pt(preset_key)
    page = doc.new_page(width=pw, height=ph)
    margin = 48.0
    _draw_fitted_box(
        page,
        fitz.Rect(margin, 56, pw - margin, 86),
        movement_label,
        fontsize=16.0,
        color=(0.12, 0.11, 0.10),
        align=fitz.TEXT_ALIGN_CENTER,
    )
    if is_tacet:
        page.draw_rect(
            fitz.Rect(pw * 0.22, ph * 0.42, pw * 0.78, ph * 0.56),
            color=(0.62, 0.16, 0.23),
            fill=(0.98, 0.96, 0.94),
            width=1.4,
        )
        _draw_fitted_box(
            page,
            fitz.Rect(pw * 0.24, ph * 0.45, pw * 0.76, ph * 0.53),
            f"TACET\n({part_name} silent — {bars} bars)",
            fontsize=18.0,
            color=(0.55, 0.13, 0.19),
            align=fitz.TEXT_ALIGN_CENTER,
        )
    else:
        _draw_fitted_box(
            page,
            fitz.Rect(margin, ph * 0.42, pw - margin, ph * 0.56),
            f"{part_name}\n{bars} bars  ·  Meter {meter}  ·  Tempo {tempo}\n"
            "(Prepared MusicXML included in ZIP; enable MuseScore PDF engraving for vector staves)",
            fontsize=12.0,
            color=(0.25, 0.24, 0.23),
            align=fitz.TEXT_ALIGN_CENTER,
        )


def _append_recto_alignment_blank(doc: fitz.Document, *, preset_key: str, next_movement_label: str) -> None:
    """Insert a subtle verso spacer page so the next playing movement opens on a right-hand recto page,
    preserving odd/even binding margins and recto V.S. page-turn alignment across movements."""
    pw, ph = _page_size_pt(preset_key)
    page = doc.new_page(width=pw, height=ph)
    _draw_fitted_box(
        page,
        fitz.Rect(48.0, ph - 52.0, pw - 48.0, ph - 32.0),
        f"Page intentionally left blank so {next_movement_label} begins on right-hand (recto) page",
        fontsize=7.5,
        color=(0.68, 0.66, 0.63),
        align=fitz.TEXT_ALIGN_CENTER,
    )


def _stamp_mirror_headers_and_page_numbers(
    doc: fitz.Document,
    *,
    work_title: str,
    part_name: str,
    music_start_index: int = 2,
    page_part_labels: dict[int, str] | None = None,
) -> None:
    """Stamp orchestral mirror-margin running headers & outer-corner page numbers on music pages.

    With Cover at index 0 (physical p.1) and Blank Inside Front Cover at index 1 (physical p.2),
    Music Page 1 sits at index 2 (physical p.3 = right-hand recto -> outer right corner),
    Music Page 2 sits at index 3 (physical p.4 = left-hand verso -> outer left corner), etc.
    Per-page `page_part_labels` preserves crook changes across movements (e.g. 'F Horn 1' on Mvt II).
    """
    for pno in range(music_start_index, len(doc)):
        page = doc[pno]
        pw = page.rect.width
        page_num_disp = pno - music_start_index + 1
        is_recto = ((pno + 1) % 2) == 1
        align_num = fitz.TEXT_ALIGN_RIGHT if is_recto else fitz.TEXT_ALIGN_LEFT
        num_rect = fitz.Rect(pw - 84, 16, pw - 28, 32) if is_recto else fitz.Rect(28, 16, 84, 32)
        active_part_lbl = (page_part_labels or {}).get(pno) or part_name
        header_txt = f"{work_title} - {active_part_lbl}"
        _draw_fitted_box(
            page,
            fitz.Rect(88, 16, pw - 88, 32),
            header_txt,
            fontsize=8.5,
            color=(0.45, 0.43, 0.40),
            align=fitz.TEXT_ALIGN_CENTER,
        )
        _draw_fitted_box(
            page,
            num_rect,
            str(page_num_disp),
            fontsize=9.5,
            color=(0.20, 0.19, 0.18),
            align=align_num,
        )


def _build_print_order_sheet_pdf(
    plan: dict,
    *,
    preset_key: str,
    orchestra_name: str,
    archive_code: str,
    impose_booklets: bool,
    stand_page_counts: dict[int, int],
    stand_booklet_meta: dict[int, dict] | None = None,
) -> bytes:
    """Generate an overflow-proof A4 Librarian Print-Shop Copy Order Sheet PDF."""
    doc = fitz.open()
    try:
        pw, ph = 595.0, 842.0  # A4 portrait
        margin = 40.0
        bm_map = stand_booklet_meta or {}

        def _new_page(page_idx: int) -> tuple[fitz.Page, float]:
            pg = doc.new_page(width=pw, height=ph)
            pg.draw_rect(fitz.Rect(margin, 32, pw - margin, 98), fill=(0.98, 0.96, 0.94), color=(0.62, 0.16, 0.23), width=1.0)
            _draw_fitted_box(
                pg,
                fitz.Rect(margin + 10, 38, pw - margin - 10, 62),
                f"ORCHESTRA LIBRARY PRINT ORDER  ·  {plan['work_title']}",
                fontsize=13.5,
                color=(0.55, 0.13, 0.19),
            )
            sub = (
                f"{orchestra_name or 'Symphony Orchestra'}  |  Paper: {CONCERT_PAPER_PRESETS[preset_key]['label_en']}  |  "
                f"Roster: {plan['roster_label_en']}  |  Booklets: {'2-up Duplex' if impose_booklets else 'Single-page'}"
            )
            if archive_code:
                sub += f"  |  Cat: {archive_code}"
            _draw_fitted_box(
                pg,
                fitz.Rect(margin + 10, 62, pw - margin - 10, 94),
                sub,
                fontsize=8.0,
                min_size=6.0,
                color=(0.35, 0.33, 0.31),
            )
            y0 = 108.0
            if page_idx == 1:
                mv_line = f"Movements ({plan['movement_count']}): " + "  |  ".join(
                    f"{m['label']} ({m['bars']}m)" for m in plan["movements"]
                )
                est_lines = max(1, min(5, int((len(mv_line) + 74) // 75)))
                mv_h = max(24.0, est_lines * 13.0 + 6.0)
                _draw_fitted_box(
                    pg,
                    fitz.Rect(margin, y0, pw - margin, y0 + mv_h),
                    mv_line,
                    fontsize=8.3,
                    min_size=6.5,
                    color=(0.25, 0.24, 0.22),
                )
                y0 += mv_h + 6.0
            # Table header
            pg.draw_rect(fitz.Rect(margin, y0, pw - margin, y0 + 20), fill=(0.93, 0.91, 0.87))
            f_hdr = _pdf_font("Stand")
            cols = [
                (margin + 4, "#"),
                (margin + 28, "Stand / Part"),
                (margin + 205, "Family"),
                (margin + 275, "Copies"),
                (margin + 320, "Pg / Sht" if impose_booklets else "Pages"),
                (margin + 382, "TACET Movements"),
            ]
            for cx, ctxt in cols:
                pg.insert_text(fitz.Point(cx, y0 + 14), ctxt, fontname=f_hdr, fontsize=8.8, color=(0.15, 0.14, 0.13))
            return pg, y0 + 24.0

        pg_no = 1
        page, y = _new_page(pg_no)
        total_impressions = 0
        total_duplex_sheets = 0
        f_lat = _pdf_font("Stand")
        tacet_max_w = max(40.0, (pw - margin) - (margin + 382) - 4.0)
        for st in plan["stands"]:
            if y > ph - 72:
                pg_no += 1
                page, y = _new_page(pg_no)
            sno = int(st["stand_number"])
            copies = int(st["copies_required"])
            pages = int(stand_page_counts.get(sno, 1))
            bm = bm_map.get(sno) or {}
            if impose_booklets and bm:
                sheets = int(bm.get("duplex_sheets") or max(1, (pages + 3) // 4))
                spreads = int(bm.get("spread_pages") or sheets * 2)
                total_duplex_sheets += copies * sheets
                total_impressions += copies * spreads
                pg_cell = f"{pages}p/{sheets}sh"
            else:
                total_impressions += copies * pages
                pg_cell = str(pages)
            tacet_s = _format_compact_tacet_ranges(st["tacet_movements"])
            page.insert_text(fitz.Point(margin + 4, y + 12), f"{sno:02d}", fontname=f_lat, fontsize=8.8, color=(0.3, 0.28, 0.26))
            f_nm = _pdf_font(st["display_name"])
            page.insert_text(
                fitz.Point(margin + 28, y + 12),
                _fit_text_to_width(st["display_name"], fontname=f_nm, fontsize=8.8, max_width=170),
                fontname=f_nm,
                fontsize=8.8,
                color=(0.12, 0.11, 0.10),
            )
            page.insert_text(fitz.Point(margin + 205, y + 12), str(st["family"])[:11], fontname=f_lat, fontsize=8.4, color=(0.35, 0.33, 0.31))
            page.insert_text(fitz.Point(margin + 283, y + 12), str(copies), fontname=f_lat, fontsize=9.0, color=(0.55, 0.13, 0.19))
            page.insert_text(fitz.Point(margin + 320, y + 12), pg_cell, fontname=f_lat, fontsize=8.5, color=(0.20, 0.19, 0.18))
            page.insert_text(
                fitz.Point(margin + 382, y + 12),
                _fit_text_to_width(tacet_s, fontname=f_lat, fontsize=8.5, max_width=tacet_max_w),
                fontname=f_lat,
                fontsize=8.5,
                color=(0.45, 0.25, 0.25),
            )
            page.draw_line(fitz.Point(margin, y + 17), fitz.Point(pw - margin, y + 17), color=(0.90, 0.88, 0.84), width=0.5)
            y += 19.0

        # Summary footer
        if y > ph - 55:
            pg_no += 1
            page, y = _new_page(pg_no)
        y += 10.0
        if impose_booklets:
            foot_txt = (
                f"TOTAL STANDS: {plan['stand_count']}   ·   COPIES: {plan['total_copy_count']}   ·   "
                f"DUPLEX SHEETS: {total_duplex_sheets}   ·   PRINT SIDES (2-UP SPREADS × COPIES): {total_impressions}"
            )
        else:
            foot_txt = (
                f"TOTAL STANDS: {plan['stand_count']}   ·   TOTAL PART-BOOK COPIES: {plan['total_copy_count']}   ·   "
                f"TOTAL IMPRESSIONS (PAGES × COPIES): {total_impressions}"
            )
        _draw_fitted_box(
            page,
            fitz.Rect(margin, y, pw - margin, y + 24),
            foot_txt,
            fontsize=9.4,
            color=(0.12, 0.11, 0.10),
        )
        return doc.tobytes(deflate=True)
    finally:
        doc.close()


def _default_musescore_pdf_hook(xml_bytes: bytes, label: str) -> bytes | None:
    """Invoke native MuseScore / GracefulMelody headless engraving when available; returns None if unavailable."""
    from symscore.musescore import convert_with_musescore, find_musescore

    if find_musescore() is None:
        return None
    with tempfile.TemporaryDirectory(prefix="gm_pb_pdf_") as td:
        td_p = Path(td)
        in_p = td_p / "part.musicxml"
        out_p = td_p / "part.pdf"
        in_p.write_bytes(xml_bytes)
        try:
            convert_with_musescore(in_p, out_p, timeout_seconds=90)
            if out_p.is_file() and out_p.stat().st_size > 100:
                return out_p.read_bytes()
        except Exception:
            return None
    return None


def build_multimovement_partbooks_zip(
    movements: list[tuple[str, bytes]],
    *,
    preset: str = "b4",
    roster_preset: str = "classical_12_10_8_8_6",
    work_title: str = "",
    composer: str = "",
    orchestra_name: str = "",
    archive_code: str = "",
    add_cue_notes: bool = False,
    impose_booklets: bool = True,
    engrave_pdf: bool = False,
    render_pdf_hook: PdfRenderHook | None = None,
    part_filter_seat_keys: list[str] | None = None,
    continuous_rehearsals: bool = False,
) -> tuple[bytes, dict]:
    """Build a complete multi-movement Berlin Philharmonic Part-Book Publishing ZIP.

    Returns `(zip_bytes, summary_report)`.
    """
    from symscore.orchestra_v092 import _sync_structural_marks_tree

    preset_key = (preset or "b4").strip().lower()
    if preset_key not in CONCERT_PAPER_PRESETS:
        raise ValueError(f"Unsupported paper preset {preset!r}; expected one of {sorted(CONCERT_PAPER_PRESETS)}")

    plan = align_multimovement_parts(movements, roster_preset=roster_preset)
    eff_title = (work_title or "").strip() or plan["work_title"]
    eff_composer = (composer or "").strip() or plan["composer"]
    plan["work_title"] = eff_title
    plan["composer"] = eff_composer

    # Parse & prepare each movement full score ONCE (syncing master rehearsals/tempos/fermatas,
    # logging any cue/multirest warnings explicitly instead of silent pass, and detecting attacca!)
    mv_roots: dict[int, etree._Element] = {}
    mv_attacca: dict[int, bool] = {}
    prep_warnings: list[dict] = []
    unresolved_omr_uncertain_count = 0
    reh_seq_idx = 0
    _reh_letters = [chr(c) for c in range(ord("A"), ord("Z") + 1) if chr(c) != "I"]

    def _next_cont_reh(idx: int) -> str:
        n = len(_reh_letters)
        q, r = divmod(idx, n)
        return _reh_letters[r] if q == 0 else (_reh_letters[r] * (q + 1))

    for mv_idx, (fname, raw_bytes) in enumerate(movements, start=1):
        xml_bytes = _unpack_score_bytes(raw_bytes)
        # B17: Count unresolved OMR uncertain markers on the raw movement BEFORE cross-part sync!
        unresolved_omr_uncertain_count += _count_omr_uncertain_markers(parse_musicxml(xml_bytes))
        prep_xml = xml_bytes
        if add_cue_notes:
            try:
                prep_xml, _ = generate_cue_notes(prep_xml, min_rest_bars=8, cue_bars=2)
            except Exception as exc:
                prep_warnings.append({"movement_index": mv_idx, "file": fname, "step": "generate_cue_notes", "reason": str(exc)})
        # B14/B26: Renumber continuous rehearsals and sync master structural marks BEFORE multirest consolidation
        # so synced tempos/rehearsals/attacca always break multi-measure rest spans!
        mv_root = parse_musicxml(prep_xml)
        if continuous_rehearsals:
            # B14a: Renumber master rehearsals AND synchronously remap matching rehearsals on all parts by
            # exact `(bar_idx, onset_q, occ_idx, old_lbl)` so duplicate labels in one bar (X@0, X@2) stay unambiguous!
            from fractions import Fraction
            from symscore.orchestra_v092 import (
                _measure_open_and_exit_div,
                _parse_div_fraction,
                _parse_signed_fraction,
                _quantize_onset_for_div,
            )

            def _scan_part_rehearsal_nodes(p_el: etree._Element) -> tuple[list[tuple[int, Fraction, int, str, etree._Element]], list[Fraction]]:
                cur_d = Fraction(1)
                raw_found: list[tuple[int, Fraction, int, str, etree._Element]] = []
                bar_open_divs: list[Fraction] = []
                seq = 0
                for b_i, m_el in enumerate(p_el.findall("./measure")):
                    open_d, exit_d = _measure_open_and_exit_div(m_el, cur_d)
                    bar_open_divs.append(open_d)
                    cur_t = Fraction(0)
                    for ch in m_el:
                        if not isinstance(ch.tag, str):
                            continue
                        if ch.tag == "attributes":
                            dv = _parse_div_fraction(ch.findtext("divisions"))
                            if dv is not None:
                                cur_d = dv
                        elif ch.tag == "backup":
                            df = _parse_div_fraction(ch.findtext("duration"))
                            if df is not None:
                                cur_t = max(Fraction(0), cur_t - df / cur_d)
                        elif ch.tag == "forward":
                            df = _parse_div_fraction(ch.findtext("duration"))
                            if df is not None:
                                cur_t += df / cur_d
                        elif ch.tag == "note":
                            if ch.find("grace") is None and ch.find("chord") is None:
                                df = _parse_div_fraction(ch.findtext("duration"))
                                if df is not None:
                                    cur_t += df / cur_d
                        elif ch.tag == "direction":
                            off_f = _parse_signed_fraction(ch.findtext("./offset"))
                            oq = max(Fraction(0), cur_t + off_f / cur_d) if off_f is not None else cur_t
                            for reh in ch.findall("./direction-type/rehearsal"):
                                lbl = (reh.text or "").strip()
                                if lbl:
                                    raw_found.append((b_i, oq, seq, lbl, reh))
                                    seq += 1
                    cur_d = exit_d
                # B14a: Sort stably by (bar_idx, musical_onset_q, xml_seq) so <backup> Voice-2 onset-0 labels precede Voice-1 onset-2!
                raw_found.sort(key=lambda item: (item[0], item[1], item[2]))
                found: list[tuple[int, Fraction, int, str, etree._Element]] = []
                occ_map: dict[tuple[int, Fraction, str], int] = {}
                for b_i, oq, _seq, lbl, reh in raw_found:
                    occ = occ_map.get((b_i, oq, lbl), 0)
                    occ_map[(b_i, oq, lbl)] = occ + 1
                    found.append((b_i, oq, occ, lbl, reh))
                return found, bar_open_divs

            mv_parts = mv_root.findall("./part")
            if mv_parts:
                master_rehs, _ = _scan_part_rehearsal_nodes(mv_parts[0])
                bar_reh_remap: dict[tuple[int, Fraction, int, str], str] = {}
                master_reh_list: list[tuple[int, Fraction, str, str]] = []
                for b_i, oq, occ, old_lbl, reh in master_rehs:
                    new_lbl = _next_cont_reh(reh_seq_idx)
                    reh_seq_idx += 1
                    bar_reh_remap[(b_i, oq, occ, old_lbl)] = new_lbl
                    master_reh_list.append((b_i, oq, old_lbl, new_lbl))
                    reh.text = new_lbl
                if bar_reh_remap:
                    for op in mv_parts[1:]:
                        op_rehs, op_open_divs = _scan_part_rehearsal_nodes(op)
                        # B14a-FRAC: Build target-precision quantized remap so e.g. 1/3 beat (div=3) synced to div=1 still remaps X -> A!
                        q_remap: dict[tuple[int, Fraction, int, str], str] = {}
                        q_occ: dict[tuple[int, Fraction, str], int] = {}
                        for mb_i, moq, m_old, m_new in master_reh_list:
                            od = op_open_divs[mb_i] if mb_i < len(op_open_divs) else Fraction(1)
                            qoq = _quantize_onset_for_div(moq, od)
                            qo = q_occ.get((mb_i, qoq, m_old), 0)
                            q_occ[(mb_i, qoq, m_old)] = qo + 1
                            q_remap[(mb_i, qoq, qo, m_old)] = m_new
                        op_q_occ: dict[tuple[int, Fraction, str], int] = {}
                        for b_i, oq, occ, old_lbl, reh in op_rehs:
                            od = op_open_divs[b_i] if b_i < len(op_open_divs) else Fraction(1)
                            qoq = _quantize_onset_for_div(oq, od)
                            qo = op_q_occ.get((b_i, qoq, old_lbl), 0)
                            op_q_occ[(b_i, qoq, old_lbl)] = qo + 1
                            key = (b_i, oq, occ, old_lbl)
                            if key in bar_reh_remap:
                                reh.text = bar_reh_remap[key]
                            elif (b_i, qoq, qo, old_lbl) in q_remap:
                                reh.text = q_remap[(b_i, qoq, qo, old_lbl)]
        if len(mv_root.findall("./part")) >= 2:
            _sync_structural_marks_tree(mv_root, preserve_part_only_rehearsals=True)
        synced_xml = serialize_musicxml(mv_root)
        try:
            opt_xml, _ = optimize_multirest_layout(synced_xml, min_rest_bars=2, max_chunk_bars=16, mark_tacet=True)
            mv_root = parse_musicxml(opt_xml)
        except Exception as exc:
            prep_warnings.append({"movement_index": mv_idx, "file": fname, "step": "optimize_multirest_layout", "reason": str(exc)})
        mv_attacca[mv_idx] = _movement_ends_with_attacca(mv_root)
        mv_roots[mv_idx] = mv_root

    pdf_hook = render_pdf_hook if render_pdf_hook is not None else (_default_musescore_pdf_hook if engrave_pdf else None)
    selected_stands = plan["stands"]
    if part_filter_seat_keys:
        keep = set(part_filter_seat_keys)
        available = {s["seat_key"] for s in selected_stands}
        missing = sorted(keep - available)
        if missing:
            raise ValueError(f"part_filter_seat_keys contained unmatched seat(s): {', '.join(missing)}")
        selected_stands = [s for s in selected_stands if s["seat_key"] in keep]
        if not selected_stands:
            raise ValueError("part_filter_seat_keys matched zero orchestral stands")

    mv_by_idx = {m["index"]: m for m in plan["movements"]}
    zip_buf = io.BytesIO()
    manifest_files: list[dict] = []
    stand_page_counts: dict[int, int] = {}
    stand_booklet_meta: dict[int, dict] = {}
    engraving_failures: list[dict] = []
    engraved_movement_pdfs = 0
    booklet_count = 0

    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        def _write_entry(arc_name: str, data: bytes) -> None:
            zf.writestr(arc_name, data)
            manifest_files.append(
                {
                    "path": arc_name,
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )

        for st in selected_stands:
            sno = int(st["stand_number"])
            slug = _safe_filename_slug(st["display_name"], f"part_{sno:02d}")
            part_doc = fitz.open()
            page_part_labels: dict[int, str] = {}
            try:
                _append_urtext_cover_page(
                    part_doc,
                    preset_key=preset_key,
                    work_title=eff_title,
                    composer=eff_composer,
                    orchestra_name=orchestra_name,
                    archive_code=archive_code,
                    stand=st,
                    movements_meta=plan["movements"],
                )
                # Blank inside-front-cover (physical page 2 / verso) so Music Page 1 starts on
                # physical page 3 (recto / right-hand page), keeping all odd/even margins & page turns true!
                _append_inside_front_cover_blank(part_doc, preset_key=preset_key)

                prev_mv_idx = 0
                for mv_ent in st["movements"]:
                    m_idx = int(mv_ent["movement_index"])
                    m_meta = mv_by_idx[m_idx]
                    mv_part_name = (mv_ent.get("part_name") or "").strip() or st["display_name"]
                    prev_is_attacca = bool(prev_mv_idx > 0 and mv_attacca.get(prev_mv_idx, False))
                    prev_mv_idx = m_idx
                    if mv_ent["tacet"] or not mv_ent["part_id"]:
                        p_start = len(part_doc)
                        _append_tacet_or_engraving_fallback_page(
                            part_doc,
                            preset_key=preset_key,
                            part_name=mv_part_name,
                            movement_label=mv_ent["movement_label"],
                            bars=int(mv_ent["bars"]),
                            meter=m_meta["meter"],
                            tempo=m_meta["tempo"],
                            is_tacet=True,
                        )
                        page_part_labels[p_start] = mv_part_name
                        continue

                    # Ensure every playing movement begins on a right-hand (recto) physical odd page
                    # EXCEPT after an `attacca` movement transition (no blank page mid-attacca! — v1.0.0-beta7).
                    if len(part_doc) % 2 == 1 and not prev_is_attacca:
                        blank_idx = len(part_doc)
                        _append_recto_alignment_blank(
                            part_doc,
                            preset_key=preset_key,
                            next_movement_label=mv_ent["movement_label"],
                        )
                        page_part_labels[blank_idx] = st["display_name"]

                    part_xml = _slice_single_part_xml(mv_roots[m_idx], mv_ent["part_id"])
                    # B15: Pass true 1-based physical starting page number into layout & turn optimizer so
                    # attacca movements beginning on an even (verso) page get accurate inner/outer margins & V.S. placement!
                    phys_start_page = len(part_doc) + 1
                    part_xml, _ = optimize_page_turns(
                        part_xml,
                        preset=preset_key,
                        insert_vs_warnings=True,
                        consolidate_multirests=False,
                        start_page_number=phys_start_page,
                    )
                    # Official MusicXML 4.0 XSD gate before shipping any part into the published ZIP!
                    _validate_part_musicxml40_strict(part_xml, f"{mv_part_name} ({mv_ent['movement_label']})")
                    _write_entry(f"musicxml/{sno:02d}_{slug}_mvt{m_idx:02d}.musicxml", part_xml)

                    engraved_ok = False
                    engrave_err = ""
                    p_start = len(part_doc)
                    if pdf_hook is not None:
                        try:
                            engraved_bytes = pdf_hook(part_xml, f"{mv_part_name} - {mv_ent['movement_label']}")
                        except Exception as exc:
                            engraved_bytes = None
                            engrave_err = str(exc)
                        if engraved_bytes and engraved_bytes.startswith(b"%PDF-"):
                            src_pdf = None
                            try:
                                src_pdf = fitz.open(stream=engraved_bytes, filetype="pdf")
                                if len(src_pdf) > 0:
                                    part_doc.insert_pdf(src_pdf)
                                    engraved_movement_pdfs += 1
                                    engraved_ok = True
                                else:
                                    engrave_err = "Engraved PDF contained 0 pages"
                            except Exception as exc:
                                engraved_ok = False
                                engrave_err = f"Invalid PDF output: {exc}"
                            finally:
                                if src_pdf is not None:
                                    src_pdf.close()
                        elif not engrave_err:
                            engrave_err = "Engraving engine unavailable or returned non-PDF output"

                        if not engraved_ok:
                            engraving_failures.append(
                                {
                                    "stand_number": sno,
                                    "display_name": mv_part_name,
                                    "movement_index": m_idx,
                                    "movement_label": mv_ent["movement_label"],
                                    "reason": engrave_err,
                                }
                            )
                            if engrave_pdf:
                                raise ValueError(
                                    f"Vector PDF engraving failed for {mv_part_name} ({mv_ent['movement_label']}): {engrave_err}"
                                )

                    if not engraved_ok:
                        _append_tacet_or_engraving_fallback_page(
                            part_doc,
                            preset_key=preset_key,
                            part_name=mv_part_name,
                            movement_label=mv_ent["movement_label"],
                            bars=int(mv_ent["bars"]),
                            meter=m_meta["meter"],
                            tempo=m_meta["tempo"],
                            is_tacet=False,
                        )
                    for pidx in range(p_start, len(part_doc)):
                        page_part_labels[pidx] = mv_part_name

                _stamp_mirror_headers_and_page_numbers(
                    part_doc,
                    work_title=eff_title,
                    part_name=st["display_name"],
                    music_start_index=2,
                    page_part_labels=page_part_labels,
                )
                stand_page_counts[sno] = len(part_doc)
                part_pdf_bytes = part_doc.tobytes(deflate=True)
            finally:
                part_doc.close()
            _write_entry(f"parts/{sno:02d}_{slug}.pdf", part_pdf_bytes)

            if impose_booklets:
                booklet_bytes, bmeta = impose_duplex_booklet_pdf(part_pdf_bytes, preset=preset_key, add_fold_marks=True)
                stand_booklet_meta[sno] = bmeta
                _write_entry(f"booklets/{sno:02d}_{slug}_booklet.pdf", booklet_bytes)
                booklet_count += 1

        order_pdf = _build_print_order_sheet_pdf(
            {**plan, "stands": selected_stands, "stand_count": len(selected_stands),
             "total_copy_count": sum(int(s["copies_required"]) for s in selected_stands)},
            preset_key=preset_key,
            orchestra_name=orchestra_name,
            archive_code=archive_code,
            impose_booklets=impose_booklets,
            stand_page_counts=stand_page_counts,
            stand_booklet_meta=stand_booklet_meta,
        )
        _write_entry("00_Librarian_Print_Order_Sheet.pdf", order_pdf)

        total_duplex_sheets = sum(
            int(s["copies_required"]) * int((stand_booklet_meta.get(int(s["stand_number"])) or {}).get("duplex_sheets", 0))
            for s in selected_stands
        ) if impose_booklets else 0
        expected_engraved_movements = sum(
            1 for s in selected_stands for mv in s["movements"] if not mv["tacet"] and mv["part_id"]
        )

        warn_suffix_zh = ""
        warn_suffix_en = ""
        if prep_warnings:
            warn_suffix_zh += f" 注意：存在 {len(prep_warnings)} 项预处理警告。"
            warn_suffix_en += f" Warnings: {len(prep_warnings)} prep issue(s)."
        if unresolved_omr_uncertain_count > 0:
            warn_suffix_zh += f" 含 {unresolved_omr_uncertain_count} 处未复核 OMR 存疑标记。"
            warn_suffix_en += f" Unresolved OMR uncertain markers: {unresolved_omr_uncertain_count}."

        report = {
            "work_title": eff_title,
            "composer": eff_composer,
            "paper_preset": preset_key,
            "roster_preset": plan["roster_preset"],
            "movement_count": plan["movement_count"],
            "movements": plan["movements"],
            "stands_published": len(selected_stands),
            "total_copy_count": sum(int(s["copies_required"]) for s in selected_stands),
            "booklets_generated": booklet_count,
            "total_duplex_sheets": total_duplex_sheets,
            "engraved_movement_pdfs": engraved_movement_pdfs,
            "expected_engraved_movements": expected_engraved_movements,
            "engraving_failures": engraving_failures,
            "prep_warnings": prep_warnings,
            "attacca_movements": [idx for idx, flag in sorted(mv_attacca.items()) if flag],
            "continuous_rehearsals": bool(continuous_rehearsals),
            "unresolved_omr_uncertain_count": unresolved_omr_uncertain_count,
            "complete_engraving": (len(engraving_failures) == 0 and engraved_movement_pdfs == expected_engraved_movements),
            "stand_page_counts": stand_page_counts,
            "stand_booklet_sheets": {
                sno: int(bm.get("duplex_sheets", 0)) for sno, bm in stand_booklet_meta.items()
            },
            "files": manifest_files,
            "summary_zh": (
                f"多乐章成套分谱出版完成：《{eff_title}》共 {plan['movement_count']} 乐章、"
                f"{len(selected_stands)} 声部（需印 {sum(int(s['copies_required']) for s in selected_stands)} 册，"
                f"含 {booklet_count} 份骑马钉双面册与谱务印单）。{warn_suffix_zh}"
            ),
            "summary_en": (
                f"Published multi-movement part-books for '{eff_title}': {plan['movement_count']} movements, "
                f"{len(selected_stands)} stands ({sum(int(s['copies_required']) for s in selected_stands)} print copies, "
                f"{booklet_count} duplex booklets + print order sheet).{warn_suffix_en}"
            ),
        }
        zf.writestr("partbook_manifest.json", json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8"))

    return zip_buf.getvalue(), report
