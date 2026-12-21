"""2026-12-20-core-2: the tracker session cookie is bound to the tracker origin it was given for.

A preset (or a Save, or a reset to the container value) that moves TRACKER_URL to another scheme/host/port
must never carry the old site's cookie to the new host: the session is withheld - no Cookie header, the
client refuses to send - until a fresh one is pasted for the new origin. Moving within the same origin
(another path) keeps it, and so does moving back to the origin it was given for."""

from unittest import mock

from audiobind import config, tracker, watcher
from audiobind.config import CONFIG

try:
    from test_wizard_preset import GOOD, PresetStepCase
    from test_wizard_step4 import COOKIE
except ImportError:
    from tests.test_wizard_preset import GOOD, PresetStepCase
    from tests.test_wizard_step4 import COOKIE

ELSEWHERE = {"label": "Another tracker",
             "settings": {**GOOD["settings"], "TRACKER_URL": "https://other.example"}}
FRESH = "FRESH-SESSION-for-the-new-site-0815"


class BindingCase(PresetStepCase):
    def client(self):
        config.set_effective(self.state)
        return watcher.make_tracker(watcher.capture_route())

    def sent_cookie(self) -> str:
        """The Cookie header the tracker client would send, after the client's own "is it set" check."""
        client = self.client()
        seen = []

        def transport(method, url, data, headers, timeout):
            seen.append(headers.get("Cookie", ""))
            return 200, {}, b"{}"

        client.transport = transport
        client.limiter = tracker.RateLimiter(spacing=0.0)
        try:
            client._request("GET", client.endpoints.search_url)
        except tracker.TrackerError as exc:
            self.assertIn("session is not set", str(exc))
            return ""
        return seen[0]

    def move(self, data=ELSEWHERE):
        self.put(data)
        status, body = self.apply(overwrite=True)
        self.assertEqual(status, 200, body)


class TestAPresetThatMovesTheTracker(BindingCase):
    def test_the_old_session_is_not_sent_to_the_new_host(self):
        self.configure()
        self.assertEqual(self.sent_cookie(), f"sid={COOKIE}")
        self.move()
        self.assertEqual(self.state.get_meta("setting_tracker_url"), "https://other.example")
        self.assertEqual(self.sent_cookie(), "")
        config.set_effective(self.state)
        self.assertEqual(config.setting_effective("tracker_session"), "")
        self.assertEqual(watcher.capture_route().settings["tracker_session"], "")

    def test_a_fresh_session_pasted_for_the_new_host_is_sent(self):
        self.configure()
        self.move()
        self.save({"tracker_session": FRESH})
        self.assertEqual(self.sent_cookie(), f"session_id={FRESH}")

    def test_a_preset_on_the_same_origin_keeps_the_session(self):
        self.configure()
        self.move({"label": "Same site", "settings": {**GOOD["settings"],
                                                      "TRACKER_URL": "HTTPS://Tracker.example:443/"}})
        self.assertEqual(self.sent_cookie(), f"session_id={COOKIE}")

    def test_a_session_saved_before_the_rule_is_withheld_too(self):
        self.configure()
        self.state.set_meta(config.SESSION_BINDING_META, None)  # as an install upgraded from before the rule
        self.assertEqual(self.sent_cookie(), f"sid={COOKIE}")
        self.move()
        self.assertEqual(self.sent_cookie(), "")

    def test_the_containers_session_is_withheld_when_a_preset_moves_the_tracker(self):
        with mock.patch.object(CONFIG, "tracker_session", COOKIE), \
                mock.patch.object(CONFIG, "tracker_url", "https://tracker.example"):
            self.configure(tracker_session="")
            self.state.set_meta("setting_tracker_session", None)  # the container's value, not a saved one
            self.state.set_meta("setting_tracker_url", None)
            self.state.set_meta(config.SESSION_BINDING_META, None)
            self.assertEqual(self.sent_cookie(), f"sid={COOKIE}")
            self.move()
            self.assertEqual(self.sent_cookie(), "")


class TestOtherWritesThatMoveTheTracker(BindingCase):
    def test_a_save_that_changes_the_host_withholds_the_session(self):
        self.configure()
        self.save({"tracker_url": "https://other.example"})
        self.assertEqual(self.sent_cookie(), "")

    def test_a_different_port_or_scheme_is_another_origin(self):
        for url in ("https://tracker.example:8443", "http://tracker.example"):
            with self.subTest(url=url):
                self.configure()
                self.save({"tracker_url": url})
                self.assertEqual(self.sent_cookie(), "")

    def test_moving_back_to_the_origin_it_was_given_for_sends_it_again(self):
        self.configure()
        self.save({"tracker_url": "https://other.example"})
        self.assertEqual(self.sent_cookie(), "")
        self.save({"tracker_url": "https://tracker.example/"})
        self.assertEqual(self.sent_cookie(), f"sid={COOKIE}")

    def test_reset_to_the_container_address_withholds_a_session_given_for_another(self):
        with mock.patch.object(CONFIG, "tracker_url", "https://container.example"):
            self.configure()
            status, body = self.post("/api/settings", {"reset_keys": ["tracker_url"]})
            self.assertEqual(status, 200, body)
            self.assertEqual(self.sent_cookie(), "")

    def test_a_session_saved_before_any_address_is_bound_to_the_first_one(self):
        self.save({"tracker_session": COOKIE})
        self.configure(tracker_session="")  # the address arrives later; a blank secret keeps what is stored
        self.assertEqual(self.sent_cookie(), f"sid={COOKIE}")
        self.save({"tracker_url": "https://other.example"})
        self.assertEqual(self.sent_cookie(), "")


class TestOrigin(BindingCase):
    def test_the_origin_is_scheme_host_and_port(self):
        self.assertEqual(config.tracker_origin("https://Tracker.Example/x?y"), "https://tracker.example:443")
        self.assertEqual(config.tracker_origin("http://tracker.example:80"), "http://tracker.example:80")
        self.assertEqual(config.tracker_origin("http://[::1]:8080/"), "http://[::1]:8080")
        for bad in ("", "tracker.example", "ftp://tracker.example", "https://", "http://h:99999"):
            self.assertEqual(config.tracker_origin(bad), "", bad)

    def test_the_binding_never_holds_the_session_itself(self):
        self.configure()
        binding = self.state.get_meta(config.SESSION_BINDING_META)
        self.assertEqual(binding["origin"], "https://tracker.example:443")
        self.assertNotIn(COOKIE, repr(binding))
