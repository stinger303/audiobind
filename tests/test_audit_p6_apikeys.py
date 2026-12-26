"""AUDIT-P6: API credentials - named, revocable, scoped, stored only as a hash.

A script no longer has to hold the owner's password. A credential is authorised by its scope, not by
being the owner: ``read`` never reaches a mutation route, ``write`` mutates library/control/settings but
never the account or the credentials, and the owner (session, or the deprecated password Bearer) is
unchanged. Revoking works on the very next request.
"""

import inspect
import logging
import pathlib
import re
import unittest
from unittest import mock

from audiobind import auth as auth_mod
from audiobind import web
from audiobind.config import CONFIG
from audiobind.control import CONTROL
from audiobind.state import UnitState

try:
    from live import TEST_PASSWORD, LiveServerCase
except ImportError:
    from tests.live import TEST_PASSWORD, LiveServerCase

JSON = {"Content-Type": "application/json"}


def bearer(token: str) -> dict:
    return {**JSON, "Authorization": f"Bearer {token}"}


class ApiKeyCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(auth_mod, "ITERATIONS", 1000)  # these tests are not about hashing cost
        patcher.start()
        self.addCleanup(patcher.stop)
        for table in (auth_mod.LIMITER, auth_mod.BEARERS, auth_mod.API_KEY_PROOFS,
                      auth_mod.LEGACY_BEARER_WARNINGS):
            table.clear()
        self.addCleanup(CONTROL.resume)
        self.state.save(UnitState(path="Author/Book", status="review"))

    def tearDown(self):
        for table in (auth_mod.LIMITER, auth_mod.BEARERS, auth_mod.API_KEY_PROOFS,
                      auth_mod.LEGACY_BEARER_WARNINGS):
            table.clear()
        super().tearDown()

    def code(self, token, path, payload=None) -> int:
        """The status a Bearer ``token`` gets for a POST (a GET when ``payload`` is None)."""
        return self.request(path, payload, headers=bearer(token))[0]

    def make(self, label="monitor", scope="read") -> str:
        """Create a credential the way the Settings form does (session + password); returns the token."""
        status, body = self.request(
            "/api/credentials", {"label": label, "scope": scope, "current": TEST_PASSWORD})
        self.assertEqual(status, 200, body)
        return body["token"]


class CreateUseRevokeTests(ApiKeyCase):
    def test_a_credential_works_then_fails_at_once_after_revoke(self):
        token = self.make("uptime", "write")
        status, _ = self.request("/api/state", headers=bearer(token))
        self.assertEqual(status, 200)
        status, _ = self.request("/api/state", headers=bearer(token))  # the proven-secret path too
        self.assertEqual(status, 200)
        (key,) = self.state.list_api_keys()
        status, body = self.request("/api/credentials/revoke", {"id": key.key_id})
        self.assertEqual((status, body), (200, {"ok": True}))
        for _ in range(2):
            status, _ = self.request("/api/state", headers=bearer(token))
            self.assertEqual(status, 401)
        self.assertEqual(self.state.list_api_keys(), [])

    def test_revoking_one_leaves_the_others(self):
        first, second = self.make("one"), self.make("two")
        self.request("/api/state", headers=bearer(first))
        keys = {k.label: k for k in self.state.list_api_keys()}
        self.request("/api/credentials/revoke", {"id": keys["one"].key_id})
        self.assertEqual(self.request("/api/state", headers=bearer(first))[0], 401)
        self.assertEqual(self.request("/api/state", headers=bearer(second))[0], 200)

    def test_revoking_a_missing_credential_is_a_404(self):
        status, body = self.request("/api/credentials/revoke", {"id": "0" * 16})
        self.assertEqual(status, 404)
        self.assertIn("error", body)

    def test_last_used_is_recorded(self):
        token = self.make()
        self.assertIsNone(self.state.list_api_keys()[0].last_used_at)
        self.request("/api/state", headers=bearer(token))
        self.assertIsNotNone(self.state.list_api_keys()[0].last_used_at)

    def test_wrong_secret_or_unknown_id_is_401_and_counts_towards_the_lockout(self):
        token = self.make()
        self.assertEqual(self.request("/api/state", headers=bearer(token[:-3] + "xyz"))[0], 401)
        self.assertEqual(self.request("/api/state", headers=bearer("abk_" + "0" * 16 + "_nope"))[0], 401)
        self.assertEqual(self.request("/api/state", headers=bearer("abk_malformed"))[0], 401)
        self.assertTrue(auth_mod.LIMITER.blocked("127.0.0.1") is False)
        for _ in range(auth_mod.FAIL_LIMIT):
            self.request("/api/state", headers=bearer(token[:-3] + "xyz"))
        self.assertEqual(self.request("/api/state", headers=bearer(token))[0], 429)

    def test_creating_needs_the_current_password_a_label_and_a_scope(self):
        status, _ = self.request("/api/credentials", {"label": "x", "scope": "read", "current": "wrong"})
        self.assertEqual(status, 403)
        for payload in ({"label": "", "scope": "read"}, {"label": "x", "scope": "admin"},
                        {"label": "x" * 65, "scope": "read"}, {"label": "a\nb", "scope": "write"}):
            status, body = self.request("/api/credentials", {**payload, "current": TEST_PASSWORD})
            self.assertEqual(status, 400, payload)
            self.assertTrue(body["error"])
        self.assertEqual(self.state.list_api_keys(), [])

    def test_the_credentials_are_capped(self):
        for n in range(auth_mod.API_KEY_LIMIT):
            self.make(f"k{n}")
        status, body = self.request("/api/credentials", {"label": "one more", "scope": "read",
                                                         "current": TEST_PASSWORD})
        self.assertEqual(status, 409)
        self.assertIn("Revoke", body["error"])

    def test_the_create_response_is_not_cacheable(self):
        import json
        import urllib.request

        req = urllib.request.Request(
            self.base + "/api/credentials", method="POST", headers=JSON,
            data=json.dumps({"label": "x", "scope": "read", "current": TEST_PASSWORD}).encode())
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.headers["Cache-Control"], "no-store")


class ScopeTests(ApiKeyCase):
    def test_read_may_read(self):
        token = self.make("r", "read")
        for path in ("/api/state", "/api/units", "/api/series", "/api/wishlist", "/api/watcher"):
            self.assertEqual(self.request(path, headers=bearer(token))[0], 200, path)

    def test_read_cannot_mutate_and_nothing_changes(self):
        token = self.make("r", "read")
        before = self.state.get_meta_many(["paused", "dry_run"])
        attempts = (
            ("/api/control", {"action": "pause"}),
            ("/api/control", {"action": "dry_run", "value": True}),
            ("/api/settings", {"reset": True}),
            ("/api/unit", {"path": "Author/Book", "action": "delete", "confirm": True}),
            ("/api/wishlist/remove", {"asin": "B000TEST01"}),
            ("/api/series/prefer", {}),
            ("/api/watcher/test-qbit", {}),
            ("/api/hardcover/test", {}),
            ("/api/overview/check", {"tile": "x"}),
            ("/api/discover/recommendations", {"action": "refresh"}),
            ("/api/nonexistent", {}),
        )
        for path, payload in attempts:
            status, body = self.request(path, payload, headers=bearer(token))
            self.assertEqual(status, 403, path)
            self.assertIn("error", body, path)
        self.assertFalse(CONTROL.paused)
        self.assertEqual(self.state.get_meta_many(["paused", "dry_run"]), before)
        self.assertIsNotNone(self.state.get("Author/Book"))

    def test_read_cannot_touch_the_account_or_credentials_or_sessions(self):
        token = self.make("r", "read")
        self.assertEqual(self.request("/api/account", {"action": "password"}, headers=bearer(token))[0], 403)
        new = {"label": "x", "scope": "write", "current": TEST_PASSWORD}
        self.assertEqual(self.code(token, "/api/credentials", new), 403)
        self.assertEqual(self.request("/api/credentials", headers=bearer(token))[0], 403)  # GET
        (key,) = self.state.list_api_keys()
        self.assertEqual(self.code(token, "/api/credentials/revoke", {"id": key.key_id}), 403)
        self.assertEqual(len(self.state.list_api_keys()), 1)
        # no cookie is sent and /logout is not an /api/ route: a Bearer cannot end the owner's session
        self.request("/logout", {}, headers=bearer(token), raw=True)
        self.assertEqual(self.request("/api/state")[0], 200)  # the owner's session is still good

    def test_no_credential_gets_the_account_settings_panel(self):
        """2026-12-19-web-9: the Account panel names the owner and lists the credentials; it is the owner's
        alone, however the tab is spelt. The other panels stay plain reads."""
        username = self.state.get_credentials().username
        for scope in ("read", "write"):
            token = self.make(scope, scope)
            for target in ("/api/settings-panel?tab=account", "/api/settings-panel/?tab=account",
                           "/api/settings-panel?tab=%20Account%20", "/api/settings-panel?tab=ACCOUNT",
                           "/api/settings-panel?tab=account&tab=library"):
                status, body = self.request(target, headers=bearer(token), raw=True)
                self.assertEqual(status, 403, (scope, target))
                self.assertNotIn(username.encode(), body, (scope, target))
                self.assertNotIn(b'class="ab-key', body, (scope, target))
            status, body = self.request("/api/settings-panel?tab=library", headers=bearer(token), raw=True)
            self.assertEqual(status, 200, scope)
        status, body = self.request("/api/settings-panel?tab=account", raw=True)  # the owner's session
        self.assertEqual(status, 200)
        self.assertIn(username.encode(), body)
        self.assertIn(b'class="ab-key', body)  # the markers the refusals were checked for are real

    def test_write_may_mutate_library_control_and_settings(self):
        token = self.make("w", "write")
        status, _ = self.request("/api/control", {"action": "pause"}, headers=bearer(token))
        self.assertEqual(status, 200)
        self.assertTrue(CONTROL.paused)
        status, _ = self.request("/api/control", {"action": "resume"}, headers=bearer(token))
        self.assertEqual(status, 200)
        self.assertFalse(CONTROL.paused)
        status, _ = self.request("/api/control", {"action": "sort", "column": "scan", "direction": "asc"},
                                 headers=bearer(token))
        self.assertEqual(status, 200)
        self.assertEqual(self.request("/api/settings", {"settings": {}}, headers=bearer(token))[0], 200)
        # a unit action goes through (a bad action is the handler's 400, not the scope's 403)
        status = self.code(token, "/api/unit", {"path": "Author/Book", "action": "nonsense"})
        self.assertNotEqual(status, 403)

    def test_write_cannot_manage_the_account_or_credentials(self):
        token = self.make("w", "write")
        (key,) = self.state.list_api_keys()
        before = self.state.get_credentials()
        status, body = self.request(
            "/api/account", {"action": "password", "current": TEST_PASSWORD, "new_password": "another-pass-1",
                             "confirm": "another-pass-1"}, headers=bearer(token))
        self.assertEqual(status, 403)
        self.assertIn("owner", body["error"])
        self.assertEqual(self.state.get_credentials(), before)
        new = {"label": "esc", "scope": "write", "current": TEST_PASSWORD}
        self.assertEqual(self.code(token, "/api/credentials", new), 403)
        self.assertEqual(self.code(token, "/api/credentials/revoke", {"id": key.key_id}), 403)
        self.assertEqual([k.key_id for k in self.state.list_api_keys()], [key.key_id])

    def test_no_credential_can_point_the_abs_test_at_an_address(self):
        """audiobind-F14: the ABS test calls whatever URL the body names and reports reachability - an
        internal-network probe for a leaked token. Credentials get 403 and nothing is called out."""
        target = {"url": "http://10.0.0.5:22", "token": "x"}
        with mock.patch("audiobind.absscan.check", return_value=(False, "Could not reach")) as check:
            for scope in ("write", "read"):
                status, body = self.request("/api/abs/test", target, headers=bearer(self.make(scope, scope)))
                self.assertEqual(status, 403, scope)
                self.assertIn("owner", body["error"])
                self.assertEqual(self.code(self.make(scope + "2", scope), "/api/abs/test", {}), 403, scope)
            check.assert_not_called()
            # the signed-in owner's Settings button still tests
            self.assertEqual(self.request("/api/abs/test", target)[0], 400)
            check.assert_called_once_with("http://10.0.0.5:22", "x")
        self.assertEqual(web.route_scope("POST", "/api/abs/test"), auth_mod.OWNER)

    def test_a_route_nobody_classified_is_refused_to_credentials(self):
        token = self.make("w", "write")
        self.assertEqual(self.request("/api/some-new-route", {}, headers=bearer(token))[0], 403)

    def test_the_owner_session_is_not_scoped(self):
        for path, payload in (("/api/control", {"action": "pause"}), ("/api/control", {"action": "resume"})):
            self.assertEqual(self.request(path, payload)[0], 200)

    def test_scope_matrix(self):
        allows = auth_mod.scope_allows
        self.assertTrue(allows("read", "read"))
        self.assertFalse(allows("read", "write"))
        self.assertTrue(allows("write", "read"))
        self.assertTrue(allows("write", "write"))
        for held in ("read", "write", "", "admin"):
            self.assertFalse(allows(held, auth_mod.OWNER), held)
        for needed in ("read", "write", auth_mod.OWNER):
            self.assertTrue(allows(auth_mod.OWNER, needed))
        self.assertFalse(allows("write", "bogus"))


class RouteTableTests(unittest.TestCase):
    def test_every_post_route_do_post_serves_is_classified(self):
        source = inspect.getsource(web.Handler.do_POST)
        literals = set(re.findall(r'"(/api/[^"]+)"', source))
        # routes named by a constant (a dict of routes, or one route)
        for name in set(re.findall(r"path (?:==|in) ([A-Z_]+(?:\.[A-Za-z_]+)?)\b", source)):
            value = eval(name, vars(web))  # noqa: S307 - names taken from do_POST's own source
            literals |= set(value) if isinstance(value, dict) else {value}
        literals.discard("/api/unit/")  # the prefix of /api/unit/<anything>, classified as /api/unit
        self.assertGreater(len(literals), 20)
        missing = sorted(p for p in literals if p not in web.ROUTE_SCOPES)
        self.assertEqual(missing, [], "route(s) served by do_POST with no scope in web.ROUTE_SCOPES")

    def test_the_table_only_uses_known_scopes(self):
        self.assertEqual(set(web.ROUTE_SCOPES.values()), {"write", auth_mod.OWNER})
        self.assertEqual(web.route_scope("GET", "/api/state"), "read")
        self.assertEqual(web.route_scope("HEAD", "/api/units?x=1"), "read")
        self.assertEqual(web.route_scope("GET", "/api/credentials"), auth_mod.OWNER)
        self.assertEqual(web.route_scope("POST", "/api/unit/anything"), "write")
        self.assertEqual(web.route_scope("POST", "/api/control/"), "write")
        self.assertEqual(web.route_scope("POST", "/api/account"), auth_mod.OWNER)
        self.assertEqual(web.route_scope("POST", "/api/never-heard-of-it"), auth_mod.OWNER)
        # 2026-12-19-web-9: the Settings fragment's scope follows its ?tab=
        self.assertEqual(web.route_scope("GET", "/api/settings-panel?tab=account"), auth_mod.OWNER)
        self.assertEqual(web.route_scope("HEAD", "/api/settings-panel/?tab=Account"), auth_mod.OWNER)
        self.assertEqual(web.route_scope("GET", "/api/settings-panel?tab=library"), "read")
        self.assertEqual(web.route_scope("GET", "/api/settings-panel"), "read")

    def test_no_account_credential_or_auth_route_is_below_owner(self):
        for path, scope in web.ROUTE_SCOPES.items():
            if "account" in path or "credential" in path or "login" in path or "logout" in path:
                self.assertEqual(scope, auth_mod.OWNER, path)


class StorageTests(ApiKeyCase):
    def test_only_a_hash_is_stored_and_the_secret_is_never_logged(self):
        with self.assertLogs("audiobind", level="DEBUG") as logs:
            logging.getLogger("audiobind").info("sentinel")  # assertLogs needs at least one record
            token = self.make("stored", "write")
            self.request("/api/state", headers=bearer(token))
            self.request("/api/state", headers=bearer(token[:-2] + "zz"))  # a wrong attempt is logged too
            self.request("/api/control", {"action": "pause"}, headers=bearer(self.make("ro", "read")))
        key_id, secret = auth_mod.parse_api_key(token)
        for record in logs.output:
            self.assertNotIn(secret, record)
        self.assertTrue(any(key_id in line for line in logs.output))  # the public id is what we log
        row = next(k for k in self.state.list_api_keys() if k.label == "stored")
        self.assertNotEqual(row.secret_hash, secret)
        self.assertEqual(row.algo, auth_mod.ALGO)
        self.assertEqual(len(bytes.fromhex(row.salt)), auth_mod.SALT_BYTES)
        self.assertTrue(auth_mod.verify_api_key(secret, row))
        self.assertFalse(auth_mod.verify_api_key(secret + "x", row))
        self.assertNotIn(secret, repr(row))
        # nowhere in the database files, WAL included
        self.state.connection.execute("PRAGMA wal_checkpoint(FULL)")
        for path in pathlib.Path(self.state.path).parent.iterdir():
            if path.is_file():
                self.assertNotIn(secret.encode(), path.read_bytes(), path.name)
                self.assertNotIn(token.encode(), path.read_bytes(), path.name)

    def test_the_page_lists_credentials_without_the_secret(self):
        token = self.make("kitchen monitor", "read")
        _, secret = auth_mod.parse_api_key(token)
        status, body = self.request("/settings?tab=account", headers={}, raw=True)
        page = body.decode()
        self.assertEqual(status, 200)
        self.assertIn("kitchen monitor", page)
        self.assertIn("never used", page)
        self.assertIn("created ", page)
        self.assertIn('data-on-click="abKeyRevoke(this)"', page)
        self.assertNotIn(secret, page)
        self.request("/api/state", headers=bearer(token))
        page = self.request("/settings?tab=account", headers={}, raw=True)[1].decode()
        self.assertIn("last used ", page)
        self.assertNotIn("never used", page)

    def test_the_script_asks_before_revoking(self):
        self.assertRegex(web.ACCOUNT_SCRIPT, r"function abKeyRevoke[\s\S]*?confirm\(")
        self.assertIn("/api/credentials/revoke", web.ACCOUNT_SCRIPT)


class LegacyBearerTests(ApiKeyCase):
    def test_the_account_password_as_bearer_still_works_and_warns(self):
        with self.assertLogs("audiobind", level="WARNING") as logs:
            status, _ = self.request("/api/state", headers=bearer(TEST_PASSWORD))
            self.assertEqual(status, 200)
            status, _ = self.request("/api/state", headers=bearer(TEST_PASSWORD))  # proven-password path
            self.assertEqual(status, 200)
        warnings = [line for line in logs.output if "deprecated" in line]
        self.assertEqual(len(warnings), 1, logs.output)  # once per client per window, not per request
        self.assertNotIn(TEST_PASSWORD, "\n".join(logs.output))
        self.assertIn("API credential", warnings[0])

    def test_the_legacy_bearer_keeps_owner_powers(self):
        status, _ = self.request("/api/control", {"action": "pause"}, headers=bearer(TEST_PASSWORD))
        self.assertEqual(status, 200)
        status, _ = self.request("/api/account", {"action": "password", "current": "wrong"},
                                 headers=bearer(TEST_PASSWORD))
        self.assertEqual(status, 403)  # reaches the handler (its own wrong-password refusal), not the scope's
        self.assertNotIn("owner", self.request("/api/account", {"action": "password", "current": "wrong"},
                                               headers=bearer(TEST_PASSWORD))[1]["error"])

    def test_an_api_credential_does_not_warn(self):
        token = self.make()
        with self.assertNoLogs("audiobind", level="WARNING"):
            self.assertEqual(self.request("/api/state", headers=bearer(token))[0], 200)

    def test_the_warning_is_rate_limited_per_client(self):
        now = [0.0]
        warn = auth_mod.WarnOnce(every=600, clock=lambda: now[0])
        self.assertTrue(warn.due("a"))
        self.assertFalse(warn.due("a"))
        self.assertTrue(warn.due("b"))
        now[0] = 601
        self.assertTrue(warn.due("a"))


class TokenShapeTests(unittest.TestCase):
    def test_a_token_round_trips(self):
        token, key_id, hashed = auth_mod.new_api_key(iterations=1000)
        self.assertTrue(token.startswith(auth_mod.API_KEY_PREFIX))
        parsed = auth_mod.parse_api_key(token)
        self.assertEqual(parsed[0], key_id)
        self.assertTrue(auth_mod.verify_password(parsed[1], hashed))
        self.assertNotIn(parsed[1], repr(hashed))

    def test_what_is_not_a_token_is_not_parsed(self):
        for text in ("", "abk_", "abk_short_x", "abk_" + "g" * 16 + "_x", "abk_" + "0" * 16, "password123",
                     "abk_" + "0" * 16 + "_"):
            self.assertIsNone(auth_mod.parse_api_key(text), text)


class LegacyAuthTokenTests(ApiKeyCase):
    """Before an account exists, the legacy AUTH_TOKEN signs scripts in as it always did."""

    signed_in = False

    def test_auth_token_bearer_is_unchanged_and_there_is_no_credentials_panel(self):
        saved = CONFIG.auth_token
        CONFIG.auth_token = "legacy-token-value"
        self.addCleanup(setattr, CONFIG, "auth_token", saved)
        self.assertEqual(self.request("/api/state", headers=bearer("legacy-token-value"))[0], 200)
        self.assertEqual(web.render_api_keys_section(self.state), "")


if __name__ == "__main__":
    unittest.main()
