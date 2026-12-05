"""AB-SERIES-SLOT: which entry a series number names, and honest owned counts.

Fixtures only: no network, and never the real recording index (a tiny one is built in a temp dir).
"""

import json
import pathlib
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from audiobind import catalog_index, series, web
from audiobind import config as config_mod
from audiobind.config import CONFIG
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
        self.assertEqual(slot(pick([product("B0SHORT0001", "Light Bringer", 6, 603), WHOLE]), 6)["asin"],
                         "B0C28WLQP1")

    def test_longer_wins_whole_first(self):
        self.assertEqual(slot(pick([WHOLE, product("B0SHORT0001", "Light Bringer", 6, 603)]), 6)["asin"],
                         "B0C28WLQP1")

    def test_owned_short_edition_beats_longer_unowned(self):
        short = product("B0SHORT0001", "Light Bringer", 6, 603)
        for order in ([short, WHOLE], [WHOLE, short]):
            self.assertEqual(slot(pick(order, owned={"B0SHORT0001"}), 6)["asin"], "B0SHORT0001")

    def test_equal_runtime_falls_to_unabridged_in_both_orders(self):
        abr = product("B0ABRIDGED1", "Light Bringer", 6, 900, fmt="abridged")
        full = product("B0UNABRIDG1", "Light Bringer", 6, 900, fmt="unabridged")
        for order in ([abr, full], [full, abr]):
            self.assertEqual(slot(pick(order), 6)["asin"], "B0UNABRIDG1")

    def test_equal_runtime_and_format_keeps_earlier_arrival(self):
        a = product("B0FIRST0001", "Light Bringer", 6, 900)
        b = product("B0SECOND001", "Light Bringer", 6, 900)
        self.assertEqual(slot(pick([a, b]), 6)["asin"], "B0FIRST0001")
        self.assertEqual(slot(pick([b, a]), 6)["asin"], "B0SECOND001")

    def test_runtime_beats_format_type(self):
        """format_type is a tie-break only: a longer abridged-labelled edition still wins."""
        long_abr = product("B0LONGABR01", "World War Z: The Complete Edition", 1, 729, fmt="abridged")
        short_full = product("B0SHORTFUL1", "World War Z", 1, 400, fmt="unabridged")
        for order in ([long_abr, short_full], [short_full, long_abr]):
            self.assertEqual(slot(pick(order, name="Red Rising Saga"), 1)["asin"], "B0LONGABR01")

    def test_missing_runtime_loses_to_any_runtime(self):
        none = product("B0NORUNTIM1", "Light Bringer", 6, 0)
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
                for products in ([product("B0PARTPART1", title, 6, 603)],
                                 [product("B0PARTPART1", title, 6, 603), WHOLE]):
                    result = pick(products)
                    self.assertEqual(
                        [e["asin"] for e in result["entries"] if e.get("part")], ["B0PARTPART1"])
                    self.assertNotEqual((slot(result, 6) or {}).get("asin"), "B0PARTPART1")

    def test_whole_book_keeps_the_slot_when_the_part_arrives_first(self):
        result = pick([PART, WHOLE])
        self.assertEqual(slot(result, 6)["asin"], "B0C28WLQP1")
        self.assertIn("B0HGNJYKW9", [e["asin"] for e in result["entries"] if e.get("part")])

    def test_dark_age_whole_over_its_part(self):
        whole = product("B0DARKAGE01", "Dark Age", 5, 2038)
        part = product("B0DARKAGE02", "Dark Age (1 of 3) [Dramatized Adaptation]", 5, 684)
        for order in ([part, whole], [whole, part]):
            self.assertEqual(slot(pick(order), 5)["asin"], "B0DARKAGE01")

    def test_a_title_with_abridged_is_not_demoted(self):
        edition = product("B00BIKAVHS", "World War Z: The Complete Edition (Abridged)", 1, 729, fmt="abridged")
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
        detail = {"match": {"asin": asin, "title": title, "authors": [author], "series": name, "sequence": seq}}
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
    return [product("B0RR0000001", "Red Rising", 1, 960), product("B0RR0000002", "Golden Son", 2, 1200),
            product("B0RR0000003", "Morning Star", 3, 1100), *extra]


class TestPartsOnTheShelf(StateCase):
    def test_part_is_an_extra_and_never_a_missing_slot(self):
        self.hold("a/1", "Red Rising", "B0RR0000001", "1")
        self.hold("a/2", "Golden Son", "B0RR0000002", "2")
        self.hold("a/3", "Morning Star", "B0RR0000003", "3")
        self.listing(three([PART]))
        view = self.view()
        self.assertEqual((view["total"], view["have"], view["missing"]), (3, 3, []))
        kinds = {e["asin"]: e["kind"] for e in view["extras"]}
        self.assertEqual(kinds, {"B0HGNJYKW9": "part"})
        self.assertEqual([t["n"] for t in view["tiles"]], [1, 2, 3])

    def test_whole_book_is_the_missing_slot_not_the_part(self):
        self.hold("a/1", "Red Rising", "B0RR0000001", "1")
        self.hold("a/2", "Golden Son", "B0RR0000002", "2")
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
        self.hold_kondo("lib/b", asin="B0OTHEREDN1", seq="1")  # another edition, same number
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
        self.hold("a/1", "Red Rising", "B0RR0000001", "1")
        self.hold("a/1b", "Red Rising", "B0RR0000001", "1", status="review")  # a duplicate row
        self.hold("a/2", "Golden Son", "B0RR0000002", "2")
        self.hold("a/3", "Morning Star", "B0RR0000003", "3")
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
        listing = [kondo()[0], product("B0KONDOEXT1", "A Novella", "", 100, series_name=KONDO)]
        self.kondo_listing(listing)
        self.assertEqual(self.view(KONDO)["owned"], 1)

    def test_an_unknown_total_still_counts_books(self):
        self.hold_kondo("lib/a")
        self.hold_kondo("lib/b")
        view = self.view(KONDO)
        self.assertFalse(view["known"])
        self.assertEqual(view["owned"], 2)
