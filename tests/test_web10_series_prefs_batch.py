"""2026-12-28-web-10: building the series shelf reads every series' edition preference in one query,
not one locked query per series (a cold book window and every library page paid that per group)."""

import json
import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import series, web
from audiobind.state import State, UnitState


class PrefsCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.state = State(pathlib.Path(self.dir.name))
        self.addCleanup(self.state.close)
        web._DETAIL_SHELF = (None, None, None)
        self.addCleanup(setattr, web, "_DETAIL_SHELF", (None, None, None))
        for s in range(6):
            for n in (1, 2):
                match = {"title": f"Book {n}", "series": f"Saga {s}", "sequence": str(n),
                         "authors": ["Someone"]}
                self.state.save(UnitState(path=f"S{s}/Book {n}", status="review", title=f"Book {n}",
                                          author="Someone", asin=f"B0S{s}BOOK0{n}",
                                          detail=json.dumps({"match": match})))

    def views(self):
        return {v["name"]: v for v in series.aggregate(self.state, refresh=False)["series"]}


class TheBatchedRead(PrefsCase):
    def test_the_shelf_does_not_query_each_series_preference(self):
        with mock.patch.object(State, "series_pref_get", side_effect=AssertionError("a query per series")):
            views = self.views()
        self.assertEqual(len(views), 6)

    def test_a_cold_book_window_does_not_query_each_series_preference(self):
        with mock.patch.object(State, "series_pref_get", side_effect=AssertionError("a query per series")), \
                self.assertNoLogs("audiobind", level="ERROR"):  # a swallowed build failure blanks the card
            html = web.render_detail(self.state, self.state.get("S3/Book 1"))
        self.assertIn("you have 2", html)  # the series card itself, not just the header's series name

    def test_the_preferences_read_once_for_the_whole_shelf(self):
        real = State.series_prefs_all
        calls = []

        def spy(state):
            calls.append(1)
            return real(state)

        with mock.patch.object(State, "series_prefs_all", spy):
            self.views()
        self.assertEqual(calls, [1])

    def test_each_series_still_gets_its_own_saved_preference(self):
        self.state.series_pref_set(series.group_key("Saga 1", "Someone"), "any")
        self.state.series_pref_set(series.group_key("Saga 4", "Someone"), "abridged")
        views = self.views()
        self.assertEqual(views["Saga 1"]["preference"], "any")
        self.assertEqual(views["Saga 4"]["preference"], "abridged")
        self.assertEqual(views["Saga 0"]["preference"], "unabridged")  # nothing saved: the default

    def test_the_batched_read_matches_the_single_read(self):
        keys = [series.group_key(f"Saga {s}", "Someone") for s in range(6)]
        self.state.series_pref_set(keys[2], "any")
        prefs = self.state.series_prefs_all()
        self.assertEqual(prefs, {keys[2]: "any"})
        for key in keys:
            self.assertEqual(prefs.get(key, "unabridged"), self.state.series_pref_get(key))


if __name__ == "__main__":
    unittest.main()
