"""2026-12-19-web-3: a delete confirmation is bound to the revision its warning was built from.

Another tab could replace or re-convert a book while its Delete window was open; the confirm then
deleted the latest row and its files, which nobody had reviewed. The preflight now hands the dialog
a revision of the row and the files on disk, the confirm sends it back, and the executor refuses a
book that has moved off it - the dialog asks again with the current warning."""

import json
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from audiobind import web
from audiobind.state import UnitState
from tests.live import LiveServerCase, audited_row, published_row
from tests.test_manual_outcome import function_source

REL = "Author/Book"


class DeleteNeedsTheRevisionThatWasShown(LiveServerCase):
    def setUp(self):
        super().setUp()
        self.source = self.lib / "Author" / "Book"
        self.source.mkdir(parents=True)
        (self.source / "01.mp3").write_bytes(b"audio")
        self.output = self.out / "Author" / "Book" / "Book.m4b"
        self.output.parent.mkdir(parents=True)
        self.output.write_bytes(b"first conversion")
        self.state.save(published_row(audited_row(self.lib, UnitState(
            path=REL, status="converted", title="Book", output=str(self.output)))))

    def preflight(self) -> str:
        status, body = self.request("/api/delete-preflight?path=Author/Book")
        self.assertEqual(status, 200, body)
        self.assertTrue(body["revision"])
        return body["revision"]

    def delete(self, revision):
        return self.post({"action": "delete", "path": REL, "confirm": True, "revision": revision})

    def assert_nothing_deleted(self, status, body):
        self.assertEqual(status, 409, body)
        self.assertTrue(body.get("revision_changed"), body)
        self.assertIn("nothing was deleted", body["error"])
        self.assertIsNotNone(self.state.get(REL))
        self.assertTrue((self.source / "01.mp3").exists())

    def test_a_book_reconverted_in_another_tab_is_not_deleted_on_the_old_confirmation(self):
        shown = self.preflight()
        # another tab re-converts the book into a new folder while this window is open
        again = self.out / "Author" / "Book (2)" / "Book.m4b"
        again.parent.mkdir(parents=True)
        again.write_bytes(b"second conversion")
        row = self.state.get(REL)
        self.state.save(published_row(replace(row, output=str(again))))

        self.assert_nothing_deleted(*self.delete(shown))
        self.assertEqual(again.read_bytes(), b"second conversion")
        self.assertEqual(self.output.read_bytes(), b"first conversion")

        # the window asks again: the new warning has a new revision, and that confirmation deletes
        current = self.preflight()
        self.assertNotEqual(current, shown)
        status, body = self.delete(current)
        self.assertEqual(status, 200, body)
        self.assertIsNone(self.state.get(REL))
        self.assertFalse(again.exists())

    def test_a_source_file_that_arrived_after_the_warning_needs_a_new_confirmation(self):
        # a legacy row: no recorded inventory, so the executor takes what the folder holds now
        self.state.save(UnitState(path=REL, status="review", title="Book"))
        shown = self.preflight()
        (self.source / "02.mp3").write_bytes(b"new chapter nobody reviewed")
        self.assert_nothing_deleted(*self.delete(shown))
        self.assertEqual((self.source / "02.mp3").read_bytes(), b"new chapter nobody reviewed")

    def test_an_output_file_replaced_after_the_warning_needs_a_new_confirmation(self):
        shown = self.preflight()
        self.output.write_bytes(b"replaced in place, a different size")
        self.assert_nothing_deleted(*self.delete(shown))
        self.assertTrue(self.output.exists())

    def test_an_unchanged_book_is_deleted_on_its_confirmation(self):
        status, body = self.delete(self.preflight())
        self.assertEqual(status, 200, body)
        self.assertIsNone(self.state.get(REL))
        self.assertFalse(self.source.exists())
        self.assertFalse(self.output.exists())

    def test_an_empty_revision_is_not_a_confirmation(self):
        self.assert_nothing_deleted(*self.delete(""))

    def test_only_the_json_value_true_confirms_a_delete(self):
        # 2026-12-26-web-5: "false" is a truthy string; a client sending it, with no revision,
        # deleted the published copy and the row. Anything but JSON true is refused up front.
        for value in ("false", "true", "0", "no", 1, [1], {"x": 1}, 1.0):
            with self.subTest(confirm=value):
                status, body = self.post({"action": "delete", "path": REL, "confirm": value})
                self.assertEqual(status, 400, body)
                self.assertEqual(body.get("error"), "confirmation required")
                self.assertIsNotNone(self.state.get(REL))
                self.assertTrue((self.source / "01.mp3").exists())
                self.assertEqual(self.output.read_bytes(), b"first conversion")
        self.assertFalse(web.CONTROL.deleting(REL))  # refused before the delete claim was taken

    def test_seeing_the_recheck_notice_does_not_move_the_revision(self):
        row = self.state.get(REL)
        detail = json.loads(row.detail)
        flagged = replace(row, detail=json.dumps({**detail, "reopen": True}))
        cleared = replace(row, detail=json.dumps({**detail, "reopen": False}))
        self.assertEqual(web.delete_revision(flagged), web.delete_revision(cleared))
        self.assertNotEqual(web.delete_revision(row), web.delete_revision(replace(row, output="")))


HARNESS = """
const els = {
  'ab-modal': {hidden: true},
  'ab-modal-title': {textContent: ''},
  'ab-modal-warning': {textContent: ''},
  'ab-modal-confirm': {textContent: '', disabled: false, dataset: {}},
  'ab-modal-cancel': {textContent: 'Cancel', disabled: false, focus() {}},
};
const document = {getElementById: id => els[id]};
let abDeleteTrigger = null;
let abLegacyChoice = null;
let abDeleteBusy = false;
let abHoldReload = false;
const toasts = [];
function abToast(text) { toasts.push(text); }
const JSON_OK = {status: 200, headers: {get: () => 'application/json'}};
const pending = [];
const calls = [];
function fetch(url, opts) {
  calls.push({url, body: opts && opts.body ? JSON.parse(opts.body) : null});
  return new Promise(res => pending.push(res));
}
%s
const answer = body => pending[pending.length - 1]({...JSON_OK, json: () => Promise.resolve(body)});
const tick = () => new Promise(r => setTimeout(r, 5));
const btn = els['ab-modal-confirm'];
(async () => {
  const out = {};
  abOpenDeleteModal({dataset: {path: 'Author/Book'}, focus() {}});
  answer({ok: true, summary: 'OLD WARNING', revision: 'r1'});
  await tick();
  abModalConfirm();
  out.first = calls[calls.length - 1].body;
  answer({ok: false, error: 'CHANGED.', revision_changed: true});
  await tick();
  out.reasked = {url: calls[calls.length - 1].url, disabled: btn.disabled, busy: abDeleteBusy,
                 open: !els['ab-modal'].hidden, revision: btn.dataset.revision};
  answer({ok: true, summary: 'NEW WARNING', revision: 'r2'});
  await tick();
  out.rearmed = {disabled: btn.disabled, text: els['ab-modal-warning'].textContent,
                 revision: btn.dataset.revision};
  abModalConfirm();
  out.second = calls[calls.length - 1].body;
  // an answer without a revision cannot arm the button: there would be nothing to bind the confirm to
  els['ab-modal'].hidden = false;
  abOpenDeleteModal({dataset: {path: 'Author/Other'}, focus() {}});
  answer({ok: true, summary: 'NO REVISION'});
  await tick();
  out.unbound = {disabled: btn.disabled};
  out.toasts = toasts;
  console.log(JSON.stringify(out));
})();
"""


class DialogSendsAndRenewsTheRevision(unittest.TestCase):
    def test_the_confirm_sends_the_revision_and_a_changed_book_is_asked_about_again(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        names = ("abJson", "abOpenDeleteModal", "abModalConfirm")
        parts = [function_source(web.SCRIPT, name) for name in names]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "revision.js"
            js.write_text("let abDeleteSeq = 0;\n" + HARNESS % "\n".join(parts), encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(out["first"], {"action": "delete", "path": "Author/Book", "confirm": True,
                                        "revision": "r1"})
        # refused as changed: the window stays open and fetches the current warning, disarmed meanwhile
        self.assertEqual(out["reasked"], {"url": "/api/delete-preflight?path=Author%2FBook",
                                          "disabled": True, "busy": False, "open": True, "revision": ""})
        self.assertEqual(out["rearmed"], {"disabled": False, "text": "CHANGED. NEW WARNING",
                                          "revision": "r2"})
        self.assertEqual(out["second"]["revision"], "r2")
        self.assertTrue(out["unbound"]["disabled"])
        self.assertIn("Nothing was deleted - the book changed. Check it again.", out["toasts"])


if __name__ == "__main__":
    unittest.main()
