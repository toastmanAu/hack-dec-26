"""One authenticated exchange with a plug, through the gateway dongle (design §4.1).

    HELLO -> NONCE -> CMD -> RESULT

A call returns only what the plug provably sent for this exchange. Anything else
(timeout, bad tag, wrong nonce) raises DeviceError, which callers must treat as
"unknown outcome", never as success and never as a refusal.
"""
import threading
import time

from . import proto

ATTEMPTS = 3


class RadioError(Exception):
    """The radio transport itself failed (dongle unplugged, serial error)."""


class DeviceError(Exception):
    """The plug did not give an authentic answer. The command may or may not have applied."""


class PlugLink:
    def __init__(self, radio, plug_id: int, mac: bytes, key: bytes, reply_timeout_s: float = 0.3,
                 clock=time.monotonic, lock=None):
        if len(mac) != 6 or len(key) != proto.KEY_LEN:
            raise ValueError("mac must be 6 bytes and key 32 bytes")
        self._radio, self._plug_id, self._mac, self._key = radio, plug_id, mac, key
        self._timeout, self._clock = reply_timeout_s, clock
        # One radio serves every plug and several threads: share one lock per dongle.
        self._lock = lock if lock is not None else threading.Lock()

    def unlock(self, seconds: int) -> tuple:
        if type(seconds) is not int or not 0 <= seconds < 2 ** 32:
            raise ValueError("seconds must be an int that fits in 32 bits")
        return self._call(proto.OP_UNLOCK, seconds, repeatable=False)

    def lock(self) -> tuple:
        return self._call(proto.OP_LOCK, 0, repeatable=True)     # locking twice is harmless

    def status(self) -> int:
        code, remaining = self._call(proto.OP_STATUS, 0, repeatable=True)
        if code != 0:
            raise DeviceError(f"status returned code {code}")
        return remaining

    def _call(self, op: int, arg: int, repeatable: bool) -> tuple:
        with self._lock:
            try:
                return self._exchange(op, arg, repeatable)
            except RadioError as err:
                raise DeviceError(f"radio failed: {err}") from err

    def _exchange(self, op: int, arg: int, repeatable: bool) -> tuple:
        for _ in range(ATTEMPTS):
            self._flush()
            self._radio.send(self._mac, proto.hello(self._plug_id))
            nonce = self._wait(lambda frame: proto.parse_nonce(self._plug_id, frame))
            if nonce is None:
                continue                      # nothing was commanded yet: safe to start again
            self._radio.send(self._mac, proto.cmd(self._key, self._plug_id, op, arg, nonce))
            result = self._wait(lambda frame: proto.parse_result(self._key, self._plug_id, nonce, frame))
            if result is not None:
                return result
            if not repeatable:
                # The CMD may have been applied with only the reply lost. An additive
                # unlock must not be sent again; reconcile re-reads status instead.
                raise DeviceError("no authentic result; outcome unknown")
        raise DeviceError("plug did not answer")

    def _flush(self) -> None:
        while self._radio.recv(0) is not None:
            pass

    def _wait(self, parse):
        """First frame from our plug's MAC that parses, or None at the timeout.
        Frames that fail to parse are skipped, so junk cannot abort a real reply."""
        deadline = self._clock() + self._timeout
        while True:
            left = deadline - self._clock()
            if left <= 0:
                return None
            got = self._radio.recv(left)
            if got is None:
                continue
            mac, frame = got
            if mac != self._mac:
                continue
            try:
                return parse(frame)
            except proto.ProtoError:
                continue
