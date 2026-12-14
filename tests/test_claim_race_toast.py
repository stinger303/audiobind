"""AB-CLAIM-RACE-PROD-2: the duplicate-delete toast tells the truth.

AB-CLAIM-RACE-PROD answers a second delete of the same book with ``200 {"ok": true, "already":
"deleting" | "gone"}``. That body carries none of ``source_removed``, ``source_kept`` or ``output``, so
abModalConfirm fell through to "Removed from Audiobind. There was no source to remove. There was no
converted copy to remove." - which reads as if nothing was ever there. The duplicate answer is now
handled before the ordinary composition.

Two layers of proof:

* the served library page carries the branch (an assertion on the page body: it proves the branch
  was not dropped from what the browser receives, nothing about how it behaves);
* node runs the real abModalConfirm source from web.SCRIPT against a stubbed DOM and fetch, which
  proves the toast text, the button restore and the reload.
"""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from audiobind import web

try:
    from pageassets import inline_assets
except ImportError:
    from tests.pageassets import inline_assets
from tests.live import LiveServerCase
from tests.test_fix_b9_delete_toast import HARNESS, function_source

DELETING = "This book is already being deleted in another tab."
GONE = "This book was already deleted."


class ServedPageCarriesDuplicateHandling(LiveServerCase):
    def test_library_page_serves_the_already_branch(self):
        status, body = self.request("/", headers={}, raw=True)
        self.assertEqual(status, 200)
        page = inline_assets(body.decode("utf-8"))
        self.assertIn(DELETING, page)
        self.assertIn(GONE, page)
        start = page.index("function abModalConfirm()")
        branch = page.index("result.already === 'deleting'", start)
        # the duplicate branch sits before the ordinary "Removed from Audiobind." composition
        self.assertLess(branch, page.index("'Removed from Audiobind.'", start))


class DuplicateDeleteToast(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the delete-toast tests")

    def run_modal(self, result: dict) -> dict:
        source = function_source(web.SCRIPT, "abJson") + "\n" + function_source(web.SCRIPT, "abModalConfirm")
        harness = HARNESS.replace(
            "process.on('exit', () => console.log(JSON.stringify({toasts, reloaded})));",
            "process.on('exit', () => console.log(JSON.stringify({toasts, reloaded, btn})));",
        )
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "modal.js"
            js.write_text(harness % (json.dumps(result), source), encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def check_duplicate(self, already: str, expected: str) -> None:
        out = self.run_modal({"ok": True, "already": already})
        self.assertEqual(out["toasts"][-1], expected)
        self.assertFalse(any("Removed from Audiobind" in t for t in out["toasts"]), out["toasts"])
        self.assertFalse(out["btn"]["disabled"])
        self.assertEqual(out["btn"]["textContent"], "Delete permanently")
        # the ordinary success path reloads; the duplicate keeps that rather than inventing a new one
        self.assertTrue(out["reloaded"])

    def test_already_deleting(self):
        self.check_duplicate("deleting", DELETING)

    def test_already_gone(self):
        self.check_duplicate("gone", GONE)

    def test_an_ordinary_delete_still_composes_the_full_message(self):
        out = self.run_modal({"ok": True, "deleted": "Author/Book", "source_removed": True,
                              "source_kept": False, "source_kept_reason": "", "output": "removed"})
        self.assertEqual(out["toasts"][-1], "Removed from Audiobind. The source folder was deleted. "
                                            "The converted copy was deleted.")


if __name__ == "__main__":
    unittest.main()
