"""2026-12-26-web-3: a settings write computes the secret bindings from the database snapshot it commits on.

An address-only save used to compute the binding from the published override map, before the write took
the database lock. A second save that stored a new session for the original host in between was then
overwritten by a binding for the OLD session, and a fingerprint that disagreed with the stored secret let
the new session through to the changed host. Now the binding is computed inside the write's transaction,
and a secret whose fingerprint disagrees with its binding is withheld."""

import threading
from unittest import mock

from audiobind import config, watcher
from audiobind.config import CONFIG

try:
    from test_session_origin_binding import FRESH, BindingCase
    from test_wizard_step4 import COOKIE
except ImportError:
    from tests.test_session_origin_binding import FRESH, BindingCase
    from tests.test_wizard_step4 import COOKIE

ORIGIN = "https://tracker.example:443"


class TestASaveRacingAnotherSave(BindingCase):
    def test_a_session_saved_mid_way_through_an_address_save_is_not_sent_to_the_new_host(self):
        with mock.patch.object(CONFIG, "tracker_session", COOKIE):
            # the container's session, never bound, going to the saved tracker address
            self.configure(tracker_session="")
            self.state.set_meta("setting_tracker_session", None)
            self.state.set_meta(config.SESSION_BINDING_META, None)
            self.assertEqual(self.sent_cookie(), f"sid={COOKIE}")

            real = watcher.tracker_effective_values
            raced = []

            def tracker_effective_values(*args, **kwargs):
                values = real(*args, **kwargs)
                if not raced:
                    raced.append(True)
                    # the other request: a fresh session typed for the ORIGINAL host commits now, after this
                    # save read the published settings and before it writes
                    binding = {"origin": ORIGIN, "fp": config._session_fingerprint(FRESH)}
                    self.state.set_meta_many({"setting_tracker_session": FRESH,
                                              config.SESSION_BINDING_META: binding})
                return values

            with mock.patch.object(watcher, "tracker_effective_values", tracker_effective_values):
                self.save({"tracker_url": "https://other.example"})
            self.assertEqual(raced, [True])

            self.assertEqual(self.state.get_meta("setting_tracker_session"), FRESH)
            self.assertEqual(self.state.get_meta(config.SESSION_BINDING_META),
                             {"origin": ORIGIN, "fp": config._session_fingerprint(FRESH)})
            self.assertEqual(self.sent_cookie(), "")
            config.set_effective(self.state)
            self.assertEqual(config.setting_effective("tracker_session"), "")
            self.assertTrue(config.secret_withheld("tracker_session"))
            # the fresh session still goes to the host it was typed for
            self.save({"tracker_url": "https://tracker.example"})
            self.assertEqual(self.sent_cookie(), f"sid={FRESH}")

    def test_the_binding_is_computed_while_the_write_holds_the_database(self):
        self.configure()
        real = config.session_binding_write
        seen = []

        def binding_write(*args, **kwargs):
            other = threading.Thread(target=self.state.set_meta_many,
                                     args=({"setting_tracker_session": FRESH},), daemon=True)
            other.start()
            other.join(0.3)
            seen.append((self.state.connection.in_transaction, other.is_alive()))
            seen.append(other)
            return real(*args, **kwargs)

        with mock.patch.object(config, "session_binding_write", binding_write):
            config.save_settings(self.state, {"tracker_url": "https://other.example"})
        (in_transaction, blocked), other = seen
        other.join(5)
        self.assertTrue(in_transaction)
        self.assertTrue(blocked, "another write landed between the binding's read and its write")
        self.assertFalse(other.is_alive())
        self.assertEqual(self.state.get_meta("setting_tracker_url"), "https://other.example")


class TestAFingerprintThatDisagrees(BindingCase):
    URL = "http://host.example:8080/abs"

    def overrides(self, key, secret, bound):
        url_key, _meta, slot, address = config._SECRET_BINDINGS[key]
        return {key: secret, url_key: self.URL,
                slot: {"origin": address(self.URL), "fp": config._session_fingerprint(bound)}}

    def test_a_secret_that_is_not_the_bound_one_is_withheld_even_at_the_bound_address(self):
        for key in config._SECRET_BINDINGS:
            with self.subTest(key=key):
                self.assertEqual(config._bound_secret(key, "S-ONE", self.overrides(key, "S-ONE", "S-ONE")),
                                 "S-ONE")
                mismatched = self.overrides(key, "S-TWO", "S-ONE")
                self.assertEqual(config._bound_secret(key, "S-TWO", mismatched), "")

    def test_a_write_that_does_not_carry_the_secret_never_rebinds_a_mismatched_one(self):
        for key in config._SECRET_BINDINGS:
            url_key = config._SECRET_BINDINGS[key][0]
            with self.subTest(key=key):
                before = self.overrides(key, "S-TWO", "S-ONE")
                self.assertEqual(config.session_binding_write({url_key: self.URL}, before=before), {})
