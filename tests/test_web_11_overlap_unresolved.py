"""2026-12-26-web-11: a root that cannot be resolved is not proof the output lies outside the library.

Before the fix ``_output_overlaps_library`` answered ``False`` on ``OSError``, so the first-run page and the
Settings Check button went on to ``os.open`` a probe in the output folder without ever comparing it with the
read-only library. Here the library root is a relative path and the working directory has been deleted, so
``Path.resolve`` raises ``FileNotFoundError`` while the (absolute) output folder stays accessible.
"""

import os
import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import overview, web
from audiobind.config import CONFIG


class UnresolvedRootSkipsTheProbe(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.out = self.root / "output"
        self.out.mkdir()
        saved = (CONFIG.library_root, CONFIG.output_root, CONFIG.host_output, CONFIG.host_library)
        self.addCleanup(self._restore, saved)
        CONFIG.output_root, CONFIG.host_output, CONFIG.host_library = self.out, "", ""
        CONFIG.library_root = pathlib.Path("library")
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        gone = self.root / "cwd-gone"
        gone.mkdir()
        os.chdir(gone)
        gone.rmdir()
        overview.reset_output_probe()
        self.addCleanup(overview.reset_output_probe)
        self.opened = mock.patch.object(overview.os, "open", wraps=os.open).start()
        self.addCleanup(mock.patch.stopall)

    @staticmethod
    def _restore(saved):
        CONFIG.library_root, CONFIG.output_root, CONFIG.host_output, CONFIG.host_library = saved

    def assert_nothing_written(self):
        self.opened.assert_not_called()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_the_library_root_really_cannot_be_resolved(self):
        with self.assertRaises(OSError):
            pathlib.Path(CONFIG.library_root).resolve()
        self.assertTrue(self.out.is_dir())
        self.assertIsNone(overview._output_overlap())
        self.assertTrue(overview._output_overlaps_library())

    def test_check_button_writes_nothing_and_says_why(self):
        result = overview.run_library_check()
        self.assert_nothing_written()
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "amber")
        self.assertIn("could not be compared with the library folder", result["message"])
        self.assertEqual(overview._probe_memo, {}, "an untested folder must not be remembered as tested")

    def test_first_run_page_writes_nothing_and_says_why(self):
        folders = overview.first_run_folders()
        self.assert_nothing_written()
        self.assertEqual(folders["output"], {"ok": False, "why": "uncompared", "path": str(self.out)})
        rows, ok = web._folder_rows(folders)
        self.assertFalse(ok)
        self.assertIn("could not be compared with your library folder", rows)
        self.assertNotIn("overlap.", rows)

    def test_tile_is_amber_and_does_not_claim_an_overlap(self):
        tile = overview.library_tile(0)
        self.assertEqual(tile["status"], "amber")
        self.assertIn("could not be compared with the library folder", tile["subtitle"])
        self.assertNotIn("overlaps", tile["subtitle"])


class SymlinkLoopSkipsTheProbe(unittest.TestCase):
    """Python 3.10-3.12 (the image runs 3.12) raise ``RuntimeError`` from ``resolve()`` on a symlink loop;
    that is an unresolved root too, not a crash and not a pass."""

    def test_runtime_error_counts_as_unresolved(self):
        saved = (CONFIG.library_root, CONFIG.output_root)
        self.addCleanup(lambda: (setattr(CONFIG, "library_root", saved[0]),
                                 setattr(CONFIG, "output_root", saved[1])))
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "output"
            out.mkdir()
            CONFIG.output_root, CONFIG.library_root = out, pathlib.Path(tmp) / "library"
            loop = RuntimeError("Symlink loop from 'library'")
            with mock.patch.object(overview.Path, "resolve", side_effect=loop), \
                    mock.patch.object(overview.os, "open") as opened:
                self.assertIsNone(overview._output_overlap())
                result = overview.check_library()
            opened.assert_not_called()
            self.assertFalse(result["ok"])
            self.assertEqual(list(out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
