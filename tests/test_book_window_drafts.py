import html
import json
import re
import shutil
import subprocess
import unittest

from audiobind import web
from audiobind.state import UnitState
from tests.live import LiveServerCase
from tests.test_manual_outcome import function_source
from tests.test_queue_depth import QueueDepthCase, wait_for

HARNESS = """
const assert = require('assert');
let focused, dialog, abBookSeq = 1, abBookReturn = null;
const body = {}, win = {hidden:false, append(d){dialog=d}, querySelectorAll(){return [input]}};
const input = {value:'B0ABC12345', defaultValue:'', dataset:{}, closest(){}, focus(){focused=this}};
const document = {
  body:{classList:{remove(){}}},
  getElementById(){return body},
  createElement(){return {children:[], append(n){this.children.push(n)}, setAttribute(){},
    close(){}, remove(){dialog=null}, showModal(){}, focus(){focused=this}}}
};
function abBookWin(){return win}
function abBookTab(){}
function fetch(){throw Error('unexpected save')}
"""


@unittest.skipUnless(shutil.which("node"), "requires Node")
class DraftWindow(unittest.TestCase):
    def run_js(self, case, *functions):
        names = ("abBookPrompt", "abBookChanges", "abCloseBook", *functions)
        source = "\n".join(function_source(web.SCRIPT, name) for name in names)
        subprocess.run(["node", "-e", HARNESS + source + "\n" + case], check=True)

    def test_close(self):
        self.run_js("""
abCloseBook();
assert(!win.hidden);
assert.equal(focused.textContent,'Keep editing');
assert(dialog.children[1].textContent.includes(input.value));
focused.onclick();
assert.equal(focused,input);
assert.equal(input.value,'B0ABC12345');
abCloseBook();
dialog.oncancel({preventDefault(){}});
assert.equal(focused,input);
abCloseBook();
dialog.children.at(-1).onclick();
assert(win.hidden);
win.hidden=false;
input.value='';
abCloseBook();
assert(win.hidden && !dialog);
""")

    def test_conflict_choices(self):
        self.run_js("""
const old = {asin:'OLD', locked:[]}, current = {asin:'NEW', locked:['asin']};
const section = {isConnected:true, dataset:{revision:JSON.stringify(old)},
  querySelector(){return input}, querySelectorAll(){return [input]}};
const btn = {closest(){return section}};
function abMarkLocks(){}
function abAsinTyped(){}
function abLoadBook(row, tab){assert.equal(tab,'match'); input.value=current.asin}
const conflict = {changes:[{field:'asin', old:'OLD', new:'NEW'}], revision:current};
input.defaultValue='OLD';
const first = {};
abBookEdit(btn, first)(conflict);
assert.deepEqual(first.revision,old);
assert.equal(dialog.children[1].textContent,'ASIN: OLD → NEW');
dialog.children.at(-1).onclick();
assert.equal(input.value,'B0ABC12345');
const second = {};
abBookEdit(btn, second)(conflict);
assert.deepEqual(second.revision,current);
focused.onclick();
assert.equal(input.value,'NEW');
""", "abBookEdit", "abBookBaseline")


class BookSaves(LiveServerCase):
    def test_revision_and_legacy_saves(self):
        path = "Book"
        self.state.save(UnitState(path=path, status="review", asin="B005EHN61O"))
        status, fragment = self.request("/api/detail?path=Book", raw=True)
        self.assertEqual(status, 200)
        attr = re.search(r'data-revision="([^"]+)"', fragment.decode())[1]
        revision = json.loads(html.unescape(attr))
        save = {"path": path, "action": "set_meta", "fields": {"narrator": "Alice"}}
        self.assertEqual(self.post(save)[0], 200)
        for request in [save, {"action": "unlock", "path": path, "field": "narrator"},
                        {"action": "set_asin", "path": path, "asin": "B005EHN62O"}]:
            status, conflict = self.post(dict(request, revision=revision))
            self.assertEqual(status, 409)
            self.assertIn({"field": "narrator", "old": "", "new": "Alice"}, conflict["changes"])
        self.assertFalse(self.state.get_asin_override(path))
        save["fields"]["narrator"] = "Bob"
        status, result = self.post(dict(save, revision=conflict["revision"]))
        self.assertEqual(status, 200)
        self.assertEqual(result["revision"]["narrator"], "Bob")
        status, result = self.post({"path": path, "action": "unlock", "field": "narrator",
                                    "revision": result["revision"]})
        self.assertEqual(status, 200)
        self.assertEqual(result["revision"]["narrator"], "")


class EditionSaves(QueueDepthCase):
    def test_immediate_and_queued_pins(self):
        for index in range(2):
            name = self.BOOKS[index]
            path = "Author/" + name
            original = web.current_book_revision(self.state, path)
            status, result = self.act(name, "set_asin", asin="B005EHN61O", revision=original)
            self.assertEqual(status, 200, result)
            self.assertEqual(bool(result.get("queued")), bool(index))
            self.assertEqual(result["revision"]["asin"], "B005EHN61O")
            status, conflict = self.act(name, "set_asin", asin="B005EHN62O", revision=original)
            self.assertEqual(status, 409)
            self.assertIn({"field": "asin", "old": "", "new": "B005EHN61O"}, conflict["changes"])
        status, _ = self.act(name, "unlock", field="asin", revision=result["revision"])
        self.assertEqual(status, 200)
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.started) == 2))
        self.assertFalse(self.state.get_asin_override(path))
