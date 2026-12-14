import io
import json
from contextlib import redirect_stdout
from unittest.mock import patch

from audiobind import cli, drift

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.config import CONFIG
from audiobind.state import UnitState
from tests.live import LiveServerCase
from tests.test_library_drift import DriftCase


class TestDriftCLI(DriftCase):
    def test_cli_drift_json_matches_report_without_initializing_state(self):
        (self.lib / "untracked").mkdir()
        stream = io.StringIO()
        before = self.snapshot()
        with (
            patch.object(CONFIG, "state_dir", self.state.path.parent),
            patch.object(cli, "setup_logging", side_effect=AssertionError("audit must not open a log")),
            redirect_stdout(stream),
        ):
            self.assertEqual(cli.main(["library", "drift", "--json", "--limit", "0"]), 0)
        self.assertEqual(json.loads(stream.getvalue()), drift.report(self.state, limit=0))
        self.assertEqual(self.snapshot(), before)

    def test_cli_drift_text_prints_the_older_output_folder(self):
        old = self.root / "old-root"
        (old / "A").mkdir(parents=True)
        (old / "A" / "B.m4b").write_bytes(b"m4b")
        (self.lib / "A").mkdir()
        self.state.save(UnitState("A", "converted", output="/output/A/B.m4b", output_root=str(old)))
        stream = io.StringIO()
        with patch.object(CONFIG, "state_dir", self.state.path.parent), redirect_stdout(stream):
            self.assertEqual(cli.main(["library", "drift"]), 0)
        text = stream.getvalue()
        self.assertIn("Missing outputs (0)", text)
        self.assertIn(f"Older output folder (1)\n  A -> /output/A/B.m4b (found in {old})\n", text)


class TestAdoptLegacyEntryPoints(DriftCase):
    """ADOPT-LEGACY runs in `library adopt`, in `library drift` and at the start of scan_once."""

    def setUp(self):
        super().setUp()
        self.old = self.root / "old-output"
        (self.old / "A").mkdir(parents=True)
        (self.old / "A" / "B.m4b").write_bytes(b"m4b")
        # ADOPT-ROOTS: the old folder is found only because it is configured, never as a sibling
        roots = patch.object(CONFIG, "output_fallback_roots", (self.old,))
        roots.start()
        self.addCleanup(roots.stop)
        (self.lib / "A").mkdir()
        self.state.save(UnitState("A", "converted", output="/output/A/B.m4b"))
        self.state.connection.execute("UPDATE units SET output_root = '' WHERE path = 'A'")
        self.state.connection.commit()

    def cli(self, *argv):
        stream = io.StringIO()
        with patch.object(CONFIG, "state_dir", self.state.path.parent), redirect_stdout(stream):
            self.assertEqual(cli.main(list(argv)), 0)
        return stream.getvalue()

    def test_library_adopt_prints_pairs_then_one_line_when_empty(self):
        self.assertEqual(self.cli("library", "adopt"), f"  A -> {self.old}\n")
        self.assertEqual(self.state.get("A").output_root, str(self.old))
        self.assertEqual(self.cli("library", "adopt"), "No legacy outputs to adopt.\n")

    def test_library_drift_adopts_before_reporting(self):
        report = json.loads(self.cli("library", "drift", "--json"))
        self.assertEqual(report["missing_outputs"], [])
        self.assertEqual(report["elsewhere_outputs"],
                         [{"path": "A", "output": "/output/A/B.m4b", "folder": str(self.old)}])
        self.assertEqual(self.state.get("A").output_root, str(self.old))

    def test_scan_once_adopts_at_its_start(self):
        from audiobind import daemon, ingest
        from audiobind.control import CONTROL

        CONTROL.resume()
        CONTROL.clear_stop()
        self.addCleanup(CONTROL.resume)
        with (
            patch.object(daemon, "discover_units", return_value=[]),
            patch.object(ingest, "discover", return_value=[]),
            self.assertLogs("audiobind", level="INFO") as logs,
        ):
            daemon.scan_once(self.state)
        self.assertEqual(self.state.get("A").output_root, str(self.old))
        self.assertIn(f"drift: adopted 1 row(s) published under {self.old}", logs.output[0])


class TestDriftRoute(LiveServerCase):
    def test_drift_route_is_gone(self):
        """REMOVE-AUDIT: the audit panel was removed at the owner's request, so its drift route is gone.

        This case fails if anyone adds the route back: GET and POST must both answer 404.
        """
        self.assertEqual(self.request("/api/library/drift")[0], 404)
        self.assertEqual(self.post({}, "/api/library/drift")[0], 404)


class TestCoversCLI(DriftCase):
    def test_cli_cover_report_json_without_initializing_state(self):
        stream = io.StringIO()
        before = self.snapshot()
        with (
            patch.object(CONFIG, "state_dir", self.state.path.parent),
            patch.object(cli, "setup_logging", side_effect=AssertionError("audit must not open a log")),
            redirect_stdout(stream),
        ):
            self.assertEqual(cli.main(["covers", "audit", "--json"]), 0)
        self.assertEqual(json.loads(stream.getvalue()), {
            "counts": {"ok": 0, "missing": 0, "too_small": 0, "not_square": 0, "unreadable": 0},
            "offenders": [], "duplicates": [],
        })
        self.assertEqual(self.snapshot(), before)


class TestCoversRoute(LiveServerCase):
    def test_covers_route_is_gone(self):
        """REMOVE-AUDIT: the audit panel was removed at the owner's request, so its covers route is gone.

        This case fails if anyone adds the route back: GET and POST must both answer 404.
        """
        self.assertEqual(self.request("/api/library/covers")[0], 404)
        self.assertEqual(self.post({}, "/api/library/covers")[0], 404)


class TestRowSaysItsFileIsGone(DriftCase):
    """SELF-CORRECT-6: the detail panel of a row whose output resolves nowhere says so."""

    GONE = "The published file is no longer in the output folder"

    def test_panel_sentence_only_when_the_output_resolves_nowhere(self):
        present = self.out / "A" / "A.m4b"
        present.parent.mkdir()
        present.write_bytes(b"m4b")
        self.state.save(UnitState("A", "converted", title="Present", output="/output/A/A.m4b",
                                  output_root=str(self.out)))
        self.state.save(UnitState("B", "converted", title="Gone", output="/output/B/B.m4b",
                                  output_root=str(self.out)))
        page = render_with_details(self.state, status="all")
        self.assertEqual(page.count(self.GONE), 1)
        gone_panel = page.split(self.GONE, 1)[0].rsplit('<section class="dd"', 1)[1]
        self.assertIn('data-path="B"', gone_panel)
        self.assertEqual(self.state.get("B").status, "converted")


class TestOfflineAuditCLI(DriftCase):
    def test_closed_database_does_not_acquire_sqlite_sidecars(self):
        directory = self.state.path.parent
        self.state.close()
        before = self.snapshot()
        with patch.object(CONFIG, "state_dir", directory), redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["library", "drift", "--json"]), 0)
            self.assertEqual(cli.main(["covers", "audit", "--json"]), 0)
        self.assertEqual(self.snapshot(), before)
