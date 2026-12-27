"""v0.15.1: optional AUTH_TOKEN login (cookie session + Bearer for the API)."""

import json
import threading
import os
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

from audiobind import auth as auth_mod
from audiobind import config as config_mod
from audiobind.config import CONFIG
from audiobind.control import CONTROL
from audiobind.state import UnitState

try:
    from pageassets import inline_assets
except ImportError:
    from tests.pageassets import inline_assets

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase

TOKEN = "correct horse battery staple"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


class UnitTests(unittest.TestCase):
    def test_token_matches_is_exact(self):
        self.assertTrue(auth_mod.token_matches("abc", "abc"))
        self.assertFalse(auth_mod.token_matches("abd", "abc"))
        self.assertFalse(auth_mod.token_matches("", ""))  # no token configured never matches

    def test_session_expires_after_ttl(self):
        now = [1000.0]
        sessions = auth_mod.Sessions(ttl=60, clock=lambda: now[0])
        sid = sessions.create()
        self.assertTrue(sessions.valid(sid))
        now[0] += 61
        self.assertFalse(sessions.valid(sid))
        self.assertFalse(sessions.valid("made-up"))

    def test_default_ttl_is_seven_days(self):
        self.assertEqual(auth_mod.SESSION_TTL, 7 * 24 * 3600)
        self.assertIn("Max-Age=604800", auth_mod.session_cookie("x"))

    def test_limiter_window_slides(self):
        now = [0.0]
        lim = auth_mod.FailLimiter(limit=5, window=600, clock=lambda: now[0])
        for _ in range(5):
            self.assertFalse(lim.blocked("1.2.3.4"))
            lim.record("1.2.3.4")
        self.assertTrue(lim.blocked("1.2.3.4"))
        self.assertFalse(lim.blocked("5.6.7.8"))
        self.assertGreater(lim.retry_after("1.2.3.4"), 0)
        now[0] = 601
        self.assertFalse(lim.blocked("1.2.3.4"))

    def test_cookie_value_parsing(self):
        self.assertEqual(auth_mod.cookie_value("a=1; audiobind_session=xyz; b=2"), "xyz")
        self.assertEqual(auth_mod.cookie_value("junk;;=;"), "")
        self.assertEqual(auth_mod.cookie_value(None), "")

    def test_env_token(self):
        with mock.patch.dict(os.environ, {"AUTH_TOKEN": " s3cret "}):
            self.assertEqual(config_mod.Config.from_env().auth_token, "s3cret")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AUTH_TOKEN", None)
            self.assertEqual(config_mod.Config.from_env().auth_token, "")


class AuthLiveTests(LiveServerCase):
    signed_in = False  # these tests drive sign-in themselves

    def setUp(self):
        super().setUp()
        self.saved_token = CONFIG.auth_token
        auth_mod.SESSIONS.clear()
        auth_mod.LIMITER.clear()
        src = self.lib / "Author" / "Book"
        os.makedirs(src)
        (src / "01.mp3").write_bytes(b"audio")
        self.state.save(UnitState(path="Author/Book", status="review"))

    def tearDown(self):
        CONFIG.auth_token = self.saved_token
        auth_mod.SESSIONS.clear()
        auth_mod.LIMITER.clear()
        CONTROL.resume()
        CONTROL.clear_scan()
        super().tearDown()

    def raw(self, path, data=None, headers=None):
        """(status, headers, body) without following redirects."""
        req = urllib.request.Request(self.base + path, data=data, headers=headers or {})
        try:
            with OPENER.open(req, timeout=10) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            out = exc.code, exc.headers, exc.read()
            exc.close()
            return out

    def login(self, token=TOKEN):
        body = urllib.parse.urlencode({"token": token}).encode()
        return self.raw("/login", body, {"Content-Type": "application/x-www-form-urlencoded"})

    # -- no token and no account (0.16.0-dev2: "auth off" is gone - first run means /setup) --

    def test_no_token_no_account_nothing_is_open(self):
        CONFIG.auth_token = ""
        status, headers, _ = self.raw("/")
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/setup")
        status, _, body = self.raw("/api/units")
        self.assertEqual(status, 403)
        self.assertNotIn(b"Author/Book", body)
        status, _ = self.post({"action": "pause"}, path="/api/control")
        self.assertEqual(status, 403)
        self.assertFalse(CONTROL.paused)

    def test_no_token_no_account_login_page_redirects_to_setup(self):
        CONFIG.auth_token = ""
        status, headers, _ = self.raw("/login")
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/setup")

    def test_no_signout_link_until_sign_in_exists(self):
        from audiobind import web

        CONFIG.auth_token = ""
        self.assertNotIn("/logout", web.render(self.state))
        CONFIG.auth_token = TOKEN
        self.assertIn("/logout", web.render(self.state))

    # -- auth on: refusals -----------------------------------------------------------------

    def test_page_without_cookie_redirects_to_login(self):
        CONFIG.auth_token = TOKEN
        status, headers, _ = self.raw("/")
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/login")
        self.assertEqual(self.raw("/settings")[0], 303)

    def test_api_without_credentials_is_401(self):
        CONFIG.auth_token = TOKEN
        status, headers, body = self.raw("/api/units")
        self.assertEqual(status, 401)
        self.assertNotIn(b"Author/Book", body)
        self.assertIn("Bearer", headers["WWW-Authenticate"])

    def test_post_without_credentials_is_refused(self):
        CONFIG.auth_token = TOKEN
        status, _ = self.post({"action": "delete", "path": "Author/Book", "confirm": True})
        self.assertEqual(status, 401)
        self.assertTrue((self.lib / "Author" / "Book").exists())

    def test_bogus_cookie_is_refused(self):
        CONFIG.auth_token = TOKEN
        status, _, _ = self.raw("/api/state", headers={"Cookie": "audiobind_session=forged"})
        self.assertEqual(status, 401)

    def test_login_page_is_public_and_themed(self):
        CONFIG.auth_token = TOKEN
        status, _, body = self.raw("/login")
        self.assertEqual(status, 200)
        self.assertIn(b'type="password"', body)
        self.assertIn(b"--ab-bg", inline_assets(body.decode()).encode())  # the app's dark theme
        self.assertEqual(self.raw("/favicon.svg")[0] in (200, 404), True)

    def _assert_icon_not_library(self, path, method="GET"):
        """2026-12-26-web-1: an exempt icon path, however spelled, is the icon (or 404), never the page."""
        req = urllib.request.Request(self.base + path, method=method)
        try:
            with OPENER.open(req, timeout=10) as resp:
                status, headers, body = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            status, headers, body = exc.code, exc.headers, exc.read()
            exc.close()
        self.assertIn(status, (200, 404), path)
        self.assertNotIn("text/html", headers.get("Content-Type", ""), path)
        self.assertNotIn(b"Author/Book", body, path)
        self.assertNotIn(b"<html", body.lower(), path)

    def test_trailing_slash_on_icon_never_serves_the_library(self):
        CONFIG.auth_token = TOKEN
        for path in ("/favicon.svg/?status=all", "/icon.svg/", "/favicon.svg//", "/icon.svg/?view=list"):
            self._assert_icon_not_library(path)
            self._assert_icon_not_library(path, method="HEAD")

    def test_trailing_slash_on_icon_never_serves_the_library_before_setup(self):
        CONFIG.auth_token = ""  # no account and no token: the setup-pending exemptions
        for path in ("/favicon.svg/?status=all", "/icon.svg/"):
            self._assert_icon_not_library(path)

    def test_unhandled_public_path_is_404_not_the_library(self):
        from audiobind import web

        CONFIG.auth_token = TOKEN
        exempt = web.Handler.AUTH_EXEMPT + ("/public-probe",)
        with mock.patch.object(web.Handler, "AUTH_EXEMPT", exempt), \
                mock.patch.object(web.Handler, "SETUP_EXEMPT", exempt + ("/setup", web.Handler.HEALTH_PATH)):
            status, _, body = self.raw("/public-probe/?status=all")
        self.assertEqual(status, 404)
        self.assertNotIn(b"Author/Book", body)

    # -- login flow ------------------------------------------------------------------------

    def test_login_sets_strict_httponly_cookie_and_grants_access(self):
        CONFIG.auth_token = TOKEN
        status, headers, _ = self.login()
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/")
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertIn("Max-Age=604800", cookie)
        sid = auth_mod.cookie_value(cookie.split(";", 1)[0])
        self.assertTrue(sid)
        jar = {"Cookie": f"audiobind_session={sid}"}
        self.assertEqual(self.raw("/", headers=jar)[0], 200)
        self.assertIn(b"/logout", self.raw("/", headers=jar)[2])
        status, _, body = self.raw("/api/units", headers=jar)
        self.assertEqual(status, 200)
        self.assertIn(b"Author/Book", body)
        status, _, _ = self.raw(
            "/api/control", json.dumps({"action": "pause"}).encode(),
            {**jar, "Content-Type": "application/json", "Origin": self.base},
        )
        self.assertEqual(status, 200)
        self.assertTrue(CONTROL.paused)

    def test_json_login(self):
        CONFIG.auth_token = TOKEN
        status, headers, body = self.raw(
            "/login", json.dumps({"token": TOKEN}).encode(), {"Content-Type": "application/json"}
        )
        self.assertEqual(status, 200)
        self.assertIn("audiobind_session=", headers["Set-Cookie"])

    def test_wrong_token_is_401_and_sets_no_cookie(self):
        CONFIG.auth_token = TOKEN
        status, headers, body = self.login("nope")
        self.assertEqual(status, 401)
        self.assertIsNone(headers.get("Set-Cookie"))
        self.assertIn(b"not right", body)

    def test_logout_clears_cookie_and_session(self):
        CONFIG.auth_token = TOKEN
        _, headers, _ = self.login()
        sid = auth_mod.cookie_value(headers["Set-Cookie"].split(";", 1)[0])
        jar = {"Cookie": f"audiobind_session={sid}"}
        status, headers, _ = self.raw("/logout", b"", headers=jar)
        self.assertEqual(status, 303)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertEqual(self.raw("/api/state", headers=jar)[0], 401)

    def test_bearer_token_on_api(self):
        CONFIG.auth_token = TOKEN
        status, _, body = self.raw("/api/units", headers={"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(status, 200)
        status, _, _ = self.raw("/api/units", headers={"Authorization": "Bearer wrong"})
        self.assertEqual(status, 401)

    def test_bearer_not_accepted_for_pages(self):
        CONFIG.auth_token = TOKEN
        self.assertEqual(self.raw("/", headers={"Authorization": f"Bearer {TOKEN}"})[0], 303)

    # -- rate limit ------------------------------------------------------------------------

    def test_rate_limit_trips_after_five_failures(self):
        CONFIG.auth_token = TOKEN
        for _ in range(5):
            self.assertEqual(self.login("wrong")[0], 401)
        status, headers, body = self.login()  # even the right token waits out the lock
        self.assertEqual(status, 429)
        self.assertGreater(int(headers["Retry-After"]), 0)
        self.assertIsNone(headers.get("Set-Cookie"))

    def test_wrong_bearer_tokens_count_towards_the_limit(self):
        CONFIG.auth_token = TOKEN
        for _ in range(5):
            self.raw("/api/units", headers={"Authorization": "Bearer guess"})
        status, _, _ = self.raw("/api/units", headers={"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(status, 429)

    def test_success_resets_failure_count(self):
        CONFIG.auth_token = TOKEN
        for _ in range(4):
            self.login("wrong")
        self.assertEqual(self.login()[0], 303)
        for _ in range(4):
            self.assertEqual(self.login("wrong")[0], 401)

    def test_login_still_needs_allowed_host(self):
        CONFIG.auth_token = TOKEN
        body = urllib.parse.urlencode({"token": TOKEN}).encode()
        status, _, _ = self.raw(
            "/login", body, {"Content-Type": "application/x-www-form-urlencoded", "Host": "evil.example"}
        )
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()


class TestLockoutBudgets(unittest.TestCase):
    """0.19.0-dev15 audit L3: a global failure budget, and IPv6 counted per /64."""

    def test_ipv6_is_counted_per_64(self):
        lim = auth_mod.FailLimiter(limit=5, window=600)
        for i in range(5):
            self.assertTrue(lim.attempt(f"2001:db8:1:2::{i + 1}"))  # five addresses, one /64
        self.assertFalse(lim.attempt("2001:db8:1:2:ffff::9"))
        self.assertTrue(lim.blocked("2001:db8:1:2::abcd"))
        self.assertGreater(lim.retry_after("2001:db8:1:2::77"), 0)
        self.assertTrue(lim.attempt("2001:db8:1:3::1"))  # the next /64 is its own budget

    def test_key_normalisation(self):
        self.assertEqual(auth_mod.limiter_key("2001:db8::1"), "2001:db8::/64")
        self.assertEqual(auth_mod.limiter_key("::ffff:10.0.0.7"), "10.0.0.7")
        self.assertEqual(auth_mod.limiter_key("10.0.0.7"), "10.0.0.7")
        self.assertEqual(auth_mod.limiter_key("not-an-ip"), "not-an-ip")

    def test_global_budget_is_logged_but_never_denies_a_clean_source(self):
        # SEC-02 (was test_global_budget_stops_a_spread_out_guesser): junk from unrelated
        # sources must not lock the owner out. Each source keeps its own hard limit; going over
        # the global budget is logged, not refused.
        now = [0.0]
        lim = auth_mod.FailLimiter(limit=5, window=600, clock=lambda: now[0], global_limit=12)
        with self.assertLogs("audiobind", "WARNING") as logs:
            allowed = sum(lim.attempt(f"10.0.{i}.1") for i in range(4) for _ in range(5))
        self.assertEqual(allowed, 20)  # 4 sources x their own 5
        self.assertIn("global", "\n".join(logs.output))
        self.assertFalse(lim.blocked("192.168.1.1"))  # a fresh address is not refused
        self.assertEqual(lim.retry_after("192.168.1.1"), 0)
        self.assertTrue(lim.attempt("192.168.1.1"))
        self.assertFalse(lim.attempt("10.0.0.1"))  # but a spent source stays spent

    def test_a_full_global_window_still_lets_a_clean_key_through(self):
        lim = auth_mod.FailLimiter(limit=5, window=600)  # the real GLOBAL_FAIL_LIMIT
        for i in range(auth_mod.GLOBAL_FAIL_LIMIT):
            lim.record(f"203.0.113.{i}")
        self.assertTrue(lim.attempt("192.168.1.10"))
        lim.reset("192.168.1.10")  # it was the owner: signed in

    def test_a_single_key_still_hits_its_own_limit_under_a_full_global_window(self):
        lim = auth_mod.FailLimiter(limit=5, window=600)
        for i in range(auth_mod.GLOBAL_FAIL_LIMIT):
            lim.record(f"203.0.113.{i}")
        self.assertEqual(sum(lim.attempt("198.51.100.7") for _ in range(8)), 5)
        self.assertTrue(lim.blocked("198.51.100.7"))
        self.assertGreater(lim.retry_after("198.51.100.7"), 0)

    def test_per_ip_behaviour_is_unchanged_under_the_global_budget(self):
        lim = auth_mod.FailLimiter(limit=5, window=600)
        for _ in range(5):
            self.assertTrue(lim.attempt("1.2.3.4"))
        self.assertFalse(lim.attempt("1.2.3.4"))
        self.assertTrue(lim.attempt("5.6.7.8"))

    def test_success_returns_its_share_of_the_global_budget(self):
        lim = auth_mod.FailLimiter(limit=5, window=600, global_limit=6)
        for _ in range(4):
            lim.attempt("1.1.1.1")
        lim.reset("1.1.1.1")  # signed in
        self.assertEqual(sum(lim.attempt("2.2.2.2") for _ in range(5)), 5)


class TestLockoutIsNotRacy(unittest.TestCase):
    def test_concurrent_failures_each_count(self):
        import threading
        limiter = auth_mod.FailLimiter(limit=5, window=600)
        allowed = []
        gate = threading.Barrier(10)

        def guess():
            gate.wait()
            allowed.append(limiter.attempt("1.2.3.4"))  # counted before any verification

        threads = [threading.Thread(target=guess) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(allowed), 5, "only the budget's worth of guesses get to verify")
        self.assertTrue(limiter.blocked("1.2.3.4"))

    def test_correct_password_under_the_limit_succeeds_and_clears(self):
        limiter = auth_mod.FailLimiter(limit=5, window=600)
        creds = auth_mod.hash_password("right horse", iterations=10)
        for _ in range(3):
            self.assertTrue(limiter.attempt("ip"))  # three wrong guesses
        self.assertTrue(limiter.attempt("ip"))
        self.assertTrue(auth_mod.verify_password("right horse", creds))
        limiter.reset("ip")
        self.assertFalse(limiter.blocked("ip"))
        for _ in range(5):
            self.assertTrue(limiter.attempt("ip"))
        self.assertFalse(limiter.attempt("ip"))

    def test_pbkdf2_runs_are_bounded(self):
        import threading
        import time
        live, peak, lock = [0], [0], threading.Lock()

        def slow(*a, **k):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            time.sleep(0.05)
            with lock:
                live[0] -= 1
            return b"\0" * 32

        with mock.patch.object(auth_mod.hashlib, "pbkdf2_hmac", slow):
            threads = [threading.Thread(target=auth_mod._pbkdf2, args=("p", b"salt", 1)) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertLessEqual(peak[0], 2)
        self.assertEqual(live[0], 0)
