"""Unified OMR pipeline: Audiveris (Java) & homr (PyTorch/CUDA) + post-OMR orchestral repair & validation."""

from __future__ import annotations

import importlib.util
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from lxml import etree

from symscore.musescore import convert_with_musescore, find_musescore
from symscore.ops import merge_parts, serialize_musicxml
from symscore.theory import load_theory
from symscore.validator import mismatched_ties, parse_musicxml, validate_musicxml

OmrEngine = Literal["auto", "audiveris", "homr", "dual"]
ProgressCb = Callable[[int, int, str], None]


def _kill_process_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        pass


def _run_cancellable_cmd(
    cmd: list[str],
    *,
    timeout_seconds: int = 300,
    cancel_event: threading.Event | None = None,
) -> tuple[int, str]:
    """Run an OMR CLI subprocess without console flicker or pipe deadlock, supporting instant cancel."""
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("OMR_CANCELLED")
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    popen_kw: dict = {"stdout": None, "stderr": subprocess.STDOUT, "creationflags": creation_flags}
    if os.name != "nt":
        popen_kw["start_new_session"] = True
    with tempfile.TemporaryFile(mode="w+b") as log_f:
        popen_kw["stdout"] = log_f
        proc = subprocess.Popen(cmd, **popen_kw)
        t_start = time.monotonic()
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                # Terminate full process tree BEFORE reaping parent PID so Windows taskkill discovers all children
                _kill_process_tree(proc)
                raise RuntimeError("OMR_CANCELLED")
            if time.monotonic() - t_start > timeout_seconds:
                _kill_process_tree(proc)
                raise RuntimeError(f"OMR subprocess timed out after {timeout_seconds}s")
            time.sleep(0.12)
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("OMR_CANCELLED")
        log_f.seek(max(0,log_f.tell()-4096))
        tail = log_f.read().decode("utf-8", errors="replace").strip()[-1000:]
        return int(proc.returncode or 0), tail


@dataclass
class OmrEngineStatus:
    audiveris_cmd: list[str] | None
    homr_cmd: list[str] | None
    musescore_exe: str | None

    def to_dict(self) -> dict:
        return {
            "audiveris_available": self.audiveris_cmd is not None,
            "audiveris_cmd": self.audiveris_cmd,
            "homr_available": self.homr_cmd is not None,
            "homr_cmd": self.homr_cmd,
            "musescore_available": self.musescore_exe is not None,
            "musescore_exe": self.musescore_exe,
        }


def _find_audiveris_cmd() -> list[str] | None:
    env_bin = os.environ.get("AUDIVERIS_EXE")
    if env_bin and Path(env_bin).is_file():
        return [env_bin]
    for cmd in ("audiveris", "Audiveris", "Audiveris.exe"):
        found = shutil.which(cmd)
        if found:
            return [found]
    try:
        user_home: Path | None = Path.home()
    except RuntimeError:
        user_home = None
    candidates: list[Path] = [
        Path(r"C:\Program Files\Audiveris\Audiveris.exe"),
        Path(r"C:\Program Files\Audiveris\bin\Audiveris.bat"),
        Path(r"D:\Program Files\Audiveris\Audiveris.exe"),
        Path("/Applications/Audiveris.app/Contents/MacOS/Audiveris"),
    ]
    if user_home is not None:
        candidates.append(user_home / "Applications" / "Audiveris.app" / "Contents" / "MacOS" / "Audiveris")
    for candidate in candidates:
        if candidate.is_file():
            return [str(candidate)]
    # Check UserData Extension Center install path (Windows LOCALAPPDATA or macOS Application Support)
    user_data_roots: list[Path] = []
    if sys.platform == "darwin" and user_home is not None:
        user_data_roots.append(user_home / "Library" / "Application Support" / "GracefulMelody" / "UserData")
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        user_data_roots.append(Path(local_app) / "GracefulMelody" / "UserData")
    for ud_root in user_data_roots:
        for ext_sub in (
            ud_root / "extensions" / "audiveris" / "Audiveris" / "Audiveris.exe",
            ud_root / "extensions" / "audiveris" / "Audiveris.exe",
            ud_root / "extensions" / "audiveris" / "Audiveris" / "bin" / "Audiveris",
            ud_root / "extensions" / "audiveris" / "Audiveris.app" / "Contents" / "MacOS" / "Audiveris",
        ):
            if ext_sub.is_file():
                return [str(ext_sub)]
    # Check local project tools/audiveris portable folder
    here = Path(__file__).resolve()
    for parent in here.parents:
        for sub in (
            parent / "tools" / "audiveris" / "Audiveris" / "Audiveris.exe",
            parent / "tools" / "audiveris" / "bin" / "Audiveris.bat",
            parent / "tools" / "audiveris" / "Audiveris.exe",
        ):
            if sub.is_file():
                return [str(sub)]
        # Portable JAR distribution
        lib_dir = parent / "tools" / "audiveris" / "lib"
        if lib_dir.is_dir() and any(lib_dir.glob("audiveris*.jar")):
            java = shutil.which("java")
            if java:
                return [java, "-cp", str(lib_dir / "*"), "Audiveris"]
    return None


def _find_homr_cmd() -> list[str] | None:
    # Prefer the currently executing Python's bundled `homr` package so self-contained
    # builds never leak to a developer `.venv/Scripts/homr.exe` outside the install dir.
    if importlib.util.find_spec("homr") is not None:
        return [
            sys.executable,
            "-c",
            "import sys; from homr.main import main; sys.exit(main())",
        ]
    found = shutil.which("homr")
    if found:
        return [found]
    # Check current venv Scripts/homr.exe (Windows) or bin/homr (macOS/Linux)
    here = Path(__file__).resolve()
    for parent in here.parents:
        for sub in (
            parent / ".venv" / "Scripts" / "homr.exe",
            parent / ".venv-homr" / "Scripts" / "homr.exe",
            parent / ".venv" / "bin" / "homr",
            parent / ".venv-homr" / "bin" / "homr",
        ):
            if sub.is_file():
                return [str(sub)]
    return None


def detect_engines() -> OmrEngineStatus:
    ms = find_musescore()
    return OmrEngineStatus(
        audiveris_cmd=_find_audiveris_cmd(),
        homr_cmd=_find_homr_cmd(),
        musescore_exe=str(ms) if ms else None,
    )


def repair_omr_musicxml(
    source: Path | str | bytes,
    *,
    hint_filename: str | None = None,
    detected_part_names: list[str] | None = None,
    force_single_part: bool = False,
) -> tuple[bytes, list[str]]:
    """Apply safe, deterministic post-OMR orchestral fixes (never invents notes)."""
    root = parse_musicxml(source)
    theory = load_theory()
    repairs: list[str] = []

    # 0. Collapse bogus secondary parts if user explicitly enabled Single-Part Mode
    parts = root.findall("./part")
    if force_single_part and len(parts) > 1:
        # Keep the part with the most pitched notes (primary melodic line)
        scored = sorted(parts, key=lambda p: len(p.findall(".//note/pitch")), reverse=True)
        keeper = scored[0]
        keeper_id = keeper.get("id", "P1")
        for drop in scored[1:]:
            drop_id = drop.get("id", "")
            root.remove(drop)
            sp_drop = next((sp for sp in root.findall("./part-list/score-part") if sp.get("id") == drop_id), None)
            if sp_drop is not None:
                sp_drop.getparent().remove(sp_drop)
        # Normalize kept part ID to P1
        keeper.set("id", "P1")
        sp_keep = next((sp for sp in root.findall("./part-list/score-part") if sp.get("id") == keeper_id), None)
        if sp_keep is not None:
            sp_keep.set("id", "P1")
        repairs.append(f"Single-part mode: kept primary staff ({keeper_id}), dropped {len(scored) - 1} spurious part(s)")
        parts = [keeper]

    # 1. Fill generic part names ("Part 1", "P1", "Voice", "Piano") from PDF left-margin labels or filename
    generic_names = {"", "p1", "part", "part 1", "voice", "musicxml part", "piano"}
    if detected_part_names and len(detected_part_names) == len(parts):
        for part, detected in zip(parts, detected_part_names):
            pid = part.get("id", "P1")
            sp = next((sp for sp in root.findall("./part-list/score-part") if sp.get("id") == pid), None)
            if sp is not None:
                pn = sp.find("part-name")
                cur_name = (pn.text or "").strip() if pn is not None else ""
                if cur_name.lower() in generic_names and cur_name != detected:
                    if pn is None:
                        pn = etree.SubElement(sp, "part-name")
                    pn.text = detected
                    repairs.append(f"Labeled {pid} '{cur_name or pid}' -> '{detected}' from PDF staff margin")
    elif len(parts) == 1 and hint_filename:
        pid = parts[0].get("id", "P1")
        sp = next((sp for sp in root.findall("./part-list/score-part") if sp.get("id") == pid), None)
        if sp is not None:
            pn = sp.find("part-name")
            cur_name = (pn.text or "").strip() if pn is not None else ""
            if cur_name.lower() in generic_names:
                inst = theory.resolve_instrument(hint_filename)
                if inst:
                    if pn is None:
                        pn = etree.SubElement(sp, "part-name")
                    pn.text = inst.name_en
                    repairs.append(f"Renamed generic part '{cur_name or pid}' -> '{inst.name_en}' from filename")

    # 2. Downgrade illegal ties between DIFFERENT pitches into slurs (common violin OMR bug)
    for part in parts:
        occupied = {el.get("number", "1") for el in part.findall(".//slur")}
        for mnum, voice, (start, first), (end, second) in mismatched_ties(part):
            shared = {n.get("number","1") for n in first.findall("notations/slur[@type='start']")} & {
                n.get("number","1") for n in second.findall("notations/slur[@type='stop']")
            }
            number = next((str(i) for i in range(1, 17) if str(i) not in occupied), None)
            if not shared and number is None:
                continue
            for note, kind in ((first, "start"), (second, "stop")):
                for tie in list(note.findall("tie")) + list(note.findall("notations/tied")):
                    if tie.get("type") == kind:
                        tie.getparent().remove(tie)
                if not shared:
                    notation = note.find("notations")
                    if notation is None:
                        notation = etree.Element("notations")
                        at = next((i for i, child in enumerate(note)
                                   if child.tag in ("lyric", "play", "listen")), len(note))
                        note.insert(at, notation)
                    etree.SubElement(notation, "slur", type=kind, number=number)
            repairs.append(f"Measure {mnum} v{voice}: converted illegal tie ({start}->{end}) into slur")

    return serialize_musicxml(root), repairs


def _page_instruments(dst, src, page):
    """Check identities before stitching. Position alone is unsafe for reordered staves."""
    def spec(part):
        return next((s for s in part.getparent().findall("part-list/score-part")
                     if s.get("id") == part.get("id")), None)

    def name(element, tag):
        return " ".join(element.findtext(tag, "").casefold().split()) if element is not None else ""

    a, b = spec(dst), spec(src)
    first, current = name(a, "part-name"), name(b, "part-name")
    if first and current and first != current:
        raise ValueError(f"第 {page} 页声部名称或顺序变化（{first} / {current}），请逐页核对")
    if b is None or a is None:
        if src.find(".//instrument") is not None:
            raise ValueError(f"第 {page} 页缺少声部信息，无法匹配乐器")
        return
    instruments = a.findall("score-instrument")
    mapping = {}
    for item in b.findall("score-instrument"):
        matches = [i for i in instruments if name(i, "instrument-name") == name(item, "instrument-name")]
        if len(matches) == 1:
            mapping[item.get("id")] = matches[0].get("id")
        elif any(i.get("id") == item.get("id") for i in matches):
            mapping[item.get("id")] = item.get("id")
    for ref in src.iter("instrument", "midi-instrument", "instrument-change"):
        if not mapping.get(ref.get("id")):
            raise ValueError(f"第 {page} 页乐器编号无法与首页匹配，请逐页核对")
        ref.set("id", mapping[ref.get("id")])


def _concat_single_part_pages(page_xml_paths: list[Path], output_path: Path) -> tuple[Path, list[int]]:
    """Concatenate multi-page MusicXML/.mxl outputs safely, returning (output_path, per_page_measure_counts)."""
    if not page_xml_paths:
        raise ValueError("没有可拼接的识谱页")
    base_root = parse_musicxml(page_xml_paths[0])
    base_parts = base_root.findall("./part")
    if not base_parts:
        raise ValueError("First OMR page produced no parts")
    counts = {len(part.findall("measure")) for part in base_parts}
    if len(counts) != 1 or 0 in counts:
        raise ValueError("首页各声部小节数无法对齐")
    per_page_counts = [counts.pop()]
    if len(page_xml_paths) == 1:
        output_path.write_bytes(serialize_musicxml(base_root))
        return output_path, per_page_counts

    # Keep complete attributes. A clef, key or division change can occur on any
    # bar, and a later page may return to a previous setting on a single staff.
    last_number = base_parts[0].findall("./measure")[-1].get("number", "")
    m_counter = int(last_number) if last_number.isdecimal() else per_page_counts[0]
    for page_num, extra_path in enumerate(page_xml_paths[1:], 2):
        extra_parts = parse_musicxml(extra_path).findall("./part")
        if len(base_parts) != len(extra_parts):
            raise ValueError(f"第 {page_num} 页识别声部数与首页不同，已停止拼接，请逐页核对")
        counts = {len(part.findall("measure")) for part in extra_parts}
        if len(counts) != 1 or 0 in counts:
            raise ValueError(f"第 {page_num} 页各声部小节数无法对齐")
        count = counts.pop()
        for dst, src in zip(base_parts, extra_parts, strict=True):
            _page_instruments(dst, src, page_num)
            for offset, measure in enumerate(src.findall("measure"), start=1):
                if offset == 1:
                    pr = measure.find("print")
                    if pr is None:
                        pr = etree.Element("print")
                        measure.insert(0, pr)
                    pr.set("new-page", "yes")
                    pr.attrib.pop("page-number", None)
                measure.set("number", str(m_counter + offset))
                dst.append(measure)
        m_counter += count
        per_page_counts.append(count)

    output_path.write_bytes(serialize_musicxml(base_root))
    return output_path, per_page_counts


def _compare_measure_pitches(xml_a: Path, xml_b: Path) -> list[str]:
    """Compare every part and voice, including missing bars and changed rests."""
    from fractions import Fraction
    from itertools import zip_longest

    def signatures(part):
        divisions = 1
        for m in part.findall("measure"):
            events = []
            cursor = onset = Fraction(0)
            grace = 0
            for node in m:
                if node.tag == "attributes" and node.findtext("divisions"):
                    divisions = max(1, int(node.findtext("divisions")))
                elif node.tag in ("note", "forward", "backup"):
                    duration = Fraction(node.findtext("duration", "0")) / divisions
                    if node.tag == "backup":
                        cursor -= duration
                        continue
                    if node.tag == "forward":
                        cursor += duration
                        continue
                    if node.find("chord") is None:
                        onset = cursor
                        cursor += duration
                        grace = grace + 1 if node.find("grace") is not None else 0
                    pitch = (node.findtext("pitch/step",""), Fraction(node.findtext("pitch/alter","0")),
                             node.findtext("pitch/octave",""))
                    events.append((onset, grace, node.findtext("staff","1"), node.findtext("voice","1"),
                                   node.find("rest") is not None, node.find("cue") is not None, pitch, duration))
            yield m.get("number", "?"), (sorted(events),cursor)

    pa, pb = (parse_musicxml(p).findall("./part") for p in (xml_a, xml_b))
    differences = []
    for idx, (a, b) in enumerate(zip_longest(pa, pb), 1):
        if a is None or b is None:
            differences.append(f"P{idx}:*")
            continue
        for left, right in zip_longest(signatures(a), signatures(b)):
            if left is None or right is None or left[1] != right[1]:
                number = (left or right)[0]
                differences.append(number if idx == 1 else f"P{idx}:{number}")
    return differences


def _scan_layout(xml, page_counts, differences):
    """Keep printed labels, score offsets and part IDs separate, including pickups."""
    from itertools import accumulate

    root = parse_musicxml(xml)
    names = {p.get("id"):p.findtext("part-name","") for p in root.findall("part-list/score-part")}
    pending = set(differences)
    checks = []
    for index, part in enumerate(root.findall("part")):
        pid=part.get("id")
        for bar, m in enumerate(part.findall("measure"),1):
            number=m.get("number","")
            label=number if not index else f"P{index+1}:{number}"
            if label in pending:
                checks.append({"bar":bar,"number":number,"part_id":pid,"part_index":index,
                               "part_name":names.get(pid) or pid,"kind":"disagreement"})
    return {"page_starts":list(accumulate([1,*page_counts[:-1]])) if page_counts else [],
            "measures":sum(page_counts),"checks":checks}


def scan_review_checks(xml: bytes, validation: dict, cross: dict | None) -> list[dict]:
    """Locate review items by MusicXML part and physical offset, including pickups and Stage 3.7 GSCORE_UNCERTAIN markers."""
    from collections import defaultdict
    from urllib.parse import unquote

    cross = cross or {}
    manuscript = cross.get("manuscript") or {}
    printed = cross.get("printed") or {}
    checks = []
    issues = defaultdict(list)
    for issue in validation.get("issues", []):
        if issue["severity"] == "error":
            issues[issue["part_id"], str(issue["measure"])].append(issue)

    root = parse_musicxml(xml)
    names = {p.get("id"): p.findtext("part-name", "") for p in root.findall("part-list/score-part")}
    categories = {}
    for field, kind in (
        ("review", "proof"),
        ("beat_repeats", "repeat"),
        ("two_bar_repeats", "repeat"),
        ("reread", "reread"),
        ("octave_review", "octave"),
        ("rhythm_review", "rhythm"),
        ("slur_review", "slur"),
    ):
        for bar in manuscript.get(field, []):
            categories[bar] = kind

    flagged = []
    uncertains = []
    for index, part in enumerate(root.findall("part")):
        pid = part.get("id", "")
        for bar, measure in enumerate(part.findall("measure"), 1):
            number = measure.get("number", str(bar))
            failures = issues.get((pid, number), [])
            kind = categories.get(bar) if index == 0 else None
            bar_uncertains: list[tuple[str, str, dict | None, str]] = []
            from .orchestra_v094 import parse_gscore_uncertain_marker_ex

            for od in measure.findall("./direction/direction-type/other-direction"):
                txt = (od.text or "").strip()
                if not txt.startswith("GSCORE_UNCERTAIN:"):
                    continue
                v_u, _b_u, reason_u, pin_u = parse_gscore_uncertain_marker_ex(txt)
                bar_uncertains.append((v_u, reason_u, pin_u, txt))
            if not failures and not kind and not bar_uncertains:
                continue
            target = {
                "bar": bar, "number": number, "part_index": index,
                "part_id": pid, "part_name": names.get(pid) or pid,
            }
            for issue in failures:
                checks.append(dict(target, kind=issue["code"], voice=issue.get("voice") or ""))
            for v_u, reason_u, pin_u, raw_txt in bar_uncertains:
                entry_u = dict(target, kind="uncertain", voice=v_u, detail=reason_u, marker=raw_txt)
                if pin_u is not None:
                    entry_u["pin"] = pin_u
                uncertains.append(entry_u)
            if kind and (not failures or kind != "proof"):
                flagged.append(dict(target, kind=kind))

    # Keep actionable issues & Stage 3.7 explicit uncertainty markers ahead of general review, preserving score order.
    checks.extend(uncertains)
    checks.extend(item for item in flagged if item["kind"] == "slur")
    checks.extend(printed.get("checks", []))
    checks.extend(item for item in flagged if item["kind"] != "slur")
    return checks


def _crosscheck_augmentation_dots(primary: bytes, secondary: bytes) -> tuple[bytes, list[str]]:
    """Resolve a single extra dot using an independent, complete reading of the bar."""
    from fractions import Fraction

    first = validate_musicxml(primary)
    targets = {(i.part_id, i.measure_number) for i in first.issues if i.code == "measure_duration_mismatch"}
    if not targets:
        return primary, []
    a, b = parse_musicxml(primary), parse_musicxml(secondary)
    # Separate parts may be condensed or reordered by a reader.
    if len(a.findall("part")) != 1 or len(b.findall("part")) != 1:
        return primary, []
    left, right = a.findall("part/measure"), b.findall("part/measure")
    if len(left) != len(right):
        return primary, []
    pid = a.find("part").get("id")
    blocked = {i.measure_number for i in validate_musicxml(secondary).issues if i.severity == "error"}

    def context(bars):
        divisions = 1
        meter = None
        for m in bars:
            for attr in m.findall("attributes"):
                divisions = int(attr.findtext("divisions", str(divisions)))
                if attr.find("time") is not None:
                    meter = (attr.findtext("time/beats"), attr.findtext("time/beat-type"))
            yield m, divisions, meter

    def signature(n):
        return (n.findtext("voice", "1"), n.findtext("staff", "1"), n.find("rest") is not None,
                n.findtext("pitch/step"), n.findtext("pitch/octave"), Fraction(n.findtext("pitch/alter","0")),
                n.findtext("type"))

    edits = []
    for (m, div, meter), (other, scale, other_meter) in zip(context(left), context(right), strict=True):
        number = m.get("number")
        if ((pid, number) not in targets or number != other.get("number") or number in blocked
            or not meter or meter != other_meter or None in meter or min(div, scale) <= 0):
            continue
        if any(x.get("implicit") == "yes" or x.xpath(
            "backup|forward|note/chord|note/grace|note/time-modification|note/cue|note/unpitched|note/dot[2]"
        ) for x in (m,other)):
            continue
        pairs = list(zip(m.findall("note"),other.findall("note")))
        if not pairs or len(m.findall("note")) != len(other.findall("note")):
            continue
        if any(signature(n) != signature(r) for n,r in pairs):
            continue
        candidates = [(n,r) for n,r in pairs if (n.find("dot") is None) != (r.find("dot") is None)
                      or int(n.findtext("duration"))*scale != int(r.findtext("duration"))*div]
        if len(candidates) != 1:
            continue
        n, r = candidates[0]
        dot = n.find("dot")
        old = int(n.findtext("duration"))
        if dot is None or r.find("dot") is not None or old % 3 or 2*old*scale != 3*int(r.findtext("duration"))*div:
            continue
        # Do not alter the second engine's raw document or replace any
        # primary pitch, voice, articulation, beam, or other notation.
        n.remove(dot)
        n.find("duration").text = str(2*old//3)
        edits.append(f"{pid} 第 {number} 小节已按另一引擎的同音高、同节拍读数移除多识别的附点，请复核")
    if not edits:
        return primary, []
    amended = serialize_musicxml(a)
    after = validate_musicxml(amended)
    if after.error_count != first.error_count - len(edits) or not set(after.issues) <= set(first.issues):
        return primary, []
    return amended, edits


def run_omr(
    input_path: Path | str,
    output_dir: Path | str,
    *,
    engine: OmrEngine = "auto",
    pages: list[int] | None = None,
    clean_pencil_noise: bool = False,
    force_single_part: bool = False,
    enrich_text: bool = True,
    export_mscz: bool = False,
    timeout_seconds: int = 300,
    progress_cb: ProgressCb | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    """Run end-to-end OMR: PDF prep -> Audiveris/homr/dual -> orchestral repair -> OCR text enrichment -> validation."""
    t0 = time.perf_counter()
    requested_dual = engine == "dual"
    if engine == "auto":
        st_auto = detect_engines()
        if st_auto.homr_cmd and st_auto.audiveris_cmd:
            engine = "dual"

    if engine == "dual":
        status = detect_engines()
        if not (status.homr_cmd and status.audiveris_cmd):
            engine = "auto"
        else:
            out_dir = Path(output_dir).resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
            if progress_cb:
                progress_cb(12, 100, "自动双引擎 [1/2]：正在运行 HOMR 深度学习识谱…")
            first_error = None
            try:
                res_h = run_omr(
                    input_path,
                    out_dir / "_homr",
                    engine="homr",
                    pages=pages,
                    clean_pencil_noise=clean_pencil_noise,
                    force_single_part=force_single_part,
                    enrich_text=enrich_text,
                    export_mscz=False,
                    timeout_seconds=timeout_seconds,
                    progress_cb=(lambda d, t, m: progress_cb(12 + int(38 * d / max(1, t)), 100, m)) if progress_cb else None,
                    cancel_event=cancel_event,
                )
            except Exception as exc:
                if str(exc) == "OMR_CANCELLED" or (cancel_event is not None and cancel_event.is_set()):
                    raise RuntimeError("OMR_CANCELLED") from exc
                first_error = str(exc)
                res_h = None
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("OMR_CANCELLED")
            if progress_cb:
                progress_cb(52, 100, "自动双引擎 [2/2]：正在运行 Audiveris 5.11 交叉校对…")
            res_a = None
            try:
                res_a = run_omr(
                    input_path,
                    out_dir / "_audiveris",
                    engine="audiveris",
                    pages=pages,
                    clean_pencil_noise=clean_pencil_noise,
                    force_single_part=force_single_part,
                    enrich_text=enrich_text,
                    export_mscz=False,
                    timeout_seconds=timeout_seconds,
                    progress_cb=(lambda d, t, m: progress_cb(52 + int(38 * d / max(1, t)), 100, m)) if progress_cb else None,
                    cancel_event=cancel_event,
                )
            except Exception as exc:
                if str(exc) == "OMR_CANCELLED" or (cancel_event is not None and cancel_event.is_set()):
                    raise RuntimeError("OMR_CANCELLED") from exc
                if res_h is None:
                    raise RuntimeError(f"HOMR 失败（{first_error}），Audiveris 也失败（{exc}）。") from exc
                res_a = None

            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("OMR_CANCELLED")
            notice = ""
            if res_h is not None and res_a is not None:
                pages_h = [p["page"] for p in res_h["rendered_pages"]]
                pages_a = [p["page"] for p in res_a["rendered_pages"]]
                if pages_h != pages_a or not pages_h:
                    notice = "两种引擎处理的页码不同，无法交叉校对。"
                    if set(pages_h) < set(pages_a):
                        res_h = None
                    else:
                        res_a = None
            paired = res_h is not None and res_a is not None
            winner = res_h if res_h is not None else res_a
            disagreed_bars: list[str] = []
            if paired:
                disagreed_bars = _compare_measure_pitches(
                    Path(res_h["musicxml_path"]), Path(res_a["musicxml_path"])
                )
                # Prefer engine with fewer validation errors; tie-break by homr (empirically stronger on parts/scans)
                eh = res_h["validation"]["error_count"]
                ea = res_a["validation"]["error_count"]
                ph = len(res_h["validation"]["parts"])
                pa = len(res_a["validation"]["parts"])
                # Never select a truncated score simply because it has fewer errors.
                counts_h = [p["measure_count"] for p in res_h["validation"]["parts"]]
                counts_a = [p["measure_count"] for p in res_a["validation"]["parts"]]
                if ea < eh and pa == ph and counts_h == counts_a:
                    winner = res_a

            # Copy winning MusicXML into top out_dir
            final_xml = out_dir / Path(winner["musicxml_path"]).name
            original = Path(winner["musicxml_path"]).read_bytes()
            corrected, edits = original, []
            if paired and winner["validation"]["error_count"]:
                other = res_a if winner is res_h else res_h
                if winner.get("pages_processed") == other.get("pages_processed"):
                    try:
                        corrected, edits = _crosscheck_augmentation_dots(original, Path(other["musicxml_path"]).read_bytes())
                    except (ValueError, TypeError, ZeroDivisionError) as exc:
                        logging.getLogger(__name__).warning("Timing cross-check skipped: %s", exc)
            if winner is res_h and res_a is not None and disagreed_bars:
                from symscore.printed_review import check_upper_chords
                try:
                    corrected, pitches = check_upper_chords(
                        corrected, Path(res_a["musicxml_path"]).read_bytes(), res_h["rendered_pages"]
                    )
                except (OSError, ValueError, IndexError, KeyError, TypeError, ZeroDivisionError) as exc:
                    logging.getLogger(__name__).warning("Ledger cross-check skipped: %s", exc)
                    pitches = []
            else:
                pitches = []
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("OMR_CANCELLED")
            final_xml.write_bytes(corrected)
            mscz_path = None
            if export_mscz and find_musescore() is not None:
                mscz_target = final_xml.with_suffix(".mscz")
                convert_with_musescore(final_xml, mscz_target)
                mscz_path = str(mscz_target)

            winner = dict(winner)
            if edits or pitches:
                winner["validation"] = validate_musicxml(corrected).to_dict()
                winner["repairs_applied"] = [*winner.get("repairs_applied", []), *edits, *pitches]
            if paired:
                winner["engine"] = f"dual->{winner['engine']}"
            else:
                winner["repairs_applied"] = [
                    *winner.get("repairs_applied", []),
                    notice + f"本次仅使用 {winner['engine']} 的结果，请核对页码和原谱。",
                ]
            winner["musicxml_path"] = str(final_xml)
            winner["mscz_path"] = mscz_path
            winner["cross_check"] = {
                "printed": _scan_layout(corrected, winner.get("page_counts", []), disagreed_bars),
                "homr_errors": res_h["validation"]["error_count"] if res_h else None,
                "audiveris_errors": res_a["validation"]["error_count"] if res_a else None,
                "disagreed_measures": disagreed_bars,
                "rhythm_repairs": edits,
                "ledger_repairs": pitches,
            }
            winner["elapsed_seconds"] = round(time.perf_counter() - t0, 2)
            return winner

    inp = Path(input_path).resolve()
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    status = detect_engines()
    chosen: Literal["audiveris", "homr"] | None = None
    if engine == "audiveris":
        if not status.audiveris_cmd:
            raise RuntimeError("Audiveris is not installed or not found on PATH / AUDIVERIS_EXE.")
        chosen = "audiveris"
    elif engine == "homr":
        if not status.homr_cmd:
            raise RuntimeError("homr is not installed. Run `uv add homr` or install into .venv-homr.")
        chosen = "homr"
    else:
        if status.homr_cmd:
            chosen = "homr"
        elif status.audiveris_cmd:
            chosen = "audiveris"
        else:
            raise RuntimeError(
                "No OMR engine found (neither `homr` nor `Audiveris`). Install one first."
            )

    from symscore.pdf_prep import extract_pdf_part_names, prepare_omr_pages
    from symscore.text_enrich import enrich_musicxml_from_scan_ocr

    prep_dir = out_dir / "prepared_pages"
    prep = prepare_omr_pages(
        inp,
        prep_dir,
        pages=pages,
        target_width=2200 if chosen == "homr" else 2480,
        clean_pencil_noise=clean_pencil_noise,
        skip_non_music=True,
    )
    rendered_pages = prep["rendered_pages"]
    if not rendered_pages:
        raise RuntimeError("No music pages detected after skipping blank/cover pages.")

    raw_xml_paths: list[Path] = []
    engine_logs: list[str] = []

    if chosen == "homr":
        assert status.homr_cmd is not None
        total_pg = max(1, len(rendered_pages))
        for p_idx, rp in enumerate(rendered_pages, start=1):
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("OMR_CANCELLED")
            if progress_cb:
                progress_cb(15 + int(70 * (p_idx - 1) / total_pg), 100, f"HOMR 深度学习正在识别第 {rp['page']} 页 ({p_idx}/{total_pg})…")
            img_p = Path(rp["image_path"])
            expected_xml = img_p.with_suffix(".musicxml")
            # A successful exit can still mean no music was recognized.
            # Keep earlier artifacts out of the current engine's output path.
            if expected_xml.exists():
                stage = Path(tempfile.mkdtemp(prefix="homr_", dir=out_dir))
                img_p = Path(shutil.copyfile(img_p, stage / img_p.name))
                expected_xml = img_p.with_suffix(".musicxml")
            # OpenCV inside homr fails on Windows paths containing non-ASCII (e.g. Chinese) chars;
            # stage into a clean ASCII temp path whenever non-ASCII is present.
            if not str(img_p).isascii():
                with tempfile.TemporaryDirectory(prefix="gm_homr_") as tmp_ascii:
                    staged_img = Path(tmp_ascii) / f"page_{rp['page']:03d}{img_p.suffix}"
                    shutil.copyfile(img_p, staged_img)
                    rc, log_tail = _run_cancellable_cmd(
                        [*status.homr_cmd, str(staged_img)],
                        timeout_seconds=timeout_seconds,
                        cancel_event=cancel_event,
                    )
                    engine_logs.append(log_tail)
                    staged_xml = staged_img.with_suffix(".musicxml")
                    if rc != 0 or not staged_xml.is_file():
                        raise RuntimeError(
                            f"homr failed on page {rp['page']} (exit {rc}): {engine_logs[-1]}"
                        )
                    shutil.copyfile(staged_xml, expected_xml)
            else:
                rc, log_tail = _run_cancellable_cmd(
                    [*status.homr_cmd, str(img_p)],
                    timeout_seconds=timeout_seconds,
                    cancel_event=cancel_event,
                )
                engine_logs.append(log_tail)
                if rc != 0 or not expected_xml.is_file():
                    raise RuntimeError(
                        f"homr failed on page {rp['page']} (exit {rc}): {engine_logs[-1]}"
                    )
            raw_xml_paths.append(expected_xml)
    else:
        assert status.audiveris_cmd is not None
        aud_out = out_dir / "audiveris_raw"
        aud_out.mkdir(parents=True, exist_ok=True)
        if any(aud_out.iterdir()):
            aud_out = Path(tempfile.mkdtemp(prefix="run_", dir=aud_out))
        total_pg = max(1, len(rendered_pages))
        for p_idx, rp in enumerate(rendered_pages, start=1):
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("OMR_CANCELLED")
            if progress_cb:
                progress_cb(15 + int(70 * (p_idx - 1) / total_pg), 100, f"Audiveris 5.11 正在识别第 {rp['page']} 页 ({p_idx}/{total_pg})…")
            img_p = Path(rp["image_path"])
            need_ascii = not (str(img_p).isascii() and str(aud_out).isascii())
            if need_ascii:
                with tempfile.TemporaryDirectory(prefix="gm_aud_") as tmp_ascii:
                    tmp_p = Path(tmp_ascii)
                    staged_img = tmp_p / f"page_{rp['page']:03d}{img_p.suffix}"
                    staged_out = tmp_p / "out"
                    staged_out.mkdir(exist_ok=True)
                    shutil.copyfile(img_p, staged_img)
                    rc, log_tail = _run_cancellable_cmd(
                        [
                            *status.audiveris_cmd,
                            "-batch",
                            "-transcribe",
                            "-export",
                            "-output",
                            str(staged_out),
                            str(staged_img),
                        ],
                        timeout_seconds=timeout_seconds,
                        cancel_event=cancel_event,
                    )
                    engine_logs.append(log_tail)
                    cands = sorted(staged_out.rglob(f"{staged_img.stem}*.mxl")) + sorted(
                        staged_out.rglob(f"{staged_img.stem}*.xml")
                    )
                    if rc != 0 or not cands:
                        raise RuntimeError(
                            f"Audiveris failed on page {rp['page']} (exit {rc}): {engine_logs[-1]}"
                        )
                    dst_c = aud_out / f"{img_p.stem}{cands[0].suffix}"
                    shutil.copyfile(cands[0], dst_c)
                    raw_xml_paths.append(dst_c)
            else:
                rc, log_tail = _run_cancellable_cmd(
                    [
                        *status.audiveris_cmd,
                        "-batch",
                        "-transcribe",
                        "-export",
                        "-output",
                        str(aud_out),
                        str(img_p),
                    ],
                    timeout_seconds=timeout_seconds,
                    cancel_event=cancel_event,
                )
                engine_logs.append(log_tail)
                candidates = sorted(aud_out.rglob(f"{img_p.stem}*.mxl")) + sorted(
                    aud_out.rglob(f"{img_p.stem}*.xml")
                )
                if rc != 0 or not candidates:
                    raise RuntimeError(
                        f"Audiveris failed on page {rp['page']} (exit {rc}): {engine_logs[-1]}"
                    )
                raw_xml_paths.append(candidates[0])

    merged_raw = out_dir / f"{inp.stem}.raw.musicxml"
    _, per_page_counts = _concat_single_part_pages(raw_xml_paths, merged_raw)

    first_music_idx = rendered_pages[0]["page"] - 1
    detected_names = extract_pdf_part_names(inp, page_index=first_music_idx)
    repaired_bytes, repairs = repair_omr_musicxml(
        merged_raw,
        hint_filename=inp.name,
        detected_part_names=detected_names or None,
        force_single_part=force_single_part,
    )
    if enrich_text:
        try:
            repaired_bytes, ocr_injections = enrich_musicxml_from_scan_ocr(
                repaired_bytes,
                rendered_pages,
                per_page_measure_counts=per_page_counts,
            )
            if ocr_injections:
                repairs.append(f"OCR recovered {len(ocr_injections)} text/rehearsal marking(s): " + ", ".join(ocr_injections[:8]))
        except Exception:
            logging.getLogger(__name__).warning("Score text OCR failed", exc_info=True)
            repairs.append("文字识别未完成，请对照原谱核对速度、排练号、力度和演奏法。")
    final_xml = out_dir / f"{inp.stem}.musicxml"
    final_xml.write_bytes(repaired_bytes)

    report = validate_musicxml(repaired_bytes)

    mscz_path = None
    if export_mscz and find_musescore() is not None:
        mscz_target = out_dir / f"{inp.stem}.mscz"
        convert_with_musescore(final_xml, mscz_target)
        mscz_path = str(mscz_target)

    checks = {"printed": _scan_layout(repaired_bytes, per_page_counts, [])}
    if requested_dual:
        checks.update({
            "homr_errors": report.error_count if chosen == "homr" else None,
            "audiveris_errors": report.error_count if chosen == "audiveris" else None,
            "disagreed_measures": [],
        })
        repairs.append("双引擎未同时可用，本次仅运行一种识谱引擎，请核对原稿。")
    return {
        "engine": chosen,
        "input": str(inp),
        "musicxml_path": str(final_xml),
        "mscz_path": mscz_path,
        "pages_processed": len(rendered_pages),
        "page_counts": per_page_counts,
        "cross_check": checks,
        "rendered_pages": rendered_pages,
        "skipped_pages": prep["skipped_pages"],
        "repairs_applied": repairs,
        "validation": report.to_dict(),
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
    }


_ = merge_parts  # keep module dependency explicit
