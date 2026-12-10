"""F02: the state DB holds the tracker session, client passwords and API tokens in plain JSON, so it and
its WAL / shared-memory files are readable by their owner only - whatever the container's umask."""

import os
import pathlib
import sqlite3
import stat
import tempfile
import unittest

from audiobind.state import State


def mode(path: pathlib.Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class StateFileModeTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.dir.name)
        self.old_umask = os.umask(0o022)  # the entrypoint's default UMASK

    def tearDown(self):
        os.umask(self.old_umask)
        self.dir.cleanup()

    def files(self):
        db = self.root / "audiobind.db"
        return [db, db.with_name("audiobind.db-wal"), db.with_name("audiobind.db-shm")]

    def test_a_new_database_is_owner_only(self):
        state = State(self.root)
        try:
            state.set_meta("setting_abs_token", "secret")
            for path in self.files():
                self.assertTrue(path.exists(), path)
                self.assertEqual(mode(path), 0o600, path)
        finally:
            state.close()

    def test_an_existing_world_readable_database_is_tightened(self):
        db = self.root / "audiobind.db"
        old = sqlite3.connect(db)
        old.execute("PRAGMA journal_mode=WAL")
        old.execute("CREATE TABLE t (x)")
        os.chmod(db, 0o644)
        for path in self.files()[1:]:
            if path.exists():
                os.chmod(path, 0o644)
        try:
            state = State(self.root)
            try:
                for path in self.files():
                    if path.exists():
                        self.assertEqual(mode(path), 0o600, path)
                self.assertEqual(mode(db), 0o600)
            finally:
                state.close()
        finally:
            old.close()


if __name__ == "__main__":
    unittest.main()
