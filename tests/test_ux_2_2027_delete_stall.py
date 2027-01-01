"""2027-01-01-ux-2: a delete whose answer never comes must not trap the operator in the confirmation.

F06 disables Cancel, Escape and the backdrop while a delete runs, because closing the window would
pretend to cancel a delete the server is already doing. With no deadline on the request, a server that
stopped answering left every button disabled for ever. Now each delete request waits a bounded time,
then the window says "Delete outcome unknown", Close works, and its other button checks the book's
status - the delete preflight - before any retry is offered.
"""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from audiobind import web
from audiobind.control import CONTROL
from audiobind.state import UnitState

try:
    from live import LiveServerCase, audited_row
    from test_manual_outcome import function_source
except ImportError:
    from tests.live import LiveServerCase, audited_row
    from tests.test_manual_outcome import function_source

HARNESS = r"""
const mk = (extra) => Object.assign({textContent: '', disabled: false, hidden: false, dataset: {},
                                      focus() { focused = this.id; }}, extra);
let focused = null;
const els = {
  'ab-modal': mk({id: 'ab-modal', hidden: false}),
  'ab-modal-title': mk({id: 'ab-modal-title', textContent: 'Delete this book?'}),
  'ab-modal-warning': mk({id: 'ab-modal-warning', textContent: 'This permanently deletes Book.'}),
  'ab-modal-confirm': mk({id: 'ab-modal-confirm', textContent: 'DELETE PERMANENTLY',
                          dataset: {deletes: '1', revision: 'rev-1'}}),
  'ab-modal-cancel': mk({id: 'ab-modal-cancel', textContent: 'Cancel'}),
  'ab-modal-keep': mk({id: 'ab-modal-keep', hidden: true, disabled: true}),
};
const document = {getElementById: id => els[id] || mk({id: id})};
const toasts = [];
function abToast(text) { toasts.push(text); }
const flashes = [];
const sessionStorage = {setItem(k, v) { flashes.push(v); }};
let reloads = 0;
const location = {reload() { reloads += 1; }};
function abKeepPlace() {}
const AB_DOWN = 'Audiobind did not answer.';
let abHoldReload = false;
let abLegacyChoice = null;
let abDeleteBusy = false;
let abDeleteSeq = 0;
let abDeleteUnknown = null;
const AB_DELETE_WAIT_MS = 30;  // the page waits 45 s; the harness cannot
let abDeleteTrigger = {dataset: {path: 'Author/Book', source: 'library'}, focus() { focused = 'trigger'; }};
const JSON_OK = {status: 200, headers: {get: () => 'application/json'}};
const posts = [];
const preflights = [];
const signals = [];
const PREFLIGHT = %(preflight)s;
function fetch(url, init) {
  init = init || {};
  if (init.signal) signals.push(init.signal);
  if (url.indexOf('/api/delete-preflight') === 0) {
    preflights.push(url);
    const answer = PREFLIGHT[Math.min(preflights.length, PREFLIGHT.length) - 1];
    if (answer === 'stall') return new Promise(() => {});
    if (answer === 404) return Promise.resolve({status: 404, headers: {get: () => 'application/json'},
                                                json: () => Promise.resolve({ok: false, error: 'gone'})});
    return Promise.resolve({...JSON_OK, json: () => Promise.resolve(answer)});
  }
  posts.push(JSON.parse(init.body));
  return new Promise(() => {});  // the server took the delete and never answered
}
%(functions)s
const wait = ms => new Promise(r => setTimeout(r, ms));
const snap = () => ({title: els['ab-modal-title'].textContent, warning: els['ab-modal-warning'].textContent,
                     confirm: els['ab-modal-confirm'].textContent,
                     confirmDisabled: els['ab-modal-confirm'].disabled,
                     cancel: els['ab-modal-cancel'].textContent,
                     cancelDisabled: els['ab-modal-cancel'].disabled,
                     hidden: els['ab-modal'].hidden, busy: abDeleteBusy, hold: abHoldReload,
                     posts: posts.length, preflights: preflights.length, reloads: reloads});
(async () => {
  const out = {};
  abModalConfirm();
  out.during = snap();
  await wait(80);
  out.stalled = snap();
  out.stalledAborted = signals.length > 0 && signals[0].aborted;
  out.focused = focused;
  out.toasts = toasts.slice();
  if (%(close)s) {
    abModalCancel();
    out.closed = snap();
    abOpenDeleteModal(abDeleteTrigger);  // Delete pressed again on the same book
    await wait(20);
    out.reopened = snap();
    console.log(JSON.stringify(out));
    return;
  }
  abModalConfirm();  // "Check status"
  out.checking = snap();
  await wait(650);  // past the page's 500 ms reload timer
  out.checked = snap();
  out.flashes = flashes.slice();
  out.lastToast = toasts[toasts.length - 1];
  if (%(click_again)s) {
    abModalConfirm();
    await wait(80);
    out.again = snap();
    out.secondPost = posts[1] || null;
  }
  console.log(JSON.stringify(out));
})();
"""

FUNCTIONS = ("abDeadline", "abJson", "abModalCancel", "abModalConfirm", "abDeleteStalled",
             "abDeleteUnknownEnd", "abDeleteCheckStatus", "abOpenDeleteModal")


class StalledDeleteDialogTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def run_harness(self, preflight=(), close=False, click_again=False) -> dict:
        functions = "\n".join(function_source(web.SCRIPT, name) for name in FUNCTIONS)
        source = HARNESS % {"functions": functions, "preflight": json.dumps(list(preflight) or ["stall"]),
                            "close": "true" if close else "false",
                            "click_again": "true" if click_again else "false"}
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "stall.js"
            js.write_text(source, encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_the_page_waits_a_bounded_time(self):
        self.assertIn("const AB_DELETE_WAIT_MS = 45000;", web.SCRIPT)

    def test_while_the_delete_runs_the_window_still_cannot_be_closed(self):
        during = self.run_harness(close=True)["during"]
        self.assertTrue(during["busy"])
        self.assertTrue(during["cancelDisabled"])
        self.assertEqual(during["confirm"], "deleting…")

    def test_a_stalled_delete_says_the_outcome_is_unknown_and_lets_the_operator_close(self):
        out = self.run_harness(close=True)
        stalled = out["stalled"]
        self.assertEqual(stalled["title"], "Delete outcome unknown")
        self.assertIn("cannot tell whether any files were removed", stalled["warning"])
        self.assertFalse(stalled["busy"], "the window is still locked after the deadline")
        self.assertFalse(stalled["cancelDisabled"])
        self.assertEqual(stalled["cancel"], "Close")
        self.assertEqual(stalled["confirm"], "Check status")
        self.assertFalse(stalled["confirmDisabled"])
        self.assertTrue(out["stalledAborted"], "the stalled request was left holding a connection")
        self.assertEqual(out["focused"], "ab-modal-confirm")
        self.assertIn("Delete outcome unknown - check the status before you try again.", out["toasts"])
        closed = out["closed"]
        self.assertTrue(closed["hidden"], "Close did not close the window")
        self.assertEqual(closed["cancel"], "Cancel")
        self.assertEqual(closed["posts"], 1)

    def test_check_status_never_sends_a_second_delete(self):
        out = self.run_harness(preflight=[{"ok": True, "deleting": True, "summary": "x", "revision": "r"}])
        self.assertEqual(out["checking"]["confirm"], "checking…")
        self.assertTrue(out["checking"]["confirmDisabled"])
        checked = out["checked"]
        self.assertEqual(checked["posts"], 1)
        self.assertEqual(checked["preflights"], 1)
        self.assertIn("still deleting this book", checked["warning"])
        self.assertEqual(checked["confirm"], "Check status")
        self.assertFalse(checked["confirmDisabled"])

    def test_a_book_that_is_gone_is_reported_deleted_and_the_page_reloads(self):
        out = self.run_harness(preflight=[404])
        self.assertEqual(out["checked"]["posts"], 1)
        self.assertEqual(out["checked"]["reloads"], 1)
        self.assertEqual(out["lastToast"], "This book was deleted - it is no longer in Audiobind.")
        self.assertEqual(out["flashes"], ["This book was deleted - it is no longer in Audiobind."])
        self.assertEqual(out["checked"]["warning"], "This book was deleted - it is no longer in Audiobind.")
        self.assertTrue(out["checked"]["confirmDisabled"], "a deleted book was offered another delete")

    def test_a_book_still_here_is_offered_again_on_a_fresh_check(self):
        answer = {"ok": True, "deleting": False, "summary": "This permanently deletes Book.",
                  "revision": "rev-2", "deletes_files": True}
        out = self.run_harness(preflight=[answer], click_again=True)
        checked = out["checked"]
        self.assertEqual(checked["posts"], 1, "a retry was sent without the operator asking")
        self.assertEqual(checked["preflights"], 2, "the window was not re-checked before the retry")
        self.assertEqual(checked["title"], "Delete this book?")
        self.assertEqual(checked["confirm"], "DELETE PERMANENTLY")
        self.assertFalse(checked["confirmDisabled"])
        self.assertEqual(checked["cancel"], "Cancel")
        self.assertIn("did not finish and this book is still here", checked["warning"])
        self.assertIn("This permanently deletes Book.", checked["warning"])
        # only an explicit second confirm sends the retry, at the revision the fresh check saw
        self.assertEqual(out["again"]["posts"], 2)
        self.assertEqual(out["secondPost"]["revision"], "rev-2")

    def test_a_status_check_that_stalls_can_be_asked_again(self):
        out = self.run_harness(preflight=["stall"])
        checked = out["checked"]
        self.assertIn("could not be checked", checked["warning"])
        self.assertEqual(checked["confirm"], "Check status")
        self.assertFalse(checked["confirmDisabled"])
        self.assertEqual(checked["posts"], 1)

    def test_reopening_delete_while_it_runs_offers_no_second_delete(self):
        answer = {"ok": True, "deleting": True, "summary": "This permanently deletes Book.", "revision": "r"}
        reopened = self.run_harness(preflight=[answer], close=True)["reopened"]
        self.assertFalse(reopened["hidden"])
        self.assertEqual(reopened["preflights"], 1)
        self.assertIn("still being deleted", reopened["warning"])
        self.assertTrue(reopened["confirmDisabled"], "a second delete was offered while the first runs")
        self.assertEqual(reopened["posts"], 1)


BOOK = "Author/Stalled Book"


class PreflightReportsARunningDelete(LiveServerCase):
    def setUp(self):
        super().setUp()
        folder = self.lib / BOOK
        folder.mkdir(parents=True)
        (folder / "01.mp3").write_bytes(b"audio")
        self.state.save(audited_row(self.lib, UnitState(path=BOOK, status="review", title="Stalled Book")))

    def test_the_preflight_says_whether_a_delete_of_the_book_is_running(self):
        status, body = self.request("/api/delete-preflight?path=Author/Stalled%20Book")
        self.assertEqual(status, 200, body)
        self.assertIs(body["deleting"], False)
        self.assertEqual(CONTROL.begin_delete(BOOK), "")
        try:
            status, body = self.request("/api/delete-preflight?path=Author/Stalled%20Book")
        finally:
            CONTROL.end_delete(BOOK)
        self.assertEqual(status, 200, body)
        self.assertIs(body["deleting"], True)


if __name__ == "__main__":
    unittest.main()
