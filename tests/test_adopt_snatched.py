"""0.26.7-dev23 ADOPT-SNATCHED: a torrent the account already snatched satisfies the wishlist row.

Before: ``select_candidate`` skipped every snatched torrent and, with nothing else left, answered
"only match(es) already snatched (1) - skipped"; the watcher stored that as a "not found" note and
the row stayed ``wanted`` although the book was complete in the download client and in ingest.

The tracker is a real TrackerClient over a fake transport and the download client is FakeQbit;
nothing here can reach the network.
"""

import json
import unittest

from audiobind import tracker

try:
    from test_watcher import entry
except ImportError:  # run from the repo root
    from tests.test_watcher import entry

#: the live shape (2026-12-01). The tracker lists the plain title; the series is in series_info. (The
#: download client's folder, "... Dungeon Crawler Carl, Book 5", is the torrent's own name, not this.)
TITLE = "The Butcher's Masquerade"
ROW = {"title": TITLE, "authors": ["Matt Dinniman"], "series": "Dungeon Crawler Carl", "sequence": "5"}
OLD_NOTE = "only match(es) already snatched (1) - skipped"


def torrents(*entries):
    return tracker.parse_search({"data": list(entries)})


def butcher(tid=1001, name=TITLE, **kw):
    row = entry(tid, name, author="Matt Dinniman", **kw)
    row["series_info"] = json.dumps({"9": ["Dungeon Crawler Carl", "5"]})
    return row


class TestSelectAdoptsSnatched(unittest.TestCase):
    def test_single_acceptable_snatched_torrent_is_returned_flagged(self):
        pick, why = tracker.select_candidate(ROW, torrents(butcher(snatched=1)), adopt_snatched=True)
        self.assertIsNotNone(pick, why)
        self.assertEqual(pick.tid, "1001")
        self.assertTrue(pick.snatched, "the flag the watcher reads: nothing is to be downloaded")
        self.assertIn("already snatched", why)
        self.assertNotIn("skipped", why)

    def test_default_call_still_skips_it_so_a_blind_caller_cannot_redownload(self):
        pick, why = tracker.select_candidate(ROW, torrents(butcher(snatched=1)))
        self.assertIsNone(pick)
        self.assertEqual(why, OLD_NOTE)

    def test_a_wrong_product_is_never_adopted(self):
        for name in (TITLE + " (Summary)", TITLE + " (Dungeon Crawler Carl, Book 6)", TITLE + " (Abridged)"):
            found = torrents(butcher(name=name, snatched=1))
            self.assertGreaterEqual(tracker.title_score(TITLE, name), tracker.TITLE_MATCH, name)
            pick, why = tracker.select_candidate(ROW, found, adopt_snatched=True)
            self.assertIsNone(pick, name)
            self.assertIn("rejected", why, f"{name}: reported as a wrong product, not as an adoptable snatch")
            self.assertEqual((pick, why), tracker.select_candidate(ROW, found), "same with adoption off")

    def test_a_078_title_is_not_adopted_and_the_threshold_is_unchanged(self):
        name = "Butcher's Masquerade Novel"  # scores 0.79 against the row: a near miss
        self.assertEqual(tracker.TITLE_MATCH, 0.90)
        score = tracker.title_score(TITLE, name)
        self.assertTrue(0.75 < score < 0.80, score)
        found = torrents(butcher(name=name, snatched=1))
        pick, why = tracker.select_candidate(ROW, found, adopt_snatched=True)
        self.assertIsNone(pick)
        self.assertIn("closest was", why)
        self.assertEqual((pick, why), tracker.select_candidate(ROW, found), "same answer with adoption off")

    def test_wrong_author_audio_and_membership_gates_still_apply(self):
        stranger = butcher(snatched=1)
        stranger["author_info"] = json.dumps({"1": "Someone Else"})
        self.assertIsNone(tracker.select_candidate(ROW, torrents(stranger), adopt_snatched=True)[0])
        ebook = butcher(snatched=1, filetype="epub")
        ebook["catname"] = "Ebooks - Fantasy"
        self.assertIsNone(tracker.select_candidate(ROW, torrents(ebook), adopt_snatched=True)[0])
        vip_only = butcher(snatched=1)
        vip_only["vip"] = "1"
        pick, why = tracker.select_candidate(ROW, torrents(vip_only), adopt_snatched=True)
        self.assertIsNone(pick, "a membership restriction blocks adoption for a non-VIP account")
        self.assertEqual(why, OLD_NOTE)
        pick, _ = tracker.select_candidate(ROW, torrents(vip_only), vip=True, adopt_snatched=True)
        self.assertEqual(pick.tid, "1001", "...and not for a VIP one")

    def test_an_unsnatched_match_always_wins_over_a_snatched_one(self):
        found = torrents(butcher(1001, snatched=1), butcher(1002))
        pick, _ = tracker.select_candidate(ROW, found, adopt_snatched=True)
        self.assertEqual((pick.tid, pick.snatched), ("1002", False), "the old path: download the fresh one")

    def test_best_of_several_snatched_has_files_then_follows_the_tracker_order(self):
        found = torrents(butcher(1001, snatched=1, numfiles=0), butcher(1002, snatched=1),
                         butcher(1003, snatched=1))
        pick, _ = tracker.select_candidate(ROW, found, adopt_snatched=True)
        self.assertEqual(pick.tid, "1002")

    def test_no_results_and_no_title_match_are_unchanged(self):
        self.assertEqual(tracker.select_candidate(ROW, [], adopt_snatched=True), (None, "no results"))
        other = torrents(butcher(name="Other Book Entirely"))
        pick, why = tracker.select_candidate(ROW, other, adopt_snatched=True)
        self.assertIsNone(pick)
        self.assertNotIn("snatched", why)


if __name__ == "__main__":
    unittest.main()
