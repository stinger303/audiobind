"""audiobind-F09: a manual action that lands on the waiting list says where it stands.

The daemon answered {"queued": true, "position": N} and abUnitAction ignored it: the toast still read
"queued - re-checking…", the page reloaded, and the place in line was never shown.
"""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from audiobind import web

try:
    from test_manual_outcome import function_source
    from test_queue_depth import QueueDepthCase, wait_for
except ImportError:
    from tests.test_manual_outcome import function_source
    from tests.test_queue_depth import QueueDepthCase, wait_for

HARNESS = """
const toasts = [];
function abToast(t) { toasts.push(t); }
const ANSWER = %s;
function fetch(url, init) {
  return Promise.resolve({ok: true, status: 200,
    headers: {get: () => 'application/json'}, json: () => Promise.resolve(ANSWER)});
}
let reloads = 0;
const location = {reload() { reloads += 1; }};
function abActionReloader() { return () => location.reload(); }  // 2026-12-26-web-8
const settled = [];
function abSettleUnit(path, done) { settled.push(path); done(); }
const btn = {textContent: 'Convert', disabled: false, dataset: {},
  closest: () => ({dataset: {path: 'Author/Book'}, querySelector: () => null})};
%s
abUnitAction(btn, 'recheck');
setTimeout(() => console.log(JSON.stringify({toasts, reloads, settled})), 30);
"""


class QueuedToastScriptTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def run_harness(self, answer) -> dict:
        m = re.search(r"^const AB_DOWN = '([^']*)';", web.NAV_SCRIPT, re.M)
        parts = ["const AB_DOWN = %r;" % (m.group(1) if m else "down"),
                 function_source(web.SCRIPT, "abJson"), function_source(web.SCRIPT, "abUnitAction")]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "f09.js"
            js.write_text(HARNESS % (json.dumps(answer), "\n".join(parts)), encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_a_queued_answer_names_the_place_in_line(self):
        out = self.run_harness({"ok": True, "queued": True, "position": 3, "waiting": "2 ahead"})
        self.assertIn("Waiting to start - 2 ahead", out["toasts"])
        self.assertEqual(out["settled"], ["Author/Book"], "it still waits for the book before reloading")
        self.assertEqual(out["reloads"], 1)

    def test_first_in_line_says_next_in_line_even_without_the_label(self):
        out = self.run_harness({"ok": True, "queued": True, "position": 1})
        self.assertIn("Waiting to start - next in line", out["toasts"])

    def test_a_started_action_says_nothing_about_waiting(self):
        out = self.run_harness({"ok": True})
        self.assertFalse([t for t in out["toasts"] if "Waiting" in t], out["toasts"])
        self.assertEqual(out["reloads"], 1)


class QueuedAnswerTests(QueueDepthCase):
    def test_the_queued_answer_carries_the_strip_wording(self):
        self.assertEqual(self.act("Book00")[0], 200)  # holds the one slot until the gate opens
        expected = {"Book01": "next in line", "Book02": "1 ahead", "Book03": "2 ahead"}
        for name, where in expected.items():
            status, body = self.act(name)
            self.assertEqual((status, body.get("queued"), body.get("waiting")), (200, True, where), body)
            self.assertEqual(web.waiting_position_label(body["position"]), "Waiting to convert · " + where)
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.started) == 4), self.started)


if __name__ == "__main__":
    unittest.main()
