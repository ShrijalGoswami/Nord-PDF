"""Rendering and read-only inspection (page images, text blocks, annotations, search)."""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

import pymupdf

from .geometry import page_to_display, rect_list, rgb_to_hex

_CACHE_MAX = 160
_cache: "OrderedDict[tuple, bytes]" = OrderedDict()
_cache_lock = threading.Lock()


def _cached(key, producer):
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    data = producer()
    with _cache_lock:
        _cache[key] = data
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return data


def document_info(path: Path) -> dict:
    with pymupdf.open(path) as doc:
        pages = []
        for p in doc:
            r = p.rect
            pages.append({"width": round(r.width, 2), "height": round(r.height, 2), "rotation": p.rotation})
        has_forms = any(True for p in doc for _ in p.widgets() if _.field_type != pymupdf.PDF_WIDGET_TYPE_SIGNATURE)
        from ..workspace import is_signed  # local import to avoid a cycle
        return {
            "page_count": doc.page_count,
            "pages": pages,
            "metadata": {k: v for k, v in (doc.metadata or {}).items() if v},
            "signed": is_signed(doc),
            "has_forms": has_forms,
            "toc": [{"level": lvl, "title": t, "page": pg} for lvl, t, pg in doc.get_toc(simple=True)],
            "pdf_version": (doc.metadata or {}).get("format", ""),
            "file_size": path.stat().st_size,
        }


def render_page(path: Path, pno: int, scale: float = 1.5, fmt: str = "png") -> bytes:
    scale = max(0.1, min(float(scale), 6.0))
    key = (str(path), pno, round(scale, 3), fmt)

    def produce() -> bytes:
        with pymupdf.open(path) as doc:
            if not 0 <= pno < doc.page_count:
                raise IndexError("page out of range")
            pix = doc[pno].get_pixmap(matrix=pymupdf.Matrix(scale, scale), annots=True, alpha=False)
            return pix.tobytes("jpeg", jpg_quality=82) if fmt == "jpg" else pix.tobytes("png")

    return _cached(key, produce)


_FLAG_ITALIC, _FLAG_SERIF, _FLAG_MONO, _FLAG_BOLD = 2, 4, 8, 16


def text_blocks(path: Path, pno: int) -> list[dict]:
    """Paragraph-level text blocks with style info, in display coordinates.

    This is the "structure reconstruction" step of Acrobat's Edit PDF: a PDF only
    stores positioned glyphs, MuPDF groups them into spans -> lines -> blocks.
    """
    with pymupdf.open(path) as doc:
        page = doc[pno]
        d = page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP)
        blocks = []
        for b in d["blocks"]:
            if b.get("type") != 0:
                continue
            lines_txt, spans_all = [], []
            for line in b["lines"]:
                txt = "".join(s["text"] for s in line["spans"])
                if txt.strip():
                    lines_txt.append(txt.rstrip())
                spans_all.extend(s for s in line["spans"] if s["text"].strip())
            if not spans_all:
                continue
            # Dominant style = style covering most characters
            main = max(spans_all, key=lambda s: len(s["text"].strip()))
            flags = main["flags"]
            fontname = main["font"]
            low = fontname.lower()
            bbox = page_to_display(page, pymupdf.Rect(b["bbox"]))
            line_dir = b["lines"][0].get("dir", (1, 0))
            # baseline-to-baseline distance, so re-typeset text keeps the original leading
            origins = [ln["spans"][0]["origin"] for ln in b["lines"] if ln["spans"]]
            steps = [abs((o2[1] - o1[1]) if abs(line_dir[0]) >= abs(line_dir[1]) else (o2[0] - o1[0]))
                     for o1, o2 in zip(origins, origins[1:])]
            steps = [s for s in steps if s > 0.5]
            pitch = sorted(steps)[len(steps) // 2] if steps else main["size"] * 1.2
            blocks.append({
                "bbox": rect_list(bbox),
                "text": "\n".join(lines_txt),
                "font": fontname,
                "size": round(main["size"], 2),
                "color": rgb_to_hex(main["color"]),
                "bold": bool(flags & _FLAG_BOLD) or "bold" in low or "black" in low or "heavy" in low,
                "italic": bool(flags & _FLAG_ITALIC) or "italic" in low or "oblique" in low,
                "serif": bool(flags & _FLAG_SERIF) or any(k in low for k in ("times", "georgia", "garamond", "serif")) and "sans" not in low,
                "mono": bool(flags & _FLAG_MONO) or any(k in low for k in ("courier", "mono", "consol")),
                "dir": [round(line_dir[0], 3), round(line_dir[1], 3)],
                "line_pitch": round(pitch, 2),
                # first baseline in (unrotated) page space: lets the edit keep text exactly in place
                "baseline": round(origins[0][1], 2) if origins else None,
            })
        return blocks


def words_in_rect(page: pymupdf.Page, rect: pymupdf.Rect) -> list[pymupdf.Rect]:
    """Word boxes (unrotated page space) whose centre lies inside ``rect`` (also
    unrotated), merged per text line - the quads a highlight annotation needs."""
    lines: dict[tuple[int, int], pymupdf.Rect] = {}
    for x0, y0, x1, y1, _w, bno, lno, _wno in page.get_text("words"):
        wr = pymupdf.Rect(x0, y0, x1, y1)
        c = (wr.tl + wr.br) / 2
        if rect.contains(c):
            key = (bno, lno)
            lines[key] = lines[key] | wr if key in lines else wr
    return list(lines.values())


def search(path: Path, query: str, max_hits: int = 500) -> list[dict]:
    hits = []
    with pymupdf.open(path) as doc:
        for page in doc:
            for r in page.search_for(query):
                hits.append({"page": page.number, "rect": rect_list(page_to_display(page, r))})
                if len(hits) >= max_hits:
                    return hits
    return hits


_ANNOT_LABELS = {
    "Highlight": "Highlight", "Underline": "Underline", "StrikeOut": "Strike-out", "Squiggly": "Squiggly",
    "Text": "Sticky note", "FreeText": "Text box", "Square": "Rectangle", "Circle": "Ellipse",
    "Ink": "Drawing", "Line": "Line", "Stamp": "Stamp", "Redact": "Redaction mark",
    "Link": "Link", "Widget": "Form field",
}


def annotations(path: Path, pno: int) -> list[dict]:
    with pymupdf.open(path) as doc:
        page = doc[pno]
        out = []
        for a in page.annots():
            kind = a.type[1]
            out.append({
                "xref": a.xref,
                "type": kind,
                "label": _ANNOT_LABELS.get(kind, kind),
                "rect": rect_list(page_to_display(page, a.rect)),
                "content": a.info.get("content", ""),
                "author": a.info.get("title", ""),
            })
        return out


def all_annotations(path: Path) -> list[dict]:
    with pymupdf.open(path) as doc:
        n = doc.page_count
    out = []
    for pno in range(n):
        for a in annotations(path, pno):
            a["page"] = pno
            out.append(a)
    return out
