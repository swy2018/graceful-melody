"""v1.0.0-beta8 Berlin Philharmonic Native Librarian UX & Publishing Parity Suite.

Closes all Codex Round-1 findings (B8-01..B8-11):
  - Real offscreen Qt6/PySide6 QML loading of production `GracefulMelodyMode2LibrarianPanel.qml` and
    `GracefulMelodyOmrComparePane.qml` with real `QVariantMap`/`QVariantList` bindings (verifying
    Qt6 `Array.isArray === false` safe stand rendering, TACET badges, surgical reprint filter args,
    content-fingerprint invalidation, bowing/rehearsal mutual exclusion, readiness strippable vs
    non-uncertain split, and `stripOmrUncertainBtn` sibling parent & enabled state after bar edits).
  - Strict rejection of any unmatched seat key in `part_filter_seat_keys` (HTTP 400).
  - Exact P0 pitch-mismatch errata verification (`p0 == 1`, `pitch`, `C5`/`E5` in Markdown report).
  - Independent 4-way `(require_same_duration, overwrite_existing)` bowing matrix + slur `placement`,
    `line-type`, and intermediate `continue` preservation on `overwrite_existing=True`.
  - Backend readiness `strippable_omr_uncertain_count` vs `non_uncertain_omr_checks_count` split.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from symscore.ops import parse_musicxml
from symscore.orchestra_v094 import audit_preconcert_readiness
from symscore.web.app import app

REPO_ROOT = Path(__file__).resolve().parents[1]
_XSD_CACHE: etree.XMLSchema | None = None


def _assert_xsd(xml_bytes: bytes, label: str = "") -> None:
    global _XSD_CACHE
    if _XSD_CACHE is None:
        schema_dir = REPO_ROOT / "src" / "symscore" / "schema"
        xsd_path = schema_dir / "musicxml.xsd"
        assert xsd_path.is_file(), f"Missing MusicXML 4.0 XSD: {xsd_path}"

        class _LocalResolver(etree.Resolver):
            def resolve(self, url, id, context):  # noqa: ANN001, A002
                cand = schema_dir / Path(url.split("/")[-1]).name
                return self.resolve_filename(str(cand), context) if cand.is_file() else None

        parser = etree.XMLParser()
        parser.resolvers.add(_LocalResolver())
        _XSD_CACHE = etree.XMLSchema(etree.parse(str(xsd_path), parser))
    doc = etree.fromstring(xml_bytes)
    assert _XSD_CACHE.validate(doc), f"{label} XSD 4.0 errors: {list(_XSD_CACHE.error_log)[:5]}"


def _mvt_xml(
    work_title: str,
    mvt_title: str,
    composer: str,
    parts: list[tuple[str, str]],
    rehearsal: str = "A",
) -> bytes:
    pl = "".join(f'<score-part id="{pid}"><part-name>{name}</part-name></score-part>' for pid, name in parts)
    pb = []
    for idx, (pid, _name) in enumerate(parts):
        reh = (
            f'<direction placement="above"><direction-type><rehearsal>{rehearsal}</rehearsal></direction-type></direction>'
            if idx == 0 and rehearsal
            else ""
        )
        pb.append(
            f'<part id="{pid}">'
            f'<measure number="1">'
            f'<attributes><divisions>1</divisions><key><fifths>0</fifths></key>'
            f'<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>'
            f'<direction><direction-type><words>Allegro</words></direction-type><sound tempo="120"/></direction>'
            f'{reh}'
            f'<note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>'
            f'</measure>'
            f'<measure number="2">'
            f'<note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>'
            f'</measure>'
            f'</part>'
        )
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<score-partwise version="4.0">'
        f'<work><work-title>{work_title}</work-title></work>'
        f'<movement-title>{mvt_title}</movement-title>'
        f'<identification><creator type="composer">{composer}</creator></identification>'
        f'<part-list>{pl}</part-list>'
        f'{"".join(pb)}'
        f'</score-partwise>'
    ).encode("utf-8")


def test_api_strip_omr_uncertain_preserves_sound_and_readiness_separates_non_uncertain_checks() -> None:
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Oboe 1</part-name></score-part>
    <score-part id="P2"><part-name>Violin I</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction placement="above">
        <direction-type><words>Allegro</words></direction-type>
        <direction-type><other-direction>GSCORE_UNCERTAIN:V=1:1:smudge</other-direction></direction-type>
        <sound tempo="112"/>
      </direction>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <direction><direction-type><other-direction>GSCORE_UNCERTAIN:torn%20corner</other-direction></direction-type></direction>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction placement="above"><direction-type><words>Allegro</words></direction-type><sound tempo="112"/></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""

    before = audit_preconcert_readiness(
        xml,
        extra_omr_uncertain=[{"kind": "slur", "bar": 1, "part_id": "P1", "detail": "slur mismatch"}],
    )
    assert before["unresolved_omr_uncertain_count"] == 3
    assert before["strippable_omr_uncertain_count"] == 2
    assert before["non_uncertain_omr_checks_count"] == 1
    assert before["grade"] == "BLOCKED"

    client = TestClient(app)
    resp = client.post(
        "/api/score/strip-omr-uncertain",
        files={"file": ("omr_scan.musicxml", xml, "application/xml")},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["meta"]["removed_uncertain_markers"] == 2
    assert payload["download_url"].startswith("/api/jobs/")

    dl = client.get(payload["download_url"])
    assert dl.status_code == 200
    cleaned = dl.content
    _assert_xsd(cleaned, "strip_omr_uncertain_api")
    root = parse_musicxml(cleaned)
    assert not any((od.text or "").startswith("GSCORE_UNCERTAIN:") for od in root.findall(".//other-direction"))
    p1_m1 = root.find("./part[@id='P1']/measure[@number='1']")
    assert p1_m1.find("./direction/sound[@tempo='112']") is not None
    assert any("Allegro" in (w.text or "") for w in p1_m1.findall("./direction/direction-type/words"))

    # B8-05: Non-uncertain checks (slur/disagreement/rhythm) MUST report strippable=0, non_uncertain=3!
    after_non_unc = audit_preconcert_readiness(
        cleaned,
        extra_omr_uncertain=[
            {"kind": "slur", "bar": 1, "part_id": "P1"},
            {"kind": "disagreement", "bar": 1, "part_id": "P2"},
            {"kind": "rhythm", "bar": 2, "part_id": "P1"},
        ],
    )
    assert after_non_unc["unresolved_omr_uncertain_count"] == 3
    assert after_non_unc["strippable_omr_uncertain_count"] == 0
    assert after_non_unc["non_uncertain_omr_checks_count"] == 3
    assert after_non_unc["grade"] == "BLOCKED"

    after_clean = audit_preconcert_readiness(cleaned)
    assert after_clean["unresolved_omr_uncertain_count"] == 0
    assert after_clean["strippable_omr_uncertain_count"] == 0
    assert after_clean["score"] > before["score"]

    bad = client.post(
        "/api/score/strip-omr-uncertain",
        files={"file": ("broken.musicxml", b"<not-valid-xml", "application/xml")},
    )
    assert bad.status_code == 400


def test_api_partbook_align_surgical_reprint_and_unmatched_seat_rejection() -> None:
    mvt1 = _mvt_xml(
        "Orig Title",
        "I. Allegro",
        "Orig Composer",
        [("P1", "Flute 1"), ("P2", "Trombone 1"), ("P3", "Violin I")],
        rehearsal="A",
    )
    mvt2 = _mvt_xml(
        "Orig Title",
        "II. Adagio",
        "Orig Composer",
        [("P1", "1. Flöte"), ("P2", "Violin I")],
        rehearsal="A",
    )

    client = TestClient(app)
    al = client.post(
        "/api/score/partbook-align",
        files=[
            ("files", ("01_mvt1.musicxml", mvt1, "application/xml")),
            ("files", ("02_mvt2.musicxml", mvt2, "application/xml")),
        ],
        data={"roster_preset": "classical_12_10_8_8_6"},
    )
    assert al.status_code == 200, al.text
    plan = al.json()
    assert plan["movement_count"] == 2
    assert plan["stand_count"] == 3
    assert plan["total_tacet_entries"] == 1
    tbn = next(s for s in plan["stands"] if s["cue"] == "Tbn.")
    vln = next(s for s in plan["stands"] if s["cue"] == "Vln.I")
    assert tbn["tacet_movements"] == [2]
    assert vln["tacet_movements"] == []

    # B8-02: Requesting ANY unmatched seat key alongside a valid seat key MUST fail loudly (HTTP 400)!
    partial_missing = client.post(
        "/api/score/partbook-publish-zip",
        files=[
            ("files", ("01_mvt1.musicxml", mvt1, "application/xml")),
            ("files", ("02_mvt2.musicxml", mvt2, "application/xml")),
        ],
        data={
            "preset": "b4",
            "roster_preset": "classical_12_10_8_8_6",
            "impose_booklets": "false",
            "engrave_pdf": "false",
            "part_filter_seat_keys": json.dumps([vln["seat_key"], "999_Oboe_99"]),
        },
    )
    assert partial_missing.status_code == 400, partial_missing.text
    assert "999_Oboe_99" in partial_missing.text

    # R2-03: Reject duplicate part_filter_seat_keys multipart fields, blank JSON items, non-string JSON items, and empty comma segments!
    dup_field = client.post(
        "/api/score/partbook-publish-zip",
        files=[
            ("files", ("01_mvt1.musicxml", mvt1, "application/xml")),
            ("files", ("02_mvt2.musicxml", mvt2, "application/xml")),
            ("part_filter_seat_keys", (None, vln["seat_key"])),
            ("part_filter_seat_keys", (None, tbn["seat_key"])),
        ],
        data={"preset": "b4", "roster_preset": "classical_12_10_8_8_6", "impose_booklets": "false", "engrave_pdf": "false"},
    )
    assert dup_field.status_code == 400, dup_field.text

    file_filter = client.post(
        "/api/score/partbook-publish-zip",
        files=[
            ("files", ("01_mvt1.musicxml", mvt1, "application/xml")),
            ("files", ("02_mvt2.musicxml", mvt2, "application/xml")),
            ("part_filter_seat_keys", ("keys.txt", vln["seat_key"].encode("utf-8"), "text/plain")),
        ],
        data={"preset": "b4", "roster_preset": "classical_12_10_8_8_6", "impose_booklets": "false", "engrave_pdf": "false"},
    )
    assert file_filter.status_code == 400, (file_filter.status_code, file_filter.text)

    for bad_filter in (
        "   ",
        json.dumps([vln["seat_key"], "  "]),
        json.dumps([123]),
        f"{vln['seat_key']},",
        f",{vln['seat_key']}",
        f"{vln['seat_key']},,{tbn['seat_key']}",
    ):
        bad_resp = client.post(
            "/api/score/partbook-publish-zip",
            files=[
                ("files", ("01_mvt1.musicxml", mvt1, "application/xml")),
                ("files", ("02_mvt2.musicxml", mvt2, "application/xml")),
            ],
            data={
                "preset": "b4",
                "roster_preset": "classical_12_10_8_8_6",
                "impose_booklets": "false",
                "engrave_pdf": "false",
                "part_filter_seat_keys": bad_filter,
            },
        )
        assert bad_resp.status_code == 400, (bad_filter, bad_resp.status_code, bad_resp.text)

    # Surgical reprint ONLY Violin I with custom title/composer & continuous rehearsal letters!
    pub = client.post(
        "/api/score/partbook-publish-zip",
        files=[
            ("files", ("01_mvt1.musicxml", mvt1, "application/xml")),
            ("files", ("02_mvt2.musicxml", mvt2, "application/xml")),
        ],
        data={
            "preset": "b4",
            "roster_preset": "classical_12_10_8_8_6",
            "work_title": "Symphony No. 9 (Gala Edition)",
            "composer": "Ludwig van Beethoven",
            "orchestra_name": "Berlin Philharmonic",
            "archive_code": "BPO-2026-09",
            "add_cue_notes": "false",
            "impose_booklets": "false",
            "engrave_pdf": "false",
            "continuous_rehearsals": "true",
            "part_filter_seat_keys": json.dumps([vln["seat_key"]]),
        },
    )
    assert pub.status_code == 200, pub.text
    pub_json = pub.json()
    assert pub_json["meta"]["stands_published"] == 1
    assert pub_json["meta"]["continuous_rehearsals"] is True
    assert pub_json["meta"]["work_title"] == "Symphony No. 9 (Gala Edition)"
    assert pub_json["meta"]["composer"] == "Ludwig van Beethoven"

    zdl = client.get(pub_json["download_url"])
    assert zdl.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zdl.content)) as zf:
        mxml_names = sorted(n for n in zf.namelist() if n.startswith("musicxml/") and n.endswith(".musicxml"))
        assert len(mxml_names) == 2, mxml_names
        assert all("Violin" in n for n in mxml_names), mxml_names
        m1_bytes = zf.read(mxml_names[0])
        m2_bytes = zf.read(mxml_names[1])
        _assert_xsd(m1_bytes, "reprint_vln_m1")
        _assert_xsd(m2_bytes, "reprint_vln_m2")
        r1 = [r.text for r in parse_musicxml(m1_bytes).findall(".//rehearsal")]
        r2 = [r.text for r in parse_musicxml(m2_bytes).findall(".//rehearsal")]
        assert r1 == ["A"] and r2 == ["B"], (r1, r2)


def test_api_errata_batch_exact_p0_pitch_and_four_way_bowing_plus_slur_attributes() -> None:
    # B8-10 + B8-11 + B8-07:
    # Violin I bar 1:
    #   beat 1 (half, dur=4): C5 with <up-bow/> + dashed below slur start
    #   beat 3 (half, dur=4): D5 with <up-bow/> + dashed below slur continue
    # Violin I bar 2:
    #   beat 1 (whole, dur=8): E5 with dashed below slur stop
    # Violin II bar 1:
    #   beat 1 (half, dur=4): E4 — SAME duration, HAS existing <down-bow/> (isolates overwrite_existing!) + solid above slur start
    #   beat 3 (quarter, dur=2): F4 — DIFFERENT duration, NO existing bowing (isolates require_same_duration!) + slur continue
    #   beat 4 (quarter, dur=2): G4
    # Violin II bar 2:
    #   beat 1 (whole, dur=8): A4 with slur stop
    score = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Violin II</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="1" placement="below" line-type="dashed"/><technical><up-bow/></technical></notations></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="continue" number="1" placement="below" line-type="dashed"/><technical><up-bow/></technical></notations></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><notations><slur type="stop" number="1" placement="below" line-type="dashed"/></notations></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="1" placement="above" line-type="solid"/><technical><down-bow/></technical></notations></note>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type><notations><slur type="continue" number="1" placement="above" line-type="solid"/></notations></note>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><notations><slur type="stop" number="1" placement="above" line-type="solid"/></notations></note>
    </measure>
  </part>
</score-partwise>"""

    bad_part = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><technical><up-bow/></technical></notations></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><technical><up-bow/></technical></notations></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""

    client = TestClient(app)

    # 1. Batch errata without reference_score -> HTTP 400
    no_ref = client.post(
        "/api/score/batch-process",
        files=[("files", ("vln1_part.musicxml", bad_part, "application/xml"))],
        data={"task": "errata_batch"},
    )
    assert no_ref.status_code == 400

    # 2. B8-10: Batch errata WITH reference_score MUST assert p0 == 1 & exact pitch mismatch (C5 vs E5) in Markdown!
    ok_ref = client.post(
        "/api/score/batch-process",
        files=[
            ("files", ("vln1_part.musicxml", bad_part, "application/xml")),
            ("reference_score", ("full_ref.musicxml", score, "application/xml")),
        ],
        data={"task": "errata_batch"},
    )
    assert ok_ref.status_code == 200, ok_ref.text
    res = ok_ref.json()
    assert res["succeeded"] == 1
    assert res["items"][0]["p0"] == 1 and res["items"][0]["p1"] == 0 and res["items"][0]["p2"] == 0, res["items"][0]
    md = client.get(res["report_url"]).text
    assert "`pitch`" in md and "[72.0]" in md and "[76.0]" in md, md

    # 3. Conflict guard: overwrite_existing=true + tag_as_rehearsal_layer=true -> HTTP 400
    r_conflict = client.post(
        "/api/score/propagate-bowings",
        files={"file": ("strings.musicxml", score, "application/xml")},
        data={
            "source_part_id": "P1",
            "target_part_ids": "P2",
            "include_bowings": "true",
            "require_same_duration": "false",
            "overwrite_existing": "true",
            "tag_as_rehearsal_layer": "true",
        },
    )
    assert r_conflict.status_code == 400

    # 4. B8-11: Independent 4-way matrix over (require_same_duration, overwrite_existing)
    def _run_bow(req_same: bool, overwrite: bool, *, include_slurs: bool = False) -> tuple[dict, etree._Element]:
        r = client.post(
            "/api/score/propagate-bowings",
            files={"file": ("strings.musicxml", score, "application/xml")},
            data={
                "source_part_id": "P1",
                "target_part_ids": "P2",
                "include_bowings": "true",
                "include_articulations": "false",
                "include_fingerings": "false",
                "include_slurs": "true" if include_slurs else "false",
                "require_same_duration": "true" if req_same else "false",
                "overwrite_existing": "true" if overwrite else "false",
                "tag_as_rehearsal_layer": "false",
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        out_xml = client.get(body["download_url"]).content
        _assert_xsd(out_xml, f"bow_{req_same}_{overwrite}_{include_slurs}")
        return body["meta"], parse_musicxml(out_xml)

    # (True, False): beat 1 keeps down-bow (no overwrite), beat 3 skipped (different rhythm -> skipped=1, copied=0)
    m_tf, rt_tf = _run_bow(True, False)
    assert m_tf["notes_skipped_rhythm"] == 1 and m_tf["bowings_copied"] == 0, m_tf
    assert rt_tf.find("./part[@id='P2']/measure[@number='1']/note[1]/notations/technical/down-bow") is not None
    assert rt_tf.find("./part[@id='P2']/measure[@number='1']/note[2]/notations/technical/up-bow") is None

    # (False, False): beat 1 keeps down-bow (no overwrite), beat 3 RECEIVES up-bow (rhythm relaxed -> skipped=0, copied=1)
    m_ff, rt_ff = _run_bow(False, False)
    assert m_ff["notes_skipped_rhythm"] == 0 and m_ff["bowings_copied"] == 1, m_ff
    assert rt_ff.find("./part[@id='P2']/measure[@number='1']/note[1]/notations/technical/down-bow") is not None
    assert rt_ff.find("./part[@id='P2']/measure[@number='1']/note[2]/notations/technical/up-bow") is not None

    # (True, True): beat 1 OVERWRITTEN to up-bow (same dur), beat 3 SKIPPED (different rhythm -> skipped=1, copied=1)
    m_tt, rt_tt = _run_bow(True, True)
    assert m_tt["notes_skipped_rhythm"] == 1 and m_tt["bowings_copied"] == 1, m_tt
    assert rt_tt.find("./part[@id='P2']/measure[@number='1']/note[1]/notations/technical/up-bow") is not None
    assert rt_tt.find("./part[@id='P2']/measure[@number='1']/note[1]/notations/technical/down-bow") is None
    assert rt_tt.find("./part[@id='P2']/measure[@number='1']/note[2]/notations/technical/up-bow") is None

    # (False, True) + include_slurs=True (B8-07!): BOTH beat 1 & beat 3 get up-bow, AND overwritten slur preserves
    # placement="below", line-type="dashed", AND intermediate <slur type="continue"> on note 2!
    m_ft, rt_ft = _run_bow(False, True, include_slurs=True)
    assert m_ft["notes_skipped_rhythm"] == 0 and m_ft["bowings_copied"] == 2 and m_ft["slurs_copied"] == 1, m_ft
    assert rt_ft.find("./part[@id='P2']/measure[@number='1']/note[1]/notations/technical/up-bow") is not None
    assert rt_ft.find("./part[@id='P2']/measure[@number='1']/note[2]/notations/technical/up-bow") is not None
    s_start = rt_ft.find("./part[@id='P2']/measure[@number='1']/note[1]/notations/slur[@type='start']")
    s_cont = rt_ft.find("./part[@id='P2']/measure[@number='1']/note[2]/notations/slur[@type='continue']")
    s_stop = rt_ft.find("./part[@id='P2']/measure[@number='2']/note[1]/notations/slur[@type='stop']")
    assert s_start is not None and s_start.get("placement") == "below" and s_start.get("line-type") == "dashed"
    assert s_cont is not None and s_cont.get("placement") == "below" and s_cont.get("line-type") == "dashed"
    assert s_stop is not None and s_stop.get("placement") == "below" and s_stop.get("line-type") == "dashed"


def test_r205_slur_chord_subnote_continue_and_fail_closed_rollback() -> None:
    """R2-05: <chord/> sub-note continue slurs propagate cleanly, and unmappable continue notes preserve target Urtext slurs untouched."""
    chord_continue_score = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Violin II</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="1" placement="below" line-type="dashed"/></notations></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
      <note><chord/><pitch><step>F</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="continue" number="1" placement="below" line-type="dashed"/></notations></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><notations><slur type="stop" number="1" placement="below" line-type="dashed"/></notations></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="1" placement="above" line-type="solid"/></notations></note>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><notations><slur type="stop" number="1" placement="above" line-type="solid"/></notations></note>
    </measure>
  </part>
</score-partwise>"""

    client = TestClient(app)
    r_ok = client.post(
        "/api/score/propagate-bowings",
        files={"file": ("chord_slur.musicxml", chord_continue_score, "application/xml")},
        data={
            "source_part_id": "P1",
            "target_part_ids": "P2",
            "include_bowings": "false",
            "include_articulations": "false",
            "include_fingerings": "false",
            "include_slurs": "true",
            "require_same_duration": "true",
            "overwrite_existing": "true",
            "tag_as_rehearsal_layer": "false",
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    meta_ok = r_ok.json()["meta"]
    assert meta_ok["slurs_copied"] == 1, meta_ok
    xml_ok = client.get(r_ok.json()["download_url"]).content
    _assert_xsd(xml_ok, "r205_chord_continue")
    rt_ok = parse_musicxml(xml_ok)
    c_node = rt_ok.find("./part[@id='P2']/measure[@number='1']/note[2]/notations/slur[@type='continue']")
    assert c_node is not None and c_node.get("placement") == "below" and c_node.get("line-type") == "dashed"

    # Fail-closed rollback: Target P2 has NO note on bar 1 beat 3 (whole note), so continue cannot map;
    # existing Urtext slur (above/solid) MUST remain untouched and slurs_copied MUST stay 0!
    unmappable_continue_score = chord_continue_score.replace(
        b'<note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="1" placement="above" line-type="solid"/></notations></note>\n      <note><pitch><step>F</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>',
        b'<note><pitch><step>E</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><notations><slur type="start" number="1" placement="above" line-type="solid"/></notations></note>',
    )
    r_rb = client.post(
        "/api/score/propagate-bowings",
        files={"file": ("rollback_slur.musicxml", unmappable_continue_score, "application/xml")},
        data={
            "source_part_id": "P1",
            "target_part_ids": "P2",
            "include_bowings": "false",
            "include_articulations": "false",
            "include_fingerings": "false",
            "include_slurs": "true",
            "require_same_duration": "false",
            "overwrite_existing": "true",
            "tag_as_rehearsal_layer": "false",
        },
    )
    assert r_rb.status_code == 200, r_rb.text
    meta_rb = r_rb.json()["meta"]
    assert meta_rb["slurs_copied"] == 0, meta_rb
    xml_rb = client.get(r_rb.json()["download_url"]).content
    _assert_xsd(xml_rb, "r205_fail_closed_rollback")
    rt_rb = parse_musicxml(xml_rb)
    orig_start = rt_rb.find("./part[@id='P2']/measure[@number='1']/note[1]/notations/slur[@type='start']")
    orig_stop = rt_rb.find("./part[@id='P2']/measure[@number='2']/note[1]/notations/slur[@type='stop']")
    assert orig_start is not None and orig_start.get("placement") == "above" and orig_start.get("line-type") == "solid"
    assert orig_stop is not None and orig_stop.get("placement") == "above" and orig_stop.get("line-type") == "solid"


def test_r3_slur_hardening_double_chord_subdur_voice_disambig_num_norm_and_doc_order() -> None:
    """R3-04..R3-08: Dual slurs on same chord, short chord sub-note duration, voice-disambiguated continue, '01'=='1' normalization, and doc-order occupancy."""
    from symscore.orchestra_librarian import propagate_concertmaster_bowings

    # R3-04 + R3-07: Source has TWO slurs on the same chord (one using number="01" with continue="1", one using number="2").
    dual_chord_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Violin II</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="01" placement="above"/></notations></note>
      <note><chord/><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="2" placement="below"/></notations></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="continue" number="1" placement="above"/></notations></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><notations><slur type="stop" number="01" placement="above"/></notations></note>
      <note><chord/><pitch><step>G</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><notations><slur type="stop" number="2" placement="below"/></notations></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="1" placement="above" line-type="dotted"/></notations></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>half</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><notations><slur type="stop" number="1" placement="above" line-type="dotted"/></notations></note>
    </measure>
  </part>
</score-partwise>"""
    out_dual, meta_dual = propagate_concertmaster_bowings(
        dual_chord_xml, source_part_id="P1", target_part_ids=["P2"],
        include_bowings=False, include_articulations=False, include_fingerings=False, include_slurs=True,
        require_same_duration=True, overwrite_existing=True, tag_as_rehearsal_layer=False,
    )
    _assert_xsd(out_dual, "r304_r307_dual_chord")
    assert meta_dual["slurs_copied"] == 2, meta_dual
    rt_dual = parse_musicxml(out_dual)
    starts = rt_dual.findall("./part[@id='P2']/measure[@number='1']/note[1]/notations/slur[@type='start']")
    conts = rt_dual.findall("./part[@id='P2']/measure[@number='1']/note[2]/notations/slur[@type='continue']")
    assert len(starts) == 2 and len({s.get("number") for s in starts}) == 2 and len(conts) == 1

    # R3-05: Short chord sub-note (dur=2 vs main dur=4) MUST be rejected under require_same_duration=True, preserving Urtext slur!
    short_sub_xml = dual_chord_xml.replace(
        b'<note><chord/><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="2" placement="below"/></notations></note>',
        b'<note><chord/><pitch><step>E</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type><notations><slur type="start" number="2" placement="below"/></notations></note>',
    )
    out_sub, meta_sub = propagate_concertmaster_bowings(
        short_sub_xml, source_part_id="P1", target_part_ids=["P2"],
        include_bowings=False, include_articulations=False, include_fingerings=False, include_slurs=True,
        require_same_duration=True, overwrite_existing=True, tag_as_rehearsal_layer=False,
    )
    _assert_xsd(out_sub, "r305_short_subnote")
    assert meta_sub["slurs_copied"] == 1, meta_sub

    # R3-08: Target has an existing slur #1 in voice 2 (<backup>) that overlaps in XML document order with voice 1's span ->
    # propagated slur MUST pick number="2" so XML document order NEVER interleaves start1,start1,stop1,stop1!
    doc_order_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Piano 1</part-name></score-part>
    <score-part id="P2"><part-name>Piano 2</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><staff>1</staff><notations><slur type="start" number="1"/></notations></note>
      <backup><duration>8</duration></backup>
      <note><rest/><duration>8</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
    </measure>
    <measure number="2">
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><staff>1</staff><notations><slur type="stop" number="1"/></notations></note>
      <backup><duration>8</duration></backup>
      <note><rest/><duration>8</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
      <backup><duration>8</duration></backup>
      <note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>half</type><staff>2</staff><notations><slur type="start" number="1"/></notations></note>
      <note><pitch><step>D</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>half</type><staff>2</staff><notations><slur type="stop" number="1"/></notations></note>
    </measure>
    <measure number="2">
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
      <backup><duration>8</duration></backup>
      <note><rest/><duration>8</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
    </measure>
  </part>
</score-partwise>"""
    out_doc, meta_doc = propagate_concertmaster_bowings(
        doc_order_xml, source_part_id="P1", target_part_ids=["P2"],
        include_bowings=False, include_articulations=False, include_fingerings=False, include_slurs=True,
        require_same_duration=True, overwrite_existing=False, tag_as_rehearsal_layer=False,
    )
    _assert_xsd(out_doc, "r308_doc_order")
    assert meta_doc["slurs_copied"] == 1, meta_doc
    rt_doc = parse_musicxml(out_doc)
    v1_sl = rt_doc.find("./part[@id='P2']/measure[@number='1']/note[1]/notations/slur[@type='start']")
    assert v1_sl is not None and v1_sl.get("number") == "2", etree.tostring(v1_sl)

    # R3-06: Two voices legitimately reuse slur number="1"; voice 1 has an intermediate continue while voice 2 has no continue.
    # Target lacks voice 1's intermediate beat -> voice 1 slur MUST be skipped (preserving target Urtext slur), NOT mis-attached to voice 2!
    r306_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Violin I</part-name></score-part>
    <score-part id="P2"><part-name>Violin II</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="1" placement="above"/></notations></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="continue" number="1" placement="above"/></notations></note>
      <backup><duration>8</duration></backup>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>8</duration><voice>2</voice><type>whole</type><notations><slur type="start" number="1" placement="below"/></notations></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><notations><slur type="stop" number="1" placement="above"/></notations></note>
      <backup><duration>8</duration></backup>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><voice>2</voice><type>whole</type><notations><slur type="stop" number="1" placement="below"/></notations></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><notations><slur type="start" number="1" placement="above" line-type="dotted"/></notations></note>
      <backup><duration>8</duration></backup>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>8</duration><voice>2</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>whole</type><notations><slur type="stop" number="1" placement="above" line-type="dotted"/></notations></note>
      <backup><duration>8</duration></backup>
      <note><pitch><step>B</step><octave>3</octave></pitch><duration>8</duration><voice>2</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>"""
    out_r306, meta_r306 = propagate_concertmaster_bowings(
        r306_xml, source_part_id="P1", target_part_ids=["P2"],
        include_bowings=False, include_articulations=False, include_fingerings=False, include_slurs=True,
        require_same_duration=False, overwrite_existing=True, tag_as_rehearsal_layer=False,
    )
    _assert_xsd(out_r306, "r306_voice_disambig")
    assert meta_r306["slurs_copied"] == 1, meta_r306  # Only voice 2 copied; voice 1 skipped fail-closed!
    rt_r306 = parse_musicxml(out_r306)
    v1_urtext = rt_r306.find("./part[@id='P2']/measure[@number='1']/note[1]/notations/slur[@type='start']")
    assert v1_urtext is not None and v1_urtext.get("line-type") == "dotted"  # Original Urtext preserved!
    v2_new = rt_r306.find("./part[@id='P2']/measure[@number='1']/note[2]/notations/slur[@type='start']")
    assert v2_new is not None and v2_new.get("placement") == "below" and v2_new.get("number") != v1_urtext.get("number")

    # R4-02: Leading '+' positiveInteger slur number ("+1" == "1") MUST normalize and avoid colliding with target slur "1"!
    plus_xml = doc_order_xml.replace(b'number="1"', b'number="+1"', 2)
    out_plus, meta_plus = propagate_concertmaster_bowings(
        plus_xml, source_part_id="P1", target_part_ids=["P2"],
        include_bowings=False, include_articulations=False, include_fingerings=False, include_slurs=True,
        require_same_duration=True, overwrite_existing=False, tag_as_rehearsal_layer=False,
    )
    _assert_xsd(out_plus, "r402_plus_slur_num")
    assert meta_plus["slurs_copied"] == 1
    assert parse_musicxml(out_plus).find("./part[@id='P2']/measure[@number='1']/note[1]/notations/slur[@type='start']").get("number") == "2"

    # R4-01: strip_rehearsal_layer MUST NOT expand across ambiguous overlapping slur pairings ("01" vs "1") and delete Urtext slurs!
    from symscore.orchestra_librarian import strip_rehearsal_layer
    ambig_reh_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Violin I</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="01"/></notations></note>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="start" number="1" id="gm-reh-1" color="#1E40AF"/></notations></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="stop" number="1" id="gm-reh-2" color="#1E40AF"/></notations></note>
      <note><pitch><step>F</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>half</type><notations><slur type="stop" number="01"/></notations></note>
    </measure>
  </part>
</score-partwise>"""
    stripped_ambig, meta_ambig = strip_rehearsal_layer(ambig_reh_xml)
    _assert_xsd(stripped_ambig, "r401_ambig_rehearsal_strip")
    assert meta_ambig["removed_rehearsal_layer_items"] == 2, meta_ambig
    rem_slurs = parse_musicxml(stripped_ambig).findall(".//slur")
    assert len(rem_slurs) == 2 and all(s.get("number") == "01" for s in rem_slurs)

    # R5-01: Equivalent <staff> positiveInteger spellings ("01", "+1", "1") MUST normalize identically!
    staff_norm_xml = ambig_reh_xml.replace(
        b'<voice>1</voice><type>half</type><notations><slur type="start" number="01"/></notations>',
        b'<voice>1</voice><type>half</type><staff>01</staff><notations><slur type="start" number="01"/></notations>',
    ).replace(
        b'<voice>1</voice><type>half</type><notations><slur type="start" number="1" id="gm-reh-1" color="#1E40AF"/></notations>',
        b'<voice>1</voice><type>half</type><staff>+1</staff><notations><slur type="start" number="1" id="gm-reh-1" color="#1E40AF"/></notations>',
    )
    stripped_sn, meta_sn = strip_rehearsal_layer(staff_norm_xml)
    _assert_xsd(stripped_sn, "r501_staff_norm_strip")
    assert meta_sn["removed_rehearsal_layer_items"] == 2, meta_sn
    assert len(parse_musicxml(stripped_sn).findall(".//slur")) == 2

    # R6-03: Explicit transpose@number ("01" / "+1") MUST normalize identically to <staff> so errata detects real sounding-pitch errors!
    from symscore.orchestra_librarian import diff_score_vs_part
    for num_spell in ("01", "+1"):
        sc_tr = f"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Clarinet</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose number="{num_spell}"><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type><staff>01</staff></note>
  </measure></part>
</score-partwise>""".encode("utf-8")
        pt_tr = sc_tr.replace(b"<diatonic>-1</diatonic><chromatic>-2</chromatic>", b"<diatonic>0</diatonic><chromatic>0</chromatic>")
        rep_tr = diff_score_vs_part(sc_tr, pt_tr, part_id="P1")
        assert any(it.severity == "P0" and it.category == "pitch" for it in rep_tr.items), (num_spell, rep_tr.items)

    # R7-01: Two-staff part where staff-1 has explicit <transpose number="1"> MUST NOT overwrite global "*" for staff 2
    # (and MUST carry across measures cleanly).
    sc_two = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Keyboard</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>
        <staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef>
        <transpose number="1"><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>
      </attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
    </measure>
    <measure number="2">
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
    </measure>
  </part>
</score-partwise>"""
    pt_two = sc_two.replace(b'<transpose number="1">', b'<transpose number="02">')
    _assert_xsd(sc_two, "r701_two_staff_score")
    _assert_xsd(pt_two, "r701_two_staff_part")
    rep_two = diff_score_vs_part(sc_two, pt_two, part_id="P1")
    two_pitches = [(it.measure, it.score_value, it.part_value) for it in rep_two.items if it.severity == "P0" and it.category == "pitch"]
    assert two_pitches == [("1", "[60.0]", "[58.0]"), ("2", "[60.0]", "[58.0]")], rep_two.items

    # R8-01: Global <key> + staff-1 <transpose number="1"> MUST compute per-staff sounding key (no false negatives/positives)!
    sc_k0 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Clarinet</part-name></score-part></part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef><transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose></attributes>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
  </measure></part>
</score-partwise>"""
    pt_k0_tr = sc_k0.replace(
        b"<transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose>",
        b'<transpose number="1"><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>',
    ).replace(b"<step>C</step>", b"<step>D</step>")
    rep_k0_mismatch = diff_score_vs_part(sc_k0, pt_k0_tr, part_id="P1")
    assert [(it.severity, it.category) for it in rep_k0_mismatch.items] == [("P1", "key_signature")], rep_k0_mismatch.items
    pt_k2_tr = pt_k0_tr.replace(b"<fifths>0</fifths>", b"<fifths>2</fifths>")
    rep_k2_match = diff_score_vs_part(sc_k0, pt_k2_tr, part_id="P1")
    assert not rep_k2_match.items, rep_k2_match.items

    # R8-02: Microtonal 0.5-semitone <transpose> MUST raise ValueError (HTTP 400 in API), NEVER silently ignored!
    for tr_attr in (b"", b' number="1"'):
        pt_micro = sc_k0.replace(
            b"<transpose><diatonic>0</diatonic><chromatic>0</chromatic></transpose>",
            b"<transpose" + tr_attr + b"><chromatic>0.5</chromatic></transpose>",
        )
        with pytest.raises(ValueError, match="Microtonal"):
            diff_score_vs_part(sc_k0, pt_micro, part_id="P1")

    # R9-01: Dynamic staves 2->1->2 (score K=0 vs part K=2 T1=-2) MUST alert ONLY on bar 3 (not bar 2 when staff 2 is retired)!
    sc_dyn212 = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list><score-part id="P1"><part-name>Harp</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves></attributes>
      <note><rest/><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
      <backup><duration>4</duration></backup><note><rest/><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note></measure>
    <measure number="2"><attributes><key><fifths>0</fifths></key><staves>1</staves></attributes>
      <note><rest/><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note></measure>
    <measure number="3"><attributes><staves>2</staves></attributes>
      <note><rest/><duration>4</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
      <backup><duration>4</duration></backup><note><rest/><duration>4</duration><voice>2</voice><type>whole</type><staff>2</staff></note></measure>
  </part>
</score-partwise>"""
    pt_dyn212 = sc_dyn212.replace(
        b'<measure number="2"><attributes><key><fifths>0</fifths></key><staves>1</staves></attributes>',
        b'<measure number="2"><attributes><key><fifths>2</fifths></key><staves>1</staves><transpose number="1"><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>',
    )
    rep_dyn212 = diff_score_vs_part(sc_dyn212, pt_dyn212, part_id="P1")
    assert [(it.measure, it.severity, it.category) for it in rep_dyn212.items] == [("3", "P1", "key_signature")], rep_dyn212.items

    # R10-01: Mid-bar <staves>1</staves> shrink after a staff-2 note MUST still prune retired staff 2 and alert ONLY on bar 3!
    sc_mid = sc_dyn212.replace(
        b'<measure number="2"><attributes><key><fifths>0</fifths></key><staves>1</staves></attributes>',
        b'<measure number="2"><note><rest/><duration>2</duration><voice>2</voice><type>half</type><staff>2</staff></note><attributes><key><fifths>0</fifths></key><staves>1</staves></attributes>',
    )
    pt_mid = sc_mid.replace(
        b'<attributes><key><fifths>0</fifths></key><staves>1</staves></attributes>',
        b'<attributes><key><fifths>2</fifths></key><staves>1</staves><transpose number="1"><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>',
    )
    rep_mid = diff_score_vs_part(sc_mid, pt_mid, part_id="P1")
    assert [(it.measure, it.severity, it.category) for it in rep_mid.items] == [("3", "P1", "key_signature")], rep_mid.items

    # R9-02: Unpaired extra trailing measure with 0.5-semitone microtonal <transpose> MUST still raise ValueError!
    pt_tail_micro = sc_k0.replace(
        b"</part>",
        b'<measure number="2"><attributes><transpose><chromatic>0.5</chromatic></transpose></attributes><note><rest/><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>',
    )
    with pytest.raises(ValueError, match="Microtonal"):
        diff_score_vs_part(sc_k0, pt_tail_micro, part_id="P1")


def _find_pyside6_python() -> str | None:
    """Locate a Python interpreter with PySide6.QtQml/QtQuick; explicit GRACEFUL_QT_PYTHON is strict (no silent fallback)."""
    override = os.environ.get("GRACEFUL_QT_PYTHON", "").strip()
    candidates: list[str | None] = (
        [override]
        if override
        else [sys.executable, shutil.which("python"), shutil.which("python3"), r"C:\Python313\python.exe", r"C:\Python312\python.exe"]
    )
    seen: set[str] = set()
    for cand in candidates:
        if not cand or not Path(cand).is_file():
            continue
        norm = str(Path(cand).resolve()).lower()
        if norm in seen:
            continue
        seen.add(norm)
        p = subprocess.run(
            [cand, "-c", "import PySide6.QtQml, PySide6.QtQuick; print('OK')"],
            capture_output=True,
            text=True,
            check=False,
        )
        if p.returncode == 0 and "OK" in p.stdout:
            return cand
    return None


def test_beta8_real_qt6_production_qml_and_cpp_contracts() -> None:
    """B8-01..B8-11 & R2-01..R2-07: Load ACTUAL production QML files in real offscreen Qt6/PySide6 with real QVariantMap/QVariantList!"""
    hdr = (REPO_ROOT / "native_studio" / "cpp" / "gracefulmelodycontroller.h").read_text(encoding="utf-8")
    cpp = (REPO_ROOT / "native_studio" / "cpp" / "gracefulmelodycontroller.cpp").read_text(encoding="utf-8")
    lib = (REPO_ROOT / "native_studio" / "cpp" / "gracefulmelodycontroller_librarian.cpp").read_text(encoding="utf-8")
    qml_m2 = (REPO_ROOT / "native_studio" / "qml" / "GracefulMelodyMode2LibrarianPanel.qml").read_text(encoding="utf-8")

    # C++ & QML contracts (B8-02..B8-09, R2-01, R2-02, R2-04, R2-06)
    assert "computePartbookAlignKey(" in hdr and "exportMasterScoreTempXml(" in hdr
    assert "currentMasterNotation()" in cpp
    assert "^(reviewed_score_[A-Za-z0-9_-]+)\\\\.musicxml$" in cpp
    assert "class TempAutoDeleteFile final : public QFile" in lib
    assert "loadMovementSnapshots(" in lib
    assert "httpStatus != 200" in lib
    assert "tempRefXmlPath = exportMasterScoreTempXml();" in lib
    assert "new TempAutoDeleteFile(" in lib
    assert 'planMap.insert(QStringLiteral("align_key"), alignKey);' in lib
    assert "if (m_scoreRevision != revision)" in lib
    assert "if (removedXml == 0)" in lib and "if (remainingXml > 0)" in lib and "if (!effInPlace)" in lib
    assert '"reviewed_score_%1"' in lib and "omr_reviewed_%1.musicxml" not in lib
    assert "m_pendingCopyReviewManifest" in lib and "review.json" in cpp
    assert "m_attachedProjectPtr" in hdr and "m_attachedProjectPtr" in cpp
    assert "if (!sharedInPlaceReloading() && !sameProject && proj)" in cpp
    assert cpp.count("->pathChanged().onNotify(this,") == 1
    assert "static_cast<const void*>(current.get()) == m_attachedProjectPtr" in cpp
    assert "const bool hasActualSelection = (sel && !sel->isNone());" in cpp
    assert "updateActiveScanHighlight(hasMeasureSelection);" in cpp
    assert "!QDir().mkpath(revDir) || !writeAtomic(" in cpp
    assert "const QString xmlPath = exportMasterScoreTempXml();" in lib
    assert "planKey.length > 0" in qml_m2

    py_qt = _find_pyside6_python()
    require_qt = os.environ.get("GRACEFUL_REQUIRE_QT_TESTS", "").strip().lower() in ("1", "true", "yes")
    if py_qt is None:
        msg = "PySide6 Qt6 runtime not found (install optional extra `pip install -e .[qt-test]` or set GRACEFUL_QT_PYTHON)"
        if require_qt:
            pytest.fail(f"GRACEFUL_REQUIRE_QT_TESTS=1: {msg}")
        pytest.skip(msg)

    qml_dir = (REPO_ROOT / "native_studio" / "qml").resolve()
    harness = r"""
import os, sys, json, hashlib, tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlEngine, QQmlComponent
from PySide6.QtQuick import QQuickItem

qml_dir = Path(sys.argv[1])

class StubController(QObject):
    sidecarStateChanged = Signal()
    scoreStateChanged = Signal()
    showOmrCompareChanged = Signal()
    preferSaveAsCopyChanged = Signal()

    def __init__(self):
        super().__init__()
        self.calls = []
        self._hasScore = True
        self._sidecarBusy = False
        self._isNoteInput = False
        self._preferSaveAsCopy = False
        self._showOmrCompare = True
        self._originalBars = 10
        self._measureCount = 12  # Deliberately diverged from originalBars to test B8-09!
        self._partsList = [{"partId": "P1", "name": "Violin I"}, {"partId": "P2", "name": "Violin II"}]
        self._readinessReport = {
            "score": 55,
            "grade": "BLOCKED",
            "summary_zh": "Blocked by 3 non-uncertain checks",
            "summary_en": "Blocked by 3 non-uncertain checks",
            "unresolved_omr_uncertain_count": 3,
            "strippable_omr_uncertain_count": 0,
            "non_uncertain_omr_checks_count": 3,
        }
        self._partbookAlignPlan = {}
        self._scanChecks = [
            {"kind": "slur", "bar": 1, "part_name": "Violin I"},
            {"kind": "uncertain", "bar": 2, "part_name": "Violin I", "detail": "smudge"},
        ]
        self._omrMeasureConfidence = []
        self._omrOverallConfidence = -1.0
        self._omrComparePages = []
        self._omrComparePageIndex = 0
        self._lastOmrOutputPath = ""
        self._activeScanHighlight = {}
        self._partbookReport = {}
        self._batchQueueResult = {}

    @Property(bool, notify=scoreStateChanged)
    def hasScore(self): return self._hasScore
    @Property(bool, notify=sidecarStateChanged)
    def sidecarBusy(self): return self._sidecarBusy
    @Property(bool, notify=scoreStateChanged)
    def isNoteInput(self): return self._isNoteInput
    @Property(bool, notify=preferSaveAsCopyChanged)
    def preferSaveAsCopy(self): return self._preferSaveAsCopy
    @Property(bool, notify=showOmrCompareChanged)
    def showOmrCompare(self): return self._showOmrCompare
    @showOmrCompare.setter
    def showOmrCompare(self, val):
        self._showOmrCompare = bool(val)
        self.calls.append(("set_showOmrCompare", self._showOmrCompare))
        self.showOmrCompareChanged.emit()
    @Property(int, notify=scoreStateChanged)
    def originalBars(self): return self._originalBars
    @Property(int, notify=scoreStateChanged)
    def measureCount(self): return self._measureCount
    @Property("QVariantList", notify=scoreStateChanged)
    def partsList(self): return self._partsList
    @Property("QVariantMap", notify=sidecarStateChanged)
    def readinessReport(self): return self._readinessReport
    @Property("QVariantMap", notify=sidecarStateChanged)
    def partbookAlignPlan(self): return self._partbookAlignPlan
    @Property("QVariantList", notify=sidecarStateChanged)
    def scanChecks(self): return self._scanChecks
    @Property("QVariantList", notify=sidecarStateChanged)
    def omrMeasureConfidence(self): return self._omrMeasureConfidence
    @Property(float, notify=sidecarStateChanged)
    def omrOverallConfidence(self): return self._omrOverallConfidence
    @Property("QVariantList", notify=sidecarStateChanged)
    def omrComparePages(self): return self._omrComparePages
    @Property(int, notify=sidecarStateChanged)
    def omrComparePageIndex(self): return self._omrComparePageIndex
    @Property(str, notify=sidecarStateChanged)
    def lastOmrOutputPath(self): return self._lastOmrOutputPath
    @Property("QVariantMap", notify=sidecarStateChanged)
    def activeScanHighlight(self): return self._activeScanHighlight
    @Property("QVariantMap", notify=sidecarStateChanged)
    def partbookReport(self): return self._partbookReport
    @Property("QVariantMap", notify=sidecarStateChanged)
    def batchQueueResult(self): return self._batchQueueResult
    # Extra properties referenced by sibling cards in Mode2 panel
    @Property("QVariantMap", notify=sidecarStateChanged)
    def consistencyAudit(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def hygieneReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def bowingTemplateReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def bowingAuditReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def enharmonicReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def playabilityReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def backpropReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def doublingMuteReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def errataFixReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def multirestReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def percussionReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def errataReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def programReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def clickTrackReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def excerptReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def tourArchiveReport(self): return {}
    @Property("QVariantMap", notify=sidecarStateChanged)
    def instrumentationReport(self): return {}
    @Property(int, notify=sidecarStateChanged)
    def rehearsalLayerCount(self): return 0
    @Property(str, notify=sidecarStateChanged)
    def lastSplitDir(self): return ""

    @Slot("QStringList", str, result=str)
    def computePartbookAlignKey(self, files, roster):
        if not files: return ""
        salt = getattr(self, "_contentEpoch", 0)
        return hashlib.sha256((f"{salt}|{roster}|" + "|".join(files)).encode()).hexdigest()[:16]

    @Slot("QStringList", str)
    def runPartbookAlign(self, files, roster):
        self.calls.append(("runPartbookAlign", list(files), roster))
        key = self.computePartbookAlignKey(files, roster)
        self._partbookAlignPlan = {
            "align_key": key,
            "movement_count": 2,
            "stand_count": 3,
            "total_tacet_entries": 1,
            "stands": [
                {"seat_key": "100_Fl_1", "display_name": "Flute 1", "tacet_movements": []},
                {"seat_key": "400_Tbn_1", "display_name": "Trombone 1", "tacet_movements": [2]},
                {"seat_key": "600_VlnI_1", "display_name": "Violin I", "tacet_movements": []},
            ],
        }
        self.sidecarStateChanged.emit()

    @Slot("QStringList", str, str, str, str, str, str, bool, bool, bool, bool, "QStringList")
    def runPublishPartBooks(self, files, preset, roster, title, composer, orch, code, cues, booklets, engrave, contReh, filterSeats):
        self.calls.append(("runPublishPartBooks", {
            "files": list(files), "title": title, "composer": composer,
            "contReh": bool(contReh), "filterSeats": list(filterSeats),
        }))

    @Slot(bool)
    def runStripOmrUncertainOnCurrent(self, inPlace):
        self.calls.append(("runStripOmrUncertainOnCurrent", bool(inPlace)))

    @Slot(str, "QStringList", str, bool, bool, bool, bool, bool, bool, bool, bool)
    def runPropagateBowingsOnCurrent(self, src, tgts, rng, bow, art, fing, slur, layer, inPlace, overwrite, reqSame):
        self.calls.append(("runPropagateBowingsOnCurrent", {
            "src": src, "tgts": list(tgts), "layer": bool(layer),
            "overwrite": bool(overwrite), "reqSame": bool(reqSame),
        }))

    @Slot("QStringList", str, str, str, str, str, bool, bool, int)
    def runBatchProcessQueue(self, files, task, preset, inst, pid, refPath, kb=False, subKb=False, startPage=1):
        self.calls.append(("runBatchProcessQueue", {"files": list(files), "task": task, "refPath": refPath, "pid": pid}))

app = QGuiApplication(sys.argv)
engine = QQmlEngine()
with tempfile.TemporaryDirectory() as td:
    imp = Path(td) / "imports"
    for mod in ("Muse/Ui", "Muse/UiComponents", "MuseScore/AppShell", "MuseScore/NotationScene"):
        d = imp / mod
        d.mkdir(parents=True, exist_ok=True)
        (d / "Dummy.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
        (d / "qmldir").write_text(f"module {mod.replace('/', '.')}\nDummy 1.0 Dummy.qml\n", encoding="utf-8")
    engine.addImportPath(str(imp))
    engine.addImportPath(str(qml_dir))

    ctrl = StubController()
    wrapper_qml = '''
import QtQuick
import QtQuick.Layouts
Item {
    id: host
    width: 480; height: 900
    property var controller: testCtrl
    property bool zh: true
    function tr(z, e) { return zh ? z : e }
    function trFmt(z, e, args) { var s = zh ? z : e; if (args) { for (var i = 0; i < args.length; ++i) s = s.replace("%" + (i + 1), String(args[i])); } return s }
    property bool showLibrarianTab: true
    property bool showPublishingTools: true
    property string publishingCategory: "all"
    property string uiFont: "Sans"
    property color panelBg: "#fff"
    property color cardBg: "#fff"
    property color fieldBg: "#fff"
    property color lineCol: "#ccc"
    property color chipBg: "#eee"
    property color chipHover: "#ddd"
    property color chipActiveBg: "#222"
    property color chipActiveBorder: "#222"
    property color chipActiveText: "#fff"
    property color accentCol: "#a00"
    property color accentHover: "#800"
    property color textPrimary: "#111"
    property color textSecondary: "#555"
    property color okBg: "#efe"
    property color okBorder: "#0a0"
    property color okText: "#060"
    property color warnBg: "#ffe"
    property color warnBorder: "#aa0"
    property color warnText: "#660"
    property color errBg: "#fee"
    property color errBorder: "#a00"
    property color errText: "#600"
    property string deskRosterPreset: "classical_12_10_8_8_6"
    property string scoreOrderPreset: "philharmonic_full"
    property string layoutPreset: "b4"
    property bool pageTurnStartOnVerso: false
    property string subTargetInst: "horn_f"
    property int subPartIndex: 0
    property bool showHistoricalCrooks: false
    property bool subPreserveKeylessBrass: false
    property bool pitchModeKeylessBrass: false
    property int bowingSourceIndex: 0
    property var bowingTargetIndices: [1]
    property var partbookFiles: ["C:/scores/01.musicxml", "C:/scores/02.musicxml"]
    property bool partbookCueNotes: false
    property bool partbookDuplexBooklets: true
    property bool partbookEngravePdf: false
    property bool partbookContinuousRehearsals: false
    property var partbookSelectedSeats: []
    property string batchTask: "errata_batch"
    property var batchFiles: ["C:/scores/vln1.musicxml"]
    property string batchPartId: "P1"
    property bool batchPartIdFromChip: false
    property string batchReferencePath: "C:/scores/Mahler5_Full.musicxml"
    property real scanZoom: 1.0
    property int scanRotation: 0
    property int condPart1Index: 0
    property int condPart2Index: 1
    property int explodePartIndex: 0
    property int excerptPartIndex: 0
    property int splitPartIndex: 0
    property int percussionPartIndex: 0
    property string clickPreset: "standard"
    property var paintView: ({ width: 800, height: 600 })
    function releaseEditorFocus() {}
    function allPartComboLabels(prefix) { return ["Violin I", "Violin II"] }
    function syncPartSelections() {}
    function clickMa(obj) { obj.clicked(null) }

    GracefulMelodyMode2LibrarianPanel {
        id: mode2
        objectName: "mode2Panel"
        studio: host
        width: 440; height: 800
    }
    GracefulMelodyOmrComparePane {
        id: omrPane
        objectName: "omrPane"
        studio: host
        width: 440; height: 400
    }
}
'''
    engine.rootContext().setContextProperty("testCtrl", ctrl)
    comp = QQmlComponent(engine)
    comp.setData(wrapper_qml.encode("utf-8"), QUrl.fromLocalFile(str(qml_dir / "_beta8_harness.qml")))
    if comp.isError():
        print("QML_ERRORS:", [e.toString() for e in comp.errors()], file=sys.stderr)
        sys.exit(2)
    root = comp.create()
    assert root is not None

    def find(name):
        obj = root.findChild(QObject, name)
        assert obj is not None, f"Missing QML child: {name}"
        return obj

    # 1. B8-01 + B8-02 + B8-03: Preview stands with real Qt6 QVariantMap/QVariantList!
    preview_box = find("pbAlignPreviewBox")
    assert preview_box.property("visible") is False
    root.clickMa(find("previewPartbookAlignBtn"))
    app.processEvents()
    stands_prop = preview_box.property("stands")
    assert preview_box.property("visible") is True, "B8-01 regression: pbAlignPreviewBox hidden on real Qt6 QVariantList!"
    assert len(stands_prop) == 3, f"Expected 3 stands, got {stands_prop}"

    # Verify TACET chip text actually rendered "[TACET×1]" for Trombone 1 in visual childItems!
    def walk_items(it):
        out = [it]
        if hasattr(it, "childItems"):
            for ch in it.childItems():
                out.extend(walk_items(ch))
        return out
    all_pb_items = walk_items(preview_box)
    all_pb_texts = [str(ch.property("text") or "") for ch in all_pb_items if ch.property("text") is not None]
    assert any("Trombone 1 [TACET×1]" in t for t in all_pb_texts), f"B8-01 regression: got {all_pb_texts}"

    # Actually click the rendered Violin I stand chip's MouseArea (real UI click flow!)
    vln_chip = next((ch for ch in all_pb_items if ch.property("sk") == "600_VlnI_1"), None)
    assert vln_chip is not None, "Missing rendered Violin I stand chip"
    vln_ma = next((ch for ch in walk_items(vln_chip) if ch.metaObject().className().endswith("MouseArea")), None)
    assert vln_ma is not None
    root.clickMa(vln_ma)
    find("pbContRehChk").clicked.emit()
    find("pbTitleInput").setProperty("text", "Mahler Symphony No. 5")
    find("pbComposerInput").setProperty("text", "Gustav Mahler")
    app.processEvents()
    root.clickMa(find("publishPartbooksBtn"))
    app.processEvents()
    pub_calls = [c[1] for c in ctrl.calls if c[0] == "runPublishPartBooks"]
    assert len(pub_calls) == 1
    assert pub_calls[0]["filterSeats"] == ["600_VlnI_1"]
    assert pub_calls[0]["contReh"] is True
    assert pub_calls[0]["title"] == "Mahler Symphony No. 5"
    assert pub_calls[0]["composer"] == "Gustav Mahler"

    # Mutate deskRosterPreset -> stale preview MUST immediately hide AND publish sends []!
    root.setProperty("deskRosterPreset", "mahler_16_14_12_10_8")
    app.processEvents()
    assert preview_box.property("visible") is False, "B8-02 regression: stale preview remained visible!"
    root.clickMa(find("publishPartbooksBtn"))
    app.processEvents()
    pub_calls = [c[1] for c in ctrl.calls if c[0] == "runPublishPartBooks"]
    assert pub_calls[-1]["filterSeats"] == [], pub_calls[-1]

    # R2-01: Same file paths & same roster, but disk content changes -> re-clicking Preview MUST recompute liveKey & show fresh preview!
    ctrl._contentEpoch = 1
    root.clickMa(find("previewPartbookAlignBtn"))
    app.processEvents()
    assert preview_box.property("visible") is True, "R2-01 regression: liveKey stayed stale after same-path content change & re-preview!"
    ctrl._contentEpoch = 2
    root.clickMa(find("previewPartbookAlignBtn"))
    app.processEvents()
    assert preview_box.property("visible") is True, "R2-01 regression: liveKey failed to recompute on second same-path re-preview!"

    # 2. B8-05: Readiness card separates strippable OMR uncertain vs non-uncertain checks!
    rdy_strip_btn = find("readinessStripOmrBtn")
    rdy_other_btn = find("readinessReviewOtherOmrBtn")
    assert rdy_strip_btn.parent().property("visible") is False, "B8-05 regression: strip btn shown when strippable=0!"
    assert rdy_other_btn.parent().property("visible") is True
    ctrl._readinessReport = {
        "score": 82, "grade": "WARNING", "summary_zh": "2 uncertain", "summary_en": "2 uncertain",
        "unresolved_omr_uncertain_count": 2, "strippable_omr_uncertain_count": 2, "non_uncertain_omr_checks_count": 0,
    }
    ctrl.sidecarStateChanged.emit()
    app.processEvents()
    assert rdy_strip_btn.parent().property("visible") is True
    assert rdy_other_btn.parent().property("visible") is False
    root.clickMa(rdy_strip_btn)
    app.processEvents()
    assert ("runStripOmrUncertainOnCurrent", True) in ctrl.calls

    # 3. B8-07 / UX mutual exclusion between bowOverwriteChk & bowLayerChk
    ov_chk = find("bowOverwriteChk")
    rx_chk = find("bowRelaxDurChk")
    assert ov_chk.property("checked") is False
    ov_chk.clicked.emit()
    rx_chk.clicked.emit()
    app.processEvents()
    assert ov_chk.property("checked") is True
    # Trigger propagate bowings button and inspect ACTUAL arguments!
    root.clickMa(find("propagateBowingsBtn"))
    app.processEvents()
    bow_calls = [c[1] for c in ctrl.calls if c[0] == "runPropagateBowingsOnCurrent"]
    assert len(bow_calls) == 1 and bow_calls[0]["overwrite"] is True and bow_calls[0]["layer"] is False and bow_calls[0]["reqSame"] is False, bow_calls

    # 4. B8-09: stripOmrUncertainBtn parent is proofreaderBar (NOT proofreader!), enabled even when originalBars != measureCount!
    strip_btn = find("stripOmrUncertainBtn")
    pr_bar = strip_btn.parent()
    assert pr_bar is not None and pr_bar.objectName() != "proofreader"
    assert strip_btn.property("visible") is True
    assert strip_btn.property("enabled") is True, "stripOmrUncertainBtn was disabled by bar-count mismatch!"
    strip_btn.clicked.emit()
    app.processEvents()
    assert sum(1 for c in ctrl.calls if c[0] == "runStripOmrUncertainOnCurrent") == 2

    # 5. Batch Queue errata_batch forwards batchReferencePath cleanly!
    root.clickMa(find("runBatchQueueBtn"))
    app.processEvents()
    batch_calls = [c[1] for c in ctrl.calls if c[0] == "runBatchProcessQueue"]
    assert len(batch_calls) == 1 and batch_calls[0]["task"] == "errata_batch" and batch_calls[0]["refPath"] == "C:/scores/Mahler5_Full.musicxml", batch_calls

    # 6. Wave 2: publishingActivePresetStrip shows active presets & routes Layout vs Roster buttons cleanly!
    preset_strip = find("publishingActivePresetStrip")
    assert preset_strip.property("visible") is True
    root.setProperty("layoutPreset", "concert_9x12")
    root.setProperty("deskRosterPreset", "romantic_16_14_12_10_8")
    root.setProperty("scoreOrderPreset", "chamber_strings_first")
    app.processEvents()
    strip_texts = [str(ch.property("text") or "") for ch in walk_items(preset_strip) if ch.property("text") is not None]
    assert any('9×12"' in t and "16-14-12-10-8" in t and "弦乐优先" in t for t in strip_texts), strip_texts
    jump_layout = find("jumpToPresetLayoutBtn")
    jump_roster = find("jumpToPresetRosterBtn")
    assert jump_layout.parent().property("visible") is True
    assert jump_roster.parent().property("visible") is True
    root.clickMa(jump_layout)
    app.processEvents()
    assert root.property("publishingCategory") == "layout"
    assert jump_layout.parent().property("visible") is False
    assert jump_roster.parent().property("visible") is True
    root.clickMa(jump_roster)
    app.processEvents()
    assert root.property("publishingCategory") == "archive"
    assert jump_roster.parent().property("visible") is False
    assert jump_layout.parent().property("visible") is True

    print("QT6_REAL_QML_BETA8_OK")
"""
    proc = subprocess.run([py_qt, "-c", harness, str(qml_dir)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0 and "QT6_REAL_QML_BETA8_OK" in proc.stdout, (proc.stdout, proc.stderr)
