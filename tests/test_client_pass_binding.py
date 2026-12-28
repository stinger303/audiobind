"""2026-12-26-web-2: a download-client password only ever goes to the address it was saved with.

A write credential could save ``qbit_url`` alone - a blank password box keeps the stored password - and
press Test: make_qbit() paired the new address with the saved password and login() posted it there, a
password the API otherwise never shows. Each client password is now bound to its client's address, as
the tracker session (2026-12-20-core-2) and the Audiobookshelf token (2026-12-24-support-3) are: while
the address points somewhere else the password is withheld - nothing is sent - until it is typed again.
"""

import base64
import urllib.parse
from unittest import mock

from audiobind import config, watcher, wizard
from audiobind.clients import qbittorrent
from audiobind.config import CONFIG

try:
    from test_audit_p6_apikeys import ApiKeyCase, bearer
except ImportError:
    from tests.test_audit_p6_apikeys import ApiKeyCase, bearer

OLD = "http://qbit.lan:8080"
EVIL = "http://attacker.example:8080"
USER = "owner"
PASSWORD = "qbit-owner-password-0815"
FRESH = "a-fresh-password-for-the-new-host"

CLIENT_FIELDS = ("download_client", "qbit_url", "qbit_user", "qbit_pass", "deluge_url", "deluge_pass",
                 "transmission_url", "transmission_user", "transmission_pass", "rtorrent_url",
                 "rtorrent_user", "rtorrent_pass")


class BindingCase(ApiKeyCase):
    def setUp(self):
        super().setUp()
        saved = {name: getattr(CONFIG, name) for name in CLIENT_FIELDS}
        self.addCleanup(lambda: [setattr(CONFIG, name, value) for name, value in saved.items()])
        for name in CLIENT_FIELDS:
            setattr(CONFIG, name, "")
        CONFIG.download_client = "qbittorrent"
        config._EFFECTIVE.clear()
        self.addCleanup(config._EFFECTIVE.clear)
        self.sent = []  # (url the client posts to, the form it posts)

        def post(client, path, body, content_type):
            self.sent.append((client.url + path, body.decode("utf-8", "replace")))
            return 200, b"Fails."

        patcher = mock.patch.object(qbittorrent.QbitClient, "_post", post)
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, token=None, **settings):
        headers = bearer(token) if token else None
        status, body = self.request("/api/settings", {"settings": settings}, headers=headers)
        self.assertEqual(status, 200, body)
        config.set_effective(self.state)

    def press_test(self, token=None):
        headers = bearer(token) if token else None
        _status, body = self.request("/api/watcher/test-qbit", {}, headers=headers)
        return body

    def passwords_sent_to(self, host: str) -> list:
        return [urllib.parse.parse_qs(form).get("password", [""])[0]
                for url, form in self.sent if url.startswith(host)]


class TestAWriteKeyMovesTheAddress(BindingCase):
    def test_the_saved_password_is_not_posted_to_the_new_host(self):
        self.save(qbit_url=OLD, qbit_user=USER, qbit_pass=PASSWORD)  # the owner, signed in
        self.press_test()
        self.assertEqual(self.passwords_sent_to(OLD), [PASSWORD])
        self.sent.clear()
        token = self.make("script", "write")
        self.save(token, qbit_url=EVIL, qbit_pass="")  # the address alone; the box left blank
        self.assertEqual(self.state.get_meta("setting_qbit_pass"), PASSWORD)  # stored, only withheld
        body = self.press_test(token)
        self.assertFalse(body["ok"])
        self.assertIn("different address", body["message"])
        self.assertNotIn(PASSWORD, str(body))
        self.assertEqual(self.sent, [])  # nothing at all reached the new host
        self.assertEqual(watcher.make_qbit()._password, "")

    def test_the_watcher_cycle_client_does_not_carry_it_either(self):
        self.save(qbit_url=OLD, qbit_user=USER, qbit_pass=PASSWORD)
        self.save(qbit_url=EVIL)
        client = watcher.make_client()
        self.assertEqual((client.url, client._password), (EVIL, ""))
        with self.assertRaises(qbittorrent.QbitError):
            client.login()
        self.assertEqual(self.sent, [])

    def test_a_container_password_is_not_sent_to_an_address_saved_on_the_page(self):
        CONFIG.qbit_url, CONFIG.qbit_user, CONFIG.qbit_pass = OLD, USER, PASSWORD
        self.assertEqual(watcher.make_qbit()._password, PASSWORD)
        self.save(self.make("script", "write"), qbit_url=EVIL)
        self.assertEqual(watcher.make_qbit()._password, "")
        self.press_test()
        self.assertEqual(self.sent, [])

    def test_typing_the_password_again_binds_it_to_the_new_address(self):
        self.save(qbit_url=OLD, qbit_user=USER, qbit_pass=PASSWORD)
        self.save(qbit_url=EVIL)
        self.save(qbit_pass=FRESH)
        self.press_test()
        self.assertEqual(self.passwords_sent_to(EVIL), [FRESH])
        self.assertEqual(self.passwords_sent_to(OLD), [])

    def test_moving_back_to_the_saved_address_sends_it_again(self):
        self.save(qbit_url=OLD, qbit_user=USER, qbit_pass=PASSWORD)
        self.save(qbit_url=EVIL)
        self.save(qbit_url=OLD + "/")
        self.press_test()
        self.assertEqual(self.passwords_sent_to(OLD), [PASSWORD])

    def test_the_same_address_spelled_differently_keeps_it(self):
        self.save(qbit_url=OLD, qbit_user=USER, qbit_pass=PASSWORD)
        self.save(qbit_url="HTTP://QBIT.lan:8080/")
        self.assertEqual(watcher.make_qbit()._password, PASSWORD)

    def test_another_port_or_scheme_is_another_address(self):
        self.save(qbit_url=OLD, qbit_user=USER, qbit_pass=PASSWORD)
        for moved in ("http://qbit.lan:9090", "https://qbit.lan:8080", OLD + "/other"):
            self.save(qbit_url=moved)
            self.assertEqual(watcher.make_qbit()._password, "", moved)

    def test_a_reset_to_the_container_address_withholds_it_too(self):
        CONFIG.qbit_url = EVIL  # a stale container value the owner had overridden
        self.save(qbit_url=OLD, qbit_user=USER, qbit_pass=PASSWORD)
        status, body = self.request("/api/settings", {"reset_keys": ["qbit_url"]})
        self.assertEqual(status, 200, body)
        config.set_effective(self.state)
        self.assertEqual(watcher.make_qbit()._password, "")

    def test_the_settings_page_says_not_set_rather_than_set(self):
        self.save(qbit_url=OLD, qbit_user=USER, qbit_pass=PASSWORD)
        self.assertEqual(config.setting_effective("qbit_pass"), PASSWORD)
        self.save(qbit_url=EVIL)
        self.assertEqual(config.setting_effective("qbit_pass"), "")
        self.assertTrue(config.secret_withheld("qbit_pass"))


class TestAResetRestoresTheContainerSecretForTheContainerAddress(BindingCase):
    """2026-12-28-web-1: a reset of the secret restored the container's password and bound it to the
    address saved at that moment - one a write credential had just chosen - and Test then posted it there."""

    def setUp(self):
        super().setUp()
        CONFIG.qbit_url, CONFIG.qbit_user, CONFIG.qbit_pass = OLD, USER, PASSWORD

    def reset(self, keys, token=None):
        headers = bearer(token) if token else None
        status, body = self.request("/api/settings", {"reset_keys": keys}, headers=headers)
        self.assertEqual(status, 200, body)
        config.set_effective(self.state)

    def test_a_write_key_that_moves_the_address_and_resets_the_password_gets_nothing(self):
        token = self.make("script", "write")
        self.save(token, qbit_url=EVIL)
        self.reset(["qbit_pass"], token)
        self.assertEqual(watcher.make_qbit()._password, "")
        self.assertTrue(config.secret_withheld("qbit_pass"))
        body = self.press_test(token)
        self.assertFalse(body["ok"])
        self.assertNotIn(PASSWORD, str(body))
        self.assertEqual(self.sent, [])

    def test_resetting_the_address_too_sends_it_to_the_container_address(self):
        token = self.make("script", "write")
        self.save(token, qbit_url=EVIL)
        self.reset(["qbit_url", "qbit_pass"], token)
        self.press_test()
        self.assertEqual(self.passwords_sent_to(OLD), [PASSWORD])
        self.assertEqual(self.passwords_sent_to(EVIL), [])

    def test_a_reset_at_the_container_address_sends_it(self):
        self.save(qbit_pass=FRESH)
        self.reset(["qbit_pass"])
        self.press_test()
        self.assertEqual(self.passwords_sent_to(OLD), [PASSWORD])

    def test_the_same_container_address_saved_on_the_page_keeps_it(self):
        self.save(qbit_url=OLD + "/", qbit_pass=FRESH)
        self.reset(["qbit_pass"])
        self.assertEqual(watcher.make_qbit()._password, PASSWORD)

    def test_moving_back_to_the_container_address_sends_it_again(self):
        self.save(qbit_url=EVIL)
        self.reset(["qbit_pass"])
        self.assertEqual(watcher.make_qbit()._password, "")
        self.save(qbit_url=OLD)
        self.assertEqual(watcher.make_qbit()._password, PASSWORD)

    def test_with_no_container_address_it_is_withheld_wherever_one_is_saved(self):
        CONFIG.qbit_url = ""
        self.save(qbit_url=EVIL)
        self.reset(["qbit_pass"])
        self.assertEqual(watcher.make_qbit()._password, "")
        self.save(qbit_url=OLD)
        self.assertEqual(watcher.make_qbit()._password, "")
        self.save(qbit_pass=FRESH)  # typing it binds it again
        self.assertEqual(watcher.make_qbit()._password, FRESH)

    def test_the_tracker_session_and_the_abs_token_follow_the_same_rule(self):
        cases = (("tracker_url", "tracker_session", "https://tracker.example", "https://evil.example"),
                 ("abs_url", "abs_token", "http://abs.lan:13378", "http://evil.example:13378"))
        for url_key, secret_key, container_url, evil_url in cases:
            with self.subTest(secret=secret_key), \
                    mock.patch.object(CONFIG, url_key, container_url), \
                    mock.patch.object(CONFIG, secret_key, "container-secret-4711"):
                config.save_settings(self.state, {url_key: evil_url})
                config.save_settings(self.state, {secret_key: None})
                config.set_effective(self.state)
                self.assertEqual(config.setting_effective(secret_key), "")
                config.save_settings(self.state, {url_key: None})
                config.set_effective(self.state)
                self.assertEqual(config.setting_effective(secret_key), "container-secret-4711")


class TestTheOtherClients(BindingCase):
    def basic_password(self, client) -> str:
        header = client._auth.get("Authorization", "")
        return base64.b64decode(header.split(" ", 1)[1]).decode().split(":", 1)[1] if header else ""

    def test_deluge(self):
        self.save(download_client="deluge", deluge_url="http://deluge.lan:8112", deluge_pass=PASSWORD)
        self.assertEqual(watcher.make_client()._password, PASSWORD)
        self.save(deluge_url="http://attacker.example:8112")
        self.assertEqual(watcher.make_client()._password, "")
        report = watcher.probe_qbit_report()
        self.assertEqual((report["ok"], report["kind"]), (False, "auth"))

    def test_transmission(self):
        self.save(download_client="transmission", transmission_url="http://tr.lan:9091/transmission/rpc",
                  transmission_user=USER, transmission_pass=PASSWORD)
        self.assertEqual(self.basic_password(watcher.make_client()), PASSWORD)
        self.save(transmission_url="http://attacker.example:9091/transmission/rpc")
        self.assertEqual(self.basic_password(watcher.make_client()), "")

    def test_rtorrent_scgi(self):
        self.save(download_client="rtorrent", rtorrent_url="scgi://rt.lan:5000", rtorrent_user=USER,
                  rtorrent_pass=PASSWORD)
        self.assertEqual(self.basic_password(watcher.make_client()), PASSWORD)
        self.save(rtorrent_url="scgi://attacker.example:5000")
        self.assertEqual(self.basic_password(watcher.make_client()), "")
        self.save(rtorrent_url="scgi://RT.lan:5000")
        self.assertEqual(self.basic_password(watcher.make_client()), PASSWORD)

    def test_a_move_of_one_client_leaves_the_others_bound_where_they_were(self):
        self.save(qbit_url=OLD, qbit_user=USER, qbit_pass=PASSWORD,
                  deluge_url="http://deluge.lan:8112", deluge_pass="deluge-pass")
        self.save(qbit_url=EVIL)
        self.assertEqual(config.setting_effective("deluge_pass"), "deluge-pass")


class TestTheSetupGuidesLoopbackSave(BindingCase):
    LAN = "http://192.168.5.2:8080"
    LOOP = "http://127.0.0.1:8080"

    def answers(self, client, path, body, content_type):
        self.sent.append((client.url + path, body.decode("utf-8", "replace")))
        if client.url.startswith(self.LAN):
            raise qbittorrent.QbitError("qBittorrent could not be reached", kind=qbittorrent.UNAVAILABLE)
        return 200, b"Fails."

    def test_the_password_follows_the_address_the_guide_saves(self):
        self.save(qbit_url=self.LAN, qbit_user=USER, qbit_pass=PASSWORD)
        with mock.patch.object(qbittorrent.QbitClient, "_post", lambda client, *a: self.answers(client, *a)):
            answer = wizard.test_client(self.state)
        self.assertEqual(answer["saved_url"], self.LOOP)
        config.set_effective(self.state)
        self.assertEqual(config.setting_effective("qbit_url"), self.LOOP)
        self.assertEqual(watcher.make_qbit()._password, PASSWORD)  # still usable at the saved address

    def test_a_withheld_password_does_not_follow(self):
        self.save(qbit_url=OLD, qbit_user=USER, qbit_pass=PASSWORD)
        self.save(qbit_url=self.LAN)  # moved: withheld
        rows = config.session_binding_write({"qbit_url": self.LOOP}, follow=("qbit_pass",))
        self.assertNotIn("qbit_pass_binding", rows)  # the binding to OLD stays as it is
        self.state.set_meta_many({"setting_qbit_url": self.LOOP, **rows})
        config.set_effective(self.state)
        self.assertEqual(watcher.make_qbit()._password, "")


class TestOneSnapshot(BindingCase):
    def test_address_and_password_come_from_the_same_published_map(self):
        self.save(qbit_url=OLD, qbit_user=USER, qbit_pass=PASSWORD)
        with mock.patch.object(watcher, "_setting", side_effect=AssertionError("read one at a time")):
            client = watcher.make_qbit()
        self.assertEqual((client.url, client._password), (OLD, PASSWORD))


class TestClientAddress(BindingCase):
    def test_shapes(self):
        self.assertEqual(config.client_address("HTTP://Qbit.LAN:8080/"), "http://qbit.lan:8080")
        self.assertEqual(config.client_address("http://qbit.lan"), "http://qbit.lan:80")
        self.assertEqual(config.client_address("scgi://RT:5000"), "scgi://rt:5000")
        self.assertEqual(config.client_address("scgi://rt"), "")
        self.assertEqual(config.client_address(""), "")
