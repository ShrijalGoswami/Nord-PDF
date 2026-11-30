"""Draw the Nord PDF logo (same geometry as static/img/logo.svg) and write the app icons.

    nordpdf.ico   multi-resolution Windows icon (exe, window, taskbar, setup window)
    nordpdf.png   256 px preview

Drawn at 1024 px with real gradients, then downsampled for crisp anti-aliased small sizes.
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
OUT = HERE / "nordpdf.ico"

NAVY, BLUE = (0x1B, 0x2A, 0x55), (0x34, 0x57, 0xF5)
FOLD, STAR = (0xC9, 0xD5, 0xFF), (0x7F, 0xE6, 0xD6)


def gradient(size: int, c0, c1) -> Image.Image:
    """Diagonal top-left -> bottom-right gradient (like SVG x1=0 y1=0 x2=1 y2=1)."""
    t = np.add.outer(np.arange(size), np.arange(size)) / (2 * (size - 1))
    rgb = np.stack([c0[i] + (c1[i] - c0[i]) * t for i in range(3)], axis=-1)
    return Image.fromarray(rgb.astype(np.uint8), "RGB").convert("RGBA")


def draw(size: int = 1024, star: bool = True) -> Image.Image:
    k = size / 64  # SVG viewBox is 64x64
    P = lambda pts: [(x * k, y * k) for x, y in pts]  # noqa: E731
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    tile_mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(tile_mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=15 * k, fill=255)
    im.paste(gradient(size, NAVY, BLUE), (0, 0), tile_mask)

    page = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(page)
    d.rounded_rectangle([17 * k, 11 * k, 47 * k, 53 * k], radius=3 * k, fill=255)
    d.polygon(P([(38, 0), (64, 0), (64, 20), (47, 20), (38, 11)]), fill=0)  # cut the top-right corner
    im.paste((255, 255, 255, 255), (0, 0), page)
    ImageDraw.Draw(im).polygon(P([(38, 11), (38, 20), (47, 20)]), fill=FOLD + (255,))

    n_mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(n_mask).polygon(P([(22.5, 46), (22.5, 25), (27.5, 25), (36.5, 37.6), (36.5, 25), (41.5, 25),
                                      (41.5, 46), (36.5, 46), (27.5, 33.4), (27.5, 46)]), fill=255)
    im.paste(gradient(size, NAVY, BLUE), (0, 0), n_mask)

    if star:  # the north star (dropped at 16 px, where it would only be noise)
        ImageDraw.Draw(im).polygon(P([(50, 3.5), (51.9, 10.1), (58.5, 12), (51.9, 13.9), (50, 20.5), (48.1, 13.9),
                                      (41.5, 12), (48.1, 10.1)]), fill=STAR + (255,))
    return im


if __name__ == "__main__":
    big = draw(1024)
    small = draw(1024, star=False)
    frames = [(big if s >= 24 else small).resize((s, s), Image.LANCZOS) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)]
    frames[-1].save(OUT, sizes=[f.size for f in frames], append_images=frames[:-1])
    big.resize((256, 256), Image.LANCZOS).save(OUT.with_suffix(".png"))
    print("wrote", OUT)
