"""F11 (carried forward to the one-request Re-download): when the replacement job cannot be queued,
the message must name a step that still exists — and the current copy must be untouched, since the
delete-then-queue flow the original test guarded is gone (see tests/test_audit_p3.py for the full
durability coverage).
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
const els = {};
const toasts = [];
function abToast(t) { toasts.push(t); }
const ANSWER = %s;
const fetches = [];
function fetch(url, init) {
  fetches.push(JSON.parse(init.body).action);
  if (ANSWER === 'down') return Promise.reject(new TypeError('Failed to fetch'));
  return Promise.resolve({ok: ANSWER.ok, status: ANSWER.ok ? 200 : 409,
    headers: {get: () => 'application/json'}, json: () => Promise.resolve(ANSWER.body)});
}
let reloads = 0;
const location = {reload() { reloads += 1; }};
function abActionReloader() { return () => location.reload(); }  // 2026-12-26-web-8
const realTimeout = setTimeout;
globalThis.setTimeout = fn => { fn(); return 0; };
const btn = {textContent: 'Re-download', disabled: false, dataset: {},
  closest: () => ({dataset: {path: 'Author/Book'}})};
%s
abUnitAction(btn, 'redownload');
realTimeout(() => {
  console.log(JSON.stringify({fetches, last: toasts[toasts.length - 1], reloads,
                              disabled: btn.disabled, label: btn.textContent}));
}, 30);
"""


class RedownloadNotQueuedTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def run_harness(self, answer) -> dict:
        import re
        m = re.search(r"^const AB_DOWN = '([^']*)';", web.NAV_SCRIPT, re.M)  # ux-7: shared by every page
        parts = ["const AB_DOWN = %r;" % (m.group(1) if m else 'down'),
                 function_source(web.SCRIPT, "abJson"), function_source(web.SCRIPT, "abUnitAction")]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "notqueued.js"
            js.write_text(HARNESS % (json.dumps(answer), "\n".join(parts)), encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def assert_actionable(self, out, reason):
        self.assertEqual(out["fetches"], ["redownload"], "one request, and it never deletes")
        self.assertEqual(out["reloads"], 0, "a refusal must not reload the page")
        self.assertEqual((out["disabled"], out["label"]), (False, "Re-download"),
                         "the button stays usable for another try")
        self.assertNotIn("Re-download again", out["last"] or "")
        self.assertIn(reason, out["last"])

    def test_a_refused_queue_names_a_step_that_still_exists(self):
        self.assert_actionable(self.run_harness({"ok": False, "body": {"error": "the tracker refused"}}),
                               "the tracker refused")

    def test_an_unreachable_daemon_names_a_step_that_still_exists(self):
        self.assert_actionable(self.run_harness("down"), "Could not reach the daemon")

    def test_a_queued_download_still_reloads(self):
        out = self.run_harness({"ok": True, "body": {"ok": True, "message": "Queued for a fresh download."}})
        self.assertEqual(out["reloads"], 1)
        self.assertIn("Queued for a fresh download.", out["last"])


if __name__ == "__main__":
    unittest.main()
