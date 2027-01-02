"""2026-12-26-web-8: a manual action's delayed reload must not land on another book's edits.

Re-check / Retry / Convert anyway wait for the book to move (abSettleUnit) and Choose the exact Audible
edition waits 700 ms, then the page reloaded with a bare location.reload(). In those seconds the owner
can close the window, open another book and type into it, or open a delete confirmation: the reload threw
that away, and the outcome toast with it. The reload now waits while anything but the action's own window
or box is in use, and the outcome is saved as abFlash so the reloaded page says it again.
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
const STATE = {bookHidden: true, modalHidden: true, menuOpen: false, dialogOpen: false};
const BODY = {tagName: 'BODY'};
const els = {
  'ab-bookwin': {get hidden() { return STATE.bookHidden; }},
  'ab-modal': {get hidden() { return STATE.modalHidden; }},
};
const document = {
  activeElement: BODY, querySelectorAll: () => [],
  getElementById: id => els[id] || null,
  querySelector: sel => sel === '.ab-menu:not([hidden])' ? (STATE.menuOpen ? {} : null)
                      : sel === 'dialog[open]' ? (STATE.dialogOpen ? {} : null)
                      : sel === 'main.ab-main' ? scroller : null,
};
const STORE = {};
const sessionStorage = {setItem: (k, v) => { STORE[k] = String(v); }, getItem: k => STORE[k] || null};
let reloads = 0;
// the library page scrolls inside <main class="ab-main">; window.scrollY never moves there
const scroller = {scrollTop: 731};
const window = {scrollY: 0};
const history = {};
globalThis.requestAnimationFrame = fn => fn();
let placeAtReload;
const location = {reload() { reloads += 1; placeAtReload = JSON.parse(STORE.abPlace || 'null'); }};
let abLegacyChoice = null, abDeleteBusy = false;
const abDeleteTrigger = {dataset: {path: 'A/book'}};
els['ab-modal-confirm'] = {dataset: {}, textContent: 'Delete'};
let timers = [];
globalThis.setTimeout = fn => { timers.push(fn); return timers.length; };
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
let abHoldReload = false;
let abBookSeq = 0;
function input(value) { return {tagName: 'INPUT', value: value}; }
function reset() {
  Object.assign(STATE, {bookHidden: true, modalHidden: true, menuOpen: false, dialogOpen: false});
  document.activeElement = BODY;
  for (const k of Object.keys(STORE)) delete STORE[k];
  placeAtReload = null;
  reloads = 0; timers = []; abBookSeq = 0; abHoldReload = false; TOASTS.length = 0;
}
%(source)s

let UNITS = [];
globalThis.fetch = (url, init) => {
  if (url === '/api/unit') {
    return Promise.resolve({ok: true, status: 200, headers: {get: () => 'application/json'},
                            json: () => Promise.resolve({ok: true})});
  }
  const u = UNITS.length > 1 ? UNITS.shift() : UNITS[0];
  return Promise.resolve({json: () => Promise.resolve({count: 1, units: [u]})});
};
function row(path) {
  const el = {dataset: {path: path}, querySelector: () => null};
  return {textContent: 'Re-check', disabled: false, dataset: {}, closest: () => el};
}
function editionButton(path) {
  const panel = {dataset: {path: path}};
  return {textContent: 'Use this edition', disabled: false, dataset: {asin: 'B000NEW002'},
          closest: sel => sel === '.dd' ? panel : null};
}

const OUT = {};
async function step(name, open, act) {
  if (typeof abActionReloader !== 'function') return;  // a page from before the fix: e2e cases only
  reset();
  STATE.bookHidden = !open.window;
  if (open.window) abBookSeq = 1;
  if (open.focus) document.activeElement = open.focus;
  const reload = abActionReloader();
  const flashBefore = STORE.abFlash || null;
  await act(reload);
  OUT[name] = {reloads, flash: STORE.abFlash || null, flashBefore};
}
(async () => {
  await step('nothing open', {}, async reload => { reload('Done.'); await flush(3); });
  OUT.actionPlace = placeAtReload;
  await step('own window still open', {window: true}, async reload => { reload('Done.'); await flush(3); });
  await step('another book opened', {window: true}, async reload => {
    STATE.bookHidden = true;              // the owner closes this book's window ...
    abBookSeq = 2; STATE.bookHidden = false;  // ... and opens another one
    reload('Done.'); await flush(5);
    OUT.heldByWindow = reloads;
    STATE.bookHidden = true; await flush(3);
  });
  await step('delete confirm open', {}, async reload => {
    STATE.modalHidden = false; reload('Done.'); await flush(5);
    OUT.heldByModal = reloads;
    STATE.modalHidden = true; await flush(3);
  });
  await step('menu open', {}, async reload => {
    STATE.menuOpen = true; reload(''); await flush(5);
    OUT.heldByMenu = reloads;
    STATE.menuOpen = false; await flush(3);
  });
  await step('dialog open', {}, async reload => {
    STATE.dialogOpen = true; reload('x'); await flush(5);
    OUT.heldByDialog = reloads;
    STATE.dialogOpen = false; await flush(3);
  });
  await step('typing elsewhere', {}, async reload => {
    document.activeElement = input('Some title'); reload('Done.'); await flush(5);
    OUT.heldByTyping = reloads;
    document.activeElement = BODY; await flush(3);
  });
  const box = input('B000NEW002');
  await step('own box, Enter pressed', {window: true, focus: box}, async reload => {
    reload('Done.'); await flush(3);
  });
  const edited = input('B000NEW002');
  await step('own box, edited since', {window: true, focus: edited}, async reload => {
    edited.value = 'B000OTHER3'; reload('Done.'); await flush(5);
    OUT.heldByEdit = reloads;
    document.activeElement = BODY; await flush(3);
  });
  await step('called twice', {}, async reload => { reload('a'); reload('b'); await flush(3); });

  // the whole Re-check: the owner opens another book while it settles, then closes it
  reset();
  UNITS = [{path: 'A/Book', status: 'matching', note: ''},
           {path: 'A/Book', status: 'review', note: 'Runtime is 40%% off the edition. Choose one'}];
  abUnitAction(row('A/Book'), 'recheck');
  abBookSeq = 7; STATE.bookHidden = false; document.activeElement = input('typed, not saved');
  await flush();
  OUT.recheck = {heldReloads: reloads, flash: STORE.abFlash || null, toasts: TOASTS.slice()};
  STATE.bookHidden = true; document.activeElement = BODY;
  await flush(3);
  OUT.recheck.afterClose = reloads;

  // Choose this edition from the window: the owner closes it and opens the delete confirmation
  reset();
  abBookSeq = 3; STATE.bookHidden = false;
  abApplyEdition(editionButton('A/Book'));
  STATE.bookHidden = true; STATE.modalHidden = false;
  await flush();
  OUT.edition = {heldReloads: reloads, flash: STORE.abFlash || null};
  STATE.modalHidden = true;
  await flush(3);
  OUT.edition.afterClose = reloads;

  // 2026-12-28-web-5: the other two ways a Re-check ends - the book never moves within 15 s, or the
  // status poll fails - reload too. Both go through the same reloader: held while another book's window
  // is open and being typed in, and the waiting-list outcome is kept across the eventual reload.
  const baseFetch = globalThis.fetch;
  const realNow = Date.now;
  for (const ending of ['timeout', 'pollError']) {
    reset();
    let clock = 0;
    Date.now = () => (clock += 800);  // every poll moves the clock on, so 15 s pass in ~19 polls
    globalThis.fetch = url => {
      if (url === '/api/unit') {
        return Promise.resolve({ok: true, status: 200, headers: {get: () => 'application/json'},
                                json: () => Promise.resolve({ok: true, queued: true, position: 2})});
      }
      if (ending === 'pollError') return Promise.reject(new Error('down'));
      return Promise.resolve({json: () => Promise.resolve(
        {count: 1, units: [{path: 'A/Book', status: 'queued', note: ''}]})});
    };
    abUnitAction(row('A/Book'), 'recheck');
    abBookSeq = 9; STATE.bookHidden = false; document.activeElement = input('typed, not saved');
    await flush(60);
    OUT[ending] = {heldReloads: reloads, flash: STORE.abFlash || null};
    STATE.bookHidden = true; document.activeElement = BODY;
    await flush(3);
    OUT[ending].afterClose = reloads;
  }
  Date.now = realNow;
  globalThis.fetch = baseFetch;
  for (const already of ['', 'gone', 'deleting']) {
    reset();
    STATE.modalHidden = false;
    globalThis.fetch = async () => ({ok: true, status: 200, headers: {get: () => 'application/json'},
                                     json: async () => ({ok: true, already})});
    abModalConfirm();
    await settle();
    scroller.scrollTop += 100;
    await flush(2);
    OUT['delete' + already] = placeAtReload;
  }
  // and the reloaded page puts that element back where it was
  scroller.scrollTop = 0;
  abRestorePlace();
  OUT.restored = scroller.scrollTop;
  console.log(JSON.stringify(OUT));
})();
"""

NAMES = ("abModalConfirm", "abBookWin", "abBookOpen", "abMenuOpen", "abJson", "abUnitOutcome", "abSettleUnit",
         "abActionReloader", "abAsinPending", "abUnitAction", "abApplyEdition")


class ActionReloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        node = shutil.which("node")
        if node is None:
            raise AssertionError("node is required to run the page-script tests")
        source = "\n".join([function_source(web.NAV_SCRIPT, n)
                            for n in ("abModalOpen", "abScrollBox", "abKeepPlace", "abRestorePlace")] +
                           [function_source(web.SCRIPT, n) for n in NAMES
                            if f"function {n}(" in web.SCRIPT])
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "web8.js"
            js.write_text(HARNESS % {"source": source}, encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr)
        cls.out = json.loads(proc.stdout.strip().splitlines()[-1])

    def test_action_saves_place_before_reload(self):
        self.assertEqual(self.out["actionPlace"], {"y": 731, "open": []})

    def test_delete_saves_place_at_delayed_reload(self):
        for i, outcome in enumerate(("", "gone", "deleting"), 1):
            with self.subTest(outcome=outcome):
                self.assertEqual(self.out["delete" + outcome], {"y": 731 + 100 * i, "open": []})

    def test_the_reloaded_page_puts_the_scrolling_main_back(self):
        # the place is saved and restored from main.ab-main's scrollTop, never window.scrollY
        self.assertEqual(self.out["restored"], 1031)

    def test_with_nothing_in_use_it_reloads_and_keeps_the_outcome(self):
        self.assertIn("nothing open", self.out, "abActionReloader is missing")
        got = self.out["nothing open"]
        self.assertEqual(got["reloads"], 1)
        self.assertEqual(got["flash"], "Done.")
        self.assertIsNone(got["flashBefore"], "nothing is saved until the action is done")

    def test_the_action_s_own_window_does_not_hold_the_reload(self):
        self.assertEqual(self.out["own window still open"]["reloads"], 1)

    def test_another_book_s_window_holds_it_until_it_closes(self):
        self.assertEqual(self.out["heldByWindow"], 0)
        self.assertEqual(self.out["another book opened"]["reloads"], 1)
        self.assertEqual(self.out["another book opened"]["flash"], "Done.")

    def test_a_delete_confirmation_holds_it(self):
        self.assertEqual(self.out["heldByModal"], 0)
        self.assertEqual(self.out["delete confirm open"]["reloads"], 1)

    def test_a_menu_or_a_dialog_holds_it(self):
        self.assertEqual((self.out["heldByMenu"], self.out["heldByDialog"]), (0, 0))
        self.assertEqual(self.out["menu open"]["reloads"], 1)
        self.assertIsNone(self.out["menu open"]["flash"], "an empty outcome leaves no flash")
        self.assertEqual(self.out["dialog open"]["reloads"], 1)

    def test_typing_in_a_box_holds_it(self):
        self.assertEqual(self.out["heldByTyping"], 0)
        self.assertEqual(self.out["typing elsewhere"]["reloads"], 1)

    def test_the_box_enter_was_pressed_in_does_not_hold_it_unless_edited(self):
        self.assertEqual(self.out["own box, Enter pressed"]["reloads"], 1)
        self.assertEqual(self.out["heldByEdit"], 0)
        self.assertEqual(self.out["own box, edited since"]["reloads"], 1)

    def test_one_action_reloads_once(self):
        self.assertEqual(self.out["called twice"]["reloads"], 1)
        self.assertEqual(self.out["called twice"]["flash"], "a")

    def test_a_recheck_waits_for_another_book_s_edits_and_keeps_its_outcome(self):
        got = self.out["recheck"]
        self.assertEqual(got["heldReloads"], 0, "the reload landed on another book's unsaved edits")
        self.assertEqual(got["flash"], "review - Runtime is 40% off the edition.")
        self.assertIn(got["flash"], got["toasts"])
        self.assertEqual(got["afterClose"], 1)

    def test_a_recheck_that_times_out_or_loses_its_poll_still_waits(self):
        # 2026-12-28-web-5: the 15 s timeout and a failed status poll end a Re-check as well
        for ending in ("timeout", "pollError"):
            with self.subTest(ending=ending):
                got = self.out[ending]
                self.assertEqual(got["heldReloads"], 0, "the reload landed on another book's unsaved edits")
                self.assertEqual(got["flash"], "Waiting to start - 1 ahead")
                self.assertEqual(got["afterClose"], 1)

    def test_choosing_an_edition_waits_for_a_delete_confirmation(self):
        got = self.out["edition"]
        self.assertEqual(got["heldReloads"], 0, "the reload interrupted a delete confirmation")
        self.assertIn("B000NEW002", got["flash"])
        self.assertEqual(got["afterClose"], 1)


class WiringTests(unittest.TestCase):
    def test_manual_actions_no_longer_reload_bare(self):
        for name in ("abUnitAction", "abApplyEdition"):
            source = function_source(web.SCRIPT, name)
            self.assertNotIn("location.reload", source, name)
            self.assertIn("abActionReloader()", source, name)
            # the context is taken as the click is handled, before anything is sent
            self.assertLess(source.index("abActionReloader()"), source.index("fetch("), name)


if __name__ == "__main__":
    unittest.main()
