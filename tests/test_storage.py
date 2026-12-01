"""Disk usage stays bounded: documents, undo history, the log and the window cache (v1.3.1)."""
from __future__ import annotations

import os
import time

import pymupdf
import pytest
from fastapi.testclient import TestClient

import desktop
from pdfeditor import workspace
from pdfeditor.app import app
from pdfeditor.core import forms
from pdfeditor.workspace import Workspace
from tests.test_core import make_doc

client = TestClient(app)


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    """A private, empty documents folder for each test."""
    d = tmp_path / "sessions"
    d.mkdir()
    monkeypatch.setattr(workspace, "SESSIONS_DIR", d)
    return d


def _age(ws: Workspace, days: float) -> None:
    t = time.time() - days * 86400
    os.utime(ws.dir / "meta.json", (t, t))


def _edit(ws: Workspace, n: int = 1) -> None:
    for i in range(n):
        ws.apply(f"edit {i}", lambda d: d[0].insert_text((72, 700 + i), f"line {i}", fontsize=8))


def test_undo_history_has_a_size_budget(sessions, monkeypatch):
    ws = Workspace.create("a.pdf", make_doc(n_pages=3))
    size = ws.path.stat().st_size
    monkeypatch.setattr(workspace, "DOC_HISTORY_BUDGET", int(size * 4.5))
    _edit(ws, 10)
    files = list(ws.dir.glob("*.pdf"))
    assert 2 <= len(ws.versions) <= 5 and len(files) == len(ws.versions)
    assert sum(f.stat().st_size for f in files) <= size * 4.5 + size  # within budget (+ one version slack)
    ws.undo()  # at least one undo step is always kept


def test_old_and_surplus_documents_are_removed(sessions, monkeypatch):
    docs = [Workspace.create(f"d{i}.pdf", make_doc()) for i in range(5)]
    monkeypatch.setattr(workspace, "KEEP_DOCS", 3)
    for i, ws in enumerate(docs):
        _age(ws, 5 - i)  # d0 oldest ... d4 newest
    r = workspace.cleanup()
    assert {p.name for p in sessions.iterdir()} == {docs[2].id, docs[3].id, docs[4].id}, r  # only 3 kept
    _age(docs[2], 45)  # not opened for 45 days: removed even though under the count
    workspace.cleanup()
    assert {p.name for p in sessions.iterdir()} == {docs[3].id, docs[4].id}


def test_the_document_in_use_is_never_removed(sessions, monkeypatch):
    a = Workspace.create("a.pdf", make_doc())
    b = Workspace.create("b.pdf", make_doc())
    monkeypatch.setattr(workspace, "MAX_IDLE_DAYS", 0)
    monkeypatch.setattr(workspace, "STORAGE_BUDGET", 1)
    _age(a, 1)
    _age(b, 2)
    workspace.cleanup(protect={b.id})
    assert {p.name for p in sessions.iterdir()} == {a.id, b.id}  # a: most recent, b: protected


def test_over_budget_forgets_old_undo_history_first(sessions, monkeypatch):
    old = Workspace.create("old.pdf", make_doc(n_pages=4))
    _edit(old, 6)
    _age(old, 3)
    new = Workspace.create("new.pdf", make_doc(n_pages=4))
    _edit(new, 6)
    one_doc = sum(f.stat().st_size for f in old.dir.iterdir())
    monkeypatch.setattr(workspace, "STORAGE_BUDGET", int(one_doc * 1.6))
    r = workspace.cleanup()
    assert r["compacted"] == 1 and r["removed"] == 0, r
    ws = Workspace(old.id)
    assert len(ws.versions) == 1 and len(list(ws.dir.glob("*.pdf"))) == 1
    assert "edit 5" in ws.versions[0].label  # the current state is kept
    assert len(Workspace(new.id).versions) == 7  # the recent document keeps its undo history
    assert (old.dir / "meta.json").stat().st_mtime < time.time() - 2 * 86400  # compacting is not "using"
    monkeypatch.setattr(workspace, "STORAGE_BUDGET", 1)
    workspace.cleanup()
    assert [p.name for p in sessions.iterdir()] == [new.id]  # then whole documents, oldest first


def test_unfinished_folders_are_cleaned(sessions):
    junk = sessions / "deadbeef0000"
    junk.mkdir()
    (junk / "v0.pdf").write_bytes(b"%PDF-1.7 partial")
    t = time.time() - 7200
    os.utime(junk, (t, t))
    fresh = sessions / "cafe00000000"  # being created right now: must survive
    fresh.mkdir()
    workspace.cleanup()
    assert not junk.exists() and fresh.exists()


def test_continue_editing_list_and_remove(sessions):
    ids = [client.post("/api/documents", files={"file": (f"f{i}.pdf", make_doc(n_pages=i + 1), "application/pdf")}).json()["id"]
           for i in range(3)]
    r = client.get("/api/documents").json()
    assert [d["id"] for d in r["documents"]] == ids[::-1]  # most recent first
    assert r["documents"][0]["pages"] == 3 and r["total_bytes"] == sum(d["bytes"] for d in r["documents"]) > 0
    client.get(f"/api/documents/{ids[0]}")  # opening it makes it the most recent
    assert client.get("/api/documents").json()["documents"][0]["id"] == ids[0]
    assert client.delete(f"/api/documents/{ids[1]}").status_code == 200
    assert {d["id"] for d in client.get("/api/documents").json()["documents"]} == {ids[0], ids[2]}
    assert client.delete("/api/documents").json()["removed"] == 2
    assert client.get("/api/documents").json() == {"documents": [], "total_bytes": 0}
    assert list(sessions.iterdir()) == []


def _fill(folder, size=4096):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "data_1").write_bytes(b"x" * size)
    return folder


def test_window_cache_cleared_on_exit_except_what_speeds_up_start(tmp_path):
    storage = tmp_path / "webview"
    default = storage / "EBWebView" / "Default"
    cache = _fill(default / "Cache")  # rendered pages: removed
    leftover = _fill(default / "Cache.old-123")  # an earlier exit that could not finish: removed
    kept = [_fill(default / "Code Cache"), _fill(default / "GPUCache"), _fill(storage / "EBWebView" / "GrShaderCache")]
    settings = _fill(default / "Local Storage")
    assert desktop.clear_webview_cache(storage) == 2 * 4096
    assert not cache.exists() and not leftover.exists()
    assert all(k.exists() for k in kept) and settings.exists()
    assert list(default.glob("Cache*")) == []
    assert desktop.clear_webview_cache(storage) == 0  # nothing to do
    assert desktop.clear_webview_cache(tmp_path / "never-started", wait=1) == 0


def test_window_cache_in_use_is_left_for_the_next_start(tmp_path, monkeypatch):
    storage = tmp_path / "webview"
    cache = _fill(storage / "EBWebView" / "Default" / "Cache")
    real_rename = type(cache).rename
    monkeypatch.setattr(type(cache), "rename", lambda self, target: (_ for _ in ()).throw(PermissionError(32, "in use")))
    assert desktop.clear_webview_cache(storage, wait=0.3) == 0
    assert cache.exists()  # gave up without deleting files the window may still use
    monkeypatch.setattr(type(cache), "rename", real_rename)
    desktop.trim_webview_cache(storage)  # next start, before the window opens
    assert not cache.exists()


def test_log_and_window_cache_stay_small(tmp_path, monkeypatch):
    storage = tmp_path / "webview"
    code = _fill(storage / "EBWebView" / "Default" / "Code Cache")
    keep = _fill(storage / "EBWebView" / "Default" / "Local Storage")
    desktop.trim_webview_cache(storage, limit=10_000)
    assert code.exists()  # helps the window start fast: kept while under the limit
    desktop.trim_webview_cache(storage, limit=1_000)
    assert not code.exists() and keep.exists()

    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    log = home / "nordpdf.log"
    log.write_bytes(b"x" * 100)
    monkeypatch.setenv("NORDPDF_HOME", str(home))
    monkeypatch.setenv("NORDPDF_DATA", str(home / "data"))
    monkeypatch.setattr(desktop, "LOG_LIMIT", 50)
    import logging
    root = logging.getLogger()
    handlers = root.handlers[:]
    try:
        desktop.setup()
    finally:
        for h in root.handlers[:]:
            if h not in handlers:
                root.removeHandler(h)
                h.close()
    assert (home / "nordpdf.log.old").stat().st_size == 100


def _listbox_pdf() -> bytes:
    d = pymupdf.open()
    p = d.new_page()
    w = pymupdf.Widget()
    w.field_type, w.field_name = pymupdf.PDF_WIDGET_TYPE_LISTBOX, "colours"
    w.rect, w.choice_values = pymupdf.Rect(72, 100, 250, 180), ["Red", "Grün (dark)", "नीला"]
    w.field_flags = pymupdf.PDF_CH_FIELD_IS_MULTI_SELECT
    p.add_widget(w)
    w = pymupdf.Widget()
    w.field_type, w.field_name = pymupdf.PDF_WIDGET_TYPE_COMBOBOX, "size"
    w.rect, w.choice_values, w.field_value = pymupdf.Rect(72, 200, 250, 220), ["S", "M", "L"], "M"
    p.add_widget(w)
    return d.tobytes()


def test_multi_select_list_fields(sessions, tmp_path):
    """Several choices used to be written as the text "['Red', 'Blue']", which emptied the field."""
    did = client.post("/api/documents", files={"file": ("form.pdf", _listbox_pdf(), "application/pdf")}).json()["id"]
    fields = {f["name"]: f for f in client.get(f"/api/documents/{did}/fields").json()["fields"]}
    lb, combo = fields["colours"], fields["size"]
    assert lb["multi"] is True and lb["value"] == [] and combo["multi"] is False and combo["value"] == "M"
    r = client.post(f"/api/documents/{did}/ops/fill_form",
                    json={"values": {str(lb["xref"]): ["Red", "नीला"], str(combo["xref"]): "L"}})
    assert r.status_code == 200 and r.json()["result"]["changed"] == 2, r.text
    fields = {f["name"]: f for f in client.get(f"/api/documents/{did}/fields").json()["fields"]}
    assert fields["colours"]["value"] == ["Red", "नीला"] and fields["size"]["value"] == "L"
    # the saved file carries /V [..] and /I [0 2], as other viewers expect
    pdf = client.get(f"/api/documents/{did}/file").content
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    w = next(doc[0].widgets(types=[pymupdf.PDF_WIDGET_TYPE_LISTBOX]))
    fx = forms._field_xref(doc, w.xref)
    assert doc.xref_get_key(fx, "I") == ("array", "[0 2]")
    assert forms._selected(doc, w) == ["Red", "नीला"]
    client.post(f"/api/documents/{did}/ops/fill_form", json={"values": {str(lb["xref"]): []}})
    assert {f["name"]: f for f in client.get(f"/api/documents/{did}/fields").json()["fields"]}["colours"]["value"] == []


# ------------------------------------------------------------------ storage location (move to e.g. E:)
@pytest.fixture
def data_home(tmp_path, monkeypatch):
    """A private app home + data folder, restored afterwards (the move switches module globals)."""
    from pdfeditor.core import sign
    home = tmp_path / "home"
    data = home / "data"
    (data / "sessions").mkdir(parents=True)
    (data / "ids").mkdir()
    monkeypatch.setenv("NORDPDF_HOME", str(home))
    monkeypatch.setenv("NORDPDF_DATA", str(data))
    monkeypatch.delenv("NORDPDF_STORAGE_MISSING", raising=False)
    monkeypatch.setattr(workspace, "DATA_DIR", data)
    monkeypatch.setattr(workspace, "SESSIONS_DIR", data / "sessions")
    monkeypatch.setattr(sign, "IDS_DIR", data / "ids")
    return home


def test_move_storage_to_another_folder_and_back(data_home, tmp_path):
    from pdfeditor import storage
    did = client.post("/api/documents", files={"file": ("keep.pdf", make_doc(n_pages=2), "application/pdf")}).json()["id"]
    client.post(f"/api/documents/{did}/ops/rotate", json={"pages": [0], "angle": 90})
    ident = client.post("/api/ids", json={"name": "Mover", "password": "secret1"}).json()["id"]["id"]
    before = client.get("/api/settings/storage").json()
    assert before["is_default"] and before["bytes"] > 0

    target = tmp_path / "E-drive" / "NordPDF"
    plan = client.post("/api/settings/storage", json={"path": str(target), "dry_run": True}).json()
    assert plan["to"] == str(target) and plan["files"] >= 4
    assert not target.exists()  # a dry run changes nothing
    r = client.post("/api/settings/storage", json={"path": str(target)})
    assert r.status_code == 200, r.text
    assert r.json()["path"] == str(target) and not r.json()["is_default"]
    assert (target / "sessions" / did / "meta.json").exists() and (target / "ids" / f"{ident}.p12").exists()
    assert not (data_home / "data").exists()  # the old copy is gone from C:
    # everything keeps working from the new place, including undo and new documents
    doc = client.get(f"/api/documents/{did}").json()
    assert doc["page_count"] == 2 and doc["can_undo"]
    assert client.post(f"/api/documents/{did}/undo").status_code == 200
    assert [i["id"] for i in client.get("/api/ids").json()["ids"]] == [ident]
    new = client.post("/api/documents", files={"file": ("new.pdf", make_doc(), "application/pdf")}).json()["id"]
    assert (target / "sessions" / new).is_dir()
    assert storage.read_settings(data_home)["data_dir"] == str(target)

    # back to the default folder
    r = client.post("/api/settings/storage", json={"path": None})
    assert r.status_code == 200 and r.json()["is_default"], r.text
    assert (data_home / "data" / "sessions" / did).is_dir() and not (target / "sessions").exists()
    assert "data_dir" not in storage.read_settings(data_home)
    assert client.get(f"/api/documents/{new}").status_code == 200


def test_storage_target_rules(data_home, tmp_path):
    busy = tmp_path / "Documents"
    busy.mkdir()
    (busy / "taxes.xlsx").write_bytes(b"not ours")
    plan = client.post("/api/settings/storage", json={"path": str(busy), "dry_run": True}).json()
    assert plan["to"] == str(busy / "Nord PDF")  # a folder with other files gets a subfolder
    for bad, msg in [("relative\folder", "full folder path"),
                     (str(data_home / "data"), "already stored there"),
                     (str(data_home / "app" / "x"), "belongs to the Nord PDF app"),
                     (str(data_home / "data" / "sessions" / "x"), "outside the current storage folder")]:
        r = client.post("/api/settings/storage", json={"path": bad, "dry_run": True})
        assert r.status_code == 400 and msg in r.json()["error"], (bad, r.text)
    (busy / "taxes.xlsx").unlink()
    assert client.post("/api/settings/storage", json={"path": str(busy), "dry_run": True}).json()["to"] == str(busy)


def test_startup_uses_the_chosen_folder_or_falls_back(tmp_path, monkeypatch):
    import logging
    from pdfeditor import storage
    home = tmp_path / "home"
    home.mkdir()
    chosen = tmp_path / "E" / "NordPDF"
    storage.write_settings(home, {"data_dir": str(chosen)})
    monkeypatch.setenv("NORDPDF_HOME", str(home))
    monkeypatch.setenv("NORDPDF_DATA", "placeholder")
    monkeypatch.delenv("NORDPDF_DATA")
    monkeypatch.delenv("NORDPDF_STORAGE_MISSING", raising=False)
    root = logging.getLogger()
    handlers = root.handlers[:]
    try:
        desktop.setup()
        assert os.environ["NORDPDF_DATA"] == str(chosen) and "NORDPDF_STORAGE_MISSING" not in os.environ
        # drive gone (here: the path runs through a file, so it cannot be created)
        blocker = tmp_path / "unplugged"
        blocker.write_bytes(b"")
        storage.write_settings(home, {"data_dir": str(blocker / "NordPDF")})
        del os.environ["NORDPDF_DATA"]
        desktop.setup()
        assert os.environ["NORDPDF_DATA"] == str(home / "data")
        assert os.environ["NORDPDF_STORAGE_MISSING"] == str(blocker / "NordPDF")
        assert storage.read_settings(home)["data_dir"] == str(blocker / "NordPDF")  # kept for when it is back
    finally:
        for h in root.handlers[:]:
            if h not in handlers:
                root.removeHandler(h)
                h.close()
