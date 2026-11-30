"""Watermarks at the content-stream level (the way Acrobat builds them).

Structure written per page::

    /Artifact << /Subtype /Watermark /Type /Pagination >> BDC
      q  a b c d e f cm  /WmF0 Do  Q        <- matrix maps *display* space -> user space
    EMC

``/WmF0`` is a Form XObject drawn in display orientation (so a 45 degree watermark
stays diagonal on a page carrying /Rotate 90). Opacity comes from an ExtGState
(/ca, /CA). The form carries a /PieceInfo entry so it can be recognised later.

Removal parses every content stream and drops ``/Artifact <</Subtype /Watermark>>``
marked sections, optional-content sections whose layer is named "Watermark", and
``Do`` calls on forms tagged as watermarks - which also removes standard watermarks
produced by other tools.
"""
from __future__ import annotations

import io
import math
from datetime import datetime, timezone
from pathlib import Path

import pikepdf
import pymupdf
from pikepdf import Array, Dictionary, Name

PIECE_KEY = Name("/PDFeditor_Watermark")

_FONTS = {  # family, bold -> (PDF BaseFont, MuPDF metrics name)
    ("sans", False): ("Helvetica", "helv"), ("sans", True): ("Helvetica-Bold", "hebo"),
    ("serif", False): ("Times-Roman", "tiro"), ("serif", True): ("Times-Bold", "tibo"),
    ("mono", False): ("Courier", "cour"), ("mono", True): ("Courier-Bold", "cobo"),
}


def _inherited(page_obj, key: str):
    o = page_obj
    seen = 0
    while o is not None and seen < 64:
        if key in o:
            return o[key]
        o = o.get("/Parent")
        seen += 1
    return None


def _page_geometry(page_obj) -> tuple[tuple[float, float, float, float], int]:
    box = _inherited(page_obj, "/CropBox") or _inherited(page_obj, "/MediaBox") or [0, 0, 612, 792]
    x0, y0, x1, y1 = (float(v) for v in box)
    rot = int(_inherited(page_obj, "/Rotate") or 0) % 360
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), rot


def _display_to_user(rot: int, box) -> tuple[float, ...]:
    """Matrix [a b c d e f] mapping display space (origin bottom-left of what the user
    sees) to unrotated PDF user space, for a page with /Rotate ``rot`` (clockwise)."""
    x0, y0, x1, y1 = box
    if rot == 90:
        return (0, 1, -1, 0, x1, y0)
    if rot == 180:
        return (-1, 0, 0, -1, x1, y1)
    if rot == 270:
        return (0, -1, 1, 0, x0, y1)
    return (1, 0, 0, 1, x0, y0)


def _f(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


def _hex_text(text: str) -> str:
    return "<" + text.encode("cp1252", errors="replace").hex() + ">"


def _rgb(color: str) -> tuple[float, float, float]:
    c = color.lstrip("#")
    return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _placements(w: float, h: float, item_w: float, item_h: float, position: str, angle: float):
    if position == "tile":
        rad = math.radians(angle)
        span_w = abs(item_w * math.cos(rad)) + abs(item_h * math.sin(rad))
        span_h = abs(item_w * math.sin(rad)) + abs(item_h * math.cos(rad))
        step_x = max(span_w * 1.15, 40)
        step_y = max(span_h * 1.6, 40)
        pts, row = [], 0
        y = h - step_y / 2
        while y > -step_y and len(pts) < 400:
            shift = (step_x / 2) if row % 2 else 0
            x = step_x / 2 - shift
            while x < w + step_x and len(pts) < 400:
                pts.append((x, y))
                x += step_x
            y -= step_y
            row += 1
        return pts
    margin = max(item_h, 24)
    if position == "top":
        return [(w / 2, h - margin)]
    if position == "bottom":
        return [(w / 2, margin)]
    return [(w / 2, h / 2)]


def add_watermark(src: Path, dst: Path, *, text: str = "", image: bytes | None = None,
                  font_size: float = 64, family: str = "sans", bold: bool = True, color: str = "#888888",
                  opacity: float = 0.3, rotation: float = 45, position: str = "center",
                  behind: bool = False, image_scale: float = 0.5, pages: list[int] | None = None) -> int:
    if not text.strip() and not image:
        raise ValueError("Provide watermark text or an image.")
    opacity = max(0.02, min(1.0, float(opacity)))
    rotation = float(rotation)
    pdf = pikepdf.open(src)
    now = datetime.now(timezone.utc).strftime("D:%Y%m%d%H%M%SZ")

    gs = pdf.make_indirect(Dictionary(Type=Name.ExtGState, ca=opacity, CA=opacity))
    base_font, metrics_name = _FONTS[(family if family in ("sans", "serif", "mono") else "sans", bool(bold))]
    font = pdf.make_indirect(Dictionary(Type=Name.Font, Subtype=Name.Type1,
                                        BaseFont=Name("/" + base_font), Encoding=Name.WinAnsiEncoding))
    img_obj, img_w, img_h = None, 0, 0
    if image:
        img_obj, img_w, img_h = _image_xobject(pdf, image)

    lines = [ln for ln in text.splitlines() if ln.strip()] if text else []
    forms: dict[tuple, pikepdf.Object] = {}
    targets = range(len(pdf.pages)) if pages is None else pages
    count = 0
    for pno in targets:
        page = pdf.pages[pno]
        box, rot = _page_geometry(page.obj)
        bw, bh = box[2] - box[0], box[3] - box[1]
        dw, dh = (bh, bw) if rot in (90, 270) else (bw, bh)
        key = (round(dw, 1), round(dh, 1))
        if key not in forms:
            forms[key] = _build_form(pdf, dw, dh, lines=lines, font=font, metrics_name=metrics_name,
                                     font_size=float(font_size), color=color, gs=gs, rotation=rotation,
                                     position=position, img=img_obj, img_size=(img_w, img_h),
                                     image_scale=float(image_scale), now=now, label=text or "image")
        form = forms[key]
        name = page.add_resource(form, Name.XObject, prefix="WmF")
        m = " ".join(_f(v) for v in _display_to_user(rot, box))
        ops = (f"/Artifact <</Subtype /Watermark /Type /Pagination>> BDC\n"
               f"q {m} cm {name} Do Q\nEMC\n").encode()
        if behind:
            page.contents_add(pikepdf.Stream(pdf, ops), prepend=True)
        else:
            # Isolate existing content so a graphics state it leaves behind can't move us.
            page.contents_add(pikepdf.Stream(pdf, b"q\n"), prepend=True)
            page.contents_add(pikepdf.Stream(pdf, b"\nQ\n" + ops))
        count += 1
    pdf.save(dst)
    pdf.close()
    return count


def _image_xobject(pdf: pikepdf.Pdf, data: bytes):
    from PIL import Image

    im = Image.open(io.BytesIO(data))
    im.load()
    im = im.convert("RGBA")
    w, h = im.size
    rgb = im.convert("RGB").tobytes()
    alpha = im.getchannel("A")
    xobj = pikepdf.Stream(pdf, rgb)
    xobj.Type, xobj.Subtype = Name.XObject, Name.Image
    xobj.Width, xobj.Height = w, h
    xobj.ColorSpace, xobj.BitsPerComponent = Name.DeviceRGB, 8
    if alpha.getextrema() != (255, 255):  # keep transparency of logos via a soft mask
        smask = pikepdf.Stream(pdf, alpha.tobytes())
        smask.Type, smask.Subtype = Name.XObject, Name.Image
        smask.Width, smask.Height = w, h
        smask.ColorSpace, smask.BitsPerComponent = Name.DeviceGray, 8
        xobj.SMask = smask
    return pdf.make_indirect(xobj), w, h


def _build_form(pdf, w, h, *, lines, font, metrics_name, font_size, color, gs, rotation, position,
                img, img_size, image_scale, now, label):
    rad = math.radians(rotation)
    c, s = math.cos(rad), math.sin(rad)
    rot_m = f"{_f(c)} {_f(s)} {_f(-s)} {_f(c)} 0 0 cm"
    parts = ["q /GS0 gs"]
    resources = Dictionary(ExtGState=Dictionary(GS0=gs))
    if img is not None:
        iw = w * max(0.05, min(image_scale, 1.5))
        ih = iw * img_size[1] / img_size[0]
        resources.XObject = Dictionary(Im0=img)
        for cx, cy in _placements(w, h, iw, ih, position, rotation):
            parts.append(f"q 1 0 0 1 {_f(cx)} {_f(cy)} cm {rot_m} {_f(iw)} 0 0 {_f(ih)} "
                         f"{_f(-iw / 2)} {_f(-ih / 2)} cm /Im0 Do Q")
    if lines:
        resources.Font = Dictionary(F0=font)
        r, g, b = _rgb(color)
        lh = font_size * 1.2
        widths = [pymupdf.get_text_length(ln, fontname=metrics_name, fontsize=font_size) for ln in lines]
        cap = font_size * 0.7
        block_w, block_h = max(widths), lh * (len(lines) - 1) + cap
        for cx, cy in _placements(w, h, block_w, block_h, position, rotation):
            parts.append(f"q 1 0 0 1 {_f(cx)} {_f(cy)} cm {rot_m} BT /F0 {_f(font_size)} Tf "
                         f"{_f(r)} {_f(g)} {_f(b)} rg")
            for i, (ln, lw) in enumerate(zip(lines, widths)):
                y = ((len(lines) - 1) / 2 - i) * lh - cap / 2
                parts.append(f"1 0 0 1 {_f(-lw / 2)} {_f(y)} Tm {_hex_text(ln)} Tj")
            parts.append("ET Q")
    parts.append("Q")
    form = pikepdf.Stream(pdf, "\n".join(parts).encode())
    form.Type, form.Subtype = Name.XObject, Name.Form
    form.BBox = Array([0, 0, w, h])
    form.Resources = resources
    form.LastModified = pikepdf.String(now)
    form.PieceInfo = Dictionary({
        str(PIECE_KEY): Dictionary(LastModified=pikepdf.String(now),
                                   Private=Dictionary(Type=Name("/Watermark"), Content=pikepdf.String(label[:200])))
    })
    return pdf.make_indirect(form)


# ------------------------------------------------------------------------------- removal
def _is_watermark_form(xobj, kinds=("Watermark",)) -> bool:
    try:
        if xobj is None or xobj.get("/Subtype") != Name.Form:
            return False
        pi = xobj.get("/PieceInfo")
        if not isinstance(pi, Dictionary):
            return False
        wanted = {Name("/" + k) for k in kinds}
        for key in pi.keys():
            entry = pi[key]
            if not isinstance(entry, Dictionary):
                continue
            priv = entry.get("/Private")
            if priv in wanted:  # Acrobat style: /ADBE_CompoundType << /Private /Watermark >>
                return True
            if isinstance(priv, Dictionary) and priv.get("/Type") in wanted:
                return True
    except Exception:
        return False
    return False


def _is_watermark_mark(operands, properties, kinds=("Watermark",)) -> bool:
    if len(operands) < 2:
        return False
    tag, props = operands[0], operands[1]
    if isinstance(props, Name) and properties is not None:
        props = properties.get(props)
    if not isinstance(props, Dictionary):
        return False
    if tag == Name.Artifact:
        return props.get("/Subtype") in {Name("/" + k) for k in kinds}
    if tag == Name.OC:  # optional-content layer named like the artifact ("Watermark", "Header", ...)
        nm = props.get("/Name")
        return nm is not None and any(k.lower() in str(nm).lower() for k in kinds)
    return False


def remove_watermarks(src: Path, dst: Path) -> int:
    return remove_artifacts(src, dst, ("Watermark",))


def remove_artifacts(src: Path, dst: Path, kinds: tuple[str, ...]) -> int:
    """Remove pagination artifacts of the given /Subtype (Watermark, Header, Footer...)."""
    pdf = pikepdf.open(src)
    removed = 0
    for page in pdf.pages:
        res = _inherited(page.obj, "/Resources")
        properties = res.get("/Properties") if isinstance(res, Dictionary) else None
        xobjects = res.get("/XObject") if isinstance(res, Dictionary) else None
        out, skip, changed = [], 0, False
        for instr in pikepdf.parse_content_stream(page):
            op = str(instr.operator)
            if skip:
                if op in ("BDC", "BMC"):
                    skip += 1
                elif op == "EMC":
                    skip -= 1
                continue
            if op == "BDC" and _is_watermark_mark(list(instr.operands), properties, kinds):
                skip, changed = 1, True
                removed += 1
                continue
            if op == "Do" and xobjects is not None and _is_watermark_form(xobjects.get(instr.operands[0]), kinds):
                changed = True
                removed += 1
                continue
            out.append(instr)
        if changed:
            page.obj.Contents = pdf.make_stream(pikepdf.unparse_content_stream(out))
            if xobjects is not None:
                for name in list(xobjects.keys()):
                    if _is_watermark_form(xobjects.get(name), kinds):
                        del xobjects[name]
    pdf.save(dst)
    pdf.close()
    return removed
