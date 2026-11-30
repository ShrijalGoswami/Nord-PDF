"""Pack the PyInstaller app folder into ONE self-extracting NordPDF.exe.

    python packaging/pack_single_exe.py <app folder> <output exe>

Layout of the result:  launcher.exe | app.zip | trailer(zip length, version id, "NORDPDF1")
The launcher (launcher.cs) is compiled with the C# compiler that ships with Windows.
"""
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAGIC = b"NORDPDF1"
CSC = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
# already-compressed formats: storing them is as small as deflating, and unpacks faster
STORE_EXT = {".zip", ".png", ".jpg", ".jpeg", ".gz", ".bz2", ".xz", ".whl", ".ico"}


def compile_launcher(out: Path) -> None:
    if not CSC.exists():
        sys.exit(f"C# compiler not found at {CSC} (.NET Framework 4.x is part of Windows 10/11)")
    cmd = [str(CSC), "/nologo", "/target:winexe", "/optimize+", "/platform:anycpu",
           f"/win32icon:{HERE / 'nordpdf.ico'}", f"/out:{out}",
           "/r:System.IO.Compression.dll", "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll",
           str(HERE / "launcher.cs")]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("launcher compile failed:\n" + r.stdout + r.stderr)


def build_zip(app_dir: Path, out: Path) -> None:
    files = sorted(p for p in app_dir.rglob("*") if p.is_file())
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
        for p in files:
            arc = p.relative_to(app_dir).as_posix()
            z.write(p, arc, compress_type=zipfile.ZIP_STORED if p.suffix.lower() in STORE_EXT else zipfile.ZIP_DEFLATED)


def main(app_dir: str, out_exe: str) -> None:
    app = Path(app_dir).resolve()
    if not (app / "NordPDF.exe").exists():
        sys.exit(f"{app} does not contain NordPDF.exe (run PyInstaller first)")
    out = Path(out_exe).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    t = time.time()
    with tempfile.TemporaryDirectory() as td:
        launcher, payload = Path(td) / "NordPDF.exe", Path(td) / "app.zip"  # name -> OriginalFilename
        compile_launcher(launcher)
        build_zip(app, payload)
        h = hashlib.sha256()
        with open(payload, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        version = h.hexdigest()[:16].encode("ascii")
        size = payload.stat().st_size
        tmp_out = out.with_suffix(".tmp")
        with open(tmp_out, "wb") as o:
            o.write(launcher.read_bytes())
            with open(payload, "rb") as f:
                shutil.copyfileobj(f, o, 1 << 20)
            o.write(struct.pack("<Q", size) + version + MAGIC)
        tmp_out.replace(out)
    print(f"wrote {out}  ({out.stat().st_size / 1e6:.0f} MB, version {version.decode()}, {time.time() - t:.0f}s)")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
