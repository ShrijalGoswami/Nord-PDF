"""Nord PDF desktop launcher - the entry point of NordPDF.exe.

Starts the PDF engine (FastAPI on 127.0.0.1) in a background thread and shows the UI
in a native window (Microsoft Edge WebView2, built into Windows 10/11). Closing the
window stops everything. If WebView2 is unavailable it falls back to the default
browser and exits once the browser tab has been closed for a while.

Data lives in %LOCALAPPDATA%\\NordPDF (documents, version history, Digital IDs, log).

Usage:  NordPDF.exe [file.pdf ...]       (Windows passes the file for double-click / Open with)
Options (mostly for testing):  --no-window  --port N
"""
from __future__ import annotations

import argparse
import json
import logging
import multiprocessing
import os
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import unquote, urlsplit

APP_NAME = "Nord PDF"  # shown to people (window title, dialogs)
APP_ID = "NordPDF"     # used where spaces don't belong (folders, Windows registration)
LEGACY_ID = "PDF" + "editor"  # the app's previous name: its data is migrated once
PREFERRED_PORT = 17865  # fixed port => the window keeps its saved settings between launches
log = logging.getLogger("pdfeditor.desktop")


def is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def app_home() -> Path:
    """Settings, log, window cache. Fixed; the data folder can be moved elsewhere (see storage.py)."""
    if os.environ.get("NORDPDF_HOME"):
        return Path(os.environ["NORDPDF_HOME"])
    if os.environ.get("NORDPDF_DATA"):
        return Path(os.environ["NORDPDF_DATA"]).parent
    if is_frozen():
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_ID
    return Path(__file__).resolve().parent


def migrate_legacy_data(home: Path) -> None:
    """Copy documents and Digital IDs from the app's previous name (first run only)."""
    if not is_frozen() or os.environ.get("NORDPDF_DATA") or (home / "data").exists():
        return
    old = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / LEGACY_ID / "data"
    if old.is_dir():
        import shutil
        try:
            shutil.copytree(old, home / "data")
        except Exception:
            pass  # never block start-up; the old folder stays untouched either way


def setup() -> Path:
    home = app_home()
    os.environ["NORDPDF_HOME"] = str(home)
    if not os.environ.get("NORDPDF_DATA"):  # (set = developer/test override)
        from pdfeditor.storage import read_settings, resolve_data_dir
        if not read_settings(home).get("data_dir"):
            migrate_legacy_data(home)
        data, unavailable = resolve_data_dir(home)  # the folder chosen under Storage, or the default
        os.environ["NORDPDF_DATA"] = str(data)
        if unavailable:
            os.environ["NORDPDF_STORAGE_MISSING"] = unavailable
    Path(os.environ["NORDPDF_DATA"]).mkdir(parents=True, exist_ok=True)
    logfile = home / "nordpdf.log"
    try:  # keep the log small: start a fresh one past 2 MB (the previous one is kept as .old)
        if logfile.stat().st_size > LOG_LIMIT:
            logfile.replace(logfile.with_name(logfile.name + ".old"))
    except OSError:
        pass  # no log yet, or another Nord PDF has it open
    # A windowed .exe has no console: stdout/stderr are None and libraries that print would crash.
    if sys.stdout is None or sys.stderr is None:
        stream = open(logfile, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.FileHandler(logfile, encoding="utf-8")])
    if os.environ.get("NORDPDF_STORAGE_MISSING"):
        log.warning("storage folder %s is not available; using %s for now",
                    os.environ["NORDPDF_STORAGE_MISSING"], os.environ["NORDPDF_DATA"])
    return home


LOG_LIMIT = 2 * 1024 * 1024
WEBVIEW_CACHE_LIMIT = 150 * 1024 * 1024


def _tree_size(p: Path) -> int:
    total = 0
    for root, _dirs, names in os.walk(p):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(root, n))
            except OSError:
                pass
    return total


def clear_webview_cache(storage: Path, wait: float = 0.0) -> int:
    """Delete the window's HTTP cache: the rendered page images and thumbnails of the documents
    that were viewed. It only matters while a document is open, so it is cleared when the app
    closes. Kept, because they make the next start fast: compiled JavaScript ("Code Cache") and
    GPU shaders; and Local Storage (settings, saved signature), which is not a cache.

    Right after the window closes its browser process may still hold the files for a moment, so
    this retries for up to `wait` seconds. Anything left over is removed at the next start, before
    the window opens. Returns the bytes freed."""
    import shutil

    default = storage / "EBWebView" / "Default"
    freed = 0
    for old in default.glob("Cache.old-*"):  # left by an earlier attempt
        freed += _tree_size(old)
        shutil.rmtree(old, ignore_errors=True)
    cache = default / "Cache"
    if not cache.is_dir():
        return freed
    # Rename first: Windows refuses while any file inside is still open, so a successful rename
    # means the cache is no longer in use, and a new window can start with a fresh one meanwhile.
    trash = default / f"Cache.old-{os.getpid()}"
    deadline = time.monotonic() + wait
    while True:
        try:
            cache.rename(trash)
            break
        except OSError:
            if time.monotonic() >= deadline:
                log.info("window cache still in use; it is cleared at the next start")
                return freed
            time.sleep(0.1)
    freed += _tree_size(trash)
    shutil.rmtree(trash, ignore_errors=True)
    return freed


def trim_webview_cache(storage: Path, limit: int = WEBVIEW_CACHE_LIMIT) -> None:
    """At start, before the window opens: clear what is left of the HTTP cache (normally already
    done when the app closed), and the caches kept for a fast start if they ever grow past `limit`
    (they refill on demand). Local Storage is not touched."""
    freed = clear_webview_cache(storage)
    base = storage / "EBWebView"
    kept = [base / "Default" / "Code Cache", base / "Default" / "GPUCache", base / "GrShaderCache"]
    size = sum(_tree_size(c) for c in kept if c.is_dir())
    if size > limit:
        import shutil
        for c in kept:
            shutil.rmtree(c, ignore_errors=True)
        freed += size
    if freed:
        log.info("cleared %.1f MB of window cache", freed / 2 ** 20)


def housekeeping() -> None:
    """Background clean-up at start: old documents and undo history (see workspace.py limits)."""
    try:
        from pdfeditor import workspace
        r = workspace.cleanup()
        if r.get("removed") or r.get("compacted"):
            log.info("housekeeping: removed %s and compacted %s old document(s); documents now use %.1f MB",
                     r["removed"], r["compacted"], r["bytes"] / 2 ** 20)
    except Exception:
        log.warning("housekeeping failed", exc_info=True)


def free_port(preferred: int) -> int:
    for port in [preferred, *range(preferred + 1, preferred + 25)]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(port: int):
    import uvicorn

    from pdfeditor.app import app

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, log_level="warning",
                            access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="pdf-engine", daemon=True)
    thread.start()
    deadline = time.time() + 60
    while not server.started:
        if not thread.is_alive() or time.time() > deadline:
            raise RuntimeError("The PDF engine failed to start; see nordpdf.log")
        time.sleep(0.05)
    return server, thread


def downloads_dir() -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as k:
            return winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
    except Exception:
        return str(Path.home() / "Downloads")


class Bridge:
    """Methods callable from the page as window.pywebview.api.<name>(...)."""

    def __init__(self, base_url: str):
        # Only scheme://host:port. The window URL can carry '#launch=<tokens>' (opened from
        # a PDF); appending API paths to that sent every save to POST / -> 405.
        parts = urlsplit(base_url)
        self._base = f"{parts.scheme}://{parts.netloc}"
        self._window = None
        self._http = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never proxy localhost

    def save_download(self, method: str, url: str, body: str = ""):
        """Fetch a file from the local engine, ask where to save it (native dialog), write it."""
        import webview

        if not url.startswith("/") or url.startswith("//"):
            return {"error": "Only files from Nord PDF itself can be saved."}
        try:
            req = urllib.request.Request(self._base + url, method=method or "GET",
                                         data=body.encode("utf-8") if body else None,
                                         headers={"Content-Type": "application/json"} if body else {})
            with self._http.open(req, timeout=3600) as resp:
                data = resp.read()
                headers = {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as e:
            try:
                info = json.loads(e.read())
                return {"error": info.get("error") or info.get("detail") or str(e)}
            except Exception:
                return {"error": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}"}
        name = "download"
        cd = headers.get("content-disposition", "")
        if "filename*=UTF-8''" in cd:
            name = unquote(cd.split("filename*=UTF-8''", 1)[1].split(";")[0])
        ext = Path(name).suffix.lstrip(".") or "*"
        chosen = self._window.create_file_dialog(
            webview.FileDialog.SAVE, directory=downloads_dir(), save_filename=name,
            file_types=(f"{ext.upper()} file (*.{ext})", "All files (*.*)"))
        if not chosen:
            return {"cancelled": True}
        path = Path(chosen if isinstance(chosen, str) else chosen[0])
        if ext != "*" and not path.suffix:
            path = path.with_suffix("." + ext)
        path.write_bytes(data)
        return {"filename": path.name, "path": str(path),
                "headers": {k: v for k, v in headers.items() if k.startswith("x-")}}

    def choose_folder(self, start: str = ""):
        """Native "Select folder" dialog (Storage location). Returns the path or None."""
        import webview

        chosen = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=start or "")
        if not chosen:
            return None
        return chosen if isinstance(chosen, str) else chosen[0]

    def open_default_apps(self):
        """Windows Settings page where the user can make Nord PDF the default PDF app
        (Windows only lets the user change defaults, not apps themselves)."""
        try:
            os.startfile("ms-settings:defaultapps?registeredAppUser=NordPDF")  # noqa: S606
        except OSError:
            os.startfile("ms-settings:defaultapps")  # noqa: S606
        return True


def run_window(url: str, home: Path) -> None:
    import webview

    webview.settings["ALLOW_DOWNLOADS"] = True  # safety net; normal saves go through Bridge
    bridge = Bridge(url)
    width, height, maximized = 1440, 920, False
    try:  # fit the screen: open maximized when it is smaller than the preferred size
        screen = webview.screens[0]
        if screen.width < width + 80 or screen.height < height + 120:
            maximized = True
            width, height = min(width, screen.width), min(height, screen.height - 80)
    except Exception:
        log.warning("could not read the screen size", exc_info=True)
    window = webview.create_window(
        APP_NAME, url, js_api=bridge, width=width, height=height, min_size=(980, 640), maximized=maximized,
        background_color="#15171c", text_select=True, zoomable=False)
    bridge._window = window

    from pdfeditor.app import INSTANCE

    def on_open(tokens: list[str]) -> None:  # files forwarded by a second NordPDF.exe
        def work():
            bring_to_front()
            if tokens:  # fire-and-forget: opening may show a password prompt
                window.evaluate_js(
                    f"setTimeout(() => window.NordPDFLaunch && window.NordPDFLaunch({json.dumps(tokens)}), 0); true")
        threading.Thread(target=work, daemon=True).start()

    INSTANCE["on_open"] = on_open
    try:
        trim_webview_cache(home / "webview")
    except Exception:
        log.warning("could not trim the window cache", exc_info=True)
    webview.start(gui="edgechromium", private_mode=False, storage_path=str(home / "webview"),
                  debug=bool(os.environ.get("NORDPDF_DEBUG")))


def run_browser(url: str) -> None:
    """Fallback without WebView2: use the default browser, exit when its tab is gone."""
    from pdfeditor.app import LAST_PING

    webbrowser.open(url)
    started = time.time()
    while True:
        time.sleep(5)
        last = LAST_PING["t"]
        if (last and time.time() - last > 90) or (not last and time.time() - started > 180):
            return


# ------------------------------------------------------------------ single instance
# The first Nord PDF writes instance.json {port, token}. When another PDF is double-clicked
# while it runs, the new process hands the path to the running window and exits.
def instance_file(home: Path) -> Path:
    return home / "instance.json"


def forward_to_running(home: Path, paths: list[str]) -> bool:
    """True if a running Nord PDF accepted the files (this process should then exit)."""
    try:
        info = json.loads(instance_file(home).read_text("utf-8"))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(f"http://127.0.0.1:{info['port']}/api/instance/open", method="POST",
                                     data=json.dumps({"paths": paths}).encode(),
                                     headers={"Content-Type": "application/json", "X-Instance-Token": info["token"]})
        try:  # let the running instance take the foreground (we were started by the user's click)
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
        except Exception:
            pass
        with opener.open(req, timeout=5) as r:
            return r.status == 200
    except Exception:
        return False


def write_instance(home: Path, port: int, token: str) -> None:
    instance_file(home).write_text(json.dumps({"port": port, "token": token, "pid": os.getpid()}), "utf-8")


def clear_instance(home: Path) -> None:
    try:
        if json.loads(instance_file(home).read_text("utf-8")).get("pid") == os.getpid():
            instance_file(home).unlink()
    except Exception:
        pass


def bring_to_front() -> None:
    """Restore and focus this process's main window (Windows)."""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid() and user32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(64)
                user32.GetWindowTextW(hwnd, buf, 64)
                if buf.value == APP_NAME:
                    found.append(hwnd)
            return True

        user32.EnumWindows(cb, 0)
        for hwnd in found[:1]:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
    except Exception:
        log.warning("could not bring the window to the front", exc_info=True)


def main() -> None:
    multiprocessing.freeze_support()
    ap = argparse.ArgumentParser(prog=APP_NAME)
    ap.add_argument("files", nargs="*", help="PDF or other files to open")
    ap.add_argument("--no-window", action="store_true", help="run only the engine (testing)")
    ap.add_argument("--port", type=int, default=0)
    args = ap.parse_args()

    home = setup()
    files = [str(Path(f).resolve()) for f in args.files if Path(f).is_file()]
    if not args.no_window and forward_to_running(home, files):
        log.info("handed %d file(s) to the running Nord PDF", len(files))
        return
    port = args.port or free_port(PREFERRED_PORT)
    url = f"http://127.0.0.1:{port}/"
    log.info("starting %s on %s (data: %s)", APP_NAME, url, os.environ["NORDPDF_DATA"])
    try:
        server, thread = start_server(port)
    except Exception:
        log.exception("engine failed to start")
        _error_box("Nord PDF could not start its PDF engine.\n\nDetails are in:\n" + str(home / "nordpdf.log"))
        return
    from pdfeditor.app import INSTANCE, register_launch_file

    threading.Thread(target=housekeeping, name="housekeeping", daemon=True).start()
    tokens = [register_launch_file(f) for f in files]
    if tokens:
        url += "#launch=" + ",".join(tokens)
    try:
        if args.no_window:
            print(url, flush=True)
            thread.join()
        else:
            INSTANCE["token"] = secrets.token_urlsafe(24)
            write_instance(home, port, INSTANCE["token"])
            try:
                run_window(url, home)
            except Exception:
                log.exception("native window unavailable, falling back to the browser")
                run_browser(url)
    except KeyboardInterrupt:
        pass
    finally:
        clear_instance(home)  # first: a PDF opened from now on starts a new Nord PDF
        server.should_exit = True
        thread.join(timeout=5)
        if not args.no_window:
            try:
                freed = clear_webview_cache(home / "webview", wait=5)
                if freed:
                    log.info("cleared %.1f MB of window cache", freed / 2 ** 20)
            except Exception:
                log.warning("could not clear the window cache", exc_info=True)
        log.info("stopped")


def _error_box(message: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x10)
    except Exception:
        print(message, file=sys.stderr)


if __name__ == "__main__":
    main()
