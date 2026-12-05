"""Minimal fnn JSON-RPC client: new_invoice, get_invoice, cancel_invoice.

fnn is the final word on payment (design §5.3), so every reply is checked for shape
before anything is trusted. The bearer token only ever goes to the configured URL:
proxy environment variables are ignored and redirects are refused.
"""
import json
import re
import urllib.error
import urllib.request

STATUSES = ("Open", "Cancelled", "Expired", "Received", "Paid")
_HASH = re.compile(r"0x[0-9a-f]{64}\Z")
_MAX_REPLY = 1 << 20


class FnnError(Exception):
    """The node is unreachable, refused the call, or answered with something unusable."""

    def __init__(self, message: str, not_found: bool = False):
        super().__init__(message)
        self.not_found = not_found


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                                    # turns a 3xx into an HTTPError


def _check_hash(payment_hash) -> str:
    if not isinstance(payment_hash, str) or not _HASH.match(payment_hash):
        raise ValueError("payment_hash must be 0x + 64 lowercase hex digits")
    return payment_hash


class FnnClient:
    def __init__(self, url: str, token, timeout_s: float = 5.0):
        if not re.match(r"https?://", url or ""):
            raise ValueError("fnn url must be http(s)://")
        self._url, self._token, self._timeout = url, token, timeout_s
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def new_invoice(self, *, amount_shannons: int, description: str, expiry_s: int) -> dict:
        if type(amount_shannons) is not int or amount_shannons <= 0:
            raise ValueError("amount_shannons must be a positive int")
        result = self._call("new_invoice", {"amount": hex(amount_shannons), "currency": "Fibt",
                                            "description": description, "expiry": hex(expiry_s)})
        try:
            payment_hash = result["invoice"]["data"]["payment_hash"]
            invoice = result["invoice_address"]
        except (KeyError, TypeError) as err:
            raise FnnError("new_invoice: reply is missing fields") from err
        if not isinstance(payment_hash, str) or not _HASH.match(payment_hash):
            raise FnnError("new_invoice: malformed payment_hash")
        if not isinstance(invoice, str) or not invoice:
            raise FnnError("new_invoice: malformed invoice string")
        return {"payment_hash": payment_hash, "invoice": invoice}

    def invoice_status(self, payment_hash: str) -> str:
        return self._status(self._call("get_invoice", {"payment_hash": _check_hash(payment_hash)}))

    def cancel_invoice(self, payment_hash: str) -> str:
        """fnn only cancels an Open invoice; anything else raises FnnError."""
        return self._status(self._call("cancel_invoice", {"payment_hash": _check_hash(payment_hash)}))

    @staticmethod
    def _status(result: dict) -> str:
        status = result.get("status")
        if status not in STATUSES:
            raise FnnError(f"unknown invoice status: {status!r:.40}")
        return status

    def _call(self, method: str, params: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": [params]}).encode()
        request = urllib.request.Request(self._url, data=body, headers=headers, method="POST")
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                raw = response.read(_MAX_REPLY + 1)
        except (urllib.error.URLError, OSError, ValueError) as err:
            raise FnnError(f"{method}: node unreachable or refused ({type(err).__name__})") from err
        if len(raw) > _MAX_REPLY:
            raise FnnError(f"{method}: reply too large")
        try:
            reply = json.loads(raw)
        except ValueError as err:
            raise FnnError(f"{method}: reply is not JSON") from err
        if not isinstance(reply, dict):
            raise FnnError(f"{method}: reply is not an object")
        if "error" in reply:
            error = reply["error"]
            message = error.get("message") if isinstance(error, dict) else None
            raise FnnError(f"{method}: {str(message)[:200]}", not_found=message == "invoice not found")
        result = reply.get("result")
        if not isinstance(result, dict):
            raise FnnError(f"{method}: result is not an object")
        return result
