import shutil
import subprocess
import unittest

from audiobind import web
from tests.test_manual_outcome import function_source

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
