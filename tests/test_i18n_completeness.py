"""Strict 10-language conservatory-dictionary i18n completeness, placeholder, script, and glossary audit."""

from __future__ import annotations

import json
import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
I18N_DIR = REPO_ROOT / "knowledge" / "i18n"
GLOSSARY_PATH = I18N_DIR / "glossary.json"
CATALOG_PATH = I18N_DIR / "ui_strings.json"

ALL_10_LANGS = ("zh_CN", "zh_TW", "en", "ja", "ko", "fr", "de", "it", "es", "ru")
WESTERN_LANGS = ("en", "fr", "de", "it", "es", "ru")

_PLACEHOLDER_RE = re.compile(r"%[1-9]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\u3040-\u30ff\uac00-\ud7af]")
_HANZI_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")

# High-confidence Simplified-only characters that MUST NEVER appear in zh_TW
_SIMPLIFIED_FORBIDDEN_IN_ZHTW = set(
    "丝韵总谱节号调实记输导优软撤设激内链页图盘删认执识扫对网离览进检帧库乐声简连线"
)
# Mainland IT vocabulary that MUST NOT leak into Taiwan/HK zh_TW
_PRC_TERMS_FORBIDDEN_IN_ZHTW = (
    "默認", "文件夾", "導出", "導入", "優化", "軟件", "激活碼", "內存", "剪貼板", "信息", "網絡", "打印",
)
# Simplified-only Chinese chars that are NOT valid Japanese JIS X 0208 / Joyo kanji
_SIMPLIFIED_FORBIDDEN_IN_JA = set("丝韵谱节调输导优软撤激链盘删执识扫网离览乐简连线")


def test_glossary_covers_all_10_languages_cleanly():
    assert GLOSSARY_PATH.is_file(), f"Missing {GLOSSARY_PATH}"
    g = json.loads(GLOSSARY_PATH.read_text(encoding="utf-8"))
    langs = [x["code"] for x in g["_meta"]["languages"]]
    assert tuple(langs) == ALL_10_LANGS
    assert len(g["terms"]) >= 40
    for term_key, mapping in g["terms"].items():
        for lc in ALL_10_LANGS:
            val = mapping.get(lc, "")
            assert isinstance(val, str) and val.strip(), f"Missing glossary term {term_key} for {lc}"
        # Ensure Western languages in glossary contain zero CJK characters
        for lc in WESTERN_LANGS:
            assert not _CJK_RE.search(mapping[lc]), f"CJK leak in glossary {term_key}[{lc}]: {mapping[lc]}"


def test_ui_strings_catalog_100pct_complete_and_dictionary_verified():
    assert CATALOG_PATH.is_file(), f"Missing {CATALOG_PATH}"
    cat = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    assert tuple(cat.get("languages", [])) == ALL_10_LANGS
    entries = cat.get("entries")
    assert isinstance(entries, list) and len(entries) >= 950

    missing_or_empty = []
    ph_mismatches = []
    western_cjk_leaks = []
    zhtw_simp_leaks = []
    zhtw_prc_leaks = []
    ko_hanzi_leaks = []
    ja_simp_leaks = []

    for idx, row in enumerate(entries):
        zh_cn = row.get("zh_CN", "")
        zh_phs = sorted(_PLACEHOLDER_RE.findall(zh_cn))
        for lc in ALL_10_LANGS:
            val = row.get(lc)
            if not isinstance(val, str) or not val.strip():
                missing_or_empty.append((idx, lc))
                continue
            if lc not in ("zh_CN", "en"):
                phs = sorted(_PLACEHOLDER_RE.findall(val))
                if phs != zh_phs:
                    ph_mismatches.append((idx, lc, zh_phs, phs, val[:80]))
            if lc in WESTERN_LANGS and _CJK_RE.search(val):
                # Only allow explicit Chinese title quote in About inspiration string if present
                if "燕云" not in val and "丝竹" not in val and "絲竹" not in val:
                    western_cjk_leaks.append((idx, lc, val[:80]))
            if lc == "zh_TW":
                bad_ch = [ch for ch in val if ch in _SIMPLIFIED_FORBIDDEN_IN_ZHTW]
                if bad_ch:
                    zhtw_simp_leaks.append((idx, "".join(sorted(set(bad_ch))), val[:80]))
                for prc in _PRC_TERMS_FORBIDDEN_IN_ZHTW:
                    if prc in val:
                        zhtw_prc_leaks.append((idx, prc, val[:80]))
            if lc == "ko" and _HANZI_RE.search(val):
                ko_hanzi_leaks.append((idx, val[:80]))
            if lc == "ja":
                bad_j = [ch for ch in val if ch in _SIMPLIFIED_FORBIDDEN_IN_JA]
                if bad_j:
                    ja_simp_leaks.append((idx, "".join(sorted(set(bad_j))), val[:80]))

    assert not missing_or_empty, f"Missing/empty translations (first 10): {missing_or_empty[:10]}"
    assert not ph_mismatches, f"Placeholder mismatches (first 10): {ph_mismatches[:10]}"
    assert not western_cjk_leaks, f"CJK leaks in Western languages (first 10): {western_cjk_leaks[:10]}"
    assert not zhtw_simp_leaks, f"Simplified Chinese leaks in zh_TW (first 10): {zhtw_simp_leaks[:10]}"
    assert not zhtw_prc_leaks, f"PRC IT terms in zh_TW (first 10): {zhtw_prc_leaks[:10]}"
    assert not ko_hanzi_leaks, f"Hanzi leaks in ko (first 10): {ko_hanzi_leaks[:10]}"
    assert not ja_simp_leaks, f"Simplified Chinese leaks in ja (first 10): {ja_simp_leaks[:10]}"

    # Spot-check critical conservatory musical terms against authoritative translations (anti-machine-translation gate)
    by_en = {row["en"]: row for row in entries}
    assert "Répliques" in by_en.get("Generate Orchestral Cue Notes", {}).get("fr", "") or "répliques" in by_en.get("Generate Orchestral Cue Notes", {}).get("fr", "")
    assert "Stichnoten" in by_en.get("Generate Orchestral Cue Notes", {}).get("de", "")
    assert "Реплики" in by_en.get("Generate Orchestral Cue Notes", {}).get("ru", "") or "реплик" in by_en.get("Generate Orchestral Cue Notes", {}).get("ru", "")
    assert "キュー音符" in by_en.get("Generate Orchestral Cue Notes", {}).get("ja", "")
    assert "큐 음표" in by_en.get("Generate Orchestral Cue Notes", {}).get("ko", "")
    assert "Note guida" in by_en.get("Generate Orchestral Cue Notes", {}).get("it", "") or "note guida" in by_en.get("Generate Orchestral Cue Notes", {}).get("it", "")
    assert "Notas guía" in by_en.get("Generate Orchestral Cue Notes", {}).get("es", "") or "notas guía" in by_en.get("Generate Orchestral Cue Notes", {}).get("es", "")


def test_windows_and_macos_packagers_bundle_all_10_locales_and_i18n():
    win_py = (REPO_ROOT / "installer" / "build_installer_v2.py").read_text(encoding="utf-8")
    for tok in ("zh_cn", "zh_tw", "_ja", "_ko", "_fr", "_de", "_it", "_es", "_ru"):
        assert tok in win_py, f"Windows packager missing locale keep token: {tok}"
    assert "ui_strings.json" in win_py

    mac_sh = (REPO_ROOT / "installer" / "macos" / "build_macos_dmg.sh").read_text(encoding="utf-8")
    assert "ui_strings.json" in mac_sh
