"""End-to-end tests of the PDF engine (no web server involved).

Run:  .venv\\Scripts\\python -m pytest -q
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pymupdf
import pytest

from pdfeditor.core import convert, edit, forms, ocr, pages, render, security, sign, watermark
from pdfeditor.workspace import Workspace

LOREM = ("Invoice number 4711 was issued to ACME Corporation. Payment is due within thirty days. "
         "Contact accounts at the address below.")


def make_doc(rotation: int = 0, n_pages: int = 1) -> bytes:
    doc = pymupdf.open()
    for i in range(n_pages):
        p = doc.new_page(width=595, height=842)
        p.insert_text((72, 90), f"Quarterly Report page {i + 1}", fontsize=20, fontname="hebo")
        p.insert_textbox(pymupdf.Rect(72, 120, 520, 220), LOREM, fontsize=11)
        p.draw_rect(pymupdf.Rect(72, 300, 300, 400), color=(0, 0, 1), fill=(0.8, 0.9, 1))
        if rotation:
            p.set_rotation(rotation)
    return doc.tobytes()


def open_bytes(b: bytes) -> pymupdf.Document:
    return pymupdf.open(stream=b, filetype="pdf")


def display_dir(page: pymupdf.Page, text: str):
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            if text in "".join(s["text"] for s in line["spans"]):
                m = page.rotation_matrix
                d = pymupdf.Point(line["dir"]) * pymupdf.Matrix(m.a, m.b, m.c, m.d, 0, 0)
                return round(d.x, 2), round(d.y, 2)
    return None


@pytest.fixture
def tmp_pdf(tmp_path):
    def _mk(data: bytes, name="doc.pdf") -> Path:
        p = tmp_path / name
        p.write_bytes(data)
        return p
    return _mk


# ------------------------------------------------------------------ editing
@pytest.mark.parametrize("rotation", [0, 90])
def test_edit_text_block(tmp_pdf, rotation):
    path = tmp_pdf(make_doc(rotation))
    blocks = render.text_blocks(path, 0)
    target = next(b for b in blocks if "Invoice" in b["text"])
    assert target["size"] == pytest.approx(11, abs=0.5)
    doc = pymupdf.open(path)
    edit.edit_text_block(doc, 0, target["bbox"], "Invoice number 9999 was CANCELLED.", size=target["size"],
                         direction=target["dir"])
    txt = doc[0].get_text()
    assert "CANCELLED" in txt and "4711" not in txt
    assert "Quarterly Report" in txt  # neighbouring block untouched
    assert display_dir(doc[0], "CANCELLED") == display_dir(doc[0], "Quarterly")


@pytest.mark.parametrize("rotation", [0, 90, 270])
def test_add_text_is_upright(rotation):
    doc = open_bytes(make_doc(rotation))
    edit.add_text(doc, 0, [100, 500, 400, 560], "Approved by finance", size=14, color="#cc0000")
    assert "Approved by finance" in doc[0].get_text()
    assert display_dir(doc[0], "Approved") == (1.0, 0.0)


def test_annotations_and_delete(tmp_pdf):
    doc = open_bytes(make_doc())
    blocks = render.text_blocks(tmp_pdf(doc.tobytes()), 0)
    inv = next(b for b in blocks if "Invoice" in b["text"])
    h = edit.add_annotation(doc, 0, "highlight", rect=inv["bbox"], color="#ffff00")
    edit.add_annotation(doc, 0, "ink", points=[[100, 600], [150, 650], [200, 600]], color="#ff0000")
    edit.add_annotation(doc, 0, "note", points=[[500, 100]], text="Check this")
    edit.add_annotation(doc, 0, "rect", rect=[80, 700, 200, 760], color="#00aa00")
    kinds = sorted(a.type[1] for a in doc[0].annots())
    assert kinds == ["Highlight", "Ink", "Square", "Text"]
    edit.delete_annotation(doc, 0, h["xref"])
    assert "Highlight" not in [a.type[1] for a in doc[0].annots()]
    edit.flatten(doc)
    assert list(doc[0].annots()) == []


def test_redaction_really_removes_text():
    doc = open_bytes(make_doc())
    n = edit.redact_search(doc, ["ACME Corporation", "4711"])
    assert n == 2
    txt = doc[0].get_text()
    assert "ACME" not in txt and "4711" not in txt and "Payment" in txt


def test_redact_area_rotated_page():
    doc = open_bytes(make_doc(90))
    hits = render.search  # noqa - reuse via file below
    page = doc[0]
    r = page.search_for("Quarterly")[0] * page.rotation_matrix  # display coords
    edit.redact_areas(doc, [{"page": 0, "rect": [r.x0, r.y0, r.x1, r.y1]}])
    assert "Quarterly" not in doc[0].get_text()


# ------------------------------------------------------------------ pages
def test_page_operations():
    doc = open_bytes(make_doc(n_pages=4))
    pages.rotate(doc, "1-2", 90)
    assert [p.rotation for p in doc] == [90, 90, 0, 0]
    pages.reorder(doc, [3, 2, 1, 0])
    assert "page 4" in doc[0].get_text()
    pages.delete(doc, [0])
    assert doc.page_count == 3
    pages.insert_blank(doc, 1)
    pages.duplicate(doc, 0)
    assert doc.page_count == 5
    pages.crop(doc, [0], [50, 50, 400, 500])
    assert doc[0].rect.width == pytest.approx(350, abs=1)
    z = zipfile.ZipFile(io.BytesIO(pages.split(doc, every=2)))
    assert len(z.namelist()) == 3
    merged = pages.merge([("a.pdf", make_doc(n_pages=2)), ("b.pdf", make_doc(n_pages=3))])
    assert merged.page_count == 5


# ------------------------------------------------------------------ watermark
@pytest.mark.parametrize("rotation", [0, 90])
def test_watermark_add_and_remove(tmp_pdf, tmp_path, rotation):
    src = tmp_pdf(make_doc(rotation, n_pages=2))
    wm = tmp_path / "wm.pdf"
    n = watermark.add_watermark(src, wm, text="CONFIDENTIAL", opacity=0.25, rotation=45)
    assert n == 2
    with pymupdf.open(wm) as d:
        assert "CONFIDENTIAL" in d[0].get_text()
        # watermark centred on the *displayed* page
        r = d[0].search_for("CONFIDENTIAL")[0] * d[0].rotation_matrix
        c = (r.tl + r.br) / 2
        assert abs(c.x - d[0].rect.width / 2) < 40 and abs(c.y - d[0].rect.height / 2) < 40
        assert "Quarterly Report" in d[0].get_text()
    clean = tmp_path / "clean.pdf"
    removed = watermark.remove_watermarks(wm, clean)
    assert removed == 2
    with pymupdf.open(clean) as d:
        assert "CONFIDENTIAL" not in d[0].get_text()
        assert "Quarterly Report" in d[0].get_text()


def test_image_watermark_tiled_behind(tmp_pdf, tmp_path):
    from PIL import Image
    im = Image.new("RGBA", (120, 60), (255, 0, 0, 160))
    b = io.BytesIO()
    im.save(b, "PNG")
    src = tmp_pdf(make_doc())
    out = tmp_path / "wm.pdf"
    watermark.add_watermark(src, out, image=b.getvalue(), position="tile", behind=True, image_scale=0.2)
    with pymupdf.open(out) as d:
        assert len(d[0].get_images()) >= 1
    assert watermark.remove_watermarks(out, tmp_path / "c.pdf") == 1


# ------------------------------------------------------------------ OCR
def make_scanned_page() -> bytes:
    src = pymupdf.open()
    p = src.new_page(width=595, height=842)
    p.insert_textbox(pymupdf.Rect(60, 80, 540, 300), "Scanned contract agreement\nThe tenant pays rent monthly",
                     fontsize=22)
    pix = p.get_pixmap(dpi=200)
    out = pymupdf.open()
    q = out.new_page(width=595, height=842)
    q.insert_image(q.rect, pixmap=pix)
    return out.tobytes()


def test_ocr_makes_text_searchable():
    doc = open_bytes(make_scanned_page())
    assert doc[0].get_text().strip() == ""
    res = ocr.ocr_document(doc, [0], engine_name="auto")
    assert res["pages_ocrd"] == [1]
    txt = doc[0].get_text().lower()
    assert "contract" in txt and "rent" in txt
    # text is invisible: rendering is unchanged except anti-aliasing noise
    hit = doc[0].search_for("contract")
    assert hit, "OCR text should be searchable"
    # pages that already have text are skipped
    res2 = ocr.ocr_document(doc, [0])
    assert res2["pages_skipped_have_text"] == [1]


# ------------------------------------------------------------------ signatures
def test_digital_signature_survives_incremental_edit():
    meta = sign.create_digital_id("Test Signer", "secret123", email="signer@example.com", organization="QA")
    try:
        ws = Workspace.create("contract.pdf", make_doc())
        ws.push_file(lambda s, d: sign.digitally_sign(s, d, id_=meta["id"], password="secret123", page=0,
                                                      rect=[350, 650, 560, 720], reason="Approval",
                                                      location="Delhi"), "Signed")
        res = sign.verify_signatures(ws.path)
        assert len(res) == 1 and res[0]["intact"] and res[0]["valid"] and res[0]["trusted"]
        assert res[0]["coverage"] == "ENTIRE_FILE"
        # an annotation after signing is appended incrementally: signature stays valid
        ws.apply("Comment", lambda d: edit.add_annotation(d, 0, "note", points=[[50, 50]], text="ok"))
        res = sign.verify_signatures(ws.path)
        assert res[0]["intact"] and res[0]["valid"]
        assert res[0]["coverage"] != "ENTIRE_FILE"
        with pytest.raises(ValueError):
            ws.push_file(lambda s, d: sign.digitally_sign(s, d, id_=meta["id"], password="nope"), "bad")
        ws.close()
    finally:
        sign.delete_digital_id(meta["id"])


# ------------------------------------------------------------------ conversion
def test_exports(tmp_pdf):
    path = tmp_pdf(make_doc(n_pages=2))
    docx, _, ext = convert.export(path, "docx")
    assert ext == "docx" and docx[:2] == b"PK"
    xlsx, _, _ = convert.export(path, "xlsx")
    assert xlsx[:2] == b"PK"
    zipped, _, ext = convert.export(path, "png", dpi=50)
    assert ext == "zip" and len(zipfile.ZipFile(io.BytesIO(zipped)).namelist()) == 2
    single, _, ext = convert.export(path, "jpg", pages_spec="2", dpi=50)
    assert ext == "jpg" and single[:2] == b"\xff\xd8"
    assert b"Quarterly" in convert.export(path, "txt")[0]
    assert b"<html" in convert.export(path, "html")[0]
    assert b"Quarterly" in convert.export(path, "md")[0]


def test_create_pdf_from_files():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (400, 300), "navy").save(b, "PNG")
    out = convert.any_to_pdf([("a.png", b.getvalue()), ("notes.txt", b"hello text file"),
                              ("page.html", b"<h1>Title</h1><p>Body</p>"), ("x.pdf", make_doc())])
    assert out.page_count == 4
    assert "hello text file" in out[1].get_text() and "Title" in out[2].get_text()


@pytest.mark.skipif(not convert.office_capabilities()["word"], reason="Microsoft Word not installed")
def test_word_round_trip(tmp_pdf):
    docx = convert.pdf_to_docx(tmp_pdf(make_doc()))
    pdf = convert.office_to_pdf("roundtrip.docx", docx)
    with pymupdf.open(stream=pdf, filetype="pdf") as d:
        assert "Quarterly Report" in d[0].get_text()


def _workbook(sheets: dict) -> bytes:
    """sheets: name -> (columns, rows, column width, scale chosen by the author or None)."""
    import openpyxl
    from openpyxl.utils import get_column_letter
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, (cols, rows, width, scale) in sheets.items():
        ws = wb.create_sheet(name)
        for r in range(rows):  # every cell says where it is, so each PDF page can be checked
            ws.append([f"{name} row {r}"] + [f"{name}:{c}" for c in range(1, cols)])
        for c in range(1, cols + 1):
            ws.column_dimensions[get_column_letter(c)].width = width
        if scale:
            ws.page_setup.scale = scale
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.skipif(not convert.office_capabilities()["excel"], reason="Microsoft Excel not installed")
def test_excel_sheet_columns_stay_together():
    data = _workbook({"Report": (6, 100, 18, None),   # a bit too wide for portrait (like a financial statement)
                      "Wide": (30, 20, 12, None),     # far too wide: landscape
                      "Narrow": (3, 10, 10, None),    # fits: printed exactly as before
                      "Chosen": (12, 10, 18, 90)})    # a scale the author chose is kept, overflow and all
    with pymupdf.open(stream=convert.office_to_pdf("book.xlsx", data), filetype="pdf") as d:
        pages = {}
        for p in d:
            text = p.get_text()
            pages.setdefault(next(n for n in ("Report", "Wide", "Narrow", "Chosen") if f"{n}:" in text), []).append(text)
        portrait = [d[i].rect.width < d[i].rect.height for i in range(d.page_count)]
        # every page of a sheet has its row labels and its last column side by side
        assert 1 < len(pages["Report"]) <= 3
        assert all("Report row" in t and "Report:5" in t for t in pages["Report"])
        assert len(pages["Wide"]) == 1 and "Wide row" in pages["Wide"][0] and "Wide:29" in pages["Wide"][0]
        assert len(pages["Narrow"]) == 1
        assert len(pages["Chosen"]) > 1 and "Chosen:11" not in pages["Chosen"][0]  # split, as its author set it up
        assert portrait == [True] * len(pages["Report"]) + [False, True] + [True] * len(pages["Chosen"])


# ------------------------------------------------------------------ security / optimize / forms
def test_protect_and_unlock(tmp_pdf):
    data, note = security.protect(tmp_pdf(make_doc()), user_password="open123", allow={"print": False})
    d = open_bytes(data)
    assert d.needs_pass and not d.authenticate("wrong") and d.authenticate("open123")
    assert note["owner_password_generated"]
    plain = security.unlock(data, "open123")
    assert not open_bytes(plain).needs_pass
    with pytest.raises(PermissionError):
        security.unlock(data, "bad")


def test_optimize(tmp_pdf, tmp_path):
    from PIL import Image
    import random
    im = Image.frombytes("RGB", (1600, 1600), bytes(random.getrandbits(8) for _ in range(1600 * 1600 * 3)))
    b = io.BytesIO()
    im.save(b, "PNG")
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(pymupdf.Rect(0, 0, 300, 300), stream=b.getvalue())
    src = tmp_pdf(doc.tobytes())
    stats = security.optimize(src, tmp_path / "o.pdf", preset="small", linearize=True)
    assert stats["after"] < stats["before"]


def test_forms_fill(tmp_pdf):
    doc = pymupdf.open()
    p = doc.new_page()
    w = pymupdf.Widget()
    w.field_type, w.field_name, w.rect = pymupdf.PDF_WIDGET_TYPE_TEXT, "full_name", pymupdf.Rect(72, 72, 300, 92)
    p.add_widget(w)
    c = pymupdf.Widget()
    c.field_type, c.field_name, c.rect = pymupdf.PDF_WIDGET_TYPE_CHECKBOX, "agree", pymupdf.Rect(72, 110, 90, 128)
    p.add_widget(c)
    path = tmp_pdf(doc.tobytes())
    fields = forms.list_fields(path)
    assert {f["name"] for f in fields} == {"full_name", "agree"}
    d = pymupdf.open(path)
    assert forms.fill(d, {"full_name": "Asha Verma", "agree": True}) == 2
    vals = {w.field_name: w.field_value for w in d[0].widgets()}
    assert vals["full_name"] == "Asha Verma" and vals["agree"] not in ("Off", False)


# ------------------------------------------------------------------ workspace
def test_workspace_undo_redo():
    ws = Workspace.create("t.pdf", make_doc(n_pages=3))
    ws.apply("Delete page", lambda d: pages.delete(d, [0]))
    assert pymupdf.open(ws.path).page_count == 2
    ws.undo()
    assert pymupdf.open(ws.path).page_count == 3
    ws.redo()
    assert pymupdf.open(ws.path).page_count == 2
    assert [h["label"] for h in ws.history()] == ["Opened", "Delete page"]
    ws.close()
