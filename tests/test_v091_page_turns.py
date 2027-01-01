"""Unit & API tests for v0.9.1 Smart Page-Turn Optimizer (odd-page rest alignment, multi-rest protection, V.S., idempotency)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from lxml import etree

from symscore.ops import parse_musicxml, serialize_musicxml
from symscore.orchestra_v090 import optimize_page_turns
from symscore.web.app import app


def _make_part_score(bar_specs: list[str], *, n_parts: int = 1) -> bytes:
    """Create a synthetic score from bar kinds: 'active', 'rest', 'trail2', 'trail1'."""
    root = etree.Element("score-partwise", version="4.0")
    pl = etree.SubElement(root, "part-list")
    for p_idx in range(1, n_parts + 1):
        sp = etree.SubElement(pl, "score-part", id=f"P{p_idx}")
        etree.SubElement(sp, "part-name").text = f"Violin {p_idx}"

    for p_idx in range(1, n_parts + 1):
        part = etree.SubElement(root, "part", id=f"P{p_idx}")
        for m_no, kind in enumerate(bar_specs, start=1):
            m = etree.SubElement(part, "measure", number=str(m_no))
            if m_no == 1:
                a = etree.SubElement(m, "attributes")
                etree.SubElement(a, "divisions").text = "1"
                tm = etree.SubElement(a, "time")
                etree.SubElement(tm, "beats").text = "4"
                etree.SubElement(tm, "beat-type").text = "4"
                cl = etree.SubElement(a, "clef")
                etree.SubElement(cl, "sign").text = "G"
                etree.SubElement(cl, "line").text = "2"
            if kind == "rest":
                n = etree.SubElement(m, "note")
                etree.SubElement(n, "rest", measure="yes")
                etree.SubElement(n, "duration").text = "4"
                etree.SubElement(n, "voice").text = "1"
            elif kind == "trail2":
                for step in ("C", "D"):
                    n = etree.SubElement(m, "note")
                    p = etree.SubElement(n, "pitch")
                    etree.SubElement(p, "step").text = step
                    etree.SubElement(p, "octave").text = "5"
                    etree.SubElement(n, "duration").text = "1"
                    etree.SubElement(n, "voice").text = "1"
                    etree.SubElement(n, "type").text = "quarter"
                r = etree.SubElement(m, "note")
                etree.SubElement(r, "rest")
                etree.SubElement(r, "duration").text = "2"
                etree.SubElement(r, "voice").text = "1"
                etree.SubElement(r, "type").text = "half"
            elif kind == "trail1":
                for step in ("C", "D", "E"):
                    n = etree.SubElement(m, "note")
                    p = etree.SubElement(n, "pitch")
                    etree.SubElement(p, "step").text = step
                    etree.SubElement(p, "octave").text = "5"
                    etree.SubElement(n, "duration").text = "1"
                    etree.SubElement(n, "voice").text = "1"
                    etree.SubElement(n, "type").text = "quarter"
                r = etree.SubElement(m, "note")
                etree.SubElement(r, "rest")
                etree.SubElement(r, "duration").text = "1"
                etree.SubElement(r, "voice").text = "1"
                etree.SubElement(r, "type").text = "quarter"
            else:
                for step in ("C", "D", "E", "F"):
                    n = etree.SubElement(m, "note")
                    p = etree.SubElement(n, "pitch")
                    etree.SubElement(p, "step").text = step
                    etree.SubElement(p, "octave").text = "5"
                    etree.SubElement(n, "duration").text = "1"
                    etree.SubElement(n, "voice").text = "1"
                    etree.SubElement(n, "type").text = "quarter"
    return serialize_musicxml(root)


def test_smart_page_turns_aligns_odd_page_to_multirest_without_splitting() -> None:
    # 12 bars/page target; bars 1-9 active, bars 10-13 are a 4-bar multi-rest, bars 14-30 active
    specs = ["active"] * 9 + ["rest"] * 4 + ["active"] * 17
    raw = _make_part_score(specs)
    out, meta = optimize_page_turns(raw, preset="b4", target_bars_per_page=12, turn_window_bars=4)

    assert meta["odd_turns_total"] >= 1
    assert meta["rest_aligned_turns"] >= 1
    first_turn = meta["turn_events"][0]
    # Must snap to bar 13 (END of the 4-bar multirest 10..13), never splitting bars 10-12!
    assert first_turn["page"] == 1
    assert first_turn["after_bar_position"] == 13
    assert first_turn["reason"] == "multirest_4"
    assert first_turn["vs_added"] is False

    root = parse_musicxml(out)
    ms = root.findall("./part/measure")
    # Page break MUST be on measure 14 (index 13)
    assert ms[13].find("./print") is not None and ms[13].find("./print").get("new-page") == "yes"
    # Measures 11..13 (indices 10..12 inside multirest) MUST NOT have new-page
    for idx in (10, 11, 12):
        p_el = ms[idx].find("./print")
        assert p_el is None or p_el.get("new-page") != "yes"


def test_smart_page_turns_adds_vs_only_on_odd_active_pages_and_is_idempotent() -> None:
    # 36 all-active bars with 10 bars/page -> Page 1 (odd: V.S.), Page 2 (even: NO V.S.), Page 3 (odd: V.S.), Page 4 (final)
    raw = _make_part_score(["active"] * 36)
    out1, meta1 = optimize_page_turns(raw, preset="a4", target_bars_per_page=10, turn_window_bars=3, insert_vs_warnings=True)
    assert meta1["odd_turns_total"] == 2
    assert meta1["vs_warnings_added"] == 2
    assert meta1["rest_aligned_turns"] == 0

    root1 = parse_musicxml(out1)
    vs_texts = [w.text for w in root1.findall(".//direction/direction-type/words") if w.text == "V.S."]
    assert len(vs_texts) == 2

    # Running twice must be strictly idempotent (zero duplicate V.S. or stray page breaks)
    out2, meta2 = optimize_page_turns(out1, preset="a4", target_bars_per_page=10, turn_window_bars=3, insert_vs_warnings=True)
    assert meta2["turn_events"] == meta1["turn_events"]
    root2 = parse_musicxml(out2)
    vs_texts2 = [w.text for w in root2.findall(".//direction/direction-type/words") if w.text == "V.S."]
    assert len(vs_texts2) == 2


def test_smart_page_turns_prefers_trailing_rest_over_active_and_syncs_multiparts() -> None:
    # Bar 9 has trailing half-rest (2 beats), bar 10-12 active; target=10 -> must pick bar 9!
    specs = ["active"] * 8 + ["trail2"] + ["active"] * 15
    raw = _make_part_score(specs, n_parts=3)
    out, meta = optimize_page_turns(raw, preset="concert_9x12", target_bars_per_page=10, turn_window_bars=3)
    assert meta["turn_events"][0]["after_bar_position"] == 9
    assert meta["turn_events"][0]["reason"] == "trailing_rest_2b"
    assert meta["vs_warnings_added"] == 0

    root = parse_musicxml(out)
    for part in root.findall("./part"):
        ms = part.findall("./measure")
        assert ms[9].find("./print") is not None and ms[9].find("./print").get("new-page") == "yes"


def test_v091_optimize_page_turns_api_and_batch() -> None:
    client = TestClient(app)
    raw = _make_part_score(["active"] * 10 + ["rest"] * 2 + ["active"] * 16)

    r1 = client.post(
        "/api/score/optimize-page-turns",
        files={"file": ("violin1.musicxml", raw, "application/xml")},
        data={"preset": "b4", "target_bars_per_page": "12", "turn_window_bars": "4", "insert_vs_warnings": "true"},
    )
    assert r1.status_code == 200, r1.text
    j1 = r1.json()
    assert j1["meta"]["rest_aligned_turns"] >= 1
    assert j1["download_url"].startswith("/api/jobs/")

    r2 = client.post(
        "/api/score/batch-process",
        files=[("files", ("vln1.musicxml", raw, "application/xml"))],
        data={"task": "optimize_page_turns", "preset": "b4"},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["succeeded"] == 1 and r2.json()["zip_url"]


def test_v091_blind_audit_regression_guards_f1_to_f5() -> None:
    # F1: Multi-voice / Piano LH active while RH rests -> trailing rest MUST be 0 (not 2.0!) and V.S. MUST be added!
    root = etree.Element("score-partwise", version="4.0")
    pl = etree.SubElement(root, "part-list")
    sp = etree.SubElement(pl, "score-part", id="P1")
    etree.SubElement(sp, "part-name").text = "Piano"
    part = etree.SubElement(root, "part", id="P1")
    for m_no in range(1, 15):
        m = etree.SubElement(part, "measure", number=str(m_no))
        if m_no == 1:
            a = etree.SubElement(m, "attributes")
            etree.SubElement(a, "divisions").text = "1"
            etree.SubElement(a, "staves").text = "2"
        # RH voice 1: half note + half rest (looks like trailing 2-beat rest if voice 5 ignored!)
        n1 = etree.SubElement(m, "note")
        p1 = etree.SubElement(n1, "pitch")
        etree.SubElement(p1, "step").text = "C"
        etree.SubElement(p1, "octave").text = "5"
        etree.SubElement(n1, "duration").text = "2"
        etree.SubElement(n1, "voice").text = "1"
        etree.SubElement(n1, "staff").text = "1"
        r1 = etree.SubElement(m, "note")
        etree.SubElement(r1, "rest")
        etree.SubElement(r1, "duration").text = "2"
        etree.SubElement(r1, "voice").text = "1"
        etree.SubElement(r1, "staff").text = "1"
        bk = etree.SubElement(m, "backup")
        etree.SubElement(bk, "duration").text = "4"
        # LH voice 5: active 4 quarters throughout!
        for st in ("C", "G", "C", "G"):
            n2 = etree.SubElement(m, "note")
            p2 = etree.SubElement(n2, "pitch")
            etree.SubElement(p2, "step").text = st
            etree.SubElement(p2, "octave").text = "3"
            etree.SubElement(n2, "duration").text = "1"
            etree.SubElement(n2, "voice").text = "5"
            etree.SubElement(n2, "staff").text = "2"
    _, meta_f1 = optimize_page_turns(serialize_musicxml(root), preset="b4", target_bars_per_page=6, turn_window_bars=2)
    assert meta_f1["rest_aligned_turns"] == 0
    assert meta_f1["vs_warnings_added"] >= 1

    # F2: implicit pickup rest & opening-bar fermata rest MUST NOT be folded into <multiple-rest>
    f2_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <score-partwise version="4.0">
      <part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
      <part id="P1">
        <measure number="0" implicit="yes"><attributes><divisions>1</divisions></attributes><note><rest/><duration>1</duration></note></measure>
        <measure number="1"><note><rest measure="yes"/><duration>4</duration><notations><fermata/></notations></note></measure>
        <measure number="2"><note><rest measure="yes"/><duration>4</duration></note></measure>
        <measure number="3"><note><rest measure="yes"/><duration>4</duration></note></measure>
      </part>
    </score-partwise>"""
    f2_out, _ = optimize_page_turns(f2_xml, preset="b4", consolidate_multirests=True)
    f2_ms = parse_musicxml(f2_out).findall("./part/measure")
    assert f2_ms[0].find(".//multiple-rest") is None
    assert f2_ms[1].find(".//multiple-rest") is None
    assert f2_ms[2].findtext(".//multiple-rest") == "2"

    # F3 & F4 & F5: Multi-part with Part 2 multi-rest (bars 6..9) + stale blank-page/page-number + capped window
    f3_root = etree.Element("score-partwise", version="4.0")
    pl3 = etree.SubElement(f3_root, "part-list")
    for pid in ("P1", "P2"):
        etree.SubElement(etree.SubElement(pl3, "score-part", id=pid), "part-name").text = pid
    for pid in ("P1", "P2"):
        pt = etree.SubElement(f3_root, "part", id=pid)
        for m_no in range(1, 16):
            m = etree.SubElement(pt, "measure", number=str(m_no))
            if m_no == 4:
                etree.SubElement(m, "print", **{"new-page": "yes", "blank-page": "1", "page-number": "99"})
            if m_no == 1:
                a = etree.SubElement(m, "attributes")
                etree.SubElement(a, "divisions").text = "1"
            if pid == "P2" and 6 <= m_no <= 9:
                if m_no == 6:
                    a = etree.SubElement(m, "attributes")
                    etree.SubElement(etree.SubElement(a, "measure-style"), "multiple-rest").text = "4"
                n = etree.SubElement(m, "note")
                etree.SubElement(n, "rest", measure="yes")
                etree.SubElement(n, "duration").text = "4"
            else:
                n = etree.SubElement(m, "note")
                p = etree.SubElement(n, "pitch")
                etree.SubElement(p, "step").text = "C"
                etree.SubElement(p, "octave").text = "5"
                etree.SubElement(n, "duration").text = "4"
    f3_out, f3_meta = optimize_page_turns(
        serialize_musicxml(f3_root), preset="b4", target_bars_per_page=7, turn_window_bars=12, consolidate_multirests=False
    )
    f3_parsed = parse_musicxml(f3_out)
    # F4: stale blank-page / page-number cleared on bar 4
    for pr in f3_parsed.findall(".//print"):
        assert "blank-page" not in pr.attrib and "page-number" not in pr.attrib
    # F3: Part 2's multi-rest (bars 6..9 -> indices 5..8) MUST NOT be split inside (breaks at indices 6,7,8 forbidden)
    for part_el in f3_parsed.findall("./part"):
        ms3 = part_el.findall("./measure")
        for idx_in in (6, 7, 8):
            pr = ms3[idx_in].find("./print")
            assert pr is None or pr.get("new-page") != "yes"
    # F3b: Since Part 1 is active on bar 9 (end of Part 2's multi-rest), V.S. MUST be emitted (not suppressed by -1!)
    assert f3_meta["vs_warnings_added"] >= 1
    # F5: Window capped at int(7*0.4)=2 -> odd turn stays close to bar 9 (snapped out of 6..9), never jumps to bar 14
    assert f3_meta["turn_events"][0]["after_bar_position"] <= 11
