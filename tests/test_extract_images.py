"""Extracting embedded images: dedupe, alpha (SMask), CMYK, JPEG 2000, inline images, API."""
from __future__ import annotations

import io
import zipfile

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from pdfeditor.app import app
from pdfeditor.core import images

client = TestClient(app)


def _enc(im: Image.Image, fmt: str, **kw) -> bytes:
    b = io.BytesIO()
    im.save(b, fmt, **kw)
    return b.getvalue()


@pytest.fixture(scope="module")
def pdf_with_images(tmp_path_factory):
    photo = _enc(Image.new("RGB", (400, 300), (30, 90, 200)), "JPEG", quality=90)
    alpha = Image.new("RGBA", (200, 100), (255, 0, 0, 255))
    alpha.paste((0, 255, 0, 60), (100, 0, 200, 100))  # right half semi-transparent
    cmyk = _enc(Image.new("CMYK", (160, 120), (0, 200, 200, 0)), "JPEG")
    jp2 = _enc(Image.new("RGB", (180, 140), (240, 200, 20)), "JPEG2000")
    icon = _enc(Image.new("RGB", (8, 8), "black"), "PNG")

    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_image(pymupdf.Rect(50, 50, 450, 350), stream=photo)
    p1.insert_image(pymupdf.Rect(50, 400, 250, 500), stream=_enc(alpha, "PNG"))
    p1.insert_image(pymupdf.Rect(300, 400, 460, 520), stream=cmyk)
    p1.insert_image(pymupdf.Rect(500, 50, 508, 58), stream=icon)
    p2 = doc.new_page()
    p2.insert_image(pymupdf.Rect(50, 50, 250, 200), stream=photo)  # same photo again (stored once)
    p2.insert_image(pymupdf.Rect(50, 300, 230, 440), stream=jp2)
    # page 3: an inline image (BI ... ID ... EI directly inside the content stream)
    p3 = doc.new_page()
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, b"q 120 0 0 60 100 100 cm BI /W 2 /H 1 /CS /RGB /BPC 8 ID "
                            b"\xff\x00\x00\x00\x00\xff EI Q")
    doc.xref_set_key(p3.xref, "Contents", f"{xref} 0 R")
    path = tmp_path_factory.mktemp("img") / "images.pdf"
    doc.save(path)
    return path, photo


def test_list_dedupes_and_filters(pdf_with_images):
    path, _ = pdf_with_images
    found = images.list_images(path)
    by_size = {(i["width"], i["height"]): i for i in found}
    assert by_size[(400, 300)]["pages"] == [1, 2]  # one object, drawn on two pages
    assert by_size[(200, 100)]["has_alpha"] and by_size[(200, 100)]["ext"] == "png"
    assert by_size[(400, 300)]["ext"] == "jpg" and by_size[(400, 300)]["encoding"] == "JPEG"
    assert any(i["xref"] == 0 for i in found), "inline image should be listed"
    assert (8, 8) in by_size
    assert (8, 8) not in {(i["width"], i["height"]) for i in images.list_images(path, min_size=32)}
    assert [i["page"] for i in images.list_images(path, pages="2")] == [1, 1]


def test_extract_formats(pdf_with_images):
    path, photo = pdf_with_images
    found = {(i["width"], i["height"]): i for i in images.list_images(path)}
    with pymupdf.open(path) as doc:
        data, ext = images.get_image(doc, found[(400, 300)]["id"])
        assert ext == "jpg" and data == photo  # byte-for-byte, no re-compression

        data, ext = images.get_image(doc, found[(200, 100)]["id"])
        im = Image.open(io.BytesIO(data))
        assert ext == "png" and im.mode == "RGBA"
        assert im.getpixel((10, 50))[3] == 255 and im.getpixel((190, 50))[3] < 100  # soft mask merged

        data, ext = images.get_image(doc, found[(160, 120)]["id"])  # CMYK -> RGB PNG
        assert ext == "png" and Image.open(io.BytesIO(data)).mode == "RGB"

        data, ext = images.get_image(doc, found[(180, 140)]["id"])  # JPEG 2000 -> PNG
        assert ext == "png" and Image.open(io.BytesIO(data)).size == (180, 140)

        data, ext = images.get_image(doc, found[(200, 100)]["id"], "jpg")  # transparency flattened
        assert ext == "jpg" and Image.open(io.BytesIO(data)).mode == "RGB"

        inline = next(i for i in images.list_images(path) if i["xref"] == 0)
        data, ext = images.get_image(doc, inline["id"])
        assert Image.open(io.BytesIO(data)).size == (2, 1)


def test_images_api(pdf_with_images):
    path, photo = pdf_with_images
    did = client.post("/api/documents", files={"file": ("pics.pdf", path.read_bytes(), "application/pdf")}).json()["id"]
    r = client.get(f"/api/documents/{did}/images?min_size=32")
    assert r.status_code == 200
    listing = r.json()
    assert listing["count"] == 4 and listing["total_bytes"] > 0

    thumb = client.get(f"/api/documents/{did}/images/{listing['images'][0]['id']}?thumb=1")
    assert thumb.status_code == 200 and thumb.content[:4] == b"\x89PNG"

    z = client.post(f"/api/documents/{did}/export", json={"format": "images", "min_size": 32})
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert len(names) == 4 and any(n.endswith("_400x300.jpg") for n in names)

    one = client.post(f"/api/documents/{did}/export", json={"format": "images", "ids": [listing["images"][0]["id"]]})
    assert one.headers["content-type"] == "image/jpeg" and one.content == photo

    pngs = client.post(f"/api/documents/{did}/export", json={"format": "images", "min_size": 32, "image_format": "png"})
    assert all(n.endswith(".png") for n in zipfile.ZipFile(io.BytesIO(pngs.content)).namelist())

    none = client.post(f"/api/documents/{did}/export", json={"format": "images", "pages": "3", "min_size": 32})
    assert none.status_code == 400
