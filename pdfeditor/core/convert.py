"""Conversion to and from PDF.

PDF -> Word/Excel is *reconstruction*: a PDF stores positioned glyphs, not
paragraphs or tables, so converters infer lines, paragraphs, columns and tables from
geometry (pdf2docx for Word, MuPDF table detection for Excel).

Office -> PDF is *delegation*: only Word/Excel/PowerPoint know how to lay out their
own files, so (like Acrobat's PDFMaker add-in) we ask the installed Office to export,
or LibreOffice in headless mode if that is what is installed.
"""
from __future__ import annotations

import html
import io
import os
import shutil
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path

import pymupdf

from .geometry import parse_pages

WORD_EXT = {".doc", ".docx", ".rtf", ".odt", ".wpd"}
EXCEL_EXT = {".xls", ".xlsx", ".xlsm", ".ods", ".csv"}
PPT_EXT = {".ppt", ".pptx", ".odp", ".pps", ".ppsx"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".jfif"}
TEXT_EXT = {".txt", ".md", ".log", ".py", ".json", ".xml", ".csv_text"}
HTML_EXT = {".html", ".htm"}


# ============================================================================ PDF -> X
def pdf_to_docx(src: Path, pages: list[int] | None = None) -> bytes:
    from pdf2docx import Converter

    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "out.docx"
        cv = Converter(str(src))
        try:
            cv.convert(str(out), pages=pages)
        finally:
            cv.close()
        return out.read_bytes()


def pdf_to_xlsx(src: Path, pages: list[int] | None = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    wb.remove(wb.active)
    with pymupdf.open(src) as doc:
        sel = pages if pages is not None else range(doc.page_count)
        for pno in sel:
            page = doc[pno]
            tabs = page.find_tables()
            for ti, tab in enumerate(tabs.tables, 1):
                ws = wb.create_sheet(f"P{pno + 1}-T{ti}"[:31])
                for r, row in enumerate(tab.extract(), 1):
                    for c, val in enumerate(row, 1):
                        cell = ws.cell(row=r, column=c, value=_num(val))
                        if r == 1:
                            cell.font = Font(bold=True)
        if not wb.sheetnames:  # no ruled tables: fall back to one row per text line
            ws = wb.create_sheet("Text")
            r = 1
            for pno in sel:
                for b in doc[pno].get_text("blocks", sort=True):
                    if b[6] != 0:
                        continue
                    for line in b[4].splitlines():
                        if line.strip():
                            cols = [c for c in line.split("  ") if c.strip()]
                            for c, val in enumerate(cols, 1):
                                ws.cell(row=r, column=c, value=_num(val.strip()))
                            r += 1
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _num(v):
    if v is None:
        return None
    s = str(v).strip()
    try:
        t = s.replace(",", "")
        return int(t) if t.lstrip("-").isdigit() else float(t)
    except ValueError:
        return s


def pdf_to_images(src: Path, fmt: str = "png", dpi: int = 150, pages: list[int] | None = None,
                  basename: str = "page") -> tuple[bytes, str]:
    """Returns (data, extension). One page -> the image itself, several -> a ZIP."""
    fmt = "jpg" if fmt in ("jpg", "jpeg") else "png"
    zoom = max(36, min(dpi, 600)) / 72
    with pymupdf.open(src) as doc:
        sel = pages if pages is not None else list(range(doc.page_count))
        images = []
        for pno in sel:
            pix = doc[pno].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            data = pix.tobytes("jpeg", jpg_quality=90) if fmt == "jpg" else pix.tobytes("png")
            images.append((f"{basename}_{pno + 1:03d}.{fmt}", data))
    if len(images) == 1:
        return images[0][1], fmt
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for name, data in images:
            z.writestr(name, data)
    return buf.getvalue(), "zip"


def pdf_to_text(src: Path, pages: list[int] | None = None) -> bytes:
    with pymupdf.open(src) as doc:
        sel = pages if pages is not None else range(doc.page_count)
        parts = [f"--- Page {p + 1} ---\n{doc[p].get_text(sort=True)}" for p in sel]
    return "\n".join(parts).encode("utf-8")


def pdf_to_html(src: Path, pages: list[int] | None = None) -> bytes:
    with pymupdf.open(src) as doc:
        sel = pages if pages is not None else range(doc.page_count)
        body = "\n".join(f'<section class="page" id="page-{p + 1}">{doc[p].get_text("xhtml")}</section>'
                         for p in sel)
        title = html.escape((doc.metadata or {}).get("title") or "Converted PDF")
    page = (f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title>"
            "<style>body{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;"
            "line-height:1.5}section.page{border-bottom:1px solid #ddd;padding:1rem 0}img{max-width:100%}</style>"
            f"</head><body>{body}</body></html>")
    return page.encode("utf-8")


def pdf_to_markdown(src: Path, pages: list[int] | None = None) -> bytes:
    try:
        import pymupdf4llm
    except ImportError:
        return pdf_to_text(src, pages)
    try:
        with pymupdf.open(src) as doc:
            # OCR is a separate, explicit tool in this app: never let the converter start its own
            try:
                md = pymupdf4llm.to_markdown(doc, pages=pages, use_ocr=False)
            except TypeError:  # older pymupdf4llm without the use_ocr switch
                md = pymupdf4llm.to_markdown(doc, pages=pages)
        return md.encode("utf-8")
    except Exception:  # layout analysis failed on an unusual file: plain text beats an error
        import logging
        logging.getLogger("pdfeditor").exception("markdown export failed, falling back to text")
        return pdf_to_text(src, pages)


# ============================================================================ X -> PDF
PAGE_SIZES = ("image", "a4", "letter", "legal", "a3", "a5")
MAX_NATURAL_SIDE = 1191.0  # pt (A3 long side): keeps 72-dpi phone photos from becoming poster-sized pages


def _prepare_image_frames(name: str, data: bytes, rotation: int = 0) -> list[tuple[bytes, int, int, float]]:
    """Decode an image file into page-ready frames: (encoded bytes, width px, height px, dpi).

    * applies the EXIF orientation tag (phone photos are often stored sideways)
    * applies the user's extra rotation
    * keeps JPEGs as JPEG (no generation loss when untouched), lossless sources as PNG
    * expands multi-frame images (TIFF scans, GIFs) into one frame per page
    """
    from PIL import Image, ImageOps, ImageSequence

    try:
        im = Image.open(io.BytesIO(data))
    except Exception as e:
        raise ValueError(f"{name}: not a readable image ({e})")
    fmt = (im.format or "").upper()
    dpi = float((im.info.get("dpi") or (0, 0))[0] or 0)
    frames = []
    for frame in ImageSequence.Iterator(im):
        f = frame.copy()
        orient = f.getexif().get(0x0112, 1) if hasattr(f, "getexif") else 1
        f = ImageOps.exif_transpose(f) if orient != 1 else f
        if rotation % 360:
            f = f.rotate(-(rotation % 360), expand=True)  # PIL rotates counter-clockwise
        untouched = fmt == "JPEG" and orient == 1 and not rotation % 360 and getattr(im, "n_frames", 1) == 1
        buf = io.BytesIO()
        if untouched:
            buf.write(data)
        elif fmt == "JPEG" and f.mode in ("RGB", "L", "CMYK"):
            f.save(buf, "JPEG", quality=92, subsampling=0)
        else:
            if f.mode not in ("RGB", "RGBA", "L", "LA"):
                f = f.convert("RGBA" if "A" in f.getbands() or "transparency" in f.info else "RGB")
            f.save(buf, "PNG", optimize=False)
        frames.append((buf.getvalue(), f.width, f.height, dpi))
    return frames


def images_to_pdf(files: list[tuple[str, bytes]], *, page_size: str = "image", orientation: str = "auto",
                  margin: float = 0, rotations: list[int] | None = None,
                  custom_size: tuple[float, float] | None = None) -> pymupdf.Document:
    """Images -> PDF (Acrobat's "Create PDF from image").

    page_size  : "image" = each page takes the image's own size (from its DPI), or a paper
                 size (a4, letter, legal, a3, a5) with the image fitted inside the margins
    orientation: auto (follow each image) | portrait | landscape  (paper sizes only)
    margin     : points of white space around the image (paper sizes only)
    rotations  : optional extra clockwise rotation per file (0/90/180/270)
    """
    page_size = page_size.lower() if page_size else "image"
    if custom_size:
        page_size = "custom"
    elif page_size not in PAGE_SIZES:
        raise ValueError(f"Unknown page size {page_size}")
    out = pymupdf.open()
    for i, (name, data) in enumerate(files):
        rot = int((rotations or [])[i]) if rotations and i < len(rotations) else 0
        for img_bytes, w, h, dpi in _prepare_image_frames(name, data, rot):
            if page_size == "image":
                scale = 72 / (dpi if dpi >= 50 else 96)
                pw, ph = w * scale, h * scale
                shrink = min(1.0, MAX_NATURAL_SIDE / max(pw, ph))
                pw, ph = pw * shrink, ph * shrink
                page = out.new_page(width=pw, height=ph)
                page.insert_image(page.rect, stream=img_bytes)
                continue
            paper = pymupdf.Rect(0, 0, *custom_size) if custom_size else pymupdf.paper_rect(page_size)
            if orientation != "keep":
                landscape = (orientation == "landscape") or (orientation == "auto" and w > h)
                if landscape != (paper.width > paper.height):
                    paper = pymupdf.Rect(0, 0, paper.height, paper.width)
            page = out.new_page(width=paper.width, height=paper.height)
            m = max(0.0, min(float(margin), min(paper.width, paper.height) / 3))
            page.insert_image(paper + (m, m, -m, -m), stream=img_bytes, keep_proportion=True)
    if out.page_count == 0:
        raise ValueError("No images to convert.")
    return out


def html_to_pdf(html_text: str, *, paper: str = "a4", margin: float = 54) -> pymupdf.Document:
    story = pymupdf.Story(html=html_text)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    mediabox = pymupdf.paper_rect(paper)
    where = mediabox + (margin, margin, -margin, -margin)
    more = True
    guard = 0
    while more and guard < 2000:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
        guard += 1
    writer.close()
    return pymupdf.open("pdf", buf.getvalue())


def text_to_pdf(text: str, **kw) -> pymupdf.Document:
    body = ("<pre style='font-family: monospace; font-size: 10pt; white-space: pre-wrap;'>"
            + html.escape(text) + "</pre>")
    return html_to_pdf(body, **kw)


# ---------------------------------------------------------------- Office via COM / LibreOffice
_com_lock = threading.Lock()


def _office_installed(prog_id: str) -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id + r"\CLSID"):
            return True
    except OSError:
        return False


def _soffice() -> str | None:
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if exe:
        return exe
    for p in (r"C:\Program Files\LibreOffice\program\soffice.exe",
              r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
              "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if Path(p).exists():
            return p
    return None


def office_capabilities() -> dict:
    return {
        "word": _office_installed("Word.Application"),
        "excel": _office_installed("Excel.Application"),
        "powerpoint": _office_installed("PowerPoint.Application"),
        "libreoffice": _soffice() is not None,
    }


def office_to_pdf(name: str, data: bytes) -> bytes:
    ext = Path(name).suffix.lower()
    caps = office_capabilities()
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / ("input" + ext)
        src.write_bytes(data)
        out = Path(td) / "output.pdf"
        if ext in WORD_EXT and caps["word"]:
            _com_export("word", src, out)
        elif ext in EXCEL_EXT and caps["excel"]:
            _com_export("excel", src, out)
        elif ext in PPT_EXT and caps["powerpoint"]:
            _com_export("powerpoint", src, out)
        elif caps["libreoffice"]:
            proc = subprocess.run([_soffice(), "--headless", "--convert-to", "pdf", "--outdir", td, str(src)],
                                  capture_output=True, timeout=300)
            out = Path(td) / "input.pdf"
            if proc.returncode != 0 or not out.exists():
                raise RuntimeError("LibreOffice conversion failed: " + proc.stderr.decode(errors="replace")[-300:])
        else:
            raise RuntimeError(f"Converting {ext} files needs Microsoft Office or LibreOffice installed.")
        return out.read_bytes()


def _com_export(app: str, src: Path, out: Path) -> None:
    import pythoncom
    import win32com.client

    with _com_lock:  # Office automation is single-instance; serialize conversions
        pythoncom.CoInitialize()
        inst = None
        try:
            if app == "word":
                inst = win32com.client.DispatchEx("Word.Application")
                inst.Visible = False
                inst.DisplayAlerts = 0
                d = inst.Documents.Open(str(src), ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False)
                try:
                    d.ExportAsFixedFormat(str(out), 17)  # wdExportFormatPDF
                finally:
                    d.Close(False)
            elif app == "excel":
                inst = win32com.client.DispatchEx("Excel.Application")
                inst.Visible = False
                inst.DisplayAlerts = False
                wb = inst.Workbooks.Open(str(src), ReadOnly=True)
                try:
                    _excel_fit_columns(inst, wb)
                    wb.ExportAsFixedFormat(0, str(out))  # xlTypePDF
                finally:
                    wb.Close(False)
            else:
                inst = win32com.client.DispatchEx("PowerPoint.Application")
                pres = inst.Presentations.Open(str(src), ReadOnly=True, Untitled=False, WithWindow=False)
                try:
                    pres.SaveAs(str(out), 32)  # ppSaveAsPDF
                finally:
                    pres.Close()
        finally:
            if inst is not None:
                try:
                    inst.Quit()
                except Exception:
                    pass
            pythoncom.CoUninitialize()


# Excel PageSetup.PaperSize -> (width, height) in points, portrait. Other sizes are treated as Letter.
_EXCEL_PAPER = {1: (612, 792), 3: (792, 1224), 5: (612, 1008), 7: (522, 756), 8: (842, 1191),
                9: (595, 842), 10: (595, 842), 11: (420, 595), 12: (709, 1003), 13: (516, 729)}
MIN_PORTRAIT_SCALE = 0.6  # a sheet that would be shrunk more than this in portrait is turned to landscape


def _excel_fit_columns(xl, wb) -> None:
    """Excel prints a sheet at 100% and moves the columns that don't fit onto extra pages, so a wide
    table comes out as pages of row labels followed by pages of stray columns. Like Excel's own
    "Fit All Columns on One Page", shrink such sheets to the page width; rows still continue on as
    many pages as needed. Excel only ever shrinks, so sheets that already fit stay exactly as they
    were. Sheets whose author chose a scale, fit-to-pages or manual column breaks are left alone."""
    for ws in wb.Worksheets:
        try:
            if ws.Visible != -1:  # xlSheetVisible: hidden sheets are not exported
                continue
            ps = ws.PageSetup
            if ps.Zoom != 100:  # a chosen scale, or False when fit-to-pages is already set
                continue
            try:
                if any(b.Type == -4135 for b in ws.VPageBreaks):  # xlPageBreakManual
                    continue
            except Exception:  # noqa: BLE001  (needs a printer; then there are no breaks to keep)
                pass
            landscape = False
            if ps.Orientation == 1:  # xlPortrait
                paper_w, paper_h = _EXCEL_PAPER.get(int(ps.PaperSize), (612, 792))
                width = _excel_print_width(ws, ps)
                fits = paper_w - ps.LeftMargin - ps.RightMargin
                landscape = width > 0 and fits / width < MIN_PORTRAIT_SCALE
            xl.PrintCommunication = False  # apply the page setup in one go (much faster)
            try:
                ps.Zoom = False
                ps.FitToPagesWide = 1
                ps.FitToPagesTall = False
                if landscape:
                    ps.Orientation = 2  # xlLandscape
            finally:
                xl.PrintCommunication = True
        except Exception:  # noqa: BLE001  (e.g. no printer installed): export as Excel lays it out
            pass


def _excel_print_width(ws, ps) -> float:
    """Width in points of what Excel prints: the print area, or column A to the last used column
    (or the right edge of a picture or chart beyond it)."""
    if ps.PrintArea:
        return max(a.Width for a in ws.Range(ps.PrintArea).Areas)  # each area prints separately
    used = ws.UsedRange
    width = ws.Range(ws.Cells(1, 1), ws.Cells(1, used.Column + used.Columns.Count - 1)).Width
    return max([width] + [s.Left + s.Width for s in ws.Shapes])


def any_to_pdf(files: list[tuple[str, bytes]], *, image_page_size: str = "a4") -> pymupdf.Document:
    """Acrobat's "Create PDF": combine any supported inputs, in order, into one PDF."""
    out = pymupdf.open()
    pending_images: list[tuple[str, bytes]] = []

    def flush_images():
        if pending_images:
            out.insert_pdf(images_to_pdf(pending_images, page_size=image_page_size, margin=18 if image_page_size != "image" else 0))
            pending_images.clear()

    for name, data in files:
        ext = Path(name).suffix.lower()
        if ext in IMAGE_EXT:
            pending_images.append((name, data))
            continue
        flush_images()
        if ext == ".pdf":
            part = pymupdf.open(stream=data, filetype="pdf")
        elif ext in HTML_EXT:
            part = html_to_pdf(data.decode("utf-8", errors="replace"))
        elif ext in TEXT_EXT:
            part = text_to_pdf(data.decode("utf-8", errors="replace"))
        elif ext in WORD_EXT | EXCEL_EXT | PPT_EXT:
            part = pymupdf.open(stream=office_to_pdf(name, data), filetype="pdf")
        else:
            raise ValueError(f"Unsupported file type: {name}")
        out.insert_pdf(part)
        part.close()
    flush_images()
    if out.page_count == 0:
        raise ValueError("Nothing to convert.")
    return out


EXPORTERS = {
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", pdf_to_docx),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", pdf_to_xlsx),
    "txt": ("text/plain; charset=utf-8", pdf_to_text),
    "html": ("text/html; charset=utf-8", pdf_to_html),
    "md": ("text/markdown; charset=utf-8", pdf_to_markdown),
}


def export(src: Path, fmt: str, pages_spec=None, dpi: int = 150, basename: str = "document") -> tuple[bytes, str, str]:
    """Returns (data, mime, extension)."""
    with pymupdf.open(src) as doc:
        pages = None if not pages_spec else parse_pages(pages_spec, doc.page_count)
    if fmt in ("png", "jpg"):
        data, ext = pdf_to_images(src, fmt, dpi, pages, basename)
        mime = {"png": "image/png", "jpg": "image/jpeg", "zip": "application/zip"}[ext]
        return data, mime, ext
    if fmt not in EXPORTERS:
        raise ValueError(f"Unknown export format: {fmt}")
    mime, fn = EXPORTERS[fmt]
    return fn(src, pages), mime, fmt
