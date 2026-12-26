"""Telling Audiobookshelf to scan: optional, best-effort, and never a way to leak the token.

The pipeline calls into this after a book is published. Everything here has to survive ABS being
down, wrong, or absent - a conversion must never fail because the announcement did.
"""

import io
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import absscan, config, web
from audiobind.state import State

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def _answer(payload):
    return _Response(json.dumps(payload).encode())


class ScanRequestTests(unittest.TestCase):
    def setUp(self):
        self.saved = (config.CONFIG.abs_url, config.CONFIG.abs_token)
        config.CONFIG.abs_url = ""
        config.CONFIG.abs_token = ""
        config._EFFECTIVE.clear()

    def tearDown(self):
        config.CONFIG.abs_url, config.CONFIG.abs_token = self.saved
        config._EFFECTIVE.clear()

    def test_unconfigured_is_a_sentence_not_an_error(self):
        self.assertFalse(absscan.configured())
        self.assertIn("not set up", absscan.request_scan())

    def test_it_asks_every_library_to_scan(self):
        config.CONFIG.abs_url = "http://abs.local:13378/"
        config.CONFIG.abs_token = "tok"
        seen = []

        def fake(request, timeout=None):
            seen.append((request.get_method(), request.full_url, request.headers.get("Authorization")))
            if request.full_url.endswith("/api/libraries"):
                return _answer({"libraries": [{"id": "one"}, {"id": "two"}]})
            return _answer({"ok": True})

        with mock.patch.object(absscan._opener, "open", side_effect=fake):
            self.assertEqual(absscan.request_scan(), "")
        methods = [(method, url.rsplit("/", 1)[-1]) for method, url, _auth in seen]
        self.assertEqual(methods, [("GET", "libraries"), ("POST", "scan"), ("POST", "scan")])
        self.assertEqual(seen[0][2], "Bearer tok")

    def test_a_refused_token_says_so(self):
        config.CONFIG.abs_url = "http://abs.local:13378"
        config.CONFIG.abs_token = "bad"

        def fake(request, timeout=None):
            raise absscan.urllib.error.HTTPError(request.full_url, 401, "nope", {}, None)

        with mock.patch.object(absscan._opener, "open", side_effect=fake):
            self.assertIn("refused the API token", absscan.request_scan())

    def test_an_outage_is_not_a_crash(self):
        config.CONFIG.abs_url = "http://abs.local:13378"
        config.CONFIG.abs_token = "tok"
        with mock.patch.object(absscan._opener, "open", side_effect=OSError("down")):
            self.assertIn("Could not reach", absscan.request_scan())
            absscan.scan_quietly()  # and the pipeline's hook stays silent

    def test_the_hook_swallows_everything(self):
        with mock.patch.object(absscan, "request_scan", side_effect=RuntimeError("boom")):
            absscan.scan_quietly()


class SavedInSettingsTests(LiveServerCase):
    """F01: what the owner saves in Settings is what the scan uses - not only the ABS_* env vars."""

    def setUp(self):
        super().setUp()
        self.abs_saved = (config.CONFIG.abs_url, config.CONFIG.abs_token)
        config.CONFIG.abs_url = ""
        config.CONFIG.abs_token = ""
        config._EFFECTIVE.clear()
        self.addCleanup(config._EFFECTIVE.clear)

    def tearDown(self):
        config.CONFIG.abs_url, config.CONFIG.abs_token = self.abs_saved
        super().tearDown()

    def scan_calls(self):
        seen = []

        def fake(request, timeout=None):
            seen.append((request.get_method(), request.full_url, request.headers.get("Authorization")))
            if request.full_url.endswith("/api/libraries"):
                return _answer({"libraries": [{"id": "one"}]})
            return _answer({"ok": True})

        with mock.patch.object(absscan._opener, "open", side_effect=fake):
            self.assertEqual(absscan.request_scan(), "")
        return seen

    def test_a_url_and_token_saved_on_the_page_are_the_ones_used(self):
        status, _body = self.request("/api/settings", {"settings": {
            "abs_url": "http://saved-abs:13378", "abs_token": "saved-token-0123"}})
        self.assertEqual(status, 200)
        self.assertTrue(absscan.configured())
        self.assertEqual(self.scan_calls(), [
            ("GET", "http://saved-abs:13378/api/libraries", "Bearer saved-token-0123"),
            ("POST", "http://saved-abs:13378/api/libraries/one/scan", "Bearer saved-token-0123"),
        ])

    def test_a_saved_value_wins_over_the_env(self):
        config.CONFIG.abs_url = "http://env-abs:13378"
        config.CONFIG.abs_token = "env-token"
        status, _body = self.request("/api/settings", {"settings": {
            "abs_url": "http://saved-abs:13378", "abs_token": "saved-token-0123"}})
        self.assertEqual(status, 200)
        seen = self.scan_calls()
        self.assertTrue(all(url.startswith("http://saved-abs:13378/") for _m, url, _a in seen), seen)
        self.assertTrue(all(auth == "Bearer saved-token-0123" for _m, _u, auth in seen), seen)


class TestButtonTokenTests(unittest.TestCase):
    """F10: Test with the token box blank uses the saved token - only ever against the saved address."""

    def setUp(self):
        self.saved = (config.CONFIG.abs_url, config.CONFIG.abs_token)
        config.CONFIG.abs_url = "http://abs.local:13378"
        config.CONFIG.abs_token = "saved-token"
        config._EFFECTIVE.clear()
        self.sent = []

    def tearDown(self):
        config.CONFIG.abs_url, config.CONFIG.abs_token = self.saved
        config._EFFECTIVE.clear()

    def check(self, url, token=""):
        def fake(request, timeout=None):
            self.sent.append((request.full_url, request.headers.get("Authorization")))
            return _answer({"libraries": [{"name": "Books"}]})

        with mock.patch.object(absscan._opener, "open", side_effect=fake):
            return absscan.check(url, token)

    def test_a_new_address_does_not_get_the_saved_token(self):
        works, message = self.check("http://other-host:13378")
        self.assertFalse(works)
        self.assertIn("Enter the token again", message)
        self.assertEqual(self.sent, [])

    def test_the_saved_address_still_tests_with_the_saved_token(self):
        for typed in ("", "http://abs.local:13378", "HTTP://ABS.local:13378/"):
            self.sent.clear()
            self.assertEqual(self.check(typed)[0], True, typed)
            self.assertEqual([(url.lower(), auth) for url, auth in self.sent],
                             [("http://abs.local:13378/api/libraries", "Bearer saved-token")], typed)

    def test_a_typed_token_may_go_to_a_typed_address(self):
        self.assertTrue(self.check("http://other-host:13378", "typed-token")[0])
        self.assertEqual(self.sent, [("http://other-host:13378/api/libraries", "Bearer typed-token")])


class TestButtonResponseShapeTests(unittest.TestCase):
    """2026-12-17-support-14: only a real library list is a working connection.

    A reverse proxy answering HTTP 200 with its HTML login page used to read as "Connected".
    """

    def setUp(self):
        self.saved = (config.CONFIG.abs_url, config.CONFIG.abs_token)
        config.CONFIG.abs_url = "http://abs.local:13378"
        config.CONFIG.abs_token = "saved-token"
        config._EFFECTIVE.clear()

    def tearDown(self):
        config.CONFIG.abs_url, config.CONFIG.abs_token = self.saved
        config._EFFECTIVE.clear()

    def check_with(self, body: bytes):
        with mock.patch.object(absscan._opener, "open", side_effect=lambda *a, **k: _Response(body)):
            return absscan.check()

    def test_an_answer_that_is_not_a_library_list_is_not_success(self):
        for body in (b"<!doctype html><html><body>Sign in</body></html>", b"", b"null",
                     b'{"error": "login"}', b'{"libraries": "nope"}', b'"ok"', b"42"):
            works, message = self.check_with(body)
            self.assertFalse(works, body)
            self.assertIn("not with an Audiobookshelf library list", message, body)

    def test_a_real_library_list_still_connects(self):
        self.assertEqual(self.check_with(b'{"libraries": []}'),
                         (True, "Connected, but this Audiobookshelf has no libraries to scan."))
        self.assertEqual(self.check_with(b"[]"),
                         (True, "Connected, but this Audiobookshelf has no libraries to scan."))
        self.assertEqual(self.check_with(b'{"libraries": [{"id": "l1", "name": "Books"}]}'),
                         (True, "Connected. Libraries: Books"))
        self.assertEqual(self.check_with(b'[{"id": "l1", "name": "Books"}]'),
                         (True, "Connected. Libraries: Books"))

    def test_an_oversize_answer_is_not_read_whole_and_is_not_success(self):
        """audiobind-F04: a wrong address streaming a huge body must not be read into memory."""
        pad = b"x" * (3 * 1024 * 1024)  # a valid library list, padded past any sane ABS answer
        body = b'{"libraries": [{"id": "l1", "name": "Books"}], "pad": "' + pad + b'"}'
        sizes = []

        class Capped(_Response):
            def read(self, size=-1):
                sizes.append(size)
                return super().read(size)

        with mock.patch.object(absscan._opener, "open", side_effect=lambda *a, **k: Capped(body)):
            works, message = absscan.check()
        self.assertFalse(works, message)
        self.assertIn("not with an Audiobookshelf library list", message)
        self.assertTrue(sizes and all(size is not None and size >= 0 for size in sizes), sizes)
        self.assertTrue(all(size <= absscan.MAX_BODY + 1 for size in sizes), sizes)

    def test_an_answer_at_the_cap_is_still_read(self):
        name = b"B" * 100
        body = b'{"libraries": [{"id": "l1", "name": "' + name + b'"}], "pad": "'
        body += b"x" * (absscan.MAX_BODY - len(body) - 2) + b'"}'
        self.assertEqual(len(body), absscan.MAX_BODY)
        works, message = self.check_with(body)
        self.assertTrue(works, message)


class AbsTestRouteTests(LiveServerCase):
    """F07: a body that was already refused is the end of the request - not a test call with the token."""

    def test_a_malformed_body_is_refused_and_nothing_is_called(self):
        with mock.patch.object(absscan, "check", return_value=(True, "ok")) as check:
            status, body = self.request("/api/abs/test", b"{not json")
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "bad request"})
        check.assert_not_called()

    def test_a_good_body_is_still_tested(self):
        with mock.patch.object(absscan, "check", return_value=(True, "Connected")) as check:
            status, body = self.request("/api/abs/test", {"url": "http://abs.local:13378", "token": "t"})
        self.assertEqual((status, body), (200, {"ok": True, "message": "Connected"}))
        check.assert_called_once_with("http://abs.local:13378", "t")


class SettingsFieldTests(unittest.TestCase):
    """The token needs a place to live, and it must never come back out."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def page(self):
        return web.render_settings(self.state, tab="library")

    def test_the_library_tab_has_an_audiobookshelf_tile_with_both_boxes(self):
        page = self.page()
        self.assertIn("Audiobookshelf", page)
        self.assertIn('data-setting="abs_url"', page)
        self.assertIn('data-setting="abs_token"', page)
        self.assertIn("abTestAbs()", page)

    def test_a_saved_token_is_never_written_into_the_page(self):
        saved = (config.CONFIG.abs_url, config.CONFIG.abs_token)
        try:
            config.CONFIG.abs_url = "http://abs.local:13378"
            config.CONFIG.abs_token = "super-secret-token-value"
            page = self.page()
            self.assertNotIn("super-secret-token-value", page)
            self.assertIn("set - leave blank to keep it", page)
            self.assertIn("abs.local:13378", page)  # the address is not a secret
        finally:
            config.CONFIG.abs_url, config.CONFIG.abs_token = saved

    def test_the_address_must_be_a_url(self):
        with self.assertRaises(ValueError):
            config.WATCHER_TEXT_CHECKS["abs_url"][1]("abs.local:13378")
        self.assertEqual(config.WATCHER_TEXT_CHECKS["abs_url"][1]("http://abs.local:13378/"),
                         "http://abs.local:13378")


if __name__ == "__main__":
    unittest.main()
