"""2026-12-27-core-5: a malformed .torrent must not reach the client, and an add that cannot be confirmed
is uncertain.

The tracker's check used to be ``body[:1] == b"d" and b"4:info" in body``, so a truncated download
passed it with an empty info hash. If the client then failed the add, the watcher asked
``digest and digest in progress`` with ``digest == ""``: ``present`` became ``""`` (not None), the
handoff read as a definite refusal, and a credit-free row was auto-retried - a second download of a
torrent the client may well have taken.
"""

import time
import unittest
from unittest import mock

from audiobind import qbit, tracker, watcher
from audiobind.clients.torrentfile import is_complete_torrent
from tests.test_tracker_client import TORRENT, client
from tests.test_watcher import FakeQbit, answer, entry
from tests.test_watcher_uncertain_handoff import UncertainHandoffCase

#: each starts with "d" and holds "4:info" - every one passed the old check
MALFORMED = {
    "truncated inside info": TORRENT[:70],
    "truncated after info": b"d4:infod4:name1:ae8:announce3:ab",
    "missing the outer end": TORRENT[:-1],
    "info is not a dictionary": b"d7:comment8:x4:infoxe",
    "info is a string": b"d4:info4:abcde",
    "no info key at all": b"d7:comment9:x 4:infoxe",
    "trailing junk": TORRENT + b"<html>",
    "two dictionaries": TORRENT + TORRENT,
    "non-string key": b"di1e4:infod4:name1:aee",
    "bad bencode": b"d4:infod4:name1:ae4:infoe",
}


class TestCompleteTorrent(unittest.TestCase):
    def test_a_complete_torrent_passes(self):
        for good in (TORRENT, b"d4:infod4:name1:aee", TORRENT + b"\r\n"):
            self.assertTrue(is_complete_torrent(good), good)
            self.assertTrue(tracker.looks_like_torrent(good), good)

    def test_every_malformed_body_is_refused(self):
        for why, body in MALFORMED.items():
            with self.subTest(why):
                self.assertIn(b"4:info", body)
                self.assertFalse(tracker.looks_like_torrent(body), why)

    def test_the_tracker_download_refuses_a_truncated_body(self):
        for why, body in MALFORMED.items():
            with self.subTest(why):
                mc, _, _ = client((200, {}, body))
                with self.assertRaises(tracker.TrackerError):
                    mc.download(1, False)
                self.assertGreater(mc.backoff.remaining(), 0)

    def test_deep_nesting_is_refused_not_raised(self):
        self.assertFalse(is_complete_torrent(b"d4:info" + b"l" * 5000 + b"e" * 5001))


class TimesOutOnAdd(FakeQbit):
    """Takes the login, then the add times out: it may or may not have the torrent now."""

    progress_asked = []

    def add_torrent(self, torrent, filename="x", category="audiobooks"):
        raise qbit.QbitError("qBittorrent timed out")

    def progress(self, hashes):
        TimesOutOnAdd.progress_asked.append(list(hashes))
        return {}


class TestWatcherHandoff(UncertainHandoffCase):
    def setUp(self):
        super().setUp()
        TimesOutOnAdd.progress_asked = []

    def run_with(self, qb_cls, body):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary", free=True)), (200, {}, body))
        with mock.patch.object(watcher, "make_qbit", lambda: qb_cls()), \
                mock.patch.object(watcher, "make_tracker", side_effect=AssertionError("client is preset")):
            return self.w.run_cycle(self.state, trigger="test")

    def test_a_truncated_torrent_never_reaches_the_client(self):
        added = []

        class Recording(FakeQbit):
            def add_torrent(self, torrent, filename="x", category="audiobooks"):
                added.append(torrent)
                return super().add_torrent(torrent, filename, category)

        self.run_with(Recording, MALFORMED["truncated inside info"])
        self.assertEqual(added, [], "a malformed body was handed to the download client")
        row = self.row()
        self.assertEqual(row["status"], "error")
        self.assertIn("did not return a .torrent", row["note"])

    def test_an_add_error_with_no_hash_is_uncertain_and_held(self):
        # defence in depth: should a hashless body ever get past the tracker's check, an add error leaves
        # nothing to ask the client about - that is "unknown", never "not there"
        with mock.patch.object(tracker, "looks_like_torrent", lambda body: True):
            self.run_with(TimesOutOnAdd, MALFORMED["info is not a dictionary"])
        row = self.row()
        self.assertEqual(row["status"], "error")
        self.assertIn("did not take it", row["note"])
        self.assertIn("not retried on its own", row["note"])
        self.assertEqual(self.review_flag(), 1)
        self.assertEqual(TimesOutOnAdd.progress_asked, [], "an empty hash is never looked up")
        self.age(hours=100)
        self.assertEqual(self.state.wishlist_parked_before(time.time(), 10), [])
        self.assertEqual(self.auto_retry_cycle()["auto_retried"], 0)
        self.assertEqual(self.row()["status"], "error")

    def test_an_add_error_with_a_hash_the_client_lacks_is_still_auto_retried(self):
        # unchanged: a credit-free torrent the client definitely does not have may be fetched again
        self.run_with(TimesOutOnAdd, TORRENT)
        self.assertEqual(TimesOutOnAdd.progress_asked, [[qbit.info_hash(TORRENT)]])
        self.assertEqual(self.review_flag(), 0)
        self.age()
        self.assertEqual(self.auto_retry_cycle()["auto_retried"], 1)


if __name__ == "__main__":
    unittest.main()
