"""Edit existing images, headers/footers/Bates, print PDF, opening files from Windows, local-only guard."""
from __future__ import annotations

import io
import json

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from pdfeditor import app as appmod
from pdfeditor.core import headerfooter, imageedit, watermark
from tests.test_core import make_doc

client = TestClient(appmod.app)


def _jpeg(w=300, h=200, color=(30, 90, 200)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "JPEG")
    return b.getvalue()


def _png(w=100, h=100, color=(255, 0, 0, 255)) -> bytes:
    b = io.BytesIO()
    Image.new("RGBA", (w, h), color).save(b, "PNG")
    return b.getvalue()


def image_doc(tmp_path, rotation=0):
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text((72, 60), "Images page", fontsize=14)
    photo = _jpeg()
    p.insert_image(pymupdf.Rect(50, 100, 350, 300), stream=photo)
    p.insert_image(pymupdf.Rect(50, 400, 200, 500), stream=photo)  # same image object, second placement
    p.insert_image(pymupdf.Rect(400, 100, 500, 200), stream=_png())
    if rotation:
        p.set_rotation(rotation)
    path = tmp_path / f"img{rotation}.pdf"
    doc.save(path)
    return path


def placements(path, pno=0):
    return imageedit.list_page_images(path, pno)


def image_bboxes(path, pno=0):
    with pymupdf.open(path) as d:
        page = d[pno]
        return sorted([tuple(round(v) for v in (pymupdf.Rect(i["bbox"]) * page.rotation_matrix)) for i in page.get_image_info()])


# ------------------------------------------------------------------ edit existing images
@pytest.mark.parametrize("rotation", [0, 90])
def test_move_resize_delete_replace(tmp_path, rotation):
    src = image_doc(tmp_path, rotation)
    imgs = placements(src)
    assert len(imgs) == 3
    first = imgs[0]
    # move + resize the first placement only (display coordinates)
    x0, y0 = first["rect"][0] + 40, first["rect"][1] + 30
    new = [x0, y0, x0 + 150, y0 + 100]
    moved = tmp_path / "moved.pdf"
    imageedit.transform_image(src, moved, 0, first["index"], new, expect=first["rect"])
    after = placements(moved)
    assert [round(v) for v in after[0]["rect"]] == [round(v) for v in new]
    assert after[1]["rect"] == imgs[1]["rect"], "other placement of the same image must not move"
    assert tuple(round(v) for v in new) in image_bboxes(moved)  # MuPDF renders it there too

    deleted = tmp_path / "deleted.pdf"
    imageedit.delete_image(moved, deleted, 0, 1)
    left = placements(deleted)
    assert len(left) == 2 and left[0]["rect"] == after[0]["rect"]

    replaced = tmp_path / "replaced.pdf"
    imageedit.replace_image(deleted, replaced, 0, 1, _jpeg(400, 100, (0, 200, 0)))  # wide image into a square box
    final = placements(replaced)
    r = final[1]["rect"]
    assert final[1]["width"] == 400
    w, h = r[2] - r[0], r[3] - r[1]
    assert abs(max(w, h) / min(w, h) - 4) < 0.05  # aspect ratio kept (in the old image's orientation)
    with pymupdf.open(replaced) as d:
        assert "Images page" in d[0].get_text()


def test_stale_selection_is_rejected(tmp_path):
    src = image_doc(tmp_path)
    with pytest.raises(ValueError):
        imageedit.delete_image(src, tmp_path / "x.pdf", 0, 0, expect=[0, 0, 10, 10])


def test_inline_image_can_be_deleted(tmp_path):
    doc = pymupdf.open()
    p = doc.new_page()
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, b"q 120 0 0 60 100 100 cm BI /W 2 /H 1 /CS /RGB /BPC 8 ID \xff\x00\x00\x00\x00\xff EI Q")
    doc.xref_set_key(p.xref, "Contents", f"{xref} 0 R")
    src = tmp_path / "inline.pdf"
    doc.save(src)
    imgs = placements(src)
    assert len(imgs) == 1 and imgs[0]["kind"] == "inline"
    imageedit.delete_image(src, tmp_path / "out.pdf", 0, 0)
    assert placements(tmp_path / "out.pdf") == []


# ------------------------------------------------------------------ header / footer / Bates
@pytest.mark.parametrize("rotation", [0, 90])
def test_header_footer_bates(tmp_path, rotation):
    src = tmp_path / "doc.pdf"
    d = pymupdf.open(stream=make_doc(rotation, n_pages=3), filetype="pdf")
    d.save(src)
    wm = tmp_path / "wm.pdf"
    watermark.add_watermark(src, wm, text="DRAFT")
    out = tmp_path / "hf.pdf"
    res = headerfooter.add_header_footer(
        wm, out, {"header_left": "{file}", "footer_center": "Page {page} of {pages}", "footer_right": "{bates}"},
        bates_prefix="ACME", bates_start=17, bates_digits=6, filename="report.pdf")
    assert res["bates_range"] == ["ACME000017", "ACME000019"]
    with pymupdf.open(out) as doc:
        page = doc[1]
        text = page.get_text()
        assert "Page 2 of 3" in text and "ACME000018" in text and "report.pdf" in text
        footer = page.search_for("Page 2 of 3")[0] * page.rotation_matrix
        header = page.search_for("report.pdf")[0] * page.rotation_matrix
        h = page.rect.height
        assert footer.y1 > h - 45 and header.y0 < 50  # bottom / top of the *displayed* page
        assert abs((footer.x0 + footer.x1) / 2 - page.rect.width / 2) < 3  # centred
    # removing headers/footers leaves the watermark alone
    clean = tmp_path / "clean.pdf"
    assert headerfooter.remove_header_footer(out, clean) == 9
    with pymupdf.open(clean) as doc:
        t = doc[1].get_text()
        assert "Page 2 of 3" not in t and "ACME000018" not in t and "report.pdf" not in t and "DRAFT" in t


def test_custom_start_number_and_page_range(tmp_path):
    src = tmp_path / "doc.pdf"
    pymupdf.open(stream=make_doc(n_pages=4), filetype="pdf").save(src)
    out = tmp_path / "hf.pdf"
    headerfooter.add_header_footer(src, out, {"footer_center": "{page}/{pages}"}, pages=[1, 2, 3], start_number=1)
    with pymupdf.open(out) as doc:
        assert "1/3" in doc[1].get_text() and "3/3" in doc[3].get_text()
        assert "/3" not in doc[0].get_text()  # cover page untouched


# ------------------------------------------------------------------ API: images, header/footer, print
def _upload(data: bytes, name="t.pdf"):
    return client.post("/api/documents", files={"file": (name, data, "application/pdf")})


def test_api_image_ops_and_print(tmp_path):
    src = image_doc(tmp_path)
    did = _upload(src.read_bytes()).json()["id"]
    imgs = client.get(f"/api/documents/{did}/pages/0/images").json()["images"]
    assert len(imgs) == 3
    r = client.post(f"/api/documents/{did}/ops/image_transform",
                    json={"page": 0, "index": 0, "rect": [100, 120, 250, 220], "expect": imgs[0]["rect"]})
    assert r.status_code == 200, r.text
    png = "data:image/png;base64," + __import__("base64").b64encode(_png(50, 50, (0, 0, 255, 255))).decode()
    assert client.post(f"/api/documents/{did}/ops/image_replace", json={"page": 0, "index": 2, "image": png}).status_code == 200
    assert client.post(f"/api/documents/{did}/ops/image_delete", json={"page": 0, "index": 1}).status_code == 200
    assert len(client.get(f"/api/documents/{did}/pages/0/images").json()["images"]) == 2

    doc = client.post(f"/api/documents/{did}/ops/header_footer",
                      json={"texts": {"footer_center": "Page {page} of {pages}"}}).json()
    assert doc["history"][-1]["label"] == "Add header & footer"
    assert client.post(f"/api/documents/{did}/ops/remove_header_footer").json()["result"]["removed"] == 1

    client.post(f"/api/documents/{did}/ops/annotate", json={"page": 0, "kind": "note", "points": [[30, 30]], "text": "x"})
    with_annots = pymupdf.open(stream=client.get(f"/api/documents/{did}/print").content, filetype="pdf")
    assert len(list(with_annots[0].annots())) == 1
    plain = pymupdf.open(stream=client.get(f"/api/documents/{did}/print?annots=0").content, filetype="pdf")
    assert len(list(plain[0].annots())) == 0
    multi = _upload(make_doc(n_pages=5)).json()["id"]
    assert pymupdf.open(stream=client.get(f"/api/documents/{multi}/print?pages=2-3").content, filetype="pdf").page_count == 2
    jpg = client.get(f"/api/documents/{multi}/pages/0/image?scale=0.5&fmt=jpg")
    assert jpg.headers["content-type"] == "image/jpeg"


# ------------------------------------------------------------------ opening files from Windows
def test_launch_file_flow(tmp_path):
    plain = tmp_path / "Quarterly report.pdf"
    plain.write_bytes(make_doc())
    token = appmod.register_launch_file(str(plain))
    r = client.post(f"/api/documents/launch/{token}")
    assert r.status_code == 200 and r.json()["filename"] == "Quarterly report.pdf"
    assert client.post(f"/api/documents/launch/{token}").status_code == 404  # single use

    locked = tmp_path / "locked.pdf"
    locked.write_bytes(pymupdf.open(stream=make_doc(), filetype="pdf").tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw1", owner_pw="o"))
    token = appmod.register_launch_file(str(locked))
    r = client.post(f"/api/documents/launch/{token}")
    assert r.status_code == 401 and r.json() == {"error": "This PDF is password protected.",
                                                 "code": "password_required", "filename": "locked.pdf"}
    assert client.post(f"/api/documents/launch/{token}", data={"password": "pw1"}).status_code == 200
    assert client.post("/api/documents/launch/not-a-token").status_code == 404


def test_instance_forwarding_requires_secret(tmp_path):
    f = tmp_path / "a.pdf"
    f.write_bytes(make_doc())
    got = []
    appmod.INSTANCE.update(token="s3cret-token", on_open=got.append)
    try:
        assert client.post("/api/instance/open", json={"paths": [str(f)]}).status_code == 403
        assert client.post("/api/instance/open", json={"paths": [str(f)]}, headers={"X-Instance-Token": "nope"}).status_code == 403
        r = client.post("/api/instance/open", json={"paths": [str(f), str(tmp_path / "missing.pdf")]},
                        headers={"X-Instance-Token": "s3cret-token"})
        assert r.json() == {"opened": 1} and len(got) == 1 and len(got[0]) == 1
        assert client.post(f"/api/documents/launch/{got[0][0]}").status_code == 200
    finally:
        appmod.INSTANCE.update(token=None, on_open=None)


def test_static_files_are_revalidated():
    # the desktop window keeps its browser cache between versions: UI code must never go stale
    r = client.get("/static/js/main.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert "window.PDFeditorLaunch" in r.text and "async function history(" not in r.text


def test_local_only_guard():
    assert client.get("/api/health", headers={"Host": "evil.example.com"}).status_code == 403  # DNS rebinding
    assert client.post("/api/documents/create", headers={"Origin": "https://evil.example.com"}).status_code == 403  # CSRF
    assert client.get("/api/health", headers={"Host": "127.0.0.1:17865"}).status_code == 200
    ok = client.get("/api/health", headers={"Host": "127.0.0.1:17865", "Origin": "http://127.0.0.1:17865"})
    assert ok.status_code == 200
