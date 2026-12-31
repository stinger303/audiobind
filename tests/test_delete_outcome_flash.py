"""F05: a delete's outcome ("what was kept, and why") must outlive the reload that follows it.

abModalConfirm toasted the outcome and reloaded 500 ms later; nothing carried the toast across, so
"The source folder stays (read-only mount) ... may reappear on the next scan" was unreadable.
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
const store = {};
globalThis.sessionStorage = {
  getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); },
  removeItem: k => { delete store[k]; },
};
const toasts = [], timers = [];
const toastEl = {textContent: '', classList: {add() {}, remove() {}}};
const button = {textContent: 'DELETE PERMANENTLY', disabled: false, dataset: {}};
const document = {getElementById: id => id === 'ab-toast' ? toastEl : button, addEventListener() {}};
let abHoldReload = false;
let abLegacyChoice = null;  // F15: the page declares it beside abDeleteBusy
let abDeleteTrigger = {dataset: {path: 'Author/Book', source: 'library'}, focus() {}};
const RESULT = %s;
const JSON_OK = {status: 200, headers: {get: () => 'application/json'}};  // a JSON answer (F14)
function fetch() { return Promise.resolve({...JSON_OK, json: () => Promise.resolve(RESULT)}); }
let reloaded = false;
function abKeepPlace() {}
const location = {reload() { reloaded = true; }};
const realTimeout = setTimeout;
globalThis.setTimeout = (fn, ms) => { timers.push(ms); return realTimeout(fn, 0); };
%s
const realToast = abToast;
abToast = text => { toasts.push(text); realToast(text); };
abModalConfirm();
realTimeout(() => {
  const stored = store.abFlash || null;
  toasts.length = 0; timers.length = 0;
  abShowFlash();  // the next page's DOMContentLoaded
  console.log(JSON.stringify({reloaded, stored, shownAfterReload: toasts, toastMs: timers,
                              left: store.abFlash || null}));
}, 50);
"""

KEPT = {"ok": True, "deleted": "Author/Book", "source_removed": False, "source_kept": True,
        "source_kept_reason": "your source library is mounted read-only", "output": "kept",
        "output_left": {"x.jpg": 1}, "output_kept_reason": ""}


class DeleteOutcomeSurvivesReloadTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def run_harness(self, result: dict) -> dict:
        nav = web.NAV_SCRIPT
        parts = [function_source(web.SCRIPT, "abToast"), function_source(web.SCRIPT, "abJson"),
                 function_source(web.SCRIPT, "abModalConfirm")]
        parts.append(function_source(nav, "abShowFlash") if "function abShowFlash(" in nav
                     else "function abShowFlash() {}")
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "flash.js"
            js.write_text(HARNESS % (json.dumps(result), "\n".join(parts)), encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_what_was_kept_is_shown_again_after_the_reload(self):
        out = self.run_harness(KEPT)
        self.assertTrue(out["reloaded"])
        self.assertIsNotNone(out["stored"], "the outcome was not saved before the reload")
        self.assertIn("mounted read-only", out["stored"])
        self.assertIn("may reappear on the next scan", out["stored"])
        self.assertIn("could not verify that it wrote the files still there", out["stored"])
        self.assertEqual(out["shownAfterReload"], [out["stored"]])
        self.assertIsNone(out["left"], "shown once, then forgotten")

    def test_a_long_outcome_stays_up_long_enough_to_read(self):
        out = self.run_harness(KEPT)
        self.assertGreater(len(out["stored"]), 120)
        self.assertGreaterEqual(max(out["toastMs"]), 12000, out["toastMs"])

    def test_the_flash_reader_is_on_every_page(self):
        self.assertIn("document.addEventListener('DOMContentLoaded', abShowFlash);", web.NAV_SCRIPT)


if __name__ == "__main__":
    unittest.main()
