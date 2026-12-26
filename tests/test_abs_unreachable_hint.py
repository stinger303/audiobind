"""audiobind-F06: "could not reach Audiobookshelf" only blames the VPN when there is a VPN.

Every connection failure used to end with "This container shares the VPN's network namespace, which
blocks the LAN" - so a typo'd host, a stopped ABS or a wrong port on a plain install got a confident,
wrong diagnosis. The sentence now needs evidence: a tun or WireGuard interface (link type
ARPHRD_NONE, 65534) in the container's own network namespace, which is what ``network_mode:
"service:gluetun"`` gives it. Every failure still says what to check.
"""

import os
import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import absscan


def _down(request, timeout=None):
    raise absscan.urllib.error.URLError("refused")


class UnreachableHintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.net = pathlib.Path(self.tmp.name)
        patches = (
            mock.patch.object(absscan, "_NET", str(self.net)),
            mock.patch.object(absscan, "_saved", return_value=("http://abs.local:13378", "tok")),
            mock.patch.object(absscan._opener, "open", side_effect=_down),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def interface(self, name, link_type):
        (self.net / name).mkdir()
        (self.net / name / "type").write_text(f"{link_type}\n", encoding="ascii")

    def messages(self):
        works, tested = absscan.check()
        self.assertFalse(works)
        return tested, absscan.request_scan()

    def test_a_plain_network_gets_the_generic_step_and_no_vpn_diagnosis(self):
        self.interface("lo", 772)
        self.interface("eth0", 1)
        # kernel tunnel devices that exist without any VPN (ipip / sit modules loaded), and the plain
        # file the bonding driver leaves in the same directory - none of them is the VPN
        self.interface("tunl0", 768)
        self.interface("sit0", 776)
        (self.net / "bonding_masters").write_text("\n", encoding="ascii")
        for message in self.messages():
            with self.subTest(message=message):
                self.assertIn("Could not reach", message)
                self.assertIn(absscan.UNREACHABLE, message)
                self.assertNotIn("VPN", message)
                self.assertNotIn("172.17.0.1", message)

    def test_no_interface_list_at_all_is_no_evidence(self):
        os.rmdir(self.net)
        for message in self.messages():
            with self.subTest(message=message):
                self.assertIn(absscan.UNREACHABLE, message)
                self.assertNotIn("VPN", message)

    def test_a_tunnel_in_this_namespace_names_the_docker_bridge(self):
        self.interface("eth0", 1)
        for name, link_type in (("tun0", 65534), ("wg0", 65534), ("vpn9", 65534)):
            with self.subTest(interface=name):
                self.interface(name, link_type)
                for message in self.messages():
                    self.assertIn(absscan.UNREACHABLE, message)
                    self.assertIn(absscan.VIA_HOST, message)
                    self.assertIn("172.17.0.1", message)
                (self.net / name / "type").unlink()
                (self.net / name).rmdir()

    def test_the_vpn_sentence_still_names_the_working_address(self):
        self.assertIn("172.17.0.1", absscan.VIA_HOST)
        self.assertIn("blocks the LAN", absscan.VIA_HOST)
        self.assertIn("check", absscan.UNREACHABLE.lower())


if __name__ == "__main__":
    unittest.main()
