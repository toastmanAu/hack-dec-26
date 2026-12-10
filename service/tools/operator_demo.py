"""Serve the operator screen with canned data, for looking at it without hardware.

    python3 service/tools/operator_demo.py [port] [scene]

scene: default | starting | nodedown | empty. Nothing here is real: no node, no radio,
no ledger file. The rows are invented, then put through the real snapshot code.
Run from the repository root or from service/.
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from outlet import opview                                      # noqa: E402
from outlet.httpd import serve                                 # noqa: E402
from outlet.ophttp import OperatorApp                          # noqa: E402

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "static")
LOOP_S = 150
CKB = 100_000_000


def _row(n, plug, state, seconds, amount, created, claimed=None, ends=None, delivered=None):
    return {"payment_hash": "0x" + f"{n:02x}" * 32, "plug_id": plug, "state": state,
            "seconds": seconds, "amount_shannons": amount, "created_at": created,
            "expires_at": created + 600, "claimed_at": claimed, "ends_at": ends,
            "delivered_at": delivered}


class FakeLedger:
    def __init__(self, rows):
        self._rows = rows

    def recent_sessions(self, limit=200):
        return sorted(self._rows, key=lambda r: r["created_at"], reverse=True)[:limit]

    def paid_sessions(self, limit=500):
        paid = [r for r in self._rows if r["state"] in ("claimed", "unlocked")]
        return sorted(paid, key=lambda r: r["ends_at"], reverse=True)[:limit]

    def taken_since(self, since):
        taken = [r for r in self._rows if r["claimed_at"] is not None and r["claimed_at"] >= since]
        return sum(r["amount_shannons"] for r in taken), len(taken)


def _rows(now):
    t0 = now - now % LOOP_S                 # the scene repeats every LOOP_S seconds
    rows = [
        _row(1, "p2", "failed", 30, 1 * CKB, t0 - 905, t0 - 900, t0 - 870),
        _row(2, "p1", "unlocked", 120, 3 * CKB, t0 - 6, t0, t0 + 120, t0 + 2),
        _row(3, "p2", "unlocked", 30, 1 * CKB, t0 - 4, t0 + 5, t0 + 35, t0 + 6),
        _row(5, "p3", "pending", 30, 1 * CKB, t0 + 8),
    ]
    if now >= t0 + 20:
        rows.append(_row(4, "p2", "unlocked", 120, 3 * CKB, t0 + 12, t0 + 20, t0 + 155, t0 + 21))
    return [r for r in rows if r["created_at"] <= now
            and (r["claimed_at"] is None or r["claimed_at"] <= now)]


NODE = {"peers": 2, "channels": [
    {"id": "0x" + f"{n:02x}" * 32, "state": state, "local_shannons": local * CKB,
     "remote_shannons": remote * CKB}
    for n, state, local, remote in (
        (0x8a, "ChannelReady", 27, 9873), (0x3f, "ChannelReady", 200, 301),
        (0xc2, "ChannelReady", 402, 499), (0x1e, "ShuttingDown", 398, 103),
        (0x77, "ChannelReady", 88, 13), (0xd4, "ChannelReady", 62.5, 38.4))]}
HEALTH = {"p1": {"state": "ok", "age_s": 3}, "p2": {"state": "slow", "age_s": 8},
          "p3": {"state": "ok", "age_s": 3}}
BOARD, FOR_SALE = ["p1", "p2", "p3", "p4"], {"p1", "p2", "p3"}


def make_snapshot(scene):
    def snapshot():
        now = time.time()
        rows = [] if scene == "empty" else _rows(int(now))
        node = opview.node_view({"peers": 0, "channels": []} if scene == "empty" else {
            **NODE, "channels": [{**c, "local_shannons": int(c["local_shannons"]),
                                  "remote_shannons": int(c["remote_shannons"])}
                                 for c in NODE["channels"]]})
        health = HEALTH
        if scene == "nodedown":
            node = {"state": "down"}
        if scene == "starting":
            health = {}
        return opview.snapshot(ledger=FakeLedger(rows), health=health, node=node, now=now,
                               board=BOARD, for_sale=FOR_SALE,
                               phase="plugs" if scene == "starting" else "selling",
                               sales_open=True)
    return snapshot


def main(argv):
    port = int(argv[1]) if len(argv) > 1 else 8799
    scene = argv[2] if len(argv) > 2 else "default"
    if scene not in ("default", "starting", "nodedown", "empty"):
        print(__doc__, file=sys.stderr)
        return 2
    server = serve(OperatorApp(make_snapshot(scene), STATIC), "127.0.0.1", port)
    print(f"operator demo ({scene}) on http://127.0.0.1:{port}/  (Ctrl-C to stop)", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown_and_close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
