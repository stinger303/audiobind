"""audiobind-2026-12-28-F03: a scan that fails is said on the page, not only in the container log.

Before: the daemon loop only ran ``log.exception("scan failed")``. The failed pass never closed its run row,
so the "Scan finished ..." toast never fired, and the header went on reading "Last scan finished 2 days ago"
with no reason given. Now:

* ``daemon.record_scan_failure`` stores ``{at, reason, run_id}`` under the meta key ``last_scan_error``. The
  reason says what failed and what to check (an unlistable library root names the mount);
* ``web.scan_failure`` returns it until a pass finishes after it. ``render()`` puts "Last scan failed ...:
  <reason>" beside the scan age, and ``snapshot()`` sends it as ``scan_error``;
* the status poll toasts "Scan failed: <reason>" once for a new failure and fills in the header line.
"""

import errno
import json
import pathlib
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from audiobind import daemon, web
from audiobind.control import Control
from audiobind.state import State, UnitState

try:
    from test_manual_outcome import function_source
except ImportError:  # run from the repo root
    from tests.test_manual_outcome import function_source


class LoopReached(BaseException):
    pass


def root_unlistable(root):
    # exactly what units.discover raises for a library root it cannot list
    return OSError(errno.ENOENT, "library root cannot be listed: No such file or directory", str(root))


class StateCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()


class TestDaemonRecordsTheFailure(StateCase):
    def run_loop_once(self, error):
        """One iteration of daemon.run(): scan_once opens a run row and raises ``error``; the loop is
        stopped at the refresh_series call that follows the except block."""
        state = self.state
        opened = []

        def scan_once(st, force=False):
            opened.append(st.start_run())
            raise error

        with mock.patch.object(daemon, "CONTROL", Control()), \
                mock.patch.object(daemon, "State", return_value=state), \
                mock.patch.object(daemon.CONFIG, "ensure_dirs"), \
                mock.patch.object(daemon.CONFIG, "web_enabled", False), \
                mock.patch.object(daemon, "install_sigterm"), \
                mock.patch.object(daemon.encode, "reclaim_stale_attempts", return_value=[]), \
                mock.patch.object(daemon, "restore_controls"), \
                mock.patch.object(daemon, "set_effective"), \
                mock.patch.object(daemon.ingest, "check_at_start"), \
                mock.patch.object(daemon.queue_reconcile, "reconcile"), \
                mock.patch.object(daemon.watcher_mod.WATCHER, "start"), \
                mock.patch.object(daemon.watcher_mod.WATCHER, "autostart", False), \
                mock.patch.object(daemon, "scan_once", side_effect=scan_once), \
                mock.patch.object(daemon, "refresh_series", side_effect=LoopReached), \
                self.assertLogs(daemon.log, "ERROR"), \
                self.assertRaises(LoopReached):
            daemon.run()
        return opened[0]

    def test_an_unlistable_library_root_is_stored_with_a_remedy_and_the_run_row(self):
        root = daemon.CONFIG.library_root
        before = time.time()
        run_id = self.run_loop_once(root_unlistable(root))
        err = self.state.get_meta(web.SCAN_ERROR_KEY)
        self.assertIsInstance(err, dict, "the loop recorded nothing - the failure is only in the log")
        self.assertGreaterEqual(err["at"], before)
        self.assertEqual(err["run_id"], run_id)
        self.assertEqual(
            err["reason"],
            f"the library folder {root} cannot be listed (No such file or directory) - "
            "check that it is mounted and readable")

    def test_other_errors_say_what_failed_and_where_to_look(self):
        self.assertEqual(
            daemon.scan_failure_reason(OSError(errno.EACCES, "Permission denied", "/output/x.m4b")),
            "a file or folder could not be read or written: Permission denied (/output/x.m4b) - "
            "the container log has the details")
        self.assertEqual(
            daemon.scan_failure_reason(sqlite3.OperationalError("database or disk is full")),
            "the state database failed: database or disk is full - "
            "check that /config is writable and not full")
        self.assertEqual(
            daemon.scan_failure_reason(ValueError("bad")),
            "an unexpected error (ValueError: bad) - the container log has the details")

    def test_a_failure_before_any_run_row_records_run_id_zero(self):
        rid = self.state.start_run()
        self.state.finish_run(rid, 0, 0, 0, 0)
        daemon.record_scan_failure(self.state, ValueError("x"))
        self.assertEqual(self.state.get_meta(web.SCAN_ERROR_KEY)["run_id"], 0)

    def test_recording_never_raises_when_the_database_is_the_problem(self):
        with mock.patch.object(self.state, "set_meta", side_effect=sqlite3.OperationalError("locked")), \
                self.assertLogs(daemon.log, "WARNING"):
            daemon.record_scan_failure(self.state, ValueError("x"))


class TestPageSaysSo(StateCase):
    def setUp(self):
        super().setUp()
        self.state.save(UnitState(path="A/1", status="converted", title="T"))
        rid = self.state.start_run()
        self.state.finish_run(rid, 1, 1, 0, 0)

    def fail(self, reason="the library folder /library cannot be listed (No such file or directory) - "
                          "check that it is mounted and readable", at=None):
        self.state.set_meta(web.SCAN_ERROR_KEY, {"at": at or time.time() + 1, "reason": reason, "run_id": 9})

    def test_the_header_names_the_failure_beside_the_scan_age(self):
        self.fail(reason="the library folder <x> cannot be listed - check that it is mounted and readable")
        page = web.render(self.state)
        self.assertIn('<span class="ab-scan-age">Last scan finished ', page)
        self.assertRegex(
            page, r'<span class="ab-scan-age ab-scan-fail" id="ab-scan-fail" role="status">Last scan failed '
                  r"\d+s ago: the library folder &lt;x&gt; cannot be listed - check that it is mounted")
        self.assertEqual(web.snapshot(self.state)["scan_error"]["run_id"], 9)

    def test_nothing_failed_keeps_the_line_hidden_and_the_snapshot_null(self):
        page = web.render(self.state)
        self.assertIn('id="ab-scan-fail" role="status" hidden></span>', page)
        self.assertNotIn("Last scan failed", page)
        self.assertIsNone(web.snapshot(self.state)["scan_error"])

    def test_a_pass_that_finishes_after_the_failure_clears_it(self):
        self.fail(at=time.time() - 5)
        self.assertIsNotNone(web.scan_failure(self.state))
        rid = self.state.start_run()
        self.state.finish_run(rid, 0, 0, 0, 0)
        self.assertIsNone(web.scan_failure(self.state))
        self.assertNotIn("Last scan failed", web.render(self.state))


HARNESS = """
const els = {'ab-scan-fail': {hidden: true, textContent: ''}};
const document = {getElementById: id => els[id] || null};
const toasts = [];
function abToast(text) { toasts.push(text); }
let abScanToastDone = false, abPassRun = 0;
%(functions)s
const out = {};
%(body)s
console.log(JSON.stringify(out));
"""


class TestPollAnnouncesIt(unittest.TestCase):
    def run_js(self, body: str) -> dict:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        names = ("abScanSummary", "abScanFinishedToast")
        functions = "\n".join(function_source(web.SCRIPT, n) for n in names)
        with tempfile.TemporaryDirectory() as tmp:
            js = pathlib.Path(tmp) / "fail.js"
            js.write_text(HARNESS % {"functions": functions, "body": body}, encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_a_pass_seen_running_that_fails_is_toasted_once_with_its_reason(self):
        out = self.run_js("""
        const now = Date.now() / 1000;
        const open = {id: 7, started_at: now, finished_at: null};
        abScanFinishedToast({scan: {scanning: false}, last_run: {id: 6, finished_at: 5}, scan_error: null});
        abScanFinishedToast({scan: {scanning: true}, last_run: open, scan_error: null});
        const why = 'the library folder /library cannot be listed';
        const failed = {scan: {scanning: false}, last_run: open,
                        scan_error: {at: now + 1, reason: why, run_id: 7}};
        abScanFinishedToast(failed);
        abScanFinishedToast(failed);   // announced once
        out.toasts = toasts.slice();
        out.line = [els['ab-scan-fail'].hidden, els['ab-scan-fail'].textContent];
        out.passRun = abPassRun;
        const next = {id: 8, started_at: now, finished_at: now + 3};
        abScanFinishedToast({scan: {scanning: false}, last_run: next, scan_error: null});
        out.cleared = [els['ab-scan-fail'].hidden, els['ab-scan-fail'].textContent];
        """)
        self.assertEqual(out["toasts"], ["Scan failed: the library folder /library cannot be listed"])
        self.assertEqual(out["line"],
                         [False, "Last scan failed just now: the library folder /library cannot be listed"])
        self.assertEqual(out["passRun"], 0)
        self.assertEqual(out["cleared"], [True, ""])

    def test_an_old_failure_already_in_the_header_is_not_toasted_on_load(self):
        out = self.run_js("""
        const old = {scan: {scanning: false}, last_run: {id: 6, finished_at: 5},
                     scan_error: {at: Date.now() / 1000 - 600, reason: 'x', run_id: 0}};
        abScanFinishedToast(old);
        abScanFinishedToast(old);
        out.toasts = toasts.slice();
        """)
        self.assertEqual(out["toasts"], [])


if __name__ == "__main__":
    unittest.main()
