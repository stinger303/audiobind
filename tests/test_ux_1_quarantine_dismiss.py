"""2026-12-17-ux-1: the publication quarantine can be released from the book's Files tab.

Delete refused with "Release it from the Files tab on the book first", but the Files tab held only
source and output facts: the release existed only as a raw API action, so the operator was stuck.
"""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audiobind import pipeline, web
from audiobind.config import CONFIG
from audiobind.state import State, UnitState

try:
    from test_manual_outcome import function_source
except ImportError:
    from tests.test_manual_outcome import function_source

KEY = "Author/Quarantined Book"
OTHER = "Author/Neighbour"
REASON = "Interrupted publication quarantined. backup is missing. Review the files before dismissing it."
BUTTON = "Dismiss publication quarantine</button>"


class QuarantineCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state = State(self.tmp / "config")
        self.addCleanup(self.state.close)
        self.folder = self.tmp / "out" / "Author" / "Quarantined Book"
        self.folder.mkdir(parents=True)
        self.state.save(UnitState(path=KEY, status="converted", title="Quarantined Book", author="Author",
                                  output=str(self.folder / "Quarantined Book.m4b")))
        attempt = self.state.begin_publication(KEY, {"stage": str(self.folder / ".audiobind-publish-x")})
        self.state.quarantine_publication(attempt, REASON)

    def files_tab(self, key=KEY):
        page = web.render_detail(self.state, self.state.get(key))
        start = page.index('id="ab-bwp-0-files"')
        return page[start:page.index('id="ab-bwp-0-history"')]

    def action(self, name, key, **extra):
        handler = object.__new__(web.Handler)
        handler.state = self.state
        handler._send = mock.Mock()
        handler._read_json = mock.Mock(return_value={"action": name, "path": key, **extra})
        handler._handle_unit()
        status, body = handler._send.call_args.args[:2]
        return status, json.loads(body)


class FilesTabControl(QuarantineCase):
    def test_a_quarantined_book_shows_the_reason_and_the_dismiss_control_on_files(self):
        files = self.files_tab()
        self.assertIn("Publication quarantine", files)
        self.assertIn("backup is missing", files)
        self.assertIn(BUTTON, files)
        self.assertIn("abUnitAction(this,'dismiss_publication_quarantine')", files)

    def test_a_book_with_no_quarantine_has_no_control(self):
        self.state.save(UnitState(path=OTHER, status="converted", title="Neighbour"))
        self.assertNotIn(BUTTON, self.files_tab(OTHER))

    def test_dismissing_through_the_control_s_action_releases_it_and_the_control_goes(self):
        self.assertEqual(self.action("dismiss_publication_quarantine", KEY)[0], 409)
        status, reply = self.action("dismiss_publication_quarantine", KEY, confirm=True)
        self.assertEqual(status, 200, reply)
        self.assertEqual(self.state.publication_quarantine(KEY), "")
        self.assertNotIn(BUTTON, self.files_tab())


class RefusalsPointAtTheControl(QuarantineCase):
    def test_holders_name_the_book_whose_quarantine_covers_the_folder(self):
        self.assertEqual(pipeline.publication_folder_quarantine_holders(self.state, self.folder), [KEY])
        self.assertEqual(pipeline.publication_folder_quarantine_holders(self.state, self.tmp / "elsewhere"),
                         [])

    def test_the_folder_refusal_names_the_holding_book_and_the_control(self):
        message = web.quarantined_folder_refusal(self.state, self.folder)
        self.assertIn("Open “Quarantined Book”", message)
        self.assertIn("Dismiss publication quarantine on its Files tab", message)
        self.assertNotIn("Release it from the Files tab", Path(web.__file__).read_text())

    def test_the_book_s_own_delete_refusal_points_at_the_control(self):
        with mock.patch.object(CONFIG, "output_root", self.tmp / "out"), \
                mock.patch.object(CONFIG, "library_root", self.tmp / "library"):
            status, reply = self.action("delete", KEY, confirm=True)
        self.assertEqual(status, 409, reply)
        self.assertIn("backup is missing", reply["error"])
        self.assertIn("Dismiss publication quarantine on this book's Files tab", reply["error"])


HARNESS = """
const SENT = [], TOASTS = [];
let ANSWER = %s;
function confirm(text) { SENT.push({confirm: text}); return ANSWER; }
function abToast(text) { TOASTS.push(text); }
function abBookTitle(path) { return 'Quarantined Book'; }
function abJson(r) { return r.json(); }
function abSettleUnit() { SENT.push('settle'); }
const location = {reload() { SENT.push('reload'); }};
function abActionReloader() { return () => location.reload(); }  // 2026-12-26-web-8
globalThis.setTimeout = fn => fn();
globalThis.fetch = (url, init) => { SENT.push({url, body: JSON.parse(init.body)});
  return Promise.resolve({ok: true, json: () => Promise.resolve({ok: true, message: 'left on disk'})}); };
const panel = {dataset: {path: %s}};
const btn = {textContent: 'Dismiss publication quarantine', disabled: false, closest: () => panel,
             dataset: {}};
%s
abUnitAction(btn, 'dismiss_publication_quarantine');
process.on('exit', () => console.log(JSON.stringify({sent: SENT, toasts: TOASTS})));
"""


class PageScript(unittest.TestCase):
    def run_click(self, accept):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        js = HARNESS % (json.dumps(accept), json.dumps(KEY), function_source(web.SCRIPT, "abUnitAction"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "harness.js"
            path.write_text(js)
            result = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_the_click_asks_first_then_sends_the_confirmed_action_and_reloads(self):
        out = self.run_click(True)
        self.assertIn("leaves the published files, backups and staged files on disk",
                      out["sent"][0]["confirm"])
        self.assertEqual(out["sent"][1]["body"],
                         {"action": "dismiss_publication_quarantine", "path": KEY, "confirm": True})
        self.assertIn("left on disk", out["toasts"])
        self.assertEqual(out["sent"][-1], "reload")

    def test_cancelling_the_confirmation_sends_nothing(self):
        out = self.run_click(False)
        self.assertEqual(len(out["sent"]), 1)
        self.assertIn("confirm", out["sent"][0])


if __name__ == "__main__":
    unittest.main()
