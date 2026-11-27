"""Local storage: persistence, the append-only event log, and log performance."""
import os
import shutil
import sqlite3
import tempfile
import time
import unittest

from adc import config
from adc.storage.store import Storage
from adc.types import EventRecord, FaultKind


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.path = os.path.join(self.folder, "s.sqlite3")

    def open(self, path=None):
        storage = Storage(path or self.path)
        self.addCleanup(storage.close)
        return storage

    def test_seed_data_is_loaded_once_and_changes_persist(self):
        storage = self.open()
        storage.seed_defaults(config.SEED_DRUGS, config.SEED_USERS)
        drug = storage.load_drugs()[0]
        drug.quantity = 7
        drug.critically_low = True
        storage.save_drug(drug)
        storage.close()
        again = self.open()
        again.seed_defaults(config.SEED_DRUGS, config.SEED_USERS)         # must not reset anything
        reloaded = again.load_drugs()[0]
        self.assertEqual((reloaded.quantity, reloaded.critically_low), (7, True))
        self.assertEqual(len(again.load_users()), len(config.SEED_USERS))

    def test_users_keep_their_role_lists(self):
        storage = self.open()
        storage.seed_defaults(config.SEED_DRUGS, config.SEED_USERS)
        roles = {u.user_id: u.roles for u in storage.load_users()}
        self.assertEqual(roles["norole1"], ())
        self.assertEqual(roles["dual1"], ("nurse", "pharmacist"))

    def test_faults_are_stored_until_deleted(self):
        storage = self.open()
        fault_id = storage.save_fault(FaultKind.BROKEN_LOCK, "drawer1.lock", 123.0)
        storage.close()
        again = self.open()
        faults = again.load_faults()
        self.assertEqual([(f.fault_id, f.kind, f.component) for f in faults],
                         [(fault_id, FaultKind.BROKEN_LOCK, "drawer1.lock")])
        again.delete_fault(fault_id)
        self.assertEqual(again.load_faults(), [])

    def test_the_event_log_rejects_changes_and_deletions(self):                # NFR-AUD-03
        storage = self.open()
        storage.append_event(EventRecord(None, 1.0, "test", "u", None, {"a": 1}))
        with self.assertRaises(sqlite3.Error):
            storage._conn.execute("UPDATE events SET kind = 'forged'")
        with self.assertRaises(sqlite3.Error):
            storage._conn.execute("DELETE FROM events")
        self.assertEqual(storage.count_events(), 1)
        self.assertEqual(storage.read_events()[0].kind, "test")

    def test_events_come_back_newest_first_with_their_details(self):
        storage = self.open()
        for i in range(5):
            storage.append_event(EventRecord(None, float(i), "k", f"u{i}", "c", {"n": i}))
        rows = storage.read_events(0, 3)
        self.assertEqual([r.details["n"] for r in rows], [4, 3, 2])
        self.assertEqual(storage.read_events(3, 10)[-1].details["n"], 0)

    def test_a_log_of_100000_entries_pages_quickly(self):
        storage = self.open()
        with storage._conn:                                                    # fast bulk load
            storage._conn.executemany(
                "INSERT INTO events (ts, kind, user_id, component, details) VALUES (?, ?, ?, ?, ?)",
                ((float(i), "bulk", "u", "c", "{}") for i in range(100_000)))
        started = time.perf_counter()
        first = storage.read_events(0, config.EVENT_LOG_PAGE_SIZE)
        last = storage.read_events(99_980, config.EVENT_LOG_PAGE_SIZE)
        total = storage.count_events()
        elapsed = time.perf_counter() - started
        self.assertEqual(total, 100_000)
        self.assertEqual((len(first), len(last)), (20, 20))
        self.assertLess(elapsed, 1.0, f"paging took {elapsed:.2f} s")


if __name__ == "__main__":
    unittest.main()
