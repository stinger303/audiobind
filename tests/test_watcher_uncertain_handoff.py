"""2026-12-20-core-5: a tracker handoff that ends without knowing whether a freeleech credit was spent.

Before the fix a download that timed out after the request left recorded no spend, parked the row as
"error", and auto-retry put it back to "wanted" 24 hours later - free to spend a second credit. Now the
possible spend is counted in the ledger and the row waits for an explicit Retry.
"""

import sqlite3
import time
import unittest
from unittest import mock

from audiobind import tracker, watcher
from audiobind.state import State
from tests.test_watcher import TORRENT, WatcherCase, answer, entry

HOUR = 3600.0


class UncertainHandoffCase(WatcherCase):
    def age(self, asin="B000000001", hours=25.0):
        with self.state._lock, self.state._txn():
            self.state.connection.execute(
                "UPDATE wishlist SET checked_at = ? WHERE asin = ?", (time.time() - hours * HOUR, asin)
            )

    def auto_retry_cycle(self):
        self.fake_tracker()
        with mock.patch.object(watcher.Watcher, "_one", return_value="skipped"):
            return self.cycle()

    def review_flag(self, asin="B000000001"):
        return self.state.connection.execute(
            "SELECT handoff_review FROM wishlist WHERE asin = ?", (asin,)).fetchone()[0]


class TestDownloadFailure(UncertainHandoffCase):
    def test_timeout_after_a_credit_request_is_counted_and_never_auto_retried(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), TimeoutError("timed out"))
        self.cycle()
        self.assertEqual(self.transport.calls[1][1], "https://tracker.example/download.php?tid=1001&fl")
        row = self.row()
        self.assertEqual(row["status"], "error")
        self.assertIn("a freeleech credit may have been spent", row["note"])
        self.assertIn("not retried on its own", row["note"])
        self.assertEqual(self.state.wedges_spent_since(time.time() - 60), 1, "the possible spend is counted")
        self.assertEqual(self.state.tracker_handoffs(), {})

        self.age(hours=100)
        self.assertEqual(self.state.wishlist_parked_before(time.time(), 10), [])
        summary = self.auto_retry_cycle()
        self.assertEqual(summary["auto_retried"], 0)
        self.assertEqual(self.row()["status"], "error")

    def test_an_error_answer_to_a_credit_request_is_held_too(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (500, {}, b""))
        self.cycle()
        self.assertEqual(self.row()["status"], "error")
        self.assertEqual(self.state.wedges_spent_since(0), 1)
        self.assertEqual(self.review_flag(), 1)

    def test_explicit_retry_resolves_the_hold(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), TimeoutError("timed out"))
        self.cycle()
        self.assertTrue(self.state.wishlist_retry("B000000001"))
        self.assertEqual((self.row()["status"], self.review_flag()), ("wanted", 0))
        self.assertEqual(self.state.wedges_spent_since(0), 1, "a counted credit is never refunded")

    def test_redownload_resolves_the_hold(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), TimeoutError("timed out"))
        self.cycle()
        self.assertEqual(self.state.wishlist_redownload("B000000001")[0], "retried")
        self.assertEqual(self.review_flag(), 0)

    def test_a_request_that_never_left_spends_nothing_and_may_be_auto_retried(self):
        self.want()
        client = self.fake_tracker(answer(entry(1001, "Project Hail Mary")))
        with mock.patch.object(client, "download", side_effect=tracker.TrackerError("refused locally")):
            self.cycle()
        row = self.row()
        self.assertEqual(row["status"], "error")
        self.assertIn("never sent", row["note"])
        self.assertEqual(self.state.wedges_spent_since(0), 0)
        self.age()
        self.assertEqual(self.auto_retry_cycle()["auto_retried"], 1)
        self.assertEqual(self.row()["status"], "wanted")

    def test_a_failed_download_that_asked_for_no_credit_is_still_auto_retried(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary", free=True)), TimeoutError("timed out"))
        self.cycle()
        self.assertEqual(self.transport.calls[1][1], "https://tracker.example/download.php?tid=1001")
        self.assertEqual(self.row()["status"], "error")
        self.assertEqual(self.state.wedges_spent_since(0), 0)
        self.age()
        self.assertEqual(self.auto_retry_cycle()["auto_retried"], 1)


class TestInterruptedHandoff(UncertainHandoffCase):
    def test_crash_during_a_credit_download_is_counted_and_held(self):
        self.want()
        client = self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        real = client.download

        def crash(*args):
            real(*args)
            raise SystemExit("power lost during download")

        with mock.patch.object(client, "download", side_effect=crash):
            with self.assertRaises(SystemExit):
                self.cycle()
        self.auto_retry_cycle()  # restart: the handoff is reconciled first
        row = self.row()
        self.assertEqual(row["status"], "error")
        self.assertIn("needs owner review", row["note"])
        self.assertIn("counted as spent", row["note"])
        self.assertEqual(self.state.wedges_spent_since(0), 1)
        self.age(hours=100)
        self.assertEqual(self.auto_retry_cycle()["auto_retried"], 0)
        self.assertEqual(self.row()["status"], "error")

    def test_add_with_an_unconfirmable_client_is_held(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        with mock.patch.object(watcher, "make_qbit", lambda: _AddFailsProgressFails()), \
                mock.patch.object(watcher, "make_tracker", side_effect=AssertionError("client is preset")):
            self.w.run_cycle(self.state, trigger="test")
        self.assertEqual(self.row()["status"], "error")
        self.assertEqual(self.state.wedges_spent_since(0), 1)
        self.assertEqual(self.review_flag(), 1)


class TestRejectedAfterSpend(UncertainHandoffCase):
    """2026-12-22-core-7: the tracker download succeeded with a credit, then the client definitively
    refused the add. The credit was recorded but the row went back to "wanted" on the next auto-retry,
    free to spend a second one."""

    def test_a_definite_client_refusal_after_a_credit_download_is_held(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        self.cycle(fail_add=True)
        row = self.row()
        self.assertEqual(row["status"], "error")
        self.assertIn("did not take it", row["note"])
        self.assertIn("not retried on its own", row["note"])
        self.assertEqual(self.state.wedges_spent_since(0), 1, "the spend is counted once")
        self.assertEqual(self.review_flag(), 1)
        self.age(hours=100)
        self.assertEqual(self.state.wishlist_parked_before(time.time(), 10), [])
        self.assertEqual(self.auto_retry_cycle()["auto_retried"], 0)
        self.assertEqual(self.row()["status"], "error")
        self.assertTrue(self.state.wishlist_retry("B000000001"), "an explicit Retry still works")
        self.assertEqual((self.row()["status"], self.review_flag()), ("wanted", 0))

    def test_a_client_refusal_of_a_free_torrent_is_still_auto_retried(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary", free=True)), (200, {}, TORRENT))
        self.cycle(fail_add=True)
        row = self.row()
        self.assertEqual(row["status"], "error")
        self.assertNotIn("not retried on its own", row["note"])
        self.assertEqual(self.state.wedges_spent_since(0), 0)
        self.assertEqual(self.review_flag(), 0)
        self.age()
        self.assertEqual(self.auto_retry_cycle()["auto_retried"], 1)
        self.assertEqual(self.row()["status"], "wanted")


class TestMigration(unittest.TestCase):
    def test_rows_parked_by_an_uncertain_handoff_before_the_column_are_held(self):
        import pathlib
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            state = State(pathlib.Path(tmp))
            for asin, note in (("B000000001", "Download failed. Review before retrying: a freeleech credit "
                                              "may have been spent."),
                               ("B000000002", "Tracker torrent #7 needs owner review before retrying: x."),
                               ("B000000003", "the tracker answered HTTP 500")):
                state.wishlist_add({"asin": asin, "title": asin, "authors": ["A"]})
                with state._lock, state._txn():
                    state.connection.execute("UPDATE wishlist SET status = 'error', note = ?, checked_at = 1 "
                                             "WHERE asin = ?", (note, asin))
            state.close()
            conn = sqlite3.connect(pathlib.Path(tmp) / "audiobind.db")
            conn.execute("ALTER TABLE wishlist DROP COLUMN handoff_review")
            conn.commit()
            conn.close()
            state = State(pathlib.Path(tmp))
            try:
                listed = [r["asin"] for r in state.wishlist_parked_before(time.time(), 10)]
                self.assertEqual(listed, ["B000000003"])
            finally:
                state.close()


class _AddFailsProgressFails:
    """A download client that takes the login, refuses the add, and cannot answer whether it has it."""

    def __init__(self):
        from tests.test_watcher import FakeQbit
        self._q = FakeQbit()

    def __getattr__(self, name):
        return getattr(self._q, name)

    def add_torrent(self, *args, **kwargs):
        from audiobind import qbit
        raise qbit.QbitError("connection reset")

    def progress(self, hashes):
        from audiobind import qbit
        raise qbit.QbitError("connection refused")


if __name__ == "__main__":
    unittest.main()
