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
DATA_DIR = Path(os.environ.get("PDFEDITOR_DATA") or (ROOT / "data"))
SESSIONS_DIR = DATA_DIR / "sessions"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)

MAX_VERSIONS = 60  # older versions are pruned to bound disk usage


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
        meta_path = self.dir / "meta.json"
        if not meta_path.exists():
            raise WorkspaceError("Document not found (it may have been closed).", 404, "not_found")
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

    @contextmanager
    def lock(self):
        with Workspace._locks_guard:
            lk = Workspace._locks.setdefault(self.id, threading.RLock())
        with lk:
            yield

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
        while len(self.versions) > MAX_VERSIONS:
            old = self.versions.pop(0)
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
        shutil.rmtree(self.dir, ignore_errors=True)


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
