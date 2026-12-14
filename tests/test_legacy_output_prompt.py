"""F15: the "cannot verify these output files" question is asked in the app's own modal, with three
explicit answers. It was a browser confirm() whose Cancel *continued* the delete - and at that moment
nothing has been deleted yet (the server answers 409 with the paths before removing anything)."""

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
const JSON_OK = {status: 200, headers: {get: () => 'application/json'}};
const el = (text, extra) => ({textContent: text, disabled: false, hidden: false, style: {}, focus() {},
                              ...extra});
const els = {
  'ab-modal': el('', {}), 'ab-modal-title': el('Delete this book?'),
  'ab-modal-warning': el('Removes the book.'),
  'ab-modal-confirm': el('DELETE PERMANENTLY'), 'ab-modal-cancel': el('Cancel'),
  'ab-modal-keep': el('Delete book, keep these files', {hidden: true, disabled: true}),
};
const document = {getElementById: id => els[id] || el('')};
const toasts = [];
function abToast(text) { toasts.push(text); }
function confirm() { throw new Error('window.confirm must not be used'); }
const window = {confirm};
let abHoldReload = false;
let abDeleteTrigger = {dataset: {path: 'Author/Book', source: 'library'}, focus() {}};
const posts = [];
const LEGACY = {error: 'Audiobind could not verify these output files.',
                legacy_output_paths: ['Author/Book/cover.jpg'],
                legacy_output_snapshot: '{"Author/Book/cover.jpg": [1, 2]}'};
const DONE = {ok: true, deleted: 'Author/Book', source_removed: true, output: 'removed'};
function fetch(url, init) {
  posts.push(JSON.parse(init.body));
  const answer = posts.length === 1
    ? {...JSON_OK, status: 409, ok: false, json: () => Promise.resolve(LEGACY)}
    : {...JSON_OK, json: () => Promise.resolve(DONE)};
  return Promise.resolve(answer);
}
let reloads = 0;
const location = {reload() { reloads += 1; }};
const realTimeout = setTimeout;
globalThis.setTimeout = () => 0;
%s
abModalConfirm();
realTimeout(() => {
  const asked = {title: els['ab-modal-title'].textContent, warning: els['ab-modal-warning'].textContent,
                 buttons: ['ab-modal-confirm', 'ab-modal-keep', 'ab-modal-cancel']
                   .filter(id => !els[id].hidden && !els[id].disabled).map(id => els[id].textContent)};
  %s
  realTimeout(() => {
    const sent = posts.map(p => p.legacy_output === undefined ? null : p.legacy_output);
    console.log(JSON.stringify({asked, posts: sent,
                                modalHidden: !!els['ab-modal'].hidden, last: toasts[toasts.length - 1],
                                keepHidden: els['ab-modal-keep'].hidden, held: abHoldReload,
                                title: els['ab-modal-title'].textContent}));
  }, 20);
}, 20);
"""


class LegacyOutputPromptTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def answer(self, action: str) -> dict:
        names = ["abJson", "abModalCancel", "abModalConfirm"]
        parts = ["let abDeleteBusy = false;", "let abLegacyChoice = null;"]
        if "function abAskLegacy(" in web.SCRIPT:
            names[1:1] = ["abAskLegacy", "abLegacyKeep"]
        parts += [function_source(web.SCRIPT, name) for name in names]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "legacy.js"
            js.write_text(HARNESS % ("\n".join(parts), action), encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_the_question_offers_three_explicit_answers(self):
        asked = self.answer("abModalCancel();")["asked"]
        self.assertEqual(asked["buttons"], ["Delete book and these files", "Delete book, keep these files",
                                            "Stop - delete nothing"])
        self.assertIn("Author/Book/cover.jpg", asked["warning"])
        self.assertIn("Nothing has been deleted yet", asked["warning"])

    def test_stop_and_escape_and_the_backdrop_delete_nothing(self):
        out = self.answer("abModalCancel();")  # Cancel button, Escape and the backdrop all call this
        self.assertEqual(out["posts"], [None], "Stop must not send a second request")
        self.assertTrue(out["modalHidden"])
        self.assertEqual(out["last"], "Stopped - nothing was deleted.")
        self.assertFalse(out["held"], "the page is free to reload again")
        self.assertEqual(out["title"], "Delete this book?", "the modal is put back as it was")

    def test_keep_deletes_the_book_and_keeps_the_files(self):
        out = self.answer("abLegacyKeep();")
        self.assertEqual(out["posts"], [None, "keep"])
        self.assertTrue(out["keepHidden"])

    def test_delete_both_sends_the_snapshot(self):
        out = self.answer("abModalConfirm();")
        self.assertEqual(out["posts"], [None, '{"Author/Book/cover.jpg": [1, 2]}'])

    def test_the_library_page_has_the_third_button_hidden(self):
        self.assertIn('<button class="btn" id="ab-modal-keep" data-on-click="abLegacyKeep()" '
                      'hidden disabled>',
                      web.PAGE)
        self.assertNotIn("window.confirm(", function_source(web.SCRIPT, "abModalConfirm"))


if __name__ == "__main__":
    unittest.main()
