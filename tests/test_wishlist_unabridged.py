"""WISHLIST-UNABRIDGED: the tracker pick must not fetch an abridged reading.

An abridged reading is typically half the length of the edition a wishlist row names, so a
runtime the tracker states is the one piece of edition evidence available BEFORE the download.
It used to be consulted only when the title scored short of TITLE_MATCH, which meant a
well-titled abridged rip won at the strongest rank with its stated length never read.

1. a stated runtime outside ``max_runtime_delta`` rejects EVERY candidate, however well titled
2. a stated runtime inside tolerance still passes, and silence on either side never vetoes
3. a name that says "Unabridged" outranks a silent name, and silence is never held against a release
4. a name that says "Abridged" is still rejected outright
"""

import json
import unittest

from audiobind import tracker
from tests.tracker_cfg import tracker_cfg
from tests.test_watcher import entry

ROW_HOURS = 12.15


def book(tid, name, hours=None, authors=("Max Brooks",), **kw):
    row = entry(tid, name, author=authors[0], **kw)
    row["author_info"] = json.dumps({str(i): a for i, a in enumerate(authors, 1)})
    row["name"] = name
    if hours is not None:
        row["runtime"] = f"{int(hours)}:{int(round((hours % 1) * 60)):02d}:00"
    return row


def pick(row, *entries, **kw):
    torrents = tracker.parse_search({"data": list(entries)})
    return tracker.select_candidate(row, torrents, **kw)


def row(**extra):
    return {"title": "World War Z", "authors": ["Max Brooks"], "hours": ROW_HOURS,
            "hours_source": "catalog", **extra}


class TestPickIsUnabridged(unittest.TestCase):
    def setUp(self):
        patch = tracker_cfg("x")
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_stated_runtime_far_short_of_the_row_is_rejected_however_well_titled(self):
        """The abridged reading: 5.98 h against a 12.15 h row, title scores 1.00."""
        torrent, why = pick(row(), book(1, "World War Z", hours=5.98))
        self.assertIsNone(torrent)
        self.assertIn("rejected", why)
        self.assertIn("not within", why)

    def test_a_stated_runtime_within_tolerance_is_taken(self):
        torrent, why = pick(row(), book(1, "World War Z", hours=12.2))
        assert torrent is not None
        self.assertEqual(torrent.tid, "1")

    def test_a_silent_torrent_is_not_rejected_for_silence(self):
        torrent, _why = pick(row(), book(1, "World War Z"))
        assert torrent is not None
        self.assertEqual(torrent.tid, "1")

    def test_a_row_whose_hours_are_not_evidence_cannot_reject_anything(self):
        torrent, _why = pick(row(hours_source="unknown"), book(1, "World War Z", hours=5.98))
        self.assertIsNotNone(torrent)

    def test_the_graphicaudio_abbreviation_is_another_edition(self):
        """Live 2026-12-06: "The Rose and the Thorn [GA]" won for the plain reading's row and,
        being already snatched, was adopted - so re-downloading the book fetched nothing."""
        plain = {"title": "The Rose and the Thorn", "authors": ["Michael J. Sullivan"],
                 "hours": 11.9, "hours_source": "catalog"}
        torrent, why = pick(plain, book(1, "The Rose and the Thorn [GA]", authors=("Michael J. Sullivan",)))
        self.assertIsNone(torrent)
        self.assertIn("GraphicAudio", why)
        ok, _why = pick(plain, book(2, "The Rose and the Thorn", authors=("Michael J. Sullivan",)))
        assert ok is not None
        self.assertEqual(ok.tid, "2")

    def test_a_bare_ga_is_not_a_marker(self):
        plain = {"title": "The Rose and the Thorn", "authors": ["Michael J. Sullivan"],
                 "hours": 11.9, "hours_source": "catalog"}
        torrent, _why = pick(plain, book(1, "The Rose and the Thorn GA", authors=("Michael J. Sullivan",)))
        assert torrent is not None
        self.assertEqual(torrent.tid, "1")

    def test_the_abridged_named_release_is_still_rejected(self):
        torrent, why = pick(row(), book(1, "World War Z (Abridged)"))
        self.assertIsNone(torrent)
        self.assertIn("abridged", why)

    def test_the_release_that_says_unabridged_wins_over_a_silent_one(self):
        torrent, _why = pick(row(), book(1, "World War Z"), book(2, "World War Z (Unabridged)"))
        assert torrent is not None
        self.assertEqual(torrent.tid, "2")

    def test_the_unabridged_release_wins_even_when_it_lists_later(self):
        torrent, _why = pick(row(), book(7, "World War Z (Unabridged)"), book(3, "World War Z"))
        assert torrent is not None
        self.assertEqual(torrent.tid, "7")

    def test_an_abridged_rip_never_beats_the_plain_one_by_saying_unabridged(self):
        """A title carrying both markers is still the wrong edition: the reject runs first."""
        torrent, why = pick(row(), book(1, "World War Z (Abridged) (Unabridged)"))
        self.assertIsNone(torrent)
        self.assertIn("abridged", why)


if __name__ == "__main__":
    unittest.main()
