"""RUNTIME-RANK: candidates are ranked on runtime agreement, not on title alone.

The catalogue search lists no runtime, so every candidate used to rank on its title only and the
bare-title abridged recording beat the full one. The matcher now reads the runtime of at most
RUNTIME_ENRICH_MAX candidates from the product detail (memoised), and a candidate whose runtime
conflicts with the files ranks below a title-matching candidate whose runtime does not.
"""

import unittest
from unittest import mock

from audiobind import catalog, matching
from audiobind.catalog import Product
from tests.test_match_fixtures import library_unit

AUTHOR = "Elena Varga"
TITLE = "Chronicles of the Northern Kingdom"


def product(asin, title=TITLE, subtitle="", authors=(AUTHOR,), hours=0.0, language="english"):
    return Product(asin=asin, title=title, subtitle=subtitle, authors=list(authors), hours=hours,
                   language=language)


class Detail:
    """Stands in for catalog.book: an Audnex-shaped record per ASIN, every call counted."""

    def __init__(self, minutes, products):
        self.minutes = dict(minutes)
        self.titles = {p.asin: p.title for p in products}
        self.authors = {p.asin: list(p.authors) for p in products}
        self.calls = []

    def __call__(self, asin):
        self.calls.append(asin)
        if asin not in self.minutes:
            return {}
        return {"asin": asin, "title": self.titles.get(asin, ""),
                "authors": [{"name": a} for a in self.authors.get(asin, [])],
                "runtimeLengthMin": self.minutes[asin]}


def run(folder, products, local_hours, detail):
    unit = library_unit(folder)
    with mock.patch.object(catalog, "search", lambda *a, **k: list(products)), \
            mock.patch.object(catalog, "book", detail):
        return matching.match_unit(unit, local_hours=local_hours)


class Base(unittest.TestCase):
    def setUp(self):
        catalog.cache_clear()
        self.addCleanup(catalog.cache_clear)


class TestEnrichment(Base):
    """Item 1: runtime from the product detail, bounded and cached."""

    def eight(self):
        # one work, eight listings: no rival of another work, so nothing else asks Audnex
        return [product(f"B0RTRANK{i:02d}") for i in range(8)]

    def test_at_most_the_budget_of_detail_fetches_when_eight_lack_runtime(self):
        products = self.eight()
        detail = Detail({p.asin: 600 for p in products}, products)
        run(f"{AUTHOR}/{AUTHOR} - {TITLE}", products, 10.0, detail)
        self.assertEqual(len(detail.calls), matching.RUNTIME_ENRICH_MAX)
        self.assertEqual(matching.RUNTIME_ENRICH_MAX, 5)
        # the best preliminary ranks are the ones looked up (equal scores keep the search order)
        self.assertEqual(sorted(detail.calls), [p.asin for p in products[:5]])

    def test_a_warm_cache_costs_no_request(self):
        products = self.eight()[:3]
        for p in products:
            catalog.cache_put(catalog._book_url(p.asin),
                              {"asin": p.asin, "title": p.title, "runtimeLengthMin": 600})
        detail = Detail({}, products)
        entries = [matching._score_product(p, TITLE, AUTHOR, 10.0) for p in products]
        with mock.patch.object(catalog, "book", detail), \
                mock.patch.object(catalog, "_get_json", side_effect=AssertionError("no request")):
            matching._rank_productions(entries)
            matching._enrich_runtime(entries)
        self.assertEqual(detail.calls, [])
        self.assertEqual([e["rank_hours"] for e in entries], [10.0, 10.0, 10.0])

    def test_a_failed_or_empty_lookup_leaves_the_runtime_unknown(self):
        products = self.eight()[:2]

        def broken(asin):
            raise OSError("catalogue down")

        entries = [matching._score_product(p, TITLE, AUTHOR, 10.0) for p in products]
        with mock.patch.object(catalog, "book", broken):
            matching._rank_productions(entries)
            matching._enrich_runtime(entries)
        self.assertEqual([e["rank_hours"] for e in entries], [0.0, 0.0])
        with mock.patch.object(catalog, "book", lambda asin: {}):
            matching._enrich_runtime(entries)
        self.assertEqual([e["rank_hours"] for e in entries], [0.0, 0.0])

    def test_the_product_and_the_score_are_never_rewritten(self):
        products = self.eight()[:2]
        detail = Detail({p.asin: 600 for p in products}, products)
        match = run(f"{AUTHOR}/{AUTHOR} - {TITLE}", products, 10.0, detail)
        self.assertEqual(match.product.hours, 0.0)
        self.assertIsNone(match.runtime_delta_pct)


class TestUnknownFilesCostNothing(Base):
    """Item 2: no runtime for the files, no detail lookups - and the order of today."""

    def test_local_hours_zero_makes_no_enrichment_request(self):
        products = [product(f"B0RTZERO{i:02d}") for i in range(4)]
        detail = Detail({p.asin: 600 for p in products}, products)
        unknown = run(f"{AUTHOR}/{AUTHOR} - {TITLE}", products, 0.0, detail)
        self.assertEqual(detail.calls, [])
        # the control: the same pool with known files does look the runtimes up
        catalog.cache_clear()
        run(f"{AUTHOR}/{AUTHOR} - {TITLE}", products, 10.0, detail)
        self.assertEqual(len(detail.calls), 4)
        self.assertEqual(unknown.product.asin, products[0].asin)


if __name__ == "__main__":
    unittest.main()
