"""Document workspaces with version history.

Every operation on a document produces a *new immutable file* (v0.pdf, v1.pdf, ...).
That gives undo/redo for free and keeps rendering caches trivially correct (a path
never changes content).

How a version is written matters for digital signatures:

* normal documents  -> full rewrite with garbage collection (compact, no leftovers)
* signed documents  -> incremental update appended to the previous bytes, exactly
                       like Acrobat, so existing signatures stay cryptographically intact
* redaction/sanitize -> always a full rewrite, otherwise the removed content would
                       survive in an earlier revision inside the file
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("NORDPDF_DATA") or (ROOT / "data"))
SESSIONS_DIR = DATA_DIR / "sessions"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------- disk limits
# Every edit keeps a full copy of the file (that is what makes undo instant), so without limits the
# data folder would only grow. These limits apply to Nord PDF's own working copies; the user's
# original files are never touched.
MAX_VERSIONS = 60                     # undo steps kept per document
DOC_HISTORY_BUDGET = 300 * 1024 ** 2  # undo copies of one document (at least one undo step is kept)
KEEP_DOCS = 10                        # documents kept for "Continue editing" (the home screen lists 8)
MAX_IDLE_DAYS = 30                    # documents not opened for this long are removed
STORAGE_BUDGET = 1024 ** 3            # all documents together, undo history included


class WorkspaceError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "error"):
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass
class Version:
    file: str
    label: str
    created: float = field(default_factory=time.time)


class Workspace:
    _locks: dict[str, threading.RLock] = {}
    _locks_guard = threading.Lock()

    def __init__(self, doc_id: str):
        self.id = doc_id
        self.dir = SESSIONS_DIR / doc_id
        self._load()

    def _load(self) -> None:
        meta_path = self.dir / "meta.json"
        if not meta_path.exists():
            raise WorkspaceError("Document not found (it may have been removed).", 404, "not_found")
        meta = json.loads(meta_path.read_text("utf-8"))
        self.filename: str = meta["filename"]
        self.versions = [Version(**v) for v in meta["versions"]]
        self.current: int = meta["current"]
        self.counter: int = meta.get("counter", len(self.versions))

    # ---------------------------------------------------------------- creation
    @classmethod
    def create(cls, filename: str, pdf_bytes: bytes, label: str = "Opened") -> "Workspace":
        doc_id = uuid.uuid4().hex[:12]
        d = SESSIONS_DIR / doc_id
        d.mkdir(parents=True)
        (d / "v0.pdf").write_bytes(pdf_bytes)
        meta = {"filename": filename, "versions": [Version("v0.pdf", label).__dict__], "current": 0, "counter": 1}
        (d / "meta.json").write_text(json.dumps(meta), "utf-8")
        try:
            cleanup(protect={doc_id})
        except Exception:  # housekeeping must never stop a document from opening
            pass
        return cls(doc_id)

    @classmethod
    def create_from_doc(cls, filename: str, doc: pymupdf.Document, label: str) -> "Workspace":
        data = doc.tobytes(garbage=3, deflate=True)
        return cls.create(filename, data, label)

    # ---------------------------------------------------------------- state
    def _save_meta(self) -> None:
        meta = {
            "filename": self.filename,
            "versions": [v.__dict__ for v in self.versions],
            "current": self.current,
            "counter": self.counter,
        }
        tmp = self.dir / "meta.json.tmp"
        tmp.write_text(json.dumps(meta), "utf-8")
        tmp.replace(self.dir / "meta.json")

    @property
    def path(self) -> Path:
        return self.dir / self.versions[self.current].file

    @property
    def version_key(self) -> str:
        """Changes whenever the visible document changes (used for cache-busting)."""
        return self.versions[self.current].file.removesuffix(".pdf")

    @classmethod
    def _lock_for(cls, doc_id: str) -> threading.RLock:
        with cls._locks_guard:
            return cls._locks.setdefault(doc_id, threading.RLock())

    @contextmanager
    def lock(self):
        with Workspace._lock_for(self.id):
            yield

    def touch(self) -> None:
        """Mark as used now: housekeeping removes the least recently used documents first."""
        try:
            os.utime(self.dir / "meta.json")
        except OSError:
            pass

    def history(self) -> list[dict]:
        return [
            {"index": i, "label": v.label, "time": v.created, "current": i == self.current}
            for i, v in enumerate(self.versions)
        ]

    # ---------------------------------------------------------------- versions
    def _next_path(self) -> Path:
        name = f"v{self.counter}.pdf"
        self.counter += 1
        return self.dir / name

    def _push(self, path: Path, label: str) -> None:
        # Drop the redo branch, then append.
        for v in self.versions[self.current + 1:]:
            (self.dir / v.file).unlink(missing_ok=True)
        self.versions = self.versions[: self.current + 1]
        self.versions.append(Version(path.name, label))
        self.current = len(self.versions) - 1
        # forget the oldest undo steps beyond the limits, always keeping at least one undo step
        sizes = [_file_size(self.dir / v.file) for v in self.versions]
        while len(self.versions) > 2 and (len(self.versions) > MAX_VERSIONS or sum(sizes) > DOC_HISTORY_BUDGET):
            old = self.versions.pop(0)
            sizes.pop(0)
            (self.dir / old.file).unlink(missing_ok=True)
            self.current -= 1
        self._save_meta()

    def push_bytes(self, data: bytes, label: str) -> None:
        with self.lock():
            p = self._next_path()
            p.write_bytes(data)
            self._push(p, label)

    def push_file(self, produce: Callable[[Path, Path], None], label: str) -> None:
        """produce(src_path, dst_path) writes a new PDF; used by non-PyMuPDF tools (pikepdf, pyHanko)."""
        with self.lock():
            dst = self._next_path()
            try:
                produce(self.path, dst)
            except Exception:
                dst.unlink(missing_ok=True)
                raise
            self._push(dst, label)

    def apply(self, label: str, fn: Callable[[pymupdf.Document], object], *, mode: str = "auto",
              allow_signed: bool = True):
        """Open the current version, let ``fn`` mutate it, save as a new version.

        mode: "auto"  -> incremental if the document carries signatures, else full rewrite
              "full"  -> always full rewrite (redaction, optimize)
        Returns whatever ``fn`` returned.
        """
        with self.lock():
            src = self.path
            dst = self._next_path()
            signed = is_signed_file(src)
            if signed and not allow_signed:
                raise WorkspaceError(
                    "This document is digitally signed. This operation rewrites the whole file and "
                    "would invalidate the signatures. Pass force=true to do it anyway.",
                    409, "signed_document")
            incremental = signed and mode == "auto"
            if incremental:
                shutil.copyfile(src, dst)
                doc = pymupdf.open(dst)
            else:
                doc = pymupdf.open(src)
            try:
                result = fn(doc)
                if incremental and doc.can_save_incrementally():
                    doc.saveIncr()
                else:
                    if incremental:  # could not append; fall back to a rewrite
                        doc_bytes = doc.tobytes(garbage=3, deflate=True)
                        doc.close()
                        dst.write_bytes(doc_bytes)
                    else:
                        doc.save(dst, garbage=3, deflate=True)
            except Exception:
                doc.close()
                dst.unlink(missing_ok=True)
                raise
            if not doc.is_closed:
                doc.close()
            self._push(dst, label)
            return result

    def undo(self) -> None:
        with self.lock():
            if self.current == 0:
                raise WorkspaceError("Nothing to undo.")
            self.current -= 1
            self._save_meta()

    def redo(self) -> None:
        with self.lock():
            if self.current >= len(self.versions) - 1:
                raise WorkspaceError("Nothing to redo.")
            self.current += 1
            self._save_meta()

    def goto(self, index: int) -> None:
        with self.lock():
            if not 0 <= index < len(self.versions):
                raise WorkspaceError("No such version.")
            self.current = index
            self._save_meta()

    def rename(self, filename: str) -> None:
        self.filename = filename
        self._save_meta()

    def close(self) -> None:
        with self.lock():
            shutil.rmtree(self.dir, ignore_errors=True)

    def compact(self) -> int:
        """Forget the undo history (keep only the current version) and any stray files.
        Returns the bytes freed. Does not count as using the document."""
        with self.lock():
            self._load()  # another request may have changed it
            meta = self.dir / "meta.json"
            used = meta.stat().st_mtime
            keep = {self.versions[self.current].file, "meta.json"}
            freed = 0
            for f in self.dir.iterdir():
                if f.name not in keep and f.is_file():
                    freed += _file_size(f)
                    f.unlink(missing_ok=True)
            self.versions = [self.versions[self.current]]
            self.current = 0
            self._save_meta()
            os.utime(meta, (used, used))
            return freed


# ---------------------------------------------------------------- housekeeping
_cleanup_guard = threading.Lock()


def _file_size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def _dir_size(d: Path) -> int:
    return sum(_file_size(f) for f in d.iterdir()) if d.is_dir() else 0


def _remove(d: Path) -> None:
    with Workspace._lock_for(d.name):
        shutil.rmtree(d, ignore_errors=True)


def _documents() -> list[tuple[float, Path]]:
    """(last used, folder) of every stored document, most recently used first."""
    docs = []
    for d in SESSIONS_DIR.iterdir():
        if not d.is_dir():
            continue
        try:
            docs.append((os.stat(d / "meta.json").st_mtime, d))
        except OSError:  # unfinished or damaged folder
            try:
                if time.time() - d.stat().st_mtime > 3600:
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass
    docs.sort(key=lambda x: x[0], reverse=True)
    return docs


def cleanup(protect: set[str] | frozenset[str] = frozenset()) -> dict:
    """Keep the data folder bounded (see the limits at the top). Runs when the app starts and
    whenever a document is opened. The most recently used document and `protect` are never touched."""
    if not _cleanup_guard.acquire(blocking=False):
        return {"skipped": True}
    try:
        now = time.time()
        docs = _documents()
        safe = set(protect) | ({docs[0][1].name} if docs else set())
        removed = compacted = 0
        kept: list[Path] = []
        for i, (used, d) in enumerate(docs):
            if d.name not in safe and (i >= KEEP_DOCS or now - used > MAX_IDLE_DAYS * 86400):
                _remove(d)
                removed += 1
            else:
                kept.append(d)
        total = sum(_dir_size(d) for d in kept)
        # still too big: forget the undo history of the least recently used first, then remove them
        for d in reversed(kept):
            if total <= STORAGE_BUDGET:
                break
            if d.name not in safe:
                try:
                    total -= Workspace(d.name).compact()
                    compacted += 1
                except (WorkspaceError, OSError, ValueError, KeyError):
                    pass
        for d in reversed(kept):
            if total <= STORAGE_BUDGET:
                break
            if d.name not in safe:
                total -= _dir_size(d)
                _remove(d)
                removed += 1
        return {"removed": removed, "compacted": compacted, "bytes": total}
    finally:
        _cleanup_guard.release()


def recent_documents(limit: int = 8) -> dict:
    """The documents shown under "Continue editing", plus the space all documents use."""
    items = []
    total = 0
    for used, d in _documents():
        size = _dir_size(d)
        total += size
        if len(items) >= limit:
            continue
        try:
            meta = json.loads((d / "meta.json").read_text("utf-8"))
            current = d / meta["versions"][meta["current"]]["file"]
        except (OSError, ValueError, KeyError, IndexError):
            continue
        try:
            with pymupdf.open(current) as doc:
                pages = doc.page_count
        except Exception:  # noqa: BLE001
            pages = None
        items.append({"id": d.name, "filename": meta["filename"], "pages": pages, "time": used,
                      "bytes": size, "versions": len(meta["versions"])})
    return {"documents": items, "total_bytes": total}


def remove_all() -> int:
    docs = _documents()
    for _, d in docs:
        _remove(d)
    return len(docs)


def is_signed_file(path: Path | str) -> bool:
    with pymupdf.open(path) as doc:
        return is_signed(doc)


def is_signed(doc: pymupdf.Document) -> bool:
    """True if the document contains at least one *filled* signature field."""
    if doc.get_sigflags() <= 0:
        return False
    for page in doc:
        for w in page.widgets(types=[pymupdf.PDF_WIDGET_TYPE_SIGNATURE]):
            if doc.xref_get_key(w.xref, "V")[0] != "null":
                return True
    return False


def open_workspace(doc_id: str) -> Workspace:
    if not doc_id.isalnum():
        raise WorkspaceError("Invalid document id.", 400)
    return Workspace(doc_id)
