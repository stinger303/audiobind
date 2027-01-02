import shutil
import subprocess
import unittest
from unittest.mock import patch

from audiobind import catalog, matching, pipeline, web
from audiobind.state import UnitState
from tests.live import LiveServerCase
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


class FailedChecks(LiveServerCase):
    def test_selection_and_strip(self):
        for path, status, tier, asin in [
            ("bad", "failed", "HIGH", "A"), ("none", "held", "NONE", ""),
            ("review", "review", "LOW", ""), ("held", "held", "NONE", ""),
            ("ok", "review", "LOW", "B"), ("done", "converted", "NONE", ""),
            ("ready", "ready", "NONE", ""), ("dismissed", "review", "NONE", ""),
        ]:
            self.state.save(UnitState(path, status, tier, asin))
        self.state.set_asin_override("held", "B000000001")
        self.state.dismiss("dismissed")
        self.state.save(UnitState("note", "review", "LOW", "A", note="Scan failed: offline"))
        self.assertEqual({r["path"] for r in self.state.failed_checks()}, {"bad", "none", "review", "note"})
        self.assertNotIn("Re-check 4 failed matches", web.render(self.state))
        self.state.finish_run(self.state.start_run(), 8, 0, 2, 1)
        self.assertIn("Re-check 4 failed matches", web.render(self.state))

    def test_post_rechecks_only_shown_revisions_without_conversion(self):
        for key in ["one", "two", "three"]:
            (self.lib / key).mkdir()
            (self.lib / key / "track.mp3").write_bytes(b"audio")
            self.state.save(UnitState(key, "review", "NONE"))
        rows = self.state.failed_checks("one") + self.state.failed_checks("two")
        self.state.save(UnitState("two", "review", "NONE", title="Edited"))

        def high(unit, *args, **kwargs):
            product = catalog.Product(asin="B000000001", title="One")
            return pipeline.Audit(unit, confidence="HIGH", action="convert",
                                  match=matching.Match(product=product))

        with (patch.object(pipeline, "audit_unit", side_effect=high) as audit,
              patch.object(pipeline, "effective_auto_tiers", return_value={"HIGH"}),
              patch.object(pipeline, "convert_unit") as convert):
            code, data = self.post({"rows": rows}, "/api/recheck-failed")
        self.assertEqual(code, 200, data)
        self.assertEqual([c.args[0].state_key for c in audit.call_args_list], ["one"])
        convert.assert_not_called()
        self.assertTrue(data["results"][0]["matched"], data)
        self.assertIn("Revision changed", data["results"][1]["reason"])
        self.assertEqual(self.state.get("one").asin, "B000000001")

    @unittest.skipUnless(shutil.which("node"), "Node runs the page script")
    def test_progress_and_summary(self):
        names = ("abFailedProgress", "abFailedSummary")
        script = "\n".join(function_source(web.SCRIPT, name) for name in names)
        subprocess.run(["node", "-e", script + """
const assert = require('assert'), btn = {};
abFailedProgress(btn, 2, 4);
assert.equal(btn.textContent, 'Re-checking 2 of 4…');
assert.equal(abFailedSummary([{matched:true},{matched:false},{matched:false},{reason:'changed'}]),
 'Re-checked 4: 1 now match, 2 still no match, 1 skipped');
"""], check=True)

    def test_revision_moves_during_source_lookup(self):
        self.state.save(UnitState("one", "failed"))
        rows = self.state.failed_checks()

        def changed(key, state):
            state.save(UnitState(key, "converted"))
            return unittest.mock.Mock(state_key=key)

        with (patch.object(web.ingest_mod, "find_any_unit", side_effect=changed),
              patch.object(pipeline, "audit_unit") as audit):
            code, data = self.post({"rows": rows}, "/api/recheck-failed")
        self.assertEqual(code, 200)
        self.assertIn("Revision changed", data["results"][0]["reason"])
        audit.assert_not_called()

    @unittest.skipUnless(shutil.which("node"), "Node runs the page script")
    def test_confirmation_caps_titles_and_posts_only_after_acceptance(self):
        script = "async " + function_source(web.SCRIPT, "abFailed")
        subprocess.run(["node", "-e", script + """
const assert = require('assert'), window = {}, abLibraryPoll = {poll(){}};
const rows = Array.from({length:12}, (_,i)=>({path:'p'+i,title:'title'+i,revision:'1'}));
const btn = {textContent:'Re-check 12 failed matches', dataset:{rows:JSON.stringify(rows)}};
let accept=false, posted;
function confirm(message){
  assert(message.includes('title9') && !message.includes('title10') && message.includes('and 2 more'));
  return accept;
}
function abFailedProgress(){}
function abToast(){}
async function fetch(url, options){
  posted=[url,JSON.parse(options.body)];
  return {ok:false,json:async()=>({error:'busy'})};
}
(async()=>{
  await abFailed(btn); assert(!posted);
  accept=true; await abFailed(btn);
  assert.deepEqual(posted,['/api/recheck-failed',{rows:rows.map(({path,revision})=>({path,revision}))}]);
})().catch(e=>{console.error(e);process.exitCode=1});
"""], check=True)
