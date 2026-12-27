"""2026-12-25-ux-2: a dry-run pass must not report its planned books as converted.

Red before the fix: scan_once counted a new "ready" row (pipeline.nothing_written records
"ready" / "dry run - nothing written" in a dry run) as "converted", so a first scan in preview
mode announced "3 converted" while the output folder stayed empty.
"""

import pathlib
import sqlite3
import tempfile
import unittest
from unittest import mock

from audiobind import daemon, ingest
from audiobind.control import CONTROL
from audiobind.state import State, UnitState
from audiobind.units import BookUnit


def library_unit(rel: str) -> BookUnit:
    return BookUnit(
        path=f"/library/{rel}", name=rel.split("/")[-1], parent=rel.split("/")[0], parts=[], rel_path=rel
    )


class TestDryRunBooksAreCountedAsPlanned(unittest.TestCase):
    def setUp(self):
        CONTROL.resume()
        CONTROL.clear_stop()
        self.addCleanup(CONTROL.resume)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.state = State(pathlib.Path(self.dir.name))
        self.addCleanup(self.state.close)

    def scan(self, units, process):
        with (
            mock.patch.object(daemon, "discover_units", return_value=units),
            mock.patch.object(ingest, "discover", return_value=[]),
            mock.patch.object(daemon.PREFETCH, "schedule"),
            mock.patch.object(daemon, "process_unit", side_effect=process),
        ):
            return daemon.scan_once(self.state)

    def test_planned_and_published_books_are_counted_apart(self):
        units = [library_unit("A/One"), library_unit("A/Two"), library_unit("A/Three")]

        def process(state, unit, log=print, **_kw):
            if unit.rel_path == "A/Three":
                state.save(UnitState(path=unit.state_key, status="converted", output="/out/Three.m4b"))
            else:  # what pipeline.nothing_written records in a dry run
                state.save(UnitState(path=unit.state_key, status="ready", note="dry run - nothing written"))

        summary = self.scan(units, process)

        self.assertEqual(summary["converted"], 1, "a dry-run plan was counted as a conversion")
        self.assertEqual(summary["planned"], 2)
        run = self.state.last_run(finished_only=True)
        self.assertEqual((run["seen"], run["converted"], run["planned"]), (3, 1, 2))

    def test_an_all_dry_run_first_scan_converts_nothing(self):
        units = [library_unit("A/One"), library_unit("A/Two")]

        def process(state, unit, log=print, **_kw):
            state.save(UnitState(path=unit.state_key, status="ready", note="dry run - nothing written"))

        summary = self.scan(units, process)

        self.assertEqual((summary["converted"], summary["planned"]), (0, 2))
        run = self.state.last_run(finished_only=True)
        self.assertEqual((run["converted"], run["planned"]), (0, 2))


class TestRunsTableMigration(unittest.TestCase):
    def test_a_database_from_before_the_planned_column_opens_and_reads_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = State(pathlib.Path(tmp))
            path = state.path
            state.close()
            # rebuild runs as it was before 2026-12-25-ux-2, with one finished run in it
            con = sqlite3.connect(path)
            con.executescript(
                "DROP TABLE runs;"
                "CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at REAL, "
                "finished_at REAL, seen INTEGER, converted INTEGER, held INTEGER, failed INTEGER);"
                "INSERT INTO runs (started_at, finished_at, seen, converted, held, failed) "
                "VALUES (1, 2, 4, 1, 0, 0);"
            )
            con.commit()
            con.close()

            state = State(pathlib.Path(tmp))
            try:
                run = state.last_run(finished_only=True)
                self.assertEqual((run["converted"], run["planned"]), (1, 0))
                state.finish_run(state.start_run(), 2, 0, 0, 0, 2)
                self.assertEqual(state.last_run(finished_only=True)["planned"], 2)
            finally:
                state.close()


if __name__ == "__main__":
    unittest.main()
