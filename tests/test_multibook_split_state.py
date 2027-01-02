"""AB-MULTIBOOK-SPLIT: the stored splits (state.py)."""

import shutil
import tempfile
import unittest
from pathlib import Path

from audiobind.state import SOURCE_INGEST, SOURCE_LIBRARY, State

GROUPS = [{"name": "Hero", "files": ["h1.mp3", "h2.mp3"]}, {"name": "Well", "files": ["w1.mp3"]}]


class SplitStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.state = State(self.dir)

    def test_save_and_get(self):
        self.state.save_split("A/Pack", SOURCE_LIBRARY, GROUPS, "owner")
        got = self.state.get_split("A/Pack")
        self.assertEqual((got["folder"], got["source"], got["groups"], got["origin"]),
                         ("A/Pack", SOURCE_LIBRARY, GROUPS, "owner"))

    def test_none_when_nothing_is_stored(self):
        self.assertIsNone(self.state.get_split("A/Pack"))
        self.assertEqual(self.state.all_splits(), [])

    def test_source_is_part_of_the_key(self):
        self.state.save_split("Pack", SOURCE_LIBRARY, GROUPS, "auto")
        self.state.save_split("Pack", SOURCE_INGEST, GROUPS[:1], "auto")
        self.assertEqual(len(self.state.all_splits()), 2)
        self.assertEqual(self.state.get_split("Pack", SOURCE_INGEST)["groups"], GROUPS[:1])

    def test_save_replaces(self):
        self.state.save_split("Pack", SOURCE_LIBRARY, GROUPS, "auto")
        self.state.save_split("Pack", SOURCE_LIBRARY, GROUPS[1:], "owner")
        self.assertEqual(len(self.state.all_splits()), 1)
        self.assertEqual(self.state.get_split("Pack")["origin"], "owner")

    def test_clear(self):
        self.state.save_split("Pack", SOURCE_LIBRARY, GROUPS, "auto")
        self.assertTrue(self.state.clear_split("Pack"))
        self.assertFalse(self.state.clear_split("Pack"))
        self.assertIsNone(self.state.get_split("Pack"))

    def test_empty_groups_are_not_stored(self):
        blank = [{"name": "", "files": ["a"]}, {"name": "B", "files": []}]
        self.state.save_split("Pack", SOURCE_LIBRARY, blank)
        self.assertEqual(self.state.get_split("Pack")["groups"], [])

    def test_survives_reopening(self):
        self.state.save_split("Pack", SOURCE_LIBRARY, GROUPS, "auto")
        self.assertEqual(State(self.dir).get_split("Pack")["groups"], GROUPS)


if __name__ == "__main__":
    unittest.main()
