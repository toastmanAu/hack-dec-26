"""Ledger (design §5.1): the record of what each plug is owed.

pending -> claimed -> unlocked | failed ;  pending -> expired
"""
import os
import tempfile
import threading
import unittest

from outlet.ledger import Ledger

H1, H2, H3 = "0x" + "11" * 32, "0x" + "22" * 32, "0x" + "33" * 32


class LedgerCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "ledger.db")
        self.ledger = Ledger(self.path)
        self.addCleanup(lambda: self.ledger.close())

    def add(self, payment_hash, plug="p1", seconds=60, created_at=1000, expires_at=1120):
        self.ledger.add_pending(payment_hash=payment_hash, plug_id=plug, product_id="m1",
                                seconds=seconds, amount_shannons=100, invoice="fibt1...",
                                created_at=created_at, expires_at=expires_at)


class Pending(LedgerCase):
    def test_new_session_is_pending(self):
        self.add(H1)
        row = self.ledger.get(H1)
        self.assertEqual((row["state"], row["plug_id"], row["seconds"], row["ends_at"]),
                         ("pending", "p1", 60, None))
        self.assertEqual([r["payment_hash"] for r in self.ledger.pending()], [H1])

    def test_duplicate_payment_hash_is_refused(self):
        self.add(H1)
        with self.assertRaises(ValueError):
            self.add(H1)

    def test_get_unknown_returns_none(self):
        self.assertIsNone(self.ledger.get(H1))

    def test_expire_only_touches_pending(self):
        self.add(H1)
        self.add(H2)
        self.ledger.claim(H1, now=1010)
        self.assertFalse(self.ledger.expire(H1))          # claimed: must not be expired
        self.assertTrue(self.ledger.expire(H2))
        self.assertEqual(self.ledger.get(H1)["state"], "claimed")
        self.assertEqual(self.ledger.get(H2)["state"], "expired")
        self.assertEqual(self.ledger.pending(), [])

    def test_pending_can_filter_by_plug(self):
        self.add(H1, plug="p1")
        self.add(H2, plug="p2")
        self.assertEqual([r["payment_hash"] for r in self.ledger.pending("p2")], [H2])


class Claim(LedgerCase):
    def test_claim_fixes_the_end_time_from_now(self):
        self.add(H1, seconds=60)
        self.assertEqual(self.ledger.claim(H1, now=1010), 1070)
        self.assertEqual(self.ledger.get(H1)["state"], "claimed")
        self.assertEqual(self.ledger.paid_until("p1"), 1070)

    def test_second_claim_of_the_same_payment_loses(self):
        self.add(H1, seconds=60)
        self.assertEqual(self.ledger.claim(H1, now=1010), 1070)
        self.assertIsNone(self.ledger.claim(H1, now=1011))
        self.assertEqual(self.ledger.paid_until("p1"), 1070)   # not 1130

    def test_claim_of_expired_or_unknown_loses(self):
        self.add(H1)
        self.ledger.expire(H1)
        self.assertIsNone(self.ledger.claim(H1, now=1010))
        self.assertIsNone(self.ledger.claim(H2, now=1010))
        self.assertEqual(self.ledger.paid_until("p1"), 0)

    def test_back_to_back_claims_chain_their_end_times(self):
        self.add(H1, seconds=60)
        self.add(H2, seconds=30)
        self.assertEqual(self.ledger.claim(H1, now=1000), 1060)
        self.assertEqual(self.ledger.claim(H2, now=1010), 1090)   # starts when H1 ends

    def test_claim_after_earlier_session_finished_starts_from_now(self):
        self.add(H1, seconds=60)
        self.add(H2, seconds=30)
        self.ledger.claim(H1, now=1000)
        self.assertEqual(self.ledger.claim(H2, now=5000), 5030)

    def test_plugs_do_not_chain_onto_each_other(self):
        self.add(H1, plug="p1", seconds=600)
        self.add(H2, plug="p2", seconds=30)
        self.ledger.claim(H1, now=1000)
        self.assertEqual(self.ledger.claim(H2, now=1000), 1030)
        self.assertEqual(self.ledger.paid_until("p2"), 1030)

    def test_claim_survives_close_and_reopen(self):
        self.add(H1, seconds=60)
        self.ledger.claim(H1, now=1010)
        self.ledger.close()
        self.ledger = Ledger(self.path)
        self.assertEqual(self.ledger.get(H1)["state"], "claimed")
        self.assertEqual(self.ledger.paid_until("p1"), 1070)

    def test_parallel_claims_of_one_payment_yield_exactly_one_winner(self):
        self.add(H1, seconds=60)
        results = []
        barrier = threading.Barrier(8)

        def go():
            barrier.wait()
            results.append(self.ledger.claim(H1, now=1010))
        threads = [threading.Thread(target=go) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(r for r in results if r is not None), [1070])

    def test_two_connections_cannot_both_claim(self):
        # A second process on the same file (e.g. a stray second service) also loses.
        self.add(H1, seconds=60)
        other = Ledger(self.path)
        self.addCleanup(other.close)
        self.assertEqual(self.ledger.claim(H1, now=1010), 1070)
        self.assertIsNone(other.claim(H1, now=1010))


class Delivery(LedgerCase):
    def test_open_claims_lists_claimed_only_for_that_plug(self):
        self.add(H1, plug="p1")
        self.add(H2, plug="p1")
        self.add(H3, plug="p2")
        self.ledger.claim(H1, now=1000)
        self.ledger.claim(H3, now=1000)
        self.assertEqual([r["payment_hash"] for r in self.ledger.open_claims("p1")], [H1])

    def test_mark_unlocked_closes_claims_and_keeps_paid_until(self):
        self.add(H1, seconds=60)
        self.ledger.claim(H1, now=1000)
        self.ledger.mark_delivered("p1", [H1], 1005)
        self.assertEqual(self.ledger.get(H1)["state"], "unlocked")
        self.assertEqual(self.ledger.open_claims("p1"), [])
        self.assertEqual(self.ledger.paid_until("p1"), 1060)

    def test_failed_claims_stop_counting_towards_paid_until(self):
        self.add(H1, seconds=60)
        self.add(H2, seconds=30)
        self.ledger.claim(H1, now=1000)
        self.ledger.claim(H2, now=1000)                 # ends 1090
        self.ledger.mark_failed("p1", [H2])
        self.assertEqual(self.ledger.get(H2)["state"], "failed")
        self.assertEqual(self.ledger.paid_until("p1"), 1060)

    def test_marking_only_moves_claimed_rows(self):
        self.add(H1)
        self.add(H2)
        self.ledger.claim(H1, now=1000)
        self.ledger.mark_delivered("p1", [H1], 1005)
        self.ledger.mark_failed("p1", [H1, H2])         # unlocked and pending: untouched
        self.assertEqual(self.ledger.get(H1)["state"], "unlocked")
        self.assertEqual(self.ledger.get(H2)["state"], "pending")

    def test_marking_ignores_rows_of_another_plug(self):
        self.add(H1, plug="p1")
        self.ledger.claim(H1, now=1000)
        self.ledger.mark_delivered("p2", [H1], 1005)
        self.assertEqual(self.ledger.get(H1)["state"], "claimed")


class OwedCap(LedgerCase):
    def test_sums_seconds_of_sessions_that_have_not_ended(self):
        self.add(H1, seconds=60)
        self.add(H2, seconds=30)
        self.add(H3, seconds=500)                       # never claimed: does not count
        self.ledger.claim(H1, now=1000)                 # ends 1060
        self.ledger.claim(H2, now=1000)                 # ends 1090
        self.ledger.mark_delivered("p1", [H1], 1005)
        self.assertEqual(self.ledger.unfinished_seconds("p1", now=1000), 90)
        self.assertEqual(self.ledger.unfinished_seconds("p1", now=1060), 30)   # H1 has ended
        self.assertEqual(self.ledger.unfinished_seconds("p1", now=1090), 0)
        self.assertEqual(self.ledger.unfinished_seconds("p2", now=1000), 0)

    def test_failed_sessions_do_not_count(self):
        self.add(H1, seconds=60)
        self.ledger.claim(H1, now=1000)
        self.ledger.mark_failed("p1", [H1])
        self.assertEqual(self.ledger.unfinished_seconds("p1", now=1000), 0)


class Durability(LedgerCase):
    def test_database_runs_wal_with_full_sync(self):
        self.assertEqual(self.ledger.pragma("journal_mode"), "wal")
        self.assertEqual(self.ledger.pragma("synchronous"), 2)      # 2 = FULL


if __name__ == "__main__":
    unittest.main()


_OLD_SCHEMA = """
CREATE TABLE sessions (
    payment_hash    TEXT PRIMARY KEY,
    plug_id         TEXT NOT NULL,
    product_id      TEXT NOT NULL,
    seconds         INTEGER NOT NULL CHECK (seconds > 0),
    amount_shannons INTEGER NOT NULL,
    invoice         TEXT NOT NULL,
    state           TEXT NOT NULL CHECK (state IN ('pending','claimed','unlocked','failed','expired')),
    created_at      INTEGER NOT NULL,
    expires_at      INTEGER NOT NULL,
    claimed_at      INTEGER,
    ends_at         INTEGER
);
"""


class OperatorQueries(LedgerCase):
    def test_delivery_time_is_recorded(self):
        self.add(H1, seconds=120)
        self.ledger.claim(H1, 1000)
        self.ledger.mark_delivered("p1", [H1], 1003)
        self.assertEqual(self.ledger.get(H1)["delivered_at"], 1003)

    def test_an_undelivered_session_has_no_delivery_time(self):
        self.add(H1)
        self.ledger.claim(H1, 1000)
        self.assertIsNone(self.ledger.get(H1)["delivered_at"])

    def test_an_old_database_gains_the_column_and_keeps_its_rows(self):
        import sqlite3
        path = os.path.join(self.dir.name, "old.db")
        db = sqlite3.connect(path)
        db.executescript(_OLD_SCHEMA)
        db.execute("INSERT INTO sessions VALUES (?, 'p1', 'm1', 60, 100, 'fibt1', 'unlocked',"
                   " 1000, 1120, 1001, 1061)", (H1,))
        db.commit()
        db.close()
        ledger = Ledger(path)
        self.addCleanup(ledger.close)
        row = ledger.get(H1)
        self.assertIsNone(row["delivered_at"])
        self.assertEqual((row["state"], row["ends_at"]), ("unlocked", 1061))

    def test_opening_twice_does_not_fail(self):
        self.ledger.close()
        self.ledger = Ledger(self.path)
        self.add(H1)
        self.assertEqual(self.ledger.get(H1)["state"], "pending")

    def test_recent_sessions_is_newest_first_and_bounded(self):
        for i in range(1, 6):
            self.add("0x" + f"{i:02x}" * 32, created_at=i)
        self.assertEqual([r["created_at"] for r in self.ledger.recent_sessions(3)], [5, 4, 3])
        self.assertIn("delivered_at", self.ledger.recent_sessions(1)[0])

    def test_taken_since_counts_every_claimed_payment(self):
        H4 = "0x" + "44" * 32
        self.ledger.add_pending(payment_hash=H1, plug_id="p1", product_id="m1", seconds=60,
                                amount_shannons=300, invoice="i", created_at=90, expires_at=999)
        self.ledger.add_pending(payment_hash=H2, plug_id="p2", product_id="m1", seconds=60,
                                amount_shannons=500, invoice="i", created_at=190, expires_at=999)
        self.add(H3)                                       # stays pending
        self.ledger.add_pending(payment_hash=H4, plug_id="p3", product_id="m1", seconds=60,
                                amount_shannons=7000, invoice="i", created_at=40, expires_at=999)
        self.ledger.claim(H1, 100)
        self.ledger.mark_delivered("p1", [H1], 101)
        self.ledger.claim(H2, 200)
        self.ledger.mark_failed("p2", [H2])
        self.ledger.claim(H4, 50)
        self.assertEqual(self.ledger.taken_since(100), (800, 2))

    def test_taken_since_with_nothing_is_zero(self):
        self.assertEqual(self.ledger.taken_since(0), (0, 0))

    def test_paid_sessions_are_only_those_that_give_time_latest_end_first(self):
        hashes = ["0x" + f"{i:02x}" * 32 for i in range(1, 6)]
        for i, h in enumerate(hashes):
            self.add(h, created_at=i, expires_at=10_000)
        self.ledger.claim(hashes[0], 100)                    # ends 160, delivered
        self.ledger.mark_delivered("p1", [hashes[0]], 101)
        self.ledger.claim(hashes[1], 110)                    # ends 220, still claimed
        self.ledger.claim(hashes[2], 120)                    # ends 280, then failed
        self.ledger.mark_failed("p1", [hashes[2]])
        self.ledger.expire(hashes[3])                        # never paid; hashes[4] pending
        self.assertEqual([r["ends_at"] for r in self.ledger.paid_sessions()], [220, 160])
        self.assertEqual([r["ends_at"] for r in self.ledger.paid_sessions(1)], [220])
