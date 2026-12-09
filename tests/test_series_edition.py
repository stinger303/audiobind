"""Edition selection with offline Camel Club catalog fixtures."""

import time
import unittest
from unittest import mock

from audiobind import catalog, series, web
from tests.live import LiveServerCase
from tests.test_series import book

NAME = "The Camel Club"
AUTHOR = "David Baldacci"
KEY = series.group_key(NAME, AUTHOR)
FULL = "B002V8KKTK"
SHORT = "B002V0Q7SG"
FIRST = "B000CAMEL1"
SLUG = "camel-club"
PLAIN_LIST = {"asin": "B0PLAIN001", "title": NAME}
SHORT_LIST = {"asin": "B0SHORT001", "title": f"{NAME} (abridged)"}


def product(asin, minutes, number, *listings, title="Divine Justice", format_type=""):
    return {
        "asin": asin, "title": title, "runtime_length_min": minutes, "format_type": format_type,
        "series": [{**listing, "sequence": str(number)} for listing in listings],
    }


def listing(owned=()):
    return series.pick_series([
        product(FIRST, 700, 1, PLAIN_LIST, SHORT_LIST, title=NAME),
        product(FULL, 693, 4, PLAIN_LIST),
        product(SHORT, 358, 4, SHORT_LIST, PLAIN_LIST, format_type="abridged"),
    ], NAME, set(owned))


class TestEditionSlots(unittest.TestCase):
    def test_series_key_strips_only_trailing_edition_tags(self):
        for tag in ("(abridged)", "[unabridged]", "- Abridged", "(Unabridged)", "[ABRIDGED]", "- unabridged"):
            with self.subTest(tag=tag):
                self.assertEqual(series.series_key(f"{NAME} {tag}"), series.series_key(NAME))
                self.assertEqual(series.series_key(tag), "")
        self.assertEqual(
            series.series_key("Divine Justice (The Camel Club)"), "divine justice the camel club",
        )
        self.assertEqual(series.series_key("Abridged History"), "abridged history")
        self.assertEqual(series.series_key("Club (abridged) Stories"), "club abridged stories")
        self.assertNotEqual(series.series_key("Club Abridged"), series.series_key("Club"))

    def test_listing_merge_and_rank_deduplicate_products_in_both_series(self):
        picked = listing({SHORT})
        self.assertEqual(picked["series_asin"], PLAIN_LIST["asin"])
        self.assertEqual([e["asin"] for e in picked["entries"]], [FIRST, FULL])
        full, short = picked["alts"]["4"]
        self.assertEqual(picked["entries"][1], full)
        self.assertEqual((full["asin"], full["hours"], short["asin"], short["hours"]),
                         (FULL, 11.6, SHORT, 6.0))

    def test_abridged_only_listing_contributes_numbered_slots(self):
        picked = series.pick_series([
            product(FULL, 693, 4, PLAIN_LIST),
            product(SHORT, 358, 4, SHORT_LIST),
            product(FIRST, 700, 1, SHORT_LIST, title=NAME),
        ], NAME, {FULL})
        self.assertEqual(picked["series_asin"], PLAIN_LIST["asin"])
        self.assertEqual([e["asin"] for e in picked["entries"]], [FIRST, FULL])
        self.assertEqual([e["asin"] for e in picked["alts"]["4"]], [FULL, SHORT])

    def test_runtime_boundary_and_unknown_runtime(self):
        for minutes in (0, 540):
            with self.subTest(minutes=minutes):
                payload = series.pick_series([
                    product(FULL, 720, 4, PLAIN_LIST, format_type="abridged"),
                    product(SHORT, minutes, 4, SHORT_LIST, format_type="abridged"),
                ], NAME, set())
                group = {"key": KEY, "name": NAME, "author": AUTHOR, "books": []}
                view = series.compute(group, {"ok": True, "payload": payload}, set(), "abridged")
                self.assertEqual(view["missing"][0]["asin"], FULL)

    def test_owned_copy_warning_and_legacy_cache(self):
        for asin in (SHORT, FULL):
            with self.subTest(asin=asin):
                group = {"key": KEY, "name": NAME, "author": AUTHOR, "books": [
                    {"asin": asin, "asins": [asin], "path": "Divine Justice", "title": "Divine Justice",
                     "sequence": "", "has_output": False},
                ]}
                payload = listing({asin})
                record = {"ok": True, "payload": payload}
                view = series.compute(group, record, set())
                tile = series.public(view)["tiles"][-1]
                self.assertEqual(tile["kind"], "owned")
                if asin == SHORT:
                    self.assertIs(tile["short_copy"], True)
                    self.assertEqual((tile["copy_hours"], tile["full_hours"]), (6.0, 11.6))
                    html = web._series_tile(tile)
                    self.assertIn("abridged copy", html)
                    self.assertIn("Your copy is 6.0h; the full reading is 11.6h.", html)
                else:
                    self.assertNotIn("short_copy", tile)
                for preference in ("any", "abridged"):
                    view = series.compute(group, record, set(), preference)
                    self.assertNotIn("short_copy", view["tiles"][-1])
                del payload["alts"]
                legacy = series.compute(group, record, set())
                self.assertEqual(legacy["tiles"][-1]["kind"], "owned")
                self.assertNotIn("short_copy", legacy["tiles"][-1])


class TestEditionWeb(LiveServerCase):
    def setUp(self):
        super().setUp()
        self.state.save(book(f"{AUTHOR}/{NAME}/1", NAME, AUTHOR, f"{NAME} (abridged)", "1", FIRST))
        self.state.series_cache_put(KEY, True, {**listing(), "fetched_at": time.time()}, [])
        for name in ("search", "book", "series_products"):
            patch = mock.patch.object(catalog, name, side_effect=AssertionError(f"catalog.{name} called"))
            self.addCleanup(patch.stop)
            setattr(self, f"{name}_call", patch.start())
        patch = mock.patch.object(series, "index_verdict", return_value=None)
        self.addCleanup(patch.stop)
        patch.start()

    def tearDown(self):
        for name in ("search", "book", "series_products"):
            getattr(self, f"{name}_call").assert_not_called()
        super().tearDown()

    def test_series_preference_and_stored_card_selection(self):
        self.assertEqual(self.state.series_pref_get("unknown"), "unabridged")
        with self.assertRaises(ValueError):
            self.state.series_pref_set(KEY, "nonsense")
        before = self.state.series_cache_all()
        for preference, asin in (("abridged", SHORT), ("any", FULL), ("unabridged", FULL)):
            with self.subTest(preference=preference):
                self.state.series_pref_set(KEY, preference)
                shelf = series.aggregate(self.state, refresh=False)
                self.assertEqual(len(shelf["series"]), 1)
                view = shelf["series"][0]
                self.assertEqual(view["missing"][0]["asin"], asin)
                self.assertEqual(view["tiles"][-1]["asin"], asin)
                html = web.render_series(self.state)
                for option in ("unabridged", "abridged", "any"):
                    selected = " selected" if option == preference else ""
                    self.assertIn(f'<option value="{option}"{selected}>{option.title()}</option>', html)
        self.assertEqual(self.state.series_cache_all(), before)

    def test_preference_endpoint(self):
        path = "/api/series/prefer"
        self.assertEqual(self.request(path)[0], 405)
        self.assertEqual(self.post({"series": "unknown", "preference": "any"}, path)[0], 404)
        for value in ("nonsense", ["any"]):
            self.assertEqual(self.post({"series": SLUG, "preference": value}, path)[0], 400)
        self.assertEqual(self.post({"series": SLUG, "preference": "abridged"}, path)[0], 200)
        self.assertEqual(self.state.series_pref_get(KEY), "abridged")

    def test_wishlist_blocks_short_under_unabridged_and_accepts_under_any(self):
        status, response = self.post({"asin": SHORT.lower()}, "/api/wishlist")
        self.assertEqual(status, 409)
        self.assertTrue(response["error"].startswith("That is the abridged reading"))
        self.assertEqual((response["full_asin"], response["full_title"], response["full_hours"]),
                         (FULL, "Divine Justice", 11.6))
        self.assertEqual(self.state.wishlist_asins(), set())
        self.state.series_pref_set(KEY, "any")
        self.assertEqual(self.post({"asin": SHORT}, "/api/wishlist")[0], 200)
        self.assertEqual(self.state.wishlist_asins(), {SHORT})

    def test_unknown_asin_add_uses_supplied_metadata(self):
        request = {"asin": "B0UNKNOWN1", "title": "Another Book", "authors": [AUTHOR]}
        self.assertEqual(self.post(request, "/api/wishlist")[0], 200)
        self.assertEqual(self.state.wishlist_asins(), {request["asin"]})

    def test_want_all_uses_the_selected_edition(self):
        for preference, asin in (("unabridged", FULL), ("abridged", SHORT)):
            self.state.series_pref_set(KEY, preference)
            status, body = self.post({"series": SLUG, "missing": "all"}, "/api/wishlist")
            self.assertEqual((status, body["added"]), (200, [asin]))
        self.assertEqual(self.state.wishlist_asins(), {FULL, SHORT})
