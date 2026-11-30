"""Regression tests for bugs found by the end-to-end UI check (v1.3.1)."""
from __future__ import annotations

import pymupdf
import pytest

from pdfeditor.core import pages
from tests.test_api import op, upload
from tests.test_core import make_doc


def test_ink_as_sent_by_the_draw_tool():
    """The Draw tool sends a LIST OF STROKES ([[x, y], ...] wrapped once). It used to be
    rejected with 'A drawing needs at least two points.' for every stroke."""
    did = upload(make_doc()).json()["id"]
    stroke = [[100, 600], [130, 640], [170, 610], [200, 650]]
    op(did, "annotate", {"kind": "ink", "page": 0, "points": [stroke], "color": "#ff0000", "width": 2})
    op(did, "annotate", {"kind": "ink", "page": 0, "points": [stroke, [[300, 600], [350, 650]]], "color": "#0000ff"})
    op(did, "annotate", {"kind": "ink", "page": 0, "points": stroke})  # a flat single stroke still works
    op(did, "annotate", {"kind": "ink", "page": 0, "points": [[[100, 600]]]}, expect=400)  # one point is not a drawing


def test_crop_all_pages_from_the_ui():
    """Crop -> 'All pages' sends pages='all'; previously null fell back to the current page only."""
    did = upload(make_doc(n_pages=3)).json()["id"]
    doc = op(did, "crop", {"page": 1, "rect": [50, 50, 400, 500], "pages": "all"})
    assert [round(p["width"]) for p in doc["pages"]] == [350, 350, 350]
    doc = op(did, "crop", {"page": 0, "rect": [10, 10, 200, 300]})  # no pages: just this page
    assert [round(p["width"]) for p in doc["pages"]] == [190, 350, 350]


def _mark_doc(mediabox: str | None = None) -> pymupdf.Document:
    d = pymupdf.open()
    p = d.new_page(width=595, height=842)
    p.insert_text((160, 180), "MARK", fontsize=12)
    if mediabox:
        d.xref_set_key(p.xref, "MediaBox", mediabox)
    return d


def _mark(page: pymupdf.Page) -> tuple[float, float]:
    r = page.search_for("MARK")[0]
    return r.x0, r.y0


@pytest.mark.parametrize("mediabox", [None, "[20 30 615 872]"])
def test_crop_uses_what_the_user_sees(mediabox):
    """The crop rectangle is in display coordinates. Cropping an already-cropped page, or a page whose
    MediaBox does not start at 0,0, used to cut the wrong region."""
    d = _mark_doc(mediabox)
    x, y = _mark(d[0])
    pages.crop(d, [0], [100, 100, 500, 700])
    assert _mark(d[0]) == pytest.approx((x - 100, y - 100), abs=1)
    assert d[0].rect.width == pytest.approx(400, abs=0.5) and d[0].rect.height == pytest.approx(600, abs=0.5)
    pages.crop(d, [0], [20, 40, 250, 250])  # crop the cropped page again
    assert _mark(d[0]) == pytest.approx((x - 120, y - 140), abs=1)
    assert d[0].rect.width == pytest.approx(230, abs=0.5)


def test_crop_too_small_changes_nothing():
    d = _mark_doc()
    with pytest.raises(ValueError):
        pages.crop(d, [0], [10, 10, 15, 15])
    assert d[0].rect.width == 595
