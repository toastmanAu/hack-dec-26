"""Radio protocol + serial framing, checked against proto/vectors.json.

The vectors come from proto/gen_vectors.py, which shares no code with
outlet.proto, and the plug's C core is tested against the same file.
"""
import json
import pathlib
import unittest

from outlet import proto

V = json.loads((pathlib.Path(__file__).resolve().parents[2] / "proto" / "vectors.json").read_text())
KEY = bytes.fromhex(V["key"])
NONCE = bytes.fromhex(V["nonce"])
PLUG = V["plug_id"]


def vec(name):
    return bytes.fromhex(V[name])


class BuildFrames(unittest.TestCase):
    def test_hello_matches_vector(self):
        self.assertEqual(proto.hello(PLUG), vec("hello"))

    def test_cmd_frames_match_vectors(self):
        self.assertEqual(proto.cmd(KEY, PLUG, proto.OP_UNLOCK, 30, NONCE), vec("cmd_unlock_30"))
        self.assertEqual(proto.cmd(KEY, PLUG, proto.OP_LOCK, 0, NONCE), vec("cmd_lock"))
        self.assertEqual(proto.cmd(KEY, PLUG, proto.OP_STATUS, 0, NONCE), vec("cmd_status"))

    def test_cmd_rejects_wrong_size_key_or_nonce(self):
        with self.assertRaises(ValueError):
            proto.cmd(KEY[:31], PLUG, proto.OP_STATUS, 0, NONCE)
        with self.assertRaises(ValueError):
            proto.cmd(KEY, PLUG, proto.OP_STATUS, 0, NONCE[:15])


class ParseNonce(unittest.TestCase):
    def test_returns_the_nonce(self):
        self.assertEqual(proto.parse_nonce(PLUG, vec("nonce_frame")), NONCE)

    def test_refuses_other_plug_wrong_type_wrong_length(self):
        for bad in (vec("nonce_frame")[:-1], vec("nonce_frame") + b"\0", vec("hello"),
                    vec("result_ok_30"), b""):
            with self.assertRaises(proto.ProtoError):
                proto.parse_nonce(PLUG, bad)
        with self.assertRaises(proto.ProtoError):
            proto.parse_nonce(PLUG + 1, vec("nonce_frame"))


class ParseResult(unittest.TestCase):
    def test_valid_result_returns_code_and_remaining(self):
        self.assertEqual(proto.parse_result(KEY, PLUG, NONCE, vec("result_ok_30")), (0, 30))
        self.assertEqual(proto.parse_result(KEY, PLUG, NONCE, vec("result_over_total_28800")), (3, 28800))

    def test_any_flipped_bit_is_refused(self):
        good = vec("result_ok_30")
        for i in range(len(good)):
            bad = bytearray(good)
            bad[i] ^= 0x01
            with self.assertRaises(proto.ProtoError, msg=f"byte {i}"):
                proto.parse_result(KEY, PLUG, NONCE, bytes(bad))

    def test_result_for_a_different_nonce_is_refused(self):
        other = bytes(16)
        with self.assertRaises(proto.ProtoError):
            proto.parse_result(KEY, PLUG, other, vec("result_ok_30"))

    def test_wrong_key_is_refused(self):
        with self.assertRaises(proto.ProtoError):
            proto.parse_result(bytes(32), PLUG, NONCE, vec("result_ok_30"))

    def test_a_cmd_frame_is_not_a_result(self):
        # Reflecting our own command back must never look like a reply.
        with self.assertRaises(proto.ProtoError):
            proto.parse_result(KEY, PLUG, NONCE, vec("cmd_unlock_30"))
        reflected = bytearray(vec("cmd_status"))
        reflected[1] = proto.RESULT          # same bytes, type flipped: tag must still fail
        with self.assertRaises(proto.ProtoError):
            proto.parse_result(KEY, PLUG, NONCE, bytes(reflected))

    def test_truncated_or_padded_is_refused(self):
        for bad in (vec("result_ok_30")[:-1], vec("result_ok_30") + b"\0", b""):
            with self.assertRaises(proto.ProtoError):
                proto.parse_result(KEY, PLUG, NONCE, bad)


class SerialFraming(unittest.TestCase):
    def test_encode_matches_vectors(self):
        self.assertEqual(proto.serial_frame(proto.SF_PING, b""), vec("ser_ping"))
        mac = bytes.fromhex("e072a1c2750c")
        self.assertEqual(proto.serial_frame(proto.SF_TX, mac + vec("hello")), vec("ser_tx_hello"))

    def test_encode_refuses_oversize_payload(self):
        with self.assertRaises(ValueError):
            proto.serial_frame(proto.SF_TX, bytes(256))

    def test_reader_decodes_vector(self):
        r = proto.FrameReader()
        frames = r.feed(vec("ser_rx_nonce"))
        self.assertEqual(len(frames), 1)
        ftype, payload = frames[0]
        self.assertEqual(ftype, proto.SF_RX)
        self.assertEqual(payload[7:], vec("nonce_frame"))

    def test_reader_handles_split_reads_noise_and_back_to_back_frames(self):
        r = proto.FrameReader()
        stream = b"ESP-ROM:esp32s3\r\n\xa5 \xa5\xa5" + vec("ser_ping") + vec("ser_rx_nonce")
        got = []
        for i in range(len(stream)):                 # one byte per read
            got += r.feed(stream[i:i + 1])
        self.assertEqual([t for t, _ in got], [proto.SF_PING, proto.SF_RX])

    def test_reader_drops_bad_crc_then_recovers(self):
        r = proto.FrameReader()
        bad = bytearray(vec("ser_rx_nonce"))
        bad[10] ^= 1
        self.assertEqual(r.feed(bytes(bad)), [])
        self.assertEqual(len(r.feed(vec("ser_rx_nonce"))), 1)


if __name__ == "__main__":
    unittest.main()
