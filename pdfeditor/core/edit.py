"""Page-content editing, comments (annotations) and true redaction.

All functions take an open ``pymupdf.Document`` and mutate it; the workspace layer
decides how the result is saved (incremental vs. full rewrite).
Coordinates arriving from the UI are in display space (see geometry.py).
"""
from __future__ import annotations

import base64
from pathlib import Path

import pymupdf

from .geometry import (display_point_to_page, display_to_page, hex_to_rgb, rect_from,
                       rotate_for_direction)
from .render import words_in_rect

# --------------------------------------------------------------------------- fonts
# The 14 standard PDF fonts need no embedding; MuPDF short names:
_BASE14 = {
    ("sans", False, False): "helv", ("sans", True, False): "hebo",
    ("sans", False, True): "heit", ("sans", True, True): "hebi",
    ("serif", False, False): "tiro", ("serif", True, False): "tibo",
    ("serif", False, True): "tiit", ("serif", True, True): "tibi",
    ("mono", False, False): "cour", ("mono", True, False): "cobo",
    ("mono", False, True): "coit", ("mono", True, True): "cobi",
}

# Unicode fallback (non Latin-1 text) - fonts that ship with Windows; first one found wins.
_UNICODE_FONTS = [
    Path(r"C:\Windows\Fonts\arial.ttf"), Path(r"C:\Windows\Fonts\segoeui.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), Path("/Library/Fonts/Arial Unicode.ttf"),
]


def pick_font(family: str = "sans", bold: bool = False, italic: bool = False, text: str = "") -> dict:
    """Font substitution, the same problem Acrobat solves when the embedded subset
    font lacks the glyphs you type: choose the closest standard font."""
    family = family if family in ("sans", "serif", "mono") else "sans"
    needs_unicode = any(ord(ch) > 255 for ch in text)
    if needs_unicode:
        for f in _UNICODE_FONTS:
            if f.exists():
                return {"fontname": "UniFallback", "fontfile": str(f)}
        return {"fontname": "china-s"}  # MuPDF built-in CJK font, also covers Latin
    return {"fontname": _BASE14[(family, bool(bold), bool(italic))]}


def _text_length(text: str, font: dict, size: float) -> float:
    if "fontfile" in font:
        return pymupdf.Font(fontfile=font["fontfile"]).text_length(text, fontsize=size)
    return pymupdf.get_text_length(text, fontname=font["fontname"], fontsize=size)


def _grow(rect: pymupdf.Rect, rotate: int, amount: float) -> pymupdf.Rect:
    """Extend a text box in the direction its lines advance (depends on text rotation)."""
    r = pymupdf.Rect(rect)
    if rotate == 0:
        r.y1 += amount
    elif rotate == 90:
        r.x1 += amount
    elif rotate == 180:
        r.y0 -= amount
    else:
        r.x0 -= amount
    return r


def _insert_fitting_text(page: pymupdf.Page, rect: pymupdf.Rect, text: str, font: dict, size: float,
                         color, align: int, rotate: int = 0, min_scale: float = 0.6,
                         line_pitch: float | None = None) -> float:
    """insert_textbox writes nothing and returns <0 if the text does not fit.
    Strategy (like Acrobat's reflow): grow the box in reading direction, then shrink the font.
    ``line_pitch`` (baseline-to-baseline, pt) reproduces the original leading."""
    factor = (line_pitch / size) if line_pitch else 1.2
    factor = max(0.9, min(factor, 3.0))
    extent = rect.height if rotate in (0, 180) else rect.width
    candidates = [rect, _grow(rect, rotate, extent * 2 + size * 3)]
    s = size
    while s >= size * min_scale:
        for r in candidates:
            rc = page.insert_textbox(r, text, fontsize=s, color=color, align=align, rotate=rotate,
                                     lineheight=factor, **font)
            if rc >= 0:
                return s
        s -= max(0.25, size * 0.05)
    # Last resort: allow overflow at minimum size (never silently drop user text).
    page.insert_textbox(_grow(rect, rotate, 5000), text, fontsize=size * min_scale, color=color,
                        align=align, rotate=rotate, lineheight=factor, **font)
    return size * min_scale


def _right_limit(page: pymupdf.Page, target: pymupdf.Rect) -> float:
    """How far a left-aligned block may widen before it would run into the next text
    block on the same lines (or the right page margin)."""
    limit = page.mediabox.width - 36
    for b in page.get_text("blocks"):
        r = pymupdf.Rect(b[:4])
        if r.x0 >= target.x1 - 1 and r.y1 > target.y0 and r.y0 < target.y1:
            limit = min(limit, r.x0 - 8)
    return max(limit, target.x1)


_ALIGN = {"left": pymupdf.TEXT_ALIGN_LEFT, "center": pymupdf.TEXT_ALIGN_CENTER,
          "right": pymupdf.TEXT_ALIGN_RIGHT, "justify": pymupdf.TEXT_ALIGN_JUSTIFY}


# --------------------------------------------------------------------------- text editing
def edit_text_block(doc: pymupdf.Document, pno: int, bbox, text: str, *, size: float = 11,
                    color: str = "#000000", family: str = "sans", bold: bool = False, italic: bool = False,
                    align: str = "left", direction=(1, 0), line_pitch: float | None = None,
                    baseline: float | None = None) -> dict:
    """Replace the text inside ``bbox`` with ``text``.

    1. remove only the *text operators* under the box (images/vector art untouched)
    2. typeset the new text into the same box with a substitute font, keeping the
       original writing direction and line spacing
    """
    page = doc[pno]
    target = display_to_page(page, rect_from(bbox))
    rotate = rotate_for_direction(direction)
    right = _right_limit(page, target) if rotate == 0 and align == "left" else None
    # Shrink slightly so glyphs of neighbouring lines that merely touch the box survive.
    shrink = min(1.0, target.height * 0.15, target.width * 0.15)
    page.add_redact_annot(target + (shrink, shrink, -shrink, -shrink), fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    if text.strip():
        font = pick_font(family, bold, italic, text)
        # A little slack: the original block bbox is tight around the glyphs.
        pad = size * 0.4
        box = target + (-pad * 0.2, -pad * 0.4, pad, pad * 0.6) if rotate == 0 else target + (-pad, -pad, pad, pad)
        if right is not None:  # left-aligned text may widen instead of wrapping early
            box.x1 = max(box.x1, right)
        if rotate == 0 and baseline is not None:
            # insert_textbox puts the first baseline at top + ascender*size: solve for top
            f = pymupdf.Font(fontfile=font["fontfile"]) if "fontfile" in font else pymupdf.Font(font["fontname"])
            box.y0 = baseline - f.ascender * size
        used = _insert_fitting_text(page, box, text, font, float(size), hex_to_rgb(color),
                                    _ALIGN.get(align, 0), rotate=rotate, line_pitch=line_pitch)
        return {"font_size_used": round(used, 2), "font": font["fontname"]}
    return {"deleted": True}


def add_text(doc: pymupdf.Document, pno: int, rect, text: str, *, size: float = 12, color: str = "#000000",
             family: str = "sans", bold: bool = False, italic: bool = False, align: str = "left") -> dict:
    page = doc[pno]
    target = display_to_page(page, rect)
    font = pick_font(family, bold, italic, text)
    # rotate=page.rotation makes the text upright in the *displayed* orientation
    used = _insert_fitting_text(page, target, text, font, float(size), hex_to_rgb(color), _ALIGN.get(align, 0),
                                rotate=page.rotation)
    return {"font_size_used": round(used, 2)}


def decode_data_url(data: str) -> bytes:
    if data.startswith("data:"):
        data = data.split(",", 1)[1]
    return base64.b64decode(data)


def add_image(doc: pymupdf.Document, pno: int, rect, image_data: str, *, keep_proportion: bool = True,
              overlay: bool = True) -> None:
    page = doc[pno]
    page.insert_image(display_to_page(page, rect), stream=decode_data_url(image_data),
                      keep_proportion=keep_proportion, overlay=overlay, rotate=page.rotation)


def add_shape(doc: pymupdf.Document, pno: int, rect, *, shape: str = "rect", stroke: str = "#000000",
              fill: str | None = None, width: float = 1.5) -> None:
    """Vector shape drawn directly into the page content (not a comment)."""
    page = doc[pno]
    r = display_to_page(page, rect)
    sh = page.new_shape()
    if shape == "ellipse":
        sh.draw_oval(r)
    elif shape == "line":
        sh.draw_line(r.tl, r.br)
    else:
        sh.draw_rect(r)
    sh.finish(color=hex_to_rgb(stroke) if stroke else None, fill=hex_to_rgb(fill) if fill else None, width=width)
    sh.commit()


# --------------------------------------------------------------------------- comments
def add_annotation(doc: pymupdf.Document, pno: int, kind: str, *, rect=None, points=None, text: str = "",
                   color: str = "#ffd400", width: float = 2.0, author: str = "", opacity: float = 1.0) -> dict:
    """Comments are annotation objects layered above page content (not part of it)."""
    page = doc[pno]
    rgb = hex_to_rgb(color)
    annot = None
    if kind in ("highlight", "underline", "strikeout", "squiggly"):
        line_rects = words_in_rect(page, display_to_page(page, rect))
        if not line_rects:
            raise ValueError("No text under the selection to mark up.")
        quads = [r.quad for r in line_rects]
        maker = {"highlight": page.add_highlight_annot, "underline": page.add_underline_annot,
                 "strikeout": page.add_strikeout_annot, "squiggly": page.add_squiggly_annot}[kind]
        annot = maker(quads=quads)
        annot.set_colors(stroke=rgb)
    elif kind == "note":
        pt = display_point_to_page(page, points[0] if points else rect_from(rect).tl)
        annot = page.add_text_annot(pt, text or "", icon="Comment")
        annot.set_colors(stroke=rgb)
    elif kind == "textbox":
        r = display_to_page(page, rect)
        annot = page.add_freetext_annot(r, text or "", fontsize=12, text_color=hex_to_rgb("#000000"),
                                        fill_color=rgb, rotate=page.rotation)
    elif kind in ("rect", "ellipse"):
        r = display_to_page(page, rect)
        annot = page.add_rect_annot(r) if kind == "rect" else page.add_circle_annot(r)
        annot.set_colors(stroke=rgb)
        annot.set_border(width=width)
    elif kind == "ink":
        # one stroke [[x, y], ...] or several [[[x, y], ...], ...] (what the Draw tool sends)
        strokes = points if points and isinstance(points[0][0], (list, tuple)) else [points or []]
        strokes = [s for s in strokes if len(s) >= 2]
        if not strokes:
            raise ValueError("A drawing needs at least two points.")
        ink = [[tuple(display_point_to_page(page, p)) for p in s] for s in strokes]
        annot = page.add_ink_annot(ink)
        annot.set_colors(stroke=rgb)
        annot.set_border(width=width)
    else:
        raise ValueError(f"Unknown annotation type: {kind}")
    if author or text:
        info = {}
        if author:
            info["title"] = author
        if text and kind not in ("textbox",):
            info["content"] = text
        annot.set_info(**info)
    if opacity < 1:
        annot.set_opacity(opacity)
    annot.update()
    return {"xref": annot.xref}


def delete_annotation(doc: pymupdf.Document, pno: int, xref: int) -> None:
    page = doc[pno]
    for a in page.annots():
        if a.xref == xref:
            page.delete_annot(a)
            return
    raise ValueError("Annotation not found.")


def update_annotation_text(doc: pymupdf.Document, pno: int, xref: int, text: str) -> None:
    page = doc[pno]
    for a in page.annots():
        if a.xref == xref:
            a.set_info(content=text)
            a.update()
            return
    raise ValueError("Annotation not found.")


def flatten(doc: pymupdf.Document) -> None:
    """Burn annotation and form-field appearances into the page content."""
    doc.bake(annots=True, widgets=True)


# --------------------------------------------------------------------------- redaction
def redact_areas(doc: pymupdf.Document, areas: list[dict], *, fill: str = "#000000",
                 overlay_text: str = "") -> int:
    """True redaction: glyphs, image pixels and vector art inside the areas are deleted
    from the content streams (the caller must full-save so nothing survives)."""
    by_page: dict[int, list] = {}
    for a in areas:
        by_page.setdefault(int(a["page"]), []).append(a["rect"])
    for pno, rects in by_page.items():
        page = doc[pno]
        for r in rects:
            page.add_redact_annot(display_to_page(page, r), text=overlay_text or None,
                                  fill=hex_to_rgb(fill), text_color=(1, 1, 1))
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED)
    return sum(len(v) for v in by_page.values())


def redact_search(doc: pymupdf.Document, terms: list[str], *, fill: str = "#000000",
                  case_sensitive: bool = False) -> int:
    count = 0
    for page in doc:
        hits = []
        for term in terms:
            term = term.strip()
            if not term:
                continue
            for r in page.search_for(term):
                if case_sensitive:
                    found = page.get_textbox(r).strip()
                    if term not in found:
                        continue
                hits.append(r)
        for r in hits:  # search hits are already in unrotated page space
            page.add_redact_annot(r, fill=hex_to_rgb(fill))
        if hits:
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS)
            count += len(hits)
    return count
