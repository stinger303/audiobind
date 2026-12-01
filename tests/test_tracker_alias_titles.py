"""A tracker post may name two titles for one book: "Private Rogue aka Missing Persons".

The wishlist row carried "Missing Persons" (that is the Audible title), the tracker post carried
"Private Rogue aka Missing Persons", and the scorer compared the whole strings: 0.64 against a 0.90
floor, so a book that was plainly there was reported "not found on the tracker" for three cycles. The
owner proved it by searching the tracker himself and seeing it.

The rule: an explicit alias marker is the poster telling us both names belong to this book, so a row
matching either half is an exact match. Nothing else is loosened - a title that merely shares words
must still fall below the floor.
"""

import unittest

from audiobind import tracker


class AliasTests(unittest.TestCase):
    def test_either_half_of_an_alias_is_an_exact_match(self):
        for wanted, found in (
            ("Missing Persons", "Private Rogue aka Missing Persons"),
            ("Private Rogue", "Private Rogue aka Missing Persons"),
            ("Missing Persons", "Missing Persons aka Private Rogue"),
        ):
            self.assertGreaterEqual(tracker.title_score(wanted, found), tracker.TITLE_MATCH,
                                    f"{wanted!r} should match {found!r}")

    def test_the_spellings_a_poster_actually_uses(self):
        for found in ("Private Rogue a.k.a. Missing Persons",
                      "Private Rogue AKA Missing Persons",
                      "Private Rogue also known as Missing Persons"):
            self.assertGreaterEqual(tracker.title_score("Missing Persons", found), tracker.TITLE_MATCH,
                                    found)

    def test_a_bracketed_alias_still_leaves_the_bare_title(self):
        score = tracker.title_score("Missing Persons", "Private Rogue aka Missing Persons (Unabridged)")
        self.assertGreaterEqual(score, tracker.TITLE_MATCH)

    def test_sharing_words_is_still_not_a_match(self):
        """The floor exists so a wishlist never grabs somebody else's book."""
        for wanted, found in (
            ("Missing Persons", "Missing: More True Stories from Families of Australian Missing Persons"),
            ("Star Wars: Thrawn", "Star Wars: Heir to the Empire"),
            ("Missing Persons", "The Missing Person"),
        ):
            self.assertLess(tracker.title_score(wanted, found), tracker.TITLE_MATCH,
                            f"{wanted!r} must not match {found!r}")

    def test_an_alias_does_not_rescue_an_authorless_match(self):
        """The title half is only half the gate: authors are still checked."""
        row = {"asin": "B0C5JWPPW8", "title": "Missing Persons", "authors": ["James Patterson"]}
        self.assertEqual(tracker.author_ok(row["authors"], ["Someone Else"]), False)


if __name__ == "__main__":
    unittest.main()
