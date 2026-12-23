"""0.26.7-dev26 AUTO-RETRY: a parked wishlist row (not_found / error) is put back to "wanted" by the
watcher once the tracker has had AUTO_RETRY_S to change, instead of waiting for a click.

``_one`` is stubbed in most tests so a re-queued row stays "wanted" and the assertion sees the re-queue
itself; ``test_requeued_row_is_searched_in_the_same_cycle`` runs the real search path.
"""

import time
import unittest
from unittest import mock

from audiobind import watcher
from audiobind.control import CONTROL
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
        # a trackable download (2026-12-22-core-15: one with no hash is held as an error instead)
        with self.state._lock, self.state._txn():
            self.state.connection.execute("UPDATE wishlist SET torrent_hash = ? WHERE asin = ?",
                                          ("a" * 40, "B000000002"))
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

    def test_cap_moves_at_most_the_maximum_oldest_first(self):
        self.assertEqual(watcher.AUTO_RETRY_MAX, 5)
        for n in range(1, 7):  # B..1 is the most recently checked, B..6 the longest parked
            self.park(f"B00000000{n}", age_h=24.5 + (n - 1) * 3)
        with self.assertLogs("audiobind", level="INFO") as logs:
            summary = self.cycle_without_search()
        self.assertEqual(summary["auto_retried"], watcher.AUTO_RETRY_MAX)
        moved = [n for n in range(1, 7) if self.row(f"B00000000{n}")["status"] == "wanted"]
        self.assertEqual(moved, [2, 3, 4, 5, 6])
        self.assertEqual(self.row("B000000001")["status"], "not_found", "the newest stays parked")
        per_row = [line for line in logs.output if "was not_found - auto-retry" in line]
        self.assertEqual(len(per_row), watcher.AUTO_RETRY_MAX, "one INFO line per row")
        self.assertTrue(all(line.startswith("INFO:") for line in per_row))
        self.assertTrue(any("5 auto-retried" in line for line in logs.output), "the cycle line counts them")
        self.fake_tracker()
        with mock.patch.object(watcher.Watcher, "_one", return_value="skipped"):
            again = self.cycle()  # the rest goes in the next cycle
        self.assertEqual(again["auto_retried"], 1)
        self.assertEqual(self.row("B000000001")["status"], "wanted")

    def test_dry_run_writes_nothing_and_reports_the_count(self):
        CONTROL.set_watcher_dry_run(True)
        self.park("B000000001", age_h=25, note="parked one")
        self.park("B000000002", status="error", age_h=30, note="parked two")
        self.park("B000000003", age_h=1, note="too recent")
        before = [dict(r) for r in self.state.wishlist_all()]
        with self.assertLogs("audiobind", level="INFO") as logs:
            summary = self.cycle_without_search()
        self.assertEqual((summary["would_auto_retry"], summary["auto_retried"]), (2, 0))
        self.assertEqual([dict(r) for r in self.state.wishlist_all()], before, "not one column changed")
        self.assertEqual(len([line for line in logs.output if "would auto-retry" in line]), 2)

    def test_dry_run_count_is_capped_too(self):
        CONTROL.set_watcher_dry_run(True)
        for n in range(1, 7):
            self.park(f"B00000000{n}", age_h=30)
        self.assertEqual(self.cycle_without_search()["would_auto_retry"], watcher.AUTO_RETRY_MAX)

    def moved_after_the_read(self, new_status):
        """A cycle in which the row changes between the watcher's read and its write."""
        real = self.state.wishlist_parked_before

        def read_then_change(*args):
            rows = real(*args)
            with self.state._lock, self.state._txn():
                self.state.connection.execute("UPDATE wishlist SET status = ? WHERE asin = 'B000000001'",
                                              (new_status,))
            return rows

        self.fake_tracker()
        with mock.patch.object(self.state, "wishlist_parked_before", side_effect=read_then_change), \
                mock.patch.object(watcher.Watcher, "_one", return_value="skipped"):
            return self.cycle()

    def test_a_row_that_moved_between_read_and_write_is_left_alone(self):
        for status in ("downloading", "in_library", "wanted"):
            with self.subTest(status):
                self.park("B000000001", age_h=25, misses=3, note="parked")
                summary = self.moved_after_the_read(status)
                row = self.row()
                self.assertEqual((row["status"], row["note"], row["misses"]), (status, "parked", 3))
                self.assertEqual(summary["auto_retried"], 0)
                self.state.wishlist_remove("B000000001")

    def test_requeued_row_is_searched_in_the_same_cycle(self):
        self.park("B000000001", age_h=25)
        self.fake_tracker(NOTHING, NOTHING)  # two ladder rungs
        summary = self.cycle()
        row = self.row()
        self.assertEqual((row["status"], row["misses"]), ("wanted", 1), row["note"])
        self.assertEqual(summary["searched"], 1)


if __name__ == "__main__":
    unittest.main()
