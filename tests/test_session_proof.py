"""AB-SESSION-PROOF: a passing Test must survive Save, and the card must show it.

Fixtures only: no test here touches the network or a real tracker. Outcomes are written straight into
the state or produced by the watcher's own probe over a fake transport."""

import html as html_lib
import json
import logging
import re
import shutil
import subprocess
import time
import unittest
from unittest import mock

from audiobind import watcher, web
from audiobind.config import CONFIG

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase
from tests.tracker_cfg import make_client, tracker_cfg

CONTAINER = "container-cookie-value-0123456789"
COOKIE_A = "cookie-value-A-0123456789abcdef"
COOKIE_B = "cookie-value-B-fedcba9876543210"
NOT_SAVED = "not the one saved"  # the sentence a Test answers with in the request, never a stored state
LEFTOVER = {"session_fp": "0123456789abcdef"}  # what an older database may still carry on its record
OK_BODY = json.dumps({"data": [{"id": 1, "title": "Dune", "author_info": json.dumps({"1": "Frank Herbert"}),
                                "filetype": "m4b"}]}).encode()


class Net:
    """A fake transport that records every request."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def __call__(self, method, url, data, headers, timeout):
        self.calls.append(url)
        return self.answer


def proof(**extra) -> dict:
    """What a successful request stores (the shape ``TrackerClient.take_outcome`` returns)."""
    return {"at": time.time(), "ok": True, "rejected": False, **extra}


class ProofCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        self.cfg = tracker_cfg(CONTAINER)
        self.cfg.start()

    def tearDown(self):
        self.cfg.stop()
        super().tearDown()

    def post_settings(self, body):
        status, answer = self.request("/api/settings", body)
        self.assertEqual(status, 200, answer)

    def save(self, **settings):
        self.post_settings({"settings": settings})

    def prove(self, **extra):
        self.state.set_meta(watcher.META_SESSION, proof(**extra))
        self.assertEqual(watcher.session_state(self.state), "signed_in")  # the proof is really there first


class SaveKeepsOrForgets(ProofCase):
    """Change 1: a save forgets the verdict only when a tracker setting's effective value changed."""

    def test_a_save_of_the_value_already_in_use_keeps_signed_in(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        self.save(tracker_session=COOKIE_A)
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_a_save_with_a_blank_secret_keeps_signed_in(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        self.save(tracker_session="")  # blank means "keep what is stored"
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_a_save_of_the_container_value_while_it_is_already_in_use_keeps_signed_in(self):
        self.prove()
        self.save(tracker_session=CONTAINER)  # an override equal to the effective value: not a change
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_a_save_that_changes_the_cookie_forgets_it(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        self.save(tracker_session=COOKIE_B)
        self.assertEqual(watcher.session_state(self.state), "unknown")
        self.assertIsNone(self.state.get_meta(watcher.META_SESSION))

    def test_a_leftover_session_fp_does_not_keep_a_proof_when_a_new_cookie_is_saved(self):
        self.save(tracker_session=COOKIE_A)
        self.prove(**LEFTOVER)
        self.save(tracker_session=COOKIE_B)
        self.assertEqual(watcher.session_state(self.state), "unknown")
        self.assertIsNone(self.state.get_meta(watcher.META_SESSION))

    def test_a_proof_is_not_carried_to_a_cookie_that_changed_even_if_it_was_tested_first(self):
        # AB-SESSION-PROOF-2: nothing records which cookie a Test used, so Test-then-Save of a *different*
        # cookie forgets the verdict like any other change of the value in use
        self.save(tracker_session=COOKIE_A)
        self.prove()
        self.save(tracker_session=COOKIE_B)
        self.assertEqual(watcher.session_state(self.state), "unknown")

    def test_a_changed_cookie_and_another_changed_setting_forgets_it(self):
        self.save(tracker_session=COOKIE_A)
        self.prove(**LEFTOVER)
        self.save(tracker_session=COOKIE_B, tracker_search_category="14")
        self.assertEqual(watcher.session_state(self.state), "unknown")

    def test_reset_to_a_container_value_that_changes_the_value_forgets_a_leftover_proof(self):
        self.save(tracker_session=COOKIE_A)
        self.prove(**LEFTOVER)
        self.post_settings({"reset_keys": ["tracker_session"]})
        self.assertEqual(watcher.session_state(self.state), "unknown")

    def test_a_save_that_changes_another_tracker_key_forgets_it(self):
        self.prove()
        self.save(tracker_search_category="14")
        self.assertEqual(watcher.session_state(self.state), "unknown")

    def test_a_save_elsewhere_keeps_it(self):
        self.prove()
        self.save(watch_interval=60)
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_reset_to_the_container_value_forgets_it_when_that_changes_the_value(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        self.post_settings({"reset_keys": ["tracker_session"]})
        self.assertEqual(watcher.session_state(self.state), "unknown")

    def test_reset_keeps_it_when_the_value_does_not_change(self):
        self.save(tracker_session=CONTAINER)  # an override that equals the container value
        self.prove()
        self.post_settings({"reset_keys": ["tracker_session"]})
        self.assertIsNone(self.state.get_meta("setting_tracker_session"))  # it really was reset
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_reset_of_a_key_with_no_override_keeps_it(self):
        self.prove()
        self.post_settings({"reset_keys": ["tracker_session"]})
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_clear_forgets_it(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        self.post_settings({"clear": ["tracker_session"]})
        self.assertEqual(watcher.session_state(self.state), "unknown")


def tile_of(html: str) -> tuple[str, str]:
    """(data-status, subtitle) of the Session tile in a rendered Watcher section."""
    tile = re.search(r'<li class="ab-ov-tile[^"]*" id="ab-tile-session" data-tile="session" '
                     r'data-status="(\w+)">.*?<span class="ab-ov-sub">(.*?)</span>', html, re.S)
    assert tile, "no Session tile"
    return tile.group(1), html_lib.unescape(tile.group(2))


def connection_of(html: str) -> str:
    cell = re.search(r"<dt>Connection</dt><dd>(.*?)</dd>", html, re.S)
    assert cell, "no Connection row"
    return html_lib.unescape(re.sub(r"<[^>]+>", "", cell.group(1)))


class TheStoredVerdictIsOkOrRejected(ProofCase):
    """Change 1: the stored verdict is ``ok`` or ``rejected``; nothing in it is compared with a setting."""

    def card(self):
        html = web.render_watcher_section(self.state)
        return tile_of(html), connection_of(html)

    def test_an_accepted_request_is_green(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        (status, sub), row = self.card()
        self.assertEqual((status, row), ("green", "signed in"))
        self.assertIn("signed in", sub)

    def test_a_foreign_session_fp_still_reads_signed_in_never_amber(self):
        self.save(tracker_session=COOKIE_B)
        self.state.set_meta(watcher.META_SESSION, proof(**LEFTOVER))
        self.assertEqual(watcher.session_state(self.state), "signed_in")
        (status, sub), row = self.card()
        self.assertEqual((status, row), ("green", "signed in"))
        self.assertNotIn(NOT_SAVED, sub + row)

    def test_a_record_without_session_fp_reads_signed_in_an_old_database(self):
        self.save(tracker_session=COOKIE_B)
        self.prove()
        self.assertNotIn("session_fp", self.state.get_meta(watcher.META_SESSION))
        (status, _sub), row = self.card()
        self.assertEqual((status, row), ("green", "signed in"))

    def test_a_rejection_renders_rejected_whatever_the_record_carries(self):
        self.save(tracker_session=COOKIE_B)
        for extra in ({}, LEFTOVER):
            with self.subTest(extra=sorted(extra)):
                self.state.set_meta(watcher.META_SESSION, {"at": time.time(), "ok": False, "rejected": True,
                                                           **extra})
                self.assertEqual(watcher.session_state(self.state), "rejected")
                (status, sub), row = self.card()
                self.assertEqual(status, "amber")
                self.assertIn("rejected by the tracker", sub)
                self.assertIn("session rejected", row)

    def test_a_record_that_is_both_ok_and_rejected_is_rejected(self):
        self.state.set_meta(watcher.META_SESSION, {"at": time.time(), "ok": True, "rejected": True})
        self.assertEqual(watcher.session_state(self.state), "rejected")

    def test_no_answer_stays_unknown_whatever_the_record_carries(self):
        self.state.set_meta(watcher.META_SESSION, {"at": time.time(), "ok": False, "rejected": False,
                                                   **LEFTOVER})
        self.assertEqual(watcher.session_state(self.state), "unknown")
        self.state.set_meta(watcher.META_SESSION, ["not", "a", "record"])
        self.assertEqual(watcher.session_state(self.state), "unknown")

    def test_no_state_is_ever_unsaved(self):
        records = [None, {"ok": True}, {"ok": False}, {"rejected": True}, {"ok": True, **LEFTOVER},
                   {"rejected": True, **LEFTOVER}, {**LEFTOVER}, {}]
        for cookie in (COOKIE_A, COOKIE_B, ""):
            self.save(tracker_session=cookie)
            for rec in records:
                self.state.set_meta(watcher.META_SESSION, rec)
                self.assertIn(watcher.session_state(self.state), ("signed_in", "rejected", "unknown"))
        self.assertNotIn("unsaved", watcher.SESSION_TEXT)
        self.assertFalse(hasattr(watcher, "SESSION_UNSAVED_TEXT"))
        self.assertFalse(hasattr(watcher, "session_fingerprint"))

    def test_a_write_drops_a_leftover_session_fp(self):
        self.state.set_meta(watcher.META_SESSION, proof(**LEFTOVER))
        client = make_client(transport=Net((200, {}, OK_BODY)))
        client.search("Dune")
        watcher.record_session_outcome(self.state, client)
        self.assertNotIn("session_fp", self.state.get_meta(watcher.META_SESSION))
        self.assertEqual(watcher.session_state(self.state), "signed_in")


class TestsRecordOnlyTheVerdict(ProofCase):
    """The two Tests store ``ok`` / ``rejected`` and nothing that names the cookie they used."""

    def setUp(self):
        super().setUp()
        self.net = Net((200, {}, OK_BODY))
        self.built = []
        self.patches = [mock.patch.object(watcher, "make_tracker", side_effect=self.build),
                        mock.patch.object(watcher.WATCHER, "_client", self.build(None, record=False))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        super().tearDown()

    def build(self, route=None, record=True):
        session = (route.settings["tracker_session"] if route is not None
                   else watcher._setting("tracker_session"))
        if record:
            self.built.append(session)
        return make_client(session, transport=self.net)

    def press_failing(self, session=""):
        status, body = self.request("/api/watcher/test-session", {"session": session})
        self.assertEqual(status, 502, body)
        return body

    def press_wizard(self, session):
        from audiobind import wizard

        return wizard.test_tracker(self.state, "", session=session, settings_page=True)

    def press(self, session=""):
        status, body = self.request("/api/watcher/test-session", {"session": session})
        self.assertEqual(status, 200, body)
        return body

    def test_a_typed_value_that_is_not_saved_leaves_an_unknown_verdict_unknown(self):
        self.save(tracker_session=COOKIE_A)
        answer = self.press(COOKIE_B)
        self.assertEqual(self.built, [COOKIE_B])
        self.assertEqual((answer["ok"], answer["unsaved"]), (True, True))
        self.assertEqual(watcher.session_state(self.state), "unknown")
        self.assertIsNone(self.state.get_meta(watcher.META_SESSION))  # nothing was written at all

    def test_a_typed_value_that_is_not_saved_leaves_a_signed_in_verdict_signed_in(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        before = self.state.get_meta(watcher.META_SESSION)
        answer = self.press(COOKIE_B)
        self.assertEqual((answer["ok"], answer["unsaved"]), (True, True))
        self.assertEqual(self.state.get_meta(watcher.META_SESSION), before)  # untouched, not even rewritten

    def test_a_rejected_typed_value_that_is_not_saved_leaves_signed_in_signed_in(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        before = self.state.get_meta(watcher.META_SESSION)
        self.net.answer = (401, {}, b"")
        answer = self.press_failing(COOKIE_B)
        self.assertEqual((answer["ok"], answer["sent"], answer["unsaved"]), (False, True, True))
        self.assertIn(NOT_SAVED, answer["message"])  # the owner is not told the app's session is broken
        self.assertEqual(self.state.get_meta(watcher.META_SESSION), before)
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_a_rejected_typed_value_that_is_not_saved_leaves_an_unknown_verdict_unknown(self):
        self.save(tracker_session=COOKIE_A)
        self.net.answer = (401, {}, b"")
        answer = self.press_failing(COOKIE_B)
        self.assertEqual((answer["ok"], answer["unsaved"]), (False, True))
        self.assertIsNone(self.state.get_meta(watcher.META_SESSION))

    def test_a_working_typed_value_leaves_a_rejected_verdict_rejected(self):
        self.save(tracker_session=COOKIE_A)
        self.state.set_meta(watcher.META_SESSION, {"at": time.time(), "ok": False, "rejected": True})
        self.press(COOKIE_B)  # the typed one works; the saved one is still the rejected one
        self.assertEqual(watcher.session_state(self.state), "rejected")

    def test_whitespace_makes_a_typed_value_a_different_cookie(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        before = self.state.get_meta(watcher.META_SESSION)
        answer = self.press_wizard(COOKIE_A + " ")  # the page trims; the wizard compares what it gets
        self.assertIs(answer["unsaved"], True)
        self.assertEqual(self.state.get_meta(watcher.META_SESSION), before)

    def test_a_rejected_saved_cookie_records_rejected(self):
        self.save(tracker_session=COOKIE_A)
        self.net.answer = (401, {}, b"")
        for typed in (COOKIE_A, ""):
            watcher.WATCHER.client().backoff.ok()
            self.state.set_meta(watcher.META_SESSION, None)
            answer = self.press_failing(typed)
            self.assertEqual((answer["ok"], answer["unsaved"]), (False, False), typed)
            self.assertNotIn(NOT_SAVED, answer["message"])
            self.assertEqual(watcher.session_state(self.state), "rejected", typed)

    def test_an_accepted_saved_cookie_records_ok_from_unknown(self):
        self.save(tracker_session=COOKIE_A)
        for typed in (COOKIE_A, ""):
            self.state.set_meta(watcher.META_SESSION, None)
            self.press(typed)
            self.assertEqual(watcher.session_state(self.state), "signed_in", typed)

    def test_the_typed_value_equal_to_the_saved_one_is_signed_in(self):
        self.save(tracker_session=COOKIE_A)
        self.press(COOKIE_A)
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_a_blank_field_tests_the_saved_value_and_is_signed_in(self):
        self.save(tracker_session=COOKIE_A)
        self.press("")
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_test_then_save_of_a_changed_cookie_has_no_verdict_to_keep(self):
        # paste, Test, Save: the Test of a cookie that is not saved recorded nothing, and the Save of a
        # changed value forgets any verdict anyway
        self.press(COOKIE_A)
        self.assertEqual(watcher.session_state(self.state), "unknown")
        self.save(tracker_session=COOKIE_A)
        self.assertEqual(watcher.session_state(self.state), "unknown")

    def test_the_probe_behind_test_tracker_records_no_fingerprint(self):
        self.save(tracker_session=COOKIE_A)
        ok, _message = watcher.probe_tracker(self.state, "Dune")
        self.assertTrue(ok)
        self.assertNotIn("session_fp", self.state.get_meta(watcher.META_SESSION))
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_a_typed_value_that_differs_from_the_saved_one_answers_unsaved(self):
        self.save(tracker_session=COOKIE_A)
        answer = self.press(COOKIE_B)
        self.assertTrue(answer["ok"])
        self.assertIs(answer["unsaved"], True)
        self.assertIn(NOT_SAVED, answer["message"])
        self.assertIn("press Save", answer["message"])

    def test_a_typed_value_equal_to_the_saved_one_is_not_unsaved(self):
        self.save(tracker_session=COOKIE_A)
        answer = self.press(COOKIE_A)
        self.assertTrue(answer["ok"])
        self.assertIs(answer["unsaved"], False)

    def test_a_blank_field_is_not_unsaved(self):
        self.save(tracker_session=COOKIE_A)
        self.assertIs(self.press("")["unsaved"], False)

    def test_with_no_saved_value_at_all_a_typed_value_is_not_the_saved_one(self):
        with mock.patch.object(CONFIG, "tracker_session", ""):
            self.assertEqual(watcher._setting("tracker_session"), "")
            answer = self.press(COOKIE_B)
            self.assertTrue(answer["ok"])
            self.assertIs(answer["unsaved"], True)  # byte-compared with "", so different: nothing is recorded
            self.assertIsNone(self.state.get_meta(watcher.META_SESSION))

    def test_unsaved_is_always_present_and_a_test_that_sent_nothing_adds_no_clause(self):
        from audiobind import wizard

        self.save(tracker_session=COOKIE_A)
        self.net.answer = (401, {}, b"")
        answer = wizard.test_tracker(self.state, "", session=COOKIE_B, settings_page=True)
        self.assertEqual((answer["ok"], answer["unsaved"]), (False, True))
        self.assertIn(NOT_SAVED, answer["message"])
        with mock.patch.object(CONFIG, "tracker_url", ""):
            answer = wizard.test_tracker(self.state, "", session=COOKIE_B, settings_page=True)
        self.assertEqual((answer["ok"], answer["sent"]), (False, False))  # nothing was tested, nothing said
        self.assertNotIn(NOT_SAVED, answer["message"])
        self.assertIn("unsaved", answer)

    def test_a_test_of_the_saved_value_stores_exactly_what_a_cycle_stores(self):
        self.save(tracker_session=COOKIE_A)
        self.press(COOKIE_A)
        rec = self.state.get_meta(watcher.META_SESSION)
        self.assertEqual(sorted(rec), sorted(proof()))  # ok / rejected / at
        self.assertNotIn("unsaved", json.dumps(rec))

    def test_a_page_after_a_passing_test_on_the_saved_cookie_says_signed_in_not_unsaved(self):
        self.save(tracker_session=COOKIE_A)
        self.assertTrue(self.press(COOKIE_A)["ok"])
        html = web.render_watcher_section(self.state)
        (status, sub), row = tile_of(html), connection_of(html)
        self.assertEqual((status, row), ("green", "signed in"))
        self.assertIn("signed in", sub)
        self.assertNotIn(NOT_SAVED, html_lib.unescape(html))

    def test_a_page_after_a_test_of_an_unsaved_cookie_shows_what_it_showed_before(self):
        self.save(tracker_session=COOKIE_A)
        rejected = {"at": time.time(), "ok": False, "rejected": True}
        for start, net in ((None, (200, {}, OK_BODY)), (None, (401, {}, b"")), ("ok", (401, {}, b"")),
                           ("ok", (200, {}, OK_BODY)), ("rejected", (200, {}, OK_BODY))):
            with self.subTest(start=start, status=net[0]):
                stored = {None: None, "ok": proof(), "rejected": rejected}[start]
                self.state.set_meta(watcher.META_SESSION, stored)
                before = web.render_watcher_section(self.state)
                self.net.answer = net
                self.request("/api/watcher/test-session", {"session": COOKIE_B})
                html = web.render_watcher_section(self.state)
                self.assertEqual((tile_of(html), connection_of(html)),
                                 (tile_of(before), connection_of(before)))
                self.assertNotIn(NOT_SAVED, html_lib.unescape(html))  # the Test's own line says it, no card

    def test_no_stored_record_ever_contains_session_fp_after_a_write(self):
        self.save(tracker_session=COOKIE_A)
        for session in (COOKIE_A, ""):  # a Test of an unsaved cookie writes nothing, so it cannot clean up
            self.state.set_meta(watcher.META_SESSION, proof(**LEFTOVER))
            self.press(session)
            self.assertNotIn("session_fp", self.state.get_meta(watcher.META_SESSION), session)
        self.state.set_meta(watcher.META_SESSION, proof(**LEFTOVER))
        watcher.probe_tracker(self.state, "Dune")
        self.assertNotIn("session_fp", self.state.get_meta(watcher.META_SESSION))


NOT_USED = ("saved, not used yet, so it is unknown whether the tracker accepts it · press Test")


class TheCardEndpoint(ProofCase):
    """Change 3, server side: GET /api/watcher carries the Session block as data, the very one the page
    draws from the same stored outcome."""

    def setUp(self):
        super().setUp()
        self.save(tracker_session=COOKIE_B)

    def fetch(self):
        status, body = self.request("/api/watcher")
        self.assertEqual(status, 200)
        return body["session_card"]

    def store(self, **rec):
        self.state.set_meta(watcher.META_SESSION, {"at": time.time(), "ok": True, "rejected": False, **rec})

    def test_each_state_and_the_card_matches_the_rendered_block(self):
        cases = {
            "unknown": (None, "amber", NOT_USED),
            "signed_in": ({}, "green", "signed in · the last tracker request was accepted"),
            "signed_in (leftover session_fp)": (LEFTOVER, "green",
                                                "signed in · the last tracker request was accepted"),
            "rejected": ({"ok": False, "rejected": True}, "amber",
                         "rejected by the tracker, so every search fails until you paste a fresh one"),
        }
        for state, (rec, status, subtitle) in cases.items():
            with self.subTest(state=state):
                self.state.set_meta(watcher.META_SESSION, None)
                if rec is not None:
                    self.store(**rec)
                card = self.fetch()
                self.assertEqual((card["state"], card["status"], card["subtitle"]),
                                 (state.split(" ")[0], status, subtitle))  # the label may carry a note
                self.assertEqual(card["word"], {"green": "Ready", "amber": "Needs a look"}[status])
                self.assertEqual(card["warn"], state == "rejected")
                html = web.render_watcher_section(self.state)
                self.assertEqual(tile_of(html), (card["status"], card["subtitle"]))
                self.assertEqual(connection_of(html), card["connection"])

    def test_the_unknown_sentence_is_unchanged(self):
        self.assertEqual(self.fetch()["subtitle"], NOT_USED)


NODE = shutil.which("node")

#: a stub of just the DOM the redraw touches: elements with classList, dataset, textContent and children
DOM_STUB = r"""
class El {
  constructor(tag, cls) { this.tag = tag; this.cls = new Set(cls || []); this.dataset = {}; this.kids = [];
    this._text = ''; this.next = null; this.className = ''; this.disabled = false; }
  get classList() { const c = this.cls; return {add: (...n) => n.forEach(x => c.add(x)),
    remove: (...n) => n.forEach(x => c.delete(x))}; }
  get textContent() { return this.kids.length ? this.kids.map(k => k.textContent).join('') : this._text; }
  set textContent(v) { this._text = v; this.kids = []; }
  get nextElementSibling() { return this.next; }
  appendChild(k) { this.kids.push(k); }
  querySelector(sel) { return this.find[sel] || null; }
  querySelectorAll(sel) { return this.all[sel] || []; }
}
const dt = new El('dt'); dt._text = 'Connection';
const dd = new El('dd'); dd._text = 'not checked yet'; dt.next = dd;
const word = new El('span', ['ab-ov-word']); word._text = 'Needs a look';
const sub = new El('span', ['ab-ov-sub']); sub._text = 'old subtitle';
const tile = new El('li', ['ab-ov-tile', 'ab-ov-amber']); tile.dataset.status = 'amber';
tile.find = {'.ab-ov-word': word, '.ab-ov-sub': sub};
tile.all = {'.ab-watch-grid dt': [dt]};
const fb = new El('span'); const btn = new El('button');
const other = new El('li', ['ab-ov-tile', 'ab-ov-amber']);
other._text = 'untouched'; other.dataset.status = 'amber';
const byId = {'ab-tile-session': tile, 'ab-test-session-fb': fb, 'ab-test-session': btn};
const document = {getElementById: id => byId[id] || null, querySelector: () => null,
                  createElement: tag => new El(tag)};
const location = {href: ''};
const calls = [];
"""


class TheCardRedrawsInPlace(unittest.TestCase):
    """Change 3, page side: run the page's own functions on a stubbed DOM and a stubbed fetch."""

    @staticmethod
    def source(name: str) -> str:
        script = web.WATCHER_SCRIPT
        start = script.index(f"function {name}(")
        return script[start:script.index("\n}\n", start) + 3]

    def run_js(self, tests_answer: dict, tests_status: int, card: dict | None,
               card_status: int = 200) -> dict:
        card_body = {"session_card": card} if card else {}
        driver = f"""
const answers = {{post: {{status: {tests_status}, body: {json.dumps(tests_answer)}}},
                  get: {{status: {card_status}, body: {json.dumps(card_body)}}}}};
function fetch(url, opts) {{
  calls.push((opts && opts.method || 'GET') + ' ' + url);
  const a = (opts && opts.method === 'POST') ? answers.post : answers.get;
  return Promise.resolve({{status: a.status, ok: a.status < 400, json: () => Promise.resolve(a.body)}});
}}
{self.source("abRefreshSessionCard")}
{self.source("abTestSession")}
abTestSession();
setTimeout(() => console.log(JSON.stringify({{
  calls, cls: [...tile.cls], status: tile.dataset.status, word: word.textContent, sub: sub.textContent,
  conn: dd.textContent, warn: dd.kids.length ? dd.kids[0].cls.has('warn') || dd.kids[0].className : false,
  fb: fb.textContent, fbClass: fb.className, other: [...other.cls], btnDisabled: btn.disabled}})), 50);
"""
        done = subprocess.run([NODE, "-"], input=DOM_STUB + driver, capture_output=True, text=True,
                              timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_a_pass_turns_the_card_green_in_place(self):
        card = {"state": "signed_in", "status": "green", "word": "Ready", "warn": False,
                "subtitle": "signed in · the last tracker request was accepted", "connection": "signed in"}
        said = {"ok": True, "message": "Signed in. The search answered with 25 results."}
        out = self.run_js(said, 200, card)
        self.assertEqual(out["calls"], ["POST /api/watcher/test-session", "GET /api/watcher"])
        self.assertEqual((out["status"], out["word"], out["conn"]), ("green", "Ready", "signed in"))
        self.assertEqual(out["sub"], card["subtitle"])
        self.assertIn("ab-ov-green", out["cls"])
        self.assertIn("ab-ov-done", out["cls"])
        self.assertNotIn("ab-ov-amber", out["cls"])
        self.assertEqual(out["fb"], "Signed in. The search answered with 25 results.")
        self.assertEqual(out["other"], ["ab-ov-tile", "ab-ov-amber"])  # no other block is touched
        self.assertFalse(out["btnDisabled"])

    @unittest.skipUnless(NODE, "node is not installed")
    def test_a_typed_cookie_that_works_but_is_not_saved_says_so_in_the_feedback_only(self):
        card = {"state": "signed_in", "status": "green", "word": "Ready", "warn": False,
                "subtitle": "signed in · the last tracker request was accepted", "connection": "signed in"}
        words = "That cookie works, but it is not the one saved \u2014 press Save to use it."
        said = {"ok": True, "unsaved": True, "message": words}
        out = self.run_js(said, 200, card)
        self.assertEqual(out["fb"], words)  # the server's own sentence, shown as it came
        self.assertIn("ab-good", out["fbClass"])
        self.assertEqual((out["status"], out["conn"], out["sub"]), ("green", "signed in", card["subtitle"]))
        self.assertEqual(out["calls"], ["POST /api/watcher/test-session", "GET /api/watcher"])
        plain = self.run_js({"ok": True, "unsaved": False, "message": "Signed in."}, 200, card)
        self.assertEqual(plain["fb"], "Signed in.")  # the saved value: a plain success

    @unittest.skipUnless(NODE, "node is not installed")
    def test_a_failure_shows_the_failure_state_the_same_way(self):
        card = {"state": "rejected", "status": "amber", "word": "Needs a look", "warn": True,
                "subtitle": "rejected by the tracker, so every search fails until you paste a fresh one",
                "connection": "session rejected - paste a fresh cookie in Settings > Watcher"}
        out = self.run_js({"ok": False, "message": "the tracker rejected the session cookie"}, 502, card)
        self.assertEqual(out["calls"], ["POST /api/watcher/test-session", "GET /api/watcher"])
        self.assertEqual(out["sub"], card["subtitle"])
        self.assertEqual(out["conn"], card["connection"])
        self.assertTrue(out["warn"])
        self.assertIn("ab-bad", out["fbClass"])
        self.assertEqual(out["fb"], "the tracker rejected the session cookie")

    @unittest.skipUnless(NODE, "node is not installed")
    def test_a_refresh_that_fails_leaves_the_card_and_the_tests_own_answer(self):
        said = {"ok": True, "message": "Signed in. The search answered with 2 results."}
        out = self.run_js(said, 200, None, card_status=500)
        self.assertEqual(out["status"], "amber")
        self.assertEqual(out["sub"], "old subtitle")
        self.assertEqual(out["fb"], "Signed in. The search answered with 2 results.")
        self.assertIn("ab-good", out["fbClass"])

    def test_the_tracker_test_button_refreshes_the_card_too(self):
        self.assertIn("if (target === 'tracker') return abRefreshSessionCard();", web.WATCHER_SCRIPT)


class TheCookieIsNotInTheRecord(ProofCase):
    def test_it_is_not_in_the_status_the_page_or_the_log(self):
        self.save(tracker_session=COOKIE_A)
        self.prove()
        records = []

        class Catch(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        handler, root = Catch(level=logging.DEBUG), logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        try:
            status = json.dumps(watcher.WATCHER.status(self.state))
            _http_status, body = self.request("/api/watcher")
            page = web.render_watcher_section(self.state) + web.render_settings(self.state, "watcher")
            self.request("/api/watcher/test-session", {"session": ""})  # a Test that may fail: still no leak
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
        for where, text in (("status", status), ("api", json.dumps(body)), ("page", page),
                            ("log", "\n".join(records))):
            self.assertNotIn(COOKIE_A, text, where)


if __name__ == "__main__":
    unittest.main()
