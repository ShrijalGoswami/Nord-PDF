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
                    item["options"] = [o if isinstance(o, str) else o[0] for o in (w.choice_values or [])]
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
            else:
                w.field_value = "" if val is None else str(val)
            w.update()
            changed += 1
    return changed
