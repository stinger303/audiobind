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


class TestAdoptLegacy(DriftCase):
    """ADOPT-LEGACY: a row written before output_root existed gets the folder its file is in."""

    OUTPUT = "/output/A/B.m4b"

    def publish(self, root: Path, name: str = "A/B.m4b") -> Path:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"m4b")
        return path

    def legacy(self, path: str = "A", output: str = OUTPUT) -> UnitState:
        (self.lib / path).mkdir(exist_ok=True)
        self.state.save(UnitState(path, "converted", output=output, note="kept"))
        # save() records today's root for a new row; empty it, as a row written before the column was
        self.state.connection.execute("UPDATE units SET output_root = '' WHERE path = ?", (path,))
        self.state.connection.commit()
        row = self.state.get(path)
        self.assertEqual(row.output_root, "")
        return row

    def files(self):
        """The temp tree without the state directory."""
        return {key: value for key, value in self.snapshot().items() if not key.startswith("state")}

    def assertUntouched(self, before: UnitState, after: UnitState):
        for field in ("status", "updated_at", "output", "note", "detail", "confidence", "asin"):
            self.assertEqual(getattr(after, field), getattr(before, field), field)

    def test_file_under_one_sibling_is_recorded_and_reads_elsewhere(self):
        old = self.root / "old-output"
        self.publish(old)
        row = self.legacy()
        self.assertEqual(drift.report(self.state)["missing_outputs"], [{"path": "A", "output": self.OUTPUT}])
        before = self.files()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [("A", str(old))])
        after = self.state.get("A")
        self.assertEqual(after.output_root, str(old))
        self.assertUntouched(row, after)
        report = drift.report(self.state)
        self.assertEqual(report["missing_outputs"], [])
        self.assertEqual(report["elsewhere_outputs"],
                         [{"path": "A", "output": self.OUTPUT, "folder": str(old)}])
        self.assertEqual(self.files(), before)

    def test_file_under_todays_folder_records_todays_folder(self):
        self.publish(self.out)
        self.publish(self.root / "old-output")  # today's wins; siblings are not consulted
        row = self.legacy()
        before = self.files()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [("A", str(self.out))])
        self.assertEqual(self.state.get("A").output_root, str(self.out))
        self.assertUntouched(row, self.state.get("A"))
        self.assertEqual(self.files(), before)

    def test_file_under_two_siblings_is_left_alone(self):
        self.publish(self.root / "old-1")
        self.publish(self.root / "old-2")
        row = self.legacy()
        before = self.files()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(self.state.get("A").output_root, "")
        self.assertUntouched(row, self.state.get("A"))
        self.assertEqual(drift.report(self.state)["missing_outputs"], [{"path": "A", "output": self.OUTPUT}])
        self.assertEqual(self.files(), before)

    def test_file_nowhere_is_left_alone(self):
        (self.root / "old-output").mkdir()
        row = self.legacy()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(self.state.get("A").output_root, "")
        self.assertUntouched(row, self.state.get("A"))
        self.assertEqual(drift.report(self.state)["missing_outputs"], [{"path": "A", "output": self.OUTPUT}])

    def test_source_library_is_not_a_candidate_folder(self):
        self.publish(self.lib)  # a source file at the same relative path is not a published output
        self.legacy()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(self.state.get("A").output_root, "")

    def test_second_run_writes_nothing(self):
        self.publish(self.root / "old-output")
        self.legacy()
        self.assertEqual(len(drift.adopt_legacy_outputs(self.state)), 1)
        before = self.snapshot()
        with self.assertNoLogs("audiobind", level="INFO"):
            self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(self.snapshot(), before)

    def test_logs_one_line_naming_count_and_folder(self):
        old = self.root / "old-output"
        self.publish(old)
        self.publish(old, "C/D.m4b")
        self.legacy("A")
        self.legacy("C", "/output/C/D.m4b")
        with self.assertLogs("audiobind", level="INFO") as logs:
            drift.adopt_legacy_outputs(self.state)
        self.assertEqual(logs.output, [f"INFO:audiobind:drift: adopted 2 row(s) published under {old}"])

    def test_recorded_root_and_non_mount_outputs_are_not_legacy(self):
        old = self.root / "old-output"
        self.publish(old)
        (self.lib / "A").mkdir()
        self.state.save(UnitState("A", "converted", output=self.OUTPUT, output_root=str(self.out)))
        self.legacy("X", str(old / "A" / "B.m4b"))
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(self.state.get("A").output_root, str(self.out))
        self.assertEqual(self.state.get("X").output_root, "")
