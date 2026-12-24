"""2026-12-24-support-3: the Audiobookshelf token only ever goes to the address it was saved with.

Test refused to send the saved token to a new address, but Save accepted the address alone - a blank
token box keeps the stored token - so the next publication sent the old bearer token to the new host.
The token is now bound to its address, as the tracker session is to its origin (2026-12-20-core-2):
while the address is somewhere else it is withheld until it is typed again. And one scan reads one
settings snapshot, so a Save landing mid-scan never posts one server's library ids with another's token.
"""

import io
import json
import unittest
from unittest import mock

from audiobind import absscan, config

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase

OLD = "http://abs-old.local:13378"
NEW = "http://abs-new.example:13378"
TOKEN = "old-server-token-0123"


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


class BindingCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        self.env = (config.CONFIG.abs_url, config.CONFIG.abs_token)
        config.CONFIG.abs_url = ""
        config.CONFIG.abs_token = ""
        config._EFFECTIVE.clear()
        self.addCleanup(config._EFFECTIVE.clear)
        self.sent = []

    def tearDown(self):
        config.CONFIG.abs_url, config.CONFIG.abs_token = self.env
        super().tearDown()

    def save(self, **settings):
        status, body = self.request("/api/settings", {"settings": settings})
        self.assertEqual(status, 200, body)
        config.set_effective(self.state)

    def fake(self, request, timeout=None):
        self.sent.append((request.get_method(), request.full_url, request.headers.get("Authorization")))
        if request.full_url.endswith("/api/libraries"):
            return _Response(json.dumps({"libraries": [{"id": "lib1", "name": "Books"}]}).encode())
        return _Response(b"{}")

    def scan(self) -> str:
        with mock.patch.object(absscan._opener, "open", side_effect=self.fake):
            return absscan.request_scan()

    def bearers_to(self, host: str) -> list:
        return [auth for _method, url, auth in self.sent if url.startswith(host)]


class TestANewAddressSavedAlone(BindingCase):
    def test_the_old_token_is_not_sent_to_the_new_host(self):
        self.save(abs_url=OLD, abs_token=TOKEN)
        self.assertEqual(self.scan(), "")
        self.assertEqual(self.bearers_to(OLD), [f"Bearer {TOKEN}", f"Bearer {TOKEN}"])
        self.sent.clear()
        self.save(abs_url=NEW, abs_token="")  # what the page posts: the token box left blank
        self.assertEqual(self.state.get_meta("setting_abs_token"), TOKEN)  # still stored, only withheld
        self.assertIn("not set up", self.scan())
        self.assertEqual(self.sent, [])
        self.assertFalse(absscan.configured())
        self.assertEqual(absscan._saved(), (NEW, ""))

    def test_the_test_button_does_not_send_it_either(self):
        self.save(abs_url=OLD, abs_token=TOKEN)
        self.save(abs_url=NEW)
        with mock.patch.object(absscan._opener, "open", side_effect=self.fake):
            works, _message = absscan.check()
        self.assertFalse(works)
        self.assertEqual(self.sent, [])

    def test_typing_the_token_again_binds_it_to_the_new_address(self):
        self.save(abs_url=OLD, abs_token=TOKEN)
        self.save(abs_url=NEW)
        self.save(abs_token="new-server-token-4567")
        self.assertEqual(self.scan(), "")
        self.assertEqual(self.bearers_to(NEW), ["Bearer new-server-token-4567"] * 2)
        self.assertEqual(self.bearers_to(OLD), [])

    def test_moving_back_to_the_saved_address_sends_it_again(self):
        self.save(abs_url=OLD, abs_token=TOKEN)
        self.save(abs_url=NEW)
        self.save(abs_url=OLD + "/")
        self.assertEqual(self.scan(), "")
        self.assertEqual(self.bearers_to(OLD), [f"Bearer {TOKEN}"] * 2)

    def test_the_same_address_spelled_differently_keeps_it(self):
        self.save(abs_url=OLD, abs_token=TOKEN)
        self.save(abs_url="HTTP://ABS-OLD.local:13378/")
        self.assertEqual(absscan._saved()[1], TOKEN)

    def test_another_path_on_the_same_host_is_another_address(self):
        self.save(abs_url=OLD, abs_token=TOKEN)
        self.save(abs_url=OLD + "/other-abs")
        self.assertEqual(absscan._saved()[1], "")

    def test_a_token_saved_before_the_rule_is_bound_to_where_it_has_been_going(self):
        # an install upgraded from before 2026-12-24-support-3: both saved, no binding row
        self.state.set_meta_many({"setting_abs_url": OLD, "setting_abs_token": TOKEN})
        config.set_effective(self.state)
        self.assertEqual(absscan._saved(), (OLD, TOKEN))
        self.save(abs_url=NEW)
        self.assertEqual(absscan._saved(), (NEW, ""))

    def test_a_container_token_is_not_sent_to_an_address_saved_on_the_page(self):
        config.CONFIG.abs_url = OLD
        config.CONFIG.abs_token = TOKEN
        self.assertEqual(absscan._saved(), (OLD, TOKEN))
        self.save(abs_url=NEW)
        self.assertEqual(absscan._saved(), (NEW, ""))
        self.assertIn("not set up", self.scan())
        self.assertEqual(self.sent, [])


class TestOneScanOneSnapshot(BindingCase):
    def test_a_save_during_a_scan_does_not_split_address_and_token(self):
        self.save(abs_url=OLD, abs_token=TOKEN)
        switched = []

        def fake(request, timeout=None):
            if not switched:  # the owner saves another server while the library list is in flight
                switched.append(True)
                self.state.set_meta_many({"setting_abs_url": NEW, "setting_abs_token": "new-token-89"})
                config.set_effective(self.state)
            return self.fake(request, timeout)

        with mock.patch.object(absscan._opener, "open", side_effect=fake):
            self.assertEqual(absscan.request_scan(), "")
        self.assertEqual(self.sent, [
            ("GET", f"{OLD}/api/libraries", f"Bearer {TOKEN}"),
            ("POST", f"{OLD}/api/libraries/lib1/scan", f"Bearer {TOKEN}"),
        ])


if __name__ == "__main__":
    unittest.main()
