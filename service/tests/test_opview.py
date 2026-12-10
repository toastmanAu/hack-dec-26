"""The operator snapshot (operator screen design): runs, activity, node view."""
import json
import os
import tempfile
import unittest

from outlet import opview
from outlet.fnn import FnnError
from outlet.ledger import Ledger

T = 1_000_000
OK = {"p1": {"state": "ok", "age_s": 2}}


def row(n, plug="p1", state="unlocked", seconds=120, created=None, claimed=None, ends=None,
        delivered=None, amount=300, expires=None):
    created = T if created is None else created
    return {"payment_hash": "0x" + f"{n:02x}" * 32, "plug_id": plug, "product_id": "m2",
            "seconds": seconds, "amount_shannons": amount, "invoice": "fibt1secretinvoice",
            "state": state, "created_at": created,
            "expires_at": created + 600 if expires is None else expires,
            "claimed_at": claimed, "ends_at": ends, "delivered_at": delivered}


def paid(n, at, start=None, seconds=120, **kw):
    """A delivered session claimed at `at`, whose paid time begins at `start` (default `at`)."""
    start = at if start is None else start
    kw.setdefault("delivered", at + 2)
    return row(n, created=at - 5, claimed=at, ends=start + seconds, seconds=seconds, **kw)


def one(rows, now, plug="p1", health=OK):
    return opview.sockets(rows, now, [plug], {plug}, health)[0]


def kinds(rows, now, **kw):
    return [e["kind"] for e in opview.activity(rows, now, **kw)]


class Sockets(unittest.TestCase):
    def test_idle_socket_is_zero(self):
        s = one([], T)
        self.assertEqual((s["remaining_s"], s["bought_s"], s["waiting"]), (0, 0, None))

    def test_one_session_running(self):
        s = one([paid(1, T)], T + 37)
        self.assertEqual((s["remaining_s"], s["bought_s"]), (83, 120))

    def test_a_top_up_extends_the_same_run(self):
        rows = [paid(1, T), paid(2, T + 60, start=T + 120)]
        self.assertEqual(one(rows, T + 119)["remaining_s"], 121)
        self.assertEqual(one(rows, T + 119)["bought_s"], 240)
        self.assertEqual(one(rows, T + 121)["remaining_s"], 119)
        self.assertEqual(one(rows, T + 121)["bought_s"], 240)

    def test_a_new_purchase_after_a_gap_is_a_new_run(self):
        rows = [paid(1, T), paid(2, T + 500)]
        s = one(rows, T + 510)
        self.assertEqual((s["remaining_s"], s["bought_s"]), (110, 120))

    def test_failed_sessions_do_not_count(self):
        rows = [row(1, state="failed", claimed=T, ends=T + 120)]
        self.assertEqual(one(rows, T + 5)["remaining_s"], 0)

    def test_another_sockets_sessions_do_not_count(self):
        self.assertEqual(one([paid(1, T, plug="p2")], T + 5)["remaining_s"], 0)

    def test_remaining_never_exceeds_bought(self):
        rows = [row(1, claimed=T, ends=T + 9000, seconds=120)]
        s = one(rows, T)
        self.assertEqual((s["remaining_s"], s["bought_s"]), (120, 120))

    def test_remaining_never_negative(self):
        self.assertEqual(one([paid(1, T)], T + 500)["remaining_s"], 0)
        self.assertEqual(one([paid(1, T)], T + 500)["bought_s"], 0)

    def test_the_end_instant_is_not_running(self):
        self.assertEqual(one([paid(1, T)], T + 120)["bought_s"], 0)

    def test_waiting_shows_the_newest_unexpired_invoice(self):
        rows = [row(1, state="pending", created=T, seconds=30, amount=100),
                row(2, state="pending", created=T + 10, seconds=120, amount=300, expires=T + 610)]
        self.assertEqual(one(rows, T + 20)["waiting"],
                         {"seconds": 120, "amount_shannons": 300, "expires_in_s": 590})

    def test_an_expired_invoice_is_not_waiting(self):
        rows = [row(1, state="pending", created=T, expires=T + 600)]
        self.assertIsNone(one(rows, T + 600)["waiting"])
        self.assertIsNotNone(one(rows, T + 599)["waiting"])

    def test_a_board_socket_not_for_sale_has_no_numbers(self):
        out = opview.sockets([paid(1, T, plug="p4")], T, ["p1", "p4"], {"p1"}, OK)
        self.assertEqual(out[1], {"plug_id": "p4", "for_sale": False})
        self.assertEqual([s["plug_id"] for s in out], ["p1", "p4"])

    def test_link_health_is_attached(self):
        self.assertEqual(one([], T)["link"], {"state": "ok", "age_s": 2})

    def test_a_plug_missing_from_health_is_down(self):
        self.assertEqual(one([], T, health={})["link"], {"state": "down", "age_s": None})


class Activity(unittest.TestCase):
    def test_invoice_paid_on_ended_in_order(self):
        events = opview.activity([paid(1, T)], T + 500)
        self.assertEqual([(e["kind"], e["at"]) for e in events],
                         [("ended", T + 120), ("on", T + 2), ("paid", T), ("invoice", T - 5)])
        self.assertEqual(events[1], {"at": T + 2, "kind": "on", "plug_id": "p1", "seconds": 120})
        self.assertEqual(events[2], {"at": T, "kind": "paid", "plug_id": "p1",
                                     "amount_shannons": 300})
        self.assertEqual(events[0], {"at": T + 120, "kind": "ended", "plug_id": "p1"})

    def test_a_top_up_is_topup_not_on(self):
        rows = [paid(1, T), paid(2, T + 60, start=T + 120)]
        self.assertEqual(kinds(rows, T + 70), ["topup", "paid", "invoice", "on", "paid", "invoice"])

    def test_no_ended_in_the_middle_of_a_run(self):
        rows = [paid(1, T), paid(2, T + 60, start=T + 120)]
        self.assertNotIn("ended", kinds(rows, T + 130))

    def test_ended_once_at_the_end_of_a_run(self):
        rows = [paid(1, T), paid(2, T + 60, start=T + 120)]
        ended = [e for e in opview.activity(rows, T + 300) if e["kind"] == "ended"]
        self.assertEqual(ended, [{"at": T + 240, "kind": "ended", "plug_id": "p1"}])

    def test_a_running_session_has_not_ended(self):
        self.assertNotIn("ended", kinds([paid(1, T)], T + 119))
        self.assertIn("ended", kinds([paid(1, T)], T + 120))

    def test_failed_follows_paid(self):
        rows = [row(1, state="failed", created=T - 5, claimed=T, ends=T + 120)]
        events = opview.activity(rows, T + 500)
        self.assertEqual([e["kind"] for e in events], ["failed", "paid", "invoice"])
        self.assertEqual(events[0], {"at": T, "kind": "failed", "plug_id": "p1",
                                     "amount_shannons": 300})

    def test_expired_invoices_are_hidden(self):
        self.assertEqual(kinds([row(1, state="expired")], T + 900), [])

    def test_an_open_invoice_shows(self):
        self.assertEqual(kinds([row(1, state="pending")], T + 1), ["invoice"])

    def test_paid_but_not_yet_delivered_is_not_on(self):
        rows = [row(1, state="claimed", created=T - 5, claimed=T, ends=T + 120)]
        self.assertEqual(kinds(rows, T + 3), ["paid", "invoice"])

    def test_delivery_after_the_time_ended_is_not_delivered(self):
        # The plug only answered once the paid time was over: the customer got nothing.
        rows = [row(1, created=T - 5, claimed=T, ends=T + 30, seconds=30, delivered=T + 45)]
        events = opview.activity(rows, T + 60)
        self.assertEqual([(e["kind"], e["at"]) for e in events],
                         [("failed", T + 30), ("paid", T), ("invoice", T - 5)])
        self.assertEqual(events[0], {"at": T + 30, "kind": "failed", "plug_id": "p1",
                                     "amount_shannons": 300})

    def test_delivery_at_the_very_end_is_not_delivered(self):
        rows = [row(1, created=T - 5, claimed=T, ends=T + 30, seconds=30, delivered=T + 30)]
        self.assertEqual(kinds(rows, T + 60), ["failed", "paid", "invoice"])

    def test_delivery_just_before_the_end_is_on(self):
        rows = [row(1, created=T - 5, claimed=T, ends=T + 30, seconds=30, delivered=T + 29)]
        self.assertEqual(kinds(rows, T + 60), ["ended", "on", "paid", "invoice"])

    def test_paid_and_never_delivered_by_the_end_is_not_delivered(self):
        rows = [row(1, state="claimed", created=T - 5, claimed=T, ends=T + 30, seconds=30)]
        self.assertEqual(kinds(rows, T + 29), ["paid", "invoice"])
        self.assertEqual(kinds(rows, T + 30), ["failed", "paid", "invoice"])

    def test_old_rows_without_delivery_time_use_payment_time(self):
        events = opview.activity([paid(1, T, delivered=None)], T + 10)
        self.assertEqual((events[0]["kind"], events[0]["at"]), ("on", T))

    def test_newest_first_and_limited_to_eight(self):
        rows = [paid(i, T + i * 1000) for i in range(1, 6)]
        events = opview.activity(rows, T + 9000)
        self.assertEqual(len(events), 8)
        self.assertEqual(events[0]["at"], T + 5000 + 120)
        self.assertEqual([e["at"] for e in events], sorted((e["at"] for e in events), reverse=True))


def channel(n, local, remote, state="ChannelReady"):
    return {"id": "0x" + f"{n:02x}" * 32, "state": state, "local_shannons": local,
            "remote_shannons": remote}


class NodeView(unittest.TestCase):
    def test_totals_and_three_largest_with_more(self):
        chans = [channel(i, i * 10, i * 100) for i in range(1, 7)]
        view = opview.node_view({"peers": 2, "channels": chans})
        self.assertEqual((view["state"], view["peers"], view["channel_count"], view["more"]),
                         ("ok", 2, 6, 3))
        self.assertEqual(view["can_receive_shannons"], 2100)
        self.assertEqual(view["holding_shannons"], 210)
        self.assertEqual([c["remote_shannons"] for c in view["channels"]], [600, 500, 400])

    def test_no_channels(self):
        view = opview.node_view({"peers": 0, "channels": []})
        self.assertEqual((view["channel_count"], view["channels"], view["more"],
                          view["can_receive_shannons"]), (0, [], 0, 0))

    def test_a_closing_channel_is_not_receivable(self):
        view = opview.node_view({"peers": 1, "channels": [
            channel(1, 5, 100), channel(2, 5, 900, state="ShuttingDown")]})
        self.assertEqual(view["can_receive_shannons"], 100)

    def test_ids_are_shortened(self):
        view = opview.node_view({"peers": 1, "channels": [channel(0xab, 1, 1)]})
        self.assertEqual(view["channels"][0]["id"], "0xabab…abab")

    def test_listed_channels_carry_only_the_four_fields(self):
        chan = dict(channel(1, 1, 1), pubkey="02deadbeef")
        view = opview.node_view({"peers": 1, "channels": [chan]})
        self.assertEqual(set(view["channels"][0]), {"id", "state", "local_shannons",
                                                    "remote_shannons"})


class Cache(unittest.TestCase):
    def setUp(self):
        self.t, self.calls, self.fail = 0.0, 0, False

    def fetch(self):
        self.calls += 1
        if self.fail:
            raise FnnError("down")
        return {"peers": self.calls, "channels": []}

    def cache(self, spawn=None):
        return opview.NodeCache(self.fetch, ttl_s=5.0, clock=lambda: self.t,
                                spawn=spawn or (lambda refresh: refresh()))

    def test_a_slow_failing_fetch_is_cached_from_when_it_finished(self):
        def slow():
            self.calls += 1
            self.t += 5                    # the node hung for a whole timeout
            raise FnnError("timed out")
        cache = opview.NodeCache(slow, ttl_s=5.0, clock=lambda: self.t,
                                 spawn=lambda refresh: refresh())
        cache.get()
        self.t += 1
        self.assertEqual(cache.get(), {"state": "down"})
        self.assertEqual(self.calls, 1)

    def test_get_never_waits_for_a_refresh_in_flight(self):
        waiting = []
        cache = self.cache(spawn=waiting.append)
        self.assertEqual(cache.get(), {"state": "down"})       # nothing known yet
        self.assertEqual(cache.get(), {"state": "down"})
        self.assertEqual((self.calls, len(waiting)), (0, 1))   # one refresh, not one per caller
        waiting.pop()()
        self.assertEqual(cache.get()["state"], "ok")
        self.assertEqual(len(waiting), 0)

    def test_keeps_the_last_view_while_refreshing(self):
        waiting = []
        spawn = [lambda refresh: refresh()]
        cache = self.cache(spawn=lambda refresh: spawn[0](refresh))
        first = cache.get()
        spawn[0], self.t = waiting.append, 9
        self.assertEqual(cache.get(), first)
        self.assertEqual(len(waiting), 1)

    def test_any_fetch_failure_is_down_not_an_exception(self):
        def broken():
            raise RuntimeError("IncompleteRead")
        cache = opview.NodeCache(broken, clock=lambda: self.t, spawn=lambda refresh: refresh())
        self.assertEqual(cache.get(), {"state": "down"})

    def test_the_default_refresh_runs_off_the_calling_thread(self):
        import threading
        seen, done = [], threading.Event()

        def fetch():
            seen.append(threading.current_thread())
            done.set()
            return {"peers": 1, "channels": []}
        opview.NodeCache(fetch).get()
        self.assertTrue(done.wait(2))
        self.assertIsNot(seen[0], threading.current_thread())

    def test_reuses_within_ttl(self):
        cache = self.cache()
        first = cache.get()
        self.t = 4.9
        self.assertEqual(cache.get(), first)
        self.assertEqual(self.calls, 1)

    def test_refetches_after_ttl(self):
        cache = self.cache()
        cache.get()
        self.t = 5.0
        self.assertEqual(cache.get()["peers"], 2)

    def test_a_node_error_is_down_and_is_cached(self):
        self.fail = True
        cache = self.cache()
        self.assertEqual(cache.get(), {"state": "down"})
        self.t = 3
        self.assertEqual(cache.get(), {"state": "down"})
        self.assertEqual(self.calls, 1)

    def test_it_recovers_when_the_node_returns(self):
        self.fail = True
        cache = self.cache()
        cache.get()
        self.fail, self.t = False, 6
        self.assertEqual(cache.get()["state"], "ok")


class Snapshot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(os.path.join(tmp.name, "l.db"))
        self.addCleanup(self.ledger.close)

    def add(self, n, plug, created, amount=300):
        h = "0x" + f"{n:02x}" * 32
        self.ledger.add_pending(payment_hash=h, plug_id=plug, product_id="m2", seconds=120,
                                amount_shannons=amount, invoice="fibt1secretinvoice",
                                created_at=created, expires_at=created + 600)
        return h

    def snap(self, now, phase="selling", **kw):
        args = dict(ledger=self.ledger, health=OK, node={"state": "down"}, now=now,
                    board=["p1", "p4"], for_sale={"p1"}, phase=phase, sales_open=True)
        args.update(kw)
        return opview.snapshot(**args)

    def test_shape_matches_the_spec(self):
        h = self.add(1, "p1", T)
        self.ledger.claim(h, T + 1)
        self.ledger.mark_delivered("p1", [h], T + 3)
        s = self.snap(T + 10.7)
        self.assertEqual(set(s), {"now", "phase", "sales_open", "today", "sockets",
                                  "activity", "node"})
        self.assertEqual((s["now"], s["phase"], s["sales_open"]), (T + 10, "selling", True))
        self.assertEqual(set(s["sockets"][0]), {"plug_id", "for_sale", "remaining_s", "bought_s",
                                                "waiting", "link"})
        self.assertEqual(s["sockets"][0]["remaining_s"], 111)
        self.assertEqual(s["sockets"][1], {"plug_id": "p4", "for_sale": False})
        self.assertEqual([e["kind"] for e in s["activity"]], ["on", "paid", "invoice"])
        json.dumps(s)

    def test_starting_names_what_it_waits_for(self):
        s = self.snap(T, phase="plugs")
        self.assertEqual((s["phase"], s["waiting_for"]), ("starting", "plugs"))
        self.assertEqual(self.snap(T, phase="clock")["waiting_for"], "clock")
        self.assertNotIn("waiting_for", self.snap(T))

    def test_today_uses_local_midnight(self):
        midnight = opview.local_midnight(T)
        self.assertLessEqual(midnight, T)
        self.assertLess(T - midnight, 86400 + 3600)
        self.assertEqual(opview.local_midnight(midnight), midnight)
        before, after = self.add(1, "p1", midnight - 50, 111), self.add(2, "p1", midnight, 222)
        self.ledger.claim(before, midnight - 1)
        self.ledger.claim(after, midnight)
        self.assertEqual(self.snap(midnight + 5)["today"], {"amount_shannons": 222, "sessions": 1})

    def test_a_paid_run_survives_a_flood_of_newer_invoices(self):
        h = self.add(1, "p1", T)
        self.ledger.claim(h, T)
        self.ledger.mark_delivered("p1", [h], T + 1)
        for i in range(2, 252):                             # 250 newer unpaid invoices
            self.ledger.add_pending(payment_hash="0x" + f"{i:064x}", plug_id="p1",
                                    product_id="m2", seconds=30, amount_shannons=1,
                                    invoice="i", created_at=T + 1, expires_at=T + 2)
        socket = self.snap(T + 20)["sockets"][0]
        self.assertEqual((socket["remaining_s"], socket["bought_s"]), (100, 120))

    def test_sales_closed_is_reported(self):
        self.assertIs(self.snap(T, sales_open=False)["sales_open"], False)

    def test_carries_no_invoice_strings(self):
        self.add(1, "p1", T)
        self.assertNotIn("secretinvoice", json.dumps(self.snap(T + 1)))


if __name__ == "__main__":
    unittest.main()
