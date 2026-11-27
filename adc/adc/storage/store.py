"""ADC Local Data Storage.

Secret hidden here: how data is persisted (SQLite today; files or a remote
database tomorrow).  Nothing outside this file imports sqlite3 or writes SQL.

Guarantees:
* ``save_drug`` is one transaction: after a power cut either the old or the new
  value is present, never a mixture (NFR-REL-02).
* The event log is append-only.  There is no update or delete operation, and
  database triggers refuse UPDATE and DELETE even from raw SQL (NFR-AUD-03).
* Entries are never purged, so the 12-month retention is met (NFR-AUD-04).
* The first page of a 100,000-entry log reads in milliseconds (NFR-PRF-04).
"""
from __future__ import annotations

import json
import sqlite3
from typing import Iterable, List, Sequence, Tuple

from adc.types import Drug, EventRecord, Fault, FaultKind, StorageError, UserRecord

_SCHEMA = """
CREATE TABLE IF NOT EXISTS drugs (
    name TEXT PRIMARY KEY,
    drawer INTEGER NOT NULL UNIQUE,
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    threshold INTEGER NOT NULL CHECK (threshold >= 0),
    critically_low INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    secret TEXT NOT NULL,
    roles TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    user_id TEXT,
    component TEXT,
    details TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS faults (
    fault_id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    component TEXT NOT NULL,
    raised_at REAL NOT NULL
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'the event log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'the event log is append-only'); END;
"""


class Storage:
    def __init__(self, path: str = ":memory:") -> None:
        try:
            self._conn = sqlite3.connect(path, check_same_thread=False)
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
        except sqlite3.Error as exc:
            raise StorageError(f"cannot open the local database '{path}': {exc}") from exc

    # --- lifecycle -----------------------------------------------------------

    def close(self) -> None:
        try:
            self._conn.close()
        except sqlite3.Error:
            pass

    def ping(self) -> bool:
        """True while the database answers; used by the module watchdog."""
        try:
            self._conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False

    def seed_defaults(self, drugs: Iterable[Tuple[str, int, int, int]],
                      users: Iterable[Tuple[str, str, Sequence[str]]]) -> None:
        """Insert first-run data only into tables that are still empty."""
        try:
            with self._conn:
                if self._conn.execute("SELECT COUNT(*) FROM drugs").fetchone()[0] == 0:
                    self._conn.executemany(
                        "INSERT INTO drugs (name, drawer, quantity, threshold, critically_low) "
                        "VALUES (?, ?, ?, ?, 0)", list(drugs))
                if self._conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
                    self._conn.executemany(
                        "INSERT INTO users (user_id, secret, roles) VALUES (?, ?, ?)",
                        [(u, s, ",".join(r)) for u, s, r in users])
        except sqlite3.Error as exc:
            raise StorageError(f"cannot seed the local database: {exc}") from exc

    # --- inventory -----------------------------------------------------------

    def load_drugs(self) -> List[Drug]:
        try:
            rows = self._conn.execute(
                "SELECT name, drawer, quantity, threshold, critically_low FROM drugs ORDER BY drawer"
            ).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"cannot read the inventory: {exc}") from exc
        return [Drug(n, d, q, t, bool(c)) for n, d, q, t, c in rows]

    def save_drug(self, drug: Drug) -> None:
        """Atomic: one transaction (NFR-REL-02)."""
        try:
            with self._conn:
                self._conn.execute(
                    "UPDATE drugs SET drawer=?, quantity=?, threshold=?, critically_low=? WHERE name=?",
                    (drug.drawer, drug.quantity, drug.threshold, int(drug.critically_low), drug.name))
        except sqlite3.Error as exc:
            raise StorageError(f"cannot save {drug.name}: {exc}") from exc

    # --- users ---------------------------------------------------------------

    def load_users(self) -> List[UserRecord]:
        try:
            rows = self._conn.execute("SELECT user_id, secret, roles FROM users").fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"cannot read the authorized users: {exc}") from exc
        return [UserRecord(u, s, tuple(r for r in roles.split(",") if r)) for u, s, roles in rows]

    # --- event log (append-only) ---------------------------------------------

    def append_event(self, record: EventRecord) -> int:
        try:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO events (ts, kind, user_id, component, details) VALUES (?, ?, ?, ?, ?)",
                    (record.ts, record.kind, record.user_id, record.component,
                     json.dumps(record.details, default=str)))
            return int(cur.lastrowid)
        except sqlite3.Error as exc:
            raise StorageError(f"cannot append to the event log: {exc}") from exc

    def read_events(self, offset: int = 0, limit: int = 20) -> List[EventRecord]:
        """Newest first."""
        try:
            rows = self._conn.execute(
                "SELECT seq, ts, kind, user_id, component, details FROM events "
                "ORDER BY seq DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"cannot read the event log: {exc}") from exc
        return [EventRecord(seq, ts, kind, user, comp, json.loads(details))
                for seq, ts, kind, user, comp, details in rows]

    def count_events(self) -> int:
        try:
            return int(self._conn.execute("SELECT COUNT(*) FROM events").fetchone()[0])
        except sqlite3.Error as exc:
            raise StorageError(f"cannot count the event log: {exc}") from exc

    # --- active faults (a fault is never lost by a reboot or power cut) ------

    def save_fault(self, kind: FaultKind, component: str, raised_at: float) -> int:
        try:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO faults (kind, component, raised_at) VALUES (?, ?, ?)",
                    (kind.value, component, raised_at))
            return int(cur.lastrowid)
        except sqlite3.Error as exc:
            raise StorageError(f"cannot save a fault: {exc}") from exc

    def delete_fault(self, fault_id: int) -> None:
        try:
            with self._conn:
                self._conn.execute("DELETE FROM faults WHERE fault_id=?", (fault_id,))
        except sqlite3.Error as exc:
            raise StorageError(f"cannot delete fault {fault_id}: {exc}") from exc

    def load_faults(self) -> List[Fault]:
        try:
            rows = self._conn.execute(
                "SELECT fault_id, kind, component, raised_at FROM faults ORDER BY fault_id").fetchall()
        except sqlite3.Error as exc:
            raise StorageError(f"cannot read the active faults: {exc}") from exc
        return [Fault(i, FaultKind(k), c, t) for i, k, c, t in rows]
