"""0.26.7-dev26 AUTO-RETRY: a parked wishlist row (not_found / error) is put back to "wanted" by the
watcher once the tracker has had AUTO_RETRY_S to change, instead of waiting for a click.

``_one`` is stubbed in most tests so a re-queued row stays "wanted" and the assertion sees the re-queue
itself; ``test_requeued_row_is_searched_in_the_same_cycle`` runs the real search path.
"""

import time
import unittest
from unittest import mock

from audiobind import watcher
from tests.test_watcher import NOTHING, WatcherCase

HOUR = 3600.0


class AutoRetryCase(WatcherCase):
    def park(self, asin, status="not_found", age_h=25.0, misses=3, note="parked"):
        """A row of ``status`` whose last check was ``age_h`` hours ago (set straight in the table)."""
        self.want(asin=asin, title=f"Book {asin}")
        with self.state._lock, self.state._txn():
            self.state.connection.execute(
                "UPDATE wishlist SET status = ?, checked_at = ?, misses = ?, note = ? WHERE asin = ?",
                (status, time.time() - age_h * HOUR, misses, note, asin),
            )

    def cycle_without_search(self):
        self.fake_tracker()
        with mock.patch.object(watcher.Watcher, "_one", return_value="skipped"):
            return self.cycle()


class TestAutoRetry(AutoRetryCase):
    def test_not_found_row_checked_25h_ago_is_requeued(self):
        self.park("B000000001", age_h=25)
        self.cycle_without_search()
        row = self.row()
        self.assertEqual((row["status"], row["misses"]), ("wanted", 0))
        self.assertIn("auto-retry", row["note"])
        self.assertIn("24h", row["note"])

    def test_row_checked_1h_ago_is_untouched(self):
        self.park("B000000001", age_h=1, note="parked 1h ago")
        self.cycle_without_search()
        row = self.row()
        self.assertEqual((row["status"], row["misses"], row["note"]), ("not_found", 3, "parked 1h ago"))

    def test_boundary_just_under_and_just_over(self):
        margin = 120 / HOUR
        self.park("B000000001", age_h=watcher.AUTO_RETRY_S / HOUR - margin)
        self.park("B000000002", age_h=watcher.AUTO_RETRY_S / HOUR + margin)
        self.cycle_without_search()
        self.assertEqual(self.row("B000000001")["status"], "not_found")
        self.assertEqual(self.row("B000000002")["status"], "wanted")

    def test_error_rows_behave_the_same(self):
        self.park("B000000001", status="error", age_h=25)
        self.park("B000000002", status="error", age_h=2)
        self.cycle_without_search()
        self.assertEqual((self.row("B000000001")["status"], self.row("B000000001")["misses"]), ("wanted", 0))
        self.assertIn("auto-retry", self.row("B000000001")["note"])
        self.assertEqual(self.row("B000000002")["status"], "error")

    def test_rows_past_searching_never_move(self):
        # (the cycle's library match removes an "in_library" row outright - old behaviour - so that
        # status is covered at the query, below)
        for n, status in enumerate(("downloaded", "downloading", "wanted"), 1):
            self.park(f"B00000000{n}", status=status, age_h=100, note=f"was {status}")
        self.cycle_without_search()
        for n, status in enumerate(("downloaded", "downloading", "wanted"), 1):
            row = self.row(f"B00000000{n}")
            self.assertEqual((row["status"], row["note"]), (status, f"was {status}"))

    def test_the_query_lists_only_parked_rows(self):
        statuses = ("downloaded", "downloading", "in_library", "wanted", "not_found", "error")
        for n, status in enumerate(statuses, 1):
            self.park(f"B00000000{n}", status=status, age_h=100)
        listed = {r["asin"]: r["status"] for r in self.state.wishlist_parked_before(time.time(), 10)}
        self.assertEqual(listed, {"B000000005": "not_found", "B000000006": "error"})

    def test_requeued_row_is_searched_in_the_same_cycle(self):
        self.park("B000000001", age_h=25)
        self.fake_tracker(NOTHING, NOTHING)  # two ladder rungs
        summary = self.cycle()
        row = self.row()
        self.assertEqual((row["status"], row["misses"]), ("wanted", 1), row["note"])
        self.assertEqual(summary["searched"], 1)


if __name__ == "__main__":
    unittest.main()
