"""Integration tests for PDF audit & OMR page prep against her real sample PDFs."""

from __future__ import annotations

from pathlib import Path

import pytest

from symscore.pdf_prep import audit_pdf, prepare_omr_pages
from symscore.symbol_dict import SymbolDictionary

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


@pytest.mark.skipif(not SAMPLES.is_dir(), reason="Sample PDFs not present")
def test_audit_real_sample_pdfs() -> None:
    # 1. Vivaldi full score: crisp vector, page 1 is music
    vivaldi = audit_pdf(SAMPLES / "维瓦尔第G小调157" / "维瓦尔第RV157总谱.pdf", max_pages=2)
    assert vivaldi.pdf_type == "vector"
    assert 0 in vivaldi.music_page_indices

    # 2. Mendelssohn Sym 10 v1: page 1 is title cover -> must be skipped! page 2 is music
    sym10 = audit_pdf(SAMPLES / "11.30弦乐乐谱" / "第十交响曲" / "v1.pdf", max_pages=2)
    assert sym10.pages[0].kind == "cover_or_text"
    assert sym10.pages[1].kind == "music"

    # 3. Britten Simple Symphony parts PDF: page 2 (index 1) is blank -> must be skipped!
    britten = audit_pdf(SAMPLES / "11.30弦乐乐谱" / "布里顿：简谱交响曲  分谱  PDF.pdf", max_pages=3)
    assert britten.pages[1].kind == "blank"


@pytest.mark.skipif(not SAMPLES.is_dir(), reason="Sample PDFs not present")
def test_prepare_oversized_elgar_and_handwritten_masicong(tmp_path: Path) -> None:
    # Elgar v1 is 5964x8130 scanned -> should normalize down to 2200px width & detect staff regions
    elgar_prep = prepare_omr_pages(
        SAMPLES / "11.30弦乐乐谱" / "埃尔加小夜曲" / "v1.pdf",
        tmp_path / "elgar",
        pages=[1],
        target_width=2200,
    )
    assert len(elgar_prep["rendered_pages"]) == 1
    rp = elgar_prep["rendered_pages"][0]
    assert 2180 <= rp["width"] <= 2220
    assert len(rp["staff_regions"]) >= 6

    # Ma Sicong handwritten manuscript: detects music staves & allows custom symbol crop capture!
    ms_prep = prepare_omr_pages(
        SAMPLES / "11.30弦乐乐谱" / "马思聪 思乡曲 分谱（弦乐队版）.pdf",
        tmp_path / "masicong",
        pages=[1],
        target_width=2200,
        clean_pencil_noise=True,
    )
    assert len(ms_prep["rendered_pages"]) == 1
    assert len(ms_prep["rendered_pages"][0]["staff_regions"]) >= 6

    sdict = SymbolDictionary(base_dir=tmp_path / "kb")
    entry = sdict.add_entry(
        raw_label="III 3 V",
        canonical="sul D, 3rd finger, up-bow",
        zh_meaning="D弦三指上弓",
        category="violin_handwriting",
        origin_style="Ma Sicong manuscript",
        source_image=ms_prep["rendered_pages"][0]["image_path"],
        bbox=(200, 350, 420, 480),
    )
    assert (tmp_path / "kb" / entry["crop_path"]).is_file()
    assert len(sdict.lookup("D弦")) == 1

@pytest.mark.skipif(not SAMPLES.is_dir(), reason="Sample PDFs not present")
def test_continuous_book_keeps_skewed_staff_but_skips_part_covers(tmp_path):
    path=SAMPLES/"11.30弦乐乐谱"/"布里顿：简谱交响曲  分谱  PDF.pdf"
    book=audit_pdf(path,max_pages=13)
    assert book.pages[4].kind=="music"
    assert book.pages[12].kind=="cover_or_text"
    assert book.pages[4].source_image_size is not None
    assert book.music_page_indices==list(range(2,11))
    for width in (1800,2480):
        read=prepare_omr_pages(path,tmp_path/str(width),pages=[5,13],target_width=width)
        assert [p["page"] for p in read["rendered_pages"]]==[5]
        assert [p["page"] for p in read["skipped_pages"]]==[13]
        assert Path(read["rendered_pages"][0]["image_path"]).stat().st_size>20000
