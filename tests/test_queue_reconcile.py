"""Queue reconciliation through scans and the status page."""

from unittest import mock

from audiobind import daemon
from audiobind.control import CONTROL
from audiobind.state import UnitState

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase


class TestQueueReconcile(LiveServerCase):
    def scan(self):
        # No audio/catalog work is required to check the queue's filesystem state.
        with mock.patch.object(daemon, "process_unit"), mock.patch.object(daemon.PREFETCH, "schedule"):
            daemon.scan_once(self.state)

    def test_two_scans_archive_a_missing_row_and_keep_a_present_row(self):
        self.state.save(UnitState("Missing", "held", note="runtime conflict"))
        self.state.save(UnitState("Present", "review", note="check edition"))
        (self.lib / "Present").mkdir()
        self.scan()
        self.assertEqual(self.state.get("Missing").status, "held")
        self.scan()
        self.assertEqual(self.state.get("Present").status, "review")
        self.assertEqual(self.state.get("Missing").status, "gone")
        self.assertEqual(self.state.get("Missing").note, "runtime conflict")

        _, page = self.request("/?status=attention", raw=True)
        self.assertIn(b"1 row whose source is gone", page)
        status, body = self.post({"action": "reconcile_queue"}, path="/api/control")
        self.assertEqual(status, 200, body)
        self.assertEqual(self.state.get("Missing").status, "gone")
        _, page = self.request("/?status=attention", raw=True)
        self.assertNotIn(b"1 row whose source is gone", page)

        (self.lib / "Missing").mkdir()
        self.scan()
        self.assertEqual(self.state.get("Missing").status, "held")

    def test_running_ingest_job_breaks_the_missing_streak(self):
        root = self.root / "ingest"
        root.mkdir()
        key = "ingest:Running"
        self.state.save(UnitState(key, "review"))
        with mock.patch.object(daemon.ingest, "ingest_root", return_value=root):
            self.scan()
            CONTROL.begin_unit(key)
            try:
                self.scan()
                self.assertEqual(self.state.get(key).status, "review")
            finally:
                CONTROL.end_unit()
            self.scan()
            self.assertEqual(self.state.get(key).status, "review")
            self.scan()
            self.assertEqual(self.state.get(key).status, "gone")

    def test_startup_keeps_rows_with_outputs_and_never_touches_converted(self):
        from audiobind.queue_reconcile import reconcile

        output = self.out / "Book.m4b"
        output.touch()
        self.state.save(UnitState("Published", "review", output=str(output)))
        self.state.save(UnitState("Converted", "converted"))
        self.state.save(UnitState("Stale", "failed", note="old failure"))
        converted = self.state.get("Converted")
        reconcile(self.state, startup=True)
        self.assertEqual(self.state.get("Stale").status, "gone")
        self.assertEqual(self.state.get("Published").status, "review")
        self.assertEqual(self.state.get("Converted"), converted)

    def test_on_demand_checks_a_legacy_collision_before_archiving(self):
        output = self.out / "Author" / "Book.m4b"
        output.parent.mkdir()
        output.touch()
        self.state.save(UnitState("Missing", "review", note=(
            "Output collision: Book.m4b already exists, but Audiobind cannot verify it."
        )))
        for _ in range(2):
            status, result = self.post({"action": "reconcile_queue"}, path="/api/control")
            self.assertEqual(status, 200, result)
            self.assertEqual(result["gone"], 0)
        output.unlink()
        for gone in (0, 1):
            status, result = self.post({"action": "reconcile_queue"}, path="/api/control")
            self.assertEqual(status, 200, result)
            self.assertEqual(result["gone"], gone)
        _, page = self.request("/", raw=True)
        self.assertIn(b"1 row whose source is gone", page)

    def test_return_between_scans_breaks_the_streak(self):
        source = self.lib / "Missing"
        self.state.save(UnitState("Missing", "held"))
        self.scan()
        source.mkdir()
        self.scan()
        source.rmdir()
        self.scan()
        self.assertEqual(self.state.get("Missing").status, "held")
        self.scan()
        self.assertEqual(self.state.get("Missing").status, "gone")
