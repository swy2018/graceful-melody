"""Comprehensive unit tests for v0.9.5 Berlin-Philharmonic Conductor & Principal Librarian Suite."""

from __future__ import annotations

import json

import fitz
import pytest
from lxml import etree

from symscore.orchestra_librarian import inspect_rehearsal_layer, strip_rehearsal_layer
from symscore.orchestra_v095 import (
    BOWING_TEMPLATE_SCHEMA,
    analyze_percussion_assignment,
    apply_orchestral_notation_hygiene,
    build_percussion_assignment_pdf,
    export_bowing_template,
    import_bowing_template,
)


def _sample_hygiene_xml() -> bytes:
    """Multi-scenario score testing next-bar, cross-octave, post-mod, tie exclusion, <backup>, wedges & dynamics."""
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Hygiene Symphony No. 5</work-title></work>
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <key><fifths>1</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <direction placement="below">
        <direction-type><dynamics><f/></dynamics></direction-type>
        <sound dynamics="100"/>
      </direction>
      <direction placement="below">
        <direction-type><dynamics><f/></dynamics></direction-type>
        <sound dynamics="98"/>
      </direction>
      <direction placement="below">
        <direction-type><dynamics><sfz/></dynamics></direction-type>
      </direction>
      <direction placement="below">
        <direction-type><dynamics><sfz/></dynamics></direction-type>
      </direction>
      <direction placement="below">
        <direction-type><wedge type="crescendo"/></direction-type>
      </direction>
      <!-- Beat 1: C#5 altered away from G-major key -->
      <note>
        <pitch><step>C</step><alter>1</alter><octave>5</octave></pitch>
        <duration>1</duration><voice>1</voice><type>quarter</type><accidental>sharp</accidental><stem>down</stem>
      </note>
      <!-- Beat 2: C4 in lower octave (cross-octave courtesy expected!) -->
      <note>
        <pitch><step>C</step><octave>4</octave></pitch>
        <duration>1</duration><voice>1</voice><type>quarter</type><stem>up</stem>
      </note>
      <!-- Beat 3: G#4 tied across barline into bar 2 -->
      <note>
        <pitch><step>G</step><alter>1</alter><octave>4</octave></pitch>
        <duration>2</duration><tie type="start"/><voice>1</voice><type>half</type><accidental>sharp</accidental><stem>up</stem>
      </note>
      <!-- Backup to beat 1 for Voice 2: G4 natural occurs BEFORE Voice 1's G#4 on beat 3! -->
      <backup><duration>4</duration></backup>
      <note>
        <pitch><step>G</step><octave>4</octave></pitch>
        <duration>2</duration><voice>2</voice><type>half</type><stem>down</stem>
      </note>
      <note><rest/><duration>2</duration><voice>2</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <!-- Modulation from G major (1 sharp) to C major (0 sharps) -->
      <attributes>
        <key><fifths>0</fifths></key>
      </attributes>
      <!-- Unclosed crescendo above -> new diminuendo starts without stop! -->
      <direction placement="below">
        <direction-type><wedge type="diminuendo"/></direction-type>
      </direction>
      <!-- Beat 1: tied continuation of G#4 -> MUST NOT receive courtesy accidental! -->
      <note>
        <pitch><step>G</step><alter>1</alter><octave>4</octave></pitch>
        <duration>1</duration><tie type="stop"/><voice>1</voice><type>quarter</type><stem>up</stem>
      </note>
      <!-- Beat 2: C5 natural returning after bar 1 C#5 -> next-bar courtesy! -->
      <note>
        <pitch><step>C</step><octave>5</octave></pitch>
        <duration>1</duration><voice>1</voice><type>quarter</type><stem>down</stem>
      </note>
      <!-- Beat 3: F4 natural after G-major -> C-major modulation -> post-modulation courtesy! -->
      <note>
        <pitch><step>F</step><octave>4</octave></pitch>
        <duration>2</duration><voice>1</voice><type>half</type><stem>up</stem>
      </note>
      <barline location="right"><bar-style>light-heavy</bar-style></barline>
    </measure>
  </part>
</score-partwise>
"""


def test_hygiene_courtesy_wedges_and_dynamics():
    cleaned, rep = apply_orchestral_notation_hygiene(_sample_hygiene_xml(), cautionary_style="parentheses")

    assert rep["courtesy_cross_octave"] == 1  # C4 in m.1 after C#5
    assert rep["courtesy_next_bar"] == 1      # C5 in m.2 after C#5 in m.1
    assert rep["courtesy_post_modulation"] == 1  # F4 in m.2 after G-maj -> C-maj
    assert rep["courtesy_added"] == 3
    assert rep["wedges_closed"] == 2          # 1 before diminuendo + 1 at end of part before right barline
    assert rep["duplicate_dynamics_removed"] == 1  # 2nd <f/> removed, <sfz/> pair preserved!

    root = etree.fromstring(cleaned)
    m1 = root.findall("./part/measure")[0]
    m2 = root.findall("./part/measure")[1]

    # Verify Voice 2 beat 1 G4 did NOT falsely get a courtesy accidental despite Voice 1 beat 3 G#4
    v2_notes = [n for n in m1.findall("./note") if (n.findtext("voice") or "") == "2" and n.find("pitch") is not None]
    assert len(v2_notes) == 1
    assert v2_notes[0].find("./accidental") is None

    # Verify C4 in m1 got cautionary parenthesized natural strictly BEFORE <stem>
    c4 = [n for n in m1.findall("./note") if n.findtext("./pitch/step") == "C" and n.findtext("./pitch/octave") == "4"][0]
    acc_c4 = c4.find("./accidental")
    assert acc_c4 is not None
    assert acc_c4.text == "natural"
    assert acc_c4.get("cautionary") == "yes"
    assert acc_c4.get("parentheses") == "yes"
    tags_c4 = [c.tag for c in c4]
    assert tags_c4.index("accidental") < tags_c4.index("stem")

    # Verify tied G#4 continuation in m2 received NO accidental
    m2_notes = m2.findall("./note")
    assert m2_notes[0].find("./accidental") is None
    # Verify C5 & F4 in m2 received cautionary naturals
    assert m2_notes[1].findtext("./accidental") == "natural"
    assert m2_notes[2].findtext("./accidental") == "natural"

    # Verify <sound dynamics="98"/> was hoisted rather than dropped when 2nd <f/> was stripped
    sounds = [float(s.get("dynamics")) for s in m1.findall(".//sound[@dynamics]")]
    assert 100.0 in sounds and 98.0 in sounds
    # Verify both <sfz/> dynamics survived intact
    assert len(m1.findall(".//dynamics/sfz")) == 2
    assert len(m1.findall(".//dynamics/f")) == 1

    # Verify final wedge stop was inserted strictly BEFORE right barline
    m2_children = list(m2)
    stop_wedges = [el for el in m2_children if el.tag == "direction" and el.find("./direction-type/wedge[@type='stop']") is not None]
    assert len(stop_wedges) == 2
    barline_idx = next(i for i, el in enumerate(m2_children) if el.tag == "barline")
    assert m2_children.index(stop_wedges[-1]) < barline_idx

    # Idempotency check: second run adds 0 fixes
    _, rep2 = apply_orchestral_notation_hygiene(cleaned, cautionary_style="parentheses")
    assert rep2["total_fixes"] == 0


def _bowing_source_xml() -> bytes:
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Brahms Symphony No. 1</work-title></work>
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Cello</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction placement="above"><direction-type><words>pizz.</words></direction-type></direction>
      <note>
        <pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type>
        <notations>
          <slur type="start" number="1" placement="above"/>
          <technical><down-bow/><fingering>2</fingering><string>3</string></technical>
          <articulations><accent/></articulations>
        </notations>
      </note>
      <note>
        <pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type>
        <notations>
          <slur type="stop" number="1"/>
          <technical><up-bow/></technical>
          <articulations><staccato/></articulations>
        </notations>
      </note>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction placement="above"><direction-type><words>con sord.</words></direction-type></direction>
      <note>
        <pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type>
        <notations><technical><down-bow/></technical></notations>
      </note>
    </measure>
  </part>
</score-partwise>
"""


def _bowing_clean_target_xml() -> bytes:
    """Clean Urtext target with DIFFERENT part IDs and alternate section names (First Violin / Violoncello)."""
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Brahms Symphony No. 1 (Urtext)</work-title></work>
  <part-list>
    <score-part id="P9"><part-name>First Violin</part-name></score-part>
    <score-part id="P10"><part-name>Violoncello</part-name></score-part>
  </part-list>
  <part id="P9">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
  <part id="P10">
    <measure number="1">
      <attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>
"""


def test_bowing_template_export_import_and_rehearsal_strip():
    pkg = export_bowing_template(
        _bowing_source_xml(),
        edition_name="Petrenko 2026",
        conductor="Kirill Petrenko",
        concertmaster="Noah Bendix-Balgley",
    )
    assert pkg["schema"] == BOWING_TEMPLATE_SCHEMA
    assert pkg["section_count"] == 2
    assert pkg["counts"]["bowings"] == 3
    assert pkg["counts"]["articulations"] == 2
    assert pkg["counts"]["fingerings"] == 2  # fingering + string
    assert pkg["counts"]["slurs"] == 1
    assert pkg["counts"]["directives"] == 2

    applied_xml, rep = import_bowing_template(
        _bowing_clean_target_xml(),
        pkg,
        overwrite_existing=False,
        tag_as_rehearsal_layer=True,
    )
    assert len(rep["matched_parts"]) == 2
    assert rep["unmatched_template_parts"] == []
    assert rep["coverage_pct"] == 100.0
    assert rep["applied_bowings"] == 3
    assert rep["applied_articulations"] == 2
    assert rep["applied_fingerings"] == 2
    assert rep["applied_slurs"] == 1
    assert rep["applied_directives"] == 2

    # Check non-destructive XSD-valid container rehearsal-layer tagging (9 containers holding 10 marks) & Urtext stripping!
    insp = inspect_rehearsal_layer(applied_xml)
    assert insp["total_rehearsal_layer_items"] == 9
    assert inspect_rehearsal_layer(applied_xml, pencil_color=None)["total_rehearsal_layer_items"] == 9
    stripped_xml, srep = strip_rehearsal_layer(applied_xml)
    assert srep["removed_rehearsal_layer_items"] == 9
    root_stripped = etree.fromstring(stripped_xml)
    assert root_stripped.find(".//down-bow") is None
    assert root_stripped.find(".//up-bow") is None

    # Re-applying with overwrite_existing=False skips all existing marks
    _, rep_dup = import_bowing_template(applied_xml, pkg, overwrite_existing=False)
    assert rep_dup["total_applied"] == 0
    assert rep_dup["skipped_existing"] == rep["total_attempted"]

    with pytest.raises(ValueError):
        import_bowing_template(_bowing_clean_target_xml(), {"schema": "bad/v0", "sections": []})


def _percussion_symphony_xml() -> bytes:
    """Orchestral score with Timpani (5 distinct pitches forcing a tight retuning!) + 3 Percussion parts."""
    def _bar(n: int, pitch: tuple[str, int] | None = None, unpitched: bool = False) -> str:
        if pitch is not None:
            step, octv = pitch
            body = f"<note><pitch><step>{step}</step><octave>{octv}</octave></pitch><duration>4</duration><type>whole</type></note>"
        elif unpitched:
            body = "<note><unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched><duration>4</duration><type>whole</type></note>"
        else:
            body = "<note><rest/><duration>4</duration><type>whole</type></note>"
        attr = "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>" if n == 1 else ""
        return f'<measure number="{n}">{attr}{body}</measure>'

    # Timpani plays G2(m1), A2(m2), C3(m3), D3(m4), F3(m5 -> 0 rest bars -> TIGHT retuning!)
    timp_pitches = {1: ("G", 2), 2: ("A", 2), 3: ("C", 3), 4: ("D", 3), 5: ("F", 3)}
    timp_ms = "".join(_bar(m, pitch=timp_pitches.get(m)) for m in range(1, 21))

    # Snare: active m1-4 and m16-18
    snare_bars = {1, 2, 3, 4, 16, 17, 18}
    snare_ms = "".join(_bar(m, unpitched=(m in snare_bars)) for m in range(1, 21))

    # Bass Drum: active m3-10 (collides with Snare on m3-4, collides with Triangle on m9-10!)
    bd_bars = {3, 4, 5, 6, 7, 8, 9, 10}
    bd_ms = "".join(_bar(m, unpitched=(m in bd_bars)) for m in range(1, 21))

    # Triangle: active m9-12 (4 rest bars after Snare ends at m4 -> Player 1 can take Snare -> Triangle -> Snare!)
    tri_bars = {9, 10, 11, 12}
    tri_ms = "".join(_bar(m, unpitched=(m in tri_bars)) for m in range(1, 21))

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Mahler Percussion Test Symphony</work-title></work>
  <part-list>
    <score-part id="P1"><part-name>Timpani</part-name></score-part>
    <score-part id="P2"><part-name>Snare Drum</part-name></score-part>
    <score-part id="P3"><part-name>Bass Drum</part-name></score-part>
    <score-part id="P4"><part-name>Triangle</part-name></score-part>
  </part-list>
  <part id="P1">{timp_ms}</part>
  <part id="P2">{snare_ms}</part>
  <part id="P3">{bd_ms}</part>
  <part id="P4">{tri_ms}</part>
</score-partwise>
""".encode("utf-8")


def test_percussion_assignment_and_pdf():
    rep = analyze_percussion_assignment(_percussion_symphony_xml(), min_changeover_bars=2, merge_gap_bars=2)
    assert rep["timpani_players"] == 1
    assert rep["min_percussion_players"] == 2  # Provably optimal: P1={Snare, Triangle}, P2={Bass Drum}
    assert rep["total_players_incl_timpani"] == 3
    assert rep["timpani"][0]["distinct_pitches"] == ["G2", "A2", "C3", "D3", "F3"]
    assert rep["timpani"][0]["min_drums_required"] == 4
    assert rep["tight_retuning_count"] == 1
    assert rep["timpani"][0]["retuning_events"][0]["measure"] == 5
    assert rep["timpani"][0]["retuning_events"][0]["tight"] is True

    # Two simultaneous collisions: Snare+BD (m.3-4) and BD+Triangle (m.9-10)
    assert len(rep["simultaneous_collisions"]) == 2
    pairs = {(c["instrument_a"], c["instrument_b"]) for c in rep["simultaneous_collisions"]}
    assert ("Snare Drum", "Bass Drum") in pairs
    assert ("Bass Drum", "Triangle") in pairs

    pdf_bytes = build_percussion_assignment_pdf(rep)
    assert pdf_bytes.startswith(b"%PDF-")
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        assert len(doc) >= 1
        txt = "\n".join(p.get_text("text") for p in doc)
        assert "PERCUSSION & TIMPANI STAGE ASSIGNMENT SHEET" in txt
        assert "Percussion 1" in txt
        assert "Percussion 2" in txt
        assert "G2, A2, C3, D3, F3" in txt
        assert "[TIGHT!]" in txt
    finally:
        doc.close()


def test_v095_fastapi_endpoints():
    from fastapi.testclient import TestClient
    from symscore.web.app import app

    client = TestClient(app)
    xml_hyg = _sample_hygiene_xml()
    xml_bow_src = _bowing_source_xml()
    xml_bow_tgt = _bowing_clean_target_xml()
    xml_perc = _percussion_symphony_xml()

    # 1. /api/score/notation-hygiene
    r1 = client.post(
        "/api/score/notation-hygiene",
        files={"file": ("hyg.musicxml", xml_hyg, "application/xml")},
        data={"cautionary_style": "parentheses"},
    )
    assert r1.status_code == 200, r1.text
    j1 = r1.json()
    assert j1["meta"]["courtesy_added"] == 3
    assert j1["meta"]["wedges_closed"] == 2
    assert j1["download_url"].startswith("/api/jobs/")
    # Invalid cautionary style -> 400
    assert client.post(
        "/api/score/notation-hygiene",
        files={"file": ("hyg.musicxml", xml_hyg, "application/xml")},
        data={"cautionary_style": "invalid"},
    ).status_code == 400

    # 2. /api/score/bowing-template/export -> download -> /api/score/bowing-template/import
    r2 = client.post(
        "/api/score/bowing-template/export",
        files={"file": ("brahms.musicxml", xml_bow_src, "application/xml")},
        data={"edition_name": "Berlin 2026", "conductor": "Petrenko"},
    )
    assert r2.status_code == 200, r2.text
    j2 = r2.json()
    assert j2["meta"]["counts"]["total"] == 10
    dl2 = client.get(j2["download_url"])
    assert dl2.status_code == 200

    r3 = client.post(
        "/api/score/bowing-template/import",
        files={
            "file": ("urtext.musicxml", xml_bow_tgt, "application/xml"),
            "template_file": ("brahms.gmbow.json", dl2.content, "application/json"),
        },
        data={"overwrite_existing": "false", "tag_as_rehearsal_layer": "true"},
    )
    assert r3.status_code == 200, r3.text
    j3 = r3.json()
    assert j3["meta"]["coverage_pct"] == 100.0
    assert j3["meta"]["total_applied"] == 10

    # Corrupt JSON -> 400
    assert client.post(
        "/api/score/bowing-template/import",
        files={
            "file": ("urtext.musicxml", xml_bow_tgt, "application/xml"),
            "template_file": ("bad.json", b"{not-json", "application/json"),
        },
    ).status_code == 400

    # 3. /api/score/percussion-plan & /api/score/percussion-plan-pdf
    r4 = client.post(
        "/api/score/percussion-plan",
        files={"file": ("perc.musicxml", xml_perc, "application/xml")},
        data={"min_changeover_bars": "2", "merge_gap_bars": "2"},
    )
    assert r4.status_code == 200, r4.text
    assert r4.json()["min_percussion_players"] == 2
    assert r4.json()["tight_retuning_count"] == 1

    r5 = client.post(
        "/api/score/percussion-plan-pdf",
        files={"file": ("perc.musicxml", xml_perc, "application/xml")},
        data={"min_changeover_bars": "2"},
    )
    assert r5.status_code == 200, r5.text
    dl5 = client.get(r5.json()["download_url"])
    assert dl5.status_code == 200 and dl5.content.startswith(b"%PDF-")

    # 4. /api/score/batch-process with notation_hygiene
    r6 = client.post(
        "/api/score/batch-process",
        files=[("files", ("hyg1.musicxml", xml_hyg, "application/xml"))],
        data={"task": "notation_hygiene"},
    )
    assert r6.status_code == 200, r6.text
    assert r6.json()["succeeded"] == 1

    # B02: Malformed JSON field types (int note_marks, list bar, invalid <string>) MUST return 400 (never 500!)
    for bad_payload in (
        {"schema": BOWING_TEMPLATE_SCHEMA, "sections": [{"part_name": "First Violin", "note_marks": 123}]},
        {"schema": BOWING_TEMPLATE_SCHEMA, "sections": [{"part_name": "First Violin", "note_marks": [{"bar": [1], "bowings": ["down-bow"]}]}]},
        {"schema": BOWING_TEMPLATE_SCHEMA, "sections": [{"part_name": "First Violin", "note_marks": [{"bar": 1, "strings": ["G-string"]}]}]},
    ):
        r_bad = client.post(
            "/api/score/bowing-template/import",
            files={
                "file": ("urtext.musicxml", xml_bow_tgt, "application/xml"),
                "template_file": ("bad.gmbow.json", json.dumps(bad_payload).encode("utf-8"), "application/json"),
            },
        )
        assert r_bad.status_code == 400, f"Expected 400 for {bad_payload}, got {r_bad.status_code}"


def test_v095_b01_to_b14_regression_guards():
    """Targeted regression tests verifying every P0/P1/P2 blind-audit fix (B01-B14)."""
    # B01 + B03 + B04 + B05 + B06: XSD-valid rehearsal containers (NO id on leaf tags!),
    # strip_rehearsal_layer(pencil_color=None) works purely by container ID,
    # footnote/level order preserved, multi-block export, mutual excl up/down-bow,
    # reversed slur rejected, and beat-accurate directive onset_q & order!
    src = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction placement="above"><direction-type><words>pizz.</words></direction-type></direction>
      <note>
        <pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type>
        <notations>
          <footnote>Ed. note</footnote>
          <technical><down-bow/></technical>
          <technical id="gm-reh-9"><fingering>3</fingering><string>2</string></technical>
          <articulations id="gm-reh-10"><staccato/></articulations>
        </notations>
      </note>
      <direction placement="above"><direction-type><words>arco</words></direction-type></direction>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    pkg = export_bowing_template(src)
    # B04: sibling gm-reh-* technical & articulations blocks MUST be captured on export!
    nm0 = pkg["sections"][0]["note_marks"][0]
    assert nm0["bowings"] == ["down-bow"]
    assert nm0["fingerings"] == ["3"]
    assert nm0["strings"] == ["2"]
    assert nm0["articulations"] == ["staccato"]
    dirs = pkg["sections"][0]["directives"]
    assert [d["text"] for d in dirs] == ["pizz.", "arco"]
    assert dirs[0]["onset_q"] == "0" and dirs[1]["onset_q"] == "2"

    # Inject a reversed slur to verify B05 rejects it cleanly
    pkg["sections"][0]["slurs"].append(
        {"start_bar": 1, "start_onset_q": "2", "end_bar": 1, "end_onset_q": "0", "start_voice": "1", "end_voice": "1", "start_staff": "1", "end_staff": "1"}
    )

    tgt = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <note>
        <pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type>
        <notations><footnote>Keep first</footnote></notations>
      </note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
    </measure>
  </part>
</score-partwise>"""
    out_xml, rep = import_bowing_template(tgt, pkg, overwrite_existing=False, tag_as_rehearsal_layer=True)
    assert rep["applied_slurs"] == 0 and rep["skipped_unmatched_beats"] == 1  # reversed slur rejected
    rt = etree.fromstring(out_xml)
    # B01: NO leaf element has id="gm-reh-*"; ONLY container tags (<technical>, <articulations>, <direction>)!
    for leaf_tag in ("down-bow", "up-bow", "fingering", "string", "staccato", "words"):
        for el in rt.findall(f".//{leaf_tag}"):
            assert el.get("id") is None, f"Leaf <{leaf_tag}> must NOT have id attribute!"
    assert rt.find(".//technical[@id]") is not None
    assert rt.find(".//articulations[@id]") is not None
    assert len(rt.findall(".//direction[@id]")) == 2
    # B03: <footnote> remains strictly BEFORE <technical>/<articulations>
    nt_tags = [c.tag for c in rt.find(".//note/notations")]
    assert nt_tags[0] == "footnote"
    # B06: pizz. before note 1 (beat 0), arco between note 1 & note 2 (beat 2) in exact order!
    m1_tags_text = [(c.tag, c.findtext("./direction-type/words")) for c in rt.find("./part/measure") if c.tag in ("direction", "note")]
    assert m1_tags_text == [("direction", "pizz."), ("note", None), ("direction", "arco"), ("note", None)]
    # B01: strip_rehearsal_layer(pencil_color=None) removes ALL imported marks purely by container ID!
    insp_id_only = inspect_rehearsal_layer(out_xml, pencil_color=None)
    assert insp_id_only["total_rehearsal_layer_items"] == 4  # 1 technical + 1 articulations + 2 directions
    stripped, srep = strip_rehearsal_layer(out_xml, pencil_color=None)
    assert srep["removed_rehearsal_layer_items"] == 4
    assert etree.fromstring(stripped).find(".//down-bow") is None

    # B05: up-bow vs down-bow mutual exclusion
    pkg_up = {"schema": BOWING_TEMPLATE_SCHEMA, "sections": [{"part_name": "Violin I", "note_marks": [{"bar": 1, "onset_q": "0", "bowings": ["up-bow"]}]}]}
    out_excl, rep_excl = import_bowing_template(out_xml, pkg_up, overwrite_existing=False, tag_as_rehearsal_layer=True)
    assert rep_excl["applied_bowings"] == 0 and rep_excl["skipped_existing"] == 1
    assert etree.fromstring(out_excl).find(".//up-bow") is None

    # B13: Exact normalized name matches BEFORE role (Piccolo vs Flute; reordered 二胡/琵琶 never swap!)
    cjk_pkg = {
        "schema": BOWING_TEMPLATE_SCHEMA,
        "sections": [
            {"role": "part_1", "part_name": "二胡", "part_id": "P1", "note_marks": [{"bar": 1, "onset_q": "0", "bowings": ["down-bow"]}]},
            {"role": "part_2", "part_name": "琵琶", "part_id": "P2", "note_marks": [{"bar": 1, "onset_q": "0", "bowings": ["up-bow"]}]},
        ],
    }
    cjk_tgt = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>\xe7\x90\xb5\xe7\x90\xb6</part-name></score-part>
    <score-part id="P2"><part-name>\xe4\xba\x8c\xe8\x83\xa1</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure></part>
</score-partwise>"""
    cjk_out, cjk_rep = import_bowing_template(cjk_tgt, cjk_pkg, tag_as_rehearsal_layer=False)
    rt_cjk = etree.fromstring(cjk_out)
    assert rt_cjk.find("./part[@id='P1']//up-bow") is not None   # 琵琶 got up-bow
    assert rt_cjk.find("./part[@id='P2']//down-bow") is not None # 二胡 got down-bow
    # Unmatched template parts must NOT report 100% coverage
    _, unm_rep = import_bowing_template(cjk_tgt, {"schema": BOWING_TEMPLATE_SCHEMA, "sections": [{"role": "viola", "part_name": "Viola", "note_marks": [{"bar": 1, "onset_q": "0", "bowings": ["down-bow"]}]}]})
    assert unm_rep["coverage_pct"] == 0.0

    # B07 + B12: Same-onset chord cross-octave (F4 before F#5!), mid-bar <key>, right-barline & cresc. dynamic resets
    b07_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
      <direction><direction-type><dynamics><p/></dynamics></direction-type></direction>
      <direction><direction-type><words>cresc.</words></direction-type></direction>
      <!-- F4 natural BEFORE F#5 sharp at SAME onset (chord) -> F4 MUST still get cross-octave courtesy! -->
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <note><chord/><pitch><step>F</step><alter>1</alter><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>half</type><accidental>sharp</accidental></note>
      <direction><direction-type><dynamics><p/></dynamics></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>half</type></note>
      <barline location="right"><repeat direction="backward"/></barline>
    </measure>
    <measure number="2">
      <!-- Dynamic <p/> after right-barline repeat MUST NOT be deleted! -->
      <direction><direction-type><dynamics><p/></dynamics></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    b07_out, b07_rep = apply_orchestral_notation_hygiene(b07_xml)
    assert b07_rep["courtesy_cross_octave"] == 1  # F4 got courtesy natural despite appearing before F#5 in XML!
    assert b07_rep["duplicate_dynamics_removed"] == 0  # Neither post-cresc. <p/> nor post-repeat <p/> deleted!
    assert len(etree.fromstring(b07_out).findall(".//dynamics/p")) == 3

    # R2_03: "sub. p" matches dynamic reset regex without matching "subject"
    from symscore.orchestra_v095 import _DYNAMIC_WORDS_RESET_RE
    assert _DYNAMIC_WORDS_RESET_RE.search("sub. p") is not None
    assert _DYNAMIC_WORDS_RESET_RE.search("subject") is None

    # R2_02: multi-staff directive with staff="0" or non-ASCII "²" must NOT emit XSD-invalid <staff>
    ms_tgt = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><staves>2</staves></attributes>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type><staff>1</staff></note>
  </measure></part>
</score-partwise>"""
    ms_pkg = {
        "schema": BOWING_TEMPLATE_SCHEMA,
        "sections": [{"part_name": "Piano", "directives": [
            {"bar": 1, "onset_q": "0", "staff": "0", "text": "pizz."},
            {"bar": 1, "onset_q": "0", "staff": "²", "text": "arco"},
        ]}],
    }
    ms_out, _ = import_bowing_template(ms_tgt, ms_pkg, tag_as_rehearsal_layer=False)
    for d in etree.fromstring(ms_out).findall(".//direction"):
        assert d.find("staff") is None

    # B08: Sequential inline Timpani <transpose> must NOT retroactively shift bar 1!
    timp_tr = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Timpani</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions></attributes><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note></measure>
    <measure number="2"><attributes><transpose><chromatic>-2</chromatic></transpose></attributes><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><type>whole</type></note></measure>
  </part>
</score-partwise>"""
    tr_rep = analyze_percussion_assignment(timp_tr)
    assert tr_rep["timpani"][0]["distinct_pitches"] == ["Bb2", "C3"]

    # B09: Overflow-proof Percussion PDF (even with 35 long passages, NO text box exceeds 812pt A4 frame!)
    big_rep = {
        "work_title": "Mahler Symphony No. 6 — 打击乐大编制排兵压力测试",
        "min_changeover_bars": 2,
        "timpani_players": 1,
        "min_percussion_players": 4,
        "total_players_incl_timpani": 5,
        "timpani": [{"part_name": "定音鼓 Timpani", "min_drums_required": 4, "distinct_pitches": ["G2", "C3", "D3", "F3", "Ab3"], "retuning_events": [{"measure": 10 + i, "from_pitch": "G2", "to_pitch": "Ab3", "rest_bars_available": 1, "tight": True} for i in range(10)]}],
        "player_roster": [
            {
                "player": f"Percussion {k}",
                "instruments": [f"大军鼓 Snare {k}", f"大钹 Cymbals {k}", f"三角铁 Triangle {k}"],
                "passages": [{"instrument": f"大军鼓 Snare {k}", "start_bar": 1 + j * 8, "end_bar": 5 + j * 8} for j in range(18)],
            }
            for k in range(1, 5)
        ],
        "simultaneous_collisions": [{"instrument_a": "Snare", "instrument_b": "Bass Drum", "first_measure": 3, "collision_bars": 4}],
        "changeover_alerts": [{"player": "Percussion 1", "from_instrument": "Snare", "to_instrument": "Triangle", "from_bar": 8, "to_bar": 11, "rest_bars": 2}],
    }
    big_pdf = build_percussion_assignment_pdf(big_rep)
    doc = fitz.open(stream=big_pdf, filetype="pdf")
    try:
        assert len(doc) >= 2  # Properly paginated onto continuation pages!
        for pg_i, pg in enumerate(doc):
            for blk in pg.get_text("blocks"):
                assert blk[3] <= 812.0, f"PDF page {pg_i + 1} text overflowed border: y1={blk[3]:.1f}"
    finally:
        doc.close()


