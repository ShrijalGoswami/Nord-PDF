"""Protect (encryption + permissions), Optimize (reduce size / fast web view), Sanitize, metadata."""
from __future__ import annotations

import secrets
from pathlib import Path

import pymupdf

PERMISSIONS = {
    "print": pymupdf.PDF_PERM_PRINT,
    "print_high_quality": pymupdf.PDF_PERM_PRINT_HQ,
    "copy": pymupdf.PDF_PERM_COPY,
    "edit": pymupdf.PDF_PERM_MODIFY,
    "annotate": pymupdf.PDF_PERM_ANNOTATE,
    "fill_forms": pymupdf.PDF_PERM_FORM,
    "assemble": pymupdf.PDF_PERM_ASSEMBLE,
    "accessibility": pymupdf.PDF_PERM_ACCESSIBILITY,
}


def protect(src: Path, *, user_password: str = "", owner_password: str = "",
            allow: dict[str, bool] | None = None) -> tuple[bytes, dict]:
    """AES-256 encryption (PDF 2.0 standard security handler, revision 6).

    user/open password  -> needed to decrypt and open the file at all
    owner password      -> needed to change security; /P permission flags are a *policy*
                           that compliant viewers enforce, not cryptographic protection.
    """
    if not user_password and not owner_password and not allow:
        raise ValueError("Set an open password and/or restrict permissions.")
    allow = allow or {}
    perms = 0
    for key, flag in PERMISSIONS.items():
        if allow.get(key, True):
            perms |= flag
    note = {}
    if not owner_password:
        owner_password = secrets.token_urlsafe(18)
        note["owner_password_generated"] = True
        note["owner_password"] = owner_password
    with pymupdf.open(src) as doc:
        data = doc.tobytes(garbage=3, deflate=True, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                           user_pw=user_password or None, owner_pw=owner_password, permissions=perms)
    return data, note


def unlock(data: bytes, password: str) -> bytes:
    doc = pymupdf.open(stream=data, filetype="pdf")
    if doc.needs_pass and not doc.authenticate(password or ""):
        raise PermissionError("Incorrect password.")
    out = doc.tobytes(garbage=1, encryption=pymupdf.PDF_ENCRYPT_NONE)
    doc.close()
    return out


PRESETS = {  # (image dpi threshold, target dpi, jpeg quality)
    "high": (220, 200, 85),
    "balanced": (170, 150, 72),
    "small": (110, 96, 55),
}


def optimize(src: Path, dst: Path, *, preset: str = "balanced", subset_fonts: bool = True,
             remove_metadata: bool = False, linearize: bool = False) -> dict:
    """Acrobat's Reduce File Size / PDF Optimizer: resample images, subset fonts,
    drop unused objects, compress streams into object streams, optional Fast Web View."""
    before = src.stat().st_size
    threshold, target, quality = PRESETS.get(preset, PRESETS["balanced"])
    with pymupdf.open(src) as doc:
        try:
            doc.rewrite_images(dpi_threshold=threshold, dpi_target=target, quality=quality)
        except Exception:
            pass  # not fatal: keep going with structural optimizations
        if subset_fonts:
            try:
                doc.subset_fonts()
            except Exception:
                pass
        if remove_metadata:
            doc.set_metadata({})
            doc.del_xml_metadata()
        tmp = dst.with_suffix(".tmp.pdf")
        doc.save(tmp, garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, clean=True,
                 use_objstms=1)
    if linearize:
        import pikepdf
        with pikepdf.open(tmp) as p:
            p.save(dst, linearize=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)
        tmp.unlink(missing_ok=True)
    else:
        tmp.replace(dst)
    after = dst.stat().st_size
    if after >= before:  # never make it worse: keep the original bytes
        dst.write_bytes(src.read_bytes())
        after = before
    return {"before": before, "after": after, "saved_percent": round(100 * (before - after) / before, 1) if before else 0}


def sanitize(doc: pymupdf.Document) -> None:
    """Acrobat's Sanitize Document: remove hidden information."""
    doc.scrub(attached_files=True, clean_pages=True, embedded_files=True, hidden_text=True, javascript=True,
              metadata=True, redactions=True, remove_links=False, reset_fields=False, reset_responses=True,
              thumbnails=True, xml_metadata=True)


def set_metadata(doc: pymupdf.Document, values: dict) -> None:
    allowed = ("title", "author", "subject", "keywords", "creator", "producer")
    meta = dict(doc.metadata or {})
    for k in allowed:
        if k in values:
            meta[k] = values[k] or ""
    doc.set_metadata({k: meta.get(k, "") for k in allowed + ("creationDate", "modDate") if k in meta})
