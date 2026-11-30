"""Generate demo PDFs for trying out PDFeditor:  python samples/make_samples.py"""
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent


def _logo_png() -> bytes:
    import io

    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (240, 180), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((20, 10, 220, 170), fill=(255, 196, 0, 255))
    d.polygon([(120, 30), (190, 150), (50, 150)], fill=(21, 40, 110, 255))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def _photo_jpeg() -> bytes:
    import io

    from PIL import Image, ImageDraw
    im = Image.new("RGB", (600, 450), (135, 190, 235))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 300, 600, 450), fill=(90, 150, 80))
    d.ellipse((440, 40, 540, 140), fill=(255, 220, 90))
    for x in range(40, 400, 120):
        d.rectangle((x, 180, x + 80, 300), fill=(200, 120, 70))
        d.polygon([(x - 10, 180), (x + 40, 130), (x + 90, 180)], fill=(150, 60, 50))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=88)
    return b.getvalue()


def invoice() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)  # A4
    page.draw_rect(pymupdf.Rect(0, 0, 595, 96), color=None, fill=(0.13, 0.2, 0.45))
    page.insert_text((48, 58), "Northwind Supplies Pvt. Ltd.", fontsize=22, fontname="hebo", color=(1, 1, 1))
    page.insert_text((48, 80), "42 Ring Road, Lajpat Nagar, New Delhi 110024", fontsize=10, color=(0.85, 0.88, 1))
    page.insert_text((48, 140), "TAX INVOICE", fontsize=18, fontname="hebo")
    page.insert_textbox(pymupdf.Rect(48, 152, 300, 230),
                        "Invoice no: INV-2026-0147\nDate: 30 November 2026\nDue: 30 December 2026", fontsize=11)
    page.insert_textbox(pymupdf.Rect(330, 152, 547, 230),
                        "Bill to:\nAcme Learning Academy\naccounts@acme-academy.example\nPAN: ABCDE1234F", fontsize=11)
    # table
    rows = [("Item", "Qty", "Rate", "Amount"), ("A4 paper ream (500 sheets)", "20", "320.00", "6,400.00"),
            ("Laser toner cartridge", "4", "2,150.00", "8,600.00"), ("Whiteboard markers (box)", "10", "180.00", "1,800.00"),
            ("Spiral binding service", "35", "40.00", "1,400.00")]
    x = [48, 330, 400, 470, 547]
    y = 260
    for r, row in enumerate(rows):
        h = 26
        if r == 0:
            page.draw_rect(pymupdf.Rect(x[0], y, x[-1], y + h), color=None, fill=(0.92, 0.94, 0.98))
        for c in range(4):
            page.draw_rect(pymupdf.Rect(x[c], y, x[c + 1], y + h), color=(0.6, 0.6, 0.65), width=0.6)
            page.insert_textbox(pymupdf.Rect(x[c] + 6, y + 7, x[c + 1] - 6, y + h), row[c], fontsize=10,
                                fontname="hebo" if r == 0 else "helv", align=0 if c == 0 else 2)
        y += h
    page.insert_textbox(pymupdf.Rect(330, y + 14, 547, y + 80),
                        "Subtotal: 18,200.00\nGST 18%: 3,276.00\nTotal due: INR 21,476.00", fontsize=11, align=2)
    page.insert_textbox(pymupdf.Rect(48, y + 110, 547, y + 220),
                        "Payment terms: Please pay within 30 days by bank transfer to account 001234567890 "
                        "(IFSC NWSB0000123). Quote the invoice number as reference. Late payments attract "
                        "interest at 1.5% per month.", fontsize=10.5, fontname="tiro")
    page.insert_text((48, 800), "Thank you for your business.", fontsize=10, fontname="heit", color=(0.4, 0.4, 0.45))
    # pictures for trying "Edit -> move/resize/replace/delete image" and "Extract images"
    page.insert_image(pymupdf.Rect(470, 18, 550, 78), stream=_logo_png())
    page.insert_image(pymupdf.Rect(400, 600, 547, 710), stream=_photo_jpeg())

    # page 2: a "scanned" letter (image only - needs OCR to be searchable)
    tmp = pymupdf.open()
    t = tmp.new_page(width=595, height=842)
    t.insert_textbox(pymupdf.Rect(60, 70, 535, 760),
                     "Acme Learning Academy\n\nSubject: Confirmation of order\n\nDear Northwind team,\n\n"
                     "We confirm the order for stationery listed in invoice INV-2026-0147. Please deliver the "
                     "goods to our main campus before the fifteenth of December.\n\nThe payment will be released "
                     "after the delivery is verified by our store manager.\n\nRegards,\nPriya Sharma\nAdministration Office",
                     fontsize=13, fontname="tiro")
    pix = t.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY)
    p2 = doc.new_page(width=595, height=842)
    p2.insert_image(p2.rect, pixmap=pix)
    doc.set_metadata({"title": "Invoice INV-2026-0147", "author": "Northwind Supplies", "creator": "PDFeditor sample"})
    return doc


if __name__ == "__main__":
    out = HERE / "sample-invoice.pdf"
    invoice().save(out, garbage=3, deflate=True)
    print("wrote", out)
