import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from audiobind import auth, cli, drift, web
from audiobind.config import CONFIG
from audiobind.state import UnitState
from tests.live import LiveServerCase
from tests.test_fix_b9_delete_toast import function_source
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
    def test_get_drift_schema_and_post_refusal(self):
        (self.lib / "untracked").mkdir()
        status, body = self.request("/api/library/drift?limit=0")
        self.assertEqual(status, 200)
        self.assertEqual(set(body), {"missing_sources", "missing_outputs", "elsewhere_outputs", "orphans",
                                     "truncated"})
        self.assertEqual(body, drift.report(self.state, limit=0))
        self.assertEqual(self.request("/api/library/drift?limit=-1")[0], 400)
        self.assertEqual(self.post({}, "/api/library/drift")[0], 405)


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
    def test_get_cover_schema_and_post_refusal(self):
        status, body = self.request("/api/library/covers")
        self.assertEqual(status, 200)
        self.assertEqual(set(body), {"counts", "offenders", "duplicates"})
        self.assertEqual(self.post({}, "/api/library/covers")[0], 405)


class TestAuditAuth(LiveServerCase):
    def test_expired_session_is_refused_without_pruning_the_database(self):
        with (
            patch.object(auth.SESSIONS, "clock", return_value=0),
            patch.object(self.state, "delete_sessions", side_effect=AssertionError("report must not prune")),
        ):
            sid = auth.SESSIONS.create(self.state.credentials_version(), ttl=1)
            cookie = {"Cookie": f"{auth.COOKIE_NAME}={sid}"}
            with patch.object(auth.SESSIONS, "clock", return_value=2):
                for path in ("/api/library/drift", "/api/library/covers"):
                    self.assertEqual(self.request(path, headers=cookie)[0], 401)


class TestAuditCards(LiveServerCase):
    def test_cards_link_to_reports_in_library_and_review(self):
        for path in ("/?status=all", "/?status=attention"):
            status, body = self.request(path, raw=True)
            self.assertEqual(status, 200)
            for name, url in ((b"drift", b"drift"), (b"covers", b"covers")):
                card = body.split(b'id="ab-audit-' + name + b'"', 1)
                self.assertEqual(len(card), 2, path)
                self.assertIn(b'href="/api/library/' + url + b'"', card[1].split(b"</section>", 1)[0])


FILL_HARNESS = """
function el(extra) { return Object.assign({hidden: false, textContent: ''}, extra || {}); }
function link(key) {
  const b = el();
  return el({dataset: {count: key}, b, querySelector: () => b});
}
const KEYS = %s;
const links = KEYS.map(link);
const status = el();
const card = el({querySelectorAll: () => links, querySelector: () => status});
%s
abAuditFill(card, %s);
console.log(JSON.stringify({
  card: card.hidden, status: status.textContent,
  links: Object.fromEntries(links.map(l => [l.dataset.count,
                                            {hidden: l.hidden, n: String(l.b.textContent)}])),
}));
"""

DRIFT_KEYS = ["missing_sources", "missing_outputs", "elsewhere_outputs", "orphans"]


class TestStripShowsOnlyWhatNeedsAHuman(unittest.TestCase):
    """SELF-CORRECT-5: the page's own fill function, run under node against a stand-in DOM."""

    def fill(self, report: dict, keys=DRIFT_KEYS) -> dict:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the strip fill tests")
        source = function_source(web.SCRIPT, "abAuditFill")
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "fill.js"
            js.write_text(FILL_HARNESS % (json.dumps(keys), source, json.dumps(report)), encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def report(self, **counts) -> dict:
        body = {key: [{"path": f"{key}{i}"} for i in range(counts.get(key, 0))] for key in DRIFT_KEYS}
        body["truncated"] = counts.get("truncated", False)
        return body

    def test_zero_count_renders_no_pill_and_older_folder_pill_shows_when_non_zero(self):
        shown = self.fill(self.report(elsewhere_outputs=60, orphans=26))
        self.assertFalse(shown["card"])
        self.assertEqual(shown["links"]["elsewhere_outputs"], {"hidden": False, "n": "60"})
        self.assertEqual(shown["links"]["orphans"], {"hidden": False, "n": "26"})
        self.assertTrue(shown["links"]["missing_sources"]["hidden"])
        self.assertTrue(shown["links"]["missing_outputs"]["hidden"])

    def test_older_folder_pill_hidden_at_zero(self):
        shown = self.fill(self.report(orphans=1))
        self.assertTrue(shown["links"]["elsewhere_outputs"]["hidden"])

    def test_group_with_every_count_zero_is_suppressed(self):
        self.assertTrue(self.fill(self.report())["card"])
        covers = self.fill({"counts": {"ok": 0, "missing": 0}, "offenders": [], "duplicates": []},
                           keys=["ok", "missing", "duplicates"])
        self.assertTrue(covers["card"])

    def test_an_incomplete_walk_keeps_the_card_and_says_so(self):
        shown = self.fill(self.report(truncated=True))
        self.assertFalse(shown["card"])
        self.assertEqual(shown["status"], "Orphan walk incomplete")

    def test_markup_names_the_older_folder_pill_plainly(self):
        cards = web._audit_cards()
        drift_card = cards.split('id="ab-audit-drift"', 1)[1].split("</section>", 1)[0]
        pill = re.search(r'<a [^>]*data-count="elsewhere_outputs"[^>]*>', drift_card)
        self.assertIsNotNone(pill)
        self.assertIn('class="ab-audit-info"', pill.group(0))
        self.assertIn("hidden", pill.group(0))
        self.assertIn("no longer writes to", pill.group(0))
        self.assertIn(">Older output folder <b>", drift_card)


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
        page = web.render(self.state, status="all")
        self.assertEqual(page.count(self.GONE), 1)
        gone_panel = page.split(self.GONE, 1)[0].rsplit('<tr class="drow"', 1)[1]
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
