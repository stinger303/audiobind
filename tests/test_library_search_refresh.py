"""Library polling keeps an idle search current without interrupting edits or dialogs."""

import shutil
import subprocess
import unittest

from audiobind import web
from tests.test_manual_outcome import function_source

HARNESS = """
const assert = require('node:assert/strict');
const box = {tagName: 'INPUT', value: 'Dune'};
const modal = {hidden: true};
const body = {tagName: 'BODY'};
let bookOpen = false, menuOpen = false, dialogOpen = false, card = false;
const document = {
  activeElement: box,
  getElementById(id) {
    if (id === 'ab-search') return box;
    if (id === 'ab-modal') return modal;
    if (id === 'ab-qfill' && card) return {};
    return null;
  },
  querySelector: selector => selector === 'dialog[open]' && dialogOpen,
  querySelectorAll: () => [],
};
const storage = new Map();
const sessionStorage = {
  setItem: (key, value) => storage.set(key, value),
  getItem: key => storage.get(key) ?? null,
  removeItem: key => storage.delete(key),
};
const window = {AB_REV: 'r1'};
let reloads = 0, lastCounts = null, abHoldReload = false;
const location = {reload() { reloads++; }};
function abBookOpen() { return bookOpen; }
function abMenuOpen() { return menuOpen; }
function abScanFinishedToast() {}
function abMarkEncoding() {}
function abScanIdle() {}
function abApplyView() {}
const abAuthed = d => d;
let answer = {counts: {review: 1}, rev: 'r1', running: false, waiting: []};
const fetch = () => Promise.resolve(answer);
"""


class LibrarySearchRefreshTests(unittest.TestCase):
    def run_script(self, checks):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        nav_functions = ("abModalOpen", "abPlaceLocked", "abScrollBox", "abKeepPlace", "abReloadKeepPlace",
                         "abRestorePlace")
        page_functions = ("abSearchBox", "abSearchChanged", "abFilters", "abBusy", "abWatchState", "tick")
        sources = [HARNESS]
        for script in (web.NAV_SCRIPT, web.SCRIPT):
            sources.extend(line for line in script.splitlines() if line.startswith("const SEARCH_KEY = "))
        sources.extend(function_source(web.NAV_SCRIPT, name) for name in nav_functions)
        sources.extend(function_source(web.SCRIPT, name) for name in page_functions)
        sources.append(checks)
        result = subprocess.run([node], input="\n".join(sources), text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_revision_change_waits_for_editing_and_dialogs_then_reloads_filtered_results(self):
        self.run_script("""
(async () => {
  await tick();
  answer.rev = 'r2';
  await tick();  // focused search box
  assert.equal(reloads, 0);
  document.activeElement = body;
  for (const lock of [
    value => { bookOpen = value; }, value => { menuOpen = value; },
    value => { modal.hidden = !value; }, value => { dialogOpen = value; },
  ]) {
    lock(true);
    await tick();
    assert.equal(reloads, 0);
    lock(false);
  }
  await tick();  // the same pending revision, search still filled in
  assert.equal(reloads, 1);
})();
""")

    def test_finished_encode_card_reloads_with_an_idle_search(self):
        self.run_script("""
(async () => {
  document.activeElement = body;
  card = true;
  await tick();
  assert.equal(reloads, 1);
})();
""")

    def test_reload_restores_local_edits_to_a_submitted_search(self):
        self.run_script("""
document.activeElement = body;
for (const query of ['Dune Messiah', '']) {
  box.value = query;
  abSearchChanged();
  abReloadKeepPlace();
  box.value = 'Dune';  // the server renders the submitted ?q on reload
  abRestorePlace();
  assert.equal(box.value, query);
  assert.deepEqual(abFilters().terms, query.toLowerCase().split(/\\s+/).filter(Boolean));
  assert.equal(sessionStorage.getItem('abPlace'), null);
}
""")
