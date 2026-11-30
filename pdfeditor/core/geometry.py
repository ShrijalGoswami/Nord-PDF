"""Coordinate conversion between what the user sees and what is stored in the file.

The browser works in *display space*: points (1/72 in), origin top-left, after the
page's /Rotate has been applied - i.e. exactly what is on screen.

PDF objects (annotations, inserted text/images) live in the *unrotated* page space,
and MuPDF's text extraction, search and annotation rects also report unrotated
coordinates. ``page.rotation_matrix`` maps unrotated -> display and
``page.derotation_matrix`` maps display -> unrotated.

For tools that write raw PDF (pyHanko, pikepdf) we additionally need real PDF user
space: origin bottom-left and offset by the MediaBox; ``page.transformation_matrix``
maps PDF user space -> MuPDF unrotated space, so its inverse goes the other way.
"""
from __future__ import annotations

from typing import Iterable, Sequence

import pymupdf


def rect_from(value: Sequence[float]) -> pymupdf.Rect:
    if len(value) != 4:
        raise ValueError("rect must be [x0, y0, x1, y1]")
    r = pymupdf.Rect(*map(float, value))
    r.normalize()
    return r


def display_to_page(page: pymupdf.Page, rect: Sequence[float] | pymupdf.Rect) -> pymupdf.Rect:
    """Display-space rect -> unrotated MuPDF page space (for insert_*/annotations)."""
    r = rect if isinstance(rect, pymupdf.Rect) else rect_from(rect)
    out = r * page.derotation_matrix
    out.normalize()
    return out


def display_point_to_page(page: pymupdf.Page, pt: Sequence[float]) -> pymupdf.Point:
    return pymupdf.Point(float(pt[0]), float(pt[1])) * page.derotation_matrix


def page_to_display(page: pymupdf.Page, rect: pymupdf.Rect) -> pymupdf.Rect:
    out = pymupdf.Rect(rect) * page.rotation_matrix
    out.normalize()
    return out


def rotate_for_direction(direction: Sequence[float]) -> int:
    """insert_textbox ``rotate`` value that reproduces a text line direction (unrotated space)."""
    dx, dy = direction
    if abs(dx) >= abs(dy):
        return 0 if dx >= 0 else 180
    return 90 if dy < 0 else 270


def display_to_pdf_user(page: pymupdf.Page, rect: Sequence[float]) -> tuple[float, float, float, float]:
    """Display-space rect -> PDF user space [x0 y0 x1 y1] (bottom-left origin)."""
    r = display_to_page(page, rect) * ~page.transformation_matrix
    r.normalize()
    return (r.x0, r.y0, r.x1, r.y1)


def rect_list(r: pymupdf.Rect, nd: int = 2) -> list[float]:
    return [round(r.x0, nd), round(r.y0, nd), round(r.x1, nd), round(r.y1, nd)]


def parse_pages(spec: str | Iterable[int] | None, page_count: int) -> list[int]:
    """'1-3,5,8-' (1-based, as typed by users) or a list of 0-based ints -> sorted 0-based list."""
    if spec is None or spec == "" or spec == "all":
        return list(range(page_count))
    if not isinstance(spec, str):
        pages = sorted({int(p) for p in spec})
    else:
        pages_set: set[int] = set()
        for part in spec.replace(" ", "").split(","):
            if not part:
                continue
            if "-" in part:
                a, b = part.split("-", 1)
                start = int(a) if a else 1
                end = int(b) if b else page_count
                pages_set.update(range(start - 1, end))
            else:
                pages_set.add(int(part) - 1)
        pages = sorted(pages_set)
    bad = [p for p in pages if not 0 <= p < page_count]
    if bad:
        raise ValueError(f"Page {bad[0] + 1} does not exist (document has {page_count} pages).")
    if not pages:
        raise ValueError("No pages selected.")
    return pages


def hex_to_rgb(color: str | Sequence[float] | None, default=(0, 0, 0)) -> tuple[float, float, float]:
    if color is None or color == "":
        return default
    if isinstance(color, str):
        c = color.lstrip("#")
        if len(c) == 3:
            c = "".join(ch * 2 for ch in c)
        return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]
    return tuple(float(x) for x in color[:3])  # type: ignore[return-value]


def rgb_to_hex(rgb: int | Sequence[float]) -> str:
    if isinstance(rgb, int):  # MuPDF span colour is packed sRGB int
        return f"#{rgb:06x}"
    return "#" + "".join(f"{round(max(0, min(1, v)) * 255):02x}" for v in rgb[:3])
