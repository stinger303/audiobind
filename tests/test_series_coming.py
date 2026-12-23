from datetime import date, timedelta
from unittest.mock import patch

from audiobind import catalog, discover, series, web
from tests.test_series import StateCase, entry, store


class ComingSoon(StateCase):
    def setUp(self):
        super().setUp()
        self.owned(1)
        self.today = date.today()
        self.future = (self.today + timedelta(days=1)).isoformat()

    def shelf(self, *dates):
        entries = []
        for n, value in enumerate((None, *dates), 1):
            item = entry(str(n), f"B0000000J{n}", f"Book {n}")
            if value is not None:
                item["release_date"] = value
            entries.append(item)
        store(self.state, "Jack Reacher", "Lee Child", entries)
        return series.aggregate(self.state, refresh=False)["series"][0]

    def test_future_is_coming_not_missing(self):
        view = self.shelf(self.future, self.today.isoformat())
        self.assertEqual([m["n"] for m in view["missing"]], [3])
        self.assertEqual([m["n"] for m in series.public(view)["coming"]], [2])
        self.assertEqual(view["next_gap"]["n"], 3)
        self.assertIn("1 coming", web._series_card(view))
        with patch.object(web.watcher_mod, "configured", return_value=True):
            panel = web._series_panel(view)
        self.assertIn("Want all 1 missing", panel)
        self.assertEqual(panel.count("Add to wishlist"), 1)
        self.assertIn("Coming soon", panel)

    def test_past_date_is_missing(self):
        view = self.shelf((self.today - timedelta(days=1)).isoformat())
        self.assertEqual([m["n"] for m in view["missing"]], [2])

    def test_missing_date_is_released(self):
        view = self.shelf(None, "2027", "9999-02-30", "9999-1-1")
        self.assertEqual([m["n"] for m in view["missing"]], [2, 3, 4, 5])

    def test_mark_beats_coming(self):
        item = dict(entry("2", "B0000000J2", "Book 2"), release_date=self.future)
        group = dict(name="Test", key="test", author="", books=[])
        view = series.compute(group, {"ok": True, "payload": {"entries": [item]}}, {item["asin"]})
        self.assertEqual([m["n"] for m in view["marked"]], [2])
        self.assertEqual(view["coming"], [])

    def test_counts_partition_total(self):
        veto = {"verdict": series.VERDICT_UNCERTAIN, "index_min": 120}

        def verdict(name, n, item):
            return veto if n == 4 else None

        with patch.object(series, "index_verdict", side_effect=verdict) as check:
            view = self.shelf(None, self.future, None)
        counts = [view["have"], *(len(view[k]) for k in ("missing", "coming", "uncertain"))]
        self.assertEqual(counts, [1, 1, 1, 1])
        self.assertEqual(sum(counts), view["total"])
        self.assertEqual([call.args[1] for call in check.call_args_list], [2, 4])

    def test_old_cache_without_date_unchanged(self):
        view = self.shelf(None, None)
        self.assertEqual(view["have"], 1)
        self.assertEqual([m["n"] for m in view["missing"]], [2, 3])

    def test_want_missing_skips_coming(self):
        view = self.shelf(self.future)
        result, status, _ = discover.want_missing(self.state, view["slug"])
        self.assertEqual(status, 200)
        self.assertEqual(result["added"], [])
        self.assertFalse(self.state.wishlist_asins())
        self.assertNotIn("COMPLETE", web._series_card(view))
        self.assertIn("Coming soon", web._series_panel(view))
        self.assertIsNone(view["next_gap"])

    def test_add_series_skips_coming(self):
        item = dict(asin="B0000000J2", title="Book 2", authors=["Lee Child"], release_date=self.future)
        self.state.catalog_seen_put([item])
        result, status, _ = discover.add_series(self.state, [item["asin"]])
        self.assertEqual(status, 200)
        self.assertEqual(result["added"], [])
        self.assertEqual(result["upcoming"], [item["asin"]])
        self.assertEqual(discover.series_missing([item]), [])
        self.assertFalse(self.state.wishlist_asins())

    def test_product_release_date_carried(self):
        raw = dict(asin="B0000000J2", title="Book 2", release_date=self.future,
                   series=[dict(title="Test", sequence="2", asin="B0SERIES01")])
        product = catalog.Product.from_audible(raw)
        listing = series.pick_series([raw], "Test", set())
        self.assertEqual(listing["entries"][0]["release_date"], self.future)
        self.assertEqual(product.release_date, self.future)
        item = discover.product_dict(product)
        self.assertEqual(item["release_date"], self.future)
        with patch.object(web.watcher_mod, "configured", return_value=True):
            for html in (web._disc_book_panel(item), web._disc_row(item, "search")):
                self.assertIn("Releases", html)
                self.assertIn("Not on sale until", html)
                self.assertIn("disabled", html)
                self.assertNotIn("Add to wishlist", html)
