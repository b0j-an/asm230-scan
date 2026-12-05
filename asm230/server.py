"""Local HTTP service so any kiosk app (C#, Java, Node, browser, ...) can use the scanner.

    asm230scan serve --port 8230

Endpoints (JSON unless noted):
    GET  /status            {"connected", "paper", "busy"}
    GET  /info              {"vendor", "model", "firmware", "serial"}
    POST /scan?wait=30      image/jpeg body (headers X-Width, X-Height, X-Dpi); JSON error otherwise
    GET  /scan?wait=30      same as POST (handy for testing in a browser)

Errors: HTTP 404 not_found, 408 no_paper, 409 busy, 500 scan_failed, body {"error": code, "message": text}.
Binds to 127.0.0.1 by default: only programs on the same kiosk PC can reach it.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .api import Busy, NoPaper, Scanner, ScannerError, ScannerNotFound

_STATUS = {ScannerNotFound: 404, NoPaper: 408, Busy: 409}


def make_handler(scanner):
    class Handler(BaseHTTPRequestHandler):
        server_version = "asm230/0.2"

        def _json(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def _error(self, e):
            self._json(_STATUS.get(type(e), 500), {"error": e.code, "message": str(e)})

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST")
            self.end_headers()

        def do_GET(self):
            url = urlparse(self.path)
            try:
                if url.path == "/status":
                    busy = scanner._lock.locked()
                    if busy:
                        return self._json(200, {"connected": True, "paper": None, "busy": True})
                    try:
                        paper = scanner.paper_state().value
                        connected = True
                    except ScannerNotFound:
                        paper, connected = None, False
                    return self._json(200, {"connected": connected, "paper": paper, "busy": False})
                if url.path == "/info":
                    return self._json(200, scanner.info())
                if url.path == "/scan":
                    return self._scan(url)
                self._json(404, {"error": "unknown_endpoint", "message": url.path})
            except ScannerError as e:
                self._error(e)

        def do_POST(self):
            url = urlparse(self.path)
            if url.path != "/scan":
                return self._json(404, {"error": "unknown_endpoint", "message": url.path})
            try:
                self._scan(url)
            except ScannerError as e:
                self._error(e)

        def _scan(self, url):
            wait = int(parse_qs(url.query).get("wait", ["30"])[0])
            page = scanner.scan(wait=wait)
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(page.jpeg)))
            self.send_header("X-Width", str(page.width))
            self.send_header("X-Height", str(page.height))
            self.send_header("X-Dpi", str(page.dpi))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Expose-Headers", "X-Width, X-Height, X-Dpi")
            self.end_headers()
            self.wfile.write(page.jpeg)

        def log_message(self, fmt, *args):
            print("[asm230]", self.address_string(), fmt % args, flush=True)

    return Handler


def serve(host="127.0.0.1", port=8230):
    scanner = Scanner()
    httpd = ThreadingHTTPServer((host, port), make_handler(scanner))
    print(f"asm230 service on http://{host}:{port}  (endpoints: /status /info /scan)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        scanner.close()
