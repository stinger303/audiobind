"""AB-SERIES-SLOT: which entry a series number names, and honest owned counts.

Fixtures only: no network, and never the real recording index (a tiny one is built in a temp dir).
"""

import json
import pathlib
import re
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from audiobind import catalog_index, series, web
from audiobind.state import State, UnitState

SERIES_ASIN = "B0SERIES01"


def product(asin, title, seq, minutes, fmt="unabridged", series_name="Red Rising Saga", language="english"):
    """One raw Audible catalog product, as ``catalog.series_products`` returns it."""
    return {
        "asin": asin,
        "title": title,
        "language": language,
        "runtime_length_min": minutes,
        "format_type": fmt,
        "series": [{"asin": SERIES_ASIN, "title": series_name, "sequence": str(seq)}],
    }


def pick(products, owned=(), name="Red Rising Saga"):
    return series.pick_series(products, name, set(owned))


def slot(result, number):
    """The numbered entry at ``number`` in a pick_series result."""
    found = [e for e in result["entries"] if series.seq_number(e["sequence"]) == number and not e.get("part")]
    assert len(found) <= 1, found
    return found[0] if found else None


WHOLE = product("B0C28WLQP1", "Light Bringer", 6, 1808)
PART = product("B0HGNJYKW9", "Light Bringer (1 of 3) [Dramatized Adaptation]", 6, 603)


# ------------------------------------------------------------------ change 1: the fullest entry wins
class TestPreferFullest(unittest.TestCase):
    def test_longer_wins_dramatised_first(self):
        self.assertEqual(slot(pick([product("B0SHOR0001", "Light Bringer", 6, 603), WHOLE]), 6)["asin"],
                         "B0C28WLQP1")

    def test_longer_wins_whole_first(self):
        self.assertEqual(slot(pick([WHOLE, product("B0SHOR0001", "Light Bringer", 6, 603)]), 6)["asin"],
                         "B0C28WLQP1")

    def test_owned_short_edition_stays_available_behind_full_reading(self):
        short = product("B0SHOR0001", "Light Bringer", 6, 603)
        for order in ([short, WHOLE], [WHOLE, short]):
            picked = pick(order, owned={"B0SHOR0001"})
            self.assertEqual(slot(picked, 6)["asin"], "B0C28WLQP1")
            full, abridged = picked["alts"]["6"]
            self.assertTrue(series.prefer_entry(abridged, full, {"B0SHOR0001"}))

    def test_equal_runtime_falls_to_unabridged_in_both_orders(self):
        abr = product("B0ABRIGED1", "Light Bringer", 6, 900, fmt="abridged")
        full = product("B0UNABIDG1", "Light Bringer", 6, 900, fmt="unabridged")
        for order in ([abr, full], [full, abr]):
            self.assertEqual(slot(pick(order), 6)["asin"], "B0UNABIDG1")

    def test_equal_runtime_and_format_keeps_earlier_arrival(self):
        a = product("B0FIRS0001", "Light Bringer", 6, 900)
        b = product("B0SECOD001", "Light Bringer", 6, 900)
        self.assertEqual(slot(pick([a, b]), 6)["asin"], "B0FIRS0001")
        self.assertEqual(slot(pick([b, a]), 6)["asin"], "B0SECOD001")

    def test_runtime_beats_format_type(self):
        """format_type is a tie-break only: a longer abridged-labelled edition still wins."""
        long_abr = product("B0LONGBR01", "World War Z: The Complete Edition", 1, 729, fmt="abridged")
        short_full = product("B0SHORFUL1", "World War Z", 1, 400, fmt="unabridged")
        for order in ([long_abr, short_full], [short_full, long_abr]):
            self.assertEqual(slot(pick(order, name="Red Rising Saga"), 1)["asin"], "B0LONGBR01")

    def test_missing_runtime_loses_to_any_runtime(self):
        none = product("B0NORUTIM1", "Light Bringer", 6, 0)
        for order in ([none, WHOLE], [WHOLE, none]):
            self.assertEqual(slot(pick(order), 6)["asin"], "B0C28WLQP1")

    def test_prefer_entry_docstring_states_the_order(self):
        doc = series.prefer_entry.__doc__
        for word in ("own", "runtime_min", "unabridged", "earlier arrival"):
            self.assertIn(word, doc)


# ------------------------------------------------------------------ change 2: a part is not a book
PART_TITLES = [
    "Light Bringer (1 of 3) [Dramatized Adaptation]",
    "Light Bringer (2 of 3)",
    "Light Bringer 3 of 3",
    "Light Bringer: Part 1 of 2",
    "Light Bringer [Dramatized Adaptation]",
    "Light Bringer (DRAMATIZED ADAPTATION)",
    "Light Bringer - Full Cast Edition",
    "light bringer (full-cast recording)",
    "Light Bringer (GraphicAudio)",
    "Light Bringer: Graphic Audio",
    "Light Bringer - An Audio Drama",
    "Light Bringer (Radio Drama)",
    "Light Bringer (Dramatised Adaptation)",
]


class TestPartsAreNotBooks(unittest.TestCase):
    def test_each_pattern_lands_in_extras_never_in_a_slot(self):
        for title in PART_TITLES:
            with self.subTest(title=title):
                self.assertTrue(series.is_part_title(title))
                for products in ([product("B0PARTART1", title, 6, 603)],
                                 [product("B0PARTART1", title, 6, 603), WHOLE]):
                    result = pick(products)
                    self.assertEqual(
                        [e["asin"] for e in result["entries"] if e.get("part")], ["B0PARTART1"])
                    self.assertNotEqual((slot(result, 6) or {}).get("asin"), "B0PARTART1")

    def test_whole_book_keeps_the_slot_when_the_part_arrives_first(self):
        result = pick([PART, WHOLE])
        self.assertEqual(slot(result, 6)["asin"], "B0C28WLQP1")
        self.assertIn("B0HGNJYKW9", [e["asin"] for e in result["entries"] if e.get("part")])

    def test_dark_age_whole_over_its_part(self):
        whole = product("B0DARKGE01", "Dark Age", 5, 2038)
        part = product("B0DARKGE02", "Dark Age (1 of 3) [Dramatized Adaptation]", 5, 684)
        for order in ([part, whole], [whole, part]):
            self.assertEqual(slot(pick(order), 5)["asin"], "B0DARKGE01")

    def test_a_title_with_abridged_is_not_demoted(self):
        title = "World War Z: The Complete Edition (Abridged)"
        edition = product("B00BIKAVHS", title, 1, 729, fmt="abridged")
        self.assertFalse(series.is_part_title(edition["title"]))
        self.assertEqual(slot(pick([edition]), 1)["asin"], "B00BIKAVHS")

    def test_ordinary_titles_are_not_parts(self):
        for title in ("Light Bringer", "Iron Gold", "Book of the Dead", "Out of Africa", "Catch-22",
                      "The 7 Habits of Highly Effective People", "Cast of Shadows", "A Drama of Kings"):
            with self.subTest(title=title):
                self.assertFalse(series.is_part_title(title))

    def test_a_series_of_only_parts_has_no_numbered_slot(self):
        result = pick([PART, product("B0HGNJYKW8", "Light Bringer (2 of 3) [Dramatized Adaptation]", 6, 590)])
        self.assertIsNone(slot(result, 6))
        self.assertEqual(len(result["entries"]), 2)


class StateCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        patcher = mock.patch.object(series.REFRESHER, "schedule", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.dir.cleanup)
        self.addCleanup(self.state.close)

    def hold(self, path, title, asin="", seq="", status="converted", name="Red Rising Saga",
             author="Pierce Brown"):
        detail = {"match": {"asin": asin, "title": title, "authors": [author], "series": name,
                            "sequence": seq}}
        self.state.save(UnitState(path=path, status=status, asin=asin, title=title, author=author,
                                  detail=json.dumps(detail), output=""))

    def listing(self, products, name="Red Rising Saga", author="Pierce Brown", owned=()):
        picked = series.pick_series(products, name, set(owned))
        key = series.group_key(name, author)
        payload = {**picked, "fetched_at": time.time()}
        self.state.series_cache_put(key, True, payload,
                                    [(e["asin"], e.get("image", "")) for e in picked["entries"]])
        return picked

    def view(self, name="Red Rising Saga"):
        found = [v for v in series.aggregate(self.state, refresh=False)["series"]
                 if series.series_key(v["name"]) == series.series_key(name)]
        self.assertEqual(len(found), 1)
        return found[0]


def three(extra=()):
    return [product("B0RR000001", "Red Rising", 1, 960), product("B0RR000002", "Golden Son", 2, 1200),
            product("B0RR000003", "Morning Star", 3, 1100), *extra]


class TestPartsOnTheShelf(StateCase):
    def test_part_is_an_extra_and_never_a_missing_slot(self):
        self.hold("a/1", "Red Rising", "B0RR000001", "1")
        self.hold("a/2", "Golden Son", "B0RR000002", "2")
        self.hold("a/3", "Morning Star", "B0RR000003", "3")
        self.listing(three([PART]))
        view = self.view()
        self.assertEqual((view["total"], view["have"], view["missing"]), (3, 3, []))
        kinds = {e["asin"]: e["kind"] for e in view["extras"]}
        self.assertEqual(kinds, {"B0HGNJYKW9": "part"})
        self.assertEqual([t["n"] for t in view["tiles"]], [1, 2, 3])

    def test_whole_book_is_the_missing_slot_not_the_part(self):
        self.hold("a/1", "Red Rising", "B0RR000001", "1")
        self.hold("a/2", "Golden Son", "B0RR000002", "2")
        self.listing([*three()[:2], PART, WHOLE])
        view = self.view()
        self.assertEqual([(m["n"], m["asin"]) for m in view["missing"]], [(6, "B0C28WLQP1")])


# ------------------------------------------------------------------ change 3: owned counts entries
KONDO = "Marie Kondo"


def kondo(extra=()):
    return [product("B0DPR9BSLT", "The Life-Changing Magic of Tidying Up", 1, 400, series_name=KONDO),
            product("B0DPR9SPRK", "Spark Joy", 2, 600, series_name=KONDO), *extra]


class TestOwnedCountsEntries(StateCase):
    def kondo_listing(self, products=None):
        return self.listing(products or kondo(), name=KONDO, author="Marie Kondo")

    def hold_kondo(self, path, asin="B0DPR9BSLT", seq="1", status="converted"):
        self.hold(path, "The Life-Changing Magic of Tidying Up", asin, seq, status, KONDO, "Marie Kondo")

    def test_two_rows_of_one_asin_count_once(self):
        self.hold_kondo("lib/a", status="review")
        self.hold_kondo("lib/b", status="converted")
        self.kondo_listing()
        view = self.view(KONDO)
        self.assertEqual(view["books"], 2)
        self.assertEqual((view["owned"], view["have"], view["total"]), (1, 1, 2))
        self.assertEqual([m["n"] for m in view["missing"]], [2])
        self.assertEqual(series.public(view)["owned"], 1)

    def test_two_asins_of_one_number_count_once(self):
        self.hold_kondo("lib/a", asin="B0DPR9BSLT")
        self.hold_kondo("lib/b", asin="B0OTHEEDN1", seq="1")  # another edition, same number
        self.kondo_listing()
        view = self.view(KONDO)
        self.assertEqual((view["owned"], view["have"], view["total"]), (1, 1, 2))
        self.assertEqual([m["n"] for m in view["missing"]], [2])

    def test_owned_never_exceeds_total_or_contradicts_missing(self):
        self.hold_kondo("lib/a")
        self.hold_kondo("lib/b")
        self.kondo_listing()
        view = self.view(KONDO)
        self.assertEqual(view["owned"] + len(view["missing"]), view["total"])

    def test_every_number_owned_reads_n_of_n_and_has_no_missing_row(self):
        self.hold("a/1", "Red Rising", "B0RR000001", "1")
        self.hold("a/1b", "Red Rising", "B0RR000001", "1", status="review")  # a duplicate row
        self.hold("a/2", "Golden Son", "B0RR000002", "2")
        self.hold("a/3", "Morning Star", "B0RR000003", "3")
        self.listing(three())
        view = self.view()
        self.assertEqual((view["owned"], view["total"], view["missing"]), (3, 3, []))
        card = web._series_card(view)
        self.assertIn('<b>3</b><span class="ab-series-of">of 3 owned</span>', card)
        self.assertIn("COMPLETE", card)
        self.assertNotIn("MISSING", card)
        self.assertEqual(web._series_panel(view), "")

    def test_an_i_have_this_mark_counts_as_one_entry_held(self):
        self.hold_kondo("lib/a")
        self.kondo_listing()
        self.state.set_owned_mark("B0DPR9SPRK", True)
        view = self.view(KONDO)
        self.assertEqual((view["owned"], view["total"], view["missing"]), (2, 2, []))

    def test_shelf_membership_still_gates_on_books(self):
        """Two rows of one ASIN still earn a card when the listing has one numbered entry and an extra."""
        self.hold_kondo("lib/a")
        self.hold_kondo("lib/b")
        listing = [kondo()[0], product("B0KONDEXT1", "A Novella", "", 100, series_name=KONDO)]
        self.kondo_listing(listing)
        self.assertEqual(self.view(KONDO)["owned"], 1)

    def test_an_unknown_total_still_counts_books(self):
        self.hold_kondo("lib/a")
        self.hold_kondo("lib/b")
        view = self.view(KONDO)
        self.assertFalse(view["known"])
        self.assertEqual(view["owned"], 2)


# ------------------------------------------------------------------ change 4: the index vetoes, never votes
try:
    from test_catalog_index import PEOPLE, SCHEMA, IndexMixin
except ImportError:
    from tests.test_catalog_index import PEOPLE, SCHEMA, IndexMixin

RR = "Red Rising Saga"
#: (work, title, position, [(recording slug, abridged, minutes or None, [asins])])
INDEX_WORKS = [
    ("w-rr1", "Red Rising", "1", [("t-2014", 0, 960, ["B0RR000001"])]),
    ("w-rr2", "Golden Son", "2", [("t-2015", 0, None, ["B0RR000002"])]),  # position known, no runtime
    ("w-rr4", "Iron Gold", "4", [("t-2018", 0, 1300, ["B0RR000004", "B0RR0004UK"])]),
    ("w-rr5", "Dark Age", "5", [("t-2019", 0, 2038, ["B0DARKGE01"]), ("a-2019", 1, 700, ["B0DARKBR01"])]),
    ("w-rr6", "Light Bringer", "6", [("t-2023", 0, 1808, ["B0C28WLQP1"])]),
]


def build_rr_index(path: pathlib.Path) -> pathlib.Path:
    con = sqlite3.connect(str(path))
    con.executescript(SCHEMA)
    con.execute("INSERT INTO meta VALUES ('schema_version', '14')")
    con.executemany("INSERT INTO people VALUES (?, ?)", PEOPLE)
    con.execute("INSERT INTO series VALUES ('s-rr', ?)", (RR,))
    con.execute("INSERT INTO search_fts VALUES ('series', 's-rr', ?, '')", (RR,))
    for work_id, title, position, recordings in INDEX_WORKS:
        con.execute("INSERT INTO works VALUES (?, ?, 'english')", (work_id, title))
        con.execute("INSERT INTO search_fts VALUES ('work', ?, ?, 'Pierce Brown')", (work_id, title))
        con.execute("INSERT INTO series_works VALUES ('s-rr', ?, ?)", (work_id, position))
        for slug, abridged, minutes, asins in recordings:
            con.execute("INSERT INTO recordings VALUES (?, ?, ?, 'english', ?, '2020-01-01', 'Pub', NULL)",
                        (work_id, slug, abridged, minutes))
            con.executemany("INSERT INTO recording_asins VALUES ('us', ?, ?, ?)",
                            [(a, work_id, slug) for a in asins])
    con.commit()
    con.close()
    return path


def rr_entries(changes=None):
    """The listing under test, one entry per number; ``changes`` swaps (asin, title, minutes) at a number."""
    base = {
        1: ("B0RR000001", "Red Rising", 960),
        2: ("B0RR000002", "Golden Son", 1200),
        3: ("B0RR000003", "Morning Star", 1100),  # not in the index at all
        4: ("B0RR000004", "Iron Gold", 1300),
        5: ("B0DARKGE01", "Dark Age", 2038),
        6: ("B0HGNJYKW9", "Light Bringer", 603),  # the short thing standing in for the whole book
    }
    base.update(changes or {})
    return [{"asin": a, "title": t, "sequence": str(n), "hours": round(m / 60, 1), "runtime_min": m,
             "image": ""} for n, (a, t, m) in sorted(base.items())]


class IndexSlotCase(IndexMixin, StateCase):
    def setUp(self):
        super().setUp()
        series._index_memo.clear()
        self.addCleanup(series._index_memo.clear)
        catalog_index.index_dir().mkdir(parents=True, exist_ok=True)
        build_rr_index(catalog_index.db_path())
        catalog_index.reset()
        self.hold("a/1", "Red Rising", "B0RR000001", "1")

    def store(self, entries):
        key = series.group_key(RR, "Pierce Brown")
        payload = {"series_asin": SERIES_ASIN, "title": RR, "entries": entries, "fetched_at": time.time()}
        self.state.series_cache_put(key, True, payload, [(e["asin"], "") for e in entries])

    def numbers(self, view, key):
        return [m["n"] for m in view[key]]


class TestIndexVeto(IndexSlotCase):
    def test_disagreement_over_five_percent_is_uncertain_and_not_wanted(self):
        self.store(rr_entries())
        view = self.view()
        self.assertEqual(self.numbers(view, "uncertain"), [6])
        self.assertEqual(view["uncertain"][0]["index_hours"], 30.1)
        self.assertEqual(self.numbers(view, "missing"), [2, 3, 4, 5])
        self.assertEqual(next(t["kind"] for t in view["tiles"] if t["n"] == 6), "uncertain")

    def test_uncertain_is_not_reachable_by_want_all(self):
        from audiobind import discover
        self.store(rr_entries())
        result, status, error = discover.want_missing(self.state, self.view()["slug"])
        self.assertEqual(status, 200, error)
        self.assertEqual(sorted(result["added"]), ["B0DARKGE01", "B0RR000002", "B0RR000003", "B0RR000004"])
        self.assertNotIn("B0HGNJYKW9", self.state.wishlist_asins())

    def test_uncertain_renders_a_quiet_line_not_a_want_row(self):
        self.store(rr_entries())
        view = self.view()
        self.assertIn("check which edition: index says 30.1h", web._series_card(view))
        panel = web._series_panel(view)
        self.assertNotIn("B0HGNJYKW9", panel)
        self.assertNotIn("check which edition", panel)

    def test_threshold_is_five_percent_of_the_index_runtime(self):
        for minutes, expect in ((1808, []), (1898, []), (1718, []), (1900, [6]), (1717, [6]), (603, [6])):
            with self.subTest(minutes=minutes):
                series._index_memo.clear()
                self.store(rr_entries({6: ("B0HGNJYKW9", "Light Bringer", minutes)}))
                self.assertEqual(self.numbers(self.view(), "uncertain"), expect)

    def test_asin_of_the_works_recording_marks_confirmed(self):
        self.store(rr_entries())
        view = self.view()
        self.assertIn(4, view["confirmed"])  # B0RR000004 is a recording of work w-rr4
        self.assertIn(4, self.numbers(view, "missing"), "confirmed changes nothing about being wanted")
        self.assertNotIn(4, self.numbers(view, "uncertain"))

    def test_other_region_asin_of_the_same_work_is_confirmed(self):
        self.store(rr_entries({4: ("B0RR0004UK", "Iron Gold", 1300)}))
        self.assertIn(4, self.view()["confirmed"])

    def test_a_work_with_an_abridged_recording_is_not_contradicted_by_either(self):
        for minutes in (2038, 700):  # the index holds a 2038 and a 700 minute recording of Dark Age
            with self.subTest(minutes=minutes):
                series._index_memo.clear()
                self.store(rr_entries({5: ("B0DARKGE01", "Dark Age", minutes)}))
                self.assertNotIn(5, self.numbers(self.view(), "uncertain"))

    def test_position_without_a_runtime_says_nothing(self):
        self.store(rr_entries())
        view = self.view()
        self.assertIn(2, self.numbers(view, "missing"))
        self.assertNotIn(2, self.numbers(view, "uncertain"))
        self.assertNotIn(2, view["confirmed"])

    def test_position_the_index_lacks_says_nothing_and_makes_no_gap(self):
        self.store(rr_entries())
        view = self.view()
        self.assertIn(3, self.numbers(view, "missing"))
        self.assertNotIn(3, view["confirmed"] + self.numbers(view, "uncertain"))
        self.assertEqual(view["total"], 6)

    def test_a_series_the_index_does_not_know_says_nothing(self):
        self.store(rr_entries())
        con = sqlite3.connect(str(catalog_index.db_path()))
        con.execute("DELETE FROM series")
        con.execute("DELETE FROM search_fts WHERE kind = 'series'")
        con.commit()
        con.close()
        catalog_index.reset()
        series._index_memo.clear()
        view = self.view()
        self.assertEqual((view["uncertain"], view["confirmed"]), ([], []))
        self.assertEqual(self.numbers(view, "missing"), [2, 3, 4, 5, 6])

    def test_a_held_slot_is_never_questioned(self):
        self.hold("a/6", "Light Bringer", "B0HGNJYKW9", "6")
        self.store(rr_entries())
        view = self.view()
        self.assertNotIn(6, self.numbers(view, "uncertain"))
        self.assertEqual(view["owned"], 2)

    def test_complete_card_with_an_uncertain_slot_is_not_called_complete(self):
        for n, asin, title in ((2, "B0RR000002", "Golden Son"), (3, "B0RR000003", "Morning Star"),
                               (4, "B0RR000004", "Iron Gold"), (5, "B0DARKGE01", "Dark Age")):
            self.hold(f"a/{n}", title, asin, str(n))
        self.store(rr_entries())
        view = self.view()
        self.assertEqual((view["owned"], view["total"], view["missing"]), (5, 6, []))
        card = web._series_card(view)
        self.assertNotIn("COMPLETE", card)
        self.assertNotIn("nothing to chase", card)
        self.assertIn("check which edition", card)
        self.assertIn("an edition check", web.series_hook_html(view))

    def test_json_carries_the_uncertain_slot(self):
        self.store(rr_entries())
        out = series.public(self.view())
        self.assertEqual([u["n"] for u in out["uncertain"]], [6])
        self.assertEqual(out["uncertain"][0]["index_hours"], 30.1)

    def test_an_index_that_raises_never_breaks_the_shelf(self):
        self.store(rr_entries())
        with mock.patch.object(catalog_index, "lookup", side_effect=RuntimeError("boom")):
            view = self.view()
        self.assertEqual(view["uncertain"], [])
        self.assertEqual(self.numbers(view, "missing"), [2, 3, 4, 5, 6])

    def test_only_lookup_is_used_and_nothing_touches_the_network(self):
        self.store(rr_entries())
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")), \
                mock.patch.object(catalog_index, "lookup", wraps=catalog_index.lookup) as spy:
            self.view()
        self.assertTrue(spy.called)
        allowed = {"series", "position", "asin", "limit"}
        self.assertTrue(all(set(c.kwargs) <= allowed for c in spy.call_args_list))

    def test_answers_are_remembered_between_page_views(self):
        self.store(rr_entries())
        self.view()
        with mock.patch.object(catalog_index, "lookup", side_effect=AssertionError("asked again")):
            self.assertEqual(self.numbers(self.view(), "uncertain"), [6])


class TestIndexOff(IndexSlotCase):
    def test_off_means_no_lookup_and_the_slot_is_missing_as_before(self):
        self.off()
        self.store(rr_entries())
        with mock.patch.object(catalog_index, "lookup", side_effect=AssertionError("must not be asked")):
            view = self.view()
        self.assertEqual((view["uncertain"], view["confirmed"]), ([], []))
        self.assertEqual(self.numbers(view, "missing"), [2, 3, 4, 5, 6])
        self.assertNotIn("check which edition", web._series_card(view))


class TestIndexOffGolden(IndexMixin, StateCase):
    def test_off_without_defects_renders_byte_identically_to_the_base_release(self):
        """GOLDEN_JACK was captured from 0.26.8-dev1 (1cf8eac) for this very fixture. Two passes changed
        exactly two things: AB-SERIES-TILE-LINK made the three owned tiles (card and hook)
        <a class="ab-series-tile" href="/?book=j%2FN"> instead of <div>, and AB-EDITION-SELECT adds the
        single edition control before the count line. Inner tile markup is unchanged. series-covers then
        added the placeholder class and the list row's cover container (see the two replaces below)."""
        self.off()
        for n in (1, 2, 3):
            self.hold(f"j/{n}", f"Book {n}", f"B0000000J{n}", str(n), name="Jack Reacher", author="Lee Child")
        entries = [{"asin": f"B0000000J{n}", "title": f"Book {n}", "sequence": str(n), "hours": 10.0,
                    "image": f"https://m.media-amazon.com/images/I/B0000000J{n}.jpg"} for n in range(1, 6)]
        key = series.group_key("Jack Reacher", "Lee Child")
        payload = {"series_asin": SERIES_ASIN, "title": "Jack Reacher", "entries": entries,
                   "fetched_at": 1_700_000_000.0}
        self.state.series_cache_put(key, True, payload, [(e["asin"], e["image"]) for e in entries])
        with mock.patch.object(web, "rel_age", return_value="3h ago"):
            view = self.view("Jack Reacher")
            html = web._series_card(view) + web._series_panel(view) + web.series_hook_html(view)
        control = (
            '<label class="ab-series-preference">Edition '
            '<select data-saved="unabridged" data-on-change="abSeriesPrefer(this)">'
            '<option value="unabridged" selected>Unabridged</option>'
            '<option value="abridged">Abridged</option><option value="any">Any</option></select></label>'
        )
        old_count = '<div class="ab-series-count">'
        expected = GOLDEN_JACK.replace(old_count, control + old_count, 1)
        # series-covers: the placeholder class on the owned tiles, and the list row's image in its container
        expected = expected.replace('<a class="ab-series-tile" href=',
                                    '<a class="ab-series-tile ab-cover-ph" href=')
        expected = re.sub(r'(<span class="ab-series-seq">\d</span>)(<img [^>]*>)',
                          r'\1<span class="ab-cover-ph ab-series-cov">\2</span>', expected)
        # AB-COVER-THUMBS: every series cover URL asks for the 96 px thumbnail
        self.assertIn("/cover?", expected)
        expected = re.sub(r'(/cover\?(?:asin|path)=[^"&]*)"', r'\1&amp;w=96"', expected)
        self.assertEqual(html, expected)


# card + panel + detail hook for the fixture above, rendered by 0.26.8-dev1 (1cf8eac), JSON-encoded
GOLDEN_JACK = json.loads(r"""
"<article class=\"ab-series-card\" id=\"ab-series-jack-reacher\" data-slug=\"jack-reacher\"><a class=\"ab-series-name\" href=\"#ab-series-missing-jack-reacher\" title=\"Show the 2 missing\">Jack Reacher</a><div class=\"ab-series-sub\">Lee Child</div><div class=\"ab-series-count\"><b>3</b><span class=\"ab-series-of\">of 5 owned</span><span class=\"ab-series-missing\">2 MISSING</span></div><div class=\"ab-series-src\">total from the Audible catalog &#183; checked 3h ago</div><div class=\"ab-series-strip\"><a class=\"ab-series-tile\" href=\"/?book=j%2F1\" title=\"#1 Book 1\"><img src=\"/cover?asin=B0000000J1\" alt=\"\" loading=\"lazy\" data-on-error=\"abCoverFail(this)\"><span class=\"ab-series-n\">01</span></a><a class=\"ab-series-tile\" href=\"/?book=j%2F2\" title=\"#2 Book 2\"><img src=\"/cover?asin=B0000000J2\" alt=\"\" loading=\"lazy\" data-on-error=\"abCoverFail(this)\"><span class=\"ab-series-n\">02</span></a><a class=\"ab-series-tile\" href=\"/?book=j%2F3\" title=\"#3 Book 3\"><img src=\"/cover?asin=B0000000J3\" alt=\"\" loading=\"lazy\" data-on-error=\"abCoverFail(this)\"><span class=\"ab-series-n\">03</span></a><div class=\"ab-series-tile ab-series-gap\" title=\"Missing #4 Book 4\"><span class=\"ab-series-qn\">04</span></div><div class=\"ab-series-tile ab-series-gap\" title=\"Missing #5 Book 5\"><span class=\"ab-series-qn\">05</span></div></div><div class=\"ab-series-foot\"><a class=\"ab-series-link\" href=\"#ab-series-missing-jack-reacher\">Show the 2 missing &darr;</a><span class=\"ab-series-dim\">next gap: #4 Book 4</span></div></article><section class=\"ab-series-panel\" id=\"ab-series-missing-jack-reacher\" aria-label=\"Missing from Jack Reacher\"><h3>Missing from Jack Reacher &mdash; 2 books</h3><div class=\"ab-series-bar\"><span>You own 3 of 5 &#183; total from the Audible catalog &#183; checked 3h ago</span><span class=\"ab-spacer\"></span></div><div class=\"ab-series-row\" data-asin=\"B0000000J4\" data-link=\"https://www.audible.com/pd/B0000000J4\"><span class=\"ab-series-seq\">4</span><img src=\"/cover?asin=B0000000J4\" alt=\"\" loading=\"lazy\" data-on-error=\"abCoverFail(this)\"><div class=\"ab-series-meta\"><div class=\"ab-series-t\">Book 4</div><div class=\"ab-series-m\">10.0 hrs &middot; ASIN B0000000J4 &middot; Audible.com</div></div><span class=\"ab-series-pill\">Not in your library</span><button title=\"You own this book without a rip - stop counting it as missing.\" data-on-click=\"abSeriesMark(this,true)\">I have this</button><button title=\"Copy this book's Audible page address.\" data-on-click=\"abSeriesCopy(this)\">Copy Audible link</button></div><div class=\"ab-series-row\" data-asin=\"B0000000J5\" data-link=\"https://www.audible.com/pd/B0000000J5\"><span class=\"ab-series-seq\">5</span><img src=\"/cover?asin=B0000000J5\" alt=\"\" loading=\"lazy\" data-on-error=\"abCoverFail(this)\"><div class=\"ab-series-meta\"><div class=\"ab-series-t\">Book 5</div><div class=\"ab-series-m\">10.0 hrs &middot; ASIN B0000000J5 &middot; Audible.com</div></div><span class=\"ab-series-pill\">Not in your library</span><button title=\"You own this book without a rip - stop counting it as missing.\" data-on-click=\"abSeriesMark(this,true)\">I have this</button><button title=\"Copy this book's Audible page address.\" data-on-click=\"abSeriesCopy(this)\">Copy Audible link</button></div><div class=\"ab-series-kpi\"><div><b>2</b><span>missing &middot; 10.0 hrs avg</span></div></div></section><div class=\"ab-series-hook\"><div class=\"ab-series-hooktxt\"><div class=\"ab-series-hookname\">Jack Reacher &mdash; you're 3 of 5</div><div class=\"ab-series-hooksub\">2 books missing from this series, starting with #4 Book 4</div></div><div class=\"ab-series-strip\"><a class=\"ab-series-tile\" href=\"/?book=j%2F1\" title=\"#1 Book 1\"><img src=\"/cover?asin=B0000000J1\" alt=\"\" loading=\"lazy\" data-on-error=\"abCoverFail(this)\"><span class=\"ab-series-n\">01</span></a><a class=\"ab-series-tile\" href=\"/?book=j%2F2\" title=\"#2 Book 2\"><img src=\"/cover?asin=B0000000J2\" alt=\"\" loading=\"lazy\" data-on-error=\"abCoverFail(this)\"><span class=\"ab-series-n\">02</span></a><a class=\"ab-series-tile\" href=\"/?book=j%2F3\" title=\"#3 Book 3\"><img src=\"/cover?asin=B0000000J3\" alt=\"\" loading=\"lazy\" data-on-error=\"abCoverFail(this)\"><span class=\"ab-series-n\">03</span></a><div class=\"ab-series-tile ab-series-gap\" title=\"Missing #4 Book 4\"><span class=\"ab-series-qn\">04</span></div><div class=\"ab-series-tile ab-series-gap\" title=\"Missing #5 Book 5\"><span class=\"ab-series-qn\">05</span></div></div><a class=\"btn primary\" href=\"/series#jack-reacher\">See what you're missing</a></div>"
""")
