"""Organize pages: these only touch the page tree (/Pages /Kids), /Rotate and /CropBox."""
from __future__ import annotations

import io
import zipfile

import pymupdf

from .geometry import display_to_page, parse_pages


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


def crop(doc: pymupdf.Document, pages, rect, *, reference_page: int | None = None) -> None:
    """Set the CropBox. Note: cropped-away content still exists in the file."""
    sel = parse_pages(pages, doc.page_count)
    ref_page = doc[reference_page if reference_page is not None else sel[0]]
    unrot = display_to_page(ref_page, rect)
    for pno in sel:
        p = doc[pno]
        r = unrot & p.mediabox  # clamp
        if r.is_empty or r.width < 10 or r.height < 10:
            raise ValueError("Crop area is too small.")
        p.set_cropbox(r)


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
