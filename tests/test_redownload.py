"""Re-download: replace a book whose match looks wrong with a fresh copy from the tracker.

The button is ONE request to this endpoint (P3-replace): it queues the new search as a durable wishlist
row linked to the book, and never removes a file or a row itself. This module tests the queue step:
what it refuses, what it re-queues, and that it deletes nothing. tests/test_audit_p3.py covers the
whole replacement lifecycle.
"""

import unittest
from unittest import mock

from audiobind import web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.state import UnitState
from tests.live import LiveServerCase

ASIN = "B005EHN61O"


class RedownloadTests(LiveServerCase):
    def setUp(self):
        super().setUp()
        # 2026-12-17-ux-8: Re-download is offered only where a watcher can fetch the copy
        watching = mock.patch.object(web.watcher_mod, "configured", return_value=True)
        watching.start()
        self.addCleanup(watching.stop)

    def book(self, status="review", asin=ASIN, note="", path="Child/Echo Burning"):
        return UnitState(
            path=path, status=status, title="Echo Burning", author="Lee Child",
            confidence="LOW", asin=asin, hours=14.5, files=12, note=note,
        )

    def redownload(self, path="Child/Echo Burning"):
        return self.post({"action": "redownload", "path": path})

    def test_a_book_without_an_asin_is_refused_with_the_reason(self):
        self.state.save(self.book(asin=""))
        status, body = self.redownload()
        self.assertEqual(status, 409)
        self.assertIn("ASIN", body["error"])
        self.assertEqual(self.state.wishlist_count(), 0)

    def test_it_queues_the_book_on_the_wishlist_as_a_redownload(self):
        self.state.save(self.book())
        status, body = self.redownload()
        self.assertEqual(status, 200, body)
        self.assertEqual(body["asin"], ASIN)
        self.assertEqual(body["wishlist_status"], "wanted")
        row = self.state.wishlist_get(ASIN)
        self.assertEqual(row["status"], "wanted")
        self.assertEqual(row["origin"], "redownload")

    def test_a_book_already_in_the_library_goes_back_to_wanted(self):
        self.state.save(self.book(status="converted"))
        self.state.wishlist_add({"asin": ASIN, "title": "Echo Burning", "origin": "search"})
        self.state.wishlist_set_status(ASIN, "in_library", note="already yours")
        status, body = self.redownload()
        self.assertEqual(status, 200, body)
        self.assertEqual(self.state.wishlist_get(ASIN)["status"], "wanted")
        self.assertIn("again", body["message"])

    def test_a_row_already_waiting_is_not_duplicated(self):
        self.state.save(self.book())
        self.state.wishlist_add({"asin": ASIN, "title": "Echo Burning", "origin": "search"})
        status, body = self.redownload()
        self.assertEqual(status, 200, body)
        self.assertEqual(body["wishlist_status"], "wanted")
        self.assertEqual(self.state.wishlist_count(), 1)
        self.assertIn("already waiting", body["message"])

    def test_the_queue_step_removes_no_files_of_its_own(self):
        source = self.lib / "Child" / "Echo Burning" / "01.mp3"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"the copy I already have")
        self.state.save(self.book())
        status, _body = self.redownload()
        self.assertEqual(status, 200)
        self.assertTrue(source.exists())
        self.assertEqual(source.read_bytes(), b"the copy I already have")

    def test_the_message_says_when_the_watcher_acts(self):
        self.state.save(self.book())
        _status, body = self.redownload()
        self.assertIn("next cycle", body["message"].lower())

    def test_it_works_after_the_book_was_deleted(self):
        # the button deletes first, so the row is usually gone by the time this runs
        status, body = self.post({"action": "redownload", "path": "Child/Gone",
                                  "asin": ASIN, "title": "Echo Burning"})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.state.wishlist_get(ASIN)["origin"], "redownload")


if __name__ == "__main__":
    unittest.main()


class RedownloadButtonTests(LiveServerCase):
    """The button says what it will do, and is not offered for a book it cannot replace."""

    def setUp(self):
        super().setUp()
        # 2026-12-17-ux-8: Re-download is offered only where a watcher can fetch the copy
        watching = mock.patch.object(web.watcher_mod, "configured", return_value=True)
        watching.start()
        self.addCleanup(watching.stop)

    def page(self, asin=ASIN):
        self.state.save(UnitState(path="Child/Echo Burning", status="review", title="Echo Burning",
                                  author="Lee Child", confidence="LOW", asin=asin, hours=14.5))
        return render_with_details(self.state)

    def button(self, page):
        return page.split('class="btn ab-bw-redl"')[1].split("</button>")[0]

    def test_it_carries_the_asin_and_no_delete_summary(self):
        # P3-replace: Re-download deletes nothing, so there is no file-removal summary to show
        page = self.page()
        self.assertIn("Re-download", page)
        button = self.button(page)
        self.assertNotIn("data-delete-summary=", button)
        self.assertIn(f'data-asin="{ASIN}"', button)
        self.assertIn("unitRedownload(this)", button)
        self.assertIn("Nothing is deleted", button)

    def test_a_book_with_no_asin_gets_a_disabled_button_and_the_reason(self):
        button = self.button(self.page(asin=""))
        self.assertIn("disabled", button)
        self.assertIn("needs an ASIN", button)

    def test_the_flow_never_deletes_and_is_one_request(self):
        # P3-replace: it used to delete first and queue second (two client-driven steps)
        self.assertNotIn("DELETE AND RE-DOWNLOAD", web.SCRIPT)
        self.assertIn("abUnitAction(trigger, 'redownload')", web.SCRIPT)
        self.assertNotIn("action:'redownload'", web.SCRIPT)
