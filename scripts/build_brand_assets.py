"""Generate final minimalist brand assets for 丝竹雅韵 (Graceful Melody) v0.1.0 using approved Logo A (宣纸水墨 + 朱砂小印)."""

from __future__ import annotations

import shutil
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOGO_A = PROJECT_ROOT / "assets" / "brand" / "app_logo.png"


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = [
        PROJECT_ROOT / "flutter_app" / "assets" / "fonts" / ("NotoSansSC-Bold.ttf" if bold else "NotoSansSC-Medium.ttf"),
        Path(r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc"),
    ]
    for c in candidates:
        if c.is_file():
            return ImageFont.truetype(str(c), size)
    return ImageFont.load_default()


def main() -> None:
    assert LOGO_A.is_file(), f"Missing approved Logo A: {LOGO_A}"

    brand_dir = PROJECT_ROOT / "assets" / "brand"
    flutter_brand_dir = PROJECT_ROOT / "flutter_app" / "assets" / "brand"
    installer_assets = PROJECT_ROOT / "installer" / "assets"
    runner_res = PROJECT_ROOT / "flutter_app" / "windows" / "runner" / "resources"
    for d in (brand_dir, flutter_brand_dir, installer_assets, runner_res):
        d.mkdir(parents=True, exist_ok=True)

    logo_512 = Image.open(LOGO_A).convert("RGBA").resize((512, 512), Image.Resampling.LANCZOS)
    logo_512.save(brand_dir / "app_logo.png")
    logo_512.save(installer_assets / "app_icon_512.png")

    logo_256 = logo_512.resize((256, 256), Image.Resampling.LANCZOS)
    logo_256.save(flutter_brand_dir / "app_logo.png")

    # Multi-resolution Windows .ico (16..256)
    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    logo_256.save(installer_assets / "app_icon.ico", format="ICO", sizes=ico_sizes)
    shutil.copy2(installer_assets / "app_icon.ico", runner_res / "app_icon.ico")

    # Inno Setup WizardSmallImage (110x116 24-bit BMP on clean white background)
    small = Image.new("RGB", (110, 116), (255, 255, 255))
    icon_94 = logo_512.resize((94, 94), Image.Resampling.LANCZOS)
    small.paste(icon_94, (8, 11), icon_94)
    small.save(installer_assets / "wizard_small.bmp", format="BMP")
    small.save(installer_assets / "wizard_small.png", format="PNG")

    # Minimalist Inno Setup WizardImage (328x628 24-bit BMP — obsidian lacquer + Logo A Xuan-ink seal + gold staff)
    W, H = 328, 628
    side = Image.new("RGBA", (W, H), (23, 26, 30, 255))  # #171A1E
    draw = ImageDraw.Draw(side)

    for y in range(420, H):
        t = (y - 420) / (H - 420)
        r = int(23 + 30 * (t ** 1.7))
        g = int(26 - 5 * (t ** 1.5))
        b = int(30 - 4 * (t ** 1.5))
        draw.line([(0, y), (W, y)], fill=(r, g, b, 255))

    staff_y0 = 430
    for i in range(5):
        yy = staff_y0 + i * 16
        draw.line([(36, yy), (W - 36, yy)], fill=(212, 175, 106, 58), width=1)
    draw.rectangle((36, staff_y0, 39, staff_y0 + 64), fill=(168, 34, 46, 225))

    seal = logo_512.resize((112, 112), Image.Resampling.LANCZOS)
    side.paste(seal, ((W - 112) // 2, 128), seal)

    f_zh = _load_font(28, bold=True)
    f_en = _load_font(13, bold=False)
    f_meta = _load_font(11, bold=False)

    zh = "丝竹雅韵"
    bb = draw.textbbox((0, 0), zh, font=f_zh)
    draw.text(((W - (bb[2] - bb[0])) // 2, 262), zh, font=f_zh, fill=(247, 243, 234, 255))

    en = "GRACEFUL MELODY"
    bb2 = draw.textbbox((0, 0), en, font=f_en)
    draw.text(((W - (bb2[2] - bb2[0])) // 2, 304), en, font=f_en, fill=(212, 175, 106, 225))

    ver = "v0.1.2  ·  GNU GPL v3.0"
    bb3 = draw.textbbox((0, 0), ver, font=f_meta)
    draw.text(((W - (bb3[2] - bb3[0])) // 2, 330), ver, font=f_meta, fill=(158, 155, 147, 210))

    sub = "Orchestral OMR · Built-in MuseScore 4"
    bb4 = draw.textbbox((0, 0), sub, font=f_meta)
    draw.text(((W - (bb4[2] - bb4[0])) // 2, H - 36), sub, font=f_meta, fill=(200, 194, 182, 195))

    side_rgb = side.convert("RGB")
    side_rgb.save(installer_assets / "wizard_side.bmp", format="BMP")
    side_rgb.save(installer_assets / "wizard_side.png", format="PNG")
    side_rgb.save(brand_dir / "installer_sidebar.png", format="PNG")

    print("Logo A (宣纸水墨 + 朱砂小印) brand assets generated cleanly.")


if __name__ == "__main__":
    main()
