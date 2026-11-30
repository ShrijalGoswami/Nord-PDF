# PDFeditor

A local, Acrobat-style PDF studio that runs on your own machine. It edits text,
converts to and from Office formats, runs OCR on scans, signs with real
certificates, watermarks, redacts, protects and optimizes PDFs. It has a browser
UI and a Python engine.

> How the features work at the PDF-format level (content streams, ByteRange
> signatures, invisible OCR text, watermark artifacts and so on) is explained in
> **[docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)**.

## Run it: the desktop app (no scripts)

Double-click **`PDFeditor.exe`**. It's a single file with no installer and no
Python needed, and it opens in its own window. Copy it anywhere: Desktop, a USB
stick, or another Windows 10/11 PC.

The exe (~180 MB) is not stored in this repository because of GitHub's file-size
limit. To build it, install Python 3.11, then run **`packaging\build_exe.bat`**.
It creates the virtual environment, installs everything, and writes
`dist\PDFeditor.exe`.

* **First launch** of a new build shows a short *Setting up PDFeditor* progress
  window. The exe checks its own integrity and unpacks the app once to
  `%LOCALAPPDATA%\PDFeditor\app`. Later launches start right away. (PyInstaller's
  usual one-file mode would unpack ~370 MB on *every* start instead.)
* Your documents, history, Digital IDs and log are stored in
  `%LOCALAPPDATA%\PDFeditor`.
* On each start the exe adds itself, for your user account only, to *Open with*
  for PDF files and to *Settings → Default apps*. To make it the default PDF
  app, use the button on the home screen. Windows only lets the user change
  defaults.
* **Uninstall:** run `PDFeditor.exe --unregister` once, then delete the exe and
  `%LOCALAPPDATA%\PDFeditor`.
* The window uses Microsoft Edge WebView2, which is built into Windows 10/11.
  If it's missing, the app opens in your default browser instead.
* To rebuild after changing the code, run `packaging\build_exe.bat`.

## Run it from source (developers)

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python run.py            # opens http://127.0.0.1:8765 in the browser
.\.venv\Scripts\python desktop.py        # or: the same native window the .exe uses
```

Options: `--port 9000`, `--no-browser`, `--host 0.0.0.0` (LAN access; there is no
login, so only use this on a trusted network).
A demo file is generated with `python samples/make_samples.py`. It produces an
invoice page plus a scanned page that you can OCR.

## Features

| Area | What you can do |
|---|---|
| **Edit** | Edit existing text in place (same box, font size, colour and line spacing; closest standard font). Select existing images to move, resize, replace or delete them. Add text, images and shapes |
| **Header & footer** | Page numbers ("Page 1 of N"), dates, file name, title, and Bates numbering (ACME000017…) in six positions, with custom start number, pages, font and margins. Removable later |
| **Print** | Print all, current, selected or custom pages, with or without comments, through the normal Windows print dialog (vector quality) |
| **Open from Windows** | Double-click a PDF, use *Open with → PDFeditor*, or drag files onto the exe. A second file opens in the already-running window. *Make default PDF app…* opens Windows Settings |
| **Comment** | Highlight, underline, strike-out, sticky notes, text boxes, rectangles, ellipses, freehand drawing; edit, delete or flatten them |
| **Organize** | Thumbnails with drag-to-reorder, rotate, delete, duplicate, insert blank, insert pages from a PDF, insert images as pages, extract, split, merge, crop |
| **Images → PDF** | Photos, scans, screenshots: reorder, rotate, remove; page size (fit to image, A4, Letter, Legal, A3, A5), orientation, margins; EXIF auto-rotation, multi-page TIFF |
| **Extract images** | Save the pictures embedded in the PDF at full resolution. JPEGs are copied byte for byte. Transparency, CMYK, JPEG 2000 and inline images are handled. Filter by page and size, pick which images to save, or get them all as PNG or JPEG |
| **Convert** | PDF → Word, Excel, PNG/JPG, text, HTML, Markdown. Word, Excel or PowerPoint → PDF (through installed MS Office or LibreOffice). HTML or text → PDF |
| **OCR** | Makes scanned pages searchable and selectable with an invisible text layer. RapidOCR is built in; Tesseract is used if installed |
| **Fill & Sign** | Draw, type or upload a signature and place it; fill form fields |
| **Digital signatures** | Create a self-signed Digital ID (RSA-2048, X.509, PKCS #12) or import a `.pfx`. PAdES signing with a visible appearance, optional timestamp and certify mode. Validates integrity, trust, coverage and changes after signing |
| **Watermark** | Text or image, opacity, rotation, centre, top, bottom or tiled, in front or behind; remove watermarks (also standard ones made by other tools) |
| **Redact** | Mark areas or find and redact terms. Content is *removed*, not covered. Sanitize removes hidden data |
| **Protect** | AES-256 open password plus permission restrictions |
| **Optimize** | Image downsampling, font subsetting, object streams, Fast Web View |
| **Other** | Search, unlimited undo/redo and version history, properties/metadata, bookmarks, password-protected input files |

Keyboard: `V` select · `E` edit text · `T` add text · `H` highlight · `N` note ·
`D` draw · `R` redact · `S` sign · `Ctrl+Z / Ctrl+Y` undo/redo · `Ctrl+F` find ·
`Ctrl+S` download · `Ctrl +/-/0` zoom · `Esc` back to Select.

## Architecture

```
desktop.py                PDFeditor.exe entry: engine thread + native WebView2 window + Save-As bridge
run.py                    developer entry: starts the server, opens the browser
packaging/                PyInstaller spec, icon, version info, build_exe.bat,
                          launcher.cs + pack_single_exe.py (single-file self-extracting exe)
pdfeditor/
  app.py                  FastAPI: documents, page images, operations, exports, Digital IDs
  workspace.py            each document = immutable versions v0.pdf, v1.pdf ... (undo/redo);
                          incremental saves once a document is signed
  core/
    geometry.py           display-space <-> PDF-space coordinates (/Rotate, MediaBox)
    render.py             page PNGs, text blocks, search, annotations
    edit.py               edit/add text, images, shapes, comments, redaction
    pages.py              rotate, reorder, insert, crop, merge, split, extract
    watermark.py          Form XObject + ExtGState + /Artifact /Watermark marked content (pikepdf)
    ocr.py                OCR engines + invisible text layer (render mode 3)
    sign.py               Fill & Sign, Digital IDs, PAdES signing and validation (pyHanko)
    convert.py            PDF <-> Word/Excel/images/text/HTML/Markdown, Office/images -> PDF
    images.py             extract embedded images (dedupe, SMask alpha, CMYK, JPX, inline)
    imageedit.py          move/resize/replace/delete image placements (content-stream CTM surgery)
    headerfooter.py       headers, footers, page numbers, Bates (/Artifact /Header /Footer)
    security.py           AES-256 protect, optimize, sanitize, metadata
    forms.py              AcroForm fields
static/                   the web UI (plain ES modules, no build step)
tests/                    engine, API and images-to-PDF tests
docs/HOW_IT_WORKS.md      how Acrobat-style features work, mapped to this code
```

The browser never parses PDFs. The server renders pages to PNG, and every edit
is an operation (`POST /api/documents/{id}/ops/{name}`) that writes a new file
version. That keeps the UI simple and gives undo, redo and history for free.

## Tests

```powershell
.\.venv\Scripts\python -m pytest
```

48 tests cover text editing (including rotated pages), annotations, redaction,
page operations, watermark add and remove, OCR, digital signatures surviving
incremental edits, every export format, a Word round trip, encryption,
optimization, forms, images to PDF (EXIF, sizes, TIFF), image extraction
(dedupe, alpha, CMYK, JPEG 2000, inline), the HTTP API, and the desktop Save-As
bridge. Tests use a temporary data folder.

## Optional extras

* **Tesseract OCR** (better accuracy, 100+ languages):
  `winget install UB-Mannheim.TesseractOCR`. It's detected automatically.
  Set `TESSERACT_CMD` if it's in an unusual location.
* **LibreOffice**: used for Office→PDF when Microsoft Office isn't installed.
* `PDFEDITOR_DATA=<folder>` changes where documents and Digital IDs are stored
  (default `./data`).

## Limitations

* Edited and added text uses the standard PDF fonts (Helvetica, Times, Courier)
  or a system Unicode font. Embedded subset fonts usually lack the new glyphs.
  Acrobat substitutes fonts in the same situation.
* PDF → Word/Excel is layout reconstruction, so complex layouts may need
  touch-ups.
* Self-signed Digital IDs are cryptographically valid, but other people see the
  identity as untrusted until they trust your certificate (export the `.cer`
  from the Digital signature panel). Use a CA-issued ID for public trust.
* It's a single-user local app with no login. The engine only answers requests
  for `127.0.0.1`/`localhost` from its own pages. Host and Origin checks block
  other websites and DNS-rebinding tricks. Don't expose it to the internet.
* `data/` holds your documents and your Digital IDs' private keys. Keep it out of
  version control (it's in `.gitignore`).

## License

Copyright (C) 2026 Shrijal Goswami

PDFeditor is free software. You can redistribute it and/or modify it under
the terms of the **GNU Affero General Public License v3.0**, as published by the
Free Software Foundation. See [LICENSE](LICENSE).

It's built on PyMuPDF/MuPDF (AGPL-3.0) and other open-source libraries; see
[THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt). Under the AGPL, anyone who
distributes a modified version, or lets people use it over a network, must make
its source code available under the same license.
