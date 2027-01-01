"""2027-01-01-matching-1: another volume of the pick's own series never eats the margin.

Live case: "Mage Tank 2: A LitRPG Adventure" scored 1.00 against a perfect pick, but its series
siblings (Mage Tank 1, 3, 4, 5) scored 0.98 each - title similarity ignores the book number - so
the margin was 0.02 and every clean in-series match parked at MEDIUM for review.
"""

import unittest
from unittest.mock import patch

from audiobind.catalog import Product
from audiobind.matching import _pick_and_margin, grade, match_unit
from audiobind.units import BookUnit, Part
from audiobind import pipeline


def product(asin, title, sequence="", series="Mage Tank", subtitle="A LitRPG Adventure",
            author="Cornman", hours=19.4, series_names=None):
    return Product(
        asin=asin, title=title, subtitle=subtitle, authors=[author], hours=hours,
        language="english", series=series, sequence=sequence,
        series_names=list(series_names) if series_names is not None else ([series] if series else []),
    )


def entry(prod, title_sim, author_sim=1.0, score=None):
    return {
        "product": prod,
        "score": round(0.6 * title_sim + 0.4 * author_sim if score is None else score, 3),
        "title_sim": title_sim,
        "author_sim": author_sim,
        "knockoff": False,
        "corroborated": None,
    }


def unit(title, author):
    return BookUnit(
        path="A/B",
        name="B",
        parent="A",
        parts=[Part(name="B", files=["/src/a.m4b"])],
        author_guess=author,
        title_guess=title,
    )


class TestSeriesSiblingMargin(unittest.TestCase):
    def test_a_sibling_volume_does_not_eat_the_margin(self):
        pick = entry(product("B0FB4BPCML", "Mage Tank 2", "2"), 1.0)
        siblings = [
            entry(product("B0DVTP6FL7", "Mage Tank", "1"), 0.966),
            entry(product("B0FNNBMZCX", "Mage Tank 3", "3"), 0.967),
            entry(product("B0GWFFD67Z", "Mage Tank 4", "4"), 0.967),
            entry(product("B0H9M6MSJ1", "Mage Tank 5", "5"), 0.967),
        ]
        with patch("audiobind.matching.catalog") as cat:
            cat.book.return_value = {}
            best, margin = _pick_and_margin([pick, *siblings])
        self.assertIs(best, pick)
        self.assertEqual(margin, 1.0)  # before: 1.00 - 0.98 = 0.02

    def test_a_sibling_with_the_same_title_reading_still_counts(self):
        # the folder named no volume: the title evidence cannot tell the two volumes apart, so
        # neither is dropped and the margin stays 0
        pick = entry(product("B0FB4BPCML", "Mage Tank 2", "2"), 0.9)
        rival = entry(product("B0GWFFD67Z", "Mage Tank 4", "4"), 0.9)
        with patch("audiobind.matching.catalog") as cat:
            cat.book.return_value = {}
            _best, margin = _pick_and_margin([pick, rival])
        self.assertEqual(margin, 0.0)

    def test_a_rival_outside_the_series_still_counts(self):
        pick = entry(product("B0FB4BPCML", "Mage Tank 2", "2"), 1.0)
        rival = entry(product("B0OTHER", "Mage Tanker", "1", series="Other Saga", series_names=["Other Saga"]), 0.967)
        with patch("audiobind.matching.catalog") as cat:
            cat.book.return_value = {}
            _best, margin = _pick_and_margin([pick, rival])
        self.assertEqual(margin, round(1.0 - rival["score"], 3))

    def test_another_edition_of_the_pick_volume_is_not_a_sibling(self):
        # same series and same volume number: an edition of the pick, excluded as the same work only
        # when the titles agree; a different title at the same number is ordinary ambiguity
        pick = entry(product("B0FB4BPCML", "Mage Tank 2", "2"), 1.0)
        other = entry(product("B0SAME2", "Mage Tank 2: Special Cut", "2", author="Cornman"), 0.95)
        self.assertFalse(
            __import__("audiobind.matching", fromlist=["_series_sibling"])._series_sibling(
                other["product"], pick["product"]
            )
        )

    def test_the_folder_without_a_volume_number_is_never_made_confident(self):
        # title_sim identical for both volumes: margin 0, so no HIGH and no auto-convert
        pick = entry(product("B0FB4BPCML", "Mage Tank 2", "2"), 0.97)
        rival = entry(product("B0GWFFD67Z", "Mage Tank 4", "4"), 0.97)
        with patch("audiobind.matching.catalog") as cat:
            cat.book.return_value = {}
            best, margin = _pick_and_margin([pick, rival])
        self.assertIs(best, pick)
        self.assertEqual(margin, 0.0)

    def test_series_sibling_needs_known_and_different_volumes(self):
        from audiobind.matching import _series_sibling

        two = product("B0TWO", "Mage Tank 2", "2")
        four = product("B0FOUR", "Mage Tank 4", "4")
        no_seq = product("B0NOSEQ", "Mage Tank", "")
        title_pos = product("B0TITLE", "Mage Tank, Book 4", "")
        other_series = product("B0OTHER", "Mage Tank 4", "4", series="Other Saga", series_names=["Other Saga"])
        self.assertTrue(_series_sibling(two, four))
        self.assertTrue(_series_sibling(two, title_pos))  # explicit "Book 4", no sequence
        self.assertFalse(_series_sibling(two, no_seq))  # volume unknown
        self.assertFalse(_series_sibling(two, other_series))  # different series
        self.assertFalse(_series_sibling(two, product("B0SAME", "Mage Tank 2", "2")))  # same volume


class TestLiveMageTankCase(unittest.TestCase):
    """The live row that showed margin 0.02 / MEDIUM with every evidence bar at 100%."""

    def run_match(self):
        books = [
            product("B0DVTP6FL7", "Mage Tank", "1", hours=18.2),
            product("B0FB4BPCML", "Mage Tank 2", "2", hours=19.4),
            product("B0FNNBMZCX", "Mage Tank 3", "3", hours=23.1),
            product("B0GWFFD67Z", "Mage Tank 4", "4", hours=24.0),
            product("B0H9M6MSJ1", "Mage Tank 5", "5", hours=25.0),
        ]
        u = unit("Mage Tank 2 A LitRPG Adventure", "Cornman")
        record = {"asin": "B0FB4BPCML", "title": "Mage Tank 2", "authors": [{"name": "Cornman"}],
                  "runtimeLengthMin": 1164}
        with patch("audiobind.matching.catalog") as cat:
            cat.search.return_value = books
            cat.book.side_effect = lambda asin: record if asin == "B0FB4BPCML" else {}
            return match_unit(u, local_hours=19.5), u

    def test_grades_high_and_converts_at_the_high_tier(self):
        match, u = self.run_match()
        self.assertEqual(match.asin, "B0FB4BPCML")
        self.assertEqual(match.score, 1.0)
        self.assertEqual(match.margin, 1.0)
        self.assertEqual(match.confidence, "HIGH")
        self.assertEqual(pipeline.choose_action(u, match.confidence, True, {"m4b"}), "convert")

    def test_the_siblings_are_still_listed_as_alternates(self):
        match, _u = self.run_match()
        asins = {a["asin"] for a in match.alternates}
        self.assertIn("B0GWFFD67Z", asins)
        self.assertIn("B0FNNBMZCX", asins)
        self.assertGreater(match.alternates[0]["score"], 0.95)


if __name__ == "__main__":
    unittest.main()
