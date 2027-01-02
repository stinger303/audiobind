"""AB-MULTIBOOK-SPLIT: the audit hook and the scan that emits the books (pipeline.py, daemon.py)."""

import os
import pathlib
import unittest
from unittest import mock

from audiobind import catalog, drift, ingest, matching, pipeline, units
from audiobind.config import CONFIG
from audiobind.probe import Probe
from audiobind.state import SOURCE_INGEST

try:
    from test_ingest_discovery import touch
    from test_ingest_pipeline import PHM, PipelineCase
except ImportError:
    from tests.test_ingest_discovery import touch
    from tests.test_ingest_pipeline import PHM, PipelineCase

HERO = ["Hero ch1.mp3", "Hero ch2.mp3", "Hero ch3.mp3"]
WELL = ["Well ch1.mp3", "Well ch2.mp3"]


def album_tags(path):
    """Tags by file name: the Hero files are one album, the Well files another."""
    return {"album": "Hero" if os.path.basename(path).startswith("Hero") else "Well"}


class AuditHookTests(unittest.TestCase):
    """audit_unit(): a flat folder that matched nothing and splits cleanly is not a COLLECTION."""

    def audit(self, names, tags, hours=9.0, match=None, allow_split=True, asin="", ok=True):
        unit = units.BookUnit(path="/b/Pack", name="Pack", parent="/b",
                              parts=[units.Part(name="Pack", files=[f"/b/Pack/{n}" for n in names])])
        self.tag_reads = []

        def read(path):
            self.tag_reads.append(path)
            return tags(path)

        with (
            mock.patch.object(CONFIG, "library_root", pathlib.Path("/b")),
            mock.patch.object(pipeline, "probe",
                              return_value=Probe(duration=hours * 3600 if ok else 0.0, codec="mp3",
                                               channels="2")),
            mock.patch.object(pipeline, "probe_tags", side_effect=read),
            mock.patch.object(matching, "match_unit", return_value=match or matching.Match()),
            mock.patch.object(catalog, "chapters", return_value=[]),
        ):
            return pipeline.audit_unit(unit, asin, allow_split=allow_split)

    def test_an_unmatched_flat_folder_that_splits_is_not_a_collection(self):
        audit = self.audit(HERO + WELL, album_tags)
        self.assertEqual([name for name, _files in audit.split], ["Hero", "Well"])
        self.assertNotEqual(audit.confidence, "COLLECTION")
        self.assertEqual(len(self.tag_reads), 5)  # one read per file

    def test_the_same_folder_without_the_split_is_the_collection_hold(self):
        audit = self.audit(HERO + WELL, album_tags, allow_split=False)
        self.assertEqual((audit.confidence, audit.split, self.tag_reads), ("COLLECTION", [], []))

    def test_a_clean_high_match_is_never_split(self):
        high = matching.Match(confidence="HIGH", title_only=True)
        audit = self.audit(HERO + WELL, album_tags, match=high, hours=1.0)
        self.assertEqual((audit.confidence, audit.split, self.tag_reads), ("HIGH", [], []))
        # even where today's rules turn it into a collection hold, the detector does not run
        held = self.audit(HERO + WELL, album_tags, match=high)
        self.assertEqual((held.split, self.tag_reads), ([], []))

    def test_a_medium_match_is_never_split(self):
        medium = matching.Match(confidence="MEDIUM", title_only=True)
        audit = self.audit(HERO + WELL, album_tags, match=medium)
        self.assertEqual((audit.split, self.tag_reads), ([], []))

    def test_a_folder_that_does_not_split_keeps_the_collection_hold_unchanged(self):
        one_book = {"album": "One Book"}
        held = self.audit(HERO + WELL, lambda p: one_book, allow_split=False)
        tried = self.audit(HERO + WELL, lambda p: one_book, allow_split=True)
        self.assertEqual(len(self.tag_reads), 5)  # the detector did look
        self.assertEqual((tried.confidence, tried.notes, tried.action, tried.split),
                         (held.confidence, held.notes, held.action, []))
        self.assertEqual(tried.confidence, "COLLECTION")

    def test_an_unreadable_file_cancels_the_split(self):
        audit = self.audit(HERO + WELL, album_tags, ok=False)
        self.assertEqual((audit.split, self.tag_reads), ([], []))

    def test_a_pinned_folder_is_never_split(self):
        audit = self.audit(HERO + WELL, album_tags, asin="B08G9PRS1K")
        self.assertEqual((audit.split, self.tag_reads), ([], []))

    def test_part_folders_are_never_split(self):
        names = HERO + WELL
        unit = units.BookUnit(path="/b/Pack", name="Pack", parent="/b", parts=[
            units.Part(name="Disc 1", files=[f"/b/Pack/Disc 1/{n}" for n in HERO]),
            units.Part(name="Disc 2", files=[f"/b/Pack/Disc 2/{n}" for n in WELL])])
        with (
            mock.patch.object(CONFIG, "library_root", pathlib.Path("/b")),
            mock.patch.object(pipeline, "probe",
                              return_value=Probe(duration=3600.0, codec="mp3", channels="2")),
            mock.patch.object(pipeline, "probe_tags", side_effect=album_tags) as reads,
            mock.patch.object(matching, "match_unit", return_value=matching.Match()),
        ):
            audit = pipeline.audit_unit(unit, allow_split=True)
        self.assertEqual((audit.split, reads.call_count, len(names)), ([], 0, 5))


class SplitScanTests(PipelineCase):
    """End to end on the watch folder: the folder's row is dropped, the next scan emits the books."""

    TORRENT = "Pack"

    def setUp(self):
        super().setUp()
        self.add_torrent(self.TORRENT, HERO + WELL)
        patch = mock.patch.object(pipeline, "probe_tags", side_effect=album_tags)
        self.tag_reads = patch.start()
        self.addCleanup(patch.stop)

    def rows(self):
        return {row.path: row for row in self.state.all(blobs=False)}

    def test_first_scan_stores_the_split_and_drops_the_folder_row(self):
        self.scan(products=[])
        self.assertNotIn("ingest:Pack", self.rows())
        split = self.state.get_split("Pack", SOURCE_INGEST)
        self.assertEqual(split["origin"], "auto")
        self.assertEqual({g["name"]: g["files"] for g in split["groups"]}, {"Hero": HERO, "Well": WELL})

    def test_next_scan_emits_one_unit_per_book_and_keeps_the_keys(self):
        self.scan(products=[])
        self.scan(products=[])
        first = sorted(self.rows())
        self.assertEqual(first, [f"ingest:Pack{units.BUCKET_SEPARATOR}book:hero",
                                 f"ingest:Pack{units.BUCKET_SEPARATOR}book:well"])
        self.assertNotIn("collection", {row.confidence for row in self.rows().values()})
        self.scan(products=[])
        self.assertEqual(sorted(self.rows()), first)  # no churn, no folder row coming back

    def test_the_folder_no_longer_exists_clears_the_split(self):
        self.add_torrent("Other", ["x.mp3", "y.mp3"])  # a mount that lists nothing is not a vanished folder
        self.scan(products=[])
        for path in (self.ingest_root / "Pack").iterdir():
            path.unlink()
        (self.ingest_root / "Pack").rmdir()
        self.scan(products=[])
        self.assertIsNone(self.state.get_split("Pack", SOURCE_INGEST))

    def test_a_folder_matching_high_is_not_split(self):
        touch(str(self.ingest_root / "Andy Weir - Project Hail Mary" / "a.mp3"))
        touch(str(self.ingest_root / "Andy Weir - Project Hail Mary" / "b.mp3"))
        self.scan(products=[PHM])
        self.assertIsNone(self.state.get_split("Andy Weir - Project Hail Mary", SOURCE_INGEST))

    def test_a_manual_action_finds_a_book_of_a_split_folder(self):
        self.scan(products=[])
        key = f"ingest:Pack{units.BUCKET_SEPARATOR}book:well"
        unit = ingest.find_any_unit(key, self.state)
        self.assertEqual((unit.name, [os.path.basename(f) for f in unit.files]), ("Well", WELL))
        self.assertIsNone(ingest.find_any_unit(key))  # no state, no stored split, no book
        self.assertIsNone(ingest.find_any_unit(f"ingest:Pack{units.BUCKET_SEPARATOR}book:nope", self.state))

    def test_drift_does_not_call_a_present_book_missing(self):
        self.scan(products=[])
        self.scan(products=[])
        self.assertEqual(drift.missing_sources(self.state), [])
        (self.ingest_root / "Pack" / "Well ch1.mp3").unlink()
        (self.ingest_root / "Pack" / "Well ch2.mp3").unlink()
        self.assertEqual([e.path for e in drift.missing_sources(self.state)],
                         [f"ingest:Pack{units.BUCKET_SEPARATOR}book:well"])

    def test_the_source_is_never_written(self):
        before = sorted(str(p) for p in self.ingest_root.rglob("*"))
        self.scan(products=[])
        self.scan(products=[])
        self.assertEqual(sorted(str(p) for p in self.ingest_root.rglob("*")), before)


if __name__ == "__main__":
    unittest.main()
