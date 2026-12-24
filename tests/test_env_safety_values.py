"""2026-12-24-support-1: a mistyped safety setting stops the start instead of flipping the switch.

Before the fix ``DRY_RUN=treu`` read as False (writes on), ``WATCH_DRY_RUN=ture`` as False (downloads
on) and ``AUTO_CONVERT=of`` as "of", which ``auto_tiers`` mapped to {"HIGH"} (unseen conversion on).
"""

import os
import unittest
from unittest import mock

from audiobind.config import Config

BOOLS = {"DRY_RUN": False, "WATCH_DRY_RUN": False, "WEB_ENABLED": True, "TRUSTED_PROXY": False,
         "TRACKER_VIP": False}
#: also clear the deprecated alias, so TRACKER_VIP is read from the variable each case sets
CLEAR = (*BOOLS, "AUTO_CONVERT", "MAM_VIP")


def load(**env):
    clean = {key: value for key, value in os.environ.items() if key not in CLEAR}
    clean.update(env)
    with mock.patch.dict("os.environ", clean, clear=True):
        return Config.from_env()


ATTR = {"DRY_RUN": "dry_run", "WATCH_DRY_RUN": "watch_dry_run", "WEB_ENABLED": "web_enabled",
        "TRUSTED_PROXY": "trusted_proxy", "TRACKER_VIP": "tracker_vip"}


class TestBooleanSettings(unittest.TestCase):
    def test_a_typo_stops_the_start_and_names_the_variable(self):
        for name in BOOLS:
            for raw in ("treu", "ture", "of", "flase", "2", "enabled", "y"):
                with self.subTest(name=name, raw=raw):
                    with self.assertRaises(RuntimeError) as caught:
                        load(**{name: raw})
                    message = str(caught.exception)
                    self.assertTrue(message.startswith(f"{name} is not valid"), message)
                    self.assertIn(repr(raw), message)
                    for word in ("true", "false", "1/0", "yes/no", "on/off"):
                        self.assertIn(word, message)

    def test_the_accepted_words_still_parse(self):
        for name, default in BOOLS.items():
            for raw, want in (("true", True), ("TRUE", True), (" yes ", True), ("1", True), ("On", True),
                              ("false", False), ("False", False), (" no ", False), ("0", False),
                              ("OFF", False), ("", default), ("  ", default)):
                with self.subTest(name=name, raw=raw):
                    self.assertIs(getattr(load(**{name: raw}), ATTR[name]), want)

    def test_unset_keeps_the_default(self):
        config = load()
        for name, default in BOOLS.items():
            self.assertIs(getattr(config, ATTR[name]), default, name)

    def test_a_typo_in_the_deprecated_alias_names_the_alias(self):
        with self.assertRaises(RuntimeError) as caught:
            load(MAM_VIP="treu")
        self.assertTrue(str(caught.exception).startswith("MAM_VIP is not valid"), str(caught.exception))
        self.assertIs(load(MAM_VIP="yes").tracker_vip, True)


class TestAutoConvert(unittest.TestCase):
    def test_a_typo_stops_the_start(self):
        for raw in ("of", "hihg", "med", "none", "false", "all"):
            with self.subTest(raw=raw):
                with self.assertRaises(RuntimeError) as caught:
                    load(AUTO_CONVERT=raw)
                message = str(caught.exception)
                self.assertTrue(message.startswith("AUTO_CONVERT is not valid"), message)
                self.assertIn(repr(raw), message)
                self.assertIn("high, medium, off", message)

    def test_the_three_modes_parse_in_any_case(self):
        for raw, want, tiers in (("high", "high", {"HIGH"}), ("MEDIUM", "medium", {"HIGH", "MEDIUM"}),
                                 (" Off ", "off", set()), ("", "high", {"HIGH"})):
            with self.subTest(raw=raw):
                config = load(AUTO_CONVERT=raw)
                self.assertEqual(config.auto_convert, want)
                self.assertEqual(config.auto_tiers, tiers)

    def test_unset_is_high(self):
        self.assertEqual(load().auto_convert, "high")


if __name__ == "__main__":
    unittest.main()
