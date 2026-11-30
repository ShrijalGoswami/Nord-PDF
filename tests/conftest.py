"""Run the tests against a throw-away data directory (never the user's real documents/IDs)."""
import atexit
import os
import shutil
import tempfile

_tmp = tempfile.mkdtemp(prefix="pdfeditor-test-")
os.environ["PDFEDITOR_DATA"] = _tmp  # must be set before pdfeditor is imported
os.environ["PDFEDITOR_TESTING"] = "1"  # let FastAPI's TestClient ("testserver" host) through the local-only guard
atexit.register(shutil.rmtree, _tmp, ignore_errors=True)
