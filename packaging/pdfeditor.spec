# PyInstaller spec for PDFeditor  (build:  packaging\build_exe.bat)
# Produces the one-folder app. build_exe.bat then packs that folder into a single
# self-extracting PDFeditor.exe (packaging/pack_single_exe.py + launcher.cs), which
# unpacks once instead of on every launch like PyInstaller's own --onefile mode.
# Set PDFEDITOR_ONEFILE=1 to build PyInstaller's plain one-file variant instead.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent

datas = [(str(ROOT / "static"), "static")]
binaries = []
hiddenimports = []

# packages that load models, data files or plugins dynamically
for pkg in ("pymupdf", "fitz", "rapidocr_onnxruntime", "pdf2docx", "docx", "pyhanko", "pyhanko_certvalidator",
            "pikepdf", "webview", "pymupdf4llm"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:  # optional package missing
        print(f"[spec] skipping {pkg}: {e}")

hiddenimports += collect_submodules("uvicorn") + collect_submodules("pdfeditor")
hiddenimports += ["python_multipart", "multipart", "win32com.client", "pythoncom", "pywintypes", "clr", "tzdata"]
datas += collect_data_files("tzdata")

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "_tkinter", "pytest", "_pytest", "IPython", "matplotlib", "pandas", "scipy",
              "notebook", "jupyter", "PyQt5", "PyQt6", "PySide2", "PySide6", "gi"],
    noarchive=False,
)
# not needed at runtime: OpenCV's video codecs (39 MB) - only image functions are used
a.binaries = [b for b in a.binaries if "opencv_videoio_ffmpeg" not in b[0]]

pyz = PYZ(a.pure)
common = dict(name="PDFeditor", icon=str(ROOT / "packaging" / "pdfeditor.ico"),
              version=str(ROOT / "packaging" / "version_info.txt"),
              console=False,  # windowed app: no black console window
              upx=False)
if os.environ.get("PDFEDITOR_ONEFILE"):
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], **common)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, **common)
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="PDFeditor")
