"""Score input from phone cameras, exported transparent PNGs and scanned PDF books."""

import pytest
from PIL import Image, ImageDraw

from symscore.pdf_prep import prepare_omr_pages


def test_phone_orientation_before_staff_detection(tmp_path):
    path = tmp_path / "谱架拍照.jpg"
    photo = Image.new("RGB", (2180, 1580), "white")
    draw = ImageDraw.Draw(photo)
    # EXIF orientation 6 describes a portrait shot stored on its side.
    for i in range(5):
        draw.line((300 + 18 * i, 60, 300 + 18 * i, 1510), fill="black", width=4)
    exif = Image.Exif()
    exif[274] = 6
    photo.save(path, quality=95, exif=exif)
    original = path.read_bytes()
    result = prepare_omr_pages(path, tmp_path / "pages", target_width=1800)
    assert path.read_bytes() == original
    assert len(result["rendered_pages"]) == 1
    pg = result["rendered_pages"][0]
    assert pg["width"] == 1800 and pg["height"] > pg["width"]
    with Image.open(pg["image_path"]) as gray:
        assert min(gray.crop((130, 330, 1660, 450)).getextrema()) < 20
        assert max(gray.crop((125, 50, 1670, 240)).getextrema()) == 255
        assert sum(all(gray.getpixel((x, y)) < 60 for x in (150, 888, 1640)) for y in range(320, 455)) >= 10


def test_transparent_scan_uses_paper_white(tmp_path):
    src = tmp_path / "透明.png"
    im = Image.new("RGBA", (1600, 1900), (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle((100, 420, 1300, 440), fill=(0, 0, 0, 255))
    im.save(src)
    page = prepare_omr_pages(src, tmp_path / "out", target_width=1800)["rendered_pages"][0]
    with Image.open(page["image_path"]) as result:
        assert result.getpixel((50, 30)) == 255
        assert result.width == 1800
        assert result.getpixel((650, 485)) == 0


def test_invalid_page_in_single_photo_is_not_silently_replaced(tmp_path):
    path = tmp_path / "part.png"
    Image.new("L", (400, 600), 255).save(path)
    with pytest.raises(ValueError, match="页"):
        prepare_omr_pages(path, tmp_path / "pages", pages=[2])
    assert not list((tmp_path / "pages").glob("*.png"))


def _scan_book(tmp_path):
    pages = []
    for index in range(3):
        page = Image.new("L", (480, 640), 255)
        draw = ImageDraw.Draw(page)
        for line in range(5):
            y = 90 + 140 * index + line * 12
            draw.line((30, y, 450, y), fill=0, width=4)
        pages.append(page)
    book = tmp_path / "乐团合订.TIFF"
    pages[0].save(book, save_all=True, append_images=pages[1:])
    return book


def test_multipage_tiff_document_preserves_page_numbers_and_images(tmp_path):
    src = _scan_book(tmp_path)
    original = src.read_bytes()
    rendered = prepare_omr_pages(src, tmp_path / "all", target_width=480, skip_non_music=False)["rendered_pages"]
    assert [p["page"] for p in rendered] == [1, 2, 3]
    for index, page in enumerate(rendered):
        with Image.open(page["image_path"]) as image:
            assert image.getpixel((170, 90 + 140 * index)) < 10
            assert image.getpixel((170, 90 + 140 * ((index + 1) % 3))) == 255
    chosen = prepare_omr_pages(src, tmp_path / "pick", pages=[2, 3], target_width=480)["rendered_pages"]
    assert [p["page"] for p in chosen] == [2, 3]
    assert src.read_bytes() == original
    with pytest.raises(ValueError, match="页"):
        prepare_omr_pages(src, tmp_path / "bad", pages=[2, 4], target_width=480)
    assert not list((tmp_path / "bad").glob("*.png"))


def test_multipage_tiff_jianpu_and_page_range(tmp_path):
    from symscore.jianpu_omr import _load_bgr_pages

    src = _scan_book(tmp_path)
    pages = _load_bgr_pages(src, pages=[2, 3])
    assert len(pages) == 2
    for idx, img in enumerate(pages, 1):
        height, width, channels = img.shape
        assert width == 1800 and channels == 3
        assert max(img[int((92 + idx * 140) * height / 640), width // 2]) < 30
    with pytest.raises(ValueError, match="页"):
        _load_bgr_pages(src, [1, 4])


def test_compare_tiff_page_limit(tmp_path, monkeypatch):
    import io

    from fastapi.testclient import TestClient
    import symscore.web.app as web
    from symscore.web.app import app

    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    client = TestClient(app)
    src = _scan_book(tmp_path)
    res = client.post("/api/omr/prepare-compare", files={"file": (src.name, src.read_bytes())},
                      data={"max_pages": "2"})
    assert res.status_code == 200, res.text
    assert [pg["page"] for pg in res.json()["pages"]] == [1, 2]
    for pg in res.json()["pages"]:
        with Image.open(io.BytesIO(client.get(pg["url"]).content)) as image:
            assert image.width == 1600 and image.height > 2000


def test_compare_prepared_page_does_not_alias_uploaded_page(tmp_path, monkeypatch):
    import io

    from fastapi.testclient import TestClient
    import symscore.web.app as web
    from symscore.web.app import app

    monkeypatch.setattr(web, "RUNS_DIR", tmp_path)
    src = tmp_path / "page_001.png"
    Image.new("RGB", (480, 640), "white").save(src)
    client = TestClient(app)
    res = client.post("/api/omr/prepare-compare", files={"file": (src.name, src.read_bytes())})
    assert res.status_code == 200
    row, = res.json()["pages"]
    with Image.open(io.BytesIO(client.get(row["url"]).content)) as result:
        assert result.width == 1600 and result.mode == "L"
