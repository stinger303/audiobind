"""AUDIT P3 - replacement safety: never leave the owner without a book.

Re-download used to delete the converted book and then rely on a SECOND browser request to queue the
fresh copy. A closed tab, a refused second request or a tracker with no copy left neither the book
nor a job. Now it is one server-side action: the durable wishlist row (linked to the book by
``replaces``) is written first, nothing is removed, and the watcher owns the work from there.
"""

import http.client
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from audiobind import watcher, web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.state import UnitState

try:
    from live import LiveServerCase, audited_row, published_row
    from test_manual_outcome import function_source
except ImportError:
    from tests.live import LiveServerCase, audited_row, published_row
    from tests.test_manual_outcome import function_source

ASIN = "B005EHN61O"
OLD = "Child/Echo Burning"
NEW_DOWNLOAD = "Echo Burning (fresh copy)"


def touch(path, data=b"audio"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)


class ReplacementCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        # 2026-12-17-ux-8: Re-download is offered only where a watcher can fetch the copy
        watching = mock.patch.object(web.watcher_mod, "configured", return_value=True)
        watching.start()
        self.addCleanup(watching.stop)
        self.published = self.out / "Child" / "Echo Burning" / "Echo Burning.m4b"
        touch(str(self.published), b"the converted book I already have")
        touch(str(self.lib / OLD / "01.mp3"), b"source")
        self.state.save(audited_row(self.lib, published_row(UnitState(
            path=OLD, status="converted", title="Echo Burning", author="Lee Child", asin=ASIN,
            confidence="HIGH", hours=14.5, files=1, output=str(self.published)))))

    def redownload(self, path=OLD):
        return self.post({"action": "redownload", "path": path})

    def original_intact(self):
        self.assertEqual(self.published.read_bytes(), b"the converted book I already have")
        self.assertTrue((self.lib / OLD / "01.mp3").exists())
        row = self.state.get(OLD)
        self.assertIsNotNone(row, "the book's row must still be there")
        self.assertEqual(row.status, "converted")
        self.assertEqual(row.output, str(self.published))

    def page(self):
        return render_with_details(self.state)


class QueuedNotCompletedTests(ReplacementCase):
    def test_the_original_stays_and_the_job_is_durable_and_linked(self):
        status, body = self.redownload()
        self.assertEqual(status, 200, body)
        self.assertTrue(body["original_kept"])
        self.assertEqual(body["replaces"], OLD)
        job = self.state.wishlist_get(ASIN)
        self.assertEqual(job["status"], "wanted")
        self.assertEqual(job["replaces"], OLD)
        self.assertEqual(job["origin"], "redownload")
        self.original_intact()

    def test_the_library_page_explains_the_pending_state(self):
        self.redownload()
        page = self.page()
        self.assertIn("Replacement queued", page)
        self.assertIn("Your current copy is kept.", page)
        self.assertIn('class="ab-bw-replace"', page)
        self.assertIn('class="ab-repl"', page)

    def test_a_book_with_no_job_shows_no_replacement_text(self):
        page = self.page()
        self.assertNotIn('class="ab-bw-replace"', page)
        self.assertNotIn('class="ab-repl"', page)

    def test_the_watcher_does_not_drop_the_job_because_the_old_book_is_in_the_library(self):
        """The defect that made 'prefer the non-deleting action' unsafe on its own: resolve_library
        removed any wishlist row whose ASIN was already converted - i.e. the job, at once."""
        self.redownload()
        self.assertEqual(watcher.resolve_library(self.state), [])
        self.assertEqual(self.state.wishlist_get(ASIN)["status"], "wanted")
        self.assertIn(ASIN, [row["asin"] for row in self.state.wishlist_due(10)])
        self.original_intact()

    def test_an_ordinary_wish_for_an_owned_book_is_still_resolved(self):
        """Only a replacement job is exempt: a plain 'want' for a book you own is still dropped."""
        self.state.wishlist_add({"asin": ASIN, "title": "Echo Burning", "authors": ["Lee Child"],
                                 "origin": "search"})
        self.assertEqual(watcher.resolve_library(self.state), [ASIN])

    def test_a_job_for_a_different_book_never_borrows_this_exemption(self):
        other = "B00OTHER001"
        self.state.save(UnitState(path="Child/Other", status="converted", title="Other",
                                  author="Lee Child", asin=other, output="/x/Other.m4b"))
        self.state.wishlist_add({"asin": other, "title": "Other", "authors": ["Lee Child"],
                                 "origin": "redownload", "replaces": OLD})
        # linked to a DIFFERENT book than the one that owns this ASIN: the owner of the ASIN is
        # not the book it replaces, so the row is satisfied as before
        self.assertEqual(watcher.resolve_library(self.state), [other])


class AcquisitionFailureTests(ReplacementCase):
    def test_a_tracker_with_no_copy_leaves_the_original_and_says_so(self):
        self.redownload()
        self.state.wishlist_set_status(ASIN, "not_found", expect="wanted",
                                       note="not found on the tracker (checked 2026-12-13)")
        self.original_intact()
        page = self.page()
        self.assertIn("Replacement not found", page)
        self.assertIn("not found on the tracker", page)
        self.assertEqual(self.state.wishlist_count(), 1, "one job, never an orphan")

    def test_a_failed_download_leaves_the_original_and_says_so(self):
        self.redownload()
        self.state.wishlist_set_status(ASIN, "downloading", expect="wanted")
        self.state.wishlist_set_status(ASIN, "error", expect="downloading", note="qBittorrent refused it")
        self.original_intact()
        page = self.page()
        self.assertIn("Replacement failed", page)
        self.assertIn("qBittorrent refused it", page)

    def test_retry_requeues_the_same_job_without_a_second_row_or_a_lost_link(self):
        self.redownload()
        self.state.wishlist_set_status(ASIN, "not_found", expect="wanted")
        status, body = self.redownload()
        self.assertEqual(status, 200, body)
        job = self.state.wishlist_get(ASIN)
        self.assertEqual((job["status"], job["replaces"]), ("wanted", OLD))
        self.assertEqual(self.state.wishlist_count(), 1)

    def test_a_refusal_queues_nothing_and_touches_nothing(self):
        self.state.save(UnitState(path="Child/No Asin", status="review", title="No Asin"))
        status, body = self.redownload("Child/No Asin")
        self.assertEqual(status, 409, body)
        self.assertEqual(self.state.wishlist_count(), 0, "no orphan queue row")
        self.original_intact()

    def test_a_book_that_is_gone_queues_nothing(self):
        status, _body = self.redownload("Child/Not Here")
        self.assertEqual(status, 404)
        self.assertEqual(self.state.wishlist_count(), 0)


class SuccessPathTests(ReplacementCase):
    def test_the_job_settles_once_when_the_fresh_copy_lands_and_the_old_copy_goes_only_on_confirmation(self):
        self.redownload()
        self.state.wishlist_set_status(ASIN, "downloading", expect="wanted")
        self.state.wishlist_set_status(ASIN, "downloaded", expect="downloading", download_name=NEW_DOWNLOAD)
        self.assertEqual(watcher.resolve_library(self.state), [], "nothing has converted yet")
        self.original_intact()
        self.assertIn("Replacement downloaded", self.page())

        # the fresh copy converts - after the owner's "Replace and convert" - into the same folder
        fresh = self.published.with_name("Echo Burning.m4b")
        self.state.save(UnitState(path=f"ingest:{NEW_DOWNLOAD}", status="converted", title="Echo Burning",
                                  author="Lee Child", asin=ASIN, source="ingest", output=str(fresh)))
        self.assertEqual(watcher.resolve_library(self.state), [ASIN], "the job settles")
        self.assertEqual(watcher.resolve_library(self.state), [], "...exactly once")
        self.assertEqual(self.state.wishlist_count(), 0)
        self.assertNotIn('class="ab-bw-replace"', self.page(), "a settled job leaves no pending text")
        self.assertTrue(self.published.exists(), "settling the job removes no file")

    def test_the_owners_confirmed_delete_of_the_old_row_cannot_take_the_fresh_copys_output(self):
        self.state.save(UnitState(path=f"ingest:{NEW_DOWNLOAD}", status="converted", title="Echo Burning",
                                  author="Lee Child", asin=ASIN, source="ingest", output=str(self.published)))
        status, body = self.post({"action": "delete", "path": OLD, "confirm": True})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["output"], "kept")
        self.assertTrue(self.published.exists())
        self.assertIsNotNone(self.state.get(f"ingest:{NEW_DOWNLOAD}"))


class InterruptedClientTests(ReplacementCase):
    def test_a_client_that_vanishes_after_sending_the_request_loses_neither_book_nor_job(self):
        host, port = self.base.split("//")[1].split(":")
        payload = json.dumps({"action": "redownload", "path": OLD}).encode()
        conn = http.client.HTTPConnection(host, int(port), timeout=5)
        conn.putrequest("POST", "/api/unit")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(len(payload)))
        conn.putheader("Cookie", self.cookie)
        conn.putheader("Origin", f"http://{host}:{port}")
        conn.endheaders(payload)
        conn.sock.close()  # the tab closes: the response is never read
        deadline = time.monotonic() + 10
        while self.state.wishlist_get(ASIN) is None and time.monotonic() < deadline:
            time.sleep(0.02)
        self.settle()
        job = self.state.wishlist_get(ASIN)
        self.assertIsNotNone(job, "the request was received, so the server owns the job")
        self.assertEqual((job["status"], job["replaces"]), ("wanted", OLD))
        self.original_intact()

    def test_the_queue_can_finish_without_any_further_browser_request(self):
        self.redownload()
        # no more requests from here on: the watcher's own steps carry the job to a settled state
        due = [row for row in self.state.wishlist_due(10) if row["asin"] == ASIN]
        self.assertEqual(len(due), 1)
        self.assertEqual(watcher.resolve_library(self.state), [])
        self.state.wishlist_set_status(ASIN, "downloading", expect="wanted")
        self.state.wishlist_set_status(ASIN, "downloaded", expect="downloading", download_name=NEW_DOWNLOAD)
        self.state.save(UnitState(path=f"ingest:{NEW_DOWNLOAD}", status="converted", title="Echo Burning",
                                  asin=ASIN, source="ingest", output=str(self.published)))
        self.assertEqual(watcher.resolve_library(self.state), [ASIN])
        self.original_intact()


class DeleteWithoutReplacementTests(ReplacementCase):
    def test_an_explicit_delete_still_deletes_and_queues_nothing(self):
        status, body = self.post({"action": "delete", "path": OLD, "confirm": True})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["output"], "removed")
        self.assertFalse(self.published.exists())
        self.assertIsNone(self.state.get(OLD))
        self.assertEqual(self.state.wishlist_count(), 0, "a plain delete asks for no replacement")

    def test_delete_still_demands_confirmation(self):
        status, _body = self.post({"action": "delete", "path": OLD})
        self.assertEqual(status, 400)
        self.original_intact()


class PageScriptTests(unittest.TestCase):
    """The Re-download button is ONE request; the delete modal can never queue a second one."""

    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def test_the_button_has_no_delete_step_in_its_flow(self):
        body = function_source(web.SCRIPT, "unitRedownload")
        self.assertIn("abUnitAction(trigger, 'redownload')", body)
        self.assertNotIn("delete", body.lower().replace("nothing is deleted", ""))
        self.assertNotIn("DELETE AND RE-DOWNLOAD", web.SCRIPT)
        self.assertNotIn("data-redownload", web.SCRIPT.replace("// ", ""))

    def test_the_delete_modal_never_sends_a_redownload(self):
        confirm = function_source(web.SCRIPT, "abModalConfirm")
        self.assertNotIn("redownload", confirm)

    def test_the_button_does_not_carry_a_delete_summary(self):
        page_src = Path(web.__file__).read_text()
        card = page_src.split("redownload_button = (", 1)[1].split("replace_button =", 1)[0]
        self.assertNotIn("data-delete-summary", card.split("else:")[0])
        self.assertIn("unitRedownload(this)", card)

    def run_action(self, answer) -> dict:
        harness = """
const els = {};
const toasts = [];
function abToast(t) { toasts.push(t); }
const AB_DOWN = 'down';
const ANSWER = %s;
const fetches = [];
function fetch(url, init) {
  fetches.push(JSON.parse(init.body).action);
  if (ANSWER === 'down') return Promise.reject(new TypeError('Failed to fetch'));
  return Promise.resolve({ok: ANSWER.ok, status: ANSWER.ok ? 200 : 409,
    headers: {get: () => 'application/json'}, json: () => Promise.resolve(ANSWER.body)});
}
let reloads = 0;
const location = {reload() { reloads += 1; }};
function abActionReloader() { return () => location.reload(); }  // 2026-12-26-web-8
const realTimeout = setTimeout;
globalThis.setTimeout = fn => { fn(); return 0; };
const btn = {textContent: 'Re-download', disabled: false, dataset: {},
  closest: () => ({dataset: {path: 'Child/Echo Burning'}})};
%s
abUnitAction(btn, 'redownload');
realTimeout(() => {
  console.log(JSON.stringify({fetches, last: toasts[toasts.length - 1], reloads, disabled: btn.disabled,
                              label: btn.textContent}));
}, 30);
"""
        parts = [function_source(web.SCRIPT, "abJson"), function_source(web.SCRIPT, "abUnitAction")]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "action.js"
            js.write_text(harness % (json.dumps(answer), "\n".join(parts)), encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_a_queued_job_is_one_request_and_a_reload(self):
        out = self.run_action({"ok": True, "body": {"ok": True, "message": "queued; copy kept"}})
        self.assertEqual(out["fetches"], ["redownload"])
        self.assertEqual(out["last"], "queued; copy kept")
        self.assertEqual(out["reloads"], 1)

    def test_a_refusal_says_why_and_leaves_the_button_usable(self):
        out = self.run_action({"ok": False, "body": {"error": "no ASIN"}})
        self.assertEqual(out["fetches"], ["redownload"])
        self.assertEqual(out["last"], "no ASIN")
        self.assertEqual((out["reloads"], out["disabled"], out["label"]), (0, False, "Re-download"))

    def test_an_unreachable_daemon_is_said_and_nothing_was_deleted_to_get_there(self):
        out = self.run_action("down")
        self.assertEqual(out["fetches"], ["redownload"])
        self.assertEqual(out["last"], "down")
        self.assertEqual(out["reloads"], 0)


if __name__ == "__main__":
    unittest.main()
