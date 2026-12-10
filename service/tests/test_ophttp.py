"""The operator listener's routes (operator screen design): one page, one script, one
JSON route, nothing else. Over real sockets, through the same server as the customer page."""
import http.client
import json
import os
import tempfile
import unittest

from outlet import httpd, ophttp


class OperatorHttp(unittest.TestCase):
    def setUp(self):
        static = tempfile.TemporaryDirectory()
        self.addCleanup(static.cleanup)
        for name, body in (("operator.html", b"<!doctype html><title>FiberFR</title>"),
                           ("operator.js", b"'use strict';"), ("app.js", b"customer"),
                           ("index.html", b"customer page"), ("secret.txt", b"not served")):
            with open(os.path.join(static.name, name), "wb") as f:
                f.write(body)
        self.snapshot = {"phase": "selling", "sockets": []}
        self.broken = False
        app = ophttp.OperatorApp(self._snapshot, static.name)
        self.server = httpd.serve(app, "127.0.0.1", 0, timeout_s=2, max_threads=4)
        self.addCleanup(self.server.shutdown_and_close)

    def _snapshot(self):
        if self.broken:
            raise RuntimeError("ledger exploded: /home/secret/path")
        return self.snapshot

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        self.addCleanup(conn.close)
        conn.request(method, path, body=body)
        resp = conn.getresponse()
        return resp, resp.read()

    def test_serves_the_page(self):
        resp, body = self.request("GET", "/")
        self.assertEqual((resp.status, resp.getheader("Content-Type")),
                         (200, "text/html; charset=utf-8"))
        self.assertIn(b"FiberFR", body)

    def test_serves_the_script(self):
        resp, body = self.request("GET", "/operator.js")
        self.assertEqual((resp.status, resp.getheader("Content-Type"), body),
                         (200, "text/javascript; charset=utf-8", b"'use strict';"))

    def test_serves_the_snapshot_as_json(self):
        resp, body = self.request("GET", "/api/operator?x=1")
        self.assertEqual((resp.status, resp.getheader("Content-Type")), (200, "application/json"))
        self.assertEqual(json.loads(body), self.snapshot)

    def test_unknown_paths_are_404(self):
        for path in ("/app.js", "/index.html", "/operator.html", "/secret.txt", "/api/checkout",
                     "/api/status/p1", "/api/products", "/../secret.txt", "/operator.js/",
                     "/api/operator/", "/static/operator.js"):
            resp, body = self.request("GET", path)
            self.assertEqual((path, resp.status), (path, 404))
            self.assertEqual(json.loads(body), {"error": "not_found"})

    def test_post_is_404(self):
        for path in ("/api/operator", "/", "/api/checkout"):
            resp, _ = self.request("POST", path, body=b"{}")
            self.assertEqual(resp.status, 404)

    def test_a_failing_snapshot_is_a_bare_500(self):
        self.broken = True
        resp, body = self.request("GET", "/api/operator")
        self.assertEqual(resp.status, 500)
        self.assertEqual(json.loads(body), {"error": "internal"})
        self.assertNotIn(b"secret", body)

    def test_the_page_still_loads_when_the_snapshot_fails(self):
        self.broken = True
        self.assertEqual(self.request("GET", "/")[0].status, 200)

    def test_replies_carry_the_security_headers(self):
        for path in ("/", "/api/operator", "/nope"):
            resp, _ = self.request("GET", path)
            self.assertIn("default-src 'none'", resp.getheader("Content-Security-Policy"))
            self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.getheader("Cache-Control"), "no-store")


if __name__ == "__main__":
    unittest.main()
