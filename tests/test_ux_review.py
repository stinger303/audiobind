import shutil
import subprocess
import unittest

from audiobind import web
from tests.test_manual_outcome import function_source


class BookSteps(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node runs the page script")
    def test_order_decision_ends_and_focus(self):
        names = ("abListStart", "abStepBar", "abStep", "abCloseBook", "abCompare")
        script = "\n".join(function_source(web.SCRIPT, name) for name in names)
        subprocess.run(["node", "-e", script + """
const assert = require('assert'), window = {AB_PAGES:2}, AB_NUMERIC = {};
const abFilters=()=>({terms:[]}), abRowMatches=()=>true;
const abSort = {column:'title',dir:'asc'}, span = {}, bar = {
 dataset:{list:JSON.stringify({page:1,size:3,groups:[],label:'Review',
 keys:[[],[],[],['d','review','d','d'],['c','review','c','c']]})},
 firstElementChild:{},lastElementChild:{},querySelector:()=>span};
let focused, loaded, abBookReturn, abBookSeq=0;
const win={querySelector:()=>({focus(){}})}, abBookWin=()=>win;
const rows = ['a','hidden','b'].map(path=>({dataset:{path},hidden:path==='hidden',
 closest:()=>true,focus:()=>focused=path}));
const document={getElementById:()=>bar,querySelectorAll:()=>rows,
 body:{contains:()=>true,classList:{remove(){}}}};
function abLoadBook(row){loaded=row.dataset.path}
abListStart(rows[0],win);
assert(bar.firstElementChild.disabled);
assert.equal(span.textContent,'1 of 4 in Review');
rows.shift();
abStep(1); assert.equal(loaded,'b');
abStep(1); assert.equal(loaded,'c');
abStep(1); assert(bar.lastElementChild.disabled);
abStep(1); assert.equal(loaded,'d');
abStep(-1); abStep(-1); abCloseBook(); assert.equal(focused,'b');
"""], check=True)
