"""0.18.0-dev8: library and tracker previews are two independent switches."""

import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from audiobind import daemon, watcher, web

try:
    from settingspage import full_settings
except ImportError:
    from tests.settingspage import full_settings
from audiobind.config import CONFIG
from audiobind.control import CONTROL
from audiobind.state import State

try:
    from live import LiveServerCase
    from test_manual_outcome import function_source
    from test_watcher import TORRENT, FakeQbit, WatcherCase, answer, entry
    from tracker_cfg import SETTINGS
except ImportError:
    from tests.live import LiveServerCase
    from tests.test_manual_outcome import function_source
    from tests.test_watcher import TORRENT, FakeQbit, WatcherCase, answer, entry
    from tests.tracker_cfg import SETTINGS

WATCHER_ON = {**SETTINGS, "tracker_session": "x", "qbit_user": "u", "qbit_pass": "p", "qbit_url": "http://qbit.example:8080"}


class Switches(unittest.TestCase):
    """Saves and restores both CONTROL overrides and both env floors around each test."""

    def setUp(self):
        for attr in ("_dry_run", "_watcher_dry_run"):
            self.addCleanup(setattr, CONTROL, attr, getattr(CONTROL, attr))
            setattr(CONTROL, attr, None)
        for key in ("dry_run", "watch_dry_run"):
            p = mock.patch.object(CONFIG, key, False)
            p.start()
            self.addCleanup(p.stop)


class TestControlIndependence(Switches):
    def test_each_setter_leaves_the_other_alone(self):
        CONTROL.set_dry_run(True)
        self.assertEqual((CONTROL.dry_run, CONTROL.watcher_dry_run), (True, False))
        CONTROL.set_watcher_dry_run(True)
        CONTROL.set_dry_run(False)
        self.assertEqual((CONTROL.dry_run, CONTROL.watcher_dry_run), (False, True))
        CONTROL.set_watcher_dry_run(False)
        self.assertEqual((CONTROL.dry_run, CONTROL.watcher_dry_run), (False, False))

    def test_each_env_floor_feeds_only_its_own_switch(self):
        with mock.patch.object(CONFIG, "watch_dry_run", True):
            self.assertEqual((CONTROL.dry_run, CONTROL.watcher_dry_run), (False, True))
        with mock.patch.object(CONFIG, "dry_run", True):
            self.assertEqual((CONTROL.dry_run, CONTROL.watcher_dry_run), (True, False))

    def test_describe_reports_both(self):
        CONTROL.set_watcher_dry_run(True)
        d = CONTROL.describe()
        self.assertEqual((d["dry_run"], d["watcher_dry_run"]), (False, True))


class TestStartup(Switches):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = State(pathlib.Path(self.tmp.name))
        self.addCleanup(self.state.close)

    def start(self, **env):
        with mock.patch.object(CONFIG, "dry_run", env.get("dry_run", False)), \
                mock.patch.object(CONFIG, "watch_dry_run", env.get("watch", False)), \
                self.assertLogs("audiobind", "INFO") as logs:
            daemon.restore_controls(self.state)
        return (CONTROL.dry_run, CONTROL.watcher_dry_run), "\n".join(logs.output)

    def test_watch_env_true_starts_the_watcher_dry_whatever_was_saved(self):
        self.state.set_meta("watcher_dry_run", False)
        state, log = self.start(watch=True)
        self.assertEqual(state, (False, True))
        self.assertIn("watcher dry run: on (WATCH_DRY_RUN=true in the environment)", log)

    def test_pipeline_env_true_does_not_dry_the_watcher(self):
        self.state.set_meta("watcher_dry_run", False)
        state, log = self.start(dry_run=True)
        self.assertEqual(state, (True, False))
        self.assertIn("dry run: on (DRY_RUN=true in the environment)", log)
        self.assertIn("watcher dry run: off (saved switch)", log)

    def test_both_survive_a_restart_independently(self):
        for pipeline, watch in ((True, False), (False, True), (True, True), (False, False)):
            self.state.set_meta("dry_run", pipeline)
            self.state.set_meta("watcher_dry_run", watch)
            CONTROL._dry_run = CONTROL._watcher_dry_run = None  # a fresh process
            state, log = self.start()
            self.assertEqual(state, (pipeline, watch))
            self.assertIn("watcher dry run: %s (saved switch)" % ("on" if watch else "off"), log)

    def test_nothing_saved_means_off(self):
        state, log = self.start()
        self.assertEqual(state, (False, False))
        self.assertIn("watcher dry run: off (saved switch)", log)

    def test_ui_can_turn_the_watcher_floor_off_afterwards(self):
        self.start(watch=True)
        CONTROL.set_watcher_dry_run(False)
        self.assertFalse(CONTROL.watcher_dry_run)


class TestCycles(WatcherCase):
    def test_watcher_dry_searches_and_never_downloads_with_pipeline_live(self):
        CONTROL.set_dry_run(False)
        CONTROL.set_watcher_dry_run(True)
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")))
        summary = self.cycle()
        self.assertEqual(len(self.transport.calls), 1)
        self.assertFalse(any("download.php" in url for _, url in self.transport.calls))
        self.assertEqual([q for q in FakeQbit.instances if q.logged_in or q.added], [])
        self.assertEqual((summary["would_send"], summary["sent"], summary["watcher_dry_run"]), (1, 0, True))

    def test_watcher_live_downloads_even_with_the_pipeline_dry(self):
        CONTROL.set_dry_run(True)
        CONTROL.set_watcher_dry_run(False)
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        summary = self.cycle()
        self.assertEqual(sum("download.php" in url for _, url in self.transport.calls), 1)
        self.assertEqual((summary["sent"], summary["watcher_dry_run"]), (1, False))
        self.assertEqual(self.row()["status"], "downloading")

    def test_status_reads_the_watcher_switch(self):
        CONTROL.set_dry_run(True)
        self.assertFalse(self.w.status(self.state)["watcher_dry_run"])
        CONTROL.set_dry_run(False)
        CONTROL.set_watcher_dry_run(True)
        self.assertTrue(self.w.status(self.state)["watcher_dry_run"])


class TestControlApiAndPages(LiveServerCase):
    def setUp(self):
        super().setUp()
        for attr in ("_dry_run", "_watcher_dry_run"):
            self.addCleanup(setattr, CONTROL, attr, getattr(CONTROL, attr))
            setattr(CONTROL, attr, None)
        patches = [mock.patch.object(CONFIG, "dry_run", False), mock.patch.object(CONFIG, "watch_dry_run", False)]
        patches += [mock.patch.object(CONFIG, k, v) for k, v in WATCHER_ON.items()]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        watcher.WATCHER._paused = None
        self.addCleanup(setattr, watcher.WATCHER, "_paused", None)

    def control(self, action, value):
        status, body = self.request("/api/control", {"action": action, "value": value})
        self.assertEqual(status, 200, body)

    def metas(self):
        return self.state.get_meta("dry_run"), self.state.get_meta("watcher_dry_run")

    def test_api_toggles_are_independent_in_both_directions(self):
        self.control("dry_run", True)
        self.assertEqual((CONTROL.dry_run, CONTROL.watcher_dry_run), (True, False))
        self.assertEqual(self.metas(), (True, None))
        self.control("watcher_dry_run", True)
        self.assertEqual((CONTROL.dry_run, CONTROL.watcher_dry_run), (True, True))
        self.control("dry_run", False)
        self.assertEqual((CONTROL.dry_run, CONTROL.watcher_dry_run), (False, True))
        self.assertEqual(self.metas(), (False, True))
        self.control("watcher_dry_run", False)
        self.control("dry_run", True)
        self.assertEqual((CONTROL.dry_run, CONTROL.watcher_dry_run), (True, False))
        self.assertEqual(self.metas(), (True, False))

    def test_main_page_button_reflects_only_the_pipeline_switch(self):
        CONTROL.set_watcher_dry_run(True)
        html = web.render(self.state)
        self.assertIn('data-on-click="dry(true)"', html)
        self.assertRegex(html, r'class="btn dry"[^>]*aria-pressed="false"')
        CONTROL.set_watcher_dry_run(False)
        CONTROL.set_dry_run(True)
        html = web.render(self.state)
        self.assertIn('data-on-click="dry(false)"', html)
        self.assertRegex(html, r'class="btn dry on"[^>]*aria-pressed="true"')

    def test_watcher_panel_reflects_only_the_watcher_switch(self):
        CONTROL.set_dry_run(True)
        html = full_settings(self.state)
        self.assertIn('id="ab-watch-dry"', html)
        self.assertIn('data-on-click="abWatcherDry(true)"', html)
        self.assertRegex(html, r'id="ab-watch-dry"[^>]*aria-pressed="false"')
        self.assertIn('id="ab-watch-dry-status" hidden', html)
        CONTROL.set_dry_run(False)
        CONTROL.set_watcher_dry_run(True)
        html = full_settings(self.state)
        self.assertIn('data-on-click="abWatcherDry(false)"', html)
        self.assertIn('class="btn dry on" id="ab-watch-dry"', html)
        self.assertRegex(html, r'id="ab-watch-dry"[^>]*aria-pressed="true"')
        self.assertIn('id="ab-watch-dry-status">', html)
        self.assertIn("without downloading", html)

    def test_panel_toggle_is_usable_in_every_combination(self):
        for pipeline in (False, True):
            for watch in (False, True):
                CONTROL.set_dry_run(pipeline)
                CONTROL.set_watcher_dry_run(watch)
                html = full_settings(self.state)
                self.assertIn('data-on-click="abWatcherDry(%s)"' % ("false" if watch else "true"), html)
                self.assertNotIn('id="ab-watch-dry" disabled', html)

    def test_settings_script_switches_preview_and_reports_the_saved_state(self):
        html = web.render_settings(self.state, "watcher")
        self.assertIn(web.SETTINGS_PAGE_SRC, html)
        click = re.search(r'data-on-click="(abWatcherDry\(true\))"', html).group(1)
        script = web.ASSETS[web.SETTINGS_PAGE_SRC].body.decode()
        self.assertTrue("function abWatcherDry(" in script, "Settings bundle is missing abWatcherDry")
        shared = web.ASSETS[web.NAV_SRC].body.decode()
        helpers = "\n".join(function_source(shared, name) for name in
                            ("abFetchTimed", "abFetchProblem", "abHttpProblem"))
        harness = r"""
const assert = require('node:assert/strict');
const AB_FETCH_TIMEOUT_MS = 20000;
const attrs = {'aria-pressed': 'false', 'data-on-click': INITIAL_CLICK};
const btn = {disabled: false, setAttribute: (k, v) => { attrs[k] = v; },
             classList: {toggle: (k, v) => { btn.on = v; }}, on: false};
const fb = {}, status = {hidden: true}, ready = {hidden: false}, held = {hidden: true};
const document = {getElementById: id => ({'ab-watch-dry': btn, 'ab-watch-fb': fb,
                                          'ab-watch-dry-status': status, 'ab-watch-ready': ready,
                                          'ab-watch-preview-hold': held})[id]};
const calls = [];
let reply = {ok: true, status: 200, body: {ok: true, watcher_dry_run: true}};
globalThis.fetch = (url, init) => {
  calls.push([url, JSON.parse(init.body)]);
  assert.equal(btn.disabled, true);
  if (!reply) return Promise.reject(new Error('offline'));
  return Promise.resolve({...reply, json: () => Promise.resolve(reply.body)});
};
async function click() { await eval(attrs['data-on-click']); assert.equal(btn.disabled, false); }
async function check() {
  await click();
  assert.deepEqual(calls[0], ['/api/control', {action: 'watcher_dry_run', value: true}]);
  assert.equal(attrs['aria-pressed'], 'true');
  assert.equal(btn.on, true);
  assert.equal(status.hidden, false);
  assert.equal(ready.hidden, true);  // 2026-12-25-ux-8: no "Ready." while preview holds downloads
  assert.equal(held.hidden, false);
  assert.equal(fb.className, 'ab-fb ab-good');
  assert.match(fb.textContent, /preview is on/i);
  reply.body.watcher_dry_run = false;
  await click();
  assert.deepEqual(calls[1], ['/api/control', {action: 'watcher_dry_run', value: false}]);
  assert.equal(attrs['aria-pressed'], 'false');
  assert.equal(btn.on, false);
  assert.equal(status.hidden, true);
  assert.equal(ready.hidden, false);
  assert.equal(held.hidden, true);
  assert.match(fb.textContent, /preview is off/i);
  reply = {ok: false, status: 503, body: {error: 'save failed'}};
  await click();
  assert.equal(attrs['aria-pressed'], 'false');
  assert.equal(fb.className, 'ab-fb ab-bad');
  assert.equal(fb.textContent, 'save failed');
  reply = null;
  await click();
  assert.equal(attrs['aria-pressed'], 'false');
  assert.equal(fb.className, 'ab-fb ab-bad');
  assert.match(fb.textContent, /Could not reach Audiobind/);
  reply = {ok: true, status: 200, body: {ok: true, watcher_dry_run: false}};
  await click();
  assert.equal(calls[4][1].value, true);
  assert.equal(attrs['aria-pressed'], 'false'); // use the resulting state, not the requested value
  assert.match(fb.textContent, /preview is off/i);
}
check().catch(err => { console.error(err); process.exitCode = 1; });
"""
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        js = "\n".join((helpers, function_source(script, "abWatcherDry"),
                        harness.replace("INITIAL_CLICK", json.dumps(click))))
        result = subprocess.run([node, "-"], input=js, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_api_watcher_and_wishlist_bar_read_the_watcher_switch(self):
        CONTROL.set_dry_run(True)
        _, body = self.request("/api/watcher", headers={})
        self.assertFalse(body["watcher_dry_run"])
        self.assertNotIn("Tracker download preview is on", web.render_discover(self.state, "wishlist"))
        CONTROL.set_dry_run(False)
        CONTROL.set_watcher_dry_run(True)
        _, body = self.request("/api/watcher", headers={})
        self.assertTrue(body["watcher_dry_run"])
        self.assertIn("Tracker download preview is on", web.render_discover(self.state, "wishlist"))

# Pass 2 review build: the Settings page hides the acquisition source (web.ACQUISITION_HIDDEN). These tests
# cover that code, which is kept intact, so they render it the way the one-line restore would.
# tests/test_settings_tiles.py covers the hidden build.
_ACQUISITION_SHOWN = None


def setUpModule():
    global _ACQUISITION_SHOWN
    from unittest import mock as _mock

    from audiobind import web as _web

    _ACQUISITION_SHOWN = _mock.patch.object(_web, "ACQUISITION_HIDDEN", False)
    _ACQUISITION_SHOWN.start()


def tearDownModule():
    _ACQUISITION_SHOWN.stop()


if __name__ == "__main__":
    unittest.main()
