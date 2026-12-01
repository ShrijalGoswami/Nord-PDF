"""HTTP API + static web UI.

Every editing request is an "operation" applied to the current version of a document
workspace, producing a new version (undo/redo = moving between versions).
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import time
import traceback
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import pymupdf
from fastapi import Body, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .core import convert, edit, forms, headerfooter, imageedit, ocr, pages, render, security, sign, watermark
from .core import images as pdfimages
from .core.geometry import parse_pages
from . import storage, workspace
from .workspace import ROOT, Workspace, WorkspaceError, is_signed_file, open_workspace

log = logging.getLogger("pdfeditor")
STATIC = ROOT / "static"
MAX_UPLOAD = 200 * 1024 * 1024

app = FastAPI(title="Nord PDF", version="1.0")

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}


@app.middleware("http")
async def local_only(request: Request, call_next):
    """The engine serves only this computer's own UI.

    * Host check  -> blocks DNS-rebinding (a website pointing its domain at 127.0.0.1)
    * Origin check -> blocks other websites from POSTing to the local API (CSRF)
    """
    if not os.environ.get("NORDPDF_ALLOW_REMOTE"):
        host = request.headers.get("host", "")
        hostname = host.rsplit(":", 1)[0] if not host.endswith("]") else host
        allowed = _LOCAL_HOSTS | ({"testserver"} if os.environ.get("NORDPDF_TESTING") else set())
        if hostname not in allowed:
            return JSONResponse({"error": "Forbidden host", "code": "forbidden"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin != f"http://{host}":
            return JSONResponse({"error": "Cross-site request blocked", "code": "forbidden"}, status_code=403)
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        # revalidate every time (cheap ETag check on localhost): after an update the window
        # must never keep running JavaScript/CSS cached from the previous version
        response.headers["Cache-Control"] = "no-cache"
    return response


# --------------------------------------------------------------------------- errors
@app.exception_handler(WorkspaceError)
async def _ws_err(_: Request, e: WorkspaceError):
    return JSONResponse({"error": str(e), "code": e.code}, status_code=e.status)


@app.exception_handler(ValueError)
async def _val_err(_: Request, e: ValueError):
    return JSONResponse({"error": str(e), "code": "invalid"}, status_code=400)


@app.exception_handler(PermissionError)
async def _perm_err(_: Request, e: PermissionError):
    return JSONResponse({"error": str(e), "code": "forbidden"}, status_code=403)


@app.exception_handler(Exception)
async def _any_err(_: Request, e: Exception):
    log.error("Unhandled error: %s\n%s", e, traceback.format_exc())
    return JSONResponse({"error": f"{type(e).__name__}: {e}", "code": "server_error"}, status_code=500)


# --------------------------------------------------------------------------- helpers
def doc_payload(ws: Workspace, result: Any = None) -> dict:
    info = render.document_info(ws.path)
    payload = {
        "id": ws.id,
        "filename": ws.filename,
        "version": ws.version_key,
        "can_undo": ws.current > 0,
        "can_redo": ws.current < len(ws.versions) - 1,
        "history": ws.history(),
        **info,
    }
    if result is not None:
        payload["result"] = result
    return payload


async def _read(upload: UploadFile) -> bytes:
    data = await upload.read()
    if len(data) > MAX_UPLOAD:
        raise ValueError("File too large (limit 200 MB).")
    return data


def _attachment(data: bytes, filename: str, mime: str) -> Response:
    return Response(content=data, media_type=mime, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        "Cache-Control": "no-store",
    })


def _stem(ws: Workspace) -> str:
    return sign.sanitize_filename(Path(ws.filename).stem)


def _guard_signed(ws: Workspace, body: dict) -> None:
    if not body.get("force") and is_signed_file(ws.path):
        raise WorkspaceError(
            "This document is digitally signed. This operation rewrites the whole file and will invalidate "
            "the existing signatures.", 409, "signed_document")


# --------------------------------------------------------------------------- lifecycle
LAST_PING = {"t": 0.0}  # the desktop launcher's browser fallback exits when the UI stops pinging


@app.get("/api/health")
def health():
    from . import __version__
    return {"app": "Nord PDF", "version": __version__}


@app.get("/api/ping")
def ping():
    LAST_PING["t"] = time.time()
    return {"ok": True}


# --------------------------------------------------------------------------- documents
@app.get("/api/capabilities")
def capabilities():
    return {
        "ocr_engines": ocr.available_engines(),
        "office": convert.office_capabilities(),
        "digital_ids": sign.list_digital_ids(),
        "pymupdf": pymupdf.VersionBind,
    }


def _open_file(name: str, data: bytes, password: str = "") -> Workspace:
    """Bytes of any supported file -> a new document workspace (PDFs are unlocked if needed)."""
    if Path(name).suffix.lower() != ".pdf":
        # Not a PDF: run it through "Create PDF"
        out = convert.any_to_pdf([(name, data)])
        return Workspace.create_from_doc(Path(name).stem + ".pdf", out, f"Created from {name}")
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:
        raise ValueError(f"{name} is not a readable PDF file ({e}).")
    if doc.needs_pass:
        if not password:
            raise WorkspaceError("This PDF is password protected.", 401, "password_required")
        if not doc.authenticate(password):
            raise WorkspaceError("Incorrect password.", 401, "password_incorrect")
        data = security.unlock(data, password)
    doc.close()
    return Workspace.create(name, data)


@app.post("/api/documents")
async def upload_document(file: UploadFile = File(...), password: str = Form("")):
    return doc_payload(_open_file(file.filename or "document.pdf", await _read(file), password))


# --------------------------------------------------------------------------- files opened from Windows
# NordPDF.exe "C:\...\file.pdf" (double-click, Open with, drag onto the icon). The desktop
# process registers the path here and hands the page an unguessable token; HTTP callers can
# only open paths that were registered this way - never an arbitrary path from a request.
LAUNCH_FILES: dict[str, str] = {}
INSTANCE = {"token": None, "on_open": None}  # set by desktop.py (single-instance forwarding)


def register_launch_file(path: str) -> str:
    token = secrets.token_urlsafe(16)
    LAUNCH_FILES[token] = str(Path(path).resolve())
    return token


@app.post("/api/documents/launch/{token}")
def open_launch_file(token: str, password: str = Form("")):
    path = LAUNCH_FILES.get(token)
    if not path:
        raise WorkspaceError("This file request has expired. Open the file again.", 404, "not_found")
    p = Path(path)
    if not p.is_file():
        LAUNCH_FILES.pop(token, None)
        raise ValueError(f"File not found: {path}")
    if p.stat().st_size > MAX_UPLOAD:
        raise ValueError("File too large (limit 200 MB).")
    try:
        ws = _open_file(p.name, p.read_bytes(), password)
    except WorkspaceError as e:
        if e.code.startswith("password"):
            return JSONResponse({"error": str(e), "code": e.code, "filename": p.name}, status_code=401)
        raise
    LAUNCH_FILES.pop(token, None)
    return doc_payload(ws)


@app.post("/api/instance/open")
def instance_open(request: Request, body: dict = Body(default={})):
    """A second NordPDF.exe (e.g. another PDF double-clicked) hands its files to this one."""
    secret = INSTANCE["token"]
    if not secret or not secrets.compare_digest(request.headers.get("x-instance-token", ""), secret):
        raise PermissionError("Not allowed.")
    tokens = [register_launch_file(p) for p in body.get("paths") or [] if Path(p).is_file()]
    if INSTANCE["on_open"]:
        INSTANCE["on_open"](tokens)
    return {"opened": len(tokens)}


@app.post("/api/documents/create")
async def create_document(files: list[UploadFile] = File(...), image_page_size: str = Form("a4"),
                          filename: str = Form("")):
    items = [(f.filename or "file", await _read(f)) for f in files]
    out = convert.any_to_pdf(items, image_page_size=image_page_size)
    name = filename or (Path(items[0][0]).stem + ".pdf" if len(items) == 1 else "Combined.pdf")
    return doc_payload(Workspace.create_from_doc(name, out, f"Created from {len(items)} file(s)"))


def _image_options(page_size: str, orientation: str, margin: float, rotations: str) -> dict:
    try:
        rots = [int(r) for r in json.loads(rotations)] if rotations else None
    except (ValueError, TypeError):
        raise ValueError("rotations must be a JSON list of degrees")
    return {"page_size": page_size, "orientation": orientation, "margin": float(margin), "rotations": rots}


@app.post("/api/documents/from-images")
async def create_from_images(files: list[UploadFile] = File(...), page_size: str = Form("image"),
                        orientation: str = Form("auto"), margin: float = Form(0), rotations: str = Form(""),
                        filename: str = Form("")):
    """Images -> PDF: one page per image (or per frame of a multi-page TIFF)."""
    items = [(f.filename or "image", await _read(f)) for f in files]
    if not items:
        raise ValueError("Choose at least one image.")
    out = convert.images_to_pdf(items, **_image_options(page_size, orientation, margin, rotations))
    name = sign.sanitize_filename(filename) if filename else (
        Path(items[0][0]).stem + ".pdf" if len(items) == 1 else "Images.pdf")
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return doc_payload(Workspace.create_from_doc(name, out, f"Created from {len(items)} image(s)"))


@app.post("/api/documents/{doc_id}/insert-images")
async def insert_images(doc_id: str, files: list[UploadFile] = File(...), at: str = Form(""),
                        page_size: str = Form("match"), orientation: str = Form("auto"),
                        margin: float = Form(18), rotations: str = Form("")):
    """Add images as new pages of the open document (multipart, so large photos need no base64)."""
    ws = open_workspace(doc_id)
    items = [(f.filename or "image", await _read(f)) for f in files]
    opts = _image_options(page_size, orientation, margin, rotations)

    def fn(doc: pymupdf.Document):
        pos = doc.page_count if at in ("", "end", None) else max(0, min(int(at), doc.page_count))
        if opts["page_size"] == "match":  # same size as the neighbouring page
            ref = doc[min(max(pos - 1, 0), doc.page_count - 1)].rect
            opts["page_size"] = "custom"
            opts["custom_size"] = (min(ref.width, ref.height), max(ref.width, ref.height))
        imgs = convert.images_to_pdf(items, **opts)
        doc.insert_pdf(imgs, start_at=pos)
        return {"inserted": imgs.page_count, "at": pos}

    result = ws.apply(f"Insert {len(items)} image(s) as pages", fn)
    return doc_payload(ws, result)


@app.post("/api/documents/merge")
async def merge_documents(files: list[UploadFile] = File(...)):
    items = [(f.filename or "file.pdf", await _read(f)) for f in files]
    merged = pages.merge(items)
    return doc_payload(Workspace.create_from_doc("Merged.pdf", merged, f"Merged {len(items)} PDFs"))


@app.get("/api/documents")
def list_documents():
    """'Continue editing' on the home screen: recent documents and the disk space they use."""
    return workspace.recent_documents()


@app.delete("/api/documents")
def remove_all_documents():
    """Remove every working copy (the user's original files are not affected)."""
    return {"removed": workspace.remove_all()}


@app.get("/api/settings/storage")
def get_storage():
    """Where documents (working copies + undo history) and Digital IDs are kept."""
    return storage.info()


@app.post("/api/settings/storage")
def set_storage(body: dict = Body(...)):
    """Move the data folder. {"path": "E:\\\\NordPDF"} or {"path": null} for the default;
    {"dry_run": true} only checks it and says where the data would go."""
    if body.get("dry_run"):
        return storage.plan(body.get("path"))
    return storage.move(body.get("path"))


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: str):
    ws = open_workspace(doc_id)
    ws.touch()
    return doc_payload(ws)


@app.delete("/api/documents/{doc_id}")
def close_document(doc_id: str):
    open_workspace(doc_id).close()
    return {"ok": True}


@app.get("/api/documents/{doc_id}/file")
def download_pdf(doc_id: str, download: int = 1):
    ws = open_workspace(doc_id)
    headers = {"Cache-Control": "no-store"}
    if download:
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(ws.filename)}"
    return FileResponse(ws.path, media_type="application/pdf", headers=headers)


@app.get("/api/documents/{doc_id}/pages/{pno}/image")
def page_image(doc_id: str, pno: int, scale: float = 1.5, v: str = "", fmt: str = "png"):
    ws = open_workspace(doc_id)
    fmt = "jpg" if fmt == "jpg" else "png"
    data = render.render_page(ws.path, pno, scale, fmt)
    return Response(data, media_type="image/jpeg" if fmt == "jpg" else "image/png",
                    headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/documents/{doc_id}/pages/{pno}/blocks")
def page_blocks(doc_id: str, pno: int):
    return {"blocks": render.text_blocks(open_workspace(doc_id).path, pno)}


@app.get("/api/documents/{doc_id}/pages/{pno}/images")
def page_image_placements(doc_id: str, pno: int):
    """Images painted on this page that can be moved/resized/replaced/deleted."""
    return {"images": imageedit.list_page_images(open_workspace(doc_id).path, pno)}


@app.get("/api/documents/{doc_id}/print")
def print_pdf(doc_id: str, pages: str = "", annots: int = 1, v: str = ""):
    """The PDF to hand to the system print dialog: selected pages, with or without comments."""
    ws = open_workspace(doc_id)
    with pymupdf.open(ws.path) as src:
        sel = parse_pages(pages or None, src.page_count)
        out = pymupdf.open()
        for pno in sel:
            out.insert_pdf(src, from_page=pno, to_page=pno)
        if not annots:  # "document only": drop comments/markup but keep form fields
            for page in out:
                for a in list(page.annots()):
                    if a.type[0] != pymupdf.PDF_ANNOT_WIDGET:
                        page.delete_annot(a)
        data = out.tobytes(garbage=1, deflate=True)
    return Response(data, media_type="application/pdf", headers={
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(ws.filename)}", "Cache-Control": "no-store"})


@app.get("/api/documents/{doc_id}/annotations")
def doc_annotations(doc_id: str):
    return {"annotations": render.all_annotations(open_workspace(doc_id).path)}


@app.get("/api/documents/{doc_id}/search")
def doc_search(doc_id: str, q: str):
    if not q.strip():
        return {"hits": []}
    return {"hits": render.search(open_workspace(doc_id).path, q)}


@app.get("/api/documents/{doc_id}/images")
def doc_images(doc_id: str, pages: str = "", min_size: int = 0):
    """Embedded images (deduplicated by object), with page, pixel size and encoding."""
    found = pdfimages.list_images(open_workspace(doc_id).path, pages or None, min_size)
    return {"images": found, "count": len(found), "total_bytes": sum(i["bytes"] for i in found)}


@app.get("/api/documents/{doc_id}/images/{image_id}")
def doc_image(doc_id: str, image_id: str, fmt: str = "original", thumb: int = 0, download: int = 0):
    ws = open_workspace(doc_id)
    if thumb:
        return Response(pdfimages.thumbnail(ws.path, image_id), media_type="image/png",
                        headers={"Cache-Control": "private, max-age=3600"})
    with pymupdf.open(ws.path) as d:
        data, ext = pdfimages.get_image(d, image_id, fmt)
    mime = "image/jpeg" if ext == "jpg" else "image/png"
    if download:
        return _attachment(data, f"{_stem(ws)}_{image_id}.{ext}", mime)
    return Response(data, media_type=mime)


@app.get("/api/documents/{doc_id}/fields")
def doc_fields(doc_id: str):
    return {"fields": forms.list_fields(open_workspace(doc_id).path)}


@app.get("/api/documents/{doc_id}/signatures")
def doc_signatures(doc_id: str):
    return {"signatures": sign.verify_signatures(open_workspace(doc_id).path)}


@app.post("/api/documents/{doc_id}/undo")
def undo(doc_id: str):
    ws = open_workspace(doc_id)
    ws.undo()
    return doc_payload(ws)


@app.post("/api/documents/{doc_id}/redo")
def redo(doc_id: str):
    ws = open_workspace(doc_id)
    ws.redo()
    return doc_payload(ws)


@app.post("/api/documents/{doc_id}/history/{index}")
def goto_version(doc_id: str, index: int):
    ws = open_workspace(doc_id)
    ws.goto(index)
    return doc_payload(ws)


@app.post("/api/documents/{doc_id}/rename")
def rename(doc_id: str, body: dict = Body(...)):
    ws = open_workspace(doc_id)
    name = sign.sanitize_filename(str(body.get("filename", "")))
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    ws.rename(name)
    return doc_payload(ws)


# --------------------------------------------------------------------------- operations
OpHandler = Callable[[Workspace, dict], Any]
OPS: dict[str, OpHandler] = {}


def op(name: str):
    def deco(fn: OpHandler):
        OPS[name] = fn
        return fn
    return deco


def _page(b: dict) -> int:
    return int(b.get("page", 0))


@op("edit_text")
def _op_edit_text(ws, b):
    return ws.apply("Edit text", lambda d: edit.edit_text_block(
        d, _page(b), b["bbox"], b.get("text", ""), size=float(b.get("size", 11)), color=b.get("color", "#000000"),
        family=b.get("family", "sans"), bold=bool(b.get("bold")), italic=bool(b.get("italic")),
        align=b.get("align", "left"), direction=b.get("dir", (1, 0)), line_pitch=b.get("line_pitch"),
        baseline=b.get("baseline")))


@op("add_text")
def _op_add_text(ws, b):
    if not str(b.get("text", "")).strip():
        raise ValueError("Text is empty.")
    return ws.apply("Add text", lambda d: edit.add_text(
        d, _page(b), b["rect"], b["text"], size=float(b.get("size", 12)), color=b.get("color", "#000000"),
        family=b.get("family", "sans"), bold=bool(b.get("bold")), italic=bool(b.get("italic")),
        align=b.get("align", "left")))


@op("add_image")
def _op_add_image(ws, b):
    return ws.apply("Add image", lambda d: edit.add_image(d, _page(b), b["rect"], b["image"]))


@op("add_shape")
def _op_add_shape(ws, b):
    return ws.apply("Add shape", lambda d: edit.add_shape(
        d, _page(b), b["rect"], shape=b.get("shape", "rect"), stroke=b.get("stroke", "#000000"),
        fill=b.get("fill"), width=float(b.get("width", 1.5))))


@op("annotate")
def _op_annotate(ws, b):
    labels = {"highlight": "Highlight", "underline": "Underline", "strikeout": "Strike-out", "note": "Sticky note",
              "textbox": "Text comment", "rect": "Rectangle comment", "ellipse": "Ellipse comment", "ink": "Drawing"}
    kind = b.get("kind", "")
    return ws.apply(labels.get(kind, "Comment"), lambda d: edit.add_annotation(
        d, _page(b), kind, rect=b.get("rect"), points=b.get("points"), text=b.get("text", ""),
        color=b.get("color", "#ffd400"), width=float(b.get("width", 2)), author=b.get("author", ""),
        opacity=float(b.get("opacity", 1))))


@op("delete_annotation")
def _op_del_annot(ws, b):
    return ws.apply("Delete comment", lambda d: edit.delete_annotation(d, _page(b), int(b["xref"])))


@op("update_annotation")
def _op_upd_annot(ws, b):
    return ws.apply("Edit comment", lambda d: edit.update_annotation_text(d, _page(b), int(b["xref"]), b.get("text", "")))


@op("flatten")
def _op_flatten(ws, b):
    return ws.apply("Flatten comments & fields", edit.flatten, mode="full", allow_signed=bool(b.get("force")))


@op("redact")
def _op_redact(ws, b):
    # Always a full rewrite: the removed content must not survive in an older revision.
    return ws.apply("Redact", lambda d: {"redacted": edit.redact_areas(
        d, b["areas"], fill=b.get("fill", "#000000"), overlay_text=b.get("overlay_text", ""))},
        mode="full", allow_signed=bool(b.get("force")))


@op("redact_search")
def _op_redact_search(ws, b):
    terms = [t for t in (b.get("terms") or []) if str(t).strip()]
    if not terms:
        raise ValueError("Enter at least one word or phrase to redact.")
    res = ws.apply("Search & redact", lambda d: {"redacted": edit.redact_search(
        d, terms, fill=b.get("fill", "#000000"), case_sensitive=bool(b.get("case_sensitive")))},
        mode="full", allow_signed=bool(b.get("force")))
    return res


@op("sanitize")
def _op_sanitize(ws, b):
    return ws.apply("Sanitize document", security.sanitize, mode="full", allow_signed=bool(b.get("force")))


@op("rotate")
def _op_rotate(ws, b):
    return ws.apply("Rotate pages", lambda d: pages.rotate(d, b.get("pages"), int(b.get("angle", 90))))


@op("delete_pages")
def _op_delete_pages(ws, b):
    return ws.apply("Delete pages", lambda d: pages.delete(d, b.get("pages")))


@op("reorder")
def _op_reorder(ws, b):
    return ws.apply("Reorder pages", lambda d: pages.reorder(d, [int(x) for x in b["order"]]))


@op("move_page")
def _op_move(ws, b):
    return ws.apply("Move page", lambda d: pages.move(d, int(b["page"]), int(b["to"])))


@op("insert_blank")
def _op_insert_blank(ws, b):
    return ws.apply("Insert blank page", lambda d: pages.insert_blank(d, int(b.get("at", 0))))


@op("duplicate_page")
def _op_duplicate(ws, b):
    return ws.apply("Duplicate page", lambda d: pages.duplicate(d, _page(b)))


@op("insert_pdf")
def _op_insert_pdf(ws, b):
    data = edit.decode_data_url(b["file"])
    return ws.apply("Insert pages", lambda d: {"inserted": pages.insert_pdf(d, data, b.get("at"))})


@op("crop")
def _op_crop(ws, b):
    return ws.apply("Crop pages", lambda d: pages.crop(d, b.get("pages") or [_page(b)], b["rect"]))


@op("watermark")
def _op_watermark(ws, b):
    _guard_signed(ws, b)
    image = edit.decode_data_url(b["image"]) if b.get("image") else None
    with pymupdf.open(ws.path) as d:
        sel = parse_pages(b.get("pages") or None, d.page_count)
    out = {}

    def produce(src, dst):
        out["pages"] = watermark.add_watermark(
            src, dst, text=b.get("text", ""), image=image, font_size=float(b.get("font_size", 64)),
            family=b.get("family", "sans"), bold=bool(b.get("bold", True)), color=b.get("color", "#888888"),
            opacity=float(b.get("opacity", 0.3)), rotation=float(b.get("rotation", 45)),
            position=b.get("position", "center"), behind=bool(b.get("behind")),
            image_scale=float(b.get("image_scale", 0.5)), pages=sel)

    ws.push_file(produce, "Add watermark")
    return out


@op("remove_watermark")
def _op_remove_watermark(ws, b):
    _guard_signed(ws, b)
    out = {}

    def produce(src, dst):
        out["removed"] = watermark.remove_watermarks(src, dst)
        if not out["removed"]:
            raise ValueError("No watermarks were found in this document.")

    ws.push_file(produce, "Remove watermark")
    return out


@op("image_transform")
def _op_image_transform(ws, b):
    _guard_signed(ws, b)
    ws.push_file(lambda s, d: imageedit.transform_image(s, d, _page(b), int(b["index"]), b["rect"], b.get("expect")),
                 "Move / resize image")
    return {}


@op("image_delete")
def _op_image_delete(ws, b):
    _guard_signed(ws, b)
    ws.push_file(lambda s, d: imageedit.delete_image(s, d, _page(b), int(b["index"]), b.get("expect")), "Delete image")
    return {}


@op("image_replace")
def _op_image_replace(ws, b):
    _guard_signed(ws, b)
    data = edit.decode_data_url(b["image"])
    ws.push_file(lambda s, d: imageedit.replace_image(s, d, _page(b), int(b["index"]), data, b.get("expect"),
                                                      keep_aspect=bool(b.get("keep_aspect", True))), "Replace image")
    return {}


@op("header_footer")
def _op_header_footer(ws, b):
    _guard_signed(ws, b)
    with pymupdf.open(ws.path) as d:
        sel = parse_pages(b.get("pages") or None, d.page_count)
        title = (d.metadata or {}).get("title") or ""
    start = b.get("start_number")
    out = {}

    def produce(src, dst):
        out.update(headerfooter.add_header_footer(
            src, dst, b.get("texts") or {}, pages=sel, family=b.get("family", "sans"), bold=bool(b.get("bold")),
            size=float(b.get("size", 10)), color=b.get("color", "#000000"),
            margin_top=float(b.get("margin_top", 36)), margin_bottom=float(b.get("margin_bottom", 30)),
            margin_side=float(b.get("margin_side", 54)),
            start_number=int(start) if start not in (None, "") else None,
            bates_prefix=b.get("bates_prefix", ""), bates_start=int(b["bates_start"]) if b.get("bates_start") not in (None, "") else 1,
            bates_digits=int(b.get("bates_digits", 6) or 6), bates_suffix=b.get("bates_suffix", ""),
            filename=ws.filename, title=title, date_format=b.get("date_format", "%d/%m/%Y")))

    ws.push_file(produce, "Add header & footer")
    return out


@op("remove_header_footer")
def _op_remove_header_footer(ws, b):
    _guard_signed(ws, b)
    out = {}

    def produce(src, dst):
        out["removed"] = headerfooter.remove_header_footer(src, dst)
        if not out["removed"]:
            raise ValueError("No headers or footers were found in this document.")

    ws.push_file(produce, "Remove header & footer")
    return out


@op("ocr")
def _op_ocr(ws, b):
    force = bool(b.get("force"))
    with pymupdf.open(ws.path) as d:
        sel = parse_pages(b.get("pages") or None, d.page_count)
        todo = [p for p in sel if force or not ocr.page_has_text(d[p])]
    if not todo:  # nothing to do - don't create an empty history step
        return {"engine": b.get("engine", "auto"), "pages_ocrd": [], "pages_skipped_have_text": [p + 1 for p in sel],
                "text_items": 0,
                "note": "All selected pages already contain text, so there is nothing to recognize. "
                        "Tick 'Also process pages that already contain text' to OCR them anyway."}
    res = ws.apply("Recognize text (OCR)", lambda d: ocr.ocr_document(
        d, todo, engine_name=b.get("engine", "auto"), lang=b.get("lang", "eng"),
        dpi=int(b.get("dpi", 300)), force=True))
    res["pages_skipped_have_text"] = [p + 1 for p in sel if p not in todo]
    return res


@op("sign_image")
def _op_sign_image(ws, b):
    return ws.apply("Fill & Sign", lambda d: sign.stamp_signature_image(d, _page(b), b["rect"], b["image"]))


@op("sign_digital")
def _op_sign_digital(ws, b):
    out = {}

    def produce(src, dst):
        out.update(sign.digitally_sign(
            src, dst, id_=b["id"], password=b.get("password", ""),
            page=_page(b) if b.get("rect") else None, rect=b.get("rect"),
            reason=b.get("reason", ""), location=b.get("location", ""), contact=b.get("contact", ""),
            certify=bool(b.get("certify")), tsa_url=b.get("tsa_url", ""),
            appearance_image=b.get("appearance_image")))

    ws.push_file(produce, "Digitally signed")
    return out


@op("fill_form")
def _op_fill_form(ws, b):
    return ws.apply("Fill form", lambda d: {"changed": forms.fill(d, b.get("values") or {})})


@op("metadata")
def _op_metadata(ws, b):
    return ws.apply("Edit properties", lambda d: security.set_metadata(d, b.get("metadata") or {}))


@op("optimize")
def _op_optimize(ws, b):
    _guard_signed(ws, b)
    out = {}

    def produce(src, dst):
        out.update(security.optimize(src, dst, preset=b.get("preset", "balanced"),
                                     subset_fonts=bool(b.get("subset_fonts", True)),
                                     remove_metadata=bool(b.get("remove_metadata")),
                                     linearize=bool(b.get("linearize"))))

    ws.push_file(produce, "Optimize / reduce size")
    return out


@app.post("/api/documents/{doc_id}/ops/{name}")
def run_op(doc_id: str, name: str, body: dict = Body(default={})):
    ws = open_workspace(doc_id)
    handler = OPS.get(name)
    if handler is None:
        raise WorkspaceError(f"Unknown operation: {name}", 404)
    result = handler(ws, body or {})
    return doc_payload(ws, result if result is not None else {})


# --------------------------------------------------------------------------- exports
@app.post("/api/documents/{doc_id}/export")
def export(doc_id: str, body: dict = Body(...)):
    ws = open_workspace(doc_id)
    fmt = str(body.get("format", "pdf")).lower()
    stem = _stem(ws)
    if fmt == "pdf":
        return _attachment(ws.path.read_bytes(), ws.filename, "application/pdf")
    if fmt == "protected":
        data, note = security.protect(ws.path, user_password=body.get("user_password", ""),
                                      owner_password=body.get("owner_password", ""), allow=body.get("allow"))
        resp = _attachment(data, f"{stem}_protected.pdf", "application/pdf")
        if note.get("owner_password_generated"):
            resp.headers["X-Owner-Password"] = note["owner_password"]
        return resp
    if fmt == "images":  # embedded images at original resolution
        data, ext, name = pdfimages.extract_zip(
            ws.path, body.get("ids") or None, pages=body.get("pages") or None,
            min_size=int(body.get("min_size", 0)), fmt=body.get("image_format", "original"), basename=stem)
        mime = {"zip": "application/zip", "jpg": "image/jpeg"}.get(ext, "image/png")
        return _attachment(data, name, mime)
    with pymupdf.open(ws.path) as d:
        if fmt == "extract":
            data = pages.extract(d, body.get("pages"))
            return _attachment(data, f"{stem}_pages.pdf", "application/pdf")
        if fmt == "split":
            data = pages.split(d, every=body.get("every"), ranges=body.get("ranges"), basename=stem)
            return _attachment(data, f"{stem}_split.zip", "application/zip")
    data, mime, ext = convert.export(ws.path, fmt, body.get("pages") or None, int(body.get("dpi", 150)), stem)
    return _attachment(data, f"{stem}.{ext}", mime)


# --------------------------------------------------------------------------- digital IDs
@app.get("/api/ids")
def list_ids():
    return {"ids": sign.list_digital_ids()}


@app.post("/api/ids")
def create_id(body: dict = Body(...)):
    meta = sign.create_digital_id(body.get("name", ""), body.get("password", ""), email=body.get("email", ""),
                                  organization=body.get("organization", ""), org_unit=body.get("org_unit", ""),
                                  country=body.get("country", ""), years=int(body.get("years", 5)))
    return {"id": meta, "ids": sign.list_digital_ids()}


@app.post("/api/ids/import")
async def import_id(file: UploadFile = File(...), password: str = Form("")):
    meta = sign.import_digital_id(await _read(file), password)
    return {"id": meta, "ids": sign.list_digital_ids()}


@app.delete("/api/ids/{id_}")
def delete_id(id_: str):
    sign.delete_digital_id(id_)
    return {"ids": sign.list_digital_ids()}


@app.get("/api/ids/{id_}/certificate")
def id_certificate(id_: str):
    return _attachment(sign.export_certificate(id_), f"certificate_{id_}.cer", "application/pkix-cert")


# --------------------------------------------------------------------------- UI
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
