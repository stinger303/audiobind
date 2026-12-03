"""0.26.7-dev25 SEARCH-STRATEGY (1): a wishlist row carries the catalogue's author.

Live (2026-12-01) 5 of 17 rows had no author, so their tracker query was the bare title. Every add path
now fills the author from the catalogue record for the ASIN, and a repair fills rows stored without one.
Nothing here reaches the network: ``catalog.book`` / ``catalog.cached_book`` are faked.
"""

import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import catalog, discover
from audiobind.state import State

try:
    from test_watcher import WatcherCase, answer, entry
except ImportError:  # run from the repo root
    from tests.test_watcher import WatcherCase, answer, entry

BARE = "B000000001"
HAVE = "B000000002"
GONE = "B000000003"


def record(*names):
    return {"asin": "X", "title": "t", "authors": [{"asin": f"A{i}", "name": n} for i, n in enumerate(names)]}


class Catalogue:
    """A fake Audnex: ``records`` by ASIN; an ASIN not in it is the catalogue saying "no such book"."""

    def __init__(self, records):
        self.records, self.calls = records, []

    def book(self, asin):
        self.calls.append(asin)
        return self.records.get(asin, {})


class AuthorCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.state = State(pathlib.Path(self.dir.name))
        self.addCleanup(self.state.close)
        self.cat = Catalogue({BARE: record("James Patterson", "Someone Else"), HAVE: record("Wrong Name")})
        for target, fake in (("book", self.cat.book), ("cached_book", lambda asin: None)):
            patch = mock.patch.object(catalog, target, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def add_raw(self, asin, authors, title="A Book"):
        self.state.wishlist_add({"asin": asin, "title": title, "authors": authors})


class TestRepair(AuthorCase):
    def test_a_row_without_authors_gains_them_from_the_catalogue(self):
        self.add_raw(BARE, [])
        done = discover.repair_authors(self.state)
        self.assertEqual(done, [(BARE, ["James Patterson", "Someone Else"])])
        self.assertEqual(self.state.wishlist_get(BARE)["authors"], ["James Patterson", "Someone Else"])

    def test_a_catalogue_miss_leaves_the_row_byte_identical(self):
        self.add_raw(GONE, [])
        before = self.state.connection.execute("SELECT * FROM wishlist WHERE asin = ?", (GONE,)).fetchone()
        before = tuple(before)
        self.assertEqual(discover.repair_authors(self.state), [])
        after = tuple(self.state.connection.execute("SELECT * FROM wishlist WHERE asin = ?", (GONE,)).fetchone())
        self.assertEqual(before, after)
        self.assertEqual(self.state.wishlist_get(GONE)["authors"], [])

    def test_a_record_with_no_author_name_is_a_miss_not_an_invented_author(self):
        self.cat.records[GONE] = {"asin": GONE, "authors": [{"asin": "A1"}, {"name": "  "}]}
        self.add_raw(GONE, [])
        self.assertEqual(discover.repair_authors(self.state), [])
        self.assertEqual(self.state.wishlist_get(GONE)["authors"], [])

    def test_an_outage_is_a_miss(self):
        self.add_raw(BARE, [])
        with mock.patch.object(catalog, "book", side_effect=catalog.CatalogUnavailable("down")):
            self.assertEqual(discover.repair_authors(self.state), [])
        self.assertEqual(self.state.wishlist_get(BARE)["authors"], [])

    def test_no_second_network_call_for_a_row_that_already_has_an_author(self):
        self.add_raw(HAVE, ["Real Author"])
        self.add_raw(BARE, [])
        discover.repair_authors(self.state)
        self.assertEqual(self.cat.calls, [BARE], "only the row without an author was looked up")
        self.assertEqual(self.state.wishlist_get(HAVE)["authors"], ["Real Author"])
        self.cat.calls.clear()
        discover.repair_authors(self.state)
        self.assertEqual(self.cat.calls, [], "every row has an author now: nothing is asked")

    def test_an_existing_author_is_never_replaced(self):
        self.add_raw(HAVE, ["Real Author"])
        self.assertFalse(self.state.wishlist_set_authors(HAVE, ["Wrong Name"]))
        self.assertEqual(self.state.wishlist_get(HAVE)["authors"], ["Real Author"])

    def test_filling_the_author_touches_nothing_else(self):
        self.add_raw(BARE, [])
        self.state.wishlist_record_check(BARE, "not found", miss=True)
        before = dict(self.state.wishlist_get(BARE))
        discover.repair_authors(self.state)
        after = dict(self.state.wishlist_get(BARE))
        before.pop("authors"), after.pop("authors")
        self.assertEqual(before, after)

    def test_skip_and_limit(self):
        for n in range(4):
            self.add_raw(f"B00000010{n}", [])
        asked = []
        discover.repair_authors(self.state, limit=2, skip={"B000000100"}, asked=asked)
        self.assertEqual(asked, ["B000000101", "B000000102"])


class TestAddTime(AuthorCase):
    def test_an_add_without_authors_stores_the_catalogue_authors(self):
        item, added, error = discover.add(self.state, {"asin": BARE, "title": "Missing", "origin": "api"})
        self.assertEqual((added, error), (True, ""))
        self.assertEqual(item["authors"], ["James Patterson", "Someone Else"])

    def test_an_add_that_names_authors_asks_the_catalogue_nothing(self):
        item, _, _ = discover.add(self.state, {"asin": HAVE, "title": "T", "authors": ["Posted Author"]})
        self.assertEqual(item["authors"], ["Posted Author"])
        self.assertEqual(self.cat.calls, [])

    def test_an_add_the_catalogue_cannot_answer_stays_empty(self):
        item, added, _ = discover.add(self.state, {"asin": GONE, "title": "T"})
        self.assertTrue(added)
        self.assertEqual(item["authors"], [])

    def test_want_missing_fills_an_entry_without_an_author(self):
        shelf = {"series": [{"slug": "s", "name": "S", "known": True, "author": "",
                             "missing": [{"asin": BARE, "title": "One", "n": "1"}]}]}
        with mock.patch.object(discover.series_mod, "aggregate", return_value=shelf):
            result, status, _ = discover.want_missing(self.state, "s")
        self.assertEqual(status, 200)
        self.assertEqual(result["added"], [BARE])
        self.assertEqual(self.state.wishlist_get(BARE)["authors"], ["James Patterson", "Someone Else"])


class TestWatcherRepairs(WatcherCase):
    """The watcher repairs before it searches, so the first query already carries the author."""

    def setUp(self):
        super().setUp()
        self.cat = Catalogue({BARE: record("James Patterson")})
        for target, fake in (("book", self.cat.book), ("cached_book", lambda asin: None)):
            patch = mock.patch.object(catalog, target, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_first_search_after_the_repair_carries_the_author(self):
        self.want(BARE, title="Missing", authors=())
        client = self.fake_tracker(answer(entry(1001, "Missing", author="James Patterson")),
                                   (200, {}, b"d4:infod4:name1:aee"))
        with mock.patch.object(client, "search", wraps=client.search) as search:
            self.cycle()
        self.assertEqual(self.row(BARE)["authors"], ["James Patterson"])
        # the author is in the text as well as in the author field (SEARCH-AUTHOR-ALIAS)
        self.assertEqual(search.call_args_list[0], mock.call("Missing James Patterson", "James Patterson"))

    def test_a_row_the_catalogue_cannot_answer_is_not_asked_again_every_cycle(self):
        self.want(GONE, title="Nothing Known", authors=())
        self.fake_tracker(answer(), answer())
        self.cycle()
        self.cycle()
        self.assertEqual(self.cat.calls, [GONE], "one lookup, then remembered as unanswerable")
        self.assertEqual(self.row(GONE)["authors"], [])


if __name__ == "__main__":
    unittest.main()
