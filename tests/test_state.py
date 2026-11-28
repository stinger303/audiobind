import pathlib
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from audiobind import matching, pipeline
from audiobind.config import CONFIG
from audiobind.state import State, UnitState
from audiobind.units import BookUnit


class TestAsinOverride(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_roundtrip_on_an_existing_unit(self):
        self.state.save(UnitState(path="A/B", status="review", title="B"))
        self.state.set_asin_override("A/B", "B005EHN61O")
        self.assertEqual(self.state.get_asin_override("A/B"), "B005EHN61O")

    def test_override_creates_a_row_when_the_unit_is_unknown(self):
        self.state.set_asin_override("New/Book", "B005EHN61O")
        self.assertEqual(self.state.get_asin_override("New/Book"), "B005EHN61O")

    def test_default_is_empty(self):
        self.state.save(UnitState(path="C/D", status="review"))
        self.assertEqual(self.state.get_asin_override("C/D"), "")


class TestDelete(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_delete_removes_the_row(self):
        self.state.save(UnitState(path="A/B", status="converted", title="B"))
        self.assertIsNotNone(self.state.get("A/B"))
        self.assertTrue(self.state.delete("A/B"))
        self.assertIsNone(self.state.get("A/B"))

    def test_delete_nonexistent_returns_false(self):
        self.assertFalse(self.state.delete("nowhere"))

    def test_delete_only_removes_the_target_row(self):
        self.state.save(UnitState(path="A/1", status="converted"))
        self.state.save(UnitState(path="A/2", status="held"))
        self.assertTrue(self.state.delete("A/1"))
        self.assertIsNone(self.state.get("A/1"))
        self.assertIsNotNone(self.state.get("A/2"))


class TestRev(unittest.TestCase):
    """rev() is the page's change signature: it must move even when a re-check
    ends in the same status and the counts do not change."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.state.save(UnitState(path="A/B", status="review", title="B"))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_rev_moves_when_a_row_is_rewritten_with_the_same_status(self):
        before = self.state.rev()
        counts_before = self.state.counts()
        self.state.save(UnitState(path="A/B", status="review", title="B"))
        self.assertNotEqual(self.state.rev(), before)
        self.assertEqual(self.state.counts(), counts_before)

    def test_rev_changes_when_the_count_changes(self):
        before = self.state.rev()
        self.state.save(UnitState(path="A/C", status="held", title="C"))
        self.assertNotEqual(self.state.rev(), before)


#: the units table as a database created before 0.15 had it - before every additive column
LEGACY_UNITS = """CREATE TABLE units (
    path TEXT PRIMARY KEY, status TEXT NOT NULL, confidence TEXT, asin TEXT, title TEXT,
    author TEXT, hours REAL, files INTEGER, output TEXT, note TEXT, updated_at REAL)"""


class TestOutputRoot(unittest.TestCase):
    """SELF-CORRECT-1: a published row records which output folder it was written to."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.directory = pathlib.Path(self.dir.name)
        settings = patch.object(CONFIG, "output_root", pathlib.Path("/today"))
        settings.start()
        self.addCleanup(settings.stop)

    def open(self) -> State:
        state = State(self.directory)
        self.addCleanup(state.close)
        return state

    def stored_root(self, state: State, path: str) -> str:
        return state.connection.execute("SELECT output_root FROM units WHERE path = ?", (path,)).fetchone()[0]

    def test_upgrade_adds_the_column_and_keeps_every_row_and_output(self):
        connection = sqlite3.connect(self.directory / "audiobind.db")
        connection.execute(LEGACY_UNITS)
        connection.executemany(
            "INSERT INTO units (path, status, output, updated_at) VALUES (?, ?, ?, 0)",
            [("A", "converted", "/output/A/A.m4b"), ("B", "review", None), ("C", "ready", "rel/C.m4b")],
        )
        connection.commit()
        connection.close()
        state = self.open()
        columns = {row[1]: row for row in state.connection.execute("PRAGMA table_info(units)")}
        self.assertIn("output_root", columns)
        self.assertEqual(columns["output_root"][3], 1, "NOT NULL")
        self.assertEqual(
            [tuple(row) for row in state.connection.execute(
                "SELECT path, status, output, output_root FROM units ORDER BY path")],
            [("A", "converted", "/output/A/A.m4b", ""), ("B", "review", None, ""),
             ("C", "ready", "rel/C.m4b", "")],
        )
        self.assertEqual(state.get("A").output_root, "")

    def test_save_records_todays_root_with_a_new_output(self):
        state = self.open()
        state.save(UnitState("A", "converted", output="/output/A/A.m4b"))
        self.assertEqual(state.get("A").output_root, "/today")
        state.save(UnitState("B", "review"))
        self.assertEqual(self.stored_root(state, "B"), "")

    def test_resave_of_the_same_output_keeps_the_recorded_root(self):
        state = self.open()
        state.save(UnitState("A", "converted", output="/output/A/A.m4b"))
        with patch.object(CONFIG, "output_root", pathlib.Path("/tomorrow")):
            state.save(UnitState("A", "converted", output="/output/A/A.m4b", note="re-checked"))
            self.assertEqual(state.get("A").output_root, "/today")
            # a new output is a new publication, written under the folder in use now
            state.save(UnitState("A", "converted", output="/output/A/A2.m4b"))
            self.assertEqual(state.get("A").output_root, "/tomorrow")
            # an explicit root (a fresh publish to the same name) wins
            state.save(UnitState("A", "converted", output="/output/A/A2.m4b", output_root="/explicit"))
            self.assertEqual(state.get("A").output_root, "/explicit")
        state.save(UnitState("A", "review", output=""))
        self.assertEqual(state.get("A").output_root, "")

    def test_legacy_row_without_a_root_is_not_stamped_by_a_resave(self):
        state = self.open()
        state.save(UnitState("A", "converted", output="/output/A/A.m4b"))
        state.connection.execute("UPDATE units SET output_root = '' WHERE path = 'A'")
        state.save(UnitState("A", "converted", output="/output/A/A.m4b", note="re-checked"))
        self.assertEqual(self.stored_root(state, "A"), "")

    def test_set_output_records_todays_root(self):
        state = self.open()
        state.save(UnitState("A", "converted", output="/output/A/A.m4b", output_root="/old"))
        self.assertTrue(state.set_output("A", "/output/Author/A/A.m4b"))
        self.assertEqual(state.get("A").output_root, "/today")

    def test_a_fresh_publish_records_todays_root_even_under_the_same_name(self):
        state = self.open()
        state.save(UnitState("Book", "converted", output="/output/A/A.m4b", output_root="/old"))
        unit = BookUnit(path="/lib/Book", name="Book", parent="/lib", parts=[], rel_path="Book")
        audit = pipeline.Audit(unit=unit, match=matching.Match(product=None), confidence="HIGH")
        result = SimpleNamespace(path="/output/A/A.m4b", size=1e6, duration=3600, chapters=3,
                                 chapters_source="audnex")
        pipeline.record(state, audit, "converted", output="/output/A/A.m4b", result=result)
        self.assertEqual(state.get("Book").output_root, "/today")
        # a re-check that keeps the published file (no result) keeps the folder it is in
        with patch.object(CONFIG, "output_root", pathlib.Path("/tomorrow")):
            pipeline.record(state, audit, "converted", output="/output/A/A.m4b")
        self.assertEqual(state.get("Book").output_root, "/today")

    def test_light_listing_carries_the_root(self):
        state = self.open()
        state.save(UnitState("A", "converted", output="/output/A/A.m4b"))
        self.assertEqual([u.output_root for u in state.all(blobs=False)], ["/today"])


if __name__ == "__main__":
    unittest.main()
