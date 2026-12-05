"""Serial transport to the gateway dongle. Stdlib only (termios), per design §5.

Gives PlugLink its two operations: send(mac, frame) and recv(timeout) -> (mac, frame).
The dongle authorises nothing (D6); this module only moves bytes.
"""
import os
import select
import termios
import time
import tty

from . import proto
from .gateway import RadioError

_MAC_LEN = 6
_MAX_RADIO = proto.SF_MAX_PAYLOAD - _MAC_LEN


class DongleError(RadioError):
    """The serial port is missing, unplugged or not answering."""


class Dongle:
    def __init__(self, path: str):
        try:
            self._fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            tty.setraw(self._fd)                       # binary: no echo, no CR/LF or XON/XOFF handling
            termios.tcflush(self._fd, termios.TCIOFLUSH)
        except (OSError, termios.error) as err:
            raise DongleError(f"cannot open {path}: {err}") from err
        self._reader = proto.FrameReader()
        self._pending = []                             # decoded frames not yet handed out
        self.last_rssi = None

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def send(self, mac: bytes, frame: bytes) -> None:
        if len(mac) != _MAC_LEN or not 0 < len(frame) <= _MAX_RADIO:
            raise ValueError("mac must be 6 bytes and frame 1..249 bytes")
        self._write(proto.serial_frame(proto.SF_TX, mac + frame))

    def recv(self, timeout_s: float):
        """Next radio frame as (mac, frame), or None after timeout_s."""
        got = self._next(proto.SF_RX, timeout_s, min_len=_MAC_LEN + 2)
        if got is None:
            return None
        rssi = got[_MAC_LEN]
        self.last_rssi = rssi - 256 if rssi > 127 else rssi
        return got[:_MAC_LEN], got[_MAC_LEN + 1:]

    def ping(self, timeout_s: float = 1.0) -> dict:
        self._write(proto.serial_frame(proto.SF_PING, b""))
        got = self._next(proto.SF_PONG, timeout_s, min_len=8)
        if got is None:
            raise DongleError("dongle did not answer PING")
        return {"fw_version": got[0], "mac": got[1:7], "channel": got[7]}

    def _write(self, data: bytes) -> None:
        try:
            while data:
                select.select([], [self._fd], [], 1.0)
                data = data[os.write(self._fd, data):]
        except (OSError, TypeError, ValueError) as err:
            raise DongleError(f"serial write failed: {err}") from err

    def _next(self, want_type: int, timeout_s: float, min_len: int):
        """First frame of want_type. Other types stay queued for their own reader."""
        deadline = time.monotonic() + timeout_s
        while True:
            for i, (ftype, payload) in enumerate(self._pending):
                if ftype == want_type:
                    del self._pending[i]
                    if len(payload) >= min_len:
                        return payload
                    break                               # malformed: dropped, look again
            else:
                left = deadline - time.monotonic()
                if not self._fill(max(left, 0)) and left <= 0:
                    return None

    def _fill(self, wait_s: float) -> bool:
        """Read whatever arrives within wait_s. True if any bytes came in."""
        try:
            if not select.select([self._fd], [], [], wait_s)[0]:
                return False
            data = os.read(self._fd, 4096)
        except BlockingIOError:
            return False
        except (OSError, TypeError, ValueError) as err:
            raise DongleError(f"serial read failed: {err}") from err
        if not data:
            raise DongleError("serial port closed")
        frames = self._reader.feed(data)
        # TX_STATUS is a link-layer hint nobody waits for: do not let it pile up.
        self._pending += [f for f in frames if f[0] in (proto.SF_RX, proto.SF_PONG)]
        del self._pending[:-64]
        return True


class ReopeningDongle:
    """A Dongle that survives being unplugged: any failure drops the port, and the next
    call opens it again. `path` is a callable so the configured name is re-resolved."""

    def __init__(self, path):
        self._path, self._dongle = path, None

    def _open(self) -> Dongle:
        if self._dongle is None:
            self._dongle = Dongle(self._path())
        return self._dongle

    def _guard(self, action):
        try:
            return action(self._open())
        except DongleError:
            self.close()
            raise

    def send(self, mac: bytes, frame: bytes) -> None:
        self._guard(lambda d: d.send(mac, frame))

    def recv(self, timeout_s: float):
        return self._guard(lambda d: d.recv(timeout_s))

    def ping(self, timeout_s: float = 1.0) -> dict:
        return self._guard(lambda d: d.ping(timeout_s))

    def close(self) -> None:
        if self._dongle is not None:
            self._dongle.close()
            self._dongle = None
