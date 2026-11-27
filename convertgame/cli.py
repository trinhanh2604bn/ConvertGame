"""Command line: `convertgame run game.apk -o workspace/mygame`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles (cp1258…) can't print Vietnamese/arrows
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    from .envfile import load_env
    loaded = load_env()  # API keys etc. from .env (never printed)
    if loaded:
        print(f"Đã nạp .env: {', '.join(loaded)}")
    p = argparse.ArgumentParser(prog="convertgame", description="Extract assets from APKs of games you own.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="full pipeline")
    r.add_argument("input", help=".apk / .xapk / .apks / .apkm / .obb")
    r.add_argument("-o", "--out", help="workspace dir (default: workspace/<input name>)")
    r.add_argument("--keep-extracted", action="store_true", help="keep the raw unpacked tree")
    r.add_argument("--zip", action="store_true", help="also zip the workspace")
    r.add_argument("--no-assetripper", action="store_true", help="skip Unity project rebuild")

    s = sub.add_parser("scan", help="ingest + fingerprint only")
    s.add_argument("input")
    s.add_argument("-o", "--out")

    u = sub.add_parser("ui", help="open the web interface")
    u.add_argument("--host", default="127.0.0.1")
    u.add_argument("--port", type=int, default=7860)
    u.add_argument("--workspace", default="workspace")
    u.add_argument("--no-browser", action="store_true")

    args = p.parse_args(argv)
    if args.cmd == "ui":
        import threading
        import webbrowser

        import uvicorn

        from .server import create_app
        url = f"http://{args.host}:{args.port}"
        if _port_busy(args.host, args.port):
            if _is_convertgame(url):
                print(f"ConvertGame đã đang chạy ở {url} (cửa sổ terminal khác).\n"
                      f"  • Muốn dùng bản đó: mở {url}\n"
                      f"  • Muốn chạy bản mới (vừa sửa code/.env): tắt bản cũ bằng Ctrl+C trong terminal của nó, "
                      f"rồi chạy lại lệnh này")
            else:
                print(f"Cổng {args.port} đang bị chương trình khác dùng. Chạy với cổng khác, ví dụ:\n"
                      f"  uv run convertgame ui --port {args.port + 1}")
            return 1
        print(f"ConvertGame UI → {url}  (Ctrl+C để tắt)")
        if not args.no_browser:
            threading.Timer(1.2, lambda: webbrowser.open(url)).start()
        uvicorn.run(create_app(args.workspace, public_url=url), host=args.host, port=args.port, log_level="warning")
        return 0

    src = Path(args.input)
    if not src.exists():
        print(f"not found: {src}", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else Path("workspace") / src.stem

    if args.cmd == "scan":
        from .fingerprint import fingerprint, save
        from .ingest import ingest
        ing = ingest(src, out)
        fp = fingerprint(ing.root)
        save(fp, out)
        print(json.dumps(fp.to_dict(), indent=2))
        return 0

    from .pipeline import run
    run(src, out, keep_extracted=args.keep_extracted, make_zip=args.zip,
        use_assetripper=not args.no_assetripper)
    return 0


def _port_busy(host: str, port: int) -> bool:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return False
        except OSError:
            return True


def _is_convertgame(url: str) -> bool:
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(url + "/api/config", timeout=3) as r:
            return "version" in json.loads(r.read())
    except Exception:
        return False


if __name__ == "__main__":
    raise SystemExit(main())
