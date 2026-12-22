"""2026-12-22-core-10: a Resume that lands after Stop is observed must not be undone by the old Stop.

The encoder raises Stopped, the operator presses Resume, and only then does the interrupted
conversion's handler run. Before the fix that handler called CONTROL.pause() unconditionally, so the
daemon ended up paused while the saved setting said "resumed".
"""

import threading
import unittest
from unittest import mock

from audiobind import pipeline
from audiobind.control import CONTROL, Control, Stopped

try:
    import test_d1_data_safety as d1
except ImportError:
    from tests import test_d1_data_safety as d1


class StopGenerationControlTests(unittest.TestCase):
    """The generation check on a private Control."""

    def test_a_resume_after_the_stop_wins_over_its_late_hold(self):
        control = Control()
        control.stop()
        generation = control.stop_generation
        control.resume()
        self.assertFalse(control.hold_after_stop(generation))
        self.assertFalse(control.paused)

    def test_without_a_resume_the_hold_is_still_applied(self):
        control = Control()
        control.stop()
        generation = control.stop_generation
        control._paused.clear()  # whatever cleared it, the stop is still the latest mode change
        self.assertTrue(control.hold_after_stop(generation))
        self.assertTrue(control.paused)

    def test_a_resume_while_stop_terminates_ffmpeg_is_not_paused_over(self):
        control = Control()
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.terminate.side_effect = control.resume  # Resume arrives while the old ffmpeg is dying
        control.attach_process(proc)
        control.stop()
        self.assertFalse(control.paused, "stop() re-paused after a Resume made during termination")
        self.assertFalse(control.stop_requested)

    def test_stopped_carries_the_generation_of_the_latest_stop(self):
        before = CONTROL.stop_generation
        self.assertEqual(Stopped("x").generation, before)


class ResumeBeforeTheStopHandlerTests(d1.PublishCase):
    """The real pipeline handler: Resume lands between the raise and the handler's hold."""

    def setUp(self):
        super().setUp()
        for name in ("_stop", "_paused", "_scan"):
            patcher = mock.patch.object(CONTROL, name, threading.Event())
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_resume_after_stop_is_observed_keeps_the_daemon_running(self):
        real_audit = pipeline.audit_unit
        real_record = pipeline.record

        def audit(*args, **kwargs):
            result = real_audit(*args, **kwargs)
            CONTROL.change_stop(self.state)
            return result

        def record(state, audit, status, **kw):
            real_record(state, audit, status, **kw)
            if status == "interrupted":  # Stopped was raised; its handler has not held yet
                CONTROL.change_paused(self.state, False)

        with mock.patch.object(pipeline, "audit_unit", side_effect=audit), \
                mock.patch.object(pipeline, "record", side_effect=record):
            self.run_process(d1.KEY, "new", force=True, manual=True)
        self.assertEqual(self.state.get(d1.KEY).status, "interrupted")
        self.assertEqual(self.encode_calls, [])
        self.assertFalse(self.state.get_meta("paused"))
        self.assertFalse(CONTROL.paused, "the obsolete Stop handler paused over the newer Resume")

    def test_a_stop_with_no_resume_still_holds(self):
        real_audit = pipeline.audit_unit
        real_record = pipeline.record

        def audit(*args, **kwargs):
            result = real_audit(*args, **kwargs)
            CONTROL.change_stop(self.state)
            return result

        def record(state, audit, status, **kw):
            real_record(state, audit, status, **kw)
            if status == "interrupted":
                CONTROL._paused.clear()  # the handler, not the Stop, must be what holds now

        with mock.patch.object(pipeline, "audit_unit", side_effect=audit), \
                mock.patch.object(pipeline, "record", side_effect=record):
            self.run_process(d1.KEY, "new", force=True, manual=True)
        self.assertEqual(self.state.get(d1.KEY).status, "interrupted")
        self.assertTrue(CONTROL.paused)


if __name__ == "__main__":
    unittest.main()
