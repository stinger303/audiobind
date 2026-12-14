"""AUDIT P2 item 3 - the CSRF check compares one complete browser origin (scheme, host, port)."""

import json
from unittest import mock

from audiobind import web
from audiobind.config import CONFIG
from audiobind.control import CONTROL

try:
    from live import TEST_PASSWORD, LiveServerCase
except ImportError:
    from tests.live import TEST_PASSWORD, LiveServerCase

SCAN = json.dumps({"action": "scan"}).encode()


class OriginCase(LiveServerCase):
    def tearDown(self):
        CONTROL.resume()
        CONTROL.clear_scan()
        super().tearDown()

    def send(self, headers):
        """POST a harmless action with exactly these headers (plus the session cookie)."""
        return self.request("/api/control", SCAN, {"Content-Type": "application/json", **headers})[0]

    @property
    def own(self):
        return "127.0.0.1:%d" % CONFIG.web_port

    def behind_proxy(self):
        """TRUSTED_PROXY on, this machine the trusted peer, both public names allowed."""
        for name, value in (("trusted_proxy", True), ("trusted_proxy_ips", ["127.0.0.1"]),
                            ("allowed_hosts", ["127.0.0.1", "books.example.net", "bogus.example"])):
            patcher = mock.patch.object(CONFIG, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


class DirectOriginTests(OriginCase):
    def test_the_same_origin_passes_and_a_wrong_scheme_is_refused(self):
        self.assertEqual(self.send({"Origin": f"http://{self.own}"}), 200)
        self.assertEqual(self.send({"Origin": f"https://{self.own}"}), 403)

    def test_a_wrong_port_or_name_is_refused(self):
        self.assertEqual(self.send({"Origin": "http://127.0.0.1:1"}), 403)
        self.assertEqual(self.send({"Origin": f"http://localhost:{CONFIG.web_port}"}), 403)

    def test_malformed_origins_are_refused(self):
        for bad in ("", "null", "http://", "//" + self.own, "ftp://" + self.own, "http://127.0.0.1:99999",
                    f"http://{self.own}@evil.example", f"http://evil.example@{self.own}",
                    f"http://{self.own}/some/path", "javascript:alert(1)", "not a url"):
            with self.subTest(origin=bad):
                self.assertEqual(self.send({"Origin": bad}), 403)

    def test_a_referer_is_compared_the_same_way_and_may_carry_a_path(self):
        self.assertEqual(self.send({"Referer": f"http://{self.own}/?status=review"}), 200)
        self.assertEqual(self.send({"Referer": f"https://{self.own}/?status=review"}), 403)
        self.assertEqual(self.send({"Referer": "http://evil.example/?status=review"}), 403)

    def test_a_cookie_post_naming_neither_origin_nor_referer_is_refused(self):
        self.assertEqual(self.send({"Cookie": self.cookie}), 403)
        self.assertFalse(CONTROL.scan_requested())

    def test_a_bearer_script_naming_neither_still_works(self):
        self.assertEqual(self.send({"Authorization": f"Bearer {TEST_PASSWORD}"}), 200)

    def test_origin_wins_over_referer(self):
        self.assertEqual(self.send({"Origin": "http://evil.example", "Referer": f"http://{self.own}/"}), 403)

    def test_effective_port_defaults_follow_the_scheme(self):
        triple = web.Handler._origin_triple
        self.assertEqual(triple("https", "Books.Example.net"), ("https", "books.example.net", 443))
        self.assertEqual(triple("http", "books.example.net"), ("http", "books.example.net", 80))
        self.assertEqual(triple("http", "[::1]:8686"), ("http", "::1", 8686))
        self.assertEqual(triple("https", "books.example.net:443"), triple("https", "books.example.net"))
        self.assertIsNone(triple("http", "a@b"))
        self.assertIsNone(triple("http", "host:notaport"))


class ProxiedOriginTests(OriginCase):
    PROXY = {"X-Forwarded-Host": "books.example.net", "X-Forwarded-Proto": "https"}

    def setUp(self):
        super().setUp()
        self.behind_proxy()

    def test_a_proxy_that_rewrites_host_but_forwards_the_external_origin_passes(self):
        # Host is the internal 127.0.0.1:port; the browser's origin is the public one
        self.assertEqual(self.send({**self.PROXY, "Origin": "https://books.example.net"}), 200)

    def test_the_scheme_must_match_what_the_proxy_says_the_browser_used(self):
        self.assertEqual(self.send({**self.PROXY, "Origin": "http://books.example.net"}), 403)
        self.assertEqual(self.send({"X-Forwarded-Host": "books.example.net", "Origin": "https://books.example.net"}),
                         403)  # no X-Forwarded-Proto: https is not established

    def test_an_extra_entry_in_the_forwarded_chain_does_not_widen_acceptance(self):
        chain = {**self.PROXY, "X-Forwarded-Host": "books.example.net, bogus.example"}
        self.assertEqual(self.send({**chain, "Origin": "https://bogus.example"}), 403)
        self.assertEqual(self.send({**chain, "Origin": "https://books.example.net"}), 200)

    def test_the_internal_host_header_is_not_an_acceptable_origin_behind_a_proxy(self):
        self.assertEqual(self.send({**self.PROXY, "Origin": f"http://{self.own}"}), 403)

    def test_an_untrusted_peer_cannot_borrow_forwarded_headers_for_its_origin(self):
        with mock.patch.object(CONFIG, "trusted_proxy_ips", ["10.9.9.9"]):
            self.assertEqual(self.send({**self.PROXY, "Origin": "https://books.example.net"}), 403)
            self.assertEqual(self.send({**self.PROXY, "Origin": f"http://{self.own}"}), 200)
