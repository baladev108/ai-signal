"""Render the AI Signal mark (rounded square + 3 signal bars + 4-point spark) to PNG icons for the PWA.

Needs Pillow (not a runtime dependency; the PNGs are committed in aisignal/icons/).
Usage: python3 scripts/make_icons.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "aisignal" / "icons"
INK, WHITE, AMBER = "#1d1d1f", "#ffffff", "#ffb000"
SS = 4  # supersampling for crisp edges
BARS = [(7, 18, 7, WHITE), (14, 13, 12, WHITE), (21, 8, 17, AMBER)]
SPARK = [(23, 2.5), (24.2, 5.8), (27.5, 7), (24.2, 8.2), (23, 11.5), (21.8, 8.2), (18.5, 7), (21.8, 5.8)]


def mark(size: int, rounded: bool, inset: float = 0.0) -> Image.Image:
    """Logo geometry (32x32 units) scaled to size. rounded=True: rounded square on transparent canvas.
    rounded=False: full-bleed square, artwork shrunk by inset (fraction of size) on every side."""
    big = size * SS
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if rounded:
        s, off = big / 32, 0.0
        d.rounded_rectangle([1 * s, 1 * s, 31 * s, 31 * s], radius=7 * s, fill=INK)
    else:
        s = big * (1 - 2 * inset) / 32
        off = big * inset
        d.rectangle([0, 0, big, big], fill=INK)
    for x, y0, h, col in BARS:
        d.rounded_rectangle([off + x * s, off + y0 * s, off + (x + 4) * s, off + (y0 + h) * s], radius=1 * s, fill=col)
    d.polygon([(off + a * s, off + b * s) for a, b in SPARK], fill=AMBER)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    mark(192, True).save(OUT / "icon-192.png", optimize=True)
    mark(512, True).save(OUT / "icon-512.png", optimize=True)
    # iOS applies its own corner mask and fills transparency with black -> full-bleed square, no transparency
    mark(180, False, 0.06).convert("RGB").save(OUT / "apple-touch-icon.png", optimize=True)
    # Android adaptive icon: full-bleed with the artwork inside the safe zone
    mark(512, False, 0.12).convert("RGB").save(OUT / "icon-maskable-512.png", optimize=True)
    print(sorted(p.name for p in OUT.iterdir()))


if __name__ == "__main__":
    main()
