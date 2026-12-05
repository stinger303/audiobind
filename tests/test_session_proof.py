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

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase
from tests.tracker_cfg import make_client, tracker_cfg

CONTAINER = "container-cookie-value-0123456789"
COOKIE_A = "cookie-value-A-0123456789abcdef"
COOKIE_B = "cookie-value-B-fedcba9876543210"
UNSAVED = "this cookie works, but it is not the one saved \u2014 press Save to use it"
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

    def test_a_proof_earned_on_another_cookie_is_forgotten_when_a_new_one_is_saved(self):
        self.save(tracker_session=COOKIE_A)
        self.prove(session_fp=watcher.session_fingerprint(COOKIE_A))
        self.save(tracker_session=COOKIE_B)
        self.assertEqual(watcher.session_state(self.state), "unknown")
        self.assertIsNone(self.state.get_meta(watcher.META_SESSION))

    def test_a_proof_earned_on_the_cookie_being_saved_is_kept(self):
        # Test a pasted value, then Save exactly it: the value did change, but the proof was earned on it
        self.save(tracker_session=COOKIE_A)
        self.state.set_meta(watcher.META_SESSION, proof(session_fp=watcher.session_fingerprint(COOKIE_B)))
        self.save(tracker_session=COOKIE_B)
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_that_proof_is_not_carried_across_another_changed_setting(self):
        self.save(tracker_session=COOKIE_A)
        self.state.set_meta(watcher.META_SESSION, proof(session_fp=watcher.session_fingerprint(COOKIE_B)))
        # the request it was earned on changed too
        self.save(tracker_session=COOKIE_B, tracker_search_category="14")
        self.assertEqual(watcher.session_state(self.state), "unknown")

    def test_reset_to_a_container_value_the_proof_was_earned_on_keeps_it(self):
        self.save(tracker_session=COOKIE_A)
        self.state.set_meta(watcher.META_SESSION, proof(session_fp=watcher.session_fingerprint(CONTAINER)))
        self.post_settings({"reset_keys": ["tracker_session"]})
        self.assertEqual(watcher.session_state(self.state), "signed_in")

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


class TheFingerprintDecidesTheCard(ProofCase):
    """Change 2: a proof earned on another value than the one in use is amber and says so."""

    def card(self):
        html = web.render_watcher_section(self.state)
        return tile_of(html), connection_of(html)

    def test_a_proof_on_the_value_in_use_is_green(self):
        self.save(tracker_session=COOKIE_A)
        self.prove(session_fp=watcher.session_fingerprint(COOKIE_A))
        (status, sub), row = self.card()
        self.assertEqual((status, row), ("green", "signed in"))
        self.assertIn("signed in", sub)

    def test_a_proof_on_another_value_is_amber_and_says_so_never_green(self):
        self.save(tracker_session=COOKIE_B)
        self.state.set_meta(watcher.META_SESSION, proof(session_fp=watcher.session_fingerprint(COOKIE_A)))
        self.assertEqual(watcher.session_state(self.state), "unsaved")
        (status, sub), row = self.card()
        self.assertEqual(status, "amber")
        self.assertEqual(sub, UNSAVED)
        self.assertEqual(row, UNSAVED)
        self.assertNotIn("signed in", sub + row)

    def test_the_same_proof_without_a_fingerprint_is_green_an_old_database(self):
        self.save(tracker_session=COOKIE_B)
        self.prove()  # no session_fp: recorded by a real cycle, or before this change
        (status, _sub), row = self.card()
        self.assertEqual((status, row), ("green", "signed in"))

    def test_a_rejection_renders_rejected_whatever_the_fingerprint(self):
        self.save(tracker_session=COOKIE_B)
        for fp in ("", watcher.session_fingerprint(COOKIE_A), watcher.session_fingerprint(COOKIE_B)):
            with self.subTest(fp=bool(fp)):
                extra = {"session_fp": fp} if fp else {}
                self.state.set_meta(watcher.META_SESSION, {"at": time.time(), "ok": False, "rejected": True,
                                                           **extra})
                self.assertEqual(watcher.session_state(self.state), "rejected")
                (status, sub), row = self.card()
                self.assertEqual(status, "amber")
                self.assertIn("rejected by the tracker", sub)
                self.assertIn("session rejected", row)

    def test_no_answer_stays_unknown_whatever_the_fingerprint(self):
        self.state.set_meta(watcher.META_SESSION, {"at": time.time(), "ok": False, "rejected": False,
                                                   "session_fp": watcher.session_fingerprint(COOKIE_A)})
        self.assertEqual(watcher.session_state(self.state), "unknown")

    def test_a_cycle_records_no_fingerprint(self):
        client = make_client(transport=Net((200, {}, OK_BODY)))
        client.search("Dune")
        watcher.record_session_outcome(self.state, client)
        self.assertNotIn("session_fp", self.state.get_meta(watcher.META_SESSION))


class TestsRecordTheValueTheyTried(ProofCase):
    """The two Tests tell ``record_session_outcome`` which cookie they used."""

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

    def press(self, session=""):
        status, body = self.request("/api/watcher/test-session", {"session": session})
        self.assertEqual(status, 200, body)

    def test_a_typed_value_that_is_not_saved_proves_itself_not_the_saved_one(self):
        self.save(tracker_session=COOKIE_A)
        self.press(COOKIE_B)
        self.assertEqual(self.built, [COOKIE_B])
        self.assertEqual(watcher.session_state(self.state), "unsaved")
        self.save(tracker_session=COOKIE_B)  # Save what was proven: the proof now describes the value in use
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_the_typed_value_equal_to_the_saved_one_is_signed_in(self):
        self.save(tracker_session=COOKIE_A)
        self.press(COOKIE_A)
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_a_blank_field_tests_the_saved_value_and_is_signed_in(self):
        self.save(tracker_session=COOKIE_A)
        self.press("")
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_test_then_save_then_the_card_is_green(self):
        # the owner's own order: paste, Test, Save
        self.press(COOKIE_A)
        self.assertEqual(watcher.session_state(self.state), "unsaved")
        self.save(tracker_session=COOKIE_A)
        self.assertEqual(watcher.session_state(self.state), "signed_in")

    def test_the_probe_behind_test_tracker_proves_the_value_in_use(self):
        self.save(tracker_session=COOKIE_A)
        ok, _message = watcher.probe_tracker(self.state, "Dune")
        self.assertTrue(ok)
        self.assertEqual(self.state.get_meta(watcher.META_SESSION)["session_fp"],
                         watcher.session_fingerprint(COOKIE_A))
        self.assertEqual(watcher.session_state(self.state), "signed_in")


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
        fp_a, fp_b = watcher.session_fingerprint(COOKIE_A), watcher.session_fingerprint(COOKIE_B)
        cases = {
            "unknown": (None, "amber", NOT_USED),
            "signed_in": ({"session_fp": fp_b}, "green", "signed in · the last tracker request was accepted"),
            "unsaved": ({"session_fp": fp_a}, "amber", UNSAVED),
            "rejected": ({"ok": False, "rejected": True}, "amber",
                         "rejected by the tracker, so every search fails until you paste a fresh one"),
        }
        for state, (rec, status, subtitle) in cases.items():
            with self.subTest(state=state):
                self.state.set_meta(watcher.META_SESSION, None)
                if rec is not None:
                    self.store(**rec)
                card = self.fetch()
                self.assertEqual((card["state"], card["status"], card["subtitle"]), (state, status, subtitle))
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


class TheFingerprintIsNotTheValue(ProofCase):
    def test_it_is_not_the_cookie_holds_none_of_it_and_goes_with_the_verdict(self):
        fp = watcher.session_fingerprint(COOKIE_A)
        self.assertEqual(len(fp), 16)
        self.assertNotIn(fp, COOKIE_A)
        self.assertNotIn(COOKIE_A, fp)
        self.assertNotEqual(fp, watcher.session_fingerprint(COOKIE_B))
        self.assertEqual(fp, watcher.session_fingerprint(COOKIE_A))  # stable
        self.assertEqual(watcher.session_fingerprint(""), "")
        self.save(tracker_session=COOKIE_A)
        self.prove(session_fp=fp)
        self.save(tracker_session=COOKIE_B)  # forgotten with the verdict, in the one call
        self.assertIsNone(self.state.get_meta(watcher.META_SESSION))

    def test_it_is_not_in_the_status_the_page_or_the_log(self):
        fp = watcher.session_fingerprint(COOKIE_A)
        self.save(tracker_session=COOKIE_A)
        self.prove(session_fp=fp)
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
            self.assertNotIn(fp, text, where)
            self.assertNotIn(COOKIE_A, text, where)


if __name__ == "__main__":
    unittest.main()
