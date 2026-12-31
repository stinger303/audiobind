"""2026-12-29-core-5: a Replace approval is bound to the files the operator saw.

The approval used to be a bare flag. Publication took a fresh snapshot after the encode and the flag
cleared whatever collision it found, so a file put at the destination during a long encode was backed
up and swapped out under an approval given for a different file. The approval now records the
destination identities at the moment it was given; any change before publication needs a new decision.
"""

import os
import pathlib
import unittest

from audiobind import ingest, matching, pipeline

try:
    from test_d1_data_safety import PublishCase
    from test_ingest_pipeline import KEY, PHM
except ImportError:
    from tests.test_d1_data_safety import PublishCase
    from tests.test_ingest_pipeline import KEY, PHM


class ReplaceBoundToIdentityTests(PublishCase):
    def setUp(self):
        super().setUp()
        self.output_format = "M4B"
        self.m4b = pipeline.library.m4b_path("", ["Andy Weir"], "Project Hail Mary")
        self.m4b.parent.mkdir(parents=True)
        self.m4b.write_bytes(b"stranger-approved")
        self.during_encode = None

    def fake_encode(self, *args, **kw):
        if self.during_encode is not None:
            self.during_encode()
        return super().fake_encode(*args, **kw)

    def replace(self):
        self.tag = "new"
        audit = pipeline.Audit(unit=ingest.find_any_unit(KEY),
                               match=matching.Match(product=PHM, confidence="HIGH"), action="convert")
        patches = self.patches()
        for p in patches:
            p.start()
        try:
            # web: action "replace" runs with force=reencode=True and replace=True
            result = pipeline.convert_unit(audit, state=self.state, log=lambda *_: None,
                                           reencode=True, replace=True)
        finally:
            for p in reversed(patches):
                p.stop()
        return audit, result

    def backups(self) -> list[pathlib.Path]:
        return sorted(self.m4b.parent.glob("*.bak-*"))

    def assert_refused(self, audit, result, name):
        self.assertIsNone(result)
        self.assertFalse(audit.replace_approved)
        self.assertTrue(audit.output_collision.startswith(f"Output collision: {name} already exists,"),
                        audit.output_collision)
        self.assertIn("changed after Replace was approved", audit.output_collision)
        self.assertEqual(self.backups(), [], "a file nobody approved was backed up")
        self.assertEqual(self.state.pending_publications(), [])

    def test_an_unchanged_destination_is_replaced_as_approved(self):
        audit, result = self.replace()
        self.assertIsNotNone(result)
        self.assertEqual(self.m4b.read_bytes(), b"new-m4b")
        (backup,) = [p for p in self.backups() if p.name.startswith(self.m4b.name)]
        self.assertEqual(backup.read_bytes(), b"stranger-approved")

    def test_a_file_swapped_in_during_the_encode_is_not_replaced(self):
        def swap():
            other = self.m4b.with_name("incoming.tmp")
            other.write_bytes(b"someone-else-new")
            os.replace(other, self.m4b)

        self.during_encode = swap
        audit, result = self.replace()
        self.assert_refused(audit, result, self.m4b.name)
        self.assertEqual(self.m4b.read_bytes(), b"someone-else-new")

    def test_a_file_rewritten_in_place_during_the_encode_is_not_replaced(self):
        def rewrite():
            self.m4b.write_bytes(b"stranger-rewritten-longer")

        self.during_encode = rewrite
        audit, result = self.replace()
        self.assert_refused(audit, result, self.m4b.name)
        self.assertEqual(self.m4b.read_bytes(), b"stranger-rewritten-longer")

    def test_a_same_size_same_mtime_swap_during_the_encode_is_not_replaced(self):
        # 2026-12-27-core-7: another application (rsync -t, a tagger writing via temp + rename) can
        # replace the destination with a file of the same size and modification time. Only the
        # inode tells the two apart, and the approval was given for the old one.
        approved = self.m4b.stat()

        def swap_keeping_size_and_mtime():
            other = self.m4b.with_name("incoming.tmp")
            other.write_bytes(b"stranger-REPLACED")
            os.utime(other, ns=(approved.st_atime_ns, approved.st_mtime_ns))
            os.replace(other, self.m4b)
            now = self.m4b.stat()
            self.assertEqual((now.st_size, now.st_mtime_ns), (approved.st_size, approved.st_mtime_ns))
            self.assertNotEqual(now.st_ino, approved.st_ino)

        self.during_encode = swap_keeping_size_and_mtime
        audit, result = self.replace()
        self.assert_refused(audit, result, self.m4b.name)
        self.assertEqual(self.m4b.read_bytes(), b"stranger-REPLACED")

    def test_a_sidecar_that_appeared_during_the_encode_is_not_approved_with_the_audio(self):
        sidecar = self.m4b.parent / "metadata.json"

        def appear():
            sidecar.write_text('{"someone": "else"}', encoding="utf-8")

        self.during_encode = appear
        audit, result = self.replace()
        self.assert_refused(audit, result, "metadata.json")
        self.assertEqual(self.m4b.read_bytes(), b"stranger-approved")
        self.assertEqual(sidecar.read_text(encoding="utf-8"), '{"someone": "else"}')


if __name__ == "__main__":
    unittest.main()
