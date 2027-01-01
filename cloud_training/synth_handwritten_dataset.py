"""Tier 3 handwritten orchestral staff dataset synthesizer (runs on Colab A100/L4 or local dry-run).

Generates paired (handwritten-style single-staff PNG, exact ABC ground truth) JSONL training samples
from OpenScore/music21 classical string & orchestral repertoire with realistic handwriting distortions.
"""

from __future__ import annotations

import json
import random
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np
import verovio
from lxml import etree

_FIFTHS_TO_ABC_KEY = {
    -7: "Cb", -6: "Gb", -5: "Db", -4: "Ab", -3: "Eb", -2: "Bb", -1: "F",
    0: "C", 1: "G", 2: "D", 3: "A", 4: "E", 5: "B", 6: "F#", 7: "C#",
}
_SHARP_ORDER = ("F", "C", "G", "D", "A", "E", "B")
_FLAT_ORDER = ("B", "E", "A", "D", "G", "C", "F")


def _key_default_alters(fifths: int) -> dict[str, int]:
    alters = {s: 0 for s in "ABCDEFG"}
    if fifths > 0:
        for s in _SHARP_ORDER[:fifths]:
            alters[s] = 1
    elif fifths < 0:
        for s in _FLAT_ORDER[:-fifths]:
            alters[s] = -1
    return alters


def _pitch_to_abc(step: str, alter: int, octave: int, bar_alters: dict[str, int]) -> str:
    acc = ""
    if bar_alters.get(step, 0) != alter:
        acc = {2: "^^", 1: "^", 0: "=", -1: "_", -2: "__"}.get(alter, "")
        bar_alters[step] = alter
    if octave >= 5:
        base = step.lower() + "'" * (octave - 5)
    else:
        base = step.upper() + "," * (4 - octave)
    return acc + base


def _dur_to_abc_suffix(dur_q: Fraction) -> str:
    # Base unit L:1/8 => quarter = 2, eighth = 1, 16th = /2, half = 4, dotted quarter = 3
    units = dur_q * 2
    if units == 1:
        return ""
    if units.denominator == 1:
        return str(units.numerator)
    if units.numerator == 1:
        return f"/{units.denominator}"
    return f"{units.numerator}/{units.denominator}"


def part_slice_to_abc(part_el: etree._Element, start_idx: int, end_idx: int, *, fifths: int, time_sig: str) -> str | None:
    """Convert a 2..4 measure slice of a single MusicXML <part> into compact canonical ABC."""
    measures = part_el.findall("./measure")[start_idx:end_idx]
    if not measures:
        return None
    divisions = Fraction(1)
    # Recover running divisions up to start_idx
    for m in part_el.findall("./measure")[: start_idx + 1]:
        d = m.findtext("./attributes/divisions")
        if d and int(d.strip()) > 0:
            divisions = Fraction(int(d.strip()))

    key_name = _FIFTHS_TO_ABC_KEY.get(fifths, "C")
    default_alters = _key_default_alters(fifths)
    bar_strs: list[str] = []
    pitched_count = 0

    for m in measures:
        d = m.findtext("./attributes/divisions")
        if d and int(d.strip()) > 0:
            divisions = Fraction(int(d.strip()))
        bar_alters = dict(default_alters)
        toks: list[str] = []
        notes = [n for n in m.findall("./note") if n.find("cue") is None and n.find("grace") is None and (n.findtext("voice") or "1").strip() == "1"]
        i = 0
        while i < len(notes):
            n = notes[i]
            dur_txt = n.findtext("duration")
            if not dur_txt:
                i += 1
                continue
            dur_q = Fraction(int(dur_txt.strip()), 1) / divisions
            suf = _dur_to_abc_suffix(dur_q)

            if n.find("rest") is not None:
                toks.append(f"z{suf}")
                i += 1
                continue

            # Collect simultaneous chord notes (double stops / chords!)
            chord_pitches: list[str] = []
            p0 = n.find("pitch")
            if p0 is not None:
                chord_pitches.append(
                    _pitch_to_abc(
                        (p0.findtext("step") or "C").strip().upper(),
                        int(round(float(p0.findtext("alter") or "0"))),
                        int((p0.findtext("octave") or "4").strip()),
                        bar_alters,
                    )
                )
                pitched_count += 1
            j = i + 1
            while j < len(notes) and notes[j].find("chord") is not None:
                pj = notes[j].find("pitch")
                if pj is not None:
                    chord_pitches.append(
                        _pitch_to_abc(
                            (pj.findtext("step") or "C").strip().upper(),
                            int(round(float(pj.findtext("alter") or "0"))),
                            int((pj.findtext("octave") or "4").strip()),
                            bar_alters,
                        )
                    )
                    pitched_count += 1
                j += 1

            if len(chord_pitches) == 1:
                toks.append(f"{chord_pitches[0]}{suf}")
            elif len(chord_pitches) > 1:
                toks.append(f"[{''.join(chord_pitches)}]{suf}")
            i = j

        if not toks:
            return None
        bar_strs.append(" ".join(toks))

    if pitched_count < 4:
        return None
    return f"X:1\nM:{time_sig}\nL:1/8\nK:{key_name}\n| " + " | ".join(bar_strs) + " |"


def build_slice_musicxml(part_el: etree._Element, start_idx: int, end_idx: int) -> tuple[bytes, int, str] | None:
    """Extract a standalone 1-part MusicXML snippet for measures [start_idx, end_idx)."""
    all_m = part_el.findall("./measure")
    if end_idx > len(all_m):
        return None

    # Gather running attributes up to start_idx
    divisions = "4"
    fifths = 0
    beats, btype = "4", "4"
    clef_sign, clef_line = "G", "2"
    for m in all_m[: start_idx + 1]:
        attr = m.find("./attributes")
        if attr is None:
            continue
        if attr.findtext("divisions"):
            divisions = attr.findtext("divisions").strip()
        if attr.findtext("key/fifths") is not None:
            fifths = int(attr.findtext("key/fifths").strip())
        if attr.find("time") is not None:
            beats = (attr.findtext("time/beats") or "4").strip()
            btype = (attr.findtext("time/beat-type") or "4").strip()
        if attr.find("clef") is not None:
            clef_sign = (attr.findtext("clef/sign") or "G").strip()
            clef_line = (attr.findtext("clef/line") or "2").strip()

    root = etree.Element("score-partwise", version="4.0")
    pl = etree.SubElement(root, "part-list")
    sp = etree.SubElement(pl, "score-part", id="P1")
    etree.SubElement(sp, "part-name").text = ""
    new_part = etree.SubElement(root, "part", id="P1")

    for offset, orig_m in enumerate(all_m[start_idx:end_idx], start=1):
        m_copy = etree.fromstring(etree.tostring(orig_m))
        m_copy.set("number", str(offset))
        if offset == 1:
            attr = m_copy.find("./attributes")
            if attr is None:
                attr = etree.Element("attributes")
                m_copy.insert(0, attr)
            if attr.find("divisions") is None:
                etree.SubElement(attr, "divisions").text = divisions
            if attr.find("key") is None:
                k = etree.SubElement(attr, "key")
                etree.SubElement(k, "fifths").text = str(fifths)
            if attr.find("time") is None:
                t = etree.SubElement(attr, "time")
                etree.SubElement(t, "beats").text = beats
                etree.SubElement(t, "beat-type").text = btype
            if attr.find("clef") is None:
                c = etree.SubElement(attr, "clef")
                etree.SubElement(c, "sign").text = clef_sign
                etree.SubElement(c, "line").text = clef_line
        new_part.append(m_copy)

    xml_b = etree.tostring(root, xml_declaration=True, encoding="UTF-8")
    return xml_b, fifths, f"{beats}/{btype}"


def apply_handwritten_augmentation(bgr: np.ndarray, rng: random.Random) -> np.ndarray:
    """Synthesize realistic classical handwriting & archival scan imperfections (elastic warp, ink, skew, grain)."""
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    # 1. Elastic displacement field simulating hand-drawn organic jitter on stems, beams, noteheads & staves
    alpha = rng.uniform(1.8, 4.8)
    sigma = rng.uniform(14.0, 28.0)
    dx = cv2.GaussianBlur((np.random.RandomState(rng.randint(0, 10**6)).rand(h, w).astype(np.float32) * 2 - 1), (0, 0), sigma) * alpha
    dy = cv2.GaussianBlur((np.random.RandomState(rng.randint(0, 10**6)).rand(h, w).astype(np.float32) * 2 - 1), (0, 0), sigma) * alpha
    grid_x, grid_y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    warped = cv2.remap(gray, grid_x + dx, grid_y + dy, interpolation=cv2.INTER_LINEAR, borderValue=255)

    # 2. Random slight pen-nib thickness variation (erosion = thicker ink; dilation = lighter pencil)
    mode = rng.choice(["ink_thick", "normal", "pencil_thin"])
    if mode == "ink_thick":
        warped = cv2.erode(warped, np.ones((2, 2), np.uint8), iterations=1)
    elif mode == "pencil_thin":
        warped = cv2.dilate(warped, np.ones((2, 2), np.uint8), iterations=1)

    # 3. Random skew/tilt (-2.5 to +2.5 degrees)
    angle = rng.uniform(-2.5, 2.5)
    M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
    warped = cv2.warpAffine(warped, M, (w, h), flags=cv2.INTER_CUBIC, borderValue=255)

    # 4. Paper warmth + uneven vignette lighting + subtle archival speckle
    tint = rng.choice([(255, 255, 255), (244, 248, 252), (236, 244, 250), (242, 242, 242)])
    out = np.stack(
        [
            np.clip(warped.astype(np.float32) * (tint[0] / 255.0), 0, 255),
            np.clip(warped.astype(np.float32) * (tint[1] / 255.0), 0, 255),
            np.clip(warped.astype(np.float32) * (tint[2] / 255.0), 0, 255),
        ],
        axis=-1,
    )
    noise = np.random.RandomState(rng.randint(0, 10**6)).normal(0, rng.uniform(2.0, 9.0), out.shape)
    out = np.clip(out + noise, 0, 255).astype(np.uint8)
    if rng.random() < 0.45:
        out = cv2.GaussianBlur(out, (3, 3), rng.uniform(0.3, 0.7))
    return out


def dry_run_generate(output_dir: Path, max_samples: int = 8) -> Path:
    """Locally verifiable dry-run generator using built-in music21 corpus + offline Verovio."""
    from music21 import corpus
    from symscore.render import render_musicxml_svgs, render_svg_to_png
    from symscore.validator import parse_musicxml

    output_dir.mkdir(parents=True, exist_ok=True)
    imgs_dir = output_dir / "images"
    imgs_dir.mkdir(exist_ok=True)
    jsonl_path = output_dir / "train_dryrun.jsonl"

    rng = random.Random(2026)
    records: list[dict] = []
    sources = []
    for comp in ("beethoven", "mozart", "haydn"):
        for cp in corpus.getComposer(comp):
            if str(cp).lower().endswith((".mxl", ".xml", ".musicxml")):
                sources.append(Path(cp))
                break

    for src in sources:
        if len(records) >= max_samples:
            break
        root = parse_musicxml(src)
        for p_idx, part in enumerate(root.findall("./part")):
            n_bars = len(part.findall("./measure"))
            for start in range(0, min(n_bars - 3, 16), 4):
                if len(records) >= max_samples:
                    break
                built = build_slice_musicxml(part, start, start + 4)
                if built is None:
                    continue
                xml_b, fifths, ts = built
                abc = part_slice_to_abc(part, start, start + 4, fifths=fifths, time_sig=ts)
                if not abc:
                    continue
                svgs = render_musicxml_svgs(xml_b, max_pages=1, scale=44, page_width=1800, adjust_page_height=True)["svgs"]
                if not svgs:
                    continue
                raw_png = imgs_dir / f"raw_{len(records):05d}.png"
                render_svg_to_png(svgs[0], raw_png, dpi=180)
                bgr = cv2.imread(str(raw_png))
                if bgr is None:
                    continue
                # Tight crop vertical whitespace around rendered staff
                g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                ys = np.where((g < 220).any(axis=1))[0]
                if len(ys) < 20:
                    continue
                y0, y1 = max(0, int(ys[0]) - 24), min(bgr.shape[0], int(ys[-1]) + 24)
                cropped = bgr[y0:y1, :]
                aug = apply_handwritten_augmentation(cropped, rng)
                final_png = imgs_dir / f"sample_{len(records):05d}.png"
                cv2.imwrite(str(final_png), aug)
                raw_png.unlink(missing_ok=True)
                records.append({"image": str(final_png), "abc": abc, "source": f"{Path(src).name}:P{p_idx + 1}:{start + 1}-{start + 4}"})

    with jsonl_path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return jsonl_path


if __name__ == "__main__":
    p = dry_run_generate(Path("scratch_tier3_dryrun"), max_samples=6)
    print("Dry-run generated:", p, "lines:", len(p.read_text(encoding="utf-8").splitlines()))
