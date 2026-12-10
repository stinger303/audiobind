"""F04: the background auto-reload must never fire under the delete confirmation.

The confirmation is ``<div id="ab-modal" hidden>``, not a ``<dialog>``, and when it is opened from the
row's menu the focus lands on its Cancel *button*. abPlaceLocked() looked only for ``dialog[open]`` and
a focused box, abBusy() never looked at the modal at all, so a revision bump (an encode finishing, the
series refresh, the delete itself committing) reloaded the page under it - mid-delete included.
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
const modal = {hidden: true};
const button = {textContent: 'DELETE PERMANENTLY', disabled: false, dataset: {}};
const document = {
  activeElement: {tagName: 'BUTTON'},
  getElementById: id => id === 'ab-modal' ? modal : button,
  querySelector: () => null,
};
function abSearchBox() { return null; }
function abBookOpen() { return false; }
function abMenuOpen() { return false; }
function abToast() {}
let abLegacyChoice = null;  // F15: the page declares it beside abDeleteBusy
let abDeleteTrigger = {dataset: {path: 'Author/Book', source: 'library'}, focus() {}};
function fetch() { return new Promise(() => {}); }  // the delete is still in flight
%s
const out = {};
out.closed = [abPlaceLocked(), abBusy()];
modal.hidden = false;
out.open = [abPlaceLocked(), abBusy()];
abModalConfirm();
modal.hidden = true;  // whatever closes the window while the delete runs
out.inFlight = [abPlaceLocked(), abBusy()];
console.log(JSON.stringify(out));
"""


class ReloadLockTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def run_harness(self) -> dict:
        nav = web.NAV_SCRIPT
        parts = []
        if "let abHoldReload" in nav:
            parts.append("let abHoldReload = false;")
        if "function abModalOpen(" in nav:
            parts.append(function_source(nav, "abModalOpen"))
        parts += [function_source(nav, "abPlaceLocked"), function_source(web.SCRIPT, "abBusy"),
                  function_source(web.SCRIPT, "abJson"), function_source(web.SCRIPT, "abModalConfirm")]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "lock.js"
            js.write_text(HARNESS % "\n".join(parts), encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_a_closed_modal_does_not_hold_the_page(self):
        self.assertEqual(self.run_harness()["closed"], [False, False])

    def test_the_open_delete_confirmation_holds_every_reload(self):
        self.assertEqual(self.run_harness()["open"], [True, True])

    def test_a_confirmed_delete_holds_the_page_until_its_own_reload(self):
        self.assertEqual(self.run_harness()["inFlight"], [True, True])


if __name__ == "__main__":
    unittest.main()
