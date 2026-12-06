#!/usr/bin/env python3
"""Talk to plug sockets through the gateway dongle. Bench tool, not the service.

    python3 service/tools/plug_cmd.py PLUGS_JSON [PORT] status
    python3 service/tools/plug_cmd.py PLUGS_JSON [PORT] unlock p1 10
    python3 service/tools/plug_cmd.py PLUGS_JSON [PORT] lock p1
"""
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from outlet.dongle import Dongle  # noqa: E402
from outlet.gateway import DeviceError, PlugLink, RadioError  # noqa: E402


def main() -> int:
    args = sys.argv[1:]
    if len(args) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    plugs = json.loads(pathlib.Path(args.pop(0)).read_text())["plugs"]
    port = args.pop(0) if args[0].startswith("/dev/") else "/dev/ttyACM0"
    op, rest = args[0], args[1:]
    names = [rest[0]] if rest else sorted(plugs)
    radio = Dongle(port)
    failed = 0
    try:
        for name in names:
            p = plugs[name]
            link = PlugLink(radio, p["radio_id"], bytes.fromhex(p["mac"].replace(":", "")),
                            bytes.fromhex(p["key"]))
            started = time.monotonic()
            try:
                if op == "status":
                    out = f"remaining {link.status()} s"
                elif op == "unlock":
                    out = "code %d, remaining %d s" % link.unlock(int(rest[1]))
                elif op == "lock":
                    out = "code %d, remaining %d s" % link.lock()
                else:
                    print(__doc__, file=sys.stderr)
                    return 2
            except (RadioError, DeviceError) as e:
                out, failed = f"FAILED: {e}", failed + 1
            ms = (time.monotonic() - started) * 1000
            print(f"{name}: {out}  ({ms:.0f} ms, rssi {radio.last_rssi})")
    finally:
        radio.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
