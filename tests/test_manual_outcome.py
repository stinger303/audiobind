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
from urllib.parse import quote

from audiobind import web
from audiobind.state import UnitState

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase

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
        # 2026-12-26-web-8: the reload is the action's own reloader, which also carries the outcome
        self.assertIn("abSettleUnit(body.path, said => reload(said || waiting));", script)
        # the old blind reload for a manual action is gone
        self.assertNotIn("setTimeout(() => location.reload(), action === 'redownload' ? 1600 : 700);",
                         script)

    def test_the_wait_is_bounded(self):
        source = function_source(web.SCRIPT, "abSettleUnit")
        self.assertIn("15000", source, "a book that never moves must not poll forever")

    def test_a_daemon_that_is_down_still_reloads(self):
        source = function_source(web.SCRIPT, "abSettleUnit")
        self.assertIn(".catch(() => done());", source)


SETTLE_HARNESS = """
%s
%s
const ANSWERS = %s;
const CALLS = [], TOASTS = [];
function abToast(text) { TOASTS.push(text); }
globalThis.fetch = url => { const a = ANSWERS[Math.min(CALLS.length, ANSWERS.length - 1)]; CALLS.push(url);
  return Promise.resolve({ok: true, json: () => Promise.resolve(a)}); };
const realTimeout = setTimeout;
globalThis.setTimeout = fn => realTimeout(fn, 0);
abSettleUnit(%s, () => console.log(JSON.stringify({calls: CALLS, toasts: TOASTS})));
"""


class SettleAgainstTheRealApiTests(LiveServerCase):
    """F03: abSettleUnit read /api/units as a bare list; the server answers {count, units}, so
    .find threw, the catch reloaded at once, and no outcome was ever shown."""

    PATH = "Author/A Book"

    def answer(self):
        status, body = self.request("/api/units?path=" + quote(self.PATH, safe=""))
        self.assertEqual(status, 200)
        return body

    def test_one_book_is_answered_by_path(self):
        self.state.save(UnitState(path=self.PATH, status="queued", title="A Book"))
        self.state.save(UnitState(path="Author/Another", status="review", title="Another"))
        body = self.answer()
        self.assertEqual([u["path"] for u in body["units"]], [self.PATH])
        status, none = self.request("/api/units?path=nobody")
        self.assertEqual((status, none), (200, {"count": 0, "units": []}))

    def test_the_poll_names_the_outcome_from_the_real_answer(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        self.state.save(UnitState(path=self.PATH, status="queued", title="A Book"))
        before = self.answer()
        self.state.save(UnitState(path=self.PATH, status="review", title="A Book",
                                  note="Output collision: the file is someone else's. Choose one"))
        after = self.answer()
        harness = SETTLE_HARNESS % (function_source(web.SCRIPT, "abUnitOutcome"),
                                    function_source(web.SCRIPT, "abSettleUnit"),
                                    json.dumps([before, after]), json.dumps(self.PATH))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settle.js"
            path.write_text(harness)
            result = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        ran = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(ran["calls"][0], "/api/units?path=Author%2FA%20Book")
        self.assertEqual(ran["toasts"], ["review - Output collision: the file is someone else's."])


if __name__ == "__main__":
    unittest.main()
