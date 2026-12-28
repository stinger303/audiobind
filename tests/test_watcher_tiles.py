"""Pass 3: Settings > Watcher in tiles. The old single "Tracker and download client setup" card becomes a
short status header, four numbered tiles (1 Tracker, 2 Session, 3 Download client, 4 Watching) and one
unnumbered Optional group, built from the same tile components as Settings > Library. Every field, hint,
source marker, test and guide link is still there; every data-setting key renders exactly once."""

import collections
import re
import unittest
from unittest import mock

from audiobind import overview, web
from audiobind.config import CONFIG

try:
    from test_settings_tiles import SettingsCase, badges, markup, panels
except ImportError:
    from tests.test_settings_tiles import SettingsCase, badges, markup, panels

#: every data-setting key the Watcher tab rendered before pass 3 (snapshot of the configured page), by the
#: tile that now holds it
KEYS_BY_TILE = {
    "tracker": ("tracker_url", "tracker_search_path", "tracker_search_body", "tracker_search_method",
                "tracker_search_encoding", "tracker_search_category", "tracker_download_path",
                "tracker_download_param", "tracker_freeleech_param", "tracker_user_agent", "abt_enabled"),
    "session": ("tracker_cookie_name", "tracker_session"),
    "client": ("download_client", "qbit_url", "qbit_user", "qbit_pass", "qbit_category", "deluge_url",
               "deluge_pass", "transmission_url", "transmission_user", "transmission_pass", "rtorrent_url",
               "rtorrent_user", "rtorrent_pass"),
    "watching": ("vip", "watch_interval", "watch_per_cycle", "watch_max_incomplete", "wedge_per_cycle",
                 "wedge_per_day", "wedge_reserve", "watch_max_unsatisfied"),
    "optional": ("expected_egress", "ip_updater"),
}
ALL_KEYS = sorted(k for keys in KEYS_BY_TILE.values() for k in keys)
#: shown only once the watcher is set up, as before pass 3
SCHEDULE_KEYS = ("watch_interval", "watch_per_cycle", "watch_max_incomplete", "wedge_per_cycle",
                 "wedge_per_day", "wedge_reserve", "watch_max_unsatisfied")

TILE_NAME = re.compile(
    r'<span class="ab-ov-name"><span class="ab-ov-dot" aria-hidden="true"></span>([^<]+?) <')


class WatcherCase(SettingsCase):
    def watcher(self) -> str:
        return panels(self.page("watcher"))["watcher"]

    @staticmethod
    def tile(html: str, key: str) -> str:
        start = html.index(f'id="ab-tile-{key}"')
        return html[start: html.index("</details></li>", start)]

    @staticmethod
    def optional(html: str) -> str:
        start = html.index('id="ab-opt-watcher"')
        return html[start: html.index("</details>", html.index('id="ab-opt-watcher-body"'))]

    def unconfigured(self):
        return mock.patch.object(CONFIG, "tracker_session", "")


class TestOrderAndNumbering(WatcherCase):
    def test_four_numbered_tiles_in_order_then_one_optional_group(self):
        html = self.watcher()
        self.assertEqual(TILE_NAME.findall(html), ["Tracker", "Session", "Download client", "Watching"])
        self.assertEqual(badges(html), [1, 2, 3, 4])
        self.assertEqual(re.findall(r'data-tile="(\w+)"', html), ["tracker", "session", "client", "watching"])
        self.assertEqual(html.count('<details class="ab-ov-opt"'), 1)
        self.assertLess(html.index('data-tile="watching"'), html.index('<details class="ab-ov-opt"'))
        opt = html[html.index('<details class="ab-ov-opt"'):]
        self.assertEqual(badges(opt), [])  # unnumbered
        self.assertNotIn('<details class="ab-ov-opt" open', html)  # collapsed

    def test_same_tile_components_as_the_library_tab(self):
        page = self.page("watcher")
        for tab in ("library", "watcher"):
            html = panels(page)[tab]
            self.assertIn(f'<ol class="ab-ov-tiles" data-tiles="{tab}">', html)
            self.assertIn('<section class="ab-ov ab-ov-settings"', html)
        self.assertEqual(TILE_NAME.findall(panels(page)["library"]),
                         ["Output folder", "Publishing rules", "Scanning", "Audiobookshelf"])

    def test_numbering_unchanged_without_the_tracker(self):
        with self.unconfigured():
            self.assertEqual(badges(self.watcher()), [1, 2, 3, 4])


class TestEverySettingOnce(WatcherCase):
    def test_every_pre_existing_key_renders_exactly_once(self):
        counts = collections.Counter(re.findall(r'data-setting="([^"]+)"', markup(self.watcher())))
        self.assertEqual(sorted(counts), ALL_KEYS)
        self.assertEqual({k for k, n in counts.items() if n != 1}, set())

    def test_each_key_sits_in_its_tile(self):
        html = markup(self.watcher())
        for tile, keys in KEYS_BY_TILE.items():
            box = self.optional(html) if tile == "optional" else self.tile(html, tile)
            found = re.findall(r'data-setting="([^"]+)"', box)
            self.assertEqual(sorted(found), sorted(keys), tile)

    def test_unconfigured_keeps_its_old_key_set(self):
        with self.unconfigured():
            html = markup(self.watcher())
        counts = collections.Counter(re.findall(r'data-setting="([^"]+)"', html))
        self.assertEqual(sorted(counts), sorted(set(ALL_KEYS) - set(SCHEDULE_KEYS)))
        self.assertEqual({k for k, n in counts.items() if n != 1}, set())
        self.assertIn('id="ab-watch-later"', self.tile(html, "watching"))

    def test_every_field_keeps_its_source_marker_and_reset(self):
        html = markup(self.watcher())
        self.assertEqual(html.count('<span class="ab-src">from the container</span>'), len(ALL_KEYS))
        self.state.set_meta("setting_tracker_search_path", "/other.json")
        session = markup(self.watcher())
        tracker = self.tile(session, "tracker")
        self.assertIn('<span class="ab-src ab-src-here">set here</span>', tracker)
        self.assertIn("abResetSetting('tracker_search_path')", tracker)
        self.assertIn(">Reset to container value</button>", tracker)

    def test_no_id_is_used_twice(self):
        for state in ("configured", "unconfigured"):
            with self.subTest(state=state):
                if state == "unconfigured":
                    with self.unconfigured():
                        html = markup(self.watcher())
                else:
                    html = markup(self.watcher())
                ids = collections.Counter(re.findall(r'\bid="([^"]+)"', html))
                self.assertEqual({i for i, n in ids.items() if n > 1}, set())


class TestTestsAndSaves(WatcherCase):
    def test_every_tile_has_its_own_save(self):
        html = markup(self.watcher())
        for key in ("tracker", "session", "client", "watching"):
            box = self.tile(html, key)
            self.assertIn(f'id="ab-tile-{key}-body"', box)
            self.assertIn(f'<button class="btn" type="button" id="ab-tile-{key}-body-save" '
                          f"data-on-click=\"abSaveTile('ab-tile-{key}-body')\">Save</button>", box)
            self.assertIn(f'id="ab-tile-{key}-body-fb"', box)
        self.assertIn("data-on-click=\"abSaveTile('ab-opt-watcher-body')\"", self.optional(html))
        self.assertIn("function abSaveTile(boxId)", web.SETTINGS_SCRIPT)

    def test_each_tile_has_its_own_test(self):
        html = markup(self.watcher())
        tracker, session, client = (self.tile(html, key) for key in ("tracker", "session", "client"))
        self.assertIn("id=\"ab-watch-test-tracker\" data-on-click=\"abWatchTest('tracker')\"", tracker)
        self.assertIn('id="ab-watch-test-query"', tracker)
        self.assertIn('id="ab-test-session" data-on-click="abTestSession()">Test</button>', session)
        self.assertIn("id=\"ab-dc-test\" data-on-click=\"abWatchTest('qbit', 'ab-dc-test-fb')\"", client)
        self.assertIn('id="ab-checkip" data-on-click="abCheckIp()"', self.optional(html))
        self.assertNotIn('id="ab-watch-test-qbit"', html)  # merged into the Download client tile's own test
        for fn in ("function abWatchTest(", "function abTestSession()", "function abCheckIp()"):
            self.assertIn(fn, web.WATCHER_SCRIPT)

    def test_tile_buttons_never_submit_the_form(self):
        page = self.page("watcher")
        form = page.split('<form id="ab-settings-form"')[1].split("</form>")[0]
        for button in re.findall(r"<button[^>]*>", panels(page)["watcher"]):
            if "abSaveTile(" in button or "abWatchTest(" in button or "abTestSession(" in button:
                self.assertIn('type="button"', button)
                self.assertNotIn("ab-save", button)
        self.assertEqual(form.count('class="ab-save"'), 1)


class TestHeaderAndGuide(WatcherCase):
    def test_actions_and_guide_stay_above_the_tiles(self):
        with mock.patch.object(CONFIG, "qbit_url", "http://qb:8080"):
            html = markup(self.watcher())
        first_tile = html.index('id="ab-tile-tracker"')
        for marker in ('id="ab-watch-run"', 'id="ab-watch-dry"', ">View the setup guide</a>"):
            self.assertLess(html.index(marker), first_tile, marker)

    def test_unconfigured_offers_set_up_downloading_and_opens_the_address(self):
        with self.unconfigured():
            html = markup(self.watcher())
        self.assertIn('id="ab-wiz-open"', html)
        self.assertIn(">Set up downloading</a>", html)
        self.assertLess(html.index('id="ab-wiz-open"'), html.index('id="ab-tile-tracker"'))
        # no qBittorrent address: the "Add the qBittorrent address" link lands in an open tile
        self.assertIn('href="#ab-qbit-address"', html)
        client = self.tile(html, "client")
        self.assertIn('id="ab-qbit-address"', client)
        self.assertIn('id="ab-tile-client" data-tile="client" data-status="red"><details open>', html)
        self.assertEqual(html.count("<details open>"), 1)

    def test_status_rows_follow_their_tile(self):
        html = markup(self.watcher())
        self.assertIn("<dt>Tracker</dt>", self.tile(html, "tracker"))
        self.assertIn("<dt>Connection</dt>", self.tile(html, "session"))
        self.assertIn("<dt>qBittorrent</dt>", self.tile(html, "client"))
        for row in ("Schedule", "Download limit", "Last cycle", "Next cycle", "Last error"):
            self.assertIn(f"<dt>{row}</dt>", self.tile(html, "watching"))
        for row in ("Guard", "Address seen"):
            self.assertIn(f"<dt>{row}</dt>", self.optional(html))
        self.assertIn("<code>TRACKER_PROXY</code> and <code>TRACKER_HOME_IP</code>", self.optional(html))
        self.assertIn("Allowed-IP updater</div>", self.optional(html))


class TestStatusAndSubtitles(WatcherCase):
    def test_subtitles_state_the_consequence(self):
        html = markup(self.watcher())  # TRACKER is set, qBittorrent has a login but no address
        self.assertIn('data-tile="tracker" data-status="green"', html)
        self.assertIn("search and download set, so wanted books are looked for", self.tile(html, "tracker"))
        self.assertIn("saved, not used yet, so it is unknown whether the tracker accepts it",
                      self.tile(html, "session"))
        self.assertIn('data-tile="client" data-status="red"', html)
        self.assertIn("not set, so nothing is downloaded", self.tile(html, "client"))
        self.assertIn("off until the download client is set, so nothing is searched",
                      self.tile(html, "watching"))
        for key in ("tracker", "session", "client", "watching"):
            box = self.tile(html, key)
            self.assertRegex(box, r'<span class="ab-ov-word">(Ready|Needs a look|Not set)</span>')
            self.assertIn('<span class="ab-ov-dot" aria-hidden="true"></span>', box)
            sub = re.search(r'<span class="ab-ov-sub">([^<]+)</span>', box).group(1)
            self.assertNotRegex(sub, r"\b[a-z]+_[a-z_]+\b", key)  # never a setting's name

    def test_green_when_everything_is_set(self):
        with mock.patch.object(CONFIG, "qbit_url", "http://qb:8080"), \
                mock.patch.object(web.watcher_mod, "session_state", return_value="signed_in"):
            html = markup(self.watcher())
        for key in ("tracker", "session", "client"):
            self.assertIn(f'data-tile="{key}" data-status="green"', html, key)
        self.assertIn("qBittorrent · qb:8080 · category audiobooks", self.tile(html, "client"))
        self.assertIn("signed in", self.tile(html, "session"))

    def test_unconfigured_is_red(self):
        with self.unconfigured():
            html = markup(self.watcher())
        self.assertIn("cookie value not set, so the tracker will not answer a search",
                      self.tile(html, "session"))
        self.assertIn("off until the tracker and session are set, so nothing is searched",
                      self.tile(html, "watching"))


class TestTileLogic(unittest.TestCase):
    def test_watching_tile_states(self):
        base = {"configured": True, "enabled": True, "interval_min": 30, "max_per_cycle": 1}
        self.assertEqual(overview.watching_tile(base),
                         {"status": "green", "subtitle": "Every 30 min · up to 1 book a cycle"})
        self.assertEqual(overview.watching_tile({**base, "paused": True})["status"], "amber")
        preview = overview.watching_tile({**base, "watcher_dry_run": True})
        self.assertIn("never downloaded", preview["subtitle"])
        guard = {**base, "egress_guard": "blocked", "egress_checked_at": 1.0}
        self.assertIn("stopped by the IP guard", overview.watching_tile(guard)["subtitle"])
        self.assertEqual(overview.watching_tile({**base, "configured": False})["status"], "red")

    def test_watch_hold_is_the_one_rule_for_the_tile_and_the_header(self):
        """2026-12-25-ux-8: pause, then the guard, then preview; a blocked address holds even unchecked."""
        base = {"configured": True, "enabled": True}
        self.assertIsNone(overview.watch_hold(base))
        self.assertEqual(overview.watch_hold({**base, "paused": True, "egress_guard": "blocked"}), "paused")
        both = {**base, "egress_guard": "blocked", "watcher_dry_run": True}
        self.assertEqual(overview.watch_hold(both), "guard")
        self.assertEqual(overview.watch_hold({**base, "egress_guard": "blocked"}), "guard")
        unverified = {**base, "egress_guard": "unknown", "egress_checked_at": 1.0}
        self.assertEqual(overview.watch_hold(unverified), "guard")
        self.assertIsNone(overview.watch_hold({**base, "egress_guard": "unknown"}))
        self.assertEqual(overview.watch_hold({**base, "watcher_dry_run": True}), "preview")
        self.assertEqual(overview.watching_tile({**base, "egress_guard": "blocked"})["status"], "amber")

    def test_client_tile_states(self):
        qbit = {"download_client": "qbittorrent", "qbit_url": "http://qb:8080", "qbit_credentials": False}
        self.assertEqual(overview.client_tile(qbit)["status"], "red")
        self.assertIn("no login", overview.client_tile(qbit)["subtitle"])
        rt = {"download_client": "rtorrent", "client_label": "rTorrent", "client_url": "scgi://rt:5000",
              "qbit_category": "books"}
        self.assertEqual(overview.client_tile(rt),
                         {"status": "green", "subtitle": "rTorrent · rt:5000 · label books"})

    def test_session_rejected_is_amber(self):
        with mock.patch.object(overview, "_set", return_value=True):
            tile = overview.session_tile({"session_state": "rejected"})
        self.assertEqual(tile["status"], "amber")
        self.assertIn("paste a fresh one", tile["subtitle"])

    def test_tracker_backoff_is_amber(self):
        with mock.patch.object(overview, "_set", return_value=True):
            tile = overview.tracker_tile({"tracker_host": "t.example", "backoff_seconds": 90})
        self.assertEqual(tile["status"], "amber")
        self.assertIn("nothing is searched for 90s", tile["subtitle"])


class TestHiddenSource(WatcherCase):
    def test_hidden_build_is_still_the_one_line(self):
        with mock.patch.object(web, "ACQUISITION_HIDDEN", True):
            page = self.page("watcher")
        watcher = panels(page)["watcher"]
        self.assertEqual(watcher.strip(), '<p class="ab-ov-hidden" id="ab-acq-hidden">'
                                          "Acquisition source — hidden in this review build.</p>")
        shown = markup(page)
        for marker in ('id="ab-tile-tracker"', 'id="ab-opt-watcher"', 'data-tiles="watcher"',
                       'data-setting="vip"'):
            self.assertNotIn(marker, shown)


if __name__ == "__main__":
    unittest.main()
