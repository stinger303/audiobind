"""2026-12-25-ux-11: the freeleech credit cap is a rolling 24 hours, not a midnight reset. A full window
says when the next credit frees up, and a reserve that takes the whole cap says nothing is ever spent.

Same fakes as test_watcher_budget.py. No network.
"""

import time
import unittest
from unittest import mock

from audiobind import watcher, web
from audiobind.config import CONFIG
from tests.test_watcher import TORRENT, answer, entry
from tests.test_watcher_budget import DAY, BudgetCase


class TestNextCreditAt(unittest.TestCase):
    def test_the_oldest_spend_over_the_cap_sets_the_time(self):
        now = 1_000_000.0
        spends = [now - DAY + 100, now - DAY + 200, now - 10]
        self.assertEqual(watcher.next_credit_at(spends, 3, now), now + 100, "full: the oldest frees one")
        self.assertEqual(watcher.next_credit_at(spends, 2, now), now + 200, "one over: the second oldest")
        self.assertIsNone(watcher.next_credit_at(spends, 4, now), "room left: one can be spent now")

    def test_spends_outside_the_window_do_not_count(self):
        now = 1_000_000.0
        self.assertIsNone(watcher.next_credit_at([now - DAY - 1, now - DAY - 500], 1, now))
        self.assertEqual(watcher.next_credit_at([now - DAY - 1, now - 60], 1, now), now - 60 + DAY)

    def test_no_cap_or_a_reserve_that_takes_it_all_never_frees(self):
        self.assertIsNone(watcher.next_credit_at([time.time()], None))
        self.assertIsNone(watcher.next_credit_at([time.time()], 0))


class TestCreditWindowNotes(BudgetCase):
    def test_full_day_cap_names_the_rolling_window_and_the_next_time(self):
        self.set_budget(wedge_per_day=2)
        first = time.time() - 3 * 3600
        self.spent(1, at=first)
        self.state.mark_wedge_spent("990", time.time() - 60)
        self.want("B000000009", title="Project Hail Mary")
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")))
        summary = self.cycle()
        self.assertEqual(summary["skipped_budget"], 1)
        note = self.row("B000000009")["note"]
        self.assertIn("2 freeleech credits spent in the last 24 hours, the cap for any rolling 24 hours",
                      note)
        self.assertIn(f"the next can be spent after {watcher._stamp(first + DAY)}", note)

    def test_reserve_floor_names_the_next_time(self):
        self.set_budget(wedge_reserve=1, wedge_per_day=3)
        first = time.time() - 5 * 3600
        self.spent(2, at=first)
        self.want("B000000009", title="Project Hail Mary")
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")))
        self.cycle()
        note = self.row("B000000009")["note"]
        self.assertIn("keeping 1 freeleech credit in reserve: 2 of the 3 allowed in any rolling 24 hours "
                      "spent", note)
        self.assertIn(f"the next can be spent after {watcher._stamp(first + DAY)}", note)

    def test_a_spend_this_cycle_sets_the_next_time(self):
        self.set_budget(wedge_per_day=1)  # no per-cycle cap
        self.want("B000000001", title="Project Hail Mary")
        self.want("B000000002", title="Artemis")
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT),
                          answer(entry(1002, "Artemis")))
        before = time.time()
        summary = self.cycle()
        self.assertEqual((summary["sent"], summary["skipped_budget"]), (1, 1))
        note = self.row("B000000002")["note"]
        self.assertIn("the next can be spent after", note)
        stamp = note.rsplit("the next can be spent after ", 1)[1][:16]
        self.assertIn(stamp, {watcher._stamp(before + DAY), watcher._stamp(time.time() + DAY)})

    def test_reserve_at_the_cap_says_nothing_is_ever_spent(self):
        self.set_budget(wedge_reserve=3, wedge_per_day=3)
        self.want("B000000009", title="Project Hail Mary")
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")))
        summary = self.cycle()
        self.assertEqual((summary["skipped_budget"], self.downloads()), (1, []))
        note = self.row("B000000009")["note"]
        self.assertIn("keeping 3 freeleech credits in reserve, the whole cap of 3 per rolling 24 hours, "
                      "so no credit is ever spent", note)
        self.assertNotIn("next can be spent", note)


class TestWedgeStatusAndBar(BudgetCase):
    def status(self):
        w = watcher.Watcher.wedge_status(self.state)
        w["can_spend"] = True  # the bar only shows the budget once a freeleech parameter is set
        return w

    def test_full_window_with_reserve_shows_the_next_credit(self):
        self.set_budget(wedge_reserve=1, wedge_per_day=3)
        first = time.time() - 2 * 3600
        self.spent(1, at=first)
        self.state.mark_wedge_spent("991", time.time() - 600)
        w = self.status()
        self.assertEqual((w["spent_day"], w["spendable"], w["reserve_blocks"]), (2, 0, False))
        self.assertAlmostEqual(w["next_at"], first + DAY, places=3)
        text = web._wedge_sentence(w)
        self.assertIn("2 spent in the last 24 hours (a rolling window, not a midnight reset)", text)
        self.assertIn("0 of 3 can be spent now (1 kept in reserve); next credit in 21h", text)
        self.assertIn(time.strftime("%H:%M", time.localtime(first + DAY)), text)
        self.assertNotIn("today", text)

    def test_room_left_shows_no_next_time(self):
        self.set_budget(wedge_reserve=1, wedge_per_day=3)
        self.spent(1)
        w = self.status()
        self.assertEqual((w["spendable"], w["next_at"]), (1, None))
        self.assertTrue(web._wedge_sentence(w).endswith(", 1 of 3 can be spent now (1 kept in reserve)."))

    def test_reserve_that_takes_the_cap_says_none_is_ever_spent(self):
        self.set_budget(wedge_reserve=3, wedge_per_day=2)
        w = self.status()
        self.assertEqual((w["spendable"], w["next_at"], w["reserve_blocks"]), (0, None, True))
        text = web._wedge_sentence(w)
        self.assertIn("the reserve of 3 takes the whole cap of 2, so none is ever spent", text)
        self.assertNotIn("next credit", text)

    def test_no_daily_cap_switches_the_reserve_off(self):
        self.set_budget(wedge_reserve=1, wedge_per_day=0)
        self.spent(4)
        w = self.status()
        self.assertEqual((w["spendable"], w["next_at"], w["reserve_blocks"]), (None, None, False))
        self.assertTrue(web._wedge_sentence(w).endswith(", no daily cap, so no reserve is kept."))

    def test_no_freeleech_parameter_is_unchanged(self):
        with mock.patch.object(CONFIG, "wedge_per_day", 3):
            self.assertEqual(web._wedge_sentence({"can_spend": False}),
                             "No freeleech parameter set, so no credits are ever spent.")


if __name__ == "__main__":
    unittest.main()
