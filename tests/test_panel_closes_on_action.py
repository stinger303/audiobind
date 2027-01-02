"""2027-01-01-ux-2: an action inside the book's window closes the window at once.

Live report: pressing Convert (or any option button in the review panel) left the panel on screen for
seconds while the request ran and the outcome was polled, then the page reloaded. The window now
closes on the click; the toast says what is happening and the reload lands once the book has moved.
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

HARNESS = r"""
const STATE = {bookHidden: true, modalHidden: true, reloads: 0};
let abBookSeq = 0, abBookReturn = null, abDeleteTrigger = null, abInert = 0, abHoldReload = false;
let abLegacyChoice = null, abDeleteBusy = false;
const els = {
  'ab-bookwin': {get hidden() { return STATE.bookHidden; }, set hidden(v) { STATE.bookHidden = v; }},
  'ab-bookwin-body': {textContent: ''},
  'ab-modal': {get hidden() { return STATE.modalHidden; }, set hidden(v) { STATE.modalHidden = v; }},
  'ab-modal-confirm': {dataset: {}, textContent: 'Remove from library'},
  'ab-modal-cancel': {disabled: false},
};
const document = {
  activeElement: null,
  body: {classList: {add() {}, remove() {}}},
  getElementById: id => els[id] || null,
  querySelector: () => null,
  querySelectorAll: () => [],
};
function abInertSync() { abInert += 1; }
function abFindRow() { return null; }
function abMenuOpen() { return false; }
function abKeepPlace() {}
function abRestorePlace() {}
const AB_DOWN = 'down';
const TOASTS = [];
function abToast(text) { TOASTS.push(text); }
const sessionStorage = {setItem() {}, getItem() { return null; }};
const location = {reload() { STATE.reloads += 1; }};
globalThis.confirm = () => true;
let timers = [];
globalThis.setTimeout = fn => { timers.push(fn); return timers.length; };
async function flush(rounds) {
  for (let i = 0; i < (rounds || 5); i++) {
    await Promise.resolve();
    const due = timers; timers = [];
    due.forEach(fn => fn());
    await Promise.resolve();
  }
}
let UNITS = [{path: 'A/Book', status: 'converting', note: ''}];
const posts = [];
globalThis.fetch = (url, init) => {
  if (init && init.body) posts.push(JSON.parse(init.body));
  if (url === '/api/unit') {
    return Promise.resolve({ok: true, status: 200, headers: {get: () => 'application/json'},
                            json: () => Promise.resolve({ok: true})});
  }
  const u = UNITS.length > 1 ? UNITS.shift() : UNITS[0];
  return Promise.resolve({json: () => Promise.resolve({count: 1, units: [u]})});
};
function button(path, inWindow, text) {
  const inside = {id: 'button'};
  const scope = {dataset: {path: path}, querySelector: () => null, closest: sel => sel === '#ab-bookwin' ? inside : null};
  const btn = {textContent: text || 'Convert', disabled: false, dataset: {},
               closest: sel => sel === '[data-path]' ? scope
                                : (sel === '#ab-bookwin' ? (inWindow ? inside : null) : null)};
  return btn;
}
function editionButton(path, inWindow) {
  const panel = {dataset: {path: path}};
  const inside = {id: 'panel'};
  return {textContent: 'Use this edition', disabled: false, dataset: {asin: 'B005EHN61O'},
          closest: sel => sel === '.dd' ? panel : (sel === '#ab-bookwin' ? (inWindow ? inside : null) : null)};
}
%(source)s

const OUT = {};
(async () => {
  // Convert from inside the open window: the window is gone as the click returns, before any fetch
  STATE.bookHidden = false;
  let btn = button('A/Book', true, 'Convert');
  const p = abUnitAction(btn, 'force');
  OUT.convertClosed = STATE.bookHidden;
  OUT.convertToast = TOASTS.slice();
  UNITS = [{path: 'A/Book', status: 'converting', note: ''},
           {path: 'A/Book', status: 'converted', note: ''}];
  await p; await flush(20);
  OUT.convertReloads = STATE.reloads;

  // the same action from a row's menu leaves an open window alone
  STATE.bookHidden = false; STATE.reloads = 0; TOASTS.length = 0; timers = [];
  btn = button('A/Book', false, 'Check match');
  abUnitAction(btn, 'recheck');
  OUT.rowKeepsWindow = !STATE.bookHidden;
  await flush(8);

  // Use this edition in the window's other candidates list closes it too
  STATE.bookHidden = false; STATE.reloads = 0; TOASTS.length = 0;
  const edition = editionButton('A/Book', true);
  const controls = {'input': {}, '[data-apply]': {}, '[data-cancel]': {}};
  edition.nextElementSibling = {querySelector: key => controls[key],
    showModal() {this.open = true;}, close() {this.open = false;}};
  posts.length = 0;
  abUseEdition(edition);
  OUT.preview = edition.nextElementSibling.open && controls.input.checked && !STATE.bookHidden;
  controls['[data-cancel]'].onclick();
  OUT.cancel = !edition.nextElementSibling.open && !STATE.bookHidden && posts.length === 0;
  abUseEdition(edition);
  controls.input.checked = false;
  controls['[data-apply]'].onclick();
  OUT.applied = posts.slice();
  OUT.editionClosed = STATE.bookHidden;
  await flush(8);

  // Remove from library: the confirmation and the window close as the answer arrives
  STATE.bookHidden = false; STATE.modalHidden = false; STATE.reloads = 0;
  abDeleteTrigger = button('A/Book', true, 'Remove from library');
  abDeleteTrigger.dataset.path = 'A/Book';
  abModalConfirm();
  await flush(8);
  OUT.modalClosed = STATE.modalHidden;
  OUT.modalBookClosed = STATE.bookHidden;
  console.log(JSON.stringify(OUT));
})();
"""

NAMES = ("abCloseActionWindows", "abModalConfirm", "abModalOpen", "abUnitAction", "abUnitOutcome", "abSettleUnit",
         "abActionReloader", "abJson", "abBookWin", "abBookOpen", "abCloseBook", "abUseEdition",
         "abApplyEdition",
         "abAsinPending", "abBookTitle")


class PanelClosesOnActionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        node = shutil.which("node")
        if node is None:
            raise AssertionError("node is required to run the page-script tests")
        missing = [n for n in NAMES
                   if f"function {n}(" not in web.SCRIPT and f"function {n}(" not in web.NAV_SCRIPT]
        if missing:
            raise AssertionError(f"page script is missing {missing}")
        source = "\n".join(function_source(web.SCRIPT if f"function {n}(" in web.SCRIPT else web.NAV_SCRIPT, n)
                            for n in NAMES)
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "panel.js"
            js.write_text(HARNESS % {"source": source}, encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr)
        cls.out = json.loads(proc.stdout.strip().splitlines()[-1])

    def test_compare_cancel_and_apply(self):
        self.assertTrue(self.out["preview"])
        self.assertTrue(self.out["cancel"])
        self.assertEqual(self.out["applied"], [{"action": "set_asin", "path": "A/Book",
                                                "asin": "B005EHN61O", "fill_blanks": False}])

    def test_convert_closes_the_window_at_once(self):
        self.assertTrue(self.out["convertClosed"], "the book window stayed open after Convert")
        self.assertIn("queued - converting…", self.out["convertToast"])

    def test_the_outcome_still_reloads_after_the_window_is_closed(self):
        self.assertGreaterEqual(self.out["convertReloads"], 1)

    def test_a_row_action_leaves_the_window_alone(self):
        self.assertTrue(self.out["rowKeepsWindow"])

    def test_use_this_edition_closes_the_window(self):
        self.assertTrue(self.out["editionClosed"])

    def test_remove_from_library_closes_the_confirmation_and_the_window(self):
        self.assertTrue(self.out["modalClosed"])
        self.assertTrue(self.out["modalBookClosed"])


if __name__ == "__main__":
    unittest.main()
