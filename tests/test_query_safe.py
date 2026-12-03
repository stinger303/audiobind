"""0.26.7-dev27 QUERY-SAFE: one refused query is that row's miss, not the end of the cycle.

Reproduced live (2026-12-02): the tracker answered HTTP 200 with a JSON body ``{"error": "Search returned
an error<br />Your search is only <stopword>.  This is not supported. ..."}`` for one row's query. That
became a TrackerError, the watcher backed off and broke the loop, and the rows behind it were never
searched. The tracker is a real TrackerClient over a fake transport that records each request body.
"""

import unittest

from audiobind import tracker, watcher

try:
    from test_search_ladder import LadderCase
    from test_watcher import NOTHING, answer, entry
except ImportError:  # run from the repo root
    from tests.test_search_ladder import LadderCase
    from tests.test_watcher import NOTHING, answer, entry

#: the live answer, shape and wording as the tracker sent it
REFUSED = (200, {}, b'{"error": "Search returned an error<br />Your search is only of.  This is not '
                    b'supported.<br />For a single word, try adding: @dummy"}')
SIGNED_OUT = (403, {}, b"Error, you are not signed in")


class TestRefusedQuery(LadderCase):
    def five_rows(self):
        for n in range(1, 6):
            self.want(asin=f"B00000000{n}", title=f"Alpha Beta {n}", authors=("Jane Q. Writer",))

    def test_a_refused_query_on_row_one_leaves_rows_two_to_five_searched(self):
        self.five_rows()
        # row 1: both rungs refused (title+author, title alone); rows 2-5: both rungs find nothing
        self.fake_tracker(REFUSED, REFUSED, *[NOTHING] * 8)
        summary = self.cycle()
        self.assertEqual(summary["searched"], 5, summary)
        self.assertEqual(summary["refused"], 1, summary)
        self.assertEqual(summary["not_found"], 4, summary)
        self.assertEqual(summary["error"], "", "a refused query is not a cycle error")
        self.assertEqual(len(self.transport.queries), 10)
        self.assertEqual(self.w._client.backoff.remaining(), 0, "no backoff for a row's refused query")
        row = self.row("B000000001")
        self.assertEqual(row["status"], "wanted")
        self.assertTrue(row["note"].startswith("not found on the tracker (checked "), row["note"])
        self.assertIn("refused", row["note"])
        self.assertIn("Your search is only of", row["note"])
        self.assertNotIn("<br", row["note"], "the tracker's markup is not copied into a note")
        self.assertEqual(row["note"].count("\n"), 0)

    def test_a_later_rung_may_still_find_the_book(self):
        self.want(title="Alpha Beta", authors=("Jane Q. Writer",))
        self.fake_tracker(REFUSED, answer(entry(1001, "Alpha Beta", author="Jane Q. Writer")),
                          (200, {}, b"d8:announce3:abc4:infod4:name4:book6:lengthi1eee"))
        summary = self.cycle()
        self.assertEqual(summary["sent"], 1, summary)
        self.assertEqual(summary["refused"], 0, summary)
        self.assertEqual(len(self.transport.queries), 2)

    def test_a_403_in_the_same_position_still_aborts_the_cycle(self):
        self.five_rows()
        self.fake_tracker(SIGNED_OUT)
        summary = self.cycle()
        self.assertEqual(summary["searched"], 1, summary)
        self.assertEqual(summary["refused"], 0, summary)
        self.assertIn("rejected the session", summary["error"])
        self.assertEqual(len(self.transport.queries), 1, "rows 2..5 are never searched")
        self.assertGreater(self.w._client.backoff.remaining(), 0)

    def aborts_on(self, body):
        self.five_rows()
        self.fake_tracker((200, {}, body))
        summary = self.cycle()
        self.assertEqual(summary["refused"], 0, summary)
        self.assertEqual(len(self.transport.queries), 1, "rows 2..5 are never searched")
        self.assertTrue(summary["error"], summary)
        self.assertGreater(self.w._client.backoff.remaining(), 0)

    def test_an_error_that_does_not_name_the_search_keeps_todays_abort_and_backoff(self):
        self.aborts_on(b'{"error": "database is down"}')

    def test_a_bare_search_returned_an_error_keeps_todays_abort_and_backoff(self):
        self.aborts_on(b'{"error": "Search returned an error"}')

    def test_an_answer_with_no_data_keeps_todays_abort_and_backoff(self):
        self.aborts_on(b'{"oops": 1}')

    def test_the_refusal_is_a_distinct_error_type_without_a_backoff(self):
        client = self.fake_tracker(REFUSED)
        with self.assertRaises(tracker.TrackerQueryRefused) as ctx:
            client.search("Alpha Beta", "Jane Q. Writer")
        self.assertIsInstance(ctx.exception, tracker.TrackerError, "old handlers still catch it")
        self.assertEqual(ctx.exception.status, 200)
        self.assertEqual(client.backoff.remaining(), 0)
        self.assertNotIn("<br", str(ctx.exception))


class TestNothingUsable(LadderCase):
    def test_a_title_of_only_stopwords_sends_no_request_and_records_a_miss(self):
        self.want(asin="B000000001", title="The Of A", authors=("Pierce Brown",))
        self.want(asin="B000000002", title="Alpha Beta", authors=("Jane Q. Writer",))
        self.fake_tracker(NOTHING, NOTHING)  # only row 2's two rungs are ever sent
        summary = self.cycle()
        self.assertEqual(self.transport.queries,
                         [("Alpha Beta Jane Q. Writer", "Jane Q. Writer"), ("Alpha Beta", None)],
                         "no request for row 1, and the cycle went on to row 2")
        self.assertEqual(summary["searched"], 1, "a row that sent nothing was not searched")
        self.assertEqual(summary["not_found"], 2, summary)
        self.assertEqual(summary["error"], "")
        row = self.row("B000000001")
        self.assertEqual(row["status"], "wanted")
        self.assertTrue(row["note"].startswith("not found on the tracker (checked "), row["note"])
        self.assertIn("no usable query", row["note"])
        self.assertIn("stopword", row["note"])
        self.assertEqual(self.w._client.requests, 2)

    def test_a_title_that_was_only_tags_records_the_same_miss(self):
        self.want(title="(Unabridged) [M4B]", authors=("Pierce Brown",))
        self.fake_tracker()
        summary = self.cycle()
        self.assertEqual(self.transport.queries, [])
        self.assertEqual(summary["not_found"], 1, summary)
        self.assertIn("no usable query", self.row()["note"])

    def test_the_miss_counts_toward_parking_like_any_other(self):
        self.want(title="Of", authors=("Pierce Brown",))
        self.fake_tracker()
        for _ in range(watcher.MISS_LIMIT):
            self.cycle()
        self.assertEqual(self.row()["status"], "not_found")
        self.assertEqual(self.transport.queries, [])


LIGHT = "Light Bringer (1 of 3) [Dramatized Adaptation]"


def ladder(title, *authors):
    return tracker.query_ladder({"title": title, "authors": list(authors)})


class TestSanitisedLadder(unittest.TestCase):
    def test_light_bringer_sends_no_tag_no_digit_token_and_no_lone_stopword(self):
        rungs = ladder(LIGHT, "Pierce Brown")
        self.assertEqual(rungs[0], ("Light Bringer Pierce Brown", "Pierce Brown"))
        self.assertTrue(rungs)
        for text, _author in rungs:
            self.assertNotRegex(text, r"[\[\]()]", text)
            self.assertFalse(any(t.isdigit() for t in text.split()), text)
            self.assertNotIn("dramatized", text.lower())
            self.assertGreaterEqual(tracker.meaningful_tokens(text), 1, text)

    def test_a_plain_title_is_byte_identical_to_today(self):
        # the author joins the text of rung 1 (SEARCH-AUTHOR-ALIAS); the title itself is untouched
        self.assertEqual(ladder("World War Z", "Max Brooks"),
                         [("World War Z Max Brooks", "Max Brooks"), ("World War Z", "")])
        self.assertEqual(ladder("The Long Way Down The River", "Jane Q. Writer"),
                         [("The Long Way Down The River Jane Q. Writer", "Jane Q. Writer"),
                          ("The Long Way Down The River", ""), ("The Long Way", "Jane Q. Writer")])
        # a one-word plain title keeps its author-less rung, as the dev25 tests pin
        self.assertEqual(ladder("Dune", "Frank Herbert"),
                         [("Dune Frank Herbert", "Frank Herbert"), ("Dune", "")])
        # no author: exactly what it always sent
        self.assertEqual(ladder("World War Z"), [("World War Z", "")])

    def test_tags_in_brackets_and_parentheses_are_dropped(self):
        for title in ("World War Z (Unabridged)", "World War Z [M4B]", "World War Z (M4B) [Unabridged]",
                      "World War Z (Book 1 of 3)", "(Unabridged) World War Z"):
            with self.subTest(title=title):
                self.assertEqual(ladder(title, "Max Brooks")[0], ("World War Z Max Brooks", "Max Brooks"))

    def test_a_leading_or_trailing_edition_marker_is_dropped(self):
        for title in ("World War Z - Unabridged", "World War Z: Dramatized Adaptation",
                      "Unabridged World War Z", "World War Z Audiobook", "World War Z, Special Edition"):
            with self.subTest(title=title):
                self.assertEqual(ladder(title, "Max Brooks")[0], ("World War Z Max Brooks", "Max Brooks"))

    def test_a_digits_only_token_is_dropped_unless_the_title_is_only_a_number(self):
        self.assertEqual(ladder("Light Bringer 1 of 3", "Pierce Brown")[0],
                         ("Light Bringer Pierce Brown", "Pierce Brown"))
        self.assertEqual(ladder("Red Rising 2", "Pierce Brown")[0],
                         ("Red Rising Pierce Brown", "Pierce Brown"))
        # 1984 IS its number: dropping it would leave nothing to search for
        self.assertEqual(ladder("1984", "George Orwell")[0], ("1984 George Orwell", "George Orwell"))

    def test_a_title_the_tags_left_thin_keeps_only_rungs_that_carry_the_author(self):
        # "Light (1 of 3)" leaves one meaningful word: the author-less rung would be the weak query
        rungs = ladder("Light (1 of 3) [Dramatized Adaptation]", "Pierce Brown")
        self.assertEqual(rungs, [("Light Pierce Brown", "Pierce Brown")])
        # no author to carry: the one-word text is all there is, and it is not a stopword
        self.assertEqual(ladder("Light (Unabridged)"), [("Light", "")])

    def test_a_lone_stopword_is_never_a_query_text(self):
        for title in ("Of", "The", "a", "And", "The (Unabridged)", "Of [Dramatized Adaptation]"):
            with self.subTest(title=title):
                self.assertEqual(ladder(title, "Pierce Brown"), [])
        # the third rung is the first three words: never a lone stopword either
        for text, _author in ladder("Of Mice and Men", "John Steinbeck"):
            self.assertGreaterEqual(tracker.meaningful_tokens(text), 1, text)

    def test_the_sanitiser_never_touches_a_title_with_nothing_to_remove(self):
        for title in ("Dr. Strange", "Mr. Mercedes", "Catch-22", "11/22/63", "Ender's Game", "World War Z"):
            with self.subTest(title=title):
                self.assertEqual(tracker.query_title(title), title)


if __name__ == "__main__":
    unittest.main()
