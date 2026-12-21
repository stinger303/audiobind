"""F12: each open library tab polled /api/state twice - tick() every 2 s and watch() every 5 s - for
the same snapshot, both times through the State lock the pipeline and the watcher write through.
The revision watch now reads the answer tick() already has.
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
except ImportError:
    from tests.test_manual_outcome import function_source

HARNESS = """
const ANSWERS = %s;
let calls = 0, reloads = 0, busy = %s;
function fetch(url) { calls += 1; return Promise.resolve(ANSWERS[Math.min(calls - 1, ANSWERS.length - 1)]); }
const abAuthed = d => d;
function abScanFinishedToast() {}
function abMarkEncoding() {}
function abScanUI() {}
function abScanIdle() {}
function abQBar() {}
function abBusy() { return busy; }
function abReloadKeepPlace() { reloads += 1; }
const document = {getElementById: () => null};
const window = {};
let lastCounts = null;
%s
(async () => {
  for (let i = 0; i < ANSWERS.length; i++) { tick(); await new Promise(r => setImmediate(r)); }
  console.log(JSON.stringify({calls, reloads}));
})();
"""

BEFORE = {"counts": {"review": 2}, "running": False, "rev": "r1", "scan": {"scanning": False}, "waiting": []}
AFTER = {**BEFORE, "rev": "r2"}


class OneStatePollTests(unittest.TestCase):
    def test_the_library_page_polls_state_once(self):
        script = web.SCRIPT
        self.assertEqual(len(re.findall(r"fetch\('/api/state'", script)), 1)
        # P7: no fixed interval - the poller schedules each poll after the last one settled
        self.assertEqual(script.count("setInterval("), 0)
        self.assertIn("abPollStart(tick, 2000);", script)

    def run_ticks(self, answers, busy=False) -> dict:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        parts = [function_source(web.SCRIPT, "abWatchState"), function_source(web.SCRIPT, "tick")]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "poll.js"
            harness = HARNESS % (json.dumps(answers), json.dumps(busy), "\n".join(parts))
            js.write_text(harness, encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_a_revision_change_seen_by_tick_still_reloads(self):
        self.assertEqual(self.run_ticks([BEFORE, BEFORE, AFTER]), {"calls": 3, "reloads": 1})

    def test_no_change_no_reload(self):
        self.assertEqual(self.run_ticks([BEFORE, BEFORE, BEFORE])["reloads"], 0)

    def test_a_busy_page_is_not_reloaded(self):
        self.assertEqual(self.run_ticks([BEFORE, AFTER], busy=True)["reloads"], 0)


if __name__ == "__main__":
    unittest.main()
