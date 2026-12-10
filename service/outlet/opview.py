"""What the operator screen shows, assembled from ledger rows, the settler's record of
its radio exchanges and a node summary. Pure functions: nothing here touches the radio,
and nothing here can change what a plug is owed.

A "run" is an unbroken stretch of paid time on a socket: the first session plus every
top-up claimed before the time ran out.
"""
import threading
import time

from .fnn import FnnError

_COUNTED = ("claimed", "unlocked")       # sessions that give a socket paid time
_ORDER = {"invoice": 0, "paid": 1, "failed": 2, "on": 3, "topup": 3, "ended": 4}
_DOWN = {"state": "down", "age_s": None}
READY = "ChannelReady"
LISTED_CHANNELS = 3


def _start(row) -> int:
    return row["ends_at"] - row["seconds"]


def _counted(rows, plug_id) -> list:
    return [r for r in rows
            if r["plug_id"] == plug_id and r["state"] in _COUNTED and r["ends_at"] is not None]


def _run(rows, plug_id, now) -> tuple:
    """(remaining_s, bought_s) of the socket's current run; (0, 0) when it has none."""
    sessions = sorted(_counted(rows, plug_id), key=lambda r: r["ends_at"], reverse=True)
    if not sessions or sessions[0]["ends_at"] <= now:
        return 0, 0
    bought, expected_end = 0, sessions[0]["ends_at"]
    for session in sessions:
        if session["ends_at"] != expected_end:
            break
        bought += session["seconds"]
        expected_end = _start(session)
    return max(0, min(sessions[0]["ends_at"] - now, bought)), bought


def _waiting(rows, plug_id, now):
    open_invoices = [r for r in rows if r["plug_id"] == plug_id and r["state"] == "pending"
                     and r["expires_at"] > now]
    if not open_invoices:
        return None
    newest = max(open_invoices, key=lambda r: r["created_at"])
    return {"seconds": newest["seconds"], "amount_shannons": newest["amount_shannons"],
            "expires_in_s": newest["expires_at"] - now}


def sockets(rows, now, board, for_sale, health) -> list:
    now, out = int(now), []
    for plug_id in board:
        if plug_id not in for_sale:
            out.append({"plug_id": plug_id, "for_sale": False})
            continue
        remaining, bought = _run(rows, plug_id, now)
        out.append({"plug_id": plug_id, "for_sale": True, "remaining_s": remaining,
                    "bought_s": bought, "waiting": _waiting(rows, plug_id, now),
                    "link": dict(health.get(plug_id, _DOWN))})
    return out


def _events(row, starts, now):
    plug_id, state = row["plug_id"], row["state"]
    if state != "expired":
        yield {"at": row["created_at"], "kind": "invoice", "plug_id": plug_id,
               "seconds": row["seconds"]}
    if row["claimed_at"] is None:
        return
    yield {"at": row["claimed_at"], "kind": "paid", "plug_id": plug_id,
           "amount_shannons": row["amount_shannons"]}
    if state == "failed":
        yield {"at": row["claimed_at"], "kind": "failed", "plug_id": plug_id,
               "amount_shannons": row["amount_shannons"]}
        return
    if state not in _COUNTED or row["ends_at"] is None:
        return
    if state == "unlocked":
        delivered = row["delivered_at"] if row["delivered_at"] is not None else row["claimed_at"]
        kind = "topup" if _start(row) > row["claimed_at"] else "on"
        yield {"at": delivered, "kind": kind, "plug_id": plug_id, "seconds": row["seconds"]}
    if row["ends_at"] <= now and (plug_id, row["ends_at"]) not in starts:
        yield {"at": row["ends_at"], "kind": "ended", "plug_id": plug_id}


def activity(rows, now, limit: int = 8) -> list:
    now = int(now)
    starts = {(r["plug_id"], _start(r)) for r in rows
              if r["state"] in _COUNTED and r["ends_at"] is not None}
    events = [event for row in rows for event in _events(row, starts, now)]
    events.sort(key=lambda e: (e["at"], _ORDER[e["kind"]]), reverse=True)
    return events[:limit]


def _short(channel_id: str) -> str:
    return channel_id if len(channel_id) <= 11 else f"{channel_id[:6]}…{channel_id[-4:]}"


def node_view(summary: dict) -> dict:
    channels = sorted(summary["channels"], reverse=True,
                      key=lambda c: c["local_shannons"] + c["remote_shannons"])
    listed = channels[:LISTED_CHANNELS]
    return {
        "state": "ok",
        "peers": summary["peers"],
        "channel_count": len(channels),
        "can_receive_shannons": sum(c["remote_shannons"] for c in channels if c["state"] == READY),
        "holding_shannons": sum(c["local_shannons"] for c in channels),
        "channels": [{"id": _short(c["id"]), "state": c["state"],
                      "local_shannons": c["local_shannons"],
                      "remote_shannons": c["remote_shannons"]} for c in listed],
        "more": len(channels) - len(listed),
    }


class NodeCache:
    """The node view, fetched at most once per ttl. A failure is cached too, so a node
    that is down is not asked again on every screen refresh."""

    def __init__(self, fetch, ttl_s: float = 5.0, clock=time.monotonic):
        self._fetch, self._ttl, self._clock = fetch, ttl_s, clock
        self._lock = threading.Lock()
        self._value, self._at = None, None

    def get(self) -> dict:
        with self._lock:
            now = self._clock()
            if self._at is None or now - self._at >= self._ttl:
                try:
                    self._value = node_view(self._fetch())
                except FnnError:
                    self._value = {"state": "down"}
                self._at = now
            return self._value


def local_midnight(now) -> int:
    t = time.localtime(now)
    return int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))


def snapshot(*, ledger, health, node, now, board, for_sale, phase, sales_open) -> dict:
    now = int(now)
    rows = ledger.recent_sessions(200)
    amount, count = ledger.taken_since(local_midnight(now))
    out = {"now": now, "phase": "selling" if phase == "selling" else "starting"}
    if phase != "selling":
        out["waiting_for"] = phase
    out.update({
        "sales_open": bool(sales_open),
        "today": {"amount_shannons": amount, "sessions": count},
        "sockets": sockets(rows, now, board, for_sale, health),
        "activity": activity(rows, now),
        "node": node,
    })
    return out
