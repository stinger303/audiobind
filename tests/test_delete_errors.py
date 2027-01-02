"""v0.14.4: delete error responses are valid JSON, and a partial delete is never "kept"."""

import errno
import os
import unittest
from unittest import mock

from audiobind import web
from audiobind.state import UnitState

try:
    from live import LiveServerCase, audited_row
except ImportError:
    from tests.live import LiveServerCase, audited_row


def touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"audio")


class TestDeleteErrors(LiveServerCase):
    @mock.patch("audiobind.config.CONFIG.trash_retention_days", 0)
    def test_error_text_with_quotes_and_backslashes_is_valid_json(self):
        touch(str(self.lib / "Author" / "Book" / "01.mp3"))
        self.state.save(audited_row(self.lib, UnitState(path="Author/Book", status="review")))
        nasty = OSError(errno.EIO, 'disk said "no" \\ twice')
        with mock.patch.object(web, "remove_trashed", side_effect=nasty):
            status, body = self.post({"action": "delete", "path": "Author/Book", "confirm": True})
        self.assertEqual(status, 500)
        # v0.15.1: the client gets the errno name, the raw message (paths) stays in the log
        self.assertIn("EIO", body["error"])
        self.assertNotIn('"no"', body["error"])
        self.assertIsNotNone(self.state.get("Author/Book"))

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores permissions")
    @mock.patch("audiobind.config.CONFIG.trash_retention_days", 0)
    def test_partial_delete_is_reported_and_the_row_is_kept(self):
        for part in (1, 2):
            touch(str(self.lib / "Author" / f"Foo Part {part}" / "01.mp3"))
        touch(str(self.lib / "Author" / "Bar" / "01.mp3"))
        out_book = self.out / "Author" / "Foo"
        out_book.mkdir(parents=True)
        (out_book / "Foo.m4b").write_text("m4b")
        self.state.save(audited_row(self.lib, UnitState(
            path="Author//#foo", status="converted", output=str(out_book / "Foo.m4b")
        )))
        locked = self.lib / "Author" / "Foo Part 2"
        locked.chmod(0o500)
        try:
            status, body = self.post({
                "action": "delete", "path": "Author//#foo", "confirm": True, "legacy_output": "keep",
            })
        finally:
            locked.chmod(0o755)
        self.assertEqual(status, 500)
        self.assertTrue(body["source_partial"])
        self.assertIn("partly", body["error"])
        self.assertNotIn("source_kept", body)
        self.assertIsNotNone(self.state.get("Author//#foo"))  # not forgotten
        self.assertTrue((out_book / "Foo.m4b").exists())  # output untouched

    def _three_part_unit(self):
        for part in (1, 2, 3):
            for track in ("01", "02"):
                touch(str(self.lib / "Author" / f"Foo Part {part}" / f"{track}.mp3"))
        touch(str(self.lib / "Author" / "Bar" / "01.mp3"))
        out_book = self.out / "Author" / "Foo"
        out_book.mkdir(parents=True)
        (out_book / "Foo.m4b").write_text("m4b")
        self.state.save(audited_row(self.lib, UnitState(
            path="Author//#foo", status="converted", output=str(out_book / "Foo.m4b")
        )))
        return out_book

    def _fail_on_call(self, failing_call):
        """remove_trashed that really removes until call ``failing_call``, which raises EACCES."""
        real, calls = web.remove_trashed, []

        def remove(trash, root, entries):
            calls.append(trash)
            if len(calls) == failing_call:
                raise OSError(errno.EACCES, "Permission denied", str(trash))
            return real(trash, root, entries)
        return remove

    @mock.patch("audiobind.config.CONFIG.trash_retention_days", 0)
    def test_partial_count_is_taken_from_the_staged_names(self):
        # 2026-12-19-web-7: the survivors sit under their hidden staging names until put_back, so
        # they must be counted there - counting the renamed-away originals reports "6 of 6".
        out_book = self._three_part_unit()
        with mock.patch.object(web, "remove_trashed", side_effect=self._fail_on_call(2)):
            status, body = self.post({
                "action": "delete", "path": "Author//#foo", "confirm": True, "legacy_output": "keep",
            })
        self.assertEqual(status, 500)
        self.assertTrue(body["source_partial"])
        self.assertIn("(2 of 6 files removed)", body["error"])
        parts = sorted(p.name for p in (self.lib / "Author").iterdir())
        self.assertEqual(len([p for p in parts if p.startswith("Foo Part ")]), 2)  # one target gone
        self.assertFalse([p for p in parts if "audiobind-delete" in p])  # survivors are back home
        for name in parts:
            if name.startswith("Foo Part "):
                self.assertEqual(sorted(os.listdir(self.lib / "Author" / name)), ["01.mp3", "02.mp3"])
        self.assertIsNotNone(self.state.get("Author//#foo"))
        self.assertTrue((out_book / "Foo.m4b").exists())

    @mock.patch("audiobind.config.CONFIG.trash_retention_days", 0)
    def test_a_failure_before_any_removal_is_kept_not_partial(self):
        self._three_part_unit()
        with mock.patch.object(web, "remove_trashed", side_effect=self._fail_on_call(1)):
            status, body = self.post({
                "action": "delete", "path": "Author//#foo", "confirm": True, "legacy_output": "keep",
            })
        self.assertEqual(status, 200)
        self.assertTrue(body["source_kept"])
        self.assertNotIn("source_partial", body)
        for part in (1, 2, 3):
            self.assertEqual(sorted(os.listdir(self.lib / "Author" / f"Foo Part {part}")),
                             ["01.mp3", "02.mp3"])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores permissions")
    @mock.patch("audiobind.config.CONFIG.trash_retention_days", 0)
    def test_permission_denied_is_reported_separately_from_read_only(self):
        src = self.lib / "Author" / "Book"
        touch(str(src / "01.mp3"))
        self.state.save(audited_row(self.lib, UnitState(path="Author/Book", status="review")))
        src.chmod(0o500)
        try:
            status, body = self.post({"action": "delete", "path": "Author/Book", "confirm": True})
        finally:
            src.chmod(0o755)
        self.assertEqual(status, 200)
        self.assertTrue(body["source_kept"])
        self.assertIn("permission", body["source_kept_reason"])
        self.assertNotIn("read-only", body["source_kept_reason"])

    @mock.patch("audiobind.config.CONFIG.trash_retention_days", 0)
    def test_read_only_mount_says_read_only(self):
        touch(str(self.lib / "Author" / "Book" / "01.mp3"))
        self.state.save(audited_row(self.lib, UnitState(path="Author/Book", status="review")))
        error = OSError(errno.EROFS, "Read-only file system")
        with mock.patch.object(web, "remove_trashed", side_effect=error):
            status, body = self.post({"action": "delete", "path": "Author/Book", "confirm": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["source_kept"])
        self.assertIn("read-only", body["source_kept_reason"])
        self.assertIsNone(self.state.get("Author/Book"))


if __name__ == "__main__":
    unittest.main()
