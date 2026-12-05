"""Dongle: the serial transport under PlugLink, tested over a real pty (no mocks).
The test plays the dongle's side of the wire on the pty master."""
import os
import select
import time
import unittest

from outlet import proto
from outlet.dongle import Dongle, DongleError

MAC = bytes.fromhex("e072a1c2750c")
PLUG_MAC = bytes.fromhex("aabbccddeeff")


class DongleOverPty(unittest.TestCase):
    def setUp(self):
        self.master, slave = os.openpty()
        self.path = os.ttyname(slave)
        os.close(slave)
        self.dongle = Dongle(self.path)
        self.addCleanup(self.close_master)
        self.addCleanup(self.dongle.close)

    def close_master(self):
        if self.master is not None:
            os.close(self.master)
            self.master = None

    def wire_read(self, n, timeout=1.0):
        data, deadline = b"", time.monotonic() + timeout
        while len(data) < n and time.monotonic() < deadline:
            if select.select([self.master], [], [], 0.05)[0]:
                data += os.read(self.master, n - len(data))
        return data

    def wire_write(self, data):
        os.write(self.master, data)

    def test_send_writes_one_tx_frame(self):
        self.dongle.send(PLUG_MAC, b"\x01\x01\x00\x01")
        want = proto.serial_frame(proto.SF_TX, PLUG_MAC + b"\x01\x01\x00\x01")
        self.assertEqual(self.wire_read(len(want)), want)

    def test_port_is_raw_so_binary_bytes_survive(self):
        # 0x0A/0x0D/0x03/0x11/0x13 are the bytes a cooked tty would rewrite or swallow.
        payload = bytes([0x0A, 0x0D, 0x03, 0x11, 0x13, 0x7F, 0x00, 0xFF])
        self.dongle.send(PLUG_MAC, payload)
        want = proto.serial_frame(proto.SF_TX, PLUG_MAC + payload)
        self.assertEqual(self.wire_read(len(want)), want)
        self.wire_write(proto.serial_frame(proto.SF_RX, PLUG_MAC + b"\xd6" + payload))
        self.assertEqual(self.dongle.recv(1.0), (PLUG_MAC, payload))

    def test_recv_returns_mac_and_radio_frame(self):
        self.wire_write(proto.serial_frame(proto.SF_RX, PLUG_MAC + b"\xd6" + b"abc"))
        self.assertEqual(self.dongle.recv(1.0), (PLUG_MAC, b"abc"))
        self.assertEqual(self.dongle.last_rssi, -42)

    def test_recv_times_out_with_none(self):
        start = time.monotonic()
        self.assertIsNone(self.dongle.recv(0.05))
        self.assertLess(time.monotonic() - start, 0.5)

    def test_recv_zero_timeout_does_not_block(self):
        start = time.monotonic()
        self.assertIsNone(self.dongle.recv(0))
        self.assertLess(time.monotonic() - start, 0.05)

    def test_recv_skips_boot_noise_and_non_rx_frames(self):
        self.wire_write(b"ESP-ROM:esp32s3-20210327\r\n"
                        + proto.serial_frame(proto.SF_TX_STATUS, PLUG_MAC + b"\x01")
                        + proto.serial_frame(proto.SF_RX, PLUG_MAC + b"\xd6" + b"x"))
        self.assertEqual(self.dongle.recv(1.0), (PLUG_MAC, b"x"))

    def test_two_frames_in_one_read_are_both_delivered(self):
        self.wire_write(proto.serial_frame(proto.SF_RX, PLUG_MAC + b"\xd6" + b"one")
                        + proto.serial_frame(proto.SF_RX, PLUG_MAC + b"\xd6" + b"two"))
        self.assertEqual(self.dongle.recv(1.0), (PLUG_MAC, b"one"))
        self.assertEqual(self.dongle.recv(0), (PLUG_MAC, b"two"))

    def test_short_rx_frame_is_dropped(self):
        self.wire_write(proto.serial_frame(proto.SF_RX, PLUG_MAC))       # no rssi, no data
        self.assertIsNone(self.dongle.recv(0.05))

    def test_ping_returns_identity(self):
        # play the dongle: wait for the PING, answer with a PONG
        import threading

        def answer():
            ping = proto.serial_frame(proto.SF_PING, b"")
            if self.wire_read(len(ping)) == ping:
                self.wire_write(proto.serial_frame(proto.SF_PONG, b"\x01" + MAC + b"\x01"))
        t = threading.Thread(target=answer)
        t.start()
        info = self.dongle.ping(1.0)
        t.join()
        self.assertEqual(info, {"fw_version": 1, "mac": MAC, "channel": 1})

    def test_ping_without_answer_raises(self):
        with self.assertRaises(DongleError):
            self.dongle.ping(0.05)

    def test_send_rejects_bad_mac_or_oversize_frame(self):
        with self.assertRaises(ValueError):
            self.dongle.send(b"\x01\x02", b"x")
        with self.assertRaises(ValueError):
            self.dongle.send(PLUG_MAC, bytes(250))

    def test_unplugged_port_raises_dongle_error(self):
        self.close_master()
        with self.assertRaises(DongleError):
            for _ in range(3):
                self.dongle.send(PLUG_MAC, b"x")
                self.dongle.recv(0.05)


class OpenErrors(unittest.TestCase):
    def test_missing_port_raises_dongle_error(self):
        with self.assertRaises(DongleError):
            Dongle("/dev/does-not-exist-outlet")


if __name__ == "__main__":
    unittest.main()


class Reopening(unittest.TestCase):
    """ReopeningDongle: the dongle can be unplugged and replugged while the service runs."""

    def test_reopens_after_the_port_comes_back(self):
        from outlet.dongle import ReopeningDongle
        from outlet.gateway import RadioError
        master, slave = os.openpty()
        path = os.ttyname(slave)
        link_path = path + "-missing"
        target = {"path": link_path}                   # starts absent
        dongle = ReopeningDongle(lambda: target["path"])
        self.addCleanup(dongle.close)
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        with self.assertRaises(RadioError):
            dongle.send(PLUG_MAC, b"x")
        target["path"] = path                          # "plugged in"
        dongle.send(PLUG_MAC, b"x")
        want = proto.serial_frame(proto.SF_TX, PLUG_MAC + b"x")
        self.assertEqual(os.read(master, len(want)), want)
        os.write(master, proto.serial_frame(proto.SF_RX, PLUG_MAC + b"\xd6" + b"y"))
        self.assertEqual(dongle.recv(1.0), (PLUG_MAC, b"y"))

    def test_dongle_error_is_a_radio_error(self):
        from outlet.gateway import RadioError
        self.assertTrue(issubclass(DongleError, RadioError))
