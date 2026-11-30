"""Images -> PDF: page sizing, EXIF orientation, rotation, multi-frame TIFF, API endpoints."""
from __future__ import annotations

import io
import json

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from pdfeditor.app import app
from pdfeditor.core import convert
from tests.test_core import make_doc

client = TestClient(app)


def img_bytes(w=600, h=400, fmt="PNG", color="navy", exif_orientation=None, dpi=None) -> bytes:
    im = Image.new("RGB", (w, h), color)
    im.paste((255, 0, 0), (0, 0, w, h // 4))  # red band marks the image's "top"
    b = io.BytesIO()
    kw = {}
    if exif_orientation:
        ex = Image.Exif()
        ex[0x0112] = exif_orientation
        kw["exif"] = ex
    if dpi:
        kw["dpi"] = (dpi, dpi)
    im.save(b, fmt, **kw)
    return b.getvalue()


def red_band_on_top(page: pymupdf.Page) -> bool:
    pix = page.get_pixmap(dpi=30)
    top = pix.pixel(pix.width // 2, int(pix.height * 0.1))
    bottom = pix.pixel(pix.width // 2, int(pix.height * 0.9))
    return top[0] > 200 and top[2] < 80 and bottom[0] < 80


def test_fit_to_image_uses_dpi_and_caps_size():
    doc = convert.images_to_pdf([("a.png", img_bytes(600, 400, dpi=150))], page_size="image")
    assert doc[0].rect.width == pytest.approx(288, abs=1) and doc[0].rect.height == pytest.approx(192, abs=1)
    # a 72-dpi 4000px phone photo must not become a 55-inch page
    big = convert.images_to_pdf([("p.jpg", img_bytes(4000, 3000, "JPEG", dpi=72))], page_size="image")
    assert max(big[0].rect.width, big[0].rect.height) <= convert.MAX_NATURAL_SIDE + 1


def test_paper_sizes_orientation_and_margin():
    doc = convert.images_to_pdf([("land.png", img_bytes(800, 400)), ("port.png", img_bytes(300, 600))],
                                page_size="a4", orientation="auto", margin=36)
    assert doc[0].rect.width > doc[0].rect.height  # landscape image -> landscape A4
    assert doc[1].rect.width < doc[1].rect.height
    img_rect = doc[0].get_image_rects(doc[0].get_images()[0][0])[0]
    assert img_rect.x0 >= 35 and img_rect.y0 >= 35
    forced = convert.images_to_pdf([("land.png", img_bytes(800, 400))], page_size="letter", orientation="portrait")
    assert forced[0].rect.width == pytest.approx(612) and forced[0].rect.height == pytest.approx(792)


def test_exif_orientation_and_user_rotation():
    # stored sideways (top band on the left) with EXIF "rotate 90 CW" -> must come out upright
    sideways = Image.open(io.BytesIO(img_bytes(600, 400))).rotate(90, expand=True)
    b = io.BytesIO()
    ex = Image.Exif()
    ex[0x0112] = 6
    sideways.save(b, "JPEG", exif=ex, quality=95)
    doc = convert.images_to_pdf([("phone.jpg", b.getvalue())], page_size="image")
    assert doc[0].rect.width > doc[0].rect.height and red_band_on_top(doc[0])
    # user rotation 180 puts the red band at the bottom
    flipped = convert.images_to_pdf([("a.png", img_bytes())], page_size="image", rotations=[180])
    assert not red_band_on_top(flipped[0])


def test_multiframe_tiff_and_jpeg_passthrough():
    frames = [Image.new("RGB", (300, 400), c) for c in ("red", "green", "blue")]
    b = io.BytesIO()
    frames[0].save(b, "TIFF", save_all=True, append_images=frames[1:])
    assert convert.images_to_pdf([("scan.tif", b.getvalue())], page_size="a4").page_count == 3
    jpg = img_bytes(500, 500, "JPEG")
    doc = convert.images_to_pdf([("x.jpg", jpg)])
    xref = doc[0].get_images()[0][0]
    assert doc.extract_image(xref)["image"] == jpg  # untouched JPEG embedded without re-encoding


def test_images_api_create_and_insert():
    files = [("files", ("one.png", img_bytes(), "image/png")), ("files", ("two.jpg", img_bytes(fmt="JPEG"), "image/jpeg"))]
    r = client.post("/api/documents/from-images", files=files,
                    data={"page_size": "a4", "orientation": "auto", "margin": "18", "rotations": json.dumps([0, 90]),
                          "filename": "Holiday photos"})
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["page_count"] == 2 and doc["filename"] == "Holiday photos.pdf"
    assert doc["pages"][1]["height"] > doc["pages"][1]["width"]  # rotated 90 -> portrait

    did = client.post("/api/documents", files={"file": ("d.pdf", make_doc(n_pages=2), "application/pdf")}).json()["id"]
    r = client.post(f"/api/documents/{did}/insert-images", files=files, data={"at": "1", "page_size": "match"})
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["page_count"] == 4 and doc["result"] == {"inserted": 2, "at": 1}
    assert doc["pages"][1]["width"] == pytest.approx(842, abs=1)  # landscape photo on A4-landscape (matching doc size)
    assert doc["history"][-1]["label"] == "Insert 2 image(s) as pages"
    bad = client.post("/api/documents/from-images", files=[("files", ("x.png", b"not an image", "image/png"))])
    assert bad.status_code == 400
