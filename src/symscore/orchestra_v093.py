"""v0.9.3 Berlin-Philharmonic Score Architecture, Conductor Piano Reduction & Instrumentation Sheet.

Implements three flagship conductor & orchestral librarian tools (MusicXML 4.0 XSD-compliant):
  1. `standardize_orchestral_score_order`:
     Reorders `<part-list>` and `<part>` elements into standard Berlin/Bärenreiter orchestral
     score order (Woodwinds -> Brass -> Timpani -> Percussion -> Harp/Keyboard -> Soloists/Voices
     -> Strings, supporting both English and Chinese instrument names), migrates master structural
     marks when the top part changes, and builds clean XSD-valid `<part-group>` section brackets.
  2. `build_conductor_piano_reduction`:
     Synthesizes a playable Concert-Pitch 2-staff Piano Reduction (Grand Staff Treble + Bass,
     `<staves>2</staves>`) from any multi-part orchestral score, accurately applying each part's
     `<transpose>` (chromatic + diatonic + octave-change) & mid-measure attributes, preserving
     pickup/anacrusis bar lengths, mid-piece key modulations, fermatas & rescaled direction offsets,
     using independent RH/LH grids at DIV=24, clamping hand spans to playable tenths, skipping cue
     notes, and annotating section entry cues (`Fl., Ob.`, `Hn.`, `Str.`, `Tutti`).
  3. `analyze_orchestral_instrumentation` & `build_instrumentation_report_pdf`:
     Produces Daniels' standard orchestral instrumentation shorthand (`2.2.2.2 — 4.2.3.1 — Timp. — Str.`),
     concert-score-aware sounding/written range audit with out-of-range warnings (skipping cue notes),
     metronome/repeat/pickup-aware concert duration estimation, and a CJK-capable Urtext Librarian
     Instrumentation Sheet PDF with dynamic reflow & width-measured columns.
"""

from __future__ import annotations

import copy
import re
from fractions import Fraction

import fitz
from lxml import etree

from symscore.ops import _get_part_name, serialize_musicxml
from symscore.orchestra_librarian import _ATTR_ORDER, _insert_ordered
from symscore.orchestra_pro import _read_transpose_tuple
from symscore.orchestra_v092 import (
    DESK_ROSTER_PRESETS,
    _add_fermata_ordered,
    _insert_direction_after_header,
    _note_midi,
    _pdf_font,
)
from symscore.validator import parse_musicxml


def _parse_time_element_beats_fraction(t_el: etree._Element | None) -> Fraction | None:
    """Return total quarter-note beats for a `<time>` element, summing ALL additive `<beats>/<beat-type>` pairs (V04)."""
    if t_el is None or t_el.find("senza-misura") is not None:
        return None
    beats_els = t_el.findall("./beats")
    btype_els = t_el.findall("./beat-type")
    if not beats_els or not btype_els:
        return None
    total = Fraction(0)
    for b_el, bt_el in zip(beats_els, btype_els):
        b_txt = (b_el.text or "").strip()
        bt_txt = (bt_el.text or "").strip()
        if not b_txt or not bt_txt:
            continue
        try:
            parts = [int(tok.strip()) for tok in b_txt.split("+") if tok.strip()]
            bi = sum(parts)
            bti = int(bt_txt)
            if bi > 0 and bti > 0:
                total += Fraction(bi * 4, bti)
        except ValueError:
            continue
    return total if total > 0 else None


def _measure_beats_fraction(measure: etree._Element) -> Fraction | None:
    """Return measure length in quarter-note beats if `<attributes>/<time>` is present, else None."""
    return _parse_time_element_beats_fraction(measure.find("./attributes/time"))


def _xml_safe_text(text: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(text or "")).strip()


# ---------------------------------------------------------------------------
# 1. Orchestral Instrument Classification & Standard Score Order (Bärenreiter/Gould)
# ---------------------------------------------------------------------------

# (pattern_regex, family_code, order_rank, short_cue, daniels_slot, written_min_midi, written_max_midi)
# Ordered from most specific compound names to general names so "Piccolo Trumpet", "Piccolo Clarinet",
# "Baritone Horn", "Bass Clarinet", "Contrabass", "Bass Trombone", "English Horn", "Solo Violin" NEVER misclassify!
_INSTRUMENT_RULES: tuple[tuple[str, str, int, str, str, int, int], ...] = (
    # Soloists (concertos: placed directly above Strings per Bärenreiter standard)
    (r"\bsolo\b|独奏", "solo", 500, "Solo", "solo", 36, 108),
    # Compound Piccolo Strings & Horn exceptions BEFORE generic Piccolo / Horn (V01/GM2_10/GM3_09/GM9_12)
    (r"violino\s*piccolo|piccolo\s*violins?|\bvln\.?\s*picc\.?\b", "strings", 605, "Vln.Picc.", "vln_picc", 58, 108),
    (r"violoncello\s*piccolo|piccolo\s*cellos?|\bvc\.?\s*picc\.?\b", "strings", 628, "Vc.Picc.", "vc_picc", 36, 91),
    (r"piccolo\s*trumpet|高音小号|\bpicc\.?\s*tpt\.?\b", "brass", 212, "Picc.Tpt.", "tpt", 54, 91),
    (r"e\s*(?:b|♭|flat)\s*clarinets?|piccolo\s*clarinets?|小单簧管", "woodwinds", 120, "Eb Cl.", "cl", 52, 91),
    (r"euphoniums?|baritone\s*horns?|次中音号|上低音号", "brass", 228, "Euph.", "tba", 34, 74),
    (r"english\s*horns?|cor\s*anglais|corno\s*inglese|englischhorn|英国管|\be\.?\s*hn\.?\b|\bc\.?\s*a\.?\b", "woodwinds", 115, "E.Hn.", "ob", 58, 91),
    (r"basset\s*horns?|corno\s*di\s*bassetto|巴塞特管", "woodwinds", 125, "Bst.Hn.", "cl", 48, 86),
    # Woodwinds (100-199) — Recorders (Blockflöte / Flûte à bec / Cb. Rec.) MUST precede generic Flutes (GM3_07/GM3_08)!
    (r"(?:contrabass|subbass|great\s*bass|bass|tenor|alto|soprano|sopranino|descant)?\s*recorders?|blockfl[öo]ten?|fl[uû]tes?\s*[àa]\s*bec|\bcb\.?\s*rec\.?\b|竖笛|木笛", "woodwinds", 109, "Rec.", "fl", 41, 96),
    (r"piccolos?|短笛|\bpicc\.?\b", "woodwinds", 100, "Picc.", "fl", 62, 100),
    (r"alto\s*flutes?|bass\s*flutes?|中音长笛|低音长笛", "woodwinds", 108, "A.Fl.", "fl", 55, 91),
    (r"flutes?|flöten?|flûtes?|flaut[oi]|travers[oi]|长笛|\bfls?\.?\b", "woodwinds", 105, "Fl.", "fl", 59, 98),
    (r"oboes?\s+d['’ʼ`]?\s*amore|柔音双簧管", "woodwinds", 113, "Ob.d'a.", "ob", 58, 91),
    (r"oboes?|hautbois|双簧管|\bobs?\.?\b", "woodwinds", 110, "Ob.", "ob", 58, 93),
    (r"bass\s*clarinets?|bassklarinetten?|clarinettes?\s*basses?|低音单簧管|\bb\.?\s*cl\.?\b", "woodwinds", 128, "B.Cl.", "cl", 48, 86),
    (r"clarinets?|klarinetten?|clarinettes?|单簧管|黑管|\bcls?\.?\b", "woodwinds", 122, "Cl.", "cl", 50, 94),
    (r"contrabassoons?|double\s*bassoons?|kontrafagott|低音大管|倍低音巴松|\bcb\.?\s*(?:bsn|bn|fg)\.?\b|\bcbn\.?\b|\bcfg\.?\b", "woodwinds", 135, "Cbn.", "bn", 34, 70),
    (r"reed\s*contrabass(?:es)?|sarrusophones?|\bcb\.?\s*sar\.?\b|萨吕管", "woodwinds", 136, "Sarr.", "bn", 34, 70),
    (r"bassoons?|fagotte?|bassons?|大管|巴松|\bbsns?\.?\b|\bbns?\.?\b|\bfg\.?\b", "woodwinds", 130, "Bn.", "bn", 34, 77),
    (r"saxophones?|萨克斯|\bsax\.?\b", "woodwinds", 142, "Sax.", "sax", 49, 88),
    # Brass (200-299)
    (r"wagner\s*tubas?|瓦格纳大号", "brass", 208, "W.Tba.", "hn", 43, 81),
    (r"french\s*horns?|waldhorn|\bhorns?\b|\bcors?\b|\bcorn[oi]\b|圆号|法国号|\bhns?\.?\b|\bhrns?\.?\b", "brass", 200, "Hn.", "hn", 36, 84),
    (r"bass\s*trumpets?|tromb[ae]\s*bass[ae]|basstrompeten?|低音小号", "brass", 218, "B.Tpt.", "tpt", 46, 82),
    (r"trumpets?|trompeten?|trompettes?|\btromb(?:a|e)\b|clarino|cornets?|小号|\btpts?\.?\b|\btrps?\.?\b", "brass", 215, "Tpt.", "tpt", 52, 86),
    (r"bass\s*trombones?|bassposaunen?|低音长号|\bb\.?\s*tbn\.?\b", "brass", 225, "B.Tbn.", "tbn", 31, 70),
    (r"trombones?|posaunen?|长号|\btbns?\.?\b|\btrbs?\.?\b", "brass", 220, "Tbn.", "tbn", 36, 77),
    (r"\btubas?\b|contrabass\s*(?:tubas?|bugles?)|ophicleides?|serpents?|cimbass[oi]|大号|\bcb\.?\s*(?:tb|tba|oph|bgl|bu)\.?\b|\btba\.?\b", "brass", 230, "Tba.", "tba", 26, 65),
    (r"(?:soprano\s*)?bugles?|军号|\bbgl\.?\b|\bbu\.?\b", "brass", 216, "Bgl.", "tpt", 52, 86),
    # Timpani (300) — includes 20" piccolo timpani up to D4 (MIDI 62)
    (r"timpani|pauken|timbales|定音鼓|\btimp\.?\b", "timpani", 300, "Timp.", "timp", 38, 62),
    # Percussion (310-389) — includes Steel Pans / Steel Drums (Triple/Four Cello Steel Pans — GM9_13!) BEFORE Strings!
    (r"steel\s*pans?|steel\s*drums?|钢鼓|percussion|schlagzeug|drums?|cymbals?|triangle|tam-?tam|gong|glockenspiel|xylophone|vibraphone|marimba|chimes|tubular\s*bells|snare|tambourine|castanets?|打击乐|大鼓|小鼓|镲|三角铁|锣|木琴|颤音琴|马林巴|管钟|\bcb\.?\s*mrm\.?\b|\bperc\.?\b", "percussion", 320, "Perc.", "perc", 36, 108),
    # Harp & Keyboard (400-450) — Harpsichord/Cembalo MUST precede Harp so "Harpsichord" never matches "harp"!
    (r"harpsichords?|cembalo|clavecin|羽管键琴|\bhpd\.?\b", "harp_keyboard", 415, "Hpd.", "kbd", 29, 89),
    (r"\bharps?\b|harfen?|harpes?|竖琴|\bhp\.?\b", "harp_keyboard", 400, "Hp.", "hp", 23, 103),
    (r"celesta|celeste|钢片琴|\bcel\.?\b", "harp_keyboard", 410, "Cel.", "kbd", 48, 108),
    (r"pianos?|klavier|pianoforte|钢琴|\bpno\.?\b|\bpf\.?\b", "harp_keyboard", 420, "Pno.", "kbd", 21, 108),
    (r"organs?|orgel|orgue|管风琴|\borg\.?\b", "harp_keyboard", 430, "Org.", "kbd", 24, 108),
    # Plucked & folk strings BEFORE bowed Strings, split by specific instrument cue so Guitar never matches Banjo (GM4_11/GM5_08/GM9_11)!
    (r"(?:contrabass|subbass|bass|prima|secunda|alto|tenor)?\s*balalaikas?|\bcb\.?\s*bal\.?\b|巴拉莱卡", "other", 440, "Bal.", "plk", 28, 88),
    (r"guitars?|gitarren?|\bgtr\.?\b|吉他", "other", 441, "Gtr.", "plk", 40, 88),
    (r"lutes?|鲁特琴", "other", 442, "Lute", "plk", 40, 84),
    (r"mandolins?|曼陀林", "other", 443, "Mand.", "plk", 55, 93),
    (r"banjos?|班卓琴", "other", 444, "Bjo.", "plk", 48, 86),
    (r"ukuleles?|尤克里里", "other", 445, "Uke.", "plk", 60, 88),
    (r"zithers?|齐特琴", "other", 446, "Zith.", "plk", 36, 88),
    # Strings (600-699) — placed BEFORE Continuo & vocal "bass"/"alto" so Violoncello Continuo / Contrabass / Violone NEVER misclassify!
    (r"contrabass(?:es)?|contrabbass[oi]|double\s*bass(?:es)?|string\s*bass(?:es)?|kontrabass|contrebasse|\bviolone\b|低音提琴|倍大提琴|\bcbs?\.?\b|\bdbs?\.?\b", "strings", 640, "Cb.", "cb", 36, 79),
    (r"violoncell[oi]s?|\bcellos?\b|大提琴|\bvcs?\.?\b|\bvcls?\.?\b|\bvlcs?\.?\b", "strings", 630, "Vc.", "vc", 36, 88),
    (r"violas?|bratschen?|中提琴|\bvlas?\.?\b", "strings", 620, "Vla.", "vla", 48, 88),
    (r"(?:violins?|violino|\bviolon\b|geigen?|小提琴)[\s,.\-–—(]*(?:(?<![A-Za-z0-9])(?:ii|2)(?![A-Za-z0-9])|second|二)|(?:second|2nd|第二)\s*(?:violins?|小提琴)|\bvln\.?\s*(?:ii|2)(?![A-Za-z0-9])", "strings", 610, "Vln.II", "vln2", 55, 103),
    (r"(?:principal|concertmaster|chief)\s*violins?|首席小提琴", "strings", 600, "Vln.I", "vln1", 55, 105),
    (r"(?:violins?|violino|\bviolon\b|geigen?|小提琴)[\s,.\-–—(]*(?:(?<![A-Za-z0-9])(?:i|1)(?![A-Za-z0-9])|first|一)|(?:first|1st|第一)\s*(?:violins?|小提琴)|\bvln\.?\s*(?:i|1)(?![A-Za-z0-9])", "strings", 600, "Vln.I", "vln1", 55, 105),
    (r"violins?|violino|\bviolon\b|geigen?|小提琴|\bvlns?\.?\b", "strings", 615, "Vln.", "vln1", 55, 105),
    # Generic Continuo / Basso Continuo (AFTER Strings so "Violoncello Continuo" stays Cello, BEFORE Voices so "Basso" never matches vocal Bass!)
    (r"basso\s*continuo|\bcontinuo\b|通奏低音", "harp_keyboard", 418, "Cont.", "kbd", 29, 89),
    # Vocal / Choir (520-560)
    (r"sopranos?|女高音", "voices", 520, "Sop.", "voice", 59, 88),
    (r"mezzo|女中音", "voices", 525, "Mz.", "voice", 55, 83),
    (r"\baltos?\b|contralto|女低音", "voices", 530, "Alt.", "voice", 52, 79),
    (r"\btenors?\b|男高音", "voices", 535, "Ten.", "voice", 47, 74),
    (r"baritones?|男中音", "voices", 540, "Bar.", "voice", 43, 70),
    (r"\bbass(?:es)?\b|男低音", "voices", 545, "Bass", "voice", 38, 65),
    (r"choir|chorus|chor|vocal|voices?|合唱|人声", "voices", 550, "Choir", "voice", 40, 84),
)

_FAMILY_META: dict[str, tuple[str, str, bool]] = {
    "woodwinds": ("木管组", "Woodwinds", True),
    "brass": ("铜管组", "Brass", True),
    "timpani": ("定音鼓", "Timpani", False),
    "percussion": ("打击乐组", "Percussion", True),
    "harp_keyboard": ("竖琴与键盘", "Harp & Keyboard", False),
    "solo": ("独奏", "Solo", False),
    "voices": ("人声与合唱", "Voices / Choir", True),
    "strings": ("弦乐组", "Strings", True),
    "other": ("其他声部", "Other", False),
}

_PITCH_SHARP = ("C", "C", "D", "D", "E", "F", "F", "G", "G", "A", "A", "B")
_ALTER_SHARP = (0, 1, 0, 1, 0, 0, 1, 0, 1, 0, 1, 0)
_PITCH_FLAT = ("C", "D", "D", "E", "E", "F", "G", "G", "A", "A", "B", "B")
_ALTER_FLAT = (0, -1, 0, -1, 0, 0, -1, 0, -1, 0, -1, 0)
_NOTE_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")

_TEMPO_WORD_BPM: tuple[tuple[str, float], ...] = (
    (r"\bprestissimo\b", 192.0),
    (r"\bpresto\b", 172.0),
    (r"\bvivacissimo\b", 160.0),
    (r"\bvivace\b", 148.0),
    (r"\ballegro\b", 126.0),
    (r"\ballegretto\b", 108.0),
    (r"\bmoderato\b", 98.0),
    (r"\bandantino\b", 88.0),
    (r"\bandante\b", 78.0),
    (r"\badagio\b", 62.0),
    (r"\blarghetto\b", 60.0),
    (r"\blento\b", 54.0),
    (r"\blargo\b", 48.0),
    (r"\bgrave\b", 44.0),
)

_ROMAN_DESK = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8}
_ZH_DESK = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8}


def _extract_desk_sub_num(low: str) -> int:
    """Extract Arabic, Roman (I..VIII), or Chinese desk index even before `in <Key>` / `&` / `,` suffixes (V01)."""
    # Strip trailing key qualifiers like "in F", "in Bb", "(in Eb)" so key letters never interfere
    cleaned = re.sub(r"\(\s*in\s+[a-g](?:[#b♭♯]|-?flat|-?sharp)?\s*\)", " ", low, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bin\s+[a-g](?:[#b♭♯]|-?flat|-?sharp)?(?![a-z])", " ", cleaned, flags=re.IGNORECASE)
    # 1. Arabic desk number (e.g. "Horn 3 in F", "Horns 1 & 2", "小提琴2", "Trumpet 2, 3")
    m_num = re.search(r"(?<![A-Za-z0-9])(\d+)(?=\s*(?:[&/,)\-]|$))", cleaned)
    if m_num:
        return int(m_num.group(1))
    # 2. Roman desk numeral (e.g. "Flute II", "Horn III in F", "Violin I")
    m_rom = re.search(r"(?<![A-Za-z])(viii|vii|vi|iv|iii|ii|v|i)(?=\s*(?:[&/,)\-]|$))", cleaned)
    if m_rom:
        return _ROMAN_DESK[m_rom.group(1)]
    # 3. Chinese desk numeral (e.g. "第一小提琴", "圆号三")
    m_zh = re.search(r"第?([一二三四五六七八])", cleaned)
    if m_zh:
        return _ZH_DESK[m_zh.group(1)]
    return 0


def classify_orchestral_instrument(name: str) -> dict:
    """Classify an instrument part name into family, Bärenreiter score rank, cue label, Daniels slot & written range."""
    low = (name or "").strip().lower()
    for pat, family, rank, cue, slot, lo_m, hi_m in _INSTRUMENT_RULES:
        if re.search(pat, low, flags=re.IGNORECASE):
            return {
                "family": family,
                "rank": rank,
                "sub_num": _extract_desk_sub_num(low),
                "cue": cue,
                "daniels_slot": slot,
                "written_min": lo_m,
                "written_max": hi_m,
            }
    return {
        "family": "other",
        "rank": 700,
        "sub_num": _extract_desk_sub_num(low),
        "cue": (name or "Inst.")[:8].strip() or "Inst.",
        "daniels_slot": "other",
        "written_min": 21,
        "written_max": 108,
    }


def _midi_to_label(midi: int) -> str:
    pc = midi % 12
    octv = (midi // 12) - 1
    return f"{_NOTE_NAMES[pc]}{octv}"


def _midi_to_pitch_el(midi: int, *, prefer_flats: bool) -> etree._Element:
    pc = midi % 12
    octv = (midi // 12) - 1
    step = _PITCH_FLAT[pc] if prefer_flats else _PITCH_SHARP[pc]
    alter = _ALTER_FLAT[pc] if prefer_flats else _ALTER_SHARP[pc]
    p = etree.Element("pitch")
    etree.SubElement(p, "step").text = step
    if alter != 0:
        etree.SubElement(p, "alter").text = str(alter)
    etree.SubElement(p, "octave").text = str(octv)
    return p


def _direction_is_tempo_or_rehearsal(d_el: etree._Element) -> bool:
    if (
        d_el.find("./direction-type/rehearsal") is not None
        or d_el.find("./direction-type/metronome") is not None
        or d_el.find("./sound[@tempo]") is not None
    ):
        return True
    for w in d_el.findall("./direction-type/words"):
        txt = (w.text or "").strip().lower()
        if txt and any(re.search(pat, txt) for pat, _ in _TEMPO_WORD_BPM):
            return True
    return False


def _rescale_direction_offset(d_el: etree._Element, src_div: int, dst_div: int) -> None:
    off = d_el.find("./offset")
    if off is not None and off.text and src_div > 0 and dst_div > 0 and src_div != dst_div:
        try:
            orig = float(off.text.strip())
            off.text = str(int(round(orig * dst_div / src_div)))
        except ValueError:
            pass


def _migrate_master_structural_marks(old_master: etree._Element, new_master: etree._Element) -> int:
    """Copy missing structural marks (rehearsals, tempos/metronomes, repeats/endings, fermatas) from old master to new master (V02)."""
    old_ms = old_master.findall("./measure")
    new_ms = new_master.findall("./measure")
    old_div = 1
    new_div = 1
    migrated = 0

    for om, nm in zip(old_ms, new_ms):
        od_txt = om.findtext("./attributes/divisions")
        if od_txt:
            try:
                v = int(float(od_txt.strip()))
                if v > 0:
                    old_div = v
            except ValueError:
                pass
        nd_txt = nm.findtext("./attributes/divisions")
        if nd_txt:
            try:
                v = int(float(nd_txt.strip()))
                if v > 0:
                    new_div = v
            except ValueError:
                pass

        # 1. Rehearsal marks, metronomes, tempo directions
        existing_rehs = {(r.text or "").strip() for r in nm.findall("./direction/direction-type/rehearsal")}
        has_met = nm.find("./direction/direction-type/metronome") is not None
        has_tempo_snd = nm.find(".//sound[@tempo]") is not None
        existing_words = {(w.text or "").strip().lower() for w in nm.findall("./direction/direction-type/words")}

        for d_el in om.findall("./direction"):
            if not _direction_is_tempo_or_rehearsal(d_el):
                continue
            d_rehs = [(r.text or "").strip() for r in d_el.findall("./direction-type/rehearsal")]
            d_has_met = d_el.find("./direction-type/metronome") is not None
            d_has_snd = d_el.find("./sound[@tempo]") is not None
            d_words = [(w.text or "").strip().lower() for w in d_el.findall("./direction-type/words")]
            needs_copy = (
                any(r not in existing_rehs for r in d_rehs)
                or (d_has_met and not has_met)
                or (d_has_snd and not has_tempo_snd)
                or any(w and w not in existing_words and any(re.search(p, w) for p, _ in _TEMPO_WORD_BPM) for w in d_words)
            )
            if needs_copy:
                dc = copy.deepcopy(d_el)
                _rescale_direction_offset(dc, old_div, new_div)
                _insert_direction_after_header(nm, dc)
                existing_rehs.update(d_rehs)
                has_met = has_met or d_has_met
                has_tempo_snd = has_tempo_snd or d_has_snd
                existing_words.update(d_words)
                migrated += 1

        # Direct <sound tempo>
        if not has_tempo_snd:
            for snd in om.findall("./sound[@tempo]"):
                _insert_direction_after_header(nm, copy.deepcopy(snd))
                has_tempo_snd = True
                migrated += 1
                break

        # 2. Structural barlines (left/right repeats, endings, double/final bar-styles) (R03)
        for bl in om.findall("./barline"):
            loc = (bl.get("location") or "right").strip().lower()
            src_rep = bl.find("repeat")
            src_end = bl.find("ending")
            bstyle = (bl.findtext("bar-style") or "").strip().lower()
            is_struct = (src_rep is not None) or (src_end is not None) or bstyle in ("light-heavy", "light-light", "heavy-light", "heavy-heavy")
            if not is_struct:
                continue
            same_loc = [b for b in nm.findall("./barline") if (b.get("location") or "right").strip().lower() == loc]
            has_all_features = (
                (src_rep is None or any(b.find("repeat") is not None for b in same_loc))
                and (src_end is None or any(b.find("ending") is not None for b in same_loc))
                and (not bstyle or any((b.findtext("bar-style") or "").strip().lower() == bstyle for b in same_loc))
            )
            if not has_all_features:
                if same_loc:
                    _BARLINE_ORDER = [
                        "bar-style", "footnote", "level", "wavy-line", "segno",
                        "coda", "fermata", "ending", "repeat",
                    ]
                    target_bl = same_loc[0]
                    if bstyle and not (target_bl.findtext("bar-style") or "").strip():
                        bs_el = etree.Element("bar-style")
                        bs_el.text = bstyle
                        _insert_ordered(target_bl, bs_el, _BARLINE_ORDER)
                    if src_end is not None and target_bl.find("ending") is None:
                        _insert_ordered(target_bl, copy.deepcopy(src_end), _BARLINE_ORDER)
                    if src_rep is not None and target_bl.find("repeat") is None:
                        _insert_ordered(target_bl, copy.deepcopy(src_rep), _BARLINE_ORDER)
                else:
                    blc = copy.deepcopy(bl)
                    if loc == "left":
                        nm.insert(0, blc)
                    else:
                        nm.append(blc)
                migrated += 1

        # 3. Fermatas
        if om.find(".//fermata") is not None and nm.find(".//fermata") is None:
            notes = nm.findall("./note")
            if notes:
                _add_fermata_ordered(notes[-1])
                migrated += 1

    return migrated


def _standardize_orchestral_score_order_tree(
    root: etree._Element,
    *,
    preset: str = "philharmonic_full",
    add_section_brackets: bool = True,
) -> dict:
    """In-place tree implementation of `standardize_orchestral_score_order`."""
    part_list = root.find("./part-list")
    if part_list is None:
        raise ValueError("MusicXML document has no <part-list>")

    score_parts = list(part_list.findall("./score-part"))
    parts_by_id = {p.get("id"): p for p in root.findall("./part") if p.get("id")}
    if not score_parts:
        raise ValueError("Score contains no <score-part> entries")

    old_order = [sp.get("id") or "" for sp in score_parts]
    classified: list[tuple[tuple[int, int, int], etree._Element, dict]] = []
    for orig_idx, sp in enumerate(score_parts):
        pid = sp.get("id") or ""
        pname = _get_part_name(root, pid) or pid
        info = classify_orchestral_instrument(pname)
        rank = info["rank"]
        if preset == "chamber_strings_first" and info["family"] == "strings":
            rank -= 550
        classified.append(((rank, info["sub_num"], orig_idx), sp, {**info, "part_id": pid, "part_name": pname}))

    classified.sort(key=lambda item: item[0])
    new_order = [item[2]["part_id"] for item in classified]
    reordered = new_order != old_order

    # V02: Migrate master structural markings (rehearsals, tempos, barlines, fermatas) when parts[0] changes!
    migrated_marks = 0
    if new_order and old_order and new_order[0] != old_order[0]:
        old_master = parts_by_id.get(old_order[0])
        new_master = parts_by_id.get(new_order[0])
        if old_master is not None and new_master is not None:
            migrated_marks = _migrate_master_structural_marks(old_master, new_master)

    # Rebuild <part-list> cleanly: drop stale <part-group> tags, emit XSD-valid family brackets
    for ch in list(part_list):
        part_list.remove(ch)

    brackets_created: list[dict] = []
    i = 0
    n = len(classified)
    while i < n:
        fam = classified[i][2]["family"]
        j = i + 1
        while j < n and classified[j][2]["family"] == fam:
            j += 1
        fam_zh, fam_en, wants_bracket = _FAMILY_META.get(fam, ("其他", "Other", False))
        span_len = j - i
        use_group = add_section_brackets and wants_bracket and span_len >= 2
        if use_group:
            pg_start = etree.Element("part-group", type="start", number="1")
            etree.SubElement(pg_start, "group-symbol").text = "bracket"
            etree.SubElement(pg_start, "group-barline").text = "yes"
            part_list.append(pg_start)
            brackets_created.append(
                {
                    "family": fam,
                    "label_zh": fam_zh,
                    "label_en": fam_en,
                    "part_count": span_len,
                    "part_ids": [classified[k][2]["part_id"] for k in range(i, j)],
                }
            )
        for k in range(i, j):
            part_list.append(classified[k][1])
        if use_group:
            pg_stop = etree.Element("part-group", type="stop", number="1")
            part_list.append(pg_stop)
        i = j

    # Reorder <part> elements in root to match <part-list> order without dropping any orphan parts
    existing_parts = list(root.findall("./part"))
    if existing_parts:
        insert_pos = list(root).index(existing_parts[0])
        for p in existing_parts:
            root.remove(p)
        emitted_ids: set[str] = set()
        for pid in new_order:
            p = parts_by_id.get(pid)
            if p is not None:
                root.insert(insert_pos, p)
                insert_pos += 1
                emitted_ids.add(pid)
        for p in existing_parts:
            pid = p.get("id")
            if pid not in emitted_ids:
                root.insert(insert_pos, p)
                insert_pos += 1

    return {
        "preset": preset,
        "reordered": reordered,
        "parts_count": len(new_order),
        "migrated_master_marks": migrated_marks,
        "old_order": old_order,
        "new_order": new_order,
        "ordered_parts": [
            {"part_id": c[2]["part_id"], "part_name": c[2]["part_name"], "family": c[2]["family"]}
            for c in classified
        ],
        "brackets_created": brackets_created,
    }


def standardize_orchestral_score_order(
    xml_bytes: bytes,
    *,
    preset: str = "philharmonic_full",
    add_section_brackets: bool = True,
) -> tuple[bytes, dict]:
    """Reorder full-score parts into Berlin Philharmonic / Bärenreiter order & rebuild `<part-group>` brackets."""
    root = parse_musicxml(xml_bytes)
    meta = _standardize_orchestral_score_order_tree(
        root,
        preset=preset,
        add_section_brackets=add_section_brackets,
    )
    return serialize_musicxml(root), meta


# ---------------------------------------------------------------------------
# 2. Conductor / Repetiteur 2-Staff Playable Piano Reduction
# ---------------------------------------------------------------------------

# V08: DIV=24 represents ALL straight durations down to 32nd notes cleanly without tuplets (32nd=3,
# 16th=6, dotted 16th=9, 8th=12, dotted 8th=18, quarter=24, dotted quarter=36, half=48, dotted half=72,
# whole=96) AND genuine triplets (triplet quarter=16, triplet 8th=8, triplet 16th=4, triplet 32nd=2)!
_RED_DIV = 24
_STRAIGHT_DUR_SPECS: tuple[tuple[int, str, int, tuple[int, int] | None], ...] = (
    (96, "whole", 0, None),
    (72, "half", 1, None),
    (48, "half", 0, None),
    (36, "quarter", 1, None),
    (24, "quarter", 0, None),
    (18, "eighth", 1, None),
    (12, "eighth", 0, None),
    (9, "16th", 1, None),
    (6, "16th", 0, None),
    (3, "32nd", 0, None),
)
_TRIPLET_DUR_SPECS: tuple[tuple[int, str, int, tuple[int, int] | None], ...] = (
    (16, "quarter", 0, (3, 2)),
    (8, "eighth", 0, (3, 2)),
    (4, "16th", 0, (3, 2)),
    (2, "32nd", 0, (3, 2)),
    (1, "64th", 0, (3, 2)),
)


def _decompose_dur(units: int) -> list[tuple[int, str, int, tuple[int, int] | None]]:
    """Decompose any positive integer duration (in DIV=24 units) into exact XSD-valid note/rest pieces without orphan tuplets (V08)."""
    rem = max(0, int(units))
    out: list[tuple[int, str, int, tuple[int, int] | None]] = []
    # Prefer pure straight durations whenever remainder is a multiple of 3 (all straight rhythms down to 32nd!)
    while rem > 0:
        if rem % 3 == 0:
            for d, ntype, dots, tmod in _STRAIGHT_DUR_SPECS:
                if d <= rem:
                    out.append((d, ntype, dots, tmod))
                    rem -= d
                    break
        else:
            # Consume triplet remainder cleanly until divisible by 3 or 0
            for d, ntype, dots, tmod in _TRIPLET_DUR_SPECS:
                if d <= rem:
                    out.append((d, ntype, dots, tmod))
                    rem -= d
                    break
    return out


def _clamp_playable_hand(pitches: list[int], *, is_rh: bool, max_notes: int = 4, max_span: int = 15) -> list[int]:
    """Select up to `max_notes` playable pitches within a 10th (`max_span=15` semitones), anchoring melody (RH) or bass (LH)."""
    uniq = sorted(set(pitches))
    if not uniq:
        return []
    if is_rh:
        anchor = uniq[-1]
        in_span = [p for p in uniq if anchor - p <= max_span]
        if len(in_span) <= max_notes:
            return in_span
        chosen = [in_span[0], in_span[-1]]
        inner = in_span[1:-1]
        step = max(1, len(inner) // max(1, max_notes - 2))
        for p in inner[::step]:
            if len(chosen) < max_notes:
                chosen.append(p)
        return sorted(set(chosen))
    else:
        anchor = uniq[0]
        in_span = [p for p in uniq if p - anchor <= max_span]
        if len(in_span) <= max_notes:
            return in_span
        chosen = [in_span[0], in_span[-1]]
        inner = in_span[1:-1]
        step = max(1, len(inner) // max(1, max_notes - 2))
        for p in inner[::step]:
            if len(chosen) < max_notes:
                chosen.append(p)
        return sorted(set(chosen))


_TUPLET_LEVELS: tuple[tuple[int, int, str, str, str], ...] = (
    # (window_u, step_u, normal_type, step_type, double_type)
    (48, 16, "quarter", "quarter", "half"),
    (24, 8, "eighth", "eighth", "quarter"),
    (12, 4, "16th", "16th", "eighth"),
    (6, 2, "32nd", "32nd", "16th"),
    (3, 1, "64th", "64th", "32nd"),
)


def _emit_reduction_note_or_chord(
    measure_el: etree._Element,
    pitches: list[int],
    d: int,
    ntype: str,
    dots: int,
    tmod: tuple[int, int, str] | None,
    *,
    voice: str,
    staff: str,
    prefer_flats: bool,
    tie_stop: bool = False,
    tie_start: bool = False,
    tuplet_start: bool = False,
    tuplet_stop: bool = False,
) -> list[etree._Element]:
    """Emit one XSD-valid `<note>` (rest or chord) with strict `<notations>` order (`tied` before `tuplet`)."""
    emitted: list[etree._Element] = []
    if not pitches:
        n = etree.SubElement(measure_el, "note")
        etree.SubElement(n, "rest")
        etree.SubElement(n, "duration").text = str(d)
        etree.SubElement(n, "voice").text = voice
        etree.SubElement(n, "type").text = ntype
        for _ in range(dots):
            etree.SubElement(n, "dot")
        if tmod is not None:
            tm = etree.SubElement(n, "time-modification")
            etree.SubElement(tm, "actual-notes").text = str(tmod[0])
            etree.SubElement(tm, "normal-notes").text = str(tmod[1])
            etree.SubElement(tm, "normal-type").text = tmod[2]
        etree.SubElement(n, "staff").text = staff
        if tuplet_start or tuplet_stop:
            nt = etree.SubElement(n, "notations")
            if tuplet_start:
                etree.SubElement(nt, "tuplet", type="start", bracket="yes")
            if tuplet_stop:
                etree.SubElement(nt, "tuplet", type="stop")
        emitted.append(n)
        return emitted

    for ci, midi in enumerate(pitches):
        n = etree.SubElement(measure_el, "note")
        if ci > 0:
            etree.SubElement(n, "chord")
        n.append(_midi_to_pitch_el(midi, prefer_flats=prefer_flats))
        etree.SubElement(n, "duration").text = str(d)
        if tie_stop:
            etree.SubElement(n, "tie", type="stop")
        if tie_start:
            etree.SubElement(n, "tie", type="start")
        etree.SubElement(n, "voice").text = voice
        etree.SubElement(n, "type").text = ntype
        for _ in range(dots):
            etree.SubElement(n, "dot")
        if tmod is not None:
            tm = etree.SubElement(n, "time-modification")
            etree.SubElement(tm, "actual-notes").text = str(tmod[0])
            etree.SubElement(tm, "normal-notes").text = str(tmod[1])
            etree.SubElement(tm, "normal-type").text = tmod[2]
        etree.SubElement(n, "staff").text = staff
        need_tuplet = (ci == 0) and (tuplet_start or tuplet_stop)
        if tie_stop or tie_start or need_tuplet:
            nt = etree.SubElement(n, "notations")
            if tie_stop:
                etree.SubElement(nt, "tied", type="stop")
            if tie_start:
                etree.SubElement(nt, "tied", type="start")
            if need_tuplet:
                if tuplet_start:
                    etree.SubElement(nt, "tuplet", type="start", bracket="yes")
                if tuplet_stop:
                    etree.SubElement(nt, "tuplet", type="stop")
        emitted.append(n)
    return emitted


def _split_intervals_at(
    ivs: list[tuple[int, int, list[int], bool, bool]],
    cut: int,
) -> list[tuple[int, int, list[int], bool, bool]]:
    """Split any interval straddling `cut` into two tied (if pitched) adjacent intervals."""
    out: list[tuple[int, int, list[int], bool, bool]] = []
    for s, e, pitches, ti, to in ivs:
        if s < cut < e:
            has_p = bool(pitches)
            out.append((s, cut, pitches, ti, has_p))
            out.append((cut, e, pitches, has_p, to))
        else:
            out.append((s, e, pitches, ti, to))
    return out


def _emit_straight_interval(
    measure_el: etree._Element,
    pitches: list[int],
    dur_units: int,
    *,
    voice: str,
    staff: str,
    prefer_flats: bool,
    tie_in: bool = False,
    tie_out: bool = False,
) -> list[etree._Element]:
    """Emit a pure straight (multiple-of-3 DIV=24) interval with exact boundary ties and zero tuplets."""
    pieces = _decompose_dur(dur_units)
    emitted: list[etree._Element] = []
    has_p = bool(pitches)
    for pi, (d, ntype, dots, tmod) in enumerate(pieces):
        t_stop = has_p and (tie_in if pi == 0 else True)
        t_start = has_p and (tie_out if pi == len(pieces) - 1 else True)
        tm3 = (tmod[0], tmod[1], ntype) if tmod is not None else None
        emitted.extend(
            _emit_reduction_note_or_chord(
                measure_el,
                pitches,
                d,
                ntype,
                dots,
                tm3,
                voice=voice,
                staff=staff,
                prefer_flats=prefer_flats,
                tie_stop=t_stop,
                tie_start=t_start,
            )
        )
    return emitted


def _emit_tuplet_region(
    measure_el: etree._Element,
    ivs: list[tuple[int, int, list[int], bool, bool]],
    r0: int,
    r1: int,
    level_idx: int,
    *,
    voice: str,
    staff: str,
    prefer_flats: bool,
) -> list[etree._Element]:
    """Recursively partition a triplet-bearing span into exact beat-aligned closed 3:2 tuplets (MuseScore 4 native)."""
    if not ivs:
        return []
    # Fast path: all breakpoints are straight multiples of 3 -> emit purely straight without tuplets!
    if all((s % 3 == 0 and e % 3 == 0) for s, e, _, _, _ in ivs):
        out: list[etree._Element] = []
        for s, e, pitches, ti, to in ivs:
            out.extend(
                _emit_straight_interval(
                    measure_el, pitches, e - s, voice=voice, staff=staff, prefer_flats=prefer_flats, tie_in=ti, tie_out=to
                )
            )
        return out

    if level_idx >= len(_TUPLET_LEVELS):
        # Fallback for direct callers passing non-multiple-of-3 tail (never emit both start+stop on 1 note — B6-01)
        flat_pieces: list[tuple[list[int], int, str, int, tuple[int, int, str] | None, bool, bool]] = []
        for s, e, pitches, ti, to in ivs:
            pieces = _decompose_dur(e - s)
            has_p = bool(pitches)
            for pi, (d, ntype, dots, tmod) in enumerate(pieces):
                t_stop = has_p and (ti if pi == 0 else True)
                t_start = has_p and (to if pi == len(pieces) - 1 else True)
                tm3 = (tmod[0], tmod[1], ntype) if tmod is not None else None
                flat_pieces.append((pitches, d, ntype, dots, tm3, t_stop, t_start))
        tm_idxs = [k for k, item in enumerate(flat_pieces) if item[4] is not None]
        allow_tuplet = len(tm_idxs) >= 2
        out = []
        for k, (pitches, d, ntype, dots, tm3, t_stop, t_start) in enumerate(flat_pieces):
            out.extend(
                _emit_reduction_note_or_chord(
                    measure_el,
                    pitches,
                    d,
                    ntype,
                    dots,
                    tm3,
                    voice=voice,
                    staff=staff,
                    prefer_flats=prefer_flats,
                    tie_stop=t_stop,
                    tie_start=t_start,
                    tuplet_start=(allow_tuplet and k == tm_idxs[0]),
                    tuplet_stop=(allow_tuplet and k == tm_idxs[-1]),
                )
            )
        return out

    win_u, step_u, normal_type, step_type, double_type = _TUPLET_LEVELS[level_idx]

    # Exact closed single-window 3:2 tuplet match (e.g. Bruckner 48u = 16+16+16 or Brahms 24u = 8+16 / 8+8+8)
    if (
        (r1 - r0) == win_u
        and (r0 % win_u == 0)
        and all(((s - r0) % step_u == 0 and (e - r0) % step_u == 0) for s, e, _, _, _ in ivs)
    ):
        out = []
        for idx_i, (s, e, pitches, ti, to) in enumerate(ivs):
            dur_i = e - s
            ntype = step_type if dur_i == step_u else double_type
            out.extend(
                _emit_reduction_note_or_chord(
                    measure_el,
                    pitches,
                    dur_i,
                    ntype,
                    0,
                    (3, 2, normal_type),
                    voice=voice,
                    staff=staff,
                    prefer_flats=prefer_flats,
                    tie_stop=bool(pitches) and ti,
                    tie_start=bool(pitches) and to,
                    tuplet_start=(idx_i == 0),
                    tuplet_stop=(idx_i == len(ivs) - 1),
                )
            )
        return out

    # Level 0 (W=48 half-note triplet): only slice out aligned 48-tick blocks that are pure 16-tick triplets!
    if win_u == 48:
        first_aligned = ((r0 + 47) // 48) * 48
        cuts: list[int] = []
        b = first_aligned
        while b + 48 <= r1:
            b_end = b + 48
            # Check interior breakpoints strictly inside (b, b_end)
            inner_pts = [pt for s, e, _, _, _ in ivs for pt in (s, e) if b < pt < b_end]
            if inner_pts and all((pt - b) % 16 == 0 for pt in inner_pts) and any(pt % 3 != 0 for pt in inner_pts):
                if b > r0:
                    cuts.append(b)
                if b_end < r1:
                    cuts.append(b_end)
            b += 48
        if not cuts:
            return _emit_tuplet_region(
                measure_el, ivs, r0, r1, level_idx + 1, voice=voice, staff=staff, prefer_flats=prefer_flats
            )
        cur_ivs = ivs
        for c in sorted(set(cuts)):
            cur_ivs = _split_intervals_at(cur_ivs, c)
        bounds = [r0] + sorted(set(cuts)) + [r1]
        out = []
        for a, b_end in zip(bounds[:-1], bounds[1:]):
            sub = [iv for iv in cur_ivs if iv[0] >= a and iv[1] <= b_end]
            is_h3 = (
                (b_end - a) == 48
                and (a % 48 == 0)
                and all(((s - a) % 16 == 0 and (e - a) % 16 == 0) for s, e, _, _, _ in sub)
                and any((s % 3 != 0 or e % 3 != 0) for s, e, _, _, _ in sub)
            )
            out.extend(
                _emit_tuplet_region(
                    measure_el,
                    sub,
                    a,
                    b_end,
                    0 if is_h3 else 1,
                    voice=voice,
                    staff=staff,
                    prefer_flats=prefer_flats,
                )
            )
        return out

    # Standard beat/sub-beat levels (W = 24, 12, 6, 3): split at interior multiples of W
    cur_ivs = ivs
    first_cut = ((r0 // win_u) + 1) * win_u
    cuts = list(range(first_cut, r1, win_u))
    for c in cuts:
        cur_ivs = _split_intervals_at(cur_ivs, c)
    bounds = [r0] + cuts + [r1]
    out = []
    for a, b_end in zip(bounds[:-1], bounds[1:]):
        sub = [iv for iv in cur_ivs if iv[0] >= a and iv[1] <= b_end]
        if not sub:
            continue
        if all((s % 3 == 0 and e % 3 == 0) for s, e, _, _, _ in sub):
            for s, e, pitches, ti, to in sub:
                out.extend(
                    _emit_straight_interval(
                        measure_el, pitches, e - s, voice=voice, staff=staff, prefer_flats=prefer_flats, tie_in=ti, tie_out=to
                    )
                )
        elif (
            (b_end - a) == win_u
            and (a % win_u == 0)
            and all(((s - a) % step_u == 0 and (e - a) % step_u == 0) for s, e, _, _, _ in sub)
        ):
            out.extend(
                _emit_tuplet_region(
                    measure_el, sub, a, b_end, level_idx, voice=voice, staff=staff, prefer_flats=prefer_flats
                )
            )
        else:
            out.extend(
                _emit_tuplet_region(
                    measure_el, sub, a, b_end, level_idx + 1, voice=voice, staff=staff, prefer_flats=prefer_flats
                )
            )
    return out


def _emit_hand_slices(
    measure_el: etree._Element,
    slices: list[tuple[list[int], int]],
    *,
    voice: str,
    staff: str,
    prefer_flats: bool,
) -> list[etree._Element]:
    """Emit all slices of one hand in one measure with beat-aligned explicit 3:2 tuplets (MuseScore 4 native)."""
    ivs: list[tuple[int, int, list[int], bool, bool]] = []
    pos = 0
    for pitches, dur in slices:
        if dur <= 0:
            continue
        ivs.append((pos, pos + dur, pitches, False, False))
        pos += dur
    if not ivs:
        return []
    # Partition at natural straight boundaries (pos % 3 == 0 between intervals) so straight passages never split unnecessarily
    emitted: list[etree._Element] = []
    chunk: list[tuple[int, int, list[int], bool, bool]] = []
    for iv in ivs:
        chunk.append(iv)
        if iv[1] % 3 == 0:
            emitted.extend(
                _emit_tuplet_region(
                    measure_el, chunk, chunk[0][0], chunk[-1][1], 0, voice=voice, staff=staff, prefer_flats=prefer_flats
                )
            )
            chunk = []
    if chunk:
        emitted.extend(
            _emit_tuplet_region(
                measure_el, chunk, chunk[0][0], chunk[-1][1], 0, voice=voice, staff=staff, prefer_flats=prefer_flats
            )
        )
    return emitted


def _emit_staff_slice(
    measure_el: etree._Element,
    pitches: list[int],
    dur_units: int,
    *,
    voice: str,
    staff: str,
    prefer_flats: bool,
) -> list[etree._Element]:
    """Backwards-compatible single-slice wrapper delegating to `_emit_hand_slices`."""
    return _emit_hand_slices(measure_el, [(pitches, dur_units)], voice=voice, staff=staff, prefer_flats=prefer_flats)


def _measure_actual_extent_q(measure: etree._Element, cur_div: int) -> tuple[Fraction, int]:
    """Compute actual measure extent in quarter-note Fractions (walking inline `<attributes>/<divisions>`) (V03)."""
    div_q = max(1, cur_div)
    cursor = Fraction(0)
    max_pos = Fraction(0)
    for ch in measure:
        if ch.tag == "attributes":
            d_txt = ch.findtext("divisions")
            if d_txt:
                try:
                    v = int(float(d_txt.strip()))
                    if v > 0:
                        div_q = v
                except ValueError:
                    pass
            continue
        if ch.tag == "backup":
            try:
                d = int(float((ch.findtext("duration") or "0").strip()))
            except ValueError:
                d = 0
            cursor = max(Fraction(0), cursor - Fraction(d, div_q))
            continue
        if ch.tag == "forward":
            try:
                d = int(float((ch.findtext("duration") or "0").strip()))
            except ValueError:
                d = 0
            cursor += Fraction(d, div_q)
            if cursor > max_pos:
                max_pos = cursor
            continue
        if ch.tag != "note":
            continue
        if ch.find("grace") is not None or ch.find("chord") is not None:
            continue
        try:
            d = max(0, int(float((ch.findtext("duration") or "0").strip())))
        except ValueError:
            d = 0
        cursor += Fraction(d, div_q)
        if cursor > max_pos:
            max_pos = cursor
    return max_pos, div_q


def _extract_part_bar_events(
    part_el: etree._Element,
) -> list[list[tuple[Fraction, Fraction, int]]]:
    """Extract per-measure sounding concert-pitch events `(start_q, end_q, concert_midi)` with inline `<attributes>` & cue skipping (V06/V08/R02)."""
    cur_div = 1
    cur_shift = 0
    bars_out: list[list[tuple[Fraction, Fraction, int]]] = []

    for m in part_el.findall("./measure"):
        events: list[tuple[Fraction, Fraction, int]] = []
        cursor = Fraction(0)
        last_onset = Fraction(0)
        for ch in m:
            if ch.tag == "attributes":
                d_txt = ch.findtext("divisions")
                if d_txt:
                    try:
                        v = int(float(d_txt.strip()))
                        if v > 0:
                            cur_div = v
                    except ValueError:
                        pass
                tr_el = ch.find("transpose")
                if tr_el is not None:
                    chrom, _diat, _oct_chg = _read_transpose_tuple(tr_el)
                    cur_shift = chrom
                continue
            div_q = max(1, cur_div)
            if ch.tag == "backup":
                try:
                    d = int(float((ch.findtext("duration") or "0").strip()))
                except ValueError:
                    d = 0
                cursor = max(Fraction(0), cursor - Fraction(d, div_q))
                continue
            if ch.tag == "forward":
                try:
                    d = int(float((ch.findtext("duration") or "0").strip()))
                except ValueError:
                    d = 0
                cursor += Fraction(d, div_q)
                continue
            if ch.tag != "note":
                continue
            if ch.find("grace") is not None:
                continue
            is_chord = ch.find("chord") is not None
            try:
                d = max(0, int(float((ch.findtext("duration") or "0").strip())))
            except ValueError:
                d = 0
            dur_q = Fraction(d, div_q)
            onset = last_onset if is_chord else cursor
            if not is_chord:
                last_onset = cursor
                cursor += dur_q
            # V06: Skip cue notes (advance cursor above, never emit cue pitch into reduction!)
            if (
                ch.find("cue") is not None
                or ch.find("rest") is not None
                or ch.find("unpitched") is not None
                or dur_q <= 0
            ):
                continue
            w_midi = _note_midi(ch)
            if w_midi is not None:
                # R02: Per MusicXML 4.0, <transpose> always maps XML pitch -> sounding pitch (incl. octave transposers in concert-score!)
                c_midi = max(21, min(108, w_midi + cur_shift))
                events.append((onset, onset + dur_q, c_midi))
        bars_out.append(events)
    return bars_out


_CHROM_TO_FIFTHS = {0: 0, 7: 1, 2: 2, 9: 3, 4: 4, 11: 5, 6: 6, 1: -5, 8: -4, 3: -3, 10: -2, 5: -1}


def _written_fifths_to_concert(written_fifths: int, chrom_shift: int, *, is_concert_score: bool = False) -> int:
    if is_concert_score or chrom_shift == 0:
        return written_fifths
    cf = written_fifths + _CHROM_TO_FIFTHS.get(chrom_shift % 12, 0)
    while cf > 6:
        cf -= 12
    while cf < -6:
        cf += 12
    return cf


def _build_independent_hand_slices(
    hand_ev: list[tuple[int, int, int]],
    bar_len_u: int,
    *,
    is_rh: bool,
) -> list[tuple[list[int], int]]:
    """Build hand-independent breakpoint grid so sustained notes in one hand aren't chopped by the other hand (V08)."""
    pts = {0, bar_len_u}
    for su, eu, _m in hand_ev:
        pts.add(su)
        pts.add(eu)
    grid = sorted(pts)
    slices: list[tuple[list[int], int]] = []
    for g0, g1 in zip(grid[:-1], grid[1:]):
        seg_d = g1 - g0
        if seg_d <= 0:
            continue
        active = [midi for (su, eu, midi) in hand_ev if su <= g0 and eu >= g1]
        pitches = _clamp_playable_hand(active, is_rh=is_rh)
        if not pitches and slices and not slices[-1][0]:
            slices[-1] = ([], slices[-1][1] + seg_d)
        else:
            slices.append((pitches, seg_d))
    return slices


def build_conductor_piano_reduction(
    xml_bytes: bytes,
    *,
    append_to_score: bool = False,
    include_cues: bool = True,
    part_name: str = "Piano Reduction",
) -> tuple[bytes, dict]:
    """Generate a playable Concert-Pitch 2-Staff Piano Reduction from a full orchestral score."""
    src_root = parse_musicxml(xml_bytes)
    parts = src_root.findall("./part")
    if not parts:
        raise ValueError("Score contains no <part> elements")

    is_concert_score = src_root.find("./defaults/concert-score") is not None
    master_part = parts[0]
    master_measures = master_part.findall("./measure")
    num_bars = len(master_measures)
    if num_bars == 0:
        raise ValueError("Score contains zero measures")

    # Gather concert-pitch sounding events & instrument cue tags per part
    part_events: list[tuple[str, str, list[list[tuple[Fraction, Fraction, int]]]]] = []
    for p in parts:
        pid = p.get("id") or ""
        pname = _get_part_name(src_root, pid) or pid
        cls = classify_orchestral_instrument(pname)
        if cls["family"] == "percussion":
            continue
        part_events.append((pid, cls["cue"], _extract_part_bar_events(p)))

    # V05: Read bar-1 key & transpose strictly from master_measures[0], then track running modulations per bar!
    cur_written_fifths = 0
    kf0 = master_measures[0].findtext("./attributes/key/fifths")
    if kf0 is not None:
        try:
            cur_written_fifths = int(kf0.strip())
        except ValueError:
            cur_written_fifths = 0
    cur_master_shift = 0
    tr0 = master_measures[0].find("./attributes/transpose")
    if tr0 is not None:
        cur_master_shift, _d0, _o0 = _read_transpose_tuple(tr0)

    initial_concert_fifths = _written_fifths_to_concert(
        cur_written_fifths, cur_master_shift, is_concert_score=is_concert_score
    )
    prev_concert_fifths = initial_concert_fifths

    # V07: Collect existing IDs from BOTH <part> and <part-list>/<score-part>
    existing_ids = {p.get("id") for p in parts if p.get("id")} | {
        sp.get("id") for sp in src_root.findall("./part-list/score-part") if sp.get("id")
    }
    red_pid = "P1" if not append_to_score else "P_RED"
    if append_to_score and red_pid in existing_ids:
        idx_id = 2
        while f"P_RED{idx_id}" in existing_ids:
            idx_id += 1
        red_pid = f"P_RED{idx_id}"

    red_part = etree.Element("part", id=red_pid)
    cur_beats = Fraction(4, 1)
    master_div = 1
    prev_cue_sig = ""
    cues_added = 0
    total_rh_chords = 0
    total_lh_chords = 0

    for bi, mm in enumerate(master_measures):
        m_num = mm.get("number", str(bi + 1))
        m_el = etree.SubElement(red_part, "measure", number=m_num)
        if mm.get("implicit"):
            m_el.set("implicit", mm.get("implicit"))

        # Track master bar extent & divisions (V03 & V07)
        actual_q, master_div = _measure_actual_extent_q(mm, master_div)

        # Track time signature (V04)
        t_el = mm.find("./attributes/time")
        bar_beats_q = _parse_time_element_beats_fraction(t_el)
        if bar_beats_q is not None and bar_beats_q > 0:
            cur_beats = bar_beats_q

        # Track running key / transpose modulations for bi > 0 (V05)
        if bi > 0:
            k_txt = mm.findtext("./attributes/key/fifths")
            if k_txt is not None:
                try:
                    cur_written_fifths = int(k_txt.strip())
                except ValueError:
                    pass
            tr_m = mm.find("./attributes/transpose")
            if tr_m is not None:
                cur_master_shift, _dm, _om = _read_transpose_tuple(tr_m)
        concert_fifths = _written_fifths_to_concert(
            cur_written_fifths, cur_master_shift, is_concert_score=is_concert_score
        )
        key_changed = (bi > 0) and (concert_fifths != prev_concert_fifths)
        prefer_flats = concert_fifths < 0
        prev_concert_fifths = concert_fifths

        # Build XSD-ordered <attributes> on bar 1 or whenever <key> or <time> changes (V05/V07)
        if bi == 0 or key_changed or t_el is not None:
            attrs = etree.SubElement(m_el, "attributes")
            if bi == 0:
                _insert_ordered(attrs, etree.Element("divisions"), _ATTR_ORDER)
                attrs.find("divisions").text = str(_RED_DIV)
            if bi == 0 or key_changed:
                key_el = etree.Element("key")
                etree.SubElement(key_el, "fifths").text = str(concert_fifths)
                _insert_ordered(attrs, key_el, _ATTR_ORDER)
            if t_el is not None:
                tc = copy.deepcopy(t_el)
                tc.attrib.pop("number", None)  # V07: apply time signature to both piano staves
                _insert_ordered(attrs, tc, _ATTR_ORDER)
            elif bi == 0:
                te = etree.Element("time")
                etree.SubElement(te, "beats").text = "4"
                etree.SubElement(te, "beat-type").text = "4"
                _insert_ordered(attrs, te, _ATTR_ORDER)
            if bi == 0:
                st_el = etree.Element("staves")
                st_el.text = "2"
                _insert_ordered(attrs, st_el, _ATTR_ORDER)
                c1 = etree.Element("clef", number="1")
                etree.SubElement(c1, "sign").text = "G"
                etree.SubElement(c1, "line").text = "2"
                _insert_ordered(attrs, c1, _ATTR_ORDER)
                c2 = etree.Element("clef", number="2")
                etree.SubElement(c2, "sign").text = "F"
                etree.SubElement(c2, "line").text = "4"
                _insert_ordered(attrs, c2, _ATTR_ORDER)

        # Copy master left barlines & structural directions with rescaled <offset> (V07)
        for bl in mm.findall("./barline[@location='left']"):
            m_el.append(copy.deepcopy(bl))
        for d_el in mm.findall("./direction"):
            if _direction_is_tempo_or_rehearsal(d_el):
                dc = copy.deepcopy(d_el)
                _rescale_direction_offset(dc, master_div, _RED_DIV)
                m_el.append(dc)
        for snd in mm.findall("./sound[@tempo]"):
            m_el.append(copy.deepcopy(snd))

        # V03 + B6-01: Respect pickup/anacrusis and snap bar_len_u to nearest positive multiple of 3 (<= 1/24q delta)
        # so every DIV=24 triplet window closes cleanly with zero phantom rests in MuseScore 4.7.8!
        is_pickup_or_short = actual_q > 0 and (
            mm.get("implicit") == "yes" or m_num == "0" or actual_q < cur_beats
        )
        effective_beats_q = actual_q if is_pickup_or_short else cur_beats
        bar_len_u = max(3, int(round(float(effective_beats_q) * _RED_DIV / 3.0)) * 3)

        rh_ev: list[tuple[int, int, int]] = []
        lh_ev: list[tuple[int, int, int]] = []
        active_cues: list[str] = []
        for _pid, cue_lbl, p_bars in part_events:
            if bi >= len(p_bars):
                continue
            bar_ev = p_bars[bi]
            if bar_ev and cue_lbl not in active_cues:
                active_cues.append(cue_lbl)
            for s_q, e_q, midi in bar_ev:
                su = max(0, min(bar_len_u, int(round(float(s_q) * _RED_DIV))))
                eu = max(su, min(bar_len_u, int(round(float(e_q) * _RED_DIV))))
                if eu > su:
                    if midi >= 60:
                        rh_ev.append((su, eu, midi))
                    else:
                        lh_ev.append((su, eu, midi))

        # Annotate orchestration entry cue above Staff 1 when active instrumentation changes
        if include_cues and active_cues:
            cue_str = "Tutti" if len(active_cues) >= 5 else ", ".join(active_cues[:4])
            if cue_str != prev_cue_sig:
                d_cue = etree.SubElement(m_el, "direction", placement="above")
                dt_c = etree.SubElement(d_cue, "direction-type")
                w_c = etree.SubElement(dt_c, "words")
                w_c.set("font-style", "italic")
                w_c.set("font-size", "8.5")
                w_c.text = cue_str
                etree.SubElement(d_cue, "staff").text = "1"
                prev_cue_sig = cue_str
                cues_added += 1

        # V08: Independent RH & LH breakpoint grids prevent sustained notes in one hand from being chopped by the other
        rh_slices = _build_independent_hand_slices(rh_ev, bar_len_u, is_rh=True)
        lh_slices = _build_independent_hand_slices(lh_ev, bar_len_u, is_rh=False)

        total_rh_chords += sum(1 for rh_p, _ in rh_slices if rh_p)
        rh_notes = _emit_hand_slices(m_el, rh_slices, voice="1", staff="1", prefer_flats=prefer_flats)

        bk = etree.SubElement(m_el, "backup")
        etree.SubElement(bk, "duration").text = str(bar_len_u)

        total_lh_chords += sum(1 for lh_p, _ in lh_slices if lh_p)
        lh_notes = _emit_hand_slices(m_el, lh_slices, voice="2", staff="2", prefer_flats=prefer_flats)

        # V07 + B6-02: Attach master fermata onto last primary (non-<chord/>) note so MuseScore/Sibelius/Dorico all honor it
        if mm.find(".//fermata") is not None:
            target_notes = rh_notes or lh_notes
            if target_notes:
                primary_last = next((n for n in reversed(target_notes) if n.find("chord") is None), target_notes[-1])
                _add_fermata_ordered(primary_last)

        # Copy master right barlines
        for bl in mm.findall("./barline"):
            if bl.get("location", "right") == "right":
                m_el.append(copy.deepcopy(bl))

    if append_to_score:
        out_root = src_root
        pl = out_root.find("./part-list")
        if pl is None:
            # V07: Insert created <part-list> strictly BEFORE the first <part> per MusicXML 4.0 XSD!
            pl = etree.Element("part-list")
            first_part = out_root.find("./part")
            if first_part is not None:
                out_root.insert(list(out_root).index(first_part), pl)
            else:
                out_root.append(pl)
        sp = etree.SubElement(pl, "score-part", id=red_pid)
        etree.SubElement(sp, "part-name").text = part_name
        etree.SubElement(sp, "part-abbreviation").text = "Pno. Red."
        si = etree.SubElement(sp, "score-instrument", id=f"{red_pid}-I1")
        etree.SubElement(si, "instrument-name").text = "Acoustic Grand Piano"
        mi = etree.SubElement(sp, "midi-instrument", id=f"{red_pid}-I1")
        etree.SubElement(mi, "midi-program").text = "1"
        out_root.append(red_part)
    else:
        out_root = etree.Element("score-partwise", version=src_root.get("version", "4.0"))
        for hdr_tag in ("work", "movement-number", "movement-title", "identification", "defaults"):
            el = src_root.find(f"./{hdr_tag}")
            if el is not None:
                c_el = copy.deepcopy(el)
                if hdr_tag == "work":
                    wt = c_el.find("./work-title")
                    if wt is not None and wt.text:
                        wt.text = f"{wt.text.strip()} (Piano Reduction)"
                out_root.append(c_el)
        pl = etree.SubElement(out_root, "part-list")
        sp = etree.SubElement(pl, "score-part", id=red_pid)
        etree.SubElement(sp, "part-name").text = part_name
        etree.SubElement(sp, "part-abbreviation").text = "Pno. Red."
        si = etree.SubElement(sp, "score-instrument", id=f"{red_pid}-I1")
        etree.SubElement(si, "instrument-name").text = "Acoustic Grand Piano"
        mi = etree.SubElement(sp, "midi-instrument", id=f"{red_pid}-I1")
        etree.SubElement(mi, "midi-program").text = "1"
        out_root.append(red_part)

    meta = {
        "append_to_score": append_to_score,
        "reduction_part_id": red_pid,
        "source_parts_count": len(parts),
        "measures_reduced": num_bars,
        "concert_key_fifths": initial_concert_fifths,
        "cues_added": cues_added,
        "rh_events": total_rh_chords,
        "lh_events": total_lh_chords,
    }
    return serialize_musicxml(out_root), meta


# ---------------------------------------------------------------------------
# 3. Daniels' Standard Instrumentation Shorthand, Range Audit & Duration Sheet
# ---------------------------------------------------------------------------

_BEAT_UNIT_QUARTERS: dict[str, float] = {
    "breve": 8.0,
    "whole": 4.0,
    "half": 2.0,
    "quarter": 1.0,
    "eighth": 0.5,
    "16th": 0.25,
    "32nd": 0.125,
}


def _metronome_quarter_bpm(measure: etree._Element) -> float | None:
    """Parse `<metronome><beat-unit>/<beat-unit-dot>/<per-minute>` into quarter-note BPM (V10)."""
    for met in measure.findall("./direction/direction-type/metronome"):
        bu = (met.findtext("beat-unit") or "").strip().lower()
        pm_txt = (met.findtext("per-minute") or "").strip()
        if not bu or not pm_txt or bu not in _BEAT_UNIT_QUARTERS:
            continue
        m_num = re.search(r"(\d+(?:\.\d+)?)", pm_txt)
        if not m_num:
            continue
        pm_val = float(m_num.group(1))
        dots = len(met.findall("./beat-unit-dot"))
        mult = 1.0 + sum(0.5 ** k for k in range(1, dots + 1))
        q_bpm = pm_val * _BEAT_UNIT_QUARTERS[bu] * mult
        if 15.0 <= q_bpm <= 360.0:
            return q_bpm
    return None


def _estimate_score_duration_sec(master_part: etree._Element) -> tuple[float, float]:
    """Integrate bar-by-bar time signatures, `<sound tempo>`, `<metronome>`, repeats & pickup durations (V04/V10)."""
    cur_bpm = 100.0
    initial_bpm: float | None = None
    cur_beats_q = Fraction(4, 1)
    cur_div = 1
    measures = master_part.findall("./measure")
    bar_secs: list[float] = []
    rep_start = 0
    total_sec = 0.0

    for idx, m in enumerate(measures):
        b_q = _measure_beats_fraction(m)
        if b_q is not None and b_q > 0:
            cur_beats_q = b_q
        actual_q, cur_div = _measure_actual_extent_q(m, cur_div)
        is_pickup = actual_q > 0 and (
            m.get("implicit") == "yes" or (m.get("number") or "") == "0" or actual_q < cur_beats_q
        )
        eff_q = actual_q if is_pickup else cur_beats_q

        # Check repeat forward marker
        for rep in m.findall("./barline/repeat"):
            if (rep.get("direction") or "").strip().lower() == "forward":
                rep_start = idx

        # Priority: 1. <sound tempo>, 2. <metronome>, 3. Italian tempo <words>
        found_bpm: float | None = None
        for s in m.findall(".//sound[@tempo]"):
            try:
                val = float((s.get("tempo") or "").strip())
                if 15.0 <= val <= 360.0:
                    found_bpm = val
                    break
            except ValueError:
                pass
        if found_bpm is None:
            found_bpm = _metronome_quarter_bpm(m)
        if found_bpm is None:
            for w in m.findall("./direction/direction-type/words"):
                txt = (w.text or "").strip().lower()
                if not txt:
                    continue
                for pat, bpm_val in _TEMPO_WORD_BPM:
                    if re.search(pat, txt):
                        found_bpm = bpm_val
                        break
                if found_bpm is not None:
                    break
        if found_bpm is not None:
            cur_bpm = found_bpm
            if initial_bpm is None:
                initial_bpm = found_bpm

        sec = float(eff_q) * (60.0 / cur_bpm)
        bar_secs.append(sec)
        total_sec += sec

        # Account for backward repeat sections (e.g. exposition repeat -> add `times - 1` extra passes)
        for rep in m.findall("./barline/repeat"):
            if (rep.get("direction") or "").strip().lower() == "backward":
                try:
                    times = max(2, min(8, int((rep.get("times") or "2").strip())))
                except ValueError:
                    times = 2
                section_sec = sum(bar_secs[rep_start : idx + 1])
                total_sec += section_sec * (times - 1)
                rep_start = idx + 1

    return total_sec, (initial_bpm or 100.0)


def analyze_orchestral_instrumentation(
    xml_bytes: bytes,
    *,
    roster_preset: str = "classical_12_10_8_8_6",
    _root: etree._Element | None = None,
) -> dict:
    """Compute Daniels' standard orchestral shorthand, concert-score-aware range audit & duration estimate (V06/V09/V10)."""
    root = _root if _root is not None else parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("Score contains no <part> elements")

    is_concert_score = root.find("./defaults/concert-score") is not None
    title = (root.findtext("./work/work-title") or root.findtext("./movement-title") or "Untitled Score").strip()
    composer = ""
    for cr in root.findall("./identification/creator"):
        if (cr.get("type") or "").lower() == "composer" and (cr.text or "").strip():
            composer = cr.text.strip()
            break

    preset_info = DESK_ROSTER_PRESETS.get(roster_preset, DESK_ROSTER_PRESETS["classical_12_10_8_8_6"])
    dur_sec, init_bpm = _estimate_score_duration_sec(parts[0])
    dur_min = int(dur_sec // 60)
    dur_rem = int(round(dur_sec % 60))
    if dur_rem == 60:
        dur_min += 1
        dur_rem = 0

    slot_counts: dict[str, int] = {}
    parts_report: list[dict] = []
    range_warnings: list[dict] = []
    total_bars = len(parts[0].findall("./measure"))

    for p in parts:
        pid = p.get("id") or ""
        pname = _get_part_name(root, pid) or pid
        cls = classify_orchestral_instrument(pname)
        slot = cls["daniels_slot"]
        slot_counts[slot] = slot_counts.get(slot, 0) + 1

        max_staves = 1
        for st_el in p.findall(".//attributes/staves"):
            st_txt = (st_el.text or "").strip()
            if st_txt.isdigit():
                max_staves = max(max_staves, int(st_txt))
        for st_el in p.findall(".//note/staff"):
            st_txt = (st_el.text or "").strip()
            if st_txt.isdigit():
                max_staves = max(max_staves, int(st_txt))
        # Per-staff transpose state: (mode["none"|"transpose"|"for_part"], raw_chrom, oct_change) (F07)
        staff_tr_state: dict[str, tuple[str, int, int]] = {
            str(s): ("none", 0, 0) for s in range(1, max_staves + 1)
        }
        cur_clef_oct_by_staff: dict[str, int] = {}
        cur_clef_sign_by_staff: dict[str, str] = {}
        w_pitches: list[int] = []
        c_pitches: list[int] = []
        low_warn = False
        high_warn = False
        display_min_floor = cls["written_min"]
        seen_max_ceils: list[int] = []
        active_bars = 0
        ms = p.findall("./measure")
        for m in ms:
            bar_has_note = False
            for ch in m:
                if ch.tag == "attributes":
                    for tr_el in ch.findall("./transpose"):
                        tr_total, _d, tr_oct = _read_transpose_tuple(tr_el)
                        tr_raw = tr_total - 12 * tr_oct
                        t_num = (tr_el.get("number") or "").strip()
                        targets = [t_num] if t_num else list(staff_tr_state.keys())
                        for st_k in targets:
                            staff_tr_state[st_k] = ("transpose", tr_raw, tr_oct)
                    for fp_el in ch.findall("./for-part"):
                        fp_tr = fp_el.find("./part-transpose")
                        if fp_tr is None:
                            continue
                        fp_total, _df, fp_oct = _read_transpose_tuple(fp_tr)
                        fp_raw = fp_total - 12 * fp_oct
                        fp_num = (fp_el.get("number") or "").strip()
                        targets = [fp_num] if fp_num else list(staff_tr_state.keys())
                        for st_k in targets:
                            staff_tr_state[st_k] = ("for_part", fp_raw, fp_oct)
                    for c_el in ch.findall("./clef"):
                        c_num = (c_el.get("number") or "1").strip()
                        c_sign = (c_el.findtext("sign") or "G").strip().upper()
                        cur_clef_sign_by_staff[c_num] = c_sign
                        oct_txt = (c_el.findtext("clef-octave-change") or "0").strip()
                        try:
                            cur_clef_oct_by_staff[c_num] = int(oct_txt)
                        except ValueError:
                            cur_clef_oct_by_staff[c_num] = 0
                    continue
                if ch.tag != "note":
                    continue
                # V06: Skip cue notes, rests, unpitched percussion
                if (
                    ch.find("cue") is not None
                    or ch.find("rest") is not None
                    or ch.find("unpitched") is not None
                ):
                    continue
                nm = _note_midi(ch)
                if nm is not None:
                    bar_has_note = True
                    sk = (ch.findtext("staff") or "1").strip()
                    tr_mode, raw_chrom, oct_c = staff_tr_state.get(sk, ("none", 0, 0))
                    total_tr = raw_chrom + 12 * oct_c
                    if tr_mode == "for_part":
                        # V09/R02: <for-part><part-transpose> marks concert-pitch XML; written pitch subtracts part-transpose!
                        c_midi = nm
                        w_midi = nm - total_tr
                        active_tr = total_tr
                    elif tr_mode == "transpose" and total_tr != 0:
                        if is_concert_score and raw_chrom != 0:
                            # F07: MusicXML 3.1 <concert-score/> with non-octave <transpose>: XML pitch is already concert sounding!
                            c_midi = nm
                            w_midi = nm - total_tr
                            active_tr = total_tr
                        else:
                            # R02: Normal transposed score OR pure-octave shift in <concert-score/> (Contrabass/Piccolo/Celesta)
                            w_midi = nm
                            c_midi = nm + total_tr
                            active_tr = total_tr
                    elif cls["cue"] in ("Cb.", "Picc.", "Cbn.", "Cel."):
                        # MusicXML 4.0 <clef-octave-change> on octave-transposing instruments lacking <transpose>
                        # (e.g. Contrabass F/4/-1): XML <pitch> is sounding while staff display shifts by -clef_oct octaves.
                        # Never leak Staff 1's clef onto Staff 2 or shift non-transposing voices (e.g. Tenor G/2/-1)!
                        clef_oct = cur_clef_oct_by_staff.get(sk, 0)
                        c_midi = nm
                        w_midi = nm - clef_oct * 12
                        active_tr = clef_oct * 12
                    else:
                        w_midi = nm
                        c_midi = nm
                        active_tr = 0
                    w_pitches.append(w_midi)
                    c_pitches.append(c_midi)
                    # B04 + beta5 + F07: Evaluate note-level written floor & ceiling using ACTIVE clef & ACTIVE transposition
                    note_min = cls["written_min"]
                    note_max = cls["written_max"]
                    if cls["cue"] == "B.Cl." and cur_clef_sign_by_staff.get(sk, "G") == "F":
                        note_min = 36
                    if cls["cue"] == "Ob.d'a." and active_tr == 0:
                        note_min = 55  # Untransposed concert-pitch Baroque Oboe d'amore sounds G3 (55)..E6 (88)
                        note_max = 88
                    if cls["cue"] == "Tpt." and active_tr > 0:
                        note_min = min(note_min, max(46, 52 - active_tr))
                    if note_min < display_min_floor:
                        display_min_floor = note_min
                    seen_max_ceils.append(note_max)
                    if w_midi < note_min:
                        low_warn = True
                    is_str_harm = cls["family"] == "strings" and ch.find("./notations/technical/harmonic") is not None
                    eff_max = note_max + 12 if is_str_harm else note_max
                    if w_midi > eff_max:
                        high_warn = True
            if bar_has_note:
                active_bars += 1

        w_min = min(w_pitches) if w_pitches else None
        w_max = max(w_pitches) if w_pitches else None
        c_min = min(c_pitches) if c_pitches else None
        c_max = max(c_pitches) if c_pitches else None
        display_max_ceil = max(seen_max_ceils) if seen_max_ceils else cls["written_max"]

        if low_warn or high_warn:
            range_warnings.append(
                {
                    "part_id": pid,
                    "part_name": pname,
                    "written_range": f"{_midi_to_label(w_min)}-{_midi_to_label(w_max)}",
                    "standard_range": f"{_midi_to_label(display_min_floor)}-{_midi_to_label(display_max_ceil)}",
                    "below_standard": low_warn,
                    "above_standard": high_warn,
                }
            )

        parts_report.append(
            {
                "part_id": pid,
                "part_name": pname,
                "family": cls["family"],
                "cue": cls["cue"],
                "note_count": len(w_pitches),
                "active_bars": active_bars,
                "total_bars": len(ms),
                "written_low": _midi_to_label(w_min) if w_min is not None else "--",
                "written_high": _midi_to_label(w_max) if w_max is not None else "--",
                "concert_low": _midi_to_label(c_min) if c_min is not None else "--",
                "concert_high": _midi_to_label(c_max) if c_max is not None else "--",
                "range_ok": not (low_warn or high_warn),
            }
        )

    ww_nums = [slot_counts.get(k, 0) for k in ("fl", "ob", "cl", "bn")]
    br_nums = [slot_counts.get(k, 0) for k in ("hn", "tpt", "tbn", "tba")]
    sections: list[str] = []
    if any(ww_nums):
        sections.append(".".join(str(x) for x in ww_nums))
    if any(br_nums):
        sections.append(".".join(str(x) for x in br_nums))

    perc_tokens: list[str] = []
    if slot_counts.get("timp", 0):
        perc_tokens.append("Timp.")
    if slot_counts.get("perc", 0):
        perc_tokens.append(f"{slot_counts['perc']} Perc." if slot_counts["perc"] > 1 else "Perc.")
    if perc_tokens:
        sections.append(", ".join(perc_tokens))

    color_tokens: list[str] = []
    if slot_counts.get("hp", 0):
        color_tokens.append(f"{slot_counts['hp']} Hp." if slot_counts["hp"] > 1 else "Hp.")
    if slot_counts.get("kbd", 0):
        color_tokens.append(f"{slot_counts['kbd']} Kbd." if slot_counts["kbd"] > 1 else "Pno./Kbd.")
    if slot_counts.get("plk", 0):
        color_tokens.append(f"{slot_counts['plk']} Plk." if slot_counts["plk"] > 1 else "Plk.")
    if slot_counts.get("sax", 0):
        color_tokens.append(f"{slot_counts['sax']} Sax.")
    if color_tokens:
        sections.append(", ".join(color_tokens))

    if slot_counts.get("solo", 0):
        sections.append(f"{slot_counts['solo']} Solo")
    if slot_counts.get("voice", 0):
        sections.append(f"{slot_counts['voice']} Voc.")

    str_slots = ("vln1", "vln2", "vln_picc", "vla", "vc", "vc_picc", "cb")
    if any(slot_counts.get(k, 0) for k in str_slots):
        if roster_preset == "romantic_16_14_12_10_8":
            sections.append("Str. (16-14-12-10-8)")
        elif roster_preset == "classical_12_10_8_8_6":
            sections.append("Str. (12-10-8-8-6)")
        else:
            sections.append("Str.")

    daniels_shorthand = " — ".join(sections) if sections else f"{len(parts)} Parts"

    return {
        "title": title,
        "composer": composer,
        "parts_count": len(parts),
        "measures_count": total_bars,
        "daniels_shorthand": daniels_shorthand,
        "roster_preset": preset_info["code"],
        "estimated_duration_sec": round(dur_sec, 1),
        "estimated_duration_label": f"{dur_min}'{dur_rem:02d}\"",
        "initial_bpm": round(init_bpm, 1),
        "range_warnings_count": len(range_warnings),
        "range_warnings": range_warnings,
        "parts": parts_report,
        "summary_zh": (
            f"编制：{daniels_shorthand} · 共 {len(parts)} 声部 / {total_bars} 小节 · "
            f"预估时长 {dur_min}'{dur_rem:02d}\" · 音域越界预警 {len(range_warnings)} 处"
        ),
        "summary_en": (
            f"Instrumentation: {daniels_shorthand} · {len(parts)} parts / {total_bars} bars · "
            f"Est. duration {dur_min}'{dur_rem:02d}\" · {len(range_warnings)} range warning(s)"
        ),
    }


def _new_report_page(doc: fitz.Document, w: float, h: float) -> fitz.Page:
    page = doc.new_page(width=w, height=h)
    page.draw_rect(fitz.Rect(0, 0, w, h), fill=(0.985, 0.976, 0.957), color=None)
    page.draw_rect(fitz.Rect(28, 28, w - 28, h - 28), color=(0.54, 0.14, 0.18), width=1.1)
    return page


def _insert_fitted_textbox(
    page: fitz.Page,
    rect: fitz.Rect,
    text: str,
    *,
    fontname: str,
    start_size: float,
    min_size: float,
    color: tuple[float, float, float],
) -> float:
    """Insert text into `rect`, shrinking font down to `min_size` until PyMuPDF returns `rc >= 0` (V11)."""
    fs = start_size
    while fs >= min_size:
        # Probe on a scratch measure by checking textbox fit; draw once it fits
        rc = page.insert_textbox(rect, text, fontsize=fs, fontname=fontname, color=color, overlay=True)
        if rc >= 0:
            return rc
        # Undo failed clip? PyMuPDF inserts nothing when rc < 0!
        fs -= 1.0
    # Final fallback with expanded bottom height so text is NEVER silently dropped
    exp_rect = fitz.Rect(rect.x0, rect.y0, rect.x1, rect.y1 + 40.0)
    return page.insert_textbox(exp_rect, text, fontsize=min_size, fontname=fontname, color=color)


def _fit_text_to_width(text: str, *, fontname: str, fontsize: float, max_width: float) -> str:
    """Truncate `text` cleanly using PyMuPDF's exact glyph metrics so CJK/Latin columns never collide (V11)."""
    if fitz.get_text_length(text, fontname=fontname, fontsize=fontsize) <= max_width:
        return text
    ell = "..."
    lo, hi = 0, len(text)
    best = ell
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = text[:mid].rstrip() + ell
        if fitz.get_text_length(cand, fontname=fontname, fontsize=fontsize) <= max_width:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def build_instrumentation_report_pdf(
    xml_bytes: bytes,
    *,
    roster_preset: str = "classical_12_10_8_8_6",
) -> tuple[bytes, dict]:
    """Render a CJK-capable Urtext Librarian Instrumentation, Range Audit & Timing Sheet PDF (V11)."""
    info = analyze_orchestral_instrumentation(xml_bytes, roster_preset=roster_preset)
    doc = fitz.open()
    w, h = 595.0, 842.0  # A4 portrait
    page = _new_report_page(doc, w, h)

    t_font = _pdf_font(info["title"] + info["composer"])
    page.insert_textbox(
        fitz.Rect(48, 44, w - 48, 64),
        "GRACEFUL MELODY · ORCHESTRAL INSTRUMENTATION & RANGE AUDIT SHEET",
        fontsize=9,
        fontname="helv",
        color=(0.54, 0.14, 0.18),
    )
    _insert_fitted_textbox(
        page,
        fitz.Rect(48, 66, w - 48, 108),
        _xml_safe_text(info["title"]),
        fontname=t_font,
        start_size=20.0,
        min_size=11.0,
        color=(0.12, 0.11, 0.10),
    )
    sub = f"{info['composer']}  |  {info['measures_count']} bars  |  Est. Duration {info['estimated_duration_label']} (@ {info['initial_bpm']:.0f} BPM)"
    _insert_fitted_textbox(
        page,
        fitz.Rect(48, 108, w - 48, 144),
        _xml_safe_text(sub.strip(" |")),
        fontname=_pdf_font(sub),
        start_size=10.0,
        min_size=8.0,
        color=(0.30, 0.28, 0.26),
    )

    # V11: Dynamic height & font-fit Daniels banner box (ASCII "--" safe for helv, never clipped/blanked!)
    daniels_pdf = f"Daniels Shorthand:  {info['daniels_shorthand'].replace('—', '--')}"
    banner_fs = 11.5
    banner_inner_w = (w - 58.0) - 58.0
    est_lines = max(1, int(fitz.get_text_length(daniels_pdf, fontname="helv", fontsize=banner_fs) // max(1.0, banner_inner_w)) + 1)
    banner_h = max(38.0, 14.0 + est_lines * (banner_fs * 1.45))
    banner_top = 148.0
    banner_bot = banner_top + banner_h
    page.draw_rect(fitz.Rect(48, banner_top, w - 48, banner_bot), fill=(0.95, 0.92, 0.88), color=(0.54, 0.14, 0.18), width=0.8)
    _insert_fitted_textbox(
        page,
        fitz.Rect(58, banner_top + 6, w - 58, banner_bot - 4),
        daniels_pdf,
        fontname="helv",
        start_size=banner_fs,
        min_size=7.5,
        color=(0.15, 0.12, 0.11),
    )

    # Paginated part range table using explicit x-columns & width-measured names
    cols = (48.0, 212.0, 292.0, 366.0, 442.0, 504.0)
    y = banner_bot + 22.0
    for cx, hdr in zip(cols, ("Part", "Family", "Written", "Concert", "Active", "Range")):
        page.insert_text((cx, y), hdr, fontsize=9.2, fontname="helv", color=(0.54, 0.14, 0.18))
    y += 14
    page.draw_line(fitz.Point(48, y - 5), fitz.Point(w - 48, y - 5), color=(0.76, 0.72, 0.66), width=0.6)

    for pr in info["parts"]:
        if y > h - 68:
            page = _new_report_page(doc, w, h)
            y = 58.0
        raw_pname = _xml_safe_text(pr["part_name"])
        p_font = _pdf_font(raw_pname)
        pname = _fit_text_to_width(raw_pname, fontname=p_font, fontsize=9.0, max_width=156.0)
        wr = "--" if pr["written_low"] in ("--", "—") else f"{pr['written_low']}-{pr['written_high']}"
        cr = "--" if pr["concert_low"] in ("--", "—") else f"{pr['concert_low']}-{pr['concert_high']}"
        act = f"{pr['active_bars']}/{pr['total_bars']}"
        flag = "OK" if pr["range_ok"] else "WARN"
        color = (0.14, 0.13, 0.12) if pr["range_ok"] else (0.72, 0.12, 0.14)
        page.insert_text((cols[0], y), pname, fontsize=9.0, fontname=p_font, color=color)
        for cx, val in zip(cols[1:], (pr["family"], wr, cr, act, flag)):
            page.insert_text((cx, y), val, fontsize=9.0, fontname="helv", color=color)
        y += 15.5

    if info["range_warnings"]:
        y += 10
        if y > h - 90:
            page = _new_report_page(doc, w, h)
            y = 58.0
        page.insert_text((48, y), "RANGE AUDIT WARNINGS:", fontsize=10.5, fontname="helv", color=(0.72, 0.12, 0.14))
        y += 12
        for rw in info["range_warnings"]:
            wr_s = rw["written_range"].replace("–", "-").replace("—", "-")
            sr_s = rw["standard_range"].replace("–", "-").replace("—", "-")
            wtxt = _xml_safe_text(f"- {rw['part_name']} ({rw['part_id']}): written {wr_s} exceeds standard {sr_s}")
            wfont = _pdf_font(wtxt)
            w_avail = (w - 48.0) - 52.0
            n_lines = max(1, int(fitz.get_text_length(wtxt, fontname=wfont, fontsize=9.2) // max(1.0, w_avail)) + 1)
            box_h = max(16.0, n_lines * 13.5 + 3.0)
            if y + box_h > h - 42:
                page = _new_report_page(doc, w, h)
                y = 54.0
            _insert_fitted_textbox(
                page,
                fitz.Rect(52, y, w - 48, y + box_h),
                wtxt,
                fontname=wfont,
                start_size=9.2,
                min_size=7.5,
                color=(0.54, 0.14, 0.18),
            )
            y += box_h + 2.0

    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes, info
