"""UX #5 and #6. Exercise the browser handlers with a small, local DOM fixture."""

import json
import subprocess
import unittest
from unittest.mock import patch

from audiobind import web


def run_js(script):
    subprocess.run(["node"], input=script, text=True, check=True, timeout=10)


class SettingsSearch(unittest.TestCase):
    def test_static_index(self):
        with patch.object(web.CONFIG, "tracker_session", "SECRET-VALUE"), \
                patch.object(web.CONFIG, "tracker_url", "PRIVATE-ADDRESS"):
            index = web.settings_index()
        labels = {row["path"].split(" › ")[-1] for row in index}
        self.assertFalse(set(web.SETTING_LABELS.values()) - labels)
        self.assertNotIn("SECRET-VALUE", json.dumps(index))
        self.assertNotIn("PRIVATE-ADDRESS", json.dumps(index))

    def test_find_and_open(self):
        script = web.SETTINGS_SCRIPT
        run_js("const index = " + json.dumps(web.settings_index()) + ";\n" + """
const assert = require('assert');
function element() {
  return {children: [], addEventListener(k,f){this[k]=k==="click"?()=>f({preventDefault(){}}):f},
    appendChild(x){this.children.push(x)},
    replaceChildren(){this.children=[]; this.textContent=''}, scrollIntoView(){}};
}
const box = element(), list = element();
const AB_SETTINGS_INDEX = index;
box.dataset = {watcher:'1'};
const document = {getElementById:id=>id==='ab-find'?box:list, createElement:element, addEventListener(){}};
let url;
const history = {pushState(a,b,c){url=c}};
function abShowTab(){}
function abOpenHash(){}
""" + script[script.index("function abFindMatches"):script.index("function abFindTarget")] + """
abFindSettings();
for (const term of ['backup','egress','bitrate','wedge reserve','ip','cookie']) {
  box.value=term; box.input(); assert(list.children.length && list.children.length<=8);
}
assert.equal(abFindMatches(index,['ip'])[0].key,'expected_egress');
assert.equal(abFindMatches(index,['session'])[0].key,'tracker_session');
assert.equal(abFindMatches(index,['password'])[0].tab,'account');
const first=list.children[0];
assert.equal(first.children.map(x=>x.textContent).join(''), 'Watcher › Session › Tracker cookie');
box.keydown({key:'Enter',preventDefault(){}});
assert.equal(url,'/settings?tab=watcher#ab-find-tracker_cookie_name');
box.value='nothing_here'; box.input();
assert.equal(list.textContent,'No setting matches “nothing_here”. Try: cookie, backup, egress, bitrate.');
""")
