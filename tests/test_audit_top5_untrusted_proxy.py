"""AUDIT-TOP5-5: forwarded headers from an untrusted peer are ignored out loud, once per peer."""

import logging
import unittest
from unittest import mock

from audiobind import web
from audiobind.config import CONFIG


def handler(peer: str, headers: dict) -> web.Handler:
    one = web.Handler.__new__(web.Handler)
    one.client_address = (peer, 5555)
    one.headers = headers
    return one


class UntrustedForwardedHeaders(unittest.TestCase):
    def setUp(self):
        for name in ("trusted_proxy", "trusted_proxy_ips", "allowed_hosts", "allowed_hosts_set"):
            patcher = mock.patch.object(CONFIG, name, getattr(CONFIG, name))
            patcher.start()
            self.addCleanup(patcher.stop)
        CONFIG.trusted_proxy, CONFIG.trusted_proxy_ips = False, []
        # create=True: the same test runs (and fails on behaviour, not on a missing name) before the fix
        forwarders = mock.patch.object(web, "_UNTRUSTED_FORWARDERS", set(), create=True)
        forwarders.start()
        self.addCleanup(forwarders.stop)

    def warnings(self, logs) -> list[str]:
        return [r.getMessage() for r in logs.records if "X-Forwarded" in r.getMessage()]

    def test_an_untrusted_forwarder_keys_the_limit_by_its_own_address_and_warns_once(self):
        with self.assertLogs("audiobind", logging.WARNING) as logs:
            for _ in range(2):  # two identical requests
                self.assertEqual(handler("10.0.0.5", {"X-Forwarded-For": "9.9.9.9"})._client_ip(), "10.0.0.5")
            logging.getLogger("audiobind").warning("end of test")  # assertLogs needs one record anyway
        found = self.warnings(logs)
        self.assertEqual(len(found), 1, found)
        self.assertIn("10.0.0.5", found[0])
        self.assertIn("TRUSTED_PROXY", found[0])
        self.assertIn("TRUSTED_PROXY_IPS", found[0])

    def test_proxy_on_but_peer_not_listed_is_untrusted_too(self):
        CONFIG.trusted_proxy, CONFIG.trusted_proxy_ips = True, ["172.18.0.2"]
        with self.assertLogs("audiobind", logging.WARNING) as logs:
            self.assertEqual(handler("10.0.0.6", {"X-Forwarded-Host": "books"})._client_ip(), "10.0.0.6")
            logging.getLogger("audiobind").warning("end of test")
        self.assertEqual(len(self.warnings(logs)), 1)

    def test_a_trusted_proxy_still_uses_the_forwarded_hop_silently(self):
        CONFIG.trusted_proxy, CONFIG.trusted_proxy_ips = True, ["172.18.0.2"]
        with self.assertLogs("audiobind", logging.WARNING) as logs:
            self.assertEqual(handler("172.18.0.2", {"X-Forwarded-For": "1.1.1.1, 9.9.9.9"})._client_ip(),
                             "9.9.9.9")
            logging.getLogger("audiobind").warning("end of test")
        self.assertEqual(self.warnings(logs), [])

    def test_a_direct_peer_without_forwarded_headers_says_nothing(self):
        with self.assertLogs("audiobind", logging.WARNING) as logs:
            self.assertEqual(handler("10.0.0.7", {})._client_ip(), "10.0.0.7")
            logging.getLogger("audiobind").warning("end of test")
        self.assertEqual(self.warnings(logs), [])

    def test_the_refused_host_page_names_the_proxy_settings(self):
        sent = []
        for listed in (True, False):
            CONFIG.allowed_hosts, CONFIG.allowed_hosts_set = (["tower"] if listed else []), listed
            one = handler("10.0.0.8", {"Host": "books.example.net"})
            one._send = lambda status, body, *a, **k: sent.append((status, body.decode()))
            with mock.patch.object(web, "_REFUSED_HOSTS", set()), self.assertLogs("audiobind"):
                self.assertTrue(one._host_refused())
        for status, body in sent:
            self.assertEqual(status, 403)
            self.assertIn("Allowed hosts (ALLOWED_HOSTS)", body)
            self.assertTrue(body.endswith(
                " If you reach Audiobind through a reverse proxy, also set TRUSTED_PROXY and list the "
                "proxy's address in TRUSTED_PROXY_IPS."), body)


if __name__ == "__main__":
    unittest.main()
