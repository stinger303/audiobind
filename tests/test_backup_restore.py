import json
import os
import sqlite3
import tempfile
import unittest
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from audiobind import backups, cli
from audiobind.config import CONFIG
from audiobind.state import SCHEMA_GENERATION, State
from tests.test_settings_tabs import TabsCase


class RestoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        config = patch.object(CONFIG, "state_dir", self.root)
        config.start()
        self.addCleanup(config.stop)
        self.state = State(self.root)
        self.addCleanup(self.state.close)
        self.live = self.state.path
        self.state.set_meta("before", 1)
        self.copy = backups.backup_dir() / backups.snapshot()["file"]
        self.pending = self.root / backups.PENDING_NAME
        self.meta = self.root / backups.PENDING_META

    def stage(self):
        result = backups.stage_restore(self.state, self.copy.name)
        self.assertTrue(result["ok"], result)
        return result["pending"]

    def apply(self):
        return backups.apply_pending_restore(self.root)

    def test_generation(self):
        self.assertEqual(self.state.get_meta("schema_generation"), SCHEMA_GENERATION)
        self.assertEqual(backups.check_restorable(self.copy), "")
        with closing(sqlite3.connect(self.copy, isolation_level=None)) as db:
            db.execute("DELETE FROM meta WHERE key='schema_generation'")
        self.assertEqual(backups.check_restorable(self.copy), "")
        self.stage()
        self.state.close()
        with closing(cli._open_state()) as restored:
            self.assertEqual(restored.get_meta("schema_generation"), 1)
            self.assertEqual(restored.get_meta("restore_last")["file"], self.copy.name)

    def test_invalid(self):
        with closing(sqlite3.connect(self.copy, isolation_level=None)) as db:
            db.execute("UPDATE meta SET value='2' WHERE key='schema_generation'")
        self.assertIn("newer", backups.check_restorable(self.copy))
        with closing(sqlite3.connect(self.copy, isolation_level=None)) as db:
            db.execute("DROP TABLE units")
        self.assertIn("tables", backups.check_restorable(self.copy))
        self.copy.write_bytes(b"broken")
        self.assertTrue(backups.check_restorable(self.copy))

    def test_sidecars(self):
        for suffix in ("-wal", "-shm"):
            extra = Path(str(self.copy) + suffix)
            extra.write_bytes(b"stale")
            self.assertTrue(backups.check_restorable(self.copy))
            extra.unlink()

    def test_names(self):
        outside = self.root / "other.db"
        self.copy.rename(outside)
        self.copy.symlink_to(outside)
        self.assertTrue(backups.check_restorable(outside))
        for name in ("unknown", "../other.db", str(outside), self.copy.name, "audiobind-20000101-000000.db"):
            self.assertFalse(backups.stage_restore(self.state, name)["ok"])

    def test_stage_and_cancel(self):
        before = self.live.read_bytes()
        info = self.stage()
        self.assertEqual(before, self.live.read_bytes())
        self.assertEqual(self.pending.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.pending.read_bytes(), self.copy.read_bytes())
        self.assertEqual(info, json.loads(self.meta.read_text()))
        self.assertAlmostEqual(info["expires_at"] - info["staged_at"], 7 * 86400, places=5)
        self.assertIsNone(self.apply())  # daemon still open
        self.assertTrue(backups.cancel_pending())
        self.assertFalse(self.pending.exists() or self.meta.exists())

    def wal_fixture(self):
        self.stage()
        self.state.set_meta("after", 2)
        # Recreate the on-disk image of an unclean shutdown, without an open connection.
        paths = [Path(str(self.live) + suffix) for suffix in ("", "-wal", "-shm")]
        data = [path.read_bytes() for path in paths]
        self.assertTrue(data[1])
        self.state.close()
        for path, content in zip(paths, data, strict=True):
            path.write_bytes(content)
        return paths[1:]

    def test_apply(self):
        sidecars = self.wal_fixture()
        result = self.apply()
        self.assertTrue(result["ok"], result)
        self.assertFalse(any(p.exists() for p in [*sidecars, self.pending, self.meta]))
        with closing(State(self.root)) as restored:
            self.assertEqual(restored.get_meta("before"), 1)
            self.assertIsNone(restored.get_meta("after"))
        with closing(sqlite3.connect(backups.backup_dir() / result["pre_restore"])) as db:
            self.assertEqual(db.execute("SELECT value FROM meta WHERE key='after'").fetchone(), ("2",))

    def test_rollback(self):
        self.wal_fixture()
        replace = os.replace

        def fail_swap(src, dst):
            if src == self.pending:
                raise OSError("swap failed")
            replace(src, dst)

        with patch.object(os, "replace", fail_swap):
            self.assertFalse(self.apply()["ok"])
        with closing(State(self.root)) as original:
            self.assertEqual(original.get_meta("after"), 2)

    def test_failed_backup(self):
        self.wal_fixture()
        with patch.object(backups, "snapshot", return_value=dict(ok=False, error="disk full")):
            self.assertFalse(self.apply()["ok"])
        with closing(State(self.root)) as original:
            self.assertEqual(original.get_meta("after"), 2)

    def test_expired(self):
        info = self.stage()
        self.state.close()
        original = self.live.read_bytes()
        self.meta.write_text(json.dumps(dict(info, expires_at=1)))
        self.assertEqual(self.apply()["skipped"], "expired")
        self.assertFalse(self.pending.exists() or self.meta.exists())
        self.assertEqual(original, self.live.read_bytes())

    def test_incomplete(self):
        self.stage()
        self.state.close()
        original = self.live.read_bytes()
        with self.pending.open("r+b") as handle:
            handle.write(b"X")
        self.assertIn("incomplete", self.apply()["skipped"])
        self.assertEqual(original, self.live.read_bytes())
        self.assertFalse(self.pending.exists() or self.meta.exists())
        self.pending.write_bytes(b"orphan")
        self.assertIn("incomplete", self.apply()["skipped"])
        self.assertIsNone(self.apply())


class RestoreSettings(TabsCase):
    def test_stage_cancel(self):
        def post(route, **body):
            req = urllib.request.Request(self.base + "/api/backup/" + route, data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as response:
                return json.load(response)

        with patch.object(CONFIG, "state_dir", self.state.path.parent):
            name = backups.snapshot()["file"]
            self.assertIn(name, self.get("/settings?tab=library"))
            self.assertEqual(post("restore", name=name)["pending"]["source_name"], name)
            self.assertIn("Restore staged:", self.get("/settings?tab=library"))
            self.assertTrue(post("restore/cancel")["ok"])
            self.assertNotIn("Restore staged:", self.get("/settings?tab=library"))
