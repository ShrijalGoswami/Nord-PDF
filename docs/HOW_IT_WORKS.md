# How Acrobat-style PDF features actually work

This document explains the mechanisms behind the features people know from Adobe
Acrobat (editing, conversion, OCR, signing, watermarking, redaction, protection,
optimization) and maps each one to the module in this project that implements it.

**Method.** Acrobat itself was **not** decompiled. Its licence forbids that, and it
isn't needed: every feature below writes a structure defined by the public PDF
standard (ISO 32000-1 / PDF 1.7 and ISO 32000-2 / PDF 2.0) and related open
standards (CMS/PKCS #7, PAdES, X.509, PKCS #12). Anyone can open an
Acrobat-produced file, for example a watermarked or signed one, and read these
structures with a tool such as `pikepdf` or `qpdf --qdf`. What Acrobat keeps
private are its algorithms: its OCR engine, its PDF→Word layout heuristics and
its font-matching rules. For those, this project uses open-source equivalents.

---

## 0. The PDF basics everything else depends on

A PDF is a set of numbered **objects** (dictionaries, arrays, strings, streams)
plus a **cross-reference table (xref)** that records where each object starts in
the file.

```
%PDF-1.7
1 0 obj << /Type /Catalog /Pages 2 0 R /AcroForm 9 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj
3 0 obj << /Type /Page /MediaBox [0 0 612 792]
           /Resources << /Font << /F1 5 0 R >> /XObject << /Im1 6 0 R >> >>
           /Contents 4 0 R /Annots [7 0 R] >> endobj
4 0 obj << /Length 44 >> stream
BT /F1 24 Tf 72 700 Td (Hello) Tj ET          <- the "content stream"
endstream endobj
xref ... trailer << /Root 1 0 R >> startxref ... %%EOF
```

Key ideas:

| Concept | What it is | Why it matters |
|---|---|---|
| **Page tree** | `/Pages` → `/Kids` → `/Page` objects | Rotating, deleting, reordering and merging pages only edits this tree. |
| **Content stream** | A small postfix drawing program: `BT … Tf … Td (text) Tj ET`, `re f`, `cm`, `/Im1 Do` | Everything printed on a page is an operator in this program. There are no paragraphs or words, only glyphs placed at coordinates. |
| **Resources** | Fonts, images (XObjects), graphics states (ExtGState) referenced by name from the content stream | Opacity (`/ca`), fonts and images live here. |
| **Form XObject** | A reusable mini content stream with its own resources | Used for watermarks, stamps and signature appearances. |
| **Annotations** | Objects in `/Annots` that sit *above* the page content (highlights, notes, links, form fields, signature fields) | A comment is not part of the page; it can be hidden, removed or "flattened" into content. |
| **Marked content** | `/Tag <<props>> BDC … EMC` brackets around operators | Lets software label part of a page ("this is a watermark", "this is optional content layer X"). |
| **Incremental update** | New/changed objects appended after `%%EOF` plus a new xref section | The original bytes stay untouched. Digital signatures depend on this. |

Coordinates: PDF user space has its origin at the **bottom-left** and is measured
in points (1/72 inch). `/Rotate` only changes how the page is *displayed*. The
underlying coordinates stay unrotated, so every tool has to convert between
"what the user sees" and "what is written in the file". In this project,
`pdfeditor/core/geometry.py` does that conversion.

---

## 1. Rendering (the viewer)

A renderer runs the content stream as a program: it keeps a graphics state (CTM,
colour, font, clip), rasterizes each glyph, path and image, then draws annotation
appearance streams on top. Acrobat uses Adobe's own engine. This project uses
**MuPDF** (through PyMuPDF) to produce the page PNGs the editor shows.

*Implementation:* `core/render.py` (`render_page`, thumbnails, text-block extraction).

## 2. Editing existing text ("Edit PDF")

There is no "paragraph" in a PDF, only positioned glyph runs like
`(Hel) Tj 0.3 0 Td (lo) Tj`. To edit text, Acrobat:

1. **Reconstructs structure.** It groups glyphs into lines and lines into
   paragraph boxes using geometry (baseline, gaps, font changes).
2. **Checks the font.** Embedded fonts are usually *subsets* (their names look
   like `ABCDEF+Calibri`) that contain only the glyphs the document uses. If you
   type a character that isn't in the subset, Acrobat must **substitute** a
   system font that is installed and licensed for embedding. That's why edited
   text sometimes changes font.
3. **Rewrites the content stream.** It removes the old text operators for that
   box and writes new ones, reflowing words inside the paragraph box.

*This project:* `core/edit.py → edit_text_block()`

* extracts blocks, lines and spans with font name, size, colour and flags
  (bold/italic/serif/mono)
* removes **only the text** under the block using a redaction pass that leaves
  images and vector graphics in place (MuPDF's `apply_redactions(images=NONE,
  graphics=NONE)`). This deletes exactly the text operators, the same
  content-stream surgery Acrobat performs
* writes the new text into the same box with the closest standard font
  (Helvetica, Times or Courier, matching bold and italic), wrapping it, and
  shrinking the size if needed so it fits

Adding new text, images and shapes simply **appends** operators (`BT…ET`, `/ImN Do`,
`re f`) to the page's content stream and registers resources.

### Editing existing images (move, resize, replace, delete)

An image is painted by one instruction, `/Im3 Do` (or an inline `BI…ID…EI`). That
instruction fills the **unit square** transformed by the current transformation
matrix (CTM), which `cm` operators build up and `q`/`Q` save and restore. Acrobat's
Edit tool, and `core/imageedit.py`, therefore:

1. **walk the content stream** tracking the CTM to find each image *placement* and
   its box on the page
2. **move or resize:** wrap just that instruction as `q M cm /Im3 Do Q`, where
   `M = CTM · A · CTM⁻¹` and `A` maps the old box to the new box in page space.
   Conjugating by the CTM is what makes the change happen in page coordinates.
3. **replace:** paint a new Image XObject in the old image's own frame, so
   rotation and flips are kept and the aspect ratio is preserved by fitting
   inside the frame
4. **delete:** drop the instruction

The image *object* is never modified, so the same logo used on other pages (one
stored object, many `Do`s) stays where it is.

## 3. Comments and markup (annotations)

Highlight, underline, strike-out, sticky note, rectangle, free-hand ink and
free-text are **annotation dictionaries** (`/Subtype /Highlight` with
`/QuadPoints`, `/Ink` with `/InkList`, and so on). Each has an **appearance stream**
(a Form XObject) that viewers draw. Because they aren't page content, they can be
listed, edited, deleted, or **flattened**: their appearance is merged into the
page content so they become permanent.

*Implementation:* `core/edit.py → add_annotation(), delete_annotation(), flatten()`.

## 4. Organize pages, merge, split, crop

All of these are **page-tree** operations; no page content is touched:

* rotate: set `/Rotate` to a multiple of 90
* delete or reorder: rewrite `/Kids`
* merge or insert: deep-copy page objects and everything they reference (fonts,
  images) from another file, then renumber the objects
* split or extract: copy a subset of pages into a new file
* crop: set `/CropBox`. The hidden area **still exists** in the file. Cropping
  does not redact.

*Implementation:* `core/pages.py`.

## 5. Redaction (true removal) vs. a black box

Drawing a black rectangle over text is **not** redaction. The text is still in
the content stream and can be copied out. Real redaction (Acrobat's
*Redact → Apply*):

1. Removes every glyph, and every image pixel or vector path, that intersects
   the marked area from the content streams.
2. Paints an overlay (usually black) where the content was.
3. **Saves the whole file again** (not an incremental update) and garbage-collects
   the unused objects. Otherwise the old content would still sit in an earlier
   revision of the file.
4. Optionally runs *Sanitize*: removes metadata, hidden text, JavaScript,
   embedded files and earlier revisions.

*Implementation:* `core/edit.py → redact_areas(), redact_search()` (always a full
rewrite) and `core/security.py → sanitize()`.

## 6. Watermarks

Acrobat's *Edit PDF → Watermark* produces this structure (you can see it in any
Acrobat-watermarked file):

```
Page content:
  /Artifact << /Subtype /Watermark /Type /Pagination >> BDC
     q  a b c d e f cm   /Fm0 Do  Q              <- draw the watermark form
  EMC

/Fm0  = Form XObject  (the watermark itself: text or image)
          /Resources << /ExtGState << /GS0 << /ca 0.3 /CA 0.3 >> >>   <- opacity
                        /Font << /F0 ... >> >>
          /PieceInfo  << private data so the tool can find, update or remove it later >>
```

* **Opacity** comes from an ExtGState (`/ca` for fill, `/CA` for stroke).
* **Rotation and position** come from a `cm` matrix, computed in *displayed*
  orientation, so the watermark is still diagonal on a page with `/Rotate 90`.
* **Behind vs. in front** depends on whether the operators are *prepended* or
  *appended* to the page content. When appending, the original content is first
  wrapped in `q … Q`, so any graphics state it leaves behind can't move the
  watermark.
* **Marked as an Artifact.** `/Subtype /Watermark` is defined by the PDF
  standard. It tells screen readers to skip it, and it tells editors where the
  watermark is.
* **Removal.** Parse every content stream, delete what lies between
  `/Artifact <</Subtype /Watermark>> BDC` and its matching `EMC`, and drop
  forms tagged as watermarks. That's why "Remove watermark" works without
  touching the rest of the page.

*Implementation:* `core/watermark.py`. It uses `pikepdf` to build the Form
XObject, ExtGState and marked content directly, and to remove watermarks,
including standard Artifact watermarks made by other tools.

### Headers, footers, page numbers and Bates numbering
These use the same technique as watermarks, with different labels:
`/Artifact << /Type /Pagination /Subtype /Header >>` or `/Footer`. Tokens such as
`{page}`, `{pages}`, `{date}` and `{bates}` are resolved **per page when the
header or footer is applied**, so every page gets its own text. **Bates numbering**
gives each page a unique, zero-padded, sequential identifier (prefix + number +
suffix, for example `ACME000017`), the convention for legal documents. Text is
positioned in the *displayed* orientation, so rotated pages still get the footer
at the visual bottom. *Implementation:* `core/headerfooter.py`.

## 6b. Printing

A PDF viewer prints by sending each page to the printer driver. Vector text and
graphics stay vector, which is why printed PDFs are sharp. PDFeditor builds a PDF
of the chosen pages, with or without comments (`GET /api/documents/{id}/print`),
and hands it to the Chromium/WebView2 PDF engine, which opens the standard
Windows print dialog. If no PDF engine is available, it falls back to printing
high-resolution page images at each page's true paper size (CSS `@page size`).
*Implementation:* `static/js/print.js`.

## 7. OCR ("Scan & OCR", searchable image)

A scanned page is one big image. It has no text. Acrobat's OCR:

1. Renders the page image at high resolution, after optional de-skew and
   de-noise.
2. Runs a recognition engine that returns words or lines with bounding boxes.
3. Writes an **invisible text layer** on top of the image. Each word is written
   with text render mode **3** (`3 Tr` = neither fill nor stroke), positioned
   and horizontally scaled so it lines up exactly with the word in the image.

The page looks the same, but the text can now be selected, searched and copied.
This is called a "sandwich" or "searchable image" PDF. Acrobat's *ClearScan*
goes further and replaces the image with synthesized vector fonts.

*Implementation:* `core/ocr.py`. Engines are pluggable:

* **RapidOCR** (PaddleOCR models in ONNX format). Installed with pip, so it
  works offline with no system binaries. Line-level boxes.
* **Tesseract** (used automatically if installed). Word-level boxes and 100+
  languages.

The text layer is written with `3 Tr`, scaled to each box using
`Tz`/matrix scaling. Pages that already contain text are skipped, as Acrobat
does.

## 8. Conversion

**PDF → Word, Excel, etc.** This step is reconstruction, not decoding, because
the PDF has no paragraphs, tables or styles. Converters:

1. extract glyphs with positions and fonts, plus images and vector lines
2. group them into lines, paragraphs and columns using geometry
3. detect tables from ruling lines and aligned text
4. write DOCX (WordprocessingML) or XLSX

Acrobat's heuristics are proprietary. This project uses **pdf2docx** for Word,
and MuPDF's `find_tables()` with openpyxl for Excel.

**PDF → images, text, HTML:** render pages, or dump the extracted text.

**Office → PDF:** Acrobat's PDFMaker add-in asks Word, Excel or PowerPoint to lay
the document out and export it. Only Office knows how to lay out its own
documents. This project does the same: it drives the installed Microsoft Office
through COM automation (`ExportAsFixedFormat`), or LibreOffice headless if that
is installed.

**Images → PDF:** each image becomes an **Image XObject** (`/Subtype /Image`)
drawn by a one-line content stream (`q w 0 0 h x y cm /Im0 Do Q`) on its own
page. The details that make the result look right:

* **Compression is kept.** JPEG photos are embedded as-is with `/DCTDecode`, so
  there is no second lossy pass. Lossless sources (PNG, screenshots) are
  embedded with `/FlateDecode`, and an alpha channel becomes an `/SMask`.
* **EXIF orientation.** Phone cameras store pixels sideways and record the
  rotation in an EXIF tag. The image is turned upright before embedding.
* **Page size.** "Fit to image" uses the image's DPI (pixels × 72 / DPI points),
  capped at A3 so a 72-dpi phone photo doesn't become a poster. Paper sizes fit
  the image inside the margins with its aspect ratio kept, and "Auto"
  orientation gives landscape photos landscape pages.
* **Multi-page TIFF** scans become one page per frame.

**HTML or text → PDF:** laid out with MuPDF's Story engine.

**Extract images** (Acrobat's *Export PDF → Image → Export all images*) works in
the opposite direction. It doesn't render pages. It reads the Image XObjects
themselves:

* An image object is stored **once** and drawn with `/ImN Do` wherever it's
  used, so a logo on 50 pages is one image. Extraction goes by object number,
  not by page.
* The **filter** shows what the bytes are. `/DCTDecode` *is* a JPEG file, so it
  is saved byte for byte with no quality loss. `/JPXDecode` is JPEG 2000. Flate,
  CCITT fax and JBIG2 data are raw pixels or scan codecs, so they are decoded and
  saved as PNG.
* **Transparency** lives in a separate greyscale `/SMask` image, which is merged
  back in as the PNG alpha channel. **CMYK** images, common in print PDFs, are
  converted to RGB so normal viewers show them correctly.
* Tiny **inline images** (`BI … ID … EI` inside a content stream) have no
  object number. They are found during content-stream interpretation.

*Implementation:* `core/images.py`.

*Implementation:* `core/convert.py`.

## 9. Signing: two very different things

### 9a. "Fill & Sign" (a visual signature)
You draw, type or upload a signature and it's **stamped as an image**. Nothing
cryptographic happens. Anyone could copy it. *Implementation:* `core/sign.py →
stamp_signature_image()`.

### 9b. Digital (certificate) signature
This is what makes a signed PDF tamper-evident:

1. A **signature field** (an annotation with `/FT /Sig`) and a **signature
   dictionary** are added:
   ```
   << /Type /Sig /Filter /Adobe.PPKLite /SubFilter /ETSI.CAdES.detached
      /ByteRange [0 840 960 240]  /Contents <0000…0000>  /M (D:2026…) /Reason (…) >>
   ```
2. The file is written with a placeholder `/Contents` hole. `/ByteRange` lists
   the two byte ranges *around* the hole, meaning the whole file except the
   signature itself.
3. Those bytes are hashed (SHA-256), and the hash is signed with the signer's
   **private key**. The result is packaged as a **CMS/PKCS #7** object that also
   carries the signer's X.509 certificate.
4. The CMS bytes are written, hex-encoded, into the hole.
5. Later edits must be appended as **incremental updates**, so the signed bytes
   never change. A validator re-hashes the ByteRange (*integrity*), checks the
   CMS signature against the certificate (*authenticity*), checks the
   certificate chain against trusted roots (*trust*), and diffs later revisions
   to see what changed after signing (*modification level*).

A **Digital ID** is a private key plus a certificate, usually stored in a
password-protected **PKCS #12** (`.pfx`/`.p12`) file. Acrobat's "Create a new
Digital ID" makes a *self-signed* one. Signatures made with it are
cryptographically valid, but the identity is "unknown" to other people until
they trust the certificate. CA-issued IDs (AATL) are trusted automatically.

*Implementation:* `core/sign.py`. It creates self-signed PKCS #12 Digital IDs
with `cryptography` and imports existing `.pfx` files. It signs with **pyHanko**
(PAdES-compatible CMS signatures, visible appearance, optional RFC 3161
timestamp), and it **validates** signatures: integrity, signer, time, trust and
changes after signing. After a document is signed, this editor saves later edits
as **incremental updates**, just as Acrobat does, so the signature stays intact
and later changes are detectable.

## 10. Protect (passwords and permissions)

Standard security handler: a key is derived from the passwords, and every
string and stream in the file is encrypted (RC4 in old files, **AES-256** in
PDF 2.0).

* **User/open password:** required to decrypt the file at all.
* **Owner/permissions password:** the file opens without it, but the `/P` flags
  (print, copy, edit, annotate) say what the viewer *should* allow. Compliant
  viewers enforce the flags. They are a policy, not cryptographic protection.

*Implementation:* `core/security.py → protect()` (AES-256), and password
unlocking on open.

## 11. Optimize / Reduce file size

* downsample and recompress images above a DPI threshold (JPEG)
* subset fonts (keep only the glyphs that are used)
* remove unused objects (garbage collection), merge duplicate streams, compress
  streams with Flate
* pack small objects into **object streams**
* optionally **linearize** ("Fast Web View"): reorder the file so the first page
  can be displayed before the whole file has downloaded

*Implementation:* `core/security.py → optimize()` (MuPDF + pikepdf for linearization).

## 12. Forms (AcroForm)

Form fields are widget annotations listed under `/AcroForm /Fields`, each with a
`/V` value and an appearance stream. Filling a form means setting `/V` and
regenerating the appearance. *Flattening* burns the appearances into the page
content so the fields can no longer be edited.

*Implementation:* `core/forms.py`.

---

## Feature → mechanism → code map

| Feature | PDF mechanism | Module |
|---|---|---|
| View / thumbnails | Content-stream rendering | `core/render.py` |
| Edit text | Remove text operators + re-typeset with substitute font | `core/edit.py` |
| Add text / image / shapes | Append content operators + resources | `core/edit.py` |
| Comments | Annotation dictionaries + appearance streams | `core/edit.py` |
| Organize / merge / split / crop | Page tree, CropBox | `core/pages.py` |
| Redact / sanitize | Content removal + full rewrite + scrub | `core/edit.py`, `core/security.py` |
| Watermark add / remove | Form XObject + ExtGState + `/Artifact /Watermark` marked content | `core/watermark.py` |
| Edit existing images | Find the placement via the CTM, then wrap, swap or drop its `Do` | `core/imageedit.py` |
| Header / footer / Bates | `/Artifact /Header` and `/Footer` marked content, per-page tokens | `core/headerfooter.py` |
| Print | PDF of the chosen pages → PDF engine → system print dialog | `static/js/print.js` |
| OCR | Raster → recognition → invisible text (`3 Tr`) | `core/ocr.py` |
| PDF → Word / Excel / images / text | Layout reconstruction | `core/convert.py` |
| Office / HTML → PDF | Office export / Story layout | `core/convert.py` |
| Images → PDF | Image XObjects (DCT/Flate, SMask), EXIF orientation, page sizing | `core/convert.py` |
| Extract images | Read Image XObjects by object number; keep DCT bytes, decode the rest, merge SMask | `core/images.py` |
| Fill & Sign | Image stamp | `core/sign.py` |
| Digital signature + validation | ByteRange + CMS/PKCS #7 + X.509 + incremental save | `core/sign.py` |
| Protect | AES-256 standard security handler | `core/security.py` |
| Optimize | Image resampling, font subsetting, object streams, linearization | `core/security.py` |
| Forms | AcroForm widgets | `core/forms.py` |
| Undo / redo | Every operation produces a new immutable file version | `workspace.py` |
