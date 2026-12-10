"""F11: when Re-download deletes the book but cannot queue the fresh copy, the message must name a step
that still exists. "Press Re-download again" pointed at a button that the reload 1.8 s later removed,
along with the only copy of the ASIN.
"""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from audiobind import web

try:
    from test_manual_outcome import function_source
except ImportError:
    from tests.test_manual_outcome import function_source

HARNESS = """
const els = {
  'ab-modal': {hidden: false},
  'ab-modal-confirm': {textContent: 'DELETE AND RE-DOWNLOAD', disabled: false},
  'ab-modal-cancel': {textContent: 'Cancel', disabled: false},
};
const document = {getElementById: id => els[id] || {classList: {add() {}, remove() {}}}};
const toasts = [];
function abToast(text) { toasts.push(text); }
let abHoldReload = false;
let abLegacyChoice = null;  // F15: the page declares it beside abDeleteBusy
let abDeleteTrigger = {dataset: {path: 'Author/Book', source: 'library', redownload: '1', asin: 'B00TEST001',
                                 title: 'The Book'}, focus() {}};
const QUEUE = %s;
const JSON_OK = {status: 200, headers: {get: () => 'application/json'}};  // a JSON answer (F14)
function fetch(url, init) {
  const body = JSON.parse(init.body);
  if (body.action === 'delete') {
    const deleted = {ok: true, deleted: 'Author/Book', source_removed: true, output: 'removed'};
    return Promise.resolve({...JSON_OK, json: () => Promise.resolve(deleted)});
  }
  if (QUEUE === 'down') return Promise.reject(new TypeError('Failed to fetch'));
  return Promise.resolve({...JSON_OK, json: () => Promise.resolve(QUEUE)});
}
let reloads = 0;
const location = {reload() { reloads += 1; }};
const realTimeout = setTimeout;
globalThis.setTimeout = fn => { fn(); return 0; };
%s
abModalConfirm();
realTimeout(() => {
  console.log(JSON.stringify({last: toasts[toasts.length - 1], reloads, modalHidden: els['ab-modal'].hidden,
                              held: abHoldReload}));
}, 30);
"""


class RedownloadNotQueuedTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def run_harness(self, queue) -> dict:
        parts = [function_source(web.SCRIPT, "abModalCancel"), function_source(web.SCRIPT, "abJson"),
                 function_source(web.SCRIPT, "abModalConfirm")]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "notqueued.js"
            js.write_text(HARNESS % (json.dumps(queue), "\n".join(parts)), encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def assert_actionable(self, out, reason):
        last = out["last"]
        self.assertNotIn("Re-download again", last)
        self.assertIn(reason, last)
        self.assertIn("Discover", last)
        self.assertIn("The Book", last)
        self.assertIn("Add to wishlist", last)
        self.assertIn("B00TEST001", last)
        self.assertIn("source folder was deleted", last, "what the delete did is still said")
        self.assertEqual(out["reloads"], 0, "the reload took the message's subject away")
        self.assertTrue(out["modalHidden"])
        self.assertFalse(out["held"], "the page must not stay locked against background reloads")

    def test_a_refused_queue_names_a_step_that_still_exists(self):
        self.assert_actionable(self.run_harness({"ok": False, "error": "the tracker refused"}),
                               "the tracker refused")

    def test_an_unreachable_daemon_names_a_step_that_still_exists(self):
        self.assert_actionable(self.run_harness("down"), "could not be reached")

    def test_a_queued_download_still_reloads(self):
        out = self.run_harness({"ok": True, "message": "Queued for a fresh download."})
        self.assertEqual(out["reloads"], 1)
        self.assertIn("Queued for a fresh download.", out["last"])


if __name__ == "__main__":
    unittest.main()
