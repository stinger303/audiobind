"""0.26.7-dev29 RUNTIME-UNKNOWN: a runtime nobody has must not veto a book that has its author and title.

Measured live (2026-12-02, dev28, ASIN B01K9COWRA): rung 1 found ``Missing aka Private Sydney`` and the
alias rule refused it - the tracker's search document has no runtime (``Torrent.hours`` is 0.0) and the
row's 6.5 h was not evidence (the catalogue has no runtime for the book; the real one is 18:43).

1. a wishlist row records where its ``hours`` came from (``hours_source``)
2. an unknown runtime on either side is no evidence: it neither passes nor fails a gate
3. a known runtime on both sides still vetoes hard, and the note names both numbers
4. the medium grade never borrows the alias's 1.00
"""

import pathlib
import sqlite3
import tempfile
import unittest
from unittest import mock

from audiobind import discover, series
from audiobind.state import State


def item(asin, hours=0, **extra):
    return {"asin": asin, "title": "A Book", "authors": ["Someone"], "hours": hours, **extra}


class StateCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        patch = mock.patch.object(series.REFRESHER, "schedule", return_value=False)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(discover, "catalog_authors", return_value=[])
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()


class TestHoursSource(StateCase):
    def test_a_row_written_by_the_catalogue_is_catalog(self):
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="catalog"))
        row = self.state.wishlist_get("B000000001")
        self.assertEqual((row["hours"], row["hours_source"]), (6.5, "catalog"))

    def test_a_row_with_no_stated_source_is_unknown(self):
        self.state.wishlist_add(item("B000000001", 6.5))
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "unknown")

    def test_no_number_is_never_a_source(self):
        self.state.wishlist_add(item("B000000001", 0, hours_source="catalog"))
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "unknown")

    def test_a_source_nobody_defined_is_unknown(self):
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="the-internet"))
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "unknown")

    def test_a_user_edit_is_user(self):
        self.state.wishlist_add(item("B000000001", 6.5))
        self.assertTrue(self.state.wishlist_set_hours("B000000001", 18.72, "user"))
        row = self.state.wishlist_get("B000000001")
        self.assertEqual((row["hours"], row["hours_source"]), (18.72, "user"))

    def test_an_edit_that_is_not_a_runtime_changes_nothing(self):
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="catalog"))
        for bad in (0, -1, "long", None):
            self.assertFalse(self.state.wishlist_set_hours("B000000001", bad, "user"))
        self.assertFalse(self.state.wishlist_set_hours("B000000001", 7, "guess"))
        self.assertFalse(self.state.wishlist_set_hours("B0NOSUCH00", 7, "user"))
        row = self.state.wishlist_get("B000000001")
        self.assertEqual((row["hours"], row["hours_source"]), (6.5, "catalog"))

    def test_an_existing_row_backfills_unknown(self):
        """A database from before the column: the row keeps its hours and is not called confirmed."""
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="catalog"))
        path = self.state.path
        self.state.close()
        raw = sqlite3.connect(path)
        raw.execute("ALTER TABLE wishlist DROP COLUMN hours_source")
        raw.commit()
        raw.close()
        self.state = State(pathlib.Path(self.dir.name))
        row = self.state.wishlist_get("B000000001")
        self.assertEqual((row["hours"], row["hours_source"]), (6.5, "unknown"))

    def test_the_api_row_carries_the_source(self):
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="catalog"))
        shown = discover.public_row(self.state.wishlist_get("B000000001"))
        self.assertEqual(shown["hours_source"], "catalog")


class TestWhereAnAddGetsItsHours(StateCase):
    def test_a_series_listing_is_the_catalogue(self):
        with mock.patch.object(discover, "known_product", return_value={
                "asin": "B000000001", "title": "T", "authors": ["A"], "hours": 10.5}):
            row, _ = discover.wishlist_item(self.state, {"asin": "B000000001"})
        self.assertEqual((row["hours"], row["hours_source"]), (10.5, "catalog"))

    def test_a_number_the_caller_typed_is_user(self):
        with mock.patch.object(discover, "known_product", return_value=None):
            row, _ = discover.wishlist_item(
                self.state, {"asin": "B000000001", "title": "T", "authors": ["A"], "hours": 7})
        self.assertEqual((row["hours"], row["hours_source"]), (7.0, "user"))

    def test_a_caller_cannot_claim_the_catalogue(self):
        with mock.patch.object(discover, "known_product", return_value=None):
            row, _ = discover.wishlist_item(self.state, {
                "asin": "B000000001", "title": "T", "authors": ["A"], "hours": 7, "hours_source": "catalog"})
        self.assertEqual(row["hours_source"], "user")


class TestConfirmHours(StateCase):
    def add_unknown(self, asin="B000000001", hours=6.5):
        self.state.wishlist_add(item(asin, hours))
        self.assertEqual(self.state.wishlist_get(asin)["hours_source"], "unknown")

    def test_the_catalogue_giving_the_same_runtime_confirms_it(self):
        self.add_unknown()
        with mock.patch.object(discover, "catalog_hours", return_value=6.5):
            self.assertEqual(discover.confirm_hours(self.state), ["B000000001"])
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "catalog")

    def test_the_catalogue_giving_none_confirms_nothing(self):
        """B01K9COWRA: stored 6.5, the catalogue has no runtime - it stays unknown."""
        self.add_unknown()
        with mock.patch.object(discover, "catalog_hours", return_value=0.0):
            self.assertEqual(discover.confirm_hours(self.state), [])
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "unknown")

    def test_the_catalogue_giving_another_runtime_confirms_nothing_and_changes_nothing(self):
        self.add_unknown()
        with mock.patch.object(discover, "catalog_hours", return_value=18.72):
            self.assertEqual(discover.confirm_hours(self.state), [])
        row = self.state.wishlist_get("B000000001")
        self.assertEqual((row["hours"], row["hours_source"]), (6.5, "unknown"))

    def test_a_row_with_a_source_is_not_asked_about(self):
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="user"))
        with mock.patch.object(discover, "catalog_hours") as asked:
            self.assertEqual(discover.confirm_hours(self.state), [])
        asked.assert_not_called()


if __name__ == "__main__":
    unittest.main()
