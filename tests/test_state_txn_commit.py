"""2026-12-30-matching-12: a COMMIT that fails must not leave the shared connection inside the
transaction. A deferred foreign-key violation makes SQLite refuse COMMIT and keep the transaction
open - the real failure mode, no mocks. Before the fix the lock was released with the transaction
still active, so the next write joined it and the next BEGIN IMMEDIATE raised."""

import pathlib
import sqlite3
import tempfile
import unittest

from audiobind.state import State


class TestFailedCommitRollsBack(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        conn = self.state.connection
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("CREATE TEMP TABLE parent (id INTEGER PRIMARY KEY)")
        conn.execute(
            "CREATE TEMP TABLE child (pid INTEGER REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED)"
        )

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def _failing_commit(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with self.state._lock, self.state._txn():
                self.state.connection.execute("INSERT INTO child (pid) VALUES (42)")
                self.state.set_meta("txn_probe", "joined")

    def test_failed_commit_leaves_no_open_transaction(self):
        self._failing_commit()
        self.assertFalse(self.state.connection.in_transaction)

    def test_failed_commit_discards_its_writes(self):
        self._failing_commit()
        rows = self.state.connection.execute("SELECT COUNT(*) FROM child").fetchone()[0]
        self.assertEqual(rows, 0)
        self.assertIsNone(self.state.get_meta("txn_probe"))

    def test_next_transaction_starts_and_commits(self):
        self._failing_commit()
        self.state.series_pref_set("Dune", "abridged")  # a _txn() write: BEGIN IMMEDIATE must succeed
        self.assertEqual(self.state.series_pref_get("Dune"), "abridged")
        self.state.set_meta_many({"after": 1})  # in_transaction is False, so it commits on its own
        self.assertFalse(self.state.connection.in_transaction)
        self.assertEqual(self.state.get_meta("after"), 1)

    def test_body_error_survives_when_sqlite_already_rolled_back(self):
        # a body that leaves no transaction (SQLite can end one on its own, e.g. SQLITE_FULL) must
        # surface its own error, not "cannot rollback - no transaction is active"
        with self.assertRaises(ValueError):
            with self.state._lock, self.state._txn():
                self.state.connection.execute("ROLLBACK")
                raise ValueError("body failed")
        self.assertFalse(self.state.connection.in_transaction)


if __name__ == "__main__":
    unittest.main()
