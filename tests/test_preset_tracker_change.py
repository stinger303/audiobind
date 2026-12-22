"""2026-12-19-web-11: applying a tracker preset gets the same tracker-change handling as a Save - the backoff
resets, and the stored session verdict is forgotten when an effective tracker value changed. A preset that is
refused, or that writes nothing, leaves both alone."""

import json
import pathlib
import tempfile
import time
import unittest
from unittest import mock

from audiobind import config, preset, watcher
from audiobind.config import CONFIG

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase
from tests.tracker_cfg import SETTINGS, make_client, tracker_cfg

#: replaces one endpoint the container already holds (tracker_cfg's search path)
NEW_PATH = {"label": "Example tracker", "settings": {"TRACKER_SEARCH_PATH": "/new-search.json"}}
#: every value is the one already in use
SAME = {"label": "Example tracker", "settings": {"TRACKER_URL": SETTINGS["tracker_url"],
                                                 "TRACKER_SEARCH_PATH": SETTINGS["tracker_search_path"]}}


class PresetForgetsObsoleteVerdict(LiveServerCase):
    def setUp(self):
        super().setUp()
        self.cfg = tracker_cfg("container-cookie-value-123456")
        self.cfg.start()
        self.addCleanup(self.cfg.stop)
        self.cfg_dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.cfg_dir, ignore_errors=True))
        hold_dir = mock.patch.object(CONFIG, "state_dir", self.cfg_dir)
        hold_dir.start()
        self.addCleanup(hold_dir.stop)
        config._EFFECTIVE.clear()
        self.client = make_client()
        hold = mock.patch.object(watcher.WATCHER, "_client", self.client)
        hold.start()
        self.addCleanup(hold.stop)
        # a verdict and a backoff that both describe the configuration in place before the preset
        self.state.set_meta(watcher.META_SESSION, {"at": time.time(), "ok": True, "rejected": False})
        self.assertEqual(watcher.session_state(self.state), "signed_in")
        self.client.backoff.fail_fixed(180)
        self.client.backoff.failures = 3
        self.state.set_meta(watcher.META_BACKOFF, {"until": self.client.backoff.until, "failures": 3})

    def put(self, data):
        (self.cfg_dir / preset.PRESET_FILE).write_text(json.dumps(data))

    def apply(self, **payload):
        status, answer = self.request("/api/watcher/preset", payload)
        return status, answer

    def assert_backoff_kept(self):
        self.assertGreater(self.client.backoff.remaining(), 0)
        self.assertEqual(self.client.backoff.failures, 3)
        self.assertGreater(self.state.get_meta(watcher.META_BACKOFF)["until"], 0)

    def test_a_preset_that_changes_an_endpoint_forgets_the_verdict_and_the_backoff(self):
        self.put(NEW_PATH)
        status, answer = self.apply(overwrite=True)
        self.assertEqual(status, 200, answer)
        self.assertEqual(config.setting_effective("tracker_search_path"), "/new-search.json")  # applied
        self.assertEqual(watcher.session_state(self.state), "unknown")
        self.assertIsNone(self.state.get_meta(watcher.META_SESSION))
        self.assertEqual(self.client.backoff.remaining(), 0)
        self.assertEqual(self.client.backoff.failures, 0)
        self.assertEqual(self.state.get_meta(watcher.META_BACKOFF), {"until": 0.0, "failures": 0})

    def test_a_preset_waiting_for_confirm_changes_nothing(self):
        self.put(NEW_PATH)
        status, _answer = self.apply()
        self.assertEqual(status, 409)
        self.assertEqual(config.setting_effective("tracker_search_path"), SETTINGS["tracker_search_path"])
        self.assertEqual(watcher.session_state(self.state), "signed_in")
        self.assert_backoff_kept()

    def test_a_preset_with_only_the_values_in_use_keeps_the_verdict(self):
        self.put(SAME)
        status, answer = self.apply(overwrite=True)
        self.assertEqual(status, 200, answer)
        self.assertEqual((answer["filled"], answer["replaced"]), ([], []))
        self.assertEqual(watcher.session_state(self.state), "signed_in")
        self.assert_backoff_kept()


if __name__ == "__main__":
    unittest.main()
