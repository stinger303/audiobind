"""Trash lifecycle through the authenticated delete and Settings handlers."""
import errno
import json
import os
from unittest import mock

from audiobind import trash, web
from audiobind.config import CONFIG
from audiobind.control import CONTROL
from audiobind.state import UnitState
from tests.live import LiveServerCase, audited_row, published_row


class TrashTests(LiveServerCase):
    def setUp(self):
        super().setUp()
        CONTROL.reset_claims()
        self.addCleanup(CONTROL.reset_claims)
        self.src = self.lib / "Author/Book/01.mp3"
        self.dst = self.out / "Author/Book/book.m4b"
        for path in (self.src, self.dst):
            path.parent.mkdir(parents=True)
            path.write_bytes(path.suffix.encode())
        self.unit = published_row(audited_row(self.lib, UnitState(
            path="Author/Book", title="Book", status="converted", output=str(self.dst))))
        self.state.save(self.unit)

    def delete(self):
        return self.post(dict(action="delete", path=self.unit.path, confirm=True))

    def entry(self):
        self.assertEqual(self.delete()[0], 200)
        self.assertIsNone(self.state.get(self.unit.path))
        entry, = trash.list_entries()
        return entry

    def write(self, entry):
        (trash.trash_root() / entry["id"] / "manifest.json").write_text(json.dumps(entry))

    def test_stage_restore(self):
        entry = self.entry()
        self.assertEqual(entry["state"], "ready")
        self.assertEqual(entry["expires_at"] - entry["created_at"], 7 * 86400)
        self.assertEqual([t["kind"] for t in entry["targets"]], ["source", "output"])
        for path in (self.src, self.dst):
            self.assertFalse(path.exists())
            path.parent.parent.rmdir()
        self.assertIn("Delete permanently", web.render_settings(self.state, "trash"))
        status, result = self.post({"id": entry["id"]}, "/api/trash/restore")
        self.assertEqual(status, 200, result)
        self.assertIn("Trash is empty.", result["html"])
        self.assertEqual(self.src.read_bytes(), b".mp3")
        self.assertEqual(self.dst.read_bytes(), b".m4b")
        self.assertEqual(trash.list_entries(), [])

    def test_occupied_expired_and_escape(self):
        entry = self.entry()
        self.dst.parent.mkdir()
        self.assertIn("occupied", trash.restore(entry["id"])["error"])
        self.assertFalse(self.src.exists())
        self.dst.parent.rmdir()
        with mock.patch.object(trash.time, "time", return_value=entry["expires_at"]):
            self.assertIn("expired", trash.restore(entry["id"])["error"])
        entry["targets"][0]["original"] = str(self.root / "Book")
        self.write(entry)
        self.assertFalse(trash.restore(entry["id"])["ok"])
        self.assertFalse(trash.purge("../state")["ok"])
        self.assertEqual(len(trash.list_entries()), 1)

    def test_expiry(self):
        entry = self.entry()
        self.assertEqual(trash.purge_expired(entry["expires_at"] - 1), 0)
        self.assertEqual(trash.purge_expired(entry["expires_at"]), 1)
        self.assertEqual(trash.list_entries(), [])

    def test_manual_purge(self):
        key = self.entry()["id"]
        self.assertEqual(self.post({"id": key}, "/api/trash/purge")[0], 200)
        self.assertFalse((trash.trash_root() / key).exists())

    def test_interrupted(self):
        entry = self.entry()
        entry["state"] = "staging"
        self.write(entry)
        self.assertEqual(trash.recover_interrupted(), 1)
        self.assertEqual(trash.list_entries()[0]["state"], "interrupted")
        self.assertFalse(trash.restore(entry["id"])["ok"])
        self.assertEqual(trash.purge_expired(), 0)
        self.assertEqual(trash.purge_expired(entry["expires_at"]), 1)

    def test_cross_device(self):
        rename = os.rename

        def exdev(src, dst):
            if "payload" in dst.parts or "payload" in src.parts:
                raise OSError(errno.EXDEV, "different mount")
            return rename(src, dst)

        with mock.patch.object(os, "rename", side_effect=exdev):
            entry = self.entry()
            self.assertEqual([t["mode"] for t in entry["targets"]], ["copy", "copy"])
            self.assertEqual(list(self.src.parent.parent.iterdir()), [])
            self.assertTrue(trash.restore(entry["id"])["ok"])
        self.assertEqual(self.src.read_bytes(), b".mp3")
        self.assertEqual(self.dst.read_bytes(), b".m4b")

    def test_second_move_failure_rolls_back_both(self):
        transfer = trash._transfer

        def fail(src, dst):
            if dst.parent.name == "1":
                raise OSError(errno.ENOSPC, "full")
            return transfer(src, dst)

        with mock.patch.object(trash, "_transfer", side_effect=fail):
            self.assertEqual(self.delete()[0], 500)
        self.assertIsNotNone(self.state.get(self.unit.path))
        self.assertEqual(self.src.read_bytes(), b".mp3")
        self.assertEqual(self.dst.read_bytes(), b".m4b")
        self.assertEqual(trash.list_entries()[0]["state"], "staging")

    def test_bad_root(self):
        with mock.patch.dict(os.environ, TRASH_DIR=str(self.lib / "bad")), self.assertLogs("audiobind"):
            self.assertEqual(trash.trash_root(), CONFIG.state_dir / "trash")

    def test_copy_and_permanent_delete(self):
        before = web.delete_preflight(self.state, self.unit.path)
        self.assertIn("Settings → Trash", before["summary"])
        self.assertIn("DELETE BOOK", web.SCRIPT)
        with mock.patch.object(CONFIG, "trash_retention_days", 0):
            after = web.delete_preflight(self.state, self.unit.path)
            self.assertIn("This permanently deletes", after["summary"])
            self.assertNotEqual(before["revision"], after["revision"])
            self.assertEqual(self.delete()[0], 200)
        self.assertFalse(self.src.exists())
        self.assertFalse(self.dst.exists())
        self.assertEqual(trash.list_entries(), [])

    def test_restore_second_target_failure_can_retry(self):
        key = self.entry()["id"]
        transfer = trash._transfer

        def fail(src, dst, **kwargs):
            if dst == self.dst.parent:
                raise PermissionError("blocked")
            return transfer(src, dst, **kwargs)

        with mock.patch.object(trash, "_transfer", side_effect=fail):
            self.assertFalse(trash.restore(key)["ok"])
        self.assertFalse(self.src.exists())
        self.assertTrue(trash.restore(key)["ok"])
        self.assertEqual(self.src.read_bytes(), b".mp3")
        self.assertEqual(self.dst.read_bytes(), b".m4b")

    def test_power_loss_between_targets(self):
        journal = web.delete_journal(self.state)
        moved, error = web.move_aside([self.src.parent, self.dst.parent], journal)
        self.assertIsNone(error)
        targets = [("source" if path == self.src.parent else "output", path, hidden, None)
                   for path, hidden in moved.items()]
        transfer = trash._transfer

        def crash(src, dst):
            if dst.parent.name == "1":
                raise SystemExit
            return transfer(src, dst)

        with mock.patch.object(trash, "_transfer", side_effect=crash), self.assertRaises(SystemExit):
            trash.stage(self.state, self.unit, targets)
        self.assertEqual(trash.recover_interrupted(), 1)
        self.assertCountEqual(web.recover_deletes(journal), moved.keys())
        self.assertEqual(self.src.read_bytes(), b".mp3")
        self.assertEqual(self.dst.read_bytes(), b".m4b")
        self.assertEqual(trash.recover_interrupted(), 0)

    def test_copy_unlink_failure_recovers_missing_child(self):
        journal = web.delete_journal(self.state)
        moved, error = web.move_aside([self.src.parent], journal)
        self.assertIsNone(error)
        hidden = moved[self.src.parent]

        def partial():
            (hidden / self.src.name).unlink()
            raise PermissionError("blocked")

        with mock.patch.object(os, "rename", side_effect=OSError(errno.EXDEV, "different mount")):
            result = trash.stage(self.state, self.unit, [("source", self.src.parent, hidden, partial)])
        self.assertFalse(result["ok"])
        self.assertEqual(web.put_back(moved, journal), [])
        self.assertEqual(self.src.read_bytes(), b".mp3")

    def test_corrupt_payload_refuses_restore(self):
        entry = self.entry()
        payload = trash.trash_root() / entry["id"] / "payload/1/Book/book.m4b"
        payload.write_bytes(b"")
        self.assertFalse(trash.restore(entry["id"])["ok"])
        self.assertFalse(self.src.exists())
        self.assertTrue(payload.exists())

    def test_setting_bounds_and_stale_confirmation(self):
        from audiobind import config

        self.addCleanup(setattr, config, "_EFFECTIVE", config._EFFECTIVE)
        before = web.delete_preflight(self.state, self.unit.path)
        for value in (-1, 91):
            status, _ = self.post({"settings": {"trash_retention_days": value}}, "/api/settings")
            self.assertEqual(status, 400)
        status, _ = self.post({"settings": {"trash_retention_days": 0}}, "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(config.effective_val("trash_retention_days"), 0)
        code, body = self.post(dict(path=self.unit.path, action="delete", confirm=True,
                                    revision=before["revision"]))
        self.assertEqual(code, 409)
        self.assertTrue(body["revision_changed"])
        self.assertTrue(self.src.exists())
