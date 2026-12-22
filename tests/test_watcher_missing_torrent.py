"""2026-12-20-core-14: a torrent removed from the download client must not leave its wishlist row
``downloading`` for ever.

``_mark_downloaded`` read ``progress.get(digest)`` and only acted on ``done >= DONE_PROGRESS``: a hash the
client did not list (``None``) was skipped silently on every cycle. Now a successful read that does not
list the hash is remembered, and the next successful read that still does not list it moves the row to
``error`` with a note naming the hash. A failed read never counts, and a read that lists it again
forgets the first sighting.
"""

import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import watcher
from audiobind.clients.base import ClientError
from audiobind.state import WISHLIST_DOWNLOADING, WISHLIST_ERROR, WISHLIST_WANTED, State

ASIN = "B002V8DH36"
OTHER = "B00BIKAVHS"
HASH = "a" * 40
HASH2 = "b" * 40


class Client:
    """A download client with no ``places``: ``answer`` is the progress it lists, or a ClientError."""

    def __init__(self, answer):
        self.answer = answer

    def progress(self, hashes):
        if isinstance(self.answer, Exception):
            raise self.answer
        return {h: self.answer[h] for h in hashes if h in self.answer}

    def logout(self):
        pass


class TestMissingTorrent(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.watcher = watcher.Watcher()

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def downloading(self, asin=ASIN, digest=HASH):
        self.state.wishlist_add({"asin": asin, "title": "World War Z", "authors": ["Max Brooks"]})
        self.state.wishlist_set_status(asin, WISHLIST_DOWNLOADING, torrent_hash=digest, note="sent")

    def cycle(self, answer) -> dict:
        summary: dict = {}
        with mock.patch.object(watcher, "make_client", return_value=Client(answer)):
            self.watcher._mark_downloaded(self.state, False, summary)
        return summary

    def test_a_torrent_gone_from_the_client_on_two_reads_becomes_an_error(self):
        self.downloading()
        self.assertEqual(self.cycle({})["missing"], 0)
        row = self.state.wishlist_get(ASIN)
        self.assertEqual((row["status"], row["note"]), (WISHLIST_DOWNLOADING, "sent"))
        self.assertEqual(self.cycle({})["missing"], 1)
        row = self.state.wishlist_get(ASIN)
        self.assertEqual(row["status"], WISHLIST_ERROR)
        self.assertIn(HASH, row["note"])
        self.assertIn("no longer in", row["note"])
        self.assertGreater(float(row["checked_at"] or 0), 0)
        # an ordinary error row: Retry puts it back to wanted
        self.assertTrue(self.state.wishlist_set_status(ASIN, WISHLIST_WANTED, expect=WISHLIST_ERROR))

    def test_a_torrent_listed_again_forgets_the_first_miss(self):
        self.downloading()
        self.cycle({})
        self.cycle({HASH: 0.4})
        self.cycle({})
        self.assertEqual(self.state.wishlist_get(ASIN)["status"], WISHLIST_DOWNLOADING)

    def test_a_failed_read_never_marks_anything_missing(self):
        self.downloading()
        for _ in range(3):
            self.assertNotIn("missing", self.cycle(ClientError("connection refused")))
        self.assertEqual(self.state.wishlist_get(ASIN)["status"], WISHLIST_DOWNLOADING)
        self.assertEqual(self.watcher._missing_seen, {})

    def test_only_the_missing_row_moves(self):
        self.downloading()
        self.downloading(OTHER, HASH2)
        self.cycle({HASH2: 0.5})
        self.assertEqual(self.cycle({HASH2: 0.6})["missing"], 1)
        self.assertEqual(self.state.wishlist_get(ASIN)["status"], WISHLIST_ERROR)
        self.assertEqual(self.state.wishlist_get(OTHER)["status"], WISHLIST_DOWNLOADING)

    def test_a_row_that_moved_on_between_reads_is_forgotten(self):
        self.downloading()
        self.cycle({})
        self.state.wishlist_set_status(ASIN, WISHLIST_ERROR, expect=WISHLIST_DOWNLOADING, note="clicked")
        self.cycle({})  # no downloading row left: the first miss is forgotten
        self.state.wishlist_set_status(ASIN, WISHLIST_WANTED, expect=WISHLIST_ERROR)
        self.state.wishlist_set_status(ASIN, WISHLIST_DOWNLOADING, torrent_hash=HASH, note="sent again")
        self.cycle({})
        self.assertEqual(self.state.wishlist_get(ASIN)["status"], WISHLIST_DOWNLOADING)

    def test_a_finished_torrent_still_becomes_downloaded(self):
        self.downloading()
        self.cycle({})
        summary: dict = {}
        with mock.patch.object(watcher, "make_client", return_value=Client({HASH: 1.0})), \
                mock.patch.object(watcher.Watcher, "_ask_for_scan"):
            self.assertEqual(self.watcher._mark_downloaded(self.state, False, summary), 1)
        self.assertEqual(summary["missing"], 0)


if __name__ == "__main__":
    unittest.main()
