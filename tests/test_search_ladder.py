"""0.26.7-dev25 SEARCH-STRATEGY 2: a query ladder, at most three attempts per row per cycle.

Before: one query per row (search title + first author) and a miss ended the row for the cycle.
Now: (1) that same query, (2) the title alone with no author key at all, (3) the author plus the
first three title words - stopping at the first attempt ``select_candidate`` accepts, never sending
the same query text twice, every attempt an ordinary request through the limiter and backoff.

The tracker is a real TrackerClient over a fake transport that records each request body.
"""

import json
import time
import unittest

from audiobind import tracker

try:
    from test_watcher import NOTHING, WatcherCase, answer, entry
except ImportError:  # run from the repo root
    from tests.test_watcher import NOTHING, WatcherCase, answer, entry

from tests.tracker_cfg import endpoints, make_client

#: the title and the author are separate keys, so "no author key at all" is observable
BODY = '{"title": "{{title}}", "author": "{{author}}", "category": "{{category}}"}'

TITLE = "The Long Way Down The River"
AUTHOR = "Jane Q. Writer"
TORRENT = b"d8:announce3:abc4:infod4:name4:book6:lengthi1eee"


class RecordingTransport:
    def __init__(self, answers):
        self.answers = list(answers)
        self.bodies = []

    def __call__(self, method, url, data, headers, timeout):
        if method == "POST" and "search" in url:
            self.bodies.append(json.loads(data))
        if not self.answers:
            raise AssertionError(f"unexpected tracker request: {method} {url}")
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    @property
    def queries(self):
        """[(title, author or None)] in the order they were sent."""
        return [(b.get("title"), b.get("author")) for b in self.bodies]


class LadderCase(WatcherCase):
    def fake_tracker(self, *answers):
        clock = _Clock()
        self.transport = RecordingTransport(answers)
        client = make_client(
            "test-cookie", transport=self.transport, endpoints=endpoints(search_body=BODY),
            limiter=tracker.RateLimiter(clock=clock, sleep=clock.sleep),
            backoff=tracker.Backoff(clock=time.time))
        self.w._client = client
        self.clock = clock
        return client


class _Clock:
    def __init__(self):
        self.now = 5000.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


class TestLadder(LadderCase):
    def test_rung_one_hit_sends_one_query_exactly_as_today(self):
        self.want(title=TITLE, authors=(AUTHOR,))
        self.fake_tracker(answer(entry(1001, TITLE, author=AUTHOR)), (200, {}, TORRENT))
        summary = self.cycle()
        self.assertEqual(summary["sent"], 1)
        self.assertEqual(self.transport.queries, [(f"{TITLE} {AUTHOR}", AUTHOR)])

    def test_rung_two_good_torrent_is_sent_and_the_ladder_stops(self):
        self.want(title=TITLE, authors=(AUTHOR,))
        # rung 1 (title + author) finds nothing; rung 2 (title only) finds the book. The torrent's
        # author must still match the row's - the ladder widens the query, never the acceptance.
        self.fake_tracker(NOTHING, answer(entry(1001, TITLE, author=AUTHOR)), (200, {}, TORRENT))
        summary = self.cycle()
        self.assertEqual(summary["sent"], 1, summary)
        self.assertEqual(self.transport.queries, [(f"{TITLE} {AUTHOR}", AUTHOR), (TITLE, None)],
                         "rung 2 carries no author key at all, and rung 3 is never sent")
        self.assertEqual(self.row()["status"], "downloading")

    def test_rung_three_is_author_plus_the_first_three_title_words(self):
        self.want(title=TITLE, authors=(AUTHOR,))
        self.fake_tracker(NOTHING, NOTHING, answer(entry(1001, TITLE, author=AUTHOR)), (200, {}, TORRENT))
        summary = self.cycle()
        self.assertEqual(summary["sent"], 1, summary)
        self.assertEqual(self.transport.queries,
                         [(f"{TITLE} {AUTHOR}", AUTHOR), (TITLE, None), ("The Long Way", AUTHOR)])

    def test_a_row_that_misses_on_all_three_is_wanted_with_a_note_naming_three_attempts(self):
        self.want(title=TITLE, authors=(AUTHOR,))
        self.fake_tracker(NOTHING, answer(entry(1002, "The Long Way Home", author=AUTHOR)), NOTHING)
        summary = self.cycle()
        self.assertEqual(summary["not_found"], 1, summary)
        self.assertEqual(summary["searched"], 1, "one row searched, however many queries it took")
        self.assertEqual(len(self.transport.queries), 3)
        row = self.row()
        self.assertEqual(row["status"], "wanted")
        note = row["note"]
        self.assertTrue(note.startswith("not found on the tracker (checked "), note)
        self.assertIn("3 queries", note)
        self.assertEqual(note.count("\n"), 0, "one line")
        for q in (f"'{TITLE} {AUTHOR}' / '{AUTHOR}'", f"'{TITLE}'", f"'The Long Way' / '{AUTHOR}'"):
            self.assertIn(q, note)
        self.assertIn("closest was 'The Long Way Home'", note, "the best near miss is kept")

    def test_no_author_sends_two_attempts_never_three_identical_ones(self):
        self.want(title=TITLE, authors=())
        self.fake_tracker(NOTHING, NOTHING)
        self.cycle()
        self.assertEqual(self.transport.queries, [(TITLE, None), ("The Long Way", None)])
        self.assertIn("2 queries", self.row()["note"])

    def test_no_author_and_a_short_title_sends_exactly_one_query_and_todays_note(self):
        self.want(title="Missing", authors=())
        self.fake_tracker(NOTHING)
        self.cycle()
        self.assertEqual(self.transport.queries, [("Missing", None)])
        note = self.row()["note"]
        self.assertNotIn("queries", note)
        self.assertIn("no results", note)

    def test_a_title_of_three_words_or_fewer_skips_the_duplicate_third_rung(self):
        self.want(title="Project Hail Mary", authors=("Andy Weir",))
        self.fake_tracker(NOTHING, NOTHING)
        self.cycle()
        self.assertEqual(self.transport.queries,
                         [("Project Hail Mary Andy Weir", "Andy Weir"), ("Project Hail Mary", None)])

    def test_the_search_title_override_is_what_every_rung_is_built_from(self):
        self.want(title=TITLE, authors=(AUTHOR,))
        self.state.wishlist_set_search_title("B000000001", "Long Way Down River Special")
        self.fake_tracker(NOTHING, NOTHING, NOTHING)
        self.cycle()
        self.assertEqual(self.transport.queries, [
            ("Long Way Down River Special " + AUTHOR, AUTHOR), ("Long Way Down River Special", None),
            ("Long Way Down", AUTHOR)])

    def test_every_attempt_goes_through_the_rate_limiter(self):
        self.want(title=TITLE, authors=(AUTHOR,))
        self.fake_tracker(NOTHING, NOTHING, NOTHING)
        self.cycle()
        self.assertEqual(len(self.transport.queries), 3)
        self.assertGreaterEqual(len(self.clock.slept), 2, "attempts 2 and 3 each waited MIN_SPACING")
        self.assertTrue(all(s >= tracker.MIN_SPACING - 0.5 for s in self.clock.slept[:2]), self.clock.slept)

    def test_a_tracker_error_on_attempt_one_is_not_swallowed_and_no_second_query_is_sent(self):
        self.want(title=TITLE, authors=(AUTHOR,))
        self.fake_tracker((503, {}, b"down"))
        summary = self.cycle()
        self.assertIn("503", summary["error"])
        self.assertEqual(len(self.transport.queries), 1)
        self.assertEqual(self.row()["status"], "wanted")

    def test_a_tracker_error_on_a_later_attempt_surfaces_too(self):
        self.want(title=TITLE, authors=(AUTHOR,))
        self.fake_tracker(NOTHING, (503, {}, b"down"))
        summary = self.cycle()
        self.assertIn("503", summary["error"])
        self.assertEqual(len(self.transport.queries), 2, "the ladder stops at the failure, no third query")
        self.assertGreater(self.w._client.backoff.remaining(), 0, "the ordinary backoff was started")


class TestLadderBuilder(unittest.TestCase):
    def test_ladder_shape(self):
        row = {"title": TITLE, "authors": [AUTHOR, "Second Author"]}
        self.assertEqual(tracker.query_ladder(row),
                         [(f"{TITLE} {AUTHOR}", AUTHOR), (TITLE, ""), ("The Long Way", AUTHOR)])

    def test_identical_query_text_is_never_repeated(self):
        for row in ({"title": "Dune", "authors": []}, {"title": "Dune", "authors": [""]},
                    {"title": "Dune Messiah", "authors": []}):
            ladder = tracker.query_ladder(row)
            self.assertEqual(len(ladder), 1, row)
        ladder = tracker.query_ladder({"title": "Dune", "authors": ["Frank Herbert"]})
        self.assertEqual(ladder, [("Dune Frank Herbert", "Frank Herbert"), ("Dune", "")])
        self.assertEqual(len(set(ladder)), len(ladder))
        # case and spacing alone do not make a different query
        ladder = tracker.query_ladder({"title": "  The  Long   Way ", "authors": ["A B"]})
        self.assertEqual(len(ladder), 2)

    def test_never_more_than_three(self):
        self.assertLessEqual(len(tracker.query_ladder({"title": "a b c d e f g", "authors": ["X Y"]})), 3)


if __name__ == "__main__":
    unittest.main()
