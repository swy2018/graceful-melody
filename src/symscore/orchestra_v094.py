"""v0.9.4 Berlin-Philharmonic Pre-Concert Stage-Readiness Gate, Auto-Prepare & Certificate PDF.

Implements the Head Librarian's pre-dress-rehearsal sign-off workflow (MusicXML 4.0 XSD-compliant):
  1. `audit_preconcert_readiness`:
     5-pillar Stage-Readiness Audit (0-100 score + STAGE_READY / WARNING / BLOCKED grade):
       - Pillar 1: Barenreiter / Chamber Score Order & Complete Closed Family Section Brackets
       - Pillar 2: Full-Orchestra Structural Consistency (meters, rehearsals, repeats, fermatas, tempos)
       - Pillar 3: Daniels Instrumentation & Playable Range Warnings (concert-score & cue-aware)
       - Pillar 4: Long-Rest Cue-Entry Safety (aligned with `generate_cue_notes`: pitched parts only,
         pickup/tutti/fermata/ending-aware)
       - Pillar 5: Concert-Hall Physical Paper Geometry (`<scaling>` mm match) & Page-Turn Readiness
         (aligned with `optimize_page_turns` page capacity)
  2. `auto_prepare_orchestral_score`:
     One-click atomic stage preparation (Score Order -> Structural Sync -> Octave-Fitted Cue Notes
     -> Concert Paper & Smart Page Turns) returning verified Before -> After readiness scores.
  3. `build_preconcert_readiness_pdf`:
     Renders an Urtext A4 Pre-Concert Stage-Readiness Certificate PDF (CJK-capable, ASCII-safe
     in `helv`, width-measured columns, dynamic boxes & red frame on every continuation page).
"""

from __future__ import annotations

import math
import re

import fitz
from lxml import etree

from symscore.ops import _get_part_name, serialize_musicxml
from symscore.orchestra_pro import (
    _count_measure_playable_notes,
    _generate_cue_notes_tree,
    _part_is_pitched,
)
from symscore.orchestra_v090 import (
    CONCERT_PAPER_PRESETS,
    _PAGE_SLOTS_BY_PRESET,
    _apply_concert_page_layout_tree,
    _bar_visual_slots,
    _optimize_page_turns_tree,
)
from symscore.orchestra_v092 import (
    DESK_ROSTER_PRESETS,
    _pdf_font,
    _sync_structural_marks_tree,
    audit_score_consistency,
)
from symscore.orchestra_v093 import (
    _fit_text_to_width,
    _insert_fitted_textbox,
    _new_report_page,
    _standardize_orchestral_score_order_tree,
    _xml_safe_text,
    analyze_orchestral_instrumentation,
    classify_orchestral_instrument,
)
from symscore.theory import load_theory
from symscore.validator import _sanitize_musicxml40_xsd_quirks, parse_musicxml

_BRACKETABLE_FAMILIES = frozenset({"woodwinds", "brass", "percussion", "voices", "strings"})


def _measure_breaks_cue_rest_run(measure: etree._Element) -> bool:
    """Return True if measure contains structural markers that break a cue-eligible rest run (A03)."""
    if measure.find(".//fermata") is not None:
        return True
    if measure.find("./barline/ending") is not None:
        return True
    ms = measure.find("./attributes/measure-style")
    if ms is not None:
        if (
            ms.find("measure-repeat") is not None
            or ms.find("beat-repeat") is not None
            or ms.find("slash") is not None
        ):
            return True
    for d in measure.findall("./direction"):
        off = d.find("offset")
        if off is not None:
            off_txt = "".join(off.itertext()).strip()
            if off_txt:
                try:
                    if abs(float(off_txt)) > 1e-6:
                        return True
                except ValueError:
                    pass
    return False


def _measure_is_real_rest_only(measure: etree._Element) -> bool:
    """Return True if measure has no real non-cue sounding notes (rests/cue-only/empty)."""
    for n in measure.findall("./note"):
        if n.find("cue") is not None:
            continue
        if n.find("rest") is None:
            return False
    return True


def _measure_has_cue(measure: etree._Element) -> bool:
    return any(n.find("cue") is not None for n in measure.findall("./note"))


def _audit_long_rest_cues(root: etree._Element, *, threshold: int = 12) -> list[dict]:
    """Detect pitched-part entrances after >= `threshold` consecutive rest bars lacking `<cue/>` (A03)."""
    parts = root.findall("./part")
    if len(parts) < 2:
        return []
    theory = load_theory()
    min_rest = max(4, int(threshold))

    # Precompute pitched status and per-measure playable note counts for donor-availability checks
    part_info: list[dict] = []
    for p in parts:
        pid = p.get("id") or ""
        pname = _get_part_name(root, pid) or pid
        inst = theory.resolve_instrument(pname)
        pitched = _part_is_pitched(p, inst)
        ms = p.findall("./measure")
        part_info.append(
            {
                "id": pid,
                "name": pname,
                "pitched": pitched,
                "measures": ms,
                "playable": [_count_measure_playable_notes(m) for m in ms] if pitched else [0] * len(ms),
            }
        )

    uncued: list[dict] = []
    for p_idx, pinfo in enumerate(part_info):
        if not pinfo["pitched"]:
            continue
        ms = pinfo["measures"]
        run_len = 0
        run_start_num = ""
        for idx, m in enumerate(ms):
            m_num = (m.get("number") or str(idx + 1)).strip()
            is_pickup = (m.get("implicit") == "yes") or (m_num == "0")
            if _measure_is_real_rest_only(m):
                if _measure_breaks_cue_rest_run(m):
                    run_len = 0
                    run_start_num = ""
                    continue
                if not is_pickup:
                    if run_len == 0:
                        run_start_num = m_num
                    run_len += 1
            else:
                if run_len >= min_rest:
                    look_start = max(0, idx - 2)
                    has_cue = any(_measure_has_cue(ms[k]) for k in range(look_start, idx))
                    # Only flag if at least one OTHER pitched part actually plays during [look_start, idx) (not Grand Pause!)
                    has_donor = any(
                        other_idx != p_idx
                        and other["pitched"]
                        and any(
                            k < len(other["playable"]) and other["playable"][k] > 0
                            for k in range(look_start, idx)
                        )
                        for other_idx, other in enumerate(part_info)
                    )
                    if not has_cue and has_donor:
                        uncued.append(
                            {
                                "part_id": pinfo["id"],
                                "part_name": pinfo["name"],
                                "rest_start_bar": run_start_num,
                                "entrance_bar": m_num,
                                "rest_bars": run_len,
                            }
                        )
                run_len = 0
                run_start_num = ""
    return uncued


def _audit_score_order_and_brackets(root: etree._Element, *, order_preset: str) -> tuple[bool, bool, list[str]]:
    """Return `(order_ok, brackets_ok, expected_order)` verifying EVERY multi-part bracketable family (A04)."""
    part_list = root.find("./part-list")
    if part_list is None:
        return True, True, []
    score_parts = list(part_list.findall("./score-part"))
    if len(score_parts) < 2:
        return True, True, [sp.get("id") or "" for sp in score_parts]

    old_order = [sp.get("id") or "" for sp in score_parts]
    classified: list[tuple[tuple[int, int, int], str, str]] = []
    for orig_idx, sp in enumerate(score_parts):
        pid = sp.get("id") or ""
        pname = _get_part_name(root, pid) or pid
        info = classify_orchestral_instrument(pname)
        rank = info["rank"]
        if order_preset == "chamber_strings_first" and info["family"] == "strings":
            rank -= 550
        classified.append(((rank, info["sub_num"], orig_idx), pid, info["family"]))

    classified.sort(key=lambda x: x[0])
    expected_order = [c[1] for c in classified]
    order_ok = old_order == expected_order

    # A04: Walk <part-list> children in order tracking matched start/stop <part-group> spans with group-symbol != "none"
    open_groups: dict[str, tuple[str, set[str]]] = {}
    closed_bracket_spans: list[set[str]] = []
    for ch in part_list:
        if ch.tag == "part-group":
            gtype = (ch.get("type") or "").strip().lower()
            gnum = (ch.get("number") or "1").strip()
            if gtype == "start":
                gsym = (ch.findtext("group-symbol") or "bracket").strip().lower()
                open_groups[gnum] = (gsym, set())
            elif gtype == "stop" and gnum in open_groups:
                gsym, members = open_groups.pop(gnum)
                if gsym != "none" and len(members) >= 2:
                    closed_bracket_spans.append(members)
        elif ch.tag == "score-part":
            pid = ch.get("id") or ""
            if pid:
                for _gsym, members in open_groups.values():
                    members.add(pid)

    fam_members: dict[str, set[str]] = {}
    for _, pid, fam in classified:
        if fam in _BRACKETABLE_FAMILIES and pid:
            fam_members.setdefault(fam, set()).add(pid)

    brackets_ok = True
    for fam, members in fam_members.items():
        if len(members) >= 2:
            if not any(members.issubset(span) for span in closed_bracket_spans):
                brackets_ok = False
                break

    return order_ok, brackets_ok, expected_order


def _audit_page_layout_and_turns(root: etree._Element, *, paper_preset: str) -> dict:
    """Verify physical paper dimensions (via `<scaling>` mm) and `optimize_page_turns`-exact page capacity (A05)."""
    preset_spec = CONCERT_PAPER_PRESETS[paper_preset]
    exp_w_mm = float(preset_spec["width_mm"])
    exp_h_mm = float(preset_spec["height_mm"])

    mm_per_tenths = 7.0 / 40.0
    scaling_ok = True
    sc = root.find("./defaults/scaling")
    if sc is not None:
        # L02c: Reject explicit zero, negative, or non-finite scaling instead of silently falling back!
        try:
            mm_val = float((sc.findtext("millimeters") or "").strip())
            t_val = float((sc.findtext("tenths") or "").strip())
            if not (math.isfinite(mm_val) and math.isfinite(t_val) and mm_val > 0 and t_val > 0):
                scaling_ok = False
            else:
                mm_per_tenths = mm_val / t_val
        except ValueError:
            scaling_ok = False

    def _read_dims(pl_el: etree._Element) -> tuple[float, float] | None:
        try:
            pw_mm = float((pl_el.findtext("page-width") or "").strip()) * mm_per_tenths
            ph_mm = float((pl_el.findtext("page-height") or "").strip()) * mm_per_tenths
            if not (math.isfinite(pw_mm) and math.isfinite(ph_mm) and pw_mm > 0 and ph_mm > 0):
                return None
            return pw_mm, ph_mm
        except ValueError:
            return None

    def _dims_valid(pl_el: etree._Element) -> bool:
        dims = _read_dims(pl_el)
        if dims is None:
            return False
        pw_mm, ph_mm = dims
        direct_ok = abs(pw_mm - exp_w_mm) <= 8.0 and abs(ph_mm - exp_h_mm) <= 8.0
        rot_ok = abs(pw_mm - exp_h_mm) <= 8.0 and abs(ph_mm - exp_w_mm) <= 8.0
        return direct_ok or rot_ok

    def _margins_valid(pl_el: etree._Element, eff_w_mm: float, eff_h_mm: float) -> bool:
        pms = pl_el.findall("./page-margins")
        if not pms:
            return False
        parsed_by_type: dict[str, dict[str, float]] = {}
        min_bind = max(10.0, 0.7 * float(preset_spec["binding_mm"]))
        for pm in pms:
            ptype = (pm.get("type") or "both").strip().lower()
            vals: dict[str, float] = {}
            for side in ("left-margin", "right-margin", "top-margin", "bottom-margin"):
                txt = (pm.findtext(side) or "").strip()
                if not txt:
                    return False
                try:
                    v_mm = float(txt) * mm_per_tenths
                except ValueError:
                    return False
                if not math.isfinite(v_mm) or v_mm < 5.0:
                    return False
                vals[side] = v_mm
            # L02a: Printable area after subtracting margins MUST remain strictly positive!
            if (vals["left-margin"] + vals["right-margin"]) >= eff_w_mm or (vals["top-margin"] + vals["bottom-margin"]) >= eff_h_mm:
                return False
            parsed_by_type[ptype] = vals
        # L02b/L04: Verify actual binding-side mirror parity!
        # A `both` margin block applies identically to odd (recto) AND even (verso) pages,
        # so BOTH left and right margins must meet the binding minimum for duplex printing!
        if "both" in parsed_by_type:
            b = parsed_by_type["both"]
            if min(b["left-margin"], b["right-margin"]) < min_bind:
                return False
            return True
        if "odd" in parsed_by_type and "even" in parsed_by_type:
            o = parsed_by_type["odd"]
            e = parsed_by_type["even"]
            recto_ok = o["left-margin"] >= min_bind and e["right-margin"] >= min_bind
            verso_ok = o["right-margin"] >= min_bind and e["left-margin"] >= min_bind
            return recto_ok or verso_ok
        return False

    pl = root.find("./defaults/page-layout")
    has_page_layout = False
    if scaling_ok and pl is not None and _dims_valid(pl):
        base_dims = _read_dims(pl)
        assert base_dims is not None
        if _margins_valid(pl, base_dims[0], base_dims[1]):
            has_page_layout = True
            # L02a/b: Reject invalid local <print><page-layout> dimension/margin overrides!
            for local_pl in root.findall("./part/measure/print/page-layout"):
                loc_has_dim = local_pl.find("page-width") is not None or local_pl.find("page-height") is not None
                if loc_has_dim and not _dims_valid(local_pl):
                    has_page_layout = False
                    break
                loc_dims = _read_dims(local_pl) if loc_has_dim else base_dims
                eff_margin_el = local_pl if local_pl.findall("./page-margins") else pl
                if loc_dims is None or not _margins_valid(eff_margin_el, loc_dims[0], loc_dims[1]):
                    has_page_layout = False
                    break

    parts = root.findall("./part")
    part_measures = [p.findall("./measure") for p in parts]
    n_bars = min((len(ms) for ms in part_measures), default=0)

    # Compute exact visual slots & page capacity matching `optimize_page_turns`!
    base_cap = float(_PAGE_SLOTS_BY_PRESET.get(paper_preset, 44))
    if len(parts) <= 1:
        page_capacity = base_cap
    else:
        staves_per_page = max(8.0, base_cap / 4.0)
        sys_per_page = max(1, int(round(staves_per_page / len(parts))))
        page_capacity = max(4.0, float(sys_per_page * 5))

    in_tail = [False] * n_bars
    if len(parts) == 1 and n_bars > 0:
        for i in range(n_bars):
            mr_txt = part_measures[0][i].findtext("./attributes/measure-style/multiple-rest")
            if mr_txt and mr_txt.strip().isdigit():
                span = int(mr_txt.strip())
                if span >= 2:
                    for k in range(i + 1, min(n_bars, i + span)):
                        in_tail[k] = True
    est_slots = sum(_bar_visual_slots(part_measures[0][i], in_tail[i]) for i in range(n_bars)) if n_bars > 0 else 0.0

    has_new_page = root.find(".//print[@new-page='yes']") is not None
    has_vs = any(
        "v.s." in (w.text or "").strip().lower()
        for w in root.findall(".//direction/direction-type/words")
    )
    has_multirest = root.find(".//attributes/measure-style/multiple-rest") is not None
    # v1.0.0-beta10: Conductor full scores (>= 2 parts) must NEVER be forced to stamp single-player
    # V.S. warnings or 5-bar page-turn breaks; page-turn anchors apply only to single-part books!
    is_full_score = len(parts) >= 2
    needs_turns = (not is_full_score) and (est_slots > page_capacity)
    turns_ok = (not needs_turns) or has_new_page or has_vs
    return {
        "is_full_score": is_full_score,
        "has_concert_page_layout": has_page_layout,
        "has_turn_anchors": has_new_page or has_vs,
        "has_multirests": has_multirest,
        "needs_turns": needs_turns,
        "turns_ok": turns_ok,
        "estimated_slots": round(est_slots, 1),
        "page_capacity": round(page_capacity, 1),
        "layout_ok": has_page_layout and turns_ok,
    }


_GSCORE_PIN_RE = re.compile(
    r"@p=(?P<page>[0-9]{1,6}),x=(?P<x>(?:0(?:\.[0-9]{1,12})?|1(?:\.0{1,12})?)),y=(?P<y>(?:0(?:\.[0-9]{1,12})?|1(?:\.0{1,12})?))(?:\||$)"
)


def parse_gscore_uncertain_marker_ex(txt: str) -> tuple[str, str, str, dict | None]:
    """Extract URL-decoded `(voice, bar_str, detail, pin_dict_or_none)` supporting both Stage 3.7 and Stage 3.9 pixel-grounded pins.

    Parses structured `@p=...,x=...,y=...` BEFORE URL-decoding the detail text so legacy Stage 3.7 encoded strings
    containing `%40p%3D...` are never misinterpreted as Stage 3.9 pins (Codex P02/P07/P10).
    """
    from urllib.parse import unquote

    body = txt[len("GSCORE_UNCERTAIN:") :] if txt.startswith("GSCORE_UNCERTAIN:") else txt
    if body.startswith("V=") or body.startswith("v="):
        parts = body.split(":", 2)
        v_u = unquote(parts[0][2:]).strip() if len(parts) >= 1 else ""
        b_u = unquote(parts[1]).strip() if len(parts) >= 2 else ""
        raw_d_enc = parts[2].strip() if len(parts) >= 3 else ""
    else:
        v_u, b_u, raw_d_enc = "", "", body.strip()

    pin: dict | None = None
    if raw_d_enc:
        m_pin = _GSCORE_PIN_RE.search(raw_d_enc)
        if m_pin:
            page_i = int(m_pin.group("page"))
            px = float(m_pin.group("x"))
            py = float(m_pin.group("y"))
            if 0 <= page_i <= 999999 and 0.0 <= px <= 1.0 and 0.0 <= py <= 1.0:
                pin = {"page": page_i, "x": px, "y": py}
                before = unquote(raw_d_enc[: m_pin.start()]).strip(" |:")
                after = unquote(raw_d_enc[m_pin.end() :]).strip(" |:")
                raw_d = f"{before} · {after}" if (before and after) else (before or after)
                return v_u, b_u, (raw_d or "illegible"), pin
        raw_d = unquote(raw_d_enc).strip()
    else:
        raw_d = ""
    return v_u, b_u, (raw_d or "illegible"), pin


def _parse_gscore_uncertain_marker(txt: str) -> tuple[str, str, str]:
    """Extract URL-decoded `(voice, bar_str, detail)` matching `omr.scan_review_checks` 1:1 (B18a-ENC/B18a-DUP-MARKER)."""
    v_u, b_u, d_u, _pin = parse_gscore_uncertain_marker_ex(txt)
    return v_u, b_u, d_u


def _audit_omr_uncertain_markers(root: etree._Element) -> list[dict]:
    """Detect unresolved Stage 3.7 `GSCORE_UNCERTAIN:` OMR markers with 1-based physical `bar_position` (B18a)."""
    findings: list[dict] = []
    for p in root.findall("./part"):
        pid = (p.get("id") or "P1").strip()
        pname = _get_part_name(root, pid) or pid
        for idx, m in enumerate(p.findall("./measure"), start=1):
            mnum = (m.get("number") or str(idx)).strip()
            for od in m.findall(".//direction-type/other-direction"):
                txt = (od.text or "").strip()
                if txt.startswith("GSCORE_UNCERTAIN:"):
                    voice, _mbar, detail, pin = parse_gscore_uncertain_marker_ex(txt)
                    item = {
                        "part_id": pid,
                        "part_name": pname,
                        "measure": mnum,
                        "bar_position": idx,
                        "voice": voice,
                        "detail": detail,
                        "marker": txt,
                    }
                    if pin is not None:
                        item["pin"] = pin
                    findings.append(item)
    return findings


def _element_children(el: etree._Element) -> list[etree._Element]:
    return [c for c in el if isinstance(c.tag, str)]


def _cleanup_empty_direction(d: etree._Element) -> None:
    """Remove an empty `<direction>` while hoisting `<sound>`/`<listening>` with XSD-default `offset@sound='no'` (B16)."""
    if d.find("./direction-type") is not None or d.getparent() is None:
        return
    parent = d.getparent()
    d_idx = list(parent).index(d)
    dir_off = d.find("./offset")
    keep_off = (
        dir_off is not None
        and (dir_off.text or "").strip() != ""
        and (dir_off.get("sound") or "").strip().lower() == "yes"
    )
    hoisted: list[etree._Element] = []
    for snd in list(d.findall("./sound")):
        d.remove(snd)
        if keep_off and snd.find("./offset") is None:
            off_cp = etree.Element("offset")
            off_cp.text = (dir_off.text or "").strip()
            snd.append(off_cp)
        hoisted.append(snd)
    for lst in list(d.findall("./listening")):
        d.remove(lst)
        if keep_off and lst.find("./offset") is None:
            off_cp = etree.Element("offset")
            off_cp.text = (dir_off.text or "").strip()
            lst.append(off_cp)
        hoisted.append(lst)
    for s_i, item in enumerate(hoisted):
        parent.insert(d_idx + s_i, item)
    parent.remove(d)


def strip_omr_uncertain_markers(xml_bytes: bytes, *, target: dict | None = None) -> tuple[bytes, dict]:
    """Remove all (or one targeted, beta12) reviewed `GSCORE_UNCERTAIN:` `<direction>` markers cleanly while preserving `<sound>`, `<listening>`, and XSD-default `offset@sound='no'` (B16)."""
    root = parse_musicxml(xml_bytes)
    if target is None:
        removed = 0
        for d in list(root.findall(".//direction")):
            removed_here = False
            for dt in list(d.findall("./direction-type")):
                for od in list(dt.findall("./other-direction")):
                    if (od.text or "").strip().startswith("GSCORE_UNCERTAIN:"):
                        dt.remove(od)
                        removed += 1
                        removed_here = True
                if not _element_children(dt):
                    d.remove(dt)
            if removed_here:
                _cleanup_empty_direction(d)
        return serialize_musicxml(root), {"removed_uncertain_markers": removed, "remaining_uncertain_markers": 0}

    if not isinstance(target, dict) or not target:
        raise ValueError("target must be a non-empty JSON object when provided")

    raw_marker = ""
    if "marker" in target:
        if not isinstance(target["marker"], str) or not target["marker"].strip():
            raise ValueError("Target marker must be a non-empty 'GSCORE_UNCERTAIN:' string when provided")
        raw_marker = target["marker"].strip()
        if not raw_marker.startswith("GSCORE_UNCERTAIN:"):
            raise ValueError("Target marker must start with 'GSCORE_UNCERTAIN:'")

    has_voice = "voice" in target
    t_voice = ""
    if has_voice:
        v_raw = target["voice"]
        if v_raw is None or isinstance(v_raw, bool) or not isinstance(v_raw, (str, int)):
            raise ValueError(f"Invalid target voice: {v_raw!r}")
        t_voice = str(v_raw).strip()

    has_detail = "detail" in target
    t_detail = ""
    if has_detail:
        if not isinstance(target["detail"], str):
            raise ValueError("Target detail must be a string")
        t_detail = target["detail"].strip()

    has_pin_field = "pin" in target
    t_pin_id: tuple[int, float, float] | None = None
    if has_pin_field and target["pin"] is not None:
        t_pin = _norm_pin_dict(target["pin"])
        if t_pin is None:
            raise ValueError("Invalid target pin payload")
        t_pin_id = _pin_identity(t_pin)

    def _parse_bar(val: object, field_name: str) -> int:
        if isinstance(val, bool):
            raise ValueError(f"Invalid boolean target {field_name}")
        if isinstance(val, int):
            b = val
        elif isinstance(val, str) and val.strip().isdigit():
            b = int(val.strip())
        else:
            raise ValueError(f"Invalid target {field_name}: {val!r}")
        if b <= 0:
            raise ValueError(f"Target {field_name} must be >= 1, got {b}")
        return b

    # B12-R6-03: Key-presence strict parsing — explicit bar/bar_position=None or blank string MUST fail closed!
    t_bar_pos = _parse_bar(target["bar_position"], "bar_position") if "bar_position" in target else None
    t_bar_alt = _parse_bar(target["bar"], "bar") if "bar" in target else None
    if t_bar_pos is not None and t_bar_alt is not None and t_bar_pos != t_bar_alt:
        raise ValueError(f"Conflicting target bar_position ({t_bar_pos}) and bar ({t_bar_alt})")
    t_bar: int | None = t_bar_pos if t_bar_pos is not None else t_bar_alt

    if not raw_marker and not (t_bar is not None and ((has_detail and bool(t_detail)) or (has_pin_field and t_pin_id is not None))):
        raise ValueError("Target must specify 'marker' or ('bar_position' with non-empty 'detail' or 'pin')")

    parts = root.findall("./part")
    part_ids = [(p.get("id") or f"P{i + 1}").strip() for i, p in enumerate(parts)]
    part_names = [(_get_part_name(root, pid) or pid).strip() for pid in part_ids]

    # B12-R5-03: Strictly validate ALL explicit part identity fields (never silently downgrade None/False/[]/{}/0/blank!)
    pid_a = ""
    if "part_id" in target:
        if not isinstance(target["part_id"], str) or not target["part_id"].strip():
            raise ValueError(f"Invalid target part_id: {target['part_id']!r}")
        pid_a = target["part_id"].strip()
    pid_b = ""
    if "part" in target:
        if not isinstance(target["part"], str) or not target["part"].strip():
            raise ValueError(f"Invalid target part: {target['part']!r}")
        pid_b = target["part"].strip()
    if pid_a and pid_b and pid_a != pid_b:
        raise ValueError(f"Conflicting target part_id ({pid_a!r}) and part ({pid_b!r})")
    t_pid_raw = pid_a or pid_b

    t_pidx_raw: int | None = None
    if "part_index" in target:
        raw_pidx = target["part_index"]
        if isinstance(raw_pidx, bool) or not isinstance(raw_pidx, int) or raw_pidx < 0:
            raise ValueError(f"Invalid target part_index: {raw_pidx!r}")
        t_pidx_raw = raw_pidx

    t_pname = ""
    if "part_name" in target:
        if not isinstance(target["part_name"], str) or not target["part_name"].strip():
            raise ValueError(f"Invalid target part_name: {target['part_name']!r}")
        t_pname = target["part_name"].strip()

    spec_sets: list[set[str]] = []
    if t_pid_raw:
        spec_sets.append({t_pid_raw} if t_pid_raw in part_ids else set())
    if t_pidx_raw is not None:
        spec_sets.append({part_ids[t_pidx_raw]} if 0 <= t_pidx_raw < len(part_ids) else set())
    if t_pname:
        spec_sets.append({part_ids[i] for i, nm in enumerate(part_names) if nm.lower() == t_pname.lower()})

    allowed_pids: set[str] | None = None
    if spec_sets:
        allowed_pids = set.intersection(*spec_sets)
        if len(spec_sets) >= 2 and not allowed_pids:
            raise ValueError("Conflicting part identity fields in target (part_id / part_index / part_name disagree on current score)")

    # Collect all GSCORE_UNCERTAIN occurrences with their parent <direction>/<direction-type>
    cands: list[tuple[str, int, str, str, tuple[int, float, float] | None, str, etree._Element, etree._Element, etree._Element]] = []
    for p, pid in zip(parts, part_ids):
        for b_idx, m in enumerate(p.findall("./measure"), start=1):
            for d in m.findall(".//direction"):
                for dt in d.findall("./direction-type"):
                    for od in dt.findall("./other-direction"):
                        txt = (od.text or "").strip()
                        if not txt.startswith("GSCORE_UNCERTAIN:"):
                            continue
                        v_u, _mb, d_u, p_u = parse_gscore_uncertain_marker_ex(txt)
                        cands.append((pid, b_idx, v_u.strip(), d_u.strip(), _pin_identity(p_u), txt, d, dt, od))

    # Strict unified match: EVERY explicitly supplied identity field must match simultaneously (zero silent downgrade!).
    matched = []
    for c in cands:
        pid, b_idx, vu, du, pu, txt, _d, _dt, _od = c
        if allowed_pids is not None and pid not in allowed_pids:
            continue
        if t_bar is not None and b_idx != t_bar:
            continue
        if raw_marker and txt != raw_marker:
            continue
        if has_voice and vu != t_voice:
            continue
        if has_detail and du != t_detail:
            continue
        if has_pin_field and pu != t_pin_id:
            continue
        matched.append(c)

    if len(matched) > 1:
        raise ValueError(
            f"Ambiguous target matched {len(matched)} uncertain markers; specify unique marker or pin"
        )

    removed = 0
    if matched:
        _pid, _b, _vu, _du, _pu, _txt, d_el, dt_el, od_el = matched[0]
        dt_el.remove(od_el)
        if not _element_children(dt_el):
            d_el.remove(dt_el)
        _cleanup_empty_direction(d_el)
        removed = 1

    remaining = max(0, len(cands) - removed)
    return serialize_musicxml(root), {
        "removed_uncertain_markers": removed,
        "remaining_uncertain_markers": remaining,
        "targeted": True,
    }


def _norm_pin_dict(raw_pin: object) -> dict | None:
    if not isinstance(raw_pin, dict):
        return None
    pg = raw_pin.get("page")
    px = raw_pin.get("x")
    py = raw_pin.get("y")
    if isinstance(pg, bool) or not isinstance(pg, int) or pg < 0 or pg > 999999:
        return None
    if isinstance(px, bool) or isinstance(py, bool):
        return None
    try:
        fx = float(px)
        fy = float(py)
    except (TypeError, ValueError, OverflowError):
        return None
    if not (math.isfinite(fx) and math.isfinite(fy) and 0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0):
        return None
    return {"page": pg, "x": fx, "y": fy}


def _pin_identity(pin_obj: dict | None) -> tuple[int, float, float] | None:
    if pin_obj is None:
        return None
    return (int(pin_obj["page"]), float(pin_obj["x"]), float(pin_obj["y"]))


def _merge_extra_omr_uncertain(
    xml_findings: list[dict],
    extra_omr_uncertain: list[dict] | None,
    *,
    part_ids: list[str] | None = None,
) -> list[dict]:
    """Merge native/session OMR scan check records with XML `GSCORE_UNCERTAIN:` findings by
    order-invariant 2-pass exact-then-loose matching over actual score part IDs & Stage 3.9 pins (B18a/P01)."""
    if not extra_omr_uncertain:
        return xml_findings

    merged = list(xml_findings)
    xml_keys: list[tuple[str, str, str, str, tuple[int, float, float] | None]] = [
        (
            str(it.get("part_id") or ""),
            str(it.get("bar_position") or it.get("measure") or ""),
            str(it.get("voice") or "").strip(),
            str(it.get("detail") or "").strip().lower(),
            _pin_identity(_norm_pin_dict(it.get("pin"))),
        )
        for it in merged
    ]
    xml_used = [False] * len(xml_keys)

    parsed_extras: list[tuple[int, str, str, str, str, str, str, str, str, dict | None]] = []
    for idx, raw in enumerate(extra_omr_uncertain, start=1):
        if not isinstance(raw, dict):
            continue
        p_idx_val = raw.get("part_index")
        if raw.get("part_id") or raw.get("part"):
            pid = str(raw.get("part_id") or raw.get("part")).strip()
        elif isinstance(p_idx_val, int) and not isinstance(p_idx_val, bool) and p_idx_val >= 0:
            if part_ids and p_idx_val < len(part_ids):
                pid = part_ids[p_idx_val]
            else:
                pid = f"P{p_idx_val + 1}"
        else:
            pid = part_ids[0] if part_ids else "P1"
        pname = str(raw.get("part_name") or pid).strip()
        voice = str(raw.get("voice") or "").strip()
        kind = str(raw.get("kind") or "").strip()
        raw_marker = str(raw.get("marker") or "").strip()
        marker_bar = ""
        pin_obj = _norm_pin_dict(raw.get("pin"))
        if raw_marker.startswith("GSCORE_UNCERTAIN:"):
            mv, mb, md, mp = parse_gscore_uncertain_marker_ex(raw_marker)
            if not voice:
                voice = mv
            marker_bar = mb
            detail = md
            if pin_obj is None:
                pin_obj = mp
        else:
            detail = str(raw.get("detail") or raw.get("reason") or raw.get("label") or raw_marker or "").strip()
        bpos_val = raw.get("bar_position") if raw.get("bar_position") is not None else raw.get("bar")
        meas_val = raw.get("measure") if raw.get("measure") is not None else bpos_val
        bpos = str(bpos_val if bpos_val is not None else (meas_val if meas_val is not None else marker_bar)).strip()
        meas = str(meas_val if meas_val is not None else bpos).strip()
        marker = raw_marker or (f"{kind}:{voice}:{detail}".strip(":") or f"OMR_CHECK:{bpos or idx}")
        parsed_extras.append((idx, pid, pname, bpos, meas, voice, kind, detail, marker, pin_obj))

    matched_extra = [False] * len(parsed_extras)
    for ei, (_idx, pid, _pname, bpos, _meas, voice, _kind, detail, _marker, pin_obj) in enumerate(parsed_extras):
        ek = (pid, bpos, voice, detail.lower(), _pin_identity(pin_obj))
        for xi, xk in enumerate(xml_keys):
            if not xml_used[xi] and xk == ek:
                xml_used[xi] = True
                matched_extra[ei] = True
                break
    for ei, (_idx, pid, _pname, bpos, _meas, voice, _kind, detail, _marker, pin_obj) in enumerate(parsed_extras):
        if matched_extra[ei] or not detail:
            continue
        if voice and bpos:
            continue
        d_low = detail.lower()
        epin = _pin_identity(pin_obj)
        for xi, (xpid, xbpos, xv, xd, xpin) in enumerate(xml_keys):
            if xml_used[xi] or xpid != pid or xd != d_low or epin != xpin:
                continue
            if bpos and xbpos != bpos:
                continue
            if voice and xv != voice:
                continue
            xml_used[xi] = True
            matched_extra[ei] = True
            break

    for ei, (idx, pid, pname, bpos, meas, voice, kind, detail, marker, pin_obj) in enumerate(parsed_extras):
        if matched_extra[ei]:
            continue
        rec = {
            "part_id": pid,
            "part_name": pname,
            "measure": meas,
            "bar_position": int(bpos) if bpos.isdigit() else idx,
            "voice": voice,
            "kind": kind,
            "detail": detail,
            "marker": marker,
        }
        if pin_obj is not None:
            rec["pin"] = pin_obj
        merged.append(rec)
    return merged


def audit_preconcert_readiness(
    xml_bytes: bytes,
    *,
    roster_preset: str = "classical_12_10_8_8_6",
    order_preset: str = "philharmonic_full",
    paper_preset: str = "b4",
    long_rest_threshold: int = 12,
    extra_omr_uncertain: list[dict] | None = None,
    _root: etree._Element | None = None,
) -> dict:
    """Run 5-pillar Berlin-Philharmonic Pre-Concert Stage-Readiness Audit (0-100 score + Go/No-Go grade)."""
    ord_key = (order_preset or "philharmonic_full").strip().lower()
    if ord_key not in ("philharmonic_full", "chamber_strings_first"):
        raise ValueError(f"Unsupported order preset: {order_preset!r}")
    paper_key = (paper_preset or "b4").strip().lower()
    if paper_key not in CONCERT_PAPER_PRESETS:
        raise ValueError(f"Unsupported paper preset: {paper_preset!r}")
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise ValueError(f"Unsupported roster preset: {roster_preset!r}")
    min_rest = max(4, int(long_rest_threshold))

    root = _root if _root is not None else parse_musicxml(xml_bytes)
    parts = root.findall("./part")
    if not parts:
        raise ValueError("Score contains no <part> elements")
    # L01/L03: Enforce non-empty, unique <part-list><score-part> declarations matching every <part> body!
    if any(len(p.findall("./measure")) == 0 for p in parts):
        raise ValueError("Score contains an empty <part> with zero <measure> elements")
    part_list_el = root.find("./part-list")
    if part_list_el is None:
        raise ValueError("Score is missing required <part-list>")
    score_parts = part_list_el.findall("./score-part")
    declared_sp_ids = [(sp.get("id") or "").strip() for sp in score_parts if (sp.get("id") or "").strip()]
    actual_part_ids = [(p.get("id") or "").strip() for p in parts if (p.get("id") or "").strip()]
    if (
        not declared_sp_ids
        or len(declared_sp_ids) != len(score_parts)
        or len(actual_part_ids) != len(parts)
        or len(set(declared_sp_ids)) != len(declared_sp_ids)
        or len(set(actual_part_ids)) != len(actual_part_ids)
        or set(declared_sp_ids) != set(actual_part_ids)
    ):
        raise ValueError("Score <part-list> score-part IDs must be non-empty, unique, and match all <part> bodies")

    is_concert_score = root.find("./defaults/concert-score") is not None

    # 1. Score Order & Closed Family Brackets
    order_ok, brackets_ok, _expected_order = _audit_score_order_and_brackets(root, order_preset=ord_key)
    # 2. Structural Consistency (reusing single parsed XML root!)
    consistency = audit_score_consistency(xml_bytes, _root=root)
    p0_cnt = int(consistency.get("p0_count", 0))
    p1_cnt = int(consistency.get("p1_count", 0))
    p2_cnt = int(consistency.get("p2_count", 0))
    # 3. Instrumentation & Playable Ranges (reusing single parsed XML root!)
    inst = analyze_orchestral_instrumentation(xml_bytes, roster_preset=roster_key, _root=root)
    range_warns = int(inst.get("range_warnings_count", 0))
    # 4. Long-Rest Cue-Entry Safety
    uncued = _audit_long_rest_cues(root, threshold=min_rest)
    # 5. Concert Paper Layout & Page Turns
    layout = _audit_page_layout_and_turns(root, paper_preset=paper_key)
    # 6. Unresolved Stage 3.7 OMR Uncertain Markers (XML + native scan checks mapped to real XML part IDs — B18a)
    score_part_ids = [p.get("id") or f"P{i + 1}" for i, p in enumerate(parts)]
    omr_uncertain = _merge_extra_omr_uncertain(
        _audit_omr_uncertain_markers(root),
        extra_omr_uncertain,
        part_ids=score_part_ids,
    )

    # Weighted 0-100 scoring (A05: no double-deduction between page layout and turns!)
    deductions = 0
    deductions += min(50, p0_cnt * 25)
    deductions += min(24, p1_cnt * 8)
    deductions += min(8, p2_cnt * 2)
    if not order_ok:
        deductions += 8
    if not brackets_ok:
        deductions += 4
    deductions += min(20, range_warns * 8)
    deductions += min(15, len(uncued) * 5)
    deductions += min(25, len(omr_uncertain) * 10)
    if not layout["has_concert_page_layout"]:
        deductions += 5
    if layout["needs_turns"] and not layout["turns_ok"]:
        deductions += 3
    score = max(0, min(100, 100 - deductions))

    if p0_cnt > 0 or len(omr_uncertain) >= 3 or score < 60:
        grade = "BLOCKED"
        grade_zh = "禁止登台（需先修复结构性错误）"
        grade_en = "BLOCKED (Fix Critical Issues)"
    elif (
        score < 88
        or range_warns > 0
        or len(uncued) > 0
        or len(omr_uncertain) > 0
        or not order_ok
        or not brackets_ok
        or not layout["layout_ok"]
        or p1_cnt > 0
    ):
        grade = "WARNING"
        grade_zh = "待整理（建议一键整谱登台准备）"
        grade_en = "WARNING (Prep Recommended)"
    else:
        grade = "STAGE_READY"
        grade_zh = "登台就绪（符合交响演出印制标准）"
        grade_en = "STAGE READY (Concert Standard)"

    pillars = [
        {
            "key": "score_order",
            "label_zh": "总谱声部序与括号",
            "label_en": "Score Order & Brackets",
            "status": "PASS" if (order_ok and brackets_ok) else "WARN",
            "detail_zh": "符合国际交响声部序与声部组括号" if (order_ok and brackets_ok) else (
                f"{'声部顺序未标准化' if not order_ok else ''}{' / ' if (not order_ok and not brackets_ok) else ''}{'缺少完整声部组大括号' if not brackets_ok else ''}"
            ),
            "detail_en": "Barenreiter order & family brackets verified" if (order_ok and brackets_ok) else (
                f"{'Non-standard order' if not order_ok else ''}{' / ' if (not order_ok and not brackets_ok) else ''}{'Missing family brackets' if not brackets_ok else ''}"
            ),
        },
        {
            "key": "structural_consistency",
            "label_zh": "全团结构一致性",
            "label_en": "Structural Consistency",
            "status": "FAIL" if p0_cnt > 0 else ("WARN" if (p1_cnt > 0 or p2_cnt > 0) else "PASS"),
            "detail_zh": f"P0={p0_cnt} · P1={p1_cnt} · P2={p2_cnt}（拍号/排练号/反复/延长/速度）",
            "detail_en": f"P0={p0_cnt}, P1={p1_cnt}, P2={p2_cnt} (meters/rehearsals/repeats/fermatas)",
        },
        {
            "key": "instrumentation_ranges",
            "label_zh": "编制与乐器音域",
            "label_en": "Ranges & Instrumentation",
            "status": "PASS" if range_warns == 0 else "WARN",
            "detail_zh": f"全团音域合规（{inst['daniels_shorthand']}）" if range_warns == 0 else f"发现 {range_warns} 处乐器记谱音域越界预警",
            "detail_en": f"All written ranges playable ({inst['daniels_shorthand']})" if range_warns == 0 else f"{range_warns} out-of-range warning(s)",
        },
        {
            "key": "cue_entries",
            "label_zh": "长休止提示音安全",
            "label_en": "Long-Rest Cue Safety",
            "status": "PASS" if not uncued else "WARN",
            "detail_zh": "全部长休止后进入均已安全处理" if not uncued else f"发现 {len(uncued)} 处 >= {min_rest} 小节长休止缺进入提示音",
            "detail_en": "No uncued long-rest entrances" if not uncued else f"{len(uncued)} entrance(s) after >= {min_rest} rest bars lack cues",
        },
        {
            "key": "page_layout_turns",
            "label_zh": "音乐厅总谱版面" if layout["is_full_score"] else "音乐厅版面与翻页",
            "label_en": "Concert Full-Score Layout" if layout["is_full_score"] else "Concert Layout & Turns",
            "status": "PASS" if layout["layout_ok"] else "WARN",
            "detail_zh": (
                f"已符合 {paper_key.upper()} 音乐厅指挥总谱开本与页边距标准"
                if layout["is_full_score"]
                else f"已符合 {paper_key.upper()} 音乐厅大开本版面与翻页标准"
            )
            if layout["layout_ok"]
            else (
                f"尚未匹配 {paper_key.upper()} 音乐厅指挥总谱开本与页边距"
                if layout["is_full_score"]
                else f"尚未匹配 {paper_key.upper()} 大开本版面或缺少智能翻页锚点"
            ),
            "detail_en": (
                f"{paper_key.upper()} conductor full-score geometry verified"
                if layout["is_full_score"]
                else f"{paper_key.upper()} concert-hall geometry & page turns verified"
            )
            if layout["layout_ok"]
            else (
                f"Apply {paper_key.upper()} concert full-score paper layout"
                if layout["is_full_score"]
                else f"Apply {paper_key.upper()} concert paper layout & smart page turns"
            ),
        },
    ]
    if omr_uncertain:
        pillars.append(
            {
                "key": "omr_uncertain_review",
                "label_zh": "OMR 待复核存疑小节",
                "label_en": "OMR Uncertain Review",
                "status": "FAIL" if len(omr_uncertain) >= 3 else "WARN",
                "detail_zh": f"存在 {len(omr_uncertain)} 处未复核的 OMR 存疑标记（GSCORE_UNCERTAIN），请人工核对后清除",
                "detail_en": f"{len(omr_uncertain)} unresolved OMR uncertain marker(s) (GSCORE_UNCERTAIN) require review before publishing",
            }
        )

    action_plan: list[dict] = []
    if omr_uncertain:
        action_plan.append({"action": "review_omr_uncertain", "zh": f"核对并清除 {len(omr_uncertain)} 处 OMR 存疑标记后方可出版", "en": f"Review and clear {len(omr_uncertain)} OMR uncertain marker(s) before publishing"})
    if not order_ok or not brackets_ok:
        action_plan.append({"action": "standardize_order", "zh": "标准化交响总谱声部排序并补全声部组括号", "en": "Standardize orchestral score order & section brackets"})
    if p0_cnt > 0 or p1_cnt > 0:
        action_plan.append({"action": "sync_structural", "zh": "一键同步主声部排练号、拍号、反复、延长记号与速度", "en": "Sync master structural marks across all parts"})
    if uncued:
        action_plan.append({"action": "generate_cues", "zh": f"为 {len(uncued)} 处长休止进入自动插入八度适配提示音", "en": f"Insert octave-fitted cue notes before {len(uncued)} long-rest entrance(s)"})
    if not layout["layout_ok"]:
        if layout["is_full_score"]:
            action_plan.append(
                {
                    "action": "apply_concert_layout",
                    "zh": f"应用 {paper_key.upper()} 音乐厅指挥总谱开本与装订页边距（保留自然分系统，不插分谱 V.S.）",
                    "en": f"Apply {paper_key.upper()} conductor full-score layout & binding margins",
                }
            )
        else:
            action_plan.append(
                {
                    "action": "optimize_page_turns",
                    "zh": f"应用 {paper_key.upper()} 音乐厅排页、多小节休止合并与智能翻页 (V.S.)",
                    "en": f"Apply {paper_key.upper()} concert layout, multirests & smart page turns",
                }
            )
    if range_warns > 0:
        action_plan.append({"action": "review_ranges", "zh": f"复核 {range_warns} 处音域越界声部（必要时八度调整或换谱号）", "en": f"Review {range_warns} out-of-range instrument warning(s)"})

    strippable_omr_uncertain_count = sum(
        1
        for it in omr_uncertain
        if str(it.get("kind") or "").strip().lower() in ("", "uncertain")
        or str(it.get("marker") or "").strip().startswith("GSCORE_UNCERTAIN:")
    )
    non_uncertain_omr_checks_count = len(omr_uncertain) - strippable_omr_uncertain_count

    return {
        "title": inst["title"],
        "composer": inst["composer"],
        "parts_count": inst["parts_count"],
        "measures_count": inst["measures_count"],
        "is_concert_score": is_concert_score,
        "score": score,
        "grade": grade,
        "grade_zh": grade_zh,
        "grade_en": grade_en,
        "daniels_shorthand": inst["daniels_shorthand"],
        "estimated_duration_label": inst["estimated_duration_label"],
        "initial_bpm": inst["initial_bpm"],
        "roster_preset": roster_key,
        "order_preset": ord_key,
        "paper_preset": paper_key,
        "order_ok": order_ok,
        "brackets_ok": brackets_ok,
        "layout_audit": layout,
        "pillars": pillars,
        "action_plan": action_plan,
        "uncued_entrances_count": len(uncued),
        "uncued_entrances": uncued,
        "structural_counts": {"P0": p0_cnt, "P1": p1_cnt, "P2": p2_cnt},
        "range_warnings_count": range_warns,
        "range_warnings": inst["range_warnings"],
        "unresolved_omr_uncertain_count": len(omr_uncertain),
        "strippable_omr_uncertain_count": strippable_omr_uncertain_count,
        "non_uncertain_omr_checks_count": non_uncertain_omr_checks_count,
        "unresolved_omr_uncertain": omr_uncertain,
        "summary_zh": (
            f"登台就绪评分：{score}/100（{grade_zh}）· 编制 {inst['daniels_shorthand']} · "
            f"结构 P0={p0_cnt}/P1={p1_cnt} · 音域预警 {range_warns} · 缺提示音 {len(uncued)}"
            + (f" · OMR 存疑 {len(omr_uncertain)}" if omr_uncertain else "")
        ),
        "summary_en": (
            f"Stage Readiness: {score}/100 ({grade}) · {inst['daniels_shorthand']} · "
            f"Struct P0={p0_cnt}/P1={p1_cnt} · Range warns {range_warns} · Uncued {len(uncued)}"
            + (f" · OMR uncertain {len(omr_uncertain)}" if omr_uncertain else "")
        ),
    }


def auto_prepare_orchestral_score(
    xml_bytes: bytes,
    *,
    order_preset: str = "philharmonic_full",
    paper_preset: str = "b4",
    roster_preset: str = "classical_12_10_8_8_6",
    add_cues: bool = True,
    min_rest_bars: int = 12,
    sync_structural: bool = True,
    optimize_turns: bool = True,
    extra_omr_uncertain: list[dict] | None = None,
) -> tuple[bytes, dict]:
    """One-click Berlin-Philharmonic stage preparation: Order -> Sync -> Cue Notes -> Concert Layout/Turns."""
    ord_key = (order_preset or "philharmonic_full").strip().lower()
    if ord_key not in ("philharmonic_full", "chamber_strings_first"):
        raise ValueError(f"Unsupported order preset: {order_preset!r}")
    paper_key = (paper_preset or "b4").strip().lower()
    if paper_key not in CONCERT_PAPER_PRESETS:
        raise ValueError(f"Unsupported paper preset: {paper_preset!r}")
    roster_key = (roster_preset or "classical_12_10_8_8_6").strip().lower()
    if roster_key not in DESK_ROSTER_PRESETS:
        raise ValueError(f"Unsupported roster preset: {roster_preset!r}")
    min_rest = max(4, int(min_rest_bars))

    work_root = parse_musicxml(xml_bytes)
    # B18a-ORDER: Bind every extra_omr_uncertain `part_index` to its stable XML `part_id` BEFORE Step 1 reorders parts!
    bound_extra_uncertain: list[dict] | None = None
    if extra_omr_uncertain:
        orig_part_ids = [p.get("id") or f"P{i + 1}" for i, p in enumerate(work_root.findall("./part"))]
        bound_extra_uncertain = []
        for raw_u in extra_omr_uncertain:
            if isinstance(raw_u, dict):
                cp_u = dict(raw_u)
                if not (cp_u.get("part_id") or cp_u.get("part")):
                    pi_v = cp_u.get("part_index")
                    if isinstance(pi_v, int) and not isinstance(pi_v, bool) and 0 <= pi_v < len(orig_part_ids):
                        cp_u["part_id"] = orig_part_ids[pi_v]
                bound_extra_uncertain.append(cp_u)
            else:
                bound_extra_uncertain.append(raw_u)
    before = audit_preconcert_readiness(
        xml_bytes,
        roster_preset=roster_key,
        order_preset=ord_key,
        paper_preset=paper_key,
        long_rest_threshold=min_rest,
        extra_omr_uncertain=bound_extra_uncertain,
        _root=work_root,
    )

    steps_applied: list[str] = []
    parts_count = int(before["parts_count"])

    # Step 0 (GM2_07): Sanitize MusicXML 4.0 XSD quirks BEFORE cue & multirest passes so empty
    # <figured-bass/> etc. never fracture rest runs on the first auto-prepare pass!
    xsd_quirks = _sanitize_musicxml40_xsd_quirks(work_root)
    if any(xsd_quirks.values()):
        steps_applied.append("sanitize_musicxml40_xsd")

    # Step 1 (A07): Only reorder/rebuild brackets when order_ok or brackets_ok is False (preserves custom braces!)
    if parts_count >= 2 and (not before["order_ok"] or not before["brackets_ok"]):
        ord_meta = _standardize_orchestral_score_order_tree(
            work_root, preset=ord_key, add_section_brackets=True
        )
        if ord_meta.get("reordered") or ord_meta.get("brackets_created"):
            steps_applied.append("standardize_order")

    # Step 2: Bidirectional master structural mark sync (rehearsals, meters, repeats, fermatas, tempos)
    if sync_structural and parts_count >= 2:
        sync_meta = _sync_structural_marks_tree(work_root)
        if int(sync_meta.get("fixes_applied", 0)) > 0:
            steps_applied.append("sync_structural")

    # Step 3: Inject octave-fitted cue notes before long rests
    if add_cues and parts_count >= 2 and before["uncued_entrances_count"] > 0:
        cue_meta = _generate_cue_notes_tree(
            work_root,
            min_rest_bars=min_rest,
            cue_bars=2,
            fit_octave=True,
            rebuild_multimeasure_rests=False,
        )
        if int(cue_meta.get("cues_inserted_count", 0)) > 0:
            steps_applied.append("generate_cues")

    # Step 4 (v1.0.0-beta10): Multi-part conductor full scores apply clean concert paper layout WITHOUT
    # stamping single-player V.S. warnings or 5-bar page breaks; single-part books optimize page turns!
    if optimize_turns:
        if parts_count >= 2:
            _apply_concert_page_layout_tree(
                work_root,
                preset=paper_key,
                consolidate_multirests=True,
            )
            steps_applied.append(f"apply_concert_layout:{paper_key}")
        else:
            _optimize_page_turns_tree(
                work_root,
                preset=paper_key,
                insert_vs_warnings=True,
                consolidate_multirests=True,
            )
            steps_applied.append(f"optimize_page_turns:{paper_key}")

    # Step 5: Guarantee strict MusicXML 4.0 XSD output & serialize ONCE (reusing work_root for `after`!)
    post_quirks = _sanitize_musicxml40_xsd_quirks(work_root)
    if any(post_quirks.values()) and "sanitize_musicxml40_xsd" not in steps_applied:
        steps_applied.append("sanitize_musicxml40_xsd")

    cur = serialize_musicxml(work_root, sanitize_xsd=False)

    after = audit_preconcert_readiness(
        cur,
        roster_preset=roster_key,
        order_preset=ord_key,
        paper_preset=paper_key,
        long_rest_threshold=min_rest,
        extra_omr_uncertain=bound_extra_uncertain,
        _root=work_root,
    )

    meta = {
        "before_score": before["score"],
        "after_score": after["score"],
        "delta_score": after["score"] - before["score"],
        "before_grade": before["grade"],
        "after_grade": after["grade"],
        "steps_applied": steps_applied,
        "readiness_after": after,
        "summary_zh": (
            f"一键整谱登台准备完成：就绪评分 {before['score']} -> {after['score']}/100"
            f"（{after['grade_zh']} · 已执行 {len(steps_applied)} 项工序）"
        ),
        "summary_en": (
            f"Stage Auto-Prepare complete: Readiness {before['score']} -> {after['score']}/100 "
            f"({after['grade']} · {len(steps_applied)} step(s) applied)"
        ),
    }
    return cur, meta


def build_preconcert_readiness_pdf(
    xml_bytes: bytes,
    *,
    roster_preset: str = "classical_12_10_8_8_6",
    order_preset: str = "philharmonic_full",
    paper_preset: str = "b4",
    long_rest_threshold: int = 12,
    extra_omr_uncertain: list[dict] | None = None,
) -> tuple[bytes, dict]:
    """Render a CJK-capable Urtext A4 Pre-Concert Stage-Readiness Certificate PDF."""
    rep = audit_preconcert_readiness(
        xml_bytes,
        roster_preset=roster_preset,
        order_preset=order_preset,
        paper_preset=paper_preset,
        long_rest_threshold=long_rest_threshold,
        extra_omr_uncertain=extra_omr_uncertain,
    )
    doc = fitz.open()
    try:
        w, h = 595.0, 842.0
        page = _new_report_page(doc, w, h)

        # Header eyebrow (ASCII safe for helv)
        page.insert_textbox(
            fitz.Rect(48, 44, w - 48, 62),
            "GRACEFUL MELODY | PRE-CONCERT STAGE-READINESS CERTIFICATE",
            fontsize=9.0,
            fontname="helv",
            color=(0.54, 0.14, 0.18),
        )

        # Title + Subtitle (A07: select title font strictly from title text, not composer!)
        t_font = _pdf_font(rep["title"])
        _insert_fitted_textbox(
            page,
            fitz.Rect(48, 64, w - 48, 106),
            _xml_safe_text(rep["title"]),
            fontname=t_font,
            start_size=20.0,
            min_size=11.0,
            color=(0.12, 0.11, 0.10),
        )
        pitch_lbl = "Concert Pitch (C Score)" if rep["is_concert_score"] else "Transposed Score"
        sub = (
            f"{rep['composer']}  |  {rep['parts_count']} parts / {rep['measures_count']} bars  |  "
            f"{rep['estimated_duration_label']} (@ {rep['initial_bpm']:.0f} BPM)  |  {pitch_lbl}"
        )
        _insert_fitted_textbox(
            page,
            fitz.Rect(48, 108, w - 48, 140),
            _xml_safe_text(sub.strip(" |")),
            fontname=_pdf_font(sub),
            start_size=9.5,
            min_size=7.5,
            color=(0.30, 0.28, 0.26),
        )

        # Grade & Score Banner
        if rep["grade"] == "STAGE_READY":
            b_fill, b_border, b_ink = (0.91, 0.97, 0.93), (0.14, 0.48, 0.27), (0.10, 0.36, 0.20)
        elif rep["grade"] == "WARNING":
            b_fill, b_border, b_ink = (0.99, 0.95, 0.87), (0.72, 0.45, 0.08), (0.55, 0.32, 0.05)
        else:
            b_fill, b_border, b_ink = (0.98, 0.90, 0.91), (0.72, 0.12, 0.14), (0.60, 0.10, 0.12)

        daniels_ascii = rep["daniels_shorthand"].replace("—", "--")
        banner_txt = f"STATUS: {rep['grade']}  ({rep['score']} / 100)  |  Daniels: {daniels_ascii}"
        banner_fs = 11.0
        b_w = (w - 58.0) - 58.0
        est_lines = max(1, int(fitz.get_text_length(banner_txt, fontname="helv", fontsize=banner_fs) // max(1.0, b_w)) + 1)
        banner_h = max(40.0, 14.0 + est_lines * (banner_fs * 1.45))
        banner_top = 144.0
        banner_bot = banner_top + banner_h
        page.draw_rect(fitz.Rect(48, banner_top, w - 48, banner_bot), fill=b_fill, color=b_border, width=1.0)
        _insert_fitted_textbox(
            page,
            fitz.Rect(58, banner_top + 8, w - 58, banner_bot - 4),
            banner_txt,
            fontname="helv",
            start_size=banner_fs,
            min_size=7.5,
            color=b_ink,
        )

        # 5-Pillar Scorecard Table
        y = banner_bot + 22.0
        page.insert_text((48, y), "FIVE-PILLAR STAGE READINESS SCORECARD", fontsize=10.0, fontname="helv", color=(0.54, 0.14, 0.18))
        y += 14.0
        page.draw_line(fitz.Point(48, y - 4), fitz.Point(w - 48, y - 4), color=(0.76, 0.72, 0.66), width=0.6)
        y += 4.0

        for pil in rep["pillars"]:
            if y > h - 80:
                page = _new_report_page(doc, w, h)
                y = 58.0
            st = pil["status"]
            scol = (0.10, 0.42, 0.22) if st == "PASS" else ((0.72, 0.12, 0.14) if st == "FAIL" else (0.64, 0.38, 0.06))
            p_lbl = _fit_text_to_width(pil["label_en"], fontname="helv", fontsize=9.2, max_width=148.0)
            det = _xml_safe_text(pil["detail_en"].replace("—", "--"))
            det_font = _pdf_font(det)
            det_avail = (w - 48.0) - 252.0
            n_lines = max(1, int(fitz.get_text_length(det, fontname=det_font, fontsize=8.8) // max(1.0, det_avail)) + 1)
            row_h = max(18.0, n_lines * 12.5 + 4.0)
            page.insert_text((48, y + 10), p_lbl, fontsize=9.2, fontname="helv", color=(0.14, 0.13, 0.12))
            page.insert_text((204, y + 10), f"[{st}]", fontsize=9.0, fontname="helv", color=scol)
            _insert_fitted_textbox(
                page,
                fitz.Rect(252, y, w - 48, y + row_h),
                det,
                fontname=det_font,
                start_size=8.8,
                min_size=7.2,
                color=(0.24, 0.22, 0.20),
            )
            y += row_h + 2.0

        # Prioritized Action Plan
        if rep["action_plan"]:
            y += 10.0
            if y > h - 90:
                page = _new_report_page(doc, w, h)
                y = 58.0
            page.insert_text((48, y), "PRIORITIZED LIBRARIAN ACTION PLAN", fontsize=10.0, fontname="helv", color=(0.54, 0.14, 0.18))
            y += 12.0
            for idx, act in enumerate(rep["action_plan"], start=1):
                atxt = _xml_safe_text(f"{idx}. {act['en']}")
                afont = _pdf_font(atxt)
                n_lines = max(1, int(fitz.get_text_length(atxt, fontname=afont, fontsize=9.0) // max(1.0, (w - 48.0) - 52.0)) + 1)
                box_h = max(16.0, n_lines * 13.0 + 3.0)
                if y + box_h > h - 46:
                    page = _new_report_page(doc, w, h)
                    y = 54.0
                _insert_fitted_textbox(
                    page,
                    fitz.Rect(52, y, w - 48, y + box_h),
                    atxt,
                    fontname=afont,
                    start_size=9.0,
                    min_size=7.5,
                    color=(0.16, 0.15, 0.14),
                )
                y += box_h + 2.0

        # Detailed Warnings (Range Warnings + Uncued Long-Rest Entrances)
        detail_lines: list[str] = []
        for rw in rep["range_warnings"]:
            wr_s = rw["written_range"].replace("–", "-").replace("—", "-")
            sr_s = rw["standard_range"].replace("–", "-").replace("—", "-")
            detail_lines.append(f"[RANGE] {rw['part_name']} ({rw['part_id']}): written {wr_s} vs standard {sr_s}")
        for uc in rep["uncued_entrances"]:
            detail_lines.append(
                f"[CUE] {uc['part_name']} ({uc['part_id']}): {uc['rest_bars']} rest bars (m.{uc['rest_start_bar']}) before m.{uc['entrance_bar']} entrance"
            )

        if detail_lines:
            y += 10.0
            if y > h - 90:
                page = _new_report_page(doc, w, h)
                y = 58.0
            page.insert_text((48, y), "DETAILED AUDIT FINDINGS", fontsize=10.0, fontname="helv", color=(0.72, 0.12, 0.14))
            y += 12.0
            for dline in detail_lines:
                dtxt = _xml_safe_text(dline)
                dfont = _pdf_font(dtxt)
                n_lines = max(1, int(fitz.get_text_length(dtxt, fontname=dfont, fontsize=8.8) // max(1.0, (w - 48.0) - 52.0)) + 1)
                box_h = max(15.0, n_lines * 12.8 + 3.0)
                if y + box_h > h - 46:
                    page = _new_report_page(doc, w, h)
                    y = 54.0
                _insert_fitted_textbox(
                    page,
                    fitz.Rect(52, y, w - 48, y + box_h),
                    dtxt,
                    fontname=dfont,
                    start_size=8.8,
                    min_size=7.2,
                    color=(0.54, 0.14, 0.18),
                )
                y += box_h + 2.0

        pdf_bytes = doc.tobytes()
    finally:
        doc.close()
    return pdf_bytes, rep
