"""0.26.7-dev27 QUERY-SAFE: one refused query is that row's miss, not the end of the cycle.

Reproduced live (2026-12-02): the tracker answered HTTP 200 with a JSON body ``{"error": "Search returned
an error<br />Your search is only <stopword>.  This is not supported. ..."}`` for one row's query. That
became a TrackerError, the watcher backed off and broke the loop, and the rows behind it were never
searched. The tracker is a real TrackerClient over a fake transport that records each request body.
"""

import unittest

from audiobind import tracker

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


if __name__ == "__main__":
    unittest.main()
