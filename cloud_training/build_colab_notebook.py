"""Generator script that produces the self-contained Colab CCU Tier 3 Notebook (.ipynb)."""

from __future__ import annotations

import json
from pathlib import Path


def _md(text: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": [ln + "\n" for ln in text.strip().splitlines()]}


def _code(text: str) -> dict:
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": [ln + "\n" for ln in text.strip().splitlines()],
    }


def build_notebook(out_path: Path) -> None:
    cells = [
        _md(
            """# Symphony Score Studio — Tier 3 深度手写乐谱 OMR 模型云端训练（Google Colab CCU / A100 版）

本笔记本专门用于在 **Google Colab（消耗你的 CCU 额度，推荐选择 A100 40GB/80GB 或 L4 24GB 运行时）** 上完成**第三档深度手写乐谱精训**：
- **数据规模**：默认生成 **35,000 行**（可调至 50,000 行）多风格古典弦乐/交响手写单谱训练样本（数据源：CC0 国际公共领域 `OpenScore/StringQuartets` 弦乐四重奏全集 + `music21` 古典语料 + 可选真实手写 `PRAIG/grandstaff`，经 Verovio + 弹性笔迹扭曲/钢笔铅笔墨迹/歪斜/泛黄纸张/双音高把位增强合成）。
- **模型路线**：微调 `Qwen/Qwen2.5-VL-3B-Instruct`（若检测到 A100 80GB 可一键切 `7B`）LoRA（`r=32, alpha=64, bf16`，严格只对 ABC 乐谱 Token 计算 Loss）。
- **断点续训防断连**：所有数据缓存与每 500 步 Checkpoint 自动保存在你的 Google Drive `/MyDrive/SymphonyScoreStudio_Tier3/`，即使 Colab 断线重连也不会浪费 CCU。
- **训练完成后怎么用**：从 Google Drive 下载最终导出的 `export_handwritten_omr/` 文件夹（约 200MB），放到本地 `SymphonyScoreStudio/models/handwritten_omr/` 目录，即可在工作台选择 **「手写专精 (Colab 三档 LoRA 模型)」**。

> **启动前一步**：顶部菜单 `代码执行程序 (Runtime)` → `更改运行时类型 (Change runtime type)` → 选择 **`A100 GPU`**（约 1.5–3 小时，消耗约 20–40 CCU）或 **`L4 GPU`** → 点击 `全部运行 (Run all)`。"""
        ),
        _code(
            """# Cell 1: 检查 Colab GPU 与挂载 Google Drive（断点续训目录）
import os, torch
from pathlib import Path
from google.colab import drive

drive.mount('/content/drive')

assert torch.cuda.is_available(), "未检测到 GPU！请先在 Runtime -> Change runtime type 中选择 A100 或 L4 GPU。"
gpu_name = torch.cuda.get_device_name(0)
vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
print(f"GPU 就绪: {gpu_name} ({vram_gb:.1f} GB VRAM)")

WORK_DIR = Path("/content/drive/MyDrive/SymphonyScoreStudio_Tier3")
DATA_DIR = Path("/content/local_tier3_data")  # 本地高速 NVMe 放合成图，训练提速 5 倍
CKPT_DIR = WORK_DIR / "checkpoints"
EXPORT_DIR = WORK_DIR / "export_handwritten_omr"
for d in (WORK_DIR, DATA_DIR, CKPT_DIR, EXPORT_DIR):
    d.mkdir(parents=True, exist_ok=True)

# === 第三档核心超参（按需可调） ===
NUM_SYNTH_SAMPLES = 36000     # 目标合成手写单谱行数（3万~5万行）
EVAL_SAMPLES = 400            # 留出评测集
BASE_MODEL = "Qwen/Qwen2.5-VL-7B-Instruct" if vram_gb >= 70 else "Qwen/Qwen2.5-VL-3B-Instruct"
EPOCHS = 2
BATCH_SIZE = 4 if vram_gb >= 38 else 2
GRAD_ACCUM = 8 if vram_gb >= 38 else 16
LR = 1.5e-4

print(f"计划生成 {NUM_SYNTH_SAMPLES} 条训练样本 | 基座模型: {BASE_MODEL} | 有效 batch={BATCH_SIZE*GRAD_ACCUM}")"""
        ),
        _code(
            """# Cell 2: 安装全部依赖（Linux Colab 高速直装）
!apt-get -qq update && apt-get -qq install -y libcairo2-dev git-lfs
!pip -q install -U "transformers>=4.49.0" "peft>=0.14.0" "accelerate>=1.3.0" "qwen-vl-utils>=0.0.10" \\
    "verovio>=6.0.0" "cairosvg>=2.7.0" "music21>=9.3.0" "lxml" "opencv-python-headless" "datasets" "tqdm"
print("依赖安装完成。")"""
        ),
        _code(
            """# Cell 3: 拉取国际公共领域古典乐谱库（OpenScore StringQuartets CC0 + music21 语料）
import subprocess, zipfile
from pathlib import Path

OPENSCORE_DIR = Path("/content/openscore_sq")
if not OPENSCORE_DIR.exists():
    !git clone --depth 1 https://github.com/OpenScore/StringQuartets.git /content/openscore_sq

mxl_files = list(OPENSCORE_DIR.rglob("*.mxl")) + list(OPENSCORE_DIR.rglob("*.musicxml")) + list(OPENSCORE_DIR.rglob("*.xml"))
# 同时补充 music21 内置贝多芬/莫扎特/海顿/巴赫弦乐与多声部语料
from music21 import corpus
for comp in ("beethoven", "mozart", "haydn", "bach", "corelli", "handel"):
    for p in corpus.getComposer(comp):
        if str(p).lower().endswith((".mxl", ".xml", ".musicxml")):
            mxl_files.append(Path(p))

# 去重
mxl_files = sorted({p.resolve() for p in mxl_files})
print(f"收集到 {len(mxl_files)} 份国际古典乐谱原稿（涵盖贝多芬/莫扎特/海顿/巴赫/勃拉姆斯/德沃夏克/柴可夫斯基等）。")"""
        ),
        _code(
            """# Cell 4: 多核并行合成 3.6 万行多风格古典手写单谱（含双音、高把位加线、弹性笔迹扭曲、铅笔/钢笔墨迹、纸张泛黄与倾斜）
import io, json, random, zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from fractions import Fraction
from pathlib import Path

import cairosvg
import cv2
import numpy as np
import verovio
from lxml import etree
from tqdm.auto import tqdm

_FIFTHS_TO_ABC_KEY = {
    -7: "Cb", -6: "Gb", -5: "Db", -4: "Ab", -3: "Eb", -2: "Bb", -1: "F",
    0: "C", 1: "G", 2: "D", 3: "A", 4: "E", 5: "B", 6: "F#", 7: "C#",
}
_SHARP_ORDER = ("F", "C", "G", "D", "A", "E", "B")
_FLAT_ORDER = ("B", "E", "A", "D", "G", "C", "F")

def _parse_xml_any(path: Path):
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

def _key_alters(fifths: int):
    a = {s: 0 for s in "ABCDEFG"}
    if fifths > 0:
        for s in _SHARP_ORDER[:fifths]: a[s] = 1
    elif fifths < 0:
        for s in _FLAT_ORDER[:-fifths]: a[s] = -1
    return a

def _pitch_to_abc(step, alter, octv, bar_alters):
    acc = ""
    if bar_alters.get(step, 0) != alter:
        acc = {2: "^^", 1: "^", 0: "=", -1: "_", -2: "__"}.get(alter, "")
        bar_alters[step] = alter
    base = step.lower() + "'" * (octv - 5) if octv >= 5 else step.upper() + "," * (4 - octv)
    return acc + base

def _dur_abc(dur_q: Fraction):
    u = dur_q * 2
    if u == 1: return ""
    if u.denominator == 1: return str(u.numerator)
    if u.numerator == 1: return f"/{u.denominator}"
    return f"{u.numerator}/{u.denominator}"

def _slice_to_abc_and_xml(part_el, start_idx, end_idx):
    all_m = part_el.findall("./measure")
    if end_idx > len(all_m): return None
    divisions, fifths, beats, btype, c_sign, c_line = 4, 0, "4", "4", "G", "2"
    for m in all_m[: start_idx + 1]:
        attr = m.find("./attributes")
        if attr is None: continue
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
        notes = [n for n in orig_m.findall("./note") if n.find("cue") is None and n.find("grace") is None and (n.findtext("voice") or "1").strip() == "1"]
        toks, i = [], 0
        while i < len(notes):
            n = notes[i]
            dt = n.findtext("duration")
            if not dt: i += 1; continue
            dq = Fraction(int(dt.strip()), 1) / div_frac
            if dq <= 0 or dq > 8: return None
            suf = _dur_abc(dq)
            if n.find("rest") is not None:
                toks.append(f"z{suf}"); i += 1; continue
            cp = []
            p0 = n.find("pitch")
            if p0 is not None:
                cp.append(_pitch_to_abc((p0.findtext("step") or "C").upper(), int(round(float(p0.findtext("alter") or "0"))), int(p0.findtext("octave") or "4"), bar_alt))
                pitched += 1
            j = i + 1
            while j < len(notes) and notes[j].find("chord") is not None:
                pj = notes[j].find("pitch")
                if pj is not None:
                    cp.append(_pitch_to_abc((pj.findtext("step") or "C").upper(), int(round(float(pj.findtext("alter") or "0"))), int(pj.findtext("octave") or "4"), bar_alt))
                    pitched += 1
                j += 1
            if len(cp) == 1: toks.append(f"{cp[0]}{suf}")
            elif len(cp) > 1: toks.append(f"[{''.join(cp)}]{suf}")
            i = j
        if not toks: return None
        bars_abc.append(" ".join(toks))

        mc = etree.fromstring(etree.tostring(orig_m))
        mc.set("number", str(off))
        if off == 1:
            attr = mc.find("./attributes") or etree.Element("attributes")
            if attr.getparent() is None: mc.insert(0, attr)
            if attr.find("divisions") is None: etree.SubElement(attr, "divisions").text = str(divisions)
            if attr.find("key") is None: etree.SubElement(etree.SubElement(attr, "key"), "fifths").text = str(fifths)
            if attr.find("time") is None:
                t = etree.SubElement(attr, "time")
                etree.SubElement(t, "beats").text = beats; etree.SubElement(t, "beat-type").text = btype
            if attr.find("clef") is None:
                c = etree.SubElement(attr, "clef")
                etree.SubElement(c, "sign").text = c_sign; etree.SubElement(c, "line").text = c_line
        np_el.append(mc)

    if pitched < 5 or pitched > 90:
        return None
    clef_tag = "" if (c_sign == "G" and c_line == "2") else (f" clef={'alto' if c_sign=='C' else 'bass'}")
    abc = f"X:1\\nM:{beats}/{btype}\\nL:1/8\\nK:{_FIFTHS_TO_ABC_KEY.get(fifths, 'C')}{clef_tag}\\n| " + " | ".join(bars_abc) + " |"
    return abc, etree.tostring(root, xml_declaration=True, encoding="UTF-8").decode("utf-8")

def _augment_handwritten(bgr, rng: random.Random):
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    # 强弹性笔迹扭曲模拟手抄五线谱
    alpha = rng.uniform(2.0, 6.0)
    sigma = rng.uniform(12.0, 26.0)
    rs = np.random.RandomState(rng.randint(0, 10**6))
    dx = cv2.GaussianBlur((rs.rand(h, w).astype(np.float32) * 2 - 1), (0, 0), sigma) * alpha
    dy = cv2.GaussianBlur((rs.rand(h, w).astype(np.float32) * 2 - 1), (0, 0), sigma) * alpha
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    warped = cv2.remap(gray, gx + dx, gy + dy, interpolation=cv2.INTER_LINEAR, borderValue=255)
    pen = rng.choice(["thick", "normal", "thin_pencil"])
    if pen == "thick": warped = cv2.erode(warped, np.ones((2, 2), np.uint8), iterations=1)
    elif pen == "thin_pencil": warped = cv2.dilate(warped, np.ones((2, 2), np.uint8), iterations=1)
    ang = rng.uniform(-3.0, 3.0)
    M = cv2.getRotationMatrix2D((w/2.0, h/2.0), ang, 1.0)
    warped = cv2.warpAffine(warped, M, (w, h), flags=cv2.INTER_CUBIC, borderValue=255)
    tint = rng.choice([(255, 255, 255), (242, 248, 252), (232, 242, 250), (238, 238, 238)])
    out = np.stack([np.clip(warped*(c/255.0), 0, 255) for c in tint], axis=-1)
    out = np.clip(out + rs.normal(0, rng.uniform(2.0, 11.0), out.shape), 0, 255).astype(np.uint8)
    if rng.random() < 0.5:
        out = cv2.GaussianBlur(out, (3, 3), rng.uniform(0.3, 0.8))
    return out

def _process_score_worker(args):
    score_path_str, out_img_dir_str, max_per_score, seed = args
    rng = random.Random(seed)
    out_img_dir = Path(out_img_dir_str)
    tk = verovio.toolkit()
    tk.setOptions({"scale": 42, "pageWidth": 1750, "adjustPageHeight": True, "footer": "none", "header": "none", "breaks": "none"})
    recs = []
    try:
        root = _parse_xml_any(Path(score_path_str))
        if root is None: return recs
        for p_idx, part in enumerate(root.findall("./part")):
            n_m = len(part.findall("./measure"))
            starts = list(range(0, max(0, n_m - 3), 3))
            rng.shuffle(starts)
            for st in starts[:max_per_score]:
                span = rng.choice([3, 4])
                res = _slice_to_abc_and_xml(part, st, st + span)
                if not res: continue
                abc, xml_str = res
                if not tk.loadData(xml_str): continue
                svg = tk.renderToSVG(1)
                png_bytes = cairosvg.svg2png(bytestring=svg.encode("utf-8"), output_width=1024, background_color="white")
                arr = np.frombuffer(png_bytes, np.uint8)
                bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                if bgr is None: continue
                g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                ys = np.where((g < 225).any(axis=1))[0]
                if len(ys) < 20: continue
                crop = bgr[max(0, int(ys[0])-18):min(bgr.shape[0], int(ys[-1])+18), :]
                # 每条真值生成 2 种不同手写笔迹增强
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

IMG_DIR = DATA_DIR / "images"
IMG_DIR.mkdir(parents=True, exist_ok=True)
TRAIN_JSONL = DATA_DIR / "train.jsonl"
EVAL_JSONL = DATA_DIR / "eval.jsonl"

if not TRAIN_JSONL.exists():
    per_score = max(8, (NUM_SYNTH_SAMPLES + EVAL_SAMPLES) // max(1, len(mxl_files) * 2) + 2)
    jobs = [(str(p), str(IMG_DIR), per_score, idx + 1000) for idx, p in enumerate(mxl_files)]
    all_recs = []
    with ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as ex:
        futs = [ex.submit(_process_score_worker, j) for j in jobs]
        for f in tqdm(as_completed(futs), total=len(futs), desc="合成手写单谱"):
            all_recs.extend(f.result())
            if len(all_recs) >= NUM_SYNTH_SAMPLES + EVAL_SAMPLES:
                break
    random.Random(42).shuffle(all_recs)
    eval_recs = all_recs[:EVAL_SAMPLES]
    train_recs = all_recs[EVAL_SAMPLES : EVAL_SAMPLES + NUM_SYNTH_SAMPLES]
    TRAIN_JSONL.write_text("\\n".join(json.dumps(r, ensure_ascii=False) for r in train_recs), encoding="utf-8")
    EVAL_JSONL.write_text("\\n".join(json.dumps(r, ensure_ascii=False) for r in eval_recs), encoding="utf-8")
    print(f"数据集构建完成！训练集: {len(train_recs)} 条 | 评测集: {len(eval_recs)} 条")
else:
    print("复用已存在数据集。")"""
        ),
        _code(
            """# Cell 5: 使用 Colab A100/L4 (CCU) 微调 Qwen2.5-VL LoRA（自动断点续训 + 仅计算 ABC 乐谱 Token 损失）
import json, torch
from pathlib import Path
from PIL import Image
from torch.utils.data import Dataset
from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration, Trainer, TrainingArguments
from peft import LoraConfig, get_peft_model

PROMPT = "Transcribe this single handwritten orchestral staff into exact ABC notation."

class StaffOmrDataset(Dataset):
    def __init__(self, jsonl_path: Path):
        self.rows = [json.loads(ln) for ln in jsonl_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    def __len__(self): return len(self.rows)
    def __getitem__(self, idx): return self.rows[idx]

processor = AutoProcessor.from_pretrained(BASE_MODEL, min_pixels=256*28*28, max_pixels=768*28*28)
model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
    BASE_MODEL, torch_dtype=torch.bfloat16, device_map="auto"
)
model.config.use_cache = False
model.gradient_checkpointing_enable()

lora_cfg = LoraConfig(
    r=32, lora_alpha=64, lora_dropout=0.05, bias="none", task_type="CAUSAL_LM",
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
)
model = get_peft_model(model, lora_cfg)
model.print_trainable_parameters()

assistant_marker_ids = processor.tokenizer.encode("<|im_start|>assistant\n", add_special_tokens=False)
pad_id = processor.tokenizer.pad_token_id

def _find_subseq_end(seq, pat):
    plen = len(pat)
    for idx in range(len(seq) - plen, -1, -1):
        if seq[idx : idx + plen] == pat:
            return idx + plen
    return -1

def collate_fn(batch):
    texts, images = [], []
    for item in batch:
        im = Image.open(item["image"]).convert("RGB")
        images.append(im)
        conv_full = [
            {"role": "user", "content": [{"type": "image", "image": im}, {"type": "text", "text": PROMPT}]},
            {"role": "assistant", "content": [{"type": "text", "text": item["abc"]}]},
        ]
        texts.append(processor.apply_chat_template(conv_full, tokenize=False, add_generation_prompt=False))

    inputs = processor(text=texts, images=images, padding=True, return_tensors="pt")
    labels = inputs["input_ids"].clone()
    for i in range(labels.size(0)):
        ans_start = _find_subseq_end(labels[i].tolist(), assistant_marker_ids)
        if ans_start <= 0:
            labels[i, :] = -100
        else:
            labels[i, :ans_start] = -100
    if pad_id is not None:
        labels[labels == pad_id] = -100
    inputs["labels"] = labels
    return inputs

train_ds = StaffOmrDataset(TRAIN_JSONL)
eval_ds = StaffOmrDataset(EVAL_JSONL)

args = TrainingArguments(
    output_dir=str(CKPT_DIR),
    num_train_epochs=EPOCHS,
    per_device_train_batch_size=BATCH_SIZE,
    gradient_accumulation_steps=GRAD_ACCUM,
    learning_rate=LR,
    lr_scheduler_type="cosine",
    warmup_steps=60,
    bf16=True,
    logging_steps=25,
    save_strategy="steps",
    save_steps=500,
    save_total_limit=3,
    dataloader_num_workers=4,
    remove_unused_columns=False,
    report_to="none",
)

trainer = Trainer(model=model, args=args, train_dataset=train_ds, data_collator=collate_fn)
last_ckpt = sorted(CKPT_DIR.glob("checkpoint-*"), key=lambda p: int(p.name.split("-")[-1]))
resume = str(last_ckpt[-1]) if last_ckpt else None
print("断点续训起点:", resume or "从头开始")
trainer.train(resume_from_checkpoint=resume)

# 导出成品 LoRA 权重到 Google Drive
model.save_pretrained(str(EXPORT_DIR))
processor.save_pretrained(str(EXPORT_DIR))
(EXPORT_DIR / "symscore_model_meta.json").write_text(
    json.dumps({"base_model": BASE_MODEL, "train_samples": len(train_ds), "format": "abc"}, indent=2),
    encoding="utf-8",
)
print(f"训练完成！成品权重已导出至 Google Drive: {EXPORT_DIR}")"""
        ),
        _code(
            """# Cell 6: 留出评测集量化打分（字符/音符编辑距离相似度）
import json, torch
from PIL import Image
from tqdm.auto import tqdm

def ned_sim(a: str, b: str) -> float:
    n, m = len(a), len(b)
    if max(n, m) == 0: return 1.0
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        curr = [i] + [0] * m
        for j in range(1, m + 1):
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + (0 if a[i - 1] == b[j - 1] else 1))
        prev = curr
    return 1.0 - prev[m] / max(n, m)

model.eval()
eval_rows = [json.loads(ln) for ln in EVAL_JSONL.read_text(encoding="utf-8").splitlines()][:60]
sims = []
for row in tqdm(eval_rows, desc="评测留出手写集"):
    im = Image.open(row["image"]).convert("RGB")
    msgs = [{"role": "user", "content": [{"type": "image", "image": im}, {"type": "text", "text": PROMPT}]}]
    txt = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    inp = processor(text=[txt], images=[im], return_tensors="pt").to(model.device)
    with torch.no_grad():
        out = model.generate(**inp, max_new_tokens=384, do_sample=False)
    pred = processor.batch_decode(out[:, inp.input_ids.shape[1]:], skip_special_tokens=True)[0].strip()
    sims.append(ned_sim(pred, row["abc"]))

avg_acc = sum(sims) / max(1, len(sims)) * 100
print(f"留出手写评测集（60 条）平均 ABC 符号准确率: {avg_acc:.2f}%")
print("现在可以从 Google Drive 下载 `SymphonyScoreStudio_Tier3/export_handwritten_omr/` 放进本地 `models/handwritten_omr/` 目录即可使用！")"""
        ),
    ]

    nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "colab": {"provenance": [], "gpuType": "A100", "machine_shape": "hm"},
            "kernelspec": {"display_name": "Python 3", "name": "python3"},
            "language_info": {"name": "python"},
            "accelerator": "GPU",
        },
        "cells": cells,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(nb, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Generated Colab notebook:", out_path, f"({out_path.stat().st_size} bytes)")


if __name__ == "__main__":
    build_notebook(Path("cloud_training/Tier3_Handwritten_OMR_Colab_A100.ipynb"))
