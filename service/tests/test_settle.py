"""Settlement and reconcile (design §5.3), with the real ledger, fnn client and plug
link wired to a fake node, a fake radio and a model plug.

Reconcile's one rule: top the plug up to what the ledger says it is owed."""
import os
import tempfile
import unittest

from outlet.fnn import FnnClient
from outlet.gateway import PlugLink
from outlet.ledger import Ledger
from outlet.settle import Settler
from tests.fake_fnn import FakeFnn
from tests.fakes import MAC, FakePlug, FakeRadio

KEY = bytes(range(32))


class World(unittest.TestCase):
    """One plug 'p1'. self.now is the wall clock; tick() moves it and the plug together."""

    def setUp(self):
        self.now = 1_000_000
        self.node = FakeFnn()
        self.addCleanup(self.node.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = os.path.join(tmp.name, "ledger.db")
        self.ledger = Ledger(self.db_path)
        self.addCleanup(lambda: self.ledger.close())
        self.fnn = FnnClient(self.node.url, token="t", timeout_s=2)
        self.plug = FakePlug(KEY)
        self.radio = FakeRadio(self.plug)
        self.logs = []
        self.settler = self.make_settler()

    def make_settler(self):
        link = PlugLink(self.radio, 1, MAC, KEY, reply_timeout_s=0.01)
        return Settler(self.ledger, self.fnn, {"p1": link}, clock=lambda: self.now,
                       log=lambda msg: self.logs.append(msg))

    def tick(self, seconds):
        self.now += seconds
        self.plug.remaining = max(0, self.plug.remaining - seconds)

    def invoice(self, seconds=60, plug="p1"):
        inv = self.fnn.new_invoice(amount_shannons=100, description="d", expiry_s=120)
        self.ledger.add_pending(payment_hash=inv["payment_hash"], plug_id=plug, product_id="m1",
                                seconds=seconds, amount_shannons=100, invoice=inv["invoice"],
                                created_at=self.now, expires_at=self.now + 120)
        return inv["payment_hash"]

    def pay(self, payment_hash):
        self.node.set_status(payment_hash, "Paid")

    def state(self, payment_hash):
        return self.ledger.get(payment_hash)["state"]

    def run_pass(self):
        self.settler.settle_pass()
        self.settler.reconcile_all()


class Settlement(World):
    def test_paid_invoice_unlocks_exactly_once(self):
        h = self.invoice(60)
        self.pay(h)
        self.run_pass()
        self.run_pass()
        self.run_pass()
        self.assertEqual(self.plug.unlocks, [60])
        self.assertEqual(self.state(h), "unlocked")

    def test_unpaid_invoice_never_unlocks(self):
        h = self.invoice(60)
        for status in ("Open", "Received"):
            self.node.set_status(h, status)
            self.run_pass()
        self.assertEqual(self.plug.unlocks, [])
        self.assertEqual(self.state(h), "pending")

    def test_topup_extends(self):
        a = self.invoice(60)
        self.pay(a)
        self.run_pass()
        self.tick(10)
        b = self.invoice(30)
        self.pay(b)
        self.run_pass()
        self.assertEqual(self.plug.unlocks, [60, 30])
        self.assertEqual(self.plug.remaining, 80)

    def test_expired_and_cancelled_are_marked_expired(self):
        a, b = self.invoice(), self.invoice()
        self.node.set_status(a, "Expired")
        self.node.set_status(b, "Cancelled")
        self.run_pass()
        self.assertEqual((self.state(a), self.state(b)), ("expired", "expired"))
        self.assertEqual(self.plug.unlocks, [])

    def test_garbage_reply_for_one_invoice_does_not_stall_the_rest(self):
        bad, good = self.invoice(60), self.invoice(30)
        self.pay(good)
        self.node.override = lambda m, p: b"garbage" if p[0].get("payment_hash") == bad else None
        self.run_pass()
        self.assertEqual(self.state(bad), "pending")
        self.assertEqual(self.state(good), "unlocked")
        self.assertEqual(self.plug.unlocks, [30])

    def test_invoice_the_node_forgot_expires_locally_after_a_day(self):
        h = self.invoice()
        del self.node.invoices[h]                      # get_invoice -> "invoice not found"
        self.tick(120 + 86400 - 1)
        self.run_pass()
        self.assertEqual(self.state(h), "pending")     # not yet: fnn is the final word
        self.tick(2)
        self.run_pass()
        self.assertEqual(self.state(h), "expired")

    def test_node_down_never_expires_a_recent_invoice(self):
        h = self.invoice()
        self.node.fail_methods = {"get_invoice"}
        self.tick(3600)
        self.run_pass()
        self.assertEqual(self.state(h), "pending")

    def test_node_erroring_for_days_never_expires_an_invoice(self):
        # Only a clear "invoice not found" lets us give up. A sick node might still hold a payment.
        h = self.invoice()
        self.node.fail_methods = {"get_invoice"}
        self.tick(3 * 86400)
        self.run_pass()
        self.node.override = lambda m, p: b"garbage"
        self.run_pass()
        self.assertEqual(self.state(h), "pending")

    def test_paid_after_local_expiry_is_still_delivered(self):
        h = self.invoice(60)
        self.tick(500)                                 # local expires_at long gone
        self.pay(h)
        self.run_pass()
        self.assertEqual(self.plug.unlocks, [60])

    def test_plug_already_holding_more_than_owed_sends_nothing(self):
        self.plug.remaining = 28800 - 10               # plug nearly at its cap, ledger unaware
        h = self.invoice(60)
        self.pay(h)
        self.run_pass()
        # the plug already holds more than the ledger owes, so nothing needs sending
        self.assertEqual(self.state(h), "unlocked")
        self.assertEqual(self.plug.unlocks, [])

    def test_refused_unlock_marks_failed_and_logs_paid_but_not_delivered(self):
        h = self.invoice(60)
        self.pay(h)
        self.plug.refuse_with = 3                      # plug refuses although it has no time
        self.run_pass()
        self.assertEqual(self.state(h), "failed")
        self.assertTrue(any("PAID BUT NOT DELIVERED" in m for m in self.logs))
        self.plug.refuse_with = None
        self.run_pass()
        self.assertEqual(self.plug.unlocks, [])        # a failed claim is not retried

    def test_plug_down_at_payment_delivers_later_minus_the_outage(self):
        h = self.invoice(60)
        self.pay(h)
        self.radio.drop_to_plug = set(range(1000))     # plug unreachable
        self.run_pass()
        self.assertEqual(self.state(h), "claimed")
        self.tick(20)
        self.radio.drop_to_plug = set()
        self.run_pass()
        self.assertEqual(self.plug.unlocks, [40])      # T1: time ran from payment
        self.assertEqual(self.state(h), "unlocked")

    def test_unlock_applied_but_reply_lost_is_not_double_granted(self):
        h = self.invoice(60)
        self.pay(h)
        # replies: 0 NONCE(status) 1 RESULT(status) 2 NONCE(unlock) 3 RESULT(unlock) <- lost
        self.radio.drop_from_plug = {3}
        self.run_pass()
        self.assertEqual(self.plug.unlocks, [60])
        self.assertEqual(self.state(h), "claimed")     # ambiguous: stays open
        self.run_pass()
        self.assertEqual(self.plug.unlocks, [60])      # status showed the time is there
        self.assertEqual(self.state(h), "unlocked")

    def test_forged_result_neither_double_grants_nor_marks_unlocked(self):
        h = self.invoice(60)
        self.pay(h)
        self.radio.mangle_reply = lambda r: r if r[1] != 4 else r[:-1] + bytes([r[-1] ^ 1])
        self.run_pass()
        self.run_pass()
        self.assertEqual(self.state(h), "claimed")
        self.assertEqual(self.plug.unlocks, [])        # status never verified, so nothing was sent

    def test_plug_ending_three_seconds_short_is_within_tolerance(self):
        h = self.invoice(60)
        self.pay(h)
        self.run_pass()
        self.plug.remaining -= 3
        g = self.invoice(30)                           # opens a claim so reconcile runs
        self.pay(g)
        self.run_pass()
        self.assertEqual(self.plug.unlocks, [60, 33])  # tops up to exactly what is owed

    def test_three_seconds_short_sends_nothing_four_sends_four(self):
        h = self.invoice(60)
        self.pay(h)
        self.run_pass()
        self.plug.remaining -= 3
        self.settler.reconcile("p1", force=True)
        self.assertEqual(self.plug.unlocks, [60])
        self.plug.remaining -= 1
        self.settler.reconcile("p1", force=True)
        self.assertEqual(self.plug.unlocks, [60, 4])

    def test_claim_for_an_unconfigured_plug_does_not_block_others(self):
        h = self.invoice(60, plug="ghost")
        good = self.invoice(30)
        self.pay(h)
        self.pay(good)
        self.run_pass()
        self.assertEqual(self.state(good), "unlocked")
        self.assertEqual(self.state(h), "claimed")


class ReconcileAndBoot(World):
    def paid_session(self, seconds):
        h = self.invoice(seconds)
        self.pay(h)
        self.run_pass()
        return h

    def test_power_cut_restores_remaining_time(self):
        self.paid_session(600)
        self.tick(100)
        self.plug.remaining = 0                        # plug lost power and rebooted OFF
        self.plug.unlocks.clear()
        self.assertTrue(self.make_settler().reconcile("p1", force=True))
        self.assertEqual(self.plug.unlocks, [500])

    def test_service_only_restart_sends_nothing(self):
        self.paid_session(600)
        self.tick(100)
        self.plug.unlocks.clear()
        self.assertTrue(self.make_settler().reconcile("p1", force=True))
        self.assertEqual(self.plug.unlocks, [])

    def test_more_than_four_hours_is_restored_in_chunks(self):
        self.paid_session(14400)
        self.paid_session(10000)
        self.plug.remaining = 0
        self.plug.unlocks.clear()
        self.make_settler().reconcile("p1", force=True)
        self.assertEqual(self.plug.unlocks, [14400, 10000])

    def test_crash_after_claim_before_send_while_earlier_session_runs(self):
        self.paid_session(600)
        self.tick(100)
        h = self.invoice(300)
        self.pay(h)
        self.settler.settle_pass()                     # claimed... and the service dies here
        self.plug.unlocks.clear()
        self.make_settler().reconcile("p1", force=True)
        self.assertEqual(self.plug.unlocks, [300])     # only the missing part
        self.assertEqual(self.state(h), "unlocked")

    def test_plug_not_ready_at_boot_reports_retry(self):
        self.paid_session(600)
        self.plug.remaining = 0
        self.plug.unlocks.clear()
        self.radio.drop_to_plug = set(range(len(self.radio.sent), len(self.radio.sent) + 3))
        settler = self.make_settler()
        self.assertFalse(settler.reconcile("p1", force=True))
        self.assertTrue(settler.reconcile("p1", force=True))
        self.assertEqual(self.plug.unlocks, [600])

    def test_finished_sessions_are_not_restored(self):
        self.paid_session(60)
        self.tick(61)
        self.plug.unlocks.clear()
        self.make_settler().reconcile("p1", force=True)
        self.assertEqual(self.plug.unlocks, [])

    def test_empty_ledger_boot_is_silent(self):
        self.assertTrue(self.settler.reconcile("p1", force=True))
        self.assertEqual(self.plug.unlocks, [])
        self.assertEqual(self.logs, [])

    def test_unforced_reconcile_without_open_claims_does_not_touch_the_radio(self):
        self.paid_session(600)
        sent = len(self.radio.sent)
        self.settler.reconcile_all()
        self.assertEqual(len(self.radio.sent), sent)

    def test_clock_jumped_back_does_not_over_grant(self):
        # Wall clock steps back an hour: ledger now "owes" more than was ever paid for.
        self.paid_session(600)
        self.now -= 3600
        self.plug.unlocks.clear()
        self.make_settler().reconcile("p1", force=True)
        self.assertEqual(self.plug.unlocks, [])


if __name__ == "__main__":
    unittest.main()


class SettlementLog(World):
    """One line when a payment is claimed and one when its time is on the plug, so the
    journal on the Pi is a record of what was sold."""

    def test_paid_and_delivered_are_logged_once_each(self):
        h = self.invoice(60)
        self.pay(h)
        self.run_pass()
        self.run_pass()
        self.assertEqual(self.logs, [
            f"paid plug=p1 seconds=60 amount_shannons=100 session={h}",
            f"delivered plug=p1 remaining_s=60 sessions=['{h}']",
        ])

    def test_unpaid_invoice_logs_nothing(self):
        self.invoice(60)
        self.run_pass()
        self.assertEqual(self.logs, [])

    def test_unreachable_plug_logs_paid_but_not_delivered_until_it_answers(self):
        h = self.invoice(60)
        self.pay(h)
        self.radio.drop_to_plug = set(range(1000))     # plug unreachable
        self.run_pass()
        self.assertEqual(self.logs, [f"paid plug=p1 seconds=60 amount_shannons=100 session={h}"])
        self.radio.drop_to_plug = set()
        self.run_pass()
        self.assertEqual(len(self.logs), 2)
        self.assertTrue(self.logs[1].startswith("delivered plug=p1 "))


class DeliveryTime(World):
    def test_delivery_stamps_the_ledger_with_the_settlers_clock(self):
        h = self.invoice()
        self.pay(h)
        self.settler.settle_pass()
        self.now += 7
        self.settler.reconcile("p1")
        row = self.ledger.get(h)
        self.assertEqual((row["state"], row["delivered_at"]), ("unlocked", 1_000_007))


class LinkHealth(World):
    def health(self):
        return self.settler.link_health()["p1"]

    def lose_radio(self):
        self.radio.drop_to_plug = set(range(10_000))

    def restore_radio(self):
        self.radio.drop_to_plug = set()

    def poll(self):
        return self.settler.reconcile("p1", force=True)

    def test_a_plug_never_heard_is_down_with_unknown_age(self):
        self.assertEqual(self.settler.link_health(), {"p1": {"state": "down", "age_s": None}})

    def test_an_answer_makes_it_ok(self):
        self.assertTrue(self.poll())
        self.now += 4
        self.assertEqual(self.health(), {"state": "ok", "age_s": 4})

    def test_thirty_five_seconds_of_silence_is_down(self):
        # Checks come every 10 s; three in a row must be missed before the light goes red.
        self.poll()
        self.now += 35
        self.assertEqual(self.health(), {"state": "down", "age_s": 35})

    def test_thirty_four_seconds_is_not_down(self):
        self.poll()
        self.now += 34
        self.assertEqual(self.health(), {"state": "ok", "age_s": 34})

    def test_two_missed_checks_in_a_row_are_slow_not_down(self):
        self.poll()
        self.lose_radio()
        for _ in range(2):
            self.now += 11
            self.poll()
        self.assertEqual(self.health(), {"state": "slow", "age_s": 22})

    def test_one_failure_in_the_window_is_slow(self):
        self.lose_radio()
        self.assertFalse(self.poll())
        self.restore_radio()
        self.poll()
        self.assertEqual(self.health()["state"], "slow")

    def test_six_clean_answers_clear_slow(self):
        self.lose_radio()
        self.poll()
        self.restore_radio()
        for _ in range(5):
            self.poll()
        self.assertEqual(self.health()["state"], "slow")
        self.poll()
        self.assertEqual(self.health()["state"], "ok")

    def test_a_failure_does_not_refresh_the_age(self):
        self.poll()
        self.now += 12
        self.lose_radio()
        self.poll()
        self.assertEqual(self.health(), {"state": "slow", "age_s": 12})

    def test_an_unforced_idle_reconcile_records_nothing(self):
        self.assertTrue(self.settler.reconcile("p1"))
        self.assertEqual(self.health(), {"state": "down", "age_s": None})

    def test_a_refused_unlock_still_counts_as_an_answer(self):
        h = self.invoice()
        self.pay(h)
        self.settler.settle_pass()
        self.plug.refuse_with = 3
        self.settler.reconcile("p1")
        self.assertEqual(self.state(h), "failed")
        self.assertEqual(self.health(), {"state": "ok", "age_s": 0})
