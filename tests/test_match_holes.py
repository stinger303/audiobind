"""MATCH-HOLES: three correctness holes the live benchmark measured.

1. a catalogue product that fails validation is dropped from the search, never fatal to it;
2. runtime gates the grade: a known gap outside max_runtime_delta, or an unknown runtime, is LOW;
3. a title-only match with conflicting evidence, or an author inferred from the series, is LOW.
"""

import io
import json
import unittest
from unittest import mock

from audiobind import catalog, matching
from audiobind.catalog import Product
from tests.test_match_fixtures import library_unit
from tests.test_match_gates import AUTHOR, pipeline_run, product

TITLE = "Chronicles of the Northern Kingdom"
FOLDER = f"{AUTHOR}/{AUTHOR} - {TITLE}"


def run(folder, products, local_hours=10.0, unit_hook=None):
    unit = library_unit(folder)
    if unit_hook:
        unit_hook(unit)
    with mock.patch.object(catalog, "search", lambda *a, **k: list(products)), \
            mock.patch.object(catalog, "book", lambda asin: {}):
        return matching.match_unit(unit, local_hours=local_hours)


class TestDroppedCandidate(unittest.TestCase):
    """You Are a Badass & co: one product with an unusable runtime used to abort the whole search."""

    def setUp(self):
        catalog.cache_clear()
        self.addCleanup(catalog.cache_clear)

    def test_an_invalid_product_is_dropped_and_the_rest_are_scored(self):
        body = json.dumps({"products": [
            {"asin": "B0BADRT001", "title": TITLE, "runtime_length_min": "nan",
             "authors": [{"name": AUTHOR}], "language": "english"},
            {"asin": "B0GOODRT01", "title": TITLE, "runtime_length_min": 600,
             "authors": [{"name": AUTHOR}], "language": "english"},
        ]}).encode()
        unit = library_unit(f"{AUTHOR}/{AUTHOR} - {TITLE}")
        with mock.patch.object(catalog._json_opener, "open", side_effect=lambda *a, **k: io.BytesIO(body)), \
                mock.patch.object(catalog.time, "sleep"), \
                mock.patch.object(catalog, "book", lambda asin: {}), \
                self.assertLogs("audiobind", level="WARNING") as logs:
            match = matching.match_unit(unit, local_hours=10.0)
        self.assertEqual(match.asin, "B0GOODRT01")
        self.assertEqual(match.confidence, "HIGH", vars(match))
        # one line, naming the ASIN and the field, however many searches returned the same response
        dropped = [line for line in logs.output if "B0BADRT001" in line]
        self.assertEqual(len(dropped), 1, logs.output)
        self.assertIn("runtime_length_min", dropped[0])

    def test_search_never_raises_invalid_product(self):
        with mock.patch.object(catalog, "_get_json", side_effect=catalog.InvalidProduct("products")):
            self.assertEqual(catalog.search(title="Anything"), [])


class TestRuntimeCap(unittest.TestCase):
    """13 Hours graded HIGH at an 82% runtime gap; World War Z MEDIUM at 104%."""

    def test_a_runtime_outside_the_tolerance_is_low_with_both_figures(self):
        match = run(FOLDER, [product("B0RTCAP001", TITLE, hours=10.0)], local_hours=18.2)
        self.assertEqual(match.confidence, "LOW", vars(match))
        self.assertIn("18.2h", match.runtime_note)
        self.assertIn("10.0h", match.runtime_note)
        self.assertIn("82%", match.runtime_note)

    def test_a_runtime_inside_the_tolerance_still_grades_high(self):
        match = run(FOLDER, [product("B0RTCAP001", TITLE, hours=10.0)], local_hours=10.5)
        self.assertEqual(match.confidence, "HIGH", vars(match))
        self.assertEqual(match.runtime_note, "")

    def test_an_unknown_runtime_is_low_and_says_it_could_not_compare(self):
        for local, catalog_hours in ((0.0, 10.0), (10.0, 0.0)):
            with self.subTest(local=local, catalog=catalog_hours):
                match = run(f"{AUTHOR}/{AUTHOR} - {TITLE}",
                            [product("B0RTCAP001", TITLE, hours=catalog_hours)], local_hours=local)
                self.assertEqual(match.confidence, "LOW", vars(match))
                self.assertIn("could not be compared", match.runtime_note)

    def test_the_pipeline_carries_one_runtime_note_and_never_converts(self):
        # the files probe at 10.0 h; the catalogue says 5.5 h (+82%)
        note, detail, status, converted = pipeline_run(
            FOLDER, [product("B0RTCAP001", TITLE, hours=5.5)], auto=("HIGH", "MEDIUM"))
        self.assertEqual(detail["match"]["confidence"], "LOW")
        self.assertEqual(converted, [])
        self.assertEqual(note.count("vs catalog"), 1, note)
        self.assertIn("82%", note)


class TestNoAuthorEvidence(unittest.TestCase):
    """12 of 21 live matches had no author evidence, 10 of them graded MEDIUM."""

    def test_a_title_only_match_without_runtime_agreement_is_low_with_a_note(self):
        match = run(TITLE, [product("B0TITLE001", TITLE, hours=7)])
        self.assertFalse(match.author_known)
        self.assertEqual(match.confidence, "LOW", vars(match))
        self.assertIn("folder named no author", match.author_note)

    def test_an_author_inferred_from_the_series_is_not_evidence(self):
        def hook(unit):
            unit.author_guess = ""
            unit.series_guess = "Northern Kingdom Series"

        match = run(TITLE, [product("B0TITLE001", TITLE)], unit_hook=hook)
        self.assertTrue(match.author_from_series)
        self.assertEqual(match.confidence, "LOW", vars(match))
        self.assertIn("folder named no author", match.author_note)

    def test_the_pipeline_carries_one_author_note(self):
        note, detail, _status, converted = pipeline_run(TITLE, [product("B0TITLE001", TITLE, hours=7)],
                                                        auto=("HIGH", "MEDIUM"))
        self.assertEqual(detail["match"]["confidence"], "LOW")
        self.assertEqual(converted, [])
        self.assertEqual(note.count("folder named no author"), 1, note)
        self.assertLessEqual(note.count("author taken from catalog"), 1, note)
        self.assertIn("folder named no author", note)

    def test_the_panel_never_shows_a_series_inferred_author_as_agreement(self):
        from audiobind import web
        detail = {"source": {"hours": 10.0}, "match": {
            "asin": "B0TITLE001", "title": TITLE, "authors": [AUTHOR], "hours": 10.0,
            "confidence": "LOW", "score": 1.0, "title_sim": 1.0, "author_sim": 1.0, "author_known": True,
            "author_from_series": True, "query_author": AUTHOR, "language": "english",
            "language_penalized": False, "runtime_delta_pct": 0}}
        row = mock.Mock(asin="B0TITLE001", path=f"/library/{TITLE}", output="", title=TITLE)
        html = web.evidence_html(row, detail, [])
        self.assertIn("inferred from the series name", html)
        self.assertNotIn("listed as the author", html)


if __name__ == "__main__":
    unittest.main()
