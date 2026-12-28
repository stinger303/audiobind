"""2026-12-26-web-10: a long synopsis that arrives while Overview is hidden still gets Show more.

A review or held book opens on Match. The synopsis request answers while the Overview panel is
hidden, so both heights read 0 and Show more stayed hidden after the switch to Overview. The page
now measures again when the panel is shown and whenever the synopsis body's layout changes.
"""

import json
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

# A fake layout: an element inside a hidden panel has no box, so both heights are 0. Otherwise the
# clamped body is CLIENT tall and its content is `content` tall.
HARNESS = """
const CLIENT = 184;
const panels = {};
class Panel {
  constructor(id) { this.id = id; this.hidden = true; this.syn = null; panels[id] = this; }
  querySelector(sel) { return sel === '.ab-bw-syn' ? this.syn : null; }
}
class Tab {
  constructor(name, panel) { this.dataset = {tab: name}; this.panel = panel; this.attrs = {}; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return k === 'aria-controls' ? this.panel.id : this.attrs[k]; }
  focus() {}
}
const overview = new Panel('ov');
const match = new Panel('ma');
const body = {
  content: 0, panel: overview, classes: new Set(['ab-clamped']),
  classList: {contains: c => body.classes.has(c)},
  get clientHeight() { return this.panel.hidden ? 0 : Math.min(this.content, CLIENT); },
  get scrollHeight() { return this.panel.hidden ? 0 : this.content; },
};
const more = {hidden: true};
const box = {querySelector: sel => ({'.ab-bw-syn-body': body, '.ab-syn-more': more})[sel] || null};
overview.syn = box;
const tabs = [new Tab('overview', overview), new Tab('match', match)];
const section = {querySelectorAll: () => tabs};
const document = {getElementById: id => panels[id] || null};
const observed = [];
const WATCH = process.argv[2] === 'observer';
if (WATCH) {
  global.ResizeObserver = class {
    constructor(cb) { this.cb = cb; }
    observe(el) { observed.push([el, this.cb]); }
  };
}
%s
%s
const out = {};
abBookTab(section, 'match', false);                 // a held book opens on Match
body.content = 600;                                 // ... and its long synopsis arrives
abSynMoreState(box);
out.while_hidden = more.hidden;
abBookTab(section, 'overview', true);               // the user switches to Overview
out.after_switch = more.hidden;
if (WATCH) {
  out.observes_body = observed.length === 1 && observed[0][0] === body;
  body.content = 120;                               // the window widens: the text now fits
  observed.forEach(([, cb]) => cb());
  out.after_widen = more.hidden;
  body.content = 400;                               // and narrows again
  observed.forEach(([, cb]) => cb());
  out.after_narrow = more.hidden;
  abSynMoreState(box);
  out.observers = observed.length;                  // one observer per synopsis, not one per call
}
console.log(JSON.stringify(out));
"""


class SynopsisMeasuredWhenShown(unittest.TestCase):
    def run_page(self, mode: str) -> dict:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        script = HARNESS % (function_source(web.SCRIPT, "abSynMoreState"),
                            function_source(web.SCRIPT, "abBookTab"))
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "synopsis_measure.js"
            js.write_text(script, encoding="utf-8")
            done = subprocess.run([node, str(js), mode], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_show_more_appears_when_overview_is_shown(self):
        # no ResizeObserver at all: the tab switch alone must measure again
        out = self.run_page("plain")
        self.assertTrue(out["while_hidden"], out)
        self.assertFalse(out["after_switch"], "Show more stayed hidden after switching to Overview")

    def test_layout_changes_measure_again(self):
        out = self.run_page("observer")
        self.assertFalse(out["after_switch"], out)
        self.assertTrue(out["observes_body"], out)
        self.assertTrue(out["after_widen"], "Show more stayed although the text now fits")
        self.assertFalse(out["after_narrow"], "Show more did not come back when the text was clipped again")
        self.assertEqual(out["observers"], 1, out)


if __name__ == "__main__":
    unittest.main()
