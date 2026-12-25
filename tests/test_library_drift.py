import hashlib
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audiobind import config as config_module
from audiobind import drift, units
from audiobind.config import CONFIG, Config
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

    def fallbacks(self, *roots: Path) -> None:
        """Configure OUTPUT_FALLBACK_ROOTS for this test (ADOPT-ROOTS: nothing else is looked in)."""
        setting = patch.object(CONFIG, "output_fallback_roots", tuple(roots))
        setting.start()
        self.addCleanup(setting.stop)

    def assertUntouched(self, before: UnitState, after: UnitState):
        for field in ("status", "updated_at", "output", "note", "detail", "confidence", "asin"):
            self.assertEqual(getattr(after, field), getattr(before, field), field)

    def test_file_under_one_fallback_root_is_recorded_and_reads_elsewhere(self):
        old = self.root / "old-output"
        self.publish(old)
        self.fallbacks(old)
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
        self.publish(self.root / "old-output")  # today's wins over a configured fallback root
        self.fallbacks(self.root / "old-output")
        row = self.legacy()
        before = self.files()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [("A", str(self.out))])
        self.assertEqual(self.state.get("A").output_root, str(self.out))
        self.assertUntouched(row, self.state.get("A"))
        self.assertEqual(self.files(), before)

    def test_file_under_two_fallback_roots_is_left_alone(self):
        self.publish(self.root / "old-1")
        self.publish(self.root / "old-2")
        self.fallbacks(self.root / "old-1", self.root / "old-2")
        row = self.legacy()
        before = self.files()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(self.state.get("A").output_root, "")
        self.assertUntouched(row, self.state.get("A"))
        self.assertEqual(drift.report(self.state)["missing_outputs"], [{"path": "A", "output": self.OUTPUT}])
        self.assertEqual(self.files(), before)

    def test_file_nowhere_is_left_alone(self):
        (self.root / "old-output").mkdir()
        self.fallbacks(self.root / "old-output")
        row = self.legacy()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(self.state.get("A").output_root, "")
        self.assertUntouched(row, self.state.get("A"))
        self.assertEqual(drift.report(self.state)["missing_outputs"], [{"path": "A", "output": self.OUTPUT}])

    def test_source_library_is_not_a_candidate_folder(self):
        self.publish(self.lib)  # a source file at the same relative path is not a published output
        self.fallbacks(self.lib)  # not even when it is configured as a fallback root
        self.legacy()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(self.state.get("A").output_root, "")

    def test_second_run_writes_nothing(self):
        self.publish(self.root / "old-output")
        self.fallbacks(self.root / "old-output")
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
        self.fallbacks(old)
        self.legacy("A")
        self.legacy("C", "/output/C/D.m4b")
        with self.assertLogs("audiobind", level="INFO") as logs:
            drift.adopt_legacy_outputs(self.state)
        self.assertEqual(logs.output, [f"INFO:audiobind:drift: adopted 2 row(s) published under {old}"])

    def test_recorded_root_and_non_mount_outputs_are_not_legacy(self):
        old = self.root / "old-output"
        self.publish(old)
        self.fallbacks(old)
        (self.lib / "A").mkdir()
        self.state.save(UnitState("A", "converted", output=self.OUTPUT, output_root=str(self.out)))
        self.legacy("X", str(old / "A" / "B.m4b"))
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(self.state.get("A").output_root, str(self.out))
        self.assertEqual(self.state.get("X").output_root, "")

    # ADOPT-ROOTS: adoption looks only in today's output folder and the configured fallback roots

    def test_folder_beside_output_is_not_adopted_when_no_root_is_configured(self):
        self.publish(self.root / "old-output")  # beside today's folder, but nobody named it
        self.fallbacks()
        row = self.legacy()
        before = self.files()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(self.state.get("A").output_root, "")
        self.assertUntouched(row, self.state.get("A"))
        report = drift.report(self.state)
        self.assertEqual(report["missing_outputs"], [{"path": "A", "output": self.OUTPUT}])
        self.assertEqual(report["elsewhere_outputs"], [])
        self.assertEqual(self.files(), before)

    def test_fallback_root_is_used_wherever_it_is_not_beside_output(self):
        old = self.root / "share" / "media" / "audiobooks"  # not a sibling of today's folder
        self.publish(old)
        self.fallbacks(old)
        row = self.legacy()
        before = self.files()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [("A", str(old))])
        self.assertEqual(self.state.get("A").output_root, str(old))
        self.assertUntouched(row, self.state.get("A"))
        report = drift.report(self.state)
        self.assertEqual(report["missing_outputs"], [])
        self.assertEqual(report["elsewhere_outputs"],
                         [{"path": "A", "output": self.OUTPUT, "folder": str(old)}])
        self.assertEqual(self.files(), before)

    def test_first_root_without_the_file_does_not_stop_the_second(self):
        first, second = self.root / "share" / "old-1", self.root / "share" / "old-2"
        first.mkdir(parents=True)
        self.publish(second)
        self.fallbacks(first, second)
        self.legacy()
        self.assertEqual(drift.adopt_legacy_outputs(self.state), [("A", str(second))])

    def test_unreadable_fallback_root_is_skipped_with_one_line(self):
        locked = self.root / "share" / "locked"
        self.publish(locked)
        self.publish(locked, "C/D.m4b")
        self.fallbacks(locked)
        self.legacy("A")
        self.legacy("C", "/output/C/D.m4b")
        real = os.lstat

        def lstat(path, *args, **kwargs):
            if Path(path).is_relative_to(locked):
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *args, **kwargs)

        with patch("audiobind.drift.os.lstat", side_effect=lstat), \
                self.assertLogs("audiobind", level="INFO") as logs:
            self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(len(logs.output), 1, logs.output)
        prefix = "WARNING:audiobind:drift: legacy output adoption skipped 2 unreadable path(s), e.g. "
        self.assertTrue(logs.output[0].startswith(prefix + str(locked)), logs.output)
        self.assertEqual(self.state.get("A").output_root, "")
        self.assertEqual(self.state.get("C").output_root, "")

    def test_permission_error_on_a_candidate_leaves_the_row_alone(self):
        locked, readable = self.root / "share" / "locked", self.root / "share" / "readable"
        self.publish(readable)
        locked.mkdir(parents=True)
        self.fallbacks(locked, readable)
        row = self.legacy()
        real = os.lstat

        def lstat(path, *args, **kwargs):
            if Path(path).is_relative_to(locked):
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *args, **kwargs)

        with patch("audiobind.drift.os.lstat", lstat), self.assertLogs("audiobind", level="WARNING") as logs:
            # the locked root may hold the file too: never guess between it and the readable one
            self.assertEqual(drift.adopt_legacy_outputs(self.state), [])
        self.assertEqual(len(logs.output), 1, logs.output)
        self.assertIn("skipped 1 unreadable path(s)", logs.output[0])
        self.assertUntouched(row, self.state.get("A"))
        self.assertEqual(self.state.get("A").output_root, "")

    def test_no_directory_is_listed_or_walked(self):
        old = self.root / "share" / "old-output"
        self.publish(old)
        self.fallbacks(old)
        self.legacy()

        def refuse(*args, **kwargs):
            raise AssertionError(f"adoption listed a directory: {args!r}")

        with patch("os.scandir", refuse), patch("os.listdir", refuse), patch("os.walk", refuse):
            self.assertEqual(drift.adopt_legacy_outputs(self.state), [("A", str(old))])

    def test_parent_of_output_folder_is_never_read(self):
        old = self.root / "share" / "old-output"
        self.publish(old)
        self.fallbacks(old)
        self.legacy()
        parent = os.fspath(self.out.parent)
        originals = {name: getattr(os, name) for name in ("lstat", "stat", "scandir", "listdir")}

        def guard(real):
            def call(path=".", *args, **kwargs):
                if os.path.abspath(os.fspath(path)) == parent:
                    raise AssertionError(f"adoption read the output folder's parent {parent}")
                return real(path, *args, **kwargs)
            return call

        patches = [patch(f"os.{name}", guard(real)) for name, real in originals.items()]
        for item in patches:
            item.start()
        try:
            recorded = drift.adopt_legacy_outputs(self.state)
        finally:
            for item in reversed(patches):
                item.stop()
        self.assertEqual(recorded, [("A", str(old))])

    def test_cli_pass_logs_unreadable_once(self):
        locked = self.root / "share" / "locked"
        self.publish(locked)
        self.fallbacks(locked)
        self.legacy()
        denied = PermissionError(13, "Permission denied")
        with patch("audiobind.drift.os.lstat", side_effect=denied), \
                self.assertLogs("audiobind", level="WARNING") as logs:
            self.assertEqual(drift.legacy_roots(self.state), [])
            self.assertEqual(drift.adopt_legacy_outputs(self.state, log_unreadable=False), [])
        self.assertEqual(len(logs.output), 1, logs.output)


class TestFallbackRootsConfig(unittest.TestCase):
    """ADOPT-ROOTS: OUTPUT_FALLBACK_ROOTS is parsed and checked at load."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.one, self.two = self.root / "one", self.root / "two"
        self.one.mkdir()
        self.two.mkdir()

    def load(self, value):
        env = {key: val for key, val in os.environ.items() if key != "OUTPUT_FALLBACK_ROOTS"}
        if value is not None:
            env["OUTPUT_FALLBACK_ROOTS"] = value
        with patch.dict(os.environ, env, clear=True):
            return Config.from_env()

    @staticmethod
    def lines(config):
        return [line for line in config.env_rejected if "OUTPUT_FALLBACK_ROOTS" in line]

    def test_unset_and_empty_mean_none(self):
        for value in (None, "", "  ", " , ,"):
            config = self.load(value)
            self.assertEqual(config.output_fallback_roots, (), value)
            self.assertEqual(self.lines(config), [])
        self.assertEqual(Config().output_fallback_roots, ())

    def test_one_entry(self):
        config = self.load(str(self.one))
        self.assertEqual(config.output_fallback_roots, (self.one,))
        self.assertEqual(self.lines(config), [])

    def test_several_with_blank_and_duplicate_entries_keep_their_order(self):
        config = self.load(f" {self.two} ,, {self.one},{self.two}, ")
        self.assertEqual(config.output_fallback_roots, (self.two, self.one))
        self.assertEqual(self.lines(config), [])

    def test_missing_entry_is_dropped_with_one_line_naming_it(self):
        gone = self.root / "gone"
        config = self.load(f"{self.one},{gone}")
        self.assertEqual(config.output_fallback_roots, (self.one,))
        self.assertEqual(self.lines(config), [
            f"OUTPUT_FALLBACK_ROOTS entry {gone} is not used: it is not an existing directory"])

    def test_file_and_relative_entries_are_dropped(self):
        a_file = self.root / "file.m4b"
        a_file.write_bytes(b"x")
        config = self.load(f"{a_file},relative/dir,{self.two}")
        self.assertEqual(config.output_fallback_roots, (self.two,))
        self.assertEqual(self.lines(config), [
            f"OUTPUT_FALLBACK_ROOTS entry {a_file} is not used: it is not an existing directory",
            "OUTPUT_FALLBACK_ROOTS entry relative/dir is not used: it is not an absolute path",
        ])

    def test_unreadable_entry_is_dropped(self):
        locked = self.root / "locked"
        locked.mkdir()
        real = os.access

        def access(path, mode, *args, **kwargs):
            if Path(path) == locked:
                return False
            return real(path, mode, *args, **kwargs)

        with patch("audiobind.config.os.access", side_effect=access):
            config = self.load(f"{locked},{self.one}")
        self.assertEqual(config.output_fallback_roots, (self.one,))
        self.assertEqual(self.lines(config),
                         [f"OUTPUT_FALLBACK_ROOTS entry {locked} is not used: this process cannot read it"])

    def test_rejected_lines_reach_the_startup_log(self):
        config = self.load(str(self.root / "gone"))
        self.assertEqual(len(config_module.rejected_env_lines(config)), 1)


class TestGroupedMissingSources(DriftCase):
    """2026-12-23-matching-15: a grouped unit's source is its own part folders, not the shared parent."""

    def books(self, folder: Path, *names: str) -> dict[str, str]:
        """Part folders under ``folder``, then {book name: state key} as the scanner keys them."""
        for name in names:
            (folder / name).mkdir(parents=True)
            (folder / name / "01.mp3").write_bytes(b"x" * 10)
        found = units.discover_units(self.lib, CONFIG.ignore_globs)
        return {unit.name: unit.rel_path for unit in found}

    def missing(self) -> list[dict]:
        return drift.report(self.state)["missing_sources"]

    def test_deleted_book_beside_a_surviving_book_is_missing(self):
        shelf = self.lib / "Shelf"
        keys = self.books(shelf, "Alpha Part 1", "Alpha Part 2", "Beta Part 1", "Beta Part 2")
        self.assertIn(units.BUCKET_SEPARATOR, keys["Alpha"])
        for key in keys.values():
            self.state.save(UnitState(key, "held"))
        self.assertEqual(self.missing(), [])
        shutil.rmtree(shelf / "Alpha Part 1")
        shutil.rmtree(shelf / "Alpha Part 2")
        before = self.snapshot()
        # the survivor is now Shelf's only bucket and re-keys alone, but its parts are there
        self.assertEqual(self.missing(), [{"path": keys["Alpha"]}])
        self.assertEqual(self.snapshot(), before)

    def test_book_with_one_part_left_is_not_missing(self):
        shelf = self.lib / "Shelf"
        keys = self.books(shelf, "Alpha Part 1", "Alpha Part 2", "Beta Part 1", "Beta Part 2")
        self.state.save(UnitState(keys["Alpha"], "held"))
        shutil.rmtree(shelf / "Alpha Part 2")
        self.assertEqual(self.missing(), [])

    def test_parent_with_its_own_audio_does_not_hide_a_deleted_book(self):
        shelf = self.lib / "Shelf"
        shelf.mkdir()
        (shelf / "intro.mp3").write_bytes(b"x")
        keys = self.books(shelf, "Alpha Part 1", "Alpha Part 2")
        self.state.save(UnitState(keys["Alpha"], "held"))
        shutil.rmtree(shelf / "Alpha Part 1")
        shutil.rmtree(shelf / "Alpha Part 2")
        self.assertEqual(self.missing(), [{"path": keys["Alpha"]}])

    def test_root_level_bucket_of_loose_files(self):
        for name in ("Alpha Part 1.mp3", "Alpha Part 2.mp3", "Beta Part 1.mp3", "Beta Part 2.mp3"):
            (self.lib / name).write_bytes(b"x" * 10)
        keys = {unit.name: unit.rel_path for unit in units.discover_units(self.lib, CONFIG.ignore_globs)}
        self.assertTrue(keys["Alpha"].startswith("." + units.BUCKET_SEPARATOR))
        self.state.save(UnitState(keys["Alpha"], "held"))
        self.state.save(UnitState(keys["Beta"], "held"))
        self.assertEqual(self.missing(), [])
        (self.lib / "Alpha Part 1.mp3").unlink()
        (self.lib / "Alpha Part 2.mp3").unlink()
        self.assertEqual(self.missing(), [{"path": keys["Alpha"]}])

    def test_every_scanned_bucket_is_present(self):
        """bucket_present() reads a bucket exactly as group() keys it, non-Latin names included."""
        self.books(self.lib / "Shelf", "Alpha Part 1", "Alpha Part 2", "Beta Disc 1", "Beta Disc 2",
                   "Disc 1", "Disc 2", "Война Part 1", "Война Part 2")
        shared = [u for u in units.discover_units(self.lib, CONFIG.ignore_globs) if u.key]
        self.assertEqual(len(shared), 4)
        for unit in shared:
            self.assertIs(units.bucket_present(self.lib, CONFIG.ignore_globs, unit.rel_path), True,
                          unit.rel_path)

    def test_unreadable_parent_is_not_reported_missing(self):
        shelf = self.lib / "Shelf"
        keys = self.books(shelf, "Alpha Part 1", "Alpha Part 2", "Beta Part 1", "Beta Part 2")
        self.state.save(UnitState(keys["Alpha"], "held"))
        real = os.scandir

        def scandir(path="."):
            if os.fspath(path) == str(shelf):
                raise PermissionError(13, "denied", str(path))
            return real(path)

        shutil.rmtree(shelf / "Alpha Part 1")
        shutil.rmtree(shelf / "Alpha Part 2")
        with patch("audiobind.units.os.scandir", scandir):
            self.assertIsNone(units.bucket_present(self.lib, CONFIG.ignore_globs, keys["Alpha"]))
            self.assertEqual(self.missing(), [])

    def test_deleted_ingest_bucket_is_missing(self):
        inbox = self.root / "ingest"
        torrent = inbox / "Torrent"
        for name in ("Alpha Part 1", "Alpha Part 2", "Beta Part 1", "Beta Part 2"):
            (torrent / name).mkdir(parents=True)
            (torrent / name / "01.mp3").write_bytes(b"x" * 10)
        with patch.multiple(CONFIG, ingest_dir=str(inbox)):
            found = units.discover_ingest_units(inbox, CONFIG.ignore_globs)
            keys = {unit.name: unit.state_key for unit in found}
            self.assertIn(units.BUCKET_SEPARATOR, keys["Alpha"])
            self.state.save(UnitState(keys["Alpha"], "held"))
            self.state.save(UnitState(keys["Beta"], "held"))
            self.assertEqual(self.missing(), [])
            shutil.rmtree(torrent / "Alpha Part 1")
            shutil.rmtree(torrent / "Alpha Part 2")
            self.assertEqual(self.missing(), [{"path": keys["Alpha"]}])
