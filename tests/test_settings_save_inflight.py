"""2026-12-17-ux-4: a save acknowledges the submitted values, even if the fields changed meanwhile."""

import json
import shutil
import subprocess
import unittest

from audiobind import web

try:
    from test_manual_outcome import function_source
except ImportError:
    from tests.test_manual_outcome import function_source


HARNESS = """
const assert = require('node:assert/strict');
const requests = [], timers = [];
let reloads = 0;
const fb = {};
const document = {
  getElementById: () => fb,
  querySelectorAll: selector => selector === '[data-setting]' ? [wrap] : []
};
const location = {reload: () => reloads++};
function setTimeout(fn, delay) { timers.push({fn, delay}); }
function abUnitShow() {}
function fetch(url, init) {
  return new Promise(resolve => requests.push({body: JSON.parse(init.body), resolve}));
}
function reply(request, clamped = {}, ok = true) {
  request.resolve({ok, json: () => Promise.resolve({custom: [], clamped})});
}
const scenario = %s;
const {key, type, initial, submitted, secret, reload, clear} = scenario;
const control = {tagName: type === 'select' ? 'SELECT' : 'INPUT', type, value: submitted,
                 dataset: {initial}};
const box = {checked: !!clear};
const wrap = {dataset: {setting: key}, querySelector: sel => sel === 'input[data-clear]' ? box : control,
              hasAttribute: name => name === 'data-secret' ? !!secret : name === 'data-reload' && !!reload};
%s
(async () => {
  const pending = abSaveSettings();
  if (clear) assert.deepEqual(requests[0].body, {settings: {}, clear: [key]});
  else assert.deepEqual(requests[0].body, {settings: {[key]: scenario.sent}, clear: []});
  if (scenario.edited !== undefined) control.value = scenario.edited;
  reply(requests[0], scenario.clamped, !scenario.refused);
  assert.equal(await pending, !scenario.refused);
  assert.equal(control.value, scenario.value);
  assert.equal(control.dataset.initial, scenario.baseline);
  assert.equal(abSettingsDirty(), scenario.dirty);
  if (!scenario.refused) assert.equal(fb.textContent.includes('unsaved changes remain'), scenario.dirty);
  if (scenario.afterReply !== undefined) control.value = scenario.afterReply;
  timers.filter(timer => timer.delay === 700).forEach(timer => timer.fn());
  assert.equal(reloads, scenario.reloads || 0);
  if (scenario.next !== undefined) {
    const next = abSaveSettings();
    assert.equal(requests.length, 2);
    assert.deepEqual(requests[1].body, {settings: {[key]: scenario.next}, clear: []});
    reply(requests[1]);
    assert.equal(await next, true);
    assert.equal(abSettingsDirty(), false);
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
"""


class SettingsSaveInFlight(unittest.TestCase):
    def run_scenario(self, **scenario):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        source = "\n".join(function_source(web.SETTINGS_SCRIPT, name) for name in
                           ("abSettingControl", "abSettingValue", "abSaveSettings", "abSettingsDirty"))
        proc = subprocess.run([node, "-"], input=HARNESS % (json.dumps(scenario), source),
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_later_selection_is_dirty_and_is_sent_on_the_next_save(self):
        self.run_scenario(key="output_format", type="select", initial="M4B", submitted="MP3",
                          sent="MP3", edited="M4B + MP3", value="M4B + MP3", baseline="MP3",
                          dirty=True, next="M4B + MP3")

    def test_clamp_records_the_server_value_without_overwriting_a_later_edit(self):
        self.run_scenario(key="manual_workers", type="number", initial="2", submitted="99", sent=99,
                          edited="4", clamped={"manual_workers": {"saved": 6, "message": "clamped"}},
                          value="4", baseline="6", dirty=True, next=4)

    def test_clamp_still_updates_an_unchanged_field(self):
        self.run_scenario(key="manual_workers", type="number", initial="2", submitted="99", sent=99,
                          clamped={"manual_workers": {"saved": 6, "message": "clamped"}},
                          value="6", baseline="6", dirty=False)

    def test_numeric_value_is_acknowledged_as_sent(self):
        self.run_scenario(key="manual_workers", type="number", initial="2", submitted="03", sent=3,
                          value="3", baseline="3", dirty=False)

    def test_later_secret_is_kept_and_the_saved_secret_is_not_the_baseline(self):
        self.run_scenario(key="qbit_pass", type="password", secret=True, reload=True, initial="",
                          submitted="first", sent="first", edited="second", value="second", baseline="",
                          dirty=True, next="second")

    def test_unchanged_secret_is_cleared_and_reloads(self):
        self.run_scenario(key="qbit_pass", type="password", secret=True, reload=True, initial="",
                          submitted="first", sent="first", value="", baseline="", dirty=False, reloads=1)

    def test_edit_after_acknowledgement_prevents_the_delayed_reload(self):
        self.run_scenario(key="tracker_url", type="text", reload=True, initial="https://old.example",
                          submitted="https://first.example", sent="https://first.example",
                          value="https://first.example", baseline="https://first.example", dirty=False,
                          afterReply="https://second.example", next="https://second.example")

    def test_later_edit_after_a_clear_is_sent_on_the_next_save(self):
        self.run_scenario(key="qbit_pass", type="password", secret=True, reload=True, clear=True,
                          initial="", submitted="", edited="new", value="new", baseline="", dirty=True,
                          next="new")

    def test_failed_save_keeps_the_prior_baseline(self):
        self.run_scenario(key="output_format", type="select", initial="M4B", submitted="MP3",
                          sent="MP3", edited="M4B + MP3", value="M4B + MP3", baseline="M4B",
                          dirty=True, refused=True, next="M4B + MP3")
