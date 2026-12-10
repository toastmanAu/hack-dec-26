"""Minimal fnn JSON-RPC client: new_invoice, get_invoice, cancel_invoice, and a
read-only node summary for the operator screen.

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
_UINT = re.compile(r"0x[0-9a-f]+\Z")
_STATE_NAME = re.compile(r"[A-Za-z]{1,40}\Z")


class FnnError(Exception):
    """The node is unreachable, refused the call, or answered with something unusable."""

    def __init__(self, message: str, not_found: bool = False):
        super().__init__(message)
        self.not_found = not_found


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                                    # turns a 3xx into an HTTPError


def _uint(value, what: str) -> int:
    if not isinstance(value, str) or not _UINT.match(value):
        raise FnnError(f"{what}: not a hex number")
    return int(value, 16)


def _channel(raw) -> dict:
    """The four fields the operator screen may show. Nothing else leaves this function:
    a channel also carries the peer's public key and the funding outpoint."""
    if not isinstance(raw, dict):
        raise FnnError("list_channels: channel is not an object")
    channel_id, state = raw.get("channel_id"), raw.get("state")
    name = state.get("state_name") if isinstance(state, dict) else None
    if not isinstance(channel_id, str) or not _HASH.match(channel_id):
        raise FnnError("list_channels: malformed channel_id")
    if not isinstance(name, str) or not _STATE_NAME.match(name):
        raise FnnError("list_channels: malformed channel state")
    return {"id": channel_id, "state": name,
            "local_shannons": _uint(raw.get("local_balance"), "list_channels: local_balance"),
            "remote_shannons": _uint(raw.get("remote_balance"), "list_channels: remote_balance")}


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

    def node_summary(self) -> dict:
        """{"peers": int, "channels": [{"id", "state", "local_shannons", "remote_shannons"}]}.
        Read-only. Peer addresses and public keys in the node's replies are dropped."""
        peers = _uint(self._call("node_info", {}).get("peers_count"), "node_info: peers_count")
        channels = self._call("list_channels", {}).get("channels")
        if not isinstance(channels, list):
            raise FnnError("list_channels: channels is not a list")
        return {"peers": peers, "channels": [_channel(raw) for raw in channels]}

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
