"""0.26.7-dev28 SEARCH-AUTHOR-ALIAS: the author goes into the search text, and a title that hides behind
"aka" is scored per segment - but never accepted on that segment alone.

Measured live (2026-12-02, dev26): the wishlist row ``Missing`` by James Patterson wants the torrent
``Missing aka Private Sydney`` (Kathryn Fox and James Patterson). ``tor[text]=Missing`` with
``tor[author]=James Patterson`` returned other people's "Missing"; ``tor[text]=Missing James Patterson``
returned the right torrent. The tracker does not AND its fields.
"""

import json
import unittest

from audiobind import tracker

try:
    from test_watcher import entry
except ImportError:  # run from the repo root
    from tests.test_watcher import entry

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
        self.assertEqual(tracker.build_search_document(BODY, *rungs[1])["tor"],
                         {"text": "The Long Way Down The River"})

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
        match = tracker.title_match("Private Rogue", "Private Rogue (formerly Missing Persons)")
        self.assertEqual(match.score, 1.0)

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


AUTHOR = "James Patterson"
#: the live torrent: two authors on it, one on the row
NAME = "Missing aka Private Sydney"
ROW = {"title": "Missing", "authors": [AUTHOR], "hours": 9.0, "hours_source": "catalog"}


def book(name=NAME, tid=2001, authors=("Kathryn Fox", AUTHOR), duration="9:00:00", **kw):
    row = entry(tid, name, **kw)
    row["author_info"] = json.dumps({str(i): a for i, a in enumerate(authors, 1)})
    if duration is not None:
        row["duration"] = duration
    return row


def pick(row, *entries, **kw):
    return tracker.select_candidate(row, tracker.parse_search({"data": list(entries)}), **kw)


class TestAliasNeedsCorroboration(unittest.TestCase):
    def test_the_right_author_and_a_runtime_inside_tolerance_is_accepted_and_says_so(self):
        chosen, why = pick(ROW, book())
        self.assertIsNotNone(chosen, why)
        self.assertEqual(chosen.tid, "2001")
        self.assertIn("alias 'Missing'", why)
        self.assertIn("author exact", why)
        self.assertIn("runtime 9.0h vs 9.0h", why)

    def test_an_alias_win_with_the_wrong_author_is_still_refused(self):
        chosen, why = pick(ROW, book(authors=("Kathryn Fox", "Someone Else")))
        self.assertIsNone(chosen)
        self.assertNotIn("alias", why.split("closest was")[0])

    def test_an_alias_win_with_a_near_but_not_exact_author_is_a_near_miss(self):
        chosen, why = pick(ROW, book(authors=("James Pattersen",)))
        self.assertIsNone(chosen, why)
        self.assertIn("alias 'Missing'", why)
        self.assertIn("author", why)

    def test_an_unknown_row_runtime_no_longer_vetoes_it_is_accepted_medium(self):
        """dev29 RUNTIME-UNKNOWN: dev28 refused here; an unknown runtime is no evidence either way."""
        for hours in (0, None, "", "x"):
            chosen, why = pick({**ROW, "hours": hours}, book())
            self.assertIsNotNone(chosen, f"hours={hours!r}: {why}")
            self.assertIn("alias 'Missing'", why)
            self.assertIn("runtime unknown - check the edition", why)

    def test_an_unknown_torrent_runtime_no_longer_vetoes_it_is_accepted_medium(self):
        chosen, why = pick(ROW, book(duration=None))
        self.assertIsNotNone(chosen, why)
        self.assertIn("alias 'Missing'", why)
        self.assertIn("runtime unknown - check the edition", why)

    def test_a_runtime_outside_tolerance_is_a_near_miss(self):
        for duration in ("20:00:00", "2:00:00"):
            chosen, why = pick(ROW, book(duration=duration))
            self.assertIsNone(chosen, why)
            self.assertIn("alias 'Missing'", why)
            self.assertIn("9.0h", why)

    def test_a_row_with_no_author_cannot_be_lifted_by_an_alias(self):
        chosen, why = pick({**ROW, "authors": []}, book())
        self.assertIsNone(chosen, why)
        self.assertIn("alias 'Missing'", why)

    def test_a_title_that_wins_on_the_whole_name_needs_none_of_this(self):
        for hours in (0, 9.0):
            chosen, why = pick({**ROW, "hours": hours}, book(name="Missing"))
            self.assertIsNotNone(chosen, why)
            self.assertNotIn("alias", why)

    def test_a_name_that_clears_the_bar_whole_is_not_held_to_the_alias_rule(self):
        chosen, why = pick({**ROW, "title": "Private Sydney Missing", "hours": 0},
                           book(name="Private Sydney Missing (aka Missing)"))
        self.assertIsNotNone(chosen, why)
        self.assertNotIn("alias", why)

    def test_every_other_gate_still_applies_to_an_accepted_alias(self):
        chosen, why = pick(ROW, book(name="Missing aka Private Sydney (Abridged)"))
        self.assertIsNone(chosen, why)
        self.assertIn("rejected", why)
        chosen, why = pick(ROW, {**book(), "vip": "1"})
        self.assertIsNone(chosen, why)
        self.assertIn("membership", why)

    def test_the_formerly_form_obeys_the_same_rule(self):
        name = "Private Sydney (formerly Missing)"
        chosen, why = pick(ROW, book(name=name, duration="20:00:00"))
        self.assertIsNone(chosen, why)
        self.assertIn("alias 'Missing'", why)
        chosen, why = pick(ROW, book(name=name))
        self.assertIsNotNone(chosen, why)

    def test_a_snatched_alias_is_not_adopted_over_a_known_runtime_disagreement(self):
        chosen, why = pick(ROW, book(snatched=1, duration="20:00:00"), adopt_snatched=True)
        self.assertIsNone(chosen, why)
        chosen, why = pick(ROW, book(snatched=1), adopt_snatched=True)
        self.assertIsNotNone(chosen, why)
        self.assertTrue(chosen.snatched)

    def test_the_alias_near_miss_is_the_one_a_ladder_reports(self):
        miss = pick(ROW, book(duration="20:00:00"))[1]
        why = tracker.ladder_miss(ladder("Missing", AUTHOR), ["no results", miss])
        self.assertIn("alias 'Missing'", why)

    def test_a_real_book_found_beside_the_wrong_authors_is_picked(self):
        """The live result list: the right torrent among the other 'Missing's."""
        chosen, why = pick(ROW, book("Missing", 1, authors=("Lisa Harris",), duration="7:00:00"),
                           book("The Missing", 2, authors=("Jane Casey",)), book())
        self.assertEqual(chosen.tid, "2001", why)


if __name__ == "__main__":
    unittest.main()
