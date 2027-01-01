"""v1.0.0-beta1 Real-Symphony Hardening & Performance Regression Suite.

Covers all defects uncovered by the 11-symphony Berlin-Philharmonic stress gauntlet
and Round-1 blind audit (B1-B8):
  1. `<key><mode>none</mode></key>` (both `fifths=0` and non-zero `fifths` round-trip!),
     modal keys (`dorian`), and `<key><cancel>` transposition in `convert_score_pitch_mode` & `transpose_score`
  2. Real orchestral instrument classification (`Harpsichord`, `Violone`, `Bass Sarrusophone`,
     `Traverso`, `Tromba`, `Tromba bassa`, `Corno inglese`, `Corno di bassetto`, `Continuo`,
     `Violoncello Continuo`, `Violin 1 div(2)`, `Principal Violin`, `Principal Violin II`, `Violin, II`)
  3. O(P) fast-path `build_tour_archive_zip` (both `optimize_multirests=True` and `False`) with strict MusicXML 4.0 XSD
  4. SemVer prerelease ordering, beta/stable channel isolation & `_validate_update_request` for `v1.0.0-beta1`
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

from lxml import etree

from symscore.ops import transpose_score
from symscore.orchestra_pro import convert_score_pitch_mode
from symscore.orchestra_v093 import analyze_orchestral_instrumentation, classify_orchestral_instrument
from symscore.orchestra_v099 import build_tour_archive_zip
from symscore.updater import is_prerelease_tag, parse_version, select_best_release
from symscore.validator import validate_musicxml
from symscore.web.app import DownloadUpdateIn, _validate_update_request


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


def _assert_xsd(xml_bytes: bytes, label: str) -> None:
    assert validate_musicxml(xml_bytes).error_count == 0, f"validate_musicxml failed ({label})"
    if _XSD is not None:
        doc = etree.fromstring(xml_bytes)
        assert _XSD.validate(doc), f"MusicXML 4.0 XSD failed ({label}): {list(_XSD.error_log)[:5]}"


def test_mode_none_modal_and_cancel_keys_roundtrip_without_crash():
    """B1 + B2: open mode=none (fifths=0), tonal mode=none (fifths=2), dorian mode, and <cancel> transposition."""
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Mode None, Modal &amp; Cancel Study</work-title></work>
  <part-list>
    <score-part id="P1"><part-name>Bb Clarinet 1</part-name></score-part>
    <score-part id="P2"><part-name>F Horn 1</part-name></score-part>
    <score-part id="P3"><part-name>Bb Clarinet 2</part-name></score-part>
    <score-part id="P4"><part-name>Cymbals</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <key><fifths>0</fifths><mode>none</mode></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
        <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>
      </attributes>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <attributes>
        <!-- B2: key change cancelling 3 sharps to 1 sharp; Bb Cl -> concert shifts both by -2 (1 sharp -> -1 flat!) -->
        <key><cancel>3</cancel><fifths>1</fifths></key>
      </attributes>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <key><fifths>1</fifths><mode>dorian</mode></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
        <transpose><diatonic>-4</diatonic><chromatic>-7</chromatic></transpose>
      </attributes>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P3">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <!-- B1: tonal non-zero fifths=2 with <mode>none</mode>; landing on 0 in concert MUST strip <mode> so round-trip restores fifths=2! -->
        <key><fifths>2</fifths><mode>none</mode></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
        <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>
      </attributes>
      <note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
  <part id="P4">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <key><fifths>0</fifths><mode>none</mode></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>percussion</sign><line>2</line></clef>
      </attributes>
      <note><unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2">
      <note><unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
  </part>
</score-partwise>""".encode("utf-8")

    c_bytes, c_meta = convert_score_pitch_mode(xml, target_mode="concert")
    _assert_xsd(c_bytes, "mode_none_concert")
    assert len(c_meta["converted_parts"]) == 3
    c_root = etree.fromstring(c_bytes)
    # Open keyless P1 m.1 stays 0 + mode=none; P1 m.2 cancel 3->1 and fifths 1->-1!
    assert c_root.findtext("./part[@id='P1']/measure[1]/attributes/key/fifths") == "0"
    assert c_root.findtext("./part[@id='P1']/measure[1]/attributes/key/mode") == "none"
    assert c_root.findtext("./part[@id='P1']/measure[1]/note/pitch/step") == "C"
    assert c_root.findtext("./part[@id='P1']/measure[2]/attributes/key/cancel") == "1"
    assert c_root.findtext("./part[@id='P1']/measure[2]/attributes/key/fifths") == "-1"
    # P2 F Horn dorian fifths: 1 -> 0 in concert pitch!
    assert c_root.findtext("./part[@id='P2']/measure[1]/attributes/key/fifths") == "0"
    assert c_root.findtext("./part[@id='P2']/measure[1]/attributes/key/mode") == "dorian"
    # B1: P3 tonal mode=none fifths=2 -> 0 in concert WITH <mode> removed!
    assert c_root.findtext("./part[@id='P3']/measure[1]/attributes/key/fifths") == "0"
    assert c_root.find("./part[@id='P3']/measure[1]/attributes/key/mode") is None

    # Lossless round-trip back to Transposed Pitch!
    rt_bytes, _ = convert_score_pitch_mode(c_bytes, target_mode="transposed")
    _assert_xsd(rt_bytes, "mode_none_roundtrip")
    rt_root = etree.fromstring(rt_bytes)
    assert rt_root.findtext("./part[@id='P1']/measure[1]/note/pitch/step") == "D"
    assert rt_root.findtext("./part[@id='P1']/measure[2]/attributes/key/cancel") == "3"
    assert rt_root.findtext("./part[@id='P1']/measure[2]/attributes/key/fifths") == "1"
    assert rt_root.findtext("./part[@id='P2']/measure[1]/attributes/key/fifths") == "1"
    assert rt_root.findtext("./part[@id='P3']/measure[1]/attributes/key/fifths") == "2"

    # Standalone transpose_score(+M2): verifies pitch & key signature shifts
    tr_bytes = transpose_score(xml, "M2")
    _assert_xsd(tr_bytes, "mode_none_transpose_M2")
    tr_root = etree.fromstring(tr_bytes)
    assert tr_root.findtext("./part[@id='P1']/measure[1]/note/pitch/step") == "E"
    assert tr_root.findtext("./part[@id='P1']/measure[2]/attributes/key/cancel") == "5"
    assert tr_root.findtext("./part[@id='P1']/measure[2]/attributes/key/fifths") == "3"
    assert tr_root.findtext("./part[@id='P2']/measure[1]/attributes/key/fifths") == "3"
    assert tr_root.findtext("./part[@id='P3']/measure[1]/attributes/key/fifths") == "4"


def test_real_symphony_instrument_classifications_and_daniels():
    """B3 + B4: Verify orchestral, Baroque, Italian compound, continuo & Violin divisi classifications."""
    expected = {
        "Harpsichord": ("harp_keyboard", "kbd", 415),
        "Cembalo": ("harp_keyboard", "kbd", 415),
        "Continuo": ("harp_keyboard", "kbd", 418),
        "Basso Continuo": ("harp_keyboard", "kbd", 418),
        "Violoncello Continuo": ("strings", "vc", 630),
        "Violone e Continuo": ("strings", "cb", 640),
        "Harp": ("harp_keyboard", "hp", 400),
        "Violone": ("strings", "cb", 640),
        "Bass Sarrusophone": ("woodwinds", "bn", 136),
        "Traverso 1": ("woodwinds", "fl", 105),
        "Corno inglese": ("woodwinds", "ob", 115),
        "Corno di bassetto": ("woodwinds", "cl", 125),
        "Corni in F": ("brass", "hn", 200),
        "Tromba 1": ("brass", "tpt", 215),
        "Tromba bassa": ("brass", "tpt", 218),
        "Violin 1 div(2)": ("strings", "vln1", 600),
        "Principal Violin": ("strings", "vln1", 600),
        "Principal Violin II": ("strings", "vln2", 610),
        "Violin, II": ("strings", "vln2", 610),
        "Violin - II": ("strings", "vln2", 610),
        "Violin (2)": ("strings", "vln2", 610),
        "Violin 2": ("strings", "vln2", 610),
    }
    for name, (fam, slot, rank) in expected.items():
        c = classify_orchestral_instrument(name)
        assert (c["family"], c["daniels_slot"], c["rank"]) == (fam, slot, rank), f"Mismatch for {name}: {c}"

    baroque_xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Traverso 1</part-name></score-part>
    <score-part id="P2"><part-name>Tromba 1</part-name></score-part>
    <score-part id="P3"><part-name>Bass Sarrusophone</part-name></score-part>
    <score-part id="P4"><part-name>Harpsichord</part-name></score-part>
    <score-part id="P5"><part-name>Violin 1 div(2)</part-name></score-part>
    <score-part id="P6"><part-name>Violone</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P3"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P4"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P5"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
  <part id="P6"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes><note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note></measure></part>
</score-partwise>""".encode("utf-8")
    inst = analyze_orchestral_instrumentation(baroque_xml)
    shorthand = inst["daniels_shorthand"]
    assert "1.0.0.1" in shorthand
    assert "0.1.0.0" in shorthand
    assert "Pno./Kbd." in shorthand
    assert "Hp." not in shorthand
    assert "Voc." not in shorthand


def test_fast_path_tour_archive_zip_opt_true_and_false():
    """Verify O(P) _build_single_part_archive_xml for both optimize_multirests=True and False."""
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><opus xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="op67.xml"/></work>
  <part-list>
    <score-part id="P1"><part-name>Flute 1</part-name></score-part>
    <score-part id="P2"><part-name>Timpani</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <direction placement="above"><direction-type><words>Allegro con brio</words></direction-type><sound tempo="144"/></direction>
      <note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>whole</type></note>
    </measure>
    <measure number="2"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="3"><direction placement="above"><direction-type><rehearsal>A</rehearsal></direction-type></direction><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="4"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>F</sign><line>4</line></clef></attributes>
      <note><rest measure="yes"/><duration>4</duration><voice>1</voice></note>
    </measure>
    <measure number="2"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="3"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
    <measure number="4"><note><rest measure="yes"/><duration>4</duration><voice>1</voice></note></measure>
  </part>
</score-partwise>""".encode("utf-8")

    zbytes, zmeta = build_tour_archive_zip(xml, archive_code="BPO-100B1", optimize_multirests=True)
    assert zmeta["part_count"] == 2
    assert zmeta["tacet_count"] == 1
    with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        for entry in manifest["files"]:
            raw = zf.read(entry["path"])
            assert hashlib.sha256(raw).hexdigest() == entry["sha256"]
            if entry["kind"] == "part_score":
                _assert_xsd(raw, entry["path"])

        timp_root = etree.fromstring(zf.read("parts/02_Timpani.musicxml"))
        assert [ch.tag for ch in timp_root.find("./work")] == ["work-title", "opus"]
        assert timp_root.find("./part/measure[1]/direction/sound").get("tempo") == "144"
        mrs = [
            (i + 1, int(m.findtext("./attributes/measure-style/multiple-rest")))
            for i, m in enumerate(timp_root.findall("./part/measure"))
            if m.findtext("./attributes/measure-style/multiple-rest") is not None
        ]
        assert mrs == [(1, 2), (3, 2)]

    # optimize_multirests=False MUST keep parts un-mutated (no inserted <multiple-rest> or TACET!) while staying XSD-valid
    z_no_opt, _ = build_tour_archive_zip(xml, archive_code="BPO-RAW", optimize_multirests=False)
    with zipfile.ZipFile(io.BytesIO(z_no_opt), "r") as zf2:
        timp_raw = zf2.read("parts/02_Timpani.musicxml")
        _assert_xsd(timp_raw, "tour_zip_no_opt_timpani")
        tr2 = etree.fromstring(timp_raw)
        assert tr2.find(".//multiple-rest") is None
        assert not any("TACET" in (w.text or "") for w in tr2.findall(".//words"))


def test_semver_v100_beta_ordering_channel_isolation_and_update_validation():
    assert parse_version("v0.9.9") < parse_version("v1.0.0-beta1") < parse_version("v1.0.0-beta2") < parse_version("v1.0.0-rc1") < parse_version("v1.0.0")
    assert is_prerelease_tag("v1.0.0-beta1") is True
    assert is_prerelease_tag("v0.9.9") is False

    # Verify FastAPI update validator accepts v1.0.0-beta1 installer URLs cleanly!
    beta_url = "https://github.com/swy2018/graceful-melody/releases/download/v1.0.0-beta1/GracefulMelody-1.0.0-beta1-Setup-x64.exe"
    _validate_update_request(
        DownloadUpdateIn(
            asset_url=beta_url,
            asset_name="GracefulMelody-1.0.0-beta1-Setup-x64.exe",
            sha256_url=beta_url + ".sha256",
        )
    )

    releases = [
        {
            "tag_name": "v0.9.9",
            "prerelease": False,
            "draft": False,
            "html_url": "https://github.com/swy2018/graceful-melody/releases/tag/v0.9.9",
            "assets": [
                {"name": "GracefulMelody-0.9.9-Setup-x64.exe", "browser_download_url": "https://github.com/swy2018/graceful-melody/releases/download/v0.9.9/GracefulMelody-0.9.9-Setup-x64.exe", "size": 100},
                {"name": "GracefulMelody-0.9.9-Setup-x64.exe.sha256", "browser_download_url": "https://github.com/swy2018/graceful-melody/releases/download/v0.9.9/GracefulMelody-0.9.9-Setup-x64.exe.sha256", "size": 10},
            ],
        },
        {
            "tag_name": "v1.0.0-beta1",
            "prerelease": True,
            "draft": False,
            "html_url": "https://github.com/swy2018/graceful-melody/releases/tag/v1.0.0-beta1",
            "assets": [
                {"name": "GracefulMelody-1.0.0-beta1-Setup-x64.exe", "browser_download_url": beta_url, "size": 100},
                {"name": "GracefulMelody-1.0.0-beta1-Setup-x64.exe.sha256", "browser_download_url": beta_url + ".sha256", "size": 10},
            ],
        },
    ]
    stable_res = select_best_release(releases, current_version="0.9.9", channel="stable")
    assert stable_res["latest_version"] == "0.9.9"
    assert stable_res["update_available"] is False

    beta_res = select_best_release(releases, current_version="0.9.9", channel="beta")
    assert beta_res["latest_version"] == "1.0.0-beta1"
    assert beta_res["update_available"] is True
