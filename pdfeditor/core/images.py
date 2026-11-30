"""Extract the images embedded in a PDF, at their original resolution.

How images live in a PDF:
  * An *Image XObject* is a stream object (`/Subtype /Image`) holding the pixels,
    usually still in its original compression: /DCTDecode is literally a JPEG file,
    /JPXDecode a JPEG 2000 file, /FlateDecode raw zlib-compressed pixels,
    /CCITTFaxDecode and /JBIG2Decode black-and-white scan codecs.
  * Transparency is a *separate* greyscale image referenced as /SMask, which must
    be merged back in to get a proper PNG with an alpha channel.
  * Pages draw images with `/Im0 Do`; one image object can be drawn on many pages
    (a logo on every page is stored once) -> extract by object number, not by page.
  * Small images can also be *inline* (BI ... ID ... EI inside the content stream);
    they have no object number.

"Original" export keeps JPEGs byte-for-byte (no quality loss). Everything a normal
image viewer can't open (raw pixels, JPEG 2000, CMYK JPEG, fax/JBIG2, soft masks)
is decoded and re-encoded as PNG.
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pymupdf

from .geometry import page_to_display, parse_pages, rect_list
from .render import _cached

_FILTER_LABEL = {
    "DCTDecode": "JPEG", "JPXDecode": "JPEG 2000", "FlateDecode": "Flate (lossless)",
    "CCITTFaxDecode": "CCITT fax", "JBIG2Decode": "JBIG2", "LZWDecode": "LZW", "RunLengthDecode": "RLE", "": "raw",
}


def _native_ext(filter_name: str, colorspace: str, has_alpha: bool) -> str:
    """File type the image will have in an 'original' export."""
    if filter_name == "DCTDecode" and not has_alpha and "CMYK" not in colorspace and "DeviceN" not in colorspace:
        return "jpg"
    return "png"


def list_images(path: Path, pages=None, min_size: int = 0) -> list[dict]:
    out: list[dict] = []
    seen: dict[int, dict] = {}
    with pymupdf.open(path) as doc:
        sel = parse_pages(pages, doc.page_count) if pages else range(doc.page_count)
        for pno in sel:
            page = doc[pno]
            for xref, smask, w, h, bpc, cs, _alt, _name, flt, _ref in page.get_images(full=True):
                if xref in seen:  # same image object drawn again
                    if pno + 1 not in seen[xref]["pages"]:
                        seen[xref]["pages"].append(pno + 1)
                    continue
                if w < min_size or h < min_size:
                    continue
                rects = page.get_image_rects(xref)
                item = {
                    "id": f"x{xref}", "xref": xref, "page": pno, "pages": [pno + 1],
                    "width": w, "height": h, "bpc": bpc, "colorspace": cs or "", "filter": flt or "",
                    "encoding": _FILTER_LABEL.get(flt or "", flt), "has_alpha": smask > 0,
                    "ext": _native_ext(flt or "", cs or "", smask > 0),
                    "bytes": len(doc.xref_stream_raw(xref) or b""),
                    "rect": rect_list(page_to_display(page, rects[0])) if rects else None,
                }
                seen[xref] = item
                out.append(item)
            # inline images (no object number) - rare, usually small
            infos = [i for i in page.get_image_info(xrefs=True) if i.get("xref") == 0]
            for k, info in enumerate(infos):
                w, h = info.get("width", 0), info.get("height", 0)
                if w < min_size or h < min_size:
                    continue
                out.append({
                    "id": f"p{pno}i{k}", "xref": 0, "page": pno, "pages": [pno + 1], "width": w, "height": h,
                    "bpc": info.get("bpc", 8), "colorspace": str(info.get("cs-name", "")), "filter": "inline",
                    "encoding": "inline image", "has_alpha": False, "ext": "png", "bytes": info.get("size", 0),
                    "rect": rect_list(page_to_display(page, pymupdf.Rect(info["bbox"]))),
                })
    return out


def _to_rgb_or_gray(pix: pymupdf.Pixmap) -> pymupdf.Pixmap:
    if pix.colorspace is not None and pix.colorspace.n not in (1, 3):  # CMYK, DeviceN, ...
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return pix


def _xref_pixmap(doc: pymupdf.Document, xref: int, smask: int) -> pymupdf.Pixmap:
    pix = _to_rgb_or_gray(pymupdf.Pixmap(doc, xref))
    if pix.alpha:
        return pix
    if smask:
        try:
            mask = pymupdf.Pixmap(doc, smask)
            if (mask.width, mask.height) == (pix.width, pix.height):
                pix = pymupdf.Pixmap(pix, mask)  # attach the soft mask as alpha channel
        except Exception:
            pass  # unusual mask -> keep the opaque image rather than fail
    return pix


def _inline_pixmap(doc: pymupdf.Document, pno: int, k: int) -> pymupdf.Pixmap:
    page = doc[pno]
    infos = [i for i in page.get_image_info(xrefs=True) if i.get("xref") == 0]
    if k >= len(infos):
        raise ValueError("Image not found.")
    target = pymupdf.Rect(infos[k]["bbox"])
    blocks = [b for b in page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_IMAGES)["blocks"] if b["type"] == 1]
    best = min(blocks, key=lambda b: abs(pymupdf.Rect(b["bbox"]).x0 - target.x0) + abs(pymupdf.Rect(b["bbox"]).y0 - target.y0),
               default=None)
    if best is None:
        raise ValueError("Image not found.")
    return _to_rgb_or_gray(pymupdf.Pixmap(best["image"]))


def get_image(doc: pymupdf.Document, image_id: str, fmt: str = "original") -> tuple[bytes, str]:
    """Return (bytes, extension). fmt: original | png | jpg."""
    if image_id.startswith("x") and image_id[1:].isdigit():
        xref = int(image_id[1:])
        if not doc.xref_is_image(xref):
            raise ValueError("Image not found.")
        info = doc.extract_image(xref)
        smask = info.get("smask", 0)
        ext = "jpg" if info["ext"] in ("jpeg", "jpg") else info["ext"]
        plain_jpeg = ext == "jpg" and not smask and info.get("colorspace") in (1, 3)
        if fmt in ("original", "jpg") and plain_jpeg:
            return info["image"], "jpg"  # the embedded JPEG file, byte for byte
        if fmt == "original" and ext == "png" and not smask:
            return info["image"], "png"
        pix = _xref_pixmap(doc, xref, smask)
    elif image_id.startswith("p") and "i" in image_id:
        pno, k = image_id[1:].split("i", 1)
        pix = _inline_pixmap(doc, int(pno), int(k))
    else:
        raise ValueError("Bad image id.")
    if fmt == "jpg":
        if pix.alpha:  # JPEG has no transparency: flatten onto white
            pix = _flatten_on_white(pix)
        return pix.tobytes("jpeg", jpg_quality=92), "jpg"
    return pix.tobytes("png"), "png"


def _flatten_on_white(pix: pymupdf.Pixmap) -> pymupdf.Pixmap:
    from PIL import Image

    mode = "RGBA" if pix.n == 4 else "LA"
    im = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
    bg = Image.new("RGB" if mode == "RGBA" else "L", im.size, "white")
    bg.paste(im.convert(bg.mode), mask=im.getchannel("A"))
    buf = io.BytesIO()
    bg.save(buf, "PNG")
    return pymupdf.Pixmap(buf.getvalue())


def thumbnail(path: Path, image_id: str, max_side: int = 320) -> bytes:
    def produce() -> bytes:
        with pymupdf.open(path) as doc:
            data, _ = get_image(doc, image_id, "png")
        pix = pymupdf.Pixmap(data)
        while max(pix.width, pix.height) > max_side * 2:
            pix.shrink(1)  # halve
        if pix.n - pix.alpha not in (1, 3):
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        return pix.tobytes("png")

    return _cached((str(path), "thumb", image_id, max_side), produce)


def extract_zip(path: Path, ids: list[str] | None = None, *, pages=None, min_size: int = 0,
                fmt: str = "original", basename: str = "document") -> tuple[bytes, str, str]:
    """All (or the selected) images -> a ZIP, or the single image itself. Returns (data, ext, name)."""
    items = list_images(path, pages, min_size)
    if ids:
        wanted = set(ids)
        items = [i for i in items if i["id"] in wanted]
    if not items:
        raise ValueError("No images found" + (" with the chosen settings." if min_size or pages else " in this document."))
    counters: dict[int, int] = {}
    files = []
    with pymupdf.open(path) as doc:
        for it in items:
            n = counters[it["page"]] = counters.get(it["page"], 0) + 1
            data, ext = get_image(doc, it["id"], fmt)
            files.append((f"{basename}_p{it['page'] + 1:03d}_img{n:02d}_{it['width']}x{it['height']}.{ext}", data, ext))
    if len(files) == 1:
        name, data, ext = files[0]
        return data, ext, name
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:  # images are already compressed
        for name, data, _ in files:
            z.writestr(name, data)
    return buf.getvalue(), "zip", f"{basename}_images.zip"
