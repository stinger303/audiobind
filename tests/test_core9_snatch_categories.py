"""2026-12-27-core-9: a recorded snatch counts toward the unsatisfied limit whatever its category.

Before the fix ``Watcher._budget`` read ``client.snatch_state(qbit_category())`` and counted only the
recorded hashes that listing returned. A torrent added under an earlier category setting, or adopted
from another category, was still seeding (its hash still recorded) yet vanished from the account
limit. The incomplete-download limit (``_holding``) is about the configured category and keeps it.

Each adapter is the real code over the conformance test's fake transport; only the socket is faked.
"""

import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import watcher
from audiobind.config import CONFIG
from audiobind.state import State

try:
    from test_client_conformance import (
        CATEGORY,
        DelugeHarness,
        QbitHarness,
        RTorrentHarness,
        TransmissionHarness,
    )
except ImportError:
    from tests.test_client_conformance import (
        CATEGORY,
        DelugeHarness,
        QbitHarness,
        RTorrentHarness,
        TransmissionHarness,
    )

OURS_HERE, OURS_ELSEWHERE, STRANGER = "1" * 40, "2" * 40, "3" * 40
OLD_CATEGORY = "mam-old"


class Core9Case:
    harness_class = None

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.h = self.harness_class()
        self.w = watcher.Watcher()
        self.patches = [
            mock.patch.object(watcher, "make_client", lambda: self.h.make()),
            mock.patch.object(watcher, "qbit_category", lambda: CATEGORY),
            mock.patch.object(watcher, "watch_max_incomplete", lambda: 1),
            mock.patch.object(CONFIG, "watch_max_unsatisfied", 2),
            mock.patch.object(watcher, "watch_max_unsatisfied", lambda: 2),
        ]
        for p in self.patches:
            p.start()
        # two recorded snatches: one in today's category, one added before the category setting changed
        for i, digest in enumerate((OURS_HERE, OURS_ELSEWHERE)):
            asin = f"B0CORE9{i:03d}"
            self.state.wishlist_add({"asin": asin, "title": f"Book {i}", "authors": ["A"]})
            self.state.wishlist_set_status(asin, "downloading", tracker_tid=str(700 + i), torrent_hash=digest)

    def tearDown(self):
        self.w.stop()
        for p in reversed(self.patches):
            p.stop()
        self.state.close()
        self.dir.cleanup()

    def test_a_recorded_snatch_in_another_category_is_still_unsatisfied(self):
        self.h.seed(OURS_HERE, 1.0, 0.5, CATEGORY)
        self.h.seed(OURS_ELSEWHERE, 1.0, 0.3, OLD_CATEGORY)
        self.h.seed(STRANGER, 0.2, 0.0, OLD_CATEGORY)  # not recorded: never counted, whatever its category
        budget = self.w._budget(self.state, {})
        self.assertFalse(budget.unknown)
        self.assertEqual(budget.unsatisfied, 2, "the snatch seeding under the old category was hidden")
        summary: dict = {}
        self.assertTrue(self.w._unsatisfied_hold(summary, budget))
        self.assertEqual(summary["held_unsatisfied"], 2)

    def test_a_satisfied_snatch_in_another_category_is_not_counted(self):
        self.h.seed(OURS_HERE, 1.0, 0.5, CATEGORY)
        self.h.seed(OURS_ELSEWHERE, 1.0, 1.0, OLD_CATEGORY)
        self.assertEqual(self.w._budget(self.state, {}).unsatisfied, 1)

    def test_the_incomplete_limit_still_reads_only_the_configured_category(self):
        self.h.seed(OURS_ELSEWHERE, 0.1, 0.0, OLD_CATEGORY)
        self.h.seed(STRANGER, 0.1, 0.0, "tv")
        self.assertFalse(self.w._holding({}), "torrents outside the category must not hold the cycle")
        self.h.seed(OURS_HERE, 0.1, 0.0, CATEGORY)
        summary: dict = {}
        self.assertTrue(self.w._holding(summary))
        self.assertEqual(summary["held"], 1)

    def test_snatch_state_none_lists_every_category_and_a_name_still_filters(self):
        self.h.seed(OURS_HERE, 0.5, 0.25, CATEGORY)
        self.h.seed(OURS_ELSEWHERE, 1.0, 2.0, OLD_CATEGORY)
        client = self.h.make()
        self.assertEqual(client.snatch_state(None), {OURS_HERE: (0.5, 0.25), OURS_ELSEWHERE: (1.0, 2.0)})
        self.assertEqual(client.snatch_state(CATEGORY), {OURS_HERE: (0.5, 0.25)})


class TestQbittorrent(Core9Case, unittest.TestCase):
    harness_class = QbitHarness

    def test_no_category_parameter_is_sent(self):
        """qBittorrent reads ``category=`` (empty) as "uncategorized", so None must omit the key."""
        client = self.h.make()
        client.logged_in = True
        with mock.patch.object(client, "_info", return_value=[]) as info:
            client.snatch_state(None)
        info.assert_called_once_with({})


class TestDeluge(Core9Case, unittest.TestCase):
    harness_class = DelugeHarness


class TestTransmission(Core9Case, unittest.TestCase):
    harness_class = TransmissionHarness


class TestRTorrent(Core9Case, unittest.TestCase):
    harness_class = RTorrentHarness


if __name__ == "__main__":
    unittest.main()
