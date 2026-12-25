"""2026-12-24-support-7: an Audiobookshelf address never carries a login or a query token onto a page.

ABS_URL was read from the environment unchecked, so ``http://user:password@host`` reached the Settings
HTML verbatim, and a failed Test echoed the typed address - login and ``?token=`` included - back in
"Could not reach ...". The environment, a saved value and the Test box now pass one check (a host, no
login, query or fragment) and no message repeats a rejected value.
"""

import os
import unittest
from unittest import mock

from audiobind import absscan, config, web

CANARY = "hunter2-CANARY-9876"
WITH_LOGIN = f"http://admin:{CANARY}@abs.local:13378"
WITH_QUERY = f"http://abs.local:13378/?token={CANARY}"
WITH_FRAGMENT = f"http://abs.local:13378/#{CANARY}"
BAD = (WITH_LOGIN, WITH_QUERY, WITH_FRAGMENT, f"http://:{CANARY}@abs.local:13378")


class _State:
    def __init__(self, stored):
        self.stored = stored

    def get_meta_many(self, keys):
        return {key: self.stored[key] for key in keys if key in self.stored}


class AbsUrlCase(unittest.TestCase):
    def setUp(self):
        self.env = (config.CONFIG.abs_url, config.CONFIG.abs_token)
        config.CONFIG.abs_url = ""
        config.CONFIG.abs_token = ""
        config._EFFECTIVE.clear()

    def tearDown(self):
        config.CONFIG.abs_url, config.CONFIG.abs_token = self.env
        config._EFFECTIVE.clear()


class EnvironmentTests(AbsUrlCase):
    def test_env_url_with_a_login_query_or_fragment_is_not_used(self):
        for raw in BAD:
            with self.subTest(raw=raw), mock.patch.dict(os.environ, {"ABS_URL": raw}):
                cfg = config.Config.from_env()
                self.assertEqual(cfg.abs_url, "")
                lines = [line for line in config.rejected_env_lines(cfg) if line.startswith("ABS_URL")]
                self.assertEqual(len(lines), 1, lines)
                self.assertNotIn(CANARY, lines[0])

    def test_a_plain_env_url_is_kept(self):
        with mock.patch.dict(os.environ, {"ABS_URL": "http://192.168.1.10:13378/"}):
            cfg = config.Config.from_env()
        self.assertEqual(cfg.abs_url, "http://192.168.1.10:13378")
        self.assertFalse([line for line in config.rejected_env_lines(cfg) if line.startswith("ABS_URL")])

    def test_settings_page_never_shows_an_env_login(self):
        with mock.patch.dict(os.environ, {"ABS_URL": WITH_LOGIN}):
            config.CONFIG.abs_url = config.Config.from_env().abs_url
        html = web._watch_text("abs_url", "Audiobookshelf address", "http://172.17.0.1:13378")
        self.assertNotIn(CANARY, html)
        self.assertNotIn("admin:", html)


class SavedTests(AbsUrlCase):
    def test_a_saved_query_token_is_not_used_or_shown(self):
        for raw in (WITH_QUERY, WITH_FRAGMENT):
            with self.subTest(raw=raw):
                config.set_effective(_State({"setting_abs_url": raw}))
                self.assertEqual(config.setting_effective("abs_url"), "")
                self.assertEqual(absscan._saved()[0], "")
                html = web._watch_text("abs_url", "Audiobookshelf address")
                self.assertNotIn(CANARY, html)

    def test_a_saved_login_is_stripped(self):
        config.set_effective(_State({"setting_abs_url": WITH_LOGIN}))
        self.assertEqual(config.setting_effective("abs_url"), "http://abs.local:13378")

    def test_a_plain_saved_address_is_kept(self):
        config.set_effective(_State({"setting_abs_url": "https://abs.example/abs"}))
        self.assertEqual(config.setting_effective("abs_url"), "https://abs.example/abs")

    def test_save_refuses_it_without_echoing(self):
        check = config.WATCHER_TEXT_CHECKS["abs_url"][1]
        for raw in BAD:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError) as caught:
                    check(raw)
                self.assertNotIn(CANARY, str(caught.exception))
        self.assertEqual(check("http://abs.local:13378/"), "http://abs.local:13378")


class TestButtonTests(AbsUrlCase):
    def test_a_typed_login_or_query_is_refused_before_anything_is_sent(self):
        opener = mock.Mock(side_effect=AssertionError("nothing may be sent"))
        for raw in BAD:
            with self.subTest(raw=raw), mock.patch.object(absscan._opener, "open", opener):
                works, message = absscan.check(raw, "tok")
                self.assertFalse(works)
                self.assertNotIn(CANARY, message)
                self.assertIn("Audiobookshelf URL", message)
        opener.assert_not_called()

    def test_an_unreachable_plain_address_is_named(self):
        def down(request, timeout=None):
            raise absscan.urllib.error.URLError("refused")

        with mock.patch.object(absscan._opener, "open", side_effect=down):
            works, message = absscan.check("http://abs.local:13378/", "tok")
        self.assertFalse(works)
        self.assertIn("Could not reach http://abs.local:13378.", message)


if __name__ == "__main__":
    unittest.main()
