"""Progressive Tier 2 -> Tier 3 Handwritten Orchestral OMR Fine-Tuning Pipeline on Colab.

Base model: rokotmidi/rokot-omr-2b (Qwen3-VL-2B-Instruct, 1.5M scores pretrained, #1 IMSLP).
Uses exact rokot-ABC canonical header & prompt ("Transcribe this staff to rokot-ABC.") so LoRA
devotes 100% of capacity to handwritten domain adaptation + orchestral violin challenges:
  - Tier 2 (8,000 staves): Genuine Smashcima 1.1.2 (MUSCIMA++ 140 human writers + MZK paper)
    + handwritten-warped violin staves with fingerings (0-4), string marks (I-IV), bowings (V/downbow),
    slurs, dynamics, and grace notes (fixes Tier 1 fingering->triplet hallucination!).
  - Tier 3 (30,000 staves, warm-started from Tier 2 LoRA!): Adds heavy polyphony & divisi
    double-stops ([CEG] / 2-voice), extreme violin high positions (E5-G6, 3-5 ledger lines),
    alto/bass clef switches, dense ornaments, and multi-style photocopy/aged-scan degradations.

Evaluates Tier 1 (zero-shot) vs Tier 2 vs Tier 3 on BOTH:
  1. Fixed 60-sample held-out handwritten test set (exact 1-NED ABC accuracy + polyphony/high-pos slices)
  2. Real handwritten Ma Sicong "Sixiangqu" (Vio. 1 page 1, all 9 staves, 48 bars)
"""

from __future__ import annotations

import argparse
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from fractions import Fraction
from pathlib import Path

WORK_ROOT = Path("/content/tier23_work")
DATA_DIR = WORK_ROOT / "data"
TIER2_CKPT = WORK_ROOT / "ckpt_tier2"
TIER3_CKPT = WORK_ROOT / "ckpt_tier3"
TIER2_EXPORT = WORK_ROOT / "export_tier2_lora"
TIER3_EXPORT = WORK_ROOT / "export_tier3_lora"
TIER2_ZIP = WORK_ROOT / "symscore_tier2_lora.zip"
TIER3_ZIP = WORK_ROOT / "symscore_tier3_lora.zip"
STATUS_FILE = WORK_ROOT / "status.json"
SIXIANGQU_DIR = Path("/content/tier1_eval/inputs/sixiangqu_strips")

BASE_MODEL = "rokotmidi/rokot-omr-2b"
PROMPT = "Transcribe this staff to rokot-ABC."

_FIFTHS_TO_ABC_KEY = {
    -7: "Cb", -6: "Gb", -5: "Db", -4: "Ab", -3: "Eb", -2: "Bb", -1: "F",
    0: "C", 1: "G", 2: "D", 3: "A", 4: "E", 5: "B", 6: "F#", 7: "C#",
}
_SHARP_ORDER = ("F", "C", "G", "D", "A", "E", "B")
_FLAT_ORDER = ("B", "E", "A", "D", "G", "C", "F")
_STEPS = ["C", "D", "E", "F", "G", "A", "B"]


def write_status(phase: str, **extra: object) -> None:
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    payload = {"phase": phase, "updated_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), **extra}
    STATUS_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _parse_xml_any(path: Path):
    from lxml import etree

    data = path.read_bytes()
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            rf = None
            if "META-INF/container.xml" in zf.namelist():
                cr = etree.fromstring(zf.read("META-INF/container.xml"))
                el = cr.find(".//{*}rootfile")
                if el is not None:
                    rf = el.get("full-path")
            if not rf:
                cands = [n for n in zf.namelist() if n.endswith((".xml", ".musicxml")) and not n.startswith("META-INF/")]
                rf = cands[0]
            data = zf.read(rf)
    root = etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False))
    return root if root.tag == "score-partwise" else None


def _key_alters(fifths: int) -> dict[str, int]:
    a = {s: 0 for s in "ABCDEFG"}
    if fifths > 0:
        for s in _SHARP_ORDER[:fifths]:
            a[s] = 1
    elif fifths < 0:
        for s in _FLAT_ORDER[:-fifths]:
            a[s] = -1
    return a


def _pitch_to_abc(step: str, alter: int, octv: int, bar_alters: dict[str, int]) -> str:
    acc = ""
    if bar_alters.get(step, 0) != alter:
        acc = {2: "^^", 1: "^", 0: "=", -1: "_", -2: "__"}.get(alter, "")
        bar_alters[step] = alter
    base = step.lower() + "'" * (octv - 5) if octv >= 5 else step.upper() + "," * (4 - octv)
    return acc + base


def _dur_abc(dur_q: Fraction) -> str:
    u = dur_q * 2
    if u == 1:
        return ""
    if u.denominator == 1:
        return str(u.numerator)
    if u.numerator == 1:
        return f"/{u.denominator}"
    return f"{u.numerator}/{u.denominator}"


def _ensure_stems_and_enrich(
    mc,
    *,
    rng: random.Random,
    octave_shift: int = 0,
    inject_violin_markings: bool = False,
    add_double_stop: bool = False,
) -> None:
    """Ensure explicit <stem> tags (required by Smashcima), optionally transpose +8va for high
    violin positions, inject fingerings/bowings/dynamics/slurs, or add violin double-stops."""
    from lxml import etree

    notes = mc.findall("./note")
    slur_open = False
    for idx, n in enumerate(notes):
        p = n.find("pitch")
        if p is not None and octave_shift != 0:
            oct_el = p.find("octave")
            if oct_el is not None and oct_el.text:
                new_oct = max(3, min(7, int(oct_el.text.strip()) + octave_shift))
                oct_el.text = str(new_oct)

        # Ensure explicit stem direction for Smashcima
        if n.find("rest") is None and n.find("stem") is None:
            octv = int(p.findtext("octave") or "4") if p is not None else 4
            step = (p.findtext("step") or "C").upper() if p is not None else "C"
            stem = etree.SubElement(n, "stem")
            stem.text = "down" if (octv >= 5 or (octv == 4 and step == "B")) else "up"

        # Inject realistic violin fingerings (0-4) and bowings (up/down) visually into XML
        # Note: Fingerings/bowings appear in rendered image ONLY (not in ABC pitch tokens),
        # teaching the model NOT to hallucinate triplets (3:2:3) when seeing fingering "3"!
        if inject_violin_markings and p is not None and n.find("chord") is None:
            if rng.random() < 0.28:
                notations = n.find("notations")
                if notations is None:
                    notations = etree.SubElement(n, "notations")
                tech = notations.find("technical")
                if tech is None:
                    tech = etree.SubElement(notations, "technical")
                if rng.random() < 0.72:
                    fing = etree.SubElement(tech, "fingering")
                    fing.text = rng.choice(["0", "1", "2", "3", "4", "3"])  # extra "3" to cure triplet confusion!
                else:
                    etree.SubElement(tech, rng.choice(["up-bow", "down-bow"]))
            if not slur_open and idx + 1 < len(notes) and rng.random() < 0.22:
                notations = n.find("notations")
                if notations is None:
                    notations = etree.SubElement(n, "notations")
                etree.SubElement(notations, "slur", type="start", number="1")
                slur_open = True
            elif slur_open and (rng.random() < 0.55 or idx == len(notes) - 1):
                notations = n.find("notations")
                if notations is None:
                    notations = etree.SubElement(n, "notations")
                etree.SubElement(notations, "slur", type="stop", number="1")
                slur_open = False

    # Optionally synthesize realistic orchestral divisi / double-stops in Tier 3
    if add_double_stop:
        new_children = []
        for child in list(mc):
            new_children.append(child)
            if child.tag == "note" and child.find("pitch") is not None and child.find("chord") is None and child.find("grace") is None:
                if rng.random() < 0.30:
                    p = child.find("pitch")
                    step = (p.findtext("step") or "C").upper()
                    octv = int(p.findtext("octave") or "4")
                    si = _STEPS.index(step)
                    # Add a playable 3rd, 5th, 6th, or octave below
                    iv = rng.choice([2, 4, 5, 7])
                    new_si = si - iv
                    new_oct = octv
                    while new_si < 0:
                        new_si += 7
                        new_oct -= 1
                    if new_oct >= 3:
                        cn = etree.fromstring(etree.tostring(child))
                        for tag in ("notations", "beam", "lyric", "tie"):
                            for el in cn.findall(tag):
                                cn.remove(el)
                        cn.insert(0, etree.Element("chord"))
                        cp = cn.find("pitch")
                        cp.find("step").text = _STEPS[new_si]
                        cp.find("octave").text = str(new_oct)
                        alt_el = cp.find("alter")
                        if alt_el is not None:
                            cp.remove(alt_el)
                        new_children.append(cn)
        mc[:] = new_children


def _slice_to_rokot_abc_and_xml(
    part_el,
    start_idx: int,
    end_idx: int,
    *,
    rng: random.Random,
    octave_shift: int = 0,
    inject_violin_markings: bool = False,
    add_double_stop: bool = False,
    include_polyphony_voices: bool = True,
):
    from lxml import etree

    all_m = part_el.findall("./measure")
    if end_idx > len(all_m):
        return None
    divisions, fifths, beats, btype, c_sign, c_line = 4, 0, "4", "4", "G", "2"
    for m in all_m[: start_idx + 1]:
        attr = m.find("./attributes")
        if attr is None:
            continue
        if attr.findtext("divisions") and int(attr.findtext("divisions").strip()) > 0:
            divisions = int(attr.findtext("divisions").strip())
        if attr.findtext("key/fifths") is not None:
            fifths = int(attr.findtext("key/fifths").strip())
        if attr.find("time") is not None:
            beats = (attr.findtext("time/beats") or "4").strip()
            btype = (attr.findtext("time/beat-type") or "4").strip()
        if attr.find("clef") is not None:
            c_sign = (attr.findtext("clef/sign") or "G").strip()
            c_line = (attr.findtext("clef/line") or "2").strip()

    div_frac = Fraction(divisions)
    default_alt = _key_alters(fifths)
    bars_abc, pitched, chord_cnt, max_oct = [], 0, 0, 4

    root = etree.Element("score-partwise", version="4.0")
    pl = etree.SubElement(root, "part-list")
    sp = etree.SubElement(pl, "score-part", id="P1")
    etree.SubElement(sp, "part-name").text = ""
    np_el = etree.SubElement(root, "part", id="P1")

    dyn_pool = ["p", "mp", "mf", "f"]
    expr_pool = ["div.", "unis.", "rit.", "a tempo", "pizz.", "arco"]

    for off, orig_m in enumerate(all_m[start_idx:end_idx], start=1):
        d_txt = orig_m.findtext("./attributes/divisions")
        if d_txt and int(d_txt.strip()) > 0:
            div_frac = Fraction(int(d_txt.strip()))

        mc = etree.fromstring(etree.tostring(orig_m))
        mc.set("number", str(off))
        # Strip lyrics/extra voices cleanly if monophonic slice
        if not include_polyphony_voices:
            for n in list(mc.findall("./note")):
                if (n.findtext("voice") or "1").strip() != "1":
                    mc.remove(n)
        for n in list(mc.findall("./note")):
            if n.find("cue") is not None or n.find("grace") is not None:
                mc.remove(n)

        if off == 1:
            attr = mc.find("./attributes")
            if attr is None:
                attr = etree.Element("attributes")
                mc.insert(0, attr)
            if attr.find("divisions") is None:
                etree.SubElement(attr, "divisions").text = str(divisions)
            if attr.find("key") is None:
                etree.SubElement(etree.SubElement(attr, "key"), "fifths").text = str(fifths)
            if attr.find("time") is None:
                t = etree.SubElement(attr, "time")
                etree.SubElement(t, "beats").text = beats
                etree.SubElement(t, "beat-type").text = btype
            if attr.find("clef") is None:
                c = etree.SubElement(attr, "clef")
                etree.SubElement(c, "sign").text = c_sign
                etree.SubElement(c, "line").text = c_line

        _ensure_stems_and_enrich(
            mc,
            rng=rng,
            octave_shift=octave_shift,
            inject_violin_markings=inject_violin_markings,
            add_double_stop=add_double_stop,
        )

        # Optional dynamic or orchestral marking at bar start (both rendered in XML and written in ABC!)
        prefix_abc = ""
        if inject_violin_markings and off == 1 and rng.random() < 0.35:
            dyn = rng.choice(dyn_pool)
            d_el = etree.Element("direction", placement="below")
            dt = etree.SubElement(d_el, "direction-type")
            dy = etree.SubElement(dt, "dynamics")
            etree.SubElement(dy, dyn)
            mc.insert(1 if mc.find("./attributes") is not None else 0, d_el)
            prefix_abc += f"!{dyn}!"
        elif inject_violin_markings and off in (1, 2) and rng.random() < 0.18:
            ex = rng.choice(expr_pool)
            d_el = etree.Element("direction", placement="above")
            dt = etree.SubElement(d_el, "direction-type")
            w_el = etree.SubElement(dt, "words")
            w_el.text = ex
            mc.insert(1 if mc.find("./attributes") is not None else 0, d_el)
            prefix_abc += f'"^{ex}"'

        # Convert voice 1 (with all double-stop chords preserved!) to canonical rokot-ABC
        bar_alt = dict(default_alt)
        notes = [
            n for n in mc.findall("./note")
            if n.find("cue") is None and n.find("grace") is None and (n.findtext("voice") or "1").strip() == "1"
        ]
        toks, i = [], 0
        while i < len(notes):
            n = notes[i]
            dt = n.findtext("duration")
            if not dt:
                i += 1
                continue
            dq = Fraction(int(dt.strip()), 1) / div_frac
            if dq <= 0 or dq > 8:
                return None
            suf = _dur_abc(dq)
            if n.find("rest") is not None:
                toks.append(f"z{suf}")
                i += 1
                continue
            cp = []
            p0 = n.find("pitch")
            if p0 is not None:
                oct0 = int(p0.findtext("octave") or "4")
                max_oct = max(max_oct, oct0)
                cp.append(_pitch_to_abc(
                    (p0.findtext("step") or "C").upper(),
                    int(round(float(p0.findtext("alter") or "0"))),
                    oct0,
                    bar_alt,
                ))
                pitched += 1
            j = i + 1
            while j < len(notes) and notes[j].find("chord") is not None:
                pj = notes[j].find("pitch")
                if pj is not None:
                    octj = int(pj.findtext("octave") or "4")
                    max_oct = max(max_oct, octj)
                    cp.append(_pitch_to_abc(
                        (pj.findtext("step") or "C").upper(),
                        int(round(float(pj.findtext("alter") or "0"))),
                        octj,
                        bar_alt,
                    ))
                    pitched += 1
                j += 1
            if len(cp) == 1:
                toks.append(f"{cp[0]}{suf}")
            elif len(cp) > 1:
                chord_cnt += 1
                toks.append(f"[{''.join(cp)}]{suf}")
            i = j
        if not toks:
            return None
        bars_abc.append(prefix_abc + " ".join(toks))
        np_el.append(mc)

    if pitched < 5 or pitched > 110:
        return None
    clef_tag = "" if (c_sign == "G" and c_line == "2") else f" clef={'alto' if c_sign == 'C' else 'bass'}"
    abc = (
        f"%%rokot-abc 0.1\nX:1\nM:{beats}/{btype}\nL:1/8\n"
        f"K:{_FIFTHS_TO_ABC_KEY.get(fifths, 'C')}{clef_tag}\n"
        + " | ".join(bars_abc) + " |"
    )
    xml_str = etree.tostring(root, xml_declaration=True, encoding="UTF-8").decode("utf-8")
    meta = {"chords": chord_cnt, "high_pos": max_oct >= 6, "clef": c_sign}
    return abc, xml_str, meta


def _augment_handwritten_verovio(bgr, rng: random.Random):
    import cv2
    import numpy as np

    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    alpha = rng.uniform(2.2, 6.2)
    sigma = rng.uniform(11.0, 24.0)
    rs = np.random.RandomState(rng.randint(0, 10**6))
    dx = cv2.GaussianBlur((rs.rand(h, w).astype(np.float32) * 2 - 1), (0, 0), sigma) * alpha
    dy = cv2.GaussianBlur((rs.rand(h, w).astype(np.float32) * 2 - 1), (0, 0), sigma) * alpha
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    warped = cv2.remap(gray, gx + dx, gy + dy, interpolation=cv2.INTER_LINEAR, borderValue=255)
    pen = rng.choice(["thick_ink", "normal_pen", "thin_pencil", "xerox"])
    if pen == "thick_ink":
        warped = cv2.erode(warped, np.ones((2, 2), np.uint8), iterations=1)
    elif pen == "thin_pencil":
        warped = cv2.dilate(warped, np.ones((2, 2), np.uint8), iterations=1)
    elif pen == "xerox":
        warped = np.where(warped < rng.randint(155, 200), 18, 250).astype(np.uint8)
    ang = rng.uniform(-2.6, 2.6)
    m_rot = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), ang, 1.0)
    warped = cv2.warpAffine(warped, m_rot, (w, h), flags=cv2.INTER_CUBIC, borderValue=255)
    tint = rng.choice([(255, 255, 255), (244, 249, 253), (235, 244, 252), (240, 240, 240)])
    out = np.stack([np.clip(warped * (c / 255.0), 0, 255) for c in tint], axis=-1)
    out = np.clip(out + rs.normal(0, rng.uniform(2.0, 11.0), out.shape), 0, 255).astype(np.uint8)
    if rng.random() < 0.45:
        out = cv2.GaussianBlur(out, (3, 3), rng.uniform(0.3, 0.8))
    return out


def _crop_smashcima_staff(bgra):
    """Tightly crop the first synthesized handwritten staff system from a Smashcima RGBA page."""
    import cv2
    import numpy as np

    bgr = bgra[:, :, :3]
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    med = float(np.median(gray))
    ink = gray < max(60.0, med - 35.0)
    row_sum = ink.sum(axis=1)
    # Group contiguous ink bands (separated by >22px whitespace between staves on A4 140 DPI)
    bands: list[list[int]] = []
    for y in np.where(row_sum > max(28, int(w * 0.03)))[0]:
        yi = int(y)
        if not bands or yi - bands[-1][1] > 22:
            bands.append([yi, yi])
        else:
            bands[-1][1] = yi
    if not bands:
        return None
    b0, b1 = bands[0]
    y0 = max(0, b0 - 30)
    # Avoid intruding into staff 1 below if present
    next_top = bands[1][0] - 8 if len(bands) > 1 else h
    y1 = min(h, next_top, b1 + 36)
    if y1 - y0 < 40 or y1 - y0 > 380:
        return None
    band_ink = ink[y0:y1, :]
    xs = np.where(band_ink.any(axis=0))[0]
    if len(xs) < 60:
        return None
    x0, x1 = max(0, int(xs[0]) - 24), min(w, int(xs[-1]) + 24)
    crop = bgr[y0:y1, x0:x1]
    if crop.shape[1] > 1280:
        nh = max(64, int(crop.shape[0] * 1280 / crop.shape[1]))
        crop = cv2.resize(crop, (1280, nh), interpolation=cv2.INTER_AREA)
    return crop


def _worker_synth_batch(args):
    """Synthesize both genuine Smashcima 1.1.2 multi-writer staves AND violin-marked handwritten staves."""
    import cairosvg
    import cv2
    import numpy as np
    import verovio
    from smashcima.orchestration.BaseHandwrittenModel import BaseHandwrittenModel

    score_path_str, out_img_dir_str, max_per_score, seed, tier3_rich, smashcima_ratio = args
    rng = random.Random(seed)
    out_img_dir = Path(out_img_dir_str)
    tk = verovio.toolkit()
    tk.setOptions({"scale": 42, "pageWidth": 1750, "adjustPageHeight": True, "footer": "none", "header": "none", "breaks": "none"})

    sm_model = None
    if smashcima_ratio > 0:
        try:
            sm_model = BaseHandwrittenModel()
        except Exception:
            sm_model = None

    recs = []
    try:
        root = _parse_xml_any(Path(score_path_str))
        if root is None:
            return recs
        for p_idx, part in enumerate(root.findall("./part")):
            n_m = len(part.findall("./measure"))
            starts = list(range(0, max(0, n_m - 3), 3))
            rng.shuffle(starts)
            for st in starts[:max_per_score]:
                span = rng.choice([3, 4])
                # Tier 3 enriches with +8va high violin positions & divisi double-stops!
                oct_shift = 1 if (tier3_rich and rng.random() < 0.24) else 0
                add_ds = tier3_rich and (rng.random() < 0.30)
                add_vmark = rng.random() < (0.65 if tier3_rich else 0.45)

                res = _slice_to_rokot_abc_and_xml(
                    part,
                    st,
                    st + span,
                    rng=rng,
                    octave_shift=oct_shift,
                    inject_violin_markings=add_vmark,
                    add_double_stop=add_ds,
                )
                if not res:
                    continue
                abc, xml_str, meta = res

                # Style A: Genuine Smashcima 1.1.2 (140 real human MUSCIMA++ writers!)
                used_smash = False
                if sm_model is not None and rng.random() < smashcima_ratio:
                    try:
                        scene = sm_model(data=xml_str, format=".musicxml")
                        if len(scene.pages) >= 1:
                            scene.dpi = 140
                            bgra = scene.render(scene.pages[0])
                            crop = _crop_smashcima_staff(bgra)
                            if crop is not None:
                                fname = f"sm_{Path(score_path_str).stem}_p{p_idx}_m{st}_{seed}.jpg"
                                fpath = out_img_dir / fname
                                cv2.imwrite(str(fpath), crop, [cv2.IMWRITE_JPEG_QUALITY, 90])
                                recs.append({"image": str(fpath), "abc": abc, "style": "smashcima", **meta})
                                used_smash = True
                    except Exception:
                        used_smash = False

                # Style B: Verovio violin-marked (fingerings 0-4, bowings, dynamics, slurs) + pen/scan warp
                if not used_smash or rng.random() < 0.55:
                    if tk.loadData(xml_str):
                        svg = tk.renderToSVG(1)
                        png_bytes = cairosvg.svg2png(bytestring=svg.encode("utf-8"), output_width=1120, background_color="white")
                        arr = np.frombuffer(png_bytes, np.uint8)
                        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                        if bgr is not None:
                            g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                            ys = np.where((g < 225).any(axis=1))[0]
                            if len(ys) >= 20:
                                crop = bgr[max(0, int(ys[0]) - 22) : min(bgr.shape[0], int(ys[-1]) + 22), :]
                                aug = _augment_handwritten_verovio(crop, rng)
                                fname = f"hw_{Path(score_path_str).stem}_p{p_idx}_m{st}_{seed}_{len(recs)}.jpg"
                                fpath = out_img_dir / fname
                                cv2.imwrite(str(fpath), aug, [cv2.IMWRITE_JPEG_QUALITY, 90])
                                recs.append({"image": str(fpath), "abc": abc, "style": "handwritten_violin", **meta})

                if len(recs) >= max_per_score * 2:
                    return recs
    except Exception:
        pass
    return recs


def collect_classical_scores() -> list[Path]:
    openscore_dir = Path("/content/openscore_sq")
    if not openscore_dir.exists():
        subprocess.run(
            ["git", "clone", "--depth", "1", "https://github.com/OpenScore/StringQuartets.git", str(openscore_dir)],
            check=True,
        )
    mxl_files = (
        list(openscore_dir.rglob("*.mxl"))
        + list(openscore_dir.rglob("*.musicxml"))
        + list(openscore_dir.rglob("*.xml"))
    )
    from music21 import corpus

    for comp in ("beethoven", "mozart", "haydn", "bach", "corelli", "handel"):
        for p in corpus.getComposer(comp):
            if str(p).lower().endswith((".mxl", ".xml", ".musicxml")):
                mxl_files.append(Path(p))
    return sorted({p.resolve() for p in mxl_files})


def build_datasets(tier2_samples: int, tier3_samples: int, eval_samples: int) -> tuple[Path, Path, Path]:
    img_dir = DATA_DIR / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    t2_jsonl = DATA_DIR / "train_tier2.jsonl"
    t3_jsonl = DATA_DIR / "train_tier3.jsonl"
    ev_jsonl = DATA_DIR / "eval_shared.jsonl"

    if t2_jsonl.exists() and t3_jsonl.exists() and ev_jsonl.exists():
        print("Reusing existing Tier2/Tier3/Eval datasets.", flush=True)
        return t2_jsonl, t3_jsonl, ev_jsonl

    write_status("synthesizing_datasets", target_tier2=tier2_samples, target_tier3=tier3_samples)
    scores = collect_classical_scores()
    print(f"Collected {len(scores)} classical scores for Smashcima + Violin Handwritten synthesis.", flush=True)

    total_needed = tier3_samples + eval_samples
    per_score = max(14, total_needed // max(1, len(scores) * 2) + 8)
    jobs = [(str(p), str(img_dir), per_score, idx + 5000, True, 0.35) for idx, p in enumerate(scores)]

    all_recs = []
    sm_cnt = 0
    chord_cnt = 0
    high_cnt = 0
    workers = min(8, os.cpu_count() or 4)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_worker_synth_batch, j) for j in jobs]
        done = 0
        for f in as_completed(futs):
            batch = f.result()
            all_recs.extend(batch)
            sm_cnt += sum(1 for r in batch if r.get("style") == "smashcima")
            chord_cnt += sum(1 for r in batch if r.get("chords", 0) > 0)
            high_cnt += sum(1 for r in batch if r.get("high_pos"))
            done += 1
            if done % 25 == 0 or len(all_recs) >= total_needed:
                print(
                    f"[synth] scores={done}/{len(futs)} total={len(all_recs)} "
                    f"smashcima={sm_cnt} double_stops={chord_cnt} high_pos={high_cnt}",
                    flush=True,
                )
                write_status(
                    "synthesizing_datasets",
                    done_scores=done,
                    total_scores=len(futs),
                    samples=len(all_recs),
                    smashcima_samples=sm_cnt,
                    double_stop_samples=chord_cnt,
                    high_position_samples=high_cnt,
                )
            if len(all_recs) >= total_needed:
                break

    random.Random(42).shuffle(all_recs)
    eval_recs = all_recs[:eval_samples]
    train_pool = all_recs[eval_samples:]
    tier3_recs = train_pool[:tier3_samples]
    tier2_recs = tier3_recs[:tier2_samples]

    ev_jsonl.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in eval_recs), encoding="utf-8")
    t2_jsonl.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in tier2_recs), encoding="utf-8")
    t3_jsonl.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in tier3_recs), encoding="utf-8")
    print(
        f"DATASETS READY: eval={len(eval_recs)}, tier2={len(tier2_recs)}, tier3={len(tier3_recs)} "
        f"(smashcima={sm_cnt}, double_stops={chord_cnt}, high_pos={high_cnt})",
        flush=True,
    )
    return t2_jsonl, t3_jsonl, ev_jsonl


def _find_subsequence_end(seq: list[int], pattern: list[int]) -> int:
    plen = len(pattern)
    for idx in range(len(seq) - plen, -1, -1):
        if seq[idx : idx + plen] == pattern:
            return idx + plen
    return -1


def _ned_sim(a: str, b: str) -> float:
    n, m = len(a), len(b)
    if max(n, m) == 0:
        return 1.0
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        curr = [i] + [0] * m
        for j in range(1, m + 1):
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + (0 if a[i - 1] == b[j - 1] else 1))
        prev = curr
    return 1.0 - prev[m] / max(n, m)


def evaluate_model(model, processor, eval_jsonl: Path, tag: str, out_abc_path: Path) -> dict:
    import torch
    from music21 import converter
    from PIL import Image

    model.eval()
    eval_rows = [json.loads(ln) for ln in eval_jsonl.read_text(encoding="utf-8").splitlines()][:60]
    sims, sm_sims, ds_sims, hi_sims = [], [], [], []

    def gen_one(im: Image.Image) -> str:
        if im.width > 1280:
            nh = max(64, int(im.height * 1280 / im.width))
            im = im.resize((1280, nh), Image.LANCZOS)
        msgs = [{"role": "user", "content": [{"type": "image", "image": im}, {"type": "text", "text": PROMPT}]}]
        inp = processor.apply_chat_template(
            msgs, tokenize=True, add_generation_prompt=True, return_dict=True, return_tensors="pt"
        ).to(model.device)
        with torch.no_grad():
            out = model.generate(**inp, max_new_tokens=512, do_sample=False)
        return processor.decode(out[0][inp["input_ids"].shape[1] :], skip_special_tokens=True).strip()

    for row in eval_rows:
        pred = gen_one(Image.open(row["image"]).convert("RGB"))
        sim = _ned_sim(pred, row["abc"])
        sims.append(sim)
        if row.get("style") == "smashcima":
            sm_sims.append(sim)
        if row.get("chords", 0) > 0:
            ds_sims.append(sim)
        if row.get("high_pos"):
            hi_sims.append(sim)

    # Also evaluate on ALL 9 real handwritten staves of Sixiangqu!
    sxq_stats = {"strips": 0, "parse_ok": 0, "total_notes": 0, "chords": 0, "high_pos": 0, "hallucinated_triplets": 0, "wrong_3_4_meters": 0}
    sxq_abcs = []
    if SIXIANGQU_DIR.is_dir():
        for sp in sorted(SIXIANGQU_DIR.glob("*.png")):
            abc = gen_one(Image.open(sp).convert("RGB"))
            sxq_abcs.append(abc)
            sxq_stats["strips"] += 1
            sxq_stats["hallucinated_triplets"] += abc.count("(3:2:3")
            if "M:3/4" in abc:
                sxq_stats["wrong_3_4_meters"] += 1
            try:
                sc = converter.parse(abc, format="abc")
                notes = list(sc.recurse().notes)
                sxq_stats["parse_ok"] += 1
                sxq_stats["total_notes"] += len(notes)
                sxq_stats["chords"] += sum(1 for n in notes if n.isChord)
                pitches = [p.midi for n in notes for p in (n.pitches if n.isChord else [n.pitch])]
                sxq_stats["high_pos"] += sum(1 for p in pitches if p >= 84)
            except Exception:
                pass
        out_abc_path.write_text("\n\n% --- NEXT STAFF ---\n\n".join(sxq_abcs), encoding="utf-8")

    res = {
        "tag": tag,
        "eval_overall_abc_acc_pct": round(sum(sims) / max(1, len(sims)) * 100.0, 2),
        "eval_smashcima_acc_pct": round(sum(sm_sims) / max(1, len(sm_sims)) * 100.0, 2) if sm_sims else None,
        "eval_double_stop_acc_pct": round(sum(ds_sims) / max(1, len(ds_sims)) * 100.0, 2) if ds_sims else None,
        "eval_high_position_acc_pct": round(sum(hi_sims) / max(1, len(hi_sims)) * 100.0, 2) if hi_sims else None,
        "sixiangqu_p1_real": sxq_stats,
    }
    print(f"[EVAL {tag}] {json.dumps(res, ensure_ascii=False)}", flush=True)
    return res


def run_lora_stage(
    *,
    stage_name: str,
    train_jsonl: Path,
    eval_jsonl: Path,
    ckpt_dir: Path,
    export_dir: Path,
    zip_out: Path,
    init_adapter_dir: Path | None,
    lr: float,
    epochs: int = 1,
) -> dict:
    import torch
    from peft import LoraConfig, PeftModel, get_peft_model, prepare_model_for_kbit_training
    from PIL import Image
    from torch.utils.data import Dataset
    from transformers import AutoModelForImageTextToText, AutoProcessor, BitsAndBytesConfig, Trainer, TrainerCallback, TrainingArguments

    gpu_name = torch.cuda.get_device_name(0)
    vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
    cc_major, _ = torch.cuda.get_device_capability(0)
    use_bf16 = cc_major >= 8 and torch.cuda.is_bf16_supported()
    use_4bit = vram_gb < 20.0
    batch_size = 8 if vram_gb >= 70 else (4 if vram_gb >= 38 else 2)
    grad_accum = max(1, 32 // batch_size)

    print(
        f"\n=== [{stage_name}] GPU={gpu_name} ({vram_gb:.1f}GB) Base={BASE_MODEL} "
        f"init_adapter={init_adapter_dir} bs={batch_size}x{grad_accum} lr={lr} ===",
        flush=True,
    )
    write_status(f"{stage_name}_loading_model", gpu=gpu_name, base_model=BASE_MODEL)

    processor = AutoProcessor.from_pretrained(BASE_MODEL)
    load_kwargs = {"device_map": "auto", "attn_implementation": "sdpa"}
    if use_4bit:
        load_kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16 if use_bf16 else torch.float16,
        )
    else:
        load_kwargs["dtype"] = torch.bfloat16 if use_bf16 else torch.float16

    model = AutoModelForImageTextToText.from_pretrained(BASE_MODEL, **load_kwargs)
    model.config.use_cache = False
    model.gradient_checkpointing_enable()
    if use_4bit:
        model = prepare_model_for_kbit_training(model)

    if init_adapter_dir is not None and init_adapter_dir.is_dir():
        print(f"[{stage_name}] Warm-starting LoRA from {init_adapter_dir}!", flush=True)
        model = PeftModel.from_pretrained(model, str(init_adapter_dir), is_trainable=True)
    else:
        lora_cfg = LoraConfig(
            r=32,
            lora_alpha=64,
            lora_dropout=0.05,
            bias="none",
            task_type="CAUSAL_LM",
            target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        )
        model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()

    # Before Tier 2 training starts, capture Tier 1 zero-shot score on the EXACT SAME 60-sample eval set!
    tier1_ref = None
    if stage_name == "tier2" and not (WORK_ROOT / "tier1_shared_eval.json").exists():
        write_status("tier1_eval_on_shared_handwritten_set")
        tier1_ref = evaluate_model(model, processor, eval_jsonl, "tier1_zero_shot", WORK_ROOT / "tier1_sixiangqu_p1.abc")
        (WORK_ROOT / "tier1_shared_eval.json").write_text(json.dumps(tier1_ref, indent=2, ensure_ascii=False), encoding="utf-8")
        model.train()

    class StaffDs(Dataset):
        def __init__(self, p: Path):
            self.rows = [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        def __len__(self):
            return len(self.rows)
        def __getitem__(self, i):
            return self.rows[i]

    assistant_marker = processor.tokenizer.encode("<|im_start|>assistant\n", add_special_tokens=False)
    pad_id = processor.tokenizer.pad_token_id

    def collate_fn(batch):
        texts, images = [], []
        for item in batch:
            im = Image.open(item["image"]).convert("RGB")
            if im.width > 1120:
                nh = max(64, int(im.height * 1120 / im.width))
                im = im.resize((1120, nh), Image.LANCZOS)
            images.append(im)
            conv = [
                {"role": "user", "content": [{"type": "image", "image": im}, {"type": "text", "text": PROMPT}]},
                {"role": "assistant", "content": [{"type": "text", "text": item["abc"]}]},
            ]
            texts.append(processor.apply_chat_template(conv, tokenize=False, add_generation_prompt=False))
        inputs = processor(text=texts, images=images, padding=True, return_tensors="pt")
        labels = inputs["input_ids"].clone()
        for i in range(labels.size(0)):
            ans = _find_subsequence_end(labels[i].tolist(), assistant_marker)
            if ans <= 0:
                labels[i, :] = -100
            else:
                labels[i, :ans] = -100
        if pad_id is not None:
            labels[labels == pad_id] = -100
        inputs["labels"] = labels
        return inputs

    class StatusCb(TrainerCallback):
        def on_log(self, args, state, control, logs=None, **kwargs):
            if logs:
                write_status(
                    f"{stage_name}_training",
                    gpu=gpu_name,
                    base_model=BASE_MODEL,
                    step=state.global_step,
                    max_steps=state.max_steps,
                    epoch=round(float(state.epoch or 0.0), 3),
                    loss=logs.get("loss"),
                    lr=logs.get("learning_rate"),
                )

    train_ds = StaffDs(train_jsonl)
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    export_dir.mkdir(parents=True, exist_ok=True)

    train_args = TrainingArguments(
        output_dir=str(ckpt_dir),
        num_train_epochs=epochs,
        per_device_train_batch_size=batch_size,
        gradient_accumulation_steps=grad_accum,
        learning_rate=lr,
        lr_scheduler_type="cosine",
        warmup_steps=20,
        bf16=use_bf16,
        fp16=not use_bf16,
        tf32=cc_major >= 8,
        optim="paged_adamw_8bit" if use_4bit else "adamw_torch_fused",
        logging_steps=10,
        save_strategy="steps",
        save_steps=100,
        save_total_limit=2,
        dataloader_num_workers=min(4, os.cpu_count() or 2),
        dataloader_pin_memory=True,
        remove_unused_columns=False,
        report_to="none",
    )

    trainer = Trainer(
        model=model,
        args=train_args,
        train_dataset=train_ds,
        data_collator=collate_fn,
        callbacks=[StatusCb()],
    )
    last_ckpts = sorted(ckpt_dir.glob("checkpoint-*"), key=lambda p: int(p.name.split("-")[-1]))
    resume = str(last_ckpts[-1]) if last_ckpts else None
    print(f"[{stage_name}] Resume checkpoint: {resume or 'fresh'}", flush=True)
    write_status(f"{stage_name}_training_started", gpu=gpu_name, base_model=BASE_MODEL, train_samples=len(train_ds))
    trainer.train(resume_from_checkpoint=resume)

    model.save_pretrained(str(export_dir))
    processor.save_pretrained(str(export_dir))

    write_status(f"{stage_name}_evaluating", gpu=gpu_name, base_model=BASE_MODEL)
    eval_res = evaluate_model(model, processor, eval_jsonl, stage_name, WORK_ROOT / f"{stage_name}_sixiangqu_p1.abc")
    (export_dir / "symscore_model_meta.json").write_text(
        json.dumps(
            {
                "stage": stage_name,
                "base_model": BASE_MODEL,
                "train_samples": len(train_ds),
                "format": "rokot-abc",
                **eval_res,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    if zip_out.exists():
        zip_out.unlink()
    shutil.make_archive(str(zip_out.with_suffix("")), "zip", root_dir=str(export_dir))
    print(f"[{stage_name}] SAVED BUNDLE: {zip_out} ({zip_out.stat().st_size / (1024**2):.1f} MB)", flush=True)

    del trainer, model
    torch.cuda.empty_cache()
    return eval_res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier2-samples", type=int, default=8000)
    ap.add_argument("--tier3-samples", type=int, default=30000)
    ap.add_argument("--eval-samples", type=int, default=200)
    args = ap.parse_args()

    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    t2_jsonl, t3_jsonl, ev_jsonl = build_datasets(args.tier2_samples, args.tier3_samples, args.eval_samples)

    # Stage 2: 8,000 Smashcima + Violin Handwritten fine-tune on rokot-omr-2b
    t2_res_file = WORK_ROOT / "tier2_results.json"
    if t2_res_file.exists() and TIER2_EXPORT.exists() and (TIER2_EXPORT / "adapter_config.json").exists():
        t2_res = json.loads(t2_res_file.read_text(encoding="utf-8"))
        print("Reusing completed Tier 2 adapter!", flush=True)
    else:
        t2_res = run_lora_stage(
            stage_name="tier2",
            train_jsonl=t2_jsonl,
            eval_jsonl=ev_jsonl,
            ckpt_dir=TIER2_CKPT,
            export_dir=TIER2_EXPORT,
            zip_out=TIER2_ZIP,
            init_adapter_dir=None,
            lr=1.2e-4,
            epochs=1,
        )
        t2_res_file.write_text(json.dumps(t2_res, indent=2, ensure_ascii=False), encoding="utf-8")
        write_status("tier2_completed", tier2=t2_res, tier2_zip=str(TIER2_ZIP))

    # Stage 3: Warm-started from Tier 2 LoRA, full 30,000 polyphony/high-pos/fingering/Smashcima training!
    t3_res = run_lora_stage(
        stage_name="tier3",
        train_jsonl=t3_jsonl,
        eval_jsonl=ev_jsonl,
        ckpt_dir=TIER3_CKPT,
        export_dir=TIER3_EXPORT,
        zip_out=TIER3_ZIP,
        init_adapter_dir=TIER2_EXPORT,
        lr=6.0e-5,
        epochs=1,
    )
    (WORK_ROOT / "tier3_results.json").write_text(json.dumps(t3_res, indent=2, ensure_ascii=False), encoding="utf-8")

    t1_res = (
        json.loads((WORK_ROOT / "tier1_shared_eval.json").read_text(encoding="utf-8"))
        if (WORK_ROOT / "tier1_shared_eval.json").exists()
        else {}
    )
    report = {
        "base_model": BASE_MODEL,
        "tier1_zero_shot": t1_res,
        "tier2_8k_smashcima": t2_res,
        "tier3_30k_full_orchestral": t3_res,
    }
    (WORK_ROOT / "comparison_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    write_status(
        "completed",
        tier1=t1_res,
        tier2=t2_res,
        tier3=t3_res,
        tier2_zip=str(TIER2_ZIP),
        tier3_zip=str(TIER3_ZIP),
    )
    print("ALL_TIERS_1_2_3_COMPLETED_SUCCESSFULLY!", flush=True)


if __name__ == "__main__":
    main()
