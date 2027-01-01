"""Tier 1 Cloud Benchmark: Evaluate off-the-shelf HuggingFace SOTA OMR models
(rokotmidi/rokot-omr-2b [Qwen3-VL-2B, #1 IMSLP] & PRAIG/SMT++ [ConvNeXt+Transformer])
directly on real handwritten Sixiangqu (Vio. 1 p1) + scanned Beethoven V1 + synthetic Canon GT."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

WORK = Path("/content/tier1_eval")
INPUT_ZIP = Path("/content/tier1_bench_inputs.zip")
OUT_JSON = WORK / "tier1_results.json"


def _parse_abc_stats(abc_text: str) -> dict:
    """Parse ABC via music21 to verify structural validity and count measures/notes/clefs."""
    from music21 import converter

    m = re.search(r"```(?:abc)?\s*(.*?)```", abc_text, re.S | re.I)
    clean = (m.group(1) if m else abc_text).strip()
    if "X:" not in clean:
        clean = f"X:1\nM:2/4\nL:1/8\nK:C\n{clean}"
    try:
        sc = converter.parse(clean, format="abc")
        parts = list(sc.parts)
        measures = list(parts[0].getElementsByClass("Measure")) if parts else []
        notes = list(sc.recurse().notes)
        rests = [el for el in sc.recurse().notesAndRests if el.isRest]
        chords = [n for n in notes if n.isChord]
        pitches = []
        for n in notes:
            if n.isChord:
                pitches.extend([p.midi for p in n.pitches])
            else:
                pitches.append(n.pitch.midi)
        high_pos = sum(1 for p in pitches if p >= 84)  # C6+ (2+ ledger lines)
        return {
            "parse_ok": True,
            "measures": len(measures),
            "note_events": len(notes),
            "pitch_count": len(pitches),
            "chords_double_stops": len(chords),
            "rests": len(rests),
            "high_position_notes_C6_plus": high_pos,
            "max_midi": max(pitches) if pitches else None,
        }
    except Exception as exc:
        bar_est = len(re.findall(r"\|", clean))
        return {
            "parse_ok": False,
            "error": str(exc)[:180],
            "barline_tokens": bar_est,
        }


def eval_rokot_omr_2b(inp_dir: Path) -> dict:
    import torch
    from PIL import Image
    from transformers import AutoModelForImageTextToText, AutoProcessor

    model_id = "rokotmidi/rokot-omr-2b"
    t0 = time.perf_counter()
    print(f"\n[Tier 1] Loading {model_id}...", flush=True)
    cc_major, _ = torch.cuda.get_device_capability(0)
    dtype = torch.bfloat16 if cc_major >= 8 else torch.float16
    processor = AutoProcessor.from_pretrained(model_id)
    model = AutoModelForImageTextToText.from_pretrained(
        model_id, dtype=dtype, device_map="auto"
    )
    model.eval()
    load_s = round(time.perf_counter() - t0, 2)
    print(f"[Tier 1] Loaded {model_id} in {load_s}s (dtype={dtype})", flush=True)

    def infer_strip(img_path: Path) -> tuple[str, float]:
        t1 = time.perf_counter()
        im = Image.open(img_path).convert("RGB")
        # Resize width to ~1400px as recommended by rokot-omr-2b README
        if im.width > 1450:
            nh = max(64, int(im.height * 1400 / im.width))
            im = im.resize((1400, nh), Image.LANCZOS)
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": im},
                    {"type": "text", "text": "Transcribe this staff to rokot-ABC."},
                ],
            }
        ]
        inputs = processor.apply_chat_template(
            messages,
            tokenize=True,
            add_generation_prompt=True,
            return_dict=True,
            return_tensors="pt",
        ).to(model.device)
        with torch.no_grad():
            out = model.generate(**inputs, max_new_tokens=900, do_sample=False)
        txt = processor.decode(
            out[0][inputs["input_ids"].shape[1] :], skip_special_tokens=True
        ).strip()
        return txt, round(time.perf_counter() - t1, 2)

    sxq_strips = sorted((inp_dir / "sixiangqu_strips").glob("*.png"))
    sxq_results = []
    tot_measures = 0
    tot_notes = 0
    tot_chords = 0
    tot_high = 0
    ok_strips = 0
    t_sxq = time.perf_counter()
    for sp in sxq_strips:
        abc, dt = infer_strip(sp)
        st = _parse_abc_stats(abc)
        if st.get("parse_ok"):
            ok_strips += 1
            tot_measures += st["measures"]
            tot_notes += st["note_events"]
            tot_chords += st["chords_double_stops"]
            tot_high += st["high_position_notes_C6_plus"]
        print(f"  [rokot-2b] {sp.name} ({dt}s): {st}", flush=True)
        print(f"    ABC preview: {abc[:160].replace(chr(10), ' / ')}", flush=True)
        sxq_results.append({"strip": sp.name, "elapsed_s": dt, "stats": st, "abc": abc})

    # Also test 2 strips of printed Beethoven V1 scan
    beeth_strips = sorted((inp_dir / "beethoven_strips").glob("*.png"))[:3]
    beeth_results = []
    for sp in beeth_strips:
        abc, dt = infer_strip(sp)
        st = _parse_abc_stats(abc)
        print(f"  [rokot-2b] {sp.name} ({dt}s): {st}", flush=True)
        beeth_results.append({"strip": sp.name, "elapsed_s": dt, "stats": st, "abc": abc})

    # Save full merged Sixiangqu ABC for inspection
    (WORK / "rokot_2b_sixiangqu_p1.abc").write_text(
        "\n\n% --- NEXT STAFF ---\n\n".join(r["abc"] for r in sxq_results),
        encoding="utf-8",
    )

    del model
    torch.cuda.empty_cache()

    return {
        "model_id": model_id,
        "load_seconds": load_s,
        "sixiangqu_p1": {
            "total_strips": len(sxq_strips),
            "valid_abc_strips": ok_strips,
            "total_measures": tot_measures,
            "total_note_events": tot_notes,
            "total_chords_double_stops": tot_chords,
            "high_position_notes_C6_plus": tot_high,
            "elapsed_seconds": round(time.perf_counter() - t_sxq, 2),
            "strips": sxq_results,
        },
        "beethoven_v1_sample": beeth_results,
    }


def eval_praig_smt(inp_dir: Path) -> dict:
    """Evaluate MIT-licensed PRAIG/smt-fp-polish-scores & antoniorv6/smt-camera-grandstaff."""
    import cv2
    import numpy as np
    import torch

    smt_dir = Path("/content/SMT_repo")
    if not smt_dir.exists():
        subprocess.run(
            ["git", "clone", "--depth", "1", "https://github.com/antoniorv6/SMT.git", str(smt_dir)],
            check=True,
        )
    sys.path.insert(0, str(smt_dir))

    from music21 import converter
    from smt_model import SMTModelForCausalLM

    results = {}
    for repo_id, mode in [
        ("antoniorv6/smt-camera-grandstaff", "strips"),
        ("PRAIG/smt-fp-polish-scores", "fullpage"),
    ]:
        t0 = time.perf_counter()
        print(f"\n[Tier 1] Loading SMT {repo_id} ({mode})...", flush=True)
        try:
            model = SMTModelForCausalLM.from_pretrained(repo_id).to("cuda")
            model.eval()
            if mode == "fullpage":
                img = cv2.imread(str(inp_dir / "sixiangqu_p1.png"))
                preds, _ = model.predict(img, convert_to_str=True)
                kern_txt = preds if isinstance(preds, str) else "".join(preds)
                parse_ok, measures, notes = False, 0, 0
                try:
                    sc = converter.parseData(kern_txt, format="humdrum")
                    parse_ok = True
                    measures = len(list(sc.parts[0].getElementsByClass("Measure"))) if sc.parts else 0
                    notes = len(list(sc.recurse().notes))
                except Exception:
                    pass
                results[repo_id] = {
                    "ok": True,
                    "elapsed_s": round(time.perf_counter() - t0, 2),
                    "kern_chars": len(kern_txt),
                    "parse_ok": parse_ok,
                    "measures": measures,
                    "notes": notes,
                    "preview": kern_txt[:300],
                }
                print(f"  [SMT {repo_id}] chars={len(kern_txt)} parse_ok={parse_ok} measures={measures} notes={notes}", flush=True)
            else:
                sxq_strips = sorted((inp_dir / "sixiangqu_strips").glob("*.png"))[:4]
                strip_outs = []
                for sp in sxq_strips:
                    img = cv2.imread(str(sp))
                    preds, _ = model.predict(img, convert_to_str=True)
                    kt = preds if isinstance(preds, str) else "".join(preds)
                    strip_outs.append({"strip": sp.name, "kern_chars": len(kt), "preview": kt[:140]})
                    print(f"  [SMT {repo_id}] {sp.name} chars={len(kt)} prev={kt[:80].replace(chr(10),' ')}", flush=True)
                results[repo_id] = {
                    "ok": True,
                    "elapsed_s": round(time.perf_counter() - t0, 2),
                    "strips_tested": strip_outs,
                }
            del model
            torch.cuda.empty_cache()
        except Exception as exc:
            results[repo_id] = {"ok": False, "error": str(exc)[:300]}
            print(f"  [SMT {repo_id}] ERROR: {exc}", flush=True)
    return results


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    inp_dir = WORK / "inputs"
    inp_dir.mkdir(exist_ok=True)
    with zipfile.ZipFile(INPUT_ZIP, "r") as zf:
        zf.extractall(inp_dir)

    # Ensure latest transformers (for Qwen3-VL), music21, SMT deps, and verify smashcima
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-q", "-U", "transformers>=4.51.0", "accelerate", "music21", "qwen-vl-utils", "loguru", "timm", "einops"],
        check=True,
    )

    out = {"evaluated_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())}
    out["rokot_omr_2b"] = eval_rokot_omr_2b(inp_dir)
    out["praig_smt"] = eval_praig_smt(inp_dir)

    OUT_JSON.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\nTIER1_EVAL_COMPLETE:", OUT_JSON, flush=True)


if __name__ == "__main__":
    main()
