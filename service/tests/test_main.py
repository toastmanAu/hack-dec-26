import os
import tempfile
import threading
import unittest

from outlet import main


class FakeSettler:
    def __init__(self):
        self.calls, self.fail_settle, self.reconcile_results = [], False, []

    def settle_pass(self):
        self.calls.append("settle")
        if self.fail_settle:
            raise RuntimeError("boom")

    def reconcile_all(self, force=False):
        self.calls.append("force" if force else "reconcile")
        return self.reconcile_results.pop(0) if self.reconcile_results else True


class FakeCheckout:
    enabled = True


class ClockSyncTest(unittest.TestCase):
    def _run(self, stdout, returncode=0):
        class Done:
            pass
        done = Done()
        done.stdout, done.returncode = stdout, returncode
        return lambda *a, **k: done

    def test_yes_means_synced(self):
        self.assertTrue(main.clock_synced(self._run("yes\n")))

    def test_anything_else_means_not_synced(self):
        self.assertFalse(main.clock_synced(self._run("no\n")))
        self.assertFalse(main.clock_synced(self._run("", 1)))
        self.assertFalse(main.clock_synced(self._run("yes\n", 1)))

    def test_a_missing_tool_means_not_synced(self):
        def missing(*a, **k):
            raise OSError("no timedatectl")
        self.assertFalse(main.clock_synced(missing))


class WaitUntilTest(unittest.TestCase):
    def test_returns_at_once_when_ready(self):
        slept = []
        self.assertTrue(main.wait_until(lambda: True, "x", sleep=slept.append, log=lambda m: None))
        self.assertEqual(slept, [])

    def test_backs_off_then_holds_the_last_delay(self):
        answers = [False] * 7 + [True]
        slept, logged = [], []
        main.wait_until(lambda: answers.pop(0), "the plug", sleep=slept.append, log=logged.append,
                        delays=(1, 2, 5))
        self.assertEqual(slept, [1, 2, 5, 5, 5, 5, 5])
        self.assertIn("the plug", logged[0])

    def test_gives_up_when_stopped(self):
        stop = threading.Event()
        def sleep(_):
            stop.set()
        self.assertFalse(main.wait_until(lambda: False, "x", sleep=sleep, log=lambda m: None, stop=stop))

    def test_a_raising_check_counts_as_not_ready_and_is_logged(self):
        answers = [RuntimeError("bad"), True]
        def check():
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        logged = []
        self.assertTrue(main.wait_until(check, "x", sleep=lambda s: None, log=logged.append))
        self.assertTrue(any("bad" in m for m in logged))


class TickTest(unittest.TestCase):
    def setUp(self):
        self.settler, self.checkout, self.logged = FakeSettler(), FakeCheckout(), []
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.off = os.path.join(self.dir.name, "sales-off")

    def _tick(self, n):
        main.tick(self.settler, self.checkout, n, self.off, self.logged.append)

    def test_settles_then_reconciles(self):
        self._tick(1)
        self.assertEqual(self.settler.calls, ["settle", "reconcile"])

    def test_every_tenth_tick_forces_a_reconcile(self):
        for n in range(1, 21):
            self._tick(n)
        forced = [i for i, c in enumerate(self.settler.calls[1::2], 1) if c == "force"]
        self.assertEqual(forced, [10, 20])

    def test_tick_zero_is_not_forced(self):
        # boot already did a forced reconcile
        self._tick(0)
        self.assertEqual(self.settler.calls, ["settle", "reconcile"])

    def test_a_failing_settle_is_logged_and_reconcile_still_runs(self):
        self.settler.fail_settle = True
        self._tick(1)
        self.assertEqual(self.settler.calls, ["settle", "reconcile"])
        self.assertTrue(any("boom" in m for m in self.logged))

    def test_sales_follow_the_off_file(self):
        self._tick(1)
        self.assertTrue(self.checkout.enabled)
        open(self.off, "w").close()
        self._tick(2)
        self.assertFalse(self.checkout.enabled)
        os.remove(self.off)
        self._tick(3)
        self.assertTrue(self.checkout.enabled)

    def test_no_off_file_configured_leaves_sales_on(self):
        main.tick(self.settler, self.checkout, 1, None, self.logged.append)
        self.assertTrue(self.checkout.enabled)


class RunLoopTest(unittest.TestCase):
    def test_runs_until_stopped_and_counts_ticks(self):
        settler, stop, waits = FakeSettler(), threading.Event(), []
        def wait(seconds):
            waits.append(seconds)
            if len(waits) == 12:
                stop.set()
        main.run_loop(settler, FakeCheckout(), stop, None, log=lambda m: None, wait=wait)
        self.assertEqual(settler.calls.count("settle"), 12)
        self.assertEqual(settler.calls.count("force"), 1)
        self.assertEqual(set(waits), {main.TICK_S})


if __name__ == "__main__":
    unittest.main()


class Conf:
    operator_port = 8751
    static_dir = "/nowhere"
    listen_host = "0.0.0.0"


class StartOperatorTest(unittest.TestCase):
    def setUp(self):
        self.logs, self.served = [], []

    def serve(self, app, host, port, **kwargs):
        self.served.append((app, host, port))
        return "server"

    def start(self, conf=Conf, serve=None):
        return main.start_operator(conf, lambda: {}, self.logs.append, serve=serve or self.serve)

    def test_operator_listener_binds_loopback(self):
        self.assertEqual(self.start(), "server")
        self.assertEqual(self.served[0][1:], ("127.0.0.1", 8751))
        self.assertEqual(main.OPERATOR_HOST, "127.0.0.1")

    def test_it_serves_the_operator_app_not_the_customer_one(self):
        self.start()
        self.assertEqual(type(self.served[0][0]).__name__, "OperatorApp")

    def test_no_operator_port_means_no_listener(self):
        class NoPort(Conf):
            operator_port = None
        self.assertIsNone(self.start(NoPort))
        self.assertEqual(self.served, [])

    def test_a_port_in_use_is_logged_and_selling_continues(self):
        def busy(*args, **kwargs):
            raise OSError(98, "Address already in use")
        self.assertIsNone(self.start(serve=busy))
        self.assertEqual(len(self.logs), 1)
        self.assertIn("operator", self.logs[0])


class PhaseTest(unittest.TestCase):
    def test_starts_waiting_for_the_clock(self):
        self.assertEqual(main.Phase().value, "clock")


class FakeServer:
    def __init__(self, name, log):
        self.name, self.log = name, log

    def shutdown_and_close(self):
        self.log.append(f"closed {self.name}")


class RunTest(unittest.TestCase):
    """run(): the whole start-up, with a fake node, a fake radio and a model plug."""

    def setUp(self):
        from tests.fake_fnn import FakeFnn
        from tests.fakes import MAC, FakePlug, FakeRadio
        self.node = FakeFnn()
        self.addCleanup(self.node.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        key = bytes(range(32))
        self.radio = FakeRadio(FakePlug(key))
        self.radio.close = lambda: self.events.append("closed radio")
        self.events, self.logs, self.stop = [], [], threading.Event()
        self.snapshots = {}
        self.fail_customer = False

        class Conf:
            ledger_path = os.path.join(tmp.name, "ledger.db")
            fnn_url, fnn_token = self.node.url, "t"
            plugs = {"p1": {"radio_id": 1, "mac": MAC, "key": key}}
            products = {"s30": {"label": "30 s", "seconds": 30, "amount_shannons": 100}}
            static_dir = tmp.name
            listen_host, listen_port = "127.0.0.1", 8750
            operator_port, board_sockets = 8751, ("p1",)
            require_clock_sync, sales_off_file = False, None
        self.conf = Conf

    def serve(self, app, host, port, **kwargs):
        name = "operator" if port == 8751 else "customer"
        self.events.append(f"served {name}")
        if name == "operator":
            self.operator = app
        else:
            if self.fail_customer:
                raise OSError(98, "Address already in use")
            self.stop.set()                        # selling has begun: end the loop
        self.snapshots[name] = self.snapshot()
        return FakeServer(name, self.events)

    def snapshot(self):
        import json
        return json.loads(self.operator.handle("GET", "/api/operator", b"")[2])

    def run_it(self):
        return main.run(self.conf, self.stop, self.radio, serve=self.serve, log=self.logs.append)

    def test_the_operator_screen_is_up_before_the_customer_page(self):
        self.assertEqual(self.run_it(), 0)
        self.assertEqual(self.events[:2], ["served operator", "served customer"])
        self.assertEqual(self.snapshots["operator"]["phase"], "starting")

    def test_the_customer_page_opens_only_after_the_plugs_answered(self):
        self.run_it()
        at_open = self.snapshots["customer"]
        self.assertEqual((at_open["phase"], at_open["waiting_for"]), ("starting", "plugs"))
        self.assertEqual(at_open["sockets"][0]["link"]["state"], "ok")

    def test_the_screen_says_selling_once_the_customer_page_is_open(self):
        phases = []
        loop = main.run_loop
        self.addCleanup(setattr, main, "run_loop", loop)
        main.run_loop = lambda *a, **k: phases.append(self.snapshot()["phase"])
        self.run_it()
        self.assertEqual(phases, ["selling"])

    def test_everything_is_closed_on_the_way_out(self):
        self.run_it()
        self.assertEqual(sorted(self.events[2:]),
                         ["closed customer", "closed operator", "closed radio"])
        import sqlite3
        from outlet.ledger import Ledger            # the ledger was closed: it reopens cleanly
        Ledger(self.conf.ledger_path).close()

    def test_stopping_while_the_plugs_are_silent_never_opens_the_customer_page(self):
        self.radio.drop_to_plug = set(range(10_000))
        self.stop.set()
        self.assertEqual(self.run_it(), 0)
        self.assertEqual(self.events, ["served operator", "closed operator", "closed radio"])
        self.assertEqual(self.snapshots["operator"]["sockets"][0]["link"]["state"], "down")

    def test_a_customer_port_that_cannot_open_still_closes_the_operator_screen(self):
        self.fail_customer = True
        with self.assertRaises(OSError):
            self.run_it()
        self.assertEqual(self.events, ["served operator", "served customer",
                                       "closed operator", "closed radio"])
