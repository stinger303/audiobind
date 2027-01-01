import json
import os
import sqlite3
import tempfile
import unittest
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from audiobind import backups, config, web
from audiobind.config import CONFIG, Config
from audiobind.control import Control
from audiobind.state import State
from tests.test_settings_tabs import TabsCase


class BackupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for replacement in (patch.object(CONFIG, "state_dir", self.root),
                            patch.object(config, "_EFFECTIVE", {"backup_enabled": "on", "backup_keep": 1})):
            replacement.start()
            self.addCleanup(replacement.stop)
        self.state = State(self.root)
        self.addCleanup(self.state.close)

    def save(self):
        result = backups.snapshot()
        self.assertTrue(result["ok"], result)
        return backups.backup_dir() / result["file"]

    def test_committed_wal(self):
        self.state.set_meta_many({"pin": 123, "wishlist": ["Book"]})
        self.assertGreater((self.root / "audiobind.db-wal").stat().st_size, 0)
        path = self.save()
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            rows = dict(db.execute("SELECT key, value FROM meta"))
            self.assertEqual(json.loads(rows["pin"]), 123)
            self.assertEqual(json.loads(rows["wishlist"]), ["Book"])
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])

    def test_permissions(self):
        path = self.save()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)

    def test_rotation(self):
        with patch.object(backups.time, "time", side_effect=[100, 101, 102]):
            paths = [self.save() for _ in range(3)]
        other = paths[0].parent / "other.db"
        other.touch()
        self.assertEqual(backups.prune(2), 1)
        self.assertEqual([x["name"] for x in backups.list_snapshots()], [paths[2].name, paths[1].name])
        self.assertTrue(other.exists())
        self.assertEqual(backups.prune(0), 1)
        self.assertTrue(paths[2].exists())

    def test_failed_copy_preserves_previous_files(self):
        with patch.object(backups.time, "time", side_effect=[100, 101]):
            old = {self.save(), self.save()}
        source = Mock()
        source.backup.side_effect = OSError("disk full\nno space")
        with patch.object(backups.sqlite3, "connect", return_value=source):
            self.assertFalse(backups.maybe_run(self.state)["ok"])
        self.assertEqual(set(backups.backup_dir().iterdir()), old)
        self.assertEqual(self.state.get_meta("backup_last_error")["error"], "disk full no space")
        self.assertTrue(backups.due(self.state))

    def test_verification_before_publication(self):
        with patch.object(backups, "verify_snapshot", return_value=(False, "bad copy")):
            self.assertFalse(backups.maybe_run(self.state)["ok"])
        self.assertEqual(list(backups.backup_dir().iterdir()), [])
        self.assertTrue(backups.maybe_run(self.state)["ok"])
        self.assertIsNone(self.state.get_meta("backup_last_error"))
        self.assertIsNone(backups.maybe_run(self.state))

    def test_garbage(self):
        path = self.root / "bad.db"
        path.write_bytes(b"garbage")
        self.assertFalse(backups.verify_snapshot(path)[0])

    def test_due(self):
        self.assertTrue(backups.due(self.state))
        self.state.set_meta("backup_last", {"at": 100, "file": "example", "size": 123})
        self.assertFalse(backups.due(self.state, now=101))
        self.assertTrue(backups.due(self.state, now=100 + 25 * 3600))

    def test_disabled(self):
        self.state.set_meta("setting_backup_enabled", "off")
        config.set_effective(self.state)
        self.assertIsNone(backups.maybe_run(self.state))
        self.assertFalse(backups.backup_dir().exists())

    @patch.dict(os.environ, {}, clear=True)
    def test_defaults(self):
        settings = Config.from_env()
        self.assertEqual((settings.backup_enabled, settings.backup_keep), ("on", 7))


class BackupSettings(TabsCase):
    def setUp(self):
        super().setUp()
        for replacement in (patch.object(CONFIG, "state_dir", self.state.path.parent),
                            patch.object(web, "CONTROL", Control())):
            replacement.start()
            self.addCleanup(replacement.stop)

    def test_manual_even_when_disabled(self):
        code, data = self.post_settings({"settings": {"backup_enabled": "off", "backup_keep": 2}})
        self.assertEqual(code, 200, data)
        self.assertEqual(config.effective_val("backup_keep"), 2)
        self.assertEqual(config.effective_val("backup_enabled"), "off")
        request = urllib.request.Request(self.base + "/api/backup/now", data=b"{}",
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=10) as response:
            result = json.load(response)
        self.assertTrue(result["ok"])
        self.assertEqual(result["snapshots"][0]["name"], result["file"])
        self.assertEqual(self.state.get_meta("backup_last")["size"], result["size"])
        self.assertIn("Stored snapshots: 1", self.get("/settings?tab=library"))
