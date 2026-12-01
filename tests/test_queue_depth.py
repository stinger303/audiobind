"""QUEUE-DEPTH: manual conversions past the concurrency cap wait in a FIFO list instead of being refused.

Before, the third Convert / Retry with two already running got HTTP 429 "another action is already
running - try again when it finishes": there was no waiting list at all.
"""

import os
import threading
import time
import unittest
from unittest import mock

from audiobind import web
from audiobind.control import CONTROL
from audiobind.state import UnitState

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class QueueDepthCase(LiveServerCase):
    """Ten books on disk, a fake process_unit that holds each action until ``self.gate`` opens (or
    for ``self.hold`` seconds when set), and the start order recorded."""

    BOOKS = [f"Book{i:02d}" for i in range(10)]

    def setUp(self):
        super().setUp()
        CONTROL._queue.clear()
        CONTROL.current_unit = ""
        web.MANUAL_QUEUE.reset()
        web.MANUAL_QUEUE.configure(limit=1, capacity=web.MANUAL_QUEUE_DEFAULT)
        self.gate = threading.Event()
        self.hold = None
        self.started = []
        self.lock = threading.Lock()

        def slow(**kw):
            with self.lock:
                self.started.append(kw["unit"].rel_path)
            if self.hold is not None:
                time.sleep(self.hold)
            else:
                self.gate.wait(10)
            return "review"

        self.patcher = mock.patch.object(web, "process_unit", side_effect=slow)
        self.patcher.start()
        for name in self.BOOKS:
            os.makedirs(self.lib / "Author" / name)
            (self.lib / "Author" / name / "01.mp3").write_bytes(b"audio")
            self.state.save(UnitState(path=f"Author/{name}", status="review", title=f"Title {name}"))

    def tearDown(self):
        self.gate.set()
        try:
            wait_for(lambda: not web.MANUAL_QUEUE.waiting() and web.MANUAL_QUEUE.running() == 0
                     and not any(t.name.startswith("manual-") for t in threading.enumerate()))
        finally:
            self.patcher.stop()
            web.MANUAL_QUEUE.reset()
            web.MANUAL_QUEUE.configure(capacity=web.MANUAL_QUEUE_DEFAULT)
            web.reset_manual_slots()
            CONTROL._queue.clear()
            CONTROL.current_unit = ""
            super().tearDown()

    def act(self, name, action="retry", **extra):
        return self.post({"action": action, "path": f"Author/{name}", **extra})


class WaitingListTests(QueueDepthCase):
    """Item 1: a real waiting list."""

    def test_ten_requests_at_concurrency_one_are_all_accepted_and_start_in_order(self):
        answers = [self.act(name) for name in self.BOOKS]  # the first holds the one slot until the gate
        for i, (status, body) in enumerate(answers):
            self.assertEqual(status, 200, body)
            self.assertTrue(body["ok"], body)
            if i == 0:
                self.assertNotIn("queued", body)  # a free slot: it started at once
            else:
                self.assertEqual((body["queued"], body["position"]), (True, i), body)
        self.assertTrue(wait_for(lambda: self.started == ["Author/Book00"]))
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.started) == 10), self.started)
        self.assertEqual(self.started, [f"Author/{name}" for name in self.BOOKS])
        self.assertTrue(wait_for(lambda: CONTROL.queue_snapshot()["count"] == 0))

    def test_never_more_than_the_limit_run_at_once(self):
        web.reset_manual_slots(2)
        for name in self.BOOKS[:5]:
            self.assertEqual(self.act(name)[0], 200)
        self.assertTrue(wait_for(lambda: len(self.started) == 2))
        time.sleep(0.2)
        self.assertEqual(len(self.started), 2, "only two may run while three wait")
        self.assertEqual([w["unit"] for w in web.MANUAL_QUEUE.waiting()],
                         ["Author/Book02", "Author/Book03", "Author/Book04"])
        self.gate.set()
        self.assertTrue(wait_for(lambda: len(self.started) == 5))

    def test_capacity_zero_refuses_with_the_cap_and_the_setting(self):
        web.MANUAL_QUEUE.configure(capacity=0)
        self.assertEqual(self.act("Book00")[0], 200)
        status, body = self.act("Book01")
        self.assertEqual(status, 429, body)
        self.assertIn("size 0", body["error"])
        self.assertIn("Waiting list size", body["error"])
        self.assertIn("Settings", body["error"])
        self.assertNotIn("Author/Book01", CONTROL.queue_snapshot()["units"], "a refusal leaves no claim")

    def test_capacity_one_takes_one_and_refuses_the_next(self):
        web.MANUAL_QUEUE.configure(capacity=1)
        self.assertEqual(self.act("Book00")[0], 200)
        status, body = self.act("Book01")
        self.assertEqual((status, body.get("queued"), body.get("position")), (200, True, 1), body)
        status, body = self.act("Book02")
        self.assertEqual(status, 429, body)
        self.assertIn("full (1 book)", body["error"])
        self.assertIn("Waiting list size", body["error"])
        self.assertNotIn("Author/Book02", CONTROL.queue_snapshot()["units"])
        self.gate.set()
        self.assertTrue(wait_for(lambda: self.started == ["Author/Book00", "Author/Book01"]))

    def test_the_drainer_is_one_thread_not_one_per_book(self):
        for name in self.BOOKS:
            self.assertEqual(self.act(name)[0], 200)
        drainers = [t for t in threading.enumerate() if t.name == "audiobind-manual-drainer"]
        self.assertEqual(len(drainers), 1)
        self.assertEqual(sum(t.name.startswith("manual-") for t in threading.enumerate()), 1)


class GuaranteeTests(QueueDepthCase):
    """Item 2: the per-book check-and-add and the delete / audit claims hold for a waiting book."""

    def fill(self):
        """Book00 running (holds the one slot), Book01 waiting at position 1."""
        self.assertEqual(self.act("Book00")[0], 200)
        self.assertTrue(wait_for(lambda: self.started == ["Author/Book00"]))
        status, body = self.act("Book01")
        self.assertEqual((status, body.get("queued")), (200, True), body)

    def test_a_second_request_for_a_waiting_book_is_refused_with_the_per_book_message(self):
        self.fill()
        for action in ("retry", "force", "recheck"):
            with self.subTest(action=action):
                status, body = self.act("Book01", action)
                self.assertEqual(status, 409, body)
                self.assertEqual(body["error"], "this book is already waiting for an action")
        self.assertEqual([w["unit"] for w in web.MANUAL_QUEUE.waiting()], ["Author/Book01"],
                         "the refused duplicates added nothing to the list")

    def test_a_waiting_book_cannot_be_deleted(self):
        self.fill()
        status, body = self.post({"action": "delete", "path": "Author/Book01", "confirm": True})
        self.assertEqual(status, 409, body)
        self.assertIn("waiting for a manual action", body["error"])
        self.assertIsNotNone(self.state.get("Author/Book01"), "the row is still there")
        self.assertTrue((self.lib / "Author" / "Book01" / "01.mp3").exists())
        self.gate.set()
        self.assertTrue(wait_for(lambda: "Author/Book01" in self.started), "it still starts in its turn")

    def test_a_delete_claim_refuses_admission_to_the_waiting_list(self):
        self.assertEqual(self.act("Book00")[0], 200)
        self.assertEqual(CONTROL.begin_delete("Author/Book01"), "")
        try:
            status, body = self.act("Book01")
            self.assertEqual(status, 409, body)
            self.assertIn("busy with another action", body["error"])
            self.assertEqual(web.MANUAL_QUEUE.waiting(), [])
        finally:
            CONTROL.end_delete("Author/Book01")

    def test_a_delete_claim_refuses_the_queued_start(self):
        # begin_delete refuses a waiting book, so put the claim in place behind its back: the drainer's
        # re-check must still let the delete win and drop the book from the queue unstarted
        self.fill()
        with CONTROL._lock:
            CONTROL._deleting.add("Author/Book01")
        try:
            self.gate.set()
            self.assertTrue(wait_for(lambda: CONTROL.queue_snapshot()["count"] == 0
                                     and web.MANUAL_QUEUE.running() == 0))
            self.assertEqual(self.started, ["Author/Book00"], "the claimed book never started")
            self.assertEqual(web.MANUAL_QUEUE.waiting(), [])
        finally:
            CONTROL.end_delete("Author/Book01")
        # and the slot it would have used is free again
        self.assertEqual(self.act("Book02")[0], 200)
        self.assertTrue(wait_for(lambda: "Author/Book02" in self.started))


if __name__ == "__main__":
    unittest.main()
