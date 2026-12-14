"""F06: Escape, Cancel or a backdrop click while a delete runs must not look like a cancel - the delete
was not aborted, so the book went anyway.

P3-replace: this used to also guard the re-download chained after the delete (a cancel cleared
data-redownload and the owner's re-download was silently never sent). Re-download no longer deletes
and no longer rides on this modal, so the remaining guarantee is that the modal sends the delete alone.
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
function abToast() {}
let abHoldReload = false;
let abLegacyChoice = null;  // F15: the page declares it beside abDeleteBusy
let abDeleteTrigger = {dataset: {path: 'Author/Book', source: 'library', redownload: '1', asin: 'B00TEST001',
                                 title: 'Book'}, focus() {}};
const posts = [];
const JSON_OK = {status: 200, headers: {get: () => 'application/json'}};  // a JSON answer (F14)
let answerDelete = null;
function fetch(url, init) {
  const body = JSON.parse(init.body);
  posts.push(body);
  if (body.action === 'delete') return new Promise(res => { answerDelete = res; });
  return Promise.resolve({...JSON_OK, json: () => Promise.resolve({ok: true, message: 'Queued.'})});
}
const location = {reload() {}};
const realTimeout = setTimeout;
globalThis.setTimeout = () => 0;  // the page's own reload timers: not needed here
%s
abModalConfirm();
abModalCancel();  // Escape / Cancel / backdrop, while the delete is still running
const during = {modalHidden: els['ab-modal'].hidden, cancelDisabled: els['ab-modal-cancel'].disabled,
                redownload: abDeleteTrigger.dataset.redownload || null};
answerDelete({...JSON_OK, json: () => Promise.resolve({ok: true, deleted: 'Author/Book', source_removed: true,
                                                         output: 'removed'})});
realTimeout(() => {
  const asin = (posts[1] || {}).asin || null;
  console.log(JSON.stringify({during, actions: posts.map(p => p.action), asin}));
}, 30);
"""


class InFlightDeleteTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def run_harness(self) -> dict:
        parts = [function_source(web.SCRIPT, "abModalCancel"), function_source(web.SCRIPT, "abJson"),
                 function_source(web.SCRIPT, "abModalConfirm")]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "inflight.js"
            js.write_text(HARNESS % "\n".join(parts), encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_cancel_during_the_delete_does_not_close_the_window(self):
        during = self.run_harness()["during"]
        self.assertFalse(during["modalHidden"], "the window closed as if the delete were cancelled")
        self.assertTrue(during["cancelDisabled"], "Cancel must say it cannot stop a running delete")

    def test_a_delete_never_chains_a_second_request(self):
        # P3-replace: the page used to send delete and then a second, browser-driven redownload, so a
        # closed tab between the two left no book and no job. The harness still sets the old
        # data-redownload flag on the trigger: the modal must ignore it and send the delete alone.
        out = self.run_harness()
        self.assertEqual(out["actions"], ["delete"])

    def test_escape_and_the_backdrop_go_through_the_same_guard(self):
        self.assertIn("if (e.key === 'Escape' && modal && !modal.hidden) abModalCancel();", web.SCRIPT)
        self.assertIn('<div class="ab-modal-backdrop" data-on-click="abModalCancel()"></div>', web.PAGE)


if __name__ == "__main__":
    unittest.main()
