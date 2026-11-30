"""Draw the app icon (multi-resolution .ico) used for PDFeditor.exe."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "pdfeditor.ico"


def draw(size: int = 512) -> Image.Image:
    s = size / 32
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=int(7 * s), fill=(52, 87, 245, 255))
    # page with folded corner
    page = [(9.5 * s, 6 * s), (19 * s, 6 * s), (24 * s, 11 * s), (24 * s, 26 * s), (9.5 * s, 26 * s)]
    d.polygon(page, fill=(255, 255, 255, 255))
    d.polygon([(19 * s, 6 * s), (19 * s, 11 * s), (24 * s, 11 * s)], fill=(200, 212, 255, 255))
    for y, x1 in ((16, 21), (19.5, 21), (23, 17.5)):
        d.rounded_rectangle([12.5 * s, (y - 0.9) * s, x1 * s, (y + 0.9) * s], radius=int(0.9 * s), fill=(52, 87, 245, 255))
    return im


if __name__ == "__main__":
    img = draw()
    img.save(OUT, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    img.resize((256, 256), Image.LANCZOS).save(OUT.with_suffix(".png"))
    print("wrote", OUT)
