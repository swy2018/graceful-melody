"""Realistic orchestral MusicXML fixtures modeled on classical symphony repertoire."""

from __future__ import annotations

from lxml import etree

from symscore.ops import serialize_musicxml


def _make_note(
    step: str | None,
    octave: int | None,
    duration: int,
    note_type: str,
    *,
    alter: int = 0,
    voice: str = "1",
    chord: bool = False,
    cue: bool = False,
    tie: str | None = None,
    bow: str | None = None,
    notehead: str | None = None,
    whole_measure_rest: bool = False,
) -> etree._Element:
    n = etree.Element("note")
    if cue:
        etree.SubElement(n, "cue")
    if chord:
        etree.SubElement(n, "chord")
    if step is None:
        r = etree.SubElement(n, "rest")
        if whole_measure_rest:
            r.set("measure", "yes")
    else:
        p = etree.SubElement(n, "pitch")
        etree.SubElement(p, "step").text = step
        if alter != 0:
            etree.SubElement(p, "alter").text = str(alter)
        etree.SubElement(p, "octave").text = str(octave)
    etree.SubElement(n, "duration").text = str(duration)
    if tie:
        etree.SubElement(n, "tie", type=tie)
    etree.SubElement(n, "voice").text = voice
    etree.SubElement(n, "type").text = note_type
    if notehead:
        etree.SubElement(n, "notehead").text = notehead
    if bow or tie:
        notations = etree.SubElement(n, "notations")
        if tie:
            etree.SubElement(notations, "tied", type=tie)
        if bow:
            tech = etree.SubElement(notations, "technical")
            etree.SubElement(tech, bow)
    return n


def build_orchestral_full_score() -> bytes:
    """4-bar orchestral mini-score: Horn in F, Timpani, Percussion, Violin I (with tempo+Rehearsal A), Violin II (divisi bar 2 + 2-bar rest bars 3-4)."""
    root = etree.Element("score-partwise", version="4.0")
    work = etree.SubElement(root, "work")
    etree.SubElement(work, "work-title").text = "Symphony Test Suite"

    pl = etree.SubElement(root, "part-list")
    part_specs = [
        ("P1", "Horn in F", 1, "G", "2", -7, -4),
        ("P2", "Timpani", 0, "F", "4", 0, 0),
        ("P3", "Percussion", 0, "percussion", "2", 0, 0),
        ("P4", "Violin I", 0, "G", "2", 0, 0),
        ("P5", "Violin II", 0, "G", "2", 0, 0),
    ]
    for pid, pname, *_ in part_specs:
        sp = etree.SubElement(pl, "score-part", id=pid)
        etree.SubElement(sp, "part-name").text = pname

    for pid, pname, fifths, clef_sign, clef_line, tr_chrom, tr_diat in part_specs:
        part = etree.SubElement(root, "part", id=pid)
        for mnum in range(1, 5):
            m = etree.SubElement(part, "measure", number=str(mnum))
            if mnum == 1:
                attr = etree.SubElement(m, "attributes")
                etree.SubElement(attr, "divisions").text = "2"
                k = etree.SubElement(attr, "key")
                etree.SubElement(k, "fifths").text = str(fifths)
                t = etree.SubElement(attr, "time")
                etree.SubElement(t, "beats").text = "4"
                etree.SubElement(t, "beat-type").text = "4"
                c = etree.SubElement(attr, "clef")
                etree.SubElement(c, "sign").text = clef_sign
                etree.SubElement(c, "line").text = clef_line
                if tr_chrom != 0:
                    tr = etree.SubElement(attr, "transpose")
                    etree.SubElement(tr, "diatonic").text = str(tr_diat)
                    etree.SubElement(tr, "chromatic").text = str(tr_chrom)

            # Put global Tempo (bar 1) and Rehearsal A (bar 3) ONLY on top part (P1)
            if pid == "P1" and mnum == 1:
                d = etree.SubElement(m, "direction")
                dt = etree.SubElement(d, "direction-type")
                etree.SubElement(dt, "words").text = "Allegro con brio"
                etree.SubElement(d, "sound", tempo="120")
            if pid == "P1" and mnum == 3:
                d = etree.SubElement(m, "direction")
                dt = etree.SubElement(d, "direction-type")
                etree.SubElement(dt, "rehearsal").text = "A"

            if pid == "P1":
                # Horn in F: written G4 (sounds C4) in bar 1, then rests bars 2-4 (rehearsal A splits rest at bar 3!)
                if mnum == 1:
                    m.append(_make_note("G", 4, 8, "whole"))
                else:
                    m.append(_make_note(None, None, 8, "whole", whole_measure_rest=True))
            elif pid == "P2":
                # Timpani C3 & G2
                m.append(_make_note("C", 3, 4, "half"))
                m.append(_make_note("G", 2, 4, "half"))
            elif pid == "P3":
                # Unpitched snare drum
                n = etree.Element("note")
                up = etree.SubElement(n, "unpitched")
                etree.SubElement(up, "display-step").text = "C"
                etree.SubElement(up, "display-octave").text = "5"
                etree.SubElement(n, "duration").text = "8"
                etree.SubElement(n, "voice").text = "1"
                etree.SubElement(n, "type").text = "whole"
                m.append(n)
            elif pid == "P4":
                # Violin I: multilingual markings + bowing + artificial harmonic in bar 4
                if mnum == 1:
                    d = etree.SubElement(m, "direction")
                    dt = etree.SubElement(d, "direction-type")
                    etree.SubElement(dt, "words").text = "mit Dämpfer"
                    m.append(_make_note("G", 4, 4, "half", bow="down-bow"))
                    m.append(_make_note("E", 5, 4, "half", bow="up-bow"))
                elif mnum == 2:
                    d = etree.SubElement(m, "direction")
                    dt = etree.SubElement(d, "direction-type")
                    etree.SubElement(dt, "words").text = "am Steg"
                    m.append(_make_note("C", 5, 4, "half"))
                    m.append(_make_note("D", 5, 4, "half"))
                elif mnum == 3:
                    m.append(_make_note("E", 5, 8, "whole"))
                else:
                    # Artificial harmonic: stopped G4 + diamond C5 (P4 above)
                    m.append(_make_note("G", 4, 8, "whole"))
                    m.append(_make_note("C", 5, 8, "whole", chord=True, notehead="diamond"))
            elif pid == "P5":
                # Violin II: bar 1 unison, bar 2 divisi (2 voices), bars 3-4 consecutive rests
                if mnum == 1:
                    m.append(_make_note("E", 4, 8, "whole"))
                elif mnum == 2:
                    d = etree.SubElement(m, "direction")
                    dt = etree.SubElement(d, "direction-type")
                    etree.SubElement(dt, "words").text = "div."
                    m.append(_make_note("G", 4, 8, "whole", voice="1"))
                    bkp = etree.SubElement(m, "backup")
                    etree.SubElement(bkp, "duration").text = "8"
                    m.append(_make_note("E", 4, 8, "whole", voice="2"))
                else:
                    m.append(_make_note(None, None, 8, "whole", whole_measure_rest=True))

    return serialize_musicxml(root)


def build_violin_part_with_cues(part_name: str = "Violin I") -> bytes:
    """Single part with Flute cue notes in bar 1 (modeled directly on Beethoven Sym 1 V1.pdf!)."""
    root = etree.Element("score-partwise", version="4.0")
    pl = etree.SubElement(root, "part-list")
    sp = etree.SubElement(pl, "score-part", id="P1")
    etree.SubElement(sp, "part-name").text = part_name
    part = etree.SubElement(root, "part", id="P1")

    for mnum in range(1, 5):
        m = etree.SubElement(part, "measure", number=str(mnum))
        if mnum == 1:
            attr = etree.SubElement(m, "attributes")
            etree.SubElement(attr, "divisions").text = "2"
            k = etree.SubElement(attr, "key")
            etree.SubElement(k, "fifths").text = "0"
            t = etree.SubElement(attr, "time")
            etree.SubElement(t, "beats").text = "4"
            etree.SubElement(t, "beat-type").text = "4"
            c = etree.SubElement(attr, "clef")
            etree.SubElement(c, "sign").text = "G"
            etree.SubElement(c, "line").text = "2"
            # Cue label "Fl." + cue notes in voice 2 overlapping Violin I rest in voice 1
            d = etree.SubElement(m, "direction")
            dt = etree.SubElement(d, "direction-type")
            etree.SubElement(dt, "words").text = "Fl."
            m.append(_make_note(None, None, 8, "whole", voice="1", whole_measure_rest=True))
            bkp = etree.SubElement(m, "backup")
            etree.SubElement(bkp, "duration").text = "8"
            m.append(_make_note("C", 6, 4, "half", voice="2", cue=True))
            m.append(_make_note("B", 5, 4, "half", voice="2", cue=True))
        else:
            m.append(_make_note("G", 4, 4, "half"))
            m.append(_make_note("A", 4, 4, "half"))
    return serialize_musicxml(root)


def build_pickup_and_cadenza_score() -> bytes:
    """Score with 1-beat anacrusis pickup, normal bar, cadenza bar (10 quarters in 4/4), and 3-beat complementary final bar."""
    root = etree.Element("score-partwise", version="4.0")
    pl = etree.SubElement(root, "part-list")
    sp = etree.SubElement(pl, "score-part", id="P1")
    etree.SubElement(sp, "part-name").text = "Violin I"
    part = etree.SubElement(root, "part", id="P1")

    # Measure 0 (implicit pickup, 1 quarter)
    m0 = etree.SubElement(part, "measure", number="0", implicit="yes")
    attr = etree.SubElement(m0, "attributes")
    etree.SubElement(attr, "divisions").text = "1"
    etree.SubElement(etree.SubElement(attr, "key"), "fifths").text = "0"
    t = etree.SubElement(attr, "time")
    etree.SubElement(t, "beats").text = "4"
    etree.SubElement(t, "beat-type").text = "4"
    m0.append(_make_note("G", 4, 1, "quarter"))

    # Measure 1 (normal 4/4)
    m1 = etree.SubElement(part, "measure", number="1")
    for s in ("C", "D", "E", "F"):
        m1.append(_make_note(s, 5, 1, "quarter"))

    # Measure 2 (cadenza with 7 quarters)
    m2 = etree.SubElement(part, "measure", number="2")
    d = etree.SubElement(m2, "direction")
    etree.SubElement(etree.SubElement(d, "direction-type"), "words").text = "Cadenza"
    for s in ("G", "A", "B", "C", "D", "E", "G"):
        m2.append(_make_note(s, 5, 1, "quarter"))

    # Measure 3 (complementary final bar: 3 quarters)
    m3 = etree.SubElement(part, "measure", number="3")
    m3.append(_make_note("C", 5, 3, "half"))

    return serialize_musicxml(root)
