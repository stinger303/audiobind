"""AUDIT-TOP5-3: ABS is asked to scan after the book is placed and the publication lock is released."""

from unittest import mock

from audiobind import absscan, pipeline
from audiobind.state import WriterBusy
from tests.test_d1_data_safety import PublishCase
from tests.test_ingest_pipeline import KEY


class AbsScanAfterPlacement(PublishCase):
    def setUp(self):
        super().setUp()
        self.output_format = "M4B"
        self.events = []
        scan = mock.patch.object(absscan, "scan_quietly", side_effect=self.record_scan)
        scan.start()
        self.addCleanup(scan.stop)

    def lock_held(self) -> bool:
        try:
            with self.state.publication_lock(blocking=False):
                return False
        except WriterBusy:
            return True

    def record_scan(self):
        self.events.append(("scan", self.lock_held()))

    def record_place(self, dest):
        self.events.append(("place", dest.name))
        return False  # never fail: this is a recorder

    def test_the_scan_follows_the_last_placement_outside_the_lock(self):
        out = self.convert(KEY, "first", fail_place=self.record_place)
        self.assertTrue(out.exists())
        names = [event[0] for event in self.events]
        self.assertIn("place", names)
        self.assertEqual(names.count("scan"), 1, self.events)
        self.assertEqual(names[-1], "scan", f"the scan ran before a placement: {self.events}")
        self.assertEqual(self.events[-1], ("scan", False), "the scan ran inside the publication lock")

    def test_a_scan_that_raises_does_not_fail_the_publication(self):
        def boom():
            self.events.append(("scan", self.lock_held()))
            raise RuntimeError("ABS exploded")

        with mock.patch.object(absscan, "scan_quietly", side_effect=boom):
            out = self.convert(KEY, "first", fail_place=self.record_place)
        self.assertTrue(out.exists())
        self.assertEqual(self.state.get(KEY).status, "converted")

    def test_no_scan_when_the_publication_returns_nothing(self):
        with mock.patch.object(pipeline, "_publish_recorded", return_value=None):
            self.convert(KEY, "first")
        self.assertNotIn("scan", [event[0] for event in self.events])

    def test_no_scan_when_the_folder_is_quarantined(self):
        with mock.patch.object(pipeline, "publication_folder_quarantined", return_value=True):
            self.convert(KEY, "first")
        self.assertNotIn("scan", [event[0] for event in self.events])

    def test_no_scan_when_a_placement_fails(self):
        def fail(dest):
            self.events.append(("place", dest.name))
            return True

        with self.assertRaises(OSError):
            self.convert(KEY, "first", fail_place=fail)
        self.assertNotIn("scan", [event[0] for event in self.events])
