"""AB-WISHLIST-HELD: the wishlist must say what the book's unit says.

A ``downloaded`` row used to be paired with its library unit by ASIN, then by normalised title and
first author. Three live shapes left it saying "downloaded - waiting for the converted book" for ever:
the unit is ``held``, the unit is ``review``, or the unit converted under another ASIN after a re-pin
(World War Z ``B002V8DH36`` -> ``B00BIKAVHS``: both pairing keys changed at once).

The fix records the download's on-disk name when the row becomes ``downloaded`` and pairs by the unit
key ``ingest:<name>``, which a re-pin never changes. The row's note then reports the unit's state; the
row's status never changes except to leave the wishlist (WISHLIST_TRANSITIONS is untouched).
"""

import pathlib
import sqlite3
import tempfile
import unittest
from unittest import mock

from audiobind import watcher, web
from audiobind.state import (
    WISHLIST_DOWNLOADED,
    WISHLIST_DOWNLOADING,
    WISHLIST_TRANSITIONS,
    State,
    UnitState,
)

WWZ = "B002V8DH36"
WWZ_REPIN = "B00BIKAVHS"
WWZ_NAME = "World War Z by Max Brooks"
WWZ_KEY = "ingest:" + WWZ_NAME


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def downloaded(self, asin=WWZ, title="World War Z", authors=("Max Brooks",), name=WWZ_NAME):
        """A row the watcher downloaded, with ``name`` recorded as its download (direct SQL, so the
        same helper also runs against a tree from before the column existed)."""
        self.state.wishlist_add({"asin": asin, "title": title, "authors": list(authors)})
        self.assertTrue(self.state.wishlist_set_status(asin, WISHLIST_DOWNLOADING, torrent_hash="a" * 40))
        self.assertTrue(self.state.wishlist_set_status(asin, WISHLIST_DOWNLOADED,
                                                       note=watcher.DOWNLOADED_NOTE))
        con = self.state.connection
        if "download_name" not in {r[1] for r in con.execute("PRAGMA table_info(wishlist)")}:
            con.execute("ALTER TABLE wishlist ADD COLUMN download_name TEXT NOT NULL DEFAULT ''")
        con.execute("UPDATE wishlist SET download_name = ? WHERE asin = ?", (name, asin))

    def unit(self, path=WWZ_KEY, status="converted", asin=WWZ_REPIN,
             title="World War Z: The Complete Edition", author="Max Brooks", output="/output/wwz.m4b",
             note=""):
        self.state.save(UnitState(path=path, status=status, asin=asin, title=title, author=author,
                                  output=output, note=note, source="ingest"))

    def raw(self, asin=WWZ):
        found = self.state.connection.execute("SELECT * FROM wishlist WHERE asin = ?", (asin,)).fetchone()
        return tuple(found)


class TestTheFiveCases(Case):
    def test_1_mode3_a_book_converted_under_another_asin_leaves_the_wishlist(self):
        """World War Z: re-pinned to the Complete Edition, so neither ASIN nor title pairs - the name does."""
        self.downloaded()
        self.unit()
        self.assertEqual(watcher.resolve_library(self.state), [WWZ])
        self.assertIsNone(self.state.wishlist_get(WWZ), "the converted book is in the library")

    def test_2_mode1_a_held_unit_puts_its_decision_on_the_row(self):
        self.downloaded()
        self.unit(status="held", output="", note="two candidates within 2 points - pick one")
        self.assertEqual(watcher.resolve_library(self.state), [])
        row = self.state.wishlist_get(WWZ)
        self.assertIsNotNone(row, "a held book is not in the library: the row stays")
        self.assertEqual(row["status"], WISHLIST_DOWNLOADED, "no new status")
        self.assertEqual(row["note"], "held - needs your decision\ntwo candidates within 2 points - pick one")

    def test_3_mode2_a_review_unit_puts_its_decision_on_the_row(self):
        self.downloaded()
        self.unit(status="review", output="", note="HIGH match - confirm to convert")
        self.assertEqual(watcher.resolve_library(self.state), [])
        row = self.state.wishlist_get(WWZ)
        self.assertEqual(row["status"], WISHLIST_DOWNLOADED)
        self.assertEqual(row["note"], "in review - needs your decision\nHIGH match - confirm to convert")

    def test_4_an_unpaired_row_is_byte_identical(self):
        self.downloaded(name="Something Else Entirely")
        self.unit(status="held", output="", note="x")  # under another download's name
        self.unit(path="Brooks/Zombie Survival Guide", status="converted", asin="B000ZSG000",
                  title="The Zombie Survival Guide")
        before = self.raw()
        self.assertEqual(watcher.resolve_library(self.state), [])
        self.assertEqual(self.raw(), before)

    def test_5_without_a_download_name_pairing_is_exactly_as_before(self):
        # by ASIN
        self.downloaded(name="")
        self.unit(path="ingest:wwz", asin=WWZ, title="World War Z")
        self.assertEqual(watcher.resolve_library(self.state), [WWZ])
        # by title and first author, under another ASIN
        self.downloaded(asin="B0MARTIAN1", title="The Martian", authors=("Andy Weir",), name="")
        self.unit(path="Weir/The Martian", asin="B0MARTIAN2", title="The Martian", author="Andy Weir")
        self.assertEqual(watcher.resolve_library(self.state), ["B0MARTIAN1"])
        # and a re-pinned book with no name recorded is still not found (today's behaviour, unchanged)
        self.assertTrue(self.state.delete("ingest:wwz"))
        self.downloaded(name="")
        self.unit()
        before = self.raw()
        self.assertEqual(watcher.resolve_library(self.state), [])
        self.assertEqual(self.raw(), before)


class TestPairingRule(Case):
    def test_a_unit_in_any_other_state_leaves_the_row_exactly_as_it_is(self):
        for status in ("pending", "converting", "gone"):  # failed: TestFailedUnit
            with self.subTest(status=status):
                self.downloaded()
                self.unit(status=status, output="", note="busy")
                before = self.raw()
                self.assertEqual(watcher.resolve_library(self.state), [])
                self.assertEqual(self.raw(), before)
                self.state.wishlist_remove(WWZ)

    def test_a_ready_unit_without_an_output_is_not_in_the_library(self):
        self.downloaded()
        self.unit(status="ready", output="")
        before = self.raw()
        self.assertEqual(watcher.resolve_library(self.state), [])
        self.assertEqual(self.raw(), before)
        self.unit(status="ready", output="/output/wwz.m4b")
        self.assertEqual(watcher.resolve_library(self.state), [WWZ])

    def test_a_held_unit_without_a_note_says_only_its_state(self):
        self.downloaded()
        self.unit(status="held", output="", note="")
        watcher.resolve_library(self.state)
        self.assertEqual(self.state.wishlist_get(WWZ)["note"], "held - needs your decision")

    def test_the_note_follows_the_unit_and_is_idempotent(self):
        self.downloaded()
        self.unit(status="review", output="", note="check")
        watcher.resolve_library(self.state)
        once = self.raw()
        watcher.resolve_library(self.state)
        self.assertEqual(self.raw(), once, "a second pass writes nothing")
        self.unit(status="held", output="", note="now held")
        watcher.resolve_library(self.state)
        self.assertEqual(self.state.wishlist_get(WWZ)["note"], "held - needs your decision\nnow held")
        self.unit(status="converted")
        self.assertEqual(watcher.resolve_library(self.state), [WWZ])

    def test_a_multi_book_download_pairs_by_the_folder_prefix(self):
        self.downloaded(name="Box Set")
        self.unit(path="ingest:Box Set/Book 1", status="converted")
        self.unit(path="ingest:Box Set/Book 2", status="held", output="", note="pick")
        self.unit(path="ingest:Box Setting", status="converted", asin="B0OTHER000", title="Other")
        self.assertEqual(watcher.resolve_library(self.state), [])
        self.assertEqual(self.state.wishlist_get(WWZ)["note"], "held - needs your decision\npick")
        self.unit(path="ingest:Box Set/Book 2", status="converted")
        self.assertEqual(watcher.resolve_library(self.state), [WWZ], "every unit of the download is in")

    def test_a_name_that_only_shares_a_prefix_does_not_pair(self):
        self.downloaded(name="World War")
        self.unit(status="held", output="", note="x")  # ingest:World War Z by Max Brooks
        before = self.raw()
        watcher.resolve_library(self.state)
        self.assertEqual(self.raw(), before)

    def test_a_library_unit_with_the_same_relative_path_does_not_pair(self):
        self.downloaded()
        self.unit(path=WWZ_NAME, status="held", output="", note="x")  # a library key, not ingest:
        before = self.raw()
        watcher.resolve_library(self.state)
        self.assertEqual(self.raw(), before)

    def test_only_a_downloaded_row_pairs_by_name(self):
        """A re-queued row (back to wanted) keeps its old name until the next download replaces it; the
        old unit must not speak for it."""
        self.downloaded()
        self.assertTrue(self.state.wishlist_requeue(WWZ))
        self.unit(status="held", output="", note="x")
        before = self.raw()
        watcher.resolve_library(self.state)
        self.assertEqual(self.raw(), before)

    def test_an_asin_match_still_wins_over_the_name(self):
        self.downloaded()
        self.unit(status="held", output="", note="x")
        self.unit(path="Brooks/WWZ", asin=WWZ, title="World War Z")
        self.assertEqual(watcher.resolve_library(self.state), [WWZ])

    def test_a_held_library_unit_with_the_rows_asin_pairs_without_a_name(self):
        """King and Maxwell shape: a row from before dev31 (no name), its book a held LIBRARY unit pinned to
        the row's ASIN - no ingest key could ever pair it."""
        self.downloaded(asin="B00G2H2L5W", title="King and Maxwell", authors=("David Baldacci",), name="")
        self.unit(path="David Baldacci/David Bldacci - King and Maxwell", status="held", output="",
                  asin="B00G2H2L5W", title="King and Maxwell", author="David Baldacci", note="pick one")
        self.assertEqual(watcher.resolve_library(self.state), [])
        row = self.state.wishlist_get("B00G2H2L5W")
        self.assertEqual((row["status"], row["note"]),
                         (WISHLIST_DOWNLOADED, "held - needs your decision\npick one"))

    def test_a_review_unit_with_the_rows_title_and_author_pairs_last(self):
        self.downloaded(asin="B0DPR9BSLT", title="The Life-Changing Magic of Tidying Up",
                        authors=("Marie Kondo",), name="")
        self.unit(path="The Life-Changing Magic of Tidying Up", status="review", output="", asin="B0OTHER001",
                  title="The Life-Changing Magic of Tidying Up", author="Marie Kondo", note="confirm")
        watcher.resolve_library(self.state)
        self.assertEqual(self.state.wishlist_get("B0DPR9BSLT")["note"],
                         "in review - needs your decision\nconfirm")

    def test_a_converted_copy_by_title_beats_a_held_copy_by_title(self):
        self.downloaded(name="")
        self.unit(path="a", status="held", output="", asin="B0HELD0001", title="World War Z", note="x")
        self.unit(path="b", status="converted", asin="B0CONV0001", title="World War Z")
        self.assertEqual(watcher.resolve_library(self.state), [WWZ])

    def test_a_held_unit_never_writes_on_a_row_that_is_not_downloaded(self):
        for status in ("wanted", "downloading", "not_found", "error"):
            with self.subTest(status=status):
                self.state.wishlist_add({"asin": WWZ, "title": "World War Z", "authors": ["Max Brooks"]})
                if status != "wanted":
                    self.state.wishlist_set_status(WWZ, status, note="n")
                self.unit(path="lib/wwz", status="held", output="", asin=WWZ, title="World War Z", note="x")
                before = self.raw()
                self.assertEqual(watcher.resolve_library(self.state), [])
                self.assertEqual(self.raw(), before)
                self.state.wishlist_remove(WWZ)

    def test_resolve_library_reads_no_network(self):
        self.downloaded()
        self.unit(status="held", output="", note="x")
        with mock.patch.object(watcher, "make_client", side_effect=AssertionError("network")), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            watcher.resolve_library(self.state)

    def test_the_transition_table_is_untouched(self):
        self.assertEqual(WISHLIST_TRANSITIONS[WISHLIST_DOWNLOADED], frozenset({"in_library"}))


class TestFailedUnit(Case):
    """2026-12-27-core-10: the download's own unit failed to convert. A failed unit is decided
    (prefetch.DECIDED), so no scan retries it and "waiting for the converted book" waited for ever."""

    def test_a_failed_download_unit_puts_its_reason_on_the_row(self):
        self.downloaded()
        self.unit(status="failed", output="", note="ffmpeg exited 1: Invalid data found")
        self.assertEqual(watcher.resolve_library(self.state), [])
        row = self.state.wishlist_get(WWZ)
        self.assertEqual(row["status"], WISHLIST_DOWNLOADED, "no new status")
        self.assertEqual(row["note"], f"{watcher.FAILED_NOTE}\nffmpeg exited 1: Invalid data found")
        self.assertEqual(row["note_unit"], WWZ_KEY)
        once = self.raw()
        watcher.resolve_library(self.state)
        self.assertEqual(self.raw(), once, "a second pass writes nothing")

    def test_the_row_links_to_the_failed_book(self):
        self.downloaded()
        self.unit(status="failed", output="", note="encode <failed>")
        watcher.resolve_library(self.state)
        html = web._wishlist_row_html(self.state.wishlist_get(WWZ))
        link = '<a class="ab-wl-open" href="/?book=ingest%3AWorld%20War%20Z%20by%20Max%20Brooks"'
        self.assertIn(f'<div class="ab-wl-note ab-wl-bad">{watcher.FAILED_NOTE}<br>encode &lt;failed&gt;<br>'
                      + link, html)

    def test_a_held_unit_wins_over_a_failed_one_in_the_same_download(self):
        self.downloaded(name="Box Set")
        self.unit(path="ingest:Box Set/Book 1", status="failed", output="", note="broke")
        self.unit(path="ingest:Box Set/Book 2", status="held", output="", note="pick")
        watcher.resolve_library(self.state)
        row = self.state.wishlist_get(WWZ)
        self.assertEqual((row["note"], row["note_unit"]), ("held - needs your decision\npick",
                                                           "ingest:Box Set/Book 2"))

    def test_a_retried_unit_puts_the_row_back_to_waiting(self):
        self.downloaded()
        self.unit(status="failed", output="", note="broke")
        watcher.resolve_library(self.state)
        self.unit(status="pending", output="", note="")  # the owner pressed Check match
        self.assertEqual(watcher.resolve_library(self.state), [])
        row = self.state.wishlist_get(WWZ)
        self.assertEqual((row["note"], row["note_unit"]), (watcher.DOWNLOADED_NOTE, ""))
        html = web._wishlist_row_html(row)
        self.assertNotIn("ab-wl-open", html)
        self.unit(status="converted")
        self.assertEqual(watcher.resolve_library(self.state), [WWZ])

    def test_a_failed_unit_found_only_by_asin_or_title_says_nothing(self):
        """An old failed copy of the same book is not this download's unit."""
        self.downloaded(name="")
        self.unit(path="Brooks/World War Z", status="failed", output="", asin=WWZ, title="World War Z",
                  note="old copy broke")
        before = self.raw()
        self.assertEqual(watcher.resolve_library(self.state), [])
        self.assertEqual(self.raw(), before)

    def test_a_plain_failed_looking_note_without_a_unit_has_no_link(self):
        self.downloaded()
        self.state.wishlist_set_note(WWZ, watcher.FAILED_NOTE, expect=WISHLIST_DOWNLOADED)
        self.assertNotIn("ab-wl-open", web._wishlist_row_html(self.state.wishlist_get(WWZ)))


class TestReplacementByName(Case):
    """2026-12-27-core-2: a replacement row (``replaces``) downloading under the name its old copy came in
    under must not be paired with that old copy's unit before the new files are audited."""

    GRAB = 1_000_000.0  # the moment the replacement's torrent was grabbed (wishlist ``checked_at``)

    def replacement(self, replaces, name=WWZ_NAME, grabbed=GRAB):
        self.downloaded(name=name)
        self.state.connection.execute("UPDATE wishlist SET replaces = ?, checked_at = ? WHERE asin = ?",
                                      (replaces, grabbed, WWZ))

    def stamp(self, path, when):
        self.state.connection.execute("UPDATE units SET updated_at = ? WHERE path = ?", (when, path))

    def test_the_replaced_ingest_unit_never_satisfies_its_own_replacement(self):
        """The finding: the old copy is ``ingest:<name>``, converted; the fresh copy downloads as <name>."""
        self.unit()  # the old copy, converted under the re-pinned ASIN and title
        self.replacement(replaces=WWZ_KEY)
        self.stamp(WWZ_KEY, self.GRAB + 60)  # even a row saved after the grab: it is the book replaced
        self.assertEqual(watcher.resolve_library(self.state), [])
        row = self.state.wishlist_get(WWZ)
        self.assertEqual((row["status"], row["note"]), (WISHLIST_DOWNLOADED, watcher.DOWNLOADED_NOTE))

    def test_the_replaced_key_inside_a_multi_book_download_pairs_nothing(self):
        """The fresh box set lands on the old rows: a converted sibling cannot speak for the replaced book."""
        self.unit(path="ingest:Box Set/Book 1", status="converted")
        self.unit(path="ingest:Box Set/Book 2", status="converted", asin="B0OTHER000", title="Other")
        self.replacement(replaces="ingest:Box Set/Book 2", name="Box Set")
        self.stamp("ingest:Box Set/Book 1", self.GRAB + 60)
        self.assertEqual(watcher.resolve_library(self.state), [])
        self.assertEqual(self.state.wishlist_get(WWZ)["status"], WISHLIST_DOWNLOADED)

    def test_an_old_unit_under_the_name_needs_evidence_it_is_the_new_download(self):
        """The replaced book is a library row; ``ingest:<name>`` is an older copy from before the grab
        (an adopted, still-seeding torrent). It counts only once a save after the grab says it was audited."""
        self.unit(path="Brooks/World War Z", asin=WWZ_REPIN, title="World War Z: The Complete Edition")
        self.unit()  # ingest:<name>, converted long ago
        self.stamp(WWZ_KEY, self.GRAB - 3600)
        self.replacement(replaces="Brooks/World War Z")
        self.assertEqual(watcher.resolve_library(self.state), [], "saved before the grab: the old copy")
        self.assertEqual(self.state.wishlist_get(WWZ)["status"], WISHLIST_DOWNLOADED)
        self.unit(status="held", output="", note="pick one")  # the new files are audited
        self.stamp(WWZ_KEY, self.GRAB + 60)
        self.assertEqual(watcher.resolve_library(self.state), [])
        self.assertEqual(self.state.wishlist_get(WWZ)["note"], "held - needs your decision\npick one")
        self.unit(status="converted")
        self.stamp(WWZ_KEY, self.GRAB + 120)
        self.assertEqual(watcher.resolve_library(self.state), [WWZ], "the fresh copy is in the library")

    def test_a_replacement_with_no_grab_time_has_no_evidence(self):
        self.unit(path="Brooks/World War Z", asin=WWZ_REPIN, title="World War Z: The Complete Edition")
        self.unit()
        self.replacement(replaces="Brooks/World War Z", grabbed=0)
        self.assertEqual(watcher.resolve_library(self.state), [])
        self.assertEqual(self.state.wishlist_get(WWZ)["status"], WISHLIST_DOWNLOADED)

    def test_an_ordinary_row_still_pairs_by_name_whenever_the_unit_was_saved(self):
        self.downloaded()
        self.unit()
        self.stamp(WWZ_KEY, 1.0)
        self.assertEqual(watcher.resolve_library(self.state), [WWZ])


class FakeClient:
    """A download client with no ``places`` (Deluge, Transmission, rTorrent)."""

    def __init__(self, places=None, progress=None):
        self._places, self._progress, self.logged_out = places, progress, False

    def progress(self, hashes):
        return {h: self._progress[h] for h in hashes if h in (self._progress or {})}

    def logout(self):
        self.logged_out = True


class PlacesClient(FakeClient):
    def places(self, hashes):
        return {h: self._places[h] for h in hashes if h in self._places}


class TestRecording(Case):
    def downloading(self, asin=WWZ, digest="a" * 40):
        self.state.wishlist_add({"asin": asin, "title": "World War Z", "authors": ["Max Brooks"]})
        self.state.wishlist_set_status(asin, WISHLIST_DOWNLOADING, torrent_hash=digest)

    def test_the_download_name_is_recorded_when_the_row_becomes_downloaded(self):
        self.downloading()
        client = PlacesClient(places={"a" * 40: {"save_path": "/downloads/audiobooks", "progress": 1.0,
                                                 "content_path": "/downloads/audiobooks/" + WWZ_NAME}})
        with mock.patch.object(watcher, "make_client", return_value=client):
            self.assertEqual(watcher.Watcher()._mark_downloaded(self.state), 1)
        row = self.state.wishlist_get(WWZ)
        self.assertEqual((row["status"], row["note"], row["download_name"]),
                         (WISHLIST_DOWNLOADED, watcher.DOWNLOADED_NOTE, WWZ_NAME))
        self.assertTrue(client.logged_out)

    def test_a_single_file_download_records_the_file_name(self):
        self.downloading()
        client = PlacesClient(places={"a" * 40: {"save_path": "/dl", "progress": 1.0,
                                                 "content_path": "/dl/World War Z.m4b"}})
        with mock.patch.object(watcher, "make_client", return_value=client):
            watcher.Watcher()._mark_downloaded(self.state)
        self.assertEqual(self.state.wishlist_get(WWZ)["download_name"], "World War Z.m4b")

    def test_an_unfinished_download_records_nothing(self):
        self.downloading()
        client = PlacesClient(places={"a" * 40: {"save_path": "/dl", "progress": 0.5,
                                                 "content_path": "/dl/" + WWZ_NAME}})
        with mock.patch.object(watcher, "make_client", return_value=client):
            self.assertEqual(watcher.Watcher()._mark_downloaded(self.state), 0)
        row = self.state.wishlist_get(WWZ)
        self.assertEqual((row["status"], row["download_name"]), (WISHLIST_DOWNLOADING, ""))

    def test_a_client_without_places_still_moves_the_row_and_records_no_name(self):
        self.downloading()
        client = FakeClient(progress={"a" * 40: 1.0})
        with mock.patch.object(watcher, "make_client", return_value=client):
            self.assertEqual(watcher.Watcher()._mark_downloaded(self.state), 1)
        row = self.state.wishlist_get(WWZ)
        self.assertEqual((row["status"], row["download_name"]), (WISHLIST_DOWNLOADED, ""))


class TestMigration(Case):
    def test_an_old_database_gains_an_empty_download_name(self):
        self.state.wishlist_add({"asin": WWZ, "title": "World War Z", "authors": ["Max Brooks"]})
        self.state.connection.execute("ALTER TABLE wishlist DROP COLUMN download_name")
        self.state.close()
        con = sqlite3.connect(pathlib.Path(self.dir.name) / "audiobind.db")
        self.assertNotIn("download_name", {r[1] for r in con.execute("PRAGMA table_info(wishlist)")})
        con.close()
        self.state = State(pathlib.Path(self.dir.name))
        self.assertEqual(self.state.wishlist_get(WWZ)["download_name"], "")


class TestRow(Case):
    def test_the_second_line_renders_as_its_own_line(self):
        self.downloaded()
        self.unit(status="held", output="", note="pick <one>")
        watcher.resolve_library(self.state)
        html = web._wishlist_row_html(self.state.wishlist_get(WWZ))
        self.assertIn("held - needs your decision<br>pick &lt;one&gt;", html)

    def test_a_one_line_note_renders_as_before(self):
        self.downloaded()
        html = web._wishlist_row_html(self.state.wishlist_get(WWZ))
        self.assertIn(f'<div class="ab-wl-note">{watcher.DOWNLOADED_NOTE}</div>', html)


if __name__ == "__main__":
    unittest.main()
