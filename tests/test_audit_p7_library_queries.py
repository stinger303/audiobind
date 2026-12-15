"""AUDIT P7 item 2: the library page bounds its queries in SQLite before it sorts and hydrates.

``state.library_page`` must return exactly what filtering ``state.all()`` and ``web.sort_units`` used to leave
(the reference below IS that old code), except that a tie on everything now breaks by path instead of by
whatever SQLite happened to return."""

import itertools
import pathlib
import random
import tempfile
import unittest
from collections import Counter
from pathlib import PurePosixPath
from unittest import mock

from audiobind import state as state_mod
from audiobind import web
from audiobind.config import CONFIG
from audiobind.state import State, UnitState, output_folder_key

TITLES = ["Aurora: CV-01", "aurora: cv-02", "The Burning Room", "Éclat", "éclat", "", "Zed", "zed",
          "61 Hours", "Ørsted", "Dune", "Dune", "Hail Mary", "Æon", "ångström", "Straße"]
AUTHORS = ["Ryk Brown", "Michael Connelly", "", "Andy Weir", "Ünal", "ünal"]
STATUSES = ["converted", "ready", "review", "held", "failed", "interrupted", "gone"]
TIERS = ["HIGH", "MEDIUM", "LOW", "COLLECTION", "NONE", "", "high"]
COLUMNS = ("title", "why", "tier", "status", "runtime", "scan", "bogus")
SORTS = [(c, d) for c in COLUMNS for d in ("asc", "desc")]
QUERIES = ["", "ryk", "é", "ÉCLAT", "  the   burning ", "book 1", "dune dune", "zzzz", "straße", "a/"]


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = State(pathlib.Path(self.tmp.name) / "state")
        self.addCleanup(self.state.connection.close)  # runs before the directory is removed

    def put(self, at: float, **fields) -> None:
        with mock.patch("time.time", return_value=at):
            self.state.save(UnitState(**fields))

    def fill(self, rows=120, seed=3, distinct=True):
        rng = random.Random(seed)
        for i in range(rows):
            self.put(1000.0 + (i if distinct else i // 3),
                     path=f"{rng.choice('ABC')}/Book {i:03d}", status=rng.choice(STATUSES),
                     confidence=rng.choice(TIERS), title=rng.choice(TITLES), author=rng.choice(AUTHORS),
                     hours=rng.choice([0.0, 3.5, 3.5, 12.25, 40.0]))


def reference(state, *, status=None, statuses=None, exclude=(), query="", sort=("scan", "desc")):
    """The selection the page made before P7: everything, filtered and sorted in Python."""
    units = state.all(status, blobs=False)
    # the order SQLite hands rows back in when updated_at ties, made explicit and total
    units.sort(key=lambda u: u.path)
    units.sort(key=lambda u: -(u.updated_at or 0))
    if statuses is not None:
        units = [u for u in units if u.status in statuses]
    units = [u for u in units if u.path not in exclude]
    units = web.sort_units(units, *sort)
    return [u for u in units if web.search_matches(u, query)]


def page(state, *, status=None, statuses=None, exclude=(), query="", sort=("scan", "desc"), limit=None):
    return state.library_page(
        status=status, statuses=statuses, exclude=exclude, terms=web.search_terms(query), sort=sort,
        status_order=web.STATUS_ORDER, tier_order=web.TIER_ORDER, limit=limit)


class SameRowsSameOrder(Fixture):
    def check(self, **kw):
        want = reference(self.state, **{k: v for k, v in kw.items() if k != "limit"})
        total, got = page(self.state, **kw)
        limit = kw.get("limit")
        self.assertEqual(total, len(want), kw)
        self.assertEqual([u.path for u in got], [u.path for u in want][:limit], kw)
        fields = ("title", "status", "confidence", "hours", "updated_at")
        for mine, theirs in zip(got, want, strict=False):  # the lengths were compared by path above
            self.assertEqual([getattr(mine, f) for f in fields], [getattr(theirs, f) for f in fields])

    def test_every_sort_and_search_matches_the_python_selection(self):
        self.fill()
        for sort, query in itertools.product(SORTS, QUERIES):
            with self.subTest(sort=sort, query=query):
                self.check(sort=sort, query=query)

    def test_status_filters_the_attention_set_and_the_queue_exclusion(self):
        self.fill()
        queued = {u.path for u in self.state.all()[:9]}
        for sort in (("scan", "desc"), ("title", "asc"), ("tier", "desc")):
            for status, statuses in itertools.chain(
                    ((s, None) for s in STATUSES), [(None, web.ATTENTION_STATUSES), (None, None)]):
                for exclude in (set(), queued):
                    with self.subTest(sort=sort, status=status, attention=statuses is not None,
                                      queued=bool(exclude)):
                        self.check(status=status, statuses=statuses, exclude=exclude, sort=sort)

    def test_a_page_is_the_head_of_the_full_order_and_the_count_is_the_whole_selection(self):
        self.fill(rows=90)
        for sort in (("title", "desc"), ("runtime", "desc"), ("status", "asc")):
            for limit in (1, 7, 89, 90, 500):
                with self.subTest(sort=sort, limit=limit):
                    self.check(sort=sort, limit=limit, query="o")

    def test_equal_rows_come_in_path_order_every_time(self):
        for path in ("Z/last", "A/first", "M/mid", "B/second"):
            self.put(5.0, path=path, status="review", title="Same", hours=2.0, confidence="LOW")
        for sort in SORTS:
            with self.subTest(sort=sort):
                paths = [u.path for u in page(self.state, sort=sort)[1]]
                self.assertEqual(paths, ["A/first", "B/second", "M/mid", "Z/last"])

    def test_ties_in_the_time_still_match_the_reference_with_updated_at_shared_by_threes(self):
        self.fill(rows=90, distinct=False)
        for sort in SORTS:
            with self.subTest(sort=sort):
                self.check(sort=sort)

    def test_python_lower_decides_the_search_and_the_title_order(self):
        self.put(1.0, path="A/x", status="review", title="ÉCLAT", author="")
        self.put(2.0, path="A/y", status="review", title="b", author="ÜNAL")
        self.assertEqual([u.path for u in page(self.state, query="éclat")[1]], ["A/x"])
        self.assertEqual([u.path for u in page(self.state, query="ünal")[1]], ["A/y"])
        self.assertEqual([u.path for u in page(self.state, sort=("title", "asc"))[1]], ["A/y", "A/x"])

    def test_a_search_word_that_looks_like_sql_or_a_wildcard_is_only_text(self):
        self.put(1.0, path="A/100%", status="review", title="100% Sure")
        self.put(2.0, path="A/other", status="review", title="Other")
        for word in ("%", "_", "'", '"; DROP TABLE units; --', "100%"):
            self.check(query=word)
        self.assertEqual([u.path for u in page(self.state, query="%")[1]], ["A/100%"])

    def test_an_empty_library_and_a_missing_title(self):
        self.assertEqual(page(self.state, limit=5), (0, []))
        self.put(1.0, path="A/untitled", status="review", title="")
        self.put(2.0, path="A/apple", status="review", title="Apple")
        # a book with no title sorts by its path, as sort_units always did: "a/untitled" < "apple"
        ordered = page(self.state, sort=("title", "asc"))[1]
        self.assertEqual([u.path for u in ordered], ["A/untitled", "A/apple"])
        self.assertEqual([u.path for u in reference(self.state, sort=("title", "asc"))],
                         ["A/untitled", "A/apple"])
        self.assertEqual([u.path for u in page(self.state, query="untitled")[1]], ["A/untitled"])


class TheDeepLinkRow(Fixture):
    def test_a_row_is_found_only_inside_the_selection(self):
        self.fill(rows=40)
        victim = self.state.all("review")[0].path
        terms = web.search_terms("")
        self.assertEqual(self.state.library_row(victim, terms=terms).path, victim)
        self.assertEqual(self.state.library_row(victim, status="review", terms=terms).path, victim)
        self.assertIsNone(self.state.library_row(victim, status="failed", terms=terms))
        self.assertIsNone(self.state.library_row(victim, exclude={victim}, terms=terms))
        self.assertIsNone(self.state.library_row(victim, terms=["no-such-word"]))
        self.assertIsNone(self.state.library_row("no/such/book", terms=terms))
        self.assertIsNotNone(self.state.library_row(victim, statuses=("review",), terms=terms))
        self.assertIsNone(self.state.library_row(victim, statuses=("failed",), terms=terms))


class TheRenderBuildsOnlyWhatItShows(Fixture):
    def setUp(self):
        super().setUp()
        saved = (CONFIG.library_root, CONFIG.output_root)
        root = pathlib.Path(self.tmp.name)
        (root / "lib").mkdir()
        (root / "out").mkdir()
        CONFIG.library_root, CONFIG.output_root = root / "lib", root / "out"
        self.addCleanup(lambda: setattr(CONFIG, "library_root", saved[0]))
        self.addCleanup(lambda: setattr(CONFIG, "output_root", saved[1]))
        self.fill(rows=150)
        patch = mock.patch.object(web, "MAX_ROWS", 10)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(web, "in_flight_units", return_value=set())
        patch.start()
        self.addCleanup(patch.stop)

    def test_150_books_make_10_rows_and_10_unit_states_not_150(self):
        built = []
        real = state_mod._unit_from_row

        def counting(row):
            built.append(row["path"])
            return real(row)

        every_row = AssertionError("the page must not read every row")
        with mock.patch.object(state_mod, "_unit_from_row", counting), \
                mock.patch.object(State, "all", side_effect=every_row):
            html = web.render(self.state, "all")
        self.assertEqual(html.count('class="urow"'), 10)
        self.assertLessEqual(len(built), 10, built)
        self.assertIn("showing the first 10 of 150", html)

    def test_the_lookups_beside_the_rows_are_asked_for_the_visible_books_only(self):
        seen = {}
        lookups = ("all_locks", "all_asin_overrides", "all_pin_sources", "all_overrides",
                   "wishlist_replacing")
        for name in lookups:
            real = getattr(State, name)

            def spy(self, paths=None, _real=real, _name=name):
                seen[_name] = None if paths is None else list(paths)
                return _real(self, paths)

            patch = mock.patch.object(State, name, spy)
            patch.start()
            self.addCleanup(patch.stop)
        with mock.patch.object(State, "wishlist_all", side_effect=AssertionError("every wishlist row")):
            web.render(self.state, "all")
        for name, paths in seen.items():
            self.assertIsNotNone(paths, f"{name} was not given the page's paths")
            self.assertEqual(len(paths), 10, name)
        self.assertEqual(len(seen), 5)

    def test_a_deep_link_past_the_cap_adds_exactly_one_row_and_a_stranger_adds_none(self):
        order = reference(self.state, sort=web.read_sort(self.state))
        far, near = order[100].path, order[3].path
        self.assertEqual(web.render(self.state, "all", "", "", far).count('class="urow"'), 11)
        self.assertIn(f'data-path="{far}"', web.render(self.state, "all", "", "", far))
        self.assertEqual(web.render(self.state, "all", "", "", near).count('class="urow"'), 10)
        self.assertEqual(web.render(self.state, "all", "", "", "no/such").count('class="urow"'), 10)

    def test_a_queued_book_neither_shows_nor_counts_nor_rides_a_deep_link(self):
        order = reference(self.state, sort=web.read_sort(self.state))
        gone = order[120].path
        with mock.patch.object(web, "in_flight_units", return_value={gone}):
            html = web.render(self.state, "all", "", "", gone)
        self.assertNotIn(f'data-path="{gone}"', html)
        self.assertIn("showing the first 10 of 149", html)


class TheBatchedLookups(Fixture):
    def test_a_subset_is_exactly_the_matching_slice_of_the_whole(self):
        for i in range(30):
            self.put(1.0 + i, path=f"A/b{i}", status="review", title=f"T{i}")
        for i in range(0, 30, 2):
            self.state.set_asin_override(f"A/b{i}", f"B0{i:08d}", "download" if i % 4 == 0 else "")
        for i in range(0, 30, 3):
            self.state.lock_fields(f"A/b{i}", ["title", "author"])
            self.state.set_overrides(f"A/b{i}", {"title": f"Mine {i}"})
        subset = [f"A/b{i}" for i in range(5, 20)] + ["A/never-saved"]
        for name in ("all_locks", "all_asin_overrides", "all_pin_sources", "all_overrides"):
            whole = getattr(self.state, name)()
            self.assertTrue(whole, name)
            self.assertEqual(getattr(self.state, name)(subset),
                             {k: v for k, v in whole.items() if k in subset}, name)
            self.assertEqual(getattr(self.state, name)([]), {}, name)

    def test_wishlist_replacing_is_the_old_dictionary_over_the_whole_wishlist(self):
        jobs = [("B1", "A/one", 10), ("B2", "A/two", 20), ("B3", "A/one", 30), ("B4", "", 40),
                ("B5", "A/far", 50)]
        for asin, replaces, at in jobs:
            self.state.wishlist_add({"asin": asin, "title": asin, "authors": ["x"]})
            if replaces:
                self.state.connection.execute("UPDATE wishlist SET replaces = ?, added_at = ? WHERE asin = ?",
                                              (replaces, at, asin))
            else:
                self.state.connection.execute("UPDATE wishlist SET added_at = ? WHERE asin = ?", (at, asin))
        old = {job["replaces"]: job for job in self.state.wishlist_all() if job.get("replaces")}
        self.assertEqual(set(old), {"A/one", "A/two", "A/far"})
        got = self.state.wishlist_replacing(["A/one", "A/two", "A/other"])
        self.assertEqual(got, {k: old[k] for k in ("A/one", "A/two")})
        self.assertEqual(got["A/one"]["asin"], "B1")  # the older job wins, as the old pass left it
        self.assertEqual(self.state.wishlist_replacing([]), {})


class SharedOutputCountsAreSQL(Fixture):
    OUTPUTS = ["/out/Author/Book One/book.m4b", "/out/Author/Book One/book.m4b",
               "/out/Author/Book One/../Book One/x.m4b",
               "/out//Author//Other/o.m4b", "/out/Author/Series/One/a.m4b", "/out/Author/Series/Two/a.m4b",
               "/out/Author/Series/a.m4b", "/other/root/Book One/b.m4b", "rel/Book One/c.m4b", "rel/c.m4b",
               "/x.m4b", "", "/out/Author/Book One Extended/z.m4b"]

    def fill_outputs(self):
        for i, output in enumerate(self.OUTPUTS):
            self.put(1.0 + i, path=f"A/o{i}", status="converted", title=f"O{i}", output=output)

    def old_counts(self):
        counts = Counter()
        for _, output in self.state.outputs():
            folder = output_folder_key(output)
            counts.update((folder, *folder.parents))
        return counts

    def test_the_count_for_every_folder_matches_the_old_tally(self):
        self.fill_outputs()
        old = self.old_counts()
        folders = {output_folder_key(o) for o in self.OUTPUTS if o} | set(old)
        self.assertGreater(len(folders), 8)
        for folder in sorted(folders):
            with self.subTest(folder=str(folder)):
                self.assertEqual(self.state.output_folder_count(folder), old[folder])

    def test_a_folder_nobody_uses_counts_zero(self):
        self.fill_outputs()
        self.assertEqual(self.state.output_folder_count(PurePosixPath("/nowhere/at/all")), 0)

    def test_the_delete_summary_is_the_same_whether_counted_here_or_in_python(self):
        self.fill_outputs()
        old = self.old_counts()
        for i in range(len(self.OUTPUTS)):
            unit = self.state.get(f"A/o{i}")
            with mock.patch.object(web, "audiobind_wrote_output", return_value=True):
                want = web._delete_confirmation(unit, False, old, {})
                got = web.delete_preflight(self.state, unit.path)["summary"]
            self.assertEqual(got, want, unit.output)

    def test_the_tally_never_walks_every_row_in_python(self):
        self.fill_outputs()
        with mock.patch.object(State, "outputs", side_effect=AssertionError("every output row")):
            web.delete_preflight(self.state, "A/o0")


class TheDocumentedRoutesStayAsTheyWere(Fixture):
    def test_api_units_still_lists_every_row(self):
        self.fill(rows=30)
        self.assertEqual(len(self.state.all(None, blobs=False)), 30)
        self.assertEqual(len(self.state.all("review", blobs=False)),
                         sum(1 for u in self.state.all() if u.status == "review"))


if __name__ == "__main__":
    unittest.main()
