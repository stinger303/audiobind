"""2026-12-27-core-8: a malformed torrent listing is a failed read, never "the client lists nothing".

Transmission (``torrent-get``), Deluge (``core.get_torrents_status``) and rTorrent (``d.multicall2``)
turned an answer of the wrong shape into an empty listing (``else []`` / ``else {}``). The watcher then
read every ``downloading`` torrent as gone - two such cycles moved each row to "error" with MISSING_NOTE,
and an auto-retry searched again - and the budget counted zero unsatisfied snatches. Now an invalid
envelope raises ClientError (which every watcher read already treats as "leave the rows as they are");
only a valid, empty listing reads as empty.
"""

import json
import pathlib
import tempfile
import unittest
import xmlrpc.client
from unittest import mock

from audiobind import watcher
from audiobind.clients import base
from audiobind.clients.deluge import DelugeClient
from audiobind.clients.rtorrent import RTorrentClient
from audiobind.clients.transmission import TransmissionClient
from audiobind.state import WISHLIST_DOWNLOADING, State
from tests.test_client_deluge import FakeDeluge
from tests.test_client_rtorrent import FakeRTorrent
from tests.test_client_transmission import FakeTransmission

ASIN = "B002V8DH36"
HASH = "a" * 40


# ---------------------------------------------------------------------------- adapters on a bad listing
def transmission(listing_arguments=None, body=None):
    """A Transmission whose ``torrent-get`` answers ``arguments`` = ``listing_arguments``
    (or the raw ``body``)."""
    fake = FakeTransmission()
    fake.torrents = {HASH: {"hashString": HASH, "percentDone": 0.5, "uploadRatio": 0.2,
                            "labels": ["audiobooks"]}}
    real = fake.send

    def send(raw, headers):
        status, answer_headers, answer = real(raw, headers)
        if status == 200 and json.loads(raw)["method"] == "torrent-get":
            if body is not None:
                return 200, {}, body
            if listing_arguments is not None:
                return 200, {}, json.dumps({"result": "success", "arguments": listing_arguments}).encode()
        return status, answer_headers, answer

    client = TransmissionClient("http://transmission:9091", "tuser", "t pass")
    client._send = send
    return client


def deluge(result=None, override=True):
    """A Deluge whose ``core.get_torrents_status`` answers ``result``."""
    fake = FakeDeluge()
    fake.torrents = {HASH: {"progress": 50.0, "ratio": 0.2, "label": "audiobooks"}}
    real = fake.send

    def send(raw):
        request = json.loads(raw)
        if override and request["method"] == "core.get_torrents_status":
            fake.calls.append((request["method"], request["params"]))
            return 200, json.dumps({"result": result, "error": None, "id": request["id"]}).encode()
        return real(raw)

    client = DelugeClient("http://deluge:8112/", FakeDeluge.PASSWORD)
    client._send = send
    return client


def rtorrent(body=None):
    """An rTorrent whose ``d.multicall2`` answers the raw XML ``body``."""
    fake = FakeRTorrent()
    fake.torrents = {HASH.upper(): [HASH.upper(), "audiobooks", 500, 1000, 200]}
    real = fake.send

    def send(raw):
        _params, method = xmlrpc.client.loads(raw)
        if body is not None and method == "d.multicall2":
            return body
        return real(raw)

    client = RTorrentClient("scgi://rtorrent:5000")
    client._send = send
    return client


def xml_answer(value) -> bytes:
    return xmlrpc.client.dumps((value,), methodresponse=True).encode()


NO_PARAMS = b"<?xml version='1.0'?><methodResponse><params></params></methodResponse>"


def all_reads(client):
    """Every listing read the watcher makes, each on a fresh call."""
    yield "progress", lambda: client.progress([HASH])
    yield "incomplete", lambda: client.incomplete("audiobooks", 0.999)
    yield "snatch_state", lambda: client.snatch_state("audiobooks")


class TestMalformedListingsRaise(unittest.TestCase):
    def assert_every_read_raises(self, make, label):
        for what, read in all_reads(make()):
            with self.subTest(case=label, read=what):
                with self.assertRaises(base.ClientError) as ctx:
                    read()
                self.assertEqual(ctx.exception.kind, base.ERROR)

    def test_transmission(self):
        cases = {
            "no arguments": dict(body=b'{"result": "success"}'),
            "arguments a list": dict(body=b'{"result": "success", "arguments": []}'),
            "no torrents key": dict(listing_arguments={}),
            "torrents null": dict(listing_arguments={"torrents": None}),
            "torrents an object": dict(listing_arguments={"torrents": {}}),
            "torrents a string": dict(listing_arguments={"torrents": "none"}),
        }
        for label, kwargs in cases.items():
            self.assert_every_read_raises(lambda kwargs=kwargs: transmission(**kwargs), label)

    def test_deluge(self):
        for label, result in {"null": None, "a list": [], "a string": "x", "a number": 0}.items():
            self.assert_every_read_raises(lambda result=result: deluge(result), label)

    def test_rtorrent(self):
        cases = {"a string": xml_answer("none"), "a number": xml_answer(0), "a struct": xml_answer({}),
                 "no value": NO_PARAMS}
        for label, body in cases.items():
            self.assert_every_read_raises(lambda body=body: rtorrent(body), label)


class TestValidListingsStillRead(unittest.TestCase):
    """The other half of the contract: a valid listing - empty or not - is still a listing."""

    def test_a_valid_empty_listing_is_empty(self):
        for label, make in {
            "transmission": lambda: transmission(listing_arguments={"torrents": []}),
            "deluge": lambda: deluge({}),
            "rtorrent": lambda: rtorrent(xml_answer([])),
        }.items():
            client = make()
            with self.subTest(client=label):
                self.assertEqual(client.progress([HASH]), {})
                self.assertEqual(client.incomplete("audiobooks", 0.999), 0)
                self.assertEqual(client.snatch_state("audiobooks"), {})

    def test_a_valid_listing_still_reads(self):
        for label, make in {"transmission": transmission, "deluge": lambda: deluge(override=False),
                            "rtorrent": rtorrent}.items():
            client = make()
            with self.subTest(client=label):
                self.assertEqual(client.progress([HASH]), {HASH: 0.5})
                self.assertEqual(client.incomplete("audiobooks", 0.999), 1)
                self.assertEqual(client.snatch_state("audiobooks"), {HASH: (0.5, 0.2)})


# ---------------------------------------------------------------------------- the watcher end to end
class TestWatcherKeepsRowsOnAMalformedListing(unittest.TestCase):
    MALFORMED = {
        "transmission": lambda: transmission(listing_arguments={"torrents": None}),
        "deluge": lambda: deluge(None),
        "rtorrent": lambda: rtorrent(xml_answer("none")),
    }

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_two_malformed_reads_never_park_a_download_as_missing(self):
        for label, make in self.MALFORMED.items():
            with self.subTest(client=label):
                asin = ASIN
                self.state.wishlist_add({"asin": asin, "title": "World War Z", "authors": ["Max Brooks"]})
                self.state.wishlist_set_status(asin, WISHLIST_DOWNLOADING, torrent_hash=HASH, note="sent")
                w = watcher.Watcher()
                for _ in range(3):
                    summary: dict = {}
                    with mock.patch.object(watcher, "make_client", side_effect=lambda make=make: make()):
                        self.assertEqual(w._mark_downloaded(self.state, False, summary), 0)
                    self.assertNotIn("missing", summary)
                row = self.state.wishlist_get(asin)
                self.assertEqual((row["status"], row["note"]), (WISHLIST_DOWNLOADING, "sent"))
                self.assertEqual(w._missing_seen, {})

    def test_a_malformed_snatch_listing_makes_the_budget_unknown(self):
        for label, make in self.MALFORMED.items():
            with self.subTest(client=label):
                with mock.patch.object(watcher, "make_client", side_effect=lambda make=make: make()), \
                        mock.patch.object(watcher, "qbit_category", return_value="audiobooks"):
                    budget = watcher.Watcher()._budget(self.state, {})
                self.assertTrue(budget.unknown)
                self.assertEqual(budget.unsatisfied, 0)


if __name__ == "__main__":
    unittest.main()
