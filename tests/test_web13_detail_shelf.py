"""2026-12-26-web-13: opening one book reads that book's wishlist job, and builds the series shelf
once per library and series revision instead of on every open."""

import json
import pathlib
import tempfile
import unittest
from datetime import date
from unittest import mock

from audiobind import series, web
from audiobind.state import State, UnitState

MATCH = {"title": "One", "series": "Saga", "sequence": "1", "authors": ["Someone"]}


class DetailShelfCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.state = State(pathlib.Path(self.dir.name))
        self.addCleanup(self.state.close)
        web._DETAIL_SHELF = (None, None, None)
        self.addCleanup(setattr, web, "_DETAIL_SHELF", (None, None, None))
        for n in (1, 2):
            match = {**MATCH, "title": f"Book {n}", "sequence": str(n)}
            self.state.save(UnitState(path=f"S/Book {n}", status="review", title=f"Book {n}",
                                      author="Someone", asin=f"B0SERIES0{n}",
                                      detail=json.dumps({"match": match})))

    def open(self, path="S/Book 1"):
        return web.render_detail(self.state, self.state.get(path))

    def counting(self):
        real = series.aggregate
        calls = []

        def spy(state, refresh=True):
            calls.append(refresh)
            return real(state, refresh=refresh)

        return calls, mock.patch.object(series, "aggregate", side_effect=spy)


class TheWishlistRead(DetailShelfCase):
    def test_the_replacement_job_is_read_for_this_book_only(self):
        self.state.wishlist_add({"asin": "B0NEWCOPY1", "title": "Book 1", "replaces": "S/Book 1"})
        self.state.wishlist_add({"asin": "B0OTHER001", "title": "Else", "replaces": "S/Book 2"})
        for n in range(20):
            self.state.wishlist_add({"asin": f"B0WANT{n:04d}", "title": f"Want {n}"})
        with mock.patch.object(State, "wishlist_all", side_effect=AssertionError("every wishlist row")):
            html = self.open()
        self.assertIn("Replacement queued", html)

    def test_a_book_with_no_replacement_says_nothing(self):
        self.state.wishlist_add({"asin": "B0OTHER001", "title": "Else", "replaces": "S/Book 2"})
        self.assertNotIn("Replacement queued", self.open())


class TheSeriesShelf(DetailShelfCase):
    def test_a_second_open_does_not_rebuild_the_shelf_or_query_each_series(self):
        calls, spy = self.counting()
        with spy:
            first = self.open()
            per_series = AssertionError("a query per series")
            every_detail = AssertionError("every unit's detail")
            with mock.patch.object(State, "series_pref_get", side_effect=per_series), \
                    mock.patch.object(State, "series_rows", side_effect=every_detail):
                second = self.open()
                other = self.open("S/Book 2")
        self.assertEqual(calls, [False])  # once, and never the refresher's network-queueing path
        self.assertIn("Saga", first)
        self.assertIn("Saga", second)
        self.assertIn("Saga", other)

    def test_a_library_change_rebuilds_it(self):
        self.open()
        third = {**MATCH, "title": "Book 3", "sequence": "3"}
        self.state.save(UnitState(path="S/Book 3", status="review", title="Book 3", author="Someone",
                                  asin="B0SERIES03", detail=json.dumps({"match": third})))
        calls, spy = self.counting()
        with spy:
            html = self.open()
        self.assertEqual(calls, [False])
        self.assertIn("you have 3", html)

    def test_a_series_change_rebuilds_it(self):
        self.open()
        calls, spy = self.counting()
        with spy:
            self.state.series_pref_set(series.group_key("Saga", "Someone"), "any")
            self.open()
        self.assertEqual(calls, [False])

    def test_a_new_day_rebuilds_it(self):  # a release date can stop being "coming soon"
        self.open()
        calls, spy = self.counting()
        tomorrow = date.fromordinal(date.today().toordinal() + 1)
        with spy, mock.patch.object(web.catalog, "date") as fake:
            fake.today.return_value = tomorrow
            self.open()
        self.assertEqual(calls, [False])

    def test_another_database_with_the_same_revision_is_not_served_this_one(self):
        self.open()
        other_dir = tempfile.TemporaryDirectory()
        self.addCleanup(other_dir.cleanup)
        other = State(pathlib.Path(other_dir.name))
        self.addCleanup(other.close)
        other.save(UnitState(path="S/Book 1", status="review", title="Book 1"))
        with mock.patch.object(State, "rev", return_value=self.state.rev()), \
                mock.patch.object(State, "series_rev", return_value=self.state.series_rev()):
            html = web.render_detail(other, other.get("S/Book 1"))
        self.assertNotIn("Saga", html)

    def test_a_failed_build_is_not_kept_and_does_not_blank_the_window(self):
        with mock.patch.object(series, "aggregate", side_effect=RuntimeError("broken listing")), \
                self.assertLogs("audiobind", level="ERROR"):
            html = self.open()
        self.assertIn('data-path="S/Book 1"', html)
        self.assertNotIn("Saga &mdash;", html)
        self.assertIn("Saga &mdash;", self.open())


if __name__ == "__main__":
    unittest.main()
