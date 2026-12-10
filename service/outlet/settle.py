"""Settlement and reconcile (design §5.3).

settle_pass: ask fnn about every pending invoice; a Paid one is claimed in the ledger.
reconcile:   top each plug up to what the ledger says it is owed. That single rule
             covers new payments, lost replies, plug power cuts and service restarts.
"""
import collections
import math
import threading
import time

from .fnn import FnnError
from .gateway import DeviceError

TOLERANCE_S = 3
MAX_UNLOCK_S = 14400           # the plug's per-unlock cap (firmware OT_MAX_UNLOCK_S)
FORGOTTEN_AFTER_S = 86400      # fnn says "not found" this long after expiry: give up
LINK_WINDOW = 6                # radio attempts remembered per plug (about a minute)
LINK_DOWN_S = 35               # no answer for this long (three checks missed): not answering


class Settler:
    def __init__(self, ledger, fnn, links: dict, clock=time.time, log=print):
        self._ledger, self._fnn, self._links = ledger, fnn, links
        self._clock, self._log = clock, log
        self._health_lock = threading.Lock()
        self._outcomes = {plug_id: collections.deque(maxlen=LINK_WINDOW) for plug_id in links}
        self._last_answer = {plug_id: None for plug_id in links}

    def settle_pass(self) -> None:
        for session in self._ledger.pending():
            payment_hash = session["payment_hash"]
            try:
                status = self._fnn.invoice_status(payment_hash)
            except FnnError as err:
                # Skip this invoice only. fnn is the final word, so a pending invoice is
                # dropped just when fnn has clearly forgotten it, long after it expired.
                if err.not_found and self._clock() > session["expires_at"] + FORGOTTEN_AFTER_S:
                    self._ledger.expire(payment_hash)
                continue
            if status == "Paid":
                # Committed before any send. claim() is None for a session already claimed.
                if self._ledger.claim(payment_hash, self._clock()) is not None:
                    self._log(f"paid plug={session['plug_id']} seconds={session['seconds']}"
                              f" amount_shannons={session['amount_shannons']} session={payment_hash}")
            elif status in ("Expired", "Cancelled"):
                self._ledger.expire(payment_hash)

    def reconcile_all(self, force: bool = False) -> bool:
        results = [self.reconcile(plug_id, force) for plug_id in self._links]
        return all(results)

    def reconcile(self, plug_id: str, force: bool = False) -> bool:
        """Returns True when the plug is known to hold what it is owed (or nothing was
        due), False when the plug could not be reached or verified: call again later."""
        claims = [c["payment_hash"] for c in self._ledger.open_claims(plug_id)]
        if not claims and not force:
            return True
        link = self._links[plug_id]
        try:
            have = link.status()
            self._heard(plug_id, True)
            while True:
                deficit = self._ledger.owed_seconds(plug_id, self._clock()) - have
                if deficit <= TOLERANCE_S:
                    break
                code, have = link.unlock(min(math.ceil(deficit), MAX_UNLOCK_S))
                if code != 0:
                    self._ledger.mark_failed(plug_id, claims)
                    self._log(f"PAID BUT NOT DELIVERED plug={plug_id} code={code} sessions={claims}")
                    return True
        except DeviceError:
            self._heard(plug_id, False)
            return False               # ambiguous: claims stay open, next pass re-reads status
        self._ledger.mark_delivered(plug_id, claims, self._clock())
        if claims:
            self._log(f"delivered plug={plug_id} remaining_s={have} sessions={claims}")
        return True

    def _heard(self, plug_id: str, answered: bool) -> None:
        with self._health_lock:
            self._outcomes[plug_id].append(answered)
            if answered:
                self._last_answer[plug_id] = self._clock()

    def link_health(self) -> dict:
        """How each plug's radio link looks, judged only from exchanges reconcile already
        made: {plug_id: {"state": "ok" | "slow" | "down", "age_s": int | None}}."""
        now, out = self._clock(), {}
        with self._health_lock:
            for plug_id, last in self._last_answer.items():
                age = None if last is None else max(0, int(now - last))
                if age is None or age >= LINK_DOWN_S:
                    state = "down"
                elif not all(self._outcomes[plug_id]):
                    state = "slow"
                else:
                    state = "ok"
                out[plug_id] = {"state": state, "age_s": age}
        return out
