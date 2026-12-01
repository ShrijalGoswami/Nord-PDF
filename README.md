<p align="center">
  <img src="packaging/nordpdf.png" width="112" alt="Nord PDF logo">
</p>

<h1 align="center">Nord PDF</h1>

<p align="center">
  <b>A free, offline PDF editor for Windows.</b><br>
  Edit, convert, OCR, sign, watermark and protect PDFs on your own PC.<br>
  No account, no subscription, no uploads: your files never leave your computer.
</p>

<p align="center">
  <a href="https://github.com/ShrijalGoswami/Nord-PDF/releases/latest"><img alt="Download" src="https://img.shields.io/github/v/release/ShrijalGoswami/Nord-PDF?label=download&color=3457f5"></a>
  <img alt="Windows 10 | 11" src="https://img.shields.io/badge/Windows-10%20%7C%2011%20(64--bit)-1B2A55">
  <a href="LICENSE"><img alt="License: AGPL-3.0" src="https://img.shields.io/badge/license-AGPL--3.0-2bb5a0"></a>
</p>

<p align="center">
  <img src="docs/images/editor.png" width="900" alt="Nord PDF editor with an invoice open">
</p>

## Download

1. Open **[Releases](https://github.com/ShrijalGoswami/Nord-PDF/releases/latest)** and download
   `NordPDF-v…-Windows-x64.zip`.
2. Extract the ZIP (right-click → *Extract All*) and double-click **`NordPDF.exe`**.

No installer and no Python needed. It's a single file you can keep anywhere: Desktop, a USB stick,
another PC.

* **First launch** shows *Setting up Nord PDF* for about 10 seconds while the app unpacks
  itself once. After that it opens in about 2 seconds, and Nord PDF is in the Start menu: type
  *Nord PDF* in Windows search.
* **"Windows protected your PC"?** The app isn't code-signed yet, so SmartScreen may warn the
  first time. Click **More info → Run anyway**. The complete source code is in this repository.
* **Requirements:** Windows 10 or 11 (64-bit). The window uses Microsoft Edge WebView2, which is
  built into Windows. Converting Word, Excel or PowerPoint files to PDF needs Microsoft Office
  or LibreOffice.

## What's new

**1.4.2**
* Nord PDF now **starts on the home screen** instead of reopening the last PDF. Your recent
  documents are still under *Continue editing*.
* The window's cache of rendered pages is **cleared when you close Nord PDF**. What makes it start
  fast (the unpacked app, compiled scripts, graphics caches) and your settings are kept.
* **Excel to PDF keeps a table's columns together.** A sheet slightly wider than the page used to
  have its last columns moved to separate pages; it's now shrunk to the page width, and very wide
  sheets are turned to landscape. Sheets with their own print scaling are converted as set up.

**1.4.1**
* Nord PDF now shows up in the **Start menu and Windows search**. Start it once, then type *Nord PDF*
  in the taskbar search box.

**1.4.0**
* **Choose where your documents are stored.** *Storage → Change…* on the home screen moves the
  working copies (with their undo history) and your Digital IDs to any folder, for example
  `E:\NordPDF`, so they don't take space on C:. Everything is copied and checked before the switch.

**1.3.1**
* **Disk space stays bounded:** old working copies and undo history are removed automatically, and
  the home screen shows the space used, with a remove button per document and *Clear all*.
* Fixed: **Save / Download (Ctrl+S) failing with "405 Method Not Allowed"** when Nord PDF was opened
  from a PDF, the Draw tool, Crop → All pages, Organize → Page range, and multi-select form lists.

All versions and their downloads are on the [Releases](https://github.com/ShrijalGoswami/Nord-PDF/releases) page.

## Features

| Feature | What you can do |
|---|---|
| **Edit** | Change existing text in place, keeping the box, size, colour and line spacing. Move, resize, replace or delete existing images. Add text, images and shapes |
| **Comment** | Highlight, underline, strike-out, sticky notes, text boxes, rectangles, ellipses, freehand drawing. Edit, delete or flatten them |
| **Organize pages** | Drag thumbnails to reorder; rotate, delete, duplicate, insert blank pages, insert pages from another PDF, extract, split, merge, crop |
| **Convert** | PDF → Word, Excel, PNG/JPG, text, HTML, Markdown · Word, Excel, PowerPoint, HTML, text → PDF |
| **Images ↔ PDF** | Turn photos, scans and screenshots into a PDF (reorder, rotate, page size, margins, auto-rotates phone photos), or extract the images inside a PDF at full quality |
| **OCR** | Makes scanned pages searchable and selectable, offline |
| **Fill & Sign** | Draw, type or upload your signature and place it; fill in form fields |
| **Digital signatures** | Create or import a Digital ID (certificate) and sign with tamper-evident PAdES signatures; check who signed and whether the file changed afterwards |
| **Watermark** | Text or image watermarks: opacity, rotation, position, tiled, in front of or behind the content. Can also remove watermarks |
| **Header & footer** | Page numbers ("Page 1 of 12"), dates, file name and **Bates numbering** in six positions |
| **Redact** | Permanently *remove* (not just cover) sensitive text and images; find and redact words; sanitize hidden data |
| **Protect** | AES-256 password and permission restrictions (printing, copying, editing) |
| **Reduce file size** | Compress images, subset fonts, Fast Web View |
| **Print** | All, current, selected or custom pages, with or without comments, via the normal Windows print dialog |
| **Everyday** | Search, undo/redo with version history, document properties, bookmarks, password-protected files |
| **Storage** | Keep your documents and Digital IDs on any drive (for example `E:\NordPDF`); see the space they use; remove documents or *Clear all*. Disk use is capped automatically |
| **Windows integration** | Find it in the Start menu and Windows search; double-click a PDF or use *Open with → Nord PDF*; drag files onto the app; one window for all your files |

<p align="center">
  <img src="docs/images/home.png" width="640" alt="Nord PDF home screen: Continue editing with the space used, and the Storage location on drive E">
</p>

**Keyboard shortcuts:** `V` select · `E` edit · `T` add text · `H` highlight · `N` note ·
`D` draw · `R` redact · `S` sign · `Ctrl+Z` / `Ctrl+Y` undo/redo · `Ctrl+F` find ·
`Ctrl+P` print · `Ctrl+O` open · `Ctrl+S` save a copy · `Ctrl` `+` `−` `0` zoom · `Esc` back to Select

## Using Nord PDF

* **Open PDFs from File Explorer:** right-click a PDF → *Open with → Nord PDF*, or drag files onto
  `NordPDF.exe`. To make it your default PDF app, click *Make default PDF app…* on the home screen.
* **Your data:** working copies of your documents, their edit history, Digital IDs and the log
  are kept in `%LOCALAPPDATA%\NordPDF`. To keep documents and Digital IDs on another drive, use
  **Storage → Change…** on the home screen (for example `E:\NordPDF`); everything is moved there
  and the old copy is removed. Nothing is sent anywhere. The app works without internet; the only
  network feature is an optional signature timestamp server that you configure yourself.
* **Saving:** every change creates a new version you can undo. Use **Download** (`Ctrl+S`) to
  save the edited PDF wherever you like.
* **Disk space stays bounded:** Nord PDF edits a working copy, never your original file. It keeps
  the 10 most recent documents for *Continue editing* and removes those not opened for 30 days.
  Undo history is capped (60 steps and 300 MB per document, 1 GB in total; the oldest steps go
  first). The home screen shows the space used, with a remove button per document and
  *Clear all*. The window's cache of rendered pages is cleared when you close Nord PDF, and the
  log is trimmed automatically.
* **Moved NordPDF.exe?** Start it once from its new place; the Start menu shortcut and *Open with*
  follow it.
* **Uninstall:** run `NordPDF.exe --unregister` once (removes it from the Start menu and
  *Open with*), then delete `NordPDF.exe`, the folder `%LOCALAPPDATA%\NordPDF` and, if you chose
  one under *Storage*, your storage folder.

## How it works

Every feature maps to a part of the PDF standard: content streams, annotations, incremental
updates, `/ByteRange` signatures, invisible OCR text, `/Artifact` watermarks and more.
**[docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)** explains each mechanism and where it lives in
the code.

## For developers

### Run from source

Requires Python 3.11 on Windows.

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python desktop.py        # the native window, like NordPDF.exe
.\.venv\Scripts\python run.py            # or: the UI in your browser at http://127.0.0.1:8765
```

`python samples/make_samples.py` creates a demo invoice with images and a scanned page to try OCR on.

### Build NordPDF.exe

```powershell
packaging\build_exe.bat
```

This writes `dist\NordPDF.exe`, a single self-extracting file. PyInstaller bundles the app into a
folder, which is zipped and appended to a ~30 KB C# launcher (`packaging/launcher.cs`, compiled
with the C# compiler built into Windows). The launcher verifies and unpacks it once per version
to `%LOCALAPPDATA%\NordPDF\app` (removing older versions), and keeps the Start menu shortcut and
*Open with* entries pointing at the exe. PyInstaller's own one-file mode unpacks ~370 MB on
*every* launch instead.

### Tests

```powershell
.\.venv\Scripts\python -m pytest                                   # 65 tests, temporary data folder
.\.venv\Scripts\python packaging\smoke_test_exe.py http://127.0.0.1:17999   # against a running NordPDF.exe --no-window --port 17999
```

### Project structure

```
desktop.py              app entry: engine thread, native WebView2 window, Save-As bridge, single instance
run.py                  developer entry: server + browser
pdfeditor/
  app.py                FastAPI: documents, page images, operations, exports, Digital IDs, local-only guard
  workspace.py          each document = immutable versions (undo/redo); incremental saves once signed; disk limits
  storage.py            where documents and Digital IDs live; moving them to another folder
  core/
    render.py           page images, text blocks, search, annotations
    edit.py             edit/add text, images, shapes, comments, redaction
    imageedit.py        move/resize/replace/delete images already on a page
    pages.py            rotate, reorder, insert, crop, merge, split, extract
    watermark.py        watermarks (Form XObject + /Artifact /Watermark)
    headerfooter.py     headers, footers, page numbers, Bates numbering
    ocr.py              OCR engines + invisible text layer
    sign.py             Fill & Sign, Digital IDs, PAdES signing and validation
    convert.py          PDF <-> Word/Excel/images/text/HTML/Markdown, Office/images -> PDF
    images.py           extract embedded images
    security.py         AES-256 protection, optimization, sanitizing, metadata
    forms.py            form fields
    geometry.py         display <-> PDF coordinates (rotation, MediaBox)
static/                 the UI (plain HTML/CSS/JS modules, no build step)
packaging/              PyInstaller spec, launcher, icon, build script, release files
tests/                  pytest suite
docs/                   HOW_IT_WORKS.md and screenshots
```

The UI never parses PDFs itself. The engine renders pages, and every edit is an operation that
writes a new version of the file. The engine answers only `127.0.0.1` requests from its own pages:
Host and Origin checks block other websites and DNS-rebinding tricks.

### Optional extras

* **Tesseract OCR** for more languages and better accuracy:
  `winget install UB-Mannheim.TesseractOCR`. It's detected automatically (set `TESSERACT_CMD` if it's
  installed somewhere unusual). The built-in engine covers English and Chinese.
* **LibreOffice** is used for Office → PDF when Microsoft Office isn't installed.
* `NORDPDF_DATA=<folder>` changes where documents and Digital IDs are stored (a developer override;
  it wins over the *Storage* setting).

## Limitations

* Edited and added text uses the standard PDF fonts (Helvetica, Times, Courier) or a system
  Unicode font. PDFs usually embed only the letters they already use, so a different but similar
  font is substituted, as Acrobat also does.
* PDF → Word/Excel rebuilds the layout from positioned text, so complex layouts may need touch-ups.
* Self-signed Digital IDs produce valid signatures, but other people see the signer as untrusted
  until they trust your certificate (export it from the *Digital signature* panel). Use an ID from
  a certificate authority for public trust.
* Windows only for now (the engine is cross-platform Python; the desktop packaging is Windows-specific).

## License

Copyright (C) 2026 Shrijal Goswami

Nord PDF is free software: you can redistribute it and/or modify it under the terms of the
**GNU Affero General Public License v3.0** as published by the Free Software Foundation. See
[LICENSE](LICENSE).

It's built on PyMuPDF/MuPDF (AGPL-3.0) and other open-source libraries; see
[THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt). Under the AGPL, anyone who distributes a
modified version, or offers it to users over a network, must share that version's source code
under the same license.
