Nord PDF 1.4.2 for Windows 10/11 (64-bit)
=========================================

A free PDF editor that runs entirely on your own computer - no account,
no internet needed, your files never leave your PC.

HOW TO START
------------
1. Extract this ZIP (right-click > Extract All). Don't run it from inside the ZIP.
2. Double-click NordPDF.exe.
3. The FIRST launch shows "Setting up Nord PDF" for about 10 seconds while it
   unpacks itself. After that it opens in about 2 seconds.

"Windows protected your PC"?
   The app is not code-signed, so Windows SmartScreen may warn the first time.
   Click "More info" > "Run anyway". (Some antivirus tools are also cautious
   with new unsigned apps; the full source code is public, see below.)

Try it with "Sample invoice.pdf" in this folder.

WHAT IT CAN DO
--------------
- Edit text and images already in the PDF (move, resize, replace, delete)
- Add text, images, shapes, comments, highlights, drawings, sticky notes
- Organize pages: reorder, rotate, delete, insert, extract, split, merge, crop
- Convert: PDF to Word / Excel / images / text; Word, Excel, PowerPoint,
  images, HTML and text to PDF (Office conversions need Microsoft Office)
- Images to PDF and extract the images inside a PDF
- OCR: make scanned pages searchable
- Fill & Sign, and real digital signatures with certificates (Digital IDs)
- Watermarks, headers & footers, page numbers, Bates numbering
- Redact (permanently remove) sensitive content, password-protect, compress
- Print, search, undo/redo with version history

FIND IT IN START / WINDOWS SEARCH
--------------------------------
After the first start, Nord PDF is in the Start menu: type "Nord PDF" in the
taskbar search box. (If you move NordPDF.exe, start it once from its new place
and the shortcut follows.)

OPEN PDFs FROM FILE EXPLORER
----------------------------
Right-click any PDF > Open with > Nord PDF, or drag files onto NordPDF.exe.
To make it your default PDF app, use "Make default PDF app..." on its home screen.

WHERE YOUR DATA IS
------------------
%LOCALAPPDATA%\NordPDF  (working copies, edit history, Digital IDs, log)
Nord PDF edits a copy, never your original file. Old copies are removed
automatically (the 10 most recent are kept, none older than 30 days, 1 GB
at most), and "Continue editing" on the home screen has "Clear all".
To keep documents and Digital IDs on another drive (for example E:\NordPDF),
use "Storage > Change..." on the home screen.

UNINSTALL
---------
1. Run once from a command prompt:  NordPDF.exe --unregister
   (removes it from the Start menu and "Open with")
2. Delete NordPDF.exe and the folder %LOCALAPPDATA%\NordPDF
   (and your storage folder, if you chose one under Storage)

SOURCE CODE, HELP, LICENSE
--------------------------
https://github.com/ShrijalGoswami/Nord-PDF
License: GNU AGPL-3.0 (free to use, share and modify) - see LICENSE.txt.
See THIRD-PARTY-NOTICES.txt for the open-source components included.
