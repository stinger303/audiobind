import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audiobind import drift
from audiobind.config import CONFIG
from audiobind.state import State, UnitState


class DriftCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = self.root / "library"
        self.out = self.root / "output"
        self.lib.mkdir()
        self.out.mkdir()
        self.state = State(self.root / "state")
        self.addCleanup(self.state.close)
        settings = patch.multiple(CONFIG, library_root=self.lib, output_root=self.out, ingest_dir="")
        settings.start()
        self.addCleanup(settings.stop)

    def snapshot(self):
        return {
            str(path.relative_to(self.root)): hashlib.sha256(path.read_bytes()).hexdigest()
            # The shared-memory file contains SQLite read marks, not persisted content.
            if path.is_file() and path.name != "audiobind.db-shm" else None
            for path in self.root.rglob("*")
        }


class TestDrift(DriftCase):
    def test_three_contradictions_and_no_writes(self):
        (self.lib / "z orphan").mkdir()
        (self.lib / "a orphan").mkdir()
        (self.lib / "ingest:known").mkdir()
        self.state.save(UnitState("./ingest:known", "ready", output=str(self.out / "gone.m4b")))
        self.state.save(UnitState("old name", "held"))
        self.state.save(UnitState("ingest:external", "review"))
        before = self.snapshot()
        self.assertEqual(drift.report(self.state), {
            "missing_sources": [{"path": "old name"}],
            "missing_outputs": [{"path": "./ingest:known", "output": str(self.out / "gone.m4b")}],
            "elsewhere_outputs": [],
            "orphans": [{"path": "a orphan"}, {"path": "z orphan"}],
            "truncated": False,
        })
        self.assertEqual(self.snapshot(), before)

    def test_empty_consistent_library(self):
        before = self.snapshot()
        self.assertEqual(drift.report(self.state), {
            "missing_sources": [], "missing_outputs": [], "elsewhere_outputs": [], "orphans": [],
            "truncated": False,
        })
        self.assertEqual(self.snapshot(), before)

    def test_limit_counts_visited_directories_and_skips_noise_and_symlinks(self):
        (self.lib / "a" / "nested").mkdir(parents=True)
        (self.lib / "b").mkdir()
        (self.lib / "@eaDir" / "noise").mkdir(parents=True)
        (self.lib / "custom-trash" / "noise").mkdir(parents=True)
        (self.lib / ".hidden").mkdir()
        (self.lib / "link").symlink_to(self.lib / "b", target_is_directory=True)
        self.state.save(UnitState("a", "held"))
        with patch.object(CONFIG, "ignore_globs", ["@eaDir", "custom-trash"]):
            limited = drift.report(self.state, limit=2)
            exact = drift.report(self.state, limit=3)
            zero = drift.report(self.state, limit=0)
        self.assertEqual(limited["orphans"], [{"path": "a/nested"}])
        self.assertTrue(limited["truncated"])
        self.assertEqual(exact["orphans"], [{"path": "a/nested"}, {"path": "b"}])
        self.assertFalse(exact["truncated"])
        self.assertEqual(zero["orphans"], [])
        self.assertTrue(zero["truncated"])


class TestSelfCorrect(DriftCase):
    """SELF-CORRECT: a row's output is checked against the folder it was published to."""

    def publish(self, root: Path, name: str = "A/B.m4b") -> Path:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"m4b")
        return path

    def test_file_in_its_own_older_root_is_elsewhere_not_missing(self):
        old = self.root / "old-root"
        self.publish(old)
        (self.lib / "A").mkdir()
        self.state.save(UnitState("A", "converted", output="/output/A/B.m4b", output_root=str(old)))
        report = drift.report(self.state)
        self.assertEqual(report["missing_outputs"], [])
        self.assertEqual(report["elsewhere_outputs"],
                         [{"path": "A", "output": "/output/A/B.m4b", "folder": str(old)}])

    def test_file_absent_from_every_candidate_root_is_missing(self):
        old = self.root / "old-root"
        old.mkdir()
        (self.lib / "A").mkdir()
        self.state.save(UnitState("A", "converted", output="/output/A/B.m4b", output_root=str(old)))
        report = drift.report(self.state)
        self.assertEqual(report["missing_outputs"], [{"path": "A", "output": "/output/A/B.m4b"}])
        self.assertEqual(report["elsewhere_outputs"], [])

    def test_converted_row_with_removed_source_and_present_output_is_not_drift(self):
        self.publish(self.out)
        self.state.save(UnitState("Gone source", "converted", output="/output/A/B.m4b",
                                  output_root=str(self.out)))
        report = drift.report(self.state)
        self.assertEqual(report["missing_sources"], [])
        self.assertEqual(report["missing_outputs"], [])
        self.assertEqual(report["elsewhere_outputs"], [])

    def test_converted_row_with_removed_source_and_no_output_is_drift(self):
        self.state.save(UnitState("Gone source", "converted", output="/output/A/B.m4b",
                                  output_root=str(self.out)))
        report = drift.report(self.state)
        self.assertEqual(report["missing_sources"], [{"path": "Gone source"}])
        self.assertEqual(report["missing_outputs"], [{"path": "Gone source", "output": "/output/A/B.m4b"}])

    def test_resolve_output_candidates(self):
        old = self.root / "old-root"
        in_old = self.publish(old)
        in_today = self.publish(self.out, "C/D.m4b")
        absolute = self.publish(self.root / "elsewhere", "E.m4b")
        row = UnitState("x", "converted", output="/output/A/B.m4b", output_root=str(old))
        self.assertEqual(drift.resolve_output(row), [in_old])
        # no recorded root: today's folder
        today = UnitState("x", "converted", output="/output/C/D.m4b")
        self.assertEqual(drift.resolve_output(today), [in_today])
        # absolute and not under /output/: used as it is
        self.assertEqual(drift.resolve_output(UnitState("x", "converted", output=str(absolute),
                                                        output_root=str(old))), [absolute])
        self.assertEqual(drift.resolve_output(UnitState("x", "converted", output="")), [])
