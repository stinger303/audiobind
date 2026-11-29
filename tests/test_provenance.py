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

from audiobind import catalog, daemon, encode, pipeline, watcher
from audiobind.catalog import Product
from audiobind.clients.base import ClientError
from audiobind.clients.qbittorrent import QbitClient
from audiobind.probe import Probe
from audiobind.state import State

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
                catalog, "search", side_effect=AssertionError("must not search")):
            for _ in range(5):
                pipeline.process_unit(self.state, unit, log=lambda *_: None, manual=True)
        self.assertEqual(self.state.get_asin_override(KEY), ASIN)
        self.assertIn("is gone", self.row().note)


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
