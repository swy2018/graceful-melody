"""Tests for orchestral music theory knowledge base & real sample filename resolution."""

from __future__ import annotations

import pytest

from symscore.theory import load_theory


@pytest.mark.parametrize(
    ("filename", "expected_id"),
    [
        ("v1.pdf", "violin_1"),
        ("VIOLIN1.pdf", "violin_1"),
        ("V1.pdf", "violin_1"),
        ("v2.pdf", "violin_2"),
        ("Violin3.pdf", "violin_3"),
        ("vola.pdf", "viola_1"),
        ("vola2.pdf", "viola_2"),
        ("Viola3.pdf", "viola_3"),
        ("CELL.pdf", "cello_1"),
        ("Cello2.pdf", "cello_2"),
        ("cello&bass.pdf", "cello_and_bass"),
        ("BBASSI.pdf", "contrabass"),
        ("bass.pdf", "contrabass"),
        ("horn12 in c.pdf", "horn_c_basso"),
        ("Horn.pdf", "horn_f"),
        ("oboe12.pdf", "oboe"),
        ("clarinet.pdf", "clarinet_bb"),
        ("Bassoon.pdf", "bassoon"),
        ("Timpani.pdf", "timpani"),
        ("Trumpet.pdf", "trumpet_bb"),
    ],
)
def test_resolve_real_sample_filenames(filename: str, expected_id: str) -> None:
    theory = load_theory()
    inst = theory.resolve_instrument(filename)
    assert inst is not None, f"Failed to resolve {filename}"
    assert inst.id == expected_id


@pytest.mark.parametrize(
    ("raw", "expected_semantic"),
    [
        ("mit Dämpfer", "strings.mute_on"),
        ("avec sourdine", "strings.mute_on"),
        ("с сурдиной", "strings.mute_on"),
        ("am Steg", "strings.sul_ponticello"),
        ("у подставки", "strings.sul_ponticello"),
        ("au talon", "strings.bow_frog"),
        ("à la pointe", "strings.bow_tip"),
        ("geteilt", "ensemble.divisi"),
        ("раздельно", "ensemble.divisi"),
        ("zu 2", "ensemble.a_due"),
        ("Ц.", "structure.rehearsal_mark_ru"),
        ("V.S.", "structure.volti_subito"),
        ("come sopra", "structure.shorthand_come_sopra"),
    ],
)
def test_multilingual_marking_normalization(raw: str, expected_semantic: str) -> None:
    theory = load_theory()
    spec = theory.normalize_marking(raw)
    assert spec is not None
    assert spec.semantic_id == expected_semantic


def test_german_key_parsing() -> None:
    theory = load_theory()
    assert theory.parse_german_key("h-moll") == "B minor"
    assert theory.parse_german_key("B-dur") == "B- major"
    assert theory.parse_german_key("e-moll") == "E minor"
    assert theory.parse_german_key("Es-dur") == "E- major"
    assert theory.parse_german_key("Fis-moll") == "F# minor"


@pytest.mark.parametrize("name", ["Full Score", "Score.musicxml", "Concerto - Full Score.pdf", "B Sharp", "Cellophane"])
def test_work_titles_do_not_select_an_instrument_by_partial_word(name):
    assert load_theory().resolve_instrument(name) is None


@pytest.mark.parametrize("name", ["Bass Drum", "Bass Drum 2", "大鼓", "Snare Drum"])
def test_unpitched_drums_are_not_bowed_basses(name):
    instrument = load_theory().resolve_instrument(name)
    assert instrument and instrument.id == "percussion" and not instrument.pitched


def test_unknown_german_tonics_are_not_musical_keys():
    assert load_theory().parse_german_key("xyz-moll") is None
    assert load_theory().parse_german_key("C-dur") == "C major"
