"""QUEUE-DEPTH: manual conversions past the concurrency cap wait in a FIFO list instead of being refused.

Before, the third Convert / Retry with two already running got HTTP 429 "another action is already
running - try again when it finishes": there was no waiting list at all.
"""

import contextlib
import os
import threading
import time
import types
import unittest
from unittest import mock

from audiobind import web
from audiobind.config import Config
from audiobind.control import CONTROL
from audiobind.state import UnitState, WriterBusy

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


class _DeadDrainer:
    """Stands in for "no drainer yet", so the next admission must start one."""

    def is_alive(self):
        return False


class DrainerStartFailureTests(QueueDepthCase):
    """QD-FIX F1: a drainer that fails to start must not wedge the waiting list."""

    def test_a_failed_drainer_start_answers_503_and_leaves_no_entry_or_claim(self):
        self.assertEqual(self.act("Book00")[0], 200)  # holds the one slot
        self.assertTrue(wait_for(lambda: self.started == ["Author/Book00"]))
        waiting_before = len(web.MANUAL_QUEUE.waiting())
        running_before = web.MANUAL_QUEUE.running()
        real_start = threading.Thread.start

        def start(thread):
            if thread.name == "audiobind-manual-drainer":
                raise RuntimeError("can't start new thread")
            return real_start(thread)

        with mock.patch.object(web.MANUAL_QUEUE, "_drainer", _DeadDrainer()), \
                mock.patch.object(threading.Thread, "start", start):
            status, body = self.act("Book01")
        self.assertEqual(status, 503, body)
        self.assertIn("could not start a worker", body["error"])
        self.assertIn("Try again", body["error"])
        self.assertEqual(len(web.MANUAL_QUEUE.waiting()), waiting_before, "the entry was taken back")
        self.assertEqual(web.MANUAL_QUEUE.running(), running_before, "the slot count is unchanged")
        self.assertNotIn("Author/Book01", CONTROL.queue_snapshot()["units"], "the claim was released")
        # the next request queues normally and starts in its turn - the list is not wedged
        status, body = self.act("Book01")
        self.assertEqual((status, body.get("queued"), body.get("position")), (200, True, 1), body)
        self.gate.set()
        self.assertTrue(wait_for(lambda: self.started == ["Author/Book00", "Author/Book01"]), self.started)


class ClaimTokenTests(QueueDepthCase):
    """QD-FIX F2: a failed launch releases only its own claim, never a newer request's on the same book."""

    REL = "Author/Book01"

    def unit(self):
        return types.SimpleNamespace(state_key=self.REL, rel_path=self.REL)

    def fail_launch(self, token):
        slot = mock.Mock()
        with mock.patch.object(self.state, "unit_writer", side_effect=WriterBusy("busy")):
            failure = web._launch_manual(self.state, self.REL, "retry", self.unit(), "", slot, token)
        self.assertIsInstance(failure, WriterBusy)
        slot.release.assert_called_once_with()

    def test_dequeue_with_a_stale_token_leaves_the_newer_claim(self):
        first = CONTROL.try_enqueue(self.REL)
        self.assertTrue(first)
        self.assertEqual(CONTROL.try_enqueue(self.REL), 0, "a duplicate is refused")
        CONTROL.dequeue(self.REL, first)
        second = CONTROL.try_enqueue(self.REL)
        self.assertTrue(second)
        self.assertNotEqual(first, second)
        CONTROL.dequeue(self.REL, first)
        self.assertIn(self.REL, CONTROL.queue_snapshot()["units"])
        CONTROL.dequeue(self.REL, second)
        self.assertNotIn(self.REL, CONTROL.queue_snapshot()["units"])

    def test_a_failed_launch_after_a_newer_claim_leaves_that_claim(self):
        a = CONTROL.try_enqueue(self.REL)
        CONTROL.dequeue(self.REL)  # A's claim is gone (as begin_unit takes it) ...
        b = CONTROL.try_enqueue(self.REL)  # ... and the operator retried: B holds the book now
        self.assertTrue(a and b)
        self.fail_launch(a)  # A's launch fails late
        self.assertIn(self.REL, CONTROL.queue_snapshot()["units"], "B's claim survived A's failure")
        self.assertEqual(CONTROL.try_enqueue(self.REL), 0, "the book is not actionable twice")
        status, body = self.act("Book01")
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error"], "this book is already waiting for an action")
        CONTROL.dequeue(self.REL, b)

    def test_a_plain_failed_launch_still_releases_its_claim(self):
        a = CONTROL.try_enqueue(self.REL)
        self.assertTrue(a)
        self.fail_launch(a)
        self.assertNotIn(self.REL, CONTROL.queue_snapshot()["units"])
        status, body = self.act("Book01")
        self.assertEqual(status, 200, body)

    def test_a_finished_action_does_not_release_a_newer_claim(self):
        a = CONTROL.try_enqueue(self.REL)
        CONTROL.dequeue(self.REL)
        b = CONTROL.try_enqueue(self.REL)
        self.gate.set()
        web.run_manual(self.state, self.unit(), token=a)
        self.assertIn(self.REL, CONTROL.queue_snapshot()["units"], "B's claim survived A's finish")
        CONTROL.dequeue(self.REL, b)


class DrainerNoWaitTests(QueueDepthCase):
    """QD-FIX F3: the drainer does not block on one start while other slots sit free."""

    def test_two_waiting_actions_both_start_while_the_first_stalls_before_started(self):
        web.reset_manual_slots(2)
        for name in self.BOOKS[:4]:  # Book00 and Book01 run; Book02 and Book03 wait
            self.assertEqual(self.act(name)[0], 200)
        self.assertTrue(wait_for(lambda: len(self.started) == 2))
        stall = threading.Event()
        entered = []
        real_writer = self.state.unit_writer

        @contextlib.contextmanager
        def stalled_writer(rel):
            entered.append(rel)
            stall.wait(10)  # stalls before the worker can set ``started``
            with real_writer(rel):
                yield

        with mock.patch.object(self.state, "unit_writer", stalled_writer):
            try:
                self.gate.set()  # both running ones finish: two slots free for the two waiting
                self.assertTrue(wait_for(lambda: len(entered) == 2), entered)
                self.assertEqual(sorted(entered), ["Author/Book02", "Author/Book03"])
                self.assertTrue(wait_for(lambda: sum(t.name.startswith("manual-") and t.is_alive()
                                                     for t in threading.enumerate()) == 2))
                self.assertEqual(web.MANUAL_QUEUE.waiting(), [])
                self.assertEqual(web.MANUAL_QUEUE.running(), 2)
            finally:
                stall.set()
            self.assertTrue(wait_for(lambda: len(self.started) == 4), self.started)

    def test_the_http_path_still_waits_and_answers_writer_busy(self):
        with mock.patch.object(self.state, "unit_writer", side_effect=WriterBusy("another writer holds it")):
            status, body = self.act("Book00")
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error"], "another writer holds it")
        self.assertEqual(web.MANUAL_QUEUE.running(), 0, "the slot was given back")
        self.assertNotIn("Author/Book00", CONTROL.queue_snapshot()["units"], "and the claim")

    def test_a_drainer_start_refused_by_a_busy_writer_releases_slot_and_claim(self):
        self.assertEqual(self.act("Book00")[0], 200)
        self.assertTrue(wait_for(lambda: self.started == ["Author/Book00"]))
        self.assertEqual(self.act("Book01")[1].get("queued"), True)
        with mock.patch.object(self.state, "unit_writer", side_effect=WriterBusy("busy")), \
                self.assertLogs("audiobind", "WARNING") as logs:
            self.gate.set()
            self.assertTrue(wait_for(lambda: web.MANUAL_QUEUE.running() == 0
                                     and CONTROL.queue_snapshot()["count"] == 0))
            # the worker logs after it gives the slot and claim back: wait for the line, too
            self.assertTrue(wait_for(lambda: any("did not start from the waiting list" in line
                                                 for line in logs.output)), logs.output)
        self.assertEqual(self.started, ["Author/Book00"])


class SettingsTests(QueueDepthCase):
    """Item 3: "Books converting at once" and "Waiting list size" on the Settings page, live."""

    def save(self, **values):
        return self.post({"settings": values}, path="/api/settings")

    def tearDown(self):
        try:
            for key in ("manual_workers", "manual_queue_max"):
                self.state.set_meta(f"setting_{key}", None)
            web.set_effective(self.state)
        finally:
            super().tearDown()

    def test_both_settings_are_on_the_library_tab_scanning_tile(self):
        html = web.render_settings(self.state, "library")
        scanning = html[html.index('id="ab-tile-scanning-body"'):]
        for key, label, lo, hi, value in (("manual_workers", "Books converting at once", 1, 6, 2),
                                          ("manual_queue_max", "Waiting list size", 0, 500, 100)):
            with self.subTest(key=key):
                self.assertIn(f'data-setting="{key}"', scanning)
                block = scanning[scanning.index(f'data-setting="{key}"'):]
                block = block[:block.index("</div></div>")]
                self.assertIn(label, block)
                self.assertIn(f'min="{lo}" max="{hi}" value="{value}"', block)

    def test_raising_books_converting_at_once_starts_waiting_books_without_a_restart(self):
        for name in self.BOOKS[:4]:
            self.assertEqual(self.act(name)[0], 200)
        self.assertTrue(wait_for(lambda: len(self.started) == 1))
        self.assertEqual(len(web.MANUAL_QUEUE.waiting()), 3)
        status, body = self.save(manual_workers=3)
        self.assertEqual(status, 200, body)
        self.assertNotIn("clamped", body)
        self.assertTrue(wait_for(lambda: len(self.started) == 3), self.started)
        # two workers start at once here, so which of Book01/Book02 begins first is thread
        # scheduling, not the FIFO contract; the queue's own order is asserted on the waiting list
        self.assertEqual(self.started[0], "Author/Book00")
        self.assertEqual(sorted(self.started[1:]), ["Author/Book01", "Author/Book02"])
        self.assertEqual([w["unit"] for w in web.MANUAL_QUEUE.waiting()], ["Author/Book03"])
        self.assertEqual(web.MANUAL_QUEUE.limit, 3)

    def test_lowering_it_lets_nothing_new_start_until_running_ones_are_under_it(self):
        self.save(manual_workers=2)
        for name in self.BOOKS[:3]:
            self.assertEqual(self.act(name)[0], 200)
        self.assertTrue(wait_for(lambda: len(self.started) == 2))
        self.save(manual_workers=1)
        time.sleep(0.2)
        self.assertEqual(len(self.started), 2, "two still run; the third waits for both to drop under 1")

    def test_waiting_list_size_from_the_page_is_honoured(self):
        self.assertEqual(self.save(manual_workers=1, manual_queue_max=1)[0], 200)
        self.assertEqual(self.act("Book00")[0], 200)
        self.assertEqual(self.act("Book01")[1].get("position"), 1)
        status, body = self.act("Book02")
        self.assertEqual(status, 429, body)
        self.assertIn("(1 book)", body["error"])
        self.assertIn('"Waiting list size"', body["error"])
        self.assertEqual(self.save(manual_queue_max=0)[0], 200)
        status, body = self.act("Book03")
        self.assertEqual(status, 429, body)
        self.assertIn("size 0", body["error"])

    def test_99_books_at_once_lands_at_6_and_the_answer_says_so(self):
        status, body = self.save(manual_workers=99)
        self.assertEqual(status, 200, body)
        self.assertEqual(self.state.get_meta("setting_manual_workers"), 6)
        self.assertEqual(web.MANUAL_QUEUE.limit, 6)
        note = body["clamped"]["manual_workers"]
        self.assertEqual(note["saved"], 6)
        self.assertEqual(note["message"],
                         "Books converting at once: 99 is outside 1-6, so the most allowed, 6, was saved")
        html = web.render_settings(self.state, "library")
        block = html[html.index('data-setting="manual_workers"'):]
        self.assertIn('value="6"', block[:block.index("</div></div>")])
        self.assertIn("custom (was 2 from env)", block[:block.index("</div></div>")])
        # the page shows the note and puts the saved value in the box
        self.assertIn("res.body.clamped", web.SETTINGS_SCRIPT)

    def test_minus_one_waiting_list_lands_at_0_and_says_so(self):
        status, body = self.save(manual_queue_max=-1)
        self.assertEqual(status, 200, body)
        self.assertEqual(self.state.get_meta("setting_manual_queue_max"), 0)
        self.assertEqual(web.MANUAL_QUEUE.capacity, 0)
        self.assertEqual(body["clamped"]["manual_queue_max"]["message"],
                         "Waiting list size: -1 is outside 0-500, so the fewest allowed, 0, was saved")

    def test_reset_to_defaults_puts_the_env_values_back_live(self):
        self.save(manual_workers=5, manual_queue_max=7)
        self.assertEqual((web.MANUAL_QUEUE.limit, web.MANUAL_QUEUE.capacity), (5, 7))
        status, body = self.post({"reset": True}, path="/api/settings")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["env_defaults"]["manual_workers"], web.CONFIG.manual_workers)
        self.assertEqual((web.MANUAL_QUEUE.limit, web.MANUAL_QUEUE.capacity),
                         (web.CONFIG.manual_workers, web.MANUAL_QUEUE_DEFAULT))

    def test_default_concurrency_stays_two(self):
        self.assertEqual(Config().manual_workers, 2)
        self.assertEqual(Config().manual_queue_max, 100)


class VisibilityTests(QueueDepthCase):
    """Item 4: the waiting list is in the page and in the state endpoint."""

    def queue_four(self):
        for name in self.BOOKS[:4]:
            self.assertEqual(self.act(name)[0], 200)
        self.assertTrue(wait_for(lambda: self.started == ["Author/Book00"]))

    def test_each_waiting_book_has_a_row_saying_where_it_is(self):
        self.queue_four()
        page = web.render(self.state)
        strip = page[page.index('class="ab-queue"'):]
        strip = strip[:strip.index("</section>")]
        self.assertIn('aria-label="Waiting list"', strip)
        for name, where in (("Book01", "Waiting to convert · next in line"),
                            ("Book02", "Waiting to convert · 1 ahead"),
                            ("Book03", "Waiting to convert · 2 ahead")):
            with self.subTest(name=name):
                row = strip[strip.index(f'data-path="Author/{name}"'):]
                row = row[:row.index("</li>")]
                self.assertIn(f"Title {name}", row)
                self.assertIn(where, row)
        # the running one is named as started, not as waiting
        self.assertIn("Getting ready to convert", strip)
        self.assertIn("Title Book00", strip)
        self.assertNotIn('data-path="Author/Book00"', strip)

    def test_the_state_endpoint_lists_the_waiting_books_and_positions(self):
        self.queue_four()
        status, body = self.request("/api/state")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["waiting"], [
            {"unit": "Author/Book01", "action": "retry", "position": 1},
            {"unit": "Author/Book02", "action": "retry", "position": 2},
            {"unit": "Author/Book03", "action": "retry", "position": 3},
        ])
        self.assertEqual(body["manual_limits"], {"at_once": 1, "list_size": 100})

    def test_the_page_change_signature_includes_the_waiting_list(self):
        self.assertIn("JSON.stringify(d.waiting || [])", web.SCRIPT)

    def test_more_rows_than_shown_are_summed(self):
        with mock.patch.object(web, "WAITING_ROWS_SHOWN", 2):
            self.queue_four()
            strip = web.render(self.state)
        self.assertIn("and 1 more waiting", strip)


if __name__ == "__main__":
    unittest.main()
