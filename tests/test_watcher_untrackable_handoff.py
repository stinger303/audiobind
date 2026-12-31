"""2026-12-22-core-15: a handoff the download client took without any usable info hash must not read
``downloading`` for ever.

The client's add answer and the .torrent itself may both fail to give a hash (``add_torrent`` returns
""). The row used to settle as ``downloading`` with an empty hash, and ``_mark_downloaded`` only looks
at rows that carry one - so it was never checked again. Now such a send settles as ``error`` with a
note that says why and what to do, held for owner review (the torrent is most likely in the client, so
auto-retry must not fetch it again). Rows already stored that way move the same way, but only after
the client has answered; a client failure moves nothing.
"""

import time
import unittest
from unittest import mock

from audiobind import qbit, tracker, watcher
from audiobind.clients.base import ClientError
from audiobind.state import WISHLIST_DOWNLOADING, WISHLIST_ERROR
from tests.test_watcher import FakeQbit, answer, entry
from tests.test_watcher_uncertain_handoff import UncertainHandoffCase

#: has no info dictionary. It passed the tracker's old ``"4:info" in body`` sniff; since 2026-12-27-core-5
#: the tracker refuses it, so these tests lift that check to reach the (now defence-only) untrackable path
HASHLESS = b"d7:comment8:x4:infoxe"


class HashlessQbit(FakeQbit):
    def add_torrent(self, torrent, filename="x", category="audiobooks"):
        self.added.append((torrent, filename, category))
        return ""


class LoginFails:
    def login(self):
        raise qbit.QbitError("connection refused")

    def logout(self):
        pass


class TestUntrackableSend(UncertainHandoffCase):
    def send(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, HASHLESS))
        with mock.patch.object(watcher, "make_qbit", lambda: HashlessQbit()), \
                mock.patch.object(watcher, "make_tracker", side_effect=AssertionError("client is preset")), \
                mock.patch.object(tracker, "looks_like_torrent", lambda body: True):
            return self.w.run_cycle(self.state, trigger="test")

    def test_the_fixture_has_no_hash(self):
        self.assertEqual(qbit.info_hash(HASHLESS), "")
        self.assertFalse(tracker.looks_like_torrent(HASHLESS), "the tracker no longer lets it through")

    def test_a_send_with_no_hash_is_an_error_held_for_review(self):
        summary = self.send()
        row = self.row()
        self.assertEqual(row["status"], WISHLIST_ERROR)
        self.assertEqual(row["torrent_hash"], "")
        self.assertIn("no info hash is known", row["note"])
        self.assertIn("#1001", row["note"])
        self.assertEqual(self.review_flag(), 1)
        self.assertEqual(summary["sent"], 1)
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(self.state.tracker_handoffs(), {})
        self.assertEqual(self.state.wedges_spent_since(0), 1, "the credit is counted once, not twice")

    def test_it_is_never_auto_retried_but_retry_clears_it(self):
        self.send()
        self.age(hours=100)
        self.assertEqual(self.state.wishlist_parked_before(time.time(), 10), [])
        self.assertTrue(self.state.wishlist_retry("B000000001"))
        self.assertEqual((self.row()["status"], self.review_flag()), ("wanted", 0))

    def test_a_send_with_a_hash_still_reads_downloading(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, HASHLESS))
        with mock.patch.object(tracker, "looks_like_torrent", lambda body: True):
            self.cycle()  # FakeQbit answers with a hash
        self.assertEqual((self.row()["status"], self.row()["torrent_hash"]), (WISHLIST_DOWNLOADING, "f" * 40))


class TestStoredHashlessRows(UncertainHandoffCase):
    def stored(self, asin="B000000001", digest=""):
        self.want(asin)
        self.state.wishlist_set_status(asin, WISHLIST_DOWNLOADING, torrent_hash=digest, tracker_tid="7",
                                       note="sent")

    def mark(self, client) -> dict:
        summary: dict = {}
        with mock.patch.object(watcher, "make_client", return_value=client):
            self.w._mark_downloaded(self.state, False, summary)
        return summary

    def test_a_hashless_row_moves_once_the_client_answers(self):
        self.stored()
        client = FakeQbit()
        self.assertEqual(self.mark(client)["untrackable"], 1)
        self.assertTrue(client.logged_in, "the client was actually reached")
        row = self.row()
        self.assertEqual(row["status"], WISHLIST_ERROR)
        self.assertIn("#7", row["note"])
        self.assertIn("no info hash is known", row["note"])
        self.assertEqual(self.review_flag(), 1)

    def test_a_client_failure_moves_nothing(self):
        self.stored()
        self.assertNotIn("untrackable", self.mark(LoginFails()))
        self.assertEqual(self.row()["status"], WISHLIST_DOWNLOADING)

    def test_a_failed_progress_read_moves_nothing(self):
        self.stored()
        self.stored("B000000002", "c" * 40)
        client = FakeQbit()
        with mock.patch.object(FakeQbit, "fail_progress", True):
            self.mark(client)
        self.assertEqual(self.row()["status"], WISHLIST_DOWNLOADING)

    def test_hashless_and_tracked_rows_side_by_side(self):
        self.stored()
        self.stored("B000000002", "c" * 40)
        with mock.patch.object(FakeQbit, "progress_map", {"c" * 40: 0.5}):
            summary = self.mark(FakeQbit())
        self.assertEqual((summary["untrackable"], summary["missing"]), (1, 0))
        self.assertEqual(self.row()["status"], WISHLIST_ERROR)
        self.assertEqual(self.row("B000000002")["status"], WISHLIST_DOWNLOADING)

    def test_no_downloading_rows_never_touches_the_client(self):
        self.want()
        with mock.patch.object(watcher, "make_client", side_effect=AssertionError("no client call")):
            self.assertEqual(self.w._mark_downloaded(self.state, False, {}), 0)

    def test_client_error_type_is_the_base(self):
        self.assertTrue(issubclass(qbit.QbitError, ClientError))


if __name__ == "__main__":
    unittest.main()
