"""Start PDFeditor:  python run.py  [--port 8765] [--no-browser] [--host 127.0.0.1]"""
import argparse
import threading
import webbrowser

import uvicorn


def main() -> None:
    ap = argparse.ArgumentParser(description="PDFeditor - local PDF editing studio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    url = f"http://{args.host}:{args.port}/"
    if args.host not in ("127.0.0.1", "localhost"):
        import os
        os.environ["PDFEDITOR_ALLOW_REMOTE"] = "1"  # LAN mode: no local-only host/origin guard
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    print(f"PDFeditor running at {url}  (Ctrl+C to stop)")
    uvicorn.run("pdfeditor.app:app", host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
