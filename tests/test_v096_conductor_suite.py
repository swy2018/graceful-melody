"""Unit & FastAPI tests for v0.9.6 Conductor Roadmap, String Bowing Auditor & Enharmonic Simplifier."""

from __future__ import annotations

import fitz
from lxml import etree

from symscore.orchestra_v096 import (
    _pitch_to_midi_int,
    analyze_conductor_roadmap,
    audit_string_bowings,
    build_conductor_roadmap_pdf,
    simplify_orchestral_enharmonics,
)


def _conductor_symphony_xml() -> bytes:
    """30-bar score with pickup, tempo shift, asymmetric 5/4 meter, repeat, rehearsal mark, and Grand Pause."""
    bars = []
    # Bar 0 (pickup 1 quarter @ 120 BPM = 0.5s)
    bars.append(
        '<measure number="0" implicit="yes">'
        '<attributes><divisions>1</divisions><key><fifths>1</fifths></key>'
        '<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
        '<direction><direction-type><words>Allegro</words></direction-type><sound tempo="120"/></direction>'
        '<note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>'
        "</measure>"
    )
    for m in range(1, 30):
        extra = ""
        if m == 1:
            extra += '<barline location="left"><repeat direction="forward"/></barline>'
        if m == 4:
            extra += '<barline location="right"><repeat direction="backward" times="2"/></barline>'
        if m == 5:
            extra += (
                '<attributes><time><beats>5</beats><beat-type>4</beat-type></time><key><fifths>-2</fifths></key></attributes>'
                '<direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>'
                '<direction><direction-type><words>Adagio</words></direction-type><sound tempo="60"/></direction>'
            )
        if m == 6:
            # Grand pause: rest + fermata
            bars.append(
                f'<measure number="{m}">'
                '<note><rest/><duration>5</duration><type>whole</type><notations><fermata/></notations></note>'
                "</measure>"
            )
            continue
        bars.append(
            f'<measure number="{m}">{extra}'
            '<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>'
            "</measure>"
        )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Berlin Conductor Roadmap Symphony</work-title></work>
  <identification><creator type="composer">G. Mahler</creator></identification>
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">{''.join(bars)}</part>
</score-partwise>""".encode("utf-8")


def test_conductor_roadmap_and_pdf():
    rep = analyze_conductor_roadmap(_conductor_symphony_xml(), long_unmarked_gap=20)
    assert rep["total_bars"] == 30
    assert rep["initial_bpm"] == 120.0
    assert rep["rehearsal_count"] == 1
    # Pickup(0.5s) + 4 bars * 2s * 2 passes (16s) = 16.5s at Rehearsal A!
    assert abs(rep["rehearsal_index"][0]["time_sec"] - 16.5) < 0.2
    assert rep["rehearsal_index"][0]["mark"] == "A"
    assert rep["rehearsal_index"][0]["meter"] == "5/4"
    htypes = {h["type"] for h in rep["hazards"]}
    assert {"asymmetric_meter", "sudden_tempo_shift", "fermata_or_gp", "unmarked_long_span"}.issubset(htypes)

    pdf_bytes = build_conductor_roadmap_pdf(rep)
    assert pdf_bytes.startswith(b"%PDF-")
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        txt = "\n".join(pg.get_text("text") for pg in doc)
        assert "CONDUCTOR STRUCTURAL & REHEARSAL TIMING BLUEPRINT" in txt
        assert "[A]" in txt
        assert "Grand Pause" in txt
        for pg in doc:
            for blk in pg.get_text("blocks"):
                assert blk[3] <= 812.0
    finally:
        doc.close()


def test_string_bowing_audit_and_autofix_arco():
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Violin II</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><words>pizz.</words></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
      <!-- Contradiction: down-bow while still in pizz.! -->
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><type>half</type>
        <notations><technical><down-bow/></technical></notations>
      </note>
    </measure>
    <measure number="2">
      <direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><type>whole</type>
        <notations><technical><down-bow/></technical></notations>
      </note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
    </measure>
    <measure number="2">
      <!-- Conflict: up-bow against Violin I's down-bow at exact same measure & onset! -->
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><type>whole</type>
        <notations><technical><up-bow/></technical></notations>
      </note>
    </measure>
  </part>
</score-partwise>"""
    _, rep = audit_string_bowings(xml, auto_fix_dangling_arco=False)
    assert rep["p0_contradictions"] == 1
    assert any(i["type"] == "bow_conflict" and i["measure"] == 2 for i in rep["issues"])

    fixed_xml, rep_fix = audit_string_bowings(xml, auto_fix_dangling_arco=True)
    assert rep_fix["arco_auto_inserted"] == 1
    # Re-auditing the fixed score MUST have 0 P0 pizz/bow contradictions!
    _, rep_after = audit_string_bowings(fixed_xml, auto_fix_dangling_arco=False)
    assert rep_after["p0_contradictions"] == 0


def test_simplify_enharmonics_preserves_exact_sounding_midi():
    # Extreme C# major (7 sharps) with double-sharp Fx4, white-key E#4 tied across barline, and B#4!
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Clarinet in Bb</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <key><fifths>7</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>
      </attributes>
      <note><pitch><step>C</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>F</step><alter>2</alter><octave>4</octave></pitch><duration>1</duration><type>quarter</type><accidental>double-sharp</accidental></note>
      <note><pitch><step>B</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>E</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><tie type="start"/><type>quarter</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><tie type="stop"/><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    before_midis = [_pitch_to_midi_int(p) for p in etree.fromstring(xml).findall(".//note/pitch")]
    out_xml, rep = simplify_orchestral_enharmonics(xml)
    rt = etree.fromstring(out_xml)
    after_midis = [_pitch_to_midi_int(p) for p in rt.findall(".//note/pitch")]

    assert before_midis == after_midis  # 100% sounding MIDI invariant!
    assert rep["keys_simplified"] == 1
    assert rt.findtext(".//key/fifths") == "-5"  # C# maj (7#) -> Db maj (5b)!
    assert rep["notes_respelled"] == 5          # All 5 notes respelled cleanly including tied pair!
    # Verify tied pair across barline has identical (step, octave) spelling (`F4` -> `F4`)!
    p_end_m1 = rt.findall("./part/measure")[0].findall("./note/pitch")[-1]
    p_start_m2 = rt.findall("./part/measure")[1].findall("./note/pitch")[0]
    assert (p_end_m1.findtext("step"), p_end_m1.findtext("alter"), p_end_m1.findtext("octave")) == (
        p_start_m2.findtext("step"), p_start_m2.findtext("alter"), p_start_m2.findtext("octave")
    )
    assert p_end_m1.findtext("step") == "F" and p_end_m1.findtext("alter") is None


def test_v096_fastapi_endpoints():
    from fastapi.testclient import TestClient
    from symscore.web.app import app

    client = TestClient(app)
    xml_cond = _conductor_symphony_xml()

    r1 = client.post(
        "/api/score/conductor-roadmap",
        files={"file": ("mahler.musicxml", xml_cond, "application/xml")},
        data={"long_unmarked_gap": "20"},
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["rehearsal_count"] == 1

    r2 = client.post(
        "/api/score/conductor-roadmap-pdf",
        files={"file": ("mahler.musicxml", xml_cond, "application/xml")},
        data={"long_unmarked_gap": "20"},
    )
    assert r2.status_code == 200, r2.text
    dl2 = client.get(r2.json()["download_url"])
    assert dl2.status_code == 200 and dl2.content.startswith(b"%PDF-")

    r3 = client.post(
        "/api/score/audit-bowings",
        files={"file": ("mahler.musicxml", xml_cond, "application/xml")},
        data={"auto_fix_dangling_arco": "false"},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["string_parts_audited"] == 1

    r4 = client.post(
        "/api/score/simplify-enharmonics",
        files={"file": ("mahler.musicxml", xml_cond, "application/xml")},
    )
    assert r4.status_code == 200, r4.text
    assert r4.json()["download_url"].startswith("/api/jobs/")

    r5 = client.post(
        "/api/score/batch-process",
        files=[("files", ("m1.musicxml", xml_cond, "application/xml"))],
        data={"task": "simplify_enharmonics"},
    )
    assert r5.status_code == 200, r5.text
    assert r5.json()["succeeded"] == 1

    # V096-01: auto_fix_dangling_arco=true returns arco_auto_inserted & downloadable fixed XML
    xml_pizz = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><words>pizz.</words></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><type>half</type>
        <notations><technical><down-bow/></technical></notations></note>
    </measure>
  </part>
</score-partwise>"""
    r6 = client.post(
        "/api/score/audit-bowings",
        files={"file": ("pizz.musicxml", xml_pizz, "application/xml")},
        data={"auto_fix_dangling_arco": "true"},
    )
    assert r6.status_code == 200, r6.text
    j6 = r6.json()
    assert j6["arco_auto_inserted"] == 1
    assert j6["meta"]["arco_auto_inserted"] == 1
    assert j6["download_url"].startswith("/api/jobs/")
    dl6 = client.get(j6["download_url"])
    assert dl6.status_code == 200 and b"arco" in dl6.content


def test_v096_audit_enharmonic_edge_cases():
    """Regression suite for V096-02, V096-03, V096-04, V096-05."""
    # V096-02: p_keys==0 same-bar respell onto another note's (step, octave) must restore accidental
    xml_samebar = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>B</step><alter>2</alter><octave>3</octave></pitch><duration>1</duration><type>quarter</type><accidental>double-sharp</accidental></note>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
      <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><type>quarter</type><accidental>sharp</accidental></note>
      <note><pitch><step>E</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><type>quarter</type><accidental>sharp</accidental></note>
      <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
    </measure>
  </part>
</score-partwise>"""
    out_sb, rep_sb = simplify_orchestral_enharmonics(xml_samebar)
    assert rep_sb["keys_simplified"] == 0
    ns = etree.fromstring(out_sb).findall("./part/measure/note")
    assert ns[0].findtext("./pitch/step") == "C" and ns[0].findtext("./accidental") == "sharp"
    assert ns[1].findtext("./pitch/step") == "C" and ns[1].findtext("./accidental") == "natural"
    assert ns[3].findtext("./pitch/step") == "F" and ns[3].findtext("./accidental") == "natural"
    assert ns[4].findtext("./pitch/step") == "F" and ns[4].findtext("./accidental") == "sharp"

    # V096-03: Multi-voice chronological sort with <backup> must not let V1 beat 3 strip V2 beat 1 accidental
    xml_mv = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Clarinet</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>7</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><accidental>natural</accidental></note>
      <backup><duration>4</duration></backup>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><accidental>natural</accidental></note>
    </measure>
  </part>
</score-partwise>"""
    out_mv, _ = simplify_orchestral_enharmonics(xml_mv)
    mv_notes = etree.fromstring(out_mv).findall("./part/measure/note")
    # V2 beat 1 is earlier than V1 beat 3, so V2 beat 1 MUST keep natural while V1 beat 3 does not strip V2!
    assert mv_notes[2].findtext("./accidental") == "natural"

    # V096-04: Tied continuation entering M2 must not strip M2 beat 2 natural; <notations/tied> honored
    xml_tie = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Viola</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>7</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type>
        <accidental>natural</accidental><notations><tied type="start"/></notations></note>
    </measure>
    <measure number="2">
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type>
        <notations><tied type="stop"/></notations></note>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    out_tie, _ = simplify_orchestral_enharmonics(xml_tie)
    m2_ns = etree.fromstring(out_tie).findall("./part/measure")[1].findall("./note")
    assert m2_ns[0].findtext("./pitch/step") == "G" and m2_ns[0].find("./accidental") is None
    assert m2_ns[1].findtext("./pitch/step") == "G" and m2_ns[1].findtext("./accidental") == "natural"

    # V096-05: (a) 6#->6b spells B as diatonic Cb; (b) M2 Bb maj preserves chromatic D#4;
    # (c) M3 non-traditional key preserves F#4; (d) <cue/> under 6#->6b is reconciled!
    xml_keys = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Horn in F</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>6</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>B</step><octave>3</octave></pitch><duration>2</duration><type>half</type></note>
      <note><cue/><pitch><step>C</step><alter>1</alter><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
    </measure>
    <measure number="2">
      <attributes><key><fifths>-2</fifths></key></attributes>
      <note><pitch><step>D</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><type>whole</type><accidental>sharp</accidental></note>
    </measure>
    <measure number="3">
      <attributes><key><key-step>F</key-step><key-alter>1</key-alter></key></attributes>
      <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    out_k, rep_k = simplify_orchestral_enharmonics(xml_keys, prefer_flats_at_six=True)
    assert rep_k["keys_simplified"] == 1
    ms_k = etree.fromstring(out_k).findall("./part/measure")
    # M1: B3 -> diatonic Cb4 with NO accidental; cue C#4 -> Db4 with NO accidental
    m1_n0, m1_cue = ms_k[0].findall("./note")
    assert (m1_n0.findtext("./pitch/step"), m1_n0.findtext("./pitch/alter"), m1_n0.findtext("./pitch/octave")) == ("C", "-1", "4")
    assert m1_n0.find("./accidental") is None
    assert (m1_cue.findtext("./pitch/step"), m1_cue.findtext("./pitch/alter")) == ("D", "-1")
    # M2 (Bb maj): chromatic D#4 preserved untouched
    m2_n = ms_k[1].find("./note")
    assert (m2_n.findtext("./pitch/step"), m2_n.findtext("./pitch/alter")) == ("D", "1")
    # M3 (non-traditional F#): diatonic F#4 preserved untouched
    m3_n = ms_k[2].find("./note")
    assert (m3_n.findtext("./pitch/step"), m3_n.findtext("./pitch/alter")) == ("F", "1")


def test_v096_audit_bowing_and_roadmap_edge_cases():
    """Regression suite for V096-06, V096-07, V096-08, V096-09, V096-10."""
    # V096-06 & V096-07 & V096-10: multi-staff divisi, direction offset, chord bow, grace note, sound pizzicato, pickup m.0
    xml_div = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="0" implicit="yes">
      <attributes><divisions>2</divisions><staves>2</staves><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <!-- Staff 1 pizz. at offset 2 (beat 2), AFTER beat 1 bowed note -> NO false P0 on beat 1! -->
      <direction><direction-type><words>pizz.</words></direction-type><offset>2</offset><staff>1</staff></direction>
      <note><grace/><pitch><step>F</step><octave>4</octave></pitch><voice>1</voice><staff>1</staff></note>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type><staff>1</staff>
        <notations><technical><down-bow/></technical></notations></note>
      <backup><duration>2</duration></backup>
      <!-- Staff 2 bowed note while Staff 1 goes pizz. -> NO cross-staff P0! -->
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>2</voice><type>quarter</type><staff>2</staff>
        <notations><technical><down-bow/></technical></notations></note>
    </measure>
    <measure number="1">
      <!-- Staff 1 still pizz. from m.0; chord second note carries <up-bow/> -> P0 + arco inserted BEFORE chord head with <staff>1</staff> -->
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><staff>1</staff></note>
      <note><chord/><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><staff>1</staff>
        <notations><technical><up-bow/></technical></notations></note>
      <!-- Mute on then English 'open' closes mute -->
      <direction><direction-type><words>mute</words></direction-type><staff>1</staff></direction>
      <direction><direction-type><words>open</words></direction-type><staff>1</staff></direction>
      <sound pizzicato="yes"/>
      <sound pizzicato="no"/>
    </measure>
  </part>
</score-partwise>"""
    fixed_div, rep_div = audit_string_bowings(xml_div, auto_fix_dangling_arco=True)
    assert rep_div["p0_contradictions"] == 1
    assert rep_div["arco_auto_inserted"] == 1
    assert rep_div["issues"][0]["measure_number"] == "1"
    assert "from m.0" in rep_div["issues"][0]["detail"]
    m1_children = [c for c in etree.fromstring(fixed_div).findall("./part/measure")[1] if isinstance(c.tag, str)]
    # Inserted <direction>arco</direction> MUST precede the chord head (index 0) and include <staff>1</staff>
    assert m1_children[0].tag == "direction"
    assert m1_children[0].findtext("./direction-type/words") == "arco"
    assert m1_children[0].findtext("./staff") == "1"
    assert m1_children[1].tag == "note" and m1_children[1].find("chord") is None

    # V096-08: Unmarked M1 (100 BPM) -> M2 Presto 180 BPM triggers sudden_tempo_shift; P2 numeric beats P1 word
    xml_tempo = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Flute</part-name></score-part>
    <score-part id="P2"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="2">
      <direction><direction-type><words>Allegro</words></direction-type></direction>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
  <part id="P2">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="2">
      <direction><direction-type><words>Presto</words></direction-type><sound tempo="180"/></direction>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    rt_t = analyze_conductor_roadmap(xml_tempo)
    assert rt_t["initial_bpm"] == 100.0
    assert any(h["type"] == "sudden_tempo_shift" and "180" in h["detail"] for h in rt_t["hazards"])

    # V096-09b: 1st/2nd volta ending skips 1st ending on repeat pass (2 bars + 1st=1 bar + 2nd=1 bar @ 60 BPM = 24s, NOT 28s)
    xml_volta = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><sound tempo="60"/></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="2"><note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="3">
      <barline location="left"><ending number="1" type="start"/></barline>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
      <barline location="right"><ending number="1" type="stop"/><repeat direction="backward" times="2"/></barline>
    </measure>
    <measure number="4">
      <barline location="left"><ending number="2" type="start"/></barline>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
      <barline location="right"><ending number="2" type="discontinue"/></barline>
    </measure>
  </part>
</score-partwise>"""
    rt_v = analyze_conductor_roadmap(xml_volta)
    assert abs(rt_v["estimated_duration_sec"] - 24.0) < 0.05

    # V096-09c: D.C. al Fine expands 3 bars @ 60 BPM (12s) + bars 1..2 (8s) = 20s!
    xml_dc = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><sound tempo="60"/></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="2"><direction><sound fine="yes"/></direction>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="3"><direction><sound dacapo="yes"/></direction>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    rt_dc = analyze_conductor_roadmap(xml_dc)
    assert abs(rt_dc["estimated_duration_sec"] - 20.0) < 0.05


def test_v096_round2_audit_regressions():
    """Regression suite for R2-01 (D.S. al Coda), R2-02 (3-volta & Minuet D.C. Fine in 2nd ending), R2-03 ('open G string')."""
    # R2-01: D.S. al Coda with visual <coda/> at jump bar (M2) and Coda section (M5) — must NOT loop!
    xml_ds_coda = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><sound tempo="60"/></direction>
      <direction><direction-type><segno/></direction-type></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="2">
      <direction><direction-type><words>To Coda</words></direction-type></direction>
      <direction><direction-type><coda/></direction-type></direction>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="3"><note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="4">
      <direction><direction-type><words>D.S. al Coda</words></direction-type></direction>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="5">
      <direction><direction-type><coda/></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    rt_ds = analyze_conductor_roadmap(xml_ds_coda)
    # Pass 1: M1..M4 (16s), D.S.->M1..M2 (8s), To Coda->M5 (4s) = 28s!
    assert abs(rt_ds["estimated_duration_sec"] - 28.0) < 0.05
    m4_ms = [m for m in rt_ds["milestones"] if m["measure_number"] == "4"][0]
    assert "To Coda" not in m4_ms["notes"]

    # R2-02a: 3-volta repeat (body 1 bar=2s + E1=2s, body+E2=4s, body+E3=4s... wait @ 60BPM 4/4 = 4s/bar, 2/4 = 2s/bar)
    xml_3v = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>2</beats><beat-type>4</beat-type></time></attributes>
      <direction><sound tempo="60"/></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note></measure>
    <measure number="2"><note><pitch><step>D</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note></measure>
    <measure number="3">
      <barline location="left"><ending number="1" type="start"/></barline>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
      <barline location="right"><ending number="1" type="stop"/><repeat direction="backward" times="2"/></barline></measure>
    <measure number="4">
      <barline location="left"><ending number="2" type="start"/></barline>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
      <barline location="right"><ending number="2" type="stop"/><repeat direction="backward" times="2"/></barline></measure>
    <measure number="5">
      <barline location="left"><ending number="3" type="start"/></barline>
      <direction><direction-type><rehearsal>C</rehearsal></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><type>half</type></note>
      <barline location="right"><ending number="3" type="discontinue"/></barline></measure>
  </part>
</score-partwise>"""
    rt_3v = analyze_conductor_roadmap(xml_3v)
    # 2s/bar: Pass1 M1,M2,M3 (6s) + Pass2 M1,M2,M4 (6s) + Pass3 M1,M2 (4s) -> Reh C at 16s + M5 (2s) = 18s!
    assert abs(rt_3v["rehearsal_index"][0]["time_sec"] - 16.0) < 0.05
    assert abs(rt_3v["estimated_duration_sec"] - 18.0) < 0.05

    # R2-02b: Minuet D.C. al Fine with Fine in 2nd ending (senza ripetizione skips 1st ending -> hits Fine!)
    xml_minuet = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><sound tempo="60"/></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="2">
      <barline location="left"><ending number="1" type="start"/></barline>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
      <barline location="right"><ending number="1" type="stop"/><repeat direction="backward" times="2"/></barline></measure>
    <measure number="3">
      <barline location="left"><ending number="2" type="start"/></barline>
      <direction><sound fine="yes"/></direction>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note>
      <barline location="right"><ending number="2" type="discontinue"/></barline></measure>
    <measure number="4">
      <direction><sound dacapo="yes"/></direction>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    rt_min = analyze_conductor_roadmap(xml_minuet)
    # Pass1: M1,M2 (8s) + Pass2: M1,M3 (8s) + Trio M4 (4s) + D.C. M1,M3[Fine] (8s) = 28s!
    assert abs(rt_min["estimated_duration_sec"] - 28.0) < 0.05

    # R2-03: "open G string" while in con sord. must NOT clear is_muted / suppress dangling_mute!
    bars = [
        '<measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
        '<direction><direction-type><words>con sord.</words></direction-type></direction>'
        '<note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note></measure>',
        '<measure number="2"><direction><direction-type><words>open G string</words></direction-type></direction>'
        '<note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note></measure>',
    ]
    for m in range(3, 12):
        bars.append(f'<measure number="{m}"><note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note></measure>')
    xml_open = (
        '<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0">'
        '<part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>'
        f'<part id="P1">{"".join(bars)}</part></score-partwise>'
    ).encode("utf-8")
    _, rep_open = audit_string_bowings(xml_open)
    assert any(i["type"] == "dangling_mute" for i in rep_open["issues"])



