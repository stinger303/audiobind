"""2026-12-19-web-10: an edit made while a save is pending is never marked as saved.

The Settings page's own Save is covered by tests/test_settings_save_inflight.py (2026-12-17-ux-4). These are
the two other paths that write data-initial from a reply: the setup guide's step-4 tracker save and Settings'
Reset to environment defaults.
"""

import json
import shutil
import subprocess
import unittest

from audiobind import web

try:
    from test_manual_outcome import function_source
except ImportError:
    from tests.test_manual_outcome import function_source


TRACKER_HARNESS = """
const assert = require('node:assert/strict');
const requests = [];
function abFetchTimed(url, payload) {
  return new Promise(resolve => requests.push({url, payload, resolve}));
}
function abHttpProblem() { return 'refused'; }
const scenario = %s;
const boxes = scenario.boxes.map(b => ({
  value: b.value, dataset: {key: b.key, initial: b.initial},
  hasAttribute: name => name === 'data-secret' && !!b.secret,
}));
const clearBox = {checked: false};
const document = {
  querySelectorAll: () => boxes,
  getElementById: id => id === 'ab-wiz-tclear' ? clearBox : null,
};
%s
function dirty() {
  return boxes.filter(el => el.hasAttribute('data-secret') ? el.value !== ''
                                                           : el.value.trim() !== el.dataset.initial)
              .map(el => el.dataset.key);
}
(async () => {
  const fb = {};
  const pending = abWizTrackerSave(fb);
  assert.equal(requests.length, 1);
  assert.deepEqual(requests[0].payload, {settings: scenario.sent, clear: []});
  (scenario.edits || []).forEach(([i, v]) => { boxes[i].value = v; });
  const ok = !scenario.refused;
  requests[0].resolve({ok, status: ok ? 200 : 400, body: {ok}});
  assert.equal(await pending, !scenario.refused);
  assert.deepEqual(boxes.map(b => b.value), scenario.values);
  assert.deepEqual(boxes.map(b => b.dataset.initial), scenario.baselines);
  assert.deepEqual(dirty(), scenario.dirty);
  if (scenario.next !== undefined) {
    const again = abWizTrackerSave(fb);
    assert.equal(requests.length, 2);
    assert.deepEqual(requests[1].payload, {settings: scenario.next, clear: []});
    requests[1].resolve({ok: true, status: 200, body: {ok: true}});
    assert.equal(await again, true);
    assert.deepEqual(dirty(), []);
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
"""


RESET_HARNESS = """
const assert = require('node:assert/strict');
const requests = [], timers = [];
const scenario = %s;
const fb = {};
const controls = scenario.controls.map(c => ({tagName: 'INPUT', type: c.type || 'text', value: c.value,
                                               dataset: {initial: c.initial}}));
const wraps = scenario.controls.map((c, i) => ({
  dataset: {setting: c.key},
  querySelector: sel => sel === '.ab-custom' ? {hidden: false} : controls[i],
}));
const document = {
  getElementById: () => fb,
  querySelectorAll: sel => sel === '[data-setting]' ? wraps : [],
};
function confirm() { return true; }
function setTimeout(fn, delay) { timers.push({fn, delay}); }
function abSyncProfile() {}
function abRangeShow() {}
function abUnitShow() {}
function fetch(url, init) {
  return new Promise(resolve => requests.push({body: JSON.parse(init.body), resolve}));
}
%s
(async () => {
  abResetSettings();
  assert.equal(requests.length, 1);
  assert.deepEqual(requests[0].body, {reset: true});
  (scenario.edits || []).forEach(([i, v]) => { controls[i].value = v; });
  requests[0].resolve({json: () => Promise.resolve({ok: true, env_defaults: scenario.env})});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(fb.textContent, 'reset to environment defaults' +
                               (scenario.dirty ? ' - unsaved changes remain' : ''));
  assert.deepEqual(controls.map(c => c.value), scenario.values);
  assert.deepEqual(controls.map(c => c.dataset.initial), scenario.baselines);
  assert.equal(abSettingsDirty(), scenario.dirty);
})().catch(err => { console.error(err); process.exitCode = 1; });
"""


def run_node(test: unittest.TestCase, program: str) -> None:
    node = shutil.which("node")
    test.assertIsNotNone(node, "node is required to run the page-script tests")
    proc = subprocess.run([node, "-"], input=program, capture_output=True, text=True, timeout=30)
    test.assertEqual(proc.returncode, 0, proc.stderr)


class WizardTrackerSaveInFlight(unittest.TestCase):
    def run_scenario(self, **scenario):
        source = function_source(web.WIZARD_SCRIPT, "abWizTrackerSave")
        run_node(self, TRACKER_HARNESS % (json.dumps(scenario), source))

    def test_box_changed_while_saving_stays_unsaved_and_is_sent_next(self):
        self.run_scenario(
            boxes=[{"key": "tracker_url", "value": "https://first.example",
                    "initial": "https://old.example"}],
            sent={"tracker_url": "https://first.example"},
            edits=[[0, "https://second.example"]],
            values=["https://second.example"], baselines=["https://first.example"],
            dirty=["tracker_url"], next={"tracker_url": "https://second.example"})

    def test_box_not_sent_but_edited_while_saving_is_not_marked_saved(self):
        self.run_scenario(
            boxes=[{"key": "tracker_url", "value": "https://new.example", "initial": "https://old.example"},
                   {"key": "tracker_search_path", "value": "/api/search", "initial": "/api/search"}],
            sent={"tracker_url": "https://new.example"},
            edits=[[1, "/api/v2/search"]],
            values=["https://new.example", "/api/v2/search"],
            baselines=["https://new.example", "/api/search"],
            dirty=["tracker_search_path"], next={"tracker_search_path": "/api/v2/search"})

    def test_saved_value_is_the_trimmed_one_that_was_sent(self):
        self.run_scenario(
            boxes=[{"key": "tracker_url", "value": " https://new.example ",
                    "initial": "https://old.example"}],
            sent={"tracker_url": "https://new.example"},
            values=[" https://new.example "], baselines=["https://new.example"], dirty=[])

    def test_session_typed_while_saving_is_kept_for_the_next_save(self):
        self.run_scenario(
            boxes=[{"key": "tracker_session", "value": "first", "initial": "", "secret": True}],
            sent={"tracker_session": "first"},
            edits=[[0, "second"]],
            values=["second"], baselines=[""], dirty=["tracker_session"],
            next={"tracker_session": "second"})

    def test_session_unchanged_while_saving_is_emptied(self):
        self.run_scenario(
            boxes=[{"key": "tracker_session", "value": "first", "initial": "", "secret": True}],
            sent={"tracker_session": "first"},
            values=[""], baselines=[""], dirty=[])

    def test_refused_save_keeps_the_old_baseline(self):
        self.run_scenario(
            boxes=[{"key": "tracker_url", "value": "https://first.example",
                    "initial": "https://old.example"}],
            sent={"tracker_url": "https://first.example"},
            edits=[[0, "https://second.example"]], refused=True,
            values=["https://second.example"], baselines=["https://old.example"], dirty=["tracker_url"])


class ResetSettingsInFlight(unittest.TestCase):
    def run_scenario(self, **scenario):
        source = "\n".join(function_source(web.SETTINGS_SCRIPT, name) for name in
                           ("abSettingControl", "abResetSettings", "abSettingsDirty"))
        run_node(self, RESET_HARNESS % (json.dumps(scenario), source))

    def test_unedited_box_shows_the_environment_value(self):
        self.run_scenario(
            controls=[{"key": "manual_workers", "type": "number", "value": "4", "initial": "4"}],
            env={"manual_workers": 2}, values=["2"], baselines=["2"], dirty=False)

    def test_box_edited_while_resetting_keeps_the_edit_against_the_new_baseline(self):
        self.run_scenario(
            controls=[{"key": "manual_workers", "type": "number", "value": "4", "initial": "4"},
                      {"key": "scan_interval", "type": "number", "value": "30", "initial": "30"}],
            env={"manual_workers": 2, "scan_interval": 60},
            edits=[[0, "5"]],
            values=["5", "60"], baselines=["2", "60"], dirty=True)


if __name__ == "__main__":
    unittest.main()
