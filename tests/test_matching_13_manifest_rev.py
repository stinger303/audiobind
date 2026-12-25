"""2026-12-23-matching-13: operator-visible writes that leave updated_at alone still move rev().

rev() was newest updated_at + row count. Publication quarantine (and its dismissal), a moved output
(set_output), a recorded legacy output root (set_output_root), a cleared detail blob and a locked
title/author all wrote the units row without touching updated_at, so open tabs polling /api/state
never learnt about them. updated_at stays as it was on purpose (it orders the library and keys the
re-check banner); a manifest counter moves in the same transaction instead.
"""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audiobind import web
from audiobind.state import State, UnitState

KEY = "Author/Book"


class RevMovesWithEveryOperatorVisibleWrite(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state = State(self.tmp / "config")
        self.addCleanup(self.state.close)
        self.folder = self.tmp / "out" / "Author" / "Book"
        self.folder.mkdir(parents=True)
        self.state.save(UnitState(path=KEY, status="converted", title="Book", author="Author",
                                  output=str(self.folder / "Book.m4b"), updated_at=100.0,
                                  detail='{"match": {"title": "Book"}}'))

    def updated_at(self):
        return self.state.connection.execute(
            "SELECT updated_at FROM units WHERE path = ?", (KEY,)).fetchone()[0]

    def assert_moves(self, write):
        rev, page, stamp = self.state.rev(), web._page_revision(self.state), self.updated_at()
        write()
        self.assertNotEqual(self.state.rev(), rev)
        self.assertNotEqual(web._page_revision(self.state), page)
        self.assertEqual(self.updated_at(), stamp, "updated_at orders the library; it must not move")

    def quarantine(self):
        attempt = self.state.begin_publication(KEY, {"stage": str(self.folder / ".audiobind-publish-x")})
        self.state.quarantine_publication(attempt, "Interrupted publication quarantined.")

    def test_quarantining_a_publication_moves_rev(self):
        self.assert_moves(self.quarantine)

    def test_dismissing_a_publication_quarantine_moves_rev(self):
        self.quarantine()
        self.assert_moves(lambda: self.assertTrue(self.state.dismiss_publication_quarantine(KEY)))

    def test_a_moved_output_moves_rev(self):
        with mock.patch("audiobind.state.CONFIG.output_root", self.tmp / "new"):
            self.assert_moves(lambda: self.assertTrue(
                self.state.set_output(KEY, str(self.tmp / "new" / "Book.m4b"))))

    def test_a_moved_output_with_rewritten_detail_moves_rev(self):
        self.assert_moves(lambda: self.assertTrue(
            self.state.set_output(KEY, str(self.tmp / "new" / "Book.m4b"), '{"moved": true}')))

    def test_recording_a_legacy_output_root_moves_rev(self):
        self.state.connection.execute("UPDATE units SET output_root = '' WHERE path = ?", (KEY,))
        self.assert_moves(lambda: self.assertTrue(self.state.set_output_root(KEY, str(self.tmp / "out"))))

    def test_clearing_the_detail_blob_moves_rev(self):
        self.assert_moves(lambda: self.assertTrue(self.state.clear_detail(KEY)))

    def test_a_lock_that_changes_the_shown_title_moves_rev(self):
        self.state.set_overrides(KEY, {"title": "Corrected Title"})
        self.state.connection.execute("DELETE FROM field_locks WHERE path = ?", (KEY,))
        self.state.connection.execute("UPDATE units SET title = 'Book' WHERE path = ?", (KEY,))
        self.assert_moves(lambda: self.state.lock_fields(KEY, ["title"]))
        self.assertEqual(self.state.get(KEY).title, "Corrected Title")

    def test_a_write_that_changes_nothing_leaves_rev_alone(self):
        rev = self.state.rev()
        self.assertFalse(self.state.set_output_root(KEY, "/elsewhere"))  # root already recorded
        self.assertFalse(self.state.set_output("Author/Missing", "/x.m4b"))
        self.assertTrue(self.state.clear_detail(KEY))
        rev = self.state.rev()
        self.assertFalse(self.state.clear_detail(KEY))
        self.assertEqual(self.state.rev(), rev)

    def test_a_rolled_back_quarantine_does_not_move_rev(self):
        attempt = self.state.begin_publication(KEY, {"stage": str(self.folder / ".audiobind-publish-x")})
        rev = self.state.rev()
        real = self.state.connection

        class Failing:
            def __getattr__(self, name):
                return getattr(real, name)

            def execute(self, sql, *args):
                if sql.startswith("DELETE FROM publications"):
                    raise RuntimeError("disk full")
                return real.execute(sql, *args)

        self.state.connection = Failing()
        try:
            with self.assertRaises(RuntimeError):
                self.state.quarantine_publication(attempt, "reason")
        finally:
            self.state.connection = real
        self.assertEqual(self.state.rev(), rev)


if __name__ == "__main__":
    unittest.main()
