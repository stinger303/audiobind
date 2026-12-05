"""AB-SESSION-PROOF: a passing Test must survive Save, and the card must show it.

Fixtures only: no test here touches the network or a real tracker. Outcomes are written straight into
the state or produced by the watcher's own probe over a fake transport."""

import time
import unittest

from audiobind import watcher

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase
from tests.tracker_cfg import tracker_cfg

CONTAINER = "container-cookie-value-0123456789"
COOKIE_A = "cookie-value-A-0123456789abcdef"
COOKIE_B = "cookie-value-B-fedcba9876543210"


def proof(**extra) -> dict:
    """What a successful request stores (the shape ``TrackerClient.take_outcome`` returns)."""
    return {"at": time.time(), "ok": True, "rejected": False, **extra}


class ProofCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        self.cfg = tracker_cfg(CONTAINER)
        self.cfg.start()

    def tearDown(self):
        self.cfg.stop()
        super().tearDown()

    def post(self, body):
        status, answer = self.request("/api/settings", body)
        self.assertEqual(status, 200, answer)

    def save(self, **settings):
        self.post({"settings": settings})

    def prove(self, **extra):
        self.state.set_meta(watcher.META_SESSION, proof(**extra))
        self.assertEqual(watcher.session_state(self.state), "signed_in")  # the proof is really there first


class SaveKeepsOrForgets(ProofCase):
    """Change 1: a save forgets the verdict only when a tracker setting's effective value changed."""

    def test_a_save_of_the_value_already_in_use_keeps_signed_in(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        self.save(tracker_session=COOKIE_A)
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_a_save_with_a_blank_secret_keeps_signed_in(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        self.save(tracker_session="")  # blank means "keep what is stored"
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_a_save_of_the_container_value_while_it_is_already_in_use_keeps_signed_in(self):
        self.prove()
        self.save(tracker_session=CONTAINER)  # an override equal to the effective value: not a change
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_a_save_that_changes_the_cookie_forgets_it(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        self.save(tracker_session=COOKIE_B)
        self.assertEqual(watcher.session_state(self.state), "unknown")
        self.assertIsNone(self.state.get_meta(watcher.META_SESSION))

    def test_a_save_that_changes_another_tracker_key_forgets_it(self):
        self.prove()
        self.save(tracker_search_category="14")
        self.assertEqual(watcher.session_state(self.state), "unknown")

    def test_a_save_elsewhere_keeps_it(self):
        self.prove()
        self.save(watch_interval=60)
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_reset_to_the_container_value_forgets_it_when_that_changes_the_value(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        self.post({"reset_keys": ["tracker_session"]})
        self.assertEqual(watcher.session_state(self.state), "unknown")

    def test_reset_keeps_it_when_the_value_does_not_change(self):
        self.save(tracker_session=CONTAINER)  # an override that equals the container value
        self.prove()
        self.post({"reset_keys": ["tracker_session"]})
        self.assertIsNone(self.state.get_meta("setting_tracker_session"))  # it really was reset
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_reset_of_a_key_with_no_override_keeps_it(self):
        self.prove()
        self.post({"reset_keys": ["tracker_session"]})
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_clear_forgets_it(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        self.post({"clear": ["tracker_session"]})
        self.assertEqual(watcher.session_state(self.state), "unknown")


if __name__ == "__main__":
    unittest.main()
