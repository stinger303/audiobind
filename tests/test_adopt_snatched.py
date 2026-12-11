"""0.26.7-dev23 ADOPT-SNATCHED: a torrent the account already snatched satisfies the wishlist row.

Before: ``select_candidate`` skipped every snatched torrent and, with nothing else left, answered
"only match(es) already snatched (1) - skipped"; the watcher stored that as a "not found" note and
the row stayed ``wanted`` although the book was complete in the download client and in ingest.

The tracker is a real TrackerClient over a fake transport and the download client is FakeQbit;
nothing here can reach the network.
"""

import json
import pathlib
import time
import unittest
from unittest import mock

from audiobind import qbit, tracker, watcher, web
from audiobind.config import CONFIG
from audiobind.state import UnitState

try:
    from test_watcher import TORRENT, FakeQbit, WatcherCase, answer, entry
except ImportError:  # run from the repo root
    from tests.test_watcher import TORRENT, FakeQbit, WatcherCase, answer, entry

#: the live shape (2026-12-01). The tracker lists the plain title; the series is in series_info. (The
#: download client's folder, "... Dungeon Crawler Carl, Book 5", is the torrent's own name, not this.)
TITLE = "The Butcher's Masquerade"
ROW = {"title": TITLE, "authors": ["Matt Dinniman"], "series": "Dungeon Crawler Carl", "sequence": "5"}
OLD_NOTE = "only match(es) already snatched (1) - skipped"


def torrents(*entries):
    return tracker.parse_search({"data": list(entries)})


def butcher(tid=1001, name=TITLE, **kw):
    row = entry(tid, name, author="Matt Dinniman", **kw)
    row["series_info"] = json.dumps({"9": ["Dungeon Crawler Carl", "5"]})
    return row


class TestSelectAdoptsSnatched(unittest.TestCase):
    def test_single_acceptable_snatched_torrent_is_returned_flagged(self):
        pick, why = tracker.select_candidate(ROW, torrents(butcher(snatched=1)), adopt_snatched=True)
        self.assertIsNotNone(pick, why)
        self.assertEqual(pick.tid, "1001")
        self.assertTrue(pick.snatched, "the flag the watcher reads: nothing is to be downloaded")
        self.assertIn("already snatched", why)
        self.assertNotIn("skipped", why)

    def test_default_call_still_skips_it_so_a_blind_caller_cannot_redownload(self):
        pick, why = tracker.select_candidate(ROW, torrents(butcher(snatched=1)))
        self.assertIsNone(pick)
        self.assertEqual(why, OLD_NOTE)

    def test_a_wrong_product_is_never_adopted(self):
        for name in (TITLE + " (Summary)", TITLE + " (Dungeon Crawler Carl, Book 6)", TITLE + " (Abridged)"):
            found = torrents(butcher(name=name, snatched=1))
            self.assertGreaterEqual(tracker.title_score(TITLE, name), tracker.TITLE_MATCH, name)
            pick, why = tracker.select_candidate(ROW, found, adopt_snatched=True)
            self.assertIsNone(pick, name)
            self.assertIn("rejected", why, f"{name}: reported as a wrong product, not as an adoptable snatch")
            self.assertEqual((pick, why), tracker.select_candidate(ROW, found), "same with adoption off")

    def test_a_dramatization_marker_in_the_narrator_line_is_a_wrong_product(self):
        """Live: two torrents share one name; only the narrator line tells them apart.

        #1005162 "The Rose and the Thorn" is "Narrated by: GraphicAudio" (dramatization); the plain
        reading is "Narrated by: Tim Gerard Reynolds". The name matches perfectly on both, so the
        narrator line is the only evidence there is. Both are already snatched.
        """
        for tid, narrators in ((1005162, '["GraphicAudio"]'), (1005163, '["Tim Gerard Reynolds"]')):
            row = butcher(tid, snatched=1)
            row["narrator_info"] = narrators
            pick, why = tracker.select_candidate(ROW, torrents(row), adopt_snatched=True)
            if tid == 1005162:
                self.assertIsNone(pick, "the dramatization must not be adopted by a plain row")
                self.assertIn("GraphicAudio", why)
            else:
                self.assertIsNotNone(pick, why)
                self.assertEqual(pick.tid, "1005163")

    def test_a_narrator_line_is_not_invented_for_a_row_that_asks_for_it(self):
        row = ROW | {"title": TITLE + " [Dramatized Adaptation]"}
        found = butcher(name=TITLE + " [Dramatized Adaptation]", snatched=1)
        found["narrator_info"] = '["GraphicAudio"]'
        pick, why = tracker.select_candidate(row, torrents(found), adopt_snatched=True)
        self.assertIsNotNone(pick, why)

    def test_a_078_title_is_not_adopted_and_the_threshold_is_unchanged(self):
        name = "Butcher's Masquerade Novel"  # scores 0.79 against the row: a near miss
        self.assertEqual(tracker.TITLE_MATCH, 0.90)
        score = tracker.title_score(TITLE, name)
        self.assertTrue(0.75 < score < 0.80, score)
        found = torrents(butcher(name=name, snatched=1))
        pick, why = tracker.select_candidate(ROW, found, adopt_snatched=True)
        self.assertIsNone(pick)
        self.assertIn("closest was", why)
        self.assertEqual((pick, why), tracker.select_candidate(ROW, found), "same answer with adoption off")

    def test_wrong_author_audio_and_membership_gates_still_apply(self):
        stranger = butcher(snatched=1)
        stranger["author_info"] = json.dumps({"1": "Someone Else"})
        self.assertIsNone(tracker.select_candidate(ROW, torrents(stranger), adopt_snatched=True)[0])
        ebook = butcher(snatched=1, filetype="epub")
        ebook["catname"] = "Ebooks - Fantasy"
        self.assertIsNone(tracker.select_candidate(ROW, torrents(ebook), adopt_snatched=True)[0])
        vip_only = butcher(snatched=1)
        vip_only["vip"] = "1"
        pick, why = tracker.select_candidate(ROW, torrents(vip_only), adopt_snatched=True)
        self.assertIsNone(pick, "a membership restriction blocks adoption for a non-VIP account")
        self.assertEqual(why, OLD_NOTE)
        pick, _ = tracker.select_candidate(ROW, torrents(vip_only), vip=True, adopt_snatched=True)
        self.assertEqual(pick.tid, "1001", "...and not for a VIP one")

    def test_an_unsnatched_match_always_wins_over_a_snatched_one(self):
        found = torrents(butcher(1001, snatched=1), butcher(1002))
        pick, _ = tracker.select_candidate(ROW, found, adopt_snatched=True)
        self.assertEqual((pick.tid, pick.snatched), ("1002", False), "the old path: download the fresh one")

    def test_best_of_several_snatched_has_files_then_follows_the_tracker_order(self):
        found = torrents(butcher(1001, snatched=1, numfiles=0), butcher(1002, snatched=1),
                         butcher(1003, snatched=1))
        pick, _ = tracker.select_candidate(ROW, found, adopt_snatched=True)
        self.assertEqual(pick.tid, "1002")

    def test_no_results_and_no_title_match_are_unchanged(self):
        self.assertEqual(tracker.select_candidate(ROW, [], adopt_snatched=True), (None, "no results"))
        other = torrents(butcher(name="Other Book Entirely"))
        pick, why = tracker.select_candidate(ROW, other, adopt_snatched=True)
        self.assertIsNone(pick)
        self.assertNotIn("snatched", why)


ASIN = "B09ZJ82C7Y"
DIGEST = qbit.info_hash(TORRENT)
DOWNLOAD_URL = "https://tracker.example/download.php?tid=1001"


class AdoptCase(WatcherCase):
    """A wishlist row for the live book, a real TrackerClient on a fake transport, a fake download client."""

    def setUp(self):
        super().setUp()
        FakeQbit.progress_map = {}
        self.addCleanup(lambda: setattr(FakeQbit, "progress_map", {}))
        self.want(ASIN, title=TITLE, authors=("Matt Dinniman",), series="Dungeon Crawler Carl", sequence="5")
        self.add_calls = []
        patch = mock.patch.object(FakeQbit, "add_torrent", autospec=True,
                                  side_effect=lambda *a, **k: self.add_calls.append(a) or "f" * 40)
        patch.start()
        self.addCleanup(patch.stop)

    def snatched_cycle(self, progress):
        FakeQbit.progress_map = {DIGEST: progress} if progress is not None else {}
        self.fake_tracker(answer(butcher(snatched=1)), (200, {}, TORRENT))
        return self.cycle()

    def row(self, asin=ASIN):
        return super().row(asin)


class TestWatcherAdopts(AdoptCase):
    """The watcher path: what happens to the row, and that nothing is added to the client."""

    def test_complete_in_the_client_becomes_downloaded_with_its_hash_and_nothing_is_added(self):
        summary = self.snatched_cycle(1.0)
        row = self.row()
        self.assertEqual(row["status"], "downloaded")
        self.assertEqual((row["torrent_hash"], row["tracker_tid"]), (DIGEST, "1001"))
        self.assertIn("already downloaded in", row["note"])
        self.assertEqual(self.add_calls, [], "add_torrent was never called")
        self.assertEqual(self.state.wedges_spent_since(0), 0)
        self.assertEqual(self.transport.calls[1], ("GET", DOWNLOAD_URL), "plain download, no freeleech")
        self.assertEqual((summary.get("adopted", 0), summary["sent"], summary["not_found"]), (1, 0, 0))

    def test_the_live_note_does_not_survive_a_cycle_for_a_snatch_that_is_complete(self):
        self.snatched_cycle(1.0)
        note = self.row()["note"]
        self.assertNotIn("not found on the tracker", note)
        self.assertNotIn(OLD_NOTE, note)
        self.assertNotEqual(self.row()["status"], "wanted")
        self.assertEqual(self.state.wishlist_due(5), [], "the row is out of the search queue")

    def test_in_progress_in_the_client_becomes_downloading(self):
        summary = self.snatched_cycle(0.4)
        row = self.row()
        self.assertEqual((row["status"], row["torrent_hash"]), ("downloading", DIGEST))
        self.assertIn("40%", row["note"])
        self.assertEqual(self.add_calls, [])
        self.assertEqual(summary.get("adopted", 0), 1)

    def test_a_downloading_adoption_is_finished_by_the_next_cycle(self):
        self.snatched_cycle(0.4)
        FakeQbit.progress_map = {DIGEST: 1.0}
        self.fake_tracker()  # no tracker request is allowed: the row is not searched again
        self.cycle()
        self.assertEqual(self.row()["status"], "downloaded")

    def test_a_hash_the_client_does_not_know_is_downloaded_again(self):
        # WATCHER-RE-SNATCH: this used to be a "not found" miss; TestReSnatch covers it in full
        FakeQbit.progress_map = {}
        self.fake_tracker(answer(butcher(snatched=1)), (200, {}, TORRENT), (200, {}, TORRENT))
        summary = self.cycle()
        row = self.row()
        self.assertEqual((row["status"], row["torrent_hash"]), ("downloading", "f" * 40))
        self.assertNotIn("not found on the tracker", row["note"])
        self.assertEqual(len(self.add_calls), 1)
        self.assertEqual((summary["sent"], summary["not_found"], summary.get("adopted", 0)), (1, 0, 0))

    def test_a_client_that_cannot_be_asked_leaves_the_row_alone(self):
        FakeQbit.fail_progress = True
        self.addCleanup(lambda: setattr(FakeQbit, "fail_progress", False))
        self.fake_tracker(answer(butcher(snatched=1)), (200, {}, TORRENT))
        summary = self.cycle()
        self.assertEqual(self.row()["status"], "wanted")
        self.assertEqual(self.add_calls, [])
        self.assertEqual(summary.get("adopted", 0), 0)

    def test_a_normal_unsnatched_match_still_goes_down_the_old_path(self):
        self.fake_tracker(answer(butcher()), (200, {}, TORRENT))
        summary = self.cycle()
        row = self.row()
        self.assertEqual((row["status"], row["torrent_hash"]), ("downloading", "f" * 40))
        self.assertEqual(len(self.add_calls), 1, "add_torrent called once")
        self.assertEqual((summary["sent"], summary.get("adopted", 0)), (1, 0))

    def test_a_wrong_product_that_is_snatched_stays_not_found(self):
        wrong = answer(butcher(name=TITLE + " (Summary)", snatched=1))
        self.fake_tracker(wrong, wrong)  # the query ladder asks twice (title + author, title alone)
        summary = self.cycle()
        self.assertEqual(self.row()["status"], "wanted")
        self.assertIn("not found on the tracker", self.row()["note"])
        self.assertEqual(len(self.transport.calls), 2, "two searches, no download was attempted")
        self.assertEqual((summary["not_found"], summary.get("adopted", 0)), (1, 0))

    def test_a_snatched_below_threshold_title_stays_not_found(self):
        novel = answer(butcher(name="Butcher's Masquerade Novel", snatched=1))
        self.fake_tracker(novel, novel)  # two ladder rungs, both miss
        summary = self.cycle()
        self.assertEqual(self.row()["status"], "wanted")
        self.assertEqual(len(self.transport.calls), 2, "two searches, no download")
        self.assertEqual(summary.get("adopted", 0), 0)

    def test_rows_already_downloading_or_downloaded_are_untouched_and_never_searched(self):
        self.want("B000000002", title="Other Book")
        for asin in (ASIN, "B000000002"):
            self.state.wishlist_set_status(asin, "downloading", torrent_hash="a" * 40, note="n")
        self.state.wishlist_set_status(ASIN, "downloaded", note="kept")
        before = {a: dict(self.row(a)) for a in (ASIN, "B000000002")}
        FakeQbit.progress_map = {}  # the client has neither: they must still not be touched
        self.fake_tracker()  # any tracker request would fail the test
        summary = self.cycle()
        self.assertEqual(self.transport.calls, [])
        self.assertEqual({a: dict(self.row(a)) for a in before}, before)
        self.assertEqual((summary["searched"], summary.get("adopted", 0)), (0, 0))

    def test_an_in_library_row_is_not_searched_either(self):
        # in_library is the legacy status resolve_library() removes; adoption has no part in it
        self.state.wishlist_set_status(ASIN, "in_library")
        self.fake_tracker()
        summary = self.cycle()
        self.assertEqual((self.transport.calls, summary["searched"]), ([], 0))

    def test_dry_run_downloads_and_changes_nothing(self):
        FakeQbit.progress_map = {DIGEST: 1.0}
        self.fake_tracker(answer(butcher(snatched=1)))
        with mock.patch.object(watcher.CONTROL, "_watcher_dry_run", True):
            summary = self.cycle()
        row = self.row()
        self.assertEqual((row["status"], row["torrent_hash"]), ("wanted", ""))
        self.assertIn("would adopt", row["note"])
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual((summary.get("would_adopt", 0), summary.get("adopted", 0)), (1, 0))


class TestAdoptionIsReported(AdoptCase):
    """The log line and the cycle summary: counted under its own key, printed, never dropped."""

    def test_one_log_line_in_the_watcher_voice(self):
        with self.assertLogs("audiobind", level="INFO") as logs:
            self.snatched_cycle(1.0)
        lines = [r for r in logs.output if "adopted its existing hash" in r]
        self.assertEqual(len(lines), 1, logs.output)
        self.assertIn(f"wishlist watcher: {ASIN} ({TITLE}) already downloaded - adopted its existing hash",
                      lines[0])

    def test_an_in_progress_adoption_says_so_in_its_line(self):
        with self.assertLogs("audiobind", level="INFO") as logs:
            self.snatched_cycle(0.4)
        self.assertTrue([r for r in logs.output
                         if "already in " in r and "at 40% - adopted its existing hash" in r])

    def test_the_cycle_line_prints_the_adopted_count(self):
        with self.assertLogs("audiobind", level="INFO") as logs:
            self.snatched_cycle(1.0)
        cycle = [r for r in logs.output if " cycle" in r and "searched" in r]
        self.assertEqual(len(cycle), 1, logs.output)
        self.assertIn("1 adopted (already in it)", cycle[0])

    def test_the_key_is_in_every_summary_and_saved_with_it(self):
        self.fake_tracker(answer(butcher(name="Other Book Entirely")))
        summary = self.cycle()
        self.assertEqual((summary["adopted"], summary["would_adopt"]), (0, 0))
        saved = self.state.get_meta(watcher.META_LAST_CYCLE)
        self.assertEqual((saved["adopted"], saved["would_adopt"]), (0, 0), "saved even at 0")

    def test_the_saved_summary_of_the_adopting_cycle_counts_it(self):
        self.snatched_cycle(1.0)
        self.assertEqual(self.state.get_meta(watcher.META_LAST_CYCLE)["adopted"], 1)

    def test_the_status_line_prints_it_when_nonzero_only(self):
        self.snatched_cycle(1.0)
        self.assertIn("1 adopted (already in the download client)", web.render_watcher_section(self.state))
        last = self.state.get_meta(watcher.META_LAST_CYCLE)
        self.state.set_meta(watcher.META_LAST_CYCLE, {**last, "adopted": 0})
        self.assertNotIn("adopted (already", web.render_watcher_section(self.state))


class TestNothingElseMoved(unittest.TestCase):
    """Adoption is one branch, not a relaxation: no new status, no new threshold."""

    def test_the_wishlist_statuses_and_transitions_are_the_existing_ones(self):
        from audiobind import state
        self.assertEqual(set(state.WISHLIST_STATUSES),
                         {"wanted", "downloading", "downloaded", "in_library", "not_found", "error"})
        self.assertFalse(state.wishlist_transition_ok("wanted", "downloaded"),
                         "wanted -> downloaded stays illegal: adoption goes through downloading")
        self.assertTrue(state.wishlist_transition_ok("wanted", "downloading"))
        self.assertTrue(state.wishlist_transition_ok("downloading", "downloaded"))

    def test_the_title_and_author_thresholds_are_unchanged(self):
        self.assertEqual((tracker.TITLE_MATCH, tracker.AUTHOR_MATCH), (0.90, 0.90))

    def test_the_watcher_adds_no_setting_for_it(self):
        from audiobind.config import CONFIG
        self.assertFalse([n for n in dir(CONFIG) if "adopt" in n.lower() or "snatched" in n.lower()])


class TestACompleteTorrentNeedsABook(AdoptCase):
    """2026-12-06 AB-GA-ADOPT: a finished torrent whose book is gone must not be adopted.

    Live: the owner deleted "02 The Rose and the Thorn [GA]" - its ingest folder was dismissed while
    the torrent kept seeding - and pressed re-download. The only match was that same complete
    torrent, so the row flipped to *downloaded*, nothing was fetched, and every later cycle would
    have adopted it again.
    """

    NAME = "02 The Rose and the Thorn"

    def with_name(self, name=NAME, progress=1.0):
        patch = mock.patch.object(watcher, "_progress_and_names",
                                  return_value=({DIGEST: progress}, {DIGEST: name}))
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_complete_torrent_with_no_book_is_not_adopted(self):
        self.with_name()
        summary = self.snatched_cycle(1.0)
        row = self.row()
        assert row is not None
        self.assertEqual(row["status"], "not_found")
        self.assertIn("Audiobind has no book for it", row["note"])
        self.assertIn("delete that torrent", row["note"])
        self.assertEqual(self.add_calls, [], "nothing is added to the client")
        self.assertEqual((summary.get("adopted", 0), summary["not_found"]), (0, 1))

    def with_ingest_folder(self):
        """A real ingest root holding this download's folder, the way a finished torrent looks."""
        root = pathlib.Path(self.dir.name) / "ingest"
        (root / self.NAME).mkdir(parents=True)
        ingest_dir = mock.patch.object(CONFIG, "ingest_dir", str(root))
        ingest_dir.start()
        self.addCleanup(ingest_dir.stop)
        disabled = mock.patch.object(watcher.ingest, "_DISABLED_AT_START", "")
        disabled.start()
        self.addCleanup(disabled.stop)
        return root

    def test_a_complete_torrent_whose_files_are_on_disk_is_waiting_not_missing(self):
        """Live 2026-12-07: Private Dublin finished, its files sat in /ingest, and the row told the
        owner to delete the torrent - the scan simply had not run yet."""
        self.with_ingest_folder()
        self.with_name()
        self.snatched_cycle(1.0)
        row = self.row()
        assert row is not None
        self.assertEqual(row["status"], "downloaded")
        self.assertIn("next scan converts them", row["note"])
        self.assertNotIn("delete that torrent", row["note"])

    def test_a_dismissed_folder_still_reads_as_missing(self):
        """The folder was removed on purpose: that is the deleted-book case, and its note is right."""
        self.with_ingest_folder()
        self.state.dismiss("ingest:" + self.NAME)
        self.with_name()
        self.snatched_cycle(1.0)
        row = self.row()
        assert row is not None
        self.assertEqual(row["status"], "not_found")
        self.assertIn("delete that torrent", row["note"])

    def test_the_same_torrent_is_adopted_when_the_book_is_there(self):
        self.state.connection.execute("INSERT INTO units (path, status) VALUES (?, 'review')",
                                      ("ingest:" + self.NAME,))
        self.with_name()
        self.snatched_cycle(1.0)
        row = self.row()
        assert row is not None
        self.assertEqual(row["status"], "downloaded")

    def test_a_library_row_with_the_same_name_also_counts(self):
        self.state.connection.execute("INSERT INTO units (path, status) VALUES (?, 'converted')",
                                      ("Michael J. Sullivan/" + self.NAME,))
        self.with_name()
        self.snatched_cycle(1.0)
        row = self.row()
        assert row is not None
        self.assertEqual(row["status"], "downloaded")

    def test_an_in_progress_torrent_is_still_adopted(self):
        """Below complete is a download in flight: there is no book yet, and none is expected."""
        self.with_name(progress=0.4)
        self.snatched_cycle(0.4)
        row = self.row()
        assert row is not None
        self.assertEqual(row["status"], "downloading")

    def test_a_client_that_reports_no_name_keeps_the_old_behaviour(self):
        patch = mock.patch.object(watcher, "_progress_and_names",
                                  return_value=({DIGEST: 1.0}, {}))
        patch.start()
        self.addCleanup(patch.stop)
        self.snatched_cycle(1.0)
        row = self.row()
        assert row is not None
        self.assertEqual(row["status"], "downloaded")

    def test_the_graphicaudio_folder_for_a_plain_row_is_refused(self):
        """The tracker name says nothing; the download's own folder is "02 ... [GA]".

        Live 2026-12-06 (B00F5BVQQQ): after the adoption guard, deleting the torrent and pressing
        Retry would find the same torrent again and fetch the dramatization a second time.
        """
        self.with_name("02 The Rose and the Thorn [GA]")
        summary = self.snatched_cycle(1.0)
        row = self.row()
        assert row is not None
        self.assertEqual(row["status"], "not_found")
        self.assertIn("GraphicAudio", row["note"])
        self.assertIn("no plain reading is on offer", row["note"])
        self.assertNotIn("delete that torrent", row["note"])
        self.assertEqual((summary.get("adopted", 0), summary["not_found"]), (0, 1))

    def test_a_row_that_asks_for_the_dramatization_still_adopts_it(self):
        """The refusal is about an unasked edition, not about dramatizations in general."""
        self.state.connection.execute("UPDATE wishlist SET title = ? WHERE asin = ?",
                                      ("The Rose and the Thorn [Dramatized Adaptation]", ASIN))
        self.state.connection.execute("INSERT INTO units (path, status) VALUES (?, 'review')",
                                      ("ingest:02 The Rose and the Thorn [GA]",))
        self.with_name("02 The Rose and the Thorn [GA]")
        FakeQbit.progress_map = {DIGEST: 1.0}
        self.fake_tracker(answer(butcher(name="The Rose and the Thorn [GA]", snatched=1)),
                          (200, {}, TORRENT))
        self.cycle()
        row = self.row()
        assert row is not None
        self.assertEqual(row["status"], "downloaded")

    def test_book_present_matches_the_folder_not_the_whole_path(self):
        self.state.connection.execute("INSERT INTO units (path, status) VALUES (?, 'review')",
                                      ("ingest:" + self.NAME,))
        self.assertTrue(watcher._book_present(self.state, "/downloads/" + self.NAME))
        self.assertTrue(watcher._book_present(self.state, self.NAME + "/"))
        self.assertFalse(watcher._book_present(self.state, "Some Other Book [GA]"))


class TestReSnatch(WatcherCase):
    """WATCHER-RE-SNATCH: the only match was snatched before, and the download client no longer has it.

    Live 2026-12-10: "Retaliation" (Ryk Brown, Frontiers Saga #25) read NOT FOUND - "only match(es)
    already snatched but not in qBittorrent (#557757) - skipped" - and Retry could only repeat it. A
    past snatch is no reason to refuse: unless the book is in the library, it is downloaded again down
    the ordinary path (freeleech decision, budget, handoff)."""

    ASIN = "B0RETALI25"
    TID = 557757
    SEARCH = "https://tracker.example/download.php?tid=557757"

    def setUp(self):
        super().setUp()
        FakeQbit.progress_map = {}  # the client was reset: it knows no hash
        self.addCleanup(lambda: setattr(FakeQbit, "progress_map", {}))
        self.want(self.ASIN, title="Retaliation", authors=("Ryk Brown",), series="The Frontiers Saga",
                  sequence="25")
        self.add_calls = []
        patch = mock.patch.object(FakeQbit, "add_torrent", autospec=True,
                                  side_effect=lambda _self, *a, **k: self.add_calls.append(a) or "f" * 40)
        patch.start()
        self.addCleanup(patch.stop)

    def match(self, **kw):
        row = entry(self.TID, "Retaliation", author="Ryk Brown", snatched=1, **kw)
        row["series_info"] = json.dumps({"7": ["The Frontiers Saga", "25"]})
        return answer(row)

    def downloads(self):
        return [c for c in self.transport.calls if "download.php" in c[1]]

    def handoffs(self):
        return len(self.state.tracker_handoffs())

    def test_the_live_shape_downloads_it_again_down_the_ordinary_path(self):
        self.fake_tracker(self.match(free=True), (200, {}, TORRENT), (200, {}, TORRENT))
        summary = self.cycle()
        row = self.row(self.ASIN)
        self.assertEqual(len(self.add_calls), 1, "add_torrent called once")
        self.assertEqual(self.add_calls[0][0], TORRENT, "the fetched .torrent is what is added")
        self.assertEqual(self.add_calls[0][1], f"tracker-{self.TID}.torrent")
        self.assertEqual((row["status"], row["torrent_hash"], row["tracker_tid"]),
                         ("downloading", "f" * 40, str(self.TID)))
        self.assertIn(f"#{self.TID}", row["note"])
        self.assertIn("downloaded again", row["note"])
        self.assertIn("no longer in", row["note"])
        self.assertIn("already freeleech", row["note"], "the ordinary freeleech decision is in the note")
        self.assertNotIn("not found", row["note"])
        self.assertEqual((summary["sent"], summary["not_found"], summary.get("adopted", 0)), (1, 0, 0))
        self.assertEqual(self.downloads(), [("GET", self.SEARCH)] * 2,
                         "one read for the hash, one ordinary download - free, so no freeleech parameter")
        self.assertEqual(self.handoffs(), 0, "the handoff is settled")

    def test_a_book_already_in_the_library_is_resolved_and_nothing_is_added(self):
        # converted after the cycle's own library match ran (a scan finished mid-cycle)
        def converted_meanwhile(state):
            state.save(UnitState(path="Ryk Brown/Retaliation", status="converted", title="Retaliation",
                                 author="Ryk Brown", asin="B0OTHERED1", output="/output/r.m4b"))
            return []
        self.fake_tracker(self.match(), (200, {}, TORRENT))
        with mock.patch.object(watcher, "resolve_library", side_effect=converted_meanwhile):
            summary = self.cycle()
        row = self.row(self.ASIN)
        self.assertEqual(self.add_calls, [])
        self.assertEqual(len(self.downloads()), 1, "only the hash read - nothing downloaded again")
        self.assertEqual(row["status"], "in_library")
        self.assertIn("already in the library", row["note"])
        self.assertIn(f"#{self.TID}", row["note"])
        self.assertIn("nothing downloaded", row["note"])
        self.assertEqual((summary["resolved"], summary["sent"]), (1, 0))
        self.assertEqual(self.state.wedges_spent_since(0), 0)
        self.assertEqual(watcher.resolve_library(self.state), [self.ASIN], "the next cycle removes it")

    def test_a_credit_the_budget_refuses_adds_nothing_and_leaves_no_handoff(self):
        patches = [mock.patch.object(CONFIG, "wedge_per_day", 1),
                   mock.patch.object(CONFIG, "wedge_reserve", 0),
                   mock.patch.object(CONFIG, "wedge_per_cycle", 0),
                   mock.patch.object(CONFIG, "watch_max_unsatisfied", 0)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.want("B0SPENT001", title="Already Bought")
        self.state.wishlist_set_status("B0SPENT001", "downloading", tracker_tid="900", torrent_hash="1" * 40)
        self.state.mark_wedge_spent("900", time.time())
        self.fake_tracker(self.match(), (200, {}, TORRENT))  # not freeleech: it would cost a credit
        summary = self.cycle()
        row = self.row(self.ASIN)
        self.assertEqual(self.add_calls, [])
        self.assertEqual(len(self.downloads()), 1, "only the hash read; the credit download is never asked")
        self.assertEqual(row["status"], "wanted")
        self.assertIn("1 freeleech credit spent in the last 24 hours", row["note"])
        self.assertEqual(summary["skipped_budget"], 1)
        self.assertEqual(self.handoffs(), 0, "no handoff left open")
        self.assertEqual(self.state.wedges_spent_since(0), 1, "no new credit")

    def test_complete_in_the_client_is_still_adopted_unchanged(self):
        FakeQbit.progress_map = {DIGEST: 1.0}
        self.fake_tracker(self.match(), (200, {}, TORRENT))
        summary = self.cycle()
        row = self.row(self.ASIN)
        self.assertEqual((row["status"], row["torrent_hash"]), ("downloaded", DIGEST))
        self.assertIn("already downloaded in", row["note"])
        self.assertEqual(self.add_calls, [])
        self.assertEqual(len(self.downloads()), 1)
        self.assertEqual((summary.get("adopted", 0), summary["sent"]), (1, 0))

    def test_a_dry_run_adds_nothing_and_says_it_would_download_it_again(self):
        self.fake_tracker(self.match())
        with mock.patch.object(watcher.CONTROL, "_watcher_dry_run", True):
            summary = self.cycle()
        row = self.row(self.ASIN)
        self.assertEqual((row["status"], row["torrent_hash"]), ("wanted", ""))
        self.assertIn("dry run", row["note"])
        self.assertIn(f"download #{self.TID} again", row["note"])
        self.assertEqual(self.add_calls, [])
        self.assertEqual(self.downloads(), [], "a dry run makes no download request")
        self.assertEqual((summary.get("would_adopt", 0), summary["sent"]), (1, 0))


if __name__ == "__main__":
    unittest.main()