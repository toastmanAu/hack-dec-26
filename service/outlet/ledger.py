"""Session ledger (design §5.1). SQLite, WAL, synchronous=FULL.

    pending -> claimed -> unlocked | failed
    pending -> expired

The ledger is the record of what each plug is owed. A claim is committed before
anything is sent to a plug, and it fixes the session's wall-clock end time.
"""
import sqlite3
import threading

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    payment_hash    TEXT PRIMARY KEY,
    plug_id         TEXT NOT NULL,
    product_id      TEXT NOT NULL,
    seconds         INTEGER NOT NULL CHECK (seconds > 0),
    amount_shannons INTEGER NOT NULL,
    invoice         TEXT NOT NULL,
    state           TEXT NOT NULL CHECK (state IN ('pending','claimed','unlocked','failed','expired')),
    created_at      INTEGER NOT NULL,
    expires_at      INTEGER NOT NULL,
    claimed_at      INTEGER,
    ends_at         INTEGER,
    delivered_at    INTEGER
);
CREATE INDEX IF NOT EXISTS sessions_plug_state ON sessions (plug_id, state);
"""


class Ledger:
    def __init__(self, path: str):
        # One connection, every statement (reads too) under one re-entrant lock.
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=10)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.executescript(_SCHEMA)
        columns = [row["name"] for row in self._db.execute("PRAGMA table_info(sessions)")]
        if "delivered_at" not in columns:              # a ledger from before the operator screen
            self._db.execute("ALTER TABLE sessions ADD COLUMN delivered_at INTEGER")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def pragma(self, name: str):
        if name not in ("journal_mode", "synchronous"):
            raise ValueError("unsupported pragma")
        with self._lock:
            return self._db.execute(f"PRAGMA {name}").fetchone()[0]

    def add_pending(self, *, payment_hash, plug_id, product_id, seconds, amount_shannons,
                    invoice, created_at, expires_at) -> None:
        with self._lock:
            try:
                self._db.execute(
                    "INSERT INTO sessions (payment_hash, plug_id, product_id, seconds, amount_shannons,"
                    " invoice, state, created_at, expires_at) VALUES (?,?,?,?,?,?,'pending',?,?)",
                    (payment_hash, plug_id, product_id, seconds, amount_shannons, invoice,
                     int(created_at), int(expires_at)))
            except sqlite3.IntegrityError as err:
                raise ValueError(f"cannot record session: {err}") from err

    def get(self, payment_hash: str):
        with self._lock:
            row = self._db.execute("SELECT * FROM sessions WHERE payment_hash = ?",
                                   (payment_hash,)).fetchone()
            return dict(row) if row else None

    def pending(self, plug_id: str = None) -> list:
        return self._rows("pending", plug_id)

    def open_claims(self, plug_id: str) -> list:
        return self._rows("claimed", plug_id)

    def expire(self, payment_hash: str) -> bool:
        with self._lock:
            cur = self._db.execute(
                "UPDATE sessions SET state = 'expired' WHERE payment_hash = ? AND state = 'pending'",
                (payment_hash,))
            return cur.rowcount == 1

    def claim(self, payment_hash: str, now) -> int:
        """Turn a paid, still-pending session into owed time. Returns its end time,
        or None if it was not pending (already claimed, expired or unknown)."""
        now = int(now)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")        # write lock first: one claimer at a time
            try:
                row = self._db.execute(
                    "SELECT plug_id, seconds FROM sessions WHERE payment_hash = ? AND state = 'pending'",
                    (payment_hash,)).fetchone()
                if row is None:
                    self._db.execute("ROLLBACK")
                    return None
                ends_at = max(now, self._paid_until(row["plug_id"])) + row["seconds"]
                self._db.execute(
                    "UPDATE sessions SET state = 'claimed', claimed_at = ?, ends_at = ?"
                    " WHERE payment_hash = ? AND state = 'pending'", (now, ends_at, payment_hash))
                self._db.execute("COMMIT")
                return ends_at
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def paid_until(self, plug_id: str) -> int:
        """Wall-clock time this plug is paid up to (0 if never). What the plug SHOULD have."""
        with self._lock:
            return self._paid_until(plug_id)

    def unfinished_seconds(self, plug_id: str, now) -> int:
        """Total paid seconds of sessions still running at `now`. An upper bound on what
        the plug can be owed, which holds even if the wall clock has jumped backwards."""
        with self._lock:
            row = self._db.execute(
                "SELECT COALESCE(SUM(seconds), 0) FROM sessions"
                " WHERE plug_id = ? AND state IN ('claimed','unlocked') AND ends_at > ?",
                (plug_id, int(now))).fetchone()
            return row[0]

    def owed_seconds(self, plug_id: str, now) -> int:
        """Seconds the plug should still hold at `now`: up to the paid end time, and never
        more than was actually bought."""
        with self._lock:
            by_end_time = self._paid_until(plug_id) - int(now)
            return max(0, min(by_end_time, self.unfinished_seconds(plug_id, now)))

    def mark_delivered(self, plug_id: str, payment_hashes, now) -> None:
        self._close_claims(plug_id, payment_hashes, "unlocked", int(now))

    def recent_sessions(self, limit: int = 200) -> list:
        """Whole rows, newest first. For the operator screen only."""
        with self._lock:
            return [dict(r) for r in self._db.execute(
                "SELECT * FROM sessions ORDER BY created_at DESC, payment_hash LIMIT ?", (int(limit),))]

    def paid_sessions(self, limit: int = 500) -> list:
        """Sessions that give a socket paid time (claimed or delivered), latest end first.
        Unpaid invoices are not in here, so no number of them can push a paid run out."""
        with self._lock:
            return [dict(r) for r in self._db.execute(
                "SELECT * FROM sessions WHERE state IN ('claimed','unlocked')"
                " ORDER BY ends_at DESC, payment_hash LIMIT ?", (int(limit),))]

    def taken_since(self, since) -> tuple:
        """(shannons, payments) claimed at or after `since`, delivered or not."""
        with self._lock:
            row = self._db.execute(
                "SELECT COALESCE(SUM(amount_shannons), 0), COUNT(*) FROM sessions"
                " WHERE claimed_at >= ?", (int(since),)).fetchone()
            return row[0], row[1]

    def mark_failed(self, plug_id: str, payment_hashes) -> None:
        self._close_claims(plug_id, payment_hashes, "failed")

    def _paid_until(self, plug_id: str) -> int:
        row = self._db.execute(
            "SELECT COALESCE(MAX(ends_at), 0) FROM sessions"
            " WHERE plug_id = ? AND state IN ('claimed','unlocked')", (plug_id,)).fetchone()
        return row[0]

    def _rows(self, state: str, plug_id) -> list:
        sql, args = "SELECT * FROM sessions WHERE state = ?", [state]
        if plug_id is not None:
            sql, args = sql + " AND plug_id = ?", args + [plug_id]
        with self._lock:
            return [dict(r) for r in self._db.execute(sql + " ORDER BY created_at, payment_hash", args)]

    def _close_claims(self, plug_id: str, payment_hashes, state: str, delivered_at=None) -> None:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                for payment_hash in payment_hashes:
                    self._db.execute(
                        "UPDATE sessions SET state = ?, delivered_at = ? WHERE payment_hash = ?"
                        " AND plug_id = ? AND state = 'claimed'",
                        (state, delivered_at, payment_hash, plug_id))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
