"""HTTP API smoke tests (FastAPI TestClient): the same calls the web UI makes."""
from __future__ import annotations

import base64
import io

import pymupdf
import pytest
from fastapi.testclient import TestClient

from pdfeditor.app import app
from tests.test_core import make_doc, make_scanned_page

client = TestClient(app)


def upload(data: bytes, name="test.pdf", password=""):
    return client.post("/api/documents", files={"file": (name, data, "application/pdf")}, data={"password": password})


def op(doc_id, name, body=None, expect=200):
    r = client.post(f"/api/documents/{doc_id}/ops/{name}", json=body or {})
    assert r.status_code == expect, r.text
    return r.json()


def test_full_editing_session():
    r = upload(make_doc(n_pages=3))
    assert r.status_code == 200, r.text
    doc = r.json()
    did = doc["id"]
    assert doc["page_count"] == 3 and not doc["can_undo"]

    img = client.get(f"/api/documents/{did}/pages/0/image?scale=0.5")
    assert img.status_code == 200 and img.content[:4] == b"\x89PNG"

    blocks = client.get(f"/api/documents/{did}/pages/0/blocks").json()["blocks"]
    b = next(x for x in blocks if "Invoice" in x["text"])
    doc = op(did, "edit_text", {"page": 0, "bbox": b["bbox"], "text": "Edited via API", "size": b["size"], "dir": b["dir"]})
    assert doc["can_undo"]
    assert client.get(f"/api/documents/{did}/search?q=Edited").json()["hits"]

    op(did, "add_text", {"page": 1, "rect": [72, 600, 400, 640], "text": "Hello there"})
    op(did, "annotate", {"page": 0, "kind": "note", "points": [[300, 300]], "text": "Look"})
    assert len(client.get(f"/api/documents/{did}/annotations").json()["annotations"]) == 1
    op(did, "watermark", {"text": "DRAFT", "opacity": 0.2})
    doc = op(did, "remove_watermark")
    assert doc["result"]["removed"] == 3
    op(did, "rotate", {"pages": [0], "angle": 90})
    doc = op(did, "reorder", {"order": [2, 1, 0]})
    assert doc["pages"][2]["rotation"] == 90

    # undo / redo / history
    doc = client.post(f"/api/documents/{did}/undo").json()
    assert doc["pages"][0]["rotation"] == 90  # reorder undone
    doc = client.post(f"/api/documents/{did}/redo").json()
    assert doc["pages"][2]["rotation"] == 90

    # exports
    for fmt in ("docx", "xlsx", "txt", "html", "md", "png"):
        r = client.post(f"/api/documents/{did}/export", json={"format": fmt, "dpi": 40})
        assert r.status_code == 200 and len(r.content) > 50, (fmt, r.text[:200])
    r = client.post(f"/api/documents/{did}/export", json={"format": "protected", "user_password": "pw"})
    assert r.status_code == 200 and "x-owner-password" in r.headers
    assert pymupdf.open(stream=r.content, filetype="pdf").needs_pass

    # redaction via search
    doc = op(did, "redact_search", {"terms": ["Quarterly"]})
    assert doc["result"]["redacted"] >= 3
    assert not client.get(f"/api/documents/{did}/search?q=Quarterly").json()["hits"]
    assert client.delete(f"/api/documents/{did}").status_code == 200


def test_password_protected_upload():
    enc = pymupdf.open(stream=make_doc(), filetype="pdf").tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="s3cret", owner_pw="owner")
    r = upload(enc)
    assert r.status_code == 401 and r.json()["code"] == "password_required"
    assert upload(enc, password="nope").json()["code"] == "password_incorrect"
    r = upload(enc, password="s3cret")
    assert r.status_code == 200 and r.json()["page_count"] == 1


def test_ocr_and_signing_flow():
    did = upload(make_scanned_page(), "scan.pdf").json()["id"]
    caps = client.get("/api/capabilities").json()
    assert caps["ocr_engines"]
    doc = op(did, "ocr", {})
    assert doc["result"]["pages_ocrd"] == [1]
    again = op(did, "ocr", {})
    assert again["result"]["pages_ocrd"] == [] and len(again["history"]) == len(doc["history"])

    ident = client.post("/api/ids", json={"name": "API Tester", "password": "abcdef"}).json()["id"]
    try:
        doc = op(did, "sign_digital", {"id": ident["id"], "password": "abcdef", "page": 0,
                                       "rect": [350, 700, 560, 780], "reason": "Testing"})
        assert doc["signed"]
        sigs = client.get(f"/api/documents/{did}/signatures").json()["signatures"]
        assert sigs[0]["valid"] and sigs[0]["trusted"] and sigs[0]["reason"] == "Testing"
        # watermarking a signed doc must ask for confirmation
        r = client.post(f"/api/documents/{did}/ops/watermark", json={"text": "X"})
        assert r.status_code == 409 and r.json()["code"] == "signed_document"
        # visual signature (Fill & Sign) is an incremental change: signature stays intact
        png = base64.b64encode(_png()).decode()
        op(did, "sign_image", {"page": 0, "rect": [50, 700, 200, 760], "image": "data:image/png;base64," + png})
        sigs = client.get(f"/api/documents/{did}/signatures").json()["signatures"]
        assert sigs[0]["intact"] and sigs[0]["valid"] and sigs[0]["coverage"] != "ENTIRE_FILE"
        bad = client.post(f"/api/documents/{did}/ops/sign_digital", json={"id": ident["id"], "password": "wrong"})
        assert bad.status_code == 400
    finally:
        client.delete(f"/api/ids/{ident['id']}")


def _png() -> bytes:
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGBA", (200, 80), (20, 30, 120, 255)).save(b, "PNG")
    return b.getvalue()


def test_create_and_merge():
    r = client.post("/api/documents/create", files=[("files", ("a.png", _png(), "image/png")),
                                                    ("files", ("b.txt", b"plain text", "text/plain"))])
    assert r.status_code == 200 and r.json()["page_count"] == 2
    r = client.post("/api/documents/merge", files=[("files", ("a.pdf", make_doc(n_pages=2), "application/pdf")),
                                                   ("files", ("b.pdf", make_doc(n_pages=1), "application/pdf"))])
    assert r.json()["page_count"] == 3
    r = client.get("/")
    assert r.status_code == 200 and b"PDFeditor" in r.content
