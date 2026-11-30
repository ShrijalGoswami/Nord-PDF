"""OCR: turn scanned pages into searchable-image PDFs ("sandwich" PDFs).

Pipeline per page (same as Acrobat's Scan & OCR -> "Searchable Image"):
  1. render the page to a high-resolution bitmap
  2. run a recognition engine -> text items with pixel bounding boxes
  3. write each item back as INVISIBLE text (render mode 3: no fill, no stroke),
     positioned on the item's baseline and horizontally scaled to the box width,
     so selection/search highlights land exactly on the image of the word.

Engines are pluggable: Tesseract (if installed, word-level boxes, many languages)
or RapidOCR (pip-installable ONNX models, works offline, line-level boxes).
"""
from __future__ import annotations

import csv
import io
import os
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .geometry import display_point_to_page


@dataclass
class OcrItem:
    text: str
    bbox: tuple[float, float, float, float]  # pixels, top-left origin
    confidence: float


class OcrEngine:
    name = "base"
    word_level = False

    def recognize(self, png: bytes, lang: str) -> list[OcrItem]:  # pragma: no cover - interface
        raise NotImplementedError


class TesseractEngine(OcrEngine):
    name = "tesseract"
    word_level = True

    def __init__(self, exe: str):
        self.exe = exe

    @staticmethod
    def locate() -> str | None:
        exe = os.environ.get("TESSERACT_CMD") or shutil.which("tesseract")
        if exe:
            return exe
        for p in (r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                  r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                  os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe")):
            if Path(p).exists():
                return p
        return None

    def recognize(self, png: bytes, lang: str) -> list[OcrItem]:
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "page.png"
            img.write_bytes(png)
            proc = subprocess.run([self.exe, str(img), "stdout", "-l", lang or "eng", "--psm", "3", "tsv"],
                                  capture_output=True, timeout=600,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode != 0:
            raise RuntimeError("Tesseract failed: " + proc.stderr.decode(errors="replace")[-400:])
        items = []
        reader = csv.DictReader(io.StringIO(proc.stdout.decode("utf-8", errors="replace")), delimiter="\t",
                                quoting=csv.QUOTE_NONE)
        for row in reader:
            if row.get("level") != "5":
                continue
            text = (row.get("text") or "").strip()
            conf = float(row.get("conf") or -1)
            if not text or conf < 0:
                continue
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            items.append(OcrItem(text, (x, y, x + w, y + h), conf / 100))
        return items

    def languages(self) -> list[str]:
        try:
            out = subprocess.run([self.exe, "--list-langs"], capture_output=True, timeout=20,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return [ln.strip() for ln in out.stdout.decode().splitlines()[1:] if ln.strip()]
        except Exception:
            return ["eng"]


class RapidOcrEngine(OcrEngine):
    name = "rapidocr"
    word_level = False
    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        with RapidOcrEngine._lock:
            if RapidOcrEngine._instance is None:
                from rapidocr_onnxruntime import RapidOCR
                RapidOcrEngine._instance = RapidOCR()
        self.engine = RapidOcrEngine._instance

    @staticmethod
    def available() -> bool:
        try:
            import rapidocr_onnxruntime  # noqa: F401
            return True
        except Exception:
            return False

    def recognize(self, png: bytes, lang: str) -> list[OcrItem]:
        with RapidOcrEngine._lock:  # onnxruntime session is not re-entrant-safe for our use
            result, _ = self.engine(png)
        items = []
        for box, text, score in result or []:
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            text = str(text).strip()
            if text:
                items.append(OcrItem(text, (min(xs), min(ys), max(xs), max(ys)), float(score)))
        return items


def available_engines() -> list[dict]:
    out = []
    exe = TesseractEngine.locate()
    if exe:
        out.append({"id": "tesseract", "label": "Tesseract (word-level, multi-language)",
                    "languages": TesseractEngine(exe).languages()})
    if RapidOcrEngine.available():
        out.append({"id": "rapidocr", "label": "RapidOCR (built-in, English/Chinese)", "languages": ["en+ch"]})
    return out


def get_engine(name: str | None) -> OcrEngine:
    exe = TesseractEngine.locate()
    if name in (None, "", "auto"):
        name = "tesseract" if exe else "rapidocr"
    if name == "tesseract":
        if not exe:
            raise RuntimeError("Tesseract is not installed. Install it (e.g. `winget install UB-Mannheim.TesseractOCR`) "
                               "or use the built-in RapidOCR engine.")
        return TesseractEngine(exe)
    if name == "rapidocr":
        if not RapidOcrEngine.available():
            raise RuntimeError("RapidOCR is not installed: pip install rapidocr-onnxruntime")
        return RapidOcrEngine()
    raise ValueError(f"Unknown OCR engine {name}")


_unicode_font: pymupdf.Font | None = None


def _font_for(text: str) -> tuple[dict, pymupdf.Font]:
    global _unicode_font
    if all(ord(c) < 256 for c in text):
        return {"fontname": "helv"}, pymupdf.Font("helv")
    from .edit import pick_font
    spec = pick_font(text=text)
    if "fontfile" in spec:
        if _unicode_font is None:
            _unicode_font = pymupdf.Font(fontfile=spec["fontfile"])
        return spec, _unicode_font
    return spec, pymupdf.Font(spec["fontname"])


def page_has_text(page: pymupdf.Page, min_words: int = 3) -> bool:
    return len(page.get_text("words")) >= min_words


def ocr_page(page: pymupdf.Page, engine: OcrEngine, *, dpi: int = 300, lang: str = "eng") -> int:
    zoom = dpi / 72
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    items = engine.recognize(pix.tobytes("png"), lang)
    if not items:
        return 0
    shape = page.new_shape()
    vertical_page = page.rotation in (90, 270)
    for it in items:
        # pixel -> display points
        x0, y0, x1, y1 = (v / zoom for v in it.bbox)
        h, w = y1 - y0, x1 - x0
        if h <= 0 or w <= 0:
            continue
        text = it.text if engine.word_level else it.text
        fontspec, font = _font_for(text)
        fs = max(1.0, h * 0.82)
        tl = font.text_length(text, fontsize=fs)
        if tl <= 0:
            continue
        sx = w / tl
        baseline = display_point_to_page(page, (x0, y1 - h * 0.18))
        # stretch along the *displayed* x axis, which is unrotated y on 90/270 pages
        stretch = pymupdf.Matrix(1, sx) if vertical_page else pymupdf.Matrix(sx, 1)
        shape.insert_text(baseline, text + (" " if engine.word_level else ""), fontsize=fs, render_mode=3,
                          rotate=page.rotation, morph=(baseline, stretch), **fontspec)
    shape.commit(overlay=True)
    return len(items)


def ocr_document(doc: pymupdf.Document, pages: list[int], *, engine_name: str | None = None, lang: str = "eng",
                 dpi: int = 300, force: bool = False, progress=None) -> dict:
    engine = get_engine(engine_name)
    if engine.name == "rapidocr":
        dpi = min(dpi, 250)
    done, skipped, items = [], [], 0
    for i, pno in enumerate(pages):
        page = doc[pno]
        if not force and page_has_text(page):
            skipped.append(pno)
            continue
        items += ocr_page(page, engine, dpi=dpi, lang=lang)
        done.append(pno)
        if progress:
            progress(i + 1, len(pages))
    return {"engine": engine.name, "pages_ocrd": [p + 1 for p in done],
            "pages_skipped_have_text": [p + 1 for p in skipped], "text_items": items}
