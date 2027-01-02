"""2026-12-28-web-3: a Delete whose rollback fails must stop, keep the row and the journal entry, and
name the paths left under a hidden name - never report that the source stayed put."""

import errno
import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import web

try:
    from test_d1_data_safety import DeleteCase
except ImportError:
    from tests.test_d1_data_safety import DeleteCase


def journal_paths(journal: pathlib.Path) -> list[str]:
    return sorted(entry["path"] for entry in web._journal_entries(journal))


class MoveAsideReturnsWhatItCouldNotPutBackTests(unittest.TestCase):
    def test_a_failed_rename_whose_undo_fails_returns_the_stranded_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            first, second = root / "a.mp3", root / "b.mp3"
            first.write_bytes(b"a")
            second.write_bytes(b"b")
            journal = root / "deletes.json"
            real_rename = web.os.rename

            def rename(src, dst, *args, **kw):
                if pathlib.Path(src) == second:
                    raise OSError(errno.EACCES, "Permission denied")
                return real_rename(src, dst, *args, **kw)

            with mock.patch.object(web.os, "rename", side_effect=rename), \
                    mock.patch.object(web.os, "link", side_effect=OSError(errno.EPERM, "nope")), \
                    self.assertLogs("audiobind", level="ERROR"):
                moved, error = web.move_aside([first, second], journal)
            self.assertEqual(error.errno, errno.EACCES)
            self.assertEqual(list(moved), [first], "the stranded path was dropped from the answer")
            self.assertTrue(moved[first].exists())
            self.assertFalse(first.exists())
            self.assertEqual(journal_paths(journal), [str(first)], "the journal lost the stranded entry")


class DeleteStopsWhenARollbackFailsTests(DeleteCase):
    def trash_names(self):
        return sorted(p.name for p in self.src.parent.iterdir() if p.name != "Book")

    def assert_stopped(self, status, body):
        trash = self.trash_names()
        self.assertEqual(len(trash), 1, trash)
        self.assertEqual(status, 500, body)
        self.assertFalse(body["ok"])
        self.assertFalse(body["source_removed"])
        self.assertEqual(body["stranded_paths"], [f"Author/{trash[0]}"])
        self.assertIn(f"Author/{trash[0]}", body["error"])
        self.assertTrue((self.out_book / "Book.m4b").exists(), "the converted copy was removed")
        self.assertIsNotNone(self.state.get(self.REL), "the row was dropped")
        journal = web.delete_journal(self.state)
        self.assertEqual(journal_paths(journal), [str(self.src)], "the journal lost the entry")
        # the startup recovery finishes the job once the cause is gone
        self.assertEqual(web.recover_deletes(journal), [self.src])
        self.assertTrue((self.src / "01.mp3").exists())
        self.assertEqual(self.trash_names(), [])

    def test_a_second_rename_failing_with_an_undo_failing_stops_the_delete(self):
        ghost = self.src.with_name("Ghost")
        real_move, real_rename = web.move_aside, web.os.rename

        def move(paths, journal):
            if self.src in paths:
                paths = [*paths, ghost]  # a second target, whose rename is refused
            return real_move(paths, journal)

        def rename(src, dst, *args, **kw):
            if pathlib.Path(src) == ghost:
                raise OSError(errno.EACCES, "Permission denied")
            if pathlib.Path(dst) == self.src:
                raise OSError(errno.EPERM, "Operation not permitted")  # the undo
            return real_rename(src, dst, *args, **kw)

        with mock.patch.object(web, "move_aside", side_effect=move), \
                mock.patch.object(web.os, "rename", side_effect=rename):
            status, body = self.delete()
        self.assert_stopped(status, body)

    @mock.patch("audiobind.config.CONFIG.trash_retention_days", 0)
    def test_a_refused_purge_with_an_undo_failing_stops_the_delete(self):
        real_remove, real_rename = web.remove_trashed, web.os.rename

        def remove(trash, root, entries):
            if trash.is_relative_to(self.lib):
                raise OSError(errno.EACCES, "Permission denied")
            return real_remove(trash, root, entries)

        def rename(src, dst, *args, **kw):
            if pathlib.Path(dst) == self.src:
                raise OSError(errno.EPERM, "Operation not permitted")  # the undo
            return real_rename(src, dst, *args, **kw)

        with mock.patch.object(web, "remove_trashed", side_effect=remove), \
                mock.patch.object(web.os, "rename", side_effect=rename):
            status, body = self.delete()
        self.assert_stopped(status, body)
        self.assertFalse(body["source_partial"])


if __name__ == "__main__":
    unittest.main()
