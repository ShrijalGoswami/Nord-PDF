"""Desktop launcher: engine start-up and the native "Save As" bridge (dialog faked)."""
from __future__ import annotations

import io
import json
import urllib.request
import zipfile

import pytest

import desktop
from tests.test_core import make_doc


class FakeWindow:
    def __init__(self, target):
        self.target = target
        self.asked = None

    def create_file_dialog(self, kind, directory="", save_filename="", file_types=()):
        self.asked = save_filename
        return (str(self.target),) if self.target else None


@pytest.fixture(scope="module")
def engine():
    port = desktop.free_port(desktop.PREFERRED_PORT + 100)
    server, thread = desktop.start_server(port)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def _upload(base: str) -> str:
    boundary = "----pdfeditor"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.pdf\"\r\n"
            f"Content-Type: application/pdf\r\n\r\n").encode() + make_doc(n_pages=2) + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(base + "/api/documents", data=body, method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    return json.loads(urllib.request.urlopen(req).read())["id"]


def test_engine_health(engine):
    assert json.loads(urllib.request.urlopen(engine + "/api/health").read())["app"] == "Nord PDF"


def test_bridge_saves_export(engine, tmp_path):
    did = _upload(engine)
    bridge = desktop.Bridge(engine)
    bridge._window = FakeWindow(tmp_path / "out")  # user typed a name without extension
    r = bridge.save_download("POST", f"/api/documents/{did}/export", json.dumps({"format": "split", "every": 1}))
    assert r["filename"] == "out.zip" and bridge._window.asked == "a_split.zip"
    assert len(zipfile.ZipFile(io.BytesIO((tmp_path / "out.zip").read_bytes())).namelist()) == 2
    # custom response headers reach the page (protect -> generated owner password)
    bridge._window = FakeWindow(tmp_path / "locked.pdf")
    r = bridge.save_download("POST", f"/api/documents/{did}/export",
                             json.dumps({"format": "protected", "user_password": "x"}))
    assert "x-owner-password" in r["headers"]


def test_bridge_when_launched_with_a_file(engine, tmp_path):
    """Opening a PDF from Explorer starts the window at '/#launch=<token>'. Saving must still
    reach the API (regression: the fragment ended up in the base URL -> POST / -> 405)."""
    did = _upload(engine)
    bridge = desktop.Bridge(engine + "/#launch=abc123,def456")
    bridge._window = FakeWindow(tmp_path / "saved.pdf")
    r = bridge.save_download("POST", f"/api/documents/{did}/export", json.dumps({"format": "pdf"}))
    assert "error" not in r, r
    assert (tmp_path / "saved.pdf").read_bytes().startswith(b"%PDF")
    # only paths on the local engine, never other hosts
    assert "error" in bridge.save_download("GET", "http://example.com/x", "")


def test_bridge_cancel_and_errors(engine):
    bridge = desktop.Bridge(engine)
    bridge._window = FakeWindow(None)
    did = _upload(engine)
    assert bridge.save_download("GET", f"/api/documents/{did}/file", "") == {"cancelled": True}
    err = bridge.save_download("POST", f"/api/documents/{did}/export", json.dumps({"format": "nope"}))
    assert "Unknown export format" in err["error"]
