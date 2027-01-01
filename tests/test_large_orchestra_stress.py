"""Full 30-part x 200-measure symphony orchestra stress & benchmark test."""

from __future__ import annotations

import json
import os
import subprocess
import time
import tracemalloc
from pathlib import Path

import pymupdf
import pytest
from lxml import etree as ET

from symscore.editor import delete_measure, insert_measure
from symscore.musescore import convert_with_musescore, find_musescore
from symscore.ops import condense_divisi_parts, merge_parts, serialize_musicxml, split_score
from symscore.render import export_musicxml_to_pdf
from symscore.validator import validate_musicxml

ORCHESTRA_30_PARTS = [
    ("P1", "Piccolo", 0, "G", "2", 12, 7, 1, True),
    ("P2", "Flute 1", 0, "G", "2", 0, 0, 1, True),
    ("P3", "Flute 2", 0, "G", "2", 0, 0, 1, True),
    ("P4", "Oboe 1", 0, "G", "2", 0, 0, 1, True),
    ("P5", "Oboe 2", 0, "G", "2", 0, 0, 1, True),
    ("P6", "English Horn in F", 1, "G", "2", -7, -4, 1, True),
    ("P7", "Clarinet in Bb 1", 2, "G", "2", -2, -1, 1, True),
    ("P8", "Clarinet in Bb 2", 2, "G", "2", -2, -1, 1, True),
    ("P9", "Bass Clarinet in Bb", 2, "G", "2", -14, -8, 1, True),
    ("P10", "Bassoon 1", 0, "F", "4", 0, 0, 1, True),
    ("P11", "Bassoon 2", 0, "F", "4", 0, 0, 1, True),
    ("P12", "Contrabassoon", 0, "F", "4", -12, -7, 1, True),
    ("P13", "Horn in F 1", 1, "G", "2", -7, -4, 1, True),
    ("P14", "Horn in F 2", 1, "G", "2", -7, -4, 1, True),
    ("P15", "Horn in F 3", 1, "G", "2", -7, -4, 1, True),
    ("P16", "Horn in F 4", 1, "G", "2", -7, -4, 1, True),
    ("P17", "Trumpet in Bb 1", 2, "G", "2", -2, -1, 1, True),
    ("P18", "Trumpet in Bb 2", 2, "G", "2", -2, -1, 1, True),
    ("P19", "Trumpet in Bb 3", 2, "G", "2", -2, -1, 1, True),
    ("P20", "Trombone 1", 0, "F", "4", 0, 0, 1, True),
    ("P21", "Trombone 2", 0, "F", "4", 0, 0, 1, True),
    ("P22", "Bass Trombone", 0, "F", "4", 0, 0, 1, True),
    ("P23", "Tuba", 0, "F", "4", 0, 0, 1, True),
    ("P24", "Timpani", 0, "F", "4", 0, 0, 1, True),
    ("P25", "Snare Drum", 0, "percussion", "2", 0, 0, 1, False),
    ("P26", "Harp", 0, "G", "2", 0, 0, 2, True),
    ("P27", "Violin I", 0, "G", "2", 0, 0, 1, True),
    ("P28", "Violin II", 0, "G", "2", 0, 0, 1, True),
    ("P29", "Viola", 0, "C", "3", 0, 0, 1, True),
    ("P30", "Cello", 0, "F", "4", 0, 0, 1, True),
]


def build_30_part_symphony(n_bars: int = 200) -> bytes:
    """Build a 30-part x 200-bar symphony score (6,000 measures) with meter/tempo changes, rehearsals & rests."""
    root = ET.Element("score-partwise", version="4.0")
    ET.SubElement(ET.SubElement(root, "work"), "work-title").text = "Symphony No. 99 (30-Part Stress Benchmark)"
    pl = ET.SubElement(root, "part-list")
    for pid, pname, *_ in ORCHESTRA_30_PARTS:
        sp = ET.SubElement(pl, "score-part", id=pid)
        ET.SubElement(sp, "part-name").text = pname

    steps = "CDEFGAB"
    for p_idx, (pid, pname, fifths, csign, cline, tr_c, tr_d, staves, pitched) in enumerate(ORCHESTRA_30_PARTS):
        part = ET.SubElement(root, "part", id=pid)
        for mnum in range(1, n_bars + 1):
            m = ET.SubElement(part, "measure", number=str(mnum))
            # Meter changes: bars 1-80 = 4/4 (dur=8), bars 81-140 = 3/4 (dur=6), bars 141-200 = 4/4 (dur=8)
            beats = 3 if 81 <= mnum <= 140 else 4
            dur = beats * 2
            if mnum == 1:
                attr = ET.SubElement(m, "attributes")
                ET.SubElement(attr, "divisions").text = "2"
                ET.SubElement(ET.SubElement(attr, "key"), "fifths").text = str(fifths)
                tm = ET.SubElement(attr, "time")
                ET.SubElement(tm, "beats").text = "4"
                ET.SubElement(tm, "beat-type").text = "4"
                if staves == 2:
                    ET.SubElement(attr, "staves").text = "2"
                    c1 = ET.SubElement(attr, "clef", number="1")
                    ET.SubElement(c1, "sign").text = "G"
                    ET.SubElement(c1, "line").text = "2"
                    c2 = ET.SubElement(attr, "clef", number="2")
                    ET.SubElement(c2, "sign").text = "F"
                    ET.SubElement(c2, "line").text = "4"
                else:
                    cl = ET.SubElement(attr, "clef")
                    ET.SubElement(cl, "sign").text = csign
                    ET.SubElement(cl, "line").text = cline
                if tr_c != 0:
                    tr = ET.SubElement(attr, "transpose")
                    ET.SubElement(tr, "diatonic").text = str(tr_d)
                    ET.SubElement(tr, "chromatic").text = str(tr_c)
            elif mnum in (81, 141):
                attr = ET.SubElement(m, "attributes")
                tm = ET.SubElement(attr, "time")
                ET.SubElement(tm, "beats").text = str(beats)
                ET.SubElement(tm, "beat-type").text = "4"

            # Global tempo & rehearsal marks on top part
            if p_idx == 0:
                if mnum == 1:
                    d = ET.SubElement(m, "direction", placement="above")
                    ET.SubElement(ET.SubElement(d, "direction-type"), "words").text = "Allegro maestoso"
                    ET.SubElement(d, "sound", tempo="112")
                elif mnum == 81:
                    d = ET.SubElement(m, "direction", placement="above")
                    ET.SubElement(ET.SubElement(d, "direction-type"), "words").text = "Adagio"
                    ET.SubElement(d, "sound", tempo="54")
                elif mnum == 141:
                    d = ET.SubElement(m, "direction", placement="above")
                    ET.SubElement(ET.SubElement(d, "direction-type"), "words").text = "Presto"
                    ET.SubElement(d, "sound", tempo="176")
                if mnum in (25, 50, 81, 110, 141, 175):
                    lbl = {25: "A", 50: "B", 81: "C", 110: "D", 141: "E", 175: "F"}[mnum]
                    d = ET.SubElement(m, "direction", placement="above")
                    ET.SubElement(ET.SubElement(d, "direction-type"), "rehearsal").text = lbl

            # Rest windows near bars 35-38, 106-110, 170-174 for page-turn & multirest validation
            is_rest = (35 <= mnum <= 38) or (106 <= mnum <= 109) or (170 <= mnum <= 173)
            if staves == 2:
                for st_no in ("1", "2"):
                    if st_no == "2":
                        bk = ET.SubElement(m, "backup")
                        ET.SubElement(bk, "duration").text = str(dur)
                    n = ET.SubElement(m, "note")
                    if is_rest:
                        ET.SubElement(n, "rest", measure="yes")
                    else:
                        p = ET.SubElement(n, "pitch")
                        ET.SubElement(p, "step").text = steps[(mnum + int(st_no)) % 7]
                        ET.SubElement(p, "octave").text = "4" if st_no == "1" else "3"
                    ET.SubElement(n, "duration").text = str(dur)
                    ET.SubElement(n, "voice").text = "1" if st_no == "1" else "5"
                    ET.SubElement(n, "type").text = "whole" if beats == 4 else "half"
                    if beats == 3 and not is_rest:
                        ET.SubElement(n, "dot")
                    ET.SubElement(n, "staff").text = st_no
            else:
                n = ET.SubElement(m, "note")
                if is_rest:
                    ET.SubElement(n, "rest", measure="yes")
                elif not pitched:
                    up = ET.SubElement(n, "unpitched")
                    ET.SubElement(up, "display-step").text = "C"
                    ET.SubElement(up, "display-octave").text = "5"
                else:
                    p = ET.SubElement(n, "pitch")
                    ET.SubElement(p, "step").text = steps[(mnum + p_idx) % 7]
                    ET.SubElement(p, "octave").text = "3" if csign == "F" else "4"
                ET.SubElement(n, "duration").text = str(dur)
                ET.SubElement(n, "voice").text = "1"
                ET.SubElement(n, "type").text = "whole" if beats == 4 else "half"
                if beats == 3 and not is_rest:
                    ET.SubElement(n, "dot")
    return serialize_musicxml(root)


def test_30_part_200_bar_symphony_end_to_end_stress_benchmark(tmp_path: Path):
    tracemalloc.start()
    t0 = time.perf_counter()
    symphony = build_30_part_symphony(200)
    xml_path = tmp_path / "symphony_30p_200m.musicxml"
    xml_path.write_bytes(symphony)

    # 1. Python + Rust validation on 30 parts x 200 bars (6,000 measures)
    t_val = time.perf_counter()
    rep = validate_musicxml(symphony)
    py_val_s = time.perf_counter() - t_val
    assert rep.valid and rep.error_count == 0
    assert len(rep.part_summaries) == 30 and all(p.measure_count == 200 for p in rep.part_summaries)

    rs_exe = Path(__file__).resolve().parents[1] / "rust_core" / "target" / "release" / "symscore_rs.exe"
    rs_val_ms = 0.0
    if rs_exe.is_file():
        t_rs = time.perf_counter()
        out = json.loads(subprocess.check_output([str(rs_exe), "validate", str(xml_path)], text=True))
        rs_val_ms = (time.perf_counter() - t_rs) * 1000.0
        assert out["ok"] is True and out["error_count"] == 0 and out["part_count"] == 30 and out["measure_count"] == 200
        assert rs_val_ms < 5000.0

    # 2. Score-wide synchronized insert & delete across all 30 parts
    inserted = insert_measure(symphony, "P27", "50", position="after", all_parts=True)
    assert all(p.measure_count == 201 for p in validate_musicxml(inserted).part_summaries)
    restored = delete_measure(inserted, "P27", "51", all_parts=True)
    rep_restored = validate_musicxml(restored)
    assert rep_restored.valid and all(p.measure_count == 200 for p in rep_restored.part_summaries)

    # 3. Split all 30 parts with duplex Recto-only tempo-aware page turns
    t_split = time.perf_counter()
    split_res = split_score(
        restored,
        tmp_path / "parts_30",
        optimize_page_turns=True,
        duplex_page_turns=True,
        min_turn_seconds=2.5,
    )
    split_s = time.perf_counter() - t_split
    assert len(split_res) == 30
    assert all(r.measure_count == 200 and r.multimeasure_rest_groups >= 3 for r in split_res)
    # Violin I should have Recto-only page turns (after bar 38 and bar 109)
    v1 = next(r for r in split_res if r.part_name == "Violin I")
    assert v1.page_turn_breaks >= 2

    # 4. Condense Flute 1 + Flute 2 from split parts
    fl1 = next(r for r in split_res if r.part_name == "Flute 1")
    fl2 = next(r for r in split_res if r.part_name == "Flute 2")
    cond_xml, cond_meta = condense_divisi_parts(fl1.output_path, fl2.output_path, combined_name="Flute 1, 2")
    assert validate_musicxml(cond_xml).error_count == 0
    assert cond_meta["total_measures"] == 200

    # 5. Re-merge all 30 split parts back into a 30-part full score
    t_merge = time.perf_counter()
    merged_xml, merge_meta = merge_parts([r.output_path for r in split_res])
    merge_s = time.perf_counter() - t_merge
    rep_merged = validate_musicxml(merged_xml)
    assert rep_merged.valid and rep_merged.error_count == 0
    assert len(rep_merged.part_summaries) == 30 and merge_meta["measure_count"] == 200

    # 6. Export Violin I part to orchestral B4 PDF with mirrored duplex gutter
    b4_pdf = export_musicxml_to_pdf(v1.output_path, tmp_path / "Violin_I_B4.pdf", paper_size="b4", duplex_gutter_pt=14.0)
    with pymupdf.open(b4_pdf) as pdf:
        assert len(pdf) >= 3
        assert abs(pdf[0].rect.width - 708.66) < 1.0

    # 7. Native MuseScore .mscz roundtrip on full 30-part score (ONLY when isolated QA engine is configured)
    if os.environ.get("GRACEFUL_MELODY_SELFTEST_DIR") and os.environ.get("MUSESCORE_EXE") and Path(os.environ["MUSESCORE_EXE"]).is_file():
        mscz_out = convert_with_musescore(xml_path, tmp_path / "symphony_30p.mscz")
        assert mscz_out.is_file() and mscz_out.stat().st_size > 10000

    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    total_s = time.perf_counter() - t0
    assert peak_bytes < 512 * 1024 * 1024, f"Excessive peak Python memory: {peak_bytes / (1024**2):.1f} MB"
    print(
        f"BENCH 30p x 200m: py_val={py_val_s:.2f}s rs_val={rs_val_ms:.1f}ms split={split_s:.2f}s merge={merge_s:.2f}s "
        f"total={total_s:.2f}s peak_py_mb={peak_bytes / (1024**2):.1f}"
    )
