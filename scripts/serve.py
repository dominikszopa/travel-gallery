#!/usr/bin/env python3
"""Local dev server: `python3 -m http.server` plus HTTP Range support.

The stock server ignores Range and always answers 200 with the whole file, so browsers cannot
seek in a video (clicking the timeline does nothing). Production runs Caddy, which handles Range.

  python3 scripts/serve.py [port] [--bind ADDR]

It listens on every interface by default, so a phone on the same Wi-Fi can open the printed
network address. Pass --bind 127.0.0.1 to keep it to this machine.
"""
import argparse
import os
import re
import socket
import sys
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)$")


class RangeHandler(SimpleHTTPRequestHandler):
    def send_head(self):
        self._range = None
        m = RANGE_RE.match(self.headers.get("Range", "").strip())
        path = self.translate_path(self.path)
        if not m or os.path.isdir(path) or not os.path.isfile(path):
            return super().send_head()
        size = os.path.getsize(path)
        first, last = m.groups()
        if first:
            start, end = int(first), int(last) if last else size - 1
        elif last:  # suffix range: the final N bytes
            start, end = max(0, size - int(last)), size - 1
        else:
            return super().send_head()
        end = min(end, size - 1)
        if start > end:
            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        f = open(path, "rb")
        f.seek(start)
        self._range = end - start + 1
        self.send_response(HTTPStatus.PARTIAL_CONTENT)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(self._range))
        self.end_headers()
        return f

    def end_headers(self):
        self.send_header("Accept-Ranges", "bytes")
        # Without this, browsers cache by Last-Modified heuristics and keep showing rebuilt
        # files (manifest, route lines, the page) stale. Revalidation is a cheap 304.
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def copyfile(self, source, outputfile):
        if getattr(self, "_range", None) is None:
            return super().copyfile(source, outputfile)
        remaining = self._range
        while remaining > 0:
            chunk = source.read(min(64 * 1024, remaining))
            if not chunk:
                break
            outputfile.write(chunk)
            remaining -= len(chunk)


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # Browsers routinely hang up mid-response (seeking a video, preload="metadata" stopping
        # once it has the header, leaving a page); that is not a server error worth a traceback.
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)


def lan_ip():
    """This machine's address on the local network: the one it would use to reach the internet.
    connect() on a UDP socket only picks a route; nothing is sent."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 80))
            ip = sock.getsockname()[0]
            return None if ip.startswith("127.") else ip
    except OSError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("port", nargs="?", type=int, default=8765)
    ap.add_argument("--bind", default="0.0.0.0", help="address to listen on (default: all interfaces)")
    args = ap.parse_args()
    root = Path(__file__).resolve().parent.parent
    handler = partial(RangeHandler, directory=str(root))
    with QuietServer((args.bind, args.port), handler) as httpd:
        print(f"Serving {root}", flush=True)
        print(f"  this machine:  http://localhost:{args.port}/", flush=True)
        if args.bind in ("0.0.0.0", ""):
            ip = lan_ip()
            if ip:
                print(f"  other devices: http://{ip}:{args.port}/  (same Wi-Fi)", flush=True)
        elif args.bind not in ("127.0.0.1", "localhost"):
            print(f"  bound to:      http://{args.bind}:{args.port}/", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
