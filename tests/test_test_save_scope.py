"""2026-12-25-ux-6: a Save and test saves its own tile (plus what the test needs, named on the page), never
an edit or a pending Clear on another tile or tab, and its answer keeps the save's note."""

import json
import re
import shutil
import subprocess
import unittest

from audiobind import config, web

try:
    from test_manual_outcome import function_source
except ImportError:
    from tests.test_manual_outcome import function_source


HARNESS = r"""
const assert = require('node:assert/strict');
const requests = [], timers = [];
function setTimeout(fn, delay) { timers.push({fn, delay}); }
const location = {reload: () => { throw new Error('a test save must not reload'); }, href: ''};
function abUnitShow() {}
function abRefreshSessionCard() { return Promise.resolve(); }
function abIndexPoll() {}
function fetch(url, init) {
  return new Promise(resolve => requests.push({url, body: JSON.parse(init.body), resolve}));
}
function answer(request, body) {
  request.resolve({ok: true, status: 200, json: () => Promise.resolve(body)});
}
// key, tile, initial, value, pending Clear: one edit on every tile and tab, so a stray one shows
const FIELDS = [
  ['tracker_url', 'ab-tile-tracker-body', 'https://old.example', 'https://new.example', false],
  ['tracker_cookie_name', 'ab-tile-session-body', 'mam_id', 'mam_id2', false],
  ['tracker_session', 'ab-tile-session-body', '', '', true],
  ['qbit_url', 'ab-tile-client-body', 'http://a:8080', 'http://b:8080', false],
  ['watch_interval', 'ab-tile-watching-body', '60', '90', false],
  ['audio_bitrate', 'ab-tile-publishing-body', '128k', '256k', false],
  ['hardcover_token', 'ab-opt-library-body', '', 'hc-token', false],
  ['hardcover_evidence', 'ab-opt-library-body', 'off', 'on', false],
  ['index_enabled', 'ab-opt-library-body', 'off', 'on', false],
  ['index_url', 'ab-opt-library-body', '', 'https://mirror.example', false],
  ['index_max_age_days', 'ab-opt-library-body', '7', '7', false],
  ['match_threshold', 'ab-opt-library-body', '80', '85', false],
];
const SECRETS = ['tracker_session', 'hardcover_token'];
let wraps, els;
function reset() {
  els = {};
  wraps = FIELDS.map(([key, tile, initial, value, clear]) => {
    const control = {tagName: 'INPUT', type: 'text', value, dataset: {initial}, placeholder: ''};
    const box = {checked: clear};
    return {tile, dataset: {setting: key}, control, box,
            querySelector: sel => sel === 'input[data-clear]' ? box : sel === '.ab-custom' ? null : control,
            hasAttribute: name => name === 'data-secret' && SECRETS.includes(key)};
  });
}
const document = {
  getElementById: id => {
    if (id.endsWith('-detail') || id === 'ab-watch-test-query') return null;
    if (/^ab-(tile|opt)-/.test(id) && !id.endsWith('-fb')) {
      return {querySelectorAll: () => wraps.filter(w => w.tile === id)};
    }
    return els[id] || (els[id] = {id, className: '', textContent: '', disabled: false});
  },
  querySelectorAll: sel => sel === '[data-setting]' ? wraps : [],
};
%s
const flush = () => new Promise(resolve => setImmediate(resolve));
async function press(run, fbId, reply) {
  reset();
  requests.length = 0;
  timers.length = 0;
  run();
  await flush();
  const save = requests[0];
  assert.equal(save.url, '/api/settings');
  answer(save, {custom: [], clamped: {}});
  await flush(); await flush();
  if (reply) {
    assert.equal(requests.length, 2, 'the test request after the save');
    answer(requests[1], reply);
    await flush(); await flush();
  }
  // a quiet save leaves no timer that later wipes the test's answer
  timers.forEach(t => t.fn());
  return {save: save.body, said: document.getElementById(fbId).textContent};
}
(async () => {
  const cases = %s;
  const out = {};
  for (const c of cases) {
    const run = c.kind === 'index' ? () => abIndexUpdate()
                                   : () => abWatchTest(c.target, c.fb, c.url);
    out[c.name] = await press(run, c.fb, c.reply);
  }
  console.log(JSON.stringify(out));
})().catch(err => { console.error(err); process.exitCode = 1; });
"""

CASES = [
    {"name": "client", "target": "qbit", "fb": "ab-dc-test-fb", "url": None,
     "reply": {"ok": True, "message": "Connected - qBittorrent v5.0", "chain": ""}},
    {"name": "tracker", "target": "tracker", "fb": "ab-watch-test-fb", "url": None,
     "reply": {"ok": True, "message": "Found 3 results; first: Dune"}},
    {"name": "hardcover", "target": "hardcover", "fb": "ab-hc-test-fb", "url": "/api/hardcover/test",
     "reply": {"ok": True, "message": "Hardcover answered"}},
    {"name": "index", "kind": "index", "fb": "ab-idx-fb", "reply": None},
]


def _const_source(script: str, name: str) -> str:
    start = script.index(f"const {name} = {{")
    return script[start:script.index("\n};\n", start) + 3]


def run_harness() -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required to run the page-script tests")
    parts = [function_source(web.SETTINGS_SCRIPT, n) for n in
             ("abSettingControl", "abSettingValue", "abSaveSettings", "abSettingsDirty", "abTileKeys")]
    parts += [_const_source(web.WATCHER_SCRIPT, "AB_TEST_SCOPE"),
              function_source(web.WATCHER_SCRIPT, "abShowDetail"),
              function_source(web.WATCHER_SCRIPT, "abWatchTest"),
              function_source(web.LIBRARY_SCRIPT, "abIndexUpdate")]
    proc = subprocess.run([node, "-"], input=HARNESS % ("\n".join(parts), json.dumps(CASES)),
                          capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return json.loads(proc.stdout.strip().splitlines()[-1])


class TestSaveScope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_harness()

    def test_download_client_test_saves_only_its_tile(self):
        # before: audio_bitrate, watch_interval, the tracker fields ... and the pending session-cookie Clear
        self.assertEqual(self.out["client"]["save"], {"settings": {"qbit_url": "http://b:8080"}, "clear": []})

    def test_tracker_test_saves_its_tile_and_the_session_it_sends(self):
        settings = {"tracker_url": "https://new.example", "tracker_cookie_name": "mam_id2"}
        self.assertEqual(self.out["tracker"]["save"], {"settings": settings, "clear": ["tracker_session"]})

    def test_hardcover_test_saves_only_its_two_settings(self):
        settings = {"hardcover_token": "hc-token", "hardcover_evidence": "on"}
        self.assertEqual(self.out["hardcover"]["save"], {"settings": settings, "clear": []})

    def test_update_index_saves_only_the_enhanced_matching_settings(self):
        settings = {"index_enabled": "on", "index_url": "https://mirror.example"}
        self.assertEqual(self.out["index"]["save"], {"settings": settings, "clear": []})

    def test_the_answer_keeps_the_save_note_and_is_not_wiped(self):
        self.assertEqual(self.out["client"]["said"],
                         "Connected - qBittorrent v5.0 (saved - unsaved changes remain)")
        self.assertEqual(self.out["tracker"]["said"],
                         "Found 3 results; first: Dune (saved - unsaved changes remain)")

    def test_the_tracker_extras_are_the_required_settings_on_the_session_tile(self):
        # the extra keys are exactly the required watcher settings that live on the Session tile, not the
        # Tracker tile, so a new required field cannot silently fall out of the test's save
        tracker_tile = web._watch_tracker_fields()
        session_tile = web._watch_session_fields()
        in_tile = set(re.findall(r'data-setting="([a-z_]+)"', tracker_tile))
        on_session = set(re.findall(r'data-setting="([a-z_]+)"', session_tile))
        needed = {attr for _var, attr in config.WATCHER_REQUIRED} - in_tile
        scope = _const_source(web.WATCHER_SCRIPT, "AB_TEST_SCOPE")
        tracker = re.search(r"tracker: \{box: 'ab-tile-tracker-body', extra: \[([^\]]*)\]\}", scope)
        self.assertIsNotNone(tracker)
        self.assertEqual(set(re.findall(r"'([a-z_]+)'", tracker.group(1))), needed)
        self.assertLessEqual(needed, on_session)

    def test_each_scoped_button_names_what_it_saves(self):
        self.assertIn("session cookie name and value from the Session tile", web._watch_test_and_save())
        self.assertIn("changes on other tiles and tabs are not", web._download_client_fields())
        self.assertIn("These two settings are saved", web._hardcover_section())
        self.assertIn("saves these three settings first", web._index_section())


if __name__ == "__main__":
    unittest.main()
