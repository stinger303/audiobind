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


if __name__ == "__main__":
    unittest.main()
