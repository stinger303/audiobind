"""2026-12-17-ux-8: Re-download on a library-only install (no watcher configured).

Re-download queues a wishlist row for the watcher. Without a configured watcher nothing ever fetches
it, and the Wishlist where the job would be managed is not in the navigation. So the book window
explains the prerequisite and links to Settings > Watcher, and the server refuses the request
instead of accepting a job nobody can run or see.
"""

import unittest
from unittest import mock

from audiobind import web
from audiobind.state import UnitState

try:
    from detailpage import render_with_details
    from live import LiveServerCase
except ImportError:
    from tests.detailpage import render_with_details
    from tests.live import LiveServerCase

ASIN = "B005EHN61O"
PATH = "Child/Echo Burning"


class LibraryOnlyRedownloadTests(LiveServerCase):
    def setUp(self):
        super().setUp()
        self.state.save(UnitState(path=PATH, status="converted", title="Echo Burning", author="Lee Child",
                                  confidence="HIGH", asin=ASIN, hours=14.5, files=1))

    def watcher(self, on):
        return mock.patch.object(web.watcher_mod, "configured", return_value=on)

    def button(self, page):
        return page.split('class="btn ab-bw-redl"', 1)[1].split("</button>", 1)[0]

    def test_the_request_is_refused_and_nothing_is_queued(self):
        with self.watcher(False):
            status, body = self.post({"action": "redownload", "path": PATH})
        self.assertEqual(status, 409, body)
        self.assertIn("Settings > Watcher", body["error"])
        self.assertIn("nothing was queued", body["error"])
        self.assertEqual(body["settings"], "/settings?tab=watcher")
        self.assertIsNone(self.state.wishlist_get(ASIN))
        self.assertEqual(self.state.wishlist_count(), 0)
        self.assertEqual(self.state.get(PATH).status, "converted")

    def test_a_request_carrying_its_own_asin_is_refused_too(self):
        # the older client path (book row already gone, ASIN in the payload) must not slip past
        with self.watcher(False):
            status, body = self.post({"action": "redownload", "path": "Child/Gone",
                                      "asin": ASIN, "title": "Echo Burning"})
        self.assertEqual(status, 409, body)
        self.assertIsNone(self.state.wishlist_get(ASIN))

    def test_the_book_window_explains_the_prerequisite_and_links_to_settings(self):
        with self.watcher(False):
            page = render_with_details(self.state)
        button = self.button(page)
        self.assertIn("disabled", button)
        self.assertNotIn("unitRedownload(this)", button)
        self.assertIn("Settings &rsaquo; Watcher", button)
        hint = page.split('class="ab-hint ab-bw-redl-hint"', 1)[1].split("</p>", 1)[0]
        self.assertIn('<a href="/settings?tab=watcher">Settings &rsaquo; Watcher</a>', hint)
        self.assertIn("downloading set up", hint)

    def test_with_a_watcher_the_button_is_live_and_there_is_no_hint(self):
        with self.watcher(True):
            page = render_with_details(self.state)
        button = self.button(page)
        self.assertNotIn("disabled", button)
        self.assertIn("unitRedownload(this)", button)
        self.assertNotIn("ab-bw-redl-hint", page)

    def test_with_a_watcher_the_request_still_queues(self):
        with self.watcher(True):
            status, body = self.post({"action": "redownload", "path": PATH})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.state.wishlist_get(ASIN)["origin"], "redownload")


if __name__ == "__main__":
    unittest.main()
