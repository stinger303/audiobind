"""AUDIT P2 - state integrity. One class per item; test names say the behaviour they prove."""

from unittest import mock

from audiobind import auth as auth_mod
from audiobind.config import CONFIG

try:
    from test_account_web import FAST, PASSWORD, TOKEN, USER, AccountCase
except ImportError:
    from tests.test_account_web import FAST, PASSWORD, TOKEN, USER, AccountCase


class StaleAccountChangeTests(AccountCase):
    """Item 1: a credential write only lands on the row version that was verified."""

    def setUp(self):
        super().setUp()
        self.jar_a = self.setup_account()

    def _race(self, jar, winner_payload):
        """Make the NEXT password verification be followed by a complete competing change
        (through the real endpoint) before the verifying request writes."""
        fired = []
        real = auth_mod.verify_login_password

        def verify_then_lose_the_race(given, stored):
            ok = real(given, stored)
            if not fired:
                fired.append(1)
                status, _, body = self.account(winner_payload, jar)
                self.assertEqual(status, 200, body)
            return ok

        return mock.patch.object(auth_mod, "verify_login_password", verify_then_lose_the_race)

    def test_second_of_two_interleaved_password_changes_gets_409_and_changes_nothing(self):
        winner = {"action": "password", "current": PASSWORD, "new_password": "winner password 1",
                  "confirm": "winner password 1"}
        loser = {"action": "password", "current": PASSWORD, "new_password": "loser password 2",
                 "confirm": "loser password 2"}
        with self._race(self.jar_a, winner):
            status, _, body = self.account(loser, self.jar_a)
        self.assertEqual(status, 409, body)
        self.assertIn("error", body)
        creds = self.state.get_credentials()
        self.assertTrue(auth_mod.verify_password("winner password 1", creds))
        self.assertFalse(auth_mod.verify_password("loser password 2", creds))
        self.assertEqual(creds.version, 2)  # the loser did not bump it
        # the session the winner kept is still good and still stamped with the winner's version
        self.assertEqual(self.raw("/api/state", headers=self.jar_a)[0], 200)
        self.assertEqual(auth_mod.SESSIONS.valid(self.jar_a["Cookie"].split("=", 1)[1], 2), True)

    def test_stale_rename_gets_409_and_keeps_the_winning_name(self):
        winner = {"action": "username", "current": PASSWORD, "username": "winner"}
        with self._race(self.jar_a, winner):
            status, _, body = self.account(
                {"action": "username", "current": PASSWORD, "username": "loser"}, self.jar_a
            )
        self.assertEqual(status, 409, body)
        self.assertEqual(self.state.get_credentials().username, "winner")
        self.assertEqual(self.raw("/api/state", headers=self.jar_a)[0], 200)

    def test_state_refuses_a_credential_write_for_a_version_it_no_longer_holds(self):
        before = self.state.get_credentials()
        self.assertEqual(self.state.set_password(auth_mod.hash_password("nope password 1", FAST), 99), 0)
        self.assertEqual(self.state.set_username("nope", 99), 0)
        after = self.state.get_credentials()
        self.assertEqual((after.password_hash, after.username, after.version),
                         (before.password_hash, before.username, before.version))

    def test_a_single_password_change_still_succeeds_and_keeps_this_session(self):
        status, _, body = self.account(
            {"action": "password", "current": PASSWORD, "new_password": "fresh password 1",
             "confirm": "fresh password 1"}, self.jar_a)
        self.assertEqual(status, 200, body)
        self.assertTrue(auth_mod.verify_password("fresh password 1", self.state.get_credentials()))
        self.assertEqual(self.raw("/api/state", headers=self.jar_a)[0], 200)

    def test_legacy_account_creation_cannot_overwrite_an_account_made_a_moment_ago(self):
        # a fresh database signed in with the legacy AUTH_TOKEN, no account yet
        self.state.connection.execute("DELETE FROM credentials")
        auth_mod.SESSIONS.clear()
        CONFIG.auth_token = TOKEN
        _, headers, _ = self.login("admin", TOKEN)
        jar = self.jar(headers)
        fired = []
        real = auth_mod.token_matches

        def match_then_lose_the_race(given, expected):
            ok = real(given, expected)
            if ok and not fired:
                fired.append(1)
                self.assertEqual(
                    self.state.create_credentials("first", auth_mod.hash_password("first password 1", FAST)),
                    1)
            return ok

        with mock.patch.object(auth_mod, "token_matches", match_then_lose_the_race):
            status, _, body = self.account(
                {"action": "create", "current": TOKEN, "username": USER, "new_password": PASSWORD,
                 "confirm": PASSWORD}, jar)
        self.assertEqual(status, 409, body)
        creds = self.state.get_credentials()
        self.assertEqual(creds.username, "first")
        self.assertTrue(auth_mod.verify_password("first password 1", creds))
        self.assertEqual(creds.version, 1)

    def test_legacy_account_creation_still_works_when_nobody_raced(self):
        self.state.connection.execute("DELETE FROM credentials")
        auth_mod.SESSIONS.clear()
        CONFIG.auth_token = TOKEN
        _, headers, _ = self.login("admin", TOKEN)
        jar = self.jar(headers)
        status, _, body = self.account(
            {"action": "create", "current": TOKEN, "username": USER, "new_password": PASSWORD,
             "confirm": PASSWORD}, jar)
        self.assertEqual(status, 200, body)
        self.assertEqual(self.state.get_credentials().username, USER)
        self.assertEqual(self.raw("/api/state", headers=jar)[0], 200)
