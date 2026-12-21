"""Startup root validation and safe output writability checks."""

import tempfile
import unittest
from pathlib import Path

from audiobind.config import Config


class PreflightTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.cfg = Config(library_root=root / "library", output_root=root / "output",
                          state_dir=root / "state", work_dir=root / "work")
        self.cfg.library_root.mkdir()
        self.cfg.output_root.mkdir()
        self.probe = self.cfg.output_root / ".audiobind-write-test"

    def test_existing_file_is_preserved(self):
        self.probe.write_bytes(b"existing file")
        self.cfg.preflight()
        self.assertEqual(self.probe.read_bytes(), b"existing file")
        self.assertEqual(list(self.cfg.output_root.iterdir()), [self.probe])

    def test_existing_symlink_and_target_are_preserved(self):
        target = self.cfg.library_root / "book.m4b"
        target.write_bytes(b"original audio")
        self.probe.symlink_to(target)
        self.cfg.preflight()
        self.assertEqual(target.read_bytes(), b"original audio")
        self.assertTrue(self.probe.is_symlink())
        self.assertEqual(self.probe.readlink(), target)
        self.assertEqual(list(self.cfg.output_root.iterdir()), [self.probe])

    def test_missing_library_is_rejected_before_creating_directories(self):
        self.cfg.library_root.rmdir()
        self.cfg.output_root = self.cfg.library_root / "output"
        with self.assertRaisesRegex(RuntimeError, "library root .* does not exist"):
            self.cfg.preflight()
        self.assertFalse(self.cfg.library_root.exists())
        self.assertFalse(self.cfg.state_dir.exists())
        self.assertFalse(self.cfg.work_dir.exists())

    def test_same_resolved_root_is_rejected_before_writing(self):
        self.cfg.output_root.rmdir()
        self.cfg.output_root.symlink_to(self.cfg.library_root, target_is_directory=True)
        self.probe.write_bytes(b"original file")
        with self.assertRaisesRegex(RuntimeError, "must be different directories"):
            self.cfg.preflight()
        self.assertEqual(self.probe.read_bytes(), b"original file")
        self.assertFalse(self.cfg.state_dir.exists())
        self.assertFalse(self.cfg.work_dir.exists())

    def assert_nested_rejected_before_writing(self):
        with self.assertRaisesRegex(RuntimeError, "must not be nested"):
            self.cfg.preflight()
        self.assertFalse(self.cfg.state_dir.exists())
        self.assertFalse(self.cfg.work_dir.exists())

    def test_output_inside_library_is_rejected_before_writing(self):
        self.cfg.output_root = self.cfg.library_root / "converted"
        self.assert_nested_rejected_before_writing()
        self.assertFalse(self.cfg.output_root.exists())

    def test_output_symlinked_into_library_is_rejected(self):
        inner = self.cfg.library_root / "converted"
        inner.mkdir()
        self.cfg.output_root.rmdir()
        self.cfg.output_root.symlink_to(inner, target_is_directory=True)
        self.assert_nested_rejected_before_writing()
        self.assertEqual(list(inner.iterdir()), [])

    def test_library_inside_output_is_rejected_before_writing(self):
        inner = self.cfg.output_root / "incoming"
        inner.mkdir()
        self.cfg.library_root = inner
        self.assert_nested_rejected_before_writing()
        self.assertEqual(list(self.cfg.output_root.iterdir()), [inner])

    def test_sibling_with_shared_name_prefix_is_accepted(self):
        self.cfg.output_root = self.cfg.library_root.with_name("library-out")
        self.cfg.preflight()
        self.assertTrue(self.cfg.output_root.is_dir())

    def test_success_creates_directories_and_removes_probe(self):
        self.cfg.output_root.rmdir()
        self.cfg.preflight()
        self.assertTrue(self.cfg.state_dir.is_dir())
        self.assertTrue(self.cfg.work_dir.is_dir())
        self.assertTrue(self.cfg.output_root.is_dir())
        self.assertEqual(list(self.cfg.output_root.iterdir()), [])
