"""0.26.7-dev28 SEARCH-AUTHOR-ALIAS: the author goes into the search text, and a title that hides behind
"aka" is scored per segment - but never accepted on that segment alone.

Measured live (2026-12-02, dev26): the wishlist row ``Missing`` by James Patterson wants the torrent
``Missing aka Private Sydney`` (Kathryn Fox and James Patterson). ``tor[text]=Missing`` with
``tor[author]=James Patterson`` returned other people's "Missing"; ``tor[text]=Missing James Patterson``
returned the right torrent. The tracker does not AND its fields.
"""

import unittest

from audiobind import tracker

#: the shape of the live request: the text and the author are separate keys
BODY = '{"tor": {"text": "{{title}}", "author": "{{author}}"}, "cat": "{{category}}"}'


def ladder(title, *authors):
    return tracker.query_ladder({"title": title, "authors": list(authors)})


class TestAuthorInTheText(unittest.TestCase):
    def test_rung_one_text_is_the_title_then_the_author(self):
        self.assertEqual(ladder("Missing", "James Patterson")[0],
                         ("Missing James Patterson", "James Patterson"))

    def test_the_author_field_keeps_the_author_too(self):
        text, author = ladder("Missing", "James Patterson")[0]
        document = tracker.build_search_document(BODY, text, author)
        self.assertEqual(document["tor"], {"text": "Missing James Patterson", "author": "James Patterson"})

    def test_rungs_two_and_three_are_unchanged(self):
        rungs = ladder("The Long Way Down The River", "Jane Q. Writer")
        self.assertEqual(rungs[1:], [("The Long Way Down The River", ""), ("The Long Way", "Jane Q. Writer")])
        self.assertEqual(tracker.build_search_document(BODY, *rungs[1])["tor"], {"text": "The Long Way Down The River"})

    def test_a_short_title_does_not_send_rung_two_again_with_the_author_field_set(self):
        self.assertEqual(ladder("Missing", "James Patterson"),
                         [("Missing James Patterson", "James Patterson"), ("Missing", "")])

    def test_only_the_first_author_is_used(self):
        self.assertEqual(ladder("Missing", "Kathryn Fox", "James Patterson")[0],
                         ("Missing Kathryn Fox", "Kathryn Fox"))

    def test_a_row_with_no_author_sends_exactly_what_it_always_sent(self):
        for title, expected in (("Missing", [("Missing", "")]),
                                ("The Long Way Down The River",
                                 [("The Long Way Down The River", ""), ("The Long Way", "")]),
                                ("Light Bringer (1 of 3) [Dramatized Adaptation]", [("Light Bringer", "")])):
            self.assertEqual(ladder(title), expected, title)
            self.assertEqual(tracker.query_ladder({"title": title, "authors": [""]}), expected, title)

    def test_the_author_never_rescues_a_title_that_is_only_stopwords(self):
        self.assertEqual(ladder("The Of A", "Pierce Brown"), [])


class TestAliasSegments(unittest.TestCase):
    def test_the_alias_segment_is_scored_and_named(self):
        match = tracker.title_match("Missing", "Private Rogue aka Missing Persons")
        self.assertEqual(match.segment, "Missing Persons")
        self.assertEqual(match.score, tracker.sim("Missing", "Missing Persons"))
        self.assertEqual(tracker.title_score("Missing", "Private Rogue aka Missing Persons"), match.score)
        self.assertGreater(match.score, match.plain, "the segment is what raised the score")

    def test_the_best_segment_wins_whichever_side_of_the_separator(self):
        for found, segment in (("Missing aka Private Sydney", "Missing"),
                               ("Private Sydney aka Missing", "Missing")):
            match = tracker.title_match("Missing", found)
            self.assertEqual((match.score, match.segment), (1.0, segment), found)

    def test_every_separator_a_poster_uses(self):
        for found in ("Private Rogue aka Missing Persons",
                      "Private Rogue AKA Missing Persons",
                      "Private Rogue a.k.a. Missing Persons",
                      "Private Rogue a.k.a Missing Persons",
                      "Private Rogue also known as Missing Persons",
                      "Private Rogue (formerly Missing Persons)",
                      "Private Rogue [formerly Missing Persons]",
                      "Private Rogue (Formerly Missing Persons) (Unabridged)"):
            with self.subTest(found=found):
                match = tracker.title_match("Missing Persons", found)
                self.assertEqual(match.score, 1.0)
                self.assertEqual(match.segment, "Missing Persons")
                self.assertGreaterEqual(tracker.title_score("Missing Persons", found), tracker.TITLE_MATCH)

    def test_a_formerly_bracket_names_both_the_title_and_the_old_title(self):
        self.assertEqual(tracker.alias_segments("Private Rogue (formerly Missing Persons)"),
                         ["Private Rogue", "Missing Persons"])
        self.assertEqual(tracker.title_match("Private Rogue", "Private Rogue (formerly Missing Persons)").score, 1.0)

    def test_a_name_with_no_separator_is_unchanged(self):
        for wanted, found in (("Missing", "The Missing"), ("Dune", "Dune Messiah"),
                              ("Missing Persons", "Missing Persons (Unabridged)"),
                              ("Star Wars: Thrawn", "Star Wars: Heir to the Empire"),
                              ("Hakuna Matata", "Hakuna Matata"), ("Akagi", "Akagi Takes Over")):
            with self.subTest(found=found):
                match = tracker.title_match(wanted, found)
                self.assertEqual(match.segment, "")
                self.assertEqual(match.score, match.plain)
                self.assertEqual(tracker.title_score(wanted, found), match.score)
                self.assertEqual(tracker.alias_segments(found), [])
        self.assertEqual(round(tracker.title_score("Missing", "The Missing"), 2), 0.78)

    def test_a_plain_win_is_not_credited_to_a_segment(self):
        match = tracker.title_match("Private Rogue aka Missing Persons", "Private Rogue aka Missing Persons")
        self.assertEqual((match.score, match.segment), (1.0, ""))

    def test_a_segment_that_is_not_the_title_scores_low(self):
        for found in ("Private Rogue aka Missing Persons", "Private Rogue (formerly Missing Persons)"):
            self.assertLess(tracker.title_score("Dune", found), tracker.TITLE_MATCH, found)

    def test_no_threshold_moved(self):
        from audiobind import matching
        from audiobind.config import Config
        self.assertEqual((tracker.TITLE_MATCH, tracker.CORROBORATED_TITLE_MATCH, tracker.AUTHOR_MATCH),
                         (0.90, 0.78, 0.90))
        self.assertEqual(matching.TITLE_FLOOR, 0.60)
        self.assertEqual(Config().max_runtime_delta, 0.15)


if __name__ == "__main__":
    unittest.main()
