"""HTTP API and hardening (design §6), over real sockets against the real stack
(ledger, fnn client -> fake node, plug link -> model plug)."""
import http.client
import json
import os
import socket
import tempfile
import time
import unittest

from outlet import httpd
from outlet.checkout import Checkout
from tests.test_checkout import PRODUCTS, CheckoutCase


class HttpCase(CheckoutCase):
    TIMEOUT_S = 2.0
    MAX_THREADS = 4

    def setUp(self):
        super().setUp()
        static = tempfile.TemporaryDirectory()
        self.addCleanup(static.cleanup)
        for name, body in (("index.html", b"<!doctype html><title>outlet</title>"),
                           ("app.js", b"'use strict';"), ("secret.txt", b"not served")):
            with open(os.path.join(static.name, name), "wb") as f:
                f.write(body)
        app = httpd.App(self.checkout, self.ledger, PRODUCTS, plug_ids=["p1"], static_dir=static.name,
                        clock=lambda: self.now)
        self.server = httpd.serve(app, "127.0.0.1", 0, timeout_s=self.TIMEOUT_S,
                                  max_threads=self.MAX_THREADS)
        self.port = self.server.server_address[1]
        self.addCleanup(self.server.shutdown_and_close)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        return resp, resp.read()

    def get_json(self, path):
        resp, body = self.request("GET", path)
        return resp.status, json.loads(body)

    def post_checkout(self, payload, raw=None):
        body = raw if raw is not None else json.dumps(payload).encode()
        resp, data = self.request("POST", "/api/checkout", body, {"Content-Type": "application/json"})
        return resp.status, json.loads(data)


class Routes(HttpCase):
    def test_products_lists_the_table(self):
        status, body = self.get_json("/api/products")
        self.assertEqual(status, 200)
        self.assertIn({"id": "m2", "label": "2 minutes", "seconds": 120, "amount_shannons": 100_000_000},
                      body["products"])

    def test_checkout_returns_invoice(self):
        status, body = self.post_checkout({"plug_id": "p1", "product_id": "m2"})
        self.assertEqual(status, 200)
        self.assertEqual(self.ledger.get(body["payment_hash"])["invoice"], body["invoice"])
        self.assertEqual(body["expires_in_s"], 120)

    def test_checkout_errors_map_to_status_codes(self):
        self.assertEqual(self.post_checkout({"plug_id": "zz", "product_id": "m2"})[0], 400)
        self.assertEqual(self.post_checkout({"plug_id": "p1", "product_id": "m2"})[0], 200)
        status, body = self.post_checkout({"plug_id": "p1", "product_id": "m2"})
        self.assertEqual((status, body["error"]), (409, "busy"))
        self.tick(60)
        self.node.fail_methods = {"get_invoice"}
        status, body = self.post_checkout({"plug_id": "p1", "product_id": "m2"})
        self.assertEqual((status, body["error"]), (503, "node_unavailable"))

    def test_cap_and_plug_down_statuses(self):
        self.plug.remaining = 28800
        self.assertEqual(self.post_checkout({"plug_id": "p1", "product_id": "m2"}), (409, {"error": "cap"}))
        self.radio.drop_to_plug = set(range(10_000))
        self.assertEqual(self.post_checkout({"plug_id": "p1", "product_id": "m2"}),
                         (503, {"error": "plug_unavailable"}))

    def test_error_bodies_do_not_leak_internals(self):
        self.node.fail_methods = {"new_invoice"}
        status, body = self.post_checkout({"plug_id": "p1", "product_id": "m2"})
        self.assertEqual(body, {"error": "node_unavailable"})

    def test_session_reports_server_computed_remaining(self):
        _, out = self.post_checkout({"plug_id": "p1", "product_id": "m2"})
        h = out["payment_hash"]
        self.assertEqual(self.get_json(f"/api/session/{h}")[1]["state"], "pending")
        self.pay(h)
        self.run_pass()
        self.tick(20)
        status, body = self.get_json(f"/api/session/{h}")
        self.assertEqual((status, body["state"], body["remaining_s"]), (200, "unlocked", 100))
        self.tick(200)
        self.assertEqual(self.get_json(f"/api/session/{h}")[1]["remaining_s"], 0)

    def test_session_hash_is_strictly_validated(self):
        for bad in ("0x1234", "0x" + "G" * 64, "0x" + "ab" * 32 + "/x", "0x" + "AB" * 32, "..%2f..%2fetc"):
            resp, _ = self.request("GET", f"/api/session/{bad}")
            self.assertEqual(resp.status, 404, bad)
        self.assertEqual(self.request("GET", "/api/session/0x" + "ab" * 32)[0].status, 404)   # unknown

    def test_session_does_not_expose_the_invoice_or_amount(self):
        _, out = self.post_checkout({"plug_id": "p1", "product_id": "m2"})
        body = self.get_json(f"/api/session/{out['payment_hash']}")[1]
        self.assertEqual(sorted(body), ["plug_id", "remaining_s", "seconds", "state"])

    def test_plug_status_reports_owed_time(self):
        self.assertEqual(self.get_json("/api/status/p1"), (200, {"plug_id": "p1", "remaining_s": 0}))
        _, out = self.post_checkout({"plug_id": "p1", "product_id": "m2"})
        self.pay(out["payment_hash"])
        self.run_pass()
        self.tick(5)
        self.assertEqual(self.get_json("/api/status/p1")[1]["remaining_s"], 115)
        self.assertEqual(self.request("GET", "/api/status/nope")[0].status, 404)

    def test_unknown_routes_and_methods(self):
        self.assertEqual(self.request("GET", "/api/nope")[0].status, 404)
        self.assertEqual(self.request("GET", "/api/checkout")[0].status, 404)
        self.assertEqual(self.request("POST", "/api/products", b"{}")[0].status, 404)
        self.assertIn(self.request("DELETE", "/api/products")[0].status, (404, 405, 501))


class Static(HttpCase):
    def test_mapped_files_are_served_with_types(self):
        resp, body = self.request("GET", "/")
        self.assertEqual((resp.status, resp.getheader("Content-Type")), (200, "text/html; charset=utf-8"))
        self.assertIn(b"outlet", body)
        resp, _ = self.request("GET", "/app.js")
        self.assertEqual(resp.getheader("Content-Type"), "text/javascript; charset=utf-8")

    def test_query_string_on_the_page_is_allowed(self):
        self.assertEqual(self.request("GET", "/?plug=p1")[0].status, 200)

    def test_only_mapped_paths_are_served(self):
        for path in ("/secret.txt", "/index.html", "/../secret.txt", "/%2e%2e/secret.txt", "//etc/passwd",
                     "/app.js/", "/app.js%00", "/static/app.js", "/..%2fapp.js"):
            self.assertEqual(self.request("GET", path)[0].status, 404, path)

    def test_missing_mapped_file_is_404_not_500(self):
        self.assertEqual(self.request("GET", "/qrcode.min.js")[0].status, 404)


class Hardening(HttpCase):
    def test_security_headers_on_every_kind_of_response(self):
        for method, path, body in (("GET", "/", None), ("GET", "/api/products", None),
                                   ("GET", "/nope", None), ("POST", "/api/checkout", b"garbage")):
            resp, _ = self.request(method, path, body)
            self.assertEqual(resp.getheader("Content-Security-Policy"),
                             "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
                             "connect-src 'self'; img-src 'self' data:", path)
            self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.getheader("Referrer-Policy"), "no-referrer")
            self.assertEqual(resp.getheader("Cache-Control"), "no-store")

    def test_server_header_shows_no_version(self):
        resp, _ = self.request("GET", "/api/products")
        self.assertEqual(resp.getheader("Server"), "outlet")

    def test_bad_json_bodies_get_400(self):
        for raw in (b"garbage", b"[]", b'"x"', b"null", b"{}", b'{"plug_id": "p1"}',
                    b'{"plug_id": "p1", "product_id": ["m2"]}', b'{"plug_id": {"a": 1}, "product_id": "m2"}',
                    b'{"plug_id": "p1", "product_id": 5}', b"\xff\xfe", b"[" * 500 + b"]" * 500):
            status, body = self.post_checkout(None, raw=raw)
            self.assertEqual((status, body), (400, {"error": "bad_request"}), raw[:30])
        self.assertEqual(self.node.requests, [])

    def test_body_over_1kb_is_refused(self):
        raw = json.dumps({"plug_id": "p1", "product_id": "m2", "pad": "x" * 2000}).encode()
        resp, _ = self.request("POST", "/api/checkout", raw)
        self.assertEqual(resp.status, 413)
        self.assertEqual(self.node.requests, [])

    def test_post_without_content_length_is_refused(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(s.close)
        s.sendall(b"POST /api/checkout HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertIn(s.recv(64).split(b" ")[1], (b"400", b"411"))

    def test_idle_connection_times_out_and_frees_its_slot(self):
        idle = [socket.create_connection(("127.0.0.1", self.port)) for _ in range(self.MAX_THREADS)]
        for s in idle:
            self.addCleanup(s.close)
            s.sendall(b"GET /api/products HTTP/1.1\r\n")          # header never finished (slowloris)
        time.sleep(self.TIMEOUT_S + 0.7)
        self.assertEqual(idle[0].recv(16), b"")                    # the server hung up on it
        self.assertEqual(self.request("GET", "/api/products")[0].status, 200)

    def test_connections_over_the_thread_cap_are_closed_immediately(self):
        held = [socket.create_connection(("127.0.0.1", self.port)) for _ in range(self.MAX_THREADS)]
        for s in held:
            self.addCleanup(s.close)
            s.sendall(b"GET /api/products HTTP/1.1\r\n")
        time.sleep(0.2)                                            # let the handlers take their slots
        extra = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(extra.close)
        start = time.monotonic()
        try:
            extra.sendall(b"GET /api/products HTTP/1.1\r\nHost: x\r\n\r\n")
            data = extra.recv(16)
        except OSError:
            data = b""
        self.assertEqual(data, b"")
        self.assertLess(time.monotonic() - start, 1.0)             # refused, not queued

    def test_keep_alive_is_not_offered(self):
        resp, _ = self.request("GET", "/api/products")
        self.assertEqual(resp.getheader("Connection"), "close")


class Defaults(unittest.TestCase):
    def test_shipped_default_timeout_is_finite_and_thread_cap_is_32(self):
        self.assertEqual(httpd.DEFAULT_TIMEOUT_S, 10)
        self.assertEqual(httpd.DEFAULT_MAX_THREADS, 32)

    def test_serve_uses_the_defaults_when_not_overridden(self):
        app = httpd.App(None, None, {}, plug_ids=[], static_dir="/nonexistent")
        server = httpd.serve(app, "127.0.0.1", 0)
        try:
            self.assertEqual(server.timeout_s, 10)
            self.assertEqual(server.max_threads, 32)
        finally:
            server.shutdown_and_close()


if __name__ == "__main__":
    unittest.main()


class OperatorRoutesStayOffTheCustomerListener(HttpCase):
    def test_the_customer_app_does_not_serve_operator_routes(self):
        for path in ("/api/operator", "/operator.js", "/operator.html"):
            resp, _ = self.request("GET", path)
            self.assertEqual((path, resp.status), (path, 404))
