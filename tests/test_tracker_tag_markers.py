"""2026-12-22-core-13: an edition marker in a torrent's TAGS is evidence, like one in its name.

A poster often leaves the name plain ("World War Z") and says "Abridged" or "Summary" in the tag
line. ``parse_search`` read the tags into ``Torrent.tags`` but ``wrong_product`` only looked at the
name, so with no runtime on either side (the tracker's search lists none for most torrents) the
abridgment or summary was fetched at the strongest rank.

1. "Abridged" / "Summary" / "Box Set" in the tags rejects a plain-named candidate the row does not ask for
2. "Unabridged" in the tags is the ordinary reading and rejects nothing
3. a row that asks for the abridgment accepts a candidate whose tags say so
4. a plain candidate is still preferred over a tagged one in the same answer
"""

import unittest

from audiobind import tracker
from tests.test_wishlist_unabridged import book, pick
from tests.tracker_cfg import tracker_cfg


def tagged(tid, name, tags):
    row = book(tid, name)
    row["tags"] = tags
    return row


def row(title="World War Z", **extra):
    # no runtime evidence: the runtime gate cannot catch the edition, only the markers can
    return {"title": title, "authors": ["Max Brooks"], "hours": 0, "hours_source": "unknown", **extra}


class TestTagMarkers(unittest.TestCase):
    def setUp(self):
        patch = tracker_cfg("x")
        patch.start()
        self.addCleanup(patch.stop)

    def test_parse_search_keeps_the_tags(self):
        torrents = tracker.parse_search({"data": [tagged(1, "World War Z", "Abridged, Horror")]})
        self.assertEqual(torrents[0].tags, "Abridged, Horror")

    def test_an_abridged_tag_rejects_a_plain_name(self):
        torrent, why = pick(row(), tagged(1, "World War Z", "Abridged, Horror"))
        self.assertIsNone(torrent)
        self.assertIn("rejected", why)
        self.assertIn("abridged", why)

    def test_a_summary_tag_rejects_a_plain_name(self):
        torrent, why = pick(row(), tagged(1, "World War Z", "Nonfiction | Summary"))
        self.assertIsNone(torrent)
        self.assertIn("summary", why)

    def test_a_box_set_tag_rejects_a_plain_name(self):
        torrent, why = pick(row(), tagged(1, "World War Z", "Box Set"))
        self.assertIsNone(torrent)
        self.assertIn("box set", why)

    def test_an_unabridged_tag_rejects_nothing(self):
        torrent, _why = pick(row(), tagged(1, "World War Z", "Unabridged, Horror"))
        assert torrent is not None
        self.assertEqual(torrent.tid, "1")

    def test_a_row_that_asks_for_the_abridgment_takes_the_tagged_one(self):
        torrent, _why = pick(row("World War Z (Abridged)"), tagged(1, "World War Z", "Abridged"))
        assert torrent is not None
        self.assertEqual(torrent.tid, "1")

    def test_the_plain_release_wins_over_a_tagged_abridgment_listed_first(self):
        torrent, _why = pick(row(), tagged(1, "World War Z", "Abridged"), tagged(2, "World War Z", "Horror"))
        assert torrent is not None
        self.assertEqual(torrent.tid, "2")

    def test_wrong_product_reads_tags_directly(self):
        self.assertEqual(tracker.wrong_product(row(), "World War Z"), "")
        self.assertIn("abridged", tracker.wrong_product(row(), "World War Z", tags="Abridged"))


if __name__ == "__main__":
    unittest.main()
