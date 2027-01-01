"""End-to-end tests for Jianpu image OMR (clean, multi-line, low/high octaves, 16ths, dots, noisy scan)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from symscore.eval_omr import evaluate_against_ground_truth
from symscore.jianpu import jianpu_to_musicxml, musicxml_to_jianpu
from symscore.jianpu_omr import run_jianpu_omr
from symscore.render import render_svg_to_png


def test_jianpu_omr_exact_clean_and_noisy_multiline(tmp_path: Path) -> None:
    dsl = """# 综合简谱测试
1=D 4/4
| 3 3_ 5_ 6_ 1'_ 1'_ 6_ | 5 5_ 6_ 5 - | 6,_ 1_ 2_ 3_ 5. 3_ | 2__ 3__ 2__ 1__ 6, 0 - |
| 1 2 3 5 | 6 5 3 2 | 1 - 5, - | 1 - - - |
"""
    gt_xml = jianpu_to_musicxml(dsl, title="JianpuMulti")
    jp = musicxml_to_jianpu(gt_xml, mode="movable")
    clean_png = tmp_path / "jianpu_clean.png"
    render_svg_to_png(jp.to_svg(bars_per_line=4), clean_png, dpi=220)

    res_clean = run_jianpu_omr(clean_png, tmp_path / "out_clean.musicxml")
    ev_clean = evaluate_against_ground_truth(res_clean["musicxml"], gt_xml)
    assert res_clean["key_label"] == "D"
    assert res_clean["time_sig"] == "4/4"
    assert ev_clean["pred_measures"] == 8
    assert ev_clean["pitch_accuracy_pct"] >= 95.0, f"Low clean pitch acc: {ev_clean} | {res_clean['jianpu_text']}"
    assert ev_clean["pitch_rhythm_accuracy_pct"] >= 90.0, f"Low clean rhythm acc: {ev_clean} | {res_clean['jianpu_text']}"

    # Simulate noisy camera snapshot
    img = Image.open(clean_png).convert("L")
    arr = np.asarray(img, dtype=np.int16)
    rng = np.random.default_rng(7)
    noisy = np.clip(arr + rng.normal(0, 10, arr.shape), 0, 255).astype(np.uint8)
    noisy_png = tmp_path / "jianpu_noisy.png"
    Image.fromarray(noisy, mode="L").filter(ImageFilter.GaussianBlur(radius=0.35)).save(noisy_png)

    res_noisy = run_jianpu_omr(noisy_png, tmp_path / "out_noisy.musicxml")
    ev_noisy = evaluate_against_ground_truth(res_noisy["musicxml"], gt_xml)
    assert ev_noisy["pitch_accuracy_pct"] >= 90.0, f"Low noisy pitch acc: {ev_noisy} | {res_noisy['jianpu_text']}"


def test_jianpu_omr_header_meta_and_thin_deskew() -> None:
    from symscore.jianpu_omr import _deskew_bgr, _extract_header_meta

    def box(x: float, y: float) -> list[list[float]]:
        return [[x, y], [x + 20, y], [x + 20, y + 20], [x, y + 20]]

    # 1=B followed by tempo text must NOT be misparsed as Ab (previously matched 'BA' via IGNORECASE)
    assert _extract_header_meta([(box(40, 20), "1=B Allegro 4/4", 0.99)]) == ("B", "4/4")
    assert _extract_header_meta([(box(40, 20), "1=F by Bach 3/4", 0.99)]) == ("F", "3/4")
    # Unicode flat/sharp symbols and prefix/suffix flat/sharp notation
    assert _extract_header_meta([(box(40, 20), "1=B♭ 2/4", 0.99)]) == ("Bb", "2/4")
    assert _extract_header_meta([(box(40, 20), "1=♭E 6/8", 0.99)]) == ("Eb", "6/8")
    assert _extract_header_meta([(box(40, 20), "1=F♯ 3/4", 0.99)]) == ("F#", "3/4")
    assert _extract_header_meta([(box(40, 20), "1=bB 4/4", 0.99)]) == ("Bb", "4/4")
    # Reversed-order stacked time signature (bottom '4' returned by OCR before top '3')
    assert _extract_header_meta([
        (box(10, 20), "1=G", 0.99),
        (box(80, 62), "4", 0.99),
        (box(80, 22), "3", 0.99),
    ]) == ("G", "3/4")
    # Ultra-thin image must not crash _deskew_bgr with zero resized height
    thin = np.full((1, 2000, 3), 255, dtype=np.uint8)
    assert _deskew_bgr(thin).shape == (1, 2000, 3)
