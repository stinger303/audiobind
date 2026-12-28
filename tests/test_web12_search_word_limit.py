"""2026-12-26-web-12: a library search with a pasted wall of words is refused with a message, not a crash.

Every search word is one more ``AND instr(...) > 0`` in the WHERE state._library_scope builds, and SQLite
refuses an expression deeper than 1000: about 1,000 words was ``OperationalError: Expression tree is too
large`` and no page. The page now refuses a search past MAX_SEARCH_TERMS words before any SQL is built and
says so in the table's empty line; the state layer refuses one too, as a ValueError rather than SQLite's."""

import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import web
from audiobind.config import CONFIG
from audiobind.state import MAX_SEARCH_TERMS, State, UnitState


class SearchWordLimit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        (root / "lib").mkdir()
        (root / "out").mkdir()
        saved = (CONFIG.library_root, CONFIG.output_root)
        CONFIG.library_root, CONFIG.output_root = root / "lib", root / "out"
        self.addCleanup(lambda: setattr(CONFIG, "library_root", saved[0]))
        self.addCleanup(lambda: setattr(CONFIG, "output_root", saved[1]))
        self.state = State(root / "state")
        self.addCleanup(self.state.connection.close)  # runs before the directory is removed
        self.state.save(UnitState(path="A/Book One", status="ready", title="Book One", author="Ann Writer"))
        patch = mock.patch.object(web, "in_flight_units", return_value=set())
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_thousand_words_render_a_page_that_says_why_and_shows_no_books(self):
        query = " ".join(f"w{i}" for i in range(1000))
        html = web.render(self.state, "all", query)  # was sqlite3.OperationalError
        self.assertIn("This search has 1,000 words; a search can have at most "
                      f"{MAX_SEARCH_TERMS}. Shorten it and search again.", html)
        self.assertEqual(html.count('class="urow"'), 0)
        self.assertIn('id="ab-search"', html)  # the search box is still there to shorten it in

    def test_the_refused_search_never_reaches_sqlite_even_on_a_later_page(self):
        query = " ".join(["book"] * (MAX_SEARCH_TERMS + 1))
        refuse = AssertionError("a refused search must not be queried")
        with mock.patch.object(State, "library_page", side_effect=refuse), \
                mock.patch.object(State, "library_series", side_effect=refuse), \
                mock.patch.object(State, "library_row", side_effect=refuse):
            html = web.render(self.state, "", query, "", "A/Book One", page=7)
        self.assertIn(f"This search has {MAX_SEARCH_TERMS + 1} words", html)

    def test_a_search_at_the_limit_still_runs_and_finds_the_book(self):
        html = web.render(self.state, "all", " ".join(["book"] * MAX_SEARCH_TERMS))
        self.assertIn('data-path="A/Book One"', html)
        self.assertNotIn("Shorten it and search again", html)

    def test_an_ordinary_search_with_no_hit_keeps_its_plain_line(self):
        html = web.render(self.state, "all", "zzzz")
        self.assertIn("no books match this filter", html)
        self.assertNotIn("Shorten it and search again", html)

    def test_the_state_layer_refuses_too_many_words_before_building_sql(self):
        kw = {"sort": ("scan", "desc"), "status_order": web.STATUS_ORDER, "tier_order": web.TIER_ORDER}
        with self.assertRaisesRegex(ValueError, f"at most {MAX_SEARCH_TERMS} words, not 1000"):
            self.state.library_page(terms=[f"w{i}" for i in range(1000)], **kw)
        with self.assertRaises(ValueError):
            self.state.library_series(terms=["x"] * (MAX_SEARCH_TERMS + 1))
        with self.assertRaises(ValueError):
            self.state.library_row("A/Book One", terms=["x"] * (MAX_SEARCH_TERMS + 1))
        total, units = self.state.library_page(terms=["book"] * MAX_SEARCH_TERMS, **kw)
        self.assertEqual((total, [u.path for u in units]), (1, ["A/Book One"]))

    def test_the_limit_sits_far_below_sqlites_expression_depth(self):
        # each word adds one AND level; the other clauses (status, queue, series, source) add a handful
        self.assertLess(MAX_SEARCH_TERMS, 1000 // 4)


if __name__ == "__main__":
    unittest.main()
