"""PROVENANCE: the app must not doubt a book it chose itself.

A wishlist download lands in /ingest under a release name. The claim map (qBittorrent's content_path
per wishlist torrent, normalised to the ingest root) names the ASIN we fetched; the unit is pinned to
it before any search, and the existing pin machinery grades it. Only the files contradicting the pin
(runtime, unreadable audio) or the catalogue entry vanishing can stop it.

The network is faked at the seams the rest of the suite uses: ``catalog`` (search/book/chapters),
``pipeline.probe`` (ffprobe), ``encode.encode`` (ffmpeg) and ``watcher.make_client`` (qBittorrent).
"""

import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audiobind import catalog, daemon, encode, pipeline, prefetch, provenance, watcher
from audiobind.catalog import Product
from audiobind.clients.base import ClientError
from audiobind.clients.qbittorrent import QbitClient
from audiobind.probe import Probe
from audiobind.state import State, UnitState

try:
    from test_ingest_pipeline import PipelineCase
except ImportError:
    from tests.test_ingest_pipeline import PipelineCase

ASIN = "B00QL85DFW"
OTHER = "B0OTHER0002"
H1, H2 = "a" * 40, "b" * 40
FOLDER = "Release.Group.Vegas.Nights.2014-GRP"
KEY = "ingest:" + FOLDER
SAVE = "/downloads/audiobooks"  # qBittorrent's own spelling of the folder Audiobind sees as /ingest

HELD_MESSAGE = ('Downloaded as "Private Vegas" (B00QL85DFW) - this file is 6.4h and that edition is 25.1h. '
                "Is this the right file?")


def audnex(asin=ASIN, title="Private Vegas", hours=6.4):
    return {"asin": asin, "title": title, "authors": [{"name": "James Patterson"}],
            "runtimeLengthMin": round(hours * 60), "language": "english"}


class FakeClient:
    """The slice of QbitClient the claim map reads."""

    def __init__(self, places=None, error=None):
        self._places, self._error, self.calls, self.logouts = places or {}, error, [], 0

    def places(self, hashes):
        self.calls.append(list(hashes))
        if self._error:
            raise self._error
        return {h: self._places[h] for h in hashes if h in self._places}

    def logout(self):
        self.logouts += 1


def place(folder=FOLDER, progress=1.0, save=SAVE):
    return {"save_path": save, "content_path": f"{save}/{folder}" if folder else save, "progress": progress}


class ProvenanceCase(PipelineCase):
    def setUp(self):
        super().setUp()
        for target, value in (("qbit_url", "http://qbt:8080"), ("client_kind", "qbittorrent")):
            patcher = mock.patch.object(watcher, target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.search_calls = []

    def want(self, asin=ASIN, title="Private Vegas", digest=H1, status="downloaded"):
        """A wishlist row the watcher has handed to qBittorrent."""
        self.state.wishlist_add({"asin": asin, "title": title, "authors": ["James Patterson"], "hours": 6.4})
        self.state.wishlist_set_status(asin, "downloading", torrent_hash=digest, expect="wanted")
        if status == "downloaded":
            self.state.wishlist_set_status(asin, "downloaded", expect="downloading")

    def scan_with(self, client, *, hours=6.4, edition_hours=6.4, book=None, files_hours=None, products=()):
        """One daemon scan with qBittorrent answering through ``client``."""
        probe = Probe(duration=(files_hours if files_hours is not None else hours / 2) * 3600, codec="mp3",
                      channels="2")

        def search(*args, **kwargs):
            self.search_calls.append(args)
            return list(products)

        def book_for(asin):
            if book is not None:
                return book(asin) if callable(book) else book
            return audnex(asin, hours=edition_hours) if asin == ASIN else {}

        with (
            mock.patch.object(watcher, "make_client", return_value=client),
            mock.patch.object(catalog, "search", side_effect=search),
            mock.patch.object(catalog, "book", side_effect=book_for),
            mock.patch.object(catalog, "book_strict", side_effect=book_for),
            mock.patch.object(catalog, "chapters", return_value=[]),
            mock.patch.object(pipeline, "probe", return_value=probe),
            mock.patch.object(encode, "probe_chapters", return_value=[]),
            mock.patch.object(encode, "encode", side_effect=self.fake_encode),
        ):
            return daemon.scan_once(self.state)

    def row(self, key=KEY):
        return self.state.get(key)


class TestClaimPinsTheUnit(ProvenanceCase):
    def test_a_claimed_path_pins_the_unit_and_the_match_reports_the_pinned_asin(self):
        self.add_torrent(FOLDER)
        self.want()
        self.scan_with(FakeClient({H1: place()}))
        self.assertEqual(self.state.get_asin_override(KEY), ASIN)
        self.assertEqual(self.row().asin, ASIN)
        self.assertEqual(json.loads(self.row().detail)["match"]["pinned"], True)
        self.assertEqual(self.search_calls, [])  # a pin never searches

    def test_the_pin_says_where_it_came_from(self):
        self.add_torrent(FOLDER)
        self.want()
        self.scan_with(FakeClient({H1: place()}))
        self.assertEqual(self.state.get_pin_source(KEY), "download")
        self.assertEqual(json.loads(self.row().detail)["match"]["pin_source"], "download")

    def test_a_crash_after_pinning_before_publication_is_retried_on_the_next_scan(self):
        self.add_torrent(FOLDER)
        self.want()
        client = FakeClient({H1: place()})
        with mock.patch.object(self, "fake_encode", side_effect=SystemExit("interrupted encode")):
            with self.assertRaises(SystemExit):
                self.scan_with(client)

        self.assertEqual(self.state.pending_publications(), [])
        self.assertEqual(self.state.get_asin_override(KEY), ASIN)
        self.assertEqual(self.state.get_pin_source(KEY), "download")
        self.assertEqual(self.row().status, "interrupted")
        self.state.close()
        self.state = State(self.root / "state")

        summary = self.scan_with(client)
        self.assertEqual(summary["converted"], 1)
        self.assertEqual(self.row().status, "converted")
        self.assertEqual(self.row().asin, ASIN)
        self.assertEqual(self.search_calls, [])

    def test_a_pinned_unit_with_a_matching_runtime_is_publishable_despite_a_poor_title(self):
        # the folder says nothing like the book; searched, it is a LOW/NONE review today
        self.add_torrent(FOLDER)
        self.want()
        junk = Product(asin=OTHER, title="Completely Different Book", authors=["Someone Else"], hours=6.4,
                       language="english")
        summary = self.scan_with(FakeClient({H1: place()}), products=(junk,))
        self.assertEqual(summary["converted"], 1)
        row = self.row()
        self.assertEqual((row.status, row.confidence, row.asin), ("converted", "HIGH", ASIN))
        self.assertEqual(len(self.encode_calls), 1)
        # converting settles the wishlist row: nothing is left to claim a later folder
        self.assertEqual(self.state.wishlist_all(), [])

    def test_a_claim_on_an_ancestor_folder_reaches_the_unit_inside_it(self):
        self.add_torrent(FOLDER + "/Disc 1", files=("01.mp3",))
        self.add_torrent(FOLDER + "/Disc 2", files=("02.mp3",))
        self.want()
        self.scan_with(FakeClient({H1: place()}), files_hours=3.2)
        self.assertEqual(self.state.get_asin_override("ingest:" + FOLDER), ASIN)

    def test_a_claim_over_several_books_pins_none_of_them(self):
        # one torrent folder holding two separate books: one ASIN cannot be both
        self.add_torrent(FOLDER + "/Book A", files=("a.mp3",))
        self.add_torrent(FOLDER + "/Book B", files=("b.mp3",))
        self.want()
        self.scan_with(FakeClient({H1: place()}), files_hours=3.2)
        self.assertEqual(self.state.all_asin_overrides(), {})

    def test_an_unfinished_torrent_claims_nothing(self):
        self.add_torrent(FOLDER)
        self.want(status="downloading")
        self.scan_with(FakeClient({H1: place(progress=0.4)}))
        self.assertEqual(self.state.get_asin_override(KEY), "")
        self.assertIsNone(self.row())
        self.assertEqual(self.search_calls, [])

    def test_incomplete_collection_defers_each_child_but_not_an_unrelated_folder(self):
        self.add_torrent(FOLDER + "/Book A", files=("a.mp3",))
        self.add_torrent(FOLDER + "/Book B", files=("b.mp3",))
        self.add_torrent(FOLDER + " Extra", files=("c.mp3",))
        self.want(status="downloading")
        summary = self.scan_with(FakeClient({H1: place(progress=0.4)}))
        self.assertEqual(summary["seen"], 1)
        self.assertIsNone(self.row(KEY + "/Book A"))
        self.assertIsNone(self.row(KEY + "/Book B"))
        self.assertIsNotNone(self.row(KEY + " Extra"))

    def test_incomplete_torrent_defers_only_itself_beside_a_part_named_download(self):
        # 2026-12-24-support-5: separate downloads at the ingest root are separate books, so an
        # unfinished "Book Disc 2" defers itself and never its finished neighbour "Book Disc 1"
        self.add_torrent("Book Disc 1", files=("a.mp3",))
        self.add_torrent("Book Disc 2", files=("b.mp3",))
        self.want(status="downloading")
        units = daemon.ingest.discover()
        self.assertEqual(sorted(Path(u.path).name for u in units), ["Book Disc 1", "Book Disc 2"])
        summary = self.scan_with(FakeClient({H1: place(folder="Book Disc 2", progress=0.4)}))
        self.assertEqual(summary["seen"], 1)
        self.assertIsNone(self.row("ingest:Book Disc 2"))
        self.assertIsNotNone(self.row("ingest:Book Disc 1"))

    def test_nearly_finished_torrent_waits_for_full_completion_and_all_files(self):
        self.add_torrent(FOLDER, files=("01.mp3",))
        self.want(status="downloading")
        partial = FakeClient({H1: place(progress=0.9995)})
        summary = self.scan_with(partial, files_hours=6.0)
        self.assertEqual(summary["converted"], 0)
        self.assertIsNone(self.row())
        self.assertEqual(self.encode_calls, [])

        # The final file appears while the client answers the completion query.
        complete = FakeClient({H1: place()})
        read_places = complete.places

        def finish(hashes):
            self.add_torrent(FOLDER, files=("02.mp3",))
            return read_places(hashes)

        with mock.patch.object(complete, "places", side_effect=finish):
            summary = self.scan_with(complete)
        self.assertEqual(summary["converted"], 1)
        self.assertEqual(len(self.encode_calls), 1)
        self.assertEqual(self.encode_calls[0]["unit"].n_files, 2)

    def test_known_incomplete_path_stays_deferred_when_client_cannot_confirm_completion(self):
        self.add_torrent(FOLDER)
        self.want(status="downloading")
        self.scan_with(FakeClient({H1: place(progress=0.4)}))
        for client in (FakeClient(error=ClientError("unavailable")), FakeClient()):
            self.scan_with(client)
            self.assertIsNone(self.row())
            self.assertEqual(self.encode_calls, [])
        self.assertEqual(self.scan_with(FakeClient({H1: place()}))["converted"], 1)

    def test_manual_force_and_owner_pin_cannot_convert_incomplete_torrent(self):
        self.add_torrent(FOLDER)
        self.want(status="downloading")
        self.state.set_asin_override(KEY, ASIN)
        unit = next(u for u in daemon.ingest.discover() if u.state_key == KEY)
        with (
            mock.patch.object(watcher, "make_client", return_value=FakeClient({H1: place(progress=0.5)})),
            mock.patch.object(pipeline, "audit_unit", side_effect=AssertionError("partial download audited")),
        ):
            pipeline.process_unit(self.state, unit, force=True, manual=True)
        self.assertEqual(self.encode_calls, [])

    def test_the_owner_pin_wins_and_is_never_marked_as_a_download(self):
        self.add_torrent(FOLDER)
        self.want()
        self.state.set_asin_override(KEY, OTHER)
        self.scan_with(FakeClient({H1: place()}), book=lambda a: audnex(a, "Owner Choice"))
        self.assertEqual(self.state.get_asin_override(KEY), OTHER)
        self.assertEqual(self.state.get_pin_source(KEY), "")

    def test_one_qbittorrent_read_per_scan_not_per_unit(self):
        self.add_torrent(FOLDER)
        self.add_torrent("Another.Folder.2020", files=("x.mp3",))
        self.want()
        client = FakeClient({H1: place()})
        self.scan_with(client)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(client.calls[0], [H1])
        self.assertGreaterEqual(client.logouts, 1)


class TestTheFilesContradictThePin(ProvenanceCase):
    def test_a_runtime_that_contradicts_the_pinned_edition_is_held_with_the_download_message(self):
        self.add_torrent(FOLDER)
        self.want()
        self.scan_with(FakeClient({H1: place()}), hours=6.4, edition_hours=25.1)
        row = self.row()
        self.assertEqual(row.status, "held")
        self.assertEqual(row.note, HELD_MESSAGE)
        self.assertEqual(self.encode_calls, [])
        self.assertNotIn("right book", row.note)
        self.assertNotIn("runtime 6.4h vs catalog", row.note)

    def test_unreadable_audio_is_held_and_the_note_says_so(self):
        self.add_torrent(FOLDER)
        self.want()
        bad = Probe(duration=0.0, codec="", channels="")
        unit = next(u for u in daemon.ingest.discover() if u.state_key == KEY)
        claims = pipeline_claims(self.state, [unit], FakeClient({H1: place()}))
        with (
            mock.patch.object(catalog, "book", side_effect=lambda a: audnex(a)),
            mock.patch.object(catalog, "chapters", return_value=[]),
            mock.patch.object(pipeline, "probe", return_value=bad),
        ):
            pipeline.process_unit(self.state, unit, log=lambda *_: None, claims=claims)
        row = self.row()
        self.assertEqual(row.status, "held")
        self.assertTrue(row.note.startswith('Downloaded as "Private Vegas" (B00QL85DFW) - '), row.note)
        self.assertIn("could not be read", row.note)
        self.assertNotIn("right book", row.note)
        self.assertEqual(self.state.get_asin_override(KEY), ASIN)

    def test_a_delisted_asin_keeps_the_pin_and_holds_instead_of_searching(self):
        self.add_torrent(FOLDER)
        self.want()
        junk = Product(asin=OTHER, title="Vegas Nights", authors=["Someone"], hours=6.4, language="english")
        self.scan_with(FakeClient({H1: place()}), book=lambda a: {}, products=(junk,))
        row = self.row()
        self.assertEqual(row.status, "held")
        self.assertIn(f"the catalogue entry we downloaded ({ASIN}) is gone", row.note)
        self.assertEqual(self.state.get_asin_override(KEY), ASIN)
        self.assertEqual(self.search_calls, [])

    def test_a_delisted_pin_never_gives_up_into_a_search(self):
        # the owner's dead pin is abandoned after PIN_GIVE_UP_AFTER checks; the app's own never is
        self.add_torrent(FOLDER)
        self.want()
        self.scan_with(FakeClient({H1: place()}), book=lambda a: {})
        unit = next(u for u in daemon.ingest.discover() if u.state_key == KEY)
        with mock.patch.object(catalog, "book", return_value={}), mock.patch.object(
                catalog, "book_strict", return_value={}), mock.patch.object(
                catalog, "search", side_effect=AssertionError("must not search")), mock.patch.object(
                watcher, "make_client", return_value=FakeClient({H1: place()})):
            for _ in range(5):
                pipeline.process_unit(self.state, unit, log=lambda *_: None, manual=True)
        self.assertEqual(self.state.get_asin_override(KEY), ASIN)
        self.assertIn("is gone", self.row().note)


class TestCatalogueOutageIsNotADelisting(ProvenanceCase):
    """The catalogue client answers {} for both an outage and a delisting; the pin must tell them apart."""

    def scan_over_the_wire(self, wire):
        """A scan whose catalogue lookups go through the real client, with ``wire`` as the network."""
        probe = Probe(duration=3.2 * 3600, codec="mp3", channels="2")
        with (
            mock.patch.object(watcher, "make_client", return_value=FakeClient({H1: place()})),
            mock.patch.object(catalog._json_opener, "open", side_effect=wire),
            mock.patch.object(catalog.time, "sleep"),
            mock.patch.object(catalog, "search", return_value=[]),
            mock.patch.object(catalog, "chapters", return_value=[]),
            mock.patch.object(pipeline, "probe", return_value=probe),
            mock.patch.object(encode, "probe_chapters", return_value=[]),
            mock.patch.object(encode, "encode", side_effect=self.fake_encode),
        ):
            return daemon.scan_once(self.state)

    def test_a_transport_failure_is_retryable_and_never_says_gone(self):
        import urllib.error

        self.add_torrent(FOLDER)
        self.want()
        self.scan_over_the_wire(urllib.error.URLError("connection refused"))
        row = self.row()
        self.assertNotIn("is gone", row.note)
        self.assertIn("could not be reached", row.note)
        self.assertIn("retried", row.note)
        self.assertNotEqual(row.status, "held")
        self.assertFalse(prefetch.already_decided(row))
        self.assertEqual(self.state.get_asin_override(KEY), ASIN)
        self.assertEqual(self.state.get_pin_source(KEY), "download")

    def test_the_next_scan_after_the_outage_converts_the_book(self):
        import urllib.error

        self.add_torrent(FOLDER)
        self.want()
        self.scan_over_the_wire(urllib.error.URLError("connection refused"))
        self.assertNotEqual(self.row().status, "held")

        class Reply:
            def __init__(self, body):
                self.body = body
                self.headers = {}

            def read(self, n=-1):
                return self.body

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        self.scan_over_the_wire(lambda *a, **k: Reply(json.dumps(audnex()).encode()))
        self.assertIn(self.row().status, ("converted", "ready"))

    def test_a_well_formed_missing_asin_still_holds_as_gone(self):
        import urllib.error

        self.add_torrent(FOLDER)
        self.want()
        missing = urllib.error.HTTPError("http://audnex/books/x", 404, "Not Found", {}, None)
        self.addCleanup(missing.close)
        self.scan_over_the_wire(missing)
        row = self.row()
        self.assertEqual(row.status, "held")
        self.assertIn(f"the catalogue entry we downloaded ({ASIN}) is gone", row.note)
        self.assertEqual(self.state.get_asin_override(KEY), ASIN)


class TestMatchCopySaysWhoPinned(unittest.TestCase):
    def cell(self, pin_source):
        from audiobind import web
        from audiobind.state import UnitState

        unit = UnitState(path="ingest:x", status="converted", confidence="HIGH")
        return web.match_cell(unit, {}, {}, ASIN, pin_source=pin_source)

    def test_a_download_pin_is_worded_as_the_apps_own_choice(self):
        html, title = self.cell("download")
        self.assertIn("Downloaded by Audiobind", html)
        self.assertEqual(title, "Downloaded by Audiobind \u00b7 High Confidence")
        self.assertNotIn("(you set it)", html + title)

    def test_an_operator_pin_still_says_you_set_it(self):
        html, title = self.cell("")
        self.assertIn("Current ASIN", html)
        self.assertEqual(title, f"Current ASIN {ASIN} (you set it) \u00b7 High Confidence")

    def test_the_detail_panel_says_audiobind_fetched_it_for_the_wishlist(self):
        from audiobind import web
        from audiobind.state import UnitState

        unit = UnitState(path="ingest:x", status="converted", confidence="HIGH", asin=ASIN,
                         title="Private Vegas")
        match = {"asin": ASIN, "title": "Private Vegas", "pinned": True, "score": 1.0, "title_sim": 1.0,
                 "author_sim": 1.0, "hours": 6.4}
        mine = web.evidence_html(unit, {"match": dict(match, pin_source="download")}, [])
        theirs = web.evidence_html(unit, {"match": match}, [])
        self.assertIn("fetched for your wishlist", mine)
        self.assertNotIn("You set this ASIN yourself", mine)
        self.assertIn("You set this ASIN yourself", theirs)


class TestTwoRowsOnePath(ProvenanceCase):
    def test_two_wishlist_rows_claiming_one_path_pin_nothing_and_hold_naming_both(self):
        self.add_torrent(FOLDER)
        self.want(ASIN, "Private Vegas", H1)
        self.want(OTHER, "Vegas Nights", H2)
        self.scan_with(FakeClient({H1: place(), H2: place()}))
        row = self.row()
        self.assertEqual(self.state.get_asin_override(KEY), "")
        self.assertEqual(row.status, "held")
        self.assertIn(ASIN, row.note)
        self.assertIn(OTHER, row.note)
        self.assertEqual(self.encode_calls, [])
        self.assertEqual(self.search_calls, [])

    def test_one_torrent_for_two_rows_is_the_same_conflict(self):
        self.add_torrent(FOLDER)
        self.want(ASIN, "Private Vegas", H1)
        self.want(OTHER, "Vegas Nights", H1)
        self.scan_with(FakeClient({H1: place()}))
        self.assertEqual(self.state.get_asin_override(KEY), "")
        self.assertEqual(self.row().status, "held")


class TestClaimsInsideAGroupedUnit(ProvenanceCase):
    """2026-12-23-matching-14: claims on part folders inside a grouped unit are weighed against the
    files the unit owns - two ASINs across one book's parts are a conflict, never a name match."""

    def assert_held_naming_both(self, key):
        row = self.state.get(key)
        self.assertEqual(row.status, "held")
        self.assertIn(ASIN, row.note)
        self.assertIn(OTHER, row.note)
        self.assertEqual(self.state.get_asin_override(key), "")
        self.assertEqual(self.encode_calls, [])
        self.assertEqual(self.search_calls, [])

    def test_part_named_downloads_at_the_ingest_root_each_pin_their_own_claim(self):
        # 2026-12-24-support-5: "Book Disc 1" and "Book Disc 2" side by side are two downloads, not one
        # grouped unit keyed on the ingest root: each claim pins its own download, with no conflict
        self.add_torrent("Book Disc 1", files=("a.mp3",))
        self.add_torrent("Book Disc 2", files=("b.mp3",))
        units = daemon.ingest.discover()
        self.assertEqual(sorted(u.state_key for u in units), ["ingest:Book Disc 1", "ingest:Book Disc 2"])
        self.assertTrue(all(not u.multi_part and not u.key for u in units))
        self.want(ASIN, "Private Vegas", H1)
        self.want(OTHER, "Vegas Nights", H2)
        self.scan_with(FakeClient({H1: place("Book Disc 1"), H2: place("Book Disc 2")}), files_hours=3.2)
        self.assertEqual(self.state.get_asin_override("ingest:Book Disc 1"), ASIN)
        self.assertEqual(self.state.get_asin_override("ingest:Book Disc 2"), OTHER)
        for key in ("ingest:Book Disc 1", "ingest:Book Disc 2"):
            note = self.state.get(key).note
            self.assertFalse(ASIN in note and OTHER in note, note)

    def test_part_folders_of_one_torrent_folder_claimed_by_two_asins_are_held(self):
        self.add_torrent(FOLDER + "/Disc 1", files=("01.mp3",))
        self.add_torrent(FOLDER + "/Disc 2", files=("02.mp3",))
        self.want(ASIN, "Private Vegas", H1)
        self.want(OTHER, "Vegas Nights", H2)
        self.scan_with(FakeClient({H1: place(FOLDER + "/Disc 1"), H2: place(FOLDER + "/Disc 2")}),
                       files_hours=3.2)
        self.assert_held_naming_both(KEY)

    def test_a_folder_claim_contradicted_by_a_claim_on_one_of_its_parts_is_held(self):
        self.add_torrent(FOLDER + "/Disc 1", files=("01.mp3",))
        self.add_torrent(FOLDER + "/Disc 2", files=("02.mp3",))
        self.want(ASIN, "Private Vegas", H1)
        self.want(OTHER, "Vegas Nights", H2)
        self.scan_with(FakeClient({H1: place(), H2: place(FOLDER + "/Disc 2")}), files_hours=3.2)
        self.assert_held_naming_both(KEY)

    def test_one_claim_on_one_part_pins_nothing_and_matches_by_name_as_before(self):
        # 2026-12-24-support-5: parts group inside a download only, so the grouped unit lives there
        self.add_torrent(FOLDER + "/Disc 1", files=("01.mp3",))
        self.add_torrent(FOLDER + "/Disc 2", files=("02.mp3",))
        key = daemon.ingest.discover()[0].state_key
        self.assertEqual(key, KEY)
        self.want()
        self.scan_with(FakeClient({H1: place(FOLDER + "/Disc 1")}), files_hours=3.2)
        self.assertEqual(self.state.get_asin_override(key), "")
        self.assertNotEqual(self.state.get(key).status, "held")
        self.assertNotEqual(self.search_calls, [])

    def test_a_claim_on_a_sibling_units_part_does_not_reach_this_unit(self):
        # two books side by side in one torrent folder: a claim on one book's folder is not the other's
        self.add_torrent(FOLDER + "/Book A", files=("a.mp3",))
        self.add_torrent(FOLDER + "/Book B", files=("b.mp3",))
        self.want()
        self.scan_with(FakeClient({H1: place(FOLDER + "/Book A")}), files_hours=3.2)
        self.assertEqual(self.state.get_asin_override(KEY + "/Book A"), ASIN)
        self.assertEqual(self.state.get_asin_override(KEY + "/Book B"), "")
        self.assertNotEqual(self.state.get(KEY + "/Book B").status, "held")


class TestNoClaimChangesNothing(ProvenanceCase):
    def snapshot(self):
        row = dataclasses.asdict(self.row())
        row.pop("updated_at", None)
        return row

    def scan_plain(self, client=None):
        junk = Product(asin=OTHER, title="Vegas Nights", authors=["Release Group"], hours=6.4,
                       language="english")
        return self.scan_with(client or FakeClient(), products=(junk,),
                              book=lambda a: audnex(a, "Vegas Nights"))

    def test_a_folder_nobody_claimed_is_byte_identical_to_today(self):
        self.add_torrent(FOLDER)
        # baseline: nothing on the wishlist, so nothing is asked of qBittorrent at all
        self.scan_plain()
        baseline = self.snapshot()
        self.state.delete(KEY)

        # wishlist rows exist, but their torrents wrote somewhere else
        self.want(ASIN, "Private Vegas", H1)
        client = FakeClient({H1: place(folder="Some Other Torrent")})
        self.scan_plain(client)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(self.snapshot(), baseline)
        self.assertNotIn("pin_source", json.loads(baseline["detail"])["match"])
        self.assertEqual(self.state.get_asin_override(KEY), "")

    def test_no_wishlist_download_means_no_qbittorrent_call(self):
        self.add_torrent(FOLDER)
        client = FakeClient()
        self.scan_plain(client)
        self.assertEqual(client.calls, [])


class TestQbittorrentUnavailable(ProvenanceCase):
    def test_an_unreachable_qbittorrent_gives_an_empty_map_one_log_line_and_ingest_goes_on(self):
        self.add_torrent(FOLDER)
        self.add_torrent("Another.Folder.2020", files=("x.mp3",))
        self.want()
        client = FakeClient(error=ClientError("qBittorrent could not be reached", kind="unavailable"))
        with self.assertLogs("audiobind", level="INFO") as logs:
            summary = self.scan_with(client)
        lines = [m for m in logs.output if "provenance" in m]
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(self.state.get_asin_override(KEY), "")
        self.assertGreaterEqual(summary["seen"], 2)  # ingest was not blocked
        self.assertIsNotNone(self.row())

    def test_a_missing_qbittorrent_setting_is_an_empty_map_and_one_line(self):
        self.add_torrent(FOLDER)
        self.want()
        client = FakeClient({H1: place()})
        with (
            mock.patch.object(watcher, "qbit_url", return_value=""),
            self.assertLogs("audiobind", level="INFO") as logs,
        ):
            self.scan_with(client)
        self.assertEqual(client.calls, [])
        self.assertEqual(len([m for m in logs.output if "provenance" in m]), 1)
        self.assertEqual(self.state.get_asin_override(KEY), "")


class TestIncompleteTorrentOutlivesItsWishlistRow(ProvenanceCase):
    """2026-12-27-core-1: a torrent still downloading stays deferred after its wishlist row goes - the
    row removed because another copy reached the library, or re-queued - until qBittorrent reports it
    complete. Before the fix the next scan read only claiming rows and published the partial files."""

    def another_copy_reaches_the_library(self):
        self.state.save(UnitState(path="James Patterson/Private Vegas", status="converted",
                                  title="Private Vegas", author="James Patterson", asin=ASIN,
                                  output="/output/x.m4b"))
        watcher.resolve_library(self.state)  # a scan runs it too; either way the row goes
        self.assertIsNone(self.state.wishlist_get(ASIN))

    def assert_deferred(self, client):
        summary = self.scan_with(client)
        self.assertIsNone(self.row(), "a partial download was ingested")
        self.assertEqual(self.encode_calls, [])
        return summary

    def test_a_recorded_incomplete_path_stays_deferred_after_resolve_library_removes_the_row(self):
        self.add_torrent(FOLDER)
        self.want(status="downloading")
        self.assert_deferred(FakeClient({H1: place(progress=0.4)}))  # the incomplete path is recorded
        self.another_copy_reaches_the_library()
        still = FakeClient({H1: place(progress=0.6)})
        self.assert_deferred(still)
        self.assertEqual(still.calls, [[H1]], "the orphaned torrent is still asked about, once")
        for client in (FakeClient(), FakeClient(error=ClientError("unavailable"))):
            self.assert_deferred(client)  # no answer about it is not a confirmation
        self.scan_with(FakeClient({H1: place()}))
        self.assertIsNotNone(self.row(), "a complete torrent is ingested again")
        self.assertEqual(self.state.get_asin_override(KEY), "", "a torrent without a row pins nothing")
        after = FakeClient({H1: place()})
        self.scan_with(after)
        self.assertEqual(after.calls, [], "a confirmed torrent is no longer watched")

    def test_a_row_removed_before_any_scan_saw_its_torrent_still_defers(self):
        self.add_torrent(FOLDER)
        self.want(status="downloading")
        self.assertTrue(self.state.wishlist_remove(ASIN))
        self.assert_deferred(FakeClient({H1: place(progress=0.2)}))

    def test_a_requeued_row_leaves_its_unfinished_torrent_deferred(self):
        self.add_torrent(FOLDER)
        self.want(status="downloading")
        self.assertTrue(self.state.wishlist_requeue(ASIN))
        self.assert_deferred(FakeClient({H1: place(progress=0.2)}))

    def test_a_row_that_gets_another_torrent_keeps_the_first_one_watched(self):
        self.add_torrent(FOLDER)
        self.want(status="downloading")
        self.assertTrue(self.state.wishlist_requeue(ASIN))
        self.assertTrue(self.state.wishlist_set_status(ASIN, "downloading", torrent_hash=H2, expect="wanted"))
        client = FakeClient({H1: place(progress=0.3), H2: place(folder="Elsewhere", progress=0.3)})
        self.assert_deferred(client)
        self.assertEqual(sorted(client.calls[0]), [H1, H2])

    def test_a_handoff_whose_row_was_removed_watches_the_accepted_torrent(self):
        self.add_torrent(FOLDER)
        self.state.wishlist_add({"asin": ASIN, "title": "Private Vegas", "authors": ["James Patterson"]})
        self.assertTrue(self.state.begin_tracker_handoff(ASIN, {"tid": "1"}))
        self.assertTrue(self.state.wishlist_remove(ASIN))
        self.state.settle_tracker_handoff(ASIN, "downloading", "sent", H1)
        self.assert_deferred(FakeClient({H1: place(progress=0.2)}))

    def test_a_finished_download_is_not_watched_after_its_row_moves_on(self):
        self.add_torrent(FOLDER)
        self.want()
        self.scan_with(FakeClient({H1: place()}))
        self.assertEqual(self.state.get_asin_override(KEY), ASIN)
        self.another_copy_reaches_the_library()
        client = FakeClient({H1: place()})
        self.scan_with(client)
        self.assertEqual(client.calls, [[H1]], "asked once, to confirm it is complete")
        again = FakeClient({H1: place()})
        self.scan_with(again)
        self.assertEqual(again.calls, [])


class TestTorrentAddedDuringAScan(ProvenanceCase):
    """2026-12-29-core-3: the scan reads the client before it lists the ingest folder. A torrent the
    watcher hands to qBittorrent in between was in no claim map, so its first playable track was
    converted as the whole book and that row blocked the complete download later."""

    def added_while_listing(self, files=("01.mp3",)):
        """discover() runs just after the watcher added the torrent and recorded its hash."""
        real = daemon.ingest.discover

        def discover():
            self.add_torrent(FOLDER, files=files)
            self.want(status="downloading")
            return real()

        return mock.patch.object(daemon.ingest, "discover", side_effect=discover)

    def test_a_torrent_added_before_the_folder_is_listed_waits_for_completion(self):
        client = FakeClient({H1: place(progress=0.3)})
        with self.added_while_listing():
            summary = self.scan_with(client)
        self.assertIsNone(self.row(), "a partial download was checked as a book")
        self.assertEqual(self.encode_calls, [])
        self.assertEqual(summary["converted"], 0)
        self.assertEqual(client.calls, [[H1]], "the new torrent is asked about once")
        # the next scan still defers it, then converts it once the client says it is complete
        self.scan_with(FakeClient({H1: place(progress=0.8)}))
        self.assertIsNone(self.row())
        self.add_torrent(FOLDER, files=("02.mp3",))
        self.assertEqual(self.scan_with(FakeClient({H1: place()}))["converted"], 1)
        self.assertEqual(self.encode_calls[0]["unit"].n_files, 2)

    def test_a_torrent_that_finishes_after_the_first_read_is_relisted_before_conversion(self):
        complete = FakeClient({H1: place()})
        read_places = complete.places

        def finish(hashes):
            self.add_torrent(FOLDER, files=("02.mp3",))  # the last file lands as the client answers
            return read_places(hashes)

        with self.added_while_listing(), mock.patch.object(complete, "places", side_effect=finish):
            summary = self.scan_with(complete)
        self.assertEqual(summary["converted"], 1)
        self.assertEqual(len(self.encode_calls), 1)
        self.assertEqual(self.encode_calls[0]["unit"].n_files, 2, "converted from the first listing")
        self.assertEqual(self.state.get_asin_override(KEY), ASIN)

    def test_a_hash_recorded_after_listing_still_defers_the_book_when_its_turn_comes(self):
        # the files were on disk when the folder was listed; the hash landed while a book before it ran
        self.add_torrent("Another.Folder.2020", files=("x.mp3",))
        self.add_torrent(FOLDER, files=("01.mp3",))
        real = daemon.process_unit

        def process(state, unit, **kw):
            audit = real(state, unit, **kw)
            if unit.state_key == "ingest:Another.Folder.2020":
                self.want(status="downloading")
            return audit

        client = FakeClient({H1: place(progress=0.3)})
        with mock.patch.object(daemon, "process_unit", side_effect=process):
            self.scan_with(client)
        self.assertIsNotNone(self.row("ingest:Another.Folder.2020"))
        self.assertIsNone(self.row(), "a partial download was checked as a book")
        self.assertEqual(client.calls, [[H1]])

    def test_a_failed_second_read_keeps_the_claims_already_read(self):
        self.want()
        claims = provenance.Claims(self.state)
        with mock.patch.object(watcher, "make_client", return_value=FakeClient({H1: place()})):
            claims.load()
        self.want(asin=OTHER, title="Other", digest=H2, status="downloading")
        down = FakeClient(error=ClientError("unavailable"))
        with mock.patch.object(watcher, "make_client", return_value=down):
            self.assertFalse(claims.refresh())
            self.assertFalse(claims.refresh(), "asked once, not once per book")
        self.assertEqual(len(down.calls), 1)
        self.assertEqual(list(claims.by_path), [FOLDER])

    def test_no_new_torrent_means_no_second_client_read(self):
        self.add_torrent(FOLDER)
        self.add_torrent("Another.Folder.2020", files=("x.mp3",))
        self.want(status="downloading")
        client = FakeClient({H1: place(progress=0.5)})
        self.scan_with(client)
        self.assertEqual(client.calls, [[H1]])


class TestStorage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = State(Path(self.tmp.name))
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.state.close)

    def test_an_owner_pin_replaces_a_download_pin_marker(self):
        self.state.set_asin_override("ingest:X", ASIN, source="download")
        self.assertEqual(self.state.get_pin_source("ingest:X"), "download")
        self.state.set_asin_override("ingest:X", OTHER)
        self.assertEqual((self.state.get_asin_override("ingest:X"), self.state.get_pin_source("ingest:X")),
                         (OTHER, ""))

    def test_a_new_download_pin_row_is_not_skipped_by_an_ordinary_scan(self):
        # 2026-12-20-core-6: the pin is committed before conversion; if the process dies there the
        # row it inserted is all that is left, and a normal scan must still pick the unit up again
        self.state.set_asin_override("ingest:new", ASIN, source="download")
        self.assertFalse(prefetch.already_decided(self.state.get("ingest:new")))
        # an operator's pin on an unseen path keeps the review row it always made
        self.state.set_asin_override("ingest:owner", ASIN)
        self.assertTrue(prefetch.already_decided(self.state.get("ingest:owner")))

    def test_legacy_unaudited_download_pin_is_reopened_without_reopening_reviews(self):
        self.state.set_asin_override("ingest:unfinished", ASIN, source="download")
        # The old pin insert created a bare review row with no audit evidence.
        self.state.connection.execute("UPDATE units SET status='review' WHERE path='ingest:unfinished'")
        self.state.save(UnitState(path="ingest:reviewed", status="review", confidence="LOW"))
        self.state.set_asin_override("ingest:reviewed", ASIN, source="download")
        self.state.set_asin_override("ingest:owner", ASIN)

        self.state.close()
        self.state = State(Path(self.tmp.name))
        self.addCleanup(self.state.close)
        statuses = dict(self.state.connection.execute("SELECT path,status FROM units"))
        self.assertEqual(statuses, {
            "ingest:unfinished": "interrupted", "ingest:reviewed": "review", "ingest:owner": "review",
        })

    def test_unlocking_the_asin_clears_the_marker_with_the_pin(self):
        self.state.set_asin_override("ingest:X", ASIN, source="download")
        self.state.lock_fields("ingest:X", ["asin"])
        self.assertTrue(self.state.unlock_field("ingest:X", "asin"))
        self.assertEqual((self.state.get_asin_override("ingest:X"), self.state.get_pin_source("ingest:X")),
                         ("", ""))


class TestQbitPlaces(unittest.TestCase):
    def test_places_reads_content_paths_for_the_hashes_asked_in_one_request(self):
        client = QbitClient("http://qbt:8080", "u", "p")
        asked = []

        def info(query):
            asked.append(query)
            return [{"hash": H1.upper(), "save_path": SAVE, "content_path": SAVE + "/Book", "progress": 1.0},
                    {"hash": H2, "save_path": SAVE, "content_path": SAVE + "/Other", "progress": "x"},
                    "junk"]

        client._info = info
        got = client.places([H1, H2, ""])
        self.assertEqual(asked, [{"hashes": f"{H1}|{H2}"}])
        self.assertEqual(got[H1], {"save_path": SAVE, "content_path": SAVE + "/Book", "progress": 1.0})
        self.assertEqual(got[H2]["progress"], 0.0)
        self.assertEqual(client.places([]), {})
        self.assertEqual(len(asked), 1)


def pipeline_claims(state, units, client):
    """A claim map built the way the daemon builds it, with ``client`` standing in for qBittorrent."""
    from audiobind import provenance

    with mock.patch.object(watcher, "make_client", return_value=client):
        claims = provenance.Claims(state, units)
        claims.load()
    return claims


if __name__ == "__main__":
    unittest.main()
