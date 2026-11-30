"""Organize pages: these only touch the page tree (/Pages /Kids), /Rotate and /CropBox."""
from __future__ import annotations

import io
import zipfile

import pymupdf

from .geometry import display_to_pdf_user, parse_pages


def rotate(doc: pymupdf.Document, pages, angle: int) -> None:
    if angle % 90:
        raise ValueError("Rotation must be a multiple of 90 degrees.")
    for pno in parse_pages(pages, doc.page_count):
        p = doc[pno]
        p.set_rotation((p.rotation + angle) % 360)


def delete(doc: pymupdf.Document, pages) -> None:
    sel = parse_pages(pages, doc.page_count)
    if len(sel) >= doc.page_count:
        raise ValueError("A PDF must keep at least one page.")
    doc.delete_pages(sel)


def reorder(doc: pymupdf.Document, order: list[int]) -> None:
    """``order`` is the new sequence of existing 0-based page numbers (a permutation)."""
    if sorted(order) != list(range(doc.page_count)):
        raise ValueError("Order must contain every page exactly once.")
    doc.select(order)


def move(doc: pymupdf.Document, pno: int, to: int) -> None:
    order = list(range(doc.page_count))
    order.insert(to, order.pop(pno))
    doc.select(order)


def insert_blank(doc: pymupdf.Document, at: int, width: float | None = None, height: float | None = None) -> None:
    ref = doc[min(max(at - 1, 0), doc.page_count - 1)].rect if doc.page_count else pymupdf.paper_rect("a4")
    doc.new_page(pno=at, width=width or ref.width, height=height or ref.height)


def duplicate(doc: pymupdf.Document, pno: int) -> None:
    doc.fullcopy_page(pno, pno + 1 if pno + 1 < doc.page_count else -1)


def insert_pdf(doc: pymupdf.Document, other_bytes: bytes, at: int | None = None) -> int:
    with pymupdf.open(stream=other_bytes, filetype="pdf") as other:
        if other.needs_pass:
            raise ValueError("The inserted PDF is password protected.")
        n = other.page_count
        doc.insert_pdf(other, start_at=-1 if at is None else at)
    return n


def crop(doc: pymupdf.Document, pages, rect) -> None:
    """Set the CropBox to `rect`, given in display coordinates (the page as the user sees it).

    Written straight into /CropBox in PDF user space, so it is right for pages that are already
    cropped or whose MediaBox does not start at 0,0 (set_cropbox expects yet another space).
    Note: cropped-away content still exists in the file.
    """
    sel = parse_pages(pages, doc.page_count)
    boxes = []
    for pno in sel:  # validate every page before changing any
        p = doc[pno]
        x0, y0, x1, y1 = display_to_pdf_user(p, rect)
        mb = p.mediabox  # PDF user space
        x0, y0, x1, y1 = max(x0, mb.x0), max(y0, mb.y0), min(x1, mb.x1), min(y1, mb.y1)
        if x1 - x0 < 10 or y1 - y0 < 10:
            raise ValueError("Crop area is too small.")
        boxes.append((p, f"[{x0:.2f} {y0:.2f} {x1:.2f} {y1:.2f}]"))
    for p, box in boxes:
        doc.xref_set_key(p.xref, "CropBox", box)


def merge(files: list[tuple[str, bytes]]) -> pymupdf.Document:
    out = pymupdf.open()
    for name, data in files:
        with pymupdf.open(stream=data, filetype="pdf") as src:
            if src.needs_pass:
                raise ValueError(f"{name} is password protected; unlock it first.")
            out.insert_pdf(src)
    if out.page_count == 0:
        raise ValueError("Nothing to merge.")
    return out


def extract(doc: pymupdf.Document, pages) -> bytes:
    sel = parse_pages(pages, doc.page_count)
    out = pymupdf.open()
    for pno in sel:
        out.insert_pdf(doc, from_page=pno, to_page=pno)
    return out.tobytes(garbage=3, deflate=True)


def split(doc: pymupdf.Document, *, every: int | None = None, ranges: str | None = None,
          basename: str = "document") -> bytes:
    """Return a ZIP containing the parts."""
    parts: list[list[int]] = []
    if ranges:
        for chunk in ranges.split(";"):
            chunk = chunk.strip()
            if chunk:
                parts.append(parse_pages(chunk, doc.page_count))
    else:
        n = max(1, int(every or 1))
        parts = [list(range(i, min(i + n, doc.page_count))) for i in range(0, doc.page_count, n)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i, sel in enumerate(parts, 1):
            label = f"{sel[0] + 1}" if len(sel) == 1 else f"{sel[0] + 1}-{sel[-1] + 1}"
            z.writestr(f"{basename}_part{i:02d}_p{label}.pdf", extract(doc, sel))
    return buf.getvalue()
