"""AUDIT P2 item 2 - runtime controls are saved and applied as one serialised step."""

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from audiobind import daemon
from audiobind.config import CONFIG
from audiobind.control import CONTROL, Control, ModeSaveError
from audiobind.state import State

try:
    from test_audit_p1 import RawServerCase
except ImportError:
    from tests.test_audit_p1 import RawServerCase


class ControlCoordinatorTests(unittest.TestCase):
    """The coordinator itself: a real State, a private Control."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = State(Path(self.tmp.name))
        self.control = Control()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(lambda: self.state.close())

    @staticmethod
    def _running(control):
        return {"paused": control.paused, "dry_run": control.dry_run,
                "watcher_dry_run": control.watcher_dry_run}

    def _saved(self):
        return {k: self.state.get_meta(k) for k in ("paused", "dry_run", "watcher_dry_run")}

    def test_interleaved_pause_resume_and_dry_run_changes_end_with_running_equal_to_saved(self):
        real = self.state.set_meta
        slow_first = threading.Event()

        def slow_write(key, value):  # the first write dawdles, so every other change piles up behind it
            if not slow_first.is_set():
                slow_first.set()
                threading.Event().wait(0.15)
            real(key, value)

        self.state.set_meta = slow_write
        jobs = []
        for i in range(24):
            jobs.append(lambda i=i: self.control.change_paused(self.state, i % 2 == 0))
            jobs.append(lambda i=i: self.control.change_dry_run(self.state, "dry_run", i % 3 == 0))
            jobs.append(lambda i=i: self.control.change_dry_run(self.state, "watcher_dry_run", i % 5 == 0))
        threads = [threading.Thread(target=job) for job in jobs]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(self._running(self.control), self._saved())

    def test_a_failed_save_leaves_the_previous_mode_running_and_raises(self):
        self.control.change_paused(self.state, True)
        self.control.change_dry_run(self.state, "dry_run", True)
        before = (self._running(self.control), self._saved())

        def broken(key, value):
            raise sqlite3.OperationalError("disk I/O error")

        self.state.set_meta = broken
        with self.assertRaises(ModeSaveError):
            self.control.change_paused(self.state, False)
        with self.assertRaises(ModeSaveError):
            self.control.change_dry_run(self.state, "dry_run", False)
        with self.assertRaises(ModeSaveError):
            self.control.change_dry_run(self.state, "watcher_dry_run", True)
        with self.assertRaises(ModeSaveError):
            self.control.change_stop(self.state)
        self.assertFalse(self.control.stop_requested)
        self.assertEqual((self._running(self.control), self._saved()), before)

    def test_a_reader_waits_for_a_change_in_progress_instead_of_seeing_half_of_it(self):
        real = self.state.set_meta
        saving, release = threading.Event(), threading.Event()

        def held_write(key, value):
            saving.set()
            release.wait(10)
            real(key, value)

        self.state.set_meta = held_write
        writer = threading.Thread(target=lambda: self.control.change_paused(self.state, True))
        writer.start()
        self.assertTrue(saving.wait(10))
        seen = []
        reader = threading.Thread(target=lambda: seen.append(self.control.describe()["paused"]))
        reader.start()
        reader.join(0.3)
        self.assertTrue(reader.is_alive(), "the reader must wait for the change that is being saved")
        release.set()
        writer.join(10)
        reader.join(10)
        self.assertEqual(seen, [True])

    def test_a_restart_reproduces_the_saved_mode(self):
        self.control.change_paused(self.state, True)
        self.control.change_dry_run(self.state, "dry_run", True)
        self.control.change_dry_run(self.state, "watcher_dry_run", True)
        self.state.close()
        self.state = State(Path(self.tmp.name))
        fresh = Control()
        with mock.patch.object(daemon, "CONTROL", fresh), \
                mock.patch.object(CONFIG, "dry_run", False), \
                mock.patch.object(CONFIG, "watch_dry_run", False):
            daemon.restore_controls(self.state)
        self.assertEqual(self._running(fresh), {"paused": True, "dry_run": True, "watcher_dry_run": True})
        self.assertEqual(self._running(fresh), self._saved())


class ControlRouteTests(RawServerCase):
    """The same through /api/control."""

    def test_a_failed_save_answers_with_an_error_and_changes_nothing_running(self):
        self.assertEqual(self.post({"action": "dry_run", "value": True}, "/api/control")[0], 200)
        locked = sqlite3.OperationalError("database is locked")
        with mock.patch.object(self.state, "set_meta", side_effect=locked):
            for body in ({"action": "pause"}, {"action": "stop"},
                         {"action": "dry_run", "value": False}, {"action": "watcher_dry_run", "value": True}):
                status, reply = self.post(body, "/api/control")
                self.assertEqual(status, 503, body)
                self.assertIn("nothing was changed", reply["error"])
        self.assertFalse(CONTROL.paused)
        self.assertTrue(CONTROL.dry_run)
        self.assertFalse(CONTROL.watcher_dry_run)
        self.assertTrue(self.state.get_meta("dry_run"))
        self.assertFalse(self.state.get_meta("paused", False))

    def test_pause_then_resume_save_and_apply_together(self):
        status, reply = self.post({"action": "pause"}, "/api/control")
        self.assertEqual((status, reply["paused"], self.state.get_meta("paused")), (200, True, True))
        status, reply = self.post({"action": "resume"}, "/api/control")
        self.assertEqual((status, reply["paused"], self.state.get_meta("paused")), (200, False, False))
