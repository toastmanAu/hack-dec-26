"""The operator screen's routes (operator screen design). Read-only: one page, one
script, one JSON route. Served on its own loopback-only listener, never on the
customer one, because the snapshot shows channel balances.
"""
import json
import os

_STATIC = {                              # the complete list of files this listener will send
    "/": ("operator.html", "text/html; charset=utf-8"),
    "/operator.js": ("operator.js", "text/javascript; charset=utf-8"),
}
_JSON = "application/json"
_NOT_FOUND = (404, _JSON, b'{"error": "not_found"}')
_INTERNAL = (500, _JSON, b'{"error": "internal"}')


class OperatorApp:
    def __init__(self, snapshot, static_dir: str):
        self._snapshot, self._static_dir = snapshot, static_dir

    def handle(self, method: str, target: str, body: bytes) -> tuple:
        if method != "GET":
            return _NOT_FOUND
        path = target.split("?", 1)[0]
        if path in _STATIC:
            filename, content_type = _STATIC[path]
            try:
                with open(os.path.join(self._static_dir, filename), "rb") as f:
                    return 200, content_type, f.read()
            except OSError:
                return _NOT_FOUND
        if path == "/api/operator":
            try:
                return 200, _JSON, json.dumps(self._snapshot()).encode()
            except Exception:            # the screen must never take the service down,
                return _INTERNAL         # and a reply must never carry internals
        return _NOT_FOUND
