"""Radio protocol (service side) and Pi <-> dongle serial framing.

Wire layouts are in docs/protocol.md. The plug's half is firmware/core/plug.c;
both are tested against proto/vectors.json.
"""
import binascii
import hashlib
import hmac
import struct

VER = 1
HELLO, NONCE, CMD, RESULT = 1, 2, 3, 4
OP_UNLOCK, OP_LOCK, OP_STATUS = 1, 2, 3
NONCE_LEN = 16
TAG_LEN = 16
KEY_LEN = 32

SF_PING, SF_TX = 0x01, 0x02
SF_PONG, SF_TX_STATUS, SF_RX = 0x81, 0x82, 0x83
SF_MAX_PAYLOAD = 255

_HEAD = struct.Struct(">BBH")          # ver, type, plug_id
_BODY = struct.Struct(">BBHBI")        # ver, type, plug_id, op-or-code, arg-or-remaining
_NONCE_FRAME_LEN = _HEAD.size + NONCE_LEN
_RESULT_LEN = _BODY.size + NONCE_LEN + TAG_LEN


class ProtoError(Exception):
    """A frame we cannot trust. Callers treat this as a device error, never as success."""


def _tag(key: bytes, prefix: bytes, plug_id: int, op: int, arg: int, nonce: bytes) -> bytes:
    msg = prefix + struct.pack(">BHBI", VER, plug_id, op, arg) + nonce
    return hmac.new(key, msg, hashlib.sha256).digest()[:TAG_LEN]


def hello(plug_id: int) -> bytes:
    return _HEAD.pack(VER, HELLO, plug_id)


def parse_nonce(plug_id: int, frame: bytes) -> bytes:
    if len(frame) != _NONCE_FRAME_LEN:
        raise ProtoError("nonce frame: wrong length")
    ver, ftype, pid = _HEAD.unpack_from(frame)
    if (ver, ftype, pid) != (VER, NONCE, plug_id):
        raise ProtoError("nonce frame: wrong header")
    return frame[_HEAD.size:]


def cmd(key: bytes, plug_id: int, op: int, arg: int, nonce: bytes) -> bytes:
    if len(key) != KEY_LEN or len(nonce) != NONCE_LEN:
        raise ValueError("key must be 32 bytes and nonce 16 bytes")
    return _BODY.pack(VER, CMD, plug_id, op, arg) + nonce + _tag(key, b"C", plug_id, op, arg, nonce)


def parse_result(key: bytes, plug_id: int, nonce: bytes, frame: bytes) -> tuple:
    """Return (code, remaining_s) only if the plug's tag verifies for OUR nonce."""
    if len(frame) != _RESULT_LEN:
        raise ProtoError("result: wrong length")
    ver, ftype, pid, code, remaining = _BODY.unpack_from(frame)
    got_nonce = frame[_BODY.size:_BODY.size + NONCE_LEN]
    got_tag = frame[_BODY.size + NONCE_LEN:]
    want_tag = _tag(key, b"R", plug_id, code, remaining, nonce)
    tag_ok = hmac.compare_digest(got_tag, want_tag)
    nonce_ok = hmac.compare_digest(got_nonce, nonce)
    if (ver, ftype, pid) != (VER, RESULT, plug_id) or not (tag_ok and nonce_ok):
        raise ProtoError("result: not authentic")
    return code, remaining


def serial_frame(ftype: int, payload: bytes) -> bytes:
    if len(payload) > SF_MAX_PAYLOAD:
        raise ValueError("serial payload too long")
    body = bytes([len(payload), ftype]) + payload
    return b"\xa5\x5a" + body + struct.pack(">H", binascii.crc_hqx(body, 0xFFFF))


class FrameReader:
    """Pulls CRC-valid frames out of a byte stream that may contain boot text or garbage."""

    def __init__(self):
        self._buf = bytearray()

    def feed(self, data: bytes) -> list:
        self._buf += data
        frames = []
        while True:
            start = self._buf.find(b"\xa5\x5a")
            if start < 0:
                # keep a trailing A5: its 5A may arrive in the next read
                del self._buf[:len(self._buf) - (1 if self._buf.endswith(b"\xa5") else 0)]
                return frames
            del self._buf[:start]
            if len(self._buf) < 4:
                return frames
            total = self._buf[2] + 6
            if len(self._buf) < total:
                return frames
            body = bytes(self._buf[2:total - 2])
            crc = struct.unpack(">H", self._buf[total - 2:total])[0]
            if binascii.crc_hqx(body, 0xFFFF) == crc:
                frames.append((body[1], body[2:]))
                del self._buf[:total]
            else:
                del self._buf[:2]          # false start: rescan from just after this A5 5A
