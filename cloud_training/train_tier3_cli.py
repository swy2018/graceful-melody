"""Headless Tier 3 Handwritten Orchestral OMR Trainer for Google Colab CLI (A100/L4).

Designed to run non-interactively via `google-colab-cli`:
  1. Verifies GPU & installs system/Python deps if needed.
  2. Clones CC0 OpenScore StringQuartets + loads music21 classical corpus.
  3. Synthesizes 36,000+ multi-style handwritten orchestral staff images (parallel CPU).
  4. Fine-tunes Qwen2.5-VL LoRA (bf16) with exact assistant-turn token loss masking.
  5. Evaluates on held-out handwritten samples & zips final LoRA adapter for download.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import random
import shutil
import subprocess
import sys
import time
import zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from fractions import Fraction
from pathlib import Path

WORK_ROOT = Path("/content/tier3_work")
DATA_DIR = WORK_ROOT / "data"
CKPT_DIR = WORK_ROOT / "checkpoints"
EXPORT_DIR = WORK_ROOT / "export_handwritten_omr"
STATUS_FILE = WORK_ROOT / "status.json"
ZIP_OUT = WORK_ROOT / "symscore_tier3_lora.zip"
PROMPT = "Transcribe this single handwritten orchestral staff into exact ABC notation."


def write_status(phase: str, **extra: object) -> None:
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    payload = {"phase": phase, "updated_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), **extra}
    STATUS_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def ensure_deps() -> None:
    write_status("installing_deps")
    subprocess.run("apt-get -qq update && apt-get -qq install -y libcairo2-dev git-lfs", shell=True, check=True)
    pkgs = [
        "transformers>=4.49.0",
        "peft>=0.14.0",
        "accelerate>=1.3.0",
        "bitsandbytes>=0.45.0",
        "qwen-vl-utils>=0.0.10",
        "verovio>=6.0.0",
        "cairosvg>=2.7.0",
        "music21>=9.3.0",
        "lxml",
        "opencv-python-headless",
        "datasets",
        "tqdm",
    ]
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", *pkgs], check=True)


# ---------- Dataset Synthesis ----------
_FIFTHS_TO_ABC_KEY = {
    -7: "Cb", -6: "Gb", -5: "Db", -4: "Ab", -3: "Eb", -2: "Bb", -1: "F",
    0: "C", 1: "G", 2: "D", 3: "A", 4: "E", 5: "B", 6: "F#", 7: "C#",
}
_SHARP_ORDER = ("F", "C", "G", "D", "A", "E", "B")
_FLAT_ORDER = ("B", "E", "A", "D", "G", "C", "F")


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


def _slice_to_abc_and_xml(part_el, start_idx: int, end_idx: int):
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
    bars_abc, pitched = [], 0
    root = etree.Element("score-partwise", version="4.0")
    pl = etree.SubElement(root, "part-list")
    sp = etree.SubElement(pl, "score-part", id="P1")
    etree.SubElement(sp, "part-name").text = ""
    np_el = etree.SubElement(root, "part", id="P1")

    for off, orig_m in enumerate(all_m[start_idx:end_idx], start=1):
        d_txt = orig_m.findtext("./attributes/divisions")
        if d_txt and int(d_txt.strip()) > 0:
            div_frac = Fraction(int(d_txt.strip()))
        bar_alt = dict(default_alt)
        notes = [
            n for n in orig_m.findall("./note")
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
                cp.append(_pitch_to_abc(
                    (p0.findtext("step") or "C").upper(),
                    int(round(float(p0.findtext("alter") or "0"))),
                    int(p0.findtext("octave") or "4"),
                    bar_alt,
                ))
                pitched += 1
            j = i + 1
            while j < len(notes) and notes[j].find("chord") is not None:
                pj = notes[j].find("pitch")
                if pj is not None:
                    cp.append(_pitch_to_abc(
                        (pj.findtext("step") or "C").upper(),
                        int(round(float(pj.findtext("alter") or "0"))),
                        int(pj.findtext("octave") or "4"),
                        bar_alt,
                    ))
                    pitched += 1
                j += 1
            if len(cp) == 1:
                toks.append(f"{cp[0]}{suf}")
            elif len(cp) > 1:
                toks.append(f"[{''.join(cp)}]{suf}")
            i = j
        if not toks:
            return None
        bars_abc.append(" ".join(toks))

        mc = etree.fromstring(etree.tostring(orig_m))
        mc.set("number", str(off))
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
        np_el.append(mc)

    if pitched < 5 or pitched > 90:
        return None
    clef_tag = "" if (c_sign == "G" and c_line == "2") else f" clef={'alto' if c_sign == 'C' else 'bass'}"
    abc = f"X:1\nM:{beats}/{btype}\nL:1/8\nK:{_FIFTHS_TO_ABC_KEY.get(fifths, 'C')}{clef_tag}\n| " + " | ".join(bars_abc) + " |"
    return abc, etree.tostring(root, xml_declaration=True, encoding="UTF-8").decode("utf-8")


def _augment_handwritten(bgr, rng: random.Random):
    import cv2
    import numpy as np

    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    alpha = rng.uniform(2.0, 6.0)
    sigma = rng.uniform(12.0, 26.0)
    rs = np.random.RandomState(rng.randint(0, 10**6))
    dx = cv2.GaussianBlur((rs.rand(h, w).astype(np.float32) * 2 - 1), (0, 0), sigma) * alpha
    dy = cv2.GaussianBlur((rs.rand(h, w).astype(np.float32) * 2 - 1), (0, 0), sigma) * alpha
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    warped = cv2.remap(gray, gx + dx, gy + dy, interpolation=cv2.INTER_LINEAR, borderValue=255)
    pen = rng.choice(["thick", "normal", "thin_pencil"])
    if pen == "thick":
        warped = cv2.erode(warped, np.ones((2, 2), np.uint8), iterations=1)
    elif pen == "thin_pencil":
        warped = cv2.dilate(warped, np.ones((2, 2), np.uint8), iterations=1)
    ang = rng.uniform(-3.0, 3.0)
    m_rot = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), ang, 1.0)
    warped = cv2.warpAffine(warped, m_rot, (w, h), flags=cv2.INTER_CUBIC, borderValue=255)
    tint = rng.choice([(255, 255, 255), (242, 248, 252), (232, 242, 250), (238, 238, 238)])
    out = np.stack([np.clip(warped * (c / 255.0), 0, 255) for c in tint], axis=-1)
    out = np.clip(out + rs.normal(0, rng.uniform(2.0, 11.0), out.shape), 0, 255).astype(np.uint8)
    if rng.random() < 0.5:
        out = cv2.GaussianBlur(out, (3, 3), rng.uniform(0.3, 0.8))
    return out


def _process_score_worker(args):
    import cairosvg
    import cv2
    import numpy as np
    import verovio

    score_path_str, out_img_dir_str, max_per_score, seed = args
    rng = random.Random(seed)
    out_img_dir = Path(out_img_dir_str)
    tk = verovio.toolkit()
    tk.setOptions({"scale": 42, "pageWidth": 1750, "adjustPageHeight": True, "footer": "none", "header": "none", "breaks": "none"})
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
                res = _slice_to_abc_and_xml(part, st, st + span)
                if not res:
                    continue
                abc, xml_str = res
                if not tk.loadData(xml_str):
                    continue
                svg = tk.renderToSVG(1)
                png_bytes = cairosvg.svg2png(bytestring=svg.encode("utf-8"), output_width=1024, background_color="white")
                arr = np.frombuffer(png_bytes, np.uint8)
                bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                if bgr is None:
                    continue
                g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                ys = np.where((g < 225).any(axis=1))[0]
                if len(ys) < 20:
                    continue
                crop = bgr[max(0, int(ys[0]) - 18): min(bgr.shape[0], int(ys[-1]) + 18), :]
                for aug_i in range(2):
                    aug = _augment_handwritten(crop, rng)
                    fname = f"{Path(score_path_str).stem}_p{p_idx}_m{st}_a{aug_i}_{seed}.jpg"
                    fpath = out_img_dir / fname
                    cv2.imwrite(str(fpath), aug, [cv2.IMWRITE_JPEG_QUALITY, 90])
                    recs.append({"image": str(fpath), "abc": abc})
                    if len(recs) >= max_per_score * 2:
                        return recs
    except Exception:
        pass
    return recs


def build_dataset(num_train: int, num_eval: int) -> tuple[Path, Path]:
    img_dir = DATA_DIR / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    train_jsonl = DATA_DIR / "train.jsonl"
    eval_jsonl = DATA_DIR / "eval.jsonl"
    if train_jsonl.exists() and eval_jsonl.exists():
        n_tr = sum(1 for _ in train_jsonl.open("r", encoding="utf-8"))
        n_ev = sum(1 for _ in eval_jsonl.open("r", encoding="utf-8"))
        print(f"Reusing existing dataset: train={n_tr}, eval={n_ev}")
        return train_jsonl, eval_jsonl

    write_status("cloning_corpus")
    openscore_dir = Path("/content/openscore_sq")
    if not openscore_dir.exists():
        subprocess.run(["git", "clone", "--depth", "1", "https://github.com/OpenScore/StringQuartets.git", str(openscore_dir)], check=True)

    mxl_files = list(openscore_dir.rglob("*.mxl")) + list(openscore_dir.rglob("*.musicxml")) + list(openscore_dir.rglob("*.xml"))
    from music21 import corpus
    for comp in ("beethoven", "mozart", "haydn", "bach", "corelli", "handel"):
        for p in corpus.getComposer(comp):
            if str(p).lower().endswith((".mxl", ".xml", ".musicxml")):
                mxl_files.append(Path(p))
    mxl_files = sorted({p.resolve() for p in mxl_files})
    print(f"Collected {len(mxl_files)} classical scores.")

    write_status("synthesizing_dataset", target_samples=num_train + num_eval, source_scores=len(mxl_files))
    per_score = max(10, (num_train + num_eval) // max(1, len(mxl_files) * 2) + 4)
    jobs = [(str(p), str(img_dir), per_score, idx + 1000) for idx, p in enumerate(mxl_files)]
    all_recs = []
    workers = min(10, os.cpu_count() or 4)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_process_score_worker, j) for j in jobs]
        done_cnt = 0
        for f in as_completed(futs):
            all_recs.extend(f.result())
            done_cnt += 1
            if done_cnt % 25 == 0 or len(all_recs) >= num_train + num_eval:
                print(f"[synth] scores={done_cnt}/{len(futs)} samples={len(all_recs)}", flush=True)
                write_status("synthesizing_dataset", done_scores=done_cnt, total_scores=len(futs), samples=len(all_recs))
            if len(all_recs) >= num_train + num_eval:
                break

    random.Random(42).shuffle(all_recs)
    eval_recs = all_recs[:num_eval]
    train_recs = all_recs[num_eval: num_eval + num_train]
    train_jsonl.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in train_recs), encoding="utf-8")
    eval_jsonl.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in eval_recs), encoding="utf-8")
    print(f"Dataset ready: train={len(train_recs)}, eval={len(eval_recs)}", flush=True)
    return train_jsonl, eval_jsonl


def _find_subsequence_end(seq: list[int], pattern: list[int]) -> int:
    """Return index immediately AFTER the last occurrence of `pattern` in `seq`, or -1."""
    plen = len(pattern)
    for idx in range(len(seq) - plen, -1, -1):
        if seq[idx: idx + plen] == pattern:
            return idx + plen
    return -1


def train_and_eval(train_jsonl: Path, eval_jsonl: Path, base_model_override: str | None, epochs: int) -> None:
    import torch
    from peft import LoraConfig, get_peft_model
    from PIL import Image
    from torch.utils.data import Dataset
    from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration, Trainer, TrainerCallback, TrainingArguments

    assert torch.cuda.is_available(), "CUDA GPU not detected!"
    gpu_name = torch.cuda.get_device_name(0)
    vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
    cc_major, _ = torch.cuda.get_device_capability(0)
    use_bf16 = cc_major >= 8 and torch.cuda.is_bf16_supported()
    if cc_major >= 8:
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
    use_4bit = vram_gb < 20.0
    base_model = base_model_override or "Qwen/Qwen2.5-VL-3B-Instruct"
    batch_size = 8 if vram_gb >= 70 else (4 if vram_gb >= 38 else 2)
    grad_accum = max(1, 32 // batch_size)
    print(f"GPU: {gpu_name} ({vram_gb:.1f} GB, bf16={use_bf16}, 4bit={use_4bit}) | Model: {base_model} | bs={batch_size}x{grad_accum}={batch_size * grad_accum}", flush=True)
    write_status("loading_model", gpu=gpu_name, vram_gb=round(vram_gb, 1), base_model=base_model, bf16=use_bf16, qlora_4bit=use_4bit)

    class StaffOmrDataset(Dataset):
        def __init__(self, jsonl_path: Path):
            self.rows = [json.loads(ln) for ln in jsonl_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        def __len__(self):
            return len(self.rows)
        def __getitem__(self, idx):
            return self.rows[idx]

    processor = AutoProcessor.from_pretrained(base_model, min_pixels=128 * 28 * 28, max_pixels=384 * 28 * 28)
    load_kwargs = {"device_map": "auto", "attn_implementation": "sdpa"}
    if use_4bit:
        from transformers import BitsAndBytesConfig
        load_kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16 if use_bf16 else torch.float16,
        )
    else:
        load_kwargs["dtype"] = torch.bfloat16 if use_bf16 else torch.float16

    model = Qwen2_5_VLForConditionalGeneration.from_pretrained(base_model, **load_kwargs)
    model.config.use_cache = False
    model.gradient_checkpointing_enable()
    if use_4bit:
        from peft import prepare_model_for_kbit_training
        model = prepare_model_for_kbit_training(model)

    lora_cfg = LoraConfig(
        r=32, lora_alpha=64, lora_dropout=0.05, bias="none", task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()

    # Exact token pattern for Qwen2.5-VL assistant header: "<|im_start|>assistant\n"
    assistant_marker_ids = processor.tokenizer.encode("<|im_start|>assistant\n", add_special_tokens=False)
    pad_id = processor.tokenizer.pad_token_id

    def collate_fn(batch):
        texts, images = [], []
        for item in batch:
            im = Image.open(item["image"]).convert("RGB")
            images.append(im)
            conv = [
                {"role": "user", "content": [{"type": "image", "image": im}, {"type": "text", "text": PROMPT}]},
                {"role": "assistant", "content": [{"type": "text", "text": item["abc"]}]},
            ]
            texts.append(processor.apply_chat_template(conv, tokenize=False, add_generation_prompt=False))

        inputs = processor(text=texts, images=images, padding=True, return_tensors="pt")
        labels = inputs["input_ids"].clone()
        for i in range(labels.size(0)):
            seq = labels[i].tolist()
            ans_start = _find_subsequence_end(seq, assistant_marker_ids)
            if ans_start <= 0:
                labels[i, :] = -100
            else:
                labels[i, :ans_start] = -100
        if pad_id is not None:
            labels[labels == pad_id] = -100
        inputs["labels"] = labels
        return inputs

    class StatusCallback(TrainerCallback):
        def on_log(self, args, state, control, logs=None, **kwargs):
            if logs:
                write_status(
                    "training",
                    gpu=gpu_name,
                    base_model=base_model,
                    step=state.global_step,
                    max_steps=state.max_steps,
                    epoch=round(float(state.epoch or 0.0), 3),
                    loss=logs.get("loss"),
                    lr=logs.get("learning_rate"),
                )

    train_ds = StaffOmrDataset(train_jsonl)
    CKPT_DIR.mkdir(parents=True, exist_ok=True)
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)

    train_args = TrainingArguments(
        output_dir=str(CKPT_DIR),
        num_train_epochs=epochs,
        per_device_train_batch_size=batch_size,
        gradient_accumulation_steps=grad_accum,
        learning_rate=1.5e-4,
        lr_scheduler_type="cosine",
        warmup_steps=45,
        bf16=use_bf16,
        fp16=not use_bf16,
        tf32=cc_major >= 8,
        optim="paged_adamw_8bit" if use_4bit else "adamw_torch_fused",
        logging_steps=10,
        save_strategy="steps",
        save_steps=100,
        save_total_limit=2,
        dataloader_num_workers=min(6, os.cpu_count() or 2),
        dataloader_pin_memory=True,
        remove_unused_columns=False,
        report_to="none",
    )

    trainer = Trainer(
        model=model,
        args=train_args,
        train_dataset=train_ds,
        data_collator=collate_fn,
        callbacks=[StatusCallback()],
    )
    last_ckpt = sorted(CKPT_DIR.glob("checkpoint-*"), key=lambda p: int(p.name.split("-")[-1]))
    resume = str(last_ckpt[-1]) if last_ckpt else None
    print("Resume checkpoint:", resume or "fresh start", flush=True)
    write_status("training_started", gpu=gpu_name, base_model=base_model, train_samples=len(train_ds))
    trainer.train(resume_from_checkpoint=resume)

    # Save LoRA adapter
    model.save_pretrained(str(EXPORT_DIR))
    processor.save_pretrained(str(EXPORT_DIR))

    # Evaluate on 60 held-out samples
    write_status("evaluating", gpu=gpu_name, base_model=base_model)
    def ned_sim(a: str, b: str) -> float:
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

    model.eval()
    eval_rows = [json.loads(ln) for ln in eval_jsonl.read_text(encoding="utf-8").splitlines()][:60]
    sims = []
    for row in eval_rows:
        im = Image.open(row["image"]).convert("RGB")
        msgs = [{"role": "user", "content": [{"type": "image", "image": im}, {"type": "text", "text": PROMPT}]}]
        txt = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        inp = processor(text=[txt], images=[im], return_tensors="pt").to(model.device)
        with torch.no_grad():
            out = model.generate(**inp, max_new_tokens=384, do_sample=False)
        pred = processor.batch_decode(out[:, inp.input_ids.shape[1]:], skip_special_tokens=True)[0].strip()
        sims.append(ned_sim(pred, row["abc"]))

    avg_acc = sum(sims) / max(1, len(sims)) * 100.0
    (EXPORT_DIR / "symscore_model_meta.json").write_text(
        json.dumps(
            {
                "base_model": base_model,
                "train_samples": len(train_ds),
                "eval_samples": len(sims),
                "eval_abc_accuracy_pct": round(avg_acc, 2),
                "format": "abc",
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Zip export folder for single-command `colab download`
    if ZIP_OUT.exists():
        ZIP_OUT.unlink()
    shutil.make_archive(str(ZIP_OUT.with_suffix("")), "zip", root_dir=str(EXPORT_DIR))
    print(f"DONE! Eval ABC Accuracy: {avg_acc:.2f}% | Bundle: {ZIP_OUT} ({ZIP_OUT.stat().st_size / (1024**2):.1f} MB)", flush=True)
    write_status(
        "completed",
        gpu=gpu_name,
        base_model=base_model,
        train_samples=len(train_ds),
        eval_abc_accuracy_pct=round(avg_acc, 2),
        zip_path=str(ZIP_OUT),
        zip_mb=round(ZIP_OUT.stat().st_size / (1024 ** 2), 2),
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=36000)
    parser.add_argument("--eval-samples", type=int, default=400)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--base-model", type=str, default=None)
    parser.add_argument("--skip-deps", action="store_true")
    args = parser.parse_args()

    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    if not args.skip_deps:
        ensure_deps()
    train_jsonl, eval_jsonl = build_dataset(args.samples, args.eval_samples)
    train_and_eval(train_jsonl, eval_jsonl, args.base_model, args.epochs)


if __name__ == "__main__":
    main()
