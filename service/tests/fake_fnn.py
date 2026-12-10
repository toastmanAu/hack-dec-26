"""A fake fnn JSON-RPC node over real HTTP. Reply shapes were captured from the Pi's
fnn v0.10.1 on 5 Dec 2026 (new_invoice / get_invoice / cancel_invoice, plus the three
error replies), then trimmed."""
import http.server
import json
import threading

PAYEE = "024508b9ab7d2d8f8d67a882aa3ddc34c0095748713218b3a244684fceb8cfec4c"


class FakeFnn:
    def __init__(self):
        self.invoices = {}                # payment_hash -> dict(status, amount, expiry, address)
        self.requests = []                # (method, params, headers) for every call
        self.override = None              # fn(method, params) -> raw bytes | None
        self.fail_methods = set()         # methods that answer with an RPC error
        self.redirect_to = None
        self.node_info = {"version": "0.10.1", "pubkey": "02feedfacepubkey", "peers_count": "0x2",
                          "addresses": ["/ip4/203.0.113.7/tcp/8228/p2p/QmSecretPeer"],
                          "channel_count": "0x0"}
        self.channels = []                # raw list_channels items
        self._n = 0
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if fake.redirect_to:
                    self.send_response(307)
                    self.send_header("Location", fake.redirect_to)
                    self.end_headers()
                    return
                call = json.loads(body)
                fake.requests.append((call["method"], call["params"], dict(self.headers)))
                raw = fake.override(call["method"], call["params"]) if fake.override else None
                if raw is None:
                    raw = json.dumps({"jsonrpc": "2.0", "id": call["id"],
                                      **fake._dispatch(call["method"], call["params"])}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def set_status(self, payment_hash, status):
        self.invoices[payment_hash]["status"] = status

    def _reply(self, payment_hash):
        inv = self.invoices[payment_hash]
        return {"result": {
            "invoice_address": inv["address"],
            "invoice": {"currency": "Fibt", "amount": inv["amount"], "signature": "1802",
                        "data": {"timestamp": "0x1a244adc820", "payment_hash": payment_hash,
                                 "attrs": [{"description": inv["description"]},
                                           {"expiry_time": inv["expiry"]},
                                           {"final_htlc_minimum_expiry_delta": "0x927c00"},
                                           {"payee_public_key": PAYEE}]}},
            "status": inv["status"]}}

    def _dispatch(self, method, params):
        if method in self.fail_methods:
            return {"error": {"code": -32000, "message": "node says no"}}
        if method == "node_info":
            return {"result": self.node_info}
        if method == "list_channels":
            return {"result": {"channels": self.channels}}
        p = params[0]
        if method == "new_invoice":
            if not str(p.get("amount", "")).startswith("0x"):
                return {"error": {"code": -32602, "message": "Invalid params",
                                  "data": "uint hex string does not start with 0x"}}
            self._n += 1
            payment_hash = "0x" + f"{self._n:064x}"
            self.invoices[payment_hash] = {"status": "Open", "amount": p["amount"],
                                           "expiry": p.get("expiry", "0xe10"),
                                           "description": p.get("description", ""),
                                           "address": f"fibt1fake{self._n:06d}"}
            reply = self._reply(payment_hash)
            del reply["result"]["status"]             # new_invoice has no status field
            return reply
        if method in ("get_invoice", "cancel_invoice"):
            inv = self.invoices.get(p["payment_hash"])
            if inv is None:
                return {"error": {"code": -32000, "message": "invoice not found"}}
            if method == "cancel_invoice":
                if inv["status"] != "Open":
                    return {"error": {"code": -32000, "message":
                                      f"invoice can not be canceled, current status: {inv['status']}"}}
                inv["status"] = "Cancelled"
            return self._reply(p["payment_hash"])
        return {"error": {"code": -32601, "message": "Method not found"}}
