"""Checkout (design §5.2): one open invoice per plug (H1), and the 8 h cap."""
import threading
import unittest

from outlet.checkout import Busy, CapExceeded, Checkout, NodeUnavailable, PlugUnavailable, UnknownItem
from tests.test_settle import World

PRODUCTS = {"m2": {"label": "2 minutes", "seconds": 120, "amount_shannons": 100_000_000},
            "h4": {"label": "4 hours", "seconds": 14400, "amount_shannons": 900_000_000}}


class CheckoutCase(World):
    def setUp(self):
        super().setUp()
        self.checkout = Checkout(self.ledger, self.fnn, self.settler_links(), PRODUCTS,
                                 clock=lambda: self.now)

    def settler_links(self):
        from outlet.gateway import PlugLink
        from tests.fakes import MAC
        from tests.test_settle import KEY
        return {"p1": PlugLink(self.radio, 1, MAC, KEY, reply_timeout_s=0.01)}

    def new_invoice_calls(self):
        return [r for r in self.node.requests if r[0] == "new_invoice"]


class Basics(CheckoutCase):
    def test_checkout_creates_invoice_and_pending_session(self):
        out = self.checkout.checkout("p1", "m2")
        row = self.ledger.get(out["payment_hash"])
        self.assertEqual((row["state"], row["plug_id"], row["seconds"], row["amount_shannons"]),
                         ("pending", "p1", 120, 100_000_000))
        self.assertEqual(out["invoice"], row["invoice"])
        self.assertEqual(out["expires_at"], self.now + 120)
        method, params, _ = self.new_invoice_calls()[0]
        self.assertEqual((params[0]["amount"], params[0]["expiry"]), ("0x5f5e100", "0x78"))

    def test_unknown_plug_or_product_is_refused_without_side_effects(self):
        for plug, product in (("nope", "m2"), ("p1", "nope"), ("../p1", "m2"), (None, "m2"), ("p1", ["m2"])):
            with self.assertRaises(UnknownItem):
                self.checkout.checkout(plug, product)
        self.assertEqual(self.node.requests, [])
        self.assertEqual(self.radio.sent, [])

    def test_local_expiry_is_never_earlier_than_the_nodes(self):
        # The clock moves while fnn is answering; timestamps must be taken afterwards.
        def slow_node(method, params):
            if method == "new_invoice":
                self.now += 7
            return None
        self.node.override = slow_node
        started = self.now
        out = self.checkout.checkout("p1", "m2")
        self.assertEqual(out["expires_at"], started + 7 + 120)
        self.assertEqual(self.ledger.get(out["payment_hash"])["created_at"], started + 7)


class OpenSlot(CheckoutCase):
    def test_second_checkout_while_one_is_open_is_busy(self):
        self.checkout.checkout("p1", "m2")
        self.tick(29)
        with self.assertRaises(Busy):
            self.checkout.checkout("p1", "m2")
        self.assertEqual(len(self.new_invoice_calls()), 1)

    def test_invoice_abandoned_for_30s_is_cancelled_and_replaced(self):
        first = self.checkout.checkout("p1", "m2")
        self.tick(30)
        second = self.checkout.checkout("p1", "m2")
        self.assertEqual(self.node.invoices[first["payment_hash"]]["status"], "Cancelled")
        self.assertEqual(self.state(first["payment_hash"]), "expired")
        self.assertEqual(self.state(second["payment_hash"]), "pending")

    def test_received_is_never_replaced(self):
        first = self.checkout.checkout("p1", "m2")
        self.node.set_status(first["payment_hash"], "Received")       # HTLC in flight
        self.tick(100)
        with self.assertRaises(Busy):
            self.checkout.checkout("p1", "m2")
        self.assertEqual(self.state(first["payment_hash"]), "pending")
        self.assertFalse([r for r in self.node.requests if r[0] == "cancel_invoice"])

    def test_paid_but_not_yet_settled_is_never_replaced(self):
        first = self.checkout.checkout("p1", "m2")
        self.node.set_status(first["payment_hash"], "Paid")
        self.tick(100)
        with self.assertRaises(Busy):
            self.checkout.checkout("p1", "m2")
        self.assertEqual(self.state(first["payment_hash"]), "pending")   # settle pass will claim it

    def test_payment_landing_during_the_cancel_is_not_lost(self):
        # Status said Open, then the payer's HTLC arrived before our cancel: fnn refuses the cancel.
        first = self.checkout.checkout("p1", "m2")
        self.tick(60)

        def race(method, params):
            if method == "cancel_invoice":
                self.node.set_status(first["payment_hash"], "Received")
            return None
        self.node.override = race
        with self.assertRaises(Busy):
            self.checkout.checkout("p1", "m2")
        self.assertEqual(self.state(first["payment_hash"]), "pending")
        self.assertEqual(len(self.new_invoice_calls()), 1)

    def test_expired_invoice_frees_the_slot(self):
        first = self.checkout.checkout("p1", "m2")
        self.node.set_status(first["payment_hash"], "Expired")
        self.tick(1)
        self.checkout.checkout("p1", "m2")
        self.assertEqual(self.state(first["payment_hash"]), "expired")

    def test_open_invoice_on_another_plug_does_not_block(self):
        self.ledger.add_pending(payment_hash="0x" + "ee" * 32, plug_id="p2", product_id="m2", seconds=120,
                                amount_shannons=1, invoice="x", created_at=self.now, expires_at=self.now + 120)
        self.checkout.checkout("p1", "m2")

    def test_eight_parallel_checkouts_make_exactly_one_invoice(self):
        results, barrier = [], threading.Barrier(8)

        def go():
            barrier.wait()
            try:
                results.append(self.checkout.checkout("p1", "m2")["payment_hash"])
            except Busy:
                results.append("busy")
        threads = [threading.Thread(target=go) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count("busy"), 7)
        self.assertEqual(len(self.new_invoice_calls()), 1)
        self.assertEqual(len(self.ledger.pending("p1")), 1)


class NodeAndPlugFailures(CheckoutCase):
    def test_node_down_on_new_invoice_is_node_unavailable(self):
        self.node.fail_methods = {"new_invoice"}
        with self.assertRaises(NodeUnavailable):
            self.checkout.checkout("p1", "m2")
        self.assertEqual(self.ledger.pending(), [])

    def test_node_down_while_checking_the_open_slot_is_node_unavailable(self):
        first = self.checkout.checkout("p1", "m2")
        self.tick(60)
        self.node.fail_methods = {"get_invoice"}
        with self.assertRaises(NodeUnavailable):
            self.checkout.checkout("p1", "m2")
        self.assertEqual(self.state(first["payment_hash"]), "pending")     # never dropped on a guess

    def test_plug_unreachable_is_plug_unavailable_and_makes_no_invoice(self):
        self.radio.drop_to_plug = set(range(1000))
        with self.assertRaises(PlugUnavailable):
            self.checkout.checkout("p1", "m2")
        self.assertEqual(self.new_invoice_calls(), [])


class Cap(CheckoutCase):
    def paid(self, product):
        out = self.checkout.checkout("p1", product)
        self.pay(out["payment_hash"])
        self.run_pass()
        self.tick(1)

    def test_cap_counts_running_time(self):
        self.paid("h4")
        self.paid("h4")                                   # 8 h bought, 2 s elapsed
        with self.assertRaises(CapExceeded):
            self.checkout.checkout("p1", "m2")
        self.assertEqual(len(self.new_invoice_calls()), 2)
        self.tick(120)                                    # now there is room for 2 minutes
        self.checkout.checkout("p1", "m2")

    def test_cap_trusts_the_plug_when_the_ledger_under_reports(self):
        self.plug.remaining = 28800 - 60                  # plug holds time the ledger knows nothing of
        with self.assertRaises(CapExceeded):
            self.checkout.checkout("p1", "m2")

    def test_cap_trusts_the_ledger_when_the_plug_under_reports(self):
        self.paid("h4")
        self.paid("h4")
        self.plug.remaining = 0                           # plug rebooted; reconcile will restore it
        with self.assertRaises(CapExceeded):
            self.checkout.checkout("p1", "m2")

    def test_exactly_reaching_the_cap_is_allowed(self):
        self.plug.remaining = 28800 - 120
        self.checkout.checkout("p1", "m2")


class DemoMode(CheckoutCase):
    def test_checkout_is_refused_while_the_operator_switch_is_off(self):
        self.checkout.enabled = False
        with self.assertRaises(Busy):
            self.checkout.checkout("p1", "m2")
        self.assertEqual(self.node.requests, [])


if __name__ == "__main__":
    unittest.main()
