"""0.26.7-dev25 SEARCH-STRATEGY 3: corroborated acceptance - evidence, not a lower bar.

A candidate may be taken with ``title >= 0.78`` only when ALL of these hold:
  * the row has an author and the torrent credits one at AUTHOR_MATCH (0.90);
  * the torrent's runtime is known and within ``max_runtime_delta`` of the row's ``hours``;
  * it passed wrong_product, the audio check and the membership check (it goes through the same
    gates a 0.90 title does; the corroboration only replaces the title bar).
``title >= 0.90`` stays sufficient on its own. The acceptance note names the evidence used.
"""

import unittest

from audiobind import tracker

try:
    from test_watcher import TORRENT, WatcherCase, answer, entry
except ImportError:  # run from the repo root
    from tests.test_watcher import TORRENT, WatcherCase, answer, entry

AUTHOR = "Andy Weir"
#: sim("Missing", "The Missing") = 7/9 = 0.778, which every note prints as 0.78
ROW = {"title": "Missing", "authors": [AUTHOR], "hours": 12.2, "hours_source": "catalog"}


def torrents(*entries):
    return tracker.parse_search({"data": list(entries)})


def book(name="The Missing", tid=1001, author=AUTHOR, duration="12:06:00", **kw):
    row = entry(tid, name, author=author, **kw)
    if duration is not None:
        row["duration"] = duration
    return row


def pick(row, *entries, **kw):
    return tracker.select_candidate(row, torrents(*entries), **kw)


class TestTorrentRuntime(unittest.TestCase):
    def hours(self, value):
        return torrents(book(duration=value))[0].hours

    def test_forms_that_say_their_unit(self):
        self.assertAlmostEqual(self.hours("12:06:00"), 12.1, places=2)
        self.assertAlmostEqual(self.hours("12:06"), 12.1, places=2)
        self.assertAlmostEqual(self.hours("12h 6m"), 12.1, places=2)
        self.assertAlmostEqual(self.hours("12 hrs 6 mins"), 12.1, places=2)
        self.assertAlmostEqual(self.hours("12.5 hours"), 12.5, places=2)
        self.assertAlmostEqual(self.hours("90 minutes"), 1.5, places=2)

    def test_a_bare_number_or_junk_is_unknown_never_a_guess(self):
        for value in (None, "", "0", 43560, "43560", "long", "abc:def", "0:00:00", {}, []):
            self.assertEqual(self.hours(value), 0.0, value)

    def test_other_field_names_are_read(self):
        for key in ("runtime", "duration", "playtime", "length"):
            row = entry(1, "X")
            row[key] = "2:00:00"
            self.assertEqual(torrents(row)[0].hours, 2.0, key)


class TestCorroboratedAcceptance(unittest.TestCase):
    def test_the_missing_shape_is_accepted_and_the_note_names_the_evidence(self):
        self.assertEqual(round(tracker.title_score("Missing", "The Missing"), 2), 0.78)
        chosen, why = pick(ROW, book())
        self.assertIsNotNone(chosen, why)
        self.assertEqual(chosen.tid, "1001")
        self.assertIn("title 0.78 + author exact + runtime 12.1h vs 12.2h", why)

    def test_the_same_title_without_the_evidence_is_rejected_in_the_closest_was_shape(self):
        cases = {
            "wrong author": (ROW, book(author="Someone Else")),
            "no author on the row": ({**ROW, "authors": []}, book()),
            "no runtime on the torrent": (ROW, book(duration=None)),
            "no hours on the row": ({**ROW, "hours": 0}, book()),
            "runtime outside tolerance": (ROW, book(duration="20:00:00")),
            "runtime far too short": (ROW, book(duration="2:00:00")),
        }
        for label, (row, found) in cases.items():
            chosen, why = pick(row, found)
            self.assertIsNone(chosen, label)
            self.assertEqual(why, "closest was 'The Missing' (0.78, needs 0.90)", label)

    def test_author_must_clear_author_match_not_merely_exist(self):
        self.assertAlmostEqual(tracker.sim(AUTHOR, "A. Weir"), 0.8)  # an initial is not 0.90
        chosen, why = pick(ROW, book(author="A. Weir"))
        self.assertIsNone(chosen)
        self.assertIn("closest was", why)

    def test_a_title_below_the_corroborated_floor_is_never_helped_by_evidence(self):
        row = {"title": "Missing", "authors": [AUTHOR], "hours": 12.2}
        found = book(name="The Missing Link Of Everything")
        self.assertLess(round(tracker.title_score("Missing", found["name"]), 2), 0.78)
        chosen, why = pick(row, found)
        self.assertIsNone(chosen)
        self.assertIn("closest was", why)

    def test_a_title_of_0_90_still_passes_with_no_runtime_anywhere(self):
        chosen, why = pick({"title": "Project Hail Mary", "authors": [AUTHOR]},
                           book(name="Project Hail Mary", duration=None))
        self.assertIsNotNone(chosen, why)
        self.assertNotIn("runtime", why)
        self.assertIn("title 1.00", why)

    def test_a_confident_title_never_reports_corroboration(self):
        _, why = pick({**ROW, "title": "The Missing"}, book())
        self.assertNotIn("author exact", why)
        self.assertNotIn("runtime", why)

    def test_wrong_product_still_wins_over_the_corroborated_rule(self):
        for name in ("The Missing (Abridged)", "The Missing (Summary)", "The Missing (Full Cast)"):
            chosen, why = pick(ROW, book(name=name))
            self.assertIsNone(chosen, name)
            self.assertIn("rejected", why, name)

    def test_not_audio_is_still_skipped(self):
        ebook = book(filetype="epub")
        ebook["catname"] = "E-Books - Fiction"
        chosen, why = pick(ROW, ebook)
        self.assertIsNone(chosen)
        self.assertNotIn("runtime", why)

    def test_a_membership_tier_the_account_lacks_still_skips_it(self):
        restricted = book()
        restricted["vip"] = 1
        chosen, why = pick(ROW, restricted, vip=False)
        self.assertIsNone(chosen)
        self.assertIn("membership tier", why)
        chosen, why = pick(ROW, restricted, vip=True)
        self.assertIsNotNone(chosen, why)
        self.assertIn("runtime 12.1h vs 12.2h", why)

    def test_a_plain_title_match_outranks_a_corroborated_one(self):
        plain = book(name="Missing", tid=2002, duration=None, numfiles=0)
        corroborated = book(tid=1001, numfiles=5)
        chosen, why = pick(ROW, corroborated, plain)
        self.assertEqual(chosen.tid, "2002", why)
        self.assertNotIn("runtime", why)

    def test_an_already_snatched_corroborated_match_is_adopted_like_any_other(self):
        chosen, why = pick(ROW, book(snatched=1), adopt_snatched=True)
        self.assertIsNotNone(chosen, why)
        self.assertTrue(chosen.snatched)

    def test_constants_are_untouched(self):
        self.assertEqual((tracker.TITLE_MATCH, tracker.AUTHOR_MATCH), (0.90, 0.90))
        self.assertEqual(tracker.CORROBORATED_TITLE_MATCH, 0.78)


class TestWatcherUsesIt(WatcherCase):
    def test_a_corroborated_torrent_is_sent_and_the_row_note_names_the_evidence(self):
        self.want(title="Missing", authors=(AUTHOR,), hours=12.2, hours_source="catalog")
        self.fake_tracker(answer(book()), (200, {}, TORRENT))
        summary = self.cycle()
        self.assertEqual(summary["sent"], 1, summary)
        self.assertEqual(len(self.transport.calls), 2, "one search, one download: rung 1 answered")
        self.assertEqual(self.row()["status"], "downloading")
        self.assertIn("title 0.78 + author exact + runtime 12.1h vs 12.2h", self.row()["note"])

    def test_without_the_evidence_the_row_stays_wanted(self):
        self.want(title="Missing", authors=(AUTHOR,), hours=12.2)
        miss = answer(book(duration=None))
        self.fake_tracker(miss, miss)  # two ladder rungs
        summary = self.cycle()
        self.assertEqual(summary["not_found"], 1, summary)
        self.assertEqual(self.row()["status"], "wanted")
        self.assertIn("closest was 'The Missing' (0.78, needs 0.90)", self.row()["note"])


if __name__ == "__main__":
    unittest.main()
