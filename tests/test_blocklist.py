"""Offline per-book release rejection through search, download holds and the wishlist."""

import unittest
from unittest.mock import patch

from audiobind import provenance, tracker, watcher, web
from tests.live import LiveServerCase
from tests.test_watcher import TORRENT, WatcherCase, entry
from tests.test_wishlist_held import WWZ, Case

ASIN = "B000000001"
TITLE = "Project Hail Mary"


class Releases(WatcherCase):
    def test_keys_and_scope(self):
        s = self.state
        self.assertFalse(s.block_release(ASIN))
        self.assertTrue(s.block_release(ASIN, "7", "ABC"))
        self.assertFalse(s.block_release(ASIN, "7"))
        self.assertTrue(s.release_blocked(ASIN, "7"))
        self.assertTrue(s.release_blocked(ASIN, torrent_hash="abc"))
        self.assertFalse(s.release_blocked(WWZ, "7", "abc"))
        self.assertTrue(s.block_release(WWZ, torrent_hash="DEF"))
        self.assertEqual(len(s.all_blocked_releases()), 2)
        self.assertTrue(s.unblock_release(WWZ, "hash:def"))
        self.assertTrue(s.unblock_release(ASIN, "tid:7"))
        self.assertFalse(s.unblock_release(ASIN, "tid:7"))

    def test_replace_in_rank_order(self):
        items = [{"tid": str(i)} for i in range(18, 0, -1)]
        self.state.wishlist_candidates_put(ASIN, items)
        self.assertEqual(self.state.wishlist_candidates(ASIN), items[:12])
        self.state.wishlist_candidates_put(ASIN, items[-2:])
        self.assertEqual(self.state.wishlist_candidates(ASIN), items[-2:])

    def test_skip_before_adoption(self):
        first, second = tracker.parse_search({"data": [entry(1, TITLE), entry(2, TITLE)]})
        row = {"title": TITLE}
        self.assertIs(tracker.select_candidate(row, [first, second], blocked={"1"})[0], second)
        first.snatched = True
        first.raw["info_hash"] = "ABC"
        for tokens in ({"1"}, {"hash:abc"}, {"abc"}):
            pick, why = tracker.select_candidate(row, [first], adopt_snatched=True, blocked=tokens)
            self.assertIsNone(pick)
            self.assertIn("1 rejected release(s) skipped", why)

    def test_search(self):
        self.want()
        self.state.block_release(ASIN, "1")
        client = self.fake_tracker((200, {}, TORRENT))
        hits = tracker.parse_search({"data": [entry(1, TITLE), entry(2, TITLE, free=True)]})
        with patch.object(client, "search", return_value=hits[:1]):
            self.cycle()
        self.assertIn("rejected release", self.row()["note"])
        self.assertEqual(self.state.wishlist_candidates(ASIN)[0]["tid"], "1")
        with patch.object(client, "search", return_value=hits):
            self.cycle()
        self.assertEqual(self.row()["tracker_tid"], "2")
        self.assertEqual(self.state.wishlist_candidates(ASIN)[0]["tid"], "2")


class Held(Case):
    def test_cut_down(self):
        self.downloaded()
        note = provenance.abridged_hold_note(dict(from_asin=WWZ, from_hours=12, file_hours=5))
        self.unit(status="held", output="", note=note)
        watcher.resolve_library(self.state)
        block, = self.state.blocked_releases(WWZ)
        self.assertEqual(block["source"], "held_edition")
        self.assertEqual(block["torrent_hash"], "a" * 40)
        self.assertIn("rejected list", self.state.wishlist_get(WWZ)["note"])
        self.state.unblock_release(WWZ, block["release_key"])
        watcher.resolve_library(self.state)
        self.assertFalse(self.state.blocked_releases(WWZ))


class Routes(LiveServerCase):
    def test_actions(self):
        self.state.wishlist_add(dict(asin=ASIN, title=TITLE))
        self.state.wishlist_candidates_put(ASIN, [dict(tid="1", name="<book>", size="123 MB")])
        html = web._wishlist_row_html(self.state.wishlist_get(ASIN), self.state)
        self.assertIn(">Reject</button>", html)
        self.assertIn("&lt;book&gt;", html)
        status, body = self.request("/api/wishlist/reject", dict(asin=ASIN, tid="1"))
        self.assertEqual(status, 200)
        self.assertIn(">Unblock</button>", body["html"])
        self.assertTrue(self.state.release_blocked(ASIN, "1"))
        status, body = self.request("/api/wishlist/unblock", dict(asin=ASIN, key="tid:1"))
        self.assertEqual(status, 200)
        self.assertIn(">Reject</button>", body["html"])
        self.assertFalse(self.state.release_blocked(ASIN, "1"))


if __name__ == "__main__":
    unittest.main()
