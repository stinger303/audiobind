"""MATCH-COLLECTION: a collection folder must never become one member at HIGH.

1. a folder whose own name says it holds several books ("Collection", "Series", "Complete", "1-5")
   and a pick that is one book: LOW, with a note naming the book picked - never converted;
2. a catalogue product that is itself the collection may win and grade normally;
3. a collection folder with no candidate still refuses ("no catalog match"), never a LOW pick.
"""

import unittest
from unittest import mock

from audiobind import catalog, matching
from audiobind.util import collection_name
from tests.test_match_fixtures import library_unit
from tests.test_match_gates import pipeline_run, product

AUTHOR = "Michael Connelly"
LINCOLN = product("B0LL000001", "The Lincoln Lawyer", hours=10.0, authors=(AUTHOR,))
BRASS = product("B0LL000002", "The Brass Verdict", hours=11.9, authors=(AUTHOR,))
REVERSAL = product("B0LL000003", "The Reversal", hours=11.58, authors=(AUTHOR,))
MEMBERS = [LINCOLN, BRASS, REVERSAL]
COLLECTION_FOLDER = f"The Lincoln Lawyer Collection - {AUTHOR}"


def run(folder, products, local_hours=10.0):
    unit = library_unit(folder)
    with mock.patch.object(catalog, "search", lambda *a, **k: list(products)), \
            mock.patch.object(catalog, "book", lambda asin: {}):
        return matching.match_unit(unit, local_hours=local_hours)


class TestCollectionName(unittest.TestCase):
    """One vocabulary: the words the brief lists, and no single volume read as a set."""

    def test_names_that_hold_several_books(self):
        for name in ("The Lincoln Lawyer Collection - Michael Connelly", "The Maze Runner Series",
                     "Vince Flynn Novels 14 books Complete Collection", "Wheel of Time Box Set",
                     "Wheel of Time Boxset", "The Expanse Complete", "Discworld Omnibus",
                     "Jack Reacher Books 1-18", "Mistborn 1-3", "Vince Flynn 14 books"):
            with self.subTest(name=name):
                self.assertTrue(collection_name(name))

    def test_names_of_one_book(self):
        for name in ("The Brass Verdict", "Wheel of Time Series Book 1",
                     "Jack Reacher Series 01 Killing Floor", "The Lincoln Lawyer Series, Book 2",
                     "A Series of Unfortunate Events - The Bad Beginning",
                     "11-22-63", "Catch-22", "17 Private Beijing", "Complete and Unabridged", "Title 3-1"):
            with self.subTest(name=name):
                self.assertFalse(collection_name(name))


class TestCollectionFolderCap(unittest.TestCase):
    """The Lincoln Lawyer Collection graded HIGH on one of its books (live, after 0.26.4)."""

    def test_a_collection_folder_never_grades_one_member_high(self):
        match = run(COLLECTION_FOLDER, MEMBERS)
        self.assertEqual(match.confidence, "LOW", vars(match))
        self.assertIn("holds several books", match.collection_note)
        self.assertIn(f"'{match.product.title}'", match.collection_note)

    def test_every_collection_word_caps_a_single_member(self):
        for folder in (f"{AUTHOR}/Lincoln Lawyer Series", f"{AUTHOR} - The Lincoln Lawyer Complete",
                       f"{AUTHOR} - Lincoln Lawyer 1-5"):
            with self.subTest(folder=folder):
                match = run(folder, MEMBERS)
                self.assertEqual(match.confidence, "LOW", vars(match))
                self.assertTrue(match.collection_note, vars(match))

    def test_a_box_set_folder_keeps_its_one_existing_note(self):
        # the edition marker already holds it at LOW and says so; the cap adds no second note
        match = run(f"{AUTHOR} - The Lincoln Lawyer Box Set", MEMBERS)
        self.assertEqual(match.confidence, "LOW", vars(match))
        self.assertIn("box set", match.edition_conflict)
        self.assertEqual(match.collection_note, "")

    def test_a_single_book_folder_inside_a_collection_is_untouched(self):
        # the live library's real shape: one book per subfolder of the collection folder
        match = run(f"{COLLECTION_FOLDER}/02 Brass Verdict", MEMBERS, local_hours=11.9)
        self.assertEqual((match.asin, match.confidence, match.collection_note), (BRASS.asin, "HIGH", ""))

    def test_a_one_volume_series_folder_is_untouched(self):
        for folder in (f"{AUTHOR} - The Brass Verdict (Lincoln Lawyer Series, Book 2)",
                       f"{AUTHOR}/Lincoln Lawyer Series 02 - The Brass Verdict"):
            with self.subTest(folder=folder):
                match = run(folder, MEMBERS, local_hours=11.9)
                self.assertEqual((match.asin, match.confidence, match.collection_note),
                                 (BRASS.asin, "HIGH", ""))

    def test_the_pipeline_carries_the_note_and_never_converts(self):
        note, detail, status, converted = pipeline_run(
            COLLECTION_FOLDER, MEMBERS, auto=("HIGH", "MEDIUM", "LOW"))
        # the match is LOW; the pipeline's existing rule then shows a collection-named LOW as COLLECTION
        self.assertEqual(detail["match"]["confidence"], "COLLECTION")
        self.assertEqual((status, converted), ("review", []))
        self.assertEqual(note.count("holds several books"), 1, note)


class TestRealCollectionCandidate(unittest.TestCase):
    def test_a_product_that_is_the_collection_grades_normally(self):
        whole = product("B0LLSET001", "The Lincoln Lawyer Collection", hours=10.0, authors=(AUTHOR,))
        match = run(COLLECTION_FOLDER, [BRASS, REVERSAL, whole])
        self.assertEqual((match.asin, match.confidence, match.collection_note), (whole.asin, "HIGH", ""))

    def test_the_normal_margin_rule_still_applies_to_it(self):
        # "The Lincoln Lawyer" (book 1) is a close title rival of "The Lincoln Lawyer Collection":
        # the existing margin rule holds the collection at MEDIUM, as for adv:boxset_product_exists
        whole = product("B0LLSET001", "The Lincoln Lawyer Collection", hours=10.0, authors=(AUTHOR,))
        match = run(COLLECTION_FOLDER, [*MEMBERS, whole])
        self.assertEqual((match.asin, match.confidence, match.collection_note), (whole.asin, "MEDIUM", ""))

    def test_a_collection_product_outranks_a_member(self):
        # a member scores at least as well on the title window; the collection still wins the pick
        whole = product("B0LLSET002", "Lincoln Lawyer", subtitle="Books 1-3", hours=10.0, authors=(AUTHOR,))
        match = run(f"{AUTHOR}/Lincoln Lawyer Series", [LINCOLN, whole])
        self.assertEqual(match.asin, whole.asin, vars(match))
        self.assertEqual(match.collection_note, "")

    def test_the_runtime_gate_still_applies_to_a_collection_product(self):
        whole = product("B0LLSET001", "The Lincoln Lawyer Collection", hours=58.0, authors=(AUTHOR,))
        match = run(COLLECTION_FOLDER, [whole], local_hours=10.0)
        self.assertEqual(match.confidence, "LOW", vars(match))
        self.assertTrue(match.runtime_note)


class TestRefusalStaysRefusal(unittest.TestCase):
    def test_no_candidate_is_no_match(self):
        match = run("Vince Flynn Novels 14 books Complete Collection", [])
        self.assertEqual((match.product, match.confidence, match.collection_note), (None, "NONE", ""))

    def test_an_unlike_candidate_is_still_rejected(self):
        other = product("B0OTHER001", "Die Auserwaehlten im Labyrinth", hours=40.0,
                        authors=("James Dashner",))
        match = run("The Maze Runner Series", [other], local_hours=40.15)
        self.assertEqual((match.product, match.confidence), (None, "NONE"), vars(match))
        self.assertIn("no catalog match", match.rejected)


if __name__ == "__main__":
    unittest.main()
