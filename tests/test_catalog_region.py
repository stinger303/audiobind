"""2026-12-23-matching-8: every Audible catalogue request goes to the effective region's store.

Matching (catalog.search), Discover (catalog.query), series shelves (catalog.series_products) and
cover lookups (catalog.product_images) used to hit api.audible.com whatever the region, while Audnex
was asked about the configured region. Nothing here touches the network.
"""

import unittest
from unittest import mock

from audiobind import catalog, config
from audiobind.config import CONFIG

PRODUCT = {"asin": "B0HWY59FX3", "title": "Dune", "authors": [{"name": "Frank Herbert"}],
           "runtime_length_min": 600, "product_images": {"500": "https://m.media-amazon.com/x.jpg"}}


def urls_for(call):
    with mock.patch.object(catalog, "_get_json", return_value={"products": []}) as get:
        call()
    return [c.args[0] for c in get.call_args_list]


CALLS = {
    "search": lambda: catalog.search(title="Dune", author="Frank Herbert"),
    "query": lambda: catalog.query(title="Dune"),
    "series_products": lambda: catalog.series_products("dune"),
    "product_images": lambda: catalog.product_images("B0HWY59FX3"),
}


class TestSearchFollowsRegion(unittest.TestCase):
    def setUp(self):
        config._EFFECTIVE.clear()
        self.addCleanup(config._EFFECTIVE.clear)
        catalog.cache_clear()
        self.addCleanup(catalog.cache_clear)

    def test_us_default_is_unchanged(self):
        # the matchbench snapshots are keyed by these exact URLs
        with mock.patch.object(CONFIG, "region", "us"):
            for name, call in CALLS.items():
                with self.subTest(name):
                    urls = urls_for(call)
                    self.assertEqual(len(urls), 1)
                    self.assertTrue(urls[0].startswith("https://api.audible.com/1.0/catalog/products"), urls)

    def test_saved_region_picks_the_store_for_every_catalogue_call(self):
        for region, host in (("uk", "api.audible.co.uk"), ("de", "api.audible.de"),
                             ("au", "api.audible.com.au"), ("ca", "api.audible.ca")):
            with mock.patch.dict(config._EFFECTIVE, {"region": region}):
                for name, call in CALLS.items():
                    with self.subTest(region=region, call=name):
                        urls = urls_for(call)
                        self.assertEqual(len(urls), 1)
                        self.assertTrue(urls[0].startswith(f"https://{host}/1.0/catalog/products"), urls)

    def test_env_region_is_used_when_nothing_is_saved(self):
        with mock.patch.object(CONFIG, "region", "uk"):
            self.assertEqual(catalog.audible_base(), "https://api.audible.co.uk/1.0/catalog/products")

    def test_search_and_audnex_agree_on_the_store(self):
        with mock.patch.dict(config._EFFECTIVE, {"region": "de"}):
            with mock.patch.object(catalog, "_get_json", return_value={}) as get:
                catalog.search(title="Dune")
                catalog.book("B0HWY59FX3")
        search_url, book_url = (c.args[0] for c in get.call_args_list)
        self.assertTrue(search_url.startswith("https://api.audible.de/"))
        self.assertTrue(book_url.endswith("?region=de"))

    def test_an_unknown_region_keeps_the_us_store(self):
        with mock.patch.dict(config._EFFECTIVE, {"region": "zz"}):
            self.assertEqual(catalog.audible_base(), catalog.AUDIBLE)

    def test_regional_responses_are_validated_like_us_ones(self):
        # a malformed product from a non-US store is dropped, exactly like one from the US store
        bad = dict(PRODUCT, asin="not an asin!")
        for base in (catalog.AUDIBLE, catalog.AUDIBLE_STORES["uk"]):
            with self.subTest(base=base):
                payload = {"products": [dict(PRODUCT), dict(bad)]}
                catalog._validate_payload(base + "?title=Dune", payload)
                self.assertEqual([p["asin"] for p in payload["products"]], ["B0HWY59FX3"])
        for base in (catalog.AUDIBLE, catalog.AUDIBLE_STORES["uk"]):
            with self.subTest(images=base), self.assertRaises(catalog.InvalidProduct):
                catalog._validate_payload(base + "/B0HWY59FX3?response_groups=media",
                                          {"product": {"product_images": {"500": 7}}})


if __name__ == "__main__":
    unittest.main()
