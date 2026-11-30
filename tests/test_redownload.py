"""Re-download: replace a book whose match looks wrong with a fresh copy from the tracker.

The button deletes first (the shared, audited delete path) and then calls this endpoint to queue the
new search, so this module tests the queue step: what it refuses, what it re-queues, and that it
never removes a file itself.
"""

import unittest

from audiobind import web
from audiobind.state import UnitState
from tests.live import LiveServerCase

ASIN = "B005EHN61O"


class RedownloadTests(LiveServerCase):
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

    def page(self, asin=ASIN):
        self.state.save(UnitState(path="Child/Echo Burning", status="review", title="Echo Burning",
                                  author="Lee Child", confidence="LOW", asin=asin, hours=14.5))
        return web.render(self.state)

    def button(self, page):
        return page.split('class="btn ab-bw-redl"')[1].split("</button>")[0]

    def test_it_carries_the_delete_summary_and_the_asin(self):
        page = self.page()
        self.assertIn("Re-download", page)
        button = self.button(page)
        self.assertIn("data-delete-summary=", button)
        self.assertIn(f'data-asin="{ASIN}"', button)
        self.assertIn("unitRedownload(this)", button)

    def test_a_book_with_no_asin_gets_a_disabled_button_and_the_reason(self):
        button = self.button(self.page(asin=""))
        self.assertIn("disabled", button)
        self.assertIn("needs an ASIN", button)

    def test_the_flow_deletes_before_it_queues(self):
        script = web.SCRIPT
        delete_at = script.index("action:'delete'")
        queue_at = script.index("action:'redownload'")
        self.assertLess(delete_at, queue_at)
        self.assertIn("DELETE AND RE-DOWNLOAD", script)
