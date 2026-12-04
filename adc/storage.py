import json
import sqlite3

from adc.adc_types import Drug, Fault, FaultKind

# the only module that knows the data is in SQLite.
# each change is one transaction, and the event log is append-only (triggers refuse UPDATE/DELETE).
SCHEMA = """
CREATE TABLE IF NOT EXISTS drugs (
    name TEXT PRIMARY KEY,
    drawer INTEGER NOT NULL UNIQUE,
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    critically_low INTEGER NOT NULL DEFAULT 0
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
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)

    def close(self):
        self.conn.close()

    # DRUGS -------------------------------
    def seed_drugs(self, names, quantity):
        # first run only: one drawer per drug, numbered in the order given
        with self.conn:
            if self.conn.execute("SELECT COUNT(*) FROM drugs").fetchone()[0] == 0:
                rows = [(name, drawer, quantity) for drawer, name in enumerate(names, 1)]
                self.conn.executemany(
                    "INSERT INTO drugs (name, drawer, quantity) VALUES (?, ?, ?)", rows)

    def load_drugs(self):
        rows = self.conn.execute(
            "SELECT name, drawer, quantity, critically_low FROM drugs ORDER BY drawer").fetchall()
        return [Drug(n, d, q, bool(c)) for n, d, q, c in rows]

    def save_drug(self, drug):
        with self.conn:
            self.conn.execute("UPDATE drugs SET quantity=?, critically_low=? WHERE name=?",
                              (drug.quantity, int(drug.critically_low), drug.name))

    # EVENT LOG -------------------------------
    def append_event(self, ts, kind, user_id, component, details):
        with self.conn:
            self.conn.execute(
                "INSERT INTO events (ts, kind, user_id, component, details) VALUES (?, ?, ?, ?, ?)",
                (ts, kind, user_id, component, json.dumps(details, default=str)))

    def read_events(self, offset, limit):
        # newest first
        rows = self.conn.execute(
            "SELECT seq, ts, kind, user_id, component, details FROM events "
            "ORDER BY seq DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        return [{"seq": s, "ts": t, "kind": k, "user_id": u, "component": c,
                 "details": json.loads(d)} for s, t, k, u, c, d in rows]

    def count_events(self):
        return self.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    # ACTIVE FAULTS (kept across reboots and power cuts) -------------------------------
    def save_fault(self, kind, component, raised_at):
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO faults (kind, component, raised_at) VALUES (?, ?, ?)",
                (kind.value, component, raised_at))
        return cur.lastrowid

    def delete_fault(self, fault_id):
        with self.conn:
            self.conn.execute("DELETE FROM faults WHERE fault_id=?", (fault_id,))

    def load_faults(self):
        rows = self.conn.execute(
            "SELECT fault_id, kind, component, raised_at FROM faults ORDER BY fault_id").fetchall()
        return [Fault(i, FaultKind(k), c, t) for i, k, c, t in rows]
