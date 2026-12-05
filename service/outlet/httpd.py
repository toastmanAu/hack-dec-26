"""HTTP API and customer page (design §6). Stdlib only.

No route here unlocks anything: power only follows fnn reporting an invoice Paid.
"""
import http.server
import json
import os
import re
import socketserver
import threading
import time

from . import checkout as co

DEFAULT_TIMEOUT_S = 10
DEFAULT_MAX_THREADS = 32
MAX_BODY = 1024

_SESSION = re.compile(r"/api/session/(0x[0-9a-f]{64})\Z")
_STATUS = re.compile(r"/api/status/([a-z0-9]{1,16})\Z")
_STATIC = {                              # the complete list of files this server will ever send
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/qrcode.min.js": ("qrcode.min.js", "text/javascript; charset=utf-8"),
}
_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
                               "connect-src 'self'; img-src 'self' data:",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Connection": "close",
}
_CHECKOUT_ERRORS = (                     # exception -> (status, public error code)
    (co.UnknownItem, 400, "bad_request"),
    (co.CapExceeded, 409, "cap"),
    (co.Busy, 409, "busy"),
    (co.NodeUnavailable, 503, "node_unavailable"),
    (co.PlugUnavailable, 503, "plug_unavailable"),
)
_JSON = "application/json"


def _json(status: int, payload: dict) -> tuple:
    return status, _JSON, json.dumps(payload).encode()


_NOT_FOUND = _json(404, {"error": "not_found"})
_BAD_REQUEST = _json(400, {"error": "bad_request"})


class App:
    """Routing and replies, with no socket code: handle() maps a request to a response."""

    def __init__(self, checkout, ledger, products: dict, plug_ids, static_dir: str, clock=time.time):
        self._checkout, self._ledger, self._products = checkout, ledger, products
        self._plug_ids, self._static_dir, self._clock = set(plug_ids), static_dir, clock

    def handle(self, method: str, target: str, body: bytes) -> tuple:
        path = target.split("?", 1)[0]
        if method == "POST":
            return self._checkout_route(body) if path == "/api/checkout" else _NOT_FOUND
        if method != "GET":
            return _NOT_FOUND
        if path in _STATIC:
            return self._static(*_STATIC[path])
        if path == "/api/products":
            return _json(200, {"products": [{"id": pid, **p} for pid, p in self._products.items()]})
        match = _SESSION.match(path)
        if match:
            return self._session(match.group(1))
        match = _STATUS.match(path)
        if match and match.group(1) in self._plug_ids:
            plug_id = match.group(1)
            return _json(200, {"plug_id": plug_id,
                               "remaining_s": self._ledger.owed_seconds(plug_id, self._clock())})
        return _NOT_FOUND

    def _static(self, filename: str, content_type: str) -> tuple:
        try:
            with open(os.path.join(self._static_dir, filename), "rb") as f:
                return 200, content_type, f.read()
        except OSError:
            return _NOT_FOUND

    def _checkout_route(self, body: bytes) -> tuple:
        try:
            request = json.loads(body)
        except (ValueError, RecursionError):
            return _BAD_REQUEST
        if not isinstance(request, dict) or not isinstance(request.get("plug_id"), str) \
                or not isinstance(request.get("product_id"), str):
            return _BAD_REQUEST
        try:
            out = self._checkout.checkout(request["plug_id"], request["product_id"])
        except co.CheckoutError as err:
            for kind, status, code in _CHECKOUT_ERRORS:
                if isinstance(err, kind):
                    return _json(status, {"error": code})     # code only: no internals in replies
            raise
        return _json(200, {"payment_hash": out["payment_hash"], "invoice": out["invoice"],
                           "seconds": out["seconds"], "amount_shannons": out["amount_shannons"],
                           "expires_in_s": max(0, out["expires_at"] - int(self._clock()))})

    def _session(self, payment_hash: str) -> tuple:
        row = self._ledger.get(payment_hash)
        if row is None:
            return _NOT_FOUND
        remaining = max(0, row["ends_at"] - int(self._clock())) if row["ends_at"] else 0
        return _json(200, {"state": row["state"], "plug_id": row["plug_id"],
                           "seconds": row["seconds"], "remaining_s": remaining})


class _Handler(http.server.BaseHTTPRequestHandler):
    server_version = "outlet"
    sys_version = ""
    protocol_version = "HTTP/1.0"        # one request per connection

    def version_string(self):
        return "outlet"

    def log_message(self, *args):
        pass

    def _reply(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in _HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        # Parse errors raised by the base class also go out with our headers and a JSON body.
        try:
            self._reply(code, _JSON, json.dumps({"error": "bad_request" if code < 500 else "error"}).encode())
        except OSError:
            pass

    def do_GET(self):
        self._reply(*self.server.app.handle("GET", self.path, b""))

    def do_POST(self):
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdigit():
            return self._reply(411, _JSON, b'{"error": "bad_request"}')
        if int(length) > MAX_BODY:
            return self._reply(413, _JSON, b'{"error": "bad_request"}')
        self._reply(*self.server.app.handle("POST", self.path, self.rfile.read(int(length))))


class _Server(socketserver.TCPServer):
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, address, app, timeout_s, max_threads, log):
        self.app, self.timeout_s, self.max_threads, self.log = app, timeout_s, max_threads, log
        self._slots = threading.BoundedSemaphore(max_threads)
        handler = type("Handler", (_Handler,), {"timeout": timeout_s})   # per-socket timeout
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)             # over the cap: closed at once, never queued
            return
        threading.Thread(target=self._work, args=(request, client_address), daemon=True).start()

    def _work(self, request, client_address):
        try:
            self.finish_request(request, client_address)
        except OSError:                                # client hung up or timed out
            pass
        except Exception as err:                       # our bug: say so, keep serving
            self.log(f"http handler error: {err!r}")
        finally:
            self.shutdown_request(request)
            self._slots.release()

    def shutdown_and_close(self):
        self.shutdown()
        self.server_close()


def serve(app, host: str, port: int, timeout_s: float = DEFAULT_TIMEOUT_S,
          max_threads: int = DEFAULT_MAX_THREADS, log=print):
    """Start serving on a background thread and return the server."""
    server = _Server((host, port), app, timeout_s, max_threads, log)
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    return server
