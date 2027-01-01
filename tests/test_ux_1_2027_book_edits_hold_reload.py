"""2027-01-01-ux-1: a slow action's reload must not erase metadata edits in the action's own window.

Convert anyway (and Re-check, Retry now) reload the page once the book has moved. The reload waited
only for another book's window or a focused, changed box. Type a new title after pressing Convert,
Tab to Save metadata, and the focus is on a button: the reload landed and the edit was gone. It now
waits while the open window holds metadata that differs from what was last saved, or an ASIN typed
after the action started, and goes once the edit is saved, put back, or the window is closed.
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
const STATE = {bookHidden: true};
const BODY = {tagName: 'BODY'};
function field(name, saved) {
  return {tagName: 'INPUT', dataset: {field: name}, value: saved, defaultValue: saved};
}
let FIELDS = [];
let ASIN = null;
const win = {
  get hidden() { return STATE.bookHidden; },
  querySelectorAll: sel => sel === '.ab-edit input.ab-in' ? (STATE.bookHidden ? [] : FIELDS) : [],
  querySelector: sel => sel === 'input[data-asin]' && !STATE.bookHidden ? ASIN : null,
};
const els = {'ab-bookwin': win, 'ab-modal': {hidden: true}};
const document = {
  activeElement: BODY, querySelectorAll: () => [],
  getElementById: id => els[id] || null,
  querySelector: sel => sel === 'main.ab-main' ? scroller : null,
};
const STORE = {};
const sessionStorage = {setItem: (k, v) => { STORE[k] = String(v); }, getItem: k => STORE[k] || null};
const scroller = {scrollTop: 0};
const window = {scrollY: 0};
const history = {};
globalThis.requestAnimationFrame = fn => fn();
let reloads = 0;
const location = {reload() { reloads += 1; }};
let abLegacyChoice = null, abDeleteBusy = false;
let timers = [];
globalThis.setTimeout = fn => { timers.push(fn); return timers.length; };
globalThis.clearTimeout = () => {};
const settle = () => new Promise(r => setImmediate(r));
async function flush(rounds) {
  for (let i = 0; i < (rounds || 40); i++) {
    await settle();
    const due = timers; timers = [];
    due.forEach(fn => fn());
    await settle();
  }
}
const TOASTS = [];
function abToast(text) { TOASTS.push(text); }
const AB_DOWN = 'down';
function confirm() { return true; }
function abBookTitle(path) { return path; }
function abFindRow() { return null; }
let abBookSeq = 0;
let abHoldReload = false;
%(source)s

let UNITS = [];
let metaAnswer = null;   // a deferred /api/unit set_meta answer, resolved by the case
globalThis.fetch = (url, init) => {
  if (url === '/api/unit') {
    const sent = JSON.parse(init.body);
    const answer = sent.action === 'set_meta'
      ? new Promise(r => { metaAnswer = r; })
      : Promise.resolve({ok: true});
    return Promise.resolve({ok: true, status: 200, headers: {get: () => 'application/json'},
                            json: () => answer});
  }
  const u = UNITS.length > 1 ? UNITS.shift() : UNITS[0];
  return Promise.resolve({json: () => Promise.resolve({count: 1, units: [u]})});
};
const section = {dataset: {path: 'A/Book'}, querySelector: sel => sel === 'input[data-asin]' ? ASIN : null};
const convertBtn = {textContent: 'Convert anyway', disabled: false, dataset: {}, closest: () => section};
const recheckBtn = {textContent: 'Re-check', disabled: false, dataset: {}, closest: () => section};
const feedback = {className: '', textContent: ''};
const editPanel = {
  dataset: {path: 'A/Book'},
  querySelector: sel => sel === '.ab-fb' ? feedback : null,
  querySelectorAll: sel => sel === 'input.ab-in' ? FIELDS : [],
  closest: () => null,
};
const saveBtn = {tagName: 'BUTTON', disabled: false, closest: sel => sel === '.ab-edit' ? editPanel : null};

function reset() {
  STATE.bookHidden = false;   // the window Convert was pressed in stays open
  abBookSeq = 1;
  FIELDS = [field('title', ''), field('authors', 'Saved Author')];
  ASIN = {tagName: 'INPUT', value: 'B000SAVED1', getAttribute: () => 'B000SAVED1'};
  document.activeElement = BODY;
  for (const k of Object.keys(STORE)) delete STORE[k];
  reloads = 0; timers = []; TOASTS.length = 0; metaAnswer = null;
  UNITS = [{path: 'A/Book', status: 'needs_review', note: ''},
           {path: 'A/Book', status: 'converting', note: ''}];
}
async function convertThenType(type) {
  reset();
  abUnitAction(convertBtn, 'force');
  type();
  document.activeElement = saveBtn;   // Tab from the box to Save metadata
  await flush();
}

const OUT = {};
(async () => {
  // the finding: an edit typed after Convert, the focus on Save - the reload must wait
  await convertThenType(() => { FIELDS[0].value = 'A New Title'; });
  OUT.heldByEdit = reloads;
  abSaveMeta(saveBtn);
  await flush(3);
  OUT.heldWhileSaving = reloads;
  metaAnswer({ok: true, custom: ['title', 'authors'], locked: ['title', 'authors']});
  for (let i = 0; i < 4; i++) await settle();
  const said = feedback.textContent;   // before its 6 s clearing timer runs in flush()
  await flush(3);
  OUT.afterSave = {reloads, flash: STORE.abFlash || null, feedback: said,
                   baseline: FIELDS[0].defaultValue};

  // a box typed in while the save is on its way is still unsaved afterwards
  await convertThenType(() => { FIELDS[0].value = 'First'; });
  abSaveMeta(saveBtn);
  await flush(2);
  FIELDS[0].value = 'First, then more';
  metaAnswer({ok: true, custom: ['title'], locked: ['title']});
  await flush(5);
  OUT.typedDuringSave = reloads;

  // put back to the saved value: nothing is lost, so the reload goes
  await convertThenType(() => { FIELDS[1].value = 'Other Author'; });
  OUT.heldByAuthor = reloads;
  FIELDS[1].value = ' Saved Author ';
  await flush(3);
  OUT.afterRevert = reloads;

  // closing the window discards the edit, and the reload goes
  await convertThenType(() => { FIELDS[0].value = 'Will be discarded'; });
  OUT.heldBeforeClose = reloads;
  STATE.bookHidden = true;
  await flush(3);
  OUT.afterClose = reloads;

  // an ASIN typed after the action started is held the same way
  await convertThenType(() => { ASIN.value = 'B000TYPED9'; });
  OUT.heldByAsin = reloads;
  ASIN.value = 'B000SAVED1';
  await flush(3);
  OUT.afterAsinBack = reloads;

  // nothing edited: the reload is not held
  await convertThenType(() => {});
  OUT.untouched = reloads;

  // a Re-check is the same reload
  reset();
  abUnitAction(recheckBtn, 'recheck');
  FIELDS[0].value = 'Typed during a re-check';
  document.activeElement = saveBtn;
  await flush();
  OUT.recheckHeld = reloads;

  // Enter in the ASIN box sends set_asin: that ASIN is what is being saved, so it does not hold
  reset();
  ASIN.value = 'B000NEW002';
  document.activeElement = ASIN;
  const chooseBtn = {textContent: 'Choose', disabled: false, dataset: {}, closest: () => section};
  abUnitAction(chooseBtn, 'set_asin');
  await flush();
  OUT.ownAsin = reloads;
  console.log(JSON.stringify(OUT));
})();
"""

NAMES = ("abBookWin", "abBookOpen", "abMenuOpen", "abJson", "abUnitOutcome", "abSettleUnit",
         "abActionReloader", "abAsinPending", "abUnitAction", "abSaveMeta", "abSetLockChip", "abMarkLocks")


class BookEditsHoldReloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        node = shutil.which("node")
        if node is None:
            raise AssertionError("node is required to run the page-script tests")
        source = "\n".join([function_source(web.NAV_SCRIPT, n)
                            for n in ("abModalOpen", "abScrollBox", "abKeepPlace")] +
                           [function_source(web.SCRIPT, n) for n in NAMES])
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "ux1.js"
            js.write_text(HARNESS % {"source": source}, encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr)
        cls.out = json.loads(proc.stdout.strip().splitlines()[-1])

    def test_an_edit_after_convert_holds_the_reload_with_focus_on_save(self):
        self.assertEqual(self.out["heldByEdit"], 0, "the reload erased the metadata typed after Convert")
        self.assertEqual(self.out["heldWhileSaving"], 0, "the reload landed before the save answered")

    def test_saving_the_edit_lets_the_reload_go_and_keeps_the_outcome(self):
        got = self.out["afterSave"]
        self.assertEqual(got["reloads"], 1)
        self.assertEqual(got["flash"], "Converting now - this can take a while.")
        self.assertEqual(got["baseline"], "A New Title", "a save moves the saved baseline")
        self.assertIn("saved", got["feedback"])

    def test_a_box_typed_in_while_saving_stays_unsaved(self):
        self.assertEqual(self.out["typedDuringSave"], 0)

    def test_putting_the_value_back_lets_the_reload_go(self):
        self.assertEqual(self.out["heldByAuthor"], 0)
        self.assertEqual(self.out["afterRevert"], 1)

    def test_closing_the_window_discards_and_lets_the_reload_go(self):
        self.assertEqual(self.out["heldBeforeClose"], 0)
        self.assertEqual(self.out["afterClose"], 1)

    def test_an_asin_typed_after_the_action_holds_it(self):
        self.assertEqual(self.out["heldByAsin"], 0)
        self.assertEqual(self.out["afterAsinBack"], 1)

    def test_nothing_edited_is_not_held(self):
        self.assertEqual(self.out["untouched"], 1)

    def test_a_recheck_waits_the_same_way(self):
        self.assertEqual(self.out["recheckHeld"], 0)

    def test_the_asin_being_saved_does_not_hold_its_own_reload(self):
        self.assertEqual(self.out["ownAsin"], 1)


if __name__ == "__main__":
    unittest.main()
