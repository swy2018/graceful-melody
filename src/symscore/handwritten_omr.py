"""Handwritten & Cloud-VLM OMR engine adapter.
Primary offline engine: Zero-PyTorch native GGUF Q4_K_M + mmproj Q8_0 via llama-mtmd-cli (Vulkan/CPU),
built by merging the Tier 3 (90.05% ABC / 93.57% double-stop) LoRA into rokotmidi/rokot-omr-2b.
Also supports legacy PyTorch LoRA checkpoint fallback and optional Cloud VLM API."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable

from symscore.ops import serialize_musicxml
from symscore.validator import parse_musicxml, validate_musicxml

ProgressCb = Callable[[int, int, str], None]


def _candidate_model_roots() -> list[Path]:
    roots: list[Path] = []
    for env_key in ("SYMSCORE_DATA_DIR", "LOCALAPPDATA"):
        val = os.environ.get(env_key)
        if val:
            p = Path(val)
            if env_key == "LOCALAPPDATA":
                roots.append(p / "GracefulMelody" / "UserData" / "models")
            else:
                roots.append(p / "models")
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "models"
        if cand.is_dir():
            roots.append(cand)
    return roots


def find_gguf_handwritten_bundle() -> dict[str, Path] | None:
    """Locate zero-PyTorch native GGUF bundle (model + mmproj + llama-mtmd-cli.exe)."""
    search_dirs: list[Path] = []
    env_dir = os.environ.get("SYMSCORE_HANDWRITTEN_GGUF_DIR")
    if env_dir:
        search_dirs.append(Path(env_dir))
    for root in _candidate_model_roots():
        search_dirs.append(root / "handwritten_omr_gguf")

    for d in search_dirs:
        if not d.is_dir():
            continue
        models = sorted(p for p in d.glob("*.gguf") if "mmproj" not in p.name.lower())
        mmprojs = sorted(d.glob("*mmproj*.gguf"))
        exe_candidates = [
            d / "engine" / "llama-mtmd-cli.exe",
            d / "llama-mtmd-cli.exe",
            d.parent / "llama_engine" / "llama-mtmd-cli.exe",
        ]
        exe = next((e for e in exe_candidates if e.is_file()), None)
        if models and mmprojs and exe is not None:
            return {"dir": d, "model": models[0], "mmproj": mmprojs[0], "exe": exe}
    return None


def find_handwritten_checkpoint() -> Path | None:
    """Locate downloaded Tier 3 handwritten OMR LoRA or GGUF model directory."""
    gguf = find_gguf_handwritten_bundle()
    if gguf is not None:
        return gguf["dir"]
    env_dir = os.environ.get("SYMSCORE_HANDWRITTEN_MODEL")
    if env_dir and Path(env_dir).is_dir():
        return Path(env_dir)
    for root in _candidate_model_roots():
        for sub in ("handwritten_omr", "handwritten_omr_tier2"):
            cand = root / sub
            if cand.is_dir() and any(cand.glob("*.json")):
                return cand
    return None


def _clean_rokot_abc(raw_text: str) -> str:
    """Extract clean ABC lines from rokot-omr-2b / Tier 3 output."""
    m = re.search(r"```(?:abc)?\s*(.*?)```", raw_text, re.S | re.I)
    txt = (m.group(1) if m else raw_text).strip()
    out: list[str] = []
    for ln in txt.splitlines():
        s = ln.strip()
        if not s:
            continue
        # Strip llama-mtmd-cli status banners if any leaked to stdout
        if s.startswith(("encoding image", "image slice", "main:", "llama_", "ggml_", "clip_")):
            continue
        out.append(s)
    return "\n".join(out).strip()


def _sanitize_abc_body(body: str) -> str:
    """Clean degenerate fractions, unbalanced quotes/exclamations, and repetition loops in an ABC music line."""
    s = body.strip()
    if not s:
        return ""
    # Replace bogus large fractional denominators like /60 or 15/60 emitted in noisy handwritten tails
    s = re.sub(r"(\d*)/([5-9]\d|\d{3,})", r"/2", s)
    # Strip unbalanced double-quotes (e.g. `"[EG,]` missing closing quote)
    if s.count('"') % 2 == 1:
        s = s.replace('"', "")
    # Strip stray unclosed `!` decoration markers like `!f'2`
    if s.count("!") % 2 == 1:
        s = re.sub(r"![^!\s|]*$", "", s)
        if s.count("!") % 2 == 1:
            s = s.replace("!", "")
    # Retain every written repeat, including long runs of identical bars.
    if re.fullmatch(r"[\d\s',|]+", s):
        return ""
    # Some model outputs leave an empty chord opener at end-of-line.
    s = re.sub(r"\[\s*(?=(?:\|\s*)?$)", "", s).strip()
    s = re.sub(r"^(?:[',]+\d+\s*\|\s*)", "", s)
    def repair_token(match: re.Match) -> str:
        text = match.group(0)
        if text.startswith(('"', '!')):
            return text
        if text.startswith("^"):
            return '"' + text + '"'
        return "!" + text + "!"
    return re.sub(r'"[^"]*"|![^!]*!|\^(?:rit|pizz|arco|div|unis)\.|(?<![A-Za-z])(?:mf|mp|p{1,3})(?=[\[\^=_A-Ga-g])', repair_token, s)



def _sanitize_abc_line(line: str) -> list[str]:
    """Return 0..2 sanitized ABC lines (splits trailing music accidentally glued onto M:/K:/L: headers)."""
    s = line.strip()
    if not s or s.startswith("%"):
        return []
    if s.startswith("X:"):
        m = re.match(r"^X:\s*(\d+)", s)
        return [f"X:{m.group(1)}" if m else "X:1"]
    if s.startswith("L:"):
        m = re.match(r"^L:\s*1/(16|32|64|1|2|4|8)(.*)", s)
        if not m:
            return ["L:1/8"]
        out = [f"L:1/{m.group(1)}"]
        tail = _sanitize_abc_body(m.group(2))
        if tail:
            out.append(tail)
        return out
    if s.startswith("M:"):
        m = re.match(r"^M:\s*(C\||C|(\d+)\s*/\s*(\d+))(.*)$", s)
        if not m:
            return ["M:4/4"]
        if m.group(2) and m.group(3):
            num, den = int(m.group(2)), int(m.group(3))
            hdr = f"M:{num}/{den}" if (1 <= num <= 12 and den in (2, 4, 8, 16)) else "M:4/4"
        else:
            hdr = f"M:{m.group(1)}"
        out = [hdr]
        tail = _sanitize_abc_body(m.group(4))
        if tail:
            out.append(tail)
        return out
    if s.startswith("K:"):
        m = re.match(r"^K:\s*([A-G][#b]?(?:min|maj|mix|dor|lyd|phr|loc|m)?(?:\s+clef=(?:treble|bass|alto|tenor))?)(.*)$", s)
        if not m:
            return ["K:C"]
        out = [f"K:{m.group(1).strip()}"]
        tail = _sanitize_abc_body(m.group(2))
        if tail and "|" in tail:
            out.append(tail)
        return out
    if re.match(r"^[TQ]:", s):
        return [s]
    cleaned = _sanitize_abc_body(s)
    return [cleaned] if cleaned else []


def _merge_abc_strips(abc_chunks: list[str]) -> str:
    header_lines: list[str] = []
    body_lines: list[str] = []
    seen_headers: set[str] = set()
    for raw in abc_chunks:
        blk = _clean_rokot_abc(raw)
        for ln in blk.splitlines():
            for s in _sanitize_abc_line(ln):
                m_hdr = re.match(r"^([A-Z]):", s)
                if m_hdr:
                    key = m_hdr.group(1)
                    if key not in seen_headers and key in ("X", "T", "M", "L", "K", "Q"):
                        header_lines.append(s)
                        seen_headers.add(key)
                else:
                    body_lines.append(s)
    return "\n".join(header_lines + body_lines)


def _abc_to_musicxml_bytes(abc_text: str, *, title: str = "Handwritten Score", part_name: str = "Violin I") -> bytes:
    """Convert compact ABC notation (output of Tier 3 OMR) into valid MusicXML 4.0."""
    from music21 import converter as m21_converter

    clean = _merge_abc_strips([abc_text])
    headers_by_key: dict[str, str] = {}
    body_lines: list[str] = []
    for ln in clean.splitlines():
        m_hdr = re.match(r"^([A-Z]):", ln)
        if m_hdr and not body_lines:
            headers_by_key.setdefault(m_hdr.group(1), ln)
        elif ln.strip():
            body_lines.append(ln)
    if not body_lines:
        raise ValueError("未识别出可解析的谱行，请检查原稿或手动校对")
    headers_by_key.setdefault("X", "X:1")
    headers_by_key.setdefault("T", f"T:{title}")
    headers_by_key.setdefault("M", "M:4/4")
    headers_by_key.setdefault("L", "L:1/8")
    headers_by_key.setdefault("K", "K:C")
    # ABC spec requires K: to be the final header field immediately before the tune body.
    ordered_headers = [headers_by_key[k] for k in ("X", "T", "M", "L", "Q") if k in headers_by_key]
    ordered_headers.extend(v for k, v in headers_by_key.items() if k not in ("X", "T", "M", "L", "Q", "K"))
    ordered_headers.append(headers_by_key["K"])
    clean = "\n".join(ordered_headers + body_lines)
    try:
        score = m21_converter.parse(clean, format="abc")
    except Exception as exc:
        raise ValueError("谱行解析失败，已停止转换以免遗漏小节") from exc
    if not score.recurse().notesAndRests:
        raise ValueError("未识别出有效音符或休止符")
    with tempfile.TemporaryDirectory(prefix="gm_abc_") as tmp_abc:
        xml_tmp = Path(tmp_abc) / "converted.musicxml"
        score.write("musicxml", fp=str(xml_tmp))
        raw_bytes = xml_tmp.read_bytes()
    root = parse_musicxml(raw_bytes)
    # Replace music21's default "Music21 Fragment" / "Music21" placeholder headers with actual score title
    mv = root.find("./movement-title")
    if mv is not None:
        mv.text = title
    wt = root.find("./work/work-title")
    if wt is not None:
        wt.text = title
    for cr in list(root.findall("./identification/creator")):
        if (cr.text or "").strip().lower() == "music21":
            cr.getparent().remove(cr)
    pn = root.find("./part-list/score-part/part-name")
    if pn is not None:
        pn.text = part_name
    return serialize_musicxml(root)


def _handwritten_part_name(pages, cancel_event=None) -> str | None:
    """Read unambiguous string-part headers. Never stitch different desks together."""
    import logging
    try:
        import cv2
        import numpy as np
        from symscore.jianpu_omr import _get_ocr, read_local_text
        engine = _get_ocr()
    except (ImportError, RuntimeError, OSError):
        return None

    labels = {"vio1": "Violin I", "vio2": "Violin II", "vln1": "Violin I", "vln2": "Violin II",
              "violini": "Violin I", "violinii": "Violin II", "vla": "Viola", "viola": "Viola",
              "vcello": "Cello", "cello": "Cello", "cbass": "Double Bass",
              "doublebass": "Double Bass", "contrabass": "Double Bass"}
    recognized = {}
    for page in pages:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("OMR_CANCELLED")
        try:
            image = cv2.imdecode(np.fromfile(page["image_path"], dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            if image is None or image.shape[1] != 1800:
                continue
            header = cv2.cvtColor(image[60:353, 45:580], cv2.COLOR_GRAY2BGR)
            result = read_local_text(engine, header, detect=True)
            if not result or not result.txts:
                continue
            names = {labels[key] for text, score in zip(result.txts, result.scores)
                     if score >= .88 and (key := re.sub(r"[\s.]+", "", text.casefold())) in labels}
            if len(names) == 1:
                recognized[page["page"]] = names.pop()
        except Exception as exc:
            logging.getLogger(__name__).info("Part label unavailable: %s", exc)
        if len(set(recognized.values())) > 1:
            details = "，".join(f"第 {p} 页 {name}" for p, name in recognized.items())
            raise ValueError(f"选区包含不同分谱（{details}）。请指定同一声部的连续页，避免误接。")
    return next(iter(recognized.values()), None)


def run_gguf_handwritten_omr(
    input_path: Path | str,
    output_dir: Path | str,
    *,
    bundle: dict[str, Path] | None = None,
    pages: list[int] | None = None,
    part_name: str | None = None,
    progress_cb: ProgressCb | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    """Cross-check individual staves locally, then use the optional GGUF decoder."""
    b = bundle or find_gguf_handwritten_bundle()
    t0 = time.perf_counter()
    inp = Path(input_path).resolve()
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    from symscore.pdf_prep import crop_scan_region, detect_individual_staves, prepare_omr_pages

    if progress_cb:
        progress_cb(5, 100, "正在切分乐谱页面与单行手写谱行…")
    # Preserve natural handwritten ink strokes (clean_pencil_noise=False avoids erasing faint handwritten notes)
    prep = prepare_omr_pages(inp, out_dir / "prepared_pages", pages=pages, target_width=1800, clean_pencil_noise=False)
    rendered_pages = prep["rendered_pages"]
    if not rendered_pages:
        raise RuntimeError("未检测到有效乐谱页面")

    header = _handwritten_part_name(rendered_pages, cancel_event)
    part_name = part_name or header or "Part 1"
    # High ledgers, double stops and multi-bar repeats can derail a whole
    # sequence model. Try an independent, locally verifiable page first.
    if not prep["skipped_pages"]:
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("OMR_CANCELLED")
        try:
            from symscore.manuscript import transcribe_part
            raw, evidence = transcribe_part(
                rendered_pages, inp.stem, part_name, out_dir, progress_cb, cancel_event
            )
            check = validate_musicxml(raw)
        except Exception as exc:
            if str(exc) == "OMR_CANCELLED" or (cancel_event and cancel_event.is_set()):
                raise RuntimeError("OMR_CANCELLED") from exc
            import logging
            logging.getLogger(__name__).info("Optical cross-check unavailable: %s", exc)
        else:
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("OMR_CANCELLED")
            inferred = bool(evidence.get("meter_inferred"))
            if inferred or evidence.get("complex_rhythm") or not check.error_count:
                final_xml = out_dir / f"{inp.stem}.musicxml"
                final_xml.write_bytes(raw)
                if progress_cb:
                    progress_cb(94, 100, "已生成手写谱草稿，请对照原稿校对")
                notices = ["续页拍号由模型估计，全页需校对"] if inferred else []
                if evidence["multirests"] or evidence["beat_repeats"]:
                    notices.append("已按手写标记展开重复节奏和多小节休止，请复核分组及声部")
                if evidence.get("reread"):
                    indices = "、".join(map(str, evidence["reread"]))
                    notices.append(f"第 {indices} 小节已按谱行复读，请核对小节线、连音及声部")
                if evidence["slur_review"]:
                    indices = "、".join(map(str, evidence["slur_review"]))
                    notices.append(f"第 {indices} 小节有未配对的连线，已保留原始读数，须对照原稿补录")
                return {
                    "engine": "handwritten-continuation-homr" if inferred else "handwritten-staff-homr",
                    "input": str(inp),
                    "musicxml_path": str(final_xml),
                    "pages_processed": len(rendered_pages),
                    "rendered_pages": rendered_pages,
                    "skipped_pages": [],
                    "repairs_applied": notices,
                    "cross_check": {"manuscript": evidence, "disagreed_measures": evidence["review"]},
                    "validation": check.to_dict(),
                    "elapsed_seconds": round(time.perf_counter()-t0, 2),
                }
    if b is None:
        raise RuntimeError(
            "内置识谱未能可靠读取这组谱行。请指定同一分谱的连续页，"
            "或在扩展中心安装手写 GGUF 模型以尝试其他版式。"
        )
    strips: list[tuple[int, int, Path]] = []
    for rp in rendered_pages:
        img_p = Path(rp["image_path"])
        regs = detect_individual_staves(img_p) or rp.get("staff_regions") or []
        if not regs:
            strips.append((rp["page"], 1, img_p))
        else:
            for s_idx, reg in enumerate(regs, start=1):
                strip_p = out_dir / f"p{rp['page']}_staff_{s_idx:02d}.png"
                crop_scan_region(img_p, (0, max(0, reg["y0"]), rp["width"], min(rp["height"], reg["y1"])), strip_p)
                strips.append((rp["page"], s_idx, strip_p))

    # Exact canonical rokot-ABC prompt used during Tier 2/3 training!
    prompt = "Transcribe this staff to rokot-ABC."
    abc_chunks: list[str] = []
    total = max(1, len(strips))
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    for idx, (pg, s_idx, strip_p) in enumerate(strips, start=1):
        if cancel_event and cancel_event.is_set():
            raise RuntimeError("OMR_CANCELLED")
        if progress_cb:
            pct = 10 + int(80 * (idx - 1) / total)
            progress_cb(pct, 100, f"手写交响模型 (第③档 GGUF) 识别第 {pg} 页 · 谱行 {idx}/{total}…")

        # Note: Do NOT pass --log-disable to llama-mtmd-cli (it silences stdout token output in b13604+);
        # diagnostics automatically go to stderr while clean rokot-ABC streams to stdout.
        cmd = [
            str(b["exe"]),
            "-m", str(b["model"]),
            "--mmproj", str(b["mmproj"]),
            "--image", str(strip_p),
            "-p", prompt,
            "-c", "4096",
            "-n", "320",
            "--temp", "0.0",
            "--repeat-penalty", "1.10",
            "--repeat-last-n", "64",
            "-ngl", "99",
            "--image-min-tokens", "1024",
        ]
        # Route stdout & stderr to temporary files instead of OS pipes to prevent Windows 4KB pipe deadlock
        # while still polling cancel_event every 120ms for instant cancellation!
        with tempfile.TemporaryFile(mode="w+b") as out_f, tempfile.TemporaryFile(mode="w+b") as err_f:
            proc = subprocess.Popen(
                cmd,
                cwd=str(b["exe"].parent),
                stdout=out_f,
                stderr=err_f,
                creationflags=creationflags,
            )
            try:
                while proc.poll() is None:
                    if cancel_event and cancel_event.is_set():
                        proc.terminate()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                        raise RuntimeError("OMR_CANCELLED")
                    time.sleep(0.12)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)

            out_f.seek(0)
            err_f.seek(0)
            stdout_txt = out_f.read().decode("utf-8", errors="replace")
            stderr_txt = err_f.read().decode("utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError(f"GGUF 推理失败 (strip {idx}, rc={proc.returncode}): {(stderr_txt or stdout_txt)[-280:]}")
        cleaned = _clean_rokot_abc(stdout_txt)
        if not cleaned:
            raise ValueError(f"第 {pg} 页第 {s_idx} 行无法识别，请检查原稿")
        abc_chunks.append(cleaned)

    if progress_cb:
        progress_cb(94, 100, "正在合成标准 MusicXML 并执行乐理容错校验…")

    merged_abc = _merge_abc_strips(abc_chunks)
    (out_dir / f"{inp.stem}.abc").write_text(merged_abc, encoding="utf-8")
    try:
        xml_bytes = _abc_to_musicxml_bytes(merged_abc, title=inp.stem, part_name=part_name)
    except Exception as exc:
        raise ValueError("手写模型未能生成有效节奏，已保留识别草稿。请指定单页或检查原稿。") from exc
    final_xml = out_dir / f"{inp.stem}.musicxml"
    final_xml.write_bytes(xml_bytes)
    rep = validate_musicxml(xml_bytes)

    if progress_cb:
        progress_cb(100, 100, f"手写识谱草稿（{len(strips)} 行，{rep.error_count} 处错误，需对照原稿）")

    return {
        "engine": "handwritten-tier3-gguf",
        "input": str(inp),
        "musicxml_path": str(final_xml),
        "abc_path": str(out_dir / f"{inp.stem}.abc"),
        "pages_processed": len(rendered_pages),
        "rendered_pages": rendered_pages,
        "skipped_pages": prep["skipped_pages"],
        "repairs_applied": [f"Transcribed {len(strips)} handwritten staff strip(s) via native Tier 3 GGUF Q4_K_M (zero PyTorch)"],
        "validation": rep.to_dict(),
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
    }


def run_cloud_vlm_omr(
    input_path: Path | str,
    output_dir: Path | str,
    *,
    api_base: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    pages: list[int] | None = None,
    part_name: str = "Violin I",
) -> dict:
    """Run staff-sliced handwritten OMR via any OpenAI-compatible or Gemini Cloud VLM API quota."""
    t0 = time.perf_counter()
    inp = Path(input_path).resolve()
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    key = api_key or os.environ.get("SYMSCORE_VLM_API_KEY") or os.environ.get("GEMINI_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError(
            "Cloud VLM API key not configured. Pass api_key or set SYMSCORE_VLM_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY."
        )
    base = (
        api_base
        or os.environ.get("SYMSCORE_VLM_API_BASE")
        or (
            "https://generativelanguage.googleapis.com/v1beta/openai"
            if os.environ.get("GEMINI_API_KEY") and not os.environ.get("OPENAI_API_KEY")
            else "https://api.openai.com/v1"
        )
    ).rstrip("/")
    mdl = model or os.environ.get("SYMSCORE_VLM_MODEL") or ("gemini-2.5-pro" if "googleapis.com" in base else "gpt-4o")

    from symscore.pdf_prep import crop_scan_region, prepare_omr_pages

    prep = prepare_omr_pages(inp, out_dir / "prepared_pages", pages=pages, target_width=2000, clean_pencil_noise=True)
    rendered_pages = prep["rendered_pages"]
    if not rendered_pages:
        raise RuntimeError("No music pages found.")

    abc_chunks: list[str] = []
    prompt = (
        "You are an expert classical orchestral music engraver transcribing a handwritten or old scanned sheet music strip. "
        "Transcribe ALL measures in this image into strictly valid ABC notation (X:1, M:..., L:1/8, K:..., notes with accurate pitches, "
        "accidentals, durations, barlines |, rests z, slurs (...), and inline annotations like \"pizz.\" \"arco\" \"div.\" \"rit.\"). "
        "Return ONLY the raw ABC notation inside a ```abc ... ``` block."
    )

    for rp in rendered_pages:
        img_p = Path(rp["image_path"])
        regions = rp.get("staff_regions") or []
        if not regions:
            strips = [img_p]
        else:
            strips = []
            for idx in range(0, len(regions), 3):
                grp = regions[idx : idx + 3]
                bbox = (0, max(0, grp[0]["y0"] - 20), rp["width"], min(rp["height"], grp[-1]["y1"] + 20))
                strip_p = out_dir / f"p{rp['page']}_strip_{idx // 3 + 1}.png"
                crop_scan_region(img_p, bbox, strip_p)
                strips.append(strip_p)

        for sp in strips:
            b64 = base64.b64encode(sp.read_bytes()).decode("ascii")
            payload = {
                "model": mdl,
                "temperature": 0.0,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                        ],
                    }
                ],
            }
            req = urllib.request.Request(
                f"{base}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            txt = data["choices"][0]["message"]["content"]
            abc_chunks.append(txt)

    merged_abc = _merge_abc_strips(abc_chunks)
    (out_dir / f"{inp.stem}.abc").write_text(merged_abc, encoding="utf-8")
    xml_bytes = _abc_to_musicxml_bytes(merged_abc, title=inp.stem, part_name=part_name)
    final_xml = out_dir / f"{inp.stem}.musicxml"
    final_xml.write_bytes(xml_bytes)
    rep = validate_musicxml(xml_bytes)

    return {
        "engine": f"cloud-vlm ({mdl})",
        "input": str(inp),
        "musicxml_path": str(final_xml),
        "abc_path": str(out_dir / f"{inp.stem}.abc"),
        "pages_processed": len(rendered_pages),
        "rendered_pages": rendered_pages,
        "skipped_pages": prep["skipped_pages"],
        "repairs_applied": [f"Transcribed {len(abc_chunks)} staff strip(s) via Cloud VLM ({mdl})"],
        "validation": rep.to_dict(),
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
    }


def run_local_handwritten_checkpoint(
    input_path: Path | str,
    output_dir: Path | str,
    *,
    model_dir: Path | str | None = None,
    pages: list[int] | None = None,
    part_name: str | None = None,
    progress_cb: ProgressCb | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    """Use local staff recognition and GGUF, preserving legacy LoRA selection."""
    gguf_bundle = find_gguf_handwritten_bundle()
    if model_dir is None and (gguf_bundle is not None or find_handwritten_checkpoint() is None):
        return run_gguf_handwritten_omr(
            input_path,
            output_dir,
            bundle=gguf_bundle,
            pages=pages,
            part_name=part_name,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

    part_name = part_name or "Part 1"
    ckpt = Path(model_dir) if model_dir else find_handwritten_checkpoint()
    if ckpt is None or not ckpt.is_dir():
        raise RuntimeError(
            "尚未下载「第③档 手写交响 OMR 模型包」。请点击左侧「扩展中心」一键下载安装后再试。"
        )
    try:
        import torch
        from peft import PeftModel
        from PIL import Image
        from transformers import AutoModelForImageTextToText, AutoProcessor
    except ImportError as exc:
        raise RuntimeError(
            "当前仅检测到 LoRA 源码权重，请点击左侧「扩展中心」下载免 PyTorch 的原生 GGUF 加速模型包。"
        ) from exc

    t0 = time.perf_counter()
    inp = Path(input_path).resolve()
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    meta_file = ckpt / "symscore_model_meta.json"
    base_model_id = "rokotmidi/rokot-omr-2b"
    if meta_file.is_file():
        base_model_id = json.loads(meta_file.read_text(encoding="utf-8")).get("base_model", base_model_id)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.bfloat16 if device == "cuda" else torch.float32
    processor = AutoProcessor.from_pretrained(str(ckpt))
    base_model = AutoModelForImageTextToText.from_pretrained(base_model_id, torch_dtype=dtype, device_map="auto")
    model = PeftModel.from_pretrained(base_model, str(ckpt))
    model.eval()

    from symscore.pdf_prep import crop_scan_region, prepare_omr_pages

    prep = prepare_omr_pages(inp, out_dir / "prepared_pages", pages=pages, target_width=1800, clean_pencil_noise=True)
    rendered_pages = prep["rendered_pages"]
    abc_lines: list[str] = []
    prompt = "Transcribe the sheet music in this image into ABC notation."

    for rp in rendered_pages:
        img_p = Path(rp["image_path"])
        for s_idx, reg in enumerate(rp.get("staff_regions") or []):
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("OMR_CANCELLED")
            strip_p = out_dir / f"p{rp['page']}_staff_{s_idx + 1}.png"
            crop_scan_region(img_p, (0, reg["y0"], rp["width"], reg["y1"]), strip_p)
            pil_im = Image.open(strip_p).convert("RGB")
            messages = [{"role": "user", "content": [{"type": "image", "image": pil_im}, {"type": "text", "text": prompt}]}]
            text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
            inputs = processor(text=[text], images=[pil_im], padding=True, return_tensors="pt").to(model.device)
            with torch.no_grad():
                gen_ids = model.generate(**inputs, max_new_tokens=512, do_sample=False)
            out_txt = processor.batch_decode(gen_ids[:, inputs.input_ids.shape[1] :], skip_special_tokens=True)[0]
            abc_lines.append(out_txt.strip())

    merged_abc = _merge_abc_strips(abc_lines)
    (out_dir / f"{inp.stem}.abc").write_text(merged_abc, encoding="utf-8")
    xml_bytes = _abc_to_musicxml_bytes(merged_abc, title=inp.stem, part_name=part_name)
    final_xml = out_dir / f"{inp.stem}.musicxml"
    final_xml.write_bytes(xml_bytes)
    rep = validate_musicxml(xml_bytes)

    return {
        "engine": "handwritten-tier3-lora",
        "input": str(inp),
        "musicxml_path": str(final_xml),
        "abc_path": str(out_dir / f"{inp.stem}.abc"),
        "pages_processed": len(rendered_pages),
        "rendered_pages": rendered_pages,
        "skipped_pages": prep["skipped_pages"],
        "repairs_applied": [f"Transcribed {len(abc_lines)} handwritten staff strips via Tier 3 checkpoint"],
        "validation": rep.to_dict(),
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
    }
