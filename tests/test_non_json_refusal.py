"""F14: a refusal from a running server that carries no JSON (503 at the connection cap - empty body,
no Content-Type - a Host refusal or a body timeout in text/plain) made r.json() reject, and every
action's catch then said "Could not reach the daemon ... check the container is running"."""

import json
import re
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

ANSWERS = """
function answer(status, type, body) {
  return {status, ok: status < 400,
          headers: {get: name => (name.toLowerCase() === 'content-type' ? type : null)},
          json: () => (type && type.indexOf('json') !== -1 ? Promise.resolve(JSON.parse(body))
                                                          : Promise.reject(new SyntaxError('not JSON')))};
}
"""

READ = ANSWERS + """
%s
Promise.all([
  abJson(answer(200, 'application/json', '{"ok": true}')),
  abJson(answer(503, null, '')),
  abJson(answer(400, 'text/plain; charset=utf-8', 'Host not allowed')),
]).then(out => console.log(JSON.stringify(out)));
"""

DELETE = ANSWERS + """
const AB_DOWN = 'Could not reach the daemon.';
const toasts = [];
function abToast(text) { toasts.push(text); }
const els = {'ab-modal': {hidden: false},
             'ab-modal-confirm': {textContent: 'DELETE PERMANENTLY', disabled: false},
             'ab-modal-cancel': {disabled: false}};
const document = {getElementById: id => els[id] || {}};
let abHoldReload = false;
let abLegacyChoice = null;  // F15: the page declares it beside abDeleteBusy
let abDeleteTrigger = {dataset: {path: 'Author/Book', source: 'library'}, focus() {}};
function fetch() { return Promise.resolve(answer(503, null, '')); }
const location = {reload() {}};
%s
abModalConfirm();
setTimeout(() => console.log(JSON.stringify({last: toasts[toasts.length - 1],
                                             again: !els['ab-modal-confirm'].disabled})), 30);
"""


class NonJsonRefusalTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def run_js(self, template: str, *names: str):
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "refusal.js"
            source = "\n".join(function_source(web.SCRIPT, n) for n in names)
            js.write_text(template % source, encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_each_kind_of_answer_reads_as_what_it_is(self):
        parsed, busy, refused = self.run_js(READ, "abJson")
        self.assertEqual(parsed, {"ok": True})
        self.assertEqual(busy, {"ok": False, "error": "Audiobind is busy - try again in a few seconds."})
        self.assertEqual(refused, {"ok": False, "error": "Audiobind refused that (HTTP 400)."})

    def test_a_busy_server_is_not_reported_as_a_stopped_container(self):
        out = self.run_js(DELETE, "abJson", "abModalConfirm")
        self.assertEqual(out["last"], "Audiobind is busy - try again in a few seconds.")
        self.assertTrue(out["again"], "the confirm button comes back for another try")

    def test_every_action_answer_goes_through_abJson(self):
        for name in ("abControl", "abUnitAction", "abModalConfirm"):
            source = function_source(web.SCRIPT, name)
            self.assertNotIn("r.json()", source, name)
            self.assertIn("abJson", source, name)
        # what is left never reports a failure as AB_DOWN: the poll reloads, the synopsis stays blank
        left = re.findall(r"function (\w+)\([^)]*\) \{(?:(?!\nfunction ).)*?r\.json\(\)", web.SCRIPT, re.S)
        self.assertEqual(sorted(set(left) - {"abAuthed", "abJson"}), ["abLoadSynopsis", "abSettleUnit"])


if __name__ == "__main__":
    unittest.main()
