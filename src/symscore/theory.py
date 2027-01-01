"""Executable orchestral music theory & multilingual notation knowledge base."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any


_NATURAL_TONICS = frozenset("ABCDEFG")


def _find_knowledge_path() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "knowledge" / "orchestral_theory.json"
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("Could not locate knowledge/orchestral_theory.json")


@dataclass(frozen=True)
class InstrumentSpec:
    id: str
    name_en: str
    name_zh: str
    family: str
    score_order: int
    clef: str
    transposition_semitones: int
    transposition_diatonic: int
    pitched: bool
    aliases: tuple[str, ...]
    key_signature_exempt: bool = False
    transpose_exempt: bool = False
    range_midi: tuple[int, int] | None = None
    historical_old_bass_clef_semitone_delta: int = 0
    historical_treble_after_bass_8vb: bool = False


@dataclass(frozen=True)
class MarkingSpec:
    semantic_id: str
    category: str
    canonical: str
    zh: str
    smufl: str | None
    variants: tuple[str, ...]


class TheoryKnowledge:
    def __init__(self, raw: dict[str, Any]) -> None:
        self.raw = raw
        self.instruments: tuple[InstrumentSpec, ...] = tuple(
            InstrumentSpec(
                id=item["id"],
                name_en=item["name_en"],
                name_zh=item["name_zh"],
                family=item["family"],
                score_order=int(item["score_order"]),
                clef=item["clef"],
                transposition_semitones=int(item["transposition_semitones"]),
                transposition_diatonic=int(item["transposition_diatonic"]),
                pitched=bool(item["pitched"]),
                aliases=tuple(a.lower() for a in item["aliases"]),
                key_signature_exempt=bool(item.get("key_signature_exempt", False)),
                transpose_exempt=bool(item.get("transpose_exempt", False)),
                range_midi=tuple(item["range_midi"]) if item.get("range_midi") else None,
                historical_old_bass_clef_semitone_delta=int(
                    item.get("historical_old_bass_clef_semitone_delta", 0)
                ),
                historical_treble_after_bass_8vb=bool(
                    item.get("historical_treble_after_bass_8vb", False)
                ),
            )
            for item in raw["instruments"]
        )
        self.instruments_by_id: dict[str, InstrumentSpec] = {
            inst.id: inst for inst in self.instruments
        }
        self.markings: tuple[MarkingSpec, ...] = tuple(
            MarkingSpec(
                semantic_id=m["semantic_id"],
                category=m["category"],
                canonical=m["canonical"],
                zh=m["zh"],
                smufl=m.get("smufl"),
                variants=tuple(v.lower() for v in m["variants"]),
            )
            for m in raw["multilingual_markings"]
        )
        self.german_pitch_aliases: dict[str, str] = dict(raw["german_pitch_aliases"])
        self.validation_policy: dict[str, Any] = dict(raw["validation_policy"])
        self.jianpu_rules: dict[str, Any] = dict(raw["jianpu_rules"])

        # Precompute normalized alias lookup ordered longest-first for substring matching.
        self._alias_exact: dict[str, InstrumentSpec] = {}
        self._alias_pairs: list[tuple[str, InstrumentSpec]] = []
        for inst in self.instruments:
            for key in (inst.id, inst.name_en.lower(), inst.name_zh.lower(), *inst.aliases):
                norm = _norm_label(key)
                self._alias_exact.setdefault(norm, inst)
                self._alias_pairs.append((norm, inst))
        self._alias_pairs.sort(key=lambda x: len(x[0]), reverse=True)

        self._marking_exact: dict[str, MarkingSpec] = {}
        self._marking_pairs: list[tuple[str, MarkingSpec]] = []
        for m in self.markings:
            for v in (m.canonical.lower(), m.zh.lower(), *m.variants):
                nv = _norm_marking(v)
                self._marking_exact.setdefault(nv, m)
                self._marking_pairs.append((nv, m))
        self._marking_pairs.sort(key=lambda x: len(x[0]), reverse=True)

    def resolve_instrument(self, label: str) -> InstrumentSpec | None:
        """Resolve an orchestral instrument from part name, header text, or filename."""
        if not label or not label.strip():
            return None
        cleaned = Path(label).stem if label.lower().endswith((".pdf", ".musicxml", ".xml", ".mxl", ".mscz")) else label
        norm = _norm_label(cleaned)
        if norm in self._alias_exact:
            return self._alias_exact[norm]
        # Token-boundary match first so "v1" doesn't collide with unrelated words.
        for alias, inst in self._alias_pairs:
            if len(alias) <= 2:
                if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", norm):
                    return inst
            elif alias in norm:
                # "cor" in "score" and "harp" in "sharp" are not instruments.
                # Allow desk numbers such as Horn12 and labels embedded in Chinese.
                if re.search(r"[\u3400-\u9fff]", alias):
                    return inst
                letters = "a-zÀ-ÖØ-öø-ÿа-яё"
                if re.search(rf"(?<![{letters}]){re.escape(alias)}(?![{letters}])", norm):
                    return inst
        return None

    def normalize_marking(self, text: str) -> MarkingSpec | None:
        """Normalize a DE/FR/IT/RU/EN/ZH orchestral marking to its canonical semantic tag."""
        if not text or not text.strip():
            return None
        norm = _norm_marking(text)
        if norm in self._marking_exact:
            return self._marking_exact[norm]
        for variant, spec in self._marking_pairs:
            if len(variant) >= 3 and re.search(
                rf"(?<![a-zа-яё]){re.escape(variant)}(?![a-zа-яё])", norm
            ):
                return spec
        return None

    def parse_german_key(self, text: str) -> str | None:
        """Convert German key notation like 'h-moll', 'Es-dur', 'Fis-moll' to music21 key string."""
        m = re.match(r"^\s*([A-Za-z]+)\s*[- ]?\s*(dur|moll)\s*$", text.strip(), re.IGNORECASE)
        if not m:
            return None
        tonic_raw, mode_raw = m.group(1), m.group(2).lower()
        tonic_cap = tonic_raw[0].upper() + tonic_raw[1:].lower()
        if tonic_cap not in self.german_pitch_aliases and tonic_cap not in _NATURAL_TONICS:
            return None
        pitch = self.german_pitch_aliases.get(tonic_cap, tonic_cap)
        mode = "major" if mode_raw == "dur" else "minor"
        return f"{pitch} {mode}"


def _norm_label(text: str) -> str:
    s = text.strip().lower().replace("_", " ").replace("-", " ")
    s = re.sub(r"\s+", " ", s)
    return s


def _norm_marking(text: str) -> str:
    s = text.strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s


@lru_cache(maxsize=1)
def load_theory() -> TheoryKnowledge:
    path = _find_knowledge_path()
    with path.open("r", encoding="utf-8") as f:
        return TheoryKnowledge(json.load(f))
