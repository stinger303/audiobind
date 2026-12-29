"""AB-MATCH-TAGS: author and title evidence read off the audio files' own tags.

Defect 1: an author tag shaped "<Title> - <Author>" or a co-author list ("A, B") was scored as one
whole string against the catalogue's author. Defect 2: a title tag carrying a ": <Series>, Book N"
echo held a correct title under HIGH.
"""

import unittest
from unittest import mock

from audiobind import matching
from audiobind.catalog import Product
from audiobind.units import BookUnit, Part


def unit(author: str, title: str) -> BookUnit:
    path = "/ingest/" + title
    return BookUnit(path=path, name=title, parent="/ingest", parts=[Part(title, [path + "/a.m4b"])],
                    rel_path=title, author_guess=author, title_guess=title)


def run(author: str, title: str, products, hours: float = 10.0) -> matching.Match:
    with mock.patch.object(matching.catalog, "search", lambda *a, **k: list(products)), \
            mock.patch.object(matching.catalog, "book", lambda asin: {}), \
            mock.patch.object(matching, "_enrich_runtime", lambda entries: 0):
        return matching.match_unit(unit(author, title), local_hours=hours)


def book(title: str, author: str, asin: str = "B0TAGS0001", hours: float = 10.0, **kw) -> Product:
    return Product(asin=asin, title=title, authors=[author], hours=hours, language="english", **kw)


class TestTitleEchoInAuthorTag(unittest.TestCase):
    CASES = (
        ("Thrilling Tales of Modern Men - Danny McBride", "Thrilling Tales of Modern Men", "Danny McBride"),
        ("Dead to Rights - J.N. Chaney", "Dead to Rights", "J.N. Chaney"),
        ("Born Equal - Akhil Reed Amar", "Born Equal", "Akhil Reed Amar"),
        ("The Grand Strategy of Classical Sparta - Paul A. Rahe", "The Grand Strategy of Classical Sparta",
         "Paul A. Rahe"),
        ("The Gauntlet – J.N. Chaney", "The Gauntlet", "J.N. Chaney"),
        ("Rising Dawn: J.N. Chaney", "Rising Dawn", "J.N. Chaney"),
    )

    def test_echo_is_stripped_from_the_author_evidence(self):
        for tag, title, name in self.CASES:
            with self.subTest(tag=tag):
                self.assertEqual(matching.strip_title_echo(tag, title), name)

    def test_the_right_book_grades_high(self):
        for tag, title, name in self.CASES:
            with self.subTest(tag=tag):
                match = run(tag, title, [book(title, name)])
                self.assertEqual(match.author_sim, 1.0)
                self.assertEqual(match.query_author, name)
                self.assertEqual(match.confidence, "HIGH")

    def test_only_a_leading_title_echo_is_stripped(self):
        # a name that merely contains a dash, or a tag whose head is not the title, is left whole
        self.assertEqual(matching.strip_title_echo("Danny McBride", "Thrilling Tales"), "Danny McBride")
        self.assertEqual(matching.strip_title_echo("Jean-Luc Picard - Q", "Star Trek"), "Jean-Luc Picard - Q")
        self.assertEqual(matching.strip_title_echo("Dune - ", "Dune"), "Dune - ")
        self.assertEqual(matching.strip_title_echo("", "Dune"), "")
        self.assertEqual(matching.strip_title_echo("Frank Herbert", ""), "Frank Herbert")

    def test_a_wrong_book_still_grades_low(self):
        # stripping the echo makes the author agree; a different title by that author stays LOW
        match = run("Dead to Rights - J.N. Chaney", "Dead to Rights",
                    [book("The Last Hero", "J.N. Chaney")])
        self.assertNotIn(match.confidence, ("HIGH", "MEDIUM"))


class TestCoAuthorListInAuthorTag(unittest.TestCase):
    def test_each_listed_name_is_compared(self):
        for tag, catalog_author, title in (
            ("Sara Clancy, Scare Street", "Sara Clancy", "Dark Hearts"),
            ("Addison Aldrich, Aaron Abrams", "Addison Aldrich", "Quiet Water"),
            ("Ann Lee, Bo Ray, Cy Dunn, Di Moss, Ed Wall, Fay Hart, Gil Ash, Hal Roe, Ivy Kerr, Tao Wong",
             "Tao Wong", "Alien Days Anthology"),
        ):
            with self.subTest(tag=tag):
                match = run(tag, title, [book(title, catalog_author)])
                self.assertEqual(match.author_sim, 1.0)
                self.assertEqual(match.confidence, "HIGH")

    def test_a_listed_name_is_not_a_wrong_author(self):
        # the per-name reading never raises a stranger: none of the listed names is the catalog's
        match = run("Sara Clancy, Scare Street", "Dark Hearts", [book("Dark Hearts", "Lee Child")])
        self.assertLess(match.author_sim, 0.60)
        self.assertEqual(match.confidence, "LOW")

    def test_last_first_form_is_no_worse(self):
        whole = matching.sim("McBride, Danny", "Danny McBride")
        self.assertGreaterEqual(matching.author_sim("McBride, Danny", ["Danny McBride"]), whole)


class TestSeriesBookEchoInTitleTag(unittest.TestCase):
    TAG = "Legionary: The Blood Road: Legionary, Book 7"

    def test_colon_series_book_tail_is_a_reading(self):
        self.assertIn("Legionary: The Blood Road", matching.title_variants(self.TAG))
        # the parenthetical form was already a reading (strip_brackets)
        self.assertIn("Legionary: The Blood Road",
                      matching.title_variants("Legionary: The Blood Road (Legionary, Book 7)"))

    def test_the_right_book_grades_high(self):
        match = run("Gordon Doherty", self.TAG,
                    [book("Legionary: The Blood Road", "Gordon Doherty", sequence="7")])
        self.assertGreaterEqual(match.title_sim, 0.88)
        self.assertEqual(match.confidence, "HIGH")

    def test_another_volume_is_still_vetoed(self):
        # the tail names Book 7: Book 6 of the same series is another volume, not this one
        match = run("Gordon Doherty", "Legionary: Gods & Emperors: Legionary, Book 7",
                    [book("Legionary: Gods & Emperors", "Gordon Doherty", sequence="6")])
        self.assertEqual(match.confidence, "LOW")
        self.assertTrue(match.veto)

    def test_a_colon_subtitle_without_a_book_number_is_not_cut(self):
        self.assertNotIn("Legionary", matching.title_variants("Legionary: The Blood Road"))
        self.assertEqual(matching.title_variants("Harry Potter: Book 7"), ["Harry Potter: Book 7"])
        # a series the title does not echo is a title word, not an echo: never cut to "Star Wars"
        self.assertNotIn("Star Wars", matching.title_variants("Star Wars: Thrawn, Book 1"))


if __name__ == "__main__":
    unittest.main()
