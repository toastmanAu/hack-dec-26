"""PlugLink: one authenticated exchange with a plug through the dongle (design §4.1).

The rule under test: a command either returns a result the plug provably sent for
THIS exchange, or raises DeviceError. It never guesses, and it never sends an
additive unlock twice."""
import unittest

from outlet import proto
from outlet.gateway import DeviceError, PlugLink
from tests.fakes import MAC, FakePlug, FakeRadio

KEY = bytes(range(32))


def make(plug_id=1):
    plug = FakePlug(KEY, plug_id)
    radio = FakeRadio(plug)
    return plug, radio, PlugLink(radio, plug_id, MAC, KEY, reply_timeout_s=0.01)


class HappyPath(unittest.TestCase):
    def test_unlock_applies_once_and_returns_remaining(self):
        plug, radio, link = make()
        self.assertEqual(link.unlock(30), (0, 30))
        self.assertEqual(plug.unlocks, [30])

    def test_status_reads_remaining(self):
        plug, radio, link = make()
        plug.remaining = 77
        self.assertEqual(link.status(), 77)

    def test_refusal_is_returned_not_raised(self):
        plug, radio, link = make()
        plug.remaining = 28800
        self.assertEqual(link.unlock(30), (3, 28800))

    def test_lock_clears(self):
        plug, radio, link = make()
        plug.remaining = 50
        self.assertEqual(link.lock(), (0, 0))


class LostFrames(unittest.TestCase):
    def test_lost_hello_is_retried(self):
        plug, radio, link = make()
        radio.drop_to_plug = {0}
        self.assertEqual(link.unlock(30), (0, 30))
        self.assertEqual(plug.unlocks, [30])

    def test_lost_nonce_reply_is_retried(self):
        plug, radio, link = make()
        radio.drop_from_plug = {0}
        self.assertEqual(link.unlock(30), (0, 30))

    def test_plug_unreachable_raises_after_bounded_attempts(self):
        plug, radio, link = make()
        radio.drop_to_plug = set(range(100))
        with self.assertRaises(DeviceError):
            link.status()
        self.assertLessEqual(len(radio.sent), 3)

    def test_lost_result_of_unlock_raises_and_never_resends_the_unlock(self):
        # The unlock DID apply; only the reply was lost. Sending again would double-grant.
        plug, radio, link = make()
        radio.drop_from_plug = {1}                     # reply 0 = NONCE, reply 1 = RESULT
        with self.assertRaises(DeviceError):
            link.unlock(30)
        self.assertEqual(plug.unlocks, [30])
        cmds = [f for _, f in radio.sent if f[1] == proto.CMD]
        self.assertEqual(len(cmds), 1)

    def test_lost_unlock_cmd_raises_and_is_not_resent(self):
        # From here we cannot tell "CMD lost" from "RESULT lost", so both are ambiguous.
        plug, radio, link = make()
        radio.drop_to_plug = {1}                       # send 0 = HELLO, send 1 = CMD
        with self.assertRaises(DeviceError):
            link.unlock(30)
        self.assertEqual(plug.unlocks, [])
        self.assertEqual(len([f for _, f in radio.sent if f[1] == proto.CMD]), 1)

    def test_lost_result_of_status_is_retried(self):
        # Status changes nothing, so it is safe to run the whole exchange again.
        plug, radio, link = make()
        plug.remaining = 12
        radio.drop_from_plug = {1}
        self.assertEqual(link.status(), 12)


class Forgery(unittest.TestCase):
    def test_result_with_bad_tag_is_a_device_error(self):
        plug, radio, link = make()
        radio.mangle_reply = lambda r: r if r[1] != proto.RESULT else r[:-1] + bytes([r[-1] ^ 1])
        with self.assertRaises(DeviceError):
            link.unlock(30)

    def test_forged_remaining_is_a_device_error(self):
        plug, radio, link = make()

        def lie(reply):                                 # claim 9999 s remaining, keep the tag
            return reply if reply[1] != proto.RESULT else reply[:5] + (9999).to_bytes(4, "big") + reply[9:]
        radio.mangle_reply = lie
        with self.assertRaises(DeviceError):
            link.status()

    def test_spoofed_nonce_from_the_plugs_mac_costs_one_retry_for_status(self):
        # An attacker who spoofs the plug's MAC gets a fake NONCE in first. The link uses
        # it, the plug stays silent (wrong nonce), and the idempotent status tries again.
        plug, radio, link = make()
        plug.remaining = 5
        radio.inject_before_reply = [(MAC, b"\x01\x02\x00\x01" + bytes(16))]
        self.assertEqual(link.status(), 5)

    def test_spoofed_nonce_makes_unlock_fail_closed(self):
        plug, radio, link = make()
        radio.inject_before_reply = [(MAC, b"\x01\x02\x00\x01" + bytes(16))]
        with self.assertRaises(DeviceError):
            link.unlock(30)
        self.assertEqual(plug.unlocks, [])

    def test_garbage_frames_before_the_real_reply_are_skipped(self):
        plug, radio, link = make()
        plug.remaining = 5
        radio.inject_before_reply = [(MAC, b""), (MAC, b"\x01\x04junk"), (MAC, bytes(41))]
        self.assertEqual(link.status(), 5)
        self.assertEqual(len([f for _, f in radio.sent if f[1] == proto.HELLO]), 1)

    def test_frames_from_another_mac_are_ignored(self):
        plug, radio, link = make()
        plug.remaining = 9
        other = b"\x99" * 6
        radio.inject_before_reply = [(other, b"\x01\x02\x00\x01" + b"\xee" * 16)]
        self.assertEqual(link.status(), 9)
        hello_count = len([f for _, f in radio.sent if f[1] == proto.HELLO])
        self.assertEqual(hello_count, 1)               # the impostor's nonce was not adopted

    def test_stale_frames_from_an_earlier_exchange_are_flushed(self):
        plug, radio, link = make()
        plug.remaining = 3
        radio.inbox.append((MAC, b"\x01\x02\x00\x01" + b"\x55" * 16))   # left over NONCE
        self.assertEqual(link.status(), 3)
        self.assertEqual(len([f for _, f in radio.sent if f[1] == proto.HELLO]), 1)


class Arguments(unittest.TestCase):
    def test_unlock_rejects_out_of_range_seconds_before_sending(self):
        plug, radio, link = make()
        for bad in (-1, 2 ** 32, 1.5, "30", True):
            with self.assertRaises(ValueError):
                link.unlock(bad)
        self.assertEqual(radio.sent, [])


if __name__ == "__main__":
    unittest.main()


class SharedRadio(unittest.TestCase):
    """One dongle serves every plug and several threads (HTTP checkout, settle loop)."""

    def test_whole_exchange_runs_under_the_shared_lock(self):
        import threading
        plug = FakePlug(KEY)
        radio = FakeRadio(plug)
        lock = threading.Lock()
        held = []
        real_send = radio.send
        radio.send = lambda mac, frame: (held.append(lock.locked()), real_send(mac, frame))[1]
        link = PlugLink(radio, 1, MAC, KEY, reply_timeout_s=0.01, lock=lock)
        link.status()
        self.assertEqual(held, [True, True])           # HELLO and CMD both inside the lock
        self.assertFalse(lock.locked())

    def test_lock_is_released_when_the_exchange_fails(self):
        import threading
        plug, radio, _ = make()
        radio.drop_to_plug = set(range(100))
        lock = threading.Lock()
        link = PlugLink(radio, 1, MAC, KEY, reply_timeout_s=0.01, lock=lock)
        with self.assertRaises(DeviceError):
            link.status()
        self.assertFalse(lock.locked())

    def test_radio_failure_is_a_device_error(self):
        from outlet.gateway import RadioError

        class Unplugged:
            def send(self, mac, frame):
                raise RadioError("serial port closed")

            def recv(self, timeout_s):
                raise RadioError("serial port closed")
        link = PlugLink(Unplugged(), 1, MAC, KEY, reply_timeout_s=0.01)
        with self.assertRaises(DeviceError):
            link.unlock(30)
        with self.assertRaises(DeviceError):
            link.status()
