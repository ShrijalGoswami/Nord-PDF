"""Smoke-test a running PDFeditor engine (e.g. the built .exe):

    dist\\PDFeditor\\PDFeditor.exe --no-window --port 17999      (with PDFEDITOR_DATA set to a temp folder)
    python packaging\\smoke_test_exe.py http://127.0.0.1:17999

Exercises every bundled engine: MuPDF, pikepdf, pdf2docx, openpyxl, RapidOCR (ONNX models),
pyHanko + cryptography, Office COM, Pillow.
"""
import io
import json
import sys
import time
import zipfile

import httpx
import pymupdf
from PIL import Image

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:17999").rstrip("/")
c = httpx.Client(base_url=BASE, timeout=300, trust_env=False)
results = []


def check(name, fn):
    t = time.time()
    try:
        info = fn()
        results.append((name, "OK", f"{time.time() - t:.1f}s {info or ''}"))
    except Exception as e:  # noqa: BLE001
        results.append((name, "FAIL", f"{type(e).__name__}: {e}"))


def ok(r):
    assert r.status_code == 200, f"{r.status_code} {r.text[:300]}"
    return r


def sample_pdf() -> bytes:
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_textbox(pymupdf.Rect(72, 72, 520, 200), "Quarterly report for ACME. Total revenue 4711.", fontsize=12)
    b = io.BytesIO()
    Image.new("RGB", (300, 200), "teal").save(b, "JPEG")
    p.insert_image(pymupdf.Rect(72, 300, 372, 500), stream=b.getvalue())
    scan = pymupdf.open()
    sp = scan.new_page()
    sp.insert_textbox(pymupdf.Rect(60, 80, 540, 300), "Scanned delivery note\nInvoice paid in full", fontsize=24)
    q = doc.new_page()
    q.insert_image(q.rect, pixmap=sp.get_pixmap(dpi=200))
    return doc.tobytes()


def main():
    for _ in range(120):
        try:
            if c.get("/api/health").status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.5)
    caps = ok(c.get("/api/capabilities")).json()
    results.append(("capabilities", "OK", f"ocr={[e['id'] for e in caps['ocr_engines']]} office={caps['office']}"))
    did = ok(c.post("/api/documents", files={"file": ("s.pdf", sample_pdf(), "application/pdf")})).json()["id"]
    op = lambda name, body=None: ok(c.post(f"/api/documents/{did}/ops/{name}", json=body or {})).json()  # noqa: E731
    exp = lambda body: ok(c.post(f"/api/documents/{did}/export", json=body))  # noqa: E731

    check("render page", lambda: len(ok(c.get(f"/api/documents/{did}/pages/0/image?scale=1")).content))
    def edit():
        b = next(x for x in ok(c.get(f"/api/documents/{did}/pages/0/blocks")).json()["blocks"] if "ACME" in x["text"])
        op("edit_text", {"page": 0, "bbox": b["bbox"], "text": "Edited in the exe", "size": b["size"]})
        assert ok(c.get(f"/api/documents/{did}/search?q=Edited")).json()["hits"]
    check("edit text", edit)
    check("watermark add/remove (pikepdf)", lambda: (op("watermark", {"text": "DRAFT"}), op("remove_watermark")["result"])[1])
    check("OCR (RapidOCR models)", lambda: op("ocr", {"pages": "2"})["result"]["text_items"])
    check("search OCR text", lambda: len(ok(c.get(f"/api/documents/{did}/search?q=delivery")).json()["hits"]))
    check("export docx (pdf2docx)", lambda: len(exp({"format": "docx"}).content))
    check("export xlsx", lambda: len(exp({"format": "xlsx"}).content))
    check("export markdown", lambda: exp({"format": "md"}).content[:40])
    check("export png zip", lambda: len(zipfile.ZipFile(io.BytesIO(exp({"format": "png", "dpi": 50}).content)).namelist()))
    check("extract images", lambda: ok(c.get(f"/api/documents/{did}/images")).json()["count"])
    check("protect AES-256", lambda: pymupdf.open(stream=exp({"format": "protected", "user_password": "x"}).content, filetype="pdf").needs_pass)
    check("optimize + linearize", lambda: op("optimize", {"preset": "small", "linearize": True})["result"])

    def digital():
        ident = ok(c.post("/api/ids", json={"name": "Exe Test", "password": "secret1"})).json()["id"]
        op("sign_digital", {"id": ident["id"], "password": "secret1", "page": 0, "rect": [350, 650, 560, 720], "reason": "smoke"})
        s = ok(c.get(f"/api/documents/{did}/signatures")).json()["signatures"][0]
        assert s["valid"] and s["intact"], s
        c.delete(f"/api/ids/{ident['id']}")
        return s["summary"][:40]
    check("digital signature (pyHanko)", digital)

    def images_to_pdf():
        b = io.BytesIO()
        Image.new("RGB", (800, 600), "navy").save(b, "PNG")
        r = ok(c.post("/api/documents/from-images", files=[("files", ("a.png", b.getvalue(), "image/png"))],
                      data={"page_size": "a4", "rotations": json.dumps([90])}))
        return r.json()["page_count"]
    check("images to PDF", images_to_pdf)

    def office():
        if not caps["office"].get("word"):
            return "skipped (no Word)"
        docx = exp({"format": "docx"}).content
        r = ok(c.post("/api/documents/create", files=[("files", ("roundtrip.docx", docx, "application/octet-stream"))]))
        return r.json()["page_count"]
    check("Word -> PDF (COM)", office)
    # the first document is digitally signed by now (rewrites are refused on purpose): use a fresh one
    fresh = ok(c.post("/api/documents", files={"file": ("f.pdf", sample_pdf(), "application/pdf")})).json()["id"]
    fop = lambda name, body=None: ok(c.post(f"/api/documents/{fresh}/ops/{name}", json=body or {})).json()  # noqa: E731

    def edit_image():
        imgs = ok(c.get(f"/api/documents/{fresh}/pages/0/images")).json()["images"]
        r = imgs[0]["rect"]
        fop("image_transform", {"page": 0, "index": 0, "rect": [r[0] + 20, r[1] + 20, r[2] + 60, r[3] + 60], "expect": r})
        return ok(c.get(f"/api/documents/{fresh}/pages/0/images")).json()["images"][0]["rect"]
    check("edit existing image", edit_image)
    check("header/footer + Bates", lambda: fop("header_footer", {"texts": {"footer_right": "{bates}"}, "bates_prefix": "EXE"})["result"])
    check("signed doc guarded", lambda: c.post(f"/api/documents/{did}/ops/header_footer", json={"texts": {"footer_center": "x"}}).status_code == 409 or (_ for _ in ()).throw(AssertionError("not guarded")))
    check("print PDF", lambda: pymupdf.open(stream=ok(c.get(f"/api/documents/{did}/print?pages=1")).content, filetype="pdf").page_count)
    check("local-only guard", lambda: c.get("/api/health", headers={"Host": "evil.example"}).status_code == 403 or (_ for _ in ()).throw(AssertionError("not blocked")))
    check("UI served", lambda: b"PDFeditor" in ok(c.get("/")).content and ok(c.get("/static/js/main.js")).headers["cache-control"])

    width = max(len(r[0]) for r in results)
    for name, status, info in results:
        print(f"{status:4}  {name:<{width}}  {info}")
    sys.exit(1 if any(r[1] == "FAIL" for r in results) else 0)


if __name__ == "__main__":
    main()
