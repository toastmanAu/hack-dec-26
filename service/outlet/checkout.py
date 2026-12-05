"""Checkout (design §5.2). Everything from "is the slot free" to "invoice recorded"
runs under one lock, so parallel requests cannot all pass the checks."""
import threading
import time

from .fnn import FnnError
from .gateway import DeviceError

INVOICE_EXPIRY_S = 120
ABANDONED_AFTER_S = 30
MAX_TOTAL_S = 28800            # the plug's total cap (firmware OT_MAX_TOTAL_S)


class CheckoutError(Exception):
    pass


class UnknownItem(CheckoutError):       # 400
    pass


class Busy(CheckoutError):              # 409: an invoice is open or in flight, or sales are off
    pass


class CapExceeded(CheckoutError):       # 409
    pass


class NodeUnavailable(CheckoutError):   # 503
    pass


class PlugUnavailable(CheckoutError):   # 503
    pass


class Checkout:
    def __init__(self, ledger, fnn, links: dict, products: dict, clock=time.time):
        self._ledger, self._fnn, self._links, self._products = ledger, fnn, links, products
        self._clock = clock
        self._lock = threading.Lock()
        self.enabled = True             # operator switch (design §10a demo_mode)

    def checkout(self, plug_id, product_id) -> dict:
        # Look both up in our own tables; the caller's strings are never used as anything else.
        if not isinstance(plug_id, str) or not isinstance(product_id, str) \
                or plug_id not in self._links or product_id not in self._products:
            raise UnknownItem("unknown plug or product")
        if not self.enabled:
            raise Busy("sales are switched off")
        product = self._products[product_id]
        with self._lock:
            self._free_open_slot(plug_id)
            self._check_cap(plug_id, product["seconds"])
            try:
                invoice = self._fnn.new_invoice(amount_shannons=product["amount_shannons"],
                                                description=f"{plug_id}: {product['label']}",
                                                expiry_s=INVOICE_EXPIRY_S)
            except FnnError as err:
                raise NodeUnavailable(str(err)) from err
            now = int(self._clock())    # after the RPC: local expiry is never earlier than fnn's
            self._ledger.add_pending(payment_hash=invoice["payment_hash"], plug_id=plug_id,
                                     product_id=product_id, seconds=product["seconds"],
                                     amount_shannons=product["amount_shannons"],
                                     invoice=invoice["invoice"], created_at=now,
                                     expires_at=now + INVOICE_EXPIRY_S)
        return {"payment_hash": invoice["payment_hash"], "invoice": invoice["invoice"],
                "expires_at": now + INVOICE_EXPIRY_S, "seconds": product["seconds"],
                "amount_shannons": product["amount_shannons"]}

    def _free_open_slot(self, plug_id: str) -> None:
        """H1: at most one open invoice per plug. Raises Busy unless the slot can be freed."""
        for session in self._ledger.pending(plug_id):
            payment_hash = session["payment_hash"]
            try:
                status = self._fnn.invoice_status(payment_hash)
                if status in ("Received", "Paid"):
                    raise Busy("a payment is in progress")         # never replaced
                if status == "Open":
                    if self._clock() - session["created_at"] < ABANDONED_AFTER_S:
                        raise Busy("another checkout is open")
                    # fnn cancels only while Open. If a payment slipped in, this raises
                    # and the session stays pending for the settle pass to claim.
                    self._fnn.cancel_invoice(payment_hash)
            except FnnError as err:
                if "can not be canceled" in str(err):
                    raise Busy("a payment is in progress") from err
                raise NodeUnavailable(str(err)) from err
            self._ledger.expire(payment_hash)      # Expired, Cancelled, or just cancelled by us

    def _check_cap(self, plug_id: str, seconds: int) -> None:
        try:
            on_plug = self._links[plug_id].status()
        except DeviceError as err:
            raise PlugUnavailable(str(err)) from err
        # The plug owns the deadline and the wall clock may have jumped, so take the larger.
        running = max(on_plug, self._ledger.owed_seconds(plug_id, self._clock()))
        if running + seconds > MAX_TOTAL_S:
            raise CapExceeded("plug is paid up to its limit")
