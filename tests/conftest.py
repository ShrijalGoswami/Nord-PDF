"""Run the tests against a throw-away home and data directory (never the user's real documents/IDs)."""
import atexit
import os
import shutil
import tempfile

_tmp = tempfile.mkdtemp(prefix="pdfeditor-test-")
os.environ["NORDPDF_HOME"] = _tmp  # settings.json, log
os.environ["NORDPDF_DATA"] = os.path.join(_tmp, "data")  # must be set before pdfeditor is imported
os.environ["NORDPDF_TESTING"] = "1"  # let FastAPI's TestClient ("testserver" host) through the local-only guard
atexit.register(shutil.rmtree, _tmp, ignore_errors=True)
