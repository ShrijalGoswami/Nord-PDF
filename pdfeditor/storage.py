"""Where Nord PDF keeps its data, and moving it to another folder (home screen -> Storage).

The data folder holds the working copies of documents (with their undo history) and the Digital
IDs. It can live anywhere, e.g. E:\\NordPDF. The choice is saved in settings.json in the app's home
folder (%LOCALAPPDATA%\\NordPDF), which itself never moves; the log, the window cache and the
unpacked app stay there too.

This module must not import workspace at module level: desktop.setup() uses it to decide the data
folder *before* the engine (and workspace.DATA_DIR) is loaded.
"""
from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path

SETTINGS_NAME = "settings.json"
SUBFOLDER = "Nord PDF"   # used when the chosen folder already contains other files
OUR_DIRS = ("sessions", "ids")


class StorageError(ValueError):
    pass


# ------------------------------------------------------------------ settings
def home() -> Path:
    if os.environ.get("NORDPDF_HOME"):
        return Path(os.environ["NORDPDF_HOME"])
    from .workspace import DATA_DIR
    return DATA_DIR.parent


def default_data_dir(home_dir: Path | None = None) -> Path:
    return (home_dir or home()) / "data"


def read_settings(home_dir: Path) -> dict:
    try:
        data = json.loads((home_dir / SETTINGS_NAME).read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_settings(home_dir: Path, settings: dict) -> None:
    home_dir.mkdir(parents=True, exist_ok=True)
    tmp = home_dir / (SETTINGS_NAME + ".tmp")
    tmp.write_text(json.dumps(settings, indent=2), "utf-8")
    tmp.replace(home_dir / SETTINGS_NAME)


def _writable(p: Path) -> bool:
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / f".nordpdf-write-test-{uuid.uuid4().hex[:8]}"
        probe.write_bytes(b"ok")
        probe.unlink()
        return True
    except OSError:
        return False


def _can_create(p: Path) -> bool:
    """Like _writable, but leaves no trace: folders it had to create are removed again."""
    missing = []
    q = p
    while not q.exists() and q.parent != q:
        missing.append(q)
        q = q.parent
    try:
        return _writable(p)
    finally:
        for d in missing:  # deepest first
            try:
                d.rmdir()
            except OSError:
                pass


def resolve_data_dir(home_dir: Path) -> tuple[Path, str | None]:
    """At start-up: (data folder to use, the chosen folder if it is unavailable, else None).
    An unavailable choice (drive unplugged, letter changed) falls back to the default for this run
    but stays saved, so it is used again once the drive is back."""
    chosen = read_settings(home_dir).get("data_dir")
    if chosen:
        p = Path(chosen)
        if _writable(p):
            return p, None
        return default_data_dir(home_dir), chosen
    return default_data_dir(home_dir), None


# ------------------------------------------------------------------ info
def _tree_size(p: Path) -> tuple[int, int]:
    """(bytes, files) under p."""
    total = files = 0
    for root, _dirs, names in os.walk(p):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(root, n))
                files += 1
            except OSError:
                pass
    return total, files


def _data_size(data: Path) -> tuple[int, int]:
    b = f = 0
    for d in OUR_DIRS:
        db, df = _tree_size(data / d)
        b, f = b + db, f + df
    return b, f


def _same(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _inside(child: Path, parent: Path) -> bool:
    c, p = os.path.normcase(os.path.abspath(child)), os.path.normcase(os.path.abspath(parent))
    return c != p and c.startswith(p.rstrip("\\/") + os.sep)


def info() -> dict:
    from . import workspace
    cur = workspace.DATA_DIR
    default = default_data_dir()
    size, _ = _data_size(cur)
    try:
        free = shutil.disk_usage(cur).free
    except OSError:
        free = None
    return {"path": str(cur), "default_path": str(default), "is_default": _same(cur, default),
            "bytes": size, "free_bytes": free, "unavailable": os.environ.get("NORDPDF_STORAGE_MISSING") or None}


# ------------------------------------------------------------------ moving
def target_for(chosen: Path) -> Path:
    """The chosen folder itself if it is empty, new, or already holds Nord PDF data;
    otherwise a 'Nord PDF' subfolder, so e.g. choosing E:\\ does not scatter folders over the drive."""
    if not chosen.exists():
        return chosen
    entries = [e.name for e in chosen.iterdir()]
    if not entries or any(n in OUR_DIRS for n in entries):
        return chosen
    return chosen / SUBFOLDER


def plan(path: str | None) -> dict:
    """Validate a move without doing it: where the data would go and how much is moved."""
    from . import workspace
    src = workspace.DATA_DIR
    h = home()
    if path in (None, ""):
        dst = default_data_dir(h)
    else:
        chosen = Path(os.path.expandvars(os.path.expanduser(str(path).strip().strip('"'))))
        if not chosen.is_absolute() or not chosen.drive:
            raise StorageError("Choose a full folder path, for example E:\\NordPDF.")
        dst = target_for(chosen)
    if _same(dst, src):
        raise StorageError("Your documents are already stored there.")
    if _inside(dst, src) or _inside(src, dst):
        raise StorageError("Choose a folder outside the current storage folder.")
    if _inside(dst, h) and not _same(dst, default_data_dir(h)):
        raise StorageError("That folder belongs to the Nord PDF app itself. Choose another folder.")
    if not _can_create(dst):
        raise StorageError(f"Nord PDF cannot write to {dst}. Choose another folder.")
    size, files = _data_size(src)
    probe = dst
    while not probe.exists() and probe.parent != probe:  # the target may not exist yet
        probe = probe.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        free = None
    if free is not None and free < size + 50 * 1024 * 1024:
        raise StorageError(f"Not enough free space on that drive ({free // 2**20} MB free, "
                           f"{size // 2**20 + 50} MB needed).")
    return {"from": str(src), "to": str(dst), "bytes": size, "files": files, "free_bytes": free,
            "is_default": _same(dst, default_data_dir(h))}


def move(path: str | None) -> dict:
    """Copy the data to the new folder, verify it, switch over, then delete the old copy.
    The user's original files are never involved. Returns info() plus what was moved."""
    from . import workspace
    from .core import sign

    p = plan(path)
    src, dst = Path(p["from"]), Path(p["to"])
    with workspace._cleanup_guard:  # no housekeeping during the move
        docs = sorted(d.name for d in (src / "sessions").iterdir() if d.is_dir()) if (src / "sessions").is_dir() else []
        locks = [workspace.Workspace._lock_for(i) for i in docs]
        for lk in locks:  # no edits during the move
            lk.acquire()
        try:
            for name in OUR_DIRS:
                if (src / name).is_dir():
                    shutil.copytree(src / name, dst / name, dirs_exist_ok=True)
            for name in OUR_DIRS:  # verify every file arrived
                for root, _d, files in os.walk(src / name):
                    for f in files:
                        a = Path(root) / f
                        b = dst / a.relative_to(src)
                        if not b.is_file() or b.stat().st_size != a.stat().st_size:
                            raise StorageError(f"Copying to {dst} failed ({a.name}). Nothing was changed.")
            settings = read_settings(home())
            if p["is_default"]:
                settings.pop("data_dir", None)
            else:
                settings["data_dir"] = str(dst)
            write_settings(home(), settings)
            # switch over (all of these are read at the moment they are used)
            (dst / "sessions").mkdir(parents=True, exist_ok=True)
            (dst / "ids").mkdir(parents=True, exist_ok=True)
            workspace.DATA_DIR = dst
            workspace.SESSIONS_DIR = dst / "sessions"
            sign.IDS_DIR = dst / "ids"
            os.environ["NORDPDF_DATA"] = str(dst)
            os.environ.pop("NORDPDF_STORAGE_MISSING", None)
        finally:
            for lk in reversed(locks):
                lk.release()
    # remove the old copy: only Nord PDF's own folders, never anything else that was in there
    for name in OUR_DIRS:
        shutil.rmtree(src / name, ignore_errors=True)
    try:
        src.rmdir()  # only if now empty
    except OSError:
        pass
    return {**info(), "moved_bytes": p["bytes"], "moved_files": p["files"]}
