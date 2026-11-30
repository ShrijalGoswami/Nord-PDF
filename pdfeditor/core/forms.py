"""AcroForm fields: list and fill (setting /V and regenerating appearance streams)."""
from __future__ import annotations

from pathlib import Path

import pymupdf

from .geometry import page_to_display, rect_list

_TYPES = {
    pymupdf.PDF_WIDGET_TYPE_TEXT: "text",
    pymupdf.PDF_WIDGET_TYPE_CHECKBOX: "checkbox",
    pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON: "radio",
    pymupdf.PDF_WIDGET_TYPE_COMBOBOX: "combobox",
    pymupdf.PDF_WIDGET_TYPE_LISTBOX: "listbox",
    pymupdf.PDF_WIDGET_TYPE_BUTTON: "button",
    pymupdf.PDF_WIDGET_TYPE_SIGNATURE: "signature",
}
_MULTI_SELECT = pymupdf.PDF_CH_FIELD_IS_MULTI_SELECT


def _is_multi(w) -> bool:
    return w.field_type == pymupdf.PDF_WIDGET_TYPE_LISTBOX and bool(w.field_flags & _MULTI_SELECT)


def _options(w) -> list[str]:
    """Export values of a choice field (/Opt entries may be [export, display] pairs)."""
    return [o if isinstance(o, str) else o[0] for o in (w.choice_values or [])]


def _field_xref(doc: pymupdf.Document, xref: int) -> int:
    """The field dictionary (the one with /T, /V, /Opt) of a widget: the widget itself or a parent."""
    x = xref
    for _ in range(32):
        if doc.xref_get_key(x, "T")[0] != "null":
            return x
        kind, parent = doc.xref_get_key(x, "Parent")
        if kind != "xref":
            break
        x = int(parent.split()[0])
    return xref


def _selected(doc: pymupdf.Document, w) -> list[str]:
    """Values of a multi-select list. PyMuPDF reads an array /V as '', so decode it with MuPDF."""
    m = pymupdf.mupdf
    field = m.pdf_load_object(pymupdf._as_pdf_document(doc), _field_xref(doc, w.xref))
    v = m.pdf_dict_gets(field, "V")
    if m.pdf_is_array(v):
        return [m.pdf_to_text_string(m.pdf_array_get(v, i)) for i in range(m.pdf_array_len(v))]
    s = m.pdf_to_text_string(v) if m.pdf_is_string(v) else ""
    return [s] if s else []


def _set_selected(doc: pymupdf.Document, w, values) -> None:
    """Multi-select list: /V = array of the chosen values, /I = their sorted option indices
    (PDF 32000 12.7.4.4). PyMuPDF's field_value only accepts a single string."""
    if not isinstance(values, (list, tuple)):
        values = [] if values in (None, "") else [values]
    values = [str(v) for v in values]
    opts = _options(w)
    fx = _field_xref(doc, w.xref)
    doc.xref_set_key(fx, "V", "[" + " ".join(pymupdf.get_pdf_str(v) for v in values) + "]" if values else "null")
    idx = sorted({opts.index(v) for v in values if v in opts})
    doc.xref_set_key(fx, "I", "[" + " ".join(map(str, idx)) + "]" if idx else "null")


def list_fields(path: Path) -> list[dict]:
    out = []
    with pymupdf.open(path) as doc:
        for page in doc:
            for w in page.widgets():
                kind = _TYPES.get(w.field_type, "unknown")
                if kind in ("button", "signature"):
                    continue
                item = {
                    "name": w.field_name,
                    "label": w.field_label or w.field_name,
                    "type": kind,
                    "value": w.field_value,
                    "page": page.number,
                    "rect": rect_list(page_to_display(page, w.rect)),
                    "readonly": bool(w.field_flags & 1),
                    "xref": w.xref,
                }
                if kind in ("combobox", "listbox"):
                    item["options"] = _options(w)
                    item["multi"] = _is_multi(w)
                    if item["multi"]:
                        item["value"] = _selected(doc, w)
                    elif isinstance(item["value"], (list, tuple)):
                        item["value"] = item["value"][0] if item["value"] else ""
                if kind in ("checkbox", "radio"):
                    item["on_state"] = w.on_state()
                    item["checked"] = w.field_value not in (False, "Off", "", None)
                out.append(item)
    return out


def fill(doc: pymupdf.Document, values: dict) -> int:
    """values: {xref (str/int) or field name: value}. Returns number of widgets changed."""
    changed = 0
    for page in doc:
        for w in page.widgets():
            key = str(w.xref) if str(w.xref) in values else w.field_name
            if key not in values:
                continue
            kind = _TYPES.get(w.field_type)
            val = values[key]
            if kind in ("checkbox", "radio"):
                w.field_value = w.on_state() if val in (True, "true", "on", "1", 1) else "Off"
            elif _is_multi(w):
                # the list's appearance shows every option; viewers highlight the choice from /V and /I
                _set_selected(doc, w, val)
                changed += 1
                continue
            else:
                w.field_value = "" if val is None else str(val)
            w.update()
            changed += 1
    return changed
