"""AB-AUTH-2: the Test button beside the session field. It sends the typed value, saves nothing, makes
exactly one tracker request, says what happened in plain words, and clears the backoff only on success.

No test here touches the network: the tracker client is built with a fake transport."""

import json
import unittest
from unittest import mock

from audiobind import tracker, watcher
from audiobind.config import CONFIG

try:
    from live import LiveServerCase, seed_account
except ImportError:
    from tests.live import LiveServerCase, seed_account
from tests.tracker_cfg import COOKIE, make_client, tracker_cfg

ROUTE = "/api/watcher/test-session"
TYPED = "typed-not-saved-value-0123456789"
SAVED = "saved-cookie-value-0123456789"
# AB-SESSION-PROOF-3: TYPED is not the saved cookie, so every Test of it says so
PASSED_UNSAVED = "That cookie works, but it is not the one saved \u2014 press Save to use it."
FAILED_UNSAVED = " That cookie is not the one saved, so the session the app uses is unaffected."

PAYLOAD = {"data": [{"id": 1, "title": "Dune", "author_info": json.dumps({"1": "Frank Herbert"}),
                     "filetype": "m4b"},
                    {"id": 2, "title": "Dune Messiah", "author_info": json.dumps({"1": "Frank Herbert"}),
                     "filetype": "m4b"}]}


class Net:
    """A fake transport that records every request."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def __call__(self, method, url, data, headers, timeout):
        self.calls.append((method, url, headers))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class SessionTestCase(LiveServerCase):
    answer = (200, {}, json.dumps(PAYLOAD).encode())

    def setUp(self):
        super().setUp()
        self.cfg = tracker_cfg(SAVED)
        self.cfg.start()
        self.net = Net(self.answer)
        # the watcher's own client: it holds the backoff the Test must clear (or leave alone)
        self.shared = make_client(SAVED, transport=Net(AssertionError("the shared client must not send")))
        self.shared.backoff.fail_fixed(180)
        self.shared.backoff.failures = 2
        self.patches = [
            mock.patch.object(watcher.WATCHER, "_client", self.shared),
            mock.patch.object(watcher, "make_tracker", side_effect=self.build),
        ]
        for p in self.patches:
            p.start()

    def build(self, route=None):
        self.built_with = route.settings["tracker_session"]
        return make_client(route.settings["tracker_session"], transport=self.net)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.cfg.stop()
        super().tearDown()

    def press(self, session=TYPED):
        return self.request(ROUTE, {"session": session})


class Success(SessionTestCase):
    def test_signed_in_sentence_clears_the_backoff_and_saves_nothing(self):
        status, body = self.press()
        self.assertEqual(status, 200, body)
        self.assertEqual(body["message"], PASSED_UNSAVED)
        self.assertIs(body["unsaved"], True)
        self.assertEqual(len(self.net.calls), 1)  # exactly one tracker request
        self.assertEqual(self.net.calls[0][2]["Cookie"], f"{COOKIE}={TYPED}")
        self.assertEqual(self.shared.backoff.remaining(), 0)
        self.assertEqual(self.shared.backoff.failures, 0)
        self.assertIsNone(self.state.get_meta("setting_tracker_session"))  # tested, not saved
        self.assertNotIn(TYPED, json.dumps(body))

    def test_a_blank_box_tests_the_saved_value_through_the_watchers_client(self):
        self.shared.backoff.ok()
        self.shared.transport = self.net
        status, body = self.press("")
        self.assertEqual(status, 200, body)
        self.assertEqual(len(self.net.calls), 1)
        self.assertEqual(self.net.calls[0][2]["Cookie"], f"{COOKIE}={SAVED}")

    def test_pasting_the_saved_cookie_cannot_bypass_backoff(self):
        self.shared.transport = self.net
        until = self.shared.backoff.until
        for session in ("", SAVED):
            with self.subTest(session=session):
                status, body = self.press(session)
                self.assertEqual(status, 502, body)
                self.assertEqual((body["ok"], body["sent"], body["unsaved"]), (False, False, False))
                self.assertIn("Try again in", body["message"])
                self.assertEqual(self.net.calls, [])
                self.assertEqual(self.shared.backoff.until, until)

    def test_route_change_while_waiting_refuses_saved_and_new_cookies(self):
        self.shared.backoff.ok()
        self.shared.transport = self.net

        def change_route():
            CONFIG.tracker_proxy = "http://different-vpn:8888"

        for session in (SAVED, TYPED):
            with self.subTest(session=session), mock.patch.object(CONFIG, "tracker_proxy", ""), \
                    mock.patch.object(self.shared.limiter, "wait", side_effect=change_route):
                status, body = self.press(session)
                self.assertEqual(status, 502, body)
                self.assertFalse(body["sent"])
                self.assertIn("routing settings changed", body["message"])
                self.assertEqual(self.net.calls, [])


class Rejected(SessionTestCase):
    answer = (403, {}, b"Error, you are not signed in")

    def test_the_actionable_sentence_and_the_backoff_is_left_alone(self):
        status, body = self.press()
        self.assertEqual(status, 502)
        self.assertIn("the tracker rejected the session cookie (HTTP 403: you are not signed in)",
                      body["message"])
        self.assertIn("paste a fresh cookie value in Settings > Watcher", body["message"])
        self.assertTrue(body["message"].endswith(
            "Paste a fresh value and press Test again." + FAILED_UNSAVED))
        self.assertEqual(len(self.net.calls), 1)  # never retried
        self.assertGreater(self.shared.backoff.remaining(), 0)
        self.assertEqual(self.shared.backoff.failures, 2)

    def test_it_is_a_tracker_auth_error_underneath(self):
        with self.assertRaises(tracker.TrackerAuthError):
            make_client(transport=self.net).search("Dune")


class SignInPage(SessionTestCase):
    answer = (200, {}, b"<!DOCTYPE html><title>Private tracker response</title>")

    def test_502_explains_the_sign_in_page_and_keeps_the_verdict_unknown(self):
        for session in (TYPED, ""):
            with self.subTest(typed=bool(session)):
                self.shared.backoff.ok()
                self.shared.transport = self.net
                status, body = self.press(session)
                self.assertEqual(status, 502)
                self.assertIn(
                    "the tracker answered with a sign-in page (HTTP 200, not JSON)"
                    " - the session was not accepted",
                    body["message"],
                )
                self.assertNotIn("Private tracker response", body["message"])
                self.assertEqual(watcher.session_state(self.state), "unknown")


class TimedOut(SessionTestCase):
    answer = TimeoutError("timed out")

    def test_the_session_could_not_be_checked(self):
        # 2026-12-25-ux-12: no answer proves nothing about the cookie - say so, and give the connection step
        status, body = self.press()
        self.assertEqual(status, 502)
        self.assertEqual(body["message"], "Audiobind could not reach your tracker, so the session could not "
                                          "be checked. Check the tracker address and this container's "
                                          "internet connection, then press Test again." + FAILED_UNSAVED)
        self.assertNotIn("sign-in problem", body["message"])
        self.assertEqual(len(self.net.calls), 1)
        self.assertGreater(self.shared.backoff.remaining(), 0)

    def test_through_the_proxy_the_step_is_the_proxy(self):
        with mock.patch.object(CONFIG, "tracker_proxy", "http://127.0.0.1:9"):
            status, body = self.press()
        self.assertEqual(status, 502)
        self.assertIn("could not reach your tracker through your tracker proxy, so the session could not be "
                      "checked. Check that the tracker proxy is running", body["message"])


class ServerError(SessionTestCase):
    answer = (503, {}, b"down")

    def test_5xx_says_the_session_could_not_be_checked(self):
        status, body = self.press()
        self.assertEqual(status, 502)
        self.assertEqual(body["message"], "Your tracker had a problem of its own (HTTP 503), so the session "
                                          "could not be checked. Press Test again in a few minutes."
                         + FAILED_UNSAVED)
        self.assertNotIn("sign-in problem", body["message"])
        self.assertGreater(self.shared.backoff.remaining(), 0)

    def test_the_saved_cookie_names_the_backoff_the_next_test_meets(self):
        self.shared.backoff.ok()
        self.shared.transport = self.net
        status, body = self.press("")
        self.assertEqual(status, 502)
        wait = int(self.shared.backoff.remaining()) + 1
        self.assertGreater(wait, 1)
        self.assertEqual(body["message"], "Your tracker had a problem of its own (HTTP 503), so the session "
                                          f"could not be checked. Press Test again in {wait} seconds.")


class SlowDown(SessionTestCase):
    answer = (429, {}, b"slow down")

    def test_429_says_the_session_could_not_be_checked(self):
        status, body = self.press()
        self.assertEqual(status, 502)
        self.assertEqual(body["message"], "Your tracker asked Audiobind to slow down (HTTP 429), so the "
                                          "session could not be checked. Press Test again in a few minutes."
                         + FAILED_UNSAVED)
        self.assertEqual(len(self.net.calls), 1)  # never retried


class NoVerdictWording(unittest.TestCase):
    """2026-12-25-ux-12: every failure that is not the tracker judging the cookie says the session could not
    be checked, never that sign-in is fine."""

    def test_every_non_auth_failure(self):
        from audiobind import wizard

        err = tracker.TrackerError("x")
        cases = [(err, 0, False), (err, 0, True), (err, 429, False), (err, 503, False), (err, 404, False),
                 (err, 403, False), (err, 400, False), (None, 0, False)]
        for exc, status, proxy in cases:
            with self.subTest(status=status, proxy=proxy, exc=exc):
                text = wizard._settings_failure(exc, status, proxy)
                self.assertIn("so the session could not be checked", text)
                self.assertIn("press Test again", text.replace("Press Test", "press Test"))
                self.assertNotIn("sign-in problem", text)
                self.assertNotIn("did not answer", text)

    def test_a_backoff_in_force_is_the_retry_time(self):
        from audiobind import wizard

        text = wizard._settings_failure(tracker.TrackerError("x"), 503, False, 41.2)
        self.assertTrue(text.endswith("Press Test again in 42 seconds."), text)


class Rendering(SessionTestCase):
    def test_the_button_sits_with_the_session_field(self):
        status, body = self.request("/settings?tab=watcher", headers={}, raw=True)
        page = body.decode()
        self.assertEqual(status, 200)
        field = page[page.index('data-setting="tracker_session"'):]
        field = field[:field.index("</div></div>") + 12]
        self.assertIn('id="ab-test-session"', field)
        self.assertIn("abTestSession()", field)
        self.assertNotIn(SAVED, page)

    def test_a_non_string_session_is_refused(self):
        status, _body = self.request(ROUTE, {"session": 5})
        self.assertEqual(status, 400)
        self.assertEqual(self.net.calls, [])

    def test_a_malformed_session_is_refused_without_a_request(self):
        status, body = self.press("two words")
        self.assertEqual(status, 400)
        self.assertNotIn("two words", json.dumps(body))
        self.assertEqual(self.net.calls, [])


class Guards(SessionTestCase):
    def test_cross_site_origin_is_refused(self):
        status, _ = self.request(ROUTE, {"session": TYPED},
                                 {"Content-Type": "application/json", "Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(self.net.calls, [])

    def test_a_form_post_is_refused(self):
        status, _ = self.request(ROUTE, b"session=x", {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(status, 415)
        self.assertEqual(self.net.calls, [])

    def test_a_get_is_405(self):
        status, _ = self.request(ROUTE, headers={})
        self.assertEqual(status, 405)


class SignedOut(SessionTestCase):
    signed_in = False

    def test_an_account_exists_but_nobody_is_signed_in(self):
        seed_account(self.state)  # an account, but this request carries no session cookie
        status, _ = self.press()
        self.assertEqual(status, 401)
        self.assertEqual(self.net.calls, [])


class FactoryFails(SessionTestCase):
    """AB-AUTH-8: an exception while building the client is an answer, never a dropped connection.
    Patches are scoped with ``with``: a cleanup would run after tearDown and restore stale values."""

    def test_a_plain_runtime_error_is_a_502_naming_the_type(self):
        boom = RuntimeError("boom https://t.example/x?secret=abc")
        # the watcher has no client yet, so the tracker route must build one - and that raises
        with mock.patch.object(watcher, "make_tracker", side_effect=boom), \
                mock.patch.object(watcher.WATCHER, "_client", None), \
                mock.patch.object(watcher.WATCHER, "_built", None):
            for route, body in ((ROUTE, {"session": TYPED}), ("/api/watcher/test-tracker", {})):
                status, answer = self.request(route, body)
                self.assertEqual(status, 502, answer)
                self.assertIs(answer["ok"], False)
                self.assertIn("RuntimeError", answer["message"])
                self.assertIn("Nothing was changed.", answer["message"])
                self.assertNotIn("secret=abc", json.dumps(answer))
                self.assertNotIn(TYPED, json.dumps(answer))

    def test_the_trackers_auth_error_has_the_same_shape(self):
        with mock.patch.object(watcher, "make_tracker", side_effect=tracker.TrackerAuthError("rejected")):
            status, answer = self.request(ROUTE, {"session": TYPED})
        self.assertEqual(status, 502, answer)
        self.assertIs(answer["ok"], False)
        self.assertIn("TrackerAuthError", answer["message"])

    def test_the_other_targets_answer_too(self):
        with mock.patch.object(watcher, "probe_qbit_report", side_effect=ValueError("x")):
            status, answer = self.request("/api/watcher/test-qbit", {})
        self.assertEqual(status, 502, answer)
        self.assertIn("ValueError", answer["message"])
        with mock.patch.object(watcher, "check_ip", side_effect=OSError("x")):
            status, answer = self.request("/api/watcher/check-ip", {})
        self.assertEqual(status, 502, answer)
        self.assertIn("OSError", answer["message"])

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
