"""2026-12-24-support-10: an unreadable library root is a failure, never a successful empty scan."""

import os
import stat
import tempfile
import unittest
from pathlib import Path

from audiobind import units
from audiobind.config import Config

_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


class _Tree(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def locked(self, path: Path) -> Path:
        """``path`` with no permissions, restored before cleanup removes it."""
        path.chmod(0)
        self.addCleanup(path.chmod, stat.S_IRWXU)
        return path


class PreflightRootTests(_Tree):
    def config(self, library: Path) -> Config:
        return Config(library_root=library, output_root=self.base / "output",
                      state_dir=self.base / "state", work_dir=self.base / "work")

    def assert_rejected_before_writing(self, cfg: Config, pattern: str) -> None:
        with self.assertRaisesRegex(RuntimeError, pattern):
            cfg.preflight()
        for path in (cfg.output_root, cfg.state_dir, cfg.work_dir):
            self.assertFalse(path.exists(), path)

    def test_a_regular_file_is_rejected(self):
        library = self.base / "library"
        library.write_bytes(b"not a folder")
        self.assert_rejected_before_writing(self.config(library), "library root .* is not a directory")

    @unittest.skipIf(_ROOT, "root lists any folder")
    def test_an_unlistable_folder_is_rejected(self):
        library = self.base / "library"
        library.mkdir()
        self.locked(library)
        self.assert_rejected_before_writing(self.config(library), "library root .* cannot be read")

    def test_a_readable_folder_passes(self):
        library = self.base / "library"
        library.mkdir()
        self.config(library).preflight()


class DiscoverRootTests(_Tree):
    def test_a_regular_file_root_raises_with_its_path(self):
        root = self.base / "library"
        root.write_bytes(b"not a folder")
        with self.assertRaises(OSError) as caught:
            units.discover_units(root, [])
        self.assertEqual(caught.exception.filename, str(root))
        self.assertIn("library root cannot be listed", str(caught.exception))

    def test_a_missing_root_raises(self):
        with self.assertRaises(OSError):
            units.discover_units(self.base / "gone", [])

    @unittest.skipIf(_ROOT, "root lists any folder")
    def test_an_unlistable_root_raises_with_its_path(self):
        root = self.base / "library"
        (root / "Author" / "Book").mkdir(parents=True)
        (root / "Author" / "Book" / "book.m4b").write_bytes(b"x")
        self.locked(root)
        with self.assertRaises(PermissionError) as caught:
            units.discover_units(root, [])
        self.assertEqual(caught.exception.filename, str(root))

    @unittest.skipIf(_ROOT, "root lists any folder")
    def test_an_unlistable_subfolder_is_logged_with_its_path(self):
        root = self.base / "library"
        (root / "Readable").mkdir(parents=True)
        (root / "Readable" / "book.m4b").write_bytes(b"x")
        hidden = root / "Locked Author"
        (hidden / "Book").mkdir(parents=True)
        (hidden / "Book" / "book.m4b").write_bytes(b"x")
        self.locked(hidden)
        with self.assertLogs("audiobind", "WARNING") as logs:
            found = units.discover_units(root, [])
        self.assertEqual([unit.rel_path for unit in found], ["Readable"])
        self.assertTrue(any(str(hidden) in line for line in logs.output), logs.output)

    def test_an_empty_readable_root_is_still_empty(self):
        root = self.base / "library"
        root.mkdir()
        self.assertEqual(units.discover_units(root, []), [])

    def test_an_unreadable_ingest_root_is_skipped_not_raised(self):
        root = self.base / "ingest"
        root.write_bytes(b"not a folder")
        self.assertEqual(units.discover_ingest_units(root, []), [])


if __name__ == "__main__":
    unittest.main()
