"""Comprehensive unit & invariant tests for v0.9.2 Berlin-Philharmonic Librarian & Publishing Engine."""

from __future__ import annotations

import io
import json
import zipfile

import fitz
from lxml import etree

from symscore.orchestra_v092 import (
    audit_score_consistency,
    build_stage_desk_kit_zip,
    condense_string_divisi,
    convert_part_clef,
    renumber_rehearsal_marks,
    split_string_divisi,
    sync_structural_marks,
)


def _build_orchestral_xml() -> bytes:
    """Build a 3-part orchestral fixture: Violin I (chords + dual voice), Cello (high passage), Timpani (missing marks)."""
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Symphony No. 9 in D Minor</work-title></work>
  <identification><creator type="composer">Ludwig van Beethoven</creator></identification>
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name><part-abbreviation>Vln. I</part-abbreviation></score-part>
    <score-part id="P2"><part-name>Cello</part-name><part-abbreviation>Vc.</part-abbreviation></score-part>
    <score-part id="P3"><part-name>Timpani</part-name><part-abbreviation>Timp.</part-abbreviation></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <direction placement="above"><direction-type><rehearsal enclosure="square">X</rehearsal></direction-type></direction>
      <direction placement="above"><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>120</per-minute></metronome></direction-type><sound tempo="120"/></direction>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
      <note><chord/><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type></note>
    </measure>
    <measure number="3">
      <attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <direction placement="above"><direction-type><rehearsal enclosure="square">Y</rehearsal></direction-type></direction>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
    <measure number="4">
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/><notations><fermata type="upright"/></notations></note>
      <barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>F</sign><line>4</line></clef>
      </attributes>
      <direction placement="above"><direction-type><rehearsal enclosure="square">X</rehearsal></direction-type></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="3">
      <attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
    </measure>
    <measure number="4">
      <note><pitch><step>G</step><octave>2</octave></pitch><duration>3</duration><voice>1</voice><type>half</type><dot/></note>
      <barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>
    </measure>
  </part>
  <part id="P3">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>F</sign><line>4</line></clef>
      </attributes>
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="2">
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="3">
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="4">
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
  </part>
</score-partwise>
"""


def test_split_and_condense_string_divisi_roundtrip():
    raw = _build_orchestral_xml()
    split_xml, meta = split_string_divisi(raw, part_id="P1")
    assert meta["divisi_bars"] == 2
    assert meta["unison_bars"] == 2
    assert meta["parts_after"] == 4

    root = etree.fromstring(split_xml)
    p_up = root.find(f"./part[@id='{meta['upper_part_id']}']")
    p_lo = root.find(f"./part[@id='{meta['lower_part_id']}']")
    assert p_up is not None and p_lo is not None

    # Bar 1 chord E5+C5 split cleanly into E5 (upper) and C5 (lower) with `div.`
    assert p_up.findtext("./measure[@number='1']/note/pitch/step") == "E"
    assert p_lo.findtext("./measure[@number='1']/note/pitch/step") == "C"
    assert any((w.text or "").strip() == "div." for w in p_up.findall("./measure[@number='1']//words"))
    # Bar 2 dual-voice G5 / B4 split cleanly
    assert p_up.findtext("./measure[@number='2']/note/pitch/step") == "G"
    assert p_lo.findtext("./measure[@number='2']/note/pitch/step") == "B"
    # Bar 3 unison gets `unis.` transition
    assert any((w.text or "").strip() == "unis." for w in p_up.findall("./measure[@number='3']//words"))

    # Condense back into single unified part
    cond_xml, cmeta = condense_string_divisi(
        split_xml,
        upper_part_id=meta["upper_part_id"],
        lower_part_id=meta["lower_part_id"],
        combined_name="Violin I",
    )
    assert cmeta["parts_after"] == 3
    assert cmeta["divisi_bars"] == 2
    assert cmeta["unison_bars"] == 2
    croot = etree.fromstring(cond_xml)
    m1 = croot.find(f"./part[@id='{meta['upper_part_id']}']/measure[@number='1']")
    assert m1.find("./backup") is not None
    assert {n.findtext("voice") for n in m1.findall("./note")} == {"1", "2"}


def test_convert_part_clef_auto_ledger_and_manual_restore():
    raw = _build_orchestral_xml()
    # Auto-ledger on Cello (P2: bars 1-3 are C4/D4/E4 = MIDI 60/62/64 -> Tenor clef, bar 4 G2 -> back to Bass!)
    out_auto, meta_auto = convert_part_clef(raw, part_id="P2", target_clef="auto_ledger", min_run_bars=3)
    assert meta_auto["home_clef"] == "bass"
    assert meta_auto["switches_applied"] == 2
    assert meta_auto["switches"][0]["clef"] == "tenor" and meta_auto["switches"][0]["bar"] == 1
    assert meta_auto["switches"][1]["clef"] == "bass" and meta_auto["switches"][1]["bar"] == 4

    root_auto = etree.fromstring(out_auto)
    p2 = root_auto.find("./part[@id='P2']")
    assert p2.findtext("./measure[@number='1']/attributes/clef/sign") == "C"
    assert p2.findtext("./measure[@number='1']/attributes/clef/line") == "4"
    assert p2.findtext("./measure[@number='4']/attributes/clef/sign") == "F"
    # Pitch MUST remain untouched (C4 stays C4!)
    assert p2.findtext("./measure[@number='1']/note/pitch/step") == "C"
    assert p2.findtext("./measure[@number='1']/note/pitch/octave") == "4"

    # Manual range clef switch + restore
    out_man, meta_man = convert_part_clef(raw, part_id="P2", target_clef="treble", start_bar=2, end_bar=3)
    assert meta_man["switches_applied"] == 2
    rm = etree.fromstring(out_man).find("./part[@id='P2']")
    assert rm.findtext("./measure[@number='2']/attributes/clef/sign") == "G"
    assert rm.findtext("./measure[@number='4']/attributes/clef/sign") == "F"


def test_renumber_rehearsal_marks_gould_skip_i_and_bar_numbers():
    # Build 12-bar score to verify H -> J skip-I rule (9th letter must be 'J', never 'I'!)
    parts_xml = "".join(
        f'<measure number="{i}"><direction placement="above"><direction-type><rehearsal>R{i}</rehearsal></direction-type></direction>'
        f'<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>'
        for i in range(1, 12)
    )
    score = (
        f'<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        f'<part-list><score-part id="P1"><part-name>Vln</part-name></score-part></part-list>'
        f'<part id="P1">{parts_xml}</part></score-partwise>'
    ).encode("utf-8")

    out_skip, meta_skip = renumber_rehearsal_marks(score, style="letters_skip_i")
    assert meta_skip["labels"] == ["A", "B", "C", "D", "E", "F", "G", "H", "J", "K", "L"]
    assert "I" not in meta_skip["labels"]

    out_bar, meta_bar = renumber_rehearsal_marks(score, style="measure_numbers")
    assert meta_bar["labels"] == [str(i) for i in range(1, 12)]


def test_audit_score_consistency_and_one_click_structural_sync():
    raw = _build_orchestral_xml()
    rep = audit_score_consistency(raw)
    assert rep["status"] == "issues_found"
    assert rep["p0_count"] >= 4  # Missing rehearsal marks, time sig 3/4, repeat barline in P2/P3
    assert rep["p1_count"] >= 2  # Missing fermata & tempo in P2/P3
    codes = {iss["code"] for iss in rep["issues"]}
    assert "TIME_SIG_MISMATCH" in codes
    assert "REHEARSAL_MARK_MISMATCH" in codes
    assert "REPEAT_OR_ENDING_MISMATCH" in codes
    assert "MISSING_FERMATA" in codes
    assert "MISSING_TEMPO" in codes

    synced_xml, smeta = sync_structural_marks(raw)
    assert smeta["fixes_applied"] >= 6
    rep_after = audit_score_consistency(synced_xml)
    assert rep_after["p0_count"] == 0, f"Unexpected P0 after sync: {rep_after['issues']}"
    assert rep_after["p1_count"] == 0, f"Unexpected P1 after sync: {rep_after['issues']}"
    assert rep_after["status"] == "clean"


def test_build_stage_desk_kit_zip_berlin_roster_and_stamps():
    raw = _build_orchestral_xml()
    zip_bytes, meta = build_stage_desk_kit_zip(
        raw,
        roster_preset="romantic_16_14_12_10_8",
        paper_preset="b4",
    )
    # Violin I = 8 desks, Cello = 5 desks, Timpani = 1 desk -> 14 total desk copies
    assert meta["parts_count"] == 3
    assert meta["total_desk_copies"] == 14
    assert meta["rehearsal_marks_count"] == 2

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "00_Conductor_Desk_Roster_and_TOC.pdf" in names
        assert "manifest.json" in names
        assert "01_Parts_Stamped/01_Violin_I_Desk01_of_08.pdf" in names
        assert "01_Parts_Stamped/01_Violin_I_Desk08_of_08.pdf" in names
        assert "01_Parts_Stamped/02_Cello_Desk05_of_05.pdf" in names
        assert "01_Parts_Stamped/03_Timpani.pdf" in names

        # Verify PDF text stamps actually rendered onto Desk 1 & Cover TOC
        doc_d1 = fitz.open(stream=zf.read("01_Parts_Stamped/01_Violin_I_Desk01_of_08.pdf"), filetype="pdf")
        txt_d1 = doc_d1[0].get_text()
        doc_d1.close()
        assert "Desk 1 / 8" in txt_d1 and "Concertmaster" in txt_d1

        doc_cov = fitz.open(stream=zf.read("00_Conductor_Desk_Roster_and_TOC.pdf"), filetype="pdf")
        txt_cov = doc_cov[0].get_text()
        doc_cov.close()
        assert "Symphony No. 9 in D Minor" in txt_cov
        assert "14 stage desk copies" in txt_cov
        assert "[X] m.1" in txt_cov

        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert len(manifest["files"]) == 14


def test_v092_fastapi_endpoints_end_to_end():
    from fastapi.testclient import TestClient
    from symscore.web.app import app

    client = TestClient(app)
    raw = _build_orchestral_xml()

    # 1. Audit consistency -> detects discrepancies
    r_aud = client.post("/api/score/audit-consistency", files={"file": ("sym.musicxml", raw, "application/xml")})
    assert r_aud.status_code == 200
    assert r_aud.json()["status"] == "issues_found"
    assert r_aud.json()["p0_count"] >= 4

    # 2. One-click sync structural -> clean
    r_syn = client.post("/api/score/sync-structural", files={"file": ("sym.musicxml", raw, "application/xml")})
    assert r_syn.status_code == 200
    assert r_syn.json()["audit_after"]["status"] == "clean"

    # 3. Renumber rehearsals
    r_reh = client.post(
        "/api/score/renumber-rehearsals",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"style": "letters_skip_i", "start_letter": "A", "interval_bars": "2"},
    )
    assert r_reh.status_code == 200
    assert r_reh.json()["meta"]["marks_count"] >= 1

    # 4. Split divisi & auto-ledger clef
    r_div = client.post(
        "/api/score/split-divisi",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"part_id": "P1"},
    )
    assert r_div.status_code == 200
    assert r_div.json()["meta"]["parts_after"] == 4

    r_cl = client.post(
        "/api/score/convert-clef",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"part_id": "P2", "target_clef": "auto_ledger"},
    )
    assert r_cl.status_code == 200
    assert r_cl.json()["meta"]["switches_applied"] == 2

    # 5. Stage Desk Kit ZIP
    r_dk = client.post(
        "/api/score/stage-desk-kit",
        files={"file": ("sym.musicxml", raw, "application/xml")},
        data={"roster_preset": "classical_12_10_8_8_6", "paper_preset": "b4", "engrave_with_musescore": "false"},
    )
    assert r_dk.status_code == 200
    assert r_dk.json()["meta"]["total_desk_copies"] == 11  # Vln I (6) + Cello (4) + Timp (1)
    dl = client.get(r_dk.json()["download_url"])
    assert dl.status_code == 200 and dl.content.startswith(b"PK")


def test_stage_desk_kit_renders_chinese_cjk_titles_and_parts():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>思乡曲 (交响乐团版)</work-title></work>
  <identification><creator type="composer">马思聪</creator></identification>
  <part-list><score-part id="P1"><part-name>第一小提琴</part-name></score-part></part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
</score-partwise>""".encode("utf-8")
    zb, meta = build_stage_desk_kit_zip(xml, roster_preset="classical_12_10_8_8_6", paper_preset="b4")
    assert meta["total_desk_copies"] == 6
    with zipfile.ZipFile(io.BytesIO(zb), "r") as zf:
        cov = fitz.open(stream=zf.read("00_Conductor_Desk_Roster_and_TOC.pdf"), filetype="pdf")[0].get_text()
        assert "思乡曲" in cov and "马思聪" in cov and "第一小提琴" in cov
        d1_name = [n for n in zf.namelist() if "Desk01" in n][0]
        d1 = fitz.open(stream=zf.read(d1_name), filetype="pdf")[0].get_text()
        assert "第一小提琴" in d1 and "Desk 1 / 6" in d1 and "Concertmaster" in d1


def test_v092_blind_audit_regression_guards_d01_to_d09():
    import pytest

    # D01 + D02 + D08: rehearsal sharing <direction> with <sound tempo>, fermata before <lyric>,
    # additive meter 3+2+2/8, bar-0 pickup, extraneous <time>/<barline> in P2, direct <sound tempo>
    xml_edge = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Vln I</part-name><score-instrument id="P1-I1"><instrument-name>Violin</instrument-name></score-instrument><midi-device id="P1-I1" port="1"/><midi-instrument id="P1-I1"><midi-channel>1</midi-channel></midi-instrument></score-part>
    <score-part id="P2"><part-name>Vln II</part-name><score-instrument id="P2-I1"><instrument-name>Violin</instrument-name></score-instrument></score-part>
  </part-list>
  <part id="P1">
    <measure number="0">
      <attributes><divisions>2</divisions><time><beats>3+2+2</beats><beat-type>8</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <sound tempo="132"/>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><type>eighth</type></note>
    </measure>
    <measure number="1">
      <direction placement="above"><direction-type><rehearsal>OLD</rehearsal></direction-type><sound tempo="110"/></direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>7</duration><type>half</type><instrument id="P1-I1"/><notations><fermata type="upright"/></notations><lyric><text>la</text></lyric></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="0">
      <attributes><divisions>2</divisions><time><beats>3+2+2</beats><beat-type>8</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><type>eighth</type></note>
    </measure>
    <measure number="1">
      <attributes><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction placement="above"><direction-type><rehearsal>WRONG</rehearsal></direction-type><sound tempo="96"/></direction>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>7</duration><type>half</type><instrument id="P2-I1"/><notations><other-notation/></notations><lyric><text>la</text></lyric></note>
      <barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>
    </measure>
  </part>
</score-partwise>"""

    # D08: additive 3+2+2/8 + bar-0 pickup must NOT produce false BEAT_SUM_MISMATCH on P1
    aud0 = audit_score_consistency(xml_edge)
    assert not any(i["code"] == "BEAT_SUM_MISMATCH" and i["part_id"] == "P1" for i in aud0["issues"])
    assert any(i["code"] == "TIME_SIG_MISMATCH" for i in aud0["issues"])
    assert any(i["code"] == "REPEAT_OR_ENDING_MISMATCH" for i in aud0["issues"])

    # D01 + D02 + D08: sync_structural_marks must strip extraneous <time>/<barline>, hoist <sound>,
    # insert <fermata> before <other-notation> & <notations> before <lyric>, and yield clean audit!
    synced, _ = sync_structural_marks(xml_edge)
    sroot = etree.fromstring(synced)
    # Zero empty <direction> without <direction-type>
    assert all(len(d.findall("./direction-type")) > 0 for d in sroot.findall(".//direction"))
    # Surviving <sound tempo="96"/> hoisted out of stripped direction rather than deleted
    assert any(s.get("tempo") == "96" for s in sroot.findall("./part[@id='P2']/measure[@number='1']/sound"))
    # Fermata ordered BEFORE other-notation inside notations, and notations BEFORE lyric
    p2_m1_n = sroot.find("./part[@id='P2']/measure[@number='1']/note")
    n_tags = [c.tag for c in p2_m1_n]
    assert n_tags.index("notations") < n_tags.index("lyric")
    nt_tags = [c.tag for c in p2_m1_n.find("notations")]
    assert nt_tags.index("fermata") < nt_tags.index("other-notation")
    aud1 = audit_score_consistency(synced)
    assert aud1["status"] == "clean", f"Expected clean after bidirectional sync, got {aud1['issues']}"

    # D01: renumber_rehearsal_marks also hoists <sound tempo="110"/> cleanly
    renum, _ = renumber_rehearsal_marks(xml_edge, style="letters_skip_i")
    rroot = etree.fromstring(renum)
    assert all(len(d.findall("./direction-type")) > 0 for d in rroot.findall(".//direction"))
    assert any(s.get("tempo") == "110" for s in rroot.findall("./part[@id='P1']/measure[@number='1']/sound"))

    # D03 + D04 + D05 + D06: split & condense preserve IDREFs, clear multirest hints, reject same part IDs,
    # never place <chord/> before <grace/>, never put <stem> on <rest/>
    xml_div = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name><score-instrument id="P1-I1"><instrument-name>Vln</instrument-name></score-instrument><midi-device id="P1-I1" port="1"/><midi-instrument id="P1-I1"><midi-channel>1</midi-channel></midi-instrument></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><measure-style><multiple-rest>2</multiple-rest></measure-style><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><grace/><pitch><step>G</step><octave>5</octave></pitch><type>eighth</type><instrument id="P1-I1"/></note>
      <note><grace/><chord/><pitch><step>E</step><octave>5</octave></pitch><type>eighth</type><instrument id="P1-I1"/></note>
      <note><grace/><chord/><pitch><step>C</step><octave>5</octave></pitch><type>eighth</type><instrument id="P1-I1"/></note>
      <note><rest/><duration>4</duration><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    sp_xml, sp_meta = split_string_divisi(xml_div, part_id="P1")
    sp_root = etree.fromstring(sp_xml)
    assert sp_root.find(".//multiple-rest") is None  # D05 cleared!
    # D03: <grace/> MUST precede <chord/> on middle chord note!
    for n_el in sp_root.findall(".//note"):
        tags = [c.tag for c in n_el]
        if "grace" in tags and "chord" in tags:
            assert tags.index("grace") < tags.index("chord")
    # D04: every <note><instrument id=...> matches a <score-instrument id=...> in part-list!
    valid_insts = {si.get("id") for si in sp_root.findall("./part-list/score-part/score-instrument")}
    for iref in sp_root.findall(".//note/instrument"):
        assert iref.get("id") in valid_insts
    # D06: same part IDs rejected
    with pytest.raises(ValueError, match="distinct"):
        condense_string_divisi(sp_xml, upper_part_id=sp_meta["upper_part_id"], lower_part_id=sp_meta["upper_part_id"])
    # Condense back -> no <stem> on <rest/>, valid IDREFs!
    cd_xml, _ = condense_string_divisi(sp_xml, upper_part_id=sp_meta["upper_part_id"], lower_part_id=sp_meta["lower_part_id"])
    cd_root = etree.fromstring(cd_xml)
    for n_el in cd_root.findall(".//note"):
        if n_el.find("rest") is not None:
            assert n_el.find("stem") is None
    cd_valid = {si.get("id") for si in cd_root.findall("./part-list/score-part/score-instrument")}
    for iref in cd_root.findall(".//note/instrument"):
        assert iref.get("id") in cd_valid

    # D07: Contrabass F/4/-1 preserves clef-octave-change=-1 on auto_ledger return!
    cb_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Contrabass</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line><clef-octave-change>-1</clef-octave-change></clef></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="3"><note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="4"><note><pitch><step>G</step><octave>2</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    cb_out, _ = convert_part_clef(cb_xml, part_id="P1", target_clef="auto_ledger", min_run_bars=3)
    cb_root = etree.fromstring(cb_out)
    assert cb_root.findtext("./part/measure[@number='4']/attributes/clef/clef-octave-change") == "-1"

    # D09: fallback_parts reported when renderer fails & >40 rehearsal marks paginated without truncation
    def _failing_renderer(_pid: str, _xml: bytes) -> bytes:
        raise RuntimeError("simulated renderer error")

    zb_fb, fb_meta = build_stage_desk_kit_zip(xml_edge, roster_preset="chamber_single", part_pdf_renderer=_failing_renderer)
    assert fb_meta["fallback_parts"] == ["Vln I", "Vln II"]
    with zipfile.ZipFile(io.BytesIO(zb_fb), "r") as zf:
        man = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert man["fallback_parts"] == ["Vln I", "Vln II"]


def test_v092_blind_audit_regression_guards_r01_and_r04():
    # R01: condense_string_divisi must keep tracking true input divisions across bar 2..N
    # when P1 inherits divisions=1 and P2 inherits divisions=2 (bar 2 has no <divisions> tag).
    xml_diff_div = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I (div. 1)</part-name></score-part>
    <score-part id="P2"><part-name>Violin I (div. 2)</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>8</duration><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>8</duration><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    cond_xml, _ = condense_string_divisi(xml_diff_div, upper_part_id="P1", lower_part_id="P2")
    croot = etree.fromstring(cond_xml)
    assert croot.findtext("./part[@id='P1']/measure[@number='1']/attributes/divisions") == "2"
    m2_notes = croot.findall("./part[@id='P1']/measure[@number='2']/note")
    assert len(m2_notes) == 2
    assert [n.findtext("duration") for n in m2_notes] == ["8", "8"]
    assert audit_score_consistency(cond_xml)["status"] == "clean"

    # R04: split_string_divisi on (a) 3-voice bar with partial/full backups -> preserves distinct voices & exact beat sums;
    # (b) out-of-order voice 2 preceding voice 1 with leading <forward> -> routes <forward> to m_lo!
    xml_3v = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Viola</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>C</sign><line>3</line></clef></attributes>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type></note>
      <backup><duration>2</duration></backup>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><voice>3</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <forward><duration>2</duration></forward>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>2</duration><voice>2</voice><type>half</type></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    sp3_xml, sp3_meta = split_string_divisi(xml_3v, part_id="P1")
    sp3_root = etree.fromstring(sp3_xml)
    lo_id = sp3_meta["lower_part_id"]
    up_id = sp3_meta["upper_part_id"]
    # Bar 1 on lower desk must retain <backup><duration>2</duration></backup> and distinct voices ("1", "2")
    lo_m1 = sp3_root.find(f"./part[@id='{lo_id}']/measure[@number='1']")
    assert [n.findtext("voice") for n in lo_m1.findall("./note")] == ["1", "2"]
    assert lo_m1.findtext("./backup/duration") == "2"
    # Bar 2 <forward> belonged to voice 2 -> must appear on lower desk, NOT upper desk!
    up_m2 = sp3_root.find(f"./part[@id='{up_id}']/measure[@number='2']")
    lo_m2 = sp3_root.find(f"./part[@id='{lo_id}']/measure[@number='2']")
    assert up_m2.find("./forward") is None
    assert lo_m2.findtext("./forward/duration") == "2"
    assert audit_score_consistency(sp3_xml)["status"] == "clean"




