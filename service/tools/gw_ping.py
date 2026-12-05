#!/usr/bin/env python3
"""Ping the gateway dongle over USB serial and print what it reports.

    python3 service/tools/gw_ping.py [/dev/ttyACM0]

Stdlib only (termios), like the service itself. First hardware check for S3b.
"""
import os
import pathlib
import select
import sys
import termios
import time
import tty

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from outlet import proto  # noqa: E402


def main() -> int:
    port = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyACM0"
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
    try:
        tty.setraw(fd)
        termios.tcflush(fd, termios.TCIOFLUSH)
        reader = proto.FrameReader()
        sent = time.monotonic()
        os.write(fd, proto.serial_frame(proto.SF_PING, b""))
        while time.monotonic() - sent < 2.0:
            if not select.select([fd], [], [], 0.2)[0]:
                continue
            for ftype, payload in reader.feed(os.read(fd, 512)):
                if ftype == proto.SF_PONG and len(payload) == 8:
                    ms = (time.monotonic() - sent) * 1000
                    print(f"PONG in {ms:.1f} ms: firmware v{payload[0]}, "
                          f"mac {payload[1:7].hex(':')}, channel {payload[7]}")
                    return 0
        print("no PONG within 2 s", file=sys.stderr)
        return 1
    finally:
        os.close(fd)


if __name__ == "__main__":
    sys.exit(main())
