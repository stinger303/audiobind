"""AUDIT-P7 item 3: the delete warning is fetched when Delete is opened, never built by a render."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audiobind import web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.state import UnitState

try:
    from live import LiveServerCase, audited_row
    from test_manual_outcome import function_source
except ImportError:
    from tests.live import LiveServerCase, audited_row
    from tests.test_manual_outcome import function_source

BOOKS = [f"Author/Book {n}" for n in range(6)]


def boom(*args, **kwargs):
    raise AssertionError("the render path did deletion-specific filesystem work")


class RenderDoesNoDeleteWork(LiveServerCase):
    def setUp(self):
        super().setUp()
        for n, rel in enumerate(BOOKS):
            folder = self.lib / rel
            folder.mkdir(parents=True)
            (folder / "01.mp3").write_bytes(b"audio")
            published = self.out / rel / "Book.m4b"
            published.parent.mkdir(parents=True)
            published.write_bytes(b"m4b")
            self.state.save(audited_row(self.lib, UnitState(
                path=rel, status="converted" if n % 2 else "review", title=f"Book {n}",
                output=str(published) if n % 2 else "")))

    def test_a_populated_library_renders_with_the_preflight_patched_to_raise(self):
        with mock.patch.object(web, "_delete_confirmation", side_effect=boom), \
                mock.patch.object(web, "delete_preflight", side_effect=boom), \
                mock.patch.object(web, "_delete_source_confirmation", side_effect=boom), \
                mock.patch.object(web, "_delete_output_confirmation", side_effect=boom), \
                mock.patch.object(web, "source_inventory_summary", side_effect=boom), \
                mock.patch.object(web, "current_source_ownership", side_effect=boom), \
                mock.patch.object(web.os, "statvfs", side_effect=boom):
            for view in ("", "all", "converted", "review"):
                page = web.render(self.state, view)
                for rel in BOOKS:
                    if view == "all":
                        self.assertIn(rel, page)
        # the Delete button lives in each book's window (fetched when the book opens, P7 item 1): it is
        # there, carries no warning text, and building the window does no deletion work either
        with mock.patch.object(web, "_delete_confirmation", side_effect=boom), \
                mock.patch.object(web, "delete_preflight", side_effect=boom), \
                mock.patch.object(web, "source_inventory_summary", side_effect=boom), \
                mock.patch.object(web, "current_source_ownership", side_effect=boom), \
                mock.patch.object(web.os, "statvfs", side_effect=boom):
            page = render_with_details(self.state, "all")
        self.assertEqual(page.count('data-delete-preflight="/api/delete-preflight"'), len(BOOKS))
        self.assertNotIn("data-delete-summary", page)
        self.assertNotIn("This permanently", page)

    def test_the_endpoint_builds_the_same_warning_the_page_used_to_carry(self):
        status, body = self.request("/api/delete-preflight?path=Author/Book%200")
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertIn("Book 0 goes to Trash", body["summary"])
        self.assertIn("will delete the source folder if it still matches the last scan.", body["summary"])

    def test_the_endpoint_needs_a_sign_in_and_knows_unknown_books(self):
        status, body = self.request("/api/delete-preflight?path=Nobody/Here")
        self.assertEqual(status, 404, body)
        self.assertFalse(body["ok"])
        # an anonymous request is refused like every other /api read
        import urllib.error
        import urllib.request

        opener = urllib.request.build_opener()
        with self.assertRaises(urllib.error.HTTPError) as caught:
            opener.open(urllib.request.Request(self.base + "/api/delete-preflight?path=Author/Book%200"))
        self.assertEqual(caught.exception.code, 401)
        caught.exception.close()

    def test_a_warning_that_cannot_be_built_is_an_error_not_a_green_light(self):
        with mock.patch.object(web, "delete_preflight", side_effect=OSError("mount gone")):
            status, body = self.request("/api/delete-preflight?path=Author/Book%200")
        self.assertEqual(status, 500)
        self.assertFalse(body["ok"])
        self.assertNotIn("summary", body)
        self.assertNotIn("mount gone", json.dumps(body))

    def test_the_delete_is_revalidated_when_it_runs_not_trusted_from_the_warning(self):
        status, body = self.request("/api/delete-preflight?path=Author/Book%200")
        self.assertEqual(status, 200, body)
        # between the warning and the confirm, the book folder is swapped for a link to somewhere else
        folder = self.lib / "Author" / "Book 0"
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "keep.mp3").write_bytes(b"not yours")
        shutil.rmtree(folder)
        os.symlink(elsewhere, folder)
        status, body = self.post({"action": "delete", "path": "Author/Book 0", "confirm": True})
        self.assertNotEqual(status, 200, body)
        self.assertEqual((elsewhere / "keep.mp3").read_bytes(), b"not yours")
        self.assertIsNotNone(self.state.get("Author/Book 0"))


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
const JSON_OK = {status: 200, headers: {get: () => 'application/json'}};
const pending = [];
const urls = [];
function fetch(url) { urls.push(url); return new Promise((res, rej) => pending.push({res, rej})); }
%s
const trigger = n => ({dataset: {path: 'Author/Book ' + n}, focus() {}});
const answer = (i, body) => pending[i].res({...JSON_OK, json: () => Promise.resolve(body)});
const tick = () => new Promise(r => setTimeout(r, 5));
(async () => {
  const out = {};
  const a = trigger(1);
  abOpenDeleteModal(a);
  out.waiting = {disabled: els['ab-modal-confirm'].disabled,
                 text: els['ab-modal-warning'].textContent, url: urls[0]};
  answer(0, {ok: true, summary: 'WARNING A', revision: 'r'});
  await tick();
  out.armed = {disabled: els['ab-modal-confirm'].disabled, text: els['ab-modal-warning'].textContent};
  // a slow answer for a window that was closed and reopened for another book must not arm the new one
  abOpenDeleteModal(trigger(2));
  abOpenDeleteModal(trigger(3));
  answer(1, {ok: true, summary: 'STALE FOR 2', revision: 'r'});
  await tick();
  out.stale = {disabled: els['ab-modal-confirm'].disabled, text: els['ab-modal-warning'].textContent};
  // an error keeps Confirm disabled
  answer(2, {ok: false, error: 'That book is gone'});
  await tick();
  out.refused = {disabled: els['ab-modal-confirm'].disabled, text: els['ab-modal-warning'].textContent};
  // a dead connection too
  abOpenDeleteModal(trigger(4));
  pending[3].rej(new Error('down'));
  await tick();
  out.down = {disabled: els['ab-modal-confirm'].disabled, text: els['ab-modal-warning'].textContent};
  // closed before the answer
  abOpenDeleteModal(trigger(5));
  els['ab-modal'].hidden = true;
  answer(4, {ok: true, summary: 'LATE', revision: 'r'});
  await tick();
  out.closed = {disabled: els['ab-modal-confirm'].disabled};
  // 2026-12-17-ux-5: what the title and the button say, for each kind of book and each answer
  const labels = () => ({title: els['ab-modal-title'].textContent,
                         button: els['ab-modal-confirm'].textContent,
                         deletes: els['ab-modal-confirm'].dataset.deletes});
  const ingest = n => ({dataset: {path: 'ingest:Torrent ' + n, source: 'ingest'}, focus() {}});
  const cases = [['library', trigger(6), true], ['ingestDeletes', ingest(7), true],
                 ['ingestKeeps', ingest(8), false], ['ingestUnsaid', ingest(9), undefined],
                 ['libraryKeeps', trigger(10), false], ['trash', trigger(11), true]];
  for (const [name, who, deletes] of cases) {
    els['ab-modal'].hidden = false;
    abOpenDeleteModal(who);
    out[name + 'Waiting'] = labels();
    answer(pending.length - 1, {ok: true, summary: 'W', revision: 'r',
                                 trash_days: name === 'trash' ? 7 : 0, deletes_files: deletes});
    await tick();
    out[name] = labels();
  }
  console.log(JSON.stringify(out));
})();
"""


class DeleteModalWaitsForTheWarning(unittest.TestCase):
    def run_harness(self) -> dict:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        parts = [function_source(web.SCRIPT, "abJson"), function_source(web.SCRIPT, "abOpenDeleteModal")]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "preflight.js"
            js.write_text("let abDeleteSeq = 0;\n" + HARNESS % "\n".join(parts), encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_confirm_is_disabled_until_the_warning_arrives(self):
        out = self.run_harness()
        self.assertTrue(out["waiting"]["disabled"])
        self.assertEqual(out["waiting"]["url"], "/api/delete-preflight?path=Author%2FBook%201")
        self.assertIn("Checking", out["waiting"]["text"])
        self.assertEqual(out["armed"], {"disabled": False, "text": "WARNING A"})

    def test_an_answer_for_another_book_or_a_closed_window_arms_nothing(self):
        out = self.run_harness()
        self.assertTrue(out["stale"]["disabled"])
        self.assertNotIn("STALE", out["stale"]["text"])
        self.assertTrue(out["closed"]["disabled"])

    def test_a_refusal_or_a_dead_connection_leaves_confirm_disabled(self):
        out = self.run_harness()
        self.assertEqual(out["refused"], {"disabled": True, "text": "That book is gone"})
        self.assertTrue(out["down"]["disabled"])
        self.assertIn("could not be checked", out["down"]["text"])

    def test_ux5_the_button_says_delete_permanently_whenever_files_go(self):
        """2026-12-17-ux-5: a watch-folder book's confirm said "Remove from library" even when it
        deleted the published copy. Every book opens on the permanent wording; only a server answer
        that nothing is deleted (deletes_files false) softens a watch-folder book's button."""
        out = self.run_harness()
        self.assertEqual(out["trash"]["button"], "DELETE BOOK")
        permanent = {"button": "DELETE PERMANENTLY", "deletes": "1"}
        for name in ("library", "ingestDeletes", "ingestUnsaid", "libraryKeeps"):
            for when in (name + "Waiting", name):
                self.assertEqual({k: out[when][k] for k in permanent}, permanent, when)
        self.assertEqual(out["ingestDeletesWaiting"]["title"], "Delete the converted copy?")
        self.assertEqual(out["ingestDeletes"]["title"], "Delete the converted copy?")
        self.assertEqual(out["ingestKeepsWaiting"]["button"], "DELETE PERMANENTLY")
        self.assertEqual(out["ingestKeeps"], {"title": "Remove from Audiobind?",
                                              "button": "Remove from library", "deletes": "0"})
        self.assertEqual(out["library"]["title"], "Delete this book?")


if __name__ == "__main__":
    unittest.main()
