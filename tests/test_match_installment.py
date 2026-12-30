"""2026-12-30-matching-4: a single installment of a book is never matched as the complete audiobook.

The series shelf lists "The Kingdom (1 of 3)" as a part (``series.is_part_title``), but the matcher
strips the parenthetical and gave the part an exact title score, so with agreeing author and
runtime it graded HIGH and a third of the book would be filed as the whole. Both now read one
detector (``markers.installments``); a part is held at LOW unless the folder names that installment.
"""

import unittest

from audiobind import markers, series
from tests.test_match_gates import AUTHOR, KINGDOM, pipeline_run, product, run

PART_TITLES = (f"{KINGDOM} (1 of 3)", f"{KINGDOM} [2 of 3]", f"{KINGDOM}, Part 1 of 2",
               f"{KINGDOM} (1 of 3) [Dramatized Adaptation]")


class TestInstallmentIsNotTheBook(unittest.TestCase):
    def assertHeld(self, match, asin):
        self.assertEqual(match.asin, asin)
        self.assertEqual(match.confidence, "LOW", vars(match))
        self.assertIn("installment", match.edition_conflict)

    def test_a_part_for_a_whole_work_folder_is_held(self):
        for title in PART_TITLES:
            with self.subTest(title=title):
                folder = f"{AUTHOR} - {KINGDOM}"
                if "Dramatized" in title:
                    folder += " [Dramatized Adaptation]"  # asks for the production, not the part
                self.assertHeld(run(folder, [product("B0PARTK001", title)]), "B0PARTK001")

    def test_installment_in_the_subtitle_is_held(self):
        m = run(f"{AUTHOR} - {KINGDOM}", [product("B0PARTK001", KINGDOM, subtitle="Part 2 of 4")])
        self.assertHeld(m, "B0PARTK001")

    def test_the_whole_book_wins_over_its_part(self):
        for order in ((0, 1), (1, 0)):
            pool = [product("B0PARTK001", f"{KINGDOM} (1 of 3)"), product("B0WHOLEK01", KINGDOM)]
            with self.subTest(order=order):
                m = run(f"{AUTHOR} - {KINGDOM}", [pool[i] for i in order])
                self.assertEqual((m.asin, m.edition_conflict), ("B0WHOLEK01", ""))

    def test_a_folder_that_names_the_installment_is_not_held(self):
        for folder in (f"{AUTHOR} - {KINGDOM} (1 of 3)", f"{AUTHOR} - {KINGDOM} Part 1 of 3"):
            with self.subTest(folder=folder):
                m = run(folder, [product("B0PARTK001", f"{KINGDOM} (1 of 3)")])
                self.assertEqual(m.edition_conflict, "")

    def test_a_folder_that_names_another_installment_is_held(self):
        m = run(f"{AUTHOR} - {KINGDOM} (2 of 3)", [product("B0PARTK001", f"{KINGDOM} (1 of 3)")])
        self.assertHeld(m, "B0PARTK001")
        self.assertIn("1 of 3", m.edition_conflict)
        self.assertIn("2 of 3", m.edition_conflict)

    def test_a_whole_book_is_untouched(self):
        m = run(f"{AUTHOR} - {KINGDOM}", [product("B0WHOLEK01", KINGDOM)])
        self.assertEqual((m.confidence, m.edition_conflict), ("HIGH", ""))

    def test_one_detector_for_shelf_and_matcher(self):
        for title in PART_TITLES + ("Light Bringer (1 of 3) [Dramatized Adaptation]",):
            with self.subTest(title=title):
                self.assertTrue(series.is_part_title(title))
                self.assertTrue(markers.installments(title))
        for title in ("Light Bringer", "Out of Africa", "Catch-22", "The 7 Habits of Highly Effective People",
                      "Book of the Dead", f"{KINGDOM}: Book 1"):
            with self.subTest(title=title):
                self.assertEqual(markers.installments(title), set())
        self.assertEqual(markers.installments("X (1 of 3)", "Part 2 OF 4"), {(1, 3), (2, 4)})

    def test_the_hold_reaches_the_note_and_nothing_converts(self):
        key = f"{AUTHOR}/{AUTHOR} - {KINGDOM}"
        note, detail, status, converted = pipeline_run(key, [product("B0PARTK001", f"{KINGDOM} (1 of 3)")])
        self.assertIn("installment", note)
        self.assertTrue(detail["match"]["edition_conflict"])
        self.assertEqual((converted, status), ([], "review"))


if __name__ == "__main__":
    unittest.main()
