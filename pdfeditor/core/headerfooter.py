"""Headers, footers, page numbers and Bates numbering (Acrobat's Edit PDF -> Header & Footer).

Each piece of text is written into the page content as a *pagination artifact*:

    /Artifact << /Type /Pagination /Subtype /Footer >> BDC
      q  a b c d e f cm  BT /HF0 9 Tf ... (Page 3 of 10) Tj ET  Q
    EMC

* /Subtype /Header or /Footer is the PDF-standard label (ISO 32000 §14.8.2.2), so screen
  readers skip it and "Remove headers & footers" can find it again later.
* The matrix maps *displayed* page space to PDF user space, so on a page with /Rotate 90
  the footer still appears at the bottom of what the reader sees.
* Tokens are resolved per page:  {page} {pages} {bates} {date} {time} {file} {title}
* Bates numbering = a unique, sequential, zero-padded identifier per page (legal discovery):
  prefix + number + suffix, e.g. ACME000017.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pikepdf
import pymupdf
from pikepdf import Dictionary, Name

from .watermark import _FONTS, _display_to_user, _f, _hex_text, _page_geometry, _rgb, remove_artifacts

POSITIONS = ("header_left", "header_center", "header_right", "footer_left", "footer_center", "footer_right")


def resolve(text: str, *, page: int, pages: int, bates: str, filename: str, title: str, now: datetime,
            date_format: str = "%d/%m/%Y") -> str:
    out = text.replace("\n", " ")
    for token, value in (("{page}", str(page)), ("{pages}", str(pages)), ("{bates}", bates),
                         ("{date}", now.strftime(date_format)), ("{time}", now.strftime("%H:%M")),
                         ("{file}", filename), ("{title}", title)):
        out = out.replace(token, value)
    return out


def add_header_footer(src: Path, dst: Path, texts: dict[str, str], *, pages: list[int] | None = None,
                      family: str = "sans", bold: bool = False, size: float = 10, color: str = "#000000",
                      margin_top: float = 36, margin_bottom: float = 30, margin_side: float = 54,
                      start_number: int | None = None, bates_prefix: str = "", bates_start: int = 1,
                      bates_digits: int = 6, bates_suffix: str = "", filename: str = "", title: str = "",
                      date_format: str = "%d/%m/%Y") -> dict:
    texts = {k: (texts.get(k) or "").strip() for k in POSITIONS}
    if not any(texts.values()):
        raise ValueError("Enter text for at least one header or footer position.")
    size = max(4.0, min(float(size), 72.0))
    bates_digits = max(1, min(int(bates_digits), 12))
    pdf = pikepdf.open(src)
    total = len(pdf.pages)
    sel = list(range(total)) if pages is None else pages
    base_font, metrics = _FONTS[(family if family in ("sans", "serif", "mono") else "sans", bool(bold))]
    font = pdf.make_indirect(Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name("/" + base_font),
                                        Encoding=Name.WinAnsiEncoding))
    r, g, b = _rgb(color)
    now = datetime.now()
    shown_total = total if start_number is None else start_number + len(sel) - 1
    first_bates = last_bates = ""
    for k, pno in enumerate(sel):
        page = pdf.pages[pno]
        box, rot = _page_geometry(page.obj)
        bw, bh = box[2] - box[0], box[3] - box[1]
        w, h = (bh, bw) if rot in (90, 270) else (bw, bh)
        number = pno + 1 if start_number is None else start_number + k
        bates = f"{bates_prefix}{str(bates_start + k).zfill(bates_digits)}{bates_suffix}"
        first_bates = first_bates or bates
        last_bates = bates
        fname = page.add_resource(font, Name.Font, prefix="HF")
        m = " ".join(_f(v) for v in _display_to_user(rot, box))
        chunks = []
        for pos, raw in texts.items():
            if not raw:
                continue
            text = resolve(raw, page=number, pages=shown_total, bates=bates, filename=filename, title=title,
                           now=now, date_format=date_format)
            tw = pymupdf.get_text_length(text, fontname=metrics, fontsize=size)
            where, align = pos.split("_")
            x = {"left": margin_side, "center": (w - tw) / 2, "right": w - margin_side - tw}[align]
            y = h - margin_top - size * 0.75 if where == "header" else margin_bottom
            sub = "Header" if where == "header" else "Footer"
            chunks.append(
                f"/Artifact <</Type /Pagination /Subtype /{sub}>> BDC\n"
                f"q {m} cm BT {fname} {_f(size)} Tf {_f(r)} {_f(g)} {_f(b)} rg "
                f"1 0 0 1 {_f(x)} {_f(y)} Tm {_hex_text(text)} Tj ET Q\nEMC\n")
        page.contents_add(pikepdf.Stream(pdf, b"q\n"), prepend=True)
        page.contents_add(pikepdf.Stream(pdf, ("\nQ\n" + "".join(chunks)).encode()))
    pdf.save(dst)
    pdf.close()
    result = {"pages": len(sel)}
    if any("{bates}" in t for t in texts.values()):
        result["bates_range"] = [first_bates, last_bates]
    return result


def remove_header_footer(src: Path, dst: Path) -> int:
    return remove_artifacts(src, dst, ("Header", "Footer"))
