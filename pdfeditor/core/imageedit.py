"""Edit images already placed on a page: move, resize, replace, delete.

An image appears on a page through one content-stream instruction - ``/Im3 Do`` (or an
inline ``BI … ID … EI``) - which paints the unit square through the current
transformation matrix (CTM). The CTM is built up by ``cm`` operators and saved/restored
with ``q``/``Q``. So, exactly like Acrobat's Edit PDF tool, we:

  1. walk the content stream tracking the CTM to find every image *placement* and its box
  2. edit only that one instruction:
       move/resize -> wrap it as ``q M cm /Im3 Do Q`` with M = CTM·A·CTM⁻¹, where A maps
                      the old box to the new box in page space
       replace     -> same, but paint a new image XObject instead (aspect ratio kept)
       delete      -> drop the instruction
The image object itself is untouched, so the same picture elsewhere is unaffected.
Only images painted directly by the page are editable (not ones nested inside forms).
"""
from __future__ import annotations

import io
from pathlib import Path

import pikepdf
import pymupdf
from pikepdf import ContentStreamInstruction, Name, Operator

from .geometry import display_to_pdf_user, rect_list
from .watermark import _image_xobject, _inherited

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


# ------------------------------------------------------------------ 2D affine helpers (PDF row-vector convention)
def mul(m1, m2):
    """m1 × m2: apply m1 first, then m2."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (a1 * a2 + b1 * c2, a1 * b2 + b1 * d2, c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
            e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2)


def inv(m):
    a, b, c, d, e, f = m
    det = a * d - b * c
    if abs(det) < 1e-12:
        raise ValueError("This image has a degenerate transformation and cannot be edited.")
    return (d / det, -b / det, -c / det, a / det, (c * f - d * e) / det, (b * e - a * f) / det)


def unit_box(m):
    pts = [(x * m[0] + y * m[2] + m[4], x * m[1] + y * m[3] + m[5]) for x, y in ((0, 0), (1, 0), (0, 1), (1, 1))]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def box_to_box(old, new):
    """Affine map (in page space) taking box ``old`` onto box ``new`` (x0, y0, x1, y1)."""
    ow, oh = old[2] - old[0], old[3] - old[1]
    if ow <= 0 or oh <= 0:
        raise ValueError("Image has no size.")
    sx, sy = (new[2] - new[0]) / ow, (new[3] - new[1]) / oh
    return mul(mul((1, 0, 0, 1, -old[0], -old[1]), (sx, 0, 0, sy, 0, 0)), (1, 0, 0, 1, new[0], new[1]))


# ------------------------------------------------------------------ content-stream walk
def _placements(page: pikepdf.Page, ops: list) -> list[dict]:
    res = _inherited(page.obj, "/Resources")
    xobjects = res.get("/XObject") if isinstance(res, pikepdf.Dictionary) else None
    stack, ctm, out = [], IDENTITY, []
    for i, ins in enumerate(ops):
        op = str(ins.operator)
        if op == "q":
            stack.append(ctm)
        elif op == "Q":
            ctm = stack.pop() if stack else IDENTITY
        elif op == "cm" and len(ins.operands) == 6:
            ctm = mul(tuple(float(v) for v in ins.operands), ctm)
        elif op == "Do" and xobjects is not None:
            name = ins.operands[0]
            xo = xobjects.get(name)
            if xo is not None and xo.get("/Subtype") == Name.Image:
                out.append({"op": i, "kind": "xobject", "name": str(name), "ctm": ctm,
                            "px": (int(xo.get("/Width", 0)), int(xo.get("/Height", 0)))})
        elif op == "INLINE IMAGE":
            img = ins.operands[0]
            out.append({"op": i, "kind": "inline", "name": "inline", "ctm": ctm,
                        "px": (int(getattr(img, "width", 0) or 0), int(getattr(img, "height", 0) or 0))})
    return out


def _user_to_display(mpage: pymupdf.Page, box) -> pymupdf.Rect:
    r = pymupdf.Rect(*box) * mpage.transformation_matrix * mpage.rotation_matrix
    r.normalize()
    return r


def list_page_images(path: Path, pno: int) -> list[dict]:
    """Editable image placements on a page, in display coordinates."""
    with pikepdf.open(path) as pdf, pymupdf.open(path) as mdoc:
        page = pdf.pages[pno]
        placements = _placements(page, list(pikepdf.parse_content_stream(page)))
        mpage = mdoc[pno]
        out = []
        for idx, p in enumerate(placements):
            box = unit_box(p["ctm"])
            disp = _user_to_display(mpage, box)
            if disp.is_empty or disp.width < 2 or disp.height < 2:
                continue
            out.append({"index": idx, "name": p["name"], "kind": p["kind"], "rect": rect_list(disp),
                        "width": p["px"][0], "height": p["px"][1]})
        return out


def _open_target(src: Path, pno: int, index: int, expect=None):
    pdf = pikepdf.open(src)
    page = pdf.pages[pno]
    ops = list(pikepdf.parse_content_stream(page))
    placements = _placements(page, ops)
    if not 0 <= index < len(placements):
        pdf.close()
        raise ValueError("That image no longer exists on this page. Reload and try again.")
    target = placements[index]
    if expect is not None:  # guard against editing a stale selection
        with pymupdf.open(src) as mdoc:
            now = _user_to_display(mdoc[pno], unit_box(target["ctm"]))
        if max(abs(a - b) for a, b in zip(rect_list(now), expect)) > 3:
            pdf.close()
            raise ValueError("The page changed since the image was selected. Select it again.")
    return pdf, page, ops, target


def _save(pdf: pikepdf.Pdf, page: pikepdf.Page, ops: list, dst: Path) -> None:
    page.obj.Contents = pdf.make_stream(pikepdf.unparse_content_stream(ops))
    pdf.save(dst)
    pdf.close()


def _wrapped(paint: ContentStreamInstruction, m) -> list:
    return [ContentStreamInstruction([], Operator("q")),
            ContentStreamInstruction([round(v, 6) for v in m], Operator("cm")),
            paint,
            ContentStreamInstruction([], Operator("Q"))]


def _user_rect(src: Path, pno: int, display_rect) -> tuple[float, float, float, float]:
    with pymupdf.open(src) as mdoc:
        return display_to_pdf_user(mdoc[pno], display_rect)


def transform_image(src: Path, dst: Path, pno: int, index: int, new_rect, expect=None) -> None:
    """Move and/or resize one image placement to ``new_rect`` (display coordinates)."""
    new_user = _user_rect(src, pno, new_rect)
    if new_user[2] - new_user[0] < 1 or new_user[3] - new_user[1] < 1:
        raise ValueError("The image would be too small.")
    pdf, page, ops, t = _open_target(src, pno, index, expect)
    old_user = unit_box(t["ctm"])
    a = box_to_box(old_user, new_user)
    m = mul(mul(t["ctm"], a), inv(t["ctm"]))  # conjugate: apply A in page space
    ops[t["op"]:t["op"] + 1] = _wrapped(ops[t["op"]], m)
    _save(pdf, page, ops, dst)


def delete_image(src: Path, dst: Path, pno: int, index: int, expect=None) -> None:
    pdf, page, ops, t = _open_target(src, pno, index, expect)
    del ops[t["op"]]
    _save(pdf, page, ops, dst)


def _new_image_xobject(pdf: pikepdf.Pdf, data: bytes):
    """JPEGs are embedded as-is (DCTDecode); everything else as lossless pixels (+ SMask)."""
    from PIL import Image, ImageOps

    im = Image.open(io.BytesIO(data))
    orient = im.getexif().get(0x0112, 1)
    if im.format == "JPEG" and orient == 1 and im.mode in ("RGB", "L"):
        xo = pikepdf.Stream(pdf, data)
        xo.Type, xo.Subtype = Name.XObject, Name.Image
        xo.Width, xo.Height = im.width, im.height
        xo.ColorSpace = Name.DeviceRGB if im.mode == "RGB" else Name.DeviceGray
        xo.BitsPerComponent = 8
        xo.Filter = Name.DCTDecode
        return pdf.make_indirect(xo), im.width, im.height
    if orient != 1:
        im = ImageOps.exif_transpose(im)
        buf = io.BytesIO()
        im.save(buf, "PNG")
        data = buf.getvalue()
    return _image_xobject(pdf, data)


def replace_image(src: Path, dst: Path, pno: int, index: int, image_bytes: bytes, expect=None,
                  keep_aspect: bool = True) -> None:
    """Paint a new picture in place of one placement, fitted into its box."""
    pdf, page, ops, t = _open_target(src, pno, index, expect)
    xobj, w, h = _new_image_xobject(pdf, image_bytes)
    # Work in the old image's own frame (its unit square under the current CTM), so the new
    # picture inherits the old one's position, rotation and flips. Fit = scale + centre inside it.
    a, b, c, d = t["ctm"][:4]
    frame_w, frame_h = (a * a + b * b) ** 0.5, (c * c + d * d) ** 0.5  # physical size of the frame
    sx = sy = 1.0
    if keep_aspect and w and h and frame_w and frame_h:
        s = min(frame_w / w, frame_h / h)
        sx, sy = s * w / frame_w, s * h / frame_h
    m = (sx, 0.0, 0.0, sy, (1 - sx) / 2, (1 - sy) / 2)
    name = page.add_resource(xobj, Name.XObject, prefix="ImR")
    ops[t["op"]:t["op"] + 1] = _wrapped(ContentStreamInstruction([name], Operator("Do")), m)
    _save(pdf, page, ops, dst)
