"""AUDIT-P7 item 6: Settings sends the panel that was asked for, fetches the others on first switch, keeps
visited panels mounted, keeps ?tab= deep links, and an unmounted field never resets a saved value."""

import json
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from audiobind import web

try:
    from test_manual_outcome import function_source
    from test_settings_tabs import MARKERS, TabsCase, active_panel
except ImportError:
    from tests.test_manual_outcome import function_source
    from tests.test_settings_tabs import MARKERS, TabsCase, active_panel

BUILDERS = {"library": "_library_tab", "watcher": "_watcher_tab", "advanced": "_advanced_tab",
            "account": "_account_tab", "trash": "_trash_section"}


class OnlyTheRequestedPanelIsBuilt(TabsCase):
    def build_counts(self, tab):
        calls = {}
        patchers = []
        for name, attr in BUILDERS.items():
            real = getattr(web, attr)

            def counting(*args, _name=name, _real=real, **kwargs):
                calls[_name] = calls.get(_name, 0) + 1
                return _real(*args, **kwargs)

            patchers.append(mock.patch.object(web, attr, side_effect=counting))
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        page = web.render_settings(self.state, tab)
        return page, calls

    def test_each_tab_builds_one_panel_and_sends_the_rest_empty(self):
        for tab in BUILDERS:
            with self.subTest(tab=tab):
                page, calls = self.build_counts(tab)
                self.assertEqual(calls, {tab: 1}, f"{tab}: built {calls}")
                for other in BUILDERS:
                    if other == tab:
                        continue
                    self.assertIn(
                        f'<div class="ab-tabpanel" id="ab-tab-{other}" data-tab="{other}" data-lazy="1" '
                        'hidden>'
                        "</div>", page)
                    self.assertNotIn(MARKERS[other], page, f"{tab} page carries {other}'s fields")
                self.assertIn(MARKERS[tab], page)

    def test_the_tab_links_stay_plain_links(self):
        page = web.render_settings(self.state, "advanced")
        for tab in BUILDERS:
            self.assertIn(f'href="/settings?tab={tab}"', page)
        self.assertIn('class="chip on" href="/settings?tab=advanced" aria-current="page"', page)

    def test_a_deep_link_opens_the_right_panel_and_an_unknown_one_opens_library(self):
        for tab in BUILDERS:
            page = self.get(f"/settings?tab={tab}")
            self.assertEqual(active_panel(page)[0], tab)
            self.assertIn(MARKERS[tab], page)
        page = self.get("/settings?tab=nonsense")
        self.assertEqual(active_panel(page)[0], "library")
        self.assertEqual(active_panel(self.get("/settings"))[0], "library")

    def test_the_save_bar_stays_hidden_on_the_account_tab(self):
        self.assertIn('<div class="ab-editbar ab-editbar-tight" hidden>', self.get("/settings?tab=account"))
        page = self.get("/settings?tab=watcher")
        self.assertNotIn('<div class="ab-editbar ab-editbar-tight" hidden>', page)


class PanelFragmentRoute(TabsCase):
    def fragment(self, tab):
        req = urllib.request.Request(self.base + "/api/settings-panel?tab=" + tab)
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, response.headers.get("Content-Type"), response.read().decode()

    def test_the_fragment_is_exactly_the_panel_the_page_would_have_carried(self):
        for tab in BUILDERS:
            with self.subTest(tab=tab):
                status, ctype, body = self.fragment(tab)
                self.assertEqual(status, 200)
                self.assertTrue(ctype.startswith("text/html"), ctype)
                page = web.render_settings(self.state, tab)
                self.assertIn(f'data-tab="{tab}">{body}</div>', page)
                self.assertEqual(body, web.render_settings_panel(self.state, tab))
                self.assertIn(MARKERS[tab], body)
                self.assertNotIn("<html", body)

    def test_an_unknown_section_is_a_404_and_a_stranger_is_refused(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.fragment("nonsense")
        self.assertEqual(caught.exception.code, 404)
        caught.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as refused:
            urllib.request.build_opener().open(self.base + "/api/settings-panel?tab=account", timeout=10)
        self.assertEqual(refused.exception.code, 401)
        refused.exception.close()

    def test_a_fragment_carries_no_secret_a_page_would_not(self):
        for tab in BUILDERS:
            _status, _ctype, body = self.fragment(tab)
            for secret in ("TAB-SESSION", "TAB-PASS"):
                self.assertNotIn(secret, body)

    def test_saving_one_field_leaves_every_other_saved_value_alone(self):
        # a save from a page that has only the Library panel mounted posts only what changed there
        before = self.get("/api/state")
        status, body = self.post_settings({"settings": {"output_format": "m4b"}, "clear": []})
        self.assertEqual(status, 200, body)
        after = json.loads(self.get("/api/state"))["settings"]
        saved = json.loads(before)["settings"]
        for key, value in saved.items():
            if key != "output_format":
                self.assertEqual(after[key], value, key)


HARNESS = """
function el(tag) {
  const e = {tag, dataset: {}, attrs: {}, children: [], hidden: false, _text: '', _html: '',
    classList: {contains: c => (e.cls || []).includes(c), toggle() {}},
    setAttribute(k, v) { e.attrs[k] = String(v); if (k === 'data-lazy') e.dataset.lazy = String(v); },
    removeAttribute(k) { delete e.attrs[k]; },
    hasAttribute(k) { return k in e.attrs; },
    appendChild(c) { e.children.push(c); return c; },
    set textContent(v) { e._text = v; e.children = []; }, get textContent() { return e._text; },
    set innerHTML(v) { e._html = v; e.writes = (e.writes || 0) + 1; }, get innerHTML() { return e._html; }};
  return e;
}
function panel(name, lazy) {
  const e = el('div');
  e.cls = ['ab-tabpanel'];
  e.id = 'ab-tab-' + name;
  e.dataset.tab = name;
  if (lazy) { e.attrs['data-lazy'] = '1'; e.hidden = true; }
  else e._html = '<input data-setting=output_format value=typed>';
  return e;
}
const panels = {library: panel('library', false), watcher: panel('watcher', true),
                account: panel('account', true), advanced: panel('advanced', true)};
const document = {
  getElementById: id => Object.values(panels).find(p => p.id === id) || null,
  querySelectorAll: sel => sel === '.ab-tabpanel' ? Object.values(panels) : [],
  querySelector: () => null,
  createElement: el,
  createTextNode: t => ({text: t}),
};
const history = {pushed: []};
history.pushState = (s, t, url) => history.pushed.push(url);
const fetched = [];
let fetchPlan = () => Promise.resolve({ok: true, status: 200, text: () => Promise.resolve('<p>fresh</p>')});
function fetch(url) { fetched.push(url); return fetchPlan(url); }
const mounted = [];
function abNameSettings(root) { mounted.push('name:' + root.dataset.tab); }
function abInitProfile() { mounted.push('profile'); }
function abIndexResume() { mounted.push('index'); }
const tick = () => new Promise(r => setImmediate(r));
%s
"""


class PanelsMountOnFirstSwitch(TabsCase):
    def run_harness(self, body: str) -> dict:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        source = "\n".join(function_source(web.SETTINGS_SCRIPT, name)
                           for name in ("abPanelMounted", "abMountPanel", "abShowTab"))
        prelude = "const abPanelLoads = {};\nlet abHintSeq = 0;\n"
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "panels.js"
            js.write_text(HARNESS % (prelude + source) + "\n(async () => {\n" + body + "\n})();\n",
                          encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_a_panel_is_fetched_once_on_its_first_switch_and_never_again(self):
        out = self.run_harness("""
abShowTab('watcher', true);
await tick();
abShowTab('library', true);
abShowTab('watcher', true);
await tick();
abShowTab('library', true);
console.log(JSON.stringify({fetched, mounted, html: panels.watcher.innerHTML,
  lazy: panels.watcher.hasAttribute('data-lazy'), pushed: history.pushed,
  hidden: Object.fromEntries(Object.entries(panels).map(([k, p]) => [k, p.hidden]))}));
""")
        self.assertEqual(out["fetched"], ["/api/settings-panel?tab=watcher"])
        self.assertEqual(out["html"], "<p>fresh</p>")
        self.assertFalse(out["lazy"])
        self.assertEqual(out["mounted"], ["name:watcher", "profile", "index"])
        self.assertEqual(out["pushed"], ["/settings?tab=watcher", "/settings?tab=library",
                                         "/settings?tab=watcher", "/settings?tab=library"])
        self.assertEqual(out["hidden"],
                         {"library": False, "watcher": True, "account": True, "advanced": True})

    def test_a_visited_panel_keeps_what_was_typed_in_it(self):
        out = self.run_harness("""
abShowTab('library', false);
abShowTab('watcher', false);
await tick();
abShowTab('library', false);
abShowTab('watcher', false);
await tick();
console.log(JSON.stringify({libraryWrites: panels.library.writes || 0, library: panels.library.innerHTML,
                            watcherWrites: panels.watcher.writes}));
""")
        # the library panel (sent with the page) is never rewritten; the watcher panel is written once
        self.assertEqual(out["libraryWrites"], 0)
        self.assertEqual(out["library"], "<input data-setting=output_format value=typed>")
        self.assertEqual(out["watcherWrites"], 1)

    def test_a_double_click_does_not_fetch_twice(self):
        out = self.run_harness("""
abShowTab('advanced', false);
abShowTab('advanced', false);
await tick();
console.log(JSON.stringify({n: fetched.length}));
""")
        self.assertEqual(out["n"], 1)

    def test_a_failed_fetch_says_so_with_a_plain_link_and_the_next_click_asks_again(self):
        out = self.run_harness("""
let calls = 0;
fetchPlan = () => ++calls === 1 ? Promise.reject(new Error('down'))
                                : Promise.resolve({ok: true, status: 200,
                                                   text: () => Promise.resolve('<p>ok</p>')});
abShowTab('account', false);
await tick();
const failed = {text: panels.account.children[0].children.map(c => c.text || c.href || c.textContent),
                lazy: panels.account.hasAttribute('data-lazy'), html: panels.account.innerHTML};
abShowTab('account', false);
await tick();
console.log(JSON.stringify({failed, calls, html: panels.account.innerHTML,
                            lazy: panels.account.hasAttribute('data-lazy')}));
""")
        self.assertTrue(out["failed"]["lazy"], "a failed panel must stay lazy so the next click retries")
        self.assertIn("/settings?tab=account", out["failed"]["text"])
        self.assertEqual(out["calls"], 2)
        self.assertEqual(out["html"], "<p>ok</p>")
        self.assertFalse(out["lazy"])

    def test_a_refusal_is_a_failed_load_not_an_empty_panel(self):
        out = self.run_harness("""
fetchPlan = () => Promise.resolve({ok: false, status: 503, text: () => Promise.resolve('busy')});
abShowTab('watcher', false);
await tick();
console.log(JSON.stringify({lazy: panels.watcher.hasAttribute('data-lazy'), html: panels.watcher.innerHTML}));
""")
        self.assertTrue(out["lazy"])
        self.assertEqual(out["html"], "")


class SaveOnlyPostsMountedChangedFields(TabsCase):
    def test_save_posts_only_fields_on_the_page_that_changed(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        source = "\n".join(function_source(web.SETTINGS_SCRIPT, name) for name in
                           ("abSettingControl", "abSettingValue", "abSaveSettings", "abSettingsDirty"))
        script = """
function wrap(key, value, initial) {
  const control = {tagName: 'INPUT', type: 'text', value, dataset: {initial}};
  return {dataset: {setting: key}, querySelector: sel => sel === 'input[data-clear]' ? null : control,
          hasAttribute: () => false};
}
// only the Library panel is mounted: two fields, one of them edited. Watcher and Advanced fields are
// simply not in the page, so there is nothing for Save to send for them.
const mountedFields = [wrap('output_format', 'mp3', 'm4b'), wrap('nice', '10', '10')];
const document = {getElementById: () => ({}), querySelectorAll: () => mountedFields};
let posted = null;
function fetch(url, init) {
  posted = JSON.parse(init.body);
  return Promise.resolve({ok: true, json: () => Promise.resolve({custom: [], clamped: {}})});
}
const location = {reload() {}};
%s
(async () => {
  await abSaveSettings();
  console.log(JSON.stringify(posted));
})();
""" % source
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "save.js"
            js.write_text(script, encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.strip().splitlines()[-1]),
                         {"settings": {"output_format": "mp3"}, "clear": []})
