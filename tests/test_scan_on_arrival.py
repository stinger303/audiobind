"""SCAN-ON-ARRIVAL: a finished download asks for the next scan pass, and the scan buttons say what they do.

Owner's complaint: after pressing the scan button it "is still scanning" minutes later, and a book that
finished downloading waited up to SCAN_INTERVAL_MIN for the timer. Two changes, pinned here:

* the watcher calls CONTROL.request_scan() - the existing coalescing request - once per
  downloading -> downloaded transition (``_mark_downloaded`` and both complete branches of ``_adopt``);
  a torrent below DONE_PROGRESS, one already complete on a later cycle, a watcher dry run and a paused
  watcher ask for nothing; a failing request never ends the cycle;
* the Library page's buttons read **Scan for new books** and **Re-match all...**, the running pass reads
  ``Scanning N / M...`` on the button, ``abScanIdle`` restores the label exactly, and a finished pass
  toasts how long it took and what it found.
"""

import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from audiobind import ingest, qbit, watcher, web
from audiobind.control import CONTROL, Control
from audiobind.state import State, UnitState

try:
    from test_adopt_snatched import AdoptCase
    from test_manual_outcome import function_source
    from test_watcher import FakeQbit, WatcherCase
except ImportError:  # run from the repo root
    from tests.test_adopt_snatched import AdoptCase
    from tests.test_manual_outcome import function_source
    from tests.test_watcher import FakeQbit, WatcherCase

DIGEST = "c" * 40
ASIN = "B000SCANARR"


class ArrivalCase(WatcherCase):
    """A ``downloading`` row with a hash, a fake download client, and a spy on CONTROL.request_scan."""

    def setUp(self):
        super().setUp()
        FakeQbit.progress_map = {}
        self.addCleanup(lambda: setattr(FakeQbit, "progress_map", {}))
        self.want(ASIN)
        self.assertTrue(self.state.wishlist_set_status(ASIN, "downloading", torrent_hash=DIGEST))
        patch = mock.patch.object(CONTROL, "request_scan")
        self.asked = patch.start()
        self.addCleanup(patch.stop)

    def progress(self, value):
        FakeQbit.progress_map = {DIGEST: value}
        self.fake_tracker()  # no tracker request is expected: nothing is wanted
        return self.cycle()


class TestWatcherAsksForAScan(ArrivalCase):
    def test_a_completed_torrent_requests_exactly_one_scan(self):
        summary = self.progress(1.0)
        self.assertEqual(self.row(ASIN)["status"], "downloaded")
        self.assertEqual(summary["downloaded"], 1)
        self.asked.assert_called_once_with()

    def test_a_second_cycle_over_the_same_completed_torrent_requests_none(self):
        self.progress(1.0)
        self.progress(1.0)
        self.progress(1.0)
        self.assertEqual(self.asked.call_count, 1, "only the transition asks")

    def test_a_torrent_at_99_percent_requests_none(self):
        summary = self.progress(0.99)
        self.assertEqual(self.row(ASIN)["status"], "downloading")
        self.assertEqual(summary["downloaded"], 0)
        self.asked.assert_not_called()

    def test_finishing_on_a_later_cycle_asks_then(self):
        self.progress(0.9995)
        self.assertEqual(self.row(ASIN)["status"], "downloading")
        self.asked.assert_not_called()
        self.progress(1.0)
        self.asked.assert_called_once_with()

    def test_a_watcher_dry_run_requests_none_and_moves_the_row_as_before(self):
        CONTROL.set_watcher_dry_run(True)
        summary = self.progress(1.0)
        self.assertEqual((summary["watcher_dry_run"], summary["downloaded"]), (True, 1))
        self.assertEqual(self.row(ASIN)["status"], "downloaded", "the read-only bookkeeping is unchanged")
        self.asked.assert_not_called()

    def test_a_paused_watcher_requests_none(self):
        self.w.set_paused(self.state, True)
        summary = self.progress(1.0)
        self.assertEqual(summary, {"skipped": "paused"})
        self.assertEqual(self.row(ASIN)["status"], "downloading")
        self.asked.assert_not_called()

    def test_each_finished_book_asks_once(self):
        self.want("B000SCANTWO")
        self.state.wishlist_set_status("B000SCANTWO", "downloading", torrent_hash="d" * 40)
        FakeQbit.progress_map = {DIGEST: 1.0, "d" * 40: 1.0}
        self.fake_tracker()
        self.cycle()
        self.assertEqual(self.asked.call_count, 2)

    def test_a_failing_request_is_logged_and_the_cycle_goes_on(self):
        self.asked.side_effect = RuntimeError("control layer is down")
        with self.assertLogs("audiobind", level="ERROR") as logs:
            summary = self.progress(1.0)
        self.assertEqual(self.row(ASIN)["status"], "downloaded")
        self.assertEqual(summary["downloaded"], 1)
        self.assertEqual(summary["error"], "", "the failed request is not a cycle error")
        self.assertTrue(any("could not request a scan" in line for line in logs.output), logs.output)

    def test_the_request_never_starts_a_scan_from_the_watcher_thread(self):
        """Against the real Control: the request only sets the flag the daemon thread waits on."""
        fresh = Control()
        with mock.patch.object(watcher, "CONTROL", fresh):
            self.progress(1.0)
        self.assertTrue(fresh.scan_requested())
        self.assertFalse(fresh.scanning, "a pass is started by the daemon loop, never by the watcher")


class TestAdoptAsksForAScan(AdoptCase):
    """The adopt path: the torrent was already complete in the client when the row was first seen."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(CONTROL, "request_scan")
        self.asked = patch.start()
        self.addCleanup(patch.stop)

    def test_adopting_a_complete_torrent_requests_one_scan(self):
        self.snatched_cycle(1.0)
        self.assertEqual(self.row()["status"], "downloaded")
        self.asked.assert_called_once_with()

    def test_the_next_cycle_over_that_adopted_torrent_requests_none(self):
        self.snatched_cycle(1.0)
        self.fake_tracker()
        self.cycle()
        self.assertEqual(self.asked.call_count, 1)

    def test_adopting_an_unfinished_torrent_requests_none_until_it_finishes(self):
        self.snatched_cycle(0.4)
        self.assertEqual(self.row()["status"], "downloading")
        self.asked.assert_not_called()
        FakeQbit.progress_map = {qbit.info_hash(self.torrent_bytes()): 1.0}
        self.fake_tracker()
        self.cycle()
        self.assertEqual(self.row()["status"], "downloaded")
        self.asked.assert_called_once_with()

    @staticmethod
    def torrent_bytes():
        try:
            from test_watcher import TORRENT
        except ImportError:
            from tests.test_watcher import TORRENT
        return TORRENT

    def test_a_complete_torrent_whose_files_wait_in_the_watch_folder_requests_one_scan(self):
        """The 'waiting for the next scan' branch: the download's folder is on disk, no unit row yet."""
        name = "The Butchers Masquerade by Matt Dinniman"

        class Places(FakeQbit):
            def places(self, hashes):
                return {h: {"save_path": "/downloads", "progress": 1.0, "content_path": "/downloads/" + name}
                        for h in hashes}

        with tempfile.TemporaryDirectory() as root:
            (pathlib.Path(root) / name).mkdir()
            FakeQbit.progress_map = {}
            self.fake_tracker(*self.snatched_answers())
            with mock.patch.object(ingest, "ingest_root", return_value=pathlib.Path(root)), \
                    mock.patch.object(watcher, "make_qbit", lambda: Places()), \
                    mock.patch.object(watcher, "make_tracker", side_effect=AssertionError("preset")):
                self.w.run_cycle(self.state, trigger="test")
        row = self.row()
        self.assertEqual(row["status"], "downloaded")
        self.assertIn("the next scan converts them", row["note"])
        self.asked.assert_called_once_with()

    @staticmethod
    def snatched_answers():
        try:
            from test_adopt_snatched import TORRENT, answer, butcher
        except ImportError:
            from tests.test_adopt_snatched import TORRENT, answer, butcher
        return answer(butcher(snatched=1)), (200, {}, TORRENT)


class TestCoalescing(unittest.TestCase):
    """The request is the existing one: a flag, so requests pile up as exactly one more pass."""

    def test_a_request_during_a_scan_leaves_exactly_one_pending(self):
        c = Control()
        c.request_scan()
        self.assertTrue(c.scan_requested())
        # the daemon loop begins a pass: it reads the one-shot force flag and clears the request
        c.scan_force  # noqa: B018 - the property read is the consume
        c.clear_scan()
        c.begin_scan(13)
        self.assertFalse(c.scan_requested(), "nothing is pending while the pass runs")
        for _ in range(4):  # four downloads finish during the pass
            c.request_scan()
        self.assertTrue(c.scan_requested())
        self.assertTrue(c.scanning, "a request never starts or interrupts a pass")
        self.assertEqual(c.scan_progress(), {"scanning": True, "done": 0, "total": 13})
        c.end_scan()
        # the next loop iteration: one pass is due, and after it is consumed nothing is left
        self.assertTrue(c.scan_requested())
        c.clear_scan()
        self.assertFalse(c.scan_requested(), "four requests were exactly one more pass")

    def test_a_plain_request_does_not_cancel_a_pending_rematch_all(self):
        c = Control()
        c.request_scan(force=True)
        c.request_scan()  # a download finishes before the daemon picks the request up
        self.assertTrue(c.scan_force, "Re-match all stays deliberate")
        self.assertFalse(c.scan_force, "...and is still one-shot")


class TestLabels(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.state.save(UnitState(path="A/1", status="converted", title="T"))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_the_two_buttons_say_what_they_do(self):
        page = web.render(self.state)
        self.assertRegex(page, r'id="ab-scanbtn"[^>]*>Scan for new books</button>')
        self.assertRegex(page, r'id="ab-recheckbtn"[^>]*>Re-match all&hellip;</button>')
        self.assertNotIn("Scan for changes", page)
        scan = re.search(r'<button[^>]*id="ab-scanbtn"[^>]*>', page).group(0)
        self.assertIn("not re-checked", scan, "the title says converted books are left alone")
        self.assertIn("Re-match all", scan)

    def test_re_match_all_keeps_its_confirm_dialog(self):
        self.assertIn("if (action === 'recheck' && !confirm(", web.SCRIPT)
        self.assertIn("Re-match every book against Audible?", web.SCRIPT)
        self.assertNotIn("confirm(", function_source(web.SCRIPT, "abScanUI"))

    def test_a_running_pass_renders_the_counter_from_scan_progress(self):
        running = {"scanning": True, "done": 3, "total": 13}
        with mock.patch.object(CONTROL, "scan_progress", return_value=running), \
                mock.patch.object(type(CONTROL), "scanning", new_callable=mock.PropertyMock,
                                  return_value=True):
            page = web.render(self.state)
        self.assertRegex(page, r'id="ab-scanbtn" disabled>Scanning 3 / 13&hellip;</button>')

    def test_paused_renders_both_buttons_disabled_and_points_at_resume(self):
        # 2026-12-25-ux-10: paused_tick() drops a scan request, so a paused page offers neither click
        with mock.patch.object(type(CONTROL), "paused", new_callable=mock.PropertyMock, return_value=True):
            page = web.render(self.state)
        self.assertRegex(page, r'id="ab-scanbtn" disabled>Scan for new books</button>')
        self.assertRegex(page, r'id="ab-recheckbtn"[^>]* disabled>Re-match all&hellip;</button>')
        self.assertIn('<span class="ab-note" id="ab-pausednote">Paused - press Resume', page)
        with mock.patch.object(type(CONTROL), "paused", new_callable=mock.PropertyMock, return_value=False):
            page = web.render(self.state)
        self.assertIn('id="ab-pausednote" hidden>', page, "running: the note is on the page, hidden")

    def test_the_csp_contract_holds_for_the_buttons(self):
        page = web.render(self.state)
        controls = page.split('aria-label="Controls"')[1].split("</section>")[0]
        self.assertIn("data-on-click=\"act('scan')\"", controls)
        self.assertIn("data-on-click=\"act('recheck')\"", controls)
        for banned in ("onclick=", "style=", "javascript:"):
            self.assertNotIn(banned, controls)
        self.assertNotIn("onclick=", web.SCRIPT.replace("data-on-click", ""))


HARNESS = """
const els = {};
const mk = (extra) => Object.assign({hidden: false, disabled: false, textContent: ''}, extra || {});
els['ab-scanlive'] = mk({hidden: true});
els['ab-scanbtn'] = mk({textContent: %(idle)s});
els['ab-recheckbtn'] = mk();
els['ab-pausednote'] = mk({hidden: true});
els['ab-scanlive-text'] = mk();
const document = {getElementById: id => els[id] || null};
const toasts = [];
function abToast(text) { toasts.push(text); }
let abScanToastDone = false, abPassRun = 0;
%(functions)s
const out = {};
%(body)s
console.log(JSON.stringify(out));
"""


class TestScript(unittest.TestCase):
    NAMES = ("abScanUI", "abScanIdle", "abScanSummary", "abScanFinishedToast")

    def run_js(self, body: str) -> dict:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        functions = "\n".join(function_source(web.SCRIPT, name) for name in self.NAMES)
        harness = HARNESS % {"idle": json.dumps("Scan for new books"), "functions": functions, "body": body}
        with tempfile.TemporaryDirectory() as tmp:
            js = pathlib.Path(tmp) / "scan.js"
            js.write_text(harness, encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_the_button_counts_the_pass_and_idle_restores_the_label_exactly(self):
        out = self.run_js("""
        const btn = els['ab-scanbtn'];
        abScanUI({scanning: true, done: 3, total: 13}, 'Scanning 3/13\\u2026', false);
        out.running = [btn.textContent, btn.disabled, els['ab-recheckbtn'].disabled];
        abScanUI({scanning: true, done: 13, total: 13}, '', false);
        out.last = btn.textContent;
        abScanUI({scanning: true, done: 0, total: 0}, '', false);
        out.start = btn.textContent;
        abScanIdle();
        out.idle = [btn.textContent, btn.disabled, els['ab-recheckbtn'].disabled, els['ab-scanlive'].hidden];
        """)
        self.assertEqual(out["running"], ["Scanning 3 / 13…", True, True])
        self.assertEqual(out["last"], "Scanning 13 / 13…")
        self.assertEqual(out["start"], "Scanning 0 / 0…")
        self.assertEqual(out["idle"], ["Scan for new books", False, False, True])
        self.assertRegex(out["running"][0], r"^Scanning \d+ / \d+…$")

    def test_an_idle_poll_while_paused_keeps_both_buttons_disabled(self):
        # 2026-12-25-ux-10: the first idle poll after Pause / Stop now used to enable both buttons,
        # and a click then reloaded with no scan (paused_tick clears the request)
        out = self.run_js("""
        const btn = els['ab-scanbtn'], re = els['ab-recheckbtn'], note = els['ab-pausednote'];
        btn.disabled = true; re.disabled = true;              // as the server renders a paused page
        abScanIdle(true);
        out.paused = [btn.textContent, btn.disabled, re.disabled, note.hidden];
        abScanUI({scanning: true, done: 2, total: 5}, '', false);
        abScanIdle(true);                                     // a pass that ends while paused
        out.ended = [btn.textContent, btn.disabled, re.disabled, note.hidden];
        abScanIdle(false);                                    // Resume pressed in another tab
        out.resumed = [btn.textContent, btn.disabled, re.disabled, note.hidden];
        """)
        self.assertEqual(out["paused"], ["Scan for new books", True, True, False])
        self.assertEqual(out["ended"], ["Scan for new books", True, True, False])
        self.assertEqual(out["resumed"], ["Scan for new books", False, False, True])

    def test_the_poll_hands_its_paused_flag_to_the_idle_patch(self):
        self.assertIn("abScanIdle(!!d.paused)", function_source(web.SCRIPT, "tick"))

    def test_the_live_line_keeps_the_book_name_while_it_encodes(self):
        out = self.run_js("""
        abScanUI({scanning: true, done: 3, total: 13}, 'Encoding Some Book - 40%\\u2026', false);
        out.named = els['ab-scanlive-text'].textContent;
        abScanUI({scanning: true, done: 3, total: 13}, 'Encoding Some Book - 40%\\u2026', true);
        out.card = els['ab-scanlive-text'].textContent;
        """)
        self.assertEqual(out["named"], "Encoding Some Book - 40%…")
        self.assertEqual(out["card"], "Scanning 3/13…", "the encode card names the book; no repeat")

    def test_idle_label_matches_the_server_rendered_one(self):
        self.assertIn("btn.textContent = 'Scan for new books'", function_source(web.SCRIPT, "abScanIdle"))

    def test_a_finished_pass_toasts_its_duration_and_what_it_found(self):
        out = self.run_js("""
        const running = {scan: {scanning: true}, last_run: {id: 7, started_at: 100, finished_at: null}};
        const closing = {scan: {scanning: false}, last_run: {id: 7, started_at: 100, finished_at: null}};
        const done = {scan: {scanning: false}, last_run: {
            id: 7, started_at: 100, finished_at: 112, seen: 2, converted: 0, held: 0, failed: 0}};
        const older = {scan: {scanning: false}, last_run: {id: 6, started_at: 1, finished_at: 5, seen: 9}};
        abScanFinishedToast(older);
        abScanFinishedToast(running);
        abScanFinishedToast(closing);   // the run row closes a moment after the flag drops
        out.before = toasts.slice();
        abScanFinishedToast(done);
        abScanFinishedToast(done);      // announced once
        out.after = toasts.slice();
        """)
        self.assertEqual(out["before"], [])
        self.assertEqual(out["after"], ["Scan finished in 12 s - 2 new books, nothing converted"])

    def test_the_summary_wording(self):
        out = self.run_js("""
        const run = (extra) => abScanSummary(Object.assign(
            {started_at: 0, finished_at: 12, seen: 0, converted: 0, held: 0, failed: 0}, extra));
        out.none = run({});
        out.one = run({seen: 1, converted: 1});
        out.long = run({finished_at: 185, seen: 3, held: 1, failed: 2});
        out.dry = run({seen: 3, planned: 3});
        out.mixed = run({seen: 3, converted: 1, planned: 2});
        """)
        # 2026-12-25-ux-2: a dry run's plan is never reported as converted
        self.assertEqual(out["dry"], "Scan finished in 12 s - 3 new books, nothing converted, "
                                     "3 planned (dry run - nothing written)")
        self.assertEqual(out["mixed"], "Scan finished in 12 s - 3 new books, 1 converted, "
                                       "2 planned (dry run - nothing written)")
        self.assertEqual(out["none"], "Scan finished in 12 s - nothing new, nothing converted")
        self.assertEqual(out["one"], "Scan finished in 12 s - 1 new book, 1 converted")
        self.assertEqual(out["long"],
                         "Scan finished in 3 min 5 s - 3 new books, nothing converted, 1 held, 2 failed")

    def test_a_pass_finished_just_before_the_page_loaded_is_announced_once(self):
        out = self.run_js("""
        const now = Date.now() / 1000;
        const fresh = {scan: {scanning: false},
                       last_run: {id: 3, started_at: now - 9, finished_at: now - 4, seen: 0, converted: 0}};
        abScanFinishedToast(fresh);
        abScanFinishedToast(fresh);
        out.toasts = toasts.slice();
        """)
        self.assertEqual(out["toasts"], ["Scan finished in 5 s - nothing new, nothing converted"])


if __name__ == "__main__":
    unittest.main()
