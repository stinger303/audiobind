"""0.26.7-dev29 RUNTIME-UNKNOWN: a runtime nobody has must not veto a book that has its author and title.

Measured live (2026-12-02, dev28, ASIN B01K9COWRA): rung 1 found ``Missing aka Private Sydney`` and the
alias rule refused it - the tracker's search document has no runtime (``Torrent.hours`` is 0.0) and the
row's 6.5 h was not evidence (the catalogue has no runtime for the book; the real one is 18:43).

1. a wishlist row records where its ``hours`` came from (``hours_source``)
2. an unknown runtime on either side is no evidence: it neither passes nor fails a gate
3. a known runtime on both sides still vetoes hard, and the note names both numbers
4. the medium grade never borrows the alias's 1.00
"""

import json
import pathlib
import sqlite3
import tempfile
import unittest
from unittest import mock

from audiobind import discover, series, tracker, web
from audiobind.state import State

try:
    from test_watcher import TORRENT, WatcherCase, answer, entry
except ImportError:  # run from the repo root
    from tests.test_watcher import TORRENT, WatcherCase, answer, entry


def item(asin, hours=0, **extra):
    return {"asin": asin, "title": "A Book", "authors": ["Someone"], "hours": hours, **extra}


class StateCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        patch = mock.patch.object(series.REFRESHER, "schedule", return_value=False)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(discover, "catalog_authors", return_value=[])
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()


class TestHoursSource(StateCase):
    def test_a_row_written_by_the_catalogue_is_catalog(self):
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="catalog"))
        row = self.state.wishlist_get("B000000001")
        self.assertEqual((row["hours"], row["hours_source"]), (6.5, "catalog"))

    def test_a_row_with_no_stated_source_is_unknown(self):
        self.state.wishlist_add(item("B000000001", 6.5))
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "unknown")

    def test_no_number_is_never_a_source(self):
        self.state.wishlist_add(item("B000000001", 0, hours_source="catalog"))
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "unknown")

    def test_a_source_nobody_defined_is_unknown(self):
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="the-internet"))
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "unknown")

    def test_a_user_edit_is_user(self):
        self.state.wishlist_add(item("B000000001", 6.5))
        self.assertTrue(self.state.wishlist_set_hours("B000000001", 18.72, "user"))
        row = self.state.wishlist_get("B000000001")
        self.assertEqual((row["hours"], row["hours_source"]), (18.72, "user"))

    def test_an_edit_that_is_not_a_runtime_changes_nothing(self):
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="catalog"))
        for bad in (0, -1, "long", None):
            self.assertFalse(self.state.wishlist_set_hours("B000000001", bad, "user"))
        self.assertFalse(self.state.wishlist_set_hours("B000000001", 7, "guess"))
        self.assertFalse(self.state.wishlist_set_hours("B0NOSUCH00", 7, "user"))
        row = self.state.wishlist_get("B000000001")
        self.assertEqual((row["hours"], row["hours_source"]), (6.5, "catalog"))

    def test_an_existing_row_backfills_unknown(self):
        """A database from before the column: the row keeps its hours and is not called confirmed."""
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="catalog"))
        path = self.state.path
        self.state.close()
        raw = sqlite3.connect(path)
        raw.execute("ALTER TABLE wishlist DROP COLUMN hours_source")
        raw.commit()
        raw.close()
        self.state = State(pathlib.Path(self.dir.name))
        row = self.state.wishlist_get("B000000001")
        self.assertEqual((row["hours"], row["hours_source"]), (6.5, "unknown"))

    def test_the_api_row_carries_the_source(self):
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="catalog"))
        shown = discover.public_row(self.state.wishlist_get("B000000001"))
        self.assertEqual(shown["hours_source"], "catalog")


class TestWhereAnAddGetsItsHours(StateCase):
    def test_a_series_listing_is_the_catalogue(self):
        with mock.patch.object(discover, "known_product", return_value={
                "asin": "B000000001", "title": "T", "authors": ["A"], "hours": 10.5}):
            row, _ = discover.wishlist_item(self.state, {"asin": "B000000001"})
        self.assertEqual((row["hours"], row["hours_source"]), (10.5, "catalog"))

    def test_a_number_the_caller_typed_is_user(self):
        with mock.patch.object(discover, "known_product", return_value=None):
            row, _ = discover.wishlist_item(
                self.state, {"asin": "B000000001", "title": "T", "authors": ["A"], "hours": 7})
        self.assertEqual((row["hours"], row["hours_source"]), (7.0, "user"))

    def test_a_caller_cannot_claim_the_catalogue(self):
        with mock.patch.object(discover, "known_product", return_value=None):
            row, _ = discover.wishlist_item(self.state, {
                "asin": "B000000001", "title": "T", "authors": ["A"], "hours": 7, "hours_source": "catalog"})
        self.assertEqual(row["hours_source"], "user")


class TestConfirmHours(StateCase):
    def add_unknown(self, asin="B000000001", hours=6.5):
        self.state.wishlist_add(item(asin, hours))
        self.assertEqual(self.state.wishlist_get(asin)["hours_source"], "unknown")

    def test_the_catalogue_giving_the_same_runtime_confirms_it(self):
        self.add_unknown()
        with mock.patch.object(discover, "catalog_hours", return_value=6.5):
            self.assertEqual(discover.confirm_hours(self.state), ["B000000001"])
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "catalog")

    def test_the_catalogue_giving_none_confirms_nothing(self):
        """B01K9COWRA: stored 6.5, the catalogue has no runtime - it stays unknown."""
        self.add_unknown()
        with mock.patch.object(discover, "catalog_hours", return_value=0.0):
            self.assertEqual(discover.confirm_hours(self.state), [])
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "unknown")

    def test_the_catalogue_giving_another_runtime_confirms_nothing_and_changes_nothing(self):
        self.add_unknown()
        with mock.patch.object(discover, "catalog_hours", return_value=18.72):
            self.assertEqual(discover.confirm_hours(self.state), [])
        row = self.state.wishlist_get("B000000001")
        self.assertEqual((row["hours"], row["hours_source"]), (6.5, "unknown"))

    def test_a_row_with_a_source_is_not_asked_about(self):
        self.state.wishlist_add(item("B000000001", 6.5, hours_source="user"))
        with mock.patch.object(discover, "catalog_hours") as asked:
            self.assertEqual(discover.confirm_hours(self.state), [])
        asked.assert_not_called()

    def edited_during_lookup(self, hours, source):
        """The catalogue answers 10 h for a 10 h unknown row, but the row is edited while it is asked."""
        self.add_unknown(hours=10.0)

        def lookup(asin):
            self.assertTrue(self.state.wishlist_set_hours(asin, hours, source))
            return 10.0

        with mock.patch.object(discover, "catalog_hours", side_effect=lookup):
            self.assertEqual(discover.confirm_hours(self.state), [])
        row = self.state.wishlist_get("B000000001")
        return row["hours"], row["hours_source"]

    def test_a_runtime_edited_during_the_lookup_is_not_confirmed(self):
        """2026-12-30-matching-11: a 10 h answer must not vouch for a 15 h value typed meanwhile."""
        self.assertEqual(self.edited_during_lookup(15.0, "unknown"), (15.0, "unknown"))

    def test_an_owner_edit_during_the_lookup_keeps_its_source(self):
        self.assertEqual(self.edited_during_lookup(15.0, "user"), (15.0, "user"))
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "user")

    def test_a_same_number_owner_edit_during_the_lookup_keeps_its_source(self):
        self.assertEqual(self.edited_during_lookup(10.0, "user"), (10.0, "user"))

    def test_confirm_needs_the_number_that_was_checked(self):
        self.add_unknown(hours=10.0)
        self.assertFalse(self.state.wishlist_confirm_hours("B000000001", 15.0))
        self.assertFalse(self.state.wishlist_confirm_hours("B000000001", 0))
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "unknown")
        self.assertTrue(self.state.wishlist_confirm_hours("B000000001", 10.0))
        self.assertEqual(self.state.wishlist_get("B000000001")["hours_source"], "catalog")


AUTHOR = "James Patterson"
NAME = "Missing aka Private Sydney"
#: the live row (B01K9COWRA): 6.5 h stored, nobody can say where it came from; the book runs 18:43
LIVE = {"title": "Missing", "authors": [AUTHOR], "hours": 6.5, "hours_source": "unknown"}
NOTE = "runtime unknown - check the edition"


def book(name=NAME, tid=2001, authors=("Kathryn Fox", AUTHOR), duration=None, **kw):
    row = entry(tid, name, **kw)
    row["author_info"] = json.dumps({str(i): a for i, a in enumerate(authors, 1)})
    if duration is not None:
        row["duration"] = duration
    return row


def torrents(*entries):
    return tracker.parse_search({"data": list(entries)})


def pick(row, *entries, **kw):
    return tracker.select_candidate(row, torrents(*entries), **kw)


def proof(row, torrent, name=NAME, title="Missing"):
    return tracker.alias_proof(row, row["authors"], torrent, tracker.title_match(title, name))


class TestAnUnknownRuntimeNeverVetoes(unittest.TestCase):
    def test_a_torrent_with_no_runtime_and_the_exact_author_is_accepted_medium(self):
        torrent = torrents(book())[0]
        self.assertEqual(torrent.hours, 0.0)
        evidence, missing = proof({**LIVE, "hours_source": "catalog"}, torrent)
        self.assertEqual(missing, "")
        self.assertTrue(evidence.startswith("medium"), evidence)
        self.assertIn(NOTE, evidence)
        self.assertIn("alias 'Missing'", evidence)

    def test_the_live_shape_dev28_refused_is_now_picked(self):
        """B01K9COWRA: the list holds the right torrent beside other people's Missing."""
        chosen, why = pick(LIVE, book("Missing", 1, authors=("Lisa Harris",)),
                           book("The Missing", 2, authors=("Jane Casey",)), book())
        self.assertIsNotNone(chosen, why)
        self.assertEqual(chosen.tid, "2001")
        self.assertIn("medium", why)
        self.assertIn(NOTE, why)
        self.assertIn("alias 'Missing'", why)

    def test_a_row_runtime_of_unknown_origin_is_not_evidence(self):
        self.assertEqual(tracker.row_hours({"hours": 6.5, "hours_source": "unknown"}), 0.0)
        self.assertEqual(tracker.row_hours({"hours": 6.5}), 0.0)
        self.assertEqual(tracker.row_hours({"hours": 6.5, "hours_source": "the-internet"}), 0.0)

    def test_the_same_number_with_a_source_is_evidence(self):
        for source in ("catalog", "user"):
            self.assertEqual(tracker.row_hours({"hours": 6.5, "hours_source": source}), 6.5)
        self.assertEqual(tracker.row_hours({"hours": 0, "hours_source": "catalog"}), 0.0)
        self.assertEqual(tracker.row_hours({"hours": "x", "hours_source": "user"}), 0.0)

    def test_an_unsourced_6_5_does_not_veto_an_18_h_torrent_but_a_sourced_one_does(self):
        long_one = book(duration="18:43:00")
        chosen, why = pick(LIVE, long_one)
        self.assertIsNotNone(chosen, why)
        self.assertIn(NOTE, why)
        chosen, why = pick({**LIVE, "hours_source": "catalog"}, long_one)
        self.assertIsNone(chosen, why)
        chosen, why = pick({**LIVE, "hours_source": "user"}, long_one)
        self.assertIsNone(chosen, why)

    def test_unknown_on_either_side_is_no_evidence_so_a_title_below_the_bar_stays_refused(self):
        """The runtime is what lifts a 0.78 title; where it is unknown there is nothing to lift it."""
        row = {"title": "Missing", "authors": ["Andy Weir"], "hours": 12.2, "hours_source": "catalog"}
        for entries in (book("The Missing", authors=("Andy Weir",)),
                        book("The Missing", authors=("Andy Weir",), duration="12:06:00")):
            chosen, _why = pick({**row, "hours_source": "unknown"}, entries)
            self.assertIsNone(chosen)
        chosen, why = pick(row, book("The Missing", authors=("Andy Weir",)))
        self.assertIsNone(chosen, why)
        self.assertIn("needs 0.90", why)
        chosen, why = pick(row, book("The Missing", authors=("Andy Weir",), duration="12:06:00"))
        self.assertIsNotNone(chosen, why)

    def test_an_alias_below_the_title_bar_is_not_lifted_by_an_unknown_runtime(self):
        name = "Private Rogue aka The Missing"
        torrent = torrents(book(name=name))[0]
        match = tracker.title_match("Missing", name)
        self.assertEqual(match.segment, "The Missing")
        evidence, missing = tracker.alias_proof(LIVE, [AUTHOR], torrent, match)
        self.assertEqual(evidence, "")
        self.assertIn("short of 0.90", missing)

    def test_only_the_exact_author_will_do(self):
        torrent = torrents(book(authors=("James Pattersen",)))[0]
        evidence, missing = proof(LIVE, torrent)
        self.assertEqual(evidence, "")
        self.assertIn("exact", missing)
        self.assertEqual(proof({**LIVE, "authors": []}, torrents(book())[0])[0], "")

    def test_it_is_ranked_below_a_title_that_stands_alone_or_has_a_runtime(self):
        plain = book("Missing", 1, authors=(AUTHOR,))
        known = book(NAME, 2, duration="6:30:00")
        medium = book(NAME, 3)
        row = {**LIVE, "hours_source": "catalog"}
        self.assertEqual(pick(row, medium, known, plain)[0].tid, "1")
        self.assertEqual(pick(row, medium, known)[0].tid, "2")
        self.assertEqual(pick(row, medium)[0].tid, "3")

    def test_every_other_gate_still_applies(self):
        chosen, why = pick(LIVE, book(name="Missing aka Private Sydney (Abridged)"))
        self.assertIsNone(chosen, why)
        self.assertIn("rejected", why)
        chosen, why = pick(LIVE, {**book(), "vip": "1"})
        self.assertIsNone(chosen, why)
        self.assertIn("membership", why)

    def test_no_threshold_moved(self):
        from audiobind import matching
        from audiobind.config import Config
        self.assertEqual((tracker.TITLE_MATCH, tracker.CORROBORATED_TITLE_MATCH, tracker.AUTHOR_MATCH),
                         (0.90, 0.78, 0.90))
        self.assertEqual(matching.TITLE_FLOOR, 0.60)
        self.assertEqual(Config().max_runtime_delta, 0.15)


class TestAKnownRuntimeStillVetoesHard(unittest.TestCase):
    ROW = {"title": "Missing", "authors": [AUTHOR], "hours": 9.0, "hours_source": "catalog"}

    def test_both_known_and_outside_tolerance_refuses_and_names_both_numbers(self):
        for source in ("catalog", "user"):
            for duration in ("20:00:00", "2:00:00"):
                with self.subTest(source=source, duration=duration):
                    torrent = torrents(book(duration=duration))[0]
                    row = {**self.ROW, "hours_source": source}
                    evidence, missing = proof(row, torrent)
                    self.assertEqual(evidence, "")
                    self.assertIn(f"{torrent.hours:.1f}h", missing)
                    self.assertIn("9.0h", missing)
                    self.assertIn("15%", missing)

    def test_the_near_miss_a_cycle_records_carries_both_numbers_and_the_alias(self):
        chosen, why = pick(self.ROW, book(duration="20:00:00"))
        self.assertIsNone(chosen)
        self.assertIn("alias 'Missing'", why)
        self.assertIn("20.0h", why)
        self.assertIn("9.0h", why)
        self.assertNotIn(NOTE, why)

    def test_a_runtime_inside_tolerance_is_evidence_not_medium(self):
        evidence, missing = proof(self.ROW, torrents(book(duration="9:30:00"))[0])
        self.assertEqual(missing, "")
        self.assertFalse(evidence.startswith("medium"), evidence)
        self.assertIn("runtime 9.5h vs 9.0h", evidence)
        self.assertNotIn(NOTE, evidence)

    def test_the_tolerance_edge(self):
        """9.0 h with a 15% tolerance: 10.35 h is the edge."""
        self.assertNotEqual(proof(self.ROW, torrents(book(duration="10:20:00"))[0])[0], "")
        self.assertEqual(proof(self.ROW, torrents(book(duration="10:30:00"))[0])[0], "")

    def test_a_known_disagreement_is_not_adopted_either(self):
        chosen, why = pick(self.ROW, book(snatched=1, duration="20:00:00"), adopt_snatched=True)
        self.assertIsNone(chosen, why)

    def test_one_conflicting_torrent_does_not_hide_an_unknown_one(self):
        """Each torrent is judged on its own runtime: the one that disagrees is out, the one with none in."""
        chosen, why = pick(self.ROW, book(tid=1, duration="20:00:00"), book(tid=2))
        self.assertEqual(chosen.tid, "2", why)
        self.assertIn(NOTE, why)


class TestTheWatcherCycle(WatcherCase):
    def want_live(self, source):
        self.want(title="Missing", authors=(AUTHOR,), hours=6.5, hours_source=source)

    def test_an_unknown_runtime_row_is_sent_and_the_note_says_check_the_edition(self):
        self.want_live("unknown")
        self.fake_tracker(answer(book(duration="18:43:00")), (200, {}, TORRENT))
        summary = self.cycle()
        self.assertEqual(summary["sent"], 1, summary)
        self.assertEqual(self.row()["status"], "downloading")
        self.assertIn("medium", self.row()["note"])
        self.assertIn(NOTE, self.row()["note"])
        self.assertIn("alias 'Missing'", self.row()["note"])

    def test_a_known_runtime_row_is_never_sent_over_the_disagreement(self):
        self.want_live("catalog")
        miss = answer(book(duration="18:43:00"))
        self.fake_tracker(miss, miss)  # two ladder rungs, no download
        summary = self.cycle()
        self.assertEqual(summary["not_found"], 1, summary)
        self.assertEqual(summary.get("sent", 0), 0)
        self.assertEqual(self.row()["status"], "wanted")
        self.assertEqual(len(self.transport.calls), 2, "two searches and no download")
        self.assertIn("18.7h", self.row()["note"])
        self.assertIn("6.5h", self.row()["note"])


class TestNeverInflateAScore(unittest.TestCase):
    def test_the_note_carries_the_alias_score_the_whole_name_score_and_the_segment(self):
        evidence, _ = proof(LIVE, torrents(book())[0])
        self.assertIn("via alias 'Missing'", evidence)
        self.assertIn("title 1.00", evidence)
        self.assertIn("the whole name scores 0.42", evidence)

    def test_the_note_never_invents_a_runtime(self):
        chosen, why = pick(LIVE, book())
        self.assertIsNotNone(chosen, why)
        self.assertNotIn("0.0h", why)
        self.assertNotIn("runtime 0", why)
        self.assertNotIn("vs", why)

    def test_candidates_are_ranked_on_the_name_s_own_score_not_the_alias_1_00(self):
        """Both alias scores are 1.00. The name that is closer on its own (0.56) wins even listed second;
        were the alias's 1.00 borrowed, the tie would go to the first."""
        chosen, why = pick(LIVE, book("Missing aka Private Sydney", 1), book("Missing aka Sydney", 2))
        self.assertEqual(chosen.tid, "2", why)
        chosen, why = pick(LIVE, book("Missing aka Sydney", 2), book("Missing aka Private Sydney", 1))
        self.assertEqual(chosen.tid, "2", why)

    def test_a_snatched_medium_is_adopted_only_when_nothing_better_is(self):
        snatched = book(NAME, 5, snatched=1)
        plain = book("Missing", 6, authors=(AUTHOR,), snatched=1)
        self.assertEqual(pick(LIVE, snatched, plain, adopt_snatched=True)[0].tid, "6")
        chosen, why = pick(LIVE, snatched, adopt_snatched=True)
        self.assertEqual(chosen.tid, "5", why)
        self.assertTrue(chosen.snatched)
        self.assertIn(NOTE, why)

    def test_a_plain_title_win_never_carries_the_medium_label(self):
        chosen, why = pick(LIVE, book("Missing", 1, authors=(AUTHOR,)))
        self.assertIsNotNone(chosen, why)
        self.assertNotIn("medium", why)
        self.assertNotIn(NOTE, why)


class TestTheRowSaysWhereItsRuntimeCameFrom(StateCase):
    def line(self, hours, source):
        self.state.wishlist_add(item("B000000001", hours, hours_source=source))
        return web._wishlist_row_html(self.state.wishlist_get("B000000001"))

    def test_catalog(self):
        self.assertIn("6.5 hrs (runtime: catalog)", self.line(6.5, "catalog"))

    def test_user(self):
        self.assertIn("6.5 hrs (runtime: user)", self.line(6.5, "user"))

    def test_unknown(self):
        self.assertIn("6.5 hrs (runtime: unknown)", self.line(6.5, "unknown"))

    def test_no_number_says_so(self):
        html = self.line(0, "catalog")
        self.assertIn("runtime: unknown", html)
        self.assertNotIn("hrs", html)


if __name__ == "__main__":
    unittest.main()
