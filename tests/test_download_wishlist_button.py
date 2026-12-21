"""The top bar's Download wishlist button (Wishlist and Discover books) and the renamed Settings button.

Both surfaces post the same action to /api/watcher, so these tests hold the label, the four states
(ready, paused, running, no watcher) and the fact that the setup wizard does not grow the shortcut.
Nothing here touches the network: the watcher's status is stubbed.
"""

import json
import shutil
import subprocess
import unittest
from unittest import mock

from audiobind import web

try:
    from test_discover_search import StateCase
except ImportError:
    from tests.test_discover_search import StateCase


def _status(state, **extra):
    """The watcher's own status dict, so the stub carries every field the page reads, with the four
    states this button cares about overridden."""
    base = dict(web.watcher_mod.WATCHER.status(state))
    base.update({"configured": True, "enabled": True, "paused": False, "busy": False})
    base.update(extra)
    return base


class DownloadWishlistButtonTests(StateCase):
    def _render(self, page="discover", **status):
        with mock.patch.object(web.watcher_mod, "configured", return_value=status.pop("configured", True)), \
             mock.patch.object(web.watcher_mod.WATCHER, "status", return_value=_status(self.state, **status)):
            if page == "discover":
                return web.render_discover(self.state)
            return web.render_discover(self.state, tab="wishlist")

    def test_button_sits_in_the_top_bar_of_both_pages(self):
        for page in ("discover", "wishlist"):
            html = self._render(page)
            self.assertEqual(html.count('id="ab-toprun"'), 1, page)
            self.assertIn("Download wishlist", html, page)
            self.assertIn('data-on-click="abCycle(this)"', html, page)
            # it is in the header, not in the page body
            self.assertIn('class="ab-right"><button', html.replace("\n", ""), page)

    def test_title_says_a_cycle_still_obeys_the_caps(self):
        html = self._render("discover")
        self.assertIn("within your download caps and pacing", html)

    def test_disabled_while_paused_and_while_a_cycle_runs(self):
        self.assertIn('id="ab-toprun" data-on-click="abCycle(this)" disabled', self._render("discover", paused=True))
        self.assertIn(">Checking&hellip;</button>", self._render("discover", busy=True))
        self.assertIn('data-cycle-running="1"', self._render("wishlist", busy=True))

    def test_wishlist_shows_the_latest_cycle_result(self):
        html = self._render("wishlist", last_cycle={"at": 1, "searched": 2, "sent": 1, "refused": 1,
                                                    "error": "tracker refused <request>"})
        self.assertIn("Wishlist check stopped: tracker refused &lt;request&gt;", html)
        self.assertIn("2 searched, 1 sent to download client, 0 not found, 1 refused by the tracker", html)

    def test_absent_without_a_configured_watcher(self):
        html = self._render("discover", configured=False)
        self.assertNotIn('id="ab-toprun"', html)
        self.assertNotIn("Download wishlist", html)

    def test_setup_wizard_does_not_get_the_shortcut(self):
        with mock.patch.object(web.watcher_mod, "configured", return_value=True), \
             mock.patch.object(web.watcher_mod.WATCHER, "status", return_value=_status(self.state)):
            html = web.render_wizard(self.state)
        self.assertNotIn('id="ab-toprun"', html)

    def test_the_script_defines_the_handler_and_posts_the_run_action(self):
        self.assertIn("function abCycle(btn)", web.DISCOVER_SCRIPT)
        self.assertIn("'/api/watcher', {action: 'run'}", web.DISCOVER_SCRIPT)


class SettingsButtonRenameTests(StateCase):
    def test_settings_button_says_download_wishlist(self):
        with mock.patch.object(web.watcher_mod, "configured", return_value=True), \
             mock.patch.object(web.watcher_mod.WATCHER, "status", return_value=_status(self.state)):
            html = web.render_watcher_section(self.state)
        self.assertIn("Download wishlist", html)
        self.assertNotIn("Run a cycle now", html)

    def test_no_page_still_says_run_a_cycle_now(self):
        with mock.patch.object(web.watcher_mod, "configured", return_value=True), \
             mock.patch.object(web.watcher_mod.WATCHER, "status", return_value=_status(self.state)):
            for html in (web.render_discover(self.state), web.render_discover(self.state, tab="wishlist")):
                self.assertNotIn("Run a cycle now", html)


class DownloadWishlistFeedbackTests(unittest.TestCase):
    def test_button_waits_for_cycle_and_refreshes_wishlist_with_outcome(self):
        # Exercise the served script with a deterministic timer and HTTP responses.
        harness = """
const timers = [], calls = [], saved = {};
const btn = {textContent: 'Download wishlist', disabled: false, dataset: {}};
const toast = {textContent: '', classList: {add: () => {}, remove: () => {}}};
const running = {busy: true, enabled: true, counts: {wanted: 1}};
const finished = {busy: false, enabled: true, counts: {error: 1}, cycle_message: '1 refused by the tracker'};
const responses = [running, running, finished];
let reloads = 0, editing = false;
const document = {getElementById: id => id === 'ab-toast' ? toast : id === 'ab-watch-bar' ? {} : null,
                  querySelector: () => editing ? {} : null,
                  addEventListener: () => {}};
const window = {addEventListener: () => {}};
const location = {reload: () => { reloads++; }};
const sessionStorage = {setItem: (k, v) => { saved[k] = v; }};
const abPlaceLocked = () => false, abKeepPlace = () => {};
const clearTimeout = () => {};
const setTimeout = (fn, ms) => { if (ms !== 5000) timers.push(fn); };
const fetch = async (url, opts) => {
  calls.push([url, opts && opts.method || 'GET']);
  return {ok: true, json: async () => responses.shift()};
};
const flush = () => new Promise(resolve => setImmediate(resolve));
"""
        scenario = """
(async () => {
  abCycle(btn);
  await flush();
  const started = {disabled: btn.disabled, text: btn.textContent};
  if (timers.length) timers.shift()();
  await flush();
  const stillRunning = {disabled: btn.disabled, text: btn.textContent, reloads};
  editing = true;
  if (timers.length) timers.shift()();
  await flush();
  const whileEditing = reloads;
  editing = false;
  if (timers.length) timers.shift()();
  await flush();
  console.log(JSON.stringify({started, stillRunning, whileEditing, calls, reloads, saved,
                              toast: toast.textContent}));
})();
"""
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        result = subprocess.run([node, "-e", harness + web.DISCOVER_SCRIPT + scenario],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertTrue(out["started"]["disabled"])
        self.assertTrue(out["stillRunning"]["disabled"])
        self.assertEqual(out["stillRunning"]["reloads"], 0)
        self.assertEqual(out["whileEditing"], 0)
        self.assertEqual(out["calls"], [["/api/watcher", "POST"], ["/api/watcher", "GET"],
                                       ["/api/watcher", "GET"]])
        self.assertEqual(out["reloads"], 1)
        finished_message = "1 refused by the tracker"
        self.assertEqual(out["saved"]["abFlash"], finished_message)
        self.assertEqual(out["toast"], finished_message)


if __name__ == "__main__":
    unittest.main()
