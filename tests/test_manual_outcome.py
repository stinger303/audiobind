"""A manual action must report what actually happened, not that it was accepted.

Retry / Convert anyway / Re-check answer at once and run on a background thread. The refusal for a
book that cannot be converted - an output collision, an unreadable source - lands a second or two
later, well after the button said "queued" and the page reloaded. The operator was left with a book
that had silently gone back to review and no stated reason.
"""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from audiobind import web

HARNESS = """
function abToast(text) { TOASTS.push(text); }
const TOASTS = [];
%s
const CASES = %s;
for (const c of CASES) TOASTS.push(abUnitOutcome(c));
process.on('exit', () => console.log(JSON.stringify(TOASTS)));
"""


def function_source(script: str, name: str) -> str:
    start = script.index(f"function {name}(")
    depth = 0
    for i in range(script.index("{", start), len(script)):
        depth += {"{": 1, "}": -1}.get(script[i], 0)
        if depth == 0:
            return script[start:i + 1]
    raise AssertionError(f"{name} is not closed")


CASES = [
    {"status": "converted", "note": ""},
    {"status": "review", "note": "Output collision: The Book Thief.m4b already exists, but Audiobind "
                                 "cannot verify that it belongs to this book and edition (B002V00YSK)."},
    {"status": "converting", "note": ""},
    {"status": "held", "note": ""},
]


class ManualOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def outcomes(self) -> list[str]:
        harness = HARNESS % (function_source(web.SCRIPT, "abUnitOutcome"), json.dumps(CASES))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "harness.js"
            path.write_text(harness)
            result = subprocess.run([self.node, str(path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_a_converted_book_says_so(self):
        self.assertEqual(self.outcomes()[0], "Converted - it is in your library.")

    def test_a_refusal_quotes_the_reason(self):
        refusal = self.outcomes()[1]
        self.assertTrue(refusal.startswith("review - Output collision: The Book Thief.m4b already exists"),
                        refusal)
        self.assertIn("belongs to this book and edition", refusal)

    def test_still_running_is_not_reported_as_finished(self):
        self.assertIn("Converting now", self.outcomes()[2])

    def test_a_status_with_no_note_still_names_the_status(self):
        self.assertEqual(self.outcomes()[3], "Finished: held.")


class WiringTests(unittest.TestCase):
    def test_manual_actions_wait_for_the_outcome_before_reloading(self):
        script = web.SCRIPT
        self.assertIn("abSettleUnit(body.path, () => location.reload());", script)
        # the old blind reload for a manual action is gone
        self.assertNotIn("setTimeout(() => location.reload(), action === 'redownload' ? 1600 : 700);",
                         script)

    def test_the_wait_is_bounded(self):
        source = function_source(web.SCRIPT, "abSettleUnit")
        self.assertIn("15000", source, "a book that never moves must not poll forever")

    def test_a_daemon_that_is_down_still_reloads(self):
        source = function_source(web.SCRIPT, "abSettleUnit")
        self.assertIn(".catch(() => done());", source)


if __name__ == "__main__":
    unittest.main()
