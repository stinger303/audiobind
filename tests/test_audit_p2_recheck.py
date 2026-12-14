"""AUDIT P2 item 4 - a re-check notice is cleared only by an acknowledgement of what was displayed."""

import json
import re
import urllib.request

from audiobind import web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.state import State, UnitState

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase

BOOKS = ("A/One", "A/Two", "A/Three")


class RecheckAckCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        for path in BOOKS:
            self.state.save(UnitState(path=path, status="review", title=path.split("/")[1],
                                      detail=json.dumps({"reopen": True})))

    def flagged(self):
        return {p: bool(json.loads(self.state.get(p).detail).get("reopen")) for p in BOOKS}

    def rev(self, path):
        return State.reopen_rev(self.state.get(path).updated_at)

    def ack(self, path, rev, headers=None):
        return self.request("/api/recheck-ack", {"path": path, "rev": rev}, headers)


class RenderIsReadOnlyTests(RecheckAckCase):
    def test_rendering_a_page_with_several_pending_notices_clears_none_of_them(self):
        page = web.render(self.state, "review")
        # the rows ask for their window again; no window is built by the page
        self.assertEqual(page.count(' data-reopen="1"'), 3)
        self.assertEqual(page.count('class="dd"'), 0)
        windows = render_with_details(self.state, "review")
        self.assertEqual(windows.count(' data-reopen="1"'), 6)  # three rows + the three windows opened after
        self.assertEqual(self.flagged(), dict.fromkeys(BOOKS, True))

    def test_the_page_names_each_notice_with_the_revision_it_shows(self):
        page = render_with_details(self.state, "review")
        for path in BOOKS:
            self.assertIn(f'data-path="{path}" data-open-tab="', page)
            self.assertIn(f'data-reopen-rev="{self.rev(path)}"', page)

    def test_a_head_request_clears_nothing(self):
        req = urllib.request.Request(self.base + "/?status=review", method="HEAD")
        with urllib.request.urlopen(req, timeout=10) as response:
            self.assertEqual(response.status, 200)
        self.settle()
        self.assertEqual(self.flagged(), dict.fromkeys(BOOKS, True))

    def test_a_get_of_the_page_and_a_deep_link_clear_nothing_by_themselves(self):
        for path in ("/?status=review", "/?book=A/Two", "/?open=A/Three"):
            status, body = self.request(path, raw=True)
            self.assertEqual(status, 200)
            self.assertIn(b'data-reopen="1"', body)
        self.assertEqual(self.flagged(), dict.fromkeys(BOOKS, True))

    def test_the_browser_acknowledges_when_it_opens_a_book_window_not_when_it_builds_the_page(self):
        script = web.SCRIPT
        self.assertRegex(script, r"function abAckRecheck\(section\)")
        # the one place a window opens calls it, after the panel is on screen
        opener = script[script.index("function abOpenBook(row, ev, tab)"):]
        opener = opener[:opener.index("return section;")]
        self.assertIn("abAckRecheck(section);", opener)
        self.assertTrue(re.search(r"fetch\('/api/recheck-ack'", script))


class AcknowledgementTests(RecheckAckCase):
    def test_acknowledging_one_book_leaves_the_others_pending(self):
        status, body = self.ack("A/Two", self.rev("A/Two"))
        self.assertEqual((status, body["cleared"]), (200, True))
        self.assertEqual(self.flagged(), {"A/One": True, "A/Two": False, "A/Three": True})

    def test_a_deep_linked_book_is_the_only_one_acknowledged(self):
        status, body = self.request("/?book=A/Three", raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(self.flagged(), dict.fromkeys(BOOKS, True))  # the page itself acknowledges nothing
        # the window the deep link opens is fetched, and it names the revision it shows
        status, body = self.request("/api/detail?path=A%2FThree", raw=True)
        self.assertEqual(status, 200)
        shown = re.search(
            r'data-path="A/Three" data-open-tab="\w+" data-reopen="1" data-reopen-rev="([\d.]+)"',
            body.decode(),
        )
        self.assertIsNotNone(shown)
        self.assertEqual(self.ack("A/Three", shown.group(1))[1]["cleared"], True)
        self.assertEqual(self.flagged(), {"A/One": True, "A/Two": True, "A/Three": False})

    def test_an_acknowledgement_for_a_revision_that_was_never_displayed_changes_nothing(self):
        shown = self.rev("A/One")
        self.state.save(UnitState(path="A/One", status="review", title="One", updated_at=9e9,
                                  detail=json.dumps({"reopen": True, "v": "newer re-check"})))
        self.assertNotEqual(self.rev("A/One"), shown)
        self.assertEqual(self.ack("A/One", shown)[1]["cleared"], False)
        self.assertTrue(self.flagged()["A/One"])
        self.assertEqual(self.ack("A/One", self.rev("A/One"))[1]["cleared"], True)

    def test_an_unknown_book_or_a_malformed_body_clears_nothing(self):
        self.assertEqual(self.ack("A/Nope", "1.000000")[1]["cleared"], False)
        self.assertEqual(self.request("/api/recheck-ack", {"path": "A/One"})[0], 400)
        self.assertEqual(self.request("/api/recheck-ack", {"path": 5, "rev": "1"})[0], 400)
        self.assertEqual(self.flagged(), dict.fromkeys(BOOKS, True))

    def test_it_is_a_post_that_needs_a_signed_in_browser(self):
        self.assertEqual(self.request("/api/recheck-ack", raw=True)[0], 405)  # a GET
        status, _ = self.request("/api/recheck-ack", {"path": "A/One", "rev": self.rev("A/One")},
                                 {"Content-Type": "application/json", "Cookie": ""})
        self.assertEqual(status, 401)
        self.assertEqual(self.flagged(), dict.fromkeys(BOOKS, True))

    def test_a_cross_site_acknowledgement_is_refused(self):
        status, _ = self.ack("A/One", self.rev("A/One"),
                             {"Content-Type": "application/json", "Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertTrue(self.flagged()["A/One"])
