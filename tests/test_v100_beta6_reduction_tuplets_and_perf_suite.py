"""v1.0.0-beta6 Regression, Property & Real-Engraving Suite:
1. Beat-aligned explicit 3:2 tuplet engine in `build_conductor_piano_reduction` (fixes MuseScore 4.7.8
   `InFileFailedLoad (1320)` on Bruckner Symphony No. 5 Adagio half-note triplets & Brahms German Requiem
   beat-straddling triplets).
2. Hypothesis property test over arbitrary DIV=24 interval partitions proving balanced `<tuplet start/stop>`,
   strict `<tied>` before `<tuplet>` XSD order, zero `<tuplet>` on `<chord/>`, and exact beat-sum conservation.
3. Single-pass `_extract_structural_snapshot` parity (fermatas on notes/barlines, rehearsals, words, metronome,
   measure/direction `<sound>`, additive meters, `<senza-misura/>`, repeats/endings/bar-styles).
4. Shared `_root` audit invariance & `audit_orchestral_playability` MusicXML 4.0 DOCTYPE + XSD quirk hygiene.
5. Real native `GracefulMelody.exe` PDF engraving verification on triplet reductions (synthetic + Bruckner 5 / Brahms).
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from lxml import etree

from symscore.orchestra_v092 import audit_score_consistency
from symscore.orchestra_v093 import (
    _emit_hand_slices,
    analyze_orchestral_instrumentation,
    build_conductor_piano_reduction,
)
from symscore.orchestra_v094 import audit_preconcert_readiness, auto_prepare_orchestral_score
from symscore.orchestra_v097 import audit_orchestral_playability
from symscore.validator import parse_musicxml, validate_musicxml

ORCH_DATA = Path(r"E:\GracefulOMR_Data\raw_corpora\openscore_orchestra\data")


def _musicxml40_xsd() -> etree.XMLSchema | None:
    schema_dir = Path(__file__).resolve().parents[2] / "gm_v2_native" / "MuseScore" / "src" / "importexport" / "musicxml" / "schema"
    xsd_path = schema_dir / "musicxml.xsd"
    if not xsd_path.is_file():
        return None

    class _LocalResolver(etree.Resolver):
        def resolve(self, url, id, context):  # noqa: ANN001, A002
            cand = schema_dir / Path(url.split("/")[-1]).name
            return self.resolve_filename(str(cand), context) if cand.is_file() else None

    parser = etree.XMLParser()
    parser.resolvers.add(_LocalResolver())
    return etree.XMLSchema(etree.parse(str(xsd_path), parser))


_XSD = _musicxml40_xsd()


def _wrap_measure(slices: list[tuple[list[int], int]], *, beats: int = 4, btype: int = 4) -> bytes:
    root = etree.Element("score-partwise", version="4.0")
    pl = etree.SubElement(root, "part-list")
    sp = etree.SubElement(pl, "score-part", id="P1")
    etree.SubElement(sp, "part-name").text = "Piano Reduction"
    part = etree.SubElement(root, "part", id="P1")
    m = etree.SubElement(part, "measure", number="1")
    attr = etree.SubElement(m, "attributes")
    etree.SubElement(attr, "divisions").text = "24"
    k = etree.SubElement(attr, "key")
    etree.SubElement(k, "fifths").text = "0"
    t = etree.SubElement(attr, "time")
    etree.SubElement(t, "beats").text = str(beats)
    etree.SubElement(t, "beat-type").text = str(btype)
    etree.SubElement(attr, "staves").text = "2"
    c1 = etree.SubElement(attr, "clef", number="1")
    etree.SubElement(c1, "sign").text = "G"
    etree.SubElement(c1, "line").text = "2"
    c2 = etree.SubElement(attr, "clef", number="2")
    etree.SubElement(c2, "sign").text = "F"
    etree.SubElement(c2, "line").text = "4"
    _emit_hand_slices(m, slices, voice="1", staff="1", prefer_flats=False)
    bk = etree.SubElement(m, "backup")
    etree.SubElement(bk, "duration").text = str(sum(d for _, d in slices))
    _emit_hand_slices(m, [([48], sum(d for _, d in slices))], voice="2", staff="2", prefer_flats=False)
    return etree.tostring(root, encoding="utf-8", xml_declaration=True)


def _assert_tuplet_invariants(xml_bytes: bytes, expected_total_u: int, *, strict_closed_windows: bool = True) -> None:
    doc = etree.fromstring(xml_bytes)
    if _XSD is not None:
        assert _XSD.validate(doc), f"MusicXML 4.0 XSD failed: {_XSD.error_log}"
    if strict_closed_windows:
        vr = validate_musicxml(xml_bytes)
        assert vr.error_count == 0, f"validate_musicxml errors: {[(i.code, i.message) for i in vr.issues if i.severity == 'error']}"

    # B6-03: Check BOTH voices 1 & 2, balanced <tie>/<tied> pairs, no single-note start+stop, and strict XSD notations order
    for voice_id in ("1", "2"):
        v_notes = [n for n in doc.findall("./part/measure/note") if n.findtext("voice") == voice_id]
        if not v_notes:
            continue
        total_d = 0
        in_tuplet = False
        tuplet_sum = 0
        open_ties: dict[tuple[str, str, str], int] = {}
        open_tieds: dict[tuple[str, str, str], int] = {}
        for n in v_notes:
            is_chord = n.find("chord") is not None
            d = int(n.findtext("duration") or "0")
            t_el = n.find("time-modification")
            nt_el = n.find("notations")
            t_tags = [x.get("type") for x in nt_el.findall("tuplet")] if nt_el is not None else []
            assert not ("start" in t_tags and "stop" in t_tags), "Single note must NEVER carry both <tuplet start> and <tuplet stop>"

            p_el = n.find("pitch")
            if p_el is not None:
                pkey = (p_el.findtext("step") or "", p_el.findtext("alter") or "0", p_el.findtext("octave") or "")
                for ti in n.findall("tie"):
                    tt = ti.get("type")
                    if tt == "stop":
                        assert open_ties.get(pkey, 0) > 0, f"Unmatched <tie type='stop'> on {pkey} voice {voice_id}"
                        open_ties[pkey] -= 1
                    elif tt == "start":
                        open_ties[pkey] = open_ties.get(pkey, 0) + 1
                if nt_el is not None:
                    for td in nt_el.findall("tied"):
                        tt = td.get("type")
                        if tt == "stop":
                            assert open_tieds.get(pkey, 0) > 0, f"Unmatched <tied type='stop'> on {pkey} voice {voice_id}"
                            open_tieds[pkey] -= 1
                        elif tt == "start":
                            open_tieds[pkey] = open_tieds.get(pkey, 0) + 1

            if is_chord:
                assert not t_tags, "<tuplet> must NEVER be emitted on <chord/> notes"
                continue
            total_d += d
            # Verify strict XSD ordering inside <notations>: <tied> < <tuplet> < <fermata>
            if nt_el is not None:
                child_tags = [c.tag for c in nt_el if isinstance(c.tag, str)]
                if "tied" in child_tags and "tuplet" in child_tags:
                    assert max(i for i, tg in enumerate(child_tags) if tg == "tied") < min(
                        i for i, tg in enumerate(child_tags) if tg == "tuplet"
                    )
                if "tuplet" in child_tags and "fermata" in child_tags:
                    assert max(i for i, tg in enumerate(child_tags) if tg == "tuplet") < min(
                        i for i, tg in enumerate(child_tags) if tg == "fermata"
                    )
            if "start" in t_tags:
                assert not in_tuplet, "Nested/overlapping <tuplet type='start'>"
                assert t_el is not None and t_el.findtext("normal-type"), "Tuplet start missing <time-modification>/<normal-type>"
                in_tuplet = True
                tuplet_sum = 0
            if t_el is not None and strict_closed_windows:
                assert in_tuplet, f"Orphaned <time-modification> outside closed <tuplet> span (dur={d})"
                tuplet_sum += d
            elif t_el is None:
                assert not in_tuplet, "Straight note inside open <tuplet> span"
            if "stop" in t_tags:
                assert in_tuplet, "Unmatched <tuplet type='stop'>"
                if strict_closed_windows:
                    assert tuplet_sum in (3, 6, 12, 24, 48), f"Closed 3:2 tuplet sum {tuplet_sum} not a valid DIV=24 window"
                in_tuplet = False
        assert not in_tuplet, f"Unclosed <tuplet type='start'> at end of measure voice {voice_id}"
        assert all(v == 0 for v in open_ties.values()), f"Unclosed <tie> in voice {voice_id}: {open_ties}"
        assert all(v == 0 for v in open_tieds.values()), f"Unclosed <tied> in voice {voice_id}: {open_tieds}"
        assert total_d == expected_total_u, f"Voice {voice_id} duration drift: {total_d} != {expected_total_u}"


def test_bruckner_half_note_triplets_and_brahms_beat_straddling_triplets():
    # Bruckner 5/2 m.1 pattern: 6 quarter-note triplets (16u each) in 2/2 (96u) with chords
    bruckner_slices = [([60, 64], 16)] * 6
    bx = _wrap_measure(bruckner_slices, beats=2, btype=2)
    _assert_tuplet_invariants(bx, 96)
    bdoc = etree.fromstring(bx)
    v1_starts = bdoc.xpath("./part/measure/note[voice='1' and not(chord)]/notations/tuplet[@type='start']")
    v1_stops = bdoc.xpath("./part/measure/note[voice='1' and not(chord)]/notations/tuplet[@type='stop']")
    assert len(v1_starts) == 2 and len(v1_stops) == 2  # Two clean 48-tick half-note triplet brackets!

    # Brahms German Requiem m.156 LH pattern: 8 + 8 + 32 (straddling beat 24!) + 8 + 16 + 24 = 96u
    brahms_slices = [([53, 57], 8), ([53, 57], 8), ([53, 57], 32), ([53, 57], 8), ([53, 57], 16), ([53, 57], 24)]
    rx = _wrap_measure(brahms_slices, beats=4, btype=4)
    _assert_tuplet_invariants(rx, 96)
    rdoc = etree.fromstring(rx)
    # Confirm beat-24 split emitted a matched <tie type="start"/> -> <tie type="stop"/> pair
    ties_start = rdoc.xpath("./part/measure/note[voice='1' and not(chord)]/tie[@type='start']")
    ties_stop = rdoc.xpath("./part/measure/note[voice='1' and not(chord)]/tie[@type='stop']")
    assert len(ties_start) == 1 and len(ties_stop) == 1

    # Sub-beat triplets (12u = 4+4+4, 6u = 2+2+2, 3u = 1+1+1) + rests inside triplets
    mixed_slices = [([], 4), ([67], 4), ([69], 4), ([71], 2), ([72], 4), ([74], 1), ([76], 2), ([60], 75)]
    mx = _wrap_measure(mixed_slices, beats=4, btype=4)
    _assert_tuplet_invariants(mx, 96)

    # B6-01: Non-multiple-of-3 pickup lengths via direct _emit_hand_slices (never emit start+stop on 1 note!)
    for plen in (16, 20, 8, 5, 2):
        px = _wrap_measure([([64], plen)], beats=4, btype=4)
        _assert_tuplet_invariants(px, plen, strict_closed_windows=False)

    # B6-01 + B6-02: Non-multiple-of-3 pickup via build_conductor_piano_reduction snaps cleanly to mult-of-3
    # AND fermata on chordal triplet bar attaches to PRIMARY (non-<chord/>) note with tied < tuplet < fermata XSD order!
    pickup_ferm_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Violin II</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="0" implicit="yes">
      <attributes><divisions>24</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>quarter</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>
    </measure>
    <measure number="1">
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>eighth</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>eighth</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>eighth</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>48</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>eighth</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>
      <note><pitch><step>A</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>quarter</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification><notations><fermata type="upright"/></notations></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="0" implicit="yes">
      <attributes><divisions>24</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>quarter</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>
    </measure>
    <measure number="1">
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>24</duration><voice>1</voice><type>quarter</type></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>48</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>eighth</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>quarter</type><time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification><notations><fermata type="upright"/></notations></note>
    </measure>
  </part>
</score-partwise>"""
    red_pf, _ = build_conductor_piano_reduction(pickup_ferm_xml)
    pf_doc = etree.fromstring(red_pf)
    if _XSD is not None:
        assert _XSD.validate(pf_doc), f"Pickup+fermata+chord reduction XSD failed: {_XSD.error_log}"
    # Bar 0 snapped to multiple-of-3 (15u) -> zero incomplete tuplets
    m0_durs = [int(n.findtext("duration")) for n in pf_doc.findall("./part/measure")[0].findall("./note") if n.findtext("voice") == "1" and n.find("chord") is None]
    assert sum(m0_durs) % 3 == 0 and pf_doc.findall("./part/measure")[0].findall(".//time-modification") == []
    # Bar 1 fermata MUST sit on a PRIMARY (non-<chord/>) note with <tuplet> before <fermata>!
    m1_ferm_notes = [n for n in pf_doc.findall("./part/measure")[1].findall("./note") if n.find("./notations/fermata") is not None]
    assert len(m1_ferm_notes) == 1 and m1_ferm_notes[0].find("chord") is None
    nt_tags = [c.tag for c in m1_ferm_notes[0].find("./notations") if isinstance(c.tag, str)]
    assert "tuplet" in nt_tags and "fermata" in nt_tags and nt_tags.index("tuplet") < nt_tags.index("fermata")


@settings(max_examples=40, deadline=None)
@given(
    cuts=st.lists(st.integers(min_value=1, max_value=95), min_size=1, max_size=10, unique=True),
    rest_mask=st.integers(min_value=0, max_value=2047),
)
def test_property_arbitrary_div24_partitions_yield_closed_xsd_tuplets(cuts: list[int], rest_mask: int):
    pts = [0] + sorted(cuts) + [96]
    slices = []
    for idx, (a, b) in enumerate(zip(pts[:-1], pts[1:])):
        is_rest = bool((rest_mask >> (idx % 11)) & 1)
        slices.append(([] if is_rest else [60, 67], b - a))
    xml_b = _wrap_measure(slices, beats=4, btype=4)
    _assert_tuplet_invariants(xml_b, 96)


def test_single_pass_snapshot_parity_and_shared_root_invariance():
    # B6-04: Non-vacuous verification of note-level & barline-level fermatas separately, metronome-only & sound-only
    # MISSING_TEMPO separately, cadenza words inside a METERED bar (not senza-misura), plus auto_prepare shared _root!
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Violoncello</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>3+2</beats><beat-type>8</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>
      <direction><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>120</per-minute></metronome></direction-type></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>1</duration><voice>1</voice><type>eighth</type><notations><fermata/></notations></note>
      <barline location="right"><bar-style>light-light</bar-style></barline>
    </measure>
    <measure number="2">
      <attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <sound tempo="96"/>
      <direction><direction-type><words>cadenza ad lib.</words></direction-type></direction>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>12</duration><voice>1</voice><type>whole</type></note>
      <barline location="right"><fermata/><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>
    </measure>
    <measure number="3">
      <attributes><time><senza-misura/></time></attributes>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>10</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>3+2</beats><beat-type>8</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>G</step><octave>2</octave></pitch><duration>1</duration><voice>1</voice><type>eighth</type></note>
      <barline location="right"><bar-style>light-light</bar-style></barline>
    </measure>
    <measure number="2">
      <attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><rest measure="yes"/><duration>8</duration><voice>1</voice></note>
      <barline location="right"><bar-style>light-heavy</bar-style></barline>
    </measure>
    <measure number="3">
      <attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    root = parse_musicxml(xml)
    c1 = audit_score_consistency(xml)
    c2 = audit_score_consistency(xml, _root=root)
    assert c1 == c2
    # Assert note-level fermata (bar 1) AND barline-level fermata (bar 2) independently!
    ferm_bars = {i["bar"] for i in c1["issues"] if i["code"] == "MISSING_FERMATA"}
    assert ferm_bars == {1, 2}
    # Assert metronome-only tempo (bar 1) AND direct <sound tempo> (bar 2) independently!
    tempo_bars = {i["bar"] for i in c1["issues"] if i["code"] == "MISSING_TEMPO"}
    assert tempo_bars == {1, 2}
    # Assert metered cadenza bar 2 (12/2=6q in 4/4) is exempted via cadenza words -> zero BEAT_SUM_MISMATCH!
    assert not any(i["code"] == "BEAT_SUM_MISMATCH" for i in c1["issues"])
    # Assert <senza-misura/> vs 4/4 mismatch on bar 3!
    assert {i["bar"] for i in c1["issues"] if i["code"] == "TIME_SIG_MISMATCH"} == {3}

    i1 = analyze_orchestral_instrumentation(xml)
    i2 = analyze_orchestral_instrumentation(xml, _root=root)
    assert i1 == i2

    r1 = audit_preconcert_readiness(xml)
    r2 = audit_preconcert_readiness(xml, _root=root)
    assert r1 == r2

    # B6-04: auto_prepare_orchestral_score shared _root `readiness_after` MUST match fresh parse of serialized output!
    prep_out, prep_meta = auto_prepare_orchestral_score(xml)
    fresh_after = audit_preconcert_readiness(prep_out)
    assert prep_meta["readiness_after"] == fresh_after


def test_playability_output_carries_musicxml40_doctype_and_sanitizes_xsd_quirks():
    # Include 4 consecutive whole-note bars (16 beats > 12 beat breath limit) so auto_insert_breaths=True ACTUALLY mutates!
    raw = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>
        <notations><ornaments><trill-mark/><accidental-mark cautionary="yes">sharp</accidental-mark></ornaments></notations>
      </note>
    </measure>
    <measure number="2"><note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="3"><note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
    <measure number="4"><note><pitch><step>F</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    for insert_breaths in (False, True):
        out_bytes, rep = audit_orchestral_playability(raw, max_wind_breath_beats=12.0, auto_insert_breaths=insert_breaths)
        assert rep["p0_out_of_range"] == 0
        if insert_breaths:
            assert rep["breaths_inserted"] >= 1
        assert b"<!DOCTYPE score-partwise" in out_bytes
        doc = etree.fromstring(out_bytes)
        assert doc.findall(".//accidental-mark[@cautionary]") == []
        if _XSD is not None:
            assert _XSD.validate(doc), f"Playability (insert={insert_breaths}) failed XSD: {_XSD.error_log}"


def test_native_musescore_engraves_triplet_piano_reductions():
    ms4 = os.environ.get("MUSESCORE_EXE", "").strip()
    if not ms4 or not Path(ms4).is_file():
        pytest.skip("MUSESCORE_EXE not set for native engraving verification")
    brahms_xml = _wrap_measure(
        [([53, 57], 8), ([53, 57], 8), ([53, 57], 32), ([53, 57], 8), ([53, 57], 16), ([53, 57], 24)],
        beats=4,
        btype=4,
    )
    bruckner_xml = _wrap_measure([([60, 64], 16)] * 6, beats=2, btype=2)
    with tempfile.TemporaryDirectory(prefix="gm_beta6_ms4_") as td:
        tdir = Path(td)
        env = dict(os.environ)
        env["GRACEFUL_MELODY_SELFTEST_DIR"] = str(tdir / "prof")
        env["QSG_RHI_DISABLE_DISK_CACHE"] = "1"
        for name, xb in (("brahms_triplet", brahms_xml), ("bruckner_half_triplet", bruckner_xml)):
            in_p = tdir / f"{name}.musicxml"
            out_p = tdir / f"{name}.pdf"
            in_p.write_bytes(xb)
            proc = subprocess.run(
                [ms4, str(in_p), "-o", str(out_p)],
                env=env,
                capture_output=True,
                timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            assert proc.returncode == 0, f"MuseScore failed on {name}: rc={proc.returncode}"
            assert out_p.is_file() and out_p.stat().st_size > 1000


@pytest.mark.skipif(not ORCH_DATA.is_dir(), reason="OpenScore Orchestra corpus not mounted")
def test_real_bruckner5_and_brahms_requiem_piano_reductions_xsd_and_native_pdf():
    ms4 = os.environ.get("MUSESCORE_EXE", "").strip()
    targets = [
        "Bruckner,_Anton/Symphony_No.5,_WAB.105/2/Bruckner_WAB.105_2.mxl",
        "Brahms,_Johannes/Ein_Deutsches_Requiem,_Op.45/1/Brahms_Op.45_1.mxl",
    ]
    checked = 0
    with tempfile.TemporaryDirectory(prefix="gm_beta6_real_red_") as td:
        tdir = Path(td)
        env = dict(os.environ)
        env["GRACEFUL_MELODY_SELFTEST_DIR"] = str(tdir / "prof")
        env["QSG_RHI_DISABLE_DISK_CACHE"] = "1"
        for rel in targets:
            p = ORCH_DATA / rel
            if not p.is_file():
                continue
            checked += 1
            with zipfile.ZipFile(p, "r") as zf:
                raw = next(zf.read(n) for n in zf.namelist() if n.endswith((".xml", ".musicxml")) and not n.startswith("META-INF/"))
            red, _ = build_conductor_piano_reduction(raw)
            if _XSD is not None:
                assert _XSD.validate(etree.fromstring(red)), f"{rel} reduction XSD failed: {_XSD.error_log}"
            assert validate_musicxml(red).error_count == 0
            if ms4 and Path(ms4).is_file():
                in_p = tdir / f"{p.stem}_red.musicxml"
                out_p = tdir / f"{p.stem}_red.pdf"
                in_p.write_bytes(red)
                proc = subprocess.run(
                    [ms4, str(in_p), "-o", str(out_p)],
                    env=env,
                    capture_output=True,
                    timeout=90,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                assert proc.returncode == 0 and out_p.is_file() and out_p.stat().st_size > 5000
    assert checked == len(targets)
